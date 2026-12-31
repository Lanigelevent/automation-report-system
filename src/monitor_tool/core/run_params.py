"""运行参数归一的**单一权威源**（桌面面板与 Web API 共用；2026-10-03 工程化轮）。

背景（审查确认的接缝）：桌面侧运行前钳制（app_window）与 Web 侧 ``_clean_run_params``
各自实现同一套口径，一致性只靠注释约定 —— 且已产生真实分歧：Web 对 sleepScale 只要求
``>0``，**inf 会被放行**（它是 time.sleep 的乘数 → 执行线程永久挂起），而桌面侧的
「[0,10] 内有限数」规则是经审查的正确契约（负值让 sleep 抛错被吞、inf/nan 挂起，
均不可放行）。本模块把散落三处的归一收拢为一组**纯函数**：桌面面板、Web API、
run_core 入口（normalize_*）全部改为调用这里，不再各自维护第二份口径。

语义总纲（与桌面版一致）：
  · 非法/越界一律**回落默认**，不报错中断 —— 两条路径遇到同一坏输入行为相同，
    可对照、可回归（项目「Web 与桌面同口径」的既定原则）；
  · 唯一例外：rounds 超上界**钳到上限** ——「要 400 轮只跑 1 轮」比「要 400 轮
    跑 365 轮」更偏离用户意图（2026-09-25 对齐决策）。
  · 返回 ``(值, 是否回落/钳制)`` 二元组：桌面侧用第二元素保留面向用户的告警日志
    （行为保持），Web/引擎侧忽略之。零依赖 UI，可在纯 CPU 门禁里穷举单测。
"""
from __future__ import annotations

import math
import re
from typing import Any

from monitor_tool.core.constants import MACRO_DEFAULT, ROUNDS_MAX

_PDF_MODES = ("com", "dialog")
_RECALC_MODES = ("full", "auto", "minimal")


def coerce_rounds(v: Any, default: int = 1, lo: int = 1, hi: int = ROUNDS_MAX) -> tuple[int, bool]:
    """逐轮轮数 K → ``(整数, 是否回落/钳制)``。

    非法或低于下限回落 default；超过上界**钳到 hi**（见模块 docstring 的例外说明）。
    ⚠ ``int(float('inf'))`` 抛的是 **OverflowError**（不是 ValueError）——Flask 的
    JSON 解析允许 ``Infinity`` 字面量进来，漏接会把「非法回落」契约变成 500。
    """
    try:
        n = int(v)
    except (TypeError, ValueError, OverflowError):
        return default, True
    if n < lo:
        return default, True
    if n > hi:
        return hi, True
    return n, False


def coerce_seed(v: Any, default: int = 0, lo: int = 0, hi: int = 2147483647) -> tuple[int, bool]:
    """确定性随机种子 → ``(整数, 是否回落/钳制)``。0 = 保持真随机（默认）。

    【2026-10-18】为什么单独归一而不是复用 `coerce_rounds`：
    语义不同——本轮种子**允许 0**（= 关闭），而轮数下限是 1；用同一函数会让
    "0" 被当成非法回落，反而把"关闭"变成"开某个种子"。

    边界：
      · 非整数 / inf / nan ⇒ 回落 default(0) 并标记（**绝不静默当成某个种子**）；
      · 负数 ⇒ 回落 0（负种子无意义，且会让 `SIN` 参数空间与正数重叠）；
      · 超过 hi ⇒ 钳到 hi 并标记（保持"能跑但可见"）。
    """
    try:
        n = int(v)
    except (TypeError, ValueError, OverflowError):
        return default, True
    if n < lo:
        return default, True
    if n > hi:
        return hi, True
    return n, False


def resolve_random_seed(cfg: Any) -> tuple[int, str | None]:
    """装配期归一「确定性随机种子」，并把"用户设了但用不了"变成**用户可见**提示。

    取值优先级与 ``run_core`` 装配处一致：显式字段 ``random_seed`` 优先，否则取配置表里的
    ``RANDOM_SEED``（配置表读出来一律是**字符串**）。返回 ``(种子, 提示或 None)``：
    0 = 保持真随机；非空提示由调用方挂进 ``RunResult.template_warnings``（摘要逐条显示）。

    🔴 为什么必须给提示：此前那条 ``or`` 链把非法值**静默归 0** ⇒ 用户在「维护·诊断」
    填了一个种子、跑出来的数却不可复现，界面上一个字都没有（bool-024 待决项）。
    """
    raw = getattr(cfg, "random_seed", None)
    if not raw:                       # 0/None/"" ⇒ 回退配置表（与旧 `or` 链同序）
        raw = (getattr(cfg, "config_values", None) or {}).get("RANDOM_SEED", None)
    seed, changed = coerce_seed(raw)
    text = "" if raw is None else str(raw).strip()
    if not changed or text in ("", "0"):
        return seed, None
    if seed == 0:
        return 0, ("确定性随机种子「%s」不是合法整数或超出范围 ⇒ 本次按真随机运行，"
                   "数值**不可复现**（请检查「维护·诊断」里的种子输入）。" % (raw,))
    return seed, ("确定性随机种子「%s」超出上限 ⇒ 本次按 %d 运行（数值可复现）。"
                  % (raw, seed))


def coerce_sleep_scale(v: Any, default: float = 1.0,
                       lo: float = 0.0, hi: float = 10.0) -> tuple[float, bool]:
    """等待时间系数 → ``(有限浮点数, 是否回落)``。合法域 ``[lo, hi]``，0 合法（= 不等待）。

    边界依据（桌面版 P2 审查注释，沿用为全项目契约）：负值让 ``time.sleep`` 抛错
    并被上层吞掉（静默跳过日报表刷新）；inf/nan 令线程永久挂起 —— 三者都不可放行。
    """
    try:
        f = float(v)
    except (TypeError, ValueError):
        return default, True
    if not math.isfinite(f):
        return default, True
    if f < lo or f > hi:
        return default, True
    return f, False


def coerce_pdf_mode(v: Any) -> str:
    """PDF 导出方式归一化（纯函数）。未知/非法值一律回落 "com"。

    默认取 "com" 的依据：实测 dialog 19.8s/份 vs com 1.3s/份（约 15×），像素差
    0.0000%，且 com 不抢前台焦点（run_core docstring 同源记录）。
    """
    s = str(v or "").strip().lower()
    return s if s in _PDF_MODES else "com"


def coerce_recalc_mode(v: Any) -> str:
    """日报表重算模式归一化（纯函数）。未知/非法值一律回落 "full"（保守）。"""
    s = str(v or "").strip().lower()
    return s if s in _RECALC_MODES else "full"


#: SEC-11：宏名只允许 Unicode 字母/数字/下划线（含中文宏名，如「一键合并执行」/`MF_X`）；
#: 含空白、引号、标点的名字一律回落默认 —— 防把任意字符串交给 `app.Run`。
_MACRO_NAME_RE = re.compile(r"^\w+$")


def coerce_macro(v: Any, default: str = MACRO_DEFAULT) -> str:
    """执行宏名：去空白；空串/非法字符回落默认宏（与 run_core 的宏名解析兜底同语义）。"""
    s = str(v or "").strip()
    if not s or not _MACRO_NAME_RE.fullmatch(s):
        return default
    return s


def needs_run_confirmation(rounds: int, periods: int, threshold: int = 10) -> bool:
    """是否需要在运行前弹确认（U-6 · 2026-11-11 真实用户模拟）。

    只对大额操作发问：期数或逐轮轮数**超过 10** 时，误点一次就要等很久、
    还会往汇总表里追加难以撤销的多期数据；小额日常操作不加摩擦。

    纯函数：阈值与边界可以穷举单测，GUI 只负责弹窗。
    """
    try:
        return int(rounds) > threshold or int(periods) > threshold
    except (TypeError, ValueError):
        # 非法值不在这里猜——调用方在更早的校验里已经拦下；不弹窗。
        return False


def format_run_summary(periods: Any, interval: Any, start: Any, rounds: Any,
                       date_count: int = 0) -> str:
    """运行参数摘要一行文案（U-7 · 2026-11-11 真实用户模拟）。

    用户不必来回滚动对比四个输入框：这行把当前生效的口径压成一句。
    日期清单优先（与 `_collect_values` 的口径一致），此时明确写出“忽略期数/间隔”，
    避免“填了清单还在看期数”这种自相矛盾的展示。
    """
    _p = str(periods or "1").strip() or "1"
    _i = str(interval or "1").strip() or "1"
    _s = str(start or "").strip()
    _r = str(rounds or "1").strip() or "1"
    if date_count > 0:
        return "日期清单 %d 期 · 轮数 %s（清单优先，期数/间隔忽略）" % (date_count, _r)
    return "期数 %s · 间隔 %s 天 · 起始 %s · 轮数 %s" % (
        _p, _i, _s or "自动", _r)


def coerce_bool(v: Any) -> bool:
    """布尔归一（单一权威源）。**空/None 回落 False**，不猜。

    背景（2026-10-06 审查#4）：`exportPdf` 此前在两处各自 `bool(...)` ——
    `api.common._clean_run_params` 与 `engine._run_com`。两处都"能用"，但它是
    同一条业务语义的**两个实现**，与本模块存在的理由（运行参数归一单源）相悖：
    将来若要支持 `"false"` / `"0"` 这类表单常见字符串，必须改两处，漏一处即
    "界面勾了没生效"这类静默不一致。故收进这里。

    刻意**不做** `"false"/"0"/"no"` 的字符串真值判断：那属于"猜用户意图"，
    与 `complement` 类判定一样容易在两边演化出分歧。前端发的是真布尔，
    字符串真值表若真需要，应作为独立决策单独加并同步文档。
    """
    if v is None:
        return False
    if isinstance(v, str):
        return v.strip().lower() not in ("", "0", "false", "no", "off", "none")
    return bool(v)
