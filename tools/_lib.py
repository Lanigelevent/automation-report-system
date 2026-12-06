"""工具脚本的公共辅助（两类收敛，同一份单源）。

**① 联调构造器**（2026-10-07 审查 M11 收口）：此前 ``multipart`` 在 4 个 verify/uat
脚本里逐字复制（仅随机边界前缀不同）、``make_xlsx`` 两两同型。收敛到本模块后：
multipart 边界的唯一性由 uuid 保证（前缀差异本是冗余），xlsx 构造统一走 ``xlsx_bytes``。

**② 守卫脚手架**（§128 轮 · 台账 N5）：「打一行结果 + 累加计数 + 末尾据此定退出码」
这套脚手架此前在**四个**脚本里逐字相同地各写一份（``_verify_api_routes`` /
``_verify_spec_hiddenimports`` / ``_verify_spec_paths`` / ``tests/verify_exe_pyz``），
``_read`` 又在**三个**守卫里各写一份（``_verify_ci_forms`` / ``_verify_pinned_deps`` /
``_verify_requirements_lock``）。⇒ 「同一语义两处实现」是本仓红线（N2 列字母、N3 死码
级联两轮的同型教训）：改一处忘改别处 ⇒ 守卫之间出现**只有某一个会红**的分裂口径，
而这正是最难查的假绿。

刻意保守（②只搬"没有业务语义的部分"）
--------------------------------------
* 打印格式**逐字保留**：``"  PASS  %s"`` / ``"  FAIL  %s  -> %s"`` / ``"  SKIP  %s"``。
* 各脚本末尾的「----- 结果：N PASS / M FAIL [/ K SKIP] -----」仍由**各自**打印
  —— 分量个数与措辞不同（spec_paths 有 SKIP、exe_pyz 的 SKIP 走退出码 2），
  把它们也"统一"掉就是**改行为**，不在收敛范围内。
* 退出码口径不变：``FAIL > 0 ⇒ 1``（``rc()``）。
⇒ 因此②有一次可机检的等价判据：**同一份仓库、收敛前后各跑一遍，stdout 必须逐字节相同**
  （对拍基线 ``logs/_s128_n5/*.out``；判别力变异实证 ``logs/_s128_mutate_n5.py``）。

``read_text`` 为什么默认"缺文件即抛"
------------------------------------
原先 ``_verify_ci_forms.py`` 的 ``_read`` **不带**存在性判断（缺文件 ⇒
``FileNotFoundError``，响亮）；另两份**带** ``isfile`` 判断（缺文件 ⇒ 返回空串）。
⇒ 合并时取**严**的那份做默认，把宽松做成显式选项 ``required=False``：让"文件不见了"
静默变成空文本，正是本仓最忌的**假绿通道**（守卫拿到空串 ⇒ 挑不出不符项 ⇒
"没有失败"被读成"通过"）。

用法（tools/ 下的脚本）：``import _lib`` —— 脚本以 ``py -3 tools/xxx.py``
运行时 sys.path[0] 即 tools/，可直接导入；孤儿闸门不扫 ``_lib`` 前缀。
⚠ ``tests/`` 下的脚本手跑时 sys.path[0] 是 tests/ ⇒ 需先自举 tools/ 到 sys.path
（见 ``tests/verify_exe_pyz.py`` 的 ``_bootstrap_tools_path``）。
"""
from __future__ import annotations

import contextlib
import io
import os
import re
import time
import uuid


def multipart(fields: dict, filename: str, content: bytes,
              tag: str = "lib") -> tuple[bytes, str]:
    """构造 multipart/form-data 请求体（联调脚本直接 POST 用）。

    返回 (body, Content-Type)。boundary 唯一性由 uuid 保证；``tag`` 仅保留
    便于日志辨识的习惯，不参与唯一性。
    """
    b = "----%s%s" % (tag, uuid.uuid4().hex)
    out = io.BytesIO()
    for k, v in fields.items():
        out.write(("--%s\r\nContent-Disposition: form-data; name=\"%s\"\r\n\r\n%s\r\n"
                   % (b, k, v)).encode("utf-8"))
    out.write(("--%s\r\nContent-Disposition: form-data; name=\"file\"; filename=\"%s\"\r\n"
               "Content-Type: application/octet-stream\r\n\r\n" % (b, filename)).encode("utf-8"))
    out.write(content)
    out.write(("\r\n--%s--\r\n" % b).encode("utf-8"))
    return out.getvalue(), "multipart/form-data; boundary=%s" % b


def xlsx_bytes(headers, rows) -> bytes:
    """最小 xlsx 字节流（openpyxl 惰性导入：不需要它的脚本不付出导入成本）。"""
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(list(headers))
    for r in rows:
        ws.append(list(r))
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# --------------------------------------------------------------------------- #
# ② 守卫脚手架（§128 轮 · 台账 N5）
#
# ⚠ 计数是**模块级**的：本模块导入一次 ⇒ 全进程一份 PASS/FAIL/SKIP，与收敛前
#   "各脚本自己那份 global" 同构（一个进程只跑一个守卫的 main）。
#   正因为跨模块共享，`read_text` 等**不得**依赖调用方的模块命名空间。
# --------------------------------------------------------------------------- #
#: 三类结果的计数
PASS = 0
FAIL = 0
SKIP = 0


def ok(msg: str) -> None:
    """记一条通过并打印（格式与收敛前逐字相同）。"""
    global PASS
    PASS += 1
    print("  PASS  %s" % msg)


def bad(msg: str, detail: str = "") -> None:
    """记一条失败并打印（``detail`` 为判据拿到的实际值 / 缺失项）。"""
    global FAIL
    FAIL += 1
    print("  FAIL  %s  -> %s" % (msg, detail))


def skip(msg: str) -> None:
    """记一条**显式跳过**（环境缺失不是通过；调用方须自行把 rc 定成非 0）。"""
    global SKIP
    SKIP += 1
    print("  SKIP  %s" % msg)


def counts() -> tuple[int, int, int]:
    """当前 ``(PASS, FAIL, SKIP)`` —— 脚本末尾打摘要 / 定退出码用。"""
    return PASS, FAIL, SKIP


def rc() -> int:
    """统一退出码口径：有 FAIL ⇒ 1，否则 0（⚠ 不含"SKIPPED ⇒ 2"那类脚本自定义）。"""
    return 1 if FAIL else 0


def reset() -> None:
    """计数归零（只给 ``quiet()`` 与守卫自检用；正常脚本一次跑完就退出，不需要）。"""
    global PASS, FAIL, SKIP
    PASS = FAIL = SKIP = 0


@contextlib.contextmanager
def _muted():
    """把 stdout 导进内存（自检里"跑判据但别刷屏"）。"""
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        yield buf


def quiet(fn) -> tuple[int, int]:
    """静音执行 ``fn()``，返回它**本次产生的** ``(pass, fail)`` 增量，随后恢复原计数。

    给守卫的 ``--selftest`` 用：自检要"注入缺陷 ⇒ 判据必须判红"，但不能把自检的
    计数混进外层摘要 ⇒ 存快照、清零、跑、取数、还原。收敛前这段逻辑在
    ``_verify_api_routes.py::selftest.case`` 与 ``_verify_spec_hiddenimports.py::
    _run_derivation`` 里各写了一份（逐字同构）。
    """
    before = counts()
    reset()
    with _muted():
        fn()
    p, f, _s = counts()
    global PASS, FAIL, SKIP
    PASS, FAIL, SKIP = before
    return p, f


def read_text(path: str, required: bool = True) -> str:
    """读文本文件。``required=True``（默认）缺文件即抛 ⇒ **不静默降级成空串**。

    ⚠ 编码取 ``utf-8`` + ``errors="replace"``：守卫读的是配置/清单/CI 文本，
      遇到个别坏字节不该整块崩（崩与红不可分）；但**文件不存在**是另一回事，
      那是"判定根本没发生" ⇒ 必须响亮（见模块文档串）。
    """
    if not os.path.isfile(path):
        if required:
            raise FileNotFoundError("守卫要读的文件不存在：%s" % path)
        return ""
    with open(path, encoding="utf-8", errors="replace") as fh:
        return fh.read()


def read_rel(root: str, rel: str, required: bool = False) -> str:
    """读 `root` 下的相对路径 `rel`（清单里用正斜杠书写，内部转 `os.sep`）。

    收敛前这段在 `_verify_engine_modes` / `_verify_runbook_anchors` /
    `_verify_semantic_fields` / `_verify_status_labels` **四个守卫里逐字相同**地各写一份。
    ⚠ 默认取**宽松**档（缺文件 ⇒ 空串）是**逐字保留**四处既有口径，不是推荐口径；
      已实测四处对"文件全部不在场"都由各自判据判红（`--root` 指空目录 ⇒ rc=1 四处全红）
      ⇒ 宽松在这里不构成假绿通道。新写的守卫请用 `read_text`（默认严）。
    """
    return read_text(os.path.join(root, rel.replace("/", os.sep)), required=required)


def _fmt_mtime(ts: float) -> str:
    """把 mtime 打成可读时间（本地时区，秒级——判据只用它做展示与排序依据）。"""
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts))


def newest_file_mtime(path: str, exts: tuple[str, ...] = (".py",)) -> tuple[float, str] | None:
    """返回 ``path``（**文件或目录树**）下指定后缀文件的最新 mtime 与展示名。

    为什么需要它（§326）：覆盖率守卫只读产物里的**数值**，从不问「这份产物是不是
    当前代码跑出来的」。谁手工跑过一次留下 `coverage-main.json`，之后改了 `src/**`
    却没重跑 ⇒ 守卫拿**过期数值**判 PASS ⇒ 「绿着但已失去判别力」。本函数提供
    「这批源码最后一次被改动是什么时候」这个事实，供 `artifact_staleness` 比对。

    * ``path`` 是文件 ⇒ 只判它自己（后缀不符则返回 ``None``）；
    * ``path`` 是目录 ⇒ 递归扫（跳过 ``__pycache__``）。

    找不到（路径不存在 / 目录下没有匹配后缀）⇒ ``None``。**不猜**一个假时间：
    猜出来的时间会让调用方把「没数据」读成「很旧」或「很新」，两种都是假绿。
    """
    if os.path.isfile(path):
        if not path.endswith(exts):
            return None
        try:
            return os.path.getmtime(path), os.path.basename(path)
        except OSError:
            return None
    if not os.path.isdir(path):
        return None
    newest: tuple[float, str] | None = None
    for dirpath, dirnames, filenames in os.walk(path):
        dirnames[:] = [d for d in dirnames if d != "__pycache__"]
        for name in filenames:
            if not name.endswith(exts):
                continue
            full = os.path.join(dirpath, name)
            try:
                ts = os.path.getmtime(full)
            except OSError:
                continue
            if newest is None or ts > newest[0]:
                newest = (ts, os.path.relpath(full, os.path.dirname(path) or "."))
    return newest


def artifact_staleness(artifact: str, source: str, root: str,
                       exts: tuple[str, ...] = (".py",)) -> tuple[bool, str]:
    """产物是否**过期**：存在比它更新的被覆盖源码 ⇒ 过期。

    :return: ``(stale, 说明)`` —— 说明永远是一句可打印的话（``stale=False`` 时也给出依据）。

    **fail-closed**：产物不存在 / ``source`` 不存在 / ``source`` 下扫不到源码，
    一律 ``stale=True``。理由：这几种情况下都**无法确认**产物代表当前代码，
    而「无法确认」被读成「没问题」正是本仓最忌的假绿通道。

    判据只用 mtime（**不读源码文本** ⇒ 符合 ADR-6「行为/数据级判据优先」）。
    """
    if not os.path.isfile(artifact):
        return True, "产物不存在：%s（无法确认它代表当前代码）" % artifact
    full = source if os.path.isabs(source) else os.path.join(root, source)
    if not os.path.exists(full):
        return True, "被覆盖范围不存在：%s（无法确认产物新鲜度）" % source
    newest = newest_file_mtime(full, exts)
    if newest is None:
        return True, ("被覆盖范围下没有 %s 文件：%s（无法确认产物新鲜度）"
                      % ("/".join(exts), source))
    src_ts, src_rel = newest
    try:
        art_ts = os.path.getmtime(artifact)
    except OSError as exc:
        return True, "读不到产物 mtime：%s（%r）" % (artifact, exc)
    if src_ts > art_ts:
        return True, ("产物已过期：%s（%s）比被覆盖源码 %s（%s）更旧 "
                      "⇒ 其中的数值不代表当前代码"
                      % (os.path.basename(artifact), _fmt_mtime(art_ts),
                         src_rel, _fmt_mtime(src_ts)))
    return False, ("产物比被覆盖源码新（%s >= %s，最新源码 %s）"
                   % (_fmt_mtime(art_ts), _fmt_mtime(src_ts), src_rel))


def release_date_parts(version: str) -> tuple[int, int, int] | None:
    """取「发布版本段」= 版本号的**前三段**并转成整数；解析不出 ⇒ ``None``（不猜）。

    为什么按**数值**而不是按字符串比（§161 轮踩实的老坑，本轮第一次露头）：
    exe 的 ``FileVersion`` 是 Windows 的**数值四段**（``FixedFileInfo.filevers``），
    存不下前导零 ⇒ 语义源 ``2026.11.01`` 打进 exe 必然变成 ``2026.11.1.HHMM``。
    按字符串比前三段 ⇒ ``"1" != "01"`` ⇒ **两个守卫同时假红**（同一版本号被判成"漂移"）。
    ⇒ 唯一正确的口径是**数值相等**；本函数把这一条收在一处（`_verify_exe_icon` 与
      `_verify_dist_freshness` 都用它），免得"只有一个守卫会红"的分裂口径再长出来。
    ⚠ 第四段（构建时分）**不参与**比对，所以这里只取前三段。
    """
    parts = (version or "").strip().split(".")
    if len(parts) < 3:
        return None
    out: list[int] = []
    for p in parts[:3]:
        if not p.isdigit():          # 空串 / 负号 / 字母统统算解析失败
            return None
        out.append(int(p))
    return (out[0], out[1], out[2])


def same_release_date(exe_version: str, source_version: str) -> bool | None:
    """exe 的版本段与语义版本源的**发布段**是否同一版本；任一侧读不出 ⇒ ``None``。

    ``None`` 是**第三态**，调用方必须显式处置（判 SKIP 或判红），不许当成"通过"——
    与铁律 2「没验的不能写成验过」同口径。
    """
    a = release_date_parts(exe_version)
    b = release_date_parts(source_version)
    if a is None or b is None:
        return None
    return a == b


#: 版本号（`年.月.日[.时分]`）的正则片段。**月/日都是 1~2 位**，不是固定两位。
#: 为什么不能写成 ``\d{4}\.\d{2}\.\d{2}``（§161 轮同日第二次露头，同一根因的第二形态）：
#: 发版号有两种真实写法 —— 语义源侧**补零**（``2026.11.01``，给人读）、exe/产物名侧**不补零**
#: （``2026.11.1`` / ``发布说明_2026.11.1.1214.md``，Windows 数值段存不下前导零）。
#: 按"两位"写的正则对 ``2026.11.1`` **一个都匹配不到** ⇒ 版本指针对账、"最近正式发版"解析、
#: 端到端判别力脚本全部**静默失明**（命中数 0 ⇒ "没有声明要检查"被读成"全部一致"），
#: 而 ``_verify_doc_meta`` 自己照样打 PASS —— 正是本仓最忌的**假绿**。
#: ⇒ 所有"从文本里抠版本号"的地方一律用本片段；判别力由台账 N13 的 ``live_hits ≥ 1`` 钉住
#:   （命中数掉到 0 就判红，"没人命中"永远不等于"没问题"）。
VER_SEG = r"\d{4}\.\d{1,2}\.\d{1,2}(?:\.\d+)?"


def version_segments(version: str) -> tuple[int, ...] | None:
    """把版本号整串转成整数元组（段数不限）；任一段非纯数字 ⇒ ``None``（不猜）。

    与 :func:`release_date_parts` 的关系：那个只取**前三段**（发布版本段，用于"exe ⇄ 源码
    同一版"判定），本函数取**全部段**（用于"文档抄件 ⇄ 单一源同一版"判定）。
    两者共用同一条口径：**版本号按数值比，不按字符串比**。
    """
    parts = (version or "").strip().split(".")
    if not parts or parts == [""]:
        return None
    out: list[int] = []
    for p in parts:
        if not p.isdigit():
            return None
        out.append(int(p))
    return tuple(out)


def same_version(left: str, right: str) -> bool | None:
    """两个版本号是否**数值同一**（``2026.11.01`` ⇄ ``2026.11.1`` 算同一版）；读不出 ⇒ ``None``。

    为什么文档侧也要数值比（§161 轮，A15 的第二形态）：语义版本有两种真实写法
    （人读的补零形 ``2026.11.01`` / 产物名与 exe 的不补零形 ``2026.11.1``），
    文档抄件用哪一种都**不算漂移**；用 ``==`` 比就会在跨零点/日号 <10 那天把**自己刚写对的行**
    判红。反过来，数值比仍然会咬住真漂移（``2026.10.31`` ⇄ ``2026.11.1`` 元组不等）。
    """
    a = version_segments(left)
    b = version_segments(right)
    if a is None or b is None:
        return None
    return a == b


#: 发布说明所在的目录（**相对仓库根**）。写侧（凭据快照）与读侧（对账守卫）都必须用这一份。
NOTE_DIR_REL = os.path.join("records", "releases")

#: `records/releases/` 下发布说明的文件名形态：``发布说明_<版本号>[.<构建号>][_后缀].md``。
#: 版本段一律走 :data:`VER_SEG`（月/日 **1~2 位**）；``_后缀`` 形态**真实存在**
#: （``发布说明_2026.10.14.2307_双限差维度.md``，台账 N10 就是它），**必须认** ——
#: 收紧成"只认严格四段"会让带后缀的新版被静默当成不存在（N10 的失效形态原样复发）。
_NOTE_NAME = re.compile(r"^发布说明_(" + VER_SEG + r")(?:_.+)?\.md$")


def latest_release_note(root: str, *, subdir: str | None = None) -> str | None:
    """`<root>/records/releases/` 里**版本号最大**那份发布说明的**文件名**；一份都没有 ⇒ ``None``。

    为什么这条必须是**单一实现**（§266 轮 · 「同一语义两处实现」的第四例）
    --------------------------------------------------------------
    同一件事（"哪份是最新发布说明"）在本仓曾有**两份实现，且只有一份是对的**：

    * ``tools/_verify_evidence_reconciliation.py::latest_note_build`` —— 按**版本号数值段**比（对）；
    * ``tools/_write_e2e_evidence.py::dist_snapshot`` —— ``sorted(glob(...))[-1]``，
      按**文件名字典序**比（错）。

    字典序把 ``2026.9.6.1452`` 排在 ``2026.11.7.1831`` **之后**（字符 ``9`` > ``1``）
    ⇒ 写进凭据的 ``dist.releaseNote`` 是**9 月那份**。它当时**没有任何读者**，
    所以错得完全静默；而对账守卫那边**早就有一条自检格**专门断言「字典序会取成
    2026.9.6.1452」—— 修了看得见的一半，看不见的另一半继续错。

    ⚠ 返回**文件名**（不是完整路径）：调用方一个要文件名、一个要构建号，
      统一给文件名最省，构建号由调用方用 :data:`VER_SEG` 抽，不必再造一次解析。
    ⚠ 解析不出版本号的文件**跳过**，不当 0 参与比较 —— 否则一个坏名字会在只有它时
      冒充"最新"。
    ⚠ ``None`` 是**第三态**：调用方必须显式处置（留空 + 写原因），不得当成"已对齐"。
    """
    d = os.path.join(root, subdir or NOTE_DIR_REL)
    best: tuple[tuple[int, ...], str] | None = None
    try:
        names = os.listdir(d)
    except OSError:
        return None
    for name in names:
        m = _NOTE_NAME.match(name)
        if not m:
            continue
        segs = version_segments(m.group(1))
        if segs is None:
            # 防御，不是主判据：`_NOTE_NAME` 已经保证匹配部分是纯数字段
            # （`VER_SEG` 全是 `\d` 与字面点），正常走不到这里。
            # ⚠ 所以**不要**为这条写"注入缺陷必红"的用例 —— 构造不出输入（§266 实证过）。
            continue
        # 段数不同按元组比较：`(2026,11,7) < (2026,11,7,1831)` ⇒ 同日有构建号的更新（正确）
        if best is None or segs > best[0]:
            best = (segs, name)
    return best[1] if best else None

