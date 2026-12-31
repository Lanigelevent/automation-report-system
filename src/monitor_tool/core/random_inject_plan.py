# -*- coding: utf-8 -*-
"""随机参数写计划构建与 openpyxl 写后端（从 ``core/random_inject.py`` 抽出的计划层）。"""
from __future__ import annotations

import contextlib
import os
import re
from typing import Any

from monitor_tool.core.random_inject_detect import (
    _NUM,
    _detect_let_suffix,
    _scan_sheet_random,
)
from monitor_tool.core.random_param_domain import coerce_param_for_write
from monitor_tool.utils.applog import app_logger


def _ri():
    """惰性取 random_inject 模块（ADR-3-lazy：测试按模块属性 patch 判据，需动态解析）。"""
    from monitor_tool.core import random_inject  # ADR-3-lazy: 测试按模块属性 patch，需动态解析
    return random_inject


def _fmt_num(v: Any) -> str:
    """紧凑数字格式：-1.6 / 0.5 / 19.6 / -30 / 12 / 0.15 ...

    🔴【2026-10-17 S 级修复 · 禁科学计数法】原实现用 ``f"{f:g}"``，对 `1e-07`
    输出 `"1e-07"`。而写入后的**读回**正则只认 `[-0-9.]`，于是：

        写 NoiseMin=1e-07 → 公式 "1e-07" → 读回 **1.0**（放大 1e7 倍）
        用户再改 0.5      → 公式 **"0.5e-07"**（=5e-8，缩小 1e-7 倍）

    第二次写入是在**已被污染的格**上做字符串替换，`e-07` 残留 ⇒ 值被反复缩放，
    **不可恢复**（除非整格重写）。故此处一律输出定点表示。
    用 `repr` 判断是否含指数、再以 20 位小数展开，兼顾 `1e-13` 这类极端小值
    （固定 `.12f` 会把它截成 0）。
    """
    try:
        f = float(v)
    except (TypeError, ValueError):
        return str(v)
    if f == int(f) and abs(f) < 1e15:
        return str(int(f))
    s = repr(f)
    if "e" in s or "E" in s:
        s = f"{f:.20f}".rstrip("0").rstrip(".")
    return s or "0"

def _to_cell_value(ptype: str, v: Any, notes: list | None = None) -> Any:
    """按参数类型把值转成写入单元格的值（**写路径最后一道**）。

    【2026-10-06 C 域第 ⑤步】改用 `coerce_param_for_write`：**归一 + 留痕，不阻断**。

    改造前这里是 `switch01: 1 if float(v) >= 0.5 else 0`，即"猜测用户意图"的静默
    归一 —— 与项目"绝不静默"红线冲突（同一函数对 ratio01 越界值原样放行，实测
    `_to_cell_value("ratio01", 5.0)` 返回 5.0，即噪声占比 500% 被写进模板）。

    为什么这里**归一而不是拒绝**：正常路径的值已在入口过 `coerce_param_input`
    （拒绝），理论上不会越界；能到这里的是**从历史模板读回的脏值** —— 用户的
    .xlsm 可能早在本次收敛前就写进了 0.7 之类的值。此时若拒绝，老模板会因这次
    收敛突然跑不起来，等于把改造成本转嫁给用户。故归一，但**必须留痕**：
    `notes` 非 None 时逐条 append，由调用点透出给用户（桌面进错误列表 / Web 进
    SSE warn），绝不静默。

    ⚠ `notes` 是**可选 out-param**，刻意不改返回值元数：`_apply_random_to_wb` /
      `_apply_random_values` 的 2-tuple 返回被 `core/config_io.py`、tests/tools
      多处消费，改元数会连带改动一批范围外的文件。既有调用方不传即完全保持原样。
    """
    value, note = coerce_param_for_write(ptype, v)
    if note and notes is not None:
        notes.append(note)
    return value

def _read_random_values(wb: Any,
                        scan_cache: dict[str, tuple[Any, str, str | None]] | None = None) -> dict[str, dict[str, float]]:
    """读取各工作表当前随机参数（来自模板公式/参数块）。
    返回 {sheet: {token: value(float/int)}}；读取失败处用 spec 默认兜底。
    wb 为已加载的工作簿（由调用方单次加载后传入，避免重复开簿）。
    scan_cache: 可选 {name: (spec, family_desc, formula)}，由 _do_load 一次扫描得到；
      提供时直接复用其中 formula，避免对每个表再扫描整表（K3 冗余扫描消除）；
      未提供时回退到逐表 _scan_sheet_random（兼容独立调用 / 测试）。
      formula 允许 None（tplconfig 的 scan_cache 里 _resolve_spec 失败的表即 None，
      消费端对此回退逐表扫描——【2026-10-14】注解从 str 放宽为 str|None 以匹配
      既有实现，mypy 修复，零行为变化。）"""
    out: dict[str, dict[str, float]] = {}
    if wb is None:
        return out
    if scan_cache is not None:
        # 直接复用已扫描的 spec + formula，不再重新探测
        targets = [(s, spec) for s, (spec, _fam, _f) in scan_cache.items()
                   if spec is not None]
    else:
        targets = list(_ri()._iter_random_targets(wb))
    for sheet, spec in targets:
        out[sheet] = {p[0]: p[2] for p in spec["params"]}  # 默认兜底
        if sheet not in wb.sheetnames:
            continue
        ws = wb[sheet]
        if spec["kind"] == "block":
            for p in spec["params"]:
                # 逐个单元格容错：读不到就沿用上面已铺好的**默认值**（p[2]），
                # 面板显示与写回计划都仍有确定值，不是信息丢失，故无需留痕。
                with contextlib.suppress(Exception):
                    v = ws[p[0]].value            # p[0] 为单元格地址，如 I2 / I8
                    if v is not None:
                        out[sheet][p[0]] = float(v)
            continue
        # 取公式：优先用 scan_cache 里已扫描到的，否则回退扫描（仍带 4000 行上限，防卡顿）
        formula = None
        if scan_cache is not None:
            formula = scan_cache.get(sheet, (None, None, None))[2]
        if formula is None:
            formula, _ = _scan_sheet_random(ws)
        if not formula:
            continue
        if spec["kind"] == "let":
            suffix = _detect_let_suffix(formula)
            for p in spec["params"]:
                key = p[0] + suffix
                # ⚠ 值域放宽到科学计数法（`1e-07`）：与 `_fmt_num` 禁指数是**双保险**——
                # 新写入不再产生指数，但**旧产物**里可能已有（历史版本用 `%g` 写过），
                # 只放宽写侧会让那些格永远读不回真值。
                m = re.search(
                    r"_xlpm\." + re.escape(key)
                    + r"\s*,\s*([-+]?[0-9]*\.?[0-9]+(?:[eE][-+]?[0-9]+)?)", formula)
                if m:
                    with contextlib.suppress(ValueError):
                        out[sheet][p[0]] = float(m.group(1))
        elif spec["kind"] == "inline":
            # RAND()*(max-min)+min  -> 括号内 (X - Y)，Y 即 min（含符号），X 即 max
            # 【2026-09-06 P2-7】无偏移形式 RAND()*(A-B)（值域 [0, A-B]）同样可编辑：
            # 偏移缺省按 0 处理。仍要求**纯数字字面量**，含单元格引用/嵌套的公式
            # 一律不识别（宁可漏判不误判，sane 闸门继续兜底）。
            #
            # 🔴【2026-10-17 严重修复 · 读侧与写侧口径必须一致】
            # 原正则 `(?:\+(-?[0-9.]+))?` **只吃一个偏移项**，而写侧
            # `_plan_inline_writes` 吃 N 个（`(?:\s*[+-]\s*-?[\d.]+)+`）。
            # 于是对未归一的模板 `RAND()*(1.3--1.3)+-1.3+-1.3`（真实区间 [-2.6, 0]）：
            #   · 读侧只看到第一个 -1.3 ⇒ 面板显示 [min=-1.3, max=1.3]（**错的**）；
            #   · 写侧把两个偏移项整体替换 ⇒ 真实区间变成 [-1.3, 1.3]。
            # ⇒ 用户**什么都没改、只点一次运行**，噪声区间就从 [-2.6,0] 平移到 [-1.3,1.3]
            #   （整体 +1.3）—— 静默改数据，无任何提示。这是数据完整性问题，不是显示问题。
            # 修法：读侧同口径累积**全部**偏移项，面板显示真实区间；两侧一致后
            #   "不改值直接运行"不再改变分布。
            m = re.search(
                r"RAND\(\)\*\(\s*(" + _NUM + r")\s*-\s*(" + _NUM + r")\s*\)"
                r"((?:\s*[+-]\s*" + _NUM + r")*)",
                formula)
            if m:
                _a, _b = float(m.group(1)), float(m.group(2))
                _off = 0.0
                # 🔴【2026-10-17 B2】原为 `float(t.replace("+-","-").replace("++","+"))`：
                # `_NUM` 自身允许前导符号，于是 `RAND()*(1--1)--0.5` 会切出 `--0.5`
                # ⇒ `float("--0.5")` 抛 ValueError ⇒ **读取面板时崩溃**（用户手改过
                # 模板就可能触发）。改为解析「符号 + 无符号数值」两段再相乘：永不抛错。
                for _sign, _num in re.findall(r"([+-])\s*(" + _NUM + r")", m.group(3) or ""):
                    _off += float(_num) if _sign == "+" else -float(_num)
                out[sheet]["min"] = _off
                out[sheet]["max"] = _off + (_a - _b)
    return out

def _scan_rand_cells(ws: Any) -> list:
    """收集该表所有含 ``RAND`` 的公式单元格（**4000 行封顶**，超限留痕）。

    封顶是为了避免遍历整表卡顿；超限即意味着「超出部分的 RAND 单元格不会被改写」，
    必须打出来 —— 静默漏改写会让用户以为参数已生效（2026-09-06 遗留⑥）。
    """
    targets = []
    mr = ws.max_row or 0
    cap = min(mr, 4000)
    if cap < mr:
        app_logger.info("! 表「%s」共 %d 行，RAND 单元格扫描在 4000 行封顶——超出部分不会"
              "被写入随机值，请人工确认。" % (getattr(ws, "title", "?"), mr))
    for row in ws.iter_rows(min_row=1, max_row=cap):
        for c in row:
            if isinstance(c.value, str) and "RAND" in c.value:
                targets.append(c)
    return targets


def _plan_block_writes(sheet: str, spec: dict, vals: dict[str, float],
                       notes: list | None) -> list[tuple[str, str, Any, bool]]:
    """``block`` 类：参数区的单元格直接写**数值**（is_formula=False）。"""
    plan: list[tuple[str, str, Any, bool]] = []
    for p in spec["params"]:
        token = p[0]
        if token in vals:
            plan.append((sheet, token, _to_cell_value(p[3], vals[token], notes), False))
    return plan


def _plan_let_writes(sheet: str, spec: dict, vals: dict[str, float],
                     targets: list) -> list[tuple[str, str, Any, bool]]:
    """``let`` 类：把 ``_xlpm.<token><suffix>, <数>`` 里的数替换成新值（写**公式文本**）。

    后缀（如 `_1`）从**首个命中单元格**的公式里探测 —— 同一张表内后缀一致，
    故不必逐格探测。
    """
    plan: list[tuple[str, str, Any, bool]] = []
    suffix = _detect_let_suffix(targets[0].value if targets else None)
    for c in targets:
        f = c.value
        newf = f
        for p in spec["params"]:
            key = p[0] + suffix
            if p[0] in vals:
                _val = vals[p[0]]  # re.sub 立即执行替换，闭包捕获无延迟绑定风险
                # 【B023 明确豁免 · 2026-10-06】试改为默认参数绑定
                # （lambda m, _val=_val: ...）可消除 B023，但 mypy 立刻报
                # `Cannot infer type of lambda`（默认实参类型在推断完成前被引用）——
                # 为一条风格告警牺牲类型可检查性不划算，故保留闭包写法。
                newf = re.sub(
                    r"(_xlpm\." + re.escape(key) + r"\s*,\s*)" + _NUM,
                    lambda m: m.group(1) + _fmt_num(_val),
                    newf, count=1)
        if newf != f:
            plan.append((sheet, c.coordinate, newf, True))
    return plan


def _plan_inline_writes(sheet: str, spec: dict, vals: dict[str, float],
                        targets: list) -> list[tuple[str, str, Any, bool]]:
    """``inline`` 类：把内联 ``RAND()*(a-b)+c`` 改写成规范形式（语义等价）。

    【2026-09-06 P2-7】匹配两类：
      · 带偏移（宽匹配，原有行为）：``RAND()*(a-b)+c``
      · 无偏移的纯数字字面量：``RAND()*(a-b)``（新增）
    两者都改写成**带偏移的规范形式**。**无偏移且含单元格引用的公式不命中** ——
    那属于分析区公式，覆盖它会算错别人的结果。
    """
    plan: list[tuple[str, str, Any, bool]] = []
    minv = vals.get("min")
    maxv = vals.get("max")
    if minv is None or maxv is None:
        return plan
    # 🔴【2026-10-17 S 级修复 · 第三处独立实现】原为
    #   f"RAND()*({float(maxv):g}-{float(minv):g})+{float(minv):g}"
    # `:g` 对 1e-05 输出 "1e-05" ⇒ 生成 `RAND()*(2e-05-1e-05)+1e-05`，
    # 而**读侧**只认数值字面量（`[-+]?\d+(?:\.\d*)?(?:[eE][-+]?\d+)?` 虽能吃指数，
    # 但后续按 `%g` 再写时会二次变形）⇒ 与 `_fmt_num` 同样的问题。
    # 此处三个数必须走**同一个格式化器**，否则"修了 let 忘了 inline"（实测确实忘过）。
    new_sub = "RAND()*(%s-%s)+%s" % (_fmt_num(maxv), _fmt_num(minv), _fmt_num(minv))
    _pats = (
        # ⚠ 【2026-10-17 真机数据正确性实验发现的缺陷】原正则 `\+-?[0-9.]+` **只吃一个**
        # 偏移项。若模板里是 `RAND()*(a-b)+c+c`（双份偏移，本仓基准模板正是如此），
        # 替换后残留第二个 `+c` ⇒ 实际噪声区间 = [max+c_old, min+c_old]，
        # **整体平移**（实测：设 min/max=±0.5 却得到 [-1.8,-0.8]，全是负偏移）。
        #
        # 🔴【2026-10-17 TM-23】目标格来自 `_scan_rand_cells(ws)` = **该表全部含 RAND 的格**，
        # 不只是被识别出来的那一格。所以"宽度"必须限定为**纯数字**：
        # 原写法 `RAND\(\)\*\([^()]*\)...` 的 `[^()]*` 允许单元格引用 ⇒ 同表里形如
        # `=RAND()*(A1-B1)+3` 的**分析区公式会被整段改写**（用户的引用被抹掉、无报错）。
        # 现改为 `\s*NUM\s*-\s*NUM\s*`，与检测层同一形态；分析区公式一律不命中。
        re.compile(r"RAND\(\)\*\(\s*" + _NUM + r"\s*-\s*" + _NUM + r"\s*\)"
                   r"(?:\s*[+-]\s*" + _NUM + r")+"),
        re.compile(r"RAND\(\)\*\(\s*" + _NUM + r"\s*-\s*" + _NUM + r"\s*\)"),
    )
    for c in targets:
        f = c.value
        newf = f
        for _pat in _pats:
            _ns = new_sub  # 同上：立即执行，闭包捕获即可（B023 豁免理由见上）
            # 🔴【2026-10-17 P0 · 零变更运行会产生重复偏移项】
            # 判据必须是「**本 pattern 命中**」而不是「替换后文本变了」。
            # 规范形态下 P1 的替换结果与原文**逐字相同**（`RAND()*(10--10)+-10`
            # 换掉还是它自己），若按"变了才 break"就会继续落到 P2（无偏移形态），
            # P2 在 `)` 之后插入**带偏移**的 new_sub ⇒ 凭空多一个偏移项。
            # 实测（连点三次运行、不改任何值）：
            #   `+RAND()*(10--10)+-10` → `+RAND()*(10--10)+-10+-10` → 又还原 → 又翻倍
            # ⇒ 噪声区间在 [-10,10] 与 [-20,0] **逐次翻转**，且无任何报错。
            if _pat.search(newf):
                newf = _pat.sub(lambda m: _ns, newf, count=1)
                break
        if newf != f:
            plan.append((sheet, c.coordinate, newf, True))
    return plan


def _plan_random_writes(wb: Any, random_values: dict[str, dict[str, float]],
                        notes: list | None = None,
                        sheet_values: dict[str, bool] | None = None) \
        -> list[tuple[str, str, Any, bool]]:
    """生成随机写计划 [(工作表, 单元格地址, 文本, 是否公式)]，不落盘。

    openpyxl 与 WPS COM 两套写后端共用同一份写计划，保证产物逐格等价
    （见 tests/verify_random_inject_equivalence.py）。block 类写数值（is_formula=False）；
    let/inline 类写公式文本（is_formula=True，含前导 '='）。

    【2026-10-06 C 域第 ⑤步】`notes` 是可选 out-param，收集写路径的归一留痕
    （历史模板脏值被确定性规则归一时，每格一条）。传 None 则完全不收集 ——
    既有调用方（config_io / tests / tools）行为与元数**一字不变**。

    【2026-10-17 N3 拆分】cc23 → 按 kind 拆出 `_scan_rand_cells` /
    `_plan_block_writes` / `_plan_let_writes` / `_plan_inline_writes`，
    本函数只留「遍历目标表 + 分派」。三类写法各有一套正则与留痕，混在一个循环里
    最容易被后来的修改误伤（改 let 的正则顺手影响 inline 的 break 语义）。

    ``sheet_values`` 可选（2026-11-16 产品拍板）：**运行页**的每表开关
    ``{表名: bool}``。关掉的表一个字节都不写；**未登记的表按 on 处理**
    （与 ``run_session._readback_target_names`` 的 ``sheet_values.get(n, True)``
    逐字同口径，不能自造「未登记 = 关」——那样老配置/新模板会整体静默停写）。
    ⚠ **不传时逐字走原路径**（写全部探测到的表）：保存配置页（``config_io``）
    与桌面版离线写入刻意不传 —— 那是用户显式保存参数，与运行页开关无关。
    """
    plan: list[tuple[str, str, Any, bool]] = []
    # ADR-3-lazy: core 内同级模块，且校验只在"真要写"时才需要
    from monitor_tool.core.config_validate import random_params_problem
    for sheet, spec in _ri()._iter_random_targets(wb):
        if sheet not in wb.sheetnames:
            continue
        if sheet_values is not None and not sheet_values.get(sheet, True):
            continue
        vals = random_values.get(sheet)
        if not vals:
            continue
        # 【2026-10-17 扩大测试范围发现的缺口】core 层此前**不校验**参数合法性：
        # 编排层（桌面面板 / Web API）各自校验，但 `RunConfig.random_values` 是公开
        # 字段，任何直接调用方都可能传进 `min > max`。此时 `_plan_inline_writes`
        # 会生成 `RAND()*(5--5)+-5` 这类**反向区间**，数据整体镜像，且全程无报错。
        # 这里用 core 自己的口径兜底（不信任调用方）——比"算出反向数据"好。
        _bad = random_params_problem({sheet: vals})
        if _bad:
            raise RuntimeError(_bad[0])
        if spec["kind"] == "block":
            plan.extend(_plan_block_writes(sheet, spec, vals, notes))
            continue
        targets = _scan_rand_cells(wb[sheet])
        if not targets:
            continue
        if spec["kind"] == "let":
            plan.extend(_plan_let_writes(sheet, spec, vals, targets))
        elif spec["kind"] == "inline":
            plan.extend(_plan_inline_writes(sheet, spec, vals, targets))
    return plan


def _apply_random_to_wb(wb: Any, random_values: dict[str, dict[str, float]],
                        notes: list | None = None) -> tuple[int, int]:
    """把面板随机参数写回【已加载】工作簿 wb 的各表公式/参数块（不保存、不加载）。
    返回 (修改表数, 修改单元格数)。供 save_full_config 与 _apply_random_values 共用，
    实现“单次加载 + 单次原子保存”。

    写逻辑下沉到 _plan_random_writes：openpyxl 路径按写计划逐格赋值（公式/数值均走 .value）。

    【2026-10-06 C 域第 ⑤步】`notes` 为可选 out-param，收集写路径归一留痕；
    **返回元数刻意不变**（2-tuple 被 config_io / tests / tools 多处消费）。"""
    plan = _ri()._plan_random_writes(wb, random_values, notes)
    for sheet, addr, text, _is_formula in plan:
        wb[sheet][addr].value = text
    return (len({p[0] for p in plan}), len(plan))

# ── I3 写后端选择（2026-09-05 决策：默认 COM，统一到单一写后端）──
# 环境变量 MONITOR_RANDOM_BACKEND 取 "openpyxl" 时回退；其它任何值（含空）一律按默认 COM 处理
# （统一后端目标，避免双后端漂移）。模块导入时读取一次即可（部署/调试用，运行期不变）。
_RANDOM_WRITE_BACKEND = (os.environ.get("MONITOR_RANDOM_BACKEND", "com") or "com").strip().lower()


def _apply_random_values_openpyxl(path: str, random_values: dict[str, dict[str, float]],
                                notes: list | None = None) -> tuple[int, int]:
    """openpyxl 写后端（zip 原地替换保全 OOXML 部件）。I3 之前的默认路径，保留作回退。"""
    if _ri().file_is_locked(path):
        raise RuntimeError(
            f"汇总表正被其它程序占用（可能已在 WPS/Excel 中打开）：{path}\n"
            "请先关闭该文件后重试——否则本工具写入的参数会被 WPS 中已打开的版本覆盖，"
            "导致修改被静默丢弃。")
    import openpyxl  # lazy：openpyxl 加载较重，仅离线写盘路径需要（ADR-3 保留的函数级延迟）
    wb = openpyxl.load_workbook(path)
    cs, cc = _apply_random_to_wb(wb, random_values)
    _ri()._save_xlsm_preserve_macro(wb, path)
    return cs, cc


_LOCKED_MSG = (
    "汇总表正被其它程序占用（可能已在 WPS/Excel 中打开）：{path}\n"
    "请先关闭该文件后重试——否则本工具写入的参数会被 WPS 中已打开的版本覆盖，"
    "导致修改被静默丢弃。"
)


def _plan_random_writes_from_disk(path: str, random_values, notes=None,
                                  sheet_values: dict[str, bool] | None = None) -> list:
    """openpyxl **只读**读磁盘 → 写计划（两个 COM 入口共用的唯一计划来源）。

    读失败按"是不是被占用"分流：`FileNotFoundError` 说明路径写错/文件没了，
    不能沿用"请先关闭文件"的文案（否则用户会去关一个没打开的表）。

    ``sheet_values`` 仅由**运行链**传（见 ``_plan_random_writes``）；保存配置链不传。
    """
    # ADR-3-lazy: 只有"构建写计划"需要 openpyxl（只读扫描）；COM 写路径本身不依赖它
    import openpyxl
    try:
        wb = openpyxl.load_workbook(path)
    except FileNotFoundError:
        raise RuntimeError(f"汇总表不存在，无法写入随机参数：{path}") from None
    except OSError as _e:
        # 连读都读不了，几乎总是被独占打开。先确认再给可行动文案，
        # 避免把"权限不足 / 路径异常"也说成"请先关闭文件"。
        if _ri().file_is_locked(path):
            raise RuntimeError(_LOCKED_MSG.format(path=path)) from _e
        raise
    try:
        # 不传开关时**连参数都不出现**：既有测试桩 `lambda wb, vals, notes=None`
        # 与保存配置链逐字不变（「不传 ⇒ 原路径」不能只是「传个 None」）。
        if sheet_values is None:
            return _ri()._plan_random_writes(wb, random_values, notes)
        return _ri()._plan_random_writes(wb, random_values, notes, sheet_values)
    finally:
        wb.close()
