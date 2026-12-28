# -*- coding: utf-8 -*-
"""T2 阶段 2 · B 层切片③：新列的「值」由 **Python 侧**填（B 轨不再依赖宏的预填）。

定位（承接切片①「Python 自己插列」与切片②「值由宏填」）
------------------------------------------------------
切片②之后，B 轨的形状是「**Python 插列 + 宏填值**」⇒ 宏的预填
``_mfPrefillFromPreviousDate(ws, insCol)`` 仍是 B 轨的**硬依赖**
⇒ 阶段 2 提案里那句「新路径只负责『检测 + 填值』」还差最后一步。

本切片把这一步补上：**填值改由 Python 承担** ⇒ B 轨不再调宏的零参预填入口
（``MF_PrefillNewColumn``）⇒ 宏不再是 B 轨的依赖。

为什么**不重写**一份预填语义（本仓最忌「同一语义两处实现」）
----------------------------------------------------------
宏的预填做三件事：

============  ==========================================  ==========================
宏的做法      含义                                      本模块怎么办
============  ==========================================  ==========================
① 累计/增量   RAND 列公式含 ``$I$`` ⇒ 增量族            **复用 A 层**（``sampling_plan``
  判别        （新列 = 上期值 + 增量），否则累计族        的 ``base_column`` 口径，
              （新列 = 生成列的当期值）                   判据与宏**同源**、且已是 Python 真源）
② 往新列     把生成列的当期值搬进新列                   **复用 A 层**（``sampling_plan``
  搬值                                                求值 + ``sampling_apply`` 写值）
③ 合并格/     合并区非左上格要写到左上角；双块表的        合并格：**不处理**（读不到就拒绝写）；
  块头行      块 2 块头行要回写新日期                     块头行：**验证前提**（见 core/block_header.py）
============  ==========================================  ==========================

⇒ ①② **本仓早已有 Python 实现**（A 层切片①②的产出：
``core/sampling_plan.py::plan_sampling_column`` + ``core/sampling_apply.py::apply_sampling_plan``），
本切片**一条新语义都不加**，只把 B 轨接到那套已有实现上
⇒ 这正是「复用而非另写」的落点，也避免了「同一语义两处实现」。

⚠ **【§114/§115 轮】块头行语义已收口到 ``core/block_header.py``**：
   定位（``direction_label_rows`` / ``is_double_block``）、写入
   （``write_block_header_dates``，**插列侧**调用）、校验（``block_header_dates_ok``）
   三段此前**分散在两个模块**（``column_insert.py`` 内联写入 + 本模块内联定位/校验）
   ⇒ 本仓头号禁忌「同一语义两处实现」⇒ 现全部下沉到新模块，本模块**只导入调用**
   （同名再导出 ⇒ **外部引用零改动**）。

⚠ **宏侧那份预填仍在**（它是**宏轨**的生产实现，宏的追加路径
``MF_AppendDateColumn`` 内部还要用它）⇒ 本仓此刻确实存在「宏一份 + Python 一份」
⇒ 这是 T2 提案 §四明写的「**双轨并行 + oracle**」形态，不是本切片引入的新债
⇒ **退休条件**：阶段 3 宏轨退役时，宏那份必须同时退休（已登记在 TODO 台账）。

⚠ **默认关**：与 B 层插列同纪律（``core/column_insert.py::B_LAYER_INSERT_ENABLED``），
本模块自带开关 ``B_LAYER_PREFILL_ENABLED = False`` ⇒ 开关关时**一个字节都不写**。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from monitor_tool.core import sampling_apply, sampling_plan
from monitor_tool.core.block_header import (
    block_header_dates_ok,
    direction_label_rows,
    is_double_block,
)
from monitor_tool.core.sampling_wiring import (
    date_run_columns_of,
    sampling_source_column_of,
)
from monitor_tool.core.sheet_profile import _is_empty

#: **默认关**（阶段纪律：新路径一律有开关，默认走现路径；回退是一行开关）。
#:
#: ⚠ 与插列开关（``core/column_insert.py::B_LAYER_INSERT_ENABLED``）是**两个**开关：
#:   本模块只管「填值」，插列只管「插列」⇒ 调用方（真机对照套件 / 将来的接线）
#:   必须**两个都开**才是一条完整的 B 轨。
#:   ⚠ 「只开插列、不开填值」的后果是**新列空着**（不是半坏数据）⇒ 且真机对照套件
#:   的硬判据「新列一个值都没有 ⇒ 预填没执行」会**当场判红** ⇒ 不会静默。
B_LAYER_PREFILL_ENABLED = False


@dataclass
class PrefillReport:
    """一次填值的结果（**如实留痕**：写了多少、跳过了哪些、为什么失败）。"""

    #: 开关是否打开（关 ⇒ 一个字节都没写）。
    enabled: bool = False
    #: 实际写入并**逐格读回校验通过**的格数。
    written: int = 0
    #: 跳过的格与原因（**不静默**）。
    skipped: list[tuple[str, str, str]] = field(default_factory=list)
    #: 其中「生成列为空且上期有值 ⇒ 沿用上期值」的格数（与宏预填兜底同口径）。
    carried: int = 0
    #: 失败原因（``None`` = 成功）。
    error: str | None = None
    #: 该表是否为**双块表**（A 列有「方向」标签）—— ⚠ 不是「被拒」的同义词，见 fill_new_column。
    double_block: bool = False

    @property
    def ok(self) -> bool:
        """是否**成功**（写了格且无失败原因）。"""
        return self.error is None and self.written > 0

    def summary(self) -> str:
        """一行摘要（供日志/对照套件打印）。"""
        if not self.enabled:
            return "B 层填值：未启用（开关关闭）"
        if self.error:
            return "B 层填值：**失败**（%s）" % self.error
        extra = "，其中沿用上期值 %d 格" % self.carried if self.carried else ""
        return "B 层填值：写入 %d 格（逐格校验通过）%s" % (self.written, extra)


def base_column_of(ws: Any, target_col: int) -> int:
    """增量族的基值列（= 上一期的输出列）；判不出来 ⇒ ``0``（= 不给基值）。

    口径：**紧邻左侧的日期列**（与 ``core/sampling_wiring.py::apply_t2_sampling``
    的 ``base = target - 1 if len(run) >= 2 and run[-2] == target - 1 else 0`` **同款**）。

    ⚠ 与宏的差别（如实登记）：宏取「**小于**新列的**最大**日期列」，
      本仓 Python 侧取「**紧邻**左侧的日期列」⇒ **更严** ⇒ 判不出来就不给基值
      ⇒ 增量族会因此**拒绝算**（``sampling_plan`` 记「增量形态但缺少上一期输出列」）
      ⇒ **fail-closed**，不猜。
    """
    try:
        run = date_run_columns_of(ws)
    except Exception:  # noqa: BLE001 - 读不到 ⇒ 不给基值（增量族会拒绝算）
        return 0
    if len(run) >= 2 and int(run[-2]) == int(target_col) - 1:
        return int(target_col) - 1
    return 0


def _carry_previous_cells(ws: Any, sheet: str, source_col: int, target_col: int,
                          base_col: int, planned_rows: set[int]):
    """生成列为空且上一期有值的行 ⇒ 沿用上期值（与宏 ``_mfPrefillFromPreviousDate`` 同口径）。

    返回 ``(cells, error)``；cells 追加进 ``SamplingPlan.cells`` 走同一套写值/校验。
    """
    if base_col <= 0:
        return [], None
    try:
        used = ws.UsedRange
        nrow = (used.Row or 1) + (used.Rows.Count or 1) - 1
    except Exception as exc:  # noqa: BLE001 - 读不到 ⇒ fail-closed
        return None, "读取 UsedRange 失败：%r" % (exc,)
    if nrow < 2:
        return [], None
    src = sampling_plan._com_col(ws, source_col, nrow, "Value2")
    prev = sampling_plan._com_col(ws, base_col, nrow, "Value2")
    if src is None or prev is None:
        return None, "读取生成列/上一期列失败（沿用上期值无法判定）"
    rows = sampling_plan._effective_data_rows(ws, nrow, target_col, {})
    out = []
    for r in range(2, nrow + 1):
        if r in planned_rows:
            continue
        if rows is not None and r not in rows:
            continue
        if not _is_empty(src.get(r)):
            continue
        pv = prev.get(r)
        if _is_empty(pv):
            continue
        if isinstance(pv, bool) or not isinstance(pv, (int, float)):
            return None, "沿用上期值遇到非数值（第 %d 行 %r）⇒ 拒绝写" % (r, pv)
        out.append(sampling_plan.SamplingCellPlan(
            sheet=sheet, cell=sampling_plan.cell_ref(r, target_col), row=r,
            col=target_col, formula="", shape="沿用上期值", value=float(pv),
            source_col=source_col))
    return out, None


def fill_new_column(ws: Any, sheet: str, target_col: int, *, seed: str,
                    base_col: int | None = None,
                    enabled: bool | None = None) -> PrefillReport:
    """把**本期新列**的值用 Python 填上（B 轨切片③）。返回 :class:`PrefillReport`。

    :param ws: COM 工作表对象（**只需要工作表** ⇒ 结构上不可能调宏）
    :param sheet: 表名（写进留痕）
    :param target_col: 本期新列（1-based，写值）
    :param seed: 抽样种子（同 seed + 同目标格 ⇒ 同值 ⇒ 可复算；与 A 层同一套
        ``core/sampling.py::deterministic_uniform``）
    :param base_col: 增量族基值列；``None`` ⇒ 按 :func:`base_column_of` 判
    :param enabled: 覆盖开关（测试用；``None`` ⇒ 用模块默认值）

    ⚠ **fail-closed**（本模块的硬纪律）：任何一处判不出来 ⇒ **一格都不写**，
      并在 :attr:`PrefillReport.error` 里写明原因 ⇒
      「半接管」会让 E1-b 在那些行**不可判**（本仓一贯口径）。
    """
    on = B_LAYER_PREFILL_ENABLED if enabled is None else bool(enabled)
    rep = PrefillReport(enabled=on)
    if not on:
        return rep                              # 开关关 ⇒ 一个字节都不写

    if is_double_block(ws):
        rep.double_block = True
        # ⚠ 【§114 轮 A3】双块表**不再一律拒绝** —— 插列侧（``core/column_insert.py``）
        #   已按宏的 ``[BLOCK-HDR-V1]`` 把新日期写进各块块头行 ⇒ 块 2 认得出本期。
        #   ⇒ 这里**验证前提**（块头行确实拿到本期日期），不就位就**拒绝填**
        #   （fail-closed，绝不交出一张半残的表）。
        ok_hdr, why_hdr = block_header_dates_ok(ws, int(target_col))
        if not ok_hdr:
            rep.error = ("双块表（A 列有「方向」标签）且**块头行没有本期日期** ⇒ %s"
                         " ⇒ 拒绝填（不写半残表）" % why_hdr)
            return rep

    try:
        source = sampling_source_column_of(ws)
    except Exception as exc:  # noqa: BLE001 - 失败如实报，不崩
        rep.error = "定位生成列失败：%r" % (exc,)
        return rep
    if source is None:
        rep.error = "未找到唯一的生成列（LET+RAND）⇒ 版式不认识，拒绝填"
        return rep
    if int(source) == int(target_col):
        rep.error = ("生成列与目标列相同（第 %d 列）⇒ 拒绝填"
                     "（会把生成列的公式覆写成常量）" % int(target_col))
        return rep

    base = base_column_of(ws, int(target_col)) if base_col is None else int(base_col)
    try:
        plan = sampling_plan.plan_from_com(
            ws, sheet, source_column=int(source), target_column=int(target_col),
            base_column=int(base or 0), seed=seed)
    except Exception as exc:  # noqa: BLE001
        rep.error = "生成写入计划失败：%r" % (exc,)
        return rep
    rep.skipped.extend(plan.skipped)
    if not plan.ok:
        rep.error = ("计划不完整（%d 格跳过：%s）⇒ 拒绝写（fail-closed）"
                     % (len(plan.skipped),
                        "；".join("%s %s" % (c, why) for _s, c, why in plan.skipped[:3])))
        return rep
    planned = {int(c.row) for c in plan.cells}
    carry, carry_err = _carry_previous_cells(ws, sheet, int(source), int(target_col),
                                             int(base or 0), planned)
    if carry_err:
        rep.error = carry_err
        return rep
    if carry:
        plan.cells.extend(carry)
        plan.shapes["沿用上期值"] = len(carry)
    if not plan.cells:
        rep.error = "计划里一格都没有（生成列没有可算的抽样格）⇒ 拒绝写"
        return rep

    res = sampling_apply.apply_sampling_plan(ws, plan, enabled=True)
    rep.written = res.written
    rep.skipped.extend(res.skipped)
    rep.error = res.error
    if res.error is None:
        rep.carried = len(carry)
    return rep


#: 本模块对外暴露的名字（**显式**声明）。
#:
#: ⚠ 其中 3 个是**从 ``core/block_header.py`` 再导出**的（块头行语义的**单一真源**
#:   在那儿）⇒ 本模块**只导入调用**，不另抄一份 ⇒ 杜绝「同一语义两处实现」。
#:   再导出的理由：**外部引用零改动**（``core/column_insert.py`` 历史上从本模块
#:   导入 ``direction_label_rows``；测试也按 ``cp.`` 前缀调用）。
__all__ = [
    "PrefillReport",
    "base_column_of",
    "block_header_dates_ok",
    "direction_label_rows",
    "fill_new_column",
    "is_double_block",
]
