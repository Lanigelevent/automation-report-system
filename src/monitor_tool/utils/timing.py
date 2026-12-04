"""执行期等待的单一来源（2026-10-07 独立审查 M3 收口）。

此前 ``_SLEEP_SCALE``/``_ssleep`` 在 wps_com / wps_window / wps_pdf 三处逐字
复制，由 run_core 运行期用 ``setattr`` 逐模块下发 —— 「模块属性作隐藏传参
通道」：读代码时无法从签名看出等待会被缩放，测试打桩也要逐模块处理。

现在三者统一 import 本模块的 ``scaled_sleep``；缩放系数一处设置（本模块内部
可变状态有且只有这一个用途，run_core 单线程串行调用，无并发覆盖 —— 与旧
实现的并发语义一致）。``set_sleep_scale`` 是唯一写入口。
"""
from __future__ import annotations

import time

_SLEEP_SCALE = 1.0


def set_sleep_scale(scale: float) -> None:
    """设置执行期等待缩放系数（run_core 按 sleepScale 配置调用一次）。"""
    global _SLEEP_SCALE
    _SLEEP_SCALE = scale


def scaled_sleep(sec: float) -> None:
    """按执行期缩放系数等待（= time.sleep(sec * _SLEEP_SCALE)）。"""
    time.sleep(sec * _SLEEP_SCALE)
