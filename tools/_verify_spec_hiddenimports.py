"""J2 · 打包 spec 的 hiddenimports **单源**守卫（2026-10-17）。

为什么还要第二个 spec 守卫
--------------------------
``_verify_spec_paths`` 只问「登记的东西都存在吗 / 源码模块都登记了吗」，
它**接受任何来源的登记方式** —— 手工清单也能过关。而手工清单正是事故根源：
``app.engine_modes`` / ``app.semantic_fields`` 两个新模块于 2026-10-16 漏登记，
源码测试全绿、exe 却会缺模块。

本守卫问的是另一件事：**spec 到底有没有第二份真源**。

判据（五条，每条都对应一种回退形态）
------------------------------------
1. spec **必须**走派生（``derive_project_modules(``）—— 退回手工清单即判红。
2. ``hiddenimports`` 里**不得**出现项目模块字面量（``monitor_tool*`` / ``app*``）。
   这是"两份真源复活"的直接证据：一旦有人手加一行，派生与手写就会分叉。
3. 派生结果 ⇄ **独立遍历**源码树的结果必须**双向相等**。
   遍历在**本文件内独立实现**（不 import 被测函数的遍历逻辑），
   故被测函数若悄悄少扫一个目录（例如跳过 ``ui/``），这里立刻红。
4. 派生结果必须含 4 个**历史漏登记锚点**（都曾真实漏过 / 属易漏形态）。
5. 第三方清单不得为空 —— 第三方包不在源码树里、只能手写，清空即判红
   （防有人把整个 hiddenimports 简化成"只留派生"而丢掉 flask / webview）。

为什么 3 的遍历要独立写一遍
----------------------------
若直接拿被测函数自己的结果跟自己比，那是**恒真断言**（本项目最忌的失效形态）。
独立实现一份朴素遍历作为"期望集"，才抓得住"派生漏扫目录"这类回退。

运行： py -3 tools/_verify_spec_hiddenimports.py [--selftest]
退出码：0 = 通过；1 = 有缺陷；2 = selftest 未全部判红（守卫自身失效）。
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
except Exception:
    pass

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PACKAGING = os.path.join(ROOT, "packaging")
if PACKAGING not in sys.path:
    sys.path.insert(0, PACKAGING)
import spec_modules

SPEC_DELIVERED = "监测报表平台_WebView.spec"
SPEC_FALLBACK = "监测数据自动添加工具.spec"

# 历史漏登记锚点：都曾真实漏过，或属"包内新增子模块"这一最易漏形态
ANCHORS = (
    "app.engine_modes",           # 2026-10-16 G2 新增，漏登记 → 整份 exe 作废
    "app.semantic_fields",        # 2026-10-16 G5 新增，同上
    "monitor_tool.ui.backup_dialog",   # R3 拆包产物
    "monitor_tool.core.backup",   # Web 端 /templates/<id>/backups 依赖
)

_DERIVE_RE = re.compile(r"derive_project_modules\s*\(")
_SKIP_DIRS = ("__pycache__", ".venv", "node_modules", ".mypy_cache", ".ruff_cache", ".git")

# 计数脚手架单源（§128 轮 · 台账 N5）：原先自带一份与另三个守卫逐字相同的
# PASS/FAIL + ok/bad ⇒ 别名转发到 tools/_lib.py，调用点不改（零行为变化）。
import _lib  # noqa: E402 — sys.path[0] 即 tools/，脚本式运行可直接导入

ok = _lib.ok
bad = _lib.bad


# --------------------------------------------------------------------------- #
# spec 侧解析（AST，不执行 —— 与 _verify_spec_paths 同款纪律）
# --------------------------------------------------------------------------- #
def _hidden_literals(tree, only_project=False):
    """抽 ``hiddenimports=`` 表达式里的字符串字面量。

    :param only_project: True 时只返回项目模块（``monitor_tool*`` / ``app*``）。
    """
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.keyword) and node.arg == "hiddenimports":
            for elt in ast.walk(node.value):
                if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                    v = elt.value
                    is_project = v == "app" or v.startswith(("monitor_tool", "app."))
                    if not only_project or is_project:
                        out.append(v)
    return out


def check_spec_text(name, text):
    """对**一段 spec 文本**执行 1/2/5 三条判据。返回 (pass_n, fail_n)。

    抽成"吃文本"的函数是为了让 ``--selftest`` 能直接驱动生产判据
    （而不是在自检里另写一套断言 —— 那等于没测）。
    """
    p = f = 0
    try:
        tree = ast.parse(text, name)
    except SyntaxError as e:
        bad("%s 可解析" % name, "%s: %s" % (type(e).__name__, e))
        return 0, 1

    # --- 1) 必须走派生 ---
    if _DERIVE_RE.search(text):
        ok("%s 走源码树派生（项目模块不再手工登记）" % name)
        p += 1
    else:
        bad("%s 走源码树派生" % name,
            "未出现 derive_project_modules( 调用 —— 退回手工清单会有漏登记风险")
        f += 1

    # --- 2) 不得残留项目模块字面量 ---
    leaked = _hidden_literals(tree, only_project=True)
    if leaked:
        bad("%s 的项目模块不得手写" % name,
            "hiddenimports 里残留 %d 条：%s（与派生结果并存即两份真源）"
            % (len(leaked), leaked))
        f += 1
    else:
        ok("%s hiddenimports 无项目模块字面量（单一真源）" % name)
        p += 1

    # --- 5) 第三方清单不得为空 ---
    third = [m for m in _hidden_literals(tree)
             if not (m == "app" or m.startswith(("monitor_tool", "app.")))]
    if third:
        ok("%s 第三方清单非空（%d 条，源码树里没有、只能手写）" % (name, len(third)))
        p += 1
    else:
        bad("%s 第三方清单非空" % name,
            "第三方包（flask / webview / openpyxl…）不在源码树里，漏了就打不进 exe")
        f += 1
    return p, f


# --------------------------------------------------------------------------- #
# 期望集：独立遍历（不复用被测函数的实现 —— 复用即恒真）
# --------------------------------------------------------------------------- #
def _walk_source_modules(root):
    """朴素遍历源码树得到"应当被登记"的项目模块集合。

    ⚠ 刻意**不调用** ``spec_modules.pkg_modules``：本函数是判据的期望集，
    与被测实现同源就退化为恒真断言。
    """
    expect = set()
    for prefix, rel in (("monitor_tool", os.path.join("src", "monitor_tool")),
                        ("app", os.path.join("web", "backend", "app"))):
        base = os.path.join(root, rel)
        if not os.path.isdir(base):
            continue
        for dp, dn, fs in os.walk(base):
            dn[:] = [d for d in dn if d not in _SKIP_DIRS]
            for f in fs:
                if not f.endswith(".py"):
                    continue
                rel_py = os.path.relpath(os.path.join(dp, f), base).replace(os.sep, "/")[:-3]
                parts = rel_py.split("/")
                if parts[-1] == "__init__":
                    parts = parts[:-1]
                expect.add(".".join([prefix] + parts) if parts else prefix)
    return expect


def check_derivation():
    """判据 3（双向相等）与 4（锚点）。"""
    expect = _walk_source_modules(ROOT)
    got = set(spec_modules.derive_project_modules(ROOT, include_app=True))
    got_no_app = set(spec_modules.derive_project_modules(ROOT, include_app=False))

    if not expect:
        bad("源码树遍历得到非空模块集", "遍历结果为空 —— 路径约定变了或仓库结构异常")
        return
    missing = sorted(expect - got)
    extra = sorted(got - expect)
    if missing or extra:
        bad("派生结果 ⇄ 源码树双向一致",
            "漏：%s；多：%s" % (missing or "-", extra or "-"))
    else:
        ok("派生结果 ⇄ 源码树双向一致（%d 个模块）" % len(expect))

    gone = [a for a in ANCHORS if a not in got]
    if gone:
        bad("派生结果含历史漏登记锚点", "缺：%s" % gone)
    else:
        ok("派生结果含 %d 个历史漏登记锚点" % len(ANCHORS))

    # 兜底 spec 的口径：不含 app 包
    if any(m.startswith("app") for m in got_no_app):
        bad("include_app=False 时不派生 app 包", "仍然派生出 app.* 模块")
    else:
        ok("include_app=False 时不含 app 包（%d 个 monitor_tool 模块）" % len(got_no_app))


# --------------------------------------------------------------------------- #
# 判别力自检：注入缺陷必须让**生产判据**判红
# --------------------------------------------------------------------------- #
_SPEC_TEMPLATE = '''
a = Analysis(
    ['entry.py'],
    pathex=[ROOT],
    hiddenimports=_PROJECT_MODULES + [
        'openpyxl', 'uiautomation',
    ],
)
_PROJECT_MODULES = derive_project_modules(ROOT, include_app=True)
'''


def _fails(fn):
    """跑一段判据，返回是否判红（屏蔽其输出）。"""
    import contextlib
    import io
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        _p, f = fn()
    return f > 0


def selftest():
    print("===== _verify_spec_hiddenimports · 判别力自检（注入缺陷须判红）=====")
    results = []

    def case(name, fn, should_fail):
        got = _fails(fn)
        good = (got == should_fail)
        results.append(good)
        print("  %s  %-52s 期望%s / 实际%s"
              % ("PASS" if good else "FAIL", name,
                 "判红" if should_fail else "判绿",
                 "判红" if got else "判绿"))

    # P1 正例：正常 spec 文本不得误报
    case("正常 spec 文本（不得误报）",
         lambda: check_spec_text("ok.spec", _SPEC_TEMPLATE), False)

    # P2 手写一个项目模块字面量 → 判红（两份真源复活）
    case("手写 'monitor_tool.core.zzz' → 判红",
         lambda: check_spec_text("leak.spec", _SPEC_TEMPLATE.replace(
             "'openpyxl', 'uiautomation',",
             "'openpyxl', 'monitor_tool.core.zzz',")), True)

    # P3 去掉派生调用 → 判红
    case("删掉 derive_project_modules 调用 → 判红",
         lambda: check_spec_text("noderive.spec", _SPEC_TEMPLATE.replace(
             "derive_project_modules(ROOT, include_app=True)",
             "[]")), True)

    # P4 第三方清单清空 → 判红
    case("第三方清单清空 → 判红",
         lambda: check_spec_text("nothird.spec", _SPEC_TEMPLATE.replace(
             "'openpyxl', 'uiautomation',", "")), True)

    # P5 派生函数被注入"少扫一个子包"的缺陷 → 判据 3 判红
    original = spec_modules.derive_project_modules

    def _crippled(root, include_app=True):
        return [m for m in original(root, include_app) if ".ui" not in m]

    spec_modules.derive_project_modules = _crippled
    try:
        case("派生漏扫 monitor_tool.ui → 判红", _run_derivation, True)
    finally:
        spec_modules.derive_project_modules = original

    # P6 还原后必须回到绿（证明 P5 的红来自注入，而非守卫恒红）
    case("还原派生函数 → 判绿", lambda: _run_derivation(), False)

    good = sum(1 for r in results if r)
    print("----- 自检：%d/%d 判红/判绿符合预期 -----" % (good, len(results)))
    return 0 if good == len(results) else 2


def _run_derivation():
    """把 check_derivation 的 stdout 静音，转成 (pass, fail) 供 selftest 使用。"""
    return _lib.quiet(check_derivation)


def main():
    print("===== verify_spec_hiddenimports（J2 · hiddenimports 单源守卫）=====")
    for name in (SPEC_DELIVERED, SPEC_FALLBACK):
        path = os.path.join(PACKAGING, name)
        if not os.path.isfile(path):
            bad("读取 %s" % name, "文件不存在：%s" % path)
            continue
        with open(path, encoding="utf-8-sig") as fh:
            check_spec_text(name, fh.read())
    check_derivation()
    passed, failed, _skipped = _lib.counts()
    print("----- 结果：%d PASS / %d FAIL -----" % (passed, failed))
    return 1 if failed else 0


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(selftest())
    sys.exit(main())
