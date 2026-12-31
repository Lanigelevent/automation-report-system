# -*- coding: utf-8 -*-
"""「重跑某一期」（2026-10-24 · §96）的**行为级**守卫。

为什么要有这个套件
------------------
「重跑某一期」是**数据写入**层面的功能：它会**覆盖**汇总表里的既有期次 ⇒
判据必须钉在**行为**上（文件真被恢复、快照真被留下、不可重跑时**明确拒答**），
而不是源码字面（ADR-6）。

覆盖的六条不变量
----------------
R1 计划：给定「3 期 + 3 份快照」的运行记录，重跑第 2 期 ⇒ 回到第 2 期之前的快照、
   重跑日期 = 第 2、3 期（**该期之后的期次必须整段重算**：期次是增量依赖链）。
R2 拒答：没有快照的记录 / 快照已被清理 / 期次越界 / 期次非法 ⇒ 一律 ``ok=False``
   且**理由非空**（**读不到 ≠ 可以重跑**；静默放行 = 静默假绿）。
R3 留快照：第 N 轮之前留一份**磁盘上真实存在**的快照；留快照失败**只降级**
   （返回 None，不抛）—— 快照是旁路，不该让主流程失败。
R4 运行前恢复：**顺序不可颠倒**（先关 WPS 里已打开的汇总表，再覆盖磁盘文件）；
   汇总表在 WPS 里有**未保存改动** ⇒ **拒绝**且**不动数据**。
R5 路径防穿越：快照不在本汇总表的备份目录内 ⇒ 拒绝（不能拿任意文件覆盖汇总表）。
R6 文案诚实：计划文案必须说清"之前的数据不变"；恢复前备份没生成 ⇒ 必须说
   "**无法再撤销**"（沿用成功文案里的「可再撤销」就是本仓明令禁止的说谎）。
"""
from __future__ import annotations

import os
import sys
import types
from pathlib import Path

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (os.path.join(PROJECT_ROOT, "src"), PROJECT_ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import pytest  # noqa: E402

from monitor_tool.core import rerun_period  # noqa: E402


# --------------------------------------------------------------------------- #
# 夹具
# --------------------------------------------------------------------------- #
def _make_record(tmp_path, *, rounds=3, with_points=True, snapshots=None):
    """造一份运行记录（3 期、每期一份快照）。

    :param snapshots: 每期的快照是否真实存在（默认都存在）
    :return: (记录 dict, 快照路径列表)
    """
    tpl = tmp_path / "汇总表.xlsm"
    tpl.write_bytes(b"x")
    snaps = []
    points = []
    for i in range(1, rounds + 1):
        snap = tmp_path / ("snap%d.xlsm" % i)
        snap.write_bytes(("第%d期之前" % i).encode("utf-8"))
        snaps.append(str(snap))
        if with_points:
            points.append({"round": i, "date": "2026-01-0%d" % i,
                           "snapshot": str(snap), "createdAt": "2026-01-01T00:00:00"})
    rec = {
        "schema": "run-record-v2",
        "appended_dates": ["2026-01-0%d" % i for i in range(1, rounds + 1)],
        "rerun_points": points,
        "template_path": str(tpl),
    }
    return rec, snaps, str(tpl)


class _FakeWb:
    """假工作簿：只实现本套件用到的几个属性。

    ⚠ 假工作簿**默认没有** ``SaveCopyAs``（公共名）⇒ 走"接口不存在 ⇒ 如实降级"
    那条路径；需要成功路径的用例用 :func:`_attach_save_copy` 装上。
    真机 WPS **有**这个接口（2026-10-24 真机实测：产物条目数与源文件一致 ⇒ 副本完整）。
    """

    def __init__(self, *, saved=True, fail_save=False, fail_copy=False):
        self.Saved = saved
        self._fail_save = fail_save
        self._fail_copy = fail_copy
        self.closed = False
        self.save_calls = 0
        self.copy_calls: list[str] = []

    def Save(self):  # noqa: N802 - 与 COM 接口同名
        self.save_calls += 1
        if self._fail_save:
            raise RuntimeError("模拟保存失败")

    def Close(self, SaveChanges=True):  # noqa: N802 - 与 COM 接口同名
        self.closed = True
        self.close_save_changes = SaveChanges

    def _save_copy_as(self, path):  # noqa: N802 - 与 COM 接口同名
        self.copy_calls.append(path)
        if self._fail_copy:
            raise RuntimeError("模拟另存副本失败")
        with Path(path).open("wb") as fh:
            fh.write("内存态副本".encode("utf-8"))


def _attach_save_copy(wb):
    """给假工作簿装上公共名 ``SaveCopyAs``（模拟真机 WPS 支持该接口）。"""
    wb.SaveCopyAs = wb._save_copy_as  # type: ignore[attr-defined]
    return wb


# --------------------------------------------------------------------------- #
# R1 计划
# --------------------------------------------------------------------------- #
def test_plan_rerun_rolls_back_to_snapshot_and_reruns_that_period_onward(tmp_path):
    """R1：重跑第 2 期 ⇒ 回退到第 2 期之前的快照、重跑第 2~3 期。"""
    rec, snaps, _tpl = _make_record(tmp_path)
    plan = rerun_period.plan_rerun(rec, 2)
    assert plan["ok"] is True, plan
    assert plan["snapshot"] == snaps[1], "必须回退到**第 2 期之前**那一份快照"
    assert plan["dates"] == ["2026-01-02", "2026-01-03"], plan
    assert plan["rounds"] == 2
    assert plan["targetDate"] == "2026-01-02"


def test_plan_rerun_last_period_reruns_only_that_period(tmp_path):
    """R1 边界：重跑最后一期 ⇒ 只重跑 1 期（不影响其它期）。"""
    rec, _snaps, _tpl = _make_record(tmp_path)
    plan = rerun_period.plan_rerun(rec, 3)
    assert plan["ok"] is True, plan
    assert plan["dates"] == ["2026-01-03"]
    assert plan["rounds"] == 1


# --------------------------------------------------------------------------- #
# R2 拒答（读不到 ≠ 可以重跑）
# --------------------------------------------------------------------------- #
def test_plan_without_points_is_refused_with_reason(tmp_path):
    """R2：没有每轮快照的旧记录 ⇒ 明确拒答（不得静默放行）。"""
    rec, _snaps, _tpl = _make_record(tmp_path, with_points=False)
    plan = rerun_period.plan_rerun(rec, 1)
    assert plan["ok"] is False
    assert plan["reason"], "拒答必须给出理由"
    assert plan["dates"] == []


def test_plan_with_missing_snapshot_file_is_refused(tmp_path):
    """R2：快照文件已被清理 ⇒ 拒答，且理由要说明"文件已不存在"。"""
    rec, snaps, _tpl = _make_record(tmp_path)
    os.remove(snaps[0])
    plan = rerun_period.plan_rerun(rec, 1)
    assert plan["ok"] is False
    assert "不存在" in plan["reason"]


def test_plan_out_of_range_round_is_refused(tmp_path):
    """R2：期次越界（记录只有 3 期，却要重跑第 5 期）⇒ 拒答。"""
    rec, _snaps, _tpl = _make_record(tmp_path)
    plan = rerun_period.plan_rerun(rec, 5)
    assert plan["ok"] is False
    assert plan["reason"]


def test_plan_invalid_round_is_refused(tmp_path):
    """R2：期次不是整数 / 小于 1 ⇒ 拒答（不得当成"普通运行"）。"""
    rec, _snaps, _tpl = _make_record(tmp_path)
    for bad in ("abc", 0, -1, None):
        plan = rerun_period.plan_rerun(rec, bad)
        assert plan["ok"] is False, bad
        assert plan["reason"], bad


# --------------------------------------------------------------------------- #
# R3 留快照
# --------------------------------------------------------------------------- #
def test_capture_round_snapshot_writes_real_file(tmp_path):
    """R3：第 N 轮之前留一份**磁盘上真实存在**的快照，并登记成快照点。"""
    tpl = tmp_path / "汇总表.xlsm"
    tpl.write_bytes("汇总表内容".encode("utf-8"))
    wb = _attach_save_copy(_FakeWb())
    ctx = types.SimpleNamespace(wb=wb, template_path=str(tpl))
    point = rerun_period.capture_round_snapshot(ctx, 2)
    assert point is not None
    assert point["round"] == 2
    assert os.path.isfile(point["snapshot"]), "快照必须真的落盘"
    assert open(point["snapshot"], "rb").read() == "内存态副本".encode("utf-8")
    # 🔴 **原文件不得被落盘**（S12「外部改动不被覆写」的数据安全承诺）
    assert wb.save_calls == 0, "留快照**不得** Save 原文件（会把外部改动抹掉）"
    assert len(wb.copy_calls) == 1


def test_capture_round_snapshot_never_saves_original_file(tmp_path):
    """R3：``SaveCopyAs`` 不可用 ⇒ 如实降级，**且绝不退回 Save** 覆写原文件。"""
    tpl = tmp_path / "汇总表.xlsm"
    tpl.write_bytes("汇总表内容".encode("utf-8"))
    wb = _FakeWb()          # 没有公共名 SaveCopyAs
    ctx = types.SimpleNamespace(wb=wb, template_path=str(tpl))
    assert rerun_period.capture_round_snapshot(ctx, 1) is None
    assert wb.save_calls == 0, "接口缺失时**不得**改用 Save（那会覆写外部改动）"


def test_capture_round_snapshot_failure_only_degrades(tmp_path):
    """R3：另存副本失败**只降级**（返回 None），不得抛异常打断主流程。"""
    tpl = tmp_path / "汇总表.xlsm"
    tpl.write_bytes(b"x")
    wb = _attach_save_copy(_FakeWb(fail_copy=True))
    ctx = types.SimpleNamespace(wb=wb, template_path=str(tpl))
    assert rerun_period.capture_round_snapshot(ctx, 1) is None
    assert wb.save_calls == 0


def test_prune_snapshots_keeps_only_marked_files(tmp_path):
    """R3：清理只删**带快照标记**的文件，且按份数保留最新的。"""
    tpl = tmp_path / "汇总表.xlsm"
    tpl.write_bytes(b"x")
    bdir = rerun_period.snapshot_dir(str(tpl))
    os.makedirs(bdir, exist_ok=True)
    keep_me = os.path.join(bdir, "汇总表.自动备份_20260101-000000-000000.xlsm")
    Path(keep_me).open("wb").write("用户的备份".encode("utf-8"))
    made = []
    for i in range(5):
        made.append(rerun_period.copy_snapshot(str(tpl), i + 1,
                                               stamp="2026010%d-000000-000000" % (i + 1)))
    removed = rerun_period.prune_snapshots(str(tpl), keep=2)
    assert len(removed) == 3, removed
    assert os.path.isfile(keep_me), "**不得**删掉用户自己的备份"
    assert os.path.isfile(made[-1]) and os.path.isfile(made[-2])
    assert not os.path.isfile(made[0])


# --------------------------------------------------------------------------- #
# R4/R5 运行前恢复
# --------------------------------------------------------------------------- #
def _write_zip(path, token: str) -> None:
    """写一个**合法 zip**（payload.txt 装 token）。

    【2026-12-11 · F1-3】恢复路径新增 zip 结构完整性校验 ⇒ 走恢复链的夹具
    必须是合法 zip；文本「内容」用 payload 承载，断言仍按内容语义比对。
    """
    import zipfile

    with zipfile.ZipFile(str(path), "w", zipfile.ZIP_STORED) as zf:
        zf.writestr("payload.txt", token)


def _zip_token(path) -> str:
    """读回 ``_write_zip`` 写入的内容 token。"""
    import zipfile

    with zipfile.ZipFile(str(path)) as zf:
        return zf.read("payload.txt").decode("utf-8")


def _prepare_restore(tmp_path):
    """造一份「汇总表 + 快照」；返回 (汇总表路径, 快照路径)。"""
    tpl = tmp_path / "汇总表.xlsm"
    _write_zip(tpl, "当前版本")
    snap = rerun_period.copy_snapshot(str(tpl), 1, stamp="20260101-000000-000000")
    _write_zip(Path(snap), "第1期之前")
    return str(tpl), snap


def test_restore_refuses_when_snapshot_outside_backup_dir(tmp_path):
    """R5：快照不在本汇总表的备份目录内 ⇒ 拒绝（不能拿任意文件覆盖汇总表）。"""
    tpl, _snap = _prepare_restore(tmp_path)
    outside = tmp_path / "别处.xlsm"
    # 合法 zip：若快照路径校验被移除，恢复链会接受它并覆盖汇总表 ⇒ 本条转红（旧用例用非 zip
    # 字节会被下游 `assert_backup_zip_intact` 兜住，导致「路径校验失效」无法被检出，2026-12-30 夜间
    # guard-discrimination 抓到的判别力缺口）。
    _write_zip(outside, "恶意")
    with pytest.raises(RuntimeError, match="不可信|备份目录"):
        rerun_period.restore_snapshot_before_open(
            None, tpl, str(outside), find_open=lambda a, p: None)
    assert _zip_token(tpl) == "当前版本", "拒绝时**不得**动汇总表"


def test_restore_refuses_when_workbook_has_unsaved_changes(tmp_path):
    """R4：汇总表在 WPS 里有未保存改动 ⇒ 拒绝，且**文件不被覆盖**。"""
    tpl, snap = _prepare_restore(tmp_path)
    wb = _FakeWb(saved=False)
    with pytest.raises(RuntimeError):
        rerun_period.restore_snapshot_before_open(
            None, tpl, snap, find_open=lambda a, p: wb)
    assert wb.closed is False, "未保存时**不得**替用户关掉窗口"
    assert _zip_token(tpl) == "当前版本", "拒绝时**不得**动汇总表"


def test_restore_closes_workbook_then_restores_file(tmp_path):
    """R4：已保存 ⇒ 先关 WPS 里打开的汇总表，再把文件恢复成快照内容。"""
    tpl, snap = _prepare_restore(tmp_path)
    wb = _FakeWb(saved=True)
    res = rerun_period.restore_snapshot_before_open(
        None, tpl, snap, find_open=lambda a, p: wb)
    assert wb.closed is True, "必须先关闭 WPS 里打开的汇总表"
    assert res["restored"] is True
    assert res["closed"] is True
    assert _zip_token(tpl) == "第1期之前"


def test_restore_message_says_cannot_undo_when_prebackup_missing():
    """R6：恢复前的自动备份没生成 ⇒ 文案必须说"无法再撤销"（不得说谎）。"""
    msg = rerun_period.restore_message({"restored": True, "closed": True, "preBackup": None})
    assert "无法再撤销" in msg
    ok_msg = rerun_period.restore_message(
        {"restored": True, "closed": True, "preBackup": "汇总表.自动备份_x.xlsm"})
    assert "无法再撤销" not in ok_msg
    assert "撤销" in ok_msg


# --------------------------------------------------------------------------- #
# R6 计划文案
# --------------------------------------------------------------------------- #
def test_plan_message_states_earlier_periods_unchanged(tmp_path):
    """R6：计划文案必须说清"该期之前的数据不会被改动"。"""
    rec, _snaps, _tpl = _make_record(tmp_path)
    msg = rerun_period.rerun_plan_message(rerun_period.plan_rerun(rec, 2))
    assert "之前" in msg and "不会" in msg, msg
    assert "第 2 期" in msg


def test_options_list_marks_missing_snapshot_but_still_lists_it(tmp_path):
    """R2 补充：快照已被清理的期次**仍然列出**，但标明不可重跑。"""
    rec, snaps, _tpl = _make_record(tmp_path)
    os.remove(snaps[0])
    items = rerun_period.list_rerun_options(rec)
    assert [it["round"] for it in items] == [1, 2, 3]
    assert items[0]["snapshotExists"] is False, "快照没了必须标出来"
    assert items[1]["snapshotExists"] is True


# ---------------------------------------------------------------------------
# run_all_tests 的退出码契约垫片。
# ⚠ 删掉这段 = 门禁静默失效：`run_all_tests.run_one()` 以子进程跑本脚本并取退出码；
#   缺了垫片时子进程**只定义函数就退出**（零输出）⇒ 主入口判 EMPTY（红），
#   而 `pytest tests` 聚合跑却全绿 ⇒ 两条入口给出相反结论（极易误判成「代码问题」）。
# ---------------------------------------------------------------------------
def test_rerun_option_fills_date_even_when_round_is_below_length():
    """`round < len(dates)` 时也必须按序填日期（链式比较的第二段不能翻向）。

    ⚠ `0 < rno <= len(dates)` 改成 `0 < rno >= len(dates)` 后，只有"最后一期及以后"才填日期
      ⇒ 前几期的日期全空 ⇒ 界面显示"无可重跑日期"，用户以为记录损坏。
      既有用例恰好用的是 `round == len(dates)`（2/2），**边界点重合** ⇒ 变异看不出来。
    """
    rec = {"appended_dates": ["A", "B", "C"],
           "rerun_points": [{"round": 1, "date": "", "snapshot": ""}]}
    got = rerun_period.list_rerun_options(rec)
    assert got[0]["date"] == "A", "第 1 期应取序列第 1 项；实际=%r" % (got[0]["date"],)


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))


# --------------------------------------------------------------------------- #
# §404：快照/计划/文案的判据边界（算子级变异首跑 33/53，20 个存活体）
#   存量 16 条覆盖了"主链路"（计划/拒答/留快照/恢复顺序/防穿越/文案诚实），
#   存活体集中在**兜底默认值、保留份数边界、期次-日期配对、文案里嵌的数字**四处。
# --------------------------------------------------------------------------- #
def test_snapshot_filename_uses_given_stamp_and_never_writes_none(tmp_path):
    """快照文件名：给了时间戳就用它；没给必须现算（**不许出现字面 None**）。

    缺陷背景（§404 存活体 cmp-001）：``if stamp is None:`` 写成 ``is not None``
    ⇒ 判据整个反过来：不传时时间戳保持 None（文件名变成 ``…_第3轮_None.xlsm``，
    同轮重跑会**互相覆盖**）；传了反而被现算值覆盖（测试注入的固定值失效 ⇒ 断言永远对不上）。
    """
    tpl = str(tmp_path / "汇总表.xlsm")
    name = rerun_period.snapshot_filename(tpl, 3, "20260101-000000-000000")
    assert name.endswith("_20260101-000000-000000.xlsm"), "注入的时间戳必须原样用上；实际=%r" % (name,)
    assert "第3轮" in name, "期次必须写进文件名（用户一眼看出是哪一期之前）"

    auto = rerun_period.snapshot_filename(tpl, 3)
    assert "None" not in auto, "没传时间戳时必须现算，不许写出字面 None；实际=%r" % (auto,)
    assert auto != rerun_period.snapshot_filename(tpl, 3), "两次调用必须得到不同名字（否则同轮互相覆盖）"


def test_prune_keeps_nothing_removed_when_under_limit_or_zero(tmp_path):
    """保留份数：``keep <= 0`` 表示**不裁剪**；份数不足上限时**一个都不删**。

    缺陷背景（§404 存活体 cmp-003 / bool-001）：
      · ``keep <= 0 or ...`` 的 ``<=`` 写成 ``<`` ⇒ ``keep=0`` 会去裁（把快照全删）；
      · ``or`` 写成 ``and`` ⇒ 只要"份数未超上限"就不再早返回，转而算
        ``names[: len - keep]``，``len - keep`` 为负时变成"除了最后一个全删"
        ⇒ **专删最旧的那份**（恰恰是用户最需要的那份回退点）。
    """
    tpl = tmp_path / "汇总表.xlsm"
    tpl.write_bytes(b"x")
    d = Path(rerun_period.snapshot_dir(str(tpl)))
    d.mkdir(parents=True, exist_ok=True)
    made = []
    for i in (1, 2):
        p = d / ("汇总表%s第%d轮_2026010%d-000000-000000.xlsm"
                 % (rerun_period.SNAPSHOT_MARKER, i, i))
        p.write_bytes(b"s")
        made.append(p)

    assert rerun_period.prune_snapshots(str(tpl), keep=0) == [], "keep=0 表示不裁剪"
    assert all(p.exists() for p in made), "keep=0 时一份都不许删"

    assert rerun_period.prune_snapshots(str(tpl), keep=3) == [], (
        "份数（2）未超上限（3）时不许删任何一份")
    assert all(p.exists() for p in made), "未超上限时文件必须都在"


def test_capture_returns_none_before_touching_disk_when_context_incomplete(tmp_path, monkeypatch):
    """上下文不全（``wb`` 缺失 / 路径为空）时必须**在碰磁盘之前**返回 None。

    缺陷背景（§404 存活体 bool-003）：``if wb is None or not path:`` 的 ``or`` 写成 ``and``
    ⇒ 只有"两者都缺"才早返回；只缺一个时会继续建备份目录、算文件名、
    再去 `getattr(wb, "SaveCopyAs")` ⇒ 在 ``wb=None`` 时留下一条误导性的
    "本次会话不支持 SaveCopyAs"日志（真因是上下文没建好），且白白创建目录。
    """
    logs: list[str] = []
    monkeypatch.setattr(rerun_period, "_disk_log", logs.append)
    tpl = tmp_path / "汇总表.xlsm"
    tpl.write_bytes(b"x")

    ctx = types.SimpleNamespace(wb=None, template_path=str(tpl), result=None)
    assert rerun_period.capture_round_snapshot(ctx, 1) is None
    assert logs == [], "上下文不全时不该留任何日志（会被误读成「接口不支持」）；实际=%r" % (logs,)
    assert not Path(rerun_period.snapshot_dir(str(tpl))).exists(), (
        "上下文不全时不该创建备份目录")


def test_options_pair_round_with_date_and_keep_recorded_date(tmp_path):
    """期次与日期必须**按序号配对**，且记录里已有的日期不许被日期序列覆盖。

    缺陷背景（§404 存活体 cmp-009 / cmp-010 / bool-008 / bool-009 / not-011）：
      · ``0 < rno <= len(dates)`` 的 ``0 <`` 写成 ``0 <=`` ⇒ 第 **0** 期（脏记录）
        会取到 ``dates[-1]``（**最后一期**）当自己的日期 ⇒ 界面把"未知期次"显示成最后一期；
      · ``rno <= len(dates)`` 写成 ``<`` ⇒ 恰好是最后一期时取不到日期（显示空）；
      · ``date = str(p.get("date") or "")`` 的 ``or`` 写成 ``and`` ⇒ 记录里**有**日期时
        反而得到空串，紧接着被日期序列覆盖成**别的期**的日期；
      · ``if not date and ...`` 的 ``and`` 写成 ``or`` / 删掉 ``not`` ⇒ 有日期的行也被覆盖。
    """
    # ⚠ 记录里的日期必须与 `appended_dates` **不同**：两者相同时"覆盖与否"看不出差别
    #   （本轮首版就是这么漏杀 bool-008 的）。
    rec, _snaps, _tpl = _make_record(tmp_path, rounds=2)
    for i, pt in enumerate(rec["rerun_points"], start=1):
        pt["date"] = "记录日期%d" % i
    opts = rerun_period.list_rerun_options(rec)
    assert [o["date"] for o in opts] == ["记录日期1", "记录日期2"], (
        "记录里的日期必须原样保留（不许被日期序列覆盖）；实际=%r" % ([o["date"] for o in opts],))

    # 记录里没写日期 ⇒ 按序取日期序列
    rec2 = {"appended_dates": ["A", "B"],
            "rerun_points": [{"round": 2, "date": "", "snapshot": ""}]}
    assert rerun_period.list_rerun_options(rec2)[0]["date"] == "B", "第 2 期应取序列第 2 项"

    # 脏记录：第 0 期没有对应日期 ⇒ 必须留空，不许拿最后一期顶
    rec3 = {"appended_dates": ["A", "B"],
            "rerun_points": [{"round": 0, "date": "", "snapshot": ""}]}
    assert rerun_period.list_rerun_options(rec3)[0]["date"] == "", (
        "第 0 期没有日期可配，不许拿 dates[-1] 顶上；实际=%r"
        % (rerun_period.list_rerun_options(rec3)[0]["date"],))


def test_plan_message_numbers_and_dates_are_not_swallowed(tmp_path):
    """计划文案里的**期次号与日期区间**必须都在（兜底默认值不能被 `and` 吃掉）。

    缺陷背景（§404 存活体 bool-013 / bool-015 / bool-016 / bool-017 / bool-018 / bool-019 / cmp-015）：
      · ``plan.get("roundNo") or 0`` 系列写成 ``and`` ⇒ 期次号恒变 **0**（"将回到第 0 期"）；
      · ``list(plan.get("dates") or [])`` 写成 ``and`` ⇒ 日期列表恒空 ⇒ 区间写成 ``（ ~ ）``；
      · ``roundNo - 1`` 里的 ``or 0`` 也写成 ``and`` ⇒ "第 -1 期之前的数据不会被改动"；
      · ``if rounds <= 1:`` 写成 ``<`` ⇒ **单期**重跑也走"整段重算"那句话
        （用户以为会动很多期，反而不敢点）；``reason or "无法重跑（原因不明）"``
        写成 ``and`` ⇒ 失败文案变空白，用户只看到一句空话。
    """
    plan = {"ok": True, "roundNo": 3, "rounds": 3,
            "dates": ["2026-01-03", "2026-01-04", "2026-01-05"]}
    msg = rerun_period.rerun_plan_message(plan)
    # ⚠ 这句话里"第 N 期"出现三次（回到第 N 期 / 重跑第 N 期 / 第 N-1 期）⇒
    #   只写 `"第 3 期" in msg` 会被另一处命中而漏杀（本轮实测）⇒ 必须按整句断。
    assert msg.startswith("将回到第 3 期之前的状态"), "回到哪一期不许丢；实际=%r" % (msg,)
    assert "并重跑第 3 期及其之后的 3 期" in msg, "重跑范围不许丢；实际=%r" % (msg,)
    assert "2026-01-03" in msg and "2026-01-05" in msg, "日期区间必须写出；实际=%r" % (msg,)
    assert "第 2 期" in msg, "必须说明「第 2 期之前的数据不会被改动」；实际=%r" % (msg,)
    assert "3 期" in msg

    single = {"ok": True, "roundNo": 2, "rounds": 1, "dates": ["2026-01-02"]}
    msg1 = rerun_period.rerun_plan_message(single)
    assert msg1.startswith("将回到第 2 期之前的状态"), (
        "单期文案里的期次号也不许丢（`or 0`→`and` 会让它变第 0 期）；实际=%r" % (msg1,))
    assert "重跑该期" in msg1 and "及其之后" not in msg1, (
        "单期重跑必须用单期文案（`<=`→`<` 会让它走整段重算那句）；实际=%r" % (msg1,))

    assert rerun_period.rerun_plan_message({"ok": False, "reason": ""}) == "无法重跑（原因不明）", (
        "失败但没有原因时必须给兜底文案，不许空白")
    assert rerun_period.rerun_plan_message({"ok": False, "reason": "快照没了"}) == "快照没了"


def test_restore_result_reports_snapshot_name_when_backup_name_missing(tmp_path, monkeypatch):
    """恢复结果的 ``backup`` 字段：备份名缺失时必须回落成**快照文件名**（不许空）。

    缺陷背景（§404 存活体 bool-004 / bool-005）：``res.get("backup") or os.path.basename(snapshot)``
    的 ``or`` 写成 ``and`` ⇒ 备份名非空时反而得到空串 ⇒ 用户看到"已回到重跑快照状态："后面
    什么都没有（不知道回到了哪一份），恢复日志也无法对账。
    """
    tpl = tmp_path / "汇总表.xlsm"
    tpl.write_bytes(b"x")
    d = Path(rerun_period.snapshot_dir(str(tpl)))
    d.mkdir(parents=True, exist_ok=True)
    snap = d / ("汇总表%s第1轮_20260101-000000-000000.xlsm" % rerun_period.SNAPSHOT_MARKER)
    snap.write_bytes(b"snap")

    monkeypatch.setattr(rerun_period.core_backup, "restore_from_backup",
                        lambda t, s: {"restored": True, "backup": "", "preBackup": "P"})
    res = rerun_period.restore_snapshot_before_open(
        object(), str(tpl), str(snap), find_open=lambda _a, _p: None)
    assert res["backup"] == snap.name, (
        "备份名缺失时必须回落成快照文件名；实际=%r" % (res["backup"],))
    assert snap.name in rerun_period.restore_message(res), (
        "给用户的那句话里必须能看出回到了哪一份；实际=%r"
        % (rerun_period.restore_message(res),))


def test_snapshot_path_validation_rejects_marker_outside_backup_dir(tmp_path):
    """防穿越：**名字带快照标记但不在本表备份目录内**的文件必须被拒。

    缺陷背景（§404 存活体 bool-020）：``os.path.dirname(target) == base and SNAPSHOT_MARKER in ...``
    的 ``and`` 写成 ``or`` ⇒ 只要"目录对"**或**"名字带标记"就放行
    ⇒ 任意目录下起个像快照名的文件就能被当成恢复源**覆盖汇总表**
    （与 §404 的 R5 不变量直接冲突：不能拿任意文件覆盖汇总表）。
    """
    tpl = tmp_path / "汇总表.xlsm"
    tpl.write_bytes(b"x")
    outside = tmp_path / "其它目录"
    outside.mkdir()
    evil = outside / ("汇总表%s第1轮_x.xlsm" % rerun_period.SNAPSHOT_MARKER)
    evil.write_bytes(b"evil")
    assert rerun_period.snapshot_path_is_valid(str(tpl), str(evil)) is False, (
        "名字带标记但不在备份目录内 ⇒ 必须拒绝（否则可用任意文件覆盖汇总表）")

    d = Path(rerun_period.snapshot_dir(str(tpl)))
    d.mkdir(parents=True, exist_ok=True)
    plain = d / "用户自己的备份.xlsm"
    plain.write_bytes(b"p")
    assert rerun_period.snapshot_path_is_valid(str(tpl), str(plain)) is False, (
        "在备份目录内但没有快照标记 ⇒ 也要拒绝（不是本功能产生的文件）")

    good = d / ("汇总表%s第1轮_x.xlsm" % rerun_period.SNAPSHOT_MARKER)
    good.write_bytes(b"g")
    assert rerun_period.snapshot_path_is_valid(str(tpl), str(good)) is True
