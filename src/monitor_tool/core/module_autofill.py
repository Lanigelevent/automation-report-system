# -*- coding: utf-8 -*-
"""模板**模块体检 + 自动补全**（离线 · 幂等 · 不碰 COM · 不吃图表）。

为什么需要这个模块（2026-10-22）
--------------------------------
用户提供的真实模板（``汇总表模板.xlsm`` + ``日报表模板.xlsx``）跑全量测试时暴露：
报告上**气温/天气/风速永远是空的**。根因不是宏坏了，而是**模板的天气模块不完整**：

===========================  ==================  ==================
模块                         仓库 UAT            用户模板
===========================  ==================  ==================
天气表（24 列表头）          ``天气查询`` ✓       ``Sheet1`` ✓（按内容指纹认得出）
天气 API 配置块              ``_WeatherConfig`` ✓  ``_WeatherConfig`` ✗
                              （75×6：API 开关/Key/列名映射）  （20×3：只是**开关表**）
``_GeoCache``（城市经纬度）   ✓                    ✗
``_WeatherCache``（天气缓存） ✓                    ✗
日报表天气区外链             ✓                    ✓
===========================  ==================  ==================

⇒ 宏按**表名**找 ``_WeatherConfig`` 读天气 API 配置 ⇒ 用户模板那张是**开关表**
⇒ 读不到 API 配置 ⇒ **拉不到天气** ⇒ 报告上那三格永远空。

而产品**已经有**识别能力（``core/template_recog.py`` 按内容定位 + 宏侧 ``MF_IsAuxSheet``）
⇒ 缺的只是最后一步：**发现缺了就补上**。

⇒ 本模块把「体检 → 报告缺失 → 自动补全」做成**产品能力**，并集成进面板
（面板上的「模板体检 / 自动补全」按钮 + 执行前自动体检）。

补全原则
--------
* **按内容指纹识别**（不是按表名）⇒ 用户改了表名照样认得出；
* **只补结构、不补密钥**：天气 API 的 Key/域名一律**留空**（不内置任何密钥），
  但把 **Open-Meteo（免费免 Key）** 打开并放在优先级链末尾 ⇒ 无密钥也能拉到天气；
* **不改已有内容**（配置块只**追加**，不覆盖用户已填的值）；
* **不擅自新建外链**：日报表没有指向汇总表的外链 ⇒ 如实报告，不动外链登记；
* **纯 zip 手术**：``openpyxl`` 一存盘就会把用户日报表的 40 个 chart / 24 个 drawing
  / 10 个 media / 10 个 externalLink **整包丢弃** ⇒ 本模块只改目标 XML，其余**逐字节**保留。
"""
from __future__ import annotations

import html
import os
import re
from typing import Any, Iterable

# 列号→列字母：§128 · N2 收敛到 `core/column_ref.py`（单一事实源，本模块只转发）。
# ⚠ 既有实现对本模块的输入恒 ≥1（行列都来自 ``enumerate(..., start=1)`` 与
#   ``ncols = max(..., default=1) or 1`` 兜底）⇒ 单源里「<1 抛错」那一支不会被触发。
from monitor_tool.core.column_ref import col_letter as _col_letter

# A-16①：整包读写 + **解压前大小闸**下沉到 `zip_entries`（受管模块只留调用；§187 结构拆分）
from monitor_tool.core.zip_entries import read_entries as _read_entries
from monitor_tool.core.zip_entries import write_entries as _write_entries

#: 兜底表名（**仅在认不出时用**；识别一律以内容指纹为准）
WEATHER_SHEET = "天气查询"
GEO_SHEET = "_GeoCache"
CACHE_SHEET = "_WeatherCache"
CONFIG_SHEET = "_WeatherConfig"

#: 「天气查询」表的 24 列表头（与生产汇总表一致 ⇒ 宏能按内容指纹认出来）
WEATHER_HEADERS = (
    "城市", "日期", "天气", "气温", "风速", "阵风", "降水量", "降雨量", "降雪量",
    "日出", "日落", "日照时长", "紫外线指数", "AQI", "PM2.5", "湿度", "气压",
    "能见度", "风向", "降水概率", "预警", "数据来源", "数据来源详情", "日志",
)
GEO_HEADERS = ("城市", "纬度", "经度")
CACHE_HEADERS = ("缓存键", "结果(JSON)")

#: 天气区标签 → 汇总表天气表的列字母（与生产日报表一致）
WEATHER_COL_FOR_TAG = {"气温": "D", "天气": "C", "风速": "E"}

#: 日报表天气区：标签格 → 值格（用户模板与生产日报表同版式）
DAILY_WEATHER_CELLS = (("B7", "C7", "气温"), ("B8", "C8", "天气"), ("B9", "C9", "风速"))

#: 天气表识别关键词（与宏侧 ``MF_IsAuxSheet`` 同口径：行1 表头命中 ≥2 个）
_WEATHER_KEYWORDS = ("天气", "气温", "城市", "降水量", "风速", "日照")

#: 天气地点的**缺省值**（2026-10-23 用户明确要求：测试统一用南京）。
#:
#: 宏按「城市 + 经纬度」查天气 ⇒ 城市格为空 ⇒ **查不到任何天气**（报告恒空）。
#: ⇒ 模板里没写城市时，本工具按**南京**补进地理缓存表，并**在日志里说明**
#: （城市不对时，用户自行填写天气表的城市格即可）。
DEFAULT_WEATHER_CITY = "南京"

#: 天气 API 配置骨架（**从 UAT 生产配置导出；密钥/域名一律留空**，不内置任何凭证）。
#: 顺序即写入顺序（宏按键名读，顺序不影响语义）。
WEATHER_CONFIG_ROWS: tuple[tuple[str, str, str], ...] = (
    ("ENABLE_CAIYUN", "true", "启用彩云天气（需填 CAIYUN_KEY）"),
    ("ENABLE_QWEATHER", "true", "启用和风天气（需填 QWEATHER_KEY + QWEATHER_HOST）"),
    ("ENABLE_SENIVERSE", "false", "启用心知天气（需填 SENIVERSE_KEY）"),
    ("ENABLE_OPENMETEO", "true", "启用 Open-Meteo（**免费免 Key**，兜底，建议保持开启）"),
    ("GAODE_KEY", "", "高德 Web 服务 Key（用于城市→经纬度批量地理编码）"),
    ("CAIYUN_KEY", "", "彩云天气付费 Key（支持未来 15 天及 AQI/预警）"),
    ("QWEATHER_KEY", "", "和风天气商业 Key（支持历史/未来 7 天天气 + 预警）"),
    ("SENIVERSE_KEY", "", "心知天气付费 Key（支持历史/未来天气及 AQI）"),
    ("QWEATHER_HOST", "", "和风天气商业授权域名（填写你的专用域名）"),
    ("API_PRIORITY", "CAIYUN,QWEATHER,SENIVERSE,OPENMETEO", "API 调用优先级（半角逗号分隔；失败的源自动跳过，最后落到 OPENMETEO 免费兜底）"),
    ("COL_CITY", "城市", "城市列名"),
    ("COL_DATE", "日期", "日期列名"),
    ("COL_TEMP", "气温", "气温列名（写入“最低温~最高温”）"),
    ("COL_SUNSHINE", "日照时长", "日照时长列名"),
    ("COL_WEATHER", "天气", "天气列名"),
    ("COL_WIND", "风速", "风速列名"),
    ("COL_GUST", "阵风", "风速列名"),
    ("COL_PRECIP", "降水量", "降水量列名"),
    ("COL_RAIN", "降雨量", "降雨量列名"),
    ("COL_SNOW", "降雪量", "降雪量列名"),
    ("COL_SUNRISE", "日出", "日出列名"),
    ("COL_SUNSET", "日落", "日落列名"),
    ("COL_UV", "紫外线指数", "紫外线指数列名"),
    ("COL_AQI", "AQI", "AQI 列名"),
    ("COL_PM25", "PM2.5", "PM2.5 列名"),
    ("COL_ALERT", "预警", "预警列名"),
    ("COL_SOURCE", "数据来源", "数据来源列名"),
    ("COL_SOURCE_DETAIL", "数据来源详情", "数据来源详情列名"),
    ("COL_LOG", "日志", "日志列名"),
    ("BOUND_T_MIN", "-60", "温度下限（℃）"),
    ("BOUND_T_MAX", "55", "温度上限（℃）"),
    ("BOUND_TEMP_DIFF_MAX", "40", "日温差最大值（℃）"),
    ("BOUND_WIND_MAX", "200", "最大风速（km/h）"),
    ("BOUND_UV_MAX", "20", "最大紫外线指数"),
    ("BOUND_AQI_MAX", "500", "AQI 上限"),
    ("DATE_FORMAT", "US", "日期格式（US=MM/DD/YYYY）"),
    ("SLEEP_GEO", "350", "地理编码间隔(ms)"),
    ("SLEEP_ROW", "60", "行处理间隔(ms)"),
    ("HTTP_TIMEOUT", "10000", "HTTP 超时(ms)"),
    ("MAX_RETRY", "2", "最大重试次数"),
    ("CLEAR_MODE", "contents", "清空模式（contents/full）"),
)

#: 判定「配置表里已经有天气配置块」的键（取几个代表即可）
_CONFIG_PROBE_KEYS = ("ENABLE_OPENMETEO", "COL_CITY", "API_PRIORITY")

_SHEET_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_WB_REL_TYPE = ("http://schemas.openxmlformats.org/officeDocument/2006/"
                "relationships/worksheet")
_CT_SHEET = ("application/vnd.openxmlformats-officedocument.spreadsheetml."
              "worksheet+xml")


def _sheet_names(blobs: dict[str, bytes]) -> list[str]:
    xml = blobs.get("xl/workbook.xml", b"").decode("utf-8", "replace")
    return re.findall(r'<sheet\b[^>]*\bname="([^"]*)"', xml)


def _sheet_path_by_name(blobs: dict[str, bytes], name: str) -> str | None:
    """表名 → 包内部件路径（读 workbook.xml + workbook.xml.rels）。"""
    wxml = blobs.get("xl/workbook.xml", b"").decode("utf-8", "replace")
    rxml = blobs.get("xl/_rels/workbook.xml.rels", b"").decode("utf-8", "replace")
    rid = None
    for m in re.finditer(r"<sheet\b[^>]*/?>", wxml):
        el = m.group(0)
        if re.search(r'\bname="%s"' % re.escape(name), el):
            r = re.search(r'r:id="([^"]+)"', el)
            rid = r.group(1) if r else None
            break
    if not rid:
        return None
    for m in re.finditer(r"<Relationship\b[^>]*/?>", rxml):
        el = m.group(0)
        if re.search(r'Id="%s"' % re.escape(rid), el):
            tgt = re.search(r'Target="([^"]+)"', el)
            if not tgt:
                return None
            t = tgt.group(1).lstrip("/")
            return t if t.startswith("xl/") else "xl/" + t
    return None


def _shared_strings(blobs: dict[str, bytes]) -> list[str]:
    out: list[str] = []
    if "xl/sharedStrings.xml" not in blobs:
        return out
    sxml = blobs["xl/sharedStrings.xml"].decode("utf-8", "replace")
    for si in re.findall(r"<si>(.*?)</si>", sxml, re.S):
        out.append(_unescape("".join(re.findall(r"<t[^>]*>(.*?)</t>", si, re.S))))
    return out


def _unescape(text: str) -> str:
    """解码 XML 实体（``&#22478;`` / ``&amp;`` …）。

    ⚠ **必须解码**（2026-10-23 真机实证 · 根因之二）
    ----------------------------------------------
    **WPS 保存的工作簿会把中文写成数字字符引用**（``<t>&#22478;&#24066;</t>``）
    ⇒ 不解码就拿到字面量 ``&#22478;&#24066;`` ⇒ **指纹关键词永远匹配不上**
    ⇒ 天气表/配置表认不出 ⇒ 补全**新建一张重复表**，把用户真正在用的那张
    **顶掉**（宏把天气写进空表 ⇒ 报告天气恒 0；配置认不出 ⇒ 城市读不出）。
    ⇒ 实测症状串：改名每轮都重做 + 「认不出是配置表」+ 城市='' + 天气 0。
    """
    return html.unescape(text)


def _row_texts(blobs: dict[str, bytes], sheet_file: str, row_no: int) -> list[str]:
    """读某张表**指定行**的文本（inline 字符串 + sharedStrings 引用）。

    ⚠ 取出的文本一律**经实体解码**（见 :func:`_unescape`）—— 否则 WPS 保存过的
    模板里中文是 ``&#xxxx;`` 形态，指纹匹配会全线失配。
    """
    xml = blobs.get(sheet_file, b"").decode("utf-8", "replace")
    shared = _shared_strings(blobs)
    row = re.search(r'<row[^>]*\br="%d"[^>]*>(.*?)</row>' % row_no, xml, re.S)
    if not row:
        return []
    out: list[str] = []
    for m in re.finditer(r"<c\b([^>]*)(?:/>|>(.*?)</c>)", row.group(1), re.S):
        attrs, body = m.group(1), (m.group(2) or "")
        t = re.search(r'\bt="([^"]+)"', attrs)
        v = re.search(r"<v>(.*?)</v>", body, re.S)
        if t and t.group(1) == "s" and v:
            try:
                out.append(shared[int(v.group(1))])
                continue
            except (ValueError, IndexError):
                pass
        if t and t.group(1) == "inlineStr":
            out.append(_unescape("".join(re.findall(r"<t[^>]*>(.*?)</t>", body, re.S))))
            continue
        if v:
            out.append(_unescape(v.group(1)))
    return out


def _first_row_texts(blobs: dict[str, bytes], sheet_file: str) -> list[str]:
    return _row_texts(blobs, sheet_file, 1)


def _max_row(blobs: dict[str, bytes], sheet_file: str) -> int:
    xml = blobs.get(sheet_file, b"").decode("utf-8", "replace")
    rows = [int(x) for x in re.findall(r'<row[^>]*\br="(\d+)"', xml)]
    return max(rows) if rows else 0


def _is_weather_sheet(header: list[str]) -> bool:
    """天气表指纹：行1 表头命中天气关键词 ≥2（与宏侧 ``MF_IsAuxSheet`` 同口径）。"""
    return sum(1 for h in header
               if any(k in str(h or "") for k in _WEATHER_KEYWORDS)) >= 2


def _weak_weather_candidates(blobs: dict[str, bytes],
                             roles: dict[str, str]) -> list[str]:
    """行 1 命中 **≥1** 个天气关键词、却**没被任何角色认领**的表名（A-16③ 拒补全闸门）。

    典型场景：用户的天气表被改过表头（只剩「城市/日期」两列）或那张工作表的 XML 受损
    ⇒ `_is_weather_sheet`（≥2 命中）认不出 ⇒ 旧行为会**再建一张空的天气表**
    ⇒ 宏写进空表、日报表读的还是原来那张（A-9「天气写进空表」的成因）。
    ⇒ 有弱候选时**拒绝新建**并把候选列出来（宁可让人看一眼，也不擅自造表）。

    ⚠ 必须排除**已被别的角色认领**的表（配置表标题里常含「天气查询系统配置表」，
    不排除就会把配置表当成"残缺的天气表"从而永远拒绝补全 —— 另一个方向的假红）。
    """
    claimed = set(roles.values())
    out: list[str] = []
    for nm in _sheet_names(blobs):
        if nm in claimed:
            continue
        sp = _sheet_path_by_name(blobs, nm)
        if not sp:
            continue
        hdr = _first_row_texts(blobs, sp)
        if _is_weather_sheet(hdr):
            continue
        hits = sum(1 for h in hdr if any(k in str(h or "") for k in _WEATHER_KEYWORDS))
        if hits >= 1:
            out.append(nm)
    return out


def _is_geo_sheet(header: list[str]) -> bool:
    s = "".join(str(h or "") for h in header)
    return "城市" in s and "纬度" in s


def _is_cache_sheet(header: list[str]) -> bool:
    s = "".join(str(h or "") for h in header)
    return "缓存键" in s or "结果(JSON)" in s


def _is_config_sheet(blobs: dict[str, bytes], sheet_file: str) -> bool:
    """是不是**配置表**？

    ⚠ 识别**放宽到前 5 行**（2026-10-22 实测踩过）：真实模板的配置表首行是
    「⚙️ 监测自动新增数据开关配置表（预置模板）」这类**标题**，第二行才是
    「配置项（请勿修改左侧键名）| 值 | 说明」；只扫首行 ⇒ 用户一改标题就认不出
    ⇒ 补全时又建**一张同名表**（重名 ⇒ Excel 打开即报错）。
    """
    for r in range(1, 6):
        s = "".join(str(h or "") for h in _row_texts(blobs, sheet_file, r))
        if ("配置项" in s or "监测自动新增数据开关配置表" in s
                or "天气查询系统配置表" in s):
            return True
    return False


def _has_weather_config(blobs: dict[str, bytes], sheet_file: str) -> bool:
    """该表里**是否已有天气 API 配置块**（按列 A 的键名判定）。"""
    keys = set()
    for r in range(1, min(_max_row(blobs, sheet_file), 400) + 1):
        for v in _row_texts(blobs, sheet_file, r)[:1]:
            if v:
                keys.add(str(v).strip())
    return any(k in keys for k in _CONFIG_PROBE_KEYS)


def _classify_sheets(blobs: dict[str, bytes]) -> dict[str, str]:
    """逐表按内容指纹分类 ⇒ {角色: 表名}（weather/geo/cache/config/unknown）。"""
    out: dict[str, str] = {}
    for nm in _sheet_names(blobs):
        sp = _sheet_path_by_name(blobs, nm)
        if not sp:
            continue
        hdr = _first_row_texts(blobs, sp)
        if _is_weather_sheet(hdr):
            out.setdefault("weather", nm)
        elif _is_geo_sheet(hdr):
            out.setdefault("geo", nm)
        elif _is_cache_sheet(hdr):
            out.setdefault("cache", nm)
        elif _is_config_sheet(blobs, sp):
            out.setdefault("config", nm)
    return out


# --------------------------------------------------------------------------- #
# 体检
# --------------------------------------------------------------------------- #
def external_link_targets(dblobs: dict[str, bytes]) -> list[tuple[int, str]]:
    """包内**所有外链** → ``[(外链序号, Target 的文件名)]``（**外链解析的唯一实现**）。

    ⚠ **单一事实源**：此前 `chart_rows.py` 与本模块各有一份**逻辑相同**的
    `_summary_link_index`（同名同逻辑、逐字近似）⇒ 改一处忘另一处 ⇒
    两边对"哪个外链指向汇总表"的判断可能悄悄分叉（本仓反复在治的**重复实现**病，
    §86 轮已在 COM 展平上治过同型）。⇒ 解析收敛到本函数，两边都用它。

    只取 **Target 的文件名**（basename）：外链 Target 常是**绝对路径**
    （`\\Users\\…\\汇总表.xlsm`），且盘符/目录会随拷贝变化 ⇒ 按全路径比必然落空。
    """
    out: list[tuple[int, str]] = []
    for n in sorted(x for x in dblobs if x.startswith("xl/externalLinks/_rels/")):
        m = re.search(r"externalLink(\d+)\.xml\.rels", n)
        if not m:
            continue
        txt = dblobs[n].decode("utf-8", "replace")
        for t in re.findall(r'Target="([^"]+)"', txt):
            base = os.path.basename(t.replace("\\", "/").rstrip("/"))
            if base:
                out.append((int(m.group(1)), base))
    return out


def _summary_link_index(dblobs: dict[str, bytes], tpl_name: str) -> int | None:
    """日报表里**指向本汇总表**的外链序号（公式里 ``[2]`` 的那个 2）。"""
    for idx, base in external_link_targets(dblobs):
        if base == tpl_name:
            return idx
    return None


def link_target_names(path: str) -> list[str]:
    """工作簿的**外链目标文件名**列表（纯 zip、零 COM；非 zip / 无外链 ⇒ 空列表）。

    用于**内容级识别**日报表：日报表**指向**汇总表 ⇒ 它的外链目标里有汇总表的文件名；
    而汇总表**不指向自己** ⇒ 这条判据在**构造上**就排除了「把汇总表当日报表」
    那条红线（误配的后果是 run_core 数据错位）。

    ⚠ 读不动的文件（**不是 zip**、被占用、已损坏）⇒ 返回**空列表**而不是抛错：
    判据是「有外链才算日报表」，读不动 ⇒ 判不了 ⇒ 不算（宁可漏认，不误认）。
    """
    try:
        _infos, dblobs = _read_entries(path)
    except Exception:  # noqa: BLE001 - 非 zip / 被占用 / 损坏 ⇒ 判不了就不算
        return []
    return [base for _idx, base in external_link_targets(dblobs)]


def points_to_any(path: str, names: Iterable[str]) -> bool:
    """这个工作簿是否**外链指向**给定文件名集合中的**任一个**（按文件名匹配）。"""
    want = {str(n) for n in names if n}
    if not want:
        return False
    return bool(want.intersection(link_target_names(path)))


def _daily_weather_formulas(dblobs: dict[str, bytes]) -> dict[str, str]:
    """日报表天气区三格**现有的公式**（{"C7": 公式, ...}）。"""
    out: dict[str, str] = {}
    for nm in _sheet_names(dblobs):
        sp = _sheet_path_by_name(dblobs, nm)
        if not sp:
            continue
        xml = dblobs[sp].decode("utf-8", "replace")
        for _label, value_cell, _tag in DAILY_WEATHER_CELLS:
            m = re.search(r'<c\b[^>]*\br="%s"[^>]*>(.*?)</c>' % value_cell, xml, re.S)
            if not m:
                continue
            f = re.search(r"<f[^>]*>(.*?)</f>", m.group(1), re.S)
            if f:
                out.setdefault(value_cell, f.group(1))
    return out


def _daily_weather_sheet(dblobs: dict[str, bytes]) -> tuple[str, str] | None:
    """日报表里含天气区标签格的那张表 ⇒ (表名, 部件路径)。"""
    for nm in _sheet_names(dblobs):
        sp = _sheet_path_by_name(dblobs, nm)
        if not sp:
            continue
        xml = dblobs[sp].decode("utf-8", "replace")
        if all(re.search(r'<c\b[^>]*\br="%s"' % label, xml)
               for label, _v, _t in DAILY_WEATHER_CELLS):
            return nm, sp
    return None


def inspect_modules(tpl_path: str, daily_path: str | None = None) -> dict[str, Any]:
    """体检：汇总表/日报表**缺哪些模块**（纯读盘，不改任何文件）。

    :return: ``{"tpl": {...}, "daily": {...}, "missing": [...], "ok": bool, ...}``
    """
    res: dict[str, Any] = {"tpl": {}, "daily": {}, "missing": [], "ok": True}
    if not os.path.isfile(tpl_path):
        res["ok"] = False
        res["missing"].append("汇总表文件不存在：%s" % os.path.basename(tpl_path))
        return res
    _infos, blobs = _read_entries(tpl_path)
    roles = _classify_sheets(blobs)
    res["tpl"] = roles
    res["tpl_has_weather_config"] = False
    if "config" in roles:
        sp = _sheet_path_by_name(blobs, roles["config"])
        res["tpl_has_weather_config"] = bool(sp and _has_weather_config(blobs, sp))
    if "weather" not in roles:
        res["missing"].append("汇总表·天气表（行1 含 城市/日期/天气/气温…）")
    if not res["tpl_has_weather_config"]:
        res["missing"].append("汇总表·天气 API 配置块（ENABLE_*/COL_*/API_PRIORITY 等）")
    if "geo" not in roles:
        res["missing"].append("汇总表·地理缓存表（城市/纬度/经度）")
    if "cache" not in roles:
        res["missing"].append("汇总表·天气缓存表（缓存键/结果(JSON)）")

    if daily_path:
        if not os.path.isfile(daily_path):
            res["ok"] = False
            res["missing"].append("日报表文件不存在：%s" % os.path.basename(daily_path))
            return res
        _i2, dblobs = _read_entries(daily_path)
        res["daily"] = _classify_sheets(dblobs)
        link_idx = _summary_link_index(dblobs, os.path.basename(tpl_path))
        res["daily_link_index"] = link_idx
        if link_idx is None:
            res["missing"].append("日报表→汇总表的工作簿外链（需人工修复，工具不擅自新建外链）")
        else:
            if not _daily_weather_formulas(dblobs):
                res["missing"].append("日报表·天气区外链公式（气温/天气/风速）")
    res["ok"] = not res["missing"]
    return res


# --------------------------------------------------------------------------- #
# 补全
# --------------------------------------------------------------------------- #
def _cell_inline(ref: str, text: str) -> str:
    esc = str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return '<c r="%s" t="inlineStr"><is><t>%s</t></is></c>' % (ref, esc)


def _build_sheet_xml(rows: list[list[str]]) -> bytes:
    """造一张最小工作表 XML（inline 字符串；无样式 ⇒ 用默认样式）。"""
    nrows = len(rows)
    ncols = max((len(r) for r in rows), default=1) or 1
    parts = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
             '<worksheet xmlns="%s">' % _SHEET_NS,
             '<dimension ref="A1:%s%d"/>' % (_col_letter(ncols), nrows),
             '<sheetData>']
    for r, cells in enumerate(rows, start=1):
        parts.append('<row r="%d">' % r)
        for c, val in enumerate(cells, start=1):
            parts.append(_cell_inline("%s%d" % (_col_letter(c), r), val))
        parts.append("</row>")
    parts.append("</sheetData></worksheet>")
    return "".join(parts).encode("utf-8")


def _update_dimension(xml: str, nrows: int, ncols: int) -> str:
    """同步 ``<dimension ref=...>``。

    ⚠ **必须同步**（2026-10-22 踩过）：追加了行却没改 dimension ⇒
    ``openpyxl`` 的**只读模式按 dimension 裁剪** ⇒ 读回只有旧行数
    （WPS/Excel 亦可能按 dimension 裁剪）⇒ 表现为"补全没生效"。
    """
    ref = "A1:%s%d" % (_col_letter(max(1, ncols)), max(1, nrows))
    if re.search(r"<dimension\b[^>]*/>", xml):
        return re.sub(r"<dimension\b[^>]*/>", '<dimension ref="%s"/>' % ref, xml, count=1)
    if "<dimension" not in xml:
        xml = re.sub(r"(<worksheet\b[^>]*>)", r'\1<dimension ref="%s"/>' % ref, xml, count=1)
    return xml


def _add_sheet(blobs: dict[str, bytes], name: str, rows: list[list[str]]) -> bool:
    """往工作簿里**加一张表**（改 workbook.xml / rels / [Content_Types].xml，其余不动）。

    :return: 是否真的加了（**同名已存在 ⇒ 不加**，否则 Excel 打开即报重名）
    """
    if name in _sheet_names(blobs):
        return False
    wxml = blobs["xl/workbook.xml"].decode("utf-8", "replace")
    rxml = blobs["xl/_rels/workbook.xml.rels"].decode("utf-8", "replace")
    ctxml = blobs["[Content_Types].xml"].decode("utf-8", "replace")

    used_sheet_ids = [int(x) for x in re.findall(r'\bsheetId="(\d+)"', wxml)]
    new_sheet_id = (max(used_sheet_ids) + 1) if used_sheet_ids else 1
    used_rids = [int(x) for x in re.findall(r'Id="rId(\d+)"', rxml)]
    new_rid = "rId%d" % ((max(used_rids) + 1) if used_rids else 1)
    n = 1
    while ("xl/worksheets/sheet%d.xml" % n) in blobs:
        n += 1
    new_file = "xl/worksheets/sheet%d.xml" % n
    blobs[new_file] = _build_sheet_xml(rows)

    sheet_el = '<sheet name="%s" sheetId="%d" r:id="%s"/>' % (name, new_sheet_id, new_rid)
    if "</sheets>" in wxml:
        wxml = wxml.replace("</sheets>", sheet_el + "</sheets>", 1)
    else:
        wxml = re.sub(r"<sheets\b([^>]*)/>", r"<sheets\1>%s</sheets>" % sheet_el, wxml, count=1)
    blobs["xl/workbook.xml"] = wxml.encode("utf-8")

    rel_el = ('<Relationship Id="%s" Type="%s" Target="worksheets/sheet%d.xml"/>'
              % (new_rid, _WB_REL_TYPE, n))
    rxml = rxml.replace("</Relationships>", rel_el + "</Relationships>", 1)
    blobs["xl/_rels/workbook.xml.rels"] = rxml.encode("utf-8")

    ct_el = ('<Override PartName="/%s" ContentType="%s"/>' % (new_file, _CT_SHEET))
    ctxml = ctxml.replace("</Types>", ct_el + "</Types>", 1)
    blobs["[Content_Types].xml"] = ctxml.encode("utf-8")
    return True


def _append_rows(blobs: dict[str, bytes], sheet_file: str,
                 rows: list[list[str]]) -> int:
    """往既有表的末尾**追加若干行**（inline 字符串；不改已有行）。

    :return: 实际追加的行数
    """
    if not rows:
        return 0
    xml = blobs[sheet_file].decode("utf-8", "replace")
    start = _max_row(blobs, sheet_file) + 1
    parts = []
    for i, cells in enumerate(rows):
        r = start + i
        parts.append('<row r="%d">' % r)
        for c, val in enumerate(cells, start=1):
            parts.append(_cell_inline("%s%d" % (_col_letter(c), r), val))
        parts.append("</row>")
    if "</sheetData>" in xml:
        xml = xml.replace("</sheetData>", "".join(parts) + "</sheetData>", 1)
    else:
        xml = xml.replace("<sheetData/>", "<sheetData>%s</sheetData>" % "".join(parts), 1)
    # ⚠ dimension 必须同步（否则只读解析按旧 dimension 裁剪 ⇒ 读不到新行）
    ncols = max((len(r) for r in rows), default=1) or 1
    xml = _update_dimension(xml, start + len(rows) - 1, ncols)
    blobs[sheet_file] = xml.encode("utf-8")
    return len(rows)


def _set_cell_formula(blobs: dict[str, bytes], sheet_file: str, ref: str,
                      formula: str) -> bool:
    """给某张表的某个格写**外链公式**（只改那一个 ``<c>``，其余不动）。"""
    xml = blobs[sheet_file].decode("utf-8", "replace")
    pat = re.compile(r'<c\b([^>]*)\br="%s"([^>]*)>(.*?)</c>' % re.escape(ref), re.S)
    m = pat.search(xml)
    if not m:
        return False
    attrs = re.sub(r'\st="[^"]*"', "", m.group(1) + m.group(2))
    style = re.search(r'\bs="(\d+)"', attrs)
    s_attr = (' s="%s"' % style.group(1)) if style else ""
    esc = formula.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    xml = xml[:m.start()] + ('<c r="%s"%s><f>%s</f></c>' % (ref, s_attr, esc)) + xml[m.end():]
    blobs[sheet_file] = xml.encode("utf-8")
    return True


def _rename_sheet(blobs: dict[str, bytes], old: str, new: str) -> bool:
    """把一张表改名（只改 workbook.xml 里的 ``name`` 属性）。"""
    wxml = blobs.get("xl/workbook.xml", b"").decode("utf-8", "replace")
    pat = re.compile(r'(<sheet\b[^>]*\bname=")%s(")' % re.escape(old))
    if not pat.search(wxml):
        return False
    wxml = pat.sub(lambda m: m.group(1) + new + m.group(2), wxml, count=1)
    blobs["xl/workbook.xml"] = wxml.encode("utf-8")
    return True


def _extlink_target_basename(rels_xml: str) -> str:
    """外链 rels 里 ``Target`` 的**文件名**（小写；取不到返回空串）。

    ``Target`` 形态多样：相对名（``汇总表模板.xlsm``）、盘根绝对
    （``file:///C:\\...\\汇总表模板.xlsm``）、甚至只是目录名（``动态图标``）
    ⇒ 统一只取最后一段文件名比对。
    """
    m = re.search(r'Target="([^"]*)"', rels_xml or "")
    if not m:
        return ""
    t = m.group(1).replace("\\", "/").rstrip("/")
    return t.split("/")[-1].lower()


def _rename_daily_refs(dblobs: dict[str, bytes], old: str, new: str,
                        tpl_name: str = "") -> int:
    """日报表里把**指向旧表名**的引用全换成新表名。

    ⚠ **三处必须同步改，缺一处外链就解析不到**（2026-10-23 实测踩过）
    ------------------------------------------------------------------
    ① **公式文本**：``[4]Sheet1!$C$2`` → ``[4]天气查询!$C$2``（工作表 XML）；
    ② **外链缓存表名清单**：``xl/externalLinks/externalLinkN.xml`` 的
       ``<sheetName val="Sheet1"/>``。这是外链**按名字**找表的依据
       （``<sheetDataSet>`` 用的是**索引** ``sheetId="N"``，改名不影响索引）
       ⇒ 只改公式不改它，WPS 解析不到该表 ⇒ 天气区读空。
    ③ **只改指向汇总表的那一条外链**（按 rels 的 ``Target`` 文件名判定），
       否则会把**别的**工作簿里的同名表也改掉（用户的日报表常有多条外链）。

    ⛔ **不再改 rels 的 ``Target``**：那是**工作簿文件路径**，不是表名
    （改它等于把外链指向别的文件）。

    :param tpl_name: 汇总表文件名（用于锁定第 ③ 步的那一条外链）。
    :return: 改了多少处
    """
    n = 0
    want = os.path.basename(tpl_name).lower() if tpl_name else ""
    for name in list(dblobs):
        if name.startswith("xl/worksheets/sheet"):
            txt = dblobs[name].decode("utf-8", "replace")
            # 只改「表名!」形态 ⇒ 不碰正文里恰好同名的文本
            if (old + "!") in txt:
                dblobs[name] = txt.replace(old + "!", new + "!").encode("utf-8")
                n += 1
        elif name.startswith("xl/externalLinks/externalLink") and name.endswith(".xml"):
            # 先确认这条外链指向的**就是**本次汇总表
            rels_name = name.replace("xl/externalLinks/", "xl/externalLinks/_rels/") + ".rels"
            rels = dblobs.get(rels_name)
            if rels is None or not want:
                continue
            if _extlink_target_basename(rels.decode("utf-8", "replace")) != want:
                continue
            txt = dblobs[name].decode("utf-8", "replace")
            pat = '<sheetName val="%s"/>' % old
            if pat in txt:
                dblobs[name] = txt.replace(pat, '<sheetName val="%s"/>' % new).encode("utf-8")
                n += 1
    return n


def unify_weather_sheet_name(tpl_path: str, daily_path: str | None = None) -> dict[str, Any]:
    """**统一天气表名**（让宏按名认表时不再歧义）。

    为什么必须做（2026-10-22 真机实证）
    ----------------------------------
    用户模板里的天气表叫 ``Sheet1``，而宏注入时会**再建一张同结构的** ``天气查询``
    ⇒ 宏按内容认表时**选中了空的那张** ⇒ 天气写进没人读的表
    ⇒ 日报表（外链指向 ``Sheet1``）读不到 ⇒ 报告上气温/天气/风速**恒为 0**。

    做法（**不删表**，只换名 ⇒ 零数据风险）：
      ① 已存在「天气查询」⇒ 把它改名成「天气查询_旧」；
      ② 把真正的那张（内容有城市/日期）改名成「天气查询」；
      ③ 日报表里指向旧名的**外链 Target 与公式**同步换成新名。
    """
    out: dict[str, Any] = {"renamed": [], "daily_refs": 0, "skipped": [], "errors": []}
    if not os.path.isfile(tpl_path):
        out["errors"].append("汇总表不存在")
        return out
    infos, blobs = _read_entries(tpl_path)
    roles = _classify_sheets(blobs)
    weather = roles.get("weather")
    if weather is None:
        out["skipped"].append("没有天气表（按内容指纹认不出）")
        return out
    if weather == WEATHER_SHEET:
        out["skipped"].append("天气表已是标准名「%s」" % WEATHER_SHEET)
        return out
    names = _sheet_names(blobs)
    if WEATHER_SHEET in names:
        spare = WEATHER_SHEET + "_旧"
        i = 2
        while spare in names:
            spare = "%s_旧%d" % (WEATHER_SHEET, i)
            i += 1
        if _rename_sheet(blobs, WEATHER_SHEET, spare):
            out["renamed"].append("「%s」→「%s」（宏建的那张，让位给有数据的那张）"
                                  % (WEATHER_SHEET, spare))
    if _rename_sheet(blobs, weather, WEATHER_SHEET):
        out["renamed"].append("「%s」→「%s」（真正有数据的那张，宏按名就能认到）"
                              % (weather, WEATHER_SHEET))
    else:
        out["errors"].append("改名为「%s」失败" % WEATHER_SHEET)
        return out
    _write_entries(tpl_path, infos, blobs)

    if daily_path and os.path.isfile(daily_path):
        _i2, dblobs = _read_entries(daily_path)
        out["daily_refs"] = _rename_daily_refs(dblobs, weather, WEATHER_SHEET,
                                               tpl_name=tpl_path)
        if out["daily_refs"]:
            _write_entries(daily_path, _i2, dblobs)
    return out


def _weather_city(blobs: dict[str, bytes], weather_name: str | None) -> str:
    """天气表第 2 行的**城市名**（宏按「城市 + 经纬度」查天气 ⇒ 没有城市就查不到）。"""
    if not weather_name:
        return ""
    sp = _sheet_path_by_name(blobs, weather_name)
    if not sp:
        return ""
    row2 = _row_texts(blobs, sp, 2)
    return row2[0].strip() if row2 else ""


def autofill(tpl_path: str, daily_path: str | None = None) -> dict[str, Any]:
    """**补全缺失模块**（幂等；只改必要部件；返回处置事实）。

    :return: ``{"created": [...], "appended": [...], "written_formulas": [...],
                  "skipped": [...], "errors": [...], "ok": bool}``
    """
    out: dict[str, Any] = {"created": [], "appended": [], "written_formulas": [],
                           "renamed": [], "skipped": [], "errors": [], "ok": True}
    if not os.path.isfile(tpl_path):
        out["ok"] = False
        out["errors"].append("汇总表不存在：%s" % tpl_path)
        return out
    # ⓪ 天气表名统一（**必须最先做**：宏按名认表，名不一致 ⇒ 天气写进没人读的表）
    uni = unify_weather_sheet_name(tpl_path, daily_path)
    # ⚠ 改名**不是**「跳过」：改名前后是两份不同的状态 ⇒ 单列一个 renamed 通道，
    #   否则运行日志会写「跳过：天气表改名：…」——用户读到的是"没做"，实际做了。
    out["renamed"] = list(uni.get("renamed") or [])
    out["daily_refs_renamed"] = uni.get("daily_refs", 0)
    infos, blobs = _read_entries(tpl_path)
    roles = _classify_sheets(blobs)
    changed = False

    # ① 天气表
    weather_name = roles.get("weather")
    if weather_name is None:
        # A-16③：**识别失败即拒绝补全**（旧行为「认不到就新建」正是 A-9 的成因）
        weak = _weak_weather_candidates(blobs, roles)
        if not _sheet_names(blobs):
            out["ok"] = False
            out["errors"].append(
                "汇总表里**读不出任何工作表名**（workbook.xml 损坏/被改写）"
                "⇒ 拒绝新建天气表（否则宏会写进空表、报告仍读原表）")
        elif weak:
            out["ok"] = False
            out["errors"].append(
                "汇总表里「像天气表却认不出」：%s（行1 命中天气关键词但结构不符）"
                "⇒ **拒绝新建天气表**（否则宏会写进空表、报告仍读原表）。"
                "请人工核对该表表头（至少要有「城市」+「天气」/「气温」/「风速」中的一项）。"
                % "、".join(weak[:4]))
        elif _add_sheet(blobs, WEATHER_SHEET,
                        [list(WEATHER_HEADERS), [""] * len(WEATHER_HEADERS)]):
            out["created"].append("汇总表·天气表（%d 列表头）" % len(WEATHER_HEADERS))
            weather_name = WEATHER_SHEET
            changed = True
        else:
            weather_name = WEATHER_SHEET

    # ② 天气 API 配置块（**追加**到认出的配置表里；不改用户已填的值）
    config_name = roles.get("config")
    has_cfg = False
    if config_name:
        sp = _sheet_path_by_name(blobs, config_name)
        has_cfg = bool(sp and _has_weather_config(blobs, sp))
    if not has_cfg:
        if config_name:
            sp = _sheet_path_by_name(blobs, config_name)
            if not sp:
                out["skipped"].append("汇总表·配置表部件路径找不到 ⇒ 未追加天气 API 配置")
                changed = True
            else:
                n = _append_rows(blobs, sp, [[k, v, c] for k, v, c in WEATHER_CONFIG_ROWS])
                out["appended"].append("汇总表·「%s」追加天气 API 配置 %d 项（密钥留空，"
                                       "Open-Meteo 免费兜底已开启）" % (config_name, n))
        elif _add_sheet(blobs, CONFIG_SHEET,
                        [["配置项名称（请勿修改）", "值", "说明"]] +
                        [[k, v, c] for k, v, c in WEATHER_CONFIG_ROWS]):
            out["created"].append("汇总表·配置表（%d 项天气 API 配置）"
                                  % len(WEATHER_CONFIG_ROWS))
        else:
            out["skipped"].append("汇总表里已存在同名「%s」但认不出是配置表 ⇒ 未补配置"
                                  % CONFIG_SHEET)
        changed = True

    # ③ 地理缓存 ④ 天气缓存
    # ⚠ 地理缓存**必须带城市行**（2026-10-22 真机实证）：宏按「城市 + 经纬度」查天气，
    #    只有表头没有城市 ⇒ 查不到 ⇒ 报告上气温/天气/风速恒为 0。
    #    ⚠ 城市为空 ⇒ 用**缺省城市**（南京）：宏按「城市 + 经纬度」查天气，
    #    城市空 ⇒ 一次网络请求都不会发 ⇒ 报告恒空；缺省值在下面的日志里**明说**，
    #    用户把天气表的城市格改成自己的城市即可（下一轮补全就按它走）。
    city = _weather_city(blobs, weather_name)
    if not city:
        city = DEFAULT_WEATHER_CITY
        out["skipped"].append("天气表里没有城市 ⇒ 地理缓存按**缺省城市 %r**补（"
                              "请在天气表城市格填自己的城市）" % city)
    if "geo" not in roles:
        if _add_sheet(blobs, GEO_SHEET, [list(GEO_HEADERS), [city, "", ""]]):
            out["created"].append("汇总表·地理缓存表（城市/纬度/经度，城市=%r）" % city)
            changed = True
    else:
        sp = _sheet_path_by_name(blobs, roles["geo"])
        if sp and not _row_texts(blobs, sp, 2):
            if _append_rows(blobs, sp, [[city, "", ""]]):
                out["appended"].append("汇总表·地理缓存表补城市行（城市=%r）" % city)
                changed = True
    if "cache" not in roles:
        if _add_sheet(blobs, CACHE_SHEET, [list(CACHE_HEADERS)]):
            out["created"].append("汇总表·天气缓存表（缓存键/结果(JSON)）")
            changed = True

    if changed:
        _write_entries(tpl_path, infos, blobs)
        infos, blobs = _read_entries(tpl_path)

    # ⑤ 日报表天气区外链
    if daily_path and os.path.isfile(daily_path):
        _i2, dblobs = _read_entries(daily_path)
        link_idx = _summary_link_index(dblobs, os.path.basename(tpl_path))
        if link_idx is None:
            out["skipped"].append("日报表没有指向本汇总表的工作簿外链 ⇒ 天气区公式无法落地"
                                  "（工具不擅自新建外链，请人工修复链接）")
        else:
            existing = _daily_weather_formulas(dblobs)
            found = _daily_weather_sheet(dblobs)
            if found is None:
                out["skipped"].append("日报表里找不到天气区（B7/B8/B9 标签格）⇒ 未写公式")
            else:
                nm, sp = found
                for _label, value_cell, tag in DAILY_WEATHER_CELLS:
                    if value_cell in existing:
                        continue
                    col = WEATHER_COL_FOR_TAG[tag]
                    f = "[%d]%s!$%s$2" % (link_idx, weather_name, col)
                    if _set_cell_formula(dblobs, sp, value_cell, f):
                        out["written_formulas"].append(
                            "%s!%s = =%s（%s）" % (nm, value_cell, f, tag))
                    else:
                        out["errors"].append("日报表 %s!%s 写入公式失败" % (nm, value_cell))
                if out["written_formulas"]:
                    _write_entries(daily_path, _i2, dblobs)
    out["ok"] = not out["errors"]
    return out
