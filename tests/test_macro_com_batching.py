"""MF_FixRate 的 COM 批量化守卫（【S4】2026-10-12）。

背景：该函数原先对**每张表**做两类逐格 COM 往返：
  ① 表头行扫描 ``for (hc…) ws.Cells(hr, hc).Value2`` —— 每张表 ``uc`` 次往返
     （uc 常在 50~200），只为定位 4 个固定表头文字；
  ② NJ/NI 列写入 ``for (r…) { ws.Cells(r,njCol).Formula=…; ws.Cells(r,niCol).Value2=… }``
     —— 每张表 ``2N`` 次往返。
COM 是跨进程调用，按格计费；这与本文件既有批量化改造（``MF_DetectSheet``、
``_mfRangeRows``）是同一类问题。

⚠ **等价性不是显然的**，所以本文件不只钉"用了 Range"，更要钉住**成立的前提**：
   · ② 能批量化，是因为 ``fNJ = "=" + 列字母 + "$1"`` 的行是**绝对**引用，
     且目标是**单列纵向**区域 ⇒ Excel 的相对引用调整退化为恒等。
     若有人把 ``$1`` 改成相对行引用、或把目标改成跨列，批量化就变成**静默写错**
     ——这正是最危险的一类改动。故 ``test_batched_nj_write_precondition_still_holds``
     专门钉这个前提。

**未批量化项（刻意保留）**：NA 列 ``ws.Cells(r3, naCol).Formula = "=" + Lprev + r3``
是**逐行不同**的公式，只能用二维数组批量赋值。本仓无该写法先例，且本环境
无 WPS/Excel 可验证真机语义 —— 对一条会写客户工程记录的宏，不引入无法验证的
新写法。留待真机门禁后处理（见 docs/TODO.md）。
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[1]
# 【§98 行数债轮 · 2026-10-24】JSA 宏常量已搬到 template_vba.py（纯搬移，宏文本逐字未改）。
# 本用例读的是**宏文本本身**（不是测代码）⇒ 路径随宏常量的归属一起变。
_SRC = _ROOT / "src" / "monitor_tool" / "core" / "template_vba.py"


def _fixrate_js() -> str:
    """取出 MF_FixRateFormula 的 JS 源码（Python 模板字符串里的原文）。"""
    text = _SRC.read_text(encoding="utf-8")
    m = re.search(r"MF_FIX_RATE_FUNC\s*=\s*'''(.*?)'''", text, re.S)
    assert m, "在 template_vba.py 里找不到 MF_FIX_RATE_FUNC（MF_FixRateFormula 的 JS 常量）"
    js = m.group(1)
    assert "function MF_FixRateFormula" in js, \
        "MF_FIX_RATE_FUNC 的内容与预期不符（不含 MF_FixRateFormula 定义）"
    return js


# --------------------------------------------------------------------------- #
# ① 表头行：整行一次读回
# --------------------------------------------------------------------------- #
def _code_only(js: str) -> str:
    """去掉 // 行注释与 /* */ 块注释后再比对。

    必须去注释：改写说明里本来就会**引用被替换掉的旧写法**（"原来是
    ``ws.Cells(hr, hc).Value2``"），不去掉会把说明当成残留代码，守卫恒红。
    """
    js = re.sub(r"/\*.*?\*/", "", js, flags=re.S)
    return "\n".join(re.sub(r"//.*$", "", ln) for ln in js.splitlines())


def test_header_row_is_read_with_one_range_call():
    """表头定位不得再逐格 ws.Cells(hr, hc).Value2。"""
    code = _code_only(_fixrate_js())
    assert "ws.Cells(hr, hc).Value2" not in code, \
        "表头行仍在逐格读（每张表 uc 次 COM 往返），应改为整行 Range 一次读回"
    assert re.search(r"ws\.Range\(\s*ws\.Cells\(hr,\s*1\)\s*,\s*ws\.Cells\(hr,\s*uc\)\s*\)\.Value2",
                     code), "未找到整行 Range 读回"


def test_header_range_read_normalizes_single_cell_scalar():
    """单格区域时 Excel 返回**标量**而非数组；不归一会取到 undefined。

    这是批量化最容易踩的坑：逐格写永远不会遇到，返回数组的写法却会遇到。
    """
    js = _fixrate_js()
    assert re.search(r"if\s*\(!\(_hdrVals\s+instanceof\s+Array\)\)", js), \
        "缺少单格标量归一（uc==1 时 Range.Value2 返回标量，会取到 undefined）"
    assert re.search(r"_hdrVals\[0\]\[hc\s*-\s*1\]", js), \
        "应按二维数组的行主序取值 _hdrVals[0][hc-1]"


# --------------------------------------------------------------------------- #
# ② NJ/NI：整列一次写入 + 等价性前提
# --------------------------------------------------------------------------- #
def test_nj_ni_columns_are_written_with_range_assignments():
    """NJ/NI 不得再逐行两次写入。"""
    js = _fixrate_js()
    assert not re.search(r"for\s*\(\s*var\s+r\s*=\s*r1\s*;\s*r\s*<=\s*r2", js), \
        "NJ/NI 仍在逐行写（每张表 2N 次 COM 往返），应改为整列 Range 赋值"
    assert re.search(r"ws\.Range\(\s*ws\.Cells\(r1,\s*njCol\)\s*,\s*ws\.Cells\(r2,\s*njCol\)\s*\)\.Formula\s*=\s*fNJ",
                     js), "未找到 NJ 列整列 Formula 赋值"
    assert re.search(r"ws\.Range\(\s*ws\.Cells\(r1,\s*niCol\)\s*,\s*ws\.Cells\(r2,\s*niCol\)\s*\)\.Value2\s*=\s*pv",
                     js), "未找到 NI 列整列 Value2 赋值"


def test_batched_nj_write_precondition_still_holds():
    """★ 钉住批量化的**成立前提** —— 这是本条改动最危险的地方。

    整列一次赋 ``fNJ`` 仅当以下两条同时成立才与逐格写等价：
      ① fNJ 里的行引用是**绝对**的（``$1``）—— 否则 Excel 的相对引用调整会让
         第 2 行起拿到不同的公式，静默写错；
      ② 目标是**单列**（njCol / niCol 各一列）—— 相对部分只有列，单列内列不变。

    任何一条被改掉，本用例立即变红。
    """
    js = _fixrate_js()
    m = re.search(r'var\s+fNJ\s*=\s*(.+?);', js)
    assert m, "找不到 fNJ 的定义（批量化前提无从校验）"
    fnj_expr = m.group(1).strip()
    assert '"$1"' in fnj_expr or "'$1'" in fnj_expr, (
        f"fNJ 必须含绝对行引用 $1，否则整列赋值会按行调整相对引用而写错：{fnj_expr}")
    assert "+" in fnj_expr and "Llast" in fnj_expr, \
        f"fNJ 表达式结构已变，请重新论证批量化等价性：{fnj_expr}"

    # 目标区域必须是 r1..r2 的**同一列**
    for col in ("njCol", "niCol"):
        assert re.search(rf"ws\.Cells\(r1,\s*{col}\)\s*,\s*ws\.Cells\(r2,\s*{col}\)\)", js), \
            f"{col} 的写入区域跨列了 —— 单列批量化的前提不成立，必须退回逐格写"


# --------------------------------------------------------------------------- #
# ③ 刻意未批量化项：不得被"顺手"改成无法验证的写法
# --------------------------------------------------------------------------- #
def test_na_column_is_batched_via_2d_array():
    """★ NA 列已批量化为 N×1 二维数组赋值（S4 收尾，2026-10-13）。

    原实现是逐格写（每表 N 次 COM 往返）。等价性已在真机 WPS 12.1.0.28488 上
    实测通过（探针：逐字相同 / 逐行求值相同 / 各行结果互不相同），故改为
    一次赋二维数组，N 次往返 → 1 次。

    判别力：还原成逐格写，本用例立即变红。
    """
    code = _code_only(_fixrate_js())
    assert not re.search(r"ws\.Cells\(r3,\s*naCol\)\.Formula\s*=\s*\"\=\" \+ Lprev \+ r3",
                         code), \
        "NA 列回到了逐格写（每表 N 次 COM 往返），失去了 S4 批量化的收益"
    assert re.search(r"ws\.Range\(\s*ws\.Cells\(r1,\s*naCol\)\s*,\s*ws\.Cells\(r2,\s*naCol\)\s*\)"
                     r"\.Formula\s*=\s*_naFormulas", code), \
        "NA 列未改为整列二维数组赋值"


def test_na_batch_array_is_two_dimensional():
    """★ 钉住**二维形状** —— NA 批量化唯一的坑，形状错会静默写错数据。

    真机实测：给纵向区域赋**一维**数组**不报错**，而是把第一个元素
    **重复填满整列**。也就是说形状写错时：
      · 没有任何异常/告警；
      · 产出的是"全部行同值"的错误数据 —— 而这是工程测量记录，错了不会有人发现。
    所以这条不是风格检查，是数据正确性检查。
    """
    code = _code_only(_fixrate_js())
    # 必须 push 一个**单元素数组**（二维的最内层）
    assert re.search(r"_naFormulas\.push\(\s*\[\s*\"\=\" \+ Lprev \+ r4\s*\]\s*\)", code), \
        ("NA 数组元素必须是 `[...]`（二维）：一维数组会被 WPS 静默重复填满整列，"
         "且不报错 —— 详见 test_macro_com_batching 真机实测记录")
    # 不得退化成 push 裸字符串
    assert not re.search(r"_naFormulas\.push\(\s*[\"']", code), \
        "NA 数组退化成一维（push 裸字符串）—— 会静默产出全部行同值的错数据"


def test_na_batch_iterates_every_row_exactly_once():
    """数组元素个数必须等于数据行数（r1..r2 全覆盖、不重不漏）。"""
    code = _code_only(_fixrate_js())
    assert re.search(r"for\s*\(\s*var\s+r4\s*=\s*r1\s*;\s*r4\s*<=\s*r2\s*;\s*r4\+\+\s*\)",
                     code), \
        "NA 数组未按 r1..r2 完整遍历（少一行 = 该行 NA 公式缺失，多写 = 越界）"


# --------------------------------------------------------------------------- #
# ④ 语法有效性（node 缺失则 skip，不静默通过）
# --------------------------------------------------------------------------- #
def test_fixrate_js_is_syntactically_valid():
    """批量化改写后宏仍须通过 node --check（语法层）。"""
    node = shutil_which_node()
    if node is None:
        pytest.skip("node 不在 PATH：宏语法校验无法执行（不得静默当作通过）")
    import subprocess
    import tempfile

    js = _fixrate_js()
    # 拆成独立文件校验：MF_FixRate 依赖同模块其它函数，node --check 只查语法，
    # 不查引用，故直接校验片段即可。
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False,
                                     encoding="utf-8", errors="surrogatepass") as fh:
        fh.write(js)
        path = fh.name
    try:
        proc = subprocess.run([node, "--check", path], capture_output=True, text=True,
                              encoding="utf-8", errors="replace")
        assert proc.returncode == 0, f"批量化后宏语法损坏：\n{proc.stderr}"
    finally:
        try:
            Path(path).unlink()
        except OSError:
            pass


def shutil_which_node():
    import shutil

    return shutil.which("node")


if __name__ == "__main__":
    # 脚本通道入口（2026-10-18 P0 batch-1）：本文件被 run_all_tests 以
    # `py -3 tests/<f>.py` 调用。此前无本入口 ⇒ 只定义函数即退出 0、零输出，
    # 总入口把 `rc=0` 读成 PASS（21/78 空跑）。改走 pytest.main 后，
    # 「零收集」由 pytest 自己返回 5 ⇒ 结构上不再可能空转。
    import os as _os
    import sys as _sys

    import pytest as _pytest
    _sys.exit(_pytest.main([_os.path.abspath(__file__), "-q"]))
