# -*- coding: utf-8 -*-
"""工作线程异常完整堆栈落盘守卫（多视角审查②🟠）。

钉死两点：
  1) 模块级 _log_thread_exc 把完整 traceback 经唯一落盘口 _disk_log 写出（含脱敏）；
  2) 读取线程(_work)/运行线程(_run_thread)的异常捕获点已接入该 helper，
     不再退化为纯 str(e) 回传（否则用户失败报告无堆栈可追）。

tkinter 缺失时优雅 SKIP（与 test_gui_logic 等保持一致）。

2026-10-07 迁 pytest（R1 第六批 · 计数型）
-------------------------------------------
原为 `_harness._ok/_bad` 计数式：有 `test_*` 函数、**零 assert**，pytest 路径恒真。

* 3 条 base 保留为 assert msg；PASS 文案保留在 docstring，**不写成 `assert True, ...`**。
* 原「第一条不满足就 `_bad(...)` + return」的串联检查**拆成多条独立 assert** ——
  原来 `_work` 缺失时 `len(calls) != 3` 那条**永不检查**（恒真失效形态），拆开是有意加强。
* tkinter 探测从「`sys.exit(0)` 直接退进程」改为 `pytest.skip`：
  原写法在 pytest 收集期会**以 exit 0 结束整个进程**，是最危险的一种静默全绿。
"""
import ast
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
for _p in (ROOT, os.path.join(ROOT, "src"), HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import pytest  # noqa: E402

tkinter = pytest.importorskip("tkinter", reason="需要 tkinter 的运行环境")
aw = pytest.importorskip("monitor_tool.app_window", reason="需要 app_window")


def _captured_disk_log():
    """返回替换 _disk_log 的闭包，写出的文本收集进 .bucket。"""
    bucket = []

    def _fake(msg):
        bucket.append(msg)
    _fake.bucket = bucket
    return _fake


def test_helper_writes_full_traceback():
    """_log_thread_exc 必须写出完整调用栈（含多层帧），而非仅 str(e)。

    PASS 文案（迁移前 `_ok` 记录）：helper写完整堆栈
    """
    orig = aw._disk_log
    fake = _captured_disk_log()
    aw._disk_log = fake
    try:
        def _deep():
            raise RuntimeError("boom-depth")
        try:
            _deep()
        except RuntimeError as exc:
            aw._log_thread_exc("load", exc)
        text = "".join(fake.bucket)
        # 原为「不满足即 _bad + return」串联 —— 拆开是有意加强
        assert "[load]" in text, "helper写完整堆栈"            # 局部 text 带落盘原文
        assert "boom-depth" in text, "helper写完整堆栈"
        # 原：if "Traceback" not in text or "_deep" not in text: _bad(...)
        # 即要求两者**同时**存在 —— 这里必须是 and，写成 or 会变成近乎恒真。
        assert "Traceback" in text and "_deep" in text, "helper写完整堆栈"
    finally:
        aw._disk_log = orig


def test_helper_swallows_disk_failure():
    """落盘口自身失败时不得向上传播（否则工作线程二次崩溃、堆栈仍丢）。

    PASS 文案（迁移前 `_ok` 记录）：helper吞掉落盘失败
    """
    orig = aw._disk_log

    def _raise(msg):
        raise OSError("disk dead")
    aw._disk_log = _raise
    try:
        propagated = None
        try:
            aw._log_thread_exc("run", ValueError("x"))
        except Exception as e:  # noqa: BLE001
            propagated = e
        assert propagated is None, "helper吞掉落盘失败"          # 局部 propagated 带异常
    finally:
        aw._disk_log = orig


def test_wiring_in_work_threads():
    """结构守卫：_work / _run_thread 的异常捕获点已接入 _log_thread_exc（共 3 处）。

    PASS 文案（迁移前 `_ok` 记录）：工作线程接入(3 处)
    """
    src = os.path.join(ROOT, "src", "monitor_tool", "app_window.py")
    tree = ast.parse(open(src, "r", encoding="utf-8").read(), filename=src)
    # 建立子节点 -> 父节点 链，用于向上定位最近的函数定义
    parent = {}
    for node in ast.walk(tree):
        for child in ast.iter_child_nodes(node):
            parent[child] = node
    calls = []  # (lineno, owner_func)
    for node in ast.walk(tree):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                and node.func.id == "_log_thread_exc"):
            owner = None
            p = parent.get(node)
            while p is not None:
                if isinstance(p, ast.FunctionDef):
                    owner = p.name
                    break
                p = parent.get(p)
            calls.append((node.lineno, owner))
    owners = set(o for _, o in calls)
    # 原为 if/…/return 串联：第一条不过就 return，后面两条**永不检查** —— 拆开是有意加强
    assert "_work" in owners, "工作线程接入"                    # 局部 owners 带实际接入者
    assert "_run_thread" in owners, "工作线程接入"
    # 【2026-10-17 由 ==3 改为 >=2】ADR-1 决策① 把 `_run_thread` 里「随机参数写回」的
    # 整段 try/except 移进了 run_core（写参数与宏共用同一 COM 会话），那个专门用于
    # `random_write` 标签的 `_log_thread_exc` 调用随之消失 —— 接线数从 3 变 2 是
    # **结构变化的结果**，不是覆盖减少：run_core 内抛出的异常仍由 `_run_thread`
    # 的外层 try 捕获并落盘（上一条断言盯的就是这个接入者）。
    # 判据仍带判别力：删掉任一接入者会让上面两条 `in owners` 变红；
    # 用 >= 而非 == 是为了避免下次结构调整又用"改数字"来通过。
    assert len(calls) >= 2, "工作线程接入（至少 _work / _run_thread 两处）"


# ---------------------------------------------------------------------------
# run_all_tests 的退出码契约垫片。
# ⚠ 删掉这段 = 门禁静默失效：`run_all_tests.run_one()` 以子进程跑本脚本并取退出码。
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))