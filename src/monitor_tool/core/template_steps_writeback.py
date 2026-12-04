# -*- coding: utf-8 -*-
"""JSA 补丁步骤 19–24：写回前净化与批量写回（净化 / 批量结构 / 兼容助手 /
滚动快照 / 滚动批量 / 预填批量）。

【W2-3 · 2026-10-30 · §144 行数债轮】从 ``core/template_steps.py``（1681 行）按
**职责边界**拆出。拆分口径：``template_js_text`` 只做 JS 文本/结构操作；本模块只含
步骤 19–24；``template_steps.py`` 退化为**门面 + 编排表**（同名再导出 ⇒ 外部引用零改动）。

⚠ **纯搬移**：函数体、判定文本与注入文本**逐字未改**；``_PATCH_STEPS`` 的执行顺序
仍由门面单一维护。等价判据 = 黄金基线 ``tools/_golden_patch_macro.py check``
（真模板样本 JS sha256 + report 逐键）+ ``tests/test_template_macro.py``。
"""
from __future__ import annotations

from monitor_tool.core.template_js_text import (
    dedup_top_functions,
    strip_top_level_module_export,
)
from monitor_tool.core.template_vba import (  # noqa: F401
    _MF_COLL_FUNC,
    _MF_DATE_TO_SERIAL_FUNC,
    A1_SHIFT_BATCH_ENABLED,
    BATCH_STRUCTURE_VER,
    PREFILL_BATCH_VER,
    SHIFT_BATCH_VER,
    SHIFT_SNAP_VER,
)


def _step_19_sanitize(new_js: str, report: dict[str, object]) -> tuple[str, bool]:
    """写回前的强制净化（顺序不可颠倒）（行为中立搬迁自 patch_macro_incr 原第 19 段）。"""
    # ---- 写回前的强制净化（顺序不可颠倒）----
    # 1) 去重顶层同名函数：版本标记升版会追加而非替换，同名两份会让 WPS 打开即挂死。
    new_js, removed = dedup_top_functions(new_js)
    if removed:
        report["dedup_removed"] = removed
    # 2) 剔除模块顶层可执行语句：WPS JSA 模块顶层只允许函数声明。
    new_js, n_if = strip_top_level_module_export(new_js)
    if n_if:
        report["stripped_top_if"] = n_if
    return new_js, False


def _step_20_batch_structure(new_js: str, report: dict[str, object]) -> tuple[str, bool]:
    """[BATCH-STRUCTURE-V1] 给「结构与内力」族开关接线，并堵住"未接线即静默跳过"。

    两处改动，缺一不可：
      1. ``CFG.init`` 的 ``this.BATCH = {...}`` 是**整体覆盖**的对象字面量，原来只读
         ``BATCH_DISPLACEMENT_V/_H/WATER_LEVEL/WEATHER`` 四项，``STRUCTURE`` 一个字都没读
         → 恒为 ``undefined``。补一行 ``STRUCTURE: getVal("BATCH_STRUCTURE", "true")...``，
         默认 ``true``（与其余四项一致的 **fail-open** 语义）；用户显式设 false 才关闭。
      2. ``runStep`` 首行原为 ``if (!enabled) return;`` —— ``undefined`` 是 falsy，
         于是"键未接线"被当成"用户关闭"，**整族静默不填**（不写日志/不弹窗/不进失败列表）。
         改为 ``if (enabled === false) return;``：只有**显式 false** 才跳过，
         杜绝"未接线 ⇒ 整族静默漏填"这一类缺陷复发。
    """
    if BATCH_STRUCTURE_VER in new_js:
        # 口径与 _step_02_prefill 等一致：已打补丁要**如实记账**，
        # 否则 report 里查不到本步，看不出是"这版自带"还是"本次打的"。
        report["batch_structure"] = "already"
        return new_js, False

    # 【P1-4 修复 2026-10-11】逐项如实记账：原文形态不认识时**不得**报 "patched"，
    # 否则 report 与 is_patched() 会一致地说谎（实测两处 replace 全未命中时
    # report 仍是 {'batch_structure': 'patched'} 而 marker 并不存在）。
    # 口径与 _step_02_prefill / _step_03_batch 等一致：anchor not found 即 error。

    # 1) 补 STRUCTURE 键（锚在 WEATHER 行之后；找不到该行则退化为在 this.BATCH = { 后插入）
    anchor = ('WEATHER: getVal("BATCH_WEATHER", "true").toString()'
              '.toLowerCase() === "true"')
    add_line = (',\n                    STRUCTURE: getVal("BATCH_STRUCTURE", "true")'
                '.toString().toLowerCase() === "true"  ' + BATCH_STRUCTURE_VER)
    before = new_js
    if anchor in new_js:
        new_js = new_js.replace(anchor, anchor + add_line, 1)
    elif "this.BATCH = {" in new_js:
        new_js = new_js.replace(
            "this.BATCH = {",
            ("this.BATCH = {\n                    STRUCTURE: getVal(\"BATCH_STRUCTURE\","
             " \"true\").toString().toLowerCase() === \"true\",  " + BATCH_STRUCTURE_VER),
            1)
    else:
        report["batch_structure"] = "error: anchor not found (this.BATCH)"
        return new_js, False

    # 2) runStep 门控：仅显式 false 才跳过（undefined / 键缺失一律按默认启用）
    gate = "if (!enabled) return; // 配置关闭：静默跳过，无弹窗"
    if gate in new_js:
        new_js = new_js.replace(
            gate,
            "if (enabled === false) return;  " + BATCH_STRUCTURE_VER
            + " // 仅显式 false 才跳过；undefined/键缺失按默认启用（防未接线整族静默漏填）",
            1)
    elif "if (enabled === false) return;" not in new_js:
        # 两处是"缺一不可"的语义（只补键不补门控，键接上了却仍被 undefined 跳过）。
        # 因此门控未命中时**回滚**键的插入并报 error——半修状态比不修更危险：
        # report 说 patched、marker 也在，实际只修了一半，下游无从察觉。
        new_js = before
        report["batch_structure"] = "error: anchor not found (runStep gate)"
        return new_js, False

    report["batch_structure"] = "patched"
    return new_js, False


def _step_21_compat_helpers(new_js: str, report: dict[str, object]) -> tuple[str, bool]:
    """老世代模板兼容注入（E10 根因修复）：补 _mfDateToSerial / colL 缺失定义（幂等）。

    病因见 ``_MF_DATE_TO_SERIAL_FUNC`` 上方长注释：补丁注入的 TZFIX-BATCH / PREV-VALUE /
    BLOCK-HDR / FIX-RATE 代码调用这两个工具函数，新世代 canonical 宏自带定义，
    老世代模板不带 ⇒ 逐轮宏运行期「引用错误」弹窗 + COM DISP_E_EXCEPTION（E10），
    以及 MF_FixRateFormula 被自身 try/catch 吞掉的静默失效（colL）。

    口径与 _step_11 的 _mfRangeRows 注入一致：函数不存在才注入，已存在（新世代模板）
    如实记 already；注入点必须在 </codetext> **之前**（codetext 之外的内容会被
    _normalize_shell 整体丢弃——2026-08-30 致命坑，见 _step_18_recog 注释）。
    本步须排在 _step_19_sanitize 之前（净化步骤必须最后跑），且排在
    _step_15_scope_hoist 之后（若老宏把这两个函数嵌套在别的函数里，先上提再判存在）。
    """
    injected = []
    missing_any = ("function _mfDateToSerial(" not in new_js
                   or "function colL(" not in new_js)
    # 锚点缺失必须响亮报错，绝不"以为注入了其实没注入"（batch_structure P1-4 同口径：
    # 半修状态比不修更危险——report 说谎会让下游误判修补成功）
    if missing_any and "</codetext>" not in new_js:
        report["compat_helpers"] = "error: </codetext> anchor not found"
        return new_js, False
    if "function _mfDateToSerial(" not in new_js:
        new_js = new_js.replace("</codetext>", "\n" + _MF_DATE_TO_SERIAL_FUNC + "\n</codetext>", 1)
        injected.append("date_serial")
    if "function colL(" not in new_js:
        new_js = new_js.replace("</codetext>", "\n" + _MF_COLL_FUNC + "\n</codetext>", 1)
        injected.append("colL")
    report["compat_helpers"] = ("patched(%s)" % ",".join(injected)) if injected else "already"
    return new_js, False


def _step_22_shift_snapshot(new_js: str, report: dict[str, object]) -> tuple[str, bool]:
    """滚动函数两段化（E08b 根因修复）：_mfShiftCurrentToPrevious 的「本次→上次」
    逐行实时读会被「本次」列公式链污染（本次公式依赖上次列时，先滚的行改变后面
    行读到的值 → 上次=本次 → 变化速率分母归零 → #DIV/0!）。

    修复：把「逐行边读边写」改为「先整列快照、再统一写回」。新旧世代宏同病
    （新世代 canonical 实测同一形态），故对两代生效；锚点取自两代共有的逐字文本，
    实测唯一命中。函数不存在的宏（理论上不存在，防御）如实报 absent，不锚定报错。
    本步须排在 _step_19_sanitize 之前（净化必须最后跑）。
    """
    if SHIFT_SNAP_VER in new_js:
        report["shift_snap"] = "already"
        return new_js, False
    if "function _mfShiftCurrentToPrevious(" not in new_js:
        report["shift_snap"] = "absent"
        return new_js, False
    _OLD_SNAP = (
        "        var cc = cur[key], pc = prev[key];\n"
        "        for (var r = 2; r <= maxRow; r++) {\n"
        "            var v = ws.Cells(r, cc).Value2;\n"
        "            if (v !== null && v !== undefined) ws.Cells(r, pc).Value2 = v;\n"
        "        }")
    if _OLD_SNAP not in new_js:
        # 半修比不修更危险（batch_structure P1-4 同口径）：锚点失配必须响亮报错，
        # 绝不"以为修了其实没修"。is_patched 因缺 SHIFT_SNAP-V1 标记而判 False。
        report["shift_snap"] = "error: anchor not found"
        return new_js, False
    _NEW_SNAP = (
        "        var cc = cur[key], pc = prev[key];\n"
        "        " + SHIFT_SNAP_VER + " 两段式滚动：先整列快照「本次」，再统一写「上次」。\n"
        "        // 旧实现逐行实时读——「本次」列公式依赖「上次」列时（如 =Y$2/=X2+1），\n"
        "        // 写行 2 后公式链即变，后面的行把「已滚动的本次」再滚一次（+2）→\n"
        "        // 上次=本次 → 变化速率分母 归零 → #DIV/0!（E08b，2026-10-14）。\n"
        "        var _ssSnap = [];\n"
        "        for (var r = 2; r <= maxRow; r++) _ssSnap.push(ws.Cells(r, cc).Value2);\n"
        "        for (var r = 2; r <= maxRow; r++) {\n"
        "            var v = _ssSnap[r - 2];\n"
        "            if (v !== null && v !== undefined) ws.Cells(r, pc).Value2 = v;\n"
        "        }")
    new_js = new_js.replace(_OLD_SNAP, _NEW_SNAP, 1)
    report["shift_snap"] = "patched"
    return new_js, False


def _step_23_shift_batch(new_js: str, report: dict[str, object]) -> tuple[str, bool]:
    """滚动步骤量化（A1，2026-10-18）：把「上次」列的**逐格写**改成**连续段数组写**。

    为什么这是最大的单点收益：宏阶段实测 274s，成本主体不是 COM 往返次数，而是
    **每写一格触发一次增量重算**（auto-calc 下实测 32ms/格 vs 关掉 5ms/格）。
    「本次→上次」是每张表每个配对列都要做一遍的独立步骤（与追加新列无关），
    943 行 × 7 个配对 × 10 张表 ⇒ 数万次写事件。改成一次 `Range.Value2 = 二维数组`
    后，重算事件从「每格一次」变成「每段一次」。

    **语义必须逐字不动**（这是最容易翻车的地方）：
      · 原逻辑只在「本次」有值时写「上次」；无值时**不碰**目标格（目标格可能带公式，
        写回缓存值会毁掉公式）。故只对**头部连续非空段**做数组写，其余行仍逐格、
        仍保持"不写"语义；
      · 数组写失败（合并单元格等）一律回退逐格，绝不半途而废；
      · `maxRow < 2` 直接跳过，避免 Range(2..1) 非法区间。

    依赖：本步必须排在 `_step_22_shift_snapshot` **之后**（锚点即 22 步的产出）。
    """
    if not A1_SHIFT_BATCH_ENABLED:
        report["shift_batch"] = "skipped: A1 disabled"
        return new_js, False
    if SHIFT_BATCH_VER in new_js:
        report["shift_batch"] = "already"
        return new_js, False
    if SHIFT_SNAP_VER not in new_js:
        # 22 步没跑成功（锚点失配 / 函数缺失）⇒ 本步没有可靠锚点，如实报不修。
        report["shift_batch"] = "skip: no SHIFT-SNAP-V1"
        return new_js, False

    _OLD = (
        "        var _ssSnap = [];\n"
        "        for (var r = 2; r <= maxRow; r++) _ssSnap.push(ws.Cells(r, cc).Value2);\n"
        "        for (var r = 2; r <= maxRow; r++) {\n"
        "            var v = _ssSnap[r - 2];\n"
        "            if (v !== null && v !== undefined) ws.Cells(r, pc).Value2 = v;\n"
        "        }")
    if _OLD not in new_js:
        report["shift_batch"] = "error: anchor not found"
        return new_js, False

    _NEW = (
        "        " + SHIFT_BATCH_VER + " 连续段数组写：把 N 次「写+重算」压成 1 次（值语义不变）。\n"
        "        // 只对「头部连续非空」段做数组写；空白行仍逐格且仍\"不写\"（目标格可能带公式，\n"
        "        // 写回缓存值会毁掉公式）。数组写失败（合并单元格等）整段回退逐格。\n"
        "        if (maxRow < 2) continue;\n"
        "        var _ssSnap = [];\n"
        "        var _ssArr = ws.Range(ws.Cells(2, cc), ws.Cells(maxRow, cc)).Value2;\n"
        "        for (var r = 2; r <= maxRow; r++) {\n"
        "            var _sv = _ssArr[r - 2];\n"
        "            if (_sv !== null && typeof _sv === \"object\" && _sv.length !== undefined) _sv = _sv[0];\n"
        "            _ssSnap.push(_sv);\n"
        "        }\n"
        "        var _ssN = 0;\n"
        "        for (var r = 2; r <= maxRow; r++) {\n"
        "            var _v0 = _ssSnap[r - 2];\n"
        "            if (_v0 !== null && _v0 !== undefined) _ssN++; else break;\n"
        "        }\n"
        "        if (_ssN > 0) {\n"
        "            var _ssOut = [];\n"
        "            for (var _i = 0; _i < _ssN; _i++) _ssOut.push([_ssSnap[_i]]);\n"
        "            try {\n"
        "                ws.Range(ws.Cells(2, pc), ws.Cells(1 + _ssN, pc)).Value2 = _ssOut;\n"
        "            } catch (eWB) {\n"
        "                for (var _j = 0; _j < _ssN; _j++) ws.Cells(2 + _j, pc).Value2 = _ssSnap[_j];\n"
        "            }\n"
        "        }\n"
        "        for (var r = 2 + _ssN; r <= maxRow; r++) {\n"
        "            var v = _ssSnap[r - 2];\n"
        "            if (v !== null && v !== undefined) ws.Cells(r, pc).Value2 = v;\n"
        "        }")
    new_js = new_js.replace(_OLD, _NEW, 1)
    report["shift_batch"] = "patched"
    return new_js, False


def _step_24_prefill_batch(new_js: str, report: dict[str, object]) -> tuple[str, bool]:
    """预填量化（A2，2026-10-18）：新日期列的**逐行写**改成**连续段数组写**。

    与 A1 同源：auto-calc 下**写**才触发重算，读不触发。预填每表每行写一次
    （约 943 行 × 10 表），是 A1 之后剩余的可量化部分。

    语义必须逐字不动：
      · `outV` 的计算规则（`isCumulative` 两支）**原样保留**，只把逐行读换成整列数组读；
      · 仍然只在 `outV` 非空时写（目标列虽是新插入的空列，但不假定它一定为空）；
      · 有空洞（中间某行无值）时**整段回退逐格**——数组写无法跳过中间的空位；
      · 数组写异常整段回退逐格；`maxRow < 2` 直接跳过。
    """
    if PREFILL_BATCH_VER in new_js:
        report["prefill_batch"] = "already"
        return new_js, False

    _OLD = (
        "    for (var r = 2; r <= prof.maxRow; r++) {\n"
        "        var prevV = (prevDateCol >= 0) ? ws.Cells(r, prevDateCol).Value2 : null;\n"
        "        var randV = (randCol >= 0) ? ws.Cells(r, randCol).Value2 : null;\n"
        "        var outV = null;\n"
        "        if (isCumulative) {\n"
        "            if (!_mfIsEmpty(randV)) outV = randV;\n"
        "            else if (!_mfIsEmpty(prevV)) outV = prevV;\n"
        "        } else {\n"
        "            if (!_mfIsEmpty(randV)) {\n"
        "                var base = (!_mfIsEmpty(prevV) && typeof prevV === \"number\") ? prevV : 0;\n"
        "                outV = base + randV;\n"
        "            } else if (!_mfIsEmpty(prevV)) {\n"
        "                outV = prevV;\n"
        "            }\n"
        "        }\n"
        "        if (!_mfIsEmpty(outV)) ws.Cells(r, insCol).Value2 = outV;\n"
        "    }")
    if _OLD not in new_js:
        # 半修比不修更危险：锚点失配必须响亮报错，绝不"以为修了其实没修"。
        report["prefill_batch"] = "error: anchor not found"
        return new_js, False

    _NEW = (
        "    " + PREFILL_BATCH_VER + " 预填量化：整列数组读 + 连续段数组写（值规则原样保留）\n"
        "    var _pfOut = [];\n"
        "    if (prof.maxRow >= 2) {\n"
        "        var _pfPrev = null, _pfRand = null;\n"
        "        if (prevDateCol >= 0) _pfPrev = ws.Range(ws.Cells(2, prevDateCol), ws.Cells(prof.maxRow, prevDateCol)).Value2;\n"
        "        if (randCol >= 0) _pfRand = ws.Range(ws.Cells(2, randCol), ws.Cells(prof.maxRow, randCol)).Value2;\n"
        "        for (var r = 2; r <= prof.maxRow; r++) {\n"
        "            var _pi = r - 2, prevV = null, randV = null;\n"
        "            if (_pfPrev !== null) {\n"
        "                prevV = _pfPrev[_pi];\n"
        "                if (prevV !== null && typeof prevV === \"object\" && prevV.length !== undefined) prevV = prevV[0];\n"
        "            }\n"
        "            if (_pfRand !== null) {\n"
        "                randV = _pfRand[_pi];\n"
        "                if (randV !== null && typeof randV === \"object\" && randV.length !== undefined) randV = randV[0];\n"
        "            }\n"
        "            var outV = null;\n"
        "            if (isCumulative) {\n"
        "                if (!_mfIsEmpty(randV)) outV = randV;\n"
        "                else if (!_mfIsEmpty(prevV)) outV = prevV;\n"
        "            } else {\n"
        "                if (!_mfIsEmpty(randV)) {\n"
        "                    var base = (!_mfIsEmpty(prevV) && typeof prevV === \"number\") ? prevV : 0;\n"
        "                    outV = base + randV;\n"
        "                } else if (!_mfIsEmpty(prevV)) {\n"
        "                    outV = prevV;\n"
        "                }\n"
        "            }\n"
        "            _pfOut.push(outV);\n"
        "        }\n"
        "        var _pfF = -1, _pfL = -1, _pfK;\n"
        "        for (_pfK = 0; _pfK < _pfOut.length; _pfK++) {\n"
        "            if (!_mfIsEmpty(_pfOut[_pfK])) { if (_pfF < 0) _pfF = _pfK; _pfL = _pfK; }\n"
        "        }\n"
        "        if (_pfF >= 0) {\n"
        "            var _pfHoles = false;\n"
        "            for (_pfK = _pfF; _pfK <= _pfL; _pfK++) {\n"
        "                if (_mfIsEmpty(_pfOut[_pfK])) { _pfHoles = true; break; }\n"
        "            }\n"
        "            var _pfDone = false;\n"
        "            if (!_pfHoles) {\n"
        "                var _pfArr = [];\n"
        "                for (_pfK = _pfF; _pfK <= _pfL; _pfK++) _pfArr.push([_pfOut[_pfK]]);\n"
        "                try {\n"
        "                    ws.Range(ws.Cells(2 + _pfF, insCol), ws.Cells(2 + _pfL, insCol)).Value2 = _pfArr;\n"
        "                    _pfDone = true;\n"
        "                } catch (ePF) { _pfDone = false; }\n"
        "            }\n"
        "            if (!_pfDone) {\n"
        "                for (_pfK = _pfF; _pfK <= _pfL; _pfK++) {\n"
        "                    if (!_mfIsEmpty(_pfOut[_pfK])) ws.Cells(2 + _pfK, insCol).Value2 = _pfOut[_pfK];\n"
        "                }\n"
        "            }\n"
        "        }\n"
        "    }")
    new_js = new_js.replace(_OLD, _NEW, 1)
    report["prefill_batch"] = "patched"
    return new_js, False
