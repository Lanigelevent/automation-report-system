# -*- coding: utf-8 -*-
"""影响面选跑（W1-7 · Q-4）：把 git 变更集映射到**主套件**脚本。

为什么需要
----------
日常迭代里改一个模块就要等全量 115 套件（实测十分钟级）—— 人于是倾向于
「先不跑，提交前再说」⇒ 反馈环变长，缺陷发现得更晚。本模块只回答一个问题：
**这次改动可能弄坏哪些主套件？**（Q-4 口径：`gate` 保持全量；选跑只服务日常迭代。）

三条结论（不是"跑/不跑"两态）
------------------------------
* **scripts**：要跑的套件（按 ``SUITES`` 顺序）。
* **other_gates**：改动不在主套件判定面 —— 前端 → ``dev.py fe``、后端 → ``dev.py contract``、
  文档/工具/打包 → ``dev.py guards``、真机 E2E/打包校验脚本 → ``dev.py test --full``。
  这不是"通过"，是"另一条门禁负责"（指引见 :data:`GATE_HINTS`，一律给可执行的命令）。
* **uncovered**：改动落在 ``src/`` 但**没有任何套件**能静态归因（例如
  ``utils/xmlguard.py`` 的行为判据在契约层 ``web/backend/tests``）⇒ 调用方必须
  显式 SKIP（退出码 2）并指路，**绝不当成通过**。
* **full**：选择结果不可信（选跑器/主入口自身变了、全局配置变了、无法归类）
  ⇒ 退回全量 —— 宁可慢，不可假绿。

归因依据（取并集，都是"依赖"，不是"判定"）
------------------------------------------
1. **AST 导入闭包**：套件及其依赖的仓库内模块；额外识别 ``importorskip`` /
   ``import_module`` 的字符串字面量（这类套件在函数里动态导入）。
2. **文本提及**：仓库相对路径、带引号的文件名（``"xxx.py"``）、点号模块名
   （``monitor_tool.core.limit_judge``）—— 覆盖"按文件名加载 / 子进程调用"的套件
   （实测：顶层 GUI 门面被 8 个套件按文件名加载，导入图看不见）。
3. **结构冒烟**：``src/monitor_tool/**`` 的任何改动都带上 ``test_import_smoke``
   （它逐个 import 包内所有模块）。这只是"可导入"级别的判定 —— 所以它**不算**
   行为归因，单独计入 ``structural``（见 ``uncovered`` 判定）。

⚠ **ADR-6 边界**：这里读源码是为了**决定跑哪些**，不是"读源码文本做对错断言"；
   对错判定仍由各套件自己做。也别把本模块当守卫：它不判红任何产品行为。

``tests/conftest.py`` 及其导入闭包 ⇒ **全部套件**：pytest 对每个套件都会自动加载
conftest，改它等于改所有套件的环境（导入图里"没人 import conftest"是假阴性）。

用法
----
    py -3 tools/dev.py test --affected [--dry-run] [--base master] [--changed a,b]
内嵌 CLI（排障 / 复现选跑结果，不执行套件）：

    py -3 tools/_affected.py --changed src/monitor_tool/core/limit_judge.py
"""
from __future__ import annotations

import ast
import importlib.util
import os
import re
import subprocess
from collections import deque
from dataclasses import dataclass, field

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TESTS = os.path.join(ROOT, "tests")
TOOLS = os.path.join(ROOT, "tools")

#: 目录级忽略：不是产品/测试资产（工作产物、运行日志、构建产物、用户数据）。
#: 这些不进任何门禁判定；放在**最前面**判断（``deliverables/`` 等并未被 .gitignore 覆盖，
#: 会出现在 ``git ls-files --others`` 里 ⇒ 不排除就会把每次选跑都逼成全量）。
IGNORED_PREFIXES = (
    "deliverables/", ".workbuddy/", "logs/", "dist/", "build/", "archive/",
    "backups/", "web/backend/.data/", ".pytest_cache/", ".ruff_cache/",
)

#: 全局配置：改了它，任何静态归因都不再可信 ⇒ 全量。
#: （.gitignore 也在内：它决定 ``git ls-files --others`` 看见什么 —— 选跑器自身的输入。）
FULL_FILES = frozenset({
    "pyproject.toml", "requirements.txt", "requirements-dev.txt",
    "requirements.lock", ".pre-commit-config.yaml", ".gitignore",
    "mypy.ini", "pytest.ini", "setup.cfg", "tox.ini",
})
FULL_PREFIXES = (".gitea/", "data/")

#: 选跑器 / 主入口自身：它的映射逻辑一变，结论就不可信 ⇒ 全量。
SELF_PATHS = frozenset({"tools/_affected.py", "tests/run_all_tests.py"})

#: 改动由**另一条门禁**负责（前缀，按顺序匹配）。主套件若也能归因，照样跑。
OTHER_GATE_PREFIXES = (
    ("web/frontend/", "fe"),
    ("web/backend/tests/", "contract"),
    ("web/backend/", "contract"),
    ("web/", "build/guards"),
    ("docs/", "guards"),
    ("packaging/", "guards"),
    ("release/", "guards"),
    ("tools/", "guards"),
)

#: 结构冒烟（只验"可导入/可加载"，不验行为）——不计入行为归因。
STRUCTURAL_SUITES = frozenset({"test_import_smoke.py"})
#: 结构冒烟覆盖的产品面：包内任意模块（逐个 import）+ 顶层 GUI 门面（按文件加载）。
STRUCTURAL_PREFIXES = ("src/monitor_tool/",)
STRUCTURAL_FILES = frozenset({"src/自动添加监测数据_GUI.py"})

#: 未由主套件执行、也不该因改动而退回全量的一次性脚本（见 ``_TOOLS_DECLARED`` / NOT_IN_SUITES）。
MANUAL_PREFIXES = ("tests/verify_", "tests/_verify_")

#: 「另一条门禁」的人读指引（**给的是能直接敲的命令**）。
#: 为什么集中在这里：这些字样会出现在给用户看的 SKIP 提示里 —— 若门禁键没有对应的
#: 可执行命令（例如早期把 E2E 脚本笼统叫 ``manual``，而 ``dev.py manual`` 根本不存在），
#: 人照提示补跑时会在第一步就卡住。键即 ``Plan.other_gates`` 的键。
GATE_HINTS = {
    "fe": "dev.py fe（前端 tsc + eslint + vitest）",
    "contract": "dev.py contract（后端契约）",
    "build/guards": "dev.py build / dev.py guards（打包与交付守卫）",
    "guards": "dev.py guards（静态/交付守卫）",
    "test --full": "dev.py test --full（真机 E2E + 打包校验）",
    "manual": "手工跑该脚本（它不在任何门禁内）",
}


# ---------------------------------------------------------------------------
# 套件清单：单一事实源 = tests/run_all_tests.py::SUITES（不在这里抄一份）
# ---------------------------------------------------------------------------
def load_runner():
    """按文件加载主入口模块（``SUITES`` / ``E2E_SUITES`` / ``PACK_SUITES`` 的单一事实源）。

    为什么用 importlib 按文件加载：``tests/`` 不是包，直接 ``import run_all_tests``
    会依赖调用方的 sys.path；按路径加载对 dev.py / 本模块 CLI / 测试套件都一致。
    """
    path = os.path.join(TESTS, "run_all_tests.py")
    spec = importlib.util.spec_from_file_location("_run_all_tests_suites", path)
    if spec is None or spec.loader is None:      # pragma: no cover - 环境坏
        raise RuntimeError("读不到主入口：%s" % path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def load_suites() -> list[tuple[str, str, int]]:
    """主套件清单（``(名字, 脚本, 超时)`` 三元组列表）。"""
    return list(load_runner().SUITES)


def load_extra_scripts() -> list[str]:
    """E2E / PACK 套件脚本名。

    它们**不在**主套件里，但也**不是**"手跑脚本"：改它们要跑 ``dev.py test --full``。
    不区分开就会给出一个不存在的门禁名（``dev.py manual``）⇒ 人卡在第一步。
    """
    mod = load_runner()
    rows = list(getattr(mod, "E2E_SUITES", [])) + list(getattr(mod, "PACK_SUITES", []))
    return [s for _n, s, _t in rows]


# ---------------------------------------------------------------------------
# 仓库依赖图（AST 导入闭包 + 文本提及）
# ---------------------------------------------------------------------------
def _iter_py(base: str):
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = [d for d in dirnames
                       if d not in {"__pycache__", ".venv", "node_modules", ".data"}]
        for fn in filenames:
            if fn.endswith(".py"):
                yield os.path.join(dirpath, fn)


def _norm(path: str) -> str:
    """归一成仓库相对 POSIX 路径（``./x`` / 反斜杠 / 绝对路径都能吃）。"""
    p = path.strip().replace("\\", "/")
    if os.path.isabs(p):
        try:
            p = os.path.relpath(p, ROOT).replace("\\", "/")
        except ValueError:                        # Windows 跨盘符
            return p
    while p.startswith("./"):
        p = p[2:]
    return p


class RepoGraph:
    """仓库内 Python 依赖图。

    节点 = 仓库相对路径；边 = 该文件的导入（解析到仓库内模块）。

    ⚠ 解析规则刻意保守：解析不到就**不留边**（宁可少一条边，由文本提及/全量兜底），
      绝不把"解析失败"悄悄当成"没有依赖"而不留痕 —— 解析失败的文件会被
      ``unparsed`` 记录，``analyze()`` 对变更里出现 unparsed 节点时退回全量。
    """

    def __init__(self, deps: dict[str, set[str]], texts: dict[str, str],
                 dotted: dict[str, str], unparsed: set[str]):
        self.deps = deps
        self.texts = texts
        self.dotted = dotted
        self.unparsed = unparsed
        self._closure_cache: dict[str, set[str]] = {}

    # -- 构建 ---------------------------------------------------------------
    @classmethod
    def load(cls) -> "RepoGraph":
        files: list[str] = []
        for top in ("src", "web"):
            files += list(_iter_py(os.path.join(ROOT, top)))
        for base in (TESTS, TOOLS):
            for f in _iter_py(base):
                if os.path.dirname(f) == base:     # 只收根目录（子目录是夹具/归档）
                    files.append(f)
        files = sorted({_norm(f) for f in files})

        by_dotted: dict[str, list[str]] = {}
        by_basename: dict[str, list[str]] = {}
        pkg_init: dict[str, str] = {}
        dotted_of: dict[str, str] = {}
        for rel in files:
            parts = rel[:-3].split("/")
            if parts[0] in ("src", "web"):
                dotted = ".".join(parts[1:])
            else:
                dotted = parts[-1]
            dotted_of[rel] = dotted
            by_dotted.setdefault(dotted, []).append(rel)
            by_basename.setdefault(parts[-1], []).append(rel)
            if parts[-1] == "__init__" and parts[0] == "src":
                pkg_init[".".join(parts[1:-1])] = rel

        def resolve(name: str) -> list[str]:
            """把 import 的模块名解析为仓库内文件（含父包 __init__ 链）。"""
            out: list[str] = []
            parts = name.split(".")
            hit = None
            for i in range(len(parts), 0, -1):
                key = ".".join(parts[:i])
                if key in by_dotted:
                    out.extend(by_dotted[key])
                    hit = i
                    break
                if key in pkg_init:
                    out.append(pkg_init[key])
                    hit = i
                    break
            if hit is None:
                return []
            # 导入任何子模块都会执行父包 __init__ ⇒ 它们也是依赖
            for j in range(hit - 1, 0, -1):
                pk = ".".join(parts[:j])
                if pk in pkg_init:
                    out.append(pkg_init[pk])
            return out

        deps: dict[str, set[str]] = {}
        texts: dict[str, str] = {}
        unparsed: set[str] = set()
        for rel in files:
            path = os.path.join(ROOT, rel)
            try:
                src = open(path, encoding="utf-8", errors="replace").read()
            except OSError:
                unparsed.add(rel)
                continue
            texts[rel] = src
            try:
                tree = ast.parse(src, filename=path)
            except SyntaxError:
                unparsed.add(rel)
                deps[rel] = set()
                continue
            got: set[str] = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for a in node.names:
                        got.update(resolve(a.name))
                        if "." not in a.name:
                            got.update(by_basename.get(a.name, []))
                elif isinstance(node, ast.ImportFrom):
                    if node.level:
                        continue
                    if node.module:
                        got.update(resolve(node.module))
                        for a in node.names:
                            got.update(resolve(node.module + "." + a.name))
                    else:
                        for a in node.names:
                            got.update(by_basename.get(a.name, []))
                elif isinstance(node, ast.Call):
                    fn = node.func
                    fn_name = getattr(fn, "attr", None) or getattr(fn, "id", None)
                    if fn_name in ("importorskip", "import_module"):
                        for a in node.args:
                            if isinstance(a, ast.Constant) and isinstance(a.value, str):
                                got.update(resolve(a.value))
            got.discard(rel)
            deps[rel] = got
        return cls(deps, texts, dotted_of, unparsed)

    # -- 查询 ---------------------------------------------------------------
    def closure(self, start: str) -> set[str]:
        """``start`` 的传递依赖集合（不含自身）。"""
        start = _norm(start)
        if start in self._closure_cache:
            return self._closure_cache[start]
        seen: set[str] = set()
        q: deque[str] = deque([start])
        while q:
            cur = q.popleft()
            for d in self.deps.get(cur, ()):
                if d not in seen:
                    seen.add(d)
                    q.append(d)
        self._closure_cache[start] = seen
        return seen

    def mentions(self, rel: str, texts: dict[str, str] | None = None) -> set[str]:
        """返回**文本提到**该文件的文本键集合（默认全仓文本）。

        三种形态取并集：仓库相对路径 / 带引号的文件名 / 点号模块名。
        只对**变更文件**调用（每个变更扫一遍），不在建图时全量两两比对。
        """
        texts = self.texts if texts is None else texts
        pats = [re.escape(rel)]
        base = os.path.basename(rel)
        if base.endswith(".py"):
            pats.append(r"['\"]" + re.escape(base) + r"['\"]")
        dotted = self.dotted.get(rel)
        if dotted and "." in dotted:
            pats.append(r"(?<![\w.])" + re.escape(dotted) + r"(?![\w])")
        rx = re.compile("|".join(pats))
        return {k for k, txt in texts.items() if rx.search(txt)}


# ---------------------------------------------------------------------------
# 计划
# ---------------------------------------------------------------------------
@dataclass
class Plan:
    """选跑计划（``scripts`` 与四类"不跑"的原因分开登记，互不吞并）。"""

    changed: list[str] = field(default_factory=list)
    scripts: list[str] = field(default_factory=list)
    full: bool = False
    full_reason: str = ""
    other_gates: dict[str, list[str]] = field(default_factory=dict)
    ignored: list[str] = field(default_factory=list)
    uncovered: dict[str, str] = field(default_factory=dict)
    structural_only: dict[str, str] = field(default_factory=dict)
    per_file: dict[str, list[str]] = field(default_factory=dict)

    @property
    def has_findings(self) -> bool:
        """有套件可跑（或明确全量）时为真。"""
        return self.full or bool(self.scripts)

    def add_suites(self, path: str, scripts) -> None:
        """把 ``path`` 归因到的套件并入计划（去重、保留既有顺序）。"""
        got = [s for s in scripts if s]
        if got:
            self.per_file[path] = sorted(set(got))
            have = set(self.scripts)
            for s in got:
                if s not in have:
                    self.scripts.append(s)
                    have.add(s)


def _match_prefix(rel: str, prefixes) -> str | None:
    for prefix, gate in prefixes:
        if rel.startswith(prefix):
            return gate
    return None


def analyze(changed, suites=None, graph: RepoGraph | None = None,
            extra_scripts=None) -> Plan:
    """把变更路径集合映射成 :class:`Plan`（纯函数；不读 git、不跑套件）。

    ``extra_scripts`` 缺省取 ``E2E_SUITES + PACK_SUITES`` 的**脚本名**（basename，
    见 :func:`load_extra_scripts`）；测试里可显式传入以固定语义。
    """
    suites = list(load_suites() if suites is None else suites)
    graph = RepoGraph.load() if graph is None else graph
    extra_scripts = set(load_extra_scripts() if extra_scripts is None else extra_scripts)
    suite_scripts = [s for _n, s, _t in suites]
    suite_of_rel = {"tests/" + s: s for s in suite_scripts}
    plan = Plan()

    conftest = "tests/conftest.py"
    conftest_scope = graph.closure(conftest) | {conftest}
    all_suites = False

    def attribute(rel: str) -> list[str]:
        """文件 → 归因套件（导入闭包 ∪ 文本提及）。"""
        hits = {s for s in suite_scripts if rel in graph.closure("tests/" + s)}
        suite_texts = {("tests/" + s): graph.texts.get("tests/" + s, "")
                       for s in suite_scripts}
        for mentioned in graph.mentions(rel, suite_texts):
            hits.add(suite_of_rel[mentioned])
        return [s for s in suite_scripts if s in hits]

    for raw in changed:
        rel = _norm(raw)
        if not rel or rel in plan.changed:
            continue
        plan.changed.append(rel)
        is_py = rel.endswith(".py")

        if any(rel.startswith(p) for p in IGNORED_PREFIXES):
            plan.ignored.append(rel)
            continue

        if rel in SELF_PATHS:
            plan.full, plan.full_reason = True, "选跑器/主入口自身变更 ⇒ 选择结果不可信"
            continue
        if rel in FULL_FILES or rel.startswith(FULL_PREFIXES):
            plan.full, plan.full_reason = True, "全局配置/共享环境变更 ⇒ 静态归因不可信"
            continue
        if rel in graph.unparsed:
            plan.full, plan.full_reason = True, "变更文件无法被解析 ⇒ 归因不可信"
            continue
        if rel in conftest_scope:
            all_suites = True
            continue

        if rel.startswith("tests/"):
            if rel in suite_of_rel:
                plan.add_suites(rel, [suite_of_rel[rel]])
            elif os.path.basename(rel).startswith("test_"):
                plan.full, plan.full_reason = True, "未登记进 SUITES 的测试文件"
            elif os.path.basename(rel) in extra_scripts:
                plan.other_gates.setdefault("test --full", []).append(rel)
            elif rel.startswith(MANUAL_PREFIXES):
                plan.other_gates.setdefault("manual", []).append(rel)
            else:
                hits = attribute(rel)
                if hits:
                    plan.add_suites(rel, hits)
                else:
                    plan.full, plan.full_reason = True, "tests 助手无法归因 ⇒ 可能影响任何套件"
            continue

        if rel.startswith("src/"):
            if not is_py:                     # 模板/资源等：静态归因无从谈起
                plan.full, plan.full_reason = True, "src 非 Python 文件无法归因"
                continue
            hits = attribute(rel)
            structural = [s for s in suite_scripts if s in STRUCTURAL_SUITES] \
                if rel.startswith(STRUCTURAL_PREFIXES) or rel in STRUCTURAL_FILES else []
            plan.add_suites(rel, hits + [s for s in structural if s not in hits])
            # 结构冒烟**不算**行为归因（它只验"可导入/可加载"）⇒ 从归因里剔除后再判
            # 是否真有行为判据。否则「只被 test_import_smoke 静态 import」的模块会
            # 被当成"有归因"而给出绿灯 —— 那是拿可导入性冒充行为正确性。
            behavioral = [s for s in hits if s not in STRUCTURAL_SUITES]
            if not behavioral:
                if structural:
                    plan.structural_only[rel] = (
                        "只有结构冒烟（%s：只验可导入/可加载）" % "、".join(sorted(structural)))
                else:
                    plan.uncovered[rel] = "主套件无任何归因"
            continue

        # 非 src/tests：先看是否落到"另一条门禁"，再叠加能归因到的套件。
        # ⚠ 只对 ``.py`` 做文本归因：文档里提到某个路径/文件名是**叙述**，不是依赖
        #   （实测把 docs/TODO.md 归因到一支毫不相干的套件 ⇒ 无谓地跑 5 分钟）。
        hits = attribute(rel) if is_py else []
        if hits:
            plan.add_suites(rel, hits)
        gate = _match_prefix(rel, OTHER_GATE_PREFIXES)
        if gate:
            plan.other_gates.setdefault(gate, []).append(rel)
        elif rel.endswith(".md"):
            plan.other_gates.setdefault("guards", []).append(rel)
        else:
            plan.full, plan.full_reason = True, "无法归类的路径 ⇒ 退回全量"

    if all_suites:
        plan.scripts = list(suite_scripts)
        plan.per_file.setdefault("tests/conftest.py", []).append("<全部套件>")
    return plan


# ---------------------------------------------------------------------------
# git 变更集
# ---------------------------------------------------------------------------
def _git(args: list[str], timeout: int = 60):
    """跑一条 git 命令，返回 ``(rc, stdout, stderr)``（UTF-8，失败不抛）。"""
    try:
        proc = subprocess.run(["git"] + args, cwd=ROOT, capture_output=True,
                              text=True, encoding="utf-8", errors="replace",
                              timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 2, "", str(exc)
    return proc.returncode, proc.stdout or "", proc.stderr or ""


def collect_changed(base: str = "master"):
    """取变更集：``(路径列表, 说明)``；无法判定时返回 ``(None, 原因)``。

    口径（三条都算）：
      * ``git diff <merge-base>``：分支起点以来的提交 + 工作区/暂存区改动；
      * ``git ls-files --others --exclude-standard``：未跟踪的新文件；
      * 基准分支不存在时退回 ``HEAD``（只比工作区）。
    ``None`` 表示**无法判定**（不是"没有改动"）—— 调用方必须退回全量。
    """
    rc, _out, err = _git(["rev-parse", "--is-inside-work-tree"])
    if rc != 0:
        return None, "git 不可用（%s）" % (err.strip()[:120] or "rc=%d" % rc)

    ref = (base or "master").strip()
    rc, out, err = _git(["merge-base", "HEAD", ref])
    if rc != 0:
        rc2, out2, _err2 = _git(["merge-base", "HEAD", "HEAD"])
        if rc2 != 0:
            return None, "基准分支 %r 与 HEAD 都读不到" % ref
        ref, out = "HEAD", out2
        base_note = "基准分支读不到 ⇒ 只比工作区（HEAD）"
    else:
        base_note = "基准 = merge-base(HEAD, %s)" % ref
    merge_base = out.strip().splitlines()[0] if out.strip() else "HEAD"
    # 【2026-12-25 审查轮】在基准分支自身上（如直接在 master 提交）时
    # merge-base(HEAD, base) == HEAD ⇒ 只量工作区，已提交未推送的改动会被漏掉（误 SKIP）。
    # 此时改与上游跟踪分支比较（origin/master 等）；取不到或已同步则维持 HEAD。
    rc_h, out_h, _ = _git(["rev-parse", "HEAD"])
    head_sha = out_h.strip() if rc_h == 0 else ""
    if head_sha and merge_base == head_sha:
        rc_u, out_u, _ = _git(["rev-parse", "--verify", "--quiet", "@{upstream}"])
        up_sha = out_u.strip() if rc_u == 0 else ""
        if up_sha and up_sha != head_sha:
            rc_u2, out_u2, _ = _git(["merge-base", "HEAD", up_sha])
            if rc_u2 == 0 and out_u2.strip():
                merge_base = out_u2.strip().splitlines()[0]
                base_note = "基准 = merge-base(HEAD, @{upstream})"

    rc, out, err = _git(["diff", "--name-only", "--no-renames", merge_base])
    if rc != 0:
        return None, "git diff 失败（%s）" % (err.strip()[:120] or "rc=%d" % rc)
    changed = [ln for ln in out.splitlines() if ln.strip()]
    rc, out, err = _git(["ls-files", "--others", "--exclude-standard"])
    if rc != 0:
        return None, "git ls-files 失败（%s）" % (err.strip()[:120] or "rc=%d" % rc)
    untracked = [ln for ln in out.splitlines() if ln.strip()]
    merged = list(dict.fromkeys(changed + untracked))
    return merged, "%s @ %s；未跟踪 %d 个" % (base_note, merge_base[:12], len(untracked))


# ---------------------------------------------------------------------------
# 报告 / CLI
# ---------------------------------------------------------------------------
def format_plan(plan: Plan, total_suites: int) -> str:
    """把计划渲染成人读文本（dev.py 与 CLI 共用；顺序固定，便于日志比对）。"""
    lines = []
    lines.append("[affected] 变更集：%d 个文件（忽略 %d 个工作产物）"
                 % (len(plan.changed), len(plan.ignored)))
    if plan.full:
        lines.append("[affected] ⇒ 退回**全量**：%s" % plan.full_reason)
        return "\n".join(lines)
    lines.append("[affected] 选中 %d / %d 个主套件" % (len(plan.scripts), total_suites))
    for path, scripts in sorted(plan.per_file.items()):
        if scripts:
            shown = "、".join(scripts[:6]) + ("…" if len(scripts) > 6 else "")
            lines.append("  · %-58s → %d 个：%s" % (path, len(scripts), shown))
    for gate, paths in sorted(plan.other_gates.items()):
        lines.append("  · 另一条门禁 [%s] 负责 %d 个：%s"
                     % (gate, len(paths), "、".join(paths[:4])
                        + ("…" if len(paths) > 4 else "")))
    for path, why in sorted(plan.structural_only.items()):
        lines.append("  ⚠ 仅结构冒烟：%s（%s）" % (path, why))
    for path, why in sorted(plan.uncovered.items()):
        lines.append("  ❌ 主套件不判定：%s（%s）" % (path, why))
    return "\n".join(lines)


def main(argv=None) -> int:
    """CLI：只打印计划，不跑套件（排障 / 复现选跑结果）。"""
    import argparse
    ap = argparse.ArgumentParser(prog="_affected.py",
                                 description="影响面选跑计划（只打印，不执行）")
    ap.add_argument("--changed", default="", help="逗号分隔的仓库相对路径（手动指定）")
    ap.add_argument("--base", default="master", help="基准分支（默认 master）")
    args = ap.parse_args(argv)

    if args.changed:
        changed, note = [p for p in args.changed.split(",") if p.strip()], "手动指定"
    else:
        changed, note = collect_changed(args.base)
    if changed is None:
        print("[affected] 无法判定变更集：%s ⇒ 应退回全量" % note)
        return 2
    plan = analyze(changed)
    print("[affected] 来源：%s" % note)
    print(format_plan(plan, len(load_suites())))
    return 0 if plan.has_findings else 2


if __name__ == "__main__":
    raise SystemExit(main())
