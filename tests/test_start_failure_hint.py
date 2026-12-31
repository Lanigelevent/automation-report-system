# -*- coding: utf-8 -*-
"""「启动 WPS 失败」提示文案的行为测试（2026-09-02 兼容性评估配套）。

为什么需要这个测试：
  本工具的核心流程依赖**模板内嵌的 WPS 专有 JSA 宏**（xl/JDEData.bin）。
  Microsoft Excel（VBA）与 LibreOffice（UNO/Basic）均无法加载执行 JSA，
  因此二者环境下本工具不可用——这是硬阻断，不是"待做的兼容工作"。

  既然不可用是确定的，就必须保证**用户得到明确归因**：装了 Excel 的用户点击「运行」
  失败时，不能只看到一句「请确认已安装 WPS Office」（会让人以为装了 Excel 就该能跑）。
  本测试锁定这一归因文案，防止后续重构把它改回笼统提示。

运行： py -3 tests/test_start_failure_hint.py

2026-10-07 迁 pytest（R1 第七批 · 计数型）
-------------------------------------------
原为**本地** `ok()/bad()` 计数脚本，且**一个 `test_*` 函数都没有** ——
全部逻辑塞在 `main()` 里逐段 `print("== N. …")`。pytest 收集它时**零测试被采集**，
pytest 路径完全空转。

* 7 段场景拆成 7 个 test 函数；`_harness` 单源的 base 身份全部保留为 assert msg。
* 关键设计：描述**必须在调用点是字面量**（保真比对按 AST 字面量收集），
  故 `_missing()` 只负责算缺项、assert 留在调用点。
* `for` 循环逐个记 `_ok/_bad` 的两处（ProgID、禁用符号）改为**一条聚合 assert**
  （`missing` 列表进局部变量，pytest 从局部展示明细）。
"""
import ast
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
for _p in (os.path.join(ROOT, "src"), ROOT, HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import pytest  # noqa: E402

FORBIDDEN_IN_PROBE = ("Dispatch", "EnsureDispatch", "Popen", "subprocess",
                      "ShellExecute", "StartProcess")


def _hint_with(rivals, err="boom"):
    """用假探测结果生成提示（不触碰真实注册表）。"""
    from monitor_tool.core.run_core import RunHooks
    RunHooks._detect_rivals = lambda: rivals
    try:
        return RunHooks._start_failure_hint(err)
    finally:
        RunHooks._detect_rivals = None


def _missing(text, *needles):
    """返回 needles 中未出现在 text 的项（描述由调用点以字面量给出）。"""
    return [n for n in needles if n not in text]


def test_no_rival_hint_suggests_wps():
    """场景 1：无竞品 → 应给出「未检测到 WPS」的引导。

    PASS 文案（迁移前 `_ok` 记录）：无竞品时提示引导安装 WPS
    """
    t = _hint_with([])
    assert not _missing(t, "未检测到 WPS 表格", "请安装 WPS Office"), \
        "无竞品时提示引导安装 WPS"


def test_excel_hint_blames_jsa():
    """场景 2：装了 Excel → 必须归因到 JSA 宏不可用，且**不误报 LibreOffice**。

    PASS 文案（迁移前 `_ok` 记录）：
        Excel 场景归因 JSA/VBA
        Excel 场景不误报 LibreOffice
    """
    t = _hint_with(["excel"])
    assert not _missing(t, "Microsoft Excel", "JSA", "VBA", "xl/JDEData.bin"), \
        "Excel 场景归因 JSA/VBA"
    assert "LibreOffice" not in t, "Excel 场景不应提及 LibreOffice"       # 局部 t


def test_libreoffice_hint_blames_uno():
    """场景 3：装了 LibreOffice → 必须归因到 UNO，且**不误报 Excel**。

    PASS 文案（迁移前 `_ok` 记录）：
        LibreOffice 场景归因 UNO
        LibreOffice 场景不误报 Excel
    """
    t = _hint_with(["libreoffice"])
    assert not _missing(t, "LibreOffice", "UNO"), "LibreOffice 场景归因 UNO"
    assert "Microsoft Excel" not in t, "LibreOffice 场景不应提及 Excel"


def test_both_rivals_hint_complete():
    """场景 4：两者都装 → 两条归因都出现，且仍给出安装 WPS 的引导。

    PASS 文案（迁移前 `_ok` 记录）：双竞品场景归因完整
    """
    t = _hint_with(["excel", "libreoffice"])
    assert not _missing(t, "Microsoft Excel", "LibreOffice", "请安装 WPS Office"), \
        "双竞品场景归因完整"


def test_hint_keeps_tech_details():
    """场景 5：提示须列出已尝试的 ProgID，并带上底层错误码。"""
    from monitor_tool.core.constants import PROG_IDS
    t = _hint_with(["excel"], err="hr=-2147221005")
    missing_progids = [prog for prog in PROG_IDS if prog not in t]
    assert not missing_progids, "提示应列出已尝试的 ProgID"   # 局部 missing_progids 带明细
    assert not _missing(t, "最后错误", "hr=-2147221005"), "提示带上底层错误"


def test_detect_rivals_real_probe():
    """场景 6：真实探测不得抛异常，且返回值必须是已知子集。

    PASS 文案（迁移前 `_ok` 记录）：
        detect_rival_spreadsheets 未抛异常（结果随本机环境）
        探测返回值均为已知竞品标识
    """
    from monitor_tool.core.run_core import detect_rival_spreadsheets
    rivals, raised = None, None
    try:
        rivals = detect_rival_spreadsheets()
    except Exception as e:  # noqa: BLE001
        raised = e
    assert raised is None, "detect_rival_spreadsheets 不应抛异常"   # 局部 raised 带异常
    unknown = [r for r in rivals if r not in ("excel", "libreoffice")]
    assert not unknown, "探测返回了未知标识"                          # 局部 unknown 带明细


def test_detect_rivals_starts_no_process():
    """场景 7：探测**仅读注册表**，不得出现任何启动进程的符号（AST 精确取函数体）。

    PASS 文案（迁移前 `_ok` 记录）：
        已用 AST 精确定位探测函数（N 行源码）
        探测函数内无 Dispatch / EnsureDispatch / Popen / subprocess /
        ShellExecute / StartProcess
    """
    # 用 AST 精确取函数体源码：字符串切片会把紧随其后的 RunHooks 类（内含
    # win32com.client.Dispatch）一并框进来，造成假阳性。
    path = os.path.join(ROOT, "src", "monitor_tool", "core", "run_core_env.py")
    src = open(path, encoding="utf-8").read()
    fn_node = next(n for n in ast.walk(ast.parse(src))
                   if isinstance(n, ast.FunctionDef)
                   and n.name == "detect_rival_spreadsheets")
    fn_src = ast.get_source_segment(src, fn_node) or ""
    assert fn_src.strip().startswith("def detect_rival_spreadsheets"), \
        "AST 未正确取到探测函数源码"                                  # 局部 fn_src 带片段
    hits = [f for f in FORBIDDEN_IN_PROBE if f in fn_src]
    assert not hits, "探测函数内不得出现进程启动调用"                # 局部 hits 带命中符号


# ---------------------------------------------------------------------------
# run_all_tests 的退出码契约垫片。
# ⚠ 删掉这段 = 门禁静默失效：`run_all_tests.run_one()` 以子进程跑本脚本并取退出码。
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))

# ---------------------------------------------------------------------------
# §410：run_core 的纯函数边界（算子级变异首跑 24/65，41 个存活体）
# ---------------------------------------------------------------------------
def test_probe_wps_candidates_dedups_and_only_real_files(monkeypatch):
    """WPS exe 探测：**去重保序**且只收真实文件（重复候选会让便携兜底重复启动）。

    缺陷背景（§410 存活体 cmp-001 / cmp-002）：``p not in found`` 写成 `in` ⇒
    同一路径被重复 append ⇒ `_try_launch_portable_wps` 对同一个 exe 拉起多次进程
    （对用户机器是可见的多开）；`os.path.isfile(p)` 写成 `not` ⇒ 目录/失效 glob 项
    被当成可执行文件 `Popen` ⇒ 兜底路径必失败且留下误导日志。
    """
    import monitor_tool.core.run_core as rc

    monkeypatch.setattr(rc, "_WPS_EXE_GLOBS", ["a*", "b*"])

    def _glob(pat):
        # a 模式故意返回重复（真机不同 glob 模式常命中同一路径）
        return {"a*": ["C:/a1.exe", "C:/a2.exe", "C:/a1.exe"],
                "b*": ["C:/b1.exe", "C:/adir"]}[pat]

    monkeypatch.setattr(rc.glob, "glob", _glob)
    monkeypatch.setattr(rc.os.path, "isfile", lambda p: "adir" not in p)
    got = rc._probe_wps_exe_candidates()
    assert got == ["C:/a1.exe", "C:/a2.exe", "C:/b1.exe"], (
        "去重保序、目录不算文件；实际=%r" % (got,))


def test_set_automation_security_returns_previous_and_skips_when_no_level():
    """安全级设置：返回**原值**；level=None 时只读不改（不能把"没要求改"当成改）。

    缺陷背景（§410 存活体 bool-001）：`if level is not None:` 写成 `is` ⇒
    level=None 时反而把 WPS 的 AutomationSecurity 写成 None ⇒ COM 报类型错
    （打开第三方文件前本该"保持现状"，却先制造了一个错误状态）。
    """
    from monitor_tool.core.run_core import _set_automation_security

    class _App:
        AutomationSecurity = 1

    app = _App()
    assert _set_automation_security(app, None) == 1, "只读原值"
    assert app.AutomationSecurity == 1, "level=None 时不许写回"
    app.AutomationSecurity = 2
    assert _set_automation_security(app, 3) == 2, "必须返回设置前的原值"
    assert app.AutomationSecurity == 3, "给了 level 才写"


def test_start_failure_hint_names_com_apartment_root_cause():
    """CO_E_NOTINITIALIZED 必须归因到 COM 单元未初始化，不许误导成"没装 WPS"。

    缺陷背景（§410 存活体 cmp-008）：两处 ``last_err.args[0] == CO_E_NOTINITIALIZED``
    任一写成 `!=` ⇒ 真因被换成"环境没装"类泛泛提示 ⇒ 用户按提示重装 WPS，
    而真因只是调用线程漏了 CoInitialize（改一行代码就能修）。
    """
    from monitor_tool.core.run_core import CO_E_NOTINITIALIZED, RunHooks

    hint = RunHooks._start_failure_hint(OSError(CO_E_NOTINITIALIZED, "mock"))
    assert "COM 单元未初始化" in hint or "CoInitialize" in hint, (
        "必须点名 COM 单元根因；实际=%r" % (hint[:300],))
    assert "请安装 WPS Office" not in hint.split("根因是")[-1], (
        "归因段不许建议重装 WPS（方向完全错）")


def test_pdf_exporter_dialog_vs_com_is_not_swapped():
    """`pdf_mode == "dialog"` 选原生对话框，其余选 COM 直出——两条不许互换。

    缺陷背景（§410 存活体 cmp-009）：三元判写成 `!=` ⇒ 用户选了"无弹窗"却走
    原生对话框（自动化任务卡在弹窗上），选了对话框却 COM 直出（版式与人工不一致，
    违反本仓"PDF 版式必须与人工一致"的红线）。
    """
    from monitor_tool.core.run_core import RunHooks, export_pdf_via_com, export_pdf_via_wps_ui

    hooks = RunHooks()
    assert hooks.pdf_exporter("dialog") is export_pdf_via_wps_ui
    assert hooks.pdf_exporter("com") is export_pdf_via_com
    assert hooks.pdf_exporter("") is export_pdf_via_com, "空值按默认 COM"


# ---------------------------------------------------------------------------
# 竞品探测收紧（2026-12-27）：WPS 会抢注 Excel.Application 指向 et.exe ⇒
# 只认「LocalServer32 指向真实存在的 EXCEL.EXE」才算 Microsoft Excel。
# ---------------------------------------------------------------------------
class _FakeWinreg:
    """最小 winreg 替身：按键路径（或 (root, path)）返回值 + 记录 CloseKey。"""

    HKEY_CLASSES_ROOT = "HKCR"
    HKEY_LOCAL_MACHINE = "HKLM"
    HKEY_CURRENT_USER = "HKCU"

    def __init__(self, values, keys=None):
        self.values = dict(values)
        self.keys = set(keys) if keys is not None else set(self.values)
        self.closed = []

    def OpenKey(self, root, path):
        for cand in ((root, path), path):
            if cand in self.keys or cand in self.values:
                return cand
        raise OSError(2, "not found", path)

    def QueryValue(self, key, _default=""):
        return self.values.get(key, "")

    def CloseKey(self, key):
        self.closed.append(key)


def _fake_excel_registry(progid, cmd, clsid="{EXCEL-CLSID}", extra=None):
    values = {progid + r"\CLSID": clsid,
              "CLSID\\" + clsid + r"\LocalServer32": cmd}
    if extra:
        values.update(extra)
    return _FakeWinreg(values, values.keys())


def test_detect_rivals_rejects_wps_excel_alias(monkeypatch):
    """WPS 抢注 Excel.Application -> et.exe 不得被误报为 Microsoft Excel。"""
    import monitor_tool.core.run_core as rc

    fake = _fake_excel_registry(
        "Excel.Application",
        r"<user>\AppData\Local\Kingsoft\WPS Office\12.1.0\office6\et.exe /Automation")
    monkeypatch.setitem(sys.modules, "winreg", fake)
    monkeypatch.setattr(rc.os.path, "isfile", lambda _p: True)
    assert rc.detect_rival_spreadsheets() == [], (
        "WPS 的 Excel 兼容 ProgID 不得被当成真 Excel")


def test_detect_rivals_accepts_real_excel_and_versioned_fallback(monkeypatch):
    """真实 EXCEL.EXE 才算 Excel；Generic 被 WPS 占用时版本化 ProgID 仍可识别。"""
    import monitor_tool.core.run_core as rc

    real_cmd = r'"C:\Program Files\Microsoft Office\root\Office16\EXCEL.EXE" /Automation'
    fake = _fake_excel_registry("Excel.Application", real_cmd)
    monkeypatch.setitem(sys.modules, "winreg", fake)
    monkeypatch.setattr(rc.os.path, "isfile", lambda _p: True)
    assert rc.detect_rival_spreadsheets() == ["excel"]

    values = {
        r"Excel.Application\CLSID": "{WPS}",
        "CLSID\\{WPS}\\LocalServer32": r"C:\Kingsoft\office6\et.exe /Automation",
        r"Excel.Application.16\CLSID": "{REAL-16}",
        "CLSID\\{REAL-16}\\LocalServer32": real_cmd.replace('"', ""),
    }
    fake2 = _FakeWinreg(values, values.keys())
    monkeypatch.setitem(sys.modules, "winreg", fake2)
    assert rc.detect_rival_spreadsheets() == ["excel"], (
        "Generic 被 WPS 占用时，版本化 Excel.Application.16 仍应命中真实 Excel")


def test_detect_rivals_rejects_missing_excel_exe_and_keeps_libreoffice(monkeypatch):
    """EXCEL.EXE 不存在不算安装；LibreOffice ProgID 仍独立探测且顺序固定。"""
    import monitor_tool.core.run_core as rc

    real_cmd = r"C:\Program Files\Microsoft Office\root\Office16\EXCEL.EXE /Embedding"
    fake = _fake_excel_registry("Excel.Application", real_cmd)
    monkeypatch.setitem(sys.modules, "winreg", fake)
    monkeypatch.setattr(rc.os.path, "isfile", lambda _p: False)
    assert rc.detect_rival_spreadsheets() == []

    fake_lo = _fake_excel_registry("Excel.Application", real_cmd,
                                   extra={"com.sun.star.ServiceManager": ""})
    fake_lo.keys.add("com.sun.star.ServiceManager")
    monkeypatch.setitem(sys.modules, "winreg", fake_lo)
    monkeypatch.setattr(rc.os.path, "isfile", lambda _p: True)
    assert rc.detect_rival_spreadsheets() == ["excel", "libreoffice"]


def test_exe_from_local_server_command_parses_quotes_and_arguments():
    """LocalServer32 命令行解析：引号/空格/参数；未闭合引号 fail-closed。"""
    import monitor_tool.core.run_core as rc

    assert rc._exe_from_local_server_command(
        r'"C:\Program Files\Microsoft Office\root\Office16\EXCEL.EXE" /Automation'
    ) == r"C:\Program Files\Microsoft Office\root\Office16\EXCEL.EXE"
    assert rc._exe_from_local_server_command(
        r"C:\Program Files\Microsoft Office\root\Office16\EXCEL.EXE /Embedding"
    ) == r"C:\Program Files\Microsoft Office\root\Office16\EXCEL.EXE"
    assert rc._exe_from_local_server_command(r"C:\x\EXCEL.EXE") == r"C:\x\EXCEL.EXE"
    assert rc._exe_from_local_server_command('"C:\\unterminated') == ""
    assert rc._exe_from_local_server_command("") == ""


def test_detect_rivals_finds_machine_excel_when_hkcu_shadows_it(monkeypatch):
    """HKCU 被 WPS 抢占导致 HKCR 解析到 et.exe 时，仍应通过 HKLM Classes 找到真实 Excel。"""
    import monitor_tool.core.run_core as rc

    clsid = "{00024500-TEST-SHADOW}"
    real_cmd = r"C:\Program Files\Microsoft Office\root\Office16\EXCEL.EXE /Automation"
    wps_cmd = r"C:\Kingsoft\office6\et.exe /Automation"
    values = {
        ("HKCR", r"Excel.Application.16\CLSID"): clsid,
        ("HKLM", r"SOFTWARE\Classes\Excel.Application\CLSID"): clsid,
        ("HKLM", "SOFTWARE\\Classes\\CLSID\\" + clsid + "\\LocalServer32"): real_cmd,
        ("HKCR", "CLSID\\" + clsid + "\\LocalServer32"): wps_cmd,
        ("HKCU", "Software\\Classes\\CLSID\\" + clsid + "\\LocalServer32"): wps_cmd,
    }
    fake = _FakeWinreg(values, values.keys())
    monkeypatch.setitem(sys.modules, "winreg", fake)
    monkeypatch.setattr(rc.os.path, "isfile", lambda p: p.lower().endswith(("excel.exe", "et.exe")))
    assert rc.detect_rival_spreadsheets() == ["excel"], (
        "HKCR 被 HKCU 的 WPS 覆盖时，必须继续检查 HKLM Classes 的真实 EXCEL.EXE")

def test_registry_default_values_skips_empty_and_duplicates():
    """注册表多视图读取：空值跳过、重复值去重，避免覆盖视图产生重复/空候选。"""
    import monitor_tool.core.run_core as rc

    empty = _FakeWinreg({"k": ""}, {"k"})
    assert rc._registry_default_values(empty, "k") == []
    dup = _FakeWinreg({"k": "v1"}, {"k"})
    assert rc._registry_default_values(dup, "k") == ["v1"]
