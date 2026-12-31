# -*- coding: utf-8 -*-
"""模板模块补全的 XML 写回/工作表改名手术（2026-12-31 A4f 自 module_autofill.py 抽出，纯搬移）。

只做 zip 内 XML 的行内文本、dimension 更新、新表添加、行追加与改名（汇总表+外链同步）；
``module_autofill`` 再导出同名符号，测试与调用入口不变。
"""
from __future__ import annotations

import os
import re

from monitor_tool.core.column_ref import col_letter as _col_letter
from monitor_tool.core.weather_sheet_probe import _max_row, _sheet_names

_SHEET_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_WB_REL_TYPE = ("http://schemas.openxmlformats.org/officeDocument/2006/"
                "relationships/worksheet")
_CT_SHEET = ("application/vnd.openxmlformats-officedocument.spreadsheetml."
              "worksheet+xml")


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
