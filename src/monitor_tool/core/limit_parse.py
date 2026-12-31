# -*- coding: utf-8 -*-
"""限差公式解析（2026-12-30 A4b 自 limit_judge.py 抽出，纯搬移）。

职责：``LimitSpec`` 解析结果模型 + ``parse_limit_spec`` 及绑定/引用/对照值解析
helper（只认完全理解的 unit/flat 两形态，其余返回 None 交判定侧列未覆盖）。
``limit_judge`` 再导出同名符号，既有测试与调用入口不变。
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass

from monitor_tool.core.column_ref import col_index as _col_index
from monitor_tool.core.random_inject import _let_parts

# LET 绑定名的"基名"（允许带 ``_mm`` 之类后缀）。
_PARAM_BASES = ("NoiseMin", "NoiseMax", "MaxDeviationNow", "MaxDeviation",
                "CorrectionStep", "Unit")
_VALUE_BASES = ("lz", "mf", "noise", "dev", "new", "excessNow", "excessCum",
                "excess", "correction")

_RE_PARAM_NAME = re.compile(r"^(" + "|".join(_PARAM_BASES) + r")(_[A-Za-z0-9]+)?$")
_RE_VALUE_NAME = re.compile(r"^(" + "|".join(_VALUE_BASES) + r")(_[A-Za-z0-9]+)?$")
_RE_NUM = re.compile(r"^[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?$")
_RE_REF = re.compile(r"^\$?([A-Z]{1,3})\$?(\d+)$")
# ⚠ 【N11】这两支**刻意不带** `re.IGNORECASE`（与 `_RE_REF` 同口径 ⇒ 只认大写）。
#   加了回去 = 小写引用静默算出错列号（`ord('f')-64=38`），而不是报错。
_RE_OFFSET = re.compile(
    r"^OFFSET\(\s*\$?([A-Z]{1,3})\$?(\d+)\s*,\s*(-?\d+)\s*,\s*(-?\d+)\s*\)$")
_RE_ISNUM_OFFSET = re.compile(
    r"^IF\(\s*ISNUMBER\(\s*OFFSET\(\s*\$?([A-Z]{1,3})\$?(\d+)\s*,\s*(-?\d+)\s*,"
    r"\s*(-?\d+)\s*\)\s*\)\s*,\s*OFFSET\(\s*\$?([A-Z]{1,3})\$?(\d+)\s*,\s*(-?\d+)\s*,"
    r"\s*(-?\d+)\s*\)\s*,\s*([A-Za-z_][A-Za-z0-9_]*)\s*\)$")


def _num(text: str) -> float | None:
    """把绑定值解析成 float；不是纯数字字面量则返回 None（不猜）。"""
    t = (text or "").strip()
    if not _RE_NUM.match(t):
        return None
    try:
        v = float(t)
    except ValueError:
        return None
    return v if math.isfinite(v) else None

@dataclass(frozen=True)
class LimitSpec:
    """一张表"模板侧限差结构"的解析结果（**只含本模块完全理解的形态**）。

    ``shape`` 取值：

      * ``"unit"`` —— 噪声以**毫米**为单位、落盘值以**米**为单位，
        含 ``Unit`` 换算与"对照值列"（``mf``）；
      * ``"flat"`` —— 噪声与落盘值同单位，无换算、无对照列。
    """

    sheet: str
    shape: str
    noise_min: float
    noise_max: float
    tol_now: float
    tol_cum: float
    step: float
    unit: float                  # shape="unit" 的换算系数；shape="flat" 恒为 1.0
    value_col: int               # 公式所在列（1-based）
    lz_col: int                  # "上次值"所在列（1-based）
    mf_col: int | None           # "对照值"所在列（shape="flat" 为 None）
    mf_fallback_to_lz: bool      # 对照值非数字时是否退回"上次值"
    round_digits: int            # 模板落盘时的 ROUND 位数
    lz_row_fixed: int | None = None   # "上次值"引用行固定（非同行）时记录该行
    mf_row_fixed: int | None = None

    @property
    def to_value(self) -> float:
        """容差空间（毫米）→ 落盘空间（米）的换算系数。"""
        return 1.0 / self.unit if self.shape == "unit" else 1.0

# --------------------------------------------------------------------------- #
# 公式解析
# --------------------------------------------------------------------------- #

def _split_let(formula: str) -> tuple[dict[str, str], str] | None:
    """把 ``LET(...)`` 拆成 ``{绑定名: 绑定表达式}`` + 最终表达式。

    非 LET 公式、或绑定数为奇数（畸形）⇒ 返回 None。
    """
    parts = _let_parts(formula or "")
    if len(parts) < 3 or len(parts) % 2 == 0:
        return None
    body = parts[-1]
    bindings: dict[str, str] = {}
    for i in range(0, len(parts) - 1, 2):
        bindings[parts[i]] = parts[i + 1]
    return bindings, body


def _classify(bindings: dict[str, str]) -> dict[str, str] | None:
    """把绑定名映射到"基名"（``NoiseMin_mm`` → ``NoiseMin``）。

    同名基名出现两次（如同时有 ``dev`` 与 ``dev_mm``）⇒ 视为不认识（None）。
    """
    out: dict[str, str] = {}
    for name in bindings:
        m = _RE_PARAM_NAME.match(name) or _RE_VALUE_NAME.match(name)
        if not m:
            return None
        base = m.group(1)
        if base in out:
            return None
        out[base] = name
    return out


def _resolve_ref_col(expr: str, anchor_row: int) -> tuple[int, int | None] | None:
    """解析一个"同引用"表达式 → ``(列号, 固定行或 None)``。

    支持 ``L2``（同行引用）与 ``OFFSET(F2,0,5)``（同行 + 列偏移）。
    """
    t = (expr or "").strip()
    m = _RE_REF.match(t)
    if m:
        col = _col_index(m.group(1))
        row = int(m.group(2))
        return col, (None if row == anchor_row else row)
    m = _RE_OFFSET.match(t)
    if m:
        col = _col_index(m.group(1))
        row = int(m.group(2)) + int(m.group(3))
        return col + int(m.group(4)), (None if row == anchor_row else row)
    return None


def _parse_mf(expr: str, anchor_row: int) -> tuple[int, int | None, bool] | None:
    """解析"对照值"绑定 → ``(列号, 固定行或 None, 非数字时是否退回上次值)``。

    形如 ``OFFSET(F2,0,5)``（直取）或
    ``IF(ISNUMBER(OFFSET(F2,0,5)),OFFSET(F2,0,5),lz)``（非数字则退回）。
    """
    t = (expr or "").strip()
    got = _resolve_ref_col(t, anchor_row)
    if got is not None:
        return got[0], got[1], False
    m = _RE_ISNUM_OFFSET.match(t)
    if not m:
        return None
    if (m.group(1), m.group(2), m.group(3), m.group(4)) != \
            (m.group(5), m.group(6), m.group(7), m.group(8)):
        return None                      # 两处 OFFSET 指向不同格 ⇒ 理解不了
    col = _col_index(m.group(1))
    row = int(m.group(2)) + int(m.group(3))
    return col + int(m.group(4)), (None if row == anchor_row else row), True


def _re_full(pattern: str, text: str) -> bool:
    """正则整串匹配（忽略大小写）。"""
    return re.fullmatch(pattern, (text or "").strip(), re.IGNORECASE) is not None


def parse_limit_spec(sheet: str, formula: str, value_col: int,
                     anchor_row: int = 2) -> LimitSpec | None:
    """把一张表的限差公式解析成 :class:`LimitSpec`。

    **只认完全理解的两种形态**（其余一律 None ⇒ "未覆盖"，绝不猜）：

    ``unit`` 形（噪声以毫米、落盘以米）::

        LET(NoiseMin_mm, nmin, NoiseMax_mm, nmax, MaxDeviation_mm, tolCum,
            MaxDeviationNow_mm, tolNow, CorrectionStep_mm, step, Unit_mm, unit,
            lz, <上次值>, mf, <对照值>,
            noise_m, (RAND()*(nmax-nmin)+nmin)/unit,
            dev_mm, (lz+noise_m-mf)*unit,
            excessNow_mm, MAX(0,ABS(noise_m)*unit-tolNow),
            excessCum_mm, MAX(0,ABS(dev_mm)-tolCum),
            excess_mm, MAX(excessNow_mm,excessCum_mm),
            correction_mm, IF(excessNow_mm>excessCum_mm,SIGN(noise_m),SIGN(dev_mm))
                           *CEILING(excess_mm,step),
            ROUND(lz+noise_m-correction_mm/unit, digits))

    ``flat`` 形（噪声与落盘同单位、无对照列）::

        LET(NoiseMin, nmin, NoiseMax, nmax, MaxDeviation, tolCum,
            MaxDeviationNow, tolNow, CorrectionStep, step,
            lz, <上次值>, noise, RAND()*(nmax-nmin)+nmin, new, lz+noise,
            excessNow, MAX(0,ABS(noise)-tolNow),
            excessCum, MAX(0,ABS(new)-tolCum),
            excess, MAX(excessNow,excessCum),
            correction, IF(excessNow>excessCum,SIGN(noise),SIGN(new))
                         *CEILING(excess,step),
            ROUND(lz+noise-correction, digits))
    """
    split = _split_let(formula or "")
    if split is None:
        return None
    bindings, body = split
    names = _classify(bindings)
    if names is None:
        return None

    need = ("NoiseMin", "NoiseMax", "MaxDeviationNow", "MaxDeviation",
            "CorrectionStep", "lz", "noise", "excessNow", "excessCum", "excess",
            "correction")
    if any(k not in names for k in need):
        return None

    # ⚠ 只有**数值参数**能按字面量解析；结构绑定（excess/correction/…）是表达式，
    #   下面单独按结构校验。把它们混进数值校验会让整张表永远解析失败（实测踩过）。
    num_keys = ("NoiseMin", "NoiseMax", "MaxDeviationNow", "MaxDeviation",
                "CorrectionStep")
    vals: dict[str, float] = {}
    for k in num_keys:
        v = _num(bindings[names[k]])
        if v is None:
            return None
        vals[k] = v
    noise_min = vals["NoiseMin"]
    noise_max = vals["NoiseMax"]
    tol_now = vals["MaxDeviationNow"]
    tol_cum = vals["MaxDeviation"]
    step = vals["CorrectionStep"]
    if step <= 0 or tol_now < 0 or tol_cum < 0 or noise_min > noise_max:
        return None

    has_unit = "Unit" in names
    unit = 1.0
    if has_unit:
        u = _num(bindings[names["Unit"]])
        if u is None or u <= 0:
            return None
        unit = u
    shape = "unit" if has_unit else "flat"

    # ── 内部结构必须与实现一致（否则本模块"理解"错了模板） ──────────────
    n_lz, n_noise, n_corr = names["lz"], names["noise"], names["correction"]
    n_exnow, n_excum, n_ex = names["excessNow"], names["excessCum"], names["excess"]
    if shape == "unit":
        if "mf" not in names or "dev" not in names:
            return None
        n_mf, n_dev = names["mf"], names["dev"]
        if not _re_full(r"^\(\s*%s\s*\+\s*%s\s*-\s*%s\s*\)\s*\*\s*%s\s*$"
                        % (re.escape(n_lz), re.escape(n_noise), re.escape(n_mf),
                           re.escape(names["Unit"])), bindings[n_dev]):
            return None
        if not _re_full(r"^MAX\(0,ABS\(%s\)\*%s-%s\)$"
                        % (re.escape(n_noise), re.escape(names["Unit"]),
                           re.escape(names["MaxDeviationNow"])), bindings[n_exnow]):
            return None
        if not _re_full(r"^MAX\(0,ABS\(%s\)-%s\)$"
                        % (re.escape(n_dev), re.escape(names["MaxDeviation"])),
                        bindings[n_excum]):
            return None
        body_re = (r"^ROUND\(\s*%s\s*\+\s*%s\s*-\s*%s/%s\s*,\s*(\d+)\s*\)$"
                   % (re.escape(n_lz), re.escape(n_noise), re.escape(n_corr),
                      re.escape(names["Unit"])))
    else:
        if "new" not in names:
            return None
        n_new = names["new"]
        if not _re_full(r"^%s\s*\+\s*%s\s*$"
                        % (re.escape(n_lz), re.escape(n_noise)), bindings[n_new]):
            return None
        if not _re_full(r"^MAX\(0,ABS\(%s\)-%s\)$"
                        % (re.escape(n_noise), re.escape(names["MaxDeviationNow"])),
                        bindings[n_exnow]):
            return None
        if not _re_full(r"^MAX\(0,ABS\(%s\)-%s\)$"
                        % (re.escape(n_new), re.escape(names["MaxDeviation"])),
                        bindings[n_excum]):
            return None
        body_re = (r"^ROUND\(\s*%s\s*\+\s*%s\s*-\s*%s\s*,\s*(\d+)\s*\)$"
                   % (re.escape(n_lz), re.escape(n_noise), re.escape(n_corr)))
    if not _re_full(r"^MAX\(%s,%s\)$" % (re.escape(n_exnow), re.escape(n_excum)),
                    bindings[n_ex]):
        return None
    if not _re_full(r"^IF\(%s>%s,SIGN\(%s\),SIGN\(%s\)\)\*CEILING\(%s,%s\)$"
                    % (re.escape(n_exnow), re.escape(n_excum), re.escape(n_noise),
                       re.escape(n_dev if shape == "unit" else names["new"]),
                       re.escape(n_ex), re.escape(names["CorrectionStep"])),
                    bindings[n_corr]):
        return None

    m = re.match(body_re, body.strip())
    if not m:
        return None
    digits = int(m.group(1))
    if digits < 0 or digits > 8:
        return None

    lz_ref = _resolve_ref_col(bindings[n_lz], anchor_row)
    if lz_ref is None:
        return None
    lz_col, lz_row_fixed = lz_ref
    mf_col = mf_row_fixed = None
    mf_fallback = False
    if shape == "unit":
        got = _parse_mf(bindings[n_mf], anchor_row)
        if got is None:
            return None
        mf_col, mf_row_fixed, mf_fallback = got

    return LimitSpec(
        sheet=sheet, shape=shape,
        noise_min=noise_min, noise_max=noise_max,
        tol_now=tol_now, tol_cum=tol_cum, step=step, unit=unit,
        value_col=value_col, lz_col=lz_col, mf_col=mf_col,
        mf_fallback_to_lz=mf_fallback, round_digits=digits,
        lz_row_fixed=lz_row_fixed, mf_row_fixed=mf_row_fixed)
