# -*- coding: utf-8 -*-
"""模板宏 donor 注入/关系修复/zip 原子重写/upgrade 实现（从 ``core/template_patch.py`` 抽出）。"""
from __future__ import annotations

import hashlib
import html
import os
import re
import zipfile

from monitor_tool.core.template_bin import _read_bin_js
from monitor_tool.core.template_vba import (
    _CODETEXT_RE,
    BIN,
    CONTENT_TYPES,
    RELS,
)


def safe_rewrite_zip(path: str, replacements: dict[str, bytes]) -> str:
    """原子重写 zip 中指定部件（仅替换 ``replacements`` 中的条目，其余原样拷贝）。

    写入临时文件后 ``os.replace`` 覆盖，避免中途崩溃留下半截文件。返回临时文件路径（已 replace）。

    【A16 修复 · P2】损坏/被占用的包在此前会透出**裸** ``zipfile.BadZipFile`` /
    ``PermissionError``（英文原文穿透到 GUI 弹窗与 Web 500，实测三种损坏场景：
    头部清零/文本改名/尾部截断），且失败路径不回收 ``.__macrofix__`` 临时文件
    （实测在模板目录留下 991 字节孤儿）。现归一为中文 ``RuntimeError``，
    并以 try/finally 保证任何失败路径都清掉临时文件（成功路径它已被
    ``os.replace`` 移走；上一轮崩溃留下的陈旧 tmp 也一并回收）。
    """
    tmp = path + ".__macrofix__"
    try:
        written: set = set()
        with zipfile.ZipFile(path) as zin, \
                zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
            for item in zin.infolist():
                data = zin.read(item.filename)
                if item.filename in replacements:
                    zout.writestr(item, replacements[item.filename])
                else:
                    zout.writestr(item, data)
                written.add(item.filename)
            # 新增源归档中不存在的部件（如注入缺失的 xl/JDEData.bin）
            for name, data in replacements.items():
                if name not in written:
                    zout.writestr(name, data)
        os.replace(tmp, path)
        return tmp
    except (zipfile.BadZipFile, PermissionError) as e:
        raise RuntimeError(
            "模板文件损坏或已被占用，无法读取：%s（%s: %s）"
            % (path, type(e).__name__, e)) from e
    finally:
        # 任何失败路径都不留孤儿 .__macrofix__；正常路径 tmp 已被 replace 移走。
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass


def _has_macro_bin(path: str) -> bool:
    """文件是否真的含 JSA 宏 bin 部件（`xl/JDEData.bin`）——donor 资格的**硬判据**。

    【2026-09-05 P0 根治】此前 `_find_donor` 只按文件名/mtime 选 donor，从未校验它是否
    真的带宏，于是「一键修补宏」在宏已丢失时 100% 失败（详见 _find_donor 注释）。
    打开 zip 读取部件清单是唯一可信判据，不可被文件名/mtime 替代。"""
    try:
        with zipfile.ZipFile(path) as z:
            return BIN in z.namelist()
    except Exception:
        return False


def _is_valid_jdedata_bin(raw: bytes) -> bool:
    """donor bin 是否确为合法 JSA 宏（宏供应链信任加固，2026-09-05 审查①🟠）。

    判据（与 WPS 原生格式一致，不过度收紧）：非空 + 解码后含 ``<codetext>``
    且 codetext 内有非空 JS。仅此足以认定是「宏」而非随机 / 截断 / 错投的二进制，
    防止把损坏或非宏数据逐字节注入目标；不要求顶层函数名、不要求外壳完整
    （补丁阶段会补全外壳，且本判据与 _normalize_shell / _read_bin_js 对
    ``<codetext>`` 的预期一致）。"""
    if not raw:
        return False
    try:
        text = html.unescape(raw.decode("utf-8", "ignore"))
    except Exception:
        return False
    m = _CODETEXT_RE.search(text)
    if not m:
        return False
    return bool(m.group(2).strip())


def _find_donor(path: str, donor: str | None = None) -> str | None:
    """定位用于注入 bin 的 donor 模板（按优先级）：
    1) 显式传入；2) 同目录及 ``backups/`` 中备份副本（``*.宏备份_*`` 或
    ``*.自动备份_*``）中**确实含宏**者里的最新者；
    3) 同目录其它**确实含宏**的 .xlsm（按名序取第一份，保证确定性）。

    【2026-09-05 P0 根治】原实现在拿到候选后直接 ``max(candidates, key=getmtime)``，
    而 :func:`repair_macro` 是在**注入之前**就把当前（尚无宏的）文件备份进 ``backups/``，
    备份命名恰好也带「自动备份」→ 最新者恒为这份刚生成的**无宏副本** → donor 无 bin
    → ``inject_macro_from_donor`` 静默失败 → :func:`_read_bin_js` 抛 ``KeyError``，
    而 :func:`repair_macro` 只捕 ``FileNotFoundError`` → 异常穿透到 GUI，用户看到英文原始报错。
    根治：候选必须逐个用 :func:`_has_macro_bin` 校验后才能选用。"""
    if donor and os.path.exists(donor):
        return donor
    base = os.path.dirname(os.path.abspath(path))
    # 备份目录
    bak_dir = os.path.join(base, "backups")
    candidates: list[str] = []
    for d in (bak_dir, base):
        if not os.path.isdir(d):
            continue
        for f in os.listdir(d):
            fp = os.path.join(d, f)
            if f.lower().endswith(".xlsm") and ("宏备份" in f or "自动备份" in f) \
                    and os.path.isfile(fp):
                candidates.append(fp)
    # 逐个校验「确实含宏」后再取最新 —— 无宏副本（如刚备份的当前文件）一律排除
    usable = [p for p in candidates if _has_macro_bin(p)]
    if usable:
        return max(usable, key=lambda p: os.path.getmtime(p))
    # 同目录其它含 bin 的模板（已逐个校验；排序保证多份候选时结果确定，不随 listdir 顺序漂移）
    others: list[str] = []
    for f in sorted(os.listdir(base)):
        fp = os.path.join(base, f)
        if fp == path or not f.lower().endswith(".xlsm") or not os.path.isfile(fp):
            continue
        if _has_macro_bin(fp):
            others.append(fp)
    return others[0] if others else None


def inject_macro_from_donor(path: str, donor: str, *, trusted_hashes) -> dict[str, object]:
    """从 donor 模板向 ``path`` 注入 JSA 宏三件套：bin + Content_Types 覆盖 + rels 关系。

    若目标已有对应条目则保留（不覆盖 donor 的其它内容），仅补齐缺失项。返回报告。
    """
    report: dict[str, object] = {"donor": donor, "bin": "skipped", CONTENT_TYPES: "skipped", RELS: "skipped"}
    # 【A16 修复 · P2】donor 侧读取归一：损坏/被占用的 donor（如局部头损坏的
    # 自动备份——_has_macro_bin 只查 namelist，中央目录可读就会被选为 donor）
    # 会透出裸 BadZipFile/PermissionError。单独归一而不是靠 repair_macro 的
    # 外层兜底：那样异常文案会把损坏的 **donor 路径误记成目标路径**，
    # 用户照着错误的目标文件去排查，永远找不到原因（实测踩中过）。
    try:
        with zipfile.ZipFile(donor) as zd:
            d_names = zd.namelist()
            if BIN not in d_names:
                report["bin"] = "error: donor has no bin"
                return report
            donor_bin = zd.read(BIN)
            # 【2026-09-05 审查①🟠】宏供应链信任加固：
            # donor bin 此前被**逐字节**无校验注入，损坏 / 错投的宏会静默污染目标。
            # ① 结构完整性（始终生效）：bin 必须确为合法 JSA 宏；
            # ② 哈希白名单（可选硬门禁）：配置了 TRUSTED_DONOR_MACRO_HASHES 时，
            #    donor 宏哈希必须命中白名单，否则拒绝（防不同项目 / 被篡改宏被注入）。
            # 哈希始终记入报告，便于事后审计「到底注入了哪一份宏」。
            sha = hashlib.sha256(donor_bin).hexdigest()
            report["bin_sha256"] = sha
            if not _is_valid_jdedata_bin(donor_bin):
                report["bin"] = "error: donor bin 非合法 JSA 宏（可能损坏或被错投）"
                return report
            if trusted_hashes and sha not in trusted_hashes:
                report["bin"] = (f"error: donor 宏哈希 {sha[:16]} 不在信任白名单（不同项目或被篡改？）")
                return report
            donor_ct = zd.read(CONTENT_TYPES).decode("utf-8", "ignore") if CONTENT_TYPES in d_names else ""
            donor_rels = zd.read(RELS).decode("utf-8", "ignore") if RELS in d_names else ""
    except (zipfile.BadZipFile, PermissionError) as e:
        raise RuntimeError(
            "donor 模板损坏或已被占用，无法读取：%s（%s: %s）"
            % (donor, type(e).__name__, e)) from e

    # 目标的已有内容（用于判断缺失项 + 兜底 Content_Types/rels 文本）
    # 目标侧损坏由 repair_macro 外层归一（文案记目标路径，归因正确）
    with zipfile.ZipFile(path) as z:
        t_names = z.namelist()
        t_ct = z.read(CONTENT_TYPES).decode("utf-8", "ignore") if CONTENT_TYPES in t_names else ""
        t_rels = z.read(RELS).decode("utf-8", "ignore") if RELS in t_names else ""

    replacements: dict[str, bytes] = {}

    # 1) bin
    if BIN not in t_names:
        replacements[BIN] = donor_bin
        report["bin"] = "injected"

    # 2) Content_Types 覆盖（提取 donor 中 JDEData 的 Override 行，缺失则合成）
    if ("JDEData" not in t_ct) and (CONTENT_TYPES not in replacements):
        ov = _extract_jdedata_override(donor_ct) or _synthesize_override()
        new_ct = _insert_before_close(t_ct, ov)
        replacements[CONTENT_TYPES] = new_ct.encode("utf-8")
        report[CONTENT_TYPES] = "injected"
    elif "JDEData" not in t_ct:
        report[CONTENT_TYPES] = "present-but-no-jdedata"  # 罕见：rels 已存在但 ct 缺覆盖，需人工

    # 3) rels 关系（提取 donor 中 rIdJDEData 行，缺失则合成）
    if ("rIdJDEData" not in t_rels) and (RELS not in replacements):
        rel = _extract_jdedata_relationship(donor_rels) or _synthesize_relationship()
        new_rels = _insert_before_close(t_rels, rel)
        replacements[RELS] = new_rels.encode("utf-8")
        report[RELS] = "injected"
    elif "rIdJDEData" not in t_rels:
        report[RELS] = "present-but-no-rid"

    if replacements:
        safe_rewrite_zip(path, replacements)
    return report


def ensure_macro_relationship(path: str) -> dict[str, object]:
    """确保 workbook.xml.rels 中存在**至少一条**指向 JDEData.bin 的宏关系。

    【P0 修复 · 2026-08-28】宏存在但 WPS 完全不加载的真因。
    --------------------------------------------------------------
    现象：文件里 ``xl/JDEData.bin`` 在、``[Content_Types].xml`` 的 Override 也在，
    但 WPS 打开后
        wb.Modules.Count    == 0
        wb.HasVBProject     == False
        app.Run("<任何宏名>") -> 一律 0x800a03ec
    且**不存在的宏名与真实宏名返回完全相同的错误码**，极易误判为"宏本身有问题"。

    根因：``xl/_rels/workbook.xml.rels`` 里缺少指向 JDEData.bin 的 Relationship。
    OPC 规范下，部件必须被关系显式引用才会被消费方加载——WPS 因此根本不知道
    这个文件带宏。

    【修订 · 2026-10-14 真机实测】原实现只认 ``rIdJDEData``，但真机证明 WPS 认的是
    ``jdeExtension``：有它、无 rIdJDEData（= WPS 保存后的产物形态）⇒ 宏照常加载并执行
    （``macro_ok=True``、10/10 表全追加、回读全绿）；两条都无 ⇒ ``HasVBProject=False``
    / ``Modules.Count=0`` / ``app.Run`` 失败。且 WPS **每次保存都剥离合成的
    ``rIdJDEData``**、只留自己的 jdeExtension（Id 随保存次数漂移，rId15→rId17）
    ⇒ 用户模板常态就是"缺 rIdJDEData" ⇒ 判定放宽为「任一存在即通过」，否则界面
    永远报"宏不完整"、修补也修不好（功能其实一直正常）。
    判别力：两条都剥仍判红（tests/test_macro_rel_guard.py）。⚠ 证据边界：四变体探针
    ①② 开簿阻塞（模态窗，150s 未取到结果）⇒ 只证"两条都无 ⇒ 必加载不了"；
    "jdeExtension 够用"来自 B 段真实产物。全表 ``docs/reports/真机取证结论入库_20261028.md`` §一。
    """
    rep: dict[str, object] = {"path": path, "rels": "skipped", "reason": ""}
    try:
        with zipfile.ZipFile(path) as z:
            names = z.namelist()
            if BIN not in names:
                rep["reason"] = f"缺少 {BIN}，无法建立关系"
                return rep
            if RELS not in names:
                rep["reason"] = f"缺少 {RELS}，无法建立关系"
                return rep
            rels = z.read(RELS).decode("utf-8", "replace")
    except Exception as e:
        rep["reason"] = f"读取失败 {type(e).__name__}: {e}"
        return rep

    # WPS 认的是 jdeExtension；rIdJDEData 是兼容/兜底形态。任一存在即视为已建立。
    if _extract_jdedata_relationship(rels) or _extract_jde_extension_relationship(rels):
        rep["rels"] = "already"
        return rep

    new_rels = _insert_before_close(rels, _synthesize_relationship())
    if new_rels == rels:
        rep["reason"] = "插入位置定位失败"
        return rep
    try:
        safe_rewrite_zip(path, {RELS: new_rels.encode("utf-8")})
        rep["rels"] = "injected"
    except RuntimeError as e:
        # 【2026-10-21 · 占用语义修复】safe_rewrite_zip 已把「文件被占用」的
        # PermissionError 归一成中文 RuntimeError（``__cause__`` = PermissionError）。
        # 此处**必须上抛**：吞掉会把「文件被占用 ⇒ 修复没做成」变成
        # 「报告里一句 reason + HTTP 200」的**假成功** ——
        # 上层 tplops.repair_macro 按 ``__cause__`` 是否 PermissionError 归一为
        # FileBusy ⇒ 409（可操作状态：关掉 WPS/Excel 再试），而非 500/200。
        # 其它 RuntimeError（损坏包，cause=BadZipFile）维持原口径：只记 reason。
        if isinstance(e.__cause__, PermissionError):
            raise
        rep["reason"] = f"回写失败 {type(e).__name__}: {e}"
    except Exception as e:
        rep["reason"] = f"回写失败 {type(e).__name__}: {e}"
    return rep


def _extract_jdedata_override(ct: str) -> str | None:
    m = re.search(r'<Override[^>]*PartName="/xl/JDEData\.bin"[^>]*/?>', ct, re.IGNORECASE)
    return m.group(0) if m else None


def _extract_jdedata_relationship(rels: str) -> str | None:
    m = re.search(r'<Relationship[^>]*Id="rIdJDEData"[^>]*/?>', rels, re.IGNORECASE)
    return m.group(0) if m else None


def _extract_jde_extension_relationship(rels: str) -> str | None:
    """取出指向 JDEData.bin 的 **jdeExtension** 关系（WPS 自己写的那条）。

    【2026-10-14 真机实测新增】WPS 保存时会把工具合成的 ``rIdJDEData`` 剥离，
    改写自己的 ``jdeExtension``（Id 随保存次数漂移：rId15 → rId17 …），
    而**这一条才是 WPS 真正用来加载宏的关系**。判据只认 rIdJDEData 会导致
    用户手上的模板常态被判"宏不完整"，且点了修补也修不好。

    判别力：两条都剥的样本仍必须判红（见 tests/test_macro_rel_guard.py），
    故此处只认 Type 含 jdeExtension **且** Target 指向 JDEData.bin 的关系，
    不做泛化匹配。
    """
    m = re.search(
        r'<Relationship(?=[^>]*jdeExtension)(?=[^>]*Target="[^"]*JDEData\.bin")[^>]*/?>',
        rels, re.IGNORECASE)
    return m.group(0) if m else None


def _has_macro_relationship(rels: str) -> bool:
    """rels 中是否存在**任一**指向 JDEData.bin 的宏关系（WPS 认的那条或兜底那条）。"""
    return bool(_extract_jde_extension_relationship(rels)
                or _extract_jdedata_relationship(rels))


def _synthesize_override() -> str:
    return '<Override PartName="/xl/JDEData.bin" ContentType="application/vnd.ms-works.macro"/>'


def _synthesize_relationship() -> str:
    return '<Relationship Id="rIdJDEData" Type="http://schemas.microsoft.com/office/2006/relationships/worksMacro" Target="JDEData.bin"/>'


def _insert_before_close(xml_text: str, fragment: str) -> str:
    """把 fragment 插入到 ``</...>`` 闭合标签之前；若文本为空则退化为直接追加 fragment。"""
    if not xml_text.strip():
        return fragment + "\n"
    m = re.search(r'</[^>]+>\s*$', xml_text)
    if m:
        return xml_text[:m.start()] + "  " + fragment + "\n" + xml_text[m.start():]
    return xml_text.rstrip() + "\n  " + fragment + "\n"


# ===================== 只读校验 =====================
def _bin_encoding_ok(raw: bytes) -> bool:
    """`<codetext>` 内不得出现裸 `<` 或裸 `&`（WPS 只认转义形态）。

    判据来源（2026-10-18 实测）：把未转义的 JSA 写进 `xl/JDEData.bin` 后，
    该文件里**每一个**宏调用都返回"发生意外"，而 `is_patched()` 只看标记串、仍报 True。
    两个夹具（基准 + 开关全关变体）就是这样被静默搞坏的。
    """
    try:
        text = raw.decode("utf-8", "ignore")
        m = re.search(r"<codetext>(.*?)</codetext>", text, re.S)
        body = m.group(1) if m else text
        if body.count("<") > 0:
            return False
        return not re.search(r"&(?![a-zA-Z#])", body)
    except Exception:  # noqa: BLE001 - 判不了就放行，别把"读不出"当"非法"
        return True


def upgrade_macro_from_donor(path: str, donor: str | None = None, *,
                              backup_fn, verify_fn) -> dict[str, object]:
    """把**当前世代**的宏引擎整体写入目标模板（补齐旧世代缺少的 MF 引擎）。

    【2026-10-18 · 用户需求："软件要能自动补齐模板缺少的部分"】

    为什么是整体替换，而不是逐函数注入：
      · 实测旧世代模板（用户项目「缓冲区附属三号出入口」）缺 **57 个** MF 引擎函数
        （`MF_AddColumnsToSheets` / `_mfShiftCurrentToPrevious` / `_mfPrefillFromPreviousDate`
        / `MF_DetectSheet` / `MF_IsEnabled` …），且锚点形态与新世代不同 ——
        常规 5 个补丁步直接 `anchor not found`，逐段补丁无解；
      · 而**新宏对旧世代专有的 7 个函数（colLetter / findHeaderRow / …）调用 0 次**
        —— 两代互不依赖，整体替换不会产生悬空引用。

    安全边界（缺一不可）：
      · 写盘前备份（复用 `_backup_template_before_write`，进自动轮转）；
      · 只替换 `xl/JDEData.bin` 一个部件，其余部件逐字节原样保留（含 rels / 样式 / 表）；
      · 替换后**重新 verify**，不通过则如实报错（绝不"以为修好了"）。

    ⚠ 会丢失的：旧世代专有函数与用户自己录制的宏。故报告里显式列出 donor 来源，
    并在返回值里标 `replaced_js_bytes` 供审计。
    """
    BIN_MACRO = "xl/JDEData.bin"  # 与 constants.BIN_MACRO 同值；避免函数级 import

    src = donor
    if not src:
        # 未指定 donor 时用本仓标准模板（开发/打包环境均带有它）
        cand = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
            os.path.dirname(os.path.abspath(__file__))))), "data", "templates", "模板.xlsm")
        if os.path.exists(cand):
            src = cand
    if not src or not os.path.exists(src):
        return {"ok": False, "detail": "未找到可用的 donor 模板（请显式传入 xlsm，或确保 data/templates/模板.xlsm 存在）"}

    try:
        with zipfile.ZipFile(src) as z:
            new_bin = z.read(BIN_MACRO)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "detail": "读取 donor 宏部件失败：%r" % (e,)}

    try:
        backup_fn(path)
    except Exception as e:  # noqa: BLE001 - 备份失败必须中止
        return {"ok": False, "detail": "备份失败，已中止（绝不无备份地改宏）：%r" % (e,)}

    tmp = path + ".upgrading"
    try:
        with zipfile.ZipFile(path) as zin, zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
            for item in zin.infolist():
                data = new_bin if item.filename == BIN_MACRO else zin.read(item.filename)
                zout.writestr(item, data)
        os.replace(tmp, path)
    except Exception as e:  # noqa: BLE001
        if os.path.exists(tmp):
            os.remove(tmp)
        return {"ok": False, "detail": "写入宏部件失败：%r" % (e,)}

    after = verify_fn(path)
    return {"ok": bool(after.get("ok")), "donor": src, "replaced_js_bytes": len(new_bin),
            "after": after}


def verify_macro(path: str, *, is_patched_fn) -> dict[str, object]:
    """只读校验模板宏完整性，返回结构化报告（不修改文件）。

    字段：ok(bool), has_bin, has_content_types_override, has_rels_rid, patched,
          parts(int), bin_bytes(int), detail(str)

    【2026-10-14 真机实测修订】``has_rels_rid`` 的语义从「存在 Id 为 rIdJDEData
    的关系」放宽为「**存在任一指向 JDEData.bin 的宏关系**」（WPS 自己的
    ``jdeExtension`` 或兜底的 ``rIdJDEData``）。
    依据：三段式真机验证的 **B 段** —— WPS 保存后的产物（``rIdJDEData=False``）原样
    再跑仍 ``macro_ok=True``、10/10 表全追加 ⇒ WPS 认的是自己的 ``jdeExtension``，
    且每次保存都剥离合成的 ``rIdJDEData``；只认后者会把用户手上的模板常态判成
    "宏不完整"：界面永远报错、点了修补也修不好，而功能一直正常（误报，不阻断）。
    取证全表（8/8 判别力链 + 四变体探针的证据边界）：docs/reports/真机取证结论入库_20261028.md §一。
    判别力：两条关系都剥的样本仍判红（tests/test_macro_rel_guard.py）。
    """
    rep: dict[str, object] = {
        "ok": False, "has_bin": False, "has_content_types_override": False,
        "has_rels_rid": False, "patched": False, "parts": 0, "bin_bytes": 0,
        "bin_encoding_ok": True,
        "detail": "",
    }
    if not os.path.exists(path):
        rep["detail"] = f"文件不存在: {path}"
        return rep
    try:
        with zipfile.ZipFile(path) as z:
            names = z.namelist()
        rep["parts"] = len(names)
        rep["has_bin"] = BIN in names
        if CONTENT_TYPES in names:
            with zipfile.ZipFile(path) as z:
                ct = z.read(CONTENT_TYPES).decode("utf-8", "ignore")
            rep["has_content_types_override"] = "JDEData" in ct
        if RELS in names:
            with zipfile.ZipFile(path) as z:
                rl = z.read(RELS).decode("utf-8", "ignore")
            rep["has_rels_rid"] = _has_macro_relationship(rl)
        if rep["has_bin"]:
            js, raw = _read_bin_js(path)
            rep["bin_bytes"] = len(raw)
            rep["patched"] = is_patched_fn(js)
            # 【2026-10-18 D4】bin **编码合法性**：`<codetext>` 必须全转义。
            # 实测踩坑：强制重打补丁时误写成未转义形态（裸 `<` / 裸 `&`），
            # 该文件里**所有宏**在 `app.Run` 一律报"发生意外"，而 patched 仍为 True
            # —— 只看标记 = 假绿。故把"能否被 WPS 解析"单列一项判据。
            rep["bin_encoding_ok"] = _bin_encoding_ok(raw)
    except Exception as e:
        rep["detail"] = f"读取/解包失败: {e}"
        return rep

    problems: list[str] = []
    if not rep["has_bin"]:
        problems.append("缺少 xl/JDEData.bin（JSA 宏已丢失，WPS 重存会静默剥离）")
    if rep["has_bin"] and not rep["has_content_types_override"]:
        problems.append("Content_Types 缺少 JDEData 覆盖")
    if rep["has_bin"] and not rep["has_rels_rid"]:
        problems.append("workbook rels 缺少指向 JDEData.bin 的宏关系"
                        "（rIdJDEData 与 jdeExtension 都没有）")
    if rep["has_bin"] and not rep["patched"]:
        problems.append("宏未打补丁（期数上限仍为 365 / 预填未含累计判别）")
    if rep["has_bin"] and not rep.get("bin_encoding_ok", True):
        problems.append("宏部件编码非法（<codetext> 内有未转义的 < / &）："
                        "WPS 会拒绝执行该文件里的**所有**宏，表现为「发生意外」")

    rep["ok"] = (len(problems) == 0)
    rep["detail"] = "；".join(problems) if problems else "宏完整且已打补丁"
    return rep


# ===================== 一键修复 =====================
