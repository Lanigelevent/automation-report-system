# -*- coding: utf-8 -*-
"""【§264】天气取数回调的**装配判定** —— 把「谁都不联网」这条产品承诺收在一处。

为什么单独一个模块
------------------
`engine.py` 与 `weather_fetch.py` 都已**顶格**占满各自的行数预算（只允许瘦身），
而这条判定是**装配层**的事（要同时看运行期开关与模板里的四个 `ENABLE_*`），
塞进任何一边都得先拆模块 ⇒ 独立成这里，两边各改一行即可（零行数增量）。

为什么要这条判定
----------------
2026-11-07 起天气取数**默认由本工具自己做**（`weather_fetch.maybe_fetcher`）。
若不同时看用户的「全部关闭天气 API（离线 / 涉密用）」，就会出现最难看的那种语义反转：
**用户关掉了厂商 API，工具转身自己去问 Open-Meteo** —— 那张卡对涉密场景的承诺当场失效。
⇒ 四个 `ENABLE_*` **全关**时，本工具也不联网，返回一个「空结果 + 原因」的回调
（而不是 None：运行日志里要留下「为什么没接管」，不静默像没开一样）。
"""
from __future__ import annotations

from typing import Any, Callable

from .weather_fetch import maybe_fetcher

#: 四个厂商开关（与设置页「天气与联网」卡、宏的 `ENABLE_*` 同一批键）。
PROVIDER_KEYS = ("ENABLE_CAIYUN", "ENABLE_QWEATHER", "ENABLE_SENIVERSE", "ENABLE_OPENMETEO")
#: 视为「关」的字面量。⚠ 缺键**视为开** —— 与宏 `getVal` 的默认一致（默认 true）。
_OFF = ("0", "false", "off", "no")


def providers_all_off(config_values: dict[str, str]) -> bool:
    """四个厂商开关是否**全关**（缺键视为开）。"""
    return all(str(config_values.get(k, "true")).strip().lower() in _OFF for k in PROVIDER_KEYS)


def make_fetcher(template_path: str,
                 config_values: dict[str, str]) -> Callable[[Any], tuple[dict[str, str], str]] | None:
    """装配取数回调：运行期开关关 ⇒ ``None``；四个厂商全关 ⇒ 「不联网」回调；否则正常回调。"""
    fn = maybe_fetcher(template_path)
    if fn is None or not providers_all_off(config_values):
        return fn

    def _offline(day: Any) -> tuple[dict[str, str], str]:
        return {}, ("四个厂商开关全关（设置页「天气与联网」里选了离线 / 涉密）⇒ "
                    "本工具也不联网取天气，保持宏写的那一行")

    return _offline