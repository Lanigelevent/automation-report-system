# -*- coding: utf-8 -*-
"""Excel/WPS **日期 ⇄ 序列号**的唯一换算点（纪元、上下界、四舍五入口径都只在这里）。

为什么要单独一个模块（2026-11-03 §186）
------------------------------------
本仓为「两套日期口径」付过两次学费：
  · 台账 **N12**：序列号上界在 `sampling_wiring` 与 `chart_rows` 各写一份（80000 / 60000）
    ⇒ 同一张表的日期在两条路径上结论相反；
  · 陷阱 **A29**：写 `datetime` 会被 WPS 按 UTC 存成「前一天 16:00」⇒ 回读偏一天，
    而写**整数序列号**从不偏（宏里 `[TZFIX-BATCH-V1]` 早写了这条）。
⇒ 纪元与上下界收进本模块，``date_serial`` / ``serial_date`` **成对**出现；
  `core/column_insert.py` 保留同名再导出（既有调用点与测试不用改 import 路径）。

⚠ 写盘时**一律写序列号**（``date_serial`` 的返回值），不要写 `datetime`：
  后者不报错、程序也照样说成功 ⇒ 只有把值读回来才看得见偏了一天（A29）。
"""
from __future__ import annotations

import datetime
from typing import Any

#: Excel/WPS 1900 日期系统的纪元（宏 ``_mfDateToSerial`` 用的同一个）。
_EPOCH = datetime.date(1899, 12, 30)

#: 「像日期」的序列号区间（与 `sampling_wiring` 的宏同源口径**共用**同一对常量）。
from monitor_tool.core.sampling_wiring import DATE_SERIAL_MAX, DATE_SERIAL_MIN  # noqa: E402


def date_serial(d: datetime.date) -> int:
    """日期 → Excel/WPS 序列号（与宏 ``_mfDateToSerial`` **同口径**）。

    宏的口径：``Math.round((Date.UTC(y, mo, da) - Date.UTC(1899, 11, 30)) / 86400000)``
    ⇒ 用的是**日期自身的 Y/M/D**（不涉时区换算）⇒ Python 侧就是普通日期差。

    ⚠ **必须写序列号、不能写 datetime**：写 raw datetime 会被 WPS 当成 UTC 存成
    「前一天 16:00」的序列号 ⇒ 回读日期全部偏移一天（第十六轮根因回归 · §185 又踩一次）。
    """
    if isinstance(d, datetime.datetime):
        d = d.date()
    if not isinstance(d, datetime.date):
        raise TypeError("date_serial 只接受 date/datetime，收到 %r" % (type(d),))
    return (d - _EPOCH).days


def serial_date(v: Any) -> datetime.date | None:
    """Excel/WPS 序列号或日期对象 → `date`（与 :func:`date_serial` **成对**的单源）。

    * `datetime` / `date` ⇒ 直接取日期部分（COM 读回的日期格常是 `datetime`）；
    * `int` / `float` ⇒ 按 1900 系统换算，**四舍五入**（真机实测：写 datetime 会留下
      「前一天 16:00」的半天偏移 ⇒ 不四舍五入就把前一天当成本期）；
    * 落在 ``DATE_SERIAL_MIN`` / ``DATE_SERIAL_MAX`` 之外 ⇒ `None`
      （与宏的「日期无效或超范围」同口径，绝不把普通编号当日期）。
    """
    if isinstance(v, datetime.datetime):
        return v.date()
    if isinstance(v, datetime.date):
        return v
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    if not (DATE_SERIAL_MIN < float(v) < DATE_SERIAL_MAX):
        return None
    return _EPOCH + datetime.timedelta(days=int(round(float(v))))
