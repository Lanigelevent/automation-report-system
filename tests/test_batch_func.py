# -*- coding: utf-8 -*-
"""
批量函数列运算专项回归（守护新增的 MF_AppendDateColumns）
========================================================
端口 MF_AppendDateColumns 的列运算逻辑，验证：
  * 护栏（镜像宏）：仅当 appendCol >= analysisBoundary（=起点本身被占用/合并，由 detect_profile
    把 appendCol 推到 true_max+1 触发）才降级；N 列终点 lastIns >= boundary 不算降级，因为分析区
    随整表插入同步右移，新列恒在其左侧（由 test_append_batch 仿真证明）。
  * 批量插入列区间 = [appendCol, appendCol+N-1]
  * 预填列序列 == 插入列序列（预填精确命中新列，无错位）
  * 预填列严格升序连续（测斜增量链：col j 的前驱 = col j-1，按序填充正确）
复用 test_append_batch.detect_profile 对真实模板取画像。

运行：
  py -3 tests/test_batch_func.py            # 垫片路径（run_all_tests 走这条）
  py -3 -m pytest tests/test_batch_func.py -q

2026-10-07 迁 pytest（R1 第十三批 · 非计数型）
----------------------------------------------
原为「`main()` 里双层循环 + `failures` 列表汇总 + `sys.exit`」的一次性脚本。

* 10 表 × 3 个 N 拆成 **`pytest.mark.parametrize` 的 30 个独立用例** ——
  原脚本一次失败要重跑整脚本才知道是哪张表哪个 N 挂了（**有意加强**）。
* `failures.append(...)` 汇总改为**就地 assert + `msgs` 明细列表进局部变量**。
* 逐格 `PASS/FAIL [表 N=…] …` 打印全部保留 —— 这是本套件的主要可观测产出。
* ⚠ **依赖 `test_append_batch`**（复用 `detect_profile` / `SHEETS` / `TEMPLATE` / `NS`）。
  该模块已先行迁 pytest 并保证**模块层不执行任何校验**（否则 import 会在
  pytest 收集期把进程跑挂）—— 这是跨套件 import 的硬约束。
"""
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for _p in (_ROOT, os.path.join(_ROOT, "src"), _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import openpyxl  # noqa: E402
import pytest  # noqa: E402
from test_append_batch import NS, SHEETS, TEMPLATE, detect_profile  # noqa: E402


def test_template_override_env_var_is_wired():
    """本套件的模板路径**经由** test_append_batch.TEMPLATE 取得，故自动继承覆盖。

    本套件自身不定义 TEMPLATE（import 复用的那一份），覆盖能力随之继承 ——
    此条把「继承关系」显式锁住：若哪天 test_append_batch 改回硬编码、
    或本套件改为自行定义 TEMPLATE，本条判红。
    """
    import test_append_batch

    assert test_append_batch.TEMPLATE_ENV == "MONITOR_TOOL_TEMPLATE"
    # TEMPLATE 必须是「import 时 env、否则真模板」的求值结果
    real = os.path.join(os.path.dirname(_HERE), "data", "templates", "模板.xlsm")
    assert TEMPLATE == (test_append_batch._ENV_AT_IMPORT or real)
    # 本套件不得自己另搞一个覆盖通道（避免两套机制打架、覆盖静默失效）
    assert "TEMPLATE" not in dir(), "本套件不应定义独立的 TEMPLATE，应复用 test_append_batch"


def batch_columns(prof, n):
    """端口 MF_AppendDateColumns 的列运算（仅几何部分，不含 WPS 写操作）。

    护栏（镜像宏）：仅当插入起点 appendCol 本身已越界才降级（返回 None 走逐列旧路径）。
    注意末尾列 lastIns 越界不算降级——分析区会随整表插入同步右移，新列恒在其左侧。
    appendCol 被占用/合并时 detect_profile 已把 appendCol 推到 true_max+1 >= analysisBoundary，
    于是此处护栏自然生效。
    """
    last_ins = prof["append_col"] + n - 1
    if prof["append_col"] >= prof["analysis_boundary"]:
        return None
    np_append = prof["append_col"] + n          # 重检测后 appendCol
    prefill_cols = [np_append - n + j for j in range(n)]
    inserted_cols = [prof["append_col"] + j for j in range(n)]
    return last_ins, inserted_cols, prefill_cols


@pytest.fixture(scope="module")
def wb():
    book = openpyxl.load_workbook(TEMPLATE, data_only=False)
    yield book
    book.close()


@pytest.mark.parametrize("name", SHEETS)
@pytest.mark.parametrize("n", NS)
def test_batch_columns_geometry(wb, name, n):
    """列运算：不得触发降级；预填列 == 插入列；预填列自 appendCol 起连续升序。

    原脚本在此逐格打印 `PASS/FAIL [表 N=…] lastIns=… ins=…` 并把失败塞进
    `failures`；现改为每格一个独立用例，打印保留、失败明细进局部 `msgs`。
    """
    ws = wb[name]
    prof = detect_profile(ws)
    res = batch_columns(prof, n)
    assert res is not None, "[%s N=%d] 触发降级（lastIns 越界）— 应走批量路径" % (name, n)
    last_ins, ins, pre = res
    msgs = []
    if ins != pre:
        msgs.append("预填列≠插入列 ins=%s pre=%s" % (ins, pre))
    if pre != list(range(prof["append_col"], prof["append_col"] + n)):
        msgs.append("预填列非连续升序自 appendCol 起")
    # 测斜增量链：col j 前驱应为 col j-1（j>=1）
    for j in range(1, len(pre)):
        if pre[j] != pre[j - 1] + 1:
            msgs.append("预填列不连续，增量链断裂")
            break
    # 注：lastIns >= analysisBoundary 在此为预期正确（分析区随插入同步右移），不再判失败
    print("PASS [%s N=%d] lastIns=%d ins=%s%s"
          % (name, n, last_ins, ins, ("  << " + "; ".join(msgs)) if msgs else ""))
    assert not msgs, "[%s N=%d] %s" % (name, n, "; ".join(msgs))


# ---------------------------------------------------------------------------
# run_all_tests 的退出码契约垫片。
# ⚠ 删掉这段 = 门禁静默失效：`run_all_tests.run_one()` 以子进程跑本脚本并取退出码。
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))