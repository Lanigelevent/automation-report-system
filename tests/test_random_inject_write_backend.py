# -*- coding: utf-8 -*-
"""random_inject 双写后端 + P0 数据安全闸门行为测试（2026-10-15 覆盖率收口轮 · O5 残留）。

背景
----
``random_inject.py``（随机参数读写/双写后端）2026-10-15 基线实测 **71%**
（476 语句 / 缺失 139）。缺口分两类，本文件各取其「行为价值」而非凑数：

  ① **P0 数据安全闸门**（完全无行为测试）：
     ``_is_param_block_column``（P0-1 根因修复：判错会把随机参数写进观测数据列）、
     ``_param_block_value_sane`` / ``_spec_values_sane``（P0-1 纵深防御）。
     这三条是「宁可漏注入、绝不写坏数据」取向的落点，缺陷形态是静默数据损坏。

  ② **双写后端**（I3 后 COM 路径零测试）：
     ``com_random_write`` 的 ProgID 回退、``_xlfn./_xlpm.`` 前缀剥离（P2-11 热修，
     剥离缺失曾致 UAT-C 随机写回失败）、Save/Close/Quit 语义（含「仅当实例中
     无其它工作簿才退出」的数据安全条款）、占用拦截、``_apply_random_values``
     后端分发、openpyxl 回退后端的占用拦截与保全保存。

隔离声明：COM 全部走 fake（``sys.modules`` 注入假 ``win32com.client``），
**绝不 Dispatch 真实 WPS**；文件写路径用 tmp_path 真临时文件 + 保全保存被
monkeypatch 为记录桩（保全语义本身由 test_save_config_preserves_macro 套件锁定）。

运行： py -3 -m pytest tests/test_random_inject_write_backend.py -q
"""
from __future__ import annotations

import datetime
import os
import re
import sys
import types

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for _p in (_ROOT, os.path.join(_ROOT, "src"), _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import pytest  # noqa: E402

import monitor_tool.core.random_inject as ri  # noqa: E402

# 列号→列字母：§128 · N2 收敛到 `core/column_ref.py`（单一事实源，本文件只转发）。
# ⚠ 反方向 `_addr_to_rc` **保持本地正则解析**（不引 `col_index`）⇒ fake 的
#   「写地址 → 读地址」是**两套独立口径**：单源若把 27 写成 `AB`，正则解回 28
#   ⇒ 本文件的 `cell()`/`iter_rows()`/`max_row` 当场错 ⇒ 测试转红（**交叉校验**，
#   不是自我循环）⇒ 收敛不削减判别力。
from monitor_tool.core.column_ref import col_letter as _col_letter  # noqa: E402

# ===========================================================================
# fake 工作表 / 工作簿
# ===========================================================================


def _addr_to_rc(addr: str) -> tuple[int, int]:
    m = re.match(r"([A-Z]+)(\d+)", addr)
    col = 0
    for ch in m.group(1):
        col = col * 26 + (ord(ch) - 64)
    return int(m.group(2)), col


class FakeCell:
    def __init__(self, value, coordinate="A1"):
        self.value = value
        self.coordinate = coordinate


class FakeWs:
    """最小工作表：cells {addr: value}；cell()/[addr]/iter_rows/max_row/title。

    ⚠ [addr] 必须返回**稳定**的 Cell 实例：生产写回是 ``ws[addr].value = x``，
    若每次新建临时 Cell，赋值会落在临时对象上而丢失。
    """

    def __init__(self, cells=None, max_row=None, title="S1", merged=None):
        self.title = title
        self._max_row = max_row
        self.merged_cells = types.SimpleNamespace(ranges=merged or [])
        self._cell_cache = {}
        for addr, v in (cells or {}).items():
            self._cell_cache[addr] = FakeCell(v, addr)

    @property
    def cells(self):
        return {a: c.value for a, c in self._cell_cache.items()}

    @property
    def max_row(self):
        if self._max_row is not None:
            return self._max_row
        best = 0
        for a, c in self._cell_cache.items():
            if c.value is not None:
                best = max(best, _addr_to_rc(a)[0])
        return best

    def cell(self, row, column):
        return self[f"{_col_letter(column)}{row}"]

    def __getitem__(self, addr):
        c = self._cell_cache.get(addr)
        if c is None:
            c = FakeCell(None, addr)
            self._cell_cache[addr] = c
        return c

    def __setitem__(self, addr, cell):
        self[addr].value = cell.value

    def iter_rows(self, min_row=1, max_row=None, min_col=1, max_col=None, **_kw):
        top = max_row if max_row is not None else self.max_row
        last_col = max_col
        if last_col is None:
            last_col = max((_addr_to_rc(a)[1] for a in self._cell_cache
                            if self._cell_cache[a].value is not None), default=1)
        for r in range(min_row, top + 1):
            yield [self[f"{_col_letter(c)}{r}"]
                   for c in range(min_col, last_col + 1)]


class FakeWb:
    def __init__(self, sheets=None):
        self._sheets = dict(sheets or {})      # name -> FakeWs
    @property
    def sheetnames(self):
        return list(self._sheets)
    def __getitem__(self, name):
        return self._sheets[name]
    def __contains__(self, name):
        return name in self._sheets


# block 参数区全套数值（与 _KIND_PARAMS["block"] 的 token 对齐，全部在域内）
BLOCK_SANE = {
    "I1": "参数区",
    "I2": 0.8, "I3": -1.53, "I4": 0.15, "I5": 1, "I6": 2, "I7": 0.8,
    "I8": 12, "I9": 1, "I10": 6, "I11": 20, "I12": -1, "I13": 4,
    "I14": 28, "I15": 1, "I16": 3,
}

LET_FORMULA = ("=LET(_xlpm.NoiseMin_mm,-1.6,_xlpm.NoiseMax_mm,0.5,"
               "RAND()*(_xlpm.NoiseMax_mm-_xlpm.NoiseMin_mm)+_xlpm.NoiseMin_mm)")


# ===========================================================================
# ① P0 数据安全闸门
# ===========================================================================

def test_param_block_column_rejects_data_columns():
    """I 列出现日期/空档/布尔/文本任一 → 非参数区（P0-1：绝不写观测数据列）。"""
    base = dict(BLOCK_SANE)
    assert ri._is_param_block_column(FakeWs(base)) is True, "全数值参数区应判 True"
    d = dict(base); d["I1"] = datetime.datetime(2026, 1, 1)
    assert ri._is_param_block_column(FakeWs(d)) is False, "I1 是日期 → 数据列"
    d = dict(base); d["I5"] = None
    assert ri._is_param_block_column(FakeWs(d)) is False, "空档 → 数据列"
    d = dict(base); d["I5"] = True
    assert ri._is_param_block_column(FakeWs(d)) is False, "布尔 → 数据列"
    d = dict(base); d["I5"] = "=(M2-L2)*1000"
    assert ri._is_param_block_column(FakeWs(d)) is False, "公式/文本 → 数据列"
    d = dict(base); d["I7"] = datetime.date(2026, 1, 1)
    assert ri._is_param_block_column(FakeWs(d)) is False, "中途日期 → 数据列"
    d = dict(base); d["I1"] = "2026-01-01"     # 文本表头非日期 → 仍参数区
    assert ri._is_param_block_column(FakeWs(d)) is True
    # cell() 抛异常 → False（宁可漏判）
    class BoomWs:
        def cell(self, *a):
            raise RuntimeError("boom")
    assert ri._is_param_block_column(BoomWs()) is False


def test_param_block_value_sane_read_path():
    """读路径判据：不校验 int 整数性（与写路径的**已知口径差**）；非有限值拒绝。"""
    assert ri._param_block_value_sane("ratio01", 0.5) is True
    assert ri._param_block_value_sane("ratio01", 5.0) is False, "噪声占比越界 → 降级"
    assert ri._param_block_value_sane("switch01", 1) is True
    assert ri._param_block_value_sane("switch01", 0.7) is False, "离散集精确相等"
    assert ri._param_block_value_sane("int", 1.5) is True, \
        "读写口径差（有意）：读路径不校验整数性，否则模板进入工具修不了的状态"
    assert ri._param_block_value_sane("int", 5) is False, "int 域 1~3"
    assert ri._param_block_value_sane("float", -999.0) is True, "float 无界"
    assert ri._param_block_value_sane("float", float("nan")) is False, "NaN → 降级"
    assert ri._param_block_value_sane("sign", -3.0) is True, "sign 无域限制"
    assert ri._param_block_value_sane("unknown_ptype", 1.0) is False, "未登记 → 保守 False"


def test_spec_values_sane_gate():
    """_spec_values_sane：block 表值不健全 → 不得写入（P0-1 纵深防御）。"""
    spec = {"kind": "block", "params": ri._KIND_PARAMS["block"], "unit": ""}
    ws = FakeWs(BLOCK_SANE)
    assert ri._spec_values_sane(spec, ws) is True, "健全参数区 → 允许"
    assert ri._spec_values_sane({"kind": "let", "params": []}, ws) is True, "非 block 恒放行"
    d = dict(BLOCK_SANE); d["I5"] = True
    assert ri._spec_values_sane(spec, FakeWs(d)) is False, "布尔 → 拒绝写入"
    d = dict(BLOCK_SANE); d["I5"] = "=(M2-L2)*1000"
    assert ri._spec_values_sane(spec, FakeWs(d)) is False, "分析区公式混入 → 拒绝写入"
    d = dict(BLOCK_SANE); d["I4"] = 5.0
    assert ri._spec_values_sane(spec, FakeWs(d)) is False, "ratio01 越界 → 拒绝写入"
    d = dict(BLOCK_SANE); d["I5"] = None
    assert ri._spec_values_sane(spec, FakeWs(d)) is True, "空档容忍（参数区可不满行）"
    # token 无法解析为行号 → continue（不炸、不误拒）
    spec_bad = {"kind": "block",
                "params": [("X9", "怪token", 0.0, "float")], "unit": ""}
    assert ri._spec_values_sane(spec_bad, ws) is True
    # spec 异常形态 → False（防御性）
    assert ri._spec_values_sane({"kind": "block"}, ws) is False


# ===========================================================================
# ② 识别 / 读取（fake wb + monkeypatch 探测函数）
# ===========================================================================

@pytest.fixture()
def no_weather(monkeypatch):
    """把天气/数据表探测钉死，隔离 template_recog 指纹逻辑（其自身已有套件）。"""
    monkeypatch.setattr(ri, "detect_weather_sheet", lambda wb: None)
    return monkeypatch


def test_resolve_spec_kinds(no_weather):
    """let / inline(带偏移、无偏移) / block / 未知 → 四类判定。"""
    wb = FakeWb({"S1": FakeWs({"A1": LET_FORMULA})})
    spec, _fam, formula = ri._resolve_spec("S1", wb)
    assert spec and spec["kind"] == "let", "含 _xlpm.Noise → let"
    wb = FakeWb({"S1": FakeWs({"A1": "=RAND()*(10-5)+2"})})
    spec, _fam, _f = ri._resolve_spec("S1", wb)
    assert spec and spec["kind"] == "inline"
    wb = FakeWb({"S1": FakeWs({"A1": "=RAND()*(20-5)"})})
    spec, _fam, _f = ri._resolve_spec("S1", wb)
    assert spec and spec["kind"] == "inline", "无偏移纯数字字面量 → inline（P2-7）"
    wb = FakeWb({"S1": FakeWs({"A1": "=RAND()*(A1-B1)"})})
    spec, _fam, formula = ri._resolve_spec("S1", wb)
    assert spec is None, "含单元格引用的无偏移 RAND 不识别（宁可漏判）"
    assert formula is not None, "公式仍回传（供复用）"
    no_weather.setattr(ri, "_is_param_block_column", lambda ws: True)
    wb = FakeWb({"S1": FakeWs({})})
    spec, _fam, _f = ri._resolve_spec("S1", wb)
    assert spec and spec["kind"] == "block", "无 RAND 但 I 列是参数区 → block"


def test_resolve_spec_weather_table(no_weather, monkeypatch):
    """天气表名 → 无随机参数（spec None）。"""
    monkeypatch.setattr(ri, "detect_weather_sheet", lambda wb: "天气")
    wb = FakeWb({"天气": FakeWs({"A1": LET_FORMULA})})
    spec, _fam, _f = ri._resolve_spec("天气", wb, "天气")
    assert spec is None


def test_iter_random_targets_skips_unsane(no_weather, capsys):
    """P0-1：值不健全的 block 表一律跳过 + 留痕。"""
    wb = FakeWb({"S1": FakeWs(dict(BLOCK_SANE)),
                 "S2": FakeWs({**BLOCK_SANE, "I4": 5.0})})   # 越界数值：block 判 True 但 sane 判 False
    targets = list(ri._iter_random_targets(wb))
    assert [s for s, _ in targets] == ["S1"], "不健全的 S2 必须跳过"
    out = capsys.readouterr().out
    # §501：原来只查 "跳过" 两个字 —— 换个表名照样绿。留痕必须能**指到是哪个表**。
    assert "S2" in out and "跳过" in out, "留痕必须点名被跳过的表（S2）" 


def test_scan_sheet_random_cap_print(capsys):
    """>4000 行封顶截断必须留痕（遗留⑥：静默漏识别禁止）。"""
    ws = FakeWs({"A1": "=RAND()*(20-5)"}, max_row=5000)
    formula, has_i = ri._scan_sheet_random(ws)
    assert formula and "RAND" in formula
    assert has_i is False
    assert "4000" in capsys.readouterr().out


def test_read_random_values_all_kinds(no_weather):
    """block / let(带 _mm 后缀) / inline 读取；未命中的参数回默认值。"""
    wb = FakeWb({"B1": FakeWs(dict(BLOCK_SANE)),
                 "L1": FakeWs({"A1": LET_FORMULA}),
                 "I1": FakeWs({"A1": "=RAND()*(10-5)+2"})})
    out = ri._read_random_values(wb)
    assert out["B1"]["I2"] == 0.8 and out["B1"]["I6"] == 2, "block 逐格读取"
    assert out["L1"]["NoiseMin"] == -1.6 and out["L1"]["NoiseMax"] == 0.5, \
        "let 按 _mm 后缀读取"
    assert out["L1"]["MaxDeviation"] == 19.6, "公式缺失项回默认兜底"
    assert out["I1"]["min"] == 2 and out["I1"]["max"] == 7, \
        "inline: min=偏移, max=偏移+(max-min)"


def test_read_random_values_scan_cache_reuse(no_weather):
    """提供 scan_cache 时直接复用公式，不再整表扫描。"""
    ws = FakeWs({"A1": LET_FORMULA})
    wb = FakeWb({"S1": ws})
    spec, _fam, formula = ri._resolve_spec("S1", wb)
    cache = {"S1": (spec, "desc", formula)}
    # iter_rows 一旦被调用即炸（证明没有重新扫描）
    def boom(*a, **k):
        raise AssertionError("scan_cache 在场时不得重新扫描")
    ws.iter_rows = boom
    out = ri._read_random_values(wb, scan_cache=cache)
    assert out["S1"]["NoiseMin"] == -1.6


# ===========================================================================
# ③ 写计划 / 写回
# ===========================================================================

def test_plan_and_apply_let_rewrite(no_weather):
    """let：公式按 token 逐个改写，值同步进单元格，返回 (表数, 格数)。"""
    ws = FakeWs({"A1": LET_FORMULA, "A2": LET_FORMULA})
    wb = FakeWb({"S1": ws})
    vals = {"S1": {"NoiseMin": -2.5, "NoiseMax": 0.8}}
    plan = ri._plan_random_writes(wb, vals)
    assert plan and all(p[3] is True for p in plan), "let 写公式文本"
    cs, cc = ri._apply_random_to_wb(wb, vals)
    assert cs == 1 and cc == len(plan) > 0
    newf = ws.cells["A1"]
    assert "_xlpm.NoiseMin_mm,-2.5" in newf, "NoiseMin 已替换"
    assert "_xlpm.NoiseMax_mm,0.8" in newf, "NoiseMax 已替换"
    assert "_xlpm.NoiseMin_mm,-1.6" not in newf, "旧值不得残留"


def test_plan_inline_offset_and_missing(no_weather):
    """inline：带偏移/无偏移均改写为规范带偏移形式；min/max 缺失 → 跳过。"""
    ws = FakeWs({"A1": "=RAND()*(10-5)+2", "A2": "=RAND()*(20-5)"})
    wb = FakeWb({"S1": ws})
    plan = ri._plan_random_writes(wb, {"S1": {"min": 1.0, "max": 6.0}})
    assert len(plan) == 2, "两类公式都命中"
    for _s, _addr, text, is_formula in plan:
        assert is_formula is True
        assert text == "=RAND()*(6-1)+1", "统一改写为规范带偏移形式（含前导=，与原实现一致）"
    # min/max 缺失 → 不产生写计划
    assert ri._plan_random_writes(wb, {"S1": {"min": 1.0}}) == []
    assert ri._plan_random_writes(wb, {"S1": {}}) == []


def test_to_cell_value_notes():
    """写路径最后一道：脏值归一 + notes 留痕（C 域第⑤步，绝不静默）。"""
    notes: list = []
    v = ri._to_cell_value("switch01", 0.7, notes)
    assert v == 1, "0.7 归一为最近离散值 1"
    assert notes and "归一" in notes[0], "必须留痕"
    notes2: list = []
    assert ri._to_cell_value("ratio01", 0.5, notes2) == 0.5
    assert notes2 == [], "域内值零留痕"
    assert ri._to_cell_value("switch01", 0.7) == 1, "notes=None 时不收集也不炸"


def test_fmt_num():
    assert ri._fmt_num(0.5) == "0.5"
    assert ri._fmt_num(-30.0) == "-30"
    assert ri._fmt_num("abc") == "abc"


def test_param_normalize_anchors():
    """写路径归一的三个易错锚点（桌面黄金基准同源）。"""
    assert ri.param_normalize("sign", 0.0) == 1.0, "v>=0 记 +1（>= 而非 >，0.0 不得变 -1）"
    assert ri.param_normalize("switch01", 0.7) == 1, "最近离散值"
    assert ri.param_normalize("int", 2.5) == 3, "half-up（非 banker's rounding）"
    assert ri.param_normalize("ratio01", 5.0) == 1.0, "钳到上界"
    assert ri.param_normalize("unknown", 5.0) == 5.0, "未登记原样透传"


# ===========================================================================
# ④ 双写后端
# ===========================================================================

@pytest.fixture()
def fake_com(monkeypatch):
    """注入假 win32com.client；返回调度记录器。绝不 Dispatch 真实 WPS。"""
    win32com = types.ModuleType("win32com")
    client = types.ModuleType("win32com.client")

    class FakeRange:
        def __init__(self):
            self.Formula = None
            self.Value = None

    class FakeSheet:
        def __init__(self):
            self.ranges = {}
        def Range(self, addr):
            return self.ranges.setdefault(addr, FakeRange())

    class FakeWBCom:
        def __init__(self, app=None):
            self.sheets = {}
            self.saved = False
            self.closed = False
            self.close_args = None
            self._app = app          # Close 后扣减 Workbooks.Count（对齐真实 COM）
        def Worksheets(self, name):
            return self.sheets.setdefault(name, FakeSheet())
        def Save(self):
            self.saved = True
        def Close(self, SaveChanges=False):
            self.closed = True
            self.close_args = SaveChanges
            if self._app is not None and self._app.books.Count > 0:
                self._app.books.Count -= 1

    class FakeBooks:
        def __init__(self, app):
            self._app = app
            self.Count = 0
            self.opened = None
        def Open(self, path):
            self.opened = path
            self.Count = 1
            return self._app.wb_com

    class FakeApp:
        def __init__(self, name):
            self.name = name
            self.visible = None
            self.display_alerts = None
            self.screen_updating = None
            self.quit_called = False
            self.wb_com = FakeWBCom(self)
            self.books = FakeBooks(self)
        @property
        def Workbooks(self):
            return self.books
        def Quit(self):
            self.quit_called = True

    # preset：预置一个 app 让 DispatchEx 直接返回它。
    # ⚠ 不要靠 `monkeypatch.setitem(sys.modules, "win32com.client", ...)` 来换 DispatchEx ——
    #   生产码写的是 `import win32com.client` 后取**包属性** `win32com.client`，
    #   改 sys.modules 里的条目换不掉这个属性 ⇒ 代码仍用 dispatch 新建的 app，
    #   而断言却在预置的那个 app 上 ⇒ 用例恒真（2026-11-29 §463 实证：
    #   `remaining <= 0` → `>= 0` 注入后仍全绿，实测 remaining 恒 0）。
    state = {"apps": [], "fail_first": 0, "preset": None}

    def dispatch(prog):
        if state["preset"] is not None:
            state["apps"].append(state["preset"])
            return state["preset"]
        if state["fail_first"] > 0:
            state["fail_first"] -= 1
            raise RuntimeError(f"{prog} 未注册（fake）")
        app = FakeApp(prog)
        state["apps"].append(app)
        return app

    client.DispatchEx = dispatch
    win32com.client = client
    monkeypatch.setitem(sys.modules, "win32com", win32com)
    monkeypatch.setitem(sys.modules, "win32com.client", client)
    state["FakeApp"] = FakeApp
    return state


def _mk_xlsx(tmp_path, name="t.xlsx") -> str:
    """真 openpyxl 临时簿（com_random_write 建计划前会真实 load_workbook）。"""
    import openpyxl
    p = tmp_path / name
    openpyxl.Workbook().save(p)
    return str(p)


def test_com_write_locked_aborts(tmp_path, monkeypatch):
    """占用拦截：**要写盘时**文件被锁 → 必须抛 RuntimeError。

    【2026-10-17 1a · 本用例收窄】原用 `{}`（零参数）断言 com 后端也抛 ——
    那恰是 1a 要改掉的行为：零参数不写任何东西，却因文件开着而中止整次运行，
    会让 run_core 的 S1 复用路径在有每表参数时不可达（ADR-1 §1 问题 2）。
    现按新语义拆成三条互不重叠的断言：
      · 零参数 + 锁定 ⇒ **不抛**：test_zero_params_with_locked_file_returns_zero
      · 有参数 + 锁定 ⇒ **抛**：test_params_with_locked_file_still_raises
      · 本用例只保留 openpyxl 后端（"保存配置"路径，任何时候都要写盘）
    """
    p = tmp_path / "t.xlsx"
    p.write_bytes(b"x")
    monkeypatch.setattr(ri, "file_is_locked", lambda path: True)
    with pytest.raises(RuntimeError, match="占用"):
        ri._apply_random_values_openpyxl(str(p), {})


def test_com_write_empty_plan_no_com(tmp_path, monkeypatch, fake_com):
    """空计划 → (0,0)，且绝不触碰 COM（不发 Dispatch）。"""
    p = _mk_xlsx(tmp_path)
    monkeypatch.setattr(ri, "file_is_locked", lambda path: False)
    monkeypatch.setattr(ri, "_plan_random_writes", lambda wb, vals, notes=None: [])
    assert ri.com_random_write(str(p), {}) == (0, 0)
    assert fake_com["apps"] == [], "空计划不得启动 WPS 实例"


def test_com_write_full_path(tmp_path, monkeypatch, fake_com):
    """COM 写全链路：ProgID 回退 / 前缀剥离 / Save+Close(False) / Quit 条款。"""
    p = _mk_xlsx(tmp_path)
    monkeypatch.setattr(ri, "file_is_locked", lambda path: False)
    plan = [
        ("S1", "A1", "=_xlfn.LET(_xlpm.NoiseMin_mm,-2.5)", True),
        ("S1", "I2", 0.9, False),
        ("S2", "A1", "=RAND()*(6-1)+1", True),
    ]
    monkeypatch.setattr(ri, "_plan_random_writes", lambda wb, vals, notes=None: plan)
    fake_com["fail_first"] = 1                      # 首个 ProgID 失败 → 回退
    cs, cc = ri.com_random_write(str(p), {})
    assert (cs, cc) == (2, 3)
    assert len(fake_com["apps"]) == 1, "首个成功即用，不再继续尝试"
    app = fake_com["apps"][0]
    assert app.name != ri.PROG_IDS[0], "首个 ProgID 失败后必须回退下一候选"
    assert app.Visible is False and app.DisplayAlerts is False
    assert app.books.opened == str(p)
    s1 = app.wb_com.sheets["S1"]
    assert s1.ranges["A1"].Formula == "=LET(NoiseMin_mm,-2.5)", \
        "COM 侧必须剥离 _xlfn./_xlpm. 前缀（P2-11：不剥离会被 Formula 拒收）"
    assert s1.ranges["I2"].Value == 0.9, "非公式走 Value"
    s2 = app.wb_com.sheets["S2"]
    assert s2.ranges["A1"].Formula == "=RAND()*(6-1)+1"
    assert app.wb_com.saved is True, "写完必须 Save"
    assert app.wb_com.closed is True and app.wb_com.close_args is False, \
        "Close(SaveChanges=False)：已显式 Save"
    assert app.quit_called is True, "实例中无其它工作簿 → 退出"


def test_com_write_keeps_app_with_other_books(tmp_path, monkeypatch, fake_com):
    """数据安全条款：实例中还有其它工作簿时**不得** Quit（防误关用户文档）。"""
    p = _mk_xlsx(tmp_path)
    monkeypatch.setattr(ri, "file_is_locked", lambda path: False)
    plan = [("S1", "I2", 0.9, False)]
    monkeypatch.setattr(ri, "_plan_random_writes", lambda wb, vals, notes=None: plan)
    # 预置 app 走 fixture 的 preset 通道（不是改 sys.modules —— 那条路换不掉
    # `win32com.client` 包属性，代码会用另一个 app，断言随之恒真）
    app = fake_com["FakeApp"](ri.PROG_IDS[0])
    fake_com["preset"] = app
    orig_open = app.books.Open

    def open2(path):
        r = orig_open(path)
        app.books.Count = 2      # 模拟除本工具工作簿外还有 1 份用户文档
        return r
    app.books.Open = open2
    ri.com_random_write(str(p), {})
    # ⚠ 先证明"被断言的就是被代码用过的那个"：否则整条用例可能对着一个
    #   从未被 Dispatch 的 app 断言（那正是本用例 2026-11-29 之前的真实状态）。
    assert app.books.opened == str(p), "预置 app 未被代码使用 ⇒ 下面的断言无意义"
    assert app.books.Count == 1, "构造前提：Close 后仍余 1 份文档"
    assert app.quit_called is False, "实例中仍有工作簿时绝不 Quit"


def test_com_write_all_progids_fail(tmp_path, monkeypatch, fake_com):
    """全部 ProgID 失败 → 可读 RuntimeError（含尝试清单），绝不静默。"""
    p = _mk_xlsx(tmp_path)
    monkeypatch.setattr(ri, "file_is_locked", lambda path: False)
    monkeypatch.setattr(ri, "_plan_random_writes",
                        lambda wb, vals, notes=None: [("S1", "I2", 1.0, False)])
    fake_com["fail_first"] = len(ri.PROG_IDS) + 1
    with pytest.raises(RuntimeError, match="无法启动 WPS 表格"):
        ri.com_random_write(str(p), {})


def test_openpyxl_backend_write(tmp_path, monkeypatch):
    """openpyxl 回退后端：按计划写入 + 保全保存被调用（保全语义另有专套件锁定）。"""
    import openpyxl
    p = tmp_path / "t.xlsx"
    wb0 = openpyxl.Workbook()
    wb0.active["A1"] = "old"
    wb0.save(p)
    monkeypatch.setattr(ri, "file_is_locked", lambda path: False)
    plan = [("Sheet", "A1", "=RAND()*(6-1)+1", True),
            ("Sheet", "B2", 0.9, False)]
    monkeypatch.setattr(ri, "_plan_random_writes", lambda wb, vals, notes=None: plan)
    saved = {}
    monkeypatch.setattr(ri, "_save_xlsm_preserve_macro",
                        lambda wb, path: saved.setdefault("path", path))
    cs, cc = ri._apply_random_values_openpyxl(str(p), {})
    assert (cs, cc) == (1, 2)
    assert saved["path"] == str(p), "必须走保全保存，不得 wb.save()"


def test_apply_random_values_dispatch(tmp_path, monkeypatch):
    """_apply_random_values 按后端配置分发（openpyxl / com 两路）。"""
    p = tmp_path / "t.xlsx"
    p.write_bytes(b"x")
    calls = []
    monkeypatch.setattr(ri, "_apply_random_values_openpyxl",
                        lambda path, vals, notes=None: calls.append("openpyxl") or (1, 1))
    monkeypatch.setattr(ri, "com_random_write",
                        lambda path, vals, notes=None: calls.append("com") or (1, 1))
    monkeypatch.setattr(ri, "_RANDOM_WRITE_BACKEND", "openpyxl")
    ri._apply_random_values(str(p), {})
    monkeypatch.setattr(ri, "_RANDOM_WRITE_BACKEND", "com")
    ri._apply_random_values(str(p), {})
    assert calls == ["openpyxl", "com"], "按 _RANDOM_WRITE_BACKEND 分发"


# ---------------------------------------------------------------------------
# 1a · 占用检查后移（2026-10-17 全面审查修复轮）
#
# 风险背景：`com_random_write` 原实现**第一行**就 `file_is_locked` 并抛错，
# 于是「汇总表正开着 WPS」在本函数里等于**致命**；而 `run_core._open_session`
# 把同一状态当作**可复用**（"已在本实例打开则绝不再次 Open…直接复用"）。
# 两者都在 core/ 内、处置相反，编排层谁先执行谁说了算 —— 而桌面端恰在本函数
# **之前**无条件调用，于是 S1 复用路径在"有每表参数"时实际不可达
# （ADR-1 §1 问题 2 描述的就是这个矛盾）。
#
# 判别力：把 `file_is_locked` 检查移回函数开头 → 第 1 条变红（零参数也中止）；
#        删掉 FileNotFoundError 分支 → 第 3 条变红（"不存在"被说成"被占用"）。
# ---------------------------------------------------------------------------
def _make_rand_book(tmp_path, has_rand: bool = True):
    """造一个真实 xlsx（有/无 RAND 公式）。零参数路径不会走 COM，无需 fake_com。"""
    openpyxl = pytest.importorskip("openpyxl")
    p = tmp_path / "汇总表.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "S1"
    ws["A1"] = "=RAND()*10" if has_rand else 1
    wb.save(p)
    return p


def test_zero_params_with_locked_file_returns_zero(tmp_path, monkeypatch):
    """🔴 1a 核心：零参数 + 文件被占用 ⇒ 返回 (0,0)，**不中止整次运行**。

    零参数时本函数什么都不写，没有"被 WPS 覆盖"的风险；
    此时仍因文件开着而抛错，会连带把后面的宏运行整条掐掉。
    """
    p = _make_rand_book(tmp_path)
    monkeypatch.setattr(ri, "file_is_locked", lambda path: True)   # 模拟 WPS 正开着
    assert ri.com_random_write(str(p), {}) == (0, 0)


def test_params_with_locked_file_still_raises(tmp_path, monkeypatch):
    """反向：确实要写时，占用拦截**不能**被放松（防写入被 WPS 内存态回滚）。"""
    p = _make_rand_book(tmp_path)
    monkeypatch.setattr(ri, "file_is_locked", lambda path: True)
    # 打桩成"有东西要写"，把断言聚焦在"顺序"而不是 plan 构造细节上
    monkeypatch.setattr(ri, "_plan_random_writes",
                        lambda wb, values, notes=None: [("S1", 1, 1, 0.5)])
    with pytest.raises(RuntimeError, match="正被其它程序占用"):
        ri.com_random_write(str(p), {"S1": {"min": 1, "max": 5}})


def test_missing_file_reports_not_found_not_locked(tmp_path, monkeypatch):
    """错误归因：文件不存在 ≠ 被占用。否则用户会被告知去关一个没打开的文件。

    `file_is_locked` 用 `open(path,"r+b")` 探测，对不存在的文件同样抛 OSError
    ⇒ 返回 True。若本函数先查占用，就会把"路径写错/文件被删"说成"请先关闭文件"。

    ⚠ 断言的写法有坑（本轮实测踩到并已修）：文件名**不能**含"不存在"三字，
    否则 `match=` 会被回显路径里的字面内容命中，变成恒真断言 —— 判别力自检时
    "把 FileNotFoundError 分支改成永不触发的异常"仍然全绿，正是这么暴露的。
    """
    missing = tmp_path / "absent.xlsx"          # 名字刻意不含断言关键词
    monkeypatch.setattr(ri, "file_is_locked", lambda path: True)   # 旧语义下它也是 True
    with pytest.raises(RuntimeError, match="汇总表不存在"):
        ri.com_random_write(str(missing), {})


# ---------------------------------------------------------------------------
# ADR-1 决策① · 会话内写入（`write_in_session`）
#
# 决策原文：「运行路径随机参数注入迁入 COM 会话：在 run_core 打开/复用 wb 之后、
# 宏执行之前写入，删除 app_window._run_thread 对 _apply_random_values 的调用，
# 消除 file_is_locked 前置矛盾」。
#
# 下面两条只锁**本函数自己的契约**（写进传入的 wb / 不接管生命周期），
# 编排层是否真的迁过来由 `test_engine_writes_in_session` 一族与真机等价性闸门守。
#
# 判别力：① 在 write_in_session 里加 `wb.Save()` → 第 1 条红（生命周期越界）；
#        ② 把 _write_plan_into 的 `_xlfn.` 剥离去掉 → 第 1 条红（公式文本错误）。
# ---------------------------------------------------------------------------
class _FakeRange:
    """记录写入的单元格替身（.Formula / .Value 都落到 log）。"""

    def __init__(self, log, sheet, addr):
        object.__setattr__(self, "_log", log)
        object.__setattr__(self, "_key", (sheet, addr))

    def __setattr__(self, name, value):
        if name.startswith("_"):
            object.__setattr__(self, name, value)
        else:
            self._log.append((self._key[0], self._key[1], name, value))


class _FakeSheet:
    def __init__(self, log, name):
        self._log, self._name = log, name

    def Range(self, addr):                                  # noqa: N802 - COM 名
        return _FakeRange(self._log, self._name, addr)


class _FakeSessionWB:
    """**不**该被 Save/Close 的工作簿替身：调用即计数，供断言。"""

    def __init__(self):
        self.log: list[tuple] = []
        self.save_calls = 0
        self.close_calls = 0
        self.open_calls = 0

    def Worksheets(self, name):                             # noqa: N802
        return _FakeSheet(self.log, name)

    def Save(self):                                         # noqa: N802
        self.save_calls += 1

    def Close(self, *a, **k):                               # noqa: N802
        self.close_calls += 1


def test_write_in_session_writes_into_given_wb_only(tmp_path, monkeypatch):
    """写进**传入的** wb：公式剥离 _xlfn./_xlpm.、数值走 .Value。"""
    p = tmp_path / "t.xlsx"
    p.write_bytes(b"x")
    plan = [
        ("S1", "I2", "_xlfn.LET(_xlpm.a,1,a+1)", True),
        ("S1", "I3", "0.35", False),
    ]
    monkeypatch.setattr(ri, "_plan_random_writes_from_disk",
                        lambda path, values, notes=None: plan)
    wb = _FakeSessionWB()

    assert ri.write_in_session(wb, str(p), {"S1": {"min": 1, "max": 5}}) == (1, 2)

    assert wb.log == [
        ("S1", "I2", "Formula", "LET(a,1,a+1)"),
        ("S1", "I3", "Value", "0.35"),
    ], "公式必须剥离 _xlfn./_xlpm.（COM 拒收 OOXML 前缀）"


def test_write_in_session_never_saves_or_closes(tmp_path, monkeypatch):
    """🔴 生命周期契约：**不** Save / **不** Close（wb 归 run_core，宏执行时才写盘）。

    在会话内提前 Save 会把"用户在 WPS 里的未保存修改"一并落盘，
    也会让后续宏流程的运行前置条件失真 —— 这正是本函数与 com_random_write 的**唯一**差别。
    """
    p = tmp_path / "t.xlsx"
    p.write_bytes(b"x")
    monkeypatch.setattr(ri, "_plan_random_writes_from_disk",
                        lambda path, values, notes=None: [("S1", "I2", "1.0", False)])
    wb = _FakeSessionWB()

    ri.write_in_session(wb, str(p), {"S1": {"min": 1, "max": 5}})

    assert wb.save_calls == 0, "会话内写入不得自行 Save"
    assert wb.close_calls == 0, "会话内写入不得 Close 调用方的工作簿"


def test_write_in_session_empty_plan_touches_nothing(tmp_path, monkeypatch):
    """零参数 ⇒ (0,0) 且一次都不碰 wb（等价于"本表没有可写的随机参数"）。"""
    p = tmp_path / "t.xlsx"
    p.write_bytes(b"x")
    monkeypatch.setattr(ri, "_plan_random_writes_from_disk",
                        lambda path, values, notes=None: [])
    wb = _FakeSessionWB()

    assert ri.write_in_session(wb, str(p), {}) == (0, 0)
    assert wb.log == [] and wb.save_calls == 0 and wb.close_calls == 0


# ---------------------------------------------------------------------------
# P0 支点：**规范式 + 同值 ⇒ 必须零写入**（这一条钉住 `search→break` 语义）
#
# 为什么必须有它：P0 的根因是 `break` 判据写成"替换后文本变了才 break"。
# 在"值会变"或"公式非规范"的输入上，旧逻辑**恰好也正确**（P1 首次就改了文本），
# 所以现有 36 条用例**一条都钉不住它** —— 把 `if _pat.search(...)` 改回
# `if _nf != newf` 会全绿通过，而线上每次运行都在追加偏移项。
#
# 判别力（实测新旧相反）：
#   现行（命中即 break）  => {}                                    （不写入）
#   旧逻辑（!= 才 break）  => "=RAND()*(0.5--0.5)+-0.5+-0.5"        （多一项）
# ---------------------------------------------------------------------------
def test_canonical_zero_change_is_noop():
    """规范式 + 同值 ⇒ `_plan_inline_writes` 必须返回空计划（零写入）。"""
    got = _inline_plan(["=RAND()*(0.5--0.5)+-0.5"], -0.5, 0.5)
    assert got == {}, "零变更却产生了写入计划（会追加偏移项）：%s" % got


def test_canonical_zero_change_is_noop_at_default_scale():
    """同上，用真实默认量级（±10）再锁一次，避免只在"小数字"上成立。"""
    got = _inline_plan(["=RAND()*(10--10)+-10"], -10, 10)
    assert got == {}, "零变更却产生了写入计划：%s" % got


# ---------------------------------------------------------------------------
# B1/B2：识别层与读侧的两处边界（2026-10-17 审计修复的回归保护）
#
# 没有这三条时，B1/B2 的正确性只是"当前代码恰好如此"——把正则改回旧写法，
# 全量套件仍然全绿（实测：修复前 34,779 条真机公式上新旧判定差异为 0，
# 所以"跑真机模板对比"这种判据**也**抓不到它们）。
# ---------------------------------------------------------------------------
def test_b1_scientific_notation_is_recognized_as_inline(no_weather):
    r"""B1a：**无偏移**的科学计数式 `RAND()*(1e-05--1e-05)` 必须识别为 inline。

    为什么必须是"无偏移"形态：带偏移时旧正则的 `\+-?[0-9.]+` 恰好能在 `1` 处
    命中而误打误撞判定成功（我第一版用例就写成带偏移，变异后仍绿 ⇒ 用例本身没有
    判别力）。真正的失效场景是无偏移：旧 P2 的 `\s*-?[0-9.]+\s*\)` 要求数字后
    紧跟 `)`，而 `1e-05` 的 `e-05` 挡在中间 ⇒ 判不出 inline ⇒ **面板上这张表
    没有参数入口**（用户以为"这表不能设参数"）。
    """
    import monitor_tool.core.random_inject as _ri

    wb = FakeWb({
        "测点数据": FakeWs({"C2": "=RAND()*(1e-05--1e-05)"}, title="测点数据"),
    })
    spec, _anchor, _f = _ri._resolve_spec("测点数据", wb)
    assert spec is not None, "科学计数形态未被识别为可参数化表"
    assert spec["kind"] == "inline", "应判为 inline，实得 %r" % spec["kind"]


def test_recognized_inline_table_is_actually_writable(no_weather):
    """TM-25（结构性不变量）：kind=inline 的表必须**至少有一个可写格**——界面承诺兑现。

    与 `test_b1_scientific_notation_is_recognized_as_inline` 分开写是有意的：
    前者失败 = 识别正则退化；本用例失败 = **写侧能力跟不上识别**（检测放宽了、
    `_plan_inline_writes` 没跟上），两者根因完全不同，混在一条里红了不知道看哪。

    ⚠ 本断言与 `_fmt_num` 的输出格式耦合：格式化调整时这里会红而语义未必变，
      应**同步更新期望串**（与 `test_fmt_num` 一起看），不要为变绿放宽成 `assert plan`。
    后置不变量见 `test_canonical_zero_change_is_noop`（零变更不写入）
    与 `test_tm19_zero_change_rerun_keeps_noise_zone`（写后读回 zone 不变）。
    """
    import monitor_tool.core.random_inject as _ri

    formula = "=RAND()*(1e-05--1e-05)"
    wb = FakeWb({"测点数据": FakeWs({"C2": formula}, title="测点数据")})
    spec, _a, _f = _ri._resolve_spec("测点数据", wb)
    plan = _ri._plan_inline_writes("测点数据", spec, {"min": -1.0, "max": 1.0},
                                   [_Cell("C2", formula)])
    assert [p[2] for p in plan] == ["=RAND()*(1--1)+-1"], (
        "识别为 inline 但写计划未命中（面板承诺落空）：%r" % plan)


def test_b1_reference_formula_is_not_misjudged_as_inline(no_weather):
    """B1b：`RAND()*(A1-B1)+3`（分析区公式）不得被判成 inline（旧 `[^()]*` 会误判）。"""
    import monitor_tool.core.random_inject as _ri

    wb = FakeWb({
        "测点数据": FakeWs({"C2": "=RAND()*(A1-B1)+3"}, title="测点数据"),
    })
    spec, _anchor, _f = _ri._resolve_spec("测点数据", wb)
    assert spec is None or spec["kind"] != "inline", (
        "含单元格引用的分析区公式被误判为 inline（覆盖它会算错别人的结果）")


def test_b2_double_sign_offset_does_not_crash():
    """B2：`--0.5` 这类手改形态必须能读出，而不是抛 ValueError（读侧崩 ⇒ 面板打不开）。

    旧实现 `float(t.replace("+-","-").replace("++","+"))` 对 `--0.5` 抛
    `ValueError: could not convert string to float: '--0.5'`。
    `RAND()*(1--1)--0.5` = `RAND()*2 + 0.5` ⇒ 区间 [0.5, 2.5]。
    """
    import monitor_tool.core.random_inject as _ri

    wb = FakeWb({
        "测点数据": FakeWs({"C2": "=RAND()*(1--1)--0.5"}, title="测点数据"),
    })
    rv = _ri._read_random_values(wb)          # 旧实现此处抛 ValueError
    got = rv["测点数据"]
    assert abs(got["min"] - 0.5) < 1e-9 and abs(got["max"] - 2.5) < 1e-9, (
        "double-sign 偏移解析错误：%r" % got)


# ---------------------------------------------------------------------------
# inline 公式规范化：**连续偏移项必须整体吃掉**（2026-10-17 真机数据正确性实验发现）
#
# 缺陷形态：原正则只吃一个偏移项，模板里若是 `RAND()*(a-b)+c+c` 双份偏移，
# 替换后残留第二个 `+c` ⇒ 噪声区间整体平移。实测证据（真机跑真实业务模板）：
#   设 min/max = ±0.5，写入后公式为 `RAND()*(0.5--0.5)+-0.5+-1.3`
#   = RAND()*1.0 - 1.8 ⇒ 实际区间 **[-1.8, -0.8]**（全是负偏移，数据系统性偏低）。
#
# 判别力：把正则退回 `\+-?[0-9.]+`（只吃一个）→ 第 2、3 条红。
# ---------------------------------------------------------------------------
class _Cell:
    def __init__(self, coord, value):
        self.coordinate, self.value = coord, value


def _inline_plan(formulas: list[str], minv: float, maxv: float) -> dict[str, str]:
    spec = {"kind": "inline",
            "params": [("min", "扰动下限", -10, "float"), ("max", "扰动上限", 10, "float")]}
    targets = [_Cell("X%d" % i, f) for i, f in enumerate(formulas)]
    plan = ri._plan_inline_writes("S", spec, {"min": minv, "max": maxv}, targets)
    return {addr: text for _s, addr, text, _f in plan}


def test_inline_normalize_single_offset():
    got = _inline_plan(["=RAND()*(1.3--1.3)+-1.3"], -0.5, 0.5)
    assert got == {"X0": "=RAND()*(0.5--0.5)+-0.5"}


def test_inline_normalize_eats_all_extra_offsets():
    """🔴 双份 / 三份偏移：整体替换，**不得残留**任何一个旧常量。"""
    got = _inline_plan(
        ["=RAND()*(1.3--1.3)+-1.3+-1.3", "=RAND()*(1.3--1.3)+-1.3+-1.3+0.7"], -0.5, 0.5)
    assert got["X0"] == "=RAND()*(0.5--0.5)+-0.5", "双份偏移必须整体规范化"
    assert got["X1"] == "=RAND()*(0.5--0.5)+-0.5", "三份偏移必须整体规范化"
    for text in got.values():
        assert "-1.3" not in text, "旧常量残留会整体平移噪声区间"


def test_inline_normalize_adds_offset_when_absent():
    got = _inline_plan(["=RAND()*(1.3--1.3)"], 0, 10)
    assert got == {"X0": "=RAND()*(10-0)+0"}


def test_inline_leaves_reference_formulas_alone():
    """含单元格引用的分析区公式**不得**被改写（覆盖它会算错别人的结果）。"""
    got = _inline_plan(["=RAND()*(A1-B1)+C1"], -0.5, 0.5)
    assert got == {}, "带引用的公式不属于内联参数，必须原样保留"


# ===========================================================================
# ④ 参数写回跟随每表开关（2026-11-16 产品拍板）
#
# 原缺陷：`_plan_random_writes` 遍历全部探测到的表 ⇒ 用户在运行页关掉一张表，
# 它的随机参数照样被改写（"关了还被改"）。判据四要素：
#   ① 关掉的表 ⇒ 一格都不写（用两张同构表，只关一张，逐格看来源）；
#   ② 开着的表照写（防"全关"式假实现）；
#   ③ 未登记的表按 on（与 run_session._readback_target_names 的 get(n, True) 同口径）；
#   ④ 不传 sheet_values ⇒ 两张表全写（保存配置链逐字不变）。
# ===========================================================================

def test_switch_off_skips_that_sheet_only(no_weather):
    """关掉 S1 ⇒ 只写 S2；开着的表必须照写，不能整体停摆。"""
    wb = FakeWb({
        "S1": FakeWs({"A1": LET_FORMULA}, title="S1"),
        "S2": FakeWs({"A1": LET_FORMULA}, title="S2"),
    })
    vals = {
        "S1": {"NoiseMin": -2.5, "NoiseMax": 0.8},
        "S2": {"NoiseMin": -3.5, "NoiseMax": 1.8},
    }
    all_plan = ri._plan_random_writes(wb, vals)
    assert {p[0] for p in all_plan} == {"S1", "S2"}, "基线：不传开关时两表都写"

    off = ri._plan_random_writes(wb, vals, sheet_values={"S1": False, "S2": True})
    assert off and {p[0] for p in off} == {"S2"}, (
        "关掉的表仍被写 / 开着的表没写（实得 %r）" % ({p[0] for p in off},))
    assert all("-2.5" not in str(p[2]) for p in off), "S1 的参数值不得出现在写计划里"


def test_unmanaged_sheet_defaults_on(no_weather):
    """未登记进 sheet_values 的表按 **on** —— 老配置/新模板不得整体静默停写。"""
    wb = FakeWb({
        "S1": FakeWs({"A1": LET_FORMULA}, title="S1"),
        "S2": FakeWs({"A1": LET_FORMULA}, title="S2"),
    })
    vals = {
        "S1": {"NoiseMin": -2.5, "NoiseMax": 0.8},
        "S2": {"NoiseMin": -3.5, "NoiseMax": 1.8},
    }
    # S1 显式关、S2 没登记 ⇒ S2 必须照写
    got = ri._plan_random_writes(wb, vals, sheet_values={"S1": False})
    assert got and {p[0] for p in got} == {"S2"}, (
        "未登记的表被当成关 ⇒ 新模板会整体静默停写（实得 %r）" % ({p[0] for p in got},))


def test_all_off_produces_empty_plan(no_weather):
    """全关 ⇒ 空计划，与「无随机参数」同形（上游据此早退，不写盘）。"""
    wb = FakeWb({"S1": FakeWs({"A1": LET_FORMULA}, title="S1")})
    vals = {"S1": {"NoiseMin": -2.5, "NoiseMax": 0.8}}
    assert ri._plan_random_writes(wb, vals) != [], "先证非空，否则下面那条恒真"
    assert ri._plan_random_writes(wb, vals, sheet_values={"S1": False}) == []


def test_write_in_session_honors_switch(monkeypatch, no_weather):
    """会话内写入（运行链真正落笔的那一步）也必须遵守开关，不能只在建计划时过滤。"""
    wb = FakeWb({
        "S1": FakeWs({"A1": LET_FORMULA}, title="S1"),
        "S2": FakeWs({"A1": LET_FORMULA}, title="S2"),
    })
    vals = {
        "S1": {"NoiseMin": -2.5, "NoiseMax": 0.8},
        "S2": {"NoiseMin": -3.5, "NoiseMax": 1.8},
    }
    written: list[tuple] = []
    monkeypatch.setattr(ri, "_write_plan_into", lambda _wb, plan: written.extend(plan))
    # 用内存 FakeWb 代替磁盘读，且**忠实透传** sheet_values —— 否则这条用例
    # 会把「建计划时过滤」与「写入时遵守」两条路径混为一谈（自抄族）。
    monkeypatch.setattr(ri, "_plan_random_writes_from_disk",
                        lambda path, values, notes=None, sheet_values=None:
                        ri._plan_random_writes(wb, values, notes, sheet_values)
                        if sheet_values is not None
                        else ri._plan_random_writes(wb, values, notes))

    # 不传：两表都写（既有调用方逐字不变）
    ri.write_in_session(wb, "dummy.xlsx", vals)
    assert {p[0] for p in written} == {"S1", "S2"}

    written.clear()
    cs, cc = ri.write_in_session(wb, "dummy.xlsx", vals,
                                 sheet_values={"S1": False, "S2": True})
    assert {p[0] for p in written} == {"S2"}
    assert cs == 1 and cc == len(written), "返回的表数/格数必须取过滤后的计划"
    assert "-2.5" not in str(written), "关掉的表连值都不该进入写入路径"


if __name__ == "__main__":
    # 脚本通道入口（2026-10-18 P0 batch-1）：本文件被 run_all_tests 以
    # `py -3 tests/<f>.py` 调用。此前无本入口 ⇒ 只定义函数即退出 0、零输出，
    # 总入口把 `rc=0` 读成 PASS（21/78 空跑）。改走 pytest.main 后，
    # 「零收集」由 pytest 自己返回 5 ⇒ 结构上不再可能空转。
    import os as _os
    import sys as _sys

    import pytest as _pytest
    _sys.exit(_pytest.main([_os.path.abspath(__file__), "-q"]))


# ===========================================================================
# §405：值域/归一/文案/格式化/写计划/回读核对的边界
#   （算子级变异首跑 125/206 ⇒ 80 存活，本批针对其中**数据正确性**那几族）
# ===========================================================================
def test_domain_phrase_every_branch():
    """域描述文案的四种形态：离散 / 闭区间 / 无界 / 单边（为将来登记的域预留）。

    缺陷背景（§405 存活体 cmp-023 / cmp-024 / cmp-031 / cmp-032 / bool-012）：
      · ``if discrete is not None:`` 写成 ``is`` ⇒ 离散型（switch01）落到区间分支，
        文案从「仅可为 0 或 1」变成「需在 0~1 之间」—— 用户按提示填 0.5 进去照样被拒，
        这是"同一件事两种说法"里最伤的一种；
      · ``if len(items) == 1:`` 写成 ``!=`` ⇒ 两个离散值时只返回第一个（"0"），
        文案变成「仅可为 0」（把选项砍掉一个）；
      · 闭区间那支 ``lo/hi is not None`` 写反 ⇒ 返回空串 ⇒ 文案变成「需在  之间」；
      · ``and`` 写成 ``or`` ⇒ 无界类型（float/sign）也走区间分支、且对 ``None`` 取 float
        ⇒ **TypeError** 从文案生成处抛出（本该是一条可读的错误提示）。
    """
    dom = ri.RANDOM_PARAM_DOMAIN
    assert ri._domain_phrase("float", dom["float"]) == "", "无界类型不给区间提示"
    assert ri._domain_phrase("sign", dom["sign"]) == ""
    assert ri._domain_phrase("ratio01", dom["ratio01"]) == "0~1"
    assert ri._domain_phrase("int", dom["int"]) == "1~3"
    assert ri._domain_phrase("switch01", dom["switch01"]) == "0 或 1", (
        "离散型必须写成「0 或 1」，不许退化成区间")
    # 单边域：当前 schema 没有，但形态发生器必须支持（将来登记单边域时文案要正确）
    assert ri._domain_phrase("x", {"lo": None, "hi": 5.0, "discrete": None}) == "不大于 5"
    assert ri._domain_phrase("x", {"lo": 1.0, "hi": None, "discrete": None}) == "不小于 1"
    assert ri._domain_phrase("x", {"discrete": (2,)}) == "2", "单元素离散集只写该值"


def test_param_normalize_keeps_in_range_values_untouched():
    """域内值归一后**必须还是它自己**（钳位只对越界值生效）。

    缺陷背景（§405 存活体 bool-006 / bool-008 / cmp-019 / cmp-022）：
      · int 分支的 ``if hi is not None and n > hi:`` / float 分支的
        ``if hi is not None and f > hi:`` 里 ``and`` 写成 ``or`` ⇒ **任何**值都被钳到上界
        （int 2 → 3、ratio01 0.5 → 1.0）⇒ 用户设的 0.5 噪声占比被静默放大一倍；
      · ``if lo is not None and f < lo:`` 里 ``is not`` 写成 ``is`` ⇒ 条件里拿
        ``float < None`` ⇒ **TypeError**（归一在写路径上，异常会让整轮参数注入中断）。
    """
    assert ri.param_normalize("int", 2) == 2.0, "域内整数不许被钳"
    assert ri.param_normalize("int", 1) == 1.0
    assert ri.param_normalize("ratio01", 0.5) == 0.5, "域内比例不许被钳到 1"
    assert ri.param_normalize("ratio01", 0.0) == 0.0
    assert ri.param_normalize("ratio01", 5.0) == 1.0, "越界才钳"
    assert ri.param_normalize("int", 99) == 3.0, "越界才钳（int 上界 3）"
    assert ri.param_normalize("int", -5) == 1.0, "越界才钳（int 下界 1）"


def test_param_in_domain_accepts_inclusive_bounds():
    """值域两端**含端点**：0.0 与 1.0 都是 ratio01 的合法值。

    缺陷背景（§405 存活体 cmp-006 / cmp-008）：``f < lo`` 写成 ``f <= lo``、
    ``f > hi`` 写成 ``f >= hi`` ⇒ **端点被拒** ⇒ 用户把噪声占比设成 1（全幅）
    或把限差设成域下限时，界面报"需在 0~1 之间"而数值明明在范围里 ——
    这是最容易被当成"界面坏了"的一类假红。
    """
    assert ri.param_in_domain("ratio01", 0.0) is True, "下端点合法"
    assert ri.param_in_domain("ratio01", 1.0) is True, "上端点合法"
    assert ri.param_in_domain("int", 1) is True and ri.param_in_domain("int", 3) is True
    assert ri.param_in_domain("ratio01", -1e-9) is False
    assert ri.param_in_domain("ratio01", 1 + 1e-9) is False


def test_param_in_domain_keeps_integer_check():
    """写路径必须校验整数性：``int`` 域的 1.5 是**非法**值（读路径才放行）。

    缺陷背景（§405 存活体 not-001）：``if check_integer and dom.get("integer") and
    not float(f).is_integer():`` 删掉 ``not`` ⇒ 条件变成"是整数时判非法"
    ⇒ 1.5 **通过**、2 被拒（写路径与读路径的口径彻底反过来：
    非法值写进参数区，合法值写不进去）。
    """
    assert ri.param_in_domain("int", 1.5) is False, "写路径：1.5 不是 int 域成员"
    assert ri.param_in_domain("int", 2) is True, "写路径：整数合法（防「一律 False」的恒真）"


def test_coerce_input_messages_and_branches():
    """入口拒绝：分支不许互换、文案不许串（"错误文案也是契约"）。

    缺陷背景（§405 存活体 cmp-033 / cmp-034 / cmp-035 / cmp-036 / cmp-037 / not-004）：
      · ``if ptype == "int":`` 写成 ``!=`` ⇒ int 走通用路径：True 不再被点名拒绝
        （文案从"需为整数"变成"需为数字"），非整数 2.7 也不再按桌面口径截断为 2；
      · ``if ptype == "sign":`` 写成 ``!=`` ⇒ sign **不再归一**，-2 原样返回
        ⇒ 宏按 -2 当"方向系数"算出 2 倍位移；
      · ``if dom.get("discrete") is not None:`` 写成 ``is`` ⇒ switch01 的报错文案
        从"仅可为 0 或 1"退化成"需在 0~1 之间"；
      · ``if f is None:`` 写成 ``is not`` ⇒ NaN/文本走"域检查"，文案变"需在 0~1 之间";
      · ``if dom is None:`` 写成 ``is not`` ⇒ **已登记**的类型反被当成未登记（全部放行，
        越界值直接进模板）；未登记的反而被拦；
      · ``if not param_in_domain(ptype, f):`` 删掉 ``not`` ⇒ 域**内**的值反被拒绝。
    """
    assert ri.coerce_param_input("int", True) == (None, "需为整数（当前：True）") or \
        "需为整数" in ri.coerce_param_input("int", True)[1], "bool 必须按整数分支拒绝"
    assert ri.coerce_param_input("int", 2.7)[0] == 2, "桌面口径：先截断再判范围"
    assert ri.coerce_param_input("ratio01", 0.5) == (0.5, None), "域内值必须放行"
    assert "仅可为" in ri.coerce_param_input("switch01", 0.7)[1], (
        "离散型的文案必须是「仅可为 0 或 1」")
    assert "需为数字" in ri.coerce_param_input("ratio01", float("nan"))[1], (
        "非有限值必须走「需为数字」那支")
    assert ri.coerce_param_input("sign", -2) == (-1.0, None), "sign 必须归一为 ±1"
    assert ri.coerce_param_input("ratio01", 5)[0] is None, "越界必须拒绝"
    assert ri.coerce_param_input("未登记类型", 5) == (5, None), "未登记类型原样透传"


def test_coerce_for_write_normalizes_and_keeps_note_text():
    """写路径归一：域内 sign 也要归一；越界留痕必须写出**真实域**（不是"无限制"）。

    缺陷背景（§405 存活体 not-005 / bool-015）：
      · ``if not needs_normalize and param_in_domain(...)`` 删掉 ``not`` ⇒ sign 提前返回
        原值（-3 而不是 -1）⇒ 符号类参数写进模板后宏算出 3 倍位移，且**没有任何留痕**
        （因为它"看起来域内合法"）；
      · ``_domain_phrase(ptype, dom) or "无限制"`` 写成 ``and`` ⇒ 域描述非空时反被换成
        "无限制" ⇒ 留痕变成「不在 ratio01 的合法域（无限制）」，自相矛盾且丢了关键信息。
    """
    assert ri.coerce_param_for_write("sign", -3) == (
        -1.0, "值 -3 已按 sign 语义归一为 -1（正数记 +1、负数记 -1）"), (
        "sign 必须无条件归一（`not` 被删会让它原样透传）")
    v, note = ri.coerce_param_for_write("ratio01", 5.0)
    assert v == 1.0 and note and "0~1" in note, (
        "越界留痕必须写出真实域 0~1；实际=%r" % (note,))
    assert ri.coerce_param_for_write("ratio01", 0.5) == (0.5, None), "域内值零留痕"


def test_param_block_column_requires_rows_2_to_16():
    """参数区的**必备位是 I2:I16**（I16 空 ⇒ 不是参数区；I17/I18 允许缺省）。

    缺陷背景（§405 存活体 cmp-043）：``if r <= 16: return False`` 的 ``<=`` 写成 ``<``
    ⇒ **I16 缺档不再拦**，只要 I2:I15 有数就判"参数区" ⇒ 那些 I16 为空的分析表
    被误判 ⇒ 参数值写进观测数据列（P0-1 那类数据损坏的入口条件被重新打开）。
    """
    assert ri._is_param_block_column(FakeWs(dict(BLOCK_SANE))) is True
    no_i16 = dict(BLOCK_SANE)
    no_i16.pop("I16")
    assert ri._is_param_block_column(FakeWs(no_i16)) is False, (
        "I16 缺档 ⇒ 非参数区（必备位是 I2:I16）")
    with_ext = dict(BLOCK_SANE)          # I17/I18 缺省 ⇒ 仍参数区（老模板）
    assert ri._is_param_block_column(FakeWs(with_ext)) is True


def test_fmt_num_never_expands_short_decimals():
    """``_fmt_num`` 只在**真含指数**时展开；普通小数必须原样（0.1 不许变成 20 位）。

    缺陷背景（§405 存活体 cmp-097）：``if "e" in s or "E" in s:`` 写成 ``not in``
    ⇒ 判据反过来：**不含**指数的数也被 `.20f` 展开 ⇒ 0.1 写成
    ``0.10000000000000000555``（浮点噪声进模板公式，读回按数值比会"对得上"，
    但用户在 WPS 里看到一串没意义的尾数，且公式长度暴涨）。
    """
    assert ri._fmt_num(0.1) == "0.1", "短小数不许被展开成 20 位"
    assert ri._fmt_num(1.5) == "1.5"
    assert ri._fmt_num(-1.6) == "-1.6"
    assert ri._fmt_num(1e-07) == "0.0000001", "真含指数才展开成定点"
    assert "e" not in ri._fmt_num(1e-07).lower()


def test_plan_block_writes_only_requested_tokens():
    """block 写计划只含**本次给了值**的 token（不多写、也不漏写）。

    缺陷背景（§405 存活体 cmp-112）：``if token in vals:`` 写成 ``not in`` ⇒
    计划里收的是**未给值**的那批 token，且随即 ``vals[token]`` ⇒ **KeyError**
    （整轮参数注入在生成计划这一步就崩，用户看到的是"运行失败"而不是"这几个参数没写"）。
    """
    spec = {"kind": "block", "params": ri._KIND_PARAMS["block"], "unit": ""}
    tokens = [p[0] for p in spec["params"]]
    assert len(tokens) >= 2, "夹具前提：block 至少两个参数（否则下面的断言恒真）"
    plan = ri._plan_block_writes("S", spec, {tokens[0]: 0.5}, None)
    assert [p[1] for p in plan] == [tokens[0]], (
        "只写给了值的那一个；实际=%r" % ([p[1] for p in plan],))
    assert plan[0][3] is False, "block 写数值（is_formula=False）"


def test_cell_same_equivalences_and_formula_prefix():
    """回读核对：``_cell_same`` 的四种等价形态（含 OOXML 前缀与 1e-9 容差）。

    缺陷背景（§405 存活体 cmp-124 / cmp-125 / cmp-126 / cmp-127 / bool-051）：
      · ``if disk is None and mem in (None, "")`` 里 ``and``→``or`` 或 ``in``→``not in``
        ⇒ 单侧为空时被判"不一致"（整批格都进"不一致"清单 ⇒ 拒绝写入，功能全废）；
        或反过来"两侧都有值"时被判一致（**用户改过的参数被静默覆盖**）；
      · ``if d == m:`` 写成 ``!=`` ⇒ 相等判不等（同上，全废）；
      · ``<= 1e-9`` 写成 ``<`` ⇒ 只差 1e-9 的两值判不一致（浮点缓存往返的常见形态）；
      · 前缀归一（``_xlfn.`` / ``_xlpm.``）是被刻意剥掉的：WPS 与 openpyxl 对同一公式的
        存法不同，不剥就会把"同一个公式"判成不一致。
    """
    assert ri._cell_same(None, None) is True
    assert ri._cell_same(None, "") is True, "空格与缺省等价"
    assert ri._cell_same(0.5, 0.5) is True
    assert ri._cell_same(0.5, 0.5 + 1e-9) is True, "容差端点算相同"
    assert ri._cell_same(0.5, 0.6) is False
    assert ri._cell_same("=_xlpm.NoiseMin_mm,1", "=NoiseMin_mm,1") is True, (
        "OOXML 前缀必须剥掉后再比（否则同一公式判不一致）")
    assert ri._cell_same(None, 5) is False, "单侧有值 ⇒ 不一致（防「两侧都有值判一致」的反向）"
    assert ri._cell_same(5, None) is False


def test_scan_sheet_random_cap_is_silent_for_small_sheets(capsys):
    """4000 行封顶的告警**只在上限真被截断时**出现（小表不许刷假告警）。

    缺陷背景（§405 存活体 cmp-048）：``if cap < mr:`` 的 ``<`` 写成 ``<=``
    ⇒ ``cap == mr``（**没被截断**）时也打印「随机参数扫描在 4000 行封顶」——
    每一张正常表都会刷一条，用户按提示去"人工确认"却什么也查不到，
    久而久之这类告警整体被无视（真截断时的那条也就失效了）。
    """
    ws = FakeWs({"A1": "=RAND()*1"}, max_row=5)
    ri._scan_sheet_random(ws)
    out = capsys.readouterr().out
    assert "封顶" not in out, "小表（未被截断）不许刷封顶告警；实际=%r" % (out,)

    big = FakeWs({"A1": "=RAND()*1"}, max_row=4001)
    ri._scan_sheet_random(big)
    out2 = capsys.readouterr().out
    assert "封顶" in out2, "真被截断时必须留痕（否则超长表的漏识别无人知道）"


def test_infer_family_desc_geometry_shapes():
    """版面描述按**实际几何**判定（双块 / B 列点号 / 重复点号 / A 列点号四态）。

    缺陷背景（§405 存活体 cmp-061 / cmp-062 / cmp-064 / cmp-065 / bool-024 /
    bool-027 / bool-028 / bool-029 / bool-030 / not-011 / not-012）：
      · ``"方向" in v`` 写成 ``not in`` ⇒ 双块表被认成单块（北/东两段数据被当成一段）；
      · ``ws.max_row or 0`` 写成 ``and`` ⇒ 末行恒 0 ⇒ 所有几何扫描都空转 ⇒ 一律退化成
        「点号在 B 列」；
      · ``(r, point_id_col) in merged`` 写成 ``not in`` ⇒ **没有合并单元格**的表被判
        「合并点号」⇒ 描述成"多行"（用户按此去查合并，白费功夫）；
      · ``point_id_col == 2 and not dup`` 的 ``==``/``and``/``not`` 任一写反 ⇒
        「点号在B列」与「点号在A列」两态互换（这两态对应不同的宏版面判定）；
      · 重复点号那支：``v is None`` 写成 ``is not``、``not v.strip()`` 的 ``not`` 被删、
        ``or`` 与 ``and`` 互换 ⇒ **重复点号检测失效**（真重复时判不重复，或把空行当成
        重复点号）⇒ 多行（合并或重复点号）那类表被描述成单块。
    """
    # ① 双块：A 列出现「方向」标签
    twin = FakeWs({"A1": "点号", "A2": "方向", "B2": "P1", "B3": "P2"}, max_row=5)
    assert ri._infer_family_desc("X", twin) == "双块·北/东方向分块"

    # ② 点号在 A 列、无重复、无合并
    single_a = FakeWs({"A1": "点号", "A2": "P1", "A3": "P2"}, max_row=5)
    assert ri._infer_family_desc("X", single_a) == "单块·点号在A列"

    # ③ 点号在 B 列（A 列无字符串点号）
    single_b = FakeWs({"B1": "点号", "B2": "P1", "B3": "P2"}, max_row=5)
    assert ri._infer_family_desc("X", single_b) == "单块·点号在B列"

    # ④ 重复点号 ⇒ 多行形态
    dup = FakeWs({"A1": "点号", "A2": "P1", "A3": "P1"}, max_row=5)
    assert ri._infer_family_desc("X", dup) == "点号+深度/编号多行（合并或重复点号）"

    # ⑤ 空点号行**不算**重复（空行是常见形态，别把它当成"重复点号"）
    blanks = FakeWs({"A1": "点号", "A2": None, "A3": None, "A4": "P1"}, max_row=5)
    assert ri._infer_family_desc("X", blanks) == "单块·点号在A列", (
        "空点号行不许被判成重复点号；实际=%r" % (ri._infer_family_desc("X", blanks),))


def test_template_dimensions_block_reads_i2_i3_and_i17(monkeypatch):
    """block 表的两维度：``now`` 看 H 列公式是否引用 `$I$2/$I$3`，``cum`` 看 `$I$17`。

    缺陷背景（§405 存活体 cmp-090 / cmp-091 / bool-040）：
      · 两处 ``in`` 写成 ``not in`` ⇒ 引用着 `$I$2` 的表被判「不支持本次维度」
        ⇒ 面板上那个字段**改了不生效**（正是本轮审计反复出现的形态）；
      · ``or`` 写成 ``and`` ⇒ 必须**同时**引用 `$I$2` 与 `$I$3` 才算支持
        （参数区只填其一就判不支持）。
    """
    ws = FakeWs({"H2": "=J2*$I$2"}, max_row=5)
    wb = FakeWb({"S1": ws})
    monkeypatch.setattr(ri, "_resolve_spec", lambda *a, **k: (
        {"kind": "block", "params": ri._KIND_PARAMS["block"], "unit": ""}, "x", None))
    dims = ri.template_dimensions(wb)
    assert dims["S1"] == {"now": True, "cum": False}, (
        "H 列引用 $I$2 ⇒ 支持本次维度；实际=%r" % (dims["S1"],))

    # $I$3 也属于「本次区间」（宏的两格限差 I2/I3）
    dims3 = ri.template_dimensions(FakeWb({"S1": FakeWs({"H2": "=J2*$I$3"}, max_row=5)}))
    assert dims3["S1"]["now"] is True, "引用 $I$3 同样算本次维度；实际=%r" % (dims3["S1"],)
    # $I$17 = 累计限差；只读 H 列**第一个**字符串公式（与实现同口径）
    dims4 = ri.template_dimensions(FakeWb({"S1": FakeWs({"H2": "=J2*$I$17"}, max_row=5)}))
    assert dims4["S1"] == {"now": False, "cum": True}, (
        "只引用 $I$17 ⇒ 仅支持累计维度；实际=%r" % (dims4["S1"],))


def test_spec_values_sane_accepts_missing_spec():
    """``spec`` 为空（不是 block）时**恒放行** —— 不许对它取 ``.get`` 崩掉。

    缺陷背景（§405 存活体 bool-017）：``if not spec or spec.get("kind") != "block":``
    的 ``or`` 写成 ``and`` ⇒ ``spec=None`` 时表达式两边都要算 ⇒ ``None.get``
    **AttributeError** ⇒ 降级闸门本身炸掉（该表既没被拒绝也没被识别，整轮中断）。
    """
    assert ri._spec_values_sane(None, FakeWs({})) is True
    assert ri._spec_values_sane({}, FakeWs({})) is True


def test_mismatched_cells_reports_drift_missing_sheet_and_limit(tmp_path):
    """会话内写入前的逐格核对：漂移格/缺表都要报，且 ``limit`` 必须真的截断。

    缺陷背景（§405 存活体 cmp-128 / cmp-129 / not-020）：
      · ``if sheet not in book.sheetnames:`` 写成 ``in`` ⇒ **磁盘上没有**的表被当成有
        （随后 ``book[sheet]`` KeyError 崩掉，或反过来把存在的表报成"无此表"）；
      · ``if len(bad) >= limit:`` 写成 ``>`` ⇒ 列表会长到 ``limit + 1`` 条
        （调用方按"最多 8 条"排版的提示多出一行）；
      · ``if not _cell_same(...):`` 删掉 ``not`` ⇒ 报的恰是**一致**的那些格
        ⇒ 用户被要求"先保存"而磁盘与内存本来就一样（假红），真漂移反而不报。
    """
    import openpyxl

    path = tmp_path / "汇总表.xlsx"
    book = openpyxl.Workbook()
    ws = book.active
    ws.title = "垂直位移"
    ws["I2"] = 0.5
    ws["I3"] = -1.5
    book.create_sheet("支撑轴力")
    book.save(path)

    class _Range:
        def __init__(self, v):
            self.Formula = v

    class _Sheets:
        def __init__(self, mapping):
            self._m = mapping

        def __call__(self, name):
            return types.SimpleNamespace(Range=lambda addr: _Range(self._m.get((name, addr))))

    class _Wb:
        def __init__(self, mapping):
            self.Worksheets = _Sheets(mapping)

    # ① 完全一致 ⇒ 零处不一致
    same = _Wb({("垂直位移", "I2"): "0.5", ("垂直位移", "I3"): "-1.5"})
    plan_same = [("垂直位移", "I2", "0.5", False), ("垂直位移", "I3", "-1.5", False)]
    assert ri.mismatched_cells(same, str(path), plan_same) == [], (
        "磁盘与内存一致时不许报差异（`not` 被删会在这里报出两条假红）")

    # ② 漂移 ⇒ 点名那一格；磁盘上缺表也点名
    drift = _Wb({("垂直位移", "I2"): "0.7", ("垂直位移", "I3"): "-1.5"})
    bad = ri.mismatched_cells(drift, str(path), plan_same)
    assert bad == ["垂直位移!I2"], "只报真正漂移的那一格；实际=%r" % (bad,)

    ghost = [("不存在的表", "A1", "x", False)]
    bad2 = ri.mismatched_cells(same, str(path), ghost)
    assert len(bad2) == 1 and "磁盘上无此表" in bad2[0], bad2

    # ③ limit 必须真正截断（不是 limit+1）
    many = [("垂直位移", "I2", "0.5", False)] * 5
    drift_all = _Wb({("垂直位移", "I2"): "9.9"})
    assert len(ri.mismatched_cells(drift_all, str(path), many, limit=2)) == 2, (
        "limit=2 时最多两条（`>=`→`>` 会给出三条）")


def test_cell_same_tolerance_endpoint_counts_as_same():
    """容差端点：差值**恰好** 1e-9 时算相同（写回/读回往返的常见落点）。

    缺陷背景（§405 存活体 cmp-127）：``abs(float(d) - float(m)) <= 1e-9`` 写成 ``<``
    ⇒ 端点判不一致 ⇒ 一次"值没变"的写入被当成漂移 ⇒ 整批拒绝写入（假红），
    而用户被告知"请先保存"却找不到任何需要保存的改动。
    """
    assert ri._cell_same(0, 1e-9) is True, "差值恰为容差时算相同"
    assert ri._cell_same(0, 2e-9) is False


def test_normalize_clamps_below_lo():
    """下界钳制必须真的生效（域内值不动、越下界才抬到 lo）。

    缺陷背景（§405 存活体 cmp-019）：float 分支 ``if lo is not None and f < lo:``
    里 ``is not`` 写成 ``is`` ⇒ 条件变成 ``lo is None and ...`` ⇒ **下界钳制整段失效**
    ⇒ -5 的噪声占比被原样返回（写进模板后宏按负宽度算 RAND，区间整体翻转）。
    """
    assert ri.param_normalize("ratio01", -5) == 0.0, "越下界必须抬到 lo"
    assert ri.param_normalize("ratio01", -0.0) == 0.0


def test_scan_rand_cells_cap_silent_for_small_sheets(capsys):
    """RAND 单元格扫描的封顶告警同样**只在真截断**时出现。

    缺陷背景（§405 存活体 cmp-110）：与 `_scan_sheet_random` 同一处 ``cap < mr`` 写反
    ⇒ 每张正常表都刷一条「RAND 单元格扫描在 4000 行封顶」——
    这是"狼来了"式的假告警：真截断时那条也就没人看了。
    """
    ri._scan_rand_cells(FakeWs({"A1": "=RAND()*1"}, max_row=5))
    assert "封顶" not in capsys.readouterr().out

    hits = ri._scan_rand_cells(FakeWs({"A1": "=RAND()*1"}, max_row=4001))
    assert "封顶" in capsys.readouterr().out
    assert hits, "封顶后仍要返回已扫到的格（不是空手而归）"


def test_infer_family_desc_weather_by_content_and_name():
    """天气表的版面描述：按**内容探测**（weather_name）或**名称含天气**两条路都要命中。

    缺陷背景（§405 存活体 bool-022）：``(weather_name is not None and name == weather_name)
    or "天气" in name`` 的 ``or`` 写成 ``and`` ⇒ 两条路必须**同时**成立才算天气表
    ⇒ 表名不含「天气」的那张（用户改过名、靠内容认出来的）被当成普通监测表
    ⇒ 面板上给它显示"随机扰动"字段，而宏根本不会给天气表加这些参数。
    """
    assert ri._infer_family_desc("天气查询") == "天气数据（联网获取，不需随机）", "按名称"
    assert ri._infer_family_desc("WX", None, "WX") == "天气数据（联网获取，不需随机）", (
        "按内容探测出的表名（名称里没有「天气」二字）也必须命中")


def test_resolve_spec_keeps_explicit_weather_name_and_handles_missing_wb(no_weather):
    """``_resolve_spec``：显式 weather_name 不许被覆盖；wb/表名缺失时不许崩。

    缺陷背景（§405 存活体 cmp-068 / cmp-069 / cmp-070 / cmp-077 / bool-031 / bool-032 / bool-033）：
      · ``if weather_name is None and wb is not None:`` 的两侧写反（或 ``and``→``or``）
        ⇒ **显式传入的 weather_name 被现场探测覆盖** ⇒ 调用方指明"这张是天气表"的决定失效；
      · ``if wb is not None and name in wb.sheetnames:`` 的 ``and`` 写成 ``or``
        ⇒ 表不在工作簿里也去 `wb[name]` ⇒ **KeyError**（识别层本该降级为"未识别"）；
      · ``detect_weather_sheet(wb) if wb is not None else None`` 写成 ``wb is None``
        ⇒ 无工作簿时反而去探测（None 崩），有工作簿时反而不探测；
      · ``(weather_name is not None and name == weather_name) or "天气" in name`` 的
        ``is not``/``or`` 写反 ⇒ 天气表被当成监测表（或反之）。
    """
    # ① 显式 weather_name 不被覆盖：表名「WX」不含"天气"，但被显式指明为天气表
    wx = FakeWs({"A1": "城市", "B1": "日期", "C1": "天气", "A2": "南京"}, max_row=3)
    wb = FakeWb({"WX": wx})
    spec, desc, formula = ri._resolve_spec("WX", wb, weather_name="WX")
    assert spec is None, "显式指明的天气表不得产出随机 spec；实际=%r" % (spec,)
    assert "天气" in desc

    # ② 表不在工作簿里 ⇒ 降级成"无 spec"，不许 KeyError
    spec2, _d2, _f2 = ri._resolve_spec("不存在的表", wb, weather_name="WX")
    assert spec2 is None

    # ③ wb 为 None ⇒ 不崩、不探测
    monkeypatch = pytest.MonkeyPatch()
    try:
        monkeypatch.setattr(ri, "detect_weather_sheet",
                            lambda _wb: pytest.fail("wb 为 None 时不许探测天气表"))
        spec3, _d3, _f3 = ri._resolve_spec("X", None)
    finally:
        monkeypatch.undo()
    assert spec3 is None


def test_resolve_spec_weather_sheet_with_rand_still_has_no_spec(no_weather):
    """天气表**即使含 RAND 公式**也不许产出随机 spec（按内容/名称认出来的都算）。

    缺陷背景（§405 存活体 cmp-070 / bool-033）：``if (weather_name is not None and
    name == weather_name) or "天气" in name:`` 里 ``is not`` 写成 ``is`` 或 ``or``
    写成 ``and`` ⇒ 天气表**不再被排除** ⇒ 它带着 RAND 公式时会被当成可参数化表
    ⇒ 面板给它显示噪声参数、写路径去改天气表的公式（宏根本不认这些参数）。
    ⚠ 首版夹具没给天气表放 RAND 公式，于是"排除失效"与"本来就没 spec"输出相同 ⇒ 漏杀。
    """
    wx = FakeWs({"A1": "城市", "B1": "日期", "C1": "天气", "C2": "=RAND()*1"}, max_row=3)
    wb = FakeWb({"WX": wx})
    spec, desc, formula = ri._resolve_spec("WX", wb, weather_name="WX")
    # 天气表在**扫描之前**就被排除 ⇒ formula 恒为 None（排除失效时才会被扫到）
    assert formula is None, (
        "天气表不该被扫描（formula 应为 None，说明排除发生在扫描之前）；实际=%r" % (formula,))
    assert spec is None, "天气表不得产出随机 spec；实际=%r" % (spec,)
    assert "天气" in desc

    named = FakeWb({"天气查询": FakeWs({"A1": "城市", "C2": "=RAND()*1"}, max_row=3)})
    spec2, _d, _f = ri._resolve_spec("天气查询", named, weather_name=None)
    assert spec2 is None, "按名称含「天气」认出来的同样不得产 spec"


def test_iter_random_targets_does_not_probe_weather_without_wb(monkeypatch):
    """``wb is None`` 时**不许**去探测天气表（识别层对空工作簿必须直接降级）。

    缺陷背景（§405 存活体 cmp-077）：``detect_weather_sheet(wb) if wb is not None else None``
    的 ``is not`` 写成 ``is`` ⇒ 无工作簿时**反而**去探测（None 崩），
    有工作簿时反而不探测（天气表识别全体失效 ⇒ 天气表的 RAND 会被当成监测参数）。
    """
    monkeypatch.setattr(ri, "detect_weather_sheet",
                        lambda _wb: pytest.fail("wb 为 None 时不许探测天气表"))
    monkeypatch.setattr(ri, "detect_data_sheets", lambda _wb: [])
    assert list(ri._iter_random_targets(None)) == []


def test_infer_family_desc_does_not_mislabel_normal_sheet_as_weather():
    """显式给了 weather_name 时，**别的表**不许被当成天气表。

    缺陷背景（§405 存活体 bool-022，算子落在**内层 `and`**）：``(weather_name is not None
    and name == weather_name) or "天气" in name`` 的内层 ``and`` 写成 ``or``
    ⇒ 只要 weather_name 非空、第一个条件就恒真 ⇒ **所有表**都被描述成
    "天气数据（联网获取，不需随机）"（面板上所有监测表都不再显示随机参数）。
    """
    ws = FakeWs({"A1": "点号", "A2": "P1"}, max_row=5)
    got = ri._infer_family_desc("垂直位移", ws, "天气查询")
    assert got != "天气数据（联网获取，不需随机）", (
        "普通表被误标成天气表（内层 and→or）；实际=%r" % (got,))
    assert got == "单块·点号在A列"


def test_random_backend_env_selects_backend():
    """``MONITOR_RANDOM_BACKEND`` 必须真的生效（默认 com）。

    缺陷背景（§405 存活体 bool-050）：``(os.environ.get("MONITOR_RANDOM_BACKEND", "com")
    or "com")`` 的 ``or`` 写成 ``and`` ⇒ 表达式恒为 ``"com"`` ⇒ **环境变量被静默忽略**
    （想切 openpyxl 后端做对照的人永远切不过去，而日志/文档都写着"可用环境变量切换"）。
    该常量在 import 时求值，故用子进程验证（同一进程里 reload 会污染别的测试）。
    """
    import subprocess

    src = os.path.join(_ROOT, "src")
    code = ("import monitor_tool.core.random_inject as ri; print(ri._RANDOM_WRITE_BACKEND)")
    env = dict(os.environ)
    env["PYTHONPATH"] = src + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")

    env["MONITOR_RANDOM_BACKEND"] = "openpyxl"
    got = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                         env=env, cwd=_ROOT)
    assert got.stdout.strip() == "openpyxl", (
        "环境变量必须生效；实际=%r（stderr=%r）" % (got.stdout.strip(), got.stderr[-200:]))

    env["MONITOR_RANDOM_BACKEND"] = ""
    got2 = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                          env=env, cwd=_ROOT)
    assert got2.stdout.strip() == "com", "空值必须回落 com；实际=%r" % (got2.stdout.strip(),)


def test_param_reachability_minimal_let_and_malformed_let():
    """可达性：**三段最小 LET** 必须判可达；**参数个数为偶数的畸形 LET** 必须判不可达。

    缺陷背景（§405 存活体 cmp-084 / bool-037）：
      · ``if len(parts) < 3 or len(parts) % 2 == 0:`` 的 ``<`` 写成 ``<=``
        ⇒ 恰好三段（``=LET(a,1,a*2)`` —— **最常见**的单参数写法）被判"无法解析"
        ⇒ 参数一律判不可达 ⇒ 面板把该表的「本次/累计限差」显示成"不支持"
        ⇒ 用户改了的字段不生效（本轮审计反复出现的形态）；
      · ``or`` 写成 ``and`` ⇒ 畸形公式（偶数段：``=LET(a,1,b,2,c,a+b)`` 缺一个表达式）
        反而被当合法解析，且"可达"判 True ⇒ 面板显示可用、实际公式里根本没有消费关系
        ⇒ 用户以为改参数有用。
    """
    assert ri.param_reachability("=LET(a,1,a*2)", ["a"]) == {"a": True}, (
        "三段最小 LET 必须判可达（`<`→`<=` 会让它一律不可达）")
    assert ri.param_reachability("=LET(a,1,b,2,c,a+b)", ["a", "b"]) == {
        "a": False, "b": False}, "偶数段是畸形 LET，必须整段判不可达（不许「看着能解析」）"
    # 对照：正常两参数写法（五段）可达性正确
    assert ri.param_reachability("=LET(a,1,b,a+1,a+b)", ["a", "b"]) == {
        "a": True, "b": True}


# --------------------------------------------------------------------------- #
# 【§478 · G-2 核实】每表开关是否真的挡住"随机参数写回"
# --------------------------------------------------------------------------- #
# 背景：2026-11-16 产品拍板「运行页每表开关决定参数写不写」，实现落在
# `run_core._inject_random_values` → `_plan_random_writes_from_disk(..., switches)`，
# 口径 `sheet_values.get(name, True)` ⇒ **未登记 = 开**。
# 但当时**没有专门判据**：S9/S9b 只覆盖"开关全关 ⇒ 不调宏"，不覆盖"关掉某张表 ⇒ 该表一格不写"
# ⇒ 有人在别处改回"一律写"也不会红。这四条把口径钉住。
# 真模板不在 CI（`data/` 不入库）⇒ 读不到时显式 skip，不当"验过"。
_REAL_TPL = os.path.join(_ROOT, "data", "templates", "模板.xlsm")


def _real_wb():
    import openpyxl

    return openpyxl.load_workbook(_REAL_TPL)


@pytest.mark.skipif(not os.path.exists(_REAL_TPL),
                    reason="真模板不入库（data/ 在 CI 上不存在）⇒ 本条在 CI 上不判，不冒充通过")
def test_switch_closed_sheet_is_not_written():
    """关掉某张表 ⇒ 写计划里**一格都不含它**，其余表照写（不是"全不写"）。"""
    wb = _real_wb()
    try:
        values = ri._read_random_values(wb)
        assert values, "真模板必须读得出随机参数（读不出说明模板形态变了）"
        target = sorted(values)[0]
        plan = ri._plan_random_writes(wb, values, None, {target: False})
    finally:
        wb.close()
    assert plan, "关一张表不该把整份计划清空"
    assert all(p[0] != target for p in plan), f"关掉的表 {target} 仍在写计划里"


@pytest.mark.skipif(not os.path.exists(_REAL_TPL), reason="真模板不入库")
def test_switch_unlisted_sheet_counts_as_on():
    """开关表里**没登记**的表按"开"处理 —— 与 `_readback_target_names` 同一口径。"""
    wb = _real_wb()
    try:
        values = ri._read_random_values(wb)
        base = ri._plan_random_writes(wb, values)
        empty = ri._plan_random_writes(wb, values, None, {})
    finally:
        wb.close()
    assert [p[:2] for p in empty] == [p[:2] for p in base]


@pytest.mark.skipif(not os.path.exists(_REAL_TPL), reason="真模板不入库")
def test_switch_all_on_matches_no_switch():
    """全开 == 不传开关（"传个全 True"不许改变行为）。"""
    wb = _real_wb()
    try:
        values = ri._read_random_values(wb)
        base = ri._plan_random_writes(wb, values)
        on = ri._plan_random_writes(wb, values, None, {s: True for s in values})
    finally:
        wb.close()
    assert [p[:2] for p in on] == [p[:2] for p in base]


@pytest.mark.skipif(not os.path.exists(_REAL_TPL), reason="真模板不入库")
def test_switch_all_off_yields_empty_plan():
    """全关 ⇒ 空计划（调用方据此打印"所有目标表都被关闭"并跳过写入）。"""
    wb = _real_wb()
    try:
        values = ri._read_random_values(wb)
        plan = ri._plan_random_writes(wb, values, None, {s: False for s in values})
    finally:
        wb.close()
    assert plan == []


def test_partial_switch_only_open_sheets_are_planned():
    """**只关一张**表 ⇒ 计划里只剩开着的那张（纯函数层）。

    既有用例只覆盖"全关 ⇒ 空"这个极端；产品口径是**逐表**（`sheet_values.get(n, True)`），
    "关 A 不影响 B"这条从来没被量过。
    ⚠ 用**合成 wb**：真模板 `data/templates/模板.xlsm` 在当前参数集下全开时只有 1 张表会写
    ⇒ 拿它构造"部分关"会假红（实测：`地表垂直位移` 不产计划）。
    """
    wb = FakeWb({
        "S1": FakeWs({"A1": "=RAND()*(10-5)+2"}),
        "S2": FakeWs({"A1": "=RAND()*(20-5)+2"}),
    })
    values = ri._read_random_values(wb)
    if not values:
        pytest.skip("合成夹具未产出随机参数（识别规则变了就回来修夹具）")
    full = ri._plan_random_writes(wb, values, None, None)
    full_sheets = sorted({item[0] for item in full})
    if len(full_sheets) < 2:
        pytest.skip("合成夹具全开时只 %d 张会写" % len(full_sheets))
    keep, drop = full_sheets[0], full_sheets[1]
    plan = ri._plan_random_writes(wb, values, None, {drop: False})
    sheets = {item[0] for item in plan}
    assert drop not in sheets, "关掉的表仍进了写计划：%s" % sorted(sheets)
    assert keep in sheets, "开着的表被一起关掉了：%s" % sorted(sheets)


def test_inject_passes_sheet_switches_to_plan(monkeypatch):
    """运行链必须把 `ctx.sheet_values` **透传**给写计划层。

    实现里是"有开关传开关、没开关传 None"两条分支；若哪天改回只传三个参数，
    计划层会退回"未登记 = on"的默认口径 ⇒ 关掉的表照样被写，而且**没有任何报错**。
    """
    import types

    from monitor_tool.core import random_inject as ri2
    from monitor_tool.core import run_core as rc

    seen = []

    def _fake_plan(*args, **kwargs):
        seen.append((args, kwargs))
        return []          # 空计划 ⇒ 函数提前返回，不会碰 COM

    monkeypatch.setattr(ri2, "_plan_random_writes_from_disk", _fake_plan)
    ctx = types.SimpleNamespace(template_path="不存在的模板.xlsm", random_notes=None,
                                random_values={"t1": 1.0},   # 空值会在函数入口就 return
                                sheet_values={"表1": False, "表2": True}, wb=None)
    rc._inject_random_values(ctx)
    assert len(seen) == 1, "写计划层没被调用"
    args, kwargs = seen[0]
    passed = kwargs.get("sheet_values")
    if passed is None and len(args) >= 4:
        passed = args[3]
    assert passed == {"表1": False, "表2": True}, "开关没有透传：%r" % (passed,)


def test_plan_from_disk_forwards_switches(monkeypatch):
    """磁盘入口必须把开关**原样**转给 wb 入口；不传开关时**连参数都不出现**。

    为什么单补这一条：生产链（`run_core._inject_random_values`）走的是
    `_plan_random_writes_from_disk`，而上面 §478 那四条测的是 `_plan_random_writes`（wb 入口）
    —— 磁盘入口若把 `sheet_values` 丢了、或统一改成"传个 None"，
    那四条一条都抓不到。且那四条全带 `skipif(真模板不存在)`，
    `data/` 不入库 ⇒ **CI 上四条全是 skip**（等于 CI 无判据），这条不依赖真模板。
    """
    import openpyxl

    from monitor_tool.core import random_inject as ri3

    calls = []

    class FakeWB:
        def close(self):
            pass

    monkeypatch.setattr(openpyxl, "load_workbook", lambda _p: FakeWB())
    monkeypatch.setattr(ri3, "_plan_random_writes",
                        lambda *a, **k: (calls.append((a, k)), [])[1])

    ri3._plan_random_writes_from_disk("x.xlsm", {"t": 1.0}, None, {"S2": False})
    ri3._plan_random_writes_from_disk("x.xlsm", {"t": 1.0}, None)            # 不传
    ri3._plan_random_writes_from_disk("x.xlsm", {"t": 1.0}, None, None)      # 显式 None

    assert len(calls) == 3, "磁盘入口没调到 wb 入口（%d 次）" % len(calls)
    assert calls[0][0][3] == {"S2": False}, "开关没原样转给 wb 入口：%r" % (calls[0][0],)
    assert len(calls[1][0]) == 3, "不传开关时不该多塞参数（「不传 ⇒ 原路径」不能写成「传个 None」）"
    assert len(calls[2][0]) == 3, "显式传 None 也必须走「不传」那条路径"
