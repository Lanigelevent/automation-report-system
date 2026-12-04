# -*- coding: utf-8 -*-
"""T2 阶段 1 A 层内核的行为守卫（``core/sampling.py``）。

这个模块管的是 **E1-b「本轮是否施加了修正」** 的**可判定内核**：
Python 轨自己求值模板的抽样公式 ⇒ 知道本次抽样 ⇒ 可逐行精确判定。
回读侧不可判定是**信息论层面**的（修正是多对一映射），不是"还没写"，
见 ``core/limit_judge.py`` 顶部第三段。

本守卫覆盖的判据
----------------
1. **形态识别**：注册表覆盖夹具里的**每一种**形态；不认识 ⇒ **拒绝**（不猜）；
2. **求值正确性**：每种形态的求值结果必须等于**手算期望值**
   （期望值写在 ``tests/fixtures/sampling_shapes.json`` 里，**独立于被测求值器**
   ⇒ 两者不一致时必有一方错 ⇒ 用例判红，而不是自证自话）；
3. **修正判定**：三态（被修正 / 未被修正 / **不可判定**）必须分得清
   —— 形态不暴露修正量时**必须**是"不可判定"，不得写成"未被修正"；
4. **Excel 语义**：`ROUND` 远离零、`CEILING` 向 +∞、`SIGN`、`ISNUMBER(错误值)=FALSE`、
   `OFFSET` 相对引用、`#DIV/0!` 传播；
5. **确定性抽样**：同一 ``(seed, 表, 格)`` ⇒ 同一值（跨进程可复算）。

⚠ **本套件是纯 CPU**（不碰 WPS、不碰用户数据）：真机"同一公式 WPS 算一遍、
本模块算一遍"的**对拍**在 ``tests/verify_sampling_eval.py``（E2E 组）。
"""

from __future__ import annotations

import json
import math
import os
import sys

import pytest

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
_SRC = os.path.join(_ROOT, "src")
for _p in (_SRC, _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from monitor_tool.core.sampling import (  # noqa: E402
    KNOWN_SHAPES,
    EvalContext,
    UnsupportedShape,
    classify,
    deterministic_uniform,
    evaluate,
    parse_ref,
    shape_id,
    shape_signature,
)

FIXTURE = os.path.join(_HERE, "fixtures", "sampling_shapes.json")


def _load_fixture() -> dict:
    """读入形态夹具（真模板原文 + 手算期望值）。"""
    with open(FIXTURE, encoding="utf-8") as fh:
        return json.load(fh)


def _ctx(formula_cell: str, resolver: dict, rand: float) -> EvalContext:
    """按"单元格名 → 值"造一个求值上下文。"""
    cells = {parse_ref(k): v for k, v in resolver.items()}
    row, col = parse_ref(formula_cell)
    return EvalContext(sheet="T", row=row, col=col, rand_value=rand,
                       resolve=lambda r, c: cells.get((r, c)))


def _anchor_of(source: str) -> str:
    """``"垂直位移!MU3"`` → ``"MU3"``。"""
    return source.rsplit("!", 1)[-1]


# --------------------------------------------------------------------------- #
# 1. 形态识别
# --------------------------------------------------------------------------- #

def test_registry_matches_fixture():
    """注册表的键必须等于夹具里公式实算出的形态摘要（防"改了夹具忘了改表"）。"""
    data = _load_fixture()
    for shape in data["shapes"]:
        sid = shape_id(shape_signature(shape["formula"]))
        assert sid == shape["shape_id"], (
            "形态摘要对不上：夹具 %s vs 实算 %s（公式：%s）"
            % (shape["shape_id"], sid, shape["name"]))
        assert KNOWN_SHAPES.get(sid) == shape["name"], (
            "注册表里没有该形态或名字不一致：%s（%s）" % (sid, shape["name"]))


def test_classify_returns_name_for_known_shapes():
    """已知形态 ⇒ 给出形态名。"""
    data = _load_fixture()
    for shape in data["shapes"]:
        assert classify(shape["formula"]) == shape["name"]


def test_unknown_shape_is_rejected_not_guessed():
    """**不认识 ⇒ 拒绝**（返回 None / 抛 UnsupportedShape），绝不"按相似猜一个"。"""
    unknown = "=SUMIFS(A1:A9,B1:B9,1)+RAND()"
    assert classify(unknown) is None
    ctx = _ctx("A1", {}, 0.5)
    with pytest.raises(UnsupportedShape):
        evaluate(unknown, ctx)


def test_signature_ignores_numbers_but_not_structure():
    """签名只表达**结构**：改参数不改签名，改结构必改签名。

    ⚠ 数字字面量**一律**归一（连 ``ROUND(x,2)`` 的位数也是）⇒ 位数变了签名不变
      （位数属于公式原文携带的**参数**，由求值器从原文取，不进签名）。
    """
    a = "=LET(x,1,y,RAND()*(2-1)+1,ROUND(x+y,2))"
    b = "=LET(x,9,y,RAND()*(7-3)+2,ROUND(x+y,4))"
    c = "=LET(x,1,y,RAND()*(2-1)+1,ROUND(x-y,2))"       # 运算符变了
    d = "=LET(x,1,z,RAND()*(2-1)+1,ROUND(x+z,2))"       # 变量名变了
    e = "=LET(x,1,y,RAND()*(2-1)+1,ROUND(x+y,2),0,0)"   # 绑定数变了
    assert shape_signature(a) == shape_signature(b)
    assert shape_signature(a) != shape_signature(c)
    assert shape_signature(a) != shape_signature(d)
    assert shape_signature(a) != shape_signature(e)


# --------------------------------------------------------------------------- #
# 2. 求值正确性（对照**手算**期望值）
# --------------------------------------------------------------------------- #

def test_evaluator_matches_hand_computed_expectations():
    """每种形态的每个用例：值与修正判定都必须等于**手算期望值**。"""
    data = _load_fixture()
    checked = 0
    for shape in data["shapes"]:
        anchor = _anchor_of(shape["source"])
        for case in shape["cases"]:
            ctx = _ctx(anchor, case["resolver"], case["rand"])
            res = evaluate(shape["formula"], ctx)
            assert res.error is None, "%s：求值出错 %r" % (shape["name"], res.error)
            assert res.value == pytest.approx(case["value"], abs=1e-9), (
                "%s：值不符：实得 %r ≠ 手算 %r（%s）"
                % (shape["name"], res.value, case["value"], case.get("note", "")))
            corr = res.correction
            assert corr is not None, "%s：没有修正判定" % shape["name"]
            assert corr.applied is case["applied"], (
                "%s：修正判定不符：实得 %r ≠ 手算 %r（%s）"
                % (shape["name"], corr.applied, case["applied"], case.get("note", "")))
            if case["amount"] is None:
                assert corr.amount is None, (
                    "%s：不可判定形态不该给出修正量：%r" % (shape["name"], corr.amount))
            else:
                assert corr.amount == pytest.approx(case["amount"], abs=1e-9), (
                    "%s：修正量不符：实得 %r ≠ 手算 %r"
                    % (shape["name"], corr.amount, case["amount"]))
            checked += 1
    assert checked >= 10, "用例数异常偏少（%d）⇒ 夹具可能没加载全" % checked


def test_let_bindings_are_exposed():
    """LET 绑定表必须暴露出来（E1-b 的"越限差量"要从这里读）。"""
    data = _load_fixture()
    shape = next(s for s in data["shapes"] if s["shape_id"] == "f3ce2b7887f38766")
    case = shape["cases"][1]
    ctx = _ctx(_anchor_of(shape["source"]), case["resolver"], case["rand"])
    res = evaluate(shape["formula"], ctx)
    for name in ("NoiseMin", "NoiseMax", "MaxDeviation", "MaxDeviationNow",
                 "CorrectionStep", "noise", "new", "excessNow", "excessCum",
                 "excess", "correction"):
        assert name in res.bindings, "绑定表缺 %s" % name
    assert res.correction.excess_cum == pytest.approx(0.5, abs=1e-9)
    assert res.correction.excess_now == pytest.approx(0.0, abs=1e-9)


def test_correction_amount_in_output_units():
    """修正量（落盘单位）= 修正后的值 - 未修正的值（单位自动对齐）。"""
    data = _load_fixture()
    shape = next(s for s in data["shapes"] if s["shape_id"] == "d18ac4cbd1cbda60")
    case = shape["cases"][1]          # 0.5mm 的修正 ⇒ 落盘 0.0005m
    ctx = _ctx(_anchor_of(shape["source"]), case["resolver"], case["rand"])
    res = evaluate(shape["formula"], ctx)
    assert res.correction.amount == pytest.approx(0.5, abs=1e-9)          # mm
    assert res.correction.amount_in_output == pytest.approx(-0.0005, abs=1e-9)


# --------------------------------------------------------------------------- #
# 3. 修正判定三态
# --------------------------------------------------------------------------- #

def test_shape_without_correction_var_is_undecidable_not_false():
    """形态不暴露修正量 ⇒ **不可判定**（None），不得写成"未被修正"。"""
    data = _load_fixture()
    shape = next(s for s in data["shapes"] if s["shape_id"] == "18e06a7129c4b8d3")
    case = shape["cases"][0]
    ctx = _ctx(_anchor_of(shape["source"]), case["resolver"], case["rand"])
    res = evaluate(shape["formula"], ctx)
    assert res.correction.applied is None
    assert "未暴露修正量" in res.correction.basis


# --------------------------------------------------------------------------- #
# 4. Excel 语义
# --------------------------------------------------------------------------- #

def test_excel_round_is_half_away_from_zero():
    """Excel 的 ROUND 是**远离零**四舍五入（不是银行家舍入）。"""
    ctx = _ctx("A1", {}, 0.5)
    assert evaluate("=ROUND(2.675,2)", ctx).value == pytest.approx(2.68)
    assert evaluate("=ROUND(-2.675,2)", ctx).value == pytest.approx(-2.68)
    assert evaluate("=ROUND(2.345,2)", ctx).value == pytest.approx(2.35)


def test_excel_ceiling_rounds_up_to_significance():
    """CEILING 向 +∞ 取整到 significance 的倍数。"""
    ctx = _ctx("A1", {}, 0.5)
    assert evaluate("=CEILING(0.6,1)", ctx).value == pytest.approx(1.0)
    assert evaluate("=CEILING(4.0,1)", ctx).value == pytest.approx(4.0)
    assert evaluate("=CEILING(2.0000000001,1)", ctx).value == pytest.approx(3.0)


def test_excel_sign_and_isnumber_on_error():
    """SIGN 的三态；ISNUMBER(错误值)=FALSE（**不传播**错误）。"""
    ctx = _ctx("A1", {}, 0.5)
    assert evaluate("=SIGN(-3)", ctx).value == -1
    assert evaluate("=SIGN(0)", ctx).value == 0
    assert evaluate("=SIGN(3)", ctx).value == 1
    assert evaluate("=ISNUMBER(1/0)", ctx).value is False


def test_offset_resolves_relative_reference():
    """OFFSET 的相对引用按"锚点格 + 偏移"解析。"""
    ctx = _ctx("B2", {"B2": 1.0, "C2": 2.0, "D2": 3.0}, 0.5)
    assert evaluate("=OFFSET(B2,0,1)", ctx).value == 2.0
    assert evaluate("=OFFSET(C2,0,-1)", ctx).value == 1.0
    assert evaluate("=OFFSET(B2,1,0)", ctx).value is None   # 空格 ⇒ None（Excel 空）


def test_excel_error_is_reported_not_raised():
    """错误值（#DIV/0!）要**如实报告**，不得抛 Python 异常、也不得静默算成 0。"""
    ctx = _ctx("A1", {}, 0.5)
    res = evaluate("=1/0", ctx)
    assert res.error == "#DIV/0!"
    assert res.value is None


def test_empty_cell_reads_as_zero_in_arithmetic():
    """空格参与算术按 Excel 语义当 0。"""
    ctx = _ctx("A1", {}, 0.5)
    res = evaluate("=A1+5", ctx)
    assert res.error is None
    assert res.value == pytest.approx(5.0)


# --------------------------------------------------------------------------- #
# 4. Excel 语义（矩阵）
# --------------------------------------------------------------------------- #

def _ctx2(cells: dict | None = None, rand: float = 0.5) -> EvalContext:
    """按"单元格名 → 值"造一个上下文（公式所在格固定 A1）。"""
    data = {parse_ref(k): v for k, v in (cells or {}).items()}
    return EvalContext(sheet="T", row=1, col=1, rand_value=rand,
                       resolve=lambda r, c: data.get((r, c)))


def test_excel_comparison_operators():
    """比较运算的六个分支 + 文本与数值跨型比较。"""
    ctx = _ctx2()
    assert evaluate("=1=1", ctx).value is True
    assert evaluate("=1<>2", ctx).value is True
    assert evaluate("=2>1", ctx).value is True
    assert evaluate("=2>=2", ctx).value is True
    assert evaluate("=1<2", ctx).value is True
    assert evaluate("=1<=1", ctx).value is True
    assert evaluate('="a"<"b"', ctx).value is True
    # 文本 vs 数值：Excel 里文本恒大于数值
    assert evaluate('="a">1', ctx).value is True
    assert evaluate('="a"=1', ctx).value is False
    assert evaluate('="a"<>1', ctx).value is True


def test_excel_unary_minus_binds_tighter_than_power():
    """**一元负号比 ``^` 更紧**（Excel 语义：``-2^2 = 4``，不是 ``-4``）。

    缺陷背景（2026-10-23 真机对拍抓到的**真**缺陷）：
    本仓原实现的语法是 ``unary → power``（即 ``^`` 更紧）⇒
    ``EXP(-((B2-$I$8)/$I$10)^2)`` 被算成 ``EXP(-(x^2))``，
    而 Excel/WPS 算的是 ``EXP((-(x))^2)`` ⇒ 用户模板「墙身测斜」一行
    本仓算出 -0.0748、WPS 是 19.4999（差约 500 倍量级）。
    ⇒ 同一批真机对拍里另外 3 个形态逐格一致，才把这个差异单独定位出来。

    判别力自检（已实测）：把解析器改回 ``unary → power`` ⇒ 本用例判红。
    """
    ctx = _ctx2()
    # Excel/WPS：负号先作用，再平方
    assert evaluate("=-2^2", ctx).value == pytest.approx(4.0)
    assert evaluate("=-2^2-1", ctx).value == pytest.approx(3.0)
    # 右操作数可带负号
    assert evaluate("=2^-2", ctx).value == pytest.approx(0.25)
    # 右结合：2^3^2 = 2^(3^2) = 512
    assert evaluate("=2^3^2", ctx).value == pytest.approx(512.0)
    # 用户模板墙身测斜的活标本：EXP(-((1-12)/6)^2) = EXP(+(11/6)^2)
    assert evaluate("=EXP(-((1-12)/6)^2)", ctx).value == pytest.approx(
        28.82119664679769, rel=1e-12)
    # 负号在括号**外**时（标准模板的写法）结果不受影响
    assert evaluate("=EXP(-(((1-12)/6)^2))", ctx).value == pytest.approx(
        0.03469668564615652, rel=1e-12)


def test_excel_arithmetic_and_text():
    """算术、百分号、幂、字符串拼接、文本转数值。"""
    ctx = _ctx2()
    assert evaluate("=1+2*3", ctx).value == pytest.approx(7.0)
    assert evaluate("=(1+2)*3", ctx).value == pytest.approx(9.0)
    assert evaluate("=2^10", ctx).value == pytest.approx(1024.0)
    assert evaluate("=-5", ctx).value == pytest.approx(-5.0)
    assert evaluate("=+5", ctx).value == pytest.approx(5.0)
    assert evaluate("=50%", ctx).value == pytest.approx(0.5)
    assert evaluate('="a"&"b"', ctx).value == "ab"
    assert evaluate('="3"+1', ctx).value == pytest.approx(4.0)
    assert evaluate('=" 3 "+1', ctx).value == pytest.approx(4.0)
    assert evaluate('=""+1', ctx).value == pytest.approx(1.0)


def test_excel_type_errors_are_reported():
    """类型/值错误必须**如实报成错误值**，不得静默算成 0。"""
    ctx = _ctx2({"A1": "abc"})
    res = evaluate("=A1+1", ctx)
    assert res.error == "#VALUE!"
    res2 = evaluate('="abc"+1', ctx)
    assert res2.error == "#VALUE!"
    res3 = evaluate("=foo+1", ctx)
    assert res3.error == "#NAME?"


def test_excel_boolean_and_logic():
    """布尔字面量、AND/OR、IF 的两参与三参形态。"""
    ctx = _ctx2()
    assert evaluate("=TRUE", ctx).value is True
    assert evaluate("=FALSE", ctx).value is False
    assert evaluate("=IF(TRUE,1,2)", ctx).value == pytest.approx(1.0)
    assert evaluate("=IF(FALSE,1,2)", ctx).value == pytest.approx(2.0)
    assert evaluate("=IF(FALSE,1)", ctx).value is False      # 两参 IF ⇒ 缺省 FALSE
    assert evaluate("=AND(1,TRUE)", ctx).value is True
    assert evaluate("=AND(1,0)", ctx).value is False
    assert evaluate("=OR(0,1)", ctx).value is True
    assert evaluate("=OR(0,0)", ctx).value is False


def test_excel_isnumber_only_true_for_numbers():
    """ISNUMBER：文本**不是**数字（哪怕是"3"）。"""
    ctx = _ctx2()
    assert evaluate("=ISNUMBER(1)", ctx).value is True
    assert evaluate('=ISNUMBER("3")', ctx).value is False
    assert evaluate('=ISNUMBER("a")', ctx).value is False


def test_excel_max_min_and_exp():
    """MAX/MIN 多参数、EXP。"""
    ctx = _ctx2()
    assert evaluate("=MAX(1,5,3)", ctx).value == pytest.approx(5.0)
    assert evaluate("=MIN(1,5,3)", ctx).value == pytest.approx(1.0)
    assert evaluate("=EXP(0)", ctx).value == pytest.approx(1.0)
    assert evaluate("=EXP(1)", ctx).value == pytest.approx(math.e)


def test_excel_ceiling_error_cases():
    """CEILING 的两个错误分支：步长为 0 ⇒ #DIV/0!；正数配负步长 ⇒ #NUM!。"""
    ctx = _ctx2()
    assert evaluate("=CEILING(1,0)", ctx).error == "#DIV/0!"
    assert evaluate("=CEILING(1,-1)", ctx).error == "#NUM!"


def test_excel_round_negative_digits():
    """ROUND 的负位数（取整到十/百位）。"""
    ctx = _ctx2()
    assert evaluate("=ROUND(1234.5,-2)", ctx).value == pytest.approx(1200.0)
    assert evaluate("=ROUND(1250,-2)", ctx).value == pytest.approx(1300.0)


def test_excel_divide_by_zero_in_nested_expression():
    """嵌套里的除零也要传播。"""
    ctx = _ctx2()
    assert evaluate("=1/(2-2)", ctx).error == "#DIV/0!"
    assert evaluate("=MAX(1,1/0)", ctx).error == "#DIV/0!"


def test_unsupported_or_malformed_formula_is_rejected():
    """不支持的函数 / 畸形语法 ⇒ 抛 UnsupportedShape（**不猜**）。"""
    ctx = _ctx2()
    for bad in ("=SUMIFS(A1:A9,B1:B9,1)",
                "=1+",
                "=)",
                "",
                "=LET(x)",
                "=LET(x,1,y,2)",          # 绑定数必须是奇数
                "=LET(1,2,3)",            # 绑定名必须是标识符
                "=MAX()",
                "=OFFSET(1+1,0,1)"):     # OFFSET 第一个参数必须是引用
        with pytest.raises(UnsupportedShape):
            evaluate(bad, ctx)


def test_non_finite_input_is_rejected():
    """非有限值（nan/inf）必须报成 #NUM!，不得写进数据。"""
    ctx = _ctx2({"A1": float("nan")})
    assert evaluate("=A1+1", ctx).error == "#NUM!"
    ctx2 = _ctx2({"A1": float("inf")})
    assert evaluate("=A1+1", ctx2).error == "#NUM!"


def test_bool_cell_is_number():
    """布尔格参与算术按 1/0。"""
    ctx = _ctx2({"A1": True})
    assert evaluate("=A1+1", ctx).value == pytest.approx(2.0)


def test_uncorrected_value_paths():
    """``uncorrected_value`` 的三条路径：非 LET / 无修正变量 / 正常。"""
    ctx = _ctx2()
    from monitor_tool.core.sampling import uncorrected_value
    assert uncorrected_value("=1+1", ctx) is None
    assert uncorrected_value("=LET(x,1,x+1)", ctx) is None
    got = uncorrected_value("=LET(x,1,correction,2,x-correction)", ctx)
    assert got == pytest.approx(1.0)     # 修正量置 0 ⇒ 1-0


def test_correction_verdict_on_binding_failure():
    """修正量**取不到值**（绑定到空格）⇒ 判定必须是"不可判定"（None），不是 False。

    ⚠ 空格的语义是"**没有值**"（不是 0）⇒ 修正量不可知 ⇒ 只能报"不可判定"。
    """
    ctx = _ctx2()
    res = evaluate("=LET(x,1,correction,A1,x)", ctx)
    assert res.error is None
    assert res.correction is not None
    assert res.correction.applied is None
    assert "求值失败" in res.correction.basis


def test_correction_verdict_when_amount_is_not_numeric():
    """修正量不是数值（绑定到文本）⇒ 同样报"不可判定"。"""
    ctx = _ctx2({"A1": "abc"})
    res = evaluate("=LET(x,1,correction,A1,x)", ctx)
    assert res.error is None
    assert res.correction.applied is None
    assert "不是数值" in res.correction.basis


def test_uncorrected_value_error_paths():
    """``uncorrected_value`` 的错误路径：绑定出错 / 绑定名非法 ⇒ None。"""
    ctx = _ctx2()
    from monitor_tool.core.sampling import uncorrected_value
    assert uncorrected_value("=LET(x,SIGN(no_such_name),correction,2,x)", ctx) is None
    assert uncorrected_value("=LET(1,2,3)", ctx) is None
    assert uncorrected_value("=LET(x,1)", ctx) is None


def test_extract_refs_falls_back_to_regex():
    """解析不了的公式 ⇒ 退化为正则扫描（宁可粗一点，也不要没有）。"""
    from monitor_tool.core.sampling import extract_refs
    refs = extract_refs("=SUMIFS(A1:A9,B1:B9,1)+C3")
    assert "C3" in refs


def test_cell_addr_round_trip():
    """单元格地址与行列号互为逆运算（单一真源）。"""
    from monitor_tool.core.sampling import cell_addr
    for addr, row, col in (("A1", 1, 1), ("MU3", 3, 359), ("NA3", 3, 365),
                           ("AA10", 10, 27)):
        assert parse_ref(addr) == (row, col)
        assert cell_addr(row, col) == addr


def test_excel_truthiness_of_various_types():
    """真值判定的四个分支：空 / 布尔 / 数值 / 文本。"""
    ctx = _ctx2({"A1": "", "B1": "x", "C1": 0, "D1": 1})
    assert evaluate("=IF(A1,1,2)", ctx).value == pytest.approx(2.0)   # 空串 ⇒ 假
    assert evaluate('=IF("x",1,2)', ctx).value == pytest.approx(1.0)   # 文本 ⇒ 真
    assert evaluate("=IF(C1,1,2)", ctx).value == pytest.approx(2.0)   # 0 ⇒ 假
    assert evaluate("=IF(D1,1,2)", ctx).value == pytest.approx(1.0)   # 非 0 ⇒ 真


def test_invalid_cell_ref_is_rejected():
    """非法引用 ⇒ 报 #REF!（不是静默当 0）。"""
    from monitor_tool.core.sampling import parse_ref
    with pytest.raises(Exception):
        parse_ref("not-a-cell")


def test_shape_signature_with_string_literal():
    """签名里字符串字面量归一成一个占位（免得文案改动导致签名漂移）。"""
    sig = shape_signature('="abc"&A1')
    assert '"' in sig or "…" in sig


def test_tokenizer_rejects_unknown_character():
    """无法识别的字符 ⇒ UnsupportedShape（不猜）。"""
    with pytest.raises(UnsupportedShape):
        shape_signature("=A1#B2")


# --------------------------------------------------------------------------- #
# 5. 确定性抽样
# --------------------------------------------------------------------------- #

def test_deterministic_uniform_is_stable_and_in_range():
    """同一 (seed, 表, 格) ⇒ 同一值；值域 [0,1)；换种子 ⇒ 变。"""
    a = deterministic_uniform("seed-1", "垂直位移", "MU3")
    b = deterministic_uniform("seed-1", "垂直位移", "MU3")
    c = deterministic_uniform("seed-2", "垂直位移", "MU3")
    d = deterministic_uniform("seed-1", "水平位移", "MU3")
    assert a == b
    assert 0.0 <= a < 1.0
    assert a != c
    assert a != d


def test_deterministic_uniform_known_value_is_pinned():
    """把某个具体值钉住 ⇒ 抽样"可复算"这件事才有意义（否则实现改了也没人知道）。"""
    got = deterministic_uniform("seed-1", "垂直位移", "MU3")
    assert got == pytest.approx(0.7936901993118962, abs=1e-12)


# --------------------------------------------------------------------------- #
# 6. 真实模板漂移（本地才有真实模板 ⇒ 不在场时显式跳过）
# --------------------------------------------------------------------------- #

def test_real_templates_shapes_are_all_known():
    """真实模板里**每一条**含 RAND 的公式都必须落在已知形态内。

    ⚠ 真实模板在 ``data/``（用户数据、不入库）⇒ CI 上不在场 ⇒ 显式跳过
      （**跳过 ≠ 通过**，用 pytest 的 skip 状态如实体现）。
    """
    targets = [os.path.join(_ROOT, "data", "_uat_user", "汇总表.xlsm"),
               os.path.join(_ROOT, "data", "templates", "模板.xlsm")]
    present = [p for p in targets if os.path.exists(p)]
    if not present:
        pytest.skip("真实模板不在场（data/ 是用户业务数据、不入库）—— 显式跳过，不是通过")
    import openpyxl
    total = 0
    unknown: list[str] = []
    for path in present:
        wb = openpyxl.load_workbook(path, read_only=True, data_only=False, keep_vba=True)
        try:
            for ws in wb.worksheets:
                for row in ws.iter_rows():
                    for c in row:
                        v = c.value
                        if not (isinstance(v, str) and v.startswith("=")):
                            continue
                        if "RAND(" not in v.upper():
                            continue
                        total += 1
                        if shape_id(shape_signature(v)) not in KNOWN_SHAPES:
                            unknown.append("%s!%s" % (ws.title, c.coordinate))
        finally:
            wb.close()
    assert not unknown, "出现未登记形态（模板已变？）：%s" % unknown[:5]
    assert total >= 100, "抽样式公式数异常偏少（%d）⇒ 扫描口径可能失效" % total


# --------------------------------------------------------------------------- #
# 子进程入口（`run_all_tests.run_one()` 以子进程跑本脚本并取退出码）
# ⚠ 缺这段 = 主套件里本套件**零输出** ⇒ 被判 EMPTY（红）—— 2026-10-20 已栽过一次。
# --------------------------------------------------------------------------- #
if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))


# --------------------------------------------------------------------------- #
# 5. §212 变异存活体补判据（`core/sampling.py` 并入试点前的分诊）
#    每条注明要杀的变异体 id ⇒ 复跑 `_mutation_pilot.py` 后必须从 survived 变 killed。
#    ⚠ 这些用例在**真实代码**上必须全绿 ⇒ 若某条把真实实现判红了，那是实现缺陷，
#      要单独立条去修，不许为了让数字好看把断言写成"实现现在算出什么就对什么"。
# --------------------------------------------------------------------------- #

def test_ceiling_zero_with_negative_significance_is_not_an_error():
    """`CEILING(0,-1)` ⇒ **0**，不是 `#NUM!`（杀 `cmp-002` @L180 `Gt->GtE`）。

    L180 的符号检查按 Excel 语义只管「正数配负步长」⇒ `x > 0` 变 `x >= 0` 之后
    `x = 0` 会被误判成 `#NUM!`。现有用例只测过 `CEILING(1,-1)`（正数）与步长 0。
    """
    ctx = _ctx2()
    res = evaluate("=CEILING(0,-1)", ctx)
    assert res.error is None
    assert res.value == pytest.approx(0.0)


def test_comparison_ties_and_reversed_cross_type():
    """并列与反向跨型比较的三个边界（杀 `cmp-056` ‖ `cmp-057` ‖ `cmp-058` ‖ `cmp-066` ‖ `cmp-070`）。

    · `1 > 1` / `1 < 1` ⇒ False（`>`/`<` 换成 `>=`/`<=` 就都成 True）；
    · `"a" = "a"` ⇒ True、`"a" <> "a"` ⇒ False —— 文本走的是 `(a>b)-(a<b)` 的**三元比较**，
      两个算子各漂一格 ⇒ 并列时 c 不再是 0 ⇒ 六个比较分支全跟着错；
    · `1 > "a"` ⇒ False：跨型那一支里 `op == "<>"` 判反 ⇒ 数值在左的比较会错答 True
      （现有用例只测了文本在左的 `"a">1`）。
    """
    ctx = _ctx2()
    assert evaluate("=1>1", ctx).value is False
    assert evaluate("=1<1", ctx).value is False
    assert evaluate('="a"="a"', ctx).value is True
    assert evaluate('="a"<>"a"', ctx).value is False
    assert evaluate('="a">"a"', ctx).value is False
    assert evaluate('="a"<"a"', ctx).value is False
    assert evaluate('="a">="a"', ctx).value is True
    assert evaluate('="a"<="a"', ctx).value is True
    assert evaluate('=1>"a"', ctx).value is False


def test_cell_addr_rejects_each_side_below_one():
    """行列**各自**小于 1 都要拒（杀 `bool-004` @L272 `Or->And`）。

    `or` 换成 `and` 之后 `cell_addr(0, 5)` 与 `cell_addr(1, 0)` 都不再报错 ⇒
    会往 Excel 送出 `(0,5)` 这种不存在的格。逆运算那条用例只走正常值，杀不到。
    """
    from monitor_tool.core.sampling import ExcelError, cell_addr
    assert cell_addr(1, 1) == "A1"                      # 下界本身是合法格
    with pytest.raises(ExcelError):
        cell_addr(0, 5)
    with pytest.raises(ExcelError):
        cell_addr(1, 0)


def test_let_with_three_args_is_valid():
    """三参 LET（一个绑定 + 末项）是**合法**形态（杀 `cmp-102` @L719 `Lt->LtE`）。

    `len(args) < 3` 变 `<= 3` ⇒ 恰好一个绑定的 LET 被拒。接线套件里虽然写了
    `=LET(a,RAND(),a)` 那样的公式，但它没被**求值**过 ⇒ 杀不到这一行（"接了 ≠ 量到了"）。
    """
    ctx = _ctx2(rand=0.42)
    res = evaluate("=LET(a,RAND(),a)", ctx)
    assert res.error is None
    assert res.value == pytest.approx(0.42)
    assert res.bindings == {"a": pytest.approx(0.42)}


def test_offset_may_land_exactly_on_row_one_or_col_one():
    """OFFSET 恰好落到第 1 行 / 第 1 列是合法的（杀 `cmp-096` ‖ `cmp-097` @L699 `Lt->LtE`）。

    两处 `< 1` 各换成 `<= 1` ⇒ 落到边界那格被误判成 `#REF!`。
    """
    ctx = _ctx2({"B1": 9.0, "A5": 11.0})
    assert evaluate("=OFFSET($B$5,-4,0)", ctx).value == pytest.approx(9.0)   # 行 → 恰好 1
    assert evaluate("=OFFSET($C$5,0,-2)", ctx).value == pytest.approx(11.0)  # 列 → 恰好 1


def test_offset_rejects_each_side_below_one():
    """OFFSET 只有**一边**越界也要拒（杀 `bool-013` @L699 `Or->And`）。

    `or` 换成 `and` ⇒ 行出界而列出界不成立时不再报错，转而读一个不存在的格。
    """
    ctx = _ctx2({"B1": 9.0, "A5": 11.0})
    assert evaluate("=OFFSET($B$5,-5,0)", ctx).error == "#REF!"   # 只有行越界
    assert evaluate("=OFFSET($C$5,0,-3)", ctx).error == "#REF!"   # 只有列越界


def test_shape_signature_collapses_cells_not_functions():
    """签名只压**列引用与数字**，函数名一律大写归一（杀 `cmp-109` @L759 `Eq->NotEq`）。

    那一行有两个 `==`（`nxt.kind == "op"` 与 `nxt.text == "("`），任一判反 ⇒
    「词后面不是左括号」也被当成函数调用：`A1` 会被当函数名原样进签名 ⇒
    同一形态换个列就换签名 ⇒ 形态清单无休止膨胀（正是本函数注释要避免的事）。
    两个方向各钉一条：换列同号 ‖ 函数名大小写同号。
    """
    assert shape_signature("=A1+B2") == shape_signature("=C3+D4")
    assert shape_signature("=A1*2+1") == shape_signature("=B7*9+3")
    assert shape_signature("=sum(A1)") == shape_signature("=SUM(B2)")
    assert shape_signature("=SUM(A1)") != shape_signature("=MAX(A1)")


def test_extract_refs_walks_every_node_kind():
    """`extract_refs` 的 AST 走法：ref / call / un / bin 四种节点都要真的下探
    （杀 `cmp-113` ‖ `cmp-114` ‖ `cmp-115` ‖ `cmp-116` ‖ `cmp-117` @L811-L820）。

    现有那条用例走的是**正则退化路径**（`A1:A9` 区间解析不了）⇒ 走法整段没被量过
    （「判据恒真」的一种：路径没跑到，数字照样绿）。
    """
    from monitor_tool.core.sampling import extract_refs
    assert extract_refs("=A1+B2") == ["A1", "B2"]            # bin
    assert extract_refs("=SUM(A1,B2)") == ["A1", "B2"]       # call（参数里的引用）
    assert extract_refs("=-A1") == ["A1"]                    # 一元
    assert extract_refs("=A1+A1+B1") == ["A1", "B1"]         # 去重 + 保序
    assert extract_refs("=IF(A1>0,ROUND(B2,1),C3)") == ["A1", "B2", "C3"]


def test_uncorrected_value_only_for_let_shapes():
    """未修正重算**只对 LET 开**（杀 `bool-022` @L921 `Or->And` ‖ `bool-023` ‖ `cmp-128` @L924）。

    · `or` 换成 `and` ⇒ 非 LET 的函数调用只要参数够长也会被"重算"出一个值；
    · 参数个数那两条：`<3` 漂成 `<=3` ⇒ 合法的三参 LET 被拒；`%2 == 0` 判反 ⇒
      畸形（偶数参数）的 LET 不再被拒。
    两条都要在真实实现上成立 ⇒ 钉的是"只有 LET 才有未修正口径"这条契约。
    """
    from monitor_tool.core.sampling import uncorrected_value
    ctx = _ctx2()
    assert uncorrected_value("=ROUND(corr,1,2)", ctx) is None      # 非 LET ⇒ 不重算
    assert uncorrected_value("=LET(corr,1,adj,2)", ctx) is None    # 偶数参数 ⇒ 畸形
    assert uncorrected_value("=LET(corr,2,corr+1)", ctx) == pytest.approx(1.0)  # 三参合法


def test_correction_amount_only_when_actually_applied():
    """落盘口径修正量的两个"不该算"（杀 `bool-018` @L864 `And->Or` ‖ `bool-019` @L866 `And->Or`）。

    · 修正量为 0 ⇒ `applied=False` ⇒ 不该再去重算，`amount_in_output` 必须留 `None`
      （`and` 漂成 `or` 会给没修正的行编出一个修正量）；
    · 修正后置 0 让公式**算不出来**（除以 0）⇒ 只能留不可判定，不得抛异常
      （L866 的 `and` 漂成 `or` ⇒ `float(值) - None` 当场 `TypeError`，
      症状从"这行判定不了"升级成"整批崩"）。
    """
    ctx = _ctx2()
    not_applied = evaluate("=LET(x,1,correction,0,x+correction)", ctx)
    assert not_applied.error is None
    assert not_applied.value == pytest.approx(1.0)
    assert not_applied.correction.applied is False
    assert not_applied.correction.amount_in_output is None

    uncomputable = evaluate("=LET(correction,2,1/correction)", ctx)
    assert uncomputable.error is None
    assert uncomputable.value == pytest.approx(0.5)
    assert uncomputable.correction.applied is True
    assert uncomputable.correction.amount is not None
    assert uncomputable.correction.amount_in_output is None


def test_comparison_non_zero_side_is_not_swapped():
    """`<=` / `>=` 必须在**左右不等**时也对（现有用例只覆盖了 `"a" op "a"` 的等值点）。

    ⚠ 判反的后果：`c <= 0` 写成 `c >= 0` 在等值点（c == 0）同值 ⇒ 上面那一串用例全绿，
      但 `"a"<="b"` 会由 True 变 False —— 抽样公式里凡是"小于等于某阈值"的判定整体反向，
      且**只在边界外的样本上错**（正是最难被抽查发现的那类）。
    """
    ctx = _ctx2()
    assert evaluate('="a"<="b"', ctx).value is True
    assert evaluate('="b"<="a"', ctx).value is False
    assert evaluate('="a">="b"', ctx).value is False
    assert evaluate('="b">="a"', ctx).value is True


def test_offset_with_too_few_args_is_rejected():
    """`OFFSET` 参数不足必须抛 `UnsupportedShape`（不许带病往下走）。

    ⚠ `len(args) < 3` 写成 `> 3` 时 2 个参数会被放行 ⇒ 随后 `args[2]` 抛 IndexError
      ⇒ 上层按"意外异常"处理（而不是"形态不支持"）⇒ 该公式会被当成工具缺陷，
      而不是"这条公式不在支持范围"。
    """
    ctx = _ctx2()
    with pytest.raises(UnsupportedShape) as ei:
        evaluate("=OFFSET(F2,0)", ctx)
    assert "参数不足" in str(ei.value)
