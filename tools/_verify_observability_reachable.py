# -*- coding: utf-8 -*-
"""守卫「可观测性通道真的可达」——专治**假观测**。

为什么需要它
------------
2026-10-16 治理静默异常族时实测到三件事，它们是同一族：

1. **exe 里 `print` 不可见**。两个 PyInstaller spec 都是 ``console=False`` →
   ``sys.stdout is None``，``web/desktop_shell.py`` 再把两个流指向 ``os.devnull``。
   于是仓库里若干「静默异常留痕」（2026-10-15 S14 批次）写的是 ``print`` ——
   **看起来在记日志，实际谁也看不到**。这是本仓红线「假成功」的同族形态：
   代码制造了「已经处理」的表象，而用户侧毫无所获。
2. **onefile 下 ``__file__`` 在 ``_MEI*``**（退出即删）。把日志写进去 = 退出即消失。
   ``desktop_shell.warn_visible`` 曾写 ``Path(__file__).parents[1]/"logs"``，
   而**同一个文件 L116 自己写着**「日志必须落在 %LOCALAPPDATA%，不能放进 _MEI*」——
   实现违反了自己文件里的规矩。
3. 既有守卫 ``tests/test_silent_except_logging.py`` 用 ``capsys`` 断言，
   而 ``capsys`` 捕的是 ``print``。于是它守的正是上面那条**不可达通道** ——
   守卫全绿，而被守的日志用户在 exe 里看不到。

本守卫把「通道可达」变成可断言的契约（静态、确定性、无需启动 exe）：
  ① 交付代码里**不得**新增裸 ``print`` 充当诊断留痕；
  ② 任何 ``logs`` 目录必须来自**可持久**的路径单源，不得由 ``__file__`` 推导；
  ③ ``tests/test_silent_except_logging.py`` 若继续用 ``capsys``，必须在文件里
     显式声明「本守卫覆盖的是 console 通道，exe 侧另由 <谁> 覆盖」——
     免得后人把它的绿灯当成「exe 里也有留痕」。

判别力自检（--selftest）
------------------------
内存注入：新增一处裸 print 诊断、让某处用 __file__ 推导 logs、去掉 capsys 声明，
三者都必须判红。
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
import os
import re
import sys

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROBE_F = os.path.join(PROJECT_ROOT, "web", "desktop_shell.py")

# 交付代码范围（守卫/测试自身不在其内）
DELIVERY_DIRS = ["src", "web/backend/app", "web/desktop_shell.py"]
GUARD_FILE = os.path.join("tests", "test_silent_except_logging.py")

# ① 裸 print 充当诊断留痕：print 里带这些标记即视为「诊断输出」
DIAG_MARKERS = ("留痕", "失败", "异常", "警告", "告警", "降级", "回退", "无法", "超时")
# 明确豁免：这些 print 不是诊断（对照表/调试开关/桥接层自身无日志可用时）
PRINT_EXEMPT_SUBSTR = ("capsys", "verbose", "--selftest")

# ② 不得由 __file__ 推导日志目录（onefile 下 __file__ 在 _MEI*，退出即删）
RE_FILEPATH_LOGDIR = re.compile(r"Path\(__file__\)[^\n]*[\"']logs[\"']")

# 可持久日志目录的**唯一事实源**
PERSISTENT_LOG_SOURCES = ["run_log_path", "_default_run_log_path", "_LOG_BASE"]

# ---- 棘轮基线（2026-10-16 实测）------------------------------------
# 为什么用基线而不是「发现即红」：这 84 处**存量**是历史遗留（多轮「静默异常留痕」
# 都写到了 print，而 print 在 exe 里不可达）。若立刻设为硬门禁，会把整个仓库
# 锁死——任何改动都跑不动本守卫，这与本项目「守卫要能长期活着」的原则冲突。
# 故采与覆盖率棘轮同款的形态：**只许减少，不许新增**。
# 首次全量清理完成后把 BASELINE 清空，本守卫即自动变成硬门禁。
#
# ⚠ 2026-10-19 上调 run_core.py：34 → 43（+9，**放宽棘轮，故必须留痕**）。
#   这 9 处**不是**模板体检预检引入的 —— 已实测：新增的两行 print
#   （`print("⚠ " + _w)` / `print("⚠ 模板体检未执行…")`）都不含 DIAG_MARKERS
#   （留痕/失败/异常/警告/告警/降级/回退/无法/超时），本就不被计数。
#   真实来历：改动前版本（`git show 30561e2:…run_core.py`，模板体检落地之前）
#   就已是 43 处 ⇒ 是更早提交累积的，**本基线自 2026-10-16 起就没人对过账**。
#   为什么没人发现：CI 的 clone 一直间歇性认证失败（GCM 问题，见 TODO §三），
#   本守卫在 CI 里**从未真正执行过**；本地跑 run_all_tests 不含它（它在 CI 步里）。
#   ⇒ 教训同「一个通道坏了，另一个看起来还在工作」：棘轮没有消费者 = 没有棘轮。
#   这 9 处的逐个清理列为待办（TODO §三），清一处即可把基线往下调一格。
#
# 【2026-10-25 · §104 轮 · 前提已变 ⇒ 不做清理】
#   本守卫建立时的**前提**是「exe 里 `print` 不可达（stdout→devnull）⇒ 用 print
#   记的诊断，用户看不到」。**该前提已被 2026-10-06 C1 修复消除**：
#   `web/backend/app/engine.py` 的 `_RunLogTee` + `_TeeRouter`（2026-10-15 S1 改成
#   进程级路由）把**任务期**的 `print` 同时接到**磁盘运行日志**与**SSE 事件流**
#   ⇒ Web 界面「实时日志」**看得见**、运行日志文件里**也有**。
#   ⇒ 实测：2026-10-24 的运行日志里查得到这些「空洞 print」的文本（例：
#     "…保存失败…"）⇒ **它们已经可达**。
#   ⇒ 故**不**把存量 43 处改成 `_disk_log`：`utils/log.py::_disk_log` **只落盘、
#     不进界面** ⇒ 改过去等于**夺走 Web 界面实时日志里的这些行**（用户可见的回退）。
#   ⇒ 本棘轮**保留**：它仍挡住「新增不可达的诊断留痕」（纪律），存量 43 处按
#     「已可达」**有意保留**。若将来要让任务期 print 彻底只走结构化通道，正确
#     做法是**先废掉 stdout 通道**（引擎不再 tee stdout），而不是逐个换
#     `_disk_log` —— 否则就是拿用户可见性换基线数字。
#
# ⚠ 【2026-10-24 · §99 行数债轮】**按文件拆分登记**（总量**不变**，不是新增）：
#   T1 平移链从 ``run_core.py`` 搬到新模块 ``core/run_shift.py``（纯搬移），
#   其中 6 处「空洞 print」随之换了文件 ⇒ 基线 43 → 37 + 6（**总量仍 43，不许增**）。
#   ⇒ 本守卫的棘轮语义**逐字不变**：总量不许增，且**逐文件**也不许增
#     （往 run_shift.py 新加 1 处 ⇒ 7 > 6 ⇒ 判红；变异实证见开发日志 §99）。
#   ⚠ 搬移时**不得**把 print 换成 _disk_log「顺手消掉」：GUI 是靠 stdout 重定向
#     （utils/log_redirect.py::_StampedRedirector）把 print 同时送进「界面日志框」
#     与「日志文件」的，而 _disk_log **只落盘、不进界面** ⇒ 换过去等于把用户可见的
#     运行日志从界面上抹掉 ⇒ 那是**行为变更**，不属于「纯搬移」。
# 【§101 行数债轮 · 2026-10-24】**按文件拆分登记**（总量**不变**，不是新增）：
#   单趟执行链从 ``run_core.py`` 搬到新模块 ``core/run_single.py``（纯搬移），
#   其中 8 处「空洞 print」随之换文件 ⇒ 基线 37 → 29 + 8（**总量 37 不变**）。
HOLLOW_PRINT_BASELINE = {
    "src/monitor_tool/app_window.py": 2,
    "src/monitor_tool/core/com_support.py": 1,
    "src/monitor_tool/core/config_io.py": 1,
    "src/monitor_tool/core/run_core.py": 3,
    # 【§101 行数债轮 · 2026-10-24】单趟执行链搬到 run_single.py ⇒ 8 处空洞 print
    #   随之换文件（run_core 37 → 29、run_single 0 → 8；**总量 37 不变**，不是新增）。
    "src/monitor_tool/core/run_single.py": 8,
    # 【§102 行数债轮 · 2026-10-24】逐轮执行链搬到 run_rounds.py ⇒ 9 处随之换文件
    #   （run_core 29 → 20、run_rounds 0 → 9；**总量 29 不变**，不是新增）。
    "src/monitor_tool/core/run_rounds.py": 9,
    # 【§103 行数债轮 · 2026-10-24】会话生命周期搬到 run_session.py ⇒ 17 处随之换文件
    #   （run_core 20 → 3、run_session 0 → 17；**总量 20 不变**，不是新增）。
    "src/monitor_tool/core/run_session.py": 17,
    "src/monitor_tool/core/run_shift.py": 6,
    "src/monitor_tool/core/settings.py": 2,
    "src/monitor_tool/core/sheet_sync.py": 8,
    "src/monitor_tool/core/template_patch.py": 1,
    "src/monitor_tool/utils/log.py": 3,
    "src/monitor_tool/utils/paths.py": 1,
    "src/monitor_tool/wps/wps_com.py": 1,
    "src/monitor_tool/wps/wps_pdf.py": 9,
    "src/monitor_tool/wps/wps_window.py": 8,
    "web/backend/app/audit.py": 1,
    "web/backend/app/engine.py": 2,
    "web/backend/app/store.py": 3,
    "web/backend/app/tplconfig.py": 1,
    "web/desktop_shell.py": 4,
}


def iter_delivery_files() -> list[str]:
    out: list[str] = []
    for rel in DELIVERY_DIRS:
        p = os.path.join(PROJECT_ROOT, rel)
        if os.path.isfile(p):
            out.append(p)
        elif os.path.isdir(p):
            for dirpath, _dirs, files in os.walk(p):
                for f in files:
                    if f.endswith(".py"):
                        out.append(os.path.join(dirpath, f))
    return sorted(out)


def diag_prints_in_line(rel: str, i: int, line: str) -> list[str]:
    """纯函数：判断单行是否是「用 print 充当诊断留痕」。自检探针直接复用它。"""
    s = line.strip()
    if not (s.startswith("print(") or s.startswith("print (")):
        return []
    if any(m in s for m in DIAG_MARKERS):
        return ["%s:%d  裸 print 充当诊断留痕（exe 内 stdout→devnull，不可达）：%s"
                % (rel, i, s[:80])]
    return []


def check_prints(files: list[str]) -> list[str]:
    bad: list[str] = []
    for f in files:
        rel = os.path.relpath(f, PROJECT_ROOT).replace("\\", "/")
        for i, line in enumerate(open(f, encoding="utf-8").read().splitlines(), 1):
            bad += diag_prints_in_line(rel, i, line)
    return bad


def check_logdir(f: str, text: str) -> list[str]:
    """不得由 __file__ 推导 logs 目录（onefile 下 __file__ 在 _MEI*，退出即删）。

    ⚠ 必须跳过**注释行**：本守卫自己的说明性注释里就会写出
    ``Path(__file__).parents[1] / "logs"`` 作为反例，扫全文必然自我误报
    （初版即栽在这里：改完 desktop_shell 后守卫反而红，根因是命中了新增的注释）。
    """
    bad: list[str] = []
    rel = os.path.relpath(f, PROJECT_ROOT).replace("\\", "/")
    for i, line in enumerate(text.splitlines(), 1):
        s = line.strip()
        if s.startswith("#"):
            continue
        if RE_FILEPATH_LOGDIR.search(line):
            bad.append("%s:%d  用 __file__ 推导 logs 目录 —— onefile 下落在 _MEI*，退出即删；"
                       "须改用 %s" % (rel, i, "/".join(PERSISTENT_LOG_SOURCES)))
    return bad


def check_capsys_declaration(f: str, text: str) -> list[str]:
    """capsys 守卫必须自述它覆盖的是 console 通道。"""
    if "capsys" not in text:
        return []
    if "不可达" in text or "console 通道" in text or "exe" in text:
        return []
    return ["%s  用 capsys 断言 print，但未声明该通道在 exe 内不可达 —— "
            "后人会把这里的绿灯误当成「exe 侧也有留痕」"
            % os.path.relpath(f, PROJECT_ROOT).replace("\\", "/")]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="可观测性通道可达性守卫（反假观测）")
    ap.add_argument("--selftest", action="store_true", help="判别力自检（内存注入，不改磁盘）")
    args = ap.parse_args(argv)

    print("===== _verify_observability_reachable =====")
    files = iter_delivery_files()
    problems: list[str] = []
    for f in files:
        text = open(f, encoding="utf-8").read()
        problems += check_prints([f])
        problems += check_logdir(f, text)

    gf = os.path.join(PROJECT_ROOT, GUARD_FILE)
    gtext = open(gf, encoding="utf-8").read() if os.path.isfile(gf) else ""
    problems += check_capsys_declaration(gf, gtext)

    print("  扫描交付代码 %d 个文件（print 诊断 / logs 目录来源）" % len(files))

    # ---- 棘轮：存量只许减少，不许新增 ----
    hollow = [p for p in problems if "裸 print" in p]
    per_file: dict[str, int] = {}
    for p in hollow:
        per_file[p.split(":")[0]] = per_file.get(p.split(":")[0], 0) + 1
    others = [p for p in problems if "裸 print" not in p]

    regress: list[str] = []
    for rel, n in sorted(per_file.items()):
        base = HOLLOW_PRINT_BASELINE.get(rel, 0)
        if n > base:
            regress.append("%s 空洞诊断留痕 %d 处 > 基线 %d（新增 %d）" % (rel, n, base, n - base))
        elif n < base:
            print("  进步：%s %d → %d（基线 %d）" % (rel, base, n, base))
    for rel, base in sorted(HOLLOW_PRINT_BASELINE.items()):
        if rel not in per_file and base:
            print("  进步：%s %d → 0（基线 %d，已清零）" % (rel, base, base))

    total_now, total_base = sum(per_file.values()), sum(HOLLOW_PRINT_BASELINE.values())
    print("  空洞诊断留痕（print，exe 内不可达）：存量 %d 处，本轮基线 %d 处" % (total_now, total_base))
    if not regress:
        print("  棘轮：未新增（%d 处为待清理的历史存量，清零后本守卫自动转硬门禁）" % total_now)

    problems = regress + others

    if args.selftest:
        # 反向：基线（骨架）覆盖全部存量后，必须零发现。
        # ⚠ 两种起因必须**分开说**：2026-10-19 实测基线 34 vs 实际 43 时，
        #   本行只报一句「规则过宽」，而规则本身 4/4 判别力全过 ——
        #   报错信息把人往完全错的方向引（去改规则，而该做的是核对基线）。
        if regress:
            problems.append(
                "判别力自检失败：棘轮基线未覆盖存量（%d 处超出基线）—— 这是**基线过期**，"
                "不是规则过宽；请核对实际数后上调基线并留痕（见 HOLLOW_PRINT_BASELINE 注释）"
                % len(regress))
        if others:
            problems.append("判别力自检失败：骨架后仍有 %d 条非基线发现（规则过宽）"
                            % len(others))
        probes = [
            ("新增裸 print 诊断",
             lambda: diag_prints_in_line("probe.py", 1, "print('[留痕] 诊断失败：%s' % exc)")),
            ("用 __file__ 推导 logs",
             lambda: check_logdir(PROBE_F, '        _d = _pl.Path(__file__).resolve().parents[1] / "logs"\n')),
            ("capsys 守卫缺自述",
             lambda: check_capsys_declaration(gf, "def t(capsys):\n    print('x')\n")),
        ]
        bad = 0
        for label, fn in probes:
            try:
                r = fn()
            except Exception as exc:                        # noqa: BLE001
                problems.append("判别力自检失败：探针「%s」异常 %r" % (label, exc))
                continue
            if r:
                bad += 1
            else:
                problems.append("判别力自检失败：探针「%s」未判红（规则恒真）" % label)
        # 反向：普通业务 print（无诊断词）不得被判红 —— 防止规则变成「见 print 就红」
        if diag_prints_in_line("probe.py", 1, "print('hello')"):
            problems.append("判别力自检失败：反向探针——无诊断词的普通 print 被误判")
        else:
            bad += 1
        print("  判别力自检：%d/%d 条注入均判红（含 1 条反向不误报）✓" % (bad, len(probes) + 1))

    if problems:
        print("----- 结果：FAIL -----")
        for p in problems:
            print("  FAIL " + p)
        return 1
    print("----- 结果：PASS（诊断留痕通道可达，无 __file__ 推导的日志目录）-----")
    return 0


if __name__ == "__main__":
    sys.exit(main())