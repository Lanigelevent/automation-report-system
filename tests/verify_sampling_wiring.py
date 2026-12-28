# -*- coding: utf-8 -*-
"""真机验收：A 层接线（T2 阶段 1 切片②）—— **开/关双侧 + 输出列逐格 + 跨轮**。

判据（任一不满足 ⇒ 判红）
--------------------------
**ON（开关打开）**
  ① 计划非空，且每张被接管的表**只落在一列**（``target_col`` 唯一）；
  ② 计划目标列 == 落盘后「行 1 首段连续日期列」的**最右列**（本期新列），
     且**不等于**生成列（源列）⇒ 证明"写对了列"（2026-10-21 的缺陷是写生成列）；
  ③ 落盘后目标列**逐格等于**计划值（不是抽样 12 格看个大概）；
  ④ 生成列（源列）仍带 ``RAND`` 公式 ⇒ 下一轮抽样不会停滞；
  ⑤ **第二轮**（同一副本继续追加）：
     · 目标列再次前移恰好 1 列；
     · 第一轮写过的列**逐格未变**（不改历史）；
     · 新列值与上一列**绝大多数不同**（抽样不是固定偏移）；
     · 生成列公式仍在。

**OFF（默认关）**
  ⑥ 不产出任何写入计划；
  ⑦ 抽样列仍是公式（默认关 ⇒ 行为与升档前逐字一致）。

跑法（需真机 WPS，机器须空闲；约 1~2 分钟）::

    web/backend/.venv/Scripts/python.exe tests/verify_sampling_wiring.py
    web/backend/.venv/Scripts/python.exe tests/verify_sampling_wiring.py --std
    web/backend/.venv/Scripts/python.exe tests/verify_sampling_wiring.py --selftest  # 纯 CPU

退出码：0 = 通过；1 = 判红；2 = 环境不具备（显式 SKIP，**不是**通过）。
"""

from __future__ import annotations

# 控制台编码兜底（2026-10-20）：中文 Windows 控制台默认 cp936，打印 "⇒/✓/✗"
# 会 UnicodeEncodeError ⇒ 脚本**崩在打印上**（与"判红"不可分）。
try:
    import sys as _sys
    for _st in (_sys.stdout, _sys.stderr):
        getattr(_st, "reconfigure", lambda **_k: None)(errors="replace")
except Exception:  # noqa: BLE001 - 启动期兜底
    pass

import argparse
import json
import math
import os
import shutil
import sys
import tempfile
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for _p in (_ROOT, os.path.join(_ROOT, "src"), _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import _e2e_fixture as fx  # noqa: E402
from _wps_quiesce import quiesce_wps  # noqa: E402

# 列号→列字母：§128 · N2 收敛到 `core/column_ref.py`（单一事实源，本文件只转发）。
# 名字保持 `_col_letter` ⇒ 别名指向**同一个对象**，不是第二份实现。
from monitor_tool.core.column_ref import col_letter as _col_letter  # noqa: E402

PROD = os.path.join(_ROOT, "data", "_uat_user", "汇总表.xlsm")
STD = os.path.join(_ROOT, "data", "templates", "模板.xlsm")
MACRO = "一键合并执行"
EVIDENCE = os.path.join(_ROOT, "logs", "_verify_sampling_wiring.json")
# 日期序列号区间：§129 · N12 收敛到 `core/sampling_wiring.py`（宏 `_mfIsDate` 的
# 单源，本文件只转发）。名字保持 `_SERIAL_LO` / `_SERIAL_HI` ⇒ 别名指向**同一个值**，
# 不是第二处定义 ⇒ 真机对照的口径与生产**永远同步**（此前是两个裸字面量）。
from monitor_tool.core.sampling_wiring import (  # noqa: E402
    DATE_SERIAL_MAX as _SERIAL_HI,
)
from monitor_tool.core.sampling_wiring import (
    DATE_SERIAL_MIN as _SERIAL_LO,
)

#: 跨轮场景的**两期日期**（**明确指定** ⇒ 宏每轮恰好新增一列 ⇒ 跨轮断言才真正被检验）。
#: 理由见 `_set_gen_date_list` 的 docstring：生产汇总表按续列算法（各表最大日期 + 间隔）
#: 算出的下一期会落在已占用/非法日期上 ⇒ 跳过该表 ⇒ 跨轮断言空转。
DATE_ROUND1 = "2026-10-22"
DATE_ROUND2 = "2026-10-23"

#: 多期连跑的**期数**（证据强度：每期都断言"目标列前移 / 历史未变 / 本期值与上期不同"）。
#: ⚠ 这是"多期零误报"的**证据**，不等于"升档默认开"的决定（那是产品决策）。
MULTI_ROUNDS = 5


def _round_date(idx: int) -> str:
    """第 ``idx`` 期（0 基）的日期：自 2026-10-22 起**逐日**递增（互不重复 ⇒ 宏每期都真新增一列）。"""
    base = date(2026, 10, 22)
    return (base + timedelta(days=idx)).isoformat()


def log(msg: str) -> None:
    print(msg, flush=True)


# --------------------------------------------------------------------------- #
# 真机跑
# --------------------------------------------------------------------------- #

def _run_one(path: str, *, enable: bool, sheets: tuple[str, ...] | None = None):
    """在**副本**上跑一次 run_core（可开/关 A 层开关；可指定**灰度名单**）。

    :param sheets: 灰度名单（``None`` = 不动，用生产当前值；``()`` = 全表接管）
    """
    import monitor_tool.core.run_core as rc
    from monitor_tool.core import sampling_apply

    old = sampling_apply.T2_SAMPLING_ENABLED
    old_sheets = sampling_apply.T2_SAMPLING_SHEETS
    sampling_apply.T2_SAMPLING_ENABLED = enable
    if sheets is not None:
        sampling_apply.T2_SAMPLING_SHEETS = sheets
    try:
        return rc.run_core(rc.RunConfig(
            template_path=path, macro=MACRO,
            config_values={}, sheet_values={}, config_label_map={},
            daily_path=None, export_pdf=False, pdf_append_date=False,
            rounds=1, sleep_scale=0.5))
    finally:
        sampling_apply.T2_SAMPLING_ENABLED = old
        sampling_apply.T2_SAMPLING_SHEETS = old_sheets


def _quiesce(path: str) -> dict:
    """真机纪律：跑完**立刻完全关闭**本次工作簿（同名文件不得跨用例占用）。"""
    q = quiesce_wps(paths=[path], timeout=60)
    log("  WPS 收尾：ok=%s remaining=%r" % (q.get("ok"), q.get("remaining")))
    return q


def _set_gen_date_list(path: str, dates: str) -> None:
    """把 ``GEN_DATE_LIST`` 写进副本的配置表（**保全宏容器**）。

    为什么需要（2026-10-22 实测出来的证据缺口）
    -------------------------------------------
    跨轮断言（"目标前移 1 列 / 历史列不变 / 新值不重复"）**只有在宏第二轮真的
    新增了一列时**才成立。而生产汇总表第二轮**没有**新增列 —— 续列算法按
    「各表最大日期 + 间隔」算出的下一期落在**已占用/非法**的日期上 ⇒ 跳过该表
    ⇒ A 层按契约**不接管** ⇒ 跨轮断言**空转**。
    （上一版判据把"没有写入计划"一律读成"接线没生效" ⇒ 假红；本版按"宏有没有
    恰好新增一列"区分，但那样跨轮断言就永远不适用 ⇒ 拿不到跨轮证据。）

    ⇒ 这里给两轮**各指定一个明确的新日期**：宏的 ``MF_AddColumnsToSheets`` 会消费
    ``useGen._dates``（由 ``GEN_DATE_LIST`` 经 ``_mfParseDateList`` 解析）⇒
    每轮恰好新增一列 ⇒ 跨轮断言才真正被检验。

    写法用仓库自己的 ``save_full_config``（openpyxl 写回 + **宏容器保全**，
    已由 ``tests/test_save_config_preserves_macro.py`` 路径级守卫证明），且它
    ① 会先查文件占用（WPS 开着时直接抛，不会被 WPS 内存旧版回滚）
    ② 只更新已有键的**值列**、不碰标签列
    ③ ``random_values=None`` ⇒ **不清空**各表随机参数。
    """
    from monitor_tool.core.config_io import read_full_config, save_full_config

    kv, switches, err = read_full_config(path)
    if err:
        raise RuntimeError("读取配置失败：%r" % (err,))
    values = dict(kv or {})
    values["GEN_DATE_LIST"] = dates
    save_full_config(path, values, dict(switches or {}), {}, None)
    log("  已写 GEN_DATE_LIST=%r（跨轮场景：每轮恰好新增一列）" % dates)


# --------------------------------------------------------------------------- #
# 离线读回（只读磁盘产物）
# --------------------------------------------------------------------------- #

def _is_dateish(v: Any) -> bool:
    """是否日期（宏 ``_mfIsDate`` 口径：日期对象或 20000~80000 的序列号）。"""
    if isinstance(v, (datetime, date)):
        return True
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return _SERIAL_LO < float(v) < _SERIAL_HI
    return False


def _inspect(path: str, focus: dict[str, list[int]]) -> dict:
    """读落盘产物：每张表的日期段 / 生成列 / **关注行**的目标列与前一列值。

    :param focus: ``{表名: [行号, ...]}`` —— 只取这些行的值（证据按计划格对账）
    """
    import openpyxl

    wb = openpyxl.load_workbook(path, data_only=True, read_only=False)
    wbf = openpyxl.load_workbook(path, data_only=False, read_only=False)
    out: dict = {"sheets": {}}
    try:
        for ws in wb.worksheets:
            name = ws.title
            if name.startswith("_"):
                continue
            wsf = wbf[name]
            # ⚠ 【2026-10-22 修】扫描窗口**不得截断**。
            # 原先写死 ``max_col = min(ws.max_column, 200)`` ⇒ 生产汇总表的日期区有
            # 355+ 列（3..358）、生成列在 359/360 ⇒ 截断后本闸**结构性地看不到**它们：
            #   ① 日期段只到 200 ⇒ 「计划目标列 358 ≠ 落盘最后日期列 200」等判据**假红**；
            #   ② 取值只读 {200, 199} ⇒ 「输出列逐格不一致」**假红**；
            #   ③ 生成列扫描不到 ⇒ 「生成列的 RAND 公式不见了」**假红**。
            # 实测全宽扫描 **0.00~0.01s/表**（openpyxl iter_rows 很快）⇒ 截断没有任何
            # 性能价值，反而让本闸对"长日期区模板"恒假红（2026-10-22 真机首跑即踩）。
            max_col = ws.max_column
            max_row = min(ws.max_row, 500)
            # 行 1：首段连续日期列（与宏 MF_DetectSheet 同源）
            dates = [c for c in range(1, max_col + 1)
                     if _is_dateish(ws.cell(row=1, column=c).value)]
            run: list[int] = []
            if dates:
                run = [dates[0]]
                for c in dates[1:]:
                    if c == run[-1] + 1:
                        run.append(c)
                    else:
                        break
            # 生成列：任何一行含 RAND 公式的列（公式版工作簿）
            rand_rows: dict[int, int] = {}
            rand_row_idx: dict[int, list[int]] = {}
            for row in wsf.iter_rows(min_row=2, max_row=max_row, max_col=max_col):
                for cell in row:
                    v = cell.value
                    if isinstance(v, str) and "RAND(" in v.upper():
                        rand_rows[cell.column] = rand_rows.get(cell.column, 0) + 1
                        rand_row_idx.setdefault(cell.column, []).append(cell.row)
            last = run[-1] if run else 0
            prev = run[-2] if len(run) >= 2 else 0
            rows = sorted({int(r) for r in focus.get(name, [])})
            values: dict[str, Any] = {}
            for col in {last, prev} - {0}:
                for r in rows:
                    values["%s%d" % (_col_letter(col), r)] = ws.cell(r, col).value
            # 【2026-10-22】本期新列在**生成列的 RAND 行**上的值（按**行号**配对）。
            # ⚠ 为什么按行号而不是按单元格引用：生成列在 I 列、本期新列在 E 列
            #   ⇒ 引用文本（"I2" vs "E2"）**对不上** ⇒ 按引用配对会整段跳过（判别力为零）。
            #   行号是两边**共同**的键 ⇒ 用字符串行号（JSON 往返后仍是字符串）。
            # ⚠ 这里**只**取"新列在同一批行上的值"（判据 ③ 用它判"名单外的表数据在位"）。
            #   ⚠ 曾经还想取"生成列同行的值"来判接管与否 ⇒ **放弃**：随机列公式是
            #   **相对引用**（OFFSET(F2,0,-2)）⇒ 生成列同行的值 ≠ 新列该行的值
            #   ⇒ 那个等式根本不存在（2026-10-22 实测：差 0.06~1.2，全是误报）。
            #   "未接管"的权威事实源是**写入计划**（A 层写入的唯一入口），不从产物反推。
            target_same_rows: dict[str, Any] = {}
            prev_same_rows: dict[str, Any] = {}
            if last:
                for rlist in rand_row_idx.values():
                    for r in rlist:
                        target_same_rows[str(r)] = ws.cell(r, last).value
            if prev:
                for rlist in rand_row_idx.values():
                    for r in rlist:
                        prev_same_rows[str(r)] = ws.cell(r, prev).value
            out["sheets"][name] = {
                "date_run": run,
                "last_date_col": last,
                "prev_col": prev,
                "rand_cols": sorted(rand_rows),
                "rand_rows": {str(c): n for c, n in sorted(rand_rows.items())},
                "values": values,
                "target_same_rows": target_same_rows,
                "prev_same_rows": prev_same_rows,
                "max_row": ws.max_row,
                "max_col": ws.max_column,
            }
    finally:
        wb.close()
        wbf.close()
    return out


# --------------------------------------------------------------------------- #
# 判据（纯函数 ⇒ 可在 --selftest 里做"打坏它必红"）
# --------------------------------------------------------------------------- #

def _same(a: Any, b: float) -> bool:
    """数值相等（严格：相对 1e-12 / 绝对 1e-9；非数值一律不等）。"""
    if isinstance(a, bool) or a is None:
        return False
    try:
        x = float(a)
    except (TypeError, ValueError):
        return False
    return math.isclose(x, float(b), rel_tol=1e-12, abs_tol=1e-9)


def _plan_by_sheet(plan: list[dict]) -> dict[str, list[dict]]:
    """按表分组（跳过坏条目）。"""
    out: dict[str, list[dict]] = {}
    for e in plan or []:
        if not isinstance(e, dict):
            continue
        name = str(e.get("sheet") or "")
        if not name:
            continue
        out.setdefault(name, []).append(e)
    return out


def _macro_col_delta(name: str, pre_insp: dict | None, insp: dict) -> int:
    """宏给本表新增了几列（后 − 前）；**拿不到 ⇒ 0**（按"未新增"处理，不猜）。

    ⚠ 这是 A 层的**接管前提**（产品契约，
      ``src/monitor_tool/core/sampling_wiring.py::apply_t2_sampling``）：
      只有「宏后行 1 首段连续日期列最右列 == 宏前末列 + 1」才接管 ⇒ 差值必须**恰好是 1**。
    """
    pre = ((pre_insp or {}).get("sheets") or {}).get(name) or {}
    post = ((insp or {}).get("sheets") or {}).get(name) or {}
    a = int(pre.get("last_date_col") or 0)
    b = int(post.get("last_date_col") or 0)
    if a == 0 or b == 0:
        # 宏前/后没有日期区 ⇒ A 层不可能有快照 ⇒ 契约上"不接管"
        return 0
    return b - a


def _judge_on(plan: list[dict], insp: dict, pre_insp: dict | None = None) -> list[str]:
    """ON 判据：目标列唯一/是本期新列/逐格相等/生成列公式保留。

    ⚠ 【2026-10-22】**接管与否取决于「宏有没有恰好新增一列」**（产品契约）：
      只有「宏后行 1 首段连续日期列最右列 == 宏前末列 + 1」才接管，
      否则**一律不接管、不猜**。
    ⇒ 本闸**不得**把「宏这一轮没新增一列」读成「接线没生效」：
      宏的续列算法本身就有「若该日期已存在则跳过该表」的规则（需求规格 §8.1），
      真机上确实会出现某表这一轮没新增列 ⇒ 此时 A 层**不接管才是对的**。
      （2026-10-22 真机首跑踩到：生产汇总表第二轮宏未新增列 ⇒ 旧判据假红。）

    :param pre_insp: **宏前**的落盘观测量（缺省 = 不比较列数 ⇒ 一律按"必须接管"判）。
    """
    problems: list[str] = []
    by_sheet = _plan_by_sheet(plan)
    post_sheets = (insp.get("sheets") or {})
    names = sorted(set(by_sheet) | set(post_sheets))
    if not names:
        return ["ON 跑完后落盘产物里没有任何监测表 ⇒ 无法判定"]
    for name in names:
        info = post_sheets.get(name)
        if not info:
            problems.append("%s：落盘产物里找不到该表" % name)
            continue
        entries = by_sheet.get(name) or []
        delta = _macro_col_delta(name, pre_insp, insp)
        if pre_insp is not None and delta != 1:
            # 契约：不是「恰好新增一列」⇒ **不应接管**（不猜）
            if entries:
                problems.append(
                    "%s：宏本轮新增 %d 列（≠1）⇒ 按契约 A 层**不应接管**，却有 %d 格写入计划"
                    % (name, delta, len(entries)))
            continue
        if not entries:
            problems.append(
                "%s：宏新增了一列 ⇒ A 层**必须接管**，却没有写入计划（接线未生效）" % name)
            continue
        targets = {int(e.get("target_col") or 0) for e in entries}
        if len(targets) != 1:
            problems.append("%s：计划目标列不唯一 %r（应只写一列）" % (name, sorted(targets)))
            continue
        target = targets.pop()
        last = int(info.get("last_date_col") or 0)
        if target != last:
            problems.append("%s：计划目标列 %d ≠ 落盘最后日期列 %d（写错列）"
                            % (name, target, last))
        if target not in (info.get("date_run") or []):
            problems.append("%s：目标列 %d 不在日期段 %r 里" % (name, target, info.get("date_run")))
        sources = {int(e.get("source_col") or 0) for e in entries}
        if target in sources:
            problems.append("%s：目标列 %d == 生成列（源列与目标列又混了）" % (name, target))
        bad = []
        for e in entries:
            want = e.get("value")
            got = (info.get("values") or {}).get(str(e.get("cell")))
            try:
                ok = want is not None and _same(got, float(want))
            except (TypeError, ValueError):
                ok = False
            if not ok:
                bad.append(e)
        if bad:
            problems.append("%s：输出列逐格不一致 %d/%d 格（例 %s）"
                            % (name, len(bad), len(entries),
                               ", ".join(str(e.get("cell")) for e in bad[:5])))
        for src in sources:
            if int((info.get("rand_rows") or {}).get(str(src), 0)) <= 0:
                problems.append("%s：生成列 %d 的 RAND 公式不见了（被覆写 ⇒ 下轮停滞）"
                                % (name, src))
    return problems


def _judge_run2(plan1: list[dict], plan2: list[dict],
                insp1: dict, insp2: dict) -> list[str]:
    """第二轮判据 ⑤：目标前移 1 列、历史列不变、新值不重复、公式仍在。

    ⚠ 【2026-10-22】跨轮断言**只在「宏本轮确实新增了一列」时适用**：
      若宏没新增列（续列算法「若该日期已存在则跳过该表」），A 层按契约**不接管**
      ⇒ 既没有新计划，宏也可能就地重算那一列 ⇒ "历史列未变"不再成立 ⇒ 不该据此判红。
    """
    problems = _judge_on(plan2, insp2, pre_insp=insp1)
    by1 = _plan_by_sheet(plan1)
    by2 = _plan_by_sheet(plan2)
    # ⚠【2026-10-22】跨轮断言**不得空转**：若宏第二轮**没有**新增任何一列，
    #   下面那组断言（目标前移 / 历史未变 / 值不重复）一条也不会被执行
    #   ⇒ 「跨轮不冻结」就成了一句**没人验证**的话（这正是本闸上一版的真实状态：
    #   生产汇总表第二轮按续列算法跳过该表 ⇒ 断言空转 ⇒ 只能靠"没有计划"反推接线坏没坏）。
    #   ⇒ 这里显式判红：跨轮证据必须**真的被检验过**。
    if not any(_macro_col_delta(n, insp1, insp2) == 1
               for n in (insp1.get("sheets") or {})):
        problems.append(
            "第二轮宏**没有**新增任何一列 ⇒ 跨轮断言（目标前移/历史未变/值不重复）**空转**"
            "⇒ 「跨轮不冻结」未被验证（场景构造问题：GEN_DATE_LIST 未生效？）")
    for name in sorted(set(by1) & set(by2)):
        if _macro_col_delta(name, insp1, insp2) != 1:
            continue                      # 宏本轮没新增列 ⇒ 跨轮断言不适用
        t1 = {int(e.get("target_col") or 0) for e in by1[name]}
        t2 = {int(e.get("target_col") or 0) for e in by2[name]}
        first = t1.pop() if len(t1) == 1 else 0
        if first and len(t2) == 1:
            b = t2.pop()
            if b != first + 1:
                problems.append("%s：第二轮目标列 %d 不是首轮的下一列 %d（宏未插一列？）"
                                % (name, b, first + 1))
        info2 = (insp2.get("sheets") or {}).get(name) or {}
        prev2 = int(info2.get("prev_col") or 0)
        if first and prev2 and first != prev2:
            problems.append("%s：落盘的第二列（%d）不是第一轮目标列（%d）"
                            % (name, prev2, first))
        # 第一轮写过的列在第二轮后必须逐格未变
        changed = []
        info1 = (insp1.get("sheets") or {}).get(name) or {}
        vals1 = info1.get("values") or {}
        vals2 = info2.get("values") or {}
        for e in by1[name]:
            addr = str(e.get("cell"))
            try:
                same = _same(vals2.get(addr), float(vals1.get(addr)))
            except (TypeError, ValueError):
                same = False
            if addr in vals1 and addr in vals2 and not same:
                changed.append(addr)
        if changed:
            problems.append("%s：第二轮改动了第一轮写过的格 %d 个（例 %s）"
                            % (name, len(changed), ", ".join(changed[:5])))
        # ⚠【2026-10-22】"抽样不冻结"（新列值与上一列绝大多数不同）**不在这里判**：
        #   本循环里的表都是**被接管**的（出现在 by2 里），而这条判据只对**未被接管**
        #   的表成立 —— 见函数末尾那段（含"为什么"）。被接管表的等价保证是
        #   「落盘值逐格 == 计划值」+「历史列逐格未变」（上面两条）。
    # ---- "抽样不冻结"：只对**未被接管**的表判 ----
    #   · 未接管 ⇒ 宏把**随机列的值**复制到新日期列 ⇒ 与上一列几乎必然不同；
    #   · 被接管 ⇒ 新列 = 「上期**输出列**值 + 增量」，而"上一列"是**日期区**的
    #     前一列 —— 两者是**不同的东西**，比它们没有意义；增量还可能为 0
    #     ⇒ 判据会**误报**（2026-10-22 真机实测：3/5 不同 ⇒ 判红"抽样停滞"，
    #       实为**判据不适用**）。
    for name in sorted(set(insp2.get("sheets") or {}) - set(by2)):
        info2 = (insp2.get("sheets") or {}).get(name) or {}
        prev_vals = info2.get("prev_same_rows") or {}
        new_vals = info2.get("target_same_rows") or {}
        compared = diff = 0
        for rk, a in prev_vals.items():
            b = new_vals.get(rk)
            if a is None or b is None:
                continue
            compared += 1
            try:
                same = _same(b, float(a))
            except (TypeError, ValueError):
                same = False
            if not same:
                diff += 1
        if compared and diff < int(0.9 * compared):
            problems.append("%s（未被接管）：新列与上一列相同过多（%d/%d 不同）⇒ 抽样停滞"
                            % (name, diff, compared))
    return problems


def _judge_off(plan: list[dict], insp: dict) -> list[str]:
    """OFF 判据 ⑥⑦：无计划 + 抽样列仍是公式。"""
    problems: list[str] = []
    if plan:
        problems.append("关开关时仍产出了 %d 条写入计划 ⇒ 默认关没生效" % len(plan))
    with_formula = 0
    for name, info in sorted((insp.get("sheets") or {}).items()):
        if info.get("rand_rows"):
            with_formula += 1
    if with_formula == 0:
        problems.append("关开关后**没有任何**抽样公式列 ⇒ 行为被改过（不该发生）")
    return problems


def _prod_gray_sheets() -> tuple[str, ...]:
    """**生产当前的灰度名单**（读 `core.sampling_apply`，与生产同源，不另抄一份）。"""
    from monitor_tool.core import sampling_apply
    return tuple(sampling_apply.T2_SAMPLING_SHEETS)


def _judge_gray(plan: list[dict], insp: dict, gray_sheets: tuple[str, ...]) -> list[str]:
    """【2026-10-22 灰度态】判据：只接管名单内的表，名单外的表**未被接管**。

    ① 名单**内**的表必须被接管（有写入计划）；
    ② 名单**外**的表**不得**被接管（没有写入计划）；
    ③ 名单外的表，落盘产物的目标列**必须仍是宏写的形态**（见下）。

    ⚠⚠ **为什么"未接管"没有第三层数据级判据**（2026-10-22 实测两次踩坑后想清楚的）：
       「A 层写入」的唯一入口就是那张**写入计划**（``RunResult.sampling_plan``）⇒
       **"没有计划" 就是 "没接管" 的权威事实源**，不需要再从产物反推。
       而产物层**反推不了**：宏 `_mfPrefillFromPreviousDate` 给新日期列写的是
       **"随机列值"**，而随机列的公式是**相对引用**（如 ``OFFSET(F2,0,-2)``）
       ⇒ **生成列同行的值 ≠ 新列该行的值**（实测差 0.06~1.2）
       ⇒ "新列值 == 生成列值"这个等式**根本不存在**。
       ⚠ 本轮先后踩过两个**看起来对**的错判据：
         ① 「常量 vs 公式」—— 宏写的**本来就是常量** ⇒ 恒绿（判别力为零）；
         ② 「新列值 == 生成列值」—— 上面那个相对引用 ⇒ **恒红**（全是误报）。
       ⇒ 结论：**这类判据必须先确认宏的真实语义**，否则就是把"想象"钉成"事实"。

    ③ 退而求其次的**可用**数据级判据：名单外的表，其目标列**必须有值**
       （宏写了 ⇒ 本期数据在位），且**不含工具写的值**——后者无法从产物区分，
       故只保留前半句：目标列为空 ⇒ 宏没写 ⇒ 数据丢失（与灰度无关的真缺陷）。
    """
    problems: list[str] = []
    if not gray_sheets:
        return ["灰度名单为空 ⇒ 无灰度态可验（名单空 = 全量接管）"]
    by_sheet = _plan_by_sheet(plan)
    sheets = insp.get("sheets") or {}
    # 名单按**表名类别**登记（§294 扩到 7 类），而夹具未必含每一类 ⇒ 只对**交集**提要求：
    # 要求夹具里根本不存在的表产出计划 = 恒红（且掩盖真问题）。
    gray_sheets = tuple(n for n in gray_sheets if n in sheets)
    if not gray_sheets:
        return ["夹具里没有灰度名单中的任何表 ⇒ 本夹具无从验灰度"]
    # ① 名单内必须被接管
    for name in gray_sheets:
        if name not in by_sheet:
            problems.append("灰度名单内的表 %s **没有**接管计划 ⇒ 灰度没生效" % name)
    # ② 名单外不得被接管
    for name in sorted(by_sheet):
        if name not in gray_sheets:
            problems.append("灰度名单外的表 %s **仍产出了计划** ⇒ 灰度没限流" % name)
    # ③ 名单外的表：目标列必须有值（宏写的数据在位）
    for name, info in sorted(sheets.items()):
        if name in gray_sheets:
            continue
        tgt = info.get("target_same_rows") or {}
        if not tgt:
            continue
        if all(v is None for v in tgt.values()):
            problems.append("%s（灰度名单外）本期新列**整列为空** ⇒ 宏没写数据"
                            "（与灰度无关，但属真缺陷）" % name)
    return problems


# --------------------------------------------------------------------------- #
# 主流程
# --------------------------------------------------------------------------- #

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="A 层接线真机验收（ON/OFF）")
    ap.add_argument("--selftest", action="store_true", help="纯 CPU 自检（不需要 WPS）")
    ap.add_argument("--std", action="store_true", help="用标准模板（默认用生产汇总表）")
    args = ap.parse_args(argv)

    if args.selftest:
        return _selftest()

    src = STD if args.std else PROD
    if not os.path.exists(src):
        log("  SKIP：真实模板不在场（data/ 是用户业务数据、不入库）—— 显式跳过，不是『通过』")
        return 2
    try:
        import win32com.client  # noqa: F401
    except Exception as exc:  # noqa: BLE001
        log("  SKIP：无 pywin32 / WPS COM（%r）—— 显式跳过，不是『通过』" % exc)
        return 2

    work = tempfile.mkdtemp(prefix="_sampling_wire_")
    # 【2026-10-23 · F4 预防层】副本用**唯一文件名**（真机红线：同名文件不能同时
    # 打开）⇒ ON/OFF/GRAY 三份副本**互不相同**，跨套件也不会撞名
    copy_on = fx.unique_path(work, "开开关_汇总表.xlsm", "sw_on")
    copy_off = fx.unique_path(work, "关开关_汇总表.xlsm", "sw_off")
    evidence: dict = {"source": src, "runs": [], "problems": []}
    problems: list[str] = evidence["problems"]
    try:
        # ---------- ON：第一轮 ----------
        shutil.copy2(src, copy_on)
        # 宏前观测量（源文件未被运行改动 ⇒ 即副本的宏前状态）
        # ⚠ 用来判定「宏本轮到底新增了几列」—— A 层**只**在恰好新增一列时才接管。
        pre_insp1 = _inspect(src, {})
        # 跨轮场景：显式指定第一期日期（见 _set_gen_date_list 的说明）
        _set_gen_date_list(copy_on, DATE_ROUND1)
        log("=== ON · 第 1 轮（宏后写本期新列）===")
        # ⚠ 显式用**全表**名单（sheets=()）：ON 侧要证明「接线在**所有**表上都对」，
        #   灰度是**另一层**限流（单独一段 ON-GRAY 验证）⇒ 两者证据强度互不覆盖。
        res1 = _run_one(copy_on, enable=True, sheets=())
        _quiesce(copy_on)
        plan1 = list(getattr(res1, "sampling_plan", []) or [])
        focus1: dict[str, list[int]] = {}
        for e in plan1:
            focus1.setdefault(str(e.get("sheet")), []).append(int(e.get("row") or 0))
        insp1 = _inspect(copy_on, focus1)
        problems.extend(_judge_on(plan1, insp1, pre_insp=pre_insp1))
        evidence["runs"].append({"case": "ON", "run": 1, "plan_n": len(plan1),
                                 "plan": plan1[:200],
                                 "sheets": sorted(_plan_by_sheet(plan1)),
                                 "inspect": insp1})
        log("  计划 %d 格 / %d 张表；判据问题 %d 条"
            % (len(plan1), len(_plan_by_sheet(plan1)), len(problems)))

        # ---------- ON：多期连跑（跨轮证据的**强度**）----------
        # 每期换一个**明确的新日期** ⇒ 宏每期恰好新增一列 ⇒ 每期都被完整检验：
        #   目标列前移 1 列 / 历史列逐格未变 / 本期值与上期**不同**（抽样不冻结）。
        # ⚠ 第 2 期单独跑一次（跨轮判据），第 3~N 期沿用同一判据链 ⇒
        #   "多期零误报"这句话从此**有真机证据**，而不是"跑一次算一次"。
        prev_insp, prev_plan = insp1, plan1
        for idx in range(2, MULTI_ROUNDS + 1):
            _set_gen_date_list(copy_on, _round_date(idx - 1))
            log("=== ON · 第 %d 轮（多期连跑：目标前移 / 历史未变 / 值不重复）===" % idx)
            res_i = _run_one(copy_on, enable=True, sheets=())
            _quiesce(copy_on)
            plan_i = list(getattr(res_i, "sampling_plan", []) or [])
            focus_i = {k: list(v) for k, v in focus1.items()}
            for e in plan_i:
                focus_i.setdefault(str(e.get("sheet")), []).append(int(e.get("row") or 0))
            insp_i = _inspect(copy_on, focus_i)
            problems.extend(_judge_run2(prev_plan, plan_i, prev_insp, insp_i))
            evidence["runs"].append({"case": "ON", "run": idx, "plan_n": len(plan_i),
                                     "plan": plan_i[:200],
                                     "sheets": sorted(_plan_by_sheet(plan_i)),
                                     "inspect": insp_i})
            log("  计划 %d 格 / %d 张表；累计问题 %d 条"
                % (len(plan_i), len(_plan_by_sheet(plan_i)), len(problems)))
            prev_insp, prev_plan = insp_i, plan_i

        # ---------- ON-GRAY：生产灰度态（名单 = 生产当前值）----------
        # 【2026-10-22 新增】A 层已按产品决策「**开 + 单表灰度**」上线 ⇒ 必须在
        # **真机**上验证「只接管名单内的表、名单外仍是公式」。
        # ⚠ 上面的 ON 多期连跑**显式用全表名单**（sheets=()）⇒ 保持原有证据强度
        #   （接线在全表上都要对）；灰度是**另一层**限流，单独用一段副本验证。
        gray_sheets = tuple(_prod_gray_sheets())
        if gray_sheets:
            copy_gray = fx.unique_path(work, "灰度_汇总表.xlsm", "sw_gray")
            shutil.copy2(src, copy_gray)
            _set_gen_date_list(copy_gray, DATE_ROUND1)
            log("=== ON-GRAY（灰度名单 %s ⇒ 只接管这些表）===" % ("、".join(gray_sheets),))
            res_g = _run_one(copy_gray, enable=True, sheets=gray_sheets)
            _quiesce(copy_gray)
            plan_g = list(getattr(res_g, "sampling_plan", []) or [])
            focus_g: dict[str, list[int]] = {}
            for e in plan_g:
                focus_g.setdefault(str(e.get("sheet")), []).append(int(e.get("row") or 0))
            insp_g = _inspect(copy_gray, focus_g)
            problems.extend(_judge_gray(plan_g, insp_g, gray_sheets))
            evidence["runs"].append({"case": "ON-GRAY", "gray_sheets": list(gray_sheets),
                                     "plan_n": len(plan_g), "plan": plan_g[:200],
                                     "sheets": sorted(_plan_by_sheet(plan_g)),
                                     "inspect": insp_g})
            log("  灰度计划 %d 格 / %d 张表；累计问题 %d 条"
                % (len(plan_g), len(_plan_by_sheet(plan_g)), len(problems)))
        else:
            log("=== ON-GRAY：生产灰度名单为空 ⇒ 本段**不判**（名单空 = 全量接管）")

        # ---------- OFF：默认关 ----------
        log("=== OFF（默认关 ⇒ 不写；抽样列仍是公式）===")
        shutil.copy2(src, copy_off)
        # 与 ON 第一轮**同样的日期** ⇒ 两轨可比（只差"A 层开关"这一个变量）
        _set_gen_date_list(copy_off, DATE_ROUND1)
        res_off = _run_one(copy_off, enable=False)
        _quiesce(copy_off)
        plan_off = list(getattr(res_off, "sampling_plan", []) or [])
        insp_off = _inspect(copy_off, {})
        problems.extend(_judge_off(plan_off, insp_off))
        evidence["runs"].append({"case": "OFF", "plan_n": len(plan_off),
                                 "inspect": insp_off})
        log("  关开关：计划 %d 条；累计问题 %d 条" % (len(plan_off), len(problems)))
    except Exception as exc:  # noqa: BLE001 - 真机异常如实判红（不是"跳过"）
        import traceback
        evidence["error"] = traceback.format_exc()
        problems.append("真机执行异常：%r" % (exc,))
        log("  FAIL 真机执行异常：%r" % (exc,))
        log(traceback.format_exc())
    finally:
        shutil.rmtree(work, ignore_errors=True)
        # 真机纪律：最终清场（同名文件不得跨用例占用）
        q = quiesce_wps(paths=None, timeout=60)
        log("最终 WPS 收尾：ok=%s remaining=%r" % (q.get("ok"), q.get("remaining")))
        try:
            os.makedirs(os.path.dirname(EVIDENCE), exist_ok=True)
            with Path(EVIDENCE).open("w", encoding="utf-8") as f:
                json.dump(evidence, f, ensure_ascii=False, indent=2, default=str)
            log("证据：%s" % EVIDENCE)
        except Exception as exc:  # noqa: BLE001 - 写证据失败不掩盖判定
            log("  ! 证据写入失败：%r" % (exc,))

    if problems:
        log("----- 结果：FAIL -----")
        for p in problems[:30]:
            log("  · %s" % p)
        return 1
    log("----- 结果：PASS（ON 写对列 + 逐格一致 + 跨轮不冻结；OFF 无写入且公式保留）-----")
    return 0


# --------------------------------------------------------------------------- #
# 纯 CPU 自检：每个判据"打坏它必红"
# --------------------------------------------------------------------------- #

def _fake_plan(name: str = "T", *, target: int = 5, source: int = 8,
               values: tuple[float, ...] = (1.5, 2.5)) -> list[dict]:
    """造一份最小计划（行 2 起）。"""
    return [{"sheet": name, "cell": "%s%d" % (_col_letter(target), 2 + i),
             "row": 2 + i, "target_col": target, "source_col": source, "value": v}
            for i, v in enumerate(values)]


def _fake_insp(name: str = "T", *, run=(3, 4, 5), values=None,
               rand_cols=(8,), last=None) -> dict:
    """造一份最小落盘观测量。

    :param last: 末日期列（缺省 = ``run[-1]``）—— 用于构造"宏前/宏后"两份观测量。
    """
    last = run[-1] if last is None else int(last)
    prev = run[-2] if len(run) >= 2 else 0
    return {"sheets": {name: {
        "date_run": list(run), "last_date_col": last, "prev_col": prev,
        "rand_cols": list(rand_cols),
        "rand_rows": {str(c): 2 for c in rand_cols},
        "values": dict(values or {}),
        "max_row": 10, "max_col": 10,
    }}}


def _scan_window_selftest() -> str:
    """扫描窗口判别力自检：日期区越过第 200 列时，`_inspect` 仍须锚定正确。

    为什么需要（2026-10-22 真机首跑）：`_inspect` 曾把扫描窗口截断在第 200 列，
    而生产汇总表的日期区有 355+ 列（3..358）、生成列在 359/360 ⇒ 本闸**看不见**它们
    ⇒ 「目标列 ≠ 末日期列」「输出列逐格不一致」「生成列 RAND 公式不见了」**四条全假红**
    ⇒ 守卫在"最该抓到缺陷"的地方反而恒红，结论完全不可信。

    这里用一份**合成工作簿**（日期区 250..252、生成列 255）把"不得截断"钉死：
    截断版本在这里必然判红（``last_date_col`` 变成 200、``rand_cols`` 空）。

    :returns: 空串 = 通过；否则为问题描述。
    """
    import openpyxl
    tmp = tempfile.mkdtemp(prefix="_swin_")
    path = os.path.join(tmp, "宽日期区.xlsx")
    try:
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "T"
        base = date(2026, 10, 1)
        for i, col in enumerate(range(250, 253)):        # 日期区 250..252
            ws.cell(row=1, column=col).value = date(base.year, base.month, base.day + i)
        ws.cell(row=3, column=255).value = "=RAND()*2"   # 生成列 255
        wb.save(path)
        wb.close()
        info = (_inspect(path, {"T": [3]}).get("sheets") or {}).get("T") or {}
        last = int(info.get("last_date_col") or 0)
        rand = [int(c) for c in (info.get("rand_cols") or [])]
        bad = []
        if last != 252:
            bad.append("last_date_col=%s（应 252 ⇒ 扫描窗口被截断在第 200 列）" % last)
        if 255 not in rand:
            bad.append("rand_cols=%r（应含 255 ⇒ 扫描窗口被截断在第 200 列）" % rand)
        return ("扫描窗口：%s" % "；".join(bad)) if bad else ""
    except Exception as exc:  # noqa: BLE001 - 自检自身异常也要如实留痕
        return "扫描窗口自检自身异常：%r" % (exc,)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _selftest() -> int:
    """纯 CPU 自检：三条判据各做"好数据判绿 / 坏数据判红"的对照。"""
    problems: list[str] = []

    def _expect(label: str, got: list[str], want_red: bool) -> None:
        if want_red and not got:
            problems.append("%s：坏数据未被判红（判据恒绿）" % label)
        if not want_red and got:
            problems.append("%s：好数据被判红（%s）" % (label, got))

    plan = _fake_plan(values=(1.5, 2.5))
    good = _fake_insp(values={"E2": 1.5, "E3": 2.5})
    _expect("ON-好", _judge_on(plan, good), want_red=False)
    _expect("ON-逐格不符",
            _judge_on(plan, _fake_insp(values={"E2": 1.5, "E3": 9.9})), want_red=True)
    _expect("ON-写错列（目标列≠末列）",
            _judge_on(_fake_plan(target=4), good), want_red=True)
    _expect("ON-生成列公式丢失",
            _judge_on(plan, _fake_insp(values={"E2": 1.5, "E3": 2.5}, rand_cols=())),
            want_red=True)
    _expect("ON-无计划", _judge_on([], good), want_red=True)

    # ---- 接管前提（2026-10-22 真机首跑踩到的假红）----
    # 契约：只有「宏恰好新增一列」才接管；宏没新增 ⇒ **不接管才是对的**。
    pre5 = _fake_insp(run=(3, 4, 5), last=5)            # 宏前末日期列 5
    same5 = _fake_insp(run=(3, 4, 5), last=5)           # 宏后仍是 5（没新增）
    next6 = _fake_insp(run=(3, 4, 5, 6), last=6,
                       values={"F2": 1.5, "F3": 2.5})   # 宏后 6（新增一列）
    _expect("接管前提-宏未新增列且不接管（应绿）",
            _judge_on([], same5, pre_insp=pre5), want_red=False)
    _expect("接管前提-宏新增一列却不接管（应红）",
            _judge_on([], next6, pre_insp=pre5), want_red=True)
    _expect("接管前提-宏未新增列却接管（应红）",
            _judge_on(plan, same5, pre_insp=pre5), want_red=True)
    _expect("接管前提-宏新增一列且接管且写对列（应绿）",
            _judge_on(_fake_plan(target=6, source=8), next6, pre_insp=pre5),
            want_red=False)

    # 跨轮：good2 = 目标前移 1 列（6），历史列 E 不变，新列 F 与 E 不同
    plan2 = _fake_plan(target=6, values=(11.5, 12.5))
    good2 = _fake_insp(run=(3, 4, 5, 6),
                       values={"E2": 1.5, "E3": 2.5, "F2": 11.5, "F3": 12.5})
    _expect("跨轮-好", _judge_run2(plan, plan2, good, good2), want_red=False)
    _expect("跨轮-历史被改",
            _judge_run2(plan, plan2, good,
                        _fake_insp(run=(3, 4, 5, 6),
                                   values={"E2": 1.5, "E3": 7.7, "F2": 11.5, "F3": 12.5})),
            want_red=True)
    _expect("跨轮-目标未前移",
            _judge_run2(plan, _fake_plan(target=5, values=(1.5, 2.5)), good, good),
            want_red=True)
    # 跨轮："抽样不冻结"只对**未被接管**的表判（被接管的表走"增量族"语义，见判据注释）
    stall_insp = {"sheets": {
        "T": {
            "date_run": [3, 4, 5, 6], "last_date_col": 6, "prev_col": 5,
            "rand_cols": [8], "rand_rows": {"8": 2},
            "values": {"E2": 1.5, "E3": 2.5, "F2": 11.5, "F3": 12.5},
            "target_same_rows": {"2": 11.5, "3": 12.5},
            "prev_same_rows": {"2": 1.5, "3": 2.5},
        },
        # 未接管（不在 by2 里）⇒ 新列与上一列**相同** ⇒ 抽样停滞（该判据的适用对象）
        "U": {
            "date_run": [3, 4, 5, 6], "last_date_col": 6, "prev_col": 5,
            "rand_cols": [8], "rand_rows": {"8": 2},
            "values": {},
            "target_same_rows": {"2": 1.5, "3": 2.5},
            "prev_same_rows": {"2": 1.5, "3": 2.5},
        },
    }}
    _expect("跨轮-抽样停滞（未被接管的表）",
            _judge_run2(plan, plan2, good, stall_insp), want_red=True)
    # 反向：未被接管的表值**不同** ⇒ 绿（判据不是恒红）
    ok_insp = json.loads(json.dumps(stall_insp))
    ok_insp["sheets"]["U"]["target_same_rows"] = {"2": 9.5, "3": 8.5}
    _expect("跨轮-未被接管的表抽样不冻结（应绿）",
            _judge_run2(plan, plan2, good, ok_insp), want_red=False)

    # OFF：无计划 + 公式在 ⇒ 绿；有计划 ⇒ 红；公式全丢 ⇒ 红
    _expect("OFF-好", _judge_off([], good), want_red=False)
    _expect("OFF-关着仍写", _judge_off(plan, good), want_red=True)
    _expect("OFF-公式丢失", _judge_off([], {"sheets": {"T": {"rand_rows": {}}}}), want_red=True)

    # ---- 灰度态（2026-10-22 新增）：只接管名单内的表，名单外未被接管 ----
    # ⚠ 合成数据只用**写入计划 + 目标列是否有值**，不用"常量 vs 公式"，
    #   也不用"新列值 vs 生成列值"：
    #   · 宏给新日期列写的**本来就是常量** ⇒ "常量 vs 公式"恒绿（判别力为零）；
    #   · 随机列公式是**相对引用** ⇒ 生成列同行的值 ≠ 新列该行的值 ⇒ 那个等式不存在。
    #   ⇒ "未接管"的权威事实源是**写入计划**（A 层写入的唯一入口）。
    GRAY = ("垂直位移",)
    g_plan = _fake_plan("垂直位移", target=5, values=(1.5, 2.5))
    g_insp = {"sheets": {
        # 已接管 ⇒ 目标列有值（工具写的）
        "垂直位移": {
            "date_run": [3, 4, 5], "last_date_col": 5, "prev_col": 4,
            "rand_cols": [8], "rand_rows": {"8": 2},
            "values": {"E2": 1.5, "E3": 2.5},
            "target_same_rows": {"2": 1.5, "3": 2.5},
        },
        # 未接管 ⇒ 目标列有值（宏写的）
        "水平位移": {
            "date_run": [3, 4, 5], "last_date_col": 5, "prev_col": 4,
            "rand_cols": [8], "rand_rows": {"8": 2},
            "values": {},
            "target_same_rows": {"2": 7.0, "3": 8.0},
        },
    }}
    _expect("灰度-好（只接管名单内的表）",
            _judge_gray(g_plan, g_insp, GRAY), want_red=False)
    # 名单外的表**也有计划** ⇒ 灰度没限流
    _expect("灰度-名单外的表也有计划（限流失效）",
            _judge_gray((g_plan + _fake_plan("水平位移", target=5,
                                                             values=(1.5, 2.5))),
                        g_insp, GRAY), want_red=True)
    # 名单内的表没接管
    _expect("灰度-名单内的表没接管",
            _judge_gray([], g_insp, GRAY), want_red=True)
    # 名单外的表目标列整列为空 ⇒ 宏没写数据（与灰度无关的真缺陷）
    empty_insp = json.loads(json.dumps(g_insp))
    empty_insp["sheets"]["水平位移"]["target_same_rows"] = {"2": None, "3": None}
    _expect("灰度-名单外的表目标列整列为空",
            _judge_gray(g_plan, empty_insp, GRAY), want_red=True)
    # 名单为空 ⇒ 无灰度态可验（必须判红，不当"通过"）
    _expect("灰度-名单为空", _judge_gray(g_plan, g_insp, ()), want_red=True)

    # 扫描窗口（2026-10-22 真机首跑踩到的假红 ⇒ 钉死"不得截断"）
    win = _scan_window_selftest()
    if win:
        problems.append(win)

    for p in problems:
        log("  FAIL %s" % p)
    if problems:
        log("----- 结果：FAIL -----")
        return 1
    log("  判别力自检：ON/跨轮/OFF 三组判据的好/坏对照均符合预期 ✓")
    log("  判别力自检：扫描窗口（日期区越过第 200 列仍须锚定正确）✓")
    log("----- 结果：PASS -----")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
