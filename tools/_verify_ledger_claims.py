#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""**台账结论 ⇄ 代码事实**双向绑定守卫（§118 轮审查 P1-7 · 台账结论层会过期）。

为什么需要它
------------
§118 轮审查把台账 `records/TODO.md` 里**仍开着的 6 条 P0**逐条回代码核验，结论是：
**6 条里 5 条的结论早已被代码修掉，台账却没回写**（引用还在、**结论**已不成立）。

⇒ 根因：台账的结论是**手写**的，**不会**随代码自动更新 ⇒ 只能靠人记 ⇒
§112 轮清过 8 处同型陈旧项 ⇒ **这是复发型问题**，不是偶发。

本守卫的机制（不是「再提醒一次」，是**双向绑定 + 机器判定**）
----------------------------------------------------------
对每条**登记在册**的台账结论，给一个**代码事实**的探针（probe）：

============  ==============  ==================  =========================
台账行状态      代码事实        判定                含义
============  ==============  ==================  =========================
仍开着         未修            ✅ 绿              一致的**真待办**
仍开着         **已修**        🔴 判红            **台账过期** ⇒ 请回写
**已闭合**     未修            🔴 判红            **结论被回退** ⇒ 修复没了或被误关
**已闭合**     **已修**        ✅ 绿              一致的**真已闭合**
============  ==============  ==================  =========================

⇒ 台账与代码**双向绑定**：任何一边漂移都**当场判红** ⇒ 台账从此**不能悄悄过期**。

⚠ **本守卫只管「登记在册」的结论**：每条要单独登记（探针 + 台账行锚点）。
  未登记的条目**不受约束**（这是**已知边界**，如实登记，不是"全覆盖"）。
⚠ **探针判的是「代码事实」**（例如「ci.yml 里有没有 pull_request 触发」），
  **不是**读台账文本做字面断言（ADR-6 禁的是后者；这里是**读代码 + 读台账状态**，
  两边都是**真实状态** ⇒ 合规）。

用法
----
::

    web/backend/.venv/Scripts/python.exe tools/_verify_ledger_claims.py [--selftest]

退出码：0 = 一致 · 1 = 有漂移（台账过期 / 结论被回退）· 2 = 环境缺失（显式 SKIP）。
"""
from __future__ import annotations

import argparse
import ast
import os
import re
import sys

# 控制台编码兜底：中文 Windows 控制台默认 cp936，打印 ✓/✗ 会 UnicodeEncodeError
# ⇒ 脚本"崩"与"判红"不可分。只把"无法编码"降级为替换符。
try:
    for _st in (sys.stdout, sys.stderr):
        getattr(_st, "reconfigure", lambda **_k: None)(errors="replace")
except Exception:  # noqa: BLE001 — 启动期兜底
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)


# --------------------------------------------------------------------------- #
# 探针：每个返回 True = 「该条台账结论声称的问题，在代码里**已经修好**」
# --------------------------------------------------------------------------- #
def _probe_release_gate(ctx: dict) -> bool:
    """C1：release-gate 必须自带 前端构建步 + PyInstaller + E2E/PACK。

    原台账结论：「release-gate 在干净 clone 上必然失败（无前端构建步）」。
    """
    ci = ctx["ci"]
    m = re.search(r"^  release-gate:.*?(?=^  [a-z0-9-]+:|\Z)", ci, re.S | re.M)
    if not m:
        return False
    job = m.group(0)
    has_fe = ("vite" in job) or ("前端构建" in job)
    # WP-08：WPS 探针步下沉到 tools/ci_wps_probe.sh（args 输出字面量随脚本搬走）⇒
    # 判据同时读脚本正文；要求 job 里确实调用了它，避免只读一份未接线的脚本。
    probe = ctx.get("ci_wps_probe", "")
    pool = job + "\n" + (probe if "ci_wps_probe.sh" in job else "")
    return (has_fe and "PyInstaller" in job
            and "--with-e2e" in pool and "--with-pack" in pool)


def _probe_macro_markers(ctx: dict) -> bool:
    """C2：宏补丁标记必须**单源**登记，且含关键标记。

    原台账结论：「[DATE-LIST-V1] 未登记进 MACRO_PATCH_MARKERS，两套口径已分歧」。
    """
    common = ctx["common"]
    if common.count("MACRO_PATCH_MARKERS = ") != 1:
        return False
    for need in ("[DATE-LIST-V1]", "[BLOCK-HDR-RESTORE-V1]",
                 "[BATCH-FUNC-V4]", "[BLOCK-HDR-V1]"):
        if need not in common:
            return False
    # 全仓**不得**有第二份清单定义（那才是「两套口径」）
    return ctx["src_all"].count("MACRO_PATCH_MARKERS = ") == 1


def _probe_pr_trigger(ctx: dict) -> bool:
    """C3：CI 必须有 pull_request 触发。

    原台账结论：「CI 无 pull_request 触发 ⇒ 14 个阻断步在特性分支 0 执行」。
    """
    ci = ctx["ci"]
    return ("pull_request:" in ci) and ("synchronize" in ci)


def _probe_com_trust(ctx: dict) -> bool:
    """C4：COM 信任边界必须收紧（按文件分级设 AutomationSecurity + UpdateLinks=0）。

    原台账结论：「AutomationSecurity 0 次命中 + UpdateLinks=1 ⇒ 第三方 xlsx 即执行任意代码」。
    """
    rc = ctx["run_core"]
    return ("AutomationSecurity" in rc and "UpdateLinks=0" in rc
            and "ForceDisable" in rc)


def _probe_lock_atomic(ctx: dict) -> bool:
    """S3-1：实例锁必须**原子占位**（O_CREAT|O_EXCL），不得 check-then-write。

    原台账结论：「exists() 判断后再 write_text()，两进程可同时看到无锁 ⇒ 静默丢记录」。
    """
    lock = ctx["lock"]
    return ("os.O_EXCL" in lock) and ("os.O_CREAT" in lock)


def _probe_autofill_backup(ctx: dict) -> bool:
    """S6-1：模板 autofill 的**写前备份失败不得再静默放行**（用户数据不可回退路径）。

    缺陷仍在 ⇒ 返回 False（台账仍开着 ⇒ 一致）；缺陷消失 ⇒ True（⇒ 守卫逼台账回写）。
    """
    t = ctx.get("templates", "")
    defect = re.search(r"except Exception:[^\n]*\n[^\n]*bk\s*=\s*None", t)
    return defect is None


def _probe_gui_src_text(ctx: dict) -> bool:
    """S6-2：源码探测**必须读「剥离注释与 docstring 后的可执行代码」**。

    ⚠ 探针口径（**别写成「有没有 `in src` 判定」** —— 那样分辨不出
    「读的是原文」还是「读的是剥离后的代码」⇒ 修复后仍判「未修」⇒ 守卫失去意义）。
    ⇒ 正确口径：**每一个** ``app_src =`` / ``core_src =`` 的**赋值点**都必须
    经 ``_strip_docstrings_and_comments(...)``。

    ⚠【2026-10-30 · W0-1 复核】**必须用 AST 而不是逐行子串**：
    旧口径查「这一行里有没有 `_strip_docstrings_and_comments`」⇒ 只要在
    **注释**里写一行 `app_src = _strip_docstrings_and_comments(...)` 就能满足
    探针（而真实读取仍读原文）⇒ **探针自己成了可假绿的源文本守卫**
    —— 与 S6-2 要修的病同型。AST 只看**真实赋值表达式**，注释不参与。
    ⇒ 修复后返回 True（⇒ 守卫逼台账回写）；被回退（去掉剥离）则返回 False
    （⇒ 守卫判「结论被回退」）。
    """
    t = ctx.get("gui_logic", "")
    try:
        tree = ast.parse(t)
    except (SyntaxError, ValueError):
        # 解析不了 ⇒ 无法证明已修 ⇒ fail-closed（不得静默 PASS）
        return False
    reads = [
        node for node in ast.walk(tree)
        if isinstance(node, ast.Assign)
        and any(isinstance(tg, ast.Name) and tg.id in ("app_src", "core_src")
                for tg in node.targets)
    ]
    if not reads:
        return True          # 没有读取点 ⇒ 无可假绿的判定

    def _is_strip_call(node: ast.AST) -> bool:
        return (isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "_strip_docstrings_and_comments")

    return all(_is_strip_call(node.value) for node in reads)


def _probe_freshness_failopen(ctx: dict) -> bool:
    """S6-3：新鲜度守卫**不得再 fail-open**（判不出时静默 PASS）。

    缺陷仍在 ⇒ False；消失 ⇒ True。
    """
    t = ctx.get("freshness", "")
    swallow = re.search(r"except \(RuntimeError, ValueError\):\s*\n\s*return None", t)
    return swallow is None


def _probe_budget_coverage(ctx: dict) -> bool:
    """S6-4：行数棘轮**须已覆盖** `engine.py` 与 `store.py`（覆盖面缺口）。

    两条都登记进预算闸 ⇒ 缺口闭合 ⇒ True（⇒ 守卫逼台账回写）。
    """
    t = ctx.get("budget", "")
    return ("engine.py" in t) and ("store.py" in t)


def _probe_modules_get_covered(ctx: dict) -> bool:
    """S6-5：模板「**体检**」GET 端点必须**有契约覆盖**（§120 轮只给 autofill 补了）。

    缺陷仍在 ⇒ False（契约里找不到该 GET 端点的用例）；补上 ⇒ True
    （⇒ 守卫逼台账回写）。
    判据：契约测试里出现 **``/modules`` 且其后不是 ``/autofill``** 的路径。
    """
    t = ctx.get("contract", "")
    if not t:
        return False
    hits = [m for m in re.findall(r"/modules(?!/autofill)", t)]
    return bool(hits)


def _probe_xlsx_formula_guard(ctx: dict) -> bool:
    """S6-8：台账导入的 **xlsx 分支**必须**跳过公式载荷行**（与 CSV/TXT 同一判据）。

    判据：``_ledger_points_from_xlsx`` 的函数体内**真的调用** ``_is_formula_like``
    ⇒ 修复在（已修）⇒ True；被回退（删掉那一行）⇒ False
    ⇒ 守卫判「结论被回退」⇒ 台账与代码仍绑定。

    ⚠【2026-10-30 · §144 W2-3③ 变异实证抓到的**假绿**】原实现是**源文本子串**判据
    （`"_is_formula_like" in 函数段`）⇒ 函数 **docstring 里也写着这个名字**（解释这条
    判据的来源），于是「删掉调用但保留文档」的回归**照样判绿** —— 实测已验证：
    去掉那一行调用后守卫仍 PASS。⇒ 改为 **AST 调用点**判据：docstring 是字符串常量，
    不可能含 ``ast.Call``，所以"文档提到"与"代码真的调用"从此**可区分**。
    （ADR-6 口径：这是**结构**判据，不是读源码做字面断言。）
    """
    t = ctx.get("ledger_api", "")
    try:
        tree = ast.parse(t)
    except SyntaxError:
        return False
    fn = next((n for n in ast.walk(tree)
               if isinstance(n, ast.FunctionDef)
               and n.name == "_ledger_points_from_xlsx"), None)
    if fn is None:
        return False
    return any(isinstance(node, ast.Call)
               and isinstance(node.func, ast.Name)
               and node.func.id == "_is_formula_like"
               for node in ast.walk(fn))


def _probe_lock_cleanup_covered(ctx: dict) -> bool:
    """S6-9：实例锁的**异常/清理分支**必须有契约覆盖，且**关闭句柄再删**的修复在。

    两个条件**都要**满足才算已修（只看一个会假绿）：
      ① 代码侧：``acquire()`` 的写失败分支里 ``os.close(fd)`` 出现在 ``lock.unlink()``
         **之前**（Windows 上句柄不关 ⇒ unlink 必 PermissionError ⇒ 清理分支从未成功过）；
      ② 测试侧：``test_instancelock_cleanup_paths.py`` 存在且 **≥ 12 条**用例
         （S3-1 只钉了原子占位本身，这四条分支一条都没被测到）。
    """
    lock = ctx.get("lock", "")
    tests = ctx.get("lock_tests", "")
    m = re.search(r"def acquire\(.*?\n(?=\ndef |\nclass )", lock, re.S)
    if not m or "os.close(fd)" not in m.group(0):
        return False
    body = m.group(0)
    if body.index("os.close(fd)") > body.index("lock.unlink()"):
        return False
    return len(re.findall(r"^def test_", tests, re.M)) >= 12


def _probe_progid_drift_bound(ctx: dict) -> bool:
    """S6-10：ProgID 的「两份手抄 ⇒ 真回归被洗成 SKIP」那条通道必须**被钉住**。

    设计取向（**不是**"把探测改成 import 生产常量"）：既有测试明确要求探测**独立于**
    生产常量（``test_wps_com_guard_probe_independent_of_prod_constants``），
    import 会让探测跟着生产一起坏 ⇒ 那才是洗白通道。所以已修的形态是
    **「独立 + 漂移判据」**：新增用例要求 生产 ``PROG_IDS`` ⊆ 两份探测，少一个即红。

    判据：``test_gate_coverage.py`` 里出现该用例，且用例体内**同时**引用
    ``_cg._PROG_IDS`` 与 ``_q._PROGIDS``（两份探测都纳入），并取生产的
    ``constants`` 作基准。
    """
    t = ctx.get("gate_cov", "")
    m = re.search(r"def test_wps_probe_progids_cover_production\(.*?\n(?=\ndef |\n@|\nclass )",
                  t, re.S)
    if not m:
        return False
    body = m.group(0)
    return ("_cg._PROG_IDS" in body and "_q._PROGIDS" in body
            and "constants" in body)


def _probe_progid_scan_repo_wide(ctx: dict) -> bool:
    """S6-10b：ProgID 红线的 AST 扫描必须覆盖**全仓**，不是只看 ``src/monitor_tool``。

    判据：扫描根元组含 ``src/web/tests/tools/packaging`` 五项，且红线用例把
    「已扫描文件数」与「零不可读文件」也钉成判据（否则扫描悄悄变成 0 个文件仍绿）。
    """
    t = ctx.get("gui_logic", "")
    m = re.search(r"_PROGID_SCAN_ROOTS\s*=\s*\((.*?)\)", t, re.S)
    if not m:
        return False
    roots = m.group(1)
    return all('"%s"' % r in roots for r in ("src", "web", "tests", "tools", "packaging")) \
        and "len(seen)" in t


def _probe_dist_subtree_hygiene(ctx: dict) -> bool:
    """S6-11：dist 卫生必须管**子树**（目录与散文件），并有隔离器把非交付物搬走。

    三处都得在（少一处就是"半修"）：
      ① ``release.py`` 有**纯计划器** ``non_deliverable_plan`` + 执行器
         ``quarantine_non_deliverables``（业务数据搬进隔离区、**不删**）；
      ② 发版第 ⑦ 步**真的调用**执行器（只在守卫里判红不清理 = 常驻红）；
      ③ 守卫 ``_verify_dist_hygiene.py`` 有目录/散文件判据 + ``--quarantine`` 入口，
         且其 ``--selftest`` 含「**先扫后判必须绿**」那条口径绑定用例
         （两边白名单漂移必须当场暴露）。
    """
    rel = ctx.get("release", "")
    guard = ctx.get("dist_hygiene", "")
    if "def non_deliverable_plan(" not in rel:
        return False
    if "quarantine_non_deliverables(" not in rel.split("def main(")[-1]:
        return False
    if "extra_dirs" not in guard or "extra_files" not in guard:
        return False
    if "--quarantine" not in guard:
        return False
    return "隔离器口径绑定" in guard or "白名单漂移" in guard


def _probe_installer_version_paired(ctx: dict) -> bool:
    """S6-13：安装器版本必须**取自产物**（exe 的真实构建号），不得用人手敲的值。

    根因（§123 轮结算 T6 债时实测抓到）：exe 版本第四段 `HHMM` 由 spec 用**构建那一刻的
    时钟**生成，而 `dev.py build --version` 把**人手敲的字符串**直接喂给 ISCC ⇒ 两个时刻
    ⇒ 差一分钟就不同源（实测 `1301` vs `1302` ⇒ `dist/` 同时躺两份安装器，
    `_verify_dist_hygiene` 判红「构建号混版本」）。安装器装哪个 exe 靠的就是文件名 ⇒
    这是「配对断裂」事故的历史根源，不是审美问题。

    判据（三处都得在，少一处就是半修）：① `dev.py` 定义并**调用**了 `_exe_build_version`
    （从 `build/version_info.txt` 读真值）；② ISCC 的 `/DAppVersion=` 用的是那个派生值
    所在的局部变量，**不是** `args.version`；③ 读不到真值时**显式留痕并跳过**，不猜。
    """
    dev = ctx.get("dev_py", "")
    body = dev.split("def cmd_build(")[-1].split("\ndef ")[0]
    if "def _exe_build_version(" not in dev:
        return False
    if "version_info.txt" not in dev.split("def _exe_build_version(")[-1].split("\ndef ")[0]:
        return False
    if "_exe_build_version()" not in body:
        return False
    if '/DAppVersion=%s" % args.version' in body:
        return False            # 还在用人手敲的值 ⇒ 未修
    return "/DAppVersion=" in body


def _probe_channel_reconciliation(ctx: dict) -> bool:
    """S6-14（评审报告 2026-10-25 P1-4）：本地/CI 两通道**结论对账**守卫已落地且接线齐全。

    根因（§125 轮落地时引用仓库既有事故）：本地 ``run_all_tests``（一文件一子进程）
    与 CI（单进程 ``pytest tests``）执行同一批套件 ⇒ 进程形态不同 ⇒
    ``tests/_win32_stub.py`` 的模块身份分裂曾造成"单进程红、逐文件绿"⇒
    **本地全绿 ≠ 提交绿**，差异只在 CI 上暴露。

    判据（少一处就是半修）：
      ① 守卫本体在（``run_channel_a`` / ``run_channel_b`` / ``compare`` 三段齐全），
         且两侧提取器都 **import 既有真实实现**（``run_all_tests.parse_counts_line`` /
         ``_verify_ci_executed_count.parse_junit``）⇒ 不造第二套口径；
      ② 比对覆盖 passed / failed+error / executed / skipped 与 **rc 通道**，
         且 xfail 未定义语义 fail-closed；
      ③ 注册表 ``_guards.toml`` 已登记（scope=static ⇒ 元守卫接管四方一致性）；
      ④ ``ci.yml`` 有该守卫的 **--selftest** 执行行。
    """
    recon = ctx.get("recon", "")
    registry = ctx.get("guards_registry", "")
    ci = ctx.get("ci", "")
    if "def compare(" not in recon or "def run_channel_a(" not in recon \
            or "def run_channel_b(" not in recon:
        return False
    if "_load_module(RUN_ALL_TESTS" not in recon \
            or "_load_module(EXECUTED_COUNT" not in recon:
        return False
    for needle in ("a_failed != b_failed", "a_exec != b_exec",
                   "a_skip != b_skip", 'not in (0, None)', "xfailed"):
        if needle not in recon:
            return False
    if 'id = "_verify_channel_reconciliation"' not in registry:
        return False
    if "_verify_channel_reconciliation.py --selftest" not in ci:
        return False
    return True


#: 「杀进程」调用的函数名（``subprocess.run`` / ``call`` / ``Popen`` / ``os.system``）。
_KILL_FUNCS = ("run", "call", "Popen", "system")

#: 全仓代码扫描的根（与「ProgID 红线」同一覆盖面）。
_SCAN_ROOTS = ("src", "web", "tests", "tools", "packaging")


def wps_image_names(root: str) -> tuple[str, ...]:
    """取**生产单源**的 WPS 映像名清单。

    ⚠⚠ **为什么必须取单源**（2026-10-27 实测打出的**假绿**）：
    本守卫的职责是「全仓还有没有**按映像名**杀 WPS 的调用」⇒ 它用的映像名清单若比
    生产单源**窄**，就会**漏检**：实测单源有 **9 个**（``wps.exe / et.exe / wpp.exe /
    wpspdf.exe / wpsoffice.exe / ksolaunch.exe / ksomisc.exe / wpscenter.exe /
    promecefpluginhost.exe``），而本守卫原先**自造**的是 4 个（且含**并不存在**的
    ``etwps.exe``）⇒ ``taskkill /F /IM wpp.exe`` 这类写法**能通过本守卫** ⇒ 假绿。

    ⇒ 现直接读 `monitor_tool.wps.wps_registry` 的**版本化 profile 数据**
    （该模块**仅标准库、零依赖** —— 不会为此把 win32com / uiautomation 拉进来）。
    ⚠ **取不到 ⇒ 返回空元组** ⇒ 上层必须 **fail-closed**（判「探针失效 ⇒ 未修」）
    ⇒ **绝不**静默回退到某个自造窄清单（那正是本条缺陷的成因）。
    """
    import sys

    src = os.path.join(root, "src")
    if src not in sys.path:
        sys.path.insert(0, src)
    try:
        from monitor_tool.wps import wps_registry as _reg
        names = _reg.KNOWN_PROFILES[_reg.DEFAULT_PROFILE].get("WPS_IMAGE_NAMES") or ()
        return tuple(str(n).lower() for n in names)
    except Exception:  # noqa: BLE001 - 取不到 ⇒ 空元组 ⇒ 上层 fail-closed
        return ()


#: 导入期取一次**生产单源**的清单（供判别力自检用；取不到 ⇒ 空元组 ⇒ 自检判红）。
_ALL_IMAGE_NAMES = wps_image_names(ROOT)


def _scan_image_name_kill(root: str) -> dict:
    """全仓扫描：还有没有**按映像名**杀 WPS 进程的调用。

    为什么要**全仓**而不是只看那四个真机脚本（2026-10-26 · §124 轮）
    ----------------------------------------------------------
    修复把杀进程逻辑搬进了 ``tests/_wps_quiesce.py`` ⇒ 若探针仍只扫那四个脚本，
    就会「代码里已经没了」而**任何**按名杀的写法搬到别处都照样绿灯 ⇒
    **典型的假绿**。⇒ 扫描面必须覆盖全仓。

    判据（**AST 级**，不是字符串匹配 ⇒ 注释/文档串里的字面量不会误伤）：
      · 调用形如 ``subprocess.run([..., "/IM", <映像名>])``（argv 形态），
        映像名可以是**字面量**（``"wps.exe"``），也可以是**变量**且该变量在
        同文件里被赋成 WPS 映像名（覆盖 ``for exe in ("wps.exe","et.exe")`` 写法）；
      · 或形如 ``os.system("taskkill /F /IM wps.exe")``（shell 形态，整串里同时
        出现 ``/IM`` 与 WPS 映像名）。

    ⚠ **只认 WPS 映像名** ⇒ ``taskkill /F /IM 监测数据自动添加工具.exe``
      （杀本工具自己的进程）**不**算违规 —— 那是合法的。

    返回 ``{"violations": [...], "scanned": n, "unreadable": n,
    "image_names": [...]}``。
    """
    import ast

    violations: list[str] = []
    scanned = 0
    unreadable = 0
    image_names = wps_image_names(root)
    if not image_names:
        # ⚠ **fail-closed**：取不到生产单源 ⇒ 判不出 ⇒ 不是「无违规」而是「探针失效」。
        return {"violations": ["__probe_failed__: 取不到生产单源的 WPS 映像名清单"
                               "（monitor_tool.wps.wps_registry）⇒ 探针失效，判不出"],
                "scanned": 0, "unreadable": 0, "image_names": []}
    for sub in _SCAN_ROOTS:
        base = os.path.join(root, sub)
        if not os.path.isdir(base):
            continue
        for dp, dn, fns in os.walk(base):
            dn[:] = [d for d in dn
                     if d not in ("__pycache__", "node_modules", ".venv", "venv")]
            for fn in fns:
                if not fn.endswith(".py"):
                    continue
                path = os.path.join(dp, fn)
                rel = os.path.relpath(path, root).replace("\\", "/")
                try:
                    with open(path, encoding="utf-8-sig") as fh:
                        tree = ast.parse(fh.read())
                except (OSError, SyntaxError, ValueError):
                    unreadable += 1          # 解析不了 ⇒ **不假绿**（§123 轮教训③：
                    #   「跳过」就是假绿 ⇒ 读不出的文件也算「未能证明无违规」）
                    violations.append(
                        "%s: **无法解析** ⇒ 未能证明此处没有按名杀 WPS（不假绿）" % rel)
                    continue
                scanned += 1
                violations.extend(_find_image_kills(tree, rel, image_names))
    return {"violations": violations, "scanned": scanned, "unreadable": unreadable,
            "image_names": list(image_names)}


def _find_image_kills(tree, rel: str, image_names) -> list[str]:
    """在**一棵已解析的 AST** 里找「按映像名杀 WPS」的调用；返回违规说明列表。

    ``image_names`` = **生产单源**的 WPS 映像名清单（见 :func:`wps_image_names`）
    ⇒ 本函数**不自造清单**（自造窄清单 = 漏检 = 假绿，2026-10-27 实测）。
    """
    import ast

    names_lower = {str(n).lower() for n in (image_names or ())}

    # ① 同文件里被赋成 WPS 映像名的变量名（覆盖 "for exe in ('wps.exe','et.exe')"）
    img_vars: set[str] = set()

    def _is_wps_literal(node) -> bool:
        return (isinstance(node, ast.Constant) and isinstance(node.value, str)
                and node.value.lower() in names_lower)

    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            targets = node.targets
            val = node.value
            if _is_wps_literal(val):
                for t in targets:
                    if isinstance(t, ast.Name):
                        img_vars.add(t.id)
            elif isinstance(val, (ast.Tuple, ast.List, ast.Set)):
                if any(_is_wps_literal(e) for e in val.elts):
                    for t in targets:
                        if isinstance(t, ast.Name):
                            img_vars.add(t.id)
        elif isinstance(node, ast.For):
            # ``for _exe in ("wps.exe", "et.exe"):`` ⇒ 循环变量也是映像名变量
            val = node.iter
            hit = (_is_wps_literal(val)
                   or (isinstance(val, (ast.Tuple, ast.List, ast.Set))
                       and any(_is_wps_literal(e) for e in val.elts)))
            if hit and isinstance(node.target, ast.Name):
                img_vars.add(node.target.id)
    out: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        fname = func.attr if isinstance(func, ast.Attribute) else (
            func.id if isinstance(func, ast.Name) else "")
        if fname not in _KILL_FUNCS:
            continue
        strings: list[str] = []
        names: set[str] = set()
        for arg in list(node.args) + [kw.value for kw in node.keywords]:
            for sub in ast.walk(arg):
                if isinstance(sub, ast.Constant) and isinstance(sub.value, str):
                    strings.append(sub.value)
                elif isinstance(sub, ast.Name):
                    names.add(sub.id)
        # shell 形态：整串里同时出现 /IM 与 WPS 映像名
        for s in strings:
            low = s.lower()
            if "/im" in low and any(img in low for img in names_lower):
                out.append("%s: 按映像名杀 WPS（shell 形态）: %r" % (rel, s[:80]))
                break
        else:
            # argv 形态："/IM" 是独立参数 + 映像名是字面量或已知变量
            if any(s.upper() == "/IM" for s in strings):
                literal_hit = any(s.lower() in names_lower for s in strings)
                var_hit = bool(names & img_vars)
                if literal_hit or var_hit:
                    out.append("%s: 按映像名杀 WPS（argv 形态）" % rel)
    return out


def _probe_watchdog_blanket_kill(ctx: dict) -> bool:
    """S6-12：真机看门狗**不得**按**映像名**强杀全部 WPS/ET 进程。

    旧实现在 ``tests/verify_{dup,rename,rounds}_e2e.py`` 与
    ``tools/_verify_acceptance_ws_e2e.py`` 里是 ``taskkill /F /IM wps.exe``
    —— 按映像名杀 = **连带用户自己正开着的文档一起杀**（未保存内容直接丢），
    与 AGENTS.md「绝不误关用户自己的文档」正面冲突。

    本探针的判据是**三合一**（缺一即判「未修」）：
      ① **全仓 AST 扫描**（``src/web/tests/tools/packaging``）里没有任何
         「按映像名杀 WPS」的调用 —— 这一条堵住「把代码搬到别处就假绿」；
      ② 四个真机脚本**都**用上了 ``SafeWatchdog``（不是只改了一处）；
      ③ **行为守卫**在位且已登记进主套件（``tests/test_safe_watchdog.py``
         + ``run_all_tests.py`` 的 SUITES）—— 行为判据优先于源码字面断言。
    """
    scan = ctx.get("wps_kill_scan") or {}
    if not scan.get("scanned"):
        return False                    # 一个文件都没扫到 ⇒ 不假绿
    if scan.get("violations"):
        return False                    # 全仓还有按映像名杀 WPS ⇒ 未修
    blob = "\n".join(ctx.get(k, "") for k in
                     ("e2e_dup", "e2e_rename", "e2e_rounds", "e2e_acceptance"))
    if blob.count("SafeWatchdog") < 4:
        return False                    # 四处没全接上 ⇒ 半修
    if "test_watchdog_never_spawns_taskkill" not in ctx.get("safe_watchdog_test", ""):
        return False                    # 行为守卫不在位 ⇒ 没有主防线
    if "test_safe_watchdog.py" not in ctx.get("suites", ""):
        return False                    # 行为守卫没登记进主套件 ⇒ 不会被跑
    return True


# --------------------------------------------------------------------------- #
# §128 轮（规范化整理 N1/N2/N3/N4/N5/N6/N7）新增的七条**防回退**绑定
# --------------------------------------------------------------------------- #

#: 「列字母换算」的函数名（单源化后**只允许**在 `core/column_ref.py` 里定义一次）
_COL_FN_NAMES = ("col_letter", "col_index", "_col_letter", "_col_letters", "_col_index")

#: N3 删除的零引用符号 ⇒ **严绑定**（这类名字足够独特，全仓任何文件里重新出现
#: 「定义」即判红 —— 堵住「把死码搬到别的文件就算修好了」的假绿，§124 轮教训同款）。
_DEAD_SYMS_STRICT = (
    "plan_series_rows", "repair_series_rows",          # chart_rows 离线双胞胎
    "_analysis_columns", "_cell_xml", "_replace_cell",  # └ 只为它们服务的私有件
    "cur_column", "cur_columns",                        # macro_columns（含级联）
    "known_shape_ids",                                  # sampling
    "parse_cell_ref",                                   # sampling_plan
    "make_progress_logger",                             # app/engine
    "_parse_backup_stamp",                              # app_helpers（纯转发件）
)
#: ⚠ **只能就地绑定**的两个：`_plan` / `_date_cols` 是**通用名**，别的文件里
#: 早就有**同名但无关**的本地助手（`tests/test_sampling_apply.py` 等）⇒ 全仓绑定
#: 会**误伤**；改成「在原来那个文件里不许再有定义」。
#: ⇒ 这两个名字的**搬家形态**不受本绑定保护（如实登记边界）。
_DEAD_SYMS_LOCAL = frozenset({
    ("src/monitor_tool/core/chart_rows.py", "_plan"),
    ("src/monitor_tool/core/chart_rows.py", "_date_cols"),
})
#: 扫描用的名字全集（= 严绑定 + 就地绑定涉及的名字）
_DEAD_SYMS_CLEARED = _DEAD_SYMS_STRICT + tuple(n for _f, n in sorted(_DEAD_SYMS_LOCAL))

#: N4：代码里把判据依据指向 gitignored QA 工作目录的外链形态。
#: ⚠ 模式**刻意拆成两段**（`\.workbuddy` + `/qa`）：本守卫自己的文档串必须能说出
#: 它在找什么 ⇒ 若写成完整字面量，本文件会扫到自己 ⇒ 永远判红。
#: 与本文件同类的"守自己"问题，`tests/_mutation.py` 也是用跳过 harness 自身解决的。
_QA_LINK_RE = re.compile(r"\.workbuddy" + r"/qa")
#: N4 扫描的豁免文件（**只有这一个**：它既是扫描器、又必须命名被扫的形态）
_QA_LINK_SCAN_SKIP = frozenset({"tools/_verify_ledger_claims.py"})
#: N4：取证结论的入库文档（仓库相对路径 ⇒ 用于读文件；**索引里的链接是相对 `docs/`
#: 写的**，所以登记判据只认文件名，否则会把自己仓的合法登记形态误判成"没登记"）
_EVIDENCE_DOC_REL = "records/reports/真机取证结论入库_20261028.md"
_EVIDENCE_DOC_NAME = _EVIDENCE_DOC_REL.rsplit("/", 1)[-1]


def _scan_fn_defs(root: str, names) -> dict:
    """全仓 AST 扫描：``names`` 里的函数名在哪些文件里**被定义**。

    为什么用 AST 而不是数文本（ADR-6）：注释/文档串里提到旧名字是**登记历史**所必需
    （见 `chart_rows.py` 的模块文档）⇒ 文本匹配会把"写明删了什么"当成违规。
    返回 ``{"defs": [(rel, lineno, name)], "scanned": n, "unreadable": n}``；
    ⚠ 解析失败的文件计入 ``unreadable`` 并**记为一条违规**（"跳过"就是假绿）。
    """
    import ast

    wanted = set(names)
    defs: list[list] = []
    scanned = 0
    unreadable = 0
    for sub in _SCAN_ROOTS:
        base = os.path.join(root, sub)
        if not os.path.isdir(base):
            continue
        for dp, dn, fns in os.walk(base):
            dn[:] = [d for d in dn
                     if d not in ("__pycache__", "node_modules", ".venv", "venv")]
            for fn in fns:
                if not fn.endswith(".py"):
                    continue
                path = os.path.join(dp, fn)
                rel = os.path.relpath(path, root).replace("\\", "/")
                try:
                    tree = ast.parse(open(path, encoding="utf-8-sig").read())
                except (OSError, SyntaxError, ValueError):
                    unreadable += 1
                    defs.append([rel, 0, "**无法解析**（未能证明此处没有定义）"])
                    continue
                scanned += 1
                for node in ast.walk(tree):
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) \
                            and node.name in wanted:
                        defs.append([rel, node.lineno, node.name])
    return {"defs": defs, "scanned": scanned, "unreadable": unreadable}


def _probe_column_ref_single_source(ctx: dict) -> bool:
    """N2：列字母换算**只剩一份实现**，且黄金基线（新旧逐字节比对）仍在位。

    「已修」的四条同时成立（拆掉任意一条 ⇒ 判红）：
      ① 全仓只有 `column_ref.py` 一个文件里定义 `col_letter`/`col_index`；
      ② 那个文件确实存在（扫描面覆盖到 ⇒ 不是"没扫到所以绿"）；
      ③ 黄金基线测试在位（把搬家前的实现**逐字**留在测试里做逐字节比对，
         而不是只数实现份数 ⇒ 改了口径照样红）；
      ④ 主套件里已登记该测试文件（`test_column_insert.py` 在 SUITES ⇒ 会被跑）。
    """
    scan = ctx.get("col_def_scan") or {}
    if not scan.get("scanned"):
        return False
    defs = scan.get("defs") or []
    files = {d[0] for d in defs}
    if files != {"src/monitor_tool/core/column_ref.py"}:
        return False
    if "test_col_letter_matches_legacy_on_boundaries" not in ctx.get("column_insert_test", ""):
        return False
    if "test_column_insert.py" not in ctx.get("suites", ""):
        return False
    return True


def _probe_test_copies_prod_judgement(ctx: dict) -> bool:
    """N1：B 层真机套件不再**抄**生产的日期段判据，而是 import 单源。

    「已修」的判据（三合一）：
      ① `sampling_wiring.py` 里有公开的 `first_date_run_from_row1`（单源在那一侧）；
      ② `tests/verify_b_layer_insert.py` 里**不再**自己定义 `_is_date_value`
         （抄一份 = 生产改错时测试跟着错 ⇒ 真回归洗成绿）；
      ③ 该套件**引用**了单源，且带**开区间边界**探针（20000/80000 本身不算日期列
         —— 没有这条，把 80000 改成 80001 打不红，N1 的判据就落不了地）。
    """
    import ast

    sw = ctx.get("sampling_wiring", "")
    bl = ctx.get("b_layer_test", "")
    if "def first_date_run_from_row1" not in sw:
        return False
    try:
        tree = ast.parse(bl)
    except (SyntaxError, ValueError):
        return False
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name in ("_is_date_value",
                                                              "_first_date_run"):
            return False                 # 又抄了一份本地实现 ⇒ 未修
    if "first_date_run_from_row1" not in bl:
        return False                     # 没接单源
    if "序列号边界开区间失效" not in bl:
        return False                     # 缺那条让 80000→80001 能判红的边界探针
    return True


def _probe_zero_ref_symbols_cleared(ctx: dict) -> bool:
    """N3：13 个零引用符号（9 个登记 + 4 个级联私有件）确实**没有长回来**。

    ⚠ 级联是本条的真判据：删掉 `cur_column` 会让它唯一的调用对象 `cur_columns`
    变成**新的**零引用符号 —— 同一种债换了个位置，台账却会显示"已闭合"。

    判据分两档（见 `_DEAD_SYMS_STRICT` / `_DEAD_SYMS_LOCAL` 的注释）：
      · 独特名 ⇒ **全仓**任何文件里出现定义即判红（防"搬个地方就算修好"）；
      · 通用名（`_plan` / `_date_cols`）⇒ 只在**原来那个文件**里绑（否则误伤
        别处同名无关的本地助手）⇒ 这两个名的"搬家形态"是本绑定的**已知边界**。
    注释/文档串里提到旧名字**不算**（那是登记历史所必需，见 `chart_rows.py` 顶部）
    ⇒ 用 AST 数定义，不做文本匹配。
    """
    scan = ctx.get("dead_sym_scan") or {}
    if not scan.get("scanned"):
        return False
    for rel, _lineno, name in (scan.get("defs") or []):
        if name in _DEAD_SYMS_STRICT:
            return False
        if (rel, name) in _DEAD_SYMS_LOCAL:
            return False
    return True


def _scan_qa_evidence_links(root: str) -> dict:
    """N4 的证据外链扫描：代码作用域（src/web/tests/tools/packaging）里哪些
    **.py 文件**仍把判据依据指向 gitignored 的 QA 工作目录。

    为什么只扫 `.py` 而不扫全仓：台账的判据是「新克隆能仅凭仓库内容复述决策依据」
    ⇒ 只有**代码注释/docstring**会因换机而悬空；`docs/**` 与 `.gitignore` 里提到该
    目录是**历史与纪律说明**（写清"当初指向哪、现在入库在哪"），本身就该保留
    ⇒ 把它们算进判据会把"记录了这次清理"当成违规。
    返回 ``{"hits": [(rel, lineno, text)], "scanned": n}``；⚠ 读不到的文件计入
    ``unreadable`` 并**记为一条命中**（"跳过"就是假绿，同 `_scan_fn_defs` 口径）。
    """
    hits: list[list] = []
    scanned = 0
    unreadable = 0
    for sub in _SCAN_ROOTS:
        base = os.path.join(root, sub)
        if not os.path.isdir(base):
            continue
        for dp, dn, fns in os.walk(base):
            dn[:] = [d for d in dn
                     if d not in ("__pycache__", "node_modules", ".venv", "venv")]
            for fn in fns:
                if not fn.endswith(".py"):
                    continue
                path = os.path.join(dp, fn)
                rel = os.path.relpath(path, root).replace("\\", "/")
                if rel in _QA_LINK_SCAN_SKIP:
                    continue          # 守卫自身豁免（见 `_QA_LINK_SCAN_SKIP` 注释）
                try:
                    with open(path, encoding="utf-8-sig", errors="replace") as fh:
                        lines = fh.read().splitlines()
                except OSError:
                    unreadable += 1
                    hits.append([rel, 0, "**无法读取**（未能证明此处没有外链）"])
                    continue
                scanned += 1
                for i, line in enumerate(lines, 1):
                    if _QA_LINK_RE.search(line):
                        hits.append([rel, i, line.strip()[:90]])
    return {"hits": hits, "scanned": scanned, "unreadable": unreadable}


def _probe_no_external_evidence_links(ctx: dict) -> bool:
    """N4：代码侧的证据外链已改指**已跟踪**的入库文档，且依据本身没被删。

    「已修」的四条**同时**成立（拆掉任意一条 ⇒ 判红）：
      ① 代码作用域 `.workbuddy/qa*` 命中数 **为 0**（扫描面覆盖到 ⇒ 不是"没扫到所以绿"）；
      ② 入库文档存在且带**决定性证据**的措辞（三段式 B 段 / 证据边界）——
         只写一句"详见某文档"不算修好，依据必须真的搬进来了；
      ③ 该文档已**登记进索引**（按**文件名**判 —— 索引里的链接是相对 `docs/` 写的，
         按仓库相对路径判会把合法登记误判成"没登记"；找不到就新克隆无从下钻）；
      ④ 生产 docstring 仍带着入库后的**依据摘要**（`template_patch.py` 里有「B 段」
         与三段式读数、`template_recog.py` 里有「137 个函数签名」的枚举事实）
         ⇒ **堵掉"删掉引用就算修好"这条假绿**：外链没了、依据也没了，是丢证据不是清理。
    """
    scan = ctx.get("qa_link_scan") or {}
    if not scan.get("scanned"):
        return False
    if scan.get("hits"):
        return False
    doc = ctx.get("evidence_doc", "")
    if "取证结论入库" not in doc or "证据边界" not in doc or "B 段" not in doc:
        return False
    if _EVIDENCE_DOC_NAME not in ctx.get("doc_index", ""):
        return False
    if "B 段" not in ctx.get("template_patch", ""):
        return False
    if "137 个函数签名" not in ctx.get("template_recog", ""):
        return False
    return True


# --------------------------------------------------------------------------- #
# N5（§128 轮）：守卫脚手架单源 —— 扫描 + 空锁 A/B + 探针
# --------------------------------------------------------------------------- #
#: 脚手架的单源模块
_LIB_REL = "tools/_lib.py"
#: 扫描面：脚手架只活在工具/测试侧
_SCAFFOLD_SCAN_ROOTS = ("tools", "tests")
#: `_lib` 必须自带的公开面（少了任何一件 ⇒ "单源"被架空，消费点只能各自内联）
_LIB_API = ("ok", "bad", "skip", "counts", "rc", "reset", "quiet", "read_text", "read_rel")
#: 真的 import `_lib` 的模块数下限（低于 ⇒ 收敛被回退成"各自一份"）
_MIN_LIB_CONSUMERS = 10


def _stmt_dumps(fn) -> tuple:
    """函数体的 **AST 快照**元组（与行号、签名标注、缩进无关 ⇒ "粘回来"的指纹）。"""
    import ast

    return tuple(ast.dump(st) for st in fn.body)


def _scan_scaffold_impls(root: str) -> dict:
    """`tools/` + `tests/` 里是否又长出**逐字相同**的脚手架第二份实现。

    为什么按 **AST 体快照** 而不是只按名字（ADR-6，也防误伤）：
      · 名字锚会打中**同名不同族**件 —— `_uat_exe_first_launch.py` 的
        `skip(desc, reason)` 打印的是「未验证 ≠ 通过」另一种格式，属另一族；
      · 文本锚会把"注释里写明收敛了什么"当成违规。
    `ok` / `bad` 例外地**再叠一条名字锚**：今天全仓除 `_lib` 外零定义 ⇒ 上线不会即恒红，
    却能抓住"换个名再粘一份"这种最省事的回退。
    ⚠ 解析失败的文件计入 `unreadable` 并**记为一条违规**（"没扫到"不得读成"没有复制"）。
    """
    import ast

    lib_path = os.path.join(root, *_LIB_REL.split("/"))
    lib_bodies: dict[str, tuple] = {}
    lib_api: list[str] = []
    try:
        lib_tree = ast.parse(open(lib_path, encoding="utf-8-sig").read())
    except (OSError, SyntaxError, ValueError):
        # 单源自己读不到/解析不了 ⇒ 整套判据失去基准 ⇒ 直接记为违规（不 fail-open）
        return {"dups": [[_LIB_REL, 0, "**单源文件读不到或解析失败**"]],
                "name_hits": [], "read_impls": [], "consumers": 0,
                "scanned": 0, "unreadable": 1, "lib_api": []}
    for node in lib_tree.body:
        if isinstance(node, ast.FunctionDef):
            lib_api.append(node.name)
            lib_bodies[node.name] = _stmt_dumps(node)

    dups: list[list] = []
    name_hits: list[list] = []
    read_impls: list[list] = []
    consumers = 0
    scanned = 0
    unreadable = 0
    for sub in _SCAFFOLD_SCAN_ROOTS:
        base = os.path.join(root, sub)
        if not os.path.isdir(base):
            continue
        for dp, dn, fns in os.walk(base):
            dn[:] = [d for d in dn
                     if d not in ("__pycache__", "node_modules", ".venv", "venv")]
            for fn in fns:
                if not fn.endswith(".py"):
                    continue
                path = os.path.join(dp, fn)
                rel = os.path.relpath(path, root).replace("\\", "/")
                if rel == _LIB_REL:
                    continue
                try:
                    tree = ast.parse(open(path, encoding="utf-8-sig").read())
                except (OSError, SyntaxError, ValueError):
                    unreadable += 1
                    dups.append([rel, 0, "**无法解析**（未能证明此处没有复制）"])
                    continue
                scanned += 1
                imported = False
                for node in ast.walk(tree):
                    if isinstance(node, ast.Import):
                        if any(a.name == "_lib" for a in node.names):
                            imported = True
                    if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        continue
                    # ① 逐字复制（体快照与 _lib 同名件全等）
                    ref = lib_bodies.get(node.name)
                    if ref is not None and _stmt_dumps(node) == ref:
                        dups.append([rel, node.lineno, node.name])
                    # ② 宽锚：ok/bad 在单源之外不许再有同名定义（改名粘贴也算）
                    if node.name in ("ok", "bad"):
                        name_hits.append([rel, node.lineno, node.name])
                    # ③ `_read` 若**自己开文件**就是实现而不是转发 ⇒ 该族回退指纹
                    if node.name == "_read" and isinstance(node, ast.FunctionDef):
                        for call in ast.walk(node):
                            if isinstance(call, ast.Call) \
                                    and isinstance(call.func, ast.Name) \
                                    and call.func.id == "open":
                                read_impls.append([rel, node.lineno, "_read 自己 open()"])
                                break
                if imported:
                    consumers += 1
    return {"dups": dups, "name_hits": name_hits, "read_impls": read_impls,
            "consumers": consumers, "scanned": scanned, "unreadable": unreadable,
            "lib_api": lib_api}


def _empty_lock_ab(root: str) -> dict:
    """**行为**判据（不是读文本）：真调 `_verify_pinned_deps.check_text` 做 A/B。

    A = 真 CI 文本 + **空 lock** ⇒ 阻断问题里必须出现与 lock 相关的一条；
    B = 真 CI 文本 + **真 lock** ⇒ 阻断问题里**不得**出现 lock 相关条目。
    ⇒ 两向都成立才证明"空锁判红"来自**空**，而不是守卫本来就恒红（§127 轮立的
      双向口径）。任一侧拿不到（文件缺失/模块加载失败）⇒ 返回 ``{"err": ...}``
      ⇒ 探针判 False（**环境缺失不是通过**）。
    """
    import importlib.util
    import sys

    path = os.path.join(root, "tools", "_verify_pinned_deps.py")
    tools_dir = os.path.dirname(path)

    def rd(rel: str) -> str:
        try:
            with open(os.path.join(root, *rel.split("/")),
                      encoding="utf-8", errors="replace") as fh:
                return fh.read()
        except OSError:
            return ""

    ci_text = rd(os.path.join(".gitea", "workflows", "ci.yml"))
    lock_text = rd("requirements.lock")
    if not ci_text or not lock_text.strip():
        return {"err": "ci.yml 或 requirements.lock 读不到 ⇒ 无法做 A/B"}
    saved = list(sys.path)
    try:
        if tools_dir not in sys.path:
            sys.path.insert(0, tools_dir)          # 被加载模块要 `import _lib`
        spec = importlib.util.spec_from_file_location("_pinned_deps_ab_probe", path)
        if spec is None or spec.loader is None:
            return {"err": "无法为 _verify_pinned_deps.py 建加载器"}
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        venv = os.path.join(root, *mod.VENV_REL.split("/"))
        empty, _n1 = mod.check_text(ci_text, "", None, venv)
        full, _n2 = mod.check_text(ci_text, lock_text, None, venv)
        return {"empty": list(empty), "full": list(full)}
    except Exception as exc:  # noqa: BLE001 — 任何失败都要如实回报，不得当"通过"
        return {"err": "%s: %s" % (type(exc).__name__, exc)}
    finally:
        sys.path[:] = saved


def _probe_guard_scaffold_single_source(ctx: dict) -> bool:
    """N5：脚手架只剩 `tools/_lib.py` 一份，消费点真接上，且顺带补的洞没被抹。

    「已修」的六条**同时**成立（拆掉任意一条 ⇒ 判红）：
      ① 扫描真的覆盖到文件（`scanned > 0`）且没有解析失败项 —— 否则"没扫到"会被
         读成"没有复制"；
      ② 没有任何模块把 `ok`/`bad`/`skip`/`read_text`/`read_rel` 的**函数体**逐字粘回
         自己文件（AST 体快照全等）；
      ③ `ok` / `bad` 两个名字在单源之外**零定义**（宽锚：改名再粘一份也算回退）；
      ④ 没有任何 `_read` 还自己 `open()` 文件（必须是转发，不是实现）；
      ⑤ `_lib.py` 仍**提供**全套 API，且真的 `import _lib` 的模块数 ≥ 下限
         —— 防"把 `_lib` 架空"式假修（删掉单源 + 各处内联，同样让②立刻变绿）；
      ⑥ `_verify_pinned_deps` 的**空锁兜底**经真实 A/B 仍在位（本轮实测的"守卫自身的
         洞"：`_read` 缺文件返回空串 + 判据①根本不看 lock ⇒ 空锁曾静默 rc 0 = 假绿）。
    """
    scan = ctx.get("scaffold_scan") or {}
    if not scan.get("scanned") or scan.get("unreadable"):
        return False
    if scan.get("dups") or scan.get("name_hits") or scan.get("read_impls"):
        return False
    api = set(scan.get("lib_api") or [])
    if not set(_LIB_API) <= api:
        return False
    if int(scan.get("consumers") or 0) < _MIN_LIB_CONSUMERS:
        return False
    ab = ctx.get("empty_lock_ab") or {}
    if "err" in ab:
        return False
    empty, full = ab.get("empty"), ab.get("full")
    if empty is None or full is None:
        return False
    def _locks_blamed(items: list) -> bool:
        return any("lock" in str(m).lower() for m in items)
    return _locks_blamed(empty) and not _locks_blamed(full)


# --------------------------------------------------------------------------- #
# §128 轮 N6：发版流水线**唯一权威表**（速查行不再复述九步）
# --------------------------------------------------------------------------- #
_PIPELINE_GUARD_REL = "tools/_verify_release_pipeline_single_source.py"
#: 权威表**应当**解析出的九步（用于「解析器确实会咬」这条锚，不是第二套判据）
_PIPELINE_STEPS = "①②③④⑤⑥⑦⑧⑨"
#: 速查文档数量下限（扫描面被改成 0 ⇒ 判据空转 = 假绿）
_PIPELINE_MIN_DOCS = 2


def _run_pipeline_guard(root: str) -> dict:
    """**真调** N6 守卫的 `check(root)`，而不是在台账守卫里再写一套序列判据。

    与 `_empty_lock_ab` 同一个口径：加载那份真实实现、调它的纯判定入口 ⇒
    「台账 ⇄ 代码」两端用的是**同一套**判据，不会出现"这边绿那边红"。
    任一侧拿不到（本体被删 / 加载失败 / 依赖缺失）⇒ 返回 ``{"err": ...}``
    ⇒ 探针判 False（**环境缺失不是通过**）。
    """
    import importlib.util
    import sys

    path = os.path.join(root, *_PIPELINE_GUARD_REL.split("/"))
    if not os.path.isfile(path):
        return {"err": "守卫本体不在场：%s" % _PIPELINE_GUARD_REL}
    tools_dir = os.path.dirname(path)
    saved = list(sys.path)
    try:
        if tools_dir not in sys.path:
            sys.path.insert(0, tools_dir)          # 本体要 `import _lib`
        spec = importlib.util.spec_from_file_location("_pipeline_guard_probe", path)
        if spec is None or spec.loader is None:
            return {"err": "无法为 %s 建加载器" % _PIPELINE_GUARD_REL}
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        problems = list(mod.check(root))
        order = "".join(mod.authority_order(mod._read(root, mod.AUTHORITY_REL)))
        return {"problems": problems,
                "n_docs": len(tuple(mod.QUICKREF_DOCS)),
                "min_distinct": int(mod.RELIST_DISTINCT_MIN),
                "order": order}
    except Exception as exc:  # noqa: BLE001 — 任何失败都要如实回报，不得当"通过"
        return {"err": "%s: %s" % (type(exc).__name__, exc)}
    finally:
        sys.path[:] = saved


def _probe_release_pipeline_single_source(ctx: dict) -> bool:
    """N6：两份速查行已收敛成"只留指向"，且守卫本体 + 注册表 + CI 接线都在。

    「已修」的**五条同时**成立（拆掉任意一条 ⇒ 判红）：
      ① 真调 `_verify_release_pipeline_single_source.check(root)` 且**零发现**
         （权威表解析得出九行 / 两份速查行都不复述九步 / 凡写出的次序都与权威表一致 /
          「以 release/README.md 为准」的指向仍在位）；
      ② 守卫本体**确实扫了两份文档**（`n_docs ≥ 2`）⇒ 把扫描面改成空集来"修好"不算；
      ③ 阈值没被放松（`min_distinct ≤ 5`）⇒ 调成 10 就能把复述放过去了；
      ④ 权威表解析出的正是 ①–⑨（`order` 覆盖九步）⇒ 证明那台解析器**会咬**，
         否则 ①②③ 的"零发现"是恒不匹配造成的假绿；
      ⑤ 注册表已登记 + ``ci.yml`` 有该守卫的 **--selftest** 执行行（接线齐全才算落地）。
    """
    g = ctx.get("pipeline_guard") or {}
    if "err" in g:
        return False
    if g.get("problems"):
        return False
    if int(g.get("n_docs") or 0) < _PIPELINE_MIN_DOCS:
        return False
    if int(g.get("min_distinct") or 99) > 5:
        return False
    if sorted(g.get("order") or "") != sorted(_PIPELINE_STEPS):
        return False
    if 'id = "_verify_release_pipeline_single_source"' not in ctx.get("guards_registry", ""):
        return False
    if "_verify_release_pipeline_single_source.py --selftest" not in ctx.get("ci", ""):
        return False
    return True


# --------------------------------------------------------------------------- #
# §128 轮 N7：文档索引登记完整性**扩面**（扫描面 + 目录级入口 + 份数与磁盘对账）
# --------------------------------------------------------------------------- #
_DOC_INDEX_GUARD_REL = "tools/_verify_doc_index.py"
#: ★ 2026-12-03 文档重构：索引登记面改成「`docs/` 现行面逐份 + `records/` 目录级」。
#:   守卫本体已按新结构重写（旧版判的是旧 docs/ 树 + 181KB 索引的份数段/分节份数，
#:   直接重指会去判**已冻结的归档快照** ⇒ 验证对象选错）。这里的下限随新面重定：
#:   全部取**下限**而非精确值（文档与记录只增不减 ⇒ 写死会把正常新增变成假红）。
_N7_MIN_DOCS = 8            # `docs/` 现行面（实测 9 份：8 日常 + MIGRATION + THIRD-PARTY，除 INDEX）
_N7_MIN_RECORDS = 8         # `records/` 顶层条目（实测 37：30 份开发日志 + 待办 + 五子树 + …）
_N7_MIN_SECTION8 = 5        # §8 份数对账必须命中五行（releases/reports/archive/memory/restructure）
_N7_MIN_NOTES = 100         # 发布说明份数下限（实测 157）⇒ 缩扫描面/改坏文件名正则即红
_N7_MIN_NOTE_ROWS = 100     # 子索引表行下限（实测 157）⇒ 掏空子索引会让"未覆盖"自然为空

# --------------------------------------------------------------------------- #
# §129 轮 N10：发布说明登记守卫的**文件名形态放宽** + **§三 表行逐份覆盖**
# --------------------------------------------------------------------------- #
#: 同样是**下限**而非精确值：发布说明只增不减 ⇒ 精确值会把每次正常发版变成假红。
_N10_MIN_NOTES = 100     # 放宽当轮磁盘 102 份；缩扫描面（回到"只认严格四段"）⇒ 红
_N10_MIN_ROWS = 100      # 子索引表行下限（实测 157）；掏空表体后"未覆盖"会空 ⇒ 这条堵它


def _probe_release_note_forms(mod) -> dict:
    """行为探针：在**临时目录**造三种文件名形态，验证「放宽后的正则」与「盲区判红」都真在位。

    为什么不直接断言源码里那行正则（ADR-6）：字面断言只能证明"文件里写了这串字符"，
    证明不了**实际匹配行为** —— 而 N10 的失效形态正是「正则不匹配 ⇒ 该文件当它不存在」，
    属于**行为**缺陷，只能**行为**验证。探针零磁盘风险（`tempfile` 目录、跑完即消），
    且**调的是守卫自己的两个函数** ⇒ 不在台账侧另起一套"什么算发布说明"。

    三格分别钉住三种回退：
    * ``plain``  —— 无后缀形态仍要取出版本号（放宽不能把基础形态弄坏）；
    * ``suffix`` —— **带中文后缀**那份必须取出版本号（这正是 N10 原本漏掉的那一份）；
    * ``blind``  —— 取不出版本号的名字必须落进**盲区清单**（不得当豁免）。
    探针自身异常 ⇒ 返回 ``{"err": ...}`` ⇒ 探针判 False（**拿不到结论不是通过**）。
    """
    import tempfile

    out: dict[str, object] = {"plain": False, "suffix": False, "blind": False}
    plain = "发布说明_2099.1.1.0001.md"
    suffixed = "发布说明_2099.1.1.0002_双限差维度.md"
    blind = "发布说明_草稿形态.md"
    try:
        with tempfile.TemporaryDirectory(prefix="_n10_probe_") as td:
            rel = os.path.join(td, "release")
            os.makedirs(rel)
            for fn in (plain, suffixed, blind):
                with open(os.path.join(rel, fn), "w", encoding="utf-8") as fh:
                    fh.write("# 探针用占位文件（不落盘、跑完即删）\n")
            notes, unparsed = mod.scan_release_notes(rel)
            got = dict((fn, v) for v, fn in notes)
            out["plain"] = got.get(plain) == "2099.1.1.0001"
            out["suffix"] = got.get(suffixed) == "2099.1.1.0002"
            out["blind"] = list(unparsed) == [blind]
    except Exception as exc:  # noqa: BLE001 — 探针失败必须如实回报，不得静默当"已修"
        return {"err": "%s: %s" % (type(exc).__name__, exc)}
    return out


def _run_doc_index_guard(root: str) -> dict:
    """**真调** N7 守卫的 `analyze()`，把它的结论原样带回来（不在台账侧另起口径）。

    返回 ``{"err": ...}`` 表示本体不在场 / 加载失败 ⇒ 探针判 False（**拿不到结论不是通过**）。
    """
    import importlib.util
    import sys

    path = os.path.join(root, *_DOC_INDEX_GUARD_REL.split("/"))
    if not os.path.isfile(path):
        return {"err": "守卫本体不在场：%s" % _DOC_INDEX_GUARD_REL}
    saved = list(sys.path)
    try:
        tools_dir = os.path.dirname(path)
        if tools_dir not in sys.path:
            sys.path.insert(0, tools_dir)
        spec = importlib.util.spec_from_file_location("_doc_index_guard_probe", path)
        if spec is None or spec.loader is None:
            return {"err": "无法为 %s 建加载器" % _DOC_INDEX_GUARD_REL}
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        docs = os.path.join(root, "docs")
        a = mod.analyze(docs, os.path.join(docs, mod.INDEX_REL))
        if "err" in a:
            return {"err": a["err"]}
        return {
            "problems": list(a["problems"]),
            "registered": set(a["registered"]),
            "documents": list(a["documents"]),
            "missing_docs": list(a["missing_docs"]),
            "records_top": list(a["records_top"]),
            "records_registered": set(a["records_registered"]),
            "n_records": len(a["records_top"]),
            "section8_rows": int(a["section8_rows"]),
            # §129 轮新增（N10：发布说明登记判据升级后的防回退绑定 —— 同样**真调这份守卫**）
            "n_release": len(a["release_notes"]),
            "release_unparsed": list(a["release_unparsed"]),
            "missing_versions": list(a["missing_versions"]),
            "n_release_rows": int(a["release_rows"]),
            "forms": _probe_release_note_forms(mod),
        }
    except Exception as exc:  # noqa: BLE001 — 任何失败都要如实回报，不得当"通过"
        return {"err": "%s: %s" % (type(exc).__name__, exc)}
    finally:
        sys.path[:] = saved


def _records_covered(top, registered) -> bool:
    """`records/` 顶层每个条目是否都被 §1 的首列登记覆盖（允许登记到子路径）。"""
    for name in top:
        stem = name.rstrip("/")
        if name in registered or stem in registered:
            continue
        if any(r.startswith(stem + "/") for r in registered):
            continue
        return False
    return True


def _probe_doc_index_expanded(ctx: dict) -> bool:
    """N7：索引登记面在**新结构**下真的覆盖到位（逐份 + 目录级 + 份数对账）才算已闭合。

    ★ 2026-12-03 文档重构后重写：旧口径（`docs/` 根 + reports/analysis/archive 逐份、
    archive 经目录级入口、份数段与分节份数）在新结构里**前提已消失** —— 记录类整体迁入
    `records/` 并按目录级登记，逐份只对发布说明保留。若直接重指路径，判的就是
    **已冻结的归档快照**（验证对象选错 = 结论错）⇒ 判据面随结构重建。

    「已修」的**八条同时**成立（拆掉任意一条 ⇒ 判红），逐条对应一种"最省事的不修法"：
      ① 真调 `analyze()` 且**零发现**；
      ② `docs/` 现行面份数过下限（实测 9）⇒ 把扫描面裁到只剩一两份就"零发现"；
      ③ 未登记清单为空 ⇒「索引漏登记一份」必须判红；
      ④ `records/` 顶层条目数过下限（实测 37）；
      ⑤ 顶层**每个**条目都被 §1 覆盖（含 30 份开发日志分卷）⇒ 只登记目录不登记分卷也算没做完；
      ⑥ §8 份数对账命中五行 ⇒ 判据被架空（或 §8 被删）时不会留下"零发现"；
      ⑦ 发布说明份数与子索引表行都过下限、且未覆盖清单为空 ⇒ 缩扫描面/掏空子索引堵死；
      ⑧ 注册表已登记 + `ci.yml` 有 `--selftest` 执行行 ⇒ 只在本机手跑 = 迟早漂。
    """
    g = ctx.get("doc_index_guard") or {}
    if "err" in g:
        return False
    if g.get("problems"):
        return False
    if len(g.get("documents") or []) < _N7_MIN_DOCS:
        return False
    if g.get("missing_docs"):
        return False
    top = g.get("records_top") or []
    if len(top) < _N7_MIN_RECORDS:
        return False
    if not _records_covered(top, set(g.get("records_registered") or ())):
        return False
    if int(g.get("section8_rows") or 0) < _N7_MIN_SECTION8:
        return False
    if int(g.get("n_release") or 0) < _N7_MIN_NOTES:
        return False
    if int(g.get("n_release_rows") or 0) < _N7_MIN_NOTE_ROWS:
        return False
    if g.get("missing_versions"):
        return False
    if 'id = "_verify_doc_index"' not in ctx.get("guards_registry", ""):
        return False
    if "_verify_doc_index.py --selftest" not in ctx.get("ci", ""):
        return False
    return True


def _probe_release_registration(ctx: dict) -> bool:
    """N10：发布说明**两种命名形态都进扫描集**且**每份在 §三 有覆盖它自己的表行**。

    「已修」的**六条同时**成立（拆掉任意一条 ⇒ 判红），逐条对应一种"最省事的不修法"：
      ① 真调 `analyze()` 且整把守卫**零发现**（登记 / 断链 / 份数 / 分节 / release 全过）；
      ② 逐份覆盖清单为空（`missing_versions == []`）—— 判定面已从「整篇索引提及过」收到
         「§三 表行前两列含该份的文件名或版本号」⇒ §〇 正文链接、邻行「已被 vX 取代」
         都**不再**算登记；
      ③ 盲区清单为空（`release_unparsed == []`）⇒ 「正则匹配不上就当它不存在」这条
         **静默通道**本身现在是判红素材，而不是豁免；
      ④ 扫描份数过下限 ⇒ 把 `_RELEASE_NOTE` 改回严格四段、或把 `release/` 扫描删掉，
         会让 ②③ 双双"干净"⇒ 没有这条下限就是**恒绿**通道；
      ⑤ §三 表行数过下限 ⇒ 堵「把 §三 整段掏空 ⇒ 未覆盖自然为空」；
      ⑥ **行为**探针三格全真（临时目录里实测无后缀 / 带中文后缀 / 取不出版本号三种名字）
         ⇒ 这一格是 N10 的实质：放宽没把基础形态弄坏、后缀形态确实认得、盲区确实判红。
    """
    g = ctx.get("doc_index_guard") or {}
    if "err" in g:
        return False
    if g.get("problems"):
        return False
    if g.get("missing_versions"):
        return False
    if g.get("release_unparsed"):
        return False
    if int(g.get("n_release") or 0) < _N10_MIN_NOTES:
        return False
    if int(g.get("n_release_rows") or 0) < _N10_MIN_ROWS:
        return False
    forms = g.get("forms") or {}
    if any(forms.get(k) is not True for k in ("plain", "suffix", "blind")):
        return False
    return True


# --------------------------------------------------------------------------- #
# §129 轮 路线 1.5（台账 N15）：文档链接完整性守卫 —— 判据**真调那份守卫**
# --------------------------------------------------------------------------- #
_DOC_LINKS_GUARD_REL = "tools/_verify_doc_links.py"
#: 下限而不是精确值：文档只会变长 ⇒ 写精确值会把每次正常修订变成假红。
#: ★ 2026-12-03 文档重构后重定：`records/` 与 `memory/会话日志/` 按**目录级历史豁免**
#:   不进现行链接判据（口径见 `records/INDEX.md` §3 与守卫自己的 `history` 元组，只扫
#:   `records/INDEX.md` 一份）⇒ 扫描面从 269 份掉到 **79 份**、相对链接 441 → **162 条**、
#:   锚点命中 14 → **11 条**。这是**口径变化**不是"断链被消灭"，故下限随实测重定，
#:   仍留余量（↓≈10%）：跌破就说明扫描面被改窄或抽取正则被改坏，而不是文档变干净了。
# 【A-37 · WP-13（2026-12-28）】旧 .workbuddy/memory 57 份归档进 records/ 历史层后
# 链接扫描面由 88 降至 31 ⇒ 下限同步降到 25（仍高于"--把扫描集裁光"的零面，不取消防塌）。
_N15_MIN_DOCS = 25       # ⇒ 堵「把 git 清单口径改窄 / 把扫描集裁光 ⇒ 自然零发现」
_N15_MIN_LINKS = 140     # ⇒ 堵「抽取正则被改坏 ⇒ 什么都没抽到 ⇒ 于是没有断链」
_N15_MAX_EXEMPT = 0      # 台账写的是「全仓 0 断链」⇒ 一旦动用豁免就是账实不符


def _probe_doc_link_forms(mod) -> dict:
    """行为探针：在**临时目录**验证「剥离代码区」真的在生效，而不是"链接根本没被抽到"。

    为什么必须行为验证（ADR-6）：本守卫最容易伪装成"工作正常"的一环就是**剥离过头**——
    一个孤儿 ``` 能把后半篇变成"代码"，于是断链清单自然干净。字面断言那行正则证明不了
    它没把正文一起吃掉 ⇒ 只能**真跑** `collect()` 看四格。

    四格分别钉住三种回退（+§129 轮实测踩到的第四种）：
    * ``fenced`` —— 围栏 / 行内码里的坏链接**不判红**（否则文档里的示例全都算债）；
    * ``prose``  —— **同一份**文档正文里的坏链接**必须判红**（证明剥离没顺手把整篇屏蔽）；
    * ``count``  —— 漏抽形态必须**自己报出来**（闸 B：`](` 出现数 ⇄ 抽取数对账）；
    * ``pairing``—— 同一行里夹一个**配不上对的** ``` 串时，行内码示例仍不算链接、
      而它后面的正文链接**仍要算**。这一格是 §129 轮把「整行反引号奇偶 ⇒ 整行不剥离」
      换成 CommonMark 逐对配对之后新加的：老口径（和老正则）都会在这一格判 False。
    探针自身异常 ⇒ 返回 ``{"err": ...}`` ⇒ 绑定判 False（**拿不到结论不是通过**）。
    """
    import tempfile

    out: dict[str, object] = {"fenced": False, "prose": False, "count": False,
                              "pairing": False}
    try:
        with tempfile.TemporaryDirectory(prefix="_n15_probe_") as td:
            os.makedirs(os.path.join(td, "docs"), exist_ok=True)
            text = ("# 探针\n\n示例 `[坏](gone.md)` 不算链接。\n\n"
                    "```\n[坏](gone.md)\n```\n\n正文 [也坏](gone2.md) 必须算。\n\n"
                    "漏抽形态 ]( gone3.md ) 必须自己报出来。\n\n"
                    "孤儿 ``` 串后面的示例 `[不算](gone4.md)` 仍不算，"
                    "但同一行的正文 [还算](gone5.md) 必须算。\n")
            with open(os.path.join(td, "docs", "t.md"), "w", encoding="utf-8") as fh:
                fh.write(text)
            problems, stats = mod.collect(td, ["docs/t.md"], tracked=None, floors=False)
            blob = "\n".join(problems)
            out["prose"] = ("gone2.md" in blob) and ("磁盘上找不到" in blob)
            out["fenced"] = "docs/gone.md" not in blob
            out["count"] = "没被覆盖" in blob
            out["pairing"] = ("gone4.md" not in blob) and ("gone5.md" in blob)
    except Exception as exc:  # noqa: BLE001 — 探针失败必须如实回报，不得静默当"已修"
        return {"err": "%s: %s" % (type(exc).__name__, exc)}
    return out


def _run_doc_links_guard(root: str) -> dict:
    """**真调** N15 守卫的 `analyze()`（走真 git 清单 + 真扫描面），结论原样带回。

    返回 ``{"err": ...}`` 表示本体不在场 / git 读不到 / 加载失败 ⇒ 绑定判 False。
    ⚠ 这里**不**再判一遍"什么算断链"：口径只在守卫里那份（N5/N6 的教训同款）。
    """
    import importlib.util
    import sys

    path = os.path.join(root, *_DOC_LINKS_GUARD_REL.split("/"))
    if not os.path.isfile(path):
        return {"err": "守卫本体不在场：%s" % _DOC_LINKS_GUARD_REL}
    saved = list(sys.path)
    try:
        tools_dir = os.path.dirname(path)
        if tools_dir not in sys.path:
            sys.path.insert(0, tools_dir)
        spec = importlib.util.spec_from_file_location("_doc_links_guard_probe", path)
        if spec is None or spec.loader is None:
            return {"err": "无法为 %s 建加载器" % _DOC_LINKS_GUARD_REL}
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        a = mod.analyze(root)
        if a.get("err"):
            return {"err": a["err"]}
        return {
            "problems": list(a["problems"]),
            "n_docs": int(a["n_docs"]),
            "n_links": int(a["n_links"]),
            "n_anchor": int(a["n_anchor"]),
            "n_exempt": len(a["exempt"]),
            "n_skipped_src": len(a["skipped_src"]),
            "forms": _probe_doc_link_forms(mod),
        }
    except Exception as exc:  # noqa: BLE001 — 任何失败都要如实回报，不得当"通过"
        return {"err": "%s: %s" % (type(exc).__name__, exc)}
    finally:
        sys.path[:] = saved


def _probe_doc_links_guard(ctx: dict) -> bool:
    """N15：文档链接判据**持续在跑且真在咬**才算已闭合。

    「已修」的**八条同时**成立（拆掉任意一条 ⇒ 判红），逐条对应一种"最省事的不修法"：
      ① 真调 `analyze()` 且整把守卫**零发现**（断链 / 换机即断 / 占位 / 锚点 / 围栏 / 漏抽）；
      ② 扫描面份数过下限 ⇒ 把 `git ls-files` 口径改窄、或把扫描集裁光，①的"零发现"
         就是没人被检查造成的假绿；
      ③ 抽到的相对链接数过下限 ⇒ 抽取正则被改坏 ⇒ 什么都没抽到 ⇒ 同样"零发现"；
      ④ 锚点判据**在真扫描面上命中过**（`n_anchor > 0`）⇒ 实测 14 条 ⇒ 归零就是这条判据
         被架空（例如把 `#` 又塞回外链前缀）；
      ⑤ 豁免清单为空 ⇒ 台账写的是「全仓 0 断链」，一旦开始用豁免"消化"断链就是账实不符；
      ⑥ **行为**探针四格全真 ⇒ 剥离代码区既没失效（prose/count）也没过头（fenced），
         配对也没被孤儿反引号带偏（pairing）；
      ⑦ 注册表已登记 `id = "_verify_doc_links"`（`scope = "static"` 才会派生进 CI 清单）；
      ⑧ `ci.yml` 里有该守卫的 **--selftest** 执行行 ⇒ 只在本机手跑 = 迟早漂。
    """
    g = ctx.get("doc_links_guard") or {}
    if "err" in g:
        return False
    if g.get("problems"):
        return False
    if int(g.get("n_docs") or 0) < _N15_MIN_DOCS:
        return False
    if int(g.get("n_links") or 0) < _N15_MIN_LINKS:
        return False
    if int(g.get("n_anchor") or 0) <= 0:
        return False
    if int(g.get("n_exempt") or 0) > _N15_MAX_EXEMPT:
        return False
    forms = g.get("forms") or {}
    if any(forms.get(k) is not True for k in ("fenced", "prose", "count", "pairing")):
        return False
    if 'id = "_verify_doc_links"' not in ctx.get("guards_registry", ""):
        return False
    if "_verify_doc_links.py --selftest" not in ctx.get("ci", ""):
        return False
    return True


# --------------------------------------------------------------------------- #
# §128 轮 N8：仓根两份时效性报告归档（`records/reports/` + 索引登记 + ADR-5 口径扩到仓库根）
# --------------------------------------------------------------------------- #
#: 台账点名的那两份"长期占据仓库根"的时效性报告（N8 之前**确实在仓根**）
_N8_BASENAMES = ("优化路线图_20261019.md", "项目全面评审报告_20261019.md")
#: 下限而非精确值：文档只会变长 ⇒ 写精确值会把每次正常修订变成假红
_N8_MIN_BODY_BYTES = 20_000   # 搬家时实为 136,332 / 34,171 字节 ⇒ 低于此就是**空壳冒充归档**
#: ★ 2026-12-03 文档重构：`records/reports/` 是**目录级**登记（§1 一行），逐份登记已取消
#: ⇒ 下限从"150 条逐份登记"改为"覆盖面本身没被掏空"（五个子树 + 待办 + 日志 = 6 条）。
_N8_MIN_REGISTERED = 6        # 堵"把 §1 掏空成只剩一行 ⇒ 守卫自然零发现"
#: ADR 原文随说明性文档归入 records/（迁移说明 §2.1：ADR-1~10 原文归档）。
_ADR5_REL = "records/archive-2026-12-03-doc-restructure/ADR-5_目录分层与版本号单一源.md"


def _adr5_21_block(text: str) -> str:
    """取 ADR-5 的 **§2.1 决策段**（到下一个 `##`/`###` 为止）—— 口径只在这一段里算数。

    不拿整篇：§1 背景里本来就写着"两份已取代的审查报告长期占据仓库根"，
    用整篇判 ⇒ 决策没扩口径也照样绿，等于没绑住任何东西。
    """
    m = re.search(r"(?m)^###\s*2\.1[^\n]*\n", text)
    if not m:
        return ""
    nxt = re.search(r"(?m)^#{2,3}\s", text[m.end():])
    return text[m.end():m.end() + (nxt.start() if nxt else len(text))]


def _scan_root_reports(root: str) -> dict:
    """文件级事实：两份报告在不在仓根 / 在不在 `records/reports/` / ADR-5 §2.1 写没写仓库根。"""
    at_root: list[str] = []
    body_bytes: dict[str, int] = {}
    for name in _N8_BASENAMES:
        if os.path.isfile(os.path.join(root, name)):
            at_root.append(name)
        p = os.path.join(root, "records", "reports", name)
        body_bytes[name] = os.path.getsize(p) if os.path.isfile(p) else 0
    try:
        with open(os.path.join(root, *_ADR5_REL.split("/")), encoding="utf-8",
                  errors="replace") as fh:
            block = _adr5_21_block(fh.read())
    except OSError:
        block = ""
    return {"at_root": at_root,
            "body_bytes": body_bytes,
            "adr5_root_scope": bool(block) and "仓库根" in block
            and all(n in block for n in _N8_BASENAMES)}


def _probe_root_reports_archived(ctx: dict) -> bool:
    """N8：两份报告**搬走 + 落地 + 被索引管着 + ADR 口径补齐**四样同时成立才算闭合。

    逐条对应一种"最省事的不修法"：
      ① 仓根**不再有**这两份 —— 只判"搬走"，不许用**删掉**冒充归档（由 ② 拦）；
      ② 两份都在 `records/reports/` 且正文**够长**（下限 20 KB）⇒ 空文件 / 占位桩判红；
      ③ 索引里**逐份登记**了这两份：判据**真调** `_verify_doc_index.analyze()` 拿
         `registered`，不在台账侧另起一套"怎样算登记"；且整把守卫**零发现**
         ⇒ 搬家留下断链、份数段没跟着改，都算没做完；
      ③' 登记条数过下限 ⇒ 堵"把索引掏空 ⇒ 守卫自然零发现"这条假绿通道；
      ④ ADR-5 **§2.1 决策段**同时点到「仓库根」与这两份文件名 ⇒ 口径写进**决策**而不只是
         背景，否则下一个人照 ADR 执行仍会漏掉仓根（N8 立项的根因正是"规则只写在背景里"）。
    """
    g = ctx.get("doc_index_guard") or {}
    if "err" in g or g.get("problems"):
        return False
    reg = set(g.get("records_registered") or ())
    if len(reg) < _N8_MIN_REGISTERED:
        return False
    if "reports/" not in reg:      # 新结构：reports 是**目录级**登记（§1 一行）
        return False
    scan = ctx.get("root_reports_scan") or {}
    if scan.get("at_root"):
        return False
    if not scan.get("adr5_root_scope"):
        return False
    sizes = scan.get("body_bytes") or {}
    for name in _N8_BASENAMES:
        # ⚠ 不再要求「逐份登记」：新结构按目录级登记，逐份登记已随重构取消
        #（要求它 = 逼索引退化成堆放处，与 docs/INDEX.md §8 的纪律直接冲突）。
        if int(sizes.get(name) or 0) < _N8_MIN_BODY_BYTES:
            return False
    return True



# --------------------------------------------------------------------------- #
# §129 轮 N14：WPS 占用探针「单一真值源 + 不背 COM + fail-closed」
# --------------------------------------------------------------------------- #
_WPS_IDLE_REL = "tools/_verify_wps_idle.py"
_WPS_TEST_REL = "tests/test_wps_registry.py"
#: 探针**不该**导入的转手 / 重模块（N14 的形态：三级兜底恒落到第二级 ⇒ 背上 COM）
_N14_HEAVY_IMPORTS = frozenset({"monitor_tool.wps.wps_automation",
                                "monitor_tool.wps.wps_window"})
#: 真值源一侧的模块名（探针必须**真的**从它取清单，而不是"谁都不 import 的硬编码副本"）
_N14_SOURCE_IMPORT = "monitor_tool.wps.wps_registry"
#: 行为测试条数下限（实测 5 条 ⇒ 少一条就是"把判据删掉冒充修好"）
_N14_MIN_PROBE_TESTS = 5


def _subtree_calls(node, name: str) -> bool:
    """``node`` 这棵表达式子树里有没有调用名为 ``name`` 的函数。"""
    import ast

    for sub in ast.walk(node):
        if isinstance(sub, ast.Call):
            f = sub.func
            fname = getattr(f, "id", None) or getattr(f, "attr", None)
            if fname == name:
                return True
    return False


def _module_level_imports(tree) -> set[str]:
    """只收**模块导入期**真会执行的 import（下钻 ``try`` / ``if`` / ``with``，**不进**函数体）。

    为什么必须有这一条（本轮变异实证 M4 抓出来的真缺陷）：`ast.walk` 会把 `_selftest()`
    函数体里那句 `from monitor_tool.wps import wps_registry` 也算成「探针 import 了真值源」
    ⇒ 「把清单**硬编码**成一份逐字相同的副本」这种不修法**判不出**（清单照样相等、足迹照样干净，
    但探针已不再从真值源取值 ⇒ 注册表一改就漂）。⇒ 「确实从真值源取」必须在**导入期**成立。
    """
    import ast

    names: set[str] = set()
    for node in tree.body:
        for sub in _iter_import_bearing(node):
            if isinstance(sub, ast.ImportFrom) and sub.module:
                names.add(sub.module)
                for alias in sub.names:
                    names.add(sub.module + "." + alias.name)
            elif isinstance(sub, ast.Import):
                for alias in sub.names:
                    names.add(alias.name)
    return names


def _iter_import_bearing(node):
    """``node`` 子树里的 Import/ImportFrom，但**不进入** `def` / `class`（函数体不是导入期）。"""
    import ast

    stack = [node]
    while stack:
        cur = stack.pop()
        if isinstance(cur, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            continue
        yield cur
        stack.extend(ast.iter_child_nodes(cur))


def _file_imports(tree) -> set[str]:
    """整个文件（含函数体）出现过的 import 目标 —— 用于「不许在任何地方背上重模块」。"""
    import ast

    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module)
            for alias in node.names:
                names.add(node.module + "." + alias.name)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                names.add(alias.name)
    return names


def _scan_wps_idle_form(root: str) -> dict:
    """AST 扫三件事：探针的 import 目标 / 全仓**裸调** `decide()` 的消费者 / 行为测试条数。

    为什么用 AST 而不是文本（ADR-6，且**本轮修的正是一条「注释与事实不符」**）：
    文本里写「不 import wps_automation」证明不了没 import；而 `except ImportError`
    的兜底链形态在注释 / 文档串里必须反复提及（登记历史）⇒ 文本匹配只会误伤，
    且会把「写明删了什么」当成违规。
    ⚠ 探针的 import 分**两套口径**收（见 :func:`_module_level_imports` 的 docstring）：
      ``probe_imports_top``（导入期）⇒ 判「确实从真值源取值」；
      ``probe_imports_all``（含函数体）⇒ 判「任何地方都没背上 COM/窗口模块」。
    ⚠ 解析失败 / 文件不在场 ⇒ 计入 ``unreadable`` 并被上层判 False（"跳过"就是假绿）。
    """
    import ast

    probe_imports_top: set[str] = set()
    probe_imports_all: set[str] = set()
    bare_decide: list[str] = []
    probe_tests = 0
    unreadable = 0
    for sub in _SCAN_ROOTS:
        base = os.path.join(root, sub)
        if not os.path.isdir(base):
            continue
        for dp, dn, fns in os.walk(base):
            dn[:] = [d for d in dn if d not in
                     ("__pycache__", "node_modules", ".venv", "venv")]
            for fn in fns:
                if not fn.endswith(".py"):
                    continue
                path = os.path.join(dp, fn)
                rel = os.path.relpath(path, root).replace("\\", "/")
                try:
                    with open(path, encoding="utf-8-sig") as fh:
                        tree = ast.parse(fh.read())
                except (OSError, SyntaxError, ValueError):
                    unreadable += 1
                    continue
                if rel == _WPS_IDLE_REL:
                    probe_imports_top |= _module_level_imports(tree)
                    probe_imports_all |= _file_imports(tree)
                    continue          # 探针自己的 decide(images) 不是"绕开"
                if rel == _WPS_TEST_REL:
                    probe_tests += sum(
                        1 for node in tree.body
                        if isinstance(node, ast.FunctionDef)
                        and node.name.startswith("test_probe_"))
                for node in ast.walk(tree):
                    if not isinstance(node, ast.Call):
                        continue
                    f = node.func
                    fname = getattr(f, "id", None) or getattr(f, "attr", None)
                    if fname != "decide":
                        continue
                    if any(_subtree_calls(a, "_running_image_names")
                           for a in list(node.args) + [kw.value for kw in node.keywords
                                                       if kw.value is not None]):
                        bare_decide.append("%s:%d" % (rel, node.lineno))
    return {"probe_imports_top": probe_imports_top,
            "probe_imports_all": probe_imports_all,
            "bare_decide": bare_decide,
            "probe_tests": probe_tests, "unreadable": unreadable}


def _run_wps_idle_probe(root: str) -> dict:
    """**真跑** N14 的三条行为判据（清单对账 / 导入足迹 / 空清单 fail-closed）+ 自检通道。

    ⚠ 不在台账侧另起「什么算单一真值源」的口径：清单值来自 `wps_registry` 且**绕过**
      探针用的那个 accessor（直接按 `KNOWN_PROFILES[DEFAULT_PROFILE]` 取键 ⇒ 两种取法
      互为对照，不自证）；足迹与 fail-closed 一律**调探针自己的函数**。
    本体不在场 / 加载失败 ⇒ ``{"err": ...}`` ⇒ 绑定判 False（拿不到结论不是通过）。
    """
    import contextlib
    import importlib.util
    import io
    import subprocess
    import sys

    path = os.path.join(root, *_WPS_IDLE_REL.split("/"))
    if not os.path.isfile(path):
        return {"err": "探针本体不在场：%s" % _WPS_IDLE_REL}
    saved = list(sys.path)
    try:
        for d in (os.path.join(root, "src"), os.path.dirname(path)):
            if d not in sys.path:
                sys.path.insert(0, d)
        spec = importlib.util.spec_from_file_location("_wps_idle_bound_probe", path)
        if spec is None or spec.loader is None:
            return {"err": "无法为 %s 建加载器" % _WPS_IDLE_REL}
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        rpath = os.path.join(root, "src", "monitor_tool", "wps", "wps_registry.py")
        rspec = importlib.util.spec_from_file_location("_wps_registry_bound", rpath)
        if rspec is None or rspec.loader is None:
            return {"err": "无法为 wps_registry 建加载器"}
        reg = importlib.util.module_from_spec(rspec)
        rspec.loader.exec_module(reg)
        prof = tuple(reg.KNOWN_PROFILES[reg.DEFAULT_PROFILE]["WPS_IMAGE_NAMES"])
        out: dict[str, object] = {}
        out["value"] = bool(prof) and tuple(mod.WPS_IMAGE_NAMES) == prof
        loaded, names, err = mod.import_footprint()
        out["footprint"] = ((not loaded) and (not err)
                            and tuple(names) == tuple(sorted(prof)))
        out["footprint_loaded"] = list(loaded)
        keep = mod.WPS_IMAGE_NAMES
        try:
            mod.WPS_IMAGE_NAMES = ()
            with contextlib.redirect_stdout(io.StringIO()):
                rc_now, why = mod.check_now()
                rc_main = mod.main([])
        finally:
            mod.WPS_IMAGE_NAMES = keep
        out["fail_closed"] = rc_now == 1 and rc_main == 1 and bool(why)
    except Exception as exc:  # noqa: BLE001 — 任何失败都要如实回报，不得当"通过"
        return {"err": "%s: %s" % (type(exc).__name__, exc)}
    finally:
        sys.path[:] = saved
    try:
        proc = subprocess.run([sys.executable, "-X", "utf8", path, "--selftest"],
                              cwd=root, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=180)
        out["selftest"] = proc.returncode == 0
        out["selftest_rc"] = proc.returncode
    except Exception as exc:  # noqa: BLE001 — 跑不起来 = 这一格没过，不是"没这一格"
        out["selftest"] = False
        out["selftest_rc"] = "跑不起来：%r" % (exc,)
    return out


def _probe_wps_idle_single_source(ctx: dict) -> bool:
    """N14：七条**同时**成立才算已闭合（拆掉任意一条 ⇒ 判红）。

      ① 真加载探针 ⇒ 它的清单**逐字等于**注册表默认 profile 的值且非空
         ⇒ 堵「accessor 改回模块属性导入 ⇒ 取回空清单」「另抄一份并漂了」；
      ② **干净子进程**里只导入探针 ⇒ 不出现 `wps_automation` / `wps_window` /
         pywin32 / uiautomation ⇒ 这一条正是"改前必红"的那条（兜底链恒落到第二级）；
      ③ fail-closed：把清单**注入成空** ⇒ `check_now()` 与 `main()` 都必须判 1 且给原因
         ⇒ 堵「取不到真值源被读成 WPS 空闲」（删兜底后这条风险才**真的**可达）；
      ④ 探针自己的 `--selftest` 通道子进程 rc=0（含 N14 新增两条契约）；
      ⑤ AST：探针**导入期**的 import 里**确实**有真值源（堵「硬编码一份逐字相同的副本」），
         且**全文件任何位置**都没有那两个转手模块 ⇒ 同时堵「把兜底链加回来」；
      ⑥ AST：全仓（除探针本体）没有 `decide(_running_image_names())` 这种**绕过
         fail-closed 的裸调** ⇒ 消费者回退（真机 UAT 的旧写法）照样红；
      ⑦ 行为测试 ≥5 条在位 + 该套件登记进主套件 + 探针登记进注册表 + ci.yml 有执行行
         ⇒ 堵「删判据冒充修好」与「只在本机手跑」。
    """
    pr = ctx.get("wps_idle_probe") or {}
    if "err" in pr:
        return False
    for key in ("value", "footprint", "fail_closed", "selftest"):
        if pr.get(key) is not True:
            return False
    scan = ctx.get("wps_idle_scan") or {}
    if scan.get("unreadable"):
        return False
    imps_top = set(scan.get("probe_imports_top") or ())
    imps_all = set(scan.get("probe_imports_all") or ())
    if not imps_all or (imps_all & set(_N14_HEAVY_IMPORTS)):
        return False
    if _N14_SOURCE_IMPORT not in imps_top:
        return False
    if scan.get("bare_decide"):
        return False
    if int(scan.get("probe_tests") or 0) < _N14_MIN_PROBE_TESTS:
        return False
    if _WPS_TEST_REL.rsplit("/", 1)[-1] not in ctx.get("suites", ""):
        return False
    if 'id = "_verify_wps_idle"' not in ctx.get("guards_registry", ""):
        return False
    if _WPS_IDLE_REL not in ctx.get("ci", ""):
        return False
    return True


# --------------------------------------------------------------------------- #
# §129 轮 N13：文档版本指针的覆盖面（「构建号」措辞 + 引文豁免 + 跨行手册自洽）
# --------------------------------------------------------------------------- #
_DOC_META_REL = "tools/_verify_doc_meta.py"
_DOC_DISCRIM_REL = "tools/_verify_doc_meta_version_discriminates.py"
#: 现行指针里「当前…构建号」这一措辞在**真实文档**里的最少命中数（实测 1：README）
#: ⇒ 堵「锚写对了但只在合成文本上命中」——本仓反复踩的那条（合成绿 ≠ 真实绿）
_N13_MIN_LIVE_HITS = 1
_N13_STALE = "2000.01.01"


def _load_tool_module(root: str, rel: str, tag: str):
    """按路径**真加载** tools 下的一个脚本（只为取它的纯函数/常量，不执行副作用）。"""
    import importlib.util

    path = os.path.join(root, *rel.split("/"))
    if not os.path.isfile(path):
        raise FileNotFoundError(path)
    spec = importlib.util.spec_from_file_location(tag, path)
    if spec is None or spec.loader is None:
        raise ImportError("无法为 %s 建加载器" % rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _run_doc_meta_pointers(root: str) -> dict:
    """**真调** `_verify_doc_meta` 的对账函数跑 ①–⑥ 六格 + ⑦ 真实文档命中 + ⑧ 端到端链
    + ⑨「fail-closed **接没接进 `main()`**」（AST 结构判定）。

    ⚠ 为什么不写「源码里有没有 RE_BUILD_NUMBER」这种文本断言（ADR-6）：常量名写对
      而正则写错（限定词漏 / 不允许跨行 / 豁免没生效）—— 文本看不出来，行为一眼看出。
    ⚠ 期望值**现算**（`actual_last_release()`），不写死版本号 ⇒ 本绑定不会随发版漂。
    任一模块加载失败 ⇒ ``{"err": ...}`` ⇒ 上层判 False（拿不到结论不是"没这一格"）。
    """
    out: dict[str, object] = {}
    try:
        mod = _load_tool_module(root, _DOC_META_REL, "_doc_meta_bound")
        rel_v = mod.actual_last_release()
        if not rel_v:
            return {"err": "读不到最新发布说明版本 ⇒ 无从对账"}
        stale = _N13_STALE
        # ① 现行指针措辞「当前对应构建号」写错 ⇒ 必须判红（N13 的正面）
        out["build_caught"] = any("构建号" in p for p in mod.check_versions(
            "exe 与安装器当前对应构建号 `%s`" % stale, "T"))
        # ② 写对 ⇒ 不红（否则本绑定会随每次发版误报）
        out["build_ok"] = mod.check_versions(
            "exe 与安装器当前对应构建号 `%s`" % rel_v, "T") == []
        # ③ 无限定词的「构建号」= 发布说明抬头的**本文自带构建号** ⇒ 不许当指针（否则
        #    30+ 篇旧发布说明全判红 ⇒ 唯一"修法"是整体豁免这一措辞 ⇒ 覆盖面倒退）
        out["unqualified_ignored"] = mod.check_versions(
            "- 构建号：`%s`" % stale, "T") == []
        # ④ 「」内引用别处的陈旧原句 ⇒ 不许当现行声明（N13 台账行自己就是被引用的一条）
        out["quoted_ignored"] = mod.check_versions(
            "写「exe 与安装器当前对应构建号 `%s`」" % stale, "T") == []
        # ⑤ 手册「手册版本 / 对应 exe」已拆成**两行** ⇒ 旧锚要求同行 ⇒ 命中 0 ⇒
        #    改坏手册版本守卫仍 PASS（本轮端到端变异实测打出来的）。允许跨行才算修好。
        out["manual_cross_line"] = any("不一致" in p for p in mod.check_versions(
            "> **手册版本**：v%s\n> ｜ **对应 exe**：文件版本 `%s`" % (stale, rel_v), "T"))
        # ⑥ 引文豁免的 fail-closed：引号不配对必须响亮判红（否则漏一个闭引号 ⇒
        #    从那儿往后全被当引文 ⇒ 守卫全绿而实际什么都没查）
        out["balance_bad"] = len(mod.quote_balance_problems(
            "漏了闭合引号的一句「%s" % stale, "T")) == 1
        out["balance_ok"] = mod.quote_balance_problems(
            "配对的「%s」" % stale, "T") == []
        # ⑦ 真实文档里这一措辞**确实**在扫（合成命中不等于真实命中）
        hits = 0
        findings = []
        for rel in mod.FILES:
            p = os.path.join(root, rel)
            if not os.path.isfile(p):
                continue
            with open(p, encoding="utf-8-sig") as fh:
                raw = fh.read()
            # 计数维度（套件数/契约数）不归本绑定管 —— 另有守卫；这里只查版本指针。
            findings += mod.quote_balance_problems(raw, rel)
            text = mod._strip_history_rows(raw)
            findings += mod.check_versions(text, rel)
            # §502：现行指针只剩「最近正式发版：v…」这一处（原「当前对应构建号」随
            # 文档重构删除，新口径是现取）⇒ 实盘命中改数它；仍是**真实文档**命中，
            # 不是合成文本 ⇒ 堵「锚写对了但只在合成上绿」。
            hits += sum(1 for m in mod.RE_LAST_RELEASE.finditer(text)
                        if not mod.in_quoted_span(text, m.start()))
        out["live_hits"] = hits
        out["real_pointers_clean"] = (findings == [])
        # ⑧ 端到端那条链：README 的真实行被改坏时，判别力脚本**能定位、能构造坏值**
        dmod = _load_tool_module(root, _DOC_DISCRIM_REL, "_doc_meta_discrim_bound")
        entries = [m for m in dmod.MUTATIONS if len(m) == 3 and m[2] == "最近正式发版"]
        out["discriminates_wired"] = len(entries) == 1
        if len(entries) == 1:
            d_rel, d_pat, _kw = entries[0]
            lineno, real = dmod.locate(dmod.ROOT / d_rel, d_pat)
            out["discriminates_hits_real"] = lineno is not None
            out["discriminates_bad_constructible"] = (
                lineno is not None and dmod.make_bad(real, "最近正式发版") != real)
        else:
            out["discriminates_hits_real"] = False
            out["discriminates_bad_constructible"] = False
        # ⑨【N13 收尾时补】「引号豁免的 fail-closed **接没接进主链路**」这件事，A 与上面
        #    那几格都**直接调用函数** ⇒ 摘掉主链路那句调用，两路都看不出来（实测：真仓
        #    变异 M6 三条通道原本全绿 ⇒ 绑定自身的缺口）。
        #    ⚠ 第一版只看「`main()` 里有没有调用」⇒ 照样漏绿：那份守卫的**判别力自检是
        #      内联在 `main()` 里的**（`if args.selftest:` 分支直接调那个函数）⇒ 摘掉扫描
        #      循环里的调用后，`main` 里**仍然**有调用点。⇒ 必须**排除 selftest 分支**，
        #      只看「真正扫文件那条路径」上有没有接线（结构判定，不读源码字面 ⇒ 合规 ADR-6）。
        import ast as _ast13

        def _is_selftest_branch(node):
            return (isinstance(node, _ast13.If)
                    and "selftest" in _ast13.dump(node.test))

        wired_in_main = False
        try:
            with open(os.path.join(root, _DOC_META_REL),
                      encoding="utf-8-sig") as _fh13:
                tree = _ast13.parse(_fh13.read())
            for fn in tree.body:
                if isinstance(fn, (_ast13.FunctionDef, _ast13.AsyncFunctionDef)) \
                        and fn.name == "main":
                    stack = list(fn.body)
                    kept = []
                    while stack:
                        node = stack.pop()
                        if _is_selftest_branch(node):
                            continue                 # 自检里的直调**不算**接线
                        kept.append(node)
                        stack.extend(_ast13.iter_child_nodes(node))
                    for node in kept:
                        if (isinstance(node, _ast13.Call)
                                and isinstance(node.func, _ast13.Name)
                                and node.func.id == "quote_balance_problems"):
                            wired_in_main = True
        except (OSError, SyntaxError, ValueError):
            wired_in_main = False
        out["balance_wired_in_main"] = wired_in_main
        q_entries = [m for m in dmod.MUTATIONS
                     if len(m) == 3 and m[2] == "直角引号不配对"]
        out["quote_discriminates_wired"] = len(q_entries) == 1
        if len(q_entries) == 1:
            q_rel, q_pat, _qkw = q_entries[0]
            q_line, q_real = dmod.locate(dmod.ROOT / q_rel, q_pat)
            q_bad = dmod.make_bad(q_real, "直角引号不配对") if q_line else ""
            out["quote_bad_constructible"] = (
                q_line is not None and q_bad.count("「") > q_bad.count("」"))
        else:
            out["quote_bad_constructible"] = False
    except Exception as exc:  # noqa: BLE001 — 任何失败都如实回报，不当"通过"
        return {"err": "%s: %s" % (type(exc).__name__, exc)}
    return out


def _probe_doc_meta_pointers(ctx: dict) -> bool:
    """N13：十四格**同时**成立才算已闭合（拆掉任意一条 ⇒ 判红）。"""
    g = ctx.get("doc_meta_pointers") or {}
    if "err" in g:
        return False
    for key in ("build_caught", "build_ok", "unqualified_ignored", "quoted_ignored",
                "manual_cross_line", "balance_bad", "balance_ok",
                "real_pointers_clean", "discriminates_wired",
                "discriminates_hits_real", "discriminates_bad_constructible",
                "balance_wired_in_main", "quote_discriminates_wired",
                "quote_bad_constructible"):
        if g.get(key) is not True:
            return False
    if int(g.get("live_hits") or 0) < _N13_MIN_LIVE_HITS:
        return False
    if 'id = "_verify_doc_meta"' not in ctx.get("guards_registry", ""):
        return False
    if _DOC_META_REL not in ctx.get("ci", ""):
        return False
    return True


# --------------------------------------------------------------------------- #
# §129 轮 N11：单元格引用的大小写口径（小写 `offset($f$2,…)` 曾算出错列号 38）
# --------------------------------------------------------------------------- #
_LIMIT_TEST_REL = "tests/test_limit_judge.py"
#: N11 的**症状**：`col_index("f") = ord('f')-64 = 38`（正确是 6）
_N11_WRONG_COL = 38
#: 主套件里点名为 N11 的行为测试条数下限（实测 7 条 ⇒ 留一点余量，但不许删空）
_N11_MIN_TESTS = 5
#: 本机普查的最少份数下限（实测 485 份 ⇒ 跌破就是扫描面被改坏，不是「模板变干净了」）
_N11_MIN_CENSUS_WB = 20
#: 本机普查面：全仓（只按**目录名**排除非本仓产物）可解压的工作簿
_N11_CENSUS_SKIP_DIRS = ("deliverables", ".workbuddy", "node_modules", "__pycache__",
                         ".git", "dist", "build", ".venv")
_N11_CENSUS_CAP = 600


def _census_offset_case(root: str) -> dict:
    """普查本仓工作簿里 ``OFFSET`` 的**大小写形态**（收紧判据的安全阀）。

    台账里那句「仓内工作簿全是大写 ⇒ 修法① 不影响任何真实模板」是**一次性事实**，
    和本守卫反复处理过的其它一次性事实同病 ⇒ 这里把它做成一格：将来有人往模板里写
    小写 ``offset(``（或 ``OFFSET(f2,…)`` 这种"函数大写、列字母小写"），这一格就红
    ——那时要么改模板、要么重新决策修法并把台账改掉，而不是让判官拿着错列号继续跑。
    ⚠ 只数**大小写形态**，不读内容；扫描面**限定在本仓路径之内**（作用域纪律），
      按目录名排除交付副本与非本仓产物 ⇒ 不碰仓库外的任何东西。
    ⚠ `data/` 按 AGENTS.md **不入库** ⇒ CI 新克隆上 `n_wb == 0`（如实记 n/a，
      不当"验过"）⇒ 本绑定**不靠**这一格撑，撑它的是行为格与主套件测试。
    """
    import zipfile

    upper_re = re.compile(rb"OFFSET\(")
    any_re = re.compile(rb"(?i:OFFSET)\(")
    lower_ref_re = re.compile(rb"OFFSET\(\s*\$?[a-z]{1,3}\$?\d")
    paths: list[str] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [x for x in dirnames if x not in _N11_CENSUS_SKIP_DIRS]
        for fn in filenames:
            # `.xlsb` 是**平铺** OPC 包（不是 zip）⇒ 不在普查面上（不是"跳过即安全"，
            #   而是它压根不属于这里能读的那一类；份数照实计入 `n_skipped_ext`）。
            if fn.lower().endswith((".xlsm", ".xlsx")):
                paths.append(os.path.join(dirpath, fn))
    paths.sort()
    capped = len(paths) > _N11_CENSUS_CAP
    n_wb = n_upper = n_any = n_lower_ref = n_unreadable = 0
    for p in paths[:_N11_CENSUS_CAP]:
        try:
            with zipfile.ZipFile(p) as zf:
                blob = b"".join(
                    zf.read(n) for n in zf.namelist()
                    if n.startswith("xl/worksheets/") and n.endswith(".xml"))
        except Exception:  # noqa: BLE001 — 打不开就**计数**，不许静默当「没读到=没有」
            n_unreadable += 1
            continue
        n_wb += 1
        n_upper += len(upper_re.findall(blob))
        n_any += len(any_re.findall(blob))
        n_lower_ref += len(lower_ref_re.findall(blob))
    return {"n_wb": n_wb, "n_offset": n_upper,
            "n_offset_not_upper": max(0, n_any - n_upper),
            "n_ref_letter_lower": n_lower_ref,
            "n_unreadable": n_unreadable, "capped": capped}


def _scan_limit_case_tests(root: str) -> dict:
    """数主套件里点名为 N11 的行为测试（AST ⇒ 「测试在位」是结构事实，不是字面搜索）。"""
    import ast as _ast11

    out: dict[str, object] = {"n11_tests": 0, "unreadable": True}
    path = os.path.join(root, _LIMIT_TEST_REL)
    try:
        with open(path, encoding="utf-8-sig") as fh:
            tree = _ast11.parse(fh.read())
    except (OSError, SyntaxError, ValueError):
        return out
    out["unreadable"] = False
    out["n11_tests"] = sum(
        1 for node in tree.body
        if isinstance(node, (_ast11.FunctionDef, _ast11.AsyncFunctionDef))
        and node.name.startswith("test_n11"))
    return out


def _run_limit_judge_probe(root: str) -> dict:
    """**真加载**判官本体跑行为格（不读源码字面 ⇒ 合规 ADR-6）。

    ⚠ 公式常量**借主套件那份**（`UNIT_FORMULA` / `UNIT_PARAMS` 逐字取自生产模板）
      ⇒ 不另抄一份：抄了就是 N1 那条「测试抄生产判据」的镜像版本。
    ⚠ 「写对必须能判」与「写坏必须不判」**成对**出现：只测后者会退化成
      「把识别整支删掉也算修好」那种不修法（恒 None 的判官一样能过绿）。
    任一模块加载失败 ⇒ ``{"err": ...}`` ⇒ 上层判 False（拿不到结论不是"没这一格"）。
    """
    out: dict[str, object] = {}
    saved = list(sys.path)
    try:
        for p in (root, os.path.join(root, "src")):
            if p not in sys.path:
                sys.path.insert(0, p)
        from monitor_tool.core import column_ref as cref
        from monitor_tool.core import limit_judge as lj
        tmod = _load_tool_module(root, _LIMIT_TEST_REL, "_limit_case_tests_bound")
        unit = tmod.UNIT_FORMULA.format(r=2, **tmod.UNIT_PARAMS)
        isnum = unit.replace(
            "_xlpm.mf,OFFSET(F2,0,5)",
            "_xlpm.mf,IF(ISNUMBER(OFFSET(F2,0,5)),OFFSET(F2,0,5),_xlpm.lz)")
        # ① 大写（现网形态）照旧解析且列号正确 ⇒ 收紧没有把能判的也一起收紧掉
        spec = lj.parse_limit_spec("位移表", unit, 6)
        out["upper_parsed"] = (spec is not None and spec.lz_col == 12
                               and spec.mf_col == 11)
        spec_i = lj.parse_limit_spec("坑外水位", isnum, 6)
        out["isnum_upper_parsed"] = (spec_i is not None and spec_i.mf_col == 11
                                     and spec_i.mf_fallback_to_lz)
        # ②③④ 三种小写形态 ⇒ 明确**不判**（返回 None），而不是产出错列号
        out["fn_lower_rejected"] = lj.parse_limit_spec(
            "位移表", unit.replace("OFFSET(F2,0,5)", "offset(F2,0,5)"), 6) is None
        out["letter_lower_rejected"] = lj.parse_limit_spec(
            "位移表", unit.replace("OFFSET(F2,0,5)", "OFFSET(f2,0,5)"), 6) is None
        out["isnum_lower_rejected"] = lj.parse_limit_spec(
            "坑外水位", isnum.replace("OFFSET(F2,0,5)", "offset(f2,0,5)"), 6) is None
        # ⑤ 症状格：台账点名的那个签名串，任何入口都产不出 38
        sig = ("offset(F2,0,5)", "offset($f$2,0,5)", "OFFSET(f2,0,5)",
               "Offset($F$2,0,5)",
               "if(isnumber(OFFSET(F2,0,5)),OFFSET(F2,0,5),lz)",
               "IF(ISNUMBER(offset(f2,0,5)),offset(f2,0,5),lz)")
        got = [v for s in sig for v in (lj._resolve_ref_col(s, 2), lj._parse_mf(s, 2))]
        out["never_wrong_col"] = (all(v is None for v in got)
                                  and _N11_WRONG_COL not in
                                  [x for v in got if isinstance(v, tuple)
                                   for x in v])
        # ⑥⑦ 大小写口径：两支 OFFSET 正则都不忽略大小写，且与 `_RE_REF` **同口径**
        #     （只改一支 ⇒ 洞还在；反过来把 `_RE_REF` 放宽 ⇒ 小写变成「能判但列号错」）
        out["offsets_case_sensitive"] = not (
            lj._RE_OFFSET.flags & re.IGNORECASE
            or lj._RE_ISNUM_OFFSET.flags & re.IGNORECASE)
        out["ref_policy_consistent"] = not (
            lj._RE_REF.flags & re.IGNORECASE
            or lj._RE_OFFSET.flags & re.IGNORECASE
            or lj._RE_ISNUM_OFFSET.flags & re.IGNORECASE)
        # ⑧ 修法确在**识别侧**：`col_index` 仍不归一（换成修法② 就是要改台账）
        out["col_index_not_normalized"] = (cref.col_index("f") == _N11_WRONG_COL
                                           and cref.col_index("F") == 6)
        # ⑩ 本机普查（CI 上 n/a：`data/` 不入库 ⇒ 份数 0）
        census = _census_offset_case(root)
        out["census"] = census
        out["census_safe"] = (census["n_wb"] == 0
                              or (census["n_offset_not_upper"] == 0
                                  and census["n_ref_letter_lower"] == 0))
        # ⑪ 反「把扫描面改成空集」：`data/` 明明在场却量不到份数 ⇒ 那一格的"零发现"
        #     是假的（本仓反复踩过的同型缺口 ⇒ 宁可显式判红，也不能让它退化成恒绿）
        data_present = os.path.isdir(os.path.join(root, "data"))
        out["census_populated"] = ((not data_present)
                                   or census["n_wb"] >= _N11_MIN_CENSUS_WB)
    except Exception as exc:  # noqa: BLE001 — 任何失败都如实回报，不当"通过"
        return {"err": "%s: %s" % (type(exc).__name__, exc)}
    finally:
        sys.path[:] = saved
    return out


def _probe_limit_judge_case(ctx: dict) -> bool:
    """N11：**十三格同时**成立才算已闭合（拆掉任意一条 ⇒ 判红）。

      ①② 大写（现网两种形态：直取 + 兜底链）仍能判且列号逐字正确
         ⇒ 堵「把识别整支删掉冒充修好」（恒 None 的判官过不了这两格）；
      ③④⑤ 三种小写形态（函数名 / 列字母 / 兜底链）⇒ 明确不判；
      ⑥ 症状格：台账点名的签名串在任何入口都产不出错列号 38；
      ⑦⑧ 正则 flags：两支 OFFSET 不忽略大小写，且与 `_RE_REF` 同口径
         （堵「只修一支」与「反过来把 `_RE_REF` 放宽」两个相反方向）；
      ⑨ `col_index` 仍**不**归一 ⇒ 证明用的是修法①（识别侧）而不是顺手改成修法②；
      ⑩ 本机普查无小写（`data/` 普查只作**本机安全阀**，
         CI 上份数为 0 ⇒ 如实 n/a，不当"验过"，也不当判据的唯一支撑）；
      ⑪ 反「空集式零发现」：`data/` 明明在场却量不到 ≥20 份 ⇒ 那一格的零发现是假的；
      ⑫⑬ 行为测试 ≥5 条在位（AST 数 ⇒ 堵「删判据冒充修好」）
         + 该套件登记进 `run_all_tests.py` 的 SUITES ⇒ 堵「写了但从不跑」。
    """
    pr = ctx.get("limit_judge_probe") or {}
    if "err" in pr:
        return False
    for key in ("upper_parsed", "isnum_upper_parsed", "fn_lower_rejected",
                "letter_lower_rejected", "isnum_lower_rejected", "never_wrong_col",
                "offsets_case_sensitive", "ref_policy_consistent",
                "col_index_not_normalized", "census_safe", "census_populated"):
        if pr.get(key) is not True:
            return False
    scan = ctx.get("limit_case_scan") or {}
    if scan.get("unreadable"):
        return False
    if int(scan.get("n11_tests") or 0) < _N11_MIN_TESTS:
        return False
    if _LIMIT_TEST_REL.rsplit("/", 1)[-1] not in ctx.get("suites", ""):
        return False
    return True


# --------------------------------------------------------------------------- #
# §129 · N12：日期序列号区间**只有一个口径**（`chart_rows` 不再自带 60000）
# --------------------------------------------------------------------------- #

_CHART_REL = "src/monitor_tool/core/chart_rows.py"
_SW_REL = "src/monitor_tool/core/sampling_wiring.py"
_CHART_TEST_REL = "tests/test_chart_rows_online.py"
#: 三个**消费者**（真机对照/编排套件）：此前各自抄了一份区间数字 ⇒ 必须 import 单源
_CHART_CONSUMERS = ("tests/verify_rounds_e2e.py",
                    "tests/verify_rounds_spec.py",
                    "tests/verify_sampling_wiring.py")
#: **宏** `_mfIsDate` 的开区间 —— 本守卫里的**外部真值源**（第三方）：
#: 单源被改成别的值（含"统一到 60000 那一侧"）⇒ 这一格判红 ⇒ 逼着回台账写方向。
_MACRO_LO, _MACRO_HI = 20000, 80000
#: 逐点一致性网格（**含** 60000~80000 那段 = N12 的实效段）
_N12_GRID = (None, True, False, 0, -1, 19999, 20000, 20001, 44049, 59999,
             60000, 60001, 70000, 79999, 80000, 80001, 90000)
_N12_MIN_TESTS = 4


def _tree(root: str, rel: str):
    """解析一个仓内文件的 AST（读不到/语法错 ⇒ 抛异常，由上层如实记 err）。"""
    import ast

    with open(os.path.join(root, *rel.split("/")), encoding="utf-8") as fh:
        return ast.parse(fh.read())


def _imports_serial_source(root: str, rel: str) -> bool:
    """该文件是否从 `sampling_wiring` 取区间（AST ⇒ 不读源码字面，合规 ADR-6）。

    认两种形态：``from monitor_tool.core.sampling_wiring import …`` /
    ``from monitor_tool.core import sampling_wiring`` / 直接 import 那个模块。
    """
    import ast

    _MOD = "monitor_tool.core.sampling_wiring"
    try:
        tree = _tree(root, rel)
    except (OSError, SyntaxError, ValueError):
        return False
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            if node.module == _MOD:
                return True
            if node.module == "monitor_tool.core" and any(
                    a.name == "sampling_wiring" for a in node.names):
                return True
        elif isinstance(node, ast.Import):
            if any(a.name == _MOD for a in node.names):
                return True
    return False


def _has_serial_literal_compare(root: str, rel: str) -> bool:
    """该文件是否还有**第二处区间定义**（AST 结构判定，不是文本 grep）。

    两种形态都要抓（§129 · N12 变异实证 M4 实测出来的缺口 —— 首版本函数只查①，
    于是「import 之后又把别名下成字面量」这种形态在 B 通道**全绿** ⇒ 补的是判据，
    不是放宽期望）：
      ① 比较式里写死 ``20000`` / ``80000`` / ``60000``（抄一份旧口径）；
      ② 把 `_SERIAL_LO` / `_SERIAL_HI`（或 `DATE_SERIAL_MIN` / `DATE_SERIAL_MAX`）
         **重新赋值成字面量** ⇒ 与单源**同值**的第二处定义：行为上永远看不出来，
         但下次只改一处就分叉，正是 N12 的复发形态。
    读不到文件 ⇒ 返回 ``True``（不能把"没扫到"当成"没有"）。
    """
    import ast

    banned = (_MACRO_LO, _MACRO_HI, 60000)
    rebound = ("_SERIAL_LO", "_SERIAL_HI", "DATE_SERIAL_MIN", "DATE_SERIAL_MAX")
    try:
        tree = _tree(root, rel)
    except (OSError, SyntaxError, ValueError):
        return True
    for node in ast.walk(tree):
        if isinstance(node, ast.Compare):
            for operand in [node.left, *node.comparators]:
                if isinstance(operand, ast.Constant) and operand.value in banned:
                    return True
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if (isinstance(target, ast.Name) and target.id in rebound
                        and isinstance(node.value, ast.Constant)):
                    return True
    return False


def _scan_n12_tests(root: str) -> dict:
    """AST 数点名 ``test_n12_*`` 的测试函数 + 有没有**字面量**边界探针。"""
    import ast

    out: dict[str, object] = {"n12_tests": 0, "has_boundary_literals": False,
                              "unreadable": False}
    try:
        tree = _tree(root, _CHART_TEST_REL)
    except (OSError, SyntaxError, ValueError):
        out["unreadable"] = True
        return out
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name.startswith("test_n12"):
            out["n12_tests"] = int(out["n12_tests"]) + 1
        if (isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "_is_date_header"):
            for arg in node.args:
                if isinstance(arg, ast.Constant) and arg.value in (_MACRO_LO, _MACRO_HI):
                    out["has_boundary_literals"] = True
    return out


def _run_chart_serial_probe(root: str) -> dict:
    """**真加载** `chart_rows` + 单源跑行为格（不读源码字面 ⇒ 合规 ADR-6）。

    成对判据（本轮立的口径）：既量「60000~80000 那段现在**认**」也量「两端与区间外
    现在**不认**」⇒ 把区间写成"任何数字都算日期"这种不修法过不了绿。
    任一模块加载失败 ⇒ ``{"err": ...}`` ⇒ 上层判 False（拿不到结论不是"没这一格"）。
    """
    out: dict[str, object] = {}
    saved = list(sys.path)
    try:
        for p in (root, os.path.join(root, "src")):
            if p not in sys.path:
                sys.path.insert(0, p)
        from monitor_tool.core import chart_rows as ch
        from monitor_tool.core import sampling_wiring as sw

        # ① 单源的数值 = **宏**口径（外部真值源）⇒ 堵"统一到错的那一侧"
        out["macro_interval"] = (sw.DATE_SERIAL_MIN == _MACRO_LO
                                 and sw.DATE_SERIAL_MAX == _MACRO_HI)
        # ② N12 的实效段现在**认**（旧的 60000 上界在这里说不）
        out["band_above_60000_is_date"] = all(
            ch._is_date_header(v) is True for v in (60000, 60001, 70000, 79999))
        # ③④ 两端**开区间** + 区间外不认 ⇒ 堵"顺手改成闭区间 / 改成无限大"
        out["lo_boundary_excluded"] = ch._is_date_header(_MACRO_LO) is False
        out["hi_boundary_excluded"] = ch._is_date_header(_MACRO_HI) is False
        out["outside_excluded"] = (ch._is_date_header(_MACRO_LO - 1) is False
                                   and ch._is_date_header(_MACRO_HI + 1) is False
                                   and ch._is_date_header(90000) is False)
        # ⑤ 数字字符串那一支（`chart_rows` 独有）同区间
        out["string_same_interval"] = (ch._is_date_header("70000") is True
                                       and ch._is_date_header("80000") is False
                                       and ch._is_date_header("19999") is False)
        # ⑥ 与单源**逐点一致** ⇒ 这正是 N12 那句「两条路径结论相反」的否定
        out["parity_with_single_source"] = all(
            ch._is_date_header(v) is sw._is_date_value(v) for v in _N12_GRID)
        # ⑦ 公式表头永远不是日期列（既有口径别被顺手放宽）
        out["formula_header_rejected"] = ch._is_date_header(44049, "=$NT$2") is False
        # ⑧ 本模块的区间确实来自 import，且**比较式里没有区间字面量**（AST）
        out["chart_imports_source"] = _imports_serial_source(root, _CHART_REL)
        out["chart_no_own_literals"] = not _has_serial_literal_compare(root, _CHART_REL)
        # ⑨–⑪ 三个消费者同样只走单源（抄写形态回归 ⇒ 判红）
        for rel in _CHART_CONSUMERS:
            key = "consumer_" + rel.rsplit("/", 1)[-1].replace(".py", "")
            out[key] = (_imports_serial_source(root, rel)
                        and not _has_serial_literal_compare(root, rel))
    except Exception as exc:  # noqa: BLE001 — 任何失败都如实回报，不当"通过"
        return {"err": "%s: %s" % (type(exc).__name__, exc)}
    finally:
        sys.path[:] = saved
    return out


def _probe_chart_serial_interval(ctx: dict) -> bool:
    """N12：**十六格同时**成立才算已闭合（拆掉任意一条 ⇒ 判红）。

      ① 单源的数值 = 宏 ``_mfIsDate`` 的 ``20000 < v < 80000``（外部真值源写死在守卫里
         ⇒ 单源自己往任何一侧漂都判红，包括"统一到 60000 那一侧"）；
      ② 60000~80000 那段（约 2064-06 之后）现在**认**是日期 ⇒ N12 的实效段；
      ③④ 两端开区间 + 区间外不认 ⇒ 与②**成对**（只测②等于"任何数字都算日期"也绿）；
      ⑤ 数字字符串那一支同区间（`chart_rows` 独有的形态，漏了就又分叉）；
      ⑥ 与单源逐点一致（网格覆盖那段实效区间）；
      ⑦ 公式表头仍不认；
      ⑧ `chart_rows` 从单源 import 且比较式里**没有**区间字面量（AST ⇒ 抓"同值的第二处
         定义"，那种在行为上永远看不出来）；
      ⑨⑩⑪ 三个消费者（`verify_rounds_e2e` / `verify_rounds_spec` /
         `verify_sampling_wiring`）同样 import 单源 + 无字面量；
      ⑫ 点名 ``test_n12_*`` 的行为测试 ≥4 条在位（AST 数 ⇒ 堵「删判据冒充修好」）；
      ⑬ **字面量**边界探针在位（不从单源派生 ⇒ 单源被改动时当场红，N1 同一手法）；
      ⑭ 该套件登记进 `run_all_tests.py` 的 SUITES ⇒ 堵「写了但从不跑」；
      ⑮⑯ 探针/扫描**没有 err、没有 unreadable** ⇒ 加载失败与"文件读不到"都算红，
         绝不当"没这一格"。
    """
    pr = ctx.get("chart_serial_probe") or {}
    if "err" in pr:
        return False
    for key in ("macro_interval", "band_above_60000_is_date", "lo_boundary_excluded",
                "hi_boundary_excluded", "outside_excluded", "string_same_interval",
                "parity_with_single_source", "formula_header_rejected",
                "chart_imports_source", "chart_no_own_literals",
                "consumer_verify_rounds_e2e", "consumer_verify_rounds_spec",
                "consumer_verify_sampling_wiring"):
        if pr.get(key) is not True:
            return False
    scan = ctx.get("n12_scan") or {}
    if scan.get("unreadable"):
        return False
    if int(scan.get("n12_tests") or 0) < _N12_MIN_TESTS:
        return False
    if not scan.get("has_boundary_literals"):
        return False
    if _CHART_TEST_REL.rsplit("/", 1)[-1] not in ctx.get("suites", ""):
        return False
    return True


#: 登记在册的台账结论：id / 台账行锚点（唯一子串）/ 探针 / 该结论「已修」时的判据描述
CLAIMS = [
    {"id": "C1", "row_key": "release-gate 在干净 clone 上必然失败",
     "probe": _probe_release_gate,
     "fixed_desc": "release-gate 已含 前端构建步 + PyInstaller + --with-e2e/--with-pack"},
    {"id": "C2", "row_key": "宏补丁判据两套口径已分歧",
     "probe": _probe_macro_markers,
     "fixed_desc": "MACRO_PATCH_MARKERS 已是单源元组且含 [DATE-LIST-V1] 等关键标记"},
    {"id": "C3", "row_key": "CI 无 pull_request 触发",
     "probe": _probe_pr_trigger,
     "fixed_desc": "ci.yml 已加 pull_request 触发（含 synchronize）"},
    {"id": "C4", "row_key": "COM 信任边界未收紧",
     "probe": _probe_com_trust,
     "fixed_desc": "run_core 已按文件分级设 AutomationSecurity 且 UpdateLinks=0"},
    {"id": "S3-1", "row_key": "实例锁是 check-then-write",
     "probe": _probe_lock_atomic,
     "fixed_desc": "instancelock 已用 os.open(O_CREAT|O_EXCL) 原子占位"},
    # ---- §118 轮审查新增的 4 条**仍开着**的真待办（进绑定 ⇒ 将来修好即逼台账回写）----
    {"id": "S6-1", "row_key": "autofill 端点零覆盖",
     "probe": _probe_autofill_backup,
     "fixed_desc": "模板 autofill 的写前备份失败已不再静默放行（须有契约覆盖）"},
    {"id": "S6-2", "row_key": "源文本守卫读原文",
     "probe": _probe_gui_src_text,
     "fixed_desc": "源文本守卫已不再用 `in src` 原文子串判定"},
    {"id": "S6-3", "row_key": "新鲜度守卫 fail-open",
     "probe": _probe_freshness_failopen,
     "fixed_desc": "新鲜度守卫已不吞异常静默 PASS（判不出 ⇒ 显式 SKIP/判红）"},
    {"id": "S6-4", "row_key": "行数棘轮覆盖面有缺口",
     "probe": _probe_budget_coverage,
     "fixed_desc": "engine.py 与 store.py 已登记进行数预算闸"},
    # §121 轮：审查剩下的一项**可判据化**的待办 ⇒ 也纳入绑定（修好即逼台账回写）。
    # ⚠ 另两项（S6-6 逐字匹配假红面 / S6-7 分钟粒度漏判）是**取舍与已知边界**，
    #   **不是**待修的缺陷 ⇒ **刻意不进绑定**（进绑定会在「本来就不该修」时误报）。
    {"id": "S6-5", "row_key": "模板「体检」GET 端点仍零契约覆盖",
     "probe": _probe_modules_get_covered,
     "fixed_desc": "GET /templates/<id>/modules（体检）已有契约覆盖"},
    # §122 轮：**已闭合**项的**防回退**绑定（修好了就钉住，别让人悄悄改回去）。
    {"id": "S6-8", "row_key": "台账导入的 xlsx 分支从不跳过「公式载荷行」",
     "probe": _probe_xlsx_formula_guard,
     "fixed_desc": "xlsx 分支已按同一判据跳过公式载荷行"},
    # §123 轮：三条**已闭合**项的防回退绑定 + 一条**仍开着**的真待办。
    {"id": "S6-9", "row_key": "实例锁的异常/清理分支零契约覆盖",
     "probe": _probe_lock_cleanup_covered,
     "fixed_desc": "instancelock 写失败分支已「先关句柄再删」且有 ≥12 条清理分支用例"},
    {"id": "S6-10", "row_key": "ProgID 三份手抄把真回归洗成 SKIP",
     "probe": _probe_progid_drift_bound,
     "fixed_desc": "生产 PROG_IDS ⊆ 两份独立探测的漂移判据已成立"},
    {"id": "S6-10b", "row_key": "红线的 AST 扫描只看",
     "probe": _probe_progid_scan_repo_wide,
     "fixed_desc": "红线 AST 扫描已扩到 src/web/tests/tools/packaging 全仓"},
    {"id": "S6-11", "row_key": "卫生守卫只看顶层",
     "probe": _probe_dist_subtree_hygiene,
     "fixed_desc": "dist 子树卫生判据 + 非交付物隔离器已进发版第 ⑦ 步"},
    # §123 轮**结算 T6 债时实测抓到**的构建流水线缺陷（不是补测试，是配对断裂的根源）。
    {"id": "S6-13", "row_key": "exe 与安装器的版本号来自两个时刻",
     "probe": _probe_installer_version_paired,
     "fixed_desc": "安装器 AppVersion 已取自产物（build/version_info.txt），不再用人手敲的 --version"},
    # §124 轮：S6-12 已修 ⇒ 转为**防回退**绑定（谁把按名杀的代码搬回来 ⇒ 立刻判红）。
    {"id": "S6-12", "row_key": "真机看门狗按映像名强杀全部 WPS 进程",
     "probe": _probe_watchdog_blanket_kill,
     "fixed_desc": "真机看门狗已改为「只关本测试副本 + 按 PID 定向收尾」，"
                   "全仓无按映像名杀 WPS 的调用，且行为守卫已进主套件"},
    # §125 轮：评审报告 P1-4（本地/CI 两通道结论无对账）已修 ⇒ **防回退**绑定
    # （本体 / 提取器复用 / 注册表登记 / CI 接线，拆掉任意一件 ⇒ 判红）。
    {"id": "S6-14", "row_key": "本地与 CI 两条执行通道结论无对账",
     "probe": _probe_channel_reconciliation,
     "fixed_desc": "两通道结论对账守卫已落地（采样双跑 + 既有提取器复用 + "
                   "注册表/CI 接线齐全）"},
    # §128 轮（规范化整理）N1/N2/N3 闭合 ⇒ 转为**防回退**绑定：
    # 谁把抄件/第二份实现/零引用符号搬回来，台账还写着 ✅ ⇒ 立刻判红。
    # ⚠ `status_col: 5` —— §1.5 那张表是「| # | 事项 | 优先级 | 证据 | 状态 |」，
    #   状态在**第 5 列**（§1.1/§1.2 的表才是第 2 列）⇒ 不声明会把已闭合读成仍开着。
    {"id": "N1", "row_key": "测试抄生产判据", "status_col": 5,
     "probe": _probe_test_copies_prod_judgement,
     "fixed_desc": "B 层真机套件已 import 生产单源 `first_date_run_from_row1`，"
                   "本地抄件已删，且开区间边界探针在位"},
    {"id": "N2", "row_key": "列字母换算多份实现", "status_col": 5,
     "probe": _probe_column_ref_single_source,
     "fixed_desc": "列字母换算只有 `core/column_ref.py` 一份实现，"
                   "黄金基线（与搬家前逐字节比对）测试在位并已进主套件"},
    {"id": "N3", "row_key": "9 个零引用符号", "status_col": 5,
     "probe": _probe_zero_ref_symbols_cleared,
     "fixed_desc": "13 个零引用符号（9 个登记 + 级联私有件）全仓 AST 无定义"},
    {"id": "N4", "row_key": "判据依据指向 gitignored 目录", "status_col": 5,
     "probe": _probe_no_external_evidence_links,
     "fixed_desc": "代码侧证据外链命中归零 + 取证结论已入库并登记进索引 + "
                   "生产 docstring 仍带依据摘要（删引用不算修好）"},
    {"id": "N5", "row_key": "守卫脚手架", "status_col": 5,
     "probe": _probe_guard_scaffold_single_source,
     "fixed_desc": "脚手架只有 `tools/_lib.py` 一份（AST 体快照零复制 + ok/bad 名字宽锚 "
                   "归零 + 无 `_read` 自己 open），≥10 个模块真 import，"
                   "且 `_verify_pinned_deps` 空锁兜底经 A/B 仍在位"},
    {"id": "N6", "row_key": "速查行」三处维护点", "status_col": 5,
     "probe": _probe_release_pipeline_single_source,
     "fixed_desc": "发版流水线只有一处权威表：两份速查文档不再复述九步、凡写出的次序都是"
                   "权威表行序的子序列、指向仍在位，且守卫本体已登记进注册表与 ci.yml"},
    {"id": "N7", "row_key": "索引登记不完整", "status_col": 5,
     "probe": _probe_doc_index_expanded,
     "fixed_desc": "索引守卫扫描面扩到 `docs/` 根 + `archive/`（archive 走目录级入口逐份登记，"
                   "断一条链子照样红），份数段与分节份数改为**与磁盘实数逐条对账**，"
                   "且真调 `analyze()` 零发现"},
    {"id": "N8", "row_key": "仓根两份时效性报告未按 ADR-5 归档", "status_col": 5,
     "probe": _probe_root_reports_archived,
     "fixed_desc": "两份 2026-10-19 报告已 `git mv` 进 `records/reports/`（正文原貌、篇首加归档声明）、"
                   "逐份登记进文档索引且守卫零发现，且 ADR-5 **§2.1 决策段**把口径写到「仓库根」"},
    {"id": "N10", "row_key": "发布说明登记守卫的扫描正则只认严格四段", "status_col": 5,
     "probe": _probe_release_registration,
     "fixed_desc": "发布说明两种命名形态同进扫描集（临时目录**行为**实测：无后缀 / 带中文后缀 / "
                   "取不出版本号的盲区名），判定面收到「索引 §三 表行逐份覆盖」，"
                   "且真调 `analyze()` 零发现、份数与表行数都过下限"},
    # §129 轮 路线 1.5 ⇒ 登记为台账 **N15** 并**当场**转防回退绑定（八条同时成立，逐条对应
    # 一种"最省事的不修法"：裁扫描面 / 改坏抽取正则 / 把锚点判据架空 / 动用豁免 /
    # 剥离过头 / 只本机手跑 ⇒ 详见 `_probe_doc_links_guard` 文档串）。
    {"id": "N15", "row_key": "ADR-5「断链 = 0」只是一次性事实", "status_col": 5,
     "probe": _probe_doc_links_guard,
     "fixed_desc": "全仓 `.md`/`.html` 相对链接判定已持续化：真调 `analyze()` 零发现 + "
                   "扫描面与链接数与锚点命中三条下限 + 剥离代码区**行为**探针四格全真 + "
                   "豁免清单为空 + 注册表与 ci.yml 接线齐全"},
    # §129 轮 N14 ⇒ 闭合并**当场**转防回退绑定（七条同时成立，逐条对应一种回退：
    # 取回空清单 / 兜底链加回来 / 抹掉 fail-closed / 改坏守卫自检 / 硬编码副本 /
    # 消费者绕开 check_now 裸调 decide / 删掉行为测试 ⇒ 详见 `_probe_wps_idle_single_source`）。
    {"id": "N14", "row_key": "WPS 占用探针的 import 兜底链第一级恒失败", "status_col": 5,
     "probe": _probe_wps_idle_single_source,
     "fixed_desc": "探针改为 `wps_registry` 的**字典取值**（公开 accessor `get_features()`）"
                   "且三级兜底已删：清单逐字等于注册表 profile 值 + 干净子进程只载 registry"
                   "（不背 COM）+ 空清单注入后 `check_now`/`main` 均判 1 + `--selftest` 通道绿"
                   " + 全仓无绕过 fail-closed 的裸调 `decide()` + ≥5 条行为测试已进主套件"},
    # §129 轮 N13 ⇒ 闭合并**当场**转防回退绑定（逐条对应一种回退：把措辞锚改回只认
    # 「构建版本」/ 丢掉限定词让发布说明集体误报 / 引文豁免没生效 / 漏一个闭引号把
    # 后半篇全变成"引文" / 手册那条锚改回只认同行 ⇒ 详见 `_probe_doc_meta_pointers`）。
    {"id": "N13", "row_key": "版本指针句式落在守卫覆盖面外", "status_col": 5,
     "probe": _probe_doc_meta_pointers,
     "fixed_desc": "版本指针对账认得「当前…构建号」这一措辞（限定锚 + 「」引文豁免 + "
                   "引号不配对 fail-closed **且该 fail-closed 真的接在 `main()` 里**），"
                   "且手册「手册版本/对应 exe」允许跨行自洽；真实文档有命中、现仓零发现，"
                   "端到端判别力脚本对 README 那行可定位可构坏、并能咬住「只摘接线」这种形态"},
    # §129 轮 N11 ⇒ 闭合并**当场**转防回退绑定（逐条对应一种回退：把 `IGNORECASE` 加回
    # 其中一支 / 反过来把 `_RE_REF` 也放宽 / 在 `col_index` 里 `upper()`（换成修法②却没改
    # 台账）/ 把识别整支删成恒 None / 删掉行为测试 ⇒ 详见 `_probe_limit_judge_case`）。
    {"id": "N11", "row_key": "小写单元格引用算出错列号", "status_col": 5,
     "probe": _probe_limit_judge_case,
     "fixed_desc": "三支引用正则（`_RE_REF` / `_RE_OFFSET` / `_RE_ISNUM_OFFSET`）**同口径"
                   "只认大写** ⇒ 小写引用在解析阶段就失败（该表进「未覆盖」），不再走到"
                   "`col_index` 算出错列号 38；修法落在**识别侧**（`col_index` 仍不归一），"
                   "大写现网形态照旧能判且列号逐字正确；≥5 条行为测试已进主套件"},
    {"id": "N12", "row_key": "日期序列号上界两套口径", "status_col": 5,
     "probe": _probe_chart_serial_interval,
     "fixed_desc": "日期序列号区间**只有一处定义**（`sampling_wiring` = 宏 `_mfIsDate` 的"
                   "`20000 < v < 80000`），`chart_rows` 与三个真机消费者一律 import ⇒ "
                   "60000~80000（约 2064-06 之后）不再出现「宏认是日期、本模块认不是」；"
                   "行为判据 = 与单源逐点一致 + 开区间**字面量**边界探针 + AST 查"
                   "「同值的第二处定义」；≥4 条点名行为测试已进主套件"},
]


# --------------------------------------------------------------------------- #
# 上下文与判定（**纯函数** ⇒ 自检能直接喂合成输入）
# --------------------------------------------------------------------------- #
def _read_ctx(root: str) -> dict:
    """读齐判据要用的文件（读不到 ⇒ 空串 ⇒ 探针判 False ⇒ 不假绿）。"""

    def rd(rel: str) -> str:
        try:
            with open(os.path.join(root, rel), encoding="utf-8", errors="replace") as fh:
                return fh.read()
        except OSError:
            return ""

    src_all = []
    src_dir = os.path.join(root, "src")
    for dp, dn, fns in os.walk(src_dir):
        dn[:] = [d for d in dn if d != "__pycache__"]
        for fn in fns:
            if fn.endswith(".py"):
                try:
                    with open(os.path.join(dp, fn), encoding="utf-8",
                              errors="replace") as fh:
                        src_all.append(fh.read())
                except OSError:
                    pass
    return {
        # 【§380 · 分卷不改语义】「四、已关闭」的 18 个 4.x 小节已迁到归档文件，而其中的
        # C1~S6-3 等 19 条是**防回退绑定**（"当时判已修"必须绑住"代码仍满足"）——它们
        # 是**活判据**，不是纯历史。⇒ 扫面必须含归档文件，否则这些条目会被判成
        # "台账里找不到 ⇒ 守卫失配"（19 连长红），那是分卷造成的假红，不是代码退化。
        "todo": (rd(os.path.join("records", "TODO.md")) + "\n"
                 + rd(os.path.join("records", "TODO_归档_已关闭.md"))),
        "ci": rd(os.path.join(".gitea", "workflows", "ci.yml")),
        "ci_wps_probe": rd(os.path.join("tools", "ci_wps_probe.sh")),
        "common": rd(os.path.join("src", "monitor_tool", "core", "common.py")),
        "run_core": (rd(os.path.join("src", "monitor_tool", "core", "run_core.py"))
                     + "\n"
                     + rd(os.path.join("src", "monitor_tool", "core", "run_core_context.py"))),
        "lock": rd(os.path.join("web", "backend", "app", "instancelock.py")),
        # §118 轮新增 4 条探针要读的文件
        "templates": rd(os.path.join("web", "backend", "app", "api", "templates.py")),
        "gui_logic": rd(os.path.join("tests", "test_gui_logic.py")),
        "freshness": rd(os.path.join("tools", "_verify_dist_freshness.py")),
        "budget": rd(os.path.join("tools", "_verify_big_module_budget.py")),
        "contract": rd(os.path.join("web", "backend", "tests", "test_api_contract.py")),
        # §144 W2-3③：台账解析拆到 ledger.py ⇒ 探针读源跟着搬（见 _probe_xlsx_formula_guard）
        "ledger_api": rd(os.path.join("web", "backend", "app", "api", "ledger.py")),
        # §123 轮新增探针要读的文件（读不到 ⇒ 空串 ⇒ 探针判 False ⇒ 不假绿）
        "lock_tests": rd(os.path.join("web", "backend", "tests",
                                      "test_instancelock_cleanup_paths.py")),
        "gate_cov": rd(os.path.join("tests", "test_gate_coverage.py")),
        "release": rd(os.path.join("tools", "release.py")),
        "dist_hygiene": rd(os.path.join("tools", "_verify_dist_hygiene.py")),
        "e2e_dup": rd(os.path.join("tests", "verify_dup_e2e.py")),
        "e2e_rename": rd(os.path.join("tests", "verify_rename_e2e.py")),
        "e2e_rounds": rd(os.path.join("tests", "verify_rounds_e2e.py")),
        "e2e_acceptance": rd(os.path.join("tools", "_verify_acceptance_ws_e2e.py")),
        # §124 轮（S6-12 修好后的**防回退**绑定）：行为守卫 + 主套件登记 +
        # 全仓 AST 扫描（堵住「把按名杀的代码搬个地方就假绿」的盲区）。
        "safe_watchdog_test": rd(os.path.join("tests", "test_safe_watchdog.py")),
        "suites": rd(os.path.join("tests", "run_all_tests.py")),
        "wps_kill_scan": _scan_image_name_kill(root),
        # §123 轮结算 T6 债时新增（S6-13：安装器版本取自产物而非手敲）
        "dev_py": rd(os.path.join("tools", "dev.py")),
        # §125 轮新增（S6-14：两通道结论对账守卫落地后的防回退绑定）
        "recon": rd(os.path.join("tools", "_verify_channel_reconciliation.py")),
        "guards_registry": rd(os.path.join("tools", "_guards.toml")),
        # §128 轮新增（N1/N2/N3 闭合后的防回退绑定）
        "sampling_wiring": rd(os.path.join("src", "monitor_tool", "core",
                                           "sampling_wiring.py")),
        "b_layer_test": rd(os.path.join("tests", "verify_b_layer_insert.py")),
        "column_insert_test": rd(os.path.join("tests", "test_column_insert.py")),
        "col_def_scan": _scan_fn_defs(root, _COL_FN_NAMES),
        "dead_sym_scan": _scan_fn_defs(root, _DEAD_SYMS_CLEARED),
        # §128 轮新增（N4：证据外链改指入库文档后的防回退绑定）
        "qa_link_scan": _scan_qa_evidence_links(root),
        "evidence_doc": rd(os.path.join(*_EVIDENCE_DOC_REL.split("/"))),
        "doc_index": rd(os.path.join("records", "archive-2026-12-03-doc-restructure",
                                        "README_监测数据工具.md")),
        "template_patch": (rd(os.path.join("src", "monitor_tool", "core", "template_patch.py"))
                           + "\n"
                           + rd(os.path.join("src", "monitor_tool", "core", "template_patch_ops.py"))),
        "template_recog": (rd(os.path.join("src", "monitor_tool", "core", "template_recog.py"))
                           + "\n"
                           + rd(os.path.join("src", "monitor_tool", "core", "template_macro_checks.py"))),
        # §128 轮新增（N5：脚手架收敛到 tools/_lib.py 后的防回退绑定）
        "scaffold_scan": _scan_scaffold_impls(root),
        "empty_lock_ab": _empty_lock_ab(root),
        # §128 轮新增（N6：发版流水线唯一权威表后的防回退绑定 —— **真调那份守卫**）
        "pipeline_guard": _run_pipeline_guard(root),
        # §128 轮新增（N7：索引守卫扩面后的防回退绑定 —— 同样**真调那份守卫**）
        "doc_index_guard": _run_doc_index_guard(root),
        # §129 轮新增（N15：文档链接判据持续化后的防回退绑定 —— **真调那份守卫**）
        "doc_links_guard": _run_doc_links_guard(root),
        # §129 轮新增（N14：WPS 占用探针单一真值源后的防回退绑定 —— **真加载探针跑行为判据**）
        "wps_idle_probe": _run_wps_idle_probe(root),
        "wps_idle_scan": _scan_wps_idle_form(root),
        # §129 轮新增（N13：版本指针措辞扩面后的防回退绑定 —— **真调那份守卫的对账函数**）
        "doc_meta_pointers": _run_doc_meta_pointers(root),
        # §129 轮新增（N11：引用大小写口径收紧后的防回退绑定 —— **真加载判官本体跑行为格**）
        "limit_judge_probe": _run_limit_judge_probe(root),
        "limit_case_scan": _scan_limit_case_tests(root),
        "chart_serial_probe": _run_chart_serial_probe(root),
        "n12_scan": _scan_n12_tests(root),
        # §128 轮新增（N8：两份仓根报告归档后的防回退绑定 —— 文件级事实 + 复用上面那份守卫）
        "root_reports_scan": _scan_root_reports(root),
        "src_all": "\n".join(src_all),
    }


_ROW_PIPE = re.compile(r"(?<!\\)\|")


def _logical_rows(todo_text: str) -> list[tuple[int, str]]:
    """把台账文本切成**逻辑行**：以竖线开头的物理行，加上紧随其后、**不属于下一条记录**的
    续写物理行（空行 / 以 `|` `#` `>` 开头的行都会终止一条逻辑行）。

    ⚠ 为什么按逻辑行取状态列（§131 轮 · 台账 N16 ②）：`records/TODO.md` 里存在
    **跨物理行写的表格行**（一行写到一半换行续写）。旧实现按**物理行**切 ⇒ 续写那半截
    在守卫眼里**根本不存在** ⇒ 「状态列里有没有 ✅」对这类行**结构性失明**：条目哪怕已在
    续写部分写明闭合，守卫仍只看上半截 ⇒ 台账 ⇄ 代码的双向绑定在这类行上是**假的**。
    """
    rows: list[tuple[int, str]] = []
    lines = todo_text.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        if not line.lstrip().startswith("|"):
            i += 1
            continue
        buf = [line.rstrip()]
        j = i + 1
        while j < len(lines):
            nxt = lines[j]
            if not nxt.strip() or nxt.lstrip().startswith(("|", "#", ">")):
                break
            buf.append(nxt.strip())
            j += 1
        rows.append((i + 1, " ".join(buf)))
        i = j
    return rows


def _rows_containing(todo_text: str, key: str,
                     status_col: int = 2) -> list[tuple[int, str, str]]:
    """台账里所有包含该锚点的表格行 → [(起始行号, **整条逻辑行**, 状态列)]。

    ⚠ **「已闭合」只看状态列，不看整行有没有 ✅**：
    台账的**证据列**里也会出现 ✅（表示「已验证」）⇒ 用整行判会把**仍开着**的条目
    误判成已闭合 ⇒ 守卫该红不红（**恒绿**）。本轮实测踩到过一次。

    ⚠ `status_col` 不是可有可无的装饰（§128 轮实测踩到第二次）：**不同表格的列数不同**
    —— §1.1/§1.2 那几张是「| # | 事项 | 状态 | …」（状态在第 2 列），
    而 §1.5 的 N 系列表是「| # | 事项 | 优先级 | 证据 | 状态 / 方案要点 |」
    ⇒ 状态在**第 5 列**。⇒ 每条绑定按自己那张表显式声明 `status_col`，
    默认 2 保持既有绑定的行为**不变**（改了会把已绿的历史条目翻成假红/假绿）。

    ⚠ §131 轮把取列口径从「朴素 `split("|")`」换成**转义感知**切分（`(?<!\\)|`）：
    台账正文里有**内容竖线**（数学 `|值|`、shell `` `|| true` ``、`"a" || "b"`、
    `` `--server dev|waitress` ``）⇒ 朴素切分会在这些位置**多切出格**，把 `status_col`
    指向的列**整体位移**，守卫读到的是被切碎的前一列。本轮实测：条目行里只要状态列
    **之前**出现过内容竖线，读到的就不是状态列（今天的绑定恰好都命中在状态列**内部**，
    读到的是被截断的同一段，结论才没走样）。⇒ 与 `_verify_ledger_table_structure.py`
    用**同一把尺子**，避免两个守卫对「第几列」各执一词。
    """
    out = []
    for i, row in _logical_rows(todo_text):
        if key in row:
            cells = _ROW_PIPE.split(row)
            status = cells[status_col] if len(cells) > status_col else ""
            out.append((i, row, status))
    return out


def judge(claims, ctx: dict) -> list[str]:
    """返回问题列表（空 = 一致）。**双向绑定**的判定本体。"""
    problems = []
    for c in claims:
        rows = _rows_containing(ctx.get("todo", ""), c["row_key"],
                                c.get("status_col", 2))
        if not rows:
            problems.append(
                "台账里**找不到**条目 %s（锚点 %r）⇒ 条目被删/改名 ⇒ 本守卫失配"
                % (c["id"], c["row_key"]))
            continue
        fixed = bool(c["probe"](ctx))
        for lineno, text, status in rows:
            closed = "✅" in status
            if (not closed) and fixed:
                problems.append(
                    "台账条目 %s（L%d）**已过期**：它仍开着，但代码里**已经修好了**"
                    "（%s）\n      ⇒ 请回写台账（改为已闭合并写明证据与日期）"
                    % (c["id"], lineno, c["fixed_desc"]))
            elif closed and not fixed:
                problems.append(
                    "台账条目 %s（L%d）**结论被回退**：台账已标 ✅ 已闭合，但代码里"
                    "**不再满足**该修复\n      ⇒ 修复被回退，或台账被误关 —— 两者都要查"
                    % (c["id"], lineno))
    return problems


# --------------------------------------------------------------------------- #
# 判别力自检（纯内存：合成 ctx ⇒ 四种组合都必须判对）
# --------------------------------------------------------------------------- #
def _selftest() -> int:
    problems = []
    # ⚠ 合成探针必须**依赖 ctx**（读 ctx["fixed"]）⇒ 否则造不出「代码未修」的组合
    #   （固定 True 的探针会让「已闭合 + 未修」那一格永远测不到 ⇒ 自检自身失真）。
    def probe(_ctx: dict) -> bool:
        return bool(_ctx.get("fixed"))

    claims = [{"id": "X1", "row_key": "锚点", "probe": probe,
               "fixed_desc": "合成"}]

    def ctx_with(status: str, fixed: bool) -> dict:
        # ⚠ 合成行**必须含锚点**（row_key）且 **✅ 要放在状态列（第 2 列）** ——
        #   否则 `_rows_containing` 找不到行、或把「证据列里的 ✅」当成已闭合
        #   ⇒ 自检自身失真（本轮实测踩过）。
        return {"todo": "| X1 | %s | 锚点·正文 |\n" % status, "fixed": fixed}

    # ① 仍开着 + 已修 ⇒ 判红（台账过期）
    if not judge(claims, ctx_with("**P0**", True)):
        problems.append("自检失败：仍开着 + 代码已修 ⇒ 应当判红（台账过期）")
    # ② 已闭合 + 未修 ⇒ 判红（结论被回退）
    if not judge(claims, ctx_with("✅ 已闭合", False)):
        problems.append("自检失败：已闭合 + 代码未修 ⇒ 应当判红（结论被回退）")
    # ③ 仍开着 + 未修 ⇒ 绿（真待办）
    if judge(claims, ctx_with("**P0**", False)):
        problems.append("自检失败：仍开着 + 代码未修 ⇒ 应当判绿（真待办）")
    # ④ 已闭合 + 已修 ⇒ 绿（真已闭合）
    if judge(claims, ctx_with("✅ 已闭合", True)):
        problems.append("自检失败：已闭合 + 代码已修 ⇒ 应当判绿（真已闭合）")
    # ⑤ 台账里找不到该条目 ⇒ 判红（守卫失配必须响亮，不能静默放过）
    if not judge(claims, {"todo": ""}):
        problems.append("自检失败：台账找不到条目 ⇒ 应当判红（守卫失配）")
    # ⑥【本轮实测踩到】证据列里有 ✅ 但状态列没有 ⇒ 仍算「开着」⇒ 代码已修 ⇒ **应判红**
    if not judge(claims, {"todo": "| X1 | **P0** | 锚点·正文 ✅ 已验证 |\n", "fixed": True}):
        problems.append("自检失败：证据列的 ✅ 被当成「已闭合」⇒ 守卫该红不红")
    # ⑦【§124 轮】S6-12 的**全仓扫描器**自身判别力：合成的「按映像名杀 WPS」
    #    必须被抓到，而「杀本工具自己的 exe」必须**不**被抓（否则守卫误伤合法代码）。
    import ast as _ast

    def _scan_src(src: str) -> list:
        return _find_image_kills(_ast.parse(src), "<合成>", _ALL_IMAGE_NAMES)

    bad_cases = [
        # argv 形态 · 字面量映像名（**取自生产单源**，含 wpp/wpsoffice 等）
        'subprocess.run(["taskkill", "/F", "/IM", "wps.exe"], check=False)',
        'subprocess.run(["taskkill", "/F", "/IM", "wpp.exe"], check=False)',
        'subprocess.run(["taskkill", "/F", "/IM", "wpsoffice.exe"], check=False)',
        'subprocess.run(["taskkill", "/F", "/IM", "promecefpluginhost.exe"], check=False)',
        # argv 形态 · 变量映像名（同文件被赋成 WPS 映像名）
        'for _exe in ("wps.exe", "et.exe"):\n'
        '    subprocess.run(["taskkill", "/F", "/IM", _exe], check=False)',
        # shell 形态
        'os.system("taskkill /F /IM et.exe >nul 2>&1")',
    ]
    for i, src in enumerate(bad_cases, 1):
        if not _scan_src(src):
            problems.append("自检失败：合成的按名杀 WPS 写法 #%d 没被抓到（扫描器恒绿）" % i)
    good_cases = [
        # 杀本工具自己的 exe（合法）
        'subprocess.run(["taskkill", "/F", "/IM", "监测数据自动添加工具.exe"], check=False)',
        # 按 PID 定向结束（合法）
        'subprocess.run(["taskkill", "/F", "/PID", str(pid)], check=False)',
        # 文档串里提到（AST 不看注释/文档串 ⇒ 不算违规）
        'def f():\n    """旧实现是 taskkill /F /IM wps.exe"""\n    return 1',
    ]
    for i, src in enumerate(good_cases, 1):
        if _scan_src(src):
            problems.append("自检失败：合法写法 #%d 被误报（扫描器误伤）" % i)
    # ⑧ 单源可用性：取不到生产单源 ⇒ 扫描器必须**判不出**（上层 fail-closed）
    if not wps_image_names(ROOT):
        problems.append("自检失败：取不到生产单源的 WPS 映像名清单 ⇒ 扫描器必须判不出")
    else:
        for i, src in enumerate(bad_cases, 1):
            if not _find_image_kills(_ast.parse(src), "<合成>",
                                     wps_image_names(ROOT)):
                problems.append("自检失败：按单源清单扫描时写法 #%d 漏检" % i)
    # ⑨【§128 轮】N1/N2/N3 三条新探针**自身的判别力**：合成 ctx 里
    #    「修好」必须判 True，四种「没修/被回退」形态必须各自判 False。
    COL_OK = {"col_def_scan": {"scanned": 10,
                               "defs": [["src/monitor_tool/core/column_ref.py",
                                         42, "col_letter"]]},
              "column_insert_test": "def test_col_letter_matches_legacy_on_boundaries(): ...",
              "suites": "SUITES = [..., (\"test_column_insert.py\", ...), ...]"}
    if not _probe_column_ref_single_source(COL_OK):
        problems.append("自检失败：N2 探针在「已修」合成输入上判 False（恒红）")
    for name, bad_ctx in (
        ("多出一份实现", {**COL_OK, "col_def_scan": {
            "scanned": 10,
            "defs": COL_OK["col_def_scan"]["defs"] +
                    [["src/monitor_tool/core/sampling.py", 250, "_col_letters"]]}}),
        ("黄金基线测试被删", {**COL_OK, "column_insert_test": ""}),
        ("测试没登记进主套件", {**COL_OK, "suites": "SUITES = []"}),
        ("一个文件都没扫到（扫描失效）", {**COL_OK, "col_def_scan": {"scanned": 0, "defs": []}}),
    ):
        if _probe_column_ref_single_source(bad_ctx):
            problems.append("自检失败：N2 探针在「%s」下仍判 True（恒绿）" % name)

    SW_OK = ("def first_date_run_from_row1(vals): ...\n"
             "DATE_SERIAL_MIN, DATE_SERIAL_MAX = 20000, 80000\n")
    BL_OK = ("from monitor_tool.core import sampling_wiring as sw\n"
             "_first_date_run = sw.first_date_run_from_row1\n"
             'problems.append("序列号边界开区间失效（20000/80000 本身被当成日期列）")\n')
    if not _probe_test_copies_prod_judgement({"sampling_wiring": SW_OK,
                                              "b_layer_test": BL_OK}):
        problems.append("自检失败：N1 探针在「已修」合成输入上判 False（恒红）")
    for name, bad in (
        ("套件里又抄了一份本地判据", {"sampling_wiring": SW_OK,
                                    "b_layer_test": BL_OK + "\ndef _is_date_value(v): return True\n"}),
        ("生产单源函数被删", {"sampling_wiring": "", "b_layer_test": BL_OK}),
        ("没 import 单源", {"sampling_wiring": SW_OK,
                          "b_layer_test": "x = 1\n"}),
        ("开区间边界探针被删", {"sampling_wiring": SW_OK,
                            "b_layer_test": BL_OK.replace("序列号边界开区间失效", "别的话")}),
    ):
        if _probe_test_copies_prod_judgement(bad):
            problems.append("自检失败：N1 探针在「%s」下仍判 True（恒绿）" % name)

    if not _probe_zero_ref_symbols_cleared({"dead_sym_scan": {"scanned": 10, "defs": []}}):
        problems.append("自检失败：N3 探针在「已清空」合成输入上判 False（恒红）")
    for name, bad in (
        ("符号长回来", {"dead_sym_scan": {"scanned": 10,
                                   "defs": [["src/monitor_tool/core/sampling.py",
                                             788, "known_shape_ids"]]}}),
        ("级联件长回来", {"dead_sym_scan": {"scanned": 10,
                                   "defs": [["src/monitor_tool/core/macro_columns.py",
                                             59, "cur_columns"]]}}),
        # 「搬个地方就算修好」必须被抓（§124 轮同款假绿）
        ("死码被搬到别的文件", {"dead_sym_scan": {"scanned": 10,
                                    "defs": [["web/backend/app/api/tasks.py",
                                              90, "make_progress_logger"]]}}),
        # 通用名的就地绑定：在**原来那个文件**里长回来 ⇒ 判红
        ("`_plan` 长回 chart_rows", {"dead_sym_scan": {"scanned": 10,
                                    "defs": [["src/monitor_tool/core/chart_rows.py",
                                              135, "_plan"]]}}),
        ("扫描失效（没扫到任何文件）", {"dead_sym_scan": {"scanned": 0, "defs": []}}),
    ):
        if _probe_zero_ref_symbols_cleared(bad):
            problems.append("自检失败：N3 探针在「%s」下仍判 True（恒绿）" % name)
    # ⚠ 反向：通用名在**别处**的同名无关助手必须**不误伤**（否则本绑定一上线就恒红）
    if not _probe_zero_ref_symbols_cleared({"dead_sym_scan": {
            "scanned": 10,
            "defs": [["tests/test_sampling_plan.py", 116, "_plan"],
                     ["tests/verify_rerun_period.py", 82, "_date_cols"]]}}):
        problems.append("自检失败：N3 探针把别处同名**无关**的本地助手误判成「死码长回来」")

    # ⑩ `_scan_fn_defs` 自身：真仓里 `col_letter` 的定义必须**只**命中单源
    _real = _scan_fn_defs(ROOT, _COL_FN_NAMES)
    if not _real["scanned"]:
        problems.append("自检失败：`_scan_fn_defs` 在本仓一个 .py 都没解析成功 ⇒ 探针失效")
    _hit_files = sorted({d[0] for d in _real["defs"]})
    if _hit_files and _hit_files != ["src/monitor_tool/core/column_ref.py"]:
        problems.append("自检失败：本仓列字母定义命中了单源之外的文件 %s" % _hit_files)

    # ⑪【§128 轮】`status_col` 自身的判别力：§1.5 那张 5 列表的状态在**第 5 列**。
    #    不声明 ⇒ 已闭合被读成"仍开着" ⇒ 台账回写完守卫反而判红（本轮实测踩过）。
    five_col_closed = "| N9 | 事项·正文 | P2 | 证据 ✅ 已验证 | ✅ §128 已闭合 |\n"
    five_col_open = "| N9 | 事项·正文 | P2 | 证据 ✅ 已验证 | ⏳ 未开始 |\n"
    claims5 = [{"id": "N9", "row_key": "事项·正文", "status_col": 5,
                "probe": probe, "fixed_desc": "合成"}]
    if judge(claims5, {"todo": five_col_closed, "fixed": True}):
        problems.append("自检失败：5 列表的第 5 列 ✅ 没被当成「已闭合」（status_col 失效）")
    if not judge(claims5, {"todo": five_col_open, "fixed": True}):
        problems.append("自检失败：5 列表里「仍开着」+ 代码已修 应当判红（台账过期）")
    # 默认口径**不许变**：同一行按第 2 列（事项列，无 ✅）读 ⇒ 判「仍开着」+已修 ⇒
    # 必须判红。这一条证明"不声明 status_col"的老绑定行为没有被改动。
    if not judge([{"id": "N9", "row_key": "事项·正文", "probe": probe,
                   "fixed_desc": "合成"}], {"todo": five_col_closed, "fixed": True}):
        problems.append("自检失败：不声明 status_col 时没有按第 2 列读（默认口径被改动）")

    # ⑫【§128 轮】N4 探针自身的判别力 + **扫描正则不是恒不匹配**。
    #    外链形态刻意拆成两段写（防守卫扫到自己）⇒ 一旦拆错就永远扫不到 ⇒
    #    「命中归零」变成假绿 ⇒ 所以先用一条合成外链证明正则真的会咬。
    if not _QA_LINK_RE.search("详见 .workbuddy/qa2/全功能测试报告_2026-10-14_复测.md §2"):
        problems.append("自检失败：N4 外链正则对合成外链不匹配（扫描恒 0 命中 = 假绿）")
    QA_OK = {"qa_link_scan": {"scanned": 10, "hits": [], "unreadable": 0},
             "evidence_doc": "取证结论入库：三段式 B 段 + 证据边界",
             "doc_index": "| [%s](reports/%s) |" % (_EVIDENCE_DOC_NAME,
                                                    _EVIDENCE_DOC_NAME),
             "template_patch": "依据：三段式真机验证的 **B 段**",
             "template_recog": "先在真机**枚举 137 个函数签名**"}
    if not _probe_no_external_evidence_links(QA_OK):
        problems.append("自检失败：N4 探针在「已修」合成输入上判 False（恒红）")
    for name, bad in (
        ("代码里还留着外链", {**QA_OK, "qa_link_scan": {
            "scanned": 10,
            "hits": [["src/monitor_tool/core/template_patch.py", 633,
                      "详见 .workbuddy/qa2/…"]], "unreadable": 0}}),
        ("入库文档被删（依据无处可查）", {**QA_OK, "evidence_doc": ""}),
        ("入库文档是空壳（决定性证据没搬进来）",
         {**QA_OK, "evidence_doc": "本文说明结论来自 QA 工作目录，详见原始报告。"}),
        ("入库文档没登记进索引", {**QA_OK, "doc_index": ""}),
        # ⚠ 最该防的一条：把 docstring 里的依据**一起删掉**也能让外链命中归零
        ("删引用冒充修好（摘要被抹）", {**QA_OK, "template_patch": "只读校验模板宏完整性"}),
        ("零参判据的枚举事实被抹", {**QA_OK, "template_recog": ""}),
        ("扫描失效（一个文件都没扫）", {**QA_OK, "qa_link_scan": {
            "scanned": 0, "hits": [], "unreadable": 0}}),
    ):
        if _probe_no_external_evidence_links(bad):
            problems.append("自检失败：N4 探针在「%s」下仍判 True（恒绿）" % name)
    # 反向：本仓真值必须**读得到**那两条摘要（读不到就是路径/措辞漂了 ⇒ 绑定会恒红）
    _real_ctx = _read_ctx(ROOT)
    for _k in ("template_patch", "template_recog", "evidence_doc", "doc_index"):
        if not _real_ctx.get(_k):
            problems.append("自检失败：N4 绑定读不到 %s ⇒ 本绑定会恒红"
                            "（那是「读不到」，不是「已修」）" % _k)
    if _real_ctx.get("qa_link_scan", {}).get("unreadable"):
        problems.append("自检失败：N4 扫描有 %d 个文件读不到 ⇒ 判定不完整"
                        % _real_ctx["qa_link_scan"]["unreadable"])

    # ⑬【§128 轮】N5：先证明**扫描器本身会咬**（合成仓：粘回一份逐字相同的脚手架），
    #    再证明**探针的六种坏形态都判 False**，最后证明本仓真值判 True。
    import shutil as _sh
    import tempfile as _tf

    _LIB_SRC = '''import os
PASS = FAIL = SKIP = 0


def ok(msg):
    global PASS
    PASS += 1
    print("  PASS  %s" % msg)


def bad(msg, detail=""):
    global FAIL
    FAIL += 1
    print("  FAIL  %s  -> %s" % (msg, detail))


def skip(msg):
    global SKIP
    SKIP += 1
    print("  SKIP  %s" % msg)


def read_text(path, required=True):
    if not os.path.isfile(path):
        if required:
            raise FileNotFoundError(path)
        return ""
    with open(path, encoding="utf-8", errors="replace") as fh:
        return fh.read()


def read_rel(root, rel, required=False):
    return read_text(os.path.join(root, rel.replace("/", os.sep)), required=required)


def counts():
    return PASS, FAIL, SKIP


def rc():
    return 1 if FAIL else 0


def reset():
    global PASS, FAIL, SKIP
    PASS = FAIL = SKIP = 0


def quiet(fn):
    return counts(), counts()
'''
    _tmp = _tf.mkdtemp(prefix="ledger_n5_")
    try:
        os.makedirs(os.path.join(_tmp, "tools"))
        with open(os.path.join(_tmp, "tools", "_lib.py"), "w",
                  encoding="utf-8", newline="\n") as fh:
            fh.write(_LIB_SRC)
        # 形态 A：把 ok/bad **逐字粘回**，并自己 open() ⇒ 三种违规都必须被抓到
        with open(os.path.join(_tmp, "tools", "_guard_a.py"), "w",
                  encoding="utf-8", newline="\n") as fh:
            fh.write('''import os


def ok(msg):
    global PASS
    PASS += 1
    print("  PASS  %s" % msg)


def bad(msg, detail=""):
    global FAIL
    FAIL += 1
    print("  FAIL  %s  -> %s" % (msg, detail))


def _read(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()
''')
        got = _scan_scaffold_impls(_tmp)
        if not got["dups"]:
            problems.append("自检失败：N5 扫描器对**逐字粘回**的 ok/bad 不判违规（恒绿）")
        if not got["read_impls"]:
            problems.append("自检失败：N5 扫描器对**自己 open() 的 `_read`** 不判违规")
        if len(got["name_hits"]) < 2:
            problems.append("自检失败：N5 的 ok/bad 名字宽锚没咬到合成件")
        if got["consumers"]:
            problems.append("自检失败：合成仓里没人 import _lib，consumers 却非零")
        # 形态 B：只转发不复制 ⇒ 扫描必须**干净**（防"上线即恒红"）
        with open(os.path.join(_tmp, "tools", "_guard_a.py"), "w",
                  encoding="utf-8", newline="\n") as fh:
            fh.write("import _lib\n\nok = _lib.ok\nbad = _lib.bad\n"
                     "_read = _lib.read_rel\n")
        clean = _scan_scaffold_impls(_tmp)
        if clean["dups"] or clean["name_hits"] or clean["read_impls"]:
            problems.append("自检失败：N5 扫描器把**纯转发**误伤成第二份实现 %s" % clean)
        if clean["consumers"] != 1:
            problems.append("自检失败：N5 的 import _lib 计数失效（合成转发未计到）")
        # 单源自己缺失 ⇒ 必须记违规（基准没了不能读成"零复制"）
        os.remove(os.path.join(_tmp, "tools", "_lib.py"))
        if not _scan_scaffold_impls(_tmp)["dups"]:
            problems.append("自检失败：`tools/_lib.py` 不在场时 N5 扫描未记违规（fail-open）")
    finally:
        _sh.rmtree(_tmp, ignore_errors=True)

    AB_OK = {"empty": ["requirements.lock 为空或不存在 ⇒ 判据①②全部失效"], "full": []}
    SCAFFOLD_OK = {
        "scaffold_scan": {"dups": [], "name_hits": [], "read_impls": [],
                          "consumers": 11, "scanned": 300, "unreadable": 0,
                          "lib_api": list(_LIB_API)},
        "empty_lock_ab": dict(AB_OK),
    }
    if not _probe_guard_scaffold_single_source(SCAFFOLD_OK):
        problems.append("自检失败：N5 探针在「已修」合成输入上判 False（恒红）")
    for name, bad in (
        ("粘回了一份逐字相同的脚手架", {"scaffold_scan": {
            **SCAFFOLD_OK["scaffold_scan"],
            "dups": [["tools/_x.py", 3, "ok"]]}, "empty_lock_ab": AB_OK}),
        ("改名再粘（ok/bad 名字宽锚）", {"scaffold_scan": {
            **SCAFFOLD_OK["scaffold_scan"],
            "name_hits": [["tools/_x.py", 3, "bad"]]}, "empty_lock_ab": AB_OK}),
        ("`_read` 又自己开文件", {"scaffold_scan": {
            **SCAFFOLD_OK["scaffold_scan"],
            "read_impls": [["tools/_x.py", 9, "_read 自己 open()"]]},
            "empty_lock_ab": AB_OK}),
        ("有文件解析不了（判定不完整）", {"scaffold_scan": {
            **SCAFFOLD_OK["scaffold_scan"], "unreadable": 2}, "empty_lock_ab": AB_OK}),
        ("扫描面为空", {"scaffold_scan": {
            **SCAFFOLD_OK["scaffold_scan"], "scanned": 0}, "empty_lock_ab": AB_OK}),
        ("单源被删 API（把 _lib 架空）", {"scaffold_scan": {
            **SCAFFOLD_OK["scaffold_scan"], "lib_api": ["ok", "bad"]},
            "empty_lock_ab": AB_OK}),
        ("消费点退回各自一份", {"scaffold_scan": {
            **SCAFFOLD_OK["scaffold_scan"], "consumers": 2}, "empty_lock_ab": AB_OK}),
        # ⚠ 最该防的一条：兜底被抹 ⇒ 空锁不再判红；以及"守卫本来就恒红"这种伪兜底
        ("空锁兜底被抹（假绿回来了）", {**SCAFFOLD_OK,
                                        "empty_lock_ab": {"empty": [], "full": []}}),
        ("恒红冒充兜底（满锁也报 lock）", {**SCAFFOLD_OK,
                                          "empty_lock_ab": {"empty": ["lock x"],
                                                             "full": ["lock x"]}}),
        ("A/B 跑不起来（环境缺失不是通过）", {**SCAFFOLD_OK,
                                              "empty_lock_ab": {"err": "ImportError"}}),
    ):
        if _probe_guard_scaffold_single_source(bad):
            problems.append("自检失败：N5 探针在「%s」下仍判 True（恒绿）" % name)
    # 反向：本仓真值必须判 True（False ⇒ 绑定会恒红，那是"读不到"不是"没修好"）
    if not _probe_guard_scaffold_single_source(_real_ctx):
        problems.append("自检失败：N5 探针对本仓真值判 False ⇒ 本绑定会恒红"
                        "（scan=%s ab_err=%s）"
                        % ({k: v for k, v in
                           _real_ctx.get("scaffold_scan", {}).items()
                           if k in ("scanned", "consumers", "unreadable")},
                           _real_ctx.get("empty_lock_ab", {}).get("err")))

    # ⑭【§128 轮】N6 探针：先证明「已修」合成输入判绿，再证明七种"半修/被回退"形态判红，
    #    最后证明本仓真值判绿（真值判红 ⇒ 绑定恒红，那是"读不到"而不是"没修好"）。
    PIPE_OK = {
        "pipeline_guard": {"problems": [], "n_docs": 2, "min_distinct": 5,
                           "order": "①②③④⑤⑥⑨⑦⑧"},
        "guards_registry": 'id = "_verify_release_pipeline_single_source"\n',
        "ci": "tools/_verify_release_pipeline_single_source.py --selftest\n",
    }
    if not _probe_release_pipeline_single_source(PIPE_OK):
        problems.append("自检失败：N6 探针在「已修」合成输入上判 False（恒红）")
    for name, bad in (
        ("速查行又抄回九步（守卫真跑判红）", {**PIPE_OK, "pipeline_guard": {
            **PIPE_OK["pipeline_guard"], "problems": ["docs/项目总览.md 复述了流水线"]}}),
        ("守卫本体被删（拿不到结论）", {**PIPE_OK,
                                       "pipeline_guard": {"err": "本体不在场"}}),
        ("扫描面被改成空集（架空守卫）", {**PIPE_OK, "pipeline_guard": {
            **PIPE_OK["pipeline_guard"], "n_docs": 0}}),
        ("阈值被放松到 10（复述放行）", {**PIPE_OK, "pipeline_guard": {
            **PIPE_OK["pipeline_guard"], "min_distinct": 10}}),
        # ⚠ 最隐蔽的一条：权威表**解析不出九行**时，"零发现"是恒不匹配造成的假绿
        ("权威表解析器不咬（order 只剩八步）", {**PIPE_OK, "pipeline_guard": {
            **PIPE_OK["pipeline_guard"], "order": "①②③④⑤⑥⑦⑧"}}),
        ("注册表没登记（CI 侧没有消费者）", {k: v for k, v in PIPE_OK.items()
                                             if k != "guards_registry"}),
        ("ci.yml 没接线（只在本地跑）", {k: v for k, v in PIPE_OK.items() if k != "ci"}),
    ):
        if _probe_release_pipeline_single_source(bad):
            problems.append("自检失败：N6 探针在「%s」下仍判 True（恒绿）" % name)
    if not _probe_release_pipeline_single_source(_real_ctx):
        problems.append("自检失败：N6 探针对本仓真值判 False ⇒ 本绑定会恒红（%s）"
                        % (_real_ctx.get("pipeline_guard") or "无该键"))

    # ⑮ N7 探针：先证明「已修」合成输入判绿，再证明十一种"缩面 / 掏空 / 漏登记 /
    #    恒不匹配"形态判红，最后证明本仓真值判绿。
    #    ★ 2026-12-03：判据面随文档重构重建（`docs/` 逐份 + `records/` 目录级 + §8 份数对账）
    IDX_OK = {
        "doc_index_guard": {
            "problems": [],
            "documents": ["DOC%d.md" % k for k in range(9)],
            "missing_docs": [],
            "records_top": ["TODO.md", "开发日志.md", "开发日志_卷1.md", "releases/",
                            "reports/", "archive/", "memory/",
                            "archive-2026-12-03-doc-restructure/"],
            "records_registered": {"TODO.md", "开发日志.md", "开发日志_卷1.md",
                                   "releases/", "reports/", "archive/",
                                   "memory/会话日志/",
                                   "archive-2026-12-03-doc-restructure/"},
            "section8_rows": 5, "n_release": 157, "n_release_rows": 157,
            "missing_versions": [],
        },
        "guards_registry": 'id = "_verify_doc_index"\n',
        "ci": "tools/_verify_doc_index.py --selftest\n",
    }
    if not _probe_doc_index_expanded(IDX_OK):
        problems.append("自检失败：N7 探针在「已修」合成输入上判 False（恒红）")
    _IDX_FACTS = IDX_OK["doc_index_guard"]
    for name, bad in (
        ("守卫真跑判红（仍有未登记 / 份数不符）", {**IDX_OK, "doc_index_guard": {
            **_IDX_FACTS, "problems": ["docs/ARCHITECTURE.md 未登记"]}}),
        ("守卫本体被删（拿不到结论）", {**IDX_OK,
                                      "doc_index_guard": {"err": "本体不在场"}}),
        # 把 `docs/` 扫描面裁到只剩一两份 ⇒ 未登记自然为空（"零发现"是没人被检查）
        ("docs/ 扫描面被裁窄（只剩 4 份）", {**IDX_OK, "doc_index_guard": {
            **_IDX_FACTS, "documents": ["A.md", "B.md", "C.md", "D.md"]}}),
        ("索引漏登记一份（未登记清单非空）", {**IDX_OK, "doc_index_guard": {
            **_IDX_FACTS, "missing_docs": ["DOC1.md"]}}),
        ("records/ 顶层被裁窄（只剩 3 条）", {**IDX_OK, "doc_index_guard": {
            **_IDX_FACTS, "records_top": ["TODO.md", "releases/", "reports/"]}}),
        # 只登记目录、不登记 30 份开发日志分卷 ⇒ 覆盖不全
        ("顶层有条目没被 §1 覆盖（分卷漏登记）", {**IDX_OK, "doc_index_guard": {
            **_IDX_FACTS,
            "records_registered": {r for r in _IDX_FACTS["records_registered"]
                                   if r != "开发日志_卷1.md"}}}),
        # §8 份数对账命中 0 行 ⇒ 判据被架空（删 §8 或改表格形态都会落到这里）
        ("§8 份数对账一处都没命中（恒不匹配假绿）", {**IDX_OK, "doc_index_guard": {
            **_IDX_FACTS, "section8_rows": 0}}),
        ("发布说明扫描面掉到下限以下", {**IDX_OK, "doc_index_guard": {
            **_IDX_FACTS, "n_release": 12}}),
        ("子索引表行被掏空（未覆盖因无对照对象而为空）", {**IDX_OK, "doc_index_guard": {
            **_IDX_FACTS, "n_release_rows": 0}}),
        ("仍有发布说明没表行（未覆盖清单非空）", {**IDX_OK, "doc_index_guard": {
            **_IDX_FACTS, "missing_versions": ["2026.10.24.0521"]}}),
        ("注册表没登记（CI 侧没有消费者）", {k: v for k, v in IDX_OK.items()
                                             if k != "guards_registry"}),
        ("ci.yml 没接线（只在本地跑）", {k: v for k, v in IDX_OK.items() if k != "ci"}),
        ("analyze() 是旧返回形态（新键全缺 ⇒ 不许静默判绿）", {**IDX_OK, "doc_index_guard": {
            "problems": []}}),
    ):
        if _probe_doc_index_expanded(bad):
            problems.append("自检失败：N7 探针在「%s」下仍判 True（恒绿）" % name)
    if not _probe_doc_index_expanded(_real_ctx):
        problems.append("自检失败：N7 探针对本仓真值判 False ⇒ 本绑定会恒红（%s）"
                        % (_real_ctx.get("doc_index_guard") or "无该键"))

    # ⑯ N8：两份仓根报告归档后的防回退绑定 —— 先证明「已修」合成输入判绿，
    #    再证明十一种"没搬 / 空壳冒充 / 目录级登记被掏空 / 口径没进决策段"形态判红，
    #    最后单独证明 `_adr5_21_block` **只认 §2.1 决策段**（写在 §1 背景里不算数）。
    #    ★ 2026-12-03：`records/reports/` 改为**目录级**登记（逐份登记已随重构取消）。
    _N8_BOTH = {"reports/" + n for n in _N8_BASENAMES}
    N8_SCAN = {"at_root": [], "adr5_root_scope": True,
               "body_bytes": dict(zip(_N8_BASENAMES, (136_332, 34_171)))}
    N8_OK = {
        "doc_index_guard": {"problems": [],
                            "records_registered": {"TODO.md", "开发日志.md", "releases/",
                                                   "reports/", "archive/",
                                                   "memory/会话日志/"}},
        "root_reports_scan": N8_SCAN,
    }
    if not _probe_root_reports_archived(N8_OK):
        problems.append("自检失败：N8 探针在「已修」合成输入上判 False（恒红）")
    _N8_G = N8_OK["doc_index_guard"]
    for name, bad in (
        ("索引守卫真跑判红（搬家留了断链 / 份数没跟着改）", {
            **N8_OK, "doc_index_guard": {**_N8_G, "problems": ["断链：x"]}}),
        ("守卫本体不在场（拿不到登记面）", {
            **N8_OK, "doc_index_guard": {"err": "本体不在场"}}),
        ("两份仍留在仓库根（根本没搬）", {
            **N8_OK, "root_reports_scan": {**N8_SCAN, "at_root": list(_N8_BASENAMES)}}),
        ("只搬走一份（另一份还在仓根）", {
            **N8_OK, "root_reports_scan": {**N8_SCAN, "at_root": [_N8_BASENAMES[1]]}}),
        # 新结构：reports 是目录级登记 ⇒ 「那一行被删」就等于这个子树没人管
        ("§1 里的 `reports/` 行被删（目录级登记没了）", {
            **N8_OK, "doc_index_guard": {
                **_N8_G, "records_registered": _N8_G["records_registered"] - {"reports/"}}}),
        ("§1 被掏空到只剩 reports/（假绿通道）", {
            **N8_OK, "doc_index_guard": {**_N8_G, "records_registered": {"reports/"}}}),
        ("落到 records/reports 的是空壳（删掉冒充归档）", {
            **N8_OK, "root_reports_scan": {
                **N8_SCAN, "body_bytes": dict(zip(_N8_BASENAMES, (0, 0)))}}),
        ("正文被截成占位桩（低于长度下限）", {
            **N8_OK, "root_reports_scan": {
                **N8_SCAN, "body_bytes": dict(zip(_N8_BASENAMES, (136_332, 800)))}}),
        ("ADR-5 口径没写进 §2.1 决策段（下一个人照 ADR 仍会漏仓根）", {
            **N8_OK, "root_reports_scan": {**N8_SCAN, "adr5_root_scope": False}}),
        ("ctx 缺 root_reports_scan（读盘失败不许当已修）", {
            k: v for k, v in N8_OK.items() if k != "root_reports_scan"}),
        ("守卫返回里没有 records_registered 键（旧形态 ⇒ 不许静默判绿）", {
            **N8_OK, "doc_index_guard": {k: v for k, v in _N8_G.items()
                                         if k != "records_registered"}}),
    ):
        if _probe_root_reports_archived(bad):
            problems.append("自检失败：N8 探针在「%s」下仍判 True（恒绿）" % name)
    # ADR-5 提取器**只认决策段**：同样两句文件名写在 §1 背景里 ⇒ §2.1 段仍不含它们
    _ADR5_BAD = ("# ADR-5\n\n## 1. 背景\n\n两份已取代的审查报告长期占据仓库根"
                 "（`优化路线图_20261019.md` / `项目全面评审报告_20261019.md`）。\n\n"
                 "### 2.1 目录按功能模块分层\n\n1. WPS 子系统成包。\n"
                 "2. 打包配置由仓库根移入 `packaging/`。\n\n### 2.2 版本号单一源\n\n略。\n")
    _blk = _adr5_21_block(_ADR5_BAD)
    if "仓库根" not in _blk or any(n in _blk for n in _N8_BASENAMES):
        problems.append("自检失败：`_adr5_21_block` 没有只截 §2.1（背景段的文件名漏进来了）")
    if _adr5_21_block("### 2.2 别的\n\n正文\n") or _adr5_21_block("完全没有标题"):
        problems.append("自检失败：`_adr5_21_block` 在缺 §2.1 标题时不返回空串（判据会误用全文）")
    _ADR5_GOOD = _ADR5_BAD.replace(
        "2. 打包配置由仓库根移入 `packaging/`。\n",
        "2. 打包配置由仓库根移入 `packaging/`。\n"
        "3. 口径的作用域是「仓库根」：`优化路线图_20261019.md` / "
        "`项目全面评审报告_20261019.md` 已迁入 `records/reports/`。\n")
    _blk2 = _adr5_21_block(_ADR5_GOOD)
    if "仓库根" not in _blk2 or not all(n in _blk2 for n in _N8_BASENAMES):
        problems.append("自检失败：`_adr5_21_block` 对合规的 §2.1 口径判不出（恒红）")
    if not _probe_root_reports_archived(_real_ctx):
        problems.append("自检失败：N8 探针对本仓真值判 False ⇒ 本绑定会恒红（%s / %s）"
                        % (_real_ctx.get("root_reports_scan") or "无该键",
                           _real_ctx.get("doc_index_guard", {}).get("err", "ok")))

    # ⑰ N10：发布说明登记判据的防回退绑定 —— 先证明「已修」合成输入判绿，
    #    再证明十二种「回退成严格四段 / 拿盲区当豁免 / 掏空子索引 / 探针不咬」形态判红。
    #    ★ 2026-12-03：表体从旧索引 §三 改为 `records/releases/INDEX.md`（判据口径不变）。
    _R10_FORMS = {"plain": True, "suffix": True, "blind": True}
    _R10_G = {"problems": [], "n_release": 157, "release_unparsed": [],
              "missing_versions": [], "n_release_rows": 157, "forms": dict(_R10_FORMS)}
    R10_OK = {"doc_index_guard": _R10_G}
    if not _probe_release_registration(R10_OK):
        problems.append("自检失败：N10 探针在「已修」合成输入上判 False（恒红）")
    for name, bad in (
        ("仍有发布说明在子索引没有覆盖它自己的表行（逐份覆盖没做到底）", {
            **R10_OK, "doc_index_guard": {
                **_R10_G, "missing_versions": ["2026.10.24.0521"]}}),
        ("盲区清单非空（带后缀/怪名字形态仍在被静默跳过）", {
            **R10_OK, "doc_index_guard": {
                **_R10_G, "release_unparsed": ["发布说明_草稿形态.md"]}}),
        ("后缀形态取不出版本号（正则回退成只认严格四段）", {
            **R10_OK, "doc_index_guard": {
                **_R10_G, "forms": {**_R10_FORMS, "suffix": False}}}),
        ("无后缀基础形态也被弄坏（放宽把原形态改挂了）", {
            **R10_OK, "doc_index_guard": {
                **_R10_G, "forms": {**_R10_FORMS, "plain": False}}}),
        ("盲区名没落进盲区清单（「匹配不上就当豁免」这条通道没堵）", {
            **R10_OK, "doc_index_guard": {
                **_R10_G, "forms": {**_R10_FORMS, "blind": False}}}),
        ("行为探针自身抛异常（拿不到结论不是通过）", {
            **R10_OK, "doc_index_guard": {**_R10_G, "forms": {"err": "OSError: x"}}}),
        ("扫描份数掉到下限以下（缩扫描面 ⇒ 未覆盖自然为空）", {
            **R10_OK, "doc_index_guard": {**_R10_G, "n_release": 47}}),
        ("子索引表行被掏空（「未覆盖」因无对照对象而为空）", {
            **R10_OK, "doc_index_guard": {**_R10_G, "n_release_rows": 0}}),
        ("守卫真跑判红（搬家留了断链 / 份数没跟着改）", {
            **R10_OK, "doc_index_guard": {**_R10_G, "problems": ["断链：x"]}}),
        ("守卫本体不在场（拿不到 release 事实）", {
            **R10_OK, "doc_index_guard": {"err": "本体不在场"}}),
        ("analyze() 是旧返回形态（四个 release 键全缺 ⇒ 不许静默判绿）", {
            **R10_OK, "doc_index_guard": {k: v for k, v in _R10_G.items()
                                          if k not in ("n_release", "release_unparsed",
                                                       "missing_versions",
                                                       "n_release_rows", "forms")}}),
        ("ctx 缺 doc_index_guard（真调失败 ⇒ 不许按「已修」记账）", {
            k: v for k, v in R10_OK.items() if k != "doc_index_guard"}),
    ):
        if _probe_release_registration(bad):
            problems.append("自检失败：N10 探针在「%s」下仍判 True（恒绿）" % name)
    if not _probe_release_registration(_real_ctx):
        problems.append("自检失败：N10 探针对本仓真值判 False ⇒ 本绑定会恒红（%s）"
                        % (_real_ctx.get("doc_index_guard") or "无该键"))

    # ⑱【§129 轮 路线 1.5】N15：文档链接判据持续化后的防回退绑定 —— 先证明「已修」合成
    #    输入判绿，再证明十四种"最省事的不修法"各自判红。⚠ 这里**刻意不用**真仓数字：
    #    下限的意义是"真仓数字一旦掉下去就说明扫描面被改坏"，合成输入只证明探针**会咬**。
    _N15_FORMS = {"fenced": True, "prose": True, "count": True, "pairing": True}
    _N15_G = {"problems": [], "n_docs": 269, "n_links": 441, "n_anchor": 14,
              "n_exempt": 0, "n_skipped_src": 1, "forms": dict(_N15_FORMS)}
    N15_OK = {"doc_links_guard": _N15_G,
              "guards_registry": 'id = "_verify_doc_links"',
              "ci": "tools/_verify_doc_links.py --selftest"}
    if not _probe_doc_links_guard(N15_OK):
        problems.append("自检失败：N15 探针在「已修」合成输入上判 False（恒红）")
    for name, bad in (
        ("守卫真跑判红（确有断链 / 占位 / 锚点失配）", {
            **N15_OK, "doc_links_guard": {**_N15_G, "problems": ["断链：x"]}}),
        ("扫描面掉到下限以下（裁 git 口径 / 裁扫描集 ⇒ 零发现是没人被检查）", {
            **N15_OK, "doc_links_guard": {**_N15_G, "n_docs": 12}}),
        ("链接数掉到下限以下（抽取正则被改坏 ⇒ 什么都没抽到）", {
            **N15_OK, "doc_links_guard": {**_N15_G, "n_links": 3}}),
        ("锚点命中归零（把 `#` 塞回外链前缀 ⇒ 判据被架空）", {
            **N15_OK, "doc_links_guard": {**_N15_G, "n_anchor": 0}}),
        ("开始动用豁免（台账写的是「全仓 0 断链」⇒ 账实不符）", {
            **N15_OK, "doc_links_guard": {**_N15_G, "n_exempt": 1}}),
        ("剥离过头：正文里的坏链接也不判红（prose 格假）", {
            **N15_OK, "doc_links_guard": {**_N15_G,
                                          "forms": {**_N15_FORMS, "prose": False}}}),
        ("剥离失效：代码区里的示例被当成真链接（fenced 格假）", {
            **N15_OK, "doc_links_guard": {**_N15_G,
                                          "forms": {**_N15_FORMS, "fenced": False}}}),
        ("漏抽不报：闸 B 对账失效（count 格假）", {
            **N15_OK, "doc_links_guard": {**_N15_G,
                                          "forms": {**_N15_FORMS, "count": False}}}),
        ("配对错位：孤儿 ``` 把行内码示例打成链接 / 把正文链接吞掉（pairing 格假）", {
            **N15_OK, "doc_links_guard": {**_N15_G,
                                          "forms": {**_N15_FORMS, "pairing": False}}}),
        ("行为探针自身抛异常（拿不到结论不是通过）", {
            **N15_OK, "doc_links_guard": {**_N15_G, "forms": {"err": "OSError: x"}}}),
        ("注册表没登记（派生清单少一项）", {
            **N15_OK, "guards_registry": "id = \"_verify_doc_index\""}),
        ("ci.yml 没有 --selftest 执行行（只本机手跑 ⇒ 迟早漂）", {
            **N15_OK, "ci": "tools/_verify_doc_links.py"}),
        ("守卫本体不在场（真调失败）", {
            **N15_OK, "doc_links_guard": {"err": "本体不在场"}}),
        ("ctx 缺 doc_links_guard（真调没发生 ⇒ 不许按「已修」记账）", {
            k: v for k, v in N15_OK.items() if k != "doc_links_guard"}),
    ):
        if _probe_doc_links_guard(bad):
            problems.append("自检失败：N15 探针在「%s」下仍判 True（恒绿）" % name)
    if not _probe_doc_links_guard(_real_ctx):
        problems.append("自检失败：N15 探针对本仓真值判 False ⇒ 本绑定会恒红（%s）"
                        % (_real_ctx.get("doc_links_guard") or "无该键"))
    else:
        _n15 = _real_ctx.get("doc_links_guard") or {}
        print("  N15 绑定实跑：真调守卫扫 %d 份 / %d 条链接 / %d 条锚点命中，零发现 ✓"
              % (_n15.get("n_docs", -1), _n15.get("n_links", -1), _n15.get("n_anchor", -1)))

    # ⑲【§129 轮 N14】WPS 占用探针绑定：先证明「已修」合成输入判绿，再证明十四种
    #   "最省事的不修法"各自判红，最后对**本仓真值**判绿（否则本绑定一上线就恒红）。
    _N14_PR = {"value": True, "footprint": True, "fail_closed": True,
               "selftest": True, "footprint_loaded": [], "selftest_rc": 0}
    _N14_IMPS_TOP = {"argparse", "os", "sys", "subprocess", "json",
                     "monitor_tool", "monitor_tool.wps", _N14_SOURCE_IMPORT}
    _N14_IMPS_ALL = set(_N14_IMPS_TOP)
    _N14_SCAN = {"probe_imports_top": set(_N14_IMPS_TOP),
                 "probe_imports_all": set(_N14_IMPS_ALL),
                 "bare_decide": [], "probe_tests": _N14_MIN_PROBE_TESTS,
                 "unreadable": 0}
    N14_OK = {"wps_idle_probe": dict(_N14_PR), "wps_idle_scan": dict(_N14_SCAN),
              "suites": "SUITES = [..., (\"test_wps_registry.py\", ...), ...]",
              "guards_registry": 'id = "_verify_wps_idle"',
              "ci": "tools/_verify_wps_idle.py"}
    if not _probe_wps_idle_single_source(N14_OK):
        problems.append("自检失败：N14 探针在「已修」合成输入上判 False（恒红）")
    for name, bad in (
        ("accessor 改回属性导入 ⇒ 清单取空（value 格假）", {
            **N14_OK, "wps_idle_probe": {**_N14_PR, "value": False}}),
        ("兜底链加回来 ⇒ 导入足迹里出现 wps_automation（footprint 格假）", {
            **N14_OK, "wps_idle_probe": {**_N14_PR, "footprint": False}}),
        ("fail-closed 被抹 ⇒ 空清单仍判「空闲」（fail_closed 格假）", {
            **N14_OK, "wps_idle_probe": {**_N14_PR, "fail_closed": False}}),
        ("守卫自检通道被改坏（selftest 格假）", {
            **N14_OK, "wps_idle_probe": {**_N14_PR, "selftest": False}}),
        ("真调失败 / 本体不在场（拿不到结论不是通过）", {
            **N14_OK, "wps_idle_probe": {"err": "探针本体不在场"}}),
        ("把转手模块 import 回来（AST ⑤ 抓到，哪怕足迹暂时量不到）", {
            **N14_OK, "wps_idle_scan": {**_N14_SCAN, "probe_imports_all":
                                        set(_N14_IMPS_ALL) | set(_N14_HEAVY_IMPORTS)}}),
        ("只在函数体里 import 转手模块（导入期「看起来干净」也要红）", {
            **N14_OK, "wps_idle_scan": {**_N14_SCAN, "probe_imports_all":
                                        set(_N14_IMPS_ALL)
                                        | {"monitor_tool.wps.wps_window"}}}),
        ("干脆硬编码一份副本（两处都看不到真值源）", {
            **N14_OK, "wps_idle_scan": {**_N14_SCAN,
                                        "probe_imports_top": {"os", "sys"},
                                        "probe_imports_all": {"os", "sys"}}}),
        ("真值源只在函数体里 import、导入期取的是硬编码副本（M4 漏网形态）", {
            **N14_OK, "wps_idle_scan": {**_N14_SCAN, "probe_imports_top": {"os", "sys"}}}),
        ("消费者绕开 check_now 裸调 decide(_running_image_names())", {
            **N14_OK, "wps_idle_scan": {**_N14_SCAN,
                                        "bare_decide": ["tools/_uat_value_readback.py:88"]}}),
        ("行为测试被删到下限以下", {
            **N14_OK, "wps_idle_scan": {**_N14_SCAN, "probe_tests": 2}}),
        ("扫描器一个文件都没解析成功（跳过 = 假绿）", {
            **N14_OK, "wps_idle_scan": {**_N14_SCAN, "unreadable": 7}}),
        ("套件没登记进主套件（不会被跑）", {**N14_OK, "suites": "SUITES = []"}),
        ("注册表 / ci.yml 接线缺失", {**N14_OK, "guards_registry": "id = \"_x\"",
                                     "ci": "tools/_verify_wps_idle.py"}),
    ):
        if _probe_wps_idle_single_source(bad):
            problems.append("自检失败：N14 探针在「%s」下仍判 True（恒绿）" % name)
    if not _probe_wps_idle_single_source(_real_ctx):
        problems.append("自检失败：N14 探针对本仓真值判 False ⇒ 本绑定会恒红（%s）"
                        % (_real_ctx.get("wps_idle_probe")
                           or _real_ctx.get("wps_idle_scan") or "无该键"))
    else:
        _n14 = _real_ctx.get("wps_idle_probe") or {}
        _n14s = _real_ctx.get("wps_idle_scan") or {}
        print("  N14 绑定实跑：清单与注册表逐字相同、导入足迹干净（loaded=%s）、"
              "空清单注入判 1、--selftest rc=%s、行为测试 %s 条 ✓"
              % (_n14.get("footprint_loaded"), _n14.get("selftest_rc"),
                 _n14s.get("probe_tests")))

    # ⑳【§129 轮 N13】版本指针措辞扩面后的防回退绑定：合成「已修」判绿 + 十八种坏形态
    #   判红 + 对本仓真值判绿。
    _N13_G = {"build_caught": True, "build_ok": True, "unqualified_ignored": True,
              "quoted_ignored": True, "manual_cross_line": True, "balance_bad": True,
              "balance_ok": True, "live_hits": _N13_MIN_LIVE_HITS,
              "real_pointers_clean": True, "discriminates_wired": True,
              "discriminates_hits_real": True, "discriminates_bad_constructible": True,
              "balance_wired_in_main": True, "quote_discriminates_wired": True,
              "quote_bad_constructible": True}
    N13_OK = {"doc_meta_pointers": dict(_N13_G),
              "guards_registry": 'id = "_verify_doc_meta"',
              "ci": "tools/_verify_doc_meta.py"}
    if not _probe_doc_meta_pointers(N13_OK):
        problems.append("自检失败：N13 探针在「已修」合成输入上判 False（恒红）")
    for name, bad in (
        ("措辞锚改回只认「构建版本」⇒ 构建号写错也不红", {
            **N13_OK, "doc_meta_pointers": {**_N13_G, "build_caught": False}}),
        ("锚写得太野 ⇒ 连写对的也判红（发版即误报）", {
            **N13_OK, "doc_meta_pointers": {**_N13_G, "build_ok": False}}),
        ("丢了限定词 ⇒ 发布说明抬头的「本文自带构建号」被当指针", {
            **N13_OK, "doc_meta_pointers": {**_N13_G, "unqualified_ignored": False}}),
        ("「」引文豁免没生效 ⇒ 台账里引用旧原句的那行被判红", {
            **N13_OK, "doc_meta_pointers": {**_N13_G, "quoted_ignored": False}}),
        ("手册那条锚改回只认同一行 ⇒ 拆两行后命中 0（本轮实测的真漏检）", {
            **N13_OK, "doc_meta_pointers": {**_N13_G, "manual_cross_line": False}}),
        ("漏一个闭引号却没有响亮判红 ⇒ 后半篇全被静默当引文", {
            **N13_OK, "doc_meta_pointers": {**_N13_G, "balance_bad": False}}),
        ("引号配对却判红（误报）", {
            **N13_OK, "doc_meta_pointers": {**_N13_G, "balance_ok": False}}),
        ("真实文档里零命中（只有合成文本能过 ⇒ 覆盖面是假的）", {
            **N13_OK, "doc_meta_pointers": {**_N13_G, "live_hits": 0}}),
        ("现仓真实文档里就有一条陈旧指针", {
            **N13_OK, "doc_meta_pointers": {**_N13_G, "real_pointers_clean": False}}),
        ("端到端判别力脚本没有「构建号」那一条变异", {
            **N13_OK, "doc_meta_pointers": {**_N13_G, "discriminates_wired": False}}),
        ("那条变异定位不到 README 的真实行（锚点漂了 ⇒ 脚本跑不动）", {
            **N13_OK, "doc_meta_pointers": {**_N13_G,
                                           "discriminates_hits_real": False}}),
        ("定位到了但构造不出坏值（旧版写死版本号的那类失效）", {
            **N13_OK, "doc_meta_pointers": {**_N13_G,
                                           "discriminates_bad_constructible": False}}),
        # ↓ 三条对应本轮 M6（**函数还在、接线被摘**）：A 与上面几格都"直接调用函数"，
        #   只有查「main 里有没有调用」+「端到端有没有那条不配对引号变异」才咬得住。
        ("fail-closed 函数在、但 `main()` 里没调用它（实测：三条通道原本全绿）", {
            **N13_OK, "doc_meta_pointers": {**_N13_G,
                                           "balance_wired_in_main": False}}),
        ("端到端脚本里那条「不配对引号」变异被删掉（覆盖面倒退无人知）", {
            **N13_OK, "doc_meta_pointers": {**_N13_G,
                                           "quote_discriminates_wired": False}}),
        ("那条变异构造不出「不配对」的坏值（跑了但等于没跑）", {
            **N13_OK, "doc_meta_pointers": {**_N13_G,
                                           "quote_bad_constructible": False}}),
        ("真调失败 / 本体不在场（拿不到结论不是通过）", {
            **N13_OK, "doc_meta_pointers": {"err": "本体不在场"}}),
        ("注册表 / ci.yml 接线缺失（只在本机手跑）", {
            **N13_OK, "guards_registry": 'id = "_verify_doc_index"',
            "ci": "tools/_verify_doc_meta.py"}),
        ("ctx 缺 doc_meta_pointers（真调没发生）", {
            k: v for k, v in N13_OK.items() if k != "doc_meta_pointers"}),
    ):
        if _probe_doc_meta_pointers(bad):
            problems.append("自检失败：N13 探针在「%s」下仍判 True（恒绿）" % name)
    if not _probe_doc_meta_pointers(_real_ctx):
        problems.append("自检失败：N13 探针对本仓真值判 False ⇒ 本绑定会恒红（%s）"
                        % (_real_ctx.get("doc_meta_pointers") or "无该键"))
    else:
        _n13 = _real_ctx.get("doc_meta_pointers") or {}
        print("  N13 绑定实跑：真实文档里「当前…构建号」命中 %s 处、现仓指针零陈旧、"
              "端到端脚本可定位可构坏 ✓" % _n13.get("live_hits"))

    # ㉑【§129 轮 N11】引用大小写口径收紧后的防回退绑定：合成「已修」判绿 + 十五种坏形态
    #   判红 + 对本仓真值判绿。⚠ 这组坏形态**成对**设计：既要有「小写又被吃下」，
    #   也要有「大写也不能判」——只放前者会让「把识别整支删掉」这种不修法过关。
    _N11_P = {"upper_parsed": True, "isnum_upper_parsed": True,
              "fn_lower_rejected": True, "letter_lower_rejected": True,
              "isnum_lower_rejected": True, "never_wrong_col": True,
              "offsets_case_sensitive": True, "ref_policy_consistent": True,
              "col_index_not_normalized": True,
              "census": {"n_wb": 1, "n_offset": 10, "n_offset_not_upper": 0,
                         "n_ref_letter_lower": 0, "capped": False},
              "census_safe": True, "census_populated": True}
    _N11_SCAN = {"n11_tests": _N11_MIN_TESTS, "unreadable": False}
    N11_OK = {"limit_judge_probe": dict(_N11_P),
              "limit_case_scan": dict(_N11_SCAN),
              "suites": 'SUITES = [("test_limit_judge.py", "限差判官")]'}
    if not _probe_limit_judge_case(N11_OK):
        problems.append("自检失败：N11 探针在「已修」合成输入上判 False（恒红）")
    for name, bad in (
        ("两支 OFFSET 正则又把 `IGNORECASE` 加回来", {
            **N11_OK, "limit_judge_probe": {**_N11_P,
                                            "offsets_case_sensitive": False,
                                            "ref_policy_consistent": False}}),
        ("反过来把 `_RE_REF` 也放宽（只修一支的反方向）", {
            **N11_OK, "limit_judge_probe": {**_N11_P,
                                            "ref_policy_consistent": False}}),
        ("小写**函数名**又被吃下（`offset(F2,0,5)`）", {
            **N11_OK, "limit_judge_probe": {**_N11_P,
                                            "fn_lower_rejected": False}}),
        ("小写**列字母**又被吃下（38 那个洞的原样形态）", {
            **N11_OK, "limit_judge_probe": {**_N11_P,
                                            "letter_lower_rejected": False}}),
        ("兜底链 `IF(ISNUMBER(offset(…)))` 又被吃下", {
            **N11_OK, "limit_judge_probe": {**_N11_P,
                                            "isnum_lower_rejected": False}}),
        ("大写现网形态也不再判（把识别整支删掉冒充修好）", {
            **N11_OK, "limit_judge_probe": {**_N11_P, "upper_parsed": False}}),
        ("兜底链大写形态不再判（只懂了一半模板）", {
            **N11_OK, "limit_judge_probe": {**_N11_P, "isnum_upper_parsed": False}}),
        ("台账点名的签名串又产出错列号 38", {
            **N11_OK, "limit_judge_probe": {**_N11_P, "never_wrong_col": False}}),
        ("改在 `col_index` 里 `upper()`（换修法②却没改台账）", {
            **N11_OK, "limit_judge_probe": {**_N11_P,
                                            "col_index_not_normalized": False}}),
        ("本机模板里出现小写 `offset(`（一次性事实被推翻）", {
            **N11_OK, "limit_judge_probe": {
                **_N11_P, "census_safe": False,
                "census": {**_N11_P["census"], "n_offset_not_upper": 3}}}),
        ("普查扫描面被改成空集（`data/` 明明在场 ⇒「零发现」是假的）", {
            **N11_OK, "limit_judge_probe": {
                **_N11_P, "census_populated": False,
                "census": {**_N11_P["census"], "n_wb": 0, "n_offset": 0}}}),
        ("判官模块加载失败（本体不在场 ⇒ 不能当「没这一格」）", {
            **N11_OK, "limit_judge_probe": {"err": "ModuleNotFoundError"}}),
        ("行为测试被删到下限以下", {
            **N11_OK, "limit_case_scan": {**_N11_SCAN, "n11_tests": 2}}),
        ("测试文件一个都没解析成功（扫描失效 = 假绿）", {
            **N11_OK, "limit_case_scan": {**_N11_SCAN, "unreadable": True}}),
        ("套件没登记进主套件（测试写了但从不跑）", {
            **N11_OK, "suites": "SUITES = []"}),
    ):
        if _probe_limit_judge_case(bad):
            problems.append("自检失败：N11 探针在「%s」下仍判 True（恒绿）" % name)
    if not _probe_limit_judge_case(_real_ctx):
        problems.append("自检失败：N11 探针对本仓真值判 False ⇒ 本绑定会恒红（%s）"
                        % (_real_ctx.get("limit_judge_probe")
                           or _real_ctx.get("limit_case_scan") or "无该键"))
    else:
        _n11 = _real_ctx.get("limit_judge_probe") or {}
        _n11s = _real_ctx.get("limit_case_scan") or {}
        _cen = _n11.get("census") or {}
        print("  N11 绑定实跑：大写形态仍判且列号正确、三种小写形态均不判、"
              "三支正则同口径不忽略大小写、`col_index` 未归一、行为测试 %s 条；"
              "普查底数（本机）%s 份可读 ‖ 不可读 %s ‖ 大写 %s ‖ 非大写 %s ‖ "
              "小写列字母 %s ✓"
              % (_n11s.get("n11_tests"), _cen.get("n_wb"), _cen.get("n_unreadable"),
                 _cen.get("n_offset"), _cen.get("n_offset_not_upper"),
                 _cen.get("n_ref_letter_lower")))

    # ㉒【§129 轮 N12】日期序列号区间单源化后的防回退绑定：合成「已修」判绿 +
    #   十五种坏形态判红 + 对本仓真值判绿。⚠ ②与③④**成对**：只量「那段现在认」
    #   会让「把上界改成无限大 / 闭区间」这种不修法过关；只量行为一致会让
    #   「同值的第二处字面量」（结构分叉、行为永远看不出来）过关 ⇒ 两类都要有。
    _N12_P = {"macro_interval": True, "band_above_60000_is_date": True,
              "lo_boundary_excluded": True, "hi_boundary_excluded": True,
              "outside_excluded": True, "string_same_interval": True,
              "parity_with_single_source": True, "formula_header_rejected": True,
              "chart_imports_source": True, "chart_no_own_literals": True,
              "consumer_verify_rounds_e2e": True,
              "consumer_verify_rounds_spec": True,
              "consumer_verify_sampling_wiring": True}
    _N12_SCAN = {"n12_tests": _N12_MIN_TESTS, "has_boundary_literals": True,
                 "unreadable": False}
    N12_OK = {"chart_serial_probe": dict(_N12_P), "n12_scan": dict(_N12_SCAN),
              "suites": 'SUITES = [("test_chart_rows_online.py", "时程源行(在线)")]'}
    if not _probe_chart_serial_interval(N12_OK):
        problems.append("自检失败：N12 探针在「已修」合成输入上判 False（恒红）")
    for name, bad in (
        ("上界又回到 `60000`（N12 的事发原状）", {
            **N12_OK, "chart_serial_probe": {**_N12_P,
                                             "band_above_60000_is_date": False}}),
        ("上界改成**无限大**（任何数字都算日期列）", {
            **N12_OK, "chart_serial_probe": {**_N12_P,
                                             "hi_boundary_excluded": False,
                                             "outside_excluded": False}}),
        ("开区间被写成**闭区间**（边界本身也算日期）", {
            **N12_OK, "chart_serial_probe": {**_N12_P,
                                             "lo_boundary_excluded": False,
                                             "hi_boundary_excluded": False}}),
        ("单源被「统一到 60000 那一侧」（对齐了错的方向）", {
            **N12_OK, "chart_serial_probe": {**_N12_P, "macro_interval": False}}),
        ("数字**字符串**那一支没跟着改（openpyxl 读回的形态）", {
            **N12_OK, "chart_serial_probe": {**_N12_P,
                                             "string_same_interval": False}}),
        ("只在 `chart_rows` 放宽 ⇒ 与单源结论相反（N12 原句）", {
            **N12_OK, "chart_serial_probe": {**_N12_P,
                                             "parity_with_single_source": False}}),
        ("公式表头（生成列 `=NT2`）也被当成日期列", {
            **N12_OK, "chart_serial_probe": {**_N12_P,
                                             "formula_header_rejected": False}}),
        ("`chart_rows` 不再 import 单源（改回自带常量）", {
            **N12_OK, "chart_serial_probe": {**_N12_P,
                                             "chart_imports_source": False}}),
        ("同值的**第二处字面量**（行为一致但结构已分叉）", {
            **N12_OK, "chart_serial_probe": {**_N12_P,
                                             "chart_no_own_literals": False}}),
        ("真机消费者 `verify_rounds_spec` 又抄了一份区间", {
            **N12_OK, "chart_serial_probe": {**_N12_P,
                                             "consumer_verify_rounds_spec": False}}),
        ("真机消费者 `verify_sampling_wiring` 又抄了一份区间", {
            **N12_OK, "chart_serial_probe": {**_N12_P,
                                             "consumer_verify_sampling_wiring": False}}),
        ("真机消费者 `verify_rounds_e2e` 又抄了一份区间", {
            **N12_OK, "chart_serial_probe": {**_N12_P,
                                             "consumer_verify_rounds_e2e": False}}),
        ("判据被删到下限以下（删测试冒充修好）", {
            **N12_OK, "n12_scan": {**_N12_SCAN, "n12_tests": 1}}),
        ("边界探针改成**从单源派生**（判据跟着单源一起动 = 没有判据）", {
            **N12_OK, "n12_scan": {**_N12_SCAN, "has_boundary_literals": False}}),
        ("测试文件一个都没解析成功（扫描失效 = 假绿）", {
            **N12_OK, "n12_scan": {**_N12_SCAN, "unreadable": True}}),
        ("套件没登记进主套件（测试写了但从不跑）", {**N12_OK, "suites": "SUITES = []"}),
        ("模块加载失败（本体不在场 ⇒ 不能当「没这一格」）", {
            **N12_OK, "chart_serial_probe": {"err": "ModuleNotFoundError"}}),
    ):
        if _probe_chart_serial_interval(bad):
            problems.append("自检失败：N12 探针在「%s」下仍判 True（恒绿）" % name)
    if not _probe_chart_serial_interval(_real_ctx):
        problems.append("自检失败：N12 探针对本仓真值判 False ⇒ 本绑定会恒红（%s）"
                        % (_real_ctx.get("chart_serial_probe")
                           or _real_ctx.get("n12_scan") or "无该键"))
    else:
        _n12 = _real_ctx.get("chart_serial_probe") or {}
        _n12s = _real_ctx.get("n12_scan") or {}
        print("  N12 绑定实跑：区间 = 宏口径 %d<…<%d ‖ 60000~80000 段现认 ‖ 两端开区间 ‖ "
              "与单源逐点一致 ‖ 字符串同区间 ‖ 无第二处字面量 ‖ 三消费者均 import 单源 ‖ "
              "行为测试 %s 条（下限 %d）✓"
              % (_MACRO_LO, _MACRO_HI, _n12s.get("n12_tests"), _N12_MIN_TESTS))

    # ⑱【§131 轮 · N16 ②】取列口径升级的**两格各自真的会咬**（回退实现即判红）：
    #   A 逻辑行：✅ 只写在**续写物理行**上 ⇒ 旧实现（按物理行切）看不见那半截 ⇒
    #     把已闭合误读成「仍开着」⇒ 该格必须为「不判红」，且反向（代码被回退）仍要判红；
    #   B 转义感知：状态列**之前**有内容竖线（数学 `|值|`、shell `|| true`）⇒ 朴素
    #     `split("|")` 把列整体位移 ⇒ 读到的是被切碎的前一列（无 ✅）⇒ 误判台账过期。
    wrapped_closed = ("| W1 | 跨行·正文 | P1 | 证据：\n"
                      "✅ §131 已闭合（真机 12/12 逐格一致） |\n")
    claims_w = [{"id": "W1", "row_key": "跨行·正文", "status_col": 4,
                 "probe": probe, "fixed_desc": "合成"}]
    if judge(claims_w, {"todo": wrapped_closed, "fixed": True}):
        problems.append("自检失败：跨物理行的表格行没被并成**一条逻辑行**"
                        "（续写行里的 ✅ 看不见 ⇒ 已闭合被读成仍开着）")
    if not judge(claims_w, {"todo": wrapped_closed, "fixed": False}):
        problems.append("自检失败：逻辑行升级把反向判据也弄钝了"
                        "（台账已闭合 + 代码被回退 应当判红）")
    escaped_closed = "| W2 | 转义·正文 `a\\|b` 含内容竖线 | 已修 | ✅ §131 已闭合 |\n"
    claims_e = [{"id": "W2", "row_key": "转义·正文", "status_col": 4,
                 "probe": probe, "fixed_desc": "合成"}]
    if judge(claims_e, {"todo": escaped_closed, "fixed": True}):
        problems.append("自检失败：取列没做**转义感知** ⇒ 状态列之前的内容竖线把列位移，"
                        "读到的是被切碎的前一列")

    # ⑧【2026-10-30 · §144 W2-3③】S6-8 探针改为 **AST 调用点**判据后必须仍有判别力：
    #    ① 真的调用 ⇒ 绿；② **只在 docstring 里提到**（本轮变异实证抓到的假绿形态：
    #    删掉调用保留文档，旧子串判据照样 PASS）⇒ 红；③ 判据只落在**文本分支**
    #    （xlsx 分支又没判，正是当年 E8 那个回归形态）⇒ 红。
    _s68_good = ("def _is_formula_like(c):\n    return True\n"
                 "def _ledger_points_from_xlsx(raw):\n"
                 "    grid = [r for r in raw if not any(_is_formula_like(c) for c in r)]\n"
                 "    return grid\n")
    _s68_doc_only = ("def _ledger_points_from_xlsx(raw):\n"
                     '    """复用 ``_is_formula_like`` 判据（此处只有文档，没有调用）。"""\n'
                     "    return raw\n")
    _s68_wrong_branch = (
        "def _is_formula_like(c):\n    return True\n"
        "def _ledger_points_from_xlsx(raw):\n    return raw\n"
        "def _ledger_points_from_text(raw, ext):\n"
        "    return [c for r in raw if not any(_is_formula_like(x) for x in r)]\n")
    if not _probe_xlsx_formula_guard({"ledger_api": _s68_good}):
        problems.append("自检失败：S6-8 探针在「xlsx 分支真的调用判据」上判 False（恒红）")
    if _probe_xlsx_formula_guard({"ledger_api": _s68_doc_only}):
        problems.append("自检失败：S6-8 探针把「只在 docstring 里提到判据」当成已修"
                        "（删调用保留文档 ⇒ 假绿）")
    if _probe_xlsx_formula_guard({"ledger_api": _s68_wrong_branch}):
        problems.append("自检失败：S6-8 探针把「判据只在文本分支」当成 xlsx 分支已修")

    for p in problems:
        print("  FAIL " + p)
    if problems:
        print("----- 结果：FAIL -----")
        return 1
    print("  判别力自检：台账过期 / 结论被回退 / 真待办 / 真已闭合 / 守卫失配 五类"
          "判定均正确 ✓（非恒真/非恒红）")
    print("  判别力自检：全仓扫描器对「按名杀 WPS」3 种写法全部抓到、"
          "对合法写法 3 种全部不误报 ✓")
    print("  判别力自检：§128 新增的 N1/N2/N3 三条探针在「已修」合成输入上判绿、"
          "在 13 种「没修/被回退/搬个地方/扫描失效」形态上全部判红，"
          "且对别处同名**无关**的本地助手不误伤 ✓（非恒真/非恒绿）")
    print("  判别力自检：`status_col` 生效（5 列表读第 5 列）且默认口径仍为第 2 列 ✓")
    print("  判别力自检：S6-8 已改 **AST 调用点**判据 —— 「docstring 提到判据」与"
          "「判据只落在文本分支」两种假绿形态均判红，真调用判绿 ✓")
    print("  判别力自检：§131 取列升级 —— 跨物理行的表格行按**逻辑行**读（续写行的 ✅ 看得见，"
          "反向的「结论被回退」也仍判红）‖ 状态列之前的**内容竖线**不再把列位移 ✓")
    print("  判别力自检：N4 探针在「已修」合成输入上判绿、在 7 种形态（含**删引用冒充"
          "修好**、**空壳入库文档**）上全部判红，且外链正则对合成外链真的会咬 ✓")
    print("  判别力自检：N6 探针在「已修」合成输入上判绿、在 7 种形态（含**扫描面被改成空集**"
          "、**权威表解析器不咬**）上全部判红，且判据**真调那份守卫**而非另起口径 ✓")
    print("  判别力自检：N7 探针在「已修」合成输入上判绿、在 10 种形态（含**把扫描面改回去**"
          "、**掏空入口清单**、**分节判据恒不匹配**）上全部判红，同样**真调 `analyze()`** ✓")
    print("  判别力自检：N8 探针在「已修」合成输入上判绿、在 11 种形态（含**只搬走一份**、"
          "**空壳冒充归档**、**掏空索引后才零发现**、**口径只在背景段**）上全部判红，"
          "且 §2.1 提取器双向都会咬 ✓")
    print("  判别力自检：N10 探针在「已修」合成输入上判绿、在 12 种形态（含**正则回退成只认"
          "严格四段**、**拿盲区当豁免**、**掏空 §三**、**analyze() 缺 release 键的旧形态**）上"
          "全部判红，且形态探针是**临时目录行为实测**（不读源码字面 ⇒ 合规 ADR-6）✓")
    print("  判别力自检：N14 探针在「已修」合成输入上判绿、在 14 种形态（含**兜底链加回来**、"
          "**硬编码副本**、**真值源只在函数体 import**、**抹掉 fail-closed**、"
          "**消费者裸调 decide**、**扫描器没解析成功**）上"
          "全部判红，且行为判据是**真加载探针本体**跑出来的（不读源码字面 ⇒ 合规 ADR-6）✓")
    print("  判别力自检：N13 探针在「已修」合成输入上判绿、在 18 种形态（含**措辞锚改回只认"
          "构建版本**、**丢限定词 ⇒ 发布说明集体误报**、**引文豁免失效**、**漏闭引号不判红**、"
          "**手册锚改回同行**、**端到端脚本锚点漂了**、**fail-closed 函数在但 main 里没接线**）"
          "上全部判红，且判据**真调那份守卫的对账函数**并在真实文档上量命中"
          "（不读源码字面 ⇒ 合规 ADR-6）✓")
    print("  判别力自检：N11 探针在「已修」合成输入上判绿、在 15 种形态（含**IGNORECASE "
          "加回来**、**反过来放宽 `_RE_REF`**、**只修一支 OFFSET**、**小写列字母又被吃下**、"
          "**大写也不再判 ⇒ 删识别冒充修好**、**改在 col_index 里归一**、"
          "**本机模板出现小写**、**普查被改成空集**、**行为测试被删**）上全部判红，"
          "且行为判据是**真加载判官本体**跑出来的（不读源码字面 ⇒ 合规 ADR-6）✓")
    print("  判别力自检：N12 探针在「已修」合成输入上判绿、在 17 种形态（含**上界回到 "
          "60000**、**上界改成无限大**、**开区间写成闭区间**、**单源被统一到错的那一侧**、"
          "**数字字符串那一支没跟着改**、**只在消费方放宽 ⇒ 与单源结论相反**、**公式表头"
          "也被当日期**、**改回自带常量**、**同值的第二处字面量**、**三个真机消费者各自"
          "又抄一份**、**边界探针改成从单源派生**、**判据被删**、**扫描失效**、**套件没"
          "登记**、**模块加载失败**）上全部判红，且判据是**真加载 `chart_rows` 与单源"
          "逐点跑出来的**（不读源码字面 ⇒ 合规 ADR-6）✓")
    print("----- 结果：PASS -----")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="台账结论 ⇄ 代码事实 双向绑定守卫")
    ap.add_argument("--selftest", action="store_true", help="只跑判别力自检（纯内存）")
    ap.add_argument("--root", default=ROOT)
    args = ap.parse_args(argv)
    if args.selftest:
        return _selftest()

    print("===== _verify_ledger_claims =====")
    ctx = _read_ctx(args.root)
    if not ctx.get("todo"):
        print("  SKIP 读不到 records/TODO.md —— 本次**未做任何判定**（不是「通过」）")
        return 2
    problems = judge(CLAIMS, ctx)
    for c in CLAIMS:
        rows = _rows_containing(ctx["todo"], c["row_key"], c.get("status_col", 2))
        # ⚠ 显示也必须用**状态列**（与判定同口径）⇒ 否则台账里证据列的 ✅ 会
        #   让「仍开着」的行被显示成「已闭合」⇒ 读日志的人会被误导。
        state = ("✅ 已闭合" if rows and "✅" in rows[0][2] else "仍开着")
        fact = "已修" if c["probe"](ctx) else "未修"
        print("  %-6s 台账=%-8s 代码=%-4s  %s" % (c["id"], state, fact, c["fixed_desc"]))
    # N11 的**底数照实打印**（不静默）：台账那句「全是大写」是一次性事实，读日志的人
    # 要能看见本轮量到的份数与命中数，而不是只看见一个 ✅。
    pr11 = ctx.get("limit_judge_probe") or {}
    cen = pr11.get("census") if isinstance(pr11, dict) else None
    if isinstance(cen, dict):
        print("  N11 普查底数（本机 · `data/` 不入库 ⇒ CI 上为 0）：可读工作簿 %d 份 ‖ "
              "不可读 %d 份 ‖ 大写 OFFSET( %d 次 ‖ 非大写 %d 次 ‖ 大写函数+小写列字母 %d 次%s"
              % (cen["n_wb"], cen["n_unreadable"], cen["n_offset"],
                 cen["n_offset_not_upper"], cen["n_ref_letter_lower"],
                 "（已封顶：只扫前 %d 份）" % _N11_CENSUS_CAP if cen["capped"] else ""))
    scan11 = ctx.get("limit_case_scan") or {}
    if not scan11.get("unreadable"):
        print("  N11 行为测试：点名 test_n11_* 共 %s 条（下限 %d）"
              % (scan11.get("n11_tests"), _N11_MIN_TESTS))
    pr12 = ctx.get("chart_serial_probe") or {}
    if "err" in pr12:
        print("  N12 日期区间探针：**加载失败** %s ⇒ 本条判红（不当「没这一格」）"
              % pr12["err"])
    else:
        print("  N12 日期区间探针：宏口径 %d<…<%d ‖ 60000~80000 段 %s ‖ 两端开区间 %s ‖ "
              "与单源逐点一致 %s ‖ 字符串同区间 %s ‖ `chart_rows` 无第二处字面量 %s ‖ "
              "三消费者 import %s/%s/%s"
              % (_MACRO_LO, _MACRO_HI,
                 pr12.get("band_above_60000_is_date"),
                 bool(pr12.get("lo_boundary_excluded"))
                 and bool(pr12.get("hi_boundary_excluded")),
                 pr12.get("parity_with_single_source"),
                 pr12.get("string_same_interval"), pr12.get("chart_no_own_literals"),
                 pr12.get("consumer_verify_rounds_e2e"),
                 pr12.get("consumer_verify_rounds_spec"),
                 pr12.get("consumer_verify_sampling_wiring")))
    scan12 = ctx.get("n12_scan") or {}
    if not scan12.get("unreadable"):
        print("  N12 行为测试：点名 test_n12_* 共 %s 条（下限 %d）‖ 字面量边界探针 %s"
              % (scan12.get("n12_tests"), _N12_MIN_TESTS,
                 "在位" if scan12.get("has_boundary_literals") else "**缺失**"))
    if problems:
        print()
        for p in problems:
            print("  FAIL " + p)
        print("----- 结果：%d FAIL -----" % len(problems))
        return 1
    print("  ⇒ 登记在册的 %d 条台账结论与代码事实**双向一致** ✓" % len(CLAIMS))
    print("----- 结果：PASS -----")
    return 0


if __name__ == "__main__":
    sys.exit(main())
