# -*- coding: utf-8 -*-
"""``_safe_com_op`` 的「清弹窗」分支回归（2026-09-02 全检 P0-D）。

背景：``_safe_com_op`` 的唯一存在理由是「PDF 导出后 WPS 残留模态框 →
Save()/Close() 被 RPC_E_CALL_REJECTED（hresult=-2147418111）拒绝 →
等一等、清掉弹窗、再试」。

缺陷：``wps_com.py`` 曾只延迟导入 ``_dismiss_dialog_via_uia``，漏掉了同模块的
``COMPLETION_DIALOG_TITLES``，L66 引用时抛 NameError，又被紧邻的
``except Exception: pass`` 吞掉。结果是这半边全程静默失效——5 次重试退化为
纯空等，弹窗始终没人关，日期列最终不落盘。而「静默」正是它潜伏数轮的原因。

本测试钉死三件事：
  1. 重试路径必须**真实调用**到清弹窗（传入的 titles 非空且含「完成」）；
  2. 清弹窗自身抛异常时必须**留痕**（打印），不得静默 pass；
  3. 【2026-09-05 SEC-01】调用清弹窗时**必须透传会话作用域**（main_hwnd / pid_set）。

第3 条是跨应用误操作的防线：``COMPLETION_DIALOG_TITLES`` 是「完成 / 成功 / done /
success」这类**通用词**，若不做进程归属校验，工具会把用户正在操作的**其它应用**窗口
（如标题含「支付成功」）当成 WPS 弹窗抢焦点并回车关闭。
另附 :func:`test_scope_filter_excludes_other_processes`：直接验证作用域闸门本身，
即「pid 不在集合内 → 一律不允许操作」；并给出**反向对照**（pid 在集合内 → 放行），
防止后续「防过度收紧」的修改把闸门改残。

2026-10-07 追加：忙白名单的**语义口径**守卫
------------------------------------------
新增 :func:`test_busy_whitelist_semantics`及其参数化用例，锁定白名单「**哪些码算忙**」
的判定本身，而不只是「当前有几个成员」—— 后者挡不住「把某个成员换掉」这种改动。

背景：2026-10-07 真机取证（真实 WPS 12.1.0.28488· COM 只读探针 20 余场景 +
ctypes 手写 IMessageFilter 强行制造 STA 忙态）把白名单从 5 个成员收敛为 3 个：

* ``RPC_E_SERVERCALL_RETRYLATER``(-2147418113) → **移出**。该值实际是
  ``0x8000FFFF``，系统消息表权威释义是 "**Catastrophic failure**"（灾难性失败），
  与「忙」毫无关系（真"忙"是 0x80010001 /已保留）。
* ``WPS_E_BUSY_UNVERIFIED``(-2147218612 = 0x80040B4C) → **移出**。四路取证零证据：
  系统消息表无此码、2904 个安装目录文件扫字面量 0 命中、公开资料无记录、
  ``git log -S`` 溯到基线提交 ``0445de5`` 是裸数字无来源。

⚠ 本守卫锁的是**语义口径**（每个码「该不该算忙」），不锁「成员数量」：
数量断言对「换一个等值的码」毫无判别力。这里每条用例都指名具体 hresult 及其理由。

修复时切勿把该导入改回顶层——``wps_pdf.py`` 已顶层依赖 ``wps_com``，
顶层反向导入会形成 ``wps_com ↔ wps_pdf`` 循环。

2026-10-07 迁 pytest（R1 第八批 · 计数型）
-------------------------------------------
原为 `_harness._ok/_bad` 计数式：有 `test_*` 函数、**零 assert**，pytest 路径恒真。

* 14 条 base 全部保留为 assert msg；PASS 文案保留在 docstring。
* 原「第一条不过就 `_bad` + return」的串联全部拆成**多条独立 assert** ——
  原来第一条不过就 return，后面几条**永不检查**（恒真失效形态）。拆开是有意加强。
* `test_dismiss_is_actually_called` 原本在结尾连记**两条** `_ok`
  （作用域透传 + 真实调用）；迁移为两条独立 assert，身份更清楚。
* monkeypatch 的还原从函数内 `finally` 改为 **monkeypatch fixture**：
  断言失败时也保证还原（原来靠 `finally` 也够，但夹具化后与 pytest 生命周期一致）。
"""
import io
import os
import sys
from contextlib import redirect_stdout

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_HERE = os.path.dirname(os.path.abspath(__file__))
for _p in (_ROOT, os.path.join(_ROOT, "src"), _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import pytest  # noqa: E402


class _BusyError(Exception):
    """模拟 WPS 忙导致的 RPC_E_CALL_REJECTED。"""

    hresult = -2147418111


def test_dismiss_is_actually_called(monkeypatch):
    """被拒重试时，必须真实调用到清弹窗，且 titles 非空、含「完成」，并透传会话作用域。

    PASS 文案（迁移前 `_ok` 记录）：
        清弹窗透传会话作用域（SEC-01 跨应用误操作防线）
        重试时真实调用清弹窗（3 次，titles 含「完成」）
    """
    import monitor_tool.wps.wps_com as wc
    import monitor_tool.wps.wps_pdf as wp

    called = []
    scopes = []

    # 桩签名必须接受会话作用域关键字——生产侧已改为透传 main_hwnd / pid_set
    def _fake_dismiss(titles, main_hwnd=None, pid_set=None):
        called.append(list(titles))
        scopes.append((main_hwnd, pid_set))

    monkeypatch.setattr(wp, "_dismiss_dialog_via_uia", _fake_dismiss)
    monkeypatch.setattr(wc, "_try_handle_wps_alert", lambda *a, **k: None)

    state = {"n": 0}

    def flaky():
        state["n"] += 1
        if state["n"] <= 3:
            raise _BusyError()
        return "ok"

    res, raised = None, None
    try:
        res = wc._safe_com_op(flaky, main_hwnd=0x1234, pid_set={100, 200})
    except Exception as e:  # noqa: BLE001
        raised = e

    assert raised is None, "重试后最终成功"        # 局部 raised 带异常
    assert res == "ok", "重试后最终成功"           # 返回值不符
    assert state["n"] == 4, "重试次数"             # 前 3 次抛异常 → 共 4 次调用
    # 前 3 次抛异常 → 应触发 3 次清弹窗
    assert len(called) == 3, "清弹窗被真实调用"    # 若为 0，多半又是 NameError 被吞
    titles = called[0]
    assert titles, "清弹窗 titles 非空"
    assert "完成" in titles, "清弹窗 titles 含「完成」"
    # 【SEC-01】会话作用域必须逐次透传，否则清弹窗会按通用标题误伤其它应用
    assert scopes and all(s == (0x1234, {100, 200}) for s in scopes), \
        "清弹窗透传会话作用域(SEC-01)"              # 局部 scopes 带实传值


def test_scope_filter_excludes_other_processes(monkeypatch):
    """作用域闸门：pid 不在会话集合内 → 不许操作；pid 在集合内 → 放行（反向对照）。

    PASS 文案（迁移前 `_ok` 记录）：
        作用域闸门：排除其它进程 / 放行本会话 / 无作用域时保持原行为
    """
    import monitor_tool.wps.wps_pdf as wp

    monkeypatch.setattr(wp, "_hwnd_pid", lambda hwnd: 999)   # 模拟"其它应用"的窗口
    assert not wp._hwnd_in_scope(0xAAAA, pid_set={100, 200}, main_hwnd=0x1234), \
        "其它进程窗口不得操作(SEC-01)"
    monkeypatch.setattr(wp, "_hwnd_pid", lambda hwnd: 100)   # 模拟本会话 WPS 窗口
    assert wp._hwnd_in_scope(0xBBBB, pid_set={100, 200}, main_hwnd=0x1234), \
        "本会话窗口必须放行（防过度收紧对照）"
    # 未给出作用域时保持原有宽松行为（兼容旧调用，不因该闸门漏收导出对话框）
    monkeypatch.setattr(wp, "_hwnd_pid", lambda hwnd: 999)
    assert wp._hwnd_in_scope(0xCCCC, pid_set=None, main_hwnd=None), \
        "未给作用域时保持原行为"


def test_dismiss_failure_leaves_trace(monkeypatch):
    """清弹窗自身抛异常时必须打印留痕，不得静默 pass，且不中断重试。

    PASS 文案（迁移前 `_ok` 记录）：清弹窗失败时留痕（不静默）
    """
    import monitor_tool.wps.wps_com as wc
    import monitor_tool.wps.wps_pdf as wp

    def _boom(titles, main_hwnd=None, pid_set=None):
        raise RuntimeError("UIA 不可用")

    monkeypatch.setattr(wp, "_dismiss_dialog_via_uia", _boom)
    monkeypatch.setattr(wc, "_try_handle_wps_alert", lambda *a, **k: None)

    state = {"n": 0}

    def flaky():
        state["n"] += 1
        if state["n"] <= 2:
            raise _BusyError()
        return "ok"

    buf = io.StringIO()
    raised = None
    try:
        with redirect_stdout(buf):
            wc._safe_com_op(flaky)
    except Exception as e:  # noqa: BLE001
        raised = e
    assert raised is None, "清弹窗失败不中断重试"      # 局部 raised 带异常

    out = buf.getvalue()
    assert ("清弹窗" in out or "清理弹窗" in out), "清弹窗失败时留痕"   # 局部 out 带尾部输出


def test_non_busy_error_not_retried(monkeypatch):
    """非「忙/被拒」类异常必须立即抛出，不重试、也不清弹窗（避免写类宏重复执行）。

    PASS 文案（迁移前 `_ok` 记录）：非忙类异常立即抛出、不重试、不清弹窗
    """
    import monitor_tool.wps.wps_com as wc
    import monitor_tool.wps.wps_pdf as wp

    called = []
    monkeypatch.setattr(wp, "_dismiss_dialog_via_uia",
                        lambda titles, main_hwnd=None, pid_set=None: called.append(1))

    state = {"n": 0}

    def broken():
        state["n"] += 1
        raise ValueError("宏不存在")

    raised = None
    try:
        wc._safe_com_op(broken)
    except ValueError as e:
        raised = e
    assert isinstance(raised, ValueError), "非忙类异常立即抛出"   # 局部 raised 带异常
    assert state["n"] == 1, "非忙类异常不重试"
    assert not called, "非忙类异常不清弹窗"                       # 局部 called 带调用次数


# ---------------------------------------------------------------------------
# 忙白名单的**语义口径**守卫（2026-10-07 真机取证）
#
# 锁的是「每个 hresult 该不该算忙」这个判定本身，**不是「白名单有几个成员」**——
# 后者对「把某个成员换成另一个等值/近值的码」这种改动零判别力。
# 背景与证据见模块 docstring；权威释义以系统消息表为准。
# ---------------------------------------------------------------------------


def _mk(hr):
    """构造带 hresult 的异常（comtypes 的错误对象就是这种形状）。"""
    e = Exception("COM 0x%08X" % (hr & 0xFFFFFFFF))
    e.hresult = hr
    return e


# (hresult, hex, 期望判定, 理由)
_BUSY_WHITELIST_CASES = [
    (-2147418111, "0x80010001", True,
     "RPC_E_CALL_REJECTED —— 白名单里唯一语义正确且取值准确的成员"
     "（'Call was rejected by callee.'），不得被误删"),
    # ↓ 本轮移出的两个（断言 False 即为「移出」这一决定的守卫）
    (-2147418113, "0x8000FFFF", False,
     "曾被当作'WPS 说稍后重试'，但权威释义是 'Catastrophic failure'"
     "（灾难性失败），与'忙'无关；且 WPS 侧未装 IMessageFilter，"
     "该码在当前架构下不可达 → 已移出"),
    (-2147218612, "0x80040B4C", False,
     "WPS_E_BUSY_UNVERIFIED —— 四路取证零证据（系统消息表无此码 /"
     "安装目录 2904 文件扫字面量 0 命中 / 公开资料无记录 /"
     "git溯源到基线 0445de5 是裸数字）；且落在 OLE/Storage 区而"
     "'忙'属 RPC 区(0x8001xxxx) → 已移出"),
    # ↓ 上一轮结论：真机对永久性错误抛的是权威 DISP_E_EXCEPTION，
    #    **不得**把它订正进白名单（否则永久性错误会被拖满 5 拍重试 + 跨窗口点击）
    (-2147352567, "0x80020009", False,
     "真机实测的永久性错误 hresult（权威 DISP_E_EXCEPTION）——"
     "上一轮已证订正进白名单有害，此处锁死不得命中"),
    # ↓ docstring 明文禁止的
    (-2147024809, "0x80070057", False,
     "E_INVALIDARG —— 参数错误，重试与清弹窗都不可能自愈，"
     "命中会拖 5 拍重试并附带跨窗口点击副作用（docstring 明文禁止）"),
]


@pytest.mark.parametrize("hr,hexcode,expected,reason", _BUSY_WHITELIST_CASES)
def test_busy_whitelist_semantics(hr, hexcode, expected, reason):
    """白名单判定必须符合取证结论的语义口径（逐码指名，不锁成员数量）。"""
    import monitor_tool.wps.wps_com as wc

    got = wc._is_com_busy_error(_mk(hr))
    assert got is expected, \
        "%s (%s) 判定应为 %s —— %s" % (hr, hexcode, expected, reason)


def test_busy_whitelist_reads_args_when_no_hresult_attr():
    """无 ``hresult`` 属性时回退读 ``args[0]``（comtypes 部分错误的形状）。

    这条保证上面的口径断言不是靠 ``hresult`` 属性单通道侥幸成立的。
    """
    import monitor_tool.wps.wps_com as wc

    assert wc._is_com_busy_error(Exception(-2147418111)) is True, \
        "args[0] 回退路径：RPC_E_CALL_REJECTED 应命中"
    assert wc._is_com_busy_error(Exception(-2147418113)) is False, \
        "args[0] 回退路径：0x8000FFFF 不得命中"


def test_busy_whitelist_rejects_non_hresult():
    """拿不到 hresult 时一律False —— 不许把「判不出来」当成「忙」。"""
    import monitor_tool.wps.wps_com as wc

    assert wc._is_com_busy_error(None) is False, "None 不算忙"
    assert wc._is_com_busy_error(Exception("无码错误")) is False, "无 hresult/args[0] 不算忙"
    assert wc._is_com_busy_error(Exception("文本", "非int")) is False, "args[0] 非 int 不算忙"


# ---------------------------------------------------------------------------
# run_all_tests 的退出码契约垫片。
# ⚠ 删掉这段 = 门禁静默失效：`run_all_tests.run_one()` 以子进程跑本脚本并取退出码。
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))

# ---------------------------------------------------------------------------
# 判据补齐（§468）：重试上界 / 无主窗口不清弹窗 / 操作名 / 忙判定形状
# ---------------------------------------------------------------------------
def test_busy_whitelist_handles_empty_args():
    """异常**没有 args** 时必须判"不忙"，而不是下标越界。

    ⚠ `args and isinstance(args, tuple) and isinstance(args[0], int)` 中间那个 `and`
      写成 `or` ⇒ 空 args 时前两项为假、最后一项 `args[0]` 直接 **IndexError** ——
      一个本该返回 False 的判据变成崩溃，且发生在"处理异常"的路径里（异常被二次
      抛出，原始 COM 错误丢失）。
    """
    import monitor_tool.wps.wps_com as wc

    assert wc._is_com_busy_error(Exception()) is False, "空 args 必须判不忙"


def test_com_op_name_rejects_anonymous_and_empty():
    """操作名只接受**可读**的函数名：`<lambda>` / 空名一律退回通用名。

    ⚠ `isinstance(name, str) and name and not name.startswith("<")`：
      `not` 被删 ⇒ `<lambda>` 直接进文案（界面上出现 `<lambda>`）；
      中间 `and` 写成 `or` ⇒ 空名被当成合法名 ⇒ 文案变成「WPS 在「」上超过…」。
    """
    import monitor_tool.wps.wps_com as wc

    def named():
        pass

    assert wc._com_op_name(named) == "named"
    assert wc._com_op_name(lambda: None) == "COM 操作", "匿名函数不得进文案"
    named.__name__ = ""
    assert wc._com_op_name(named) == "COM 操作", "空名不得进文案"


def test_retry_gives_up_after_max_attempts(monkeypatch):
    """重试有界：**最后一次失败后不得再清弹窗/再睡**。

    ⚠ `if attempt >= COM_RETRY_MAX: break` 的 `>=` 写成 `>` ⇒ 循环跑满 5 次后仍
      继续"睡 + 清弹窗"一轮（虽然不再调用业务函数），于是每次真忙都会多一次
      UIA 弹窗清理 —— 那一步本身会抢前台，真机上是可感知的额外干扰。
    """
    import monitor_tool.wps.wps_com as wc
    import monitor_tool.wps.wps_pdf as wp

    alerts: list = []
    sleeps: list = []
    monkeypatch.setattr(wc, "_ssleep", lambda s: sleeps.append(s))
    monkeypatch.setattr(wc, "_try_handle_wps_alert", lambda *a, **k: alerts.append(a))
    monkeypatch.setattr(wp, "_dismiss_dialog_via_uia", lambda *a, **k: None)

    calls = {"n": 0}

    def always_busy():
        calls["n"] += 1
        raise _BusyError()

    with pytest.raises(_BusyError):
        wc._safe_com_op(always_busy, main_hwnd=0x1, pid_set={1})

    assert calls["n"] == wc.COM_RETRY_MAX, "调用次数必须等于上界"
    assert len(alerts) == wc.COM_RETRY_MAX - 1, \
        "最后一次失败后不得再清弹窗（实际 %d 次）" % len(alerts)
    assert len(sleeps) == wc.COM_RETRY_MAX - 1


def test_no_alert_handling_without_main_hwnd(monkeypatch):
    """没有主窗口句柄时**不得**清弹窗（否则按通用标题误伤其它应用）。

    ⚠ `if main_hwnd is not None:` 写成 `is None` ⇒ 恰恰在"不知道主窗口"时去清弹窗，
      而 `_try_handle_wps_alert(None, …)` 的会话归属判据拿不到锚点 —— SEC-01 那条
      "跨应用误操作"防线在这里被绕开。
    """
    import monitor_tool.wps.wps_com as wc
    import monitor_tool.wps.wps_pdf as wp

    alerts: list = []
    monkeypatch.setattr(wc, "_try_handle_wps_alert", lambda *a, **k: alerts.append(a))
    monkeypatch.setattr(wc, "_ssleep", lambda s: None)
    monkeypatch.setattr(wp, "_dismiss_dialog_via_uia", lambda *a, **k: None)

    state = {"n": 0}

    def flaky():
        state["n"] += 1
        if state["n"] == 1:
            raise _BusyError()
        return "ok"

    assert wc._safe_com_op(flaky) == "ok"
    assert alerts == [], "没有主窗口句柄时不得清弹窗（实际 %r）" % (alerts,)


def test_retry_message_reports_hresult_when_args_empty(capsys, monkeypatch):
    """重试日志里的错误码必须是**真实 hresult**，不能退化成 `?`。

    ⚠ `getattr(e, "hresult", None) or (e.args[0] if e.args else "?")` 的 `or` 写成
      `and` ⇒ 有 hresult 时反而取右边（args 为空就给 `?`）⇒ 日志变成
      「WPS 暂忙（hr=?）」，排障时无法判断到底是被拒、还是别的 COM 错误。
    """
    import monitor_tool.wps.wps_com as wc
    import monitor_tool.wps.wps_pdf as wp

    monkeypatch.setattr(wc, "_ssleep", lambda s: None)
    monkeypatch.setattr(wc, "_try_handle_wps_alert", lambda *a, **k: None)
    monkeypatch.setattr(wp, "_dismiss_dialog_via_uia", lambda *a, **k: None)

    with pytest.raises(_BusyError):
        wc._safe_com_op(lambda: (_ for _ in ()).throw(_BusyError()), main_hwnd=0x1)
    out = capsys.readouterr().out
    assert str(_BusyError.hresult) in out, "重试日志必须带真实 hresult（实际：%r）" % out
