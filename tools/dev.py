# -*- coding: utf-8 -*-
"""开发日常命令的**统一编排入口**（2026-10-16，方案 G10）。

为什么需要它
------------
此前每个动作都要记一条长命令 —— venv 解释器的全路径、``PYTHONPATH=`` 前缀、
``MSYS_NO_PATHCONV=1``（Git Bash 下跑 ISCC 必加）、端口/引擎模式参数……这些散落在
README / 维护者指南 / CI / 各人记忆里各一份，新人（或半年后的自己）极易记错或漏前缀。
本入口把它们固化成子命令。

设计原则（与项目纪律一致，勿违背）
----------------------------------
* **不复制判据**：每个子命令只调用既有入口（``tests/run_all_tests.py`` / pytest /
  ruff / mypy / vite / PyInstaller / ISCC），不在这里重写任何判定逻辑。
  守卫清单也**不另存一份**，直接从 ``_verify_ci_static_guard_coverage.CI_STATIC_GUARDS`` 读。
* **不静默跳过**：环境缺失（venv / node / ISCC）时**显式报错**并给安装指引 ——
  绝不做「跳过算过」这种把缺失当成功的事。
* **失败即失败**：子命令返回码原样透传，可直接串进 ``&&`` 或 CI。

用法
----
    py -3 tools/dev.py list                          # 列出全部命令
    py -3 tools/dev.py test [--full]                 # 主套件（--full 含 E2E+PACK）
    py -3 tools/dev.py test --affected [--dry-run]   # 影响面选跑（**不是全量**；提交仍须 gate）
    py -3 tools/dev.py contract                      # 后端契约测试
    py -3 tools/dev.py lint                          # ruff F,I + mypy
    py -3 tools/dev.py guards                        # 全部 CI 静态/交付守卫
    py -3 tools/dev.py gate                          # 提交前门禁：lint + test + contract + guards
    py -3 tools/dev.py fe                            # 前端 tsc + eslint + vitest
    py -3 tools/dev.py procs                         # 列出**本仓**正在运行的进程（作用域纪律）
    py -3 tools/dev.py backend [--port 8770] [--wps com|simulated|auto]
    py -3 tools/dev.py frontend                      # 前端 dev server
    py -3 tools/dev.py build [--version <全版本>]     # 前端构建 + PyInstaller（+ 安装器）
                                                # 安装器版本默认**取自产物**（build/version_info.txt），
                                                # --version 只在读不到时兜底（防 exe 与安装器配对断裂）
    py -3 tools/dev.py sign [--verify-only]           # 对 dist/*.exe 签名并验签（W1-1 内部 CA）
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
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from typing import NoReturn

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOOLS = os.path.join(ROOT, "tools")
FE = os.path.join(ROOT, "web", "frontend")
VENV_PY = os.path.join(ROOT, "web", "backend", ".venv", "Scripts", "python.exe")
SPEC = os.path.join(ROOT, "packaging", "监测报表平台_WebView.spec")
ISCC_CANDIDATES = [
    os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Inno Setup 6", "ISCC.exe"),
    r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe",
    r"C:\Program Files\Inno Setup 6\ISCC.exe",
]

sys.path.insert(0, TOOLS)


# ---------------------------------------------------------------------------
# 环境定位（缺失时显式报错，绝不静默跳过）
# ---------------------------------------------------------------------------
def _venv_python() -> str:
    if not os.path.isfile(VENV_PY):
        _fail("找不到后端 venv 解释器：%s\n"
              "  请先创建：py -3 -m venv web/backend/.venv && "
              "web/backend/.venv/Scripts/python.exe -m pip install -r web/backend/requirements.txt"
              % VENV_PY)
    return VENV_PY


def _node() -> str:
    """定位 node：环境变量 NODE_DIR 优先，其次本机便携目录，再次 PATH。

    与 ``tools/_verify_frontend_coverage_ratchet.py::_find_node`` 同口径
    （本机 node 装在便携目录、不在全局 PATH，故不能只靠 ``shutil.which``）。
    """
    env_dir = os.environ.get("NODE_DIR")
    if env_dir:
        cand = os.path.join(env_dir, "node.exe")
        if os.path.isfile(cand):
            return cand
    # 【2026-12-25 审查轮】不再写死本机用户目录：按当前用户 home + 便携目录 glob 定位
    # （等价于原固定路径，但换机/换用户后仍可用）。
    home = os.path.expanduser("~")
    portable = os.path.join(home, "AppData", "Local", "node-portable",
                            "node-v26.13.1-win-x64", "node.exe")
    if os.path.isfile(portable):
        return portable
    import glob
    cands = sorted(glob.glob(os.path.join(
        home, "AppData", "Local", "node-portable", "node-v*", "node.exe")))
    if cands:
        return cands[-1]
    import shutil
    which = shutil.which("node")
    if which:
        return which
    _fail("找不到 node。请设置环境变量 NODE_DIR 指向 node 安装目录（含 node.exe），"
          "或把 node 加入 PATH。")


def _iscc() -> str:
    for cand in ISCC_CANDIDATES:
        if cand and os.path.isfile(cand):
            return cand
    _fail("找不到 Inno Setup 编译器 ISCC.exe（查过 %s）。\n"
          "  ⚠ 默认装在**用户级**目录：%%LOCALAPPDATA%%\\Programs\\Inno Setup 6\\"
          % "、".join(c for c in ISCC_CANDIDATES if c))


def _fail(msg: str) -> NoReturn:
    """环境缺失 ⇒ **显式报错并整条命令不跑**（进程以 2 结束 = 三态里的「没查」）。

    ⚠ 这条出口是**命令级**的，不是逐格读数：它只回答「这条命令没法执行」，
    不回答「哪一格验过了」。逐格的「环境不具备所以跳过」走 `_summary` 的 2（见 `_external`）。
    """
    print("[dev] 错误：" + msg, file=sys.stderr)
    raise SystemExit(2)


# ---------------------------------------------------------------------------
# 执行
# ---------------------------------------------------------------------------
#: 本仓三态词汇里「显式跳过」那一格的退出码（铁律 2：跳过**不等于**通过）。
#:
#: 🔴 **只有本仓自己写的判定**才有资格返回它 —— `tests/run_all_tests.py` 的批次结果、
#: `tools/_verify_*.py` 守卫、`tools/sign_dist.py` 的「无产物」，以及本文件里**先做过
#: 在场检查**的那些格。**外部工具**（node / tsc / eslint / vitest / ruff / mypy /
#: pytest / ISCC / PyInstaller）的 2 各有各的意思，且多半表示「出了真问题」⇒ 一律不许
#: 直接进这个词汇表，必须先过 `_external()`。根因与一手实测见那个函数的 docstring。
SKIP_RC = 2


def _external(rc: int) -> int:
    """把**外部工具**的原始退出码翻译进三态词汇：非 0 一律 FAIL，这一族没有 SKIP。

    为什么必须有它（§229 · 台账 A-24，五条读数全是本轮现场跑出来的）
    ----------------------------------------------------------------
    `_summary` 按本仓口径把 rc=2 读成「显式跳过」（2026-10-22 为修「本地 `gate` 永远红」
    而立 —— 那时 2 确实只由本仓自己的守卫产生）。但外部工具的 2 是**它们自己**定义的：

    | 工具 | 2 的真实含义 | 本轮取证方式 |
    |---|---|---|
    | `tsc --noEmit` | 有编译错误（`DiagnosticsPresent_OutputsSkipped`） | 临时工程一行 `const x: number = "s"` ⇒ rc=2 |
    | `ruff check` | 用法/配置错 | `--select NOPE` ⇒ rc=2（`Unknown rule selector`） |
    | `mypy` | 命令行不认 | `--badflag-xyz` ⇒ rc=2 |
    | `eslint` | 模式匹配不到文件（致命错） | 指向不存在的 tsx ⇒ rc=2 |
    | `pytest` | **收集中断**（含测试文件 import 失败） | 造 `import nonexistent_module_xyz` ⇒ rc=2 |

    ⇒ 翻译之前：`dev.py fe` 遇类型错误打「tsc **SKIP**」、`dev.py lint` 遇 ruff 配置坏掉
    打「ruff F,I **SKIP**」、`dev.py contract` 遇某个契约文件 import 崩掉也打「**SKIP**」。
    三条都在 `dev.py gate` 的汇总行里 ⇒ 别的格子一绿，**整条提交前门禁以 rc=0 结束**
    = 本仓最忌讳的静默假绿（CI 的 `gate-frontend` 直接跑 tsc，rc≠0 就是红，所以缺的
    只有本地这一跳的诚实 —— A-24 登记时写的正是这一句）。

    ⚠ 反向同样重要：**本仓自己的入口不许被这个函数包住**。守卫与批次用 rc=2 表达
    「环境不具备，这一格没查」（铁律 2 要求的显式跳过），那是它们自己定义的语义；
    套上 `_external` 会把合法的 SKIP 洗成 FAIL ⇒ 本地门禁重新变成「永远红」。
    ⇒ 一条通道能不能返回 2，取决于**这个码由谁定义**（A-24 的教训原句）。
    """
    return 0 if rc == 0 else 1


def _run(argv: list[str], cwd: str = ROOT, env_extra: dict | None = None,
         label: str | None = None) -> int:
    """跑一条子命令，**原样**返回它的退出码（不翻译 —— 翻译是调用方的事，见 `_external`）。

    ⚠ 找不到可执行文件时走 `_fail` ⇒ 抛 `SystemExit(2)`，本函数**不会**返回：
    那是「整条命令没法执行」，不是「这一格跳过」。A-24 登记时那句「`_run` 本来就对
    FileNotFoundError 返回 2」在**进程退出码**上成立（fe 会以 2 结束），但它不留逐格读数，
    所以逐格的环境缺失一律由调用方**先做在场检查**再显式记 SKIP（见 `cmd_fe`）。
    """
    if label:
        print("\n[dev] >>> %s" % label)
    env = dict(os.environ)
    env.setdefault("PYTHONIOENCODING", "utf-8")
    # 与 CI job 级 env 对齐（.gitea/workflows/ci.yml 的 PYTHONUTF8: 1）
    # 让子进程的文件系统与 stdio 编码同 CI 一致，避免本地/CI 行为漂移
    env.setdefault("PYTHONUTF8", "1")
    if env_extra:
        env.update(env_extra)
    try:
        return subprocess.call(argv, cwd=cwd, env=env)
    except FileNotFoundError as exc:
        _fail("命令不存在：%s（%s）" % (argv[0], exc))


def _flatten_onedir(dist_root: str) -> str:
    """把 onedir 的 COLLECT 输出目录**平铺到 dist 根**（§344）。

    为什么要平铺：PyInstaller 的 onedir 默认产出 ``dist/<name>/`` 子目录，
    而本仓有 16 处路径常量写死 ``dist/监测数据自动添加工具.exe``（闸门 / 冒烟 /
    UAT / 实测工具 / 出包）。平铺后 ``exe`` 与 ``_internal`` 同级于 ``dist/``，
    **这些路径常量一处都不用改**，交付入口也不变。

    幂等：非 onedir 产物（没有内层目录）直接返回；重复调用无副作用。
    """
    inner = os.path.join(dist_root, "监测数据自动添加工具")
    if not os.path.isdir(inner):
        return "已是平铺形态（无内层目录）"
    # 内层若是目录=onedir；若是文件则说明形态异常，不擅自处理
    entries = os.listdir(inner)
    if not entries:
        return "内层目录为空，跳过"
    # 旧 _internal 必须先清（os.replace 到已存在的非空目录在 Windows 上会失败）
    internal = os.path.join(dist_root, "_internal")
    if os.path.isdir(internal):
        shutil.rmtree(internal, ignore_errors=True)
    moved = 0
    for name in entries:
        src = os.path.join(inner, name)
        dst = os.path.join(dist_root, name)
        if os.path.isdir(dst):
            shutil.rmtree(dst, ignore_errors=True)
        elif os.path.isfile(dst):
            os.remove(dst)
        os.replace(src, dst)
        moved += 1
    os.rmdir(inner)
    return "已平铺 %d 项到 dist 根" % moved


def _summary(results: list[tuple[str, int]]) -> int:
    """汇总各子步骤的退出码。

    ⚠ **三态**（2026-10-22 修）：本仓约定 **退出码 2 = 显式 SKIP**（环境缺失 ⇒
    显式跳过，**不是"通过"**，见 AGENTS.md 铁律 2 与 `tests/run_all_tests.py` 的
    同款口径）。此前本函数把 rc=2 也算成 FAIL ⇒ **`py -3 tools/dev.py gate`
    在本地永远返回 1**（本仓有 2 条 CI 专属守卫按设计在本地 SKIP）⇒
    「提交前门禁」这个命令**在本地永远红** ⇒ 使用者要么忽略它，要么误以为有真问题。

    ⇒ 现按三态汇总：**FAIL 才判红**；SKIP 单独计数并**显式打印**（不得读成"通过"）。
    这与权威编排器 `tests/run_all_tests.py` 的口径一致（那里 SKIP 也不算 FAIL）。

    ⚠ **但"谁可以是 2"是有主的**（§229 · A-24）：外部工具的退出码必须先过 `_external()`
    才允许进本函数的表 —— 否则一个真 FAIL 会被这张表读成「没查」（详见 `_external` 的实测表）。

    ⚠ **一格没跑成 ⇒ 整条命令以 2 结束**（同轮补）：原实现 `return 1 if n_fail else 0`
    让「所有格子都是 SKIP」也吐 0 ⇒ 外层 `&&` 与 CI 一律读成通过，而实际上**什么都没查**。
    现在只有「至少一格真 PASS」才给 0；部分跳过（本仓常态：2 条 CI 专属守卫在本地按设计 SKIP）
    仍是 0，那正是 2026-10-22 那次修复要保住的行为。
    """
    print("\n[dev] ===== 汇总 =====")
    n_pass = n_skip = n_fail = 0
    for name, rc in results:
        if rc == 0:
            label = "PASS"
            n_pass += 1
        elif rc == SKIP_RC:
            # ⚠ 不要在这里断言**原因**（§324）：rc=2 既可能是「环境缺失」，也可能是
            # 「venv 与锁版本真实不一致」——后者是**真实偏差**，不是环境问题。
            # 断言原因会让后者伪装成前者（本轮实测就是这么漏掉的）。原因一律指向
            # 该守卫自己的输出，汇总只负责「它跳过了、不等于通过」。
            label = "SKIP(rc=2 · 跳过原因见该守卫输出 · 不等于通过)"
            n_skip += 1
        else:
            label = "FAIL(rc=%d)" % rc
            n_fail += 1
        print("  %-38s %s" % (name, label))
    print("[dev] %d PASS / %d SKIP / %d FAIL（共 %d 项）"
          % (n_pass, n_skip, n_fail, len(results)))
    if n_skip:
        print("[dev] ⚠ 有 %d 项**显式跳过**（退出码 2）—— 跳过**不等于通过**，"
              "须按各项说明补跑" % n_skip)
    if n_fail:
        return 1
    if not n_pass:
        # 一格都没跑成（含 results 为空 = 汇总表塌了这种形态）⇒ 绝不返回 0（0 = 通过）。
        # §229 · A-24 同轮补：原实现 `return 1 if n_fail else 0` 让「全 SKIP」也吐 0，
        # 外层 `&&` 与 CI 都读成通过 —— 那是把"没查"洗成"查过且没问题"。
        print("[dev] ⚠ %d 项里**没有一项真跑过** ⇒ 整条命令以 2（显式跳过）结束，"
              "不返回 0" % len(results))
        return SKIP_RC
    return 0


# ---------------------------------------------------------------------------
# 子命令
# ---------------------------------------------------------------------------
def cmd_test(args) -> int:
    if getattr(args, "affected", False):
        return _cmd_test_affected(args)
    # 【§391 · 2026-11-23】原用 `sys.executable`（gate 由 `py -3` 启动 ⇒ 系统 python）。
    # 实测本机系统 Python 从 3.14.6 漂到 3.14.9（`python3149`）后**没装项目依赖**
    # ⇒ `run_all_tests` 逐套件起子进程时全部 `No module named pytest`，
    # **134 个套件同时红**、且红因与代码无关（正是本仓最忌的"整批红 ≠ 我的改动炸了"）。
    # 按 AGENTS.md 口径（解释器固定用 venv）改用 venv 启动；`run_all_tests` 内部仍以
    # `sys.executable` 起子进程 ⇒ 整条链同为 venv，依赖齐全。
    cmd = [_venv_python(), os.path.join(ROOT, "tests", "run_all_tests.py")]
    if args.full:
        cmd += ["--with-e2e", "--with-pack"]
    return _run(cmd, label="主套件%s" % ("（含 E2E+PACK，需真机 WPS）" if args.full else ""))


def _cmd_test_affected(args) -> int:
    """``test --affected``：按 git 变更集选跑主套件（W1-7 · Q-4）。

    判据边界（与 ``tests/run_all_tests.py --only-scripts`` 的分工）
    --------------------------------------------------------------
    * 归因（改哪个文件 ⇒ 哪些套件）在 ``tools/_affected.py``，本函数只做
      取变更集 → 打印计划 → 派发。
    * **选跑不是提交门禁**：``gate`` 仍是全量。这里成功时也只输出 SCOPED PASS。
    * 三种「不能给绿灯」的形态都**显式**处理，绝不静默放过：
        - 无法判定变更集（git 不可用 / 基准读不到）⇒ 退回**全量**；
        - 计划要求全量（选跑器自身 / 全局配置 / 无法归类）⇒ 退回**全量**；
        - 零套件可跑，或 ``src/`` 改动只有结构冒烟/无归因 ⇒ **SKIP（退出码 2）**
          并点名该跑哪条门禁（contract / fe / guards）—— "跳过不等于通过"。
    """
    import _affected  # tools/ 已在 sys.path（与 _verify_ci_static_guard_coverage 同款）

    suites = _affected.load_suites()
    manual = bool(getattr(args, "changed", ""))
    if manual:
        changed = [p for p in args.changed.split(",") if p.strip()]
        note = "手动指定（--changed；**不是** git 实测）"
    else:
        changed, note = _affected.collect_changed(getattr(args, "base", "master"))

    print("\n[dev] >>> 影响面选跑（不是全量；提交前仍须 py -3 tools/dev.py gate）")
    if changed is None:
        print("[affected] 无法判定变更集：%s" % note)
        print("[dev] ⇒ 退回**全量**（无法判定 ≠ 没有改动）")
        if getattr(args, "dry_run", False):
            print("[dev] DRY-RUN：未执行任何套件（不等于通过）")
            return 0
        return _run([_venv_python(), os.path.join(ROOT, "tests", "run_all_tests.py")],
                    label="主套件（选跑退回全量）")

    print("[affected] 来源：%s" % note)
    plan = _affected.analyze(changed, suites=suites)
    print(_affected.format_plan(plan, len(suites)))

    if plan.full:
        print("[dev] ⇒ 退回**全量**：%s" % plan.full_reason)
        if getattr(args, "dry_run", False):
            print("[dev] DRY-RUN：未执行任何套件（不等于通过）")
            return 0
        return _run([_venv_python(), os.path.join(ROOT, "tests", "run_all_tests.py")],
                    label="主套件（选跑退回全量）")

    if not plan.scripts:
        print("[dev] 没有任何主套件受影响 ⇒ 显式 SKIP（退出码 2）—— **跳过不等于通过**")
        for gate in sorted(plan.other_gates):
            print("[dev] 请补跑另一条门禁：%s"
                  % _affected.GATE_HINTS.get(gate, gate))
        return 2

    if getattr(args, "dry_run", False):
        print("[dev] DRY-RUN：未执行任何套件（不等于通过）；"
              "若实跑且选中套件全绿，最终退出码 = %d"
              % (0 if not (plan.uncovered or plan.structural_only) else 2))
        return 0 if not (plan.uncovered or plan.structural_only) else 2

    rc = _run([_venv_python(), os.path.join(ROOT, "tests", "run_all_tests.py"),
               "--only-scripts=" + ",".join(plan.scripts)],
              label="主套件（选跑 %d / %d 个）" % (len(plan.scripts), len(suites)))
    if rc != 0:
        return rc

    if plan.uncovered or plan.structural_only:
        print("\n[dev] ⚠ 选中套件全绿，但以下改动**主套件不判定**（不能算通过）：")
        for path, why in sorted(plan.structural_only.items()):
            print("        %s —— %s" % (path, why))
        for path, why in sorted(plan.uncovered.items()):
            print("        %s —— %s" % (path, why))
        print("[dev] ⇒ 请补跑：py -3 tools/dev.py contract"
              "（src/monitor_tool 的行为判据在契约层 web/backend/tests）")
        print("[dev] ⇒ 退出码 2 = 显式 SKIP（选跑覆盖不到这部分改动）")
        return 2
    if plan.other_gates:
        print("\n[dev] 另有改动由『另一条门禁』负责（本次**未跑**）：")
        for gate in sorted(plan.other_gates):
            print("        %s —— %s"
                  % (_affected.GATE_HINTS.get(gate, gate),
                     "、".join(plan.other_gates[gate][:4])
                     + ("…" if len(plan.other_gates[gate]) > 4 else "")))
    return 0


#: 契约批次的互斥锁文件（放 `logs/` ⇒ 不入库；与真机批次的 `.e2e_batch.lock` 同一套机制）。
CONTRACT_LOCK_REL = os.path.join("logs", ".contract_batch.lock")


def _acquire_contract_lock(path: str | None = None):
    """抢「契约批次」互斥锁。返回 ``(lock 或 None, 抢不到时的原因文本)``。

    为什么要给契约套件也上锁（§154 轮 · 陷阱清单 B-n14 的处置）：
    契约套件与真机批次不同，**不驱动 WPS**，但**共用同一份 `--basetemp` 与同一套
    读写临时目录的夹具**。实测（2026-10-31）：后台一批在飞时前台再起一批 ⇒
    **354 errors / 378 passed** 的成片 `ERROR` —— 签名是"环境自撞"，却长得像产品回归，
    排查一次要重跑两遍（≈3 分钟）+ 读日志比对。

    实现**复用** ``tests/_batch_lock.py`` 的 Windows 文件锁（``msvcrt.locking``），
    **不在这里再写一遍** —— 同一语义两处实现必然漂，那是本仓头号禁忌。
    选文件锁而不是 PID 文件正是为了回答"崩了没释放"：进程退出/被杀时 **OS 自动释放**，
    不会留下"锁还在、人已死"的坑，因此**不需要**陈旧锁判定。

    ⚠ **没有逃生开关**：真要并发跑，直接自己起 pytest（本命令不是唯一入口）；
    给一个 ``--no-lock`` 就等于把这条防线变成"提醒"，而提醒挡不住手滑。
    """
    try:
        sys.path.insert(0, os.path.join(ROOT, "tests"))
        import _batch_lock  # noqa: PLC0415 - 惰性导入：dev.py 的其它子命令不该依赖 tests/
    except Exception as exc:  # noqa: BLE001 - 拿不到锁实现 ⇒ 显式拒绝，不静默放行
        return None, ("读不到批次锁实现（tests/_batch_lock.py）：%s\n"
                      "⇒ 本轮**不跑**契约套件：宁可显式跳过，也不在无法保证互斥时开跑。" % exc)
    lock = _batch_lock.try_acquire(path or os.path.join(ROOT, CONTRACT_LOCK_REL))
    if lock is None:
        return None, ("**已有一个契约批次在跑**（锁 %s 被占用）。\n"
                      "两批并发会共用同一 `--basetemp` 与临时夹具 ⇒ 实测造出 354 errors 的**假红**\n"
                      "（看起来像产品回归，其实是环境自撞）。等它跑完再重跑；\n"
                      "确认没有别的批次在跑时，可用 `py -3 tools/dev.py procs` 看本仓进程。"
                      % (path or os.path.join(ROOT, CONTRACT_LOCK_REL)))
    return lock, ""


def cmd_contract(args) -> int:
    # 【§154 轮】先抢互斥锁：抢不到 ⇒ rc=2（显式 SKIP，**不是**通过，也不是失败）。
    lock, why = _acquire_contract_lock()
    if lock is None:
        print("\n[dev] >>> 后端契约测试")
        print("[dev] REFUSE(2) 契约批次互斥锁未抢到：\n%s" % why)
        return SKIP_RC  # 本仓自己的判定 ⇒ 2 是合法的「这一格没查」（§154）
    try:
        return _contract_run_locked()
    finally:
        lock.release()


def _contract_run_locked() -> int:
    # 【R0-1 修复 2026-10-19】**必须显式指定 --basetemp**：不指定时 pytest 用默认
    # basetemp（%TEMP%\pytest-of-<user>），收尾阶段 `cleanup_dead_symlinks` 清理父目录里
    # 已失效的 `pytest-current` 符号链接时，Windows 上 `os.unlink` 抛
    # `PermissionError: [WinError 5]`（_pytest/pathlib.py:357）⇒ 异常穿透 terminal
    # reporter ⇒ **摘要不打印、退出码非 0** ⇒ 本命令会报"假红"。
    # 父目录用系统临时目录（必然存在）：pytest 的 `basetemp.mkdir(mode=0o700)`
    # **不带 parents=True**，父目录不存在时直接 FileNotFoundError。
    # （这里走命令行参数而非 PYTEST_ADDOPTS：后者被 `shlex.split` 按 POSIX 模式切，
    #   反斜杠会被当转义符吃掉 ⇒ 路径变相对路径 ⇒ 在仓库根留下垃圾目录。）
    import tempfile
    # §229 · A-24：pytest 的 2 = **收集中断**（本轮实测：一份 import 失败的测试文件
    # ⇒ `Interrupted: 1 error during collection` + rc=2），旧口径把它读成「显式跳过」
    # ⇒ 契约文件崩了而 `gate` 可以全绿。3/4/5（内部错/用法错/一格没收上来）同理全是 FAIL。
    return _external(_run([_venv_python(), "-m", "pytest", "web/backend/tests", "-q",
                           "-p", "no:cacheprovider",
                           "--basetemp=" + os.path.join(tempfile.gettempdir(), "pytest_web")],
                          label="后端契约测试"))


def cmd_lint(args) -> int:
    # §229 · A-24：两格都是**外部工具**（ruff / mypy），它们的 2 = 用法或配置错
    # （本轮实测 `ruff check --select NOPE` ⇒ 2、`mypy --badflag-xyz` ⇒ 2），
    # 不是"跳过" ⇒ 必须过 `_external()`。否则 ruff 一升级把某个选择器名废掉，
    # `dev.py gate` 就打印「ruff F,I SKIP」并以绿收尾。
    # 【§391 · 2026-11-23】ruff 原用 `sys.executable`（gate 由 `py -3` 启动 ⇒ 系统 python）。
    # 实测本机 python3149 已无 ruff ⇒ 门禁以 `No module named ruff` 判红，而它报的是
    # **环境缺依赖**、不是代码问题。按 AGENTS.md 口径（第三方包固定在 `web/backend/.venv`，
    # `py -3` 只跑 tools 脚本）改为与 mypy 同源的 venv 解释器；检查参数与钉版一字未改。
    results = [
        ("ruff F,I", _external(_run([_venv_python(), "-m", "ruff", "check", "--select", "F,I"],
                                    label="ruff F,I（硬门禁；须用 venv 解释器）"))),
        ("mypy", _external(_run([_venv_python(), "-m", "mypy"],
                                label="mypy（须用 venv 解释器）"))),
    ]
    return _summary(results)


def _artifact_guard_argvs(name: str, plan: dict, base: str) -> list[list[str]]:
    """把 CI 里带产物的守卫调用翻成本地 argv（参数仍从 ci.yml 单源解析）。

    只处理两个「无参运行必然 SKIP」的守卫；其它守卫继续走原来的无参本体。
    缺产物时由调用方回退到无参执行，让守卫自己输出显式 SKIP(2)。
    """
    if name == "_verify_ci_executed_count.py":
        out: list[list[str]] = []
        for item in plan.get("other_judges", []):
            if item.get("name") != name or not item.get("junit"):
                continue
            argv = ["--junit", item["junit"]]
            if item.get("expected_dir"):
                argv += ["--expected-dir", item["expected_dir"]]
            out.append(argv)
        return out
    if name == "_verify_diff_coverage.py" and base:
        return [["--coverage-json", item["json"], "--base", base,
                 "--source", item["source"], "--threshold", item["threshold"]]
                for item in plan.get("diff_judges", [])]
    return []


def _artifact_argv_paths(argv: list[str]) -> list[str]:
    """取出守卫 argv 里 ``--junit`` / ``--coverage-json`` 指向的产物路径。"""
    paths: list[str] = []
    for i, token in enumerate(argv[:-1]):
        if token in ("--junit", "--coverage-json"):
            paths.append(argv[i + 1])
    return paths


def cmd_guards(args) -> int:
    import _verify_ci_static_guard_coverage as cov  # 单一事实源：不另存清单
    # ⚠ 守卫清单**由注册表派生**（tools/_guards.toml）⇒ 注册表读不出来时清单会为空。
    #   空清单绝不能被当成"零守卫通过"（= 假绿）⇒ 显式判红。
    if not cov.CI_STATIC_GUARDS:
        print("[dev] ❌ 守卫清单为空（注册表 %s 读不出来？）—— 不得当作『零守卫通过』"
              % getattr(cov, "_REGISTRY_REL", "tools/_guards.toml"))
        print("     注册表错误：%s" % getattr(cov, "_REGISTRY_ERROR", "(未知)"))
        return 1
    plan = ci_precheck_plan()
    base = (getattr(args, "base", "") or "").strip()
    results: list[tuple[str, int]] = []
    for name in cov.CI_STATIC_GUARDS:
        path = os.path.join(TOOLS, name)
        if not os.path.isfile(path):
            results.append((name, 1))
            continue
        argvs = _artifact_guard_argvs(name, plan, base)
        if argvs and plan.get("problems"):
            print("[dev] ❌ %s 需要 ci.yml 产物计划，但计划解析不完整：%s"
                  % (name, "；".join(plan["problems"])))
            results.append((name, 1))
            continue
        if argvs:
            missing = [rel for argv in argvs for rel in _artifact_argv_paths(argv)
                       if not os.path.isfile(os.path.join(ROOT, rel))]
            if not missing:
                worst = 0
                for argv in argvs:
                    rc = _run([_venv_python(), path, *argv],
                              label="%s %s" % (name, " ".join(argv)))
                    worst = max(worst, rc)
                results.append((name, worst))
                continue
            print("[dev] %s 的 CI 产物不在场（%s）⇒ 回退无参执行，"
                  "由守卫显式 SKIP(2)；先跑 `dev.py precheck --keep` 再复跑 guards。"
                  % (name, "、".join(missing)))
        results.append((name, _run([_venv_python(), path])))
    return _summary(results)


#: ci.yml 里那条「带阈值的覆盖率步」在本地的产物名（与 CI 同名 ⇒ 守卫读的是同一份）
CI_YAML_REL = os.path.join(ROOT, ".gitea", "workflows", "ci.yml")


#: CI 里所有产物路径的相对根（`$GITHUB_WORKSPACE/repo/`）—— 本地等价路径就是仓库根。
#: 解析出的每个路径都要摘掉这个前缀，否则本地会去找一个不存在的位置。
_CI_GH_ROOT = "$GITHUB_WORKSPACE/repo/"


def _ci_logical_lines(ci_text: str) -> list[str]:
    """把 bash 续行拼回逻辑行（容忍 CRLF）—— 否则一条 pytest 命令会被拆成五行。"""
    return re.sub(r"\\[ \t]*\r?\n[ \t]*", " ", ci_text).splitlines()


def _ci_tokens(line: str) -> list[str]:
    """尽力切词。`$VAR` 原样保留（本仓不在这里做 shell 展开），切不开就退回按空白切。"""
    try:
        return shlex.split(line, posix=True)
    except ValueError:
        return line.split()


def _ci_path(tok: str) -> str:
    """摘掉 CI 的仓库根前缀 ⇒ 本地等价路径。"""
    return tok[len(_CI_GH_ROOT):] if tok.startswith(_CI_GH_ROOT) else tok


def _ci_opt(toks: list[str], name: str) -> str:
    """取 `--name=value` / `--name value` 的值；没有 ⇒ 空串（不猜默认值）。"""
    for i, t in enumerate(toks):
        if t == name and i + 1 < len(toks):
            return toks[i + 1]
        if t.startswith(name + "="):
            return t[len(name) + 1:]
    return ""


def _ci_cov_json(toks: list[str]) -> str:
    """取 `--cov-report=json:<路径>` 里的路径。

    ⚠ **这一格必须独立实现**：它用**冒号**分隔，而 `--cov-report=term` / `--cov-report=xml:y`
      又是别的形态；用通用等号解析会返回空串却让整条解析「看起来成功」（§325 实测踩到，
      当时自证没查这个字段 ⇒ 假绿）。从此每个关键字段都进 `problems`。
    """
    for t in toks:
        if t.startswith("--cov-report=json:"):
            return _ci_path(t[len("--cov-report=json:"):])
    return ""


def _ci_pytest_targets(toks: list[str]) -> list[str]:
    """取 `-m pytest` 之后、第一个以 `-` 开头 token 之前的位置参数（= 用例目标）。"""
    try:
        k = toks.index("pytest")
    except ValueError:
        return []
    out: list[str] = []
    for t in toks[k + 1:]:
        if t.startswith("-"):
            break
        out.append(_ci_path(t))
    return out


def ci_precheck_plan(ci_text: str | None = None) -> dict:
    """从 `ci.yml` 解析出**本地可复跑的全部 CI 专属判据**（口径单源，本地不另存一份）。

    :return: ``{"cov_steps": [...], "diff_judges": [...], "other_judges": [...],
              "problems": [...]}``
        * ``cov_steps``：产覆盖率/junit 产物的 pytest 步（**含没有 --cov-fail-under 的步**，
          例如桌面外壳那一步 —— 旧解析器把它漏了，所以本地只能量主套件一路）；
        * ``diff_judges``：`_verify_diff_coverage.py` 的调用（**`source` 从 CI 文本读**：
          外壳那一路的 source 是 `web/desktop_shell.py`，与它的 `--cov=web` 不同）；
        * ``other_judges``：其余 `_verify_*.py` 调用（frozen-layer / ci-executed-count）；
        * ``problems``：解析缺陷（非空 ⇒ 调用方必须 fail-closed，**不得**拿残缺计划去跑）。

    读不到就返回空表 + problems —— 绝不"猜一组默认值"：猜出来的那组会与 CI 安静地不一致，
    而那正是「本地绿、CI 红」病灶的复制品。
    """
    if ci_text is None:
        try:
            with open(CI_YAML_REL, encoding="utf-8") as fh:
                ci_text = fh.read()
        except OSError as exc:
            print("[dev] 读不到 %s：%r ⇒ 不猜参数" % (CI_YAML_REL, exc), file=sys.stderr)
            return {"cov_steps": [], "diff_judges": [], "other_judges": [],
                    "problems": ["读不到 %s" % CI_YAML_REL]}

    cov_steps: list[dict] = []
    diff_judges: list[dict] = []
    other_judges: list[dict] = []
    problems: list[str] = []

    for line in _ci_logical_lines(ci_text):
        # ⚠ 只认**真命令**：CI 里有大量注释提到脚本体、也有 echo 提示行；
        #   不过滤会把注释当调用 ⇒ 切词后根本没有 `.py` token（§325 实测 StopIteration）。
        code = line.split("#")[0]
        if not code.strip() or "echo " in code:
            continue
        toks = _ci_tokens(code)
        if "-m pytest" in code and "--cov=" in code:
            cov_steps.append({
                "targets": _ci_pytest_targets(toks),
                "cov": _ci_opt(toks, "--cov"),
                "branch": "--cov-branch" in toks,
                "fail_under": _ci_opt(toks, "--cov-fail-under"),
                "json": _ci_cov_json(toks),
                "junit": _ci_path(_ci_opt(toks, "--junitxml")),
            })
        elif "_verify_diff_coverage.py" in code:
            diff_judges.append({
                "json": _ci_path(_ci_opt(toks, "--coverage-json")),
                "source": _ci_opt(toks, "--source"),
                "threshold": _ci_opt(toks, "--threshold"),
            })
        elif ("_verify_frozen_layer_coverage.py" in code or "_verify_ci_executed_count.py" in code
              # 【§386】把 installer_version 也纳入：它纯文本比对、毫秒级，且守的是
              #   安装器版本口径（A-37 · WP-12 起：无兜底 + 漏传 /DAppVersion 即 #error 失败；
              #   旧口径里 §383、§386 连着两轮漏同步 installer.iss 兜底，都是到 gate 才发现
              #   —— 那时已经重建完了）。放进 precheck 就能"改完立刻发现"。
              or "_verify_installer_version.py" in code):
            scripts = [t for t in toks if t.endswith(".py")]
            if not scripts:
                continue
            other_judges.append({
                "name": os.path.basename(scripts[0]),
                "coverage_json": _ci_path(_ci_opt(toks, "--coverage-json")),
                "junit": _ci_path(_ci_opt(toks, "--junit")),
                "expected_dir": _ci_opt(toks, "--expected-dir"),
                "selftest": "--selftest" in toks,
                "script": scripts[0],
            })

    # ---- 解析自证：每个关键字段都必须解出来（空值不算成功）----
    if not cov_steps:
        problems.append("ci.yml 里一步带 --cov= 的 pytest 都没解出")
    for n, s in enumerate(cov_steps, 1):
        if not s["targets"]:
            problems.append("覆盖率步 %d 解不出 pytest 目标" % n)
        if not s["cov"]:
            problems.append("覆盖率步 %d 解不出 --cov 范围" % n)
        if not s["json"]:
            problems.append("覆盖率步 %d 解不出 --cov-report=json 产物" % n)
    if len({s["json"] for s in cov_steps}) != len(cov_steps):
        problems.append("两步解出了同一个覆盖率产物 ⇒ 解析错位")
    if not diff_judges:
        problems.append("ci.yml 里没解出 _verify_diff_coverage 调用")
    for j in diff_judges:
        if not (j["json"] and j["source"] and j["threshold"]):
            problems.append("增量判据字段缺失：%r" % j)

    return {"cov_steps": cov_steps, "diff_judges": diff_judges,
            "other_judges": other_judges, "problems": problems}


def ci_coverage_steps(ci_text: str | None = None) -> list[dict]:
    """**薄壳**：只返回**带阈值**的覆盖率步，字段沿用旧名（`scope`/`report_json`）。

    为什么是薄壳而不是另一份正则（§325）：解析口径只能有一个源 —— 两份正则迟早分叉，
    而分叉的表现是「本地量到的与 CI 判的不是一回事」，比没有本地补跑更危险。
    行为与重构前一致：没有 `--cov-fail-under` 的步（如桌面外壳那一步）**不**算覆盖率步。
    """
    plan = ci_precheck_plan(ci_text)
    return [{"scope": s["cov"], "branch": s["branch"], "fail_under": s["fail_under"],
             "report_json": s["json"]}
            for s in plan["cov_steps"] if s["fail_under"]]

def cmd_diffcov(args) -> int:
    """``dev.py diffcov --base <上一发版提交>`` —— 用 **CI 同一把尺子**本地量一次增量覆盖率。

    存在理由（§192 · 陷阱 B-n17）：这条判据此前**只在 CI 执行** ——
    `run_all_tests.py` 不带 `--cov` ⇒ 全仓只有 CI 那条命令会产 `coverage-main.json`
    ⇒ `dev.py gate` 的绿**从来不含它**（本轮就是发版之后才被它顶红一格：
    `MISS weather_sync.py:246/247` ⇒ 81.82% < 90%）。
    ⚠ 口径两条都要对上，否则等于没量：① **阈值/范围/分支口径从 ci.yml 读**（不在这里抄一份）；
       ② **基线要和 CI 同一个** —— CI 的 push 事件用 `github.event.before`（整批 push 前的分支尖端），
       所以这里要填**上一发版提交**，填 `HEAD~1` 只会量到最后一笔（那正是"本地过、CI 红"的来源）。
    """
    steps = ci_coverage_steps()
    if not steps:
        print("[dev] ❌ ci.yml 里读不到带阈值的覆盖率步 ⇒ 显式失败（不猜一组默认参数）")
        return 1
    step = steps[0]
    if args.scope:
        want = [s for s in steps if args.scope in s["scope"]]
        if not want:
            print("[dev] ❌ --scope=%r 不在 ci.yml 的覆盖率步里：%s"
                  % (args.scope, [s["scope"] for s in steps]))
            return 1
        step = want[0]
    if not step["report_json"]:
        print("[dev] ❌ 那一步没有 --cov-report=json:<产物> ⇒ 增量的分母没地方来（不猜文件名）")
        return 1
    base = (args.base or "").strip()
    if not base:
        print("[dev] 必须显式给基线：--base <上一发版提交>（CI 用的是整批 push 前的分支尖端）")
        print("      现取上一条发版提交：git log --grep='发版 v' --format=%h -1")
        print("[dev] ⇒ 显式 SKIP（退出码 2），**跳过不等于通过**")
        return 2
    parent = os.path.dirname(args.basetemp) or args.basetemp
    os.makedirs(parent, exist_ok=True)
    cmd = [_venv_python(), "-m", "pytest", "tests", "-q", "-rs", "-p", "no:cacheprovider",
           "--basetemp=%s" % args.basetemp, "--cov=%s" % step["scope"]]
    if step["branch"]:
        cmd.append("--cov-branch")
    cmd += ["--cov-report=term", "--cov-fail-under=%s" % step["fail_under"],
            "--cov-report=json:%s" % step["report_json"]]
    print("[dev] 覆盖率步参数（**全部来自 ci.yml**）：scope=%s ‖ branch=%s ‖ fail-under=%s ‖ 产物=%s"
          % (step["scope"], step["branch"], step["fail_under"], step["report_json"]))
    rc = _external(_run(cmd, label="主套件（CI 同形 + 覆盖率 JSON）"))
    if rc != 0:
        print("[dev] 覆盖率/测试那一步 rc=%d ⇒ 先修它，增量覆盖率**不单独判**（不静默放行）" % rc)
        return rc
    return _run([_venv_python(), os.path.join(TOOLS, "_verify_diff_coverage.py"),
                 "--coverage-json", step["report_json"], "--base", base,
                 "--source", step["scope"], "--threshold", str(args.threshold)],
                label="增量覆盖率（与 CI 同一把尺子，基线=%s）" % base)

def cmd_precheck(args) -> int:
    """``dev.py precheck --base <上一发版提交>`` —— **推送前**把 CI 专属判据在本地补跑一遍。

    存在理由（§325）：本地 `dev.py guards` 里有 3 项永远是 SKIP（`diff_coverage` /
    `frozen_layer_coverage` / `ci_executed_count`），因为它们要 CI 才能产出 junit 与
    coverage JSON。于是「本地全绿、推上去 CI 红」反复发生（§320 就栽在增量覆盖率）。
    `dev.py diffcov` 只覆盖其中**一路**（主套件），契约与桌面外壳两路量不到。

    本命令把 `ci.yml` 里的**全部**这类调用原样补跑：解析参数（不抄第二份）→ 产三份
    coverage JSON + 两份 junit → 逐条判。约 8–12 分钟（主套件带覆盖率占大头）。

    ⚠ 基线必须显式给，且要与 CI 同口径：CI 的 push 事件用 `github.event.before`
      （整批 push 前的分支尖端）。**推送前**本地取 `origin/master` 即等价；
      填 `HEAD~1` 只会量到最后一笔 —— 那正是「本地过、CI 红」的来源。
    """
    plan = ci_precheck_plan()
    if plan["problems"]:
        print("[dev] ❌ ci.yml 解析不完整，拒绝用残缺计划补跑（不猜参数）：")
        for p in plan["problems"]:
            print("       · %s" % p)
        return 1

    base = (args.base or "").strip()
    if not base:
        print("[dev] 必须显式给基线：--base <上一发版提交 / origin/master>")
        print("      推送前等价基线：git rev-parse origin/master")
        print("[dev] ⇒ 显式 SKIP（退出码 2），**跳过不等于通过**")
        return 2

    if args.plan:
        print("[dev] ===== 补跑计划（全部来自 ci.yml，未执行）=====")
        for s in plan["cov_steps"]:
            print("  覆盖率步 : pytest %s ‖ --cov=%s ‖ branch=%s ‖ floor=%s ‖ json=%s ‖ junit=%s"
                  % (" ".join(s["targets"]), s["cov"], s["branch"],
                     s["fail_under"] or "-", s["json"], s["junit"] or "-"))
        for j in plan["diff_judges"]:
            print("  增量判据 : %s ← source %s (≥%s%%)"
                  % (j["json"], j["source"], j["threshold"]))
        for o in plan["other_judges"]:
            print("  其余判据 : %s %s%s%s"
                  % (o["name"], "selftest" if o["selftest"] else o["coverage_json"] or o["junit"],
                     (" --expected-dir " + o["expected_dir"]) if o["expected_dir"] else "", ""))
        print("[dev] 基线 = %s" % base)
        return 0

    # ⚠ **判完即清**（§325）：`_verify_frozen_layer_coverage` / `_verify_diff_coverage`
    #    只读产物、**不校验产物新鲜度**。产物留在工作树里 ⇒ 之后有人改了 `src/**` 却没重跑
    #    本命令时，`dev.py guards` 会拿**过期产物**判 PASS —— 那是本仓最忌讳的「绿着但已失去
    #    判别力」。所以默认清理；要排查时用 `--keep`（会打印警告）。
    produced = [s["json"] for s in plan["cov_steps"]] + \
               [s["junit"] for s in plan["cov_steps"] if s["junit"]]

    def _cleanup_artifacts() -> None:
        for rel in produced:
            path = os.path.join(ROOT, rel)
            try:
                if os.path.exists(path):
                    os.remove(path)
            except OSError as exc:  # 删不掉不影响判定，但要说出来
                print("[dev] ⚠ 清理产物失败 %s：%r" % (rel, exc))

    try:
        return _run_precheck(plan, base, args.basetemp)
    finally:
        if args.keep:
            print("[dev] ⚠ --keep：产物已保留（%s）—— 注意 `dev.py guards` 会拿它们判 PASS，"
                  "改了 src/ 而未重跑就是假绿" % "、".join(produced))
        else:
            _cleanup_artifacts()


def _run_precheck(plan: dict, base: str, tmp_root: str) -> int:
    """`cmd_precheck` 的执行主体（产物清理由调用方在 `finally` 里做）。"""
    # pytest 的 getbasetemp 用 ``basetemp.mkdir(mode=0o700)``（不带 parents）⇒ 父目录
    # 不存在时首次运行会直接 FileNotFoundError（干净机器 / Temp 被清理后）。
    os.makedirs(tmp_root, exist_ok=True)
    # ---- 第一步：按 ci.yml 的三步产覆盖率/junit 产物 ----
    for n, s in enumerate(plan["cov_steps"], 1):
        # 覆盖率数据文件按产物名分开：否则后一步会把前一步的 .coverage 覆盖掉
        cov_file = os.path.join(tmp_root, ".coverage.%d" % n)
        cmd = [_venv_python(), "-m", "pytest", *s["targets"],
               "-q", "-rs", "-p", "no:cacheprovider",
               "--basetemp=%s" % os.path.join(tmp_root, "bt%d" % n),
               "--cov=%s" % s["cov"]]
        if s["branch"]:
            cmd.append("--cov-branch")
        if s["fail_under"]:
            cmd.append("--cov-fail-under=%s" % s["fail_under"])
        if s["junit"]:
            cmd += ["-o", "junit_family=xunit1", "--junitxml=%s" % s["junit"]]
        cmd += ["--cov-report=json:%s" % s["json"]]
        # ★ 与 CI 那条覆盖率步同形：ci.yml 里显式写 `PYTHONPATH=`（清空继承值）。
        #   本机 shell 的 PYTHONPATH 被工具沙箱 shim 占用时，pytest 会把 shim 里的
        #   插件/fixture 重复注册 ⇒ 545 errors、覆盖率掉到 39.5%（CI 同命令 951 passed/91%）。
        #   ⇒ 本地补跑也必须清空，否则"本地补跑"量与 CI 根本不是同一件事。
        env = {"COVERAGE_FILE": cov_file, "PYTHONPATH": ""}
        rc = _external(_run(cmd, env_extra=env,
                            label="覆盖率步 %d/%d（%s ⇒ %s）"
                                  % (n, len(plan["cov_steps"]), s["cov"], s["json"])))
        if rc != 0:
            print("[dev] 覆盖率步 %d 失败（rc=%d）⇒ 后续增量判据**不再单独判**"
                  "（拿残缺产物去判 = 静默放行）" % (n, rc))
            return rc

    # ---- 第二步：逐条跑判据（参数全部来自 ci.yml）----
    results: list[tuple[str, int]] = []
    for j in plan["diff_judges"]:
        results.append(("增量覆盖率 %s" % j["json"],
                        _external(_run([_venv_python(), os.path.join(TOOLS, "_verify_diff_coverage.py"),
                                        "--coverage-json", j["json"], "--base", base,
                                        "--source", j["source"], "--threshold", j["threshold"]],
                                       label="增量覆盖率（%s，基线 %s）" % (j["source"], base)))))
    for o in plan["other_judges"]:
        argvs = []
        if o["selftest"]:
            argvs.append(["--selftest"])
        elif o["coverage_json"]:
            argvs.append(["--coverage-json", o["coverage_json"]])
        elif o["junit"]:
            argv = ["--junit", o["junit"]]
            if o["expected_dir"]:
                argv += ["--expected-dir", o["expected_dir"]]
            argvs.append(argv)
        else:
            # 【§386】纯无参守卫（如 installer_version 的本体调用）**必须**跑本体。
            #   原实现 if/elif 三分支都不命中 ⇒ argvs 留空 ⇒ 下面的 for 不执行 ⇒
            #   该判据**静默跳过**（既不 PASS 也不 FAIL，等于没补跑）。这正是本仓
            #   最忌的"绿着但已失去判别力"：计划里列着它，实际一次都没执行。
            argvs.append([])
        for extra in argvs:
            results.append(("%s %s" % (o["name"], " ".join(extra)),
                            _external(_run([_venv_python(), os.path.join(TOOLS, o["name"]), *extra],
                                           label="%s %s" % (o["name"], " ".join(extra))))))
    print("\n[dev] ===== precheck 汇总（与 CI 同一把尺子）=====")
    n_fail = 0
    for name, rc in results:
        if rc == 0:
            print("  %-58s PASS" % name)
        else:
            print("  %-58s FAIL(rc=%d)" % (name, rc))
            n_fail += 1
    print("[dev] %d PASS / %d FAIL（共 %d 项）；基线 = %s"
          % (len(results) - n_fail, n_fail, len(results), base))
    if n_fail:
        print("[dev] ⚠ 推送前必须修掉 —— 这些判据 CI 会判红，本地不补跑就只是把排队往前挪")
        return 1
    print("[dev] ✅ CI 专属判据本地全部通过（增量覆盖率 + 冻结层 + 执行计数）")
    return 0


def cmd_gate(args) -> int:
    # 复用各子命令（判据单一源）；test 取默认档（--full 由调用方显式跑）
    results: list[tuple[str, int]] = []
    results.append(("lint", cmd_lint(args)))
    results.append(("test", cmd_test(argparse.Namespace(full=False, affected=False))))
    _contract_rc = cmd_contract(args)
    # contract 返回 2 只可能是互斥锁被占用（没跑），不是"环境缺失可放行"：
    # 提交门禁不得把它计成 SKIP 后以 3 PASS 放行。
    if _contract_rc == SKIP_RC:
        print("[dev] ❌ contract 未执行（互斥锁被占用 / 显式跳过）⇒ 提交门禁判红")
        _contract_rc = 1
    results.append(("contract", _contract_rc))
    results.append(("guards", cmd_guards(args)))
    return _summary(results)


def _e2e_batch_held_by_other() -> str:
    """探「真机批次锁」是否被**别的进程**持有。返回人类可读的凭据串，没被占用则返回空串。

    为什么要它（§177 H3 · 2026-11-02 实测）：``dev.py procs`` 原先只按
    ``CommandLine -like '*<本仓绝对路径>*'`` 过滤，**相对路径启动**的真机批次不在射程里
    ⇒ 它说"没有正在运行的进程"，而实际上有一个批次正在驱动 WPS ⇒ 我据此起了第二个批次，
    两批互抢 COM 与清理层，白烧 70 分钟。"有没有批次在飞"这件事本来就有一条
    **不依赖命令行**的权威信号：批次自己抢的那把 Windows 文件锁。

    实现**复用** ``tests/_batch_lock.py``（与真机批次同一把锁、同一套 msvcrt 逻辑），
    不在这里再写一遍 —— 同一语义两处实现必然漂（本仓头号禁忌）。
    抢到就立刻释放；持锁进程死亡时 **OS 自动释放** ⇒ 不会出现"锁还在、人已死"的假占用。
    """
    try:
        sys.path.insert(0, os.path.join(ROOT, "tests"))
        import _batch_lock  # noqa: PLC0415 - 惰性导入：其它子命令不该依赖 tests/
    except Exception as exc:  # noqa: BLE001 - 探不到就当探不到，**不许**因此报"干净"
        return "探测失败（读不到锁实现 tests/_batch_lock.py：%r）⇒ **按在飞处理**" % (exc,)
    lock = _batch_lock.try_acquire(os.path.join(ROOT, _batch_lock.LOCK_REL))
    if lock is None:
        return ("logs/.e2e_batch.lock 被另一个进程持有"
                " ‖ mtime=%s" % _mtime_str(os.path.join(ROOT, _batch_lock.LOCK_REL)))
    lock.release()
    return ""


def _mtime_str(path: str) -> str:
    """锁文件的最后修改时刻（只用于"看起来是什么时候起的"，不参与判定）。"""
    try:
        return time.strftime("%m-%d %H:%M:%S",
                             time.localtime(os.path.getmtime(path)))
    except OSError:
        return "?"


def cmd_procs(args) -> int:
    """列出**本仓**正在运行的进程 —— 作用域纪律的现成做法。

    为什么要有这条命令（2026-07-20 作用域事故）
    ------------------------------------------
    排查"是不是还有别的进程在驱动 WPS / 动我的夹具"时，**最容易**顺手写一条
    系统级进程枚举（``Get-CimInstance Win32_Process`` 全量 + 读 ``CommandLine``），
    于是**别的项目的进程命令行被一并物化并读了出来** —— 那是越界：
    本仓没有理由知道同机其它项目在跑什么、命令行里有什么路径。

    ⇒ 本命令把过滤条件写在**查询里**（WQL 的 ``LIKE``，服务端过滤）：
    **只有命令行里含本仓路径的进程会被物化**，别的项目的进程连"被列出来"都不会发生。
    打印时再把本仓路径前缀**剥掉**，输出只剩仓库相对路径。

    ⚠ 想问"WPS 是否被占用"请用 ``tools/_verify_wps_idle.py``（只比**映像名**，
       连命令行都不读）—— 那才是本仓对 WPS 红线的既有判据。
    """
    root = ROOT.replace("'", "''")
    # ⚠ 不用 str.format：PowerShell 的 `ForEach-Object { ... }` 里的花括号会被
    #   当成 format 的替换域（KeyError）。故用字符串拼接。
    # ⚠ WQL **不支持**对 Win32_Process.CommandLine 做 LIKE（实测"无效查询"），
    #   所以分两步：① `-Filter` 按**映像名**在服务端缩小（别的名字根本不会被查）；
    #   ② 按本仓路径在 **shell 内**过滤 —— 输出里只会有本仓的进程，
    #   **别项目的命令行不会进入 agent 上下文**。
    names = args.names or "python.exe,pythonw.exe,py.exe,node.exe,WPS.exe,et.exe,wps.exe"
    # 映像名只允许文件名形态：既防 PowerShell/WQL 引号注入，也避免拼出非法 WQL。
    safe_names = [n.strip() for n in names.split(",")
                  if n.strip() and re.fullmatch(r"[A-Za-z0-9_.\-]+", n.strip())]
    if not safe_names:
        print("! --names 里没有合法的映像名（只接受文件名形态，如 python.exe）")
        return 1
    wql = " OR ".join("Name='%s'" % n for n in safe_names)
    ps = ("[Console]::OutputEncoding=[System.Text.Encoding]::UTF8;$ErrorActionPreference='Stop';"
          "Get-CimInstance Win32_Process -Filter \"" + wql + "\" | "
          "Where-Object { ($_.CommandLine -and $_.CommandLine -like '*" + root + "*') "
          "-or ($_.ExecutablePath -and $_.ExecutablePath -like '*" + root + "*') } | "
          "ForEach-Object { \"$($_.ProcessId)`t$($_.Name)`t$($_.CommandLine)\" }")
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=30)
    except subprocess.TimeoutExpired:
        print("! 查询超时（30s）—— 进程枚举未完成，不等于『没有本仓进程』")
        return 1
    if r.returncode != 0:
        print("! 查询失败（rc=%d）：%s" % (r.returncode, (r.stderr or "").strip()[:300]))
        return 1
    rows = []
    for line in (r.stdout or "").splitlines():
        if not line.strip():
            continue
        parts = line.split("\t")
        if len(parts) < 3:
            continue
        pid, name, cmd = parts[0], parts[1], parts[2]
        # 剥掉本仓路径前缀 ⇒ 输出里不再带绝对路径（也不会带出别处的路径）
        cmd = cmd.replace(ROOT + "\\", "").replace(ROOT, "<repo>")
        rows.append((pid, name, cmd))
    # 【§177 H3】"列表为空"不等于"机器干净"：命令行不含本仓绝对路径的启动（相对路径启动）
    #   压根不在过滤射程里。批次自己那把 **Windows 文件锁**才是不依赖命令行的权威信号。
    held = _e2e_batch_held_by_other()
    if held:
        print("⚠⚠ **有一个真机批次正在飞**（%s）⇒ 现在**不许**再起批次、"
              "也不许跑主套件 / 构建。" % held)
        print("     锁是被 OS 跟踪的文件锁：持锁进程退出或被杀时自动释放 ⇒ 这条读数**不会**"
              "是「锁还在、人已死」的假象。")
    if not rows:
        if held:
            print("! 但下面的命令行过滤**看不见它**（相对路径启动时命令行里没有本仓绝对路径）：")
            print("  本仓进程枚举：0 个 ‖ 批次锁：**被占用** ⇒ 结论按「有批次在飞」算，"
                  "别按「机器干净」算")
        else:
            print("本仓当前没有正在运行的进程（且没有批次锁在飞）。")
        return 0
    print("本仓正在运行的进程（%d 个；已剥离仓库路径前缀）：" % len(rows))
    for pid, name, cmd in rows:
        print("  %-8s %-18s %s" % (pid, name, cmd))
    return 0


#: `dev.py fe` 的三格：`(格子名, 入口脚本（相对 web/frontend）, 参数, 打印用标签)`。
#: 做成表而不是三段复制：①在场检查与退出码翻译只写一遍（同一语义两处实现必然漂）；
#: ②新增一格不会漏掉「先查在不在场」这一步 —— 漏了就退回 A-24 那个形状。
FE_TOOLS: tuple[tuple[str, str, list[str], str], ...] = (
    ("tsc", "node_modules/typescript/bin/tsc", ["--noEmit"], "tsc --noEmit"),
    ("eslint", "node_modules/eslint/bin/eslint.js", ["src"], "eslint src"),
    ("vitest", "node_modules/vitest/vitest.mjs", ["run"], "vitest run"),
)


def cmd_fe(args) -> int:
    """前端三查（tsc / eslint / vitest）。

    §229 · A-24 的两条口径：
    ① 三格的原始退出码**必须过 `_external()`** —— `tsc` 的 2 = 「有编译错误」，
       在旧口径里被 `_summary` 读成「显式跳过」⇒ 本地这一跳永远不会因类型错误而 FAIL。
    ② 唯一合法的 SKIP 是**这一格的入口脚本不在场**（前端依赖没装）—— 那就先查再显式记 2，
       并把缺的是哪个文件、怎么补打印出来；不查就跑会让「没装依赖」长成「跑挂了」。
    """
    node = _node()
    # Node 26+ 内置了进程级 Web Storage getter，会遮蔽 jsdom 的 localStorage
    # （vitest < 5 的 getWindowKeys 把它当"global 已有键"跳过，见 vitest#10867）；
    # 用 --no-experimental-webstorage 关掉进程级 Web Storage，jsdom 的隔离 Storage
    # 才会正常投影到 window。只对 major>=25 传该 flag：Node 22 不认会 bad option。
    fe_env = None
    try:
        node_major = int(str(subprocess.check_output(
            [node, "--version"], text=True).strip().lstrip("v")).split(".")[0])
        if node_major >= 25:
            fe_env = {"NODE_OPTIONS": "--no-experimental-webstorage"}
    except (OSError, ValueError, subprocess.CalledProcessError):
        pass
    results: list[tuple[str, int]] = []
    for name, entry, argv_tail, label in FE_TOOLS:
        path = os.path.join(FE, *entry.split("/"))
        if not os.path.isfile(path):
            print("\n[dev] >>> %s" % label)
            print("[dev] SKIP(2) 前端依赖入口不在场：%s" % path)
            print("[dev]        补：cd web/frontend && npm ci —— **跳过不等于通过**，"
                  "这一格本轮没有查")
            results.append((name, SKIP_RC))
            continue
        results.append((name, _external(
            _run([node, entry, *argv_tail], cwd=FE, env_extra=fe_env, label=label))))
    return _summary(results)


def cmd_backend(args) -> int:
    cmd = [_venv_python(), os.path.join(ROOT, "web", "backend", "run.py"),
           "--port", str(args.port), "--wps", args.wps, "--open"]
    return _run(cmd, env_extra={"PYTHONPATH": ""}, label="Web 后端 :%d（引擎 %s）"
                % (args.port, args.wps))


def cmd_frontend(args) -> int:
    node = _node()
    return _run([node, "node_modules/vite/bin/vite.js"], cwd=FE, label="前端 dev server")


def _exe_build_version() -> str:
    """读**本次构建产物**的真实版本号（`build/version_info.txt` 里的 FileVersion）。

    为什么需要它（§123 轮实测踩到）：exe 的版本号第四段 `HHMM` 由 spec 在**构建那一刻**
    用时钟生成（`_NOW.hour*100+_NOW.minute`），而安装器名里的版本来自 `build --version`
    **人手敲进 CLI 的字符串** ⇒ 两者是**两个时刻**，差一分钟就不同源（实测：spec 落
    `2026.10.26.1301`、手敲 `1302` ⇒ `dist/` 同时躺着两份安装器，
    `_verify_dist_hygiene.py` 判红「构建号混版本」）。安装器装的是哪个 exe，靠的正是
    这个文件名 ⇒ 「配对断裂」这类事故的历史根源就在这里。
    ⇒ 安装器版本一律**取自产物**，`--version` 降级为「读不到真值时的兜底」。

    解析不到（文件缺失/格式变）返回 ``""``，由调用方**显式处理**，不猜一个值。
    """
    path = os.path.join(ROOT, "build", "version_info.txt")
    try:
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
    except OSError:
        return ""
    m = re.search(r"StringStruct\(u'FileVersion',\s*u'([^']+)'\)", text)
    return m.group(1).strip() if m else ""


def _tcl_lib_env() -> dict[str, str]:
    """构建前准备 Tcl/Tk 数据目录（Python 3.14 起 tcl/tk 是 **zip 分发**）。

    为什么必须做（2026-11-28 实测 · `2026.11.28.2303` 那次重建）：
      Python 3.14.9 的 ``tkinter.Tcl().eval("info library")`` 返回
      ``//zipfs:/lib/tcl/tcl_library``；PyInstaller 的 ``tcl_tk`` hook 正是用这个值
      当数据目录去收集 ``_tcl_data``/``_tk_data`` ⇒ 拿到 zipfs 路径就**静默收不到**
      ⇒ 产出的 exe 一启动就弹
      ``Failed to execute script 'pyi_rth__tkinter': Tcl data directory ...  not found``
      （冒烟判红、但 PyInstaller 自身 rc=0 ⇒ 典型的"构建成功、产物不可用"）。

    做法：把 ``sys.base_prefix/tcl/libtcl*.zip`` / ``libtk*.zip`` 解到 ``build/_tcl_zip``，
    再把 ``TCL_LIBRARY``/``TK_LIBRARY`` 指过去 ⇒ ``info library`` 变成真实目录 ⇒ hook 收得到。
    非 zip 形态（老解释器）⇒ 返回空 dict，**不改变任何行为**。
    """
    import glob
    import zipfile

    probe = (
        "import sys, tkinter\n"
        "try:\n"
        "    print(tkinter.Tcl().eval('info library'))\n"
        "except Exception:\n"
        "    print('')\n"
        "print('BASE=' + sys.base_prefix)\n"
    )
    try:
        cp = subprocess.run([_venv_python(), "-c", probe],
                            capture_output=True, text=True, timeout=180)
    except OSError as exc:
        print("[dev] ! 探测 tcl 库目录失败（按非 zip 形态继续）：%s" % exc)
        return {}
    lines = [ln.strip() for ln in cp.stdout.splitlines() if ln.strip()]
    if len(lines) < 2:
        return {}
    lib_dir = lines[0]
    base = lines[1][5:] if lines[1].startswith("BASE=") else ""
    if not lib_dir.startswith("//zipfs") or not base:
        return {}

    tcl_zips = sorted(glob.glob(os.path.join(base, "tcl", "libtcl*.zip")))
    tk_zips = sorted(glob.glob(os.path.join(base, "tcl", "libtk*.zip")))
    if not tcl_zips or not tk_zips:
        print("[dev] ! tcl/tk 是 zip 分发但找不到 zip 文件（%s）⇒ 产物可能缺 _tcl_data" % base)
        return {}
    dst = os.path.join(ROOT, "build", "_tcl_zip")
    shutil.rmtree(dst, ignore_errors=True)
    for _zp in (tcl_zips[-1], tk_zips[-1]):
        with zipfile.ZipFile(_zp) as _z:
            _z.extractall(dst)
    print("[dev] tcl/tk 是 zip 分发 ⇒ 先解到 %s（否则 _tcl_data 收不到）" % dst)
    return {"TCL_LIBRARY": os.path.join(dst, "tcl_library"),
            "TK_LIBRARY": os.path.join(dst, "tk_library")}


def _sign_files(files: list[str], report: str) -> int:
    """签一批产物 —— **顺序由本函数所在的调用点保证**，逻辑一律住在 `tools/sign_dist.py`（单源）。

    ⚠ 为什么发版必须走 `build --sign` 而不是"构建完再单独签一次"：Inno 的 `[Files]` 是把
      `dist/…exe` **原样压进**安装包 ⇒ 先 ISCC 后签名，被签的只有外层安装器，
      用户装进 Program Files 的那个 exe **没有签名**（§162 轮真机升级一轮实测：
      安装后 `Get-AuthenticodeSignature` = NotSigned，sha 也与 dist 里签过名的那份不同）。
      ⇒ 正确顺序只有一种：**建 exe → 签 exe → 建安装器 → 签安装器**。
    """
    return _run([_venv_python(), os.path.join(ROOT, "tools", "sign_dist.py"),
                 "--files", *files, "--report", os.path.join(ROOT, report)],
                label="签名：%s" % "、".join(os.path.basename(f) for f in files))


def cmd_build(args) -> int:
    node = _node()
    # §229 · A-24：这一族里 vite / PyInstaller / ISCC 都是**外部工具** ⇒ 过 `_external()`；
    # 唯独「签名」两格不过 —— `tools/sign_dist.py` 是本仓自己的入口，它的 2 = 「没有产物可签」
    # 是显式跳过（W1-1 定的口径，见 tests/test_signing.py），翻译过去会把合法 SKIP 洗成 FAIL。
    results = [
        ("前端构建", _external(_run([node, "node_modules/vite/bin/vite.js", "build"], cwd=FE,
                                    label="前端构建（产物落 web/backend/app/static）"))),
    ]
    if results[-1][1] != 0:
        return _summary(results)          # 前端构建失败就不必打包
    results.append(("PyInstaller", _external(_run(
        [_venv_python(), "-m", "PyInstaller", "--clean", "--noconfirm", SPEC],
        env_extra={"PYTHONPATH": "", **_tcl_lib_env()},
        label="PyInstaller（**必须用 venv 解释器**）"))))
    if results[-1][1] == 0:
        # 【§344 onedir】把 COLLECT 的 dist/<name>/ 平铺到 dist 根，
        # 使 dist/监测数据自动添加工具.exe 这个交付路径保持不变。
        try:
            _msg = _flatten_onedir(os.path.join(ROOT, "dist"))
            print("[dev] 产物布局：%s" % _msg)
            results.append(("产物平铺(onedir)", 0))
        except OSError as exc:
            print("\n[dev] ! onedir 平铺失败：%s" % exc)
            results.append(("产物平铺(onedir)", 1))
            return _summary(results)
    if results[-1][1] == 0 and args.sign:
        # 关键顺序：exe 必须在 ISCC 之前签好（见 _sign_files 的说明）。签不成就不打包 ——
        # 宁可得"没有交付物"，也不得"交付物里嵌着未签名的 exe"。
        results.append(("签名(exe)", _sign_files(
            [os.path.join(ROOT, "dist", "监测数据自动添加工具.exe")],
            "logs/sign_report_exe.json")))
        if results[-1][1] != 0:
            print("\n[dev] ! exe 签名未成功 ⇒ **不构建安装器**（否则会产出一个"
                  "内嵌未签名 exe 的安装器，而外层签名会让人误以为一切都签好了）")
            return _summary(results)
    if results[-1][1] == 0:
        real = _exe_build_version()
        # 安装器版本**以产物为准**：手敲的 --version 只当兜底，且给出手改原因。
        ver = real or (args.version or "")
        if real and args.version and real != args.version:
            print("\n[dev] ! --version=%s 与本次 exe 实际构建号 %s 不一致"
                  % (args.version, real))
            print("[dev] ! 已改用 exe 的实际值（安装器必须与它同源；见 _exe_build_version 的说明）")
        if not ver:
            print("\n[dev] 未给 --version，且读不到 build/version_info.txt ⇒ 跳过安装器。"
                  "构建安装器可手跑：ISCC /DAppVersion=<全版本> packaging/installer.iss"
                  "（Git Bash 下须 MSYS_NO_PATHCONV=1）")
        else:
            iscc = _iscc()
            results.append(("安装器", _external(_run(
                [iscc, "/DAppVersion=%s" % ver,
                 os.path.join(ROOT, "packaging", "installer.iss")],
                env_extra={"MSYS_NO_PATHCONV": "1"}, label="Inno Setup 安装器 %s" % ver))))
            if results[-1][1] == 0 and args.sign:
                # 安装器文件名按"产物构建号"直接拼出来，**不用 mtime 猜**（§162 的 A17 教训：
                # 拿环境提供的不稳定键当"哪个是最新的"依据，跨机/跨次都会挑错东西）。
                inst = os.path.join(ROOT, "dist", "监测数据自动添加工具_安装器_%s.exe" % ver)
                if not os.path.isfile(inst):
                    print("\n[dev] ! 找不到应有路径的安装器 %s ⇒ 签名对象缺失，不静默放过" % inst)
                    results.append(("签名(安装器)", 1))
                else:
                    results.append(("签名(安装器)", _sign_files([inst],
                                                               "logs/sign_report_installer.json")))
    elif args.sign and not results[-1][1] == 0:
        print("\n[dev] ! 未进入签名/打包阶段（前置步骤已失败）")
    return _summary(results)


def cmd_sign(args) -> int:
    """签名子命令：把参数原样透传给 ``tools/sign_dist.py``（同一份逻辑，不在本文件重写）。

    为什么透传而不在这里定义参数：签名/验签的判据、退出码与报告格式都住在
    ``sign_dist.py``（单源）；这里再造一套 ``--cert`` 解析就必然漂移。
    """
    return _run([sys.executable, os.path.join(ROOT, "tools", "sign_dist.py"), *args.sign_args],
                label="代码签名（tools/sign_dist.py）")


def cmd_sync_fixtures(args) -> int:
    """CI 夹具同步子命令：参数原样透传给 ``tools/_sync_ci_fixtures.py``（§159，同一份逻辑）。

    为什么透传（与 ``sign`` 同一条理由）：同步计划、"覆盖前先备份"、排除白名单、退出码语义
    全住在那个模块里 —— 这里再解析一遍 ``--apply/--prune`` 就是把同一语义写两处，而"默认不写、
    人要显式加 --apply"恰恰是这个工具**全部**的安全价值，漂一处就变成"以为没写其实写了"。
    """
    return _run([sys.executable, os.path.join(ROOT, "tools", "_sync_ci_fixtures.py"),
                 *args.sync_args],
                label="CI 夹具同步（tools/_sync_ci_fixtures.py）")


def cmd_assertions(args) -> int:
    """判据判别力核对（断言级）：参数原样透传给 ``tools/assertion_discrimination.py``。

    为什么透传（与 ``sign`` / ``sync-fixtures`` 同一条理由）：站点表、注入口径、
    四格自检的语义全住在那个模块里；这里再解析一遍就是同一语义两处漂移。
    ⚠ 必须用 **venv** 解释器：该工具要起 pytest 子进程，系统 `py -3` 里没有 pytest。
    """
    return _run([_venv_python(),
                 os.path.join(ROOT, "tools", "assertion_discrimination.py"),
                 *args.assert_args],
                label="判据判别力核对（tools/assertion_discrimination.py）")


COMMANDS = {
    "test": ("主套件回归（--affected 选跑 / --full 含 E2E+PACK）", cmd_test),
    "contract": ("后端契约测试（web/backend/tests；现行例数由 _verify_doc_meta 盯，实跑为准）",
                 cmd_contract),
    "lint": ("ruff F,I + mypy", cmd_lint),
    "guards": ("全部 CI 静态/交付守卫", cmd_guards),
    "diffcov": ("本地复现 CI 的增量覆盖率（参数读自 ci.yml）", cmd_diffcov),
    "precheck": ("推送前补跑 CI 专属判据（增量覆盖率/冻结层/执行计数；需 --base）", cmd_precheck),
    "gate": ("提交前门禁 = lint + test + contract + guards", cmd_gate),
    "fe": ("前端 tsc + eslint + vitest", cmd_fe),
    "procs": ("列出**本仓**正在运行的进程（作用域纪律：只查本仓）", cmd_procs),
    "backend": ("启动 Web 后端", cmd_backend),
    "frontend": ("启动前端 dev server", cmd_frontend),
    "build": ("前端构建 + PyInstaller（+ 安装器）", cmd_build),
    "sign": ("对 dist/*.exe 签名并验签（W1-1；参数透传 tools/sign_dist.py）", cmd_sign),
    "sync-fixtures": ("CI 夹具镜像显式同步（默认只打印计划，--apply 才写；§159；"
                      "参数透传 tools/_sync_ci_fixtures.py）", cmd_sync_fixtures),
    "assertions": ("判据判别力核对（断言级：还原绿 + 注入红 + 变异确已生效；§499/§500；"
                   "参数透传 tools/assertion_discrimination.py）", cmd_assertions),
}


def cmd_list(_args) -> int:
    print("dev.py — 开发命令统一编排入口\n")
    for name, (desc, _fn) in COMMANDS.items():
        print("  %-10s %s" % (name, desc))
    print("\n  例：py -3 tools/dev.py gate        # 提交前跑这一条即可")
    print("      py -3 tools/dev.py test --affected   # 日常迭代只跑相关套件（不是全量）")
    print("      py -3 tools/dev.py test --full # 发版前全量（需真机 WPS）")
    return 0


def main(argv=None) -> int:
    raw = list(sys.argv[1:] if argv is None else argv)
    # sign 是**纯透传**子命令：必须在 argparse 之前截走。
    # 理由（实测）：`sign --verify-only …` 的首个下游参数就以 `-` 开头，
    # argparse 的选项扫描会抢在 REMAINDER 之前报 "unrecognized arguments" ——
    # 透传语义要求下游参数原样到达，故这里不做任何解析。
    if raw[:1] == ["sign"]:
        return cmd_sign(argparse.Namespace(sign_args=raw[1:]))
    # sync-fixtures 同理（§159）：`--apply` / `--prune` 必须原样到达下游模块，
    # 由它自己决定写不写那个**仓库之外**的目录。
    if raw[:1] == ["sync-fixtures"]:
        return cmd_sync_fixtures(argparse.Namespace(sync_args=raw[1:]))
    # assertions 同理（§500）：`--selftest` / `--site` 原样到达下游，不在本层解析。
    if raw[:1] == ["assertions"]:
        return cmd_assertions(argparse.Namespace(assert_args=raw[1:]))

    ap = argparse.ArgumentParser(
        prog="dev.py", description="开发命令统一编排入口（G10）",
        epilog="子命令详见 `py -3 tools/dev.py list`")
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("list", help="列出全部命令")

    p = sub.add_parser("test", help="主套件回归（--affected 按变更集选跑）")
    p.add_argument("--full", action="store_true", help="含 E2E+PACK（需真机 WPS，约 6 分钟）")
    p.add_argument("--affected", action="store_true",
                   help="按 git 变更集只跑相关主套件（**不是全量**；提交前仍须 gate）")
    p.add_argument("--base", default="master",
                   help="--affected 的基准分支（默认 master；比 merge-base + 工作区）")
    p.add_argument("--changed", default="",
                   help="调试/复现用：手动指定变更集（逗号分隔，跳过 git 实测）")
    p.add_argument("--dry-run", action="store_true",
                   help="--affected 只打印计划不执行；退出码=若实跑全绿的最终码（0/2）")

    sub.add_parser("contract", help="后端契约测试")
    sub.add_parser("lint", help="ruff F,I + mypy")
    p = sub.add_parser("guards", help="全部 CI 静态/交付守卫")
    p.add_argument("--base", default="",
                   help="增量覆盖率基线（上一发版提交/origin/master）；不给 ⇒ 该项显式 SKIP(2)")
    p = sub.add_parser("diffcov", help="本地复现 CI 那把增量覆盖率尺子（§192 · B-n17）")
    p.add_argument("--base", default="", help="基线提交 = **上一发版提交**（CI 用整批 push 前）；不给 ⇒ 显式 SKIP(2)")
    p.add_argument("--scope", default="", help="多路覆盖率步里选哪一路（缺省取第一条 = src）")
    p.add_argument("--threshold", type=int, default=90, help="增量覆盖率阈值（与 CI 同 = 90）")
    p.add_argument("--basetemp",
                   default=os.path.join(tempfile.gettempdir(), "monitor_diffcov", "main"),
                   help="pytest 临时根（本仓铁律：所有 pytest 调用点必须带 --basetemp；"
                        "放用户临时目录，绝不放盘根 —— §512）")
    p = sub.add_parser("precheck", help="推送前补跑 CI 专属判据（本地 guards 里这 3 项恒 SKIP）")
    p.add_argument("--base", default="",
                   help="基线提交（推送前用 origin/master；不给 ⇒ 显式 SKIP，不猜）")
    # ⚠ **不能放在仓库 `logs/` 下**（§325 实测）：pytest 收尾会递归删 `--basetemp`，
    #   而 `logs/` 被本仓的「安全删除」守卫保护（`_safe_shutil_rmtree` 拒绝删）⇒
    #   表现为「setup error + 依赖 tmp_path 的判据连带假红」，而且看起来像测试本身坏了。
    #   父目录必须是系统临时目录（同 cmd_contract 的既有口径，见 R0-1 注释）。
    p.add_argument("--basetemp",
                   default=os.path.join(tempfile.gettempdir(), "monitor_precheck"),
                   help="pytest 临时根（本仓铁律：必须显式；父目录须可递归删，别放 logs/ 下）")
    p.add_argument("--plan", action="store_true",
                   help="只打印从 ci.yml 解出的计划，不执行（核对口径用）")
    p.add_argument("--keep", action="store_true",
                   help="保留覆盖率/junit 产物供排查（**注意**：留下后 guards 会拿它们判 PASS）")

    sub.add_parser("gate", help="提交前门禁")
    sub.add_parser("fe", help="前端 tsc + eslint + vitest")
    sub.add_parser("procs", help="列出本仓正在运行的进程（**只查本仓**，不读别项目命令行）")
    _p_procs = sub.choices["procs"]
    _p_procs.add_argument("--names", default=None,
                           help="逗号分隔的映像名白名单（默认 python/node/wps 系）")

    p = sub.add_parser("backend", help="启动 Web 后端")
    p.add_argument("--port", type=int, default=8770)
    p.add_argument("--wps", default="auto", choices=["auto", "com", "simulated"])

    sub.add_parser("frontend", help="启动前端 dev server")

    p = sub.add_parser("build", help="前端构建 + PyInstaller（+ 安装器；--sign 走完整签名顺序）")
    p.add_argument("--version", default="",
                   help="全版本号兜底（安装器版本默认取自 build/version_info.txt）")
    p.add_argument("--sign", action="store_true",
                   help="按**正确顺序**签名：建 exe → 签 exe → 建安装器 → 签安装器。"
                        "证书/口令/期望指纹仍走 sign_dist.py 的那套环境变量"
                        "（SIGN_CERT_FILE / SIGN_CERT_PASSWORD / SIGN_EXPECT_THUMBPRINT）。"
                        "⚠ 不加本参数而「构建完再单独签」＝ 安装器里嵌的是未签名 exe（§162 实测）")

    # 签名参数**不在这里定义**：一律 REMAINDER 透传给 tools/sign_dist.py。
    # 判据/退出码/报告格式只有一份（sign_dist.py 的 main），本文件再造一套必然漂移；
    # REMAINDER 也保证 `--` 之后的原样参数不被 argparse 二次解释。
    p = sub.add_parser("sign", help="对 dist/*.exe 签名并验签（W1-1）")
    p.add_argument("sign_args", nargs=argparse.REMAINDER,
                   help="原样透传给 tools/sign_dist.py（见其 --help）")

    args = ap.parse_args(raw)
    if not args.cmd:
        return cmd_list(args)
    if args.cmd == "list":
        return cmd_list(args)
    if args.cmd == "test":
        # 互斥校验（用法错误 = 退出码 2，不猜调用者意图）：
        #   --affected 是"选一片跑"，--full 是"跑全部含真机" —— 同时给等于语义打架。
        if getattr(args, "affected", False) and args.full:
            _fail("--affected 与 --full 不能同用：选跑不是全量。"
                  "日常迭代用 --affected；发版前跑 --full。")
        if getattr(args, "dry_run", False) and not getattr(args, "affected", False):
            _fail("--dry-run 只能与 --affected 同用（它只打印选跑计划）。")
    return COMMANDS[args.cmd][1](args)


if __name__ == "__main__":
    sys.exit(main())
