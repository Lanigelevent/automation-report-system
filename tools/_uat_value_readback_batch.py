#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""R2-1 观察期 → 半开的**真机批次**（连续 N 次零误报判定）。

跑法：``python tools/_uat_value_readback_batch.py [--rounds N] [--ledger PATH]``
（``--rounds`` 默认 30 = 路线图 R2-4 明写的退出条件「连续 30 次真机运行零误报」）

每轮调 ``tools/_uat_value_readback.py --json``（真模板 + 真 WPS，1 轮宏），
按**字段**（不按人读的表）统计「有迹象」的表。

⚠ **本脚本 v2 修掉了 v1 的两处假绿**（v1 的结论不可用，v2 的才算）：

  ① **达标阈值曾是"跑了多少轮"**（``clean == n`` ⇒ 打印「允许升第②档」）。
     12 轮跑完 v1 就宣称达标 —— 而路线图 R2-4 的退出条件是**连续 30 次**。
     ⇒ v2 用**硬常量** ``REQUIRED_CLEAN_ROUNDS = 30``，且读**台账**算
     **连续干净轮数**（跨多次调用累积；中间任何一轮不干净都会打断连续性）。
  ② **「10 张表可判」是硬编码字符串**，与实际判了几张表无关；且 v1 靠
     **正则**解析人读的表 —— 表名里带空格就整行漏匹配 ⇒ 漏掉的行永远
     不会被计成「有迹象」⇒ **静默假绿**（《质量流程手册》把「正则与输出
     格式脱钩」列为根因）。⇒ v2 走 ``--json`` 出口读字段，**并如实报告
     实际可判表数**；**JSON 缺失/不可解析 ⇒ 该轮判为不干净**（不得当作干净）。

退出码：
  0 = 达标（台账里**连续干净** ≥ 30 次）⇒ 此时才允许把值级判官升到第 ② 档；
  1 = 未达标（连续干净 < 30，或本轮出现迹象）；
  2 = 环境缺失（WPS 被占用 / 缺夹具）⇒ 显式 SKIP，不是「通过」。

⚠ 每轮都**复制**模板到临时目录再跑，产品模板不动。
⚠ 必须**串行**：真机 WPS 独占（两个并发会得到 -2147418111）。
"""
from __future__ import annotations

# 控制台编码兜底（2026-07-20 多角色审查）：中文 Windows 控制台默认 cp936，
# 打印 ✓/✗/⇒ 这类字符会 UnicodeEncodeError ⇒ 守卫“崩”与“判红”不可分。
# 只把“无法编码”降级为替换符（**不改编码本身**，中文仍可读）。
try:
    import sys as _sys_c
    for _st_c in (_sys_c.stdout, _sys_c.stderr):
        getattr(_st_c, "reconfigure", lambda **_k: None)(errors="replace")
except Exception:  # noqa: BLE001 — 启动期兜底，失败不影响脚本本身
    pass


import argparse
import json
import os
import subprocess
from pathlib import Path
import sys
from datetime import datetime

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
PY = os.path.join(_ROOT, "web", "backend", ".venv", "Scripts", "python.exe")
UAT = os.path.join(_HERE, "_uat_value_readback.py")
JSON_MARK = "@@UAT_JSON@@"

# 路线图 §R2-4「观察期 → 半开」的退出条件：**连续 30 次真机运行零误报**。
# ⚠ 这是**判据**，不是"跑够几轮"—— 跑够 30 轮但中间有一轮不干净 ⇒ 不达标。
REQUIRED_CLEAN_ROUNDS = 30

# 台账：机器本地的运行记录（logs/ 已被 .gitignore 忽略 ⇒ 不入库、只留证据）。
# 放在 logs/ 而不是 data/：data/ 是**用户的业务数据**目录，不该被工具的运行记录占用。
DEFAULT_LEDGER = os.path.join(_ROOT, "logs", "uat_value_readback_batch.json")
MAX_LEDGER_ROUNDS = 400  # 台账只留最近 N 轮，避免无限增长

# 一张表只要命中任一迹象就算「有迹象」
_SIGN_KEYS = ("missing_rows", "error_cells", "nonfinite")


def _parse_json_line(out: str):
    """从 UAT 输出里取 JSON 出口。取不到 ⇒ 返回 None（调用方据此判该轮不干净）。"""
    for line in (out or "").splitlines():
        if line.startswith(JSON_MARK):
            try:
                return json.loads(line[len(JSON_MARK):])
            except Exception:  # noqa: BLE001
                return None
    return None


def _signs_of(sheet: dict) -> list:
    """一张表的迹象清单（空列表 = 无迹象）。"""
    bits = []
    for k in _SIGN_KEYS:
        v = sheet.get(k) or 0
        if v:
            bits.append("%s=%s" % (k, v))
    if sheet.get("identical_to_prev"):
        bits.append("identical_to_prev=True")
    return bits


def _load_ledger(path: str) -> list:
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        rounds = data.get("rounds")
        return rounds if isinstance(rounds, list) else []
    except Exception:  # noqa: BLE001 — 台账缺失/损坏 ⇒ 从零开始（不得当成"已达标"）
        return []


def _save_ledger(path: str, rounds: list) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    payload = {
        "required": REQUIRED_CLEAN_ROUNDS,
        "updatedAt": datetime.now().isoformat(timespec="seconds"),
        "rounds": rounds[-MAX_LEDGER_ROUNDS:],
    }
    tmp = path + ".tmp"
    with Path(tmp).open("w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def _trailing_clean(rounds: list) -> int:
    """台账末尾**连续**干净轮数（任何一轮不干净即打断连续性）。"""
    n = 0
    for r in reversed(rounds):
        if r.get("clean"):
            n += 1
        else:
            break
    return n


def main() -> int:
    ap = argparse.ArgumentParser(description="R2-1 真机零误报批次")
    ap.add_argument("--rounds", type=int, default=REQUIRED_CLEAN_ROUNDS,
                    help="本轮跑几轮（默认 %(default)s = 路线图要求的 30）")
    ap.add_argument("--ledger", default=DEFAULT_LEDGER, help="台账路径")
    args = ap.parse_args()

    rounds = _load_ledger(args.ledger)
    before = _trailing_clean(rounds)
    print("台账：%s（已有 %d 轮，末尾连续干净 %d 次）" % (args.ledger, len(rounds), before))
    print()

    skipped = 0
    for i in range(1, args.rounds + 1):
        p = subprocess.run([PY, UAT, "--json"], cwd=_ROOT, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=1800)
        out = p.stdout or ""
        payload = _parse_json_line(out)
        if payload is None:
            reason = "未取到 JSON 出口（rc=%d）—— 该轮**不算干净**" % p.returncode
            if p.returncode == 2:
                skipped += 1
                reason = "环境缺失（rc=2，显式 SKIP）—— 该轮**不算干净**"
            print("  轮 %2d：%s" % (i, reason))
            rounds.append({"ts": datetime.now().isoformat(timespec="seconds"),
                           "clean": False, "detail": reason})
            continue
        hits = []
        for sh in payload.get("sheets") or []:
            if not sh.get("judged"):
                continue
            bits = _signs_of(sh)
            if bits:
                hits.append("%s(%s)" % (sh.get("name"), "、".join(bits)))
        judged = payload.get("judged")
        total = payload.get("total")
        if hits:
            print("  轮 %2d：**有迹象** %s（可判 %s/%s 张表）" % (i, "、".join(hits), judged, total))
            rounds.append({"ts": datetime.now().isoformat(timespec="seconds"),
                           "clean": False, "detail": "、".join(hits)})
        else:
            print("  轮 %2d：干净（可判 %s/%s 张表，0 迹象）" % (i, judged, total))
            rounds.append({"ts": datetime.now().isoformat(timespec="seconds"),
                           "clean": True, "detail": ""})
        _save_ledger(args.ledger, rounds)

    streak = _trailing_clean(rounds)
    total_clean = sum(1 for r in rounds if r.get("clean"))
    print()
    print("===== 批次结论 =====")
    print("  台账总轮数：%d（干净 %d，不干净 %d）" % (len(rounds), total_clean, len(rounds) - total_clean))
    print("  末尾连续干净：%d 次（判据要求 %d 次）" % (streak, REQUIRED_CLEAN_ROUNDS))
    print("  台账路径：%s" % args.ledger)
    if skipped:
        print("  ⚠ 本次有 %d 轮因环境缺失被显式跳过（不算干净）" % skipped)
    print()
    if streak >= REQUIRED_CLEAN_ROUNDS:
        print("  ⇒ **连续 %d 次零误报** ⇒ 达标，可把值级判官升到第 ② 档"
              "（V1/V2 判红进 outcome=warn）" % streak)
        return 0
    print("  ⇒ **未达标**（连续 %d / %d 次）⇒ **不得**升判红。"
          "可继续跑批次累积台账（中断一次即清零）。" % (streak, REQUIRED_CLEAN_ROUNDS))
    return 1


if __name__ == "__main__":
    sys.exit(main())
