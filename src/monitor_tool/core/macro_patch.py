"""模板宏完整性自检、自动发现、xlsm 宏部件捕获/备份/保全写回。"""

from __future__ import annotations

import contextlib
import datetime
import os
import re
import shutil
import sys
import zipfile
from typing import Any

# A-16②：宏部件注册项的**净化**下沉到 `jsa_parts`（受管模块只留调用；§187 结构拆分）
from monitor_tool.core import jsa_parts as _jsa
from monitor_tool.core.common import MACRO_PATCH_MARKERS
from monitor_tool.core.constants import BIN_MACRO

# 2026-09-02（ADR-3）：_disk_log 原置于文件尾破环。utils.log 顶层仅依赖
# core.constants（本文件上方已 import）→ 无环，按决策③前移至顶部。
from monitor_tool.utils.log import _disk_log


def _auto_discover_template(base_dir: str | None = None, prefer: str | None = None,
                            strict: bool = False) -> str | None:
    """在候选目录中查找 .xlsm。

    B3 修复要点：不再依赖写死的绝对路径常量作为首选，而是按优先级在
      EXE/脚本所在目录 → sys.executable 目录（打包场景）→ 传入 base_dir
    中自动扫描。DEFAULT_TEMPLATE 常量仅作为最后一搏的兜底（见 _auto_discover）。
    这样无论开发态（脚本同目录）还是打包态（exe 同目录）都能自动发现模板。

    prefer: 优先匹配的文件名关键字（如“汇总表”/“日报表”）。
    strict: True 时仅匹配 prefer，找不到即返回 None（用于日报表，避免误填汇总表）。"""
    candidates = []
    if base_dir and os.path.isdir(base_dir):
        candidates.append(base_dir)
    if getattr(sys, "frozen", False):
        exe_dir = os.path.dirname(os.path.abspath(sys.executable))
        if exe_dir and exe_dir not in candidates:
            candidates.append(exe_dir)
    script_dir = os.path.dirname(os.path.abspath(__file__))
    if script_dir and script_dir not in candidates:
        candidates.append(script_dir)
    for d in candidates:
        try:
            names = [f for f in os.listdir(d)
                     if f.lower().endswith(".xlsm") and not f.startswith("~$")
                     and "宏备份" not in f and "修复" not in f
                     and not f.lower().endswith(".bak")]
        except OSError:
            continue
        if not names:
            continue
        if prefer:
            for f in names:
                if prefer in f:
                    return os.path.join(d, f)
        if strict:
            return None
        for f in names:
            if "模板" in f:
                return os.path.join(d, f)
        # 【2026-09-02 全检 P1-1】不再兜底选中目录下任意 .xlsm（names[0]）：
        # 用户把 exe 拷进"下载/桌面"等目录时，原兜底会把无关工作簿自动填进
        # 模板路径，一键「运行」就会往里追加日期列+预填数据——宁可不填。
        # 本目录无关键字命中时继续扫后续候选目录（可能后面的目录有汇总表），
        # 全部落空则由函数末尾 return None，调用方走"未找到→提示手动浏览"分支
        # （app_window._auto_discover 已实现）。
        continue
    return None

def _verify_template_macro(path: str) -> dict[str, Any]:
    """只读校验模板 JSA 宏完整性（仅用 stdlib zipfile，不 import tools（维护工具链），保持 exe 自包含）。

    检测两类复发病例：① WPS 重存静默剥离 ``xl/JDEData.bin``（宏丢失）；② 宏未打补丁
    （期数上限仍为 365 / 预填未含累计判别）。返回结构化报告：
        {ok, has_bin, patched, parts, detail}
    修复指引交给调用方在日志/状态栏提示（维护者工具链：archive/scratch_20260901/scratch/_patch_macro_incr.py）。
    """
    rep: dict[str, Any] = {"ok": False, "has_bin": False, "patched": False, "parts": 0, "detail": ""}
    if not path or not os.path.exists(path):
        rep["detail"] = "模板文件不存在"
        return rep
    try:
        # 【2026-09-02 全检 P1-4】原实现把同一 zip 打开两次（先取 namelist、
        # 再读 BIN 内容）：JDEData.bin 约 275 KB，每次自检都重复解析中央目录
        # + 重复解压，且两次打开之间存在文件被替换的理论窗口。合并为单次
        # with 块内完成，行为等价。
        with zipfile.ZipFile(path) as z:
            names = z.namelist()
            rep["parts"] = len(names)
            rep["has_bin"] = BIN_MACRO in names
            # 【2026-08-28】必须先解码再匹配，不能直接在原始字节上 grep。
            # JDEData.bin 的 codetext 是 WPS 存储态：& < > 均为实体、换行为 &#x0A;
            # （这正是 WPS 原生格式，不这么做 WPS 会整份解析失败、不进入 JS 宏模式）。
            # 因此原始字节里是 `periods &gt; 3650` 而不是 `periods > 3650`，
            # 直接 grep 会误判"未打补丁"并触发无谓修复。html 是标准库，不破坏 exe 自包含。
            raw = z.read(BIN_MACRO) if rep["has_bin"] else b""
        if rep["has_bin"]:
            text = raw.decode("utf-8", "ignore")
            # html 是标准库、unescape 接受任意 str，失败只可能来自导入/内存级异常。
            # 退化后果是「保持实体态」，而下面的逐项校验仍会把不匹配的标记逐条列进
            # missing_checks（判红方向，不会假绿），故无需另行留痕。
            with contextlib.suppress(Exception):
                import html as _html
                text = _html.unescape(text)
            # 逐项校验：与 tools/template_macro.py 的 is_patched 保持一致，
            # 并输出缺失项清单（原实现把十余项 AND 后拼成一条超长 detail，无法定位）。
            # 【P1 · 2026-08-30】仅查标记不足：宏被回滚/WPS 重存后可能"标记残留而函数体丢失"，
            # 自检会误报"已打补丁"，运行期却调用未定义函数 -> 整表跳过或抛错。
            # 因此函数定义存在性是硬指标，必须与 tools 权威源同标准校验。
            checks = list(MACRO_PATCH_MARKERS)
            missing_checks = [desc for token, desc in checks if token not in text]
            rep["patched"] = (len(missing_checks) == 0)
            rep["missing_checks"] = missing_checks
    except Exception as e:
        rep["detail"] = f"读取/解包失败: {e}"
        return rep
    problems = []
    if not rep["has_bin"]:
        problems.append("缺少 xl/JDEData.bin（JSA 宏已丢失，WPS 重存会静默剥离）")
    if rep["has_bin"] and not rep["patched"]:
        missing: list[str] = list(rep.get("missing_checks") or [])
        problems.append("宏未打补丁，缺失 %d 项：%s。请运行维护工具 tools/template_macro.py 修复。"
                        % (len(missing), "；".join(missing) if missing else "（未知）"))
    rep["ok"] = (len(problems) == 0)
    rep["detail"] = "；".join(problems) if problems else "宏完整且已打补丁"
    return rep

def _capture_wps_macro_parts(path: str) -> dict[str, Any]:
    """从原始 xlsm 抽取 WPS 宏相关部件（写盘前调用，此时文件尚未被覆盖）。

    【2026-10-16 S110 · A 类】抽取失败原先是裸 ``pass``，只表现为「parts 少了某项」
    或空字典，而**下游无从区分**：

    · 读到 bin 但 CT/rels 读取失败 → ``_restore_wps_macro_parts`` 会把 JDEData.bin
      写回却**不注册** Content_Types Override/关系项，包结构残缺 → WPS 可能拒绝
      打开或直接剥离宏；
    · 整包读不出来 → parts 为空 → 回注函数直接 return，而调用方末尾照样
      ``os.replace(tmp, path)``，**用无宏文件覆盖掉原文件**。

    两条都是「以为保存成功、实则宏已丢失」的假成功，必须落盘留痕。
    """
    parts: dict[str, str | bytes] = {}
    try:
        with zipfile.ZipFile(path) as z:
            names = z.namelist()
            if "xl/JDEData.bin" in names:
                parts["bin"] = z.read("xl/JDEData.bin")
                ct = z.read("[Content_Types].xml").decode("utf-8", "ignore")
                for line in ct.split(">"):
                    if "JDEData.bin" in line and "Override" in line:
                        # A-16②：**结构校验后**再搬运（不合格换规范行），不原文照搬
                        parts["ct"] = _jsa.sanitize_ct_override(line.strip() + ">")
                        break
                try:
                    rels = z.read("xl/_rels/workbook.xml.rels").decode("utf-8", "ignore")
                    for line in rels.split(">"):
                        if "JDEData.bin" in line and "Relationship" in line:
                            # A-16②：拒绝 TargetMode=External / 白名单外的 Type
                            parts["rel"] = _jsa.sanitize_jsa_relationship(line.strip() + ">")
                            break
                except KeyError:
                    pass
    except Exception as e:
        _disk_log(f"! [保全] 宏部件抽取失败（{path}）：{type(e).__name__} -> {e}"
                  f"——已抽到的部件={sorted(parts)}；缺失项会导致回注后的包"
                  f"注册不全，宏可能被 WPS 丢弃\n")
    return parts

def _restore_wps_macro_parts(path: str, parts: dict[str, Any]) -> None:
    """把抽取的宏部件回注进 openpyxl 已写出的 xlsm（补齐 bin + 注册项）。"""
    if not parts or "bin" not in parts:
        return
    tmp = path + ".__wpsfix__"
    try:
        with zipfile.ZipFile(path, "r") as zin, \
             zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
            for item in zin.infolist():
                data = zin.read(item.filename)
                if item.filename == "xl/JDEData.bin":
                    continue  # 稍后统一重写，避免重复
                if item.filename == "[Content_Types].xml" and "ct" in parts \
                        and "JDEData.bin" not in data.decode("utf-8", "ignore"):
                    txt = data.decode("utf-8", "ignore")
                    txt = txt.replace("</Types>", parts["ct"] + "\n</Types>")
                    data = txt.encode("utf-8")
                if item.filename == "xl/_rels/workbook.xml.rels" and "rel" in parts \
                        and "JDEData.bin" not in data.decode("utf-8", "ignore"):
                    txt = data.decode("utf-8", "ignore")
                    txt = txt.replace("</Relationships>",
                                      parts["rel"] + "\n</Relationships>")
                    data = txt.encode("utf-8")
                zout.writestr(item, data)
            zout.writestr("xl/JDEData.bin", parts["bin"])
        os.replace(tmp, path)
    except Exception as e:
        # 临时文件清理：随后必定 raise，清理失败只留一个 .__wpsfix__ 残片。
        with contextlib.suppress(OSError):
            if os.path.exists(tmp):
                os.remove(tmp)
        # B4：必须抛出，让上层感知“宏回注失败”，从而放弃替换、保留原始文件，
        # 而不是把“回注失败、无宏”的临时文件 os.replace 覆盖到原始文件上。
        raise RuntimeError(f"回注 WPS 宏失败（宏可能丢失）：{e}")

# 备份保留策略（2026-09-02 全检 P1-5）。
#   原 keep=10：在「每天跑一次 + 偶尔保存配置」的频率下，回滚窗口只有 5~7 天；
#   用户隔一周发现数据错了，备份已被轮转删除，等于没有备份。
#   改为 **份数与总容量双重上限，先到先删**：
#     · 份数 30 —— 覆盖约一个月的日常使用；
#     · 总容量 2 GB —— 单个汇总表动辄数 MB~数十 MB，纯按份数在超大文件上会吃掉整块磁盘；
#     · 地板 5 —— 两个上限再怎么触发，也至少留 5 份，绝不清空（清空 = 备份形同虚设）。
AUTO_BACKUP_KEEP = 30
AUTO_BACKUP_MAX_TOTAL_BYTES = 2 * 1024 * 1024 * 1024
AUTO_BACKUP_MIN_KEEP = 5


def _backup_template_before_write(path: str) -> str | None:
    """写模板前自动备份（时间戳命名）到同目录 backups/ 子目录。

    保留策略见 AUTO_BACKUP_KEEP / AUTO_BACKUP_MAX_TOTAL_BYTES（份数与总容量双上限）。
    返回备份路径；任何失败返回 None 且静默（备份失败不得阻断主写操作）。"""
    try:
        if not path or not os.path.exists(path):
            return None
        d = os.path.dirname(os.path.abspath(path))
        bk = os.path.join(d, "backups")
        os.makedirs(bk, exist_ok=True)
        ts = datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        name, ext = os.path.splitext(os.path.basename(path))
        dst = os.path.join(bk, f"{name}.自动备份_{ts}{ext}")
        shutil.copy2(path, dst)
        _rotate_auto_backups(bk, name)
        return dst
    except Exception:
        return None


def _rotate_auto_backups(bk_dir: str, name_prefix: str, keep: int | None = None,
                         marker: str = "自动备份") -> None:
    """轮转同名前缀的备份：先按份数、再按总容量，但永不低于最小保留份数。

    文件按名倒序 = 时间倒序（文件名含 %Y%m%d-%H%M%S-%f 时间戳），
    因此**从列表尾部删**删的就是最老的。
    【2026-09-02 全检 P1-5 半项】增加 marker 参数：预运行备份（.预运行_）
    复用同一轮转逻辑，但独立于 .自动备份_ 池、份数上限更小。
    """
    keep = AUTO_BACKUP_KEEP if keep is None else keep
    # 轮转是**纯 housekeeping**：备份此刻已成功落盘（本函数返回值不参与任何判定），
    # 轮不过去只意味着多留几份旧备份，且下一次调用会重试。抑制整段即可 —— 留痕
    # 反而会在每次保存时刷屏，把真告警淹掉。
    with contextlib.suppress(Exception):
        pat = f"{name_prefix}.{marker}_"
        files = [f for f in os.listdir(bk_dir)
                 if f.startswith(pat) and f.lower().endswith(".xlsm")]
        files.sort(reverse=True)

        def _drop(f: str) -> bool:
            try:
                os.remove(os.path.join(bk_dir, f))
                return True
            except Exception:
                return False

        # 1) 份数上限
        for old in files[keep:]:
            if _drop(old):
                files.remove(old)

        # 2) 总容量上限：从最老往回删，直到总大小回落或触到地板
        while len(files) > AUTO_BACKUP_MIN_KEEP:
            total = 0
            for f in files:
                try:
                    total += os.path.getsize(os.path.join(bk_dir, f))
                except OSError:
                    pass
            if total <= AUTO_BACKUP_MAX_TOTAL_BYTES:
                break
            oldest = files.pop()
            if not _drop(oldest):
                break       # 删不动（被占用/只读）就停，避免死循环


# 【2026-09-02 全检 P1-5 半项】预运行备份保留份数：独立于 .自动备份_ 池，
# 只为「整轮跑废了回到运行前」这一个场景服务，5 份足够覆盖最近 5 次逐轮运行。
PRERUN_BACKUP_KEEP = 5


def _backup_template_prerun(path: str) -> str | None:
    """逐轮运行首轮前另存一份 .预运行_ 快照（独立于 .自动备份_ 轮转池）。

    ## 为什么自动备份不够、非要单设预运行池
      .自动备份_ 是「每次写盘前」的滚动快照，保留 30 份、按份数+总容量轮转。
      逐轮一次运行会对同一文件写盘多次，跑完后 .自动备份_ 里全是**运行中途**
      的状态——想回到「本次运行开始前」的那一份，早已被轮转挤掉。
      .预运行_ 独立命名、独立轮转（keep=5），保证任何时刻都有最近 5 次运行的
      干净起点可回滚。

    返回备份路径；失败返回 None（调用方告警后继续，写盘仍有 .自动备份_ 兜底）。
    """
    try:
        if not path or not os.path.exists(path):
            return None
        d = os.path.dirname(os.path.abspath(path))
        bk = os.path.join(d, "backups")
        os.makedirs(bk, exist_ok=True)
        ts = datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        name, ext = os.path.splitext(os.path.basename(path))
        dst = os.path.join(bk, f"{name}.预运行_{ts}{ext}")
        shutil.copy2(path, dst)
        _rotate_auto_backups(bk, name, keep=PRERUN_BACKUP_KEEP, marker="预运行")
        return dst
    except Exception:
        return None


def _openpyxl_changed_parts(tmp_path: str, orig_names: set[str]) -> dict[str, bytes]:
    """从 openpyxl 写出的临时文件中，挑出「可安全回注原包」的部件。

    ## 为什么是这三个前缀（缺一不可）

    openpyxl 的输出是**自洽集合**：worksheet 里的 cell 通过 ``style_id`` 引用
    ``styles.xml``、通过字符串下标引用 ``sharedStrings.xml``。三者必须**同批**
    替换——只换 worksheets 会让 style_id 指向旧 styles.xml 的越界下标，
    典型症状是再次打开时 ``_cell_styles[style_id]`` 抛 IndexError（本轮修复
    过程中实测复现）。

    ## 为什么刻意排除 workbook.xml / [Content_Types].xml / 各 .rels

    这三类是**注册表**：登记了 drawings / charts / media / externalLinks 的
    Override 与关系。openpyxl 不认识这些部件，会生成一份「不登记它们」的版本。
    一旦回注，图表与图片的文件虽仍在包内却失去注册关系，WPS 打不开或图表消失；
    externalLinks 失去引用则跨簿公式退化为 #REF!。
    **保留原包的注册表，遗留部件就能继续生效。**

    【2026-09-02 待办轮 P0-A 残余·真机探针实证】``xl/worksheets/_rels/`` 同样是
    注册表——它以 ``xl/worksheets/`` 开头，曾被本白名单**误当数据部件回注**，
    原包的 drawing / vml / comments 关系被 openpyxl 的空 rels 覆盖：
    legacyDrawing r:id 悬空 → WPS 打开后全部 Shapes 归零（天气查询 5→0、
    _WeatherConfig 41→0，纯 openpyxl 反而保住 41）。故 rels 一律排除，
    交由 ``_restore_sheet_rel_refs`` 在 sheet XML 层恢复引用。

    workbook.xml 保留原包还有一层收益：它承载 ``<externalReferences>``，
    正是日报表↔汇总表跨簿联动的登记处。本场景只改单元格值，不改工作表名与顺序，
    因此不回注它是安全的。

    另注：只取原包中 **已存在** 的部件（原包没有的一律不新增），避免凭空引入
    openpyxl 臆造的条目。
    """
    # 允许回注的前缀：数据三件套，必须同批替换以维持 openpyxl 自洽性。
    # 【P0-A 残余】`xl/worksheets/_rels/` 虽以该前缀开头，但属关系注册表，
    # 必须保留原包版本（见上方 docstring），命中 _rels 一律跳过。
    ALLOWED_PREFIX = (
        "xl/worksheets/",
        "xl/sharedStrings.xml",
        "xl/styles.xml",
    )
    out: dict[str, bytes] = {}
    try:
        with zipfile.ZipFile(tmp_path) as z:
            for name in z.namelist():
                if "/_rels/" in name or name.endswith("/_rels"):
                    continue
                if name in orig_names and name.startswith(ALLOWED_PREFIX):
                    out[name] = z.read(name)
    except Exception as e:
        raise RuntimeError(f"读取 openpyxl 输出失败：{e}")
    return out


# ---- sheet XML 关系引用恢复（2026-09-02 待办轮 P0-A 残余） ----

# CT_Worksheet 子元素的 schema 顺序（仅与本恢复逻辑相关的部分）。
# 引用元素必须插在「其 schema 后继」之前，否则 Excel/WPS 判文件损坏进修复模式。
_SHEET_REF_ORDER = ("hyperlinks", "drawing", "legacyDrawing", "legacyDrawingHF",
                    "picture", "oleObjects", "controls", "webPublishItems",
                    "tableParts", "extLst")
# 自闭合引用元素：openpyxl 会丢/错位重写它们，需以原包为准恢复
_SHEET_SELF_CLOSING_REFS = ("drawing", "legacyDrawing", "legacyDrawingHF", "picture")
# 块级引用元素：整块以原包为准替换
_SHEET_BLOCK_REFS = ("hyperlinks",)


def _restore_sheet_rel_refs(orig_path: str, replacements: dict[str, bytes]) -> None:
    """把原包 worksheet XML 的「关系引用元素」恢复进 openpyxl 重写的 sheet XML。

    【2026-09-02 待办轮 P0-A 残余·真机探针实证】zip 原地替换保住了部件本体与
    原包 rels，但 openpyxl 重写的 sheet XML 会丢掉 ``<drawing>/<picture>`` 引用、
    并带上它自己编号的 ``<legacyDrawing>``——r:id 与**保留的原包 rels** 不匹配
    时同样悬空，WPS 打开即全表 Shapes 归零（实测：天气查询 5→0、
    _WeatherConfig 41→0；纯 openpyxl 反而因 rels 自洽保住 41）。

    本函数以**原包 sheet XML 为准**恢复引用元素（沿用原 r:id，与保留的原包
    rels 严格对应）；openpyxl 写入的同名元素先移除再回插。恢复后由
    ``_verify_sheet_refs`` 在合并包上做引用级硬校验，不过即中止写盘。

    直接就地修改 ``replacements`` 中 worksheet 部件的字节值。
    """
    def _remove_refs(xml: bytes) -> bytes:
        """剥掉 worksheet 部件里指向**旧部件**的引用元素（合并前清理）。

        自闭合与成对两种写法都要处理：只处理自闭合会漏掉带子节点的块，
        残留引用会让 WPS 打开时报"部件损坏"。
        """
        for tag in _SHEET_SELF_CLOSING_REFS:
            xml = re.sub(rb"<%s\b[^>]*/>" % tag.encode(), b"", xml)
        for tag in _SHEET_BLOCK_REFS:
            xml = re.sub(rb"<%s\b.*?</%s\s*>" % (tag.encode(), tag.encode()),
                         b"", xml, flags=re.DOTALL)
        return xml

    def _insert_ordered(xml: bytes, tag: str, payload: bytes) -> bytes:
        """把 payload（tag 元素/块）插到其 schema 后继首次出现之前。"""
        idx = _SHEET_REF_ORDER.index(tag)
        for succ in _SHEET_REF_ORDER[idx + 1:]:
            m = re.search(rb"<%s\b" % succ.encode(), xml)
            if m:
                pos = m.start()
                return xml[:pos] + payload + xml[pos:]
        pos = xml.rfind(b"</worksheet>")
        if pos == -1:
            return xml          # 结构异常：交由 _verify_sheet_refs 中止
        return xml[:pos] + payload + xml[pos:]

    try:
        with zipfile.ZipFile(orig_path) as z:
            orig_names = set(z.namelist())
            for name in list(replacements):
                if not (name.startswith("xl/worksheets/") and name.endswith(".xml")):
                    continue
                if name not in orig_names:
                    continue
                orig_xml = z.read(name)
                new_xml = replacements[name]
                # 原包根元素若声明了 r namespace，则新包根元素也必须声明。
                # 注意根元素定位不能按第一个 ">" 切——那会截到 <?xml ...?> 声明头
                # （2026-09-02 实测踩坑：声明头里没有 xmlns:r，导致补救永不触发、
                # r:id 悬空、TextBox 渲染不出来）。
                def _root_tag(xml: bytes) -> bytes:
                    i = xml.find(b"<worksheet")
                    if i == -1:
                        return b""
                    j = xml.find(b">", i)
                    return xml[i:j] if j != -1 else b""
                root_orig = _root_tag(orig_xml)
                root_new = _root_tag(new_xml)
                if b"xmlns:r=" in root_orig and b"xmlns:r=" not in root_new:
                    new_xml = new_xml.replace(
                        b"<worksheet ", b'<worksheet xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" ',
                        1)
                new_xml = _remove_refs(new_xml)
                # 自闭合引用：从原包逐个恢复（schema 中同名元素至多一个）
                for tag in _SHEET_SELF_CLOSING_REFS:
                    m = re.search(rb"<%s\b[^>]*/>" % tag.encode(), orig_xml)
                    if m:
                        new_xml = _insert_ordered(new_xml, tag, m.group(0))
                # 块级引用：原包有则整块替换
                for tag in _SHEET_BLOCK_REFS:
                    m = re.search(rb"<%s\b.*?</%s\s*>" % (tag.encode(), tag.encode()),
                                  orig_xml, flags=re.DOTALL)
                    if m:
                        new_xml = _insert_ordered(new_xml, tag, m.group(0))
                replacements[name] = new_xml
    except Exception as e:
        raise RuntimeError(f"恢复 worksheet 关系引用失败（已中止写盘）：{e}")


def _verify_sheet_refs(orig_path: str, final_path: str) -> None:
    """引用级硬闸门：合并包中每个 sheet XML 的 r:id / r:embed 必须能在该
    sheet 的**原包 rels** 中解析；原包存在的引用元素在合并包中必须仍在。
    任一不满足即 raise（调用方中止写盘，原始文件未被修改）。"""
    with zipfile.ZipFile(orig_path) as zo, zipfile.ZipFile(final_path) as zf:
        final_names = set(zf.namelist())
        rid_re = re.compile(rb'(?:r:id|r:embed)="([^"]+)"')
        for name in zf.namelist():
            if not (name.startswith("xl/worksheets/") and name.endswith(".xml")):
                continue
            final_xml = zf.read(name)
            rids = set(rid_re.findall(final_xml))
            if not rids:
                continue
            rel_name = name.replace("xl/worksheets/", "xl/worksheets/_rels/") + ".rels"
            valid = set()
            if rel_name in final_names:
                rels_xml = zf.read(rel_name)
                valid = set(re.findall(rb'Id="([^"]+)"', rels_xml))
            dangling = sorted(r for r in rids if r not in valid)
            if dangling:
                raise RuntimeError(
                    "sheet %s 存在 %d 个悬空 r:id（%s，rels=%s），已中止写盘"
                    % (name, len(dangling),
                       "、".join(d.decode() for d in dangling[:5]),
                       "有" if rel_name in final_names else "缺失"))
            if name in zo.namelist():
                orig_xml = zo.read(name)
                for tag in _SHEET_SELF_CLOSING_REFS:
                    o = re.search(rb"<%s\b[^>]*/>" % tag.encode(), orig_xml)
                    if o and not re.search(rb"<%s\b" % tag.encode(), final_xml):
                        raise RuntimeError(
                            f"sheet {name} 的 <{tag}> 引用恢复失败，已中止写盘")


def _save_xlsm_preserve_macro(wb: Any, path: str) -> None:
    """等价 wb.save(path)，但保全 WPS JS 宏 **与全部其它 OOXML 部件**。

    【2026-09-02 全检 P0-A 根因修复】

    旧实现用 ``wb.save()`` 让 openpyxl **重建整个 OOXML 包**，openpyxl 不认识的
    部件（xl/drawings/*、xl/charts/*、xl/media/*、xl/externalLinks/*、
    数据透视表、VML 控件）被整包丢弃，且无任何告警。实测本项目样本：
    68 部件 → 36 部件，丢失 32 个；其中 externalLinks 丢失会让日报表与汇总表
    的跨簿公式整体退化为 #REF!。由于随后 run_core 的 wb.Save 会把该状态二次
    持久化，用户数天后才发现，而备份（当时保留 10 份，现为 30 份/2GB）早已轮转。

    新实现改为 **zip 原地替换**：以原始包为基础，只把 openpyxl 变更的
    数据类部件（worksheets / sharedStrings）注入回去，其余部件原样拷贝——
    图表、图片、外部链接、批注、透视表 100% 保全。

    步骤：
      1) 先抽取原始宏部件（此时 path 尚未被覆盖）；
      2) openpyxl 写到临时文件（不碰原始文件），挑出变更的数据部件；
      3) 以原始包为基础做 zip 原地替换（其余部件原样拷贝）；
      4) 部件集合校验（历史遗留，当前流程下恒过，见 :543 处注释）：
         真正的保全性硬闸门是 4b 的引用级校验 ``_verify_sheet_refs``；
      5) 宏回注，最后 os.replace 原子替换。
    任意一步失败都不会破坏原始文件（原始始终完好直到最后一步）。"""
    # P0 安全加固：写前自动备份（时间戳命名，存同目录 backups/；保留策略
    # 份数 30 / 总量 2GB / 至少 5 份，见 AUTO_BACKUP_KEEP 等常量）
    bk = _backup_template_before_write(path)
    if bk:
        _disk_log(f"写前自动备份：{bk}\n")
    else:
        _disk_log("! 写前自动备份失败（不影响主写操作）\n")
    parts = _capture_wps_macro_parts(path)

    # 步骤 1：记录原始部件集合（供 _openpyxl_changed_parts 限定回注范围，
    # 并作为步骤 4 冗余校验的基准——该校验当前恒过，见步骤 4 处注释）
    try:
        with zipfile.ZipFile(path) as z:
            orig_names = set(z.namelist())
    except Exception as e:
        raise RuntimeError(f"读取原始模板失败（文件损坏或已被占用）：{e}")

    tmp = path + ".__wbsave__"
    try:
        if os.path.exists(tmp):
            os.remove(tmp)
        wb.save(tmp)                          # openpyxl 写到临时文件，不直接覆盖原始
        replacements = _openpyxl_changed_parts(tmp, orig_names)
        if not replacements:
            raise RuntimeError(
                "openpyxl 未产出任何可回注的数据部件，已放弃写盘（原始文件未被修改）")
        # 【2026-09-02 待办轮 P0-A 残余】恢复 worksheet 关系引用（drawing/
        # legacyDrawing/picture/hyperlinks 以原包为准回插，r:id 对齐原包 rels）
        _restore_sheet_rel_refs(path, replacements)
        # 步骤 3：以原始包为基础原地替换 —— 非白名单部件全部原样拷贝
        # 【A16/C32 修复 · P2】局部头损坏的包（central directory 仍可读，
        # 步骤 1 的 namelist 护栏拦不住）会在这里透读成员时炸出**裸**
        # zipfile.BadZipFile("Bad magic number...")，绕过步骤 1 的中文护栏，
        # 英文原文直达调用方（Web config 读取表现为 500 + 英文）。纳入防护：
        # 坏包/被占用统一抛中文 RuntimeError；tmp 清理与「原始文件不被二次
        # 破坏」语义由下方既有 except Exception 块保证（os.replace 尚未执行）。
        try:
            with zipfile.ZipFile(path) as zin, \
                    zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
                for item in zin.infolist():
                    data = replacements.get(item.filename)
                    zout.writestr(item, zin.read(item.filename) if data is None else data)
        except (zipfile.BadZipFile, PermissionError) as e:
            raise RuntimeError(
                f"读取原始模板失败（文件损坏或已被占用）：{e}") from e
        # 步骤 4：部件集合校验 —— 保全性闸门。
        # 【C30a 澄清 · P2】本检查在当前流程下**结构上恒真、不会中止**：
        # 步骤 3 以**原包为基底**遍历 zin.infolist() 写出，新包部件集合
        # new_names 恒 ⊇ orig_names，故 lost = orig_names - new_names 恒为空
        # （实测：wb 删工作表后写回不中止，被删表部件被原包数据静默还原，
        # 最终包仍 29 部件）。它真正起过作用的历史阶段是「openpyxl 重建
        # 整个包」的旧实现（那时确会丢部件）；改为 zip 原地替换后，部件
        # 保全由基底遍历本身保证，本退化为一道**冗余的深度防线**。
        # 有意保留而不删：零风险，且万一日后有人改回非基底遍历的写出结构，
        # 它仍能兜底。真正的硬闸门是下方 _verify_sheet_refs（引用级：
        # 直接构造悬空 r:id 会正确 raise，已验证）。
        # ⚠ 不要据此断言「删表会被本检查拦截」——不会；也不要为让它能拦截
        # 而改基底结构（那需要真机回归保全 Shapes/外链，风险不成比例）。
        with zipfile.ZipFile(tmp) as z:
            new_names = set(z.namelist())
        lost = sorted(orig_names - new_names)
        if lost:
            raise RuntimeError(
                "写回将丢失 %d 个部件（已中止，原始文件未被修改）：%s"
                % (len(lost), "、".join(lost[:8]) + ("…" if len(lost) > 8 else "")))
        # 步骤 4b：【2026-09-02 待办轮】引用级硬闸门——部件在但引用悬空
        # （图形孤儿化）同样不许落盘。
        _verify_sheet_refs(path, tmp)
        _restore_wps_macro_parts(tmp, parts)  # 宏回注进临时文件（内部 tmp2+replace）
        os.replace(tmp, path)                 # 原子替换原始文件
    except Exception:
        # 临时文件清理：随后必定 raise，清理失败只留一个 .__wbsave__ 残片。
        with contextlib.suppress(OSError):
            if os.path.exists(tmp):
                os.remove(tmp)
        raise
