# -*- coding: utf-8 -*-
"""环境变量浮点数的**单一解析口径**（DEV-01 · §554）。

为什么要有它
------------
``com_guard._env_timeout`` 与 ``engine._env_float`` 此前各写一份：
前者只判 ``val > 0`` —— ``float("inf")`` 会被放行，随后 ``Thread.join(inf)``
实测抛 ``OverflowError``（不是 ``ComCallTimeout``，也没置 wedged）；后者拒
nan/inf。同一类输入两种语义 ⇒ 排障时 env 写错一个值就出现非预期崩溃/假挂起。

本模块把口径收成一处：缺失/空/非数字/NaN/±Inf/越界 ⇒ **一律回落默认值**
（配置问题不该让服务起不来），并可选拒绝零/设上限。
"""
from __future__ import annotations

import math
import os

__all__ = ["env_finite_float"]


def env_finite_float(name: str, default: float, *, allow_zero: bool = False,
                     maximum: float | None = None) -> float:
    """读取环境变量 ``name`` 为有限正浮点数；任何非法/越界值一律返回 ``default``。

    * ``allow_zero=True`` 时允许 ``0``（例如 ``MONITOR_SIM_SPEED=0`` 表示无延迟）；
    * ``maximum`` 给出时超过上界也回落默认（防手滑写了个巨大值）。
    """
    try:
        raw = os.environ.get(name)
        if raw is None or str(raw).strip() == "":
            return float(default)
        val = float(raw)
        if not math.isfinite(val):
            return float(default)
        if allow_zero:
            if val < 0:
                return float(default)
        elif val <= 0:
            return float(default)
        if maximum is not None and val > maximum:
            return float(default)
        return val
    except (TypeError, ValueError):
        return float(default)
