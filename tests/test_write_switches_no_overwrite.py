# -*- coding: utf-8 -*-
"""_write_sheet_switches 缺失开关追加「不覆盖 B 列备注行」回归测试（F6 修复守卫）。

背景：2026-08-30 的 _last_row 修复统一了「A、B 两列末行取最大」的扫描口径，但
_write_sheet_switches 在「缺失开关需追加」分支里，又把追加基准 maxr 覆盖回「仅 A 列
End(xlUp)」。当配置表存在「A 空、B 有值」的备注/说明行位于 A 列末行之下（或无开关区时
位于 A 列末行之下）时，COM 路径会把新开关区块/标记写在该备注行之上，静默覆盖 B 列数据——
与 F4(_sync_config) 同源的末行口径不对称缺陷。openpyxl 端 save_full_config 用 ws.max_row
（全列）则无此问题，两边不对称。

本测试用无 WPS 依赖的 fake COM Worksheet 验证两条追加分支：
  * 无开关区：新建区块落在 B 列末行之下，不覆盖其 B 值；
  * 有开关区且备注行紧贴区块末尾：Insert 把备注行下移，新开关写其后，备注保留。
任一回归（把 maxr 改回 A 列-only）都会让 B 列备注被覆盖而使本测试判红。

2026-10-07 迁 pytest（R1 第六批 · 计数型）
-------------------------------------------
原为 `_harness._ok/_bad` 计数式：有 `test_*` 函数、**零 assert**，pytest 路径恒真。

* 4 条 base 全部保留为 assert msg；PASS 文案保留为 docstring 里的字符串，
  **刻意不写成 `assert True, ...`**（恒真断言）。
* 原「检查失败即 `_bad(...)` + return」改为 assert（原来 return 后不再走后续检查）。
"""
import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (_ROOT, os.path.join(_ROOT, "src"),
           os.path.dirname(os.path.abspath(__file__))):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import pytest  # noqa: E402


class _Rows:
    """ws.Rows：支持 .Count 与 Rows("a:b") 范围 Insert（行下移）。"""
    def __init__(self, ws, n=1000):
        self._ws = ws
        self.Count = n

    def __call__(self, spec):
        a, b = str(spec).split(":")
        return _RowRange(self._ws, int(a), int(b))


class _RowHolder:
    def __init__(self, row):
        self.Row = row


class _Cell:
    def __init__(self, ws, r, c):
        self._ws, self._r, self._c = ws, r, c

    @property
    def Value2(self):
        return self._ws._grid.get((self._r, self._c))

    @Value2.setter
    def Value2(self, v):
        self._ws._grid[(self._r, self._c)] = v

    def End(self, _direction):
        return _RowHolder(self._ws._last_in_col(self._c))


class _RowRange:
    def __init__(self, ws, a, b):
        self._ws, self._a, self._b = ws, a, b

    def Insert(self):
        self._ws._shift_down(self._a, self._b)


class _FakeWS:
    """fake COM Worksheet：内存网格 + Rows.Count + Cells(r,c) + Rows("a:b").Insert()。"""
    def __init__(self, grid):
        self._grid = dict(grid)

    @property
    def Rows(self):
        return _Rows(self)

    def Cells(self, r, c):
        return _Cell(self, r, c)

    def _last_in_col(self, c):
        rows = [r for (r, cc) in self._grid
                if cc == c and self._grid[(r, cc)] not in (None, "")]
        return max(rows) if rows else 0

    def _shift_down(self, a, b):
        shift = b - a + 1
        new_grid = {}
        for (r, c), v in self._grid.items():
            new_grid[(r + shift, c) if r >= a else (r, c)] = v
        self._grid = new_grid


def test_no_section_new_block_below_b_notes():
    """无开关区时，新建区块必须落在 B 列备注行之下，不覆盖其 B 值。

    PASS 文案（迁移前 `_ok` 记录）：
        无开关区·新建区块落在 B 列末行之下(标记行 11)
    """
    from monitor_tool.core.sheet_sync import _write_sheet_switches
    # A 列键 1~5；第 10 行 A 空、B 有值（备注行，位于 A 列末行 5 之下）
    grid = {(r, 1): "K%d" % r for r in range(1, 6)}
    for r in range(1, 6):
        grid[(r, 2)] = "V%d" % r
    grid[(10, 2)] = "NOTE"  # A 空、B 有值
    ws = _FakeWS(grid)
    _write_sheet_switches(ws, {"NEW_SHEET": True})
    # 关键断言：第 10 行 B 列备注必须原样保留
    assert ws._grid.get((10, 2)) == "NOTE", "无开关区·新建区块不覆盖 B 列备注"
    # 新区块标记(+开关)应落在第 10 行之下（A 列末行 5、B 列末行 10 → 基准 11）
    # 标记写入时带 "'" 文本前缀强制按文本，故用 "===" in 判定而非 startswith
    marker_row = None
    for r in range(11, 20):
        if "===" in str(ws._grid.get((r, 1), "")):
            marker_row = r
            break
    ok = (marker_row == 11 and ws._grid.get((12, 1)) == "NEW_SHEET"
          and ws._grid.get((12, 2)) == "true")
    assert ok, "无开关区·新建区块落在 B 列末行之下"    # 局部带 marker_row/网格


def test_section_exists_insert_shifts_b_notes():
    """有开关区且备注行紧贴区块末尾时，Insert 把备注下移，新开关写其后、备注保留。

    PASS 文案（迁移前 `_ok` 记录）：
        有开关区·新开关写于区块末尾、备注经 Insert 保留于其下
    """
    from monitor_tool.core.sheet_sync import _write_sheet_switches
    from monitor_tool.wps.wps_automation import SWITCH_KEYWORD
    # 第 5 行 === SWITCH ===（含真实 SWITCH_KEYWORD，方被识别为开关区）；
    # 第 6 行已有开关 OLD(true)；第 7 行 A 空、B 有值（备注，紧贴区块末尾）
    grid = {
        (5, 1): "=== %s ===" % SWITCH_KEYWORD,
        (6, 1): "OLD", (6, 2): "true",
        (7, 2): "NOTE",  # A 空、B 有值，紧贴区块末尾
    }
    ws = _FakeWS(grid)
    _write_sheet_switches(ws, {"NEW": True})
    # 修复后：maxr=_last_row=7 (>section_end_row 6) → Insert 1 行，备注下移到第 8 行
    assert ws._grid.get((8, 2)) == "NOTE", "有开关区·备注行经 Insert 下移保留"
    assert (ws._grid.get((7, 1)) == "NEW"
            and ws._grid.get((7, 2)) == "true"), "有开关区·新开关写于区块末尾"


# ---------------------------------------------------------------------------
# run_all_tests 的退出码契约垫片。
# ⚠ 删掉这段 = 门禁静默失效：`run_all_tests.run_one()` 以子进程跑本脚本并取退出码。
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))

# ---------------------------------------------------------------------------
# §401：sheet_sync 的开关同步 / 适配器 / 宏稳健壳（算子级变异首跑 9/31，22 个存活体）
# 说明：上面两个用例只覆盖 _write_sheet_switches 的两条追加分支；本模块其余判据
# （末行口径、开关统计、写入规划、配置同步、静默模式、宏名变体）此前**一条都没有**。
# ---------------------------------------------------------------------------
class _OpxCell:
    """fake openpyxl Cell：.value / .data_type。"""

    def __init__(self, value=None):
        self.value = value
        self.data_type = "n"


class _OpxWS:
    """fake openpyxl Worksheet：.cell(row,column,value) + .max_row。"""

    def __init__(self, grid):
        self._grid = dict(grid)
        self.max_row = max([r for (r, _c) in self._grid], default=1)

    def cell(self, row, column, value=None):
        key = (row, column)
        if value is not None:
            self._grid[key] = value
            self.max_row = max(self.max_row, row)
            return _OpxCell(value)
        return _OpxCell(self._grid.get(key))


def test_last_row_takes_max_across_columns_not_last_read():
    """末行必须取 A、B 两列的**最大值**，不是"最后读到的那个"，也不能退化成 0。

    缺陷背景（§401 存活体 bool-001 / cmp-002）：
      · ``if isinstance(r, int) and r > best:`` 的 ``and`` 写成 ``or`` ⇒ 每列都无条件覆盖
        ⇒ 末行变成**B 列**的末行（当 B 列比 A 列短时末行偏小 ⇒ 追加会覆盖 B 列备注行，
        正是 F4/F6 两次修过的同一个坑）；
      · ``return best if best > 0 else 200`` 写成 ``>=`` ⇒ 整表从未用过时返回 **0**
        ⇒ 调用方按 0 行扫描 ⇒ 开关一个都不写、静默模式也补不上（没有任何报错）。
    """
    from monitor_tool.core.sheet_sync import _last_row

    ws = _FakeWS({**{(r, 1): "K%d" % r for r in range(1, 11)}, (3, 2): "v"})
    assert _last_row(ws) == 10, (
        "A 列末行 10、B 列末行 3 ⇒ 必须取 10；实际=%r" % (_last_row(ws),))
    assert _last_row(_FakeWS({})) == 200, "整表为空时必须兜底 200，不许返回 0"


def test_count_enabled_switches_counts_blank_value_as_enabled():
    """开关统计：**有键无值算启用**，``false`` 不算，条目数含全部开关行。

    缺陷背景（§401 存活体 cmp-005 / cmp-006）：
      · ``if v is None:`` 写成 ``is not None`` ⇒ 有键无值（读取端口径：= 启用）被漏计，
        本来"全开"的配置被算成"部分关闭"，自检据此刷「未启用任何工作表」的假告警；
      · ``== "true"`` 写成 ``!=`` ⇒ 启用的不算、**关闭的反而算**
        —— 告警从"误报"变成"漏报"，真全关时一句提示都没有。
    """
    from monitor_tool.core.constants import SWITCH_KEYWORD
    from monitor_tool.core.sheet_sync import _count_enabled_switches

    # ⚠ 样本必须同时含「空值」「true」「false」三种。只放 true/false 时，
    #   `is None`→`is not None` 与 `== "true"`→`!=` 两种变异会算出**同一个数**
    #   而恰好等于正确值（本轮首版就是这么漏杀的）。
    # ⚠ 三种样本的数量必须**两两不等**（空值数 b / true 数 t / false 数 f：
    #   原实现计 b+t，`is None`→`is not None` 计 t+f，`== "true"`→`!=` 计 b+f）。
    #   只有 b≠f 且 t≠f 时三个数才互不相同 —— 本轮两版样本先后因 b≠t、f=t 而漏杀。
    grid = {
        (1, 1): "=== %s ===" % SWITCH_KEYWORD,
        (2, 1): "ON_TRUE", (2, 2): "true",
        (3, 1): "ON_BLANK_A",                    # 有键无值 ⇒ 启用
        (4, 1): "ON_BLANK_B",                    # 有键无值 ⇒ 启用
        (5, 1): "OFF_1", (5, 2): "false",
        (6, 1): "OFF_2", (6, 2): "false",
        (7, 1): "OFF_3", (7, 2): "false",
    }
    got = _count_enabled_switches(_FakeWS(grid))
    assert got == (3, 6), (
        "启用数应为 3（1 个 true + 2 个空值），条目数 6；实际=%r" % (got,))


def test_plan_switch_writes_flips_only_managed_keys():
    """写入规划：**只翻转 GUI 管理的开关**，未管理的保持原值（不得顺手关掉）。

    缺陷背景（§401 存活体 cmp-007 / cmp-008）：
      · ``if k in managed:`` 写成 ``not in`` ⇒ 配置表里**所有历史开关**都被写成 "false"
        （GUI 不认识的键被静默关闭 ⇒ 那几张表从此不再追加，用户只看到"这几期少表"）；
      · ``"true" if k in enabled else "false"`` 的 ``in`` 写成 ``not in`` ⇒ 开变关、关变开
        （用户点的"启用"落地成"禁用"，界面上却仍显示已勾选）。
    """
    from monitor_tool.core.constants import SWITCH_KEYWORD
    from monitor_tool.core.sheet_sync import _plan_switch_writes

    grid = {
        (1, 1): "=== %s ===" % SWITCH_KEYWORD,
        (2, 1): "A_ON", (2, 2): "false",          # 管理：要开
        (3, 1): "B_OFF", (3, 2): "true",          # 管理：要关
        (4, 1): "C_UNMANAGED", (4, 2): "true",    # 未管理：不许动
    }
    updates, missing, end = _plan_switch_writes(
        lambda r, c: grid.get((r, c)), 4, {"A_ON": True, "B_OFF": False})
    assert updates == [(2, "true"), (3, "false")], (
        "只该出现两个受管开关的翻转；实际=%r" % (updates,))
    assert missing == [], "两个受管键都在表里，missing 必须为空；实际=%r" % (missing,)
    assert end == 4, "区块末行应为最后一条开关行 4；实际=%r" % (end,)


def test_sync_config_updates_existing_and_appends_with_single_marker():
    """配置同步：命中就地更新；**首次追加前只写一条标记行**，后续键紧接其后。

    缺陷背景（§401 存活体 cmp-012 / cmp-013 / not-004）：
      · ``if a is not None and str(a).strip() != "":`` 里 ``is not None`` 写成 ``is``
        或 ``!=`` 写成 ``==`` ⇒ 键映射表**整个反过来** ⇒ 已存在的键一个都认不出
        ⇒ 每次保存都往表尾**重复追加**同一批键（配置表逐次膨胀，读取端取第一个还是最后一个
        取决于实现，用户看到的参数值开始漂移）；
      · ``if not appended_block:`` 删掉 ``not`` ⇒ **每个新增键前都写一条标记行**
        ⇒ 表里出现一串「由 exe 面板补全的配置项」把键值对切开。
    """
    from monitor_tool.core.constants import APPEND_MARKER
    from monitor_tool.core.sheet_sync import _OpxSheet, _sync_config

    ws = _OpxWS({(1, 1): "KEY_A", (1, 2): "old", (2, 1): "KEY_B", (2, 2): "old"})
    updated, appended = _sync_config(
        _OpxSheet(ws), {"KEY_A": "new", "KEY_NEW1": "1", "KEY_NEW2": "2"},
        {"KEY_NEW1": "标签1"})
    # ⚠ 假工作表在**构造时复制**网格 ⇒ 必须从 ws._grid 读回，不能读构造入参
    g = ws._grid
    assert (updated, appended) == (1, 2), (
        "命中 1 条 + 新增 2 条；实际=(%r, %r)" % (updated, appended))
    assert g[(1, 2)] == "new", "已存在的键必须就地更新；实际=%r" % (g[(1, 2)],)
    assert g[(3, 1)] == APPEND_MARKER, "首次追加前写一条标记行；实际=%r" % (g.get((3, 1)),)
    assert (g[(4, 1)], g[(4, 2)], g[(4, 3)]) == ("KEY_NEW1", "1", "标签1"), (
        "新增键/值/标签必须紧接标记行；实际=(%r, %r, %r)"
        % (g.get((4, 1)), g.get((4, 2)), g.get((4, 3))))
    assert g[(5, 1)] == "KEY_NEW2", (
        "第二个新增键必须紧接上一个键（不许再插一条标记行）；实际=%r" % (g.get((5, 1)),))


def test_ensure_silent_mode_hits_exact_key_and_survives_non_text_cells():
    """静默模式：必须命中**名为 SILENT_MODE** 的那一行，且表里有非文本单元格时不许崩。

    缺陷背景（§401 存活体 cmp-016 / bool-006）：
      · ``k.strip() == "SILENT_MODE"`` 写成 ``!=`` ⇒ 命中**第一条不是它的键** ⇒
        把某个正常配置项的值覆盖成 "true"（用户的参数被静默改掉），而 SILENT_MODE 本身
        没被动过 ⇒ 宏照旧弹窗、成串阻塞 COM；
      · ``isinstance(k, str) and k.strip() == ...`` 的 ``and`` 写成 ``or`` ⇒
        遇到数字/空单元格（``isinstance`` 为假）会去 ``.strip()`` ⇒ AttributeError
        从运行期直接抛给调用方，整轮在"确保静默"这一步中断。
    """
    from monitor_tool.core.sheet_sync import _ensure_silent_mode

    ws = _FakeWS({(1, 1): "OTHER", (1, 2): "keep", (2, 1): "SILENT_MODE", (2, 2): "false"})
    row, orig, created = _ensure_silent_mode(ws)
    assert (row, orig, created) == (2, "false", False), (
        "必须命中第 2 行并记下原值；实际=%r" % ((row, orig, created),))
    assert ws._grid[(1, 2)] == "keep", (
        "别的键的值不许被动（实际被改成了 %r）" % (ws._grid[(1, 2)],))
    assert ws._grid[(2, 2)] == "true", "SILENT_MODE 必须置 true"

    numeric = {(1, 1): 123, (2, 1): "SILENT_MODE", (2, 2): "x"}
    assert _ensure_silent_mode(_FakeWS(numeric))[0] == 2, (
        "表里有数字单元格时也必须能找到 SILENT_MODE（不许 AttributeError）")

    missing = {(1, 1): "OTHER", (1, 2): "v"}
    assert _ensure_silent_mode(_FakeWS(missing)) == (2, None, True), (
        "缺键时必须在末尾补建并标 created=True")


def test_is_macro_resolve_error_separates_unresolved_from_execution_failure():
    """只有『宏名未解析』才算可换变体重试；执行期故障绝不能被归进这一类。

    缺陷背景（§401 存活体 cmp-017）：``any(m in s for m in resolve_markers)`` 写成 ``not in``
    ⇒ 判定整个反过来：真正的"宏名不存在"被判成**已执行**（立刻放弃、一次都不重试），
    而 RPC 超时/执行期异常被判成**未执行** ⇒ 换变体重跑同一个写类宏 ⇒ **多追加一列且不可逆**。
    """
    from monitor_tool.core.sheet_sync import _is_macro_resolve_error

    assert _is_macro_resolve_error(RuntimeError("Cannot run the macro 'MF_X'.")) is True
    assert _is_macro_resolve_error(RuntimeError("无法运行宏")) is True
    assert _is_macro_resolve_error(RuntimeError("RPC_E_CALL_REJECTED")) is False, (
        "执行期 COM 故障不得被当成『宏名未解析』（换变体会重复写入）")


def test_macro_robust_stops_immediately_on_execution_failure():
    """执行期异常 ⇒ **一次即停**（只尝试 1 个变体），不许换变体重试。

    缺陷背景（§401 存活体 not-005）：``if not _is_macro_resolve_error(e):`` 删掉 ``not``
    ⇒ 判据反过来：只有"宏名未解析"时才停（那条恰恰是**安全可重试**的），
    其余错误一律继续换变体 ⇒ 一个可能已写盘的宏被反复执行（8 变体 × 2 轮）。
    """
    from monitor_tool.core.sheet_sync import run_macro_robust

    tried = []

    class _App:
        def Run(self, name):  # noqa: N802 - 对齐 COM
            tried.append(name)
            raise RuntimeError("RPC_E_CALL_REJECTED")

    ok = run_macro_robust(_App(), None, "C:/tmp/汇总表.xlsm", "MF_X",
                          main_hwnd=None, sleep=lambda _s: None)
    assert ok is False, "执行期失败必须返回 False"
    assert len(tried) == 1, (
        "执行期异常只许尝试 1 个变体（宏可能已写盘）；实际尝试了 %d 个：%r"
        % (len(tried), tried))


def test_macro_robust_retries_once_after_all_variants_unresolved(capsys):
    """全部变体都"宏名未解析"时，必须**在两轮之间**做一次停顿再重试（不是跑完才停）。

    缺陷背景（§401 存活体 cmp-020）：``if attempt == 0:`` 写成 ``!=`` ⇒ 第一轮结束**不**停顿，
    反而在最后一轮跑完之后再打印「第一次尝试全部失败…」并 `sleep(2)` ——
    两句提示与实际动作错位（用户看到"等待后重试"其实已经结束了），而且首次失败后
    **没有给 WPS 清理弹窗的时间**就进了第二轮，第二轮必然同样失败。
    """
    from monitor_tool.core.sheet_sync import run_macro_robust

    sleeps = []

    class _App:
        def Run(self, name):  # noqa: N802
            raise RuntimeError("Cannot run the macro %s" % name)

    ok = run_macro_robust(_App(), None, "C:/tmp/汇总表.xlsm", "MF_X",
                          main_hwnd=None, sleep=lambda s: sleeps.append(s))
    assert ok is False
    assert 2 in sleeps, "两轮之间必须有一次较长停顿；实际=%r" % (sleeps,)
    assert sleeps.index(2) < 9, (
        "长停顿必须出现在**第一轮结束**（前 8 个变体之后、第二轮之前）；实际位置=%d，序列=%r"
        % (sleeps.index(2), sleeps))
    out = capsys.readouterr().out
    assert out.count("第一次尝试全部失败") == 1, "这句提示只该出现一次"


def test_macro_robust_default_sleep_is_usable(monkeypatch):
    """不传 ``sleep`` 时必须回落到 ``time.sleep``（否则失败路径上 `None(...)` 直接崩）。

    缺陷背景（§401 存活体 cmp-018）：``sleep if sleep is not None else time.sleep``
    写成 ``is`` ⇒ 不传 sleep 时 `_sleep` 变成 **None** ⇒ 第一次失败等待就 TypeError，
    把"宏名没解析"这种普通配置问题变成整轮崩溃（且栈里看不出是等待函数为空）。
    """
    from monitor_tool.core import sheet_sync as ss

    slept = []
    monkeypatch.setattr(ss.time, "sleep", lambda s: slept.append(s))

    class _App:
        def Run(self, name):  # noqa: N802
            raise RuntimeError("Cannot run the macro %s" % name)

    ok = ss.run_macro_robust(_App(), None, "C:/tmp/汇总表.xlsm", "MF_X", main_hwnd=None)
    assert ok is False
    assert slept, "默认 sleep 必须真的被调用（否则说明回落成了 None）"


def test_macro_variants_drop_ambiguity_prone_forms(capsys):
    """文件名含「'」或「!」时**不得**使用 ``'名'!宏`` 限定语法（会产生解析歧义）。

    缺陷背景（§401 存活体 cmp-019）：``any(ch in workbook_name for ch in "'!")``
    写成 ``not in`` ⇒ 判定反过来：歧义文件名走"正常"变体表（前 4 个全是限定式，
    每个都会被误判成"宏名未解析"而空转），而正常文件名反而退到裸宏名
    ⇒ **活动簿不是目标簿时宏跑错文件**（写进别人的表）。
    """
    from monitor_tool.core.sheet_sync import run_macro_robust

    class _App:
        def Run(self, name):  # noqa: N802
            raise RuntimeError("Cannot run the macro %s" % name)

    # ⚠ 文件名必须**同时**含「'」与「!」：只含其中一个时 `any(...)` 与 `any(not in ...)`
    #   会给出相同的布尔值（另一个字符仍然命中），变异因此不可观测（本轮首版实测）。
    run_macro_robust(_App(), None, "C:/tmp/汇'总!.xlsm", "MF_X",
                     main_hwnd=None, sleep=lambda _s: None)
    out = capsys.readouterr().out
    variants = [ln.split("尝试调用宏：", 1)[1].strip()
                for ln in out.splitlines() if "尝试调用宏：" in ln]
    assert variants, "必须有尝试记录（否则下面的断言恒真）"
    quoted = [v for v in variants if "'!" in v or v.endswith("'!MF_X")]
    assert not quoted, "歧义文件名不得使用限定工作簿的变体；实际=%r" % (quoted,)


def test_com_sheet_set_writes_non_text_values_without_crashing():
    """``_ComSheet.set``：非文本值必须照常写入（不许因为判"以 = 开头"而崩）。

    缺陷背景（§401 存活体 bool-002）：``isinstance(v, str) and v.startswith("=")``
    的 ``and`` 写成 ``or`` ⇒ 数字/布尔值会去 ``v.startswith`` ⇒ AttributeError
    ⇒ 被外层 except 吞掉 ⇒ **该格子根本没写**，而函数静默返回（调用方以为成功）。
    """
    from monitor_tool.core.sheet_sync import _ComSheet

    ws = _FakeWS({})
    sheet = _ComSheet(ws)
    sheet.set(1, 1, 5)
    sheet.set(2, 1, True)
    assert ws._grid.get((1, 1)) == 5, "数字值必须写进去；实际=%r" % (ws._grid.get((1, 1)),)
    assert ws._grid.get((2, 1)) is True, "布尔值必须写进去；实际=%r" % (ws._grid.get((2, 1)),)


def test_opx_sheet_caches_max_row_and_survives_non_text_values():
    """``_OpxSheet``：``max_row`` 缓存必须取到真实末行，越界写入后同步放大；非文本值不崩。

    缺陷背景（§401 存活体 bool-003 / bool-004）：
      · ``self._mr = ws.max_row or 0`` 的 ``or`` 写成 ``and`` ⇒ 末行**恒为 0**
        （真值 and 0 = 0）⇒ ``_sync_config`` 扫 0 行、把每个键都当新增 ⇒ 配置表被
        重复追加，且原有的键一个都不更新；
      · ``isinstance(v, str) and v.startswith("=")`` 写成 ``or`` ⇒ 非文本值 AttributeError
        ⇒ 被吞掉，连 ``self._mr = max(...)`` 也一起跳过（末行缓存不再增长）。
    """
    from monitor_tool.core.sheet_sync import _OpxSheet

    sheet = _OpxSheet(_OpxWS({(1, 1): "a", (5, 1): "b"}))
    assert sheet.max_row() == 5, "必须缓存真实末行 5；实际=%r" % (sheet.max_row(),)
    sheet.set(9, 1, 5.0)
    assert sheet.max_row() == 9, (
        "越界写入后末行缓存必须放大到 9（否则后续追加会覆盖第 9 行）；实际=%r"
        % (sheet.max_row(),))
