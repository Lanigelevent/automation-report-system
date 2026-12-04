"""重构等价性验证：证明「拆分/重构前后行为完全不变」（2026-10-17）。

为什么需要这个工具
------------------
拆分 `_run_rounds` 时我用的判据是行为快照，但那有一个**已知盲区**：
快照的 stdout 是**去重后的关键行**，它会掩盖"某句日志重复次数变了"；
更严重的是，**落在未触发分支里的 print 根本不会被执行** —— 漏搬/改字都看不见。
本工具用两条独立证据补上：

  ① **逐行 stdout 对比**（跑若干真实场景，前后各一次，逐字 diff）——
     证明"走过的路径输出完全相同"，且**不去重**（能抓重复次数变化）；
  ② **AST print 实参多重集对比** —— 与是否执行无关，能抓"未触发分支里的文案漏搬/改字"。

归一化**只做拆分必然引入的事**（临时路径 / 日期 / PID / 备份时间戳 / 墙钟耗时 /
循环变量变参数名）。文案本身一个字都不归一化 —— 改字必须被看见。

用法
----
    # 1) 取重构前的版本（不动当前工作区）
    git worktree add --detach ../_wt_before <old-commit>
    # 2) 对比
    py -3 tools/_verify_refactor_equivalence.py --before ../_wt_before
    # 3) 收工清理
    git worktree remove ../_wt_before --force

    # 判别力自检（证明本工具真的会红）
    py -3 tools/_verify_refactor_equivalence.py --selftest
"""
from __future__ import annotations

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
import ast
import contextlib
import os
import re
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

RESULT_KEYS = ("mode", "rounds_requested", "rounds_done", "appended_dates",
               "stop_reason", "zero_append", "macro_ok", "saved_ok", "rounds_saved",
               "watchdog_exit", "alert_errors", "pdf_exported", "pdf_failed")

SCENARIOS = ("rounds3", "single", "save_fail", "rounds1_grid")

# 拆分/重构后的函数集合（新增阶段函数时在此追加）
# 【§101 行数债轮 · 2026-10-24】单趟执行链搬到 ``core/run_single.py`` ⇒ 它的 5 个
#   定义（_run_single / _drain_alerts / _StageTimer / _update_links_to_summary /
#   _recalc_daily）也纳入本集合。⚠ 本工具现在**扫全部 core 模块**（见 prints_in），
#   所以「这些函数住在哪个文件」不影响比较口径 ⇒ 搬家不会造成假红。
# 【§102 行数债轮 · 2026-10-24】逐轮执行链搬到 ``core/run_rounds.py`` ⇒ 它的
#   函数也纳入本集合。⚠ 本工具**扫全部 core 模块**（见 prints_in）⇒「这些函数住在
#   哪个文件」不影响比较口径 ⇒ 搬家不会造成假红。
# 【§103 行数债轮 · 2026-10-24】会话生命周期搬到 ``core/run_session.py`` ⇒ 它的
#   14 个定义也纳入本集合（会话生命周期 6 个 + 开簿助手 6 个 + _clamp_gen_ints +
#   _readback_target_names）。⚠ 同上：比较口径与「住在哪个文件」无关。
TARGET_FUNCS = {"_run_rounds", "_round_append", "_round_refresh_daily",
                "_round_export_pdf", "_round_pdf_name", "_refresh_weather_for_round",
                "should_intermediate_save", "_maybe_intermediate_save",
                "_run_single", "_drain_alerts", "_StageTimer",
                "_update_links_to_summary", "_recalc_daily",
                "_open_session", "_prepare_execution", "_pre_save_finish",
                "_finalize_session", "_wind_down", "_start_watchdog",
                "_norm_path", "_collect_open_failure_evidence",
                "_diagnose_open_failure", "_find_same_basename_workbook",
                "_find_open_workbook", "_file_is_locked",
                "_clamp_gen_ints", "_readback_target_names"}


# --------------------------------------------------------------------------- #
# 归一化
# --------------------------------------------------------------------------- #
def _norm_line(s: str, tmp: str) -> str:
    s = s.replace(tmp, "<TMP>").replace(tmp.replace("\\", "/"), "<TMP>")
    s = re.sub(r"\b\d{4}-\d{1,2}-\d{1,2}\b", "<DATE>", s)
    # 运行环境本身的非确定性：心跳线程 ident、备份文件时间戳、墙钟耗时
    s = re.sub(r"进程 PID：\{-?\d+\}", "进程 PID：{<PID>}", s)
    s = re.sub(r"\d{8}-\d{6}-\d{6}", "<TS>", s)
    s = re.sub(r"总耗时：\d+\.\d+s", "总耗时：<ELAPSED>", s)
    return s.rstrip()


RENAMES = (
    (re.compile(r"\b_idx\b"), "<IDX>"),
    (re.compile(r"\bidx\b"), "<IDX>"),
    (re.compile(r"\b_appended_date\b"), "<DATEVAR>"),
    (re.compile(r"\bappended_date\b"), "<DATEVAR>"),
)


def _norm_expr(src: str) -> str:
    out = " ".join(src.split())
    for pat, rep in RENAMES:
        out = pat.sub(rep, out)
    return out


# --------------------------------------------------------------------------- #
# ① 逐行 stdout
# --------------------------------------------------------------------------- #
def _dump_script() -> str:
    """在目标版本自己的 src/tests 上跑场景，输出全量可观测面。"""
    return r'''
import contextlib, io, json, sys, re, tempfile
from pathlib import Path
SRC, TESTS = sys.argv[1], sys.argv[2]
sys.path[:0] = [str(Path(SRC).resolve()), str(Path(TESTS).resolve())]
from test_run_core_fake import FakeHooks, _make_files, _run_quiet_res
RESULT_KEYS = %(keys)r
SCENARIOS = %(scen)r

def norm(s, tmp):
    s = s.replace(tmp, "<TMP>").replace(tmp.replace("\\", "/"), "<TMP>")
    s = re.sub(r"\b\d{4}-\d{1,2}-\d{1,2}\b", "<DATE>", s)
    s = re.sub(r"进程 PID：\{-?\d+\}", "进程 PID：{<PID>}", s)
    s = re.sub(r"\d{8}-\d{6}-\d{6}", "<TS>", s)
    s = re.sub(r"总耗时：\d+\.\d+s", "总耗时：<ELAPSED>", s)
    return s.rstrip()

def run_one(case, td):
    tpl, daily = _make_files(Path(td))
    grid = None
    if case == "rounds3":
        kw = dict(template_path=tpl, macro="MF_AppendNextDateColumn", config_values={},
                  sheet_values={}, config_label_map={}, daily_path=daily,
                  export_pdf=True, rounds=3, pdf_mode="com", recalc_mode="full")
        hooks = FakeHooks()
    elif case == "single":
        kw = dict(template_path=tpl, macro="MF_AppendNextDateColumn", config_values={},
                  sheet_values={}, config_label_map={}, daily_path=None,
                  export_pdf=False, rounds=1, pdf_mode="com", recalc_mode="full")
        hooks = FakeHooks()
    elif case == "save_fail":
        kw = dict(template_path=tpl, macro="MF_AppendNextDateColumn", config_values={},
                  sheet_values={}, config_label_map={}, daily_path=None,
                  export_pdf=False, rounds=1, pdf_mode="com", recalc_mode="full")
        hooks = FakeHooks(save_error=PermissionError("模拟保存失败（文件被占用）"))
    else:
        from _fake_book import make_book
        kw = dict(template_path=tpl, macro="MF_AppendNextDateColumn",
                  config_values={"SILENT_MODE": "1", "GEN_PERIODS": "4"},
                  sheet_values={}, config_label_map={}, daily_path=None,
                  export_pdf=False, rounds=1, pdf_mode="com", recalc_mode="full")
        hooks = FakeHooks()
        grid = make_book()
        hooks.wb = grid
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        err, hooks, out, res = _run_quiet_res(**kw, hooks=hooks)
    writes = None
    if grid is not None:
        sheet = hooks.wb._sheets("_WeatherConfig")
        writes = [[sheet.Name, r, c, v] for r, c, v in sheet.writes]
    return dict(case=case, error=type(err).__name__ if err else None,
                macroCalls=list(hooks.macro_calls),
                saved=dict(getattr(hooks, "saved", {})),
                pdfExports=len(getattr(hooks, "pdf_exports", [])),
                directOpens=len(getattr(hooks, "direct_open_calls", [])),
                startAppCalls=getattr(hooks, "start_app_calls", None),
                result=({k: getattr(res, k, None) for k in RESULT_KEYS} if res else None),
                writes=writes,
                stdoutLines=[norm(l, td) for l in out.splitlines()])

for case in SCENARIOS:
    with tempfile.TemporaryDirectory() as td:
        d = run_one(case, td)
        print("=" * 30, case)
        for k in ("error", "macroCalls", "saved", "pdfExports", "directOpens",
                  "startAppCalls", "result", "writes"):
            print("%%-14s %%s" %% (k, json.dumps(d[k], ensure_ascii=False, sort_keys=True)))
        print("-- stdout（%%d 行，逐行不去重）" %% len(d["stdoutLines"]))
        for i, line in enumerate(d["stdoutLines"], 1):
            print("%%04d|%%s" %% (i, line))
''' % {"keys": RESULT_KEYS, "scen": SCENARIOS}


def dump(version_root: Path) -> str:
    """在指定版本的仓库副本上跑场景，返回全量输出文本。"""
    src = version_root / "src"
    tests = version_root / "tests"
    if not (src / "monitor_tool" / "core" / "run_core.py").is_file():
        raise SystemExit("目标版本缺少 src/monitor_tool/core/run_core.py：%s" % version_root)
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False,
                                     encoding="utf-8") as fh:
        fh.write(_dump_script())
        path = fh.name
    try:
        # 【§103 行数债轮 · 2026-10-24】子进程**强制 UTF-8**：
        #   中文 Windows 的管道默认编码是 cp936(GBK) ⇒ 子进程打印「⚠」「―」这类
        #   非 GBK 字符时 UnicodeEncodeError ⇒ **判据整个崩掉**（"崩"与"判红"不可分），
        #   而且崩不崩**取决于调用方的环境**（本仓已因"测试依赖调用环境"栽过两次）。
        #   ⇒ 显式钉 PYTHONIOENCODING / PYTHONUTF8，让本工具**自足**。
        env = dict(os.environ)
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUTF8"] = "1"
        r = subprocess.run([sys.executable, path, str(src), str(tests)],
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace", env=env)
        if r.returncode != 0:
            raise SystemExit("跑场景失败（%s）：\n%s" % (version_root, r.stderr[-2000:]))
        return r.stdout
    finally:
        with contextlib.suppress(OSError):
            os.remove(path)


# --------------------------------------------------------------------------- #
# ② AST print 实参
# --------------------------------------------------------------------------- #
def prints_in(root: Path, funcs: set[str]) -> Counter:
    """在 ``root`` 的**全部 core 模块**里收集这些函数的 print 实参多重集。

    【§101 行数债轮 · 2026-10-24】为什么改成「扫全部 core 模块」：
      拆分会**搬走**函数（原实现只扫 run_core.py）⇒ 搬走后的 print 实参会
      「凭空消失」⇒ 判据会**假红**（说「丢了 print」，其实只是换了文件）。
      ⇒ 两边都扫全部 core 模块 ⇒ 比较的是「这些函数一共打印了什么」，
      **与它们住在哪个文件无关** ⇒ 搬家不假红，而且**更强**：
      搬错文件 / 复制一份 / 漏搬一个分支，都会被看见。
    """
    out: Counter = Counter()
    core_dir = root / "src/monitor_tool/core"
    for f in sorted(core_dir.glob("*.py")):
        try:
            tree = ast.parse(f.read_text(encoding="utf-8"))
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.FunctionDef) or node.name not in funcs:
                continue
            for sub in ast.walk(node):
                if not (isinstance(sub, ast.Call) and isinstance(sub.func, ast.Name)
                        and sub.func.id == "print"):
                    continue
                for arg in sub.args:
                    try:
                        out[_norm_expr(ast.unparse(arg))] += 1
                    except Exception:
                        out["<unparse 失败>"] += 1
    return out


# --------------------------------------------------------------------------- #
# 主流程
# --------------------------------------------------------------------------- #
def _funcs_for(run_core: Path) -> set[str]:
    """本次比较要盯的函数集合。

    【§101 行数债轮 · 2026-10-24】原实现按「该版本是否已拆分」**自动判断形态**
    （拆前只有 ``_run_rounds``，拆后才有阶段函数）—— 那是 2026-10-17 那次拆分的
    过渡设计。现在 ``prints_in`` **两边都扫全部 core 模块** ⇒ 比较口径与
    「这些函数住在哪个文件」无关 ⇒ 形态判断**不再需要**，固定比 TARGET_FUNCS 即可。
    """
    return set(TARGET_FUNCS)


def compare(before_root: Path, after_root: Path) -> int:
    problems: list[str] = []

    # ① 逐行 stdout
    out_b = dump(before_root)
    out_a = dump(after_root)
    if out_b != out_a:
        bl, al = out_b.splitlines(), out_a.splitlines()
        diff = [(i, b, a) for i, (b, a) in enumerate(zip(bl, al)) if b != a]
        if len(bl) != len(al):
            problems.append("stdout 行数不同：%d vs %d" % (len(bl), len(al)))
        for i, b, a in diff[:10]:
            problems.append("stdout 第 %d 行不同：\n    前: %s\n    后: %s" % (i + 1, b, a))
        if len(diff) > 10:
            problems.append("… 另有 %d 行差异" % (len(diff) - 10))
        print("① 逐行 stdout：❌ 有差异（%d 行）" % len(diff))
    else:
        print("① 逐行 stdout：✅ 完全一致（%d 行逐字相同）" % len(out_b.splitlines()))

    # ② AST print 实参（两边都扫**全部 core 模块** ⇒ 与函数住在哪个文件无关）
    pb = prints_in(before_root, _funcs_for(before_root))
    pa = prints_in(after_root, _funcs_for(after_root))
    lost, extra = pb - pa, pa - pb
    if lost or extra:
        for s, n in lost.items():
            problems.append("print 丢失（%d 处）：%s" % (n, s[:160]))
        for s, n in extra.items():
            problems.append("print 新增/改变（%d 处）：%s" % (n, s[:160]))
        print("② AST print 实参：❌ %d 种丢失 / %d 种新增" % (len(lost), len(extra)))
    else:
        print("② AST print 实参：✅ %d 种 / %d 处逐条一致" % (len(pb), sum(pb.values())))

    if problems:
        print("\n==== 判定：❌ 不等价 ====")
        for p in problems:
            print("  · " + p)
        return 1
    print("\n==== 判定：✅ 完全无损（两条独立证据均通过）====")
    print("   · ① 证明「已走过的路径输出相同」；② 证明「未触发分支的日志文案也没漏/没改」")
    return 0


def selftest() -> int:
    """判别力自检：故意改一句日志文案 → 必须判红；不改 → 必须判绿。"""
    bad = 0
    with tempfile.TemporaryDirectory() as td:
        base = Path(td)
        # 造一个"版本目录"：只有 src/ 与 tests/ 的软链副本不够（要能改 run_core）
        import shutil
        ver = base / "before"
        ver.mkdir()
        shutil.copytree(ROOT / "src", ver / "src")
        shutil.copytree(ROOT / "tests", ver / "tests")

        # (a) 未改动 → 应绿
        rc = compare(ver, ROOT)
        print("  [a] 未改动 → rc=%d（期望 0）" % rc)
        if rc != 0:
            bad += 1

        # (b) 改一条**落在未触发分支**的文案（all_switches_off 那条）→ 应红
        rc_file = ver / "src/monitor_tool/core/run_core.py"
        orig = rc_file.read_text(encoding="utf-8")
        rc_file.write_text(orig.replace("全部为关闭，宏按配置跳过了所有表",
                                        "全部为关闭，宏按配置跳过了这些表"), encoding="utf-8")
        rc = compare(ver, ROOT)
        print("  [b] 改一条未触发分支的文案 → rc=%d（期望非 0）" % rc)
        if rc == 0:
            bad += 1
        rc_file.write_text(orig, encoding="utf-8")

    print("\n自检：%s（%d 项异常）" % ("✅ 通过" if bad == 0 else "❌ 失败", bad))
    return 1 if bad else 0


def main() -> int:
    ap = argparse.ArgumentParser(description="重构等价性验证（逐行输出 + AST 文案）")
    ap.add_argument("--before", help="重构前版本的工作区路径（git worktree）")
    ap.add_argument("--after", default=str(ROOT), help="重构后版本（默认当前仓）")
    ap.add_argument("--selftest", action="store_true", help="判别力自检")
    args = ap.parse_args()
    if args.selftest:
        return selftest()
    if not args.before:
        ap.error("需要 --before（或 --selftest）")
    return compare(Path(args.before).resolve(), Path(args.after).resolve())


if __name__ == "__main__":
    sys.exit(main())
