# -*- coding: utf-8 -*-
"""真机双轨等价闸（T2 阶段 0 的**可执行部分**）：**A 层关 / A 层开**两跑比对。

为什么需要它
------------
``docs/TODO.md`` 的 T2-0 一行写着「⚠ **真机两跑比对尚未做**」。本套件把那一行
**落到 A 层这一段**上（T2 阶段 1 只做了 A 层 ⇒ 全产品级的 Python 轨尚不存在，
那一半仍待 T2 阶段 2）。

**两条轨**（同一夹具、同一参数、唯一命名的两份副本）：

  · **A 关**：``sampling_apply.T2_SAMPLING_ENABLED = False``
    ⇒ 抽样由 WPS 的 ``RAND()`` 求值（现行生产行为）；
  · **B 开**：``= True``（灰度名单内的表由 **Python 自算**并写值）
    ⇒ 抽样由本仓的求值器 + 确定性种子产出。

**五条判据**（任一不满足 ⇒ 判红）：

  ① **结构等价**（与 RAND 无关）：两轨的**日期表头逐项相同** + **历史日期未被改动**
     + **每张表都追加了新日期** ⇒ 复用 ``verify_t1_dual_track`` 的同款判据
     （**同一份实现**，不另写一份口径）；
  ② **A1 不变量**（B 轨）：运行后「上次」列 == 运行前「本次」列
     ⇒ **Python 写值不许动历史**（写错列/越界写都会在这里现形）；
  ③ **落盘值 == 计划值**（B 轨）：抽样列每一格 == ``RunResult.sampling_plan``
     里登记的计划值 ⇒ **E1-b 的事实基础**（"工具知道本次抽样"）——
     ⚠ 计划为空 ⇒ 判「判据失效」而不是「通过」（空计划证明不了任何事）；
  ④ **抽样分布等价**（跨轨）：两轨抽样列的**统计画像**必须等价
     （均值容差 3 个标准误 / 标准差相对容差 2 倍 / 极值相对容差 25%，
     **分母 = 合并跨度** ⇒ 与数值位置无关；且 **n < 8 时跳过极值判据并明说**）
     ⇒ **复用** ``core/dual_track.py`` 的 ``stat_equivalent``（**单源**，
     本套件只做薄包装）—— **不另写一份口径**（那是本仓明令禁止的"两处各写一份"）。
  ⑤ **判据自身的稳定性**（§112 轮 A6 · §111 教训制度化）：**同一份输入再跑一次**
     A 轨 ⇒ 拿到**另一次真实抽样** ⇒ 判据若给出**相反结论** ⇒ **判据不可信**
     （那种闸门等于没闸门）⇒ **判红**（这是**判据**的缺陷，不是产品的缺陷）。
     ⚠ 刻意**不用**「对抽样值做自助重抽样」⇒ 实测会**误报**（健康样本也翻）⇒
     那是引入一个新的假红源；用**真实抽样**才与真实故障形态同构。

⚠ **为什么 ④ 只能统计比、不能逐格比**（T2 的关键设计约束，跨轨 oracle 的先天限制）：
``RAND()`` **不可复现** ⇒ 两轨的抽样格**必然不同** ⇒ 逐格比必假红。
⇒ 逐格正确性只能靠「**同一轨自比**」（判据 ③ 拿计划值当基准），
跨轨只能守住「**分布一致**」（判据 ④）。本套件两条都在，缺一不可。

跑法（需真机 WPS，机器须空闲；约 2~4 分钟）::

    web/backend/.venv/Scripts/python.exe tests/verify_sampling_dual_track.py
    web/backend/.venv/Scripts/python.exe tests/verify_sampling_dual_track.py --std
    web/backend/.venv/Scripts/python.exe tests/verify_sampling_dual_track.py --selftest  # 纯 CPU

⚠ **默认用生产汇总表**（与 ``verify_sampling_wiring.py`` 同口径）：A 层的灰度名单是
**生产那 3 张监测表**（``core/sampling_apply.py::T2_SAMPLING_SHEETS``，§113 轮 A5 决策后）
⇒ 本套件**默认就覆盖 3 张表**（不再需要「临时扩名单」的取证开关 ⇒ 名单**只有一份**）。
⚠ 标准模板（``--std``）里也有**同名**的「垂直位移」「坑外水位」⇒ A 层会接管那两张
（形态已登记、对拍通过）⇒ 本套件对它**部分适用**。
⚠ 名单按**精确名**匹配 ⇒ 若某张表在夹具里**不存在**，计划层 **fail-closed 拒绝算**
（一格不写）⇒ 最坏结果是「那一表不接管」，**不会写坏数据**。

退出码：0 = 通过；1 = 判红；2 = 环境不具备（显式 SKIP，**不是**通过）。
"""
from __future__ import annotations

# 控制台编码兜底（2026-10-20）：中文 Windows 控制台默认 cp936，打印 "⇒/✓/✗"
# 会 UnicodeEncodeError ⇒ 脚本**崩在打印上**（与"判红"不可分）。
try:
    import sys as _sys
    for _s in (_sys.stdout, _sys.stderr):
        getattr(_s, "reconfigure", lambda **_k: None)(errors="replace")
except Exception:  # noqa: BLE001 - 启动期兜底
    pass

import argparse
import contextlib
import io
import os
import shutil
import sys
import tempfile
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for _p in (_ROOT, os.path.join(_ROOT, "src"), _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import openpyxl  # noqa: E402

from _wps_quiesce import quiesce_wps  # noqa: E402

import _e2e_fixture as fx  # noqa: E402

import monitor_tool.core.sampling_apply as _sap  # noqa: E402
from monitor_tool.core.dual_track import (  # noqa: E402  （统计口径的**单源**）
    stat_equivalent,
    stat_verdict_stability,
)
from monitor_tool.core.run_core import RunConfig, run_core  # noqa: E402

# 结构判据与 A1 不变量：**复用** T1 双轨套件的同一份实现
# （两处各写一份 ⇒ 口径漂移 ⇒ 本仓明令禁止）。
from verify_t1_dual_track import (  # noqa: E402
    _date_headers,
    _shift_invariant,
    _snapshot,
    _structural_diff,
)

MACRO = "一键合并执行"

# 主体：① **生产汇总表（默认）** —— A 层的灰度名单是生产那 **3 张监测表**
# （`core/sampling_apply.py::T2_SAMPLING_SHEETS`，§113 轮 A5 决策后）⇒ 本套件**默认就覆盖 3 张表**；
# ② 标准模板（`--std`）—— ⚠ 它的「垂直位移」「坑外位移」与生产**同名**
# ⇒ A 层会接管这两张（形态已登记、对拍通过）⇒ 本套件对它**部分适用**。
SUBJECT_STD = os.path.join(_ROOT, "data", "templates", "模板.xlsm")
SUBJECT_PROD = os.path.join(_ROOT, "data", "_uat_user", "汇总表.xlsm")

#: 浮点容差（与 ``verify_t1_dual_track._same_value`` 同口径：openpyxl 缓存值与
#: WPS 实测 Value2 有 ~1e-4 精度差，那不是行为差异）。
_ATOL = 1e-3


def log(msg: str) -> None:
    print(msg, flush=True)


# --------------------------------------------------------------------------- #
# 判据 ③：落盘值 == 计划值
# --------------------------------------------------------------------------- #
def _plan_vs_saved(tpl: str, plan_entries: list[dict]) -> tuple[int, int, list[str]]:
    """比对「计划值」与「落盘值」。返回 ``(计划格数, 差异格数, 样例)``。

    ⚠ 计划为空 ⇒ 返回 ``(0, 0, [])``，**由调用方判「判据失效」** ——
    空计划证明不了任何事（这是本仓反复踩的"空转即通过"）。
    """
    samples: list[str] = []
    if not plan_entries:
        return 0, 0, samples
    wb = openpyxl.load_workbook(tpl, data_only=True)
    try:
        diff = 0
        for e in plan_entries:
            sheet = e.get("sheet")
            coord = e.get("cell")
            want = e.get("value")
            if sheet not in wb.sheetnames or not coord:
                diff += 1
                if len(samples) < 5:
                    samples.append("%s!%s：计划项缺坐标/表名" % (sheet, coord))
                continue
            try:
                got = wb[sheet][coord].value
            except Exception as exc:  # noqa: BLE001
                diff += 1
                if len(samples) < 5:
                    samples.append("%s!%s：读不到落盘值（%r）" % (sheet, coord, exc))
                continue
            ok = False
            if isinstance(want, (int, float)) and isinstance(got, (int, float)) \
                    and not isinstance(want, bool) and not isinstance(got, bool):
                ok = abs(float(want) - float(got)) <= _ATOL
            else:
                ok = want == got
            if not ok:
                diff += 1
                if len(samples) < 5:
                    samples.append("%s!%s：计划=%r 落盘=%r" % (sheet, coord, want, got))
        return len(plan_entries), diff, samples
    finally:
        wb.close()


# --------------------------------------------------------------------------- #
# 判据 ④：抽样分布等价（跨轨）
# --------------------------------------------------------------------------- #
def _sampling_column_values(tpl: str, sheet: str, col: int) -> list[float]:
    """读某张表某一列的数值（空/非数值剔除）。"""
    out: list[float] = []
    wb = openpyxl.load_workbook(tpl, data_only=True)
    try:
        if sheet not in wb.sheetnames:
            return out
        ws = wb[sheet]
        for r in range(2, ws.max_row + 1):
            v = ws.cell(row=r, column=col).value
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                out.append(float(v))
    finally:
        wb.close()
    return out


def stat_equivalent_verbose(a: list[float], b: list[float]) -> tuple[bool, str]:
    """两列抽样值的**统计等价**判定 —— **委托给单源**（``core.dual_track.stat_equivalent``）。

    ⚠ **2026-10-25 · §111 轮：这里原本**自己抄了一份**判定逻辑**（只用同一批容差常量）
    ⇒ 两处各写一份 ⇒ 口径会漂移（已经漂移过一次：极值判据的"分母/样本量门槛"修正
    只改一处 ⇒ 闸门与对照套件会给出**不同结论**）⇒ **收口到单源**。
    ⇒ 本函数只做**薄包装**：判据本身在 ``core/dual_track.py``（唯一真源），
    这里额外补上"逐行配对差"（判红时说明**差在哪一行**）。
    ⚠ 名字**不带下划线前缀**（公开入口）：主套件的「单源一致性」守卫要调它，
    守卫判的是**两边结论必须一致**（口径漂移的探针）。
    """
    v = stat_equivalent(a, b)
    if v.ok:
        return True, v.note
    why = v.reason
    pairs = []
    for i in range(min(len(a), len(b))):
        pairs.append("%.6g/%.6g(Δ%.4g)" % (a[i], b[i], a[i] - b[i]))
    if pairs:
        why = "%s（逐行配对：%s）" % (why, " · ".join(pairs[:12]))
    return False, why


# --------------------------------------------------------------------------- #
# 跑一趟
# --------------------------------------------------------------------------- #
def _run_one(tpl: str, a_layer_on: bool) -> tuple[bool, str, list[dict]]:
    """在**副本**上跑一次 run_core（A 层开/关），返回 (成功, stdout, 抽样计划)。

    "成功"取 ``macro_ok and saved_ok`` —— **不是** ``outcome == "ok"``
    （与 ``verify_t1_dual_track`` 同口径：outcome=warn 仍是一次成功落盘的真实运行）。
    """
    buf = io.StringIO()
    ok = False
    plan: list[dict] = []
    orig = _sap.T2_SAMPLING_ENABLED
    try:
        _sap.T2_SAMPLING_ENABLED = bool(a_layer_on)
        with contextlib.redirect_stdout(buf):
            res = run_core(RunConfig(
                template_path=tpl, macro=MACRO,
                config_values={}, sheet_values={}, config_label_map={},
                daily_path=None, export_pdf=False, pdf_append_date=False,
                rounds=1, sleep_scale=0.5))
        ok = bool(getattr(res, "macro_ok", False)) and bool(getattr(res, "saved_ok", False))
        plan = list(getattr(res, "sampling_plan", None) or [])
    except Exception as exc:  # noqa: BLE001 - 失败要留痕，不能崩
        buf.write("\n! run_core 异常：%r\n" % (exc,))
    finally:
        _sap.T2_SAMPLING_ENABLED = orig   # ⚠ 必须还原（改动全局开关）
    return ok, buf.getvalue(), plan


def _check_subject(label: str, src: str) -> list[str]:
    """跑完一个主体的双轨比对，返回问题列表（空 = 通过）。

    ⚠ 灰度名单**不在本套件里另写一份**（§113 轮 A5 决策后，生产名单就是
    **3 张表**）⇒ 本套件直接用**生产默认**（``core/sampling_apply.py::T2_SAMPLING_SHEETS``）
    ⇒ **单一事实源**，不会再出现「套件里的名单与生产不一致」这种漂移。
    """
    problems: list[str] = []
    work = tempfile.mkdtemp(prefix="_sdual_")
    # 【F4 预防层】三份副本用**唯一文件名**（真机红线：同名文件不能同时打开）
    # ⚠ 第三份（A2）是为 **A6 判据稳定性自检**（§112 轮）而加的：同一份输入**再跑一次**
    #   A 轨 ⇒ 拿到**另一次真实抽样** ⇒ 才能判断「判据结论会不会随抽样翻转」。
    tpl_a = fx.copy_unique(src, work, "sdual_a")
    tpl_b = fx.copy_unique(src, work, "sdual_b")
    tpl_a2 = fx.copy_unique(src, work, "sdual_a2")
    try:
        before = _snapshot(tpl_a)
        monitor_sheets = sorted({sn for (sn, _key) in before})
        dates_before = _date_headers(tpl_a, set(monitor_sheets))

        log("\n=== 主体：%s（%s）===" % (label, os.path.basename(src)))
        plans: dict[str, list[dict]] = {}
        for tag, path, on in (("A 关 A 层（基线）", tpl_a, False),
                              ("B 开 A 层", tpl_b, True),
                              ("A 关 A 层（第二次抽样）", tpl_a2, False)):
            t0 = time.time()
            ok, out, plan = _run_one(path, on)
            plans[tag] = plan
            astate = [ln.strip() for ln in out.splitlines() if "A 层自算抽样" in ln]
            log("  %-16s rc-ok=%s  用时 %.1fs  计划格数=%d  %s"
                % (tag, ok, time.time() - t0, len(plan),
                   astate[0] if astate else "（无 A 层留痕）"))
            if not ok:
                problems.append("%s %s：run_core 未成功" % (label, tag))
                for ln in [ln.strip() for ln in out.splitlines() if ln.strip()][-6:]:
                    problems.append("    %s" % ln)

        # ① 结构判据（日期表头两轨必须相同 + 历史不被改动 + 确有追加）
        dates_a = _date_headers(tpl_a, set(monitor_sheets))
        dates_b = _date_headers(tpl_b, set(monitor_sheets))
        n0 = sum(len(v) for v in dates_before.values())
        log("    结构判据：%d 张表，日期列 %d → %d（A）/ %d（B）"
            % (len(monitor_sheets), n0, sum(len(v) for v in dates_a.values()),
               sum(len(v) for v in dates_b.values())))
        for pr in _structural_diff(dates_a, dates_b, dates_before):
            problems.append("%s：%s" % (label, pr))

        # ② A1 不变量（**只查 B 轨** —— B 轨是"Python 自己写值"的那一轨）
        total_b, checked_b, diff_b, samples_b = _shift_invariant(tpl_b, before)
        log("    A1 不变量（B 开 A 层）：配对 %d 组，比对 %d 格，差异 %d"
            % (total_b, checked_b, diff_b))
        if total_b == 0 or checked_b == 0:
            problems.append("%s：A1 判据失效（配对 %d / 比对单元 %d）⇒ 不得当作通过"
                            % (label, total_b, checked_b))
        elif diff_b:
            problems.append("%s：A1 平移不变量不成立（差异 %d 格 / 配对 %d 组）"
                            % (label, diff_b, total_b))
            for s in samples_b:
                problems.append("    %s" % s)

        # ③ 落盘值 == 计划值（B 轨）⇒ E1-b 的事实基础
        plan_b = plans.get("B 开 A 层", [])
        planned, pdiff, psamples = _plan_vs_saved(tpl_b, plan_b)
        log("    计划 vs 落盘（B 轨）：计划 %d 格，差异 %d 格" % (planned, pdiff))
        if planned == 0:
            # 说清「为什么 0 格」：灰度名单里的表名在这套夹具里**不存在** ⇒
            # 主体选错（标准模板的表名是 地表/墙顶/立柱…垂直位移），不是产品坏了。
            gray = list(_sap.T2_SAMPLING_SHEETS)
            present = set(monitor_sheets)
            hint = ""
            if gray and not (set(gray) & present):
                hint = ("（灰度名单 %s 里的表在这套夹具里**不存在**；现有表：%s ⇒ "
                        "**主体选错了**：本套件只适用于生产汇总表）"
                        % ("、".join(gray), "、".join(sorted(present))[:6]))
            problems.append("%s：判据失效 —— B 轨**没有抽样计划**（A 层未接管任何格）"
                            "⇒ 证明不了『工具知道本次抽样』%s" % (label, hint))
        elif pdiff:
            problems.append("%s：落盘值与计划值不一致（差异 %d 格 / 计划 %d 格）"
                            % (label, pdiff, planned))
            for s in psamples:
                problems.append("    %s" % s)

        # ④ 抽样分布等价（跨轨）：只比**灰度名单内**的表（其它表两轨都是 WPS 的
        #    RAND() ⇒ 逐格必不同、统计比也无意义：它们在两轨里是**同一个**分布，
        #    但样本独立 ⇒ 统计比可行、逐格不可行 —— 这里只比被接管的表，
        #    因为**那才是 A 层改变行为的表**）。
        gray = list(_sap.T2_SAMPLING_SHEETS)
        by_sheet: dict[str, dict] = {}
        for e in plan_b:
            by_sheet.setdefault(e.get("sheet"), {})[int(e.get("col") or 0)] = e
        if not by_sheet:
            log("    抽样分布等价：跳过（B 轨无抽样计划）")
        for sheet, cols in sorted(by_sheet.items()):
            for col in sorted(cols):
                va = _sampling_column_values(tpl_a, sheet, col)
                vb = _sampling_column_values(tpl_b, sheet, col)
                ok_stat, why = stat_equivalent_verbose(va, vb)
                log("    抽样分布等价：%s 第 %d 列 —— %s" % (sheet, col, why))
                if not ok_stat:
                    problems.append("%s：抽样分布不等价（%s 第 %d 列）：%s"
                                    % (label, sheet, col, why))
                # ---- ⑤ 判据**自身**的稳定性自检（§112 轮 A6 · §111 教训制度化）----
                # ⚠ 用**另一次真实抽样**（第三次运行的 A 轨）⇒ 与真实故障形态同构。
                #   判据若在两次抽样上给出**相反结论** ⇒ 判据不可信（那种闸门等于没闸门）
                #   ⇒ **判红**（这是**判据**的缺陷，不是产品的缺陷）。
                va2 = _sampling_column_values(tpl_a2, sheet, col)
                if not va2:
                    problems.append("%s：判据稳定性自检**失效**（%s 第 %d 列的第二次抽样为空）"
                                    "⇒ 不得当作通过" % (label, sheet, col))
                    continue
                stab = stat_verdict_stability(va, vb, va2)
                log("      判据稳定性自检：%s 第 %d 列 —— %s" % (sheet, col, stab.note))
                if not stab.stable:
                    problems.append(
                        "%s：抽样分布判据**在另一次抽样上结论相反**（%s 第 %d 列：%s）"
                        "⇒ 判据在该样本量下**不可信**（§111 轮那类假红）⇒ 不得判绿"
                        % (label, sheet, col, stab.note))
        if gray and not by_sheet:
            problems.append("%s：灰度名单（%s）里的表**一个格都没被接管**"
                            "⇒ A 层在这套夹具上没生效" % (label, "、".join(gray)))
        return problems
    finally:
        # 🔴 真机纪律：每个用例结束**完全关闭 WPS**（WPS 实例会跨用例存活）。
        try:
            _q = quiesce_wps(paths=[tpl_a, tpl_b, tpl_a2])
            if not _q.get("ok"):
                problems.append("%s：WPS 未完全退出（%r）⇒ 下一用例不得继续"
                                % (label, _q.get("remaining")))
        except Exception as exc:  # noqa: BLE001 - 清理失败要留痕，不能吞
            problems.append("%s：关闭 WPS 失败（%r）" % (label, exc))
        shutil.rmtree(work, ignore_errors=True)


# --------------------------------------------------------------------------- #
# 纯 CPU 判别力自检
# --------------------------------------------------------------------------- #
def _selftest() -> int:
    """纯 CPU 判别力自检：喂已知好/坏样例给本脚本的判据，必须逐条判对。

    ⚠ 为什么真机闸门也要有自检：真机跑一趟要几分钟，"判据恒绿"与"产品真好"
    在输出上**长得一样**。这里把三条判据的判别力钉死：
      · ``_plan_vs_saved``：好产物绿 / 改一格红 / 空计划 ⇒ 调用方判"判据失效"；
      · ``stat_equivalent_verbose``：同分布绿 / 均值偏移红 / 标准差差一倍红 / 极值偏红；
      · ``_structural_diff``：两轨日期不同红（复用 T1 套件的同款判据）。
    """
    problems: list[str] = []

    # ---- 判据 ③：计划 vs 落盘 ----
    with tempfile.TemporaryDirectory(prefix="_sdual_self_") as td:
        p = os.path.join(td, "plan.xlsx")
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "S"
        ws.append(["点号", "抽样"])
        ws.append([1, 1.5])
        ws.append([2, 2.5])
        wb.save(p)
        wb.close()
        entries = [{"sheet": "S", "cell": "B2", "value": 1.5},
                   {"sheet": "S", "cell": "B3", "value": 2.5}]
        n, d, _ = _plan_vs_saved(p, entries)
        if (n, d) != (2, 0):
            problems.append("判据③好产物被误判：n=%d diff=%d（应 2/0）" % (n, d))
        bad = os.path.join(td, "bad.xlsx")
        wb = openpyxl.load_workbook(p)
        wb["S"]["B2"] = 9.9
        wb.save(bad)
        wb.close()
        n, d, _ = _plan_vs_saved(bad, entries)
        if d != 1:
            problems.append("判据③「改一格」未判红：diff=%d" % d)
        n, d, _ = _plan_vs_saved(p, [])
        if (n, d) != (0, 0):
            problems.append("判据③「空计划」未落到失效态：n=%d diff=%d" % (n, d))

    # ---- 判据 ④：统计等价 ----
    a = [1.0, 1.1, 0.9, 1.05, 0.95, 1.02, 0.98, 1.01]
    b = [1.0, 1.1, 0.9, 1.05, 0.95, 1.02, 0.98, 1.01]
    ok, why = stat_equivalent_verbose(a, b)
    if not ok:
        problems.append("判据④好样本被误判：%s" % why)
    shifted = [x + 5.0 for x in a]
    ok, _ = stat_equivalent_verbose(a, shifted)
    if ok:
        problems.append("判据④「均值偏移 5σ」未判红（恒绿）")
    wide = [x * 4 for x in a]
    ok, _ = stat_equivalent_verbose(a, wide)
    if ok:
        problems.append("判据④「标准差差 4 倍」未判红（恒绿）")
    # ⚠ **样本数不同不判红**（判据守的是「分布一致」，不是「样本一样多」——
    #   两轨各自抽的样本量本就可以不同）⇒ 这里只钉「样本不足 ⇒ 不可比 ⇒ 判红」。
    ok, _ = stat_equivalent_verbose(a, [1.0])
    if ok:
        problems.append("判据④「样本不足（1 个）」未判红（不可比必须判红）")

    # ---- 判据 ④'：§111 轮对**判据自身**的两条修正（样本量门槛 + 刻度无关） ----
    # ⚠ 这两条修的是判据 ⇒ 自检必须钉住，否则"修判据"会退化成"放水"（恒绿）。
    # ① n < 8 ⇒ 极值判据**跳过**（次序统计量在小样本上无判别力），且**必须明说**。
    small_a = [0.0, 10.0, 20.0, 30.0, 40.0]
    small_b = [0.0, 10.0, 20.0, 30.0, 70.0]     # 最大值离群（跨度 70 的 43%）
    ok, why = stat_equivalent_verbose(small_a, small_b)
    if not ok:
        problems.append("判据④「n=5 样本不足应跳过极值判据」仍判红（假红）：%s" % why)
    if "跳过" not in why:
        problems.append("判据④「跳过极值判据」没在结论里明说（静默假绿）：%s" % why)
    # ② n ≥ 8 ⇒ 极值判据**必须有牙**（否则就成了恒绿闸门）。
    big_a = [0.0, 10.0, 20.0, 30.0, 40.0, 50.0, 60.0, 70.0, 80.0, 90.0]
    big_b = [0.0, 10.0, 20.0, 30.0, 40.0, 50.0, 60.0, 70.0, 80.0, 140.0]
    ok, why = stat_equivalent_verbose(big_a, big_b)
    if ok:
        problems.append("判据④「n=10 极值离群」未判红（恒绿）")
    # ③ **刻度无关**：同样形状的分布放在 0 附近与 +1000 处 ⇒ 结论必须一致。
    near_a = [-45.0, -35.0, -25.0, -15.0, -5.0, 5.0, 15.0, 25.0, 35.0, 45.0]
    near_b = [-45.0, -35.0, -25.0, -15.0, -5.0, 5.0, 15.0, 25.0, 35.0, 65.0]
    ok_near, why_near = stat_equivalent_verbose(near_a, near_b)
    ok_far, why_far = stat_equivalent_verbose([x + 1000.0 for x in near_a],
                                              [x + 1000.0 for x in near_b])
    if ok_near != ok_far:
        problems.append("判据④「刻度盲区」仍在（同样形状、不同刻度结论不同：%r vs %r；%s / %s）"
                        % (ok_near, ok_far, why_near, why_far))

    # ---- 判据 ①：结构 ----
    import datetime
    d1, d2, d3, d4 = (datetime.date(2024, 1, 1), datetime.date(2024, 1, 2),
                       datetime.date(2024, 1, 3), datetime.date(2024, 1, 4))
    base = {"D": [d1, d2]}
    if _structural_diff({"D": [d1, d2, d3]}, {"D": [d1, d2, d3]}, base):
        problems.append("判据①好产物被误判：%r"
                        % (_structural_diff({"D": [d1, d2, d3]}, {"D": [d1, d2, d3]}, base),))
    if not _structural_diff({"D": [d1, d2, d4]}, {"D": [d1, d2, d3]}, base):
        problems.append("判据①「两轨日期不同」未判红（恒绿）")

    # ---- 判据 ⑤：判据自身的稳定性（另一次真实抽样 ⇒ 结论不得翻转）----
    stab_a = [0.0, 10.0, 20.0, 30.0, 40.0, 50.0, 60.0, 70.0]
    stab_b = [0.0, 10.0, 20.0, 30.0, 40.0, 50.0, 60.0, 95.0]
    stab_b2 = [0.0, 10.0, 20.0, 30.0, 40.0, 50.0, 60.0, 65.0]
    rep = stat_verdict_stability(stab_a, stab_b, stab_b2)
    if rep.stable:
        problems.append("判据⑤「结论随抽样翻转」未被检出（恒绿）")
    rep_ok = stat_verdict_stability(stab_a, [float(i) for i in range(8)],
                                    [float(i) + 0.5 for i in range(8)])
    if not rep_ok.stable:
        problems.append("判据⑤「健康样本被误判为不稳定」（假红源）：%s" % rep_ok.note)

    if problems:
        for pr in problems:
            log("  FAIL %s" % pr)
        log("==== 自检: FAIL（判据本身不可信）====")
        return 1
    log("==== 自检: ALL PASS（计划比对 / 统计等价 / 结构判据 / 判据稳定性 的判别力成立）====")
    return 0


# --------------------------------------------------------------------------- #
# 入口
# --------------------------------------------------------------------------- #
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="真机双轨等价闸（A 层关 / A 层开两跑）")
    ap.add_argument("--std", action="store_true",
                    help="用标准模板（默认用生产汇总表 —— 灰度名单里的表只在它身上）")

    ap.add_argument("--selftest", action="store_true", help="纯 CPU 判别力自检")
    args = ap.parse_args(argv)

    if args.selftest:
        return _selftest()

    src = SUBJECT_STD if args.std else SUBJECT_PROD
    if not os.path.isfile(src):
        log("  SKIP：真实模板不在场（data/ 是用户业务数据、不入库）—— 显式跳过，不是『通过』")
        return 2

    problems: list[str] = []
    problems += _check_subject("标准模板" if args.std else "生产汇总表", src)

    log("")
    if problems:
        log("==== 总判定: FAIL ====")
        for pr in problems:
            log("  · %s" % pr)
        return 1
    log("==== 总判定: ALL PASS ====")
    log("  · 结构等价：两轨日期表头逐项相同、历史未改、确有追加")
    log("  · A1 不变量：Python 写值未动历史（上次列 == 运行前本次列）")
    log("  · 落盘值 == 计划值：工具知道本次抽样（E1-b 的事实基础）")
    log("  · 抽样分布等价：两轨抽样同分布（3σ / 2×std / 25% 极值容差〔分母=合并跨度、n<8 跳过并明说〕）")
    log("  · 判据稳定性：同一份输入的**另一次真实抽样**给出**相同结论**（判据本身可信）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
