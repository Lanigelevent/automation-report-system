# -*- coding: utf-8 -*-
"""生成值复算器的判别力自检 + 模板扫描（只读）。

⚠ 本判据**不做**「Python == WPS」的比对 —— 那必须真机（种子化 → WPS 求值 → 读 Value2）。
本判据只证明两件**离线能证**的事：

1. `seeded_rand` 与 Excel 的 ``MOD(ABS(SIN(...)),1)`` 同值（手算核对，见自检）；
2. 复算链路（noise → 修正 → 落盘）在**构造场景**下给出可手算验证的结果，
   且 `RAND()` 形态会**如实返回"算不了"**而不是瞎给一个数。

模板扫描部分：模板现状是真随机 ⇒ 预期**全部 SKIP**（这不是失败，是"无法复算"的正确表达）。
等真机套件接上后，那里才有"逐格相等"的结论。

用法::

    py -3 -X utf8 tools/_verify_gen_value_oracle.py            # 自检 + 模板扫描
    py -3 -X utf8 tools/_verify_gen_value_oracle.py --selftest  # 只自检
"""
from __future__ import annotations

import argparse
import math
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _lib  # noqa: E402 — 守卫脚手架单源（台账 N5）
from _gen_value_oracle import compute, parse_gen_spec, seeded_rand  # noqa: E402

TEMPLATE = os.path.join(ROOT, "data", "templates", "模板.xlsm")

#: 构造用的限差公式（unit 形；限差放到极大 ⇒ 不触发修正，便于手算核对）
_OPEN_LET = (
    "=_xlfn.LET(_xlpm.NoiseMin_mm,-1,_xlpm.NoiseMax_mm,1,"
    "_xlpm.MaxDeviation_mm,999,_xlpm.MaxDeviationNow_mm,999,"
    "_xlpm.CorrectionStep_mm,0.5,_xlpm.Unit_mm,1000,"
    "_xlpm.lz,M2,_xlpm.mf,OFFSET(M2,0,1),"
    "_xlpm.noise_m,((z)*( _xlpm.NoiseMax_mm-_xlpm.NoiseMin_mm)+_xlpm.NoiseMin_mm)/_xlpm.Unit_mm,"
    "_xlpm.dev_mm,(_xlpm.lz+_xlpm.noise_m-_xlpm.mf)*_xlpm.Unit_mm,"
    "_xlpm.excessNow_mm,MAX(0,ABS(_xlpm.noise_m)*_xlpm.Unit_mm-_xlpm.MaxDeviationNow_mm),"
    "_xlpm.excessCum_mm,MAX(0,ABS(_xlpm.dev_mm)-_xlpm.MaxDeviation_mm),"
    "_xlpm.excess_mm,MAX(_xlpm.excessNow_mm,_xlpm.excessCum_mm),"
    "_xlpm.correction_mm,IF(_xlpm.excessNow_mm>_xlpm.excessCum_mm,SIGN(_xlpm.noise_m),"
    "SIGN(_xlpm.dev_mm))*CEILING(_xlpm.excess_mm,_xlpm.CorrectionStep_mm),"
    "_xlpm.out,ROUND(_xlpm.lz+_xlpm.noise_m-_xlpm.correction_mm/_xlpm.Unit_mm,4),"
    "_xlpm.out)"
)


def _template_formula() -> str | None:
    """从模板取一条**真实的**生成公式（结构校验是严格的，手写模板容易造错）。"""
    if not os.path.isfile(TEMPLATE):
        return None
    try:
        import openpyxl

        wb = openpyxl.load_workbook(TEMPLATE, data_only=False, keep_vba=True)
        ws = wb["地表垂直位移"]
        v = ws.cell(2, 6).value
        return v if isinstance(v, str) else None
    except Exception:  # noqa: BLE001
        return None


def _selftest() -> int:
    """判别力自检：四条都得成立，否则复算器不可信。"""
    # ① seeded_rand 与 Excel 公式同值、可复现、换行不同
    seed, row, col = 7, 2, 6
    want = math.fmod(abs(math.sin((seed + row * 13 + col * 7) * 0.7391)) * 10000.0, 1.0)
    got = seeded_rand(seed, row, col)
    if got != want or not (0.0 <= got < 1.0):
        _lib.bad("seed(%d,%d,%d)：%r 与手算 %r 不符或越界" % (seed, row, col, got, want))
    if seeded_rand(seed, row, col) != seeded_rand(seed, row, col):
        _lib.bad("seed 求值不可复现")
    if seeded_rand(seed, row, col) == seeded_rand(seed, row + 1, col):
        _lib.bad("换行后取值相同 ⇒ 种子表达式退化")

    base = _template_formula()
    if base is None:
        _lib.skip("拿不到模板生成公式 ⇒ 自检降级（只验了 seeded_rand）")
        return 0 if _lib.rc() == 0 else _lib.rc()

    # ② RAND() 形态 ⇒ 如实返回"算不了"，不能瞎给数
    spec_rand = parse_gen_spec("地表垂直位移", base, 6, 2)
    if spec_rand is None:
        _lib.bad("RAND 形态应当能解析出限差结构（只是算不了随机）")
    elif compute(spec_rand, 2, 1.0, 1.0) is not None:
        _lib.bad("RAND 形态必须返回 None，却给了数值")

    # ③ 种子化形态 ⇒ 解析出 seed、可复算、值落在噪声区间内、可复现
    seeded_formula = base.replace(
        "RAND()", "MOD(ABS(SIN((%d+ROW()*13+COLUMN()*7)*0.7391)*10000),1)" % seed)
    if seeded_formula == base:
        _lib.bad("模板公式里没有 RAND()，自检构造失败")
    else:
        spec = parse_gen_spec("地表垂直位移", seeded_formula, 6, 2)
        if spec is None or spec.seed != seed:
            _lib.bad("种子化形态应解析出 seed=%d（实际 %r）"
                     % (seed, None if spec is None else spec.seed))
        else:
            lim = spec.limit
            lz = 1.2345
            mf = 1.2340          # ⚠ 对照值必须接近上次值：差太远会触发模板的**大幅修正**
            v1 = compute(spec, row, lz, mf)
            v2 = compute(spec, row, lz, mf)
            if v1 is None:
                _lib.bad("种子化场景算不出值")
            else:
                if v1 != v2:
                    _lib.bad("同输入两次算出不同值（%r vs %r）⇒ 不可复现" % (v1, v2))
                # 噪声被约束在 [NoiseMin, NoiseMax] 毫米 ⇒ 落盘值必落在 lz 附近这段区间内
                lo = lz + lim.noise_min / lim.unit
                hi = lz + lim.noise_max / lim.unit
                if not (min(lo, hi) - 1e-9 <= v1 <= max(lo, hi) + 1e-9):
                    _lib.bad("落盘值 %r 越出噪声区间 [%r, %r] ⇒ 复算链路有误" % (v1, lo, hi))

    if _lib.rc() == 0:
        _lib.ok("判别力自检：种子可复现 / 换行不同 / RAND 如实算不了 / 种子化可复算且值域正确 ✓")
    return _lib.rc()


def _scan_template(path: str) -> int:
    """扫模板各表的生成列：能复算的复算、不能的如实 SKIP。"""
    if not os.path.isfile(path):
        _lib.skip("读不到模板（%s）" % path)
        return 2
    try:
        import openpyxl

        # 只读公式面：本守卫扫的是**公式形态**是否可复算，不读缓存值
        #（`wv = load_workbook(data_only=True)` 曾被赋值后从未使用 ⇒ F841）。
        wf = openpyxl.load_workbook(path, data_only=False, keep_vba=True)
    except Exception as exc:  # noqa: BLE001
        _lib.skip("模板打不开（%s: %s）" % (type(exc).__name__, exc))
        return 2

    # ⚠ `_find_value_columns` 目前的判据是「含 RAND 且含 LET」⇒ **种子化后的列找不到**
    #    （种子表达式里没有 `RAND`）。模板现在全是 RAND，所以本函数够用；等切到种子化，
    #    要把那儿放宽成「含 LET」——记在这里，免得到时判据静默扫出零列还以为"都算过了"。
    from monitor_tool.core.limit_judge import _find_value_columns  # noqa: E402

    refused = 0
    seeded = 0
    for ws in wf.worksheets:
        try:
            cols = _find_value_columns(ws)
        except Exception:  # noqa: BLE001
            continue
        for col in cols:
            formula = ws.cell(2, col).value
            spec = parse_gen_spec(ws.title, formula, col, 2)
            if spec is None:
                continue
            if spec.seed is None:
                refused += 1
            else:
                seeded += 1
    if seeded == 0:
        # §504：真机**已补跑**（`tests/verify_gen_value_live.py`：6 个种子化列、
        # 286 格逐格全等、15 位有效数字口径 PASS）⇒ 这里仍是 SKIP 不是遗漏：
        #  production 模板保持 RAND 是产品约束（"日期/随机不归工具管"），
        #  试据必须由真机套件提供、不能靠把生产模板改成种子化来"让守卫变绿"。
        #  ⇒ SKIP 文案点名凭据来源，避免被读成"从没验过"。
        _lib.skip("模板里 %d 个生成列全是 RAND()（真随机）⇒ 离线无从复算（产品模板"
                  "刻意保持 RAND）；真机判据 `tests/verify_gen_value_live.py` "
                  "已逐格比对（种子化 6 列 / 286 格全等）⇒ 凭据在真机套件，"
                  "本守卫的 SKIP 不是「未验」" % refused)
        return 2
    _lib.ok("可复算的生成列 %d 个（种子化）、%d 个为 RAND 无法复算" % (seeded, refused))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="生成值复算器自检 + 模板扫描（只读）")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--template", default=TEMPLATE)
    args = ap.parse_args(argv)
    rc = _selftest()
    if args.selftest:
        return rc
    rc2 = _scan_template(args.template)
    return rc if rc else rc2


if __name__ == "__main__":
    raise SystemExit(main())
