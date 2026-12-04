# -*- coding: utf-8 -*-
"""构建期开关「启用态」与注释表述的自洽判据（路线图 M6 / §377）。

为什么需要
----------
`docs/开发日志_卷21.md` 记过一次真实漂移：`run_shift.py::_prefill_shift_sheet` 的 docstring
写着「该路径当前未启用（T1 默认关）」，而实际常量是 `T1_MACRO_MANUAL_ENABLED = True` ——
**注释是开关打开之前留下的**，会误导下一个读代码的人（当初就是它把维护者带偏的）。
同型问题在 `run_result.py` 也有一处（说半开档「默认关/默认 False/未达成」，实际已开启）。

M6 的目标是「从对账数字升级为对账**决策状态**」：一个开关**是否启用**是代码事实，
注释/文档里对它的表述必须与常量一致，任一方向矛盾都该判红并点名。

判据（双向自洽，不追求 NLP）
--------------------------
对每个**登记的**开关：
  * 真值 = AST 解析该模块的模块级赋值（不 import —— 避免导入副作用 / 依赖缺失）；
  * 在该源文件里，凡**同一行或紧邻 ±2 行**同时出现「该开关名/话题词」与
    「未启用 / 默认关 / 默认 False / 尚未启用」⇒ 若真值为 **True** 判红；
  * 反向：出现「已启用 / 已开启 / 已打开」⇒ 若真值为 **False** 判红。
「同一行或 ±2 行」的窄窗口是关键：整文件粗扫会把「回退开关置 False」「一旦启用」这类
**条件说明**误判成现行声明（那是本仓反复吃亏的误报源，不重复）。

为什么不放 doc_meta
------------------
doc_meta 只管 `docs/**` 与 README；这里的对象是 `src/**` 的注释，语义与扫描面都不同，
分开一个守卫更清楚，也便于各自带 `--selftest` 与判别力实证。

退出码：0 = 全部自洽；1 = 有矛盾（点名文件:行）；2 = 登记与源码对不上（登记失效，未核查）。
"""
from __future__ import annotations

import argparse
import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# 「关闭态」与「开启态」表述（只在窄窗口内、且针对已登记开关的窗口才用）。
RE_OFF = re.compile(r"未启用|默认关|默认\s*\**\s*False|尚未启用|默认关闭")
RE_ON = re.compile(r"已启用|已开启|已打开")

# 登记表：flag 名 → (真值定义文件, 注释扫描文件, 话题正则)。
#
# ⚠ **真值文件与注释文件是两个位置**：常量常定义在 A 文件（如 run_core.py / readback.py），
#   而"启用态"的说法写在 B 文件（如 run_shift.py / run_result.py）。只扫 B 也**刻意不扫 A** ——
#   因为 A 里常有「仍未启用 T1 的**路径**：逐轮模式」这类**正确限定句**，整文件扫会把它误判成
#   "说 T1 未启用"（误报源）。范围窄是有意的，宁可漏一点、不制造噪音守卫（那会被加豁免架空）。
FLAGS: dict[str, tuple[str, str, re.Pattern[str]]] = {
    "T1_MACRO_MANUAL_ENABLED": (
        "src/monitor_tool/core/run_core.py",
        "src/monitor_tool/core/run_shift.py",
        re.compile(r"\bT1\b|宏期\s*MANUAL|预平移|_prefill_shift_sheet"),
    ),
    "VALUE_READBACK_V1V2_JUDGE": (
        "src/monitor_tool/core/readback.py",
        "src/monitor_tool/core/run_result.py",
        re.compile(r"VALUE_READBACK_V1V2_JUDGE|半开档|值级判官"),
    ),
    "P1_FORMULA_TAKEOVER": (
        "src/monitor_tool/core/p1_formula_apply.py",
        "src/monitor_tool/core/p1_formula_apply.py",
        re.compile(r"P1_FORMULA_TAKEOVER|\bP1\b|公式接管"),
    ),
    "B_LAYER_INSERT_ENABLED": (
        "src/monitor_tool/core/column_insert.py",
        "src/monitor_tool/core/column_insert.py",
        re.compile(r"B_LAYER_INSERT_ENABLED|B\s*层插列|插列"),
    ),
    "B_LAYER_PREFILL_ENABLED": (
        "src/monitor_tool/core/column_prefill.py",
        "src/monitor_tool/core/column_prefill.py",
        re.compile(r"B_LAYER_PREFILL_ENABLED|B\s*层填值|填值"),
    ),
}

# 赋值行本身（`NAME = True/False`）是真值声明，不是"对启用态的表述" ⇒ 不作窗口锚点，
# 否则它上方两行里若恰有说明文字会被拖进来（自检里"远距离"那格就是这么暴露的）。
_ASSIGN_LINE = re.compile(r"^\s*[A-Z][A-Z0-9_]*\s*=\s*(?:True|False)\s*(?:#.*)?$")


def read_flag_truth(path: Path, name: str) -> bool | None:
    """AST 解析模块级 ``name = True/False`` 的真值；找不到返回 None（登记失效）。"""
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except (OSError, SyntaxError):
        return None
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for tgt in node.targets:
                if isinstance(tgt, ast.Name) and tgt.id == name:
                    if isinstance(node.value, ast.Constant) and isinstance(
                            node.value.value, bool):
                        return node.value.value
    return None


def scan_file(path: Path, truth: bool, topic: re.Pattern[str]) -> list[tuple[int, str]]:
    """在窄窗口（本行 ±2 行）内找与真值矛盾的表述，返回 [(行号, 行文本)]。"""
    lines = path.read_text(encoding="utf-8").splitlines()
    bad: list[tuple[int, str]] = []
    for i, line in enumerate(lines):
        if _ASSIGN_LINE.match(line):      # 赋值行不是"表述"，不作锚点
            continue
        if not topic.search(line):
            continue
        lo, hi = max(0, i - 2), min(len(lines), i + 3)
        window = "\n".join(lines[lo:hi])
        if truth and RE_OFF.search(window):
            bad.append((i + 1, line.strip()))
        elif not truth and RE_ON.search(window):
            bad.append((i + 1, line.strip()))
    return bad


def verify() -> tuple[int, list[str]]:
    """返回 (rc, 判红项)；rc=2 表示登记失效（未核查）。"""
    reds: list[str] = []
    stale_reg: list[str] = []
    for name, (truth_rel, evid_rel, topic) in FLAGS.items():
        truth_path = ROOT / truth_rel
        evid_path = ROOT / evid_rel
        if not truth_path.is_file() or not evid_path.is_file():
            stale_reg.append("%s：登记路径不存在（%s / %s）"
                             % (name, truth_rel, evid_rel))
            continue
        truth = read_flag_truth(truth_path, name)
        if truth is None:
            stale_reg.append("%s：在 %s 里找不到模块级 bool 赋值（登记失效）"
                             % (name, truth_rel))
            continue
        for lineno, text in scan_file(evid_path, truth, topic):
            reds.append("%s:%d 与常量 %s=%s 矛盾：%s"
                        % (evid_rel, lineno, name, truth, text[:100]))
    if stale_reg:
        return 2, stale_reg + reds
    return (1 if reds else 0), reds


def selftest() -> list[str]:
    """合成样本跑真判定链：双向矛盾必红、条件句不误报、真值解析对。"""
    import tempfile

    bad: list[str] = []
    with tempfile.TemporaryDirectory(prefix="flag_state_") as td:
        d = Path(td)

        def write(text: str) -> Path:
            p = d / "probe.py"
            p.write_text(text, encoding="utf-8")
            return p

        # 真值解析：True / False / 找不到
        p = write("FLAG_A = True\nFLAG_B = False\n")
        if read_flag_truth(p, "FLAG_A") is not True:
            bad.append("真值解析：True 未读出")
        if read_flag_truth(p, "FLAG_B") is not False:
            bad.append("真值解析：False 未读出")
        if read_flag_truth(p, "FLAG_C") is not None:
            bad.append("真值解析：不存在的常量竟返回非 None")

        # 正向矛盾：常量 True，窗口内写「默认关」⇒ 必红
        p = write("# FLAG_A 默认关（观察期）\nFLAG_A = True\n")
        if not scan_file(p, True, re.compile(r"FLAG_A")):
            bad.append("常量 True 却写「默认关」未判红（判据恒绿）")
        # 反向矛盾：常量 False，窗口内写「已开启」⇒ 必红
        p = write("# FLAG_B 已开启\nFLAG_B = False\n")
        if not scan_file(p, False, re.compile(r"FLAG_B")):
            bad.append("常量 False 却写「已开启」未判红")

        # 条件句不误报：常量 True，写「回退开关置 False」/「一旦启用」⇒ 不红
        p = write("# 回退：置 False 即回到改前路径\n# 一旦启用就会造成问题\nFLAG_A = True\n")
        if scan_file(p, True, re.compile(r"FLAG_A")):
            bad.append("条件句（回退 False / 一旦启用）被误判为矛盾（误报）")

        # 窄窗口 + 赋值行不作锚点：话题说明在第 1 行，矛盾词在第 5 行（>2 行外）⇒ 不算
        p = write("# FLAG_A 说明\n# 填\n# 充\n# 填\n# 远方的『默认关』不属于本开关\nFLAG_A = True\n")
        if scan_file(p, True, re.compile(r"FLAG_A")):
            bad.append("远距离表述被误纳入（窗口不够窄 / 赋值行被当锚点）")

    # 真登记必须全部能解析出真值（登记 ⇄ 源码一一对应，防登记腐烂）
    for name, (truth_rel, evid_rel, _topic) in FLAGS.items():
        t = read_flag_truth(ROOT / truth_rel, name)
        if t is None:
            bad.append("登记失效：%s 在 %s 里解析不到 bool 赋值" % (name, truth_rel))
        if not (ROOT / evid_rel).is_file():
            bad.append("登记失效：%s 的注释文件不存在 %s" % (name, evid_rel))
    return bad


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="构建期开关启用态 ⇄ 注释表述 自洽判据")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args(argv)
    if args.selftest:
        problems = selftest()
        for p in problems:
            print("  FAIL " + p)
        print("----- 自检：%s -----" % ("FAIL" if problems else "PASS（判别力全过）"))
        return 1 if problems else 0
    rc, reds = verify()
    for r in reds:
        print("  FAIL " + r)
    print("----- 结果：%s（rc=%d，登记 %d 个开关）-----"
          % ({0: "PASS", 1: "FAIL", 2: "SKIP 登记失效"}[rc], rc, len(FLAGS)))
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
