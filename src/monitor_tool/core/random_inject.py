"""工作表随机写法检测、随机值格式化与应用。"""

from __future__ import annotations

import contextlib
import datetime
import math
import os
import re
from collections.abc import Iterator
from typing import Any

from monitor_tool.core.common import file_is_locked
from monitor_tool.core.constants import (
    _KIND_PARAMS,
    _KIND_UNIT,
    PROG_IDS,
    RANDOM_PARAM_DOMAIN,
)

# 2026-09-02（ADR-3）：_save_xlsm_preserve_macro 原置于文件尾破环。macro_patch
# 不反向 import random_inject（环已解耦）→ 按决策③前移至顶部。
from monitor_tool.core.macro_patch import _save_xlsm_preserve_macro
from monitor_tool.core.template_recog import detect_data_sheets, detect_weather_sheet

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


def _scan_sheet_random(ws: Any) -> tuple[str | None, bool]:
    """扫描工作表：返回 (首个含 RAND 的公式, I2:I8 是否含参数块)。

    仅用于判定随机写法（let/block/inline）。随机公式与 I 参数块都在表头附近，
    因此限制扫描行数（最多 4000 行）并在两项都已确定时立即返回，避免长时间
    遍历上万行数据单元格造成卡顿。"""
    # 参数区判定交给 _is_param_block_column 精确判别（不再用「I 列非空」启发式）
    has_i = _is_param_block_column(ws)
    formula = None
    mr = ws.max_row or 0
    cap = min(mr, 4000)
    if cap < mr:
        # 【2026-09-06 遗留⑥】封顶截断必须留痕：超过 4000 行的 RAND 公式不会被
        # 扫描到（长周期表的随机参数将静默漏识别），宁可吵闹不可静默。
        print("! 表「%s」共 %d 行，随机参数扫描在 4000 行封顶——超出部分含 RAND"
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
        weather_name = detect_weather_sheet(wb)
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
    weather_name = detect_weather_sheet(wb) if wb is not None else None
    for s in detect_data_sheets(wb):
        spec, _fam, _f = _resolve_spec(s, wb, weather_name)
        if spec is None:
            continue
        # P0-1 纵深防御：值不健全的 block 表一律跳过（绝不写入疑似数据列）
        if not _spec_values_sane(spec, wb[s]):
            print(f"! 跳过 {s}：I 列取值不像随机参数区（疑似观测数据列），本次不写回随机值。")
            continue
        yield s, spec

def _detected_sheets(wb: Any) -> list[str]:
    """返回模板中需参与的工作表清单（排除配置表 + 天气表 + 下划线前缀辅助表）。
    改名鲁棒：由 template_recog 按内容/结构探测，不再依赖写死的表名。"""
    if wb is None:
        return []
    return detect_data_sheets(wb)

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
            spec, _anchor, formula = _resolve_spec(sheet, wb)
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
        targets = list(_iter_random_targets(wb))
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
        print("! 表「%s」共 %d 行，RAND 单元格扫描在 4000 行封顶——超出部分不会"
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
    for sheet, spec in _iter_random_targets(wb):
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
    plan = _plan_random_writes(wb, random_values, notes)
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
    if file_is_locked(path):
        raise RuntimeError(
            f"汇总表正被其它程序占用（可能已在 WPS/Excel 中打开）：{path}\n"
            "请先关闭该文件后重试——否则本工具写入的参数会被 WPS 中已打开的版本覆盖，"
            "导致修改被静默丢弃。")
    import openpyxl  # lazy：openpyxl 加载较重，仅离线写盘路径需要（ADR-3 保留的函数级延迟）
    wb = openpyxl.load_workbook(path)
    cs, cc = _apply_random_to_wb(wb, random_values)
    _save_xlsm_preserve_macro(wb, path)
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
        if file_is_locked(path):
            raise RuntimeError(_LOCKED_MSG.format(path=path)) from _e
        raise
    try:
        # 不传开关时**连参数都不出现**：既有测试桩 `lambda wb, vals, notes=None`
        # 与保存配置链逐字不变（「不传 ⇒ 原路径」不能只是「传个 None」）。
        if sheet_values is None:
            return _plan_random_writes(wb, random_values, notes)
        return _plan_random_writes(wb, random_values, notes, sheet_values)
    finally:
        wb.close()


def _write_plan_into(wb_com, plan) -> None:
    """把写计划逐格写进**已打开**的 COM 工作簿（不 Save、不 Close、不起实例）。

    抽出来给两个调用方共用，避免"逐格语义"（公式前缀剥离 / 数值走 `.Value`）
    出现第二份实现而悄悄漂移：
      · :func:`com_random_write` —— 自建 DispatchEx 实例（离线"仅保存配置"路径）；
      · :func:`write_in_session`  —— 写进 run_core 已握着的 wb（ADR-1 决策①）。
    """
    for sheet, addr, text, is_formula in plan:
        rng = wb_com.Worksheets(sheet).Range(addr)
        if is_formula:
            # 【2026-09-06 P2-11 热修】openpyxl 读到的原始 OOXML 公式带
            # _xlfn./_xlpm. 前缀（LET 等新函数的存储态），WPS COM 的
            # .Formula 拒收该形式（scode 0x8FE3…，曾致 UAT-C 随机写回
            # 失败）。COM 侧必须写用户级公式文本：剥离两类前缀。
            # openpyxl 后端继续用原始前缀文本（其 XML 存储要求不变）。
            rng.Formula = text.replace("_xlfn.", "").replace("_xlpm.", "")
        else:
            rng.Value = text


def _cell_same(disk, mem) -> bool:
    """磁盘值与会话内存值是否等价（公式忽略 OOXML 前缀差异，数值按 1e-9 比）。"""
    if disk is None and mem in (None, ""):
        return True
    d = str(disk).replace("_xlfn.", "").replace("_xlpm.", "").strip()
    m = str(mem).replace("_xlfn.", "").replace("_xlpm.", "").strip()
    if d == m:
        return True
    try:
        return abs(float(d) - float(m)) <= 1e-9
    except (TypeError, ValueError):
        return False


def mismatched_cells(wb, path: str, plan: list, limit: int = 8) -> list[str]:
    """逐格比对「磁盘值」与「会话内存值」，返回不一致的 ``表!地址``（最多 ``limit`` 条）。

    为什么必须有这道校验：:func:`write_in_session` 的写计划来自**磁盘**（openpyxl
    只读扫描），而写入目标是**内存**里那个已被 WPS 打开的 wb。两者在正常情况下一致；
    若用户在 WPS 里改过参数块且**未保存**，同一地址的内容就不同 —— 直接写会覆盖
    用户的修改；更糟的是用户若增删过行列，地址会整体错位 ⇒ **参数写到错误的单元格**
    （比"覆盖磁盘"更隐蔽：表格看起来有数字、但写错了位置）。

    故宁可拒绝并要求先保存，也不"猜"。
    """
    # ADR-3-lazy: 一致性校验只在"会话内写入"这条路径上用，且只做只读扫描
    import openpyxl
    try:
        book = openpyxl.load_workbook(path, data_only=False)
    except OSError as exc:
        # 🔴【2026-10-17 修复】原为 `return []` —— 读盘失败时返回"零处不一致"，
        # 调用方据此判定"校验通过"并继续写入。可实际是**根本没比对过**：
        # 磁盘读不到 ⇒ 无法证明地址一致 ⇒ 却当成一致 ⇒ 参数写进可能已错位的单元格。
        # 属"静默放过"：既不报错也不拒绝，只在事后表现为数据写错格。
        # 取向与函数自身一致（"宁可拒绝也不猜"）：读不到就拒绝，并把原因说清楚。
        raise RuntimeError(
            "无法读取汇总表的磁盘副本，随机参数的一致性校验**未能执行**，"
            "故拒绝写入（否则可能写到已经错位的单元格）：%s\n"
            "请确认文件未被独占、可正常打开后重试。" % exc) from exc
    bad: list[str] = []
    try:
        for sheet, addr, _text, _is_formula in plan:
            if sheet not in book.sheetnames:
                bad.append(f"{sheet}!{addr}（磁盘上无此表）")
            else:
                disk_val = book[sheet][addr].value
                try:
                    mem_val = wb.Worksheets(sheet).Range(addr).Formula
                except Exception:
                    mem_val = None
                if not _cell_same(disk_val, mem_val):
                    bad.append(f"{sheet}!{addr}")
            if len(bad) >= limit:
                break
    finally:
        book.close()
    return bad


def write_in_session(wb, path: str, random_values: dict[str, dict[str, float]],
                     notes: list | None = None,
                     sheet_values: dict[str, bool] | None = None) -> tuple[int, int]:
    """在**当前会话已打开**的工作簿上注入随机参数（ADR-1 决策① 的落地形态）。

    与 :func:`com_random_write` 的区别**只在生命周期**：

    | | `com_random_write` | 本函数 |
    |---|---|---|
    | 实例 | 自建 `DispatchEx` 隔离实例 | 复用调用方已打开的 wb |
    | Open / Save / Close | 全包 | **全不做**（随后的宏执行会写盘） |
    | `file_is_locked` 拦截 | 有 | **无**（文件开着是本路径的前提，不是异常） |

    ⚠ **不做占用拦截是刻意的**：ADR-1 §1 问题 2 记的正是「写前拦截」与「复用已开工作簿」
    两个目标相反 —— 在会话内复用路径上再拦一次，等于把这条路径本身禁掉。

    ⚠ **计划仍由 openpyxl 读磁盘构建**（`_plan_random_writes`，保证与 openpyxl 后端逐格
    等价）。这意味着：若用户在 WPS 里改过结构且**未保存**，磁盘地址与内存地址可能错位。
    调用方必须先确认"内存态与磁盘一致"（见 run_core 侧的校验步骤），否则会把参数写到
    错误单元格 —— 那比"覆盖磁盘"更隐蔽。

    返回 (修改表数, 修改单元格数)。
    """
    if sheet_values is None:
        plan = _plan_random_writes_from_disk(path, random_values, notes)
    else:
        plan = _plan_random_writes_from_disk(path, random_values, notes, sheet_values)
    if not plan:
        return 0, 0
    _write_plan_into(wb, plan)
    return len({p[0] for p in plan}), len(plan)


def com_random_write(path: str, random_values: dict[str, dict[str, float]],
                    notes: list | None = None) -> tuple[int, int]:
    """WPS COM 写后端（I3 默认）：用 DispatchEx 起隔离实例，逐格回写 random_values。

    与 _apply_random_values_openpyxl 产物逐格等价（tests/verify_random_inject_equivalence.py
    证明：6 表 / 42 参数，TOL=1e-9）。写盘前 file_is_locked 拦截；Save 语义风险由
    「DispatchEx 隔离实例（不复用用户已开 WPS）+ 占用拦截」双重化解。

    【2026-10-17 1a · 占用检查后移】原实现在函数**第一行**就 ``file_is_locked`` 并抛错，
    于是「汇总表正开着 WPS」这一状态在本函数里等于**致命**；而 ``run_core._open_session``
    把同一状态当作**可复用**（"已在本实例打开则绝不再次 Open…直接复用"，有 ``test_s1_*``
    守护）。两者都在 core/ 内，处置相反 ⇒ 编排层谁先执行谁说了算，而桌面端
    （``app_window``）恰好在本函数**之前**无条件调用它，于是 S1 复用路径在"有每表参数"时
    实际不可达（ADR-1 §1 问题 2 描述的就是这个矛盾）。

    现改为：**先只读扫描建计划**（这一步不写盘、不需要独占），
    ``if not plan`` 先行早退（零参数时本函数什么都不做，不该因文件开着而中止整次运行），
    **只在确实要写时**才做占用检查 —— 前置拦截的原目的（防 COM Save 覆盖用户在 WPS
    的未存修改）在此刻依然成立，且不再误拦"没什么可写"的常见场景。

    ⚠ 不要"只调顺序"就算修完：ADR-1 决策① 要求的是**迁入 run_core 的 COM 会话内复用
    同一 wb**（1b），那一步才能真正消除跨实例接缝。本次 1a 只对齐两端行为。

    返回 (修改表数, 修改单元格数)。"""
    plan = _plan_random_writes_from_disk(path, random_values, notes)
    changed_sheets = len({p[0] for p in plan})
    changed_cells = len(plan)
    if not plan:
        return 0, 0
    # 确实要写盘了 —— 此时才拦占用（原目的不变：防本次写入被 WPS 内存态回滚）。
    if file_is_locked(path):
        raise RuntimeError(_LOCKED_MSG.format(path=path))
    import win32com.client  # lazy：仅 COM 后端需要
    # 强制晚期绑定：本模块不经 com_support 引入 COM，需自行安装，
    # 否则会撞上 pywin32 gen_py 早绑定缓存残缺
    # （AttributeError: ... gen_py.<GUID> has no attribute 'CLSIDToClassMap'）。
    # 幂等；装不上不掩盖 —— 随后的 DispatchEx 会因 gen_py 缓存残缺抛
    # AttributeError，被下方 _errs 收集后转成可读中文错误抛出（失败照常可见）。
    with contextlib.suppress(Exception):
        from monitor_tool.core.com_support import ensure_late_binding
        ensure_late_binding()
    # 【2026-09-17 修复 · ProgID 单点硬编码】原先只 DispatchEx("KET.Application")。
    # 该 ProgID 在标准 WPS 安装下存在，但精简/绿色版或仅注册 ET.Application 的
    # 机器上会直接抛异常，随机注入整条路径失效（配置已落盘、随机参数没写）。
    # 项目既有约定（constants.PROG_IDS、wps_automation 的拉起逻辑）是按候选表
    # 逐个尝试，这里对齐：首个成功的即用，全失败则抛出可读错误。
    app = None
    _errs = []
    for _prog in PROG_IDS:
        try:
            app = win32com.client.DispatchEx(_prog)
            break
        except Exception as e:
            _errs.append(f"{_prog}: {e}")
    if app is None:
        raise RuntimeError("无法启动 WPS 表格（已尝试 {}）：{}".format(", ".join(PROG_IDS), "; ".join(_errs)))
    try:
        app.Visible = False
        app.DisplayAlerts = False
        app.ScreenUpdating = False
        wb_com = app.Workbooks.Open(path)
        try:
            _write_plan_into(wb_com, plan)
            wb_com.Save()
        finally:
            wb_com.Close(SaveChanges=False)   # 已 Save
    finally:
        # 数据安全：仅当实例中已无其它工作簿时才退出，避免误关用户文档
        try:
            remaining = int(app.Workbooks.Count)
        except Exception:
            remaining = 1
        if remaining <= 0:
            # 写盘与计数都已完成并返回给调用方；Quit 失败只剩一个空转的 et.exe，
            # 且本实例已无工作簿（上面已数过），不会被用户当成有未存文档的窗口。
            # run_core 的收尾本就按 PID 清理残留 WPS，故此处抑制即可。
            with contextlib.suppress(Exception):
                app.Quit()
    return changed_sheets, changed_cells


def _apply_random_values(path: str, random_values: dict[str, dict[str, float]],
                        notes: list | None = None) -> tuple[int, int]:
    """独立入口：把面板随机参数写回模板（供运行线程在宏前调用）。
    单次加载 + 单次原子保存；返回 (修改表数, 修改单元格数)。

    【2026-09-05 I3】按 _RANDOM_WRITE_BACKEND 选择写后端：
      - "com"（默认）：WPS COM（wb.Save，原生保全，根除 openpyxl 销毁部件隐患）；
      - "openpyxl"：zip 原地替换（回退用，MONITOR_RANDOM_BACKEND=openpyxl）。

    【2026-09-02 P0-B】写盘前必须先做占用检查（见 com_random_write / _apply_random_values_openpyxl 内部）。"""
    if _RANDOM_WRITE_BACKEND == "openpyxl":
        return _apply_random_values_openpyxl(path, random_values, notes)
    return com_random_write(path, random_values, notes)
