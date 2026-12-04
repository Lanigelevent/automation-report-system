# -*- coding: utf-8 -*-
"""UI 布局溢出守卫（2026-09-17 新增，配合实测缺陷修复）。

背景（实测缺陷，非审美问题）
--------------------------------------------------------------
* 默认 1000×820 窗口：「③ 运行参数」区把 6 组控件并排在一行，需求宽度
  **1195px** > 可用 **961px** —— 右侧「起始日期」输入框、「逐轮轮数 K」、
  「运行后自动导出报表 PDF」、「静默运行」被裁到可视区之外，用户既看不到
  也点不到。
* 最小 820×640 窗口：「① 数据源」区 subrow 需求 **912px** > 可用 **781px**，
  同样把「⚙ 恢复默认…」按钮裁掉。

为什么已有测试测不到：``test_gui_beautify`` 只断言"控件存在、布局不崩"，
不关心控件是否落在可视区内。本套件把「控件必须可达」钉进闸门。

判据
--------------------------------------------------------------
在 3 档典型窗口尺寸（1000×820 默认 / 820×640 最小 / 1280×900 宽屏）下，
逐个测量 body 下每个顶层区块的 ``winfo_reqwidth()``，要求不超出可用宽度
（body 宽 - 2×12 padx）。任一档溢出即判红，并打印该区块名与实际超出像素。

判别力自检（防假绿）
--------------------------------------------------------------
仅断言"当前不溢出"是不够的——恒真的断言永远绿。故本套件额外注入一个人为
超宽区块，要求检测函数**必须**把它判为溢出；检不出则说明判据失灵，判红。

运行：
  py -3 tests/test_ui_layout_overflow.py       # 垫片路径（run_all_tests 走这条）
  py -3 -m pytest tests/test_ui_layout_overflow.py -q

2026-07 迁 pytest（R1 第十四批 · 非计数型）
-------------------------------------------
原为**本地** `chk(cond, msg)` 计分式脚本（失败不中断、末尾汇总），逻辑在 `main()` ——
**pytest 收集到零个测试**（R1 第三类零测试形态）。

* 三项判定（3 档窗口各一档 + 判别力自检 + 探针移除后复原）拆成独立 test 函数。
* `chk(True/False, msg)` 这种「记录一条 PASS/FAIL」的写法改为**直接 assert** ——
  计分式的价值是"失败不中断、跑完全部"，而 pytest 默认就是逐用例独立，
  `assert` 的失败信息更直接（且原 `chk` 的 msg 里内嵌了 detail，assert 需把
  detail 放进局部变量）。
* Tk 实例与 App 收进 **module 级 fixture**（`try: tk.Tk() except: return 0` 的
  "无 GUI 就当通过"改为 `pytest.skip` —— 原来**记 0 PASS / 0 FAIL 并返回 0**，
  即"没验证"被当成"通过了"）。
"""
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for _p in (_ROOT, os.path.join(_ROOT, "src"), _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import pytest  # noqa: E402

# 窗口档位：(宽, 高, 说明)
WINDOWS = [
    (1000, 820, "默认 1000x820"),
    (820, 640, "最小 820x640"),
    (1280, 900, "宽屏 1280x900"),
]
PAD_X = 12          # body 内区块统一 padx=12


#: 基准：微软雅黑 11pt 下这个串在 96dpi 的像素宽（本机实测）。
#: 用它把「字族差异」从「布局缺陷」里剥出来 —— 见 `_font_factor`。
#: 按字符数定宽、内容可滚动的控件：宽度随字号变，但不会被"裁掉且不可达"
_SCROLLABLE = {"Text", "Listbox", "Canvas", "TScrollbar"}

#: 「控件行」的判定依据：这一层直接装着的输入控件 —— 只有它们会被裁到「点不到」
_CONTROL = {"TEntry", "TButton", "TCheckbutton", "TCombobox", "TRadiobutton",
            "TSpinbox", "TScale"}

#: 基准标签（用于字形宽度归一，见 `_font_factor`）
_REF_LABEL = "限差计划(表=限差,步长)："
_REF_LABEL_PX = 177.0


def _font_factor(root):
    """当前会话的**字形宽度**相对「该 DPI 下应有宽度」的倍数（>1 = 字族回退到更宽的字体）。

    为什么要归一（§294 二轮实测）：同一台机器上，CI runner 会话拿不到「微软雅黑」时
    Tk 会回退到更宽的字族（实测约 1.29×），而**窗口像素宽度不受字族影响**
    ⇒ 行需求宽度虚高 ⇒ 被判成「布局溢出」。那属于**环境属性**，不是布局缺陷；
    但也不能因此放宽判据（否则真布局回归也看不见）⇒ 按「该 DPI 下应有的字形宽度」
    归一后再比。基准值随 DPI 线性缩放，所以在正常会话里 f 恒为 1.0（归一不生效）。
    """
    import tkinter.font as tkfont

    from monitor_tool.ui.theme import FONT_LABEL

    try:
        dpi = float(root.winfo_fpixels("1i")) or 96.0
        got = float(tkfont.Font(font=FONT_LABEL).measure(_REF_LABEL))
    except Exception:  # noqa: BLE001 - 量不到就不归一（按严判，宁可误红）
        return 1.0
    return max(1.0, got / (_REF_LABEL_PX * dpi / 96.0))


def _overflowing(root, body):
    """返回 [(区块标签, 需求宽度, 可用宽度), ...]，只含溢出的**行**。

    【§294 二轮】**判据从「区块」下沉到「行」**：区块本身可能包含 `_dyn_wrap`
    管理的说明文字，那种标签的 `wraplength` 就是按可用宽度算出来的 ⇒ 它的 req
    永远贴着可用宽度（实测余量只剩 0~3px）⇒ 拿区块 req 当判据等于拿恒等式当判据，
    任何 1px 的字体差异都能让它翻红，而真正的控件行溢出反而被这个"贴边值"盖住。
    故只把**有子控件的容器**（行）纳入判定：它们装的是标签+输入框，宽度是硬的。

    宽度按 `_font_factor` 归一（剥掉字族差异，见该函数）。返回的 req 已是归一后的值。
    """
    avail = body.winfo_width() - 2 * PAD_X
    if avail <= 1:
        return []
    f = _font_factor(root)
    out = []
    for ch in body.winfo_children():
        try:
            if ch.winfo_class() == "TSeparator":
                continue
        except Exception:
            continue
        worst, label = 0.0, ""
        stack = [(ch, 0)]
        while stack:
            w, depth = stack.pop()
            try:
                kids = w.winfo_children()
                cls = w.winfo_class()
                req = w.winfo_reqwidth() / f
            except Exception:
                continue
            # 可滚动控件（日志 Text / Listbox / Canvas）**按字符数定宽**，宽度随字号走，
            # 但内容可以滚动 ⇒ 永远不会出现「裁掉且不可达」。它们只该影响观感，
            # 不该被算成布局溢出（§294 二轮：CI 会话的 877px 正是日志 Text 的 80 字符宽）。
            if cls in _SCROLLABLE:
                continue
            # 只认「控件行」：这一层**直接**装着输入控件。包装层的宽度是跟着画布走的
            # （实测恒等于 avail−3），拿它当判据只会给出 0~3px 的假余量。
            is_row = kids and any(g.winfo_class() in _CONTROL for g in kids)
            if is_row and req > worst:
                worst, label = req, cls
            if depth < 3:
                for g in kids:
                    stack.append((g, depth + 1))
        if worst > avail:
            out.append((label or ch.winfo_class(), int(round(worst)), avail))
    return out


def _settle(root, app, w, h):
    """把窗口设为**该档尺寸**并等待布局收敛。

    ⚠ 【§294 二轮】三档尺寸此前是**假的**：fixture 里 ``root.withdraw()`` 之后
      ``geometry()`` 不生效（实测三档下 body 宽度全是 996px）⇒ 实际只验了一档，
      最小窗口（820）的溢出从来没被验过。现改为「deiconify + 全透明」再 geometry：
      窗口真的被 map 才会响应 geometry、才会触发 ``_on_body_resize`` 的说明文字换行。
    ⚠ 尺寸按 ``app._ui_scale()`` 换算：档位是**逻辑像素**（= minsize 的口径），
      物理像素随 DPI 变；两侧（窗口与控件）都按同一系数放大，判据才跨 DPI 稳定。
    """
    s = app._ui_scale()
    root.geometry("%dx%d+%d+0" % (int(w * s), int(h * s), -4000))
    for _ in range(10):
        root.update()


@pytest.fixture(scope="module")
def app_env():
    """建 Tk + App（关闭自动模板发现，避免读盘/弹提示），teardown 销毁窗口。

    原实现的「无 GUI 环境 → 记 0 PASS / 0 FAIL 并 return 0」把**没验证**当成了
    **通过了**；此处改为 `pytest.skip`，让缺环境在报告里显示为 skipped。
    """
    import tkinter as tk

    pytest.importorskip("tkinter", reason="无 GUI 环境")
    from tkinter import ttk  # noqa: F401  (供探针构造使用)

    try:
        # 有界重试建 root（TODO ⑱）：与其余三个 Tk 套件同口径 —— 单进程 pytest
        # 偶发 init.tcl **瞬时**读失败，重试后仍失败才落到下面的 skip（真无 GUI 环境）。
        from _tkroot import make_tk_root

        root = make_tk_root(tk)
    except Exception as e:  # noqa: BLE001
        pytest.skip("无 GUI 环境（%s）" % e)
    root.withdraw()
    mp = pytest.MonkeyPatch()
    try:
        import monitor_tool.app_window as aw
        # 测试不需要自动发现模板（会真的去读盘、拖慢并可能弹提示）。
        # ⚠ 必须可撤销：直接 `aw.App._auto_discover = …` 会把空实现**永久**留在类上，
        # 泄漏到同进程后续文件 —— §300 实测 `test_gui_logic` 的「失效路径必须可见」
        # 因此拿到空日志判红（CI 签名 `实际日志=''`）。MonkeyPatch 在 finally 里 undo。
        mp.setattr(aw.App, "_auto_discover", lambda self: None)
        # 建完 App 再「map 成全透明」：只有被 map 的窗口才响应 geometry（见 _settle）
        root.deiconify()
        try:
            root.attributes("-alpha", 0.0)
        except Exception:  # noqa: S110 - 个别平台不支持透明，退化为可见窗口
            pass
        yield root, aw.App(root)
    finally:
        mp.undo()
        try:
            root.destroy()
        except Exception:  # noqa: BLE001, S110
            pass


@pytest.mark.parametrize("w,h,desc", WINDOWS, ids=[d for _, _, d in WINDOWS])
def test_no_block_overflows(app_env, w, h, desc):
    """该档窗口下不得有区块溢出（需求宽度 ≤ 可用宽度）。"""
    root, app = app_env
    _settle(root, app, w, h)
    over = _overflowing(root, app._body)
    detail = "; ".join("%s req=%d > avail=%d" % t for t in over)  # 局部 detail 带明细
    assert not over, "[%s] 无区块溢出  -> %s" % (desc, detail)


def test_tiers_really_resize(app_env):
    """三档尺寸必须**真的不同** —— 否则「三档」是假的（§294 二轮实测的假绿根因）。

    背景：旧 fixture 用 ``root.withdraw()`` ⇒ ``geometry()`` 不生效 ⇒ 实测三档下
    body 宽度**全是 996px**，等于把同一档测了三遍；最小窗口的真实溢出（+175px）
    因此长期没被发现。本用例把「档位是否真的生效」单独钉住：谁再把窗口收回
    withdraw（或 geometry 因别的原因失效），这里先红。
    """
    root, app = app_env
    widths = {}
    for w, h, desc in WINDOWS:
        _settle(root, app, w, h)
        widths[desc] = app._body.winfo_width()
    distinct = sorted(set(widths.values()))
    assert len(distinct) == len(WINDOWS), (
        "三档窗口必须得到 %d 个不同的 body 宽度，实测 %r ⇒ geometry 没生效，"
        "「三档」是假的" % (len(WINDOWS), widths))
    assert widths["最小 820x640"] < widths["默认 1000x820"] < widths["宽屏 1280x900"], (
        "body 宽度必须随窗口尺寸单调递增（防「三个不同但乱序」也算过）：%r" % (widths,))


def test_oversized_probe_is_detected(app_env):
    """判别力自检：人为超宽区块必须被检出。

    恒真的断言也是绿的；故注入一个需求宽度远超任何窗口的区块，
    若检测函数仍报"无溢出"，说明判据已失灵。
    """
    from tkinter import ttk

    root, app = app_env
    _settle(root, app, WINDOWS[0][0], WINDOWS[0][1])
    probe = ttk.Frame(app._body)
    ttk.Label(probe, text="X" * 900).pack(side="left")
    # ⚠ 探针必须长成**控件行**的样子（含一个输入控件）：判据只认「本层直接装着
    #   输入控件」的容器（包装层宽度跟着画布走，拿它当判据是恒等式）。
    #   只注入纯标签会让探针不被认作"行" ⇒ 自检变成恒假。
    ttk.Entry(probe, width=6).pack(side="left")
    probe.pack()
    root.update()
    try:
        caught = _overflowing(root, app._body)
        assert any(req > avail for _, req, avail in caught), \
            "判别力自检：人为超宽区块被检出（检出 %d 个溢出）" % len(caught)
    finally:
        probe.destroy()
        root.update()


def test_no_overflow_after_probe_removed(app_env):
    """移除探针后恢复无溢出（确认检测未被自身污染）。"""
    root, app = app_env
    assert not _overflowing(root, app._body), \
        "移除探针后恢复无溢出（确认检测未被自身污染）"


# ---------------------------------------------------------------------------
# run_all_tests 的退出码契约垫片。
# ⚠ 删掉这段 = 门禁静默失效：`run_all_tests.run_one()` 以子进程跑本脚本并取退出码。
#   ⚠ 本文件历史上逻辑全在 `main()` + 本地 `chk()`，pytest **收集到零个测试**。
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))


def test_hint_collapse_is_reachable(app_env):
    """J-1 补充：收进二级必须可达 —— 默认收起，切换后说明文字仍逐字可见，再切回收起。

    与布局套件共用同一套 Tk 环境；不改窗口尺寸，用例内 toggle 两次还原状态，
    module 级 fixture 的 App 不被污染。偏好读写用 MonkeyPatch 隔离，不碰真实设置文件。
    """
    _root, app = app_env
    label = app._hint_label
    assert label.winfo_manager() == "", "默认应收起「使用前须知」说明文字（首屏更清爽）"
    for token in ("F5 读取配置", "Enter 运行", "Esc 停止"):
        assert token in label.cget("text"), "收起不等于删除：说明文字仍须逐字留着"
    import monitor_tool.app_window as aw
    mp = pytest.MonkeyPatch()
    try:
        mp.setattr(aw, "load_settings", lambda: {})
        mp.setattr(aw, "save_settings", lambda _s: None)
        app._on_hint_toggle()
        assert label.winfo_manager() == "pack", "展开入口必须真的把说明文字挂回布局"
        assert bool(app._hint_expanded.get()) is True
        app._on_hint_toggle()
        assert label.winfo_manager() == "", "再切一次必须能收起（双向可达）"
        assert bool(app._hint_expanded.get()) is False
    finally:
        mp.undo()
