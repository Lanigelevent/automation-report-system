# -*- coding: utf-8 -*-
"""WPS PDF 导出对话框识别/文件校验/等待收尾（自 wps_pdf.py 抽出）"""
from __future__ import annotations

import contextlib
import os
import re
import time

from monitor_tool.utils.applog import app_logger


def _wp():
    """惰性取 wps_pdf 模块（ADR-3-lazy：测试按模块属性 patch，需动态解析）。"""
    from monitor_tool.wps import wps_pdf  # ADR-3-lazy: 测试 patch 面在 wps_pdf 命名空间
    return wps_pdf


def _dismiss_dialog_via_uia(keywords, main_hwnd=None, pid_set=None):
    """关闭标题命中 keywords 的对话框（点击其 确定/完成/关闭 按钮）。UIA 优先，Win32 兜底。

    ``main_hwnd`` / ``pid_set``：把操作限定在本次会话的 WPS 进程内。
    【2026-09-05 P0 根治】必需——keywords 往往是「完成/成功/done/success」这类通用词，
    不做进程归属校验会把用户正在操作的**其它应用**窗口当成 WPS 弹窗关掉。
    调用方（``wps_com._safe_com_op`` / ``wps_pdf`` 导出收尾）本就持有这两个值，直接透传即可。
    """
    auto = _wp()._ensure_uia()
    button_names = ["确定", "完成", "关闭", "是", "OK"]
    if auto is not None:
        auto.SetGlobalSearchTimeout(1)
        try:
            tops = auto.GetRootControl().GetChildren()
        except Exception:
            tops = []
        for w in tops:
            # B 类：单个顶层控件读取失败 → 跳过它，其余顶层窗口继续扫（下方还有
            # Win32 兜底路径），结论仍由最终的 return True/False 如实给出。
            name, ctype = "", None
            with contextlib.suppress(Exception):
                name = (w.Name or "")
                ctype = w.ControlType
            if ctype != auto.ControlType.WindowControl:
                continue
            if not any(k in name for k in keywords):
                continue
            # 【P0】UIA 顶层扫描同样必须先过作用域闸门，再点击
            wh = 0
            with contextlib.suppress(Exception):
                wh = int(getattr(w, "NativeWindowHandle", 0) or 0)
            if not _wp()._hwnd_in_scope(wh, pid_set, main_hwnd):
                app_logger.info(f"[UIA] 跳过非本次会话窗口（防跨应用误操作）：{name}")
                continue
            b = _wp()._walk_find_button(w, button_names)
            if b is not None:
                _wp()._try_click(b, auto)
                app_logger.info(f"UIA 已关闭对话框：{name}")
                return True
    hwnd = _wp()._find_dialog_hwnd_by_title(keywords, pid_set=pid_set, main_hwnd=main_hwnd)
    if hwnd is not None:
        ctrl = auto.ControlFromHandle(hwnd) if auto is not None else None
        if ctrl is not None:
            b = _wp()._walk_find_button(ctrl, button_names)
            if b is not None:
                _wp()._try_click(b, auto)
                app_logger.info(f"UIA（Win32 兜底）已关闭对话框 hwnd=0x{hwnd:08X}")
                return True
        # A 类：已按标题确认存在「完成/成功」类模态框，却连发一次回车都做不到
        # ⇒ 对话框**留在屏幕上**。两个调用方（export_pdf_via_wps_ui 收尾、
        # wps_com._safe_com_op 重试）都**忽略本函数的返回值**，所以静默 return False
        # 等于「用户以为弹窗已清，实际残留」——后续 Save/Close 被 RPC_E_CALL_REJECTED
        # 拒绝，正是 wps_com 重试链要治的故障。必须落盘。
        try:
            _wp()._bring_to_front(hwnd)
            _wp()._ssleep(0.1)
            _wp().win32api.keybd_event(0x0D, 0, 0, 0)
            _wp()._ssleep(0.05)
            _wp().win32api.keybd_event(0x0D, 0, _wp().win32con.KEYEVENTF_KEYUP, 0)
            app_logger.info(f"键盘（Enter）已关闭对话框 hwnd=0x{hwnd:08X}")
            return True
        except Exception as exc:
            _wp()._disk_log(f"! [pdf] 回车兜底关闭对话框失败（弹窗将残留，后续 COM 调用可能被拒）："
                      f"hwnd=0x{hwnd:08X} title={keywords} {exc!r}\n")
    return False


def _is_export_dialog(hwnd):
    try:
        title = _wp().win32gui.GetWindowText(hwnd)
    except Exception:
        return False
    return any(k in title.lower() for k in _wp().EXPORT_DIALOG_TITLES)


def _open_export_dialog(main_hwnd):
    """通过键盘 Alt+F 打开“文件”菜单，再按 F 触发“输出为PDF”（已验证可用）。"""
    _wp()._bring_to_front(main_hwnd)
    _wp()._ssleep(0.4)
    VK_MENU = 0x12  # Alt
    VK_F = 0x46     # F
    _wp().win32api.keybd_event(VK_MENU, 0, 0, 0)
    _wp()._ssleep(0.1)
    _wp().win32api.keybd_event(VK_F, 0, 0, 0)
    _wp()._ssleep(0.05)
    _wp().win32api.keybd_event(VK_F, 0, _wp().win32con.KEYEVENTF_KEYUP, 0)
    _wp()._ssleep(0.1)
    _wp().win32api.keybd_event(VK_MENU, 0, _wp().win32con.KEYEVENTF_KEYUP, 0)
    _wp()._ssleep(0.5)
    _wp().win32api.keybd_event(VK_F, 0, 0, 0)
    _wp()._ssleep(0.05)
    _wp().win32api.keybd_event(VK_F, 0, _wp().win32con.KEYEVENTF_KEYUP, 0)
    _wp()._ssleep(1.0)


def _wait_export_dialog(timeout):
    """等待并定位 WPS 导出对话框（UIA 控件或 Win32 hwnd）。超时返回 None。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        dlg = _wp()._find_wps_export_dlg_uia()
        if dlg is not None:
            return dlg
        _wp()._ssleep(0.3)
    return None


def _click_button_by_label(hwnd, label):
    """Win32 回退：在对话框内按文字查找并点击按钮（EnumChildWindows + 文本匹配）。"""
    found = []
    def enum_cb(h, _):
        # B 类：单个子控件读取失败（对话框正在关闭）→ 跳过该控件。
        t = cls = None
        with contextlib.suppress(Exception):
            t = _wp().win32gui.GetWindowText(h)
            cls = _wp().win32gui.GetClassName(h)
        if cls == "Button" and label in (t or ""):
            found.append(h)
        return True
    # B 类：枚举失败 → found 为空 → 返回 False，调用方 export_pdf_via_wps_ui 会
    # 继续试下一个按钮名，全试完则抛「未能定位到开始输出按钮」—— 主结果诚实上报。
    with contextlib.suppress(Exception):
        _wp().win32gui.EnumChildWindows(hwnd, enum_cb, None)
    if not found:
        return False
    _wp()._click_control(found[0])
    return True


def _is_valid_pdf(path):
    """校验文件是合法 PDF：以 b'%PDF-' 开头且大小 > 0。"""
    if not path or not os.path.exists(path):
        return False
    try:
        if os.path.getsize(path) < 5:
            return False
        with open(path, "rb") as f:
            head = f.read(5)
        return head.startswith(b"%PDF-")
    except Exception:
        return False


def _guard_pdf_target(pdf_path):
    """导出前校验目标路径**确实是个 PDF**，否则拒绝删除（2026-09-02 全检 P1-6）。

    原实现无条件 `os.remove(pdf_path)`，而 pdf_path 可以来自文件对话框——
    用户一旦误选 `重要报告.docx`/`汇总表.xlsm`，导出第一步就把该文件**直接删掉**，
    且删除发生在任何导出动作之前，事后无法恢复。

    两道校验（缺一不可）：
      1. 扩展名必须是 `.pdf`——拦住绝大多数误选；
      2. 已存在时文件头必须是 `%PDF-`——拦住「改了扩展名冒充 PDF」的用户文档
         （扩展名可改，魔数改不了；`.pdf` 后缀的 xlsx 同样不该被删）。

    宁可报错中止，也绝不删除一个无法证明是 PDF 的文件。
    """
    if not pdf_path:
        raise RuntimeError("PDF 目标路径为空，无法导出。")
    if not str(pdf_path).lower().endswith(".pdf"):
        raise RuntimeError(
            f"PDF 目标路径扩展名不是 .pdf，已中止（拒绝删除未知类型文件）：{pdf_path}\n"
            "请在保存对话框中选择/输入以 .pdf 结尾的文件名。")
    if not os.path.exists(pdf_path):
        return
    try:
        if os.path.getsize(pdf_path) == 0:
            return          # 空文件：上一次导出失败留下的残壳，可安全覆盖
        with open(pdf_path, "rb") as f:
            head = f.read(5)
    except Exception as e:
        raise RuntimeError(f"无法读取已存在的 PDF 目标文件（已中止，未删除）：{pdf_path} -> {e}")
    if not head.startswith(b"%PDF-"):
        raise RuntimeError(
            f"目标路径已存在一个不是 PDF 的文件，已中止（未删除）：{pdf_path}\n"
            f"该文件头部为 {head!r}，不是 %PDF-。请换一个文件名再导出。")


def _pdf_name_related(candidate_name: str, target_name: str) -> bool:
    """判定候选 PDF 文件名是否与目标名实质相关（防误移用户无关 PDF）。

    【2026-08-30 加固】原实现只要在时间窗口内 mtime 更新的 ``.pdf`` 就被 move 到目标
    路径。若目标 PDF 未及时生成、而桌面/下载目录恰好出现任何新 PDF（用户下载、其它
    导出、他人共享），会被**移动**（源文件消失）到目标名 -> 用户文件丢失且难以察觉。
    缓解：跨目录候选必须与目标名实质相关——去掉扩展名与常见日期后缀后，双方相等或
    一方包含另一方才采纳。不相关的一律跳过（宁可报导出失败，不可误移）。
    """
    def _poll_export_done(n):
        s = os.path.splitext(os.path.basename(n))[0]
        # 去掉常见日期后缀：_YYYY.MM.DD / _YYYY-MM-DD / YYYYMMDD
        s = re.sub(r"[_\-\s]?\d{4}[.\-]?\d{2}[.\-]?\d{2}$", "", s)
        return s.strip().lower()
    a, b = _poll_export_done(candidate_name), _poll_export_done(target_name)
    if not a or not b:
        return False
    return a == b or a in b or b in a


def _scan_dir_for_new_pdf(directory, start_time, must_match=None):
    """在单个目录内找 start_time 之后最新且非空的 PDF；must_match 非空时要求文件名相关。"""
    newest, newest_time = None, start_time
    # A 类：os.listdir 失败（目录不存在/无权限/路径含非法字符）→ 返回 None，
    # 上层会把结论报成「导出后未在 <路径> 找到有效的 PDF 文件」，把用户指向 WPS
    # 本身，而真实原因可能是目标目录压根列不出来。必须落盘以免误导排障方向。
    try:
        names = os.listdir(directory)
    except Exception as exc:
        _wp()._disk_log(f"! [pdf] 列举目录失败（此处找不到新 PDF 的结论不可信，"
                  f"请检查目标目录是否存在/可读）：{directory} {exc!r}\n")
        return None
    for f in names:
        if not f.lower().endswith(".pdf"):
            continue
        if must_match and not _wp()._pdf_name_related(f, must_match):
            continue
        p = os.path.join(directory, f)
        # B 类：单个文件的 stat 失败（正被写/已被移走）→ 跳过该文件，
        # 其余候选照常参与比对；最终结果仍由上层如实判定。
        with contextlib.suppress(OSError):
            mtime = os.path.getmtime(p)
            if mtime > newest_time and os.path.getsize(p) > 0:
                newest_time, newest = mtime, p
    return newest


def _find_new_pdf(start_time, pdf_path):
    """查找 start_time 之后最新的 PDF（分阶段、按目录收紧）。

    阶段1：**仅在 pdf_path 所在目录**查找——这是 WPS 的正常导出位置，绝大多数命中，
    且不施加文件名限制（保持既有行为）。
    阶段2：桌面 / 文档 / 下载等宽泛目录——**必须**与目标文件名实质相关才采纳，
    否则这些目录里任何新 PDF 都会被误 move 到目标名。
    两阶段都落空时返回 None（上层报导出失败），也绝不误移无关文件。
    """
    target_dir = os.path.dirname(os.path.abspath(pdf_path))
    target_name = os.path.basename(pdf_path)
    # 阶段1：目标目录（精确、安全）
    found = _wp()._scan_dir_for_new_pdf(target_dir, start_time, None)
    if found and _wp()._is_valid_pdf(found):
        return found
    # 阶段2：宽泛目录（必须文件名相关）
    broad = [os.path.expanduser("~/Desktop"),
             os.path.expanduser("~/Documents"),
             os.path.expanduser("~/Downloads")]
    for directory in broad:
        if not directory or not os.path.isdir(directory):
            continue
        if os.path.abspath(directory) == target_dir:
            continue  # 已在阶段1 处理
        found = _wp()._scan_dir_for_new_pdf(directory, start_time, target_name)
        if found and _wp()._is_valid_pdf(found):
            return found
    return None


def _wait_pdf_stable(path, timeout=6):
    """等待 PDF 文件大小连续稳定，避免 Save 时文件仍在写入。"""
    last, stable = -1, 0
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            sz = os.path.getsize(path) if os.path.exists(path) else -1
        except Exception:
            sz = -1
        if sz >= 0 and sz == last:
            stable += 1
            if stable >= 2:
                # 稳定 ≠ 有效。大小不再变也可能是写了一半就卡住的坏文件，
                # 必须再过一次有效性判据（头部 %PDF / 尾部 %%EOF 由 _wp()._is_valid_pdf 管）。
                return _wp()._is_valid_pdf(path)
        else:
            stable, last = 0, sz
        _wp()._ssleep(0.15)
    # 🔴 原实现 return os.path.exists(path) —— 超时后「只要文件在」就报稳定，
    # 等于把「没确认写完」读成「通过了」。超时就是没验成 ⇒ 必须 False。
    return False


def _close_wps_export_dialogs():
    """导出完成后主动关闭仍可能残留的「输出为PDF/完成」类弹窗（含复用同一窗口的完成态）。"""
    keywords = list(_wp().EXPORT_DIALOG_TITLES) + list(_wp().COMPLETION_DIALOG_TITLES)
    seen = set()
    for _ in range(3):
        hwnd = _wp()._find_dialog_hwnd_by_title(keywords)
        if hwnd is None or hwnd in seen:
            break
        seen.add(hwnd)
        try:
            _wp().win32gui.PostMessage(hwnd, _wp().win32con.WM_CLOSE, 0, 0)
        except Exception as exc:
            # 2026-10-15（S14 留痕）：原先 except pass——关闭失败意味着导出
            # 对话框残留，后续 Save/导出被拒时难归因。与 wps_com._safe_com_op
            # 同范式：print 异常 repr，行为不变。
            app_logger.info(f"[导出对话框] PostMessage(WM_CLOSE) 失败：{exc!r} hwnd={hwnd}")
        _wp()._ssleep(0.4)
        try:
            if _wp().win32gui.IsWindow(hwnd) and _wp().win32gui.IsWindowVisible(hwnd):
                _wp()._bring_to_front(hwnd)
                _wp()._ssleep(0.1)
                _wp().win32api.keybd_event(0x0D, 0, 0, 0)
                _wp().win32api.keybd_event(0x0D, 0, _wp().win32con.KEYEVENTF_KEYUP, 0)
        except Exception as exc:
            # 同上：回车兜底失败原先无痕——窗口仍在 = 导出流程可能卡住。
            app_logger.info(f"[导出对话框] 回车兜底失败：{exc!r} hwnd={hwnd}")
        _wp()._ssleep(0.3)
    return len(seen)
