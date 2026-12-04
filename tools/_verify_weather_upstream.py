# -*- coding: utf-8 -*-
"""天气上游可用性探针（§178 结 A-14 的②条）—— 把「上游不可用」变成一个**有名字、有凭据**的状态。

为什么必须有它（本轮实测换来的）
--------------------------------
`.2034` 首跑唯一那格红是 `E2E 多期规格(期数·间隔)` 超时 1800s，真因是
`archive-api.open-meteo.com` 过载返回 `503 The service is overloaded`：宏对「比 7 天更早」的日期
**必须**走 archive（模板 `xl/JDEData.bin` 里 `buildProvider_OpenMeteo` 的 `daysDiff < -7` 分支），
而真机夹具用的是 2026-08 的固定日期 ⇒ 必然走 archive。

那晚有两个代价本可以省掉：

1. **定性花了 70 分钟**，因为超时的套件当时**不留下子进程输出**（同一轮已修，见开发日志 §177 三·2）。
2. **恢复判据是我自己造的一时无用**：探针写在 `C:\temp` 里、没进仓、也没登记，
   而且 `r.read(200)` 只取了响应头一段——`"daily"` 在 JSON 更靠后的位置 ⇒
   上游明明已经 200 了，它连判 11 轮「未恢复」。**挡住发版的东西是仓外那台自制仪器**，
   而它在台账上长得像"第三方还没好"（§177 审查 PM 视角抽查 B 说的就是这个形态）。

⇒ 本探针进 `tools/`、登记进 `run_all_tests.py` 的 `_TOOLS_DECLARED`，判据写死两条：
   **HTTP 200** 且 **JSON 里 `daily` 真的非空**（整份 body 解析，不再按字节数截断）。

口径与出口
----------
* 出口走 `web/backend/app/netguard.py::open_guarded`（本仓 HTTP 出口的单源，AGENTS「安全」段）⇒
  主机白名单由调用方显式传入，**不新增裸 `urlopen`**（新守卫 `_verify_egress_single_source` 会数到它）。
* 三态退出码（铁律②：**没跑过**与**跑过但不可用**必须可区分）：
  `0 = UPSTREAM=OK`（两个端点都 200 且 daily 有值）‖ `3 = UPSTREAM=DEGRADED`（有响应但过载 / 缺数据）‖
  `2 = UPSTREAM=UNREACHABLE`（连不上 / DNS / 代理 ⇒ **环境问题，显式 SKIP**，绝不判成"通过"）。
* 探针**只读**：不改任何判据、不写盘（除 `--record` 时把读数落到 `logs/` 供发版留痕）。

用法
----
`py -3 tools/_verify_weather_upstream.py [--record] [--selftest] [--start 2026-08-09 --end 2026-08-15]`
默认日期 = 真机夹具那一段（比今天早 7 天以上 ⇒ 正是走 archive 的那一类）。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
from datetime import date, timedelta

_SRC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src")
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)

# §254：纯计算半在 `src/`（生产也要用同一份 URL 拼法）；本文件只留"发请求"的那半与 CLI。
from monitor_tool.core import weather_upstream as wu  # noqa: E402

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LAT, LON = "32.0605", "118.7969"          # 南京（模板里天气表的城市口径同源于 DEFAULT_WEATHER_CITY）
#: 探针与套件**共用**这一份日值清单（§242 起这里是唯一真值源）：四个日值正是宏写进
#: `_WeatherCache` 里、而 `verify_weather_live.py` ④ 要逐值对上的那四个（`OM_FIELDS` 的取值面）。
#: 以前这里是三个、套件里另有四个一份 ⇒ 两份探针问的不是同一组字段（§230 那族病）。
DAILY = wu.DAILY          # §254 委托（唯一真值源在 src/.../weather_upstream.py）

#: 问厂商必须带的时区 —— **§242 起这里是唯一真值源**（原来只在套件里有一份 `_TZ`，
#: 而探针自己那条 URL 压根没带这个参数 ⇒ 两份实现已经漂开）。
#: 实测依据（`logs/_tmp/_s181_tz_u8.txt`，2026-11-03）：同坐标同一天的 archive 日值，
#: 不带 timezone（默认按 GMT 聚合）是 precip=22.2 / wind=30.8 / gust=67.0 / tempMin=24.3，
#: 带 `Asia/Shanghai` 是 precip=10.5 / wind=25.9 / gust=58.3 / tempMin=24.6
#: —— **后者与宏写进缓存的那组逐字相同（5/5）** ⇒ 日界差 8 小时就是两组不同的数，
#:    要比"同源"就连这个参数也必须同源。权威仍是模板里的 JDE provider 配置。
TZ = wu.TZ          # §254 委托（唯一真值源在 src/.../weather_upstream.py）

#: 宏缓存里标着 OM 供数的字段 → open-meteo `daily` 的键（唯一一份；套件从这里取）。
OM_FIELDS = wu.OM_FIELDS          # §254 委托（唯一真值源在 src/.../weather_upstream.py）
HOSTS = wu.HOSTS          # §254 委托（唯一真值源在 src/.../weather_upstream.py）

_RC = {0: 0, 3: 3, 2: 2}                   # verdict -> exitCode（三态显式，别折叠成布尔）


def _open_guarded():
    """取本仓 HTTP 出口的单源函数（按文件路径载，避免为探针起整套后端依赖）。"""
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "_netguard_for_probe", os.path.join(_ROOT, "web", "backend", "app", "netguard.py"))
    if spec is None or spec.loader is None:
        raise RuntimeError("读不到 netguard.py ⇒ 出口单源不可用，探针**不降级成裸 urlopen**")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.open_guarded


def urls(start: str, end: str) -> list[tuple[str, str]]:
    """两个端点各一条（URL 拼法委托 src 那唯一一处；坐标用探针自己的默认值）。"""
    return wu.urls(LAT, LON, start, end)


def fetch_daily(day: "date", *, timeout: float = 25.0) -> "tuple[dict, str]":
    """按宏的端点选择规则取一次 `daily` 读数 ⇒ `(daily 字典, 端点名)`；取不到 ⇒ `({}, 名)`。

    坐标用模块级 `LAT/LON`（调用方可先用 `coords_from_key` 把这份表的站点坐标设进来）；
    出口一律 `netguard.open_guarded`（本仓 HTTP 出口单源，AGENTS「安全」段）。
    """
    name = primary_for(day.isoformat())
    url = wu.build_url(name, lat=LAT, lon=LON, start=day.isoformat())
    try:
        with _open_guarded()(url, timeout=timeout, allow_hosts=HOSTS) as r:
            body = json.loads(r.read().decode("utf-8", "replace"))
        return (body.get("daily") or {}) if isinstance(body, dict) else {}, name
    except Exception as exc:  # noqa: BLE001 - 取不到就是取不到，如实上报给调用方
        print("  ! 取 %s 的 daily 读数失败：%s: %s" % (name, type(exc).__name__, str(exc)[:90]))
        return {}, name


entry_usability = wu.entry_usability          # §254 委托
build_url = wu.build_url          # §254 委托
daily_value = wu.daily_value          # §254 委托
coords_from_key = wu.coords_from_key          # §254 委托
primary_for = wu.primary_for          # §254 委托
classify = wu.classify          # §254 委托


def probe(start: str, end: str) -> tuple[int, list[str]]:
    """打两个端点，返回 (退出码, 逐条读数)。网络层失败 ⇒ 2（UNREACHABLE），**不当通过**。

    ⚠ **按宏的实际选择规则分主副**（`buildProvider_OpenMeteo` 的 `daysDiff < -7` 分支）：
    日期比今天早 7 天以上 ⇒ **archive 才是那条路**（副的 forecast 只报告、不判死）；
    近 7 天内 ⇒ forecast 是主。为什么必须这样：收紧"daily 全 null 不算通"之后实测发现
    **forecast 对 2026-08 那批历史日期给的就是 200 + 全 null**（端点职责不同，不是上游故障）
    ⇒ 若两端点一律判死，本探针会**永久红**，那就成了另一种假信号。
    """
    open_guarded = _open_guarded()
    primary = primary_for(start)
    lines: list[str] = []
    code = 0
    for name, u in urls(start, end):
        role = "主" if name == primary else "副"
        try:
            with open_guarded(u, timeout=25.0, allow_hosts=HOSTS) as r:
                status, raw = r.status, r.read()
        except urllib.error.HTTPError as exc:      # 4xx/5xx 走到这里 = 上游过载那类
            status, raw = exc.code, exc.read() if hasattr(exc, "read") else b""
        except Exception as exc:                    # noqa: BLE001 - 连不上是环境问题
            lines.append("  %-8s(%s) UNREACHABLE ‖ %s"
                         % (name, role, "%s: %s" % (type(exc).__name__, str(exc)[:90])))
            if name == primary:
                code = max(code, _RC[2])
            continue
        try:
            body = json.loads(raw.decode("utf-8", "replace"))
        except Exception:                           # noqa: BLE001
            body = None
        verdict, why = classify(status, body)
        lines.append("  %-8s(%s) %-10s ‖ %s" % (name, role, verdict, why))
        if verdict != "OK" and name == primary:
            code = max(code, _RC[3])
    return code, lines


def run_selftest() -> int:
    """判别力：三种坏形状必须各判各的，不许出现"恒真"或把 DEGRADED 读成 OK。"""
    cases = [
        # ---- §254：委托生效 + 全量清单（默认路径必须逐字不变）----
        ("纯函数确实是 src 那一份对象（不是本地又留了一份实现）",
         ("OK", True),
         build_url is wu.build_url and daily_value is wu.daily_value
         and coords_from_key is wu.coords_from_key and primary_for is wu.primary_for
         and classify is wu.classify and entry_usability is wu.entry_usability),
        ("默认 URL 与分层前逐字相同（探针与真机套件比的就是这四个日值）",
         ("OK", True),
         build_url("archive", lat="1.5", lon="2.5", start="2026-08-09")
         == "https://archive-api.open-meteo.com/v1/archive?latitude=1.5&longitude=2.5"
         "&daily=%s&start_date=2026-08-09&end_date=2026-08-09&timezone=%s" % (DAILY, TZ)),
        ("全量清单 14 项；forecast 才追加 pop/uv，archive 不追加（与宏 !useArchive 同形）",
         ("OK", True),
         len(wu.DAILY_FULL.split(",")) == 14
         and (",%s&" % wu.DAILY_FORECAST_ONLY) in build_url(
             "forecast", lat="1.5", lon="2.5", start="2026-08-09", daily=wu.DAILY_FULL)
         and wu.DAILY_FORECAST_ONLY not in build_url(
             "archive", lat="1.5", lon="2.5", start="2026-08-09", daily=wu.DAILY_FULL)),
        ("200 + daily 有值 → OK", ("OK", True), classify(200, {"daily": {"time": ["2026-08-09"], "temperature_2m_max": [31.2]}})[0] == "OK"),
        ("200 + daily 全 null → DEGRADED", ("DEGRADED", True), classify(200, {"daily": {"time": ["x"], "precipitation_sum": [None]}})[0] == "DEGRADED"),
        ("200 + 无 daily 键 → DEGRADED", ("DEGRADED", True), classify(200, {"latitude": 1})[0] == "DEGRADED"),
        ("503 → DEGRADED（不是 UNREACHABLE）", ("DEGRADED", True), classify(503, None)[0] == "DEGRADED"),
        ("200 + 非 JSON → DEGRADED", ("DEGRADED", True), classify(200, "not-a-dict")[0] == "DEGRADED"),
        ("daily 排在 payload 末尾也算通（本轮 read(200) 那个假阴的形状，改成整份 JSON 解析）",
         ("OK", True),
         classify(200, json.loads('{"latitude":32.06,"daily":{"time":["2026-08-09"],'
                                  '"temperature_2m_max":[31.2]}}'))[0] == "OK"),
        ("daily 是空字典 → DEGRADED", ("DEGRADED", True), classify(200, {"daily": {}})[0] == "DEGRADED"),
        # 主副判据的选择规则必须与宏同源（漂开会长期指错对象）
        ("早 86 天 → 主判据必须是 archive", ("主", True),
         primary_for((date.today() - timedelta(days=86)).isoformat()) == "archive"),
        ("早 3 天 → 主判据必须是 forecast", ("主", True),
         primary_for((date.today() - timedelta(days=3)).isoformat()) == "forecast"),
        ("恰好 7 天（边界）→ 仍归 forecast（宏的规则是 < -7 才切 archive）", ("主", True),
         primary_for((date.today() - timedelta(days=7)).isoformat()) == "forecast"),
        # —— §242 单源新装的四组：URL / daily 数组下标 / 缓存键 / 失败条目 —— 
        ("URL 必须带 timezone（不带就是另一组数）", ("URL", True),
         "timezone=Asia/Shanghai" in build_url("archive", lat="1.5", lon="2.5", start="2026-08-09")),
        ("URL 端点按 primary_for 的规则分（archive 那条走 archive-api）", ("URL", True),
         "archive-api.open-meteo.com/v1/archive?" in build_url(
             "archive", lat="1.5", lon="2.5", start="2026-08-09")
         and "api.open-meteo.com/v1/forecast?" in build_url(
             "forecast", lat="1.5", lon="2.5", start="2026-08-09")),
        ("URL 形状唯一：缺 end 时 start=end（同日区间，宏问一天就只问一天）", ("URL", True),
         "start_date=2026-08-09&end_date=2026-08-09" in build_url(
             "forecast", lat="1.5", lon="2.5", start="2026-08-09")),
        ("daily 按 `time` 下标取那一天（正样本）", ("下标", True),
         daily_value({"time": ["2026-08-08", "2026-08-09"],
                      "temperature_2m_max": [30.0, 29.0]},
                     "temperature_2m_max", date(2026, 8, 9)) == 29.0),
        ("daily 那天不在 `time` 里 ⇒ None（取 [0] 的写法必须被抓到）", ("下标", True),
         daily_value({"time": ["2026-08-10"], "temperature_2m_max": [30.0]},
                     "temperature_2m_max", date(2026, 8, 9)) is None),
        ("daily 不是并列数组（`time` 是字符串）⇒ None（形状没核对过就不许判）", ("下标", True),
         daily_value({"time": "2026-08-09", "temperature_2m_max": [30.0]},
                     "temperature_2m_max", date(2026, 8, 9)) is None),
        ("缓存键 `<lat>,<lon>|日期` ⇒ 坐标取出来（同源比对的那把尺）", ("键", True),
         coords_from_key("32.059796,118.627165|2026-08-09") == ("32.059796", "118.627165")),
        # ⚠ 样本必须**真的走到 float 校验那一步**：`南京市浦口区|…` 只有一个逗号段，
        #   在 `len(parts) != 2` 就返回了 ⇒ 用它当样本，"去掉坐标数值校验"那个变异杀不掉
        #   （实测还顺带把整份自检炸成 IndexError ⇒ 红在异常上而不是这一格上，不算数）。
        ("缓存键两段都不是数字 ⇒ None（走数值校验那一步，不猜）", ("键", True),
         coords_from_key("南京,浦口|2026-08-09") is None),
        ("缓存键段数不对 / 空键 ⇒ None（不拿城市名当坐标）", ("键", True),
         coords_from_key("南京市浦口区|2026-08-09") is None and coords_from_key("") is None),
        ("log=OK 的条目算可用", ("可用性", True),
         entry_usability({"data": {"log": "OK", "tempMax": 29}})[0] is True),
        ("§241 那条「全字段无数据」的条目**不算查过**（A-28 的病根）", ("可用性", True),
         entry_usability({"data": {"log": "SYSTEM:weather:无数据+NO_DATA; "
                                        "SYSTEM:tempMin:无数据+NO_DATA"}})[0] is False),
        ("log=日期无效或超范围 ⇒ 也不算查过", ("可用性", True),
         entry_usability({"data": {"log": "日期无效或超范围"}})[0] is False),
        ("没有 log 字段 ⇒ 判不了，按不可用（不许读成「取到了」）", ("可用性", True),
         entry_usability({"data": {"tempMax": 29}})[0] is False
         and entry_usability({})[0] is False),
    ]
    bad = 0
    for name, _want, got in cases:
        print("  %s %s" % ("PASS" if got else "FAIL", name))
        bad += 0 if got else 1
    print("----- selftest：%d/%d 格符合预期 -----" % (len(cases) - bad, len(cases)))
    return 1 if bad else 0


def main() -> int:
    ap = argparse.ArgumentParser(description="天气上游可用性探针（open-meteo forecast / archive）")
    ap.add_argument("--start", default=None, help="起始日期 YYYY-MM-DD（缺省 = 今天-86 天，走 archive 那一类）")
    ap.add_argument("--end", default=None, help="结束日期 YYYY-MM-DD（缺省 = 起始+6 天）")
    ap.add_argument("--record", action="store_true", help="把读数追加到 logs/weather_upstream_probe.log 供发版留痕")
    ap.add_argument("--selftest", action="store_true", help="判别力自检（纯内存，不发请求）")
    args = ap.parse_args()
    if args.selftest:
        return run_selftest()

    start = args.start or (date.today() - timedelta(days=86)).isoformat()
    end = args.end or (date.fromisoformat(start) + timedelta(days=6)).isoformat()
    print("===== _verify_weather_upstream（%s → %s，比今天早 %d 天 ⇒ 宏必走 archive）====="
          % (start, end, (date.today() - date.fromisoformat(start)).days))
    code, lines = probe(start, end)
    for ln in lines:
        print(ln)
    verdict = {0: "OK", 3: "DEGRADED", 2: "UNREACHABLE"}[code]
    print("UPSTREAM=%s rc=%d" % (verdict, code))
    if verdict != "OK":
        print("  ⇒ 这不是判据缺陷：**别放宽**，等恢复后复跑（口径见 docs/TODO.md A-11 与开发日志 §176 三）。")
    if args.record:
        p = os.path.join(_ROOT, "logs", "weather_upstream_probe.log")
        with open(p, "a", encoding="utf-8") as fh:
            fh.write("%s UPSTREAM=%s %s\n" % (date.today().isoformat(), verdict, " | ".join(lines)))
    return code


if __name__ == "__main__":
    try:
        for _st in (sys.stdout, sys.stderr):
            getattr(_st, "reconfigure", lambda **_k: None)(errors="replace")
    except Exception:  # noqa: BLE001
        pass
    raise SystemExit(main())
