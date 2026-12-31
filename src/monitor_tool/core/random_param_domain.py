# -*- coding: utf-8 -*-
"""随机参数值域、输入归一与块参数健全性闸门（2026-12-30 A4c 自 random_inject.py 抽出，纯搬移）。

职责：``param_in_domain`` / ``param_normalize`` / ``coerce_param_input`` /
``coerce_param_for_write`` 四个值域分层函数 + ``_is_param_block_column`` /
``_param_block_value_sane`` / ``_spec_values_sane`` 读路径降级闸门。
``random_inject`` 再导出全部符号，既有调用/测试入口不变。
"""
from __future__ import annotations

import contextlib
import datetime
import math
from typing import Any

from monitor_tool.core.constants import (
    _KIND_PARAMS as _KIND_PARAMS,
)
from monitor_tool.core.constants import (
    RANDOM_PARAM_DOMAIN,
)

_PARAM_DATE_TYPES = (datetime.datetime, datetime.date)


# =============================================================================
# 【2026-10-06 C 域收敛 · 第 ①步】每表随机参数值域的四个分层函数
#
# 背景（实测取证）：`randomParams` 的 token 值域此前散在四处独立实现 ——
#   core._spec_values_sane（读/降级）、core._to_cell_value（写/归一）、
#   app_window._collect_random_values（桌面/拒绝）、Web api._clean_random_params（**只查有限性**）。
#   实测 `_to_cell_value("ratio01", 5.0)` 返回 5.0 —— 即 Web 侧传越界噪声占比会被
#   **原样写进模板**，宏按 500% 计算，无任何报错；桌面则在界面拦住。失败是静默脏数据。
#
# 为什么按"动作"分四层而不是共用一个判定函数：
#   四处调用点的语义本就不同 —— 读路径是"疑似观测数据列 → 该表不注入"（**降级**），
#   写路径是"界面值 → 落格值"（**归一**），入口是"用户输入 → 拦或放"（**拒绝**）。
#   强行统一会把读路径的降级误做成拒绝，把正常模板误判为数据列（安全取向被反转）。
#   故：**判定（param_in_domain）与归一（param_normalize）共用同一张值域表**，
#   而**动作（拒绝 / 归一+留痕）由入口侧的两个 coerce_* 各自承担**。
#
# ⚠ 第 ①步只做纯新增，**不改任何调用点** —— 此刻这四个函数无人调用，
#   行为必须零变化。收敛分五步落地（读路径 → 桌面 → Web 入口 → 写路径），
#   每步由 tests/_verify_guard_discrimination.py 与 web/backend/tests/test_random_param_domain.py
#   双向验证「调用点行为」与「值域表单一源」两件事。
# =============================================================================


def _domain_of(ptype: str) -> dict[str, Any] | None:
    """取某 ptype 的值域定义；未登记的 ptype 返回 None（由调用方决定策略）。"""
    dom: dict[str, Any] | None = RANDOM_PARAM_DOMAIN.get(ptype)
    return dom


def _to_finite_float(v: Any) -> float | None:
    """把任意输入转成**有限** float；不可转或非有限（nan/±inf）返回 None。

    非有限值必须在此挡掉：nan 会让宏里的 RAND 区间变成 nan，产出难以排查的脏数据
    （与 Web 侧 `api._clean_random_params` 现有的有限性校验同源同因）。
    """
    if isinstance(v, bool):
        # bool 是 int 的子类，但参数值取 True/False 无业务意义（switch01 语义是 1/0）。
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    # 非有限值一律拒收：nan 判据用 math.isnan（等价于旧的 `f != f`，但意图自明）；
    # ±inf 用 math.isinf（等价于旧的 `f in (inf, -inf)`）。
    if math.isnan(f) or math.isinf(f):
        return None
    return f


def _domain_membership(ptype: str, v: Any, *, check_integer: bool) -> bool:
    """值域归属判定核心 —— **读写两条路径共用**。

    为什么要有这个函数（2026-10-17 去重）：判定逻辑原本在 `param_in_domain`（写路径）
    与 `_param_block_value_sane`（读路径）里**各抄了一份**，唯一差别是"整数性是否参与"。
    抄两份的真实代价不是行数：读路径那份在演进中漏掉了 integer 校验，而**没有任何人发现**
    —— 因为两处代码从不并排出现在同一屏里。

    现在差异收敛成一个**显式参数**：`check_integer=True` 用于写路径（`1.5` 不是 `int` 域成员），
    `False` 用于读路径（必须接受写路径接受过的值，否则模板会进入"工具自己修不了"的状态 ——
    详见 `_param_block_value_sane` 的说明）。

    刻意**不做**：把两条路径统一成同一种口径。那是一个需要单独决策的产品问题
    （见 `_param_block_value_sane` 里"待单独决策收敛"），不是一次重构该顺手改的。
    """
    dom = _domain_of(ptype)
    if dom is None:
        return False
    f = _to_finite_float(v)
    if f is None:
        return False
    discrete = dom.get("discrete")
    if discrete is not None:
        # 离散集用精确相等判定：switch01 语义是"只取 0 或 1"，0.7 不是 0/1 中的任何一个。
        # 用 isclose 会把 0.7 判成 1，等于把越界值放行 —— 与桌面"仅可为 0 或 1"相悖。
        return any(f == d for d in discrete)
    if check_integer and dom.get("integer") and not float(f).is_integer():
        return False
    lo, hi = dom.get("lo"), dom.get("hi")
    if lo is not None and f < lo:
        return False
    return not (hi is not None and f > hi)


def param_in_domain(ptype: str, v: Any) -> bool:
    """纯判定：v 是否落在 ptype 的值域内（含 integer / discrete 约束）。

    供**读路径**（`_spec_values_sane`）做"降级"判断使用：不在域内 → 认定该列
    极可能是观测数据列 → 该表**不注入**随机扰动（安全降级），而非报错中止。

    ⚠ 只判域、**不做任何归一**：归一是写路径的语义（见 param_normalize）。
    ⚠ 未登记的 ptype 一律 False（保守降级）：新增 ptype 却忘记登记值域时，宁可少注入
       也不注入 —— 但"忘记登记"本身由 web/backend/tests/test_random_param_domain.py 的
       「ptype 集合 == _KIND_PARAMS 中出现的 ptype 集合」断言暴露，不靠运行时静默。
    """
    # 判定逻辑与读路径共用 `_domain_membership`（差异由显式开关表达，见该函数）。
    return _domain_membership(ptype, v, check_integer=True)


def param_normalize(ptype: str, v: float) -> float:
    """确定性归一：把 v 映射到 ptype 域内的**确定值**。供**写路径**使用。

    规则（全部确定性，不猜测用户意图）：
      · sign     → ±1，**`v >= 0` 记 +1**（与桌面 `1.0 if v >= 0 else -1.0` 逐字一致；
                   注意此处必须是 `>=` 而非 `>`：写成 `> 0` 会让 0.0 从 +1 静默变成 -1）
      · switch01 → 最近的离散取值（0.7 → 1，距离 0.3 < 距离 0.7）
      · int      → 最近的整数（**half-up**，不用 Python 的 round：那是 banker's
                   rounding，2.5→2 而非 3，与"确定性且可解释"相悖）
      · ratio01  → 钳到 [lo, hi]
      · float    → 原值（无界）
      · 未登记 ptype → 原值（由 param_in_domain 的保守 False 兜住降级）

    ⚠ 越界值不由本函数"兜底"：本函数只做映射，**是否阻断由调用点决定** ——
       入口路径应当先过 coerce_param_input（拒绝），写路径最后一道才用
       coerce_param_for_write（归一 + 留痕）。
    """
    dom = _domain_of(ptype)
    if dom is None:
        return v
    f = _to_finite_float(v)
    if f is None:
        # 非有限值无法归一（如 nan）：原样返回，交由调用点按"留痕 + 不阻断"处理。
        return v
    if ptype == "sign":
        return 1.0 if f >= 0 else -1.0
    discrete = dom.get("discrete")
    if discrete is not None:
        # 最近离散值；平局取大（与 int 的 half-up 取向一致）
        return min(discrete, key=lambda d: (abs(f - d), -d))
    if dom.get("integer"):
        n = float(int(f + 0.5)) if f >= 0 else -float(int(-f + 0.5))
        lo, hi = dom.get("lo"), dom.get("hi")
        if lo is not None and n < lo:
            return float(lo)
        if hi is not None and n > hi:
            return float(hi)
        return n
    lo, hi = dom.get("lo"), dom.get("hi")
    if lo is not None and f < lo:
        return float(lo)
    if hi is not None and f > hi:
        return float(hi)
    return f


def _domain_phrase(ptype: str, dom: dict[str, Any]) -> str:
    """按值域表生成人类可读域描述（错误文案用，单一源，不硬编码数字）。

    · 离散型 → "0 或 1" / "0、1 或 2"（switch01 的桌面文案是"仅可为 0 或 1"）
    · 闭区间 → "1~3" / "0~1"
    · 无界   → ""（调用方不应在无界类型上报"应在 X~Y 之间"）
    """
    discrete = dom.get("discrete")
    if discrete is not None:
        items = [("%g" % d) for d in discrete]
        if len(items) == 1:
            return items[0]
        return "、".join(items[:-1]) + " 或 " + items[-1]
    lo = dom.get("lo")
    hi = dom.get("hi")
    if lo is None and hi is None:
        return ""
    if lo is None and hi is not None:
        return "不大于 %g" % float(hi)
    if hi is None and lo is not None:
        return "不小于 %g" % float(lo)
    if lo is not None and hi is not None:
        return "%g~%g" % (float(lo), float(hi))
    return ""


def coerce_param_input(
    ptype: str,
    raw: Any,
    label: str = "",
    sheet: str = "",
) -> tuple[Any, str | None]:
    """**入口拒绝**：用户输入 → (值, 错误文案|None)。越界即报错，不猜测意图。

    供桌面 `app_window._collect_random_values` 与 Web `api._clean_random_params`
    共用，是「桌面拦得住、Web 也拦得住」这一不变量的落点。

    ⚠ 文案必须**逐字复刻桌面现状**（实测黄金基准，见 web/backend/tests/test_random_param_domain.py
      的 `test_desktop_golden_baseline`）：桌面 UI 文案是既有约定，改动会让用户
      看到"同一个坏值两种说法"，比拦截本身更伤。
    ⚠ `sheet` 参数必需：桌面文案含表名（`f"{name} 的「{label}」…"`），缺它产不出该文案；
      不把表名拼在函数内、交给调用点拼，又会重演"两端各自演化文案"的漂移。
    """
    dom = _domain_of(ptype)
    if dom is None:
        # 未登记 ptype：不做拦截（保持既有调用方行为），但让值原样透传由调用方兜底。
        return raw, None
    prefix = ("%s 的「%s」" % (sheet, label)) if sheet else \
             (("「%s」" % label) if label else "")

    if ptype == "int":
        # 桌面现状是 int(float(raw)) —— **先截断再判范围**，故 "2.7" 被接受为 2。
        # 此处必须复刻该行为；第 ③④ 步若决定改为"拒绝非整数"属行为变更，须单独决策。
        # 【2026-10-14 · 行为变更拍板落地】bool 统一拒绝：bool 是 int 子类，True/False
        # 作为 int 参数无业务意义（switch01 语义才是 1/0），且 _to_finite_float:63
        # （其余 ptype 公共路径）与 param_in_domain("int", True) 早已拒绝 bool——
        # 唯独本分支 int(float(True)) 把 True 当 1 收下，同库口径分裂。统一为拒绝；
        # B23 回归锚点不含 bool 条目，无既存行为被改变。
        if isinstance(raw, bool):
            return None, "%s需为整数（当前：%s）" % (prefix, raw)
        try:
            iv = int(float(raw))
        except (TypeError, ValueError, OverflowError):
            # OverflowError：int(float("inf")) / int(float("1e400")) 的非有限路径
            # （B23）。int 分支为复刻桌面「先截断再判范围」绕过了 _to_finite_float，
            # 非有限值只能在这里拦；漏捕会让异常穿透桌面 _collect_random_values、
            # Web _clean_random_params 把 1e400/Infinity 变成 500（应 400）。
            return None, "%s需为整数（当前：%s）" % (prefix, raw)
        phrase = _domain_phrase(ptype, dom)
        if not param_in_domain(ptype, iv):
            return None, "%s需在 %s 之间（当前：%d）" % (prefix, phrase, iv)
        return iv, None

    f = _to_finite_float(raw)
    if f is None:
        return None, "%s需为数字（当前：%s）" % (prefix, raw)
    if not param_in_domain(ptype, f):
        if dom.get("discrete") is not None:
            return None, "%s仅可为 %s（当前：%g）" % (prefix, _domain_phrase(ptype, dom), f)
        return None, "%s需在 %s 之间（当前：%g）" % (prefix, _domain_phrase(ptype, dom), f)
    if ptype == "sign":
        # sign 无域限制但需归一（桌面：正数记 +1、非正… 实测 v>=0 记 +1）
        return param_normalize(ptype, f), None
    if dom.get("integer"):
        return int(f), None
    return f, None


def coerce_param_for_write(ptype: str, v: Any) -> tuple[Any, str | None]:
    """**写路径归一 + 留痕**：落格前最后一道，返回 (值, 留痕|None)。**不阻断**。

    正常路径的值已过 `coerce_param_input`（入口拒绝），理论上不会越界；本函数只防
    「从历史模板读回的脏值」—— 用户的 .xlsm 可能早在本次收敛前就写进了 0.7 之类的值。

    为什么归一而不是拒绝：老模板不应因为这次收敛突然跑不起来（把改造成本转嫁给
    用户）。但**绝不静默** —— 发生归一必须留痕，由调用点 emit（桌面进 GUI 错误列表、
    Web 进 SSE warn），用户看得见"你的值被改成了 X"。

    ⚠ 这是 `_to_cell_value` 未来要接的函数；第 ①步不改 `_to_cell_value`。
    """
    dom = _domain_of(ptype)
    if dom is None:
        return v, None
    f = _to_finite_float(v)
    if f is None:
        return v, "值 %r 不是有限数（%s），已按原值写入，请复核" % (v, ptype)
    needs_normalize = ptype == "sign"          # 无域限制，但语义要求归一到 ±1
    if not needs_normalize and param_in_domain(ptype, f):
        return (int(f) if dom.get("integer") else f), None
    nv = param_normalize(ptype, f)
    if nv == f and not needs_normalize:
        return nv, None
    if needs_normalize:
        # 措辞与"越界"区分开：sign 本就没有域限制，说"不在合法域"会让用户误以为自己填错。
        return nv, "值 %g 已按 %s 语义归一为 %g（正数记 +1、负数记 -1）" % (f, ptype, nv)
    return nv, "值 %g 不在 %s 的合法域（%s），已按确定性规则归一为 %g" % (
        f, ptype, _domain_phrase(ptype, dom) or "无限制", nv)


def _is_param_block_column(ws: Any) -> bool:
    """判定第 I 列是【随机参数区】还是【观测数据列】（P0-1 根因修复 + 2026-08-30 再加固）。

    原判据「I2:I16 任意单元格非空」过弱：任何期数 > 7 的监测表，其 I 列都必然
    是某一期的观测数据列，会被误判为参数区 —— 后果是保存/运行时把随机参数
    写回真实观测数据（并顶掉日期表头）。

    【2026-08-30 再加固 · 同类复发】仅「排除日期 + 至少一个非空」仍不够：
    实测本模板 10 张监测表中 **9 张** 的 I2:I16 是【分析区公式】（如 '=(M2-L2)*1000'、
    '=J2/(U2-T2)'）或【文本点号】（如 'Z4-1-1'、'SYL-1'），二者既非日期也非空，
    旧判据一律误判为参数区（10/10 全中）。一旦这些表的 RAND 写法未被 let/inline
    正则命中而回退 block，参数值就会被写进 I2:I16 -> 覆盖分析公式与点号（P0 数据损坏）。

    真正的参数区特征（实测仅「墙身测斜」满足，I2:I16 全为 0.8 之类的数值）：
      I1 为文本表头且非日期；I2:I16 **全部**为纯数值（非公式、非文本、非日期、无空档）。
    取向：宁可漏判（该表不注入随机扰动，安全降级），绝不误判（写坏真实数据）。
    """
    try:
        if isinstance(ws.cell(row=1, column=9).value, _PARAM_DATE_TYPES):
            return False
        count = 0
        # 【2026-10-17 双维度】I2:I16 为**必备**参数（缺一即非参数区，保持原判据强度）；
        # I17:I18 为「累计变化量限差 / 累计修正步长」的**扩展位**，允许缺省 ——
        # 否则升级前的老模板（只有 I2:I16）会被判成"非参数区"，整表静默降级。
        for r in range(2, 19):
            v = ws.cell(row=r, column=9).value
            if v is None or isinstance(v, bool):
                if r <= 16:
                    return False             # 必备位空档 / 布尔 -> 非参数区
                continue                     # 扩展位缺省：允许（老模板）
            if isinstance(v, _PARAM_DATE_TYPES):
                return False                 # 日期 -> 必为数据列
            if isinstance(v, str):
                return False                 # 文本（含以 '=' 开头的公式）-> 数据列
            if not isinstance(v, (int, float)):
                return False
            count += 1
        return count > 0
    except Exception:
        return False


def _param_block_value_sane(ptype: str, v: Any) -> bool:
    """**读路径**判据：该单元格的值是否像"参数取值"（用于认定 I 列是参数区而非数据列）。

    与写路径 `param_in_domain` 的唯一差别：**不校验 int 的整数性**。

    为什么必须有这个例外（2026-10-06 C 域第 ②步 实测发现，非风格问题）：
    值域表给 `int` 标了 `integer: True`，于是 `param_in_domain("int", 1.5)` 判 False；
    而本函数**改造前**的三条硬编码只查范围 `1 <= v <= 3`，对 1.5 判 True（放行）。
    两者对 `int` 的非整数值结论相反。

    若照搬 `param_in_domain`，行为会变：模板里 I6 = 1.5 的表会被判成"数据列"→
    该表静默失去随机扰动 → **用户再也无法通过界面把它修好**（界面会先降级、
    根本走不到写入）。而写入口（`coerce_param_input`）复刻桌面的 `int(float(raw))`
    截断语义、1.5 是**接受**的 —— 读路径必须接受写路径接受的东西，否则模板一旦
    含有这种值就进入"工具自己修不了"的状态。

    故本函数 = 范围/离散成员判定（`param_in_domain` 的 lo/hi/discrete 部分），
    整数性交由写路径把关。**这是一处已知的读写口径差异，待单独决策收敛**，
    不在本次"行为零变化"的接线里顺手改掉。

    【本次接线唯一的有意行为变化 · 已向 team-lead 报备】
    非有限值（NaN / ±inf）现在判 False（降级），改造前对 `float`/`sign` 是放行的。
    原因：`float` 类型没有 lo/hi 限制，能拒绝它的**只有**有限性这一条；而 NaN 写进
    模板参数区后宏会算出 NaN 振幅，属"无法校验 → 不注入"的合理降级。
    实际影响面：参数区格子里出现 NaN 的模板（COM/openpyxl 读公式结果时可能读到）
    会从"照常注入"变成"按未识别处理"，即该表不再被随机扰动 —— 不会写坏数据。
    如需严格保持旧行为，把下面 `f is None` 分支改成 `return True` 即可（一行）。
    """
    # 与写路径共用同一份判定逻辑，差异（不校验整数性）由 check_integer=False 显式表达。
    return _domain_membership(ptype, v, check_integer=False)


def _spec_values_sane(spec: dict[str, Any], ws: Any) -> bool:
    """block 型参数区的【值健全性闸门】（P0-1 纵深防御）。

    即使 _resolve_spec 判定为参数区，只要读出的值明显不是参数取值范围
    （噪声占比不在 0~1、约束开关不是 0/1、峰值数量不在 1~3），就认定该列
    极可能是数据列 —— 返回 False 表示**不得按参数区写入**。

    这是最后一道保险：宁可不为该表注入随机扰动（spec 降级为未识别），
    也绝不把参数值写进可能是观测数据的单元格。

    【2026-10-06 C 域第 ②步】三条硬编码判据改为消费值域单一源
    `_param_block_value_sane`（范围/离散成员判定）。
    语义**保持"降级"不变**（不在域内 → return False → 不写入），绝不可改成"拒绝"：
    本函数是**读路径**，它的动作是"这张表按未识别处理"，不是"报错"。把降级做成
    拒绝会让正常模板被误判为数据列（参数区里出现正常值也会被当成错误），
    那正是值域表"只存域、不存动作"要防的混用。
    整数性差异见 `_param_block_value_sane` 的 docstring（已知读写口径差，待单独决策）。
    """
    if not spec or spec.get("kind") != "block":
        return True
    try:
        for token, _label, _default, ptype in spec["params"]:
            # 逐个参数容错：token 解析不出行号（int() 只可能抛 ValueError）时只跳
            # 这一项，同块其余参数照常走值域闸门，不丢信息故无需留痕。
            row = None
            with contextlib.suppress(ValueError):
                row = int(str(token).lstrip("I"))
            if row is None:
                continue
            v = ws.cell(row=row, column=9).value
            if v is None:
                continue                      # 空档容忍（参数区可能不满行）
            if isinstance(v, (bool, str)):
                # 【2026-08-30 加固】原写法对非数值一律 continue，导致分析区公式
                # （'=(M2-L2)*1000'）被整段放行、闸门形同虚设。公式/文本出现在
                # 参数区内即证明该列是数据列 -> 直接拒绝写入（纵深防御）。
                return False
            if not isinstance(v, (int, float)):
                continue
            if not _param_block_value_sane(ptype, v):
                return False
    except Exception:
        return False
    return True
