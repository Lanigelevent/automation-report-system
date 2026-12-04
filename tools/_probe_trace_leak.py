# -*- coding: utf-8 -*-
"""工作表卡片 trace 泄漏最小复现探针（2026-09-05 P1-2，真机可复跑）。

背景（raw-cody-r2 P1-5）：``_populate_sheets`` 重建工作表卡片时只 ``destroy()``
控件，不解除 ``_add_sheet_row`` 里 ``var.trace_add("write", _sync)`` 的注册：

    var →（Tcl trace command，挂在 Tkapp 全局表 = GC root）→ _sync 闭包
        → dot / dim（已销毁的 Label / Entry）→ var

形成**环 + GC root**，不可回收。实测 6 张表 × 10 轮重建：存活 BooleanVar
由 6 单调增长到 60。触发面很大：启动自动读取 1 次 + 每次 F5 / 设置汇总表 /
重新扫描模板 / 保存后 ``_load_config()`` 各 1 次。

本探针两种模式对照，用 ``gc`` 存活计数直接证明：

  * ``--control``（对照/修复前）：把 ``App._unbind_sheet_traces`` 替身为空操作，
    等价复刻"只 destroy 不解绑"的旧行为 —— **应当**单调增长；
  * 默认（修复后）：走真实修复路径，销毁前逐个 ``trace_remove`` —— 应当**持平**。

统计口径：``gc.collect()`` 后遍历 ``gc.get_objects()`` 计数仍存活的
``tk.BooleanVar``（每张表 1 个启用开关）与 ``tk.StringVar``（随机参数输入框）。
两者都不随轮次增长才算无泄漏。

运行：
    PYTHONPATH=src py -3 tools/_probe_trace_leak.py                # 修复后：应持平
    PYTHONPATH=src py -3 tools/_probe_trace_leak.py --control      # 修复前：应增长
    PYTHONPATH=src py -3 tools/_probe_trace_leak.py --rounds 10 --sheets 6

退出码：0 = 符合预期（修复后不增长 / 对照组确实增长）；1 = 结论与预期相反。
"""
# 控制台编码兜底（2026-07-20 多角色审查）：中文 Windows 控制台默认 cp936，
# 打印 ✓/✗/⇒ 这类字符会 UnicodeEncodeError ⇒ 守卫“崩”与“判红”不可分。
# 只把“无法编码”降级为替换符（**不改编码本身**，中文仍可读）。
try:
    import sys as _sys_c
    for _st_c in (_sys_c.stdout, _sys_c.stderr):
        getattr(_st_c, "reconfigure", lambda **_k: None)(errors="replace")
except Exception:  # noqa: BLE001 — 启动期兜底，失败不影响脚本本身
    pass

import argparse
import gc
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
sys.path.insert(0, os.path.join(_ROOT, "src"))

import tkinter as tk  # noqa: E402
import tkinter.messagebox as mb  # noqa: E402

mb.showerror = mb.showwarning = mb.askokcancel = lambda *a, **k: None

# 卡片渲染样张：block（3 个随机参数）/ inline（2 个随机参数），与真实模板同形态。
_SPEC_BLOCK = {"kind": "block", "unit": "mm",
               "params": [("I2", "Δ上限(+)", "0.8", "float"),
                          ("I6", "峰值数量(1~3)", "1", "int"),
                          ("I9", "峰1·正负(±1)", "1", "sign")]}
_SPEC_INLINE = {"kind": "inline",
                "params": [("min", "下限", "-1", "float"),
                           ("max", "上限", "1", "float")]}


def _live_counts():
    """gc.collect() 后统计仍存活的 Tk 变量数量（(BooleanVar, StringVar)）。"""
    gc.collect()
    nb = ns = 0
    for o in gc.get_objects():
        try:
            if isinstance(o, tk.BooleanVar):
                nb += 1
            elif isinstance(o, tk.StringVar):
                ns += 1
        except ReferenceError:      # pragma: no cover - 极罕见的弱引用竞态
            continue
    return nb, ns


def main(argv=None):
    ap = argparse.ArgumentParser(description="工作表卡片 trace 泄漏探针")
    ap.add_argument("--control", action="store_true",
                    help="对照组：屏蔽 _unbind_sheet_traces，复刻修复前行为")
    ap.add_argument("--rounds", type=int, default=10, help="重建轮数（默认 10）")
    ap.add_argument("--sheets", type=int, default=6, help="工作表张数（默认 6）")
    a = ap.parse_args(argv)

    from monitor_tool.app_window import App

    root = tk.Tk()
    root.withdraw()
    # headless：禁止启动时的模板自动发现（它会开后台线程读盘）
    App._auto_discover = lambda self: None
    app = App(root)
    if a.control:
        # 【对照组】空操作替身 === 修复前"只 destroy、不解绑"的旧实现。
        App._unbind_sheet_traces = lambda self: None

    names = ["表%02d" % i for i in range(a.sheets)]
    app._detected = list(names)
    app.switches = {n: True for n in names}
    app.cur_random = {}
    app._specs = {n: (_SPEC_BLOCK if i % 2 == 0 else _SPEC_INLINE, "版面识别")
                  for i, n in enumerate(names)}

    print("== 工作表卡片 trace 泄漏探针 ==")
    print("模式：%s | 工作表 %d 张 | 重建 %d 轮"
          % ("对照组（复刻修复前）" if a.control else "修复后", a.sheets, a.rounds))

    # 预热 1 轮，让 _build_ui 的一次性变量与后续增长区分开（基准线）。
    app._populate_sheets()
    base_b, base_s = _live_counts()
    print("基准（第 1 轮后）：BooleanVar=%d  StringVar=%d" % (base_b, base_s))

    traj_b, traj_s = [], []
    for i in range(a.rounds):
        app._populate_sheets()
        nb, ns_ = _live_counts()
        traj_b.append(nb - base_b)
        traj_s.append(ns_ - base_s)
        print("第 %2d 次重建后：新增存活 BooleanVar=%-4d StringVar=%-4d"
              % (i + 1, nb - base_b, ns_ - base_s))

    grew_b = bool(traj_b) and traj_b[-1] > traj_b[0]
    grew_s = bool(traj_s) and traj_s[-1] > traj_s[0]
    grew = grew_b or grew_s
    print()
    print("轨迹 BooleanVar：%s" % traj_b)
    print("轨迹 StringVar ：%s" % traj_s)

    if a.control:
        ok = grew
        print("结论：%s —— 对照组%s复现泄漏（单调增长），证明 trace_add 即泄漏源"
              % ("★符合预期" if ok else "★不符合预期（对照组竟未增长，探针失真）",
                 "成功" if grew else "未能"))
    else:
        ok = not grew
        print("结论：%s —— 修复后对象数%s（无泄漏）"
              % ("★符合预期" if ok else "★不符合预期（仍在增长，泄漏未修掉）",
                 "持平" if not grew else "仍在增长"))
    print("排障口径：新增存活变量数 = 相对第 1 轮基准线的增量；恒为 0 即无泄漏。")

    try:
        root.destroy()
    except Exception:
        pass
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
