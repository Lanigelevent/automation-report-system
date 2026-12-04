# -*- coding: utf-8 -*-
"""JSA 宏部件在包里那两行注册项（`[Content_Types].xml` / `workbook.xml.rels`）的**净化**。

为什么单独一个模块（A-16② 的结构拆分）
--------------------------------------
`macro_patch` 是受管大模块（行数预算只许降）：把「客户原件里那两行能不能搬进出品件」
这块判断下沉到这里，受管模块只留调用。行为口径见 §179 取证：旧实现**只把 `Id` 换掉、
其余属性原文保留** ⇒ 客户表里一条 `TargetMode="External"` 的关系会被原样带进出品件。
"""
from __future__ import annotations

import re

#: JSA 部件注册的**规范形态**（不合格时用它兜底）。
CT_JDE = ('<Override PartName="/xl/JDEData.bin" ContentType="application/octet-stream"/>')
REL_JDE = ('<Relationship Id="rIdJDEData" '
           'Type="http://schemas.microsoft.com/office/2006/relationships/worksMacro" '
           'Target="JDEData.bin"/>')

#: 允许搬运的 Relationship Type（MS 标准 + WPS 自有；别的类型一律换成规范行）
ALLOWED_JDE_REL_TYPES = (
    "http://schemas.microsoft.com/office/2006/relationships/worksMacro",
    "http://www.wps.cn/officeDocument/2018/jdeExtension",
)


def attrs_of(xml_fragment: str) -> dict[str, str]:
    """取一个 XML 元素的属性表（只用于**校验**，不做通用解析）。"""
    return {k: v for k, v in re.findall(r'([A-Za-z_:][-A-Za-z0-9_:.]*)="([^"]*)"',
                                        xml_fragment)}


def sanitize_ct_override(line: str) -> str:
    """客户原件里的 `Override` 行 ⇒ **一律换成规范行**（A-16②）。

    JSA 这条 Override 只有两个有意义的属性、且两者都是固定值
    ⇒ 保留原文没有收益，直接输出规范行（`line` 只用于调用点可读性）。
    """
    del line
    return CT_JDE


def sanitize_jsa_relationship(line: str) -> str:
    """客户原件里的 `Relationship` 行 ⇒ 合格才搬运，否则换规范行（A-16②）。

    合格线：`Target` 恰为包内相对路径 `JDEData.bin`、**没有 `TargetMode`**
    （`TargetMode="External"` 就是"指向包外"）、`Type` 在白名单内。
    合格时保留原 `Type`（WPS 那支 `jdeExtension` 与 MS 那支都可能出现），只统一 `Id`。
    """
    a = attrs_of(line)
    if (a.get("Target") == "JDEData.bin"
            and "TargetMode" not in a
            and a.get("Type") in ALLOWED_JDE_REL_TYPES):
        return ('<Relationship Id="rIdJDEData" Type="%s" Target="JDEData.bin"/>'
                % a["Type"])
    return REL_JDE
