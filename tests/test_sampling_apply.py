# -*- coding: utf-8 -*-
"""A 层「写值」模块的行为守卫（``core/sampling_apply.py``）。

这个模块**会改用户的汇总表** ⇒ 守卫必须钉死它的硬性质：

① **默认开 + 单表灰度**（2026-10-22 起）：开关开，但**只接管灰度名单里的表**
   （生产名单 = ``("垂直位移",)``）⇒ 风险面压到 1/3；
   **回退路径**（开关关 ⇒ **一个字节都不写**，`apply_sampling_plan` 直接返回、
   连表都不读）必须**始终完好** —— 这条由 `test_disabled_writes_nothing` 钉死；
② **fail-closed**：计划**不完整**（有跳过 ⇒ 某些格仍由 WPS 的 ``RAND()`` 决定
   ⇒ 工具对那些格**不知道**本次抽样）⇒ **拒绝写**；**源列==目标列**（2026-10-21
   写错列的缺陷形态）⇒ **拒绝写**；
③ **只写目标列、只写值**：写入落在计划格 ``col``（本期新列），源列公式**不碰**；
   写入前先读目标列原值，写入后**逐格读回校验**，不符 ⇒ 恢复原值并报错；
   读不到原值 ⇒ 拒绝写（无法保证可回滚）。

⚠ 本守卫用**假 COM**（不碰 WPS）：真机验证在 ``tests/verify_sampling_wiring.py``。
"""

from __future__ import annotations

import os
import sys
from typing import Any

import pytest

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for _p in (os.path.join(_ROOT, "src"), _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from monitor_tool.core.sampling import CorrectionInfo  # noqa: E402
from monitor_tool.core.sampling_apply import (  # noqa: E402
    T2_SAMPLING_ENABLED,
    T2_SAMPLING_SHEETS,
    apply_sampling_plan,
    sheet_allowed,
)
from monitor_tool.core.sampling_plan import SamplingCellPlan, SamplingPlan  # noqa: E402


class _FakeCell:
    """假 COM 单元格（记录被写过什么）。"""

    def __init__(self, row: int, col: int, book: "_FakeSheet") -> None:
        self.row = row
        self.col = col
        self._book = book

    @property
    def Row(self) -> int:  # noqa: N802 - COM 属性名（宏用它取合并区左上角）
        """COM 风格的行号（1-based）。"""
        return int(self.row)

    @property
    def Column(self) -> int:  # noqa: N802 - COM 属性名
        """COM 风格的列号（1-based）。"""
        return int(self.col)

    @property
    def Value(self) -> Any:  # noqa: N802 - COM 属性名
        """当前值。"""
        return self._book.values.get((self.row, self.col))

    @Value.setter
    def Value(self, v: Any) -> None:  # noqa: N802 - COM 属性名
        """写值（**并清掉该格的公式** —— 这正是要钉的性质）。

        ⚠ **合并区语义（§112 轮 A4 切片①）**：WPS 对「合并区的**非左上格**」赋值会
        **静默忽略**（宏的 `[MERGE-FILL-V1]` 注释原话，2026-09-06 审查 P2-19）
        ⇒ 假 COM 必须**复刻**这一点，否则守卫测不出真问题（会「假绿」）。
        """
        if self._book.is_merged_non_anchor(self.row, self.col):
            return                      # ⚠ WPS 静默忽略
        self._book.values[(self.row, self.col)] = v
        self._book.formulas.pop((self.row, self.col), None)
        self._book.writes.append((self.row, self.col, v))

    @property
    def Value2(self) -> Any:  # noqa: N802 - COM 属性名
        """缓存值（逐格读回落点时用）。"""
        return self._book.values.get((self.row, self.col))

    @Value2.setter
    def Value2(self, v: Any) -> None:  # noqa: N802 - COM 属性名
        """写缓存值（与 ``Value`` 同语义）。"""
        self.Value = v

    @property
    def Formula(self) -> Any:  # noqa: N802 - COM 属性名
        """当前公式（源列应始终保留）。"""
        return self._book.formulas.get((self.row, self.col))

    @Formula.setter
    def Formula(self, f: Any) -> None:  # noqa: N802 - COM 属性名
        """写公式。"""
        self._book.formulas[(self.row, self.col)] = f
        self._book.writes.append((self.row, self.col, f))

    @property
    def MergeCells(self) -> bool:  # noqa: N802 - COM 属性名
        """该格是否落在某个合并区内（**含左上角**）—— 与 Excel/WPS 语义一致。

        ⚠ ``merge_prop_broken`` ⇒ 模拟「该属性**不可用**」（宏的 catch 分支）。
        """
        if getattr(self._book, "merge_prop_broken", False):
            raise RuntimeError("MergeCells 属性不可用")
        return self._book.merge_area_of(self.row, self.col) is not None

    @property
    def MergeArea(self) -> Any:  # noqa: N802 - COM 属性名
        """该格所属的合并区（取**第一个**命中的；未合并 ⇒ 就是它自己）。"""
        area = self._book.merge_area_of(self.row, self.col) or (self.row, self.col, self.row, self.col)
        return _FakeMergeArea(self._book, area)


class _FakeMergeArea:
    """假 COM 合并区（只需支持 ``Cells(1, 1)`` ⇒ 宏语义里的「左上角」）。"""

    def __init__(self, book: "_FakeSheet", area: tuple[int, int, int, int]) -> None:
        self._book = book
        self.area = area

    def Cells(self, r: int, c: int) -> _FakeCell:  # noqa: N802 - COM 方法名
        """合并区内的第 (r, c) 格（相对左上角）⇒ 宏只取 ``Cells(1, 1)``。"""
        r1, c1, _, _ = self.area
        return _FakeCell(r1 + r - 1, c1 + c - 1, self._book)


class _FakeRange:
    """假 COM 区间（支持 ``Value2`` 整块读写）。

    ⚠ 为什么要它：2026-10-21 真机实测发现**逐格写**是 A 层的主要开销
      （1228 格 ⇒ 1228 次跨进程往返 ⇒ 87ms/格）⇒ 改成了**按连续行段整块写**
      ⇒ 守卫必须能**看见**整块写这条路真的被走到（否则改回逐格也没人拦）。
    """

    def __init__(self, sheet: "_FakeSheet", r1: int, c1: int, r2: int, c2: int) -> None:
        self.sheet = sheet
        self.r1, self.c1, self.r2, self.c2 = r1, c1, r2, c2

    @property
    def MergeCells(self) -> Any:  # noqa: N802 - COM 属性名
        """§300 C1 的**三态**：False 无合并 / True 整区恰一个合并区 / None 混合。"""
        if getattr(self.sheet, "merge_prop_broken", False):
            raise RuntimeError("MergeCells 属性不可用")
        areas = [self.sheet.merge_area_of(r, c)
                 for r in range(self.r1, self.r2 + 1)
                 for c in range(self.c1, self.c2 + 1)]
        hits = [a for a in areas if a is not None]
        if not hits:
            return False
        if len(hits) == len(areas) and all(a == hits[0] for a in hits):
            return True
        return None

    @property
    def MergeArea(self) -> Any:  # noqa: N802 - COM 属性名
        """整区合并时给出左上角（未合并 ⇒ 自身）。"""
        area = (self.sheet.merge_area_of(self.r1, self.c1)
                or (self.r1, self.c1, self.r2, self.c2))
        return _FakeMergeArea(self.sheet, area)

    @property
    def Value2(self) -> Any:  # noqa: N802 - COM 属性名
        """区间当前值（二维数组）。"""
        return [[self.sheet.values.get((r, c))
                 for c in range(self.c1, self.c2 + 1)]
                for r in range(self.r1, self.r2 + 1)]

    @Value2.setter
    def Value2(self, block: Any) -> None:  # noqa: N802 - COM 属性名
        """整块写（二维数组）⇒ **并清掉段内每格的公式**（与逐格写同语义）。

        ⚠ **合并区语义**：段内落在「合并区非左上格」的格同样**静默忽略**
        （与逐格写同款 ⇒ 整块写不会意外把合并区的值写歪）。
        """
        self.sheet.range_writes.append((self.r1, self.c1, self.r2, self.c2))
        for i, row in enumerate(block or []):
            for j, v in enumerate(row or []):
                r = self.r1 + i
                c = self.c1 + j
                if self.sheet.is_merged_non_anchor(r, c):
                    continue              # ⚠ WPS 静默忽略
                self.sheet.values[(r, c)] = v
                self.sheet.formulas.pop((r, c), None)
                self.sheet.writes.append((r, c, v))


class _FakeSheet:
    """假 COM 工作表。"""

    def __init__(self) -> None:
        self.values: dict = {}
        self.formulas: dict = {}
        self.writes: list = []
        #: 整块写的记录（(r1, c1, r2, c2)）—— 用于断言"没有退回逐格"
        self.range_writes: list = []
        #: **合并区**列表（每个是 (r1, c1, r2, c2)）—— 复刻 WPS 的合并行为
        self.merged_areas: list = []
        #: 模拟「``MergeCells`` 属性**不可用**」（宏的 catch 分支 ⇒ 按普通格处理）
        self.merge_prop_broken = False

    # ---- 合并区（§112 轮 A4 切片①） ----
    def merge(self, r1: int, c1: int, r2: int, c2: int) -> None:
        """登记一个合并区（左上角 = (r1, c1)）。"""
        self.merged_areas.append((int(r1), int(c1), int(r2), int(c2)))

    def merge_area_of(self, row: int, col: int):
        """该格所属的合并区（未合并 ⇒ ``None``）。"""
        for area in self.merged_areas:
            r1, c1, r2, c2 = area
            if r1 <= row <= r2 and c1 <= col <= c2:
                return area
        return None

    def is_merged_non_anchor(self, row: int, col: int) -> bool:
        """该格是否落在合并区里**且不是左上角**（WPS 对其赋值**静默忽略**）。"""
        area = self.merge_area_of(row, col)
        if area is None:
            return False
        r1, c1, _, _ = area
        return not (row == r1 and col == c1)

    def Cells(self, row: int, col: int) -> _FakeCell:  # noqa: N802 - COM 方法名
        """返回一个假单元格。"""
        return _FakeCell(row, col, self)

    def Range(self, *args: Any) -> _FakeRange:  # noqa: N802 - COM 方法名
        """区间（支持 ``Range(A1, A1)``、``Range("B2:B5")`` 与 ``Range(Cell, Cell)``）。"""
        if len(args) == 1 and isinstance(args[0], str):
            a, b = args[0].split(":")
            r1, c1 = _parse_a1(a)
            r2, c2 = _parse_a1(b)
            return _FakeRange(self, r1, c1, r2, c2)
        # §300 C1：真实 COM 允许 Range(Cells(r1,c1), Cells(r2,c2))；
        # 不补这一形态会让批量探测在假 COM 里恒抛 TypeError ⇒ 恒回退 ⇒ 判据假绿。
        if len(args) == 2 and all(hasattr(a, "row") and hasattr(a, "col") for a in args):
            a, b = args
            return _FakeRange(self, int(a.row), int(a.col), int(b.row), int(b.col))
        (r1, c1), (r2, c2) = args
        return _FakeRange(self, int(r1.row), int(r1.col), int(r2.row), int(r2.col))


class _SilentMissSheet(_FakeSheet):
    """整块写时**静默漏写**一格（该格仍是宏预填的旧值）⇒ 逐格校验必须发现。"""

    miss_row = 3

    def Range(self, *args: Any) -> _FakeRange:  # noqa: N802 - COM 方法名
        """返回一个"会漏写一行"的假区间。"""
        base = super().Range(*args)
        sheet = self
        miss = self.miss_row

        class _R(_FakeRange):
            @_FakeRange.Value2.setter
            def Value2(self, block: Any) -> None:  # noqa: N802 - COM 属性名
                self.sheet.range_writes.append((self.r1, self.c1, self.r2, self.c2))
                for i, row in enumerate(block or []):
                    for j, v in enumerate(row or []):
                        r = self.r1 + i
                        c = self.c1 + j
                        if r == miss:          # 这一格没写进去（WPS 静默失败）
                            continue
                        self.sheet.values[(r, c)] = v
                        self.sheet.formulas.pop((r, c), None)
                        self.sheet.writes.append((r, c, v))

        return _R(sheet, base.r1, base.c1, base.r2, base.c2)


class _NoReadSheet(_FakeSheet):
    """目标列**读不到**（Range / Cells 全失败）⇒ 必须拒绝写。"""

    def Range(self, *args: Any) -> _FakeRange:  # noqa: N802 - COM 方法名
        """读/写一律失败。"""
        raise RuntimeError("read boom")

    def Cells(self, row: int, col: int) -> _FakeCell:  # noqa: N802 - COM 方法名
        """逐格也失败。"""
        raise RuntimeError("read boom")


def _parse_a1(text: str) -> tuple[int, int]:
    """``"B3"`` → ``(3, 2)``。"""
    col = 0
    i = 0
    while i < len(text) and text[i].isalpha():
        col = col * 26 + (ord(text[i].upper()) - 64)
        i += 1
    return int(text[i:]), col


def _plan(cells: list[SamplingCellPlan], skipped: list | None = None, *,
          source: int = 3, target: int = 2) -> SamplingPlan:
    """造一个计划（默认：源列 C、目标列 B —— 两列**不同**）。"""
    p = SamplingPlan(sheet="T", source_column=source, target_column=target,
                     seed="seed-A")
    p.cells = cells
    p.skipped = list(skipped or [])
    p.shapes = {"测试形态": len(cells)}
    return p


def _cell(row: int, value: float, corrected: bool = False, *,
          col: int = 2, source_col: int = 3) -> SamplingCellPlan:
    """造一格计划。"""
    corr = CorrectionInfo(applied=corrected, amount=0.5 if corrected else 0.0,
                          basis="correction")
    return SamplingCellPlan(sheet="T", cell="%s%d" % ("B" if col == 2 else "?",
                                                       row),
                            row=row, col=col, formula="=LET(x,1,x+RAND())",
                            shape="测试形态", value=value, correction=corr,
                            rand=0.5, source_col=source_col)


def test_switch_off_writes_nothing():
    """显式关开关 ⇒ **一个字节都不写**（回退路径必须完好）。"""
    ws = _FakeSheet()
    rep = apply_sampling_plan(ws, _plan([_cell(2, 1.0)]), enabled=False)
    assert rep.enabled is False
    assert rep.written == 0
    assert ws.writes == []
    assert "未启用" in rep.summary()


def test_switch_is_on_with_three_sheet_grayscale():
    """默认状态被**钉住**：**开** + **生产 3 张表灰度**（2026-10-25 · §113 轮 A5 决策起）。

    【T13 · 行为变更的显式更新 + 理由】
    ------------------------------------------------
    本用例的历次更新（**每一次都写明理由**，不改判据的性质）：
    ① 2026-10-22：钉的是"默认关"（``assert T2_SAMPLING_ENABLED is False``）；
    ② 2026-10-22：按**产品决策**（用户拍板，走 A 档流程）改为"**开 + 单表灰度**"
       （当时只接管「垂直位移」：它的真机证据最厚 + 日报表外链引用最多 ⇒ 出问题立刻看得见）；
    ③ **2026-10-25（§113 轮 · A5）**：维护者再拍板「**扩到生产 3 张表**」⇒ 名单由
       ``("垂直位移",)`` 扩为 ``("垂直位移", "水平位移", "坑外水位")``；
    ④ **2026-11-09（§293）**：维护者拍板「**按 A 方案 + 彻底解决**」⇒ 名单扩到
       **用户模板的 7 个表名类别**并改**后缀命中**（``地表垂直位移`` 命中 ``垂直位移``）。
       触发原因：用户模板的 10 张表里 9 张因「精确表名」+「强求 LET」被静默挡在门外
       ⇒ 本期测值恒等于上期 ⇒ **报告变化量全 0**（用户现场抓出）。

    · **为什么现在能扩**（证据全是真机跑出来的，不是推理）：
      ① 值侧：``tests/verify_sampling_eval.py`` 把 RAND() 换常量后与 WPS **逐格对拍 38/38 一致**
         （WPS 是独立真源，不是"同一个人的两份理解"）；
      ② 列侧：``tests/verify_sampling_wiring.py`` **开着跑** 5 期连跑
         **逐期 0 判据问题**（目标列 358→362、历史列逐格未变、生成列公式仍在）；
      ③ **三表同时接管**的真机证据：``tests/verify_sampling_dual_track.py``（双轨等价闸）
         在**生产汇总表的三张表**上跑 A 关/A 开两跑 ⇒ 结构等价 · A1 不变量（配对 6 组 /
         比对 40 格 / 差异 **0**）· 落盘值 == 计划值（12 格 / 差异 **0**）· 抽样分布等价 ·
         **判据稳定性**（另一次真实抽样结论一致）⇒ **ALL PASS · rc=0**。
    · **扩了之后的风险面变化（已知且接受）**：被接管的表里，**本期新增列从「公式」变成
      「常量」** ⇒ 模板参数改动后那一列**不会自动重算** ⇒ 需**重跑本期**
      （历史列仍保留公式，不受影响）⇒ **必须写进发布说明**（用户可见）。
    · **回退方式**：把 ``T2_SAMPLING_ENABLED`` 改回 ``False`` ⇒ 抽样列重新由 WPS 求值
      ⇒ 用户可见行为**逐字**回到升档前（本用例的姊妹条 `test_disabled_writes_nothing`
      钉住"关 ⇒ 一个字节都不写"这条回退路径）；**只缩名单**（改回一张表）也是一步回退。

    ⚠ 本用例**只钉默认值**；"关 ⇒ 不写"由 `test_disabled_writes_nothing` 单独钉，
    "灰度只接管名单内的表"由 `tests/test_sampling_wiring.py` 单独钉。
    """
    assert T2_SAMPLING_ENABLED is True, (
        "A 层已按产品决策开启；若要回退，把本常量改回 False 并同步改本用例")
    assert T2_SAMPLING_SHEETS == ("垂直位移", "水平位移", "坑外水位",
                                  "墙身测斜", "支撑轴力", "水压力", "地墙应力"), (
        "生产灰度名单被改动 ⇒ 风险面变化，必须同步更新本用例并在提交信息写明理由")


def test_grayscale_is_not_silently_ignored():
    """灰度名单**非空** ⇒ 必须真的限流（防止"名单写了却不生效"的假灰度）。

    ⚠ 2026-10-25（§113 轮 A5）：名单由**一张**扩为**三张**（生产汇总表的 3 张监测表）
    ⇒ 「长度 == 1」的口径**已过期** ⇒ 改为钉「**正好是生产那 3 张**」
    （既钉住数量、也钉住**是哪些表** ⇒ 有人偷偷加/减表会被这条抓住）。
    """
    assert T2_SAMPLING_SHEETS, (
        "灰度名单为空 ⇒ 等于全量接管；本轮决策是**限定到生产 3 张表** ⇒ 名单不得为空")
    assert T2_SAMPLING_SHEETS == ("垂直位移", "水平位移", "坑外水位",
                                  "墙身测斜", "支撑轴力", "水压力", "地墙应力"), (
        "灰度名单被改动（增/减/换表）⇒ 风险面变化，必须同步更新本用例并在提交信息写明理由：%r"
        % (T2_SAMPLING_SHEETS,))


def test_incomplete_plan_is_refused():
    """计划不完整 ⇒ **拒绝写**（fail-closed）+ 如实记跳过。"""
    ws = _FakeSheet()
    plan = _plan([_cell(2, 1.0)], skipped=[("T", "B3", "形态未登记")])
    rep = apply_sampling_plan(ws, plan, enabled=True)
    assert rep.written == 0
    assert ws.writes == []
    assert rep.error and "不完整" in rep.error
    assert rep.skipped


def test_conflated_plan_is_refused():
    """源列 == 目标列（2026-10-21 缺陷形态）⇒ **拒绝写**（不再覆写生成列公式）。"""
    ws = _FakeSheet()
    plan = _plan([_cell(2, 1.5)], source=2, target=2)
    rep = apply_sampling_plan(ws, plan, enabled=True)
    assert rep.written == 0
    assert ws.writes == []
    assert rep.error and "源列与目标列相同" in rep.error


def test_apply_writes_values_and_counts_corrected():
    """开启后：写**值**到目标列 + 逐格校验通过 + 统计"被修正"的格数。"""
    ws = _FakeSheet()
    for r in (2, 3):
        ws.values[(r, 2)] = 9.0                 # 宏预填的原值（写入前）
    plan = _plan([_cell(2, 1.5), _cell(3, 2.5, corrected=True)])
    rep = apply_sampling_plan(ws, plan, enabled=True)
    assert rep.written == 2
    assert rep.verified == 2
    assert rep.corrected == 1
    assert rep.error is None
    assert ws.values[(2, 2)] == 1.5
    assert ws.values[(3, 2)] == 2.5
    assert "写入 2 格" in rep.summary()
    assert "逐格校验通过 2 格" in rep.summary()


def test_source_formulas_are_untouched():
    """写入**只碰目标列**：源列（生成列）的公式必须原样保留。"""
    ws = _FakeSheet()
    formulas = {(2, 3): "=LET(x,1,x+RAND())", (3, 3): "=LET(x,2,x+RAND())"}
    ws.formulas.update(formulas)
    rep = apply_sampling_plan(ws, _plan([_cell(2, 1.5), _cell(3, 2.5)]), enabled=True)
    assert rep.written == 2
    assert ws.formulas == formulas, "源列公式被改动 ⇒ 下一轮抽样会停滞"


def test_takeover_target_stays_constant_when_template_parameters_change():
    """已接受取舍：接管列写常量，参数变化不会让该列自动重算。

    这条把用户可见边界钉成行为判据：目标格写入后公式必须消失；之后改模板参数格，
    目标值仍保持本次写入值。要恢复公式语义只能重跑本期（见 docs/USAGE.md §10）。
    """
    ws = _FakeSheet()
    ws.formulas[(2, 2)] = "=LET(x,1,x+RAND())"  # 目标列若原本有公式，写值必须清掉
    ws.values[(2, 4)] = 1.0                    # 模板参数格
    rep = apply_sampling_plan(ws, _plan([_cell(2, 1.5)]), enabled=True)
    assert rep.written == 1 and rep.error is None
    assert (2, 2) not in ws.formulas
    assert ws.values[(2, 2)] == 1.5
    ws.values[(2, 4)] = 999.0                  # 模拟用户改模板参数
    assert ws.values[(2, 2)] == 1.5, "接管列被参数变化重算 ⇒ 已接受的常量语义被改变"


def test_mismatch_after_write_restores_prior_values():
    """写入后逐格校验发现不符 ⇒ **恢复目标列原值** + 报错（不静默）。"""
    ws = _SilentMissSheet()
    for r in (2, 3, 4):
        ws.values[(r, 2)] = 9.0                 # 宏预填的原值
    rep = apply_sampling_plan(
        ws, _plan([_cell(2, 1.5), _cell(3, 2.5), _cell(4, 3.5)]), enabled=True)
    assert rep.error and "逐格校验失败" in rep.error
    assert rep.written == 0
    assert rep.verified == 0
    assert rep.restored == 3
    # 目标列必须回到写入前（宏预填值）
    assert [ws.values[(r, 2)] for r in (2, 3, 4)] == [9.0, 9.0, 9.0]


def test_prior_value_read_failure_refuses_write():
    """读不到目标列原值 ⇒ **拒绝写**（无法保证可回滚 ⇒ 宁可这一轮不接管）。"""
    ws = _NoReadSheet()
    rep = apply_sampling_plan(ws, _plan([_cell(2, 1.5)]), enabled=True)
    assert rep.written == 0
    assert rep.error and "无法读取目标列原值" in rep.error
    assert ws.values == {}


def test_sheet_grayscale():
    """灰度名单：只放行名单内的表；名单空 ⇒ 全放行。"""
    assert sheet_allowed("任意表", ()) is True
    assert sheet_allowed("墙顶水平位移", ("墙顶水平位移",)) is True
    assert sheet_allowed("垂直位移", ("墙顶水平位移",)) is False


# --------------------------------------------------------------------------- #
# 性能守卫（2026-10-21 真机实测：逐格写 ⇒ +89s ⇒ 必须整块写）
# --------------------------------------------------------------------------- #

def test_contiguous_rows_are_written_in_one_bulk_call():
    """连续行 ⇒ **一次整块写**（COM 往返次数与格数无关）。

    ⚠ 真机实测（标准模板 7 张表 / 1228 格）：初版**逐格**写 ⇒ 1228 次跨进程往返
      ⇒ 87ms/格 ⇒ A 层整段 **+89 秒**（run_core 合计 21.0s → 110.1s）。
      ⇒ 这条守卫把"整块写"钉死 ⇒ 改回逐格必须显式改本用例并写明理由。
    """
    ws = _FakeSheet()
    plan = _plan([_cell(r, float(r)) for r in range(2, 12)])   # 10 格连续
    rep = apply_sampling_plan(ws, plan, enabled=True)
    assert rep.written == 10
    # 写入 1 次 + 恢复 0 次 ⇒ 只有整块写那一次
    assert len(ws.range_writes) == 1, "10 个连续格应一次写完，实际 %d 次" % len(ws.range_writes)
    assert ws.range_writes[0] == (2, 2, 11, 2)
    for r in range(2, 12):
        assert ws.values[(r, 2)] == float(r)


def test_non_contiguous_rows_are_split_into_runs():
    """**不连续**的行 ⇒ 拆成多段（不能一段写 ⇒ 会写坏中间的格）。"""
    ws = _FakeSheet()
    plan = _plan([_cell(2, 1.0), _cell(3, 2.0), _cell(9, 3.0), _cell(10, 4.0)])
    rep = apply_sampling_plan(ws, plan, enabled=True)
    assert rep.written == 4
    assert len(ws.range_writes) == 2
    assert (2, 2, 3, 2) in ws.range_writes
    assert (9, 2, 10, 2) in ws.range_writes
    # 中间那格（4~8 行）**不能**被写
    assert not any(r in (4, 5, 6, 7, 8) for (r, _c, _v) in ws.writes)


def test_bulk_write_failure_falls_back_to_per_cell():
    """整块写失败 ⇒ **退回逐格**（行为与改前一致，不因优化而丢数据）。"""

    class _BrokenRange(_FakeRange):
        @_FakeRange.Value2.setter
        def Value2(self, block: Any) -> None:  # noqa: N802 - COM 属性名
            raise RuntimeError("boom")

    class _BrokenBulkSheet(_FakeSheet):
        """读走正常 Range；只有"写整块"失败（模拟 Value2 赋值不支持）。"""

        def Range(self, *args: Any) -> Any:  # noqa: N802 - COM 方法名
            base = super().Range(*args)
            if isinstance(base, _FakeRange) and base.c1 == base.c2 == 2:
                return _BrokenRange(self, base.r1, base.c1, base.r2, base.c2)
            return base

    ws = _BrokenBulkSheet()
    for r in (2, 3):
        ws.values[(r, 2)] = 9.0
    plan = _plan([_cell(2, 1.0), _cell(3, 2.0)])
    rep = apply_sampling_plan(ws, plan, enabled=True)
    assert rep.written == 2
    assert rep.verified == 2
    assert rep.error is None
    assert ws.values[(2, 2)] == 1.0
    assert ws.values[(3, 2)] == 2.0


# --------------------------------------------------------------------------- #
# ⑨ 合并格语义（§112 轮 A4 切片① · 与宏的 [MERGE-FILL-V1] 逐条对齐）
# --------------------------------------------------------------------------- #
def test_merged_cell_writes_to_top_left_anchor():
    """目标格是**合并区的非左上格** ⇒ 值必须写到**左上角**（与宏一致）。

    ⚠ 真机背景：WPS 对「合并区的非左上格」赋值会**静默忽略**（宏的注释原话，
    2026-09-06 审查 P2-19）⇒ 不做锚点映射 ⇒ 写进去的值**直接消失**
    ⇒ 读回校验失败 ⇒ 还原 + 报错（此前 Python 侧就是这种 fail-closed 表现）。
    """
    ws = _FakeSheet()
    ws.merge(3, 2, 5, 2)            # 合并区 B3:B5（左上角 = B3）
    plan = _plan([_cell(4, 7.5)])    # 计划写 B4（在合并区内，但不是左上角）
    rep = apply_sampling_plan(ws, plan, enabled=True)
    assert rep.error is None, rep.error
    assert rep.written == 1
    assert rep.verified == 1
    assert ws.values.get((3, 2)) == 7.5, "值必须落在合并区左上角"
    assert ws.values.get((4, 2)) is None, "非左上格**不得**被写入（WPS 会静默忽略）"
    assert ws.range_writes == [], "合并格路径必须**逐格写**（整块写会漏掉锚点）"


def test_merged_cell_same_area_multiple_cells_matches_macro_last_wins():
    """同一合并区里有多格计划 ⇒ **与宏一致**：后写覆盖前写、只校验最后一格、并**留痕**。"""
    ws = _FakeSheet()
    ws.merge(3, 2, 5, 2)
    plan = _plan([_cell(3, 1.0), _cell(4, 2.0), _cell(5, 3.0)])
    rep = apply_sampling_plan(ws, plan, enabled=True)
    assert rep.error is None, rep.error
    assert ws.values.get((3, 2)) == 3.0, "最后一行的值必须生效（宏是后写覆盖前写）"
    assert rep.merged_overwritten == 2, "被覆盖的格数必须**留痕**（不静默）"
    assert rep.verified == 1
    assert "合并区覆盖 2 格" in rep.summary()


def test_common_path_keeps_bulk_write_when_no_merged_cells():
    """**没有合并格**时必须走原来的整块写路径（常规路径零回归面）。"""
    ws = _FakeSheet()
    plan = _plan([_cell(2, 1.0), _cell(3, 2.0)])
    rep = apply_sampling_plan(ws, plan, enabled=True)
    assert rep.error is None, rep.error
    assert ws.range_writes, "常规路径必须仍然**整块写**（性能）"
    assert rep.merged_overwritten == 0
    assert rep.verified == 2


def test_merge_property_unavailable_falls_back_to_plain_cell():
    """``MergeCells`` 属性**不可用**（抛错）⇒ **按普通格处理**（与宏的 catch 分支一致）。"""
    ws = _FakeSheet()
    ws.merge_prop_broken = True
    plan = _plan([_cell(2, 3.0)])
    rep = apply_sampling_plan(ws, plan, enabled=True)
    assert rep.error is None, rep.error
    assert ws.values.get((2, 2)) == 3.0, "属性不可用时必须照常写该格（不猜、不拒写）"


# --------------------------------------------------------------------------- #
# ⑩ §300 C1：合并格批量探测（默认关）——严格等价 + 三态回退
# --------------------------------------------------------------------------- #
def _c1_run(monkeypatch, opts: str, merge: tuple | None = None, broken: bool = False):
    """在同一组计划上分别以开关关/开跑一遍，返回可逐项对比的结果。"""
    monkeypatch.setenv("MONITOR_PERF_OPTS", opts)
    ws = _FakeSheet()
    if merge:
        ws.merge(*merge)
    ws.merge_prop_broken = broken
    plan = _plan([_cell(2, 1.0), _cell(3, 2.0), _cell(4, 3.0)])
    rep = apply_sampling_plan(ws, plan, enabled=True)
    return dict(ws.values), rep.error, rep.verified, rep.written, list(ws.writes)


@pytest.mark.parametrize("merge,broken,label", [
    (None, False, "无合并"),
    ((3, 2, 4, 2), False, "混合（部分行合并）"),
    ((2, 2, 4, 2), False, "整区恰一个合并区"),
    (None, True, "MergeCells 属性不可用"),
])
def test_c1_bulk_probe_is_strictly_equivalent(monkeypatch, merge, broken, label):
    """C1 打开后四种形态的产物必须与逐格探测**逐项一致**（这是不丢值的根判据）。"""
    off = _c1_run(monkeypatch, "", merge, broken)
    on = _c1_run(monkeypatch, "c1", merge, broken)
    assert on == off, "%s：批量探测改变了写入结果" % label


def test_c1_mixed_merge_must_fall_back_not_assume_no_merge(monkeypatch):
    """🔴 把 None（混合）当成 False 会静默丢值：助手必须返回 None 让主链回退逐格。"""
    from monitor_tool.core.sampling_apply import _merge_anchors_bulk
    ws = _FakeSheet()
    ws.merge(3, 2, 4, 2)
    plan = _plan([_cell(2, 1.0), _cell(3, 2.0), _cell(4, 3.0)])
    assert _merge_anchors_bulk(ws, plan) is None, "混合区必须回退逐格"
    ws2 = _FakeSheet()
    assert _merge_anchors_bulk(ws2, plan) == {
        id(c): (int(c.row), int(c.col)) for c in plan.cells}, "无合并时才可整批给自身坐标"


def test_c1_switch_is_off_by_default_and_rejects_unknown_keys(monkeypatch):
    """默认关；拼错的开关名绝不静默变成"开"。"""
    from monitor_tool.utils import perf_switches
    monkeypatch.delenv(perf_switches.ENV_OPTS, raising=False)
    monkeypatch.delenv(perf_switches.ENV_ALL, raising=False)
    assert not perf_switches.on("c1")
    assert perf_switches.active() == ()
    monkeypatch.setenv(perf_switches.ENV_OPTS, "c1,typo")
    assert perf_switches.on("c1")
    assert not perf_switches.on("typo")
    assert perf_switches.active() == ("c1",)
    monkeypatch.setenv(perf_switches.ENV_ALL, "1")
    assert perf_switches.on("b2"), "全开臂用于真机批次"



# ---------------------------------------------------------------------------
# §412：落地层的判据边界（算子级变异首跑 28/40，12 个存活体）
# ---------------------------------------------------------------------------
def test_block_values_shapes_and_scalar():
    """整块读回要规整成长度为 n 的一维列表；看不懂的形状必须返回 None（走逐格兜底）。

    缺陷背景（§412 存活体 cmp-015 / bool-007 / not-010 / cmp-016）：
      · `if block is None: return None` 写成 `is not` ⇒ None 走到后面 `len(None)` 抛错；
      · `row[0] if isinstance(row,(list,tuple)) and row else None` 的 `and`→`or`
        ⇒ 标量行也会去 `row[0]` ⇒ TypeError；
      · `if not block:` 删 `not` ⇒ 空块进后续分支、长度校验失效；
      · `if len(out) != n: return None` 写成 `==` ⇒ 长度不符的块被当合法值
        ⇒ `zip` 静默截断，只写前几行（半写入，且报成功）。
    """
    import monitor_tool.core.sampling_apply as sa

    assert sa._block_values(None, 3) is None
    assert sa._block_values([], 3) is None
    assert sa._block_values([1, 2, 3], 3) == [1, 2, 3], "一维块原样"
    assert sa._block_values([[1], [2], [3]], 3) == [1, 2, 3], "二维块取每行首格"
    assert sa._block_values(7.0, 1) == [7.0], "标量视为单格"
    assert sa._block_values([1, 2], 3) is None, "长度不符必须回 None（防 zip 截断）"


def test_same_value_rejects_bool_none_and_uses_tolerance():
    """读回核对：布尔/None 一律不相等；数值按容差（含端点）；文本严格相等。

    缺陷背景（§412 存活体 bool-008 / cmp-021）：
      · `isinstance(actual, bool) or actual is None` 的 `or`→`and` ⇒ `True` 与计划值 1.0
        被判"一致"（bool 是 int 子类）⇒ 布尔被当数值放过；
      · `return actual == expected` 写成 `!=` ⇒ 文本相等判不等 ⇒ 每次写入都被当作
        "校验失败、已恢复原值"（整批拒绝写入，用户以为工具坏了）。
    """
    import monitor_tool.core.sampling_apply as sa

    assert sa._same_value(True, 1.0) is False, "布尔不许当数值"
    assert sa._same_value(False, 0.0) is False
    assert sa._same_value(None, 0.0) is False
    assert sa._same_value(1.0, 1.0) is True
    assert sa._same_value(1.0, 1.0 + 1e-10) is True, "容差内算相同"
    assert sa._same_value("abc", "abc") is True, "文本相等必须算相同（防 `!=`）"
    assert sa._same_value("abc", "abd") is False


def test_read_anchor_values_dedups_by_anchor_and_returns_none_on_failure():
    """合并区锚点读取：**同一锚点只读一次**；任一格读失败 ⇒ 整体返回 None（拒绝写）。

    缺陷背景（§412 存活体 cmp-009）：``if key in out: continue`` 写成 `not in`
    ⇒ 同一合并区的每个单元格都重复读同一个锚点（合并区两格 ⇒ 读两次），
    更糟的是后一次会把前一次的值覆盖 ⇒ 若期间值变了，回滚依据取到的是污染值。
    """
    import monitor_tool.core.sampling_apply as sa

    c1, c2 = object(), object()
    anchors = {id(c1): (2, 3), id(c2): (2, 3)}   # 同一个合并区锚点

    class _Cell:
        def __init__(self, v):
            self.Value2 = v

    class _Ws:
        def __init__(self):
            self.reads = []

        def Cells(self, r, c):
            self.reads.append((r, c))
            return _Cell(7.0)

    ws = _Ws()
    got = sa._read_anchor_values(ws, [c1, c2], anchors)
    assert got == {(2, 3): 7.0}, "同一锚点只留一份；实际=%r" % (got,)
    assert ws.reads == [(2, 3)], "重复锚点只读一次；实际=%r" % (ws.reads,)

    class _BadWs:
        def Cells(self, r, c):
            raise RuntimeError("read fail")

    assert sa._read_anchor_values(_BadWs(), [c1], anchors) is None


def test_restore_column_values_handles_missing_prior_and_partial_failure():
    """恢复目标列：只恢复有原值的格；整块失败要逐格兜底；`_MISSING` 哨兵不能丢。

    缺陷背景（§412 存活体 cmp-018 / cmp-019）：
      · `if all(v is not _MISSING for v in vals)` 写成 `is` ⇒ 有原值时反而不走整块恢复
        （逐格写 32ms/格，百格表慢 3 秒，且在 AUTO 下每格触发重算）；
      · `if v is _MISSING: continue` 写成 `is not` ⇒ 把哨兵对象写进单元格
        （真机上写成 `<object object at 0x...>`，污染用户表）。
    """
    import monitor_tool.core.sampling_apply as sa

    cell = _cell(2, 1.5)
    plan = SamplingPlan(sheet="T", source_column=1, target_column=2, seed="s")
    plan.cells = [cell]

    class _Rng:
        def __init__(self, fail=False):
            self.fail = fail
            self.Value2 = None

    class _Ws:
        def __init__(self, fail_block):
            self.fail_block = fail_block
            self.writes = []

        def Range(self, _s):
            return _Rng(self.fail_block)

        def Cells(self, r, c):
            class _C:
                def __init__(self, log):
                    self._log = log

                @property
                def Value(self):
                    return None

                @Value.setter
                def Value(self, v):
                    self._log.append((r, c, v))
            return _C(self.writes)

    # 有原值 ⇒ 整块恢复（写 Value2 一处），不逐格
    ws = _Ws(False)
    n = sa._restore_column_values(ws, plan, {2: 9.0})
    assert n == 1 and ws.writes == [], "有原值走整块恢复；实际 n=%r 逐格=%r" % (n, ws.writes)

    # 缺原值 ⇒ 跳过，绝不把哨兵写进去
    ws2 = _Ws(False)
    n2 = sa._restore_column_values(ws2, plan, {})
    assert n2 == 0, "无原值时不许写哨兵；实际恢复 %d 格" % n2
    assert all(v is not sa._MISSING for _r, _c, v in ws2.writes)


def test_corrected_count_only_counts_applied_corrections():
    """`corrected` 计数只算**真正应用过**的修正，不算只是带了修正信息的格。

    缺陷背景（§412 存活体 cmp-012 / bool-006）：
      · `c.correction is not None` 写成 `is` ⇒ 有修正信息的格被排除（计数偏小）；
      · 后半 `and c.correction.applied` 写成 `or` ⇒ 没应用的也算进去（计数虚高）
        ⇒ 报告说"修正了 N 格"，用户据此判断数据可信度，结果完全反过来。
    """
    import monitor_tool.core.sampling_apply as sa

    plan = SamplingPlan(sheet="T", source_column=1, target_column=2, seed="s")
    plan.cells = [_cell(2, 1.0, corrected=True), _cell(3, 2.0, corrected=False)]

    ws = _FakeSheet()
    rep = sa.apply_sampling_plan(ws, plan, enabled=True)
    assert rep.corrected == 1, (
        "只有 applied=True 的那格算数；实际=%r" % (rep.corrected,))


def test_summary_empty_sheets_says_wu():
    """摘要在**没有表**时必须显示「无」，不能被兜底默认值吞成空串。

    缺陷背景（§412 存活体 bool-001）：``"、".join(...) or "无"`` 的 `or`
    写成 `and` ⇒ 有表时变空串、无表时也空串，两种情形无法区分。
    """
    from monitor_tool.core.sampling_apply import ApplyReport

    rep = ApplyReport(enabled=True)
    assert "（无）" in rep.summary(), "空摘要必须写「无」；实际=%r" % (rep.summary(),)
    rep.sheets["垂直位移"] = 3
    assert "垂直位移×3" in rep.summary(), "有表时逐字列出；实际=%r" % (rep.summary(),)



def test_block_values_handles_empty_row_in_2d_block():
    """二维块里**空行**要变成 None 占位，不能去 `row[0]`（长度保持 n）。

    缺陷背景（§412 存活体 bool-007）：``isinstance(row,(list,tuple)) and row``
    的 `and`→`or` ⇒ 空行 `[]` 也满足左半（`isinstance` 为真）⇒ `row[0]` 抛 IndexError
    ⇒ 整块读回失败，调用方退回逐格（慢 100 倍），且在 AUTO 下每格触发重算。
    """
    import monitor_tool.core.sampling_apply as sa

    assert sa._block_values([[], [2], [3]], 3) == [None, 2, 3], (
        "空行必须占位 None 而非抛错；实际=%r" % (sa._block_values([[], [2], [3]], 3),))


def test_corrected_count_without_correction_field():
    """没有 correction 字段的格必须**不计入** corrected（`is not None` / `and` 两半都承重）。

    缺陷背景（§412 存活体 cmp-012 / bool-006）：
      · `c.correction is not None` 写成 `is` ⇒ 有 correction 的格被跳过；
      · `and c.correction.applied` 写成 `or` ⇒ 没有 correction 的格在右半取值时
        `None.applied` 抛 AttributeError（报告生成处直接崩），
        或有 correction 但未 applied 的格也被算进去（计数虚高）。
    """
    import monitor_tool.core.sampling_apply as sa

    plan = SamplingPlan(sheet="T", source_column=1, target_column=2, seed="s")
    # 三格：带 correction 且 applied / 带 correction 但未 applied / 完全没有 correction
    c1 = _cell(2, 1.0, corrected=True)
    c2 = _cell(3, 2.0, corrected=False)
    c3 = SamplingCellPlan(sheet="T", cell="B4", row=4, col=2, value=3.0,
                          formula="=RAND()*1", shape="flat", source_col=1, correction=None)
    plan.cells = [c1, c2, c3]
    ws = _FakeSheet()
    rep = sa.apply_sampling_plan(ws, plan, enabled=True)
    assert rep.corrected == 1, (
        "只算 applied=True 的一格，且无 correction 的格不许崩；实际=%r" % (rep.corrected,))




def test_merged_path_corrected_count_only_applied():
    """合并格路径的 `corrected` 也只算 applied=True 的格（不是只算有 correction 字段的）。

    缺陷背景（§412 存活体 cmp-012 / bool-006）：这两个变异落在
    `_apply_merged_safe` 尾部的 `c.correction is not None and c.correction.applied`
    （第 345 行，与常规路径第 238 行同形但不同处）。既有合并用例的格子全带
    `correction=CorrectionInfo(applied=False)` ⇒ `is`→`is not` 时两支都计 0，观测不到；
    本用例让一格 applied=True、一格 applied=False ⇒ 两半写反都会判红。
    """
    import monitor_tool.core.sampling_apply as sa

    ws = _FakeSheet()
    ws.merge(3, 2, 5, 2)
    plan = _plan([_cell(3, 1.0, corrected=True), _cell(4, 2.0, corrected=False)])
    rep = sa.apply_sampling_plan(ws, plan, enabled=True)
    assert rep.error is None, rep.error
    assert rep.corrected == 1, (
        "合并路径只算 applied=True 的一格；实际=%r" % (rep.corrected,))

if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))
