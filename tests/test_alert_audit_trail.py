# -*- coding: utf-8 -*-
"""K8「弹窗消纳留痕」行为测试（2026-09-02）。

背景（两难及其解法）：
  看门狗**必须**消纳「错误/失败」弹窗——不消纳则 WPS 模态框不关闭、``app.Run``
  永久阻塞（2026-08-30 实测挂起 3~5 分钟无返回）。但消纳会抹掉宏报错的痕迹，
  形成「日志里其实失败了、界面却报完成」的**假成功**。

  解法不是二选一，而是两者兼得：照常消纳（保不挂死）+ 每次消纳留痕（保可观测），
  上层 ``run_core`` 在 finally 中读取并显式告警。

本测试锁定这套留痕机制，防止后续重构把「假成功」悄悄改回来。

运行： py -3 tests/test_alert_audit_trail.py

2026-10-07 迁 pytest（R1 第七批 · 计数型）
-------------------------------------------
原为 `_harness` 计数脚本，**零 test 函数**（9 段全在 `main()`）。

* 9 段场景拆成 9 个 test 函数；base 身份全部保留为 assert msg。
* ⚠ 留痕缓冲是**模块级全局**（`_record_alert` 追加 / `take_alert_log` 取走即清空）。
  原脚本靠 `main()` 里的顺序保证「每段开始时缓冲是干净的」（只清了一次开头，
  其余各段靠上一段自己取空）。拆成独立 test 后**顺序不再可靠**，故加 autouse
  fixture **每个用例前后各清一次** —— 这是拆测试必须补的隔离，不是不确定性。
"""
import os
import sys
import threading

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for _p in (_ROOT, os.path.join(_ROOT, "src"), _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def clean_alert_log():
    """每个用例前后清空模块级留痕缓冲，保证独立可重复（原靠 main() 顺序隐式保证）。"""
    from monitor_tool.wps.wps_window import take_alert_log
    take_alert_log()
    yield
    take_alert_log()


def test_normal_popups_not_errors():
    """1. 正常流程弹窗不应被判为错误（防误报）。

    PASS 文案（迁移前 `_ok` 记录）：5 条正常弹窗全部记为非错误（无误报）
    """
    from monitor_tool.wps.wps_window import _record_alert, error_alerts, take_alert_log
    for t in ("提示", "完成", "成功", "新增日期列", "Microsoft Excel"):
        _record_alert(t, "Qt5QWindowIcon", "watcher")
    recs = take_alert_log()
    errs = error_alerts(recs)
    ok = len(recs) == 5 and not errs
    assert ok, "正常弹窗不应判为错误"      # 局部 recs/errs 带明细


def test_error_popups_all_detected():
    """2. 错误/失败类弹窗必须**全部**被识别（防漏报）。

    PASS 文案（迁移前 `_ok` 记录）：7 类错误弹窗全部识别为错误（无漏报）
    """
    from monitor_tool.wps.wps_window import _record_alert, error_alerts, take_alert_log
    cases = ["运行时错误", "执行失败", "脚本异常", "操作已中止", "连接中断",
             "无法打开文件", "参数无效"]
    for t in cases:
        _record_alert(t, "Qt5QWindowIcon", "alert")
    recs = take_alert_log()
    errs = error_alerts(recs)
    assert len(errs) == len(cases), "错误弹窗应全部识别"   # 局部 errs 带漏报项


def test_mixed_records_filter_exactly():
    """3. 混合场景：只精确筛出错误项。

    PASS 文案（迁移前 `_ok` 记录）：混合记录中精确筛出 1 条错误（标题=宏执行失败）
    """
    from monitor_tool.wps.wps_window import _record_alert, error_alerts, take_alert_log
    _record_alert("提示", "cls", "watcher")
    _record_alert("宏执行失败", "cls", "watcher")
    _record_alert("完成", "cls", "alert")
    recs = take_alert_log()
    errs = error_alerts(recs)
    ok = len(recs) == 3 and len(errs) == 1 and errs[0]["title"] == "宏执行失败"
    assert ok, "混合场景筛选不正确"          # 局部 errs 带实际筛出项


def test_take_alert_log_clears():
    """4. take_alert_log 取走即清空（防跨轮次串味）。

    PASS 文案（迁移前 `_ok` 记录）：
        取走后清空（逐轮导出时上一轮错误不会报到下一轮）
    """
    from monitor_tool.wps.wps_window import _record_alert, take_alert_log
    _record_alert("错误A", "cls", "watcher")
    first = take_alert_log()
    second = take_alert_log()
    ok = len(first) == 1 and len(second) == 0
    assert ok, "take_alert_log 应取走即清空"     # 局部 first/second 带条数


def test_record_has_all_fields():
    """5. 记录须携带排查所需字段。

    PASS 文案（迁移前 `_ok` 记录）：记录含全部字段：title, class, source, is_error
    """
    from monitor_tool.wps.wps_window import _record_alert, take_alert_log
    _record_alert("失败X", "Qt5QWindowIcon", "alert")
    r = take_alert_log()[0]
    need = ("title", "class", "source", "is_error")
    miss = [k for k in need if k not in r]
    assert not miss, "记录字段缺失"            # 局部 miss 带缺失字段


def test_concurrent_records_no_loss():
    """6. 并发安全：多线程记录不得丢失。

    PASS 文案（迁移前 `_ok` 记录）：并发记录无丢失（200 条）
    """
    from monitor_tool.wps.wps_window import _record_alert, take_alert_log
    n_threads, per_thread = 8, 25

    def worker():
        for i in range(per_thread):
            _record_alert("并发错误 %d" % i, "cls", "watcher")

    ts = [threading.Thread(target=worker) for _ in range(n_threads)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    got = take_alert_log()
    expect = n_threads * per_thread
    assert len(got) == expect, "并发记录丢失"  # 局部 got/expect 带实得与期望


def test_empty_title_no_raise():
    """7. 空标题 / None 输入不得抛异常。

    PASS 文案（迁移前 `_ok` 记录）：空标题/None 输入不抛异常
    """
    from monitor_tool.wps.wps_window import _record_alert, take_alert_log
    raised = None
    try:
        _record_alert("", "cls", "watcher")
        _record_alert(None, "cls", "watcher")
        take_alert_log()
    except Exception as e:  # noqa: BLE001
        raised = e
    assert raised is None, "异常输入应保持健壮"   # 局部 raised 带异常


def test_aggregate_layer_reexports():
    """8. 聚合层 re-export 完整（防止拆分后漏链）。

    PASS 文案（迁移前 `_ok` 记录）：
        monitor_tool.wps.wps_automation 已 re-export 全部留痕符号
    """
    import monitor_tool.wps.wps_automation as agg
    miss = [n for n in ("_record_alert", "take_alert_log", "error_alerts",
                        "ERROR_DIALOG_KEYWORDS") if not hasattr(agg, n)]
    assert not miss, "聚合层 re-export 缺失"      # 局部 miss 带缺失符号


def test_error_keywords_match_wps():
    """9. 关键字集合须与真实 WPS 信号一致。

    PASS 文案（迁移前 `_ok` 记录）：
        ERROR_DIALOG_KEYWORDS 含核心错误信号 ('错误', '失败', '异常')
    """
    from monitor_tool.wps.wps_window import ERROR_DIALOG_KEYWORDS
    must = ("错误", "失败", "异常")
    miss = [k for k in must if k not in ERROR_DIALOG_KEYWORDS]
    assert not miss, "ERROR_DIALOG_KEYWORDS 缺核心信号"   # 局部 miss 带缺失信号


# ---------------------------------------------------------------------------
# run_all_tests 的退出码契约垫片。
# ⚠ 删掉这段 = 门禁静默失效：`run_all_tests.run_one()` 以子进程跑本脚本并取退出码。
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))