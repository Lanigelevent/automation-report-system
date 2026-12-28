"""
模板宏手术统一模块（维护者工具链的唯一数据源）
================================================

本模块是补丁逻辑的**唯一数据源（SSOT）**，已迁入 ``monitor_tool.core`` 并随 exe 打包，
因此 GUI 运行时（含「一键补丁模板」按钮）可直接
``from monitor_tool.core.template_patch import patch_template`` 调用，无需依赖 dev_tools。
``tools/template_macro.py`` 仅作兼容重导出门面，保留 ``python template_macro.py <path>`` CLI 与旧导入方式。

背景与踩坑
----------
* WPS 在重新保存 .xlsm 时会**静默剥离** ```xl/JDEData.bin``（JSA 宏丢失），这是本项目
  最反复出现的故障。本模块把“检测 + 修复”做成可测试、幂等的函数，避免每次手工注入。
* JDEData.bin 内 JS 存放在 ``<codetext>...</codetext>`` 中，并对 ``& < > "`` 做了
  HTML 转义，换行写作 ``&#x0A;``。解码用 ``html.unescape``；**回写时按历史可用方案直接写
  入未转义文本（不重新 escape）**——WPS 对 codetext 这块是宽松 blob，多轮已验证可用。
  切勿“顺手”改成 re-escape，否则可能破坏宏。

公开 API
--------
* ``decode_bin(raw) -> str``                      解码 bin 字节为 JS 文本
* ``encode_bin(js) -> bytes``                     编码回 bin 字节（WPS 原生格式：
                                                  codetext 全转义 + 换行实体化 + 完整 XML 外壳）
* ``brace_extract(js, startfn) -> str|None``      按大括号配对截取整个函数体
* ``patch_macro_incr(js) -> (str, dict)``         幂等打补丁（M1 期数 + 增量预填重写），返回 (新JS, 报告)
* ``is_patched(js) -> bool``                       判断 JS 是否已打补丁
* ``verify_macro(path) -> dict``                   只读校验模板宏完整性，返回结构化报告
* ``repair_macro(path, donor=None) -> dict``       一键修复（缺 bin 从 donor 注入并打补丁；有 bin 仅补丁）
* ``safe_rewrite_zip(path, replacements) -> str``  原子重写 zip 指定部件（tmp→os.replace）
* ``inject_macro_from_donor(path, donor) -> dict`` 从 donor 注入 bin + Content_Types + rels

运行方式
--------
    python template_macro.py <模板路径>          # 等价于 repair_macro + 打印报告
    python -c "from template_macro import verify_macro; print(verify_macro('模板.xlsm'))"
"""
from __future__ import annotations

import hashlib
import html
import os
import re
import zipfile
from typing import Any

# 2026-09-02（ADR-3）：MACRO_PATCH_MARKERS / _backup_template_before_write 原在函数内
# 延迟 import（历史破环残留）。common 无 core 依赖、macro_patch 不反向 import
# template_patch（环已解耦）→ 按决策③前移至顶部。
from monitor_tool.core.common import MACRO_PATCH_MARKERS as _MPM
from monitor_tool.core.macro_patch import _backup_template_before_write

# ============================================================================
# 【§100 行数债轮 · 2026-10-24】JSA 补丁步骤机已搬到 template_steps.py
#   （纯搬移：28 个步骤的判定与注入文本、_PATCH_STEPS 的顺序逐字未改；
#     本模块继续暴露同名 ⇒ 外部 `template_patch.brace_extract` 等引用零改动）
# ============================================================================
from monitor_tool.core.template_steps import (  # noqa: F401
    _PATCH_STEPS,
    GEN_FALLBACK_VER,
    HOIST_FUNCS,
    MF_REFRESH_WEATHER_FUNC,
    NEW_IS_SILENT,
    NEW_READ_GEN,
    OLD_READ_GEN,
    SCOPE_HOIST_VER,
    SILENT_FIX_VER,
    WEATHER_REFRESH_VER,
    _find_block,
    _replace_for_loop,
    _step_01_m1,
    _step_02_prefill,
    _step_03_batch,
    _step_04_date_list,
    _step_05_fix_rate,
    _step_06_prev_value,
    _step_07_silent_complete,
    _step_08_silent_gate,
    _step_09_fixrate_batch,
    _step_10_switch_cache,
    _step_11_detect_batch,
    _step_12_block_hdr,
    _step_13_append_next,
    _step_14_detect_filter,
    _step_15_scope_hoist,
    _step_16_gen_fallback,
    _step_17_silent_fix,
    _step_18_recog,
    _step_19_sanitize,
    _step_20_batch_structure,
    _step_21_compat_helpers,
    _step_22_shift_snapshot,
    _step_23_shift_batch,
    _step_24_prefill_batch,
    _step_25_fixrate_vectorize,
    _step_26_block_hdr_restore,
    _step_27_weather_refresh,
    _step_28_weather_history,
    brace_extract,
    dedup_top_functions,
    hoist_nested_functions,
    strip_top_level_module_export,
)

# ============================================================================
# 【§98 行数债轮 · 2026-10-24】JSA 宏常量段已搬到 template_vba.py
#   （纯搬移，宏文本逐字未改；同名继续在本模块可见 ⇒ 外部引用零改动）
# ============================================================================
from monitor_tool.core.template_vba import (  # noqa: F401
    _BIN_HEAD,
    _BLOCK_HDR_BATCH_SNIPPET,
    _BLOCK_HDR_RESTORE_JS,
    _BLOCK_HDR_SINGLE_SNIPPET,
    _CODETEXT_RE,
    _FIXRATE_NA_RE,
    _FIXRATE_NJ_NI_RE,
    _MF_COLL_FUNC,
    _MF_DATE_TO_SERIAL_FUNC,
    _MF_PARSE_DATE_LIST,
    _MF_RANGE_HAS_MERGE,
    _MF_VEC_ENABLED_FN,
    _MF_VEC_STAT,
    _NEW_PREFILL,
    _NEW_READ_GEN_PARAMS,
    _READ_GEN_DATE_LIST_TOKEN,
    _TOPFN_RE,
    A1_SHIFT_BATCH_ENABLED,
    APPEND_NEXT_VER,
    BATCH_FUNC_VER,
    BATCH_MARKER,
    BATCH_STRUCTURE_VER,
    BIN,
    BLOCK_FILTER,
    BLOCK_HDR_RESTORE_VER,
    BLOCK_HDR_VER,
    CONTENT_TYPES,
    DATE_LIST_MARKER,
    DETECT_BATCH_VER,
    FIX_RATE_VER,
    FIXRATE_BATCH_VER,
    FIXRATE_VEC_VER,
    MAIN_FILTER,
    MF_APPEND_BATCH_FUNC,
    MF_APPEND_NEXT_FUNC,
    MF_FIX_RATE_FUNC,
    MF_RECOG_FUNC,
    NEW_M1,
    NEW_MAX_DAYS_PAST,
    OLD_M1,
    OLD_MAX_DAYS_PAST,
    PREFILL_BATCH_VER,
    PREV_VALUE_VER,
    RECOG_VER,
    RELS,
    SHIFT_BATCH_VER,
    SHIFT_SNAP_VER,
    SILENT_COMPLETE_VER,
    SILENT_GATE_VER,
    SWITCH_CACHE_VER,
    TRUSTED_DONOR_MACRO_HASHES,
    WEATHER_HISTORY_VER,
)
from monitor_tool.utils.applog import app_logger


def decode_bin(raw: bytes) -> str:
    """把 JDEData.bin 的原始字节解码为文本（HTML 反转移；含 XML 外壳）。"""
    return html.unescape(raw.decode("utf-8", "ignore"))


def _escape_codetext(body: str) -> str:
    """内存态 JS -> WPS 存储态：& < > 全部转义，换行转 &#x0A;（WPS 约定）。"""
    s = body.replace("&", "&amp;")
    s = s.replace("<", "&lt;").replace(">", "&gt;")
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    return s.replace("\n", "&#x0A;")


def _normalize_shell(js: str) -> str:
    """重建 WPS 原生 XML 外壳（幂等）。缺 <?xml?>/<document>/<functionsdata /> 时补齐。"""
    m = _CODETEXT_RE.search(js)
    if not m:
        return js
    mm = re.search(r'<codemodule[^>]*name="([^"]+)"', js)
    mod = mm.group(1) if mm else "Module1"
    mc = re.search(r'cursorpos="(\d+)"', js)
    cur = mc.group(1) if mc else "0"
    return (_BIN_HEAD
            + f'    <codemodule name="{mod}" id="1">\n'
            + f'        <window cursorpos="{cur}" actived="true" visible="true" />\n'
            + f'        <codetext>{m.group(2)}</codetext>\n'
            + '    </codemodule>\n'
            + '    <functionsdata />\n'
            + '</document>\n')


def encode_bin(js: str, normalize: bool = True) -> bytes:
    """把文本编码回 bin 字节（与 decode_bin 对称，且产出 WPS 原生格式）。

    【P0 · 2026-08-28 重写】旧实现只转义 codetext 内的 ``&``，不转义 ``<`` ``>``、
    不把换行转成 ``&#x0A;``、也不维护 XML 外壳。后果（实测）：
      * codetext 残留 174 个裸 ``<``、394 个裸 ``&``、4901 个真实换行 —— 非法 XML；
      * bin 缺 ``<?xml?>`` / ``<document>`` 根 / ``<functionsdata />`` —— WPS 解析整份失败，
        不进入 JS 宏模式，``app.Run`` 一律 ``0x800a03ec``（与"宏不存在"同码）。
    现在三步全做：codetext 完整转义 -> 换行实体化 -> 重建原生外壳。
    """
    def _esc(m):
        return m.group(1) + _escape_codetext(m.group(2)) + m.group(3)
    s = _CODETEXT_RE.sub(_esc, js)
    if normalize:
        s = _normalize_shell(s)
    return s.encode("utf-8")


def _read_bin_js(path: str) -> tuple[str, bytes]:
    """读取模板 bin 并解码为 JS；bin 缺失抛 FileNotFoundError（由调用方转成报告）。"""
    with zipfile.ZipFile(path) as z:
        raw = z.read(BIN)
    return decode_bin(raw), raw


# ===================== 补丁（幂等） =====================
def is_patched(js) -> bool:
    """判断宏是否已打过全部补丁。

    【P0-2 修复】判据从「本函数内 23 段显式 ``if X not in js`` + ``_MPM`` 兜底」改为
    **唯一权威源** ``core.common.MACRO_PATCH_MARKERS``。原实现里 ``[DATE-LIST-V1]``
    只被本函数显式检查、未登记进清单，而 exe 自检（``macro_patch._verify_template_macro``）
    与 Web 自检（``tplops.macro_status``）只消费清单 ⇒ 同一模板在两侧得出**相反结论**
    （实测：缺该标记时 ``is_patched()`` 判 False、清单口径判 True）。注释原自称
    「同源兜底确保任何一侧新增标记都不会在另一侧漏检」，实际被这次漂移打破。

    判据集 = 清单本身。新增补丁时只改 ``common.MACRO_PATCH_MARKERS`` 一处，
    并由 ``tests/test_template_macro.py::test_is_patched_checks_every_marker``
    双向钉死：清单里每一项都必须是有效判据，且不允许出现"查了却不登记"的判据。

    参数兼容两种形态（一处历史 footgun）：
      - 已解码的 JS 字符串（推荐）；
      - 一个 ``.xlsm`` 文件路径：自动读取并解码 ``xl/JDEData.bin`` 后再判定。
    曾因把路径字符串误当 JS 传入而静默返回 False、误判模板"未打补丁"——现已自动识别。
    """
    # 路径形态：自动读取并解码 bin 后再判定，避免"传路径却按 JS 字面匹配"的误判
    if isinstance(js, str) and os.path.isfile(js) and js.lower().endswith(".xlsm"):
        try:
            with zipfile.ZipFile(js) as z:
                if BIN not in z.namelist():
                    return False
                raw = z.read(BIN)
            js = decode_bin(raw)
        except Exception:
            return False
    try:
        for _tok, _desc in _MPM:
            if _tok not in js:
                return False
    except Exception as exc:  # noqa: BLE001
        # 【P0-2 修复】原来是 ``except Exception: pass``（fail-open）——清单遍历一旦
        # 抛错就径直 ``return True`` 宣告"已打补丁"，与本模块整体 fail-closed 的取向
        # 相反，也是"自检恒绿"最危险的一条路径。改为 fail-closed + 留痕。
        app_logger.info(f"! 宏补丁判据遍历失败（{exc!r}）——按未打补丁处理")
        return False
    return True


def patch_macro_incr(js: str) -> tuple[str, dict[str, object]]:
    """对解码后的 JS 幂等打补丁（21 个 _step_* 分步执行，逐语句等价于拆分前的单函数实现）。

    返回 ``(新JS, 报告)``。报告含各步骤是否执行/是否需要（已打补丁时各步 skipped=True）。

    【2026-09-02 巨型函数拆分】原函数体 617 行按既有 19 段分节注释切为模块级 _step_01~`_step_19`（·_step_20_batch_structure / ·_step_21_compat_helpers 为后加步）：
    行为中立搬迁——段体逐行原样，段内提前返回改为 (new_js, True)、段尾补 (new_js, False)；
    任一步骤 stop=True 即中止后续（等价原「锚点缺失 → 立即返回」，且 already_patched
    保持对原始 js 的判定不变）。等价性由黄金基线 tools/_golden_patch_macro.py 证明。
    """
    report: dict[str, object] = {"already_patched": is_patched(js), "m1": "skipped",
                                  "prefill": "skipped", "batch_func": "skipped", "batch_loop": "skipped",
                                  "append_next": "skipped"}
    new_js = js
    for _step in _PATCH_STEPS:
        new_js, _stop = _step(new_js, report)
        if _stop:
            # 原提前返回语义：不做末次 is_patched 重算（保持对原始 js 的判定）
            return new_js, report
    report["already_patched"] = is_patched(new_js)
    return new_js, report

# ===================== zip 原子重写 / 注入 =====================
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


def inject_macro_from_donor(path: str, donor: str) -> dict[str, object]:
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
            if TRUSTED_DONOR_MACRO_HASHES and sha not in TRUSTED_DONOR_MACRO_HASHES:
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


def verify_macro(path: str) -> dict[str, object]:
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
            rep["patched"] = is_patched(js)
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
def upgrade_macro_from_donor(path: str, donor: str | None = None) -> dict[str, object]:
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
        _backup_template_before_write(path)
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

    after = verify_macro(path)
    return {"ok": bool(after.get("ok")), "donor": src, "replaced_js_bytes": len(new_bin),
            "after": after}


def repair_macro(path: str, donor: str | None = None) -> dict[str, object]:
    """模板宏修复入口：先按世代内补丁修；修不好则**自动升级到当前世代**。

    【2026-10-18】原 `repair_macro` 的行为整体搬进 `_repair_macro_patch_only`，
    本函数成为"补丁优先、升级兜底"的门面 —— GUI 的「修复模板宏」与
    `tools/template_macro.py` CLI 都调它，因此自动补齐对两边同时生效。
    """
    rep = _repair_macro_patch_only(path, donor)
    after = rep.get("after")
    if not isinstance(after, dict):
        # after 的正常取值是 verify 结果 dict（或 None 表示未产出）。
        # 这里用 isinstance 而不是 `or {}` 有两个原因：
        #   ① 类型上 `rep` 是 dict[str, object]，`or {}` 无法把 object 收窄成 dict；
        #   ② 运行时若 after 意外是别的真值（字符串等），`or {}` 会放行到 `.get`
        #      抛 AttributeError，而按"补丁修不好"继续走升级兜底才是正确降级。
        after = {}
    if after.get("ok"):
        return rep
    # 补丁修不好（典型：旧世代宏缺 MF 引擎）⇒ 自动整代升级
    up = upgrade_macro_from_donor(path, donor)
    rep["upgrade"] = up
    if up.get("ok"):
        rep["after"] = up.get("after")
        rep["note"] = ("常规补丁无法配对（旧世代宏缺 MF 引擎），已自动升级为当前世代宏；"
                       "来源 %s。原宏中的自定义函数/录制宏会丢失，备份见同目录 backups/。"
                       % (up.get("donor"),))
    return rep


def _repair_macro_patch_only(path: str, donor: str | None = None) -> dict[str, object]:
    """一键修复模板宏：**缺 bin → 从 donor 注入三件套后再打补丁；有 bin 但未打补丁 → 仅打补丁**。

    返回报告（含 verify 前后对照、备份路径）。幂等：已完好则几乎不改动。
    """
    report: dict[str, Any] = {"path": path, "backup": None, "inject": "none",
                                 "patch": "none", "before": None, "after": None}
    if not os.path.exists(path):
        report["error"] = f"文件不存在: {path}"
        report["after"] = None
        return report

    report["before"] = verify_macro(path)

    # 仅在确实需要改动时才备份，避免对完好模板产生无谓的备份副本
    needs_inject = not report["before"]["has_bin"]
    needs_patch = bool(report["before"]["has_bin"]) and not report["before"]["patched"]
    # 【O1 修复 · 2026-10-14】早退条件必须把「宏关系缺失」算作**需要修复**。
    #
    # 缺陷形态（C 型，本轮真机实测）：原条件只看 has_bin 与 patched，于是
    # 「宏已打补丁但关系被剥离」被判为"已完好"→ 在此**直接 return**，
    # 连备份都不做、ensure_macro_relationship 更无从调用 ⇒ repair 永远修不好。
    # 而 C 型恰是**用户手上的常态**（WPS 每次保存都会剥离合成的 rIdJDEData）。
    needs_rels = bool(report["before"]["has_bin"]) and not report["before"]["has_rels_rid"]
    # 【2026-10-21 · P7-3 方向②】早退前再问一句："**补丁步会不会改东西？**"
    #
    # 缺陷形态：只看 ``is_patched`` ⇒ 模板"已完好"就早退 ⇒ 补丁步**根本不跑**
    # ⇒ 那些"**标记相同、但内容更细**"的修订（如安全门 helper 的**计算模式闸**升级）
    # **永远送不到已打过补丁的模板** ⇒ 老模板继续冒
    # 「AUTO 计算下整块写 ⇒ WPS 崩溃」的风险（2026-10-21 批次 12 实证）。
    #
    # ⇒ 判据改成"补丁步跑一遍，输出是否真的变了" ⇒ 变了就得走完整修复流程
    #    （备份 → 写回）；没变才早退（不产生无谓备份/写盘）。
    _needs_step_refresh = False
    if report["before"]["has_bin"]:
        try:
            _js0, _raw0 = _read_bin_js(path)
            _js1, _rep0 = patch_macro_incr(_js0)
            _needs_step_refresh = (_js1 != _js0)
        except Exception:  # noqa: BLE001 - 读不到/跑不动 ⇒ 按"不需要刷新"处理，交给后续分支报错
            _needs_step_refresh = False
    if not needs_inject and not needs_patch and not needs_rels and not _needs_step_refresh:
        report["inject"] = "none"
        report["patch"] = "already"
        report["after"] = report["before"]
        report["note"] = "模板已完好，无需改动（未创建备份）"
        return report

    # 备份（先于任何写操作）。
    # 【2026-09-02 全检 P1-3】备份改写同目录 backups/ 子目录并纳入自动备份轮转：
    # 此前写工作目录（*.宏备份_*.xlsm），既不受 AUTO_BACKUP_KEEP 轮转管理
    # （会随修复次数无限累积、污染模板目录），又会被 _auto_discover_template
    # 排除规则单独照顾。复用 _backup_template_before_write 的命名与轮转；
    # 备份失败即中止修复（宁可不动模板，绝不无备份地改宏）。
    # 【A16 修复 · P2】备份以下的整个可变段包在 try 里：损坏/被占用包在
    # 注入分支读目标包、safe_rewrite_zip 透读成员时透出的**裸**
    # BadZipFile/PermissionError（英文原文穿透到 GUI/Web）统一归一为中文
    # RuntimeError；safe_rewrite_zip 自身抛出的中文 RuntimeError 不被重复
    # 包装（本 except 只捕前两类）。正常路径行为不变（报告返回原样穿透 try）。
    try:
        bak = _backup_template_before_write(path)
        if not bak:
            report["error"] = "创建修复前备份失败（backups/ 不可写？），已中止修复，模板未被改动。"
            report["after"] = report["before"]
            return report
        report["backup"] = bak

        # 1) 缺 bin → 注入
        if needs_inject:
            d = _find_donor(path, donor)
            if not d:
                report["error"] = ("找不到可用的 donor 模板（无法注入宏）：本目录与 backups/ 下"
                                   "没有任何**确实含宏**的备份或 .xlsm。请手动指定一份带宏的汇总表作 donor。")
                report["after"] = report["before"]
                return report
            inj = inject_macro_from_donor(path, d)
            report["inject"] = inj
            report["donor"] = d
            # 【2026-09-05 P0 根治】注入后硬校验：bin 必须已就位。
            # 原实现不校验就往下走 _read_bin_js，一旦 donor 无 bin 会抛 KeyError
            # （except 只捕 FileNotFoundError）→ 异常穿透，GUI 弹英文原始报错、用户无从下手。
            if not _has_macro_bin(path):
                bin_state = str((inj or {}).get("bin", ""))
                report["error"] = ("宏注入失败：donor「{}」未能提供可用宏（{}）。"
                                   "模板未被继续改动，可从 backups/ 中的备份恢复。".format(os.path.basename(d), bin_state or "原因未知"))
                report["after"] = verify_macro(path)
                return report

        # 2) 打补丁（幂等）
        try:
            js, _raw = _read_bin_js(path)
        except Exception as e:
            # 不局限于 FileNotFoundError：bin 缺失在 zip 层表现为 KeyError，
            # 任何读取失败都必须给出可读的中文原因，而不是让异常穿透到 GUI。
            report["error"] = f"读取宏内容失败：{e}"
            report["after"] = verify_macro(path)
            return report
        # ⚠ 【2026-10-21】不再按 ``is_patched`` 早退：一律跑补丁步
        #   （同标记但内容更细的修订必须送达已打过补丁的模板，见早退处的说明），
        #   **只有输出真的变了才写盘**（避免无谓写盘）。
        new_js, patch_rep = patch_macro_incr(js)
        report["patch"] = patch_rep
        if new_js != js:
            safe_rewrite_zip(path, {BIN: encode_bin(new_js)})
        elif patch_rep.get("already_patched"):
            # 【2026-10-21 · 口径更正】只有「宏**本就已打补丁**」才记 "already"。
            #
            # 判据必须用 ``patch_rep["already_patched"]``（= is_patched(原 JS)），
            # **不能**用「补丁步没改动」——后者会把「**未打补丁、但锚点全缺**」
            # （补丁步真的跑了、真的什么都没改成）谎报成 already，
            # 把「宏还没修好」这个事实掩盖掉（契约用例
            # ``test_repair_macro_during_concurrent_read_returns_409_not_500``
            #  明确要求这一步返回**实际执行明细**而不是 already）。
            report["patch"] = "already"

        # 【A08 修复 · 2026-08-28】「有 bin 仅打补丁」分支从不补建宏关系：
        # 未修补标准模板（bin + CT 覆盖在、rels 缺关系、宏未打补丁）repair 后
        # verify_macro()['ok'] 恒为 False。与 donor 注入分支
        # （inject_macro_from_donor 自带 rels 补齐）行为对齐。
        #
        # 【2026-10-14 修复 · 原先被误放在上面的 `if not is_patched` 分支内】
        # 缺陷形态（C 型，本轮真机实测）：宏**已打补丁**但关系被剥离时走
        # else 分支 ⇒ 永不补建，repair 后仍 ok=False。
        # 该形态恰恰是**用户手上的常态** —— WPS 每次保存都会剥离合成关系。
        # 现移到 if/else 之外**无条件执行**：ensure_macro_relationship 自身
        # 幂等（关系已存在即返回 already，不写盘、不产生新备份），故对
        # 正常路径零副作用。
        ensure_macro_relationship(path)

        report["after"] = verify_macro(path)
        return report
    except (zipfile.BadZipFile, PermissionError) as e:
        raise RuntimeError(
            "模板文件损坏或已被占用，无法读取：%s（%s: %s）"
            % (path, type(e).__name__, e)) from e


def patch_template(path: str, donor: str | None = None) -> dict[str, Any]:
    """GUI「一键补丁模板」入口：检测并幂等修复模板宏，返回结构化报告。

    即 ``repair_macro`` 的对外别名，供 ``app_window`` 运行时直接调用
    （SSOT 在 core，随 exe 打包，不依赖 dev_tools）。"""
    return repair_macro(path, donor)
