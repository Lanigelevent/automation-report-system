# -*- coding: utf-8 -*-
r"""日报表**外链**的读取与重定向（纯 zip 层：零 COM、零 WPS 依赖、可单测）。

为什么需要这一层（2026-10-20 真机实测）
--------------------------------------
真机套件要验证"日报表内容随汇总表**逐轮前进**"，前提是**日报表副本的外链
指向本次汇总表副本**（否则 PDF 封面永远停在运行前的缓存值，判据全红）。
而外链的 `Target` 形态**因来源而异**，实测到三种：

  ① 用户的日报表：``Target="一区二段缓冲区附属三号出入口汇总表.xlsm"``（**相对**）
     ⇒ 解析到工作簿所在目录 ⇒ "同名同目录副本"天然对齐。
  ② 仓库兜底日报表 ``data/日报表.xlsm``：
     ``Target="\Users\ZCX\Desktop\缓冲区附属三号出入口\一区二段缓冲区附属三号出入口汇总表.xlsm"``
     —— **盘根绝对**（无盘符，按工作簿所在盘解析），且该目录在本机**已不存在**
     ⇒ "同名同目录"方案对它**完全无效**（副本改名也救不了）。
  ③ 断链（"动态图标"）：``Type=.../xlPathMissing`` ⇒ **绝不能碰**（改了就是
     把"缺图标"伪装成"有图标"）。

所以夹具不能"寄望于同名同目录"，必须**主动重定向**：把日报表副本的
工作簿外链改写成**原文件名**（相对，落在工作簿同目录）⇒ 解析到副本。

设计约束
--------
· **只认工作簿外链**：`TargetMode=External` 且 `Type` 以 ``/externalLinkPath``
  结尾（**排除** ``/xlPathMissing``）且目标后缀是 Excel 工作簿。
· **绝不劫持真实存在的别的文件**：已存在且不同名的外链**保持原样**并如实上报
  （可能是用户自己的另一个汇总表，改了就是数据事故）。
· **只改 Target，不重建 XML**：在原始 rels 文本上做**定点替换**，其余条目
  **逐字节**保留（避免 XML 重新序列化带来的命名空间/编码风险）。
· **零副作用**：不碰 COM、不开 WPS ⇒ 可在主套件里当纯 CPU 用例跑。
"""
from __future__ import annotations

import os
import re
import zipfile
from typing import Any

# Excel 工作簿后缀（外链目标只认这些；图片/网页/"动态图标"不参与）
WORKBOOK_SUFFIXES = (".xls", ".xlsx", ".xlsm", ".xlsb", ".xltm", ".xltx")

# `<Relationship .../>` 元素（rels 文件里每个关系都是自闭合标签）
_REL_EL_RE = re.compile(r"<Relationship\b[^>]*/>")


def _attr(el: str, name: str) -> str:
    """取 XML 元素文本里 `name="value"` 的值（取不到返回空串）。"""
    m = re.search(r'\b%s="([^"]*)"' % re.escape(name), el)
    return m.group(1) if m else ""


def _resolve(raw: str, base: str) -> str:
    r"""把 rels 里的原始 Target 解析成绝对路径（规则与 Excel/WPS 一致）。

    · ``file:///C:/x/y.xlsm`` ⇒ 去掉前缀
    · ``\Users\...``（盘根）⇒ 按**工作簿所在盘**解析（本机盘符取自 base）
    · 其它相对路径 ⇒ 相对**工作簿所在目录**解析
    """
    t = (raw or "").strip()
    if t.lower().startswith("file:///"):
        t = t[8:]
    t = t.replace("/", os.sep)
    if not re.match(r"^[A-Za-z]:", t) and not t.startswith("\\\\"):
        if t.startswith("\\") and len(base) > 1 and base[1] == ":":
            t = base[:2] + t          # 盘根绝对：补上工作簿所在盘符
        else:
            t = os.path.join(base, t)
    return os.path.normpath(os.path.abspath(t))


def _norm(path: str) -> str:
    """路径归一（大小写不敏感），用于比较。"""
    return os.path.normcase(os.path.abspath(path))


def daily_link_targets(daily: str) -> list[tuple[str, str, bool]]:
    """返回日报表的**工作簿外链目标**：``[(原始 Target, 解析后绝对路径, 是否"路径缺失"链接), ...]``。

    为什么读 zip 而不读 COM ``LinkSources``：
      · 零副作用、毫秒级（每个案例都要校验一次对齐）；
      · 它是"WPS 会怎么解析"的**同一份事实**：相对路径按工作簿所在目录解析。

    两条过滤**都是踩过的坑**：
      · 只认 ``Type=.../externalLinkPath``，排除 ``.../xlExternalLinkPath/xlPathMissing``
        ——用户日报表里有一条指向"动态图标"的**断链**，它的 rels Target 就是字面量
        ``动态图标``（无扩展名）。若不过滤，它会被算成"不指向本次汇总表的源文件"，
        既污染判据，也是产品侧那条"源文件已不存在：动态图标；2"误报的来源。
      · 只认 Excel 后缀：外链目标可能是图片/网页，与本判据无关。
    """
    out: list[tuple[str, str, bool]] = []
    base = os.path.dirname(os.path.abspath(daily))
    try:
        with zipfile.ZipFile(daily) as zf:
            names = [n for n in zf.namelist()
                     if n.startswith("xl/externalLinks/_rels/") and n.endswith(".rels")]
            for nm in names:
                try:
                    text = zf.read(nm).decode("utf-8")
                except (KeyError, UnicodeDecodeError):
                    continue
                for el in _REL_EL_RE.findall(text):
                    if (_attr(el, "TargetMode") or "") != "External":
                        continue
                    typ = _attr(el, "Type") or ""
                    missing = typ.endswith("/xlPathMissing")
                    raw = (_attr(el, "Target") or "").strip()
                    if not raw:
                        continue
                    p = _resolve(raw, base)
                    if missing or not p.lower().endswith(WORKBOOK_SUFFIXES):
                        continue          # 断链/非工作簿目标：不参与对齐判据
                    out.append((raw, p, missing))
    except (OSError, zipfile.BadZipFile) as exc:
        print("! 读取日报表外链失败（%s）：%r" % (os.path.basename(daily), exc), flush=True)
    return out


def _rewrite_zip(path: str, replacements: dict[str, bytes]) -> None:
    """把 zip 里的若干条目替换掉（其余条目**逐字节**保留，顺序不变）。"""
    with zipfile.ZipFile(path) as zin:
        infos = zin.infolist()
        blobs = {i.filename: zin.read(i.filename) for i in infos}
    blobs.update(replacements)
    tmp = path + ".repoint.tmp"
    with zipfile.ZipFile(tmp, "w") as zout:
        for i in infos:
            zi = zipfile.ZipInfo(i.filename, date_time=i.date_time)
            zi.compress_type = i.compress_type
            zi.external_attr = i.external_attr
            zi.internal_attr = i.internal_attr
            zi.create_system = i.create_system
            zout.writestr(zi, blobs[i.filename])
    os.replace(tmp, path)          # 原子替换（不删除原文件，失败时原文件仍在）


def _xml_escape(value: str) -> str:
    """把文件名安全地转义进 XML 属性值。"""
    return (value.replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


def workbook_sheet_names(path: str) -> list[str]:
    """返回工作簿的**工作表名**（读 ``xl/workbook.xml``，零 COM）。"""
    try:
        with zipfile.ZipFile(path) as zf:
            xml = zf.read("xl/workbook.xml").decode("utf-8", "replace")
    except (OSError, KeyError, zipfile.BadZipFile):
        return []
    return re.findall(r'<sheet\b[^>]*\bname="([^"]*)"', xml)


def linked_sheet_names(daily: str) -> list[list[str]]:
    """返回日报表各**有效**外链缓存的工作表名（``[[表名...], ...]``，按外链编号）。

    缓存表名 = 日报表的公式**依赖**的那几张表（外链指向的工作簿里必须有同名表，
    否则引用它们的公式刷新后必然 ``#REF!``）。

    ⚠ **断链（``xlPathMissing``）的缓存不计入**：那条是"动态图标"这类**已失效**
    的资源引用（日报表里表现为图标插图），它本来就不该有同名表 ⇒ 计入只会
    把"其实兼容"误判成"不兼容"。
    """
    out: list[list[str]] = []
    try:
        with zipfile.ZipFile(daily) as zf:
            names = sorted(n for n in zf.namelist()
                           if n.startswith("xl/externalLinks/externalLink")
                           and n.endswith(".xml"))
            for nm in names:
                rels = "xl/externalLinks/_rels/%s.rels" % os.path.basename(nm)
                try:
                    rx = zf.read(rels).decode("utf-8", "replace")
                except (KeyError, OSError):
                    rx = ""
                if 'xlPathMissing' in rx:
                    continue          # 断链 ⇒ 不参与兼容性判据
                xml = zf.read(nm).decode("utf-8", "replace")
                out.append(re.findall(r'<sheetName\s+val="([^"]*)"', xml))
    except (OSError, zipfile.BadZipFile):
        return out
    return out


def external_ref_sheets(daily: str) -> dict[int, list[str]]:
    """扫日报表**公式**里对外链工作簿的引用：``[2]垂直位移!$NL$1`` ⇒ ``{2: ['垂直位移']}``。

    为什么以**公式**为准（而不是外链缓存）：缓存里记的是"上次刷新时对方有哪些表"，
    某些夹具的缓存是**空的**（从没在这台机器上成功刷新过）⇒ 靠缓存会把
    "对方其实缺表"误判成兼容。公式里的引用是**日报表自己的**要求，最可靠。
    """
    import openpyxl

    pat = re.compile(r"\[(\d+)\]([^!]+)!")
    out: dict[int, list[str]] = {}
    try:
        wb = openpyxl.load_workbook(daily, read_only=True, data_only=False, keep_vba=True)
    except Exception:  # noqa: BLE001 - 读不了就当没有引用（调用方另有兜底）
        return out
    try:
        for ws in wb.worksheets:
            for row in ws.iter_rows():
                for cell in row:
                    v = cell.value
                    if not isinstance(v, str) or not v.startswith("="):
                        continue
                    for m in pat.finditer(v):
                        idx = int(m.group(1))
                        name = m.group(2).strip().strip("'")
                        names = out.setdefault(idx, [])
                        if name and name not in names:
                            names.append(name)
    finally:
        try:
            wb.close()
        except Exception:  # noqa: BLE001
            pass
    return out


def link_compatible(daily: str, tpl: str) -> dict[str, Any]:
    """检查被链接的汇总表 ``tpl`` 是否**含日报表公式依赖的全部表**。

    为什么必须查（2026-10-20 实测）：日报表封面公式是
    ``="第"&[2]垂直位移!$NL$1&"期"`` ⇒ 被链接的工作簿里**必须**有「垂直位移」
    这张表。仓内兜底汇总表 ``data/templates/模板.xlsm`` **没有**它（它只有
    地表/墙顶/立柱… 10 张监测表）⇒ 一旦真刷新，封面必然 ``#REF!``
    ⇒ **内容级判据前提不成立**（是夹具的错，不是产品的错）。

    :return: ``{"ok": bool, "missing": [缺表...], "need": [需要的表...],
        "have": [汇总表有的表...]}``
    """
    need: list[str] = []
    for names in linked_sheet_names(daily):
        for n in names:
            if n not in need:
                need.append(n)
    for _idx, names in external_ref_sheets(daily).items():
        for n in names:
            if n not in need:
                need.append(n)
    have = workbook_sheet_names(tpl)
    have_set = {n for n in have}
    missing = [n for n in need if n not in have_set]
    return {"ok": not missing, "missing": missing, "need": need, "have": have}


def repoint_daily_links(daily: str, target_name: str) -> dict[str, Any]:
    """把日报表副本的**工作簿外链**重定向到 ``target_name``（同目录相对名）。

    :param daily: 日报表副本路径（会被就地改写）
    :param target_name: 目标**文件名**（如 ``一区二段缓冲区附属三号出入口汇总表.xlsm``）
        ——必须是**原文件名**：重定向到"副本的当前名"会让反向用例（故意改名）
        失去"断链"这一事实；重定向到**原名**才能让"改名 ⇒ 断链"被如实复现。
    :return: 处置事实 ``{"repointed": 条数, "already": 条数, "skipped": [...],
        "target": target_name, "rels": [改过的 rels 文件名]}``
    """
    base = os.path.dirname(os.path.abspath(daily))
    repointed = 0
    already = 0
    skipped: list[str] = []
    touched: list[str] = []
    replacements: dict[str, bytes] = {}
    try:
        with zipfile.ZipFile(daily) as zf:
            names = [n for n in zf.namelist()
                     if n.startswith("xl/externalLinks/_rels/") and n.endswith(".rels")]
            for nm in names:
                try:
                    text = zf.read(nm).decode("utf-8")
                except (KeyError, UnicodeDecodeError):
                    continue
                changed = False

                def _sub(m: re.Match[str]) -> str:
                    nonlocal repointed, already, changed
                    el = m.group(0)
                    if (_attr(el, "TargetMode") or "") != "External":
                        return el
                    typ = _attr(el, "Type") or ""
                    if not typ.endswith("/externalLinkPath"):
                        return el        # 含 xlPathMissing（"动态图标"）⇒ 绝不动
                    raw = (_attr(el, "Target") or "").strip()
                    if not raw:
                        return el
                    resolved = _resolve(raw, base)
                    if not resolved.lower().endswith(WORKBOOK_SUFFIXES):
                        return el        # 非工作簿目标（图片/网页）⇒ 不参与
                    # 【2026-10-20 修】**already 必须指"解析到同目录同名文件"**，
                    # 不能只看 basename：盘根外链 `\Users\...\已不存在\模板.xlsm`
                    # 的 basename 虽等于目标名，但它指向的是**另一个（已死的）目录**
                    # ⇒ 旧实现把它记成 already、不重写 ⇒ 副本仍指向死路径。
                    want = _norm(os.path.join(base, target_name))
                    if _norm(resolved) == want:
                        already += 1      # 已指向工作簿同目录的目标名 ⇒ 无需改
                        return el
                    if os.path.exists(resolved):
                        # 真实存在且**不是**本目录目标 ⇒ 可能是用户的另一个汇总表
                        # ⇒ 绝不劫持（同名但在别处也算：那是别人的数据）
                        skipped.append(resolved)
                        return el
                    new_el = re.sub(r'Target="[^"]*"',
                                    'Target="%s"' % _xml_escape(target_name),
                                    el, count=1)
                    repointed += 1
                    changed = True
                    return new_el

                new_text = _REL_EL_RE.sub(_sub, text)
                if changed:
                    replacements[nm] = new_text.encode("utf-8")
                    touched.append(nm)
    except (OSError, zipfile.BadZipFile) as exc:
        return {"repointed": 0, "already": 0, "skipped": [], "target": target_name,
                "rels": [], "error": repr(exc)}
    if replacements:
        _rewrite_zip(daily, replacements)
    return {"repointed": repointed, "already": already, "skipped": skipped,
            "target": target_name, "rels": touched}
