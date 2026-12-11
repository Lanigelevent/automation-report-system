# -*- coding: utf-8 -*-
"""run_core / sheet_sync / wps_automation / random_inject 的**真断言**单元测试。

与既有 test_gui_logic.py（用 inspect.getsource() 做源码子串匹配，改名即误判）不同，
本文件直接调用纯函数并对**返回值**下断言，可在 CI 中稳定运行，且不需要 WPS/COM。

2026-10-07 迁 pytest（R1 计划第一步）
------------------------------------
原为「脚本式」：59 个 `check(desc, got, want)` 调用**平铺在模块层**，自带 `_PASS/_FAIL`
计数与 `sys.exit`。迁移要点：

* **59 条断言一条不少、描述逐字保留**（描述写在 assert 的 msg 里），便于机械比对
  「迁移前后描述集合完全一致」—— 这是本次迁移的验收判据，见文件末尾注释。
* 每条断言被收进**按被测对象分组的 test 函数**，失败时 pytest 直接报出
  「哪个对象的哪一条」不再需要翻 `失败明细` 列表。
* 原来在模块层构造的 openpyxl 工作簿 / COM 替身，改为在各自 test 函数内构造 ——
  模块层构造意味着**导入即执行**，pytest 收集阶段就会跑一遍，是副作用污染源。
* 保留 `if __name__ == "__main__"` 垫片：`tests/run_all_tests.py` 仍以
  「子进程跑脚本 + 取退出码」的方式调用本文件（红色门禁契约），不能让 pytest 形态
  把这个入口变成「导入即空跑 = 静默全绿」。

运行：
  py -3 tests/test_run_core_pure.py          # 垫片路径（run_all_tests 走这条）
  py -3 -m pytest tests/test_run_core_pure.py -q
（需用含 tkinter 的解释器：monitor_tool/__init__.py 会导入 app_window）
"""
import datetime
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_PARENT = os.path.dirname(_HERE)
for _p in (_PARENT, os.path.join(_PARENT, "src"), _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from monitor_tool.core.constants import MACRO_DEFAULT  # noqa: E402
from monitor_tool.core.random_inject import _is_param_block_column  # noqa: E402
from monitor_tool.core.run_core import (  # noqa: E402
    _drain_alerts,
    _norm_path,
    _recalc_daily,
    normalize_pdf_mode,
    normalize_recalc_mode,
)
from monitor_tool.core.run_params import (  # noqa: E402
    coerce_bool,
    coerce_macro,
    coerce_pdf_mode,
    coerce_recalc_mode,
    coerce_rounds,
    coerce_seed,
    coerce_sleep_scale,
    format_run_summary,
    needs_run_confirmation,
)
from monitor_tool.core.sheet_sync import (  # noqa: E402
    _count_enabled_switches,
    _is_macro_resolve_error,
)
from monitor_tool.wps.wps_automation import _pdf_name_related  # noqa: E402


# ================ 1) PDF 导出模式归一化 ================
def test_normalize_pdf_mode():
    assert normalize_pdf_mode("com") == "com", "合法 com 保持"
    assert normalize_pdf_mode("dialog") == "dialog", "合法 dialog 保持"
    assert normalize_pdf_mode("weird") == "com", "未知值回落 com"
    assert normalize_pdf_mode("") == "com", "空串回落 com"
    assert normalize_pdf_mode(None) == "com", "None 回落 com"
    assert normalize_pdf_mode("COM") == "com", "大写不会误判(回落 com)"


# ================ 2) 重算模式归一化 ================
def test_normalize_recalc_mode():
    assert normalize_recalc_mode("full") == "full", "full 保持"
    assert normalize_recalc_mode("auto") == "auto", "auto 保持"
    assert normalize_recalc_mode("minimal") == "minimal", "minimal 保持"
    assert normalize_recalc_mode("turbo") == "full", "未知回落 full"
    assert normalize_recalc_mode(None) == "full", "None 回落 full"


# ================ 3) 路径规范化 ================
def test_norm_path():
    p1 = _norm_path(os.path.join("a", "B.xlsm"))
    p2 = _norm_path(os.path.join("A", "b.XLSM"))
    assert os.path.isabs(p1) is True, "绝对路径化"
    assert p1.lower() == p2.lower(), "大小写统一后可比"


# ===== 4) 宏名解析错误判定（P0-3 防重复执行的关键判据）=====
def test_is_macro_resolve_error():
    assert _is_macro_resolve_error(
        Exception("Cannot run the macro 'X'. The macro may not be available")
    ) is True, "Cannot run the macro -> 解析失败(可换变体)"
    assert _is_macro_resolve_error(
        Exception("Error 0x800A03EC")) is True, "800A03EC -> 解析失败"
    assert _is_macro_resolve_error(
        Exception("找不到宏：MF_X")) is True, "找不到宏(中文) -> 解析失败"
    assert _is_macro_resolve_error(
        Exception("COM error -2147023170: 被呼叫方拒绝")
    ) is False, "RPC_E_CALL_REJECTED -> 非解析失败(禁止重试)"
    assert _is_macro_resolve_error(
        Exception("日期无法解析：abc")) is False, "执行期业务异常 -> 禁止重试"


# ================ 5) PDF 文件名相关性（防误移用户 PDF）================
def test_pdf_name_related():
    assert _pdf_name_related("日报表.pdf", "日报表_2021-12-19.pdf") is True, \
        "导出原名 vs 目标带日期"
    assert _pdf_name_related("日报表.pdf", "日报表.pdf") is True, "完全相同"
    assert _pdf_name_related("report.pdf", "report_2021.12.19.pdf") is True, "英文名+日期"
    assert _pdf_name_related("发票扫描件.pdf", "日报表_2021-12-19.pdf") is False, \
        "无关文件(发票)被拒"
    assert _pdf_name_related("合同.pdf", "日报表.pdf") is False, "无关文件(合同)被拒"
    assert _pdf_name_related("日报表.pdf", "监测日报_2021-12-19.pdf") is False, \
        "不同报表被拒"


# ===== 6) 参数区判定（P0-4，实测 10/10 误判的回归守卫）=====
def _mk_param_sheet(header, filler):
    """构造一张只有 I 列（column=9）的表：首格 header，其余行取 filler(r)。"""
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.cell(row=1, column=9).value = header
    for r in range(2, 17):
        ws.cell(row=r, column=9).value = filler(r)
    return ws


def test_is_param_block_column():
    # 真参数区：I2:I16 全为数值
    assert _is_param_block_column(
        _mk_param_sheet("参数设置", lambda r: 0.8)) is True, "全数值 -> 判定为参数区"

    # 分析区公式：I2:I16 为公式字符串（模板中 9 张表的真实形态）
    assert _is_param_block_column(
        _mk_param_sheet("本次变量", lambda r: "=(M%d-L%d)*1000" % (r, r))
    ) is False, "分析区公式 -> 拒绝"

    # 文本点号
    assert _is_param_block_column(
        _mk_param_sheet("点号", lambda r: "SYL-%d" % r)) is False, "文本点号 -> 拒绝"

    # 含空档（非参数区）：只填 2~5 行，6 行起为空
    ws = _mk_param_sheet("参数设置", lambda r: 0.5)
    for r in range(6, 17):
        ws.cell(row=r, column=9).value = None
    assert _is_param_block_column(ws) is False, "含空档 -> 拒绝"

    # 表头是日期 -> 必定是数据列
    assert _is_param_block_column(
        _mk_param_sheet(datetime.datetime(2021, 12, 19), lambda r: 1.0)
    ) is False, "表头为日期 -> 拒绝"


# ===== 开关启用数统计（真实启用态，非"请求了多少"）=====
# 背景：run_core 曾按 sum(1 for on in sheet_values.values() if on) 判断有无启用表，
# 调用方传空 dict（合法场景：只跑宏、不改开关）时恒为 0 -> 误报「未启用任何工作表」，
# 而模板开关其实全启用、宏也确实追加了数据（verify_rounds_e2e K=3 实测命中）。
class _End:
    def __init__(self, row):
        self.Row = row


class _Cell:
    def __init__(self, ws, r, c):
        self._ws, self._r, self._c = ws, r, c

    @property
    def Value2(self):
        return self._ws._grid.get((self._r, self._c))

    def End(self, direction):        # noqa: N802 - 对齐 COM 接口命名
        return _End(self._ws._last_in_col(self._c))


class _Rows:
    def __init__(self, count):
        self.Count = count


class _FakeSheet:
    """最小 COM 工作表替身：只需支持 _last_row / _safe_com_val 用到的接口。"""

    def __init__(self, grid, max_row=200):
        self._grid = grid
        self.Rows = _Rows(max_row)

    def Cells(self, r, c):           # noqa: N802 - 对齐 COM 接口命名
        return _Cell(self, r, c)

    def _last_in_col(self, c):
        rows = [r for (r, cc), v in self._grid.items() if cc == c and v is not None]
        return max(rows) if rows else 1


def _mk_switch_sheet(rows):
    """rows: [(行号, A列, B列)]，B 列为 None 表示该格无值。"""
    grid = {}
    for r, a, b in rows:
        grid[(r, 1)] = a
        if b is not None:
            grid[(r, 2)] = b
    return _FakeSheet(grid)


def test_count_enabled_switches():
    # 区块外的内容必须被忽略；有键无值视为启用（对齐 config_io.read_full_config）
    # 注：r7 含句读标点（：，）被 _is_plausible_switch_key 排除，故条目数为 3 而非 4
    ws = _mk_switch_sheet([
        (1, "GEN_PERIODS", "5"),
        (2, "SILENT_MODE", "true"),
        (3, "=== 工作表自动新增数据开关 ===", None),
        (4, "垂直位移", "true"),
        (5, "水平位移", "false"),
        (6, "坑外水位", None),
        (7, "说明：以下为备注，不是开关", "true"),
    ])
    assert _count_enabled_switches(ws) == (2, 3), \
        "混合区块：true+空值=启用，false/非开关键不计"

    # 布尔 True（WPS 会把 "true" 自动存成布尔）与大写 TRUE 都必须识别
    ws2 = _mk_switch_sheet([
        (1, "=== 工作表自动新增数据开关 ===", None),
        (2, "垂直位移", True),
        (3, "水平位移", "TRUE"),
        (4, "坑外水位", "false"),
    ])
    assert _count_enabled_switches(ws2) == (2, 3), "布尔 True / 大写 TRUE 均识别为启用"

    # 全关 -> 0（只有这时才应触发告警）
    ws3 = _mk_switch_sheet([
        (1, "=== 工作表自动新增数据开关 ===", None),
        (2, "垂直位移", "false"),
        (3, "水平位移", "false"),
    ])
    assert _count_enabled_switches(ws3) == (0, 2), "全关 -> (0,2)（此时才应触发告警）"

    # 无开关区块
    ws4 = _mk_switch_sheet([(1, "GEN_PERIODS", "5"), (2, "SILENT_MODE", "true")])
    assert _count_enabled_switches(ws4) == (0, 0), \
        "无开关区块 -> (0,0)（宏默认全启用，不得告警）"


# ================ 6) _recalc_daily 的安全闸门 ================
# 背景：auto / minimal 完全依赖 WPS 自动重算，而本项目从不设置 app.Calculation
# ——它取的是用户自己的 WPS 配置。用户若设为"手动"，这两个模式会**静默导出陈旧数据**。
# 故检测到非自动时必须自动升级为 full。
AUTO = -4105            # xlCalculationAutomatic
MANUAL = -4135          # xlCalculationManual


class _RecApp:
    """记录调用序列的 App。"""

    def __init__(self, calculation=AUTO):
        self.Calculation = calculation
        self.calls = []

    def CalculateFull(self):
        self.calls.append("CalculateFull")

    def Calculate(self):
        self.calls.append("Calculate")


class _FakeWb:
    def __init__(self):
        self.calls = []

    def RefreshAll(self):
        self.calls.append("RefreshAll")
        return "RefreshAll"


class _NoCalcApp(_RecApp):
    """读 Calculation 抛异常（部分 WPS 版本 / 无头场景）-> 必须按最保守处理。"""

    @property
    def Calculation(self):
        raise AttributeError("no Calculation")

    @Calculation.setter
    def Calculation(self, _v):
        pass          # 基类 __init__ 会赋值；吞掉即可，读取侧仍抛异常


def test_recalc_daily():
    a, w = _RecApp(AUTO), _FakeWb()
    assert _recalc_daily(a, w, "auto") == ["RefreshAll"], "auto + 自动计算 -> 只 RefreshAll"

    a, w = _RecApp(MANUAL), _FakeWb()
    assert _recalc_daily(a, w, "auto") == ["CalculateFull", "RefreshAll"], \
        "auto + 手动计算 -> 升级为 full"

    a, w = _RecApp(AUTO), _FakeWb()
    assert _recalc_daily(a, w, "minimal") == [], "minimal + 自动计算 -> 什么都不做"

    a, w = _RecApp(MANUAL), _FakeWb()
    assert _recalc_daily(a, w, "minimal") == ["CalculateFull", "RefreshAll"], \
        "minimal + 手动计算 -> 升级为 full"

    a, w = _RecApp(AUTO), _FakeWb()
    assert _recalc_daily(a, w, "full") == ["CalculateFull", "RefreshAll"], \
        "full 不受计算模式影响"

    a, w = _NoCalcApp(), _FakeWb()
    assert _recalc_daily(a, w, "minimal") == ["CalculateFull", "RefreshAll"], \
        "读不到 Calculation -> 保守升级为 full"


# ==== 运行参数归一（core.run_params 单一权威源，2026-10-03 工程化轮）====
# 背景：桌面面板与 Web API 此前各自实现同一套口径，一致性只靠注释约定，且已产生
# 真实分歧（Web 的 sleepScale 只要求 >0，inf 会被放行 → 执行线程挂起）。归一收进
# core.run_params 后，这里穷举边界：两条路径遇到同一坏输入必须行为相同。
def test_run_params_needs_run_confirmation():
    """U-6：只对大额操作发问（>10），小额日常操作不加摩擦。

    边界取 10/11 两侧；非法值不在这里猜（更早的校验已拦下）。
    """
    assert needs_run_confirmation(1, 1) is False, "日常 1 期 1 轮不打扰"
    assert needs_run_confirmation(10, 10) is False, "恰好 10 不弹"
    assert needs_run_confirmation(11, 1) is True, "轮数 11 要确认"
    assert needs_run_confirmation(1, 11) is True, "期数 11 要确认"
    assert needs_run_confirmation("abc", 1) is False, "非法轮数不在纯函数里猜"


def test_run_params_format_run_summary():
    """U-7：摘要一行说清当前口径；日期清单优先时明确写出忽略期数/间隔。"""
    s = format_run_summary("3", "2", "", "1")
    assert s == "期数 3 · 间隔 2 天 · 起始 自动 · 轮数 1", s
    s2 = format_run_summary("3", "2", "2026-11-01", "1")
    assert "起始 2026-11-01" in s2, s2
    s3 = format_run_summary("999", "2", "", "5", date_count=4)
    assert s3.startswith("日期清单 4 期"), "清单优先时不得展示期数 999；实际=%r" % s3
    assert "期数/间隔忽略" in s3, s3


def test_run_params_rounds():
    assert coerce_rounds("abc") == (1, True), "rounds 非法回落 1"
    assert coerce_rounds(None) == (1, True), "rounds None 回落 1"
    assert coerce_rounds(0) == (1, True), "rounds 0 低于下限回落 1"
    assert coerce_rounds(1) == (1, False), "rounds 1 正常通过"
    assert coerce_rounds(400) == (365, True), "rounds 400 钳到上限 365"
    assert coerce_rounds(365) == (365, False), "rounds 365 恰好等于上限不钳"


def test_run_params_sleep_scale():
    assert coerce_sleep_scale(0) == (0.0, False), \
        "sleepScale 0 合法（= 不等待，桌面 P2 契约）"
    assert coerce_sleep_scale(-0.5) == (1.0, True), "sleepScale 负值回落"
    assert coerce_sleep_scale(float("inf")) == (1.0, True), \
        "sleepScale inf 必须回落（旧 Web 口径放行 inf 属真 bug）"
    assert coerce_sleep_scale(float("nan")) == (1.0, True), "sleepScale nan 必须回落"
    assert coerce_sleep_scale(10) == (10.0, False), "sleepScale 10 上界合法"
    assert coerce_sleep_scale(50) == (1.0, True), "sleepScale 50 超上界回落"
    assert coerce_sleep_scale("abc") == (1.0, True), "sleepScale 非数回落"


def test_run_params_modes_and_macro():
    assert coerce_pdf_mode("  COM ") == "com", "pdfMode 大小写/空白容错"
    assert coerce_pdf_mode("junk") == "com", "pdfMode 非法回落 com"
    assert coerce_pdf_mode("dialog") == "dialog", "pdfMode dialog 合法"
    assert coerce_recalc_mode("junk") == "full", "recalcMode 非法回落 full"
    assert coerce_recalc_mode("minimal") == "minimal", "recalcMode minimal 合法"
    assert coerce_macro("   ") == MACRO_DEFAULT, "macro 空白回落默认宏"
    assert coerce_macro("  MF_X  ") == "MF_X", "macro 正常值只去空白"

def test_run_params_seed_boundaries():
    """种子域 ``[0, 2^31-1]``：**两个端点都合法**（0 = 保持真随机，不是"非法回落"）。

    判别力：`if n < lo` 写成 `<=` ⇒ 种子 0 被判非法并标记"回落"（前端会显示
    「参数被修正」，而用户其实什么都没填）；`if n > hi` 写成 `>=` ⇒ 恰好 hi
    被钳制并标记（值不变但"被修正"的痕迹是假的）。
    """
    assert coerce_seed(0) == (0, False), "种子 0 = 关闭确定性随机，必须原样通过"
    assert coerce_seed(2147483647) == (2147483647, False), "恰好上界不应被标记钳制"
    assert coerce_seed(-1) == (0, True), "负种子回落 0"
    assert coerce_seed("abc") == (0, True), "非整数回落 0"
    assert coerce_seed(2147483648) == (2147483647, True), "超上界钳到上界并标记"
    assert coerce_seed(float("inf")) == (0, True), "inf 必须回落（不许当种子）"


def test_run_params_bool_normalisation():
    """布尔归一：``None``/空串 ⇒ False；真布尔与非空串按语义走。

    判别力：`if v is None` 写成 `is not None` ⇒ **所有非 None 值一律 False**
    （界面勾了「导出 PDF」却没导出）；`not in (...)` 写成 `in` ⇒ 字符串
    "false"/"0" 被读成 True（同一格语义反转）。
    """
    assert coerce_bool(None) is False
    assert coerce_bool("") is False
    assert coerce_bool(True) is True, "真布尔必须保持"
    assert coerce_bool(1) is True
    assert coerce_bool("true") is True
    assert coerce_bool("false") is False
    assert coerce_bool("0") is False
    assert coerce_bool(" no ") is False


def test_run_params_summary_rounds_default():
    """摘要的轮数格：``0`` / 纯空白都按「未填 ⇒ 1」展示，不得显示 0 或空。

    判别力：`str(rounds or "1").strip() or "1"` 两处 `or` 写成 `and` ⇒
    轮数 0 显示成「轮数 0」、纯空白显示成「轮数 」（用户以为这次会跑 0 轮）。
    """
    assert "轮数 1" in format_run_summary("2", "1", "", 0), format_run_summary("2", "1", "", 0)
    assert "轮数 1" in format_run_summary("2", "1", "", "   "), \
        format_run_summary("2", "1", "", "   ")




def test_resolve_random_seed_prefers_explicit_then_config():
    """种子归一：显式字段优先；否则取配置表里的字符串值（配置表一律是字符串）。

    判别力：`cfg.random_seed` 为 0/None 时不回退配置表 ⇒ 用户在表里填的种子永远不生效
    （只能靠「维护·诊断」传参）；反过来把字符串原样塞给采样层则会在 `int()` 处炸。
    """
    from types import SimpleNamespace

    from monitor_tool.core.run_params import resolve_random_seed

    assert resolve_random_seed(SimpleNamespace(random_seed=12345, config_values={})) == (12345, None)
    cfg = SimpleNamespace(random_seed=0, config_values={"RANDOM_SEED": "6789"})
    assert resolve_random_seed(cfg) == (6789, None), "配置表里的字符串种子必须被解析"
    cfg2 = SimpleNamespace(random_seed=None, config_values={"RANDOM_SEED": ""})
    assert resolve_random_seed(cfg2) == (0, None), "没填就是 0（真随机），不当异常"


def test_resolve_random_seed_surfaces_invalid_value_instead_of_silence():
    """非法种子**不得静默归 0**：必须返回一条给用户看的说明。

    判别力（bool-024 的真实缺陷形态）：用户填了 `abc` / `-5`，产出变成不可复现的真随机，
    而界面上一个字都没有 —— 用户会以为自己拿到的是"可复现"的数。
    """
    from types import SimpleNamespace

    from monitor_tool.core.run_params import resolve_random_seed

    seed, note = resolve_random_seed(SimpleNamespace(random_seed=0,
                                                     config_values={"RANDOM_SEED": "abc"}))
    assert seed == 0 and note and "abc" in note and "不可复现" in note, note

    seed2, note2 = resolve_random_seed(SimpleNamespace(random_seed=0,
                                                       config_values={"RANDOM_SEED": "-5"}))
    assert seed2 == 0 and note2 and "不可复现" in note2

    seed3, note3 = resolve_random_seed(SimpleNamespace(random_seed=0,
                                                       config_values={"RANDOM_SEED": "9999999999"}))
    assert seed3 == 2147483647 and note3 and "上限" in note3, (seed3, note3)

    assert resolve_random_seed(SimpleNamespace(random_seed=0,
                                               config_values={"RANDOM_SEED": "0"})) == (0, None)

# ===== 7) 回读对账名单取真实表名（2026-10-11 表名单一事实源）=====
def _mk_renamed_workbook(tmp_path):
    """四张表的合成汇总表：表A / 新增表 / 改名后表 / 被关掉的表（均含日期表头）。"""
    import datetime

    import openpyxl

    tpl = str(tmp_path / "汇总表_改名.xlsm")
    d1 = datetime.date(2026, 7, 30)
    dates = [d1, d1 + datetime.timedelta(1), d1 + datetime.timedelta(2)]  # 到 08-01
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for nm in ("表A", "新增表", "改名后表", "被关掉的表"):
        ws = wb.create_sheet(nm)
        for c, d in enumerate(dates, start=1):
            ws.cell(row=1, column=c, value=d)
        for c in range(1, len(dates) + 1):
            ws.cell(row=2, column=c, value=1.23)
    wb.save(tpl)
    wb.close()
    return tpl


def test_readback_target_names_are_real_sheet_names(tmp_path):
    """🔴 守卫：回读对账名单 = **工作簿真实表名** ∩ 「按宏 fail-open 语义视为启用」。

    实测缺陷（改前）：``_rb_names = [n for n, v in ctx.sheet_values.items() if v]``
    直接拿开关快照的键当名单。用户改名/删表后，旧名在 ``verify_append_readback``
    里与自动识别出的真实表集合**取交集为 0** → 核对 0 张表 → ``no_dates`` 为空 →
    ``ok=True``，对账**假绿**——恰恰掩盖「某表静默漏写」这个对账本要抓的场景。

    判别力自检（已实测）：注入（改回取 ``sheet_values`` 的键）→ 本用例红
    （名单里只剩「表A」，且对账只核对到 1 张表）；还原 → 绿。
    ⚠ 注入前已确认该路径会被走到：合成表里有「新增表」「改名后表」两张都不在快照里。
    """
    from monitor_tool.core.readback import verify_append_readback
    from monitor_tool.core.run_core import _readback_target_names

    tpl = _mk_renamed_workbook(tmp_path)
    # 开关快照：含一个**工作簿里已不存在**的旧名、缺「新增表」、显式关掉一张
    stale = {"表A": True, "改名前的表": True, "被关掉的表": False}

    names = _readback_target_names(tpl, stale)
    got = set(names or [])
    assert got == {"表A", "新增表", "改名后表"}, (
        "名单必须是真实表 ∩ fail-open 启用态，实测 %s" % sorted(got))
    assert "改名前的表" not in got, "工作簿里已不存在的旧名不得进入名单"
    assert "被关掉的表" not in got, "用户显式关掉的表不得进入名单（否则会误报漏写）"

    # 端到端：喂给对账后，新表/改名表必须**真被核对到**，而不是核对 0 张假绿
    rpt = verify_append_readback(tpl, sheet_names=names, expected_last_date="2026-08-01")
    assert {s.name for s in rpt.sheets} == {"表A", "新增表", "改名后表"}, (
        "对账必须覆盖新表与改名后的表，实测 %s" % [s.name for s in rpt.sheets])
    assert rpt.ok is True, "三张表日期一致且吻合预期 -> 对账应判一致（%s）" % rpt.error


def test_readback_target_names_none_without_switch_info(tmp_path):
    """无开关信息（「只跑宏、不改开关」是合法场景）时返回 None，沿用自动识别全部。"""
    from monitor_tool.core.run_core import _readback_target_names

    tpl = _mk_renamed_workbook(tmp_path)
    assert _readback_target_names(tpl, None) is None, "无开关信息 -> 交给对账侧自动识别"
    assert _readback_target_names(tpl, {}) is None, "空开关表 -> 同上"
    assert _readback_target_names(str(tmp_path / "不存在.xlsm"), {"表A": True}) is None, \
        "文件打不开 -> 软着陆返回 None（绝不冒泡影响收尾）"


# ---------------------------------------------------------------------------
# _drain_alerts 的**次数语义**（2026-10-17 全面审查轮 P0-6 补）
#
# 为什么必须有这组用例：`c737c57` 把 6 处重复样板合并成 1 个函数，等价性闸门
# （`_verify_refactor_equivalence`）与 46 条行为用例**全部通过**，但实测注入
# `times: int = 5 → 1` 或删掉 `sleep(0.2)` 后**仍然全绿** —— 因为 fake 场景里
# `_try_handle_wps_alert` 恒返回 False，循环第一轮就 break，`sleep(0.2)` 那一行
# 在 851 条用例里**从未执行**。合并省下了重复，却也把"某处少清一次"这类失效
# 从"6 处之一"变成"唯一实现"，而它依然没有任何断言看着。
#
# 判别力：`times` 默认改 1 → 第 1 条红；删 `sleep(0.2)` → 第 1、2 条红；
#        把 `break` 改成 `continue` → 第 2 条红。
# ---------------------------------------------------------------------------
def _drive_alert(monkeypatch, results):
    """用 results 序列驱动 `_try_handle_wps_alert`，返回真实调用次数容器。

    末项会被重复返回（模拟"弹窗源源不断"），便于测 times 上界。
    """
    calls: list[int] = []

    def _fake(main_hwnd, pids):
        idx = len(calls)
        calls.append(idx)
        return results[idx] if idx < len(results) else results[-1]

    # 【§101 行数债轮 · 2026-10-24】`_drain_alerts` 已搬到 core/run_single.py ⇒
    #   `_try_handle_wps_alert` 的**调用点**在 run_single 的命名空间里解析
    #   ⇒ 打桩必须打在 run_single（打在 run_core 上是**空转**：射针不响）。
    monkeypatch.setattr("monitor_tool.core.run_single._try_handle_wps_alert", _fake)
    return calls


def test_drain_alerts_default_times_is_five(monkeypatch):
    """默认最多清 5 次，且每次清掉后必须等待 0.2s。"""
    calls = _drive_alert(monkeypatch, [True])
    sleeps: list[float] = []
    _drain_alerts(1, [1], lambda s: sleeps.append(s))
    assert len(calls) == 5, "默认应尝试 5 次（`times: int = 5` 被改动会让本断言变红）"
    assert len(sleeps) == 5, "每清掉一个弹窗都要等一下（删 sleep 会让本断言变红）"
    assert sleeps == [0.2] * 5, "等待时长应为 0.2s"


def test_drain_alerts_stops_at_first_no_alert(monkeypatch):
    """没有弹窗就立刻停：第 3 次返回 False ⇒ 只请求 3 次、只等待 2 次。"""
    calls = _drive_alert(monkeypatch, [True, True, False])
    sleeps: list[float] = []
    _drain_alerts(1, [1], lambda s: sleeps.append(s))
    assert len(calls) == 3, "清完即停（break 被改成 continue 会让本断言变红）"
    assert len(sleeps) == 2, "返回 False 的那一次不应等待"


def test_drain_alerts_honors_explicit_times(monkeypatch):
    """显式 `times=3`（"打开会话"那处调用的口径）必须被尊重。"""
    calls = _drive_alert(monkeypatch, [True])
    sleeps: list[float] = []
    _drain_alerts(1, [1], lambda s: sleeps.append(s), times=3)
    assert len(calls) == 3 and len(sleeps) == 3, "times 参数未生效"


# ---------------------------------------------------------------------------
# run_all_tests 的退出码契约垫片。
#
# ⚠ 删掉这段 = 门禁静默失效：`run_all_tests.run_one()` 以子进程跑本脚本并**取退出码**。
#   pytest 形态下若没有垫片，直接 `python tests/test_run_core_pure.py` 只会「导入模块、
#   一个 test 函数都不执行」然后 exit 0 —— 门禁显示全绿而实际零断言运行。
#   （这正是 `test_gate_coverage.py` 那类守卫要防的「恒真」失效形态。）
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    import pytest
    raise SystemExit(pytest.main([__file__, "-q", "--no-header", "-p", "no:cacheprovider"]))

# ---------------------------------------------------------------------------
# 每表随机参数上下限校验（2026-10-17 全面审查修复轮 · P1-2）
#
# 缺口形态：桌面只判 `kind == "inline"`，Web 判 min/max 或 NoiseMin/NoiseMax
# 但**与 kind 无关** ⇒ `let` 类表把「随机下限/上限」填反时：Web 返回 400，
# 桌面**零提示**并照常跑宏（RAND 区间反向 → 静默产出范围异常值）。
#
# 现判定收到 core，两端共用；键对**从参数表推导**而非写死 token
# （写死两组 token 正是当初两端分叉的成因，且下一个 kind 又会漏）。
#
# 判别力：① 把 `limit_pair_for` 的 `label.endswith("下限")` 改成 `"下限" in label`
#        → 第 3 条变红（block 的「Δ下限(-)」被误当区间下界）；
#        ② 把 `random_params_problem` 退回"只查 inline" → 第 2 条变红。
# ---------------------------------------------------------------------------
def test_limit_pair_derived_per_kind():
    """键对从参数表推导：inline/let 有成对上下限，block 没有（正负幅度≠区间）。"""
    from monitor_tool.core.config_validate import limit_pair_for

    assert limit_pair_for("inline") == ("min", "max")
    assert limit_pair_for("let") == ("NoiseMin", "NoiseMax")
    assert limit_pair_for("block") is None, \
        "block 的「Δ下限(-)/Δ上限(+)」是正负两向幅度，不是同一区间的上下界"


def test_random_params_problem_blocks_let_inverted():
    """🔴 P1-2 核心：`let` 类表填反必须被拦（桌面端此前完全不拦）。"""
    from monitor_tool.core.config_validate import random_params_problem

    problems = random_params_problem({"水平位移": {"NoiseMin": 0.5, "NoiseMax": -1.6}})
    assert problems, "let 表下限(0.5) > 上限(-1.6) 必须报错（静默错数据）"
    assert "水平位移" in problems[0]


def test_random_params_problem_blocks_inline_inverted():
    """`inline` 类表填反同样被拦（桌面原有行为，不能因下沉而丢失）。"""
    from monitor_tool.core.config_validate import random_params_problem

    assert random_params_problem({"墙顶垂直位移": {"min": 5, "max": 1}})


def test_random_params_problem_ignores_block_amplitudes():
    """反向守卫：block 的 I2(Δ上限)/I3(Δ下限) **不得**被当成区间上下界。

    Δ下限=-1.53、Δ上限=0.8 是"负向幅度/正向幅度"，把它们反填不是错误配置；
    若判据写成 `"下限" in label` 就会误拦，属"修一个不一致、造一个新误报"。
    """
    from monitor_tool.core.config_validate import random_params_problem

    assert random_params_problem({"墙身测斜": {"I2": 0.1, "I3": 0.9}}) == []


def test_random_params_problem_flags_non_finite():
    """NaN 不能让"下限>上限"恒 False 而静默漏检（项目数值入口红线）。"""
    from monitor_tool.core.config_validate import random_params_problem

    problems = random_params_problem({"S1": {"min": float("nan"), "max": 5}})
    assert problems and "有限数" in problems[0]


# --------------------------------------------------------------------------- #
# 逐测点参数非有限数（2026-11-21 §385）—— 与上一条**同型**的另一条入口。
#
# 危害链（实测）：HTTP body 带 NaN ⇒ json 默认接受 ⇒ api float() 不抛异常 ⇒
# PointSpec(alarm=nan) ⇒ 旧 _check_spec 的 `alarm<=0` 恒 False 放行 ⇒ 写进 CSV
# ⇒ 运行时"位移>报警线"恒 False ⇒ **超限永不报警且界面显示配置正常**。
# 这里逐字段钉住 core 最后一道防线；api 侧另有一条 HTTP 级用例。
# --------------------------------------------------------------------------- #

def test_point_spec_rejects_non_finite_for_every_field():
    """四个字段的 NaN / ±inf 都必须被 validate_spec 拦下并点名字段。"""
    from monitor_tool.core import point_params as pp

    for field in ("noise_min", "noise_max", "alarm", "step"):
        for bad in (float("nan"), float("inf"), float("-inf")):
            spec = pp.PointSpec(**{field: bad})
            try:
                pp.validate_spec(spec, "单元格X")
            except pp.PointParamsError as exc:
                assert field in str(exc), "%s=%r 的报错应点名字段：%s" % (field, bad, exc)
                assert "有限数" in str(exc)
            else:
                raise AssertionError("%s=%r 绕过了 isfinite 防线（静默漏检）" % (field, bad))


def test_point_spec_still_accepts_finite_and_none():
    """反例守卫：有限数与 None（不覆盖）照常通过，别把防线加过头。"""
    from monitor_tool.core import point_params as pp

    assert pp.validate_spec(pp.PointSpec(noise_min=-0.5, noise_max=0.8, alarm=35.0, step=0.5),
                            "正常") is None
    assert pp.validate_spec(pp.PointSpec(), "全空不覆盖") is None
    # 大但有限的值不该被"非有限数"防线误伤（若有人把阈值写成 abs(v)<1e6 就会红）
    assert pp.validate_spec(pp.PointSpec(alarm=1e9), "大但有限") is None


# --------------------------------------------------------------------------- #
# 表级限差/步长值域（2026-11-16）—— 与逐点 point_params._check_spec 同口径（严格 >0）
#
# 为什么必须补：CorrectionStep=0 ⇒ CEILING(x,0)=0 ⇒ 修正静默失效；
# MaxDeviation<0 ⇒ 每格都被判越限 ⇒ 整表被拉向 0。两者都不报错、不告警。
# token 清单从 _KIND_PARAMS 的 label 取（"限差"/"步长"），不硬编码表名。
# --------------------------------------------------------------------------- #

def test_random_params_problem_requires_limit_ge_zero_and_step_gt_zero():
    """表级口径按原始需求逐字：限差 >=0、步长 >0（**两者不是同一口径**）。

    原始登记：`code-review-param-integrity-2026-10-17.md` 行动清单第 2 项
    「给 `MaxDeviation >= 0`、`CorrectionStep > 0` 加值域」。
    ⚠ 不能用逐点 `point_params._check_spec` 的「一律 >0」覆盖这里 ——
    E2E 双限差套件正是用「限差=0」验证「该维全部被夹」的正确行为。
    """
    from monitor_tool.core.config_validate import random_params_problem

    # 限差：<0 非法（整表被拉向 0）
    for token in ("MaxDeviation", "MaxDeviationNow", "I17"):
        problems = random_params_problem({"水平位移": {token: -1}})
        assert problems and token in problems[0], "%s<0 必须拦下" % token
    # 步长：=0 非法（CEILING(x,0)=0 ⇒ 修正静默失效）
    for token in ("CorrectionStep", "I18"):
        problems = random_params_problem({"水平位移": {token: 0}})
        assert problems and token in problems[0], "%s=0 必须拦下" % token


def test_random_params_problem_allows_zero_limit_for_full_clamp_scenario():
    """🔴 限差=0 是**合法边界场景**：E2E 用它验证「本次/累计列全部被夹」。

    首次实现误照逐点口径做成严格 >0 ⇒ 真机 `E2E 双限差维度` 整条判红，
    段2 明明 PASS（A2_real/B2_real 全部被夹 48 行）却在入口被拒。本条钉住
    「限差=0 能过校验」这件事，防止再次把合法场景判成非法。
    """
    from monitor_tool.core.config_validate import random_params_problem

    assert random_params_problem({
        "水平位移": {"MaxDeviationNow": 0.0, "CorrectionStep": 0.5},
        "墙身测斜": {"I17": 0.0, "I18": 1.0},
    }) == [], "限差=0 被误判为非法 ⇒ 真机双限差套件与用户全夹配置都会被挡"


def test_random_params_problem_accepts_positive_and_ignores_amplitudes():
    """反向对照：正常值不报错；block 的 I2/I3 是正负幅度，不是限差，不得误拦。"""
    from monitor_tool.core.config_validate import random_params_problem

    assert random_params_problem({
        "水平位移": {"MaxDeviation": 19.6, "MaxDeviationNow": 5.0, "CorrectionStep": 0.5},
        "墙身测斜": {"I17": 50.0, "I18": 1.0, "I2": 0.8, "I3": -1.53},
    }) == [], "正例被误拦 ⇒ 表级校验会挡住所有正常模板"

    # inject 缺陷对照：把某个正例改成 0，必须立刻报错（防「两个正例都空」的恒真）
    assert random_params_problem({"水平位移": {"CorrectionStep": 0}}), \
        "对照 steps 不生效时本条恒真"


def test_random_params_problem_desktop_message_format():
    """文案可选：桌面逐字沿用既有 UI 文案，不因下沉 core 而变样。"""
    from monitor_tool.core.config_validate import random_params_problem

    msg = random_params_problem({"水平位移": {"NoiseMin": 2, "NoiseMax": 1}},
                                desktop=True)[0]
    assert msg == "水平位移 的随机下限(2)应不大于上限(1)"


def test_enum_fields_must_declare_choices():
    """schema 的 enum 字段必须带第 6 位 choices —— 否则清洗器会**静默放行任意值**。

    为什么要有这条（§396 复盘）：`_clean_enum` 的实现是

        choices = f[5] if len(f) > 5 else None

    缺 choices ⇒ ``choices = None`` ⇒ 任何提交值都被接受且不报错（"取值非法"那条分支
    永不触发）。而变异分析里 ``len(f) > 5 → >= 5`` 之所以被判定为**等价体**，
    恰恰依赖"所有 enum 字段都带 choices"这个前提。前提没人守，将来新增一个 5 元组
    enum 字段就会同时发生两件事：① 该字段的合法性校验静默消失；② 那个变异体从等价体
    变成"``f[5]`` 越界崩溃"的活路径 —— 且两件事都不会有任何报错提示。

    PASS 文案：enum 字段全部带 choices，且清单非空（防恒真）
    """
    from monitor_tool.core.config_validate import _fields

    enums = [f for f in _fields() if len(f) >= 3 and str(f[2]) == "enum"]
    assert enums, "schema 里应当至少有一个 enum 字段（否则下面的断言恒真）"
    bad = [f[0] for f in enums if len(f) <= 5 or not f[5]]
    assert bad == [], (
        "这些 enum 字段没有声明 choices（清洗器会静默放行任意值）：%r" % (bad,))


# ============================================================================
# §452 宏同源列定位（审计 0/4）
# ============================================================================

def test_header_pairs_ignores_non_string_and_empty_headers():
    """非字符串与空表头必须跳过（不能把数字/空串当 key 去配对）。"""
    from monitor_tool.core.macro_columns import header_pairs
    row = [None, 123, "", "本次A", "上次A"]
    assert header_pairs(row) == [(4, 5, "上次A")]


def test_header_pairs_requires_both_current_and_previous():
    """只配「本次/上次」都有的后缀；单边表头不许出现在结果里。"""
    from monitor_tool.core.macro_columns import header_pairs
    row = ["本次A", "上次A", "本次B", "上期C"]
    assert header_pairs(row) == [(1, 2, "上次A")]
