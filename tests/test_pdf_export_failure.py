# -*- coding: utf-8 -*-
"""PDF 导出失败路径的**行为级**守卫（2026-10-23 · 测试者审查 F8）。

为什么补这一套
--------------
`wps_pdf.py` 的 dialog 导出是 COM 直出失败后的**唯一兜底**。这类"最后一道兜底"
的致命退化是：**对话框找不到 → 静默 return 一个路径 → 上层以为成功 → 用户拿到一份
不存在的 PDF，而界面显示"导出成功"**。

⚠ **此前这条安全属性是"靠自觉"的**：`tests/test_pdf_dialog_guard.py` 用 **ast 锚定
`raise RuntimeError(...)` 的消息文本**来守它 ⇒ 那是 **ADR-6 明令禁止**的形态
（"禁新增读源码文本做字面断言的守卫"；该文件建于 2026-10-06，**晚于** ADR-6 的
2026-09-26）⇒ 它守的是"源码里有没有那句话"，**不是**"运行起来会不会谎报成功"。

⇒ 本套件用**假 UIA / 假 COM 行为**覆盖同一条安全属性：
   把各接缝**打桩**成失败态 ⇒ 真跑 `export_pdf_via_wps_ui` ⇒ 断言它**抛异常**、
   **绝不返回路径**（谎报成功 = 返回一个并不存在的 PDF 路径）。

判别力：三条失败路径各自打桩 ⇒ 任一条被改成"return 路径"，本套件立刻判红。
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

PDF = "C:/tmp/out/日报表_20261023.pdf"


@pytest.fixture(autouse=True)
def _no_windows(monkeypatch):
    """把与 Win32 / WPS 有关的一切接缝换成**假实现**（纯 CPU、零副作用）。"""
    monkeypatch.setattr(wp, "_bring_to_front", lambda hwnd: None)
    monkeypatch.setattr(wp, "_ssleep", lambda s: None)
    monkeypatch.setattr(wp, "_disk_log", lambda s: None)
    monkeypatch.setattr(wp, "_dump_windows_snapshot", lambda **kw: None)
    monkeypatch.setattr(wp, "_dismiss_dialog_via_uia", lambda *a, **k: None)
    monkeypatch.setattr(wp, "_close_wps_export_dialogs", lambda: None)
    monkeypatch.setattr(wp, "_wait_pdf_stable", lambda *a, **k: None)
    monkeypatch.setattr(wp, "check_pdf_upgrade_warning", lambda: None)
    # 等待 PDF 生成的超时压到 ~0（否则失败分支要空转几十秒）
    monkeypatch.setattr(wp, "EXPORT_DONE_TIMEOUT", 0.05)


class _Wb:
    """假工作簿（只需要 Activate 计数）。"""

    def __init__(self) -> None:
        self.activations = 0

    def Activate(self):        # noqa: N802 - 对齐 COM 签名
        self.activations += 1


def test_missing_dialog_raises_instead_of_returning_path(monkeypatch):
    """**找不到「输出为PDF」对话框** ⇒ 必须抛异常（绝不返回路径）。"""
    monkeypatch.setattr(wp, "_open_export_dialog", lambda hwnd: None)
    monkeypatch.setattr(wp, "_wait_export_dialog", lambda timeout: None)
    with pytest.raises(RuntimeError) as ei:
        wp.export_pdf_via_wps_ui(object(), 123, None, PDF, _Wb())
    assert "未能打开/识别" in str(ei.value), str(ei.value)


def test_missing_export_button_raises_instead_of_returning_path(monkeypatch):
    """**定位不到「开始输出」按钮** ⇒ 必须抛异常（绝不返回路径）。"""
    monkeypatch.setattr(wp, "_open_export_dialog", lambda hwnd: None)
    monkeypatch.setattr(wp, "_wait_export_dialog", lambda timeout: 456)
    monkeypatch.setattr(wp, "_click_export_button_via_uia", lambda dlg, **kw: False)
    monkeypatch.setattr(wp, "_click_button_by_label", lambda hwnd, label: False)
    with pytest.raises(RuntimeError) as ei:
        wp.export_pdf_via_wps_ui(object(), 123, None, PDF, _Wb())
    assert "未能定位到" in str(ei.value), str(ei.value)


def test_no_valid_pdf_raises_instead_of_returning_path(monkeypatch):
    """**导出后没有有效 PDF** ⇒ 必须抛异常（绝不返回路径）。"""
    monkeypatch.setattr(wp, "_open_export_dialog", lambda hwnd: None)
    monkeypatch.setattr(wp, "_wait_export_dialog", lambda timeout: 456)
    monkeypatch.setattr(wp, "_click_export_button_via_uia", lambda dlg, **kw: True)
    monkeypatch.setattr(wp, "_is_valid_pdf", lambda p: False)
    monkeypatch.setattr(wp, "_find_new_pdf", lambda *a, **k: None)
    with pytest.raises(RuntimeError) as ei:
        wp.export_pdf_via_wps_ui(object(), 123, None, PDF, _Wb())
    assert "未在" in str(ei.value) and "PDF" in str(ei.value), str(ei.value)


def test_success_path_returns_the_path(monkeypatch):
    """成功路径 ⇒ 返回 PDF 路径（**反向对照**：上面三条不是"永远失败"）。"""
    monkeypatch.setattr(wp, "_open_export_dialog", lambda hwnd: None)
    monkeypatch.setattr(wp, "_wait_export_dialog", lambda timeout: 456)
    monkeypatch.setattr(wp, "_click_export_button_via_uia", lambda dlg, **kw: True)
    monkeypatch.setattr(wp, "_is_valid_pdf", lambda p: True)
    monkeypatch.setattr(wp, "_find_new_pdf", lambda *a, **k: None)
    got = wp.export_pdf_via_wps_ui(object(), 123, None, PDF, _Wb())
    assert got == PDF, got


def test_non_pdf_target_is_refused_before_anything(monkeypatch):
    """目标**不是 .pdf** ⇒ 导出前就拒绝（不许先删了用户文档再报错）。"""
    monkeypatch.setattr(wp, "_open_export_dialog", lambda hwnd: None)
    monkeypatch.setattr(wp, "_wait_export_dialog", lambda timeout: 456)
    with pytest.raises(Exception) as ei:
        wp.export_pdf_via_wps_ui(object(), 123, None, "C:/tmp/重要报告.docx", _Wb())
    assert "pdf" in str(ei.value).lower(), str(ei.value)


if __name__ == "__main__":  # pragma: no cover - 允许直接跑本文件
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))
