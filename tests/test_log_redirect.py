# -*- coding: utf-8 -*-
"""界面执行日志重定向器行为守卫（R3 第一步抽离连带债务兑现，2026-10-08）。

R3 第一步把日志重定向族（_Redirector / _StampedRedirector / _stamp_line / _LOG_STAMP_FMT）
自 app_window.py 与 ui/widgets.py 抽离进 utils/log_redirect.py；因当时 tests/ 未提交改动
禁改，该模块一直没有行为覆盖（TODO 观察项）。tests/ 已提交解禁后本文件落地，
覆盖：

  L1 _stamp_line 给正文加 [[HH:MM:SS]] 前缀、`\n` / `=====` 开头与空串/非 str 不加；
  L2 _Redirector.write 同时走 _disk_log 与 UI 队列，flush 无异常；
  L3 _StampedRedirector 非 owner_ident 线程透传原 stdout、不采样也不投递；
  L4 _StampedRedirector 在 owner 线程采样加时间戳：_disk_log 与 UI 队列收到同一行。

注意：不实例化 Tk——本测试 monkeypatch _disk_log 与 _StampedRedirector._orig，纯 Python 可跑。

运行：
  py -3 -m pytest tests/test_log_redirect.py -q
  py -3 tests/test_log_redirect.py   # 垫片（run_all_tests 走这条）
"""
import datetime
import os
import sys
import threading

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for _p in (os.path.join(_ROOT, "src"), _ROOT, _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import pytest  # noqa: E402

from monitor_tool.utils import log_redirect as lr  # noqa: E402


@pytest.fixture
def rec(monkeypatch):
    """把 _disk_log 替换成记录器，使测试无需真写文件。"""
    buf = {"lines": []}
    monkeypatch.setattr(lr, "_disk_log", lambda s: buf["lines"].append(s))
    return buf


def test_stamp_line_stamps_normal_line():
    """L1① 普通行加 [[HH:MM:SS]] 前缀。"""
    out = lr._stamp_line("hello")
    assert out.startswith("[") and "]" in out, out
    body = out.split("] ", 1)[1]
    assert body == "hello", out
    hhmmss = out[1:out.index("]")]
    datetime.datetime.strptime(hhmmss, lr._LOG_STAMP_FMT)  # 格式合法即不抛异常


def test_stamp_line_skips_blank_and_separator_and_nonstr():
    """L1② `\n` / `=====` 开头与空/非 str 不加前缀。"""
    assert lr._stamp_line("\n") == "\n"
    assert lr._stamp_line("===== 分隔 =====") == "===== 分隔 ====="
    assert lr._stamp_line("") == ""
    assert lr._stamp_line(None) is None  # type: ignore[arg-type]


def test_redirector_write_fans_out_to_disk_and_ui(rec):
    """L2 _Redirector.write 同时进磁盘日志与 UI 队列；flush 不抛。"""
    q = []
    class Q:
        def put(self, item):
            q.append(item)
    r = lr._Redirector(Q())
    r.write("hello world")
    r.flush()
    assert rec["lines"] == ["hello world"], rec["lines"]
    assert q == [("log", "hello world")], q


def test_stamped_redirector_non_owner_threads_passthrough():
    """L3 非 owner 线程只透传原 stdout，不采样也不投递。"""
    class O:
        def __init__(self):
            self.written = []
        def write(self, s):
            self.written.append(s)
    orig = O()
    r = lr._StampedRedirector(None, owner_ident=threading.current_thread().ident + 1, orig=orig)
    r.write("x")
    assert orig.written == ["x"], orig.written


def test_stamped_redirector_owner_stamps_and_fanout(rec):
    """L4 owner 线程写入加时间戳，_disk_log 与 UI 队列收同一行。"""
    q = []
    class Q:
        def put(self, item):
            q.append(item)
    r = lr._StampedRedirector(Q(), owner_ident=threading.current_thread().ident)
    r.write("hello")
    assert len(rec["lines"]) == 1 and rec["lines"][0].endswith(" hello"), rec["lines"]
    assert len(q) == 1 and q[0][0] == "log" and q[0][1] == rec["lines"][0], q


# ---------------------------------------------------------------------------
# run_all_tests 的退出码契约垫片。
# ⚠ 删掉这段 = 门禁静默失效：`run_all_tests.run_one()` 以子进程跑本脚本并取退出码。
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))