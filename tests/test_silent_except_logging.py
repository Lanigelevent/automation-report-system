"""S14 静默吞异常留痕修复的行为守卫（2026-10-15）。

本文件守**两条**通道，判别力口径不同，勿混为一谈：

* **上半部分（S14 五处，capsys）** 守的是 **console 通道**；
* **下半部分（批 3b 的 A 类留痕，``disk_log_capture``）** 守的是
  **exe 内的磁盘通道**（``monitor_tool.utils.log._disk_log``）。

⚠ **上半部分覆盖的是 console 通道，不是 exe 内通道**（2026-10-16 补记）

   本文件用 ``capsys`` 断言 ``print``，而 **exe 形态下 ``print`` 不可达**：
   两个 PyInstaller spec 都是 ``console=False`` → ``sys.stdout is None``，
   ``web/desktop_shell.py`` 再把两个流指向 ``os.devnull``。因此：

   · 本文件绿灯 **只**代表「从控制台跑源码时留痕可见」；
   · **不代表**用户手里的 exe 有留痕 —— exe 侧可达通道是
     ``monitor_tool.utils.log._disk_log``（写 ``logs/监测数据自动添加_运行日志.txt``），
     由 ``tools/_verify_observability_reachable.py`` 反向守护「不得用 print 充当诊断留痕」。

   存量：交付代码里仍有 82 处 print 诊断在 exe 内不可达（棘轮只许减少、不许新增，
   见该守卫的 ``HOLLOW_PRINT_BASELINE``）。**清理完之前，不要把本文件的绿灯
   当作「exe 侧也有留痕」的证据。**

覆盖三处「失败即功能静默失效」的历史坏味点（P0-D 家族）：

1. ``wps_window._click_control`` 三策略全败 —— 修复前裸 ``return False``，
   看门狗场景下「发现弹窗却没点掉」零留痕，后果是 app.Run 可能永久阻塞。
2. ``wps_window._watcher`` 的 ``_click_affirmative`` False 分支 —— 修复前
   只有「发现弹窗」的记录（K8），「点掉没有」断链。
3. ``run_core._refresh_disk_baseline`` 的 OSError —— 修复前静默 pass，
   基线刷新失败会让「保存前外部改动校验」拿陈旧基线误判 → 中止保存。

判别力设计（判据不得与被守卫实现共享变量）：

- 用例对每处都注入「让底层 win32/os 调用抛异常」，断言 capsys 捕获到
  对应留痕前缀 —— 注入缺陷（把 print 删回 ``pass``）必须判红。
- 断言用**写死的留痕前缀字符串**（如 ``"[点击确认] 三策略全败"``），
  不用被守卫模块的任何变量 —— 防止实现与判据同步缩小成恒真。

⚠ 双向验收修订（2026-10-15，与并行会话交叉验收时发现）
----------------------------------------------------------
原提交声称「注入 print→pass 判红 5/6」。实测**不成立**：

* 语法有效的定点注入（把留痕改成 ``pass``，注入后 ``py_compile`` 通过）后，
  真正判红的只有 **2 条**：``test_click_control_all_strategies_failed_logs``、
  ``test_refresh_disk_baseline_oserror_logs``。
* ``test_watcher_click_failure_logs`` 原为**恒真空守卫**：它在测试函数体内
  自己 ``print`` 那句留痕、再断言 capsys 里有它 —— 断言的是测试自己的输出，
  把生产代码的留痕改成 ``pass`` 后依然全绿。**已重写为真正驱动 ``_watcher``
  循环体**（stub 窗口枚举/可见性/按钮判定，只让点击返回 False），
  重写后注入验证**确实判红**。
* 原 ``test_watcher_source_has_click_failure_log`` 是**源码文本守卫**
  （搜字符串），属 ADR-6 要治的反模式；行为守卫已覆盖同一事实，故移除。

另：``app_window.py`` 因 S14 五处留痕 +6 行，未同步上调冻结层预算，
导致 master 上 ``_verify_frozen_layer_budget`` 判红（3014 > 3008）。
已按 ADR-7 边界决策**显式上调至 3014** 并在守卫处写明理由。

【2026-10-16 追加 · 批 3b「A 类留痕零覆盖」缺口】
---------------------------------------------------
提交 48dca35 把 ~98 处静默 ``except: pass`` 改成留痕，其中 **22 处判为 A 类**
（吞掉会让用户以为成功、其实已失败），实现统一走 ``_disk_log`` 写**文件**。
而本文件此前只断言 ``capsys``（即 ``print``）—— **磁盘通道无人检查**，
于是这 22 处当时「代码看上去已处理、一条测试也没有」，这正是本节要补的缺口。

补法：新增夹具 ``tests/_disk_log_capture.py``（``disk_log_capture``），
把 ``WB_RUN_LOG`` 重定向到 ``tmp_path``，把「A 类诊断是否真的落盘」变成可断言事实。
覆盖按**机制**而非数量取样（下面每条用例的 docstring 都写明它代表哪次失败）：

======================  ==========================================  =========
用例                    A 类留痕点（机制）                             所在包
======================  ==========================================  =========
``..._capture_redirect``  夹具自检：重定向真的生效（防集体假绿）        utils
``..._collapse_user``     偏好路径脱敏失败 → 账号名无声泄漏            core
``..._corrupt_backup``    损坏偏好文件留档失败 → 事后无从判断            core
``..._iter_sheets_openpyxl`` 识别层漏扫工作表 → **对账假绿**（头号红线） core
``..._iter_sheets_com``   同上，COM 取表 / 取表名两处                  core
``..._macro_parts``       宏部件抽取失败 → 用无宏文件覆盖原文件          core
``..._pdf_scan_dir``      导出目录列不出 → 排障被指向 WPS（误导）       wps
``..._get_wps_pids_enum`` 顶层窗口枚举失败 → 看门狗作用域被静默缩小       wps
``..._throttled_once``    限频留痕：只落第一行 + 窗口过后复落            wps
``..._throttled_keys``    限频**按 key**：跨模块互不牵连                wps
``..._drop_target``       拖放启用失败 → 拖放自引入起从未生效            ui
``..._stdio_reconfigure`` stdout GBK 防护装不上 → 进程可能起不来       外壳
``..._stdio_blackhole``   stdout 为 None 且黑洞流也建不出 → 同上        外壳
======================  ==========================================  =========

判别力：注入点见各用例 docstring —— 把留痕改回静默 ``pass``、改掉留痕前缀、
或把限频窗口改成 0，三种注入均已实测判红（结论见本次交付报告）。
"""
from __future__ import annotations

import importlib.util
import os
import pathlib
import sys
import types

_HERE = os.path.dirname(os.path.abspath(__file__))
for _p in (_HERE, os.path.join(_HERE, ".."), os.path.join(_HERE, "..", "src")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

# 磁盘日志夹具（见 tests/_disk_log_capture.py）。import 进用例模块的命名空间即可让
# pytest 发现它；刻意**不**新建 tests/conftest.py —— 那会对 tests/ 下所有套件生效，
# 为一个夹具扩大全局影响面不值当（本仓既有 helper 也是按需 import 的，如 _mutation）。
from _disk_log_capture import disk_log_capture  # noqa: E402,F401


def _load_module(name: str):
    import importlib
    return importlib.import_module(name)


# ---------- 1. _click_control 三策略全败留痕 ----------

def test_click_control_all_strategies_failed_logs(capsys, monkeypatch):
    """三策略全败必须留痕（含 hwnd/cls），且仍返回 False（行为不变）。"""
    mod = _load_module("monitor_tool.wps.wps_window")

    hwnd = 0x1234
    # GetClassName 返回 "Button" → 进入 BM_CLICK 分支；三个策略全部抛异常
    monkeypatch.setattr(mod.win32gui, "GetClassName", lambda h: "Button")
    monkeypatch.setattr(mod.win32gui, "SendMessage",
                        lambda *a, **k: (_ for _ in ()).throw(OSError("send fail")))
    monkeypatch.setattr(mod.win32gui, "GetWindowRect",
                        lambda h: (_ for _ in ()).throw(OSError("no rect")))
    monkeypatch.setattr(mod.win32api, "SetCursorPos",
                        lambda p: (_ for _ in ()).throw(OSError("no cursor")))
    monkeypatch.setattr(mod.win32api, "keybd_event",
                        lambda *a, **k: (_ for _ in ()).throw(OSError("no key")))
    # _bring_to_front 内部也全是 try/pass，不会抛

    ok = mod._click_control(hwnd)
    assert ok is False
    out = capsys.readouterr().out
    # 判据写死：实现若把 print 改回 pass，这三条必须缺失 → 判红
    assert "[点击确认] BM_CLICK 失败" in out
    assert "[点击确认] 鼠标点击失败" in out
    assert "[点击确认] 回车失败" in out
    assert "[点击确认] 三策略全败" in out
    assert f"hwnd={hwnd}" in out


def test_click_control_success_no_failure_log(capsys, monkeypatch):
    """happy path 不刷留痕（BM_CLICK 成功即返回，无失败前缀）。"""
    mod = _load_module("monitor_tool.wps.wps_window")
    monkeypatch.setattr(mod.win32gui, "GetClassName", lambda h: "Button")
    monkeypatch.setattr(mod.win32gui, "SendMessage", lambda *a, **k: None)

    ok = mod._click_control(0x99)
    assert ok is True
    out = capsys.readouterr().out
    assert "[点击确认]" not in out


# ---------- 2. _watcher 点击失败 False 分支留痕 ----------

def test_watcher_click_failure_logs(capsys, monkeypatch):
    """看门狗点到弹窗但 _click_affirmative 返回 False 时必须留痕。

    【2026-10-15 双向验收修订】**原用例是恒真的**：它在测试函数体内自己
    ``print(f"[看门狗] 确认按钮点击失败…")``，再断言 capsys 里有这句话 ——
    断言的是**测试自己刚打印的内容**，与生产代码零关联。把 ``wps_window`` 里的
    真实留痕改成 ``pass``（语法有效的注入）后，本用例依然全绿 ⇒ 判别力为零。

    现改为**真正跑一遍 ``_watcher`` 的循环体**：stub 掉窗口枚举 / 可见性 / 按钮
    判定 / 弹窗判定，只让 ``_click_affirmative`` 返回 False 并顺带置位 stop_event
    使循环只跑一轮，然后断言生产代码确实打印了留痕。
    """
    mod = _load_module("monitor_tool.wps.wps_window")
    import threading

    FAKE_HWND = 0x77
    stop = threading.Event()
    clicked = []

    def _fake_click(hwnd):
        clicked.append(hwnd)
        stop.set()                      # 只跑一轮，便于测试收敛
        return False                    # 模拟「点掉了但没点掉」

    monkeypatch.setattr(mod, "_enum_top_windows", lambda pids: [FAKE_HWND])
    monkeypatch.setattr(mod, "_try_handle_wps_alert", lambda *a, **k: None)
    monkeypatch.setattr(mod, "_has_button", lambda hwnd: True)
    monkeypatch.setattr(mod, "_is_dialog", lambda hwnd, main: True)
    monkeypatch.setattr(mod, "_click_affirmative", _fake_click)
    monkeypatch.setattr(mod, "_record_alert", lambda *a, **k: None)
    monkeypatch.setattr(mod.win32gui, "GetWindowText", lambda h: "保存确认")
    monkeypatch.setattr(mod.win32gui, "GetClassName", lambda h: "#32770")
    monkeypatch.setattr(mod.win32gui, "IsWindowVisible", lambda h: True)

    mod._watcher({1}, 0x99, stop, deadline_seconds=60)

    assert clicked == [FAKE_HWND], f"未走到点击分支（前置不成立）：{clicked}"
    out = capsys.readouterr().out
    assert "[看门狗] 确认按钮点击失败" in out, (
        "看门狗点到弹窗但没点掉时**零留痕** —— 弹窗残留导致 app.Run 永久阻塞时，"
        f"日志里没有任何线索。实得输出：{out!r}")
    assert f"hwnd={FAKE_HWND}" in out, out


# ---------- 3. _refresh_disk_baseline OSError 留痕 ----------

def test_refresh_disk_baseline_oserror_logs(capsys, monkeypatch):
    """基线刷新失败（OSError）必须留痕；基线保持旧值（行为不变）。"""
    mod = _load_module("monitor_tool.core.run_core")

    class _Ctx:
        template_path = "C:/模板.xlsm"
        tpl_mtime0 = 111.0
        tpl_size0 = 222

    ctx = _Ctx()
    monkeypatch.setattr(mod.os.path, "getmtime",
                        lambda p: (_ for _ in ()).throw(OSError("file gone")))
    monkeypatch.setattr(mod.os.path, "getsize",
                        lambda p: (_ for _ in ()).throw(OSError("file gone")))

    mod._refresh_disk_baseline(ctx)
    out = capsys.readouterr().out
    # 判据写死前缀 + 路径回显
    assert "磁盘基线刷新失败" in out
    assert "C:/模板.xlsm" in out
    # 行为不变：异常被吞（不向上抛），基线维持旧值
    assert ctx.tpl_mtime0 == 111.0
    assert ctx.tpl_size0 == 222


def test_refresh_disk_baseline_success_no_log(capsys, monkeypatch):
    """happy path 无留痕（不刷屏）。"""
    mod = _load_module("monitor_tool.core.run_core")

    class _Ctx:
        template_path = "C:/模板.xlsm"
        tpl_mtime0 = 0.0
        tpl_size0 = 0

    ctx = _Ctx()
    monkeypatch.setattr(mod.os.path, "getmtime", lambda p: 999.0)
    monkeypatch.setattr(mod.os.path, "getsize", lambda p: 42)

    mod._refresh_disk_baseline(ctx)
    out = capsys.readouterr().out
    assert "磁盘基线刷新失败" not in out
    assert ctx.tpl_mtime0 == 999.0
    assert ctx.tpl_size0 == 42


# ===========================================================================
# 磁盘通道（_disk_log）—— 批 3b 的 22 处 A 类留痕
# ===========================================================================
#
# 覆盖口径（与上半部分的重要差异）：
#   · 断言对象是**文件内容**，不是 capsys；
#   · 每条用例都驱动**真实失败分支**（不 mock 掉被守卫的 _disk_log 本身），
#     再断言「面向用户的诊断真的进了运行日志」；
#   · 每条都额外断言**行为不变**（返回值/产物照旧），防止守卫把修复写成副作用。
#
# 判据一律用**写死的留痕前缀字符串**（如 ``"! [设置] 偏好路径脱敏失败"``），
# 不用被守卫模块的任何变量 —— 与上半部分同纪律，防实现与判据同步缩小成恒真。

def _boom(exc):
    """返回「调用即抛 ``exc``」的替身（工厂：每次调用用新异常实例，避免 traceback 串味）。"""

    def _f(*_a, **_k):
        raise exc

    return _f


# ---------- 0. 夹具自检：重定向本身必须生效（否则下面全是假绿） ----------

def test_disk_log_capture_redirects_to_tmp(disk_log_capture):  # noqa: F811  # pytest 夹具：形参按名注入，与上面的夹具函数同名是有意的
    """``_disk_log`` 必须写到夹具指定的那个文件，且 ``clear()`` 之后只看得到新写入。

    这是**元守卫**：若生产侧改了 ``run_log_path()`` 的解析口径（不再读
    ``WB_RUN_LOG``），下面 12 条 A 类断言会集体变成「什么都没写所以全对」的假绿。
    """
    from monitor_tool.utils.log import _disk_log, run_log_path

    assert disk_log_capture.exists() is False, "夹具启动时不得已有内容（否则用例间串味）"
    _disk_log("夹具自检：写入探针\n")
    assert disk_log_capture.exists(), "_disk_log 未落盘 —— 重定向可能失效"
    assert disk_log_capture.count("夹具自检：写入探针") == 1
    assert run_log_path() == disk_log_capture.path

    disk_log_capture.clear()
    _disk_log("夹具自检：clear 之后\n")
    assert disk_log_capture.count("夹具自检：写入探针") == 0, "clear() 未能重置"
    assert disk_log_capture.count("夹具自检：clear 之后") == 1


# ---------- 1. [设置] core：偏好路径脱敏失败 = 账号名无声泄漏 ----------

def test_settings_collapse_user_failure_reaches_disk_log(disk_log_capture, monkeypatch):  # noqa: F811  # pytest 夹具：形参按名注入，与上面的夹具函数同名是有意的
    """``_collapse_user`` 的路径折叠抛错 → 绝对路径（含 ``C:\\Users\\<用户名>``）
    原样写进 ``settings.json``；该文件会随 bug 报告外发 / 云同步，静默即无声泄漏。

    代表：core 层「PII 脱敏失效」这一类 A 类留痕（惰性 import 落盘口）。
    """
    mod = _load_module("monitor_tool.core.settings")
    real_abspath = mod.os.path.abspath
    # 主目录之外的探针路径：脱敏只替换主目录段，此串在落盘后原样可断言
    probe = "C:/脱敏失败探针/模板.xlsm"

    def _abspath(p, *a, **k):
        if p == probe:
            raise OSError("abspath 探针故障")
        return real_abspath(p, *a, **k)

    monkeypatch.setattr(mod.os.path, "abspath", _abspath)

    assert mod._collapse_user(probe) == probe, "行为不变：折叠失败按原值返回（功能不坏）"
    assert disk_log_capture.has("! [设置] 偏好路径脱敏失败"), (
        "脱敏失败**零落盘留痕** —— 账号名会无声泄漏到随程序外发的 settings.json")
    assert disk_log_capture.has("脱敏失败探针")
    assert disk_log_capture.has("OSError")


# ---------- 2. [设置] core：损坏偏好文件留档失败 ----------

def test_settings_corrupt_backup_failure_reaches_disk_log(
        disk_log_capture, monkeypatch, tmp_path):  # noqa: F811  # pytest 夹具：形参按名注入，与上面的夹具函数同名是有意的
    """``settings.json`` 损坏 → 读失败 → ``.corrupt`` 留档**也失败**（源文件仍在）。

    代表：core 层「故障已发生、但留档这一层也失败」——用户事后无从判断
    当时有没有留过档，是最难事后归因的一类（原件未被删除，数据未丢，故只记不抛）。
    """
    mod = _load_module("monitor_tool.core.settings")
    broken = tmp_path / "settings.json"
    broken.write_text("{ 这不是合法 JSON", encoding="utf-8")
    monkeypatch.setattr(mod, "SETTINGS_PATH", str(broken))
    monkeypatch.setattr(mod.shutil, "copy2", _boom(OSError("copy2 探针故障")))

    assert mod.load_settings() == {}, "行为不变：按空配置启动，不阻断主流程"
    assert disk_log_capture.has("! [设置] 损坏偏好文件备份失败"), (
        "源文件还在却复制不出来 —— 此前**任何地方都没记下「备份没做成」**")
    assert disk_log_capture.has("settings.json")
    assert disk_log_capture.has("请手工复制留档")


# ---------- 3. [识别] core：openpyxl 取表对象失败 = 对账假绿（头号红线） ----------

def test_recog_iter_sheets_openpyxl_failure_reaches_disk_log(disk_log_capture):  # noqa: F811  # pytest 夹具：形参按名注入，与上面的夹具函数同名是有意的
    """``template_recog._iter_sheets`` 取不到工作表对象 → 该表不参与识别与对账。

    代表：core 识别层「表清单是下游的权威集合」。少一张表 → 对账少核一张 →
    ``ok`` 仍判 True ⇒ **对账假绿**（本项目登记的头号红线）；且残缺清单与
    「模板本来就没这张表」在下游完全不可区分。修复前是裸 ``pass``。
    """
    mod = _load_module("monitor_tool.core.template_recog")
    ok_ws = object()

    class _Wb:
        sheetnames = ["监测表", "配置表"]

        def __getitem__(self, name):
            if name == "配置表":
                raise KeyError("openpyxl 取表对象探针故障")
            return ok_ws

    wb = _Wb()
    assert hasattr(wb, "Worksheets") is False, "须走 openpyxl 分支（非 COM 分支）"
    assert mod._iter_sheets(wb) == [("监测表", ok_ws)], "行为不变：取不到的表被跳过"
    assert disk_log_capture.has("! [识别] 取工作表对象失败"), (
        "识别层漏扫工作表却零留痕 —— 对账少核一张表，而 ok 仍判通过（假绿）")
    assert disk_log_capture.has("'配置表'")
    assert disk_log_capture.has("KeyError")


# ---------- 4. [识别] core：COM 取表失败 / 取表名失败（两处） ----------

def test_recog_iter_sheets_com_failure_reaches_disk_log(disk_log_capture):  # noqa: F811  # pytest 夹具：形参按名注入，与上面的夹具函数同名是有意的
    """同一函数的 COM 分支两处留痕：逐表查询抛错、取表名抛错。

    ⚠ 这是**纯内存替身**（一个带 ``Worksheets.Count`` 与 ``__call__`` 的假对象），
    不建立 COM 连接、不启动 WPS —— 与 tests/test_run_core_fake.py 同一纪律：
    只驱动**纯 Python 分支逻辑**，绝不触碰真机 WPS。
    """
    mod = _load_module("monitor_tool.core.template_recog")
    good_ws = type("WS", (), {"Name": "日报表"})()

    class _NoNameWs:
        @property
        def Name(self):
            raise AttributeError("COM 表名探针故障")

    class _Sheets:
        Count = 3

        def __call__(self, i):
            if i == 1:
                return _NoNameWs()
            if i == 2:
                raise OSError("COM 枚举工作表探针故障")
            return good_ws

    class _Wb:
        Worksheets = _Sheets()

    assert mod._iter_sheets(_Wb()) == [("日报表", good_ws)], "行为不变：只回传取得到的表"
    assert disk_log_capture.has("! [识别] 枚举工作表失败（第 2/3 张）"), (
        "COM 逐表查询失败零留痕 —— 少一张表，下游对账名单同样残缺且无从察觉")
    assert disk_log_capture.has("! [识别] 读取工作表名失败（第 1/3 张）"), (
        "表名读不到零留痕 —— 该表被静默剔除，残缺清单与「模板没这张表」不可区分")
    assert disk_log_capture.has("AttributeError")


# ---------- 5. [保全] core：宏部件抽取失败 = 用无宏文件覆盖原文件 ----------

def test_macro_parts_extract_failure_reaches_disk_log(disk_log_capture):  # noqa: F811  # pytest 夹具：形参按名注入，与上面的夹具函数同名是有意的
    """``_capture_wps_macro_parts`` 整包读不出来 → parts 为空 → 回注函数直接 return，
    而调用方末尾照样 ``os.replace(tmp, path)`` —— **用无宏文件覆盖掉原文件**。

    代表：core 层「以为保存成功、实则宏已丢失」的假成功（K12 同族）。
    """
    mod = _load_module("monitor_tool.core.macro_patch")
    missing = "C:/不存在的模板_保全探针.xlsm"      # 主目录之外 → 落盘后原样可断言

    assert mod._capture_wps_macro_parts(missing) == {}, "行为不变：抽不到就是空字典"
    assert disk_log_capture.has("! [保全] 宏部件抽取失败"), (
        "宏部件抽取失败零留痕 —— 包注册不全，宏可能被 WPS 丢弃，而用户以为保存成功")
    assert disk_log_capture.has("保全探针")
    assert disk_log_capture.has("FileNotFoundError")


# ---------- 6. [pdf] wps：导出目录列不出来 -> 排障被指向 WPS（误导） ----------

def test_pdf_scan_dir_failure_reaches_disk_log(disk_log_capture, tmp_path):  # noqa: F811  # pytest 夹具：形参按名注入，与上面的夹具函数同名是有意的
    """``_scan_dir_for_new_pdf`` 的 ``os.listdir`` 失败 → 返回 None，上层报成
    「导出后未找到有效的 PDF」——把用户指向 WPS，而真因可能是目录压根列不出来。

    代表：wps 层「结论不可信却仍如实上报」的误导型静默。
    """
    mod = _load_module("monitor_tool.wps.wps_pdf")
    missing = str(tmp_path / "不存在的导出目录")

    assert mod._scan_dir_for_new_pdf(missing, 0.0) is None, "行为不变：失败即 None"
    assert disk_log_capture.has("! [pdf] 列举目录失败"), (
        "目录列不出来却零留痕 —— 排障会被引到 WPS 本身，而不是 Win32/文件系统侧")
    assert disk_log_capture.has("不存在的导出目录")
    assert disk_log_capture.has("FileNotFoundError")


# ---------- 7. [窗口] wps：顶层窗口枚举失败 = 看门狗作用域被静默缩小 ----------

def test_get_wps_pids_enum_failure_reaches_disk_log(disk_log_capture, monkeypatch):  # noqa: F811  # pytest 夹具：形参按名注入，与上面的夹具函数同名是有意的
    """``_get_wps_pids`` 里 ``EnumWindows`` 失败 ⇒ pids 只剩 COM 实例自己的 pid，
    外壳进程 wps.exe 承载的弹窗**全部漏收** —— 正是 K11 要根治的 app.Run 永久阻塞，
    且与「本次只匹配到一个 WPS 窗口」在返回值上不可区分。

    代表：wps 层**非限频**的整进程一次性枚举留痕（对照下面第 8/9 条的限频机制）。
    """
    mod = _load_module("monitor_tool.wps.wps_window")
    # 每进程只跑一次的升级自检与本用例无关，置位跳过（否则会打真机版本探测）
    monkeypatch.setattr(mod, "_UPGRADE_CHECK_DONE", True)
    monkeypatch.setattr(mod.win32gui, "EnumWindows", _boom(OSError("EnumWindows 探针故障")))

    pids, main_hwnd = mod._get_wps_pids(object(), [])
    assert pids == set() and main_hwnd is None, "行为不变：仍如实返回查到的部分"
    assert disk_log_capture.has("! [窗口] 枚举顶层窗口失败"), (
        "看门狗 PID 作用域被静默缩小却零留痕 —— 弹窗无人拦，app.Run 可能永久阻塞")
    assert disk_log_capture.has("看门狗 PID 作用域可能不完整")
    assert disk_log_capture.has("EnumWindows 探针故障")


# ---------- 8. [窗口] wps：限频留痕本身是值得钉住的行为 ----------

def test_warn_throttled_logs_once_per_window(disk_log_capture, monkeypatch):  # noqa: F811  # pytest 夹具：形参按名注入，与上面的夹具函数同名是有意的
    """看门狗每 0.1s 扫一遍全部顶层窗口 —— 不限频的话一次句柄批量失效就会刷出
    上千行，把真正的告警淹掉。故按 key 限频：**只落第一行**。

    限频既是性能手段，也是一条**用户可见语义**（"日志里只有一行"是设计，
    不是"日志坏了"），所以这里同时钉住两端：窗口内不重复、窗口过后必须复落。
    判别力：把 interval 改成 0（等于不限频）或去掉限频字典，本用例必红。
    """
    mod = _load_module("monitor_tool.wps.wps_window")
    # 隔离生产模块级限频表：本文件顺序无关的前提（否则残留时间戳会让第二次调用被吞）
    throttle = {}
    monkeypatch.setattr(mod, "_WARN_THROTTLE", throttle)
    monkeypatch.setattr(mod.win32gui, "EnumWindows", _boom(OSError("EnumWindows 限频探针")))
    needle = "! [窗口] EnumWindows 失败，本轮看门狗可能漏收 WPS 弹窗"

    for _ in range(5):
        assert mod._enum_top_windows({1}) == [], "行为不变：枚举失败返回空表"
    assert disk_log_capture.count(needle) == 1, (
        "限频窗口内落了 %d 行 —— 热路径不限频会把真告警淹掉"
        % disk_log_capture.count(needle))
    assert "enum_top" in throttle, "限频表未记录 key（限频逻辑本身没生效）"

    # 窗口过后必须**复落**：把时间戳推到远古，等价于「限频窗口已过」
    throttle["enum_top"] = 0.0
    mod._enum_top_windows({1})
    assert disk_log_capture.count(needle) == 2, (
        "限频窗口过后不再落盘 —— 该故障从此彻底静默，限频被写成了「只记一次」")


# ---------- 9. [pdf] wps：限频按 key，且跨模块互不牵连 ----------

def test_warn_throttled_keys_are_independent_across_modules(
        disk_log_capture, monkeypatch):  # noqa: F811  # pytest 夹具：形参按名注入，与上面的夹具函数同名是有意的
    """``wps_pdf`` 直接从 ``wps_window`` 导入 ``_warn_throttled``（跨模块共用同一张
    限频表）。导出对话框在 0.3~0.5s 的轮询里被反复枚举，看门狗也每 0.1s 扫一遍 ——
    两者都是热路径，**必须按 key 各限各的**：共用一个 key 会让其中一方彻底静默。

    判别力：把 key 写死成同一个字符串（或去掉 key 参数）本用例必红。
    """
    win = _load_module("monitor_tool.wps.wps_window")
    pdf = _load_module("monitor_tool.wps.wps_pdf")
    throttle = {}
    monkeypatch.setattr(win, "_WARN_THROTTLE", throttle)
    # ⚠ 不能假设两侧共用**同一个** win32gui 对象：tests/_win32_stub 会在
    # test_run_core_fake 里替换 wps_window.win32gui（惰性桩），此时
    # wps_pdf.win32gui 仍是真模块 —— 单进程跑时「从任一侧打桩等效」不成立
    # （2026-10-16 实测：该假设让本用例在全量单进程下判红、独立跑却绿）。
    # 故对**两侧各自的** win32gui 分别打桩，等价性由下面的断言显式表达。
    boom = _boom(OSError("EnumWindows 跨模块探针"))
    monkeypatch.setattr(pdf.win32gui, "EnumWindows", boom)
    if win.win32gui is not pdf.win32gui:
        monkeypatch.setattr(win.win32gui, "EnumWindows", boom)
    pdf_needle = "! [pdf] 按标题枚举顶层窗口失败"
    win_needle = "! [窗口] EnumWindows 失败，本轮看门狗可能漏收 WPS 弹窗"

    for _ in range(3):
        assert pdf._find_dialog_hwnd_by_title(("导出",), pid_set={1}, main_hwnd=0x99) is None
    assert disk_log_capture.count(pdf_needle) == 1, "pdf 侧限频未生效"
    assert set(throttle) == {"pdf_enum"}, "限频表混入了别的 key —— %r" % sorted(throttle)

    win._enum_top_windows({1})
    assert disk_log_capture.count(win_needle) == 1, (
        "另一个 key 被前一个 key 的限频牵连 —— 热路径告警被互相吞掉")
    assert set(throttle) == {"pdf_enum", "enum_top"}


# ---------- 10. [拖放] ui：拖放启用失败（自引入起从未生效的那类） ----------

def test_drop_target_failure_reaches_disk_log(disk_log_capture):  # noqa: F811  # pytest 夹具：形参按名注入，与上面的夹具函数同名是有意的
    """``_enable_drop_target`` 失败 ⇒ 该控件无拖放，用户却以为「拖进来就行」。

    修复前的形态是「try: print(...) except: pass」：print 在交付形态下不可达
    （两份 .spec 均 console=False），那条「留痕」实为空留痕，且外层又把 print
    自身的异常二次吞掉 ⇒ **双重静默**。代表 ui 层的「docstring 声称的能力
    与事实不符」（假成功家族）。
    """
    mod = _load_module("monitor_tool.ui.widgets")

    class _Widget:
        def winfo_id(self):
            raise OSError("控件没有窗口句柄（拖放探针）")

    dropped = []
    assert mod._enable_drop_target(_Widget(), dropped.append) is None, (
        "行为不变：失败留痕但不抛错（拖放不可用不影响主流程，路径框手选仍可用）")
    assert disk_log_capture.has("! [拖放] 文件拖放启用失败"), (
        "拖放启用失败零留痕 —— 用户只看到「拖了没反应」，无任何线索可查")
    assert disk_log_capture.has("该控件无拖放")


# ---------- 11~12. [外壳] web/desktop_shell.py：防护装不上 = 进程可能起不来 ----------

_SHELL_PATH = os.path.abspath(os.path.join(_HERE, "..", "web", "desktop_shell.py"))


def _restore_sys_modules(keys, saved):
    for k in keys:
        if saved[k] is not None:
            sys.modules[k] = saved[k]
        else:
            sys.modules.pop(k, None)


def _load_shell():
    """按 tests/test_shell_geometry.py 的既有做法隔离加载 ``web/desktop_shell.py``：
    模块级 ``from app import config`` 需要 flask，故 stub 掉 ``app`` / ``app.config``
    后用 importlib 按文件路径加载；调用方负责在 finally 里逐键还原 sys.modules
    （漏还原 = 同进程后续 import 拿到 stub，是本仓已实测过的交叉污染形态）。
    """
    keys = ("app", "app.config", "app.netguard")
    saved = {k: sys.modules.pop(k, None) for k in keys}
    app_mod = types.ModuleType("app")
    cfg = types.ModuleType("app.config")
    cfg.DATA_DIR = "."
    cfg.STATIC_DIR = "."
    app_mod.config = cfg
    app_mod.create_app = lambda *a, **k: None
    # 【2026-10-27 §125 轮】desktop_shell 新增 `from app.netguard import open_guarded`
    # （SSRF 出口收口）⇒ stub 同步补位等名模块（同 test_shell_geometry 的说明）。
    ng = types.ModuleType("app.netguard")
    ng.open_guarded = lambda *a, **k: None
    app_mod.netguard = ng
    sys.modules["app"] = app_mod
    sys.modules["app.config"] = cfg
    sys.modules["app.netguard"] = ng
    try:
        spec = importlib.util.spec_from_file_location("desktop_shell", _SHELL_PATH)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    except Exception:
        _restore_sys_modules(keys, saved)
        raise
    _restore_sys_modules(keys, saved)          # 还原时机：模块执行完即可，导出物已持有引用
    return mod


def test_stdio_guard_reconfigure_failure_reaches_disk_log(
        disk_log_capture, monkeypatch):  # noqa: F811  # pytest 夹具：形参按名注入，与上面的夹具函数同名是有意的
    """``_install_stdio_guard`` 的 ``stream.reconfigure(errors="replace")`` 失败。

    该防护的点名后果正是：控制台打印 ``⚠`` 这类 GBK 不可编码字符时抛
    UnicodeEncodeError → **整个进程起不来**。修复前是静默 ``pass``，即
    「防护声称在、实际不在」。且此处**不能**走 ``warn_visible``（它的第一句就是
    print，在防护失效的场景下恰恰会把崩溃引回来），故改走 ``_disk_log``。
    """
    mod = _load_shell()

    class _Unreconfigurable:
        def reconfigure(self, **_k):
            raise OSError("reconfigure 探针故障")

    monkeypatch.setattr(sys, "stdout", _Unreconfigurable())
    monkeypatch.setattr(sys, "stderr", _Unreconfigurable())

    mod._install_stdio_guard()

    assert disk_log_capture.count("的 GBK 编码防护未生效") == 2, (
        "stdout/stderr 两个流都应各落一行，实得 %d 行"
        % disk_log_capture.count("的 GBK 编码防护未生效"))
    assert disk_log_capture.has("[外壳] stdout")
    assert disk_log_capture.has("[外壳] stderr")


def test_stdio_guard_blackhole_failure_reaches_disk_log(
        disk_log_capture, monkeypatch):  # noqa: F811  # pytest 夹具：形参按名注入，与上面的夹具函数同名是有意的
    """同一函数的另一条 A 类分支：``sys.stdout is None``（console=False 形态）
    且 ``open(os.devnull)`` 也失败 → 黑洞流建不出来，后续 print 必抛异常。

    修复前同样静默；这是「窗口模式 + 防护双双失效」的最后一层兜底，
    一旦静默，用户看到的就只是「双击后什么都没发生」。
    """
    mod = _load_shell()
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)
    # 【2026-10-27 §125 轮】黑洞流改为 ``Path(os.devnull).open(...)``（路径收口的
    # 方法形式）⇒ 注入点相应改为 ``Path.open``（类级替换；monkeypatch 用例结束即还原，
    # 只影响本用例窗口内的打开动作）。
    monkeypatch.setattr(pathlib.Path, "open", _boom(OSError("devnull 打开失败探针")))

    mod._install_stdio_guard()

    assert disk_log_capture.count("为 None 且黑洞流创建失败") == 2, (
        "两个流都应各落一行，实得 %d 行"
        % disk_log_capture.count("为 None 且黑洞流创建失败"))
    assert disk_log_capture.has("[外壳] stdout")
    assert sys.stdout is None, "夹具前提：黑洞流确实没能建出来（否则本用例是恒真）"


# ---------------------------------------------------------------------------
# run_all_tests 的退出码契约垫片。
# ⚠ 删掉这段 = 门禁静默失效：`run_all_tests.run_one()` 以子进程跑本脚本并取退出码。
#
# 【2026-10-16 补】本套件此前**漏了这段垫片**：直接 `python tests/test_silent_except_logging.py`
# 什么都不做、退出码 0 ⇒ `run_all_tests` 把它记成 "rc=0" 通过 —— 一个在总入口里
# **跑零条用例的注册套件**（静默空转的假绿，与它自己要治的病同族）。
# 本次补上后本套件在总入口里真正执行。
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    import pytest

    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))
