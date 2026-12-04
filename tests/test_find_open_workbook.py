# -*- coding: utf-8 -*-
"""``run_core._find_open_workbook`` 行为测试 —— P0 数据丢失防护专项。

【为什么必须专门测这个函数】
2026-08-30 修复的 P0 缺陷：若目标文件已在本 WPS 实例中打开，而代码仍调用
``Workbooks.Open``，WPS 会弹出「已打开，是否重新打开？」模态框；看门狗的
AFFIRMATIVE 关键词包含「是」，会**自动点击「是」**——直接丢弃用户尚未保存的修改。

``_find_open_workbook`` 就是这道防线：**打开前先查重并复用，绝不重复 Open**。
但它在拆分评估盘点中被查出**零测试覆盖**（tests/ 下无任何文件引用它），
即这道数据丢失防线此前完全依赖人工回归，随时可能因重构失效。

本测试用假 app 对象（无需 WPS）锁定其全部行为分支，秒级回归。

运行： py -3 tests/test_find_open_workbook.py

2026-10-07 迁 pytest（R1 第七批 · 计数型）
-------------------------------------------
原为**本地** `ok()/bad()` 计数脚本，**零 test 函数**（8 段全在 `main()`）。

* 8 段场景拆成 8 个 test 函数；base 身份全部保留为 assert msg。
* 第 4 段原本是「循环里逐个 `bad(...)` 再用 `all_hit` 汇总」——
  迁移为**一条聚合 assert**（`missed` 列表进局部变量，pytest 从局部展示明细）。
  原写法即使某个变体未命中仍会继续并最终记 PASS，pytest 下则直接失败，语义更强。
"""
import os
import sys
from types import SimpleNamespace

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
for _p in (os.path.join(ROOT, "src"), ROOT, HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import pytest  # noqa: E402


class Wb:
    """假工作簿：FullName 为字符串。"""

    def __init__(self, fullname):
        self.FullName = fullname


class BrokenWb:
    """访问 FullName 就抛异常的工作簿（模拟 COM 调用失败）。"""

    @property
    def FullName(self):
        raise RuntimeError("COM 调用失败：RPC_E_CALL_REJECTED")


TARGET = r"C:\data\templates\模板.xlsm"


def test_hit_returns_same_object():
    """1. 命中：已打开的工作簿应被**复用同一对象**（防重复 Open 丢数据）。

    PASS 文案（迁移前 `_ok` 记录）：已打开时返回同一工作簿对象（复用而非重复 Open）
    """
    from monitor_tool.core.run_core import _find_open_workbook
    wb_hit = Wb(TARGET)
    app = SimpleNamespace(Workbooks=[Wb(r"C:\other\a.xlsm"), wb_hit,
                                    Wb(r"C:\other\b.xlsm")])
    got = _find_open_workbook(app, TARGET)
    assert got is wb_hit, "已打开时应返回该工作簿对象"    # 局部 got 带实际返回


def test_miss_returns_none():
    """2. 未命中：应返回 None（允许调用方安全 Open）。

    PASS 文案（迁移前 `_ok` 记录）：未打开时返回 None
    """
    from monitor_tool.core.run_core import _find_open_workbook
    app = SimpleNamespace(Workbooks=[Wb(r"C:\other\a.xlsm"), Wb(r"C:\other\b.xlsm")])
    got = _find_open_workbook(app, TARGET)
    assert got is None, "未打开时应返回 None"            # 局部 got


def test_empty_workbooks_returns_none():
    """3. 空 Workbooks 集合 → None。

    PASS 文案（迁移前 `_ok` 记录）：空工作簿集合返回 None
    """
    from monitor_tool.core.run_core import _find_open_workbook
    got = _find_open_workbook(SimpleNamespace(Workbooks=[]), TARGET)
    assert got is None, "空工作簿集合应返回 None"


def test_path_equivalence_variants():
    """4. 路径等价性：Windows 大小写不敏感 + 分隔符/`.`/`..` 归一化都必须命中。

    PASS 文案（迁移前 `_ok` 记录）：
        全部 5 种路径变体均正确命中（大小写/斜杠/./.. 归一化）
    """
    from monitor_tool.core.run_core import _find_open_workbook
    variants = [
        TARGET.upper(),                       # 全大写
        TARGET.lower(),                       # 全小写
        TARGET.replace("\\", "/"),            # 正斜杠
        r"C:\data\templates\.\模板.xlsm",      # 含单点（abspath 归一化）
        r"C:\data\other\..\templates\模板.xlsm",  # 含双点
    ]
    missed = []
    for v in variants:
        app = SimpleNamespace(Workbooks=[Wb(v)])
        if _find_open_workbook(app, TARGET) is None:
            missed.append(v)      # 未命中会导致重复 Open → 数据丢失
    assert not missed, "路径变体应命中：%s" % missed[0] if missed else "路径变体应命中"


def test_broken_workbook_does_not_abort():
    """5. 容错：单个工作簿 COM 失败不得中断整体查找。

    PASS 文案（迁移前 `_ok` 记录）：前序工作簿抛异常时仍继续查找并命中目标
    """
    from monitor_tool.core.run_core import _find_open_workbook
    wb_hit = Wb(TARGET)
    app = SimpleNamespace(Workbooks=[BrokenWb(), wb_hit])
    got = _find_open_workbook(app, TARGET)
    assert got is wb_hit, "单个工作簿异常不应中断查找"    # 局部 got


def test_workbooks_property_raises_is_fail_safe():
    """6. 容错：Workbooks 集合本身不可用时 fail-safe 返回 None（不把异常抛给主链路）。

    PASS 文案（迁移前 `_ok` 记录）：
        Workbooks 抛异常时返回 None（fail-safe，不把异常抛给主链路）
    """
    from monitor_tool.core.run_core import _find_open_workbook

    class ExplodingApp:
        @property
        def Workbooks(self):
            raise RuntimeError("WPS 未就绪")

    got = _find_open_workbook(ExplodingApp(), TARGET)
    assert got is None, "Workbooks 抛异常时应返回 None"    # 局部 got


def test_short_name_not_false_hit():
    """7. 只比对 FullName，不得因 Name（短名）相同而误命中。

    PASS 文案（迁移前 `_ok` 记录）：仅有短名的工作簿不会被误判为已打开
    """
    from monitor_tool.core.run_core import _find_open_workbook
    app = SimpleNamespace(Workbooks=[Wb("模板.xlsm")])  # 只有短名，无路径
    got = _find_open_workbook(app, TARGET)
    assert got is None, "短名不应命中全路径"             # 会误复用错误的工作簿


def test_norm_path_robust():
    """8. _norm_path 的健壮性（不因非法输入抛异常）。

    PASS 文案（迁移前 `_ok` 记录）：_norm_path 对空值/None 不抛异常
    """
    from monitor_tool.core.run_core import _norm_path
    raised = None
    try:
        _norm_path("")
        _norm_path(None)
    except Exception as e:  # noqa: BLE001
        raised = e
    assert raised is None, "_norm_path 应对异常输入保持健壮"   # 局部 raised 带异常


# ---------------------------------------------------------------------------
# run_all_tests 的退出码契约垫片。
# ⚠ 删掉这段 = 门禁静默失效：`run_all_tests.run_one()` 以子进程跑本脚本并取退出码。
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))

def test_find_seeded_expr_detects_only_real_seeded_formula(tmp_path):
    """种子表达式自愈：只在**真匹配**时返回表达式（普通 RAND 不许误认）。

    缺陷背景（§410 存活体 bool-005 / cmp-006 / bool-007 / bool-008 / cmp-007）：
      · `if not path or not os.path.exists(path)` 写反 ⇒ 不存在的文件也去打开；
      · `isinstance(v, str) and "0.7391" in v` 两半写反 ⇒ 数字格被当公式解析、
        或真种子表达式漏认（下次运行时不还原 ⇒ **每期都复现同一份数据**，
        报告可信度直接毁掉）；
      · `wb.close()` 前后的异常吞噬写反 ⇒ 只读工作簿解析失败时整轮中断。
    """
    import openpyxl

    from monitor_tool.core.run_core import _SEEDED_RAND, _find_seeded_expr

    path = tmp_path / "汇总表.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws["A1"] = _SEEDED_RAND % 7
    ws["A2"] = "=RAND()*2"                    # 普通 RAND：不能误认
    ws["A3"] = 0.7391                          # 数字：不是公式，不许崩
    wb.save(str(path))

    got = _find_seeded_expr(str(path))
    assert got and "0.7391" in got, "必须认出真种子表达式；实际=%r" % (got,)
    assert _find_seeded_expr(None) is None
    assert _find_seeded_expr(str(tmp_path / "不存在.xlsx")) is None
    # 没有种子表达式的文件 ⇒ None（不许把普通 RAND 当成种子）
    wb2 = openpyxl.Workbook()
    wb2.active["A1"] = "=RAND()"
    p2 = tmp_path / "普通.xlsx"
    wb2.save(str(p2))
    assert _find_seeded_expr(str(p2)) is None


def test_autofill_modules_run_logs_all_channels_and_skips_missing_template(tmp_path, monkeypatch, capsys):
    """模板补全的五个通道都要留痕；模板路径缺失/不存在时**在调用前**就返回。

    缺陷背景（§410 存活体 cmp-010/011/012/013/014/015 + bool-006）：
      · `if not tpl or not os.path.isfile(tpl)` 的 `not`/`or` 写反 ⇒ 不存在的模板也去补全
        （写盘失败被兜成异常日志，真正原因被掩盖）；
      · `daily if daily and os.path.isfile(daily) else None` 写反 ⇒ 不存在的日报表路径被传下去
        ⇒ 补全器往一个不存在的路径写公式；
      · 五处 `res.get(...) or []` 写成 `and []` ⇒ 有内容时反而变空 ⇒ "补了什么/跳过了什么/错在哪"
        全部消失（用户只看得到一句"补全完成"）。
    """
    import monitor_tool.core.run_core as rc

    class _Ctx:
        pass

    ctx = _Ctx()
    ctx.template_path = ""
    ctx.daily_path = None
    calls: list = []
    monkeypatch.setattr(rc, "_autofill_modules", lambda *_a: calls.append(_a) or {})
    rc._autofill_modules_run(ctx)
    assert calls == [], "无模板路径时不许调补全器"

    tpl = tmp_path / "汇总表.xlsm"
    tpl.write_bytes(b"x")
    ctx.template_path = str(tpl)
    ctx.daily_path = str(tmp_path / "不存在.xlsx")
    logs: list = []
    monkeypatch.setattr(rc, "_disk_log", lambda s: logs.append(s))

    def _fake(_t, daily):
        calls.append(daily)
        return {"created": ["新表"], "appended": ["补列"], "renamed": ["改名"],
                "written_formulas": ["日报表!A1"], "skipped": ["跳过项"],
                "errors": ["失败项"]}

    monkeypatch.setattr(rc, "_autofill_modules", _fake)
    rc._autofill_modules_run(ctx)
    assert calls == [None], "不存在的日报表路径要归 None 再传下去；实际=%r" % (calls,)
    out = capsys.readouterr().out
    joined = out + "".join(logs)
    for token in ("新表", "补列", "改名", "日报表!A1", "跳过项", "失败项"):
        assert token in joined, "补全报告里「%s」必须留痕；实际=%r" % (token, joined)


def test_find_seeded_expr_skips_non_string_cells(monkeypatch, tmp_path):
    """种子表达式扫描只认**字符串公式**：数字格里出现 0.7391 不许误认。

    缺陷背景（§410 存活体 bool-013）：``isinstance(v, str) and "0.7391" in v``
    的 `and` 写成 `or` ⇒ 数字单元格 0.7391 被 `in` 判为"包含" ⇒ `TypeError`
    从扫描器抛出（虽然外层有兜底，但整套自愈逻辑被跳过 ⇒ 下次 seed=0 时
    旧表达式没被还原 ⇒ 每期复现同一份数据）。
    """
    import openpyxl

    import monitor_tool.core.run_core as rc

    p = tmp_path / "数字.xlsx"
    wb = openpyxl.Workbook()
    wb.active["A1"] = 0.7391
    wb.save(str(p))
    assert rc._find_seeded_expr(str(p)) is None, "纯数字格不许被当种子公式"

    # 对照：真公式仍要认出（防"一律 None"的恒真）
    p2 = tmp_path / "种子.xlsx"
    wb2 = openpyxl.Workbook()
    wb2.active["A1"] = rc._SEEDED_RAND % 5
    wb2.save(str(p2))
    assert rc._find_seeded_expr(str(p2)) is not None



def test_apply_random_seed_restores_true_random_when_seed_zero(monkeypatch):
    """seed=0 且磁盘有上次种子表达式 ⇒ 必须还原成 RAND()（否则每期复现同一份数据）。

    缺陷背景（§410 存活体 bool-014 / not-007 / not-008）：
      · `getattr(ctx,'random_seed',0) or 0` 的 `or`→`and` ⇒ 非零种子也被归 0 ⇒ 用户设的确定性种子失效；
      · `if not seed:` / `if not old_expr:` 删 `not` ⇒ 条件反过来：有种子时不替换、没旧表达式时反而进入。
    """
    import monitor_tool.core.run_core as rc

    class _UR:
        def __init__(self, recorder):
            self.recorder = recorder

        def Replace(self, old, new, *_a):
            self.recorder.append((old, new))
            return True

    class _Ws:
        def __init__(self, name, rec):
            self.Name = name
            self._ur = _UR(rec)

        @property
        def UsedRange(self):
            return self._ur  # 必须是同一个实例（Replace 有状态）

    class _Ctx:
        pass

    old = rc._SEEDED_RAND % 7

    def _ctx(seed, rec):
        c = _Ctx()
        c.random_seed = seed
        c.template_path = "X:/none.xlsm"     # 不存在 ⇒ _find_seeded_expr 返回 None，下面打桩
        c.wb = type("WB", (), {"Worksheets": [_Ws("S1", rec)]})()
        return c

    monkeypatch.setattr(rc, "_find_seeded_expr", lambda _p: old)

    rec0: list = []
    rc._apply_random_seed(_ctx(0, rec0))
    assert (old, "RAND()") in rec0, "seed=0 必须把旧表达式还原为 RAND()；实际=%r" % (rec0,)

    rec1: list = []
    rc._apply_random_seed(_ctx(123, rec1))
    assert any(o == "RAND()" and "0.7391" in n for o, n in rec1), (
        "非零种子必须把 RAND() 换成新表达式；实际=%r" % (rec1,))
    assert not any(n == "RAND()" for _o, n in rec1), "非零种子路径不该反向还原"
