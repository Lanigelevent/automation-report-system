# -*- coding: utf-8 -*-
"""真机批次的**互斥锁**（同机并发跑批 ⇒ 互相破坏 ⇒ 失败会"游走"）。

为什么需要这一层（2026-10-23 实测）
------------------------------------
两个会话在**同一台机器**上同时跑 ``--with-e2e`` 批次 ⇒ 两个后果：

  ① **抢 COM**：两边都在同一个 WPS 实例上开簿 ⇒ ``RPC 服务器不可用``
     （-2147023174）⇒ 宏跑一半挂掉 ⇒ 判据红；
  ② ⚠ **共用同一条残留清理层**（``run_all_tests.py::_quiesce_test_copies``
     按「位于系统临时目录」判副本归属）⇒ **A 批次的清理会关掉 B 批次正开着
     的副本** ⇒ 两个批次**互相破坏**。

⇒ 现象（实测两次）：**整批红、单跑绿**，而且**失败的套件会"游走"**
（第一次挂 ``verify_rounds_spec``，第二次它过了改挂 ``verify_t1_dual_track``），
两个失败套件**单独复跑都 ALL PASS**。

怎么锁
------
用 **Windows 文件锁**（``msvcrt.locking``）而不是 PID 文件：

* 进程**崩溃/被杀**时，OS 会**自动释放**锁 ⇒ **不会留下"锁还在、人已死"的坑**
  （PID 文件恰好会留下这种坑 ⇒ 下一批永远抢不到锁 ⇒ 还得额外做"陈旧锁"判定）；
* 锁是**按句柄**的 ⇒ **同一进程内**两个句柄也互相排斥 ⇒ **可在单进程里测**
  （⇒ 守卫不必起子进程、不必真跑 WPS）。

⚠ **只在带 ``--with-e2e`` 时才抢锁**：主套件是**纯 CPU**、不碰 WPS ⇒
不该被"有人在跑真机"挡住（否则一个真机批次会让**所有**开发者都跑不了主套件）。
"""
from __future__ import annotations

import os
import sys
from typing import Any

try:                                    # Windows 专有
    import msvcrt                      # type: ignore[attr-defined]
except ImportError:                     # pragma: no cover - 非 Windows（本仓只在 Windows 跑）
    msvcrt = None                       # type: ignore[assignment]

#: 锁文件（**相对仓库根**）—— 放 ``logs/`` ⇒ 不入库（``logs/`` 在 .gitignore 里）。
LOCK_REL = os.path.join("logs", ".e2e_batch.lock")

#: 仓库根（本模块在 ``tests/`` 下 ⇒ 上一级就是）。
_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class BatchLockError(RuntimeError):
    """抢不到批次锁（= 已有一个真机批次在跑）。"""


def lock_path() -> str:
    """锁文件的绝对路径。"""
    return os.path.join(_ROOT, LOCK_REL)


def _open_lock_file(path: str) -> Any:
    """打开（或建）锁文件；确保**至少有 1 字节**可锁。"""
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    fh = open(path, "a+b")
    fh.seek(0, os.SEEK_END)
    if fh.tell() == 0:
        fh.write(b"\0")
        fh.flush()
    return fh


class BatchLock:
    """一把**已持有**的批次锁。

    用法::

        with BatchLock.acquire() as lock:   # 抢不到 ⇒ BatchLockError
            ...

    进程退出/崩溃时 **OS 自动释放** ⇒ 不会留下"锁还在、人已死"的坑。
    """

    def __init__(self, fh: Any, path: str) -> None:
        self._fh = fh
        self.path = path
        self._locked = True

    # -- 释放 ------------------------------------------------------------- #
    def release(self) -> None:
        """释放锁（**幂等**）；已释放则什么都不做。

        ⚠ **显式解锁不是必需的**：Windows 语义下 ``close()`` 会一并释放该句柄
        持有的全部锁（实测：删掉 ``LK_UNLCK`` 这一句，行为**完全不变**）。
        ⇒ 保留它是為了"释放动作显式可见"，不依赖 ``close`` 的副作用。
        ⇒ 但**真正决定"锁有没有放掉"的是 close**（见 :meth:`release` 的实现）。
        """
        if not self._locked:
            return
        self._locked = False
        try:
            self._fh.seek(0)
            msvcrt.locking(self._fh.fileno(), msvcrt.LK_UNLCK, 1)
        except Exception:  # noqa: BLE001 - 释放失败不得抛（进程退出也会兜底释放）
            pass
        finally:
            try:
                self._fh.close()
            except Exception:  # noqa: BLE001
                pass

    def __enter__(self) -> "BatchLock":
        return self

    def __exit__(self, *_exc: Any) -> None:
        self.release()

    def __del__(self) -> None:            # pragma: no cover - 解释器退出时的兜底
        try:
            self.release()
        except Exception:  # noqa: BLE001
            pass

    # -- 抢锁 ------------------------------------------------------------- #
    @classmethod
    def acquire(cls, path: str | None = None) -> "BatchLock":
        """抢批次锁；**抢不到** ⇒ 抛 :class:`BatchLockError`（不静默继续）。

        ⚠ **非阻塞**：抢不到**立刻**抛错（不等待）⇒ 调用方能给出"已有一个批次
        在跑，请等它结束"的**可执行**指引，而不是卡住不动。
        """
        if msvcrt is None:                # pragma: no cover - 非 Windows
            raise BatchLockError(
                "本平台没有 msvcrt（Windows 文件锁不可用）⇒ 无法保证批次互斥")
        p = path or lock_path()
        fh = _open_lock_file(p)
        try:
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            try:
                fh.close()
            except Exception:  # noqa: BLE001
                pass
            raise BatchLockError(
                "**已有一个真机批次在跑**（锁 %s 被占用）：%s\n"
                "真机批次会驱动同一个 WPS 实例、并共用同一条残留清理层 ⇒ "
                "并发跑会**互相破坏**（实测：整批红、单跑绿，失败套件还会「游走」）。\n"
                "处理办法：等那个批次跑完再重跑；或先确认本机没有别的 WPS 自动化在跑。"
                % (p, exc)) from exc
        return cls(fh, p)


def try_acquire(path: str | None = None) -> BatchLock | None:
    """抢锁；**抢不到** ⇒ 返回 ``None``（不抛错）。"""
    try:
        return BatchLock.acquire(path)
    except BatchLockError:
        return None


if __name__ == "__main__":              # pragma: no cover - 手工自检
    _lock = BatchLock.acquire()
    print("已抢到锁：%s" % _lock.path)
    print("再抢一次应当失败：", end=" ")
    try:
        BatchLock.acquire()
        print("**没失败 BAD**")
    except BatchLockError as exc:
        print("如期失败 OK（%s）" % str(exc).splitlines()[0])
    _lock.release()
    print("释放后再抢：", end=" ")
    _lock2 = BatchLock.acquire()
    print("成功 OK")
    _lock2.release()
    sys.exit(0)
