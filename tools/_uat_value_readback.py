#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""真机 WPS 上的**值级回读**观测（R2-1 观察期验证，2026-10-19）。

为什么需要它
------------
``core/readback.py::verify_values_readback()`` 是**观察期**判官：它只报告
「疑似漏写 / Excel 错误值 / 与上期逐格相同」三类**迹象**，**不改 outcome**。
原因写在 ``core/readback.py`` 的说明段：值级判据依赖两条**尚未被真机数据验证**的前提 ——

  ① 「上一期」= 表头里**次大日期**那一列？（表头可能有重复日期 / 右侧残留旧日期）
  ② 新列与上一列的**测点集合是否恒等**？（测斜类深度结构会变行数）

这两条若错了，判红就是**误报**；而**会误报的判官会被加豁免、然后整体失效**。
本脚本就是去**把这两条测实**的：在**真模板 + 真 WPS**上跑一轮，把逐表结论打印出来，
供人工判断「`missing_rows` 真的是漏写吗 / `identical_to_prev` 是不是误报」。

**它不判定对错，只产出观测数据**（退出码 0 = 跑完了；不是"通过"）。

跑法::

    web/backend/.venv/Scripts/python.exe tools/_uat_value_readback.py

**机器可读出口**（``--json``）：在人类可读表格之后额外打印**一行** JSON，
以哨兵前缀 ``@@UAT_JSON@@`` 开头::

    web/backend/.venv/Scripts/python.exe tools/_uat_value_readback.py --json

为什么要这个出口：批次脚本原先靠**正则解析上面那张人读的表**来数「迹象」，
那是《质量流程手册》列为根因的「正则与输出格式脱钩」——表头一改宽度、
表名里带一个空格，匹配就会**整行漏掉** ⇒ 漏掉的行永远不会被计成「有迹象」
⇒ **静默假绿**。改为 JSON 出口后，批次脚本读的是**字段**，不读版式。

**前置**（缺一即显式 SKIP，绝不静默假绿）：
  · 真机 WPS（脚本先用 ``tools/_verify_wps_idle.py`` 的同一套判据探占用：
    被占用 ⇒ 退出码 2 = 显式 SKIP，不与用户的工作簿抢同一个 COM 会话）
  · ``data/templates/模板.xlsm`` 与 ``data/日报表.xlsm``

**绝不碰产品模板**：模板与日报表都**复制到临时目录**再跑（产品模板是用户的现场数据）。
"""
from __future__ import annotations

# 控制台编码兜底（2026-07-20 多角色审查）：中文 Windows 控制台默认 cp936，
# 打印 ✓/✗/⇒ 这类字符会 UnicodeEncodeError ⇒ 守卫“崩”与“判红”不可分。
# 只把“无法编码”降级为替换符（**不改编码本身**，中文仍可读）。
try:
    import sys as _sys_c
    for _st_c in (_sys_c.stdout, _sys_c.stderr):
        getattr(_st_c, "reconfigure", lambda **_k: None)(errors="replace")
except Exception:  # noqa: BLE001 — 启动期兜底，失败不影响脚本本身
    pass


import json
import os
import shutil
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for _p in (_ROOT, os.path.join(_ROOT, "src")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

TPL = os.path.join(_ROOT, "data", "templates", "模板.xlsm")
DAILY = os.path.join(_ROOT, "data", "日报表.xlsm")
MACRO = "一键添加任务"

# 机器可读出口的哨兵前缀（批次脚本按它定位那一行 JSON）
JSON_MARK = "@@UAT_JSON@@"


def _wps_busy() -> bool:
    """WPS 是否被占用（复用 CI 探针的同一套判据）。

    ⚠ 走探针的 ``check_now()`` 而不是自己 ``decide(_running_image_names())``：
    后者在**清单为空**（真值源取不到）时按定义返回「没命中 = 空闲」⇒ 拿用户的
    WPS 去抢 COM。``check_now()`` 把「探针自身不可用」单列成 rc=1 ⇒ 这里**不跑**
    （§129 轮 N14：删掉探针的三级 import 兜底后，这条风险从"理论"变成"可达"）。
    """
    try:
        from _verify_wps_idle import check_now
    except Exception:
        try:
            import importlib.util
            spec = importlib.util.spec_from_file_location(
                "_vwi", os.path.join(_HERE, "_verify_wps_idle.py"))
            m = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(m)
            check_now = m.check_now
        except Exception as exc:  # noqa: BLE001
            print("! 占用探针自身不可用（%r）—— 宁可不跑，也不与用户的工作簿抢 COM" % (exc,))
            raise SystemExit(2)
    rc, why = check_now()
    if rc == 1:
        print("! 占用探针自身不可用（%s）—— 宁可不跑，也不与用户的工作簿抢 COM" % why)
        raise SystemExit(2)
    return rc == 2


def _json_payload(rpt) -> dict:
    """值级回读结论的**机器可读**形态（批次脚本读它，不读上面那张人读的表）。

    字段与 :class:`SheetValueReadback` 一一对应；``judged`` / ``total`` 给批次脚本
    一个**真实**的「可判表数」（原先那行「10 张表可判」是硬编码字符串，
    与实际判了几张表无关 —— 同样是假绿的一种）。
    """
    sheets = []
    for s in rpt.sheets:
        sheets.append({
            "name": s.name,
            "judged": bool(s.judged),
            "note": s.note,
            "new_col": s.new_col,
            "prev_col": s.prev_col,
            "n_new": s.n_new,
            "n_prev": s.n_prev,
            "missing_rows": s.missing_rows,
            "error_cells": s.error_cells,
            "nonfinite": s.nonfinite,
            "identical_to_prev": bool(s.identical_to_prev),
        })
    return {
        "error": rpt.error,
        "total": len(sheets),
        "judged": sum(1 for s in sheets if s["judged"]),
        "sheets": sheets,
    }


def _emit_json(rpt) -> None:
    """打印哨兵行 + JSON（单行，便于批次脚本按行取）。"""
    try:
        payload = _json_payload(rpt)
    except Exception as exc:  # noqa: BLE001 — 出口本身不得把观测搞崩
        payload = {"error": "JSON 出口失败：%r" % (exc,), "total": 0, "judged": 0, "sheets": []}
    sys.stdout.write(JSON_MARK + json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def main() -> int:
    want_json = "--json" in sys.argv[1:]
    for p in (TPL, DAILY):
        if not os.path.isfile(p):
            print("SKIP 缺少 %s —— 显式跳过（不是「通过」）" % p)
            return 2
    if _wps_busy():
        print("SKIP 检测到 WPS 正在运行（人工占用）—— 显式跳过真机轮次（不是「通过」）")
        return 2

    from monitor_tool.core.readback import verify_values_readback
    from monitor_tool.core.run_core import RunConfig, run_core

    tmp = tempfile.mkdtemp(prefix="uat_valueread_")
    tpl = os.path.join(tmp, "模板.xlsm")
    daily = os.path.join(tmp, "日报表.xlsm")
    shutil.copy2(TPL, tpl)
    shutil.copy2(DAILY, daily)
    print("工作副本：%s" % tmp)

    print("--- 跑宏（1 轮，不导出 PDF）---")
    res = run_core(RunConfig(
        template_path=tpl, daily_path=daily, macro=MACRO,
        config_values={}, sheet_values={}, config_label_map={},
        export_pdf=False, rounds=1, sleep_scale=1.0,
    ))
    print("  宏完成：outcome=%s 追加日期=%s" % (res.outcome, res.appended_dates))

    rpt = verify_values_readback(tpl, sheet_names=None)
    print()
    print("===== 值级回读结论（观察期）=====")
    if rpt.error:
        print("  读回失败：%s" % rpt.error)
        if want_json:
            _emit_json(rpt)
        return 1
    print("  %-4s %-26s %6s %6s %8s %8s %8s" %
          ("判定", "表", "新列", "上列", "新列格数", "上列格数", "迹象"))
    for s in rpt.sheets:
        if not s.judged:
            print("  %-4s %-26s %s" % ("不可判", s.name, s.note))
            continue
        bits = []
        if s.missing_rows:
            bits.append("漏写%d" % s.missing_rows)
        if s.error_cells:
            bits.append("错误值%d" % s.error_cells)
        if s.nonfinite:
            bits.append("非有限%d" % s.nonfinite)
        if s.identical_to_prev:
            bits.append("与上期逐格相同")
        print("  %-4s %-26s %6s %6s %8s %8s %8s" %
              ("可判", s.name, s.new_col, s.prev_col, s.n_new, s.n_prev,
               ("、".join(bits) if bits else "—")))
    print()
    for ln in rpt.summary_lines():
        print("  " + ln)
    print()
    print("=== 判读提示（人工判，不是脚本判）===")
    print("  · `missing_rows` 若集中在**深度结构**的表（测斜/轴力），很可能是 ②（测点集合会变）")
    print("    的误报，而不是真漏写 ⇒ 该判据需按表族豁免，而不是整体判红；")
    print("  · `identical_to_prev` 若出现在**本期无变化**的表（噪声区间为 0）⇒ 同样是误报；")
    print("  · 两条前提被真机数据证伪前，**不要**把本判官升为判红。")
    if want_json:
        _emit_json(rpt)
    return 0


if __name__ == "__main__":
    sys.exit(main())
