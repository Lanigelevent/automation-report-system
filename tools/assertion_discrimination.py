# -*- coding: utf-8 -*-
"""判据判别力核对（**断言级**）：显式站点表 + 运行时注入 + 两端核对。

为什么不是一个门禁守卫
----------------------
它核对的对象是**判据自身**（"这条断言打坏了会不会红"），属**过程判据**，与
`tools/_mutation_pilot.py`（算子级变异）同族。跑一轮约 40 秒，且要起十几个 pytest
子进程 ⇒ 不适合进 `dev.py gate`。

⚠ 因此文件名**刻意不带 `_verify_` 前缀**：`tools/_verify_ci_static_guard_coverage.py`
要求磁盘上每个 `_verify_*.py` 都在 `tools/_guards.toml` 注册，而本工具不进注册表
（进了就会被 `dev.py guards` 当门禁跑）。登记走 `tests/run_all_tests.py::_TOOLS_DECLARED`
的手跑清单 + `dev.py assertions` 子命令。

判据口径（每条站点必须**三件事同时成立**）
------------------------------------------
1. **还原后绿**：未变异时该用例通过（否则"注入后红"毫无意义）；
2. **注入后红**：变异体被导入后该用例失败；
3. **变异确已生效**：`imported.ok` 凭据存在 —— 没有它，`rc=0` 只说明原模块的测试绿，
   与这个变异体无关（"变异没生效"读成"断言没牙"是最坏的一种误判）。

失败特征（逐条如实报，不折算）
------------------------------
* `baseline_red`  还原后就不绿 ⇒ 先怀疑站点写错 / 环境（不是"断言没牙"）
* `survived`      注入后仍绿 ⇒ 该断言无牙，或注入点选错
* `not_imported`  变异未被导入 ⇒ 读数不可归因
* `no_mutation`   注入前后源码相同 ⇒ 工具自身缺陷（改错了 AST 对象），必须报红
* `missing_src`   站点写的源码路径不存在

两条**工具自身**的教训（2026-12-03 §499 首跑踩到，已做成运行期断言）
------------------------------------------------------------------
1. `--basetemp` 的**父目录必须先建**：pytest 用 `mkdir(parents=False)`，父缺 ⇒
   收集期 `FileNotFoundError`，尾巴只写 `1 error`，读起来像"测试本来就红"。
2. 只保留**一棵** AST 树：先 `t = ast.parse(src)` 再 `ast.unparse(tree)` 会让注入
   被静默丢弃（`imported.ok` 照样有）⇒ 本工具在写变异体前断言"注入前后必须不同"。

用法
----
    web/backend/.venv/Scripts/python.exe tools/assertion_discrimination.py
    web/backend/.venv/Scripts/python.exe tools/assertion_discrimination.py --site is_wedged
    web/backend/.venv/Scripts/python.exe tools/assertion_discrimination.py --selftest
"""
from __future__ import annotations

import argparse
import ast
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass

ROOT = pathlib.Path(__file__).resolve().parents[1]
TOOLS = ROOT / "tools"
DEFAULT_TIMEOUT = 300


@dataclass(frozen=True)
class Site:
    """一条被判据化的「断言站点」。

    ``kind``：``return_none``（逐个 return 改 None）/ ``nondet``（制造非确定性）/
    ``drop_print``（删掉含 ``marker`` 的提示打印）/ ``passthrough``（专用注入：拦断代理透传）。
    """

    name: str
    target: str
    source: str
    func: str
    test: str
    kind: str
    marker: str = ""


#: 站点表（来源：§499 逐条验证；每条都在开发日志里有出处）
SITES: tuple[Site, ...] = (
    Site("is_wedged 复位后清态", "monitor_tool.wps.com_guard",
         "src/monitor_tool/wps/com_guard.py", "is_wedged",
         "tests/test_com_guard.py::test_reset_guard_clears_state", "return_none"),
    Site("is_wedged 入口重置", "monitor_tool.wps.com_guard",
         "src/monitor_tool/wps/com_guard.py", "is_wedged",
         "tests/test_com_guard.py::test_run_core_entry_resets_wedged", "return_none"),
    Site("_find_seeded_expr", "monitor_tool.core.run_core",
         "src/monitor_tool/core/run_core_prep.py", "_find_seeded_expr",
         "tests/test_find_open_workbook.py::test_find_seeded_expr_skips_non_string_cells",
         "return_none"),
    Site("parse_limit_spec", "monitor_tool.core.limit_judge",
         "src/monitor_tool/core/limit_judge.py", "parse_limit_spec",
         "tests/test_limit_judge.py::test_n11_lowercase_isnumber_fallback_chain_is_not_judged",
         "return_none"),
    Site("check_macro_lost", "monitor_tool.core.template_recog",
         "src/monitor_tool/core/template_recog.py", "check_macro_lost",
         "tests/test_macro_lost.py::test_reproduce_excel_resave_strip", "return_none"),
    Site("check_macro_current", "monitor_tool.core.template_recog",
         "src/monitor_tool/core/template_recog.py", "check_macro_current",
         "tests/test_macro_lost.py::test_tzfix_and_current_do_not_abort_on_nonexistent_path",
         "return_none"),
    Site("_find_weather_sheet", "monitor_tool.core.weather_sync",
         "src/monitor_tool/core/weather_sync.py", "_find_weather_sheet",
         "tests/test_weather_date_align.py::test_b2_invalidation_forces_rescan_and_negative_is_never_cached",
         "return_none"),
    Site("dtd_safe_bytes 上限", "monitor_tool.utils.xmlguard",
         "src/monitor_tool/utils/xmlguard.py", "dtd_safe_bytes",
         "web/backend/tests/test_property_invariants.py::test_xmlguard_length_limit_is_hard",
         "return_none"),
    Site("dtd_safe_bytes 边界", "monitor_tool.utils.xmlguard",
         "src/monitor_tool/utils/xmlguard.py", "dtd_safe_bytes",
         "web/backend/tests/test_property_invariants.py::test_xmlguard_length_boundary_is_inclusive",
         "return_none"),
    Site("plan_terminations 纯函数", "_wps_quiesce",
         "tests/_wps_quiesce.py", "plan_terminations",
         "tests/test_safe_watchdog.py::test_plan_terminations_is_pure", "nondet"),
    Site("stat_verdict_stability 同输入同结论", "monitor_tool.core.dual_track",
         "src/monitor_tool/core/dual_track.py", "stat_verdict_stability",
         "tests/test_dual_track.py::test_stat_verdict_stability_is_deterministic_and_empty_safe",
         "nondet"),
    Site("跳过留痕点名表", "monitor_tool.core.random_inject",
         "src/monitor_tool/core/random_inject.py", "_iter_random_targets",
         "tests/test_random_inject_write_backend.py::test_iter_random_targets_skips_unsane",
         "drop_print", "跳过 {s}"),
    Site("回退留痕给出具体目录", "monitor_tool.utils.paths",
         "src/monitor_tool/utils/paths.py", "_resolve_base_dir",
         "tests/test_utils_paths.py::test_resolve_base_dir_frozen_unwritable_falls_back_to_appdata",
         "drop_print", "已回退到"),
    Site("K10 排除留痕点名镜像", "monitor_tool.wps.wps_window",
         "src/monitor_tool/wps/wps_window.py", "_get_wps_pids",
         "tests/test_wps_window_behavior.py::test_get_wps_pids_collection",
         "drop_print", "已按进程归属排除"),
    Site("_RecCell.End 透传", "_recording",
         "tests/_recording.py", "<passthrough>",
         "tests/test_recording_proxy.py::test_cache_reuses_cell_proxy_and_passes_through_unknown_attrs",
         "passthrough"),
)

#: 非确定性注入的表达式（按函数名索引）：第 2 次调用起改变返回值
NONDET_EXPR = {
    "plan_terminations": (
        '{"terminate": terminate + ([0] if globals().setdefault("_C", [0]).__setitem__('
        '0, globals()["_C"][0] + 1) or globals()["_C"][0] > 1 else []), "skip": skip}'),
    "stat_verdict_stability": (
        'StabilityReport(stable=(stable if globals().setdefault("_C", [0]).__setitem__('
        '0, globals()["_C"][0] + 1) or globals()["_C"][0] <= 1 else not stable), '
        'first_ok=first_ok, second_ok=second_ok, note=note)'),
}


def _returns(tree: ast.AST, func: str) -> list[ast.Return]:
    """取某函数里所有「返回非 None」的 return（按位置排序），供逐个注入。"""
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == func:
            got = [r for r in ast.walk(node)
                   if isinstance(r, ast.Return)
                   and not (isinstance(r.value, ast.Constant) and r.value.value is None)]
            return sorted(got, key=lambda r: (r.lineno, r.col_offset))
    raise AssertionError("源码里找不到函数 %r" % func)


def _drop_print(tree: ast.AST, func: str, marker: str) -> None:
    """删掉 ``func`` 里「打印语句文本含 marker」的那一句（换成 ``pass``）。

    用于核对**留痕类**判据：把提示删掉，断言必须红；不红就说明它命中的是别处的文案
    （§501 实测：`"排除" in out` 命中的是聚合文案，与 K10 逐进程留痕无关）。
    """
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == func:
            for parent in ast.walk(node):
                for _field, value in ast.iter_fields(parent):
                    if not isinstance(value, list):
                        continue
                    for i, stmt in enumerate(value):
                        if not isinstance(stmt, ast.Expr):
                            continue
                        text = ast.unparse(stmt)
                        if "print" in text and marker in text:
                            value[i] = ast.Pass()
                            return
    raise AssertionError("找不到含 %r 的打印语句（函数 %s）" % (marker, func))


def _break_passthrough(tree: ast.AST) -> None:
    """把 `_RecCell.__getattr__` 的 End 拦断成 None（只动这个类，别动同名方法）。"""
    for cls in ast.walk(tree):
        if isinstance(cls, ast.ClassDef) and cls.name == "_RecCell":
            for fn in cls.body:
                if isinstance(fn, ast.FunctionDef) and fn.name == "__getattr__":
                    fn.body = ast.parse(
                        'if name == "End":\n    return None\n'
                        'return getattr(self._inner, name)').body
                    return
            break
    raise AssertionError("源码里找不到 _RecCell.__getattr__")


def mutate(src: str, site: Site, idx: int) -> str:
    """生成第 ``idx`` 号变异体源码（``idx`` 从 0 起）。

    ⚠ 末尾断言"注入必须改变源码"：这是 §499 那次「改错 AST 对象、注入被静默丢弃」的
    机制化防线 —— 没有它，工具会把"没注入上"读成"断言没牙"。
    """
    tree = ast.parse(src)
    if site.kind == "return_none":
        _returns(tree, site.func)[idx].value = ast.Constant(value=None)
    elif site.kind == "nondet":
        _returns(tree, site.func)[0].value = ast.parse(
            NONDET_EXPR[site.func], mode="eval").body
    elif site.kind == "drop_print":
        _drop_print(tree, site.func, site.marker)
    elif site.kind == "passthrough":
        _break_passthrough(tree)
    else:  # pragma: no cover - 站点表的 kind 只有上面三种
        raise AssertionError("未知 kind：%r" % site.kind)
    out = ast.unparse(tree) + "\n"
    if out == ast.unparse(ast.parse(src)) + "\n":
        raise AssertionError("注入未改变源码（改错了 AST 对象）：%s" % site.name)
    return out


def _run(test: str, workdir: pathlib.Path, mutant: pathlib.Path | None,
         target: str | None, timeout: int, *,
         cwd: pathlib.Path = ROOT, extra_path: str | None = None) -> tuple[int, bool, str]:
    """跑一个 pytest 节点。``mutant`` 非空 ⇒ 用导入钩子换成变异体。

    返回 ``(rc, marker_ok, 尾巴一行)``；``marker_ok`` 证明变异体**真被导入过**。
    """
    # ⚠ 父目录必须先建：pytest 用 mkdir(parents=False)，父缺 ⇒ 收集期 ERROR
    workdir.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    env.pop("PYTEST_ADDOPTS", None)          # 外层注入的 -k/--cov 会改变判定结果
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    args = [sys.executable, "-m", "pytest", test, "-x", "-q",
            "-p", "no:cacheprovider", "--basetemp=" + str(workdir / "bt")]
    marker = workdir / "imported.ok"
    if mutant is not None:
        parts = [str(TOOLS)] + ([extra_path] if extra_path else [])
        env.update(PYTHONPATH=os.pathsep.join(parts), MUTATION_TARGET=str(target),
                   MUTATION_FILE=str(mutant), MUTATION_MARKER=str(marker))
        args += ["-p", "_mutation_import_hook"]
    elif extra_path:
        env["PYTHONPATH"] = extra_path
    try:
        proc = subprocess.run(args, cwd=str(cwd), env=env, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=timeout)
        rc, out = proc.returncode, (proc.stdout or "") + (proc.stderr or "")
    except subprocess.TimeoutExpired:
        return -1, False, "超时 %ds" % timeout
    tail = out.strip().splitlines()[-1] if out.strip() else ""
    return rc, marker.is_file(), tail


def verify_site(site: Site, tmp: pathlib.Path, timeout: int, *,
                base: pathlib.Path = ROOT, cwd: pathlib.Path | None = None,
                extra_path: str | None = None) -> dict:
    """核对一条站点：还原绿 / 注入红 / 变异生效。返回 ``{status, detail}``。

    ``base`` / ``cwd`` / ``extra_path`` 是给 `--selftest` 用的（合成模块在临时目录里）；
    正常核对一律用仓库根。
    """
    cwd = cwd or base
    src_path = base / site.source
    if not src_path.is_file():
        return {"status": "missing_src", "detail": str(site.source)}
    src = src_path.read_text(encoding="utf-8")
    tag = site.name.replace(" ", "_").replace("/", "_")
    base_rc, _m, base_tail = _run(site.test, tmp / ("base_" + tag), None, None, timeout,
                                  cwd=cwd, extra_path=extra_path)
    if base_rc != 0:
        return {"status": "baseline_red", "detail": base_tail}
    attempts = 1 if site.kind in ("passthrough", "drop_print") \
        else len(_returns(ast.parse(src), site.func))
    last = "注入全部未判红"
    for idx in range(attempts):
        workdir = tmp / ("%s_%d" % (tag, idx))
        mutant = workdir / "mutant.py"
        workdir.mkdir(parents=True, exist_ok=True)
        mutant.write_text(mutate(src, site, idx), encoding="utf-8")
        rc, marker_ok, tail = _run(site.test, workdir, mutant, site.target, timeout,
                                   cwd=cwd, extra_path=extra_path)
        if not marker_ok:
            # 钩子没拦截 ⇒ rc 无论绿红都与这个变异体无关（"没生效"读成"没牙"是最坏的误判）
            return {"status": "not_imported",
                    "detail": "变异体未被导入 ⇒ 读数不可归因：%s" % tail}
        if rc == 1:
            return {"status": "ok", "detail": "第 %d/%d 个注入点" % (idx + 1, attempts)}
        last = tail
    return {"status": "survived", "detail": last}


# --------------------------------------------------------------------------- #
# 判别力自检：合成用例四格（有牙 / 无牙 / 未生效 / 基线红）
# --------------------------------------------------------------------------- #
_SELFTEST_MOD = '''
def pick(flag):
    if flag:
        return "ok"
    return None
'''
_SELFTEST_FLAT = '''
def pick(flag):
    return "ok"
'''
_SELFTEST_TEST = '''
from probe_mod import pick


def test_teeth():
    assert pick(True) is not None
'''
_SELFTEST_FLAT_TEST = '''
import flat_mod


def test_flat():
    flat_mod.pick(True)
    assert True          # 恒真：注入不该改变结果 ⇒ 工具必须报 survived
'''
_SELFTEST_RED_TEST = '''
from probe_mod import pick


def test_red():
    assert pick(True) is None   # 基线就红 ⇒ 工具必须报 baseline_red
'''


def selftest() -> int:
    """四格自检：工具的四种结论必须各自成立（注入与放行**双向**）。"""
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="assert_disc_self_"))
    try:
        for name, body in (("probe_mod.py", _SELFTEST_MOD), ("flat_mod.py", _SELFTEST_FLAT),
                           ("test_teeth.py", _SELFTEST_TEST),
                           ("test_flat.py", _SELFTEST_FLAT_TEST),
                           ("test_red.py", _SELFTEST_RED_TEST)):
            (tmp / name).write_text(body, encoding="utf-8")
        cases = [
            ("有牙（注入必红）", Site("teeth", "probe_mod", "probe_mod.py", "pick",
                                  "test_teeth.py::test_teeth", "return_none"), "ok"),
            ("无牙（注入仍绿）", Site("flat", "flat_mod", "flat_mod.py", "pick",
                                  "test_flat.py::test_flat", "return_none"), "survived"),
            ("变异未生效（目标写错）", Site("typo", "probe_mod_typo", "probe_mod.py", "pick",
                                     "test_teeth.py::test_teeth", "return_none"), "not_imported"),
            ("基线就红", Site("red", "probe_mod", "probe_mod.py", "pick",
                          "test_red.py::test_red", "return_none"), "baseline_red"),
            ("源码路径不存在", Site("missing", "probe_mod", "no_such_mod.py", "pick",
                              "test_teeth.py::test_teeth", "return_none"), "missing_src"),
        ]
        bad = 0
        for label, site, want in cases:
            got = verify_site(site, tmp, 120, base=tmp, cwd=tmp,
                              extra_path=str(tmp))["status"]
            ok = got == want
            bad += 0 if ok else 1
            print("  [%s] %-22s 期望 %-12s 实际 %s" %
                  ("OK" if ok else "NG", label, want, got))
        print("  判别力自检：%d/%d" % (len(cases) - bad, len(cases)))
        return 0 if bad == 0 else 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="判据判别力核对（断言级 · 手跑工具）")
    ap.add_argument("--site", default="", help="只跑名字含该子串的站点")
    ap.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT, help="单次 pytest 超时（秒）")
    ap.add_argument("--selftest", action="store_true", help="四格判别力自检（临时目录，不碰仓）")
    args = ap.parse_args(argv)

    try:
        import pytest  # noqa: F401 - 只做可用性探测
    except ImportError:
        print("[SKIP] 当前解释器没有 pytest —— 请用 web/backend/.venv 解释器跑本工具")
        return 2

    print("===== 判据判别力核对（断言级）=====")
    if args.selftest:
        return selftest()

    sites = [s for s in SITES if not args.site or args.site in s.name]
    if not sites:
        print("没有匹配的站点：%r" % args.site)
        return 2
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="assert_disc_"))
    bad: list[str] = []
    try:
        print("  %-30s %-14s %s" % ("站点", "结论", "细节"))
        for site in sites:
            got = verify_site(site, tmp, args.timeout)
            if got["status"] != "ok":
                bad.append("%s：%s" % (site.name, got["status"]))
            print("  %-30s %-14s %s" % (site.name, got["status"], got["detail"][:46]))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    if bad:
        print("\n----- 结果：FAIL（%d/%d 条不成立）-----" % (len(bad), len(sites)))
        for line in bad:
            print("  · " + line)
        return 1
    print("\n----- 结果：PASS（%d/%d 条：还原绿 + 注入红 + 变异确已生效）-----"
          % (len(sites), len(sites)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
