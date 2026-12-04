# -*- coding: utf-8 -*-
"""A-17 修法的行为守卫：天气**取数日期**对齐到本期新增列（`core/weather_align.py`）。

判据形态（ADR-6：行为判据，不读源码文本）
------------------------------------------
夹具是一台**会重算的假工作簿**：格子里存着「值 + 公式」，`app.Calculate()` 真的按
`Ref` / `Ref+N` 把公式求成值 ⇒ 断言打在**产物**上：

  · 链是不是被正确解析（真机观测到的那条 `B2 → 垂直位移!MU1 → =NJ2 → =NI2+1`）；
  · 对齐写的是**链尾的上游输入格**，而 `B2` 那条**公式还活着**（这是 A-17 修法的核心约束，
    旧动作 `set_weather_date` 会把公式毁掉 ⇒ 回归这条必红）；
  · 写完 + 重算之后，`B2` **真的求到了本期那一天**（不是"调用过 setter"就算数）；
  · 已同源 ⇒ 一字不写、一次不重算（健康态不产生副作用）；
  · 链认不出来 ⇒ **不动手**且给出原因（绝不猜格子）；
  · 本期日期读不到 ⇒ 返回 None，**不拿"今天"顶替**（那正是 A-17 的病灶）。

跑法：`py -3 tools/dev.py test`（已登记进 `run_all_tests.py::SUITES`）；
      单跑 = `py -3 -m pytest tests/test_weather_date_align.py --basetemp="C:\\pt_wa" -q`。
"""
from __future__ import annotations

import datetime
import os
import sys

import pytest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (os.path.join(_ROOT, "src"), os.path.join(_ROOT, "tests")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from monitor_tool.core.column_insert import date_serial  # noqa: E402
from monitor_tool.core.weather_align import (  # noqa: E402
    MAX_HOPS,
    align_weather_date,
    as_date,
    newest_column_date,
    resolve_date_chain,
)

D = datetime.date


# --------------------------------------------------------------------------- #
# 会重算的假工作簿
# --------------------------------------------------------------------------- #
class FCell:
    """一格：`Value2`（缓存值）/ `Formula`（文本）/ `NumberFormat`，写入记进 sheet 流水。"""

    def __init__(self, sheet, r, c):
        self._s, self._r, self._c = sheet, r, c

    @property
    def Value2(self):  # noqa: N802
        return self._s.grid.get((self._r, self._c))

    @Value2.setter
    def Value2(self, v):  # noqa: N802
        self._s.write(self._r, self._c, v)

    @property
    def Value(self):  # noqa: N802
        return self.Value2

    @Value.setter
    def Value(self, v):  # noqa: N802
        self.Value2 = v

    @property
    def Formula(self):  # noqa: N802
        return self._s.formulas.get((self._r, self._c), "")

    @Formula.setter
    def Formula(self, v):  # noqa: N802
        self._s.formulas[(self._r, self._c)] = v
        self._s.write(self._r, self._c, ("Formula=", v))

    @property
    def NumberFormat(self):  # noqa: N802
        return self._s.numfmt.get((self._r, self._c))

    @NumberFormat.setter
    def NumberFormat(self, v):  # noqa: N802
        self._s.numfmt[(self._r, self._c)] = v


class FSheet:
    def __init__(self, name, grid=None, formulas=None):
        self.Name = name
        self.grid = dict(grid or {})
        self.formulas = dict(formulas or {})
        self.numfmt = {}
        self.writes = []

    def Cells(self, r, c):  # noqa: N802
        return FCell(self, r, c)

    def write(self, r, c, v):
        self.writes.append((r, c, v))
        self.grid[(r, c)] = v

    def val(self, r, c):
        return self.grid.get((r, c))

    @property
    def UsedRange(self):  # noqa: N802
        if not self.grid:
            return FUsed(1, 1, 1, 1)
        rs = [r for (r, _) in self.grid]
        cs = [c for (_, c) in self.grid]
        return FUsed(1, 1, max(rs), max(cs))

    def Range(self, a, b):  # noqa: N802
        return FRange(self, a._r, a._c, b._r, b._c)


class FRange:
    def __init__(self, sheet, r1, c1, r2, c2):
        self._s, self._r1, self._c1, self._r2, self._c2 = sheet, r1, c1, r2, c2

    @property
    def Value2(self):  # noqa: N802
        s = self._s
        return tuple(tuple(s.grid.get((r, c)) for c in range(self._c1, self._c2 + 1))
                     for r in range(self._r1, self._r2 + 1))


class FCount:
    def __init__(self, n):
        self.Count = n


class FUsed:
    def __init__(self, r1, c1, r2, c2):
        self.Row, self.Column = r1, c1
        self.Rows = FCount(r2 - r1 + 1)
        self.Columns = FCount(c2 - c1 + 1)


class FSheets:
    def __init__(self, sheets, break_on=None):
        self._sheets = sheets          # ⚠ 与 FBook **共用同一个 list**（换表要两边可见）
        self.break_on = break_on or set()

    @property
    def Count(self):  # noqa: N802
        return len(self._sheets)

    def __call__(self, key):  # noqa: N802 - COM：Worksheets(name) / (index)
        if isinstance(key, int):
            return self._sheets[key - 1]
        if key in self.break_on:
            raise KeyError("没有这张表：%s" % key)
        for s in self._sheets:
            if s.Name == key:
                return s
        raise KeyError(key)

    def __getitem__(self, key):
        return self(key)


class FBook:
    def __init__(self, sheets, break_on=None):
        self._sheets = list(sheets)
        self._ws = FSheets(self._sheets, break_on)

    @property
    def Worksheets(self):  # noqa: N802
        return self._ws


class FApp:
    """假 Application：`Calculate()` **真的将公式求成值**（这是"重算生效"的行为判据所在）。"""

    def __init__(self, book):
        self._book = book
        self.calculate_calls = 0

    def _sheet(self, name):
        return self._book.Worksheets(name)

    def Calculate(self):  # noqa: N802
        self.calculate_calls += 1
        # 两轮求值足够覆盖本夹具的深度（B2→MU1→NJ2→NI2）
        for _ in range(4):
            for s in self._book._sheets:
                for (r, c), f in list(s.formulas.items()):
                    got = self._eval(f, s)
                    if got is None:
                        continue
                    s.grid[(r, c)] = got

    def _eval(self, formula, sheet):
        from monitor_tool.core.column_ref import col_index

        f = str(formula or "").strip()
        if not f.startswith("="):
            return None
        body = f[1:]
        off = 0
        for sign in ("+", "-"):
            if sign in body:
                head, tail = body.rsplit(sign, 1)
                try:
                    off = int(tail.strip())
                except ValueError:
                    return None
                off = off if sign == "+" else -off
                body = head.strip()
                break
        if "!" in body:
            sheet_name, ref = body.split("!", 1)
            sheet_name = sheet_name.strip("'")
            try:
                target = self._sheet(sheet_name)
            except KeyError:
                return None
        else:
            ref, target = body, sheet
        ref = ref.replace("$", "")
        letters = "".join(ch for ch in ref if ch.isalpha())
        digits = "".join(ch for ch in ref if ch.isdigit())
        if not letters or not digits or letters != letters.upper():
            return None
        v = target.grid.get((int(digits), col_index(letters)))
        if isinstance(v, datetime.datetime):
            v = v.date()
        if isinstance(v, datetime.date):
            v = date_serial(v)
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            return None
        return D.fromordinal(D(1899, 12, 30).toordinal() + int(round(float(v))) + off)


class FCtx:
    def __init__(self, book, app=None):
        self.wb = book
        self.app = app if app is not None else FApp(book)
        self.main_hwnd = None
        self.pids = set()


# --------------------------------------------------------------------------- #
# 真机观测到的那张模板的最小形状（§185 取证）
# --------------------------------------------------------------------------- #
W_HDR = ["城市", "日期", "天气", "气温", "风速", "阵风", "降水量"]
V_HDR = (["点号"] + [D(2026, 8, d) for d in range(1, 8)] + ["上次时间", "本次时间", "点号"])


def book_chain(step=1, cur=None, last=None):
    """B2 → 垂直位移!MU1(=NJ2) → NJ2(=NI2+step) → NI2 常量。

    列号按真机同形：日期段在第 2..8 列，「上次时间」第 9 列、「本次时间」第 10 列。
    """
    cur = cur or D(2026, 8, 7)
    last = last or D(2026, 8, 7)
    v_grid = {(1, c + 1): h for c, h in enumerate(V_HDR)}
    for c, d in enumerate([D(2026, 8, i) for i in range(1, 8)], start=1):
        v_grid[(1, c + 1)] = d
    v_grid[(1, 9)] = "上次时间"
    v_grid[(1, 10)] = "本次时间"
    v_grid[(2, 9)] = date_serial(last)                       # NI2：常量（可写的上游）
    v_grid[(2, 10)] = cur                                   # NJ2 的缓存值
    v_grid[(1, 11)] = cur                                   # MU1 = 本次时间（行 1 那一格）
    v_grid[(2, 1)] = "南京"
    v = FSheet("垂直位移", v_grid)
    v.formulas[(2, 10)] = "=I2+%d" % step                    # NJ2 = NI2 + step
    v.formulas[(1, 11)] = "=J2"                              # MU1 = NJ2

    w_grid = {(1, c + 1): h for c, h in enumerate(W_HDR)}
    w_grid[(2, 1)] = "南京市浦口区"
    w_grid[(2, 2)] = cur                                     # B2 的缓存值
    w = FSheet("天气查询", w_grid)
    w.formulas[(2, 2)] = "=垂直位移!K1"                       # B2 → MU1（这里列号=11=K）
    return FBook([w, v])


# --------------------------------------------------------------------------- #
# 一、链解析
# --------------------------------------------------------------------------- #
def test_chain_resolves_to_upstream_constant_cell():
    """真机那条链要一路走到**常量格**，并带回报差与可写位置。"""
    ch = resolve_date_chain(FCtx(book_chain()))
    assert ch["mode"] == "chain", ch
    assert ch["step"] == 1, ch
    assert ch["write"]["sheet"] == "垂直位移" and ch["write"]["col"] == 9, ch
    assert ch["hops"][:2] == ["天气查询!行2列2", "垂直位移!行1列11"], ch
    assert ch["current"] == D(2026, 8, 7), ch


def test_chain_mode_constant_when_date_cell_is_literal():
    """日期格是**常量**（被历史直写过的那 25 份）⇒ 可写格就是它自己。"""
    bk = book_chain()
    ws = bk.Worksheets("天气查询")
    ws.formulas.pop((2, 2))
    ch = resolve_date_chain(FCtx(bk))
    assert ch["mode"] == "constant", ch
    assert ch["write"]["sheet"] == "天气查询" and ch["write"]["col"] == 2, ch


@pytest.mark.parametrize("bad", ["=SUM(A1:B9)", "=垂直位移!mu1", "=NI2+X", "='没有这张表'!A1"])
def test_chain_refuses_unparsable_or_missing(bad):
    """认不出来 ⇒ mode=none + 原因，**绝不猜格子**（写错格子比不写更糟）。"""
    bk = book_chain()
    bk.Worksheets("天气查询").formulas[(2, 2)] = bad
    ch = resolve_date_chain(FCtx(bk))
    assert ch["mode"] == "none", (bad, ch)
    assert ch["reason"], (bad, ch)


def test_chain_detects_cycle_and_hop_cap():
    """循环引用 / 超过跳数上限都要显式拒绝（不漫游）。"""
    bk = book_chain()
    v = bk.Worksheets("垂直位移")
    v.formulas[(2, 10)] = "=K1"          # NJ2 → MU1，MU1 → NJ2 ⇒ 环
    ch = resolve_date_chain(FCtx(bk))
    assert ch["mode"] == "none" and "循环" in ch["reason"], ch

    bk2 = book_chain()
    w, v = bk2.Worksheets("天气查询"), bk2.Worksheets("垂直位移")
    w.formulas[(2, 2)] = "=垂直位移!J2"
    for col in range(10, 10 + MAX_HOPS + 2):
        v.formulas[(2, col)] = "=B2+%d" % 0 if col == 10 else "=%s%d" % ("B", 2)
        v.formulas[(2, col)] = "=J%d" % col if col > 10 else "=J2"
    v.formulas[(2, 10)] = "=L2"
    for col in range(12, 12 + MAX_HOPS + 1):
        v.formulas[(2, col)] = "=M2" if col > 12 else "=L2"
    ch2 = resolve_date_chain(FCtx(bk2))
    assert ch2["mode"] == "none" and ("上限" in ch2["reason"] or "循环" in ch2["reason"]), ch2


def test_chain_requires_weather_sheet_and_date_column():
    """没有天气表 / 没有日期列 ⇒ mode=none 且写明原因（不抛错）。"""
    ch = resolve_date_chain(FCtx(FBook([FSheet("别", {(1, 1): "点号"})])))
    assert ch["mode"] == "none" and "天气表" in ch["reason"], ch
    grid = {(1, 1): "城市", (1, 2): "天气", (1, 3): "气温", (1, 4): "风速", (2, 1): "南京"}
    ch2 = resolve_date_chain(FCtx(FBook([FSheet("天气查询", grid)])))
    assert ch2["mode"] == "none" and "日期列" in ch2["reason"], ch2


# --------------------------------------------------------------------------- #
# 二、对齐动作（核心：写上游、保公式、真的求到本期）
# --------------------------------------------------------------------------- #
def test_align_writes_upstream_and_keeps_formula_alive():
    """对齐后：上游常量格 = 本期 − 步长，**B2 的公式一个字没动**，重算后 B2 = 本期。"""
    bk = book_chain()
    app = FApp(bk)
    ctx = FCtx(bk, app)
    target = D(2026, 11, 3)
    res = align_weather_date(ctx, target)
    assert res["attempted"] and res["changed"], res
    assert res["mode"] == "chain", res
    assert res["before"] == D(2026, 8, 7) and res["after"] == target, res
    v = bk.Worksheets("垂直位移")
    assert v.val(2, 9) == date_serial(target) - 1, "上游输入格应写成 本期−步长"
    assert isinstance(v.val(2, 9), int), "必须写整数序列号（写 datetime 会偏半天）"
    w = bk.Worksheets("天气查询")
    assert w.formulas[(2, 2)] == "=垂直位移!K1", "日期格的公式被覆盖 ⇒ A-17 的老病灶复发"
    assert (2, 2) not in [t[:2] for t in w.writes], "对齐不该写天气表那一格"
    assert app.calculate_calls >= 1, "写完必须显式重算"


def test_align_honours_step_of_two():
    """步长 = 2 的模板（`本次 = 上次 + 2`）⇒ 上游写 本期−2（不假设间隔是 1）。"""
    bk = book_chain(step=2)
    align_weather_date(FCtx(bk), D(2026, 11, 3))
    assert bk.Worksheets("垂直位移").val(2, 9) == date_serial(D(2026, 11, 3)) - 2


def test_align_is_noop_when_already_same_day():
    """已同源 ⇒ 一字不写、一次不重算（健康态不留副作用，也不刷日志）。"""
    bk = book_chain(cur=D(2026, 11, 3), last=D(2026, 11, 2))
    app = FApp(bk)
    res = align_weather_date(FCtx(bk, app), "2026-11-03")
    assert res["attempted"] and res["already"] and not res["changed"], res
    assert res["written"] == 0 and app.calculate_calls == 0, res
    assert bk.Worksheets("垂直位移").val(2, 9) == date_serial(D(2026, 11, 2)), res


def test_align_constant_mode_writes_date_cell_itself():
    """日期格是常量 ⇒ 写它自己（与 set_weather_date 同格），但仍写**编号**。"""
    bk = book_chain()
    w = bk.Worksheets("天气查询")
    w.formulas.pop((2, 2))
    res = align_weather_date(FCtx(bk), D(2026, 11, 3))
    assert res["mode"] == "constant" and res["changed"], res
    assert w.val(2, 2) == date_serial(D(2026, 11, 3)), w.val(2, 2)


def test_align_does_nothing_when_chain_unresolvable():
    """链认不出来 ⇒ 一个格子都不写（保守：错写别处比不写更糟）。"""
    bk = book_chain()
    bk.Worksheets("天气查询").formulas[(2, 2)] = "=SUM(A1:B9)"
    app = FApp(bk)
    before = dict(bk.Worksheets("垂直位移").grid)
    res = align_weather_date(FCtx(bk, app), D(2026, 11, 3))
    assert res["attempted"] and not res["changed"], res
    assert "不认识" in res["reason"] or "none" in str(res["mode"]), res
    assert bk.Worksheets("垂直位移").grid == before, "不该有任何写入"
    assert app.calculate_calls == 0


def test_align_reports_when_write_fails():
    """写入抛错 ⇒ 如实带原因，且**不重算**（避免把半成品当已生效）。"""
    bk = book_chain()
    v = bk.Worksheets("垂直位移")
    app = FApp(bk)

    class _Boom(FSheet):
        def write(self, r, c, val):
            raise RuntimeError("RPC 服务器不可用")

    bk._sheets[1] = _Boom("垂直位移", v.grid, v.formulas)
    res = align_weather_date(FCtx(bk, app), D(2026, 11, 3))
    assert not res["changed"] and "写上游输入格失败" in res["reason"], res
    assert app.calculate_calls == 0, res


def test_align_reports_when_recalc_leaves_it_wrong():
    """写完但**重算没生效** ⇒ changed=False 且原因写明「仍不等」。

    这一条杀的是「只把 setter 调了就算改对」那种假绿：真实世界里 MANUAL 计算模式
    不重算 ⇒ 格子写了新值、`B2` 仍求到旧的一天（A-17 的病灶本身就是这个形状）。
    """
    bk = book_chain()

    class _NoCalc(FApp):
        def Calculate(self):  # noqa: N802 - 打坏：重算空转
            self.calculate_calls += 1

    res = align_weather_date(FCtx(bk, _NoCalc(bk)), D(2026, 11, 3))
    assert res["written"] == 1, res
    assert res["changed"] is False, res
    assert res["after"] == D(2026, 8, 7) and "仍不等" in res["reason"], res


# --------------------------------------------------------------------------- #
# 三、本期新增列日期
# --------------------------------------------------------------------------- #
def test_newest_column_date_takes_latest_run_column_across_sheets():
    """新增列日期 = 各表「首段连续日期列」最右那一格，取全局最大（列判据复用宏同源）。"""
    a = FSheet("垂直位移", {(1, 1): "点号", (1, 2): D(2026, 11, 1), (1, 3): D(2026, 11, 2),
                           (1, 4): "变化速率", (1, 5): D(2026, 11, 9)})
    b = FSheet("水平位移", {(1, 1): "点号", (1, 2): D(2026, 10, 29), (1, 3): D(2026, 10, 30)})
    assert newest_column_date(FCtx(FBook([a, b]))) == D(2026, 11, 2)


def test_newest_column_date_returns_none_instead_of_guessing_today():
    """一张可认的日期列都没有 ⇒ None（**不许**退回"今天"——那正是 A-17 的病灶）。"""
    a = FSheet("别", {(1, 1): "点号", (1, 2): 3.2})
    assert newest_column_date(FCtx(FBook([a]))) is None
    assert newest_column_date(FCtx(None)) is None


def test_newest_column_date_skips_unreadable_sheet():
    """单表读取失败不影响其它表（只降级、不抛）。"""
    ok = FSheet("水平位移", {(1, 1): "点号", (1, 2): D(2026, 11, 2)})

    class _Bad(FSheet):
        @property
        def UsedRange(self):  # noqa: N802
            raise RuntimeError("COM 挂了")

    assert newest_column_date(FCtx(FBook([_Bad("坏"), ok]))) == D(2026, 11, 2)


# --------------------------------------------------------------------------- #
# 四、日期归一小工具
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("raw,expect", [
    ("2026-11-03", D(2026, 11, 3)),
    ("2026-11-03 00:00:00", D(2026, 11, 3)),
    (D(2026, 11, 3), D(2026, 11, 3)),
    (datetime.datetime(2026, 11, 3, 16, 0), D(2026, 11, 3)),
    (date_serial(D(2026, 11, 3)), D(2026, 11, 3)),
])
def test_as_date_accepts_the_shapes_production_gives(raw, expect):
    assert as_date(raw) == expect, raw


@pytest.mark.parametrize("junk", ["", "本期的那天", None, "abc-def-ghi", True])
def test_as_date_rejects_junk(junk):
    assert as_date(junk) is None, junk


def test_align_with_junk_target_leaves_workbook_untouched():
    bk = book_chain()
    grid_before = dict(bk.Worksheets("垂直位移").grid)
    res = align_weather_date(FCtx(bk), "不是日期")
    assert not res["changed"] and "解析不出" in res["reason"], res
    assert bk.Worksheets("垂直位移").grid == grid_before


def test_align_force_writes_even_when_chain_already_equals_target():
    """`force=True`：即使链现在**求值已等于** target 也照写上游 + 重算（幂等）。

    §186 真机实测的场景：宏跑完切回 AUTO 整表重算 ⇒ `B2` 已经等于本期日期，
    但天气行里装的是上一趟那天的数 ⇒ 只用「链求值」当闸门会跳过、缺陷照旧。
    """
    bk = book_chain(cur=D(2026, 11, 3), last=D(2026, 11, 2))
    app = FApp(bk)
    res = align_weather_date(FCtx(bk, app), D(2026, 11, 3), force=True)
    assert res["attempted"] and res["changed"], res
    assert res["written"] == 1 and app.calculate_calls >= 1, res
    assert bk.Worksheets("垂直位移").val(2, 9) == date_serial(D(2026, 11, 2)), "上游格应=本期−步长"
    assert bk.Worksheets("天气查询").formulas[(2, 2)] == "=垂直位移!K1", "公式必须还在"


def test_weather_row_date_reads_the_row_date_cell():
    """天气行里的「日期」是**报告上写的那一天**；读不到 ⇒ None（调用侧显式跳过）。"""
    from monitor_tool.core.weather_align import weather_row_date

    bk = book_chain(cur=D(2026, 11, 3))
    assert weather_row_date(FCtx(bk)) == D(2026, 11, 3)
    assert weather_row_date(FCtx(FBook([FSheet("别", {(1, 1): "点号"})]))) is None
    grid = {(1, 1): "城市", (1, 2): "天气", (1, 3): "气温", (2, 1): "南京"}
    assert weather_row_date(FCtx(FBook([FSheet("天气查询", grid)]))) is None


def test_apply_after_macro_orchestrates_align_and_refresh():
    """单趟宏后的编排：拿到本期日期 ⇒ 即便 `B2` 已"追上"也强制对齐并重取一次。

    §186 真机两次实测的教训：宏跑完整表重算会让 `B2`（=天气行日期格）显示成本期日期，
    而天气行里装的还是上一趟的数 ⇒ 闸门只能是「新增列日期」。
    """
    from monitor_tool.core.weather_align import apply_after_macro

    bk = book_chain(cur=D(2026, 11, 3), last=D(2026, 11, 2))
    # 本期新增列：把「本次时间」那列当成 11-03（与 B2 同值 —— 正是会误判的形状）
    v = bk.Worksheets("垂直位移")
    v.write(1, 2, D(2026, 11, 1))
    v.write(1, 3, D(2026, 11, 3))
    calls = {"refresh": 0, "say": [], "log": []}

    def _refresh():
        calls["refresh"] += 1
        return True

    out = apply_after_macro(FCtx(bk), refresh=_refresh,
                            say=calls["say"].append, log=calls["log"].append)
    assert out["aligned"] and out["refreshed"], out
    assert calls["refresh"] == 1 and calls["say"], calls
    assert bk.Worksheets("天气查询").formulas[(2, 2)] == "=垂直位移!K1"


def test_apply_after_macro_skips_explicitly_when_no_new_column_date():
    from monitor_tool.core.weather_align import apply_after_macro

    bk = FBook([FSheet("天气查询", {
        (1, 1): "城市", (1, 2): "日期", (1, 3): "天气", (1, 4): "气温", (2, 1): "南京"})])
    logs = []
    out = apply_after_macro(FCtx(bk), log=logs.append)
    assert out["target"] is None and not out["aligned"], out
    assert out["reason"] and any("读不到本期新增列日期" in x for x in logs), out


def test_apply_after_macro_degrades_when_refresh_fails():
    from monitor_tool.core.weather_align import apply_after_macro

    bk = book_chain(cur=D(2026, 11, 3), last=D(2026, 11, 2))
    v = bk.Worksheets("垂直位移")
    v.write(1, 2, D(2026, 11, 1))
    v.write(1, 3, D(2026, 11, 3))
    logs = []
    out = apply_after_macro(FCtx(bk), refresh=lambda: False, log=logs.append)
    assert out["aligned"] and out["refreshed"] is False, out
    assert any("刷新宏未成功" in x for x in logs), logs


# --------------------------------------------------------------------------- #
# 四·补、错误分支（增量覆盖率 ≥90% 是本仓硬门禁；这些分支都是真实会遇到的降级路径）
# --------------------------------------------------------------------------- #
def _boom_sheet(name="天气查询"):
    """行 1（表头）读得到、行 2（日期格）读不到 —— 模拟"读到一半 RPC 掉线"。"""
    class _Boom(FSheet):
        def Cells(self, r, c):  # noqa: N802
            if r >= 2:
                raise RuntimeError("RPC 服务器不可用")
            return FCell(self, r, c)
    return _Boom(name, {(1, 1): "城市", (1, 2): "日期", (1, 3): "天气", (1, 4): "气温"})


def test_parse_ref_supports_negative_and_decimal_offsets():
    """链上的偏移量两种写法都要认：负号（`=B2-1`）与小数（`=B2+1.5` ⇒ 取整）。

    覆盖那支「按 sign 取反」的分支 —— 只测 `+1` 的话它永远不执行（增量覆盖率会判红）。
    """
    from monitor_tool.core.weather_align import _parse_ref

    assert _parse_ref("=B2-1", "表") == ("表", 2, 2, -1)
    assert _parse_ref("=表!C3+2", "别的") == ("表", 3, 3, 2)
    assert _parse_ref("=D4+1.5", "表") == ("表", 4, 4, 1)


def test_parse_ref_rejects_unparsable_shapes():
    """认不出的公式一律 `None`（含空串 / 非公式 / 非法列 / 缺行号）。"""
    from monitor_tool.core.weather_align import _parse_ref

    assert _parse_ref("", "表") is None
    assert _parse_ref("SUM(A1)", "表") is None
    assert _parse_ref("=表!$1", "表") is None
    assert _parse_ref("=表!A", "表") is None


def test_resolve_chain_without_workbook_is_explicit():
    from monitor_tool.core.weather_align import resolve_date_chain

    bk = book_chain()
    ctx = FCtx(bk)
    ctx.wb = None
    ch = resolve_date_chain(ctx)
    assert ch["mode"] == "none" and ch["reason"], ch


def test_resolve_chain_reports_unreadable_cell(monkeypatch):
    from monitor_tool.core import weather_align as wa

    ws = _boom_sheet()
    monkeypatch.setattr(wa, "_find_weather_sheet", lambda ctx: ("天气查询", ws, 4))
    ch = wa.resolve_date_chain(FCtx(FBook([ws])))
    assert ch["mode"] == "none" and "读格失败" in ch["reason"], ch


def test_resolve_chain_caps_hops_without_looping(monkeypatch):
    """一条**不出环**但很长的引用链 ⇒ 到上限就停（不漫游）。"""
    from monitor_tool.core import weather_align as wa

    s = FSheet("天气查询", {(1, 1): "城市", (1, 2): "日期", (1, 3): "天气", (1, 4): "气温"})
    s.formulas[(2, 2)] = "=A1"          # B2 → A1
    s.grid[(1, 1)] = "城市"
    # A1 是常量 ⇒ 会停；要造长链就一路指下去（每格都写公式，最后一格不存在）
    for row in range(1, wa.MAX_HOPS + 3):
        s.grid[(row, 1)] = None
        s.formulas[(row, 1)] = "=%s%d" % ("A", row + 1)
    monkeypatch.setattr(wa, "_find_weather_sheet", lambda ctx: ("天气查询", s, 4))
    ch = wa.resolve_date_chain(FCtx(FBook([s])))
    assert ch["mode"] == "none" and "上限" in ch["reason"], ch


def test_newest_column_date_handles_worksheets_failure():
    class _BadBook(FBook):
        @property
        def Worksheets(self):  # noqa: N802
            raise RuntimeError("COM 挂了")

    assert newest_column_date(FCtx(_BadBook([]))) is None


def test_weather_row_date_handles_unreadable_cell(monkeypatch):
    from monitor_tool.core import weather_align as wa

    ws = _boom_sheet()
    monkeypatch.setattr(wa, "_find_weather_sheet", lambda ctx: ("天气查询", ws, 4))
    assert wa.weather_row_date(FCtx(FBook([ws]))) is None


def test_align_without_workbook_after_chain_is_explicit():
    bk = book_chain()
    ctx = FCtx(bk)
    chain = resolve_date_chain(ctx)
    ctx.wb = None
    res = align_weather_date(ctx, D(2026, 11, 3), chain=chain)
    assert res["attempted"] and not res["changed"] and "没有工作簿" in res["reason"], res


def test_align_survives_numberformat_failure():
    class _NoFmtBook(FBook):
        pass

    class _CellNoFmt(FCell):
        @property
        def NumberFormat(self):  # noqa: N802
            raise RuntimeError("格式不支持")

        @NumberFormat.setter
        def NumberFormat(self, v):  # noqa: N802
            raise RuntimeError("格式不支持")

    class _SheetNoFmt(FSheet):
        def Cells(self, r, c):  # noqa: N802
            return _CellNoFmt(self, r, c)

    bk = book_chain()
    v = bk.Worksheets("垂直位移")
    bk._sheets[bk._sheets.index(v)] = _SheetNoFmt("垂直位移", v.grid, v.formulas)
    res = align_weather_date(FCtx(bk), D(2026, 11, 3))
    assert res["changed"], res        # 值写进去了；格式失败不影响判定
    assert bk.Worksheets("垂直位移").val(2, 9) == date_serial(D(2026, 11, 3)) - 1


def test_align_uses_injected_safe_op_for_recalc():
    bk = book_chain()
    app = FApp(bk)
    seen = []

    def _safe(fn, **kw):
        seen.append(kw)
        return fn()

    res = align_weather_date(FCtx(bk, app), D(2026, 11, 3), safe_op=_safe,
                             main_hwnd=7, pid_set={1})
    assert res["changed"] and seen and seen[0].get("main_hwnd") == 7, (res, seen)


def test_align_reports_recalc_failure():
    class _BadApp(FApp):
        def Calculate(self):  # noqa: N802
            raise RuntimeError("RPC 忙")

    bk = book_chain()
    res = align_weather_date(FCtx(bk, _BadApp(bk)), D(2026, 11, 3))
    assert not res["changed"] and "重算失败" in res["reason"], res


def test_align_reports_recheck_failures(monkeypatch):
    """重算后复核那一步：认不出天气表 / 读格抛错 ⇒ 都带原因返回（不抛）。"""
    from monitor_tool.core import weather_align as wa

    bk = book_chain()
    real = wa._find_weather_sheet
    calls = {"n": 0}

    def _flaky(ctx):
        calls["n"] += 1
        return None if calls["n"] > 1 else real(ctx)

    monkeypatch.setattr(wa, "_find_weather_sheet", _flaky)
    res = wa.align_weather_date(FCtx(bk), D(2026, 11, 3))
    assert not res["changed"] and "认不出天气表" in res["reason"], res

    bk2 = book_chain()
    calls2 = {"n": 0}

    def _boom_after(ctx):
        calls2["n"] += 1
        if calls2["n"] > 1:
            return ("天气查询", _boom_sheet(), 4)
        return real(ctx)

    monkeypatch.setattr(wa, "_find_weather_sheet", _boom_after)
    res2 = wa.align_weather_date(FCtx(bk2), D(2026, 11, 3))
    assert not res2["changed"] and "复核读回失败" in res2["reason"], res2


def test_apply_after_macro_survives_say_and_log_failures():
    from monitor_tool.core.weather_align import apply_after_macro

    def _boom(_msg):
        raise RuntimeError("通道坏了")

    bk = book_chain(cur=D(2026, 11, 3), last=D(2026, 11, 2))
    v = bk.Worksheets("垂直位移")
    v.write(1, 2, D(2026, 11, 1))
    v.write(1, 3, D(2026, 11, 3))
    out = apply_after_macro(FCtx(bk), refresh=lambda: True, say=_boom, log=_boom)
    assert out["aligned"] and out["refreshed"], out


def test_apply_after_macro_survives_refresh_exception():
    from monitor_tool.core.weather_align import apply_after_macro

    def _boom():
        raise RuntimeError("宏挂了")

    bk = book_chain(cur=D(2026, 11, 3), last=D(2026, 11, 2))
    v = bk.Worksheets("垂直位移")
    v.write(1, 2, D(2026, 11, 1))
    v.write(1, 3, D(2026, 11, 3))
    logs = []
    out = apply_after_macro(FCtx(bk), refresh=_boom, log=logs.append)
    assert out["aligned"] and out["refreshed"] is False, out
    assert any("重取阶段异常" in x for x in logs), logs


def test_serial_date_rejects_out_of_range_numbers():
    from monitor_tool.core.date_conv import DATE_SERIAL_MAX, DATE_SERIAL_MIN, serial_date

    assert serial_date(DATE_SERIAL_MIN - 1) is None
    assert serial_date(DATE_SERIAL_MAX + 1) is None
    assert serial_date(True) is None
    assert serial_date("2026-11-03") is None


# --------------------------------------------------------------------------- #
# 四·补二、逐轮路径：先对齐、认不出才退回直写（三条分支）
# --------------------------------------------------------------------------- #
class _RR:
    """逐轮 `_refresh_weather_for_round` 的最小 ctx。"""

    def __init__(self):
        class _Hooks:
            @staticmethod
            def sleep(_s):
                return None
        self.app = object()
        self.wb = object()
        self.template_path = "x.xlsm"
        self.main_hwnd = 0
        self.pids = set()
        self.hooks = _Hooks()


def _patch_rounds(monkeypatch, *, align, setw, macro_ok=True):
    from monitor_tool.core import run_rounds as rr

    calls = {"macro": 0}
    monkeypatch.setattr(rr, "align_weather_date", lambda *a, **k: align)
    monkeypatch.setattr(rr, "set_weather_date", lambda *a, **k: setw)
    monkeypatch.setattr(rr, "run_macro_robust",
                        lambda *a, **k: calls.__setitem__("macro", calls["macro"] + 1) or macro_ok)
    return rr, calls


def test_round_refresh_prefers_alignment_and_refreshes(monkeypatch):
    rr, calls = _patch_rounds(
        monkeypatch,
        align={"attempted": True, "changed": True, "already": False,
               "label": "垂直位移!行1列358", "before": D(2026, 11, 2), "target": D(2026, 11, 3)},
        setw={"written": False, "skipped": ["不该走到这里"]})
    rr._refresh_weather_for_round(_RR(), "2026-11-03")
    assert calls["macro"] == 1


def test_round_refresh_falls_back_to_direct_write_when_chain_unresolved(monkeypatch):
    rr, calls = _patch_rounds(
        monkeypatch,
        align={"attempted": True, "changed": False, "already": False,
               "mode": "none", "reason": "认不出链"},
        setw={"written": True, "sheet": "天气查询"})
    rr._refresh_weather_for_round(_RR(), "2026-11-03")
    assert calls["macro"] == 1


def test_round_refresh_stops_when_date_cannot_be_written(monkeypatch):
    rr, calls = _patch_rounds(
        monkeypatch,
        align={"attempted": True, "changed": False, "already": False,
               "mode": "none", "reason": "认不出链"},
        setw={"written": False, "skipped": ["没有天气表"]})
    rr._refresh_weather_for_round(_RR(), "2026-11-03")
    assert calls["macro"] == 0, "日期写不进去就不该调宏（旧行为一致）"


def test_round_refresh_skips_write_when_already_aligned(monkeypatch):
    rr, calls = _patch_rounds(
        monkeypatch,
        align={"attempted": True, "changed": False, "already": True, "label": "x"},
        setw={"written": True, "sheet": "天气查询"})
    rr._refresh_weather_for_round(_RR(), "2026-11-03")
    assert calls["macro"] == 1


# --------------------------------------------------------------------------- #
# 四·补三、§189 · A-17 剩余②：链认不出而**直写覆盖了公式** ⇒ 必须留下还原凭据
# --------------------------------------------------------------------------- #
def _round_with_logs(monkeypatch, *, align, setw):
    """跑一次逐轮天气步，把 `_disk_log` 换成收集器（判"有没有如实留痕"要看内容本身）。"""
    rr, calls = _patch_rounds(monkeypatch, align=align, setw=setw)
    logs: list[str] = []
    monkeypatch.setattr(rr, "_disk_log", lambda s: logs.append(str(s)))
    rr._refresh_weather_for_round(_RR(), "2026-11-03")
    return rr, calls, logs


def test_round_refresh_records_the_formula_destroyed_by_direct_write(monkeypatch):
    """直写吃掉一条公式 ⇒ 日志里必须出现**原公式原文**与**格子地址**。

    为什么这条值得立成判据：那 25 份常量形态（普查：全在 `backups/` 与测试基准件，
    **活表 0 份**）就是过去这条路径**无声**攒出来的 —— 改坏了没人知道，就永远没人修。
    不做"写完自动还原"的理由写在 `weather_sync.set_weather_date` 的 docstring 里
    （回写抄整行、日期格自己在其中 ⇒ 提前还原会把报告那一行的日期带回旧值）。
    """
    _rr, calls, logs = _round_with_logs(
        monkeypatch,
        align={"attempted": True, "changed": False, "already": False,
               "mode": "none", "reason": "第 1 跳的引用形状不认识"},
        setw={"written": True, "sheet": "天气查询", "col": 2,
              "overwrote_formula": "=垂直位移!MU1", "overwrote_at": "天气查询!行2列2"})
    assert calls["macro"] == 1, "直写完仍要重取天气（本轮产出优先）"
    joined = "".join(logs)
    assert "=垂直位移!MU1" in joined, joined
    assert "天气查询!行2列2" in joined, joined
    assert "还原" in joined, "要给出**可执行的**还原指引，而不是一句「已覆盖」"


def test_round_refresh_stays_quiet_when_no_formula_was_lost(monkeypatch):
    """反向对照：日期格本来就是常量 ⇒ **不该**出现"公式被毁"的告警。

    没有这一格，上一条判据可以是**恒真**的（每轮都喊一次狼来了 ⇒ 告警活不过一轮
    就被当噪声，比不告警更糟；同仓内"判据不许把正常操作判红"那条口径）。
    """
    _rr, calls, logs = _round_with_logs(
        monkeypatch,
        align={"attempted": True, "changed": False, "already": False,
               "mode": "none", "reason": "第 1 跳的引用形状不认识"},
        setw={"written": True, "sheet": "天气查询", "col": 2,
              "overwrote_formula": "", "overwrote_at": ""})
    assert calls["macro"] == 1
    assert not any("还原" in x for x in logs), logs


# --------------------------------------------------------------------------- #
# 五、判别力对照（哪一条断言杀哪一种走偏 —— 变异实证见 logs/_tmp/_s186_mutate.py）
# --------------------------------------------------------------------------- #
#  ① 改回「直接写日期格」（老动作，会毁公式）    ⇒ test_align_writes_upstream_and_keeps_formula_alive
#  ② 写完不重算（MANUAL 下值不生效）           ⇒ test_align_reports_when_recalc_leaves_it_wrong
#  ③ 步长硬编码成 1（不看链里的 +N）            ⇒ test_align_honours_step_of_two
#  ④ 链认不出来时"猜一个格子"写下去             ⇒ test_align_does_nothing_when_chain_unresolvable
#  ⑤ 本期日期读不到时退回"今天"（A-17 病灶本身）  ⇒ test_newest_column_date_returns_none_instead_of_guessing_today
#  ⑥ 已同源还照写（无谓改表 + 多余一次宏调用）     ⇒ test_align_is_noop_when_already_same_day
#  ⑦ 写 datetime 而不是整数序列号（偏半天）        ⇒ 同 ①里那两条 isinstance/编号等值断言
def test_no_mutation_is_needed_to_see_the_judge_works():
    """这一格只做一件事：**确认夹具本身是"会重算的"** ⇒ 上面七条走偏才有可断言之物。

    如果假工作簿的 `Calculate` 是空转，`after` 永远不会变成目标日期 ⇒ 第 ①②⑦ 条
    全部会**假红**（判据红在夹具上而不是实现上）⇒ 所以先把"夹具会算"这件事钉住。
    """
    bk = book_chain()
    v = bk.Worksheets("垂直位移")
    app = FApp(bk)
    v.write(2, 9, date_serial(D(2026, 11, 2)))   # 上次时间 = 11-02
    app.Calculate()
    assert bk.Worksheets("垂直位移").val(2, 10) == D(2026, 11, 3), "NJ2 应求到 上次+1"
    assert bk.Worksheets("垂直位移").val(1, 11) == D(2026, 11, 3), "MU1 应跟随 NJ2"
    assert bk.Worksheets("天气查询").val(2, 2) == D(2026, 11, 3), "B2 应跟随 MU1"


def test_main_shim_exists_for_suite_runner():
    """`run_all_tests.py` 直跑本文件时需要 `__main__` 垫片 ⇒ 现场确认它在场。"""
    src = open(os.path.abspath(__file__), encoding="utf-8").read()
    assert 'if __name__ == "__main__":' in src, "缺 __main__ 垫片 ⇒ 主入口直跑会静默零用例"



# --------------------------------------------------------------------------- #
# run_all_tests 的退出码契约垫片（缺了它 ⇒ 主入口起子进程时收集 0 用例 ⇒ FAIL）
# --------------------------------------------------------------------------- #
if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))

# --------------------------------------------------------------------------- #
# 五之二、复核与收尾段的「原因不能被冲掉」（§210 · 为变异试点补的判据）
# --------------------------------------------------------------------------- #
# 为什么单独立一组：`align_weather_date` 在 302 行写下「写完了但重算失败」之后**继续**往下复核，
# 复核失败那两行用的是 `(out.get("reason") or "") + " …"` —— 变异成 `and` 之后，
# 「已有原因」会被**整段丢掉**（只留后面那句）。而 §186 写这段时留了注释「必须追加而不是覆盖，
# 上面若已记过重算失败，那条更靠近根因」⇒ 这条注释所保护的正是变异体踩坏的行为。
# 同理 `apply_after_macro` 里 `str(al.get("reason") or "")` 变 `and` 后会把原因清空、
# 日志里 `% (out["reason"] or al.get("mode"))` 变 `and` 后会把给人看的根因换成 None。


def test_align_keeps_recalc_note_when_recheck_cannot_find_sheet(monkeypatch):
    """重算失败 + 复核认不出天气表 ⇒ 两段原因**都要在**（追加语义，不是覆盖）。"""
    from monitor_tool.core import weather_align as wa

    class _NoRecalc(FApp):
        def Calculate(self):  # noqa: N802
            raise RuntimeError("RPC 忙")

    bk = book_chain()
    real = wa._find_weather_sheet
    seen = {"n": 0}

    def _flaky(ctx):
        seen["n"] += 1
        return None if seen["n"] > 1 else real(ctx)

    monkeypatch.setattr(wa, "_find_weather_sheet", _flaky)
    res = wa.align_weather_date(FCtx(bk, _NoRecalc(bk)), D(2026, 11, 3))
    assert not res["changed"], res
    assert "重算失败" in res["reason"], res       # 变体（and）会把这段整段丢掉
    assert "认不出天气表" in res["reason"], res   # 新加这段也必须带上


def test_align_keeps_recalc_note_when_recheck_raises(monkeypatch):
    """同上，但复核那一步是**抛异常** —— 原因仍然必须是两段拼接，且不得把异常抛给调用方。"""
    from monitor_tool.core import weather_align as wa

    class _NoRecalc(FApp):
        def Calculate(self):  # noqa: N802
            raise RuntimeError("COM 断开")

    bk = book_chain()
    real = wa._find_weather_sheet
    seen = {"n": 0}

    def _boom(ctx):
        seen["n"] += 1
        if seen["n"] > 1:
            raise RuntimeError("服务端不可用")
        return real(ctx)

    monkeypatch.setattr(wa, "_find_weather_sheet", _boom)
    res = wa.align_weather_date(FCtx(bk, _NoRecalc(bk)), D(2026, 11, 3))
    assert not res["changed"], res
    assert "重算失败" in res["reason"] and "复核读回失败" in res["reason"], res


def test_apply_after_macro_carries_align_reason_into_result_and_log():
    """对齐未生效时，`apply_after_macro` 必须把**具体原因**带进返回值与日志。

    两个变异体分别把 `al.get("reason") or ""` 换成 `and`（结果清空）与
    `% (out["reason"] or al.get("mode"))` 换成 `and`（日志里换成 mode/None）⇒
    这一条同时断**返回值**与**日志文本**，两头都跑不掉。
    """
    from monitor_tool.core.weather_align import apply_after_macro

    class _NoRecalc(FApp):
        def Calculate(self):  # noqa: N802 - MANUAL 计算模式：重算空转（真机病灶形状）
            self.calculate_calls += 1

    bk = book_chain(cur=D(2026, 11, 3), last=D(2026, 11, 2))
    v = bk.Worksheets("垂直位移")
    v.write(1, 2, D(2026, 11, 1))
    v.write(1, 3, D(2026, 11, 3))
    logs: list[str] = []
    says: list[str] = []
    out = apply_after_macro(FCtx(bk, _NoRecalc(bk)), refresh=None,
                            say=says.append, log=logs.append)
    assert out["aligned"] is False, out
    assert out["reason"] and "仍不等" in out["reason"], out
    assert any("仍不等" in m for m in logs), ("日志里看不到根因：" + repr(logs))


# ============ §293：软件侧接管在场时「宏后重取」该不该跑（决策表） ============
def test_refresh_decision_table():
    """决策表：没有接管 ⇒ 走宏；接管在场且还没判 ⇒ 跳过；接管在场且判失败 ⇒ 回落。

    这一格是"省 4.6s"与"不静默旧值"的分界，四个输入格逐个钉住：
    改错任意一格，要么白跑一次取数，要么在软件侧失败时把上一期的天气当本期。
    """
    from monitor_tool.core.weather_post import weather_refresh_decision as dec

    assert dec(software_takeover=False, weather_ok=None) == "macro"
    assert dec(software_takeover=False, weather_ok=False) == "macro"
    assert dec(software_takeover=True, weather_ok=None) == "skip", \
        "还没判（None）不算失败 —— 不许因为没读到就多跑一次约 5s 的宏"
    assert dec(software_takeover=True, weather_ok=True) == "skip"
    assert dec(software_takeover=True, weather_ok=False) == "fallback", \
        "软件侧没取到 ⇒ 必须回落宏重取，否则天气栏留着上一期的值"


def test_refresh_none_means_someone_else_fetches():
    """`refresh=None` ⇒ 只对齐、不调宏，**且文案不许说「重取天气」**（日志要与动作一致）。"""
    from monitor_tool.core.weather_align import apply_after_macro

    bk = book_chain(cur=D(2026, 11, 4), last=D(2026, 11, 3))
    v = bk.Worksheets("垂直位移")
    v.write(1, 2, D(2026, 11, 1))
    v.write(1, 3, D(2026, 11, 4))
    logs: list[str] = []
    says: list[str] = []
    out = apply_after_macro(FCtx(bk, FApp(bk)), refresh=None,
                            say=says.append, log=logs.append)
    assert out["aligned"] is True, out
    assert out["refreshed"] is False, "传 None 时不许声称刷新过"
    assert any("软件侧接管" in s for s in says), ("文案未随动作变化：" + repr(says))
    assert not any("重取天气" in s for s in says), ("文案与实际动作矛盾：" + repr(says))


# ============ §293：宏后天气整段（run_post_macro_weather）的行为判据 ============
#
# 为什么要补这一段（CI 增量覆盖率抓出来的真缺口）：`weather_post` 是 §293 新模块，
# 而此前只有**决策表**与 `apply_after_macro` 被直接测过 —— `run_post_macro_weather` /
# `read_weather_verdict` / `_takeover` / `_sync_back` 四个函数的**函数体一行都没被执行**。
# 也就是说「宏后天气照旧收尾」这件事，本地全绿但**没有任何判据**顶着它
# （守卫是绿的，但不是"被守住"）。
#
# 形态：全部用桩替身（不碰 COM / 不联网），断言打在**返回值 + 日志/文案**上：
#   · 谁该被调、谁不该被调（跳过宏 / 回落宏 / 只对齐）；
#   · 每个阶段抛异常 ⇒ 主流程不许挂，但**必须留痕**（本仓"降级必留痕"口径）；
#   · `weather_ok` 的三态（True / False / None）怎么流进结果。
import types  # noqa: E402


class _Res:
    """假 result：只有天气两个字段（`run_single` 里真正被读写的就这两个）。"""

    def __init__(self, weather_ok=None):
        self.weather_ok = weather_ok
        self.weather_note = None


class _PostCtx:
    """假 ctx：只提供 `run_post_macro_weather` 真正会摸到的那些属性。"""

    def __init__(self, fetch=None, weather_ok=None):
        self.wb = None
        self.app = None
        self.template_path = "假模板.xlsm"
        self.main_hwnd = None
        self.pids = set()
        self.hooks = types.SimpleNamespace(sleep=lambda _s: None)
        self.result = _Res(weather_ok)
        self.weather_fetch = fetch


def _wp():
    from monitor_tool.core import weather_post

    return weather_post


def _patch(monkeypatch, name, fake):
    monkeypatch.setattr(_wp(), name, fake)


def _record_calls(monkeypatch, *, aligned=True, refreshed=False):
    """把 apply_after_macro 换成记录器 ⇒ 能看见它拿到的 `refresh` 是谁。"""
    seen = {}

    def fake_apply(ctx, *, safe_op=None, main_hwnd=None, pid_set=None,
                   refresh=None, say=None, log=None):
        seen["ctx"] = ctx
        seen["refresh"] = refresh
        seen["safe_op"] = safe_op
        return {"aligned": aligned, "refreshed": refreshed}

    _patch(monkeypatch, "apply_after_macro", fake_apply)
    return seen


def test_post_macro_skips_macro_refetch_when_software_takes_over(monkeypatch):
    """接管在场 ⇒ 交给 `apply_after_macro` 的 `refresh` 必须是 **None**（这才是省下的 4.6s）。"""
    says, logs = [], []
    seen = _record_calls(monkeypatch)
    monkeypatch.setattr(_wp(), "_takeover", lambda *a, **k: None)
    monkeypatch.setattr(_wp(), "_sync_back", lambda *a, **k: None)
    monkeypatch.setattr(_wp(), "read_weather_verdict", lambda *a, **k: (True, None))

    ctx = _PostCtx(fetch=lambda _d: ({"气温": "1°C"}, "OK"))
    out = _wp().run_post_macro_weather(ctx, say=says.append, log=logs.append)

    assert out["decision"] == "skip", out
    assert out["fallback"] is False, out
    assert out["aligned"] is True and out["refreshed"] is False, out
    assert out["weather_ok"] is True, out
    assert seen["refresh"] is None, "接管在场却仍把宏重取挂上去 ⇒ 那 4.6s 又白花了"
    assert any("跳过宏重取" in m for m in logs), logs


def test_post_macro_wires_macro_refetch_when_no_takeover(monkeypatch):
    """没有软件侧接管 ⇒ 宏重取是**唯一**取数通道，必须挂上去且用的就是注入的回调。"""
    seen = _record_calls(monkeypatch)
    monkeypatch.setattr(_wp(), "_takeover", lambda *a, **k: None)
    monkeypatch.setattr(_wp(), "_sync_back", lambda *a, **k: None)
    monkeypatch.setattr(_wp(), "read_weather_verdict", lambda *a, **k: (True, None))
    calls = []

    def refresh(_ctx):
        calls.append(_ctx)
        return True

    ctx = _PostCtx(fetch=None)
    out = _wp().run_post_macro_weather(ctx, refresh_macro=refresh,
                                       say=lambda _m: None, log=lambda _m: None)

    assert out["decision"] == "macro", out
    assert seen["refresh"] is not None, "没有接管时却不重取 ⇒ 天气栏没人管了"
    assert seen["refresh"]() is True, "注入的回调没被原样接上"
    assert calls == [ctx], "回调拿到的不是这个 ctx"


def test_post_macro_falls_back_to_macro_when_software_failed(monkeypatch):
    """软件侧判失败 ⇒ 回落跑一次宏重取，并**重新复核**（降级路径不许丢）。"""
    _record_calls(monkeypatch)
    monkeypatch.setattr(_wp(), "_takeover", lambda *a, **k: None)
    monkeypatch.setattr(_wp(), "_sync_back", lambda *a, **k: None)
    verdicts = iter([(False, "天气为 N/A"), (True, None)])
    reads = []

    def fake_verdict(_ctx, *, say=None, log=None):
        reads.append(1)
        return next(verdicts)

    monkeypatch.setattr(_wp(), "read_weather_verdict", fake_verdict)
    ran = []

    def refresh(_ctx):
        ran.append(1)
        return True

    ctx = _PostCtx(fetch=lambda _d: ({}, "网络不通"))
    out = _wp().run_post_macro_weather(ctx, refresh_macro=refresh,
                                       say=lambda _m: None, log=lambda _m: None)

    assert out["decision"] == "skip", "第一格决策仍是跳过（那时还没判）"
    assert out["fallback"] is True, "判失败却没有回落 ⇒ 天气栏会留着上一期的值"
    assert len(ran) == 1, ran
    assert len(reads) == 2, "回落之后必须再复核一次（否则 weather_ok 停在旧的 False）"
    assert out["weather_ok"] is True, out


def test_post_macro_does_not_fall_back_when_verdict_unreadable(monkeypatch):
    """复核读不到（None）≠ 失败 ⇒ **不许**多跑一次约 5s 的宏。"""
    _record_calls(monkeypatch)
    monkeypatch.setattr(_wp(), "_takeover", lambda *a, **k: None)
    monkeypatch.setattr(_wp(), "_sync_back", lambda *a, **k: None)
    monkeypatch.setattr(_wp(), "read_weather_verdict", lambda *a, **k: (None, None))
    ran = []
    ctx = _PostCtx(fetch=lambda _d: ({}, "无数据"))
    out = _wp().run_post_macro_weather(
        ctx, refresh_macro=lambda _c: ran.append(1) or True,
        say=lambda _m: None, log=lambda _m: None)
    assert out["fallback"] is False, out
    assert ran == [], "读不到当失败 ⇒ 白白多花一次取数"
    assert out["weather_ok"] is None, out


def test_post_macro_swallows_align_failure_but_leaves_trace(monkeypatch):
    """对齐阶段抛异常 ⇒ 不往上抛，但必须留痕；后续阶段照旧执行。"""
    def boom(*_a, **_k):
        raise RuntimeError("假故障")

    _patch(monkeypatch, "apply_after_macro", boom)
    patched = []
    monkeypatch.setattr(_wp(), "_takeover", lambda *a, **k: patched.append("takeover"))
    monkeypatch.setattr(_wp(), "_sync_back", lambda *a, **k: patched.append("sync"))
    monkeypatch.setattr(_wp(), "read_weather_verdict", lambda *a, **k: (True, None))
    logs = []
    ctx = _PostCtx(fetch=lambda _d: ({}, "x"))
    out = _wp().run_post_macro_weather(ctx, say=lambda _m: None, log=logs.append)
    assert out["aligned"] is False and out["refreshed"] is False, out
    assert patched == ["takeover", "sync"], "一个阶段失败不许把后面的阶段一起丢掉"
    assert any("天气日期对齐阶段异常" in m for m in logs), logs


def test_read_weather_verdict_survives_broken_callbacks(monkeypatch):
    """复核环节的回调（打印/写盘）自己坏了，也不许把"复核"变成异常。

    ⚠ 已知边界（如实登记，不装作没有）：`run_post_macro_weather` **顶层**那几处
    `_say/_log` 是直调的（与主链其余部分同一形态 —— `say=print` / `log=_diskLog`
    在 exe 里不抛），回调抛异常会往上冒。要不要给整条链统一包一层"绝不抛"的回调壳
    属**跨模块口径**，不在本轮范围（本轮只做性能，行为逐字不变）。
    """
    _patch(monkeypatch, "detect_weather_sheet", lambda _wb: "天气")
    _patch(monkeypatch, "_com_row", lambda _s, _r, _n: ["头"])
    _patch(monkeypatch, "weather_conclusion", lambda _h, _r: {"ok": False, "message": "N/A"})
    wb = types.SimpleNamespace(
        Worksheets=lambda _n: types.SimpleNamespace(
            UsedRange=types.SimpleNamespace(Columns=types.SimpleNamespace(Count=10))))
    ctx = _PostCtx()
    ctx.wb = wb

    def boom(_m):
        raise RuntimeError("回调坏了")

    ok, msg = _wp().read_weather_verdict(ctx, say=boom, log=boom)
    assert (ok, msg) == (False, "N/A"), (ok, msg)


def test_read_weather_verdict_no_sheet_means_unreadable(monkeypatch):
    """没有天气表 ⇒ 返回 (None, None)，**不许**猜一个 True 出来。"""
    _patch(monkeypatch, "detect_weather_sheet", lambda _wb: "")
    ok, msg = _wp().read_weather_verdict(_PostCtx())
    assert ok is None and msg is None


def test_read_weather_verdict_reads_conclusion_and_says_it(monkeypatch):
    """复核读的是宏写的结论列；有 message 时**同时**进返回值与文案（用户能看见）。"""
    wb = types.SimpleNamespace(
        Worksheets=lambda _n: types.SimpleNamespace(
            UsedRange=types.SimpleNamespace(Columns=types.SimpleNamespace(Count=10))))
    _patch(monkeypatch, "detect_weather_sheet", lambda _wb: "天气")
    _patch(monkeypatch, "_com_row", lambda _s, _r, _n: ["头"])
    _patch(monkeypatch, "weather_conclusion",
           lambda _h, _r: {"ok": True, "message": "OK(SOFTWARE)"})
    ctx = _PostCtx()
    ctx.wb = wb
    says = []
    ok, msg = _wp().read_weather_verdict(ctx, say=says.append, log=lambda _m: None)
    assert (ok, msg) == (True, "OK(SOFTWARE)"), (ok, msg)
    assert says == ["! OK(SOFTWARE)"], says


def test_read_weather_verdict_logs_when_reading_explodes(monkeypatch):
    """读盘炸了 ⇒ (None, None) + 留痕（"读不到"绝不能被当"取到了"）。"""
    def boom(_wb):
        raise RuntimeError("假故障")

    _patch(monkeypatch, "detect_weather_sheet", boom)
    logs = []
    ok, msg = _wp().read_weather_verdict(_PostCtx(), log=logs.append)
    assert (ok, msg) == (None, None)
    assert any("天气复核异常" in m for m in logs), logs


def test_takeover_without_fetcher_is_a_noop():
    """没装取数器（默认关）⇒ 一格不写、也不留噪日志。"""
    logs = []
    _wp()._takeover(_PostCtx(fetch=None), say=lambda _m: None, log=logs.append)
    assert logs == [], logs


def test_takeover_without_current_period_date_keeps_macro_values(monkeypatch):
    """读不到本期日期 ⇒ 不接管，并在日志里说清「保持宏的取数结果」。"""
    _patch(monkeypatch, "newest_column_date", lambda _ctx: None)
    logs = []
    _wp()._takeover(_PostCtx(fetch=lambda _d: ({"气温": "1"}, "OK")),
                    say=lambda _m: None, log=logs.append)
    assert any("读不到本期新增列日期" in m for m in logs), logs


def test_takeover_with_empty_payload_writes_nothing(monkeypatch):
    """取数回来是空 ⇒ 一格不写（**不拿上一期旧值冒充本期**），日志要说原因。"""
    _patch(monkeypatch, "newest_column_date", lambda _ctx: D(2026, 11, 9))
    logs = []
    _wp()._takeover(_PostCtx(fetch=lambda _d: ({}, "网络不通")),
                    say=lambda _m: None, log=logs.append)
    assert any("一格不写" in m and "网络不通" in m for m in logs), logs


def test_takeover_writes_plan_and_reports_skips_and_formula_loss(monkeypatch):
    """正常接管：写 18 格；计划里被跳过的条目与「覆盖了公式」都要留痕（可还原）。"""
    _patch(monkeypatch, "newest_column_date", lambda _ctx: D(2026, 11, 9))
    _patch(monkeypatch, "_weather_plan_write",
           lambda _ctx, _t: {"skipped": ["s1", "s2", "s3", "s4"]})
    says = []

    def fake_apply(_ctx, _plan, *, say=None, log=None):
        return {"written": 18, "skipped": ["k1", "k2"], "overwrote_formulas": ["E3", "E4"]}

    _patch(monkeypatch, "_weather_apply_write", fake_apply)
    logs = []
    _wp()._takeover(_PostCtx(fetch=lambda _d: ({"气温": "1"}, "OK")),
                    say=says.append, log=logs.append)
    assert any("写 18 格" in m for m in logs), logs
    assert sum("天气接管计划" in m for m in logs) == 3, ("计划跳过只报前 3 条：" + repr(logs))
    assert any("覆盖了公式" in m for m in logs), logs


def test_takeover_exception_is_logged_not_raised(monkeypatch):
    """接管阶段炸了 ⇒ 只留痕（后面还有回写/复核两道闸），不许把整轮带崩。"""
    def boom(_ctx):
        raise RuntimeError("假故障")

    _patch(monkeypatch, "newest_column_date", boom)
    logs = []
    _wp()._takeover(_PostCtx(fetch=lambda _d: ({}, "x")), say=lambda _m: None, log=logs.append)
    assert any("天气接管阶段异常" in m for m in logs), logs


def test_sync_back_reports_user_visible_row(monkeypatch):
    """兜底回写生效 ⇒ 明确说出「哪张表 → 哪张表、几格」（报告上天气不再为空）。"""
    _patch(monkeypatch, "sync_weather_row",
           lambda _ctx: {"written": 3, "source": "A", "target": "B"})
    says = []
    ctx = _PostCtx()
    _wp()._sync_back(ctx, say=says.append, log=lambda _m: None)
    assert any("天气回写" in s and "3 格" in s for s in says), says
    assert ctx.result.weather_ok is None, "没判过的格子不许被顺手写成 True"


def test_sync_back_turns_placeholders_into_failure(monkeypatch):
    """宏写的 `N/A` 占位符**不是**真数据 ⇒ weather_ok=False + 给用户一句人话。"""
    _patch(monkeypatch, "sync_weather_row",
           lambda _ctx: {"written": 1, "placeholders": True, "message": "天气为 N/A"})
    says = []
    ctx = _PostCtx()
    _wp()._sync_back(ctx, say=says.append, log=lambda _m: None)
    assert ctx.result.weather_ok is False, ctx.result.weather_ok
    assert ctx.result.weather_note == "天气为 N/A", ctx.result.weather_note
    assert any("N/A" in s for s in says), says


def test_sync_back_marked_checked_sets_ok(monkeypatch):
    """回写侧报「核过了」⇒ weather_ok=True（这是唯一能把 None 抬成 True 的入口）。"""
    _patch(monkeypatch, "sync_weather_row", lambda _ctx: {"written": 1, "checked": True})
    ctx = _PostCtx()
    _wp()._sync_back(ctx, say=lambda _m: None, log=lambda _m: None)
    assert ctx.result.weather_ok is True


def test_sync_back_logs_skips_and_survives_exception(monkeypatch):
    """跳过条目最多报 2 条（不刷屏），异常只留痕。"""
    _patch(monkeypatch, "sync_weather_row",
           lambda _ctx: {"written": 0, "skipped": ["a", "b", "c"]})
    logs = []
    _wp()._sync_back(_PostCtx(), say=lambda _m: None, log=logs.append)
    assert sum("天气回写" in m for m in logs) == 2, logs

    def boom(_ctx):
        raise RuntimeError("假故障")

    _patch(monkeypatch, "sync_weather_row", boom)
    logs2 = []
    _wp()._sync_back(_PostCtx(), say=lambda _m: None, log=logs2.append)
    assert any("天气回写阶段异常" in m for m in logs2), logs2


def test_refresh_weather_macro_goes_through_robust_runner(monkeypatch):
    """宏重取必须走 `run_macro_robust`（带看门狗 / 弹窗消纳），不许直接 `app.Run`。"""
    seen = {}

    def fake_robust(app, wb, tpl, macro, hwnd, pids, *, sleep=None):
        seen.update({"tpl": tpl, "macro": macro, "pids": pids, "sleep": sleep})
        return True

    _patch(monkeypatch, "run_macro_robust", fake_robust)
    ctx = _PostCtx()
    ctx.app, ctx.wb = object(), object()
    assert _wp()._refresh_weather_macro(ctx) is True
    assert seen["tpl"] == ctx.template_path and seen["pids"] is ctx.pids, seen
    assert seen["macro"] == _wp().WEATHER_REFRESH_MACRO, seen


# --------------------------------------------------------------------------- #
# §300 B2：天气表定位缓存（默认关）—— 命中才缓存 / 宏边界必须失效 / 负结果不缓存
# --------------------------------------------------------------------------- #
class _B2Sheets:
    def __init__(self, sheet):
        self._s = sheet
        self.Count = 1

    def __call__(self, key):
        return self._s


class _B2Book:
    def __init__(self, sheet):
        self.Worksheets = _B2Sheets(sheet)


class _B2Ctx:
    def __init__(self, sheet):
        self.wb = _B2Book(sheet)


def _b2_sheet(header, scans):
    """假工作表：每次整行指纹读都记一次（用来数「扫了几遍」）。"""
    class _UsedCols:
        Count = len(header)

    class _Used:
        Column = 1
        Columns = _UsedCols()

    class _Rng:
        @property
        def Value2(self):  # noqa: N802
            scans.append(1)
            return [list(header)]

    class _Sheet:
        Name = "天气查询"
        UsedRange = _Used()

        def Cells(self, r, c):  # noqa: N802
            return (r, c)

        def Range(self, a, b):  # noqa: N802
            return _Rng()

    return _Sheet()


def test_b2_cache_halves_scans_only_when_switch_on(monkeypatch):
    """开关关 ⇒ 每次都扫；开 ⇒ 同一 ctx/wb 只扫一次，且返回值逐字相同。"""
    from monitor_tool.core import weather_sync as wsync
    monkeypatch.delenv("MONITOR_PERF_OPTS", raising=False)
    wsync.invalidate_weather_sheet_cache(None)
    good = ["城市", "气温", "天气", "风速"]

    off_scans: list = []
    off_ctx = _B2Ctx(_b2_sheet(good, off_scans))
    a = wsync._find_weather_sheet(off_ctx)
    b = wsync._find_weather_sheet(off_ctx)
    assert a == b and len(off_scans) == 2, "开关关 ⇒ 逐字等价（每次都真扫）"

    monkeypatch.setenv("MONITOR_PERF_OPTS", "b2")
    on_scans: list = []
    on_ctx = _B2Ctx(_b2_sheet(good, on_scans))
    c = wsync._find_weather_sheet(on_ctx)
    d = wsync._find_weather_sheet(on_ctx)
    assert c == d and len(on_scans) == 1, "开关开 ⇒ 第二次必须命中缓存"


def test_b2_invalidation_forces_rescan_and_negative_is_never_cached(monkeypatch):
    """宏后必须失效（插列改 ncol）；「认不出」不许缓存成「没有」。"""
    from monitor_tool.core import weather_sync as wsync
    monkeypatch.setenv("MONITOR_PERF_OPTS", "b2")
    wsync.invalidate_weather_sheet_cache(None)

    scans: list = []
    ctx = _B2Ctx(_b2_sheet(["城市", "气温"], scans))
    assert wsync._find_weather_sheet(ctx) is not None
    wsync.invalidate_weather_sheet_cache(ctx)
    assert wsync._find_weather_sheet(ctx) is not None
    assert len(scans) == 2, "宏边界失效后必须重扫（否则 ncol 是旧的）"

    bad_scans: list = []
    bad_ctx = _B2Ctx(_b2_sheet(["点号", "日期"], bad_scans))
    assert wsync._find_weather_sheet(bad_ctx) is None
    assert wsync._find_weather_sheet(bad_ctx) is None
    assert len(bad_scans) == 2, "负结果绝不缓存：下次也许能认出来"


def test_serial_date_exact_bounds_are_rejected():
    """序列号恰好等于区间端点也要拒绝（`<`，不是 `<=`）。"""
    from monitor_tool.core.date_conv import DATE_SERIAL_MAX, DATE_SERIAL_MIN, serial_date
    assert serial_date(DATE_SERIAL_MIN) is None
    assert serial_date(DATE_SERIAL_MAX) is None
    assert serial_date(float(DATE_SERIAL_MIN)) is None
