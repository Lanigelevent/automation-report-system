# -*- coding: utf-8 -*-
r"""天气**取数本身**的真机套件（2026-11-03 · §181 · TODO A-11 的「断言归位」）。

为什么要有这个套件（病根写在原地）
--------------------------------
`.2034` 那一晚真机批次唯一那格红是 `E2E 多期规格(期数·间隔)` **超时 1800s**，真因是
天气厂商 `archive-api.open-meteo.com` 过载（`503 The service is overloaded`）：

  · 宏对「比今天早 7 天以上」的日期**必须**走 archive（模板 `xl/JDEData.bin` 里
    `buildProvider_OpenMeteo` 的 `daysDiff < -7` 分支），而真机夹具的日期钉在 2026-08
    ⇒ **必然**走它；
  · `verify_rounds_spec.py` 的判据里有一条 `outcome != "ok"` ⇒ 天气取不到 ⇒ `outcome=warn`
    ⇒ 那条**多期规格**套件判红。它判的是「期数与间隔」，红的原因却在第三方；
  · 宏侧 `macro_timeout=1200s`（`src/monitor_tool/wps/com_guard.py`）远小于该套件预算
    1800s ⇒ 上游一抖就吃满超时，还把取证时间一起烧掉（那一晚约 70 分钟 + 一整批重跑）。

⇒ 拍板口径（2026-11-03 维护者，选项式）：**断言归位** —— 天气内容的断言搬到本套件；
  上游不可用时本套件**显式 SKIPPED 并留四要素凭据**（不得被读成「验过」）；
  多期规格不再被第三方绑架；**判据一格不放宽**（只是把「红」和「这台机器此刻判不了」分开）。

本套件判什么（全是**内容级**，不看状态码）
------------------------------------------
  ① **运行前**先用 `tools/_verify_weather_upstream.py` 的同一份判据探上游：主判据端点按宏的
     规则在 archive / forecast 之间选，**坐标从这份表自己的缓存键里读**（实测模板用的是
     `32.059796,118.627165`，与探针默认那对差约 15 km ⇒ 拿错坐标问就是拿错尺子）。
     不通 ⇒ 整批 SKIPPED（rc=2 + `SKIP_CREDENTIAL:` 凭据行），**一次 WPS 都不起**
     —— 这一条就把那晚 1800s 的代价归零；
  ② 上游通 ⇒ 给「天气查询」B2 写死目标日期（默认 = 表上最后一个日期表头 + 间隔 ⇒ 落在
     archive 窗口，正是厂商过载时受害的那条路），然后**只驱动宏自己的天气步**
     `MF_RefreshWeather`（与 `verify_weather_log_verdict.py` 同一条生产路径），读回：
     「日志」列必须 `OK`、「日期」必须**就是我们指定的那一天**、气温/风速/降水量必须非空可解析。
     ⚠ 早前这里跑的是 `run_core(rounds=1)`，实测那会走成**单趟** ⇒ 追加的是「今天」而宏的
     天气步取的是「末日期+1」⇒ 两个日期分家，判据②会红在**与天气无关**的事上。
     「日期是指定的那天」才是防「静默沿用上一期」的第一道（§97 那类病：报告写着上一期天气）；
  ③ **表 ↔ 缓存逐值一致**：「天气查询」行的气温区间 / 风速 / 阵风 / 降水量必须与
     `_WeatherCache` 里**同一天气键**那条 JSON 的 `tempMin/tempMax/wind/gust/precip` 逐一对上
     ——面板上写的数和宏拿到的数不能是两套（本仓反复出事的正是这种「两处各写一份」）；
  ④ **缓存 ↔ 上游逐值一致**（仅对**本轮新写入**的缓存条目、且该字段的 `sources` 标着 `OM` 才判）：
     `tempMax / wind / gust / precip` 四个日值必须等于我们自己按**同坐标 + 同时区**探到的读数。
     ⚠ 两条"必须同源"都是实测换来的：坐标取缓存键里那对（差约 15 km ⇒ 日降水 10.5 vs 22.2），
       时区必须带 `Asia/Shanghai`（GMT 日界平移 8 小时 ⇒ 四个数全不一样；§242 起该参数与URL 拼法都在单源模块 `tools/_verify_weather_upstream.py` 里，本套件不再自己拼）。
     ⚠ 判据按 `sources` **分派**：多数格实际由 彩云(付)/和风(商) 供数，拿 OM 的数去比那些字段
     就是**拿错了尺子**（会假红）；本轮没新写缓存（命中未过期的旧条目）⇒ ④ 如实打印「不适用」，
     但 ②③ 照判 —— 不是"跳过整条"。

跑法
----
    py -3 tests/verify_weather_live.py --selftest     # 纯 CPU，判据判别力自检
    py -3 tests/verify_weather_live.py                # 真机（独占 WPS；约 1~2 分钟）
    py -3 tests/verify_weather_live.py --interval 1        # 目标日期 = 末日期表头 + 1 天
    py -3 tests/run_all_tests.py --only-scripts=verify_weather_live.py --with-e2e   # 经主入口

退出码：`0` = 判据全过；`1` = 判红；`2` = 本轮**判不了**（上游不通 / 起不来 WPS / 夹具缺天气表），
**并**打一行 `SKIP_CREDENTIAL: 原因=…；责任人=…；补跑=…；复核=…` ⇒ 主入口据此判 **SKIPPED**
（三态；"没凭据的 rc=2 照旧红"由 `tests/test_inline_skip_credential.py` 钉住）。
"""
from __future__ import annotations

try:  # 控制台编码兜底（中文 Windows 默认 cp936，打印 ⇒/✗ 会 UnicodeEncodeError）
    import sys as _sys
    for _st in (_sys.stdout, _sys.stderr):
        getattr(_st, "reconfigure", lambda **_k: None)(errors="replace")
except Exception:  # noqa: BLE001 - 启动期兜底，失败不影响脚本本身
    pass

import datetime
import importlib.util
import json
import os
import re
import sys
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for _p in (_ROOT, os.path.join(_ROOT, "src"), _HERE, os.path.join(_ROOT, "tools")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from _daily_links import link_compatible  # noqa: E402
from _skip_declared import format_skip_credential  # noqa: E402

#: 缓存表（宏写的天气查询结果缓存，B 列是 JSON 文本）
_CACHE_SHEET = "_WeatherCache"
_MACRO = "一键合并执行"

#: 候选模板对（汇总表必须有「天气查询」+ `_WeatherCache` 才判得动天气）。
#: ⚠ 与 `verify_rounds_spec.py` 同一优先级：用户生产对 → 仓内 UAT 生产对；
#:   仓库兜底对**不在列**（它没有天气表，用它判天气是拿空表判产品）。
_PAIR_CANDIDATES = [
    ("用户生产对",
     os.path.join(os.path.expanduser("~"), "Desktop", "缓冲区附属三号出入口",
                  "一区二段缓冲区附属三号出入口汇总表.xlsm"),
     os.path.join(os.path.expanduser("~"), "Desktop", "缓冲区附属三号出入口",
                  "一区二段缓冲区附属三号出入口监测日报表.xlsm")),
    ("仓内UAT生产对",
     os.path.join(_ROOT, "data", "_uat_user", "汇总表.xlsm"),
     os.path.join(_ROOT, "data", "_uat_user", "日报表.xlsm")),
]

#: 四要素里「谁补跑 / 何时复核」两格在本仓只有一个口径（与 §104 的 `WPS_COM_ENV_SKIP_MSG`
#: 同构）：写在常量上而不是散进每条 skip ⇒ 改一处即全变。
_WHO = "A-11 天气断言归位的引入者（工程侧）"
_WHEN = "每轮发版 Go/No-Go 核对 SKIPPED 数与 docs/TODO.md A-11"


def log(msg: str) -> None:
    print(msg, flush=True)


def skip_with_credential(reason: str, compensation: str, *, detail: str = "") -> int:
    """把「本轮判不了」变成**有名字、有凭据**的出口（铁律②：显式 SKIP，不当通过）。

    ⚠ 光打印"跳过了"不够：主入口认的是**以 `SKIP_CREDENTIAL:` 开头的独立一行** +
      四要素齐且非空，判定单源在 `tests/_skip_declared.py::parse_inline_skip_credential`。
      改这里的格式必须同批改那个解析器与 `tests/test_inline_skip_credential.py`，
      否则凭据会被静默读成"无凭据"⇒ 红（方向是安全的，但白跑一轮）。
    ⚠ `reason` / `compensation` 里**不许**出现 `；` 或 `;` —— 那是字段分隔符。
    """
    log("")
    log("! 本轮**判不了**（不是判红，也不是通过）：%s" % reason)
    for line in (detail or "").splitlines():
        log("   %s" % line)
    log("  ⇒ 判据一格没放宽、一次 WPS 没起、也没写「已验过」。恢复口径见 docs/TODO.md A-11。")
    log(format_skip_credential(reason, _WHO, compensation, _WHEN))
    return 2


# --------------------------------------------------------------------------- #
# 上游探针（判据单源在 `tools/_verify_weather_upstream.py`，这里只调用、不再写一份）
# --------------------------------------------------------------------------- #
def load_upstream_probe():
    """按文件路径载探针模块（与探针自己按路径载 netguard 同款，不为一个探针起整套后端依赖）。"""
    p = os.path.join(_ROOT, "tools", "_verify_weather_upstream.py")
    spec = importlib.util.spec_from_file_location("_weather_upstream_for_suite", p)
    if spec is None or spec.loader is None:
        raise RuntimeError("读不到 %s ⇒ 上游判据单源不可用（**不降级成自己另写一份**）" % p)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_UP: object = None


def up():
    """天气上游**取数单源**模块（`tools/_verify_weather_upstream.py`）——只载一次。

    这里**不允许**有"那就本地再写一份"的分支：两份实现各自漂、漂开之后"同源比对"就成了空话
    （§242 现量到的正是这个：探针那条 URL 不带 `timezone`，套件这条带）。
    """
    global _UP
    if _UP is None:
        _UP = load_upstream_probe()
    return _UP


def set_coords(mod, cache: dict[str, dict]) -> tuple[str, str]:
    """把取数单源的 `LAT/LON` 换成**这份表自己在用**的那对 ⇒ `(lat, lon)`。

    为什么必须换（2026-11-03 实测）：`_WeatherCache` 的键就是 `<lat>,<lon>|<日期>`，这份 UAT 表
    用的是 `32.059796,118.627165`（模板 JDE 配置里的站点坐标），而单源默认是城市口径的
    `32.0605,118.7969` —— 差约 15 km，同一天的 `precipitation_sum` 实测 **10.5 vs 24.5**。
    判据④要证的是"宏取到的数 == 厂商给**这台站点**的数"，拿另一站点的读数去比就是**拿错尺子**
    （会假红，而且红得看起来像厂商在骗人）。
    §242：**键的解析**也收进单源（`coords_from_key`）——这里原来还有一份自己 `split` +
    自己 `float` 校验的实现 ⇒ 同一个键两种读法 ⇒ 本轮删成一份。
    缓存里一条键都没有 ⇒ 回落单源默认值并**如实打印**（此时④仍判，只是坐标口径降级）。
    """
    assert mod is up(), "取数单源被载成了两份 ⇒ 坐标设进去的那个对象可能不是取数用的那个"
    for key in cache:
        got = mod.coords_from_key(key)
        if got:
            mod.LAT, mod.LON = got
            log("  坐标同源：用这份表缓存键里的 %s,%s（单源默认 32.0605,118.7969 已弃用）" % got)
            return got
    log("  ! 缓存里读不到 `<lat>,<lon>|` 形态的键 ⇒ ①④ 回落单源默认坐标（如实记录，不假装同源）")
    return mod.LAT, mod.LON


def fetch_daily(mod, day: datetime.date) -> tuple[dict, str]:
    """取这一天的 `daily` 读数 —— **委托给单源**（§242 起本套件不再自己拼 URL）。

    `assert mod is up()` 那一行是**单源自证**：坐标是调用方经 `set_coords(mod, …)` 设进那个模块
    对象的；哪天有人把单源载了两次（或本地又留一份 URL 拼法），两个对象不是同一个 ⇒ 当场红，
    而不是"设进去的坐标没被用上、比的其实是另一把尺子"那种静默错。
    """
    assert mod is up(), "取数单源被载成了两份 ⇒ 坐标与 URL 可能不同源（拒绝继续）"
    return mod.fetch_daily(day)


# --------------------------------------------------------------------------- #
# 读盘（纯 openpyxl，不碰 COM）
# --------------------------------------------------------------------------- #
def _cell_text(v: object) -> str:
    if v is None:
        return ""
    if isinstance(v, datetime.datetime):
        return v.strftime("%Y-%m-%d")
    if isinstance(v, (datetime.date, datetime.time)):
        return v.strftime("%Y-%m-%d" if isinstance(v, datetime.date) else "%H:%M")
    return str(v).strip()


def read_weather_row(tpl: str, weather_sheet: str) -> dict[str, str]:
    """「天气查询」表第 1 行表头 + 第 2 行数据 ⇒ ``{表头: 文本}``（宏刷新天气写第 2 行）。"""
    import openpyxl
    wb = openpyxl.load_workbook(tpl, read_only=True, data_only=True)
    try:
        if weather_sheet not in wb.sheetnames:
            return {}
        rows = list(wb[weather_sheet].iter_rows(min_row=1, max_row=2, values_only=True))
    finally:
        wb.close()
    if len(rows) < 2:
        return {}
    hdr, data = rows[0], rows[1]
    out: dict[str, str] = {}
    for i, h in enumerate(hdr):
        name = _cell_text(h)
        if name and i < len(data):
            out[name] = _cell_text(data[i])
    return out


def read_weather_cache(tpl: str) -> dict[str, dict]:
    """`_WeatherCache` ⇒ ``{"<经纬度>|<日期>": 解析后的 JSON}``；坏 JSON 原样留痕（不静默丢）。"""
    import openpyxl
    wb = openpyxl.load_workbook(tpl, read_only=True, data_only=True)
    try:
        if _CACHE_SHEET not in wb.sheetnames:
            return {}
        rows = list(wb[_CACHE_SHEET].iter_rows(min_row=2, values_only=True))
    finally:
        wb.close()
    out: dict[str, dict] = {}
    for r in rows:
        if len(r) < 2:
            continue
        key, body = _cell_text(r[0]), _cell_text(r[1])
        if not key:
            continue
        try:
            obj = json.loads(body)
        except Exception:  # noqa: BLE001 - 缓存里躺着非 JSON 的字节本身就是事实
            out[key] = {"_坏缓存": body[:200]}
            continue
        out[key] = obj if isinstance(obj, dict) else {"_坏缓存": body[:200]}
    return out


def entry_for_date(cache: dict[str, dict], day: datetime.date) -> tuple[str, dict]:
    """按「键以 `|<日期>` 结尾」找缓存条目 ⇒ `(键, 条目)`；没有 ⇒ `("", {})`。

    ⚠ 不拿探针那对经纬度去**拼**键：夹具里的经纬度是从模板 JDE 配置来的
    （实测 `32.059796,118.627165`），与探针的城市默认值 `32.0605,118.7969` **不同源**
    ⇒ 拼出来的键必然对不上 ⇒ 会把「有缓存」读成「没缓存」。按日期后缀找才是同一件事。
    """
    suffix = "|" + day.isoformat()
    for k, v in cache.items():
        if k.endswith(suffix):
            return k, v
    return "", {}


def last_date_header(tpl: str) -> datetime.date | None:
    """数据表第 1 行里**最大**的日期表头（本次追加的那一天 = 它 + 间隔）。

    日期表头的合法区间取宏的同源口径（`core/sampling_wiring.py` 的 `_mfIsDate` 单源），
    不自己定一个「看起来像日期」的范围。
    """
    import openpyxl

    from monitor_tool.core import sampling_wiring as sw
    from monitor_tool.core.template_recog import detect_data_sheets
    wb = openpyxl.load_workbook(tpl, read_only=True, data_only=False)
    try:
        best: datetime.date | None = None
        for name in detect_data_sheets(wb):
            first = next(wb[name].iter_rows(min_row=1, max_row=1, values_only=True), ())
            for v in first:
                d: datetime.date | None = None
                if isinstance(v, datetime.datetime):
                    d = v.date()
                elif isinstance(v, datetime.date):
                    d = v
                elif isinstance(v, (int, float)) and not isinstance(v, bool) \
                        and sw.DATE_SERIAL_MIN < float(v) < sw.DATE_SERIAL_MAX:
                    d = datetime.date(1899, 12, 30) + datetime.timedelta(days=int(float(v)))
                if d and (best is None or d > best):
                    best = d
        return best
    finally:
        wb.close()


# --------------------------------------------------------------------------- #
# 判据（纯函数：`--selftest` 与真机跑的是同一份代码）
# --------------------------------------------------------------------------- #
_NUM = re.compile(r"-?\d+(?:\.\d+)?")

#: ③ 要逐值对上的格 → `_WeatherCache.data` 里的键（气温是「min~max」一格两数）
_PAIR_FIELDS = (("气温", ("tempMin", "tempMax")), ("风速", ("wind",)),
                ("阵风", ("gust",)), ("降水量", ("precip",)))

#: §242 起这三样都在单源模块里（`OM_FIELDS` / `TZ` / `DAILY`），本套件**从这里取**：
#:   · 缓存字段 → open-meteo `daily` 的键映射（只在 `sources[字段]` 含 `OM` 时判）
#:   · 时区 `Asia/Shanghai`（不带它 = 按 GMT 聚合 = 日界平移 8 小时 ⇒ 四个数全不一样，实测见单源注释）
#:   · 问厂商的那四个日值清单
#: 原来这三份在本文件里各有一份，而探针那条 URL **压根没带 timezone** ⇒ 两份实现已经漂开
#: （同一件事两处写法，正是 §230/§231 点名的病）⇒ 本轮把它们删成一份。
#: ⚠ 写成**函数**而不是常量：常量会在 import 时就把单源模块拉进来（真机套件的"上游不通 ⇒ 一次 WPS
#:   都不起"这条要靠延迟），而函数每次现取 ⇒ 也不会出现"抄了一份 dict 出去改着玩"的第二真值。
def _OM_FIELDS() -> dict:
    """缓存字段 → open-meteo `daily` 键的映射（唯一一份就在这里，本文件不再存副本）。"""
    return up().OM_FIELDS


#: 数值比对容差。⚠ **分字段**（2026-11-03 真机实测出来的两条不同形状）：
#:  · 气温是**四舍五入到整数**的格式化文本（缓存 `tempMin=24.6` → 表上 `25°C`）⇒ 容差 0.55，
#:    用紧容差判就是假红；
#:  · 风速 / 阵风 / 降水量实测**逐字照抄**（25.9 / 58.3 / 10.5）⇒ 保持紧容差 0.051，
#:    这三格要是漂了，就是"面板上的数和宏拿到的数是两套"，必须红。
_TOL = 0.051
_TOL_BY_COL = {"气温": 0.55}


def _nums(text: str) -> list[float]:
    return [float(x) for x in _NUM.findall(text or "")]


def judge_run(row: dict[str, str], *, want_date: datetime.date) -> list[str]:
    """② 本次追加那一期的天气**真的取到了**：日志列 OK、日期是本期、三格可解析。"""
    if not row:
        return ["读不到「天气查询」表的表头+第 2 行（表缺失或整表为空）"]
    bad: list[str] = []
    got_date = row.get("日期", "")
    if got_date != want_date.isoformat():
        bad.append("天气行的日期应为本次追加的 %s，实际 %r —— 旧值留在表上正是 §97 那类"
                   "「报告写着上一期天气」" % (want_date, got_date))
    note = row.get("日志", "")
    if note != "OK":
        bad.append("天气表「日志」列应为 OK，实际 %r（那是宏自己的权威结论，不是我们的猜测）"
                   % (note,))
    for col in ("气温", "风速", "降水量"):
        if not _nums(row.get(col, "")):
            bad.append("天气格「%s」没有可解析的数值（实际 %r）" % (col, row.get(col, "")))
    return bad


def judge_cache_matches_row(row: dict[str, str], entry: dict, *, want_date: datetime.date) -> list[str]:
    """③ 表上那行的数字必须与 `_WeatherCache` 同日条目**逐值一致**。"""
    if not isinstance(entry, dict) or not entry:
        return ["`_WeatherCache` 里没有本次追加日期 %s 的条目 ⇒ 本轮宏没有为本期取过数"
                % want_date]
    if "_坏缓存" in entry:
        return ["`_WeatherCache` 里那条不是 JSON（%r）⇒ 缓存形状已坏，无从比对"
                % entry["_坏缓存"][:60]]
    data = entry.get("data")
    if not isinstance(data, dict):
        return ["`_WeatherCache` 条目缺 `data` 对象（顶层键 %s）" % sorted(entry)[:6]]
    bad: list[str] = []
    if str(data.get("log")) != "OK":
        bad.append("缓存条目的 data.log 应为 OK，实际 %r" % (data.get("log"),))
    for col, keys in _PAIR_FIELDS:
        want = [data.get(k) for k in keys]
        if any(not isinstance(v, (int, float)) or isinstance(v, bool) for v in want):
            bad.append("缓存里 %s 不是数值（%s），而表上写着 %r ⇒ 有一边是假的"
                       % ("/".join(keys), want, row.get(col, "")))
            continue
        got = _nums(row.get(col, ""))
        if len(got) != len(want):
            bad.append("表「%s」= %r 解析出 %s，与缓存 %s 个数不同"
                       % (col, row.get(col, ""), got, want))
            continue
        tol = _TOL_BY_COL.get(col, _TOL)
        for a, b in zip(got, want):
            if abs(a - float(b)) > tol:
                bad.append("表「%s」= %r 与缓存值 %s 对不上（差 %.3f > 容差 %.2f）"
                           "——面板上的数和宏拿到的数是两套"
                           % (col, row.get(col, ""), b, abs(a - float(b)), tol))
    return bad


def daily_value(daily: dict, key: str, day: datetime.date) -> object:
    """`daily` 是按 `time` 下标并列的数组 ⇒ 取值走**单源**那一份（§242）。

    "找不到那一天就返回 None（不许猜）"这条判据语义留在单源模块的 docstring 里，两处不各写一份。
    """
    return up().daily_value(daily, key, day)


def judge_cache_matches_upstream(entry: dict, daily: dict, *, day: datetime.date,
                                  endpoint: str = "?") -> list[str]:
    """④ 缓存里**由 OM 供数**的字段，必须等于我们自己从上游探到的那份读数。

    `entry.data.sources` 是宏留下的「这个字段是谁给的」（实测：多数是 彩云(付)/和风(商)，
    `wind`/`gust`/`sunrise` 这类才是 OM）。只有标着 OM 的字段才拿 open-meteo 比 ——
    其余的比了就是**拿错尺子**（假红）。一个字段都比不上时如实打印「不适用」，
    但**不**把它算成"这条验过了"。
    """
    data = (entry or {}).get("data") or {}
    owners = data.get("sources") or {}
    bad: list[str] = []
    judged = 0
    for fld, dk in _OM_FIELDS().items():
        owner = str(owners.get(fld, ""))
        if "OM" not in owner:
            log("  ④ %s 由 %r 供数 ⇒ 不拿 %s 的读数比（分派口径见模块 docstring）"
                % (fld, owner or "未知", endpoint))
            continue
        if not daily:
            bad.append("④ %s 标着 OM，但本轮没拿到上游 daily 读数 ⇒ 比不了" % fld)
            continue
        want, got = data.get(fld), daily_value(daily, dk, day)
        if got is None:
            bad.append("④ 上游 %s 里没有 %s 这一天的读数（time 里找不到 / 值不是数组）"
                       "⇒ 比不了" % (dk, day))
            continue
        if want is None or got is None:
            bad.append("④ %s 应由 OM 供数，但缓存=%r 上游 %s=%r" % (fld, want, dk, got))
            continue
        judged += 1
        if abs(float(want) - float(got)) > _TOL:
            bad.append("④ 缓存 %s=%s ≠ 本轮上游 %s=%s（同一家厂商、同一天、同一个字段）"
                       % (fld, want, dk, got))
    if not judged and not bad:
        log("  ④ 本轮缓存条目没有任何 %s 字段标着 OM ⇒ 该条判据**不适用**（如实记录，不算验过）"
            % "/".join(_OM_FIELDS()))
    return bad


def judge_appended_date_in_fresh_keys(appended: datetime.date | None,
                                       fresh_keys: list[str]) -> list[str]:
    """⑤ 单趟同源判据（**A-17** · 2026-11-03 §186）：本轮新写入的缓存键里，
    必须有一条的日期 **等于本期新增列那一天**。

    为什么必须有这一条
    ------------------
    ②③④ 走的是「我把日期写进那一格，再让宏去取」—— 那条路径**天然暴露不出** A-17：
    宏读的就是我写的那一天。而生产单趟路径里没人写那一格，宏读的是
    `B2 → 垂直位移!MU1 → =NJ2(本次时间) → =NI2+1` 这条**公式链的缓存值**
    ⇒ 真机实测（§185）新增列 = 今天、取数 = 上一趟那一天 ⇒ 报告把昨天的天气当本期报出去。
    ⇒ 只有「跑完整趟再比对两个日期」才是这条缺陷的判据。

    口径：**不比数值、不比厂商，只比日期同源**（内容级判据 ②③④ 已经管数值）。
    """
    bad: list[str] = []
    if appended is None:
        return ["⑤ 读不到本期新增列的日期 ⇒ 同源判据无从判起（不许当成通过）"]
    if not fresh_keys:
        return ["⑤ 本轮没有任何**新**缓存键 ⇒ 宏没取数（日期同源判据不适用，但记为失败）"]
    days: list[str] = []
    for k in fresh_keys:
        days.append(k.rsplit("|", 1)[1].strip() if "|" in k else "")
    want = appended.isoformat()
    if want in days:
        return []
    bad.append("⑤ 取数日期与新增列日期**分家**：本期新增列=%s，而本轮新缓存键的日期=%s"
               % (want, "、".join(d or "(无日期)" for d in days)))
    try:
        got = datetime.date.fromisoformat(days[0])
        bad.append("   ⇒ 相差 %+d 天（=上一趟留在「本次时间」那一格的那天）"
                   % (appended - got).days)
    except Exception:  # noqa: BLE001 - 只是补一句人话，判红已经成立
        pass
    return bad


def stage_single_pass_coherence(src_tpl: str, src_daily: str) -> tuple[list[str], str]:
    """⑤ 的执行体：**跑一整趟生产路径**（``run_core`` 单趟，rounds=1）再比日期同源。

    与 ②③④ 的区别就是这条判据的价值：②③④ 是"我把日期写进那一格、再让宏去取"
    ⇒ 那条路径**永远不会**暴露 A-17；本步什么都不预设，让宏自己决定取哪一天。

    :return: ``(问题列表, 跳过原因)`` —— 环境问题（WPS 起不来 / 宏挂了）返回跳过原因，
             真判红返回问题列表；两者都空 ⇒ 这一条验过了。
    """
    import _e2e_fixture as fx
    from _wps_quiesce import quiesce_wps

    from monitor_tool.core.run_core import RunConfig, run_core

    env_hits = ("CoCreate", "Dispatch", "RPC", "服务器不可用", "-2147", "拒绝接收呼叫", "起不来")
    pair = fx.make_pair(src_tpl, src_daily, "weatherlive_single")
    log("  ⑤ 夹具（另一份唯一命名副本，**没被本轮的显式刷新动过**）：%s" % pair.work)
    pre_keys = set(read_weather_cache(pair.tpl))
    t0 = time.time()
    try:
        res = run_core(RunConfig(
            template_path=pair.tpl, macro="一键合并执行",
            config_values={"GEN_INTERVAL_DAYS": "1"},
            sheet_values={}, config_label_map={}, daily_path=pair.daily,
            export_pdf=False, pdf_path=None, pdf_append_date=True, rounds=1,
            pdf_mode="com", recalc_mode="full", sleep_scale=0.5, random_seed=20261103))
        outcome = getattr(res, "outcome", None)
    except Exception as exc:  # noqa: BLE001 - 分类：环境 vs 真判红
        quiesce_wps(paths=[pair.tpl, pair.daily])
        msg = re.sub(r"\s+", " ", "%s: %s" % (type(exc).__name__, str(exc)))[:180]
        if any(h in msg for h in env_hits):
            return [], "WPS/宏环境不通（%s）⇒ ⑤ 无从判起，本轮不算验过" % msg
        return ["⑤ 单趟生产路径抛异常 ⇒ 判红：%s" % msg], ""
    quiesce_wps(paths=[pair.tpl, pair.daily])
    appended = last_date_header(pair.tpl)
    post = read_weather_cache(pair.tpl)
    fresh = sorted(set(post) - pre_keys)
    log("  ⑤ outcome=%s 耗时 %.0fs｜新增列日期=%s｜本轮新缓存键=%s"
        % (outcome, time.time() - t0, appended, fresh or "（无）"))
    problems = judge_appended_date_in_fresh_keys(appended, fresh)
    if outcome not in (None, "ok") and not problems:
        problems = ["⑤ 单趟宏的 outcome=%r（不是 ok）⇒ 同源判据的读数是半成品，不能算通过"
                    % outcome]
    return problems, ""


def selftest() -> int:
    """判别力自检：每组判据都要「好形状全过」+「定向坏形状报红」，禁止恒真断言。"""
    d = datetime.date(2026, 8, 9)
    good_row = {"日期": "2026-08-09", "日志": "OK", "气温": "26°C~32°C",
                "风速": "11.8 km/h", "阵风": "16.8 km/h", "降水量": "3.4 mm"}
    good_data = {"log": "OK", "tempMin": 26, "tempMax": 32, "wind": 11.8,
                 "gust": 16.8, "precip": 3.4,
                 "sources": {"tempMax": "OM", "wind": "OM", "gust": "OM", "precip": "OM"}}
    good_entry = {"data": good_data}
    # 真机实测形状：`daily` 每个字段都是**按 time 下标并列的数组**
    good_daily = {"time": ["2026-08-09"], "temperature_2m_max": [32.0],
                  "wind_speed_10m_max": [11.8], "wind_gusts_10m_max": [16.8],
                  "precipitation_sum": [3.4]}
# ---- ⑥ 的样本（fake wf：不联网，只验判据本身） ----
    _TEXTS6 = {"风速": "11.8 km/h", "阵风": "16.8 km/h", "日出": "05:25",
               "降水概率": "99%", "日志": "OK(SOFTWARE)",
               "数据来源": "OM(软件接管:forecast)", "数据来源详情": "x"}

    class _Wf6:
        """⑥ 的替身：`fetch_weather_texts` 直接回固定样本（**不发网络**）。"""

        def __init__(self, texts):
            self._texts = texts

        def fetch_weather_texts(self, day, lat, lon):
            return dict(self._texts), "stub"

        def retained_headers(self, endpoint):
            return ("AQI", "PM2.5", "预警", "能见度")

    def _row6(over=None):
        base = {"风速": {"value": "11.8 km/h", "fmt": "General"},
                "阵风": {"value": "16.8 km/h", "fmt": "General"},
                "日出": {"value": datetime.time(5, 25), "fmt": "h:mm"},
                "降水概率": {"value": 0.99, "fmt": "0%"}}
        base.update(over or {})
        return base

    def _src6():
        return {"wind": "OM", "gust": "OM", "sunrise": "OM", "pop": "OM"}

    def _judge6(*, macro_row, texts, sources):
        return judge_software_matches_macro(
            macro_row, day=d, lat="32.0597", lon="118.6271",
            wf=_Wf6(texts), entry={"data": {"sources": sources}},
            endpoint="forecast")[0]

    cases: list[tuple[str, list[str], bool]] = [
        ("②好形状", judge_run(good_row, want_date=d), False),
        ("②日期还是上一期", judge_run({**good_row, "日期": "2026-08-08"}, want_date=d), True),
        ("②日志不是 OK", judge_run({**good_row, "日志": "日期无效或超范围"}, want_date=d), True),
        ("②风速格空", judge_run({**good_row, "风速": ""}, want_date=d), True),
        ("②整行读不到", judge_run({}, want_date=d), True),
        ("③好形状", judge_cache_matches_row(good_row, good_entry, want_date=d), False),
        ("③表上浮了 0.6 °C",
         judge_cache_matches_row({**good_row, "气温": "26°C~32.6°C"}, good_entry, want_date=d), True),
        ("③缓存没有本期", judge_cache_matches_row(good_row, {}, want_date=d), True),
        ("③缓存 tempMax 是 null 而表上有数",
         judge_cache_matches_row(good_row, {"data": {**good_data, "tempMax": None}},
                                 want_date=d), True),
        ("③缓存那条不是 JSON",
         judge_cache_matches_row(good_row, {"_坏缓存": "<html>502</html>"}, want_date=d), True),
        ("④好形状（三格都标 OM）",
         judge_cache_matches_upstream(good_entry, good_daily, day=d), False),
        ("④上游同一天给的不是这个数",
         judge_cache_matches_upstream(good_entry,
                                      {**good_daily, "wind_speed_10m_max": [20.0]}, day=d), True),
        ("④只把阵风那一格改掉（gust 这条路单独有牙）",
         judge_cache_matches_upstream(good_entry,
                                      {**good_daily, "wind_gusts_10m_max": [99.0]}, day=d), True),
        ("④OM 字段但本轮没拿到 daily",
         judge_cache_matches_upstream(good_entry, {}, day=d), True),
        ("④time 里没有那一天 ⇒ 比不了（不许拿别天的数顶）",
         judge_cache_matches_upstream(good_entry,
                                      {**good_daily, "time": ["2026-08-10"]}, day=d), True),
        # ⚠ 这一格的缓存值**故意与 OM 的读数不同**（和风那两家给的数本来就不一样）：
        #   只有让"不比"和"比了"给出不同结论，这条用例才杀得掉「去掉 sources 分派」那个变异
        #   （本轮实测：两边数值相同时 M5 存活 ⇒ 判据是装饰，见开发日志 §181 三·5）。
        ("④全部字段由和风供数 ⇒ 不比（全过，且缓存值与 OM 不同也不红）",
         judge_cache_matches_upstream(
             {"data": {**good_data, "tempMax": 30, "wind": 5.0, "gust": 9.0, "precip": 0.0,
                       "sources": {k: "和风(商)" for k in _OM_FIELDS()}}}, good_daily, day=d), False),
        # ③ 的**实测正样本**：缓存 24.6 → 表上整数 25（四舍五入），紧容差会假红 ⇒ 必须零违规
        ("③气温按整数格式化（24.6→25）不误伤",
         judge_cache_matches_row({**good_row, "气温": "25°C~29°C"},
                                 {"data": {**good_data, "tempMin": 24.6, "tempMax": 29}},
                                 want_date=d), False),
        # ③ 的**反向对照**：整数容差绝不能顺手放宽到 1 °C 以上（25 vs 24 = 差一整度仍要红）
        ("③气温差一整度(25 vs 24)仍判红",
         judge_cache_matches_row({**good_row, "气温": "25°C~32°C"},
                                 {**good_entry, "data": {**good_data, "tempMin": 24}},
                                 want_date=d), True),
        # ⑤ A-17 的同源判据：新增列那天必须真的出现在本轮新缓存键里
        ("⑤新增列=取数日（同源）",
         judge_appended_date_in_fresh_keys(d, ["32.0597,118.6271|%s" % d]), False),
        ("⑤取数落后一天（A-17 的原形状）",
         judge_appended_date_in_fresh_keys(
             d, ["32.0597,118.6271|2026-08-08"]), True),
        ("⑤多对坐标里有一条正好是本期 ⇒ 过",
         judge_appended_date_in_fresh_keys(
             d, ["31.0,120.0|2026-08-01", "32.0597,118.6271|%s" % d]), False),
        ("⑤本轮没有新缓存键 ⇒ 判红（不许读成「宏没取但也通过」）",
         judge_appended_date_in_fresh_keys(d, []), True),
        ("⑤读不到新增列日期 ⇒ 判红（无从判起不等于通过）",
         judge_appended_date_in_fresh_keys(None, ["32.0597,118.6271|%s" % d]), True),
        ("⑤键里没有竖线日期段 ⇒ 判红",
         judge_appended_date_in_fresh_keys(d, ["32.0597,118.6271"]), True),
        # ⑥ 两臂对照：宏这一趟现写 ⇄ 软件现算（只在**同一上游**的格上比）
        ("⑥好形状（四格都标 OM、值全对）",
         _judge6(macro_row=_row6(), texts=_TEXTS6, sources=_src6()), False),
        ("⑥阵风那格宏存 16.9 而软件串算出来 16.8",
         _judge6(macro_row=_row6({"阵风": {"value": "16.9 km/h", "fmt": "General"}}),
                 texts=_TEXTS6, sources=_src6()), True),
        ("⑥日出宏存成串而不是 time（类型漂移也要红）",
         _judge6(macro_row=_row6({"日出": {"value": "05:25", "fmt": "h:mm"}}),
                 texts=_TEXTS6, sources=_src6()), True),
        ("⑥全部由付费源供数 ⇒ 面塌判红（不许读成通过）",
         _judge6(macro_row=_row6(), texts=_TEXTS6,
                 sources={k: "和风(商)" for k in ("wind", "gust", "sunrise", "pop")}), True),
        ("⑥软件侧取数失败 ⇒ 判红（上游刚探过是通的）",
         _judge6(macro_row=_row6(), texts={}, sources=_src6()), True),
    ]
    bad = 0
    for name, got, want_red in cases:
        red = len(got) > 0
        ok = red == want_red
        log("  %s %s%s" % ("PASS" if ok else "FAIL", name,
                           ("  ← " + got[0][:110]) if got else ""))
        bad += 0 if ok else 1
    log("----- selftest：%d/%d 格符合预期 -----" % (len(cases) - bad, len(cases)))
    return 1 if bad else 0


def load_software_fetch():
    """按**文件路径**载生产取数模块 `web/backend/app/weather_fetch.py` ⇒ `(模块, 失败原因)`。

    为什么不用 `import app.weather_fetch`：`web/backend/app/__init__.py` 里
    `from flask import Flask`，而本套件跑在 `py -3`（没装 flask）⇒ 直接 import 整个包会
    `ModuleNotFoundError`。桩包只提供 `__path__`，让它的 `from .netguard import open_guarded`
    解析到同一个文件，**不执行 app 包的 `__init__`**。
    ⚠ 载的是**生产那一份**（不是复刻）：路径改了 / 模块改名了，这里必须一起改 ——
      否则 ⑥ 会静默变成「没验」（所以调用方把「载不到」判红，不当作跳过）。
    """
    import types

    app_dir = os.path.join(_ROOT, "web", "backend", "app")
    if not os.path.isfile(os.path.join(app_dir, "weather_fetch.py")):
        return None, "生产取数模块不在场：%s" % app_dir
    pkg_name = "_wf_live_app"
    pkg = types.ModuleType(pkg_name)
    pkg.__path__ = [app_dir]
    sys.modules[pkg_name] = pkg
    try:
        for name in ("netguard", "weather_fetch"):
            spec = importlib.util.spec_from_file_location(
                pkg_name + "." + name, os.path.join(app_dir, name + ".py"))
            if spec is None or spec.loader is None:
                return None, "载不到 %s.py" % name
            mod = importlib.util.module_from_spec(spec)
            sys.modules[pkg_name + "." + name] = mod
            spec.loader.exec_module(mod)
    except Exception as exc:  # noqa: BLE001 - 载不动就是载不动，如实回报
        return None, "%s: %s" % (type(exc).__name__, str(exc)[:140])
    return sys.modules[pkg_name + ".weather_fetch"], ""


def read_weather_row_raw(tpl: str, weather_sheet: str) -> dict[str, dict]:
    """「天气查询」第 2 行 ⇒ ``{表头: {"value": 原始值, "fmt": number_format}}``（存后层）。

    为什么不用 `read_weather_row` 的文本形态：两臂对照要比**类型**
    （`11` vs `11.0`、`time(5,25)` vs 串 `05:25` 是两种不同的存法）⇒ 先拿原始值（§248 的口径）。
    """
    import openpyxl

    wb = openpyxl.load_workbook(tpl, data_only=False)
    try:
        if weather_sheet not in wb.sheetnames:
            return {}
        ws = wb[weather_sheet]
        out: dict[str, dict] = {}
        for cell in ws[1]:
            name = _cell_text(cell.value)
            if not name:
                continue
            got = ws.cell(row=2, column=cell.column)
            out[name] = {"value": got.value, "fmt": got.number_format}
        return out
    finally:
        wb.close()


def _both_numbers(a: object, b: object) -> bool:
    """两边都是**数**（且都不是 bool）⇒ 同一个数的 int/float 差异不算漂移。"""
    return (isinstance(a, (int, float)) and not isinstance(a, bool)
            and isinstance(b, (int, float)) and not isinstance(b, bool))


def judge_software_matches_macro(macro_raw: dict[str, dict], *, day: datetime.date,
                                 lat: str, lon: str, wf, entry: dict,
                                 endpoint: str) -> tuple[list[str], dict]:
    """⑥ 两臂对照：**宏这一趟现写的那一行** ⇄ **软件侧现算的那一行**（A-29 缺的那一格）。

    * 臂 A = `macro_raw`：宏刚写进表里的**存后层**（值 + `number_format`）；
    * 臂 B = 生产取数模块 `fetch_weather_texts` **现发一次请求**（走生产出口 `netguard`）
      ⇒ `format_row` 产出的**串** ⇒ 再过 `expected_cell` 推出「交给 COM 后应当存成什么」，
      与 §248 同一把尺。

    **只比 `entry.data.sources[k]` 里标着 `OM` 的字段** —— 其余格由 彩云(付)/和风(商) 供数，
    拿 OM 的读数去比就是拿错尺子（与 ④ 同一条分派口径）。

    `compared == 0` ⇒ **判红（面塌）**：本格的全部价值就是「真的比了几格」，
    一个都没比上时读成通过就是假绿；若确实全部由付费源供数，请把本格改成**显式 SKIP**
    并写明理由（不要默默放行）。

    ⚠ 刻意**不比** `number_format`：两臂写的是**同一列**，格式来自模板列
      （§247/§248 已量过）⇒ 在这里比它只会得到「必然相等」的恒真结论。
    """
    from monitor_tool.core import weather_format as fmt

    stats: dict = {"compared": [], "skipped": []}
    texts, note = wf.fetch_weather_texts(day, lat, lon)
    if not texts:
        return (["⑥ 软件侧取数失败（%s）—— 上游刚探过是通的，这一格不能算环境问题" % note],
                stats)
    owners = ((entry or {}).get("data") or {}).get("sources") or {}
    h2f = {v: fmt.DATA_KEY[k] for k, v in fmt.HEADER_BY_KEY.items()}
    meta = {"日志", "数据来源", "数据来源详情"}
    problems: list[str] = []
    for header, text in texts.items():
        if header in meta:
            continue
        fld = h2f.get(header)
        if fld is None:
            stats["skipped"].append("%s（表头不在 HEADER_BY_KEY 里）" % header)
            continue
        owner = str(owners.get(fld, ""))
        if "OM" not in owner:
            stats["skipped"].append("%s（%s 供数）" % (header, owner or "未知"))
            continue
        cell = macro_raw.get(header) or {}
        if "value" not in cell:
            stats["skipped"].append("%s（宏那行没这一格）" % header)
            continue
        want_v, _coerced = fmt.expected_cell(text)
        got = cell["value"]
        stats["compared"].append(header)
        same = type(got) is type(want_v) and got == want_v
        if not same and _both_numbers(got, want_v):
            # “0%” 那种整数百分比：WPS 存成 int 0，而 expected_cell 给 float 0.0 —— 同一个数，
            # 类型由 WPS 的输入解析决定（两臂交的是同一批串）⇒ 不因此判红。
            same = float(got) == float(want_v)
        if not same:
            problems.append(
                "⑥ %s：宏存 %r(%s) ⇄ 软件串 %r 应存 %r(%s)（同一家厂商、同一天、同一个字段）"
                % (header, got, type(got).__name__, text, want_v, type(want_v).__name__))
    if not stats["compared"]:
        problems.append(
            "⑥ 面塌：一个可比格都没有（缓存条目里没有任何 OM 供数字段与软件产出的格对上）"
            " ⇒ 不许读成通过；若确因宏全部由付费源供数，请把本格改成显式 SKIP 并写明理由")
    return problems, stats
# --------------------------------------------------------------------------- #
# 真机执行
# --------------------------------------------------------------------------- #
def pick_pair() -> tuple[str, str, str]:
    """挑一对**带天气表**的模板对（汇总表 + 日报表）；没有 ⇒ 交回调用方走凭据出口。"""
    import openpyxl
    for label, tpl, daily in _PAIR_CANDIDATES:
        if not (os.path.isfile(tpl) and os.path.isfile(daily)):
            log("候选[%s] 不在场：%s" % (label, os.path.basename(tpl)))
            continue
        wb = openpyxl.load_workbook(tpl, read_only=True)
        try:
            names = wb.sheetnames
        finally:
            wb.close()
        missing = {"天气查询", _CACHE_SHEET} - set(names)
        if missing:
            log("候选[%s] 缺天气相关的表（%s）⇒ 不能用它判天气"
                % (label, "、".join(sorted(missing))))
            continue
        compat = link_compatible(daily, tpl)
        if not compat["ok"]:
            log("候选[%s] 日报表外链不兼容（缺 %s）⇒ 只判汇总表，日报表不参与本轮判据"
                % (label, "、".join(compat["missing"])))
        return label, tpl, daily
    return "", "", ""


def refresh_weather(tpl: str, weather_sheet: str, day: datetime.date,
                    timeout: float = 300.0) -> dict:
    """只驱动**宏自己的天气步**：B2 写目标日期 ⇒ `MF_RefreshWeather` ⇒ 存盘。

    与 `verify_weather_log_verdict.py` 走同一条生产路径（那张表验"判据读日志列"，
    本套件验"取到的数与缓存/厂商是否同源"）⇒ 与追加期数、PDF、抽样都无关，
    红就是天气这条路上红了。

    ⚠ **整段 COM 必须在同一个线程里**（`verify_rounds_spec.py:579` 的形状）：起实例、开表、
      调宏、存盘、关表、退出全部放进同一个 `_do_com` 闭包，再交**一次** `_guarded`。
      只给 `app.Run` 那一句套护栏会把主线程创建的 COM 指针带到子线程 ⇒
      `AttributeError: <unknown>.Run`（实测第三次才定位：症状像"WPS 没有 Run 方法"，
      真因是跨套间用指针）。
    ⚠ 护栏本身不许省（AGENTS 真机纪律）：COM 在 WPS 忙 / 有模态弹窗时**永久阻塞**，
      而本套件的宏步还要等厂商 HTTP。超时 ⇒ 返回 `{"timeout": ...}`，**不**把自己挂死。
    """
    from _wps_quiesce import _TIMEOUT, _guarded

    from monitor_tool.core.com_support import com_initialized, win32com
    from monitor_tool.core.constants import PROG_IDS

    def _do_com() -> dict:
        """一条线程里跑完：进 COM 单元 → 起实例 → 开表 → 写日期 → 调宏 → 存盘 → 关表 → 退出。

        ⚠ `com_initialized()` 不是可选项：`_guarded` 把本闭包丢到**新线程**上，而 COM 是按
          线程初始化的 ⇒ 不圈就直接吃 `-2147221008 尚未调用 CoInitialize`（实测：主线程起得来、
          子线程三个 ProgID 全失败，症状长得像"这台机器没装 WPS"）。生产侧同一条口径见
          `core/com_support.py` 的 `COM_ERROR_HINTS[-2147221008]` 与 `tests/verify_com_guard.py:155`。
          ⚠ 连 `finally` 的收尾也要圈在**里面**：`Close/Quit` 同样是 COM 调用，
          落在 `CoUninitialize` 之后 ⇒ 工作簿留在实例里、进程不退出 ⇒ 下一格真机套件撞名。
        """
        with com_initialized():
            out: dict = {"opened": False, "run_return": None, "error": ""}
            app = wb = None
            try:
                for prog in PROG_IDS:
                    try:
                        app = win32com.client.Dispatch(prog)
                        break
                    except Exception:  # noqa: BLE001 - PROG_IDS 就是为此而列全
                        continue
                if app is None:
                    raise RuntimeError("WPS 起不来（PROG_IDS 全部失败：%s）" % "、".join(PROG_IDS))
                app.Visible = False
                app.DisplayAlerts = False
                wb = app.Workbooks.Open(tpl, UpdateLinks=0, ReadOnly=False, AddToMru=False,
                                        IgnoreReadOnlyRecommended=True)
                out["opened"] = True
                ws = wb.Worksheets(weather_sheet)
                ws.Cells(2, 2).Value = day.isoformat()          # B2 = 日期格（宏按它取数）
                out["run_return"] = app.Run("%s!MF_RefreshWeather" % wb.Name)
                wb.Save()
            except Exception as exc:  # noqa: BLE001 - 分类交给调用方（环境 vs 判红）
                out["error"] = "%s: %s" % (type(exc).__name__, str(exc)[:180])
                raise
            finally:
                try:
                    if wb is not None:
                        wb.Close(SaveChanges=False)
                except Exception:  # noqa: BLE001 - 收尾尽力而为，不掩盖主错误
                    pass
                try:
                    if app is not None:
                        app.Quit()
                except Exception:  # noqa: BLE001
                    pass
            return out

    r = _guarded(_do_com, timeout)
    if r is _TIMEOUT:
        return {"timeout": "整段 COM 超过 %.0fs 未返回（护栏放弃，不等第二遍）" % timeout}
    if not isinstance(r, dict):
        return {"timeout": None, "opened": False, "run_return": None,
                "error": "天气步没有返回结果对象（%r）" % (r,)}
    r["timeout"] = None
    return r


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--selftest" in argv:
        return selftest()

    def _opt(name: str, default):
        if name in argv:
            return type(default)(argv[argv.index(name) + 1])
        return default

    interval = _opt("--interval", 1)

    label, src_tpl, src_daily = pick_pair()
    if not src_tpl:
        return skip_with_credential(
            "没有任何带「天气查询」与 `_WeatherCache` 的夹具汇总表",
            "把生产汇总表对放进 data/_uat_user/ 后复跑本套件",
            detail="\n".join("%s: %s" % (l, os.path.basename(t))
                             for l, t, _d in _PAIR_CANDIDATES))

    import _e2e_fixture as fx
    from _wps_quiesce import quiesce_wps

    from monitor_tool.core.template_recog import detect_weather_sheet

    pair = fx.make_pair(src_tpl, src_daily, "weatherlive")
    log("夹具：%s｜汇总表=%s｜工作目录=%s（唯一命名，跨批次不撞名）"
        % (label, os.path.basename(src_tpl), pair.work))
    pre_cache = read_weather_cache(pair.tpl)
    pre_keys = set(pre_cache)
    ws_name = detect_weather_sheet(pair.tpl) or "天气查询"
    last_src = last_date_header(pair.tpl)
    if last_src is None:
        return skip_with_credential("夹具汇总表里读不到任何日期表头，无法定目标日期",
                                    "换一份带日期表头的生产汇总表后复跑本套件")
    want = last_src + datetime.timedelta(days=interval)
    log("目标日期 = %s（最后一个日期表头 %s + %d 天）｜比今天早 %d 天 ⇒ 宏走 %s"
        % (want, last_src, interval, (datetime.date.today() - want).days,
           "archive" if (datetime.date.today() - want).days > 7 else "forecast"))

    # ---------------- ① 上游预检：不通就到此为止，一次 WPS 都不起 ----------------
    mod = up()   # §242：只走缓存的那一个实例（原来这里又载一次 ⇒ 自己的单源自证当场把它抓红了）
    set_coords(mod, pre_cache)
    code, lines = mod.probe(want.isoformat(), want.isoformat())
    for ln in lines:
        log(ln)
    verdict = {0: "OK", 3: "DEGRADED", 2: "UNREACHABLE"}[code]
    log("UPSTREAM=%s｜主判据端点=%s｜坐标=%s,%s"
        % (verdict, mod.primary_for(want.isoformat()), mod.LAT, mod.LON))
    if code != 0:
        return skip_with_credential(
            "天气上游 %s ⇒ 目标日期的天气取不到，本套件的内容级判据无从判起" % verdict,
            "上游恢复后在有 WPS 的开发机复跑本套件",
            detail="\n".join(lines))
    daily, endpoint = fetch_daily(mod, want)

    # ---------------- 真机：只驱动宏的天气步 ----------------
    try:
        from monitor_tool.core.com_support import ensure_late_binding
        ensure_late_binding()
    except Exception as exc:  # noqa: BLE001 - 环境不具备
        return skip_with_credential("本机导入不了 WPS COM 支撑（%s）" % type(exc).__name__,
                                    "在装了 WPS 且当前身份可驱动它的机器上复跑本套件")
    t0 = time.time()
    try:
        drv = refresh_weather(pair.tpl, ws_name, want)
    except Exception as exc:  # noqa: BLE001 - 分类：环境 vs 真判红（不许把真红洗成灰）
        quiesce_wps(paths=[pair.tpl, pair.daily])
        msg = re.sub(r"\s+", " ", "%s: %s" % (type(exc).__name__, str(exc)))[:180]
        env_hits = ("CoCreate", "Dispatch", "RPC", "服务器不可用", "-2147", "拒绝接收呼叫",
                    "起不来")
        if any(h in msg for h in env_hits):
            return skip_with_credential("WPS 起不来或被别的实例占用（%s）" % msg,
                                        "关掉现有 WPS 实例后复跑本套件", detail=msg)
        log("! 天气步抛出非环境类异常 ⇒ 判红：%s" % msg)
        return 1
    q = quiesce_wps(paths=[pair.tpl, pair.daily])
    if not q.get("ok"):
        log("  [WARN] 收尾后仍有 WPS 进程残留：%s" % (q.get("remaining"),))
    if drv.get("timeout"):
        log("FAIL  %s（护栏放弃，不等第二遍）—— 天气步挂死本身就是缺陷" % drv["timeout"])
        return 1
    log("  [refresh] MF_RefreshWeather 返回=%r 耗时 %.1fs"
        % (drv.get("run_return"), time.time() - t0))

    # ---------------- ②③④ 内容级判据 ----------------
    row = read_weather_row(pair.tpl, ws_name)
    post = read_weather_cache(pair.tpl)
    key, entry = entry_for_date(post, want)
    log("  天气表=%s｜缓存键=%s" % (ws_name, key or "（无本期条目）"))
    fresh = sorted(set(post) - pre_keys)
    log("  本轮新写入的缓存键：%s" % (fresh or "（无 ⇒ 命中未过期的旧条目）"))

    problems = judge_run(row, want_date=want)
    problems += judge_cache_matches_row(row, entry, want_date=want)
    if key and key in fresh:
        problems += judge_cache_matches_upstream(entry, daily, day=want, endpoint=endpoint)
    elif key:
        log("  ④ 不适用：缓存条目本轮**没**新写（命中旧值）⇒ 不比厂商读数，②③ 照判")
# ---------------- ⑥ 两臂对照：宏这一趟现写 ⇄ 软件现算（A-29 缺的那一格）----------------
    # ⚠ 放在 ⑤ 之前跑：⑤ 走另一份夹具的整趟路径，可能因环境 skip 提前 return，
    #   不能让它把 ⑥ 藏掉（「没跑」与「跳过」必须可区分）。
    if not (key and key in fresh):
        log("  ⑥ 不适用：缓存条目本轮**没**新写（命中旧值）⇒ 宏那行可能是旧的，"
            "与软件现算比没有意义（②③ 照判）")
    elif not entry:
        log("  ⑥ 不适用：缓存里没有本期条目（③ 已判红）⇒ 两臂对照无从比起")
    else:
        wf_mod, why = load_software_fetch()
        if wf_mod is None:
            problems.append("⑥ 载不到生产取数模块 ⇒ 两臂对照**没验**（%s）" % why)
        else:
            macro_raw = read_weather_row_raw(pair.tpl, ws_name)
            p6, st6 = judge_software_matches_macro(
                macro_raw, day=want, lat=mod.LAT, lon=mod.LON,
                wf=wf_mod, entry=entry, endpoint=endpoint)
            problems += p6
            log("  ⑥ 两臂对照：比了 %d 格（%s）‖ 跳过 %d 格（%s）"
                % (len(st6["compared"]), "、".join(st6["compared"]) or "—",
                   len(st6["skipped"]), "、".join(st6["skipped"]) or "—"))

    # ---------------- ⑤ 一整趟**生产路径**的日期同源判据（A-17 · §186）----------------
    # ②③④ 里我是"先把日期写进那一格再让宏取"⇒ 那条路径暴露不了 A-17。
    # ⑤ 用另一份没被动过的夹具跑完整趟（宏自己决定取哪一天），再比
    #    「本期新增列日期」⇄「本轮新缓存键的日期」是否同一天。
    log("")
    log("⑤ 单趟生产路径（run_core rounds=1，宏自己定取数日期）…")
    p5, skip5 = stage_single_pass_coherence(src_tpl, src_daily)
    if skip5:
        return skip_with_credential(skip5, "WPS 可驱动后复跑本套件（②③④ 已过，⑤ 未验）")
    problems += p5

    log("")
    log("天气行：日期=%r 日志=%r 气温=%r 风速=%r 降水量=%r"
        % (row.get("日期"), row.get("日志"), row.get("气温"), row.get("风速"), row.get("降水量")))
    if problems:
        for p in problems:
            log("FAIL  " + p)
        log("⇒ 判红（上游本轮是通的 ⇒ 这一条不能算环境问题）")
        return 1
    log("⇒ ②③④ 内容级判据全部通过｜目标日期=%s｜MF_RefreshWeather 返回=%r"
        % (want, drv.get("run_return")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
