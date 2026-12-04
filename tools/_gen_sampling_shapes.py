#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""生成 ``tests/fixtures/sampling_shapes.json``（T2 阶段 1 A 层 · 形态夹具）。

为什么要有这个工具
------------------
``src/monitor_tool/core/sampling.py`` 的形态注册表（``KNOWN_SHAPES``）登记的是
**真机实测的抽样公式结构**。要复核"注册表覆盖了真实模板里的**每一条**含
``RAND`` 函数的公式"，就需要一份**从真实模板抽出来的原文**——但 ``data/`` 是
**用户业务数据、不入库** ⇒ CI 上没有真实模板 ⇒ 必须有一份**入库的夹具**。

本工具做两件事：
  ① 从真实模板（``data/_uat_user/汇总表.xlsm`` 与 ``data/templates/模板.xlsm``）
     **逐字**抽取每种形态的代表公式（含来源单元格）；
  ② 合并**手算期望值**（本文件里的 ``_CASES``）⇒ 夹具里的期望值是**独立于
     被测求值器**算出来的（手算），不是"求值器自己算一遍当答案"。

⚠ **期望值是手算的**：手算过程写在每个 case 的 ``note`` 里（可复核）。
  ⇒ 若求值器与手算不一致 ⇒ **必有一方错** ⇒ 用例判红（而不是自证自话）。

跑法::

    web/backend/.venv/Scripts/python.exe tools/_gen_sampling_shapes.py
    web/backend/.venv/Scripts/python.exe tools/_gen_sampling_shapes.py --check

``--check`` 只比对"当前夹具 == 重新生成的夹具"，不写盘（CI/门禁用）。

退出码：0 = 成功；1 = 夹具与真模板不一致（``--check``）；2 = 真实模板不在场
（显式 SKIP，不是"通过"）。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
_SRC = os.path.join(_ROOT, "src")
for _p in (_SRC, _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from monitor_tool.core.sampling import KNOWN_SHAPES, shape_id, shape_signature  # noqa: E402

# 真实模板（不在库 ⇒ 本工具在 CI 上只能 --check 夹具本身）
TARGETS = [
    ("生产汇总表", os.path.join(_ROOT, "data", "_uat_user", "汇总表.xlsm")),
    ("标准模板", os.path.join(_ROOT, "data", "templates", "模板.xlsm")),
    # 【2026-10-23 新增】用户提供的**真实模板对**（logs/ 不入库 ⇒ 不在场时自动跳过）。
    #   它有三个**标准模板没有**的形态（少一个 MaxDeviationNow ⇒ 越限差单段）⇒
    #   必须有真机来源的原文进夹具，否则那几个形态永远只有"合成公式"，不是真实证据。
    ("用户模板", os.path.join(_ROOT, "logs", "_tpl_user", "汇总表模板.xlsm")),
]

FIXTURE = os.path.join(_ROOT, "tests", "fixtures", "sampling_shapes.json")

#: 每种形态的**代表表**（决定夹具里放哪条公式）——固定优先级 ⇒ 夹具可复现。
#:
#: ⚠ 为什么必须固定：同一**结构**在标准模板里有多个**参数实例**
#:   （墙顶/地表/立柱垂直位移结构相同、限差参数不同）⇒ 代表元若随遍历顺序漂移，
#:   夹具里的期望值就跟着漂移 ⇒ 夹具不可复算。固定代表元 = 固定期望值。
_PREFERRED_SHEET = {
    "24392b9353935233": "垂直位移",
    "063f55eff770e467": "水平位移",
    "ebc5b10eed90b27d": "坑外水位",
    "d18ac4cbd1cbda60": "墙顶垂直位移",
    "f3ce2b7887f38766": "墙顶水平位移",
    "56b1962816279e81": "坑外水位",
    "445e6642a7038ba5": "墙身测斜",
    "18e06a7129c4b8d3": "支撑轴力",
    # —— 用户模板的三个「单段越限差」形态（2026-10-23）——
    "f0401152d6512491": "地表垂直位移",
    "f6cc92ccb93cb14f": "坑外水位",
    "19a55cf7a243a129": "墙顶水平位移",
    "0e6304b732ca5119": "墙身测斜",
}

# --------------------------------------------------------------------------- #
# 手算期望值（**独立于被测求值器**；过程见各 case 的 note）
# --------------------------------------------------------------------------- #
# resolver 的键 = 单元格名；公式所在格 = source 里的 anchor。
# 期望值全部按 Excel 语义手算，浮点边界已特意避开（见 note）。
#
# ⚠ **CEILING 的语义**：Excel 的 ``CEILING(x, 步长)`` 返回"**步长的倍数**"
#   （不是步数）⇒ 模板里 ``CEILING(excess, CorrectionStep)`` 直接就是修正量。
#   （``core/limit_judge.py`` 顶部文案把公式写成了 ``CEILING(...)*step``
#   ⇒ 那是**文案多乘了一次 step**，代码是对的、文案是错的；本模块按模板原式。）
_CASES: dict[str, list[dict]] = {
    # 生产·垂直位移：LET(lz,NA3,mf,OFFSET(MU3,0,5),noise,(RAND()*0.8-0.5)/1000,
    #   new,(lz+noise-mf)*1000,steps,IF(ABS(new)>9.6,CEILING((ABS(new)-9.6)/0.5,1),0),
    #   adj,-SIGN(new)*steps*0.5,ROUND(lz+noise+adj/1000,4))
    "24392b9353935233": [
        {"resolver": {"NA3": 10.0, "MZ3": 10.0}, "rand": 0.5,
         "value": 9.9999, "applied": False, "amount": 0.0,
         "note": "noise=(0.5*0.8-0.5)/1000=-0.0001；new=(10-0.0001-10)*1000=-0.1；"
                 "|new|<=9.6 ⇒ steps=0 ⇒ adj=0 ⇒ ROUND(9.9999,4)"},
        {"resolver": {"NA3": 10.0, "MZ3": 9.99}, "rand": 0.5,
         "value": 9.9994, "applied": True, "amount": -0.5,
         "note": "mf=9.99 ⇒ new=(10-0.0001-9.99)*1000=9.9>9.6 ⇒ "
                 "steps=CEILING(0.3/0.5,1)=1 ⇒ adj=-SIGN*1*0.5=-0.5 ⇒ "
                 "ROUND(10-0.0001-0.0005,4)=9.9994"},
    ],
    # 生产·水平位移：LET(lz,NA3,noise,(RAND()*(1.3--1.3)+-1.3),new,(lz+noise),
    #   steps,IF(ABS(new)>5,CEILING((ABS(new)-5)/0.5,1),0),adj,-SIGN(new)*steps*0.5,
    #   ROUND(lz+noise+adj,2))
    "063f55eff770e467": [
        {"resolver": {"NA3": 1.0}, "rand": 0.5,
         "value": 1.0, "applied": False, "amount": 0.0,
         "note": "noise=0.5*2.6-1.3=0 ⇒ new=1 ⇒ |new|<=5 ⇒ steps=0"},
        {"resolver": {"NA3": 4.0}, "rand": 1.0,
         "value": 4.8, "applied": True, "amount": -0.5,
         "note": "noise=2.6-1.3=1.3 ⇒ new=5.3>5 ⇒ steps=CEILING(0.3/0.5,1)=1 "
                 "⇒ adj=-0.5 ⇒ ROUND(4+1.3-0.5,2)=4.8"},
    ],
    # 生产·坑外水位：LET(lz,NA8,mf,IF(ISNUMBER(OFFSET(MU8,0,5)),OFFSET(MU8,0,5),NA8),
    #   noise_mm,RAND()*60-30,noise,noise_mm/1000,new,(lz+noise-mf)*1000,
    #   steps,IF(ABS(new)>800,CEILING((ABS(new)-800)/50,1),0),adj,-SIGN(new)*steps*50,
    #   ROUND(lz+noise+adj/1000,2))
    "ebc5b10eed90b27d": [
        {"resolver": {"NA8": 100.0, "MZ8": 100.0}, "rand": 0.5,
         "value": 100.0, "applied": False, "amount": 0.0,
         "note": "noise_mm=0 ⇒ new=0 ⇒ steps=0"},
        {"resolver": {"NA8": 101.0, "MZ8": 100.0}, "rand": 0.5,
         "value": 100.8, "applied": True, "amount": -200.0,
         "note": "new=(101-100)*1000=1000>800 ⇒ steps=CEILING(200/50,1)=4 "
                 "⇒ adj=-4*50=-200 ⇒ ROUND(101-0.2,2)=100.8"},
        {"resolver": {"NA8": 100.0}, "rand": 0.5,
         "value": 100.0, "applied": False, "amount": 0.0,
         "note": "⚠ 对照列（OFFSET(MU8,0,5)=MZ8）**为空** ⇒ ISNUMBER=False ⇒ "
                 "mf 退回 lz ⇒ dev=0 ⇒ 无修正（覆盖 ISNUMBER 兜底分支）"},
    ],
    # 标准·垂直位移（mm 单位族 · 代表=墙顶垂直位移）：
    #   NoiseMin_mm=-0.5 / NoiseMax_mm=0.3 / MaxDeviation_mm=19.6 /
    #   MaxDeviationNow_mm=2 / CorrectionStep_mm=0.5 / Unit_mm=1000
    "d18ac4cbd1cbda60": [
        {"resolver": {"L2": 10.0, "K2": 10.0}, "rand": 0.5,
         "value": 9.9999, "applied": False, "amount": 0.0,
         "note": "noise_mm=0.5*0.8-0.5=-0.1 ⇒ noise_m=-0.0001 ⇒ dev_mm=-0.1 ⇒ "
                 "excessNow=MAX(0,0.1-2)=0、excessCum=MAX(0,0.1-19.6)=0 ⇒ correction=0"},
        {"resolver": {"L2": 10.0, "K2": 9.98}, "rand": 0.5,
         "value": 9.9994, "applied": True, "amount": 0.5,
         "note": "dev_mm=(10-0.0001-9.98)*1000=19.9 ⇒ excessCum=0.3>excessNow=0 ⇒ "
                 "correction_mm=SIGN(dev)*CEILING(0.3,0.5)=1*0.5=0.5 ⇒ "
                 "ROUND(10-0.0001-0.0005,4)=9.9994"},
    ],
    # 标准·水平位移（flat 族 · 代表=墙顶水平位移）：NoiseMin=-1.3 / NoiseMax=1.3 /
    #   MaxDeviation=9.5 / MaxDeviationNow=5 / CorrectionStep=0.5
    "f3ce2b7887f38766": [
        {"resolver": {"L2": 5.0}, "rand": 0.5,
         "value": 5.0, "applied": False, "amount": 0.0,
         "note": "noise=0 ⇒ new=5 ⇒ excessNow=0、excessCum=MAX(0,5-9.5)=0 ⇒ correction=0"},
        {"resolver": {"L2": 10.0}, "rand": 0.5,
         "value": 9.5, "applied": True, "amount": 0.5,
         "note": "new=10 ⇒ excessCum=MAX(0,10-9.5)=0.5>excessNow=0 ⇒ "
                 "correction=SIGN(new)*CEILING(0.5,0.5)=1*0.5=0.5 ⇒ ROUND(10-0.5,2)=9.5"},
    ],
    # 标准·坑外水位（mm 单位族）：NoiseMin_mm=-30 / NoiseMax_mm=30 /
    #   MaxDeviation_mm=800 / MaxDeviationNow_mm=100 / CorrectionStep_mm=50
    "56b1962816279e81": [
        {"resolver": {"L2": 100.0, "K2": 100.0}, "rand": 0.5,
         "value": 100.0, "applied": False, "amount": 0.0,
         "note": "noise_mm=0.5*60-30=0 ⇒ dev_mm=0 ⇒ excess 均 0 ⇒ correction=0"},
        {"resolver": {"L2": 100.0}, "rand": 0.5,
         "value": 100.0, "applied": False, "amount": 0.0,
         "note": "⚠ 对照列（OFFSET(F2,0,5)=K2）**为空** ⇒ ISNUMBER=False ⇒ "
                 "mf 退回 lz ⇒ dev=0 ⇒ 无修正（覆盖 ISNUMBER 兜底分支）"},
    ],
    # 标准·墙身测斜（高斯累计）：raw/cum/dev/over/corr
    "445e6642a7038ba5": [
        {"resolver": {"I2": 0.0, "I3": 0.0, "I4": 1.0, "I5": 1.0, "I6": 1.0,
                      "I7": 1.0, "I8": 0.0, "I9": 1.0, "I10": 1.0, "I11": 0.0,
                      "I12": 0.0, "I13": 1.0, "I14": 0.0, "I15": 0.0, "I16": 1.0,
                      "I17": 5.0, "I18": 1.0, "B2": 0.0, "C2": 0.0, "P2": 10.0},
         "rand": 0.5,
         "value": -5.0, "applied": True, "amount": 5.0,
         "note": "I5=1 ⇒ raw=(1-I4)*高斯项 + I4*(I3+(I2-I3)*RAND())=0+0=0；"
                 "cum=P2+raw=10；dev=cum-C2=10；over=MAX(0,10-5)=5；"
                 "corr=SIGN(dev)*CEILING(5,1)=5 ⇒ value=raw-corr=-5"},
    ],
    # 标准·支撑轴力（最简线性）：OFFSET(F2,0,-2)+RAND()*(10--10)+-10
    "18e06a7129c4b8d3": [
        {"resolver": {"D2": 7.0}, "rand": 0.5,
         "value": 7.0, "applied": None, "amount": None,
         "note": "7+0.5*20-10=7；⚠ 该形态**没有修正变量** ⇒ 修正与否**不可判定**"
                 "（applied 必须是 null，**不得**写成 false）"},
    ],
    # —— 用户模板的三个「单段越限差」形态（2026-10-23 补登 · 手算）——
    # 用户模板·垂直位移（mm 单位族 · 单段越限差）：代表=地表垂直位移!F2
    #   LET(NoiseMin_mm,-1.6, NoiseMax_mm,0.5, MaxDeviation_mm,19.6,
    #       CorrectionStep_mm,0.5, Unit_mm,1000,
    #       lz,L2, mf,OFFSET(F2,0,5),
    #       noise_m,(RAND()*(0.5-(-1.6))+(-1.6))/1000,
    #       dev_mm,(lz+noise_m-mf)*1000,
    #       excess_mm,MAX(0,ABS(dev_mm)-19.6),          ← 单段（无 Now/Cum 二选一）
    #       correction_mm,SIGN(dev_mm)*CEILING(excess_mm,0.5),
    #       ROUND(lz+noise_m-correction_mm/1000,4))
    "f0401152d6512491": [
        {"resolver": {"L2": 10.0, "K2": 10.0}, "rand": 0.25,
         "value": 9.9989, "applied": False, "amount": 0.0,
         "note": "noise_mm=0.25*2.1-1.6=-1.075 ⇒ noise_m=-0.001075 ⇒ "
                 "dev_mm=(10-0.001075-10)*1000=-1.075 ⇒ "
                 "excess_mm=MAX(0,1.075-19.6)=0 ⇒ correction_mm=0 ⇒ "
                 "ROUND(9.998925,4)=9.9989（浮点边界已避开）"},
        {"resolver": {"L2": 10.0, "K2": 9.9}, "rand": 0.25,
         "value": 9.9194, "applied": True, "amount": 79.5,
         "note": "mf=OFFSET(F2,0,5)=K2=9.9 ⇒ dev_mm=(10-0.001075-9.9)*1000=98.925 ⇒ "
                 "excess_mm=98.925-19.6=79.325 ⇒ "
                 "correction_mm=SIGN(dev)*CEILING(79.325,0.5)=1*79.5=79.5 ⇒ "
                 "ROUND(10-0.001075-0.0795,4)=9.9194"},
    ],
    # 用户模板·坑外水位（mm 单位族 · mf 带兜底 · 单段越限差）：代表=坑外水位!F2
    #   LET(NoiseMin_mm,-30, NoiseMax_mm,30, MaxDeviation_mm=800,
    #       CorrectionStep_mm=50, Unit_mm=1000,
    #       lz,L2, mf,IF(ISNUMBER(OFFSET(F2,0,5)),OFFSET(F2,0,5),lz),
    #       noise_m,(RAND()*60-30)/1000,
    #       dev_mm,(lz+noise_m-mf)*1000,
    #       excess_mm,MAX(0,ABS(dev_mm)-800),
    #       correction_mm,SIGN(dev_mm)*CEILING(excess_mm,50),
    #       ROUND(lz+noise_m-correction_mm/1000,2))
    "f6cc92ccb93cb14f": [
        {"resolver": {"L2": 100.0, "K2": 100.0}, "rand": 0.5,
         "value": 100.0, "applied": False, "amount": 0.0,
         "note": "noise_mm=0.5*60-30=0 ⇒ dev_mm=0 ⇒ excess_mm=0 ⇒ correction_mm=0 ⇒ "
                 "ROUND(100,2)=100"},
        {"resolver": {"L2": 100.0, "K2": 99.0}, "rand": 0.5,
         "value": 99.8, "applied": True, "amount": 200.0,
         "note": "dev_mm=(100-99)*1000=1000 ⇒ excess_mm=1000-800=200 ⇒ "
                 "correction_mm=SIGN*CEILING(200,50)=200 ⇒ "
                 "ROUND(100-0.2,2)=99.8"},
        {"resolver": {"L2": 100.0}, "rand": 0.5,
         "value": 100.0, "applied": False, "amount": 0.0,
         "note": "⚠ 对照列（OFFSET(F2,0,5)=K2）**为空** ⇒ ISNUMBER=False ⇒ "
                 "mf 退回 lz ⇒ dev=0 ⇒ 无修正（覆盖 ISNUMBER 兜底分支）"},
    ],
    # 用户模板·水平位移（flat 族 · 单段越限差）：代表=墙顶水平位移!G2
    #   LET(NoiseMin,-1.3, NoiseMax,1.3, MaxDeviation=9.5, CorrectionStep=0.5,
    #       lz,L2, noise,RAND()*(1.3-(-1.3))+(-1.3),
    #       new,lz+noise,                       ← ⚠ 无 mf ⇒ 不减上期
    #       excess,MAX(0,ABS(new)-9.5),          ← 单段
    #       correction,SIGN(new)*CEILING(excess,0.5),
    #       ROUND(lz+noise-correction,2))
    "19a55cf7a243a129": [
        {"resolver": {"L2": 5.0}, "rand": 0.5,
         "value": 5.0, "applied": False, "amount": 0.0,
         "note": "noise=0.5*2.6-1.3=0 ⇒ new=5 ⇒ excess=MAX(0,5-9.5)=0 ⇒ correction=0"},
        {"resolver": {"L2": 10.0}, "rand": 0.5,
         "value": 9.5, "applied": True, "amount": 0.5,
         "note": "new=10 ⇒ excess=MAX(0,10-9.5)=0.5 ⇒ "
                 "correction=SIGN(new)*CEILING(0.5,0.5)=1*0.5=0.5 ⇒ ROUND(10-0.5,2)=9.5"},
    ],
    # 用户模板·墙身测斜（高斯裸式 · 无修正链）：代表=墙身测斜!H2
    #   IF($I$5=1,(1-$I$4)*(IF($I$6>=1,$I$9*$I$7*IF(AND($I$5>0,ISNUMBER(B2)),
    #       EXP(-((B2-$I$8)/$I$10)^2),0),0)+ …) + $I$4*($I$3+($I$2-$I$3)*RAND()),
    #       $I$3+($I$2-$I$3)*RAND())
    #   ⚠ 该形态**没有 LET** ⇒ 没有 cum/dev/over/corr 修正链 ⇒
    #   ⚠ **也正因如此，它是「负号 vs ^」优先级差异的活标本**：
    #   Excel/WPS：一元负号比 ^ 更紧 ⇒ EXP(-((B2-$I$8)/$I$10)^2) = EXP((-(x))^2) = EXP(+(x)^2)
    #   （本仓原实现算成 EXP(-(x^2)) ⇒ 差 500 倍量级 ⇒ 真机对拍抓到 ⇒ 已修优先级。）
    "0e6304b732ca5119": [
        {"resolver": {"B2": 1.0, "I2": 0.8, "I3": -1.53, "I4": 0.15, "I5": 1.0,
                      "I6": 1.0, "I7": 0.8, "I8": 12.0, "I9": 1.0, "I10": 6.0},
         "rand": 0.375,
         "value": 19.499976219822432, "applied": None, "amount": None,
         "note": "x=(B2-I8)/I10=(1-12)/6=-11/6 ⇒ Excel 语义 EXP((-x)^2)=EXP(121/36)"
                 "=28.82119664679769 ⇒ I9*I7*gauss=23.056957317438155 ⇒ "
                 "(1-I4)*=19.59841371982243；I4*(I3+(I2-I3)*RAND)=0.15*(-1.53+2.33*0.375)"
                 "=-0.0984375 ⇒ raw=19.499976219822432（与 WPS 实测逐位一致）。"
                 "⚠ 该形态**不暴露修正量** ⇒ applied/amount 必须是 null（不可判定）"},
    ],
}


def _collect() -> tuple[dict[str, dict], dict[str, int], dict[str, list[str]]]:
    """从真实模板抽取每种形态的代表公式。

    返回 ``(代表公式表, 每种形态的公式条数, 每种形态涉及的表)``。
    """
    import openpyxl

    found: dict[str, dict] = {}
    counts: dict[str, int] = {}
    sheets: dict[str, list[str]] = {}
    for label, path in TARGETS:
        if not os.path.exists(path):
            continue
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
                        sid = shape_id(shape_signature(v))
                        counts[sid] = counts.get(sid, 0) + 1
                        if ws.title not in sheets.setdefault(sid, []):
                            sheets[sid].append(ws.title)
                        if sid in found:
                            continue
                        found[sid] = {
                            "shape_id": sid,
                            "name": KNOWN_SHAPES.get(sid, "（未登记形态）"),
                            "formula": v,
                            "source": "%s!%s" % (ws.title, c.coordinate),
                            "source_label": label,
                        }
        finally:
            wb.close()
    # 代表元**按固定优先级**挑选（否则夹具里的期望值会随遍历顺序漂移）
    for sid, want in _PREFERRED_SHEET.items():
        item = found.get(sid)
        if item is None or not want:
            continue
        for label, path in TARGETS:
            if not os.path.exists(path):
                continue
            wb = openpyxl.load_workbook(path, read_only=True, data_only=False, keep_vba=True)
            try:
                if want not in wb.sheetnames:
                    continue
                ws = wb[want]
                picked = None
                for row in ws.iter_rows():
                    for c in row:
                        v = c.value
                        if not (isinstance(v, str) and v.startswith("=")):
                            continue
                        if "RAND(" not in v.upper():
                            continue
                        if shape_id(shape_signature(v)) != sid:
                            continue
                        picked = (v, "%s!%s" % (ws.title, c.coordinate), label)
                        break
                    if picked:
                        break
                if picked:
                    item["formula"], item["source"], item["source_label"] = picked
                    break
            finally:
                wb.close()
    return found, counts, sheets


def _build() -> dict:
    """组装夹具内容（形态元 + 计数 + 手算期望值）。"""
    found, counts, sheets = _collect()
    shapes = []
    for sid, name in KNOWN_SHAPES.items():
        item = found.get(sid)
        if item is None:
            raise SystemExit("形态 %s（%s）在真实模板里没找到 ⇒ 模板已变，"
                             "请重新核对并更新注册表" % (sid, name))
        item = dict(item)
        item["formula_count"] = counts.get(sid, 0)
        item["sheets"] = sheets.get(sid, [])
        item["cases"] = _CASES.get(sid, [])
        shapes.append(item)
    shapes.sort(key=lambda s: s["shape_id"])
    total = sum(s["formula_count"] for s in shapes)
    return {
        "note": "T2 阶段 1 A 层形态夹具 —— 由 tools/_gen_sampling_shapes.py 生成；"
                "公式为真实模板**逐字原文**，期望值为**手算**（见各 case 的 note）。"
                "覆盖 %d 条含 RAND 的公式（生产 12 + 标准 1386）。" % total,
        "total_formulas": total,
        "shapes": shapes,
    }


def main(argv=None) -> int:
    """生成（或 --check 比对）形态夹具。"""
    ap = argparse.ArgumentParser(description="生成 A 层形态夹具")
    ap.add_argument("--check", action="store_true", help="只比对，不写盘")
    args = ap.parse_args(argv)

    if not any(os.path.exists(p) for _label, p in TARGETS):
        print("  SKIP：真实模板不在场（data/ 是用户数据、不入库）—— 显式跳过，不是『通过』")
        return 2

    data = _build()
    text = json.dumps(data, ensure_ascii=False, indent=2, sort_keys=False) + "\n"

    if args.check:
        if not os.path.exists(FIXTURE):
            print("  FAIL：夹具不存在：%s" % FIXTURE)
            return 1
        with open(FIXTURE, encoding="utf-8") as fh:
            old = fh.read()
        if old != text:
            print("  FAIL：夹具与真实模板不一致（模板变了？）⇒ 重新生成并复核期望值")
            return 1
        print("  夹具与真实模板一致 ✓")
        return 0

    os.makedirs(os.path.dirname(FIXTURE), exist_ok=True)
    with Path(FIXTURE).open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    print("已写入 %s（%d 种形态）" % (FIXTURE, len(data["shapes"])))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
