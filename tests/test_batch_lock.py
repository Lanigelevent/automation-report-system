# -*- coding: utf-8 -*-
"""真机批次**互斥锁**（``tests/_batch_lock.py``）—— 行为守卫。

为什么需要这一层（2026-10-23 实测）
------------------------------------
同机**两个会话**并发跑 ``--with-e2e`` 批次 ⇒
① 抢 COM ⇒ ``RPC 服务器不可用``（-2147023174）；
② ⚠ **共用同一条残留清理层**（``run_all_tests.py::_quiesce_test_copies``
按「位于系统临时目录」判副本归属）⇒ **A 批次的清理会关掉 B 批次正开着的副本**
⇒ 两个批次**互相破坏**。

⇒ 现象（实测两轮）：**整批红、单跑绿**，且**失败的套件会「游走」**
（第一次挂 ``verify_rounds_spec``，第二次它过了改挂 ``verify_t1_dual_track``）。

⇒ 处置：真机批次**开跑前抢一把锁**，抢不到就**响亮拒绝**（退出码 2）。

判别力（每条都要能"打坏它必红"）
--------------------------------
  ① 没锁时**能**抢到
  ② 持锁时**第二个**抢锁**必须失败**（这是互斥的本体）
  ③ 释放后**能再抢到**（锁不是"一次性"的）
  ④ **释放是幂等的**（重复 release 不炸）
  ⑤ 锁文件**落在 logs/**（不入库 ⇒ 不会污染 git 状态）
  ⑥ **接线**：``run_all_tests._acquire_batch_lock`` 在锁被占时必须**抛异常**
     （≠ "不需要锁"那种 ``None`` ⇒ 调用方才分得清"被拒"与"不需要"）
  ⑦ **接线**：不带 ``--with-e2e`` 时**不抢锁**（主套件是纯 CPU ⇒ 不该被
     "有人在跑真机"挡住）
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

import _batch_lock as bl  # noqa: E402


@pytest.fixture()
def lock_file(tmp_path: Path) -> str:
    """一把**独立于仓库**的锁文件路径（测试不碰真的批次锁）。"""
    return str(tmp_path / "e2e.lock")


# --------------------------------------------------------------------------- #
# ① ③ ④ 锁的本体行为
# --------------------------------------------------------------------------- #
def test_lock_can_be_acquired_when_free(lock_file: str) -> None:
    """没锁时**必须能抢到**（否则互斥层会把**所有**真机批次都挡住）。"""
    lock = bl.BatchLock.acquire(lock_file)
    try:
        assert lock is not None
        assert os.path.exists(lock_file), "锁文件应被创建：%r" % lock_file
    finally:
        lock.release()


def test_second_acquire_is_refused_while_locked(lock_file: str) -> None:
    """⚠ **互斥的本体**：持锁时**第二个**抢锁**必须失败**。"""
    lock = bl.BatchLock.acquire(lock_file)
    try:
        with pytest.raises(bl.BatchLockError):
            bl.BatchLock.acquire(lock_file)
    finally:
        lock.release()


def test_lock_can_be_reacquired_after_release(lock_file: str) -> None:
    """释放后**能再抢到**（锁不是"一次性"的 ⇒ 上一个批次正常结束后不影响下一个）。"""
    first = bl.BatchLock.acquire(lock_file)
    first.release()
    second = bl.BatchLock.acquire(lock_file)
    try:
        assert second is not None
    finally:
        second.release()


def test_release_is_idempotent(lock_file: str) -> None:
    """**释放是幂等的**（``atexit`` + 显式释放会各调一次 ⇒ 不得炸）。"""
    lock = bl.BatchLock.acquire(lock_file)
    lock.release()
    lock.release()          # 第二次：不得抛
    # 幂等释放后**仍能再抢**（说明第一次释放真的把锁放掉了）
    again = bl.BatchLock.acquire(lock_file)
    try:
        assert again is not None
    finally:
        again.release()


def test_try_acquire_returns_none_when_busy(lock_file: str) -> None:
    """``try_acquire``：抢不到 ⇒ 返回 ``None``（**不抛**）⇒ 便于"有没有锁"的查询。"""
    lock = bl.BatchLock.acquire(lock_file)
    try:
        assert bl.try_acquire(lock_file) is None
    finally:
        lock.release()
    assert bl.try_acquire(lock_file) is not None


# --------------------------------------------------------------------------- #
# ② 锁文件的位置
# --------------------------------------------------------------------------- #
def test_lock_file_lives_under_logs_and_is_not_tracked() -> None:
    """锁文件必须落在 ``logs/`` ⇒ **不入库**（否则每次跑批都脏 git 状态）。"""
    p = bl.lock_path()
    assert os.path.basename(os.path.dirname(p)).lower() == "logs", \
        "锁文件必须放在 logs/ 下：%r" % p
    # gitignore 命中检查（读 .gitignore 文本，判它含 logs/ 规则）
    gi = _ROOT / ".gitignore"
    text = gi.read_text(encoding="utf-8") if gi.exists() else ""
    assert "logs/" in text, ".gitignore 必须忽略 logs/（锁文件不入库）"


# --------------------------------------------------------------------------- #
# ⑥ ⑦ 接线（run_all_tests 的行为）
# --------------------------------------------------------------------------- #
def test_runner_refuses_when_lock_is_taken(lock_file: str, monkeypatch) -> None:
    """接线：锁被占 ⇒ ``_acquire_batch_lock(True)`` **必须抛 BatchLockError**。

    ⚠ 必须是**异常**而不是 ``None``：``None`` 同时表示"不需要锁"
    （不带 ``--with-e2e``）⇒ 两种情况分不清 ⇒ 调用方会把"被拒"当成"没锁"。
    """
    import run_all_tests as rat

    monkeypatch.setattr(bl, "lock_path", lambda: lock_file)
    lock = bl.BatchLock.acquire(lock_file)
    try:
        with pytest.raises(rat.BatchLockError):
            rat._acquire_batch_lock(True)
    finally:
        lock.release()


def test_runner_does_not_lock_without_e2e(monkeypatch) -> None:
    """接线：**不带** ``--with-e2e`` 时**不抢锁**。

    主套件是纯 CPU、不碰 WPS ⇒ 不该被"有人在跑真机"挡住
    （否则一个真机批次会让所有开发者都跑不了主套件）。
    """
    import run_all_tests as rat

    def _boom(*_a, **_k):
        raise AssertionError("不带 --with-e2e 时**不得**抢锁")

    monkeypatch.setattr(bl.BatchLock, "acquire", staticmethod(_boom))
    assert rat._acquire_batch_lock(False) is None


# --------------------------------------------------------------------------- #
# 子进程入口（`run_all_tests.run_one()` 以子进程跑本脚本并取退出码）
# ⚠ 缺这段 = 主套件里本套件**零输出** ⇒ 被判 EMPTY（红）。
# --------------------------------------------------------------------------- #
if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))
