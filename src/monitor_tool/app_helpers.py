"""App 主窗口中可独立复用的无状态(纯)辅助函数。

从 app_window.py 的 App 类拆分而来：这些函数不依赖 App 实例状态(self)，
仅依赖标准库与已抽离的常量/核心模块，因此独立成模块，避免 app_window 巨型类膨胀，
且不产生循环依赖(app_helpers 只向下游模块 import，不回引 app_window)。
"""

from __future__ import annotations

import os
import tkinter as tk
from tkinter import messagebox, ttk
from typing import Any

# 【2026-10-06 K 项】core.backup 的三个转发函数此前把 import 写在函数体内，
# 注释暗示"为破环"，实测并不破环（core.backup 顶层只依赖标准库）→ 前移到顶部。
# 形如 `from X import a as _a` 的**每个**别名各占一条 from 语句：这是 ruff 的
# isort（规则 I）在 force-single-line 别名下的既有口径，改成单条多别名会被判红。
# 用 `_impl` 后缀避免与本模块对外同名符号（describe_backup 等）撞名。
from monitor_tool.core.backup import (
    describe_backup as _describe_backup_impl,
)
from monitor_tool.core.backup import (
    latest_auto_backup as _latest_auto_backup_impl,
)
from monitor_tool.core.config_io import (
    _all_config_fields,
    _config_defaults,
    read_full_config,
)
from monitor_tool.core.constants import PROG_IDS
from monitor_tool.core.errors import friendly_error
from monitor_tool.core.macro_patch import (
    _verify_template_macro,
)
from monitor_tool.core.random_inject import (
    _detected_sheets,
    _read_random_values,
    _resolve_spec,
    _spec_values_sane,
)
from monitor_tool.ui.theme import (
    # v2 追加令牌：前景蓝与实心蓝分离、面层次细化、禁用态、横幅按钮
    COLOR_ACCENT,
    COLOR_BANNER_FG,
    COLOR_BG,
    COLOR_BTN_GHOST_BG,
    COLOR_BTN_GHOST_FG,
    COLOR_BTN_GHOST_HOVER,
    COLOR_CARD,
    COLOR_DISABLED_BG,
    COLOR_DISABLED_FG,
    COLOR_HEADER,
    COLOR_HEADER_PILL,
    COLOR_HEADER_PILL_HOVER,
    COLOR_HOVER,
    COLOR_LINE,
    COLOR_LINESOFT,
    COLOR_MUTED,
    COLOR_ON_PRIMARY,
    COLOR_PRESSED_BG,
    COLOR_PRIMARY,
    COLOR_PRIMARY_DK,
    COLOR_TEXT,
    COLOR_TROUGH,
    FONT_BASE,
    FONT_BOLD,
    FONT_LABEL,
    FONT_SECTION,
    FONT_SMALL,
)


def _apply_style() -> None:
    """统一 ttk 主题（clam 基线 + 设计令牌），让控件背景/字体可控。

    **可重复调用**：主题切换时由 _build_ui → _apply_style 再次执行即完成 ttk 侧换肤。
    所有取值都来自 ui/theme 的动态令牌，不写死色值（写死会让暗色模式只换一半）。

    v2 要点：① 前景蓝（COLOR_ACCENT：链接/幽灵字/选中态）与实心蓝（COLOR_PRIMARY：
    CTA 底色，须承白字达 AA）分开——同一个值无法同时满足两种对比度要求；
    ② 五态齐备（默认/悬停/按下/选中/禁用），禁用态不再借用硬编码灰。
    """
    try:
        st = ttk.Style()
        st.theme_use("clam")
    except Exception:
        st = ttk.Style()
    # 【v2 卡片化】TFrame/TLabel 的默认底色取**卡片白**而非画布色：
    # 卡片内嵌套的 ttk 控件（Frame/Label/Checkbutton/Radiobutton 都不支持逐控件改底色）
    # 因而无需逐个换样式名 —— 这是能用极小改动拿到"浅底白卡"观感的关键。
    # 画布（parchment）由 tk.Frame/tk.Canvas 显式指定，不再依赖 ttk 默认值。
    st.configure("TFrame", background=COLOR_CARD)
    st.configure("TLabel", background=COLOR_CARD, foreground=COLOR_TEXT, font=FONT_BASE)
    st.configure("TLabelframe", background=COLOR_CARD, bordercolor=COLOR_LINE, relief="solid")
    # 【2026-09-17 风格优化】标题与边框线之间留 3px 水平空隙：clam 的 labelframe
    # 标题会直接打断边框线，零间距时文字与两侧线段粘连、区块边界显得局促。
    st.configure("TLabelframe.Label", background=COLOR_CARD, foreground=COLOR_HEADER,
                 font=FONT_LABEL, padding=(3, 0))
    st.configure("TNotebook", background=COLOR_BG, borderwidth=0)
    st.configure("TNotebook.Tab", font=FONT_BASE, padding=(16, 8),
                 background=COLOR_BG, foreground=COLOR_MUTED, borderwidth=1)
    st.map("TNotebook.Tab",
           background=[("selected", COLOR_CARD), ("active", COLOR_HOVER)],
           foreground=[("selected", COLOR_ACCENT), ("active", COLOR_ACCENT)],
           bordercolor=[("selected", COLOR_ACCENT), ("active", COLOR_ACCENT)])
    st.configure("TButton", font=FONT_BASE, padding=(12, 6),
                 background=COLOR_CARD, foreground=COLOR_TEXT, bordercolor=COLOR_LINE)
    # 【2026-09-17 风格优化】悬停时边框同步转主色：此前只有底色变浅，
    # 边框始终是灰线，可点击反馈偏弱、且与 Ghost/Primary 两档按钮的
    # 反馈强度不一致。加上边框变色后，三类按钮的"可交互"提示统一。
    st.map("TButton", background=[("pressed", COLOR_PRESSED_BG),
                                  ("active", COLOR_HOVER),
                                  ("disabled", COLOR_DISABLED_BG)],
           foreground=[("disabled", COLOR_DISABLED_FG)],
           bordercolor=[("active", COLOR_ACCENT)])
    st.configure("Primary.TButton", font=FONT_BOLD, padding=(18, 9),
                 background=COLOR_PRIMARY, foreground=COLOR_ON_PRIMARY, borderwidth=0)
    st.map("Primary.TButton",
           background=[("active", COLOR_PRIMARY_DK), ("disabled", COLOR_DISABLED_BG)],
           foreground=[("disabled", COLOR_DISABLED_FG)])
    st.configure("TEntry", font=FONT_BASE, fieldbackground=COLOR_CARD,
                 foreground=COLOR_TEXT, bordercolor=COLOR_LINE)
    st.map("TEntry", bordercolor=[("focus", COLOR_ACCENT), ("!focus", COLOR_LINE)])
    st.configure("TCombobox", font=FONT_BASE, fieldbackground=COLOR_CARD,
                 foreground=COLOR_TEXT, background=COLOR_CARD, arrowcolor=COLOR_MUTED)
    st.map("TCombobox",
           fieldbackground=[("readonly", COLOR_CARD), ("disabled", COLOR_DISABLED_BG)],
           foreground=[("disabled", COLOR_DISABLED_FG)],
           bordercolor=[("focus", COLOR_ACCENT), ("!focus", COLOR_LINE)])
    st.configure("TCheckbutton", font=FONT_BASE, background=COLOR_CARD,
                 indicatorcolor=COLOR_LINE, foreground=COLOR_TEXT)
    st.map("TCheckbutton",
           indicatorcolor=[("selected", COLOR_PRIMARY), ("disabled", COLOR_LINE)],
           foreground=[("disabled", COLOR_DISABLED_FG)])
    st.configure("TRadiobutton", font=FONT_BASE, background=COLOR_CARD,
                 indicatorcolor=COLOR_LINE, foreground=COLOR_TEXT)
    st.map("TRadiobutton",
           indicatorcolor=[("selected", COLOR_PRIMARY), ("disabled", COLOR_LINE)],
           foreground=[("disabled", COLOR_DISABLED_FG)])
    # 进度条：主色填充 + 浅槽，运行期进度一目了然
    st.configure("TProgressbar", troughcolor=COLOR_TROUGH, bordercolor=COLOR_LINE,
                 background=COLOR_PRIMARY, thickness=14)
    st.configure("Horizontal.TProgressbar", troughcolor=COLOR_TROUGH,
                 bordercolor=COLOR_LINE, background=COLOR_PRIMARY, thickness=14)
    # 滚动条：收窄、浅色，悬停/拖动转主色，弱化存在感但不丢失
    st.configure("TScrollbar", background=COLOR_LINE, troughcolor=COLOR_BG,
                 bordercolor=COLOR_BG, arrowcolor=COLOR_MUTED, width=12)
    st.map("TScrollbar", background=[("active", COLOR_ACCENT)])
    # 次级（Ghost）按钮：浅底主色字，与主色填充 CTA 拉开层次
    st.configure("Ghost.TButton", font=FONT_BASE, padding=(12, 6),
                 background=COLOR_BTN_GHOST_BG, foreground=COLOR_BTN_GHOST_FG,
                 bordercolor=COLOR_BTN_GHOST_BG)
    st.map("Ghost.TButton",
           background=[("active", COLOR_BTN_GHOST_HOVER),
                       ("disabled", COLOR_DISABLED_BG)],
           foreground=[("disabled", COLOR_DISABLED_FG)])
    # 【v2 外观切换】深色横幅上的按钮：胶囊底 + 白字，与横幅同族但亮一档，
    # 使「外观」入口在深色头部里可识别、且不与版本号胶囊抢焦点。
    st.configure("Banner.TButton", font=FONT_SMALL, padding=(10, 3),
                 background=COLOR_HEADER_PILL, foreground=COLOR_BANNER_FG,
                 bordercolor=COLOR_HEADER_PILL)
    st.map("Banner.TButton",
           background=[("active", COLOR_HEADER_PILL_HOVER)],
           foreground=[("active", COLOR_BANNER_FG)])

def _section_header(parent: Any, text: str) -> tk.Frame:
    """带主色竖条的小节标题，统一视觉语言。"""
    f = tk.Frame(parent, bg=COLOR_BG)
    f.pack(anchor="w", pady=(10, 3), padx=4, fill="x")
    tk.Frame(f, bg=COLOR_ACCENT, width=4, height=18).pack(side="left", padx=(0, 8))
    tk.Label(f, text=text, bg=COLOR_BG, fg=COLOR_HEADER, font=FONT_LABEL).pack(side="left")
    return f


# 页面左右留白（v2 间距节奏：画布边缘 20，区块之间 18）。
# 集中定义而不是散在各 pack(padx=…) 里 —— 否则调一次间距要翻十几处。
PAGE_GUTTER = 20
SECTION_GAP = 18


def _section(parent: Any, title: str, hint: str = "", gutter: int = 0) -> Any:
    """**卡片式区块**：白底卡片 + 1px 描边 + 内标题行 + hairline + 内容容器。

    v2 对齐 Web 端观感的两个关键决策：
      ① 卡片 = `tk.Frame(bg=COLOR_CARD)` + `highlightthickness=1` 描边。
         ttk 没有圆角与阴影，桌面端用「**底色差 + 一条细描边**」表达"浮起"，
         这是 Tkinter 能给出的最接近卡片的表达（圆角/阴影见 ADR-2 §6 的边界说明）。
      ② 卡片**内**的控件不用换任何样式：`_apply_style` 已把 TFrame/TLabel/
         TCheckbutton/TRadiobutton 的默认底色设为卡片白，因此嵌套子控件自动是白的。
         若沿用"画布色为默认"的旧设定，则卡片内会出现一片片灰块 —— 这是不可行的根因。

    返回**内容容器**（ttk.Frame，底色已随样式为卡片白），调用方在其中继续
    ``ttk.Frame(body)`` / ``ttk.Label(...)`` 即可，无需改动。
    """
    g = gutter or PAGE_GUTTER
    card = tk.Frame(parent, bg=COLOR_CARD, highlightthickness=1,
                    highlightbackground=COLOR_LINE, highlightcolor=COLOR_LINE)
    card.pack(fill="x", padx=g, pady=(0, SECTION_GAP))
    head = tk.Frame(card, bg=COLOR_CARD)
    head.pack(fill="x", padx=18, pady=(16, 0))
    tk.Frame(head, bg=COLOR_ACCENT, width=3, height=16).pack(side="left", padx=(0, 9))
    tk.Label(head, text=title, bg=COLOR_CARD, fg=COLOR_HEADER,
             font=FONT_SECTION).pack(side="left")
    if hint:
        tk.Label(head, text=hint, bg=COLOR_CARD, fg=COLOR_MUTED,
                 font=FONT_SMALL).pack(side="left", padx=(10, 0))
    tk.Frame(card, bg=COLOR_LINESOFT, height=1).pack(fill="x", padx=18, pady=(10, 0))
    inner = ttk.Frame(card)
    inner.pack(fill="x", padx=18, pady=(12, 16))
    return inner

def _cat_description(name: str, spec: dict | None, family_desc: str) -> str:
    """生成工作表卡片的通俗说明文案（未识别/天气/block/let/inline 五类）。"""
    if spec is None:
        if "天气" in name:
            return "这张表的数据来自联网天气，系统自动填入，没有可调的随机范围。"
        return ("系统未能自动识别这张表的随机公式写法，本次不会为其添加随机扰动；"
                "如需调整，请在模板中确认其公式写法（LET 噪声 / I 列参数块 / 内联 RAND）。")
    fam = (family_desc or "").strip()
    head = (f"版面识别：{fam}。") if fam else ""
    kind = spec.get("kind")
    if kind == "block":
        return head + ("随机范围写在该表 I 列第 2~8 行的参数区，系统会读取这里的数值，"
                       "并按你设定的范围生成随机扰动（每个表可单独设定）。")
    if kind == "let":
        return head + ("随机噪声的大小写在 Excel 公式里（LET 噪声），系统自动找到噪声项，"
                       "并替换成你设定的范围（每个表可单独设定，互不影响）。")
    if kind == "inline":
        return head + ("Excel 公式里直接叠加了随机扰动（RAND），系统定位公式中的 RAND() 部分，"
                       "并替换成你设定的上下限（每个表可单独设定）。")
    return head

def _open_folder(path: str) -> None:
    """打开路径所在文件夹（路径可为文件或目录；便于快速定位）。"""
    if not path:
        messagebox.showwarning("提示", "请先选择对应文件/路径。")
        return
    d = os.path.dirname(os.path.abspath(path))
    if os.path.isdir(d):
        try:
            os.startfile(d)
        except Exception as e:
            messagebox.showerror("无法打开", f"无法打开文件夹：{e}")
    else:
        messagebox.showwarning("提示", f"目标文件夹不存在：{d}")

# ---------------------------------------------------------------------------
# 备份列举 / 描述 / 恢复
#
# 【2026-09-17 下沉】原实现在此定义，但 Web 后端无法复用（本模块 import tkinter）。
# 按项目红线「杜绝 Web 侧复制一份业务逻辑」下沉到 `core.backup`，本处改为**转发**，
# 对外符号与行为完全不变（app_window 与 tests/test_backup_describe.py 的导入照旧）。
#
# 【2026-10-06 K 项 · 破环残留清理】此前这三处转发把 import 写在**函数体**内，
# 看上去像"为破环"，实测**并不破环**：`core.backup` 只 import 标准库
# （datetime/os/shutil/typing），其唯一的跨模块依赖 macro_patch 也是它自己
# 延迟导入的、方向与本模块无关。故一律前移到顶部（ADR-3 决策③）。
# 判据已升级为自动门禁：`tests/test_dep_direction.py::g3b_function_level_imports_annotated`
# 要求函数级延迟 import 必须带 `# ADR-3-lazy:` 理由注释或登记白名单，
# 否则判红 —— 免得"看起来合理的破环"再次混进代码。
# ---------------------------------------------------------------------------
def _latest_auto_backup(path: str) -> str | None:
    """返回 backups/ 下最新一份自动备份（时间戳倒序），无则 None。转发至 core.backup。"""
    return _latest_auto_backup_impl(path)


def describe_backup(bk_path: str) -> str:
    """把一份备份描述成能据以决策的多行信息。转发至 core.backup。"""
    return _describe_backup_impl(bk_path)



def _do_load(path: str) -> tuple:
    """后台线程执行：单次打开工作簿，读取配置 + 扫描结构 + 探测随机默认值。
    返回 ("ok", ...) 或 ("error", 消息)。"""
    import openpyxl
    try:
        wb = openpyxl.load_workbook(path, data_only=False)
    except Exception as e:
        return ("error", f"无法读取模板（{e}）。\n请确认文件未被其它程序占用且未损坏。")
    try:
        all_kv, switches, err = read_full_config(wb=wb)
        if err:
            return ("error", err)
        defaults = _config_defaults()
        detected = _detected_sheets(wb)
        # 一次性构建所有表的 spec 缓存（版面 + 随机写法 + 已扫描公式）；
        # scan_cache 供 _read_random_values 复用公式，避免每张表重复整表扫描（K3）。
        specs = {}
        scan_cache = {}
        for s in wb.sheetnames:
            spec, fam, formula = _resolve_spec(s, wb)
            # P0-1 纵深防御：与写入路径同一闸门，疑似数据列在 UI 亦降级为未识别
            if not _spec_values_sane(spec, wb[s]):
                spec = None
            specs[s] = (spec, fam)
            scan_cache[s] = (spec, fam, formula)
        cur_random = _read_random_values(wb, scan_cache)
        n_cfg = sum(1 for k in all_kv if k in defaults)
        # 宏完整性自检（stdlib 只读，不依赖外部模块）：检测宏丢失 / 未打补丁
        macro_report = _verify_template_macro(path)
        return ("ok", all_kv, switches, detected, cur_random, specs, n_cfg, defaults, macro_report)
    finally:
        try:
            wb.close()
        except Exception:  # noqa: S110 - finally 关工作簿，失败不影响读取结果
            pass

def _tooltip(widget: Any, text: str) -> None:
    """为控件加 hover 提示（纯 Tk，无第三方依赖；浅底深字，跟随主题）。"""
    if not text:
        return
    def on_enter(e: Any) -> None:
        """鼠标移入：创建无边框提示窗口。"""
        try:
            x = widget.winfo_rootx() + 24
            y = widget.winfo_rooty() + 24
            tip = tk.Toplevel(widget)
            tip.wm_overrideredirect(True)
            tip.wm_geometry("+%d+%d" % (x, y))
            tk.Label(tip, text=text, bg=COLOR_CARD, fg=COLOR_TEXT,
                     font=FONT_SMALL, padx=8, pady=5, wraplength=340,
                     relief="solid", borderwidth=1,
                     highlightbackground=COLOR_LINE).pack()
            widget._tip = tip
            tip._tip_bg = True
        except Exception:  # noqa: S110 - on_enter 绑定事件，每次悬停触发
            pass
    def on_leave(e: Any) -> None:
        """鼠标移出：销毁提示窗口。"""
        try:
            if getattr(widget, "_tip", None):
                widget._tip.destroy()
                widget._tip = None
        except Exception:  # noqa: S110 - on_leave 绑定事件，每次悬停触发
            pass
    widget.bind("<Enter>", on_enter)
    widget.bind("<Leave>", on_leave)

def _label_maps() -> dict[str, str]:
    """构建配置键→中文标签映射（写回模板配置表时用于生成注释）。"""
    config_label = {}
    for f in _all_config_fields():
        config_label[f[0]] = f[1]
    return config_label


def _startup_wps_missing() -> bool:
    """启动期 WPS 环境预检【2026-09-06 P2-4】：只读注册表 ProgID + 文件系统探测，
    **不启动任何进程、不弹任何框**——把"没装 WPS"从点运行才暴露提前到首屏。
    返回 True = 确认缺失（预检可判定）；False = 已安装或无法确证（交运行期归因）。"""
    try:
        import winreg
    except Exception:
        return False  # 非 Windows：不做预检（运行时自会归因）
    for prog in PROG_IDS:
        try:
            key = winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, prog)
            try:
                winreg.CloseKey(key)
            except Exception:  # noqa: S110 - CloseKey 失败不影响注册表探测结论
                pass
            return False
        except OSError:  # 已登记豁免：未装 WPS 的正常路径，每次启动约命中 5 次
            continue
    try:
        from monitor_tool.core.run_core import _probe_wps_exe_candidates
        return not _probe_wps_exe_candidates()
    except Exception:
        return False


def _friendly_error(e: BaseException) -> str:
    """把底层异常翻译成用户可行动的话。

    ⚠ 【2026-10-22 下沉到 core】本体在 `monitor_tool.core.errors.friendly_error`
    （单一权威源，且**不依赖 tkinter** ⇒ 可被纯 CPU 用例直接覆盖）。
    本函数只做**转发** ⇒ 冻结层行数**下降**（预算可调小），且"改文案"不再需要
    上调 ADR-7 的冻结层预算。
    """
    return friendly_error(e)
