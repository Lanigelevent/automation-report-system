# -*- coding: utf-8 -*-
"""random_inject 异常路径与边缘分支（2026-10-15 覆盖率长尾收口）。

承接 test_random_inject_write_backend.py 的主行为面；本文件专攻：
  ① COM 写路径的异常吞咽（ensure_late_binding 失败 / Count 查询失败 / Quit 失败）
  ② 写计划与读取的守卫分支（sheet 缺失 / 空目标 / 4000 行封顶留痕 / scan_cache 形态）
  ③ _infer_family_desc 的 ws=None 兜底链（纯几何判定的名称粗判）

隔离声明同主文件：COM 全 fake，零真实 WPS。

运行： py -3 -m pytest tests/test_random_inject_edge_paths.py -q
"""
from __future__ import annotations

import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for _p in (_ROOT, os.path.join(_ROOT, "src"), _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

# fake_com 为 pytest fixture 再导入（定义于主行为套件，本模块复用其 fake COM 上下文）；
# ruff F401 对该模式有已知误报，且 tests/ 不在 ruff 扫描口径内 —— 删除会使 fixture 解析失败。
from test_random_inject_write_backend import (  # noqa: E402,F401
    BLOCK_SANE,
    FakeWb,
    FakeWs,
    _mk_xlsx,
    fake_com,
)

import monitor_tool.core.com_support as com_support  # noqa: E402
import monitor_tool.core.random_inject as ri  # noqa: E402

# ---------------------------------------------------------------------------
# ① COM 写路径异常吞咽
# ---------------------------------------------------------------------------

def test_com_late_binding_failure_swallowed(tmp_path, monkeypatch, fake_com):  # noqa: F811  # pytest 夹具：形参按名注入，与上面的夹具函数同名是有意的
    """ensure_late_binding 失败 → 静默（幂等降级，不影响主流程）。"""
    p = _mk_xlsx(tmp_path)
    monkeypatch.setattr(ri, "file_is_locked", lambda path: False)
    monkeypatch.setattr(ri, "_plan_random_writes",
                        lambda wb, vals, notes=None: [("S1", "I2", 1.0, False)])
    monkeypatch.setattr(com_support, "ensure_late_binding",
                        lambda: (_ for _ in ()).throw(RuntimeError("gen_py boom")))
    cs, cc = ri.com_random_write(str(p), {})
    assert (cs, cc) == (1, 1), "晚期绑定失败必须被吞掉，写回照常完成"


def test_com_count_query_failure_keeps_app(tmp_path, monkeypatch, fake_com):  # noqa: F811  # pytest 夹具：形参按名注入，与上面的夹具函数同名是有意的
    """Workbooks.Count 查询失败 → remaining=1 → 不 Quit（保守：宁可留下实例）。"""
    p = _mk_xlsx(tmp_path)
    monkeypatch.setattr(ri, "file_is_locked", lambda path: False)
    monkeypatch.setattr(ri, "_plan_random_writes",
                        lambda wb, vals, notes=None: [("S1", "I2", 1.0, False)])
    app = fake_com["FakeApp"](ri.PROG_IDS[0])
    fake_com["apps"].append(app)

    class BadBooks:
        def Open(self, path):
            app.books.opened = path
            return app.wb_com
        @property
        def Count(self):
            raise RuntimeError("COM channel lost")

    app.__dict__["Workbooks"] = BadBooks()   # 覆盖 property：实例字典优先
    ri.com_random_write(str(p), {})
    assert app.quit_called is False, "Count 不可读时必须保守不退出"


def test_com_quit_failure_swallowed(tmp_path, monkeypatch, fake_com):  # noqa: F811  # pytest 夹具：形参按名注入，与上面的夹具函数同名是有意的
    """Quit 抛异常 → 吞掉（收尾阶段失败不改变写回结果）。"""
    p = _mk_xlsx(tmp_path)
    monkeypatch.setattr(ri, "file_is_locked", lambda path: False)
    monkeypatch.setattr(ri, "_plan_random_writes",
                        lambda wb, vals, notes=None: [("S1", "I2", 1.0, False)])
    app = fake_com["FakeApp"](ri.PROG_IDS[0])
    fake_com["apps"].append(app)

    def quit_boom():
        raise RuntimeError("quit boom")

    app.Quit = quit_boom
    cs, cc = ri.com_random_write(str(p), {})
    assert (cs, cc) == (1, 1), "Quit 失败不影响已完成的写回计数"


# ---------------------------------------------------------------------------
# ② 写计划 / 读取的守卫分支
# ---------------------------------------------------------------------------

INLINE_SPEC = {"kind": "inline", "params": ri._KIND_PARAMS["inline"], "unit": ""}


def test_plan_skips_sheet_missing_from_wb(monkeypatch):
    """计划目标含 wb 里不存在的表 → 跳过（防御，不炸）。"""
    wb = FakeWb({"S1": FakeWs({"A1": "=RAND()*(10-5)+2"})})
    monkeypatch.setattr(ri, "_iter_random_targets",
                        lambda wb: iter([("S1", INLINE_SPEC), ("S9", INLINE_SPEC)]))
    plan = ri._plan_random_writes(wb, {"S1": {"min": 1.0, "max": 6.0},
                                       "S9": {"min": 1.0, "max": 6.0}})
    assert [p[0] for p in plan] == ["S1"], "wb 里不存在的表必须跳过"


def test_plan_empty_targets_continue(monkeypatch):
    """表内无 RAND 单元格 → 该表无写计划（不报错、不落格）。"""
    wb = FakeWb({"S1": FakeWs({"A1": "纯文本"})})
    monkeypatch.setattr(ri, "_iter_random_targets",
                        lambda wb: iter([("S1", INLINE_SPEC)]))
    plan = ri._plan_random_writes(wb, {"S1": {"min": 1.0, "max": 6.0}})
    assert plan == []


def test_plan_cap_print(monkeypatch, capsys):
    """>4000 行封顶必须留痕（遗留⑥：截断不静默）。"""
    ws = FakeWs({"A1": "=RAND()*(10-5)+2"}, max_row=5000)
    wb = FakeWb({"S1": ws})
    monkeypatch.setattr(ri, "_iter_random_targets",
                        lambda wb: iter([("S1", INLINE_SPEC)]))
    plan = ri._plan_random_writes(wb, {"S1": {"min": 1.0, "max": 6.0}})
    assert plan, "封顶内的 RAND 单元格仍应被收集"
    assert "4000 行封顶" in capsys.readouterr().out


def test_iter_targets_silent_skip_unresolvable(monkeypatch):
    """spec 无法解析的表 → 静默跳过（与「值不健全」的留痕跳过相区分）。"""
    monkeypatch.setattr(ri, "detect_weather_sheet", lambda wb: None)
    monkeypatch.setattr(ri, "detect_data_sheets", lambda wb: ["S1", "S2"])
    wb = FakeWb({"S1": FakeWs({"A1": "=RAND()*(10-5)+2"}),
                 "S2": FakeWs({"A1": "无随机"})})
    targets = list(ri._iter_random_targets(wb))
    assert [s for s, _ in targets] == ["S1"], "spec None 的表静默跳过"


def test_detected_sheets_none_wb():
    assert ri._detected_sheets(None) == []


def test_read_random_values_guard_branches(monkeypatch):
    """wb None / scan_cache 全 None spec / sheet 缺失 / block 读格异常 四分支。"""
    assert ri._read_random_values(None) == {}, "wb None → 空结果"
    # scan_cache 含 spec None 条目 → 过滤
    cache = {"S1": (None, None, None)}
    assert ri._read_random_values(FakeWb({"S1": FakeWs({})}), scan_cache=cache) == {}
    # scan_cache 指向 wb 里不存在的表 → 默认兜底后跳过
    spec = {"kind": "block", "params": ri._KIND_PARAMS["block"], "unit": ""}
    cache2 = {"S9": (spec, "desc", None)}
    out = ri._read_random_values(FakeWb({"S1": FakeWs({})}), scan_cache=cache2)
    assert out["S9"]["I2"] == 0.8, "表缺失仍给出默认值兜底（不炸）"
    # block 读格异常 → 该格保留默认（吞异常）
    class BoomWs(FakeWs):
        def __getitem__(self, addr):
            if addr == "I2":
                raise RuntimeError("cell boom")
            return super().__getitem__(addr)
    cache3 = {"S1": (spec, "desc", None)}
    out2 = ri._read_random_values(FakeWb({"S1": BoomWs(dict(BLOCK_SANE))}),
                                  scan_cache=cache3)
    assert out2["S1"]["I2"] == 0.8, "读格失败回默认值，其余格照常"


# ---------------------------------------------------------------------------
# ③ _infer_family_desc 的 ws=None 兜底链
# ---------------------------------------------------------------------------

def test_infer_family_desc_name_fallbacks():
    assert "天气" in ri._infer_family_desc("天气表", None)
    assert "多行" in ri._infer_family_desc("墙身测斜", None), "测斜 → 多行粗判"
    assert "多行" in ri._infer_family_desc("轴力", None)
    assert "多行" in ri._infer_family_desc("支撑应力", None)
    assert "B列" in ri._infer_family_desc("水平位移", None), "水平 → 点号在B列"
    assert "A列" in ri._infer_family_desc("沉降观测", None), "其余 → 点号在A列"
    # weather_name 按内容判定（兼容改名）
    assert "天气" in ri._infer_family_desc("XYZ", None, weather_name="XYZ")


if __name__ == "__main__":
    # 脚本通道入口（2026-10-18 P0 batch-1）：本文件被 run_all_tests 以
    # `py -3 tests/<f>.py` 调用。此前无本入口 ⇒ 只定义函数即退出 0、零输出，
    # 总入口把 `rc=0` 读成 PASS（21/78 空跑）。改走 pytest.main 后，
    # 「零收集」由 pytest 自己返回 5 ⇒ 结构上不再可能空转。
    import os as _os
    import sys as _sys

    import pytest as _pytest
    _sys.exit(_pytest.main([_os.path.abspath(__file__), "-q"]))
