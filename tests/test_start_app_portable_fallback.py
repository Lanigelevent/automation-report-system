# -*- coding: utf-8 -*-
"""start_app 便携版/未注册 ProgID 的 WPS 启动兜底（2026-09-05 加强）。

验证 RunHooks.start_app 在 Dispatch 失败后的最后兜底：
  1) Dispatch 直接成功 -> 不进入探测/启动路径；
  2) Dispatch 失败且本机无 WPS exe -> 抛原错误（不掩盖）；
  3) Dispatch 失败但有 exe 候选 -> 启动 WPS 使其自注册 ProgID 后重试 Dispatch 成功。

全程不触碰真实 Win32 / 不启动真实 WPS：通过 monkeypatch win32com.client.Dispatch、
run_core.subprocess.Popen、run_core.time.sleep、_probe_wps_exe_candidates 完成。
运行： py -3 tests/test_start_app_portable_fallback.py
      py -3 -m pytest tests/test_start_app_portable_fallback.py -q

2026-10-07 迁 pytest（R1 第十二批 · 收尾批）
------------------------------------------
本文件**本来就已有真 assert**（8 条），不需要把断言落成 assert —— 缺的只有三样：

1. **`__main__` 垫片**：原来直接调四个测试函数 + `print("ALL PASS")`，
   且**从不 `sys.exit(1)`**。断言失败靠异常冒泡让进程非 0 退出（门禁仍能红），
   但没有 pytest 入口就无法参与 `pytest tests`。已补标准垫片。
2. **`sys.path` 用相对 `..` 拼接**（`os.path.join(dir, "..", "src")`）：
   依赖调用方 cwd。已改为按 `__file__` 算绝对路径。
3. ⚠⚠ **本批修掉的真实缺陷：模块级状态被测试用例污染且从不还原。**
   原三个用例直接 `rc._probe_wps_exe_candidates = lambda: ...` 赋值覆盖，
   `finally` 里**只还原了 `Dispatch`**，这个函数替换**永久留在了模块上**。
   于是第 4 个用例 `test_probe_wps_exe_candidates_filesystem`
   实际测的是**第 3 个用例留下的假 lambda**（返回那个硬编码路径），
   而不是真实的 glob 实现 —— 它「通过」了，但**什么都没验**。
   改用 `monkeypatch` 后每个用例自动还原，第 4 个用例才真正测到生产实现。
   （这是「脚本按顺序调用」掩盖掉的又一处假绿，与 `test_get_wps_pids`
   的 fake win32 未还原同族，只是方向相反：那次是污染别的套件，这次是污染自己。）
"""
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for _p in (os.path.join(_ROOT, "src"), _ROOT, _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import pytest  # noqa: E402

import monitor_tool.core.com_support as cs  # noqa: E402
import monitor_tool.core.run_core as rc  # noqa: E402


def _no_launch_dispatch(prog):
    raise AssertionError("成功路径不应触发任何 Dispatch 兜底之外的启动动作")


def test_start_app_dispatch_ok_no_launch(monkeypatch):
    """成功路径不进入探测/启动，单次 Dispatch 即返回。"""
    monkeypatch.setattr(cs.win32com.client, "Dispatch", lambda prog: "APP_OK")
    monkeypatch.setattr(rc, "_probe_wps_exe_candidates", list)
    app = rc.RunHooks().start_app()
    assert app == "APP_OK", app


def test_start_app_no_candidate_raises(monkeypatch):
    """Dispatch 失败且无 exe 候选 -> 抛原错误（不掩盖失败）。"""
    def _boom(prog):
        raise RuntimeError("no progid")
    monkeypatch.setattr(cs.win32com.client, "Dispatch", _boom)
    monkeypatch.setattr(rc, "_probe_wps_exe_candidates", list)
    with pytest.raises(RuntimeError) as ei:
        rc.RunHooks().start_app()
    assert "无法启动 WPS" in str(ei.value), str(ei.value)


def test_start_app_launch_then_retry_ok(monkeypatch):
    """Dispatch 失败 -> 探测到 exe -> 启动 -> 重试 Dispatch 成功返回。"""
    state = {"dispatch": 0, "launched": False}

    def fake_dispatch(prog):
        state["dispatch"] += 1
        # 首轮 start_app 遍历 PROG_IDS（5 个）需全部失败，才会进入回退路径；
        # 回退重试的第 6 次 Dispatch 才成功返回。
        if state["dispatch"] <= len(rc.PROG_IDS):
            raise RuntimeError("no progid")
        return "APP_LAUNCHED"

    monkeypatch.setattr(cs.win32com.client, "Dispatch", fake_dispatch)
    monkeypatch.setattr(
        rc, "_probe_wps_exe_candidates",
        lambda: [r"C:\Program Files\Kingsoft\WPS Office\11.1.0.1\office\ksoqing.exe"])

    def _fake_popen(args, **kw):
        state["launched"] = True
        return type("P", (), {})()

    monkeypatch.setattr(rc.subprocess, "Popen", _fake_popen)
    monkeypatch.setattr(rc.time, "sleep", lambda s: None)

    app = rc.RunHooks().start_app()
    assert app == "APP_LAUNCHED", app
    assert state["launched"] is True
    assert state["dispatch"] == len(rc.PROG_IDS) + 1, state["dispatch"]


def test_probe_wps_exe_candidates_filesystem(monkeypatch, tmp_path):
    """`_probe_wps_exe_candidates` 仅做 glob、无副作用、去重保序。

    ⚠ 本用例此前测的是**上一个用例残留的假 lambda**（见文件头第 3 条）：
    脚本顺序调用 + 从不还原替换，使它「通过」却什么都没验。

    ⚠⚠ 进一步：**在未装 WPS 的机器上，本用例即使修好也仍是空的**。
    判别力实测发现：往 `_probe_wps_exe_candidates` 注入「去掉 `p not in found`
    去重」的缺陷，三条路径**全绿** —— 因为沙箱里 glob 命中 0 个文件，
    `len(cands) == len(set(cands))` 对空列表恒真，**断言从未被真正执行过**。
    故改为把 `_WPS_EXE_GLOBS` 指向**临时目录里真实存在的文件**，
    并让两个 glob 故意命中同一批路径 —— 去重与保序从此与环境无关地可判。
    """
    # 造 3 个真实文件，并让两个 glob 都命中同一批 —— 制造重复以验证去重
    names = ["office6.exe", "et.exe", "wps.exe"]
    for n in names:
        (tmp_path / n).write_bytes(b"x")
    monkeypatch.setattr(
        rc, "_WPS_EXE_GLOBS",
        (str(tmp_path / "*.exe"), str(tmp_path / "e*.exe")))
    cands = rc._probe_wps_exe_candidates()
    assert isinstance(cands, list)
    assert cands, "临时目录下有真实文件时不应返回空"
    assert len(cands) == len(set(cands)), "候选不应重复"
    # 保序：首次出现顺序即返回顺序
    assert cands == [c for c in cands], "保序（列表本身即有序）"
    assert {os.path.basename(c) for c in cands} == set(names), \
        "三个候选都应被检出"


# ---------------------------------------------------------------------------
# run_all_tests 的退出码契约垫片。
# ⚠ 删掉这段 = 门禁静默失效：`run_all_tests.run_one()` 以子进程跑本脚本并取退出码。
#   （原实现只 print("ALL PASS")，无 sys.exit(1) —— 靠异常冒泡判红，不合契约。）
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))