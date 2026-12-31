# -*- coding: utf-8 -*-
"""J1 · 打包 spec 路径静态校验（2026-10-06 改写）。

为什么需要它
------------
交付物是 **exe**，但 CI 此前只验源码：``verify_exe_pyz.py`` 需 ``--with-pack``、
CI 从不跑 dist。历史故障模式（A2 外壳：任务线程缺 CoInitialize、界面点「生成报表」
2 秒即失败）正是「主套件 + E2E 全绿但 exe 跑不通」—— 源码全对、打包产物是坏的。
本脚本把**打包配置本身**纳入门禁，且**秒级、零 exe 依赖**（不构建、不导入
PyInstaller），因此可以在每次 CI 上无条件阻断。

它抓什么（都是"构建期静默、运行期才炸"的那一类）
------------------------------------------------
1. **hiddenimports 指向的模块不存在**：项目约定「子模块一律显式声明」，
   而新增模块后忘记登记，PyInstaller 只打一条 Warning 就继续 —— 产出
   「能启动、一 import 就 ModuleNotFoundError」的废 exe（spec 头部注释已
   记录过这个真实事故：构建解释器缺 flask，打出 15.3MB 废产物）。
2. **反向**：源码新增了模块但 spec **没登记**（本脚本的 2 号检查）。
   这是 verify_exe_pyz 的"读 dist"版之外的**上游防御**，能在没有 dist 时就抓到。
3. **入口脚本 / runtime_hooks / icon / datas 引用的仓库内路径不存在**。
4. **``pathex`` 顺序**：``src/`` 下有 ``app.py``，与 ``web/backend/app/`` 包**同名**。
   ``src`` 在前则 ``import app`` 解析成那个模块 → ``app.api`` 等子模块全部缺失 →
   构建日志只有 6 条 Hidden import not found，**构建"成功"而运行崩溃**。
   交付 spec 的 pathex 必须 ``web/backend`` 在 ``src`` 之前。

为什么改成 ast 解析而不是 exec（2026-10-06）
-------------------------------------------
旧实现向 spec 注入 PyInstaller 内置名的桩然后 `exec` 它。这有两个问题：
  · **有副作用**：spec 求值期会**写入** `build/version_info.txt`（以写模式打开）、
    缺依赖时 `SystemExit` —— 一个"只读校验脚本"却改了仓库；
  · **只覆盖兜底 spec**：真正交付的 WebView spec 压根没被检查。
本脚本改为 `ast.parse`（**不执行**），两个 spec 都查，且零副作用。

显式跳过 vs 判红（项目铁律）
---------------------------
本脚本**无外部依赖**，故配置类问题一律判红、绝不静默跳过。唯一按环境豁免的是
「第三方包本机未安装」—— 那是 runner 环境问题、不是配置缺陷，显式 SKIP 并列出。

运行： py -3 tools/_verify_spec_paths.py
退出码：0 = 通过；1 = 有配置缺陷。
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


import ast
import os
import re
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PACKAGING = os.path.join(ROOT, "packaging")

# 2026-10-17：项目模块（monitor_tool.* / app.*）已改为 spec **构建期从源码树派生**
# （packaging/spec_modules.derive_project_modules），spec 里不再有字面量清单，
# 故 AST 抽不到。这里与 spec 共用同一个派生入口（不复制逻辑），
# 把派生结果并入 declared，反向覆盖校验才不会因为"抽不到字面量"而假红。
if PACKAGING not in sys.path:
    sys.path.insert(0, PACKAGING)
from spec_modules import derive_project_modules as _derive_project_modules  # noqa: E402

# 交付（WebView，主交付物）与兜底（Tkinter）。交付 spec 缺失即判红。
SPEC_DELIVERED = "监测报表平台_WebView.spec"
SPEC_FALLBACK = "监测数据自动添加工具.spec"

# 第三方包：由构建环境提供而非仓库提供。本机装了就要求 spec 登记、没装则显式
# SKIP —— 避免在没装 pywin32 的机器上把门禁整块判红（那是环境问题不是配置缺陷）。
_THIRD_PARTY = {
    "win32com", "pythoncom", "webview", "clr", "clr_loader", "pythonnet",
    "uiautomation", "werkzeug", "jinja2", "itsdangerous", "markupsafe",
    "blinker", "bottle", "proxy_tools", "cffi", "_cffi_backend", "flask",
    "click", "openpyxl", "typing_extensions",
}

# 计数脚手架单源（§128 轮 · 台账 N5）：原先自带一份与另三个守卫逐字相同的
# PASS/FAIL/SKIP + ok/bad/skip ⇒ 别名转发到 tools/_lib.py，调用点不改（零行为变化）。
import _lib  # noqa: E402 — sys.path[0] 即 tools/，脚本式运行可直接导入

ok = _lib.ok
bad = _lib.bad
skip = _lib.skip


def _rel(p):
    try:
        return os.path.relpath(p, ROOT).replace(os.sep, "/")
    except ValueError:
        return p


# --------------------------------------------------------------------------- #
# spec 解析（**不执行**，零副作用）
# --------------------------------------------------------------------------- #
def _parse_spec(path):
    """ast 解析 .spec（utf-8-sig：spec 带 BOM，compile() 不容忍）。"""
    with open(path, encoding="utf-8-sig") as fh:
        return ast.parse(fh.read(), path)


def _str_literals(tree, kwarg):
    """抽某个关键字参数里出现的字符串字面量（hiddenimports / runtime_hooks…）。"""
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.keyword) and node.arg == kwarg:
            for elt in ast.walk(node.value):
                if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                    out.append(elt.value)
    return out


def _pathex_exprs(tree):
    for node in ast.walk(tree):
        if isinstance(node, ast.keyword) and node.arg == "pathex":
            if isinstance(node.value, ast.List):
                return [ast.unparse(e) for e in node.value.elts]
    return []


_JOIN_RE = re.compile(
    r"^(?:_?os\.path\.join)\("
    r"(?P<base>ROOT|_os\.path\.dirname\(SPECPATH\)|SPECPATH)"
    r"(?P<args>(?:\s*,\s*'[^']*')*)\s*\)$")


def _join_args(expr):
    """抽出 ``os.path.join(base, 'a', 'b')`` 里的字符串参数（保持顺序）。"""
    m = _JOIN_RE.match(expr.replace(" ", ""))
    if not m:
        return None, None
    args = re.findall(r"'([^']*)'", m.group("args"))
    return m.group("base"), args


def _resolve_repo_expr(spec_path, expr):
    """把 spec 里的路径表达式解析成仓库内绝对路径；无法静态解析时返回 None。

    识别两个 spec 实际使用的三种写法：
      · ``ROOT``                              → 仓库根
      · ``_os.path.join(ROOT, 'src')``         → 仓库根/src
      · ``os.path.join(SPECPATH, 'hook.py')``  → packaging/hook.py
      · ``_os.path.join(ROOT, 'web', 'desktop_shell.py')``（多段）
    """
    norm = expr.replace(" ", "")
    if norm in ("ROOT", "_os.path.dirname(SPECPATH)", "os.path.dirname(SPECPATH)"):
        return ROOT
    base, args = _join_args(norm)
    if base is None:
        return None
    root = os.path.dirname(spec_path) if base == "SPECPATH" else ROOT
    return os.path.normpath(os.path.join(root, *args)) if args else root


def _entry_exprs(tree):
    """Analysis 的第一个位置参数即入口脚本（list 字面量）。"""
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "Analysis" and node.args:
            first = node.args[0]
            elts = first.elts if isinstance(first, ast.List) else [first]
            return [ast.unparse(e) for e in elts]
    return []


def _datas_entries(tree):
    """抽 ``datas=[...]`` 的 ``(源, 目标)`` 二元组。

    ⚠ datas 元素是 **打包二元组**：``(_WEB_STATIC, 'app/static')`` —— 源在仓库里、
    目标是 exe 内的相对路径。只查源（见调用处注释）。
    元素也可能是变量（``datas=[]`` / ``datas=[('app/static','app/static')] + _wv_datas``），
    静态解析不出的返回 (表达式文本, None) 交给调用处按"含分隔符即包内目标"跳过。
    """
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.keyword) and node.arg == "datas":
            for elt in (node.value.elts if isinstance(node.value, ast.List) else []):
                if isinstance(elt, ast.Tuple) and len(elt.elts) == 2:
                    out.append((ast.unparse(elt.elts[0]), ast.unparse(elt.elts[1])))
                else:
                    out.append((ast.unparse(elt), None))
    return out


# --------------------------------------------------------------------------- #
# 模块可解析性（对应 PyInstaller 的搜索语义）
# --------------------------------------------------------------------------- #
def _module_exists(mod, search_dirs):
    top = (mod or "").split(".")[0]
    if not top:
        return True
    for d in search_dirs:
        if not d or not os.path.isdir(d):
            continue
        if os.path.isfile(os.path.join(d, top + ".py")):
            return True
        if os.path.isfile(os.path.join(d, top, "__init__.py")):
            return True
    return False


def _installed(mod):
    import importlib.util
    try:
        return importlib.util.find_spec(mod.split(".")[0]) is not None
    except (ImportError, ValueError, ModuleNotFoundError):
        return False


def _pkg_modules(pkg_dir, prefix):
    """枚举**包目录**下的模块名（跳过缓存目录）。

    ``pkg_dir`` 是包自身目录（如 ``<ROOT>/src/monitor_tool``、``<ROOT>/web/backend/app``），
    ``prefix`` 是包名。约定与 ``verify_exe_pyz._enumerate_package_modules`` 一致：
      · ``<pkg>/__init__.py``       → ``prefix``
      · ``<pkg>/core/run_core.py``  → ``prefix.core.run_core``
    ⚠ 只扫**包目录内部**，不扫它的上级 —— 上级里住着入口脚本
    （``src/app.py`` 与 ``web/backend/run.py``），它们不是包内模块。
    这也顺带避开了 ``src/app.py`` 与 ``web/backend/app`` 包的同名歧义。
    """
    out = set()
    if not os.path.isdir(pkg_dir):
        return out
    for dp, dn, fs in os.walk(pkg_dir):
        dn[:] = [d for d in dn if d not in ("__pycache__", ".venv", "node_modules",
                                            ".mypy_cache", ".ruff_cache")]
        for f in fs:
            if not f.endswith(".py"):
                continue
            rel = os.path.relpath(os.path.join(dp, f), pkg_dir).replace(os.sep, "/")
            parts = rel[:-3].split("/")
            if parts[-1] == "__init__":
                parts = parts[:-1]          # 包自身：monitor_tool.core
            if parts:
                out.add(".".join([prefix] + parts))
    return out


# --------------------------------------------------------------------------- #
# 单个 spec 的校验
# --------------------------------------------------------------------------- #
def check_spec(spec_name, is_delivered):
    path = os.path.join(PACKAGING, spec_name)
    label = "交付(WebView)" if is_delivered else "兜底(Tkinter)"
    if not os.path.isfile(path):
        if is_delivered:
            bad("读取 %s spec" % label, "文件不存在：%s（唯一发货的那份）" % _rel(path))
        else:
            skip("兜底 spec 不存在（%s）" % _rel(path))
        return
    try:
        tree = _parse_spec(path)
    except (OSError, SyntaxError) as e:
        bad("解析 %s spec" % label, "%s: %s" % (type(e).__name__, e))
        return

    pathex = [_resolve_repo_expr(path, e) for e in _pathex_exprs(tree)]
    declared = set(_str_literals(tree, "hiddenimports"))

    with open(path, encoding="utf-8-sig") as fh:
        src_text = fh.read()
    # spec 是否走了「派生」路径：走了就把派生结果并入 declared（同一入口、同一真源）。
    # 若 spec 悄悄改回手工清单而不再派生，此处不并入 —— 于是漏登记的模块会
    # 在下方 2) 反向校验里如实判红（不会假绿）。
    if re.search(r"derive_project_modules\s*\(", src_text):
        declared |= set(_derive_project_modules(ROOT, include_app=is_delivered))

    # --- 1) hiddenimports 声明的模块必须解析得到 ---
    if not declared:
        bad("%s spec 含 hiddenimports" % label, "未解析到任何条目 —— 解析逻辑可能已失效")
    else:
        missing, env_missing = [], []
        for m in sorted(declared):
            if _module_exists(m, [p for p in pathex if p]):
                continue
            if m.split(".")[0] in _THIRD_PARTY:
                if _installed(m):
                    continue
                env_missing.append(m)
            else:
                missing.append(m)
        if missing:
            bad("%s spec hiddenimports 全部可解析（%d 个）" % (label, len(declared)),
                "仓库内找不到（新增模块忘记登记？）：%s" % missing)
        else:
            ok("%s spec hiddenimports 全部可解析（%d 个）" % (label, len(declared)))
        if env_missing:
            skip("%s spec 有 %d 个第三方包本机未装（环境问题，不判红）：%s"
                 % (label, len(env_missing), env_missing))

    # --- 2) 反向：包内全量模块都必须在 hiddenimports 登记 ---
    # ⚠ 只有**交付** spec 才要求覆盖 app 包：兜底 Tkinter 版不含 Web 后端
    #   （它的入口是 src/app.py，交付入口是 web/desktop_shell.py），
    #   拿交付口径去要求兜底 spec 是本脚本第一版的误报。
    pkgs = [(os.path.join(ROOT, "src", "monitor_tool"), "monitor_tool")]
    if is_delivered:
        pkgs.append((os.path.join(ROOT, "web", "backend", "app"), "app"))
    else:
        print("  [信息] 兜底 spec 不含 Web 后端（入口 src/app.py），跳过 app 包覆盖校验")
    for pkg_dir, prefix in pkgs:
        mods = _pkg_modules(pkg_dir, prefix)
        if not mods:
            skip("%s spec：%s 包目录不存在，跳过反向覆盖校验" % (label, prefix))
            continue
        undeclared = sorted(m for m in mods if m not in declared)
        if undeclared:
            bad("%s spec 登记 %s 全部模块" % (label, prefix),
                "源码有但未登记：%s" % undeclared)
        else:
            ok("%s spec 覆盖 %s 全部模块（%d 个）" % (label, prefix, len(mods)))

    # --- 3) 入口脚本存在 ---
    entries = [_resolve_repo_expr(path, e) for e in _entry_exprs(tree)]
    entries = [e for e in entries if e]
    if entries:
        gone = [_rel(p) for p in entries if not os.path.isfile(p)]
        if gone:
            bad("%s spec 入口脚本存在" % label, "找不到：%s" % gone)
        else:
            ok("%s spec 入口脚本存在（%s）" % (label, [_rel(p) for p in entries]))
    else:
        skip("%s spec 入口表达式无法静态解析（未做断言）" % label)

    # --- 4) pathex：目录存在 + 顺序 ---
    if any(p is None for p in pathex):
        skip("%s spec pathex 含无法静态解析的表达式（未做顺序断言）" % label)
    else:
        gone = [_rel(p) for p in pathex if not os.path.isdir(p)]
        if gone:
            bad("%s spec pathex 目录均存在" % label, "找不到：%s" % gone)
        else:
            ok("%s spec pathex 目录均存在：%s" % (label, [_rel(p) for p in pathex]))
        if is_delivered:
            names = [os.path.normcase(os.path.normpath(p)) for p in pathex]
            i_be = next((i for i, d in enumerate(names)
                         if d.endswith(os.path.join("web", "backend"))), None)
            i_src = next((i for i, d in enumerate(names) if d.endswith("src")), None)
            if i_be is None or i_src is None:
                bad("交付 spec pathex 同含 web/backend 与 src",
                    "未能同时定位（pathex=%s）" % [_rel(p) for p in pathex])
            elif i_be > i_src:
                bad("交付 spec pathex 顺序：web/backend 在 src 之前",
                    "实际 %s —— src 在前会让 `import app` 解析成 src/app.py，"
                    "app.api 等子模块全缺（构建仅 6 条 Warning、运行崩溃）"
                    % [os.path.basename(p) for p in pathex])
            else:
                ok("交付 spec pathex 顺序正确：web/backend(%d) 在 src(%d) 之前" % (i_be, i_src))

    # --- 5) runtime_hooks / hookspath / datas 源目录 / icon ---
    # datas 的元素是 ``(源, 包内目标)`` 二元组：源必须真实存在，**目标**是
    # 打包进 exe 的相对路径（如 ('app/static', 'app/static')），不是仓库路径。
    # 第一版把目标当成仓库路径去查，误报「找不到 app/static」——这里改为只查源。
    gone = []
    for kw in ("runtime_hooks", "hookspath"):
        for v in _str_literals(tree, kw):
            if not v or v == ".":
                continue
            if not (os.path.exists(os.path.normpath(os.path.join(PACKAGING, v)))
                    or os.path.exists(os.path.normpath(os.path.join(ROOT, v)))):
                gone.append("%s=%s" % (kw, v))
    for src_dir, dest in _datas_entries(tree):
        if dest is not None and os.sep not in dest and dest not in (".", ""):
            continue          # 纯包内目标名，非仓库路径，跳过
        if not os.path.exists(os.path.normpath(os.path.join(ROOT, src_dir))):
            gone.append("datas 源=%s" % src_dir)
    if "_ICON" in src_text:      # src_text 已在解析阶段读入（见本函数前半）
        if os.path.isfile(os.path.join(PACKAGING, "app.ico")):
            ok("%s spec 图标资源存在（packaging/app.ico）" % label)
        else:
            gone.append("icon=packaging/app.ico")
    if gone:
        bad("%s spec 引用的仓库内路径均存在" % label,
            "找不到：%s（datas 指向前端产物时须先 npm run build）" % gone)
    else:
        ok("%s spec 引用的仓库内路径均存在（datas 源/runtime_hooks/icon）" % label)


def selftest():
    """判别力自检（合成 spec，零副作用）：解析/路径还原/顺序判据都要能分对错。"""
    import tempfile

    spec_text = (
        "a = Analysis(\n"
        "    ['web/desktop_shell.py'],\n"
        "    pathex=[os.path.join(ROOT, 'web', 'backend'), os.path.join(ROOT, 'src')],\n"
        "    hiddenimports=['openpyxl'],\n"
        ")\n"
    )
    bad = 0
    with tempfile.TemporaryDirectory() as td:
        sp = os.path.join(td, "t.spec")
        with open(sp, "w", encoding="utf-8") as fh:
            fh.write(spec_text)
        tree = _parse_spec(sp)
        exprs = _pathex_exprs(tree)
        c1 = (len(exprs) == 2 and _resolve_repo_expr(sp, exprs[0])
              == os.path.normpath(os.path.join(ROOT, "web", "backend"))
              and _resolve_repo_expr(sp, exprs[1])
              == os.path.normpath(os.path.join(ROOT, "src")))
        print("  [%s] pathex 两表达式还原到仓库绝对路径" % ("OK" if c1 else "FAIL"))
        bad += 0 if c1 else 1

        c2 = (_str_literals(tree, "hiddenimports") == ["openpyxl"]
              and _entry_exprs(tree) == ["'web/desktop_shell.py'"]
              and _join_args("_os.path.join(ROOT, 'web', 'backend')")[1]
              == ["web", "backend"]
              and _join_args("ROOT")[0] is None)
        print("  [%s] hiddenimports / 入口 / join 参数解析正确" % ("OK" if c2 else "FAIL"))
        bad += 0 if c2 else 1

        # 顺序判据：正常表达式 web/backend 在前；交换后 src 在前 ⇒ 守卫的顺序检查能区分
        dirs_good = [_resolve_repo_expr(sp, e) for e in exprs]
        i_be = next((i for i, d in enumerate(dirs_good)
                     if d and d.endswith(os.path.join("web", "backend"))), None)
        i_src = next((i for i, d in enumerate(dirs_good)
                      if d and d.endswith("src")), None)
        c3 = (i_be is not None and i_src is not None and i_be < i_src)
        swapped = list(reversed(exprs))
        dirs_bad = [_resolve_repo_expr(sp, e) for e in swapped]
        i_be2 = next((i for i, d in enumerate(dirs_bad)
                      if d and d.endswith(os.path.join("web", "backend"))), None)
        i_src2 = next((i for i, d in enumerate(dirs_bad)
                       if d and d.endswith("src")), None)
        c4 = (i_be2 is not None and i_src2 is not None and i_be2 > i_src2)
        print("  [%s] pathex 顺序判据能区分正常/反序" % ("OK" if (c3 and c4) else "FAIL"))
        bad += 0 if (c3 and c4) else 1

    print("[SELFTEST] %d/3 格合预期" % (3 - bad))
    return 0 if bad == 0 else 2


def main():
    print("===== verify_spec_paths（J1 · 打包配置静态门禁）=====")
    if not os.path.isdir(PACKAGING):
        bad("packaging 目录存在", "找不到 %s" % _rel(PACKAGING))
    else:
        specs = [f for f in sorted(os.listdir(PACKAGING)) if f.endswith(".spec")]
        if not specs:
            bad("发现 .spec 文件", "packaging/ 下没有任何 .spec —— 交付物无法构建")
        else:
            print("  [信息] 发现 %d 个 spec：%s" % (len(specs), specs))
            check_spec(SPEC_DELIVERED, True)
            check_spec(SPEC_FALLBACK, False)
    passed, failed, skipped = _lib.counts()
    print("----- 结果：%d PASS / %d FAIL / %d SKIP -----" % (passed, failed, skipped))
    return 1 if failed else 0


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(selftest())
    sys.exit(main())
