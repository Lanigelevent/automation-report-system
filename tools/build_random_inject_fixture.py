# -*- coding: utf-8 -*-
"""构造「随机注入 openpyxl↔COM 等价性 E2E」专用夹具。

背景
----
I3（随机注入迁 COM）的硬门槛之一是：两写后端对三种随机写法（let / block / inline）
的产物必须逐格等价。基准模板 `汇总表.xlsm` 仅含 1 个 inline 表，覆盖不足。
本工具生成一个**自给夹具**，含每种写法 ≥2 表，供 `tests/verify_random_inject_equivalence.py`
比对 openpyxl 路径与 WPS COM 路径的产物。

夹具构造严格贴合 `random_inject` 的解析契约（_resolve_spec / _apply_random_to_wb /
_read_random_values），保证夹具能被正确识别为对应 kind，且随机参数可被读写：

  * block 表：I1 文本表头 + I2:I16 全数值（_is_param_block_column 判定为参数区）；
  * let 表：含 `_xlpm.Noise*` 的 LET 公式（_resolve_spec 判为 let；_mm 后缀表各一张）；
  * inline 表：`=RAND()*(max-min)+min` 形式（无内层括号，匹配 inline 探测正则）。

用法::

    py -3 tools/build_random_inject_fixture.py          # 生成 / 覆盖夹具
    py -3 tools/build_random_inject_fixture.py --check  # 仅自检覆盖度，不写盘
"""
from __future__ import annotations

# 控制台编码兜底（2026-07-20 多角色审查）：中文 Windows 控制台默认 cp936，
# 打印 ✓/✗/⇒ 这类字符会 UnicodeEncodeError ⇒ 守卫“崩”与“判红”不可分。
# 只把“无法编码”降级为替换符（**不改编码本身**，中文仍可读）。
try:
    import sys as _sys_c
    for _st_c in (_sys_c.stdout, _sys_c.stderr):
        getattr(_st_c, "reconfigure", lambda **_k: None)(errors="replace")
except Exception:  # noqa: BLE001 — 启动期兜底，失败不影响脚本本身
    pass


import os
import sys
import argparse

import openpyxl

# 让工具可直接以 `py -3 tools/xxx.py` 运行（src 为包根）
_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from monitor_tool.core import random_inject as ri  # noqa: E402
from monitor_tool.core.template_recog import detect_data_sheets  # noqa: E402

FIXTURE = os.path.join(_ROOT, "data", "fixtures", "_测试基准", "随机注入等价夹具.xlsm")

# ── 各 kind 的测试随机值（用于判定写后终态；构造夹具本身只需结构正确）────────
# block 默认值（保证被识别为参数区）；这里也给出「写后」期望值（在闸门里用）
# 【2026-10-18 双维度同步】I17=累计变化量限差 / I18=累计修正步长（与
# constants._BLOCK_SHEET_PARAMS 同序同值）；漏同步会让读回用默认值补位、
# 闸门报一句与真实原因无关的「token 不同」。
BLOCK_DEFAULTS = [0.8, -1.53, 0.15, 1, 1, 0.8, 12, 1, 6, 20, -1, 4, 28, 1, 3, 50.0, 1.0]

# 构造用 LET 公式（非 _mm / _mm 两张）
# 【2026-10-18 双维度同步】补 MaxDeviationNow（本次变化量限差）——此前是旧单维度
# 形态，闸门的 LET_TEST 一加该参数就暴露「公式里没有、读回用默认值补位」。
# 参数名与顺序对齐 constants._LET_SHEET_PARAMS（写计划按名解析，顺序无关）。
LET_FORMULA = ("=LET(_xlpm.NoiseMin, -1.6, _xlpm.NoiseMax, 0.5, "
               "_xlpm.MaxDeviation, 19.6, _xlpm.MaxDeviationNow, 5, "
               "_xlpm.CorrectionStep, 0.5, "
               "RAND()*(_xlpm.NoiseMax-_xlpm.NoiseMin)+_xlpm.NoiseMin)")
LET_FORMULA_MM = ("=LET(_xlpm.NoiseMin_mm, -1.6, _xlpm.NoiseMax_mm, 0.5, "
                  "_xlpm.MaxDeviation_mm, 19.6, _xlpm.MaxDeviationNow_mm, 5, "
                  "_xlpm.CorrectionStep_mm, 0.5, "
                  "RAND()*(_xlpm.NoiseMax_mm-_xlpm.NoiseMin_mm)+_xlpm.NoiseMin_mm)")

# inline 公式：max=10, min=-10 -> (10--10) 含双负，但探测/读取正则均能解析；
# 闸门里改用阳性 max/min 避免 WPS 对 `5--5` 的归一化干扰比对。
INLINE_FORMULA = "=RAND()*(10--10)+-10"


def _add_block(ws, header: str):
    ws["I1"] = header
    for i, v in enumerate(BLOCK_DEFAULTS, start=2):
        ws.cell(row=i, column=9).value = v


def _add_let(ws, formula: str):
    # 公式置于 B2，落在 _scan_sheet_random 的扫描范围（前 4000 行）
    ws["B2"] = formula


def _add_inline(ws, formula: str):
    ws["B2"] = formula


def build(path: str) -> None:
    wb = openpyxl.Workbook()
    # 默认 Sheet 改名为第一个 block 表
    ws0 = wb.active
    ws0.title = "测斜A"
    _add_block(ws0, "墙身测斜参数区A")

    sheets = [
        ("测斜B", "block", lambda w: _add_block(w, "墙身测斜参数区B")),
        ("竖向位移A", "let", lambda w: _add_let(w, LET_FORMULA)),
        ("竖向位移B", "let_mm", lambda w: _add_let(w, LET_FORMULA_MM)),
        ("轴力A", "inline", lambda w: _add_inline(w, INLINE_FORMULA)),
        ("轴力B", "inline", lambda w: _add_inline(w, INLINE_FORMULA)),
    ]
    for name, _kind, fill in sheets:
        w = wb.create_sheet(title=name)
        fill(w)

    os.makedirs(os.path.dirname(path), exist_ok=True)
    wb.save(path)


def check_coverage(path: str) -> dict:
    wb = openpyxl.load_workbook(path)
    kinds = {}
    for s in detect_data_sheets(wb):
        spec, _f, _ = ri._resolve_spec(s, wb)
        if spec:
            kinds.setdefault(spec["kind"], []).append(s)
    return kinds


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="仅自检覆盖度，不写盘")
    args = ap.parse_args(argv)

    if args.check and not os.path.exists(FIXTURE):
        print("! 夹具不存在：%s" % FIXTURE)
        return 2

    if not args.check:
        build(FIXTURE)
        print("已生成夹具：%s" % FIXTURE)

    kinds = check_coverage(FIXTURE)
    print("检测到的随机写法覆盖：")
    for k, v in sorted(kinds.items()):
        print("  %s : %d 表 -> %s" % (k, len(v), v))
    ok = all(len(v) >= 2 for v in kinds.values()) and set(kinds) >= {"let", "block", "inline"}
    print("覆盖度达标（三种 kind 各≥2）：%s" % ("YES" if ok else "NO"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
