# -*- coding: utf-8 -*-
"""不可信 XML 的解析收口（XXE / 实体扩展防护 · 2026-10-27 §125 轮新增）。

为什么需要
----------
本仓会解析**客户文件**里携带的 XML（WPS ``.xlsm`` 宏容器是转义文本、模板部件等）
—— 那是不可信输入。标准库 ``xml.etree.ElementTree`` 不解析外部实体，但仍受
**实体扩展**（billion laughs）与二次方膨胀影响 ⇒ 解析前必须收口。

口径（与 ``.mimosa/security-policy.json`` 的威胁模型一致）
----------------------------------------------------------
* WPS 正常产出的宏容器 / 模板部件 **不含 DTD** ⇒ 「带 DTD/实体声明一律拒绝」
  不会误伤任何真实输入；
* 同时限制输入规模（超长即拒绝）⇒ 二次方膨胀的成本有上界。
"""
from __future__ import annotations

#: 默认允许进入解析器的最大字符数（宏容器实际 < 100 KB；2 MB 是宽裕上界）。
MAX_XML_CHARS = 2_000_000


def dtd_safe_bytes(text: str, *, max_chars: int = MAX_XML_CHARS) -> bytes | None:
    """把不可信 XML 文本收口成**可安全解析**的字节；不安全 ⇒ 返回 ``None``。

    判据：① 长度 ≤ ``max_chars``；② **全文**不含 ``<!DOCTYPE`` / ``<!ENTITY``
    （正常 WPS 容器不含 DTD ⇒ 拒绝不误伤）。调用方对 ``None`` 必须按
    「解析失败」处理（本仓的调用点本就是 try/except 布尔判定，语义不变）。

    ⚠ **不得**改回"只看头部 N 字节"（W1-3 属性测试抓到的真 bug）：
    原实现检查 ``text.lstrip()[:4096]``，而 XML prolog 允许注释/空白排在
    ``<!DOCTYPE`` **之前** ⇒ 只要在 DTD 前面塞 > 4 KB 注释/空白，带 DTD 的文本
    照样被放行，与本文档写死的「带 DTD/实体声明一律拒绝」矛盾
    （实测：5047 字符、``<!DOCTYPE`` 在偏移 5007 ⇒ 修前返回 bytes）。
    全量扫描的代价可忽略：``in`` 是 C 级线性扫描，且输入已被 ``max_chars``
    限长（默认 2 MB）。回归判据：
    ``web/backend/tests/test_property_invariants.py::test_xmlguard_rejects_declaration_anywhere``。
    """
    if len(text) > max_chars:
        return None
    if "<!DOCTYPE" in text or "<!ENTITY" in text:
        return None
    return text.encode("utf-8", "replace")
