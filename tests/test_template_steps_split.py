# -*- coding: utf-8 -*-
"""W2-3 · JSA 步骤机拆分后的**结构契约**（§144 · 2026-10-30）。

为什么需要这一套
----------------
``template_steps.py`` 从 1681 行拆成「门面 + 6 个语义化子模块」后，**行为等价**由
黄金基线（``tools/_golden_patch_macro.py check``）与 ``test_template_macro.py``
守着；但拆分本身引入三类**新的**可回归点，行为测试看不见：

  1. **顺序漂移**：``_PATCH_STEPS`` 是唯一执行顺序表。少一项、换两项，行为测试
     可能仍绿（多数步幂等且互相独立），真机才炸。⇒ 冻结「名字 + 顺序」。
  2. **门面复刻**：拆完后最容易犯的错是「门面里再抄一份步骤」⇒ 同一语义两处实现
     （本仓头号禁忌）。⇒ 断言门面上的步骤/助手与子模块里是**同一函数对象**。
  3. **依赖回流**：步骤子模块彼此 import 会形成网状依赖（再过几轮就成环），
     门面里长出函数则说明「门面」名存实亡。⇒ AST 断言依赖方向与门面形状。

判据全部是**导入对象身份 / AST 结构**，不读源码文本做字面匹配（ADR-6）。

判别力（变异实证，2026-10-30 实测）
----------------------------------
  · 把 ``_PATCH_STEPS`` 里任意两项交换 ⇒ 用例 1 立即红；
  · 在门面里加一个同名 ``def _step_01_m1`` 覆盖再导出 ⇒ 用例 2 红（对象不同）；
  · 给 ``template_steps_detect.py`` 加一行 import 兄弟步骤模块 ⇒ 用例 3 红。
"""
from __future__ import annotations

import ast
import os
import sys

import pytest

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for _p in (_ROOT, os.path.join(_ROOT, "src"), _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from monitor_tool.core import template_js_text  # noqa: E402
from monitor_tool.core import template_steps  # noqa: E402
from monitor_tool.core import template_steps_detect  # noqa: E402
from monitor_tool.core import template_steps_extras  # noqa: E402
from monitor_tool.core import template_steps_prefill  # noqa: E402
from monitor_tool.core import template_steps_prefill_rows  # noqa: E402
from monitor_tool.core import template_steps_vectorize  # noqa: E402
from monitor_tool.core import template_steps_writeback  # noqa: E402

#: 定义的**真实归属**（改拆分边界时必须同步本表 —— 这只是索引，不是第二份实现）
STEP_HOME = {
    **{name: template_steps_prefill for name in (
        "_step_01_m1", "_step_02_prefill", "_step_03_batch", "_step_04_date_list",
        "_step_05_fix_rate", "_step_06_prev_value", "_step_07_silent_complete",
        "_step_08_silent_gate", "_step_09_fixrate_batch", "_step_10_switch_cache")},
    **{name: template_steps_detect for name in (
        "_step_11_detect_batch", "_step_12_block_hdr", "_step_13_append_next",
        "_step_14_detect_filter", "_step_15_scope_hoist", "_step_16_gen_fallback",
        "_step_17_silent_fix", "_step_18_recog")},
    **{name: template_steps_writeback for name in (
        "_step_19_sanitize", "_step_20_batch_structure", "_step_21_compat_helpers",
        "_step_22_shift_snapshot", "_step_23_shift_batch", "_step_24_prefill_batch")},
    "_step_25_fixrate_vectorize": template_steps_vectorize,
    **{name: template_steps_extras for name in (
        "_step_26_block_hdr_restore", "_step_27_weather_refresh",
        "_step_28_weather_history", "_step_29_prefill_new_column")},
    "_step_30_prefill_rows": template_steps_prefill_rows,
}

#: 执行顺序（**顺序即语义**——注释里写明的依赖：20/21/22/23/24/25/26/27/28/29 都在
#: 19 sanitize 之前；22 在 23 之前；06 在 25 之前。任何调整都必须重跑黄金基线 + 真机）
EXPECTED_ORDER = [
    "_step_01_m1", "_step_02_prefill", "_step_03_batch", "_step_04_date_list",
    "_step_05_fix_rate", "_step_06_prev_value", "_step_07_silent_complete",
    "_step_08_silent_gate", "_step_09_fixrate_batch", "_step_10_switch_cache",
    "_step_11_detect_batch", "_step_12_block_hdr", "_step_13_append_next",
    "_step_14_detect_filter", "_step_15_scope_hoist", "_step_16_gen_fallback",
    "_step_17_silent_fix", "_step_18_recog",
    "_step_20_batch_structure", "_step_21_compat_helpers", "_step_22_shift_snapshot",
    "_step_23_shift_batch", "_step_24_prefill_batch", "_step_25_fixrate_vectorize",
    "_step_26_block_hdr_restore", "_step_27_weather_refresh", "_step_28_weather_history",
    "_step_29_prefill_new_column", "_step_30_prefill_rows", "_step_19_sanitize",
]

#: 文本助手（同样必须**同一对象**，否则「门面里的 _find_block」与实际用的不是一份）
HELPERS = (
    "dedup_top_functions", "strip_top_level_module_export", "brace_extract",
    "_replace_for_loop", "_find_block", "hoist_nested_functions",
)


def test_patch_steps_order_is_frozen():
    """``_PATCH_STEPS`` 必须是这 30 个函数、按这个顺序（顺序即语义）。"""
    got = [f.__name__ for f in template_steps._PATCH_STEPS]
    assert got == EXPECTED_ORDER, (
        "步骤机执行顺序漂移！\n  期望：%r\n  实际：%r\n"
        "（顺序表是唯一真源；调整必须重跑 tools/_golden_patch_macro.py check + 真机 E2E）"
        % (EXPECTED_ORDER, got))
    # 同一个函数对象不得出现两次（重复执行会二次注入 ⇒ 幂等假象掩盖真问题）
    assert len({id(f) for f in template_steps._PATCH_STEPS}) == len(EXPECTED_ORDER)


@pytest.mark.parametrize("name", EXPECTED_ORDER)
def test_facade_reexports_same_objects(name):
    """门面是**纯再导出**：``template_steps.X is 子模块.X``（防门面里再抄一份）。"""
    home = STEP_HOME[name]
    assert getattr(template_steps, name) is getattr(home, name), (
        "%s 在门面与 %s 里不是同一对象 —— 门面里又定义了一份（同一语义两处实现）"
        % (name, home.__name__))
    assert name in vars(home), "%s 的归属表已过期（%s 里没有它）" % (name, home.__name__)


@pytest.mark.parametrize("name", HELPERS)
def test_text_helpers_reexported(name):
    """文本助手同样必须是同一对象（步骤模块直接 import 真源）。"""
    assert getattr(template_steps, name) is getattr(template_js_text, name), (
        "%s 在门面与 template_js_text 里不是同一对象" % name)


def test_facade_defines_no_functions():
    """门面只该有「导入 + 编排表」：顶层不得定义任何函数/类（否则又长回去了）。"""
    tree = ast.parse(open(template_steps.__file__, encoding="utf-8").read())
    defs = [n.name for n in tree.body
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))]
    assert defs == [], "门面里出现了顶层定义 %r —— 逻辑回流，应搬进语义化子模块" % defs


@pytest.mark.parametrize("mod", [
    template_steps_prefill, template_steps_detect, template_steps_writeback,
    template_steps_vectorize, template_steps_extras, template_js_text,
])
def test_dependency_direction_is_acyclic(mod):
    """步骤模块只许依赖「文本层 + 常量真源」，**不得**彼此 import、不得碰 template_patch。"""
    allowed = {
        "monitor_tool.core.template_js_text",
        "monitor_tool.core.template_vba",
        "monitor_tool.core.template_patch_jsa",
    }
    tree = ast.parse(open(mod.__file__, encoding="utf-8").read())
    got = {n.module for n in ast.walk(tree)
           if isinstance(n, ast.ImportFrom) and n.module}
    illegal = {m for m in got
               if m.startswith("monitor_tool.core.") and m not in allowed}
    assert not illegal, (
        "%s 依赖了禁向模块 %r —— 步骤模块之间必须互不依赖（防网状/环），"
        "也不能反向 import template_patch" % (os.path.basename(mod.__file__), sorted(illegal)))


# --------------------------------------------------------------------------- #
# run_all_tests 的退出码契约垫片（删掉 = 本套件在门禁里静默不执行）
# --------------------------------------------------------------------------- #
if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))
