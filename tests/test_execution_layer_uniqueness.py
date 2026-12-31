"""执行层**唯一性**的架构守卫（【S5】2026-10-12）。

背景：审查建议"把执行层下沉 core.run_core.execute，消除 Tk/Web 两份任务编排"。
本文件是对该建议的**实证复核**，结论是：**执行层早已是单一的**，建议的前提不成立。

实测证据（见本文件各断言）：
  · 两条编排路径（Web/桌面 exe 的 ``engine.py``、老 Tkinter 的 ``app_window.py``）
    都 ``from monitor_tool.core.run_core import RunConfig, run_core``，
    且都只调用 ``run_core(...)`` —— 没有任何一方自带执行逻辑副本。
  · 两者的真实差异是**记录数据源**（Tk 兜底自己读写汇总表 vs Web 的任务库），
    而这在 ``desktop_shell.run_tkinter`` 的 docstring 里已被明确声明为
    "WebView2 与 Edge 双双不可用时的降级兜底，不是日常路径"。

因此本轮**不做**那次重构：它要么等于把两套记录存储合并（产品级范围决策，
且兜底路径的存在前提正是 Web 栈可能不可用），要么等于删掉老系统兜底能力。
在证据不支持的前提下改动 1900+ 行执行路径，收益为负。

本文件改为**把已经成立的不变式钉住**：一旦将来有人把执行逻辑复制回编排层
（这正是原建议想防的分叉），立即变红。
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[1]
# 2026-12-30 TaskRuntime 拆分：Web 侧 COM 执行编排（委派 run_core）搬到 engine_com.py
# 的 ComRuntimeMixin；engine.py 只留生命周期/事件/心跳编排，不再直接 import run_core。
_ENGINE = _ROOT / "web" / "backend" / "app" / "engine_com.py"
_APPWIN = _ROOT / "src" / "monitor_tool" / "app_window.py"
_RUNCORE = _ROOT / "src" / "monitor_tool" / "core" / "run_core_context.py"
_SHELL = _ROOT / "web" / "desktop_shell.py"

_ORCHESTRATORS = (_ENGINE, _APPWIN)


def _code_only(text: str) -> str:
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    return "\n".join(re.sub(r"#.*$", "", ln) for ln in text.splitlines())


# --------------------------------------------------------------------------- #
# 1) 两条编排路径都委派给**同一个**执行入口
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("path", _ORCHESTRATORS, ids=lambda p: p.name)
def test_both_orchestrators_delegate_to_the_same_run_core(path):
    """编排层必须从 core.run_core 导入并调用 run_core，而不是自带执行副本。"""
    src = _code_only(path.read_text(encoding="utf-8"))
    assert re.search(r"from\s+monitor_tool\.core\.run_core\s+import\s+[^\n]*\brun_core\b",
                     src), \
        f"{path.name} 不再从 core.run_core 导入 run_core —— 执行入口发生了分叉"
    assert re.search(r"\brun_core\s*\(", src), \
        f"{path.name} 未调用 run_core —— 该路径的执行逻辑去哪了？"


#: 编排层**绝对不得**从 wps 层导入的符号 —— 它们是"真的去驱动 WPS"的能力。
#: 依据 ``wps_automation.__all__``：所有窗口枚举 / 控件点击 / 弹窗处理 / PDF 导出
#: 实现都是**下划线私有**的（``_click_control`` / ``_open_export_dialog`` /
#: ``_bring_to_front`` …），公开面只剩两个 PDF 导出入口与 Win32 模块 re-export。
#: 判据按"命名空间"划而不是逐个列函数名，所以将来新增的私有驱动也自动被拦。
_WPS_DRIVER_PREFIX = "_"
_WPS_DRIVER_EXACT = frozenset({
    "export_pdf_via_com",          # COM 导出 PDF
    "export_pdf_via_wps_ui",       # UIA 点击导出 PDF
    "win32gui", "win32con", "win32process", "win32api",   # 直接操作 WPS 窗口
})


@pytest.mark.parametrize("path", _ORCHESTRATORS, ids=lambda p: p.name)
def test_orchestrators_do_not_import_wps_drivers(path):
    """编排层不得从 ``monitor_tool.wps.*`` 导入**驱动 WPS 的能力**。

    ⚠ 判据为什么不是"完全不依赖 wps_*"：两处既有的依赖都是**正当**的 ——
    ``app_window`` 取 ``MACRO_DEFAULT``（GUI 默认宏名）与 ``SWITCH_KEYWORD``
    （配置节关键字）两个字符串常量；``engine`` 取 ``detect_installed_version``
    做版本探测。禁掉它们属于过度约束（要改就得动 app_window 这个冻结层，
    触发 ADR-7 预算变更，代价大于收益）。真正要防的是"编排层自己去开/驱动 WPS"。
    """
    src = _code_only(path.read_text(encoding="utf-8"))
    offenders: list[str] = []
    for m in re.finditer(
            r"^\s*from\s+monitor_tool\.wps\.\w+\s+import\s+(.+?)\s*$", src, re.M):
        for name in m.group(1).replace("(", " ").replace(")", " ").split(","):
            name = name.strip().split(" as ")[0].strip()
            if not name or name.startswith("#"):
                continue
            if name.startswith(_WPS_DRIVER_PREFIX) or name in _WPS_DRIVER_EXACT:
                offenders.append(name)
    assert not offenders, (
        f"{path.name} 从 wps 层导入了**驱动类**符号 {offenders} —— "
        f"开工作簿/点控件/导 PDF/操作 WPS 窗口一律只应在 core.run_core。"
        f"（常量如 MACRO_DEFAULT、能力探测如 detect_installed_version 是允许的）")


# --------------------------------------------------------------------------- #
# 2) COM 原语只允许存在于执行层 / wps_* 层
# --------------------------------------------------------------------------- #
_COM_PRIMITIVES = (
    r"\bwin32com\.client\.Dispatch\b",
    r"\bwin32com\.client\.gencache\b",
    r"\bWorkbooks\s*\.\s*Open\b",
    r"\bApplication\s*\(",
)


@pytest.mark.parametrize("path", _ORCHESTRATORS, ids=lambda p: p.name)
def test_no_real_com_primitive_in_orchestrators(path):
    """编排层里出现真实 COM 原语 = 执行逻辑正在被复制回去。"""
    src = _code_only(path.read_text(encoding="utf-8"))
    hits = [pat for pat in _COM_PRIMITIVES if re.search(pat, src)]
    assert not hits, (
        f"{path.name} 出现 COM 原语 {hits} —— 执行逻辑分叉到了编排层。"
        f"COM 会话/打开工作簿/跑宏一律只应在 core.run_core 与 wps_* 层。")


def test_run_core_still_owns_the_com_session():
    """反向确认：真正的 COM 会话确实在 run_core 里（否则上面的守卫会空转）。"""
    src = _code_only(_RUNCORE.read_text(encoding="utf-8"))
    assert re.search(r"\bwin32com\.client\.Dispatch\b", src), \
        "run_core 里找不到 COM Dispatch —— 守卫可能已空转（COM 搬走了？）"


# --------------------------------------------------------------------------- #
# 3) Tk 兜底路径的降级性质必须被显式声明（防止被误当成日常路径）
# --------------------------------------------------------------------------- #
def test_tk_fallback_is_documented_as_degraded_path():
    """Tk 兜底与 Web 的差异是**记录数据源**，且必须写明它是降级路径。

    这是本次复核的结论所依赖的前提：两条路径记录不互通是有意设计，不是缺陷。
    一旦哪天有人删掉这段声明，"为什么两边记录对不上"就会变成无人能答的灵异问题。
    """
    src = _SHELL.read_text(encoding="utf-8")
    m = re.search(r"def run_tkinter\(.*?(?=\ndef |\Z)", src, re.S)
    assert m, "找不到 run_tkinter（Tk 兜底渲染器入口）"
    doc = m.group(0)
    assert "兜底" in doc, "Tk 渲染器的说明里必须点明它是兜底路径"
    assert ("不是同一套记录" in doc) or ("不是同一套" in doc) or ("老的数据路径" in doc), \
        "必须显式声明 Tk 兜底与 Web 端**记录不互通**，否则两套记录会被误当成 bug"


# --------------------------------------------------------------------------- #
# 3b) 外壳安全接线与几何事件接线必须在场（2026-10-15 双向验收 F8 深化）
# --------------------------------------------------------------------------- #
def test_shell_event_wiring_present():
    """desktop_shell 的三条事件接线必须在场，缺任何一条都判红。

    背景：2026-10-15 真机验证只把判据放在 E2E 手跑脚本里（B3'），CI 不跑
    E2E（需真机显示器）——接线若被无意删除，只有下次手跑才发现。且 B3 的
    「告警文案缺席」判据是假绿方向（文案漂移即恒真），必须有源码级判据兜底。

    判别力（防恒绿）：三条接线各有真实缺陷形态 —— closing 断 = 运行中关窗
    保护静默失效（数据安全项）；moved/resized 断 = 几何缓存停更，窗口记忆
    退化为「只记启动几何」。注入任一删除，本条判红。
    """
    src = _SHELL.read_text(encoding="utf-8")
    assert "window.events.closing += _on_closing" in src, \
        "运行中关窗保护接线缺失（数据安全项：关闭不再确认任务状态）"
    assert "window.events.moved += _on_moved" in src, \
        "moved 事件接线缺失（窗口移动不再更新几何缓存）"
    assert "window.events.resized += _on_resized" in src, \
        "resized 事件接线缺失（窗口缩放不再更新几何缓存）"
    # save_geometry 只吃已采集字典，不得再出现销毁期 Invoke 读取（2026-10-15 修复口径）。
    # 判据取旧实现的**实际读取模式** int(win.x)：docstring 里的 `win.x` 是缺陷说明文字，
    # 不是代码（_code_only 只剥注释不剥 docstring，用宽模式会误触）。
    assert "int(win.x)" not in src, \
        "save_geometry 退回读取 win.x = 销毁期 Invoke TypeError 缺陷复发（窗口记忆将再次死亡）"


# --------------------------------------------------------------------------- #
# 4) 反向判别：确认守卫不是"恒绿"
# --------------------------------------------------------------------------- #
def test_guard_would_catch_a_real_fork(tmp_path):
    """自检：把执行逻辑复制进编排层后，本守卫的判据必须能命中。

    守卫最容易的失效方式是判据写错导致恒绿。这里用一份**伪造的分叉**验证
    判据本身有效 —— 断言用的正则是真实跑出来的，不是照抄。
    """
    forked = "from monitor_tool.core.run_core import RunConfig, run_core\n" \
             "import win32com.client\n" \
             "def _forked():\n" \
             "    app = win32com.client.Dispatch('KET.Application')\n" \
             "    app.Workbooks.Open('x.xlsx')\n"
    code = _code_only(forked)
    assert re.search(r"from\s+monitor_tool\.core\.run_core\s+import\s+[^\n]*\brun_core\b", code), \
        "自检失败：委派导入判据失效"
    assert re.search(r"\brun_core\s*\(", code) is None, \
        "自检失败：本就未调用 run_core，不构成有效的分叉样本"
    hits = [pat for pat in _COM_PRIMITIVES if re.search(pat, code)]
    assert hits, "自检失败：COM 原语判据对伪造分叉不生效（守卫会恒绿）"


def test_orchestrator_files_parse():
    """前置健全性：两个文件都能被 AST 解析（否则上面的文本判据可能失效）。"""
    for p in _ORCHESTRATORS:
        tree = ast.parse(p.read_text(encoding="utf-8"), str(p))
        assert isinstance(tree, ast.Module) and tree.body, (
            "%s 解析结果为空 —— 上面的文本判据会失效" % p)


if __name__ == "__main__":
    # 脚本通道入口（2026-10-18 P0 batch-1）：本文件被 run_all_tests 以
    # `py -3 tests/<f>.py` 调用。此前无本入口 ⇒ 只定义函数即退出 0、零输出，
    # 总入口把 `rc=0` 读成 PASS（21/78 空跑）。改走 pytest.main 后，
    # 「零收集」由 pytest 自己返回 5 ⇒ 结构上不再可能空转。
    import os as _os
    import sys as _sys

    import pytest as _pytest
    _sys.exit(_pytest.main([_os.path.abspath(__file__), "-q"]))
