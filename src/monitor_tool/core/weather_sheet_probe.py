# -*- coding: utf-8 -*-
"""模板内容指纹识别与工作表 XML 读取（2026-12-30 A4b 自 module_autofill.py 抽出，纯搬移）。

职责：workbook/rels 解析表名→路径、sharedStrings/行文本读取（含 WPS 字符引用解码）、
天气/地理/缓存/配置表的内容指纹判定与分类。``module_autofill`` 再导出同名符号，
既有测试与内部调用入口不变。
"""
from __future__ import annotations

import html
import re

#: 天气表识别关键词（与宏侧 ``MF_IsAuxSheet`` 同口径：行1 表头命中 ≥2 个）
_WEATHER_KEYWORDS = ("天气", "气温", "城市", "降水量", "风速", "日照")

#: 判定「配置表里已经有天气配置块」的键（取几个代表即可）
_CONFIG_PROBE_KEYS = ("ENABLE_OPENMETEO", "COL_CITY", "API_PRIORITY")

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
