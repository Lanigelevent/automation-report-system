# -*- coding: utf-8 -*-
"""变异执行器的「变异体真的被导入过」凭据（§464）。

为什么需要这条判据
------------------
变异结论只有一种来源：**被测模块换成了改坏的那一份**，然后测试红了。
如果钩子没拦住（目标模块这套测试根本没导入 / 被别的 finder 抢先 / 名字写错），
`rc == 0` 只说明"原模块的测试全绿" —— 与这个变异体毫无关系。
这时判 ``survived`` 就会在基线上写下一句"等价"，**比没有判据更坏**：
没有人会去复核一句"已证等价"。

⇒ runner 现在要求钩子写一份"已拦截"凭据（``MUTATION_MARKER``），没有就降级 ``error``。
本文件测的是这条机制**两个方向都有判别力**：

* 测试没导入目标模块 ⇒ 必须 ``error`` 且明说"未被导入"（不是 survived）；
* 测试导入了目标模块 ⇒ 该杀的要杀、该活的要活（证明凭据不是"一律放行"）。

⚠ 这两个用例都跑真 pytest 子进程（合成模块放 tmp_path），**不碰仓内源码**。
"""
from __future__ import annotations

import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for _p in (_ROOT, os.path.join(_ROOT, "src"), _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from tools import _mutation_pilot as mp  # noqa: E402

_SOURCE = (
    "def less(a, b):\n"
    "    return a < b\n"
)


def _mutant(detail: str = "Lt->Gt"):
    for m in mp.enumerate_mutants(_SOURCE):
        if m.detail == detail:
            return m
    raise AssertionError("合成样本里没有 %s 这个变异体：%r"
                         % (detail, [(m.line, m.detail) for m in mp.enumerate_mutants(_SOURCE)]))


def test_unimported_target_is_error_not_survived(tmp_path):
    """测试**不导入**目标模块 ⇒ 必须判 error 并明说"未被导入"。

    ⚠ 这正是"未生效被读成存活"的形态：合成模块的测试永远绿（它压根没引用被测函数），
      把变异体改坏也不会有任何反应。若判 survived，基线会把它记成"已证等价"。
    """
    test_file = tmp_path / "test_nothing.py"
    test_file.write_text("def test_ok():\n    assert 1 == 1\n", encoding="utf-8")
    # cwd 取夹具目录、测试名用 basename：若把 %TEMP% 下的**绝对**路径交给 pytest，
    # rootdir 会落到 %TEMP% 并去收集一堆临时目录（撞上已删目录 ⇒ rc=2 收集错误）。
    module = {"target": "synthetic_noimport", "tests": [test_file.name]}
    workdir = str(tmp_path / "wd1")
    os.makedirs(workdir, exist_ok=True)

    res = mp._run_mutant(sys.executable, module, _mutant(), _SOURCE, workdir,
                         cwd=str(tmp_path))

    assert res["status"] == "error", res
    assert res.get("not_imported") is True, res
    assert "未被导入" in res["tail"], res["tail"]


def test_imported_target_keeps_real_verdict(tmp_path):
    """测试**导入了**目标模块 ⇒ 判据照常生效（改坏 `a < b` 必须被杀）。

    反向保障：上一条只证明"不进则报错"，这条证明"进了就照常判"，
    否则 runner 大可以"一律报 error"来假装严谨。
    """
    test_file = tmp_path / "test_less.py"
    test_file.write_text(
        "from synthetic_imported import less\n"
        "\n"
        "def test_less():\n"
        "    assert less(1, 2) is True\n"
        "    assert less(2, 1) is False\n",
        encoding="utf-8")
    module = {"target": "synthetic_imported", "tests": [test_file.name]}
    workdir = str(tmp_path / "wd2")
    os.makedirs(workdir, exist_ok=True)

    bad = mp._run_mutant(sys.executable, module, _mutant(), _SOURCE, workdir,
                         cwd=str(tmp_path))
    assert bad["status"] == "killed", bad
    assert os.path.isfile(os.path.join(workdir, "imported.ok")), "拦截凭据必须落盘"


def test_known_hang_anchor_rejects_same_operator_line_collision(monkeypatch):
    """KNOWN_HANGS 漂移校验不只认「行号+算子」：同算子别行不得冒充登记行。"""
    src = (
        "def f(a, b):\n"
        "    while a <= b:\n"
        "        pass\n"
        "    if a <= 0:\n"
        "        break\n"
    )
    mutants = mp.enumerate_mutants(src)
    key = ("synthetic", 4, "LtE->GtE")
    monkeypatch.setattr(mp, "KNOWN_HANGS", {key: "原因"})
    monkeypatch.setattr(mp, "KNOWN_HANG_ANCHORS", {key: "if a <= 0:"})
    assert mp._known_hang_drift("synthetic", mutants, src) == []
    shifted = (
        "def f(a, b):\n"
        "    x = 0\n"
        "    while a <= b:\n"
        "        if a <= 1:\n"
        "            pass\n"
        "    return a\n"
    )
    drift = mp._known_hang_drift("synthetic", mp.enumerate_mutants(shifted), shifted)
    assert drift and drift[0][0] == key and drift[0][1].startswith("anchor-mismatch"), drift


# --------------------------------------------------------------------------- #
# 子进程入口（`run_all_tests.run_one()` 以子进程跑本脚本并取退出码）
# ⚠ 缺这段 = 主套件里本套件**零输出** ⇒ 被判 EMPTY（红）。
# --------------------------------------------------------------------------- #
if __name__ == "__main__":
    import pytest

    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))
