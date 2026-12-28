# -*- coding: utf-8 -*-
"""template_patch 七步补丁与纯文本工具的三态行为测试（2026-10-15 覆盖率收口轮）。

背景
----
``_step_01~07`` 是带**标记门控**的纯文本 JSA 变换（每步三态：
``patched``（旧锚在场）→ ``already``（新标记在场）→ ``error/skipped: anchor not found``）。
既有套件 ``test_template_macro.py`` 用**真实模板**走主路径（patched / already），
但「锚点缺失」分支此前只能靠意外触达——而这些分支的语义是**数据安全关键**：
返回 ``True`` 表示「正文与预期形态不符」，上层会告警而非静默通过。

本文件用**合成 JSA**（模块常量拼装，不复制锚点字面量——常量漂移时测试随源走）
系统性驱动每个步骤的三个分支 + 三个纯文本工具的失败形态：
``_replace_for_loop``（未配对 → None）、``brace_extract``（无锚/未配对）、
``hoist_nested_functions``（无嵌套/已上提/正常上提）。

隔离声明：零 WPS、零文件 IO——纯字符串进出。

运行： py -3 -m pytest tests/test_template_patch_steps.py -q
"""
from __future__ import annotations

import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for _p in (_ROOT, os.path.join(_ROOT, "src"), _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import monitor_tool.core.template_patch as tp  # noqa: E402

# ---------------------------------------------------------------------------
# 合成 JSA 片段（引用模块常量，不复制字面量）
# ---------------------------------------------------------------------------

PREFILL_FN = (
    "function _mfPrefillFromPreviousDate(ws, insCol) {\n"
    "        var prev = ws.Cells(1, insCol - 1).Value2;\n"
    "        for (var r = 2; r <= 5; r++) { ws.Cells(r, insCol).Value2 = prev; }\n"
    "    }"
)

READ_GEN_FN = (
    "function _mfReadGenParams() {\n"
    '        var periods = 3;\n'
    "        return { periods: periods };\n"
    "    }"
)

BATCH_FN = (
    "function MF_AppendDateColumns(ws, datesArr) {\n"
    "        var old = MF_AppendDateColumn(ws, datesArr[0], { placeholder: \"\" });\n"
    "        return old;\n"
    "    }"
)

LOOP_JS = (
    "function MF_AddColumnsToSheets(wb, dates) {\n"
    "        for (var p = 0; p < genDates.length; p++) {\n"
    '            var x = genDates[p];\n'
    "        }\n"
    "    }"
)

OLD_NI_JS = "\n".join([
    "function noop() {",
    '                if (njCol > 0 && niCol > 0) {',
    '                    var fNJ = "=" + Llast + "$1";',
    '                    var fNI = "=" + Lprev + "$1";',
    '                    for (var r = r1; r <= r2; r++) {',
    '                        ws.Cells(r, njCol).Formula = fNJ;',
    '                        ws.Cells(r, niCol).Formula = fNI;',
    '                    }',
    '                    sheetFixed = true;',
    '                }',
    "}",
])


# ---------------------------------------------------------------------------
# _step_01 M1 期数上限
# ---------------------------------------------------------------------------

def test_step01_three_states():
    rep: dict = {}
    out, abort = tp._step_01_m1("x = 1;", rep)
    assert abort is False and "m1" not in rep, "无锚无新值 → 不动也不留状态"
    out, _ = tp._step_01_m1(tp.OLD_M1, rep)
    assert rep["m1"] == "patched" and tp.NEW_M1 in out and tp.OLD_M1 not in out
    out, _ = tp._step_01_m1("if (gen.periods > 3650) return;", rep)
    assert rep["m1"] == "already" and out == "if (gen.periods > 3650) return;"


# ---------------------------------------------------------------------------
# _step_02 prefill 重写
# ---------------------------------------------------------------------------

def test_step02_three_states():
    js = PREFILL_FN
    rep: dict = {}
    out, abort = tp._step_02_prefill(js, rep)
    assert abort is False and rep["prefill"] == "patched"
    assert tp._NEW_PREFILL in out and "function _mfPrefillFromPreviousDate" in out
    # already：函数体已含 $I$ 绝对引用
    rep2: dict = {}
    js2 = ("function _mfPrefillFromPreviousDate(ws, insCol) {\n"
           '        if (ws.Columns(1).Cells(2).Formula.indexOf("$I$") >= 0) return;\n'
           "    }")
    out2, abort2 = tp._step_02_prefill(js2, rep2)
    assert abort2 is False and rep2["prefill"] == "already" and out2 == js2
    # 锚点缺失 → error + abort=True（数据安全：正文形态不符必须显式上报）
    rep3: dict = {}
    out3, abort3 = tp._step_02_prefill("function other() {}", rep3)
    assert abort3 is True and rep3["prefill"] == "error: anchor not found"
    assert out3 == "function other() {}", "error 态不得改动正文"


# ---------------------------------------------------------------------------
# _step_03 批量追加
# ---------------------------------------------------------------------------

def test_step03_batch_func_insert_and_update():
    # 无批量函数 → 插入（patched）；有 → 整体替换（updated）
    # （⚠ 夹具须带循环锚：批量函数分支后会继续走循环子支，锚缺失会提前 abort）
    rep: dict = {}
    js = ("function MF_AppendDateColumn(ws, date, opts) {\n    return 1;\n}\n" + LOOP_JS)
    out, abort = tp._step_03_batch(js, rep)
    assert abort is False and rep["batch_func"] == "patched"
    assert "function MF_AppendDateColumns(ws, datesArr) {" in out
    rep2: dict = {}
    js2 = BATCH_FN + "\n" + LOOP_JS
    out2, _ = tp._step_03_batch(js2, rep2)
    assert rep2["batch_func"] == "updated"
    assert tp.MF_APPEND_BATCH_FUNC in out2 and BATCH_FN not in out2


def test_step03_loop_patch_and_states():
    # 循环改写（patched）
    rep: dict = {}
    js = "function MF_AppendDateColumn(ws, date, opts) {\n    return 1;\n}\n" + LOOP_JS
    out, abort = tp._step_03_batch(js, rep)
    assert abort is False and rep["batch_loop"] == "patched"
    assert tp.BATCH_MARKER in out and "MF_AppendDateColumns(ws, newDates)" in out
    assert "var newDates = [];" in out, "旧逐列循环必须被改写为「过滤已存在日期 + 分流单条/批量」形态"
    # already：标记在场
    rep2: dict = {}
    tp._step_03_batch("x = 1; " + tp.BATCH_MARKER, rep2)
    assert rep2["batch_loop"] == "already"
    # 锚点缺失 → error + abort
    rep3: dict = {}
    out3, abort3 = tp._step_03_batch("function MF_AppendDateColumn(ws, date, opts) {\n}\n", rep3)
    assert abort3 is True and rep3["batch_loop"] == "error: anchor not found"


# ---------------------------------------------------------------------------
# _step_03 ↔ _step_12 往返：批量函数体内**别的补丁步注入的内容**不得被抹掉
#
# 缺陷形态（2026-10-21 实测复现，根因在 _step_03_batch）：
#   _step_03 对已存在的批量函数做**整体替换**（用常量 MF_APPEND_BATCH_FUNC 覆盖）
#   ⇒ 把 _step_12_block_hdr 注入进该函数的 ``[BLOCK-HDR-V1]`` 块头行同步块一并抹掉
#   ⇒ 而 _step_12 的判据是**全文标记**（别处已存在 BLOCK-HDR-V1 就判 already）
#   ⇒ 被抹掉的块**不会**再补回来
#   ⇒ **二次打补丁静默丢失块头行同步**（双块表块2 的日期取自其块头行 ⇒ 数据级后果）。
#
# 修法：_step_03 只对**老世代**（无 V3 标记）批量函数整体替换；V3 世代原样保留。
#
# 判别力：把「V3 标记在场 ⇒ 跳过替换」还原成「无条件整体替换」⇒ 本用例立即红
# （batch_func 由 already 变 updated，且块头同步块从批量函数体消失）。已实测。
# ---------------------------------------------------------------------------

# 单列入口的**块头锚点 A** 原形态（_OLD_BH_A 的逐字形态）
SINGLE_FN_WITH_HDR_ANCHOR = (
    "function MF_AppendDateColumn(ws, date, opts) {\n"
    "    var hdrCell = ws.Cells(1, insCol);\n"
    "    hdrCell.Value2 = _mfDateToSerial(date);\n"
    '    try { hdrCell.NumberFormat = "yyyy-mm-dd"; } catch (e) {}\n'
    "}"
)

# 批量循环入口（带 BATCH_MARKER ⇒ _step_03 的循环分支判 already，不动它）
LOOP_JS_MARKED = (
    "function MF_AddColumnsToSheets(wb, dates) {\n"
    "        " + tp.BATCH_MARKER + " 单条走已验证路径；多条合并为单次插入\n"
    "        for (var p = 0; p < genDates.length; p++) {\n"
    "            var x = genDates[p];\n"
    "        }\n"
    "    }"
)

BATCH_FN_ANCHOR = "function MF_AppendDateColumns(ws, datesArr) {"


def test_step03_step12_roundtrip_keeps_block_hdr():
    """二次执行补丁步（03 替换 + 12 注入）必须保住块头行同步块。"""
    js = (SINGLE_FN_WITH_HDR_ANCHOR + "\n\n" + tp.MF_APPEND_BATCH_FUNC
          + "\n\n" + LOOP_JS_MARKED)

    # ---- 1) V3 批量函数：_step_03 不得整体替换 ----
    rep1: dict = {}
    out1, abort1 = tp._step_03_batch(js, rep1)
    assert abort1 is False, "夹具不完整（循环锚点缺失）"
    assert rep1["batch_func"] == "already", (
        "已是当前世代的批量函数不得被整体替换（实际=%r）" % rep1["batch_func"])
    assert out1 == js, "当前世代批量函数必须逐字保留（别的补丁步可能往里注入内容）"

    # ---- 2) _step_12 注入块头行同步块 ----
    rep2: dict = {}
    out2, abort2 = tp._step_12_block_hdr(out1, rep2)
    assert abort2 is False
    batch2 = tp.brace_extract(out2, BATCH_FN_ANCHOR)
    assert batch2 and tp.BLOCK_HDR_VER in batch2, \
        "_step_12 必须把块头行同步块注入批量入口"

    # ---- 3) 二次 _step_03：不得把上一步注入的块抹掉 ----
    rep3: dict = {}
    out3, abort3 = tp._step_03_batch(out2, rep3)
    assert abort3 is False
    assert rep3["batch_func"] == "already"
    assert out3 == out2, \
        "二次 _step_03 改动了批量函数体 ⇒ 别的补丁步注入的内容被抹掉（非幂等）"
    batch3 = tp.brace_extract(out3, BATCH_FN_ANCHOR)
    assert batch3 and tp.BLOCK_HDR_VER in batch3, \
        "块头行同步块在二次 _step_03 后消失 ⇒ 双块表块2 日期将不同步"


# ---------------------------------------------------------------------------
# 批量入口的块头行同步（2026-10-21 · 方向② 后续项）
#
# 缺陷形态（真机取证，logs/_probe_block_hdr.py）：
#   canonical 批量函数 `MF_AppendDateColumns` **只写行1** ⇒ 双块表（如立柱水平位移：
#   块1 表头行 1、块2 表头行 47）**块2 的表头行拿不到新日期**
#   ⇒ `_mfFindDateCol(块2, 新日期)` 恒 -1 ⇒ 自动填充路径(MF_AutoFill)会**再插一列**
#   ⇒ 同一日期出现两列。实测输出：
#     BATCH row1=44053,44056 | row47=44051,44051   ← 行47 是旧值
#     SINGLE row1=44059 | row47=44059              ← 单列入口正确
#     _mfFindDateCol(块2, d1)=-1 ⇒ 会（重复列）
#
# 修法：块头同步块**进 canonical**（单一真值源）+ 版本标记升 V4（否则老模板拿不到）。
# 判别力：① 把 canonical 里的块去掉 ⇒ 用例 ① 红；② 把版本判据去掉 ⇒ 用例 ③ 红。
# ---------------------------------------------------------------------------

def test_batch_canonical_carries_block_hdr_sync():
    """canonical 批量函数必须内含块头行同步块（与 step12 注入**同一段文本**）。"""
    assert tp.BLOCK_HDR_VER in tp.MF_APPEND_BATCH_FUNC, \
        "canonical 批量函数必须内含 [BLOCK-HDR-V1] 块头行同步块（否则批量路径丢块2 日期）"
    # 与 step_12 的 B 锚点必须是**同一段文本**（两处各写一份 ⇒ 整体替换时会互踩）
    assert tp._BLOCK_HDR_BATCH_SNIPPET in tp.MF_APPEND_BATCH_FUNC, \
        "canonical 必须用共享片段（单一真值源）"
    # 片段本身必须真能命中批量函数的表头锚点（否则是死代码）
    assert "ws.Cells(_bhRow2, col)" in tp._BLOCK_HDR_BATCH_SNIPPET, \
        "块头同步块必须写到「各块的表头行 × 本次新增的列」"
    assert "_mfDateToSerial(dt)" in tp._BLOCK_HDR_BATCH_SNIPPET, \
        "块头同步块必须写序列号（写 raw jsDate 会被 WPS 按 UTC 存成前一天 16:00）"


def _single_fn_new_form():
    """单列入口的**新形态**（已含块头同步块）：片段必须插在函数闭合括号**之前**，
    且与 ``_NEW_BH_A`` 的拼接方式逐字一致（否则判据认不出"已是新形态"）。"""
    head, sep, tail = SINGLE_FN_WITH_HDR_ANCHOR.rpartition("}")
    return head.rstrip("\n") + tp._BLOCK_HDR_SINGLE_SNIPPET + sep + tail


def test_step12_does_not_double_inject_block_hdr():
    """canonical 已含块头同步块时，_step_12 不得**再注入一遍**（否则块头同步块重复）。"""
    js = (_single_fn_new_form() + "\n\n" + tp.MF_APPEND_BATCH_FUNC + "\n\n" + LOOP_JS_MARKED)
    rep: dict = {}
    out, abort = tp._step_12_block_hdr(js, rep)
    assert abort is False
    batch = tp.brace_extract(out, BATCH_FN_ANCHOR)
    assert batch.count(tp.BLOCK_HDR_VER) == 1, (
        "批量入口里的块头同步块必须**恰好 1 处**（重复注入 ⇒ 宏里跑两遍同步块）；实际 %d"
        % batch.count(tp.BLOCK_HDR_VER))
    assert rep["block_hdr"] == "already", rep["block_hdr"]
    # 单列入口同理：已含新形态 ⇒ 不再注入
    single = tp.brace_extract(out, "function MF_AppendDateColumn(ws, date, opts) {")
    assert single.count(tp.BLOCK_HDR_VER) == 1, (
        "单列入口里的块头同步块必须恰好 1 处；实际 %d" % single.count(tp.BLOCK_HDR_VER))


def test_v3_batch_function_upgrades_to_v4():
    """老模板（V3 批量函数）必须能被升级到 V4（拿到块头行同步）。

    为什么这条必需：`_step_03` 的规则是「批量函数里已有**当前版本标记** ⇒ 原样保留」
    ⇒ 若只改常量不升版本号，**已打过 V3 的模板会被这条规则挡住**，永远拿不到新内容。
    """
    v3_fn = tp.MF_APPEND_BATCH_FUNC.replace(tp.BATCH_FUNC_VER, "// [BATCH-FUNC-V3]", 1)
    assert tp.BATCH_FUNC_VER not in v3_fn, "构造前提：V3 形态里没有当前版本标记"
    js = (SINGLE_FN_WITH_HDR_ANCHOR + "\n\n" + v3_fn + "\n\n" + LOOP_JS_MARKED)

    rep: dict = {}
    out, abort = tp._step_03_batch(js, rep)
    assert abort is False
    assert rep["batch_func"] == "updated", (
        "V3 批量函数必须被整体替换成当前世代（实际=%r）" % rep["batch_func"])
    batch = tp.brace_extract(out, BATCH_FN_ANCHOR)
    assert tp.BATCH_FUNC_VER in batch, "替换后必须带当前版本标记"
    assert tp.BLOCK_HDR_VER in batch, \
        "替换后必须带块头行同步块（老模板的核心诉求：批量路径不再丢块2 日期）"
    # 幂等：再来一次不得改动
    rep2: dict = {}
    out2, _ = tp._step_03_batch(out, rep2)
    assert rep2["batch_func"] == "already"
    assert out2 == out


# ---------------------------------------------------------------------------
# _step_26 块头行日期**回写**（预填收尾）——真机取证后的第二处必要修复
#
# 缺陷形态（2026-10-21 真机取证，logs/_probe_block_hdr.py）：
#   预填 `_mfPrefillFromPreviousDate` 把**上一列的整列值**（rows 2..maxRow）复制到新列
#   ⇒ 双块表的**块2 表头行**（行 47）也在其中 ⇒ 它上面的日期被复制成**上一个日期**
#   ⇒ 把 `[BLOCK-HDR-V1]` 同步块刚写进去的新日期**覆盖掉**
#   ⇒ 实测：同步块写完的值在预填之后消失 ⇒ 块2 永远认不出新日期
#   ⇒ **2026-08-30 加的 `[BLOCK-HDR-V1]` 至此从未真正生效**（两条路径都中招）。
#
# 修法：回写必须放在**预填内部**（预填是两条追加路径共同的最后一写）。
# 判别力：把回写步从 _PATCH_STEPS 删掉 ⇒ 真机闸判红；把回写块从预填里删掉 ⇒ 真机闸
#   的反向对照判红（两道都已实测）。
# ---------------------------------------------------------------------------

PREFILL_FN_OLD = (
    "function _mfPrefillFromPreviousDate(ws, insCol) {\n"
    "    var prof = MF_DetectSheet(ws);\n"
    "    var prevDateCol = -1;\n"
    "    for (var i = 0; i < prof.blocks.length; i++) {\n"
    "        var dcs = prof.blocks[i].dateCols;\n"
    "    }\n"
    "}"
)


def test_step26_block_hdr_restore_injects_and_is_idempotent():
    """回写步必须把回写块插到**预填函数体末尾**，且幂等。"""
    rep: dict = {}
    out, abort = tp._step_26_block_hdr_restore(PREFILL_FN_OLD, rep)
    assert abort is False
    assert rep["block_hdr_restore"] == "patched", rep["block_hdr_restore"]
    fn = tp.brace_extract(out, "function _mfPrefillFromPreviousDate(ws, insCol) {")
    assert fn and tp.BLOCK_HDR_RESTORE_VER in fn, "回写块必须进预填函数体"
    # 必须在**函数体末尾**（预填是最后一写 ⇒ 回写要压过它）
    assert fn.rstrip().endswith("} catch (eBHR) {}\n}"), \
        "回写块必须插在函数闭合括号之前（否则预填的写入会盖掉它）"
    # 幂等
    rep2: dict = {}
    out2, abort2 = tp._step_26_block_hdr_restore(out, rep2)
    assert abort2 is False
    assert rep2["block_hdr_restore"] == "already", rep2["block_hdr_restore"]
    assert out2 == out, "二次执行必须逐字不变"


def test_step26_block_hdr_restore_semantics():
    """回写块的三条语义：值取**新列行1**、写**各块头行**、只写 headerRow≠1 的块。"""
    js = tp._BLOCK_HDR_RESTORE_JS
    assert "ws.Cells(1, insCol).Value2" in js, \
        "回写的值必须取**新列行1 的日期**（无需知道日期本身 ⇒ 两条路径都成立）"
    assert "ws.Cells(_bhr, insCol)" in js, "必须写到**各块的块头行**"
    assert "_bhr !== 1" in js, "只写非行1 的块头（行1 本来就是主表头）"
    assert "prof.blocks.length" in js, "必须遍历 prof.blocks（双块表的块2 也在其中）"
    assert "_mfIsEmpty(_bhr1)" in js, "行1 没日期时**不得写**（避免把块头行清空）"


def test_step26_block_hdr_restore_anchor_missing():
    """锚点缺失 → error + abort（不得静默通过）。"""
    rep: dict = {}
    out, abort = tp._step_26_block_hdr_restore("function other() {}", rep)
    assert abort is True
    assert rep["block_hdr_restore"] == "error: anchor not found", rep["block_hdr_restore"]
    assert out == "function other() {}", "error 态不得改动正文"


# ---------------------------------------------------------------------------
# _step_04 显式日期清单（5 个子分支 × patch/already/error）
# ---------------------------------------------------------------------------

DL_INIT_OLD = 'this.GEN_START_DATE = (getVal("GEN_START_DATE", "") || "").toString().trim();'


def test_step04_init_and_default_branches():
    rep: dict = {}
    js = (DL_INIT_OLD + '\n    this.GEN_START_DATE = "";\n'
          + READ_GEN_FN)      # ⚠ 带 read_gen_params 锚，否则提前 abort
    out, abort = tp._step_04_date_list(js, rep)
    assert abort is False
    assert rep["cfg_date_list"] == "patched" and 'this.GEN_DATE_LIST = (getVal("GEN_DATE_LIST"' in out
    assert rep["cfg_def_date_list"] == "patched" and 'this.GEN_DATE_LIST = "";' in out
    # already（两子分支）
    rep2: dict = {}
    js2 = 'this.GEN_DATE_LIST = "";\nthis.GEN_DATE_LIST = x;'
    tp._step_04_date_list(js2, rep2)
    assert rep2["cfg_date_list"] == "already" and rep2["cfg_def_date_list"] == "already"


def test_step04_parse_and_readgen_and_msg():
    # parse_date_list：注入 / already
    rep: dict = {}
    js = "function _mfReadGenParams() {\n    return 1;\n}"
    out, _ = tp._step_04_date_list(js, rep)
    assert rep["parse_date_list"] == "patched" and "function _mfParseDateList(" in out
    rep2: dict = {}
    tp._step_04_date_list("function _mfParseDateList(x) {}", rep2)
    assert rep2["parse_date_list"] == "already"
    # read_gen_params：patched（重写含 DATE_LIST_MARKER 的版本）
    rep3: dict = {}
    js3 = READ_GEN_FN
    out3, abort3 = tp._step_04_date_list(js3, rep3)
    assert abort3 is False and rep3["read_gen_params"] == "patched"
    assert tp.DATE_LIST_MARKER in out3
    # read_gen_params：already（函数体已含标记）
    rep4: dict = {}
    marked = READ_GEN_FN.replace("{\n", "{\n    " + tp.DATE_LIST_MARKER + "\n", 1)
    tp._step_04_date_list(marked, rep4)
    assert rep4["read_gen_params"] == "already"
    # read_gen_params：锚点缺失 → error + abort
    rep5: dict = {}
    out5, abort5 = tp._step_04_date_list("function _mfParseDateList(x) {}", rep5)
    assert abort5 is True and rep5["read_gen_params"] == "error: anchor not found"
    # msg：patched / already（⚠ 必须带 _mfReadGenParams 锚，否则在 read_gen_params 子支
    # 提前 error 返回，msg 分支不可达）
    DL_MSG_OLD = ('    if (gen.periods > 1) msg += "\\n（连续生成 " + gen.periods'
                  ' + " 期，间隔 " + gen.interval + " 天）";')
    rep6: dict = {}
    out6, abort6 = tp._step_04_date_list(READ_GEN_FN + "\n" + DL_MSG_OLD, rep6)
    assert abort6 is False and rep6["date_list_msg"] == "patched"
    assert "日期清单精确追加" in out6
    rep7: dict = {}
    tp._step_04_date_list(READ_GEN_FN + '\nmsg += "日期清单精确追加 N 期";', rep7)
    assert rep7["date_list_msg"] == "already"


# ---------------------------------------------------------------------------
# _step_05 fix_rate / _step_06 prev_value / _step_07 silent
# ---------------------------------------------------------------------------

def test_step05_three_states():
    rep: dict = {}
    out, abort = tp._step_05_fix_rate("function MF_AddColumnsToSheets(wb) {", rep)
    assert abort is False and rep["fix_rate"] == "patched"
    assert tp.MF_FIX_RATE_FUNC in out
    rep2: dict = {}
    tp._step_05_fix_rate("x = 1; " + tp.FIX_RATE_VER, rep2)
    assert rep2["fix_rate"] == "already"
    rep3: dict = {}
    out3, abort3 = tp._step_05_fix_rate("function other() {}", rep3)
    assert abort3 is False and rep3["fix_rate"] == "error: anchor not found"
    assert out3 == "function other() {}"


def test_step06_prev_value_three_states():
    rep: dict = {}
    out, abort = tp._step_06_prev_value(OLD_NI_JS, rep)
    assert abort is False and rep["prev_value"] == "patched"
    assert tp.PREV_VALUE_VER in out and ".Value2 = pv" in out
    assert '= "=" + Lprev + "$1";' not in out, "旧 NI 公式写法必须被替换为静态序列号"
    rep2: dict = {}
    tp._step_06_prev_value("x = 1; " + tp.PREV_VALUE_VER, rep2)
    assert rep2["prev_value"] == "already"
    rep3: dict = {}
    out3, abort3 = tp._step_06_prev_value("function other() {}", rep3)
    assert abort3 is False and rep3["prev_value"] == "skipped: anchor not found"
    assert out3 == "function other() {}", "skipped 态不得改动正文"


def test_step07_silent_three_states():
    OLD_MSG = 'MsgBox(perfReport, 0, "完成");'
    rep: dict = {}
    out, abort = tp._step_07_silent_complete("x = 1; " + OLD_MSG, rep)
    assert abort is False and rep["silent_complete"] == "patched"
    assert tp.SILENT_COMPLETE_VER in out and "MF_IsSilent()" in out
    rep2: dict = {}
    tp._step_07_silent_complete("x = 1; " + tp.SILENT_COMPLETE_VER, rep2)
    assert rep2["silent_complete"] == "already"
    rep3: dict = {}
    out3, abort3 = tp._step_07_silent_complete("function other() {}", rep3)
    assert abort3 is False and rep3["silent_complete"] == "skipped: anchor not found"
    assert out3 == "function other() {}"


# ---------------------------------------------------------------------------
# 纯文本工具的失败形态
# ---------------------------------------------------------------------------

def test_replace_for_loop_failures():
    assert tp._replace_for_loop("no anchor here", "for (...) {", "X") is None, "锚不在 → None"
    unbalanced = "for (var i = 0; i < n; i++) {\n    x = 1;"      # 无闭合
    assert tp._replace_for_loop(unbalanced, "for (var i = 0; i < n; i++) {", "X") is None, \
        "括号不配对 → None（数据安全：不半改正文）"


def test_brace_extract_failures():
    assert tp.brace_extract("function a() {}", "function b() {") is None, "锚不在 → None"
    # ⚠ 未闭合的**实际语义**是「截到文末」而非 None —— 这是已知风险点：
    # 调用方全部靠标记门控（already 分支先行）杬住；此处锁定现状以防无意识变更。
    assert tp.brace_extract("function a() {\n    x = 1;", "function a() {") == "function a() {\n    x = 1;"
    got = tp.brace_extract("function a() {\n    return 1;\n}", "function a() {")
    assert got is not None and "return 1;" in got


def test_hoist_nested_functions_states():
    # 已上提（标记在场）→ 原样返回
    hoisted = "x = 1; " + tp.SCOPE_HOIST_VER
    assert tp.hoist_nested_functions(hoisted) == (hoisted, [])
    # 无嵌套函数 → 原样返回
    plain = "function main() { return 1; }"
    assert tp.hoist_nested_functions(plain) == (plain, [])
    # 正常上提：嵌套在 initGlobals 内的 HOIST_FUNCS 提到 getExcelConsts 之后
    js = (
        "function initGlobals(ctx) {\n"
        "    function isSystemSheet(name) {\n"
        "        return true;\n"
        "    }\n"
        "}\n"
        "function getExcelConsts() {\n"
        "    return 1;\n"
        "}\n"
    )
    out, moved = tp.hoist_nested_functions(js)
    assert moved == ["isSystemSheet"], "只上提 HOIST_FUNCS 清单内的函数"
    assert tp.SCOPE_HOIST_VER in out
    assert out.index("function isSystemSheet(name)") > out.index("function getExcelConsts()"), \
        "上提函数必须插在 getExcelConsts 块之后"
    assert "function initGlobals(ctx) {\n}" in out, "原嵌套位必须摘除"


# ---------------------------------------------------------------------------
# _normalize_shell / strip_top_level_module_export 剩余分支
# ---------------------------------------------------------------------------

def test_normalize_shell_rebuilds_xml_shell():
    # 无 XML 外壳 → 原样返回（不碰纯 JSA）
    js = "function a() {\r\n    return 1;\r\n}"
    assert tp._normalize_shell(js) == js
    # 有 XML 外壳 → 重建（幂等：窗体属性规范化、functionsdata 补齐）
    xml = ('<?xml version="1.0"?>\n<document>\n'
           '    <codemodule name="Module1" id="1">\n'
           '        <window cursorpos="7" />\n'
           '        <codetext><![CDATA[function a() {\n    return 1;\n}]]></codetext>\n'
           '    </codemodule>\n'
           '</document>')
    out = tp._normalize_shell(xml)
    assert out.startswith(tp._BIN_HEAD) and "functionsdata" in out
    assert "function a() {" in out, "codetext 正文必须原样保留"
    out2 = tp._normalize_shell(out)
    assert out2 == out, "重建后的外壳必须幂等"


# --------------------------------------------------------------------------- #
# 【2026-10-21 P7-3 方向②】_step_25_fixrate_vectorize（速率修正整块化）
#
# 语义由**真机**证明（tests/verify_macro_vectorize_equiv.py：旧宏 vs 新宏
# ⇒ 公式层逐格相等 + `[VEC]` 留痕证明整块路径真被走到且零异常回退）。
# 本组 CPU 守卫覆盖**补丁器自身**的三态与结构不变量（不碰 WPS、零文件 IO）。
# --------------------------------------------------------------------------- #

# 合成 JSA：模拟 PREV-VALUE 迁移后的 MF_FixRateFormula 形态（**不复制字面量**：
# 真实锚点由 _FIXRATE_NJ_NI_RE / _FIXRATE_NA_RE 匹配 ⇒ 常量漂移时测试随源走）。
OLD_FIXRATE_JS = (
    "function MF_FixRateFormula() {\n"
    "    var ws = Application.ActiveWorkbook.Worksheets(1);\n"
    "    if (njCol > 0 && niCol > 0) {\n"
    "        var fNJ = \"=\" + Llast + \"$1\";\n"
    "        var pv = ws.Cells(1, prevDateCol).Value2;\n"
    "        for (var r = r1; r <= r2; r++) {\n"
    "            ws.Cells(r, njCol).Formula = fNJ;\n"
    "            ws.Cells(r, niCol).Value2 = pv;\n"
    "        }\n"
    "        sheetFixed = true;\n"
    "    }\n"
    "    if (naCol > 0) {\n"
    "        for (var r3 = r1; r3 <= r2; r3++) {\n"
    "            ws.Cells(r3, naCol).Formula = \"=\" + Lprev + r3;\n"
    "        }\n"
    "        sheetNa = true;\n"
    "    }\n"
    "    var msg = \"已修复变化速率（按实际间隔天数）：\" + fixed + \" 张表；上次高程动态化：\" + naFixed + \" 张表；归一化文本日期表头：\" + norm + \" 列。\";\n"
    "    return msg;\n"
    "}\n"
)


def test_step25_fixrate_vectorize_three_states():
    """三态：patched（锚点在场）→ already（标记在场）→ skipped（锚点缺失）。"""
    rep: dict = {}
    out, abort = tp._step_25_fixrate_vectorize(OLD_FIXRATE_JS + "</codetext>", rep)
    assert abort is False
    assert rep["fixrate_vec"] == "patched(2/2)", rep["fixrate_vec"]
    assert tp.FIXRATE_VEC_VER in out

    rep2: dict = {}
    out2, abort2 = tp._step_25_fixrate_vectorize(out, rep2)   # 用"第一次的产物"当 already 输入
    assert abort2 is False and rep2["fixrate_vec"] == "already", rep2["fixrate_vec"]
    assert out2 == out, "already 态必须逐字不变"

    rep3: dict = {}
    out3, abort3 = tp._step_25_fixrate_vectorize("function other() {}", rep3)
    assert abort3 is False
    assert rep3["fixrate_vec"] == "skipped: anchor not found"
    assert out3 == "function other() {}", "skipped 态不得改动正文"


def test_step25_keeps_per_cell_fallback():
    """**整块写失败必须退回逐格**（回退路径不许被优化掉）。

    ⚠ 这是数据安全关键：整块写在合并格/异常时可能写坏 ⇒ 必须有逐格兜底。
    """
    rep: dict = {}
    out, _ = tp._step_25_fixrate_vectorize(OLD_FIXRATE_JS + "</codetext>", rep)
    # NJ/NI：整块写 + 逐格回退**两条路都在**
    assert "ws.Range(ws.Cells(r1, njCol), ws.Cells(r2, njCol)).Formula = fNJ;" in out
    assert "ws.Range(ws.Cells(r1, niCol), ws.Cells(r2, niCol)).Value2 = pv;" in out
    assert "ws.Cells(r, njCol).Formula = fNJ;" in out, "逐格回退路径必须保留"
    assert "ws.Cells(r, niCol).Value2 = pv;" in out, "逐格回退路径必须保留"
    # NA：左上角公式整块赋（相对下推）+ 逐格回退
    assert 'ws.Range(ws.Cells(r1, naCol), ws.Cells(r2, naCol)).Formula = "=" + Lprev + r1;' in out
    assert 'ws.Cells(r3, naCol).Formula = "=" + Lprev + r3;' in out, "逐格回退路径必须保留"


def test_step25_injects_merge_gate_and_counters():
    """必须注入**合并格安全门**与**计数留痕**（否则等于没安全门 / 无法证明走新路径）。"""
    rep: dict = {}
    out, _ = tp._step_25_fixrate_vectorize(OLD_FIXRATE_JS + "</codetext>", rep)
    assert "function _mfRangeHasMerge(" in out, "必须注入合并格判定函数"
    assert "function _mfVecStat(" in out, "必须注入整块写计数器"
    # 安全门是**保守**的：只有明确 false 才放行整块写
    gate = out[out.index("function _mfRangeHasMerge("):]
    gate = gate[:gate.index("function ", 10)]
    assert "m === false" in gate, "只有明确无合并才放行整块写"
    assert "return true" in gate, "混合/全合并/读不到一律保守"
    # 调用点必须真的用了安全门
    assert "_mfRangeHasMerge(ws, r1, njCol, r2, njCol)" in out
    assert "_mfRangeHasMerge(ws, r1, naCol, r2, naCol)" in out
    # 计数留痕行（真机套件据此断言"整块路径真被走到且零异常回退"）
    assert "[VEC] 整块写" in out
    assert "_mfVecStat().fb++" in out, "异常回退必须计数（否则真机闸判不了）"


def test_step25_is_idempotent():
    """幂等：同一段 JS 连打两次 ⇒ 第二次 "already" 且**输出逐字不变**。"""
    rep: dict = {}
    out1, _ = tp._step_25_fixrate_vectorize(OLD_FIXRATE_JS + "</codetext>", rep)
    rep2: dict = {}
    out2, _ = tp._step_25_fixrate_vectorize(out1, rep2)
    assert rep2["fixrate_vec"] == "already"
    assert out2 == out1, "二次打补丁必须逐字不变"


def test_step25_does_not_touch_other_functions():
    """**不得误伤**其它函数（平移/预填已是数组写，本步不许碰）。"""
    other = ("function _mfShiftCurrentToPrevious(ws) {\n"
             "    for (var r = 2; r <= maxRow; r++) { ws.Cells(r, pc).Value2 = v; }\n"
             "}\n")
    rep: dict = {}
    out, _ = tp._step_25_fixrate_vectorize(other, rep)
    assert out == other, "锚点不在场时正文必须原样不动"
    assert rep["fixrate_vec"] == "skipped: anchor not found"


def test_step25_injects_runtime_switch_and_calc_mode_gate():
    """必须注入**运行时开关**，且安全门必须含**计算模式闸**。

    ⚠ ① 开关（``_mfVecEnabled``）：真机等价闸要靠它造"同一个宏、只差开关"的对照轨
       —— 否则两轨差异里会混进"补丁版本差异"，结论不纯。
    ⚠ ② 计算模式闸：2026-10-21 批次 12 在 **AUTO** 计算路径上抓到一次 WPS 崩溃
       （未能单独复现）⇒ 保守起见 **AUTO 下不走整块写**（走改前逐格路径）
       ⇒ 提速只保留在 MANUAL（T1 单趟默认路径）。
    """
    rep: dict = {}
    out, _ = tp._step_25_fixrate_vectorize(OLD_FIXRATE_JS + "</codetext>", rep)
    assert "function _mfVecEnabled(" in out, "必须注入运行时开关"
    assert "Application.Calculation !== -4135" in out, "安全门必须含计算模式闸"
    assert "_mfVecEnabled()" in out, "安全门必须先看开关（关 ⇒ 一律逐格）"
    sw = out[out.index("function _mfVecEnabled("):]
    sw = sw[:sw.index("function ", 10)]
    assert "return true;" in sw and "return false;" in sw, "开关必须能开也能关"


def test_step25_upgrades_outdated_helper():
    """已打过**旧版**补丁的模板 ⇒ 旧的工具函数必须被**升级**成当前版。

    ⚠ 这是 2026-10-21 批次 12 之后才补上的**升级路径**：旧版只有
    "合并格判据"、没有"计算模式闸"、也没有运行时开关 ⇒ 不升级 ⇒ 老模板继续冒
    「AUTO 下整块写 ⇒ WPS 崩溃」的风险。
    ⚠ 构造方式：先打一次补丁（得到"已整块化"的正文），再把**工具函数**换回旧版
      ⇒ 模拟"老模板"⇒ 再打一次 ⇒ 工具函数必须被升级、正文不动。
    """
    old_gate = ("function _mfRangeHasMerge(ws, r1, c1, r2, c2) {\n"
                "    try {\n"
                "        var m = ws.Range(ws.Cells(r1, c1), ws.Cells(r2, c2)).MergeCells;\n"
                "        if (m === false) return false;\n"
                "        return true;\n"
                "    } catch (e) { return true; }\n"
                "}\n")
    rep0: dict = {}
    patched, _ = tp._step_25_fixrate_vectorize(OLD_FIXRATE_JS + "</codetext>", rep0)
    assert rep0["fixrate_vec"] == "patched(2/2)", rep0["fixrate_vec"]
    # 把"当前版工具函数"换成旧版 ⇒ 模拟老模板
    old_js = patched.replace(tp._MF_RANGE_HAS_MERGE.strip(), old_gate.strip(), 1)
    assert "Application.Calculation !== -4135" not in old_js, "构造前提：旧版没有计算模式闸"

    rep: dict = {}
    out, _ = tp._step_25_fixrate_vectorize(old_js, rep)
    assert "Application.Calculation !== -4135" in out, "旧工具函数必须被升级（补上计算模式闸）"
    assert "function _mfVecEnabled(" in out, "升级后必须带运行时开关"
    assert rep["fixrate_vec"].startswith("already"), "主体已改写过 ⇒ 报 already"
    assert "helper upgraded" in rep["fixrate_vec"], "必须如实报告升级了工具函数"


def test_step25_rewrite_keeps_per_cell_fallback_and_merge_gate():
    """改写后的代码必须**同时**保留四样东西：

    ① 整块写（NJ / NI / NA 三处）；
    ② **逐格兜底**（整块写抛错 ⇒ 立刻退回逐格，行为与改前逐字一致）；
    ③ **合并格安全门**（`Range.MergeCells` ⇒ 只有明确 false 才整块写）；
    ④ **计算模式闸**（只有 MANUAL 才整块写 ⇒ AUTO 路径零回归风险）。
    """
    rep: dict = {}
    out, _ = tp._step_25_fixrate_vectorize(OLD_FIXRATE_JS + "</codetext>", rep)
    # ① 整块写
    assert "ws.Range(ws.Cells(r1, njCol), ws.Cells(r2, njCol)).Formula = fNJ;" in out
    assert "ws.Range(ws.Cells(r1, niCol), ws.Cells(r2, niCol)).Value2 = pv;" in out
    assert 'ws.Range(ws.Cells(r1, naCol), ws.Cells(r2, naCol)).Formula = "=" + Lprev + r1;' in out
    # ② 逐格兜底
    assert "ws.Cells(r, njCol).Formula = fNJ;" in out, "NJ 逐格兜底必须保留"
    assert "ws.Cells(r, niCol).Value2 = pv;" in out, "NI 逐格兜底必须保留"
    assert 'ws.Cells(r3, naCol).Formula = "=" + Lprev + r3;' in out, "NA 逐格兜底必须保留"
    # ③ 合并格安全门 + ④ 计算模式闸（都在 helper 里）
    assert "function _mfRangeHasMerge(" in out, "必须注入合并格安全门"
    assert "MergeCells" in out
    assert "Application.Calculation !== -4135" in out, "必须含计算模式闸（AUTO 下不走整块写）"
    assert "function _mfVecEnabled(" in out, "必须注入运行时开关（真机等价闸靠它造对照轨）"
    assert "function _mfVecStat(" in out, "必须注入计数（证明整块路径真被走到）"


def test_step25_gates_are_conservative():
    """两个闸都必须是**保守**的：不确定 ⇒ 一律走逐格。

    ⚠ 这是**数据安全**的底线：整块写一旦落到合并锚点或 AUTO 重算风暴上，
    轻则改错格、重则崩 WPS ⇒ 闸必须"宁可不走整块"。
    """
    rep: dict = {}
    out, _ = tp._step_25_fixrate_vectorize(OLD_FIXRATE_JS + "</codetext>", rep)
    gate = out[out.index("function _mfRangeHasMerge("):]
    gate = gate[:gate.index("function ", 10)]
    assert "m === false" in gate, "只有明确 false 才放行整块写"
    assert "return true" in gate, "混合/全合并/读不到 ⇒ 保守走逐格"
    assert "Application.Calculation !== -4135" in gate, "非 MANUAL ⇒ 保守走逐格"
    # 开关关 ⇒ 也走逐格（保守）
    assert "!_mfVecEnabled()" in gate, "开关关 ⇒ 保守走逐格"


def test_step25_single_anchor_still_patches():
    """**只存在一种锚点**时也必须认作"有锚点"并打补丁（`or` 不能写成 `and`）。

    ⚠ 为什么是数据安全关键：不同世代模板的 MF_FixRateFormula 可能只有 NJ/NI 段、
      或只有 NA 段（真机模板是两者都有）。若把"两个锚点都命中"当成前提，单独
      形态会被判成 `skipped: anchor not found` ⇒ **该加速的没加速**，且报告说
      "锚点缺失"，运维会去查一个不存在的模板问题。
    ⚠ 构造：用模块**自己的正则**删掉一段锚点（不复制字面量）。
    """
    nj_ni_only = tp._FIXRATE_NA_RE.sub("", OLD_FIXRATE_JS)
    na_only = tp._FIXRATE_NJ_NI_RE.sub("", OLD_FIXRATE_JS)

    rep: dict = {}
    out, _ = tp._step_25_fixrate_vectorize(nj_ni_only + "</codetext>", rep)
    assert rep["fixrate_vec"] == "patched(1/2)", rep["fixrate_vec"]
    assert "ws.Range(ws.Cells(r1, njCol), ws.Cells(r2, njCol)).Formula = fNJ;" in out
    assert 'ws.Range(ws.Cells(r1, naCol), ws.Cells(r2, naCol)).Formula' not in out

    rep2: dict = {}
    out2, _ = tp._step_25_fixrate_vectorize(na_only + "</codetext>", rep2)
    assert rep2["fixrate_vec"] == "patched(1/2)", rep2["fixrate_vec"]
    assert 'ws.Range(ws.Cells(r1, naCol), ws.Cells(r2, naCol)).Formula = "=" + Lprev + r1;' in out2
    assert "ws.Range(ws.Cells(r1, njCol), ws.Cells(r2, njCol)).Formula" not in out2


def test_step25_does_not_duplicate_vec_log_line():
    """正文**已含** `[VEC] 整块写` 留痕行时，不得再插一行（`and` 不能写成 `or`）。

    ⚠ 触发场景：半打补丁态（正文已有留痕行、却因异常恢复丢了 marker）再跑本步 ⇒
      若判据写成"锚点在就插"，留痕行会变成两份：真机套件按 `[VEC]` 计数判定
      "整块路径是否走到"时会重复计数，等价闸的判据随之失真。
    """
    already_logged = OLD_FIXRATE_JS.replace(
        '    var msg = "已修复变化速率',
        '    try { _mfRunLog("[VEC] 整块写 NJ=0"); } catch (e) {}\n'
        '    var msg = "已修复变化速率',
        1,
    )
    assert tp.FIXRATE_VEC_VER not in already_logged, "构造前提：marker 不在场"

    rep: dict = {}
    out, _ = tp._step_25_fixrate_vectorize(already_logged + "</codetext>", rep)
    assert out.count("[VEC] 整块写") == 1, "已有的留痕行不得被复制"


if __name__ == "__main__":
    # 脚本通道入口（2026-10-18 P0 batch-1）：本文件被 run_all_tests 以
    # `py -3 tests/<f>.py` 调用。此前无本入口 ⇒ 只定义函数即退出 0、零输出，
    # 总入口把 `rc=0` 读成 PASS（21/78 空跑）。改走 pytest.main 后，
    # 「零收集」由 pytest 自己返回 5 ⇒ 结构上不再可能空转。
    import os as _os
    import sys as _sys

    import pytest as _pytest
    _sys.exit(_pytest.main([_os.path.abspath(__file__), "-q"]))



# ---------------------------------------------------------------------------
# _step_30 prefill_rows（§330 · 预填只写有效数据行）
# ---------------------------------------------------------------------------

def test_step30_three_states():
    """三态：未打 → patched / 已打 → already / 锚点缺失 → error（正文不动）。"""
    from monitor_tool.core.template_steps_prefill_rows import (
        PREFILL_ROWS_VER,
        _step_30_prefill_rows,
    )

    fn = ("function _mfPrefillFromPreviousDate(ws, insCol) {\n"
          "    var prof = MF_DetectSheet(ws);\n"
          "    var prevDateCol = -1, randCol = -1;\n"
          "    if (prevDateCol < 0 && randCol < 0) return;\n"
          "    for (var r = 2; r <= prof.maxRow; r++) {\n"
          "        ws.Cells(r, insCol).Value2 = 1;\n"
          "    }\n"
          "}")
    rep: dict = {}
    out, abort = _step_30_prefill_rows(fn, rep)
    assert abort is False and rep["prefill_rows"] == "patched (maxRow x1)"
    assert PREFILL_ROWS_VER in out
    assert "for (var r = 2; r <= _pfLastRow; r++)" in out
    assert "var _pfLastRow = prof.maxRow;" in out, "计算块须保留原上界作为 fail-open 回退"
    # 已打：字节不变
    rep2: dict = {}
    out2, abort2 = _step_30_prefill_rows(out, rep2)
    assert abort2 is False and rep2["prefill_rows"] == "already" and out2 == out
    # 锚点缺失：error 且不改正文
    rep3: dict = {}
    out3, abort3 = _step_30_prefill_rows("function other() {}", rep3)
    assert abort3 is False and "error" in str(rep3["prefill_rows"])
    assert out3 == "function other() {}"


def test_step30_reports_error_when_body_has_no_max_row():
    """函数锚点在、但**体内一次 `prof.maxRow` 都没有** ⇒ 必须报 error，不许空转报 patched。

    ⚠ 判反的后果：`n < 1` 写成 `n > 1` 时，n=0（形态已变的新世代模板）会**跳过检查**继续走
      ⇒ `replace` 空转、插入块照插 ⇒ 报告 `patched (maxRow x0)` ⇒ 运维以为"已改成有效末行"，
      实际预填仍按整表行数写（把日期/方向标签行也当数据行，真机表现为多写空行）。
    """
    from monitor_tool.core.template_steps_prefill_rows import _step_30_prefill_rows

    # 含插入锚点、但**不含** prof.maxRow：确保"跳过检查"后不会撞上另一个 error 分支，
    # 从而让 report 真的变成 patched（否则这条判据会被另一条 error 掩盖）。
    fn = ("function _mfPrefillFromPreviousDate(ws, insCol) {\n"
          "    var prevDateCol = -1, randCol = -1;\n"
          "    if (prevDateCol < 0 && randCol < 0) return;\n"
          "    for (var r = 2; r <= someOtherLimit; r++) {}\n"
          "}")
    rep: dict = {}
    out, abort = _step_30_prefill_rows(fn, rep)
    assert abort is False
    assert rep["prefill_rows"] == "error: 函数体内没有 prof.maxRow", rep
    assert out == fn, "报 error 时不得改动正文"


def test_step30_scope_is_limited_to_prefill_function():
    """判别力：只改预填函数体，别处的 ``prof.maxRow`` 不受影响。"""
    from monitor_tool.core.template_steps_prefill_rows import _step_30_prefill_rows

    other = "function MF_DetectSheet(ws) { return { maxRow: 999 }; }\n"
    fn = ("function _mfPrefillFromPreviousDate(ws, insCol) {\n"
          "    var prof = MF_DetectSheet(ws);\n"
          "    var prevDateCol = -1, randCol = -1;\n"
          "    if (prevDateCol < 0 && randCol < 0) return;\n"
          "    for (var r = 2; r <= prof.maxRow; r++) {}\n"
          "}")
    rep: dict = {}
    out, _ = _step_30_prefill_rows(other + fn, rep)
    assert other in out, "别处函数必须逐字不动"
    assert "for (var r = 2; r <= _pfLastRow; r++)" in out
def test_repair_macro_report_has_no_toplevel_ok(tmp_path):
    """契约守卫：``patch_template``/``repair_macro`` 的 report **没有顶层 ``ok``**。

    为什么值得单写一条：``run_core`` 的自动重打分支曾判 ``_rep.get("ok")``
    ⇒ 恒 None ⇒ 每次老模板运行都谎报「未成功：未知原因」（补丁其实已写入）。
    成功判据是 ``after.ok``（repair_macro 内部的判定口径）。

    这条把返回形状钉死：若将来 repair_macro 真的加了顶层 ok，本用例会红，
    届时必须同步改 run_core 的判据与 F2 用例 —— 不允许两边各自漂移。
    """
    import shutil

    from monitor_tool.core.template_patch import patch_template

    src = os.path.join(_ROOT, "data", "templates", "模板.xlsm")
    assert os.path.isfile(src), "缺少基准模板：%s" % src
    dst = os.path.join(str(tmp_path), "契约_repair_report.xlsm")
    shutil.copy2(src, dst)

    rep = patch_template(dst)
    assert isinstance(rep, dict), rep
    assert "ok" not in rep, (
        "repair_macro 的 report 不应有顶层 ok（run_core 曾因此恒判失败）。"
        "若确实新增了顶层 ok，请同步 run_core 判据与本用例：keys=%r" % (sorted(rep),))
    after = rep.get("after")
    assert isinstance(after, dict), "after 必须是 verify 结果 dict：%r" % (after,)
    assert "ok" in after, "after 必须带 ok 字段（这才是成功判据）：%r" % (sorted(after),)


# ---------------------------------------------------------------------------
# §406：第 8/9/10 步与第 4 步的「标记门控」边界（算子级变异首跑 29/42，13 个存活体）
#   为什么补：`_step_08/09/10` 此前**零用例**（既有 32 条覆盖 01~07 与 25 的诸分支），
#   而这三步的判据全是 `标记 in js` 形态 —— 写反就是「重复注入」（同一段补丁进两遍 ⇒
#   JSA 语法错/行为翻倍）或「该注入却不注入」（模板缺能力但报告说已是新版）。
#   锚点是**模板里真实存在的原始写法**（输入契约）；若哪天锚点漂移，
#   `patched(N)` 会掉到 0 且输出不含标记 ⇒ 断言当场变红（不会静默失效）。
# ---------------------------------------------------------------------------
_GATE_ANCHOR_0 = ('        MsgBox("⚠️ 以下列在配置中存在但工作表表头中未找到，对应数据未能写入：\\n"'
                  ' + missingList, 0, "列缺失警告");')
_GATE_ANCHOR_3 = '            MsgBox(validation.message, 0, "配置验证失败");'


def test_step08_silent_gate_patches_anchors_and_is_idempotent():
    """静默门控补全：锚点在场就逐个改写；**标记在场就整体判 already**（不再改）。

    缺陷背景（§406 存活体 cmp-028 / cmp-029）：
      · ``if SILENT_GATE_VER not in new_js:`` 写成 ``in`` ⇒ 判据反过来：**没打过补丁**的
        模板直接判 already（`MsgBox` 留在原地 ⇒ 自动化运行时照样弹窗阻塞）；
      · ``if _old_g in new_js:`` 写成 ``not in`` ⇒ 六个锚点一个都改不掉，
        却仍报 `patched(0/6)`（"做了但没生效"的假成功）。
    """
    tsp = tp  # 常量与函数都经 template_patch 聚合层暴露
    js = _GATE_ANCHOR_0 + "\n" + _GATE_ANCHOR_3 + "\n"
    out, fatal = tsp._step_08_silent_gate(js, {})
    assert fatal is False
    assert tsp.SILENT_GATE_VER in out, (
        "标记必须被写进正文（`_old_g in new_js` 写反时一个都改不掉）；输出=%r" % (out[:200],))
    assert out.count("MF_IsSilent()") == 2, "两个锚点都要改成静默门控"
    rep1: dict = {}
    out2, _ = tsp._step_08_silent_gate(out, rep1)
    assert rep1.get("silent_gate") == "already", "二次执行必须判 already；实际=%r" % (rep1,)
    assert out2 == out, "二次执行不得改动正文（重复注入会让同一段补丁出现两遍）"


def test_step09_fixrate_batch_patches_both_anchors():
    """批量追加路径补修：A（完成提示前插修复调用）与 B（按内容判定辅助表）两锚点独立生效。

    缺陷背景（§406 存活体 cmp-030 / cmp-031 / cmp-032）：
      · ``if FIXRATE_BATCH_VER not in new_js:`` 写成 ``in`` ⇒ 未打补丁的模板判 already；
      · ``if _OLD_A in new_js:`` / ``if _OLD_B in new_js:`` 写成 ``not in`` ⇒ 两个锚点都改不掉，
        报告却写 `patched(A=0,B=0)` ⇒ 批量追加路径**永远不会**修复速率公式
        （多期连续生成时变化速率按错误间隔算，而报告说打过了）。
    """
    js = ('    var msg = label + "：已处理 " + okCount + " 张，跳过(禁用/无结构) " + skipCount + " 张。";\n'
          '        if (typeof MF_IsSheetEnabled === "function" && !MF_IsSheetEnabled(nm)) '
          '{ skipCount++; continue; }\n')
    out, _fatal = tp._step_09_fixrate_batch(js, {})
    assert tp.FIXRATE_BATCH_VER in out, "标记必须落地（`not in` 写反会让两处都改不掉）"
    assert "MF_FixRateFormula();" in out, "A 锚点：批量完成后必须调用修复"
    assert "MF_IsAuxSheet(" in out, "B 锚点：辅助表必须按内容判定（兼容改名）"
    rep: dict = {}
    out2, _ = tp._step_09_fixrate_batch(out, rep)
    assert rep.get("fixrate_batch") == "already" and out2 == out


_ORIG_IS_SHEET_ENABLED = (
    'function MF_IsSheetEnabled(name) {\n'
    '    try {\n'
    '        if (typeof CFG !== "undefined" && CFG.SHEETS && CFG.SHEETS.hasOwnProperty(name)) {\n'
    '            return CFG.SHEETS[name] !== false;\n'
    '        }\n'
    '    } catch (e) {}\n'
    '    try {\n'
    '        var wb = Application.ActiveWorkbook;\n'
    '        var ws = wb.Sheets("_WeatherConfig");\n'
    '        var map = readSheetSwitches(ws);\n'
    '        if (map.hasOwnProperty(name)) return map[name] !== false;\n'
    '        return true; // 不在开关表中 → 默认启用\n'
    '    } catch (e) {\n'
    '        return true; // 配置表缺失 → 默认启用\n'
    '    }\n'
    '}'
)

def test_step10_switch_cache_declares_and_clears_at_entries():
    """开关缓存：A 函数改写 / B、C 两入口清空 / D 模块级声明 —— **四处都要落**。

    缺陷背景（§406 存活体 cmp-033 / cmp-034 / cmp-035 / cmp-036 / cmp-037）：
      · ``if SWITCH_CACHE_VER not in new_js:`` 写成 ``in`` ⇒ 未打补丁的模板判 already；
      · 三处 ``if _OLD_x in new_js:`` 写成 ``not in`` ⇒ 函数改写与两处入口清空都不做；
      · ``if 'var _mfSwitchCache = null;' not in new_js.split('function MF_IsSheetEnabled')[0]:``
        写成 ``in`` ⇒ **模块级声明不注入** ⇒ 宏一执行就 `_mfSwitchCache is not defined`
        （或反过来说"已声明"而实际没声明）。
    """
    # A 锚点是**整段原始函数体**（模板里逐字存在）⇒ 必须完整给出，缩写版匹配不上
    js = (_ORIG_IS_SHEET_ENABLED + '\n'
          'function MF_AppendNextDateColumn() {\n'
          '    // [APPEND-NEXT-V2]\n'
          '}\n'
          'function MF_AddColumnsToSheets(sheetList, label) {\n'
          '}\n')
    rep: dict = {}
    out, _fatal = tp._step_10_switch_cache(js, rep)
    head, _sep, _tail = out.partition("function MF_IsSheetEnabled")
    assert "var _mfSwitchCache = null;" in head, (
        "模块级缓存变量必须声明在首个函数**之前**（JSA 顶层只允许声明）；head=%r" % (head,))
    # 声明行 `var _mfSwitchCache = null;` 也含同一子串 ⇒ 用"总数 − 声明数"判清空处数
    assert out.count("var _mfSwitchCache = null;") == 1, "模块级声明只许一处"
    assert out.count("_mfSwitchCache = null;") - out.count("var _mfSwitchCache = null;") == 2, (
        "两个宏入口都要清空缓存（跨 Run 读到陈旧开关会让禁用表照旧被追加）")
    assert "MF_FindConfigSheet(wb)" in out, "A 锚点：配置表定位要改成按内容指纹"
    assert rep.get("switch_cache", "").startswith("patched(4/4)"), (
        "四处都要落；实际=%r" % (rep,))
    rep2: dict = {}
    out2, _ = tp._step_10_switch_cache(out, rep2)
    assert rep2.get("switch_cache") == "already" and out2 == out


def test_step04_date_list_is_idempotent_on_second_run():
    """日期清单：三处「旧形态在场 **且** 新形态不在场」的判据必须是**与**，不许写成或。

    缺陷背景（§406 存活体 bool-001 / bool-002 / bool-004）：三处
    ``if OLD in js and NEW not in js:`` 的 ``and`` 写成 ``or`` ⇒ 只要旧形态还在就再注入一遍
    （第一次改完后旧形态已被替换，但 `or` 让条件**恒真**：`GEN_DATE_LIST` 已存在也照插）
    ⇒ 二次 patch 报 `patched` 而非 `already`、正文出现**重复赋值**
    ⇒ 老世代模板每次运行都被"再改一次"，正文无限膨胀且口径漂移。
    """
    js = ('this.GEN_START_DATE = (getVal("GEN_START_DATE", "") || "").toString().trim();\n'
          'this.GEN_START_DATE = "";\n'
          'function _mfReadGenParams() {\n'
          '    var gen = { periods: 1, interval: 1 };\n'
          '    return gen;\n'
          '}\n'
          '    if (gen.periods > 1) msg += "\\n（连续生成 " + gen.periods + " 期，间隔 " + '
          'gen.interval + " 天）";\n')
    rep1: dict = {}
    out1, _f = tp._step_04_date_list(js, rep1)
    assert rep1.get("cfg_date_list") == "patched", "首次必须注入；实际=%r" % (rep1,)
    assert rep1.get("cfg_def_date_list") == "patched"
    assert rep1.get("date_list_msg") == "patched"

    rep2: dict = {}
    out2, _f2 = tp._step_04_date_list(out1, rep2)
    assert rep2.get("cfg_date_list") == "already", (
        "二次执行必须判 already（`and`→`or` 会再插一遍）；实际=%r" % (rep2,))
    assert rep2.get("cfg_def_date_list") == "already"
    assert rep2.get("date_list_msg") == "already"
    assert out2.count("this.GEN_DATE_LIST = (getVal(") == 1, (
        "`GEN_DATE_LIST` 读取不得重复注入；实际出现 %d 次" % (out2.count("this.GEN_DATE_LIST = (getVal("),))


def test_step04_date_list_msg_not_repatch_when_new_form_present():
    """「完成提示」那处：旧行仍在、但新形态**也已存在**（半打过的模板）⇒ 必须判 already。

    缺陷背景（§406 存活体 bool-004）：``if DL_MSG_OLD in new_js and "日期清单精确追加" not in new_js:``
    的 ``and`` 写成 ``or`` ⇒ 半打过的模板（旧行残留 + 新形态已在）被**再替换一次**
    ⇒ 同一段提示逻辑出现两份（JSA 里后面的覆盖前面，报告却写"刚打过"），
    而且每次运行都再叠一份（正文无限膨胀）。真实成因：早期版本打过一半、或用户手工改回一行。
    """
    # 必须带上 `_mfReadGenParams`：否则第 4 段会 "anchor not found" 提前 return，
    # 走不到第 5 段（本轮首版就这样假红了一次）
    js = ('function _mfReadGenParams() {\n'
          '    return {};\n'
          '}\n'
          '    if (gen.periods > 1) msg += "\\n（连续生成 " + gen.periods + " 期，间隔 " + '
          'gen.interval + " 天）";\n'
          '    // 已是新形态：msg += "\\n（按日期清单精确追加 " + gen._dates.length + " 期）";\n')
    rep: dict = {}
    out, _f = tp._step_04_date_list(js, rep)
    assert rep.get("date_list_msg") == "already", (
        "新形态已在场时不得再改（`and`→`or` 会重打一次）；实际=%r" % (rep,))
    # 只比对"提示段"：前三段会合法地注入解析函数/重写读取函数，整段相等必然假红（首版踩过）
    assert out.count("按日期清单精确追加") == js.count("按日期清单精确追加"), (
        "提示段不得重复注入（`and`→`or` 会把旧行再换一次 ⇒ 同一段出现两份）")
    assert out.count("连续生成 ") == js.count("连续生成 "), "旧行必须原样留着（判 already）"


# --------------------------------------------------------------------------- #
# 步骤 11~18「旧世代宏样本」夹具（§460 · 2026-11-29）
#
# 为什么需要它（而不是继续靠真模板）
# ----------------------------------
# 这 8 步的判定面是 ``if <旧锚点> in js: 替换`` —— 只在**旧世代模板**上才走得到。
# 仓内 ``data/templates/模板.xlsm`` 已是当前世代（首次 patch 只有 ``prefill_rows`` 一处
# patched）⇒ 这 11 个分支在离线套件里**零覆盖**；``archive/`` 下那 127 份未打补丁的真实
# 模板是**用户业务数据、不入库** ⇒ 拿它做夹具 = 「本机绿、CI 红」。
#
# ⇒ 这里用**合成片段**：只保留被锚点匹配的那几行（形状 + 缩进），不搬任何业务宏正文。
# ⚠ 夹具与生产锚点的**一致性不靠人工比对**，靠行为：形状一旦漂移，本步会报
#   ``patched(3/4)`` / ``error: anchor not found`` ⇒ 下面的断言当场红，提示同步夹具。
#   另配一条**反面样本**（缺一个锚点）证明这些断言不是恒真。
# --------------------------------------------------------------------------- #
OLD_GEN_DETECT_JS = "\n".join([
    "function MF_DetectSheet(ws) {",
    "    var dateCols = []; // {col, date:'YYYY-MM-DD'}",
    "    for (var c = 1; c <= maxCol; c++) {",
    "        var v = _mfVal(ws, 1, c);",
    "        if (_mfIsDate(v)) dateCols.push({ col: c, date: _mfNormDate(v) });",
    "    }",
    "    var dirLabels = []; // {row, label}",
    "    for (var r = 1; r <= maxRow; r++) {",
    "        var a = _mfVal(ws, r, 1);",
    '        if (typeof a === "string" && /方向/.test(a)) dirLabels.push({ row: r, label: a });',
    "    }",
    "        var aHasIds = false;",
    "        for (var r2 = 2; r2 <= Math.min(maxRow, 60); r2++) {",
    "            var av = _mfVal(ws, r2, 1);",
    '            if (typeof av === "string" && av.length > 0) { aHasIds = true; break; }',
    "        }",
    "    var firstDateCol = dateCols.length ? dateCols[0].col : (maxCol + 1);",
    "    for (var bc = 1; bc <= maxCol; bc++) {",
    "        var bv = _mfVal(ws, 2, bc);",
    "        if (_mfIsDate(bv)) {",
    "                if (_mfIsDate(bv)) bDates.push({ col: bc, date: _mfNormDate(bv) });",
    "            }",
    "            blocks.push({",
    "        }",
    "    }",
    "}",
    "function MF_AddColumnsToSheets(wb, dates) {",
    "        var hdr = ws.Cells(1, col);",
    "}",
    "function MF_AppendDateColumn(ws, insCol, date) {",
    "    var hdrCell = ws.Cells(1, insCol);",
    "    hdrCell.Value2 = _mfDateToSerial(date);",
    '    try { hdrCell.NumberFormat = "yyyy-mm-dd"; } catch (e) {}',
    "    hdrCell.Value2 = (date instanceof Date) ? date : _mfDateFromStr(dateStr);",
    "}",
    "function MF_IsSilent() {",
    "    return false;",
    "}",
    "function MF_InitConfig(wb) {",
    "        try {",
    "            // 检查配置表是否存在",
    '            configSheet = wb.Sheets("_WeatherConfig");',
    "            sheetExists = true;",
    "        } catch(e) {",
    "            // 不存在则创建新表",
    "            configSheet = wb.Sheets.Add();",
    '            configSheet.Name = "_WeatherConfig";',
    "            sheetExists = false;",
    "            configSheet.Activate();",
    "            drawHeader(configSheet, CONST);",
    "        }",
    "}",
    tp.OLD_READ_GEN,
    "</codetext>",
])

_DETECT_CHAIN = (
    ("detect_batch", tp._step_11_detect_batch),
    ("block_hdr", tp._step_12_block_hdr),
    ("append_next", tp._step_13_append_next),
    ("detect_filter", tp._step_14_detect_filter),
    ("scope_hoist", tp._step_15_scope_hoist),
    ("gen_fallback", tp._step_16_gen_fallback),
    ("silent_fix", tp._step_17_silent_fix),
    ("recog", tp._step_18_recog),
)


def _run_detect_chain(js, only=None):
    """按 ``_PATCH_STEPS`` 的顺序跑步骤 11~18，返回 ``(产物, 每步报告)``。"""
    rep_all: dict = {}
    for key, fn in _DETECT_CHAIN:
        if only and key not in only:
            continue
        rep: dict = {}
        js, _abort = fn(js, rep)
        rep_all[key] = rep.get(key)
    return js, rep_all


def test_old_generation_detect_chain_patches_every_step():
    """旧世代样本 ⇒ 8 个步骤**每一步都真的改写了**（不是 skipped / 部分命中）。

    ⚠ 判反的后果（逐格对应）：
      * `detect_batch` 报 ``patched(3/4)`` ⇒ 少注入一个锚点：该表**部分批量化**
        （有的扫描仍逐格 ⇒ 慢，但不是错数）；
      * `block_hdr` 报 ``patched(1/2)`` ⇒ 只同步了一个入口 ⇒ 双块表批量追加时
        块 2 的表头拿不到新日期 ⇒ `_mfFindDateCol(块2)` 恒 -1 ⇒ 自动填充**再插一列**；
      * `append_next` / `gen_fallback` 报 error/skipped ⇒ 逐轮追加与参数回退整段失效。
    """
    out, rep = _run_detect_chain(OLD_GEN_DETECT_JS)
    assert rep["detect_batch"] == "patched(4/4)", rep
    assert rep["block_hdr"] == "patched(2/2)", rep
    assert rep["append_next"] == "patched", rep
    assert rep["detect_filter"] == "patched", rep
    assert rep["gen_fallback"] == "patched", rep
    assert rep["silent_fix"] == "patched", rep
    assert rep["recog"] == "patched", rep

    # 产物侧：批量化 helper 与三处新形态都在场（`NotIn`→`In` 反转会让 helper 不注入）
    assert "function _mfRangeRows(" in out, "helper 必须注入且只注入一次"
    assert out.count("function _mfRangeRows(") == 1, "helper 不得重复注入"
    assert "_row1[0][c - 1]" in out, "行 1 必须走批量读取（0-based 取列）"
    assert "_colA[r - 1][0]" in out, "A 列必须走批量读取"
    assert "_colA ? ((_colA[r2 - 1] !== undefined)" in out, "点号探测必须复用 _colA"


def test_old_generation_detect_chain_is_idempotent():
    """同一份样本连跑两次 ⇒ 第二步**每步都报 already** 且产物逐字不变。

    ⚠ 只断"逐字不变"不够：锚点已被替换 ⇒ 改写分支里的 `replace` 空转 ⇒ 文本本来就不变，
      只有 **report** 会露馅（那是"判定反转"最容易被漏掉的一面）。
    """
    once, rep1 = _run_detect_chain(OLD_GEN_DETECT_JS)
    twice, rep2 = _run_detect_chain(once)
    assert twice == once, "二次执行必须逐字不变"
    not_already = {k: v for k, v in rep2.items() if k != "scope_hoist" and v != "already"}
    assert not not_already, "二次执行每步都必须报 already，实际：%r" % not_already


def test_detect_batch_partial_when_anchor_missing():
    """反面样本：**删掉 A 列锚点** ⇒ 必须如实报 ``patched(3/4)``（不是 4/4）。

    这条是"上面那条 4/4 不是恒真"的判别力凭据：夹具形状一旦与生产锚点漂移，
    这里会先红（而不是让 4/4 变成一句没人核对的话）。
    """
    broken = OLD_GEN_DETECT_JS.replace(
        '    var dirLabels = []; // {row, label}\n', '    var dirLabels = [];\n', 1)
    out, rep = _run_detect_chain(broken, only={"detect_batch"})
    assert rep["detect_batch"] == "patched(3/4)", rep
    assert "_colA[r - 1][0]" not in out, "缺锚点的那一段不得被改写"


def test_block_hdr_reports_skipped_when_only_one_entry_present():
    """只剩**一个**块头入口且都打过补丁 ⇒ 必须报 `skipped`，不许报 `already`。

    ⚠ 这正是 ``elif _NEW_BH_A in js and _NEW_BH_B in js`` 那个 `and` 的意义：
      改成 `or` 会把"只同步了一个入口"当成"两个都好了" ⇒ 双块表块 2 的表头
      永远拿不到新日期，而报告说成功。
    """
    # 构造"只有一个块头入口"的样本：**删掉批量入口的锚点**（不是从产物里抠片段 ——
    # 那会因为 snippet 的缩进/换行形态先对不上而变成"构造失败"）
    only_a = OLD_GEN_DETECT_JS.replace("        var hdr = ws.Cells(1, col);\n", "", 1)
    once, rep1 = _run_detect_chain(only_a, only={"block_hdr"})
    assert rep1["block_hdr"] == "patched(1/2)", rep1
    _again, rep2 = _run_detect_chain(once, only={"block_hdr"})
    assert rep2["block_hdr"] == "skipped: anchor not found", rep2


def test_detect_filter_needs_both_anchors():
    """`detect_filter` 的**两段**锚点缺一 ⇒ 必须报 error（`and` 不能写成 `or`）。

    ⚠ `or` 会让"只有主段锚点"的旧宏也被改：主段插入了过滤代码，而块级过滤**没插**
      ⇒ 代码里出现一次过滤却缺另一半 ⇒ 连续日期段判定按块失效（分析区派生日期污染回归）。
    """
    # 删掉 _a2 的后半（blocks.push 那一行）⇒ 只剩 _a1
    broken = OLD_GEN_DETECT_JS.replace("            blocks.push({\n", "", 1)
    _out, rep = _run_detect_chain(broken, only={"detect_filter"})
    assert rep["detect_filter"] == "error: anchor not found in MF_DetectSheet", rep


def test_recog_rewrites_config_sheet_reset_block():
    """`recog` 必须真的换掉**配置块重置段**（不只是做几处全局字符串替换）。

    ⚠ 换不掉的后果：旧宏里 `wb.Sheets("_WeatherConfig")` 一旦抛错就新建一张同名表
      ⇒ 配置表被**复制成两张**、参数读哪张不确定（用户改了没生效那一族）。
    判据取"只有这条路径才会写出的注释"，避免把全局替换的功劳算到重置段头上。
    """
    out, rep = _run_detect_chain(OLD_GEN_DETECT_JS, only={"recog"})
    assert rep["recog"] == "patched", rep
    assert "// [RECOG-V1] 配置表按内容指纹定位（兼容改名）；找不到再创建" in out
    assert "configSheet = MF_FindConfigSheet(wb);" in out


# --------------------------------------------------------------------------- #
# 后加步 26~29 与兼容层（extras / writeback）的「边界分支」判据（§461）
#
# 这 8 个存活体与 §460 同源：它们的判定是「双判 / 部分缺」这类**只在异常组合**下
# 才分叉的分支（真模板两条件恒同时成立 ⇒ 变异看不出差别）。
# ⇒ 用**最小的合成串**把每个组合单独摆出来，而不是再造一整份旧世代样本。
# --------------------------------------------------------------------------- #
def _extras_mod():
    from monitor_tool.core import template_steps_extras as tse
    return tse


def _writeback_mod():
    from monitor_tool.core import template_steps_writeback as tswb
    return tswb


def test_weather_refresh_needs_marker_and_function_both():
    """`weather_refresh` 是**双判**：版本标记与函数体**都在**才允许 already。

    ⚠ 写成 `or` 的后果：只带标记（函数在既有模板里被删掉 / 从未注入）也判 already
      ⇒ 逐轮路径调用 `MF_RefreshWeather()` 时**引用未定义函数** ⇒ 天气栏恒为空，
      而报告说"已是最新"。
    """
    tse = _extras_mod()
    js = tse.WEATHER_REFRESH_VER + "\n</codetext>"
    assert "function MF_RefreshWeather(" not in js, "构造前提：函数体不在场"
    rep: dict = {}
    out, _abort = tse._step_27_weather_refresh(js, rep)
    assert rep["weather_refresh"] == "patched", rep
    assert "function MF_RefreshWeather(" in out, "缺函数体时必须真的注入"


def test_prefill_new_needs_marker_and_function_both():
    """`prefill_new` 同样是双判（E10 的教训：只认标记 ⇒ 函数丢了也不补）。"""
    tse = _extras_mod()
    js = tse.PREFILL_NEW_VER + "\n</codetext>"
    assert "function MF_PrefillNewColumn(" not in js, "构造前提：函数体不在场"
    rep: dict = {}
    out, _abort = tse._step_29_prefill_new_column(js, rep)
    assert rep["prefill_new"] == "patched", rep
    assert "function MF_PrefillNewColumn(" in out


def test_weather_history_marker_only_when_value_already_wide():
    """值已是 3650 但**缺标记** ⇒ 必须走 `patched(marker-only)`，不许报 error。

    ⚠ 把 `in` 写成 `not in` 会让这条分支**永不进入**（值本来就 in）⇒ 落到
      `error: anchor not found` ⇒ 运维以为模板有问题，实际只是少一个注释标记。
    """
    tse = _extras_mod()
    js = "        MAX_DAYS_PAST: 3650,\n</codetext>"
    rep: dict = {}
    out, _abort = tse._step_28_weather_history(js, rep)
    assert rep["weather_history"] == "patched(marker-only)", rep
    assert tse.WEATHER_HISTORY_VER in out, "标记必须补上（is_patched 口径靠它）"
    assert "MAX_DAYS_PAST: 3650," in out


def test_weather_history_patches_value_when_marker_present():
    """标记在场但**值仍是 365** ⇒ 必须改值（双判的 `and` 不能写成 `or`）。

    ⚠ 写成 `or` 会判 already ⇒ 回填历史期的日期仍超窗 ⇒ 天气恒 N/A、API 0 次，
      而报告说"已是最新"（2026-10-23 真机取证的那个症状原样回来）。
    """
    tse = _extras_mod()
    js = tse.WEATHER_HISTORY_VER + "\n" + tse.OLD_MAX_DAYS_PAST + "\n</codetext>"
    rep: dict = {}
    out, _abort = tse._step_28_weather_history(js, rep)
    assert rep["weather_history"] == "patched", rep
    assert "MAX_DAYS_PAST: 3650," in out, "值必须真的放宽"
    assert "MAX_DAYS_PAST: 365," not in out, "旧值不得残留"


def test_block_hdr_restore_handles_empty_function_body():
    """块头回写必须能插进**空函数体**（`{}`）—— 判据取"插到最后一个 `}` 之前"。"""
    tse = _extras_mod()
    js = "function _mfPrefillFromPreviousDate(ws, insCol) {\n}"
    rep: dict = {}
    out, abort = tse._step_26_block_hdr_restore(js, rep)
    assert abort is False
    assert rep["block_hdr_restore"] == "patched", rep
    assert tse.BLOCK_HDR_RESTORE_VER in out
    assert out.rstrip().endswith("}"), "回写块必须落在函数体内部"


def test_compat_helpers_reports_error_when_anchor_missing():
    """兼容层「缺一个函数 + **没有** `</codetext>`」⇒ 必须响亮报错，不许谎报 patched。

    ⚠ 这正是「半修比不修更危险」那一族：`replace` 找不到注入口会**静默空转**，
      而 report 写成 `patched(colL)` ⇒ 下游以为补上了，实际宏运行期仍报引用错误（E10）。
    两个方向各一条（只缺 date / 只缺 colL）—— 单测一个方向挡不住 `or`↔`and` 与
    任一侧 `not in`↔`in` 的组合。
    """
    tswb = _writeback_mod()
    only_date = "function _mfDateToSerial(v) {\n    return v;\n}"
    only_coll = "function colL(c) {\n    return c;\n}"
    for label, js in (("只缺 colL", only_date), ("只缺 date", only_coll)):
        assert "</codetext>" not in js, "构造前提：注入口不在场"
        rep: dict = {}
        out, _abort = tswb._step_21_compat_helpers(js, rep)
        assert rep["compat_helpers"] == "error: </codetext> anchor not found", (label, rep)
        assert out == js, "%s：报错时不得改动正文" % label


def test_compat_helpers_injects_both_when_codetext_present():
    """两个函数都缺 + 注入口在场 ⇒ `patched(date_serial,colL)` 且两个函数都在产物里。

    反向保障：上面那条只测"该报错时报错"，这条保证"该注入时真注入"（防「一律报 error」的假修）。
    """
    tswb = _writeback_mod()
    js = "function other() {}\n</codetext>"
    rep: dict = {}
    out, _abort = tswb._step_21_compat_helpers(js, rep)
    assert rep["compat_helpers"] == "patched(date_serial,colL)", rep
    assert "function _mfDateToSerial(" in out
    assert "function colL(" in out
