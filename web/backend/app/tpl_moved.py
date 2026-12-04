# -*- coding: utf-8 -*-
"""【A-30 · §264】已在别处有**专用入口**的配置字段 —— Web 端只留一条「去哪改」的指针。

为什么单列一个模块：`tplconfig.py` 是大模块（受行数预算管辖、只允许瘦身），
而这张「哪个字段在哪个页面显示」的表属于**呈现层**，与配置的读/写没有关系。

⚠ 只是「**不在这里显示**」：`values` 里仍照常读出/写回（同一个 `/templates/<id>/config`），
  专用入口（设置页「天气与联网」卡）就是靠 `values` 读写它们的 ⇒ 摘的是**显示面**，不是数据面。
"""
from __future__ import annotations

from typing import Any

#: `key -> (分组标题, 专用入口在哪)`；同组字段合成一条指针。
MOVED: dict[str, tuple[str, str]] = {
    "ENABLE_CAIYUN": ("天气 API 开关", "设置 → 天气与联网"),
    "ENABLE_QWEATHER": ("天气 API 开关", "设置 → 天气与联网"),
    "ENABLE_SENIVERSE": ("天气 API 开关", "设置 → 天气与联网"),
    "ENABLE_OPENMETEO": ("天气 API 开关", "设置 → 天气与联网"),
}


def visible(fields: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """过滤掉已被专用入口接管的字段（只影响**列表渲染**，不影响 ``values``）。"""
    return [f for f in fields if f.get("key") not in MOVED]


def pointers() -> list[dict[str, Any]]:
    """给前端渲染的「去哪改」指针（按分组标题合并）。"""
    out: dict[str, dict[str, Any]] = {}
    for key, (label, where) in MOVED.items():
        item = out.setdefault(label, {"label": label, "where": where, "keys": []})
        item["keys"].append(key)
    return list(out.values())