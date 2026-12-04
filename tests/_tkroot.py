"""Tk 根实例的受重试创建（2026-10-10 · 订正 TODO ⑱ 的根因判断）。

## 为什么要有这个模块

单进程 ``pytest tests`` 偶发 ``_tkinter.TclError``（本项目 TODO ⑱ 登记的三例：
``test_collect_values_date_list`` ×2、``test_readback_summary::test_validation_messages`` ×1）。
本模块把 4 个建 Tk 根的套件里**没有防护**的 3 处收拢到一处处理。

## 订正：此前登记的根因判断是错的

TODO ⑱ 原文判断为「某套件 ``tk.Tk()`` 建了 root、``root.destroy()`` 之后其
``trace_add`` 回调 / after 事件仍被后续套件的 idle 处理触发」。**2026-10-10 实测取证
推翻了这一点** —— 失败发生在**创建阶段**，不在任何回调里：

    tests/test_gui_logic.py:343:  root = tk.Tk()
    -> _tkinter.create(...)
    E  _tkinter.TclError: Can't find a usable init.tcl in the following directories:
    E  .../pythoncore-3.14-64/tcl/tcl8.6/init.tcl: couldn't read file "...init.tcl": No error

即 Tcl 在进程内**找得到目录、却读不到 init.tcl**（``No error`` = errno 未映射，
Windows 上典型对应共享冲突/瞬时读取失败）。这与 trace_add / after **无关**。

## 已排除的成因（实测，别重复踩）

| 假设 | 实测结论 |
|------|----------|
| init.tcl 缺失/损坏 | 在位，25,722 字节；``[IO.File]::ReadAllBytes`` **10/10 成功** |
| 反复 create/destroy 触发 | 同进程 **300 次 destroy + 300 次 GC 回收均 0 失败**（tight loop） |
| 测试改环境变量 | 全 tests/ 无一处动 ``TCL_LIBRARY`` / ``TK_LIBRARY``（只动 ``MONITOR_TOOL_TEMPLATE`` / ``WB_RUN_LOG``） |
| cwd 被改 | tests/ 下无 ``os.chdir`` 调用点 |

⇒ 唯一与证据吻合的解释是**进程外的瞬时读取失败**（本机已知 Defender 实时防护
干扰，见 TODO「Defender ML 误报」条）。它**自愈**：同一用例立即复跑即绿
（⑱ 的「复跑即双绿」判据即此）。

## 为什么用「有界重试」而不是 skip（**这条最关键**）

``test_ui_layout_overflow.py:107`` 早就把 Tk 创建失败转成 ``pytest.skip``。
把另外 3 处也改成 skip 最简单，但那**正是本项目最忌的假绿**——它会把
「偶发环境抖动」和「真无 GUI 环境」混成一色，从此没人知道抖动量。

本模块的取舍：**只在特定瞬时签名上有界重试（2026-10-15 起 5 次 × 0.2s；原 3 次 × 0.15s
实测不足以吸收 Defender 扫描造成的读取停顿）**，且

* **重试发生在建 root 阶段，不改动其后任何行为断言** —— 用例该验的照验；
* 持续失败（如真无 display：``no display name and no $DISPLAY``）**不重试**，
  原样抛出，由各套件既有的 skip 逻辑按「无 GUI 环境」处理；
* **重试必须留痕**（``warnings.warn``）—— CI 报告里看得见抖动量，
  依然是「更严」的方向，而不是把红抹掉。

判别力口径：本模块只影响**环境层**是否可建 Tk，**不引入也不删除任何产品判据**。
"""
import time
import warnings

_ATTEMPTS = 5
_DELAY = 0.2
# 【2026-10-15 修正】瞬时签名原只认 ``init.tcl``，而 Tcl 报错有**两个变体** ——
# 缺哪个文件先被撞上就报哪个：
#   · "Can't find a usable init.tcl ... couldn't read file"   （已在原判据内）
#   · "Can't find a usable tk.tcl in the following directories:"  ← **漏网**
# 后者正是 2026-10-14 夜里 CI 同款口径（单进程 `pytest tests`）出现
# ``FAILED test_readback_summary.py::test_validation_messages`` 的原因：它根本
# **没进重试**就被原样抛出（签名不命中），于是有界重试形同虚设。
# 真·无 display 的错误（"no display name and no $DISPLAY"）不含以下任一样式，
# 故仍然不重试（那种情形重试无益，应原样抛出交给调用方 skip）。
_TRANSIENT_MARKS = ("init.tcl", "tk.tcl", "couldn't read file")
# 【2026-10-15 再修正 · 按根因而非堆签名】继 init.tcl / tk.tcl 之后，同一夜又实测到
# **第三种变体**：``invalid command name "tcl_findLibrary"`` —— init.tcl 没加载成功时，
# 它里面定义的 ``tcl_findLibrary`` 过程就不存在。继续往签名表里加词条是打地鼠：
# Tcl 初始化失败的表达方式并不收敛。而**本函数只包 `tk.Tk()` 这一次调用**——
# 创建期抛出的 Tcl 错误**必然**是解释器初始化 / 环境问题，不可能是业务代码用错了控件
# （那类错误发生在建好 root **之后**，走不到这里）。
# 故判据改为：**TclError 一律有界重试**，只有"真无 display"例外（重试无益，且必须与
# "抖动"区分开，交给调用方按无 GUI 环境 skip）。非 Tcl 异常仍不重试，保持克制。
_NON_TRANSIENT_MARKS = ("no display name", "no $DISPLAY")


def _is_transient(exc: BaseException) -> bool:
    msg = str(exc)
    if any(m in msg for m in _NON_TRANSIENT_MARKS):
        return False                      # 真·无 display：重试无益，原样抛出
    if type(exc).__name__ == "TclError":
        return True                       # Tk() 创建期的 Tcl 错误 ⇒ 初始化瞬时问题
    return any(m in msg for m in _TRANSIENT_MARKS)


def make_tk_root(tk):
    """建一个 Tk 根实例；仅在「Tcl 初始化瞬时失败」上有界重试。

    判据（2026-10-15 起）：``Tk()`` 创建期抛出的 **TclError 一律重试**（有界 5 次），
    **"真无 display" 例外**（重试无益，原样抛出交调用方 skip）；非 Tcl 异常不重试。
    理由见模块常量处注释 —— 本函数只包 `Tk()` 这一次调用，创建期的 Tcl 错误只可能
    是初始化 / 环境问题。此前按签名白名单判定的写法已实测漏掉 tk.tcl 与
    ``tcl_findLibrary`` 两个变体（CI 单进程口径因此两度假红）。

    参数 ``tk`` 传调用方的 ``tkinter`` 模块（本模块不自行 import，以便与调用方
    同一个模块对象，避免「同一进程两个 tkinter 视图」的错觉）。
    """
    last = None
    for i in range(_ATTEMPTS):
        try:
            return tk.Tk()
        except Exception as exc:  # noqa: BLE001
            if not _is_transient(exc):
                raise
            last = exc
            if i + 1 < _ATTEMPTS:
                warnings.warn(
                    "Tk 根创建遇到瞬时 Tcl 脚本读取失败（init.tcl/tk.tcl，第 %d/%d 次，%.2fs 后重试）：%s"
                    % (i + 1, _ATTEMPTS, _DELAY, exc),
                    stacklevel=2,
                )
                time.sleep(_DELAY)
    assert last is not None
    raise last
