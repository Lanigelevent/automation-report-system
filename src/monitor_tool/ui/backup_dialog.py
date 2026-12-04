# -*- coding: utf-8 -*-
"""备份恢复 UI 对话框（2026-10-08 R3 第二步自 app_window.py 抽离）。

抽离的职责：
* 历史备份时间轴对话框（原 `App._restore_pick_dialog`）——交互式列表、确认、恢复；
* 备份行摘要格式化（原 `App._backup_line`）；
* 撤销最近追加（原 `App._undo_last_append`）——撤销 = 恢复最近自动备份（同一入口，verb="撤销"）。

App 层保留同名薄委托方法（`App._restore_pick_dialog()` / `App._undo_last_append()`）：
按钮 ``command=self.xxx`` 继续有效，现有调用点零修改；``App._restore_from_backup`` /
``App._list_backups`` 不在本轮抽离范围（其 verb / list_backups SSOT 契约已被行为测试
硬锁定，见 tests/test_backup_behavior.py）。
"""

from __future__ import annotations

import os
import re
import tkinter as tk
from tkinter import messagebox, ttk
from typing import Callable

from monitor_tool.app_helpers import _latest_auto_backup, describe_backup
from monitor_tool.core.backup import (
    MARKERS,
    backup_kind,
    latest_prerun_backup,
    list_backups,
)
from monitor_tool.ui.theme import COLOR_CARD, FONT_BASE, FONT_LABEL


def backup_line(bk: str) -> str:
    """【P2-3】时间轴列表的行摘要：时间 · kind · 大小 · 文件名

    原 `App._backup_line` 的 staticmethod 实现，**逻辑逐字保留**。

    【2026-10-22 修正 · 一处真缺陷】原实现把受管标记写死成 ``(".自动备份_", ".预操作_")``，
    而生产**从不产出** ``.预操作_``（预运行快照的标记是 ``.预运行_``，见
    ``core/macro_patch._backup_template_prerun``）⇒ **每一份真实的预运行快照**
    在时间轴上都显示「**时间未知**」⇒ 用户无法按时间挑备份。
    （配套的 tests/test_backup_line_summary.py 当时也用 ``.预操作_`` 造夹具
    ⇒ 守卫绿灯而生产是坏的 —— 典型的"夹具不反映生产"导致的假绿。）

    现在标记与类型名都取自 ``core.backup``（**单一事实源**），本模块不再各抄一份。
    """
    stem = os.path.splitext(os.path.basename(bk))[0]
    ts_txt = "时间未知"
    for marker in MARKERS:
        if marker in stem:
            m = re.match(r"(\d{4})(\d{2})(\d{2})-(\d{2})(\d{2})(\d{2})",
                         stem.split(marker, 1)[1])
            if m:
                y, mo, dd, hh, mi, ss = m.groups()
                ts_txt = f"{y}-{mo}-{dd} {hh}:{mi}:{ss}"
            break
    kind = backup_kind(bk)
    try:
        size_txt = "%.1f MB" % (os.path.getsize(bk) / 1048576.0)
    except Exception:
        size_txt = "?"
    return f"{ts_txt} · {kind} · {size_txt} · {os.path.basename(bk)}"


def show_restore_picker(root: tk.Tk,
                        template_path_get: Callable[[], str],
                        restore_fn: Callable[..., None]) -> None:
    """【P2-3】打开历史备份时间轴，可选其中一份恢复。

    原 `App._restore_pick_dialog` 的完整实现，app_window 只留委托。
    restore_fn(bk) 会被调用（默认带 verb="恢复" 语义由调用方方法决定）。
    """
    path = template_path_get().strip()
    if not path or not os.path.exists(path):
        messagebox.showerror("错误", "请先选择有效的模板文件。")
        return
    bks = list_backups(path)
    if not bks:
        messagebox.showinfo("无备份",
            "backups/ 目录为空（未执行过写配置/运行/追加）。请先备份或运行后再恢复。")
        return
    dlg = tk.Toplevel(root)
    dlg.title("历史备份（时间 · 大小 · 文件名）")
    dlg.transient(root)
    dlg.geometry("600x380")
    ttk.Label(dlg, text="选择一份备份恢复；恢复前会自动备份当前版本，失败可再回退。",
              font=FONT_LABEL).pack(anchor="w", padx=12, pady=(10, 6))
    body_f = ttk.Frame(dlg)
    body_f.pack(fill="both", expand=True, padx=12)
    lb = tk.Listbox(body_f, font=FONT_BASE, activestyle="none", bg=str(COLOR_CARD))
    sb = ttk.Scrollbar(body_f, orient="vertical", command=lb.yview)
    lb.configure(yscrollcommand=sb.set)
    sb.pack(side="right", fill="y")
    lb.pack(side="left", fill="both", expand=True)
    for bk in bks:
        lb.insert(tk.END, backup_line(bk))
    lb.selection_set(0)

    def _do_restore() -> None:
        sel = lb.curselection()
        if not sel:
            messagebox.showinfo("未选择", "请在列表中选择一份备份。", parent=dlg)
            return
        bk = bks[sel[0]]
        if not messagebox.askyesno("确认恢复",
                f"将把模板恢复为备份版本：\n\n{describe_backup(bk)}\n\n"
                "提示：当前模板会先自动备份出前一份，失败可再回退。\n是否继续？", parent=dlg):
            return
        dlg.destroy()
        restore_fn(bk)

    btns = ttk.Frame(dlg)
    btns.pack(fill="x", padx=12, pady=(4, 10))
    ttk.Button(btns, text="恢复所选备份", style="Primary.TButton", underline=0, takefocus=1,
               command=_do_restore).pack(side="right")
    ttk.Button(btns, text="关闭", style="Ghost.TButton", underline=0, takefocus=1,
               command=dlg.destroy).pack(side="right", padx=(0, 6))
    dlg.grab_set()


def undo_last_append(root: tk.Tk,
                     template_path_get: Callable[[], str],
                     restore_fn: Callable[..., None]) -> None:
    """【P1】撤销最近追加 = 回到**本次运行开始前**（无预运行快照时退回最近自动备份）。

    原 `App._undo_last_append` 完整实现，逻辑与 docstring 逐字保留。

    【2026-10-23 · 真实用户审查 F5】口径改为**优先回到本次运行开始前**：
    多期运行时每次写盘前都会生成一份 ``.自动备份_`` ⇒ 滚动池里全是**运行中途**的
    状态 ⇒ 旧口径只撤掉**最后一期**，用户却以为整轮都撤了 ⇒ 误以为已回滚 = 误操作
    继续叠加。⇒ 现在优先用 ``.预运行_`` 快照（= 本次运行开始前的干净起点），
    没有它才退回旧口径，并**明说**只撤到了最后一次写盘前。
    """
    path = template_path_get().strip()
    if not path or not os.path.exists(path):
        messagebox.showerror("错误", "请先选择有效的模板文件。")
        return
    prerun = latest_prerun_backup(path)
    bk = prerun or _latest_auto_backup(path)
    if not bk:
        # 【2026-10-22 措辞修正】原话「（backups/ 为空）」在多数失败场景里是错的：
        # backups/ 可能**躺着别的表**的备份（用户给汇总表改过文件名就会这样），
        # 却把用户引去「先执行一次写操作」—— 方向完全不对。
        messagebox.showinfo("无可撤销",
            "未找到当前汇总表的自动备份：backups/ 里可能只有**其它表**的备份"
            "（汇总表改过文件名就会出现这种情况），也可能尚未执行过写配置/运行/追加，"
            "或备份已被轮转清理。")
        return
    # 【P1-2 · 2026-10-23】确认框必须讲清**回到哪一份**（盲签覆盖是真实踩过的坑）。
    _scope = ("本次运行开始前（预运行快照）" if prerun
              else "⚠ **最后一次写盘前**（本次没有预运行快照 ⇒ "
                   "本次运行的更早几期仍在文件里，未撤干净）")
    if not messagebox.askyesno("确认撤销",
            f"将用备份恢复模板（回到：{_scope}）：\n\n{describe_backup(bk)}\n\n"
            f"文件名{os.path.basename(bk)}\n\n"
            "提示：当前模板会先自动备份出前一份，撤销后可再恢复。\n是否继续？"):
        return
    restore_fn(bk, verb="撤销")
