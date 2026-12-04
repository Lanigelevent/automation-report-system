"""与宏**同源**的列定位（表头前缀 + 「本次/上次」配对）。

为什么抽出成单一真源（2026-10-20）
----------------------------------
"按表头文本定位列"这件事，本仓一度有**两份**实现：
`core/run_core.py` 的 T1 预平移（与 JSA `_mfShiftCurrentToPrevious` 逐条同源）
与 A 层切片②需要的"本期新列定位"。⇒ 再写第三份就是**同一语义多处实现**
（本仓最高危模式）⇒ 抽到这里，**两侧共用**。

⚠ **口径必须逐字对齐宏**（否则"宏不动的列被我们动了"）：
  · 表头**只认字符串**（宏：`if (typeof h !== "string") continue;`）；
  · **不 trim**（宏用 `h.substring(2)`，带空格即不配对；
    " 本次高程" 宏不认 ⇒ 旧实现 `strip()` 会多认一对 ⇒ 已修，见 run_core 注释）；
  · key = 去掉两字前缀后的**后缀**；
  · **同名多列取最后一列**（宏的 `cur[key] = i` 是覆盖赋值 ⇒ 后者胜）。
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

#: 「本次/本期」类表头前缀（与宏同源）
CUR_HEADER_PREFIXES: tuple[str, ...] = ("本次", "本期")
#: 「上次/上期」类表头前缀（与宏同源）
PREV_HEADER_PREFIXES: tuple[str, ...] = ("上次", "上期")


def header_pairs(row1: Sequence[Any]) -> list[tuple[int, int, str]]:
    """按表头配出「本次列 → 上次列」。

    :param row1: 第 1 行的表头值序列（1-based 列号 = 下标 + 1）
    :return: ``[(本次列号, 上次列号, 上次列的原始表头), ...]``（按本次列号升序）

    ⚠ **与宏同源**：只认字符串表头、不 trim、key 取前缀后的后缀、
      同名多列取**最后一列**（宏的覆盖赋值语义）。
    """
    cur: dict[str, int] = {}
    prev: dict[str, int] = {}
    prev_hdr: dict[str, str] = {}
    for i, v in enumerate(list(row1)):
        if not isinstance(v, str) or not v:
            continue
        s = v
        if s.startswith(CUR_HEADER_PREFIXES):
            for p in CUR_HEADER_PREFIXES:
                if s.startswith(p):
                    cur[s[len(p):]] = i + 1
                    break
        elif s.startswith(PREV_HEADER_PREFIXES):
            for p in PREV_HEADER_PREFIXES:
                if s.startswith(p):
                    prev[s[len(p):]] = i + 1
                    prev_hdr[s[len(p):]] = s
                    break
    return [(cur[k], prev[k], prev_hdr[k]) for k in cur if k in prev]


# §128 · N3（级联删除）：这里曾有 `cur_columns(row1)`（{后缀: 列号}）与
# `cur_column(row1, suffix)`（单个列号）两个「本次/本期」列定位函数 —— 全仓零调用
# （生产路径只用上面的 `header_pairs`，由 `run_shift` 接线）。`cur_column` 是
# `cur_columns` 的唯一调用方 ⇒ 删前者会让后者变成**新的**零引用符号（同一种债换了
# 个位置）⇒ 两个一起删。要复活时从历史取：``git log --all -S cur_columns -- src``。
