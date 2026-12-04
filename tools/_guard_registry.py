# -*- coding: utf-8 -*-
"""守卫注册表的**唯一读取入口**（`tools/_guards.toml`）。

为什么有这个模块
----------------
2026-10-22 之前，每新增一个守卫要碰 4~5 个地方（脚本本体、孤儿闸门登记、
CI 静态守卫清单、ci.yml 的步骤、本地消费者表、文档）⇒ 「一天连踩三次守卫陈旧」
不是偶发，是**结构性税负**（路线图 R5-1）。

⇒ 现在注册表是**单一事实源**，本模块只负责"读它"，并给三个消费者一个稳定接口：

  · ``tests/run_all_tests.py::_TOOLS_DECLARED``   ← 孤儿闸门登记条目
  · ``tools/_verify_ci_static_guard_coverage.py``  ← CI 静态守卫清单
  · ``tests/test_ci_only_guards_locally.py``       ← 本地消费者表
  · ``tools/_verify_guard_registry.py``（元守卫）  ← 四方一致性

⚠ 本模块**只读**、零副作用、不 import 任何被守卫的模块（避免循环依赖）。
"""
from __future__ import annotations

import os
import tomllib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REGISTRY_PATH = os.path.join(ROOT, "tools", "_guards.toml")

#: 注册表里 scope 的取值
SCOPE_STATIC = "static"
SCOPE_LOCAL = "local"


def registry_path() -> str:
    """注册表文件路径。"""
    return REGISTRY_PATH


def load_registry() -> list[dict]:
    """读注册表，返回守卫条目列表（每条含 id/path/purpose/scope/selftest/local_consumer）。

    :raises FileNotFoundError: 注册表不存在（**判红**，不静默返回空 ⇒ 空表会让人以为
        "本仓没有守卫"）
    """
    with open(REGISTRY_PATH, "rb") as fh:
        data = tomllib.load(fh)
    guards = data.get("guard")
    if not isinstance(guards, list) or not guards:
        raise ValueError("守卫注册表为空或结构不符：%s" % REGISTRY_PATH)
    return guards


def guard_entries() -> dict[str, str]:
    """守卫登记条目：``{文件名: 用途说明}``（孤儿闸门登记用）。

    键是 **basename**（与 ``_TOOLS_DECLARED`` 的键口径一致）。
    """
    out: dict[str, str] = {}
    for g in load_registry():
        path = str(g.get("path") or "")
        name = path.split("/")[-1]
        purpose = str(g.get("purpose") or "").strip()
        out[name] = purpose or ("守卫（注册表未写 purpose）")
    return out


def static_guards() -> list[str]:
    """进 CI 静态守卫清单的守卫（``scope = "static"``）——文件名列表。

    口径与旧的手写清单**逐字一致**（迁移时按同一集合生成，故可直接替换）。
    """
    return [str(g.get("path") or "").split("/")[-1]
            for g in load_registry() if g.get("scope") == SCOPE_STATIC]


def local_consumers() -> list[str]:
    """有本地消费者的守卫（``local_consumer = true``）——**仓库相对路径**（正斜杠）。

    口径：``tests/test_ci_only_guards_locally.py`` 的那张表用的就是仓库相对路径
    （它要与 ci.yml 做字符串比对 ⇒ 必须正斜杠）。
    """
    return [str(g.get("path") or "")
            for g in load_registry() if g.get("local_consumer")]
