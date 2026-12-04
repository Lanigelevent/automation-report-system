# -*- coding: utf-8 -*-
"""真机 E2E 之间的 WPS 静默化助手（``tests/_wps_quiesce.py``）—— 行为守卫。

契约（2026-10-20 用户明确要求）：**同名文件不能同时打开（会致 WPS 报错）⇒
单个测试完毕后必须先完全关闭 WPS 进程，再进行下一步测试。**

判别力（每条都要能"打坏它必红"）
--------------------------------
  ① 属于本测试的工作簿 ⇒ 被 ``Close(SaveChanges=False)`` 关闭
  ② **不属于**本测试的工作簿 ⇒ **绝不被关闭**（数据安全：绝不误关用户文档）
  ③ 实例里**还有别的**工作簿 ⇒ **不 Quit**（数据安全：绝不连带关掉用户文档）
  ④ 实例空了 ⇒ **Quit**（否则 et.exe 不退 ⇒ 下一个测试打开同名文件即炸）
  ⑤ ``paths=None`` ⇒ 关闭该实例的**全部**工作簿（整机专用场景）
  ⑥ 判定 ``ok`` 必须反映**真实残留进程**（注入假 PID 列表验证）
  ⑦ WPS 僵尸（``Workbooks`` 集合抛异常）⇒ **不得**崩、不得误报"已关闭干净"
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[1]
_HERE = Path(__file__).resolve().parent
for _p in (_ROOT, _ROOT / "src", _HERE):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import _wps_quiesce as wq  # noqa: E402


class _FakeBook:
    """假工作簿：记录 Close 的调用参数，并**从所属集合里移除自己**（模拟 COM 真行为）。"""

    def __init__(self, full_name: str, *, broken: bool = False) -> None:
        self.FullName = full_name
        self.closed = []
        self._broken = broken
        self._owner = None

    def Close(self, SaveChanges=False):      # noqa: N802 - 模拟 COM 签名
        if self._broken:
            raise RuntimeError("僵尸实例：Workbooks 集合已损坏")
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


def test_own_workbook_is_closed_without_saving(monkeypatch) -> None:
    """属于本测试的工作簿 ⇒ Close(SaveChanges=False)（不保存）。"""
    book = _FakeBook(r"C:\tmp\case1\汇总表.xlsm")
    app = _FakeApp([book])
    monkeypatch.setattr(wq, "_et_pids", lambda: [])
    rep = wq.quiesce_wps(paths=[r"C:\tmp\case1\汇总表.xlsm"],
                         dispatch=_dispatcher(app))
    assert book.closed == [False], "必须以 SaveChanges=False 关闭（不保存）"
    assert rep["closed"]


def test_foreign_workbook_is_never_closed(monkeypatch) -> None:
    """**不属于**本测试的工作簿 ⇒ 绝不被关闭（数据安全红线）。"""
    mine = _FakeBook(r"C:\tmp\case1\汇总表.xlsm")
    user = _FakeBook(r"D:\用户项目\我的汇总表.xlsm")
    app = _FakeApp([mine, user])
    monkeypatch.setattr(wq, "_et_pids", lambda: [])
    wq.quiesce_wps(paths=[r"C:\tmp\case1\汇总表.xlsm"], dispatch=_dispatcher(app))
    assert mine.closed == [False]
    assert user.closed == [], "用户自己的工作簿绝不能被关（未保存即丢失）"


def test_app_is_not_quit_while_other_workbooks_remain(monkeypatch) -> None:
    """实例里还有**别的**工作簿 ⇒ **不 Quit**（绝不连带关掉用户文档）。"""
    mine = _FakeBook(r"C:\tmp\case1\汇总表.xlsm")
    user = _FakeBook(r"D:\用户项目\我的汇总表.xlsm")
    app = _FakeApp([mine, user])
    monkeypatch.setattr(wq, "_et_pids", lambda: [])
    wq.quiesce_wps(paths=[r"C:\tmp\case1\汇总表.xlsm"], dispatch=_dispatcher(app))
    assert app.quit_calls == 0, "实例非空时退出 = 误关用户文档"


def test_app_is_quit_when_empty(monkeypatch) -> None:
    """实例空了 ⇒ **Quit**（否则 et.exe 不退 ⇒ 下个测试打开同名文件即炸）。"""
    book = _FakeBook(r"C:\tmp\case1\汇总表.xlsm")
    app = _FakeApp([book])
    monkeypatch.setattr(wq, "_et_pids", lambda: [])
    rep = wq.quiesce_wps(paths=[r"C:\tmp\case1\汇总表.xlsm"], dispatch=_dispatcher(app))
    assert app.quit_calls == 1
    assert rep["quit"] is True


def test_paths_none_closes_all_workbooks(monkeypatch) -> None:
    """``paths=None`` ⇒ 关闭该实例的**全部**工作簿（整机专用场景）。"""
    a = _FakeBook(r"C:\tmp\case1\汇总表.xlsm")
    b = _FakeBook(r"C:\tmp\case1\日报表.xlsm")
    app = _FakeApp([a, b])
    monkeypatch.setattr(wq, "_et_pids", lambda: [])
    wq.quiesce_wps(paths=None, dispatch=_dispatcher(app))
    assert a.closed == [False] and b.closed == [False]


def test_ok_reflects_real_residual_processes(monkeypatch) -> None:
    """``ok`` 必须反映**真实残留**（有残留 ⇒ ok=False）。"""
    book = _FakeBook(r"C:\tmp\case1\汇总表.xlsm")
    app = _FakeApp([book])
    monkeypatch.setattr(wq, "_et_pids", lambda: [1234])
    rep = wq.quiesce_wps(paths=[r"C:\tmp\case1\汇总表.xlsm"],
                         timeout=0.1, dispatch=_dispatcher(app))
    assert rep["ok"] is False
    assert rep["remaining"] == [1234]


def test_zombie_instance_does_not_crash(monkeypatch) -> None:
    """WPS 僵尸（``Workbooks`` 集合抛异常）⇒ 不得崩、不得谎报"已关干净"。"""
    class _BrokenApp:
        @property
        def Workbooks(self):                # noqa: N802
            raise RuntimeError("集合已损坏")

        def Quit(self):                     # noqa: N802
            raise RuntimeError("僵尸实例不可退出")

    monkeypatch.setattr(wq, "_et_pids", lambda: [4321])
    rep = wq.quiesce_wps(paths=[r"C:\tmp\case1\汇总表.xlsm"], timeout=0.1,
                         dispatch=lambda p: _BrokenApp() if p == "Ket.Application"
                         else (_ for _ in ()).throw(RuntimeError("no progid")))
    assert rep["ok"] is False, "僵尸实例关不掉 ⇒ 必须如实报未清干净"
    assert rep["remaining"] == [4321]


def test_book_that_cannot_be_closed_does_not_crash(monkeypatch) -> None:
    """某个工作簿**关不掉**（Close 抛异常）⇒ 不得崩、其余簿仍要关、且不得谎报已关。

    ⚠ 真实场景：WPS 僵尸实例上 ``Close`` 会抛（Workbooks 集合已损坏）。
    崩在这里 ⇒ 整个真机套件因一个残留 WPS 而整体崩掉。
    """
    bad = _FakeBook(r"C:\tmp\case1\坏簿.xlsm")
    bad.Close = lambda SaveChanges=False: (_ for _ in ()).throw(  # type: ignore[method-assign]
        RuntimeError("僵尸实例：Close 失败"))
    good = _FakeBook(r"C:\tmp\case1\汇总表.xlsm")
    app = _FakeApp([bad, good])
    monkeypatch.setattr(wq, "_et_pids", lambda: [])
    rep = wq.quiesce_wps(paths=[r"C:\tmp\case1\坏簿.xlsm", r"C:\tmp\case1\汇总表.xlsm"],
                         dispatch=_dispatcher(app))
    assert good.closed == [False], "一个簿关不掉不应影响其它簿"
    assert r"C:\tmp\case1\坏簿.xlsm" not in rep["closed"], "关掉的簿不得谎报"


def test_missing_progid_is_skipped(monkeypatch) -> None:
    """没有这个 ProgID / COM 不可用 ⇒ 跳过，不崩。"""
    def _boom(progid: str):
        raise RuntimeError("COM 不可用")
    monkeypatch.setattr(wq, "_et_pids", lambda: [])
    rep = wq.quiesce_wps(paths=[r"C:\tmp\case1\汇总表.xlsm"],
                         dispatch=_boom)
    assert rep["closed"] == []
    assert rep["ok"] is True


def test_headless_only_pids_are_terminated(monkeypatch) -> None:
    """残留里**只有无可见窗口的僵尸**可被结束；有窗口的（用户的）绝不碰。

    用一个**真的**子进程（睡着的 python）当替身：它无窗口 ⇒ 属可结束集合；
    结束后必须真的没了（真行为，不是断言一个返回值）。
    """
    import subprocess
    import time

    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        # 假 PID 列表要**随进程死亡而变空**（否则助手会一直等它退）
        monkeypatch.setattr(wq, "_et_pids",
                            lambda: [child.pid] if child.poll() is None else [])
        monkeypatch.setattr(wq, "_window_pids", lambda: set())
        book = _FakeBook(r"C:\tmp\case1\汇总表.xlsm")
        app = _FakeApp([book])
        rep = wq.quiesce_wps(paths=[r"C:\tmp\case1\汇总表.xlsm"], timeout=0.2,
                             dispatch=_dispatcher(app), settle_timeout=0.5)
        assert rep["terminated"] == [child.pid]
        assert rep["ok"] is True
        deadline = time.time() + 10
        while time.time() < deadline and child.poll() is None:
            time.sleep(0.2)
        assert child.poll() is not None, "僵尸进程必须真的被结束"
    finally:
        if child.poll() is None:
            child.kill()


def test_visible_wps_is_never_terminated(monkeypatch) -> None:
    """**有可见窗口**的进程（用户自己开着的 WPS）⇒ 绝不被结束。"""
    import subprocess

    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        monkeypatch.setattr(wq, "_et_pids", lambda: [child.pid])
        monkeypatch.setattr(wq, "_window_pids", lambda: {child.pid})
        book = _FakeBook(r"C:\tmp\case1\汇总表.xlsm")
        app = _FakeApp([book])
        rep = wq.quiesce_wps(paths=[r"C:\tmp\case1\汇总表.xlsm"], timeout=0.2,
                             dispatch=_dispatcher(app), settle_timeout=0.5)
        assert rep["terminated"] == [], "有可见窗口的进程不得被结束"
        assert child.poll() is None, "用户的 WPS 必须活着"
    finally:
        child.kill()
        child.wait(timeout=10)


def test_blocking_com_does_not_hang_the_helper(monkeypatch) -> None:
    """**COM 调用永久阻塞**时，助手必须**按时返回**（绝不让测试挂死）。

    🔴 真实事故（2026-10-20）：WPS 忙 / 有模态弹窗时 COM 调用会**永久阻塞**
    ⇒ 一个"负责清理"的助手把自己挂死 ⇒ 整个真机套件在第 4 个用例后
    **停了 20 分钟毫无进展**（日志里最后一个宏阶段是 12:19:42）。
    ⇒ 这里用**真的会睡死**的假 app 复现该形态：助手必须在超时内返回，
    并把"COM 超时"如实报出来。
    """
    import time as _time

    class _BlockingApp:
        @property
        def Workbooks(self):                # noqa: N802
            _time.sleep(3600)              # 永久阻塞（模拟 WPS 忙/弹窗）
            return []

        def Quit(self):                     # noqa: N802
            _time.sleep(3600)

    monkeypatch.setattr(wq, "_et_pids", lambda: [])
    t0 = _time.time()
    rep = wq.quiesce_wps(paths=[r"C:\tmp\case1\汇总表.xlsm"], timeout=0.2,
                         settle_timeout=0.2, com_timeout=1.0,
                         dispatch=lambda p: _BlockingApp() if p == "Ket.Application"
                         else (_ for _ in ()).throw(RuntimeError("no progid")))
    elapsed = _time.time() - t0
    assert elapsed < 30, "助手必须按时返回，不能被 COM 拖死（实测 %.1fs）" % elapsed
    assert rep["com_timeouts"], "必须如实报告『COM 超时』（不得装作关好了）"


def test_headless_pids_pure_function() -> None:
    """纯函数：没有可见窗口的才算僵尸。"""
    assert wq.headless_pids([10, 20, 30], {20}) == [10, 30]
    assert wq.headless_pids([10, 20], set()) == [10, 20]
    assert wq.headless_pids([10, 20], {10, 20}) == []


# --------------------------------------------------------------------------- #
# 【2026-10-23 · F4 治根因】测试副本残留清理（``quiesce_test_copies``）
#
# 为什么是**治根因**而不是"再加个超时"：
#   真机套件的副本**都叫同一个 basename**（`汇总表.xlsm`），但在各自 mkdtemp
#   出来的**不同目录**里 ⇒「按本套件路径关簿」**匹配不上上一套的残留**
#   ⇒ 残留实例跨套件存活 ⇒ 下一套打开**同名**文件即触发 WPS 同名冲突
#   ⇒ 表现为「RPC 服务器不可用 / 0 个已保存的工作簿 / 无法枚举工作表」
#   这类**与真实原因完全无关**的错误（2026-10-23 实测四轮批次，每轮 0~3 套
#   随机失败，隔离复跑全部 ALL PASS ⇒ 典型「整批红、单跑绿」）。
#
# 判据 = **归属**（位于系统临时目录 ⇒ 是测试副本）⇒ 不碰用户自己的文档。
# --------------------------------------------------------------------------- #
def _tmp_copy(name: str = "汇总表.xlsm") -> str:
    """一个**位于系统临时目录**下的测试副本路径（真机副本都是这样造的）。"""
    import tempfile
    return os.path.join(tempfile.gettempdir(), "_wq_case_x", name)


def test_is_test_copy_recognises_only_temp_paths() -> None:
    """纯函数：只有**系统临时目录**下的路径才算测试副本。"""
    assert wq.is_test_copy(_tmp_copy()) is True
    assert wq.is_test_copy(r"D:\用户项目\我的汇总表.xlsm") is False
    assert wq.is_test_copy("") is False
    # 临时目录**本身**不算（那不是文件）
    assert wq.is_test_copy(wq.temp_root()) is False


def test_test_copy_in_temp_dir_is_closed(monkeypatch) -> None:
    """位于临时目录的**残留副本** ⇒ 必须被关掉（否则跨套件残留会连累下一套）。"""
    book = _FakeBook(_tmp_copy())
    app = _FakeApp([book])
    monkeypatch.setattr(wq, "_et_pids", lambda: [])
    rep = wq.quiesce_test_copies(dispatch=_dispatcher(app))
    assert book.closed == [False], "残留测试副本必须以 SaveChanges=False 关闭"
    assert rep["closed"]


def test_user_workbook_outside_temp_is_never_closed(monkeypatch) -> None:
    """**不在临时目录**的工作簿 ⇒ 绝不被关（用户自己的文档，数据安全红线）。"""
    user = _FakeBook(r"D:\用户项目\我的汇总表.xlsm")
    app = _FakeApp([user])
    monkeypatch.setattr(wq, "_et_pids", lambda: [])
    wq.quiesce_test_copies(dispatch=_dispatcher(app))
    assert user.closed == [], "用户自己的工作簿绝不能被关（未保存即丢失）"
    assert app.quit_calls == 0, "实例非空时退出 = 误关用户文档"


def test_test_copies_quit_only_after_instance_becomes_empty(monkeypatch) -> None:
    """清完副本后实例为空 ⇒ **Quit**（否则 et.exe 不退 ⇒ 下一套仍会撞名）。"""
    book = _FakeBook(_tmp_copy())
    app = _FakeApp([book])
    monkeypatch.setattr(wq, "_et_pids", lambda: [])
    rep = wq.quiesce_test_copies(dispatch=_dispatcher(app))
    assert app.quit_calls == 1
    assert rep["quit"] is True


def test_main_entry_quiesces_around_each_e2e_suite(monkeypatch) -> None:
    """**接线守卫**：主入口必须在每个真机套件的**前后**各清一次残留。

    ⚠ 行为级：直接跑 ``_run_suites`` 并记录调用次序 ⇒ 读源码找字面量是 ADR-6
    明令禁止的写法（那样会骗过"注释里写了就算接上了"）。
    """
    import run_all_tests as rat

    calls = []

    def _fake_run_one(name, script, timeout):
        calls.append(("run", name))
        return True, "1 passed", "PASS"

    def _fake_quiesce(phase):
        calls.append(("quiesce", phase))
        return {"closed": [], "ok": True}

    monkeypatch.setattr(rat, "run_one", _fake_run_one)
    monkeypatch.setattr(rat, "_quiesce_test_copies", _fake_quiesce)
    monkeypatch.setattr(rat, "_e2e_fixture_snapshot", lambda: {})

    rat._run_suites([("E2E 假套件", "verify_fake.py", 60)], {"E2E 假套件"})

    assert calls == [("quiesce", "前"), ("run", "E2E 假套件"), ("quiesce", "后")], (
        "真机套件必须**前后**各清一次测试副本残留（F4 治根因）：%r" % (calls,))


def test_main_entry_does_not_quiesce_for_pure_cpu_suites(monkeypatch) -> None:
    """**纯 CPU 套件不得**触发 WPS 静默化（无谓地动用户的 WPS 实例）。"""
    import run_all_tests as rat

    calls = []

    monkeypatch.setattr(rat, "run_one",
                        lambda n, s, t: (calls.append(("run", n)), (True, "", "PASS"))[1])
    monkeypatch.setattr(rat, "_quiesce_test_copies",
                        lambda p: calls.append(("quiesce", p)) or {"closed": [], "ok": True})
    monkeypatch.setattr(rat, "_e2e_fixture_snapshot", lambda: {})

    rat._run_suites([("纯 CPU 套件", "test_fake.py", 60)], {"E2E 别的套件"})

    assert calls == [("run", "纯 CPU 套件")], (
        "非真机套件不得触发 WPS 静默化：%r" % (calls,))


# --------------------------------------------------------------------------- #
# 子进程入口（`run_all_tests.run_one()` 以子进程跑本脚本并取退出码）
# ⚠ 缺这段 = 主套件里本套件**零输出** ⇒ 被判 EMPTY（红）——
#   本项目已因此栽过多次（2026-10-20 当天就栽了两回），新增套件必须带。
# --------------------------------------------------------------------------- #
if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))
