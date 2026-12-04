# -*- coding: utf-8 -*-
"""弹窗标题关键字白名单守卫（F7 加固）。

背景：看门狗 _watcher 与告警处理 _try_handle_wps_alert 用 DIALOG_TITLE_KEYWORDS
（配合 WPS_DIALOG_CLASSES 强信号）判定哪些顶层窗口是「WPS 弹窗」并自动确认/关闭。
原列表混入用户工程域名词「监测」——而 WPS 自身对话框标题绝不含用户域名（"监测"是
监测工作簿标题高频词）。保留它会令多工作簿同开时，看门狗把「另一张监测工作簿」
误判为 WPS 弹窗并尝试点击/关闭，可能误关用户文档。F7 已移除「监测」。

本测试守护该白名单不被重新混入域名词，同时确认真实 WPS 对话框信号仍在。

2026-10-07 迁 pytest（R1 第六批 · 计数型）
-------------------------------------------
原为 `_harness._ok/_bad` 计数式：有 `test_*` 函数、**零 assert**，pytest 路径恒真。
2 条 base 保留为 assert msg；PASS 文案保留在 docstring，**不写成 `assert True, ...`**。
"""
import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (_ROOT, os.path.join(_ROOT, "src"),
           os.path.dirname(os.path.abspath(__file__))):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import pytest  # noqa: E402


def test_no_domain_term_in_keywords():
    """白名单不得含用户工程域名词（如「监测」），否则会误判用户工作簿为 WPS 弹窗。

    PASS 文案（迁移前 `_ok` 记录）：白名单不含用户工程域名词
    """
    from monitor_tool.wps.wps_window import DIALOG_TITLE_KEYWORDS
    # 域名词黑名单：一旦回灌即判红（按用户工程语境扩展）
    domain_terms = {"监测", "管廊", "基坑", "位移", "沉降", "测斜"}
    leaked = [t for t in domain_terms if t in DIALOG_TITLE_KEYWORDS]
    assert not leaked, "白名单不含用户工程域名词"       # 局部 leaked 带具体混入词


def test_real_wps_signals_present():
    """真实 WPS 对话框信号必须保留（看门狗依赖它们识别模态框）。

    PASS 文案（迁移前 `_ok` 记录）：真实 WPS 对话框信号保留
    """
    from monitor_tool.wps.wps_window import DIALOG_TITLE_KEYWORDS
    must = ("提示", "确认", "错误", "失败", "警告")
    missing = [k for k in must if k not in DIALOG_TITLE_KEYWORDS]
    assert not missing, "真实 WPS 对话框信号保留"        # 局部 missing 带缺失项


# ---------------------------------------------------------------------------
# run_all_tests 的退出码契约垫片。
# ⚠ 删掉这段 = 门禁静默失效：`run_all_tests.run_one()` 以子进程跑本脚本并取退出码。
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))