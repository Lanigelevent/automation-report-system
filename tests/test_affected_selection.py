# -*- coding: utf-8 -*-
"""影响面选跑（W1-7 · Q-4）的行为守卫。

## 为什么要单独一条套件

``py -3 tools/dev.py test --affected`` 是**日常迭代**的快捷门禁（提交门禁
``gate`` 仍是全量）。它输出的绿灯只有在「改动确实被选中的套件判定」时才成立。
归因链一旦断掉，最坏形态**不是报错**，而是「选中 0 个套件却退出 0」——
那正是本仓最忌讳的假绿（见 AGENTS.md 铁律 2）。

所以本套件不去读 ``tools/_affected.py`` 的源码文本做字面断言（ADR-6），
而是**真实调用** ``analyze()`` / CLI，核对四件事：

1. **归因真的在起作用**：改了某模块，判定它的套件必须在选中集里；
   无关套件不该被顺带拉进来（否则"选跑"退化成"全量"而没人敢用）。
2. **归因失效时不许给绿灯**：把依赖图打空（模拟 AST 解析失败 / 文件读不到）
   后，同一改动必须降级为 ``structural_only``（调用方据此退出码 2），
   而不是"选了 1 个结构冒烟套件"就当成覆盖到了行为。
3. **归因不可信时退回全量**：全局配置 / 选跑器自身 / 无法解析 / 未登记测试文件。
4. **选跑绝不冒充全量**：CLI 文案只能是 SCOPED PASS，且**不落盘**
   ``logs/e2e_run_records.json``（那份记录是发布证据链的输入）。

## 本套件自己的判别力

第 2 项就是"打坏它必红"的常驻形态：空图不是人造的假条件 ——
``RepoGraph.unparsed`` 在真实仓库里也可能非空（本仓当前就有 1 个），
一旦变更命中它，``analyze`` 会退回全量而不是给出窄口径绿灯。
另有**变异实证**（把 src 分支改成恒返回全量 / 去掉文本提及两条），
过程与判红证据见 ``docs/开发日志.md`` §141。

运行： py -3 tests/test_affected_selection.py
"""
import os
import re
import subprocess
import sys

import pytest

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
_TOOLS = os.path.join(_ROOT, "tools")
for _p in (_ROOT, _TOOLS):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import _affected as A  # noqa: E402  （tools/ 必须在 sys.path 之后才可导入）


# ---------------------------------------------------------------------------
# 夹具：依赖图 / 清单只建一次（建图要 AST 解析约 400 个文件，秒级）
# ---------------------------------------------------------------------------
@pytest.fixture(scope="module")
def suites():
    return A.load_suites()


@pytest.fixture(scope="module")
def graph():
    return A.RepoGraph.load()


@pytest.fixture(scope="module")
def extra():
    """E2E / PACK 脚本名（显式传入 ⇒ 本套件的语义不随主入口增删而漂移）。"""
    return set(A.load_extra_scripts())


@pytest.fixture(scope="module")
def empty_graph():
    """空依赖图 = 归因链断掉的可达形态（解析失败 / 文本读不到）。"""
    return A.RepoGraph({}, {}, {}, set())


def _plan(changed, suites, graph, extra):
    return A.analyze(changed, suites=suites, graph=graph, extra_scripts=extra)


def _run_py(args, timeout=180):
    """以 UTF-8 子进程跑一条命令（控制台默认 cp936 会把中文输出弄成乱码）。"""
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    proc = subprocess.run([sys.executable] + args, cwd=_ROOT, env=env,
                          capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=timeout)
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


# ---------------------------------------------------------------------------
# 一、清单与自选中：主套件清单是单一真源，且每个套件改自己都只选自己
# ---------------------------------------------------------------------------
def test_suite_list_is_three_tuple_and_unique(suites):
    """``SUITES`` 每条必须是 ``(名字, 脚本, 超时)``，脚本名不得重复。"""
    assert suites, "主套件清单为空 ⇒ 选跑无从谈起"
    scripts = []
    for row in suites:
        assert len(row) == 3, row
        name, script, timeout = row
        assert isinstance(name, str) and name
        assert script.endswith(".py") and "/" not in script, script
        assert isinstance(timeout, int) and timeout > 0
        scripts.append(script)
    assert len(scripts) == len(set(scripts)), "脚本名重复 ⇒ 选跑结果会互相遮蔽"


def test_self_registered(suites):
    """本套件必须登记在 ``SUITES`` 里（否则它自己永远不在选跑范围内）。"""
    assert "test_affected_selection.py" in [s for _n, s, _t in suites]


def test_each_suite_selects_only_itself(suites, graph, extra):
    """改某个主套件文件 ⇒ 只选中它自己（不顺手把别人拉进来，也不漏掉自己）。"""
    for _name, script, _t in suites:
        plan = _plan(["tests/" + script], suites, graph, extra)
        assert not plan.full, "%s 改自身却退回全量：%s" % (script, plan.full_reason)
        assert plan.scripts == [script], (script, plan.scripts)
        assert not plan.uncovered and not plan.structural_only


# ---------------------------------------------------------------------------
# 二、归因：已知模块 → 判定它的套件（采样，覆盖"导入闭包"与"文本提及"两路）
# ---------------------------------------------------------------------------
CASES = [
    # 纯函数判官：判定它的两支必须都在（导入闭包）
    ("src/monitor_tool/core/limit_judge.py",
     {"test_limit_judge.py", "test_dual_limit_judgement.py"}),
    # 天气链路：写入/回读两侧都必须被圈到
    ("src/monitor_tool/core/weather_sync.py",
     {"test_weather_sync.py", "test_value_readback.py"}),
    # 版本号单一真源（窄面：只被少数套件导入）
    ("src/monitor_tool/utils/version.py",
     {"test_token_single_source.py"}),
    # 模板补丁：步骤派发与宏两张面都要圈到
    ("src/monitor_tool/core/template_patch.py",
     {"test_template_patch_steps.py", "test_template_macro.py"}),
]


@pytest.mark.parametrize("module,required", CASES)
def test_module_attributes_to_its_suites(module, required, suites, graph, extra):
    """改了模块，**判定它的**套件必须被选中；且确实是"选跑"而非全量。"""
    assert os.path.isfile(os.path.join(_ROOT, module)), module
    plan = _plan([module], suites, graph, extra)
    assert not plan.full, plan.full_reason
    missing = required - set(plan.scripts)
    assert not missing, "%s 未归因到：%s（选中 %s）" % (module, missing, plan.scripts)
    assert len(plan.scripts) < len(suites), "归因退化成全量 ⇒ 选跑失去意义"
    assert plan.per_file[module]


def test_unrelated_suites_not_dragged_in(suites, graph, extra):
    """窄面改动不得把无关套件拉进来（否则"选跑"只是"更慢的全量"）。"""
    plan = _plan(["src/monitor_tool/utils/version.py"], suites, graph, extra)
    for unrelated in ("test_limit_judge.py", "test_gui_beautify.py"):
        assert unrelated not in plan.scripts, unrelated
    assert len(plan.scripts) < len(suites) // 2, "选中面过大：%d/%d" % (
        len(plan.scripts), len(suites))


def test_conftest_change_selects_every_suite(suites, graph, extra):
    """``tests/conftest.py``（及其导入闭包）= 每个套件的环境 ⇒ 全部选中。"""
    plan = _plan(["tests/conftest.py"], suites, graph, extra)
    assert not plan.full
    assert plan.scripts == [s for _n, s, _t in suites]
    assert plan.per_file["tests/conftest.py"] == ["<全部套件>"]


def test_shared_helper_attribution(suites, graph, extra):
    """tests 下的共享助手按"谁导入/谁提及"圈定，而不是一律全量。"""
    plan = _plan(["tests/_run_records.py"], suites, graph, extra)
    assert not plan.full, plan.full_reason
    assert "test_run_records.py" in plan.scripts
    assert "test_weather_sync.py" not in plan.scripts
    assert 1 <= len(plan.scripts) <= 12, plan.scripts


# ---------------------------------------------------------------------------
# 三、不可信 ⇒ 全量（宁可慢，不可假绿）
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("path", [
    "pyproject.toml",            # 全局配置
    ".gitignore",                # 决定 ``git ls-files --others`` 看见什么
    "requirements-dev.txt",      # 依赖面
    ".gitea/workflows/ci.yml",   # CI 通道
    "data/模板.xlsm",             # 用户业务数据 / 共享环境
    "tools/_affected.py",        # 选跑器自身
    "tests/run_all_tests.py",    # 主入口自身
])
def test_untrustworthy_changes_fall_back_to_full(path, suites, graph, extra):
    """这些改动会让静态归因不再可信 ⇒ 必须显式退回全量。"""
    plan = _plan([path], suites, graph, extra)
    assert plan.full, "%s 未退回全量" % path
    assert plan.full_reason, "退回全量必须给出原因"
    assert not plan.scripts, "退回全量的同时不应给出窄口径选中集"


def test_unparsable_file_falls_back_to_full(suites, graph, extra):
    """解析不了的文件 ⇒ 全量（不能把"解析失败"当成"没有依赖"）。"""
    broken = A.RepoGraph(dict(graph.deps), dict(graph.texts), dict(graph.dotted),
                         set(graph.unparsed) | {"src/monitor_tool/core/unknown_new.py"})
    plan = _plan(["src/monitor_tool/core/unknown_new.py"], suites, broken, extra)
    assert plan.full
    assert "解析" in plan.full_reason


def test_unregistered_test_file_falls_back_to_full(suites, graph, extra):
    """``tests/test_*.py`` 没登记进 SUITES ⇒ 全量（孤儿闸门之外的第二道）。"""
    plan = _plan(["tests/test_zzz_unregistered.py"], suites, graph, extra)
    assert plan.full
    assert "未登记" in plan.full_reason


def test_src_non_python_falls_back_to_full(suites, graph, extra):
    """``src/`` 下的非 Python 资源（模板/夹具）无法静态归因 ⇒ 全量。"""
    plan = _plan(["src/monitor_tool/data/模板.xlsm"], suites, graph, extra)
    assert plan.full


def test_ignored_product_dirs_do_not_force_full(suites, graph, extra):
    """工作产物/日志/构建产物既不算改动，也不该把每次选跑都逼成全量。"""
    plan = _plan(["deliverables/路线图.md", ".workbuddy/memory/a.md",
                  "logs/e2e_run_records.json", "dist/app.exe"], suites, graph, extra)
    assert not plan.full
    assert not plan.scripts
    assert sorted(plan.ignored) == sorted(plan.changed)
    assert not plan.other_gates


# ---------------------------------------------------------------------------
# 四、另一条门禁：不是"通过"，是"由别处负责"（指引必须可执行）
# ---------------------------------------------------------------------------
OTHER_GATE_CASES = [
    ("web/frontend/src/pages/Dashboard.tsx", "fe"),
    ("web/backend/app/api/routes.py", "contract"),
    ("docs/TODO.md", "guards"),
    ("packaging/installer.iss", "guards"),
    ("tools/_verify_doc_meta.py", "guards"),
    # E2E / PACK 脚本不是"手跑脚本"：它们有自己的门禁，指引必须是可执行命令
    ("tests/verify_shift_invariant.py", "test --full"),
    ("tests/verify_exe_pyz.py", "test --full"),
    ("tests/_verify_mutation_guard.py", "manual"),
]


@pytest.mark.parametrize("path,gate", OTHER_GATE_CASES)
def test_other_gates_routing(path, gate, suites, graph, extra):
    """改动落到别处 ⇒ 登记到对应门禁（且不误退回全量）。"""
    plan = _plan([path], suites, graph, extra)
    assert not plan.full, "%s 误退回全量：%s" % (path, plan.full_reason)
    assert gate in plan.other_gates, (path, plan.other_gates)
    assert path in plan.other_gates[gate]
    # 指引必须覆盖每个产出的门禁键 —— 否则会打印一条敲不出来的命令
    for key in plan.other_gates:
        assert key in A.GATE_HINTS, "门禁 %r 没有可执行指引" % key


def test_docs_never_attribute_to_suites(suites, graph, extra):
    """文档改动**只**归另一条门禁：文档里提到路径是叙述，不是依赖。

    实测踩过：``docs/TODO.md`` 里一处**全路径引用**把一份 5 分钟的真机套件
    圈进了纯文档改动 ⇒ 选跑比全量还慢，没人会再用它。
    """
    plan = _plan(["docs/TODO.md"], suites, graph, extra)
    assert not plan.full
    assert plan.scripts == []
    assert plan.other_gates.get("guards") == ["docs/TODO.md"]


def test_gate_hints_point_at_existing_dev_commands():
    """门禁指引里的 ``dev.py <子命令>`` 必须真的是 dev.py 的子命令（防断链）。

    实测踩过：E2E 脚本曾被笼统叫 ``manual``，而 ``dev.py manual`` 根本不存在 ——
    人照提示补跑时会在第一步就卡住。这里从**提示文本**里反解命令并逐个校验。
    """
    import dev as devmod
    for gate, hint in A.GATE_HINTS.items():
        if gate == "manual":
            continue
        subs = re.findall(r"dev\.py ([a-z]+)", hint)
        assert subs, "门禁 %r 的提示里没有任何 dev.py 命令：%s" % (gate, hint)
        for sub in subs:
            assert sub in devmod.COMMANDS, "%r 指向不存在的 dev.py 子命令 %r" % (hint, sub)


# ---------------------------------------------------------------------------
# 五、无静默丢弃：每条改动都必须落在某个显式桶里
# ---------------------------------------------------------------------------
REPRESENTATIVE = [
    "src/monitor_tool/core/limit_judge.py",       # src → 套件
    "src/monitor_tool/utils/xmlguard.py",         # src → 只有结构冒烟（显式登记）
    "tests/test_limit_judge.py",                  # 套件自身
    "tests/_run_records.py",                      # 共享助手
    "tests/conftest.py",                          # 全量（conftest 语义）
    "tests/verify_shift_invariant.py",            # E2E 脚本
    "tests/_verify_mutation_guard.py",            # 手跑脚本
    "tools/_verify_doc_meta.py",                  # tools → guards
    "docs/TODO.md",                               # 文档 → guards
    "web/frontend/src/App.tsx",                   # 前端 → fe
    "web/backend/app/api/routes.py",              # 后端 → contract
    "packaging/installer.iss",                    # 打包 → guards
    "release/README.md",                          # 发版文档 → guards
    "deliverables/x.md",                          # 工作产物 → ignored
]


@pytest.mark.parametrize("path", REPRESENTATIVE)
def test_every_path_is_accounted_for(path, suites, graph, extra):
    """单路径计划：要么退回全量，要么在某个桶里出现 —— 不许**静默丢弃**。"""
    plan = _plan([path], suites, graph, extra)
    if plan.full:
        return
    accounted = (
        path in plan.ignored
        or path in plan.per_file
        or path in plan.uncovered
        or path in plan.structural_only
        or any(path in paths for paths in plan.other_gates.values())
    )
    assert accounted, "%s 既没归因也没登记原因（静默丢弃）" % path


# ---------------------------------------------------------------------------
# 六、判别力：把归因链打空，必须降级而不是"窄口径绿灯"
# ---------------------------------------------------------------------------
def test_broken_graph_degrades_to_structural_only(suites, graph, empty_graph, extra):
    """空图 ⇒ 同一模块必须从"36 个套件"降到"只有结构冒烟"并被标为不可采信。"""
    module = "src/monitor_tool/core/limit_judge.py"
    real = _plan([module], suites, graph, extra)
    broken = _plan([module], suites, empty_graph, extra)

    assert "test_limit_judge.py" in real.scripts
    assert len(real.scripts) > 5, "真实图下这个模块应被多支套件判定"

    assert "test_limit_judge.py" not in broken.scripts
    assert broken.scripts == ["test_import_smoke.py"], broken.scripts
    assert module in broken.structural_only, broken.structural_only
    assert not broken.uncovered, "结构冒烟在册时不该报 uncovered（两态必须可区分）"


def test_text_attribution_is_load_bearing(suites, graph, empty_graph, extra):
    """顶层 GUI 门面是**按文件名加载**的（导入图看不见）⇒ 靠文本提及归因。

    空图下它只剩结构冒烟 ⇒ 证明「文本提及」这一路是承重的，不是装饰。
    """
    gui = "src/自动添加监测数据_GUI.py"
    real = _plan([gui], suites, graph, extra)
    broken = _plan([gui], suites, empty_graph, extra)

    assert "test_gui_logic.py" in real.scripts
    assert len(real.scripts) >= 6, real.scripts
    assert broken.scripts == ["test_import_smoke.py"]
    assert gui in broken.structural_only


def test_uncovered_and_structural_are_distinguishable(suites, empty_graph, extra):
    """「无任何归因」与「只有结构冒烟」必须是两个桶（否则调用方无法分别指路）。"""
    plan = _plan(["src/monitor_tool/utils/log.py"], suites, empty_graph, extra)
    # utils/ 在 STRUCTURAL_PREFIXES 内 ⇒ 只有结构冒烟
    assert "src/monitor_tool/utils/log.py" in plan.structural_only
    assert not plan.uncovered
    # 顶层 src 文件不在结构冒烟覆盖内 ⇒ 无归因
    plan2 = _plan(["src/app.py"], suites, empty_graph, extra)
    assert "src/app.py" in plan2.uncovered
    assert not plan2.structural_only


# ---------------------------------------------------------------------------
# 七、CLI 契约（子进程）：退出码与"绝不冒充全量"
# ---------------------------------------------------------------------------
def test_cli_dry_run_scoped_ok():
    """``--dry-run`` 在可归因时返回 0，且明确写着"未执行任何套件"。"""
    rc, out = _run_py(["tools/dev.py", "test", "--affected", "--dry-run",
                       "--changed", "src/monitor_tool/core/limit_judge.py"])
    assert rc == 0, out[-2000:]
    assert "选中" in out
    assert "DRY-RUN" in out and "不等于通过" in out
    assert "总判定: ALL PASS" not in out


def test_cli_docs_only_is_explicit_skip():
    """纯文档改动 ⇒ 退出码 2 + "跳过不等于通过" + 指到 guards（可执行命令）。"""
    rc, out = _run_py(["tools/dev.py", "test", "--affected", "--dry-run",
                       "--changed", "docs/TODO.md"])
    assert rc == 2, out[-2000:]
    assert "跳过不等于通过" in out
    assert "dev.py guards" in out


def test_cli_global_config_falls_back_to_full():
    """全局配置改动 ⇒ 计划里明说退回全量（dry-run 返回 0 = 计划成立，不是通过）。"""
    rc, out = _run_py(["tools/dev.py", "test", "--affected", "--dry-run",
                       "--changed", "pyproject.toml"])
    assert rc == 0, out[-2000:]
    assert "退回**全量**" in out


def test_cli_rejects_unknown_scoped_script():
    """主入口对未知脚本名必须 FATAL（rc=2），不得静默跑 0 个套件当通过。"""
    rc, out = _run_py(["tests/run_all_tests.py", "--only-scripts=no_such_suite.py"])
    assert rc == 2, out[-2000:]
    assert "FATAL" in out or "用法错误" in out


def test_cli_scoped_run_never_claims_all_pass():
    """真跑一个选跑批次：文案是 SCOPED PASS，且**不落盘**发布证据记录。"""
    record = os.path.join(_ROOT, "logs", "e2e_run_records.json")
    before = os.stat(record).st_mtime if os.path.isfile(record) else None
    rc, out = _run_py(["tests/run_all_tests.py", "--only-scripts=test_perf_budget.py"])
    assert rc == 0, out[-2000:]
    assert "SCOPED PASS" in out
    # 选跑结论行里会**引用** "ALL PASS" 来说明"不等于全量" ⇒ 只能钉"总判定"那一行，
    # 不能用子串否定（否则守的是一个永远为假的字符串条件）。
    assert "总判定: ALL PASS" not in out
    assert "[SCOPE]" in out and "不落盘" in out
    after = os.stat(record).st_mtime if os.path.isfile(record) else None
    assert before == after, "选跑批次不得覆写 logs/e2e_run_records.json（发布证据链输入）"


def test_report_text_never_says_pass(suites, graph, extra):
    """计划报告本身不许出现"通过"字样（它只描述"要跑什么"）。"""
    scoped = A.format_plan(_plan(["src/monitor_tool/core/limit_judge.py"],
                                 suites, graph, extra), len(suites))
    full = A.format_plan(_plan(["pyproject.toml"], suites, graph, extra), len(suites))
    assert "选中" in scoped and "ALL PASS" not in scoped
    assert "全量" in full


# ---------------------------------------------------------------------------
# run_all_tests 的退出码契约垫片（删掉 = 本套件在门禁里静默失效）
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))


def test_collect_changed_on_base_branch_uses_upstream(monkeypatch):
    """在基准分支自身上（master 直接提交）⇒ 基准改与 @{upstream} 比，不漏已提交改动。"""
    calls = []

    def fake_git(args, timeout=60):
        calls.append(list(args))
        if args == ["rev-parse", "--is-inside-work-tree"]:
            return 0, "true\n", ""
        if args == ["merge-base", "HEAD", "master"]:
            return 0, "HEAD_SHA\n", ""
        if args == ["rev-parse", "HEAD"]:
            return 0, "HEAD_SHA\n", ""
        if args == ["rev-parse", "--verify", "--quiet", "@{upstream}"]:
            return 0, "UP_SHA\n", ""
        if args == ["merge-base", "HEAD", "UP_SHA"]:
            return 0, "BASE_SHA\n", ""
        if args[:3] == ["diff", "--name-only", "--no-renames"]:
            return 0, "src/app.py\n", ""
        if args[:2] == ["ls-files", "--others"]:
            return 0, "", ""
        raise AssertionError("未预期的 git 调用：%r" % (args,))

    monkeypatch.setattr(A, "_git", fake_git)
    changed, note = A.collect_changed("master")
    assert changed == ["src/app.py"], changed
    assert "upstream" in note and "BASE_SHA" in note, note
