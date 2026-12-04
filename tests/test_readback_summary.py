# -*- coding: utf-8 -*-
"""2026-09-06 全量审查优化 · 守护套件（P0-1/P0-2/P0-3/P0-5）。

钉死本轮优化的四个关键行为，防止回退：
  ① 回读对账（core/readback.py）：逐表核对末列日期表头——宏「调用成功」
     不代表写对了表，此前的校验闭环缺这一环。
  ② RunResult 结构化结果与摘要（run_core）：零追加/部分失败/保存失败
     绝不能再只报绿色「完成」。
  ③ 校验错误中文文案（app_window._collect_values）：错误以「中文标签 (KEY)」
     开头，且 _focus_first_error 能从新格式提取键定位字段。
  ④ TZFIX 修复标记检测（template_recog.check_tzfix_patch）：用户侧模板
     未打补丁的部署风险要在运行前告警。

2026-10-07 迁 pytest（R1 第二批）
--------------------------------
原为「脚本式」：`main()` 依次调 4 个 `test_*` 函数，断言走本地 `check(desc, got, want)`
+ `_PASS/_FAIL` 列表 + `sys.exit`。迁移要点：

* **47 条断言一条不少、描述逐字保留**（写在 assert 的 msg 里），机械比对判据见
  `开发日志.md` §62 与 R1 台账。
* 布尔断言由原来的 `got == True` 改写为 `got is True`：这些被断言的生产返回值
  （`expected_match` / `ok` / `any(...)`）本就是 bool 或 None，语义等价但可读性更好；
  **非**布尔量（列表、字符串、`is None`）一律保留原比较运算符，未改语义。
* 修掉一处真实资源泄漏：原来用 `tempfile.mkdtemp()` 建临时目录却**从不清理**，
  每跑一次就在 `%TEMP%` 留一个目录。改用 pytest 的 `tmp_path` fixture —— 由 pytest
  负责回收，顺带天然隔离（各用例互不看见对方的临时文件）。
* tkinter 不可用时由 `return`（静默跳过、连 SKIP 都不打印）改为 `pytest.skip()` ——
  前者在报告里与「通过」无法区分，属"静默角落"。

运行：
  py -3 tests/test_readback_summary.py              # 垫片路径（run_all_tests 走这条）
  py -3 -m pytest tests/test_readback_summary.py -q
"""
import datetime
import importlib.util
import os
import re
import sys
import zipfile
from pathlib import Path

_HERE = os.path.dirname(os.path.abspath(__file__))
_PARENT = os.path.dirname(_HERE)
for _p in (_PARENT, os.path.join(_PARENT, "src"), _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import openpyxl  # noqa: E402
import pytest  # noqa: E402

from monitor_tool.core.readback import ReadbackReport, verify_append_readback  # noqa: E402
from monitor_tool.core.run_core import RunResult  # noqa: E402
from monitor_tool.core.template_recog import check_tzfix_patch  # noqa: E402


def _make_wb(path, sheet_dates):
    """构造合成汇总表：sheet_dates = {表名: [date, ...] | None}（None=无日期行）。"""
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for name, dates in sheet_dates.items():
        ws = wb.create_sheet(name)
        if dates:
            for c, d in enumerate(dates, start=1):
                ws.cell(row=1, column=c, value=d)
            # 数据区（第 2 行起放数值，验证只扫表头行）
            for c in range(1, len(dates) + 1):
                ws.cell(row=2, column=c, value=1.23)
    wb.save(path)


def _mk_dated_workbook(tmp_path):
    """四张表的合成汇总表：A/B 到 08-01、C 只到 07-31（落后）、D 无日期。"""
    tpl = str(tmp_path / "汇总表.xlsm")
    d1 = datetime.date(2026, 7, 30)
    _make_wb(tpl, {
        "表A": [d1 + datetime.timedelta(i) for i in range(3)],   # 到 08-01
        "表B": [d1 + datetime.timedelta(i) for i in range(3)],   # 到 08-01
        "表C": [d1, d1 + datetime.timedelta(1)],                 # 只到 07-31（落后）
        "表D": None,                                             # 无日期
    })
    return tpl


# ================ ① 回读对账 ================
def test_readback(tmp_path):
    tpl = _mk_dated_workbook(tmp_path)
    rpt = verify_append_readback(tpl, sheet_names=["表A", "表B", "表C", "表D"],
                                 expected_last_date="2026-08-01")
    assert rpt.max_date == "2026-08-01", "最末日期识别"
    assert rpt.expected_match is True, "预期吻合判定"
    assert rpt.behind == ["表C"], "落后表识别"
    assert rpt.no_dates == ["表D"], "无日期表识别"
    assert rpt.ok is False, "存在不一致时 ok=False"
    lines = rpt.summary_lines()
    assert any("表C" in ln and "落后" in ln for ln in lines) is True, "摘要含落后告警"
    assert any("表D" in ln for ln in lines) is True, "摘要含无日期告警"
    assert any("对账一致" in ln for ln in lines) is True, "摘要含对账一致行"

    # 预期不吻合：宏报了 08-02 但表内只有 08-01
    rpt2 = verify_append_readback(tpl, sheet_names=["表A"], expected_last_date="2026-08-02")
    assert rpt2.expected_match is False, "预期不吻合判定"
    assert any("对账不一致" in ln for ln in rpt2.summary_lines()) is True, "不吻合文案"

    # 自动识别数据表（不传 sheet_names）：全部四张表（合成表无配置/天气指纹，
    # detect_data_sheets 会把它们全算作数据表）
    rpt3 = verify_append_readback(tpl)
    assert len(rpt3.sheets) >= 1, "自动识别回读表数"

    # 【双向验证修复】表名清单与自动识别取交集：不存在的表名被过滤，
    # 不产生"无日期"假告警（同一代码路径也覆盖"天气等辅助表被开关启用"场景）
    rpt6 = verify_append_readback(tpl, sheet_names=["表A", "不存在的表"])
    assert [s.name for s in rpt6.sheets] == ["表A"], "清单与识别取交集"

    # 【双向验证修复】预期日期归一化：宏返回 2026/8/1（不补零/带斜杠）也应判吻合
    rpt7 = verify_append_readback(tpl, sheet_names=["表A"], expected_last_date="2026/8/1")
    assert rpt7.expected_match is True, "预期日期归一化比对"
    assert rpt7.expected_last_date == "2026-08-01", "归一化后写入报告"
    # 完全无法解析的预期值：不硬比（宁可不判也不误报）
    rpt8 = verify_append_readback(tpl, sheet_names=["表A"], expected_last_date="垃圾串")
    assert rpt8.expected_match is None, "不可解析预期不硬比"

    # 软着陆：占位文件（非 zip）→ error 收敛为告警，不抛异常
    bad = str(tmp_path / "坏.xlsm")
    with Path(bad).open("wb") as f:
        f.write(b"PK\x03\x04")
    rpt4 = verify_append_readback(bad, sheet_names=["表A"])
    assert rpt4.error is not None, "坏文件软着陆"
    assert any("回读对账未完成" in ln for ln in rpt4.summary_lines()) is True, "坏文件文案"
    assert rpt4.ok is False, "坏文件 ok=False"

    # 文件不存在
    rpt5 = verify_append_readback(str(tmp_path / "不存在.xlsm"))
    assert rpt5.error is not None and rpt5.ok is False, "缺文件软着陆"


def test_summary_lines_quote_their_own_values(tmp_path):
    """摘要里的每个值必须来自**它自己的字段**（不是相邻字段 / 常量）。

    W1-4 变异补测：`s.last_date or "无"` 写成 `and` 时，**有日期**的表会被印成
    「无」；behind 行里 `next(x for x in sheets if x.name == name)` 写成 `!=`
    时会取到**别的表**的日期 —— 两种都不会让"包含落后告警"这类弱断言变红，
    故按值钉死。
    """
    tpl = _mk_dated_workbook(tmp_path)
    rpt = verify_append_readback(tpl, sheet_names=["表A", "表B", "表C", "表D"],
                                 expected_last_date="2026-08-01")
    lines = rpt.summary_lines()
    assert "最末日期表头 2026-08-01" in lines[0], \
        "头部行必须引用本报告的 max_date；实际=%r" % lines[0]
    line_c = next(ln for ln in lines if "表C" in ln and "末列日期" in ln)
    assert "末列日期 2026-07-31" in line_c, \
        "逐表行必须引用**本表**的末列日期（不是『无』/别的表）；实际=%r" % line_c
    behind = next(ln for ln in lines if "表C" in ln and ln.lstrip().startswith("!"))
    assert "末列日期 2026-07-31 落后于" in behind, \
        "落后行必须引用**本表**的日期；实际=%r" % behind
    assert "2026-08-01" in behind, "落后行应给出族基准；实际=%r" % behind


def test_summary_lines_say_none_when_no_family_dates(tmp_path):
    """一张日期都没有时，不一致行的「各族最末」必须写「无」（空列表不得印成空白）。"""
    tpl = str(tmp_path / "无日期.xlsm")
    _make_wb(tpl, {"表D": None})
    rpt = verify_append_readback(tpl, sheet_names=["表D"], expected_last_date="2026-07-01")
    assert rpt.expected_match is False, "有预期但一张日期都没有 ⇒ 不吻合"
    line = next(ln for ln in rpt.summary_lines() if "对账不一致" in ln)
    assert "各族最末：无" in line, "空族集合必须显式写『无』；实际=%r" % line


# ================ ② RunResult 摘要与基调 ================
def test_run_result():
    r = RunResult(mode="rounds", rounds_requested=5, rounds_done=3,
                  appended_dates=["2026-07-30", "2026-07-31", "2026-08-01"],
                  saved_ok=True,
                  pdf_exported=3)
    assert r.outcome == "ok", "正常逐轮基调 ok"
    lines = r.summary_lines()
    assert any("请求 5 轮" in ln and "3 轮" in ln for ln in lines) is True, "摘要含完成轮数"
    assert any("3 期" in ln and "2026-07-30 ~ 2026-08-01" in ln
               for ln in lines) is True, "摘要含日期区间"
    assert any("成功 3 份" in ln for ln in lines) is True, "摘要含 PDF 份数"

    r2 = RunResult(mode="rounds", rounds_requested=3, rounds_done=0,
                   zero_append=True, stop_reason="all_switches_off",
                   saved_ok=True)
    assert r2.outcome == "zero", "零追加基调 zero"
    assert any("执行开关" in ln and "勾选" in ln
               for ln in r2.summary_lines()) is True, "零追加原因文案"

    r3 = RunResult(mode="single", macro_ok=True, saved_ok=False)
    assert r3.outcome == "warn", "保存失败基调 warn"
    assert any("保存失败" in ln and "手动保存" in ln
               for ln in r3.summary_lines()) is True, "保存失败文案"

    # 【双向验证修复】失败类信号压过 zero：「零追加+保存失败」标题不能比正文乐观
    r3b = RunResult(mode="rounds", zero_append=True, stop_reason="all_switches_off",
                    saved_ok=False)
    assert r3b.outcome == "warn", "零追加+保存失败仍 warn"

    # 【双向验证修复】单趟取消：不报"宏执行：失败"，如实报跳过原因
    r3c = RunResult(mode="single", macro_ok=False, stop_reason="cancelled", saved_ok=True)
    assert r3c.outcome == "ok", "单趟取消基调 ok"
    assert any("跳过宏执行" in ln for ln in r3c.summary_lines()) is True, "单趟取消文案"
    assert any("宏执行：失败" in ln for ln in r3c.summary_lines()) is False, \
        "单趟取消不含失败文案"

    r4 = RunResult(mode="rounds", rounds_requested=3, rounds_done=2,
                   appended_dates=["2026-07-30", "2026-07-31"],
                   stop_reason="macro_failed", saved_ok=True,
                   pdf_failed=True)
    assert r4.outcome == "warn", "部分失败基调 warn"
    assert any("宏执行失败" in ln for ln in r4.summary_lines()) is True, "部分失败原因文案"

    r5 = RunResult(mode="rounds", saved_ok=True,
                   readback=ReadbackReport(error="打开失败（X）"))
    assert r5.outcome == "warn", "对账失败基调 warn"

    # 【2026-09-06 双向验证补强】K8 错误类弹窗被自动确认 → 必须压倒成功信号
    r6 = RunResult(mode="rounds", rounds_requested=2, rounds_done=2,
                   appended_dates=["2026-07-30", "2026-07-31"],
                   saved_ok=True, pdf_exported=2, alert_errors=3)
    assert r6.outcome == "warn", "弹窗留痕压倒成功信号"
    assert any("自动确认了 3 次" in ln and "核对" in ln
               for ln in r6.summary_lines()) is True, "弹窗留痕进摘要"


def test_summary_lines_include_pdf_paths():
    """U-1（2026-11-11 真实用户模拟）：PDF 路径必须进摘要，且只列**真实落盘**的。

    判据是**行为**：两份落盘 ⇒ 两条带 📄 的路径行；只声称导出、没落盘 ⇒
    不得凭空造路径（pdf_exported 与 pdf_files 的差额靠「另有失败轮次」说明）。
    """
    r = RunResult(mode="single", macro_ok=True, saved_ok=True, pdf_exported=2,
                  pdf_files=[r"D:\\监测\\基坑\\周报_2026-11-11.pdf",
                             r"D:\\监测\\基坑\\周报_2026-11-10.pdf"])
    lines = r.summary_lines()
    assert any("PDF 导出：成功 2 份" in ln for ln in lines), "仍要报告导出份数"
    pdf_paths = [ln for ln in lines if "📄" in ln]
    assert len(pdf_paths) == 2, "每份真实落盘的 PDF 都要列一行；实际=%r" % pdf_paths
    assert pdf_paths[0].strip().endswith("周报_2026-11-11.pdf"), "路径必须原样可定位"

    # 反向：没落盘（pdf_files 为空）时不得凭空造路径行
    r2 = RunResult(mode="single", macro_ok=True, saved_ok=True, pdf_exported=1)
    assert not [ln for ln in r2.summary_lines() if "📄" in ln], "没有落盘路径就不能显示路径"

# ================ ③ TZFIX 标记检测（E08 起两级判定） ================
def test_tzfix_check(tmp_path):
    def _mk(path, js):
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("xl/workbook.xml", "<workbook/>")
            z.writestr("xl/JDEData.bin", js.encode("utf-8"))

    # 完整态：标记 + 序列号函数已定义 + 单列表头确实写序列号（E08 起的完整判据）
    ok_tpl = str(tmp_path / "已修复.xlsm")
    _mk(ok_tpl, "function MF_AppendNextDateColumn(){}\n"
                 "// [TZFIX-BATCH-V1] 表头必须写序列号\n"
                 "function _mfDateToSerial(d) {}\n"
                 "    hdrCell.Value2 = _mfDateToSerial(date);\n")
    assert check_tzfix_patch(ok_tpl) is None, "TZFIX 完整 → None"

    # 【E08 · 2026-10-14】不完整态：标记在但单列路径仍写 raw 日期（旧版补丁打的）
    # → 必须告警指引重打（否则单趟表头被按 UTC 存成前一天 16:00 → #DIV/0!）
    partial_tpl = str(tmp_path / "不完整.xlsm")
    _mk(partial_tpl, "function MF_AppendNextDateColumn(){}\n"
                     "// [TZFIX-BATCH-V1] 表头必须写序列号\n")
    warn_partial = check_tzfix_patch(partial_tpl)
    assert isinstance(warn_partial, str) and "单趟" in warn_partial and "修复模板宏" in warn_partial, \
        "标记在但单列未归一 → TZFIX_INCOMPLETE 告警，实际 %r" % warn_partial

    old_tpl = str(tmp_path / "未修复.xlsm")
    _mk(old_tpl, "function MF_AppendNextDateColumn(){}\n")
    warn = check_tzfix_patch(old_tpl)
    assert isinstance(warn, str) and "TZFIX-BATCH-V1" in warn, "未打补丁 → 告警"

    # 宏读不到（=宏丢失场景）：不在此下结论（K12 另行阻断），返回 None
    nomain_tpl = str(tmp_path / "无宏.xlsm")
    with zipfile.ZipFile(nomain_tpl, "w") as z:
        z.writestr("xl/workbook.xml", "<workbook/>")
    assert check_tzfix_patch(nomain_tpl) is None, "宏读不到 → None（不与 K12 抢职责）"

    # 非 zip 占位：放行
    ph = str(tmp_path / "占位.xlsm")
    with Path(ph).open("wb") as f:
        f.write(b"PK\x03\x04")
    assert check_tzfix_patch(ph) is None, "非 zip → None"
    assert check_tzfix_patch(str(tmp_path / "无.xlsx")) is None, "文件不存在 → None"


# ================ ④ 校验错误中文文案 ================
def _load_gui_module():
    """按名加载 GUI shim（与 test_gui_logic 相同的 Fake 注入方式）。"""
    spec = importlib.util.spec_from_file_location(
        "guimod_rb", os.path.join(_PARENT, "src", "自动添加监测数据_GUI.py"))
    guimod = importlib.util.module_from_spec(spec)
    sys.modules["guimod_rb"] = guimod
    spec.loader.exec_module(guimod)
    return guimod


def test_validation_messages():
    try:
        import tkinter as tk
    except Exception:
        # 原为 `return`（报告里与「通过」无法区分的静默角落）→ 改为显式 skip
        pytest.skip("tkinter 不可用，跳过 GUI 校验文案断言")
    # 有界重试建 root（TODO ⑱）：单进程 pytest 偶发 init.tcl 瞬时读失败，失败在
    # **创建阶段**而非回调（已订正此前根因判断）。只吃瞬时签名；持续失败（真无
    # display）原样抛出，仍由上面的 importorskip 之前的语义处理。重试 warn 留痕。
    from _tkroot import make_tk_root

    root = make_tk_root(tk)
    root.withdraw()
    try:
        guimod = _load_gui_module()

        class Fake:
            vars = {}
            sheet_vars = {}

        f = Fake()
        f.vars = {t[0]: tk.StringVar(value=t[3]) for t in guimod._all_config_fields()}
        f.vars["GEN_PERIODS"].set("")
        _, _, errs = guimod.App._collect_values(f)
        assert any("「连续生成期数」" in e for e in errs) is True, "留空报错含中文标签"
        assert any("(GEN_PERIODS)" in e for e in errs) is True, "留空报错仍含键（供定位）"

        f.vars["GEN_PERIODS"].set("99999")
        _, _, errs = guimod.App._collect_values(f)
        assert any("「连续生成期数」(GEN_PERIODS) 应在 1~3650 之间"
                   in e for e in errs) is True, "超范围报错中文标签"

        f.vars["GEN_PERIODS"].set("3")
        f.vars["GEN_INTERVAL_DAYS"].set("abc")
        _, _, errs = guimod.App._collect_values(f)
        assert any("「每期间隔天数」(GEN_INTERVAL_DAYS) 必须是整数"
                   in e for e in errs) is True, "非整数报错中文标签"

        # 首个错误可被 _focus_first_error 的新提取逻辑定位：
        # 提取括号内大写键（与 _focus_first_error 实现同源的正则口径）
        f.vars["GEN_INTERVAL_DAYS"].set("1")
        f.vars["GEN_PERIODS"].set("")
        _, _, errs = guimod.App._collect_values(f)
        m = re.search(r"\(([A-Z][A-Z0-9_]{1,})\)", errs[0])
        assert m is not None and m.group(1) == "GEN_PERIODS", "首错可提取键"
    finally:
        root.destroy()


# ---------------------------------------------------------------------------
# run_all_tests 的退出码契约垫片。
# ⚠ 删掉这段 = 门禁静默失效：`run_all_tests.run_one()` 以子进程跑本脚本并取退出码；
#   pytest 形态下没有垫片则「导入即空跑、exit 0」= 看起来全绿而实际零断言运行。
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header", "-p", "no:cacheprovider"]))

# ============================================================================
# §439 算子级变异扩面：摘要文案的分支边界
# ============================================================================

def _summary(**kw):
    base = dict(mode="rounds", rounds_requested=1, rounds_done=1,
                macro_ok=True, saved_ok=True)
    base.update(kw)
    return RunResult(**base).summary_lines()


def test_summary_macro_completion_vs_macro_failed():
    """`macro_ok=True` 但结束原因是 macro_failed ⇒ 必须说「失败」；常态 ⇒ 「完成」。"""
    failed = _summary(stop_reason="macro_failed")
    assert any("宏执行：失败" in ln for ln in failed), failed
    ok = _summary()
    assert any("宏执行：完成" in ln for ln in ok), ok


def test_summary_all_switches_off_requires_macro_not_ok():
    """只有「开关全关 **且** 宏未成功」才说跳过；宏已成功时仍要说「完成」。"""
    skipped = _summary(mode="single", stop_reason="all_switches_off", macro_ok=False)
    assert any("开关全部关闭" in ln for ln in skipped), skipped
    done = _summary(mode="single", stop_reason="all_switches_off", macro_ok=True)
    assert any("宏执行：完成" in ln for ln in done), done
    assert not any("开关全部关闭" in ln for ln in done), done


def test_summary_rounds_saved_progress_only_for_rounds_mode():
    """单趟模式不得打印「逐轮落盘进度」；逐轮模式要区分「有差值」与「一致」。"""
    single = _summary(mode="single", rounds_saved=1)
    assert not any("逐轮落盘进度" in ln for ln in single), single
    behind = _summary(rounds_saved=1, rounds_done=3)
    assert any("余下" in ln for ln in behind), behind
    equal = _summary(rounds_saved=3, rounds_done=3)
    assert any("与已完成轮数一致" in ln for ln in equal), equal


def test_summary_weather_true_false_and_missing_note():
    """天气三态：True 说已取到；False 说未取到；note 为空时用「占位符」兜底。"""
    ok = _summary(weather_ok=True)
    assert any("天气：已取到" in ln for ln in ok), ok
    bad = _summary(weather_ok=False, weather_note=None)
    assert any("未取到" in ln and "占位符" in ln for ln in bad), bad


def test_summary_contract_state_only_when_not_satisfied():
    """契约「满足」/空串不出声；只有「满足」以外的状态才追加总标签。"""
    satisfied = _summary(contract_state="满足")
    assert not any("模板契约" in ln for ln in satisfied), satisfied
    empty = _summary(contract_state="")
    assert not any("模板契约" in ln for ln in empty), empty
    broken = _summary(contract_state="未满足")
    assert any("模板契约：未满足" in ln for ln in broken), broken


def test_t1_state_disabled_even_when_applied_claims_true():
    """未启用时结论只能是 disabled（`not enabled` 不能丢）。"""
    from monitor_tool.core.run_result import (
        T1_STATE_APPLIED,
        T1_STATE_DISABLED,
        t1_state,
    )
    assert t1_state(enabled=False, applied=True) == T1_STATE_DISABLED
    assert t1_state(enabled=True, applied=True) == T1_STATE_APPLIED
