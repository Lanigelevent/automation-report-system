"""A 层切片②的**接线**（把 Python 轨自算的抽样值写进本期新列）。**默认关**。

✅ **2026-10-21 接线修复：源列 / 目标列分开定位 + 宏前快照**
------------------------------------------------------------
历史缺陷（保留作证据）：升档版按"唯一 ``LET``+``RAND`` 列"定位目标列，而那是
**生成列**（源列），不是宏刚插入的**本期新列**（输出列）⇒ 计划 48 格中 43 格与
输出列不一致，且生成列公式被常量覆写 ⇒ 下一轮预填复制旧值（抽样停滞）。
修复后的定位口径（两条都必须成立，否则**本表不接管**）：
  · **目标列** = 行 1「首段连续日期列」的最右一列（与宏 ``MF_DetectSheet`` 的
    ``dateCols`` / ``appendCol`` 同源）；
  · **必须恰好新增一列**：宏前快照 ``pre`` ⇒ 宏后 ``target == pre + 1``。
    宏在版式异常时会退化为 ``maxCol + 1``，批量入口还可能一次追加 N 列
    ⇒ 这两种情况目标列都不在日期段内 ⇒ 用"差一列"判据**一律不接管**（不猜）；
  · **源列** = 唯一含 ``LET``+``RAND`` 的列（生成列，只读），且必须在目标列**右侧**
    （生成列住在分析区；若跑到左边，说明版式不认识 ⇒ 不接管）。

⚠ **本模块零 `print`**：exe 内 `print` 不可见 ⇒ 那就是"空洞诊断留痕"
  （可观测性通道可达性守卫会数它）。⇒ 诊断一律走**注入的 `log` 回调**
  （生产传 `core/run_core.py` 的 `_disk_log` 持久化通道）。

📌 **列定位的现有事实**（真机实测 2026-10-20 · `tools/_probe_macro_columns.py`）
------------------------------------------------------------------------------
  · 宏在**日期区**插入一列 ⇒ **值区整体右移 1 列**（垂直位移 MU→MV、水平位移
    MV→MW、坑外水位 MU→MV）⇒ **宏前的列号不能用**；
  · 抽样列的**表头是公式**（``MU1 = =NJ2``）**不是文本** ⇒ **表头文本不能用**；
  · 每张监测表**只有一列**含 ``LET``+``RAND`` ⇒ 那是**生成列**（宏从这里取
    抽样值复制到新日期列），**不是**本期新列。

📌 **增量族（``$I$``）的填值口径**：宏的 ``_mfPrefillFromPreviousDate`` 对公式含
  ``$I$`` 的表写 ``上期值 + 增量``（这类表的生成列只产出**本期增量**）
  ⇒ 计划层必须同样加基值，否则会把"累计值"写成"本增量"。

⚠ **为什么必须宏跑完再求值**：抽样公式的基线引用是**相对的**（``lz,NA3``）
  ⇒ 宏后引用已被重写 ⇒ 宏后求值读到的基线才是**正确**的格。
"""

from __future__ import annotations

import contextlib
import datetime
import time
from collections.abc import Callable
from typing import Any

from monitor_tool.core import limit_apply, point_effect, sampling_apply, sampling_plan
from monitor_tool.utils import perf_switches

#: 日志回调（生产 = `core/run_core.py` 的 `_disk_log`；测试 = 收集器）
LogFn = Callable[[str], None]


def _t2_seed(ctx: Any) -> str:
    """本轮抽样的种子（**逐轮不同、每次运行不同、同轮内固定**；且**可复算**）。

    ⚠ **为什么不能是常量**（2026-10-21 真机批次连续两次抓出）：
      抽样数只依赖 ``(seed, 表, 格)`` ⇒ 若 seed 相同 ⇒ **每一期的抽样值都相同**
      ⇒ "抽样"退化成**固定偏移**（把同一份噪声原样搬到每一期）⇒
      ⇒ ① 那就**不是抽样**了；② 噪声区间 / 夹取概率的语义全错。
      ⚠ v1：种子取自 ``appended_dates[-1]``，该字段只在逐轮模式填 ⇒ 单趟恒空 ⇒ 落到兜底。
      ⚠ v2：时刻每调用都取 ⇒ 同轮不同表种子不同 ⇒ 改为按轮次缓存。

    ⇒ 口径：
      · **期号**（本期追加的日期；⚠ 只在**逐轮模式**有）；
      · **轮次序号**（``result.rounds_done``）⇒ 逐轮模式每轮不同；
      · **单趟模式**没有期号 ⇒ 退到**本次运行的时刻**（秒级 ⇒ 每次运行不同）；
      · 同一轮内**缓存复用**（同一轮里各表同种子 ⇒ 可预期）；
      · **可复算**：种子随写入日志落盘 ⇒ 事后能按日志复现同一批抽样值。

    🔴 **2026-10-21 修掉一个"从未生效"的缓存**
    ------------------------------------------
    上面那条"同一轮内缓存复用"**曾经是假的**：缓存挂在 ``ctx._t2_seeds`` 上，
    而 ``_RunContext`` 用了 ``__slots__`` 且**未列** ``_t2_seeds``
    ⇒ ``setattr`` 抛 ``AttributeError`` 被 ``contextlib.suppress`` 吞掉
    ⇒ 缓存**每次重建** ⇒ 实测各表种子各不相同（真机日志：
    ``a2-20261021-013051-r0`` / ``-013052-`` / ``-013056-``）。
    ⇒ 已把 ``_t2_seeds`` 列进 ``__slots__`` ⇒ 缓存真的生效。
    ⚠ **不改变统计性质**：抽样数是 ``blake2b(seed|表名|格)``（`deterministic_uniform`）
      ⇒ 表名进了哈希，即便各表共用同一种子，噪声仍**逐表独立**。
    """
    result = getattr(ctx, "result", None)
    try:
        n = int(getattr(result, "rounds_done", 0) or 0)
    except Exception:  # noqa: BLE001 - 读不到就当第 0 轮
        n = 0
    base = ""
    try:
        dates = [str(d).strip() for d in (getattr(result, "appended_dates", []) or [])]
        if dates and dates[-1]:
            base = dates[-1]
    except Exception:  # noqa: BLE001 - 读不到就退到时刻
        base = ""
    if not base:
        # 单趟模式没有期号 ⇒ 用**本次运行的时刻**（秒级）⇒ 每次运行都不同。
        # §294：显式开了 RANDOM_SEED 的用户要的是**可复现** ⇒ 用该种子当基（否则同种子两跑仍不同）
        _sk = int(getattr(ctx, "random_seed", 0) or 0)
        base = ("seed%d" % _sk) if _sk else time.strftime("%Y%m%d-%H%M%S")
    cache = getattr(ctx, "_t2_seeds", None)
    if not isinstance(cache, dict):
        cache = {}
        with contextlib.suppress(Exception):
            setattr(ctx, "_t2_seeds", cache)
    if n in cache:
        return str(cache[n])
    seed = "a2-%s-r%d" % (base, n)
    cache[n] = seed
    return seed


#: XL 日期序列号的**可接受区间**（开区间）。与宏 ``_mfIsDate`` 的字面量同源：
#: ``v instanceof Date || (20000 < v < 80000)``。
#: ⚠ 命名成常量的理由（§128 · N1）：这个口径此前只以两个字面量存在，消费方（真机对照
#:   套件）只能把整段判据**抄一份** ⇒ 生产改了口径而抄的那份不会红 ⇒「测试与生产不同源」
#:   这类假绿的温床。现在消费方一律 import 本模块的 ``first_date_run_from_row1``，
#:   判别力由 `tests/test_sampling_wiring.py` 的**边界探针**钉住（改这两个数必被看见）。
#: 20000 ≈ 1954-10-01、80000 ≈ 2189-01-26 ⇒ 覆盖本工程所有合理监测日期。
DATE_SERIAL_MIN = 20000
DATE_SERIAL_MAX = 80000


def _is_date_value(v: Any) -> bool:
    """行 1 的格是否"日期"（与宏 ``_mfIsDate`` 同口径：日期对象 / 序列号开区间）。

    ⚠ 宏用的是 ``v instanceof Date || (DATE_SERIAL_MIN < v < DATE_SERIAL_MAX)``
      ⇒ 本函数**逐字对齐**这个口径（边界**开区间**）；不要改成"只认日期对象"——
      WPS COM 读回来常常是序列号（double），只认对象会把所有日期列漏掉。
    ⚠ ``bool`` 必须**先于** ``int`` 判：Python 里 ``True == 1`` 是 `int` 子类，
      漏掉这一支则 ``TRUE``/``FALSE`` 单元格会被当成数字（虽落不在区间内，但
      ``DATE_SERIAL_MIN`` 若被调到小于 1 就会静默放行布尔值）。
    """
    if isinstance(v, (datetime.date, datetime.datetime)):
        return True
    if isinstance(v, bool):
        return False
    if isinstance(v, (int, float)):
        return DATE_SERIAL_MIN < float(v) < DATE_SERIAL_MAX
    return False


def _row1_values(block: Any, n: int) -> list[Any] | None:
    """把 COM 读回的"整行"规整成长度 ``n`` 的列表（看不懂的形状 ⇒ ``None``）。"""
    if block is None:
        return None
    if isinstance(block, (list, tuple)):
        if not block:
            return None
        head = block[0]
        vals = list(head) if isinstance(head, (list, tuple)) else list(block)
    else:
        vals = [block]                     # 单格 ⇒ 标量（真机 WPS 常见）
    if len(vals) < n:
        vals = vals + [None] * (n - len(vals))
    return vals[:n]


def first_date_run_from_row1(vals: list[Any]) -> list[int]:
    """行 1 的取值列表 ⇒「首段连续日期列」的列号（1-based，升序）；没有 ⇒ ``[]``。

    【§128 · N1 单源化】本函数是**纯函数**（只吃一个 list，不碰 COM）⇒ 它同时是
    生产 `date_run_columns_of` 的判据与真机对照套件（``tests/verify_b_layer_insert.py``）
    的判据 —— 两边**同一个实现**，不再各抄一份。
    口径（与宏 ``MF_DetectSheet`` 的 ``dateCols`` 同源）：取行 1 所有日期列，
    然后**只保留从第一个日期列开始的连续段**（分析区里那些"派生日期"单元格会求值成
    日期序列号，必须排除，否则宏的 appendCol 会被抬到分析区里去）。
    """
    dates = [c + 1 for c, v in enumerate(vals) if _is_date_value(v)]
    run: list[int] = []
    if dates:
        run = [dates[0]]
        for c in dates[1:]:
            if c == run[-1] + 1:
                run.append(c)
            else:
                break
    return run


def date_run_columns_of(ws: Any) -> list[int]:
    """行 1「首段连续日期列」的全部列号（1-based，升序）；没有 ⇒ ``[]``。

    与宏 ``MF_DetectSheet`` 的 ``dateCols`` **同源**：
      取行 1 所有日期列，然后**只保留从第一个日期列开始的连续段**
      （分析区里那些"派生日期"单元格会求值成日期序列号，必须排除，
      否则宏的 appendCol 会被抬到分析区里去）。
    ⚠ 一次 ``Range`` 读整行（性能）；读失败 ⇒ 返回 ``[]``（不接管，不猜）。
    ⚠ 连续段的判定在 `first_date_run_from_row1`（纯函数 · 单一实现）——
      本函数只负责"从 COM 把行 1 读成列表"这一段。
    """
    used = ws.UsedRange
    ncol = (used.Column or 1) + (used.Columns.Count or 1) - 1
    if ncol < 1:
        return []
    try:
        block = ws.Range(ws.Cells(1, 1), ws.Cells(1, ncol)).Value2
    except Exception:  # noqa: BLE001 - 读不到 ⇒ 视为"没有可识别的日期区"
        return []
    vals = _row1_values(block, ncol)
    if vals is None:
        return []
    return first_date_run_from_row1(vals)


def _is_sampling_source_formula(formula: str) -> bool:
    """这条公式是不是**抽样生成列**？三种随机源都认：``RAND(...)``、种子化的
    ``MOD(ABS(SIN(...)),1)``、以及**无 LET** 的 ``OFFSET(..)+RAND()*..``
    （§293：用户模板有 4 张表是这个形态 ⇒ 只认 LET 会整表静默不接管、变化量恒 0）。

    ⚠ 识别只是第一步：能不能算还要过 ``KNOWN_SHAPES`` ⇒ 没登记仍「拒绝算，不猜」。
    """
    u = (formula or "").upper()
    if "RAND(" in u:
        return True
    return ("MOD(ABS(SIN(" in u) or ("SIN(" in u and "MOD(" in u)


#: §300 C4-a（默认关）：同一张表、同一版式（ncol/nrow 不变）内的生成列定位结果。
#: 键里带 ncol/nrow ⇒ 宏插列后自动失效；宏边界再显式清一次做双保险。
_SOURCE_COL_CACHE: dict[tuple[int, int, int], int | None] = {}


def invalidate_sampling_source_cache() -> None:
    """宏跑完后清空：宏会插列/重写公式，缓存的列号不能再沿用。"""
    _SOURCE_COL_CACHE.clear()


def sampling_source_column_of(ws: Any) -> int | None:
    """在表里找出**唯一**含 ``LET``+``RAND`` 的列（1-based）；不唯一/没有 ⇒ None。

    这一列是**生成列**（源列：宏从这里取值复制到新日期列），**只读**。
    ⚠ **按公式特征定位**（不是按列号、也不是按表头文本）——理由见模块头。
    ⚠ 真机实测：模板里每张监测表**恰好一列**满足（2026-10-21 复核 10 张表）
      ⇒ 不唯一就意味着版式变了 ⇒ 返回 None（不猜）。
    """
    used = ws.UsedRange
    ncol = (used.Column or 1) + (used.Columns.Count or 1) - 1
    nrow = (used.Row or 1) + (used.Rows.Count or 1) - 1
    # §300 C4-a：键含 ncol/nrow ⇒ 宏插列后自动 miss；再配合宏边界显式 clear 双保险。
    key = (id(ws), ncol, nrow)
    if perf_switches.on("c4") and key in _SOURCE_COL_CACHE:
        return _SOURCE_COL_CACHE[key]
    got = _locate_source_column(ws, ncol, nrow)
    if perf_switches.on("c4"):
        _SOURCE_COL_CACHE[key] = got
    return got


def _locate_source_column(ws: Any, ncol: int, nrow: int) -> int | None:
    """原定位逻辑（逐字保留）：只读公式块，找**唯一**含抽样公式的列。"""
    if ncol < 1 or nrow < 1:
        return None
    nrow = min(nrow, 500)
    try:
        block = ws.Range(ws.Cells(1, 1), ws.Cells(nrow, ncol)).Formula
    except Exception:  # noqa: BLE001 - 读不到 ⇒ 视为"没有可接管的列"
        return None
    if not isinstance(block, (list, tuple)):
        block = [[block]]
    rows = block if (block and isinstance(block[0], (list, tuple))) else [[v] for v in block]
    hits: list[int] = []
    for c in range(ncol):
        for r in rows:
            v = r[c] if c < len(r) else None
            if isinstance(v, str) and _is_sampling_source_formula(v):
                hits.append(c + 1)
                break
    if len(hits) != 1:
        return None                     # 0 个或多个 ⇒ **不猜**
    return hits[0]


def capture_t2_date_snapshot(ctx: Any, log: LogFn | None = None) -> dict[str, int]:
    """**宏前**快照：每张表「行 1 首段连续日期列」的最右列号 ⇒ ``{表名: 列号}``。

    为什么必须在宏前：宏会**插入**日期列 ⇒ 宏后列号整体右移（值区还可能被
    批量追加 N 列）⇒ 只有"宏前末列 + 1"才能唯一确定**本期新列**
    （宏的 ``appendCol`` 在版式异常时会退化到 ``maxCol + 1``，那种情况下新列
    不在日期段里 ⇒ 差一列判据不成立 ⇒ 本轮不接管，绝不按"看起来最右"去猜）。

    结果挂在 ``ctx._t2_pre_dates``（``_RunContext.__slots__`` 已登记）。
    """
    snap: dict[str, int] = {}

    def _log(msg: str) -> None:
        if log is not None:
            log(msg)

    try:
        sheets = ctx.wb.Worksheets
    except Exception as exc:  # noqa: BLE001 - 快照失败不得影响主流程
        _log("! A 层：宏前日期快照读工作表失败：%r（本轮不接管抽样写入）\n" % (exc,))
        return snap
    for ws in sheets:
        name = str(getattr(ws, "Name", "") or "")
        if name.startswith("_"):
            continue
        try:
            run = date_run_columns_of(ws)
        except Exception as exc:  # noqa: BLE001 - 单表失败不影响其它表
            _log("! A 层：%s 宏前日期列定位失败：%r\n" % (name, exc))
            continue
        if run:
            snap[name] = run[-1]
    try:
        setattr(ctx, "_t2_pre_dates", snap)
    except Exception as exc:  # noqa: BLE001 - 记不下就如实留痕（后续会按缺失跳过）
        _log("! A 层：宏前日期快照写入上下文失败：%r\n" % (exc,))
    return snap


def apply_t2_sampling(ctx: Any, *, disabled: set[str] | None = None,
                      log: LogFn | None = None) -> int:
    """把 Python 轨自算的抽样值写进**本期新列**（**默认关** ⇒ 立即返回 0）。

    接管条件（**全部**成立才写；任一不成立 ⇒ 本表跳过并留痕）：
      ① 宏前快照里有本表（``ctx._t2_pre_dates``）；
      ② 宏后行 1「首段连续日期列」最右列 == 宏前末列 + 1（恰好新增一列）；
      ③ 存在唯一的 ``LET``+``RAND`` 列（源列），且在目标列**右侧**；
      ④ 计划完整（无跳过）、源≠目标（写入侧还会再拒一次）。

    :param ctx: run_core 的上下文（要 ``ctx.wb`` / ``ctx.result`` / 宏前快照）
    :param disabled: 本次**没启用**的表名集合（与 T1 预平移同口径）
    :param log: 日志回调（**不用 print** ⇒ exe 内不可见）
    :returns: 实际写入并逐格校验通过的格数（0 = 未启用 / 没有可接管的表）
    """
    # ⚠ **动态读**开关与函数（不是 import 名字）：测试与运行期要能改开关
    if not sampling_apply.T2_SAMPLING_ENABLED:
        return 0

    def _log(msg: str) -> None:
        if log is not None:
            log(msg)

    _po = point_effect.active()   # §295 逐测点参数（无 CSV ⇒ 空覆盖，行为与本轮前一致）
    pre_dates = getattr(ctx, "_t2_pre_dates", None)
    if not isinstance(pre_dates, dict):
        pre_dates = {}
    skip = disabled or set()
    written = 0
    gray_skipped: list[str] = []
    for ws in ctx.wb.Worksheets:
        name = str(getattr(ws, "Name", "") or "")
        if name.startswith("_"):
            continue
        if name in skip:
            continue
        if not sampling_apply.sheet_allowed(name):
            # ⚠【2026-10-22 单表灰度】**灰度跳过的表必须留痕**：
            #   灰度是"只接管名单内的表" ⇒ 名单外的表**不接管**（抽样仍由 WPS 求值）。
            #   若这里静默跳过，用户会看到"这张表的抽样没变"却**没有任何解释**
            #   ⇒ 尤其是**用户改了表名**时（灰度按精确名匹配 ⇒ 不命中），
            #   用户完全无从判断"是没接管"还是"接管了但值一样"。
            #   ⇒ 汇总成**一行**留痕（逐表留痕太吵：生产表 3 张、外壳表 10 张）。
            gray_skipped.append(name)
            continue
        pre = pre_dates.get(name)
        if pre is None:
            _log("! A 层：%s 缺宏前日期快照 ⇒ 跳过（不猜目标列）\n" % name)
            continue
        try:
            run = date_run_columns_of(ws)
        except Exception as exc:  # noqa: BLE001 - 单表失败不影响其它表
            _log("! A 层：%s 定位日期列失败：%r\n" % (name, exc))
            continue
        if not run:
            _log("! A 层：%s 宏后没有日期列 ⇒ 跳过\n" % name)
            continue
        target = int(run[-1])
        if target != int(pre) + 1:
            # 宏未按"在日期区末尾插一列"执行（退化到 maxCol+1 / 批量追加 N 列）
            # ⇒ 新列位置不唯一 ⇒ **一格都不写**（宁可本轮不接管）
            _log("! A 层：%s 宏后日期末列 %d（宏前 %d）⇒ 不是恰好新增一列 ⇒ 跳过\n"
                 % (name, target, int(pre)))
            continue
        try:
            source = sampling_source_column_of(ws)
        except Exception as exc:  # noqa: BLE001 - 单表失败不影响其它表
            _log("! A 层：%s 定位生成列失败：%r\n" % (name, exc))
            continue
        if source is None:
            _log("! A 层：%s 未找到唯一的生成列（LET+RAND）⇒ 跳过\n" % name)
            continue
        if int(source) <= target:
            # 生成列应在分析区（日期区右侧）；跑到左边说明版式不认识 ⇒ 不接管
            _log("! A 层：%s 生成列 %d 不在目标列 %d 右侧 ⇒ 跳过\n"
                 % (name, int(source), target))
            continue
        base = target - 1 if len(run) >= 2 and run[-2] == target - 1 else 0
        seed = _t2_seed(ctx)          # ⚠ **不要**再包前缀（函数已带 a2-）
        try:
            plan = sampling_plan.plan_from_com(
                ws, name, source_column=int(source), target_column=target,
                base_column=base, seed=seed, overrides=_po)
        except Exception as exc:  # noqa: BLE001
            _log("! A 层：%s 生成计划失败：%r\n" % (name, exc))
            continue
        limit_apply.apply_from_config(plan, ws, getattr(ctx, "config_values", None),
                                      log=_log, overrides=_po)  # §294 限差 / §295 逐点报警线
        rep = sampling_apply.apply_sampling_plan(ws, plan)
        if rep.error:
            _log("! A 层：%s 写值失败：%s\n" % (name, rep.error))
            continue
        written += rep.written
        for cell in plan.cells:
            try:
                ctx.result.sampling_plan.append({
                    "sheet": cell.sheet, "cell": cell.cell, "row": cell.row,
                    "col": cell.col, "source_col": cell.source_col,
                    "target_col": cell.col, "base": cell.base,
                    "value": cell.value, "formula": cell.formula,
                    "rand": cell.rand,
                    "corrected": bool(cell.correction.applied)
                    if cell.correction is not None else False,
                })
            except Exception:  # noqa: BLE001 - 留痕失败不影响写入本身
                continue
        if rep.written:
            _log("A 层自算抽样：%s 源列 %d → 目标列 %d 写入 %d 格"
                 "（逐格校验通过 %d，其中被修正 %d，种子 %s）\n"
                 % (name, int(source), target, rep.written, rep.verified,
                    rep.corrected, seed))
    if gray_skipped:
        # 灰度未接管的一行留痕（让"这张表为什么没变"可解释）
        _log("A 层：%d 张表未接管（不在灰度名单「%s」）：%s —— 这些表的抽样仍由 WPS 求值\n"
             % (len(gray_skipped), "、".join(sampling_apply.T2_SAMPLING_SHEETS) or "无",
                "、".join(gray_skipped)))
    return written
