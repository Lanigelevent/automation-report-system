"""§300 性能优化开关：**全部默认关**，等真机 A/B 逐条打开。

为什么要有这一层
----------------
本轮把 B/C 档的**代码与离线判据**先落地，但这些改动的正确性判定依赖真机
（COM 语义、PDF 版式、模板数据逐格一致）。若默认就开，最后那次统一验证
将无法区分「哪条改动导致回归」⇒ 变成一次多变量实验，违背单变量 A/B 纪律。

约定
----
* 环境变量 ``MONITOR_PERF_OPTS`` 用逗号分隔开关名，如 ``b2,c1,c3``。
* ``MONITOR_PERF_ALL=1`` 全开（仅用于真机批次里跑"全开"那一臂）。
* 未登记的开关名一律返回 False，绝不静默当成"开"。
* 调用点只问 ``on("c1")``，不各自再读环境变量（防同语义多处实现）。

⚠ 开关本身不改变任何默认行为：生产缺省零开销、逐字等价。
"""
from __future__ import annotations

import os

ENV_OPTS = "MONITOR_PERF_OPTS"
ENV_ALL = "MONITOR_PERF_ALL"

#: 登记在册的开关名（新增优化必须在这里登记，否则永远关着）。
KEYS = frozenset({
    "b2",   # 天气表定位结果挂 ctx 复用
    "b3",   # 收尾 openpyxl 载入合并
    "b5",   # 配置表 A/B 两列一次 2D 读
    "c1",   # 合并格批量探测（Range.MergeCells 三态）
    "c2",   # 开册段固定 sleep → 条件等待
    "c3",   # PDF 轮询步长收紧（配套：稳定判据超时即 False）
    "c4",   # T2 生成列定位只读缓存
})


def on(key: str) -> bool:
    """该优化是否启用；未登记的名字恒为 False（防手误拼写成"意外全开"）。"""
    if key not in KEYS:
        return False
    if os.environ.get(ENV_ALL) == "1":
        return True
    return key in {p.strip() for p in os.environ.get(ENV_OPTS, "").split(",") if p.strip()}


def active() -> tuple[str, ...]:
    """当前真正打开的开关（按名排序，供日志/报告留痕）。"""
    return tuple(sorted(k for k in KEYS if on(k)))
