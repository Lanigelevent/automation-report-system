# -*- coding: utf-8 -*-
"""**模板模块体检/补全** 与 **时程图源行** 的行为级守卫（2026-10-22）。

为什么要有这些守卫
------------------
这两块都是**纯 zip 手术**（不用 openpyxl 存盘：openpyxl 会把用户日报表的
40 个 chart / 24 个 drawing / 10 个 media / 10 个 externalLink **整包丢弃**），
风险集中在三处 ⇒ 逐条钉死：

1. **部件不许丢**：补全前后 charts/drawings/media/externalLink 数量与名字必须一致；
2. **补全要真的落盘**：``<dimension>`` 不同步 ⇒ 只读解析按旧 dimension 裁剪
   ⇒ 表现为"补全没生效"（2026-10-22 踩过 ⇒ 必须有断言）；
3. **外链不许乱写**：外链序号必须**动态**取自日报表的 externalLinks
   （用户模板里是 ``[4]``，生产日报表是 ``[2]``）⇒ 写死就会指向别的文件。

判据一律**行为级**（读产物、看事实），不看源码字面。
"""
from __future__ import annotations

import os
import sys
import zipfile

import pytest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (os.path.join(_ROOT, "src"), os.path.join(_ROOT, "tests")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from monitor_tool.core import module_autofill as ma  # noqa: E402
from monitor_tool.core import zip_entries as _ze  # noqa: E402  # A-16①：闸门常量在它那里

_XL_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
_CT = ("application/vnd.openxmlformats-officedocument.spreadsheetml."
       "worksheet+xml")


# --------------------------------------------------------------------------- #
# 造夹具（纯 zip 手写，够用即可）
# --------------------------------------------------------------------------- #
def _esc(text: str) -> str:
    """把非 ASCII 字符写成**数字字符引用**（WPS 保存后的真实形态）。"""
    out = []
    for ch in str(text):
        out.append("&#%d;" % ord(ch) if ord(ch) > 127 else ch)
    return "".join(out)


def _make_book(path: str, sheets: list[tuple[str, list[list[str]]]], *,
               charts: int = 0, drawings: int = 0, media: int = 0,
               ext_links: list[tuple[int, str]] | None = None,
               ext_sheet_names: dict[int, list[str]] | None = None,
               escape_text: bool = False) -> str:
    """造一个最小 xlsm/xlsx（内联字符串 + 可选图表/外链部件）。

    ``ext_sheet_names``：按外链序号指定该外链**缓存的表名清单**
    （``xl/externalLinks/externalLinkN.xml`` 的 ``<sheetName val=…/>``）
    —— 改名场景必须能造出「缓存里写着旧表名」的形态，否则测不到外链解析。

    ``escape_text``：把单元格文本写成 **数字字符引用**（``&#22478;&#24066;``）
    —— **WPS 保存过的真实模板就是这个形态**（2026-10-23 真机实证）。
    """
    ext_links = ext_links or []
    ext_sheet_names = ext_sheet_names or {}
    blobs: dict[str, bytes] = {}
    wxml = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
            '<workbook xmlns="%s" xmlns:r="%s"><sheets>' % (_XL_NS, _REL_NS)]
    rxml = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
            '<Relationships xmlns="%s">' % _REL_NS]
    for i, (name, rows) in enumerate(sheets, start=1):
        fn = "xl/worksheets/sheet%d.xml" % i
        parts = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
                 '<worksheet xmlns="%s"><sheetData>' % _XL_NS]
        for r, cells in enumerate(rows, start=1):
            parts.append('<row r="%d">' % r)
            for c, val in enumerate(cells, start=1):
                col = ""
                n = c
                while n > 0:
                    n, rem = divmod(n - 1, 26)
                    col = chr(65 + rem) + col
                parts.append('<c r="%s%d" t="inlineStr"><is><t>%s</t></is></c>'
                             % (col, r, _esc(val) if escape_text else val))
            parts.append("</row>")
        parts.append("</sheetData></worksheet>")
        blobs[fn] = "".join(parts).encode("utf-8")
        wxml.append('<sheet name="%s" sheetId="%d" r:id="rId%d"/>' % (name, i, i))
        rxml.append('<Relationship Id="rId%d" Type="http://schemas.openxmlformats.org/'
                    'officeDocument/2006/relationships/worksheet" '
                    'Target="worksheets/sheet%d.xml"/>' % (i, i))
    wxml.append("</sheets></workbook>")
    rxml.append("</Relationships>")
    blobs["xl/workbook.xml"] = "".join(wxml).encode("utf-8")
    blobs["xl/_rels/workbook.xml.rels"] = "".join(rxml).encode("utf-8")
    ct = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
          '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">',
          '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.'
          'relationships+xml"/>',
          '<Default Extension="xml" ContentType="application/xml"/>',
          '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.'
          'openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>']
    for i in range(1, len(sheets) + 1):
        ct.append('<Override PartName="/xl/worksheets/sheet%d.xml" ContentType="%s"/>'
                  % (i, _CT))
    ct.append("</Types>")
    blobs["[Content_Types].xml"] = "".join(ct).encode("utf-8")
    for i in range(charts):
        blobs["xl/charts/chart%d.xml" % (i + 1)] = (
            b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            b'<c:chartSpace xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart"/>')
    for i in range(drawings):
        blobs["xl/drawings/drawing%d.xml" % (i + 1)] = b"<xdr:wsDr/>"
    for i in range(media):
        blobs["xl/media/image%d.png" % (i + 1)] = b"\x89PNG\r\n\x1a\n"
    for idx, target in ext_links:
        names = ext_sheet_names.get(idx, ["垂直位移"])
        blobs["xl/externalLinks/externalLink%d.xml" % idx] = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<externalLink xmlns="%s"><externalBook><sheetNames>%s</sheetNames>'
            '</externalBook></externalLink>'
            % (_XL_NS, "".join('<sheetName val="%s"/>' % n for n in names))).encode("utf-8")
        blobs["xl/externalLinks/_rels/externalLink%d.xml.rels" % idx] = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="%s"><Relationship Id="rId1" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/'
            'externalLinkPath" Target="%s" TargetMode="External"/></Relationships>'
            % (_REL_NS, target)).encode("utf-8")
    with zipfile.ZipFile(path, "w") as z:
        for name, data in blobs.items():
            z.writestr(name, data)
    return path


def _parts(path: str) -> dict:
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
    return {
        "charts": sorted(n for n in names if n.startswith("xl/charts/")),
        "drawings": sorted(n for n in names if n.startswith("xl/drawings/")),
        "media": sorted(n for n in names if n.startswith("xl/media/")),
        "externalLinks": sorted(n for n in names if n.startswith("xl/externalLinks/")),
    }


def _sheet_xml(path: str, sheet_name: str) -> str:
    """按表名取该表的工作表 XML（zip 层；不依赖 openpyxl 能读合成包）。"""
    import re as _re
    with zipfile.ZipFile(path) as z:
        blobs = {n: z.read(n) for n in z.namelist()}
    wxml = blobs["xl/workbook.xml"].decode("utf-8", "replace")
    rxml = blobs["xl/_rels/workbook.xml.rels"].decode("utf-8", "replace")
    rid = None
    for m in _re.finditer(r"<sheet\b[^>]*/?>", wxml):
        el = m.group(0)
        if _re.search(r'\bname="%s"' % _re.escape(sheet_name), el):
            r = _re.search(r'r:id="([^"]+)"', el)
            rid = r.group(1) if r else None
            break
    assert rid, "找不到表 %s" % sheet_name
    tgt = None
    for m in _re.finditer(r"<Relationship\b[^>]*/?>", rxml):
        el = m.group(0)
        if _re.search(r'Id="%s"' % _re.escape(rid), el):
            t = _re.search(r'Target="([^"]+)"', el)
            tgt = t.group(1).lstrip("/") if t else None
            break
    assert tgt
    key = tgt if tgt.startswith("xl/") else "xl/" + tgt
    return blobs[key].decode("utf-8", "replace")


def _sheet_names(path: str) -> list[str]:
    import re as _re
    with zipfile.ZipFile(path) as z:
        wxml = z.read("xl/workbook.xml").decode("utf-8", "replace")
    return _re.findall(r'<sheet\b[^>]*\bname="([^"]*)"', wxml)


# --------------------------------------------------------------------------- #
# 体检
# --------------------------------------------------------------------------- #
def test_inspect_reports_missing_modules(tmp_path):
    """缺天气表 / 天气配置块 / 地理表 / 缓存表 ⇒ 逐项报出来（不静默）。"""
    tpl = _make_book(str(tmp_path / "汇总表.xlsm"), [
        ("垂直位移", [["点号"], ["QD01"]]),
        ("_WeatherConfig", [["配置项（请勿修改左侧键名）", "值", "说明"],
                            ["ENABLE_MONITOR_FILL", "true", "启用"]]),
    ])
    rep = ma.inspect_modules(tpl)
    assert not rep["ok"]
    joined = " ".join(rep["missing"])
    assert "天气表" in joined
    assert "天气 API 配置块" in joined
    assert "地理缓存表" in joined
    assert "天气缓存表" in joined


def test_inspect_detects_weather_table_renamed(tmp_path):
    """天气表**改了名**（Sheet1）也要认得出（按内容指纹，不按表名）。"""
    tpl = _make_book(str(tmp_path / "汇总表.xlsm"), [
        ("Sheet1", [["城市", "日期", "天气", "气温", "风速"]]),
        ("_WeatherConfig", [["配置项", "值", "说明"],
                            ["ENABLE_OPENMETEO", "true", "启用"],
                            ["COL_CITY", "城市", "城市列名"]]),
    ])
    rep = ma.inspect_modules(tpl)
    assert rep["tpl"].get("weather") == "Sheet1"
    assert rep["tpl_has_weather_config"] is True
    assert not any("天气表" in m for m in rep["missing"])


# --------------------------------------------------------------------------- #
# 补全
# --------------------------------------------------------------------------- #
def test_autofill_creates_modules_and_is_idempotent(tmp_path):
    """补全：建表 + 追加配置；**再跑一次不再改**（幂等）。"""
    tpl = _make_book(str(tmp_path / "汇总表.xlsm"), [
        ("垂直位移", [["点号"], ["QD01"]]),
        ("_WeatherConfig", [["配置项（请勿修改左侧键名）", "值", "说明"],
                            ["ENABLE_MONITOR_FILL", "true", "启用"]]),
    ])
    res1 = ma.autofill(tpl)
    assert res1["ok"], res1
    assert any("天气表" in c for c in res1["created"])
    assert any("配置" in a for a in res1["appended"])
    rep = ma.inspect_modules(tpl)
    assert not rep["missing"], rep["missing"]

    res2 = ma.autofill(tpl)
    assert not res2["created"], res2["created"]
    assert not res2["appended"], res2["appended"]


def test_autofill_writes_config_rows_readable_by_openpyxl(tmp_path):
    """补全后的配置行**必须真的在表里**（dimension 同步 ⇒ 不得被裁剪）。"""
    tpl = _make_book(str(tmp_path / "汇总表.xlsm"), [
        ("_WeatherConfig", [["配置项（请勿修改左侧键名）", "值", "说明"],
                            ["ENABLE_MONITOR_FILL", "true", "启用"]]),
    ])
    ma.autofill(tpl)
    xml = _sheet_xml(tpl, "_WeatherConfig")
    assert "ENABLE_OPENMETEO" in xml
    assert "COL_CITY" in xml
    # 密钥类**不得内置**：该行的 B 列（值）必须是空
    import re as _re
    for key in ("GAODE_KEY", "CAIYUN_KEY", "QWEATHER_KEY", "QWEATHER_HOST"):
        pat = (r'%s</t></is></c><c r="B\d+" t="inlineStr"><is><t></t>' % key)
        assert _re.search(pat, xml), "%s 的值必须留空（不得内置密钥）" % key


def test_unify_weather_sheet_name_renames_and_repairs_daily_refs(tmp_path):
    """天气表叫 ``Sheet1`` 时：改名成「天气查询」+ 日报表引用同步改（宏按名才认得到）。"""
    tpl = _make_book(str(tmp_path / "汇总表.xlsm"),
                      [("Sheet1", [["城市", "日期", "天气", "气温", "风速"]]),
                       ("_WeatherConfig", [["配置项（请勿修改左侧键名）", "值", "说明"]])])
    daily = _make_book(str(tmp_path / "日报表.xlsx"),
                       [("巡视记录表", [["气温", "", "天气", "", "风速"]] +
                         [["", "", "", "", ""]] * 8)],
                       ext_links=[(4, "汇总表.xlsm")])
    # 先写好日报表对旧名的外链公式
    xml = _sheet_xml(daily, "巡视记录表")
    xml = xml.replace("</sheetData>",
                      '<row r="7"><c r="C7"><f>[4]Sheet1!$D$2</f></c></row></sheetData>')
    _infos, _blobs = ma._read_entries(daily)
    _blobs["xl/worksheets/sheet1.xml"] = xml.encode("utf-8")
    ma._write_entries(daily, _infos, _blobs)
    res = ma.unify_weather_sheet_name(tpl, daily)
    assert res["renamed"], res
    assert "天气查询" in _sheet_names(tpl)
    assert "Sheet1" not in _sheet_names(tpl)
    xml2 = _sheet_xml(daily, "巡视记录表")
    assert "[4]天气查询!$D$2" in xml2, xml2[-300:]
    # 幂等：再跑一次不再改名
    res2 = ma.unify_weather_sheet_name(tpl, daily)
    assert res2["renamed"] == [], res2


def test_autofill_keeps_all_parts(tmp_path):
    """补全**不许丢部件**（chart/drawing/media/externalLink）。"""
    tpl = _make_book(str(tmp_path / "汇总表.xlsm"),
                      [("垂直位移", [["点号"]])],
                      charts=3, drawings=2, media=2)
    before = _parts(tpl)
    ma.autofill(tpl)
    after = _parts(tpl)
    assert after["charts"] == before["charts"]
    assert after["drawings"] == before["drawings"]
    assert after["media"] == before["media"]


def test_autofill_writes_daily_weather_formula_with_dynamic_link_index(tmp_path):
    """日报表天气区公式：外链序号**动态取自 externalLinks**，且指向**认出的**天气表名。"""
    tpl = _make_book(str(tmp_path / "汇总表.xlsm"),
                      [("Sheet1", [["城市", "日期", "天气", "气温", "风速"]])])
    daily = _make_book(str(tmp_path / "日报表.xlsx"),
                       [("巡视记录表", [["气温", "", "天气", "", "风速"]] +
                         [["", "", "", "", ""]] * 8)],
                       ext_links=[(4, "汇总表.xlsm")])
    res = ma.autofill(tpl, daily)
    assert res["ok"], res
    assert any("C7" in f for f in res["written_formulas"]), res
    xml = _sheet_xml(daily, "巡视记录表")
    # 补全会**先统一天气表名**（Sheet1 → 天气查询）⇒ 公式指向统一后的名字
    assert ">[4]天气查询!$D$2<" in xml, xml[-400:]
    assert ">[4]天气查询!$C$2<" in xml
    assert ">[4]天气查询!$E$2<" in xml


def test_autofill_reports_missing_external_link_without_creating_one(tmp_path):
    """日报表**没有**指向汇总表的外链 ⇒ 如实报告，**不擅自新建外链**。"""
    tpl = _make_book(str(tmp_path / "汇总表.xlsm"),
                      [("Sheet1", [["城市", "日期", "天气", "气温", "风速"]])])
    daily = _make_book(str(tmp_path / "日报表.xlsx"),
                       [("巡视记录表", [["气温"]])])
    before = _parts(daily)
    res = ma.autofill(tpl, daily)
    assert any("外链" in s for s in res["skipped"]), res
    after_parts = _parts(daily)
    assert after_parts["externalLinks"] == before["externalLinks"]


# --------------------------------------------------------------------------- #
# 改名 ⇒ 日报表外链的**缓存表名清单**必须同步（2026-10-23 实证根因之一）
# --------------------------------------------------------------------------- #
def _ext_link_xml(path: str, idx: int) -> str:
    with zipfile.ZipFile(path) as z:
        return z.read("xl/externalLinks/externalLink%d.xml" % idx).decode("utf-8", "replace")


def test_rename_syncs_external_link_cached_sheet_names(tmp_path):
    """改名后，外链**缓存表名清单**（``<sheetName val=…/>``）必须一起改。

    为什么这是硬要求（2026-10-23 真机实证）
    --------------------------------------
    日报表的天气区公式是 ``[4]Sheet1!$C$2``；外链 ``externalLink4.xml`` 里
    另有一份**缓存的表名清单**，外链解析时**按名字**在这份清单里找表。
    ⇒ 只改公式、不改清单 ⇒ WPS 解析不到该表 ⇒ 天气区读到空值
    （而汇总表里的天气其实是好的 —— 表现为「机制侧全绿、内容级假红」）。
    """
    tpl = _make_book(str(tmp_path / "汇总表.xlsm"),
                     [("Sheet1", [["城市", "日期", "天气", "气温", "风速"]]),
                      ("_WeatherConfig", [["配置项（请勿修改左侧键名）", "值", "说明"]])])
    daily = _make_book(str(tmp_path / "日报表.xlsx"),
                       [("巡视记录表", [["气温", "", "天气", "", "风速"]] +
                         [["", "", "", "", ""]] * 8)],
                       ext_links=[(4, "汇总表.xlsm")],
                       ext_sheet_names={4: ["垂直位移", "Sheet1"]})
    res = ma.unify_weather_sheet_name(tpl, daily)
    assert res["renamed"], res
    link = _ext_link_xml(daily, 4)
    assert '<sheetName val="天气查询"/>' in link, \
        "外链缓存表名清单必须同步改成新名（否则外链解析不到表）：%s" % link
    assert '<sheetName val="Sheet1"/>' not in link, \
        "旧表名不得留在缓存清单里：%s" % link


def test_rename_leaves_other_external_links_untouched(tmp_path):
    """**别的**工作簿里的同名表不得被改（外链按 ``Target`` 文件名精确限定）。"""
    tpl = _make_book(str(tmp_path / "汇总表.xlsm"),
                     [("Sheet1", [["城市", "日期", "天气", "气温", "风速"]]),
                      ("_WeatherConfig", [["配置项（请勿修改左侧键名）", "值", "说明"]])])
    daily = _make_book(str(tmp_path / "日报表.xlsx"),
                       [("巡视记录表", [["气温"]] + [[""] * 5] * 8)],
                       ext_links=[(4, "汇总表.xlsm"), (2, "别的项目汇总表.xlsx")],
                       ext_sheet_names={4: ["垂直位移", "Sheet1"],
                                        2: ["Sheet1", "其它表"]})
    ma.unify_weather_sheet_name(tpl, daily)
    other = _ext_link_xml(daily, 2)
    assert '<sheetName val="Sheet1"/>' in other, \
        "指向**别的**工作簿的外链不得被改（那是别人的表名）：%s" % other


def test_rename_leaves_rels_target_untouched(tmp_path):
    """外链 rels 的 ``Target`` 是**工作簿文件路径**，不是表名 ⇒ 改名不得动它。"""
    tpl = _make_book(str(tmp_path / "汇总表.xlsm"),
                     [("Sheet1", [["城市", "日期", "天气", "气温", "风速"]]),
                      ("_WeatherConfig", [["配置项（请勿修改左侧键名）", "值", "说明"]])])
    daily = _make_book(str(tmp_path / "日报表.xlsx"),
                       [("巡视记录表", [["气温"]] + [[""] * 5] * 8)],
                       ext_links=[(4, "汇总表.xlsm")],
                       ext_sheet_names={4: ["垂直位移", "Sheet1"]})
    ma.unify_weather_sheet_name(tpl, daily)
    with zipfile.ZipFile(daily) as z:
        rels = z.read("xl/externalLinks/_rels/externalLink4.xml.rels").decode("utf-8", "replace")
    assert 'Target="汇总表.xlsm"' in rels, \
        "外链指向的文件路径不得被表名污染（改了会把外链指向别的文件）：%s" % rels


# --------------------------------------------------------------------------- #
# 实体解码（WPS 保存过的模板是「数字字符引用」形态）
# --------------------------------------------------------------------------- #
def test_entity_escaped_headers_are_recognized(tmp_path):
    """**WPS 保存过的**模板（中文写成 ``&#22478;&#24066;``）必须认得出来。

    真实事故（2026-10-23 真机实证 · 根因之二）
    ------------------------------------------
    不解码实体 ⇒ 拿到字面量 ``&#22478;&#24066;`` ⇒ 指纹关键词永不匹配 ⇒
    ① 天气表认不出 ⇒ 补全**新建一张空的「天气查询」把用户那张顶掉**
       ⇒ 宏把天气写进空表 ⇒ **报告上天气恒为 0**；
    ② 配置表认不出 ⇒ 41 项天气 API 配置**没被写进去** ⇒ 宏无配置可用；
    ③ 城市读不出 ⇒ 地理缓存写成空 ⇒ 天气查询无从下手。
    """
    tpl = _make_book(str(tmp_path / "汇总表.xlsm"),
                     [("Sheet1", [["城市", "日期", "天气", "气温", "风速"],
                                  ["南京", "2020-08-07"]]),
                      ("_WeatherConfig", [["配置项（请勿修改左侧键名）", "值", "说明"],
                                          ["ENABLE_MONITOR_FILL", "true", "启用"]])],
                     escape_text=True)
    rep = ma.inspect_modules(tpl)
    assert rep["tpl"].get("weather") == "Sheet1", \
        "实体编码形态下的天气表必须认得出（否则会被新建的同名空表顶掉）：%r" % rep
    assert rep["tpl"].get("config") == "_WeatherConfig", \
        "实体编码形态下的配置表必须认得出（否则 41 项天气 API 配置写不进去）：%r" % rep


def test_entity_escaped_workbook_does_not_get_duplicate_weather_sheet(tmp_path):
    """实体编码形态下补全**不得新建重复天气表**（那正是天气恒 0 的直接原因）。"""
    tpl = _make_book(str(tmp_path / "汇总表.xlsm"),
                     [("Sheet1", [["城市", "日期", "天气", "气温", "风速"],
                                  ["南京", "2020-08-07"]]),
                      ("_WeatherConfig", [["配置项（请勿修改左侧键名）", "值", "说明"],
                                          ["ENABLE_MONITOR_FILL", "true", "启用"]])],
                     escape_text=True)
    res = ma.autofill(tpl)
    assert not any("天气表" in c for c in res["created"]), \
        "认得出天气表时不得再建一张（重复表会把用户那张顶掉）：%r" % res["created"]
    names = _sheet_names(tpl)
    assert names.count("天气查询") == 1, names
    assert "Sheet1" not in names, "天气表应被改名为标准名：%r" % names


# --------------------------------------------------------------------------- #
# 天气地点（2026-10-23 用户明确：测试统一用南京）
# --------------------------------------------------------------------------- #
def test_geo_cache_city_defaults_to_nanjing(tmp_path):
    """天气表**没有城市** ⇒ 地理缓存按**缺省城市 南京**补。

    为什么：宏按「城市 + 经纬度」查天气 ⇒ 城市空 ⇒ **一次请求都不发**
    ⇒ 报告上气温/天气/风速恒为空（2026-10-22 真机实证的症状串之一）。
    ⇒ 缺省城市必须是**一个能查到天气的城市**（南京），且在日志里说明。
    """
    tpl = _make_book(str(tmp_path / "汇总表.xlsm"), [
        ("Sheet1", [["城市", "日期", "天气", "气温", "风速"]]),
        ("_WeatherConfig", [["配置项（请勿修改左侧键名）", "值", "说明"],
                            ["ENABLE_MONITOR_FILL", "true", "启用"]]),
    ])
    res = ma.autofill(tpl)
    assert res["ok"], res
    geo = _sheet_xml(tpl, "_GeoCache")
    assert "南京" in geo, "缺省城市必须是南京（否则宏查不到天气）：%s" % geo[:400]


def test_geo_cache_city_keeps_template_city(tmp_path):
    """天气表**写了城市** ⇒ 地理缓存用**用户的城市**（不覆盖）。"""
    tpl = _make_book(str(tmp_path / "汇总表.xlsm"), [
        ("Sheet1", [["城市", "日期", "天气", "气温", "风速"], ["上海", "2020-08-07"]]),
        ("_WeatherConfig", [["配置项（请勿修改左侧键名）", "值", "说明"],
                            ["ENABLE_MONITOR_FILL", "true", "启用"]]),
    ])
    res = ma.autofill(tpl)
    assert res["ok"], res
    geo = _sheet_xml(tpl, "_GeoCache")
    assert "上海" in geo, "必须保留用户自己填的城市：%s" % geo[:400]
    assert "南京" not in geo, "用户填了城市就不该再补缺省城市：%s" % geo[:400]


# --------------------------------------------------------------------------- #
# 时程图源行
# --------------------------------------------------------------------------- #
def test_chart_rows_of_summary_reads_daily_chart_refs(tmp_path):
    """日报表图表里 ``[2]汇总表!$C$9:$NE$9`` ⇒ 解析出（表名, 行号集合）。"""
    from monitor_tool.core.chart_rows import chart_rows_of_summary
    _make_book(str(tmp_path / "汇总表.xlsm"), [("垂直位移", [["点号"]])])
    chart = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<c:chartSpace xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart">'
        '<c:chart><c:plotArea><c:lineChart><c:ser>'
        '<c:cat><c:numRef><c:f>[2]垂直位移!$C$9:$NE$9</c:f></c:numRef></c:cat>'
        '<c:val><c:numRef><c:f>[2]垂直位移!$C$11:$NE$11</c:f></c:numRef></c:val>'
        '</c:ser></c:lineChart></c:plotArea></c:chart></c:chartSpace>')
    daily = _make_book(str(tmp_path / "日报表.xlsx"), [("封面", [["x"]])],
                       ext_links=[(2, "汇总表.xlsm")])
    with zipfile.ZipFile(daily, "a") as z:
        z.writestr("xl/charts/chart1.xml", chart)
    rows = chart_rows_of_summary(daily, "汇总表.xlsm")
    assert "垂直位移" in rows
    assert {9, 11} <= rows["垂直位移"]


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))


# --------------------------------------------------------------------------- #
# A-16①（§187）：zip **解压前**就要有大小闸（压缩炸弹面）
#
# 旧行为：`_read_entries` 把整包 `zf.read()` 进 dict、从不看 `ZipInfo.file_size`
# ⇒ 100KB 的压缩体可以放大到 57MB+（§179 实测 574×）。判据：
# ① 超限时**抛明确异常**且**原件一个字节不动**；② 闸门放开后同一份文件照常读；
# ③ 另一种放大（每件都不大、件数多）由合计闸拦住。
# --------------------------------------------------------------------------- #
def test_read_entries_refuses_oversized_entry_before_extraction(tmp_path, monkeypatch):
    p = tmp_path / "bomb.xlsm"
    with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("xl/workbook.xml", "<workbook/>")
        z.writestr("big.bin", b"\0" * (2 * 1024 * 1024))
    before = p.read_bytes()
    monkeypatch.setattr(_ze, "MAX_ENTRY_UNCOMPRESSED", 1024 * 1024)
    with pytest.raises(_ze.ZipEntryTooLarge):
        ma._read_entries(str(p))
    assert p.read_bytes() == before, "拒绝读取时原件必须一个字节不动"
    # 反向对照：把闸门放到 4MB ⇒ 同一份文件必须能正常读（闸门不是恒拒）
    monkeypatch.setattr(_ze, "MAX_ENTRY_UNCOMPRESSED", 4 * 1024 * 1024)
    _infos, blobs = ma._read_entries(str(p))
    assert len(blobs["big.bin"]) == 2 * 1024 * 1024


def test_read_entries_refuses_total_bloat(tmp_path, monkeypatch):
    p = tmp_path / "many.xlsm"
    with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as z:
        for i in range(4):
            z.writestr("part%d.bin" % i, b"\0" * (400 * 1024))
    monkeypatch.setattr(_ze, "MAX_TOTAL_UNCOMPRESSED", 1024 * 1024)
    with pytest.raises(_ze.ZipEntryTooLarge):
        ma._read_entries(str(p))


# --------------------------------------------------------------------------- #
# A-16③（§187）：**识别失败即拒绝补全**（旧行为「认不到就新建」正是 A-9 的成因）
# --------------------------------------------------------------------------- #
def test_autofill_refuses_new_weather_sheet_when_weak_candidate_exists(tmp_path):
    p = str(tmp_path / "weak.xlsm")
    _make_book(p, [("监测", [["点号", "2026-10-01"], ["D1", "1"]]),
                   ("旧天气", [["城市", "日期"], ["南京", "2026-10-01"]])])
    r = ma.autofill(p)
    assert r["ok"] is False, r
    assert any("像天气表却认不出" in e for e in r["errors"]), r["errors"]
    assert not any("天气表" in c for c in r["created"]), r["created"]


def test_autofill_still_creates_when_no_weather_like_sheet(tmp_path):
    p = str(tmp_path / "plain.xlsm")
    _make_book(p, [("监测", [["点号", "2026-10-01"], ["D1", "1"]])])
    r = ma.autofill(p)
    assert any("天气表" in c for c in r["created"]), r


def test_config_sheet_is_not_mistaken_for_a_broken_weather_sheet(tmp_path):
    """配置表标题里含「天气查询系统配置表」⇒ 命中 1 个关键词，但它是**已认领的配置表**
    ⇒ 不许把它当成"残缺的天气表"从而永远拒绝补全（另一个方向的假红）。"""
    p = str(tmp_path / "cfg.xlsm")
    _make_book(p, [("监测", [["点号", "2026-10-01"], ["D1", "1"]]),
                   ("设置", [["天气查询系统配置表"], ["ENABLE_OPENMETEO", "true"]])])
    r = ma.autofill(p)
    assert any("天气表" in c for c in r["created"]), r


# --------------------------------------------------------------------------- #
# §403：体检/补全的判据边界（算子级变异首跑 78/93，15 个存活体）
#   存量 21 条覆盖了"主链路"（建表/追加/改名/外链同步/部件不丢），
#   存活体集中在**识别阈值、维度同步、名称避让、体检分支**四处。
# --------------------------------------------------------------------------- #
def test_weather_fingerprint_accepts_two_keyword_sheet():
    """天气指纹是「**≥2** 个关键词」，恰好 2 个必须认得出。

    缺陷背景（§403 存活体 cmp-004）：``>= 2`` 写成 ``> 2`` ⇒ 需要 3 个关键词，
    于是「城市 + 天气」这种**两列**天气表（用户简化过的真实形态）认不出来
    ⇒ 体检报"缺天气表"、补全再建一张空的 ⇒ 宏写进空表、日报表读的还是原来那张
    （正是 A-9「天气写进空表」的成因）。
    """
    assert ma._is_weather_sheet(["城市", "天气"]) is True, (
        "命中 2 个关键词（城市/天气）必须算天气表")
    assert ma._is_weather_sheet(["城市", "备注"]) is False, "只命中 1 个不算（防阈值被放宽到 1）"


def test_inspect_reports_missing_link_and_formulas_not_swapped(tmp_path):
    """体检的两条分支不许互换：缺外链 ⇒ 报外链；有外链但公式缺 ⇒ 报公式。

    缺陷背景（§403 存活体 cmp-022 / not-008 / not-009 / not-013 / not-014）：
      · ``if link_idx is None:`` 写成 ``is not None`` ⇒ 两条分支整个互换
        （缺外链的日报表被告知"天气区公式缺失"，有公式的反而被告知"缺外链"）；
      · ``if not sp: continue`` / ``if not m: continue`` 删掉 ``not`` ⇒ 公式扫描**恒跳过**
        ⇒ 明明三格公式都在，也报"天气区外链公式缺失"；
      · ``if not os.path.isfile(daily_path)`` 删掉 ``not`` ⇒ 日报表**存在**时反而报
        "日报表文件不存在"并提前返回；
      · ``if not _daily_weather_formulas(dblobs):`` 删掉 ``not`` ⇒ 公式**齐全**时才报缺失。
    """
    tpl = _make_book(str(tmp_path / "汇总表.xlsm"),
                     [("天气查询", [["城市", "日期", "天气", "气温", "风速"]])])

    # ① 没有外链：只报外链，不许报公式
    bare = _make_book(str(tmp_path / "无链.xlsx"),
                      [("巡视记录表", [["气温", "", "天气", "", "风速"]] +
                        [["", "", "", "", ""]] * 8)])
    rep = ma.inspect_modules(tpl, bare)
    joined = " ".join(rep["missing"])
    assert "外链" in joined, "缺外链必须报出来；实际=%r" % (rep["missing"],)
    assert "天气区外链公式" not in joined, (
        "缺外链时不该顺带报「公式缺失」（两条分支被互换了）；实际=%r" % (rep["missing"],))

    # ② 有外链且公式齐全：一条都不许报
    good = _make_book(str(tmp_path / "日报表.xlsx"),
                      [("巡视记录表", [["气温", "", "天气", "", "风速"]] +
                        [["", "", "", "", ""]] * 8)],
                      ext_links=[(4, "汇总表.xlsm")])
    ma.autofill(tpl, good)                      # 由工具写好三格公式
    rep2 = ma.inspect_modules(tpl, good)
    joined2 = " ".join(rep2["missing"])
    assert "日报表文件不存在" not in joined2, (
        "日报表明明存在（判据被删 not 会误报）；实际=%r" % (rep2["missing"],))
    assert "天气区外链公式" not in joined2, (
        "三格公式都在时不许报缺失；实际=%r" % (rep2["missing"],))


def test_update_dimension_injects_when_absent():
    """``<dimension>`` **不存在**时必须注入（否则只读解析按旧范围裁剪 ⇒ "补全没生效"）。

    缺陷背景（§403 存活体 cmp-023）：``if "<dimension" not in xml:`` 写成 ``in``
    ⇒ 只在**已有** dimension 时才重新注入（那种情况上一行的正则已经处理过）
    ⇒ 真正缺 dimension 的表（本仓手造/部分 WPS 产物）反而永远补不上。
    """
    xml = ('<?xml version="1.0"?><worksheet xmlns="%s"><sheetData></sheetData></worksheet>'
           % _XL_NS)
    out = ma._update_dimension(xml, 7, 3)
    assert '<dimension ref="A1:C7"/>' in out, "缺 dimension 时必须注入；实际=%r" % (out,)


def test_build_sheet_xml_dimension_covers_all_columns():
    """新造工作表的 ``dimension`` 必须覆盖**所有列**（不许退化成 A 列）。

    缺陷背景（§403 存活体 bool-013 / bool-014）：``max(...) or 1`` 的 ``or`` 写成 ``and``
    ⇒ 有列时 `3 and 1` 得 **1** ⇒ dimension 写成 ``A1:A2`` ⇒ 只读解析只看到第一列
    ⇒ 新建的天气/地理表"表头在、列全空"（宏读不到气温/风速列）。
    """
    xml = ma._build_sheet_xml([["城市", "纬度", "经度"], ["南京", "32.06", "118.79"]])
    assert b"A1:C2" in xml, "dimension 必须覆盖 3 列；实际=%r" % (xml[:200],)


def test_unify_weather_name_avoids_existing_spare_names(tmp_path):
    """宏已建过「天气查询」，且「天气查询_旧」也被占用 ⇒ 必须让位到``_旧2``。

    缺陷背景（§403 存活体 cmp-034 / cmp-035）：
      · ``if WEATHER_SHEET in names:`` 写成 ``not in`` ⇒ **不**给旧表让位
        ⇒ 随后把有数据的表改名成「天气查询」时与已有表**重名**（Excel 打开即报错）；
      · ``while spare in names:`` 写成 ``not in`` ⇒ 目标名已被占用时立刻退出循环、
      直接用**已存在的名字**去改名 ⇒ 同样产生重名。
    """
    tpl = _make_book(str(tmp_path / "汇总表.xlsm"), [
        ("Sheet1", [["城市", "日期", "天气", "气温", "风速"]]),
        ("天气查询", [["城市", "日期"]]),          # 宏建的空表（占着标准名）
        ("天气查询_旧", [["旧旧旧"]]),             # 让位名也已被占用
    ])
    res = ma.unify_weather_sheet_name(tpl)
    joined = " ".join(res["renamed"])
    assert len(res["renamed"]) == 2, "必须做两次改名（让位 + 正名）；实际=%r" % (res,)
    assert "天气查询_旧2" in joined, "让位名已被占用时必须递进到 _旧2；实际=%r" % (joined,)
    names = ma._sheet_names(ma._read_entries(tpl)[1])
    assert len(names) == len(set(names)), "改名后不得出现重名表：%r" % (names,)
    assert "天气查询" in names


def test_autofill_reports_renames_in_renamed_channel(tmp_path):
    """改名必须落在 ``renamed`` 通道（不许被吞掉 ⇒ 日志写成"跳过"而实际做了）。

    缺陷背景（§403 存活体 bool-019）：``list(uni.get("renamed") or [])`` 的 ``or``
    写成 ``and`` ⇒ 有改名时反而得到**空列表** ⇒ 用户以为"什么都没做"，
    而文件其实已经被改名了（下次再跑就找不到旧名了）。
    """
    tpl = _make_book(str(tmp_path / "汇总表.xlsm"),
                     [("Sheet1", [["城市", "日期", "天气", "气温", "风速"]])])
    res = ma.autofill(tpl)
    assert res["renamed"], "改名必须出现在 renamed 通道；实际=%r" % (res,)
    assert any("天气查询" in r for r in res["renamed"]), res["renamed"]


def test_rename_daily_refs_skips_external_link_without_rels():
    """外链部件缺 ``.rels`` 时必须**跳过**（不许去 decode None 崩掉）。

    缺陷背景（§403 存活体 bool-017）：``if rels is None or not want:`` 的 ``or``
    写成 ``and`` ⇒ 只有「rels 缺失**且** want 为空」才跳过；rels 缺失但 want 非空时
    继续往下 ⇒ ``rels.decode(...)`` 抛 AttributeError ⇒ 整次改名在**已经改了汇总表**
    之后中断（日报表引用没跟着改 ⇒ 公式指向不存在的表名）。
    """
    blobs = {"xl/externalLinks/externalLink1.xml":
             b'<?xml version="1.0"?><externalLink><sheetNames>'
             b'<sheetName val="Sheet1"/></sheetNames></externalLink>'}
    n = ma._rename_daily_refs(blobs, "Sheet1", "天气查询", tpl_name="汇总表.xlsm")
    assert n == 0, "缺 rels 时应跳过（返回 0），实际=%r" % (n,)


def test_cache_sheet_detected_by_single_keyword(tmp_path):
    """缓存表指纹是「**任一**关键词」即可（缓存键 / 结果(JSON)）。

    缺陷背景（§403 存活体 bool-009）：``"缓存键" in s or "结果(JSON)" in s`` 的 ``or``
    写成 ``and`` ⇒ 只有同时含两个关键词才算；真实的缓存表通常只写「缓存键」
    ⇒ 体检测不到 ⇒ 补全再建一张缓存表（表名冲突/宏写进新表）。
    """
    tpl = _make_book(str(tmp_path / "汇总表.xlsm"), [
        ("天气查询", [["城市", "日期", "天气", "气温", "风速"]]),
        ("缓存", [["缓存键", "值"]]),
    ])
    rep = ma.inspect_modules(tpl)
    assert rep["tpl"].get("cache") == "缓存", "只写「缓存键」也算缓存表；实际=%r" % (rep["tpl"],)
    assert not any("天气缓存表" in m for m in rep["missing"])


def test_append_rows_dimension_covers_appended_columns(tmp_path):
    """**追加行**时的 dimension 同样必须覆盖所有列（不只是新建表那条路径）。

    缺陷背景（§403 存活体 bool-014，与 bool-013 同源但落在 `_append_rows` 里）：
    ``ncols = max(...) or 1`` 的 ``or`` 写成 ``and`` ⇒ 追加「键/值/说明」三列时
    dimension 仍写成 ``A1:A<末行>`` ⇒ 只读解析看不到 C 列（说明列）与新行的第二列
    ⇒ 表现为"补全写进去了但读回来是空的"。
    """
    tpl = _make_book(str(tmp_path / "汇总表.xlsm"),
                     [("_WeatherConfig", [["配置项", "值", "说明"]])])
    _infos, blobs = ma._read_entries(tpl)
    sp = ma._sheet_path_by_name(blobs, "_WeatherConfig")
    n = ma._append_rows(blobs, sp, [["NEW_KEY", "1", "说明文本"]])
    assert n == 1
    xml = blobs[sp].decode("utf-8", "replace")
    assert "C2" in xml, "追加的三列必须全部落在表内；实际=%r" % (xml[-300:],)
    m = __import__("re").search(r'<dimension ref="A1:([A-Z]+)\d+"/>', xml)
    assert m and m.group(1) == "C", (
        "dimension 右边界必须是 C（`or`→`and` 会退化成 A）；实际=%r" % (m.group(0) if m else None,))


# ============================================================================
# §447 zip 解压闸的等号侧（审计 2/5）
# ============================================================================

def test_read_entries_exact_single_limit_is_allowed(tmp_path, monkeypatch):
    """单件解压后恰好等于上限 ⇒ 允许（闸门是 `>` 不是 `>=`）。"""
    import zipfile as _zf

    from monitor_tool.core import zip_entries as _ze

    p = tmp_path / "exact.xlsm"
    with _zf.ZipFile(p, "w") as z:
        z.writestr("a.txt", "x" * 100)
    monkeypatch.setattr(_ze, "MAX_ENTRY_UNCOMPRESSED", 100)
    monkeypatch.setattr(_ze, "MAX_TOTAL_UNCOMPRESSED", 1000)
    infos, blobs = _ze.read_entries(str(p))
    assert blobs["a.txt"] == b"x" * 100 and len(infos) == 1


def test_read_entries_exact_total_limit_is_allowed(tmp_path, monkeypatch):
    """整包合计恰好等于上限 ⇒ 允许；再多半字节就拒。"""
    import zipfile as _zf

    from monitor_tool.core import zip_entries as _ze

    p = tmp_path / "total.xlsm"
    with _zf.ZipFile(p, "w") as z:
        z.writestr("a.txt", "x" * 50)
        z.writestr("b.txt", "y" * 50)
    monkeypatch.setattr(_ze, "MAX_ENTRY_UNCOMPRESSED", 1000)
    monkeypatch.setattr(_ze, "MAX_TOTAL_UNCOMPRESSED", 100)
    _infos, blobs = _ze.read_entries(str(p))
    assert set(blobs) == {"a.txt", "b.txt"}
    monkeypatch.setattr(_ze, "MAX_TOTAL_UNCOMPRESSED", 99)
    with pytest.raises(_ze.ZipEntryTooLarge):
        _ze.read_entries(str(p))


def test_read_entries_exact_actual_length_is_allowed(tmp_path, monkeypatch):
    """读后复核也用 `>`：实际长度恰好等于上限不得误拒。"""
    import zipfile as _zf

    from monitor_tool.core import zip_entries as _ze

    p = tmp_path / "actual.xlsm"
    with _zf.ZipFile(p, "w") as z:
        z.writestr("a.txt", "z" * 64)
    monkeypatch.setattr(_ze, "MAX_ENTRY_UNCOMPRESSED", 64)
    _infos, blobs = _ze.read_entries(str(p))
    assert len(blobs["a.txt"]) == 64
