# -*- coding: utf-8 -*-
"""JSA 补丁步骤 25：速率修正**整块写**（向量化）。

真机实测该步覆盖宏内可计时总量的 43%（见步内注释）。

【W2-3 · 2026-10-30 · §144 行数债轮】从 ``core/template_steps.py``（1681 行）按
**职责边界**拆出。拆分口径：``template_js_text`` 只做 JS 文本/结构操作；本模块只含
步骤 25；``template_steps.py`` 退化为**门面 + 编排表**（同名再导出 ⇒ 外部引用零改动）。

⚠ **纯搬移**：函数体、判定文本与注入文本**逐字未改**；``_PATCH_STEPS`` 的执行顺序
仍由门面单一维护。等价判据 = 黄金基线 ``tools/_golden_patch_macro.py check``
（真模板样本 JS sha256 + report 逐键）+ ``tests/test_template_macro.py``。
"""
from __future__ import annotations

import re

from monitor_tool.core.template_js_text import (
    brace_extract,
)
from monitor_tool.core.template_vba import (  # noqa: F401
    _FIXRATE_NA_RE,
    _FIXRATE_NJ_NI_RE,
    _MF_RANGE_HAS_MERGE,
    _MF_VEC_ENABLED_FN,
    _MF_VEC_STAT,
    FIXRATE_VEC_VER,
)


def _step_25_fixrate_vectorize(new_js: str, report: dict[str, object]) -> tuple[str, bool]:
    """速率修正整块化（P7-3 方向②，2026-10-21）：MF_FixRateFormula 的**逐格写**改成**整块写**。

    为什么是这里（真机实测 · ``tools/_probe_macro_perf.py --std`` 内层计时）：
      ``fixrate_nj_ni`` **1487ms**（×9）+ ``fixrate_na`` **583ms**（×7）= **2070ms**，
      占宏内可计时总量（4819ms）的 **43%** ⇒ 宏里最后的大头
      （平移/预填已在 2026-10-18 的 A1/A2 整块化）。

    逐格 → 整块的等价性依据（**全部真机实测** · ``tools/_probe_bulk_write.py``）：
      · ``Range.Formula = "=B2*2"`` ⇒ 整块**按相对引用下推**（E5 得 ``=B5*2``）
        ⇒ NA 的 ``"=" + Lprev + r3``（每行不同）可整块赋左上角公式 ``"=" + Lprev + r1``；
      · ``Range.Formula = "=B$1"`` ⇒ 每格同值（绝对行）
        ⇒ NJ 的 ``fNJ``（含 ``$1``）可整块赋一次；
      · ``Range.Value2 = <标量>`` ⇒ **填满整段** ⇒ NI 的纯值可整块赋一次。

    🔴 **语义红线（本步唯一的正确性风险）**：区间**含合并格**时整块写会把
      **合并区非锚点格清空**（实测：``Range("L1:L3").Formula="=A1"`` ⇒ L2 变空）
      ⇒ 必须先用 ``Range.MergeCells`` 判"这段有没有合并格"
      （实测语义与 Excel 一致：无合并=false / 全合并=true / 混合=null）
      ⇒ **只有明确 false 才整块写**，否则（含读不到/混合）一律退回逐格。

    幂等：主体改写按**锚点**判定（旧文本不在 ⇒ 已改过或该世代模板没有此形态 ⇒ 不动）。
    锚点失配只如实记录、不报错（不同世代模板形态不同是常态）。
    ⚠ **安全门 helper 走"按文本比对"的升级路径**：老模板里已存在**旧版** helper
    （只有合并格判据、没有计算模式闸）⇒ 必须替换成当前版 ⇒
    **否则老模板会继续冒"AUTO 下整块写 ⇒ WPS 崩溃"的风险**（2026-10-21 批次 12 实证）。
    ⇒ 故本步**先**处理 helper（注入或升级），**再**看主体锚点。
    """
    def _ensure_fn(js: str, name: str, const: str) -> tuple[str, bool, bool]:
        """注入或升级一个模块级函数（**按文本比对** ⇒ 幂等）。

        :returns: ``(新JS, 是否改动, 是否因缺 </codetext> 而失败)``
        """
        old = brace_extract(js, "function %s(" % name)
        if old is not None:
            if " ".join(old.split()) == " ".join(const.strip().split()):
                return js, False, False
            return js.replace(old, const.strip(), 1), True, False
        if "</codetext>" not in js:
            return js, False, True
        return js.replace("</codetext>", "\n" + const + "\n</codetext>", 1), True, False

    # ① 判定要不要动：既没打过补丁（无 marker）、又没锚点、又没有旧版工具函数
    #    ⇒ **一个字都不动**（连工具函数都不注入）。
    _marker_present = FIXRATE_VEC_VER in new_js
    _has_anchor = bool(_FIXRATE_NJ_NI_RE.search(new_js) or _FIXRATE_NA_RE.search(new_js))
    _old_gate = brace_extract(new_js, "function _mfRangeHasMerge(")
    _old_switch = brace_extract(new_js, "function _mfVecEnabled(")
    if (not _marker_present and not _has_anchor
            and _old_gate is None and _old_switch is None):
        report["fixrate_vec"] = "skipped: anchor not found"
        return new_js, False

    # ② 注入 / 升级三个模块级工具函数（开关 / 安全门 / 计数器）
    #    ⚠ 改写后的代码**依赖**它们 ⇒ 注入失败 ⇒ 必须响亮报错且**不改正文**
    #    （否则会产出"调用未定义函数"的宏 ⇒ WPS 运行期崩）。
    #    ⚠ **升级路径**：已打过旧版补丁的模板里，这些函数已存在 ⇒ 必须**按文本比对**
    #    替换成当前版（否则"计算模式闸"永远进不了老模板 ⇒ 老模板继续冒崩溃风险）。
    _changed = False
    for _name, _const in (("_mfVecEnabled", _MF_VEC_ENABLED_FN),
                          ("_mfRangeHasMerge", _MF_RANGE_HAS_MERGE),
                          ("_mfVecStat", _MF_VEC_STAT)):
        new_js, _chg, _fail = _ensure_fn(new_js, _name, _const)
        _changed = _changed or _chg
        if _fail:
            report["fixrate_vec"] = "error: </codetext> anchor not found"
            return new_js, False

    # ③ 主体已改写过（marker 在场）⇒ 只做工具函数升级 ⇒ 报告 already
    if _marker_present:
        report["fixrate_vec"] = "already(helper upgraded)" if _changed else "already"
        return new_js, False

    # ④ 锚点不在场（该世代模板没有此形态）⇒ 只升级工具函数，主体不动
    if not _has_anchor:
        report["fixrate_vec"] = "skipped: anchor not found"
        return new_js, False

    n = 0
    # ② NJ（本次时间公式，每行同值）+ NI（上次时间纯值，每行同值）
    def _nj_ni_repl(m: re.Match[str]) -> str:
        """NJ/NI 逐格循环 → 整块写（含合并格安全门 + 逐格兜底）。"""
        ind = m.group(1)
        return (
            ind + FIXRATE_VEC_VER + " 整块写：NJ 公式（$1 绝对行，每行同值）"
            "与 NI 纯值（每行同值）各一次赋值，替代逐格 2×(r2-r1+1) 次。\n"
            + ind + "// 🔴 区间含合并格时整块写会清空合并区非锚点格 ⇒ 必须先判。\n"
            + ind + "var _vecNJ = false;\n"
            + ind + "try {\n"
            + ind + "    _vecNJ = (r2 >= r1)\n"
            + ind + "        && !_mfRangeHasMerge(ws, r1, njCol, r2, njCol)\n"
            + ind + "        && !_mfRangeHasMerge(ws, r1, niCol, r2, niCol);\n"
            + ind + "} catch (eMNJ) { _vecNJ = false; }\n"
            + ind + "if (_vecNJ) {\n"
            + ind + "    try {\n"
            + ind + "        ws.Range(ws.Cells(r1, njCol), ws.Cells(r2, njCol)).Formula = fNJ;\n"
            + ind + "        ws.Range(ws.Cells(r1, niCol), ws.Cells(r2, niCol)).Value2 = pv;\n"
            + ind + "        _mfVecStat().nj++;\n"
            + ind + "    } catch (eVNJ) { _vecNJ = false; _mfVecStat().fb++; }\n"
            + ind + "}\n"
            + ind + "if (!_vecNJ) {\n"
            + ind + "    for (var r = r1; r <= r2; r++) {\n"
            + ind + "        ws.Cells(r, njCol).Formula = fNJ;\n"
            + ind + "        ws.Cells(r, niCol).Value2 = pv;\n"
            + ind + "    }\n"
            + ind + "}")

    new_js, k = _FIXRATE_NJ_NI_RE.subn(_nj_ni_repl, new_js, count=1)
    n += k

    # ③ NA（上次高程：公式每行不同 ⇒ 整块赋左上角公式，按相对引用下推）
    def _na_repl(m: re.Match[str]) -> str:
        """NA 逐格循环 → 整块相对公式（含合并格安全门 + 逐格兜底）。"""
        ind = m.group(1)
        return (
            ind + FIXRATE_VEC_VER + " 整块写相对公式：左上角公式按相对引用下推"
            "（实测 Range(\"E2:E5\").Formula=\"=B2*2\" ⇒ E5 得 \"=B5*2\"）\n"
            + ind + "// ⇒ 与逐格写 \"=Lprev + r3\" 逐行等价（r1 行得 \"=Lprev r1\"，逐行 +1）。\n"
            + ind + "var _vecNA = false;\n"
            + ind + "try {\n"
            + ind + "    _vecNA = (r2 >= r1) && !_mfRangeHasMerge(ws, r1, naCol, r2, naCol);\n"
            + ind + "} catch (eMNA) { _vecNA = false; }\n"
            + ind + "if (_vecNA) {\n"
            + ind + "    try {\n"
            + ind + "        ws.Range(ws.Cells(r1, naCol), ws.Cells(r2, naCol)).Formula = \"=\" + Lprev + r1;\n"
            + ind + "        _mfVecStat().na++;\n"
            + ind + "    } catch (eVNA) { _vecNA = false; _mfVecStat().fb++; }\n"
            + ind + "}\n"
            + ind + "if (!_vecNA) {\n"
            + ind + "    for (var r3 = r1; r3 <= r2; r3++) {\n"
            + ind + "        ws.Cells(r3, naCol).Formula = \"=\" + Lprev + r3;\n"
            + ind + "    }\n"
            + ind + "}")

    new_js, k = _FIXRATE_NA_RE.subn(_na_repl, new_js, count=1)
    n += k

    # ④ 计数留痕：整块写次数 / 回退次数写进 _RunLog（真机套件据此断言
    #    「整块路径真被走到且无异常回退」⇒ 否则"等价"可能只是压根没走新路径）。
    _VEC_LOG_OLD = '    var msg = "已修复变化速率（按实际间隔天数）："'
    if _VEC_LOG_OLD in new_js and "[VEC] 整块写" not in new_js:
        _VEC_LOG_NEW = (
            '    try { _mfRunLog("[VEC] 整块写 NJ=" + _mfVecStat().nj'
            ' + " NA=" + _mfVecStat().na + " fb=" + _mfVecStat().fb'
            ' + " auto=" + _mfVecStat().auto); } catch (eVS) {}\n'
            + _VEC_LOG_OLD)
        new_js = new_js.replace(_VEC_LOG_OLD, _VEC_LOG_NEW, 1)

    report["fixrate_vec"] = "patched(%d/2)" % n if n else "skipped: anchor not found"
    return new_js, False
