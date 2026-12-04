"""性能探针（A 档测量地基）：把阶段耗时写到**旁路 JSONL**，不影响任何业务输出。

为什么单列一个模块（而不是复用 ``utils.log.log_stage``）：
  * ``log_stage`` 落的是**用户可见的运行日志**，且是 ``with`` 块 —— 往启动链插
    30 个点会同时改日志内容、制造大量无关 diff，还会踩「运行日志逐字不变」。
  * ``log_stage`` 只给「块耗时」，给不出**段间空隙**；而启动 14.1s 里最可疑的
    恰恰是空隙（建窗前的等待、端口轮询）。本模块用绝对时间戳，空隙可反算。
  * 统计要稳定 schema（JSON 行），面向机器而不是人读。

分工写死：**``log_stage`` = 运行日志的人读语义；``perf_probe`` = 机器统计语义**。
禁止第三套计时设施。

开关：只有显式 ``init()``（由 ``desktop_shell --perf-probe`` 调用）或环境变量
``MONITOR_PERF_SINK`` 被设置时才启用；未启用时 ``mark()`` 只做一次布尔判断，
零 I/O、零文件、零 stdout 变化。

诊断旁路纪律：``mark/close`` **永不抛异常**（探针坏了不能拖垮被测程序）；
但「探针没启用」绝不能被读成「测过了」—— 必需 tag 清单由
``tools/_measure_perf.py`` 对账，缺一条即判红。
"""
from __future__ import annotations

import atexit
import contextlib
import json
import os
import tempfile
import threading
import time
from typing import Any

#: sink 目录环境变量（源码态跑生成流程时用，外壳不需要加参数）。
ENV_SINK = "MONITOR_PERF_SINK"
#: 判别力自检注入开关，形如 ``post.t2=+500ms``（多个用逗号分隔）。默认关闭。
ENV_INJECT = "MONITOR_PERF_INJECT"

_lock = threading.Lock()
_fp: Any = None
_path = ""
_t0 = time.monotonic()
_seq = 0
_inject: dict[str, float] = {}
_pid = os.getpid()


def _default_sink() -> str:
    """默认落盘目录：用户级可写位置（exe 形态下仓库目录未必可写）。"""
    base = os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()
    return os.path.join(base, "MonitorReportShell", "logs", "perf")


def _parse_inject(spec: str) -> dict[str, float]:
    """解析 ``tag=+500ms``；不合法的一律忽略（诊断旁路不许抛）。"""
    out: dict[str, float] = {}
    for part in (spec or "").split(","):
        if "=" not in part:
            continue
        tag, raw = part.split("=", 1)
        raw = raw.strip().lower().lstrip("+")
        try:
            out[tag.strip()] = float(raw.removesuffix("ms")) / 1000.0
        except ValueError:
            continue
    return out


def init(sink_dir: str | None = None) -> str:
    """启用探针，返回 jsonl 绝对路径；重复调用幂等。未给目录时读环境变量/默认值。"""
    global _fp, _path, _seq, _inject
    if _fp is not None:
        return _path
    target = sink_dir or os.environ.get(ENV_SINK) or _default_sink()
    try:
        os.makedirs(target, exist_ok=True)
        path = os.path.join(target, "run-%d-%s.jsonl" % (
            _pid, time.strftime("%Y%m%d-%H%M%S", time.localtime())))
        _fp = open(path, "a", encoding="utf-8", buffering=1)  # noqa: SIM115
        _path = path
        _seq = 0
        _inject = _parse_inject(os.environ.get(ENV_INJECT, ""))
        atexit.register(close)
    except Exception:  # noqa: BLE001 — 探针落不了盘就静默停用，绝不拖垮主流程
        _fp = None
        _path = ""
    return _path


def adopt(t0: float) -> None:
    """把零点对齐到调用方在**模块导入前**捕获的 ``time.monotonic()``。

    这样 ``boot.module_t0`` 与外部墙钟之差就能分离出「PyInstaller 解压 + 解释器启动」，
    而不必给 bootloader 加任何东西。
    """
    global _t0
    _t0 = t0


def enabled() -> bool:
    """探针是否真的在写盘（供调用方跳过昂贵的字段拼装）。"""
    return _fp is not None


def mark(tag: str, **fields: Any) -> None:
    """打一个绝对时间点；同名 tag 可重复。永不抛异常。"""
    global _seq
    if _fp is None:
        return
    try:
        with _lock:
            delay = _inject.get(tag, 0.0)
            if delay > 0:
                time.sleep(delay)          # 判别力自检：让该段真的变慢
            now = time.monotonic()
            _seq += 1
            rec = {"seq": _seq, "tag": tag, "pid": _pid,
                   "t_ms": round((now - _t0) * 1000, 3)}
            if fields:
                rec.update(fields)
            _fp.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception:  # noqa: BLE001 — 诊断旁路
        pass


@contextlib.contextmanager
def span(tag: str, **fields: Any):
    """成对打点 ``tag.begin`` / ``tag.end``；异常也保证收尾点存在。"""
    mark(tag + ".begin", **fields)
    try:
        yield
    finally:
        mark(tag + ".end")


def close() -> None:
    """关闭文件（atexit 与显式收尾都会走到，幂等）。"""
    global _fp
    with _lock:
        if _fp is not None:
            try:
                _fp.flush()
                _fp.close()
            except Exception:  # noqa: BLE001
                pass
            _fp = None
