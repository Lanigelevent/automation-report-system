"""自动更新的**下载/暂存/安装侧**（W1-2 · F-1）。

生命周期（与界面一一对应）
--------------------------
1. ``download_and_stage``：流式下载 → 声明大小 → **SHA256** → **Authenticode
   签名 + 指纹** → 原子落成 ``updates/installer-<版本>.exe`` + ``pending.json``
   （``installOnExit=false``）。任何一步不过 ⇒ 删除临时件、**不暂存**。
2. ``confirm_install_on_exit``：界面显式确认后把 ``installOnExit`` 置真；**再验
   一遍**文件（暂存后可能被替换/损坏）。
3. ``apply_pending_at_exit``：桌面外壳正常关闭窗口后调用 —— 启动安装器**之前**
   第三次复核大小/SHA256/签名，任一不符 ⇒ 不装、把失败原因写回 ``pending.json``
   （下次界面可见），而不是留下一个会反复重试的标记。
4. 安装器必须带 ``/FORCECLOSEAPPLICATIONS``（2026-10-31 真机升级轮实测）：
   退出钩子是在**本进程还活着**时拉起安装器的，Inno 的 RestartManager 会看到
   自己占着目标 exe；``/SUPPRESSMSGBOXES`` 对「无法关闭占用程序」的默认选择是
   **Abort** ⇒ 安装器 50ms 内静默退出、什么都没装（真机日志原文：
   ``Defaulting to Abort for suppressed message box``）。加这个开关后安装器
   会强制结束占用者（正是我们自己的退出进程），随即正常替换文件；代价是
   「已交给安装器」的标记必须**先落盘再启动**（本进程随时可能被强行结束）。
5. ``cancel_staged``：删除标记与安装包（未启动安装前都可反悔）。
6. ``pending_state`` **读时自愈**：安装器换了 exe、但本进程被强杀 ⇒ 盘上留着
   「已下载」的旧标记。新版本第一次启动若照实回显，用户会看到一个已经装过的
   ``2026.10.31`` 还能再点「退出时安装」。故读取时版本已不新于当前 ⇒ 直接撤销
   暂存（真机升级轮实测：升级后界面仍显示旧暂存）。

拆出去的「暂存记录层」（C-8 · §168）
------------------------------------
``pending.json`` 的物理形态（读/原子写/路径/文件名合法性/撤销）与**「这条记录还作不作数」
这一条比较**都在 :mod:`app.updates_staging`；本模块按名字**再导出**它们，外部引用零改动。
之所以收成一处而不是留着三份：「暂存版本已过期」原先在**读 / 确认 / 退出**各写一遍
（= 本仓头号禁忌「同一语义两处实现」），而三处对「版本号读不出来」的处理**本来就应当不同**
（读侧照实暴露、确认侧原样抛 = fail-closed、退出侧交给双验）—— 重复会把这种**有意**的差异
磨成手滑。⇒ 现在比较只有一处（``staleness_of`` 返回三态），差异显式留在调用点。
拆分**零行为变化**，由 ``web/backend/tests/test_update.py`` 那批既有用例钉着（见 §168 的等价性证据）。

为什么「退出时」而不是「下载完立即装」
--------------------------------------
安装器会覆盖正在运行的程序目录（exe/依赖），运行中安装必然撞文件锁；退出时
安装是 Inno Setup 桌面程序的通行做法（``/SILENT /NORESTART``）。

安全边界（与 ``updates.py`` 的 S-4 口径配套）
---------------------------------------------
* 「是不是我们签的」只看**本地** ``MONITOR_UPDATE_SIGNER_THUMBPRINT``；
  ``pending.json`` 里记录的指纹只用于交叉核对，不构成信任来源；
* 所有校验失败一律 fail-closed：不启动安装器，原因落盘 + 界面可读；
* 不使用 ``shell=True``；安装器参数是固定列表（不含用户输入）。
"""
from __future__ import annotations

import contextlib
import hashlib
import os
import subprocess
import threading
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from .updates import (
    MAX_INSTALLER_BYTES,
    UpdateError,
    allowed_hosts,
    config_snapshot,
    current_version,
    is_newer,
)

# 「暂存记录层」的单源（C-8 · §168）。下面这些名字**原样再导出** ⇒ `api/update.py`、
# `web/desktop_shell.py` 与两侧测试零改动；`__all__` 里逐条列全 —— 既是不动契约的凭据，
# 也让 ruff 的 F401 知道这些"看起来没用"的导入是**故意**留的出口。
# ⚠ 不用 `import x as _x` 去保留旧的私有名：isort 会把带别名的导入逐条拆成独立语句（多 8 行），
#   而那些旧私有名**没有任何外部引用**（grep 过全仓）⇒ 少一层假私有更干净。
from .updates_staging import (
    Staleness,
    clear_staged,
    read_pending,
    safe_installer_name,
    staleness_of,
    updates_dir,
    write_pending,
)

#: 单次读取的块大小（1MB：既能让 SHA256 流式计算，又不把整个安装包读进内存）。
_CHUNK = 1024 * 1024
#: 下载的单次读超时（秒）。大文件按块推进，超时只针对「连续这么久没有任何数据」。
DOWNLOAD_TIMEOUT = 60.0
#: 签名读回超时（秒）。退出流程里 PowerShell 卡住不能把关闭挂死。
SIGNATURE_TIMEOUT = 60.0
#: 退出阶段复核签名的超时更短：用户已经关了窗口，体验上不能等一分钟。
EXIT_SIGNATURE_TIMEOUT = 20.0

#: 同一时刻只允许一个下载（本地单用户，双开/连点也只是状态冲突，不是并发需求）。
_LOCK = threading.Lock()


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def sha256_file(path: str | Path) -> str:
    """流式计算文件 SHA256（完整性判据；1MB 块，不整读进内存）。"""
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(_CHUNK), b""):
            h.update(chunk)
    return h.hexdigest()


def pending_state() -> dict[str, Any] | None:
    """给界面看的暂存状态（只暴露文件名与校验信息，不返回目录路径）。

    **读时自愈**：暂存版本不新于当前版本 ⇒ 撤销暂存并返回 ``None``。这是
    「安装器已装好、但本进程被它强杀」留下的状态（真机升级轮实测）；不回显
    是为了避免升级后的界面上还挂着一条可再次安装的旧记录。
    """
    data = read_pending()
    if data is None:
        return None
    if data.get("broken"):
        return {"broken": True, "reason": data.get("reason") or "暂存记录损坏",
                "installOnExit": False}
    # 比较走单源 `staleness_of`；本处的策略 = 版本号读不出来时**照实暴露**（不猜、
    # 也不把「读坏了」伪装成「没有暂存」），只有确认「已经装过」才自愈清掉。
    if staleness_of(data, current_version()) is Staleness.SUPERSEDED:
        cancel_staged(expected=data)
        _default_log("清理过期暂存：%s 不比当前 %s 新"
                     % (data.get("version"), current_version()))
        return None
    state = {
        "version": str(data.get("version") or ""),
        "file": str(data.get("installer") or ""),
        "size": data.get("size"),
        "sha256": str(data.get("sha256") or ""),
        "signerThumbprint": str(data.get("signerThumbprint") or ""),
        "signerSubject": str(data.get("signerSubject") or ""),
        "downloadedAt": str(data.get("downloadedAt") or ""),
        "installOnExit": bool(data.get("installOnExit")),
        "lastError": data.get("lastError"),
        "launchedAt": data.get("launchedAt"),
        "fileExists": False,
        "fileSize": None,
    }
    with contextlib.suppress(UpdateError):
        path = updates_dir() / safe_installer_name(data.get("installer"))
        if path.is_file():
            state["fileExists"] = True
            state["fileSize"] = path.stat().st_size
    return state


def _require_pending() -> dict[str, Any]:
    data = read_pending()
    if data is None:
        raise UpdateError("没有待安装的更新包（请先下载并校验）", 409)
    if data.get("broken"):
        raise UpdateError("暂存记录损坏：%s（请取消暂存后重新下载）"
                          % (data.get("reason") or "未知原因"), 409)
    return data


def _verify_signature(cfg: dict[str, Any], path: str | Path,
                      *, timeout: float = SIGNATURE_TIMEOUT) -> dict[str, Any]:
    """Authenticode 校验；不通过抛 :class:`UpdateError`（422）。"""
    from monitor_tool.utils import authenticode  # ADR-3-lazy: 读签名较重

    expected = str(cfg.get("signerThumbprint") or "")
    if not expected:
        raise UpdateError("未配置签名指纹（MONITOR_UPDATE_SIGNER_THUMBPRINT）："
                          "无法核对签名人，拒绝安装", 422)
    info = authenticode.read_signature(str(path), timeout=timeout)
    ok, reason = authenticode.evaluate_signature(info, expected)
    if not ok:
        raise UpdateError("安装包签名校验不通过：%s" % reason, 422)
    return info or {}


def _cleanup_installers(keep: Path | None = None) -> None:
    """删除旧的安装包与残留 ``.part``（只删本模块的命名，不碰别的文件）。"""
    for p in updates_dir().glob("installer-*.exe"):
        if keep is not None and p.name == keep.name:
            continue
        with contextlib.suppress(OSError):
            p.unlink()
    for p in updates_dir().glob("*.part"):
        with contextlib.suppress(OSError):
            p.unlink()


def download_and_stage(cfg: dict[str, Any], manifest: dict[str, Any]) -> dict[str, Any]:
    """下载 + 双验 + 暂存。返回 ``pending_state()``；任何校验失败都不留暂存件。"""
    if not cfg.get("installable"):
        raise UpdateError(cfg.get("reason") or "更新源未配置或缺少签名指纹", 400)
    latest = str(manifest.get("latest") or "")
    if not is_newer(latest, current_version()):
        raise UpdateError("当前版本 %s 已是清单最新（%s），无需下载"
                          % (current_version(), latest), 409)
    installer = manifest.get("installer") or {}
    if not _LOCK.acquire(blocking=False):
        raise UpdateError("已有更新正在下载，请稍候", 409)
    try:
        directory = updates_dir()
        final = directory / ("installer-%s.exe" % latest)
        part = directory / (final.name + ".part")
        declared_size = int(installer["size"])
        expected_sha = str(installer["sha256"])
        digest = hashlib.sha256()
        received = 0
        req = urllib.request.Request(
            str(installer["url"]),
            headers={"Accept": "application/octet-stream",
                     "User-Agent": "MonitorReportUpdater/1"},
        )
        from .netguard import open_guarded  # ADR-3-lazy: 仅下载时导入
        try:
            with open_guarded(req, timeout=DOWNLOAD_TIMEOUT,
                              allow_hosts=allowed_hosts(cfg)) as resp, \
                    open(part, "wb") as fh:
                while True:
                    chunk = resp.read(_CHUNK)
                    if not chunk:
                        break
                    received += len(chunk)
                    if received > MAX_INSTALLER_BYTES or received > declared_size:
                        raise UpdateError(
                            "安装包实际大小超过声明值（已收 %d / 声明 %d 字节）"
                            % (received, declared_size), 422)
                    digest.update(chunk)
                    fh.write(chunk)
                fh.flush()
                os.fsync(fh.fileno())
        except UpdateError:
            with contextlib.suppress(OSError):
                part.unlink()
            raise
        except Exception as exc:  # noqa: BLE001 — 下载阶段任何失败都归入「下载失败」
            with contextlib.suppress(OSError):
                part.unlink()
            raise UpdateError("下载安装包失败：%s: %s" % (type(exc).__name__, exc), 502) from exc

        if received != declared_size:
            with contextlib.suppress(OSError):
                part.unlink()
            raise UpdateError("安装包大小不符：声明 %d 字节，实际 %d 字节"
                              % (declared_size, received), 422)
        actual_sha = digest.hexdigest()
        if actual_sha != expected_sha:
            with contextlib.suppress(OSError):
                part.unlink()
            raise UpdateError("安装包 SHA256 不符：清单 %s，实际 %s"
                              % (expected_sha, actual_sha), 422)

        info = _verify_signature(cfg, part)   # 不过就抛，临时件由上层统一清
        os.replace(part, final)
        _cleanup_installers(keep=final)
        write_pending({
            "schema": 1,
            "version": latest,
            "installer": final.name,
            "size": received,
            "sha256": actual_sha,
            "signerThumbprint": str(info.get("Thumbprint") or ""),
            "signerSubject": str(info.get("Subject") or ""),
            "downloadedAt": _now(),
            "installOnExit": False,
            "confirmedAt": None,
            "lastError": None,
            "launchedAt": None,
        })
        return pending_state() or {}
    except UpdateError:
        with contextlib.suppress(OSError):
            (updates_dir() / ("installer-%s.exe.part" % latest)).unlink()
        raise
    finally:
        _LOCK.release()


def _recheck_staged(cfg: dict[str, Any], data: dict[str, Any], path: Path,
                    *, timeout: float = SIGNATURE_TIMEOUT) -> dict[str, Any]:
    """复核暂存件：存在 → 大小 → SHA256 → 签名（信任锚来自当前环境配置）。"""
    if not path.is_file():
        raise UpdateError("暂存的安装包不存在（可能已被清理）", 409)
    size = path.stat().st_size
    declared = data.get("size")
    if isinstance(declared, int) and size != declared:
        raise UpdateError("暂存安装包大小已变化（记录 %d，实际 %d）" % (declared, size), 422)
    actual = sha256_file(path)
    if actual != str(data.get("sha256") or ""):
        raise UpdateError("暂存安装包 SHA256 已变化（文件被替换或损坏）", 422)
    info = _verify_signature(cfg, path, timeout=timeout)
    recorded = str(data.get("signerThumbprint") or "")
    from monitor_tool.utils import authenticode  # ADR-3-lazy: 复核不必拉 PowerShell
    if recorded and (authenticode.normalize_thumbprint(recorded)
                     != authenticode.normalize_thumbprint(str(info.get("Thumbprint") or ""))):
        raise UpdateError("暂存安装包的签名人与下载时记录的不一致", 422)
    return info


def confirm_install_on_exit(confirm: Any) -> dict[str, Any]:
    """把「退出时安装」置真（必须显式 ``confirm: true``；置真前再复核一遍）。

    暂存版本**已不新于当前版本**（升级后被强杀留下的旧标记）⇒ 撤销暂存并 409：
    绝不为一个已经装上的版本写「退出时安装」。
    """
    if confirm is not True:
        raise UpdateError("需要显式确认（confirm: true）后才允许退出时安装", 400)
    data = _require_pending()
    # 本处的策略与读/退出**不同且应当不同**：版本号读不出来 ⇒ 原样抛（fail-closed，
    # 绝不为一个连版本都读不出的包写「退出时安装」）。`raise_on_unparsable=True` 就是
    # 为这一条留在调用点的开关 —— 收成一处的比较，不是一处的策略。
    if staleness_of(data, current_version(), raise_on_unparsable=True) is Staleness.SUPERSEDED:
        cancel_staged(expected=data)
        raise UpdateError("暂存的更新不新于当前版本，已清除过期标记", 409)
    cfg = config_snapshot()
    if not cfg.get("installable"):
        raise UpdateError(cfg.get("reason") or "更新源未配置或缺少签名指纹", 400)
    path = updates_dir() / safe_installer_name(data.get("installer"))
    info = _recheck_staged(cfg, data, path)
    next_data = {
        **data,
        "installOnExit": True,
        "confirmedAt": _now(),
        "lastError": None,
        "signerThumbprint": str(info.get("Thumbprint") or data.get("signerThumbprint") or ""),
    }
    write_pending(next_data)
    return pending_state() or {}


def cancel_staged(expected: dict[str, Any] | None = None) -> dict[str, Any]:
    """取消暂存：先删标记（防止崩溃后仍指向已删文件），再删安装包。

    实现已收进 :mod:`app.updates_staging`（记录层独占 ``pending.json`` 的物理形态）；
    这里保留同名入口 ⇒ ``app/api/update.py`` 与两侧测试**零改动**。
    ``expected`` 透传给记录层：自愈清理只删"当时读到的那一条"，不误删并发新下载。
    """
    return clear_staged(expected)


def _default_log(message: str) -> None:
    """记录到磁盘日志（退出阶段没有控制台；失败也不能反噬退出流程）。"""
    try:
        from monitor_tool.utils.log import _disk_log  # ADR-3-lazy: 旁路日志
        _disk_log("[更新] %s\n" % message)
    except Exception:  # noqa: BLE001 — 日志不可写不得阻断退出
        pass


def _fail_at_exit(data: dict[str, Any], reason: str,
                  log: Callable[[str], None]) -> dict[str, Any]:
    """安装前复核失败：关掉 ``installOnExit``、写回原因，不启动安装器。"""
    next_data = {**data, "installOnExit": False,
                 "lastError": reason, "failedAt": _now()}
    with contextlib.suppress(OSError):
        write_pending(next_data)
    log("更新未安装：%s" % reason)
    return {"applied": False, "reason": reason}


def apply_pending_at_exit(*, launcher: Callable[[list[str]], Any] | None = None,
                          log: Callable[[str], None] | None = None) -> dict[str, Any]:
    """退出时安装（桌面外壳在窗口正常关闭后调用）；**永不抛异常**。

    ``launcher`` 可注入（测试用替身记录 argv，不真的拉起安装器）。返回
    ``{"applied": bool, "reason"?: str, "version"?: str}``。
    每次都重新校验：暂存之后文件可能被替换、环境变量可能被改动 ——
    **不复用**下载时的结论。

    ⚠ 本函数返回前安装器可能已经把我们强杀（``/FORCECLOSEAPPLICATIONS``）：
    故「已启动」的标记**先写后启动**，任何时刻被结束都不留下会重复安装的标记。
    """
    log = log or _default_log
    try:
        data = read_pending()
    except Exception as exc:  # noqa: BLE001 — 退出路径不得抛
        log("读取暂存记录失败：%s: %s" % (type(exc).__name__, exc))
        return {"applied": False, "reason": "读取暂存记录失败"}
    if data is None:
        return {"applied": False, "reason": "没有待安装的更新"}
    if data.get("broken"):
        return {"applied": False, "reason": "暂存记录损坏：%s"
                % (data.get("reason") or "未知原因")}
    # 装机已完成但标记没清（进程被安装器强杀、或数据目录被回滚）⇒ 自愈：
    # 不清掉的话卡片会一直显示「已设置」，下次退出还会把同一个包再装一遍。
    # 本处的策略 = 版本号读不出来时**不在这一层猜**，交给下面的双验（退出路径永不抛）。
    if staleness_of(data, current_version()) is Staleness.SUPERSEDED:
        cancel_staged(expected=data)
        log("暂存的更新 %s 不新于当前 %s ⇒ 已清除过期标记"
            % (data.get("version"), current_version()))
        return {"applied": False, "reason": "暂存的更新已安装或过期"}
    if not data.get("installOnExit"):
        return {"applied": False, "reason": "尚未确认退出时安装"}
    cfg = config_snapshot()
    if not cfg.get("installable"):
        return _fail_at_exit(data, "更新源/签名指纹配置已失效：%s" % cfg.get("reason"), log)
    try:
        path = updates_dir() / safe_installer_name(data.get("installer"))
        _recheck_staged(cfg, data, path, timeout=EXIT_SIGNATURE_TIMEOUT)
    except UpdateError as exc:
        return _fail_at_exit(data, str(exc), log)
    except Exception as exc:  # noqa: BLE001 — 任何意外都不安装
        return _fail_at_exit(data, "安装前复核异常：%s: %s" % (type(exc).__name__, exc), log)

    # 先落「已交给安装器」的标记，再启动安装器：``/FORCECLOSEAPPLICATIONS``
    # 会让安装器**强行结束本进程**（正是为了释放被它占住的 exe），若标记留到
    # 之后再写就可能永远写不进去 ⇒ 下次启动又把同一个包装一遍（死循环）。
    with contextlib.suppress(OSError):
        write_pending({**data, "installOnExit": False,
                        "launchedAt": _now(), "lastError": None})

    argv = [str(path), "/SILENT", "/NORESTART", "/SUPPRESSMSGBOXES",
            "/FORCECLOSEAPPLICATIONS"]
    try:
        if launcher is None:
            subprocess.Popen(argv, close_fds=True)  # noqa: S603 — argv 固定，无 shell
        else:
            launcher(argv)
    except Exception as exc:  # noqa: BLE001 — 启动失败不得抛
        return _fail_at_exit(data, "启动安装程序失败：%s: %s" % (type(exc).__name__, exc), log)
    log("更新安装器已启动：%s（%s）" % (data.get("version"), path.name))
    return {"applied": True, "version": str(data.get("version") or ""),
            "installer": path.name}


__all__ = [
    "apply_pending_at_exit", "cancel_staged", "confirm_install_on_exit",
    "download_and_stage", "pending_state", "read_pending", "sha256_file", "updates_dir",
]
