# -*- coding: utf-8 -*-
"""批次三态判定（§333 · A-35 闭环）—— `_classify_batch` 的契约与判别力。

守什么
------
`tests/run_all_tests.py` 的逐套件结果是**三态**（PASS / SKIPPED / FAIL），而旧汇总
用 ``not ok`` 收集 failed —— 但 ``ok`` 按设计只在 PASS 时为 True（B1：SKIPPED 不是
PASS）⇒ SKIPPED 恒被算成失败，导致：

1. 那条「SKIPPED 有凭据**可放行**（rc=0）、但文案必须标非全绿」的分支**永不可达**
   （死代码）；
2. 日志把「环境不具备」与「我把产品改坏了」混成同一句"失败套件"
   （2026-11-15 §331 实测：`逐轮+PDF导出` rc=1 与 `定时调度` rc=2 并列成
   "失败套件：A、B"，读的人分不清哪个该修代码、哪个该配环境）。

本文件钉住三件事：
* **分类正确**：failed 只收 FAIL；SKIPPED 单独成列；
* **不放宽**：半数及以上被跳过 ⇒ 判红（防「160/163 跳过」也绿）；
* **接线正确**：主流程**真的**在调 `_classify_batch`（不是抽了函数仍走旧路径）。

最后一条为什么必须有：纯函数测试只证明"这函数算得对"，证明不了"main 用了它"——
本仓吃过「守卫抽了但没接线」的亏（同源教训：`_verify_weather_upstream` 一开始只在
CI 里被调用）。所以这里用一个 **spy 包住真函数跑一次真 `main()`**，而不是读源码文本
做字面断言（ADR-6 明令禁止那种写法）。
"""
from __future__ import annotations

import os
import sys

import pytest

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for _p in (_ROOT, os.path.join(_ROOT, "src")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import run_all_tests as _rat  # noqa: E402


def _row(name, status):
    """造一条 `_run_suites` 形状的结果行：``(name, ok, detail, status)``。"""
    return (name, status == "PASS", "detail", status)


# --------------------------------------------------------------------------- #
# 一、分类：三态分开计
# --------------------------------------------------------------------------- #
def test_all_pass_gives_rc0():
    rc, passed_n, failed, skipped, veto = _rat._classify_batch(
        [_row("a", "PASS"), _row("b", "PASS")],
        stale=[], undeclared=[], orphans=[])
    assert rc == 0
    assert (passed_n, failed, skipped, veto) == (2, [], [], None)


def test_fail_only_gives_rc1_and_names_only_fail():
    rc, passed_n, failed, skipped, _veto = _rat._classify_batch(
        [_row("a", "PASS"), _row("b", "FAIL")],
        stale=[], undeclared=[], orphans=[])
    assert rc == 1
    assert passed_n == 1
    assert failed == ["b"], "failed 只收 status=FAIL 的套件：%r" % (failed,)
    assert skipped == []


def test_minority_skip_is_passable_but_listed():
    """**A-35 的核心**：少数有凭据的 SKIP 可放行（rc=0），但必须在 skipped 里点名。"""
    rc, passed_n, failed, skipped, veto = _rat._classify_batch(
        [_row("a", "PASS"), _row("b", "PASS"), _row("c", "PASS"), _row("d", "SKIPPED")],
        stale=[], undeclared=[], orphans=[])
    assert rc == 0, "少数有凭据的 SKIP 不该把整批判红（旧实现就是这么错的）"
    assert failed == [], "SKIPPED 绝不能被算进 failed"
    assert skipped == ["d"]
    assert veto is None
    assert passed_n == 3, "SKIPPED 不得并入通过数（B1）"


def test_mixed_fail_and_skip_reports_each_in_own_column():
    """混合场景：失败与跳过必须分两列 —— 这正是 §331 日志读不清的那一格。"""
    rc, _passed_n, failed, skipped, _veto = _rat._classify_batch(
        [_row("崩了", "FAIL"), _row("没环境", "SKIPPED"), _row("ok", "PASS")],
        stale=[], undeclared=[], orphans=[])
    assert rc == 1
    assert failed == ["崩了"]
    assert skipped == ["没环境"]


# --------------------------------------------------------------------------- #
# 二、不放宽：护栏
# --------------------------------------------------------------------------- #
def test_half_or_more_skipped_is_vetoed():
    """半数及以上被跳过 ⇒ 判红（否则「160/163 跳过」也会绿 ⇒ 拿 rc=0 去写凭据）。"""
    rows = [_row("s%d" % i, "SKIPPED") for i in range(3)] + [_row("p", "PASS")]
    rc, _passed_n, _failed, skipped, veto = _rat._classify_batch(
        rows, stale=[], undeclared=[], orphans=[])
    assert rc == 1, "3/4 被跳过必须判红"
    assert veto and "3/4" in veto, veto
    assert len(skipped) == 3


def test_all_skipped_is_vetoed():
    rc, _passed_n, _failed, _skipped, veto = _rat._classify_batch(
        [_row("only", "SKIPPED")], stale=[], undeclared=[], orphans=[])
    assert rc == 1 and veto, "1/1 跳过 = 什么也没验 ⇒ 必须判红"


def test_just_under_half_is_not_vetoed():
    """护栏边界：2/5 = 40% < 一半 ⇒ 放行但点名（不能把护栏做成"见 SKIP 就红"）。"""
    rows = [_row("s%d" % i, "SKIPPED") for i in range(2)] + [
        _row("p%d" % i, "PASS") for i in range(3)]
    rc, _passed_n, _failed, skipped, veto = _rat._classify_batch(
        rows, stale=[], undeclared=[], orphans=[])
    assert rc == 0 and veto is None, (rc, veto)
    assert len(skipped) == 2


def test_credential_problems_go_into_failed():
    """凭据类问题（过期 / 未登记 / 未收录）必须与真失败同列 —— 它们是门禁漏洞。"""
    rc, _passed_n, failed, _skipped, _veto = _rat._classify_batch(
        [_row("ok", "PASS")],
        stale=["x.py"], undeclared=["y.py"], orphans=["z.py"])
    assert rc == 1
    assert any("过期跳过凭据" in f for f in failed), failed
    assert any("未登记的整文件跳过" in f for f in failed), failed
    assert any("未收录套件" in f for f in failed), failed


# --------------------------------------------------------------------------- #
# 三、接线：主流程真的在调它
# --------------------------------------------------------------------------- #
def test_main_actually_calls_classify_batch(monkeypatch, capsys):
    """跑一次真 `main()`（选跑一个快套件），用 spy 证明 `_classify_batch` 被调用。

    为什么不用"读源码找 `_classify_batch(` 字面量"：ADR-6 明令禁止；
    而且字面量在场也证明不了运行时真被走到（可能被短路/异常绕开）。
    """
    calls = []
    real = _rat._classify_batch

    def _spy(*args, **kwargs):
        calls.append((args, kwargs))
        return real(*args, **kwargs)

    monkeypatch.setattr(_rat, "_classify_batch", _spy)
    rc = _rat.main(["--only-scripts=test_dep_direction.py"])
    capsys.readouterr()
    assert calls, "主流程没有调用 _classify_batch ⇒ 判定仍走旧路径（抽了函数没接线）"
    assert rc == 0, "选跑一个全绿套件应 rc=0"


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))
