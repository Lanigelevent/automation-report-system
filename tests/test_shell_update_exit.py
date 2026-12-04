# -*- coding: utf-8 -*-
"""desktop_shell 的「退出时静默安装」钩子契约（W1-2 · 2026-10-31）。

为什么这条套件必须存在
----------------------
W1-2 的安装链路是**唯一会主动起安装程序**的代码路径（``/SILENT`` 无交互）。
它的失败形态都很安静：

  · 钩子被删/没注册 ⇒ 用户点了「退出时安装」却永远不装（无任何红）；
  · 钩子把异常抛出去 ⇒ 用户关不掉程序，或退出码被改；
  · 在 ``--selftest`` / ``--no-browser`` 里也装 ⇒ 构建验证与调试模式
    **弹出安装器**（破坏性，且自动化里没人看得见）；
  · 把「没有待安装的更新」也刷一条日志 ⇒ 每次正常退出都多一行噪音，
    真正的失败（校验不过/配置失效）反而被淹没。

判据取**行为**（调用/不调用 + 留痕内容），不读源码字面。
真正的「装了什么、怎么验签」由 `web/backend/tests/test_update.py` 守
（下载/双验/三次复核）；本套件只管**外壳这一层**：什么时候触发、绝不添乱。

运行： py -3 tests/test_shell_update_exit.py
"""
from __future__ import annotations

import importlib.util
import sys
import types
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[1]
_SHELL = _ROOT / "web" / "desktop_shell.py"
_SRC = _ROOT / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))


class _Args:
    """``main()`` 里只被本钩子读取的两个开关（其余属性无关）。"""

    def __init__(self, *, selftest: bool = False, no_browser: bool = False):
        self.selftest = selftest
        self.no_browser = no_browser


@pytest.fixture()
def shell(tmp_path, monkeypatch):
    """以 stub 隔离 app 依赖导入 desktop_shell（系统解释器可能没有 flask）。

    与 ``test_desktop_shell_token.py`` 同款做法：stub ``app`` / ``app.config`` /
    ``app.netguard``。``app.updates_download`` **不在这里** —— 各用例自己注入，
    这样「模块导入失败」也能被单独覆盖。
    """
    keys = ("app", "app.config", "app.netguard", "app.updates_download")
    saved = {k: sys.modules.pop(k, None) for k in keys}

    app_mod = types.ModuleType("app")
    cfg = types.ModuleType("app.config")
    cfg.DATA_DIR = tmp_path / "data"
    cfg.STATIC_DIR = tmp_path / "static"
    app_mod.config = cfg
    app_mod.create_app = lambda *a, **k: None

    ng = types.ModuleType("app.netguard")

    def _no_network(*_a, **_k):
        raise RuntimeError("本套件不联网")

    ng.open_guarded = _no_network
    app_mod.netguard = ng

    sys.modules["app"] = app_mod
    sys.modules["app.config"] = cfg
    sys.modules["app.netguard"] = ng
    try:
        spec = importlib.util.spec_from_file_location("desktop_shell", _SHELL)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        yield mod
    finally:
        for k in keys:
            if saved[k] is not None:
                sys.modules[k] = saved[k]
            else:
                sys.modules.pop(k, None)


@pytest.fixture()
def disk_log(monkeypatch):
    """把磁盘留痕换成记录器：本套件绝不往仓库 ``logs/`` 里写测试痕迹。"""
    from monitor_tool.utils import log as monitor_log

    lines: list[str] = []
    monkeypatch.setattr(monitor_log, "_disk_log", lambda msg: lines.append(msg))
    return lines


def _install_fake(monkeypatch, *, result=None, raises=None, on_call=None):
    """注入假 ``app.updates_download``；返回记录调用次数的列表。"""
    calls: list[dict] = []
    module = types.ModuleType("app.updates_download")

    def fake_apply(*, log):
        calls.append({"log": log})
        if on_call is not None:
            on_call(log)
        if raises is not None:
            raise raises
        return result if result is not None else {"applied": False, "reason": "没有待安装的更新"}

    module.apply_pending_at_exit = fake_apply
    monkeypatch.setitem(sys.modules, "app.updates_download", module)
    monkeypatch.setattr(sys.modules["app"], "updates_download", module, raising=False)
    return calls


# --------------------------------------------------------------------------- #
# ① 什么时候**不该**触发
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("kwargs", [
    {"selftest": True},
    {"no_browser": True},
], ids=["selftest", "no-browser"])
def test_skips_non_user_exit_modes(shell, monkeypatch, kwargs):
    """构建验证 / 只起服务的调试模式 ≠ 用户关闭应用 ⇒ 一次都不许调用。"""
    calls = _install_fake(monkeypatch)
    shell._apply_pending_update_on_exit(_Args(**kwargs))
    assert calls == [], "非用户退出路径触发了安装钩子（会弹出无交互安装器）"


# --------------------------------------------------------------------------- #
# ② 正常退出：调用一次、留痕、不改退出码
# --------------------------------------------------------------------------- #
def test_applies_after_normal_close(shell, monkeypatch, disk_log, capsys):
    calls = _install_fake(monkeypatch, result={"applied": True, "version": "2026.11.1"})
    rc = shell._apply_pending_update_on_exit(_Args())
    assert rc is None, "退出钩子不得返回值（更不得改退出码）"
    assert len(calls) == 1
    assert callable(calls[0]["log"])
    out = capsys.readouterr().out
    assert "安装器已启动" in out and "2026.11.1" in out
    assert any("[更新]" in line and "2026.11.1" in line for line in disk_log), disk_log


def test_quiet_when_nothing_staged(shell, monkeypatch, disk_log, capsys):
    """绝大多数退出都「没有待安装」⇒ 不刷屏；但**可执行原因**必须留痕。"""
    _install_fake(monkeypatch, result={"applied": False, "reason": "没有待安装的更新"})
    shell._apply_pending_update_on_exit(_Args())
    assert capsys.readouterr().out == ""
    assert disk_log == []

    _install_fake(monkeypatch, result={"applied": False, "reason": "签名指纹不符"})
    shell._apply_pending_update_on_exit(_Args())
    out = capsys.readouterr().out
    assert "未安装" in out and "签名指纹不符" in out
    assert any("签名指纹不符" in line for line in disk_log), disk_log


# --------------------------------------------------------------------------- #
# ③ 任何异常都只留痕：应用必须关得掉
# --------------------------------------------------------------------------- #
def test_module_import_failure_never_raises(shell, monkeypatch, disk_log, capsys):
    """后端模块起不来（更新功能本身坏了）也不得阻断退出。"""
    monkeypatch.delitem(sys.modules, "app.updates_download", raising=False)
    monkeypatch.delattr(sys.modules["app"], "updates_download", raising=False)
    shell._apply_pending_update_on_exit(_Args())     # 不抛即通过
    out = capsys.readouterr().out
    assert "退出时安装检查失败" in out
    assert any("退出时安装检查失败" in line for line in disk_log), disk_log


def test_apply_exception_never_raises(shell, monkeypatch, disk_log, capsys):
    _install_fake(monkeypatch, raises=RuntimeError("boom"))
    shell._apply_pending_update_on_exit(_Args())
    out = capsys.readouterr().out
    assert "boom" in out and "退出时安装检查失败" in out
    assert any("boom" in line for line in disk_log), disk_log


def test_disk_log_failure_does_not_break_exit(shell, monkeypatch, capsys):
    """留痕写盘失败（logs/ 只读）也不得把退出路径带崩。"""
    from monitor_tool.utils import log as monitor_log

    def boom(_msg):
        raise OSError("disk full")

    monkeypatch.setattr(monitor_log, "_disk_log", boom)
    _install_fake(monkeypatch, result={"applied": True, "version": "2026.11.1"})
    shell._apply_pending_update_on_exit(_Args())     # 不抛即通过
    assert "安装器已启动" in capsys.readouterr().out


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))
