# -*- coding: utf-8 -*-
"""天气上游的**纯计算半边**：URL 拼法 ‖ 日值取值 ‖ 端点选择 ‖ 结论判定 ‖ 缓存可用性。

为什么这一半在 `src/`、另一半不在（§253 现量定的分层）
------------------------------------------------------
`src/monitor_tool/**` 整层**零网络出口**（`urlopen` / `open_guarded` / `http.client` / `requests` 全无），
出口一律在 `web/backend/app/`（`netguard.py` 是单源）。⇒ 把"发请求"那半搬进 `src/` 就是拆这条不变量
（§250 试过，被可观测性与出口豁免两条守卫拦下，那两条是**在拦搬迁本身**，不是要我补登记）。
所以本模块只做**不发网络**的事；发请求的两处各自留在自己的层：
`tools/_verify_weather_upstream.py`（探针，非交付码）与将来的 `web/backend/app/weather_fetch.py`（生产）。
两边都从这里拼 URL ⇒ §242 钉的那条「URL 只有一处」仍然成立。

⚠ 本模块**不持坐标状态**（没有 `LAT/LON` 全局）：坐标一律显式传参。
§242 那条 `assert mod is up()` 自证防的是「坐标设进 A 对象、取数用 B 对象」；
把状态从共享模块里拿掉，这类错就没有藏身处了（探针仍自己持有它的默认坐标，生产自己读表里的站点）。
"""
from __future__ import annotations

import datetime
from typing import Any

#: 探针与真机套件**共用**的四个日值（§242 起这里是唯一真值源；`_WeatherCache` 里 OM 供数那四项）。
DAILY = "temperature_2m_max,precipitation_sum,wind_speed_10m_max,wind_gusts_10m_max"

#: 接管取数要的全量清单（§250 现量自宏的 `dailyVars`：14 项基础 + forecast 才有 pop/uv）。
#: 旧 `DAILY` 只有 4 项 ⇒ 它是按「套件要比的四个值」长的，不是按「接管要写的 19 格」长的。
DAILY_FULL = ("weather_code,temperature_2m_max,temperature_2m_min,precipitation_sum,"
              "relative_humidity_2m_mean,pressure_msl_mean,wind_direction_10m_dominant,"
              "wind_speed_10m_max,sunrise,sunset,sunshine_duration,wind_gusts_10m_max,"
              "rain_sum,snowfall_sum")
DAILY_FORECAST_ONLY = "precipitation_probability_max,uv_index_max"

#: 问厂商必须带的时区（§242 唯一真值源）。实测依据：同坐标同一天的 archive 日值，
#: 不带 timezone（按 GMT 聚合）是 precip=22.2 / wind=30.8 / gust=67.0 / tempMin=24.3，
#: 带 `Asia/Shanghai` 是 precip=10.5 / wind=25.9 / gust=58.3 / tempMin=24.6
#: —— **后者与宏写进缓存的那组逐字相同（5/5）** ⇒ 要比「同源」连这个参数也必须同源。
TZ = "Asia/Shanghai"

#: 宏缓存里标 OM 供数的字段 → open-meteo `daily` 的键（唯一一份）。
OM_FIELDS = {"tempMax": "temperature_2m_max", "wind": "wind_speed_10m_max",
             "gust": "wind_gusts_10m_max", "precip": "precipitation_sum"}

#: 合法出口主机（由调用方显式传给 `netguard.open_guarded(allow_hosts=…)`；本模块自己不发请求）。
HOSTS = ("api.open-meteo.com", "archive-api.open-meteo.com")


def build_url(name: str, *, lat: str, lon: str, start: str,
              end: str | None = None, daily: str | None = None) -> str:
    """**唯一**的 URL 拼法：端点、五个参数、`timezone` 都在这一处。

    以前这个形状有两份（探针一条不带 `timezone`、套件一条带）⇒ 两份会漂，而漂开之后
    「同源比对」就成了空话（时区不同 ⇒ 同一天四个日值全不同）。
    ⚠ 这里刻意**不**做 `encode_iri`：整条 URL 是 ASCII（坐标与日期都是数字），
      IRI→URI 转义是 `netguard` 出口内的责任（陷阱 A26），别在两处各转一次。
    """
    base = ("https://archive-api.open-meteo.com/v1/archive?" if name == "archive"
            else "https://api.open-meteo.com/v1/forecast?")
    vars_ = daily or DAILY
    if name == "forecast" and daily == DAILY_FULL:
        # 只有接管取全量时才补这两项（archive 不支持 ⇒ 与宏的 `if (!useArchive)` 分支同形，不自己发挥）
        vars_ = "%s,%s" % (DAILY_FULL, DAILY_FORECAST_ONLY)
    return ("%slatitude=%s&longitude=%s&daily=%s&start_date=%s&end_date=%s&timezone=%s"
            % (base, lat, lon, vars_, start, end or start, TZ))


def urls(lat: str, lon: str, start: str, end: str) -> list[tuple[str, str]]:
    """两个端点各一条（都走 `build_url` 那唯一一处；坐标由调用方给）。"""
    return [("forecast", build_url("forecast", lat=lat, lon=lon, start=start, end=end)),
            ("archive", build_url("archive", lat=lat, lon=lon, start=start, end=end))]


def daily_value(daily: dict, key: str, day: "datetime.date") -> object:
    """`daily` 是**按日期并列的数组** ⇒ 用 `time` 找出那天的下标再取值。

    实测：`daily` = `{"time": ["2026-08-09"], "temperature_2m_max": [29.0], …}`
    ⇒ 直接 `float(daily[key])` 会 TypeError；**下标取 0** 是另一种错（多日区间会拿错那天）。
    `time` 里找不到那一天 ⇒ `None`（调用方按「比不了」处理，**不猜**）。
    """
    times = (daily or {}).get("time") or []
    vals = (daily or {}).get(key)
    if not isinstance(times, list) or not isinstance(vals, list):
        return None
    try:
        i = times.index(day.isoformat())
    except ValueError:
        return None
    return vals[i] if i < len(vals) else None


def coords_from_key(key: str) -> "tuple[str, str] | None":
    """`_WeatherCache` 的键 `<lat>,<lon>|<日期>` ⇒ `(lat, lon)`；形态不对 ⇒ `None`（不猜）。

    为什么必须从**键**里取坐标：这份表用的是模板 JDE 配置里的站点坐标 `32.059796,118.627165`，
    与城市默认口径 `32.0605,118.7969` 差约 15 km ⇒ 同一天 `precipitation_sum` 实测 **10.5 vs 24.5**。
    拿另一站点的读数去比就是拿错尺子。
    """
    head = str(key or "").split("|", 1)[0]
    parts = head.split(",")
    if len(parts) != 2:
        return None
    lat, lon = parts[0].strip(), parts[1].strip()
    try:
        float(lat)
        float(lon)
    except ValueError:
        return None
    return lat, lon


def primary_for(start: str) -> str:
    """按宏的规则决定哪个端点是主判据（>7 天 ⇒ archive；否则 forecast）。

    单独成函数是为了能被自检直接验到（不必发请求）—— 这条一旦与宏漂开，
    探针就会**长期指错对象**（§178 就差点把 forecast 的正常行为报成上游故障）。
    """
    return ("archive" if (datetime.date.today()
                         - datetime.date.fromisoformat(start)).days > 7 else "forecast")


def classify(status: int, body: Any) -> tuple[str, str]:
    """**唯一判据**：200 且 `daily` 里**至少一个非 null 值**才算通。

    「有 daily 这个键」不等于「取到数」：archive 过载时会给 **daily 全 null** 的 200，
    宏拿到这种载荷照样落进 warn ⇒ 内容级判据会拒绝它。只看状态码 / 只截 200 字节都判不出来（§178 的假阴）。
    """
    if status != 200:
        return "DEGRADED", "HTTP %s（上游有响应但不可用）" % status
    if not isinstance(body, dict):
        return "DEGRADED", "200 但 body 不是 JSON ⇒ 无法证明取到数"
    daily = body.get("daily")
    if not isinstance(daily, dict):
        return "DEGRADED", "200 但 daily 缺失或不是对象 ⇒ 宏会走成 warn 分支"
    has_data = any(isinstance(v, list) and any(x is not None for x in v)
                   for k, v in daily.items() if k != "time")
    if not has_data:
        return "DEGRADED", "200 但 daily 的值全是 null ⇒ 宏会走成 warn 分支（内容级判据会拒绝它）"
    return "OK", "200 ‖ daily 键 %d 个 ‖ 非空序列 %d 个" % (
        len(daily), sum(1 for k, v in daily.items()
                        if k != "time" and isinstance(v, list) and any(x is not None for x in v)))


def entry_usability(entry: dict) -> tuple[bool, str]:
    """A-28 的语义内核：把**「没查过」**与**「查过但那次全是无数据」**分开。

    §241 三臂实测：`ENABLE_*` 关闭那一趟宏**照样往 `_WeatherCache` 写一条**（全字段无数据），
    之后恢复联网重跑**同一天** ⇒ 0 请求、天气栏仍 `N/A` ⇒ 那条失败结论把这一天永久堵死。
    ⇒ 判据只留**一条保守向规则**：`data.log` 必须恰为 `OK`。误判成「没查过」的代价是多发一次请求，
    误判成「查过」的代价就是 A-28 那个病 ⇒ 向「宁可重取」偏。
    ⚠ 刻意**不**再列一份「失败标记清单」去匹配：`无数据+NO_DATA` 本来就 ≠ `OK`，
    列了就是冗余守卫（变异实证 M3：删掉那份清单格子照样红 ⇒ 它从来不在承重位上）。
    """
    data = (entry or {}).get("data") or {}
    if not isinstance(data, dict):
        return False, "缓存条目的 data 不是对象 ⇒ 判不了（不猜成取到了）"
    log_text = str(data.get("log") or "").strip()
    if not log_text:
        return False, "没有 log 字段 ⇒ 判不了（不猜成取到了）"
    if log_text.upper() != "OK":
        return False, ("log=%r 不是 `OK` ⇒ 不许当「这一天已经查过」（保守向：宁可重取一次，"
                       "也不让一条说不清的条目占住这一天 —— 那正是 §241/A-28 的病根）"
                       % log_text[:48])
    return True, "log=OK ⇒ 可用"
