# -*- coding: utf-8 -*-
"""抽样形态识别、确定性抽样与修正判定（自 ``sampling_eval.py`` 抽出）。"""
from __future__ import annotations

import hashlib
import re
from typing import Any

from monitor_tool.core.sampling_eval import (
    _CORRECTION_VARS,
    _EXCESS_CUM_VARS,
    _EXCESS_NOW_VARS,
    KNOWN_SHAPES,
    CorrectionInfo,
    EvalContext,
    EvalResult,
    ExcelError,
    UnsupportedShape,
    _clone_ctx,
    _eval_node,
)
from monitor_tool.core.sampling_parser import _CELL_RE, _parse_formula, _tokenize


def shape_signature(formula: str) -> str:
    """形态签名：把**列引用**与**数字字面量**都压成 ``#``，其余原样保留。

    为什么要压数字（2026-10-20）：
    同一形态的"限差/步长"等参数会随模板版本变（9.6 → 10、0.5 → 0.25）⇒
    若把数字算进签名，**换参数就换签名** ⇒ 形态清单会无休止地膨胀。
    ⇒ 签名只表达**结构**（函数、LET 变量名、运算符），参数由公式原文携带。

    ⚠ 保留 LET 变量名是**关键**：生产形态用 ``steps``/``adj``、标准形态用
      ``excessNow``/``correction`` ⇒ 结构不同，签名必不同。
    """
    text = (formula or "").strip()
    if text.startswith("="):
        text = text[1:]
    text = text.replace("_xlfn.", "").replace("_xlpm.", "")
    toks = _tokenize(text)
    parts: list[str] = []
    for idx, t in enumerate(toks):
        if t.kind == "number":
            parts.append("#")
        elif t.kind == "word":
            upper = t.text.upper().lstrip("$")
            nxt = toks[idx + 1] if idx + 1 < len(toks) else None
            is_call = nxt is not None and nxt.kind == "op" and nxt.text == "("
            if is_call:
                parts.append(upper)
            elif _CELL_RE.match(upper):
                parts.append("#")
            else:
                parts.append(t.text)
        elif t.kind == "string":
            parts.append('"…"')
        else:
            parts.append(t.text)
    return "".join(parts)


def shape_id(signature: str) -> str:
    """形态签名 → 短摘要（登记进 :data:`KNOWN_SHAPES` 的键）。"""
    h = hashlib.blake2b(signature.encode("utf-8"), digest_size=8).hexdigest()
    return h[:16]


def classify(formula: str) -> str | None:
    """形态识别：返回形态名；**不认识 ⇒ None**（拒绝启用，绝不猜）。"""
    try:
        sig = shape_signature(formula)
    except UnsupportedShape:
        return None
    return KNOWN_SHAPES.get(shape_id(sig))


def extract_refs(formula: str) -> list[str]:
    """抽出公式里引用的**单元格**（去重、保序）。

    供"把公式送进 WPS 求值"的差分对拍用：求值时需要把**被引用的格**
    （基线值、参数格、对照值列）逐个喂给求值器。
    ⚠ 解析失败时退化为正则扫描（宁可粗一点，也不要没有）。
    """
    try:
        ast = _parse_formula(formula)
    except UnsupportedShape:
        out: list[str] = []
        seen: set[str] = set()
        for m in re.finditer(r"\$?[A-Z]{1,3}\$?\d+", formula or ""):
            t = m.group().replace("$", "").upper()
            if t not in seen:
                seen.add(t)
                out.append(t)
        return out
    out = []
    seen = set()

    def walk(node: tuple) -> None:
        """递归遍历 AST，把遇到的单元格引用按出现顺序收集起来。"""
        if node[0] == "ref":
            if node[1] not in seen:
                seen.add(node[1])
                out.append(node[1])
        elif node[0] == "call":
            for a in node[2]:
                walk(a)
        elif node[0] == "un":
            walk(node[2])
        elif node[0] == "bin":
            walk(node[2])
            walk(node[3])

    walk(ast)
    return out


# --------------------------------------------------------------------------- #
# 确定性抽样
# --------------------------------------------------------------------------- #

def deterministic_uniform(seed: str, sheet: str, cell: str) -> float:
    """确定性抽样：同一 ``(seed, sheet, cell)`` ⇒ 同一 ``[0,1)`` 均匀数。

    ⚠ **不用** Python 内建 ``hash()``（带随机盐 ⇒ 跨进程不一致 ⇒ 不可复算）。
      这里用 blake2b ⇒ 跨进程、跨机器、跨版本都稳定。
    """
    key = "%s|%s|%s" % (seed, sheet, cell)
    digest = hashlib.blake2b(key.encode("utf-8"), digest_size=8).digest()
    return int.from_bytes(digest, "big") / float(1 << 64)


# --------------------------------------------------------------------------- #
# 求值 + 修正判定
# --------------------------------------------------------------------------- #

def evaluate(formula: str, ctx: EvalContext) -> EvalResult:
    """求值一条抽样公式，返回**值 + LET 绑定表 + 修正判定**。

    ⚠ 形态不认识 ⇒ 抛 :class:`UnsupportedShape`（**不返回猜测值**）。
    ⚠ 求值出错（Excel 错误值）⇒ 返回 ``EvalResult(error=...)``，**不抛**。
    """
    ast = _parse_formula(formula)
    env: dict[str, Any] = {}
    ctx.bindings_out = {}
    try:
        value = _eval_node(ast, ctx, env)
    except ExcelError as exc:
        return EvalResult(error=exc.code)
    result = EvalResult(value=value, bindings=dict(ctx.bindings_out))
    result.correction = correction_verdict(result)
    # 修正量（**落盘单位**）：把修正变量置 0 重算一次 ⇒ 两者之差即为落盘口径的修正量。
    # ⚠ 这样算出来的单位自动对齐（不必猜 `adj` 是毫米还是米）。
    if result.correction is not None and result.correction.applied:
        unc = uncorrected_value(formula, ctx)
        if unc is not None and isinstance(value, (int, float)):
            result.correction.amount_in_output = float(value) - unc
    return result


def correction_verdict(result: EvalResult) -> CorrectionInfo:
    """从 LET 绑定表判定"本行是否被施加了修正"（E1-b 内核）。

    三条判定依据（按形态家族）：
      · ``correction`` / ``correction_mm`` —— 越限差修正家族；
      · ``corr`` —— 墙身测斜的累计偏差夹取；
      · ``adj`` —— 生产汇总表的"步数 × 步长"折回。

    ⚠ **该形态一个修正变量都没有 ⇒ ``applied = None``（不可判定）**，
      不得读成"没被修正"。
    """
    b = result.bindings or {}
    var = next((v for v in _CORRECTION_VARS if v in b), None)
    if var is None:
        return CorrectionInfo(applied=None, basis="该形态未暴露修正量")
    raw = b.get(var)
    if raw is None:
        return CorrectionInfo(applied=None, basis="修正量求值失败")
    try:
        amount_raw = float(raw)
    except (TypeError, ValueError):
        return CorrectionInfo(applied=None, basis="修正量不是数值")
    return CorrectionInfo(
        applied=amount_raw != 0.0,
        amount=amount_raw,
        excess_now=_first_number(b, _EXCESS_NOW_VARS),
        excess_cum=_first_number(b, _EXCESS_CUM_VARS),
        basis=var,
    )


def _first_number(b: dict[str, Any], names: tuple[str, ...]) -> float | None:
    """从绑定表里取第一个能转成数值的变量值。"""
    for n in names:
        if n in b and b[n] is not None:
            try:
                return float(b[n])
            except (TypeError, ValueError):
                return None
    return None


def uncorrected_value(formula: str, ctx: EvalContext) -> float | None:
    """把修正量置 0 后重算 ⇒ 得到"**未修正**"的落盘值（落盘单位）。

    ⇒ ``修正量(落盘单位) = 修正后的值 - 未修正的值``（单位自动对齐，
    不必猜 ``adj`` 是毫米还是米）。
    ⚠ 形态不暴露修正变量 ⇒ 返回 None（不可判定，不猜）。
    """
    ast = _parse_formula(formula)
    if ast[0] != "call" or ast[1] != "LET":
        return None
    args = ast[2]
    if len(args) < 3 or len(args) % 2 == 0:
        return None
    names = [a[1] for a in args[0:-1:2] if a[0] == "var"]
    var = next((v for v in _CORRECTION_VARS if v in names), None)
    if var is None:
        return None
    env: dict[str, Any] = {}
    local = _clone_ctx(ctx)
    # 先算出全部绑定，再把修正变量改成 0，最后求末项
    try:
        for i in range(0, len(args) - 1, 2):
            name_node = args[i]
            if name_node[0] != "var":
                return None
            env[name_node[1]] = _eval_node(args[i + 1], local, env)
    except ExcelError:
        return None
    env[var] = 0.0
    try:
        return float(_eval_node(args[-1], local, env))
    except ExcelError:
        return None
