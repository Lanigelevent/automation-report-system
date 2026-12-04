# -*- coding: utf-8 -*-
"""真机验收：「重跑某一期」（2026-10-24 · §96）。

它证明的是**一件用户真正关心的事**：跑完 K 期后，某一期数据不对时，
可以**只重跑那一期**（及其后续），而**该期之前的数据逐字不变**。

判据（任一不满足 ⇒ 判红）
--------------------------
**准备**
  ① 第一次运行（K=2）真的追加了 2 期（日期列数 +2）⇒ 否则后续断言全是空转。

**重跑第 2 期（最后一期）**
  ② 该期之前的第 1 期：**逐格未变**（值级对比，不是"看起来没变"）；
  ③ 该期（第 2 期）：**至少一格变了**（重新抽样 ⇒ 重跑真的重跑了）；
  ④ 期次总数**没有增加**（重跑是"替换"不是"再追加一期"）；
  ⑤ 日期集合不变（还是那两个日期）；
  ⑥ 快照是**完整副本**（含宏容器 ``xl/JDEData.bin``）⇒ 回退点本身可用；
  ⑦ 该期的 PDF 被**重新导出**（同名覆盖，mtime 前移）。

**为什么必须走真机**
--------------------
判据 ②③ 的核心是"内存态另存副本"（``SaveCopyAs``）与"先关 WPS 里已打开的
汇总表、再覆盖磁盘文件"这两步 —— 假 COM 造不出同形语义（此前本仓已因
"与真 WPS 不一致的假 COM 只给虚假安全感"吃过亏，见开发日志 §B5-x）。

跑法（需真机 WPS，机器须空闲；约 3~6 分钟）::

    web/backend/.venv/Scripts/python.exe tests/verify_rerun_period.py

退出码：0 = 通过；1 = 判红；2 = 环境不具备（显式 SKIP，**不是**通过）。
"""

from __future__ import annotations

# 控制台编码兜底（中文 Windows 控制台默认 cp936，打印 "⇒/✓/✗" 会 UnicodeEncodeError
# ⇒ 脚本**崩在打印上**，与"判红"不可分）。
try:
    import sys as _sys
    for _st in (_sys.stdout, _sys.stderr):
        getattr(_st, "reconfigure", lambda **_k: None)(errors="replace")
except Exception:  # noqa: BLE001 - 启动期兜底
    pass

import argparse
import os
import shutil
import sys
import tempfile
import time
from datetime import date, datetime, timedelta
from typing import Any

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for _p in (_ROOT, os.path.join(_ROOT, "src"), _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from _wps_quiesce import quiesce_wps  # noqa: E402

import _e2e_fixture as fx  # noqa: E402

#: 用户项目对（**链接兼容**：日报表封面公式引用的表在汇总表里都在）
SRC_TPL = os.path.join(_ROOT, "data", "_uat_user", "汇总表.xlsm")
SRC_DAILY = os.path.join(_ROOT, "data", "_uat_user", "日报表.xlsm")

#: 两期的日期（**明确指定** ⇒ 宏每轮恰好新增一列 ⇒ 断言不被"宏没推进"架空）
D1 = (date.today() + timedelta(days=1)).isoformat()
D2 = (date.today() + timedelta(days=2)).isoformat()

#: 目标期次（重跑第 2 期 = 最后一期 ⇒ 没有后续期次，不牵动别的期）
TARGET_ROUND = 2


def log(msg: str) -> None:
    print(msg, flush=True)


# --------------------------------------------------------------------------- #
# 读回（只读磁盘产物）
# --------------------------------------------------------------------------- #
def _date_cols(ws, max_col: int = 400) -> list[tuple[int, str]]:
    """读出行 1 里的日期列 → ``[(列号, "YYYY-MM-DD"), ...]``（按列序，**同日只留首次**）。

    真机实测（2026-10-24 · §96·二）：汇总表「垂直位移」**行 1 就是日期表头**，
    行 2+ 是各监测点的静态值 ⇒ 期次 = 日期列。

    ⚠ **同日只留首次**（本轮第一版判据栽在这里）：
    行 1 里除了日期列，**工作区**还有一格「监测日期」（它的值 = 本期日期）⇒
    同一个日期在行 1 出现**两次**（一次在日期列、一次在工作区，工作区在更右）⇒
    若不剔重，「末两个日期」会取到「日期列 + 工作区」这一对 ⇒
    判据把「工作区日期格」当成「上一期」⇒ **假红**（本轮实测踩到，已修）。
    """
    seen: set[str] = set()
    out: list[tuple[int, str]] = []
    for c in range(1, max_col + 1):
        v = ws.cell(row=1, column=c).value
        d = None
        if isinstance(v, datetime):
            d = v.date().isoformat()
        elif isinstance(v, date):
            d = v.isoformat()
        elif isinstance(v, (int, float)) and not isinstance(v, bool):
            serial = float(v)
            if 20000 < serial < 80000:      # 宏的日期序列号区间
                d = (datetime(1899, 12, 30) + timedelta(days=serial)).date().isoformat()
        if not d or d in seen:
            continue
        seen.add(d)
        out.append((c, d))
    return out


def _sheet_values(path: str, sheet: str, col: int, rows: int = 40) -> list[Any]:
    """读某张表某一列的**数据行**取值（行 2 起）。"""
    import openpyxl

    wb = openpyxl.load_workbook(path, data_only=True, read_only=False)
    try:
        ws = wb[sheet]
        vals = []
        for r in range(2, min(ws.max_row or 2, rows + 1) + 1):
            vals.append(ws.cell(row=r, column=col).value)
        return vals
    finally:
        wb.close()


def _snapshot_state(path: str, sheets: list[str]) -> dict[str, Any]:
    """读出「每张监测表的日期列 + 最后两期的值」——重跑前后的对比底稿。"""
    import openpyxl

    wb = openpyxl.load_workbook(path, data_only=True, read_only=False)
    try:
        state: dict[str, Any] = {}
        for name in sheets:
            if name not in wb.sheetnames:
                continue
            ws = wb[name]
            cols = _date_cols(ws)
            vals: dict[str, list[Any]] = {}
            for c, d in cols[-3:]:
                vals[d] = [ws.cell(row=r, column=c).value
                           for r in range(2, min(ws.max_row or 2, 41) + 1)]
            state[name] = {"cols": cols, "tail": vals}
        return state
    finally:
        wb.close()


def _detect_sheets(path: str) -> list[str]:
    """列出监测表（排除辅助表：下划线开头 / 天气 / 配置）。"""
    from monitor_tool.core.template_recog import detect_data_sheets

    try:
        sheets = detect_data_sheets(path)
        if sheets:
            return list(sheets)
    except Exception:  # noqa: BLE001 - 识别失败就退回手工名单
        pass
    return ["垂直位移", "水平位移", "坑外水位"]


# --------------------------------------------------------------------------- #
# 运行
# --------------------------------------------------------------------------- #
def _run(tpl: str, daily: str, pdf_path: str, *, dates: str, rounds: int,
         restore_snapshot: str | None = None):
    """跑一次 run_core（逐轮模式：K≥2 + 日报表 + 导出 PDF ⇒ 走逐轮分支）。"""
    import monitor_tool.core.run_core as rc

    cfg = rc.RunConfig(
        template_path=tpl, macro="MF_AppendNextDateColumn",
        config_values={"GEN_DATE_LIST": dates}, sheet_values={}, config_label_map={},
        daily_path=daily, export_pdf=True, pdf_path=pdf_path, pdf_append_date=False,
        rounds=rounds, sleep_scale=0.5, restore_snapshot=restore_snapshot)
    return rc.run_core(cfg)


def _main() -> int:
    for p in (SRC_TPL, SRC_DAILY):
        if not os.path.isfile(p):
            log("! 夹具不在场：%s" % p)
            return 2
    work = tempfile.mkdtemp(prefix="rerun_e2e_")
    pair = fx.make_pair(SRC_TPL, SRC_DAILY, "重跑", work=work, repoint=True)
    tpl, daily = pair.tpl, pair.daily
    log("副本：%s" % os.path.basename(tpl))
    if not pair.aligned:
        log("! 日报表外链没对齐：%r" % (pair.bad_links,))
        shutil.rmtree(work, ignore_errors=True)
        return 2
    sheets = _detect_sheets(tpl)
    log("监测表：%r" % (sheets,))
    pdf_dir = os.path.join(work, "pdf")
    os.makedirs(pdf_dir, exist_ok=True)

    problems: list[str] = []
    try:
        # ---- 第一次运行（K=2）----
        log("—— 第一次运行（K=2，日期 %s / %s）——" % (D1, D2))
        r1 = _run(tpl, daily, os.path.join(pdf_dir, "日报.pdf"),
                  dates="%s,%s" % (D1, D2), rounds=2)
        log("  追加日期：%r  轮数：%s" % (r1.appended_dates, r1.rounds_done))
        if len(r1.appended_dates) < 2:
            log("! 第一次运行没有追加到 2 期（%r）——后续断言会空转，判红。" % (r1.appended_dates,))
            return 1
        if not r1.rerun_points:
            log("! 没有留下任何快照（rerun_points 为空）⇒ 本轮 SaveCopyAs 没生效。")
            return 1
        log("  快照：%r" % ([os.path.basename(p["snapshot"]) for p in r1.rerun_points],))
        state1 = _snapshot_state(tpl, sheets)
        cols_before = {k: len(v["cols"]) for k, v in state1.items()}
        log("  日期列数：%r" % (cols_before,))
        for name, st in state1.items():
            log("  [第一次跑后] %s 末 4 个日期：%r"
                % (name, [d for _c, d in st["cols"][-4:]]))

        # ---- 计划（从运行记录出发，与产品同一条路径）----
        from monitor_tool.core.rerun_period import plan_rerun, rerun_plan_message
        from monitor_tool.core.run_record import build_run_record

        record = build_run_record(r1, template_path=tpl, daily_path=daily)
        plan = plan_rerun(record, TARGET_ROUND)
        if not plan.get("ok"):
            log("! 规划失败：%s" % plan.get("reason"))
            return 1
        log("  计划：%s" % rerun_plan_message(plan))

        # ---- 快照完整性（回退点本身可用）----
        snap = plan["snapshot"]
        if not os.path.isfile(snap):
            problems.append("快照文件不存在：%s" % snap)
        else:
            import zipfile
            try:
                with zipfile.ZipFile(snap) as zf:
                    names = zf.namelist()
                if not any(n.endswith("JDEData.bin") for n in names):
                    problems.append("快照里没有宏容器（JDEData.bin）⇒ 回退点不可用")
                log("  快照条目：%d（宏容器 %s）"
                    % (len(names), any(n.endswith("JDEData.bin") for n in names)))
            except Exception as exc:  # noqa: BLE001
                problems.append("快照不是合法 zip：%r" % (exc,))
            # 快照**自己**的日期列（这份快照到底捕获了哪个状态？）
            try:
                snap_state = _snapshot_state(snap, sheets)
                for name, st in snap_state.items():
                    log("  [快照里的] %s 末 4 个日期：%r"
                        % (name, [d for _c, d in st["cols"][-4:]]))
            except Exception as exc:  # noqa: BLE001
                log("  ! 读快照失败：%r" % (exc,))

        # ---- 第二次运行（重跑第 2 期）----
        pdf2 = os.path.join(pdf_dir, "日报.pdf")
        log("—— 重跑第 %d 期（日期清单 %r）——" % (TARGET_ROUND, plan["dates"]))
        pdf_mtime_before = {}
        for name in os.listdir(pdf_dir):
            pdf_mtime_before[name] = os.path.getmtime(os.path.join(pdf_dir, name))
        r2 = _run(tpl, daily, pdf2, dates=",".join(plan["dates"]),
                  rounds=int(plan["rounds"]), restore_snapshot=snap)
        log("  追加日期：%r  轮数：%s" % (r2.appended_dates, r2.rounds_done))
        if r2.fatal_err:
            problems.append("重跑失败：%s" % r2.fatal_err)

        state2 = _snapshot_state(tpl, sheets)
        cols_after = {k: len(v["cols"]) for k, v in state2.items()}
        log("  日期列数：%r" % (cols_after,))
        for name, st in state2.items():
            log("  [重跑之后] %s 末 4 个日期：%r"
                % (name, [d for _c, d in st["cols"][-4:]]))

        # ② 该期之前逐格未变；③ 该期至少一格变了；④ 期数没增加；⑤ 日期集合不变
        changed_sheets: list[str] = []
        for name in state1:
            if name not in state2:
                continue
            a, b = state1[name], state2[name]
            da = [d for _c, d in a["cols"]]
            db = [d for _c, d in b["cols"]]
            if len(da) != len(db):
                problems.append("%s：期次总数变了（%d → %d）——重跑成了「再追加一期」"
                                % (name, len(da), len(db)))
            if da[-2:] != db[-2:]:
                problems.append("%s：最后两期的日期变了（%r → %r）" % (name, da[-2:], db[-2:]))
            prev_date = da[-2] if len(da) >= 2 else None
            target_date = da[-1] if da else None
            if prev_date and prev_date in a["tail"] and prev_date in b["tail"]:
                va, vb = a["tail"][prev_date], b["tail"][prev_date]
                if va != vb:
                    diff = sum(1 for x, y in zip(va, vb) if x != y)
                    problems.append("%s：第 1 期（%s）**变了**（%d 格不同）——重跑不该动它之前的期次"
                                    % (name, prev_date, diff))
                else:
                    log("  %s：第 1 期（%s）逐格未变 ✔" % (name, prev_date))
            if target_date and target_date in a["tail"] and target_date in b["tail"]:
                va, vb = a["tail"][target_date], b["tail"][target_date]
                if va == vb:
                    # 该表**模板不重新抽样**（值是"复制上一期"）⇒ 重跑后逐格相同是**预期**
                    log("  %s：第 %d 期（%s）逐格未变（该表模板不重新抽样，值是复制上一期）"
                        % (name, TARGET_ROUND, target_date))
                else:
                    diff = sum(1 for x, y in zip(va, vb) if x != y)
                    changed_sheets.append(name)
                    log("  %s：第 %d 期（%s）有 %d 格变了 ✔" % (name, TARGET_ROUND, target_date, diff))
        if not changed_sheets:
            problems.append("**没有任何一张表**的第 %d 期发生变化——重跑没有重新抽样"
                            % TARGET_ROUND)

        # ⑦ PDF 重导（同名覆盖 ⇒ mtime 前移）
        changed = []
        for name in os.listdir(pdf_dir):
            p = os.path.join(pdf_dir, name)
            if name not in pdf_mtime_before or os.path.getmtime(p) > pdf_mtime_before[name] + 0.5:
                changed.append(name)
        log("  PDF：%r（本次重新生成：%r）" % (sorted(os.listdir(pdf_dir)), sorted(changed)))
        if not changed:
            problems.append("没有任何 PDF 被重新导出（重跑没有出报告？）")

        if problems:
            log("")
            log("判红：")
            for p in problems:
                log("  ✗ %s" % p)
            return 1
        log("")
        log("⇒ 全部判据通过")
        return 0
    finally:
        try:
            quiesce_wps(paths=[tpl, daily], timeout=90)
        except Exception as exc:  # noqa: BLE001
            log("! WPS 收尾异常：%r" % (exc,))
        time.sleep(0.5)
        shutil.rmtree(work, ignore_errors=True)


def main() -> int:
    ap = argparse.ArgumentParser(description="重跑某一期（真机）")
    ap.parse_args()
    try:
        return _main()
    except KeyboardInterrupt:
        return 2


if __name__ == "__main__":
    sys.exit(main())
