# -*- coding: utf-8 -*-
"""软件侧天气取数（A-29② 的生产出口，§257 立项）。

为什么它在 `web/backend/app/` 而不在 `src/`（§253 现量定的分层）
----------------------------------------------------------------
`src/monitor_tool/**` 整层**零网络出口**，出口一律走 `netguard.open_guarded`（AGENTS「安全」段）。
所以「发请求」这半留在 web 层，与自动更新同侧；`src/` 只放纯计算
（`core/weather_upstream.py` 拼 URL / 取日值，`core/weather_format.py` 出串，`core/weather_takeover.py` 写格）。
运行路径通过**注入回调**拿到结果（先例：`weather_align.apply_after_macro(refresh=…, say=…, log=…)`），
因此 `src/` 仍不认识网络。

换算规则逐条抄自厂商宏（`xl/JDEData.bin` 明文 JSA），不是自己发明
------------------------------------------------------------------
* `safeNum`：null/undefined/空串 ⇒ null；`Number(v)` 非有限 ⇒ null。
* `mpsToKmh`：`parseFloat((mps * 3.6).toFixed(1))` —— 宏那条路**请求带 `wind_speed_unit=ms`** 再乘 3.6。
  ⚠ **我们这条路不乘**：单源 `build_url` 不发 `wind_speed_unit` ⇒ 厂商按默认给 **km/h**，
  再乘一次就是 3.6 倍误差（§260 真机两臂对照实测：宏存 `12.9`、软件算出 `46.4`）。
  两件事必须同侧 —— 契约用例 `test_wind_unit_assumption_is_pinned` 钉住，改一头就红。
* `fmtTime`：取 ISO 串里 `T` 之后的 5 个字符（`HH:MM`）；不是串或没有 `T` ⇒ `N/A`。
* `degToWindDir`：八方位，`Math.round(norm/45) % 8`，`norm = ((deg % 360) + 360) % 360`。
* `weather`：`standardizeWeatherDesc(wmoToCn(code))` —— 先 WMO 码表，再**去掉括号内容 + 去掉空白 + 转小写**，
  查归一表（如「毛毛雨」⇒「小雨」、「冻毛毛雨」⇒「冻雨」），表里没有就原样（超过 20 字截断）。
* `visibility` 宏写死 `null`；`pop` / `uv` **只有 forecast 有**（archive ⇒ null）；
  `aqi` / `pm25` / `alert` 这个 provider **根本不产**（它们来自彩云/和风付费 key）。

⚠ 字段边界是维护者拍板的（§251）：接管**只写免费端点真取到的格**，`AQI` ‖ `PM2.5` ‖ `预警`
**保留宏写的值**（本模块压根不产出这三个键 ⇒ `format_row` 也就不会写它们）。
"""
from __future__ import annotations

import json
import os
from datetime import date
from typing import Any

from monitor_tool.core import weather_upstream as wu
from monitor_tool.core.weather_format import format_row
from monitor_tool.core.weather_sync import SOFTWARE_OK_NOTE
from monitor_tool.core.weather_text import (
    deg_to_wind_dir,
    fmt_time,
    retained_headers,
    safe_num,
    standardize_desc,
    wmo_to_cn,
)

from .netguard import open_guarded


def entry_from_daily(daily: dict, day: date, *, use_archive: bool) -> dict[str, Any]:
    """把 open-meteo 的 `daily` 变成宏缓存条目同形的 `data`（字段名与换算都对齐宏）。

    ⚠ **风速/阵风不乘 3.6**：宏那条路请求带 `wind_speed_unit=ms` 再 `×3.6`；我们这条路的 URL
    （单源 `core/weather_upstream.build_url`）**不发**该参数 ⇒ 厂商按默认给 **km/h**，
    两边各自算出同一个 km/h 数（§260 真机两臂对照实测：宏存 `12.9`、我们上游也是 `12.9`）。
    若哪天给 URL 补上 `wind_speed_unit=ms`，这里必须改回 `×3.6` —— 契约用例 `test_wind_unit_assumption_is_pinned` 钉住两处。

    ⚠ 不产 `aqi` / `pm25` / `alert` / `visibility`：前三个来自付费 key（拍板保留宏值），
    最后一个宏自己写死 null ⇒ 一并留 None，`format_row` 会把它写成 `N/A`（与宏同形）。
    """
    def g(key: str) -> Any:
        return wu.daily_value(daily, key, day)

    return {
        "weather": standardize_desc(wmo_to_cn(g("weather_code"))),
        "tempMin": safe_num(g("temperature_2m_min")),
        "tempMax": safe_num(g("temperature_2m_max")),
        "wind": safe_num(g("wind_speed_10m_max")),
        "gust": safe_num(g("wind_gusts_10m_max")),
        "precip": safe_num(g("precipitation_sum")),
        "rain": safe_num(g("rain_sum")),
        "snow": safe_num(g("snowfall_sum")),
        "sunrise": fmt_time(g("sunrise")),
        "sunset": fmt_time(g("sunset")),
        "sunshine": safe_num(g("sunshine_duration")),
        "humidity": safe_num(g("relative_humidity_2m_mean")),
        "pressure": safe_num(g("pressure_msl_mean")),
        "visibility": None,
        "windDir": deg_to_wind_dir(g("wind_direction_10m_dominant")),
        "pop": None if use_archive else safe_num(g("precipitation_probability_max")),
        "uv": None if use_archive else safe_num(g("uv_index_max")),
    }


def fetch_weather_texts(day: date, lat: str, lon: str, *,
                        timeout: float = 25.0) -> tuple[dict[str, str], str]:
    """取这一天的天气并产出**要交给 COM 的串**（含「日志」格的成功结论）。

    :return: ``({表头: 串}, 说明)``；取不到 ⇒ ``({}, 原因)`` —— **绝不返回半份真值**，
        也绝不拿上一期的旧值冒充本期（A-28 / §97 那族的病根）。
    """
    name = wu.primary_for(day.isoformat())
    url = wu.build_url(name, lat=lat, lon=lon, start=day.isoformat(), daily=wu.DAILY_FULL)
    try:
        with open_guarded(url, timeout=timeout, allow_hosts=wu.HOSTS) as resp:
            status = resp.status
            body = json.loads(resp.read().decode("utf-8", "replace"))
    except Exception as exc:  # noqa: BLE001 - 取不到就是取不到，如实回报给调用方
        return {}, "取数失败（%s）：%s: %s" % (name, type(exc).__name__, str(exc)[:120])
    verdict, why = wu.classify(status, body if isinstance(body, dict) else None)
    if verdict != "OK":
        return {}, "上游不可用（%s）：%s" % (name, why)
    entry = entry_from_daily(body.get("daily") or {}, day, use_archive=(name == "archive"))
    texts = format_row(entry)
    kept = retained_headers(name)
    for header in kept:
        texts.pop(header, None)
    texts["日志"] = SOFTWARE_OK_NOTE          # ← 不写这一格，下游回写判据会拒收整行（§251/§256）
    texts["数据来源"] = "OM(软件接管:%s)" % name
    texts["数据来源详情"] = "software:OM(%s); 保留宏值:%s" % (
        ",".join(k for k in ("tempMin", "tempMax", "wind", "gust", "precip", "rain", "snow",
                             "sunrise", "sunset", "sunshine", "humidity", "pressure", "windDir")
                 if entry.get(k) is not None),
        ",".join(kept))
    return texts, "软件接管取到 %d 格（%s，日志=%s）" % (len(texts), name, SOFTWARE_OK_NOTE)


#: 运行期开关（默认关 —— 维护者 §251 拍板：等价闸与真机复验落地前不默认接管）。
#: 先例 = `MONITOR_RANDOM_BACKEND`（src 侧同形态的运行期环境变量）。
TAKEOVER_ENV = "MONITOR_WEATHER_TAKEOVER"


def coords_from_template(template_path: str) -> tuple[str, str] | None:
    """从这份模板自己的 `_WeatherCache` 键里取站点坐标（`<lat>,<lon>|<日期>`）。

    ⚠ **不用城市默认坐标**：§242 实测两者差约 15 km，同一天 `precipitation_sum` 是 10.5 vs 24.5
    ⇒ 拿另一站点的读数写进这张表就是写错数。读不到 ⇒ None（调用方据此如实说「不接管」，不猜）。
    """
    # 【§300 B1】惰性导入：openpyxl 只在这里用，顶层导入会让**启动路径**无条件付
    # 307ms（实测 importtime `app.weather_fetch` cumulative 306979us）。
    # ⚠ 必须放在 try **之外**：若放进 try，openpyxl 缺失会被下面的 except 吞成
    # 「读不到坐标 ⇒ 静默不接管」——把环境缺陷伪装成正常降级（禁静默假绿）。
    # ADR-3-lazy: openpyxl 只在取坐标时用，顶层导入让启动无条件付 307ms（§300 B1）。
    from openpyxl import load_workbook

    try:
        wb = load_workbook(template_path, read_only=True, data_only=True)
        try:
            if "_WeatherCache" not in wb.sheetnames:
                return None
            for row in wb["_WeatherCache"].iter_rows(min_row=2, values_only=True):
                if row and row[0]:
                    got = wu.coords_from_key(str(row[0]))
                    if got:
                        return got
        finally:
            wb.close()
    except Exception:  # noqa: BLE001 - 读不到就是读不到，不猜坐标
        return None
    return None


def maybe_fetcher(template_path: str):
    """按运行期开关给出注入回调；**默认开**（§264 起），`MONITOR_WEATHER_TAKEOVER=0` 可关。

    关掉 ⇒ None（run_single 整段不执行，保持宏的取数结果）；开着但坐标读不到 ⇒ 恒返回空结果 + 原因的回调
    （而不是 None）—— 运行日志会留下「为什么没接管」，不静默像没开一样。
    """
    if (os.environ.get(TAKEOVER_ENV, "1") or "").strip().lower() not in ("1", "true", "on", "yes"):
        return None
    coords = coords_from_template(template_path)
    if coords is None:
        def _no_coords(day):
            return {}, "开关已开但这份模板的 _WeatherCache 里读不到站点坐标 ⇒ 不接管（不拿城市默认坐标冒充本站）"
        return _no_coords
    lat, lon = coords

    def _fetch(day):
        return fetch_weather_texts(day, lat, lon)

    return _fetch
