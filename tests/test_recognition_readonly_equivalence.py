# -*- coding: utf-8 -*-
"""#61-b 字节等价回归：识别层在「普通加载」与「read_only=True 加载」下，操作相关结果必须字节等价。

背景
----
#61 已让 template_recog 识别层兼容只读模式（_make_cell_getter 改用 iter_rows 矩阵）。
本测试锁定「识别阶段切只读后端」的核心不变量：同一份模板，用 `load_workbook`
普通加载与 `read_only=True` 加载后，跑完整 _do_load 识别流水线（配置读取 + 表探测
+ 版面/随机写法解析 + 随机值读取 + 宏自检），**操作相关产出**必须字节等价。

【已知结论 · 只读对 _do_load 是全面劣势，开关保持关闭】
本测试曾在窄基准上误判「只读更快」——那是陷阱。完整 _do_load 流水线与只读工作簿的
流式模型**根本性冲突**：流水线对每张表做多遍 `wb[s]` 访问 + 随机 `ws[cell]` 查找，
而 ReadOnlyWorksheet **每次访问都从 zip 重解析整张表 XML**。实测（样本 300KB 模板）：
  · 识别流水线耗时：普通 ≈0.04s，只读 ≈17s（约 400× 更慢）；
  · 展示用 family_desc 因 ReadOnlyWorksheet 无 merged_cells 属性而退化（见下）；
  · 仅有的"收益"是峰内存更低（~8MB vs ~25MB），但对一次性 GUI 加载无意义。
→ 因此 `app_helpers._do_load` **不开只读开关**：慢 400× + 版面描述显示退化，毫无收益。
生产上 config_io.read_full_config(l42)、readback(l177) 已在用只读——因为它们是**单遍**
访问（每表只 iter_rows 一次），契合只读模型，故安全且省内存；_do_load 的多遍随机访问
与之相反。本测试锁定「操作相关识别在只读下字节等价」这一不变量，确保未来若有人误翻
开关，任何操作相关破坏会被立刻 FAIL（family_desc 发散已被显式列为已知、且仅限展示字段）。

本测试的设计意图：
  · 断言「操作相关」字段（all_kv / switches / detected / cur_random / n_cfg /
    macro_report / 各表 spec 的 kind+params+unit）在两种加载下**完全相等**；
  · 显式收集并报告 family_desc 的发散，且断言发散**仅限该展示字段**
    （一旦只读将来破坏了任何操作相关识别，本测试立即 FAIL）；
  · 非空护栏：防止「两边都空」的假绿。

直接复用 _do_load 实际调用的 core 函数（无 tk 依赖）：
  monitor_tool.core.config_io.read_full_config / _config_defaults
  monitor_tool.core.random_inject._resolve_spec / _detected_sheets /
      _read_random_values / _spec_values_sane
  monitor_tool.core.macro_patch._verify_template_macro

运行：
  py -3 tests/test_recognition_readonly_equivalence.py   # 垫片路径
  py -3 -m pytest tests/test_recognition_readonly_equivalence.py -q

2026-10-07 迁 pytest（R1 第十四批 · 非计数型）
-----------------------------------------------
原为 `main()` 里一次性算完两遍流水线、再用单个 `ok = op_eq and spec_eq and nonempty`
汇总判定的脚本。

* **两遍流水线极贵**（只读侧对多遍随机访问是 ~400× 劣势），故收进
  **module 级 fixture 只算一次**，各用例共用 —— 否则每个用例都重跑一遍会把门禁拖垮。
* 汇总判定拆成 **3 个独立 test 函数**（操作字段等价 / spec 等价 / 非空护栏），
  失败直接指名；原来只得到一句 `#61-b 字节等价: FAIL`。
* **耗时/尺寸对照与 family_desc 发散报告全部保留** —— 这是本套件的主要可观测产出
  （发散清单是"已知且仅限展示字段"这一结论的证据，不是可选日志）。
"""
import os
import sys
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(_HERE)
for _p in (os.path.join(ROOT, "src"), ROOT, _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import openpyxl  # noqa: E402
import pytest  # noqa: E402

from monitor_tool.core.config_io import _config_defaults, read_full_config  # noqa: E402
from monitor_tool.core.macro_patch import _verify_template_macro  # noqa: E402
from monitor_tool.core.random_inject import (  # noqa: E402
    _detected_sheets,
    _read_random_values,
    _resolve_spec,
    _spec_values_sane,
)

TPL = os.path.join(ROOT, "data", "templates", "模板.xlsm")

# 操作相关字段（family_desc 是展示用，单独处理）
OP_KEYS = ["all_kv", "switches", "detected", "cur_random", "n_cfg", "macro_report"]


def recognize_pipeline(wb, path):
    """复刻 app_helpers._do_load 的识别流水线（仅识别部分，不含 GUI 状态）。"""
    all_kv, switches, err = read_full_config(wb=wb)
    if err:
        raise AssertionError("read_full_config 失败: %s" % err)
    defaults = _config_defaults()
    detected = _detected_sheets(wb)
    specs = {}
    scan_cache = {}
    for s in wb.sheetnames:
        spec, fam, formula = _resolve_spec(s, wb)
        # P0-1 纵深防御：与写入路径同一闸门
        if not _spec_values_sane(spec, wb[s]):
            spec = None
        specs[s] = (spec, fam)
        scan_cache[s] = (spec, fam, formula)
    cur_random = _read_random_values(wb, scan_cache)
    n_cfg = sum(1 for k in all_kv if k in defaults)
    macro_report = _verify_template_macro(path)
    return {
        "all_kv": all_kv, "switches": switches, "detected": detected,
        "specs": specs, "cur_random": cur_random, "n_cfg": n_cfg,
        "macro_report": macro_report,
    }


def load_and_recognize(mode, path):
    if mode == "normal":
        wb = openpyxl.load_workbook(path, data_only=False)
    else:
        wb = openpyxl.load_workbook(path, read_only=True, data_only=False)
    try:
        return recognize_pipeline(wb, path)
    finally:
        try:
            wb.close()
        except Exception:  # noqa: BLE001, S110
            pass


def measure(mode, path):
    # 仅计时（不复用 tracemalloc：其对只读重解析产生海量临时对象，会把 ~17s 放大到 ~90s，
    # 严重歪曲耗时对照；内存差非本测试断言项）。
    t0 = time.perf_counter()
    res = load_and_recognize(mode, path)
    elapsed = time.perf_counter() - t0
    return elapsed, None, res


def spec_only(specs):
    """剥去展示用 family_desc，仅保留操作相关 (kind, params, unit)。"""
    return {s: (v[0],) for s, v in specs.items()}


@pytest.fixture(scope="module")
def runs():
    """两种加载各跑一遍完整流水线（**只跑一次**，本测试最贵的一段）。"""
    assert os.path.exists(TPL), "样本模板缺失: %s" % TPL
    t_n, _m_n, r_n = measure("normal", TPL)
    t_r, _m_r, r_r = measure("ro", TPL)

    # —— family_desc 发散：仅限展示字段，且必须恰好是已知的合并单元格限制 ——
    fam_diverged = []
    for s in r_n["specs"]:
        if s in r_r["specs"] and r_n["specs"][s][1] != r_r["specs"][s][1]:
            fam_diverged.append(s)

    yield {"tn": t_n, "tr": t_r, "rn": r_n, "rr": r_r, "fam_diverged": fam_diverged}


def _report(runs):
    """耗时/尺寸对照 + family_desc 发散清单（原脚本的打印全部保留）。"""
    print("=" * 70)
    print("#61-b 字节等价（操作相关）")
    print("  模板大小           : %d KB" % (os.path.getsize(TPL) // 1024))
    print("  普通流水线耗时      : %.3fs" % runs["tn"])
    print("  只读流水线耗时      : %.3fs  （只读对多遍随机访问 ~数百倍更慢，见结论）"
          % runs["tr"])
    print("  识别结果(只读)     : 配置项 %d / 数据表 %d / spec %d / 随机表 %d"
          % (len(runs["rr"]["all_kv"]), len(runs["rr"]["detected"]),
             len(runs["rr"]["specs"]), len(runs["rr"]["cur_random"])))
    if runs["fam_diverged"]:
        print("-" * 70)
        print("  已知发散（展示用 family_desc，openpyxl 只读无 merged_cells，不影响操作）:")
        for s in runs["fam_diverged"]:
            print("    · %s : 普通=%r | 只读=%r"
                  % (s, runs["rn"]["specs"][s][1], runs["rr"]["specs"][s][1]))
    print("-" * 70)
    print("  结论：识别层在只读下「操作相关结果字节等价」，但 _do_load 多遍随机访问使只读")
    print("        ~数百倍更慢 + family_desc 退化 ⇒ 开关保持关闭（普通加载）。")
    print("=" * 70)


def test_operational_fields_byte_identical(runs):
    """① 操作相关字段在两种加载下必须**字节等价**（all_kv/switches/detected/
    cur_random/n_cfg/macro_report）。任一不等即 FAIL，并逐字段打印两侧实值。"""
    r_n, r_r = runs["rn"], runs["rr"]
    mismatched = [k for k in OP_KEYS if r_n[k] != r_r[k]]
    if mismatched:
        print("=" * 70)
        print("#61-b 字节等价（操作相关）: FAIL")
        for k in mismatched:
            print("  !! 操作字段 %s 不等" % k)
            print("     普通: %r" % (r_n[k],))
            print("     只读: %r" % (r_r[k],))
    _report(runs)
    assert not mismatched, "只读破坏了操作相关识别：%s" % mismatched


def test_spec_kind_params_unit_identical(runs):
    """② 各表 spec 的操作相关部分（kind/params/unit）必须等价 ——
    只读若破坏它，即破坏了操作相关识别。"""
    spec_eq = spec_only(runs["rn"]["specs"]) == spec_only(runs["rr"]["specs"])
    assert spec_eq, "spec(kind/params/unit) 不等 —— 只读破坏了操作相关识别！"


def test_results_are_non_empty(runs):
    """③ 非空护栏：防止「两边都空」的假绿（只读加载静默失效）。"""
    r_r = runs["rr"]
    nonempty = (len(r_r["all_kv"]) > 0 and len(r_r["detected"]) > 0
                and len(r_r["specs"]) > 0 and len(r_r["cur_random"]) > 0)
    assert nonempty, "识别结果异常为空，疑似只读加载静默失效"


# ---------------------------------------------------------------------------
# run_all_tests 的退出码契约垫片。
# ⚠ 删掉这段 = 门禁静默失效：`run_all_tests.run_one()` 以子进程跑本脚本并取退出码。
#   ⚠ 两遍流水线极贵，**绝不可**在模块层执行（否则收集期就跑，且每个用例重跑）。
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))