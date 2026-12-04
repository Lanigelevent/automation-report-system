"""COM(WPS) 依赖引导：容忍 pywin32 缺失，仅禁用运行功能，面板仍可浏览/保存。

另提供 :func:`ensure_late_binding` —— **绕开 pywin32 的 gen_py 早绑定缓存**
（见下方说明）。这是本机实测踩出来的坑，不是理论推演。
"""
from __future__ import annotations

import contextlib
from collections.abc import Iterator
from typing import Any

try:
    import pythoncom
    import win32api
    import win32com.client
    import win32con
    import win32gui
    import win32process
    HAS_COM = True
except Exception as _e:
    HAS_COM = False
    print(f"[警告] 未安装 pywin32，运行功能将不可用：{_e}")

# 暴露供其他模块引用（COM 不可用时为 None，调用方已有容错）
# 【T3】显式再导出清单（no_implicit_reexport）：run_core 等经本模块取
# win32com / CO_E_NOTINITIALIZED，未列名即属隐式导出、strict 下判红。
__all__ = [
    "CO_E_NOTINITIALIZED",
    "HAS_COM",
    "com_error_hint",
    "com_flat_block",
    "com_initialized",
    "ensure_late_binding",
    # ⚠ pythoncom 同样是对外契约的一部分（本模块在 COM 不可用时把它置为 None，
    # 下游 com_initialized() 就是这么判"无 COM"的）。原清单漏了它 —— 当前无
    # strict 消费方报错（no_implicit_reexport 只作用于名单内模块），但一旦
    # run_core 被纳入 strict，立刻会因隐式再导出判红。win32gui/win32con/
    # win32process 同样在本模块置 None，是否列入取决于下游是否经本模块取用；
    # pythoncom 明确被下游取用，故列入。
    "pythoncom",
    "win32com",
]
if not HAS_COM:
    win32com = None
    pythoncom = None
    win32gui = None
    win32con = None
    win32process = None
    win32api = None


# ---------------------------------------------------------------------------
# 强制晚期绑定：绕开损坏 / 不兼容的 gen_py 早绑定缓存
# ---------------------------------------------------------------------------
# 【问题】pywin32 的 ``Dispatch`` / ``DispatchEx`` 默认走**早期绑定**：先在
# ``win32com/gen_py/`` 生成并缓存一份该 COM 类型库的静态 Python 包装，再实例化它。
# 一旦这份包装生成失败或残缺，调用方拿到的就是一个**缺属性的半成品模块**：
#
#     AttributeError: module 'win32com.gen_py.45541000-5750-5300-4B49-4E47534F4655x0x3x0'
#                     has no attribute 'CLSIDToClassMap'
#
# 实测（2026-09-17）：本机 ``gen_py/`` 目录是**空的**——缓存不是"旧了"，
# 而是每次运行都重新生成、生成出来就是残缺的（WPS 的类型库与当前 pywin32 生成的
# 包装代码不兼容）。因此**删缓存目录无用**，下一次调用照旧炸。
#
# 更糟的是这个失败发生在 ``Dispatch`` 阶段，早于任何业务逻辑：WPS 明明装好了，
# 却连 Application 对象都拿不到，报错信息还完全不提 WPS，极易被误诊为"环境问题"
# 或"代码回归"。
#
# 【对策】把 ``gencache.GetClassForCLSID`` 换成返回 ``dynamic.Dispatch`` 的桩：
# ``__WrapDispatch`` 拿到后会把原始 dispatch 对象交给它，从而**全程走晚期绑定**
# （IDispatch 动态查找），彻底不碰 gen_py。
#
# 两点实证细节（改动前务必知道）：
#   1. 必须返回 ``dynamic.Dispatch(dispatch)``，**不能**裸返回 ``CDispatch`` 类——
#      本机 pywin32 里 ``CDispatch.__init__`` 的 ``olerepr`` 是必填位置参数，
#      裸构造会报 ``missing 1 required positional argument: 'olerepr'``。
#   2. 早/晚期绑定对调用方**语义等价**（属性与方法名不变），仅每次属性访问多一次
#      IDispatch 查找，代价可忽略；换来的是不再依赖一份会坏的生成物。
# ---------------------------------------------------------------------------
_LATE_BINDING_FLAG = "_monitor_tool_late_binding"


def ensure_late_binding() -> bool:
    """强制 pywin32 全程晚期绑定。幂等；COM 不可用或安装失败时静默返回 False。

    返回 True 表示本次调用完成了安装（或此前已安装）。失败绝不抛错——
    COM 本来就允许不可用（面板仍可浏览/保存），不能因为兼容性补丁把程序带崩。
    """
    if not HAS_COM:
        return False
    try:
        import win32com.client
        import win32com.client.dynamic
        gencache = win32com.client.gencache
        if getattr(gencache, _LATE_BINDING_FLAG, False):
            return True

        def _late_binding_class(_clsid: object) -> Any:
            """替换 ``gencache.GetClassForCLSID``，强制走晚期绑定。

            背景：早期绑定依赖 `gen_py` 缓存，缓存损坏/缺失时会抛
            ``gen_py.<GUID> has no attribute 'CLSIDToClassMap'``；
            晚期绑定不读缓存，故用本函数顶掉缓存查找，一次性消除该崩溃族。
            """
            # 返回的"类"被 __WrapDispatch 以原始 dispatch 对象调用，
            # 这里转交 dynamic.Dispatch 完成晚期绑定包装。
            return lambda dispatch: win32com.client.dynamic.Dispatch(dispatch)

        gencache.GetClassForCLSID = _late_binding_class
        setattr(gencache, _LATE_BINDING_FLAG, True)
        return True
    except Exception:
        return False


# ---------------------------------------------------------------------------
# COM 单元（apartment）初始化
#
# COM 是**按线程**初始化的：任何线程在第一次调 COM 之前都必须 CoInitialize，
# 否则报 CO_E_NOTINITIALIZED（0x800401F0 / -2147221008），错误文案是
# 「尚未调用 CoInitialize」。
#
# 2026-09-17 真机实测踩到：Web 外壳的任务线程没做这一步 →
# **界面点「生成报表」必然失败**（2 秒即失败），而主套件 42 + E2E 5 + PACK 1 全绿 ——
# 那些套件都跑在已初始化的线程上，所以从未暴露。
# 收成一个可嵌套的上下文管理器，让任何新起的线程都能一行套上，
# 而不是指望每个入口各自记得写 pythoncom.CoInitialize()。
# ---------------------------------------------------------------------------
CO_E_NOTINITIALIZED = -2147221008

# COM 常见「瞬时拒绝」错误码 → 人话归因。
#
# 为什么只做**归因**不做自动重试（2026-09-17 实测 RPC_E_CALL_REJECTED 导致整轮失败）：
# 这些码确实"调用未执行、重试安全"，但它们出现的位置常常离**写盘**很近
# （同一段流程里既有读也有写），在写盘附近做自动重试的代价是"可能重复写入"，
# 而重复写入监测数据是不可接受的。收益（省一次点击）远小于风险，
# 因此这里只把错误翻译成人话，并明确告诉用户「点重新执行即可」，把决定权交回人手。
# COM 忙/重试白名单用的 HRESULT 具名常量**不在本文件** —— 单一源是
# `monitor_tool/utils/com_hresult.py`（2026-10-07 审查 M2 收口）。
# 本文件此前逐字复制了一份同名常量，但**全仓无人从 com_support 导入它们**、
# 本文件内部也只用到定义那一行（`COM_ERROR_HINTS` 的键一直是裸字面量），
# 即那 5 行是**死定义 + 重复定义**，已删除；需要常量请从 utils.com_hresult 取。
# ✅ 已核验（2026-10-07 真机取证，结论见 utils/com_hresult.py 模块 docstring）：
#   `RPC_E_SERVERCALL_RETRYLATER`（-2147418113 = 0x8000FFFF "Catastrophic failure"）
#   与 `DISP_E_BUSY_UNVERIFIED`（0x80040B4C）**已移出** wps_com 的忙白名单；
#   `DISP_E_EXCEPTION` 维持 -2147352566 不动（真机实测该"差 1"是保护性的）。
#   下方 `COM_ERROR_HINTS` 第二个键用的 -2147417846 是**权威值**（0x8001010A），
#   此处保留无碍——它是**给用户看的归因文案表**，与"忙白名单"是两套用途；
#   但请注意该码在真机上从未被观察到（WPS 侧未装IMessageFilter，不会对客户端说忙）。
COM_ERROR_HINTS = {
    -2147418111: ("WPS 正忙，拒绝了本次调用（RPC_E_CALL_REJECTED）。"
                  "通常是因为上一次运行刚结束、WPS 还在收尾或弹了对话框。"
                  "等几秒后点「重新执行」即可，本工具没有自动重试以免重复写入。"),
    -2147417846: ("WPS 正忙，请稍后重试（RPC_E_SERVERCALL_RETRYLATER）。"
                  "等几秒后点「重新执行」即可。"),
    -2147221008: ("COM 单元未初始化（CO_E_NOTINITIALIZED）：调用发生在一个没有做过 "
                  "CoInitialize 的线程上。用 com_support.com_initialized() 包住 COM 调用。"),
    -2147023174: ("与 WPS 的连接已断开（RPC_S_SERVER_UNAVAILABLE）：WPS 可能被关闭或崩溃。"
                  "请重新打开 WPS 后点「重新执行」。"),
}


def com_error_hint(exc: BaseException) -> str:
    """把已知的 COM 错误码翻译成可读归因；未知错误返回空串（不臆造）。"""
    code = None
    args = getattr(exc, "args", None)
    if args and isinstance(args[0], int):
        code = args[0]
    if code is None:
        hresult = getattr(exc, "hresult", None)
        if isinstance(hresult, int):
            code = hresult
    return COM_ERROR_HINTS.get(code or 0, "")


def com_flat_block(block: Any) -> list[Any]:
    """把 COM 返回的**二维数组**展平成一维列表（按**实际形状**判定）。

    为什么必须有（本仓真踩过的坑，不是理论）
    ---------------------------------------
    WPS/Excel 的 ``Range.Value2`` 对**一行 N 列**返回 **1×N 二维数组**
    （``((v1, v2, ..., vN),)``）⇒ 直接展平（``list(block)``）会把 N 个值
    压成 **1 个**（每个元素还是元组）⇒ 随后的"按列取值"**全部错位**。

    ⇒ 典型症状（本仓在天气表识别上真踩过）：现象是
    **「工作簿里没有天气表」** —— 一句与真实原因**完全无关**的结论
    （真实原因是"表头被压成了一个值，指纹永远匹配不上"），
    用户会去查文件权限/文件是否损坏，方向完全错。

    ⇒ 四种形状都要认：

    * 标量（单格）      → ``[block]``
    * 一维标量列表      → **原样返回**（已经展平好了）
    * 1×N（一行多列）   → 取**第一行**
    * N×1（一列多行）   → 逐项取**首元素**

    ⚠ **N×1 与 1×N 的判别不能只看"第一个元素是不是元组"**（两者都是元组！）：
    那样会把 N×1 塌成 1 个值 ⇒ **整列只读到第 1 格**。
    ⇒ 判据：**块只有 1 行** ⇒ 1×N（取那一行）；**多行且每行都只有 1 格** ⇒ N×1（逐行取首）。

    ⚠ **单一事实源**（2026-10-23 收口）：此前这段逻辑有**两份**实现
    （``core/weather_sync.py::_com_row`` 与 ``core/chart_rows.py::_com_header_row``
    里的嵌套 ``_flat``），逐字等价、各存一份"形状陷阱"说明
    ⇒ **修一处、漏一处**不会有任何告警（无守卫覆盖二者一致性）
    ⇒ 且两份**同样**把 N×1 塌成 1 个值（各自都不对）
    ⇒ 现统一到本函数，两处调用点都改为**委托**。
    """
    if not isinstance(block, (list, tuple)):
        return [block]
    if not block:
        return []
    rows = list(block)
    # ⚠ **一维标量列表**（无任何一行是序列）⇒ 已经展平好了，**原样返回**。
    #    这一分支是**旧实现在做的事**：旧口径是"首元素不是序列 ⇒ 逐项取首值"，
    #    对 `[1, 2, 3]` 得 `[1, 2, 3]`；若漏掉本分支会**塌成 `[1]`** ⇒ 静默丢数据。
    if not any(isinstance(b, (list, tuple)) for b in rows):
        return rows
    if len(rows) == 1:
        # 只有一行 ⇒ 1×N（取那一行）
        first = rows[0]
        return list(first) if isinstance(first, (list, tuple)) else [first]
    if all(isinstance(b, (list, tuple)) and len(b) == 1 for b in rows):
        # 多行且每行 1 格 ⇒ N×1（一列多行）⇒ 逐行取首元素
        return [b[0] for b in rows]
    first = rows[0]
    return list(first) if isinstance(first, (list, tuple)) else [first]


@contextlib.contextmanager
def com_initialized() -> Iterator[bool]:
    """确保当前线程进入 COM 单元；退出时按引用计数配对释放。

    · COM 不可用（没装 pywin32）时**安静放行**：调用方原有的容错逻辑照旧生效，
      不因为一个兼容性 helper 把程序带崩。
    · 可安全嵌套 —— pythoncom 的 CoInitialize/CoUninitialize 是引用计数式的，
      与 app_window.py 中既有的写法语义一致。
    """
    if not HAS_COM:
        yield False
        return
    inited = False
    # 已初始化过的线程再调 CoInitialize 也可能抛（视 pythoncom 版本），此时按
    # 「视为已就绪」处理；该结论由 inited 布尔**如实传给调用方**（yield inited），
    # 不是被掩盖的失败，故无需留痕。
    with contextlib.suppress(Exception):
        pythoncom.CoInitialize()
        inited = True
    try:
        yield inited
    finally:
        if inited:
            # 引用计数配对释放：失败只是少一次 CoUninitialize（由后续显式释放或
            # 线程退出兜底），不影响 COM 调用本身，故抑制。
            with contextlib.suppress(Exception):
                pythoncom.CoUninitialize()


# 模块导入即安装：所有经 com_support 引入 COM 的链路（run_core / app_window /
# wps_com 等）自动受益。**幂等且无副作用**，重复导入不会重复安装。
ensure_late_binding()
