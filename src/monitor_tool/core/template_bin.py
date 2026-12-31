# -*- coding: utf-8 -*-
"""宏容器 JDEData.bin 编解码与 WPS 原生外壳规范化（2026-12-31 A4d 自 template_patch.py 抽出，纯搬移）。

``decode_bin`` / ``encode_bin`` / ``_escape_codetext`` / ``_normalize_shell`` /
``_read_bin_js``；``template_patch`` 再导出同名符号，公开 API 与测试入口不变。
"""
from __future__ import annotations

import html
import re
import zipfile

from monitor_tool.core.template_vba import _BIN_HEAD, _CODETEXT_RE, BIN


def decode_bin(raw: bytes) -> str:
    """把 JDEData.bin 的原始字节解码为文本（HTML 反转移；含 XML 外壳）。"""
    return html.unescape(raw.decode("utf-8", "ignore"))


def _escape_codetext(body: str) -> str:
    """内存态 JS -> WPS 存储态：& < > 全部转义，换行转 &#x0A;（WPS 约定）。"""
    s = body.replace("&", "&amp;")
    s = s.replace("<", "&lt;").replace(">", "&gt;")
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    return s.replace("\n", "&#x0A;")


def _normalize_shell(js: str) -> str:
    """重建 WPS 原生 XML 外壳（幂等）。缺 <?xml?>/<document>/<functionsdata /> 时补齐。"""
    m = _CODETEXT_RE.search(js)
    if not m:
        return js
    mm = re.search(r'<codemodule[^>]*name="([^"]+)"', js)
    mod = mm.group(1) if mm else "Module1"
    mc = re.search(r'cursorpos="(\d+)"', js)
    cur = mc.group(1) if mc else "0"
    return (_BIN_HEAD
            + f'    <codemodule name="{mod}" id="1">\n'
            + f'        <window cursorpos="{cur}" actived="true" visible="true" />\n'
            + f'        <codetext>{m.group(2)}</codetext>\n'
            + '    </codemodule>\n'
            + '    <functionsdata />\n'
            + '</document>\n')


def encode_bin(js: str, normalize: bool = True) -> bytes:
    """把文本编码回 bin 字节（与 decode_bin 对称，且产出 WPS 原生格式）。

    【P0 · 2026-08-28 重写】旧实现只转义 codetext 内的 ``&``，不转义 ``<`` ``>``、
    不把换行转成 ``&#x0A;``、也不维护 XML 外壳。后果（实测）：
      * codetext 残留 174 个裸 ``<``、394 个裸 ``&``、4901 个真实换行 —— 非法 XML；
      * bin 缺 ``<?xml?>`` / ``<document>`` 根 / ``<functionsdata />`` —— WPS 解析整份失败，
        不进入 JS 宏模式，``app.Run`` 一律 ``0x800a03ec``（与"宏不存在"同码）。
    现在三步全做：codetext 完整转义 -> 换行实体化 -> 重建原生外壳。
    """
    def _esc(m):
        return m.group(1) + _escape_codetext(m.group(2)) + m.group(3)
    s = _CODETEXT_RE.sub(_esc, js)
    if normalize:
        s = _normalize_shell(s)
    return s.encode("utf-8")


def _read_bin_js(path: str) -> tuple[str, bytes]:
    """读取模板 bin 并解码为 JS；bin 缺失抛 FileNotFoundError（由调用方转成报告）。"""
    with zipfile.ZipFile(path) as z:
        raw = z.read(BIN)
    return decode_bin(raw), raw
