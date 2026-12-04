# -*- coding: utf-8 -*-
"""I4+I11/ADR-2「主题 token 单源化 + constants 拆解 + shim star-import 治理」守护测试（2026-09-02）。

背景：constants.py 曾混杂 UI token + 领域 schema + COM + 路径 + 锁 五类内容，
且 UI token（FONT_*/COLOR_*/KIND_STYLE）与 ui/theme.py 双源重复并已漂移
（实测 FONT_SMALL 8 vs theme 9、COLOR_MUTED #6b7280 vs theme #4b5563）。
本轮按 Archi ADR-2 决策落地：

  ① UI token 删除于 core.constants，唯一源 ui/theme.py；
  ② constants 收敛为纯领域常量：路径-运行态（HERE/SETTINGS_PATH）迁消费方属地
    解析（utils/paths._resolve_base_dir 单源）；可变状态 _disk_log_lock 归
    utils/log.py；死常量 APPEND_MARKER_SWITCH 删除；APP_VERSION_FALLBACK 归
    ui/widgets.py（唯一消费方属地）；
  ③ shim（自动添加监测数据_GUI.py）star-import 删除，全 src 无 `import *`。

本测试守护上述三条不回退：
  G1（ast）constants 顶层不得再定义 FONT_*/COLOR_*/KIND_STYLE/路径态/锁/死常量，
        且不 import threading / utils；
  G2（ast）单源归属：UI token 全集定义于 ui/theme.py；APP_VERSION_FALLBACK 于
        ui/widgets.py；_disk_log_lock 于 utils/log.py；SETTINGS_PATH 于 core/settings.py；
  G3（ast）叶子净化：utils/log.py 与 ui/widgets.py 顶层不得反向依赖 monitor_tool.core；
  G4（ast）shim I11：src 全树无 `import *`（star-import 清零）；
  G5（运行时）同一对象 + 语义哨兵：app_window 绑定 UI token 与 theme 同一对象；
        constants 已无泄漏名；settings/log/widgets 属地值符合语义。

运行： py -3 tests/test_token_single_source.py
      py -3 -m pytest tests/test_token_single_source.py -q

2026-10-07 迁 pytest（R1 第十二批 · 计数型）
-------------------------------------------
原为**本地** `ok()/bad()` 计数脚本，函数名 `g1_*`…`g5_*` ——
**pytest 收集到零个测试**（R1 发现的第三类零测试形态）。

* 7 条 base 全部保留为 assert msg；PASS 文案保留在 docstring，
  **刻意不写成 `assert True, ...`**（恒真断言）。
* g1 / g2 各自含两条独立检查，原为「第一条不过就 `bad` + 继续」——
  改为**多条独立 assert**（原写法后续检查仍会跑，但 pytest 下第一条不过即中止，
  拆开才能让每条都有独立身份）。
* 原「一条 `_bad` 汇总 N 项明细」的判据改为 **assert + 明细列表进局部变量**，
  pytest 失败时从局部展示全部明细（原来只打一行）。
* 文件里对「颜色令牌不得退化为写死字符串」的判别力要求（必须覆盖**全部** COLOR_*，
  只抽查一个名字等于恒真）一并保留在 G5 的注释与断言中。
"""
import ast
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for _p in (_ROOT, os.path.join(_ROOT, "src"), _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import pytest  # noqa: E402

_SRC = os.path.join(_ROOT, "src")
_CORE = os.path.join(_SRC, "monitor_tool", "core")
_UI = os.path.join(_SRC, "monitor_tool", "ui")
_UTILS = os.path.join(_SRC, "monitor_tool", "utils")
_SHIM = os.path.join(_SRC, "自动添加监测数据_GUI.py")

# ADR-2 决策① 迁出名单：constants 一旦再出现即判红
_GONE = ("FONT_FAMILY", "FONT_BASE", "FONT_BOLD", "FONT_TITLE", "FONT_LABEL",
         "FONT_SMALL", "COLOR_BG", "COLOR_CARD", "COLOR_PRIMARY",
         "COLOR_PRIMARY_DK", "COLOR_HEADER", "COLOR_TEXT", "COLOR_MUTED",
         "COLOR_LINE", "COLOR_DANGER", "COLOR_SUCCESS", "COLOR_WARNING",
         "COLOR_INFO", "COLOR_CARDLINE", "COLOR_HOVER", "KIND_STYLE",
         "HERE", "SETTINGS_PATH", "APP_VERSION_FALLBACK",
         "_disk_log_lock", "APPEND_MARKER_SWITCH", "_resolve_base_dir")
# ui/theme.py 应完整承载的 UI token 全集（与上表 UI 前缀交集）
_UI_TOKENS = [n for n in _GONE if n.startswith(("FONT_", "COLOR_")) or n == "KIND_STYLE"]


def _ast_of(path):
    with open(path, encoding="utf-8") as fh:
        return ast.parse(fh.read(), path)


def _top_assign_names(tree):
    """顶层 Assign 的目标名（单个 Name 目标；解包/属性目标跳过）。"""
    out = []
    for n in tree.body:
        if isinstance(n, ast.Assign):
            for t in n.targets:
                if isinstance(t, ast.Name):
                    out.append(t.id)
    return out


def test_g1a_constants_defines_none_of_migrated_names():
    """决策①②：constants 顶层不再定义迁出名 / UI token。

    PASS 文案（迁移前 `_ok` 记录）：
        constants 顶层无 UI token / 路径态 / 锁 / 死常量（N 个迁出名全清）
    """
    tree = _ast_of(os.path.join(_CORE, "constants.py"))
    names = set(_top_assign_names(tree))
    leak = [n for n in names if n in _GONE or n.startswith(("FONT_", "COLOR_"))]
    assert not leak, "constants 不再定义迁出/UI token 名"      # 局部 leak 带泄漏名


def test_g1b_constants_imports_no_threading_or_utils():
    """决策②：constants 顶层不 import threading / monitor_tool.utils。

    PASS 文案（迁移前 `_ok` 记录）：
        constants 顶层仅剩 re 依赖（不 import threading / monitor_tool.utils）
    """
    tree = _ast_of(os.path.join(_CORE, "constants.py"))
    bads = []
    for n in tree.body:
        if isinstance(n, ast.Import) and any(a.name == "threading" for a in n.names):
            bads.append("import threading")
        if isinstance(n, ast.ImportFrom) and n.module and n.module.startswith("monitor_tool.utils"):
            bads.append("from %s" % n.module)
    assert not bads, "constants 不 import threading / monitor_tool.utils"    # 局部 bads


def test_g2a_theme_holds_all_ui_tokens():
    """决策①：UI token 全集定义于 ui/theme.py。

    PASS 文案（迁移前 `_ok` 记录）：ui/theme.py 定义全部 UI token（N 个）
    """
    theme = set(_top_assign_names(_ast_of(os.path.join(_UI, "theme.py"))))
    missing = [n for n in _UI_TOKENS if n not in theme]
    assert not missing, "ui/theme.py 承载全部 UI token"       # 局部 missing 带缺失名


def test_g2b_migrated_names_live_in_their_new_homes():
    """决策②：其余迁出名归各自属地模块。

    PASS 文案（迁移前 `_ok` 记录）：
        迁出名属地：APP_VERSION_FALLBACK→ui/widgets、_disk_log_lock→utils/log、SETTINGS_PATH→core/settings
    """
    def has_assign(mod_rel, name):
        base = {"core": _CORE, "ui": _UI, "utils": _UTILS}[mod_rel.split("/")[0]]
        return name in set(_top_assign_names(_ast_of(os.path.join(base, mod_rel.split("/")[1]))))

    checks = [
        ("ui/widgets.py", "APP_VERSION_FALLBACK"),
        ("utils/log.py", "_disk_log_lock"),
        ("core/settings.py", "SETTINGS_PATH"),
    ]
    bads = [m for m, n in checks if not has_assign(m, n)]
    assert not bads, "迁出名归属属地模块"                    # 局部 bads 带缺失归属


def test_g3_leaf_no_core_reverse():
    """决策②附带：utils/log.py 与 ui/widgets.py 顶层不得反向依赖 monitor_tool.core。

    PASS 文案（迁移前 `_ok` 记录）：
        utils/log.py 与 ui/widgets.py 顶层零 monitor_tool.core 依赖（叶子净化）
    """
    bads = []
    for mod in (os.path.join(_UTILS, "log.py"), os.path.join(_UI, "widgets.py")):
        tree = _ast_of(mod)
        for n in tree.body:
            if isinstance(n, ast.ImportFrom) and n.module and n.module.startswith("monitor_tool.core"):
                bads.append("%s:%d from %s" % (os.path.basename(mod), n.lineno, n.module))
    assert not bads, "叶子工具层不反向依赖 core（utils/log、ui/widgets）"


def test_g4_no_star_import_in_src():
    """决策③（I11）：src 全树（monitor_tool + shim）无 `import *`。

    PASS 文案（迁移前 `_ok` 记录）：src 全树无 `import *`（shim star-import 已删，I11 闭环）
    """
    targets = [os.path.join(_SRC, "monitor_tool"), _SHIM]
    bads = []
    for base in targets:
        if os.path.isfile(base):
            files = [base]
        else:
            files = [os.path.join(base, fn) for fn in os.listdir(base)
                     if fn.endswith(".py") and not fn.startswith("__")]
            files += [os.path.join(base, d, fn) for d in ("core", "ui", "utils")
                      for fn in os.listdir(os.path.join(base, d))
                      if fn.endswith(".py") and not fn.startswith("__")]
        for p in files:
            tree = _ast_of(p)
            for n in ast.walk(tree):
                if isinstance(n, ast.ImportFrom) and n.names and any(a.name == "*" for a in n.names):
                    bads.append("%s:%d from %s import *"
                                % (os.path.relpath(p, _SRC), n.lineno, n.module))
    assert not bads, "src 全树 star-import 清零（I11）"        # 局部 bads 带位置


def test_g5_runtime_single_source_identity():
    """运行时同一对象守卫：app_window **实际绑定**的每个 UI token 与 theme 同一对象
    （app_window 只消费 theme 子集——FONT_BOLD/COLOR_INFO 等未被其绑定的名不在此限，
    全集承载已由 G2 保证）；迁出属地值符合语义哨兵。

    PASS 文案（迁移前 `_ok` 记录）：
        app_window 绑定的 N 个 UI token 均与 ui/theme 同一对象；迁出属地值全部符合语义哨兵
    """
    import threading

    import monitor_tool.app_window as A
    import monitor_tool.core.constants as C
    import monitor_tool.core.settings as S
    import monitor_tool.ui.theme as T
    import monitor_tool.ui.widgets as W
    import monitor_tool.utils.log as L
    import monitor_tool.utils.version as V

    bads = []
    bound = [n for n in _UI_TOKENS if hasattr(A, n)]
    for name in bound:
        if getattr(A, name) is not getattr(T, name):
            bads.append("app_window.%s 非 theme 同一对象" % name)
    if not bound:
        bads.append("app_window 未绑定任何 UI token（消费面消失？）")
    leak = [n for n in _GONE if hasattr(C, n)]
    if leak:
        bads.append("constants 运行时仍泄漏: %r" % leak)
    if not isinstance(L._disk_log_lock, type(threading.Lock())):
        bads.append("log._disk_log_lock 非 threading.Lock")
    if not S.SETTINGS_PATH.replace("/", os.sep).endswith(os.sep.join(("config", "settings.json"))):
        bads.append("settings.SETTINGS_PATH 语义漂移: %r" % S.SETTINGS_PATH)
    # 2026-09-16（版本单一源）：原断言把值钉死为字面量 "2026.8.29.0"，
    # 于是「改版本」必然判红 —— 这正是它长期停留在 8-29 的机制性原因
    # （跟不上 2026-09-06 发版）。改为**同源断言**：widgets 的回退值必须
    # 等于 utils.version.__version__。既守住"值不漂移"，又允许正常发版。
    if W.APP_VERSION_FALLBACK != V.__version__:
        bads.append("widgets.APP_VERSION_FALLBACK 与版本单一源不一致: %r != %r"
                    % (W.APP_VERSION_FALLBACK, V.__version__))
    # 【2026-09-17 v2 外观】原断言把 COLOR_MUTED 钉死为字面量 "#4b5563"，
    # 于是**任何调色板演进都必然判红** —— 与上面 APP_VERSION_FALLBACK 注释里
    # 已经修掉的「版本号钉死」是同一个病（机制性地阻止演进，而不是防止漂移）。
    # 现改为**结构性断言**：令牌必须仍是"随主题解析的动态对象"，两套调色板键集一致。
    # 具体色值改由 tests/test_gui_a11y.py 的 G2 以**对比度**（行为性质）来守 ——
    # 那才是我们真正在意的性质，而"等于某个具体十六进制"从来不是。
    #
    # 判别力要求（踩过的坑）：断言必须覆盖**全部** COLOR_*，不能只抽查一个名字。
    # 最初写成 `isinstance(T.COLOR_MUTED, str)`，负向对照注入
    # `COLOR_BG = "#F4F4F6"` 时本项纹丝不动 —— 只盯一个名字的断言等于恒真的断言。
    static_tokens = sorted(n for n in dir(T)
                           if n.startswith("COLOR_") and isinstance(getattr(T, n), str))
    if static_tokens:
        bads.append("颜色令牌退化为写死字符串（将失去随主题切换的能力）：%r"
                    % static_tokens[:8])
    static_kinds = sorted(k for k, v in T.KIND_STYLE.items() if isinstance(v[0], str))
    if static_kinds:
        bads.append("工作表色条退化为写死字符串：%r" % static_kinds)
    if set(T.PALETTES["light"]) != set(T.PALETTES["dark"]):
        bads.append("亮/暗调色板键集不一致（切到暗色会取不到键）")
    if T.FONT_SMALL[1] != 9:
        bads.append("字体阶梯漂移: FONT_SMALL=%r" % (T.FONT_SMALL,))
    assert not bads, "运行时单源一致性（同一对象 + 语义哨兵）"   # 局部 bads 带逐项


# ---------------------------------------------------------------------------
# run_all_tests 的退出码契约垫片。
# ⚠ 删掉这段 = 门禁静默失效：`run_all_tests.run_one()` 以子进程跑本脚本并取退出码。
#   ⚠ 本文件历史上函数名为 `g1_*`…`g5_*`，pytest **收集到零个测试**（见文件头）。
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))