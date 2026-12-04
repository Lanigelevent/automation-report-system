# -*- coding: utf-8 -*-
"""逐测点参数的**生效层**（§295 第二步）：把 CSV 里的逐点设置真正用到生成与夹取上。

## 为什么不能靠 `resolve` 覆盖

模板里两类表的参数存放方式不同（实测）：

* ``let`` / ``inline`` 族（地表/立柱/墙顶位移、坑外水位、支撑轴力、水压力、地墙应力）
  参数是**写死在公式里的字面量**：``LET(_xlpm.NoiseMin_mm,-1.6,…)`` ⇒ **没有参数格**，
  改 resolve 无济于事；
* ``block`` 族（墙身测斜）参数在**参数区单元格**（I2..I16，标签在 J 列）。

所以本模块走「**求值前替换字面量**」这条路：只改**内存里那份公式文本**用于算数，
**绝不回写模板**（用户表里的公式一字不动）。测斜那种走参数格的，由调用方按行给
``resolve`` 覆盖（见 :func:`cell_overrides`）。

## 三条安全约束（都来自踩过的坑）

1. **只替换能确定是字面量的绑定**：形如 ``_xlpm.Token,<数字>,`` ⇒ 替换；
   若该 token 绑定的是表达式（含逗号/括号/引用），**跳过并留痕**，绝不猜着改；
2. **不认识的 token 一律不动**：只处理 :data:`TOKENS` 里这四个（噪声上下限、累计限差、步长）；
3. **失败不静默**：替换数量与预期不符时返回 ``note``，调用方负责写进运行日志。
"""

from __future__ import annotations

import io
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from monitor_tool.core.point_params import (
    PointKey,
    PointRow,
    PointSpec,
    parse_csv,
    verify_against,
)

#: 可逐点覆盖的 LET 绑定 token（与 ``constants._LET_SHEET_PARAMS`` 同名）
TOKENS: tuple[str, ...] = ("NoiseMin", "NoiseMax", "MaxDeviation", "CorrectionStep")

#: PointSpec 字段 → 模板 token
_FIELD_TOKEN: dict[str, str] = {
    "noise_min": "NoiseMin",
    "noise_max": "NoiseMax",
    "alarm": "MaxDeviation",
    "step": "CorrectionStep",
}

#: 环境变量：显式指定逐点参数 CSV（优先于默认路径）
ENV_PATH = "MONITOR_POINT_PARAMS"


def default_path() -> str:
    """默认 CSV 路径：与用户配置同目录（exe 下为 AppData，源码下为仓库根 ``data/``）。"""
    env = os.environ.get(ENV_PATH)
    if env:
        return env
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    return os.path.join(base, "监测数据自动添加工具", "point_params.csv")


@dataclass(frozen=True)
class PointOverrides:
    """一张表的逐点覆盖（键 = 工作表行号；只放**真配了值**的点）。

    ``notes`` **就地收集**"想改却改不动"的情形（如该 token 绑的不是字面量）：
    收集在覆盖对象上而不是计划对象上，是为了不给 :class:`SamplingPlan` 加字段
    （它已顶到行数预算），且一次运行只加载一次、天然按运行隔离。
    """

    by_row: Mapping[tuple[str, int], PointSpec] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    #: 配置里**声明的**完整键（含点号/副键）。核对必须用它：只用 `by_row` 的话，
    #: 行号与点号都取自模板 ⇒ 变成"模板自己和自己比"，配置来自另一份模板也照样通过。
    keys: Mapping[tuple[str, int], PointKey] = field(default_factory=dict)

    def get(self, sheet: str, row: int) -> PointSpec | None:
        """取该点的覆盖；没有 ⇒ ``None``（调用方据此回落表级参数）。"""
        return self.by_row.get((sheet, int(row)))

    def tokens_for(self, sheet: str, row: int) -> dict[str, float]:
        """该点要替换的 ``{template_token: 值}``（空 = 该点用表级）。"""
        spec = self.get(sheet, row)
        if spec is None:
            return {}
        out: dict[str, float] = {}
        for fld, tok in _FIELD_TOKEN.items():
            v = getattr(spec, fld)
            if v is not None:
                out[tok] = float(v)
        return out

    def limit_spec(self, sheet: str, row: int):
        """该点的 (报警线, 步长) —— 供 :mod:`monitor_tool.core.limit_apply` 按行夹取。"""
        spec = self.get(sheet, row)
        if spec is None or spec.alarm is None:
            return None
        return spec.alarm, spec.step

    def apply(self, sheet: str, row: int, formula: str) -> tuple[str, tuple[str, ...]]:
        """按点改写这条公式（只用于**求值**）→ ``(公式, 需要留痕的备注)``。

        该点没配 ⇒ 原样返回（零开销，也保证未配置时行为与本轮前**逐字一致**）。
        """
        toks = self.tokens_for(sheet, row)
        if not toks:
            return formula, ()
        res = rewrite_formula(formula, toks)
        for n in res.notes:
            msg = "%s 第 %d 行：%s" % (sheet, row, n)
            if msg not in self.notes:
                self.notes.append(msg)
        return res.formula, res.notes


def load_csv(path: str | None = None) -> PointOverrides:
    """读 CSV → :class:`PointOverrides`。

    文件不存在 ⇒ **空覆盖**（= 全用表级，属正常默认，不报错）；
    文件存在但内容非法 ⇒ 抛 :class:`PointParamsError`（**必须中止，不静默跳过**）。
    """
    p = path or default_path()
    if not os.path.isfile(p):
        return PointOverrides()
    text = io.open(p, encoding="utf-8-sig").read()
    specs = parse_csv(text)
    by_row = {(k.sheet, int(k.row)): v for k, v in specs.items()}
    keys = {(k.sheet, int(k.row)): k for k in specs}
    return PointOverrides(by_row=by_row, keys=keys)


#: ``active()`` 的进程内缓存：(路径, mtime, 对象) —— 一次运行只解析一次
_ACTIVE: list[tuple[str, float, PointOverrides]] = []


def active(path: str | None = None) -> PointOverrides:
    """取本次运行的逐点覆盖（按 ``路径 + mtime`` 缓存 ⇒ 同一次运行只解析一次）。

    ⚠ 调用点分两处、语义不同：
      * ``run_core`` 的「入口即校验」段 —— 文件非法时**在开 WPS 前**抛（正确）；
      * ``sampling_wiring`` —— 拿同一份对象用（此处再抛已属不该发生）。
    """
    p = path or default_path()
    try:
        mtime = os.path.getmtime(p) if os.path.isfile(p) else -1.0
    except OSError:
        mtime = -1.0
    if _ACTIVE and _ACTIVE[0][0] == p and _ACTIVE[0][1] == mtime:
        return _ACTIVE[0][2]
    obj = load_csv(p)
    _ACTIVE[:] = [(p, mtime, obj)]
    return obj


#: ``_xlpm.<Token>[_后缀],<字面量>,`` —— 只认「逗号之间没有任何嵌套」的那种。
#: ⚠ 后缀必须带下划线：模板里是 ``NoiseMin_mm``（带单位后缀），而 ``MaxDeviation`` 与
#:   ``MaxDeviationNow`` **互为前缀** —— 用 ``(?:_[A-Za-z]+)?`` + 强制逗号收尾，
#:   前者的后缀是 ``_mm`` 可匹配，后者 ``Now`` 没有下划线 ⇒ 不会被误替换。
def _literal_pattern(token: str) -> re.Pattern[str]:
    return re.compile(r"(_xlpm\.%s(?:_[A-Za-z]+)?,)([^,()]+?)(,)" % re.escape(token))


@dataclass(frozen=True)
class RewriteResult:
    """一次替换的结果：改写后的公式 + 实际替换了哪些 token + 需要留痕的异常。"""

    formula: str
    applied: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()


def rewrite_formula(formula: str, tokens: Mapping[str, float]) -> RewriteResult:
    """把 ``_xlpm.Token`` 的字面量绑替换成给定值（**仅用于求值，不回写**）。

    找不到该 token ⇒ 什么都不做（这张表不用这个参数，属正常）；
    token 在但不是字面量形态 ⇒ 跳过 + note（**不猜**）。
    """
    if not tokens or not isinstance(formula, str) or "_xlpm." not in formula:
        return RewriteResult(formula=formula)
    out = formula
    applied: list[str] = []
    notes: list[str] = []
    for tok, val in tokens.items():
        pat = _literal_pattern(tok)
        m = pat.search(out)
        if m is None:
            if re.search(r"_xlpm\.%s(?:_[A-Za-z]+)?," % re.escape(tok), out):
                notes.append("%s 的绑定不是字面量形态（跳过，未替换）" % tok)
            continue
        out = pat.sub(lambda mm: "%s%s%s" % (mm.group(1), _fmt(val), mm.group(3)), out, count=1)
        applied.append(tok)
    return RewriteResult(formula=out, applied=tuple(applied), notes=tuple(notes))


def _fmt(v: float) -> str:
    """数值写成公式能吃的形态（去掉多余的 0，避免 ``-1.600000`` 这种噪声）。"""
    if float(v) == int(v):
        return "%d" % int(v)
    return ("%.10g" % float(v)).rstrip("0").rstrip(".") or "0"


def cell_overrides(sheet: str, row: int, param_cells: Mapping[str, tuple[int, int]],
                   overrides: PointOverrides) -> dict[tuple[int, int], float]:
    """参数存在**单元格**里的表族（测斜）：返回 ``{(行,列): 值}`` 供 resolve 覆盖。

    :param param_cells: ``{token: (row, col)}``，由调用方从参数区读出（**不在此猜位置**）。
    """
    toks = overrides.tokens_for(sheet, row)
    out: dict[tuple[int, int], float] = {}
    for tok, val in toks.items():
        rc = param_cells.get(tok)
        if rc is not None:
            out[(int(rc[0]), int(rc[1]))] = float(val)
    return out


@dataclass
class ApplyLog:
    """一次运行内的逐点生效留痕（写进运行日志，供"配了有没有用"核对）。"""

    sheets: dict[str, int] = field(default_factory=dict)
    points: int = 0
    notes: list[str] = field(default_factory=list)

    def touch(self, sheet: str, applied: int) -> None:
        """记一次「该表有 N 项参数被逐点覆盖」（N=0 不计，避免噪声）。"""
        if applied <= 0:
            return
        self.sheets[sheet] = self.sheets.get(sheet, 0) + applied
        self.points += 1

    def note(self, msg: str) -> None:
        """记一条「想改却改不动」的异常（去重，避免逐行刷屏）。"""
        if msg not in self.notes:
            self.notes.append(msg)

    def summary(self) -> str:
        """一行摘要（写进运行日志）；什么都没发生 ⇒ 空串（不打印噪声）。"""
        if not self.points and not self.notes:
            return ""
        parts = ["逐测点参数生效：%d 个点" % self.points]
        for sheet, n in sorted(self.sheets.items()):
            parts.append("%s %d 项" % (sheet, n))
        return "；".join(parts)


def problems_against(overrides: PointOverrides, inventory: list[PointRow]) -> list[str]:
    """把「按行的覆盖」与当前模板清单核对（点号/副键变了 ⇒ 点名是哪一行）。

    为什么要这一层而不是让调用方直接 :func:`verify_against`：``by_row`` 的键是
    ``(表, 行)``（CSV 里就是这两列），而核对需要完整的 :class:`PointKey`。
    转换放这里，核对逻辑仍只有 ``verify_against`` 一处 —— 接口层复刻一遍就会
    "改一处等于半修"。典型触发场景：先给 A 模板配了逐点参数，再打开 B 模板，
    同名表同行号但**是不同的测点** ⇒ 不点名就会被静默套用。
    """
    keys: dict[PointKey, PointSpec] = {}
    for pos, spec in overrides.by_row.items():
        # 优先用**配置里声明的**键：它有 CSV 里的点号/副键，才能真正核出"套错点"。
        # 只有旧调用方没填 `keys` 时才退回模板的键（那时核对只剩下"行是否存在"这一半）。
        declared = overrides.keys.get(pos)
        if declared is None:
            row_key = next((r.key for r in inventory if (r.key.sheet, r.key.row) == pos), None)
            declared = row_key or PointKey(sheet=pos[0], block=0, row=pos[1],
                                          point_id="", sub_key="")
        keys[declared] = spec
    return verify_against(inventory, keys)


def preflight(overrides: PointOverrides, inventory_pairs: set[tuple[str, int]] | None = None) -> list[str]:
    """运行前自检：返回问题清单（空 = 可运行）。

    ``inventory_pairs`` 给出时核对「配置的行号是否仍是数据行」——行号漂了会导致
    参数套到别的测点，但程序不会报错（数值仍然"像样"）⇒ 这一条必须在开 WPS 前拦。
    """
    problems: list[str] = []
    for (sheet, row), spec in sorted(overrides.by_row.items()):
        if spec.is_empty():
            continue
        if row < 2:
            problems.append("%s 第 %d 行：行号必须是数据行（≥2）" % (sheet, row))
        if inventory_pairs is not None and (sheet, row) not in inventory_pairs:
            problems.append("%s 第 %d 行：当前模板里没有这个数据行（结构变了？）"
                            % (sheet, row))
    return problems


__all__: list[Any] = [
    "ApplyLog", "ENV_PATH", "PointOverrides", "RewriteResult", "TOKENS",
    "cell_overrides", "default_path", "load_csv", "preflight", "rewrite_formula",
]


def reset_cache() -> None:
    """清掉 :func:`active` 的缓存（配置刚被写入时调用，避免同秒 mtime 相同导致读到旧值）。"""
    _ACTIVE.clear()
