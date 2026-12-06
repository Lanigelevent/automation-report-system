# -*- coding: utf-8 -*-
"""**逐套件结果落盘**（`logs/e2e_run_records.json`）的行为级守卫。

背景（2026-10-23 · 测试者审查 F9）
----------------------------------
真机证据链此前只有 ``exitCode`` 与由**命令行字符串**推导的 verdict ⇒
答不了「18 个真机套件真跑过吗、**哪几个没过**」。
⇒ 现在逐套件结果落盘，``tools/_write_e2e_evidence.py`` 据此给出 ``suites`` 摘要。

⚠ **本套件要堵的是"写"那一半的缺口**
------------------------------------
F9 修的是「证据链看起来是绿的」（verdict 只看命令行字符串）。但如果落盘
**没有守卫** ⇒ 有人把落盘代码删掉 ⇒ 证据文件**照样生成**，只是 ``suites``
静默变成空 dict ⇒ **看起来还是绿的** ⇒ **与 F9 要修的病是同一种**。

⇒ 故本套件钉住五件事：

  ① **跑者真的落盘了**（直接调用 ``run_all_tests._persist_run_records`` 并读回产物）；
  ② **写进去的读得回来**（往返一致）；
  ③ **摘要答得出"哪几个没过"**（失败清单必须指名道姓）；
  ④ **状态大小写不敏感**（``"fail"`` 若被漏判 ⇒ 失败被**静默放过**）；
  ⑤ **顺序颠倒也有救**（真机批次归档副本 + 读侧回退 —— §134 实测场景，
     见文件末尾「F-3」段）。

⚠ **ADR-6**：全部为**行为级**判据（真实调用 + 产物读回），
**不新增**读源码文本做字面断言的守卫。
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
for _p in (_ROOT, _ROOT / "src", _ROOT / "tests"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import run_all_tests as rat  # noqa: E402
from _run_records import (  # noqa: E402
    DETAIL_MAX,
    build_rows,
    new_identity,
    read_identity,
    read_run_meta,
    read_run_records,
    same_head,
    summarize_run_records,
    write_run_records,
)

_ROWS = [
    {"name": "E2E 甲", "ok": True, "status": "PASS", "detail": "10 passed"},
    {"name": "E2E 乙", "ok": False, "status": "FAIL", "detail": "boom"},
    {"name": "E2E 丙", "ok": True, "status": "SKIPPED", "detail": "no wps"},
]


def test_runner_really_persists_the_file(tmp_path) -> None:
    """① **跑者真的落盘了**（不是"应该会落"，是产物读回）。

    ⚠ 这是 F9 的"写"那一半的**唯一**保证：直接调用跑者自己的落盘函数，
    再把产物读回来 ⇒ 落盘被删/被改坏都会当场判红。
    """
    out = tmp_path / "e2e_run_records.json"
    rat._persist_run_records(
        [("E2E 甲", True, "10 passed", "PASS"),
         ("E2E 乙", False, "boom", "FAIL")],
        [{"name": "E2E 甲", "rel": "verify_x.py", "status": "PASS",
          "counts": {"passed": 10}}],
        path=str(out),
    )
    assert out.is_file(), "跑者必须真的把逐套件结果写到磁盘上：%s" % (out,)
    data = json.loads(out.read_text(encoding="utf-8"))
    assert "results" in data, data
    names = [r.get("name") for r in data["results"]]
    assert "E2E 甲" in names and "E2E 乙" in names, names


def test_write_then_read_roundtrip(tmp_path) -> None:
    """② 写进去的**读得回来**（往返一致）。"""
    out = tmp_path / "rec.json"
    rows = build_rows([("E2E 甲", True, "10 passed", "PASS")],
                      [{"name": "E2E 甲", "rel": "verify_x.py",
                        "status": "PASS", "counts": {"passed": 10}}])
    write_run_records(rows, str(out))
    back = read_run_records(str(out))
    assert len(back) == len(rows), (len(back), len(rows))
    assert back[0]["name"] == "E2E 甲", back
    assert back[0]["status"] == "PASS", back


def test_summary_names_the_failed_suites() -> None:
    """③ 摘要必须**指名道姓**说出"哪几个没过"（否则答不了审计问题）。"""
    s = summarize_run_records(_ROWS)
    assert s["total"] == 3, s
    assert s["passed"] == 1, s
    assert s["failed"] == ["E2E 乙"], s
    assert s["skipped"] == ["E2E 丙"], s


def test_summary_status_is_case_insensitive() -> None:
    """④ 状态**大小写不敏感** ⇒ ``"fail"`` 不得被漏判成"没失败"。

    ⚠ 这条是**静默放过失败**的最后一道闸：若比较忘了 ``.upper()``，
    小写状态会被算成"既没通过也没失败" ⇒ 失败清单为空 ⇒ **证据链看起来是绿的**。
    """
    s = summarize_run_records([{"name": "X", "status": "fail"},
                               {"name": "Y", "status": "Pass"},
                               {"name": "Z", "status": " skipped "}])
    assert s["failed"] == ["X"], s
    assert s["passed"] == 1, s
    assert s["skipped"] == ["Z"], s


def test_missing_file_reads_empty_instead_of_raising(tmp_path) -> None:
    """读不到 ⇒ 返回**空列表**（不抛错、不编造）。

    ⚠ 空列表 ⇒ 证据文件的 ``suites`` 是空 dict ⇒ **一眼能看出**"这轮没有逐套件记录"，
    而不是被当成"全部通过"。
    """
    assert read_run_records(str(tmp_path / "根本不存在.json")) == []


def test_detail_is_truncated(tmp_path) -> None:
    """超长失败现场必须**截断**（否则一个套件的日志能把证据文件撑爆）。"""
    out = tmp_path / "rec.json"
    rows = build_rows([("E2E 乙", False, "x" * (DETAIL_MAX * 3), "FAIL")], [])
    write_run_records(rows, str(out))
    back = read_run_records(str(out))
    assert len(back[0]["detail"]) == DETAIL_MAX, len(back[0]["detail"])


def test_build_rows_keeps_both_granularities() -> None:
    """两类记录（套件级 / 计数级）**都**保留 ⇒ 两种粒度都能审计。"""
    rows = build_rows([("E2E 甲", True, "ok", "PASS")],
                      [{"name": "E2E 甲", "rel": "verify_x.py", "status": "PASS",
                        "counts": {"passed": 10}}])
    assert len(rows) == 2, rows
    assert rows[0]["name"] == "E2E 甲" and rows[0]["detail"] == "ok", rows
    assert rows[1]["rel"] == "verify_x.py", rows
    assert rows[1]["counts"] == {"passed": 10}, rows


def test_tool_and_runner_share_one_format() -> None:
    """写侧与读侧**共用同一份格式**（单一事实源）。

    ⚠ 若两侧各写一份 ⇒ 改一处漏一处没有告警（§86 轮 F3「COM 展平双份实现」同型教训）。
    ⇒ 判据：工具用的 ``read_run_records`` / ``summarize_run_records``
    **就是** ``tests/_run_records.py`` 里那两个（**同一函数对象**，不是"看起来一样"）。
    """
    sys.path.insert(0, os.path.join(str(_ROOT), "tools"))
    import _write_e2e_evidence as ev  # noqa: PLC0415

    assert ev.read_run_records is read_run_records, "读侧没共用单一事实源"
    assert ev.summarize_run_records is summarize_run_records, "摘要没共用单一事实源"


# --------------------------------------------------------------------------- #
# 【2026-10-23 · F9 第二层】**陈旧记录**防线
#
# 缺口形态：逐套件记录是**跑者**写下的 ⇒ 批次中途崩掉时它压根不会被更新
# ⇒ 读侧若不核对，就会把**上一轮**的记录（"123 套件全过"）贴到**本轮**的 rc 上
# ⇒ 证据链**看起来是绿的** ⇒ 与 F9 要修的病**是同一种**。
#
# ⇒ 判据：① 跑者落盘时必须带上**本轮身份**（exitCode / withE2E）；
#         ② 记录与本轮 rc 对不上 ⇒ 必须报出问题**且不采信该摘要**；
#         ③ 要求跑真机却没有任何记录 ⇒ 必须报出问题（无法证明真跑过）。
# --------------------------------------------------------------------------- #
def test_records_carry_this_round_identity(tmp_path) -> None:
    """① 跑者落盘时必须带上**本轮身份**（否则读侧无从核对）。"""
    out = tmp_path / "rec.json"
    rat._persist_run_records(
        [("E2E 甲", True, "10 passed", "PASS")], [],
        path=str(out), exit_code=0, with_e2e=True)
    meta = read_run_meta(str(out))
    assert meta.get("exitCode") == 0, meta
    assert meta.get("withE2E") is True, meta


def test_stale_records_are_rejected() -> None:
    """② **陈旧记录**必须被识破：报出问题 **且** 证据里不挂那份摘要。"""
    sys.path.insert(0, os.path.join(str(_ROOT), "tools"))
    import _write_e2e_evidence as ev  # noqa: PLC0415

    issues = ev.check_records_consistency(
        {"exitCode": 1, "withE2E": True}, rc=0, args="--with-e2e --with-pack")
    assert issues, "记录 exitCode=1 与本轮 rc=0 不符 ⇒ 必须报出问题"
    assert any("另一轮" in i for i in issues), issues


def test_missing_records_when_e2e_requested_is_reported() -> None:
    """③ 要求跑真机却**没有**逐套件记录 ⇒ 必须报出问题（无法证明真跑过）。"""
    sys.path.insert(0, os.path.join(str(_ROOT), "tools"))
    import _write_e2e_evidence as ev  # noqa: PLC0415

    issues = ev.check_records_consistency({}, rc=0, args="--with-e2e --with-pack")
    assert issues, "没有逐套件记录却要求跑真机 ⇒ 必须报出问题"
    # ⚠ 反面对照：**没要求**跑真机时（SKIPPED 轮次）没有记录是**正常**的 ⇒ 不得误报
    assert ev.check_records_consistency({}, rc=0, args="--with-pack") == []


def test_partial_snapshot_is_a_third_state_not_a_fallback(tmp_path, monkeypatch) -> None:
    """【§262 · A-32③】半程快照（批次被砍）⇒ **第三态**：不采信，也**不回退归档**。

    为什么（§245 实测）：`{timestamp, partial:true, results[22]}` 没有 exitCode / withE2E
    ⇒ 旧判据（只在字段**在场**时才比）判它「与本轮一致」⇒ 拿 22 条半程计数去比凭据的 306 条
    ⇒ 报「有一份不是这一轮的」，而真话是「live 不属于任何一轮」。
    ⚠ 回退归档是**禁止**的：上一轮的归档冒充本轮 = F-3 docstring 自己警告的「静默假绿」。
    ⇒ 本格把两条一起钉住：来源必须是 ``partial``、行必须是**空**（不许拿半程计数当摘要），
      而且 ``issues`` 必须为空（第三态不是「有问题」，否则会触发回退）。
    """
    sys.path.insert(0, os.path.join(str(_ROOT), "tools"))
    import _write_e2e_evidence as ev  # noqa: PLC0415

    live = tmp_path / "live.json"
    arch = tmp_path / "arch.json"
    live.write_text(json.dumps({"partial": True, "results": _ROWS[:1]}), encoding="utf-8")
    # 归档里放一份「看起来完全可用」的上一轮记录 —— 若实现回退，就会把它采信
    arch.write_text(json.dumps({"exitCode": 0, "withE2E": True, "results": _ROWS}),
                    encoding="utf-8")
    monkeypatch.setattr(ev, "live_records_path", lambda: str(live))
    monkeypatch.setattr(ev, "archive_records_path", lambda: str(arch))
    meta, rows, issues, source = ev.resolve_run_records(rc=0, args="--with-e2e --with-pack")
    assert source == "partial", (source, meta)
    assert rows == [], "半程快照的逐套件结果不能当本轮摘要"
    assert issues == [], "第三态不该报成「有问题」（那会触发回退归档）"


def test_consistent_records_produce_no_problem() -> None:
    """反面对照：记录与本轮**一致**时不得误报（否则每次真机都会红）。"""
    sys.path.insert(0, os.path.join(str(_ROOT), "tools"))
    import _write_e2e_evidence as ev  # noqa: PLC0415

    assert ev.check_records_consistency(
        {"exitCode": 0, "withE2E": True}, rc=0, args="--with-e2e --with-pack") == []


# --------------------------------------------------------------------------- #
# 【§265 · A-32②】**轮次身份**：两次都是 rc=0 的批次靠它区分
#
# 缺口形态：`exitCode` 与 `withE2E` 只答「哪一类结果」。**两次都是 rc=0 的真机批次**
# 在它们上面完全重合 ⇒ 上一轮的记录可以原样冒充这一轮；「改了代码又跑一批」更糟 ——
# 旧代码的记录会给新代码背书。⇒ 写侧落 runId/head/startedAt，读侧拿它比对。
# ⚠ 旧格式（没有 identity）**不追溯判红**：那是历史事实，逼人改历史只换来假绿。
# --------------------------------------------------------------------------- #
def _ev():
    """取读侧模块（与既有用例同一手法：导入 `tools/_write_e2e_evidence.py`）。"""
    sys.path.insert(0, os.path.join(str(_ROOT), "tools"))
    import _write_e2e_evidence as ev  # noqa: PLC0415

    return ev


def test_identity_roundtrip(tmp_path) -> None:
    """身份**写进去读得回来**（否则读侧无从比对）。"""
    out = tmp_path / "rec.json"
    ident = new_identity(head="a" * 40, now="2026-11-07T19:30:00")
    write_run_records([], str(out), identity=ident)
    back = read_identity(read_run_meta(str(out)))
    assert back.get("runId") == ident["runId"], back
    assert back.get("head") == "a" * 40, back
    assert back.get("startedAt") == "2026-11-07T19:30:00", back


def test_identity_is_opt_in_so_old_format_is_unchanged(tmp_path) -> None:
    """**不传身份 ⇒ 一个键都不多写**（旧格式逐字不变，既有归档不必迁移）。"""
    out = tmp_path / "rec.json"
    write_run_records([{"name": "x", "status": "PASS"}], str(out), exit_code=0)
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert set(payload) == {"timestamp", "results", "exitCode"}, sorted(payload)


def test_run_ids_are_unique_per_batch() -> None:
    """两次批次（**同一秒、同一进程**）的 runId 必须不同 —— 否则它区分不了批次。"""
    a = new_identity(head="a" * 40)
    b = new_identity(head="a" * 40)
    assert a["runId"] != b["runId"], (a, b)


def test_identity_omits_missing_head_instead_of_faking_it() -> None:
    """拿不到 git（源码包 / 浅克隆）⇒ **不写 head 这个键**，绝不编一个像哈希的值。"""
    ident = new_identity(head=None)
    assert "head" not in ident, ident
    assert ident.get("runId"), ident


def test_partial_snapshot_also_carries_identity(tmp_path) -> None:
    """半程快照也带身份（批次被砍时仍能答「这半张卷子是哪一次的」）。"""
    out = tmp_path / "rec.json"
    ident = new_identity(head="a" * 40)
    write_run_records([], str(out), partial=True, identity=ident)
    meta = read_run_meta(str(out))
    assert meta.get("partial") is True, meta
    assert read_identity(meta).get("runId") == ident["runId"], meta


def test_same_head_is_prefix_tolerant_but_not_sloppy() -> None:
    """短哈希与全长哈希是**同一提交**；但残缺的短串不许拿去比。"""
    full = "a" * 40
    assert same_head(full, full[:7]), "7 位缩写必须认"
    assert same_head(full[:7], full), "两个方向都要认"
    assert not same_head(full, "b" * 40), "不同提交必须判不同"
    assert not same_head(full, None) and not same_head(None, full), "比不了 ≠ 一样"
    assert not same_head("abc", "abcdef"), "3 位不是合法缩写 ⇒ 不许判成同一个提交"


def test_check_records_reports_cross_head_records() -> None:
    """读侧：记录自称在**另一个 HEAD** 上产生 ⇒ 报问题；同一 HEAD ⇒ 不误报。"""
    ev = _ev()
    cross = ev.check_records_consistency(
        {"exitCode": 0, "withE2E": True, "identity": {"runId": "R-1", "head": "b" * 40}},
        rc=0, args="--with-e2e", expect_head="a" * 40)
    assert any("HEAD" in i for i in cross), cross
    same = ev.check_records_consistency(
        {"exitCode": 0, "withE2E": True, "identity": {"runId": "R-1", "head": "a" * 40}},
        rc=0, args="--with-e2e", expect_head="a" * 40)
    assert same == [], same


def test_check_records_reports_time_anomaly() -> None:
    """读侧：记录开始时刻**晚于**凭据写入时刻 ⇒ 时间倒挂必须报出。"""
    ev = _ev()
    issues = ev.check_records_consistency(
        {"exitCode": 0, "withE2E": True,
         "identity": {"runId": "R-1", "startedAt": "2026-11-08T00:00:00"}},
        rc=0, args="--with-e2e", not_after="2026-11-07T19:00:00")
    assert any("倒挂" in i for i in issues), issues


def test_check_records_old_format_still_passes() -> None:
    """旧格式（无身份）⇒ **不判红**：追溯判红就是逼人改历史，只换来假绿。

    ⚠ 这是本条**刻意的边界**（写进 docstring 与台账）：宁可"说比不了"，
      也不要"把历史全判红 ⇒ 下一个人去改判据"。
    """
    ev = _ev()
    assert ev.check_records_consistency(
        {"exitCode": 0, "withE2E": True}, rc=0, args="--with-e2e",
        expect_head="a" * 40, not_after="2026-11-07T19:00:00") == []


# --------------------------------------------------------------------------- #
# 【§266】「哪份发布说明最新」必须是**一份实现**
#
# 缺口形态：同一件事落了两份实现，**只有一份修对了** ——
#   · 对账守卫 `latest_note_build` 按版本号数值段比（对，且它自带一格断言
#     「字典序会取成 2026.9.6.1452」）；
#   · 写侧 `dist_snapshot` 用 `sorted(glob(...))[-1]` 按**文件名字典序**比（错）
#     ⇒ 凭据里 `dist.releaseNote` 长期是 9 月那份，而它**没有读者** ⇒ 错得完全静默。
# ⇒ 现在两侧都委托 `_lib.latest_release_note`，本组用例**直接测写侧**（不测委托本身，
#   测的是"凭据里最终落下的那个值"）。
# --------------------------------------------------------------------------- #
def _mk_notes(root, names) -> None:
    d = root / "records" / "releases"
    d.mkdir(parents=True, exist_ok=True)
    for nm in names:
        (d / nm).write_text("x\n", encoding="utf-8")


def test_dist_snapshot_picks_latest_note_by_version_not_filename(tmp_path) -> None:
    """凭据快照取的是**版本号最大**那份，不是字典序最后那份。

    字典序下 `发布说明_2026.9.6.1452.md` 排在 `发布说明_2026.11.2.2034.md` **之后**
    （字符 `9` > `1`）⇒ 旧实现会把 9 月那份写进凭据。
    """
    ev = _ev()
    _mk_notes(tmp_path, ["发布说明_2026.9.6.1452.md",
                         "发布说明_2026.11.2.2034.md",
                         "发布说明_2026.10.31.2006.md"])
    snap = ev.dist_snapshot(str(tmp_path))
    assert snap["releaseNote"] == "发布说明_2026.11.2.2034.md", snap


def test_dist_snapshot_recognises_suffixed_note_names(tmp_path) -> None:
    """带中文后缀的说明（`…_双限差维度.md`，台账 N10 那份）**也必须进比较集**。

    收紧成"只认严格四段"会让带后缀的新版被静默当成不存在 —— 那正是 N10 的失效形态。
    """
    ev = _ev()
    _mk_notes(tmp_path, ["发布说明_2026.11.2.2034.md",
                         "发布说明_2026.12.1.0900_双限差维度.md"])
    snap = ev.dist_snapshot(str(tmp_path))
    assert snap["releaseNote"] == "发布说明_2026.12.1.0900_双限差维度.md", snap


def test_dist_snapshot_note_is_none_when_absent(tmp_path) -> None:
    """一份都没有（或目录不在）⇒ **None 这个第三态**，不编造、不抛错。

    ⚠ 同时钉住「exe 不在场时也要给 releaseNote」：旧实现把它放在早返回之后 ⇒
      干净检出连这个字段都不写，用例也就无从覆盖。
    """
    ev = _ev()
    assert ev.dist_snapshot(str(tmp_path))["releaseNote"] is None
    snap_no_dist = ev.dist_snapshot(str(tmp_path))
    assert snap_no_dist["exe"] is None, snap_no_dist
    assert "releaseNote" in snap_no_dist, snap_no_dist


def test_latest_release_note_only_accepts_release_note_prefix(tmp_path) -> None:
    """只认 `发布说明_` 前缀：别的 `.md` 就算带更大版本号也不参与比较。

    ⚠ 这条与「解析不出版本号的跳过」是**两层**：文件名正则先挡形态（前缀 + 版本号段），
      `version_segments` 再挡诡异的数字段。**第一层才是可达路径**（`发布说明_草稿.md`
      连正则都不匹配）⇒ 所以这里测前缀约束，而不是去测一条走不到的 `segs is None`。
    """
    import _lib  # noqa: PLC0415

    _mk_notes(tmp_path, ["发布说明_2026.11.2.2034.md", "其他说明_2026.12.1.0900.md",
                         "发布说明_草稿.md"])
    assert _lib.latest_release_note(str(tmp_path)) == "发布说明_2026.11.2.2034.md"
    only_other = tmp_path / "only_other"
    _mk_notes(only_other, ["其他说明_2026.12.1.0900.md"])
    assert _lib.latest_release_note(str(only_other)) is None, "非发布说明不得冒充最新"


def test_evidence_carries_code_state(tmp_path) -> None:
    """证据必须带**代码状态** ⇒ 答得出「这轮真机跑的到底是哪份代码」。

    ⚠ **为什么需要**（2026-10-23 实测事故）：另一个会话正在**并发改本仓库** ⇒
    真机批次跑到一半时某个真机套件的文件处于**半成品状态** ⇒ 套件判红 ⇒
    看起来像"产品缺陷"，实际是**并发编辑的瞬时产物**（单跑即绿）。
    ⇒ 若证据只记 rc 与逐套件摘要，就**答不了"这轮跑的是哪份代码"** ⇒ 审计无从下手。

    ⇒ 判据：证据里必须有 ``git`` 段，且含 **HEAD 提交号** 与**工作树是否干净**。
    """
    sys.path.insert(0, os.path.join(str(_ROOT), "tools"))
    import _write_e2e_evidence as ev  # noqa: PLC0415

    out = tmp_path / "ev.json"
    ev.write_evidence(rc=0, args="--with-e2e --with-pack", event="manual-local",
                      verdict="EXECUTED", out_path=str(out),
                      run_meta={"exitCode": 0, "withE2E": True})
    data = json.loads(out.read_text(encoding="utf-8"))
    assert "git" in data, "证据里必须有代码状态：%r" % (sorted(data),)
    code = data["git"]
    assert code.get("head"), "必须记下 HEAD 提交号：%r" % (code,)
    assert "dirty" in code, "必须记下工作树是否干净：%r" % (code,)
    assert isinstance(code.get("dirtyCount"), int), code
    # ⚠ 工作树脏 ⇒ 证据里必须**写明**"不可从提交复现"（如实标注，不判红）
    if code.get("dirty"):
        assert data.get("codeStateNote"), "工作树脏却没写明不可复现：%r" % (data,)


# --------------------------------------------------------------------------- #
# 【2026-10-30 · F-3】**证据链顺序解耦**：真机记录归档 + 读侧回退
#
# 缺口形态（§134 实测）：正确顺序是「真机批次 → 写证据 → 再跑主套件」。
# 一旦颠倒：主套件把 ``e2e_run_records.json`` 覆写成 ``withE2E=false``
# ⇒ 写证据时判「记录与本轮不符」⇒ ``suites`` 被置空
# ⇒ **这一轮真机跑了哪些套件永久丢失**（原文件已被覆写，无可恢复）。
#
# ⇒ 判据：① 真机批次落盘时**另存归档**（非真机轮次不得产生归档）；
#         ② 实时记录不可信时，读侧**回退归档**且仍过同一套一致性判据；
#         ③ 归档**不是免检金牌**（上一轮的归档照样不能冒充本轮）。
# --------------------------------------------------------------------------- #
def _import_evidence():
    """取证据工具模块（与其它用例一致：按需插入 tools/ 到 sys.path）。"""
    sys.path.insert(0, os.path.join(str(_ROOT), "tools"))
    import _write_e2e_evidence as ev  # noqa: PLC0415

    return ev


def _write_rec(path, results, *, exit_code, with_e2e) -> None:
    """按**写侧**格式造一份逐套件记录（带本轮身份）。"""
    write_run_records(build_rows(results, []), str(path),
                      exit_code=exit_code, with_e2e=with_e2e)


def test_persist_archives_e2e_batch_by_default(tmp_path, monkeypatch) -> None:
    """① 真机批次落盘后**必须**另存归档副本（生产默认路径）。

    ⚠ 用 monkeypatch 把仓库根/相对路径改到 tmp ⇒ 测的是**生产分支**
    （``path=None`` 走默认路径），却不会写仓库里那份真实归档。
    """
    monkeypatch.setattr(rat, "_ROOT", str(tmp_path))
    monkeypatch.setattr(rat, "RUN_RECORDS_REL",
                        os.path.join("logs", "e2e_run_records.json"))
    monkeypatch.setattr(rat, "RUN_RECORDS_ARCHIVE_REL",
                        os.path.join("logs", "e2e_run_records.withE2E.json"))
    live = rat._persist_run_records(
        [("E2E 甲", True, "10 passed", "PASS")], [],
        exit_code=0, with_e2e=True)
    arch = tmp_path / "logs" / "e2e_run_records.withE2E.json"
    assert Path(live).is_file(), live
    assert arch.is_file(), "真机批次落盘后必须另存归档副本（否则主套件覆写即永久丢失）"
    meta = json.loads(arch.read_text(encoding="utf-8"))
    assert meta.get("exitCode") == 0 and meta.get("withE2E") is True, meta
    assert meta.get("archivedAt"), "归档必须写明存盘时刻：%r" % (meta,)
    assert meta.get("archivedFrom") == "e2e_run_records.json", meta
    assert meta["results"][0]["name"] == "E2E 甲", meta["results"]


def test_persist_skips_archive_for_non_e2e_round(tmp_path) -> None:
    """反面对照：**非真机**轮次不得产生归档（否则归档会被普通轮次冒充真机）。"""
    live = tmp_path / "rec.json"
    arch = tmp_path / "arch.json"
    rat._persist_run_records([("普通套件", True, "ok", "PASS")], [],
                             path=str(live), exit_code=0, with_e2e=False,
                             archive_to=str(arch))
    assert live.is_file(), live
    assert not arch.exists(), "withE2E=false 的批次不得写归档：%s" % (arch,)


def test_custom_path_without_archive_to_does_not_touch_real_archive(
        tmp_path, monkeypatch) -> None:
    """测试/自定义 ``path`` 且未显式给 ``archive_to`` ⇒ **不得**顺手写真实归档。"""
    calls = []

    def _spy(**kw):
        calls.append(kw)
        return kw.get("dst")

    monkeypatch.setattr(rat, "archive_run_records", _spy)
    rat._persist_run_records([("E2E 甲", True, "ok", "PASS")], [],
                             path=str(tmp_path / "rec.json"),
                             exit_code=0, with_e2e=True)
    assert calls == [], "自定义路径落盘时不得自动写仓库里的真实归档：%r" % (calls,)


def test_overwritten_live_records_fall_back_to_archive(tmp_path, monkeypatch) -> None:
    """② 复演 §134 场景：实时记录被主套件覆写 ⇒ **回退归档**且摘要可用。

    这是 F-3 的核心判据：顺序颠倒时，证据里仍要能回答「真机跑了哪些、哪几个没过」。
    """
    ev = _import_evidence()
    live, arch = tmp_path / "live.json", tmp_path / "arch.json"
    # 主套件跑完之后的样子：withE2E=false（本轮真机记录已被覆写）
    _write_rec(live, [("主套件甲", True, "ok", "PASS")],
               exit_code=0, with_e2e=False)
    # 真机批次落盘时留下的归档
    _write_rec(arch, [("E2E 甲", True, "10 passed", "PASS"),
                      ("E2E 乙", False, "boom", "FAIL")],
               exit_code=0, with_e2e=True)
    monkeypatch.setattr(ev, "live_records_path", lambda: str(live))
    monkeypatch.setattr(ev, "archive_records_path", lambda: str(arch))

    probs, p = ev.evaluate(rc=0, args="--with-e2e --with-pack",
                           event="manual-local",
                           out_path=str(tmp_path / "ev.json"))
    assert probs == [], "实时记录被覆写时应回退归档而不是判红：%r" % (probs,)
    data = json.loads(Path(p).read_text(encoding="utf-8"))
    assert data["suites"]["total"] == 2, data.get("suites")
    assert data["suites"]["failed"] == ["E2E 乙"], data.get("suites")
    assert "withE2E.json" in (data.get("suitesSource") or ""), data
    # 回退是**只读**的：不得把实时记录改写回真机内容（那会撒谎成"主套件跑了真机"）
    assert read_run_meta(str(live)).get("withE2E") is False, read_run_meta(str(live))


def test_live_records_win_when_consistent(tmp_path, monkeypatch) -> None:
    """反面对照：实时记录**可信** ⇒ 采信实时，且顺手把它归档。

    ⚠ 若不归档 ⇒ 下一次主套件覆写后又没有可回退的副本（F-3 的"写前归档"等价物）。
    """
    ev = _import_evidence()
    live, arch = tmp_path / "live.json", tmp_path / "arch.json"
    _write_rec(live, [("本轮真机甲", True, "ok", "PASS")],
               exit_code=0, with_e2e=True)
    # 旧的归档（上一轮，套件名不同）——不得被误采信
    _write_rec(arch, [("旧归档甲", True, "ok", "PASS"),
                      ("旧归档乙", True, "ok", "PASS")],
               exit_code=0, with_e2e=True)
    monkeypatch.setattr(ev, "live_records_path", lambda: str(live))
    monkeypatch.setattr(ev, "archive_records_path", lambda: str(arch))

    probs, p = ev.evaluate(rc=0, args="--with-e2e --with-pack",
                           event="manual-local",
                           out_path=str(tmp_path / "ev.json"))
    assert probs == [], probs
    data = json.loads(Path(p).read_text(encoding="utf-8"))
    assert data["suites"]["total"] == 1, data.get("suites")
    assert "suitesSource" not in data, "采信实时记录时不得声称来自归档：%r" % (data,)
    # 顺手归档：可信的实时记录成为新的归档副本
    back = read_run_records(str(arch))
    assert [r.get("name") for r in back] == ["本轮真机甲"], back


def test_stale_archive_is_not_a_free_pass(tmp_path, monkeypatch) -> None:
    """③ 归档也**必须**过同一套一致性判据（上一轮的归档不得冒充本轮）。"""
    ev = _import_evidence()
    live, arch = tmp_path / "live.json", tmp_path / "arch.json"
    _write_rec(live, [("主套件甲", True, "ok", "PASS")],
               exit_code=0, with_e2e=False)
    # 归档来自**另一轮**（exitCode=1 ≠ 本轮 rc=0）⇒ 不得采信
    _write_rec(arch, [("旧真机甲", True, "ok", "PASS")],
               exit_code=1, with_e2e=True)
    monkeypatch.setattr(ev, "live_records_path", lambda: str(live))
    monkeypatch.setattr(ev, "archive_records_path", lambda: str(arch))

    probs, p = ev.evaluate(rc=0, args="--with-e2e --with-pack",
                           event="manual-local",
                           out_path=str(tmp_path / "ev.json"))
    assert probs, "与本轮 rc 不符的归档必须被识破（归档不是免检金牌）"
    data = json.loads(Path(p).read_text(encoding="utf-8"))
    assert data.get("suites") == {}, data.get("suites")
    assert data.get("suitesNote"), "未采信时证据必须写明原因：%r" % (data,)


def test_stale_live_without_archive_is_reported(tmp_path, monkeypatch) -> None:
    """反面对照：实时记录陈旧且**没有归档** ⇒ 报问题且摘要为空（不编造）。"""
    ev = _import_evidence()
    live = tmp_path / "live.json"
    _write_rec(live, [("主套件甲", True, "ok", "PASS")],
               exit_code=0, with_e2e=False)
    monkeypatch.setattr(ev, "live_records_path", lambda: str(live))
    monkeypatch.setattr(ev, "archive_records_path",
                        lambda: str(tmp_path / "不存在.json"))

    probs, p = ev.evaluate(rc=0, args="--with-e2e --with-pack",
                           event="manual-local",
                           out_path=str(tmp_path / "ev.json"))
    assert probs, "没有归档可回退时，陈旧实时记录必须报出问题"
    data = json.loads(Path(p).read_text(encoding="utf-8"))
    assert data.get("suites") == {}, data.get("suites")


# --------------------------------------------------------------------------- #
# 【§158 轮】真机轮收尾的**夹具镜像提示**（tools/_write_e2e_evidence.py）
# --------------------------------------------------------------------------- #
# 起因（§157 实测）：真机 / UAT 每跑一次都会把工程 data/_uat_user/ 写新、runner 镜像留在
# 旧版，而漂移要等**下一次** dev.py guards 才现形 ⇒ 下一班会把"别人的残留"当成"我的改动炸了"。
# 本工具的核查模式正是 AGENTS 指定的收尾那一条 ⇒ 把提示挪到这里，让漂移**当场可见**。
# 三条判据口径逐条钉死：① 点名漂到的是哪个文件 ② 目录不在场 = **未核查**（不得写成"一致"）
# ③ **永不改变退出码**（它是提示，判据仍是 _verify_ci_fixture_sync）。


def _two_trees(tmp_path, proj_files: dict, fix_files: dict):
    """造两份目录树（工程 data/ 与夹具镜像），返回路径对。"""
    def mk(base, files):
        base.mkdir(parents=True, exist_ok=True)
        for rel, content in files.items():
            fp = base / rel
            fp.parent.mkdir(parents=True, exist_ok=True)
            fp.write_bytes(content.encode("utf-8"))
        return str(base)

    return mk(tmp_path / "proj", proj_files), mk(tmp_path / "fix", fix_files)


def test_fixture_advisory_names_the_drifted_file(tmp_path) -> None:
    """① 漂移必须**点名**：提示里要出现"不一致"、条数与那个文件的相对路径。"""
    ev = _import_evidence()
    proj, fix = _two_trees(tmp_path, {"_uat_user/日报表.xlsm": "NEW"},
                           {"_uat_user/日报表.xlsm": "OLD"})
    line = ev.fixture_sync_advisory(project_data=proj, fixture_dir=fix)
    assert "不一致" in line, line
    assert "1 项" in line, line
    assert "_uat_user/日报表.xlsm" in line, "提示没点名漂到的是哪个文件 ⇒ 等于没提示"


def test_fixture_advisory_missing_dir_says_not_checked(tmp_path) -> None:
    """② 夹具目录不在场 ⇒ 只能说"**未核查**"，绝不能写成"逐文件哈希一致"（跳过 ≠ 通过）。"""
    ev = _import_evidence()
    proj, _ = _two_trees(tmp_path, {"templates/模板.xlsm": "A"}, {})
    line = ev.fixture_sync_advisory(project_data=proj,
                                    fixture_dir=str(tmp_path / "根本没有这个目录"))
    assert "未核查" in line, line
    assert "逐文件哈希一致" not in line, "目录不在场却报「一致」= 当场造出一个假绿"
    assert "不一致（" not in line, "目录不在场不是漂移，别混成判据措辞"


def test_fixture_advisory_reports_count_when_consistent(tmp_path) -> None:
    """②′ 反向不误报：两侧真的一致时提示里是"一致"，且不出现漂移措辞。"""
    ev = _import_evidence()
    proj, fix = _two_trees(tmp_path, {"a.txt": "A", "b/c.txt": "C"},
                           {"a.txt": "A", "b/c.txt": "C"})
    line = ev.fixture_sync_advisory(project_data=proj, fixture_dir=fix)
    assert "逐文件哈希一致" in line, line
    assert "不一致" not in line and "未核查" not in line, line
    assert "2 个文件" in line, "数量要说得出来（否则「一致」是空的）"


def test_fixture_advisory_never_changes_exit_code(tmp_path, monkeypatch, capsys) -> None:
    """③ 端到端：镜像**漂了**，写入模式的退出码仍必须是 0 ⇒ 提示不是判据。

    一条用例同时钉死三件事：漂移被**点名**打出来了；取径真的复用单源（走
    ``GITEA_CI_FIXTURES``，不是在本工具里另抄一份默认值 —— 那是本仓头号禁忌）；
    以及**证据照常写、rc 照常 0**（把提示升格成第二道闸门 = 未经拍板扩范围）。
    """
    ev = _import_evidence()
    proj, fix = _two_trees(tmp_path, {"x.txt": "NEW"}, {"x.txt": "OLD"})
    (tmp_path / "data").mkdir(exist_ok=True)
    (tmp_path / "data" / "x.txt").write_bytes(b"NEW")
    monkeypatch.setattr(ev, "_ROOT", str(tmp_path))            # 提示查的就是这份临时工程
    monkeypatch.setenv("GITEA_CI_FIXTURES", fix)
    live = tmp_path / "live.json"
    _write_rec(live, [("真机套件甲", True, "ok", "PASS")],
               exit_code=0, with_e2e=True)
    monkeypatch.setattr(ev, "live_records_path", lambda: str(live))
    monkeypatch.setattr(ev, "archive_records_path", lambda: str(tmp_path / "无归档.json"))
    out = tmp_path / "ev.json"

    rc = ev.main(["--rc", "0", "--args", "--with-e2e --with-pack",
                  "--event", "manual-local", "--out", str(out)])
    printed = capsys.readouterr().out
    assert rc == 0, "提示不得把退出码带成非 0（实得 %s / 输出见断言）" % rc
    assert "收尾提示" in printed, printed
    assert "x.txt" in printed, "没走到 env 指定的那份镜像 ⇒ 取法没复用单源"
    assert "不一致" in printed, printed
    assert out.exists() is True, "提示归提示，证据写入这条路不能被它挡掉"


def test_resolve_fixture_dir_precedence(monkeypatch, tmp_path) -> None:
    """夹具目录取法只有一处：**显式参数 > 环境变量 > 本机默认**。"""
    _import_evidence()                     # 复用同一个 sys.path 入口（单跑本用例也要能 import tools/）
    import _verify_ci_fixture_sync as fs  # noqa: PLC0415

    monkeypatch.delenv("GITEA_CI_FIXTURES", raising=False)
    assert fs.resolve_fixture_dir(None) == fs.DEFAULT_FIXTURE
    monkeypatch.setenv("GITEA_CI_FIXTURES", str(tmp_path / "env"))
    assert fs.resolve_fixture_dir(None) == str(tmp_path / "env")
    assert fs.resolve_fixture_dir(str(tmp_path / "cli")) == str(tmp_path / "cli"), \
        "显式参数必须压过环境变量（否则 --fixture-dir 失效）"


if __name__ == "__main__":  # pragma: no cover - 允许直接跑本文件
    import pytest
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))
