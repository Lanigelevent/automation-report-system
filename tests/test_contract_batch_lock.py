# -*- coding: utf-8 -*-
"""§154 · 契约批次互斥锁的判据（陷阱清单 **B-n14** 的处置）。

案情（2026-10-31 实测）：`dev.py contract` 后台一批在飞时前台再起一批 ⇒ 两批共用同一
``--basetemp`` 与同一套读写临时目录的夹具 ⇒ 后起那次报 **354 errors / 378 passed**，
成片 ``ERROR`` 的签名是"环境自撞"，**却长得像产品回归** —— 排查一次要重跑两遍 + 比对日志。
真机批次早就有互斥锁（``tests/_batch_lock.py``），契约套件没有；本轮补上。

判据分两组，缺一组就是假绿
--------------------------
① **会拒**：锁被占时 ``cmd_contract`` 必须 **rc=2**（显式 SKIP，**不是**通过、也不是失败）
   且**绝不进入真跑路径**（真跑一次 ≈ 95 s，误进既慢又危险）；
② **会放**：锁没被占时必须**照常进入**真跑路径 ⇒ 这条是防"恒真"的：只测"会拒"的话，
   把 ``cmd_contract`` 改成"永远返回 2"也能全绿。

⚠ 为什么把锁路径改到 ``tmp_path``：这些用例**不能**去抢真实的
``logs/.contract_batch.lock`` —— 那会和"此刻真有一个契约批次在跑"互相干扰，
变成"看机器上有没有别的进程"的**非确定**判据。真实路径由另一条用例单独钉（见
:meth:`test_default_lock_lives_in_logs_untracked`）。
"""
from __future__ import annotations

import os
import subprocess
import sys
import textwrap

import pytest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (os.path.join(_ROOT, "tools"), os.path.join(_ROOT, "tests")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import dev as dev_mod  # noqa: E402  被检对象：统一入口 tools/dev.py


def _point_lock_at(monkeypatch: pytest.MonkeyPatch, tmp_path) -> str:
    """把契约锁路径改到本用例私有目录，并返回该路径。"""
    path = str(tmp_path / "contract.lock")
    monkeypatch.setattr(dev_mod, "CONTRACT_LOCK_REL", path)
    return path


class _Args:
    """``cmd_contract`` 的参数占位（它现在不读 args，但签名要求传一个）。"""


def test_second_acquire_refuses_in_process(tmp_path, monkeypatch) -> None:
    """同一进程内第二把句柄也必须被拒 —— 证明锁真的挂在 OS 句柄上，不是"自己记了个布尔"。"""
    path = _point_lock_at(monkeypatch, tmp_path)
    first, why = dev_mod._acquire_contract_lock()
    assert first is not None, "第一次抢锁应当成功，却没抢到：%s" % why
    try:
        second, why2 = dev_mod._acquire_contract_lock()
        assert second is None, "锁已被占用，第二次却抢到了 ⇒ 互斥是假的"
        assert path in why2, "拒绝理由里必须带上锁文件路径（否则运维无从下手）"
    finally:
        first.release()


def test_release_allows_next_acquirer(tmp_path, monkeypatch) -> None:
    """释放后必须能再抢到 —— 否则"崩了就永久锁死"会回来（文件锁的价值正在这条）。"""
    _point_lock_at(monkeypatch, tmp_path)
    first, _ = dev_mod._acquire_contract_lock()
    assert first is not None
    first.release()
    second, why = dev_mod._acquire_contract_lock()
    assert second is not None, "释放后仍抢不到 ⇒ 锁没真的放掉：%s" % why
    second.release()


def test_cmd_contract_refuses_with_rc2_and_never_runs(tmp_path, monkeypatch) -> None:
    """锁被占 ⇒ rc=2（显式 SKIP）且**不进真跑路径**。"""
    _point_lock_at(monkeypatch, tmp_path)
    called: list[str] = []
    monkeypatch.setattr(dev_mod, "_contract_run_locked",
                        lambda: called.append("ran") or 0)
    holder, _ = dev_mod._acquire_contract_lock()
    assert holder is not None
    try:
        rc = dev_mod.cmd_contract(_Args())
        assert rc == 2, "抢不到锁应当 rc=2（显式跳过），实得 %r" % rc
        assert not called, "抢不到锁却仍然去跑契约了 ⇒ 互斥形同虚设"
    finally:
        holder.release()


def test_cmd_contract_runs_when_lock_is_free(tmp_path, monkeypatch) -> None:
    """判别力的**反向**：没人占锁时必须照常进入真跑路径（否则"永远返回 2"也能骗过上一条）。"""
    _point_lock_at(monkeypatch, tmp_path)
    monkeypatch.setattr(dev_mod, "_contract_run_locked", lambda: 7)
    assert dev_mod.cmd_contract(_Args()) == 7, "锁空闲时应当把真跑路径的退出码原样透出"


def test_lock_is_released_deterministically_on_raise(tmp_path, monkeypatch) -> None:
    """真跑路径抛异常时**必须由 `finally` 放锁**，不能靠 `__del__`/GC 兜底。

    ⚠ 这条是 §154 变异实证逼出来的：早先一版只测"异常之后还能不能再抢到锁"，
    把 `try/finally` 删掉**照样全绿** —— 因为 CPython 引用计数会立刻回收栈帧、
    触发 `BatchLock.__del__` 放锁。那是**实现细节在替我们兜底**，不是判据在起作用：
    引用成环、解释器退出、换实现（PyPy/带 cycles 的路径）都可能不立刻回收，
    于是"锁没放"会以"下一批永远抢不到"的形态出现。
    ⇒ 判据改成**可判定**的形态：异常已经抛出、但** traceback 还被我们攥着**
    （`cmd_contract` 的栈帧因此还活着、它引用的锁也还活着）的当口，
    新的一次抢锁**必须成功** —— 只有 `finally` 做得到，靠 GC 做不到。
    """
    _point_lock_at(monkeypatch, tmp_path)

    def boom() -> int:
        raise RuntimeError("模拟契约批次中途崩")

    monkeypatch.setattr(dev_mod, "_contract_run_locked", boom)
    with pytest.raises(RuntimeError) as excinfo:
        dev_mod.cmd_contract(_Args())
        pytest.fail("真跑路径的异常被吞了 ⇒ 后面的判定没有意义")
    assert excinfo.value is not None, "traceback 必须仍被攥着（否则本格退化成 GC 判定）"
    again, why = dev_mod._acquire_contract_lock()
    assert again is not None, (
        "栈帧还活着却抢不到锁 ⇒ 释放依赖 GC 触发 __del__，不是 finally：%s" % why)
    again.release()


def test_cross_process_refusal(tmp_path) -> None:
    """**跨进程**也要互斥：本仓踩的是两个会话各起一批，同进程内不互斥等于没锁。"""
    path = str(tmp_path / "xproc.lock")
    holder, why = dev_mod._acquire_contract_lock(path)
    assert holder is not None, why
    child = textwrap.dedent("""
        import os, sys
        sys.path.insert(0, os.path.join(%r, "tests"))
        import _batch_lock
        got = _batch_lock.try_acquire(%r)
        print("HELD" if got is not None else "REFUSED")
        if got is not None:
            got.release()
        """ % (_ROOT, path))
    try:
        out = subprocess.run([sys.executable, "-c", child], capture_output=True,
                             text=True, timeout=60)
        assert "REFUSED" in out.stdout, "子进程抢到了已被占用的锁 ⇒ 跨进程不互斥：%r" % out.stdout
    finally:
        holder.release()
    out2 = subprocess.run([sys.executable, "-c", child], capture_output=True,
                          text=True, timeout=60)
    assert "HELD" in out2.stdout, "父进程释放后子进程仍抢不到 ⇒ 锁没真的放掉"


def test_default_lock_lives_in_logs_untracked() -> None:
    """真实锁路径必须落在 ``logs/`` 下且**被 git 忽略** —— 锁文件进了版本库就等于
    把"谁在跑"变成要人工维护的状态，还会让 `git status` 变脏（本仓靠它判工作树干净）。"""
    rel = dev_mod.CONTRACT_LOCK_REL.replace("\\", "/")
    assert rel.startswith("logs/"), "锁文件不该落在会被 git 看见的位置：%s" % rel
    probe = subprocess.run(["git", "-C", _ROOT, "check-ignore", "--quiet", rel],
                           capture_output=True, text=True, timeout=60)
    assert probe.returncode == 0, "锁文件未被 git 忽略（rc=%d）⇒ 会污染工作树：%s" % (
        probe.returncode, rel)


# ---------------------------------------------------------------------------
# run_all_tests 的退出码契约垫片（删掉 = 本套件在门禁里静默失效：
# 入口是「子进程直接跑这个文件」，没有 __main__ 就零输出、退出 0 ⇒ 被记成 EMPTY）
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))
