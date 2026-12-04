"""§300 C1：合并格锚点的**批量探测**（从 ``sampling_apply`` 下沉）。

为什么单独成模块：``sampling_apply.py`` 是 ≥250 行的受管模块（预算只减不增），
把这条独立可测的判定链塞回去会直接顶破预算；而且它本身不碰写盘，
应能在不构造整个 ``SamplingPlan`` 的前提下被单独判红/复绿。

严格等价契约（与逐格 ``_merge_anchor`` 对照）
--------------------------------------------
Excel/WPS 的 ``Range.MergeCells`` 是**三态**：

=========  ==========================================  ======================
返回值      含义                                        本模块动作
=========  ==========================================  ======================
``False``  区间内没有任何合并格                        全部返回自身坐标
``True``   整个区间恰是**一个**合并区                  全部指向该区左上角
``None``   混合（部分合并、部分没合并）                **返回 None ⇒ 逐格回退**
=========  ==========================================  ======================

🔴 把 ``None`` 当成 ``False`` 会让合并行的值写到非左上格 ⇒ WPS **静默丢值**
（正是宏 ``[MERGE-FILL-V1]`` 要修的原始缺陷）。属性抛异常同样回退逐格：
对齐宏的 ``catch(eM){}``（属性不可用 ⇒ 按普通格处理，不是"整批按普通格"）。
"""
from __future__ import annotations

from typing import Any


def merge_anchors_bulk(ws: Any, cells: list[Any]) -> dict[int, tuple[int, int]] | None:
    """一次查询给出全部锚点；返回 ``None`` 表示**必须回退逐格**（不猜）。

    :param ws: 工作表（真 COM 或假 COM，只需 ``Range`` / ``Cells``）。
    :param cells: 计划格列表（需有 ``row`` / ``col``）。
    :return: ``{id(cell): (行, 列)}``，或 ``None``。
    """
    if not cells:
        return {}
    cols = {int(c.col) for c in cells}
    if len(cols) != 1:                      # 计划跨列 ⇒ 批量查询不成立
        return None
    rows = [int(c.row) for c in cells]
    col = cols.pop()
    try:
        rng = ws.Range(ws.Cells(min(rows), col), ws.Cells(max(rows), col))
        merged = rng.MergeCells
    except Exception:  # noqa: BLE001 - 与宏 catch 同款兜底
        return None
    if merged is False:
        return {id(c): (int(c.row), int(c.col)) for c in cells}
    if merged is not True:                  # None（混合）或未知形态 ⇒ 不猜
        return None
    try:
        top = rng.MergeArea.Cells(1, 1)
        anchor = (int(top.Row), int(top.Column))
    except Exception:  # noqa: BLE001
        return None
    return {id(c): anchor for c in cells}
