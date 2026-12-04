# -*- coding: utf-8 -*-
"""模板体检：**幻影 UsedRange** 预检（TODO P7-1②）。

补的是什么
----------
水压力表的 WPS UsedRange 曾是 `$A$1:$VXO$124`（**15511 列**），而文件真实内容只到
第 401 列。宏每处理一张表都要全幅扫描 UsedRange ⇒ 单表扫描 **61.4s**（正常 1.3s，
慢 45×）；用户看到的是「跑一次十几分钟」，而不是任何报错 —— 只能等跑完才知道慢。

本模块把它变成**跑之前的一条人话告警**：`run_core._prepare_execution` 在配置表定位
之后、宏执行之前调用一次 `check_phantom_columns(ctx.wb, ctx.template_path)`。

为什么必须经 COM 读 UsedRange（2026-10-18 实测否决了纯 Python 方案）
------------------------------------------------------------------
本模板有 4 张表带 `<col min="1" max="16384">`（整列宽定义），但 WPS 并未把它们算进
UsedRange ⇒ **WPS 的 UsedRange 不受 `<col>` 定义驱动，幻影来自 WPS 内部状态，
openpyxl 看不见**。所以判定只能一边用 COM 读 `UsedRange.Columns.Count`、一边用
openpyxl 读内容列数来比。**只读 openpyxl 侧永远发现不了这个问题** —— 这也解释了
为什么此前只有人工体检工具能发现它。

成本：两级筛（"先便宜筛，再贵判"）
----------------------------------
openpyxl 读整包是**昂贵**的，而 `UsedRange.Columns.Count` 只是每表一个属性读。
所以先做便宜的 COM 读取，只有列数达到 `CHEAP_FLOOR` 的表才去做昂贵比对。
**正常模板（几十列）完全不触发第二次读取** —— 否则体检本身就变成了新的性能问题。

为什么只告警不阻断
------------------
幻影列只影响**耗时**，不影响数据正确性。做成硬失败会让「换模板即红」，
进而掩盖真正的缺陷（与 `tools/_verify_template_health.py` 的 H4 同口径）。

规模护栏（T3-a · 2026-10-20）
---------------------------
幻影列只抓「列」这一个维度；**行数 × 轮数**这一维同样能让运行慢到不可用
（P7-2 实测：auto-calc 开启时逐格写约 **32ms/格**，943 行的表单表就 30.15s；
30 轮 × 全表行数 ⇒ 宏阶段可以到**小时级**）。本节补两条判据：

  · **G2 公式总量**：模板公式条数超包络 ⇒ 宏阶段的逐格写 + auto-calc 重算变慢；
  · **G3 写入量预算**：`轮数 × 全表行数` 超包络 ⇒ 给出**粗估**宏阶段耗时。

⚠ **阈值来自真机实测分布，不拍脑袋**（2026-10-20 只读实测生产模板
`data/templates/模板.xlsm`）：

    公式总数 6950（与路线图 §十七.6 记的 6951 吻合）· 扫描行数合计 2540
    单表最多：墙身测斜 1359 条 / 943 行；地墙应力 557 条 / 861 行

⇒ 阈值取**实测值的 2 倍**（给 legit 增长留余量，又能在模板大出一个量级时报警）：

    FORMULA_TOTAL_WARN = 14000  （2 × 6950）
    WRITE_VOLUME_WARN  = 150000 （2 × 30 轮 × 2540 行 ≈ 76200）

⚠ **只读、只告警**：扫描耗时实测 **0.21s**（read_only 全表）⇒ 挂在宏之前
不拖慢主链路；判据不改变 `outcome`（同 G1 口径）。
"""
from __future__ import annotations

import contextlib
from typing import Any, Callable

# 判定阈值：UsedRange 列数超过内容列数 ratio 倍 **且** 绝对差超过 min_delta 才告警。
# 绝对差下限的作用：小表（如 10 列 vs 3 列 = 3.3×）不该报警 —— 那是版式留白，
# 不是幻影；真正拖慢扫描的是「几千列」这种量级。
DEFAULT_RATIO = 2.0
DEFAULT_MIN_DELTA = 50

# 便宜筛的下限：UsedRange 列数低于此值的表不可能造成分钟级全幅扫描，
# 直接跳过昂贵的 openpyxl 全文件读取。
CHEAP_FLOOR = 500


def judge_columns(used: int, content: int, *, ratio: float = DEFAULT_RATIO,
                  min_delta: int = DEFAULT_MIN_DELTA) -> tuple[bool, str]:
    """判定一张表的 UsedRange 是否显著超出真实内容列数。

    返回 ``(is_phantom, 说明)``。两个阈值必须**同时**满足才判幻影：
    相对倍数防「大表正常留白」，绝对差防「小表被倍数误伤」。

    ⚠ **"无法判定"必须写在文案里**：`used`/`content` 任一非正数时返回 `False`，
    但说明是「无法判定」而不是「正常」——返回 `False` 只是"不告警"，不是"通过了体检"。
    把两者混为一谈，就是「读不到盘当校验通过」那个老坑的翻版。
    """
    if used <= 0 or content <= 0:
        return False, "无法判定（UsedRange=%s / 内容=%s，存在非正数）" % (used, content)
    times = used / content
    if used > content * ratio and (used - content) > min_delta:
        return True, ("幻影列：UsedRange %d 列 vs 内容 %d 列（%.1f×，多 %d 列）"
                      % (used, content, times, used - content))
    return False, "正常：UsedRange %d 列 / 内容 %d 列（%.1f×）" % (used, content, times)


def content_columns(path: str) -> dict[str, int]:
    """用 openpyxl 读每张表的真实内容最大列数（只读模式，不加载样式）。

    **昂贵**（要解析整个包），故只应由 `check_phantom_columns` 在便宜筛命中后调用。
    """
    # ADR-3-lazy: 只有"便宜筛命中后才比对内容"这条路径需要 openpyxl（只读扫描）；
    # 正常模板不触发，故不能提为模块级（否则每次 import core 都要付 openpyxl 的导入成本）
    import openpyxl

    out: dict[str, int] = {}
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True, keep_vba=False)
    try:
        for ws in wb.worksheets:
            with contextlib.suppress(Exception):
                out[str(ws.title)] = int(ws.max_column or 0)
    finally:
        wb.close()
    return out


def used_columns(wb: Any) -> dict[str, int]:
    """经 COM 读每张表的 `UsedRange.Columns.Count`。**便宜**（每表一个属性读）。

    读不到的表**跳过不记**（不是记成 0）——「读不到」不等于「没有列」；
    记成 0 会让 `judge_columns` 走「无法判定」，把一条真实告警降级成沉默。
    """
    out: dict[str, int] = {}
    try:
        sheets = wb.Worksheets
        count = int(sheets.Count)
    except Exception:
        return out
    for i in range(1, count + 1):
        try:
            ws = sheets(i)
            name = str(ws.Name)
            n = int(ws.UsedRange.Columns.Count)
        except Exception:
            continue
        out[name] = n
    return out


def check_phantom_columns(wb: Any, path: str, *, floor: int = CHEAP_FLOOR,
                          ratio: float = DEFAULT_RATIO,
                          min_delta: int = DEFAULT_MIN_DELTA,
                          content_reader: Callable[[str], dict[str, int]] | None = None
                          ) -> list[str]:
    """两级筛体检：便宜的 COM 读 → 只有超阈值的表才做昂贵的 openpyxl 比对。

    返回人话告警列表（空列表 = 未发现幻影）。**只告警不阻断**。

    ⚠ `content_reader` 仅供测试注入：用来断言「便宜筛没命中就不做昂贵读取」——
    这条如果只靠"结果正确"来验证是验不出来的（两种实现结果相同，成本差一个数量级）。
    """
    reader = content_reader or content_columns
    used_map = used_columns(wb)
    suspects = {n: c for n, c in used_map.items() if c >= floor}
    if not suspects:
        return []
    try:
        content_map = reader(path)
    except Exception as exc:
        # 体检读不到 ≠ 模板正常：必须显式说出"未验证"，不能静默返回空列表
        return ["模板体检未执行：openpyxl 读不出 %s 的内容列数（%r）—— 未验证，非正常"
                % (path, exc)]
    msgs: list[str] = []
    for name in sorted(suspects):
        is_phantom, why = judge_columns(suspects[name], int(content_map.get(name, 0) or 0),
                                        ratio=ratio, min_delta=min_delta)
        if is_phantom:
            msgs.append(
                "表「%s」%s —— 宏会全幅扫描该范围，单表可能慢数十倍；"
                "建议清理该表的多余列定义（真机体检：py -3 tools/_verify_template_health.py）"
                % (name, why))
    return msgs


# --------------------------------------------------------------------------- #
# 规模护栏（T3-a · 2026-10-20）：公式总量（G2）与写入量预算（G3）
# --------------------------------------------------------------------------- #

# 实测基线（2026-10-20 只读实测生产模板 data/templates/模板.xlsm）
MEASURED_FORMULA_TOTAL = 6950      # 全簿公式条数（与路线图 §十七.6 的 6951 吻合）
MEASURED_TOTAL_ROWS = 2540         # 全表扫描行数合计

# 阈值 = 实测值 × 2（给 legit 增长留余量；大出一个量级即报警）。
# ⚠ **不得凭感觉调高** —— 阈值失去"已验证包络"的含义后，它就是装饰。
FORMULA_TOTAL_WARN = 14000         # 2 × 6950
WRITE_VOLUME_WARN = 150000         # 2 × 30 轮 × 2540 行 ≈ 76200

# 单格逐格写的实测耗时（P7-2：auto-calc 开启时 943 行 30.15s ⇒ 32ms/格）。
# ⚠ 这只是**粗估**用的量级参考（不同表差异大），文案里必须写明是粗估。
PER_CELL_WRITE_MS = 32.0


def scan_scale(path: str) -> dict[str, Any]:
    """只读扫描模板的**规模**：逐表公式条数与行数 + 合计。

    返回 ``{"per_sheet": {表名: {"formulas": n, "rows": n}}, "formulas": 总数,
    "rows": 总行数}``。

    ⚠ **一次 read_only 扫描**（实测 0.21s）⇒ 挂在宏之前不拖慢主链路。
    """
    # ADR-3-lazy: openpyxl 较重；本模块的其余判据（COM 侧）不需要它，
    # 只有"规模护栏"这条只读路径要 ⇒ 提到函数级，模块 import 保持轻量。
    import openpyxl

    per_sheet: dict[str, dict[str, int]] = {}
    total_formulas = 0
    total_rows = 0
    wb = openpyxl.load_workbook(path, read_only=True, data_only=False,
                                keep_vba=False)
    try:
        for ws in wb.worksheets:
            formulas = 0
            rows = 0
            for row in ws.iter_rows():
                rows += 1
                for c in row:
                    v = c.value
                    if isinstance(v, str) and v.startswith("="):
                        formulas += 1
            per_sheet[str(ws.title)] = {"formulas": formulas, "rows": rows}
            total_formulas += formulas
            total_rows += rows
    finally:
        wb.close()
    return {"per_sheet": per_sheet, "formulas": total_formulas, "rows": total_rows}


def judge_formula_total(total: int, threshold: int | None = None) -> tuple[bool, str]:
    """G2：模板公式总量是否超出已验证包络。

    返回 ``(超限, 说明)``。阈值缺省取**调用时刻**的模块常量
    （⇒ 可被 monkeypatch，测试不必造 1.4 万条公式）。
    """
    lim = FORMULA_TOTAL_WARN if threshold is None else int(threshold)
    if total > lim:
        return True, ("公式总量 %d 条，超出已验证包络 %d 条（生产模板实测 %d 条的 2 倍）"
                      % (total, lim, MEASURED_FORMULA_TOTAL))
    return False, "公式总量 %d 条，在已验证包络 %d 条之内" % (total, lim)


def judge_write_budget(total_rows: int, rounds: int,
                       threshold: int | None = None) -> tuple[bool, str]:
    """G3：本次运行的**写入量**是否超出已验证包络。

    写入量 = 轮数 × 全表行数（宏每轮每表逐行写一列 ⇒ 约 1 格/行/轮）。
    返回 ``(超限, 说明)``；超限时给出**粗估**耗时（量级参考，非承诺）。
    """
    lim = WRITE_VOLUME_WARN if threshold is None else int(threshold)
    r = max(1, int(rounds or 1))
    volume = int(total_rows or 0) * r
    if volume > lim:
        minutes = volume * PER_CELL_WRITE_MS / 1000.0 / 60.0
        return True, ("写入量 %d 格（%d 轮 × %d 行），超出已验证包络 %d 格；"
                      "按实测 %.0fms/格（auto-calc 开启）**粗估**宏阶段约 %.0f 分钟"
                      % (volume, r, total_rows, lim, PER_CELL_WRITE_MS, minutes))
    return False, ("写入量 %d 格（%d 轮 × %d 行），在已验证包络 %d 格之内"
                   % (volume, r, total_rows, lim))


def check_scale_budget(path: str, rounds: int,
                       formula_threshold: int | None = None,
                       volume_threshold: int | None = None) -> list[str]:
    """规模护栏（**G2 + G3**）：返回人话告警列表（空列表 = 未超限）。

    ⚠ **只告警不阻断**（同 G1 口径）：规模只影响耗时，不影响数据正确性。
    ⚠ **读不到必须显式说"未验证"**：静默返回空列表会让"没体检"与"体检通过"同色。
    """
    try:
        scale = scan_scale(path)
    except Exception as exc:
        return ["规模护栏未执行：openpyxl 读不出 %s 的规模（%r）—— 未验证，非正常"
                % (path, exc)]
    msgs: list[str] = []
    over, why = judge_formula_total(scale["formulas"], formula_threshold)
    if over:
        msgs.append("规模护栏（G2 公式总量）：%s —— 宏阶段的逐格写与 auto-calc 重算"
                    "会显著变慢，建议核减公式或分轮运行。" % why)
    over, why = judge_write_budget(scale["rows"], rounds, volume_threshold)
    if over:
        msgs.append("规模护栏（G3 写入量预算）：%s。" % why)
    return msgs
