# -*- coding: utf-8 -*-
"""让「只在 CI 里跑」的守卫也在本地门禁里跑一次。

立规背景（2026-10-19，一天之内连踩三次）
----------------------------------------
`tools/_verify_observability_reachable.py` 与 `tools/_verify_frozen_layer_budget.py`
都**只挂在 ci.yml 里**，`run_all_tests.py` 不跑（见 `_TOOLS_DECLARED`）。
而 CI 的 clone 一直间歇性认证失败 ⇒ 这两个守卫**从未真正执行过**。后果一天内连踩三次：

  1. 可观测性棘轮基线 34 vs 实际 43 —— 陈旧了 3 天无人知道；
  2. 冻结层判别力自检注入值写死 3013，被实测 3004 追过后**永不触发**，
     它反而报「守卫恒真」—— 一个只在「实测恰好等于预算」这一刀边缘才通过的判别力；
  3. 上面两条的修法都需要先发现它们，而发现它们的唯一途径是 CI 跑过。

⇒ 根因不是某个守卫写错了，而是**「没有消费者的守卫等于没有守卫」**：
   一个通道（CI）坏了，另一个通道（本地全量）看着一直全绿。
   本套件就是给这两个守卫补上本地消费者。

纳入标准（加第三个守卫前先对照）
------------------------------
  · **纯静态**：不碰 WPS / 网络 / 磁盘写，只读源码文本或计数；
  · **秒级**：本地全量已约 2 分钟，不能显著拉长；
  · **判据自检自带**（`--selftest`），本套件只断言退出码为 0。

若某天需要加第三个，先确认它满足以上三条，再把它的（解释器, 脚本）加进
``_GUARDS`` 即可 —— 表驱动，改一处就够。

**2026-10-19 全量体检结论**（用同样的调用方式把 ci.yml 里 41 个守卫调用全跑了一遍）：
除本表这 3 个已修的之外，其余**全部本地 rc=0**。所以本表刻意只收录「实际腐烂过」的，
不做全量搬运（41 个 × 2 次调用会把本套件从秒级推到半分钟级）。
需要再做全量体检时，按 ci.yml 里的 `tools/xxx.py` 逐个跑一遍即可（勿写成常驻套件）。
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (_ROOT, os.path.join(_ROOT, "src")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import pytest  # noqa: E402

# (标签, 解释器, 脚本相对路径)。解释器二选一：py -3 或 web/backend 的 venv。
# ⚠ 顺序无关，但**每个都要能独立失败**——一个测试对一个守卫，报错时直接点名。
# ⚠ 脚本路径一律用**正斜杠**：它既要当文件系统路径（os.path.join 会转成本机分隔符），
#   又要原样出现在 ci.yml 里做「仍在 CI 中」的比对 —— 用 os.path.join 生成会得到
#   反斜杠，与 ci.yml 的正斜杠永不相等（第一版就栽在这，误报「已不在 ci.yml」）。
# ---------------------------------------------------------------------------
# 【2026-10-22】本地消费者表**由守卫注册表派生**（单一事实源 `tools/_guards.toml`）
# ---------------------------------------------------------------------------
# 此前这张表是**手写**的，与孤儿闸门登记、CI 静态守卫清单、ci.yml 的步骤
# 四处各写一份 ⇒ 「一天连踩三次守卫陈旧」不是偶发，是结构性税负（路线图 R5-1）。
# ⇒ 现在：注册表里标 ``local_consumer = true`` 的守卫自动进这张表
#    （并带上 ``label`` 作为用例参数化后的可读名）。
# ⇒ 新增"CI 专属守卫的本地消费者"只需在注册表里加一条。


def _registry_local_consumers() -> list:
    """注册表里标了 local_consumer 的守卫 → ``[(标签, 仓库相对路径)]``。"""
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "_guard_registry", os.path.join(_ROOT, "tools", "_guard_registry.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    out = []
    for g in mod.load_registry():
        if not g.get("local_consumer"):
            continue
        path = str(g.get("path") or "")
        label = str(g.get("label") or path.split("/")[-1])
        out.append((label, path))
    return out


# (标签, 解释器, 脚本相对路径)。解释器二选一：py -3 或 web/backend 的 venv。
# ⚠ 顺序无关，但**每个都要能独立失败**——一个测试对一个守卫，报错时直接点名。
# ⚠ 脚本路径一律用**正斜杠**：它既要当文件系统路径（os.path.join 会转成本机分隔符），
#   又要原样出现在 ci.yml 里做「仍在 CI 中」的比对 —— 用 os.path.join 生成会得到
#   反斜杠，与 ci.yml 的正斜杠永不相等（第一版就栽在这，误报「已不在 ci.yml」）。
_VENV_PY = os.path.join(_ROOT, "web", "backend", ".venv", "Scripts", "python.exe")
_GUARDS = [(label, _VENV_PY, path) for (label, path) in _registry_local_consumers()]


def _run_guard(label: str, py: str, script: str) -> "tuple[int, str]":
    """跑一个守卫的**本体判据**与**判别力自检**，两者都要过。

    ⚠ 不能只跑 `--selftest`：`_verify_frozen_layer_budget.py` 的 selftest 只验
    「预算收紧到实测-1」这条注入路径，**根本不碰 `FROZEN_BUDGET_LINES` 本体** ——
    第一版只跑 selftest，实测把预算砍到 1 后本套件照样绿（判别力为零）。
    ⇒ 本体（无参数）与自检（--selftest）各跑一次，任一非零即失败。
    """
    if not os.path.isfile(py):
        # 解释器缺失 = 不可判定，**不得**当作通过（宁可红）
        return 2, "解释器不存在：%s" % py
    if not os.path.isfile(os.path.join(_ROOT, *script.split("/"))):
        return 2, "守卫脚本不存在：%s" % script
    outs: list[str] = []
    for extra in ([], ["--selftest"]):
        p = subprocess.run([py, script] + extra, cwd=_ROOT,
                           capture_output=True, timeout=180, text=True,
                           encoding="utf-8", errors="replace",
                           env={**os.environ, "PYTHONPATH": "",
                                "PYTHONIOENCODING": "utf-8"})
        outs.append("$ %s %s -> rc=%d\n%s" % (script, " ".join(extra), p.returncode,
                                              (p.stdout or "") + (p.stderr or "")))
        if p.returncode != 0:
            return p.returncode, "\n".join(outs)
    return 0, "\n".join(outs)


@pytest.mark.parametrize("label,py,script", _GUARDS, ids=[g[0] for g in _GUARDS])
def test_ci_only_guard_runs_locally(label, py, script):
    """该守卫的**本体判据**与**判别力自检**都必须在本地也能过。

    两个调用都跑（见 `_run_guard` 的说明）：只跑 `--selftest` 会让
    「本体判据坏了」这种情况漏过去 —— 冻结层守卫的 selftest 就不碰本体预算。
    """
    rc, out = _run_guard(label, py, script)
    tail = "\n".join((out or "").strip().splitlines()[-8:])
    assert rc == 0, (
        "%s 在本地跑失败（rc=%d）—— 它此前只挂在 CI 里，本地从未跑过。\n"
        "若这是真实回归，修守卫本身；若只是它确实该更新了，改完**连同基线/探针一起**"
        "更新并在此处说明来历。\n--- 末尾输出 ---\n%s" % (label, rc, tail))


def test_guard_table_matches_ci_yml():
    """表里每个守卫都必须仍然挂在 ci.yml 里。

    防的是另一种腐烂：有人把守卫从 CI 摘了，本套件还在本地跑它 ⇒
    「本地绿」变成新的假绿来源（CI 明明已经不设防了）。
    """
    ci = os.path.join(_ROOT, ".gitea", "workflows", "ci.yml")
    text = open(ci, encoding="utf-8").read() if os.path.isfile(ci) else ""
    missing = [g[2] for g in _GUARDS if g[2] not in text]
    assert not missing, (
        "下列守卫已不在 ci.yml 中，但仍在本套件里跑 —— 本地绿会掩盖 CI 已不设防：%s\n"
        "要么把守卫挂回 ci.yml，要么从 _GUARDS 移除并说明理由。" % missing)


# ---------------------------------------------------------------------------
# 【2026-10-22 新增】逐文件覆盖率下限守卫的本地消费者
# ---------------------------------------------------------------------------
# 为什么单列而**不**进上面的 _GUARDS 表：
#   该守卫的**本体**要读 CI 产出的 coverage-main.json，本地默认没有 ⇒ 本体在本地是
#   **显式 SKIP(退出码 2)**，而 _GUARDS 表要求每个守卫本体 rc=0 ⇒ 直接入表必然红。
#   但"没有消费者的守卫等于没有守卫"（本文件开头的立规背景）—— 所以这里用
#   **合成覆盖率产物**给它的本体补上消费者：好产物 ⇒ rc=0、坏产物 ⇒ rc=1，
#   既验了接线，也验了判别力。

_FROZEN_GUARD = "tools/_verify_frozen_layer_coverage.py"
_FROZEN_PY = os.path.join(_ROOT, "web", "backend", ".venv", "Scripts", "python.exe")


def _synth_coverage(path, per_file: dict) -> None:
    """写一份合成的 pytest-cov json 产物（形如 coverage-main.json）。"""
    files = {}
    for rel, pct in per_file.items():
        stmts = 100
        cov = int(round(stmts * pct / 100.0))
        files[rel.replace("/", os.sep)] = {
            "summary": {"percent_covered": pct, "num_statements": stmts,
                        "covered_lines": cov, "missing_lines": stmts - cov},
            "executed_lines": cov,
        }
    data = {"files": files,
            "totals": {"percent_covered": sum(per_file.values()) / max(1, len(per_file)),
                       "num_statements": 100 * len(files)}}
    with Path(path).open("w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)


def _run_frozen_guard(json_path) -> int:
    """跑逐文件下限守卫的**本体**（带指定产物），返回退出码。"""
    p = subprocess.run([_FROZEN_PY, _FROZEN_GUARD, "--coverage-json", str(json_path)],
                       cwd=_ROOT, capture_output=True, timeout=180, text=True,
                       encoding="utf-8", errors="replace",
                       env={**os.environ, "PYTHONPATH": "", "PYTHONIOENCODING": "utf-8"})
    return p.returncode


def test_frozen_layer_coverage_guard_runs_locally(tmp_path):
    """逐文件下限守卫的本体在本地也要能判（合成产物）：好产物绿、坏产物红。"""
    if not os.path.isfile(_FROZEN_PY):
        pytest.skip("venv 解释器不存在（本地环境不具备）")
    guard_py = os.path.join(_ROOT, *_FROZEN_GUARD.split("/"))
    if not os.path.isfile(guard_py):
        pytest.fail("守卫脚本不存在：%s" % _FROZEN_GUARD)

    # 读它的下限表（真值源，不另抄一份）
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "_frozen_guard", guard_py)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    floors = mod.FILE_FLOORS

    good = tmp_path / "good.json"
    _synth_coverage(good, {rel: floor + 0.5 for rel, (floor, _w) in floors.items()})
    rc = _run_frozen_guard(good)
    assert rc == 0, ("逐文件下限守卫对好产物判红（rc=%d）—— 守卫坏了或口径变了\n"
                     "（若只是基线该更新，改完**连同下限表一起**更新并说明来历）" % rc)

    # 反向：把一个文件从产物里拿掉（=被 omit）⇒ 必须判红
    thin = tmp_path / "thin.json"
    _synth_coverage(thin, {rel: floor + 0.5 for rel, (floor, _w) in floors.items()
                           if rel != "src/monitor_tool/app_window.py"})
    rc = _run_frozen_guard(thin)
    assert rc == 1, ("逐文件下限守卫对「文件被 omit」的坏产物判绿（rc=%d）—— "
                     "判据恒绿，分母守卫形同虚设" % rc)


# --------------------------------------------------------------------------- #
# 【§160】CI 独有的**第三方扫描步**（bandit）也要有本地消费者
# --------------------------------------------------------------------------- #
# 实测（CI run 1716，2026-11-01）：`gate-static` 里 `bandit -r src/monitor_tool
# web/backend/app -ll -q` **判红**（B310 命中 `web/backend/app/netguard.py` 的 urlopen）。
# 这条判据在本地门禁里**根本没有对应通道** ⇒ §125 引入 netguard 之后它一直是红的，
# 直到 22 笔提交被推上去、CI 第一次跑到这段代码才现形。
# ⇒ 与 2026-10-19 那次「两个守卫只挂 CI、而 CI 从没成功过 ⇒ 腐烂三天无人知」完全同型，
#   只是这次的"守卫"是外部扫描器而不是 `tools/_*.py` ⇒ 进不了上面那张由注册表派生的表，
#   所以**单列一条**（它扫 29,607 行、约 5~10 s，不宜塞进表驱动里反复跑）。


def test_bandit_medium_plus_clean_locally() -> None:
    """CI 的 SAST 步（`bandit -ll`，medium+ 阻断）在本地也必须能过。"""
    if not os.path.isfile(_VENV_PY):
        pytest.skip("venv 解释器不存在（本地环境不具备）⇒ 本条**未执行**，不等于通过")
    probe = subprocess.run([_VENV_PY, "-m", "bandit", "--version"],
                           cwd=_ROOT, capture_output=True, text=True, timeout=120)
    if probe.returncode != 0:
        pytest.skip("bandit 不在该 venv 里 ⇒ 本条**未执行**，不等于通过（CI 侧仍会阻断）")

    # `-x tools/bin` 与 ci.yml 同步：外部工具落点（不入库；WP-04b 起有带 Python 源码的参照解析器）
    # 不是本仓代码——本机自举过 lxml-ref 之后不排除它，这条会一直红在第三方包自己的 urlopen 上。
    p = subprocess.run([_VENV_PY, "-m", "bandit", "-r", "src/monitor_tool",
                        "web/backend/app", "web/desktop_shell.py", "tools", "packaging",
                        "-x", "tools/bin", "-ll", "-q"],
                       cwd=_ROOT, capture_output=True, text=True, timeout=600)
    assert p.returncode == 0, (
        "bandit -ll 判红 —— 这一步过去**只有 CI 通道**，本地门禁看不见它（本次就是这么"
        "积压了一个 SAST 周期的）。修法只能是：改代码，或写**行级** `# nosec BXXX` 并在"
        "旁边写明为什么这一行是安全的；⚠ 不要用全局 `--skip` 把整族检查放掉"
        "（那是把闸门拆了还留着 PASS 行）。\n--- 末尾输出 ---\n%s"
        % "\n".join((p.stdout or "").strip().splitlines()[-20:]))



# ---------------------------------------------------------------------------
# 【§192 · B-n17 / OPT-2】`dev.py diffcov`：本地复现 CI 的增量覆盖率 ⇒ 参数必须读自 ci.yml
#
# 为什么要有这一节（与上面「没有消费者的守卫等于没有守卫」是同一条纪律的另一半）：
#   `_verify_diff_coverage` 此前**只有 CI 通道**（本地产不出 coverage-main.json）⇒
#   `dev.py gate` 的绿从来不含它；§189 那批就是发版之后才被它顶红一格
#   （`MISS weather_sync.py:246/247` ⇒ 81.82% < 90%）。修法 `dev.py diffcov` 如果
#   **在 dev.py 里抄一份阈值**，那就只是把"两处各写一半"搬了个家 —— 所以这两条判据
#   专门钉「单源」与「argv 真的等于解析结果」。
# ---------------------------------------------------------------------------

_DEV_TOOLS = os.path.join(_ROOT, "tools")
if _DEV_TOOLS not in sys.path:
    sys.path.insert(0, _DEV_TOOLS)
import dev as _dev  # noqa: E402  （dev.py 是**入口脚本**但带 main 保护，import 无副作用）


def test_diffcov_flags_are_read_from_ci_yml_not_hardcoded():
    """A：解析器读的是 ci.yml 的**字节** —— 改文本 ⇒ 结果跟着变（内建变异，不碰仓库文件）。"""
    steps = _dev.ci_coverage_steps()
    assert steps, "ci.yml 里读不到带阈值的覆盖率步 ⇒ diffcov 会 fail-closed，这条也得响"
    src = steps[0]
    assert src["scope"] and src["fail_under"] and src["report_json"], src

    text = open(os.path.join(_ROOT, ".gitea", "workflows", "ci.yml"), encoding="utf-8").read()
    mutated = text.replace("--cov-fail-under=%s" % src["fail_under"], "--cov-fail-under=99")
    got = _dev.ci_coverage_steps(mutated)[0]
    assert got["fail_under"] == "99", (
        "改 ci.yml 的阈值而解析结果不动 ⇒ dev.py 里那份是**抄的**，不是读的：%r" % got)

    if src["branch"]:
        no_branch = text.replace("--cov-branch", "")
        assert _dev.ci_coverage_steps(no_branch)[0]["branch"] is False, \
            "删掉 --cov-branch 后仍报 branch=True ⇒ 口径不是单源"
    empty = _dev.ci_coverage_steps("name: 没有覆盖率步的一版\n")
    assert empty == [], "没有 --cov-fail-under 的行不该被当成覆盖率步：%r" % empty


def test_diffcov_scope_flag_names_the_selectable_steps_when_it_misses(monkeypatch, capsys):
    """`--scope` 选不到 ⇒ 判红**且要把可选项说出来**（外壳那一路没有阈值步，就是这条边界）。"""
    import argparse

    def boom(*a, **k):
        raise AssertionError("选不到 scope 时不该跑任何测试")

    monkeypatch.setattr(_dev, "_run", boom)
    rc = _dev.cmd_diffcov(argparse.Namespace(base="HEAD~1", scope="web/desktop_shell",
                                             threshold=90, basetemp="C:/pt_x"))
    assert rc == 1, "外壳那一步在 ci.yml 里没有 --cov-fail-under ⇒ diffcov 取不到它，必须判红不是静默"
    err = capsys.readouterr().out + capsys.readouterr().err
    assert "src/monitor_tool" in err, "报错没点名可选项 ⇒ 使用者只能瞎试：" + err

def test_diffcov_assembles_argv_from_the_parsed_step_and_fails_closed(monkeypatch):
    """B：真调 `cmd_diffcov` ⇒ 记录它交给 pytest 的 argv，逐项必须等于 ci.yml 解析结果。"""
    import argparse
    seen: list = []

    def fake_run(cmd, label="", **kw):
        seen.append((list(cmd), label))
        return 0

    monkeypatch.setattr(_dev, "_run", fake_run)
    step = _dev.ci_coverage_steps()[0]
    args = argparse.Namespace(base="HEAD~1", scope="", threshold=90,
                             basetemp=os.path.join(_ROOT, "logs", "_tmp", "pt_diffcov"))
    rc = _dev.cmd_diffcov(args)
    assert rc == 0, "fake _run 全 0 却返回非 0 ⇒ 调用链有别的失败点"
    pytest_cmd, dc_cmd = seen[0][0], seen[1][0]
    joined = " ".join(pytest_cmd)
    assert "--cov=%s" % step["scope"] in pytest_cmd, joined
    assert "--cov-fail-under=%s" % step["fail_under"] in pytest_cmd, joined
    assert ("--cov-branch" in pytest_cmd) == bool(step["branch"]), joined
    assert "--cov-report=json:%s" % step["report_json"] in pytest_cmd, joined
    assert "--basetemp=%s" % args.basetemp in pytest_cmd, "本仓铁律：pytest 调用点必须带 --basetemp"
    # 第二步必须是增量覆盖率守卫本身，且带着我给的基线与阈值
    assert "_verify_diff_coverage.py" in " ".join(dc_cmd), dc_cmd
    assert "--base" in dc_cmd and "HEAD~1" in dc_cmd, dc_cmd
    assert "--source" in dc_cmd and step["scope"] in dc_cmd, dc_cmd

    # fail-closed 两个出口：没有基线 ⇒ 显式 SKIP(2)；读不到覆盖率步 ⇒ 判红(1)，不猜参数
    seen.clear()
    rc2 = _dev.cmd_diffcov(argparse.Namespace(base="", scope="", threshold=90,
                                              basetemp=args.basetemp))
    assert rc2 == 2 and not seen, "不给基线却跑了测试（或跑了一半）= 静默放行"
    monkeypatch.setattr(_dev, "ci_coverage_steps", lambda *a, **k: [])
    rc3 = _dev.cmd_diffcov(argparse.Namespace(base="HEAD~1", scope="", threshold=90,
                                              basetemp=args.basetemp))
    assert rc3 == 1 and not seen, "ci.yml 读不到覆盖率步却继续跑 ⇒ 它会拿猜出来的参数当真值"
    monkeypatch.setattr(_dev, "ci_coverage_steps", lambda *a, **k: [
        {"scope": "src/monitor_tool", "branch": False, "fail_under": "74", "report_json": ""}])
    rc4 = _dev.cmd_diffcov(argparse.Namespace(base="HEAD~1", scope="", threshold=90,
                                              basetemp=args.basetemp))
    assert rc4 == 1, "那一步没有 --cov-report=json ⇒ 增量的分母没地方来，必须判红不是猜文件名"


# ---------------------------------------------------------------------------
# 【2026-12-06】`dev.py guards` 的产物感知调度：有 CI 产物就按 ci.yml 传参，
# 没产物仍显式 SKIP(2)；不许再把「已经 precheck 过」误报成跳过。
# ---------------------------------------------------------------------------

def _artifact_plan() -> dict:
    """构造一份最小的 ci.yml 解析计划（真值源仍是 `ci_precheck_plan`）。"""
    return {
        "cov_steps": [],
        "diff_judges": [
            {"json": "coverage-main.json", "source": "src/monitor_tool", "threshold": "90"},
            {"json": "coverage-contract.json", "source": "web/backend/app", "threshold": "90"},
            {"json": "coverage-shell.json", "source": "web/desktop_shell.py", "threshold": "90"},
        ],
        "other_judges": [
            {"name": "_verify_ci_executed_count.py", "junit": "junit-main.xml",
             "expected_dir": "", "selftest": False},
            {"name": "_verify_ci_executed_count.py", "junit": "junit-contract.xml",
             "expected_dir": "web/backend/tests", "selftest": False},
        ],
        "problems": [],
    }


def test_artifact_guard_argvs_come_from_ci_plan():
    """两个带产物守卫的 argv 必须逐字段来自 ci.yml 计划，不能另抄参数。"""
    plan = _artifact_plan()
    assert _dev._artifact_guard_argvs("_verify_ci_executed_count.py", plan, "") == [
        ["--junit", "junit-main.xml"],
        ["--junit", "junit-contract.xml", "--expected-dir", "web/backend/tests"],
    ]
    assert _dev._artifact_guard_argvs("_verify_diff_coverage.py", plan, "BASE") == [
        ["--coverage-json", "coverage-main.json", "--base", "BASE",
         "--source", "src/monitor_tool", "--threshold", "90"],
        ["--coverage-json", "coverage-contract.json", "--base", "BASE",
         "--source", "web/backend/app", "--threshold", "90"],
        ["--coverage-json", "coverage-shell.json", "--base", "BASE",
         "--source", "web/desktop_shell.py", "--threshold", "90"],
    ]
    assert _dev._artifact_guard_argvs("_verify_diff_coverage.py", plan, "") == []


def test_guards_dispatch_artifact_commands_when_present(monkeypatch, tmp_path):
    """有 junit/coverage 产物时，guards 必须跑带参本体，而不是无参 SKIP。"""
    import _verify_ci_static_guard_coverage as cov

    plan = _artifact_plan()
    for rel in ("junit-main.xml", "junit-contract.xml", "coverage-main.json",
                "coverage-contract.json", "coverage-shell.json"):
        (tmp_path / rel).write_text("{}", encoding="utf-8")
    seen: list[list[str]] = []

    def fake_run(cmd, label="", **_kwargs):
        seen.append(list(cmd))
        return 0

    monkeypatch.setattr(cov, "CI_STATIC_GUARDS",
                        ["_verify_ci_executed_count.py", "_verify_diff_coverage.py"])
    monkeypatch.setattr(_dev, "ROOT", str(tmp_path))
    monkeypatch.setattr(_dev, "ci_precheck_plan", lambda: plan)
    monkeypatch.setattr(_dev, "_run", fake_run)

    rc = _dev.cmd_guards(argparse.Namespace(base="BASE"))
    assert rc == 0
    assert len(seen) == 5, seen
    assert seen[0][-2:] == ["--junit", "junit-main.xml"]
    assert seen[1][-4:] == ["--junit", "junit-contract.xml", "--expected-dir", "web/backend/tests"]
    assert all("--base" in cmd and "BASE" in cmd for cmd in seen[2:])


def test_guards_missing_artifacts_fall_back_to_explicit_skip(monkeypatch, tmp_path):
    """产物不在场时必须回退无参本体，让守卫自己输出 SKIP(2)，不能伪造 PASS。"""
    import _verify_ci_static_guard_coverage as cov

    seen: list[list[str]] = []

    def fake_run(cmd, label="", **_kwargs):
        seen.append(list(cmd))
        return 2

    monkeypatch.setattr(cov, "CI_STATIC_GUARDS", ["_verify_ci_executed_count.py"])
    monkeypatch.setattr(_dev, "ROOT", str(tmp_path))
    monkeypatch.setattr(_dev, "ci_precheck_plan", lambda: _artifact_plan())
    monkeypatch.setattr(_dev, "_run", fake_run)

    rc = _dev.cmd_guards(argparse.Namespace(base=""))
    assert rc == 2
    assert len(seen) == 1 and "--junit" not in seen[0], seen


# ---------------------------------------------------------------------------
# 【2026-11-16 新增】视觉回归「接口覆盖面」判据的本地消费者（**只跑 --selftest**）
# ---------------------------------------------------------------------------
# 为什么单列而**不**进上面 `_GUARDS` 表：
#   那张表会对每个守卫跑**本体**（无参数）。视觉回归的本体要起后端 + 开 Edge
#   截图 10 张（实测约 2 分钟）⇒ 进主套件会把 6 分钟推到 8 分钟，违反本文件
#   「秒级」纳入标准。
#   但它的**接口覆盖面判据**是纯静态 + 秒级：44 条登记项 vs `api.ts` 静态对账，
#   15 类判别力自检完全不碰浏览器。而这条判据正是 §334 那次「10 页集体假红」的
#   教训产物 —— 没有消费者，它自己也会腐烂。
#   ⇒ 只把 `--selftest` 挂进主套件；本体留给 `dev.py guards` 与手跑。

_VISUAL_GUARD = "tools/_visual_regression.py"


def test_visual_regression_api_coverage_selftest():
    """接口覆盖面 + 窄屏判据的判别力必须自己先成立（15 类注入都要被抓出）。"""
    if not os.path.isfile(_VENV_PY):
        pytest.skip("venv 解释器缺失（不可判定，不算通过）")
    if not os.path.isfile(os.path.join(_ROOT, *_VISUAL_GUARD.split("/"))):
        pytest.skip("视觉回归脚本不在（不可判定，不算通过）")
    p = subprocess.run([_VENV_PY, _VISUAL_GUARD, "--selftest"], cwd=_ROOT,
                       capture_output=True, timeout=120, text=True,
                       encoding="utf-8", errors="replace",
                       env={**os.environ, "PYTHONPATH": "", "PYTHONIOENCODING": "utf-8"})
    out = (p.stdout or "") + (p.stderr or "")
    tail = "\n".join(out.strip().splitlines()[-10:])
    assert p.returncode == 0, (
        "视觉回归的接口覆盖面自检失败（rc=%d）—— 这条判据是 §334「10 页集体假红」的\n"
        "教训产物：漏桩会让基线绑在本机运行痕迹上。修它，不要删它。\n"
        "--- 末尾输出 ---\n%s" % (p.returncode, tail))
    assert "十五类" in out, (
        "自检没有报告 15 类判别力（可能有人删了用例而仍返回 0）\n--- 末尾输出 ---\n%s" % tail)


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))
