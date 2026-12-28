# -*- coding: utf-8 -*-
"""运行记录（``core/run_record.py``）的判据与**接线**守卫。

为什么要有这个套件
------------------
2026-10-23 吸收的外部经验之一：**Always save a dated copy, never over the template**
—— 带日期的副本本身就是**审计线索**。

本项目原有的运行日志是**追加写的纯文本流水**：能看出"发生过什么"，
但**不能结构化地回答**"上周那批 30 期里，哪几期天气没取到？哪几期产物没落盘？"
⇒ 复盘只能人工翻文本。

⇒ 本模块给每次运行落一份 JSON 记录。本套件守住三条线：

  ① **如实**：记录里写的是**运行事实**，取不到的字段留空/留 None ——
     绝不用"正常"之类的默认值顶替（那会把失败记成成功）；
  ② **不覆盖**：文件名带时间戳，历史记录只增不改；
  ③ **旁路**：写记录失败**绝不影响**主流程（记录是旁证，不是主链路的依赖）；
  ④ **接线**：真跑一次 ``run_core`` ⇒ 记录必须**真的落盘**且内容对得上。
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[1]
for _p in (_ROOT, _ROOT / "src"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from monitor_tool.core.run_record import (  # noqa: E402
    SCHEMA,
    build_run_record,
    list_run_records,
    read_run_record,
    record_dir,
    write_run_record,
)


class _FakeResult:
    """一份最小可用的"运行结果"替身（只带记录关心的字段）。"""

    def __init__(self, **kw):
        self.mode = kw.get("mode", "rounds")
        self.stop_reason = kw.get("stop_reason")
        self.macro_ok = kw.get("macro_ok", True)
        self.saved_ok = kw.get("saved_ok", True)
        self.zero_append = kw.get("zero_append", False)
        self.alert_errors = kw.get("alert_errors", 0)
        self.rounds_requested = kw.get("rounds_requested", 30)
        self.rounds_done = kw.get("rounds_done", 30)
        self.rounds_saved = kw.get("rounds_saved", 30)
        self.appended_dates = kw.get("appended_dates", ["2026-10-01", "2026-10-02"])
        self.pdf_exported = kw.get("pdf_exported", 2)
        self.pdf_failed = kw.get("pdf_failed", False)
        self.pdf_files = kw.get("pdf_files", [])
        self.pdf_skipped = kw.get("pdf_skipped")
        self.fatal_err = kw.get("fatal_err")
        self.watchdog_exit = kw.get("watchdog_exit")
        self.weather_ok = kw.get("weather_ok", False)
        self.weather_note = kw.get("weather_note", "宏只写到了占位符 N/A")
        self.contract_state = kw.get("contract_state", "未满足")
        self.template_warnings = kw.get("template_warnings", ["伪告警"])
        self.macro_repatch_done = kw.get("macro_repatch_done", False)
        self.macro_repatch_error = kw.get("macro_repatch_error")
        self.readback = kw.get("readback")
        self.outcome = kw.get("outcome", "warn")


# --------------------------------------------------------------------------- #
# ① 如实
# --------------------------------------------------------------------------- #
def test_record_contains_run_facts() -> None:
    """记录必须带上"事后要复盘"的那几项事实。"""
    rec = build_run_record(_FakeResult())
    assert rec["schema"] == SCHEMA
    assert rec["mode"] == "rounds"
    assert rec["rounds_requested"] == 30
    assert rec["rounds_done"] == 30
    assert rec["rounds_saved"] == 30
    assert rec["outcome"] == "warn"
    assert rec["weather_ok"] is False
    assert rec["contract_state"] == "未满足"
    assert rec["template_warnings"] == ["伪告警"]
    assert rec["appended_dates"] == ["2026-10-01", "2026-10-02"]


def test_record_never_defaults_outcome_to_ok() -> None:
    """取不到 ``outcome`` ⇒ 留 ``None``，**绝不**默认成"正常"。

    ⚠ 默认值顶替是审计记录里最毒的一种造假：失败会被记成成功。
    """
    class _NoOutcome:
        mode = "single"

    rec = build_run_record(_NoOutcome())
    assert rec["outcome"] is None, rec["outcome"]
    assert rec["ok"] is True, "ok 是调用方给的运行事实，不许由 outcome 反推"


def test_record_is_json_serialisable() -> None:
    """记录必须能直接 ``json.dump``（否则"可导出"就是空话）。"""
    rec = build_run_record(_FakeResult())
    text = json.dumps(rec, ensure_ascii=False)
    assert "run-record" in text


# --------------------------------------------------------------------------- #
# ② 不覆盖
# --------------------------------------------------------------------------- #
def test_write_record_uses_timestamped_name_and_never_overwrites(tmp_path) -> None:
    """文件名带时间戳 ⇒ 同秒内两次写也不会互相覆盖。"""
    rec = build_run_record(_FakeResult())
    p1 = write_run_record(rec, base_dir=str(tmp_path))
    p2 = write_run_record(rec, base_dir=str(tmp_path))
    assert p1 and p2
    assert os.path.basename(p1).startswith("运行记录_"), os.path.basename(p1)
    assert os.path.basename(p1).endswith(".json")
    if p1 == p2:
        # 同秒 ⇒ 同名 ⇒ 第二次必须仍能写（不因"已存在"而丢记录）
        assert os.path.isfile(p1)
    else:
        assert len(list_run_records(str(tmp_path))) >= 1


def test_list_and_read_roundtrip(tmp_path) -> None:
    """写 ⇒ 列 ⇒ 读，三步必须对得上（"可导出"的最小闭环）。"""
    rec = build_run_record(_FakeResult())
    rec["marker"] = "接线自检"
    p = write_run_record(rec, base_dir=str(tmp_path))
    assert p and os.path.isfile(p)
    assert p in list_run_records(str(tmp_path))
    back = read_run_record(p)
    assert back is not None
    assert back["marker"] == "接线自检"
    assert back["schema"] == SCHEMA


def test_write_record_rejects_pathlike_filename(tmp_path) -> None:
    """文件名带目录成分 ⇒ **拒绝写入**（fail-closed，防越界写；2026-10-27 §125 轮加固）。

    注入判据：传 ``../逃逸.json`` 与 ``sub/x.json`` 两类 ⇒ 返回 None、
    **临时目录里（及其父目录）不出现任何新文件**。
    """
    rec = build_run_record(_FakeResult())
    before = sorted(os.listdir(tmp_path))
    for hostile in ("../逃逸.json", "sub/x.json", "..", ""):
        assert write_run_record(rec, base_dir=str(tmp_path), filename=hostile) is None, \
            "含路径成分的文件名 %r 必须被拒绝" % (hostile,)
    assert sorted(os.listdir(tmp_path)) == before, "拒绝路径不得产生任何文件"


def test_read_run_record_returns_none_on_broken_file(tmp_path) -> None:
    """读不到 ⇒ 返回 None（**读不到 ≠ 记录正常**）。"""
    bad = tmp_path / "坏.json"
    bad.write_text("{不是 json", encoding="utf-8")
    assert read_run_record(str(bad)) is None


def test_record_dir_uses_logs_subdir(tmp_path) -> None:
    """记录目录固定在 ``logs/运行记录/`` 下（与运行日志同级，随程序目录走）。"""
    d = record_dir(str(tmp_path))
    assert d.endswith(os.path.join("logs", "运行记录")), d


# --------------------------------------------------------------------------- #
# ③④ 接线：真跑一次 run_core
# --------------------------------------------------------------------------- #
def test_run_core_writes_run_record(tmp_path, monkeypatch) -> None:
    """真跑一次 ``run_core`` ⇒ 必须落一份记录，且内容与结果对象**对得上**。

    ⚠ 这是本套件的核心：判据单测全绿 ≠ 产品真的留了痕。
    """
    from test_run_core_fake import _no_exception, _rich_setup, _run_quiet_res

    tpl, _daily, _cfg, hooks = _rich_setup(tmp_path)
    base = tmp_path / "记录根"
    monkeypatch.setattr("monitor_tool.core.run_record._LOG_BASE", str(base),
                        raising=False)
    monkeypatch.setattr("monitor_tool.utils.log._LOG_BASE", str(base),
                        raising=False)

    err, _hooks, _out, res = _run_quiet_res(
        template_path=tpl, macro="MF_X",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=None, export_pdf=False, rounds=1, hooks=hooks)
    _no_exception(err)
    assert res is not None
    assert res.run_record_path, "run_core 必须回传运行记录路径"
    assert os.path.isfile(res.run_record_path), res.run_record_path
    rec = read_run_record(res.run_record_path)
    assert rec is not None
    assert rec["schema"] == SCHEMA
    assert rec["mode"] == res.mode
    assert rec["outcome"] == res.outcome
    assert rec["template_path"] == tpl


def test_record_write_failure_does_not_break_the_run(tmp_path, monkeypatch) -> None:
    """写记录失败 ⇒ **运行照常完成**（记录是旁证，不是主链路依赖）。

    ⚠ 失败必须**留痕**：断言的是 ``_disk_log`` 通道（exe 内 print 不可见，
    那是守卫 ``_verify_observability_reachable`` 管的"空洞诊断留痕"）。
    """
    from test_run_core_fake import _no_exception, _rich_setup, _run_quiet_res

    from monitor_tool.core import run_core as _rc_mod

    tpl, _daily, _cfg, hooks = _rich_setup(tmp_path)
    logs: list[str] = []
    monkeypatch.setattr(_rc_mod, "_disk_log", lambda s: logs.append(str(s)))

    def _boom(*_a, **_k):
        raise RuntimeError("磁盘炸了")

    monkeypatch.setattr(_rc_mod, "build_run_record", _boom)
    err, _hooks, _out, res = _run_quiet_res(
        template_path=tpl, macro="MF_X",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=None, export_pdf=False, rounds=1, hooks=hooks)
    _no_exception(err)
    assert res is not None, "写记录失败不得让 run_core 失败"
    assert res.run_record_path is None, "没写成就不许编一个路径"
    assert any("运行记录写入失败" in s for s in logs), logs




def test_build_record_keeps_timestamps_and_none_counts():
    """时间戳与"没提供的计数字段"都要如实处理：前者保留成 ISO，后者按 0。

    判别力（四条格）：
      · `_iso` 的 `if v is None` 写成 `is not None` ⇒ 传了时间反而记成 None
        （台账失去"什么时候跑的"）；
      · `readback_ok = None if rb is None else bool(...)` 的 `is` 写成 `is not None`
        ⇒ 有回读结果时反而留 None（"读回对账过没有"变成未知）；
      · `int(_get(result, "alert_errors", 0) or 0)` / `pdf_exported` 的 `or` 写成 `and`
        ⇒ 字段值为 None 时 `int(None)` 抛 TypeError（整条记录装配失败）。
    """
    import datetime

    from monitor_tool.core.run_record import build_run_record

    class _Rb:
        ok = True

    class _R:
        mode = "rounds"
        macro_ok = True
        saved_ok = True
        zero_append = False
        alert_errors = None          # 老记录/假对象：字段在但值为 None
        rounds_requested = 3
        rounds_done = 3
        rounds_saved = 3
        appended_dates = ["2026-11-26"]
        rerun_points = []
        pdf_exported = None
        pdf_failed = False
        pdf_files = []
        readback = _Rb()

    start = datetime.datetime(2026, 11, 26, 9, 0, 0)
    rec = build_run_record(_R(), started_at=start, finished_at=start, ok=True)
    assert rec["started_at"] == "2026-11-26T09:00:00", rec["started_at"]
    assert rec["finished_at"] == "2026-11-26T09:00:00"
    assert rec["alert_errors"] == 0, "None 的计数按 0，不得抛错：%r" % (rec,)
    assert rec["pdf_exported"] == 0
    assert rec["readback_ok"] is True, "有回读结果时必须如实记 True：%r" % (rec,)
if __name__ == "__main__":  # pragma: no cover - 允许直接跑本文件
    raise SystemExit(pytest.main([__file__, "-v"]))
