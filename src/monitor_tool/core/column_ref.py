# -*- coding: utf-8 -*-
"""列号 ↔ 列字母换算的**单一事实源**（§128 · N2）。

为什么要有这个模块
------------------
「1-based 列号 → 列字母」在本仓原本有 **5 份**逐字相同的实现（``chart_rows`` /
``column_insert`` / ``module_autofill`` / ``sampling`` / ``sampling_plan``），
「列字母 → 1-based 列号」另有 **2 份**（``sampling`` / ``limit_judge``），
测试与探针侧再抄 **4 份** —— 同一语义九处实现。危害不是难看，而是：

* **改了口径不会一起红**：任何一处修了边界（比如 0 的处理、大写归一），其余八处
  静默保持旧行为 ⇒ 产物里出现「同一个列两种写法」；
* **抄件把真回归洗成绿**：测试抄生产判据 ⇒ 生产改错时测试**跟着一起错**
  （本仓已为此立过红线，见 ``tests/verify_b_layer_insert.py`` 顶部 §128 · N1）。

口径与约束
----------
* **零依赖**（只用内置运算）：``column_insert.py`` 的前提是「不依赖 openpyxl」
  （它要在无第三方库的环境里跑），本模块被它导入 ⇒ 必须同样零依赖。
* **与宏同口径**：宏侧 ``_mfColLetter`` 生成 A..Z / AA..ZZ / AAA..（26 进制、
  **没有第 0 列**），本模块按同一规则实现；边界值（26/27、52/53、702/703）与
  搬家前实现的**逐字节一致性**由
  ``tests/test_column_insert.py::test_col_letter_matches_legacy_on_boundaries``
  （以及 1..18278 全量、``col_index`` 互逆）钉死，变异实证见 §128 台账。
* ``col_letter`` 对 ``index < 1`` **抛 ``ValueError``**：这是九份抄件里最严的那份
  （``column_insert`` 原本就抛）。其余四处原先对 0/负数**静默返回 ``""``** ⇒ 造出
  ``ref="A1:3"`` 这类**非法单元格引用**（WPS/openpyxl 读回时按 dimension 裁剪，
  见 ``module_autofill._update_dimension`` 的踩坑记录）。逐点审计过调用方：
  ``module_autofill`` 的行列都从 ``enumerate(..., start=1)`` 来、``ncols`` 有
  ``max(..., default=1) or 1`` 兜底；``chart_rows`` 的列号来自 openpyxl 单元格
  （恒 ≥1）；``sampling*`` 的 ``cell_ref`` 由 ``target_column``（文档化 1-based）驱动
  ⇒ **没有可达路径传 0/负数**；真要传了，**当场报错**优于产出一张坏表。
* ``col_index`` **不做**大写归一、**不校验**非法字符 —— 逐字保持两份抄件的既有运算
  （``n = n*26 + ord(ch)-64``）。✅ 曾登记为台账 **N11** 的残余缺陷已在 §129 轮闭合，
  且**修在识别侧**：``limit_judge`` 的 ``_RE_REF`` / ``_RE_OFFSET`` / ``_RE_ISNUM_OFFSET``
  三支正则**统一不忽略大小写** ⇒ 小写引用（``offset($f$2,0,5)``）在解析阶段就失败
  （该表进「未覆盖」），**不会**再走到这里算出 ``ord('f')-64 = 38`` 这种错列号。
  刻意**不**在 ``col_index`` 里 ``upper()`` 归一（那是台账里的修法②：影响面覆盖全部
  调用方，且把「小写不判」悄悄变成「小写能判」）—— 这条口径由
  ``tests/test_limit_judge.py::test_n11_col_index_still_does_not_normalize_case``
  钉住：真要换修法，必须同时改判据与台账。
"""
from __future__ import annotations

__all__ = ["col_letter", "col_index"]


def col_letter(index: int) -> str:
    """1-based 列号 → Excel 列字母（``1``→``A``、``27``→``AA``、``703``→``AAB``）。

    :param index: 列号，**必须 ≥ 1**（Excel 没有第 0 列）。
    :raises ValueError: ``index < 1`` —— 静默返回 ``""`` 会造出非法单元格引用。
    """
    if index < 1:
        raise ValueError("列号必须 ≥ 1，收到 %r" % (index,))
    out = ""
    while index > 0:
        index, rem = divmod(index - 1, 26)
        out = chr(65 + rem) + out
    return out


def col_index(letters: str) -> int:
    """列字母 → 1-based 列号（``A``→1、``AA``→27）。

    ⚠ 与既有两份实现**逐字同口径**：不判大小写、不校验非法字符、空串返回 ``0``。
      小写引用**不该**走到这里 —— 识别侧已按台账 N11 收紧（见模块 docstring）。
    """
    n = 0
    for ch in letters:
        n = n * 26 + (ord(ch) - 64)
    return n
