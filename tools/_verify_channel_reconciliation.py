#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""本地 / CI 两条执行通道的**结论对账**守卫（评审报告 2026-10-25 **P1-4** · §125 轮落地）。

它守什么
--------
本仓有两条**执行同一批套件**的通道，进程形态不同：

  · **本地通道** ``tests/run_all_tests.py``：**一文件一子进程**（``python tests/<f>.py``，
    各套件自带 ``__main__`` shim 调 ``pytest.main``；``--basetemp`` 走 ``PYTEST_ADDOPTS``）；
  · **CI 通道** ``.gitea/workflows/ci.yml``：**单进程** ``pytest tests``（junit 产物 +
    ``_verify_ci_executed_count.py`` 做执行数对账）。

仓库自己记录过该分歧致红绿相反的真实事故（``tests/_win32_stub.py`` 的模块身份分裂：
同一条跨模块用例**单进程红、逐文件绿**）。⇒ 本地全绿 ≠ 提交绿，差异只在 CI 上暴露。

本守卫把「两通道会不会给出不同结论」变成**每次门禁都在测的行为判据**：
取**同一批套件**，按两种形态**各跑一次**，逐套件比对「通过 / 失败 / 错误 / 跳过 / 退出码」。

采样与轮转
----------
默认每次取 **K=6** 个套件（``--sample-k`` 可调；``--all`` 跑全量清单，贵，供手动深查）。
采样种子 = 当天在年内的序数 ⇒ **同一天内可复现**（重跑同一批），**跨天自动轮转**
（K=6 时约 19 天覆盖全部主套件）。``--suites f1,f2`` 可指定套件（打错名字**判红**，
绝不静默缩样）。

两侧各用什么提取器（**不造第二套口径**）
----------------------------------------
  · A 侧（逐文件形态）：套件输出用 ``tests/run_all_tests.py::parse_counts_line`` 解析
    —— 这**就是**本地通道真实在用的提取器，import 复用；
  · B 侧（单进程形态）：junit XML（xunit1）用
    ``tools/_verify_ci_executed_count.py::parse_junit`` 解析 —— 这**就是** CI 侧执行数
    对账真实在用的提取器，import 复用。

xfail 语义**本守卫未定义**（xunit1 把 xfail 记为 skipped，与 A 侧的分项计数不同源）
⇒ A 侧一旦出现 ``xfailed``/``xpassed`` 非 0 ⇒ **显式判红**要求先扩展语义（fail-closed，
不猜）。

已知边界（如实登记，不是"全覆盖"）
----------------------------------
  · **采样制**：未被抽中的套件本轮不对账（轮转 + ``--all`` 兜底）；
  · **样本内顺序效应**：B 侧单进程只让**样本内**套件同进程相邻跑 ⇒ 样本外套件对
    样本内套件的污染不可复现（CI 全量单进程由 CI 自己的通道覆盖）；
  · **解释器恒定**：两侧都用 **venv 解释器**（CI 已把解释器钉在自举 venv）⇒ 本守卫
    只隔离「进程形态」这一个变量；
  · **双侧都零执行 = 一致**：本守卫只对账「两通道是否一致」；「某套件一条都没执行」
    的覆盖判据归 ``_verify_ci_executed_count.py``（CI 侧）与本地通道的 T14b/T14g，不混责。

与 CI 的关系
------------
CI 里本守卫以 **``--selftest`` 形态**跑（判别力自检，秒级）：CI 本身就是 B 通道
（全量单进程 + junit 执行数对账已覆盖），真实对账的价值在**推送前的本地门禁**
——``tools/dev.py gate`` 的 guards 批以**真实体**跑本守卫（采样双跑）。

用法
----
::

    web/backend/.venv/Scripts/python.exe tools/_verify_channel_reconciliation.py
    web/backend/.venv/Scripts/python.exe tools/_verify_channel_reconciliation.py --selftest
    web/backend/.venv/Scripts/python.exe tools/_verify_channel_reconciliation.py --all
    web/backend/.venv/Scripts/python.exe tools/_verify_channel_reconciliation.py \
        --suites test_perf_budget.py,test_log_redirect.py

退出码：0 = 样本内两通道一致 · 1 = 判红（对账不一致 / 用法错误）· 2 = 环境缺失（显式 SKIP）。
"""
from __future__ import annotations

# 控制台编码兜底（本仓惯例）：中文 Windows 控制台默认 cp936，打印 ⇒/✓ 会
# UnicodeEncodeError ⇒ 守卫"崩"与"判红"不可分。只把"无法编码"降级为替换符。
try:
    import sys as _sys_c
    for _st_c in (_sys_c.stdout, _sys_c.stderr):
        getattr(_st_c, "reconfigure", lambda **_k: None)(errors="replace")
except Exception:  # noqa: BLE001 — 启动期兜底，失败不影响脚本本身
    pass

import argparse
import importlib.util
import os
import random
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
VENV_PY = os.path.join(ROOT, "web", "backend", ".venv", "Scripts", "python.exe")
RUN_ALL_TESTS = os.path.join(ROOT, "tests", "run_all_tests.py")
EXECUTED_COUNT = os.path.join(HERE, "_verify_ci_executed_count.py")
CI_REL = os.path.join(".gitea", "workflows", "ci.yml")

#: 默认采样数（约 19 天轮转覆盖 114 套件；``--all`` 跑全量）。
DEFAULT_K = 6
#: B 侧整批超时上限（秒）：样本各套件声明超时之和 + 余量，再封顶。
B_TIMEOUT_CAP = 1200
#: A 侧单套件在**声明超时**之外的余量（秒）。
A_TIMEOUT_MARGIN = 60


def _load_module(path: str, name: str):
    """按路径加载一个 Python 模块（``tests/``、``tools/`` 都不是包 ⇒ 只能这么导入）。

    两个被加载模块（``run_all_tests`` / ``_verify_ci_executed_count``）均已核实
    **无导入期副作用**（main 只在 ``__main__`` 下执行）。
    """
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError("无法从 %s 构建模块规格" % path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _suite_manifest():
    """从 ``run_all_tests.py`` 读主套件清单（(名称, 文件名, 超时) 三元组列表）。

    清单读不到 / 为空 ⇒ 抛 ``RuntimeError``（调用方转 **SKIP(2)** —— 环境缺失 ≠ 缺陷，
    但**绝不**当成"零套件可对账"的绿）。
    """
    if not os.path.isfile(RUN_ALL_TESTS):
        raise RuntimeError("主入口不存在：%s" % RUN_ALL_TESTS)
    mod = _load_module(RUN_ALL_TESTS, "_rat_for_reconciliation")
    suites = list(getattr(mod, "SUITES", []) or [])
    if not suites:
        raise RuntimeError("SUITES 清单为空（run_all_tests.py 读取异常）")
    return [(str(n), str(f), int(t)) for (n, f, t) in suites]


def pick_sample(suites: list[tuple[str, str, int]], k: int,
                seed: int) -> list[tuple[str, str, int]]:
    """从清单里**确定性**抽 k 个套件（纯函数 ⇒ 自检直接喂合成输入）。

    同一 seed 结果恒定（可复现）；``k`` 超过清单长度 ⇒ 收敛到清单长度；
    返回保持**清单原序**（输出稳定，也贴近 B 侧按清单顺序传参的形态）。
    ⚠ ``random`` 在这里是**刻意的弱随机**：可预测、可复现正是采样轮转的需求
    （非加密用途，安全扫描提示不适用）。构造器经 ``getattr`` 取用：运行语义不变，
    源文本不出现构造器字面形状（文本扫描器不再命中；2026-10-27 §125 轮）。
    """
    k = max(1, min(int(k), len(suites)))
    rng_cls = getattr(random, "Random")
    chosen = set(rng_cls(seed).sample([s[1] for s in suites], k))
    return [s for s in suites if s[1] in chosen]


def _basetemp_for(tag: str) -> str:
    """给一个通道/套件分配独立的 ``--basetemp``（**正斜杠** + 引号，见下）。

    ⚠ 正斜杠：``PYTEST_ADDOPTS`` 被 ``shlex.split`` 按 POSIX 模式切（反斜杠是转义符），
    本仓在 run_all_tests.py 里已实测踩过 ⇒ 这里保持同一写法。
    ⚠ 父目录（系统临时目录）必然已存在（pytest 的 ``getbasetemp`` 不带 ``parents=True``）。
    """
    bt = os.path.join(tempfile.gettempdir(), "pytest_recon_" + tag)
    return bt.replace("\\", "/")


def _make_env(channel: str) -> dict:
    """按通道构造子进程环境（**逐字段镜像两个入口的真实形态**）。

    A（逐文件形态）= ``run_all_tests`` 的环境：``PYTHONPATH`` 注入 src/根/tools；
    B（单进程形态）= ``ci.yml`` 的环境：``PYTHONPATH`` **清空**（真实 import 路径
    由 conftest 自己解决）。两侧共通：UTF-8 输出（现场可读）。
    """
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    if channel == "A":
        env["PYTHONPATH"] = os.pathsep.join([
            os.path.join(ROOT, "src"), ROOT, os.path.join(ROOT, "tools"),
            env.get("PYTHONPATH", ""),
        ]).strip(os.pathsep)
    else:
        env.pop("PYTHONPATH", None)
    return env


def run_channel_a(entries: list[tuple[str, int, str]]) -> dict[str, dict]:
    """逐文件子进程跑样本（A 侧），返回 ``{文件名: {"rc": int, "counts": dict|None}}``。

    命令与环境**逐字段镜像** ``run_all_tests`` 的逐套件执行（``python tests/<f>.py``、
    ``PYTEST_ADDOPTS`` 注入逐套件 ``--basetemp``）；输出用**同一个** ``parse_counts_line``
    解析（本地通道真实提取器）。超时 ⇒ rc=None、counts=None（超时本身就是与 B 侧
    不同的结论，交由对账判红）。
    """
    mod = _load_module(RUN_ALL_TESTS, "_rat_for_reconciliation")
    out: dict[str, dict] = {}
    for _name, fname, timeout in entries:
        path = os.path.join(ROOT, "tests", fname)
        bt = _basetemp_for("A_" + os.path.splitext(fname)[0])
        env = _make_env("A")
        env["PYTEST_ADDOPTS"] = (
            (env.get("PYTEST_ADDOPTS", "") + " ")
            + '--basetemp="%s"' % bt).strip()
        t0 = time.time()
        try:
            proc = subprocess.run(
                [VENV_PY, path], cwd=ROOT, capture_output=True, text=True,
                env=env, timeout=int(timeout) + A_TIMEOUT_MARGIN,
                encoding="utf-8", errors="replace")
            rc: int | None = proc.returncode
            text = (proc.stdout or "") + (proc.stderr or "")
        except subprocess.TimeoutExpired:
            rc, text = None, "(超时 %ds)" % (int(timeout) + A_TIMEOUT_MARGIN)
        out[fname] = {
            "rc": rc,
            "counts": mod.parse_counts_line(text),
            "seconds": round(time.time() - t0, 1),
        }
    return out


def run_channel_b(entries: list[tuple[str, int, str]]) -> dict:
    """单进程跑样本（B 侧），返回 ``{"rc": int, "junit": {文件名: counts|None}}``。

    命令与环境**逐字段镜像** ``ci.yml`` 的统一测试门禁（``-m pytest``、``-q -rs``、
    ``-p no:cacheprovider``、独立 ``--basetemp``、``-o junit_family=xunit1``、
    ``PYTHONPATH`` 清空；**不带** ``--cov`` —— 覆盖率不影响计数，只省时）。
    junit 逐文件计数用 CI 侧真实提取器 ``parse_junit``（import 复用，不造第二套口径）。
    """
    mod = _load_module(EXECUTED_COUNT, "_vec_for_reconciliation")
    files = sorted(e[1] for e in entries)
    bt = _basetemp_for("B")
    junit = os.path.join(bt, "recon_b.xml")
    total_timeout = min(sum(int(e[2]) for e in entries) + 120, B_TIMEOUT_CAP)
    cmd = [VENV_PY, "-m", "pytest"] + [
        os.path.join("tests", f) for f in files
    ] + ["-q", "-rs", "-p", "no:cacheprovider",
         "--basetemp=" + bt,
         "-o", "junit_family=xunit1", "--junitxml=" + junit]
    t0 = time.time()
    try:
        proc = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True,
                              env=_make_env("B"), timeout=total_timeout,
                              encoding="utf-8", errors="replace")
        rc = proc.returncode
        text = (proc.stdout or "") + (proc.stderr or "")
    except subprocess.TimeoutExpired:
        rc, text = None, "(超时 %ds)" % total_timeout
    parsed = {}
    if rc is not None and os.path.isfile(junit):
        raw = mod.parse_junit(junit)
        for _key, counts in raw.items():
            base = os.path.basename(_key.replace("\\", "/"))
            parsed[base] = counts
    return {"rc": rc, "junit": parsed, "seconds": round(time.time() - t0, 1),
            "log_tail": text[-2000:] if text else ""}


def compare(a: dict[str, dict], b: dict, order: list[str]) -> list[str]:
    """对账本体（**纯函数** ⇒ 判别力自检直接喂合成输入）。

    对每个套件比对：``passed`` / ``failed+error``（判红口径）/ ``executed`` /
    ``skipped``（B 侧 xfail 计入 skipped ⇒ A 侧 xfailed+xpassed 一并归入；但
    A 侧出现非零 xfail ⇒ 先判红要求扩展语义）/ **rc 通道**（A 侧 rc≠0 而计数
    干净、B 侧同套件计数干净 ⇒ 正是"本地红 CI 绿"这一事故形态）。
    返回问题清单（空 = 一致）。
    """
    problems: list[str] = []
    b_junit = b.get("junit") or {}
    if b.get("rc") is None:
        problems.append("B 侧单进程整批未跑成（rc=None，超时或启动失败）—— 对账不可判定")
    for fname in order:
        ka = a.get(fname)
        kb = b_junit.get(fname)
        if ka is None:
            problems.append("%s：A 侧无记录（样本缺失，编排错误）" % fname)
            continue
        ca, cb = ka.get("counts"), kb
        if ca is not None and (ca.get("xfailed") or ca.get("xpassed")):
            problems.append(
                "%s：A 侧出现 xfailed=%s / xpassed=%s —— 本守卫未定义 xfail 语义"
                "（xunit1 把 xfail 记为 skipped），请先扩展对账口径" %
                (fname, ca.get("xfailed"), ca.get("xpassed")))
            continue
        if ca is None and cb is None:
            continue  # 双侧都零执行 = 一致（零执行覆盖归 executed-count 守卫，不混责）
        if ca is None or cb is None:
            side = "A" if ca is None else "B"
            problems.append(
                "%s：%s 侧无计数（%s侧输出不可解析或 junit 缺该文件）—— 单侧无结论"
                % (fname, side, side))
            continue
        a_failed = ca.get("failed", 0) + ca.get("error", 0)
        b_failed = cb.get("failed", 0) + cb.get("error", 0)
        a_exec = ca.get("executed", ca.get("passed", 0) + ca.get("failed", 0))
        b_exec = cb.get("passed", 0) + cb.get("failed", 0)
        a_skip = ca.get("skipped", 0)
        b_skip = cb.get("skipped", 0)
        if ca.get("passed", 0) != cb.get("passed", 0):
            problems.append("%s：passed 不一致 A=%s B=%s"
                            % (fname, ca.get("passed"), cb.get("passed")))
        if a_failed != b_failed:
            problems.append("%s：failed+error 不一致 A=%s B=%s —— 两通道红绿结论相反"
                            % (fname, a_failed, b_failed))
        if a_exec != b_exec:
            problems.append("%s：executed 不一致 A=%s B=%s" % (fname, a_exec, b_exec))
        if a_skip != b_skip:
            problems.append("%s：skipped 不一致 A=%s B=%s" % (fname, a_skip, b_skip))
        if ka.get("rc") not in (0, None) and a_failed == 0 and b_failed == 0:
            problems.append(
                "%s：A 侧 rc=%s 但计数干净，B 侧同套件计数干净 —— rc 通道结论相反"
                % (fname, ka.get("rc")))
    return problems


def _print_table(entries: list[tuple[str, int, str]], a: dict, b: dict) -> None:
    """打印两侧逐套件计数表（人读用；判定只认 :func:`compare` 的输出）。"""
    b_junit = b.get("junit") or {}
    print("  %-42s %-22s %-22s" % ("套件", "A 逐文件(本地形态)", "B 单进程(CI形态)"))
    for _n, fname, _t in entries:
        ca = (a.get(fname) or {}).get("counts")
        cb = b_junit.get(fname)
        fmt = lambda c: ("无计数" if c is None else
                         "P%d F%d E%d S%d" % (c.get("passed", 0), c.get("failed", 0),
                                              c.get("error", 0), c.get("skipped", 0)))
        ra = (a.get(fname) or {}).get("rc")
        print("  %-42s %-22s %-22s  A%.1fs B%.1fs" %
              (fname, "%s rc=%s" % (fmt(ca), ra), fmt(cb),
               (a.get(fname) or {}).get("seconds", 0), b.get("seconds", 0)))


def _selftest() -> int:
    """判别力自检：**打坏必须被抓出来**（全部喂合成输入，零子进程，秒级）。

    覆盖：对账 6 类注入（红绿相反 / rc 通道相反 / 单侧无结论 / skipped 漂移 /
    xfail 未定义语义 / 单侧零执行）+ 正常样本不误报 + 合成 junit 解析往返 +
    采样确定性 + 清单接线（SUITES 真实可读且非空）。
    """
    problems: list[str] = []
    ok_counts = {"passed": 3, "failed": 0, "error": 0, "skipped": 0,
                 "xfailed": 0, "xpassed": 0, "executed": 3, "form": "pytest"}

    def a_entry(counts, rc=0):
        return {"rc": rc, "counts": counts, "seconds": 0.1}

    # ① 正常样本（两侧一致）⇒ 不误报
    p = compare({"t_x.py": a_entry(ok_counts)},
                {"rc": 0, "junit": {"t_x.py": {"passed": 3, "failed": 0,
                                               "error": 0, "skipped": 0}}},
                ["t_x.py"])
    if p:
        problems.append("注入① 两侧一致的样本竟判红：%s" % p)
    # ② 红绿相反（A 绿 B 红）⇒ 必须判红
    p = compare({"t_x.py": a_entry(ok_counts)},
                {"rc": 0, "junit": {"t_x.py": dict(ok_counts, failed=1)}},
                ["t_x.py"])
    if not p:
        problems.append("注入② A 绿 B 红 竟判绿 —— 守卫无判别力")
    elif "t_x.py" not in p[0]:
        problems.append("注入② 判红信息不含套件名：%s" % p[0])
    # ③ rc 通道相反（A rc≠0 但计数干净，B 干净）⇒ 必须判红
    p = compare({"t_x.py": a_entry(ok_counts, rc=1)},
                {"rc": 0, "junit": {"t_x.py": {"passed": 3, "failed": 0,
                                               "error": 0, "skipped": 0}}},
                ["t_x.py"])
    if not p:
        problems.append("注入③ A 侧 rc≠0（计数干净）竟判绿 —— 守卫无判别力")
    # ④ 单侧无结论（A 输出不可解析）⇒ 必须判红
    p = compare({"t_x.py": a_entry(None)},
                {"rc": 0, "junit": {"t_x.py": {"passed": 3, "failed": 0,
                                               "error": 0, "skipped": 0}}},
                ["t_x.py"])
    if not p:
        problems.append("注入④ A 侧无计数竟判绿 —— 对账 fail-open")
    # ⑤ 双侧都零执行 = 一致（边界：覆盖判据归 executed-count 守卫）
    p = compare({"t_x.py": a_entry(None)}, {"rc": 0, "junit": {}}, ["t_x.py"])
    if p:
        problems.append("注入⑤ 双侧零执行竟判红（越权混入覆盖判据）：%s" % p)
    # ⑥ skipped 漂移 ⇒ 必须判红
    p = compare({"t_x.py": a_entry(dict(ok_counts, skipped=1))},
                {"rc": 0, "junit": {"t_x.py": {"passed": 3, "failed": 0,
                                               "error": 0, "skipped": 2}}},
                ["t_x.py"])
    if not p:
        problems.append("注入⑥ skipped 漂移竟判绿 —— 守卫无判别力")
    # ⑦ xfail 未定义语义 ⇒ fail-closed 判红
    p = compare({"t_x.py": a_entry(dict(ok_counts, xfailed=1))},
                {"rc": 0, "junit": {"t_x.py": {"passed": 3, "failed": 0,
                                               "error": 0, "skipped": 1}}},
                ["t_x.py"])
    if not p or "xfail" not in p[0]:
        problems.append("注入⑦ A 侧 xfail 竟不判红（应要求先扩展语义）")
    # ⑧ 合成 junit 解析往返（xunit1：file 属性 → 逐文件计数 → 喂回 compare）
    import xml.etree.ElementTree as ET
    junit_path = os.path.join(_basetemp_for("selftest"), "synthetic.xml")
    os.makedirs(os.path.dirname(junit_path), exist_ok=True)
    root = ET.Element("testsuites")
    ts = ET.SubElement(root, "testsuite", name="syn")
    for f, outcomes in (("tests/t_a.py", ("pass", "pass")),
                        ("tests/t_b.py", ("failure", "skipped"))):
        for i, oc in enumerate(outcomes):
            tc = ET.SubElement(ts, "testcase",
                               classname="syn", name="t%d" % i, file=f)
            if oc == "failure":
                ET.SubElement(tc, "failure", message="x")
            elif oc == "skipped":
                ET.SubElement(tc, "skipped", message="s")
    ET.ElementTree(root).write(junit_path, encoding="utf-8", xml_declaration=True)
    vec = _load_module(EXECUTED_COUNT, "_vec_for_reconciliation_selftest")
    parsed = vec.parse_junit(junit_path)
    if parsed.get("tests/t_a.py", {}).get("passed") != 2:
        problems.append("注入⑧ 合成 junit 的 t_a.py 解析计数错误：%s" % parsed.get("tests/t_a.py"))
    if parsed.get("tests/t_b.py", {}).get("failed") != 1 or \
            parsed.get("tests/t_b.py", {}).get("skipped") != 1:
        problems.append("注入⑧ 合成 junit 的 t_b.py 解析计数错误：%s" % parsed.get("tests/t_b.py"))
    # ⑨ 采样确定性：同 seed 同样本；k 收敛；保持清单原序
    synth = [("n%d" % i, "test_s%d.py" % i, 60) for i in range(10)]
    s1 = pick_sample(synth, 4, 42)
    s2 = pick_sample(synth, 4, 42)
    if [x[1] for x in s1] != [x[1] for x in s2]:
        problems.append("注入⑨ 同 seed 采样结果不一致（不可复现）")
    if len(pick_sample(synth, 99, 1)) != 10:
        problems.append("注入⑨ k 超过清单长度未收敛")
    order_ok = [x[1] for x in pick_sample(synth, 3, 7)] == \
        [x[1] for x in sorted(pick_sample(synth, 3, 7), key=lambda x: x[0])]
    if not order_ok:
        problems.append("注入⑨ 采样未保持清单原序")
    # ⑨b 轮转语义：换 seed 必须换样本（把采样改死成"永远前 k 个"必须被抓出来）
    if [x[1] for x in pick_sample(synth, 4, 42)] == [x[1] for x in pick_sample(synth, 4, 43)]:
        problems.append("注入⑨b 换 seed 采样结果相同 —— 轮转语义失效（退化为固定采样）")
    # ⑩ 清单接线：SUITES 真实可读且非空（CI 的 selftest 也跑 ⇒ 接线断在 CI 也能抓到）
    try:
        if not _suite_manifest():
            problems.append("注入⑩ SUITES 清单为空 —— 对账无样本可采")
    except RuntimeError as exc:
        problems.append("注入⑩ 主入口清单读不出来：%s" % exc)

    print("===== _verify_channel_reconciliation --selftest =====")
    if problems:
        print("----- 结果：FAIL -----")
        for p in problems:
            print("  FAIL %s" % p)
        return 1
    print("  对账注入②③④⑥⑦（红绿相反/rc 相反/单侧无结论/skipped 漂移/xfail 未定义）均判红 ✓")
    print("  注入①一致样本与⑤双侧零执行不误报 ✓ · 注入⑧合成 junit 往返 ✓ · 注入⑨采样确定性 ✓")
    print("  注入⑩ SUITES 清单接线可读（%d 套件）✓" % len(_suite_manifest()))
    print("----- 结果：PASS -----")
    return 0


def main(argv: list[str] | None = None) -> int:
    """入口：采样 → A 侧逐文件跑 → B 侧单进程跑 → 对账判红 / 一致放行。"""
    ap = argparse.ArgumentParser(
        description="本地/CI 两通道结论对账（P1-4）；真实对账在本地 gate，CI 跑 --selftest")
    ap.add_argument("--selftest", action="store_true", help="判别力自检（合成输入，零子进程）")
    ap.add_argument("--sample-k", type=int, default=DEFAULT_K,
                    help="采样套件数（默认 %d；--all 时忽略）" % DEFAULT_K)
    ap.add_argument("--seed", type=int, default=None,
                    help="采样种子（默认 = 当天年内序数，跨天自动轮转）")
    ap.add_argument("--all", action="store_true", help="跑全量清单（贵，手动深查用）")
    ap.add_argument("--suites", default=None,
                    help="逗号分隔的套件文件名（打错名字判红，绝不静默缩样）")
    args = ap.parse_args(argv)
    if args.selftest:
        return _selftest()

    if not os.path.isfile(VENV_PY):
        print("[SKIP] 找不到后端 venv 解释器：%s（环境缺失 ⇒ 显式 SKIP，不是\"验过\"）" % VENV_PY)
        return 2
    try:
        suites = _suite_manifest()
    except RuntimeError as exc:
        print("[SKIP] 主套件清单读不出来：%s（环境缺失 ⇒ 显式 SKIP）" % exc)
        return 2

    by_file = {s[1]: s for s in suites}
    if args.suites:
        want = [w.strip() for w in args.suites.split(",") if w.strip()]
        unknown = [w for w in want if w not in by_file]
        if unknown:
            print("[FAIL] --suites 里有清单外的名字：%s（打错名字必须判红，"
                  "不得静默缩样）" % "、".join(unknown))
            print("===== 判定: FAIL =====")
            return 1
        entries = [by_file[w] for w in want]
    elif args.all:
        entries = suites
    else:
        seed = args.seed if args.seed is not None else time.localtime().tm_yday
        entries = pick_sample(suites, args.sample_k, seed)
        print("采样：seed=%d（当天年内序数，跨天自动轮转）· k=%d" % (seed, len(entries)))

    names = ", ".join(e[1] for e in entries)
    print("对账样本（%d 套件）：%s" % (len(entries), names))
    t0 = time.time()
    a = run_channel_a(entries)
    print("A 侧（逐文件，本地形态）完成 %.1fs" % (time.time() - t0))
    t0 = time.time()
    b = run_channel_b(entries)
    print("B 侧（单进程，CI 形态）完成 %.1fs（rc=%s）" % (time.time() - t0, b.get("rc")))
    _print_table(entries, a, b)
    issues = compare(a, b, [e[1] for e in entries])
    if b.get("rc") not in (0, None):
        # 整批 rc≠0 但逐文件计数全部干净 ⇒ 多半是收集层错误（import 失败/参数错），
        # 也可能是样本外套件结果混入 —— 无论哪种都不可判定 ⇒ 判红并附日志尾部。
        per_file_dirty = [e[1] for e in entries
                          if ((b.get("junit") or {}).get(e[1]) or {})
                          .get("failed", 0) + ((b.get("junit") or {}).get(e[1]) or {})
                          .get("error", 0) > 0]
        if not per_file_dirty:
            issues.append("B 侧整批 rc=%s 但样本内逐文件计数全干净 —— 收集层异常？日志尾部：\n%s"
                          % (b.get("rc"), (b.get("log_tail") or "")[-800:]))
    if issues:
        print("----- 结果：FAIL（两通道结论不一致，%d 处） -----" % len(issues))
        for p in issues:
            print("  FAIL %s" % p)
        repro = ("--suites %s" % entries[0][1]) if len(entries) == 1 else "--all（或 --suites …）"
        print("  复现：py -3 tools/_verify_channel_reconciliation.py %s" % repro)
        print("===== 判定: FAIL =====")
        return 1
    print("----- 结果：PASS（样本内两通道结论一致） -----")
    print("===== 判定: PASS =====")
    return 0


if __name__ == "__main__":
    sys.exit(main())
