"""模板宏必须放行、第三方文件宏必须禁用（【C4 回归守卫】2026-10-12 真机 E2E 补）。

**这条守卫是被真机 E2E 逼出来的**，纯源码审查没抓到，故在此固化为判别力用例。

事故经过：上一轮 P0-4 为防「第三方 xlsm 经 /api/tasks 以登录用户身份执行任意代码」，
给 ``RunHooks.open_workbook`` 加了 ``AutomationSecurity=3``（ForceDisable），
并注释断言"该属性只影响打开文档时，不影响后续 Application.Run"。**这个断言是错的。**

``AutomationSecurity`` 决定的是**该工作簿的宏可否运行**，按工作簿生效，不是
"打开瞬间"的开关。而自家汇总表的宏**正是本工具的功能本体**，于是用 3 打开带宏的
.xlsm 之后，后续 ``Application.Run("MF_AppendNextDateColumn")`` 全部失败。

真机 WPS 12.1.0.28488 实测后果（tests/verify_rounds_e2e.py）::

    RuntimeError: 无法执行宏 MF_AppendNextDateColumn（第 1 轮）
    FAIL 日期列增量不变 -> ['垂直位移(355->355,期望+3)', ...]
    FAIL 产出 PDF 0 份（期望 3）
    ===== 总判定 FAIL =====

即整条"逐轮追加日期列 + 导出 PDF"主功能被打断 —— 而这正是本工具存在的理由。
源码态 585 条用例全绿也没能发现（它们不驱动真实 COM）。

判别力：把 ``trust_macros=True`` 去掉、或把模板路径改回默认（=禁用），
本文件立即变红。
"""
from __future__ import annotations

import re
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_RC = _ROOT / "src" / "monitor_tool" / "core" / "run_core_context.py"
# 【§103 行数债轮 · 2026-10-24】会话生命周期搬到 core/run_session.py ⇒ 两处
#   ``open_workbook`` **调用点**（模板/日报表）随之离开 run_core 本体。
#   ⚠ 本守卫是「读源码文本」型结构断言 ⇒ **只扫 run_core 会假红**（字面不在那儿了）；
#   ⚠ 但也不能只扫 run_session（将来再搬回去就又假红）⇒ 两条**调用点**断言改为
#     **跨文件扫描**（run_core + run_session 拼起来看）⇒ 与「住在哪个文件」无关，
#     且比搬家前**更严**（两个文件里都不许出现绕过信任/安全级的写法）。
_RSN = _ROOT / "src" / "monitor_tool" / "core" / "run_session.py"


def _src() -> str:
    """run_core 本体源码（``RunHooks`` 定义在这里）。"""
    return _RC.read_text(encoding="utf-8")


def _call_src() -> str:
    """**调用点**所在的全域源码（run_core + run_session）——搬家后仍能盯住判据。"""
    return (_RC.read_text(encoding="utf-8") + "\n"
            + _RSN.read_text(encoding="utf-8"))


def _code_only(text: str) -> str:
    return "\n".join(re.sub(r"#.*$", "", ln) for ln in text.splitlines())


# --------------------------------------------------------------------------- #
# 1) 模板打开必须显式声明信任宏
# --------------------------------------------------------------------------- #
def test_template_is_opened_with_trusted_macros():
    """★ 汇总表（模板）必须以 trust_macros=True 打开，否则自家宏被禁、主功能瘫。"""
    src = _code_only(_call_src())
    assert re.search(r"open_workbook\(\s*app\s*,\s*template_path\s*,\s*trust_macros\s*=\s*True\s*\)",
                     src), (
        "汇总表未以 trust_macros=True 打开 —— AutomationSecurity 会按工作簿禁用其宏，"
        "后续 Application.Run 全部失败（真机 E2E 已复现：无法执行 MF_AppendNextDateColumn）")


def test_daily_workbook_stays_untrusted():
    """日报表等第三方文件**仍须**禁用宏（安全修复不能被一起回退掉）。"""
    src = _code_only(_call_src())
    m = re.search(r"open_workbook\(\s*app\s*,\s*daily_path\s*([^)]*)\)", src)
    assert m, "找不到日报表的 open_workbook 调用"
    assert "trust_macros=True" not in m.group(1), \
        "日报表是第三方文件（dailyPath 可为任意绝对路径），不得放行其宏"


# --------------------------------------------------------------------------- #
# 2) open_workbook 的信任语义本身
# --------------------------------------------------------------------------- #
def test_open_workbook_signature_has_trust_macros_switch():
    """签名必须带 trust_macros 关键字参数，且**默认 False**（安全默认）。"""
    src = _code_only(_src())
    m = re.search(r"def open_workbook\(self,\s*app[^)]*\)", src, re.S)
    assert m, "找不到 RunHooks.open_workbook 的定义"
    sig = m.group(0)
    assert "trust_macros" in sig, f"open_workbook 缺少 trust_macros 参数：{sig}"
    assert re.search(r"trust_macros[^)]*=\s*False", sig), \
        f"trust_macros 默认必须是 False（安全默认）：{sig}"


def test_level_selection_is_macro_dependent():
    """宏级别按 trust_macros 二选一：1=Low（放行自家宏）/ 3=ForceDisable。"""
    src = _code_only(_src())
    assert re.search(r"_set_automation_security\(\s*app\s*,\s*1\s+if\s+trust_macros\s+else\s+3\s*\)",
                     src), (
        "未按 trust_macros 区分宏安全级。注意：不能对模板也用 3 —— "
        "AutomationSecurity 按工作簿生效，会让自家宏无法运行（真机 E2E 已复现）。")


def test_update_links_stays_disabled_for_both():
    """UpdateLinks=0 对两者都要保留 —— 不能因放行自家宏就连带放开外部链接。"""
    src = _code_only(_src())
    m = re.search(r"def open_workbook\(self.*?return app\.Workbooks\.Open\((.*?)\)", src, re.S)
    assert m, "找不到 Workbooks.Open 调用"
    assert re.search(r"UpdateLinks\s*=\s*0", m.group(1)), \
        "UpdateLinks 必须保持 0（打开第三方文件时静默跟随外部链接是攻击面）"


def test_security_level_is_restored_after_open():
    """打开后必须恢复原值（不得把进程级安全级永久改掉）。"""
    src = _code_only(_src())
    m = re.search(r"def open_workbook\(self.*?(?=\n    def |\nclass |\Z)", src, re.S)
    body = m.group(0) if m else ""
    assert "finally:" in body and re.search(
        r"finally:\s*\n\s*(?:[A-Za-z_][A-Za-z0-9_]*(?:\(\))?\.)*_set_automation_security\(app,\s*prev\)",
        body), \
        "必须在 finally 里恢复原 AutomationSecurity"


def test_stale_comment_claiming_run_unaffected_is_gone():
    """旧的错误断言注释必须删掉，否则下一个人会照着它再引入同一个 bug。"""
    src = _src()
    assert "不影响后面" not in src or "AutomationSecurity 决定的是" in src, (
        "仍残留「不影响后续 Application.Run」的错误断言注释 —— "
        "真机已证明该断言为假，会误导后续修改")


# --------------------------------------------------------------------------- #
# 3) 测试替身签名同步（否则 fake harness 会静默吞掉关键字参数）
# --------------------------------------------------------------------------- #
def test_test_doubles_accept_trust_macros():
    """fake COM 替身必须与真实签名一致（否则测试替身会掩盖签名变更）。"""
    p = _ROOT / "tests" / "test_run_core_fake.py"
    src = p.read_text(encoding="utf-8")
    found = 0
    for m in re.finditer(r"def open_workbook\(self,\s*app,\s*path([^)]*)\)", src):
        found += 1
        assert "trust_macros" in m.group(1), (
            f"测试替身签名落后于真实实现：{m.group(0)} —— "
            f"真实 open_workbook 有 trust_macros 关键字参数")
    assert found, "未找到任何 open_workbook 测试替身（守卫可能已空转）"


if __name__ == "__main__":
    # 脚本通道入口（2026-10-18 P0 batch-1）：本文件被 run_all_tests 以
    # `py -3 tests/<f>.py` 调用。此前无本入口 ⇒ 只定义函数即退出 0、零输出，
    # 总入口把 `rc=0` 读成 PASS（21/78 空跑）。改走 pytest.main 后，
    # 「零收集」由 pytest 自己返回 5 ⇒ 结构上不再可能空转。
    import os as _os
    import sys as _sys

    import pytest as _pytest
    _sys.exit(_pytest.main([_os.path.abspath(__file__), "-q"]))
