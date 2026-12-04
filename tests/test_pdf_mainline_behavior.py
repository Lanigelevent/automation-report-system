# -*- coding: utf-8 -*-
"""PDF 导出**主链路**的行为级守卫（2026-10-24 · 测试者审查 F8 · 评审报告 §八 唯一未清 P1）。

补的是什么缺口
----------------
`src/monitor_tool/wps/wps_pdf.py`（948 行）此前只有**失败分支**的行为覆盖
（`test_pdf_export_failure.py` 5 条）与若干**字面锚点**守卫（ADR-6 明令禁止的形态）。
⇒ **默认路径**（`run_core.pdf_exporter`：`pdf_mode != "dialog"` 即走 COM 直出）
**零行为覆盖**；dialog 路径的重试 / Win32 回退 / 「产物落在别处要搬移」/ 移动前重守卫 /
收尾三步也全无覆盖。

本套件把这两条主链路**跑起来**（假 COM / 假 UIA / 真文件），断言它们的**行为**：

* A 组 · COM 直出（6 条）—— 默认路径的成功/失败/留痕/删除旧件/导出前拒绝；
* B 组 · dialog 主流程的未覆盖分支（6 条）—— 重试 / Win32 回退 / 搬移 / 搬移前重守卫 /
  激活失败留痕 / 收尾三步；
* C 组 · 纯函数与作用域红线（7 条）—— ``_hwnd_in_scope`` 的跨应用红线 /
  ``_walk_find_button`` 的控件定位 / ``_wait_pdf_stable`` 的落盘时序。

判定口径（刻意如此）
--------------------
* **不替换** ``_is_valid_pdf`` 与 ``_guard_pdf_target`` 的实现 ⇒ 判据是
  **产物级**的（"落盘的东西是不是 PDF" / "这个目标该不该被删"），
  而**不是**"桩说它是"。要计数时用 **wrapper 计数**（保留真实语义）。
* **真文件驱动**：产物一律写成真 ``%PDF-`` 头文件 ⇒ 覆盖到的分支与真机同构。
* 全部用 ``tmp_path`` ⇒ 零副作用、不碰真实目录、不依赖 WPS。

判别力（铁律①：打坏必红）
-------------------------
逐条打坏点见 `docs/开发日志.md` §94 的变异实证表（M41–M45）：每条断言都有对应的
"改坏即红"落点 ⇒ 本套件不是摆设。
"""
from __future__ import annotations

import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_HERE = os.path.dirname(os.path.abspath(__file__))
for _p in (_ROOT, os.path.join(_ROOT, "src"), _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import pytest  # noqa: E402

from monitor_tool.wps import wps_pdf as wp  # noqa: E402

# 真 PDF 魔数前缀（``_is_valid_pdf`` / ``_guard_pdf_target`` 都按它判定）
PDF_HEAD = b"%PDF-1.7\n"


@pytest.fixture(autouse=True)
def _no_windows(monkeypatch):
    """把与 Win32 / WPS 有关的一切接缝换成**假实现**（纯 CPU、零副作用）。

    返回值是**落盘日志收集器**（``_disk_log`` 的实参列表）⇒ 断言"是否留痕"
    用它，而不是去读源码文本（ADR-6）。
    """
    logs: list[str] = []
    monkeypatch.setattr(wp, "_bring_to_front", lambda hwnd: None)
    monkeypatch.setattr(wp, "_ssleep", lambda s: None)
    monkeypatch.setattr(wp, "_disk_log", logs.append)
    monkeypatch.setattr(wp, "_dump_windows_snapshot", lambda **kw: None)
    monkeypatch.setattr(wp, "check_pdf_upgrade_warning", lambda: None)
    # ⚠ 弹窗清理/关闭**必须**打桩：不打桩就会真去探活 uiautomation（导入 + 加载
    # native DLL + 扫本机全部顶层控件树）⇒ 单条用例 10~18 秒；更糟的是它可能
    # 对着**用户自己**的窗口发回车 / WM_CLOSE（跨应用误操作）。
    # ⇒ 本套件对"收尾三步"的断言改为**计数**（见 B6），语义不丢、副作用归零。
    monkeypatch.setattr(wp, "_dismiss_dialog_via_uia", lambda *a, **k: None)
    monkeypatch.setattr(wp, "_close_wps_export_dialogs", lambda: 0)
    # UIA 探活一律置空 ⇒ 绝不触碰本机控件（需要真 UIA 的用例自己单独打桩）
    monkeypatch.setattr(wp, "_ensure_uia", lambda: None)
    # 等待 PDF 生成的超时压到 ~0（失败分支不许空转几十秒）
    monkeypatch.setattr(wp, "EXPORT_DONE_TIMEOUT", 0.05)
    return logs


class _Wb:
    """假工作簿（COM 直出用的最小替身）。

    ``ExportAsFixedFormat`` 必须**存在**：真实实现里它是 ``_safe_com_op`` 的**实参**
    （属性在调用前就被取出）⇒ 少了它，测试会在"取属性"这一步就崩，
    测不到导出逻辑本身。它被调用与否由 ``export_calls`` 记录。
    """

    def __init__(self) -> None:
        self.activations = 0
        self.export_calls = 0

    def Activate(self):        # noqa: N802 - 对齐 COM 签名
        self.activations += 1

    def ExportAsFixedFormat(self, *a, **k):   # noqa: N802 - 对齐 COM 签名
        self.export_calls += 1


class _BadActivateWb(_Wb):
    """``Activate`` 抛异常的工作簿（模拟"激活目标簿失败"）。"""

    def Activate(self):        # noqa: N802 - 对齐 COM 签名
        raise RuntimeError("激活失败")


class _AttrCountingWb:
    """**取属性即计数**的工作簿：用来证明"导出动作压根没发生"。

    为什么不用方法而用 property：真实实现是 ``_safe_com_op(wb_target.ExportAsFixedFormat, ...)``
    ⇒ **属性读取本身就是导出动作的第一步**。若守卫被改坏成"先导出后校验目标"，
    这里会在取属性时命中 ⇒ 计数 > 0 ⇒ 判红。
    """

    def __init__(self) -> None:
        self.activations = 0
        self.export_attr_hits = 0

    @property
    def ExportAsFixedFormat(self):     # noqa: N802 - 对齐 COM 签名
        self.export_attr_hits += 1

        def _never_called(*a, **k):    # pragma: no cover - 不该被调到
            raise AssertionError("导出动作不应被触发")
        return _never_called

    def Activate(self):        # noqa: N802 - 对齐 COM 签名
        self.activations += 1


class _FakeCtrl:
    """假 UIA 控件（只需 Name / IsOffscreen / GetChildren 三样）。"""

    def __init__(self, name, children=()):
        self.Name = name
        self.IsOffscreen = False
        self._children = list(children)

    def GetChildren(self):     # noqa: N802 - 对齐 UIA 签名
        return list(self._children)


def _write_pdf(path, payload=PDF_HEAD):
    """落一个真 PDF（``%PDF-`` 头 ⇒ 过 ``_is_valid_pdf`` / ``_guard_pdf_target``）。"""
    path.write_bytes(payload)
    return str(path)


# =============================================================================
# A 组 · COM 直出主流程（**默认路径** ⇒ 此前零行为覆盖）
# =============================================================================

def test_com_export_returns_path_and_waits_until_stable(tmp_path, monkeypatch, _no_windows):
    """A1 · 成功 ⇒ 返回 PDF 路径，且**等落盘稳定**后才交差。"""
    pdf = tmp_path / "日报表_20261024.pdf"
    calls = []

    def _fake_safe_com_op(fn, *args, **kwargs):
        calls.append((fn, args, kwargs))
        _write_pdf(pdf)          # 模拟 COM 直出真的落了盘

    monkeypatch.setattr(wp, "_safe_com_op", _fake_safe_com_op)
    stable_calls = []
    orig_stable = wp._wait_pdf_stable

    def _counting_stable(*a, **k):
        stable_calls.append(a)
        return orig_stable(*a, **k)

    monkeypatch.setattr(wp, "_wait_pdf_stable", _counting_stable)

    got = wp.export_pdf_via_com(object(), 123, None, str(pdf), _Wb())

    assert got == str(pdf), got
    assert len(calls) == 1, "COM 直出必须恰好调用一次导出动作"
    assert stable_calls, "导出完成后必须等 PDF 落盘稳定再返回"
    assert pdf.exists() and pdf.read_bytes() == PDF_HEAD


def test_com_export_failure_raises_and_never_returns_path(tmp_path, monkeypatch, _no_windows):
    """A2 · COM 调用抛错 ⇒ 抛 RuntimeError，**绝不返回路径**（谎报成功 = 最严重的错）。"""
    pdf = tmp_path / "日报表_20261024.pdf"

    def _boom(*a, **k):
        raise RuntimeError("COM 炸了")

    monkeypatch.setattr(wp, "_safe_com_op", _boom)

    with pytest.raises(RuntimeError) as ei:
        wp.export_pdf_via_com(object(), 123, None, str(pdf), _Wb())

    assert "COM 导出 PDF 失败" in str(ei.value), str(ei.value)
    assert not pdf.exists(), "失败时不得凭空造出 PDF"


def test_com_export_without_valid_product_raises(tmp_path, monkeypatch, _no_windows):
    """A3 · 导出动作跑完但**产物无效** ⇒ 抛错（消息含「未在」），绝不返回路径。"""
    pdf = tmp_path / "日报表_20261024.pdf"
    monkeypatch.setattr(wp, "_safe_com_op", lambda *a, **k: None)   # 调用成功但不落盘

    with pytest.raises(RuntimeError) as ei:
        wp.export_pdf_via_com(object(), 123, None, str(pdf), _Wb())

    assert "未在" in str(ei.value), str(ei.value)
    assert not pdf.exists()


def test_com_export_logs_when_activate_fails(tmp_path, monkeypatch, _no_windows):
    """A4 · ``Activate()`` 抛错 ⇒ **不抛**（继续导出）但**必须留痕**。

    安全属性：宁可继续也要留痕 —— 否则「导错簿却报成功」无从追查。
    """
    pdf = tmp_path / "日报表_20261024.pdf"
    monkeypatch.setattr(wp, "_safe_com_op", lambda fn, *a, **k: _write_pdf(pdf))

    got = wp.export_pdf_via_com(object(), 123, None, str(pdf), _BadActivateWb())

    assert got == str(pdf), got
    assert any("激活目标工作簿失败" in s for s in _no_windows), \
        "激活失败必须落盘留痕，否则「导错簿却报成功」无从追查"


def test_com_export_refuses_non_pdf_target_before_any_export(tmp_path, monkeypatch, _no_windows):
    """A5 · 目标**不是 .pdf** ⇒ 在**任何导出动作之前**被拒，且用户文件**不被删**。"""
    target = tmp_path / "重要报告.docx"
    target.write_bytes(b"IMPORTANT-USER-DATA")
    wb = _AttrCountingWb()
    safe_calls = []
    monkeypatch.setattr(wp, "_safe_com_op", lambda *a, **k: safe_calls.append(a))

    with pytest.raises(RuntimeError) as ei:
        wp.export_pdf_via_com(object(), 123, None, str(target), wb)

    assert "pdf" in str(ei.value).lower(), str(ei.value)
    assert wb.export_attr_hits == 0, "导出动作连属性都不该取"
    assert safe_calls == [], "导出动作一次都不该发生"
    assert wb.activations == 0, "连激活都不该发生（应当先校验目标）"
    assert target.exists() and target.read_bytes() == b"IMPORTANT-USER-DATA", \
        "用户文件绝不能被删"


def test_com_export_replaces_old_pdf(tmp_path, monkeypatch, _no_windows):
    """A6 · 旧 PDF 已存在 ⇒ **先删旧再导出** ⇒ 成品是**新**内容。

    两条断言缺一不可：
    ① 「导出动作发生的那一刻，旧文件**已经不在**」⇒ 抓"忘了删旧"（旧壳会被
       当成新产物，把上一次失败的残壳当成成功）；
    ② 成品内容 == 新内容 ⇒ 抓"导出动作压根没发生"。
    """
    pdf = tmp_path / "日报表_20261024.pdf"
    _write_pdf(pdf, b"%PDF-OLD-CONTENT")
    existed_at_export = []

    def _export_new(fn, *a, **k):
        existed_at_export.append(pdf.exists())
        _write_pdf(pdf, b"%PDF-NEW-CONTENT")

    monkeypatch.setattr(wp, "_safe_com_op", _export_new)

    got = wp.export_pdf_via_com(object(), 123, None, str(pdf), _Wb())

    assert got == str(pdf), got
    assert existed_at_export == [False], "导出前必须先删掉旧 PDF（否则旧壳会被当成新产物）"
    assert pdf.read_bytes() == b"%PDF-NEW-CONTENT", "旧 PDF 内容必须被替换掉"


# =============================================================================
# B 组 · dialog 主流程的未覆盖分支
# =============================================================================

def test_dialog_retries_once_when_dialog_not_found(tmp_path, monkeypatch, _no_windows):
    """B1 · 首次打不开对话框 ⇒ **重试一次**（而不是直接放弃）。"""
    pdf = tmp_path / "日报表_20261024.pdf"
    opens = []
    waits = []

    def _open(hwnd):
        opens.append(hwnd)

    def _wait(timeout):
        waits.append(timeout)
        return None if len(waits) == 1 else 456      # 第二次才找到对话框

    def _click(dlg, **kw):
        _write_pdf(pdf)
        return True

    monkeypatch.setattr(wp, "_open_export_dialog", _open)
    monkeypatch.setattr(wp, "_wait_export_dialog", _wait)
    monkeypatch.setattr(wp, "_click_export_button_via_uia", _click)

    got = wp.export_pdf_via_wps_ui(object(), 123, None, str(pdf), _Wb())

    assert got == str(pdf), got
    assert len(opens) == 2, "首次失败必须重试一次（且不得无限重试）"
    assert len(waits) == 2, "每次尝试都必须真的等一次对话框"


def test_dialog_falls_back_to_win32_when_uia_click_fails(tmp_path, monkeypatch, _no_windows):
    """B2 · UIA 点不到按钮 ⇒ **Win32 文本回退**接管 ⇒ 仍能导出并返回路径。"""
    pdf = tmp_path / "日报表_20261024.pdf"
    dlg = 456                       # int 形态 = Win32 路径（UIA 控件是对象）
    labels = []

    def _by_label(hwnd, label):
        labels.append((hwnd, label))
        if label == wp.GENERATE_BUTTON_NAMES[0]:
            _write_pdf(pdf)
            return True
        return False

    monkeypatch.setattr(wp, "_open_export_dialog", lambda hwnd: None)
    monkeypatch.setattr(wp, "_wait_export_dialog", lambda timeout: dlg)
    monkeypatch.setattr(wp, "_click_export_button_via_uia", lambda d, **kw: False)
    monkeypatch.setattr(wp, "_click_button_by_label", _by_label)

    got = wp.export_pdf_via_wps_ui(object(), 123, None, str(pdf), _Wb())

    assert got == str(pdf), got
    assert labels, "UIA 失败后必须走 Win32 文本回退"
    assert labels[0][0] == dlg, "回退必须针对同一个对话框"


def test_dialog_raises_after_retry_when_dialog_never_appears(tmp_path, monkeypatch, _no_windows):
    """B7 · **两次**都打不开对话框 ⇒ 抛错（绝不返回路径）。

    与 B1 配套：B1 钉"要重试一次"，本条钉"重试后仍失败必须抛错" ⇒ 合起来保证
    「重试」不会退化成「静默放弃」（放弃 = 上层以为成功 = 用户拿到不存在的 PDF）。
    """
    pdf = tmp_path / "日报表_20261024.pdf"
    opens = []
    monkeypatch.setattr(wp, "_open_export_dialog", lambda hwnd: opens.append(hwnd))
    monkeypatch.setattr(wp, "_wait_export_dialog", lambda timeout: None)

    with pytest.raises(RuntimeError) as ei:
        wp.export_pdf_via_wps_ui(object(), 123, None, str(pdf), _Wb())

    assert "未能打开/识别" in str(ei.value), str(ei.value)
    assert len(opens) == 2, "必须重试一次（且不得无限重试）"
    assert not pdf.exists(), "失败时不得返回/造出 PDF"


def test_dialog_moves_pdf_landed_elsewhere(tmp_path, monkeypatch, _no_windows):
    """B3 · 产物落在**别处** ⇒ 被**搬移到**目标路径（源消失、目标内容一致）。

    这是真实事故形态（WPS 偶尔写到别的目录）⇒ 搬移逻辑此前零覆盖。
    """
    pdf = tmp_path / "日报表_20261024.pdf"
    other = tmp_path / "别处生成的.pdf"
    _write_pdf(other, b"%PDF-1.7 elsewhere")

    monkeypatch.setattr(wp, "_open_export_dialog", lambda hwnd: None)
    monkeypatch.setattr(wp, "_wait_export_dialog", lambda timeout: 456)
    monkeypatch.setattr(wp, "_click_export_button_via_uia", lambda d, **kw: True)
    monkeypatch.setattr(wp, "_find_new_pdf", lambda *a, **k: str(other))

    got = wp.export_pdf_via_wps_ui(object(), 123, None, str(pdf), _Wb())

    assert got == str(pdf), got
    assert pdf.exists() and pdf.read_bytes() == b"%PDF-1.7 elsewhere", "产物必须落到目标路径"
    assert not other.exists(), "源文件必须被搬走（不是复制）"


def test_dialog_reguards_target_before_moving(tmp_path, monkeypatch, _no_windows):
    """B4 · 搬移**之前**必须**重新守卫**目标（入口一次 + 搬移前一次 = 2 次）。

    守卫语义**不替换**（用 wrapper 计数，保留真实校验）⇒ 计数变化即行为变化。
    """
    pdf = tmp_path / "日报表_20261024.pdf"
    other = tmp_path / "别处生成的.pdf"
    _write_pdf(other, b"%PDF-1.7 elsewhere")
    orig_guard = wp._guard_pdf_target
    guard_calls = []

    def _counting_guard(p):
        guard_calls.append(p)
        return orig_guard(p)

    monkeypatch.setattr(wp, "_open_export_dialog", lambda hwnd: None)
    monkeypatch.setattr(wp, "_wait_export_dialog", lambda timeout: 456)
    monkeypatch.setattr(wp, "_click_export_button_via_uia", lambda d, **kw: True)
    monkeypatch.setattr(wp, "_find_new_pdf", lambda *a, **k: str(other))
    monkeypatch.setattr(wp, "_guard_pdf_target", _counting_guard)

    wp.export_pdf_via_wps_ui(object(), 123, None, str(pdf), _Wb())

    assert len(guard_calls) == 2, \
        "守卫必须跑两次：入口一次 + 覆盖落点前一次（少一次 = 搬移路径无防护）"


def test_dialog_logs_when_activate_fails(tmp_path, monkeypatch, _no_windows):
    """B5 · dialog 路径 ``Activate()`` 抛错 ⇒ 同样**留痕不抛**。"""
    pdf = tmp_path / "日报表_20261024.pdf"

    def _click(dlg, **kw):
        _write_pdf(pdf)
        return True

    monkeypatch.setattr(wp, "_open_export_dialog", lambda hwnd: None)
    monkeypatch.setattr(wp, "_wait_export_dialog", lambda timeout: 456)
    monkeypatch.setattr(wp, "_click_export_button_via_uia", _click)

    got = wp.export_pdf_via_wps_ui(object(), 123, None, str(pdf), _BadActivateWb())

    assert got == str(pdf), got
    assert any("激活目标工作簿失败" in s for s in _no_windows), \
        "激活失败必须落盘留痕（两条导出路径同款）"


def test_dialog_wind_down_steps_all_run(tmp_path, monkeypatch, _no_windows):
    """B6 · 收尾三步都被调用：等落盘稳定 / 关残留导出对话框 / 清完成态弹窗。

    漏掉任一步 ⇒ 导出成功后 WPS 弹窗残留 ⇒ 后续 Save/Close 被 COM 拒绝。
    """
    pdf = tmp_path / "日报表_20261024.pdf"
    calls = {"stable": 0, "close": 0, "dismiss": 0}
    orig_stable = wp._wait_pdf_stable

    def _stable(*a, **k):
        calls["stable"] += 1
        return orig_stable(*a, **k)

    def _close():
        calls["close"] += 1
        return 0

    def _dismiss(*a, **k):
        calls["dismiss"] += 1
        return True

    def _click(dlg, **kw):
        _write_pdf(pdf)
        return True

    monkeypatch.setattr(wp, "_open_export_dialog", lambda hwnd: None)
    monkeypatch.setattr(wp, "_wait_export_dialog", lambda timeout: 456)
    monkeypatch.setattr(wp, "_click_export_button_via_uia", _click)
    monkeypatch.setattr(wp, "_wait_pdf_stable", _stable)
    monkeypatch.setattr(wp, "_close_wps_export_dialogs", _close)
    monkeypatch.setattr(wp, "_dismiss_dialog_via_uia", _dismiss)

    got = wp.export_pdf_via_wps_ui(object(), 123, None, str(pdf), _Wb())

    assert got == str(pdf), got
    assert calls["stable"] >= 1, "收尾必须等 PDF 落盘稳定"
    assert calls["close"] >= 1, "收尾必须主动关闭残留的导出对话框"
    assert calls["dismiss"] >= 2, "完成态弹窗要在轮询里清一次、收尾再清一次"


# =============================================================================
# C 组 · 纯函数与作用域红线
# =============================================================================

def test_hwnd_in_scope_rejects_foreign_process_window(monkeypatch):
    """C1 · 窗口 pid **不在**本次会话的 WPS 进程集合内 ⇒ 不得操作（跨应用误操作红线）。

    「只按标题命中就点确定」会误关用户自己的窗口（如标题含「支付成功」）⇒ 本红线
    本身就是 P0 级安全属性，此前**零测试**。
    """
    monkeypatch.setattr(wp, "_hwnd_pid", lambda hwnd: 4242)
    assert wp._hwnd_in_scope(1, {111, 222}, None) is False


def test_hwnd_in_scope_accepts_own_process_window(monkeypatch):
    """C2 · 窗口 pid **在**进程集合内 ⇒ 允许操作。"""
    monkeypatch.setattr(wp, "_hwnd_pid", lambda hwnd: 222)
    assert wp._hwnd_in_scope(1, {111, 222}, None) is True


def test_hwnd_in_scope_without_scope_keeps_legacy_behavior(monkeypatch):
    """C3 · 未给出作用域（降级路径）⇒ 保持原行为（不因此收窄而漏收真正的导出对话框）。

    这条**不是**在给红线开后门，而是把「降级路径必须保持宽松」这条契约钉住 ——
    改窄了会让导出对话框反而找不到（历史缺陷：范围收紧导致弹窗残留）。
    """
    monkeypatch.setattr(wp, "_hwnd_pid", lambda hwnd: 4242)
    assert wp._hwnd_in_scope(1, None, None) is True


def test_walk_find_button_locates_named_button(monkeypatch):
    """C4 · 假 UIA 树里按名字命中 ⇒ 返回该控件（Qt 自绘按钮的定位逻辑）。"""
    monkeypatch.setattr(wp, "_ensure_uia", lambda: object())
    target = _FakeCtrl("确认输出")
    root = _FakeCtrl("根面板", [_FakeCtrl("中间层", [target])])

    got = wp._walk_find_button(root, wp.GENERATE_BUTTON_NAMES)

    assert got is target, "必须命中树里的那个按钮控件"


def test_walk_find_button_ignores_unrelated_names(monkeypatch):
    """C5 · 名字既不在名单、又**不以「输出」结尾** ⇒ 不命中（返回 None）。

    「以『输出』结尾且长度不超上限」是 WPS 改版时的兜底规则（ADR-4 外置的 profile），
    但它**不能**放宽成"名字沾点边就算"。
    """
    monkeypatch.setattr(wp, "_ensure_uia", lambda: object())
    root = _FakeCtrl("根面板", [_FakeCtrl("取消")])

    assert wp._walk_find_button(root, wp.GENERATE_BUTTON_NAMES) is None


def test_wait_pdf_stable_returns_as_soon_as_size_stops_changing(tmp_path, monkeypatch):
    """C6 · 文件大小连续稳定 ⇒ 立即返回 True（**不等超时**），且稳定前不算数。

    落盘时序错了（未等稳定就 Save）⇒ WPS 侧保存到半截 PDF ⇒ 用户拿到坏文件。
    """
    target = tmp_path / "日报表_20261024.pdf"
    _write_pdf(target)
    real_getsize = os.path.getsize
    sizes = iter([10, 20, 30, 30, 30])
    hits = []

    def _fake_getsize(p):
        if os.path.abspath(str(p)) == os.path.abspath(str(target)):
            hits.append(True)
            return next(sizes, 30)
        return real_getsize(p)

    monkeypatch.setattr(wp.os.path, "getsize", _fake_getsize)

    assert wp._wait_pdf_stable(str(target), timeout=5.0) is True
    # §300 C3 起是 6 次（原为 5 次）：连续两次同大小后**再过一次有效性判据**
    # （_is_valid_pdf 内部也会读一次 getsize）⇒ 多 1 次是预期行为，不是空转超时。
    # 仍然远小于 5s/0.15s≈33 次，故「及时返回、不等超时」这条性质依旧被钉住。
    assert len(hits) == 6, "连续两次同大小 + 一次有效性复核即可返回（不必空转到超时）"


# =============================================================================
# D 组 · §300 C3：稳定判据与轮询步长（默认关，真机 A/B 时逐条打开）
# =============================================================================

def test_pdf_stable_timeout_is_false_even_when_file_exists(tmp_path):
    """🔴 超时不得读成"通过"：原实现 return os.path.exists(path) 会把没验完当稳定。"""
    p = tmp_path / "x.pdf"
    _write_pdf(p)
    assert wp._wait_pdf_stable(str(p), timeout=0) is False


def test_pdf_stable_rejects_invalid_file_even_if_size_is_stable(tmp_path):
    """大小连续相同 ≠ 有效 PDF：稳定判据必须再过一次 _is_valid_pdf。"""
    p = tmp_path / "x.bin"
    p.write_bytes(b"NOT-A-PDF")
    assert wp._wait_pdf_stable(str(p), timeout=2) is False


def _c3_export(tmp_path, monkeypatch, opts: str, steps: list):
    """跑一次 COM 直出，把轮询步长记进 steps（首轮判据故意先假后真）。"""
    pdf = tmp_path / ("out_%s.pdf" % (opts or "off"))
    monkeypatch.setenv("MONITOR_PERF_OPTS", opts)
    monkeypatch.setattr(wp, "_safe_com_op", lambda *a, **k: _write_pdf(pdf))
    monkeypatch.setattr(wp, "_ssleep", lambda s: steps.append(s))
    monkeypatch.setattr(wp, "_wait_pdf_stable", lambda *a, **k: True)
    seq = [False, True]
    monkeypatch.setattr(wp, "_is_valid_pdf", lambda p: seq.pop(0) if seq else True)
    got = wp.export_pdf_via_com(object(), 123, None, str(pdf), _Wb())
    return got


def test_c3_poll_step_tightens_only_when_switch_is_on(tmp_path, monkeypatch, _no_windows):
    """开关关 ⇒ 仍是 0.3s；开 ⇒ 0.1s。生产缺省逐字不变。"""
    off_steps: list = []
    on_steps: list = []
    assert _c3_export(tmp_path, monkeypatch, "", off_steps).endswith(".pdf")
    assert _c3_export(tmp_path, monkeypatch, "c3", on_steps).endswith(".pdf")
    assert off_steps == [0.3], off_steps
    assert on_steps == [0.1], on_steps


if __name__ == "__main__":  # pragma: no cover - 允许直接跑本文件
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))
