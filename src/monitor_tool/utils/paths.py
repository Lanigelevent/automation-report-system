"""路径解析工具（基目录 / exe 目录）。"""

from __future__ import annotations

import contextlib
import os
import sys
from pathlib import Path

# 【2026-09-06 P2-6】可写性探测缓存与 %LOCALAPPDATA% 回退：exe 放进 Program Files
# 等不可写目录时，其旁的 backups/logs/config 会全部静默失效——此前无任何回退。
_DIR_OK_CACHE: dict[str, bool] = {}
_BASE_DIR_CACHE: str | None = None


def _dir_writable(d: str) -> bool:
    """目录是否可写（探测性创建并删除临时文件；结果按目录缓存，进程内只探一次）。"""
    if d in _DIR_OK_CACHE:
        return _DIR_OK_CACHE[d]
    ok = False
    try:
        os.makedirs(d, exist_ok=True)
        probe = Path(d) / ("_write_probe_%d.tmp" % os.getpid())  # mimosa-ignore path-traversal 探针文件名是固定字面量+pid，d 是刚 makedirs 过的目录
        with probe.open("w", encoding="utf-8") as fh:
            fh.write("")
        os.remove(probe)
        ok = True
    except Exception:
        ok = False
    _DIR_OK_CACHE[d] = ok
    return ok


def _fallback_appdata_dir() -> str:
    r"""不可写时的回退数据根：%LOCALAPPDATA%\监测数据自动添加工具\。"""
    base = os.environ.get("LOCALAPPDATA") or os.path.join(
        os.path.expanduser("~"), "AppData", "Local")
    return os.path.join(base, "监测数据自动添加工具")

def _is_project_root(d: str) -> bool:
    """判定目录 d 是否为项目根（标准布局：源码驻 src/）。

    唯一可靠的判定是「d 直接含 ``src/`` 子目录，且 ``src/`` 内同时有 monitor_tool 包与
    app.py 入口」——即 d 是 ``src`` 的父目录。不能退化为「d 含 monitor_tool 且含 app.py」，
    因为 src/ 自身就同时含这两者，会在上溯于 src/ 层级误判成根。

    旧布局（包与入口直接位于根）已不再存在，故不再兼容，避免上述歧义。
    """
    src = os.path.join(d, "src")
    return (os.path.isdir(src)
            and os.path.isdir(os.path.join(src, "monitor_tool"))
            and os.path.isfile(os.path.join(src, "app.py")))


def _project_root(start_file: str | None = None) -> str:
    """从 start_file 所在目录逐级上溯，定位项目根目录（可移植，非硬编码 ../..）。

    【为何不能直接用 __file__ 的目录】本文件位于 monitor_tool/utils/ 下，比项目根深两层；
    拆分前该函数定义在根级 GUI 文件里、__file__ 目录恰好就是项目根。若沿用旧写法，
    HERE 会错成 <root>/monitor_tool/utils，导致：模板自动发现扫描错目录、settings.json
    与运行日志写错位置。改为按标记上溯后，模块今后无论如何移动都不会再产生同类偏差。
    """
    here_dir = os.path.dirname(os.path.abspath(start_file or __file__))
    d = here_dir
    for _ in range(8):
        if _is_project_root(d):
            return d
        parent = os.path.dirname(d)
        if parent == d:      # 已到盘符根目录
            break
        d = parent
    return here_dir          # 兜底：保持旧行为，绝不返回空


def _resolve_base_dir() -> str:
    r"""模板自动发现基准目录（可移植：随项目整体搬迁而自动跟随）。

    PyInstaller --onefile 运行时 __file__ 指向临时解压目录（%TEMP%/_MEIxxxx），
    并非 exe 真实位置；此时应以 sys.executable 所在目录为准（用户把 exe 与模板
    放在一起即可被发现）。非打包（直接 python 脚本）则上溯到项目根。

    【2026-09-06 P2-6】冻结态下若 exe 所在目录**不可写**（Program Files 常见），
    回退到 %LOCALAPPDATA%\监测数据自动添加工具\——backups/logs/config 全部随之
    落在此处，不再静默失效。结果进程内缓存（冻结标志与目录可写性在进程内不变）。"""
    global _BASE_DIR_CACHE
    if _BASE_DIR_CACHE is not None:
        return _BASE_DIR_CACHE
    if getattr(sys, "frozen", False):
        d = os.path.dirname(os.path.abspath(sys.executable))
        if not _dir_writable(d):
            fb = _fallback_appdata_dir()
            # 连回退目录都建不出来：按原路径走，让下游各自的失败告警兜底。
            # ⚠ 此处**不得**改走 utils.log._disk_log —— log.py 顶层反向 import 本模块的
            # _resolve_base_dir，本模块再 import log 就是真环（运行期 ImportError）。
            # 同理不得用 print：exe 形态 console=False，print 不可达，等于没留痕。
            with contextlib.suppress(OSError):
                os.makedirs(fb, exist_ok=True)
            print(f"! exe 所在目录不可写（{d}），数据目录（backups/logs/config）已回退到：{fb}")
            d = fb
        _BASE_DIR_CACHE = d
        return _BASE_DIR_CACHE
    _BASE_DIR_CACHE = _project_root()
    return _BASE_DIR_CACHE


def _safe_exe_dir() -> str:
    """崩溃日志写入目录：冻结态用基目录（含 P2-6 不可写回退），否则上溯到项目根。"""
    try:
        if getattr(sys, "frozen", False):
            return _resolve_base_dir()
        return _project_root()
    except Exception:
        return "."

