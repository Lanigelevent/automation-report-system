"""界面设计令牌（v2）：字体阶梯 + 亮/暗双主题调色板 + **动态颜色令牌**。

所有 UI 模块共享本文件定义的 FONT_* / COLOR_* / KIND_STYLE，保证视觉一致。

---------------------------------------------------------------------------
为什么颜色令牌是对象而不是十六进制字符串
---------------------------------------------------------------------------
旧版把 ``COLOR_BG = "#eef3f9"`` 写成模块级字符串。字符串在 ``from ... import``
那一刻就被**值绑定**到每个消费模块，运行时改本模块的变量不会影响它们 ——
于是「跟随系统切换亮/暗」在架构上不可能实现（除非改写全仓 ~330 处引用）。

改用 ``_Color`` 对象后：tkinter 的 ``_stringify()``（CPython 源码确认）对
非 str/bytes 的取值一律走 ``str(value)``，因此 ``bg=COLOR_BG`` 会在
**控件创建那一刻**调用 ``__str__`` 取到当前主题的色值。
好处：
  · 引用形态完全不变（仍是 ``from ... import COLOR_BG``），零改写风险；
  · ``app_window.COLOR_BG is theme.COLOR_BG`` 仍成立（同一对象），
    测试 test_token_single_source 的同一对象守卫继续有效；
  · 换个说法：**令牌是"读的时候才解析"的**，而不是"导入时定死"的。

约束：令牌只可用于**接受字符串的场合**（bg/fg/前景色等）。不要对它做
字符串运算（切片、拼接、正则）——需要字符串时显式 ``str(TOKEN)``。
字体令牌（FONT_*）保持元组形态：字体不随主题变化，且 tkinter 对 tuple 有
专门的 Tcl 列表处理路径，换成对象反而会破坏字重/字号的解析。
---------------------------------------------------------------------------
"""
from __future__ import annotations

MODE_SYSTEM = "system"
MODE_LIGHT = "light"
MODE_DARK = "dark"
MODES = (MODE_SYSTEM, MODE_LIGHT, MODE_DARK)

# ---------------------------------------------------------------------------
# 调色板：亮/暗两套**键集必须完全一致**（由 tests/test_gui_a11y.py G3 守卫）。
# 暗色不是简单反相：层次靠 canvas / surface / surface2 / tile 四档明度拉开；
# 交互色分两支 —— blue（实心 CTA 底，须承白字达 AA）与 accent（前景蓝，链接/幽灵字）。
# 这两支必须分开：同一个值无法同时满足"当底片承白字"和"当字色压在暗底上"两种对比度要求。
# ---------------------------------------------------------------------------
from monitor_tool.ui.palette import PALETTES

PALETTE_KEYS = tuple(sorted(PALETTES["light"]))

_MODE = MODE_SYSTEM


class _Color:
    """动态颜色令牌：取值时才按当前主题解析（见模块 docstring）。

    ``__str__`` 由 tkinter._stringify 隐式调用，因此 ``bg=COLOR_BG`` 天然拿到
    当前主题色；``repr`` 与 ``key`` 便于排障与守卫断言。
    """

    __slots__ = ("_key",)

    def __init__(self, key: str) -> None:
        if key not in PALETTES["light"]:
            raise KeyError(f"未知设计令牌：{key}")
        self._key = key

    def __str__(self) -> str:
        return str(PALETTES[resolve()][self._key])

    def __repr__(self) -> str:
        return f"_Color({self._key!r}={self!s})"

    @property
    def key(self) -> str:
        """令牌语义名（如 ``"canvas"``），跨主题稳定。"""
        return self._key


# ---------------------------------------------------------------------------
# 模式解析
# ---------------------------------------------------------------------------
def system_mode() -> str:
    """读 Windows 个性化设置判定系统明暗。

    权威键是 ``AppsUseLightTheme``（1=浅色 / 0=深色），由系统主题与
    「设置 → 个性化 → 颜色 → 选择默认应用模式」共同写入。
    非 Windows / 注册表不可读时保守回落 ``light``（与历史行为一致，不突然变黑）。
    """
    try:
        import winreg
        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize")
        try:
            value, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
            return MODE_LIGHT if int(value) else MODE_DARK
        finally:
            winreg.CloseKey(key)
    except Exception:
        return MODE_LIGHT


def resolve(mode: str | None = None) -> str:
    """把三档偏好解析为实际生效的两档（``light`` / ``dark``）。"""
    m = mode if mode is not None else _MODE
    if m == MODE_SYSTEM:
        return system_mode()
    return m if m in (MODE_LIGHT, MODE_DARK) else MODE_LIGHT


def mode() -> str:
    """当前偏好档位（可能是 ``system``）。"""
    return _MODE


def set_mode(mode_name: str) -> str:
    """设置偏好档位；返回实际生效的两档值。非法值抛 ValueError（不静默吞掉）。"""
    global _MODE
    if mode_name not in MODES:
        raise ValueError("非法外观模式：{!r}（可选 {}）".format(mode_name, "/".join(MODES)))
    _MODE = mode_name
    return resolve()


def next_mode(mode_name: str | None = None) -> str:
    """按 跟随系统 → 亮色 → 暗色 循环，供单按钮切换使用。"""
    cur = mode_name if mode_name is not None else _MODE
    try:
        return MODES[(MODES.index(cur) + 1) % len(MODES)]
    except ValueError:
        return MODE_SYSTEM


def mode_label(mode_name: str | None = None) -> str:
    """档位的中文短标签（按钮文案用）；system 档附注当前实际明暗。"""
    cur = mode_name if mode_name is not None else _MODE
    if cur == MODE_SYSTEM:
        return "外观：跟随系统（%s）" % ("浅色" if resolve(cur) == MODE_LIGHT else "深色")
    return "外观：%s" % ("亮色" if cur == MODE_LIGHT else "暗色")


def palette(mode_name: str | None = None) -> dict:
    """返回指定/当前主题的完整色值表（纯字符串，便于排障与导出）。"""
    return dict(PALETTES[resolve(mode_name)])


# ---------------------------------------------------------------------------
# 字体阶梯（与主题无关，两套共用；tkinter 字体只接受整数磅值）
#
# v2 调整要点：拉开层级对比。旧阶梯是 9/10/10B/11B/15B —— 相邻档只差 1pt，
# 结果"标题不像标题、正文不像正文"，整屏一个灰度。现改为
# 9（说明）/ 10（正文）/ 12B（区块标题）/ 19B（页面标题），档差 ≥2pt 才有层级感。
# ---------------------------------------------------------------------------
FONT_FAMILY = "Microsoft YaHei"
FONT_SMALL = (FONT_FAMILY, 9)             # 说明文字 / 单位
FONT_BASE = (FONT_FAMILY, 10)             # 正文 / 输入框
FONT_BOLD = (FONT_FAMILY, 10, "bold")     # 强调正文 / 按钮
FONT_LABEL = (FONT_FAMILY, 11, "bold")    # 字段标签
FONT_SECTION = (FONT_FAMILY, 12, "bold")  # 区块标题（v2 新增：与正文拉开档差）
FONT_TITLE = (FONT_FAMILY, 19, "bold")    # 顶部横幅主标题（v2：15 → 19）

# ---------------------------------------------------------------------------
# 颜色令牌（**必须保持顶层 Assign 形态**：test_token_single_source G2 依赖）
# ---------------------------------------------------------------------------
# 面（由浅到深的层次）
COLOR_BG = _Color("canvas")            # 全局背景
COLOR_CARD = _Color("surface")         # 卡片 / 输入框
COLOR_SURFACE2 = _Color("surface2")    # 卡内嵌套块
COLOR_SURFACE3 = _Color("surface3")    # 行悬停 / 弱分区
COLOR_TILE = _Color("tile")            # 深色面板（横幅 / 主面板）
COLOR_TILE_LINE = _Color("tileline")   # 深色面板描边
COLOR_LINE = _Color("line")            # 常规边框
COLOR_CARDLINE = _Color("line")        # 卡片边框（v2 与常规边框统一）
COLOR_LINESOFT = _Color("linesoft")    # 极淡分隔线

# 字
COLOR_TEXT = _Color("ink")             # 正文
COLOR_INK2 = _Color("ink2")            # 次级正文
COLOR_HEADER = _Color("ink")           # 区块标题（v2 起用浓墨而非深蓝）
COLOR_MUTED = _Color("muted")          # 次要说明
COLOR_MUTED2 = _Color("muted2")        # 更弱的辅助信息
COLOR_DISABLED_FG = _Color("disabledfg")  # 不可用态文字

# 交互色：blue=实心底（承白字），accent=前景色（链接/幽灵按钮字）
COLOR_PRIMARY = _Color("blue")
COLOR_PRIMARY_DK = _Color("bluepress")
COLOR_PRIMARY_HOVER = _Color("bluehover")
COLOR_PRIMARY_SOFT = _Color("bluesoft")
COLOR_ON_PRIMARY = _Color("onprimary")
COLOR_ACCENT = _Color("accent")
COLOR_ACCENT_HOVER = _Color("accenthover")
COLOR_HOVER = _Color("hover")          # 控件悬停底色
COLOR_PRESSED_BG = _Color("pressedbg")   # 控件按下的更深一档
COLOR_DISABLED_BG = _Color("disabledbg")  # 不可用态底色

# 深色面板内的字
COLOR_BANNER_BG = _Color("tile")
COLOR_BANNER_FG = _Color("ondark")
COLOR_BANNER_MUTED = _Color("ondarkmuted")
COLOR_HEADER_PILL = _Color("bannerpill")
COLOR_HEADER_PILL_HOVER = _Color("bannerpillhover")

# 语义状态
COLOR_DANGER = _Color("danger")
COLOR_SUCCESS = _Color("ok")
COLOR_WARNING = _Color("warn")
COLOR_INFO = _Color("info")

# 次级（Ghost）按钮：浅底主色字，与实心 CTA 形成明确视觉层次
COLOR_BTN_GHOST_BG = _Color("ghostbg")
COLOR_BTN_GHOST_FG = _Color("accent")
COLOR_BTN_GHOST_HOVER = _Color("ghosthover")
COLOR_TROUGH = _Color("trough")        # 进度条 / 滚动条槽底色

# 工作表随机写法 →（左侧色条色, 中文徽标）。
# 【用户模拟 U-5】徽标面向普通用户，用通俗说法；技术细节保留在 tooltip 与说明文字里。
KIND_STYLE = {
    "block":  (_Color("accent_block"), "参数块"),
    "let":    (_Color("accent_let"), "公式噪声"),
    "inline": (_Color("accent_inline"), "公式随机"),
}
COLOR_ACCENT_UNKNOWN = _Color("accent_unknown")   # 未识别写法的色条

# ── 第三波·新增令牌 ──────────────────────────────────────────────────────────
# 阴影色（Tkinter 用 highlight + 边框色差模拟；仅作设计令牌记录）
COLOR_SHADOW_SOFT   = _Color("shadow_soft")
COLOR_SHADOW_MID    = _Color("shadow_mid")
COLOR_SHADOW_STRONG = _Color("shadow_strong")
# 圆角半径（设计令牌；Tkinter 原生不支持圆角，供文档/未来迁移参考）
RADIUS_SM = 4
RADIUS_MD = 8
RADIUS_LG = 12
