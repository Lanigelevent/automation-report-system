"""自动更新的**暂存记录层**（C-8 · §168 从 ``updates_download.py`` 拆出）。

为什么拆（不是"文件太长"）
--------------------------
「这条暂存记录还作不作数」这个判断，原先在**三个地方各写一遍**：读（界面回显）、
确认（置 ``installOnExit``）、退出（装机前自愈）。三处的**比较**逐字相同，而本仓的
头号禁忌就是「同一语义两处实现」—— 更要紧的是这三处对「版本号读不出来」的答案
**本来就不同**， duplication 让这种差异看起来像手滑而不是设计：

| 调用点 | 版本读不出来时 | 为什么这样才对 |
|---|---|---|
| 读（:func:`updates_download.pending_state`） | 照实暴露记录，让用户自己取消 | 读路径不猜，也不许把「读坏了」伪装成「没有暂存」 |
| 确认（:func:`updates_download.confirm_install_on_exit`） | **原样抛** ``UpdateError``（400） | 这是道 fail-closed 闸门：绝不为一个连版本都读不出的包写「退出时安装」 |
| 退出（:func:`updates_download.apply_pending_at_exit`） | 当作不作数之外的情形，交给后面的双验 | 退出路径**永不抛异常**，双验本来也会拦住它 |

⇒ 本层把**比较**收成唯一一处 :func:`staleness_of`（返回三态，不吞也不擅自抛），
把**策略**留在调用点（:func:`staleness_of` 只有一个开关 ``raise_on_unparsable``）。
拆分本身**零行为变化**：三处对异常/返回值的处理与拆分前逐字等价，由契约用例钉着。

这一层还独占 ``pending.json`` 的物理形态
--------------------------------------
读（损坏 ⇒ ``{"broken": True}``，不当成「没有」）、原子写（临时件 + ``os.replace``
⇒ 永不出半截 JSON）、暂存目录与标记路径、文件名合法性、撤销（先删标记再删包）。
``updates_download.py`` 只留下载/双验/装机这几件重事，并**同名再导出**本层的公开名
⇒ ``app/api/update.py``、``web/desktop_shell.py`` 与两侧测试**零改动**。
"""
from __future__ import annotations

import contextlib
import json
import os
import threading
from enum import Enum
from pathlib import Path
from typing import Any

from . import config
from .updates import ENV_DIR, UpdateError, is_newer

#: 暂存标记的文件名（与拆分前同一个字面量；只在本层拼路径用）。
PENDING_NAME = "pending.json"


class Staleness(Enum):
    """一条暂存记录相对于**当前运行版本**的状态（三态，缺一个就会被迫"猜"）。"""

    CURRENT = "current"
    #: 暂存版本比当前新 ⇒ 记录作数，可以继续确认/安装。
    SUPERSEDED = "superseded"
    #: 不新于当前 ⇒ 多半是「安装器换完 exe 但把本进程强杀了」留下的旧标记 ⇒ 该自愈清掉。
    UNPARSABLE = "unparsable"
    #: 版本号本身读不出来 ⇒ **不猜**，由调用点决定是抛还是继续（见模块 docstring 那张表）。


def staleness_of(data: dict[str, Any], current: str,
               *, raise_on_unparsable: bool = False) -> Staleness:
    """「这条暂存记录还作不作数」的**唯一**实现（读 / 确认 / 退出三处共用）。

    :param current: **当前运行版本**，由调用方交出。不在这层里自己取
        ``current_version()`` —— 那会把「谁在运行」这件事的**注入点**从调用侧搬走：
        §168 拆分第一版就是这么让三条既有契约用例（它们靠给 ``updates_download.current_version``
        打桩来模拟「安装器已装好、本进程被强杀」）同时变红的。层的输入本来就该包含它，
        这样桩仍然打在调用侧，生产路径一个字节没变。
    :param raise_on_unparsable: 版本号读不出来时怎么办。``True`` ⇒ 把
        :func:`updates.is_newer` 抛出的那个 :class:`UpdateError` **原样**抛给调用方
        （确认侧要的就是这个：不换了措辞、也不改了错误码）；``False`` ⇒ 返回
        :attr:`Staleness.UNPARSABLE`，由调用点自己决定后续（读侧照实暴露、退出侧交给双验）。

        ⚠ 这个开关不是"灵活"，是**如实保留三处原本就不同的策略**；哪天要统一它们，
        那是一次行为变更，得改契约用例并写明理由（T13），不能顺手改这里。
    """
    try:
        newer = is_newer(str(data.get("version") or ""), current)
    except UpdateError:
        if raise_on_unparsable:
            raise
        return Staleness.UNPARSABLE
    return Staleness.CURRENT if newer else Staleness.SUPERSEDED


def updates_dir() -> Path:
    """暂存目录（``MONITOR_UPDATE_DIR`` 可覆盖；默认 ``<数据目录>/updates``）。

    每次调用都现读环境变量 —— 测试就是靠 ``setenv`` 把它指到临时目录（不是 patch 模块常量）。
    """
    raw = os.environ.get(ENV_DIR, "").strip()
    base = Path(raw) if raw else (config.DATA_DIR / "updates")
    base.mkdir(parents=True, exist_ok=True)
    return base


def marker_path() -> Path:
    """暂存标记 ``pending.json`` 的路径。"""
    return updates_dir() / PENDING_NAME


def read_pending() -> dict[str, Any] | None:
    """读暂存标记；不存在返回 ``None``，**损坏返回 ``{"broken": True, ...}``**。

    损坏不能当成「没有」：前者要提示用户清理，后者是正常空态。
    """
    path = marker_path()
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except OSError as exc:
        return {"broken": True, "reason": "读取暂存记录失败：%s" % exc}
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        return {"broken": True, "reason": "暂存记录不是合法 JSON：%s" % exc}
    if not isinstance(data, dict):
        return {"broken": True, "reason": "暂存记录不是 JSON 对象"}
    return data


_WRITE_LOCK = threading.Lock()


def write_pending(data: dict[str, Any]) -> None:
    """原子写暂存标记（**唯一临时名** + 锁 + ``os.replace``），杜绝半截 JSON/并发互踩。

    ⚠ ``allow_nan=False`` 是硬要求（AGENTS 安全段：写盘一律不许 ``NaN/Infinity`` 落库）；
    装不进 JSON 的类型在这里就地抛，不留一条"看着写成功了"的记录。
    ⚠ 【2026-12-25 审查轮】临时名带 pid+线程 ident 并串行化写：固定 ``pending.json.tmp``
    在并发下载/确认写时会互相截断（与 store 事件分片的 P2-a 同族）。
    """
    directory = updates_dir()
    text = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False)
    tmp = directory / ("%s.%d.%d.tmp" % (PENDING_NAME, os.getpid(), threading.get_ident()))
    with _WRITE_LOCK:
        try:
            tmp.write_text(text, encoding="utf-8")
            os.replace(tmp, directory / PENDING_NAME)
        except BaseException:
            with contextlib.suppress(OSError):
                tmp.unlink()
            raise


def safe_installer_name(name: Any) -> str:
    """只接受**纯文件名**（暂存记录由本层写，此处仍防路径成分）。"""
    text = str(name or "").strip()
    if not text or Path(text).name != text or text in (".", ".."):
        raise UpdateError("暂存记录里的安装包文件名非法：%r" % text, 409)
    return text


def installer_path(data: dict[str, Any]) -> Path:
    """记录里的安装包文件名 ⇒ 暂存目录下的实际路径。"""
    return updates_dir() / safe_installer_name(data.get("installer"))


def clear_staged(expected: dict[str, Any] | None = None) -> dict[str, Any]:
    """撤销暂存：**先删标记**（防止崩溃后仍指向已删文件），再删安装包。

    返回 ``{"cleared": 原来有没有标记}`` —— ``cleared=False`` 是「本来就没东西可清」，
    不是失败（界面对两者给的话不一样，别在这里合并）。

    ``expected``：读时自愈场景传入"当时判定过期的那条记录"。盘上记录若已被并发下载
    换成新的一条（version/installer 不同）⇒ 不删（防把刚写入的新暂存删掉）。
    """
    data = read_pending()
    if expected is not None:
        if not isinstance(data, dict):
            return {"cleared": False}
        if data.get("broken"):
            return {"cleared": False}
        if (data.get("version"), data.get("installer")) != (
                expected.get("version"), expected.get("installer")):
            return {"cleared": False}
    marker = marker_path()
    existed = marker.is_file()
    with contextlib.suppress(OSError):
        marker.unlink()
    if data and not data.get("broken"):
        with contextlib.suppress(UpdateError, OSError):
            installer_path(data).unlink()
    return {"cleared": existed}


__all__ = [
    "PENDING_NAME",
    "Staleness",
    "clear_staged",
    "installer_path",
    "marker_path",
    "read_pending",
    "safe_installer_name",
    "staleness_of",
    "updates_dir",
    "write_pending",
]
