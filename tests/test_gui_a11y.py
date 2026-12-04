# -*- coding: utf-8 -*-
"""GUI 按钮 a11y 助记符 + 主题对比度（WCAG AA）守护测试（2026-09-05 审查 #60）。

关注点：无障碍（a11y）增强——键盘可达 + 视觉助记符。

  G1（ast）app_window.py 中**每一个** ttk.Button / tk.Button 调用都必须带
      `underline`（视觉助记符，对应中文字符位置）与 `takefocus=1`（键盘可聚焦）。
      计数锁定为 27（当前全部按钮；2026-09-17 新增「外观」切换按钮）；
      新增按钮若不补助记符，本套件判红——把 a11y 不回退钉进闸门，而非靠人工记。
  G2（运行时）主题配色满足 WCAG AA 对比度：正文/次要/主色/危险/标题/主色按钮白字
      等「正文级」配对 ≥ 4.5:1；状态色（成功绿/警告橙/横幅副标题）≥ 3.0:1（AA 大字级）。
      工作表徽标为 9pt 白字直接压色条（非大字级 → 需 4.5）。
      信息蓝仅作点缀线/图标，不作正文，故不纳入正文级硬断言（避免对点缀色过度收紧）。
  G3（ast/运行时）两套调色板键集一致 + 取值都是合法 6 位十六进制。
  G4（运行时）令牌必须随主题变化（"跟随系统自动切换"能成立的前提）。

本测试**不 import app_window**（避免依赖 tkinter，可在 CI/无 GUI 环境跑）；
只解析其源码 AST，故纯 python（无 tkinter）即可通过。

运行：
  py -3 tests/test_gui_a11y.py            # 垫片路径（run_all_tests 走这条）
  py -3 -m pytest tests/test_gui_a11y.py -q

2026-10-07 迁 pytest（R1 第十四批 · 非计数型）
----------------------------------------------
原为**本地** `_chk(cond, msg)` 计分式脚本（失败不中断、末尾汇总），逻辑在
`_g1_*`…`_g4_*` + `main()` —— **pytest 收集到零个测试**（第三类零测试形态）。

* G2 的 13 组配对 × 2 主题 + 每个徽标 × 2 主题，改为
  **`pytest.mark.parametrize` 的独立用例** —— 原写法一次失败只得到一行汇总数字，
  现在失败直接指名是哪一组配色、亮还是暗。
* `_chk(cond, msg)` 这种「记录一条 PASS/FAIL」的写法改为**直接 assert**；
  对比度数值与配对名放进 assert 消息（原来是 `msg` 里内嵌 detail）。
* `T.set_mode(...)` 是**模块级全局状态**，原实现靠 `main()` 末尾复位。
  改为 **autouse fixture 每例前后复位** —— 否则某条用例把模式留在暗色，
  会污染同进程后续套件（与本项目此前修的 `sys.path` / fake win32 同族）。
* 「令牌解析失败必须报成 FAIL 而不是抛 KeyError」这条负向对照要求原样保留
  （注释里记着它是被实测踩出来的：崩溃退出虽是 rc≠0，但释放方看到 traceback
  而不是「暗色调色板缺了哪个键」，定位成本差一个数量级）。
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

# (前景令牌, 背景令牌, 期望最低对比度, 说明)
PAIRS = [
    ("COLOR_TEXT", "COLOR_CARD", 4.5, "正文 / 卡片底"),
    ("COLOR_TEXT", "COLOR_BG", 4.5, "正文 / 全局底"),
    ("COLOR_MUTED", "COLOR_CARD", 4.5, "次要说明 / 卡片底"),
    ("COLOR_MUTED", "COLOR_BG", 4.5, "次要说明 / 全局底"),
    ("COLOR_ACCENT", "COLOR_CARD", 4.5, "幽灵按钮字·链接 / 卡片底"),
    ("COLOR_ACCENT", "COLOR_BG", 4.5, "链接字 / 全局底"),
    ("COLOR_DANGER", "COLOR_CARD", 4.5, "危险红 / 卡片底"),
    ("COLOR_HEADER", "COLOR_CARD", 4.5, "区块标题 / 卡片底"),
    ("COLOR_ON_PRIMARY", "COLOR_PRIMARY", 4.5, "实心按钮白字 / 主色底"),
    ("COLOR_BANNER_FG", "COLOR_BANNER_BG", 4.5, "横幅主标题白字 / 横幅底"),
    ("COLOR_BANNER_MUTED", "COLOR_BANNER_BG", 3.0, "横幅副标题 / 横幅底（AA 大字级）"),
    ("COLOR_SUCCESS", "COLOR_CARD", 3.0, "成功绿 / 卡片底（AA 大字级）"),
    ("COLOR_WARNING", "COLOR_CARD", 3.0, "警告橙 / 卡片底（AA 大字级）"),
]


@pytest.fixture(autouse=True)
def reset_theme_mode():
    """每例前后复位主题模式（`T.set_mode` 是模块级全局状态）。

    原实现只在 `main()` 末尾复位一次 —— 若某条对比度用例把模式留在暗色，
    同进程后续断言（乃至别的套件）就会读到错的模式。与本项目此前修的
    `sys.path` / fake win32 未还原同族：单脚本时代无害，合并进程后致命。
    """
    from monitor_tool.ui import theme as T
    yield
    T.set_mode(T.MODE_LIGHT)


# ── WCAG 相对亮度 / 对比度 ──
def _lin(c):
    c = c / 255.0
    return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4


def _lum(hex_):
    h = hex_.lstrip("#")
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return 0.2126 * _lin(r) + 0.7152 * _lin(g) + 0.0722 * _lin(b)


def _contrast(fg, bg):
    l1, l2 = _lum(fg), _lum(bg)
    hi, lo = (l1, l2) if l1 >= l2 else (l2, l1)
    return (hi + 0.05) / (lo + 0.05)


def _buttons_in(path):
    """产出 (总数, 缺 underline 的源码片段, 缺 takefocus 的行号列表)。"""
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    tree = ast.parse(text, filename=path)
    total = 0
    missing_underline = []
    missing_takefocus = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        f = node.func
        if not (isinstance(f, ast.Attribute) and f.attr == "Button"):
            continue
        v = f.value
        if not (isinstance(v, ast.Name) and v.id in ("ttk", "tk")):
            continue
        total += 1
        keys = {kw.arg for kw in node.keywords if kw.arg is not None}
        if "underline" not in keys:
            missing_underline.append(
                ast.get_source_segment(text, node) or "<btn>")
        if "takefocus" not in keys:
            missing_takefocus.append("line %d" % node.lineno)
    return total, missing_underline, missing_takefocus


def _app_window_buttons():
    src = os.path.join(_ROOT, "src", "monitor_tool", "app_window.py")
    return _buttons_in(src)


def _backup_dialog_buttons():
    """2026-10-08：备份恢复对话框按钮随 R3 第二步迁至 ui/backup_dialog.py。"""
    src = os.path.join(_ROOT, "src", "monitor_tool", "ui", "backup_dialog.py")
    return _buttons_in(src)


# ── G1：按钮助记符 ──
def test_g1_button_count_locked():
    """G1① 按钮总数 = 28（锁定全部按钮均带助记符；2026-09-17 新增「外观」切换按钮；
    2026-10-08 R3 第二步：备份对话框 2 枚通知外迁至 ui/backup_dialog.py，合计不变；
    2026-11-12 J-1 补充：「使用前须知」折叠入口新增 1 枚按钮，带 underline/takefocus ⇒ 27→28）。"""
    t1, _mu1, _mt1 = _app_window_buttons()
    t2, _mu2, _mt2 = _backup_dialog_buttons()
    assert t1 + t2 == 28, "按钮总数 = %d + %d（期望合计 28，锁定全部按钮均带助记符）" % (t1, t2)


def test_g1_all_buttons_have_underline():
    """G1② 所有按钮均带 `underline` 视觉助记符。"""
    _total, m1u, _mt = _app_window_buttons()
    _total2, m2u, _mt2 = _backup_dialog_buttons()
    missing = m1u + m2u
    assert not missing, "所有按钮均带 underline 助记符（缺失：%d 个）%r" % (
        len(missing), missing[:5])


def test_g1_all_buttons_have_takefocus():
    """G1③ 所有按钮均带 `takefocus=1` 键盘焦点。"""
    _t, _mu, m1t = _app_window_buttons()
    _t2, _mu2, m2t = _backup_dialog_buttons()
    missing = m1t + m2t
    assert not missing, "所有按钮均带 takefocus=1 键盘焦点（缺失：%d 个）%r" % (
        len(missing), missing[:5])


# ── G3：调色板完整性（先跑：缺键时先给「缺了哪个键」，而不是让 G2 炸 KeyError）──
def test_g3_palette_key_sets_match():
    """G3① 亮/暗调色板键集一致（暗色模式下不出现「某色取不到」的结构保证）。"""
    from monitor_tool.ui import theme as T
    light_keys, dark_keys = set(T.PALETTES["light"]), set(T.PALETTES["dark"])
    assert light_keys == dark_keys, (
        "亮/暗调色板键集一致（亮 %d / 暗 %d；差集 %r）"
        % (len(light_keys), len(dark_keys), sorted(light_keys ^ dark_keys)))


def test_g3_all_values_are_valid_hex():
    """G3② 全部色值为合法 `#RRGGBB`。

    「格式合法」替代旧的单值钉死：钉死会让任何调色板演进必然判红，
    与版本号钉死是同一个病（见 test_token_single_source G5 的历史注释）。
    """
    from monitor_tool.ui import theme as T
    bad = []
    for mode, pal in T.PALETTES.items():
        for key, val in pal.items():
            if not isinstance(val, str) or len(val) != 7 or not val.startswith("#"):
                bad.append("%s.%s=%r" % (mode, key, val))
            else:
                try:
                    int(val[1:], 16)
                except ValueError:
                    bad.append("%s.%s=%r" % (mode, key, val))
    assert not bad, "全部色值为合法 #RRGGBB（非法项：%r）" % bad[:6]


# ── G2：WCAG AA 对比度 ──
@pytest.mark.parametrize("label,mode_attr", [("亮色", "MODE_LIGHT"), ("暗色", "MODE_DARK")])
@pytest.mark.parametrize("fg_name,bg_name,need,desc", PAIRS,
                         ids=["%s-on-%s>=%s" % (f, b, n) for f, b, n, _ in PAIRS])
def test_g2_pair_contrast_meets_wcag(label, mode_attr, fg_name, bg_name, need, desc):
    """G2 每一组「正文级 / 大字级」配对在亮暗两套主题下都须达标。

    【2026-09-17 v2 改造】此前只测浅色、且把配对写成了硬编码字面量：
      · 令牌改为**动态对象**后（随主题解析），直接送进 _contrast 会 TypeError，
        必须先 str() 解析 —— 这同时让「测的是哪套主题」变成显式可读的；
      · 暗色曾是**零覆盖区**：本次改造实测出两处白字对比度不达标（徽标色条 3.74:1、
        深色下前景蓝做底 3.01:1），都已按根因修掉（拆开「实心蓝/前景蓝」、调深色条）。
      · 增补「前景蓝 / 横幅白字 / 横幅副标题 / 实心按钮白字」四组配对。

    令牌解析失败必须**报成 FAIL**，而不是抛 KeyError 让整个套件崩在半路 ——
    崩溃退出虽然也是 rc≠0，但释放方看到的是 traceback 而不是「暗色调色板缺了哪个键」，
    定位成本差一个数量级（负向对照实测踩到）。
    """
    from monitor_tool.ui import theme as T
    T.set_mode(getattr(T, mode_attr))
    fg, bg = str(getattr(T, fg_name)), str(getattr(T, bg_name))
    ratio = _contrast(fg, bg)
    assert ratio >= need, "[%s] 对比度 %.2f:1 ≥ %.1f  [%s] (%s on %s)" % (
        label, ratio, need, desc, fg, bg)


@pytest.mark.parametrize("label,mode_attr", [("亮色", "MODE_LIGHT"), ("暗色", "MODE_DARK")])
def test_g2_badge_contrast_meets_wcag(label, mode_attr):
    """G2 工作表徽标：9pt 白字直接压在 KIND_STYLE 色条上（非大字级 → 需 4.5:1）。

    逐个 `kind` 校验；实测曾有两处不达标（徽标色条 3.74:1、深色下前景蓝做底 3.01:1）。
    """
    from monitor_tool.ui import theme as T
    T.set_mode(getattr(T, mode_attr))
    below = []
    for kind, (accent, badge) in T.KIND_STYLE.items():
        fg, bg = str(T.COLOR_ON_PRIMARY), str(accent)
        ratio = _contrast(fg, bg)
        if ratio < 4.5:
            below.append("「%s」%.2f:1 (%s on %s)" % (badge, ratio, fg, bg))
    assert not below, "[%s] 工作表徽标白字/色条底对比度 ≥ 4.5，不达标：%s" % (
        label, "; ".join(below))


# ── G4：令牌必须是动态对象 ──
def test_g4_color_bg_actually_varies_by_mode():
    """G4① 同一令牌在亮/暗下取值必须不同（"跟随系统自动切换"能成立的前提）。"""
    from monitor_tool.ui import theme as T
    T.set_mode(T.MODE_LIGHT)
    light = str(T.COLOR_BG)
    T.set_mode(T.MODE_DARK)
    dark = str(T.COLOR_BG)
    assert light != dark, "同一令牌在亮/暗下取值不同（%s vs %s）" % (light, dark)


def test_g4_all_color_tokens_are_dynamic():
    """G4② 全部 `COLOR_*` 令牌均为动态对象而非写死字符串。

    判别力（负向对照）：把 theme.py 里任一 ``COLOR_* = _Color("...")`` 改回写死的
    十六进制字符串，本项立刻判红；只改色值不改机制则不会误报。
    必须覆盖**全部** COLOR_*：只抽查一个名字的断言在注入其它令牌缺陷时不变红，
    等价于恒真的断言（负向对照实测踩到过）。
    """
    from monitor_tool.ui import theme as T
    static = sorted(n for n in dir(T)
                    if n.startswith("COLOR_") and isinstance(getattr(T, n), str))
    assert not static, "全部 COLOR_* 令牌均为动态对象而非写死字符串（写死的：%r）" % static[:8]


def test_g4_kind_style_uses_dynamic_tokens():
    """G4③ 工作表色条均为动态对象（写死的：%r）。"""
    from monitor_tool.ui import theme as T
    static_kinds = sorted(k for k, v in T.KIND_STYLE.items() if isinstance(v[0], str))
    assert not static_kinds, "工作表色条均为动态对象（写死的：%r）" % static_kinds


def test_g4_invalid_mode_raises_value_error():
    """G4④ 未指定的模式非法时**不得静默生效**，必须抛 ValueError。

    PASS 文案（迁移前 `_chk` 记录）：
        非法模式抛 ValueError（不静默吞掉）
    失败侧文案（迁移前 `_chk(False, …)` 记录，描述「若静默生效会报什么」）：
        非法模式必须抛 ValueError（不得静默回落）
    """
    from monitor_tool.ui import theme as T
    raised = None
    try:
        T.set_mode("nonsense")
    except ValueError as e:
        raised = e
    assert isinstance(raised, ValueError), "非法模式抛 ValueError（不静默吞掉）"


# ---------------------------------------------------------------------------
# run_all_tests 的退出码契约垫片。
# ⚠ 删掉这段 = 门禁静默失效：`run_all_tests.run_one()` 以子进程跑本脚本并取退出码。
#   ⚠ 本文件历史上用本地 `_chk()` + 逻辑全在 `main()`，pytest **收集到零个测试**。
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))