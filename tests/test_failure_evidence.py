# -*- coding: utf-8 -*-
"""失败证据链的**不可覆盖性**守卫（2026-10-23 · 测试者审查 F5）。

缺陷形态
--------
失败证据此前是**按套件名固定命名**的（``logs/_suite_failures/<套件名>.log``）
⇒ **同套件下一次失败会覆盖上一次** ⇒ **复现动作本身抹掉了复现所需的现场**。
实测（2026-10-23）：``logs/_suite_failures/`` 当时已是**空的** ⇒ 前两次整批
失败的证据**已灭失**，无从复盘（只能判成"环境性"而无法定位）。

另一处同型问题：``logs/_verify_data_correctness_live.last.log`` 每次以 ``"w"``
打开 ⇒ **成功跑一次就把失败现场抹掉**。

⇒ 本套件钉住**四条**：
  ① 两次失败落盘 ⇒ **两个不同文件**（不覆盖），且文件名带时间戳；
  ② 证据量**有界**：每个套件只保留最近 N 份，且**不得**删掉别的套件的证据；
  ③ 真机套件判红时另存一份**带时间戳**的副本（成功跑一遍也抹不掉它）；
  ④ 真机套件判红时它的**夹具工作目录**不得被同一批次的收尾清扫删掉（§172 ·
     `fixture_cleanup_keep_since`：只有 ``status == "FAIL"`` 的真机套件触发 ‖ **SKIPPED 不开窗口**
     ‖ 全绿照旧全清 ‖ 窗口 = 一轮）。

判别力：每条都做了「打坏必红」的变异验证（见开发日志 §84）。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
for _p in (_ROOT, _ROOT / "src", _ROOT / "tests"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import run_all_tests as rat  # noqa: E402


def _dump(tmp_path: Path, rel: str, out: str) -> str:
    """把 ``_dump_suite_output`` 指到临时目录（守卫不得写真实 logs/）。"""
    original = rat._ROOT
    try:
        rat._ROOT = str(tmp_path)
        return rat._dump_suite_output(rel, out)
    finally:
        rat._ROOT = original


def test_two_failures_do_not_overwrite_each_other(tmp_path) -> None:
    """同一套件失败两次 ⇒ **两份**证据都在（复现动作不得抹掉现场）。"""
    p1 = _dump(tmp_path, "tests/verify_x.py", "第一次失败现场")
    p2 = _dump(tmp_path, "tests/verify_x.py", "第二次失败现场")
    assert p1 and p2, "两次落盘都必须成功"
    assert p1 != p2, "两次失败落到了**同一个文件** ⇒ 后一次覆盖了前一次的现场"
    assert os.path.isfile(p1) and os.path.isfile(p2), "两份证据都必须还在盘上"
    body1 = (tmp_path / "logs" / "_suite_failures" /
             os.path.basename(p1)).read_text(encoding="utf-8")
    body2 = (tmp_path / "logs" / "_suite_failures" /
             os.path.basename(p2)).read_text(encoding="utf-8")
    assert "第一次失败现场" in body1, body1
    assert "第二次失败现场" in body2, body2


def test_failure_evidence_name_carries_timestamp(tmp_path) -> None:
    """证据文件名必须带时间戳（否则无法区分"哪一次"的现场）。"""
    p = _dump(tmp_path, "tests/verify_y.py", "现场")
    name = os.path.basename(p)
    assert "__" in name, "文件名必须含时间戳段：%r" % name
    assert name.endswith(".log"), name


def test_prune_keeps_recent_and_never_deletes_other_suites(tmp_path) -> None:
    """证据量**有界**：每个套件只留最近 N 份，且**不得**动别的套件的证据。"""
    d = tmp_path / "logs" / "_suite_failures"
    d.mkdir(parents=True)
    for i in range(8):
        (d / ("suiteA__2026010%d-000000.log" % i)).write_text("A", encoding="utf-8")
    for i in range(3):
        (d / ("suiteB__2026010%d-000000.log" % i)).write_text("B", encoding="utf-8")
    removed = rat._prune_suite_failures(str(d), keep=5)
    assert removed == 3, "应只删 A 套件的 3 份旧件，实际删了 %d 份" % removed
    left_a = sorted(p.name for p in d.glob("suiteA__*.log"))
    left_b = sorted(p.name for p in d.glob("suiteB__*.log"))
    assert len(left_a) == 5, left_a
    assert len(left_b) == 3, "B 套件的证据不得被 A 的清理牵连：%r" % (left_b,)
    # 保留的必须是**最新**的 5 份（文件名里的时间戳定长可比较）
    assert "suiteA__20260107-000000.log" in left_a, left_a
    assert "suiteA__20260102-000000.log" not in left_a, "旧的必须被删：%r" % (left_a,)


def test_data_correctness_suite_saves_timestamped_failure_copy(tmp_path) -> None:
    """真机套件判红时必须另存一份**带时间戳**的副本（成功跑一遍也抹不掉它）。"""
    import verify_data_correctness_live as vdc

    src = tmp_path / "last.log"
    src.write_text("失败现场内容", encoding="utf-8")
    dst = vdc.save_failure_evidence(str(src))
    assert dst, "另存副本必须成功"
    assert os.path.isfile(dst), dst
    assert "FAILED" in os.path.basename(dst), os.path.basename(dst)
    assert "失败现场内容" in open(dst, encoding="utf-8").read()
    # 源文件**不被删**（"最近一次运行"的日志仍有价值）
    assert os.path.isfile(str(src)), "源文件不得被另存动作删掉"


def test_suite_output_chinese_is_readable(tmp_path) -> None:
    """🔴 真机套件的**输出必须中文可读**（否则偶发失败的现场永远查不了）。

    缺陷形态（2026-10-23 实测撞上）
    --------------------------------
    `run_all_tests.run_one()` 用 ``encoding="utf-8"`` 解码子进程输出，
    而中文 Windows 的**管道**默认编码是 **cp936(GBK)** ⇒ 子进程吐 GBK 字节
    ⇒ 父进程解码出 ``U+FFFD`` ⇒ **失败现场里的中文全是乱码**。
    实测：某个真机套件偶发判红，落盘的现场里套件自己打印的中文**全部不可读**
    ⇒ 只剩几行 ASCII ⇒ **根因永远查不了**（只能判成"偶发"）。

    ⇒ 修法：子进程**强制 UTF-8**（``PYTHONIOENCODING=utf-8`` + ``PYTHONUTF8=1``）
    ⇒ 父子两侧编码一致 ⇒ 现场可读。

    ⇒ 判据：跑一个"打印中文后**失败**"的子进程 ⇒ 落盘的失败现场里
    **中文原文可读**（失败时才会落盘完整输出 ⇒ 这正是要检验的那份现场）。
    """
    script = tmp_path / "print_cn_probe.py"
    script.write_text(
        "# -*- coding: utf-8 -*-\n"
        "import sys\n"
        "print('中文现场：汇总表已关闭，未关闭工作簿')\n"
        "sys.exit(1)\n",
        encoding="utf-8")
    original_root = rat._ROOT
    recs_before = list(rat._RUN_RECORDS)      # 不得污染主套件的逐套件计数
    # ⚠ **必须先把父进程的 UTF-8 开关摘掉**：否则子进程会**继承**它 ⇒
    #   "子进程强制 UTF-8"这条修复就**看不出效果** ⇒ 判据会**恒绿**。
    #   （实测踩过：变异脚本给 pytest 设了 PYTHONIOENCODING=utf-8 ⇒
    #     删掉 run_one 里那两行，守卫照样全绿 ⇒ 差点当成"修复无效"。）
    saved_env = {k: os.environ.pop(k, None)
                 for k in ("PYTHONIOENCODING", "PYTHONUTF8")}
    try:
        rat._ROOT = str(tmp_path)              # 证据落盘到临时目录（不得写真实 logs/）
        _ok, _detail, _status = rat.run_one("编码探针", str(script), 60)
    finally:
        rat._ROOT = original_root
        rat._RUN_RECORDS[:] = recs_before
        for k, v in saved_env.items():
            if v is not None:
                os.environ[k] = v
    ev_dir = tmp_path / "logs" / "_suite_failures"
    files = sorted(ev_dir.glob("*.log")) if ev_dir.is_dir() else []
    assert files, "失败的子进程必须落盘失败现场（否则本判据无从检验）：%r" % (ev_dir,)
    body = files[0].read_text(encoding="utf-8")
    assert "汇总表已关闭" in body, \
        "失败现场里的中文读不出来（乱码）⇒ 偶发失败永远查不了：%r" % (body,)


# --------------------------------------------------------------------------- #
# 失败套件的**夹具工作目录**不得被收尾清扫扫掉（§172 · 决策函数 `fixture_cleanup_keep_since`）
#
# 缺陷形态（2026-11-02 · §170 实测）：CI 批次里 `E2E 多期规格` 判红，日志自己写着
# 「现场保留：…\_e2e_rounds_A_r5iw_afa」，但**同一个批次的收尾**那句
# `[CLEAN] 真机夹具临时目录：已删 222 个` 把那个目录一并删了 ⇒ 事后取证无从下手
# （那次只能靠"本机重跑一遍"定性）。⇒ 「有失败就留现场」必须是**可判**的，不是口头纪律。
# --------------------------------------------------------------------------- #

_E2E = {"E2E 多期规格(期数·间隔)", "E2E 平移不变量"}


def test_e2e_failure_makes_the_sweep_preserve_this_runs_workdirs() -> None:
    """有真机套件判红 ⇒ 返回保留线（批次开始时刻）+ 判红的套件名（文案要能点名）。"""
    keep, failed = rat.fixture_cleanup_keep_since(
        [("E2E 多期规格(期数·间隔)", False, "rc=1", "FAIL"),
         ("E2E 平移不变量", True, "rc=0", "PASS")], _E2E, 1000.0)
    assert failed == ["E2E 多期规格(期数·间隔)"], failed
    assert keep is not None and keep <= 1000.0, \
        "有真机失败却不给保留线 ⇒ 收尾清扫会把失败现场一起删掉（§170 那个缺陷的形状）"


def test_all_green_batch_still_sweeps_everything() -> None:
    """真机全绿 ⇒ **不给保留线**（堆积不许跨轮累积这条不变）。"""
    keep, failed = rat.fixture_cleanup_keep_since(
        [("E2E 多期规格(期数·间隔)", True, "rc=0", "PASS"),
         ("E2E 平移不变量", True, "rc=0", "PASS")], _E2E, 1000.0)
    assert keep is None and failed == [], "没有失败却保留现场 ⇒ 临时目录会一轮一轮堆下去"


def test_only_e2e_failures_count_for_preservation() -> None:
    """**只有真机套件**的失败才值得留现场：纯 CPU 套件留下的目录里没有 WPS 侧产物。"""
    keep, failed = rat.fixture_cleanup_keep_since(
        [("数据正确性(纯计算)", False, "rc=1", "FAIL")], _E2E, 1000.0)
    assert keep is None and failed == [], \
        "非真机套件的失败也触发保留 ⇒ 每轮无关失败都在往 %TEMP% 堆垃圾"


def test_skipped_e2e_suite_does_not_open_a_preserve_window() -> None:
    """🔴 **SKIPPED 不是 FAIL**：真机套件被跳过（无四要素凭据 / 身份驱动不了 WPS）时
    既没有现场可留，也不许把「跳过」报成「判红」—— 否则结构性跑不了真机的那台机器
    **每一轮都开保留窗口** ⇒ 收尾永远清不干净 ⇒ 本条要防的堆积被我们自己造出来（§172 独立复核抓的）。"""
    keep, failed = rat.fixture_cleanup_keep_since(
        [("E2E 多期规格(期数·间隔)", False, "all_skipped：有四要素凭据", "SKIPPED")], _E2E, 1000.0)
    assert keep is None, "SKIPPED 却开保留窗口 ⇒ AGENTS「SKIPPED ≠ FAIL 必须可区分」断了"
    assert failed == [], "跳过被算进判红名单 ⇒ 日志会说『本轮有 1 个真机套件判红』，那是假红"


def test_preservation_window_is_bounded_by_design() -> None:
    """保留线只能是「批次开始时刻 - 小余量」⇒ 窗口 = **一轮**，不是永久豁免。"""
    keep, _f = rat.fixture_cleanup_keep_since(
        [("E2E 平移不变量", False, "rc=1", "FAIL")], _E2E, 1000.0)
    assert keep is not None
    assert 995.0 <= keep <= 1000.0, \
        "保留线跑到批次开始之前太多（%r）⇒ 会把上一轮的遗留也保住，窗口不再是「一轮」" % (keep,)
    assert keep == 1000.0 - rat.EVIDENCE_SLACK_SECONDS


def test_timeout_dumps_partial_output(tmp_path) -> None:
    """🔴 **超时也要有现场**（§177 H4）：子进程被 kill 前已经吐出来的输出必须落盘。

    缺陷形态（2026-11-02 实测撞上）：`.2034` 批次里 `E2E 多期规格(期数·间隔)` 判红，
    日志只给一行「超时 1800s」——`run_one()` 的超时分支写的是"留证据"，
    实际传的是 ``_dump_suite_output(rel, None)`` ⇒ **什么都没留** ⇒ 只能重跑 70 分钟
    才定性出那是上游 archive 503（判据本身没问题，是**取证**被丢了）。

    Windows 下 `subprocess.run` 超时后会先 `kill()` 再 `communicate()`，
    把**残留输出挂回** ``TimeoutExpired.stdout/.stderr``（CPython `run()` 源码注释原话）
    ⇒ 货一直在，是我们没接。⚠ 但**块缓冲**里那批字节会随子进程一起没 ⇒
    同一处再给子进程注入 `PYTHONUNBUFFERED=1`，让"已经 print 出来的"真能拿回来。

    两头都有变异实证（2026-11-03 各自实测判红后还原）：
      ① 超时分支改回 ``(rel, None)`` ⇒ 本用例红（现场为空）；
      ② 删掉 `_env["PYTHONUNBUFFERED"] = "1"` ⇒ 本用例红
         （那句**不带 flush** 的 print 留在子进程自己的缓冲区里，随 kill 一起没了）。
    """
    script = tmp_path / "sleep_after_print_probe.py"
    script.write_text(
        "# -*- coding: utf-8 -*-\n"
        "import time\n"
        "print('卡在宏返回前的第 3 步：已等 1200 秒')\n"          # 故意不 flush
        "time.sleep(30)\n",
        encoding="utf-8")
    original_root = rat._ROOT
    recs_before = list(rat._RUN_RECORDS)                          # 不得污染主套件的逐套件计数
    try:
        rat._ROOT = str(tmp_path)                                 # 证据落临时目录
        ok, detail, status = rat.run_one("超时取证探针", str(script), 2)
    finally:
        rat._ROOT = original_root
        rat._RUN_RECORDS[:] = recs_before
    assert ok is False and status == "FAIL", (ok, detail, status)
    assert detail.startswith("超时"), "超时分支没走到：detail=%r" % (detail,)
    ev_dir = tmp_path / "logs" / "_suite_failures"
    files = sorted(ev_dir.glob("*.log")) if ev_dir.is_dir() else []
    assert files, "超时不落盘任何现场 ⇒ 只能靠重跑定性（那正是本用例要防的 70 分钟）"
    body = files[0].read_text(encoding="utf-8")
    assert "已等 1200 秒" in body, \
        "超时落盘里没有子进程已打印的内容 ⇒ 取证仍被丢：%r" % (body[:200],)


if __name__ == "__main__":  # pragma: no cover - 允许直接跑本文件
    import pytest
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))
