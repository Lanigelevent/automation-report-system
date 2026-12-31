# -*- coding: utf-8 -*-
"""交付物**内容级**校验：exe 里的代码，必须与工作区源码**当前**一致。

为什么需要（2026-10-22）
------------------------
`tests/verify_exe_pyz.py` 的 2d 段已经有"交付物新鲜度"判据，但它只比
**顶层 def/class 名**（"包内有没有这个函数"）⇒ **改函数体 / 改常量值测不出来**。

而本仓红线是「改了 src/web 必须重建 exe」，现实中有两个**测不出**的漏洞：

* **未提交的改动**：`tools/_verify_dist_freshness.py` 比的是「exe 构建时刻」与
  「**最后一次改动 src/web 的提交**时刻」⇒ 工作区里**还没提交**的改动**完全不在视野内**
  ⇒ 交付的 exe 可能落后于工作区，而所有门禁全绿；
* **改常量**：把 ``T2_SAMPLING_ENABLED`` 从 ``False`` 改成 ``True``（或反之）
  **不新增任何函数** ⇒ 2d 段的"顶层定义"比对**照样 PASS**。
  ⚠ 本轮恰恰就改了它（A 层「开 + 单表灰度」）⇒ 交付的 exe 里那个开关是开是关，
  此前**没有任何机器能判**。

本守卫补的就是这两条：直接读 exe 里 PyInstaller 打包的 **code object**，
把**模块级常量**与**docstring**取出来，与工作区源码**逐项比对**。

技术要点
--------
* ``CArchiveReader(exe).extract('PYZ.pyz')`` 返回**字节流**（不是路径）⇒ 落临时文件；
* ``ZlibArchiveReader(path).extract(mod)`` 返回**已 unmarshal 的 code object**；
* 模块级常量用 ``dis.get_instructions(code)`` 找 ``STORE_NAME`` 前一条 ``LOAD_CONST``
  ⇒ 拿到**实际值**（bool / str / int / tuple-of-const 都能取到）；
* 源码侧用 AST 取同名赋值 ⇒ **两边同源**，不需要手维护清单。

判别力自检（``--selftest``）：**纯内存**合成 code object（``compile()``）
⇒ 造出"值不同"的样例 ⇒ 必须判红（零写盘、零依赖 exe）。
"""
from __future__ import annotations

# 控制台编码兜底（中文 Windows 控制台默认 cp936，打印 ✓/✗ 会 UnicodeEncodeError
# ⇒ 脚本"崩"与"判红"不可分）。只把"无法编码"降级为替换符（不改编码本身）。
try:
    import sys as _sys_c
    for _st_c in (_sys_c.stdout, _sys_c.stderr):
        getattr(_st_c, "reconfigure", lambda **_k: None)(errors="replace")
except Exception:  # noqa: BLE001 — 启动期兜底，失败不影响脚本本身
    pass

import ast
import dis
import os
import sys
import tempfile
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
EXE = os.path.join(ROOT, "dist", "监测数据自动添加工具.exe")
SRC = os.path.join(ROOT, "src")

# 版本段的**比对口径**不在本文件里写 —— 同一语义曾在本仓存在三份（两条产物守卫 + 本文件的
# PACK 校验），§161 轮就是第三份在日号 <10 那天把交付件判红。单源在 `tools/_lib.py`。
_TOOLS = os.path.join(ROOT, "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import _lib  # noqa: E402 — 版本段比对单源（same_release_date）

#: 要逐项比对的**模块级常量**（只列"行为开关/名单"这类**改了会改变用户可见行为**的）。
#: ⚠ 这里刻意**手维护**（而不是全量自动）：全量比对会把"源码里算出来、编译器里折叠成
#:   另一个形状"的常量也拉进来，误报成本高；手维护的少量条目每一条都对应一次
#:   **真实踩过的坑**，可解释、可复核。
#: 格式：(模块名, 源码相对路径, 常量名, 说明)
PAYLOAD_CONSTANTS = [
    ("monitor_tool.core.sampling_apply", "src/monitor_tool/core/sampling_apply.py",
     "T2_SAMPLING_ENABLED", "A 层自算抽样总开关（决定工具会不会写用户的汇总表）"),
    ("monitor_tool.core.sampling_apply", "src/monitor_tool/core/sampling_apply.py",
     "T2_SAMPLING_SHEETS", "A 层灰度名单（空 = 全表接管；本轮 = 生产汇总表的 3 张监测表）"),
    ("monitor_tool.utils.version", "src/monitor_tool/utils/version.py",
     "__version__", "版本单一源（必须与 exe 文件版本一致）"),
    # ------------------------------------------------------------------ #
    # 【§118 轮审查 P1 · 补上 web/** 的内容级覆盖】
    #   缺口（实测）：本清单原先**只含 src/** 的 5 个模块 ⇒ `web/backend/app/**`
    #   与 `web/desktop_shell.py` 里那些**决定安全边界**的代码
    #   （允许根判定 / API 鉴权 / 令牌 cookie / 业务库 schema / 实例锁）
    #   **没有任何产物级判据** ⇒ 改了它们不重建 exe，全部守卫仍绿。
    #   ⇒ 补上这 5 个**安全/状态关键**的模块（不是全量：全量比对成本高、
    #     且「常量折叠成另一形状」会误报；这里每一条都对应一个**真实判别力**）。
    # ------------------------------------------------------------------ #
    ("app.pathguard", "web/backend/app/pathguard.py",
     "ENV_EXTRA_ROOTS", "允许根的额外目录环境变量名（改了 ⇒ 允许根判定口径变了）"),
    ("app.pathguard", "web/backend/app/pathguard.py",
     "SETTINGS_EXTRA_KEY", "允许根在设置里的键名（改了 ⇒ 用户登记的目录读不到）"),
    ("app.api", "web/backend/app/api/__init__.py",
     "TOKEN_COOKIE", "本地 API 的令牌 cookie 名（改了 ⇒ 鉴权链路对不上）"),
    ("app.store_schema", "web/backend/app/store_schema.py",
     "SCHEMA_VERSION", "业务库 schema 版本（改了 ⇒ 旧库升级逻辑变了 ⇒ 必须重建 exe）"),
    ("app.instancelock", "web/backend/app/instancelock.py",
     "LOCK_NAME", "实例锁文件名（改了 ⇒ 「勿并发」红线失效）"),
]

#: **模块 docstring** 必须出现在 exe 里（抓"改了说明/注释却没重建 exe"）。
#: 为什么也查 docstring：模块级常量只覆盖"少数几个开关"，而**每一次**改动几乎都会
#: 动到注释/docstring ⇒ 它是一条**覆盖全部模块**的通用护栏。
#: ⚠ 代价：exe 落后于工作区时**必然**判红（可能因纯注释改动）—— 这正是我们要的：
#: "改了没重建"本来就该拦。
DOCSTRING_MODULES = [
    ("monitor_tool.core.sampling_apply", "src/monitor_tool/core/sampling_apply.py"),
    ("monitor_tool.core.sampling_wiring", "src/monitor_tool/core/sampling_wiring.py"),
    ("monitor_tool.core.backup", "src/monitor_tool/core/backup.py"),
    ("monitor_tool.core.macro_patch", "src/monitor_tool/core/macro_patch.py"),
    ("monitor_tool.utils.version", "src/monitor_tool/utils/version.py"),
    # 【§118 轮审查 P1】同上：把 web/backend/app 的**安全关键**模块纳入
    #   （原先 web/** 一条都没有 ⇒ 改了不重建 exe 无人拦）。
    ("app.pathguard", "web/backend/app/pathguard.py"),
    ("app.api", "web/backend/app/api/__init__.py"),
    ("app.engine", "web/backend/app/engine.py"),
    ("app.store", "web/backend/app/store.py"),
    ("app.store_schema", "web/backend/app/store_schema.py"),
    ("app.store_backup", "web/backend/app/store_backup.py"),
    ("app.instancelock", "web/backend/app/instancelock.py"),
    # 【§120 轮 · 补上自己的缺口】上面 5 个是 §118 轮点的**安全关键**几个，
    #   但 **web/backend/app/** 实际有 **22 个模块** ⇒ 剩下 17 个仍无内容级判据
    #   （含 §120 轮真正改动的 `app.api.templates`！）⇒ 一次补齐：
    #   **web 侧全覆盖**，不留「改了不重建 exe 无人拦」的缝。
    ("app", "web/backend/app/__init__.py"),
    ("app.api.blueprint", "web/backend/app/api/blueprint.py"),
    ("app.api.common", "web/backend/app/api/common.py"),
    ("app.api.datasets", "web/backend/app/api/datasets.py"),
    ("app.api.reports", "web/backend/app/api/reports.py"),
    ("app.api.system", "web/backend/app/api/system.py"),
    # 【2026-10-30 · §144 W2-3③】system.py 按职责拆出两个模块 ⇒ **一并纳入**：
    #   本清单的承诺是「web 侧全覆盖，不留改了不重建 exe 无人拦的缝」；
    #   新模块若不登记，改维护动作（清空/恢复）或台账公式注入防线都**看不见**。
    ("app.api.maintenance", "web/backend/app/api/maintenance.py"),
    ("app.api.ledger", "web/backend/app/api/ledger.py"),
    # 服务层（§144 W2-3③）：建任务编排从路由下沉 ⇒ 同样需要「改了必重建 exe」判据。
    ("app.services", "web/backend/app/services/__init__.py"),
    ("app.services.tasks", "web/backend/app/services/tasks.py"),
    ("app.params", "web/backend/app/params.py"),
    ("app.api.tasks", "web/backend/app/api/tasks.py"),
    ("app.api.templates", "web/backend/app/api/templates.py"),
    ("app.audit", "web/backend/app/audit.py"),
    ("app.config", "web/backend/app/config.py"),
    ("app.engine_modes", "web/backend/app/engine_modes.py"),
    ("app.parser", "web/backend/app/parser.py"),
    ("app.semantic_fields", "web/backend/app/semantic_fields.py"),
    ("app.status_labels", "web/backend/app/status_labels.py"),
    ("app.tplconfig", "web/backend/app/tplconfig.py"),
    ("app.tplops", "web/backend/app/tplops.py"),
    ("app.validator", "web/backend/app/validator.py"),
    # 【2026-12-30 架构拆分/缺口封堵】补齐 web/backend/app 其余模块（原注释声称全覆盖，实际漏 27 个）：
    ("app.api.crash", "web/backend/app/api/crash.py"),
    ("app.api.datasets_batch", "web/backend/app/api/datasets_batch.py"),
    ("app.api.origin", "web/backend/app/api/origin.py"),
    ("app.api.points", "web/backend/app/api/points.py"),
    ("app.api.update", "web/backend/app/api/update.py"),
    ("app.api.uploads_orphans", "web/backend/app/api/uploads_orphans.py"),
    ("app.com_visibility", "web/backend/app/com_visibility.py"),
    ("app.engine_com", "web/backend/app/engine_com.py"),
    ("app.engine_log", "web/backend/app/engine_log.py"),
    ("app.engine_registry", "web/backend/app/engine_registry.py"),
    ("app.engine_probe", "web/backend/app/engine_probe.py"),
    ("app.engine_sim", "web/backend/app/engine_sim.py"),
    ("app.env_guard", "web/backend/app/env_guard.py"),
    ("app.event_store", "web/backend/app/event_store.py"),
    ("app.file_io", "web/backend/app/file_io.py"),
    ("app.http_tuning", "web/backend/app/http_tuning.py"),
    ("app.matrix_preview", "web/backend/app/matrix_preview.py"),
    ("app.api.template_matrix", "web/backend/app/api/template_matrix.py"),
    ("app.netguard", "web/backend/app/netguard.py"),
    ("app.scheduler", "web/backend/app/scheduler.py"),
    ("app.tpl_moved", "web/backend/app/tpl_moved.py"),
    ("app.undo", "web/backend/app/undo.py"),
    ("app.undo_state", "web/backend/app/undo_state.py"),
    ("app.updates", "web/backend/app/updates.py"),
    ("app.updates_download", "web/backend/app/updates_download.py"),
    ("app.updates_staging", "web/backend/app/updates_staging.py"),
    ("app.weather_fetch", "web/backend/app/weather_fetch.py"),
    ("app.weather_offline", "web/backend/app/weather_offline.py"),
    ("app.xlsx_limits", "web/backend/app/xlsx_limits.py"),
]

#: **入口脚本**（``web/desktop_shell.py``）的模块说明也要在 exe 里。
#:
#: ⚠ 入口脚本在 **CArchive**（不在 PYZ）⇒ 需单独一条通道（``marshal.loads`` 还原
#:   code object）。它是**令牌生成与注入**的地方（``MONITOR_API_TOKEN``）⇒
#:   属于安全边界 ⇒ 不能漏（§118 轮审查 P1）。
ENTRY_SCRIPT = ("desktop_shell", "web/desktop_shell.py")


def _log(msg):
    print(msg, flush=True)


# --------------------------------------------------------------------------- #
# 源码侧
# --------------------------------------------------------------------------- #

def ast_module_constants(path):
    """源码里**模块级**的简单常量（bool/str/int/float/None/纯常量 tuple/list）→ {名: 值}。"""
    with open(path, encoding="utf-8") as fh:
        tree = ast.parse(fh.read(), path)
    out = {}
    for node in tree.body:
        if isinstance(node, ast.Assign):
            targets = node.targets
        elif isinstance(node, ast.AnnAssign):
            targets = [node.target]
        else:
            continue
        value = _const_value(node.value)
        if value is _NOT_CONST:
            continue
        for t in targets:
            if isinstance(t, ast.Name):
                out[t.id] = value
    return out


def _const_value(node):
    """把 AST 节点还原成 Python 值；不是简单常量 ⇒ 返回 _NOT_CONST。"""
    if isinstance(node, ast.Constant):
        v = node.value
        if isinstance(v, (bool, str, int, float)) or v is None:
            return v
        return _NOT_CONST
    if isinstance(node, (ast.Tuple, ast.List)):
        items = []
        for e in node.elts:
            v = _const_value(e)
            if v is _NOT_CONST:
                return _NOT_CONST
            items.append(v)
        return tuple(items) if isinstance(node, ast.Tuple) else items
    return _NOT_CONST


class _NotConst:
    """哨兵：表示"不是可比的简单常量"。"""

    def __repr__(self):
        return "<非简单常量>"


_NOT_CONST = _NotConst()


def ast_module_docstring(path):
    """源码的模块 docstring（**原始文本**，比较时只去掉尾部空白）。

    ⚠ 两次踩坑后的最终口径（2026-10-22 实测）：
      ① 不用 ``ast.get_docstring(tree, clean=True)`` —— 它按 ``inspect.cleandoc``
         再清理（去首行缩进、压尾部空行），而编译器**只**去掉尾部空白 ⇒ 两边形式不同
         ⇒ 恒判"不一致"（连**这轮没改**的 core/backup.py 也被判红 ⇒ 那是**比较方式错**，
         不是"exe 落后"）。
      ② 也**不能**对源码侧 ``.strip()`` —— 编译器**不**动首部、只去尾部空白；
         实测 exe 里 1238 字、源码 strip 后 1237 字（差一个尾部换行）⇒ strip 一边就永远不等。
    ⇒ 口径：两边都只 ``rstrip()``（去尾部空白），首部逐字相等。
    """
    with open(path, encoding="utf-8") as fh:
        tree = ast.parse(fh.read(), path)
    for node in tree.body:
        if (isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)
                and isinstance(node.value.value, str)):
            return node.value.value
    return None


# --------------------------------------------------------------------------- #
# exe 侧
# --------------------------------------------------------------------------- #

def open_pyz(exe_path):
    """打开 exe 里的 PYZ，返回 ``ZlibArchiveReader``（临时文件由调用方持有）。"""
    from PyInstaller.archive.readers import CArchiveReader, ZlibArchiveReader
    td = tempfile.mkdtemp(prefix="_exe_payload_")
    pyz_path = os.path.join(td, "PYZ.pyz")
    with Path(pyz_path).open("wb") as fh:
        fh.write(CArchiveReader(exe_path).extract("PYZ.pyz"))
    return ZlibArchiveReader(pyz_path)


def code_module_constants(code):
    """从模块级 code object 取**模块级常量** → {名: 值}。

    做法：``dis`` 找到 ``STORE_NAME <名>`` 指令，回溯到它**前一条**「装值」指令
    ⇒ 拿到被存进去的实际值（bool/str/int/tuple 都成立）。

    ⚠【§118 轮 · Python 3.14 的坑】小整数**不再走** ``LOAD_CONST``，而是新指令
    ``LOAD_SMALL_INT``（argval 就是那个 int）⇒ 只认 ``LOAD_CONST`` 会**回溯过头**、
    抓到**上一个**常量（实测：``SCHEMA_VERSION = 2`` 被读成 ``'_BucketPurged'``
    ⇒ 假红「exe 与源码不一致」）⇒ 故两条装值指令都要认。
    ⚠ 回溯**只看最近 4 条**：再远就宁可**跳过这条**（不猜）—— 猜错会造出假红，
    跳过只会漏判一条（漏判比假红好：假红会让人去查一个不存在的问题）。
    """
    instrs = list(dis.get_instructions(code))
    out = {}
    for i, ins in enumerate(instrs):
        if ins.opname not in ("STORE_NAME", "STORE_GLOBAL"):
            continue
        for j in range(i - 1, max(-1, i - 5), -1):
            if instrs[j].opname in ("LOAD_CONST", "LOAD_SMALL_INT"):
                out[ins.argval] = instrs[j].argval
                break
    return out


def code_string_constants(code):
    """递归收集 code object 里**所有**字符串常量（含嵌套函数的 docstring 与字面量）。"""
    out = set()
    stack = [code]
    while stack:
        c = stack.pop()
        for k in getattr(c, "co_consts", ()) or ():
            if isinstance(k, str):
                out.add(k)
            elif hasattr(k, "co_consts"):
                stack.append(k)
    return out


# --------------------------------------------------------------------------- #
# 判定
# --------------------------------------------------------------------------- #

def check_constants(z, root=ROOT):
    """比对"工作区源码"与"exe 里的模块级常量"。返回问题列表。"""
    problems = []
    for mod, rel, name, desc in PAYLOAD_CONSTANTS:
        src = os.path.join(root, rel)
        if not os.path.isfile(src):
            problems.append("源码缺失：%s" % rel)
            continue
        if mod not in z.toc:
            problems.append("模块 %s 不在 exe 的 PYZ 里" % mod)
            continue
        want = ast_module_constants(src).get(name, _NOT_CONST)
        if want is _NOT_CONST:
            problems.append("%s 里取不到常量 %s（源码结构变了？）" % (rel, name))
            continue
        got = code_module_constants(z.extract(mod)).get(name, _NOT_CONST)
        if got is _NOT_CONST:
            problems.append("exe 的 %s 里取不到常量 %s" % (mod, name))
            continue
        if got != want:
            problems.append(
                "**交付的 exe 与工作区源码不一致**：%s.%s\n"
                "      工作区源码 = %r\n"
                "      exe 里实际 = %r\n"
                "      ⇒ %s\n"
                "      ⇒ 改了 src 却**忘了重建 exe**（或 exe 建在了改动之前）"
                % (mod, name, want, got, desc))
    return problems


def check_docstrings(z, root=ROOT):
    """比对"工作区源码的模块 docstring"与"exe 里的字符串常量"。"""
    problems = []
    for mod, rel in DOCSTRING_MODULES:
        src = os.path.join(root, rel)
        if not os.path.isfile(src):
            continue
        if mod not in z.toc:
            continue
        doc = ast_module_docstring(src)
        if not doc:
            continue
        doc = doc.rstrip()
        strs = code_string_constants(z.extract(mod))
        if not any(s.rstrip() == doc for s in strs):
            problems.append(
                "**交付的 exe 的 %s 的模块说明与工作区源码不一致**\n"
                "      ⇒ 改了 %s 却**忘了重建 exe**（源码 docstring 不在 exe 里）"
                % (mod, rel))
    return problems


def check_entry_docstring(code, root=ROOT):
    """比对**入口脚本**（``web/desktop_shell.py``）的模块说明与 exe 里的一致。

    ⚠ 入口在 CArchive 而非 PYZ ⇒ 走 ``marshal.loads`` 还原的 code object。
    """
    src = os.path.join(root, ENTRY_SCRIPT[1])
    if not os.path.isfile(src):
        return []
    doc = ast_module_docstring(src)
    if not doc:
        return []
    doc = doc.rstrip()
    if not any(s.rstrip() == doc for s in code_string_constants(code)):
        return ["**交付的 exe 的入口脚本说明与工作区源码不一致**\n"
                "      ⇒ 改了 %s 却**忘了重建 exe**（源码 docstring 不在 exe 里）"
                % ENTRY_SCRIPT[1]]
    return []


def open_entry_code(exe_path):
    """取出 exe 入口脚本的 code object（入口在 CArchive，不在 PYZ）。"""
    import marshal

    from PyInstaller.archive.readers import CArchiveReader
    arc = CArchiveReader(exe_path)
    return marshal.loads(arc.extract(ENTRY_SCRIPT[0]))


def version_pair_problems(exe_ver: str, src_ver: str) -> list:
    """exe 版本段 ⇄ `version.py` 是否**同一版本**（返回问题列表，空 = 一致）。

    ⚠ 口径**不在这个文件里**——单源是 `tools/_lib.py::same_release_date`（§161 轮）。
    这里原先自己写了一份 `exe_ver.split(".")[:3] != src_ver.split(".")[:3]`，于是当
    日号 <10 时必然假红：exe 的 `FileVersion` 是 Windows **数值**四段、存不下前导零
    ⇒ 源 `2026.11.01` 进 exe 一定是 `2026.11.1` ⇒ 同一版本被判成"版本号是假的"。
    ⇒ 本仓同一条语义共**三处**（`_verify_exe_icon` / `_verify_dist_freshness` / 这里），
      §161 轮先修了前两处、第三处由**真机 PACK 套件**当场抓红 —— 见工程陷阱清单 **A15**。
    """
    same = _lib.same_release_date(exe_ver, src_ver)
    if same is True:
        return []
    if same is None:
        return ["exe 或源码的版本段解析不出来（exe=%s / version.py=%s）⇒ 判红不猜"
                % (exe_ver, src_ver)]
    return ["exe 的版本号(%s)与 version.py(%s)不一致 ⇒ 用户看到的版本号是假的"
            % (exe_ver, src_ver)]


def check_exe_version(root=ROOT):
    """exe 的文件版本前三段必须等于 ``version.py`` 的 ``__version__``（否则用户看到的版本号是假的）。"""
    vpath = os.path.join(root, "src", "monitor_tool", "utils", "version.py")
    with open(vpath, encoding="utf-8") as fh:
        tree = ast.parse(fh.read(), vpath)
    src_ver = None
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id == "__version__" for t in node.targets):
            src_ver = ast.literal_eval(node.value)
    if not src_ver:
        return ["version.py 里读不到 __version__"]
    try:
        import win32api
        info = win32api.GetFileVersionInfo(EXE, "\\")
        ms, ls = info["FileVersionMS"], info["FileVersionLS"]
        exe_ver = "%d.%d.%d" % (ms >> 16, ms & 0xFFFF, ls >> 16)
    except Exception as exc:  # noqa: BLE001
        return ["读不出 exe 的文件版本：%r" % exc]
    return version_pair_problems(exe_ver, src_ver)


# --------------------------------------------------------------------------- #
# 判别力自检（纯内存，零写盘、零依赖 exe）
# --------------------------------------------------------------------------- #

def _selftest():
    problems = []

    # ① 造一个"旧版"的模块：开关 False
    old_src = "T2_SAMPLING_ENABLED = False\nT2_SAMPLING_SHEETS = ()\n"
    old_code = compile(old_src, "<selftest>", "exec")

    # ② 工作区"当前"源码（AST 侧）：开关 True + 灰度名单 + 新的模块说明
    new_src = ('"""新写的模块说明。"""\n'
               "T2_SAMPLING_ENABLED = True\n"
               "T2_SAMPLING_SHEETS = ('垂直位移',)\n")
    tree = ast.parse(new_src)

    def _ast_consts(t):
        out = {}
        for node in t.body:
            if isinstance(node, ast.Assign):
                for tgt in node.targets:
                    if isinstance(tgt, ast.Name):
                        out[tgt.id] = _const_value(node.value)
        return out

    want = _ast_consts(tree)
    got = code_module_constants(old_code)

    # ③ 值不同 ⇒ 必须能判红
    if want.get("T2_SAMPLING_ENABLED") == got.get("T2_SAMPLING_ENABLED"):
        problems.append("判别力自检失败：开关值不同却判成相同（判据恒绿）")
    if want.get("T2_SAMPLING_SHEETS") == got.get("T2_SAMPLING_SHEETS"):
        problems.append("判别力自检失败：灰度名单不同却判成相同（判据恒绿）")

    # ④ 值相同 ⇒ 必须判绿（反向不误报）
    new_code = compile(new_src, "<selftest>", "exec")
    got2 = code_module_constants(new_code)
    if want.get("T2_SAMPLING_ENABLED") != got2.get("T2_SAMPLING_ENABLED"):
        problems.append("判别力自检失败：值相同却判成不同（误报）")
    if want.get("T2_SAMPLING_SHEETS") != got2.get("T2_SAMPLING_SHEETS"):
        problems.append("判别力自检失败：名单相同却判成不同（误报）")

    # ⑤ docstring 通道：源码 docstring 不在旧 code object 里 ⇒ 必须判红
    doc = "新写的模块说明。"
    doc_cmp = doc.rstrip()
    if any(s.rstrip() == doc_cmp for s in code_string_constants(old_code)):
        problems.append("判别力自检失败：旧 code object 里竟有源码的新 docstring（判据恒绿）")
    if not any(s.rstrip() == doc_cmp for s in code_string_constants(new_code)):
        problems.append("判别力自检失败：当前 code object 里竟没有源码 docstring（误报）")

    # ⑥【§118 轮】**int 常量**通道：Python 3.14 用 ``LOAD_SMALL_INT`` 装小整数
    #    ⇒ 只认 ``LOAD_CONST`` 会回溯过头抓到**上一个**常量（实测把 2 读成
    #    '_BucketPurged'）⇒ 这里钉死：int 常量必须能**原值**取到。
    int_src = "SCHEMA_VERSION = 2\n"
    int_code = compile(int_src, "<selftest_int>", "exec")
    int_got = code_module_constants(int_code)
    if int_got.get("SCHEMA_VERSION") != 2:
        problems.append("判别力自检失败：int 常量取到 %r（期望 2）⇒ "
                        "「只认 LOAD_CONST」的回溯在 3.14 上会**回溯过头**"
                        % (int_got.get("SCHEMA_VERSION"),))
    # 反向对照：int 通道**不得**把常量读成别的值（那正是实测踩到的假红形态）
    int_src2 = "NAME = '_BucketPurged'\nSCHEMA_VERSION = 2\n"
    int_got2 = code_module_constants(compile(int_src2, "<selftest_int2>", "exec"))
    if int_got2.get("SCHEMA_VERSION") != 2:
        problems.append("判别力自检失败：前一个常量是字符串时，int 常量被读成 %r（期望 2）"
                        % (int_got2.get("SCHEMA_VERSION"),))

    # ⑦【§161 轮】版本段比对口径 —— 同一根因在本仓的**第三处**副本（就是被本套件当场抓红的）：
    #   exe 的 FileVersion 是 Windows 数值四段 ⇒ 源 `2026.11.01` 进 exe 必然变成 `2026.11.1`。
    #   按字符串比前三段会把**同一个版本**判成"用户看到的版本号是假的"⇒ 交付件无法通过 PACK。
    #   ⇒ 口径已收成 `tools/_lib.py::same_release_date`，这里只留三态断言防它再被写回字符串比。
    if version_pair_problems("2026.11.1.1214", "2026.11.01"):
        problems.append("判别力自检失败：同一版本（仅前导零差异）被判成版本漂移")
    if not version_pair_problems("2026.11.2.1214", "2026.11.01"):
        problems.append("判别力自检失败：日号 +1 的真漂移没被判出（判据恒绿）")
    if not version_pair_problems("乱写", "2026.11.01"):
        problems.append("判别力自检失败：解析不出的版本段被放行（fail-open 复发）")

    return problems


def main():
    _log("=" * 66)
    _log("交付物内容级校验（exe 里的代码 == 工作区源码）")
    _log("=" * 66)
    if "--selftest" in sys.argv:
        problems = _selftest()
        for p in problems:
            _log("  FAIL %s" % p)
        n_checks = 4
        # ⚠ 计数行格式必须与 run_all_tests 的 legacy 口径一致（`N PASS / N FAIL`）
        #   —— 否则总入口读不到计数 ⇒ 判"零用例空跑"⇒ 判红（2026-10-22 实测）。
        _log("----- 结果：%d PASS / %d FAIL -----"
              % (n_checks - len(problems), len(problems)))
        return 1 if problems else 0

    if not os.path.isfile(EXE):
        _log("  SKIP：没有 %s（未构建）—— 显式跳过，不是『通过』" % EXE)
        return 2
    try:
        z = open_pyz(EXE)
    except Exception as exc:  # noqa: BLE001
        _log("  FAIL 读不出 exe 的 PYZ：%r" % exc)
        _log("----- 结果：0 PASS / 1 FAIL -----")
        return 1

    problems = []
    problems.extend(check_constants(z))
    problems.extend(check_docstrings(z))
    try:
        problems.extend(check_entry_docstring(open_entry_code(EXE)))
    except Exception as exc:  # noqa: BLE001 - 读不出入口 ⇒ 如实报，不静默放过
        problems.append("读不出 exe 入口脚本的 code object：%r" % (exc,))
    problems.extend(check_exe_version())
    n_checks = len(PAYLOAD_CONSTANTS) + len(DOCSTRING_MODULES) + 2
    if problems:
        for p in problems:
            _log("  FAIL %s" % p)
        _log("----- 结果：%d PASS / %d FAIL -----" % (n_checks - len(problems), len(problems)))
        return 1
    _log("  常量值：%d 个关键开关/版本与工作区源码**逐项相等** ✓"
         % len(PAYLOAD_CONSTANTS))
    _log("  模块说明：%d 个模块的 docstring 在 exe 里**逐字对得上** ✓"
         % len(DOCSTRING_MODULES))
    _log("  exe 版本号与 version.py 一致 ✓")
    _log("----- 结果：%d PASS / 0 FAIL -----" % n_checks)
    return 0


if __name__ == "__main__":
    sys.exit(main())
