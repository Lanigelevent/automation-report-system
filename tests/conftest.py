# -*- coding: utf-8 -*-
"""测试层「WPS COM 环境缺失」的**受控转换**（2026-10-19，经主理人明确批准）。

背景
----
CI 的 runner 以 **SYSTEM** 账户运行。首跑实测 19 个用例因此 ERROR/FAILED：

    RuntimeError: 无法启动 WPS 表格（已尝试 Ket.Application, ET.Application,
    et.application）：Ket.Application: (-2147221005, '无效的类字符串', …)

⚠ 不是"WPS 没装"：HKCR 里 `Ket.Application` **已注册**。是 WPS 在**非交互的
SYSTEM 会话**里起不来（COM 返回 CO_E_CLASSSTRING）。

为什么必须转换，而不能留着红
----------------------------
按手册口径，环境缺失有两件事都禁止：
  · **禁止假装通过**（warning-only / 记 PASS）；
  · **禁止把环境问题表现得像代码坏了** —— 那会训练人"CI 的红是噪音"，
    最终走向加豁免、整体失效（本仓 K1 首版 27 条命中只有 1 条真，即此剧本）。
正解是**显式 SKIP 并点名定向覆盖**：报告里看得见"未验证"，且说清谁在什么环境下补跑。

判据：两个条件**同时**满足才转换，缺一不可
----------------------------------------
  ① 该用例的失败异常是**生产侧的 WPS-COM 启动失败**（消息含「无法启动 WPS 表格」）；
  ② 一个**独立探测**确认本环境此刻同样派发不了 WPS COM。

第②条是防"把真 COM 回归洗成 skip"：探测能派发成功 ⇒ 说明失败另有原因 ⇒ **保持红**。
⚠ 已接受的残余风险（记录在案）：探测与生产走同一批 ProgID **字面值**（本文件内置一份，
   不从 `constants.PROG_IDS` 导入，以免生产改坏列表时把探测一起带瞎）；
   若将来出现"探测与生产同时失败"的新故障形态，本守卫会把它归类为环境问题。
   这是为让 CI 可达绿而接受的取舍 —— 若认为不可接受，应改为修 runner 环境。

⚠ 这是**放宽门禁**（FAIL→SKIP，RACI #15），2026-10-19 经主理人批准。
  四要素内联进 skip 文案，**不占** `_SKIP_DECLARED`（那只管整文件空转，
  给它登记会立刻命中反向校验判红）。
"""
from __future__ import annotations

import os

# 【§104 轮 · 2026-10-25】环境跳过文案的**单一真源**在 ``tests/_skip_declared.py``
#   ⇒ 本文件不再自己写一份四要素文案（两份各写 ⇒ 必然漂移 ⇒ 守卫判「凭据齐」
#   而实际打印的文案缺标记）。``tests/`` 不是包，故显式把它加进 sys.path。
import sys as _sys

import pytest

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in _sys.path:
    _sys.path.insert(0, _HERE)

from _skip_declared import WPS_COM_ENV_SKIP_MSG  # noqa: E402

# 生产侧报错文案的稳定片段（src/monitor_tool/core/random_inject.py 与 run_core.py）。
# 用**片段**而非整句：两侧文案历史上改过标点，片段比全句稳。
_WPS_FAIL_MARK = "无法启动 WPS 表格"

# 内置 ProgID 候选 —— **刻意不从 constants 导入**：探测必须独立于被测代码，
# 否则生产把 PROG_IDS 改坏时，探测会跟着失败，守卫就把回归洗成"环境问题"。
_PROG_IDS = ("Ket.Application", "ET.Application", "et.application")

# 探测结果按进程缓存：一次会话只真探一次（转换只在有失败时触发，健康机器上零成本）。
_PROBE_CACHE: dict[str, bool] = {}


def is_wps_com_failure(exc: BaseException | None) -> bool:
    """该异常是否属于「WPS COM 启动失败」这一**特定**形态。"""
    if exc is None:
        return False
    msg = str(exc)
    return _WPS_FAIL_MARK in msg and ("无效的类字符串" in msg or "CO_E_CLASSSTRING" in msg
                                      or "-2147221005" in msg)


def wps_com_available() -> bool:
    """独立探测：此刻能否派发到 WPS 表格 COM。

    环境变量 `WPS_COM_GUARD_PROBE` 可强制取值（`available` / `unavailable`），
    **仅供本守卫自己的判别力自检使用**；强制值会原样出现在 skip 文案里
    （`probe=forced-unavailable`），不会伪装成真实探测结果。
    """
    forced = os.environ.get("WPS_COM_GUARD_PROBE", "").strip().lower()
    if forced in ("available", "unavailable"):
        return forced == "available"
    if "ok" in _PROBE_CACHE:
        return _PROBE_CACHE["ok"]
    ok = False
    try:
        import win32com.client  # lazy：无 WPS/pywin32 的机器上当"不可用"
        for prog in _PROG_IDS:
            try:
                app = win32com.client.DispatchEx(prog)
            except Exception:
                continue
            try:
                app.Quit()
            except Exception:
                pass
            ok = True
            break
    except Exception:
        ok = False
    _PROBE_CACHE["ok"] = ok
    return ok


def should_convert_to_skip(exc: BaseException | None) -> bool:
    """判据合取：签名匹配 **且** 独立探测确认环境派发不了。"""
    return is_wps_com_failure(exc) and not wps_com_available()


_SKIP_MSG = WPS_COM_ENV_SKIP_MSG


def convertible_phase(when: str) -> bool:
    """哪些阶段的失败**可以**转换。

    setup 与 call 可转、**teardown 不可转**：
      · setup —— WPS 是在**夹具**里启动的（CI 实测 19 个失败全是 `ERROR at setup`，
        用例根本没走到断言那一步）；
      · call  —— 用例体内直接启动 WPS 的形态；
      · teardown —— 意味着用例**已经跑完**、只是清理失败，是真问题；
        转成 skip 会把"跑过但没收尾干净"洗掉。

    抽成函数是为了能被单测钉住 —— 阶段策略是这套守卫最容易悄悄退化的一处
    （当初第一版只写了 `when == "call"`，结果 CI 上 19 个失败一个都没转）。
    """
    return when in ("call", "setup")


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    """把「环境起不来 WPS」的失败转成显式 skip。

    只改 outcome，不动 item 本身；非目标失败（断言错、其它异常）一律原样红。
    """
    outcome = yield
    rep = outcome.get_result()
    if not convertible_phase(rep.when) or not rep.failed:
        return
    exc = call.excinfo.value if call.excinfo else None
    if not is_wps_com_failure(exc):
        return
    if wps_com_available():
        # 探测能派发 ⇒ 失败不是环境问题 ⇒ 保持红（这是防"洗掉真回归"的那一半判据）
        return
    forced = os.environ.get("WPS_COM_GUARD_PROBE", "").strip().lower()
    probe = "forced-unavailable" if forced == "unavailable" else "real-probe"
    reason = _SKIP_MSG % probe
    rep.outcome = "skipped"
    # skipped 的 longrepr 约定是 (path, lineno, reason) 三元组；给 None 会让 -rs 崩
    rep.longrepr = (str(getattr(item, "path", "") or ""), 0, reason)
    print("\n  SKIP_REASON=wps-com-unavailable probe=%s :: %s" % (probe, item.nodeid))


@pytest.fixture(autouse=True)
def _isolate_monitor_settings(tmp_path, monkeypatch):
    """把所有主套件用例的 ``monitor_tool`` 偏好路径重定向到临时目录。

    根因（2026-12-29 UAT-D 卡死）：``test_gui_logic`` 的恢复路径用例调用了真实
    ``save_settings``，把空壳路径写进仓库 ``config/settings.json``，下一次 GUI
    启动自动加载该路径后弹「读取失败」模态阻塞。单个用例补 monkeypatch 只是治标；
    这里在 conftest 统一隔离模块级 ``SETTINGS_PATH``（仍保留 ``config/settings.json``
    后缀，避免破坏路径语义守卫），让任何测试都不再可能写真实偏好文件。
    """
    src = os.path.join(os.path.dirname(_HERE), "src")
    if src not in _sys.path:
        _sys.path.append(src)
    try:
        from monitor_tool.core import settings as _settings_mod
    except Exception:
        return
    target = tmp_path / "config" / "settings.json"
    monkeypatch.setattr(_settings_mod, "SETTINGS_PATH", str(target))
