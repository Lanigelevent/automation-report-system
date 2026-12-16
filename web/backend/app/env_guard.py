"""环境变量解析护栏：非法/越界/非有限一律告警并回落默认，配置问题不让服务在导入期崩溃。"""
from __future__ import annotations

import math
import os


def env_positive_float(name: str, default: float, *, maximum: float = 1_000_000.0) -> float:
    """读正有限浮点数：缺省/空白静默用默认；非法、非正、非有限或超上限告警后回落。"""
    raw = os.environ.get(name)
    if raw is None or str(raw).strip() == "":
        return float(default)
    try:
        value = float(str(raw).strip())
    except (TypeError, ValueError):
        print("⚠ 环境变量 %s=%r 不是合法数字，已回落默认值 %g" % (name, raw, default))
        return float(default)
    if not math.isfinite(value) or value <= 0:
        print("⚠ 环境变量 %s=%r 必须是正有限数，已回落默认值 %g" % (name, raw, default))
        return float(default)
    if value > maximum:
        print("⚠ 环境变量 %s=%r 超过上限 %g，已回落默认值 %g" % (name, raw, maximum, default))
        return float(default)
    return value


def env_choice(name: str, default: str, allowed: tuple[str, ...]) -> str:
    """读枚举环境变量（忽略大小写与两侧空白）；非法值告警后回落默认。"""
    raw = os.environ.get(name)
    if raw is None or str(raw).strip() == "":
        return default
    value = str(raw).strip().lower()
    if value not in allowed:
        print("⚠ 环境变量 %s=%r 不在允许取值（%s）内，已回落默认值 %s"
              % (name, raw, "/".join(allowed), default))
        return default
    return value
