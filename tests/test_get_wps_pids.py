# -*- coding: utf-8 -*-
"""K10「看门狗 PID 归属校验」行为测试（2026-09-02）。

背景（根因）：
  ``_get_wps_pids`` 原先靠「工作簿文件名子串」匹配顶层窗口标题来收集 PID。
  窗口标题是**进程无关**的——任何显示了同名文件的程序都会把 PID 交进集合；
  随后 ``_watcher`` / ``_try_handle_wps_alert`` 会在该 PID 的窗口上点「确定」、
  发 ``WM_CLOSE``（``_is_dialog`` 对任何带 ``WS_CAPTION`` 的窗口都返回 True）。

  本机若用 Microsoft Excel（或其它表格软件）打开同名工作簿：
  其 PID 可能被误纳，看门狗会去操作其它应用的窗口与对话框——跨应用误操作，
  可能触碰用户未保存的编辑。
  （2026-12-27：WPS 会抢注 ``Excel.Application`` 指向 et.exe，竞品探测已收紧为
  核对真实 EXCEL.EXE 路径，不再把 WPS 的兼容 ProgID 误报为 Microsoft Excel。）

  修复：PID 准入增加**进程映像名**校验。真值基准取 COM 实例自身的映像名，
  并辅以 WPS 官方二进制白名单——后者覆盖「et.exe 弹窗由 wps.exe 承载」这类
  同族跨进程场景，避免漏收 WPS 真弹窗而重演 ``app.Run`` 永久阻塞（K8 教训）。

本测试用 fake win32 三件套注入模块全局（``win32gui`` / ``win32process`` /
``win32api``），无需真实 WPS 即可秒级回归。

运行： py -3 tests/test_get_wps_pids.py

2026-10-07 迁 pytest（R1 第九批 · 计数型）
------------------------------------------
原为**本地** `ok()/bad()` 计数脚本，**零 test 函数**，17 段全在 `main()`。

* 19 条 base 全部保留为 assert msg；PASS 文案保留在 docstring。
* ⚠⚠ **原实现把 fake 三件套写进 `wps_window` 模块全局后从不还原** ——
  在「一文件一进程」时代无害（进程退出即消失），但一旦与其它套件同进程运行
  （正是 R1 终局形态 `pytest tests`），**残留的 fake win32 会污染后续套件**
  （`test_alert_audit_trail` 等同样 import `wps_window` 并用 `win32gui`）。
  已加 autouse fixture **每例前后还原** —— 这是拆分/合并进程后**必须补的隔离**，
  属于本批修掉的真实缺陷。
"""
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for _p in (_ROOT, os.path.join(_ROOT, "src"), _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import pytest  # noqa: E402


# --------------------------------------------------------------------------
#  fake win32 三件套：把「窗口枚举 / PID 查询 / 进程映像名」变成可控输入
# --------------------------------------------------------------------------
class _FakeHandle(object):
    def __init__(self, pid):
        self.pid = pid


DEFAULT_CLS = "OrdinaryWindow"


class _FakeGui(object):
    """windows: {hwnd: (title, cls)}"""

    def __init__(self, windows):
        self.windows = windows

    def EnumWindows(self, cb, _):
        for hwnd in list(self.windows):
            cb(hwnd, None)

    def GetWindowText(self, hwnd):
        return self.windows[hwnd][0]

    def GetClassName(self, hwnd):
        return self.windows[hwnd][1]


class _FakeProcess(object):
    def __init__(self, images):
        self.images = images  # pid -> "xxx.exe"

    def GetWindowThreadProcessId(self, hwnd):
        return (0, hwnd // 1000)  # pid 编码在 hwnd 高位，见 _mk 约定

    def GetModuleFileNameEx(self, handle, module):
        pid = handle.pid
        if pid not in self.images:
            raise RuntimeError("no image for pid %s" % pid)
        return "C:\\fake\\" + self.images[pid]


class _FakeApi(object):
    def __init__(self, denied=()):
        self.denied = set(denied)  # 这些 pid 模拟 OpenProcess 失败

    def OpenProcess(self, access, inherit, pid):
        if pid in self.denied:
            raise RuntimeError("access denied for pid %s" % pid)
        return _FakeHandle(pid)

    def CloseHandle(self, handle):
        return True


@pytest.fixture(autouse=True)
def restore_win32():
    """每例前后还原 `wps_window` 的 win32 三件套。

    原实现直接覆盖且从不还原 —— 同进程跑其它套件时会残留 fake win32 并污染它们。
    """
    import monitor_tool.wps.wps_window as W
    saved = (W.win32gui, W.win32process, W.win32api)
    try:
        yield W
    finally:
        W.win32gui, W.win32process, W.win32api = saved


def _install(W, windows, images, denied=()):
    """注入 fake 三件套；windows 为 [(title, pid)] 或 [(title, pid, cls)]。

    hwnd 编码为 ``pid * 1000 + i``，使 fake ``GetWindowThreadProcessId``
    可用 ``hwnd // 1000`` 反推 pid。未给 cls 时用 DEFAULT_CLS（非主窗口类），
    以保证既有用例不触发 K11 的「外壳进程纳入」分支。
    """
    wmap = {}
    for i, item in enumerate(windows):
        title, pid = item[0], item[1]
        cls = item[2] if len(item) > 2 else DEFAULT_CLS
        wmap[pid * 1000 + i] = (title, cls)
    W.win32gui = _FakeGui(wmap)
    W.win32process = _FakeProcess(images)
    W.win32api = _FakeApi(denied)
    return wmap


class _FakeApp(object):
    def __init__(self, hwnd=900000):
        self.Hwnd = hwnd


def _run(W, windows, images, com_pid=900, com_hwnd=900000,
         paths=("D:\\data\\淮安市管廊监测表.xlsx",), denied=()):
    _install(W, windows, images, denied)
    images = dict(images)
    images.setdefault(com_pid, "et.exe")
    W.win32process = _FakeProcess(images)
    app = _FakeApp(com_hwnd)
    return W._get_wps_pids(app, list(paths))


# ---------------------------------------------------------------- 1
def test_com_instance_pid_always_included(restore_win32):
    """1. 无任何匹配窗口时，COM 实例自身 PID 必须入集合，main_hwnd 回落到 com_hwnd。

    PASS 文案（迁移前 `_ok` 记录）：仅含 COM 实例 pid=900，main_hwnd 回落到 com_hwnd
    """
    W = restore_win32
    pids, main_hwnd = _run(W, [], {900: "et.exe"})
    ok = pids == {900} and main_hwnd == 900000
    assert ok, "COM 实例 PID 应始终入集合"     # 局部 pids/main_hwnd 带实得


# ---------------------------------------------------------------- 2
def test_same_family_window_included(restore_win32):
    """2. 同族 WPS 进程（同一映像名 et.exe）应收入。

    PASS 文案（迁移前 `_ok` 记录）：WPS 表格窗口 pid=1001 已收入
    """
    W = restore_win32
    wins = [("淮安市管廊监测表.xlsx - WPS 表格", 1001)]
    pids, _ = _run(W, wins, {900: "et.exe", 1001: "et.exe"})
    assert 1001 in pids, "同族 WPS 窗口应收入"     # 局部 pids 带实得集合


# ---------------------------------------------------------------- 3
def test_whitelist_covers_cross_process(restore_win32):
    """3. 同族跨进程：et.exe 的弹窗由 **wps.exe** 承载，仍须收入（否则 app.Run 挂死）。

    PASS 文案（迁移前 `_ok` 记录）：白名单兜底生效，wps.exe 未被漏收（否则 app.Run 会重新挂死）
    """
    W = restore_win32
    wins = [("淮安市管廊监测表.xlsx - WPS 表格", 1001)]
    pids, _ = _run(W, wins, {900: "et.exe", 1001: "wps.exe"})
    assert 1001 in pids, "同族 wps.exe 不得漏收"


# ---------------------------------------------------------------- 4
def test_excel_pid_excluded(restore_win32):
    """4. 【核心 K10】Excel 打开同名工作簿时，其 PID 必须被排除，WPS 的保留。

    PASS 文案（迁移前 `_ok` 记录）：Excel pid=2002 已排除，WPS pid=1001 保留
    """
    W = restore_win32
    wins = [("淮安市管廊监测表.xlsx - WPS 表格", 1001),
            ("淮安市管廊监测表.xlsx - Excel", 2002)]
    pids, _ = _run(W, wins, {900: "et.exe", 1001: "et.exe", 2002: "excel.exe"})
    ok = 2002 not in pids and 1001 in pids
    assert ok, "Excel 进程不得被误纳"          # 局部 pids 带实得集合


# ---------------------------------------------------------------- 5
def test_libreoffice_pid_excluded(restore_win32):
    """5. LibreOffice（soffice.bin）同样必须排除。"""
    W = restore_win32
    wins = [("淮安市管廊监测表.xlsx - LibreOffice Calc", 3003)]
    pids, _ = _run(W, wins, {900: "et.exe", 3003: "soffice.bin"})
    assert 3003 not in pids, "LibreOffice 进程不得被误纳"


# ---------------------------------------------------------------- 6
def test_main_hwnd_never_points_to_excel(restore_win32):
    """6. 唯一匹配窗口来自 Excel 时，main_hwnd 不得指向 Excel。

    PASS 文案（迁移前 `_ok` 记录）：main_hwnd 正确回落到 com_hwnd，看门狗不会操作 Excel 窗口
    """
    W = restore_win32
    wins = [("淮安市管廊监测表.xlsx - Excel", 2002)]
    pids, main_hwnd = _run(W, wins, {900: "et.exe", 2002: "excel.exe"})
    ok = main_hwnd == 900000 and pids == {900}
    assert ok, "main_hwnd 不得指向 Excel"      # 局部 main_hwnd/pids 带实得


# ---------------------------------------------------------------- 7
def test_full_name_with_extension_matches(restore_win32):
    """7. 全名（含扩展名）命中优先。

    PASS 文案（迁移前 `_ok` 记录）：标题含完整文件名（含 .xlsx）时命中
    """
    W = restore_win32
    hit = W._title_matches_workbook(
        "淮安市管廊监测表.xlsx - WPS 表格", ["淮安市管廊监测表.xlsx"])
    assert hit, "全名匹配应命中"


# ---------------------------------------------------------------- 8
def test_short_prefix_does_not_false_match(restore_win32):
    """8. 短前缀保护：过短文件名不得靠 1 个字符误命中无关窗口。

    PASS 文案（迁移前 `_ok` 记录）：
        文件名 'a.xls' 未误命中 '销售台账.xlsx'（MIN_TITLE_MATCH_LEN 闸门生效）
    """
    W = restore_win32
    hit = W._title_matches_workbook("销售台账.xlsx - WPS 表格", ["a.xls"])
    assert not hit, "过短前缀不得参与匹配"      # 'a.xls' 命中了无关标题


# ---------------------------------------------------------------- 9
def test_min_title_match_len_boundary(restore_win32):
    """9. 长度闸门边界（仅走前缀路径）：len(base)=guard-1 拒绝、=guard 放行。"""
    W = restore_win32
    guard = W.MIN_TITLE_MATCH_LEN
    # base 长度 = guard-1 -> 前缀不放行；标题亦不含带扩展名全名 -> 整体不命中
    short = "x" * (guard - 1) + ".xlsx"
    # base 长度 = guard -> 前缀放行
    exact = "x" * guard + ".xlsx"
    r1 = W._title_matches_workbook("x" * (guard - 1) + " - WPS 表格", [short])
    r2 = W._title_matches_workbook("x" * guard + " - WPS 表格", [exact])
    assert (not r1) and r2, "长度闸门边界不符"    # 局部 r1/r2 带两侧实得


# --------------------------------------------------------------- 10
def test_unknown_image_name_fails_open(restore_win32):
    """10. 映像名取不到时**放行**（宁可多收，不可漏收导致 app.Run 挂死）。

    PASS 文案（迁移前 `_ok` 记录）：OpenProcess 失败导致无法证伪时放行（避免重演 K8 挂死）
    """
    W = restore_win32
    wins = [("淮安市管廊监测表.xlsx - 某程序", 4004)]
    pids, _ = _run(W, wins, {900: "et.exe", 4004: "unknown.exe"}, denied=(4004,))
    assert 4004 in pids, "无法取映像名时应放行"     # 局部 pids 带实得集合


# --------------------------------------------------------------- 11
def test_pid_image_name_robust(restore_win32):
    """11. `_pid_image_name` 对无效输入（0 / None）健壮：返回 None 且不抛异常。

    PASS 文案（迁移前 `_ok` 记录）：pid=0 / None 均返回 None 且不抛异常
    """
    W = restore_win32
    _install(W, [], {900: "et.exe"})
    r0 = rn = "unset"
    raised = None
    try:
        r0 = W._pid_image_name(0)
        rn = W._pid_image_name(None)
    except Exception as e:  # noqa: BLE001
        raised = e
    assert raised is None, "_pid_image_name 无效输入不得抛异常"   # 局部 raised 带异常
    assert r0 is None and rn is None, "无效 pid 应返回 None"     # 局部 r0/rn 带实得


# --------------------------------------------------------------- 12
def test_whitelist_contents(restore_win32):
    """12. 白名单含 WPS 核心组件，不含任何竞品二进制。

    PASS 文案（迁移前 `_ok` 记录）：白名单含 wps.exe/et.exe/wpp.exe/wpspdf.exe 且不含任何竞品二进制
    """
    W = restore_win32
    need = ("wps.exe", "et.exe", "wpp.exe", "wpspdf.exe")
    miss = [n for n in need if n not in W.WPS_IMAGE_NAMES]
    rival = [n for n in ("excel.exe", "soffice.bin", "soffice.exe")
             if n in W.WPS_IMAGE_NAMES]
    assert not miss and not rival, "白名单内容有误"    # 局部 miss/rival 带明细


# --------------------------------------------------------------- 13
def test_is_wps_pid_decisions(restore_win32):
    """13. `_is_wps_pid` 三类判定：同映像名 / 白名单内 / 竞品。

    PASS 文案（迁移前 `_ok` 记录）：3 类判定全部正确（同映像名/白名单/竞品）
    """
    W = restore_win32
    _install(W, [], {900: "et.exe", 1001: "et.exe", 2002: "excel.exe"})
    cases = [
        (900, "et.exe", True, "与基准同映像名"),
        (1001, "wps.exe", True, "白名单内"),
        (2002, "et.exe", False, "excel.exe 非 WPS"),
    ]
    bad_case = []
    for pid, ref, expect, desc in cases:
        got = W._is_wps_pid(pid, ref)
        if got != expect:
            bad_case.append("%s(期望%s实得%s)" % (desc, expect, got))
    assert not bad_case, "_is_wps_pid 判定错误"     # 局部 bad_case 带逐项明细


# --------------------------------------------------------------- 14
def test_aggregate_reexports(restore_win32):
    """14. 聚合层 re-export 完整（防止拆分后漏链）。

    PASS 文案（迁移前 `_ok` 记录）：monitor_tool.wps.wps_automation 已 re-export 全部 K10 符号
    """
    import monitor_tool.wps.wps_automation as agg
    miss = [n for n in ("WPS_IMAGE_NAMES", "MIN_TITLE_MATCH_LEN",
                        "_pid_image_name", "_is_wps_pid",
                        "_title_matches_workbook")
            if not hasattr(agg, n)]
    assert not miss, "聚合层 re-export 缺失"      # 局部 miss 带缺失符号


# --------------------------------------------------------------- 15
def test_shell_process_included(restore_win32):
    """15. 【K11】拥有 WPS 主窗口（XLMAIN）的进程须纳入作用域（防漏收弹窗）。"""
    W = restore_win32
    wins = [("WPS Office", 10312, "XLMAIN")]
    pids, _ = _run(W, wins, {900: "et.exe", 10312: "wps.exe"})
    assert 10312 in pids, "外壳进程不得漏收（否则弹窗无人拦截）"   # 局部 pids 带实得


# --------------------------------------------------------------- 16
def test_non_wps_process_excluded_even_with_main_class(restore_win32):
    """16. 【K11】非 WPS 进程的「主窗口类」窗口不得纳入。"""
    W = restore_win32
    wins = [("WPS Office", 5005, "XLMAIN")]
    pids, _ = _run(W, wins, {900: "et.exe", 5005: "explorer.exe"})
    assert 5005 not in pids, "非 WPS 进程不得纳入"     # 局部 pids 带实得


# --------------------------------------------------------------- 17
def test_real_world_scenario_scope(restore_win32):
    """17. 【K11】真机场景复现：标题不含文件名时仍须覆盖 COM 实例 + UI 外壳。

    真机实测：COM=et.exe(900) 不可见；唯一可见 WPS 窗口是 wps.exe(10312)
    的 XLMAIN，标题 "WPS Office" 不含文件名 -> 旧逻辑会完全漏掉 10312。

    PASS 文案（迁移前 `_ok` 记录）：
        pids 覆盖 COM 实例与 UI 外壳两者（[900, 10312]）
        标题不含文件名时 main_hwnd 正确回落到 com_hwnd
    """
    W = restore_win32
    wins = [("WPS Office", 10312, "XLMAIN")]
    pids, main_hwnd = _run(W, wins, {900: "et.exe", 10312: "wps.exe"})
    assert pids == {900, 10312}, "应覆盖 COM 实例 + UI 外壳"   # 局部 pids 带实得
    assert main_hwnd == 900000, "main_hwnd 应回落 com_hwnd"    # 局部 main_hwnd 带实得


# ---------------------------------------------------------------------------
# run_all_tests 的退出码契约垫片。
# ⚠ 删掉这段 = 门禁静默失效：`run_all_tests.run_one()` 以子进程跑本脚本并取退出码。
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))