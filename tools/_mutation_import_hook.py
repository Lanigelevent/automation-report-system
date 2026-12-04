# -*- coding: utf-8 -*-
"""pytest 插件：把一个**被测模块**的导入重定向到变异副本（W1-4 变异试点专用）。

为什么需要它
------------
变异测试的每个变异体都必须让**被测模块**换成"改坏的那一版"，而测试文件自己
会把 ``<repo>/src`` 插到 ``sys.path[0]``（见 ``tests/test_*.py`` 头部）⇒
靠 ``PYTHONPATH`` 改不动导入目标。本插件改用 ``sys.meta_path`` 前缀拦截：
**只**接管 ``MUTATION_TARGET`` 指定的那一个模块名，其余导入照旧走真实包。

用法（由 ``tools/_mutation_pilot.py`` 拉起，不手工调用）::

    PYTHONPATH=<repo>/tools \
    MUTATION_TARGET=monitor_tool.core.readback \
    MUTATION_FILE=<临时目录>/readback.py \
    python -m pytest <目标测试文件> -p _mutation_import_hook ...

环境变量缺失时插件**什么也不做**（防止被误加载到正常测试会话里）。
"""
from __future__ import annotations

import importlib.abc
import importlib.util
import os
import sys

_TARGET = os.environ.get("MUTATION_TARGET", "")
_MUTANT = os.environ.get("MUTATION_FILE", "")
#: 拦截发生时就写这个文件（runner 用它证明"变异体真的被导入过"）。
#: 【§464】没有这条凭据，"测试全绿 ⇒ 判 survived"可能是**变异根本没生效**
#: （目标模块从未被导入 / 钩子被别的 finder 抢先）⇒ 基线上那句"等价"毫无依据。
_MARKER = os.environ.get("MUTATION_MARKER", "")


class _MutantFinder(importlib.abc.MetaPathFinder):
    """把 ``TARGET`` 这一个模块名解析到变异副本文件。"""

    def find_spec(self, fullname, path=None, target=None):  # noqa: D102 - 接口实现
        if fullname != _TARGET:
            return None
        if _MARKER:
            # 写不进去就响亮失败（与"副本不存在"同口径）：没这条凭据，
            # runner 会把"未生效"读成"存活"，比没有判据更坏。
            with open(_MARKER, "a", encoding="utf-8") as fh:
                fh.write("%s\t%s\n" % (fullname, _MUTANT))
        return importlib.util.spec_from_file_location(fullname, _MUTANT)


if _TARGET and _MUTANT:
    if not os.path.isfile(_MUTANT):
        # 变异副本不存在 = runner 侧缺陷 ⇒ 必须响亮失败，不能静默退回真模块
        # （退回去就等于把所有变异体都判成"存活"，基线会变成一句谎话）。
        raise SystemExit("[mutation-hook] 变异副本不存在：%s" % _MUTANT)
    sys.meta_path.insert(0, _MutantFinder())
