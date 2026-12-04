# -*- coding: utf-8 -*-
"""JS 文本/结构操作助手（``core/template_steps.py`` 拆出 · W2-3 · §144 行数债轮）。

这一层只做**纯字符串 / 结构操作**（幂等、可离线判）：
顶层同名函数去重、剔除模块顶层导出语句、按函数名截取花括号块、按锚点替换 for 循环、
按缩进找回插入点、嵌套函数上提到顶层。

之所以从 ``template_steps.py`` 单独拆出：28 个补丁步骤都要用这几个助手，但它们
**没有任何补丁语义** —— 混在步骤机里时，改助手的人要读 1600 行步骤，改步骤的人
要分辨"这行是助手还是步骤"。拆开后步骤模块统一从这里 import（单一真源）。

⚠ 纯搬移：函数体逐字未改；等价判据 = ``tools/_golden_patch_macro.py check``
+ ``tests/test_template_macro.py``。
"""
from __future__ import annotations

import re

from monitor_tool.core.template_patch_jsa import (
    HOIST_FUNCS,
    SCOPE_HOIST_VER,
)
from monitor_tool.core.template_vba import _TOPFN_RE


def dedup_top_functions(js: str) -> tuple[str, list[tuple[str, int]]]:
    """删除顶层同名函数的旧定义，只保留最后一份。

    【P0 挂死修复 · 2026-08-28】WPS JSA 模块出现两个同名 ``function`` 声明时，
    打开工作簿即挂死（实测：MF_AppendNextDateColumn 被 V1/V2 两份并存，
    WPS 进程在 Open 阶段卡死；删掉任一份即恢复正常）。
    成因：补丁注入只看版本标记（如 ``// [APPEND-NEXT-V2]``）判重，
    升级版本时标记不匹配 -> 追加新份而不替换旧份。

    返回 ``(新文本, [(函数名, 删除行数), ...])``。
    """
    lines = js.split("\n")
    starts = [i for i, l in enumerate(lines) if _TOPFN_RE.match(l)]

    def end_line(start: int) -> int:
        """按花括号深度定位该函数的结束行（JS 源码）。

        已知局限：不解析字符串 / 模板字面量，其中出现不配对的花括号会使深度算错。
        模板宏是受控代码、当前无此写法，故未引入词法分析 —— 若将来宏里出现
        含 ``{`` 的正则或模板串，须改为真正的 JS 词法扫描。
        """
        depth, seen = 0, False
        for j in range(start, len(lines)):
            for ch in lines[j]:
                if ch == "{":
                    depth += 1
                    seen = True
                elif ch == "}":
                    depth -= 1
            if seen and depth <= 0:
                return j
        return len(lines) - 1

    spans, skip_to = [], -1
    for i in starts:
        if i <= skip_to:
            continue
        e = end_line(i)
        _m = _TOPFN_RE.match(lines[i])
        # starts 由 _TOPFN_RE.match 命中的行收集而来，此处 match 恒命中；空串仅为类型兜底
        spans.append((i, e, _m.group(1) if _m else ""))
        skip_to = e

    last: dict[str, tuple[int, int]] = {}
    for s, e, n in spans:
        last[n] = (s, e)
    drop = [(s, e, n) for s, e, n in spans if last[n] != (s, e)]

    removed: list[tuple[str, int]] = []
    for s, e, n in sorted(drop, reverse=True):
        removed.append((n, e - s + 1))
        del lines[s:e + 1]
    return "\n".join(lines), removed


def strip_top_level_module_export(js: str) -> tuple[str, int]:
    """剔除模块顶层可执行语句 ``if (typeof module ...) { ... }``。

    WPS JSA 模块顶层只允许函数声明；此类 Node 兼容导出块会让 WPS 加载模块时挂死。
    返回 ``(新文本, 删除处数)``。
    """
    n = 0
    while True:
        m = re.search(r"^if \(typeof module", js, re.MULTILINE)
        if not m:
            break
        i = js.find("{", m.end())
        if i < 0:
            break
        depth, j = 0, i
        while j < len(js):
            if js[j] == "{":
                depth += 1
            elif js[j] == "}":
                depth -= 1
                if depth == 0:
                    break
            j += 1
        js = js[:m.start()] + js[j + 1:]
        n += 1
    return js, n


def brace_extract(s: str, startfn: str) -> str | None:
    """从 ``function NAME(`` 起，按大括号配对截取整个函数体（含签名与首尾花括号）。"""
    i = s.find(startfn)
    if i < 0:
        return None
    j = s.find("{", i)
    if j < 0:
        return None
    depth = 0
    k = j
    while k < len(s):
        if s[k] == "{":
            depth += 1
        elif s[k] == "}":
            depth -= 1
            if depth == 0:
                break
        k += 1
    return s[i:k + 1]


def _replace_for_loop(js: str, start_marker: str, new_block: str):
    """把从 ``start_marker``（形如 ``for (...) {``）起、按大括号配对到闭合 ``}`` 的整段，
    替换为 ``new_block``。用于把 MF_AddColumnsToSheets 的逐列循环替换为批量版本。
    找不到锚点或括号不配对时返回 None。"""
    i = js.find(start_marker)
    if i < 0:
        return None
    j = js.find("{", i)
    if j < 0:
        return None
    depth = 0
    k = j
    while k < len(js):
        if js[k] == "{":
            depth += 1
        elif js[k] == "}":
            depth -= 1
            if depth == 0:
                break
        k += 1
    else:
        return None
    return js[:i] + new_block + js[k + 1:]




def _find_block(lines, start_idx):
    """按缩进匹配，返回 (start, end) 行索引（含闭合 }）。"""
    base = len(lines[start_idx]) - len(lines[start_idx].lstrip())
    i = start_idx + 1
    while i < len(lines):
        if lines[i].strip() == "}" and (len(lines[i]) - len(lines[i].lstrip())) == base:
            return start_idx, i
        i += 1
    raise ValueError("未找到闭合括号: 行 %d" % (start_idx + 1))


def hoist_nested_functions(js: str) -> tuple[str, list[str]]:
    """把被误嵌套在函数内的工具函数上提到模块顶层（幂等，带 SCOPE_HOIST_VER）。"""
    if SCOPE_HOIST_VER in js:
        return js, []
    lines = js.splitlines()
    moved: list[tuple[str, list[str]]] = []
    for name in HOIST_FUNCS:
        found = None
        for i, ln in enumerate(lines):
            if re.match(rf"^\s+function\s+{re.escape(name)}\s*\(", ln):
                found = i
                break
        if found is None:
            continue
        s, e = _find_block(lines, found)
        block = []
        for ln in lines[s:e + 1]:
            if ln.startswith(" " * 4):
                block.append(ln[4:])
            elif ln.strip():
                block.append(ln.lstrip())
            else:
                block.append("")
        del lines[s:e + 1]
        if s < len(lines) and lines[s].strip() == "":
            del lines[s]
        moved.append((name, block))
    if not moved:
        return js, []
    ins = 0
    for i, ln in enumerate(lines):
        if re.match(r"^function\s+getExcelConsts\s*\(", ln):
            _, e = _find_block(lines, i)
            ins = e + 1
            break
    payload = ["", SCOPE_HOIST_VER
               + " 作用域修复：以下函数原被嵌套在 initGlobals 内、顶层不可见，已上提。"]
    for _n, block in moved:
        payload.append("")
        payload.extend(block)
    lines[ins:ins] = payload
    return "\n".join(lines) + "\n", [n for n, _ in moved]
