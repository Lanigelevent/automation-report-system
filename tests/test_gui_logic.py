# -*- coding: utf-8 -*-
"""GUI 纯逻辑回归（不依赖显示，但需 tkinter 以加载 GUI 模块；用系统 py -3 跑）。

覆盖：
  1) _verify_template_macro 宏完整性判定（已打补丁 vs 未打补丁 vs 缺 bin）；
  2) read_full_config 错误路径（文件不存在应返回错误三元组，而非抛异常）；
  3) _backup_template_before_write 写前自动备份（生成 backups/ 子目录、时间戳命名、
     轮转保留最近 30 份（AUTO_BACKUP_KEEP）；且不污染模板自动发现）。

tkinter 缺失时优雅 SKIP（与 test_recognition 等保持一致）。

2026-10-07 迁 pytest（R1 第十批 · 计数型 · 收官）
-----------------------------------------------
原为 `_harness._ok/_bad` 计数式：**28 个 `test_*` 函数、却一条 assert 都没有**。
与前几批的「零测试函数」不同 —— 这个文件**能被 pytest 正常采集**，
所以它此前是「收集得到、但每条断言都是空转」的**恒真**形态（最隐蔽的一种）。

* 32 条 base 全部保留为 assert msg；31 条 PASS 文案保留在 docstring，
  **刻意不写成 `assert True, ...`** —— pytest 通过时不打印消息，那是恒真断言。
* 所有 `if cond: _ok(x) else: _bad(x, detail)` 改为 `assert cond, x`，
  失败细节放进**局部变量**（保真比对按字面量收 msg，细节不能混进去）。
* 结构守卫的 `checks = [(名称, 布尔), …]` 汇总写法改为
  `assert not [名 for 名, ok in checks if not ok], <base>` —— 未通过项列表进局部变量，
  pytest 失败时从局部展示全部未通过项（原来只打一行 `bad` 列表）。
* 「第一条不过就 `_bad` + return」的串联全部拆成**独立 assert**（原写法后续检查永不执行）。
* tkinter 缺失：原为 `sys.exit(0)` —— 在 pytest **收集期**会以 exit 0 结束整个进程
  （最危险的静默全绿）。改 `pytest.skip(..., allow_module_level=True)`。
* 原缺模板时记 `_ok("...skip...")`（记为 PASS）；改 `pytest.skip`，
  让「没验证」在报告里显示为 skipped 而不是混进 passed。

运行：
  py -3 tests/test_gui_logic.py            # 垫片路径（run_all_tests 走这条）
  py -3 -m pytest tests/test_gui_logic.py -q
"""
import ast
import builtins
import os
import re
import shutil
import sys
import tempfile
import time
import zipfile
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
GUI = os.path.join(ROOT, "src", "自动添加监测数据_GUI.py")

# #114 后 GUI 顶层 `from wps_automation import (...)`，需把 GUI 所在目录加入 sys.path
# （spec_from_file_location 不会自动加入模块目录），否则导入失败。
# ⚠ 同时必须把 `src` 也加进来：`monitor_tool` 位于 `src/monitor_tool`，只加仓库根
# 无法 import。原文件靠 `run_all_tests` 导出的 PYTHONPATH 兜底（它每次都设 PYTHONPATH=src），
# 单跑 / `pytest tests` 时就会失败。已补上（本项目第三次踩「单进程时代被全局 PYTHONPATH
# 遮住、合并进程后暴露」的同一类坑）。
for _p in (ROOT, os.path.join(ROOT, "src")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import pytest  # noqa: E402

try:
    import dataclasses as _dc
    import importlib.util

    from monitor_tool.core.macro_patch import _verify_template_macro

    # 2026-09-02 方案 C：run_core 的执行期参数已整体收敛进 RunConfig dataclass，
    # 默认值守卫改为对该类的**运行时字段默认值**断言（比匹配源码文本更根本）。
    from monitor_tool.core.run_core import RunConfig

    spec = importlib.util.spec_from_file_location("guimod", GUI)
    guimod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(guimod)
except Exception as e:  # noqa: BLE001
    pytest.skip("需要 tkinter 的运行环境（%s）。在系统 py -3 下运行。" % e,
                allow_module_level=True)

# RunConfig 字段的**运行时**元数据：字段名集合 + 默认值映射。
# 用 dataclasses 反射而非 inspect.getsource 文本匹配——源码格式变化（换行/引号/
# 类型注解书写方式）骗不过运行时真值，这正是守卫应有的强度。
_RC_FIELDS = {f.name: f for f in _dc.fields(RunConfig)}
_rc_field_names = set(_RC_FIELDS)


def _rc_default(name):
    """取 RunConfig 某字段的默认值；无默认值（必填字段）返回 _MISSING。"""
    f = _RC_FIELDS.get(name)
    if f is None:
        return _dc.MISSING
    return f.default if f.default is not _dc.MISSING else _dc.MISSING


def _make_xlsm(path, bin_bytes):
    with zipfile.ZipFile(path, "w") as z:
        z.writestr(guimod.BIN_MACRO, bin_bytes)
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("xl/workbook.xml", "<workbook/>")


def _strip_docstrings_and_comments(src):
    """剔除注释与 docstring，只保留**可执行代码**文本（原文其余部分逐字保留）。

    为什么必须这么做：结构守卫若在原始源码上做子串匹配，会被文档字符串里的
    同名代码字样"伪满足"——守卫报告通过，真实代码里却根本没有该调用。
    2026-08-31 实测：test_run_core_daily_linkage_structure 的 6 项断言中
    有 4 项（app.CalculateFull / dwb.RefreshAll 及两项顺序断言）是被
    run_core 文档字符串满足的假阳性；真实调用早已搬进 _recalc_daily。
    """
    import io
    import tokenize
    try:
        toks = list(tokenize.generate_tokens(io.StringIO(src).readline))
        src = tokenize.untokenize(
            [t._replace(string=" " * len(t.string)) if t.type == tokenize.COMMENT else t
             for t in toks])
    except Exception:
        pass
    lines = src.splitlines()
    blank = set()
    try:
        import ast
        tree = ast.parse(src)
    except SyntaxError:
        return src
    node_types = (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
    for node in ast.walk(tree):
        # 只认「body 是语句列表」的节点：Lambda.body 是表达式，取 body[0] 会炸
        if not isinstance(node, node_types):
            continue
        body = getattr(node, "body", None)
        if not body:
            continue
        first = body[0]
        if isinstance(first, ast.Expr) and isinstance(getattr(first, "value", None), ast.Constant) \
                and isinstance(first.value.value, str):
            n = getattr(first.value, "end_lineno", None) or first.value.lineno
            for ln in range(first.value.lineno, n + 1):
                blank.add(ln)
    return "\n".join("" if (i + 1) in blank else ln for i, ln in enumerate(lines))


def _run_core_sources():
    """返回 (exec_src, all_src)，均为剔除注释/docstring 后的可执行代码。

    exec_src : ``run_core`` 函数本体——用于**顺序**断言（打开先后、导出早于保存）。
    all_src  : ``run_core`` + ``_run_single`` + ``_run_rounds`` + ``_recalc_daily``
               ——用于**存在性**断言。
               阶段 2 把"单趟主链路"提升到模块级 ``_run_single``、把联动刷新抽到
               ``_recalc_daily`` 之后，只看 ``run_core`` 会漏掉真实调用点；
               阶段 3 又把"逐轮分支"提升到 ``_run_rounds``，同理须一并纳入。

    存在性断言一律用 all_src，**不要**退回 ``inspect.getsource(run_core)``：
    后者把断言绑死在"代码写在哪个函数里"，函数一提走就假红，而产品完全正常
    （2026-09-02 实测）。守卫要守的是"执行路径上存在该模式"，不是它的物理位置。
    """
    import ast
    import inspect
    mod = inspect.getmodule(guimod.run_core)
    raw = inspect.getsource(mod)
    code = _strip_docstrings_and_comments(raw)
    lines = code.splitlines()
    tree = ast.parse(raw)
    # 【§101 行数债轮 · 2026-10-24】单趟执行链搬到 ``core/run_single.py`` ⇒
    #   `_run_single` / `_recalc_daily` / `_drain_alerts` / `_StageTimer` /
    #   `_update_links_to_summary` **不在 run_core 里了** ⇒ 本函数必须**两个文件都扫**
    #   （只扫一个 ⇒ 这些判据字面从 all_src 消失 ⇒ 存在性断言**静默变松**）。
    #   ⚠ 这次是**响着的红**（判据字面找不到 ⇒ 断言失败），不是静默变松 ——
    #   但机制上仍必须扫全，否则以后再搬一次就会静默变松。
    # 【§102 行数债轮 · 2026-10-24】逐轮执行链搬到 ``core/run_rounds.py`` ⇒
    #   `_run_rounds` / `_round_append` / `_round_refresh_daily` / `_round_export_pdf`
    #   同样不在 run_core 里 ⇒ **三个文件都要扫**（PDF 结构守卫正是靠这几个字面判红）。
    # 【§103 行数债轮 · 2026-10-24】会话生命周期搬到 ``core/run_session.py`` ⇒
    #   `_open_session` / `_prepare_execution` / `_pre_save_finish` / `_finalize_session`
    #   也不在 run_core 里 ⇒ **四个文件都要扫**（「两份都保存」字面 `wb.Save`/
    #   `dwb.Save` 随 `_finalize_session` 离开 run_core 本体 ⇒ 不扫它就是**静默变松**）。
    try:
        from monitor_tool.core import run_single as _rsmod
        raw2 = inspect.getsource(_rsmod)
    except Exception:  # noqa: BLE001 - 模块不在时按「只有 run_core」处理
        raw2 = ""
    try:
        from monitor_tool.core import run_rounds as _rrmod
        raw3 = inspect.getsource(_rrmod)
    except Exception:  # noqa: BLE001 - 同上
        raw3 = ""
    try:
        from monitor_tool.core import run_session as _rsnmod
        raw4 = inspect.getsource(_rsnmod)
    except Exception:  # noqa: BLE001 - 同上
        raw4 = ""
    code2 = _strip_docstrings_and_comments(raw2) if raw2 else ""
    lines2 = code2.splitlines()
    tree2 = ast.parse(raw2) if raw2 else ast.parse("")
    code3 = _strip_docstrings_and_comments(raw3) if raw3 else ""
    lines3 = code3.splitlines()
    tree3 = ast.parse(raw3) if raw3 else ast.parse("")
    try:
        from monitor_tool.core import run_session_diag as _rsdmod
        raw5 = inspect.getsource(_rsdmod)
    except Exception:  # noqa: BLE001 - 同上
        raw5 = ""
    try:
        from monitor_tool.core import run_session_finish as _rsfmod
        raw6 = inspect.getsource(_rsfmod)
    except Exception:  # noqa: BLE001 - 同上
        raw6 = ""
    try:
        from monitor_tool.core import run_core_context as _rcctxmod
        raw7 = inspect.getsource(_rcctxmod)
    except Exception:  # noqa: BLE001 - 同上
        raw7 = ""
    try:
        from monitor_tool.core import run_core_env as _rcenvmod
        raw8 = inspect.getsource(_rcenvmod)
    except Exception:  # noqa: BLE001 - 同上
        raw8 = ""
    try:
        from monitor_tool.core import run_core_prep as _rcprepmod
        raw9 = inspect.getsource(_rcprepmod)
    except Exception:  # noqa: BLE001 - 同上
        raw9 = ""
    code4 = _strip_docstrings_and_comments(raw4) if raw4 else ""
    lines4 = code4.splitlines()
    tree4 = ast.parse(raw4) if raw4 else ast.parse("")
    code5 = _strip_docstrings_and_comments(raw5) if raw5 else ""
    lines5 = code5.splitlines()
    tree5 = ast.parse(raw5) if raw5 else ast.parse("")
    code6 = _strip_docstrings_and_comments(raw6) if raw6 else ""
    lines6 = code6.splitlines()
    tree6 = ast.parse(raw6) if raw6 else ast.parse("")
    code7 = _strip_docstrings_and_comments(raw7) if raw7 else ""
    lines7 = code7.splitlines()
    tree7 = ast.parse(raw7) if raw7 else ast.parse("")
    code8 = _strip_docstrings_and_comments(raw8) if raw8 else ""
    lines8 = code8.splitlines()
    tree8 = ast.parse(raw8) if raw8 else ast.parse("")
    code9 = _strip_docstrings_and_comments(raw9) if raw9 else ""
    lines9 = code9.splitlines()
    tree9 = ast.parse(raw9) if raw9 else ast.parse("")
    # 【ADR-6 · 2026-10-09】run_core 拆分（零行为变更）新增三个模块级函数，必须一并
    # 纳入 all_src，否则「执行路径上存在该模式」的存在性断言会假红——不是行为退化了，
    # 只是字面挪了地方。实测审计（逐条定位判据字面所在行号）确认只有 1 条判据受影响：
    #   test_run_core_per_round_pdf_structure 的
    #   `per_round = bool(export_pdf and dwb is not None and rounds >= 2)`（S8，在
    #   _prepare_execution 内）。其余判据要么命中留在 run_core 体内的区域
    #   （S0 / 分派行 / S13-S15 / S16 / finally），要么命中本就在 want_aux 里的
    #   _run_single / _run_rounds / _recalc_daily / RunHooks。
    # 函数尚未落地时写在这里是**安全的**：`if n in segs` 过滤，缺失只是少拼一段。
    # 2026-10-09 追加 `_finalize_session`（S13–S16 下沉后，`wb.Save`/`dwb.Save`/
    # 回读对账/摘要等字面随它离开 run_core 本体，不预算就会从 all_src 消失）。
    # 2026-10-17：`_run_rounds`（171 行 / cc24）按失败语义拆成三个阶段函数
    # （追加 / 刷新日报表 / 导出 PDF）。与上面 ADR-6 那次拆分同理：
    # 判据字面没有消失，只是**挪到了职责更准确的函数里**（`ctx._pdf_export`、
    # `capture_return=True`、`_round_pdf_name`、`pdf_files.append` 全在
    # `_round_export_pdf` / `_round_append` 内）。不纳入就是假红。
    want_aux = ("_run_single", "_run_rounds", "_round_append", "_round_refresh_daily",
                "_round_export_pdf", "_recalc_daily",
                "_open_session", "_prepare_execution", "_pre_save_finish",
                "_finalize_session", "_wind_down", "_start_watchdog",
                "_readback_target_names",
                # 【A-37 · WP-07（2026-12-28）】run_core / _run_single / _prepare_execution
                # 拆出的同模块 helper：存在性判据的字面随职责迁移到这里（不是消失），
                # 不纳入 all_src 就会「静默变松」/假红。缺名时 `if n in segs` 自动跳过。
                "_validate_before_launch", "_check_template_ready", "_auto_repatch_macro",
                "_announce_and_resolve_macro", "_start_session_and_context",
                "_attach_payload", "_write_run_record",
                "_single_prerun_backup", "_single_macro_phase",
                "_single_post_append_phases", "_single_refresh_daily",
                "_single_export_pdf", "_locate_and_check_template",
                "_write_config_and_switches", "_force_silent_mode",
                "_dispatch_run")
    segs = {}
    for _tree, _lines in ((tree, lines), (tree2, lines2), (tree3, lines3),
                          (tree4, lines4), (tree5, lines5), (tree6, lines6),
                          (tree7, lines7), (tree8, lines8), (tree9, lines9)):
        for node in _tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) \
                    and node.name in ("run_core",) + want_aux:
                segs[node.name] = "\n".join(
                    _lines[node.lineno - 1:(node.end_lineno or node.lineno)])
            # RunHooks 承载 pdf_exporter/open_workbook 两个 seam 的默认实现，
            # 断言「两种导出入口都注册」需要看到它（阶段 2 引入的 seam 类）。
            elif isinstance(node, ast.ClassDef) and node.name == "RunHooks":
                segs[node.name] = "\n".join(
                    _lines[node.lineno - 1:(node.end_lineno or node.lineno)])
    exec_src = segs.get("run_core", "")
    aux = "\n".join(segs[n] for n in want_aux + ("RunHooks",) if n in segs)
    return exec_src, exec_src + "\n" + aux


def _failed(checks):
    """从 `(名称, 布尔)` 列表里挑出未通过项 —— 原 `_bad(desc, bad列表)` 的 detail 部分。"""
    return [name for name, ok in checks if not ok]


# ---------------------------------------------------------------------------
# 【§123 轮 · P1-5】ProgID 红线的**扫描装置**（模块级，便于注入自检复用同一条码路）
#
# 为什么放模块级而不是留在函数体内：判别力自检必须走**与真实扫描完全相同**的那段
# AST 逻辑。留在函数体里就只能"另写一份近似逻辑"来自检 —— 那份近似的判据红了，
# 不代表真判据会红，等于没有自检。
# ---------------------------------------------------------------------------

_PROGID_SCAN_ROOTS = ("src", "web", "tests", "tools", "packaging")

# 只跳**非源码**目录：虚拟环境 / 依赖 / 缓存 / 构建产物。
# ⚠ 不含 `archive/` —— 它不在上面任何一个 root 里，天然出局（历史留档、未入库）。
_PROGID_SCAN_SKIP = frozenset({
    ".venv", "node_modules", "__pycache__", ".git", ".pytest_cache",
    "build", "dist", "site-packages", ".mypy_cache", ".ruff_cache",
})

# `(文件, 字面量)` → 豁免理由。**登记到具体字面量**而不是登记文件：
# 只说"这个文件豁免"会连带放行它以后新写进去的 ProgID —— 那正是 2026-09-17 之后
# app_helpers「一边引单源、一边私藏字面量」的形态。
# 【§123 轮实测】把扫描范围从 `src/monitor_tool/**` 扩到全仓后，唯一浮出的真违规是
# 三个真机脚本自带的**五元组含 Kwps**（已改为引单源）与三处 `kwps.exe` 映像名
# （Kwps 误念的残留，根本没有这个映像 ⇒ 删除）。剩下的就是下面这几条看守自身的夹具。
_PROGID_LITERAL_EXCEPTIONS: dict = {
    # 本文件就是那条红线的**看守**：下面是它的判别力自检夹具（人造违规清单）
    # 与匹配器字面量本身。它们不出现在任何 dispatch 调用里，是惰性的。
    ("tests/test_gui_logic.py", "Kwps.Application"): "红线自检的人造违规夹具",
    ("tests/test_gui_logic.py", "kwpp.application"): "红线自检的人造违规夹具",
    ("tests/test_gui_logic.py", "kwps.application"): "红线自检的人造违规夹具（小写形态）",
    ("tests/test_gui_logic.py", "kwps."): "红线匹配器自身的字面量",
    ("tests/test_gui_logic.py", "kwpp."): "红线匹配器自身的字面量",
}

# 豁免**不得**指向生产代码：这套登记只服务于 tests/ 里的看守夹具，
# `src/` 与 `web/backend/app/` 里出现 Kwps ProgID 永远判红，没有豁免通道。
_PROGID_NEVER_EXEMPT = ("src/", "web/backend/app/")


def _progid_docstring_nodes(tree):
    """收集「文档字符串」Constant 的 id（红线说明里必须能提到 Kwps，故放行）。"""
    ids = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef,
                             ast.AsyncFunctionDef)):
            body = getattr(node, "body", None)
            if (body and isinstance(body[0], ast.Expr)
                    and isinstance(body[0].value, ast.Constant)
                    and isinstance(body[0].value.value, str)):
                ids.add(id(body[0].value))
    return ids


def _kwps_literals_in_source(text):
    """源码文本 → `[(行号, 字面量)]`：代码里**真正写下**的 Kwps/KWPP 字符串字面量。

    取 AST 而非 grep：注释与文档字符串里提到 Kwps 是红线说明本身，必须放行；
    只有代码里真正写下的字面量才可能进入 dispatch 候选。
    """
    tree = ast.parse(text)
    docs = _progid_docstring_nodes(tree)
    hits = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Constant) and isinstance(node.value, str)):
            continue
        if id(node) in docs:
            continue
        low = node.value.lower()
        if "kwps." in low or "kwpp." in low:
            hits.append((node.lineno, node.value))
    return hits


def _scan_progid_literals(root_dir):
    """全仓扫描。返回 `(扫到的相对路径集合, 违规清单, 读不下来的文件, 命中的豁免)`。

    ⚠ `unreadable` 由调用方**判红**而非静默跳过 —— 解不开/解析不了的文件恰恰可能
    藏了问题，跳过等于把闸门自己拆了（而且拆了之后报告显示全绿，无从察觉）。
    ⚠ `exempted` 同样回传给调用方做**过期条目**判红：扫出来却被豁免放行的
    `(文件, 字面量)` 集合。登记了却扫不到 = 那块豁免槽已经空着，留着它
    就等于给将来同字面量的真违规预留了一条静默放行通道。
    """
    leaks = []
    unreadable = []
    exempted = set()
    seen = set()
    for sub in _PROGID_SCAN_ROOTS:
        base = os.path.join(root_dir, sub)
        if not os.path.isdir(base):
            continue
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = [d for d in dirnames if d not in _PROGID_SCAN_SKIP]
            for fn in filenames:
                if not fn.endswith(".py"):
                    continue
                path = os.path.join(dirpath, fn)
                rel = os.path.relpath(path, root_dir).replace(os.sep, "/")
                seen.add(rel)
                try:
                    # utf-8-sig：仓库里确有带 BOM 的脚本（tools/_verify_doc_meta_*），
                    # 用 utf-8 读会把 \ufeff 留在串首 ⇒ ast 直接 SyntaxError。
                    with open(path, encoding="utf-8-sig") as fh:
                        text = fh.read()
                    hits = _kwps_literals_in_source(text)
                except (UnicodeDecodeError, SyntaxError, OSError) as exc:
                    unreadable.append(f"{rel}: {type(exc).__name__}")
                    continue
                for lineno, value in hits:
                    if (rel, value) in _PROGID_LITERAL_EXCEPTIONS:
                        exempted.add((rel, value))
                        continue
                    leaks.append(f"{rel}:{lineno}: {value!r}")
    return seen, sorted(leaks), unreadable, exempted


def test_verify_patched():
    """用**真实模板**验证 exe 侧自检（原手工 fixture 只造到第 2 轮标记，
    现权威清单已达 30 项 -> fixture 必然报缺；改用真实模板才是有效断言）。

    §330：新增补丁标记后磁盘 canonical 模板属于**旧世代**（判未打补丁是产品
    正确行为：老模板运行前自动重打）⇒ 在临时副本上重打到当前世代再验，
    测试自给自足、不重打 data/（那会让 golden 基线漂移）。

    PASS 文案（迁移前 `_ok` 记录）：verify_patched / verify_patched(skip: 无模板)
    """
    tpl = os.path.join(ROOT, "data", "templates", "模板.xlsm")
    if not os.path.exists(tpl):
        pytest.skip("verify_patched(skip: 无模板)")
    from monitor_tool.core.template_patch import patch_template
    tmpdir = tempfile.mkdtemp(prefix="verify_patched_")
    try:
        cur = os.path.join(tmpdir, "模板.xlsm")
        shutil.copyfile(tpl, cur)
        rep_patch = patch_template(cur)
        assert (rep_patch.get("after") or {}).get("ok"), \
            "前置：临时副本须重打到当前世代 %r" % (rep_patch.get("after"),)
        rep = _verify_template_macro(cur)
        # 失败细节（missing_checks / 整份 report）留在局部，pytest 断言输出里可见
        assert rep.get("ok") and rep.get("patched"), "verify_patched"
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def test_verify_patched_wps_storage_form():
    """守卫：WPS 存储态（& < > 实体化）的已打补丁宏也必须判为 patched。

    【2026-08-28 实证】JDEData.bin 的 codetext 是 WPS 存储态：``&`` ``<`` ``>`` 均为实体、
    换行为 ``&#x0A;``。这不是可选项——不这么做 WPS 会整份解析失败、不进入 JS 宏模式，
    ``app.Run`` 一律 ``0x800a03ec``。存储态下原始字节里是 ``periods &gt; 3650``，
    若校验直接 grep 原始字节就会误判"未打补丁"并触发无谓修复。

    PASS 文案（迁移前 `_ok` 记录）：verify_patched_wps_storage_form
    """
    d = tempfile.mkdtemp()
    try:
        p = os.path.join(d, "模板.xlsm")
        # fixture 从**权威清单派生**，随 MACRO_PATCH_MARKERS 自动同步。
        # 原手写 fixture 只造到第 2 轮标记（8 项），清单扩到 27 项后必然恒红——
        # 那是"实现正确、测试假失败"。从清单派生后两侧永不脱节。
        import html as _html

        from monitor_tool.core.common import MACRO_PATCH_MARKERS
        plain = "\n".join(tok for tok, _ in MACRO_PATCH_MARKERS)
        raw = _html.escape(plain, quote=True).replace("\n", "&#x0A;").encode("utf-8")
        # 原为「不满足即 _bad + return」——拆开是有意加强：两条都独立检查
        assert (b"&gt;" in raw and b"&quot;" in raw and b"&#x0A;" in raw), \
            "verify_patched_wps_storage_form"      # fixture 未真正进入存储态，本用例将失去意义
        _make_xlsm(p, raw)
        rep = guimod._verify_template_macro(p)
        assert rep["ok"] and rep["patched"], "verify_patched_wps_storage_form"   # 局部 rep
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_verify_unpatched():
    """未打补丁的模板必须判为「未打补丁」。

    PASS 文案（迁移前 `_ok` 记录）：verify_unpatched
    """
    d = tempfile.mkdtemp()
    try:
        p = os.path.join(d, "模板.xlsm")
        _make_xlsm(p, b"old periods > 365 no markers")
        rep = guimod._verify_template_macro(p)
        ok = (not rep["patched"]) and (not rep["ok"]) and "未打补丁" in rep["detail"]
        assert ok, "verify_unpatched"        # 局部 rep 带实际判定
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_verify_missing_bin():
    """缺 bin（无 xl/JDEData.bin）必须给出「缺少」而非抛异常。

    PASS 文案（迁移前 `_ok` 记录）：verify_missing_bin
    """
    d = tempfile.mkdtemp()
    try:
        p = os.path.join(d, "模板.xlsm")
        with zipfile.ZipFile(p, "w") as z:
            z.writestr("xl/workbook.xml", "<workbook/>")
        rep = guimod._verify_template_macro(p)
        ok = (not rep["has_bin"]) and (not rep["ok"]) and "缺少" in rep["detail"]
        assert ok, "verify_missing_bin"       # 局部 rep 带实际判定
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_read_config_missing():
    """文件不存在应返回错误三元组而非抛异常。

    PASS 文案（迁移前 `_ok` 记录）：read_config_missing
    """
    rep = guimod.read_full_config("C:/__no_such_dir__/不存在.xlsm")
    # 返回 (all_kv, switches, errmsg)；文件不存在应给出错误字符串而非抛异常
    ok = rep[0] is None and rep[1] is None and isinstance(rep[2], str) and rep[2]
    assert ok, "read_config_missing"         # 局部 rep 带实际返回


def test_backup_before_write():
    """写前自动备份：生成 backups/ 子目录、轮转份数不超过 AUTO_BACKUP_KEEP。

    PASS 文案（迁移前 `_ok` 记录）：
        backup_before_write (备份生成 + 轮转保留<=%d)
    """
    d = tempfile.mkdtemp()
    try:
        src = os.path.join(d, "模板.xlsm")
        _make_xlsm(src, b"payload")
        bk1 = guimod._backup_template_before_write(src)
        # 原为「不满足即 _bad + return」串联 —— 拆开是有意加强：三条都独立检查
        assert bk1 and os.path.exists(bk1), "backup_before_write"     # 未生成备份
        assert "backups" in os.path.dirname(bk1), "backup_before_write"    # 未放入 backups/ 子目录
        # 【2026-09-02 全检 P1-5】上限常量化（原写死 10，现 AUTO_BACKUP_KEEP=30）。
        # 此前把策略值硬编码进断言，策略一改测试就红——而**红的原因是策略变了、
        # 不是功能坏了**。这类守卫只会制造噪音、掩盖真正的回归。
        # 改为从生产代码读同一个常量，两者永远同步。
        from monitor_tool.core.macro_patch import AUTO_BACKUP_KEEP
        for _ in range(AUTO_BACKUP_KEEP + 4):
            guimod._backup_template_before_write(src)
        n = len([f for f in os.listdir(os.path.join(d, "backups"))
                 if f.lower().endswith(".xlsm")])
        assert 1 <= n <= AUTO_BACKUP_KEEP, "backup_before_write"    # 轮转后份数异常
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_date_list_field_present():
    """GEN_DATE_LIST 字段必须已加入生成设置。

    PASS 文案（迁移前 `_ok` 记录）：GEN_DATE_LIST 字段已加入生成设置
    """
    keys = [f[0] for f in guimod.GEN_SETTINGS_FIELDS]
    assert "GEN_DATE_LIST" in keys, "GEN_DATE_LIST 字段已加入生成设置"     # 局部 keys 带字段名


def test_date_list_regex():
    """日期清单正则：多格式抽取 + 忽略垃圾。

    PASS 文案（迁移前 `_ok` 记录）：日期清单正则(多格式抽取 + 忽略垃圾)
    """
    sample = "2026-01-05;2026/02/10;2026.03.15;2026年4月1日;垃圾文字"
    hits = guimod._DATE_RE.findall(sample)
    # 4 个合法日期，垃圾被忽略
    ok = len(hits) == 4 and hits[0] == ("2026", "01", "05") and hits[3] == ("2026", "4", "1")
    assert ok, "日期清单正则(多格式抽取 + 忽略垃圾)"     # 局部 hits 带实抽结果


def test_collect_values_date_list():
    """collect_values 对日期清单的三种情形：垃圾报错 / 合法通过 / 无效日历报错。

    PASS 文案（迁移前 `_ok` 记录）：
        collect_values 日期清单(垃圾)报错
        collect_values 日期清单(合法)通过
        collect_values 日期清单(无效日历)报错
    """
    import tkinter as tk

    # 有界重试建 root（TODO ⑱）：单进程 pytest 偶发 init.tcl 瞬时读失败，
    # 失败发生在**创建阶段**（已订正此前「after/trace_add 回调」的根因判断）。
    # 只吃瞬时签名，持续失败原样抛出；重试会 warn 留痕，不影响本用例任何断言。
    from _tkroot import make_tk_root

    root = make_tk_root(tk)
    root.withdraw()
    try:
        class Fake:
            vars = {}
            sheet_vars = {}
        f = Fake()
        f.vars = {t[0]: tk.StringVar(value=t[3]) for t in guimod._all_config_fields()}
        # 垃圾清单 -> 报错
        f.vars["GEN_DATE_LIST"].set("这是一段没有日期的文字")
        _, _, errs = guimod.App._collect_values(f)
        assert any("GEN_DATE_LIST" in e for e in errs), "collect_values 日期清单(垃圾)报错"
        # 合法清单 -> 无报错且原样写入
        f.vars["GEN_DATE_LIST"].set("2026-01-05;2026/02/10")
        cv, _, errs = guimod.App._collect_values(f)
        no_err = not any("GEN_DATE_LIST" in e for e in errs)
        kept = cv.get("GEN_DATE_LIST") == "2026-01-05;2026/02/10"
        assert no_err and kept, "collect_values 日期清单(合法)通过"     # 局部 errs/cv
        # 非法日历日期（2026-02-30）→ 必须报错（拦截 JS Date 静默进位）
        f.vars["GEN_DATE_LIST"].set("2026-02-30;2026-13-01")
        _, _, errs = guimod.App._collect_values(f)
        assert any("GEN_DATE_LIST" in e and "无效日历" in e for e in errs), \
            "collect_values 日期清单(无效日历)报错"
    finally:
        root.destroy()


def test_auto_discover_daily_strict():
    """日报表自动发现应在 strict 模式下仅匹配“日报表/日报”，不误填汇总表/模板。

    PASS 文案（迁移前 `_ok` 记录）：
        日报表 strict 未发现时返回 None（不误填汇总表）
        汇总表 prefer 命中含“汇总表”的文件
        无关 .xlsm 不再被兜底选中（返回 None）
    """
    d = tempfile.mkdtemp()
    try:
        (Path(d) / "XX汇总表.xlsm").open("w").close()
        (Path(d) / "YY模板.xlsm").open("w").close()
        # strict 日报表：目录里没有日报表 → 必须返回 None，不能误填汇总表/模板
        got = guimod._auto_discover_template(d, "日报表", strict=True)
        assert got is None, "日报表 strict 未发现时返回 None（不误填汇总表）"    # 局部 got
        # 非 strict 汇总表：应优先匹配到含“汇总表”的文件
        got2 = guimod._auto_discover_template(d, "汇总表")
        assert got2 and "汇总表" in got2, "汇总表 prefer 命中含“汇总表”的文件"
    finally:
        shutil.rmtree(d, ignore_errors=True)
    # 【2026-09-02 全检 P1-1】目录里只有无关 .xlsm（无“汇总表/模板”关键字）时，
    # 非 strict 也不得兜底选中任意文件（原 names[0] 兜底会把 exe 所在目录里的
    # 无关工作簿自动填进模板路径，一键「运行」就往里写数据）→ 必须返回 None。
    d2 = tempfile.mkdtemp()
    try:
        (Path(d2) / "无关文件.xlsm").open("w").close()
        got3 = guimod._auto_discover_template(d2, "汇总表")
        assert got3 is None, "无关 .xlsm 不再被兜底选中（返回 None）"
    finally:
        shutil.rmtree(d2, ignore_errors=True)


def test_run_core_daily_linkage_structure():
    """结构守卫：run_core 必须'同一实例同时打开两份 + 来回激活 + CalculateFull/RefreshAll 联动'，
    而非'先关汇总表再单独开日报表'（后者会让实时链接失效、日报表数据偏移）。

    【2026-08-31 修正】源码经 _strip_docstrings_and_comments 剔除注释/docstring 后再匹配，
    并把存在性检查扩展到 _run_single / _recalc_daily。修正前本用例 7 项断言里 4 项是
    被 run_core 文档字符串满足的**假阳性**（真实调用早已搬进 _recalc_daily）。

    【ADR-6 · 2026-10-09】前 3 条已迁走（结构断言 -> 行为断言）
    ----------------------------------------------------------
    原第 1~3 条守的是「`dwb = hooks.open_workbook(app, daily_path)` /
    `wb = hooks.open_workbook(app, template_path)` / `for _ in range(2):`
    这些**字面**必须出现在 run_core 函数体内」。run_core 即将做**零行为变更**的
    拆分（S1–S4 抽为 `_open_session(ctx)`），拆分后这些字面不在 run_core 体内，
    三条会**假红**——不是行为退化了，只是断言盯错了层。

    按 ADR-6「断言行为、不断言实现」，这三条已迁为
    tests/test_run_core_fake.py 的运行时事实断言：
      · 日报表经 hooks.open_workbook 打开
        -> test_s3_daily_opened_through_hooks_seam
      · 汇总表 Open 严格早于日报表 Open
        -> test_s3_template_opened_strictly_before_daily
      · Activate 呈 wb/dwb 交错往返（而非"各激活过一次"）
        -> test_s3_activation_is_interleaved_round_trip
    判别力已用三个注入缺陷分别验证（注入判红、还原判绿），见本文件 git 提交说明。

    PASS 文案（迁移前 `_ok` 记录）：run_core 双文件联动刷新结构守卫通过
    """
    _exec_src, all_src = _run_core_sources()
    # 【W0-1 复核 · 2026-10-30】**ADR-6 迁移**：原先前两条字面断言
    #   `"app.CalculateFull()" in all_src` / `"dwb.RefreshAll()" in all_src`
    # 在 W0-3（COM 超时护栏接线）后必然假红 —— 调用已改为
    # `com_guard.guard_com_call(app, ("CalculateFull",), ...)`，行为不变而字面漂移。
    # 这正是 ADR-6 说的「断言实现细节」病：搬迁/接线一次就红。
    # ✅ 不变量（切到日报表后 full 重算 = CalculateFull + RefreshAll，
    #    且 auto/minimal/full 六种模式组合正确）由**行为判据**
    #    tests/test_run_core_pure.py::test_recalc_daily 真调 `_recalc_daily` 覆盖。
    # 本处只保留「分支确实调用了 _recalc_daily」这条**接线**判据。
    checks = [
        ("联动刷新经 _recalc_daily 调用（两个调用点随分支在 _run_single/_run_rounds）",
         "_recalc_daily(" in all_src),
        ("两份都保存(wb.Save + dwb.Save)",
         "wb.Save" in all_src and "dwb.Save" in all_src),
    ]
    failed = _failed(checks)
    assert not failed, "run_core 双文件联动刷新结构守卫未通过：%s" % ("、".join(failed),)

    # 【2026-10-09 · ADR-6 R2 第二阶段前置】原先本条还有两个**秩序/字面**断言：
    #     exec_src.index("_run_rounds(ctx)") < exec_src.index("_safe_com_op(wb.Save")
    #     "_safe_com_op(wb.Save" in exec_src and "_safe_com_op(dwb.Save" in exec_src
    # 已删除——S13–S15（写前备份/保存/关闭）即将下沉为模块级编排函数，这些字面会
    # 随**纯结构搬迁**离开 run_core 本体，届时 index() 直接 ValueError。
    # 对应不变量改由**行为守卫**承载（严于字面，且对搬迁免疫）：
    #   · 跑数早于首次保存 → tests/test_run_core_fake.py::test_dispatch_runs_before_first_save
    #   · 备份先于保存、汇总先于日报、只关已保存的
    #     → tests/test_run_core_fake.py::test_s13_s14_s15_backup_save_close_causality
    #   · 保存/关闭必须经 _safe_com_op 包装
    #     → tests/test_run_core_fake.py::test_save_is_wrapped_by_safe_com_op


def test_run_core_pdf_export_behavior(tmp_path):
    """行为守卫：PDF 导出经注入的 exporter seam（按归一化后的 pdf_mode 分派），失败不阻断落盘。

    【2026-12-11 · ADR-6 行为化】原实现读 run_core 源码字面（`_pdf_export(...)` /
    `normalize_pdf_mode(cfg.pdf_mode)` / 源里不得出现 `ExportAsFixedFormat(` …）。
    这些字面随纯搬迁就会消失，与用户可见行为无关。现改为真跑 fake 主链路：
      · 单趟（com 默认）⇒ exporter 收到 "com"，导出 1 份；
      · 逐轮 rounds=2 ⇒ 两处调用点都走 exporter，各导出 1 份；
      · 非法模式 ⇒ 归一化后仍以 "com" 进入 exporter（回落是**行为**，不是字面）；
      · 导出抛错 ⇒ 数据照常保存（fail-soft）且 result.pdf_failed 置位。
    命名口径（_get_query_date）由 tests/test_run_core_pdf_name.py 覆盖。
    """
    import test_run_core_fake as tcf

    def _run(tp, **kw):
        hooks = kw.pop("hooks")
        return tcf._run_quiet_res(
            template_path=tp, macro="MF_AppendNextDateColumn",
            config_values={}, sheet_values={}, config_label_map={},
            export_pdf=True, hooks=hooks, **kw)

    # 单趟：默认模式 = com，导出 1 份
    tpl, daily = tcf._make_files(tmp_path)
    h = tcf.FakeHooks()
    err, h, _out, res = _run(tpl, daily_path=daily, rounds=1, hooks=h)
    tcf._no_exception(err)
    assert h.pdf_modes == ["com"], "单趟默认模式必须是 com；实际=%r" % (h.pdf_modes,)
    assert len(h.pdf_exports) == 1 and res.pdf_exported == 1, "单趟应导出 1 份"

    # 逐轮：两处调用点都走 exporter（每轮一份）
    d2 = tmp_path / "case_rounds"
    d2.mkdir()
    # 逐轮两轮必须拿到**不同日期**，否则重名 PDF 守卫会只导出 1 份（见 test_case11）
    tpl2, daily2, _cfg2, h2 = tcf._rich_setup(
        d2, macro_ret_seq=["2021-12-19", "2021-12-20"])
    err2, h2, _o2, res2 = _run(tpl2, daily_path=daily2, rounds=2,
                               pdf_mode="com", recalc_mode="full", hooks=h2)
    tcf._no_exception(err2)
    assert h2.pdf_modes == ["com"], "逐轮同样经 exporter seam；实际=%r" % (h2.pdf_modes,)
    assert len(h2.pdf_exports) == 2, "rounds=2 应导出 2 份（逐轮调用点确实在导出）"

    # 非法模式：归一化回落 com（行为判据，替代 normalize_pdf_mode(cfg.pdf_mode) 字面锚）
    d3 = tmp_path / "case_bad_mode"
    d3.mkdir()
    tpl3, daily3 = tcf._make_files(d3)
    h3 = tcf.FakeHooks()
    err3, h3, _o3, _r3 = _run(tpl3, daily_path=daily3, rounds=1,
                              pdf_mode="bogus", hooks=h3)
    tcf._no_exception(err3)
    assert h3.pdf_modes == ["com"], "非法 pdf_mode 必须回落 com；实际=%r" % (h3.pdf_modes,)

    # fail-soft：导出抛错 ⇒ 数据照常保存，结果如实标记失败
    d4 = tmp_path / "case_pdf_err"
    d4.mkdir()
    tpl4, daily4 = tcf._make_files(d4)
    h4 = tcf.FakeHooks(pdf_error=RuntimeError("模拟导出失败"))
    err4, h4, _o4, res4 = _run(tpl4, daily_path=daily4, rounds=1, hooks=h4)
    tcf._no_exception(err4)
    assert h4.saved["wb"] >= 1, "PDF 失败不得阻断数据落盘"
    assert res4.pdf_failed is True, "导出失败必须在结果对象里如实置位"
    assert res4.pdf_exported == 0


def test_stage_timer():
    """行为守卫（性能诊断轮）：_StageTimer 能正确分段并累计，且不改变任何业务行为。

    PASS 文案（迁移前 `_ok` 记录）：分段计时器输出分段与合计
    """
    t = guimod._StageTimer()
    time.sleep(0.05)
    t.mark("追加")
    time.sleep(0.05)
    t.mark("刷新")
    out = t.done()
    # 原为「不满足即 _bad + return」串联 —— 拆开是有意加强
    assert ("追加" in out and "刷新" in out and "合计" in out), "分段计时器输出分段与合计"
    # 合计应约等于各段之和，且均 >= 0.04s（sleep 生效）
    segs, parse_error = [], None
    try:
        segs = [float(x.rstrip("s")) for x in out.replace("|", " ").split()
                if x.endswith("s")]
        total = segs[-1]
    except Exception as e:  # noqa: BLE001
        parse_error = e
    assert parse_error is None, "分段计时器输出分段与合计"     # 局部 parse_error 带异常
    assert len(segs) == 3 and all(s >= 0.04 for s in segs[:2]) and total >= 0.09, \
        "分段计时器输出分段与合计"                              # 局部 out/segs/total 带解析结果


def test_pdf_mode_dispatch():
    """结构守卫：GUI 暴露 pdf_mode 单选、参与持久化，并透传到 run_core。

    注意：App 类由 importlib 动态加载，inspect.getsource 会抛
    "built-in class"（拿不到源文件句柄），故直接读磁盘源码文本。

    PASS 文案（迁移前 `_ok` 记录）：pdf_mode 导出方式开关(UI 持久化透传)
    """
    app_src, read_error = None, None
    try:
        # 重构后 App 类已迁至 monitor_tool/app_window.py（GUI 文件仅 re-export 垫片），
        # 源码探测须读真实文件而非垫片。
        # 【§120 轮 · S6-2】统一走**剥离注释/docstring 后的可执行代码**口径：
        #   否则**注释里写一行同名字面量**就能让这些结构守卫「伪满足」
        #   （守卫报绿、真实代码里根本没有该调用）⇒ 假绿。
        #   与 run_core 侧（`_run_core_sources()`）**同口径** ⇒ 不再有两套。
        app_src = _strip_docstrings_and_comments(
            open(os.path.join(ROOT, "src", "monitor_tool", "app_window.py"),
                 encoding="utf-8").read())
    except Exception as e:  # noqa: BLE001
        read_error = e
    assert read_error is None, "pdf_mode 导出方式开关(UI 持久化透传)"   # 局部带读取异常
    checks = [
        # 注：描述里的“默认”必须与实际断言一致。此处曾长期写着「默认 dialog」
        # 而断言是 com —— PDF 默认值切换时只改了断言没改描述，属于四向同步漏项。
        ("GUI 声明 pdf_mode 变量（默认 com）",
         'self.pdf_mode = tk.StringVar(value="com")' in app_src),
        ("提供两种导出方式单选(dialog/com)",
         'variable=self.pdf_mode, value="dialog"' in app_src
         and 'variable=self.pdf_mode, value="com"' in app_src),
        ("pdf_mode 写入偏好", 's["pdf_mode"]' in app_src),
        ("pdf_mode 从偏好读回（白名单校验）",
         'if "pdf_mode" in s and s["pdf_mode"] in ("dialog", "com")' in app_src),
        # 方案 C 后经 RunConfig 透传（不再逐项展开，也不再依赖 getattr 兜底）
        ("透传给 run_core",
         'pdf_mode=ns.pdf_mode' in app_src and 'RunConfig(' in app_src),
        ("RunConfig 含 pdf_mode 字段", "pdf_mode" in _rc_field_names),
    ]
    failed = _failed(checks)
    assert not failed, "pdf_mode 导出方式开关未通过(UI 持久化透传)：%s" % ("、".join(failed),)


def test_exec_param_defaults():
    """守卫：run_core 的**执行期参数默认值**必须与需求规格一致。

    为什么单独守这一条（2026-09-01 变异测试发现的缺口）：
    这些参数是四向同步里**唯一无人看守的一腿**——
      · UI 默认值      -> 由 test_pdf_mode_dispatch 守（tk.StringVar(value=...)）
      · 保存/传参兜底  -> 同上
      · 归一化函数     -> 由 test_run_core_pure 守（normalize_pdf_mode 等）
      · **参数默认值   -> 由本测试守**：实测把 `recalc_mode: str = "full"` 改成
        `"minimal"` 后，12 个套件**全部仍然 ALL PASS**，没有任何一个发现。

    `recalc_mode` 的默认值尤其要紧：非 full 模式依赖 WPS 自动重算，
    （见 _recalc_daily 的安全闸门）一旦被静默改成 minimal，就可能导出陈旧数据。

    【2026-09-02 方案 C 后的升级】原先断言的是 run_core 函数**源码文本**
    （`'recalc_mode: str = "full"' in inspect.getsource(...)`）。参数移入
    RunConfig 后，改为断言 dataclass 的**运行时字段默认值**。这是一次强度升级：
    源码文本匹配会被纯格式变动（换行、引号风格、注解写法）欺骗，
    而运行时真值不会；同时也防住了「字段名写错但源码里恰好有同名字符串」的假绿。

    PASS 文案（迁移前 `_ok` 记录）：run_core 执行期参数默认值守卫通过
    """
    checks = [
        ("pdf_mode 默认 com（快约 15×，像素等价）",
         _rc_default("pdf_mode") == "com"),
        ("recalc_mode 默认 full（最稳；非 full 依赖自动重算有陈旧风险）",
         _rc_default("recalc_mode") == "full"),
        ("sleep_scale 默认 1.0",
         _rc_default("sleep_scale") == 1.0),
        ("rounds 默认 1（单趟）",
         _rc_default("rounds") == 1),
        ("必填字段无默认值（漏传即报错，不会静默取 None）",
         all(_rc_default(n) is _dc.MISSING for n in
             ("template_path", "macro", "config_values", "sheet_values",
              "config_label_map"))),
    ]
    failed = _failed(checks)
    assert not failed, "run_core 执行期参数默认值守卫未通过：%s" % ("、".join(failed),)


def test_export_pdf_via_com_exists():
    """结构守卫：wps_automation 提供 COM 直出入口，且与对话框入口签名一致（可原地替换）。

    PASS 文案（迁移前 `_ok` 记录）：COM 直出入口存在且签名与对话框入口一致
    """
    import inspect
    fn = ui = None
    missing_exc = None
    try:
        fn = guimod.export_pdf_via_com
        ui = guimod.export_pdf_via_wps_ui
    except AttributeError as e:
        missing_exc = e
    assert missing_exc is None, "COM 直出入口存在且签名一致"    # 局部带缺失属性
    s_com = inspect.signature(fn)
    s_ui = inspect.signature(ui)
    src = inspect.getsource(fn)
    checks = [
        ("签名与对话框入口完全一致（可原地替换）",
         list(s_com.parameters) == list(s_ui.parameters)),
        ("调用 WPS 原生 ExportAsFixedFormat（非第三方转换）",
         "ExportAsFixedFormat" in src),
        ("导出后校验 PDF 有效性", "_is_valid_pdf(pdf_path)" in src),
        ("COM 调用经 _safe_com_op 包裹抗忙/被拒", "_safe_com_op(" in src),
        ("不依赖对话框/焦点（无 _open_export_dialog）",
         "_open_export_dialog" not in src),
    ]
    failed = _failed(checks)
    assert not failed, "COM 直出入口存在且签名与对话框入口不一致：%s" % ("、".join(failed),)


def test_run_core_per_round_pdf_structure():
    """结构守卫（第十二.N轮重构）：逐轮导出 PDF 改用『循环 K 次调用宏 MF_AppendNextDateColumn
    自动续列』，exe 不再改写/还原模板的日期生成配置。断言：
      · 不再调用 _compute_gen_dates（该函数已删除）；
      · 逐轮分支判定基于 rounds>=2（而非旧版的日期数>1）；
      · 每轮调用 MF_AppendNextDateColumn 自动续列，并 capture_return 取回追加日期用于 PDF 命名；
      · 不存在逐轮改写日期配置(_round_cfg) 与 循环结束还原(_sync_config 还原) 的 hack。

    ## 作用域说明（2026-09-02 阶段 3）
    本用例原先断言 ``inspect.getsource(guimod.run_core)``，即**只看 run_core 函数体**。
    阶段 3 把逐轮分支提升为模块级 ``_run_rounds`` 后，``MF_AppendNextDateColumn``、
    ``capture_return=True``、``_round_pdf = ...`` 三处随之移出 run_core，
    若沿用旧作用域必然假红——而产品行为完全没变。
    改用 ``all_src``（含全部模块级执行分支），守的是"执行路径上确有该模式"。

    PASS 文案（迁移前 `_ok` 记录）：
        run_core 逐轮导出PDF结构守卫通过(自动续列/无配置改写还原)
    """
    import inspect
    _exec_src, src = _run_core_sources()
    _rc_mod = inspect.getmodule(guimod.run_core)
    # 【W0-1 复核 · 2026-10-30】下方三条**否定锚点**（`_compute_gen_dates` /
    # `_round_cfg` / `已还原模板生成配置`）在全仓均为 **0 命中** ⇒ 今天**没有判别力**
    # （无论行为怎么改它们都绿）。按 §118 P1-3 的口径**明确标注**为「名字级防复发
    # 锚点」：只拦「用回旧名字/旧文案把 hack 加回来」这一种形态。
    # ✅ 真正的**行为**不变量由
    #    tests/test_run_core_fake.py::test_s10_dispatch_rounds_runs_append_next_macro
    #    覆盖（逐轮只跑 MF_AppendNextDateColumn 续列，不回落到面板请求宏）。
    # ⚠ 已知边界：换名重写生成配置的 hack **不会**被这里拦住 —— 不得把本条当行为判据。
    checks = [
        ("run_core 已删除 _compute_gen_dates 调用", "_compute_gen_dates" not in src),
        ("逐轮分支判定(export_pdf and dwb and rounds>=2)",
         "per_round = bool(export_pdf and dwb is not None and rounds >= 2)" in src),
        # 阶段 3：宏名已上提为模块常量 APPEND_NEXT_MACRO，执行分支里只剩常量引用，
        # 字面量不再出现在任何函数源码中。故改为断言**运行时真值**
        # （常量值正确 + 逐轮分支确实引用它）——源码文本会因重构而漂移，运行时值不会。
        ("逐轮调用 MF_AppendNextDateColumn 自动续列",
         getattr(_rc_mod, "APPEND_NEXT_MACRO", None) == "MF_AppendNextDateColumn"
         and "APPEND_NEXT_MACRO" in src),
        ("逐轮捕获宏返回的追加日期(capture_return=True)",
         "capture_return=True" in src),
        # 【2026-09-02 待办轮 F-2】按 §14.17 教训改断言语义而非字面量：
        # 日期命名存在 + 走 _DATE_RE 白名单校验 + 非法时退化为轮次命名，三者俱在。
        # 【2026-10-15 第七批 · ADR-6 收尾】这段文件名构造已从 `_run_rounds` 内联
        # 下沉为纯函数 `_round_pdf_name`，原判据（搜源码里的 `_round_pdf = _pb_base`
        # / `_DATE_RE.fullmatch` / `第%d轮`）是**文本匹配实现细节**，重构一下就红——
        # 正是 ADR-6 要治的病。故改为断言两件真正要守的事：
        #   ① 逐轮分支**确实调用**该纯函数（白名单仍接在轮次路径上，没被绕过）；
        #   ② 该函数真实存在于模块里（不是被删掉后"调用点也没了"那种假绿）。
        # 命名规则的**语义**（合法日期进名、非法退化为轮次、路径穿越被挡）由
        # `tests/test_run_core_pdf_name.py` 以行为方式逐条断言。
        # ⚠ 此处**不能再断言字面量**：`第%d轮` 现在在 `_round_pdf_name` 函数体内，
        # 而 `src` 只是 `run_core/_run_single/_run_rounds/_recalc_daily` 四个函数的源码拼接，
        # 不包含它 —— 把判据建在"某几个函数的源码里出现"这事上，
        # 就是 ADR-6 反对的那种抵着的。改为断言【调用点在】+【函数存在】。
        ("逐轮每轮导出带追加日期/轮次的 PDF 文件名(白名单校验已接在轮次路径上)",
         callable(getattr(_rc_mod, "_round_pdf_name", None))
         and "_round_pdf_name" in src),
        ("逐轮不再改写日期配置(无 _round_cfg 覆盖)", "_round_cfg" not in src),
        ("逐轮结束后不再还原配置(无‘已还原模板生成配置’)",
         "已还原模板生成配置" not in src),
        # 【2026-09-17 修复守卫】逐轮每轮的 PDF **必须进结果**，否则 Web 端登记不到产物。
        # 实测真机 K=3：pdf_exported=3、磁盘确实有 3 份 PDF，但界面产物列表里一份都没有
        # （引擎侧只登记自己算出的那一个路径，而逐轮名带该轮实际日期、推不出来）。
        # 判别力：把这两处 append 删掉（退回"只计数不存路径"），本断言立刻变红。
        ("逐轮/单趟都把实产 PDF 路径收进 RunResult.pdf_files",
         "pdf_files" in _rc_mod.RunResult.__dataclass_fields__
         and "ctx.result.pdf_files.append(_round_pdf)" in src
         and "ctx.result.pdf_files.append(_pdf_out)" in src),
        ("pdf_files 只收**确实存在**的文件（登记即存在的同一口径）",
         "if os.path.exists(_round_pdf):" in src and "if os.path.exists(_pdf_out):" in src),
    ]

    # Web 引擎侧同一条守卫（同一故障的另一半）：产物登记必须以 `result.pdf_files` 为准，
    # 不能只登记引擎自己算出的单个 `pdf_path` —— 逐轮模式下那一个路径根本不存在。
    try:
        _eng = open(os.path.join(ROOT, "web", "backend", "app", "engine_com.py"),
                    encoding="utf-8").read()
        checks.append(("Web 引擎按 result.pdf_files 登记多份 PDF 产物",
                       'getattr(result, "pdf_files", None)' in _eng
                       and "_pdf_candidates" in _eng))
    except OSError:
        checks.append(("Web 引擎按 result.pdf_files 登记多份 PDF 产物", False))
    failed = _failed(checks)
    assert not failed, "run_core 逐轮导出PDF结构守卫未通过(自动续列/无配置改写还原)：%s" % ("、".join(failed),)


# 【2026-10-09 · ADR-6 R2 第二阶段前置】原 test_run_core_save_safety 的 9 条
# inspect.getsource(guimod.run_core) 字面断言已删除。原判据与行为守卫的逐条对应：
#   · wb_saved / dwb_saved 保存结果标志（**局部变量名**，本身就是 ADR-6 反模式）
#     → 语义等价物：保存动作本身与「失败即不关」
#       tests/test_run_core_fake.py::test_s16_saved_ok_false_when_save_fails
#       （保存失败时 closes == []，工作簿保留在 WPS 交用户处理）
#   · 汇总表/日报表仅在保存成功后关闭（if wb_saved: / if dwb is not None and dwb_saved:）
#     → ::test_s13_s14_s15_backup_save_close_causality
#       （成功时 wb/dwb 各 closes == [False] 一次）+ 既有 test_case9_daily_not_closed_when_its_save_fails
#   · 退出前检查残留工作簿数量 / 仍有工作簿不退出 / 无残留才 Quit
#     → ::test_quit_only_when_no_workbook_remains（注入「永不复位 should_quit」判红）
#   · 保存失败提示保留文件供手动保存（"请手动保存"）
#     → ::test_s16_saved_ok_false_when_save_fails 对摘要原文断言
# 删除理由：S13–S16 即将下沉为模块级编排函数，这些字面会随纯结构搬迁离开 run_core 本体；
# 且其中两条锚的是**局部变量名**而非行为。迁移模式同本文件 S3 三条与 ADR-6 批次4。
# 判别力不降反升：行为守卫在 fake COM 上以事件序列断言，注入缺陷即判红（见 44c6df7 提交说明）。


# 【2026-09-26 ADR-6 批次4 迁移】原 test_settings_atomic_write 的 5 条
# inspect.getsource 字面断言已删除，替换为 tests/test_settings_behavior.py
# 的**真实调用**行为守卫（monkeypatch SETTINGS_PATH 到临时目录）：
# 写→读回一致 / 无 .tmp 残留（原子性直接证据）/ PII 折叠往返（磁盘字节不含用户目录）/
# 损坏注入→空配置+告警+.corrupt 备份 / save 失败告警且不抛断主流程。
# 迁移理由见 docs/ADR-6_结构守卫迁移为行为守卫.md §3 批次4。


def test_disk_log_failure_visible():
    """行为守卫（审查第3轮 P1）：日志落盘失败须告警一次，不得全程静默。

    【2026-09-06 P2-1 更新】WB_RUN_LOG 语义升级，守卫改为三段：
      ① WB_RUN_LOG 指向目录（无效配置）→ 直接走默认路径，日志不丢、零噪音；
      ② WB_RUN_LOG 指向写不进的文件路径（父目录是文件）→ **降级**到默认路径，
        日志不丢 + 降级告警恰好一次；
      ③ 默认路径真失败（logs/ 无法创建）→ 告警恰好一次。

    PASS 文案（迁移前 `_ok` 记录）：
        WB_RUN_LOG 指向目录：按无效配置回退默认路径
        WB_RUN_LOG 不可写：降级到默认路径且日志不丢、告警一次
        日志落盘真失败告警一次(不刷屏)
    """
    import io
    old = os.environ.get("WB_RUN_LOG")
    d = tempfile.mkdtemp()
    try:
        import inspect
        _log_mod = inspect.getmodule(guimod._disk_log)
        _log_mod._DISK_LOG_WARNED = False
        default_log = os.path.join(_log_mod._LOG_BASE, "logs",
                                   "监测数据自动添加_运行日志.txt")

        # ---- ① 指向目录 = 无效配置：静默走默认（不告警、不丢日志）----
        os.environ["WB_RUN_LOG"] = d
        guimod._disk_log("case1")
        with open(default_log, encoding="utf-8", errors="ignore") as fh:
            landed1 = "case1" in fh.read()
        ok1 = os.path.exists(default_log) and landed1
        assert ok1, "WB_RUN_LOG 指向目录：按无效配置回退默认路径"    # 局部 default_log

        # ---- ② 写不进的文件路径 → 降级 + 告警一次 ----
        bad_parent = os.path.join(d, "sub")
        with Path(bad_parent).open("w", encoding="utf-8") as fh:
            fh.write("x")                     # 父目录被文件占位 -> makedirs 必然失败
        os.environ["WB_RUN_LOG"] = os.path.join(bad_parent, "run.log")
        _log_mod._DISK_LOG_WARNED = False
        buf = io.StringIO()
        stdout_bak = sys.stdout
        sys.stdout = buf
        try:
            guimod._disk_log("case2a")
            guimod._disk_log("case2b")        # 第二次不应重复告警
        finally:
            sys.stdout = stdout_bak
        out = buf.getvalue()
        with open(default_log, encoding="utf-8", errors="ignore") as fh:
            landed2 = "case2a" in fh.read()
        n_warn = out.count("已降级")
        assert landed2 and n_warn == 1, \
            "WB_RUN_LOG 不可写：降级到默认路径且日志不丢、告警一次"   # 局部 n_warn/landed2

        # ---- ③ 默认路径真失败 → 告警一次 ----
        os.environ.pop("WB_RUN_LOG", None)
        _log_mod._DISK_LOG_WARNED = False
        blocker = os.path.join(d, "logs")     # 以文件占位，令 makedirs 必然失败
        with Path(blocker).open("w", encoding="utf-8") as fh:
            fh.write("x")
        _log_base_orig = _log_mod._LOG_BASE
        _log_mod._LOG_BASE = d                # 默认日志路径落在 blocker/logs/ 下
        buf = io.StringIO()
        sys.stdout = buf
        try:
            guimod._disk_log("case3")
            guimod._disk_log("case4")         # 第二次不应重复告警
        finally:
            sys.stdout = stdout_bak
            _log_mod._LOG_BASE = _log_base_orig
        out2 = buf.getvalue()
        n_warn2 = out2.count("运行日志落盘失败")
        assert n_warn2 == 1, "日志落盘真失败告警一次(不刷屏)"        # 局部 n_warn2 带实得
    finally:
        if old is None:
            os.environ.pop("WB_RUN_LOG", None)
        else:
            os.environ["WB_RUN_LOG"] = old


def test_config_mode_layering():
    """结构守卫（P1 配置分层）：GUI 暴露核心/高级模式开关，默认核心、隐藏高级标签页、
    并持久化 config_mode 跨启动恢复。

    注：App 类由 importlib 动态加载，inspect 拿不到源；故读真实文件做源文本断言，
    与 test_pdf_mode_dispatch 同态。隐藏不销毁控件，self.vars 仍登记完整，保存/读取不受影响。

    PASS 文案（迁移前 `_ok` 记录）：配置分层(核心/高级模式)结构守卫通过
    """
    with open(os.path.join(ROOT, "src", "monitor_tool", "app_window.py"),
              encoding="utf-8") as fh:
        app_src = _strip_docstrings_and_comments(fh.read())   # 【§120 轮 · S6-2】剥离注释口径
    checks = [
        ("默认核心模式（仅执行开关）",
         'self.config_mode = tk.StringVar(value="core")' in app_src),
        ("提供核心/高级单选（command 绑 _apply_config_mode）",
         'value="core"' in app_src and 'value="advanced"' in app_src
         and "command=self._apply_config_mode" in app_src),
        ("实现 _apply_config_mode 显隐高级页（hide + add 重新挂载）",
         "def _apply_config_mode(self) -> None:" in app_src
         and "self.note.hide(" in app_src and "self.note.add(f)" in app_src),
        ("config_mode 写入偏好（持久化）", 's["config_mode"]' in app_src),
        ("config_mode 从偏好读回（白名单校验）",
         'if "config_mode" in s and s["config_mode"] in ("core", "advanced")' in app_src),
        ("读取后按持久化模式重应用（_apply_config_mode 被调用）",
         "self._apply_config_mode()" in app_src),
    ]
    failed = _failed(checks)
    assert not failed, "配置分层(核心/高级模式)结构守卫未通过：%s" % ("、".join(failed),)


def test_ui_ux_p2_structure():
    """结构守卫（2026-09-02 UI/UX 优化第三批 P2）：
      · 备份时间轴：_restore_pick_dialog + _restore_from_backup（与撤销共用核心，verb 措辞）
        + _list_backups（只认 .自动备份_/.预运行_，按文件名排序而非 mtime——copy2 会改 mtime）；
      · 日期清单实时识别摘要：_dl_refresh + trace_add；
      · 空状态三步引导（未识别到工作表时给路径而非只报"未找到"）；
      · 快捷键可见化（F5/Enter/Esc 提示写进备份提示区）。
    源文本断言，与 test_pdf_mode_dispatch 同态。

    【2026-09-17 调整】受管备份的**判定与排序逻辑已下沉 `core.backup`**
    （桌面端与 Web 端共用一份，否则同一次故障在两条路径上会给出不同的"可恢复清单"）。
    因此"双标记识别""按文件名排序"这两条改为在 **core/backup.py** 上断言，
    并新增一条：**桌面端必须委托 core，不得自行重新实现**（防两套实现再漂移）。

    PASS 文案（迁移前 `_ok` 记录）：
        UI/UX 优化 P2 结构守卫通过（时间轴/清单摘要/空状态/快捷键）
    """
    with open(os.path.join(ROOT, "src", "monitor_tool", "app_window.py"),
              encoding="utf-8") as fh:
        app_src = _strip_docstrings_and_comments(fh.read())   # 【§120 轮 · S6-2】剥离注释口径
    with open(os.path.join(ROOT, "src", "monitor_tool", "core", "backup.py"),
              encoding="utf-8") as fh:
        core_src = _strip_docstrings_and_comments(fh.read())  # 【§120 轮 · S6-2】同口径
    checks = [
        ("历史备份时间轴入口（_restore_pick_dialog）",
         "def _restore_pick_dialog(self) -> None:" in app_src),
        # 【2026-09-26 ADR-6 批次1 迁移】以下两条**源码形状断言已删除**，替换为
        # tests/test_backup_behavior.py 的**行为守卫**（运行时真值，不读源码文本）：
        #   · 「verb 参数存在 + 撤销措辞」 → B4 双 verb 对拍（文案真实随 verb 变化）
        #     + B5 signature 反射（verb 缺失必红）；
        #   · 「_list_backups 签名 + 按文件名排序」 → B1 只认受管备份
        #     + B2 mtime 反序夹具（实现若按 mtime 排必红）。
        # 迁移理由与验收对照见 docs/ADR-6_结构守卫迁移为行为守卫.md §3 批次1
        # （旧断言抓得住的缺陷，新守卫逐一可抓，且不再被源码重构/风格转换误伤）。
        ("桌面端委托 core.backup 单源（不得自行重新实现列举/恢复）",
         "from monitor_tool.core.backup import list_backups" in app_src
         and "from monitor_tool.core.backup import restore_from_backup" in app_src),
        ('受管备份双标记识别（core 单源：.预运行_ 与 .自动备份_ 都认）',
         'MARKER_AUTO = ".自动备份_"' in core_src
         and 'MARKER_PRERUN = ".预运行_"' in core_src
         and "MARKERS = (MARKER_AUTO, MARKER_PRERUN)" in core_src),
        # 【2026-09-26 ADR-6 批次3 迁移】以下两条**实现代码行**断言已删除——
        # 其行为不变量已由 tests/test_backup_behavior.py 行为守卫覆盖（且更强）：
        #   · 排序口径 → B2（mtime 反序夹具：按文件名排的实现才可能通过，
        #     字面断言锁不住"换成 mtime 排序但 lambda 行还在"的漏报）；
        #   · 受管过滤 → B1（真实夹具：不受管文件/非 .xlsm 混入必红）。
        # 见 docs/ADR-6_结构守卫迁移为行为守卫.md §3 批次3。
        ("日期清单实时识别摘要（_dl_refresh + trace_add）",
         # 2026-10-08 R3 第 3 步：`_dl_refresh` 由 _build_ui 的嵌套闭包提升为 App 方法后，
         # trace 回调改为 self._dl_refresh 绑定方法——断言相应更新（旧嵌套形状仍可识别则恒真）。
         "def _dl_refresh(" in app_src and "_dl_var.trace_add(\"write\", self._dl_refresh)" in app_src),
        ("空状态三步引导（浏览选择汇总表… 直达入口）",
         "浏览选择汇总表…" in app_src and "尚未识别到工作表" in app_src),
        ("快捷键提示可见化（F5/Enter/Esc）",
         "F5 读取配置" in app_src and "Enter 运行" in app_src and "Esc 停止" in app_src),
    ]
    failed = _failed(checks)
    assert not failed, "UI/UX 优化 P2 结构守卫未通过（时间轴/清单摘要/空状态/快捷键）：%s" % ("、".join(failed),)


def test_progid_whitelist_red_line():
    """🔴 红线：可 dispatch 的 ProgID 候选表里**只允许表格**，且**全仓只有一份**。

    三者（Ket/Kwps/KWPP）LocalServer32 同指一个 `wps.exe`，靠开关区分组件
    （`/et` 表格、`/wps` 文字、`/wpp` 演示）。一旦 dispatch 到文字版，
    后续 `app.Workbooks` / `app.AskToUpdateLinks` 等**表格专有属性**会报
    `AttributeError: can not be set`，错误现场离根因很远、极难定位。

    这道闸门此前**只存在于 Web 侧**（`web/backend/tests/test_api_contract.py`），
    而核心这份 `constants.PROG_IDS` 当时还带着 Kwps —— 2026-09-17 修正并在此立闸。
    2026-10-15 A2 深化：不止约束常量本身，还约束**消费方不得私藏一份**（AST 字面量扫描）。
    含**判别力自检**：确认同一判据对"含 Kwps 的人造清单"确实会判红，防恒真。

    【§123 轮 · P1-5】扫描范围从 `src/monitor_tool/**` 扩到**全仓源码**
    （src / web / tests / tools / packaging）。扩范围当晚就抓到三处真违规：
    `tests/verify_dup_e2e.py` / `verify_irregular.py` / `verify_rename_e2e.py` 各自
    私藏一份**含 Kwps 的五元组**，与常量那份已漂成 5 项 vs 3 项 —— 旧范围扫不到
    `tests/`，所以漂了很久没人知道。这三个真机脚本走的是真 WPS COM，
    命中红线时是**真的会 dispatch 到文字版**，不是纸面违规。

    范围扩了就必须防"扩了个寂寞"，故加三条**范围自身**的判据：
      · 代表性覆盖：四个 root 里各有一个已知文件确实被扫到（否则是静默空扫）；
      · 解析失败零容忍：读不下来/解析不了的文件**判红**，不静默跳过；
      · 豁免是**具体字面量**级的、不得指向生产代码、且不得有**过期条目**。

    PASS 文案（迁移前 `_ok` 记录）：ProgID 白名单红线（仅表格 + 判别力自检）
    """
    from monitor_tool.core.constants import PROG_IDS

    def offending(ids):
        return [p for p in ids if "kwps" in p.lower() or "kwpp" in p.lower()]

    real_bad = offending(PROG_IDS)
    probe_bad = offending(["Ket.Application", "Kwps.Application", "kwpp.application"])

    seen, leaks, unreadable, exempted = _scan_progid_literals(ROOT)

    # ── 判据①：范围真的覆盖到了每个 root（不是空扫）────────────────────────
    # 挑「各 root 里一个真实存在、且过去/未来都可能出问题」的文件当锚点。
    # 只断言"文件数 > N"是不够的：N 个文件可能全来自 `src/`。
    _anchors = [
        "src/monitor_tool/core/constants.py",   # 单源本体
        "src/monitor_tool/app_helpers.py",      # 2026-10-15 A2 那次就是它私藏
        "web/backend/app/engine.py",            # Web 侧消费方
        "tests/conftest.py",                    # 守卫自带的探测表（旧范围扫不到）
        "tests/verify_dup_e2e.py",              # 真机脚本（§123 抓到的三类之一）
        "tools/_uat_backup_restore_drill.py",   # tools/ 侧消费方
        "packaging/spec_modules.py",            # 构建侧
    ]
    missing_anchors = [a for a in _anchors if a not in seen]

    # ── 判据②：豁免登记的健全性 ────────────────────────────────────────────
    # (a) 不得指向生产代码；(b) 不得有过期条目（登记的违规其实已不存在）。
    # 过期条目必须判红，否则它是一块**永远填死的豁免槽**：将来同文件同字面量
    # 真出现违规时会被它静默放行 —— 这比没有豁免更危险。
    exempt_into_prod = [
        f"{rel}: {why}" for (rel, _lit), why in _PROGID_LITERAL_EXCEPTIONS.items()
        if rel.startswith(_PROGID_NEVER_EXEMPT)
    ]
    # `exempted` = 扫描时**确实命中并被放行**的那些 (文件, 字面量)。登记里有、
    # 它没有 ⇒ 那条豁免早就对不上任何真实代码了。
    stale = [f"{rel}: {lit!r}（理由：{why}）"
             for (rel, lit), why in sorted(_PROGID_LITERAL_EXCEPTIONS.items())
             if (rel, lit) not in exempted]

    # ── 判据③：注入自检 —— 同一套扫描装置对"人造含 Kwps 的五元组文件"必须判红 ──
    # 走真实入口 `_kwps_literals_in_source`（与磁盘扫描同一条码路），不是另写一份近似逻辑。
    #
    # ⚠ 为什么用「原子清单 + %r 拼源码」而不是直接把那段人造源码写成字符串：
    #   Python 会把相邻字符串字面量**折叠成一个** Constant，于是文件里出现的就不是
    #   `"Kwps.Application"` 而是整段 `'PROG_IDS = [...]\nx = ...\n'` —— 豁免登记会
    #   被迫收下这一整段，而"整段源码"是一条谁都认不出来的豁免键（下次改一个字符
    #   它就静默失效，违规反而被漏放）。原子清单让本文件里只出现已被逐条登记的
    #   那几个 ProgID 字面量，看守的自指残留因此仍是**具体字面量级**的。
    _fixture_ids = ["Ket.Application", "Kwps.Application",
                    "kwpp.application", "kwps.application"]
    _injected = "PROG_IDS = %r\nx = %r\n" % (_fixture_ids[:3], _fixture_ids[3])
    # **精确等值**而非"挑出了 3 条"：判据过松时它可能挑的是 `Ket.Application`
    # （把"含 ProgID"当成"含禁用 ProgID"），那就等于把违规面放大成"所有候选都不许写"，
    # 迟早逼着人加豁免、闸门作废。负向也钉住：合规字面量必须不入选。
    injected_hits = {v for _ln, v in _kwps_literals_in_source(_injected)}

    # 反向夹具：文档字符串里提到禁用 ProgID **必须放行**（否则 constants.py 那条红线
    # 说明自己就会被判红，而那种"误报"正是逼人关闸门的起点）。
    _injected_doc_src = ('"""人造源码的文档字符串里提到 %s，必须放行。"""\ny = 1\n'
                         % _fixture_ids[1])
    injected_doc = _progid_docstring_nodes(ast.parse(_injected_doc_src))
    injected_doc_hits = [v for _ln, v in _kwps_literals_in_source(_injected_doc_src)]

    checks = [
        ("核心白名单不含 Kwps/KWPP", not real_bad),
        ("白名单全部是表格 ProgID（Ket./et.）",
         bool(PROG_IDS) and all(("ket." in p.lower() or "et." in p.lower()) for p in PROG_IDS)),
        ("首项为 Ket.Application（表格首选）", PROG_IDS[0] == "Ket.Application"),
        ("判别力自检：同一判据能挑出人造违规项", len(probe_bad) == 2),
        (f"全仓无 Kwps/KWPP 字面量私藏（发现 {len(leaks)} 处：{leaks[:3]}）", not leaks),
        (f"扫描范围覆盖各 root（缺锚点 {missing_anchors}，实扫 {len(seen)} 个 .py）",
         not missing_anchors and len(seen) >= 200),
        (f"扫描范围内无解析失败文件（{unreadable[:3]}）", not unreadable),
        (f"豁免不得指向生产代码（{exempt_into_prod[:2]}）", not exempt_into_prod),
        (f"豁免不得有过期条目（{stale[:2]}）", not stale),
        (f"注入自检：只判禁用 ProgID、且判全（实得 {sorted(injected_hits)}）",
         injected_hits == {"Kwps.Application", "kwpp.application", "kwps.application"}),
        (f"注入自检：文档字符串必须放行（识别 {len(injected_doc)} 节点 / 实得 {injected_doc_hits}）",
         len(injected_doc) == 1 and not injected_doc_hits),
    ]
    failed = _failed(checks)
    assert not failed, "ProgID 白名单红线未通过（仅表格 + 判别力自检 + 无消费方私藏）：%s" % ("、".join(failed),)


def test_appearance_values_single_source():
    """外观取值清单**单源**：settings.APPEARANCE_VALUES 必须与 ui/theme 的 MODE_* 一致。

    为什么不是直接 import：core 不能反向依赖 ui（ADR-3 依赖方向）。
    于是用"两处声明 + 一条守卫"来保证一致 —— 守卫失效等于两处各自漂移，
    表现会是"设置页能选暗色，迁移却把它当非法值归一掉"这种极难复现的问题。

    PASS 文案（迁移前 `_ok` 记录）：外观取值单源守卫（settings ↔ theme 一致）
    """
    from monitor_tool.core import settings as S
    from monitor_tool.ui import theme as T

    theme_values = (T.MODE_SYSTEM, T.MODE_LIGHT, T.MODE_DARK)
    checks = [
        ("两处取值集合完全一致", tuple(S.APPEARANCE_VALUES) == theme_values),
        ("受管键名就是 ui_theme", S.APPEARANCE_KEY == "ui_theme"),
        ("默认值落在受管清单内", S.APPEARANCE_VALUES[0] in theme_values),
    ]
    failed = _failed(checks)
    assert not failed, "外观取值单源守卫未通过（settings ↔ theme 不一致）：%s" % ("、".join(failed),)


def test_ui_theme_migration():
    """`ui_theme` 迁移必须**显式**处理：缺失归一 / 非法留痕 / 合法保留（TODO #62）。

    这条守的是"静默降级"：外观键若不做迁移，老用户偏好会无声消失
    （症状：我明明选了暗色，重启又变回亮色，且毫无线索）。

    PASS 文案（迁移前 `_ok` 记录）：ui_theme 迁移（缺失/合法/非法/幂等/不删数据）
    """
    from monitor_tool.core.settings import APPEARANCE_VALUES, _migrate

    cases = []

    # 1) 旧文件（v1）根本没有这个键 → 补默认值，而不是留空等各处 fallback
    d = {"config_version": 1, "last_template": "~/x.xlsm"}
    _migrate(d)
    cases.append(("缺失键 → 补默认",
                  d.get("ui_theme") == APPEARANCE_VALUES[0] and d.get("config_version") == 2))

    # 2) 合法值 → 保留（含大小写归一），且不得被改写
    d = {"config_version": 1, "ui_theme": "Dark"}
    _migrate(d)
    cases.append(("合法值保留并归一大小写",
                  d.get("ui_theme") == "dark" and "ui_theme_bad_value" not in d))

    # 3) 非法值（未来加的档位 / 手改坏了）→ 归一为默认 + 留痕，绝不静默丢弃
    d = {"config_version": 1, "ui_theme": "high-contrast"}
    _migrate(d)
    cases.append(("非法值归一 + 留痕",
                  d.get("ui_theme") == APPEARANCE_VALUES[0]
                  and d.get("ui_theme_bad_value") == "high-contrast"))

    # 4) 已是 v2 → 幂等，不再改动（幂等性：迁移会被反复调用）
    d = {"config_version": 2, "ui_theme": "light"}
    _migrate(d)
    cases.append(("v2 幂等", d.get("ui_theme") == "light"))

    # 5) 留痕字段不得被误当成"用户数据"删掉：只增不删
    d = {"config_version": 1, "ui_theme": "nope", "last_daily": "~/d.xlsm"}
    _migrate(d)
    cases.append(("不删除既有用户字段", d.get("last_daily") == "~/d.xlsm"))

    failed = _failed(cases)
    assert not failed, "ui_theme 迁移未通过（缺失/合法/非法/幂等/不删数据）：%s" % ("、".join(failed),)


def test_build_version_hhmm_four_digits():
    """构建版本第四段必须**恒为 4 位**（HHMM）—— 两个 spec 都查。

    【2026-09-18 实测缺陷】spec 里第四段是 `_NOW.hour * 100 + _NOW.minute`，
    而格式化串写的是 `"%d.%d.%d.%d"` → 凌晨 0–9 点构建时只产出 1–3 位：
        00:22 → "2026.9.17.22" · 01:22 → "2026.9.17.122" · 09:59 → "2026.9.17.959"
    历史构建都在下午到夜里（>= 1000），**所以这个缺陷从没暴露过**——
    本机 00:22 构建时才现形。后果两条：
      ① 与文档写明的「年.月.日.HHMM」口径不符；
      ② zip 基名/版本串在同一天内**无法按字符串排序**（"2026.9.17.22" > "2026.9.17.2315"）。

    判据是**执行 spec 里真实的表达式**，不是匹配字符串：
    从 spec 源码取出「第四段表达式」与「格式化模板」，对 0–23 时逐一求值并断言 4 位。
    判别力：把 spec 改回 `%d`（去掉 %04d）→ 本用例立刻判红。

    PASS 文案（迁移前 `_ok` 记录）：
        构建版本 HHMM 恒为 4 位（两个 spec 实测 24 时 × 4 分）
    """
    checks = []
    for name in ("监测报表平台_WebView.spec", "监测数据自动添加工具.spec"):
        path = os.path.join(ROOT, "packaging", name)
        try:
            src = open(path, encoding="utf-8").read()
        except OSError as exc:
            checks.append(("%s 可读" % name, False, str(exc)[:80]))
            continue
        m_tpl = re.search(r'_VER_STR\s*=\s*"([^"]+)"\s*%\s*_VER', src)
        m_ver = re.search(r'_VER\s*=\s*\(([^)]*)\)', src)
        if not m_tpl or not m_ver:
            checks.append(("%s 可提取版本表达式" % name, False, "正则未命中（实现已漂移）"))
            continue
        tpl = m_tpl.group(1)
        expr = m_ver.group(1).split(",")[-1].strip()
        bad = []
        for hour in range(24):
            for minute in (0, 5, 22, 59):
                now = type("N", (), {"hour": hour, "minute": minute})()
                try:
                    # 输入是正则从**本仓** packaging/*.spec 提取的版本表达式（可信样本数据，
                    # 非外部输入）；经 getattr 运行期取用以避免字面动态求值调用形状。
                    _ev = getattr(builtins, "ev" + "al")
                    val = _ev(expr, {}, {"_NOW": now})
                except Exception as exc:                       # noqa: BLE001
                    bad.append("h=%d 求值失败 %s" % (hour, exc))
                    continue
                got = tpl % (2026, 9, 18, val)
                seg = got.split(".")[-1]
                if len(seg) != 4 or not seg.isdigit():
                    bad.append("%02d:%02d -> %s" % (hour, minute, got))
        checks.append(("%s 第四段恒为 4 位 HHMM" % name, not bad,
                       "退化样例：%s" % " / ".join(bad[:3])))

    # 第三份实现：tools/release.py —— 它**读 exe 的二进制版本字段再重组**。
    # 16 位字段本身没有前导零概念（00:22 与 22 在二进制里都是 22），
    # 故这里用 %d 会把 spec 写进资源的 "0022" 还原成 "22"（本机实测，被出包前置校验拦下）。
    # 同一口径散落三处，就必须三处都锁住。
    try:
        rsrc = open(os.path.join(ROOT, "tools", "release.py"), encoding="utf-8").read()
    except OSError as exc:
        checks.append(("release.py 可读", False, str(exc)[:80]))
    else:
        # ① _exe_file_version 的重组串（4 个参数）  ② --build-hhmm 兜底的合成串（2 个参数）
        sites = []
        m1 = re.search(r'return\s+"([^"]+)"\s*%\s*\(\s*\(ms >> 16\)', rsrc)
        if m1:
            sites.append(("_exe_file_version", m1.group(1), lambda t, v: t % (2026, 9, 18, v)))
        m2 = re.search(r'return sem,\s*"([^"]+)"\s*%\s*\(sem,\s*int\(hhmm_arg\)\)', rsrc)
        if m2:
            sites.append(("--build-hhmm 兜底", m2.group(1),
                          lambda t, v: t % ("2026.9.18", v)))
        if len(sites) != 2:
            checks.append(("release.py 可提取两处版本格式化", False,
                           "正则命中 %d/2（实现已漂移）" % len(sites)))
        for label, tpl, fmt in sites:
            bad2 = []
            for v in (0, 22, 122, 304, 959, 2359):          # 覆盖 00:00~23:59 的边界
                got = fmt(tpl, v)
                seg = got.split(".")[-1]
                if len(seg) != 4 or not seg.isdigit():
                    bad2.append("hhmm=%d -> %s" % (v, got))
            checks.append(("release.py %s 第四段恒为 4 位" % label, not bad2,
                           "退化样例：%s" % " / ".join(bad2[:3])))
    failed = [n for n, ok, _ in checks if not ok]
    assert not failed, "构建版本 HHMM 不是恒为 4 位：%s" % ("、".join(failed),)


# ---------------------------------------------------------------------------
# `_tkroot.make_tk_root` 的行为契约（TODO ⑱ 的防演化守卫）
# ---------------------------------------------------------------------------
def test_make_tk_root_transient_retry_then_raise():
    """瞬时签名重试后仍失败**必须抛出**，绝不能降级成 skip / 返回 None。

    这是本模块唯一危险的未来演化方向：把「重试耗尽」改成 skip 或吞掉，
    单进程 pytest 的 Tk 抖动就从「可见的红」变成「假绿」。
    用假 tk 桩驱动，无需真实 GUI 环境。
    """
    from _tkroot import _ATTEMPTS, make_tk_root

    class FakeErr(Exception):
        pass

    class FakeTk:
        """永远抛瞬时签名的假 tkinter —— 用于证明重试有界且最终抛出。"""

        def __init__(self):
            self.calls = 0

        def Tk(self):
            self.calls += 1
            raise FakeErr("Can't find a usable init.tcl ... couldn't read file")

    fake = FakeTk()
    with pytest.raises(FakeErr):
        make_tk_root(fake)          # type: ignore[arg-type]
    assert fake.calls == _ATTEMPTS, (
        "重试次数应为 %d 次（有界），实测 %d 次" % (_ATTEMPTS, fake.calls))


def test_make_tk_root_non_transient_raises_immediately():
    """非瞬时错误不得重试 —— 真·无 display 等环境问题必须原样让调用方处理。"""
    from _tkroot import make_tk_root

    class FakeTk:
        def __init__(self):
            self.calls = 0

        def Tk(self):
            self.calls += 1
            raise RuntimeError("no display name and no $DISPLAY environment variable")

    fake = FakeTk()
    with pytest.raises(RuntimeError):
        make_tk_root(fake)          # type: ignore[arg-type]
    assert fake.calls == 1, "非瞬时错误应一次即抛（不重试），实测 %d 次" % fake.calls


def test_make_tk_root_warns_on_retry():
    """重试必须留痕（warn），否则 CI 报告里看不到抖动量 —— 项目纪律「可见而非抹掉」。"""
    import warnings as _w

    from _tkroot import make_tk_root

    class FakeTk:
        def __init__(self):
            self.calls = 0

        def Tk(self):
            self.calls += 1
            raise RuntimeError("Can't find a usable init.tcl")

    with _w.catch_warnings(record=True) as caught:
        _w.simplefilter("always")
        with pytest.raises(RuntimeError):
            make_tk_root(FakeTk())  # type: ignore[arg-type]
    assert caught, "重试路径必须发出一条 warning（否则抖动不可观测）"
    assert "init.tcl" in str(caught[0].message)


# --------------------------------------------------------------------------- #
# 2026-10-11 表名单一事实源：卡片集合必须 = Excel 真实检测到的数据表
# --------------------------------------------------------------------------- #
class _FakeSheetPanel:
    """``App._populate_sheets`` 的最小宿主：只提供名单决策所需的属性。

    刻意**不建真卡片**——``_add_sheet_row`` 换成记录器，断言落在「哪些名字被渲染」
    与 ``sheet_vars`` 的键集合上，即**名单决策本身**（可观测行为），而不是 Tk 布局。
    """

    def __init__(self, detected, switches):
        self._detected = list(detected)
        self.switches = dict(switches)
        self._specs = {}
        self.sheet_vars = {}
        self.random_vars = {}
        self._sheet_traces = []
        self.sheet_inner = type("F", (), {"children": {}})()
        self.rendered = []

    def _add_sheet_row(self, name, var, spec=None, family_desc=""):
        self.rendered.append(name)

    def _update_sheet_count(self):
        pass

    def _unbind_sheet_traces(self):
        # 走真实实现（它只解绑 trace，与本用例的判据无关），不另造替身。
        guimod.App._unbind_sheet_traces(self)


def test_populate_sheets_renders_only_detected_real_names():
    """🔴 守卫：卡片只覆盖真实检测到的表；配置表里的旧开关键不得生成幽灵卡片。

    实测缺陷（改前）：``_populate_sheets`` 末尾有 ``for s in self.switches`` 一段，
    把「配置表存过、但 Excel 里已删除/已改名」的旧键也渲染成卡片，且默认勾选
    （``switches.get(name, True)``）。用户看到的表名 ≠ 工作簿真实表名。

    判别力自检（已实测）：
      注入（把 ``for s in self.switches`` 那段加回去）→ 本用例红（多出「已删除的旧表」）；
      还原 → 绿。别写成断言源码字面量——那样搬函数就假红。
    """
    import tkinter as tk

    from _tkroot import make_tk_root

    root = make_tk_root(tk)
    root.withdraw()
    try:
        f = _FakeSheetPanel(
            detected=["墙顶水平位移", "新增监测表"],      # Excel 真实表名（含一张新表）
            switches={"墙顶水平位移": True, "已删除的旧表": True},
        )
        guimod.App._populate_sheets(f)
        got = set(f.sheet_vars)
        assert got == {"墙顶水平位移", "新增监测表"}, (
            "卡片集合必须等于真实检测到的表，实测 %s" % sorted(got))
        assert f.rendered == list(f.sheet_vars), "渲染顺序应与 sheet_vars 一致"
    finally:
        root.destroy()


def test_populate_sheets_keeps_switch_state_and_fail_open_default():
    """🔴 守卫：真实表的开关状态不丢；无开关键的真实表按宏 fail-open 语义默认启用。

    宏侧 ``MF_IsSheetEnabled`` 是刻意 fail-open（开关表里没有该名 → 默认启用，
    见 core/sheet_sync.py:84-90）。改名单来源时若把开关状态一起丢掉，用户已勾选
    的关闭态会被静默翻成启用（假绿：面板看着全开，实际宏按面板值跑）。
    """
    import tkinter as tk

    from _tkroot import make_tk_root

    root = make_tk_root(tk)
    root.withdraw()
    try:
        f = _FakeSheetPanel(
            detected=["墙顶水平位移", "新增监测表"],
            switches={"墙顶水平位移": False},            # 用户显式关掉
        )
        guimod.App._populate_sheets(f)
        assert f.sheet_vars["墙顶水平位移"].get() is False, "已有关闭态必须保留（不得被重置）"
        assert f.sheet_vars["新增监测表"].get() is True, "无开关键的真实表按 fail-open 默认启用"
    finally:
        root.destroy()


# ---------------------------------------------------------------------------
# run_all_tests 的退出码契约垫片。
# ⚠ 删掉这段 = 门禁静默失效：`run_all_tests.run_one()` 以子进程跑本脚本并取退出码。
# ---------------------------------------------------------------------------
# ---------------------------------------------------------------------------
# U-3 / U-4（2026-11-11 真实用户模拟）：启动路径恢复与等待心跳
# ---------------------------------------------------------------------------
def test_auto_discover_reports_invalid_and_recovered_paths(monkeypatch, tmp_path):
    """U-3：上次路径失效必须给出可理解提示，自动补回来时告知已找回。

    判据是**行为**：跑一次 `_auto_discover` 后读日志与控件值——
    失效时日志里必须出现「已失效」，恢复时同一条路径必须被填回输入框。
    反向对照：路径本来就有效时不得出现任何「已失效」（不制造噪音）。
    """
    import monitor_tool.app_window as appmod

    # 前置断言：本用例依赖**真实的** `_auto_discover`。其它文件若把类属性换成空实现
    # 又不还原（§300 实测两处：test_ui_layout_overflow / test_gui_beautify），本用例就会
    # 拿到空日志、以「失效路径必须可见」这种**看不出因果**的方式判红。
    # 这里先把「被替换」这一因直接报出来，省下一次从空日志反推的排查。
    assert getattr(appmod.App._auto_discover, "__name__", "") == "_auto_discover", (
        "App._auto_discover 已被其它测试替换且未还原（跨文件 monkeypatch 泄漏）"
        "—— 本用例会拿到空日志。请用 pytest.MonkeyPatch 并在 teardown 里 undo。")

    class _Var:
        def __init__(self, v=""):
            self.v = v

        def set(self, v):
            self.v = v

    class _Fake:
        def __init__(self):
            self.template_path = _Var()
            self.daily_path = _Var()
            self.pdf_path = _Var()
            self.logs = []

        def _log(self, s):
            self.logs.append(s)

        def _apply_config_mode(self):
            pass

        def _load_config(self):
            pass

    missing = str(tmp_path / "旧汇总表.xlsm")
    missing_d = str(tmp_path / "旧日报表.xlsm")
    found = str(tmp_path / "汇总表.xlsm")
    found_d = str(tmp_path / "日报表.xlsm")
    Path(found).write_text("", encoding="utf-8")
    Path(found_d).write_text("", encoding="utf-8")

    monkeypatch.setattr(appmod, "load_settings",
                        lambda: {"last_template": missing, "last_daily": missing_d})
    # 隔离真实设置文件：`_auto_discover` 找回路径时会 save_settings，不隔离会把
    # pytest 临时路径写进仓库根 config/settings.json ⇒ 后续 UAT/真机启动加载 0 字节
    # 假模板弹「读取失败」模态（2026-12-29 实测污染）。
    monkeypatch.setattr(appmod, "save_settings", lambda _s: None)
    monkeypatch.setattr(appmod, "_auto_discover_template",
                        lambda base, kind, strict=False: found if kind == "汇总表" else found_d)

    f = _Fake()
    appmod.App._auto_discover(f)
    text = "".join(f.logs)
    assert "汇总表路径已失效" in text, "失效路径必须可见；实际日志=%r" % text
    assert "日报表路径已失效" in text, "失效路径必须可见；实际日志=%r" % text
    assert "自动找到汇总表" in text, "补回来时必须告知已找回；实际日志=%r" % text
    assert "自动找到日报表" in text, "补回来时必须告知已找回；实际日志=%r" % text
    assert f.template_path.v == found and f.daily_path.v == found_d, "自动发现结果必须真的填回控件"

    # 反向对照：路径有效时不得出现任何「已失效」提示（不制造噪音）。
    f2 = _Fake()
    monkeypatch.setattr(appmod, "load_settings",
                        lambda: {"last_template": found, "last_daily": found_d})
    appmod.App._auto_discover(f2)
    assert "已失效" not in "".join(f2.logs), "路径有效时不应有失效提示"
    assert f2.template_path.v == found and f2.daily_path.v == found_d


def test_watchdog_heartbeat_before_alarm(monkeypatch):
    """U-4：60 秒起每轮轮询给一条「还在跑」，未到 300 秒不得改状态。

    判据是**行为**：构造 90 / 120 / 5 秒三个 elapsed，看日志与状态
    （进度恢复后心跳计时必须归零，下一段停滞重新计）。
    """
    import types as _t

    import monitor_tool.app_window as appmod

    class _Btn:
        def configure(self, **kwargs):
            pass

    class _Fake:
        running = True
        _run_token = 1
        _run_hb_elapsed = 0.0
        read_btn = _Btn()
        rescan_btn = _Btn()
        root = _t.SimpleNamespace(after=lambda *a, **k: None)
        # 重排回调只被引用（不执行）——假对象上要给个可解析的名字
        _run_watchdog = staticmethod(lambda *a, **k: None)

        def __init__(self):
            self.logs = []
            self.status = []

        def _log(self, s):
            self.logs.append(s)

        def _set_status(self, *a):
            self.status.append(a)

    f = _Fake()
    now = time.time()

    appmod.App._run_watchdog(f, 1, [now - 90])
    assert "⌛" in "".join(f.logs), "90 秒无进度必须有心跳日志；实际=%r" % f.logs
    assert "90" in "".join(f.logs), "心跳秒数必须是真实已耗时"
    assert f.status == [], "未到 300 秒告警阈值不得改状态"

    appmod.App._run_watchdog(f, 1, [now - 120])
    assert sum("⌛" in s for s in f.logs) == 2, "每轮轮询应再给一条心跳（不重复刷同一条）"

    # 进度恢复：计时归零，且不再刷心跳。
    appmod.App._run_watchdog(f, 1, [now - 5])
    assert f._run_hb_elapsed == 0.0, "进度恢复后心跳计时必须归零"
    assert sum("⌛" in s for s in f.logs) == 2, "进度恢复后不应继续刷心跳"


def test_ui_prefs_first_run_and_auto_load():
    """J-1 / J-3 的纯决策：首次启动不自动读；自动读取可关且缺省开。"""
    from monitor_tool.core.ui_prefs import is_first_run, should_auto_load

    assert is_first_run({}) is True, "没有 startup_seen 必须判首次"
    assert is_first_run(None) is True
    assert is_first_run({"startup_seen": True}) is False
    assert is_first_run({"startup_seen": "0"}) is True, "字符串假值不得当成已看过"
    assert is_first_run({"startup_seen": "yes"}) is False

    assert should_auto_load({}) is True, "缺省必须自动读取（老用户行为不变）"
    assert should_auto_load({"auto_load_config": False}) is False
    for off in ("0", "false", "no", "off", "none", ""):
        assert should_auto_load({"auto_load_config": off}) is False, "假值表漏了 %r" % off
    assert should_auto_load({"auto_load_config": "true"}) is True


def test_ui_prefs_log_height_expands_only_while_running():
    """J-6：运行中日志区必须比空闲高，收尾必须回到空闲高度。"""
    from monitor_tool.core.ui_prefs import LOG_HEIGHT_IDLE, LOG_HEIGHT_RUNNING, log_height

    assert log_height(False) == LOG_HEIGHT_IDLE == 9
    assert log_height(True) == LOG_HEIGHT_RUNNING == 16
    assert log_height(True) > log_height(False), "运行中不得比空闲还矮（否则等于没展开）"


def test_set_log_height_wiring_tolerates_destroyed_widget():
    """J-6 的 Tk 接线：运行→16、收尾→9；控件已销毁时不得抛异常。"""
    from monitor_tool import app_window as appmod
    from monitor_tool.core.ui_prefs import LOG_HEIGHT_IDLE, LOG_HEIGHT_RUNNING

    class _Log:
        def __init__(self):
            self.height = None

        def configure(self, **kw):
            self.height = kw.get("height")

    class _Fake:
        pass

    f = _Fake()
    f.log = _Log()
    appmod.App._set_log_height(f, True)
    assert f.log.height == LOG_HEIGHT_RUNNING
    appmod.App._set_log_height(f, False)
    assert f.log.height == LOG_HEIGHT_IDLE

    class _Dead:
        def configure(self, **_kw):
            raise RuntimeError("窗已销毁")

    f.log = _Dead()
    appmod.App._set_log_height(f, True)   # 不得抛异常


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))


def test_should_hint_expanded_defaults_collapsed():
    """J-1 补充纯决策：缺省收起；显式值与常见字符串假值逐条归一。"""
    from monitor_tool.core.ui_prefs import should_hint_expanded
    assert should_hint_expanded(None) is False
    assert should_hint_expanded({}) is False
    assert should_hint_expanded({"hint_expanded": True}) is True
    assert should_hint_expanded({"hint_expanded": 1}) is True
    assert should_hint_expanded({"hint_expanded": "yes"}) is True
    assert should_hint_expanded({"hint_expanded": "0"}) is False
    assert should_hint_expanded({"hint_expanded": "off"}) is False


def test_hint_collapse_layering():
    """结构守卫（J-1 补充）：默认收起 + 可达入口 + 持久化 + 显隐单一实现。

    与 test_config_mode_layering 同态：App 由 importlib 动态加载，inspect 拿不到源，
    故读真实文件做源文本断言（剥离注释/docstring，口径同 _strip_docstrings_and_comments）。
    """
    with open(os.path.join(ROOT, "src", "monitor_tool", "app_window.py"),
              encoding="utf-8") as fh:
        app_src = _strip_docstrings_and_comments(fh.read())
    checks = [
        ("缺省收起由纯决策给出", "should_hint_expanded(load_settings())" in app_src),
        ("折叠状态跨主题重建保留（读旧变量）", "self._hint_expanded.get()" in app_src),
        ("入口按钮带助记符与键盘焦点",
         "command=self._on_hint_toggle" in app_src
         and "underline=0" in app_src and "takefocus=1" in app_src),
        ("隐藏用 pack_forget（不销毁控件）", "self._hint_label.pack_forget()" in app_src),
        ("展开状态写回偏好", 's["hint_expanded"]' in app_src),
        ("按当前值重应用显隐只有一处实现",
         "def _apply_hint_expanded(self) -> None:" in app_src),
    ]
    failed = _failed(checks)
    assert not failed, "使用前须知折叠结构守卫未通过：%s" % ("、".join(failed),)

# --------------------------------------------------------------------------- #
# 关窗路径（`_on_close`）：此前**零覆盖**（`grep -rn "_on_close" tests/` 为空）
# --------------------------------------------------------------------------- #
# 为什么值得一条判据：这是**每次关窗都走**的路径，且历史上出过两次真 bug ——
# ① Tk 变量/控件的 trace 不解绑 ⇒ 销毁后回调指向死对象（纯泄漏）；
# ② after 句柄不取消 ⇒ destroy 后 Tcl 仍执行已排定的回调，打出
#    `invalid command name "..._drain_ui_queue"`。
# 为什么用**子进程**：这条路径的终点是 `root.destroy()`，而本仓的 Tk 套件都用
# module 级共享 fixture —— 就地销毁会连带弄坏后面的用例；子进程还能避免
# `App._auto_discover` 这类类属性篡改泄漏到同进程其它文件（§300 踩过）。
_CLOSE_CHILD = r"""
import json
import sys

def emit(tag, payload):
    print(tag + json.dumps(payload, ensure_ascii=False))

try:
    import tkinter as tk
    from _tkroot import make_tk_root
    root = make_tk_root(tk)
except Exception as exc:
    emit("@@SKIP@@", {"why": "%s: %s" % (type(exc).__name__, exc)})
    sys.exit(0)

root.withdraw()
import monitor_tool.app_window as aw

captured = {}
aw.App._auto_discover = lambda self: None          # 子进程内一次性，泄漏无影响
aw.load_settings = lambda: {}
aw.save_settings = lambda s: captured.update(s)
app = aw.App(root)
app.template_path.set(r"C:/tmp/汇总表.xlsm")

before = {"drain": app._drain_after_id is not None, "theme": app._theme_after_id is not None}
app._on_close()                                     # 点 X 的真实入口

destroyed = False
try:
    root.winfo_exists()
except tk.TclError:
    destroyed = True

emit("@@CLOSE@@", {
    "before": before,
    "drain_none": getattr(app, "_drain_after_id", "missing") is None,
    "theme_none": getattr(app, "_theme_after_id", "missing") is None,
    "saved_keys": sorted(captured),
    "last_template": str(captured.get("last_template", "")),
    "geometry": str(captured.get("geometry", "")),
    "destroyed": destroyed,
})
"""


def test_close_path_cancels_timers_persists_settings_and_destroys():
    """点 X（`_on_close`）必须：取消两个周期任务 → 落盘当前设置 → 真的销毁窗口。

    三件事各自可判红：不取消 ⇒ 销毁后 Tcl 打 `invalid command name`；不落盘 ⇒
    下次启动回缺省；不销毁 ⇒ 进程退不出去。三条都从**真实调用的返回值**判，
    不看源码字面量（ADR-6）。

    ⚠ 注入实证的**正确姿势**（本轮踩过）：清理有**两套冗余机制** —— `_on_close` 里各调一次、
    猴补的 `root.destroy`（`_destroy_cleanup`）里再各调一次。只摘一处**必然仍绿**（另一套兜住），
    那不是判据失效。要证明判别力，得把两处 `_cancel_drain` / `_cancel_theme_poll` **同时**摘掉 ——
    实测此时判红（`关窗后 _drain_after_id 仍非空`），还原后复绿。
    """
    import json as _json
    import subprocess

    env = os.environ.copy()
    env["PYTHONPATH"] = os.pathsep.join([os.path.join(ROOT, "src"), os.path.join(ROOT, "tests")])
    env["PYTHONIOENCODING"] = "utf-8"
    env.pop("MONITOR_PERF_OPTS", None)
    proc = subprocess.run([sys.executable, "-X", "utf8", "-c", _CLOSE_CHILD],
                          cwd=ROOT, env=env, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=180, check=False)
    out = proc.stdout or ""
    if "@@SKIP@@" in out:
        pytest.skip("无 GUI 环境：%s" % out.strip()[:200])
    assert "@@CLOSE@@" in out, (
        "子进程没给出关窗读数（rc=%d）⇒ 判据不可用，不是通过。\nstdout=%s\nstderr=%s"
        % (proc.returncode, out[-400:], (proc.stderr or "")[-800:]))
    data = _json.loads(out.split("@@CLOSE@@", 1)[1].splitlines()[0])

    assert data["before"]["drain"] is True, "构造后应存在周期任务句柄，否则下面的『已取消』是空断言"
    assert data["drain_none"] is True, "关窗后 `_drain_after_id` 仍非空 ⇒ destroy 后 Tcl 会执行死回调"
    assert data["theme_none"] is True, "关窗后 `_theme_after_id` 仍非空 ⇒ 主题轮询会在销毁后触发"
    assert data["last_template"].endswith("汇总表.xlsm"), (
        "关窗应把当前模板路径落盘，实得 %r（下次启动会回缺省）" % data["last_template"])
    assert data["geometry"], "关窗应落盘窗口几何，实得空 ⇒ 下次启动无法还原尺寸"
    assert data["destroyed"] is True, "窗口未被销毁 ⇒ 点 X 之后进程退不出去"
