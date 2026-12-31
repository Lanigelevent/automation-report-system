# -*- coding: utf-8 -*-
"""随机参数写法/版面/目标识别（从 ``core/random_inject.py`` 抽出的只读探测层）。"""
from __future__ import annotations

import contextlib
import re
from collections.abc import Iterator
from typing import Any

from monitor_tool.core.constants import _KIND_PARAMS, _KIND_UNIT
from monitor_tool.utils.applog import app_logger


def _ri():
    """惰性取 random_inject 模块（ADR-3-lazy：测试按模块属性 patch 判据，需动态解析）。"""
    from monitor_tool.core import random_inject  # ADR-3-lazy: 测试按模块属性 patch，需动态解析
    return random_inject


def _scan_sheet_random(ws: Any) -> tuple[str | None, bool]:
    """扫描工作表：返回 (首个含 RAND 的公式, I2:I8 是否含参数块)。

    仅用于判定随机写法（let/block/inline）。随机公式与 I 参数块都在表头附近，
    因此限制扫描行数（最多 4000 行）并在两项都已确定时立即返回，避免长时间
    遍历上万行数据单元格造成卡顿。"""
    # 参数区判定交给 _is_param_block_column 精确判别（不再用「I 列非空」启发式）
    has_i = _ri()._is_param_block_column(ws)
    formula = None
    mr = ws.max_row or 0
    cap = min(mr, 4000)
    if cap < mr:
        # 【2026-09-06 遗留⑥】封顶截断必须留痕：超过 4000 行的 RAND 公式不会被
        # 扫描到（长周期表的随机参数将静默漏识别），宁可吵闹不可静默。
        app_logger.info("! 表「%s」共 %d 行，随机参数扫描在 4000 行封顶——超出部分含 RAND"
              "公式时不会被识别，请人工确认。" % (getattr(ws, "title", "?"), mr))
    for row in ws.iter_rows(min_row=1, max_row=cap):
        for c in row:
            v = c.value
            if formula is None and isinstance(v, str) and "RAND" in v:
                formula = v
                break
        if formula is not None:
            break
    return formula, has_i

def _detect_let_suffix(formula: str | None) -> str:
    """LET 噪声类后缀探测。

    垂直位移 / 坑外水位等表的 LET 公式里，所有噪声参数都带 _mm 后缀
    （_xlpm.NoiseMin_mm / NoiseMax_mm / MaxDeviation_mm / CorrectionStep_mm），
    水平位移表则不带。探测依据用必有的 NoiseMin 项（而非不存在的 _xlpm.Noise），
    避免误判导致 _mm 类表的随机值从未被读写。"""
    if formula and re.search(r"_xlpm\.NoiseMin_mm\b", formula):
        return "_mm"
    return ""

def _infer_family_desc(name: str, ws: Any = None, weather_name: str | None = None) -> str:
    """按工作表【实际版面格式】返回白话版面描述（仅作只读展示，不参与运算）。
    纯几何判定，与模板宏 MF_DetectSheet 的 F1~F4 判定一致；不依赖监测项名称与随机写法。
    随机参数的写法（let/block/inline）由 _resolve_spec 逐表探测该表实际公式决定，与这里无关。
    weather_name 提供时按内容（而非名称）判定天气表，兼容用户改名。"""
    if (weather_name is not None and name == weather_name) or "天气" in name:
        return "天气数据（联网获取，不需随机）"
    if ws is None:
        # 兜底：按名称粗判（无法区分 F2/F3，水平位移统一归 F2 候选；测斜/轴力/应力归多行）
        if "测斜" in name or "轴力" in name or "应力" in name or "压力" in name:
            return "点号+深度/编号多行（合并或重复点号）"
        if "水平" in name:
            return "单块·点号在B列"
        return "单块·点号在A列"
    max_row = ws.max_row or 0
    # 1) A 列方向标签（北/东/方向）→ 双块
    dir_labels = []
    for r in range(1, min(max_row, 200) + 1):
        v = ws.cell(r, 1).value
        if isinstance(v, str) and "方向" in v:
            dir_labels.append(r)
    # 2) 点号列（方向标签占用 A 列 → 点号在 B 列；否则看 A 列是否有字符串点号）
    if dir_labels:
        point_id_col = 2
    else:
        a_has_ids = False
        for r in range(2, min(max_row, 60) + 1):
            v = ws.cell(r, 1).value
            if isinstance(v, str) and v.strip():
                a_has_ids = True
                break
        point_id_col = 1 if a_has_ids else 2
    # 3) 合并单元格集合
    # 枚举失败 → merged 保持为空，只影响下面第 5 步「合并点号」的判别，而本函数
    # 按 docstring 只产出**只读展示**用的版面描述、绝不参与写入运算（最坏是多一句
    # 不够精确的描述），因此不构成「以为成功其实没成功」，无需留痕。
    merged = set()
    with contextlib.suppress(Exception):
        for mr in ws.merged_cells.ranges:
            for c in range(mr.min_col, mr.max_col + 1):
                for rr in range(mr.min_row, mr.max_row + 1):
                    merged.add((rr, c))
    # 4) 二次键（点号列是否重复）
    seen = {}
    dup = False
    for r in range(2, min(max_row, 400) + 1):
        v = ws.cell(r, point_id_col).value
        if v is None or (isinstance(v, str) and not v.strip()):
            continue
        key = str(v)
        if key in seen:
            dup = True
            break
        seen[key] = True
    # 5) 合并点号
    merged_point = False
    for r in range(2, min(max_row, 400) + 1):
        if (r, point_id_col) in merged:
            merged_point = True
            break
    # 6) 白话版面描述（与宏 MF_DetectSheet 的 F1~F4 对应）
    if dir_labels:
        return "双块·北/东方向分块"
    if point_id_col == 2 and not dup:
        return "单块·点号在B列"
    if dup or merged_point:
        return "点号+深度/编号多行（合并或重复点号）"
    return "单块·点号在A列"

def _resolve_spec(name: str, wb: Any = None,
                  weather_name: str | None = None) -> tuple[dict[str, Any] | None, str, str | None]:
    """逐表识别：返回 (spec 或 None, 版面白话描述, 探测到的 RAND 公式)。

    - 版面描述由 _infer_family_desc 按实际版面几何给出（仅展示用）；
    - 随机参数 spec 由该表实际公式写法探测得到（let/block/inline），每个表独立，
      与版面描述解耦；spec 为 None 表示该表无随机参数（天气/未知写法）。
    - 探测到的 RAND 公式一并返回，供 _read_random_values 复用，避免重复整表扫描（K3）。
    weather_name 提供时按内容（而非名称）识别天气表，兼容用户改名。"""
    ws = None
    if wb is not None and name in wb.sheetnames:
        ws = wb[name]
    if weather_name is None and wb is not None:
        weather_name = _ri().detect_weather_sheet(wb)
    family_desc = _infer_family_desc(name, ws, weather_name)
    # 天气表无随机参数
    if (weather_name is not None and name == weather_name) or "天气" in name:
        return None, family_desc, None
    # 探测该表实际随机写法（kind），决定参数面板
    kind = None
    formula = None
    if ws is not None:
        formula, has_i = _scan_sheet_random(ws)
        if formula:
            if "_xlpm.Noise" in formula:
                kind = "let"
            # 【2026-09-06 P2-7】无偏移形式仅当**纯数字字面量**时才判定 inline；
            # 含单元格引用的无偏移 RAND（可能是分析区公式）仍不识别——宁可漏判不误判。
            #
            # 🔴【2026-10-17 B1】原先这里两份正则直接用 `[^()]*` / `[0-9.]+`：
            #   · `[^()]*` 把 `RAND()*(A1-B1)+3`（分析区公式）**误判为 inline**；
            #   · `[0-9.]+` 认不出 `1e-05` ⇒ `RAND()*(1e-05--1e-05)` 判不成 inline，
            #     这类表在面板上**没有参数入口**（静默不可配置）。
            # 现与写侧同口径：宽度一律由 `_NUM` 描述（P2 是 P1 的子集，一条即可覆盖）。
            # 实测四份模板（生产/旧代×2/夹具）用新旧正则判定的表数量**完全一致**，
            # 故本收敛不改变既有识别结果，只修上述两个边界。
            elif re.search(
                    r"RAND\(\)\*\(\s*" + _NUM + r"\s*-\s*" + _NUM + r"\s*\)"
                    r"(?:\s*[+-]\s*" + _NUM + r")*", formula):
                kind = "inline"
        if kind is None and has_i:
            kind = "block"
    if kind is None:
        # 非数据表 / 无随机公式：不需要随机参数面板（仍把已扫描到的公式回传，便于复用）
        return None, family_desc, formula
    spec: dict[str, Any] = {"kind": kind, "params": _KIND_PARAMS.get(kind, []),
                            "unit": _KIND_UNIT.get(kind, "")}
    return spec, family_desc, formula

def _iter_random_targets(wb: Any) -> Iterator[tuple[str, dict[str, Any]]]:
    """遍历需读写随机参数的 (工作表名, spec)：
    覆盖模板中实际存在、且探测为 let/block/inline 写法的所有数据表（逐表独立识别）。
    数据表集合由 template_recog 按内容/结构探测（排除配置表 + 天气表 + 下划线前缀表），
    与表名无关，兼容用户改名。"""
    weather_name = _ri().detect_weather_sheet(wb) if wb is not None else None
    for s in _ri().detect_data_sheets(wb):
        spec, _fam, _f = _ri()._resolve_spec(s, wb, weather_name)
        if spec is None:
            continue
        # P0-1 纵深防御：值不健全的 block 表一律跳过（绝不写入疑似数据列）
        if not _ri()._spec_values_sane(spec, wb[s]):
            app_logger.info(f"! 跳过 {s}：I 列取值不像随机参数区（疑似观测数据列），本次不写回随机值。")
            continue
        yield s, spec

def _detected_sheets(wb: Any) -> list[str]:
    """返回模板中需参与的工作表清单（排除配置表 + 天气表 + 下划线前缀辅助表）。
    改名鲁棒：由 template_recog 按内容/结构探测，不再依赖写死的表名。"""
    if wb is None:
        return []
    return _ri().detect_data_sheets(wb)

# 🔴【2026-10-17 · 数值字面量**单一源**】本模块的"认数字"正则此前各写一份
# （`[-0-9.]+` / `[0-9.]+` / `-?[\d.]+` ...），实测**8 处使用点**分布在 7 个语义位置：
#   · 检测层 inline 判定 1 处（已合并为一条）
#   · 读侧 let 定义 / 读侧 inline 三处（组内+偏移链）
#   · 写侧 let 替换 / 写侧 inline 两条 pattern
# 其中不含 `+`/`.` 前导的写法遇到 `1e-05` 会在 `1` 处停下（`e-05` 被当文本）⇒
# **读回 1.0、后续写入得到 `0.5e-05`**，且静默。已实证同型 3 次（修了 `_fmt_num`
# 与一处读侧仍有 2 处漏网），故收敛为一个 `_NUM`：可选符号 + 整数或小数（两侧可缺一）
# + 可选指数。
# ⚠ 只做"认数字"，不改变各处的**语义边界**（例如检测层原先要求 `\+` 前缀以区分
#   分析区公式 —— 该边界现改由"数字宽度"表达，比 `\+` 更严）。
_NUM = r"[-+]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][-+]?[0-9]+)?"


def _let_parts(formula: str) -> list[str]:
    """把 ``LET(...)`` 的顶层参数按逗号切开（括号深度感知），返回 [n1,e1,n2,e2,...,body]。

    统一去掉 ``_xlfn.`` / ``_xlpm.`` 前缀，使变量名可直接比较（``NoiseMin`` 而非
    ``_xlpm.NoiseMin``）——两种前缀在 OOXML 与用户级公式里混用，不归一就没法建引用图。

    ⚠ **每段必须 strip()**：不 strip 时 ``_xlpm.NoiseMax`` 会带前导空格，后续的
    ``\\bNAME\\b`` 匹配静默断开，引用图假阴性（2026-10-17 实测：第一次就得到
    "夹具 NoiseMax 不可达"的错误结论）。
    """
    s = formula.strip()
    if s.startswith("="):
        s = s[1:]
    s = s.replace("_xlfn.", "").replace("_xlpm.", "")
    if not s.upper().startswith("LET("):
        return []
    inner = s[4:-1]
    depth = 0
    parts: list[str] = []
    buf = ""
    for ch in inner:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        if ch == "," and depth == 0:
            parts.append(buf.strip())
            buf = ""
        else:
            buf += ch
    parts.append(buf.strip())
    return parts


def param_reachability(formula: str, tokens: list[str] | tuple[str, ...]) -> dict[str, bool]:
    """每个参数 token 是否**从最终表达式可达**（不只"出现过"）。

    为什么需要它（2026-10-17 审计的核心教训）：参数"写进公式"与"被使用"是两件事。
    现有闸门只断言"LET 定义里的数字 == 参数"，这对**死参数**同样成立 ——
    等价夹具里 ``MaxDeviation`` / ``CorrectionStep`` 被定义却从不参与计算，
    旧闸门一直是绿的。

    三层判据由弱到强：
      ① 出现次数 >= 2（定义 + 至少一次引用）—— 只能抓"定义了但完全没提"；
      ② ``consumed``：定义位置之后是否再次出现 —— 抓不到"A 只被死变量 B 引用"；
      ③ **本函数（可达性）**：建引用图，从 final 表达式反向 BFS。
         只有能从 final 走到的参数才算"真的被消费"。

    返回 ``{token: 是否可达}``；无法解析（非 LET 形态）时全部为 False。
    """
    parts = _let_parts(formula)
    if len(parts) < 3 or len(parts) % 2 == 0:
        return {t: False for t in tokens}
    names = parts[0:-1:2]
    exprs = parts[1:-1:2]
    body = parts[-1]

    def _refs(text: str) -> set[str]:
        return {n for n in names if re.search(r"\b%s\b" % re.escape(n), text)}

    graph: dict[str, set[str]] = {n: _refs(e) for n, e in zip(names, exprs)}
    reach: set[str] = _refs(body)          # 从 final 出发能直接引用到的
    changed = True
    while changed:                          # 反向闭包：被可达变量引用到的也可达
        changed = False
        for n in list(reach):
            for dep in graph.get(n, ()):
                if dep not in reach:
                    reach.add(dep)
                    changed = True
    return {t: t in reach for t in tokens}


def template_dimensions(wb: Any) -> dict[str, dict[str, bool]]:
    """每张可参数化表**实际支持**哪些限差维度。

    返回 ``{sheet: {"now": bool, "cum": bool}}``：
      now = **本次变化量**限差（本次 − 上次）
      cum = **累计变化量**限差（本次 − 初始）

    🔴 为什么需要它（2026-10-17 用户口径："两个维度计算口径不一样，必须严格区分"）：
    限差不是工具算的，而是**模板公式**里判断的。升级前的模板只有 `MaxDeviation`
    一个参数（语义=累计），升级后才新增 `MaxDeviationNow`。用户手上的历史模板
    不会自动升级，因此必须能**判定出"这张表只支持单维度"**并如实告知，
    而不是在面板上显示一个改了不生效的字段（那正是本轮审计反复出现的形态）。

    判定方式统一用"消费者是否存在"（与 `param_reachability` 同一取向）：
      let  ：两个 token 是否从最终表达式可达；
      block：`I2/I3`（本次区间）与 `I17`（累计限差）是否被 H 列公式引用；
      inline：只有本次（`min/max` 就是单期扰动幅度），累计恒为 False。
    """
    out: dict[str, dict[str, bool]] = {}
    for sheet in wb.sheetnames:
        try:
            spec, _anchor, formula = _ri()._resolve_spec(sheet, wb)
        except Exception:                      # noqa: BLE001 - 识别层已在内部降级
            continue
        if not spec:
            continue
        kind = spec.get("kind", "")
        if kind == "let":
            suffix = _detect_let_suffix(formula or "")
            reach = param_reachability(
                formula or "",
                ["MaxDeviation" + suffix, "MaxDeviationNow" + suffix])
            out[sheet] = {"now": reach.get("MaxDeviationNow" + suffix, False),
                          "cum": reach.get("MaxDeviation" + suffix, False)}
        elif kind == "block":
            # 参数区是**写单元格**，消费者是"H 列（本次新增量）"的公式引用
            ws = wb[sheet]
            hf = ""
            for r in range(2, min(ws.max_row, 60) + 1):
                v = ws.cell(row=r, column=8).value
                if isinstance(v, str):
                    hf = v
                    break
            out[sheet] = {"now": ("$I$2" in hf or "$I$3" in hf),
                          "cum": "$I$17" in hf}
        elif kind == "inline":
            # min/max 是单期扰动幅度 ⇒ 只有本次维度；应力类业务上不设累计限差
            keys = {p[0] for p in _KIND_PARAMS.get("inline", ())}
            out[sheet] = {"now": bool(keys & {"min", "max"}), "cum": False}
    return out
