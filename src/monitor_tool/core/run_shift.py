# -*- coding: utf-8 -*-
"""T1「本次 → 上次」平移链（**从 run_core.py 拆出** · §99 行数债轮）。

这块是**一条完整的能力链**，自洽、不与 run_core 互相依赖：

* **计算模式治理**：进宏前切 MANUAL、跑完恢复（否则宏的重算会污染下一轮基线）；
* **闸门**：配置不允许平移 / 0 张表 / 异常 ⇒ **明确回退**（速度回退、数据路径不变）；
* **预平移**：把「本次」的值搬到「上次」；
* **失败回退**：搬错了就把原值还原（并如实留痕）。

为什么拆
--------
``run_core.py`` 既是「跑一次」的编排，又塞着这条与编排无关的**平移链**
⇒ 读编排的人要跳过 600 行与主线无关的代码；改平移的人怕碰主线。
⇒ 本模块只放这条链，``run_core`` 显式导入 ⇒ 旧路径
（``from ...run_core import _prefill_shift_sheet`` 等）**继续可用**。

⚠ **搬移不改行为**：判定、顺序、回退条件**逐字保留** —— 真正的判据是
真机套件 ``verify_t1_dual_track.py``（双轨等价闸）与主套件，不是本文件的排版。
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

from monitor_tool.core.macro_columns import (
    CUR_HEADER_PREFIXES,
    PREV_HEADER_PREFIXES,
    header_pairs,
)
from monitor_tool.core.sheet_sync import (
    _iter_switch_rows,
    _last_row,
    _safe_com_val,
)
from monitor_tool.utils.applog import app_logger
from monitor_tool.utils.log import _disk_log
from monitor_tool.wps import com_guard
from monitor_tool.wps.com_guard import ComCallTimeout
from monitor_tool.wps.wps_com import _safe_com_op, _safe_com_setattr

#: 计算模式常量（Excel 的 xlCalculation* 枚举）——【T1 · 2026-10-18】宏期计算模式治理。
XL_CALC_AUTOMATIC = -4105      # xlCalculationAutomatic
XL_CALC_MANUAL = -4135         # xlCalculationManual


def _enter_macro_calc_mode(ctx) -> None:
    """【T1 · 2026-10-18】宏执行前置手动计算——性能治理，非正确性依赖。

    实测背景（P7 取证轮）：宏的 4 个列追加步骤占单次运行 126~251s，成本三要素之一
    是 **auto-calc 全程开启**——平移/占位/预填每写一格（数千格），WPS 都同步重算
    其依赖的分析列（微基准实测 +27ms/格：逐格写 auto 开 32ms vs auto 关 5.1ms）。
    把宏期切到 MANUAL，这些增量重算全部推迟到宏结束后**一次**全簿重算。

    ⚠ 为什么随机参数的写入**不**纳入 MANUAL：参数写在宏之前（_inject_random_values），
    宏的预填要读 RAND 列的**新参数下的**缓存值；若参数写也在 MANUAL 下，就必须在
    写参与宏之间再插一次显式重算，否则预填读到旧参数的噪声——那是 P0 级错数据。
    参数写保持 auto-calc（格数有限、代价有界），MANUAL 只包宏执行本身。

    ⚠ 为什么必须**先做** _prefill_na_before_macro 再调本函数（2026-10-18 E2E 实证）：
    宏的预填把 LET(RAND) 列的**缓存值**复制进新日期列，而 LET 的 lz 引用「上次高程」
    列；宏内 _mfShiftCurrentToPrevious 先把该列改写为「本次高程」列的值——auto-calc
    开启时这次改写连带重算 LET（预填复制到 fresh 值），MANUAL 下该链条断裂 ⇒ 预填
    复制到旧基线算出的值（地表垂直位移实测 step=+0.6mm 超出 MaxDeviationNow=0 的
    夹取范围；数学上新参数下 step 不可能 >0.5mm）。预平移让宏内的同值覆盖变得
    **值中立**，LET 缓存保持 fresh。

    ⚠ 为什么**逐轮模式不启用**本函数：逐轮宏（MF_AppendNextDateColumn）不走平移，
    但其末尾的 MF_FixRateFormula 会改「上次高程」列的指向——MANUAL 下这次改变不
    触发重算，下一轮预填就会读到旧基线（与改前行为不同且无 E2E 覆盖）。逐轮保持
    自动计算（行为与改前逐字一致），单趟才享优化。

    失败语义：设不上只损失优化（auto-calc 照旧），不影响正确性 ⇒ 响亮告警不抛错。

    【2026-10-18 审查修复】进入前**记下用户原本的计算模式**（`ctx._calc_orig`），
    退出时还原它而不是硬写 AUTOMATIC —— 该属性是 Application 级（整个 WPS 进程），
    用户若本来就用「手动计算」，跑完一次工具就被改成自动，属于越界修改用户设置。
    """
    _set_calc_manual(ctx)


# 宏侧三个步骤入口的表名匹配模式（macro.js：AddVerticalDisplacementColumn /
# AddWaterLevelColumn / AddHorizontalDisplacementColumn 的 findSheetsByPattern）。
# 预平移只动这些表——名字不匹配的表宏根本不会处理，动它就是改用户数据。
_MACRO_STEP_NAME_PATTERNS = ("垂直位移", "水平位移", "坑外水位")
# 宏侧「是否允许执行列追加」的全局闸门键（JSA：MF_IsEnabled() 读 ENABLE_MONITOR_FILL；
# 四步 runStep 各读一个 BATCH_*）。预平移必须与这些闸门同源，否则会出现
# 「宏整段跳过、Python 却平移了」⇒「上次」列永久停在错值且无报错（Cody 2026-10-18 审查）。
# ⚠ 不含 BATCH_WEATHER：天气步骤只查天气、不追加日期列，与平移无关；把它算进来
# 会在"只关天气"时无谓地放弃提速（实测模板里 BATCH_STRUCTURE 由补丁补建，默认 true）。
_GATE_KEYS = ("ENABLE_MONITOR_FILL", "BATCH_DISPLACEMENT_V", "BATCH_DISPLACEMENT_H",
              "BATCH_WATER_LEVEL", "BATCH_STRUCTURE")
# 宏 _mfShiftCurrentToPrevious 的表头配对前缀（去掉前缀后剩余文本相等才配对）。
# 📌 **单一真源在 `core/macro_columns.py`**（2026-10-20 抽出）：A 层切片②
#    也要"按表头定位本期新列"⇒ 两边共用同一份实现 ⇒ 不再是"同一语义两处"。
_CUR_HEADER_PREFIXES = CUR_HEADER_PREFIXES
_PREV_HEADER_PREFIXES = PREV_HEADER_PREFIXES


def _macro_flag(v: Any) -> bool:
    """**逐字对齐 JSA** 的布尔判定，不得放宽。

    JSA 原文：
      `getVal(key, "true")` → 值若为 null/undefined/'' **返回默认 "true"**；
      随后 `.toString().toLowerCase() === "true"`。

    因此：空值 ⇒ True；其余必须**恰好**是 "true"（大小写不敏感，**不 trim**）。
    ⚠ 不能接受 "1"/"是"/"on"/" true "：那会让 Python 认为"宏会执行"而实际宏整段
    跳过 ⇒ Python 平移了、宏没平移 ⇒「上次」列永久错值（Cody 2026-10-18 审查）。
    """
    if v is None:
        return True
    s = v if isinstance(v, str) else str(v)
    if s == "":
        return True
    return s.lower() == "true"


def _macro_gate_allows_shift(cfg) -> tuple[bool, str]:
    """宏的全局闸门是否允许执行追加（→ 允许预平移）。返回 (允许?, 原因)。

    **fail-closed**：读不到就判"不允许"，调用方随后维持 auto-calc。
    代价只是慢回改前水平；猜错则会写坏「上次」列 —— 两者不对等。

    语义与 JSA 严格对齐：
      · `MF_IsEnabled()` = `ENABLE_MONITOR_FILL`（getVal 默认 "true"，**键缺失视为 true**）；
      · `runStep` 的 `BATCH_*` 同上；
      · 因此"键缺失"是**允许**（宏也会执行），"键存在且非 true"才是**拒绝**。
    """
    try:
        last = _last_row(cfg)
    except Exception as e:  # noqa: BLE001 - 读不到配置表即不敢优化
        return False, "读取配置表末行失败：%r" % (e,)
    if not last or last < 1:
        return False, "配置表为空"
    try:
        col_a = _read_col_block(cfg, 1, 1, last)
        col_b = _read_col_block(cfg, 1, 2, last)
    except Exception as e:  # noqa: BLE001 - 同上
        return False, "读取闸门键失败：%r" % (e,)
    if len(col_a) != last or len(col_b) != last:
        return False, "闸门读取长度不符（A=%d B=%d 期望 %d）" % (len(col_a), len(col_b), last)
    vals: dict[str, Any] = {}
    for i, k in enumerate(col_a):
        s = str(k).strip() if k is not None else ""
        if s in _GATE_KEYS:
            vals[s] = col_b[i]
    if "ENABLE_MONITOR_FILL" in vals and not _macro_flag(vals["ENABLE_MONITOR_FILL"]):
        return False, "ENABLE_MONITOR_FILL 非 true（宏整段跳过）"
    off = [k for k in _GATE_KEYS[1:] if k in vals and not _macro_flag(vals[k])]
    if off:
        return False, "%s 非 true（该类别宏不追加／不平移）" % "、".join(off)
    return True, "ok"


def _read_col_block(ws: Any, r1: int, c: int, r2: int) -> list:
    """一次数组读一列（r1..r2），**保证返回长度恰为 (r2-r1+1)**（空 -> None）。

    两段式：先 `Range.Value2` 批量读，形状/长度不符或抛错则退回逐格 `.Cells`。
    长度必须**保证**而不是"读到几个算几个"：调用方用 `zip` 配对两列写回，
    一旦一侧短了，`zip` 会**静默截断** ⇒ 只平移前几行（半平移），且新列的
    LET 已按新基线重算 ⇒ 那一列永久错值（Cody 2026-10-18 审查指出）。
    """
    n = r2 - r1 + 1
    if n <= 0:
        return []
    try:
        v = ws.Range(ws.Cells(r1, c), ws.Cells(r2, c)).Value2
    except Exception:  # noqa: BLE001 - 批量读不可用即退回逐格
        v = None
        bulk_ok = False
    else:
        bulk_ok = True
    if bulk_ok:
        if v is None:
            return [None] * n
        if not isinstance(v, (list, tuple)):
            # 单格标量：只有 n==1 才合法
            return [v] if n == 1 else _read_col_cells(ws, r1, c, r2)
        out = []
        for row in v:
            if isinstance(row, (list, tuple)):
                out.append(row[0] if row else None)
            else:
                out.append(row)
        if len(out) == n:
            return out
        return _read_col_cells(ws, r1, c, r2)
    return _read_col_cells(ws, r1, c, r2)


def _read_col_cells(ws: Any, r1: int, c: int, r2: int) -> list:
    """逐格读一列（回退路径）。异常**向上抛**——读不到盘绝不当成空值。"""
    return [ws.Cells(r, c).Value2 for r in range(r1, r2 + 1)]


def _write_col_block(ws: Any, r1: int, c: int, values: list) -> None:
    """一次数组写一列（N×1 二维数组；一维数组会被 WPS 静默填成同值，故必须二维）。"""
    r2 = r1 + len(values) - 1
    ws.Range(ws.Cells(r1, c), ws.Cells(r2, c)).Value2 = [[v] for v in values]


def _write_cell(ws: Any, r: int, c: int, v: Any) -> None:
    """逐格写一格（数组写失败时的回退路径，与宏的 `ws.Cells(r, pc).Value2 = v` 同语义）。"""
    ws.Cells(r, c).Value2 = v


@dataclass
class _ShiftRestoreTarget:
    """一对「本次→上次」列在**预平移前**的两侧快照（供宏后校正 / 失败回滚）。

    为什么需要它（2026-10-20 真机双轨闸实证）
    ----------------------------------------
    「本次时间/本次日期」这类列的公式是 `=上次+1`：预平移先写「上次=本次」，
    随后的显式 Calculate 会把「本次」推进一天；宏在 MANUAL 下再平移一次时，
    推进后的「本次」又被写进「上次」⇒ **「上次」比正确值多走一期**（实测
    支撑轴力 25 格：运行前本次 2021-12-18 → 运行后上次 2021-12-19）。
    ⇒ 宏结束后必须按**预平移前**的快照把「上次」列校正回来；宏失败时则整体
    回滚（否则会留下"上次=本次"而宏没有追加新列的半成品）。

    ⚠ **列定位必须按表头文本，不能用快照里的列号**：宏追加日期列时是**插入**
    一列（实测 支撑轴力 max_col 31→32，右侧所有列号 +1）⇒ 宏后按旧列号写会
    落到错列（实测误写 894 格，还改掉了「变化速率」的公式）。``prev_header``
    是预平移时与该列配对的**原始表头字符串**，宏后用它重新定位（同名多列取
    最后一列，与宏的配对语义一致）。

    字段：``prev_before`` / ``cur_before`` 与数据行一一对应（行 2 起）。
    """

    ws: Any
    prev_header: str
    prev_col_before: int
    prev_before: list
    cur_before: list


def _prefill_shift_sheet(ws: Any, plan: list | None = None) -> bool:
    """对单表预演宏的「本次→上次」平移（**与 JSA `_mfShiftCurrentToPrevious` 同源**）。

    ``plan`` 非空时，每对列在写入前把两侧快照追加进去（供
    ``_restore_shift_plan`` 在宏后校正/回滚）；不传则完全不额外读盘
    （既有单测与"只看平移本身"的调用保持原行为）。


    **同源依据（2026-10-20 实测比对）**：把模板 JSA 里的
    `_mfShiftCurrentToPrevious` 抽出来逐条对（`tools/template_macro.py` /
    `core/template_patch.py::_read_bin_js` + `brace_extract`），两侧规则如下：

    | 维度 | 宏（JSA） | 本函数 |
    |---|---|---|
    | 配对 | 表头以「本期/本次」开头取 `substring(2)` 为 key，`cur[key]`；以「上期/上次」开头取 `prev[key]`；key 相同才配对 | 同（`_CUR_HEADER_PREFIXES` / `_PREV_HEADER_PREFIXES` + 后缀相等） |
    | 读 | **先整列快照**「本次」再写（两段式：避免写行 2 后公式链变化） | 同（`nb` 先读全列，再写） |
    | 写 | 只写「本次」**非空**的行；**源为空 ⇒ 绝不碰目标格**（目标格可能带公式，写回缓存值会毁掉公式） | 同（本函数） |
    | 批量 | 头部**连续非空段**一次二维数组写；数组写失败（合并单元格等）整段回退逐格；其余非空行逐格写 | 同（本函数） |
    | 相同 | 宏**没有**「值相等就跳过」的判断 ⇒ 照样写（写相同值同样触发一次重算） | 同（旧版的「相同不写」优化已删） |
    | 表头 | **只认字符串**；**不 trim**（`h.substring(2)`，带空格即不配 / 带尾空格须两侧一致） | 同（本函数） |
    | 空表 | `maxRow < 2` 跳过 | 同 |

    ⚠ **修掉的两处真实同源缺陷（2026-10-20）**：
      ① 旧版把「本次」列为空的行也写了一遍（写回旧的「上次」**缓存值**）⇒
         **把目标格里的公式换成了静态值**（宏明确不写这些格）；
      ② 旧版对表头 `str().strip()`，会把宏不认的 `" 本次高程"` 认成一对 ⇒
         多平移宏不会动的列。
    该路径**自 2026-10-20 起已启用**（`T1_MACRO_MANUAL_ENABLED = True`；§377 按 M6 更正过时表述）——
    一旦偏离宏的语义就会造成「上次」列错值/公式被毁 ⇒ 下面这些语义必须**逐条对齐宏**。
    """
    ur = ws.UsedRange
    ncol = (ur.Column or 1) + (ur.Columns.Count or 1) - 1
    nrow = (ur.Row or 1) + (ur.Rows.Count or 1) - 1
    if ncol < 2 or nrow < 2:
        return False
    hdr = ws.Range(ws.Cells(1, 1), ws.Cells(1, ncol)).Value2
    if not isinstance(hdr, (list, tuple)):
        hdr = [[hdr]]
    row1 = hdr[0] if hdr and isinstance(hdr[0], (list, tuple)) else hdr
    # 【与宏逐字同源】配对口径已抽到 ``core/macro_columns.py``（**单一真源**）：
    #   只认**字符串**表头；**不 trim**（" 本次高程" 不配对、"本次高程 " 的 key
    #   带尾空格并只与同样带尾空格的「上次… 」配对）；key 取前缀后的后缀；
    #   **同名多列取最后一列**（宏的 `cur[key] = i` 覆盖赋值语义）。
    #   ⚠ 旧实现曾 `strip()` 表头 ⇒ 会把宏不认的 `" 本次高程"` 认成一对
    #     ⇒ 多平移宏不会动的列（2026-10-20 已修，见本函数 docstring）。
    pairs = header_pairs(row1)
    did = False
    for c_col, p_col, p_hdr in pairs:
        # 两段式（与宏同源）：**先整列快照**「本次」，再写「上次」——
        # 写行 2 后「本次」列的公式链可能变化（=Y$2/=X2+1 这类）⇒ 逐行实时读会把
        # 「已滚动的本次」再滚一次 ⇒ 上次=本次 ⇒ 速率分母归零 ⇒ #DIV/0!（E08b）。
        nb = _read_col_block(ws, 2, c_col, nrow)
        if not nb:
            continue
        if plan is not None:
            # 先读「上次」原值再写（回滚要用）。⚠ 顺序不能反：写完再读拿到的是新值。
            # prev_header 是宏后重新定位该列的唯一依据（宏会插入日期列 ⇒ 列号会变）。
            pb = _read_col_block(ws, 2, p_col, nrow)
            plan.append(_ShiftRestoreTarget(ws=ws, prev_header=p_hdr,
                                            prev_col_before=p_col,
                                            prev_before=pb, cur_before=list(nb)))
        # 头部**连续非空段**（与宏的 _ssN 同口径）⇒ 一次二维数组写（省 COM 往返）
        head = 0
        while head < len(nb) and nb[head] is not None:
            head += 1
        if head:
            try:
                _write_col_block(ws, 2, p_col, nb[:head])
            except Exception:  # noqa: BLE001 - 数组写失败（合并单元格等）⇒ 整段回退逐格
                for i in range(head):
                    _write_cell(ws, 2 + i, p_col, nb[i])
            did = True
        # 其余行：逐格写，且**源为空 ⇒ 绝不碰目标格**
        # （目标格可能带公式；写回缓存值会毁掉公式 ⇒ 宏明确不写这些格）。
        for i in range(head, len(nb)):
            v = nb[i]
            if v is None:
                continue
            _write_cell(ws, 2 + i, p_col, v)
            did = True
    return did


def _same_cell_value(a: Any, b: Any) -> bool:
    """两个单元格值是否"同一个值"（浮点留 1e-9 余量；日期/文本按等值）。

    注意**不能**用双限差那种宽容差：这里要抓的是"日期被多推了一期"
    （差值 = 1 天），容差放宽只会放过真错。
    """
    if a is None or b is None:
        return a is b
    if isinstance(a, bool) or isinstance(b, bool):
        return a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(float(a) - float(b)) <= 1e-9
    return a == b


def _write_cell_runs(ws: Any, col: int, cells: list[tuple[int, Any]]) -> None:
    """把 ``[(行号, 值)]`` 按**连续行**分组写：优先二维数组，失败回退逐格。

    校正的脏格通常只占少数行；分组后常见情况是一次数组写（回滚时是整段），
    既避免逐格 COM 往返，也保持与预平移/宏相同的写入形态。
    """
    i = 0
    n = len(cells)
    while i < n:
        j = i
        while j + 1 < n and cells[j + 1][0] == cells[j][0] + 1:
            j += 1
        run = cells[i:j + 1]
        try:
            _write_col_block(ws, run[0][0], col, [v for _r, v in run])
        except Exception:  # noqa: BLE001 - 数组写失败（合并单元格等）⇒ 整段回退逐格
            for r, v in run:
                _write_cell(ws, r, col, v)
        i = j + 1


def _find_col_by_header(ws: Any, header: str) -> int | None:
    """在表头行按**原始文本精确匹配**定位列；同名多列取**最后一列**。

    ⚠ 不能在宏后沿用预平移时的**列号**：宏追加日期列是**插入**一列（实测
    支撑轴力 max_col 31→32、右侧所有列号 +1）⇒ 按旧列号写会落到错列
    （真机实测把日期写进「变化速率」并毁掉公式，误写 894 格）。
    同名取最后一列 = 宏 `prev[key] = i` 的赋值语义（后者覆盖前者）。
    """
    ur = ws.UsedRange
    ncol = (ur.Column or 1) + (ur.Columns.Count or 1) - 1
    if ncol < 1:
        return None
    hdr = ws.Range(ws.Cells(1, 1), ws.Cells(1, ncol)).Value2
    if not isinstance(hdr, (list, tuple)):
        hdr = [[hdr]]
    row1 = hdr[0] if hdr and isinstance(hdr[0], (list, tuple)) else hdr
    found = None
    for i, v in enumerate(row1, start=1):
        if isinstance(v, str) and v == header:
            found = i
    return found


def _restore_one_target(t: _ShiftRestoreTarget, *, macro_ok: bool) -> int:
    """校正/回滚一对列，返回实际写入的格数。

    判据（与 T1 的 A1 不变量同源：运行后「上次」== 运行前「本次」）：
      · 宏成功：源非空的行 ⇒ 期望 = **运行前**「本次」；源为空的行走宏不会写，
        但若因重算"长出"了值而被宏写了，恢复运行前「上次」（宏在 AUTO 下不写这些格）。
      · 宏失败：只回滚预平移真正写过的行（源非空）⇒ 期望 = 运行前「上次」，
        让随后（AUTO）的宏看到与改前完全一致的基线。
    只写**与期望不同**的格；空快照（两侧都无值）不产生任何写。
    """
    cur = t.cur_before
    prev = t.prev_before
    col = _find_col_by_header(t.ws, t.prev_header)
    if col is None:
        # 宏可能删列/改表头：此时写任何列都是猜 ⇒ 明确判失败，由调用方响亮留痕。
        raise RuntimeError("宏后找不到表头「%s」（列被删除或改名）" % t.prev_header)
    post = _read_col_block(t.ws, 2, col, 1 + len(cur))
    dirty: list[tuple[int, Any]] = []
    for i, (c_val, p_val) in enumerate(zip(cur, prev)):
        if c_val is None:
            if not macro_ok or p_val is None:
                continue
            want = p_val
        else:
            want = c_val if macro_ok else p_val
        have = post[i] if i < len(post) else None
        if not _same_cell_value(have, want):
            dirty.append((2 + i, want))
    if dirty:
        _write_cell_runs(t.ws, col, dirty)
    return len(dirty)


def _restore_shift_plan(plan: list, *, macro_ok: bool) -> bool:
    """按预平移快照校正（成功）/回滚（失败）所有列。返回是否**全部**成功。

    **永不抛错**：单列失败只记日志并继续（其它列仍应恢复）；返回 False 让调用方
    响亮留痕。这里的失败意味着「上次/上期」列可能停在错值 ⇒ 绝不当成无事发生。
    """
    if not plan:
        return True
    ok = True
    restored = 0
    for t in plan:
        try:
            restored += _restore_one_target(t, macro_ok=macro_ok)
        except Exception as e:  # noqa: BLE001 - 见 docstring：不中断其它列
            ok = False
            # 【2026-10-20】走**持久化**日志通道而非裸 print：exe 是 console=False，
            # stdout→devnull ⇒ print 在用户机器上**看不见**（守卫
            # `_verify_observability_reachable` 的棘轮只许下降，也不允许新增裸 print）。
            _disk_log("! T1 预平移%s失败（%s）：%r —— 该列可能停在错值，"
                      "请勿保存本文件，关闭 WPS 后从备份重试。\n"
                      % ("校正" if macro_ok else "回滚", t.prev_header, e))
    if restored:
        app_logger.info("T1 预平移%s：%d 格（%s）"
              % ("校正" if macro_ok else "回滚", restored,
                 "运行后「上次/上期」已对齐运行前「本次/本期」" if macro_ok
                 else "宏未成功，已恢复运行前「上次/上期」"))
    return ok


def _disabled_sheets_for_shift(cfg: Any) -> set[str]:
    """读配置表的「工作表自动新增数据开关」，返回**宏会跳过**的表名集合。

    与 JSA `readSheetSwitches` **逐字同源**：
    ``v = Cells(r,2).Value2; if (_mfIsEmpty(v)) v = "true";
    map[k] = (v.toString().toLowerCase() === "true");``
    其中 ``_mfIsEmpty`` = ``null / undefined / ""`` ⇒ **空值默认启用**；
    且**不 trim**（" true " ⇒ 禁用、"TRUE" ⇒ 启用、"1" ⇒ 禁用）。
    不在开关表里的表 ⇒ 宏 fail-open 默认启用（本函数同样不返回它）。

    读单元格的异常**向上抛**：调用方据此 fail-closed（读不到就不做预平移）。
    """
    disabled: set[str] = set()
    last = _last_row(cfg)
    for r, key in _iter_switch_rows(lambda rr, c: _safe_com_val(cfg, rr, c), last):
        v = _safe_com_val(cfg, r, 2)
        if v is None or v == "":
            continue
        if str(v).lower() != "true":
            disabled.add(key)
    return disabled


def _prefill_na_before_macro(ctx) -> bool:
    """【T1 配套 · 2026-10-18】宏前在 Python 侧预演「本次→上次」平移。

    根因（2026-10-18 E2E 实证，见 _enter_macro_calc_mode docstring）：宏的预填把
    LET(RAND) 列缓存值复制进新日期列，LET 的 lz 引用「上次高程」列；宏内平移先
    改写该列，auto-calc 靠这次写入连带重算 LET。MANUAL 下链条断裂 ⇒ 预填复制到
    旧基线算出的值（双限差 E2E A 案例实测 step=+0.6mm）。

    解法：切 MANUAL **之前**用 Python 把同样的平移做一遍（2D 数组读写 + 一次显式
    Calculate）⇒ LET 列按新基线重算为 fresh；宏内再写一次只是同值覆盖 ⇒ 值中立。

    返回 False = 未生效，调用方**不得**设 MANUAL（回退 auto-calc 保正确）。

    【2026-10-20 真机双轨闸实证 · 二次平移】预平移 + 显式 Calculate 会把
    `=上次+1` 这类「本次时间/日期」推进一期；宏在 MANUAL 下再平移一次时，
    推进后的「本次」被写进「上次」⇒ 运行后「上次」比运行前「本次」多一期
    （实测 25 格）。本函数因此把每对列的**平移前两侧快照**记入 `ctx._t1_shift_plan`，
    由 `_run_single` 在宏结束后、最终重算前校正（宏失败则回滚）。

    【2026-10-18 审查修复 · 三道 fail-closed 闸门】原实现只按"表名是否含
    垂直/水平位移、坑外水位"决定要不要平移，而宏的判据是四重的：
      ① `MF_IsEnabled()`（=ENABLE_MONITOR_FILL）→ 否则整段 return；
      ② 各 `runStep` 的 `BATCH_*` → 否则该类别全部跳过；
      ③ `MF_IsSheetEnabled(nm)` → 否则该表跳过；
      ④ 结构检测（`prof.dateCols.length===0 && prof.pointIdCol<1`）→ 否则跳过。
    且打过的补丁 `MF_FixRateFormula()` 只在 `okCount>0` 时执行。
    ⇒ 宏跳过了某表、Python 却平移了它，且 okCount=0 时「上次」列会**永久**停在
    错值（本次变化量恒 0）而**无任何报错**。故现在：
      · ① / ② 不同意 → 整体不做（返回 False，维持 auto-calc）；
      · ③ 读不到开关 → 整体不做（原为 fail-open，会与宏相反）；
      · 一张表都没平移 → 返回 False（避免"白设 MANUAL"）。
    代价是某些配置下退回改前速度；收益是这条静默改错数据的路径被关掉。
    """
    # ---- 闸门 ①②：全局开关（与宏同源，fail-closed）----
    _cfg = ctx.cfg_sheet
    _ok, _why = _macro_gate_allows_shift(_cfg)
    if not _ok:
        app_logger.info(f"宏前预平移跳过：{_why} ⇒ 本次不做该优化（维持自动计算，数据路径与改前一致）。")
        return False

    # ---- 闸门 ③：工作表开关（读不到 → 不放行）----
    try:
        disabled = _disabled_sheets_for_shift(_cfg)
    except Exception as e:  # noqa: BLE001 - 读不到开关就不敢优化（宏的判定与我们不可比对）
        app_logger.info(f"宏前预平移跳过：读取工作表开关失败（{e!r}）⇒ 无法与宏侧判定对齐，"
              "本次不做该优化（维持自动计算）。")
        return False

    n_sheets = 0
    # 每对列在平移前的两侧快照：宏后校正「上次/上期」用（见 _ShiftRestoreTarget）。
    # ⚠ 只在本函数最终成功时才挂到 ctx；失败路径当场回滚，不留半成品。
    plan: list[_ShiftRestoreTarget] = []
    _t0 = time.time()
    try:
        # 预平移的写也置 MANUAL：auto-calc 下每次数组写都会触发一次增量重算
        #（实测 12 次写多花约 16s），写完只做一次显式 Calculate。
        # 失败路径必须恢复到**用户原本的模式**（不是硬写 AUTO）——本函数返回 False 时
        # 调用方不会设 MANUAL，残留手动模式会让后面的宏（auto-calc 假设）行为漂移。
        _set_calc_manual(ctx)
        for ws in ctx.wb.Worksheets:
            name = str(getattr(ws, "Name", "") or "")
            if name.startswith("_"):
                continue
            if name in disabled:
                continue
            # 【2026-10-18 审查修复 · 覆盖面】此处**不再按表名过滤**。
            # 旧实现只处理"垂直位移/水平位移/坑外水位"三类，实测这漏掉了 4 张表
            # （墙身测斜 / 支撑轴力 / 水压力 / 地墙应力）——它们同样有「本期↔上期」
            # 「本次↔上次」表头，宏的 _mfShiftCurrentToPrevious 照样会平移它们，而
            # 它们的 RAND 公式是 `=OFFSET(F2,0,-2)+RAND()*…`（相对偏移到被平移列）
            # ⇒ MANUAL 下不重算 ⇒ 新列预填到旧基线的值且无报错。
            # 无表头对的表由 _prefill_shift_sheet 自身返回 False（自然跳过，零副作用）。
            if _prefill_shift_sheet(ws, plan=plan):
                n_sheets += 1
        if not n_sheets:
            # 没有一张表被平移 ⇒ 预平移没有产生任何前置效果，此时再切 MANUAL
            # 只会让宏的平移在 MANUAL 下空转（没有任何 LET 被预先重算），收益为 0、风险非 0。
            _restore_calc_mode(ctx)
            app_logger.info("宏前预平移：0 张表（无需预演）⇒ 本次不做该优化（维持原计算模式）。")
            return False
        _safe_com_op(ctx.app.Calculate,
                     main_hwnd=ctx.main_hwnd, pid_set=ctx.pids)
        # 只有走到这里（平移 + 显式重算都成功）才把校正计划交给宏后的收尾。
        ctx._t1_shift_plan = plan
        app_logger.info(f"宏前预平移：{n_sheets} 张表（{time.time() - _t0:.1f}s；"
              "本次→上次已预演，RAND/LET 列已按新基线重算）。")
        return True
    except Exception as e:  # noqa: BLE001 - 失败即回退原模式，正确性优先
        # ⚠ 已经写出去的平移必须**当场回滚**：调用方随后会在 AUTO 下照常跑宏，
        # 若留着「上次=本次」，宏再平移一次 ⇒ 日期列被多推一期（真机实测 25 格）。
        # 回滚后显式重算一次：「本次时间/日期」是 `=上次+1` ⇒ 让公式值也回到运行前。
        if plan:
            if not _restore_shift_plan(plan, macro_ok=False):
                # 持久化通道（同 _restore_shift_plan 内的理由：print 在 exe 内不可达）
                _disk_log("! 预平移回滚不完整 —— 本文件可能已被提前改写。"
                          "请勿保存，关闭 WPS 后从备份重试。\n")
            try:
                _safe_com_op(ctx.app.Calculate,
                             main_hwnd=ctx.main_hwnd, pid_set=ctx.pids)
            except Exception as _ce:  # noqa: BLE001 - 已在失败路径，重算失败只留痕
                _disk_log(f"! 预平移回滚后的重算失败：{_ce!r}"
                          "（公式列可能停在旧值）\n")
        _restore_calc_mode(ctx)
        app_logger.info(f"! 宏前预平移失败：{e!r}——本次运行维持原计算模式（速度回退，数据不受影响）。")
        return False


def _set_calc_manual(ctx) -> bool:
    """切到手动计算，并**记下用户原值**（只记一次）。返回是否真的切过去。

    `_calc_touched` 是"我们是否动过这个属性"的唯一判据：只有动过才允许在退出时
    还原——否则一次"压根没优化"的运行（闸门关闭 / 预平移 0 张表）也会去写
    `Application.Calculation`，等于凭空改用户设置（Cody 2026-10-18 审查指出）。
    """
    if getattr(ctx, "_calc_touched", False):
        return True
    if getattr(ctx, "_calc_orig", None) is None:
        try:
            # 【W0-3】真实 COM 走超时护栏：WPS 卡住时「读属性」同样会永久阻塞。
            # 假对象（单测）由 guard_com_get 内部直接取值，语义与改前一致。
            ctx._calc_orig = int(com_guard.guard_com_get(
                ctx.app, ("Calculation",),
                timeout=com_guard.op_timeout(), operation="读取 Calculation"))
        except Exception:  # noqa: BLE001 - 读不到就按 AUTO 兜底（改前行为）
            ctx._calc_orig = None
    try:
        _safe_com_setattr(ctx.app, "Calculation", XL_CALC_MANUAL,
                          main_hwnd=ctx.main_hwnd, pid_set=ctx.pids)
    except ComCallTimeout:
        # 超时 ⇒ WPS 已无响应：必须**中止本轮**（后续 Save/Close 都会短路），
        # 不能当"优化失败"继续跑——那会把错误归因成"仅影响速度"。
        raise
    except Exception as e:  # noqa: BLE001 - 优化项失败不得中断运行
        app_logger.info(f"! 设置手动计算失败（本次运行维持原模式，仅影响速度不影响数据）：{e!r}")
        return False
    ctx._calc_touched = True
    return True


def _restore_calc_mode(ctx) -> None:
    """把应用级计算模式还原成**进入前的原值**；从未切过则**什么都不做**。

    `Application.Calculation` 是整个 WPS 进程的属性，不是工作簿属性：用户若本来就
    用「手动计算」，跑一次工具就被改成自动，属于越界修改用户设置（Cody 2026-10-18 审查）。
    """
    if not getattr(ctx, "_calc_touched", False):
        return
    want = getattr(ctx, "_calc_orig", None)
    if want is None:
        want = XL_CALC_AUTOMATIC
    try:
        # 【W0-3 · 2026-10-30】改用 _safe_com_setattr：旧写法传 lambda ⇒ 绑定方法
        # 探测拿不到「目标对象 + 方法名」⇒ 落回**无超时**直调，这一处属性设置
        # 成了护栏盲区（WPS 卡住时同样会永久阻塞）。
        _safe_com_setattr(ctx.app, "Calculation", want,
                          main_hwnd=ctx.main_hwnd, pid_set=ctx.pids)
        ctx._calc_touched = False
    except Exception as e:  # noqa: BLE001 - 见 _exit 的 docstring
        app_logger.info(f"! 恢复计算模式失败（WPS 可能停留在手动计算模式，请手动恢复）：{e!r}")


def _exit_macro_calc_mode(ctx) -> None:
    """【T1 · 2026-10-18】宏执行后恢复自动计算并**显式全簿重算一次**。

    为什么必须有显式重算：MANUAL 期间宏写入的值不进公式缓存，保存落盘的就是
    陈旧缓存值 ⇒ 分析列显示旧数据而**无任何报错**（本项目最忌的静默错数据）。
    顺序为「先 Calculate 再恢复 AUTO」：显式重算把脏格一次清完，随后切 AUTO
    面对的是干净工作簿，不会触发第二次全簿重算。

    两半都独立 try：恢复失败只留告警（用户 WPS 会话停留在手动模式，可自行恢复）；
    重算失败同样**不抛错中断保存**——丢数据比缓存陈旧更糟，但必须响亮留痕，
    并提示用户手动重算后再用（工作簿此时仍在 WPS 中开着）。

    【2026-10-18 审查修复 · 出口也要受开关约束】本函数在 `_run_single` 的 finally 里
    **无条件**被调用。T1 关闭时若照旧执行，会做两件有害的事：
      ① 多一次全簿重算（改前根本没有这一步），且 RAND 是 volatile ⇒ **多抽一次随机数**
         ⇒ 与"关闭优化"的预期语义不符（Cody 审查指出）；
      ② 更危险：`_restore_calc_mode` 在从未切过 MANUAL 时若写 AUTO，会把用户**原本的
         手动计算设置**静默改掉。
    ⇒ 未真正切过 MANUAL（`_calc_touched` 为假）就**整体退出**，等价于本函数不存在。
    """
    if not getattr(ctx, "_calc_touched", False):
        return
    try:
        _safe_com_op(ctx.app.Calculate,
                     main_hwnd=ctx.main_hwnd, pid_set=ctx.pids)
    except Exception as e:  # noqa: BLE001 - 见 docstring：不中断保存，但必须留痕
        app_logger.info("! 宏后全簿重算失败：保存的文件可能带陈旧缓存值（分析列未反映本期新列）。"
              f"请在 WPS 中手动重算（F9）后再使用。原因：{e!r}")
    try:
        _restore_calc_mode(ctx)
    except Exception as e:  # noqa: BLE001 - 见 docstring
        app_logger.info(f"! 恢复计算模式失败（WPS 可能停留在手动计算模式，请手动恢复）：{e!r}")
