"""配置字段值校验 —— **B 域单一权威源**（2026-10-06 · E 项）。

背景（审查 E 项 / 架构评估 B 域）
------------------------------------------------------------------------------
桌面 `app_window._collect_values` 与 Web `tplconfig.clean_values` 此前**各写一份**
同样的校验：同一张配置表、同一套规则、同一批中文文案，却分处两个文件、各自演化。
最硬的证据是整数上界 —— 桌面硬编码 `1 <= iv <= 3650` / `1 <= iv <= 3660`，
Web 另写一张 `INT_BOUNDS = {"GEN_PERIODS": (1, 3650), "GEN_INTERVAL_DAYS": (1, 3660)}`。
两份真值、零守卫，改一侧另一侧静默分歧。

本模块把规则收成**一处**，两端都变成消费者。桌面与 Web 的差别只剩两件事，
且都显式化、不再隐含在代码里：
  · **文案前缀**：桌面文案含表名（`f"{name} 的「{label}」…"`），Web 不含。
    由参数 `label_prefix` 控制，默认空串（= Web 口径）。
  · **开关校验**（只接受当前识别出的监测表）：那是"工作表开关"而非"配置字段"，
    仍留在各自一侧（Web 的 `clean_switches` / 桌面的 sheet_vars），不在本模块。

遍历语义（**显式决定，不再是隐性差异**）
------------------------------------------------------------------------------
按 **schema 遍历** + **未知键单独报错**，两者共存：
  · schema 遍历：保证"漏传的键按默认值/不处理"，与桌面现状一致（桌面控件没动就不提交）；
  · 未知键报错：保证"打错字/已废弃的键"不会被静默写进配置表（Web 原有行为，桌面亦需）。

⚠️ 为什么不"按输入遍历"（Web 旧做法）：那样 schema 里没被提交的键就**完全不被校验**，
而两个入口的"哪些键被提交"必然不同（桌面按控件、Web 按 JSON），会让同一份数据在两端
得到不同校验结论 —— 那才是把隐性差异固化进 core。

**错误文案逐字沿用桌面现状**（桌面 UI 文案是既有用户约定，改动会让"同一个坏值在
桌面/Web 两种说法"，比校验本身更伤）。`tests/test_gui_logic.py`（桌面侧） 与
`web/backend/tests/test_config_validate_cross.py` 以行为断言逐字锁定。
"""
from __future__ import annotations

import datetime
import math
import re
from typing import Any, Callable, cast

from monitor_tool.core.constants import (
    _KIND_PARAMS,
    CONFIG_SCHEMA,
    GEN_SETTINGS_FIELDS,
)
from monitor_tool.core.date_plan import parse_date_list

# 整数类字段的合法区间（**单一源**；此前桌面硬编码、Web 另写 INT_BOUNDS）。
# 与模板宏上限一致 —— 宏本身也写不了超过 3650 期。
INT_BOUNDS: dict[str, tuple[int, int]] = {
    "GEN_PERIODS": (1, 3650),
    "GEN_INTERVAL_DAYS": (1, 3660),
}

_TRUTHY = ("true", "1", "yes", "on", "是")


def _fields() -> list[tuple[str, ...]]:
    """schema 全部字段（CONFIG_SCHEMA 各段 + GEN_SETTINGS_FIELDS），单源取自 constants。"""
    out: list[tuple[str, ...]] = []
    for grp in CONFIG_SCHEMA:
        for sec in grp.get("sections") or []:
            out.extend(sec.get("fields") or [])
    out.extend(GEN_SETTINGS_FIELDS)
    return out


def _truthy(v: Any) -> bool:
    """布尔字符串归一（表单/JSON 都可能给字符串）。与桌面/Web 旧实现同口径。"""
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return v != 0
    return str(v).strip().lower() in _TRUTHY


def _clean_bool(value: Any) -> str:
    """bool 类字段 → 规范的 "true"/"false" 字符串（表单/JSON 都可能给字符串）。"""
    return "true" if _truthy(value) else "false"


# 字段清洗器的公共签名：`(值, 错误文案)` 二者互斥（有错误时值为 None）。
# `ErrorFn` 是主函数内按 label_prefix / with_key 定制的文案构造闭包。
ErrorFn = Callable[[str, str], str]
# CONFIG_SCHEMA 的字段元组：(key, label, type, default, desc[, choices])
Field = tuple[Any, ...]


def _clean_int(key: str, val: str, err: ErrorFn) -> tuple[str | None, str | None]:
    """int 类字段 → ``(规范字符串, 错误文案)``；两者互斥（有错误时值为 None）。"""
    if val == "":
        # 留空静默写 "0" 是历史 bug：期数为 0 会让运行"报完成却一列未追加"。
        return None, err(key, "不得为空（请填写整数）")
    try:
        iv = int(val)
    except ValueError:
        return None, err(key, "必须是整数（当前：%s）" % val)
    lo, hi = INT_BOUNDS.get(key, (None, None))
    # 上下界必须同时存在才做区间校验（只守 lo 不守 hi 会在 hi 缺省时崩溃）
    if lo is not None and hi is not None and not (lo <= iv <= hi):
        return None, err(key, "应在 %d~%d 之间（当前：%d）" % (lo, hi, iv))
    return str(iv), None


def _clean_enum(f: Field, val: str, err: ErrorFn) -> tuple[str | None, str | None]:
    """enum 类字段 → ``(取值, 错误文案)``。"""
    choices = f[5] if len(f) > 5 else None   # 元组 = (key,label,type,default,desc,choices)
    if choices and val not in choices:
        return None, err(f[0], "取值非法（应为 %s 之一，当前：%s）"
                         % ("/".join(choices), val))
    return val, None


def _clean_str(key: str, val: str, err: ErrorFn) -> tuple[str | None, str | None]:
    """str 类字段 → ``(取值, 错误文案)``，含两项专项格式校验（与桌面现状逐字一致）。"""
    if key == "GEN_START_DATE" and val:
        if not re.match(r"^\d{4}-\d{2}-\d{2}$", val):
            return None, err(key, "格式应为 YYYY-MM-DD（当前：%s）" % val)
        try:
            datetime.datetime.strptime(val, "%Y-%m-%d")
        except ValueError:
            return None, err(key, "不是有效日期（当前：%s）" % val)
    if key == "GEN_DATE_LIST" and val:
        # §273：解析收口到 core/date_plan（scan = 全局扫，strict = 拦 2/30 这类假日期）。
        # ⚠ 文案形态是契约：先判「一个日期形态都没扫到」，再判「扫到了但不合法」——
        #    顺序反过来会把 2026-02-30 报成"未包含任何合法日期"。
        plan = parse_date_list(val, mode="scan", strict_calendar=True)
        if not plan.valid and not plan.invalid:
            return None, err(key, "未包含任何合法日期（需 YYYY-MM-DD / YYYY/MM/DD / "
                                  "YYYY年M月D日，分号或换行分隔）")
        if plan.invalid:
            # 拦 2026-02-30 这类会被 JS Date 静默进位成下月的假日期
            return None, err(key, "含无效日历日期（请检查月份/月末日，最多显示前 5 个）：%s"
                             % "、".join(plan.invalid[:5]))
    return val, None


def clean_config_values(raw: dict[str, Any] | None,
                        label_prefix: str = "",
                        strict_unknown: bool = True,
                        with_key: bool = False) -> tuple[dict[str, str], list[str]]:
    """按 schema 校验配置值。返回 `(clean, errors)`；**errors 非空时调用方必须一个键都不写**。

    :param raw: 提交上来的键值对（可以为空 dict）
    :param label_prefix: 文案前缀。桌面传表名（`"墙身测斜"`）→ 文案成为
        `"墙身测斜 的「连续生成期数」…"`；Web 传空串 → `"「连续生成期数」…"`。
    :param strict_unknown: 未知键是否报错（默认报）。关掉它只会让打错的键被静默吞掉。
    :param with_key: 错误文案里是否带 `(配置键)`。**两端现状不同，故显式化为参数**：
        桌面旧文案是 `「连续生成期数」(GEN_PERIODS) 不得为空…`（带键，便于日志检索与
        界面定位 `_focus_first_error`）；Web 旧文案是 `「连续生成期数」不得为空…`（不带键，
        界面上方已有字段标签）。两者都**逐字保留**，不强行统一 ——
        统一就要改掉某一端用户已习惯的文案，那是产品决定不是重构决定。

    【2026-10-17 L5 拆分】原为单块 cc36 / 104 行的分派循环（全仓 src 侧复杂度前列）。
    按字段类型拆出 ``_clean_bool`` / ``_clean_int`` / ``_clean_enum`` / ``_clean_str``
    四个纯函数，各返回 ``(值, 错误文案)`` 且两者互斥，主函数只留「遍历 schema + 分派 +
    未知键」的编排。**错误文案逐字未动**（含桌面文案里那个括号后的空格），
    由 ``web/backend/tests/test_config_validate_cross.py`` 的 8 条用例（含两条判别力注入）
    守住两端一致性。
    """
    raw = raw or {}
    by_key: dict[str, tuple[str, ...]] = {f[0]: f for f in _fields()}
    clean: dict[str, str] = {}
    errors: list[str] = []

    def _err(key: str, msg: str) -> str:
        """按**桌面版既有文案格式**拼一条校验错误（标签 + 可选原始键 + 说明）。

        桌面面板与 Web 面板共用本函数 —— 文案形态是两端一致性的一部分，
        改动会让用户在两处看到近似但不相同的报错。
        """
        label = by_key.get(key, (key,))[1]
        head = "%s「%s」" % (label_prefix, label) if label_prefix else "「%s」" % label
        if with_key:
            # ⚠ 括号后那个空格是桌面旧文案的一部分（`f"「{label}」({key}) {msg}"`），
            # 逐字保留 —— 差一个空格也是"文案变了"，用户会看到两个近似报错。
            head += "(%s) " % key
        return head + msg

    # ---- 未知键：先单独挑出来报错（不与取值错误混在一起，便于界面定位）----
    if strict_unknown:
        for key in raw:
            if key not in by_key:
                errors.append("%s不是已知配置项（拒绝写入，避免在配置表里留垃圾键）" % key)

    # ---- 按 schema 遍历（漏传的键不处理，交给默认值/不写）----
    for f in _fields():
        key, ftype = f[0], f[2]
        if key not in raw:
            continue
        value = raw[key]
        if ftype == "bool":
            clean[key] = _clean_bool(value)
            continue

        val = ("" if value is None else str(value)).strip()
        if ftype == "int":
            cleaned, problem = _clean_int(key, val, _err)
        elif ftype == "enum":
            cleaned, problem = _clean_enum(f, val, _err)
        else:
            cleaned, problem = _clean_str(key, val, _err)
        if problem is not None:
            errors.append(problem)
            continue
        clean[key] = cleaned if cleaned is not None else ""
    return clean, errors


# ---------------------------------------------------------------------------
# 每表随机参数的**语义**校验（2026-10-17 全面审查修复轮 · P1-2）
#
# 缺口：桌面与 Web 各写一份、且**覆盖范围不同**——
#   · 桌面 `app_window._collect_random_values`：只判 `kind == "inline"`，
#     于是 `let` 类表把「随机下限/上限」填反**没有任何提示**；
#   · Web `engine._random_params_problem`：认 `min/max` **或** `NoiseMin/NoiseMax`，
#     但**与 kind 无关** ⇒ 它拦得住 let 表，桌面拦不住。
# 后果不是报错，而是 RAND 区间反向、产出范围异常的取值且无人告知（静默错数据）。
#
# 收口方式：**按 kind 从参数表推出上下界键对**，不写死两组 token ——
# 否则下一个 kind 又要漏一次（这正是两端当初分叉的成因）。
# ---------------------------------------------------------------------------
def limit_pair_for(kind: str) -> tuple[str, str] | None:
    """该 kind 的「同一随机区间上下界」键对；无此语义返回 ``None``。

    判据：参数 label 以「下限」/「上限」**结尾**（唯一数据源 ``_KIND_PARAMS``）。

    · ``let``    → ``("NoiseMin", "NoiseMax")``  「随机下限」/「随机上限」
    · ``inline`` → ``("min", "max")``            「本次变化量下限」/「本次变化量上限」
    · ``block``  → ``None``                      「Δ下限(-)」/「Δ上限(+)」带括号后缀：
      它们是**正负两个方向的幅度**，不是同一区间的上下界，比较大小没有意义
      （Δ下限=-1.53 而 Δ上限=0.8，"下限<上限"成立纯属巧合，反过来填并非错误配置）。
    """
    # constants 里三张参数表的元素类型因 int/float 混排被推成 object；
    # 这里只按位置解包 (token, label, default, ptype)，故 cast 到 Any 元组即可。
    params = cast(list[tuple[Any, ...]], _KIND_PARAMS.get(kind) or [])
    low = next((t for t, label, *_ in params if label.endswith("下限")), None)
    high = next((t for t, label, *_ in params if label.endswith("上限")), None)
    return (low, high) if low and high else None


def desktop_limit_message(sheet: str, low: float, high: float) -> str:
    """桌面口径的「随机上下限填反」文案（逐字沿用既有 UI 文案，勿改）。

    为什么放在 core 而不是 app_window：冻结层（ADR-7）余量为零，任何净增都要先过
    边界评审；而这段文案本就是"同一个判定、两种说法"里的一侧，与 `clean_config_values`
    的 `label_prefix` 同族 —— 判定与两套文案都在 core，两端只负责选一个。
    """
    return "{} 的随机下限({:g})应不大于上限({:g})".format(sheet, low, high)


def random_params_problem(values: dict[str, dict[str, Any]] | None,
                          *, desktop: bool = False) -> list[str]:
    """检查每表随机参数的「下限 > 上限」，返回人类可读问题列表（空=通过）。

    桌面与 Web **共用本函数**（此前两端各一份、覆盖不同）。按各 kind 的键对匹配，
    因此既不需要调用方提供 kind，也不会把 ``block`` 的正负幅度误判成区间反向。

    ``desktop=True`` 走桌面文案（「X 的随机下限(a)应不大于上限(b)」），默认 Web 口径
    （「X 的下限(a)大于上限(b)」）。与 `clean_config_values` 的 ``label_prefix``
    同一思路 —— **判定共用，文案各表**：为了统一实现而改动用户可见文案，
    比校验本身更伤（会让同一个坏值在两端有两种说法）。

    ⚠ 有限性单独判：``NaN > NaN`` 恒 False，只比较大小会让 NaN 静默漏检
    （本项目既有红线：数值入口须补 ``math.isfinite``）。

    【2026-11-16 表级值域】区间校验之外，另按 **token 名**判限差/步长的符号。
    🔴 两者口径**不同**，别照抄逐点路径的「一律 >0」：
      · **限差 >= 0**：``MaxDeviation<0`` ⇒ 每格都被判越限 ⇒ 整表拉向 0。
        ``=0`` 是**合法的边界场景** —— E2E 双限差套件正是用「本次限差=0 /
        累计限差=0」验证「该维全部被夹」（`verify_dual_tolerance_live.py`）。
        把它判成非法会让真机套件整批红，且挡掉用户合法的"全夹"配置。
      · **步长 > 0**：``CorrectionStep=0`` ⇒ ``CEILING(x,0)=0`` ⇒ 修正静默失效。
    逐点路径 `point_params._check_spec` 的 `alarm > 0` 是**它自己 UI 的语义**
    （逐测点 CSV 不用于这种退化场景），不能照搬到表级。
    原始需求见 `code-review-param-integrity-2026-10-17.md` 行动清单第 2 项：
    「给 `MaxDeviation >= 0`、`CorrectionStep > 0` 加值域」——按它逐字执行。
    token 清单取自 ``_KIND_PARAMS`` 的 label（"限差"/"步长"），不硬编码表名。
    """
    _fmt = desktop_limit_message if desktop else (
        lambda s, lo, hi: f"{s} 的下限({lo:g})大于上限({hi:g})")
    problems: list[str] = []
    pairs = [p for p in (limit_pair_for(k) for k in ("inline", "let", "block")) if p]
    # 按 label 取「限差 / 步长」token（唯一源 _KIND_PARAMS），含 let 的
    # MaxDeviation/MaxDeviationNow/CorrectionStep 与 block 的 I17/I18。
    # 🔴 两类分开：限差 >=0（0 合法，E2E 用它做全夹场景）、步长 >0。
    _limit_tokens = {
        token for params in _KIND_PARAMS.values()
        for token, label, *_ in params if label.endswith("限差")
    }
    _step_tokens = {
        token for params in _KIND_PARAMS.values()
        for token, label, *_ in params if label.endswith("步长")
    }
    for sheet, params in (values or {}).items():
        if not isinstance(params, dict):
            continue
        for tokens, floor, op in ((_limit_tokens, 0, "<"), (_step_tokens, 0, "<=")):
            for token in tokens:
                if token not in params:
                    continue
                try:
                    val_f = float(params[token])
                except (TypeError, ValueError):
                    continue
                bad = val_f < floor if op == "<" else val_f <= floor
                # 🔴 非有限数**不能**靠 isfinite 当"跳过"：NaN 的两个比较恒 False
                # ⇒ 会把 NaN 静默漏检（本仓数值入口红线）。要么明确报，要么由符号判据拦。
                if not math.isfinite(val_f):
                    problems.append(f"{sheet} 的「{token}」不是有限数（{val_f}）")
                elif bad:
                    problems.append(f"{sheet} 的「{token}」{op}{floor}（{val_f:g}）不合法")
        for low_key, high_key in pairs:
            if low_key not in params or high_key not in params:
                continue
            low, high = params[low_key], params[high_key]
            try:
                low_f, high_f = float(low), float(high)
            except (TypeError, ValueError):
                # 形状/类型问题由各端的入参清洗负责（Web: _clean_random_params；
                # 桌面: _collect_values 的逐字段校验），这里不重复报同一件事。
                continue
            if not (math.isfinite(low_f) and math.isfinite(high_f)):
                problems.append(f"{sheet} 的「{low_key}/{high_key}」不是有限数")
                continue
            if low_f > high_f:
                problems.append(_fmt(sheet, low_f, high_f))
    return problems
