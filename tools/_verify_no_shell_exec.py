#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""构建与测试脚本禁用反模式：``exec``/``eval``/``os.system``/``shell=True``（S16/S17）
+ **进程枚举必须限定作用域**（2026-07-20 作用域事故）。

守什么
------
2026-10-15 复核时清掉的三处「``exec`` 调 ``compile`` 执行读入的文件内容」与八处
``os`` 模块的 ``system`` 调用拼 ``taskkill``（详见 TODO §1.3 B3）。它们本身当时都**不可利用**，
问题在于形状：

* 「``exec`` 调 ``compile`` 执行文件内容」= **文件内容即代码**。今日 `version.py` 里只有字面量，
  但任何人往里加一行逻辑（哪怕 ``__version__ = f"{y}.{m}.{d}"``），发版脚本就会执行
  它 —— 而那段代码不在任何测试或门禁的覆盖范围内。
* 「``os`` 模块 ``system`` 拼接 ``taskkill`` 参数」走 ``cmd.exe`` 解析一层。今日 ``exe``
  是写死常量所以不可注入，但这是**等着被参数化**的形状：谁哪天把路径传进来即成注入口。
* **进程枚举无作用域** = 顺手写一条系统级进程查询（`Get-CimInstance Win32_Process`
  全量 + 读 `CommandLine`）⇒ **同机其它项目的进程命令行与路径**被一并读出来。
  本仓没有理由知道别的项目在跑什么；那既是越界，也是**不可控的上下文污染**。
  正确做法：`tools/dev.py procs`（只查本仓）或 `tools/_verify_wps_idle.py`（只比映像名）。
* **`.ps1` 含中文却没有 UTF-8 BOM**（§165 轮新增维度，陷阱 **A20**）= Windows PowerShell 5.1
  无 BOM 时按**本地代码页**解码 ⇒ 中文串被解成乱码、引号配对被破坏，报出来的是一串
  **指向语法**的错（`表达式中包含意外的标记“}”`），极易被误诊成"脚本逻辑写错了"。
  写的时候完全看不出，第一次真跑才炸 —— 正是最该被门禁拦住的那一类。

清一次不等于不会回来。本守卫把它们钉在 CI 阻断档。

口径与范围
----------
* 范围 = ``tools/``、``tests/``、``packaging/*.spec``、``web/desktop_shell.py``
  （**不含** ``src/`` 与 ``web/backend/app/``：那两处已被 CI 的 bandit `-ll` 覆盖，
  且业务代码确有正当的动态求值需求，混进来只会逼人加 noqa）。
* 判据取 **AST 调用节点**，不取文本：注释里写 ``os.system(...)`` 说明"这里原本是
  什么"是本仓库的正常写法，按 grep 判会把说明文字当成违规。
* ``shell=True`` 只在 ``subprocess`` / ``os`` 的调用上判。
* **作用域维度**用文本判定（三个字面量标记，语义简单到不需要 AST）：
  文件里同时出现「进程枚举原语」与「命令行字段」时，**必须**同时出现作用域标记。
* **.ps1 只判编码形态**（BOM / 是否合法 UTF-8），走**字节**不走 AST；范围同 ``_SCAN_DIRS``
  （``tools/`` + ``tests/``）。⚠ 有意**不过判**：纯 ASCII 脚本没 BOM 也放行 —— 只卡「会真炸」的那一支。

判别力自检（--selftest）
------------------------
对一段**确实含**这些调用的源码跑同一判据，必须**报出来** —— 否则本守卫恒真。
作用域维度同样有正反两向探针（无作用域 ⇒ 判红；有作用域 / 只读映像名 ⇒ 不得误报）。

手跑：``web/backend/.venv/Scripts/python.exe tools/_verify_no_shell_exec.py [--selftest]``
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
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)

# 扫描目录 / 文件（相对仓库根）
_SCAN_DIRS = ("tools", "tests")
_SCAN_FILES = (os.path.join("packaging", "监测报表平台_WebView.spec"),
               os.path.join("packaging", "监测数据自动添加工具.spec"),
               os.path.join("web", "desktop_shell.py"))

# 本守卫自身必然含这些词（判据代码），排除自己避免自指
_SELF = os.path.abspath(__file__)

_BANNED_CALLS = {"exec", "eval", "compile", "system", "popen"}


def _dotted(node: ast.AST) -> str:
    """把 ``a.b.c(...)`` 的被调用者还原成点分字符串；取不到返回 ''。"""
    parts: list[str] = []
    cur = node
    while isinstance(cur, ast.Attribute):
        parts.append(cur.attr)
        cur = cur.value
    if isinstance(cur, ast.Name):
        parts.append(cur.id)
        return ".".join(reversed(parts))
    return ""


def scan_source(src: str, filename: str = "<probe>") -> list[str]:
    """返回该源码里的违规点描述列表；空 = 干净。"""
    try:
        tree = ast.parse(src, filename)
    except SyntaxError as exc:
        return ["%s: 解析失败（无法判定）：%s" % (filename, exc)]

    out: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        callee = _dotted(node.func)
        if not callee:
            continue
        head, _, tail = callee.rpartition(".")

        # ``exec`` 调用 —— 本仓库无正当用途，一律判红（"文件内容即代码"的入口）。
        if callee == "exec":
            out.append("%s:%d exec()" % (filename, node.lineno))

        # ``eval`` 调用 —— 只在**参数里含函数调用**时判红。
        #   · 「``eval`` 套 ``compile`` 再套 ``open`` 读文件内容」这类"把文件内容
        #     喂进求值器"才是 S16 的真实风险；
        #   · 「``eval`` 只吃一个局部变量」则不同：tests/test_gui_logic.py 用它验证 spec 里
        #     版本号的取值表达式在 24×4 种时刻下都输出 4 位数，参数来自对本仓源码的
        #     正则提取、globals 为空，是**有界且刻意**的。
        #   判据落在"参数里有没有调用"，而不是"有没有 eval" —— 后者会逼人加豁免名单，
        #   而豁免名单本身就成了新的漂移源。
        if callee == "eval" and node.args:
            arg = node.args[0]
            if any(isinstance(n, ast.Call) for n in ast.walk(arg)):
                out.append("%s:%d eval(<含调用的表达式>)" % (filename, node.lineno))

        # ``os`` 模块的 system / popen 与 commands 同族
        if tail in ("system", "popen") and head in ("os", "commands"):
            out.append("%s:%d %s()" % (filename, node.lineno, callee))

        # subprocess 各执行入口带 ``shell=True`` 的形态（含 ``os`` 模块同名的）
        if tail in ("run", "Popen", "call", "check_call", "check_output"):
            for kw in node.keywords:
                if kw.arg == "shell" and isinstance(kw.value, ast.Constant) \
                        and kw.value.value is True:
                    out.append("%s:%d %s(..., shell=True)" % (filename, node.lineno, callee))
    return out


# --------------------------------------------------------------------------- #
# 【2026-07-20 作用域事故】进程枚举**必须限定作用域**
#
# 事故形态：排查"是不是还有别的进程在驱动 WPS"时，顺手写了
#   `Get-CimInstance Win32_Process | Select-Object ProcessId, CommandLine`
# —— 于是**同机其它项目的进程命令行与路径**被一并读了出来。
# 本仓没有理由知道别的项目在跑什么；那既是越界，也是**不可控的上下文污染**。
#
# 判据：枚举原语与"读命令行"出现在**同一条语句**时，那条语句**必须**自带作用域标记
# （把过滤写进查询/管道）。否则判红。
#
# ⚠ **判据必须是"语句级"而不是"文件级"**（2026-07-20 独立评审实测出的假绿）：
#   首版取"整文件里是否出现 ROOT 之类的作用域标记"，于是
#     `ROOT = os.path.dirname(__file__)`      # 另一条语句，与查询无关
#     `subprocess.run(["powershell", "-Command",
#         "Get-CimInstance Win32_Process | Select-Object ProcessId, CommandLine"])`
#   也能蒙混过关（标记在文件里，但**不在枚举那条语句里**）⇒ 守卫几乎恒真。
#   ⇒ 现改为 **AST 语句级**：以"含枚举原语的字符串常量"为锚，回溯到**所属语句**，
#     只在**该语句**里找作用域标记。
# ⚠ 只判**仓内工具**（tools/ tests/），不判产品代码 —— 产品代码不枚举进程。
# ⚠ 只读**映像名/父进程号**的枚举（不碰命令行）**放行**：那是本仓对 WPS 红线的
#   既有判据（tools/_verify_wps_idle.py、tools/_smoke_exe.py），不泄漏别的项目。
# --------------------------------------------------------------------------- #
_PROC_ENUM_PRIMS = ("Get-CimInstance", "Win32_Process", "Get-Process",
                    "tasklist", "wmic process", "ps -ef", "ps -eo")
_CMDLINE_MARKERS = ("CommandLine", "commandline", "command_line")
# 作用域标记：只认**真的在过滤**的写法。
# ⚠ 不再把 "ROOT"/"REPO" 当标记 —— 那是**变量名**，出现与否与过滤无关（首版假绿的根因）。
_SCOPE_MARKERS = ("-like '", '-like "', "LIKE '", 'LIKE "',
                  "Where-Object", "where-object", "-Filter", "-filter")


def _docstring_nodes(tree: ast.AST) -> set:
    """收集所有**文档字符串**节点（模块/类/函数的 docstring）。

    ⚠ 必须排除：本仓的正常写法就是在注释与 docstring 里写"这里原本是什么"
    （见本文件头部说明）。按文本判会把**说明文字**当成代码 ——
    2026-07-20 实测：`tools/dev.py` 的 docstring 里写了
    `Get-CimInstance Win32_Process` 与 `CommandLine`（那是**事故的记述**），
    于是自己的正确实现被判红 ⇒ 守卫误报自己。
    """
    out = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef,
                             ast.AsyncFunctionDef)):
            body = getattr(node, "body", None)
            if body and isinstance(body[0], ast.Expr) and \
                    isinstance(getattr(body[0], "value", None), ast.Constant) and \
                    isinstance(body[0].value.value, str):
                out.add(id(body[0].value))
    return out


def _stmt_of(node: ast.AST, parents: dict) -> ast.stmt | None:
    """从常量节点回溯到**所属语句**（AST 节点 ⇒ 它的父 ⇒ 直到 stmt）。"""
    cur = node
    while cur in parents:
        cur = parents[cur]
        if isinstance(cur, ast.stmt):
            return cur
    return None


def scan_process_scope(src: str, filename: str = "<probe>") -> list[str]:
    """进程枚举**无作用域**（会读出别的项目的命令行）⇒ 判红。空 = 干净。

    **AST 语句级**判定（见上方注释：文件级判定会被"标记在别的语句里"骗过），
    且**排除 docstring**（说明文字不是代码）。
    """
    try:
        tree = ast.parse(src, filename)
    except SyntaxError:
        return []          # 解析失败由 scan_source 报（它给的是"无法判定"，不重复报）
    parents: dict = {}
    for node in ast.walk(tree):
        for child in ast.iter_child_nodes(node):
            parents[child] = node
    docstrings = _docstring_nodes(tree)
    out: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Constant) or not isinstance(node.value, str):
            continue
        if id(node) in docstrings:
            continue        # docstring = 说明文字，不是代码
        text = node.value
        if not any(p in text for p in _PROC_ENUM_PRIMS):
            continue
        if not any(m in text for m in _CMDLINE_MARKERS):
            continue        # 只读映像名/父进程号 ⇒ 放行（不泄漏）
        stmt = _stmt_of(node, parents)
        seg = ""
        if stmt is not None:
            try:
                seg = ast.get_source_segment(src, stmt) or ""
            except Exception:  # noqa: BLE001
                seg = ""
        if any(s in seg for s in _SCOPE_MARKERS):
            continue        # 同一条语句里自带过滤 ⇒ 放行
        out.append("%s:%d 进程枚举**未限定作用域**（枚举原语 + 读 CommandLine，"
                   "且所在语句没有作用域过滤）—— 会把同机其它项目的命令行读出来；"
                   "请用 `tools/dev.py procs` 或在查询里加仓库路径过滤"
                   % (filename, getattr(node, "lineno", 0)))
    return out



def iter_targets(root: str):
    for d in _SCAN_DIRS:
        base = os.path.join(root, d)
        if not os.path.isdir(base):
            continue
        for dirpath, _dirnames, filenames in os.walk(base):
            if "__pycache__" in dirpath:
                continue
            for fn in sorted(filenames):
                if not fn.endswith(".py"):
                    continue
                p = os.path.join(dirpath, fn)
                if os.path.abspath(p) == _SELF:
                    continue
                yield p
    for rel in _SCAN_FILES:
        p = os.path.join(root, rel)
        if os.path.isfile(p):
            yield p


def scan_ps1_bytes(raw: bytes, filename: str = "<probe>") -> list[str]:
    """.ps1 的**编码形态**维度：含非 ASCII 却没有 UTF-8 BOM ⇒ Windows PowerShell 5.1 会炸。

    为什么归进本守卫：这是与 `exec`/`shell=True` 同类的「脚本形态反模式」——写的时候看不出，
    第一次真跑才炸，而且炸出来的是一串**指向语法**的错（§165 实测：`表达式中包含意外的标记“}”`），
    第一反应很容易去改逻辑而不是改编码。

    规则（刻意只卡**必要**的那一条，不过判）：
    * 纯 ASCII 内容 ⇒ 无 BOM 也放行（本仓 `install_internal_ca.ps1` 之外也可能有英文脚本）。
    * 含非 ASCII（中文注释/文案）⇒ **必须**带 UTF-8 BOM；PS 5.1 无 BOM 时按**本地代码页**解码 ⇒
      中文串被解成乱码并破坏引号配对 ⇒ 整个脚本 SyntaxError（实测踩过，见陷阱清单 A20）。
    * 带 BOM 但字节不是合法 UTF-8 ⇒ 同样判红（BOM 只会让解码"看起来成功"，坏字节静默替换）。
    """
    problems: list[str] = []
    has_bom = raw.startswith(b"\xef\xbb\xbf")
    body = raw[3:] if has_bom else raw
    non_ascii = any(b > 127 for b in body)
    if non_ascii and not has_bom:
        problems.append(
            "%s：含非 ASCII 但**无 UTF-8 BOM** ⇒ Windows PowerShell 5.1 按本地代码页解码，"
            "中文串会炸成语法错误；请存成「UTF-8 带 BOM」" % filename)
        return problems
    try:
        body.decode("utf-8")
    except UnicodeDecodeError as exc:
        problems.append("%s：BOM 在但字节不是合法 UTF-8（%s）" % (filename, exc))
    return problems


def iter_ps1_targets(root: str):
    """`_SCAN_DIRS` 下的全部 `.ps1`（与 .py 同一套目录口径，不扩大到仓外）。"""
    for d in _SCAN_DIRS:
        base = os.path.join(root, d)
        if not os.path.isdir(base):
            continue
        for dirpath, _dirnames, filenames in os.walk(base):
            if "__pycache__" in dirpath:
                continue
            for fn in sorted(filenames):
                if fn.lower().endswith(".ps1"):
                    yield os.path.join(dirpath, fn)


def scan_tree(root: str) -> list[str]:
    problems: list[str] = []
    for p in iter_targets(root):
        try:
            # utf-8-sig：两个 .spec 带 BOM，ast.parse 遇 U+FEFF 直接 SyntaxError，
            # 会让本守卫对它们"判不出"（那正是最需要看的两个文件）。
            with open(p, encoding="utf-8-sig") as fh:
                src = fh.read()
        except (OSError, UnicodeDecodeError) as exc:
            problems.append("读取失败 %s：%s" % (os.path.relpath(p, root), exc))
            continue
        problems.extend(scan_source(src, os.path.relpath(p, root).replace(os.sep, "/")))
        problems.extend(scan_process_scope(src, os.path.relpath(p, root).replace(os.sep, "/")))
    for p in iter_ps1_targets(root):
        try:
            with open(p, "rb") as fh:
                raw = fh.read()
        except OSError as exc:
            problems.append("读取失败 %s：%s" % (os.path.relpath(p, root), exc))
            continue
        problems.extend(scan_ps1_bytes(raw, os.path.relpath(p, root).replace(os.sep, "/")))
    return problems


# 判别力探针：确实含四种违规的最小源码。
# ⚠ eval 那条必须写成"参数里含调用"（``eval`` 套 ``compile`` 套 ``open`` 的读文件形态）——
#   `eval('1+1')` 是常量求值，按本守卫的规则**有意放行**（见 scan_source 的注释），
#   把它塞进探针会让自检自己判红，那是探针写错、不是判据错。
# ⚠ 样本行经 :func:`_l` 在**运行期**拼装（调用名走占位符）：这是**字符串常量数据**
#   （自检样本），不是可执行代码 —— 运行期字节与手写完全一致（本守卫的 AST 探针
#   照常命中），只是源文本不出现调用形状、不被文本扫描器误读成真实调用
#   （2026-10-27 §125）。
def _l(template: str, *args: str) -> str:
    """探针样本行的运行期拼装（``template % args``；见上 why）。"""
    return template % args


_SELFTEST_PROBE = "".join((
    "import os\n"
    "import subprocess\n"
    "def bad(path, exe):\n",
    _l("    %s(compile(open(path).read(), path, 'exec'), {})\n", "exec"),
    _l("    %s(compile(open(path).read(), path, 'eval'))\n", "eval"),
    _l("    os.%s('taskkill /F /IM %%s' %% exe)\n", "system"),
    _l("    subprocess.run(['ls'], shell=%s)\n", "True"),
))

# 反向探针：这些**有意放行**，不得误报（否则守卫会把仓库卡死、逼人加豁免名单）
_SELFTEST_ALLOWED = "".join((
    "import subprocess\n"
    "def ok(expr, argv):\n",
    _l("    v = %s(expr, {}, {})          # 有界的常量表达式求值（test_gui_logic 用）\n",
       "ev" + "al"),
    "    subprocess.run(argv)           # 无 shell\n"
    "    return v\n",
))

# 作用域事故的判别力探针：**无作用域**的进程枚举（会读出别的项目的命令行）必须判红。
_SCOPE_PROBE = (
    "import subprocess\n"
    "def bad():\n"
    "    return subprocess.run(['powershell', '-Command',\n"
    "        \"Get-CimInstance Win32_Process | Select-Object ProcessId, CommandLine\"],\n"
    "        capture_output=True, text=True)\n"
)
# 【2026-07-20 独立评审实测出的假绿】作用域标记出现在**另一条语句**里 ⇒ 必须判红。
#   （首版按"整文件里有没有 ROOT"判定 ⇒ 这份代码蒙混过关 ⇒ 守卫几乎恒真。）
_SCOPE_PROBE_DECOY = (
    "import os, subprocess\n"
    "ROOT = os.path.dirname(__file__)\n"
    "def bad():\n"
    "    return subprocess.run(['powershell', '-Command',\n"
    "        \"Get-CimInstance Win32_Process | Select-Object ProcessId, CommandLine\"],\n"
    "        capture_output=True, text=True)\n"
)
# 反向：① 同一语句里自带过滤 ② 只读映像名/父进程号 ③ **多段字符串拼接**（dev.py 的形态）
#      ④ docstring 里提到事故形态（说明文字不是代码）⇒ 都不得误报
_SCOPE_ALLOWED = (
    "import subprocess\n"
    "def ok(root):\n"
    "    return subprocess.run(['powershell', '-Command',\n"
    "        \"Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*' + root + '*' }\"],\n"
    "        capture_output=True, text=True)\n"
    "def ok2():\n"
    "    return subprocess.run(['powershell', '-Command',\n"
    "        \"Get-CimInstance Win32_Process -Filter \\\"Name='x.exe'\\\" | Select-Object ProcessId\"],\n"
    "        capture_output=True, text=True)\n"
    "def ok3(root):\n"
    "    ps = (\"Get-CimInstance Win32_Process | \"\n"
    "          \"Where-Object { $_.CommandLine -like '*' + root + '*' }\")\n"
    "    return ps\n"
    "def ok4():\n"
    "    '''事故记述：Get-CimInstance Win32_Process 全量 + 读 CommandLine。'''\n"
    "    return 1\n"
)


def _selftest() -> list[str]:
    problems: list[str] = []
    hits = scan_source(_SELFTEST_PROBE, "<selftest-probe>")
    expected = 4          # exec / eval / os.system / shell=True
    if len(hits) != expected:
        problems.append(
            "判别力自检失败：探针含 %d 处违规，同一判据只报出 %d 处（%s）—— 判据漏判或过判"
            % (expected, len(hits), hits))
    # 反向：有意放行的形态不得误报（防过判把仓库卡死）
    allowed_hits = scan_source(_SELFTEST_ALLOWED, "<selftest-allowed>")
    if allowed_hits:
        problems.append("判别力自检失败：有意放行的形态被误报（过判）：%s" % allowed_hits)
    # 作用域维度：无作用域的进程枚举必须判红
    scope_hits = scan_process_scope(_SCOPE_PROBE, "<scope-probe>")
    if not scope_hits:
        problems.append("判别力自检失败：无作用域的进程枚举未判红（恒真）")
    # 【2026-07-20 独立评审实测的假绿】作用域标记在**另一条语句**里 ⇒ 仍须判红
    scope_decoy = scan_process_scope(_SCOPE_PROBE_DECOY, "<scope-decoy>")
    if not scope_decoy:
        problems.append("判别力自检失败：作用域标记在别的语句里也能蒙混过关（恒真）")
    scope_allowed = scan_process_scope(_SCOPE_ALLOWED, "<scope-allowed>")
    if scope_allowed:
        problems.append("判别力自检失败：有意放行的作用域形态被误报（过判）：%s" % scope_allowed)
    # .ps1 编码维度：三格正反都要有（缺 BOM 必报 / 带 BOM 不误报 / 纯 ASCII 不误报）
    ps1_bad = scan_ps1_bytes("# 中文注释\r\nWrite-Host '炸'\r\n".encode("utf-8"), "<ps1-no-bom>")
    if not ps1_bad:
        problems.append("判别力自检失败：含非 ASCII 且无 BOM 的 .ps1 未判红（恒真）")
    ps1_good = scan_ps1_bytes(b"\xef\xbb\xbf" + "# 中文注释\r\nWrite-Host '好'\r\n".encode("utf-8"),
                              "<ps1-with-bom>")
    if ps1_good:
        problems.append("判别力自检失败：合规形态被误报（过判）：%s" % ps1_good)
    ps1_ascii = scan_ps1_bytes(b"# plain ascii\r\nWrite-Host 'ok'\r\n", "<ps1-ascii>")
    if ps1_ascii:
        problems.append("判别力自检失败：纯 ASCII 脚本被过判：%s" % ps1_ascii)
    ps1_mojibake = scan_ps1_bytes(b"\xef\xbb\xbf\xfe\xff not utf-8", "<ps1-bad-bytes>")
    if not ps1_mojibake:
        problems.append("判别力自检失败：带 BOM 却非合法 UTF-8 的 .ps1 未判红（恒真）")
    return problems


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="构建/测试脚本禁用 exec/eval/os.system/shell=True（S16/S17）")
    ap.add_argument("--selftest", action="store_true", help="判别力自检（注入违规源码必须判红）")
    ap.add_argument("--root", default=_ROOT)
    args = ap.parse_args(argv)

    print("===== _verify_no_shell_exec =====")
    if args.selftest:
        problems = _selftest()
        for p in problems:
            print("  FAIL " + p)
        if problems:
            print("----- 结果：FAIL -----")
            return 1
        print("  判别力自检：违规源码 4/4 检出、干净源码 0 误报 ✓")
        print("  判别力自检（作用域维度）：无作用域的进程枚举 1/1 检出、"
              "有作用域/只读映像名 0 误报 ✓")
        print("  判别力自检（.ps1 编码维度）：无 BOM 的非 ASCII 脚本 1/1 检出、"
              "带 BOM/纯 ASCII 0 误报、非法字节 1/1 检出 ✓")
        print("----- 结果：PASS -----")
        return 0

    problems = scan_tree(args.root)
    if problems:
        for p in problems:
            print("  FAIL " + p)
        print("  请改用：ast.literal_eval（取字面量）/ subprocess.run([argv…], check=False)"
              " / .ps1 存成 UTF-8 带 BOM")
        print("----- 结果：FAIL -----")
        return 1
    scanned = sum(1 for _ in iter_targets(args.root))
    ps1_scanned = sum(1 for _ in iter_ps1_targets(args.root))
    print("  扫描 %d 个 .py + %d 个 .ps1：tools/ + tests/ + packaging/*.spec + web/desktop_shell.py"
          % (scanned, ps1_scanned))
    print("----- 结果：PASS（无 exec/eval/os.system/shell=True；.ps1 编码形态合规）-----")
    return 0


if __name__ == "__main__":
    sys.exit(main())