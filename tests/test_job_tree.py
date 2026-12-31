# -*- coding: utf-8 -*-
"""M1-a 路径1 `wps/job_tree.py` 单测（§381）。

为什么有这个文件
----------------
§375 落地 job_tree 时只靠 `--selftest`（命令行自检）与 `test_com_guard` 的两条间接用例，
**pytest 侧增量覆盖率只有 17.82%（< 90% 阈值）** ⇒ CI `gate-test` 判红（§380 查 CI 时发现）。
自检不算 pytest 覆盖：它跑在 `__main__` 路径上，CI 的增量覆盖率只认 pytest 收集到的行。

本文件用**假 win32 三件套**覆盖：CSV/PS 解析、双来源交叉核对（fail-closed 四条分支）、
flag 真值表、kill 链（建 Job → 逐 assign → 核成员 → 关句柄）。**全程不碰真 WPS / 不 kill 任何进程**。

运行： py -3 -m pytest tests/test_job_tree.py
"""
from __future__ import annotations

import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for _p in (_ROOT, os.path.join(_ROOT, "src"), _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import pytest  # noqa: E402

import monitor_tool.wps.job_tree as jt  # noqa: E402

_TL = (
    "wps.exe,\"1234\",Console\n"
    "et.exe,\"5678\",Console\n"
    "EXCEL.EXE,\"9012\",Console\n"
    "notwps.exe,\"3456\",Console\n"
    "wps.exe.bak,\"7890\",Console\n"
)


def test_parse_tasklist_exact_pid_no_substring():
    """PID 取第 2 列整数；映像名小写；坏行跳过。"""
    rows = jt._parse_tasklist(_TL)
    assert rows == {1234: "wps.exe", 5678: "et.exe", 9012: "excel.exe",
                    3456: "notwps.exe", 7890: "wps.exe.bak"}
    # 坏行（PID 非整数 / 列不足）不许抛，直接跳过
    assert jt._parse_tasklist('bad,"x",Console\n\nonlyone\n') == {}
    assert jt._parse_tasklist("") == {}


def test_parse_ps_names_lowercases_and_drops_blank():
    assert jt._parse_ps_names("WPS\net\n\n  excel  \n") == {"wps", "et", "excel"}
    assert jt._parse_ps_names("") == set()


def test_enumerate_hits_only_whitelist():
    """白名单内且 PS 一致才命中；Excel / 形近名绝不进 kill 名单。"""
    got, why = jt.enumerate_wps_pids(tasklist=lambda: _TL,
                                     ps_list=lambda: "wps\net\nexcel\nnotwps\nwps.exe.bak\n")
    assert sorted(got) == [1234, 5678]
    assert "枚举到 2 个" in why


def test_enumerate_fail_closed_on_ps_mismatch():
    """两来源不一致 ⇒ 空列表 + 点名（枚举错位保护）。"""
    got, why = jt.enumerate_wps_pids(tasklist=lambda: _TL, ps_list=lambda: "et\n")
    assert got == []
    assert "两来源不一致" in why


def test_enumerate_fail_closed_on_tasklist_error():
    def boom() -> str:
        raise OSError("tasklist 挂了")

    got, why = jt.enumerate_wps_pids(tasklist=boom, ps_list=lambda: "wps\net\n")
    assert got == []
    assert "tasklist 失败" in why


def test_enumerate_fail_closed_on_empty_ps():
    got, why = jt.enumerate_wps_pids(tasklist=lambda: _TL, ps_list=lambda: "")
    assert got == []
    assert "交叉核对不可用" in why


def test_enumerate_no_wps_processes():
    got, why = jt.enumerate_wps_pids(tasklist=lambda: 'chrome.exe,"11",Console\n',
                                     ps_list=lambda: "chrome\n")
    assert got == []
    assert "无 WPS 家族进程" in why


def test_job_enabled_truth_table(monkeypatch):
    monkeypatch.delenv(jt.FLAG_ENV, raising=False)
    assert jt.job_enabled() is False
    monkeypatch.setenv(jt.FLAG_ENV, "0")
    assert jt.job_enabled() is False
    monkeypatch.setenv(jt.FLAG_ENV, "1")
    assert jt.job_enabled() is True


def test_default_probes_use_absolute_system32_paths(monkeypatch):
    """SEC-03：默认探针走 System32 绝对路径（防当前目录同名 exe 劫持 PATH 搜索）。"""
    seen: list[list[str]] = []

    class CP:
        stdout = ""

    def fake_run(cmd, **_kwargs):
        seen.append(list(cmd))
        return CP()

    monkeypatch.setattr(jt.subprocess, "run", fake_run)
    jt._default_tasklist()
    jt._default_ps_list()
    assert len(seen) == 2
    for cmd in seen:
        exe = cmd[0]
        assert os.path.isabs(exe), exe
        assert "system32" in exe.lower(), exe
        assert exe.lower().endswith(("tasklist.exe", "powershell.exe")), exe
        assert os.path.isfile(exe), "路径必须真实存在：%r" % exe


def test_kill_wps_tree_noop_when_flag_off(monkeypatch):
    monkeypatch.delenv(jt.FLAG_ENV, raising=False)
    did, why = jt.kill_wps_tree(tasklist=lambda: _TL, ps_list=lambda: "wps\net\n")
    assert did is False
    assert "未启用" in why


def test_kill_wps_tree_noop_when_no_target(monkeypatch):
    monkeypatch.setenv(jt.FLAG_ENV, "1")
    did, why = jt.kill_wps_tree(tasklist=lambda: "", ps_list=lambda: "wps\n")
    assert did is False
    assert did is False and why


def test_kill_wps_tree_noop_when_not_windows(monkeypatch):
    """非 Windows / 缺 win32job ⇒ 显式不 kill（不冒充成功）。"""
    monkeypatch.setenv(jt.FLAG_ENV, "1")
    monkeypatch.setattr(jt, "_win", lambda: None)
    did, why = jt.kill_wps_tree(tasklist=lambda: _TL, ps_list=lambda: "wps\net\n")
    assert did is False
    assert "win32job 不可用" in why


class _FakeJobApi:
    """假 win32job：记 Job 成员，验证『建 Job → 逐 assign → 核成员 → 关句柄』链路。"""

    JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 8192
    JobObjectExtendedLimitInformation = 9
    JobObjectBasicProcessIdList = 3

    def __init__(self) -> None:
        self.members: list[int] = []
        self.closed = 0
        self.assigned: list[int] = []

    def CreateJobObject(self, _attrs, _name):  # noqa: N802 - 模拟 Win32 名
        return "job-h"

    def QueryInformationJobObject(self, _h, cls):  # noqa: N802
        if cls == self.JobObjectExtendedLimitInformation:
            return {"BasicLimitInformation": {"LimitFlags": 0}}
        return tuple(self.members)

    def SetInformationJobObject(self, _h, _cls, _info):  # noqa: N802
        return None

    def AssignProcessToJobObject(self, _h, hp):  # noqa: N802
        self.members.append(hp)
        self.assigned.append(hp)


class _FakeWin32Api:
    def __init__(self) -> None:
        self.closed = 0

    def OpenProcess(self, _access, _inherit, pid):  # noqa: N802
        return pid

    def CloseHandle(self, _h):  # noqa: N802
        self.closed += 1


class _FakeWin32Con:
    PROCESS_TERMINATE = 1
    PROCESS_SET_QUOTA = 2


def test_kill_wps_tree_success_path(monkeypatch):
    """flag 开 + 有目标 + 假 win32 ⇒ assign 全部 PID、核成员一致后关句柄，返回 True。"""
    monkeypatch.setenv(jt.FLAG_ENV, "1")
    api, job, con = _FakeWin32Api(), _FakeJobApi(), _FakeWin32Con()
    monkeypatch.setattr(jt, "_win", lambda: (api, con, job))
    notes: list[str] = []
    did, why = jt.kill_wps_tree(on_kill=notes.append,
                                tasklist=lambda: _TL,
                                ps_list=lambda: "wps\net\n")
    assert did is True
    assert sorted(job.assigned) == [1234, 5678]
    assert api.closed >= 1, "关句柄必须发生（KILL_ON_JOB_CLOSE 的触发点）"
    assert any("将 kill" in n for n in notes), "on_kill 落盘通道没被调用"


def test_kill_wps_tree_aborts_when_members_mismatch(monkeypatch):
    """Job 成员 ≠ 已 assign ⇒ 归属不一致 ⇒ 放弃 kill（不关句柄）。"""
    monkeypatch.setenv(jt.FLAG_ENV, "1")
    api, job, con = _FakeWin32Api(), _FakeJobApi(), _FakeWin32Con()

    def _bad_query(_h, cls):
        if cls == job.JobObjectExtendedLimitInformation:
            return {"BasicLimitInformation": {"LimitFlags": 0}}
        return (999,)          # 成员列表对不上
    job.QueryInformationJobObject = _bad_query  # type: ignore[assignment]
    monkeypatch.setattr(jt, "_win", lambda: (api, con, job))
    did, why = jt.kill_wps_tree(tasklist=lambda: _TL, ps_list=lambda: "wps\net\n")
    assert did is False
    assert "归属不一致" in why


def test_kill_wps_tree_assign_fail_all(monkeypatch):
    """每个进程都 assign 失败 ⇒ 一个都没进 Job ⇒ 未 kill。"""
    monkeypatch.setenv(jt.FLAG_ENV, "1")
    api, job, con = _FakeWin32Api(), _FakeJobApi(), _FakeWin32Con()

    def _boom(_h, _hp):
        raise RuntimeError("assign 失败")
    job.AssignProcessToJobObject = _boom  # type: ignore[assignment]
    monkeypatch.setattr(jt, "_win", lambda: (api, con, job))
    did, why = jt.kill_wps_tree(tasklist=lambda: _TL, ps_list=lambda: "wps\net\n")
    assert did is False
    assert "一个都 assign 失败" in why or "未 kill" in why


def test_selftest_is_clean():
    """自检本身必须是绿的（它也是本模块的判别力汇总入口）。"""
    assert jt.selftest() == []


def test_whitelist_matches_registry():
    """白名单与 wps_registry 同源（registry 用 `_WPS_FEATURES["WPS_IMAGE_NAMES"]` 后 del，
    模块属性取不到 ⇒ 从源码解析，与 job_tree.selftest 的做法一致）。"""
    import re as _re
    from pathlib import Path

    src = (Path(jt.__file__).with_name("wps_registry.py")).read_text(encoding="utf-8")
    m = _re.search(r'"WPS_IMAGE_NAMES": \(([^)]*)\)', src)
    assert m, "wps_registry 里找不到 WPS_IMAGE_NAMES 定义"
    listed = set(_re.findall(r'"([^"]+\.exe)"', m.group(1)))
    assert jt.jt_names() == listed


def test_main_returns_zero():
    assert jt.main() == 0


# ---------------------------------------------------------------------------
# 5. 判据补齐（§466）：真实 tasklist 形态 / 句柄收尾 / 自检自身的判别力
#
# 这一批对应变异里"存活"的 7 个：它们的共同点是**只在真实数据形态或异常路径上分叉**，
# 合成样本（3 列行、全成功路径）看着全绿。
# ---------------------------------------------------------------------------
def test_parse_tasklist_accepts_two_column_rows():
    """只有「镜像名,PID」两列的行也是合法数据。

    ⚠ `len(row) < 2` 写成 `<= 2` ⇒ 恰好两列的行被**整行丢掉**。真机依据：
      不同本地化/开关下 `tasklist /FO CSV` 的输出列数并不固定；丢行意味着
      「明明有 WPS 却枚举到 0 个」⇒ 该清场时不清场，残留进程继续占着模板。
    """
    assert jt._parse_tasklist('wps.exe,"1234"\n') == {1234: "wps.exe"}


def test_win_returns_none_on_non_windows(monkeypatch):
    """非 Windows 必须直接返回 None（调用方据此 no-op），不许去 import win32。

    ⚠ `os.name != "nt"` 写成 `==` ⇒ **在 Windows 上反而返回 None**（整个进程树
      清场失效，连测试都看不出来，因为假对象绕过了 `_win()`）；
      而非 Windows 上会带着"导入失败"继续往下走，报错指向无关方向。
    """
    monkeypatch.setattr(jt.os, "name", "posix")
    assert jt._win() is None


def test_kill_path_closes_every_process_handle(monkeypatch):
    """每个进程句柄都要关（不是只关 Job 句柄）。

    ⚠ `if hp is not None: CloseHandle(hp)` 写成 `is None` ⇒ **一个进程句柄都不关**。
      KILL_ON_JOB_CLOSE 只保证 Job 内的进程被杀，进程句柄泄漏与它无关 ——
      泄漏的是本进程的内核句柄数，长跑（逐轮刷新）时会累积到打不开新进程。
    """
    monkeypatch.setenv(jt.FLAG_ENV, "1")
    api, job, con = _FakeWin32Api(), _FakeJobApi(), _FakeWin32Con()
    monkeypatch.setattr(jt, "_win", lambda: (api, con, job))
    did, _why = jt.kill_wps_tree(tasklist=lambda: _TL, ps_list=lambda: "wps\net\n")
    assert did is True
    assert api.closed >= 3, "2 个进程句柄 + 1 个 Job 句柄都要关（实际 %d）" % api.closed


def test_abort_path_still_closes_job_handle(monkeypatch):
    """放弃 kill 时也必须关 Job 句柄（异常路径同样收尾）。

    ⚠ finally 里 `if job_h is not None` 写成 `is None` ⇒ 放弃分支**漏关 Job 句柄**。
      该分支恰恰是"归属核不上、不敢杀"的那条 —— 越是不敢动的时候，越不能留句柄。
    """
    monkeypatch.setenv(jt.FLAG_ENV, "1")
    api, job, con = _FakeWin32Api(), _FakeJobApi(), _FakeWin32Con()

    def _bad_query(_h, cls):
        if cls == job.JobObjectExtendedLimitInformation:
            return {"BasicLimitInformation": {"LimitFlags": 0}}
        return (999,)
    job.QueryInformationJobObject = _bad_query  # type: ignore[assignment]
    monkeypatch.setattr(jt, "_win", lambda: (api, con, job))
    did, _why = jt.kill_wps_tree(tasklist=lambda: _TL, ps_list=lambda: "wps\net\n")
    assert did is False
    assert api.closed >= 3, "2 个进程句柄 + 1 个 Job 句柄都要关（实际 %d）" % api.closed


def test_selftest_flags_degenerate_real_tasklist(monkeypatch):
    """自检的**活体判据**：真实 tasklist 只有 2 行时必须报异常；10 行时必须放行。

    ⚠ `len(real_rows) < 10 or len(set(...)) != len(...)`：
      · `<` 写成 `<=` ⇒ **恰好 10 行**被误报（真机常见行数就在 10 附近 ⇒ 自检噪声）；
      · `or` 写成 `and` ⇒ 两条件必须同时成立才报 ⇒「只解析出 2 行」这种
        最典型的退化（tasklist 输出格式变了）**永远不会被报出来**，自检变成一句空话。
    """
    few = 'a.exe,"1"\nb.exe,"2"\n'
    monkeypatch.setattr(jt, "_default_tasklist", lambda: few)
    assert any("真实 tasklist" in p for p in jt.selftest()), "退化样本必须被自检点名"

    ten = "".join('p%d.exe,"%d"\n' % (i, i) for i in range(1, 11))
    monkeypatch.setattr(jt, "_default_tasklist", lambda: ten)
    assert not any("真实 tasklist" in p for p in jt.selftest()), "10 行是合法形态"


def test_selftest_flags_whitelist_drift(monkeypatch):
    """白名单与 registry 漂移必须被自检点名（`or` 写成 `and` 会让它永远不报）。"""
    monkeypatch.setattr(jt, "jt_names", lambda: {"not-wps.exe"})
    assert any("白名单" in p for p in jt.selftest())


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))


def test_system32_exe_prefers_systemroot_when_windir_absent(monkeypatch):
    """SEC-03：SystemRoot 存在而 WINDIR 缺失时仍取 SystemRoot（or 链两臂都成立）。"""
    monkeypatch.setenv("SystemRoot", r"D:\FakeWin")
    monkeypatch.delenv("WINDIR", raising=False)
    assert jt._system32_exe("tasklist.exe").lower() == r"d:\fakewin\system32\tasklist.exe"
