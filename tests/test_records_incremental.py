# -*- coding: utf-8 -*-
"""逐套件记录的**半程快照**守卫（台账 A-18 ② · 2026-11-06 §237）。

守什么
------
`tests/run_all_tests.py` 必须在**每个套件跑完时**就把「到目前为止」的结果原子落盘，
这样批次**中途被砍**（预算超时 / 断网 / 被杀）时 `logs/e2e_run_records.json` 里
**已经有读数** —— 原来只在末尾写一次 ⇒ 被砍 = **零读数**（A-18 ② 的原病灶）。

判别力（四格，全部走一次真实编排器子进程）
------------------------------------------
  ① 半程快照在子进程**仍存活**时已经出现，且是合法 JSON + `partial: true` + ≥1 条；
  ② 它还**会长**：最终文件的行数 > 半程那一刻的行数（证明是"逐套件增量"而不是"末尾一次"）；
  ③ 最终那份**不带** `partial` 键、`exitCode=0`（半程标记不许留进最终证据）；
  ④ 真把它**杀掉**：文件仍是合法 JSON 且有 ≥1 条（原子替换 ⇒ 绝不读到半截）。

⚠ 为什么用 `--records-path=`：这一跑会**中途被杀**，绝不能覆写仓库里那份真实证据文件
  （`logs/e2e_run_records.json` 是证据链的输入）。
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_HERE = Path(__file__).resolve().parent
RUN_ALL = str(_HERE / "run_all_tests.py")
#: 轻套件先跑（第一份快照 ~1s 就出现）‖ 尾巴套件约 11s ⇒ 观察窗口是十秒级。
ONLY_SCRIPTS = "test_pdf_target_guard.py,test_run_core_pdf_name.py,test_gui_logic.py"
_WAIT_SNAPSHOT = 90.0
_WAIT_FINISH = 240.0


def _read(path: Path):
    """读一份记录；文件不在 / JSON 不完整 ⇒ 返回 ``None``（**不抛**：被杀现场也要能读）。"""
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError:
        return None
    try:
        return json.loads(raw)
    except Exception:  # noqa: BLE001 - 半截 JSON 正是本测试要判红的东西
        return None


def _spawn(rec: Path) -> "subprocess.Popen[bytes]":
    return subprocess.Popen(
        [sys.executable, RUN_ALL, "--only-scripts=" + ONLY_SCRIPTS,
         "--records-path=" + str(rec)],
        cwd=str(_ROOT), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _wait_snapshot(proc, rec: Path, timeout: float = _WAIT_SNAPSHOT):
    """等到「进程仍存活 ⇄ 文件已是合法 JSON 且 ≥1 条」的那一刻；返回 (data, 剩下的秒数) 或 (None, 0)。"""
    t0 = time.time()
    while time.time() - t0 < timeout:
        data = _read(rec)
        if isinstance(data, dict) and data.get("results") and proc.poll() is None:
            return data, timeout - (time.time() - t0)
        if proc.poll() is not None:
            return None, 0.0
        time.sleep(0.2)
    return None, 0.0


def test_partial_snapshot_is_visible_while_the_batch_is_still_running(tmp_path):
    """①~③：存活期就能读到半程快照；最终那份更大、且不带半程标记。"""
    rec = tmp_path / "rec.json"
    proc = _spawn(rec)
    try:
        seen, _left = _wait_snapshot(proc, rec)
        assert seen is not None, (
            "子进程存活期间**没有**读到半程快照 ⇒ 批次被砍时仍是零读数（A-18 ② 的原病灶）")
        assert seen.get("partial") is True, (
            "半程快照必须带 partial=true（读侧据此知道'这份还没算 rc'）：%r"
            % {k: v for k, v in seen.items() if k != "results"})
        mid_rows = len(seen["results"])
        assert mid_rows >= 1, mid_rows
        rc = proc.wait(timeout=_WAIT_FINISH)
    finally:
        if proc.poll() is None:
            proc.kill()
    assert rc == 0, rc

    final = _read(rec)
    assert isinstance(final, dict), "最终记录读不回来（或不是合法 JSON）"
    assert "partial" not in final, (
        "半程标记 `partial` 残留进了最终证据 ⇒ 读侧会把'已完成'误读成'进行中'")
    assert final.get("exitCode") == 0, final.get("exitCode")
    assert len(final["results"]) > mid_rows, (
        "最终行数（%d）不大于半程那一刻（%d）⇒ 不是逐套件增量，而是末尾一次写"
        % (len(final["results"]), mid_rows))


def test_killed_midway_leaves_a_readable_snapshot(tmp_path):
    """④：真把编排器**杀掉** ⇒ 文件仍是合法 JSON 且有 ≥1 条（原子替换，绝不读到半截）。"""
    rec = tmp_path / "rec_killed.json"
    proc = _spawn(rec)
    seen, _left = _wait_snapshot(proc, rec)
    assert seen is not None, "还没等到半程快照，杀早了（或半程快照根本没出现）"
    proc.kill()
    proc.wait(timeout=30)

    after = _read(rec)
    assert isinstance(after, dict), (
        "杀掉之后记录读不回来 ⇒ 半截 JSON（原子替换没生效？）"
        "原文前 200 字节：%r" % (rec.read_bytes()[:200] if rec.exists() else "<缺失>"))
    assert after.get("partial") is True, after.get("partial")
    assert len(after.get("results") or []) >= 1, after.get("results")
    assert "exitCode" not in after, "被杀的那一份不该带 exitCode（它没算过 rc）"


# --------------------------------------------------------------------------- #
# 子进程入口（`run_all_tests.run_one()` 以子进程跑本脚本并取退出码）
# ⚠ 缺这段 = 主套件里本套件**零输出** ⇒ 被判 EMPTY（红）。
# --------------------------------------------------------------------------- #
if __name__ == "__main__":
    import pytest
    raise SystemExit(pytest.main([__file__, "-q", "--no-header", "-p", "no:cacheprovider"]))