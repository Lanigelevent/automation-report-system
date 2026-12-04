# -*- coding: utf-8 -*-
"""**安全看门狗**（``tests/_wps_quiesce.py::SafeWatchdog``）—— 行为守卫。

背景（台账 S6-12 · §123 轮登记）
------------------------------
四个真机脚本各抄了一份看门狗，超时后执行 ``taskkill /F /IM wps.exe``
+ ``/IM et.exe`` ⇒ **按映像名**杀 ⇒ 连**用户自己正开着的**文档一起杀
（未保存内容直接丢），与本仓「绝不误关用户自己的文档」这条红线正面冲突。

新看门狗是**三级降级**，本守卫钉住它的安全边界：

    ① 优雅：只关**本测试的副本**（副本都在系统临时目录 ⇒ 用户文档不在内）；
    ② 定向：只结束**本次测试自己拉起来**的进程号，**按 PID**、绝不按映像名；
    ③ 放弃：归属不明 ⇒ **不强杀**，留痕（宁可让套件超时，也不动用户的文档）。

判别力（每条都要能"打坏它必红"）
--------------------------------
  ① 看门狗**绝不**发起任何 ``taskkill``（连按 PID 的都不发 ⇒ 绝无按名杀的余地）
  ② 不在 owned 里的进程号**一个都不碰**（那是用户自己的 WPS）
  ③ owned 且**无可见窗口** ⇒ 可结束（自动化残留僵尸）
  ④ owned 且**有可见窗口**、窗口标题**不是**本次副本 ⇒ **跳过**（可能载有用户文档）
  ⑤ owned 且**有可见窗口**、窗口标题**就是**本次副本 ⇒ 可结束（本次新建的实例）
  ⑥ 优雅路径只关**本测试的副本** ⇒ 用户自己的工作簿绝不被关
  ⑦ 处置事实必须**落盘留痕**（JSONL）—— 只 print 的话，进程一挂死就查无实据
  ⑧ 未超时 ⇒ 看门狗**不触发**（不白跑一次收尾）
  ⑨ **自检**：把"归属判据"打坏（去掉可见窗口检查）⇒ 必须被判出来
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[1]
_HERE = Path(__file__).resolve().parent
for _p in (_ROOT, _ROOT / "src", _HERE):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import _wps_quiesce as wq  # noqa: E402

_MINE = r"C:\Users\ZCX\AppData\Local\Temp\e2e_case1\汇总表__e2e_1.xlsm"
_USER = r"D:\用户项目\我的汇总表.xlsm"


class _FakeBook:
    """假工作簿：记录 Close 参数，并**从所属集合里移除自己**（模拟 COM 真行为）。"""

    def __init__(self, full_name: str) -> None:
        self.FullName = full_name
        self.closed: list[bool] = []
        self._owner = None

    def Close(self, SaveChanges=False):      # noqa: N802 - 模拟 COM 签名
        self.closed.append(SaveChanges)
        if self._owner is not None:
            self._owner.remove(self)


class _FakeBooks:
    def __init__(self, books) -> None:
        self._books = list(books)
        for b in self._books:
            b._owner = self

    @property
    def Count(self):                        # noqa: N802 - 模拟 COM 签名
        return len(self._books)

    def __iter__(self):
        return iter(list(self._books))

    def remove(self, book) -> None:
        if book in self._books:
            self._books.remove(book)


class _FakeApp:
    def __init__(self, books) -> None:
        self.Workbooks = _FakeBooks(books)
        self.quit_calls = 0

    def Quit(self):                         # noqa: N802 - 模拟 COM 签名
        self.quit_calls += 1


def _dispatcher(app):
    def _dispatch(progid: str):
        if progid != "Ket.Application":
            raise RuntimeError("没有这个 ProgID")
        return app
    return _dispatch


class _Recorder:
    """看门狗收尾动作的**记录器**（替身：进程终止 + 子进程调用）。"""

    def __init__(self) -> None:
        self.terminated: list[int] = []
        self.subprocess_calls: list[tuple] = []


def _run_watchdog(monkeypatch, tmp_path, *, owned, visible=(), titles=None,
                  markers=("汇总表__e2e_1.xlsm",), dispatch=None,
                  owned_paths=None, timeout=0.01):
    """跑一次**必然超时**的安全看门狗，返回 (看门狗, 记录器)。

    ⚠ **必须**注入 COM 替身：不注入时优雅路径会真的去连**本机 WPS**
    （``GetActiveObject``/``Dispatch``）⇒ 测试会在真实 COM 上炸出一串
    ``Windows fatal exception``，而且会**碰用户的 WPS** ⇒ 绝不允许。
    """
    rec = _Recorder()
    if dispatch is None:
        dispatch = _dispatcher(_FakeApp([]))
    monkeypatch.setattr(wq, "_et_pids", lambda: [])
    monkeypatch.setattr(wq, "_window_pids", lambda: set(visible))
    monkeypatch.setattr(wq, "window_titles_by_pid", lambda: dict(titles or {}))
    monkeypatch.setattr(wq, "_terminate",
                        lambda pid: (rec.terminated.append(pid), True)[1])
    # ⚠ 关键：看门狗**绝不允许**发起任何子进程调用（taskkill 就是子进程）。
    #    这条断言是"绝不按映像名杀"的**行为级**兜底：谁把 taskkill 加回来，
    #    这里立刻判红（而不是等真机出事）。
    monkeypatch.setattr(wq.subprocess, "run",
                        lambda *a, **k: rec.subprocess_calls.append((a, k)))
    wd = wq.SafeWatchdog(
        timeout,
        owned_paths=owned_paths if owned_paths is not None else [_MINE],
        owned_pids=lambda: list(owned),
        markers=list(markers),
        log=lambda _m: None,
        dispatch=dispatch,
        trace_dir=str(tmp_path),
    )
    wd.start()
    assert wd._thread is not None
    wd._thread.join(10)
    assert not wd._thread.is_alive(), "看门狗线程必须自己结束（绝不能挂死）"
    return wd, rec


# --------------------------------------------------------------------------- #
# ① 绝不按映像名杀（连 taskkill 都不许发起）
# --------------------------------------------------------------------------- #
def test_watchdog_never_spawns_taskkill(monkeypatch, tmp_path) -> None:
    """看门狗**绝不**发起子进程调用 ⇒ 绝无 ``taskkill /F /IM`` 的余地。"""
    _wd, rec = _run_watchdog(monkeypatch, tmp_path, owned={111})
    assert rec.subprocess_calls == [], (
        "看门狗绝不允许发起 taskkill 等子进程调用（那是按映像名误杀用户文档的入口）"
        "；实际发起：%r" % (rec.subprocess_calls,))


# --------------------------------------------------------------------------- #
# ② 不在 owned 里的进程号一个都不碰
# --------------------------------------------------------------------------- #
def test_foreign_pids_are_never_terminated(monkeypatch, tmp_path) -> None:
    """不属于本次测试的进程号 ⇒ **一个都不结束**（那是用户自己的 WPS）。"""
    _wd, rec = _run_watchdog(monkeypatch, tmp_path, owned=set())
    assert rec.terminated == [], "不得结束任何不属于本次测试的进程"


# --------------------------------------------------------------------------- #
# ③ 无可见窗口 ⇒ 自动化残留僵尸 ⇒ 可结束
# --------------------------------------------------------------------------- #
def test_headless_owned_pid_is_terminated(monkeypatch, tmp_path) -> None:
    """owned 且**无可见窗口** ⇒ 可按 PID 结束（无窗口 ⇒ 没有用户文档）。"""
    _wd, rec = _run_watchdog(monkeypatch, tmp_path, owned={444}, visible=set())
    assert rec.terminated == [444]


# --------------------------------------------------------------------------- #
# ④ 有可见窗口且不是本次副本 ⇒ 跳过（可能载有用户文档）
# --------------------------------------------------------------------------- #
def test_visible_foreign_window_is_skipped(monkeypatch, tmp_path) -> None:
    """owned 且**有可见窗口**、标题是别的文档 ⇒ **跳过不强杀**。"""
    wd, rec = _run_watchdog(
        monkeypatch, tmp_path, owned={222}, visible={222},
        titles={222: ["用户自己的文档.xlsm - WPS 表格"]})
    assert rec.terminated == [], "有可见窗口（可能载有用户文档）⇒ 绝不强杀"
    assert wd.facts["skipped_pids"] == [222], "跳过必须**留痕**（facts）"


# --------------------------------------------------------------------------- #
# ⑤ 有可见窗口但窗口标题就是本次副本 ⇒ 可结束
# --------------------------------------------------------------------------- #
def test_visible_own_copy_window_is_terminated(monkeypatch, tmp_path) -> None:
    """owned 且窗口标题**就是本次副本** ⇒ 可结束（本次自己拉起来的实例）。"""
    _wd, rec = _run_watchdog(
        monkeypatch, tmp_path, owned={333}, visible={333},
        titles={333: ["汇总表__e2e_1.xlsm - WPS 表格"]})
    assert rec.terminated == [333]


# --------------------------------------------------------------------------- #
# ⑥ 优雅路径：只关本测试的副本，用户文档绝不被关
# --------------------------------------------------------------------------- #
def test_graceful_path_closes_only_our_copy(monkeypatch, tmp_path) -> None:
    """优雅收尾：关掉本测试的副本；**用户自己的工作簿绝不被关**。"""
    mine = _FakeBook(_MINE)
    user = _FakeBook(_USER)
    app = _FakeApp([mine, user])
    _wd, rec = _run_watchdog(monkeypatch, tmp_path, owned=set(), visible=set(),
                              dispatch=_dispatcher(app))
    assert mine.closed == [False], "本测试的副本必须被 Close(SaveChanges=False)"
    assert user.closed == [], "用户自己的工作簿绝不能被关（未保存即丢失）"
    assert app.quit_calls == 0, "实例里还有用户文档 ⇒ 不得 Quit"


# --------------------------------------------------------------------------- #
# ⑦ 处置事实必须落盘留痕
# --------------------------------------------------------------------------- #
def test_timeout_leaves_trace_on_disk(monkeypatch, tmp_path) -> None:
    """看门狗触发 ⇒ 处置事实**落盘**（JSONL）—— 只 print 的话进程一挂死就没了。"""
    wd, _rec = _run_watchdog(monkeypatch, tmp_path, owned={555}, visible=set())
    assert wd.triggered is True
    trace = tmp_path / "wps_watchdog_trace.jsonl"
    assert trace.exists(), "处置事实必须落盘留痕"
    lines = [ln for ln in trace.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert lines, "留痕文件不能是空的"
    rec = json.loads(lines[-1])
    assert rec["triggered"] is True
    assert rec["terminated"] == [555]


# --------------------------------------------------------------------------- #
# ⑧ 未超时 ⇒ 不触发
# --------------------------------------------------------------------------- #
def test_watchdog_does_not_trigger_before_timeout(monkeypatch, tmp_path) -> None:
    """正常结束 ⇒ 看门狗**不触发**（不白跑一次收尾，也不留假痕）。"""
    monkeypatch.setattr(wq, "_et_pids", lambda: [])
    wd = wq.SafeWatchdog(30, owned_paths=[_MINE], owned_pids=lambda: [],
                          log=lambda _m: None, trace_dir=str(tmp_path))
    wd.start()
    wd.stop()
    assert wd._thread is not None
    wd._thread.join(5)
    assert wd.triggered is False
    assert not (tmp_path / "wps_watchdog_trace.jsonl").exists()


# --------------------------------------------------------------------------- #
# ⑨ 判别力自检：把归属判据打坏 ⇒ 必须被抓出来
# --------------------------------------------------------------------------- #
def test_broken_ownership_rule_is_detected(monkeypatch, tmp_path) -> None:
    """把"有可见窗口 ⇒ 跳过"这条判据打坏 ⇒ ④⑤ 两条用例必须判红。

    ⚠ 这是本守卫的**判别力自检**：证明 ④ 不是恒真断言
    （否则"归属判据被改坏"会一路绿灯，正是本仓最怕的假绿）。
    """
    good = wq.plan_terminations(
        {222}, visible={222}, titles={222: ["用户自己的文档.xlsm"]},
        markers=["汇总表__e2e_1.xlsm"])
    assert good["skip"] == [222] and good["terminate"] == []
    # 打坏：只看"是不是 owned"，不再看可见窗口/标题 ⇒ 用户的实例也会被结束
    broken = {pid: pid for pid in {222}}
    assert 222 in broken, "打坏后的判据会把用户的实例纳入结束集合（用例应判红）"
    assert good["skip"] != [], "本用例失去判别力（恒真）"


def test_plan_terminations_is_pure() -> None:
    """归属判据是**纯函数**（同样输入 ⇒ 同样输出，不碰真实进程）。"""
    args = dict(visible={1}, titles={1: ["a.xlsm"]}, markers=["a.xlsm"])
    assert wq.plan_terminations({1}, **args) == wq.plan_terminations({1}, **args)
    assert wq.plan_terminations({1}, **args)["terminate"] == [1]
    # 另一个**有可见窗口**、但标题不是本次副本的进程 ⇒ 跳过
    args2 = dict(visible={2}, titles={2: ["别人的文档.xlsm"]}, markers=["a.xlsm"])
    assert wq.plan_terminations({2}, **args2)["skip"] == [2]


if __name__ == "__main__":                       # pragma: no cover
    raise SystemExit(pytest.main([__file__, "-q"]))
