# -*- coding: utf-8 -*-
"""天气**文本口径**的唯一实现：WMO 码表 ‖ 描述归一表 ‖ 风向 ‖ 保留表头。

为什么放在 `src`（2026-11-08 §274）
-----------------------------------
这些是**纯计算**（无网络、无 IO），却一直住在 `web/backend/app/weather_fetch.py` 里 ——
而那个模块的后半段要发 HTTP。§253 定的分层是「`src/**` 零网络出口，网络只在 web 层」，
所以纯计算半边应当回到 `src`，网络半边留在 web 并 import 这里。

⚠ **宏里另有一份**（`getWmoMap()` / `WEATHER_STANDARDIZATION`），不是重复实现而是**必须如此**：
宏要在 WPS 里独立跑。因此本模块的价值不是"消灭第二份"，而是：
1. 软件侧持有**可测试、可 import** 的真值；
2. `tools/_verify_weather_tables_sync.py` 把这两张表与宏**逐条对账** ——
   宏改了 Python 没跟上（或反之）⇒ 判红。没有那条判据，两份就只是"靠注释声称逐字一致"。
"""
from __future__ import annotations

import math
import re
from typing import Any

from monitor_tool.core.weather_format import js_round

#: WMO 天气码 ⇒ 中文（与宏 `getWmoMap()` **逐条对齐**，判据在对账脚本里）。
WMO_CN: dict[int, str] = {
    0: "晴", 1: "少云", 2: "多云", 3: "阴", 4: "烟", 5: "霾", 6: "浮尘", 7: "沙尘", 8: "尘暴", 9: "沙暴",
    10: "轻雾", 11: "碎片雾", 12: "浅雾", 45: "雾", 48: "雾凇",
    51: "毛毛雨", 53: "毛毛雨", 55: "毛毛雨", 56: "冻毛毛雨", 57: "强冻毛毛雨",
    61: "小雨", 63: "中雨", 65: "大雨", 66: "小冻雨", 67: "大冻雨",
    71: "小雪", 73: "中雪", 75: "大雪", 77: "霰",
    80: "阵雨", 81: "阵雨", 82: "强阵雨", 85: "阵雪", 86: "强阵雪",
    95: "雷暴", 96: "雷暴伴冰雹", 99: "强雷暴伴冰雹",
}

#: 描述归一表（与宏 `WEATHER_STANDARDIZATION` **逐条对齐**）。
#: ⚠ 表要**整份**抄：只抄"当前输入用得上"的项，会让「表里没有就原样」这条分支在不同输入下
#: 给出不同结果 —— 那是"看着一样、换个数就分叉"的经典形态。
DESC_STANDARD: dict[str, str] = {
    "强对流": "强对流", "龙卷风": "龙卷风", "极光": "极光", "晴": "晴", "少云": "少云", "多云": "多云", "阴": "阴",
    "小雨": "小雨", "中雨": "中雨", "大雨": "大雨", "暴雨": "暴雨", "大暴雨": "大暴雨", "特大暴雨": "特大暴雨",
    "阵雨": "阵雨", "雷阵雨": "雷阵雨", "短时强降水": "短时强降水",
    "小雪": "小雪", "中雪": "中雪", "大雪": "大雪", "暴雪": "暴雪", "雨夹雪": "雨夹雪", "冻雨": "冻雨",
    "霰": "霰", "冰雹": "冰雹", "轻雾": "轻雾", "雾": "雾", "霾": "霾", "浮尘": "浮尘", "扬沙": "扬沙",
    "沙尘": "沙尘", "沙尘暴": "沙尘暴", "大风": "大风", "雷暴": "雷暴", "毛毛雨": "小雨", "阵雪": "阵雪",
    "冻毛毛雨": "冻雨", "强冻毛毛雨": "冻雨", "小冻雨": "冻雨", "大冻雨": "冻雨",
    "冰粒": "霰", "米雪": "小雪", "强沙尘暴": "沙尘暴", "特强沙尘暴": "沙尘暴",
    "雷雨": "雷阵雨", "强雷暴": "雷暴", "弱雷暴": "雷暴", "雾凇": "雾凇",
    "未知": "未知", "无": "未知", "暂无": "未知",
}
#: ⚠ 上表**故意不含** `n/a`：宏查表前已 `toLowerCase()`，而宏表里写的是大写 `N/A`
#: ⇒ 那条在宏里是**死条目**；输入 `N/A` 时宏走「表里没有 ⇒ 返回小写原文」，得到 `n/a`。
#: 本模块若保留小写键就会命中并返回 `未知` ⇒ **两边产出不同**（软件接管后用户可见变化）。
#: 按本仓「等价优先」口径对齐宏：两边都不命中。（对账判据 `_verify_weather_tables_sync` 盯着。）

_DESC_BRACKETS = re.compile(r"\(.*?\)|（.*?）")
_DESC_WS = re.compile(r"\s+")

#: 八方位（`Math.round(norm/45) % 8` 的下标序）。
_WIND_DIRS = ("北风", "东北风", "东风", "东南风", "南风", "西南风", "西风", "西北风")

#: 免费端点**无论走哪个端点**都供不了的格 ⇒ 一律不产出（保留宏值）。
#: `能见度` 是等价闸第一跑量出来的扩项：宏那边由付费源供数，open-meteo 没有这项 ⇒
#: 产出就是把真值覆盖成 `N/A km`（用户可见退化）。
_ALWAYS_RETAINED = ("AQI", "PM2.5", "预警", "能见度")

#: 走 archive 时**额外**不产出的格（与 `能见度` 同一种退化）。
#: 上游事实 = `weather_upstream.DAILY_FORECAST_ONLY`（pop / uv 只有 forecast 供）。
#: ⚠ 往 `DAILY_FORECAST_ONLY` 加项时必须同步这里。
_ARCHIVE_RETAINED = ("降水概率", "紫外线指数")


def safe_num(v: Any) -> float | None:
    """宏 `safeNum`：null/空串 ⇒ None；转不成有限数 ⇒ None（**0 是有效值**）。"""
    if v is None or v == "":
        return None
    try:
        n = float(v)
    except (TypeError, ValueError):
        return None
    return n if math.isfinite(n) else None


def fmt_time(iso: Any) -> str:
    """宏 `fmtTime`：取 `T` 之后 5 个字符；不是串或没有 `T` ⇒ `N/A`。"""
    if not isinstance(iso, str) or not iso:
        return "N/A"
    i = iso.find("T")
    return iso[i + 1:i + 6] if i > -1 else "N/A"


def deg_to_wind_dir(deg: Any) -> str:
    """宏 `degToWindDir`：八方位，`Math.round(norm/45) % 8`。"""
    n = safe_num(deg)
    if n is None:
        return "N/A"
    norm = ((n % 360) + 360) % 360
    return _WIND_DIRS[js_round(norm / 45) % 8]


def standardize_desc(desc: Any) -> str:
    """宏 `standardizeWeatherDesc(wmoToCn(code))` 的后半：去括号 ⇒ 去空白 ⇒ 小写 ⇒ 查表 ⇒ 超 20 字截断。"""
    if not isinstance(desc, str) or not desc:
        return "未知"
    d = _DESC_WS.sub("", _DESC_BRACKETS.sub("", desc)).lower()
    if d in DESC_STANDARD:
        return DESC_STANDARD[d]
    return d[:20]


def wmo_to_cn(code: Any) -> str:
    """宏 `wmoToCn`：码表里没有 ⇒ `未知`（不猜一个天气）。"""
    n = safe_num(code)
    if n is None:
        return "未知"
    return WMO_CN.get(int(n), "未知")


def retained_headers(endpoint: str) -> tuple[str, ...]:
    """这个端点供不了 ⇒ **不产出**（保留宏值）的表头清单 —— 唯一真值源，用例也从这里取。

    为什么按端点分：archive 缺 pop/uv、forecast 有 ⇒ 同一条「免费端点供不了的保留宏值」原则
    在两个端点上落成的清单不同。收成一处是为了不让用例再抄第二份。
    """
    return _ALWAYS_RETAINED + _ARCHIVE_RETAINED if endpoint == "archive" else _ALWAYS_RETAINED
