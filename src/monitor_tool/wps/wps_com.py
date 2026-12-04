"""WPS COM 安全包装 + 日期解析子系统（从 monitor_tool.wps.wps_automation 拆分出的子模块）。

  * _is_com_busy_error / _safe_com_op：通用 COM 调用包装，遇“忙/被拒”时等待 + 清弹窗重试；
  * _to_date / _get_query_date：Excel 日期值解析，用于从天气查询表读取查询日期。

_safe_com_op 在重试清弹窗时需要关闭 WPS 完成态对话框，该能力位于 wps_pdf 子模块；
为避免 wps_com ↔ wps_pdf 形成顶层循环导入，此处仅在函数体内延迟 `from .wps_pdf import
_dismiss_dialog_via_uia`（Python 函数级延迟导入可打破循环）。其余依赖（_try_handle_wps_alert）
来自 wps_window，可顶层导入。
实现下沉自原 monitor_tool.wps.wps_automation.py；聚合层 monitor_tool.wps.wps_automation 继续 re-export 全部符号。
"""
from __future__ import annotations

import contextlib
from datetime import datetime, timedelta

from monitor_tool.core.template_recog import detect_weather_sheet

# 2026-09-02（ADR-3 决策② 例外）：template_recog 是被 core 与 wps 层**共同依赖的
# 纯识别层**（见其模块 docstring 依赖方向定位），允许本模块反向引用；
# 反向引用面以 template_recog 为界，不得再扩大。
from monitor_tool.utils.com_hresult import (
    DISP_E_EXCEPTION,
    E_FAIL,
    RPC_E_CALL_REJECTED,
)

# 【2026-09-06 P2-8】执行期等待缩放：run_core 按 RunConfig.sleep_scale 设置本值
# （0.3=加速已验证等价，1.0=默认），本模块全部等待随之缩放——旧实现仅 run_core
# 侧的 18 处 sleep 接了系数，wps 层等待不随"加速模式"缩放（审查 P2-21）。
# 执行期等待单源（2026-10-07 审查 M3 收口）：缩放系数与实现统一在
# utils.timing，本模块不再各持一份 _SLEEP_SCALE（旧形态靠 run_core 用
# setattr 逐模块下发，是「模块属性作隐藏传参通道」）。
from monitor_tool.utils.timing import scaled_sleep as _ssleep

from .com_guard import (
    ComCallTimeout,
    guard_com_call,
    guard_com_set,
    is_com_object,
    op_timeout,
    raise_if_wedged,
)
from .wps_window import _try_handle_wps_alert

COM_RETRY_MAX = 5

XL_TYPE_PDF = 0          # XlFixedFormatType.xlTypePDF
XL_QUALITY_STANDARD = 0  # XlFixedFormatQuality.xlQualityStandard


def _is_com_busy_error(exc):
    """判断异常是否为 COM「被拒/断开/通用失败」——即 WPS UI 临时忙导致的拒绝。
    注意：E_INVALIDARG(0x80070057) 是参数错误，重试与清弹窗都不可能自愈，
    不得加入本白名单（否则会拖 5 拍重试并附带跨窗口点击副作用）。

    ---------------------------------------------------------------------------
    【2026-10-07 真机取证】白名单成员从 5 个收敛为 3 个 —— 这是**口径收口，不是 bug 修复**

    取证环境：真实 WPS 12.1.0.28488，COM 只读探针，20 余场景 + ctypes 手写
    `IMessageFilter` vtable 经 `ole32.CoRegisterMessageFilter` 注册（返回 S_OK）
    **强行制造真实 STA 忙态**（重载 `Range("A1:ZZ99999").Value` 实测 10.6s/次
    ×3 = 30s 占满 STA）。

    ① **移出 `RPC_E_SERVERCALL_RETRYLATER`（-2147418113）** —— 本文件曾把它当
       "WPS 服务器说稍后重试"，但该值**实际是 0x8000FFFF**，系统消息表权威释义是
       **"Catastrophic failure"（灾难性失败）**，与"忙"毫无关系（真正的权威值是
       0x8001010A = -2147417846）。
    ② **移出 `WPS_E_BUSY_UNVERIFIED`（-2147218612 = 0x80040B4C）** —— **四路取证零证据**：
       WPS 安装目录 2904 个 dll/exe/tlb/ini/xml/dat 扫字面量 0 命中；
       `FormatMessageW` 系统消息表无此码（旧注释声称的 0x8004274C 同样无）；
       公开资料无记录；`git log -S` 溯到基线提交 `0445de5` 是**裸数字、无来源**。
       且 0x80040B4C 落在 OLE/Storage 区，而"忙"属 RPC 区（0x8001xxxx）—— 分区都不对。

    ⚠ **为什么不是把 `RPC_E_SERVERCALL_RETRYLATER` 订正成权威值 -2147417846**：
    那等于引入一个**永不命中的成员**。取证已证明 WPS **服务器侧没有装 IMessageFilter**
    （注册 filter 制造满载忙态后，旁路 **445 次真 Invoke 全部成功、0 次拒绝**，最慢的
    4.586s 是**排队**而非拒绝，filter 回调记录为空）→ 服务器永远不会对客户端说"忙"，
    `RPC_E_SERVERCALL_RETRYLATER`（无论哪个取值）在当前架构下**不可达**。
    保留一个死成员比移出更坏：它会让人误以为"重试路径已覆盖 message filter 场景"，
    从而在真正需要时不去查根因。**若未来改用消息过滤器（IMessageFilter）机制，
    届时再把权威值加回来**——那是有真实触发路径时的正确做法，不是现在。

    ⚠ **移出是零行为差异**（两个值在真机 20 余场景**零次出现**；`_safe_com_op` 的
    「COM 重试」路径在历史日志中亦零次触发）。此处**不得**宣称"修复了 bug"——
    它只是把两处与"忙"无关的取值从判定里摘掉，让白名单回到可解释的口径。
    真正的遗留风险是"忙态到底靠什么码传播"，答案是：**当前架构下 WPS 不传播**。

    **`RPC_E_CALL_REJECTED` 保留**：它是本白名单里**唯一语义正确且取值准确**的成员
    （-2147418111 = 0x80010001，"Call was rejected by callee."）。它也是**未来若改用
    消息过滤器时唯一会真正生效的成员** —— 改动白名单时**不得**顺手删掉它。
    """
    if exc is None:
        return False
    hresult = getattr(exc, "hresult", None)
    if hresult is None:
        args = getattr(exc, "args", None)
        if args and isinstance(args, tuple) and isinstance(args[0], int):
            hresult = args[0]
    if hresult is None:
        return False
    return hresult in (RPC_E_CALL_REJECTED, DISP_E_EXCEPTION, E_FAIL)


def _com_op_name(callable_obj) -> str:
    """取操作的短名用于超时文案（绑定方法取 ``__name__``，其余给通用名）。"""
    name = getattr(callable_obj, "__name__", None)
    if isinstance(name, str) and name and not name.startswith("<"):
        return name
    return "COM 操作"


def _safe_com_op(callable_obj, *args, main_hwnd=None, pid_set=None, **kwargs):
    """通用 COM 调用包装：失败若是“忙/被拒”则等待 + 清弹窗 后重试；其它错直接抛出。
    用于 PDF 导出后 WPS 常残留模态框导致 Save()/Close() 被 RPC_E_CALL_REJECTED 拒绝的情形。

    **超时护栏（W0-3）**：真实 COM 绑定方法经 ``com_guard.guard_com_call`` 在封送后的
    子线程执行，超时 ⇒ 抛 ``ComCallTimeout`` 且**不重试**（重试只会再敲一次已无响应的
    WPS）。非 COM 的假对象/普通可调用对象保持原来的直接调用语义（单测依赖这一点）。

    **wedged 短路**：一旦本轮某次 COM 调用超时，``raise_if_wedged`` 会让本函数在
    **触达 WPS 之前**立即失败 —— 收尾的 Save/Close 不会再各自挂满一个超时周期。
    """
    op = _com_op_name(callable_obj)
    raise_if_wedged(op)
    target = getattr(callable_obj, "__self__", None)
    method = getattr(callable_obj, "__name__", None)

    def _invoke():
        # 真实 COM 绑定方法才走护栏；假对象/普通可调用保持原直接语义。
        # 条件直接写在这里（而不是先算 ``use_guard``）⇒ mypy 能把 ``method``
        # 收窄成 ``str``，避免 ``tuple[Any | None]`` 与签名不符。
        if (target is not None and isinstance(method, str) and method
                and is_com_object(target)):
            return guard_com_call(target, (method,), *args,
                                  timeout=op_timeout(), operation=op, **kwargs)
        return callable_obj(*args, **kwargs)

    return _retry_on_busy(_invoke, op, main_hwnd, pid_set, who="_safe_com_op")


def _retry_on_busy(invoke, op: str, main_hwnd, pid_set, *, who: str):
    """执行一次 COM 操作；失败若为「忙/被拒」则等待 + 清弹窗后重试（有界）。

    【W0-3 收口】``_safe_com_op`` 与 ``_safe_com_setattr`` 共用本循环 —— 两处各抄
    一份的写法已被可观测性守卫抓出（重复的 ``print`` 留痕 ⇒ 新增诊断不可达），
    而且同一语义两处实现迟早漂移。
    """
    # 延迟导入打破 wps_com ↔ wps_pdf 的循环（wps_pdf 已顶层依赖 wps_com）。
    # 注意：COMPLETION_DIALOG_TITLES 必须与 _dismiss_dialog_via_uia 一起在此导入。
    # 历史缺陷（2026-09-02 全检 P0-D）：此处曾只导入函数、漏掉常量，L66 引用时抛
    # NameError，又被紧邻的 `except Exception: pass` 吞掉 —— 于是「清弹窗」这半边
    # 全程静默失效，5 次重试退化为空等，PDF 导出后 Save() 被 RPC_E_CALL_REJECTED
    # 拒绝时无法自愈。切勿把本行改回顶层导入（会形成 wps_com ↔ wps_pdf 循环）。
    from .wps_pdf import COMPLETION_DIALOG_TITLES, _dismiss_dialog_via_uia
    last_exc: BaseException | None = None
    for attempt in range(1, COM_RETRY_MAX + 1):
        try:
            return invoke()
        except ComCallTimeout:
            # 超时不是“忙”——重试只会重复挂死；直接上抛（run_core 会中止本轮）。
            raise
        except Exception as e:
            last_exc = e
            if not _is_com_busy_error(e):
                raise
            if attempt >= COM_RETRY_MAX:
                break
            wait = 0.6 + 0.4 * attempt
            print("[COM 重试 %d/%d] WPS 暂忙（hr=%s），等待 %.1fs 后清理弹窗再试…"
                  % (attempt, COM_RETRY_MAX - 1,
                     getattr(e, "hresult", None) or (e.args[0] if e.args else "?"), wait))
            _ssleep(wait)
            try:
                if main_hwnd is not None:
                    _try_handle_wps_alert(main_hwnd, pid_set)
                # 【2026-09-05 P0】把会话作用域透传下去：否则清弹窗会按标题
                # （「完成/成功」等通用词）命中并关闭**其它应用**的窗口。
                _dismiss_dialog_via_uia(COMPLETION_DIALOG_TITLES,
                                        main_hwnd=main_hwnd, pid_set=pid_set)
            except Exception as e:
                # 不向上抛（清弹窗失败不应中断重试），但必须留痕：
                # 此处静默正是 P0-D 潜伏数轮未被发现的原因。
                print(f"[COM 重试] 清理弹窗失败：{e!r}")
    if last_exc is None:
        # 理论不可达：能走出循环只有「重试耗尽」一条路，而它必然伴随异常赋值
        raise RuntimeError("%s: 重试循环异常退出但无异常对象" % who)
    raise last_exc


def _safe_com_setattr(obj, name, value, *, main_hwnd=None, pid_set=None):
    """设置 COM 属性（带超时护栏与「忙」重试）；用于 ``app.Calculation = ...``。

    与 :func:`_safe_com_op` 同一安全口径：真实 COM 对象走封送护栏，超时不重试；
    非 COM 假对象直接 ``setattr``（单测路径）。
    """
    op = "设置 %s" % name
    raise_if_wedged(op)
    guarded = is_com_object(obj)

    def _set():
        if guarded:
            guard_com_set(obj, (name,), value, timeout=op_timeout(), operation=op)
        else:
            setattr(obj, name, value)

    return _retry_on_busy(_set, op, main_hwnd, pid_set, who="_safe_com_setattr")


def _to_date(v):
    """将单元格值(Excel 日期序列号 / datetime / 字符串) 解析为 date；失败返回 None。

    ⚠ **与 `core/readback.py::_to_date` 同名但不是重复，不要合并**（2026-10-15 复核）：
    本函数收 **COM/WPS 值**（日期列读回**序列号** int/float，故用 1899-12-30 基准）
    + 7 种 strptime 格式，**刻意不用 `_DATE_RE`**；readback 那份收 openpyxl 对象，
    **刻意不认序列号**。取并集会让本函数开始套 `_DATE_RE`、让 readback 把裸数字
    当日期 —— 后者可能改判日期表头行，属扩权而非收敛。
    """
    if v is None:
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, (int, float)):
        try:
            return (datetime(1899, 12, 30) + timedelta(days=float(v))).date()
        except Exception:
            return None
    if isinstance(v, str):
        s = v.strip()
        for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y.%m.%d", "%Y年%m月%d日",
                   "%Y-%m-%d %H:%M:%S", "%m/%d/%Y", "%d/%m/%Y"):
            # B 类：strptime 不匹配抛 ValueError —— 这正是本循环的**正常否定结果**
            #（同一个串依次试 7 种格式），不是异常情况，故只捕 ValueError 而非
            # Exception：格式串是本文件字面量、s 已是 str，其它异常类型都该暴露。
            with contextlib.suppress(ValueError):
                return datetime.strptime(s, fmt).date()
        with contextlib.suppress(ValueError):
            return datetime.strptime(s[:10], "%Y-%m-%d").date()
        return None
    return None


def _get_query_date(wb_summary, weather_name=None):
    """从汇总表天气查询 sheet 读取查询日期(DATE 列首个非空值)，返回 'YYYY.MM.DD'；失败返回 None。

    weather_name 提供时按内容指纹定位（兼容用户把天气表改名）；否则自动探测，
    再回退默认名『天气查询』。"""
    try:
        if weather_name is None:
            weather_name = detect_weather_sheet(wb_summary)
        if not weather_name:
            return None
        ws = wb_summary.Worksheets(weather_name)
        max_col = ws.UsedRange.Columns.Count
        date_col = None
        for c in range(1, max_col + 1):
            hv = ws.Cells(1, c).Value
            if hv is not None and ("日期" in str(hv) or str(hv).strip() == "日期"):
                date_col = c
                break
        if date_col is None:
            return None
        max_row = ws.UsedRange.Rows.Count
        for r in range(2, min(max_row, 500) + 1):
            d = _to_date(ws.Cells(r, date_col).Value)
            if d:
                return d.strftime("%Y.%m.%d")
    except Exception:
        return None
    return None
