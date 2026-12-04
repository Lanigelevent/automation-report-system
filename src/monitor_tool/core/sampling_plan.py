"""T2 阶段 1 A 层 · 切片② 准备件：产出"新列该写什么值"的**计划**（**不接线**）。

为什么先做"计划层"
----------------
切片②要让 **Python 轨自己拥有抽样**（自己算 + 自己写值）⇒ 这是 E1-b
「本轮是否施加了修正」**真正**可判的前提（回读侧已证不可判定，见
`core/limit_judge.py` 顶部第三段）。

但"接线"（改生产写值路径）风险高：一旦 A 层算错 ⇒ **直接改坏用户数据**。
⇒ 按阶段纪律（一行开关回退 + 先证据后接线），本模块先把
**"算出该写什么值"这件事**做成**纯函数 + 可测**的一层：

    计划层（本模块）            接线层（core/sampling_wiring.py）
    ─────────────────         ────────────────────────────
    读工作簿 → 定位抽样格      按计划**写值**（覆盖公式，不写公式）
    → 形态校验 → 求值          → 真机验证"输出列值 == 计划值"
    → 输出 (行, 值, 修正判定)   → 开关关时行为与现在逐字一致

✅ **2026-10-21 接线修复：源列与目标列已显式分开**
--------------------------------------------------
升档版把"源列（生成列，读公式）"与"目标列（本期新列，写值）"绑成了同一列
（真机 48 格中 43 格不一致，且覆写生成列公式）⇒ 本模块 API 已改为
**必须同时传 ``source_column`` 与 ``target_column``**（无默认值 ⇒ 忘传直接报错，
不再存在"从哪列算就写回哪列"的隐式路径）：
  · 公式从 ``source_column`` 读、求值上下文也用它（公式自己的列位）；
  · 计划格位/种子坐标用 ``target_column``（本期落盘格）；
  · :attr:`SamplingPlan.conflated` 暴露"两列相同"这一形态，写入侧**拒写**。

⚠ **本模块不写任何文件**（只产出计划）⇒ 现有行为零变化。
输入侧的关键事实（2026-10-20 真机实测）
----------------------------------------
  · 模板的抽样公式位于**生成列**（LET+RAND 形态）；宏插入日期列后，把抽样值
    **复制到本期新列**（新列是值、不是公式）⇒ 计划层要能分别读"源列公式"与
    "目标列位置"，**不能**假设二者是同一列；
  · 公式里的 `lz`（上次值）/ `mf`（对照值）是**相对引用**（`NA3` / `OFFSET(F2,0,5)`）
    ⇒ 插列后指向会变 ⇒ **必须在宏跑完之后**（新列已存在、引用已重写）才求值
    ⇒ 计划层的输入因此是"**宏跑完后的状态**"；
  · ⚠ 宏的插入与重算都**只在 WPS 会话内存里**（尚未落盘）⇒ 计划层**不能**只读
    磁盘文件 ⇒ ⇒ 本模块做成**回调式**（"给我公式、给我值"）⇒
    **openpyxl 适配器**（读文件）与 **COM 适配器**（读会话）都能用 ⇒ 同一套逻辑。
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

# 列号→列字母：§128 · N2 收敛到 `core/column_ref.py`（单一事实源，本模块只转发）。
from monitor_tool.core.column_ref import col_letter as _col_letters
from monitor_tool.core.sampling import (
    CorrectionInfo,
    EvalContext,
    UnsupportedShape,
    classify,
    deterministic_uniform,
    evaluate,
)

#: 计划里每格的取值方式：写入时**必须写值**（不是公式）。
#:
#: ⚠ 写公式是**致命的**：WPS 随后的重算会用**它自己的** ``RAND()`` 覆写那个值
#:   ⇒ ① 值被改成另一个样本；② "工具知道本次抽样"当场失效（E1-b 又不可判）。
#:   ⇒ 与现有宏行为一致（宏就是把算好的**值**复制进日期列）。
WRITE_VALUES_ONLY = "values"

#: 读**公式**的回调：``(行) -> 公式文本 | None``
ReadFormula = Callable[[int], Any]
#: 读**值**的回调：``(行, 列) -> 任意值``
ReadValue = Callable[[int, int], Any]


@dataclass
class SamplingCellPlan:
    """一格的写入计划。

    ⚠ ``col`` 是**目标列**（本期新列，要写值）；``source_col`` 是公式所在的
      **源列**（生成列，只读）——两者必须不同（2026-10-21 写错列的根因就是把
      它们当成了同一列）。
    """

    sheet: str
    cell: str
    row: int
    col: int
    formula: str
    shape: str
    value: float
    correction: CorrectionInfo | None = None
    rand: float = 0.0
    source_col: int = 0
    #: 增量族的基值（上一期输出列同行的值；累计族恒 0）—— ``value = base + 增量``
    base: float = 0.0


@dataclass
class SamplingPlan:
    """一张（或一组）表的写入计划。

    :param source_column: 抽样公式所在列（**生成列**，只读；1-based）
    :param target_column: 本期新增列（**输出列**，只写值；1-based）
    :param base_column: 上一期输出列（**增量族**求累计值时读取；0 = 不用）
    """

    sheet: str
    source_column: int
    target_column: int
    seed: str
    cells: list[SamplingCellPlan] = field(default_factory=list)
    #: 跳过的格与原因（**如实留痕**，不静默）
    skipped: list[tuple[str, str, str]] = field(default_factory=list)
    #: 形态名 → 格数
    shapes: dict[str, int] = field(default_factory=dict)
    #: 上一期输出列（增量族：``value = 基值 + 增量``；0 = 计划里没有增量格）
    base_column: int = 0
    #: 是否含**增量族**格（宏的口径：公式里出现 ``$I$`` ⇒ 新列 = 上期值 + 增量）
    incremental: bool = False

    @property
    def ok(self) -> bool:
        """计划是否**完整**（没有跳过任何抽样格）。

        ⚠ 接线前必须为真：跳过意味着"这一格的值仍由 WPS 的 ``RAND()`` 决定"
          ⇒ 工具对这一格**不知道**本次抽样 ⇒ E1-b 对这一行**不可判**。
        """
        return not self.skipped

    @property
    def conflated(self) -> bool:
        """源列与目标列是否被绑成同一列（**2026-10-21 已知缺陷形态**）。

        ⇒ 写入侧必须拒写：同一列意味着"从生成列算、又写回生成列"
          ⇒ 覆写公式 + 分析读的输出列没变。
        """
        return int(self.source_column) == int(self.target_column)

    def summary(self) -> str:
        """一行摘要（供日志/摘要用）。"""
        extra = "，增量基值列 %d" % self.base_column if self.incremental else ""
        return ("%s 源列 %d → 目标列 %d%s：计划 %d 格（形态 %s），跳过 %d 格%s"
                % (self.sheet, self.source_column, self.target_column, extra,
                   len(self.cells),
                   "、".join("%s×%d" % (k, v) for k, v in sorted(self.shapes.items())) or "无",
                   len(self.skipped), "" if self.ok else " ⚠（不完整）"))


def plan_sampling_column(read_formula: ReadFormula, read_value: ReadValue,
                          sheet: str, *, source_column: int, target_column: int,
                          seed: str, base_column: int = 0,
                          max_rows: int = 3000, overrides: Any = None,
                          row_filter: Any = None) -> SamplingPlan:
    """算出**本期新列该写什么值**（纯函数：只读回调 ⇒ 不碰任何文件）。

    :param read_formula: 读**源列**公式的回调 ``(行) -> 文本 | None``
    :param read_value: 读值的回调 ``(行, 列) -> 值``
    :param sheet: 目标表名
    :param source_column: 抽样公式所在列（生成列，只读；1-based）
    :param target_column: 本期新增列（写值；1-based）
    :param seed: 抽样种子（同一 seed + 同一目标格 ⇒ 同一值 ⇒ 可复算）
    :param base_column: **增量族**的上一期输出列（0 = 未提供）；公式含 ``$I$``
        时按宏的口径写 ``基值 + 增量``（宏的 ``_mfPrefillFromPreviousDate``
        对 ``$I$`` 族就是这么填的，漏掉这一步会把"累计值"写成"本增量"）
    :param max_rows: 扫描行数上限（防"幻影 UsedRange"拖死）
    :param row_filter: 可选 ``(行) -> bool``；只给「有效数据行」生成写入计划。
        ``None``（默认）⇒ **逐字保持原行为**（``plan_from_file`` 与全部既有判据
        都走这条）。由 :func:`plan_from_com` 传入，见 :func:`_effective_data_rows`：
        ``UsedRange`` 行尾常是幻影（空白行仍带 RAND 公式），不过滤就会往空行写值。

    ⚠ **种子坐标用目标列**（``target_column``）：抽样值属于"本期这一格"，
      而不是生成列的格；换期 ⇒ 目标列变 ⇒ 坐标变（再加轮次种子）⇒ 值不同。
    """
    plan = SamplingPlan(sheet=sheet, source_column=source_column,
                        target_column=target_column, seed=seed,
                        base_column=int(base_column or 0))

    def _resolve(row: int, col: int) -> Any:
        """按 (行, 列) 读一个格的值（供求值器顺着 lz / mf 引用取基线）。"""
        try:
            return read_value(row, col)
        except Exception:  # noqa: BLE001 - 读不到按空处理，不崩
            return None

    for r in range(1, max_rows + 1):
        if row_filter is not None and not row_filter(r):
            continue
        try:
            raw = read_formula(r)
        except Exception:  # noqa: BLE001 - 读不到这一行就跳过
            continue
        if not (isinstance(raw, str) and raw.startswith("=")):
            continue
        raw = re.sub(r"MOD\(ABS\(SIN\(\(\d+\+ROW\(\)\*13\+COLUMN\(\)\*7\)\*0\.7391\)\*10000\),1\)",
                     "RAND()", raw)        # §294 归一须先于 RAND 判断（种子化式里没有 RAND）
        if overrides is not None:
            raw = overrides.apply(sheet, r, raw)[0]   # §295 逐测点参数（只用于求值）
        if "RAND" not in raw.upper():
            continue                       # 不是抽样格（派生式/其它公式）
        coord = cell_ref(r, target_column)
        if (shape := classify(raw)) is None:
            plan.skipped.append((sheet, coord, "形态未登记（拒绝算，不猜）"))
            continue
        # 🔴 增量族：宏把「上期累计值 + 本期增量」填进新列（判据与宏同源：
        #   公式里出现 `$I$` 即增量族）⇒ 少加基值就会把累计值写成增量。
        base = 0.0
        if "$I$" in raw.upper():
            plan.incremental = True
            if not plan.base_column:
                plan.skipped.append((sheet, coord, "增量形态但缺少上一期输出列（拒绝算）"))
                continue
            try:
                base_raw = read_value(r, plan.base_column)
            except Exception as exc:  # noqa: BLE001 - 读不到基值 ⇒ 不猜
                plan.skipped.append((sheet, coord, "读增量基值失败：%r" % (exc,)))
                continue
            # 宏的口径：基值为空 / 非数值 ⇒ 按 0（新列从 0 起算）
            if isinstance(base_raw, (int, float)) and not isinstance(base_raw, bool):
                base = float(base_raw)
        rand = deterministic_uniform(seed, sheet, coord)
        # ⚠ 求值上下文用**源列**：公式自己的列位在生成列（相对引用已由宏重写，
        #   但 EvalContext.col 仍应如实表达"这条公式住在哪一列"）。
        ctx = EvalContext(sheet=sheet, row=r, col=source_column, rand_value=rand,
                          resolve=_resolve)
        try:
            res = evaluate(raw, ctx)
        except UnsupportedShape as exc:
            plan.skipped.append((sheet, coord, "形态不支持：%s" % exc))
            continue
        if res.error is not None:
            plan.skipped.append((sheet, coord, "求值出错 %s" % res.error))
            continue
        if not isinstance(res.value, (int, float)) or isinstance(res.value, bool):
            plan.skipped.append((sheet, coord, "求值结果不是数值（%r）" % (res.value,)))
            continue
        plan.cells.append(SamplingCellPlan(
            sheet=sheet, cell=coord, row=r, col=target_column, formula=raw,
            shape=shape, value=float(res.value) + base, correction=res.correction,
            rand=rand, source_col=source_column, base=base))
        plan.shapes[shape] = plan.shapes.get(shape, 0) + 1
    return plan


def plan_from_opx(wbf: Any, wbv: Any, sheet: str, *,
                  source_column: int, target_column: int, seed: str,
                  base_column: int = 0, max_rows: int = 3000,
                  overrides: Any = None) -> SamplingPlan:
    """**openpyxl 适配器**：从已落盘的工作簿产出计划（读文件版本）。"""
    plan = SamplingPlan(sheet=sheet, source_column=source_column,
                        target_column=target_column, seed=seed,
                        base_column=int(base_column or 0))
    if sheet not in wbf.sheetnames:
        plan.skipped.append((sheet, "-", "表不在工作簿里"))
        return plan

    def _read_formula(row: int) -> Any:
        return wbf[sheet].cell(row=row, column=source_column).value

    def _read_value(row: int, col: int) -> Any:
        return wbv[sheet].cell(row=row, column=col).value

    return plan_sampling_column(
        _read_formula, _read_value, sheet,
        source_column=source_column, target_column=target_column,
        seed=seed, base_column=base_column, max_rows=max_rows, overrides=overrides)


#: "还没进缓存"的哨兵（区分「没缓存过」与「缓存了但整列读失败」）。
_UNSET: Any = object()


def _effective_data_rows(ws: Any, nrow: int, target_column: int,
                         col_cache: dict) -> set[int] | None:
    """**有效数据行**集合（§329）：挡住「幻影 UsedRange」里带 RAND 公式的空白行。

    判据按语义、不按列字母（§327/§328 已连踩多次「验证对象选错 = 结论错」）：
      · 点号候选列 = 1 / 2（本仓 10 张真模板里，8 张点号在 col1，
        墙顶水平位移与立柱水平位移在 col2，col1 是空或方向标签）；
      · **新列左邻** = `target_column - 1`，即上一期日期列（新列插在日期矩阵
        末尾）⇒ 覆盖点号列纵向合并的表（支撑轴力 / 地墙应力，col1 只在合并区
        左上格有值，光看 col1 会漏 30 行 —— 那是比幻影值更严重的**真漏写**）。
      三列任一有值 ⇒ 该行是数据行；幻影区三列全空 ⇒ 排除。

    **fail-open 是硬要求**：任何一次整列读失败、或算出的集合为空 ⇒ 返回 ``None``
    ⇒ 调用方不过滤。判不准时宁可照旧写（可能多写幻影值），也绝不漏写真数据。
    """
    cols = [1, 2]
    if target_column > 1:
        cols.append(int(target_column) - 1)
    snapshots = []
    for c in dict.fromkeys(cols):
        snap = _com_col(ws, c, nrow, "Value2")
        if snap is None:                      # 整列读失败 ⇒ 不猜
            return None
        snapshots.append(snap)
        # 复用给 `_read_value`：本轮多读的列**不再重复读**（COM 往返净增 1 次而非 2 次，
        # 既有性能判据 `range_reads <= 4` 因此逐字成立，变异基线也不必重跑）。
        col_cache.setdefault(c, snap)
    rows: set[int] = set()
    for r in range(2, nrow + 1):
        for snap in snapshots:
            v = snap.get(r)
            if v is None or v == "":
                continue
            # 方向标签行（"南北方向"/"东西方向"）**不是数据行**（§291 同款口径）：
            # 双块表用它分块，若把它当有效行会让过滤集合只剩这一行 ⇒ 反而漏写全部数据行。
            if isinstance(v, str) and "方向" in v:
                continue
            rows.add(r)
            break
    return rows or None                       # 空集 ⇒ 不判，照旧


def _data_row_filter(rows: set[int]):
    """闭包工厂（避免 lambda 赋值触发 E731）。"""
    def _is_data_row(row: int) -> bool:
        return row in rows
    return _is_data_row


def plan_from_com(ws: Any, sheet: str, *,
                  source_column: int, target_column: int, seed: str,
                  base_column: int = 0, max_rows: int = 3000,
                  overrides: Any = None) -> SamplingPlan:
    """**COM 适配器**：从**WPS 会话内**的工作表产出计划（读内存态）。

    :param source_column: 抽样公式所在列（生成列，只读）
    :param target_column: 本期新增列（写值）
    :param base_column: 上一期输出列（增量族求累计值的基值；0 = 不用）

    ⚠ 为什么必须有这一条：宏插入日期列与重算都**只发生在会话内存里**
      （尚未落盘）⇒ 读磁盘文件会拿到**旧状态**（新列还不存在、引用还是旧的）
      ⇒ 计划层必须能读**会话内**的公式与值。

    ⚠ 读法用**整列快照**（一次 Range ⇒ 二维数组）而不是逐格 COM 调用
      （几百次 COM 往返会明显拖慢，且 WPS 忙时逐格调用更易卡）。

    🔴 **2026-10-21 真机实测（性能缺陷，已修）**
    ------------------------------------------
    原实现里，被引用到的**其它列**（抽样公式的基线列：上一期列 / 对照列）走的是
    **逐格** ``ws.Cells(row, col).Value2`` ⇒ 1228 个抽样格 × 每格 1~3 次跨进程往返
    ⇒ **约 3000+ 次 COM 调用** ⇒ 实测 **87ms/格** ⇒ 真实负载上 A 层整段要 **89 秒**
    （run_core 合计 21.0s → 110.1s，**+424%**）。
    ⇒ 现改为：被引用的列**按需整列快照**（一次 Range ⇒ 字典）⇒
      COM 往返次数从"格数 × 引用数"降到"**被引用的列数**"（实测 2~5 次）。
    ⚠ 语义不变：整列快照与逐格读**读的是同一批格**；整列读失败 ⇒ 退回逐格
      （**不**静默当空 —— 基线读成 0 会让抽样值算错）。
    """
    used = ws.UsedRange
    ncol = (used.Column or 1) + (used.Columns.Count or 1) - 1
    nrow = (used.Row or 1) + (used.Rows.Count or 1) - 1
    if ncol < 1 or nrow < 1:
        return SamplingPlan(sheet=sheet, source_column=source_column,
                            target_column=target_column, seed=seed,
                            base_column=int(base_column or 0))
    nrow = min(nrow, max_rows)
    formulas = _com_col(ws, source_column, nrow, "Formula") or {}
    values = _com_col(ws, source_column, nrow, "Value2") or {}
    # 被引用列的整列快照缓存（列号 → {行号: 值}；None = 整列读失败 ⇒ 退回逐格）
    col_cache: dict[int, dict[int, Any] | None] = {source_column: values}

    def _read_formula(row: int) -> Any:
        """读该行的**公式**（会话内）。"""
        return formulas.get(row)

    def _read_value(row: int, col: int) -> Any:
        """读一个格的值（源列走快照；其它列**整列快照**，按需加载并缓存）。"""
        if col == source_column:
            return values.get(row)
        cache = col_cache.get(col, _UNSET)
        if cache is _UNSET:
            cache = _com_col(ws, col, nrow, "Value2")
            col_cache[col] = cache
        if cache is None or row > nrow:
            # 整列读失败 / 该行超出快照行数（罕见）⇒ 退回逐格读
            try:
                return ws.Cells(row, col).Value2
            except Exception:  # noqa: BLE001 - 读不到按空处理
                return None
        return cache.get(row)

    # [PHANTOM-ROW-GUARD] §329：幻影 UsedRange 的空行也带 RAND 公式，
    # 不过滤就会往空白行写值（墙身测斜真机实测 877 行 / 新列 942 格）。
    # 过滤失败一律 fail-open（见 _effective_data_rows），不丢真数据。
    data_rows = _effective_data_rows(ws, nrow, int(target_column), col_cache)
    row_filter = _data_row_filter(data_rows) if data_rows is not None else None

    return plan_sampling_column(
        _read_formula, _read_value, sheet,
        source_column=source_column, target_column=target_column,
        seed=seed, base_column=base_column, max_rows=max_rows,
        overrides=overrides, row_filter=row_filter)


def _com_col(ws: Any, col: int, nrow: int, attr: str) -> dict[int, Any] | None:
    """读一整列（COM 一次 Range ⇒ 二维数组）⇒ ``{行号: 值}``。

    :param attr: ``"Formula"``（公式文本）或 ``"Value2"``（缓存值）
    :returns: ``None`` = **整列读失败**（调用方须退回逐格读，不得静默当空）
    """
    out: dict[int, Any] = {}
    try:
        rng = ws.Range(ws.Cells(1, col), ws.Cells(nrow, col))
        block = getattr(rng, attr)
    except Exception:  # noqa: BLE001 - 读不到 ⇒ 返回 None（调用方如实降级）
        return None
    if not isinstance(block, (list, tuple)):
        block = [[block]]
    if block and isinstance(block[0], (list, tuple)):
        for i, row in enumerate(block):
            if row:
                out[i + 1] = row[0]
    else:
        for i, v in enumerate(block):
            out[i + 1] = v
    return out


def plan_from_file(path: str, sheet: str, *, source_column: int,
                   target_column: int, seed: str,
                   base_column: int = 0) -> SamplingPlan:
    """从**文件**产出计划（打开两次：公式版 + 值版）。

    ⚠ 只读；**不写任何文件**。
    """
    try:
        import openpyxl  # ADR-3-lazy: openpyxl 较重，延迟导入避免拖慢模块导入
    except Exception as exc:  # noqa: BLE001
        plan = SamplingPlan(sheet=sheet, source_column=source_column,
                            target_column=target_column, seed=seed,
                            base_column=int(base_column or 0))
        plan.skipped.append((sheet, "-", "openpyxl 不可用：%r" % exc))
        return plan
    try:
        wbf = openpyxl.load_workbook(path, data_only=False, read_only=False)
        wbv = openpyxl.load_workbook(path, data_only=True, read_only=False)
    except Exception as exc:  # noqa: BLE001
        plan = SamplingPlan(sheet=sheet, source_column=source_column,
                            target_column=target_column, seed=seed,
                            base_column=int(base_column or 0))
        plan.skipped.append((sheet, "-", "打开失败：%r" % exc))
        return plan
    try:
        return plan_from_opx(wbf, wbv, sheet,
                             source_column=source_column,
                             target_column=target_column, seed=seed,
                             base_column=base_column)
    finally:
        for w in (wbf, wbv):
            try:
                w.close()
            except Exception:  # noqa: BLE001
                pass


def cell_ref(row: int, col: int) -> str:
    """公开版：``(行, 列)`` → ``"A1"``（与 `core.sampling.parse_ref` 互逆）。"""
    return "%s%d" % (_col_letters(col), row)
