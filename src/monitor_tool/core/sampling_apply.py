"""把 A 层计划**写进** WPS 会话（**写值不写公式**）。

这是 T2 阶段 1 A 层 · 切片② 的"写值"半边（另一半是"算"⇒ `core/sampling_plan.py`）。

✅ **2026-10-21 接线修复：源列/目标列已分开 + 写入后逐格校验**
------------------------------------------------------------------
历史缺陷（回退原因，保留作证据）：
  · 升档版把 **生成列 G**（唯一 ``LET``+``RAND`` 列）当成本期新列 **E**
    ⇒ 计划 48 格中 **43 格**与输出列不一致，且 G 列公式被常量覆写
    ⇒ 下一轮预填复制旧值（抽样停滞）。真机证据见
    ``logs/_accept_a_layer_probe.py``。
  · 旧"12 格一致"证据是**同义反复**（写进去再读同一个格），从未验证输出列。
修复后的硬性质（本模块负责）：
  ① :attr:`core.sampling_plan.SamplingPlan.conflated` 为真（源列 == 目标列）
     ⇒ **拒绝写**（已知缺陷形态，绝不允许再次发生）；
  ② 写入**只落在目标列**（计划格 ``col``），源列公式**一个字节都不碰**；
  ③ 写入前先读**目标列原值**，写入后**逐格读回校验**；任一格不符
     ⇒ **恢复原值**并报错（目标列原本是宏预填的值，恢复后与分析读到的旧状态一致）；
     读不到原值 ⇒ **拒绝写**（无法保证可回滚）。

**性能结论仍然有效（仅在开关打开时相关）**：2026-10-21 真机 A/B 实测（标准模板
7 张表 / 1228 个抽样格）发现：**初版是逐格读写**（读侧逐格 COM 取基线列、写侧逐格
``Cells().Value=``）⇒ **+89 秒**（run_core 合计 21.0s → 110.1s，**+424%**）
⇒ 已把**两侧都改成整块**（读侧按列懒加载整列快照、写侧按连续行段一次整块写）
⇒ COM 往返次数从"格数级"降到"列/段级"。

📌 **开关打开时的行为**：写入目标列的是**值**（``Range.Value2=``）。目标列
  （本期新列）本来就是宏预填的**值**、没有公式 ⇒ 写它**不会**替换任何公式；
  生成列（源列）始终保留 ``LET+RAND`` 公式，逐期重算不受影响。

🔴 **fail-closed**：计划**不完整**（有跳过 ⇒ 某些格仍由 WPS 的 ``RAND()`` 决定
  ⇒ 工具对那些格**不知道**本次抽样）⇒ **拒绝写**（宁可这一轮不接管，
  也不能"一半接管一半不知道"⇒ E1-b 在半接管状态下**不可判**）。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

from monitor_tool.core import merge_probe
from monitor_tool.core.sampling_plan import SamplingPlan, cell_ref
from monitor_tool.utils import perf_switches

#: 开关（**2026-10-25 · §113 轮起：默认开 + 生产 3 张表灰度**；2026-10-22 起为单表灰度）。
#:
#: 历史：2026-10-21 验收轮曾**默认开**，但那一版**写错列**（计划写入生成列 G，
#:   而分析读的是本期新列 E；真机 43/48 不一致，且**覆写生成列公式** ⇒ 抽样停滞）
#:   ⇒ 按阶段纪律回退为默认关。**接线缺陷已在 v2026.10.21.2251 修好**
#:   （源=生成列只读、目标=本期新列只写值 + 写后逐格读回校验 + 不符即恢复原值）。
#:
#: 【2026-10-22 重新开启 · 单表灰度】（已被下面的 2026-10-25 扩名单取代）
#:   证据与边界（详见优化路线图 §二十二）：
#:   · 值侧：``tests/verify_sampling_eval.py`` 把 RAND() 换常量后与 WPS 逐格对拍
#:     **38/38 一致**（WPS 是独立真源）；
#:   · 列侧：``tests/verify_sampling_wiring.py`` **开着跑**（``enable=True``）
#:     5 期连跑逐期 0 判据问题（目标列 358→362、历史列逐格未变、生成列公式仍在）；
#:   · 证据**边界**：真机跑在**副本**上、逐格只核对**关注行**（12 格/表）、
#:     断言是"与上一列**绝大多数**不同"、**未覆盖**表结构变化/新增表/批量追加 N 列。
#:   ⇒ 故当时**不**全量开，只对**一张**表开，把风险面压到 1/3，并保留一行回退。
#:
#: 【2026-10-25 · §113 轮 · A5 决策落地 ⇒ 扩到生产 3 张表】
#:   维护者拍板（问卷 A5）：「扩到生产 3 张表」⇒ 灰度名单见 ``T2_SAMPLING_SHEETS``。
#:   · **证据**：三表同时接管的双轨真机对照 **ALL PASS · rc=0**
#:     （结构等价 · A1 不变量 0 差异 · 落盘值 == 计划值 · 分布等价 · 判据稳定）；
#:   · **收益**：工具**完全知道本次抽样** ⇒ 「是否触发了限差修正」可逐行精确判定；
#:   · ⚠ **代价（用户可见）**：被接管的表里，**本期新增列从公式变常量**
#:     ⇒ 模板参数改动后那一列**不会自动重算** ⇒ 需**重跑本期**（历史列不受影响）。
#:
#: ⚠ **回退方式**：把本常量改回 ``False`` 即可 ⇒ 抽样列重新由 WPS 求值
#:   （LET+RAND 保留）⇒ 用户可见行为**逐字**回到升档前（需重建 exe，随下一次发版生效）。
T2_SAMPLING_ENABLED = True

#: 灰度名单：**只有**列在这张表里的表会被接管（空 = 全部表）。
#:
#: 【2026-10-25 · §113 轮 · A5 决策落地：扩到生产汇总表的 **3 张监测表**】
#:   维护者拍板（问卷 A5）：「扩到生产 3 张表」⇒ 本名单由
#:   ``("垂直位移",)`` 扩为 **三张表全覆盖**。
#:
#:   · **为什么能扩**（证据都是真机跑出来的，不是推理）：
#:     ① 值侧：``tests/verify_sampling_eval.py`` 把 RAND() 换常量后与 WPS 逐格对拍
#:        **38/38 一致**（WPS 是独立真源）；
#:     ② 列侧：``tests/verify_sampling_wiring.py`` **开着跑** 5 期连跑逐期 0 判据问题；
#:     ③ **三表同时接管**的真机证据：``tests/verify_sampling_dual_track.py``
#:        （双轨等价闸）在**生产汇总表的三张表**上跑 A 关/A 开两跑 ⇒
#:        结构等价 · A1 不变量（配对 6 组 / 比对 40 格 / 差异 0）· 落盘值 == 计划值（12 格）
#:        · 抽样分布等价 · **判据稳定性**（另一次真实抽样结论一致）⇒ **ALL PASS · rc=0**。
#:   · **收益**：工具**完全知道本次抽样** ⇒ 「这一轮是否触发了限差修正」**可逐行精确判定**
#:     （回读侧已被证伪：模板的修正是**多对一映射** ⇒ 落盘时拆分信息已丢失）；
#:   · ⚠ **代价（用户可见，必须写进发布说明）**：被接管的表里，
#:     **本期新增列从「公式」变成「常量」** ⇒ 模板参数改动后**那一列不会自动重算**
#:     ⇒ 需**重跑本期**（历史列仍保留公式，不受影响）。
#:   · ⚠ 表名按**精确名**匹配 ⇒ 用户在 WPS 里**改了表名** ⇒ 该表**不接管**
#:     （fail-safe；``core/sampling_wiring.py`` 对「不在灰度名单」的表**留痕**，不静默跳过）。
#:
#: 【2026-10-22 灰度：只接管「垂直位移」（历史，已被上条取代）】
#:   · 选它的理由：真机证据最厚 + 日报表外链引用最多（效果可见、出问题看得见）。
#:   · 代价（**已知且接受**）：同一张汇总表内**口径不齐**（已由扩名单消解）。
#: 【2026-11-09 · §293】再扩到**用户模板的 7 个类别**并改**后缀命中**
#:   （`地表垂直位移` 以 `垂直位移` 结尾 ⇒ 命中）：这 10 张表的生成列形态全部已在
#:   KNOWN_SHAPES 登记、求值器支持 OFFSET/RAND/IF/EXP ⇒ 卡住的只是"精确表名"。
T2_SAMPLING_SHEETS: tuple[str, ...] = (
    "垂直位移", "水平位移", "坑外水位", "墙身测斜", "支撑轴力", "水压力", "地墙应力",
)


@dataclass
class ApplyReport:
    """一次写值的结果（**如实留痕**：写了多少、跳过了多少、为什么）。"""

    enabled: bool = False
    written: int = 0
    #: 写入时**被模板修正过**的格数（"本轮该行被修正" ⇒ E1-b 的逐行事实）
    corrected: int = 0
    #: 写入后**逐格读回校验**通过的格数（== written 才算真的写对了列）
    verified: int = 0
    #: 校验失败后**已恢复原值**的格数（恢复失败会写进 error，不静默）
    restored: int = 0
    #: **合并区**里被后写覆盖的格数（宏是「后写覆盖前写」⇒ 这里只留痕，不静默）
    merged_overwritten: int = 0
    sheets: dict[str, int] = field(default_factory=dict)
    skipped: list[tuple[str, str, str]] = field(default_factory=list)
    error: str | None = None

    def summary(self) -> str:
        """一行摘要（供日志/运行摘要用）。"""
        if not self.enabled:
            return "A 层自算抽样：未启用（开关关闭）"
        if self.error:
            extra = "，已恢复 %d 格" % self.restored if self.restored else ""
            return "A 层自算抽样：**失败**（%s%s）" % (self.error, extra)
        merged = "，合并区覆盖 %d 格" % self.merged_overwritten if self.merged_overwritten else ""
        return ("A 层自算抽样：写入 %d 格（%s），其中被修正 %d 格，"
                "逐格校验通过 %d 格%s"
                % (self.written,
                   "、".join("%s×%d" % (k, v) for k, v in sorted(self.sheets.items())) or "无",
                   self.corrected, self.verified, merged))


def sheet_allowed(sheet: str, sheets: tuple[str, ...] | None = None) -> bool:
    """该表是否在灰度名单内（名单空 ⇒ 全部允许；**后缀命中**即可）。"""
    allow = T2_SAMPLING_SHEETS if sheets is None else sheets
    name = str(sheet or "").strip()
    return (not allow) or any(name == k or name.endswith(k) for k in allow)


def apply_sampling_plan(ws: Any, plan: SamplingPlan, *,
                         enabled: bool | None = None) -> ApplyReport:
    """把计划里的值**写进**工作表（**写值**；不写公式）。

    :param ws: COM 工作表对象
    :param plan: :func:`core.sampling_plan.plan_sampling_column` 产出的计划
    :param enabled: 覆盖开关（测试用；``None`` ⇒ 用模块默认值）

    🔴 **2026-10-21 真机实测（性能缺陷，已修）**
    ------------------------------------------
    原实现**逐格**写 ``ws.Cells(r, c).Value = v`` ⇒ 1228 格 ⇒ 1228 次跨进程往返
    ⇒ 实测 **87ms/格**（auto-calc 开着时每写一格还连带一次增量重算）
    ⇒ 真实负载上 A 层整段要 **89 秒**。
    ⇒ 现改为：**按连续行段整块写**（一次 ``Range.Value2 = [[v],[v],…]``）
    ⇒ COM 往返次数从"格数"降到"**连续段数**"（实测 1228 格 ⇒ 约 10 次）。
    ⚠ **不能用"空位"表达"这格不写"**：真机实测（WPS JSA）**空位会清空目标格**
      ⇒ 故只对**计划内的连续行**整块写（段内每格都有值）⇒ 语义与逐格写完全一致。
    ⚠ 整块写失败 ⇒ **退回逐格**（行为与改前一致），失败照样如实留痕。
    """
    on = T2_SAMPLING_ENABLED if enabled is None else bool(enabled)
    rep = ApplyReport(enabled=on)
    if not on:
        return rep                                    # 开关关 ⇒ 一个字节都不写
    if plan.conflated:
        # 🔴 已知缺陷形态：从生成列算、又写回生成列（2026-10-21 真机 43/48 不一致）
        rep.error = ("源列与目标列相同（第 %d 列）⇒ 拒绝写"
                     "（会把生成列公式覆写成常量）" % int(plan.target_column))
        return rep
    if not plan.ok:
        # 🔴 fail-closed：计划不完整 ⇒ 拒绝写（半接管会让 E1-b 不可判）
        # ⚠ 先于 `not plan.cells` 判：整列都没算出来时也必须报"不完整"
        #   （否则调用方只看到"写了 0 格"而无原因 ⇒ 静默失败）
        rep.error = "计划不完整（%d 格跳过）⇒ 拒绝写" % len(plan.skipped)
        rep.skipped.extend(plan.skipped)
        return rep
    if not plan.cells:
        return rep
    # 🔴 **合并格**处理（§112 轮 A4 切片① · 语义**与宏完全一致**）：
    #   宏的 `[MERGE-FILL-V1]`（core/template_vba.py）：
    #     `var oc = ws.Cells(r, insCol); try { if (oc.MergeCells) { oc = oc.MergeArea.Cells(1,1); } } catch(eM) {}`
    #     `oc.Value2 = outV;`
    #   ⇒ ① 目标格是**合并区的非左上格** ⇒ **写到合并区左上角**；
    #     ② `MergeCells` 属性不可用时**按普通格处理**（宏的 catch 分支）。
    # ⚠ **为什么要这条**：WPS 对「合并区非左上格」赋值会**静默忽略**
    #   （宏的注释原话，2026-09-06 审查 P2-19）⇒ 合并行的新列值**丢失**
    #   ⇒ 之前 Python 侧表现为「读回校验失败 ⇒ 还原 + 报错」（fail-closed，不静默）。
    # ⚠ **只做锚点映射，不另写一份合并语义**：判据、写入目标、兜底口径**逐条对齐宏**
    #   （本仓最忌「同一语义两处实现」——这里不是两处实现，是**同一语义的 Python 实现**）。
    # §300 C1（默认关）：一次 Range.MergeCells 查询替代逐格探测。
    # 严格等价的关键：只有 False（整区无合并）/ True（整区恰是一个合并区）两种
    # 结果能直接给锚点；None（混合）与属性异常**一律回退逐格**，绝不猜。
    anchors = _merge_anchors_bulk(ws, plan) if perf_switches.on("c1") else None
    if anchors is None:
        anchors = {id(c): _merge_anchor(ws, int(c.row), int(c.col)) for c in plan.cells}
    if any(anchors[id(c)] != (int(c.row), int(c.col)) for c in plan.cells):
        return _apply_merged_safe(ws, plan, anchors, rep)
    # 🔴 先读**目标列原值**：写入后校验失败要能恢复；读不到 ⇒ 拒绝写（无法回滚）
    prior = _read_column_values(ws, plan)
    if prior is None:
        rep.error = "无法读取目标列原值 ⇒ 拒绝写（无法保证可回滚）"
        return rep
    written = 0
    for cells in _contiguous_runs(plan.cells):
        if not _bulk_write(ws, cells):
            # 整块写失败 ⇒ 退回逐格（逐格也失败才判错）
            for cell in cells:
                try:
                    ws.Cells(cell.row, cell.col).Value = cell.value
                except Exception as exc:  # noqa: BLE001 - 写失败要留痕，不静默
                    rep.restored = _restore_column_values(ws, plan, prior)
                    rep.error = ("写入 %s!%s 失败：%r ⇒ 已尽力恢复原值"
                                 % (cell.sheet, cell.cell, exc))
                    return rep
        written += len(cells)
    # 🔴 输出列**逐格读回**（判据：写入后目标列的值 == 计划值）
    actual = _read_column_values(ws, plan)
    if actual is None:
        rep.restored = _restore_column_values(ws, plan, prior)
        rep.error = "写入后无法读回目标列 ⇒ 已尽力恢复原值（未能验证）"
        return rep
    bad = [c for c in plan.cells
           if not _same_value(actual.get(int(c.row)), float(c.value))]
    if bad:
        rep.restored = _restore_column_values(ws, plan, prior)
        rep.error = ("目标列逐格校验失败（%d/%d 格与计划不符）⇒ 已恢复原值"
                     % (len(bad), len(plan.cells)))
        return rep
    rep.written = written
    rep.verified = len(plan.cells)
    rep.corrected = sum(1 for c in plan.cells
                        if c.correction is not None and c.correction.applied)
    rep.sheets[plan.sheet] = rep.written
    return rep


def _merge_anchors_bulk(ws: Any, plan: Any) -> dict[int, tuple[int, int]] | None:
    """C1 接线：判定链在 ``core/merge_probe.py``（独立可测，不占本模块预算）。"""
    return merge_probe.merge_anchors_bulk(ws, list(plan.cells))


def _merge_anchor(ws: Any, row: int, col: int) -> tuple[int, int]:
    """该格若是**合并区的非左上格** ⇒ 返回合并区**左上角**的 (行, 列)；否则返回原坐标。

    ⚠ **语义与宏的 `[MERGE-FILL-V1]` 逐条对齐**（``core/template_vba.py``）：
      ``try { if (oc.MergeCells) { oc = oc.MergeArea.Cells(1, 1); } } catch (eM) { }``
    ⇒ ① ``MergeCells`` 为真 ⇒ 取 ``MergeArea.Cells(1, 1)``（合并区左上角）；
      ② 属性**不可用 / 抛错** ⇒ **按普通格处理**（与宏的 catch 分支一致，不猜）。
    """
    try:
        cell = ws.Cells(row, col)
        if cell.MergeCells:
            anchor = cell.MergeArea.Cells(1, 1)
            return int(anchor.Row), int(anchor.Column)
    except Exception:  # noqa: BLE001 - 属性不可用 ⇒ 按普通格（与宏同款兜底）
        pass
    return int(row), int(col)


def _read_anchor_values(ws: Any, cells: list[Any],
                         anchors: dict[int, tuple[int, int]]) -> dict[tuple[int, int], Any] | None:
    """读各**锚点**的当前值 ⇒ ``{(行, 列): 值}``；读不到 ⇒ ``None``。

    ⚠ 合并区的值**存在左上角** ⇒ 回滚依据必须读**锚点**（读计划行会读空）。
    """
    out: dict[tuple[int, int], Any] = {}
    for c in cells:
        key = anchors[id(c)]
        if key in out:
            continue
        try:
            out[key] = ws.Cells(key[0], key[1]).Value2
        except Exception:  # noqa: BLE001 - 读不到 ⇒ 如实返回 None
            return None
    return out


def _restore_anchor_values(ws: Any, cells: list[Any],
                            anchors: dict[int, tuple[int, int]],
                            prior: dict[tuple[int, int], Any]) -> int:
    """把**锚点**恢复成写入前的值 ⇒ 返回成功恢复的个数（失败如实少计数，不静默）。"""
    n = 0
    for key, v in prior.items():
        try:
            ws.Cells(key[0], key[1]).Value = v
            n += 1
        except Exception:  # noqa: BLE001 - 恢复失败如实少计数，不静默
            continue
    return n


def _apply_merged_safe(ws: Any, plan: SamplingPlan,
                       anchors: dict[int, tuple[int, int]],
                       rep: ApplyReport) -> ApplyReport:
    """**含合并格**时的写入路径（逐格 + 锚点映射）。

    ⚠ **只在检测到合并格时才走这条路径** ⇒ 常规路径**一行未改**（零回归面）。

    ⚠ 「同一合并区有多格」时：**与宏一致** —— 宏按行序逐格写，**后写覆盖前写**
    ⇒ 本实现同样按行序写、**只校验最后一格**，被覆盖的格数**留痕**
    （不静默：那是「有值行集合」可能与宏不一致的地方）。
    """
    cells = sorted(plan.cells, key=lambda c: int(c.row))
    last_for_anchor: dict[tuple[int, int], Any] = {}
    for c in cells:
        last_for_anchor[anchors[id(c)]] = c
    rep.merged_overwritten = sum(
        1 for c in cells if last_for_anchor[anchors[id(c)]] is not c)
    # 🔴 先读**锚点原值**（回滚依据）—— 读不到 ⇒ 拒绝写（不能写一份无法撤销的数据）
    prior = _read_anchor_values(ws, cells, anchors)
    if prior is None:
        rep.error = "无法读取合并区左上角原值 ⇒ 拒绝写（无法保证可回滚）"
        return rep
    for c in cells:
        ar, ac = anchors[id(c)]
        try:
            ws.Cells(ar, ac).Value2 = float(c.value)
        except Exception as exc:  # noqa: BLE001 - 写失败要留痕，不静默
            rep.restored = _restore_anchor_values(ws, cells, anchors, prior)
            rep.error = ("写入 %s!%s（合并区左上角）失败：%r ⇒ 已尽力恢复原值"
                         % (c.sheet, c.cell, exc))
            return rep
    for anchor, c in last_for_anchor.items():
        ar, ac = anchor
        try:
            actual = ws.Cells(ar, ac).Value2
        except Exception:  # noqa: BLE001 - 读不到 ⇒ 如实失败（不得当通过）
            rep.restored = _restore_anchor_values(ws, cells, anchors, prior)
            rep.error = "写入后无法读回合并区左上角 ⇒ 已尽力恢复原值（未能验证）"
            return rep
        if not _same_value(actual, float(c.value)):
            rep.restored = _restore_anchor_values(ws, cells, anchors, prior)
            rep.error = ("合并区左上角逐格校验失败（%s 第 %d 行）⇒ 已恢复原值"
                         % (c.sheet, int(c.row)))
            return rep
    rep.written = len(cells)
    rep.verified = len(last_for_anchor)
    rep.corrected = sum(1 for c in cells
                        if c.correction is not None and c.correction.applied)
    rep.sheets[plan.sheet] = rep.written
    return rep


def _contiguous_runs(cells: list[Any]) -> list[list[Any]]:
    """把计划里的格按**列 + 连续行**切成若干段（每段可一次整块写）。

    ⚠ 只切**连续**的行：整块写会覆盖段内**每一格** ⇒ 不连续的行必须分开
      （否则会写坏中间那些"不属于计划"的格）。
    """
    by_col: dict[int, list[Any]] = {}
    for cell in cells:
        by_col.setdefault(int(cell.col), []).append(cell)
    runs: list[list[Any]] = []
    for col in sorted(by_col):
        group = sorted(by_col[col], key=lambda c: int(c.row))
        cur: list[Any] = [group[0]]
        for cell in group[1:]:
            if int(cell.row) == int(cur[-1].row) + 1:
                cur.append(cell)
            else:
                runs.append(cur)
                cur = [cell]
        runs.append(cur)
    return runs


def _bulk_write(ws: Any, cells: list[Any]) -> bool:
    """把一段**连续行**的格一次整块写（成功 ⇒ True；失败 ⇒ False，调用方退回逐格）。

    ⚠ 用 ``Value2``（不是 ``Value``）：实测 WPS 的 ``Value2`` 接受二维数组
      （``[[1],[2]]``）⇒ 一次调用写一列。
    """
    if not cells:
        return True
    col = int(cells[0].col)
    r1 = int(cells[0].row)
    r2 = int(cells[-1].row)
    if len(cells) != (r2 - r1 + 1):
        return False                      # 不是严格连续 ⇒ 不整块写
    try:
        rng = ws.Range("%s:%s" % (_a1(r1, col), _a1(r2, col)))
        rng.Value2 = [[float(c.value)] for c in cells]
        return True
    except Exception:  # noqa: BLE001 - 失败由调用方退回逐格
        return False


def _a1(row: int, col: int) -> str:
    """(行, 列) → A1 记法（``(3, 2)`` → ``"B3"``）。"""
    return cell_ref(row, col)


#: "原值缺失"哨兵（区分「这一格原本就是空」与「根本没读到」）
_MISSING: Any = object()


def _block_values(block: Any, n: int) -> list[Any] | None:
    """把 COM 读回的整块值规整成长度为 ``n`` 的一维列表（看不懂的形状 ⇒ ``None``）。"""
    if block is None:
        return None
    if isinstance(block, (list, tuple)):
        if not block:
            return None
        if isinstance(block[0], (list, tuple)):
            out = [row[0] if isinstance(row, (list, tuple)) and row else None
                   for row in block]
        else:
            out = list(block)
    else:
        out = [block]                      # 单格 ⇒ 标量（真机 WPS 常见）
    if len(out) != n:
        return None                        # 形状不符 ⇒ 交给调用方逐格兜底
    return out


def _column_block(ws: Any, col: int, r1: int, r2: int) -> list[Any] | None:
    """读**连续行段**的一列（一次 ``Range.Value2``）⇒ 值列表；失败 ⇒ ``None``。"""
    try:
        rng = ws.Range("%s:%s" % (_a1(r1, col), _a1(r2, col)))
        return _block_values(rng.Value2, r2 - r1 + 1)
    except Exception:  # noqa: BLE001 - 读不到 ⇒ 调用方退回逐格
        return None


def _read_column_values(ws: Any, plan: SamplingPlan) -> dict[int, Any] | None:
    """读**目标列**在计划行上的当前值 ⇒ ``{行号: 值}``；读不到 ⇒ ``None``。

    ⚠ 必须在写入**之前**调用：这份快照是"逐格校验失败 ⇒ 恢复原值"的唯一依据
      ⇒ 读不到就**拒绝写**（不能写一份自己无法撤销的数据进用户表）。

    ⚠ 一次 ``Range`` 读整段（性能：逐格读 1228 格 ≈ 87ms/格）；整段读失败
      ⇒ 退回逐格读（语义相同，只是慢）。
    """
    rows = sorted({int(c.row) for c in plan.cells})
    if not rows:
        return {}
    col = int(plan.target_column)
    r1, r2 = rows[0], rows[-1]
    vals = _column_block(ws, col, r1, r2)
    if vals is not None:
        return {r: vals[r - r1] for r in rows}
    out: dict[int, Any] = {}
    for r in rows:
        try:
            out[r] = ws.Cells(r, col).Value2
        except Exception:  # noqa: BLE001 - 逐格也读不到 ⇒ 如实返回 None
            return None
    return out


def _restore_column_values(ws: Any, plan: SamplingPlan, prior: dict[int, Any]) -> int:
    """把目标列计划行**恢复成写入前的值** ⇒ 返回成功恢复的格数。

    ⚠ 目标列（本期新列）原本装的是**宏预填的值**（没有公式）⇒ 恢复就是写回原值
      （不是写公式）。恢复失败如实少计数，不静默。
    """
    n = 0
    for cells in _contiguous_runs(plan.cells):
        vals = [prior.get(int(c.row), _MISSING) for c in cells]
        col = int(cells[0].col)
        r1, r2 = int(cells[0].row), int(cells[-1].row)
        if all(v is not _MISSING for v in vals):
            try:
                rng = ws.Range("%s:%s" % (_a1(r1, col), _a1(r2, col)))
                rng.Value2 = [[v] for v in vals]
                n += len(cells)
                continue
            except Exception:  # noqa: BLE001 - 整块恢复失败 ⇒ 逐格恢复
                pass
        for cell, v in zip(cells, vals):
            if v is _MISSING:
                continue
            try:
                ws.Cells(cell.row, cell.col).Value = v
                n += 1
            except Exception:  # noqa: BLE001 - 恢复失败如实少计数，不静默
                continue
    return n


def _same_value(actual: Any, expected: float) -> bool:
    """写入后的读回值是否等于计划值（数值按容差比；非数值严格相等）。"""
    if isinstance(actual, bool) or actual is None:
        return False
    if isinstance(actual, (int, float)):
        return math.isclose(float(actual), float(expected), rel_tol=1e-12, abs_tol=1e-9)
    try:                                   # Decimal / numpy 数值等
        return math.isclose(float(actual), float(expected), rel_tol=1e-12, abs_tol=1e-9)
    except (TypeError, ValueError):
        return actual == expected

