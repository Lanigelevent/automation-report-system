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

import os
import zipfile
from typing import Any

from monitor_tool.core import template_patch_ops as _tp_ops

# 2026-09-02（ADR-3）：MACRO_PATCH_MARKERS / _backup_template_before_write 原在函数内
# 延迟 import（历史破环残留）。common 无 core 依赖、macro_patch 不反向 import
# template_patch（环已解耦）→ 按决策③前移至顶部。
from monitor_tool.core.common import MACRO_PATCH_MARKERS as _MPM
from monitor_tool.core.macro_patch import _backup_template_before_write

# 2026-12-31 A4d：bin 编解码/外壳重建抽到 template_bin.py（纯搬移，显式再导出）
from monitor_tool.core.template_bin import _escape_codetext as _escape_codetext
from monitor_tool.core.template_bin import _normalize_shell as _normalize_shell
from monitor_tool.core.template_bin import _read_bin_js
from monitor_tool.core.template_bin import decode_bin as decode_bin
from monitor_tool.core.template_bin import encode_bin as encode_bin
from monitor_tool.core.template_patch_ops import _bin_encoding_ok as _bin_encoding_ok
from monitor_tool.core.template_patch_ops import (
    _extract_jde_extension_relationship as _extract_jde_extension_relationship,
)
from monitor_tool.core.template_patch_ops import (
    _extract_jdedata_override as _extract_jdedata_override,
)
from monitor_tool.core.template_patch_ops import (
    _extract_jdedata_relationship as _extract_jdedata_relationship,
)
from monitor_tool.core.template_patch_ops import _find_donor as _find_donor
from monitor_tool.core.template_patch_ops import _has_macro_bin as _has_macro_bin
from monitor_tool.core.template_patch_ops import _has_macro_relationship as _has_macro_relationship
from monitor_tool.core.template_patch_ops import _insert_before_close as _insert_before_close
from monitor_tool.core.template_patch_ops import _is_valid_jdedata_bin as _is_valid_jdedata_bin
from monitor_tool.core.template_patch_ops import _synthesize_override as _synthesize_override
from monitor_tool.core.template_patch_ops import (
    _synthesize_relationship as _synthesize_relationship,
)
from monitor_tool.core.template_patch_ops import (
    ensure_macro_relationship as ensure_macro_relationship,
)
from monitor_tool.core.template_patch_ops import safe_rewrite_zip as safe_rewrite_zip

# ============================================================================
# 【行数债轮 · 2026-10-24】JSA 补丁步骤机已搬到 template_steps.py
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
# 【行数债轮 · 2026-10-24】JSA 宏常量段已搬到 template_vba.py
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
def inject_macro_from_donor(path: str, donor: str) -> dict[str, object]:
    """从 donor 注入宏三件套（实现见 template_patch_ops；白名单动态传入保 patch 面）。"""
    return _tp_ops.inject_macro_from_donor(
        path, donor, trusted_hashes=TRUSTED_DONOR_MACRO_HASHES)


def verify_macro(path: str) -> dict[str, object]:
    """只读校验模板宏完整性（实现见 template_patch_ops；注入 is_patched 保 patch 面）。"""
    return _tp_ops.verify_macro(path, is_patched_fn=is_patched)


def upgrade_macro_from_donor(path: str, donor: str | None = None) -> dict[str, object]:
    """把当前世代宏引擎整体写入模板（实现见 template_patch_ops；注入备份/校验回调）。"""
    return _tp_ops.upgrade_macro_from_donor(
        path, donor, backup_fn=_backup_template_before_write, verify_fn=verify_macro)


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
