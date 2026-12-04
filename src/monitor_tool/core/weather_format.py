# -*- coding: utf-8 -*-
"""天气行**文本格式**的软件侧复刻（A-29②③ 的底座，2026-11-07 §248 立项）。

真值源是厂商宏，不是我定的
--------------------------
规则逐条抄自模板宏的 ``WRITE_FIELD_CONFIG``（``xl/JDEData.bin`` 明文 JSA，
`data/fixtures/_测试基准/汇总表.xlsm` 现读，220,496 字符）：

    WEATHER v||UNKNOWN        TEMP     Math.round(min)+"°C~"+Math.round(max)+"°C"
    WIND    v.toFixed(1)+" km/h"        GUST 同 WIND
    PRECIP  v.toFixed(1)+" mm"          RAIN 同 PRECIP
    SNOW    (v/10).toFixed(1)+" cm"     SUNSHINE (v/3600).toFixed(1)+" h"
    SUNRISE / SUNSET / WIND_DIR  v||NA
    UV / AQI / PM25              v
    HUMIDITY v+"%"      PRESSURE v+" hPa"      VISIBILITY v+" km"      POP v+"%"
    ALERT     v||NONE

常量与表头名同源（`CONST` ⇄ `D.COL`）：NA=``N/A`` ‖ UNKNOWN=``未知`` ‖ NONE=``无``。
**逐条注意 null 分支带不带单位** —— 宏里两种都有：``(v!=null?v.toFixed(1):NA)+" km/h"``（缺数 ⇒ ``N/A km/h``）
与 ``(v!=null?(v/3600).toFixed(1)+" h":NA)``（缺数 ⇒ ``N/A``）。这不是风格差异，是**产物差异**：
照"统一加单位"写就会与宏不一致（等价闸会抓到，前提是先有闸）。

为什么 formatter 交出去的是**串**，而不是"已经算好的值"
------------------------------------------------------
宏的 `writeCell()` 只做 ``ctx.data[r][c] = value``——**没有**百分比换算。表里之所以存成 ``0.88``，
是 **COM 收到串 ``88%`` 之后 WPS 的输入解析**（§247/§248 现量：`湿度=0.88` ‖ `降水概率=0.99` ‖
`日出 '05:25'` 被解析成时间 ‖ `紫外线指数 '11'` 存成数 ``11``；不能解析的原样是串，如 ``N/A%``）。
⚠ 单元格上的 ``0%`` / ``h:mm`` 是**模板列自带的格式**，不是这一次写入产生的 —— §247 曾把它归因成
"写数时顺手打上"，§248 在同一份表里读到 `N/A`（串）也挂在 `h:mm`、`N/A%`（串）也挂在 `0%` ⇒
**该归因已否证并回写**。⇒ 软件侧必须交同一批串、让 WPS 做同一件事；要比格式得**两臂实测**，别拿串去预测。
⚠ 若在 Python 里先 ``/100`` 写成数值 ``0.88``：值对但**不会带上 ``0%``** ⇒ 用户看到 ``0.88`` 而不是 ``88%``，
不报错、程序也照样说成功，只有把文件读回来才看得见（陷阱 **A29** 同一族）。

刻意**不复刻**的两组（边界，不是遗漏）
--------------------------------------
* `SOURCE` / `SOURCE_DETAIL` / `LOG`（数据来源合成、⚠️ 标记、日志原文）：由宏的多源降级过程产生，
  软件接管取数后这三格**该由我们自己写**（写什么在 A-29② 落地时定），照抄宏的合成串反而是第二套语义。
* 数字的**指数窗口**：JS 的 ``Number→String`` 在极大/极小时走指数形式（``1e+21``），天气量级用不到，
  `js_number_to_string` 只处理定点形式，边界写在这里。
"""
from __future__ import annotations

import datetime
import math
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, TypeGuard

#: 空值 / 未知 / 无 三个占位（与宏 `CONST` 逐字同形，别在这里改"更好看的说法"）。
NA = "N/A"
UNKNOWN = "未知"
NONE = "无"

#: 字段键 ⇄ 默认表头名（宏 `D.COL` 那一份映射；用户可在 `_WeatherConfig` 里改表头名，
#: 所以**写侧要按表头实际名解析列**，这里只是默认值与测试用的可读键）。
HEADER_BY_KEY: dict[str, str] = {
    "WEATHER": "天气", "TEMP": "气温", "WIND": "风速", "GUST": "阵风",
    "PRECIP": "降水量", "RAIN": "降雨量", "SNOW": "降雪量", "SUNRISE": "日出",
    "SUNSET": "日落", "SUNSHINE": "日照时长", "UV": "紫外线指数", "AQI": "AQI",
    "PM25": "PM2.5", "HUMIDITY": "湿度", "PRESSURE": "气压", "VISIBILITY": "能见度",
    "WIND_DIR": "风向", "POP": "降水概率", "ALERT": "预警",
}

#: 宏里 `WRITE_FIELD_CONFIG` 的**写入顺序**（`writeRow` 按这个顺序逐格交给 `writeCell`）。
FIELD_ORDER: tuple[str, ...] = tuple(HEADER_BY_KEY)

#: 字段键 ⇄ 缓存条目里的属性名（多数是键名小写，两处例外写在这里，免得"猜一个"）。
DATA_KEY: dict[str, str] = {k: k.lower() for k in HEADER_BY_KEY}
DATA_KEY["WIND_DIR"] = "windDir"
DATA_KEY["PM25"] = "pm25"


def js_number_to_string(v: Any) -> str:
    """JS ``Number → String`` 的定点形式（天气量级内等价）。

    * 整数值 ⇒ **不带小数点**（``88`` 而不是 ``88.0``）—— 宏那边 ``998+" hPa"`` 走的就是这条；
    * 非整数 ⇒ 最短往返表示（Python ``repr`` 与 V8 的 shortest-round-trip 同侧）；
    * `bool` 在 JS 里是 ``true/false``，天气字段不会走到，这里先挡掉，免得 ``True`` 变成 ``"1"``。
    """
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    f = float(v)
    if math.isfinite(f) and f == math.floor(f) and abs(f) < 1e15:
        return str(int(f))
    return repr(f)


def js_round(v: Any) -> int:
    """JS ``Math.round`` = ``floor(x + 0.5)``，**不是** Python 的"四舍六入五成双"。

    差别只在 .5 那格：``Math.round(0.5)=1`` ‖ ``Math.round(1.5)=2`` ‖ ``Math.round(-0.5)=0``。
    现量两份夹具：``20.91→21``（四舍五入，**不是**截断）‖ ``26.05→26``。
    """
    return int(math.floor(float(v) + 0.5))


def js_to_fixed(v: Any, digits: int) -> str:
    """JS ``Number.prototype.toFixed(n)``：**按二进制真实值**舍入，平局远离零。

    为什么不能用 ``f"{v:.1f}"``：Python 对平局取偶，V8 取"远离零"。现量：
    ``8.85→"8.8"``（双真实值 ``8.8499999…``）‖ ``4.95→"5.0"``（双真实值 ``4.9500000…1776``）。
    这两例两侧同形，但 ``0.25`` 这类**可精确表示**的平局会分叉（V8 ``"0.3"`` ‖ Python ``"0.2"``）
    ⇒ 用 `Decimal(浮点)`（精确二进制展开）按 ``ROUND_HALF_UP`` 量化，才与 V8 同侧。
    """
    q = Decimal(1).scaleb(-digits)
    d = Decimal(float(v)).quantize(q, rounding=ROUND_HALF_UP)
    return f"{d:.{digits}f}"


def _num(v: Any) -> TypeGuard[Any]:
    """宏里的 ``v != null``：只挡 `None` 与空串；**0 是有效值**（``precip=0`` ⇒ ``0.0 mm``，不是 N/A）。

    返回型写成 `TypeGuard` 而不是 `bool` —— 调用点紧随其后的 ``float(v)`` 需要收窄，
    否则 mypy 会把 ``dict.get`` 出来的 ``Any | None`` 判成不合法实参（本轮 lint 真红过两次）。
    """
    return v is not None and not (isinstance(v, str) and v == "")


def format_field(key: str, data: dict[str, Any]) -> str:
    """按宏的一条 `fmt` 把缓存条目里的一个字段变成**要交给 COM 的串**。

    :raises KeyError: 不认识这个字段键 ⇒ 不写、不"猜一个格式"（本仓不许静默兜底）。
    """
    if key not in HEADER_BY_KEY:
        raise KeyError("不在 WRITE_FIELD_CONFIG 的 19 条里：%r" % (key,))
    v = data.get(DATA_KEY[key])
    if key == "WEATHER":
        return str(v) if v else UNKNOWN
    if key == "TEMP":
        lo, hi = data.get("tempMin"), data.get("tempMax")
        return f"{js_round(lo)}°C~{js_round(hi)}°C" if _num(lo) and _num(hi) else NA
    if key in ("WIND", "GUST"):
        return (js_to_fixed(v, 1) if _num(v) else NA) + " km/h"
    if key in ("PRECIP", "RAIN"):
        return (js_to_fixed(v, 1) if _num(v) else NA) + " mm"
    if key == "SNOW":
        return (js_to_fixed(float(v) / 10, 1) if _num(v) else NA) + " cm"
    if key in ("SUNRISE", "SUNSET", "WIND_DIR"):
        return str(v) if v else NA
    if key == "SUNSHINE":
        return (js_to_fixed(float(v) / 3600, 1) + " h") if _num(v) else NA
    if key in ("UV", "AQI", "PM25"):
        return js_number_to_string(v) if _num(v) else NA
    if key in ("HUMIDITY", "POP"):
        return (js_number_to_string(v) if _num(v) else NA) + "%"
    if key == "PRESSURE":
        return (js_number_to_string(v) if _num(v) else NA) + " hPa"
    if key == "VISIBILITY":
        return (js_number_to_string(v) if _num(v) else NA) + " km"
    if key == "ALERT":
        return str(v) if v else NONE
    raise KeyError("字段 %r 在表里但没有实现（漏抄）" % key)


def format_row(data: dict[str, Any]) -> dict[str, str]:
    """一条天气结果（宏缓存条目的 ``data`` 那层）⇒ ``{默认表头名: 要写的串}``，顺序 = 宏的写入顺序。"""
    return {HEADER_BY_KEY[k]: format_field(k, data) for k in FIELD_ORDER}


def expected_cell(our_text: str) -> tuple[Any, bool]:
    """串交给 COM 之后**表里应当存下**什么（等价闸的离线比较口径）+ 它是否属于"会被解析成非串"那类。

    ⚠ 只预测**值**、不预测 `number_format`：格式属于模板列，不在这次写入
    （§248 否证 §247 的归因：同一列里 `N/A` 串也挂在 `h:mm`、`N/A%` 串也挂在 `0%`）。
    要比格式必须两臂实测（宏写的 ⇄ 软件写的）；离线侧只能比值。
    """
    if our_text.endswith("%") and our_text != NA + "%":
        try:
            return float(our_text[:-1]) / 100.0, True
        except ValueError:
            pass
    if len(our_text) == 5 and ":" in our_text and all(c.isdigit() or c == ":" for c in our_text):
        hh, mm = our_text.split(":")
        return datetime.time(int(hh), int(mm)), True
    try:
        f = float(our_text)
    except ValueError:
        return our_text, False
    return (int(f) if f == int(f) else f), True
