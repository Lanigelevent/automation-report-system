"""限差控制：把「无夹取链」的表补上与模板同语义的累计夹取。

## 为什么需要这个模块

用户模板里 6 张 LET 表自带夹取链（``MaxDeviation_mm`` + ``CorrectionStep_mm``），
实测生效；但另外 4 张**没有**：

* ``支撑轴力`` / ``水压力`` / ``地墙应力`` —— 生成式是 ``OFFSET(F,0,-2)+RAND()*20-10``，
  纯随机游走，**无回归力**；
* ``墙身测斜`` —— 裸式 ``EXP`` 三峰，只有正向增量，**单调累积**。

⇒ 这 4 张会随时间漂走。本模块按**模板原版的同一套语义**补夹取（不是另发明一套）：

```
dev      = 本期 − 初始            # 累计偏差（物理量）
excess   = MAX(0, ABS(dev) − 限差)
corr     = SIGN(dev) * CEILING(excess, 步长)
结果     = 本期 − corr
```

⚠ 三个照抄来的要点：夹的是**相对初始值的累计偏差**（不是本次变化）；修正量**同号且向上取整**
（会多拉不到一个步长）；**每期都可能修正**。

## 两种量纲族

* ``linear`` —— 落盘值就是物理量（位移米→毫米要 ×Unit；测斜 mm 直接）；
* ``freq``   —— 落盘值是**频率 Hz**，物理量 = ``k*(f² − f0²)``（振弦式）。
  夹取必须在物理量空间做，否则同一个 Hz 限差在不同 f0 的测点上含义完全不同；
  夹完再反算 ``f' = SQRT(f0² + (phys − corr)/k)``。

``freq`` 族的 ``k`` 逐行不同（模板 U/V/Y/L 列）。本模块**按行取值**；取不到就跳过该行
并留痕，**不拿首行系数顶替**（那会把不同测点压到同一个尺度上）。
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

#: 日志回调（**不用 print** ⇒ exe 内不可见）
LogFn = Callable[[str], None]

#: 配置行形态：``表名 = 限差, 步长``（两个数值都必填；留空行用 ``-`` 占位）
_LINE_RE = re.compile(r"^\s*([^=]+?)\s*=\s*(.*)$")


class LimitPlanError(RuntimeError):
    """``LIMIT_PLAN`` 配置不合法。

    ⚠ 基类取 **RuntimeError 而不是 ValueError**：``ValueError`` 有大量泛化处理器
      （``apply_from_config`` 内部解析、面板兜底），会被误当成"某个值不对，继续跑"；
      这条错误必须**穿透到用户面前**并中止运行。

    ⚠ 这个异常**必须在打开 WPS 之前**抛（见 :func:`preflight`）：运行期才抛会被
      ``apply_t2_sampling`` 外层的兜底 ``except`` 吞掉，而它发生在**表循环中途**
      ⇒ 该表及其后所有表都不再写入 ⇒ 现象退化成「整体复制上一期」，
      与真实原因（配置写错一行）完全无关。
    """


@dataclass(frozen=True)
class LimitSpec:
    """一张表的限差参数（**物理量单位**，与报告里的报警值同量纲）。"""

    limit: float          # 累计限差（正值）
    step: float           # 修正步长（正值）
    kind: str = "linear"  # "linear" | "freq"

    def __post_init__(self) -> None:
        if not (self.limit > 0):
            raise ValueError("限差必须为正数：%r" % (self.limit,))
        if not (self.step > 0):
            raise ValueError("步长必须为正数：%r" % (self.step,))
        if self.kind not in ("linear", "freq"):
            raise ValueError("kind 只能是 linear / freq：%r" % (self.kind,))


def parse_plan(text: str, *, kinds: dict[str, str] | None = None) -> dict[str, LimitSpec]:
    """解析 ``LIMIT_PLAN`` 配置文本。

    每行 ``表名 = 限差, 步长``；**留空或整行注释（# 开头）⇒ 该表不夹取**。
    解析失败**抛异常**（调用方必须拒绝运行）——限差配错却静默跳过，比不夹取更危险。
    """
    out: dict[str, LimitSpec] = {}
    kinds = kinds or {}
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        m = _LINE_RE.match(line)
        if not m:
            raise ValueError("LIMIT_PLAN 行无法解析（缺 `=`）：%r" % raw)
        name, rest = m.group(1).strip(), m.group(2).strip()
        if not rest:
            continue                      # 显式留空 ⇒ 该表不夹取
        parts = [p.strip() for p in rest.replace("，", ",").split(",")]
        if len(parts) < 2 or not parts[0] or not parts[1]:
            raise ValueError("LIMIT_PLAN「%s」需要 `限差, 步长` 两个数：%r" % (name, rest))
        try:
            limit = float(parts[0])
            step = float(parts[1])
        except ValueError as exc:
            raise ValueError("LIMIT_PLAN「%s」不是数值：%r（%s）" % (name, rest, exc)) from exc
        out[name] = LimitSpec(limit=limit, step=step, kind=kinds.get(name, "linear"))
    return out


def excel_ceiling(x: float, significance: float) -> float:
    """Excel ``CEILING(x, sig)``：向远离零方向取到 sig 的整数倍。"""
    if significance == 0:
        return 0.0
    q = math.ceil(abs(x) / significance - 1e-12)
    return math.copysign(q * significance, x)


def correction_of(dev: float, spec: LimitSpec) -> float:
    """按模板语义算**修正量**（与 dev 同号，按步长向上取整）。"""
    excess = max(0.0, abs(dev) - spec.limit)
    if excess <= 0:
        return 0.0
    return math.copysign(excel_ceiling(excess, spec.step), dev)


def clamp_linear(raw: float, init: float, spec: LimitSpec, unit: float = 1.0) -> tuple[float, float]:
    """线性族：落盘值即物理量（``unit`` 为"物理量/落盘值"的换算，如位移 1000）。

    :returns: ``(夹取后的落盘值, 修正量(物理量))``
    """
    dev = (raw - init) * unit
    corr = correction_of(dev, spec)
    if corr == 0.0:
        return raw, 0.0
    return raw - corr / unit, corr


def clamp_freq(raw: float, f0: float, k: float, spec: LimitSpec) -> tuple[float, float]:
    """频率族：物理量 = ``k*(f² − f0²)``，夹取在物理量空间，再反算频率。

    :returns: ``(夹取后的频率, 修正量(物理量))``
    """
    if not (k > 0) or not (f0 > 0):
        return raw, 0.0
    phys = k * (raw * raw - f0 * f0)
    corr = correction_of(phys, spec)
    if corr == 0.0:
        return raw, 0.0
    target = phys - corr
    inner = f0 * f0 + target / k
    if inner <= 0:                        # 反算不出实数 ⇒ 不夹（比写个错值好）
        return raw, 0.0
    return math.sqrt(inner), corr


#: 各表的量纲族与换算（**表名 → (kind, unit)**；freq 族的 k 逐行读，不在此表）
SHEET_KINDS: dict[str, str] = {
    "墙身测斜": "linear",      # 落盘 mm，无换算
    "支撑轴力": "freq",
    "水压力": "freq",
    "地墙应力": "freq",
}

#: linear 族的 unit（物理量 / 落盘值）。测斜落盘就是 mm ⇒ 1
SHEET_UNIT: dict[str, float] = {"墙身测斜": 1.0}

#: 各表的「初始值列」与量纲说明（**列号现读自用户模板，改模板要同步**）
#:   · 墙身测斜：col3「初始值」（mm）
#:   · 支撑轴力：col3「初始值」（Hz，振弦频率）
#:   · 水压力 / 地墙应力：col4「初始频率」（Hz）
SHEET_INIT_COL: dict[str, int] = {
    "墙身测斜": 3,
    "支撑轴力": 3,
    "水压力": 4,
    "地墙应力": 4,
}


def _column_numbers(ws: Any, col: int, nrow: int) -> dict[int, float]:
    """整列读一遍（一次 Range ⇒ 二维数组），返回 {行号: 数值}。读不到的行不进字典。"""
    try:
        rng = ws.Range(ws.Cells(1, col), ws.Cells(nrow, col))
        block = rng.Value2
    except Exception:  # noqa: BLE001 - 读不到就当没有，由调用方跳过该行
        return {}
    if block is None:
        return {}
    if not isinstance(block, tuple):        # 单格 ⇒ 包一层
        block = ((block,),)
    out: dict[int, float] = {}
    for i, row in enumerate(block, start=1):
        v = row[0] if isinstance(row, tuple) else row
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            continue
        f = float(v)
        if math.isfinite(f):
            out[i] = f
    return out


def apply_to_plan(plan: Any, ws: Any, spec: LimitSpec, *, nrow: int | None = None,
                  log: LogFn | None = None, overrides: Any = None) -> tuple[int, int]:
    """就地把计划里的值夹取（**不改公式、不改列位，只改要写出去的那个数**）。

    统一口径：``dev = 本期值 − 该行初始值``（测斜是 mm、频率表是 Hz），
    再按 ``LimitSpec`` 夹取。**逐行用该行自己的初始值**，不用首行顶替。

    ⚠ **必须留痕**：``log`` 非空时**无论夹没夹**都写一行 —— 「配了限差但本期无越限」
      与「限差异生没生效」是两件事，前者要能看见，否则用户无法判断配置是否起作用。

    :returns: ``(被修正的格数, 跳过的格数)``
    """
    cells = getattr(plan, "cells", None) or []
    if not cells:
        return 0, 0
    sheet = getattr(plan, "sheet", "") or ""
    init_col = SHEET_INIT_COL.get(sheet, 0)
    if not init_col:
        return 0, 0
    if nrow is None:
        nrow = max((c.row for c in cells), default=0)
    inits = _column_numbers(ws, init_col, nrow)
    fixed = 0
    skipped = 0
    worst = 0.0
    still_over = 0
    for cell in cells:
        init = inits.get(cell.row)
        if init is None:
            skipped += 1               # 没有初始值 ⇒ 无法算累计 ⇒ 不夹（也不猜）
            continue
        use = spec
        if overrides is not None:
            _rs = overrides.limit_spec(sheet, cell.row)   # §295 逐点报警线
            if _rs is not None:
                use = LimitSpec(limit=_rs[0], step=_rs[1] or spec.step, kind=spec.kind)
        new, corr = clamp_linear(float(cell.value), init, use, unit=1.0)
        if corr:
            cell.value = new
            fixed += 1
        dev = abs((float(cell.value) - init) * SHEET_UNIT.get(sheet, 1.0))
        worst = max(worst, dev)
        if dev > spec.limit + 1e-9:    # 不变式：修正量 ≥ 超出量 ⇒ 不该出现残留
            still_over += 1
    if log is not None:
        unit = SHEET_LIMIT_UNIT.get(sheet, "")
        _tag = "・逐点覆盖" if (overrides is not None and overrides.by_row) else ""
        log("限差%s：%s 限差 %g%s / 步长 %g%s ⇒ 夹取 %d 格（跳过 %d 格无初始值），"
            "夹后最大累计偏差 %.4f%s%s\n"
            % (_tag, sheet, spec.limit, unit, spec.step, unit, fixed, skipped, worst, unit,
               "" if not still_over else "，**超限残留 %d 格**" % still_over))
    return fixed, skipped

#: 配置键（与 constants.GEN_SETTINGS_FIELDS 同名）
CONFIG_KEY = "LIMIT_PLAN"


def _kinds() -> dict[str, str]:
    """表名 → 量纲族（全部 linear：测斜 mm、频率表 Hz，`dev = 本期 − 初始` 同量纲）。"""
    return {name: "linear" for name in SHEET_INIT_COL}


def parse_from_config(config_values: Any) -> dict[str, LimitSpec]:
    """从 ``config_values`` 读 ``LIMIT_PLAN`` 并解析（缺失/空 ⇒ 空字典 = 不夹取）。"""
    raw = ""
    if isinstance(config_values, dict):
        raw = str(config_values.get(CONFIG_KEY) or "")
    return parse_plan(raw, kinds=_kinds())


#: 各表的限差单位（**只用于留痕文案与单位护栏**）
SHEET_LIMIT_UNIT: dict[str, str] = {
    "墙身测斜": "mm",
    "支撑轴力": "Hz",
    "水压力": "Hz",
    "地墙应力": "Hz",
}

#: 频率表的合理限差上界。振弦频率落在 1400~1600 Hz，限差不可能上千 ——
#: 用户若把报告里的「累计报警值 ±8416 kN」直接填进来，会变成**配了却一格都不夹**
#: 的静默失效（比报错更糟）。上界只用来抓这一种明显的单位混用。
_FREQ_LIMIT_MAX = 1000.0


def preflight(config_values: Any) -> dict[str, LimitSpec]:
    """**运行前**校验 ``LIMIT_PLAN``：合法 ⇒ 返回解析结果；不合法 ⇒ 抛 :class:`LimitPlanError`。

    调用点必须在**打开 WPS 之前**（``run_core`` 的「入口即校验」段）。
    「配错就回落到不夹取」是不可接受的静默降级：用户以为限差在管，
    实际数据在漂 —— 所以这里**只报错，不兜底**。
    """
    try:
        plans = parse_from_config(config_values)
    except ValueError as exc:
        raise LimitPlanError(
            "限差计划 LIMIT_PLAN 配置不合法（已在启动 WPS 前中止）：%s" % (exc,)) from exc
    for sheet, spec in plans.items():
        if SHEET_LIMIT_UNIT.get(sheet) == "Hz" and spec.limit > _FREQ_LIMIT_MAX:
            raise LimitPlanError(
                "限差计划 LIMIT_PLAN「%s」= %g 明显不是 Hz（该表是振弦频率，量级 1400~1600）。"
                "这张表的限差单位是 **Hz**，不是报告里的 kN/MPa；"
                "请按 `k·2f0` 折算后再填（见 docs/限差控制方案.md §7.4），"
                "否则会出现「配了却一格都不夹」的静默失效。" % (sheet, spec.limit))
    return plans


def apply_from_config(plan: Any, ws: Any, config_values: Any, *, nrow: int | None = None,
                      log: LogFn | None = None,
                      overrides: Any = None) -> tuple[int, int]:
    """按配置对一份计划做夹取。**配置缺失/该表未列 ⇒ 原样不动**（回退能力）。

    ⚠ 配置合法性由 :func:`preflight` 在开 WPS 前保证；这里若仍遇到非法值会向上抛，
      属于「不该发生」的兜底（调用方本不该把未校验的配置传进来）。
    """
    plan_map = parse_from_config(config_values)
    sheet = getattr(plan, "sheet", "") or ""
    spec = plan_map.get(sheet)
    if spec is None:
        return 0, 0
    return apply_to_plan(plan, ws, spec, nrow=nrow, log=log, overrides=overrides)

