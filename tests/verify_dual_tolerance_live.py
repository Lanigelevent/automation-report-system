"""E2E 闸门：双限差维度在**真实运行链路**上各自生效。

用户口径（2026-10-17）：
  · 地表垂直位移 / 墙顶垂直位移 / 立柱垂直位移 / 坑外水位 /
    墙顶水平位移 / 立柱水平位移 / 墙身测斜 —— **两个维度**：
      本次变化量 = 本次 − 上次；累计变化量 = 本次 − 初始
  · 支撑轴力 / 水压力 / 地墙应力 —— **只有本次变化量限差**

本闸门不解析公式、不读参数，而是**跑真实的 run_core（含宏）再读产出数据**，
因为"参数写进公式"与"数据真的被约束"是两件事（本项目 2026-10-17 审计的核心教训）。

判据（用模板自带的两个语义列，不自己猜日期列）：
  列 `本次变量` = (本次高程 − 上次高程)×1000，即本变化量（mm）
  列 `累计变量` = (本次高程 − 初始高程)×1000，即累计变化量（mm）

  配置 A（本次限差=0，累计限差=很大）→ |本次变量| <= 步长，且 |累计变量| 能超出步长
  配置 B（本次限差=很大，累计限差=0）→ |累计变量| <= 步长，且 |本次变量| 能超出步长

两条必须**同时**成立：只验被夹的那一维，会把"两维被同一个参数控制"当成正确
（那正是单维度模板的表现）。

跑法：`py -3 tests/verify_dual_tolerance_live.py`（约 10 分钟，需真机 WPS）

`--t1`：以 **T1 开启**（宏期 MANUAL + 宏前预平移）跑同一套值级判据 ——
T1 启用前必须用这个模式过一遍（默认关闭，保证既有 E2E 行为不变）。
"""
from __future__ import annotations

# 控制台编码兜底（2026-10-20）：中文 Windows 控制台默认 cp936，
# 打印 "⇒/✓/✗" 这类字符会 UnicodeEncodeError ⇒ 脚本**崩在打印上**
# （而"崩"与"判红"不可分，真机套件会死在一个毫无信息量的位置）。
# 只把"无法编码"降级为替换符（**不改编码本身**，中文仍可读）。
try:
    import sys as _sys
    for _st in (_sys.stdout, _sys.stderr):
        getattr(_st, "reconfigure", lambda **_k: None)(errors="replace")
except Exception:  # noqa: BLE001 - 启动期兜底，失败不影响脚本本身
    pass

import os
import subprocess
import sys
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for _p in (_ROOT, os.path.join(_ROOT, "src"), _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import _e2e_fixture as fx  # noqa: E402
import openpyxl  # noqa: E402
from _wps_quiesce import quiesce_wps  # noqa: E402

from monitor_tool.core.run_core import RunConfig, run_core  # noqa: E402


TPL = os.path.join(_ROOT, "data", "templates", "模板.xlsm")
DAILY = os.path.join(_ROOT, "data", "日报表.xlsm")
SHEET = "地表垂直位移"
STEP = 0.5
TOL = STEP + 0.02          # 量化容差（CEILING 按步长取整）
MACRO = "一键合并执行"

#: 真实噪声区间（生产默认口径）。
NOISE_REAL = (-1.6, 0.5)
#: **退化噪声**（NoiseMin == NoiseMax）⇒ 噪声**确定** ⇒ 两次运行的落盘值**逐行可比**。
#:
#: 为什么需要它（2026-10-23 · §91 轮）：
#: 老判据「累计列是否存在 |值| > TOL 的样本」是**概率性**的 —— 累计列未被夹时其落盘值
#: = **原值**，而原值本就可能 ≤ TOL ⇒ 实测批次里 2/4 概率性判红（失败时累计 max
#: 恰好 0.500、阈值 0.52 ⇒ 差 0.02）。
#: ⇒ 而"限差是否作用在**哪一列**"这件事，只有**逐行对照**才能直接证明：
#: 同一行上，两种配置的落盘值**不同** ⇒ 该列确实被对应的限差约束过。
#: ⇒ 逐行对照的前提是**两次运行的噪声相同** ⇒ 退化噪声正好满足（且让"是否越限差"
#: 从概率事件变成**确定事件**：tolNow=0 ⇒ 噪声 0.7 必然越限差 ⇒ 必然被夹）。
DEGENERATE_NOISE = 0.7


def log(msg: str) -> None:
    print(msg, flush=True)


def wait_no_et(limit: float = 120.0) -> bool:
    """等 et.exe 全部退出。🔴 同一模板不得重复同时打开（WPS 会弹「已打开」并复用旧副本）。

    ⚠ `tasklist` 输出是 GBK：`text=True` 会 UnicodeDecodeError 并让读取线程崩掉，
    报出来的错误与真实原因完全无关（本项目 2026-10-17 踩过）。
    """
    t0 = time.time()
    while time.time() - t0 < limit:
        r = subprocess.run(["tasklist", "/FI", "IMAGENAME eq et.exe", "/FO", "CSV", "/NH"],
                           capture_output=True, encoding="gbk", errors="replace")
        if "et.exe" not in (r.stdout or "").lower():
            return True
        time.sleep(2.0)
    return False


def run_once(tag: str, cum: float, now: float,
            noise: tuple[float, float] = NOISE_REAL) -> dict:
    # 【2026-10-23 · F4 预防层】副本用**唯一文件名**（本套件会连跑多组参数
    # ⇒ 同名副本撞名 = 真机红线「同名文件不能同时打开」）
    pair = fx.make_pair(TPL, DAILY, "dual_%s" % tag)
    tpl, daily = pair.tpl, pair.daily
    rv = {SHEET: {"NoiseMin": noise[0], "NoiseMax": noise[1],
                  "MaxDeviation": cum, "MaxDeviationNow": now,
                  "CorrectionStep": STEP}}
    err = None
    try:
        run_core(RunConfig(
            template_path=tpl, macro=MACRO,
            config_values={}, sheet_values={}, config_label_map={},
            daily_path=daily, export_pdf=False, pdf_append_date=False,
            rounds=1, sleep_scale=0.5, random_values=rv, random_notes=[]))
    except Exception as exc:  # noqa: BLE001 - 失败要如实上报，不吞
        err = "%s: %s" % (type(exc).__name__, exc)
    # 【2026-10-20】**必须先完全关闭 WPS，再等它退出**：生产侧故意不关汇总表
    # （用户要在 WPS 里看结果）⇒ 上一用例的实例会跨用例存活 ⇒ 下一用例打开
    # **同名**（模板.xlsm）文件即触发 WPS 同名冲突 ⇒ 挂到超时。
    # 只"等"不"关"是等不到的：et.exe 因工作簿仍开着根本不会退。
    _q = quiesce_wps(paths=[tpl, daily])
    exited = wait_no_et()
    if not _q.get("ok"):
        log("[WARN] [%s] 结束后仍有 WPS 进程残留：%s" % (tag, _q.get("remaining")))

    wb = openpyxl.load_workbook(tpl, data_only=True)
    try:
        ws = wb[SHEET]
        col_now = col_cum = None
        for c in range(1, ws.max_column + 1):
            h = ws.cell(row=1, column=c).value
            if h == "本次变量":
                col_now = c
            elif h == "累计变量":
                col_cum = c
        nows, cums = [], []
        if col_now and col_cum:
            # ⚠【2026-10-23 · §91 轮】读**全量**数据行（此前截断到 20 行 ⇒ 只用
            # 前 19 行做统计 ⇒ 样本太少、max 偏小 ⇒ 判据更易擦边红）。
            for r in range(2, ws.max_row + 1):
                a = ws.cell(row=r, column=col_now).value
                b = ws.cell(row=r, column=col_cum).value
                if isinstance(a, (int, float)):
                    nows.append(float(a))
                if isinstance(b, (int, float)):
                    cums.append(float(b))
        return {"err": err, "nows": nows, "cums": cums, "exited": exited,
                "work": pair.work, "tpl": tpl}
    finally:
        wb.close()


def check_structure(tpl: str) -> list[str]:
    """**结构层**判定：目标表的**两个限差维度是否各自被接上**。

    为什么必须补这一层（2026-10-23 · §92 轮）：
    内容级判据（落盘值形态）**无法**证明"两个限差各作用在各自的列上"——
    `core/limit_judge.py` §三已证「落盘值落在容差带内」**无法区分**"被夹"与"没被夹"
    ⇒ ⇒ 那条覆盖必须**下沉到结构层**：模板公式里
    ``MaxDeviationNow``（本次变化量限差）与 ``MaxDeviation``（累计变化量限差）
    **各自从最终表达式可达** ⇒ ⇒ 两个限差**确实分别**接在各自的量上
    （既没死、也没串味）。

    判据用**公开 API** `core/random_inject.template_dimensions`（不碰 src/）。
    ⚠ inline 类表（地墙应力/支撑轴力/水压力）**按设计**只有"本次"一个维度
    ⇒ 本套件只对 **LET 类**目标表断言双维度。
    """
    bad: list[str] = []
    try:
        import openpyxl
        from monitor_tool.core.random_inject import template_dimensions
    except Exception as exc:  # noqa: BLE001 - 环境缺失要如实报，不得静默放行
        return ["结构层判定不可用（%s: %s）" % (type(exc).__name__, exc)]
    try:
        wb = openpyxl.load_workbook(tpl, data_only=False)
    except Exception as exc:  # noqa: BLE001
        return ["打开副本失败（%s: %s）" % (type(exc).__name__, exc)]
    try:
        dims = template_dimensions(wb)
    except Exception as exc:  # noqa: BLE001
        return ["template_dimensions 失败（%s: %s）" % (type(exc).__name__, exc)]
    finally:
        try:
            wb.close()
        except Exception:  # noqa: BLE001
            pass
    d = dims.get(SHEET)
    if not d:
        return ["目标表 %r 不在可参数化表清单里（%s）⇒ 结构层无法判定"
                % (SHEET, "、".join(sorted(dims)) or "空")]
    if not d.get("now"):
        bad.append("结构层：目标表 %r 的**本次变化量限差**不可达"
                   "（MaxDeviationNow 没接进最终表达式 ⇒ 死参数）" % SHEET)
    if not d.get("cum"):
        bad.append("结构层：目标表 %r 的**累计变化量限差**不可达"
                   "（MaxDeviation 没接进最终表达式 ⇒ 死参数）" % SHEET)
    return bad


def judge_limits(a_now: list[float], a_cum: list[float],
                 b_now: list[float], b_cum: list[float],
                 tol: float = TOL) -> list[str]:
    """判定「**两个限差各自作用在各自的列上**」；返回问题列表（空 = 通过）。

    纯函数（不碰 WPS、不碰磁盘）⇒ **可在主套件里做 CPU 级守卫**。

    :param a_now: 配置 A（本次限差=0、累计限差=极大）的「本次变量」落盘值
    :param a_cum: 同上，「累计变量」落盘值
    :param b_now: 配置 B（本次限差=极大、累计限差=0）的「本次变量」落盘值
    :param b_cum: 同上，「累计变量」落盘值

    **判据只有四条（全部确定性，不含概率事件）**：

    ① A 的「本次列」**全部**被夹（|值| ≤ tol）
       ⇒ tolNow=0 ⇒ 噪声必然越限差 ⇒ 必然被夹 ⇒ **本次限差确实作用在本次列**；
    ② B 的「累计列」**全部**被夹
       ⇒ tolCum=0 ⇒ 同理 ⇒ **累计限差确实作用在累计列**；
    ③ 跨配置**逐行**：「本次列」存在**不同**的行
       ⇒ **本次限差确实作用在本次列**（不是只作用在别处）；
    ④ 跨配置**逐行**：「累计列」存在**不同**的行
       ⇒ **累计限差确实作用在累计列**。

    ⚠ **为什么③④是确定事件**（而不是"存在超界样本"那种概率事件）：
    本判据只在**退化噪声**（NoiseMin == NoiseMax）下使用 ⇒ 噪声确定
    ⇒ 两次运行的落盘值**逐行相同**（真机实测 48/48）⇒ ⇒ 两配置的**差异行数
    是确定的** ⇒ "完全相同"确实意味着"限差没起作用"，不是误红。
    ⇒ 而老判据的「累计列必须存在 |值| > tol 的样本」是**概率事件**
    （失败时累计 max **恰好 0.500**、阈值 0.52 ⇒ 差 0.02 ⇒ 实测 2/4 批次判红）
    ⇒ ⇒ **本判据把那一半换成了逐行差异**，从"概率"变成"确定"。

    ⚠ **覆盖度的诚实说明**：老判据额外证明了"累计列**没有**被本次限差误伤"
    （那需要"存在一个未被夹的样本" ⇒ **信息论不可判定**，见
    `core/limit_judge.py` docstring §三）⇒ 本判据**不**声称这一条；
    ⇒ 该覆盖由**结构层**承担（`limit_judge.param_reachability` 断言两个限差
    参数**各自可达**）—— 属下一步。
    """
    bad: list[str] = []
    n_min = min(len(a_now), len(a_cum), len(b_now), len(b_cum))
    if n_min < 3:
        return ["数值不足（本次A %d / 累计A %d / 本次B %d / 累计B %d，至少要 3 行）"
                % (len(a_now), len(a_cum), len(b_now), len(b_cum))]
    a_now, a_cum = a_now[:n_min], a_cum[:n_min]
    b_now, b_cum = b_now[:n_min], b_cum[:n_min]

    over_a = [x for x in a_now if abs(x) > tol]
    if over_a:
        bad.append("配置A（本次限差=0）的「本次列」有 %d/%d 行未被夹"
                   "（|值|>%.2f，例 %+.3f）⇒ 本次限差没作用在本次列"
                   % (len(over_a), n_min, tol, over_a[0]))
    over_b = [x for x in b_cum if abs(x) > tol]
    if over_b:
        bad.append("配置B（累计限差=0）的「累计列」有 %d/%d 行未被夹"
                   "（|值|>%.2f，例 %+.3f）⇒ 累计限差没作用在累计列"
                   % (len(over_b), n_min, tol, over_b[0]))

    # ③④ 跨配置**逐行差异** ⇒ "该限差确实作用在**该列**上"的直接证据。
    # ⚠ 之所以**确定**（不概率）：本判据只在**退化噪声**下使用 ——
    #   噪声确定 ⇒ 两次运行的落盘值**逐行相同**（真机实测 48/48）⇒
    #   ⇒ 两配置的差异行数是**确定的** ⇒ "完全相同"确实意味着"限差没起作用"。
    now_diff = [i for i in range(n_min) if abs(a_now[i] - b_now[i]) > 1e-9]
    if not now_diff:
        bad.append("跨配置逐行：「本次列」在两种配置下**完全相同**"
                   "⇒ 本次限差（0 vs 极大）没有改变该列 ⇒ 本次限差没作用在本次列")
    cum_diff = [i for i in range(n_min) if abs(a_cum[i] - b_cum[i]) > 1e-9]
    if not cum_diff:
        bad.append("跨配置逐行：「累计列」在两种配置下**完全相同**"
                   "⇒ 累计限差（极大 vs 0）没有改变该列 ⇒ 累计限差没作用在累计列")
    return bad


def observe_limits(a_now: list[float], a_cum: list[float],
                   b_now: list[float], b_cum: list[float]) -> dict:
    """**观察**（不作判据）：跨配置的逐行差异与各列 max，供排障时看。

    ⚠ 为什么"两配置该列完全相同"**不能**当判据：原值本就落在容差带内时，
    两种配置的该列会**完全相同** ⇒ 拿它判红会**误红**（守卫 ⑦ 实测踩到）。
    """
    n = min(len(a_now), len(a_cum), len(b_now), len(b_cum))
    a_now, a_cum = a_now[:n], a_cum[:n]
    b_now, b_cum = b_now[:n], b_cum[:n]
    now_diff = [i for i in range(n) if abs(a_now[i] - b_now[i]) > 1e-9]
    cum_diff = [i for i in range(n) if abs(a_cum[i] - b_cum[i]) > 1e-9]
    return {"rows": n,
            "now_diff_rows": len(now_diff),
            "cum_diff_rows": len(cum_diff),
            "a_now_max": max((abs(x) for x in a_now), default=0.0),
            "a_cum_max": max((abs(x) for x in a_cum), default=0.0),
            "b_now_max": max((abs(x) for x in b_now), default=0.0),
            "b_cum_max": max((abs(x) for x in b_cum), default=0.0)}


def _one(tag: str, cum: float, now: float,
         noise: tuple[float, float]) -> dict:
    """跑一次并做**前置健康检查**（报错 / WPS 未退出 / 数值不足）。"""
    res = run_once(tag, cum, now, noise)
    if res["err"]:
        log("FAIL  [%s] run_core 报错：%s" % (tag, res["err"]))
        return res
    if not res["exited"]:
        log("FAIL  [%s] et.exe 未退出（残留实例会让后续用例复用旧副本）" % tag)
    nows, cums = res["nows"], res["cums"]
    if len(nows) < 3 or len(cums) < 3:
        log("FAIL  [%s] 数值不足（本次 %d / 累计 %d）" % (tag, len(nows), len(cums)))
    return res


def _dump(tag: str, res: dict) -> None:
    """打印样本（只打印前 6 个，完整数据留给判据）。"""
    nows, cums = res.get("nows") or [], res.get("cums") or []
    if not nows and not cums:
        return
    log("      [%s] 本次样本 %s" % (tag, ", ".join("%+.2f" % x for x in nows[:6])))
    log("      [%s] 累计样本 %s" % (tag, ", ".join("%+.2f" % x for x in cums[:6])))
    if nows and cums:
        log("      [%s] |本次|max=%.3f  |累计|max=%.3f"
            % (tag, max(abs(x) for x in nows), max(abs(x) for x in cums)))


def main() -> int:
    if not (os.path.isfile(TPL) and os.path.isfile(DAILY)):
        log("SKIP 模板或日报表不在场（data/ 不入仓）")
        return 2
    if "--t1" in sys.argv[1:]:
        # T1 启用前的值级复核入口：只显式开启，缺省行为与改前逐字一致。
        import monitor_tool.core.run_core as _rc
        _rc.T1_MACRO_MANUAL_ENABLED = True
        log("[T1] 以 T1 开启运行（宏期 MANUAL + 宏前预平移）")
    ok = True

    # ------------------------------------------------------------------ #
    # 段 0 · **结构层**（确定性）：两个限差参数**各自可达**
    #
    # 内容级判据（落盘值形态）**无法**证明"两限差各作用各列"（信息论不可判定）
    # ⇒ 这一层补上那条覆盖：模板公式里 MaxDeviationNow / MaxDeviation
    # **各自从最终表达式可达** ⇒ 既没死、也没串味。
    # ⇒ 判据基于**注入参数后的副本**（参数是注入时写进公式的）。
    # ------------------------------------------------------------------ #
    log("==== 段 0 · 结构层（两个限差参数各自可达）====")
    probe = _one("S0_struct", 1000.0, 0.0, (DEGENERATE_NOISE, DEGENERATE_NOISE))
    bad0 = check_structure(probe.get("tpl") or "")
    for msg in bad0:
        log("FAIL  段0  %s" % msg)
    if not bad0:
        log("PASS 段0  目标表 %r 的**本次/累计**两个限差维度**各自可达**"
            "（结构层 ⇒ 两限差没死、没串味）" % SHEET)
    ok = (not bad0) and ok

    # ------------------------------------------------------------------ #
    # 段 1 · **确定性对照**（退化噪声 ⇒ 两次运行逐行可比）
    #
    # 这是本轮（§91）把判据从"概率性"升级成"确定性"的关键：
    #   ① A（本次限差=0、累计限差=极大）⇒ 「本次列」**全部**被夹
    #   ② B（本次限差=极大、累计限差=0）⇒ 「累计列」**全部**被夹
    #   ③④ 逐行对照 ⇒ 两个限差**各作用在各自的列上**（直接证据，不再靠"有没有
    #      某个样本超界"这种概率性观测量）
    # ------------------------------------------------------------------ #
    log("==== 段 1 · 确定性对照（退化噪声=%.2f，两配置逐行可比）====" % DEGENERATE_NOISE)
    a1 = _one("A1_det", 1000.0, 0.0, (DEGENERATE_NOISE, DEGENERATE_NOISE))
    b1 = _one("B1_det", 0.0, 1000.0, (DEGENERATE_NOISE, DEGENERATE_NOISE))
    _dump("A1_det", a1)
    _dump("B1_det", b1)
    bad1 = judge_limits(a1.get("nows") or [], a1.get("cums") or [],
                        b1.get("nows") or [], b1.get("cums") or [])
    for msg in bad1:
        log("FAIL  段1  %s" % msg)
    if not bad1:
        obs = observe_limits(a1.get("nows") or [], a1.get("cums") or [],
                             b1.get("nows") or [], b1.get("cums") or [])
        log("      段1 逐行差异：本次 %d/%d 行、累计 %d/%d 行；"
            "max A(本次 %.3f / 累计 %.3f) B(本次 %.3f / 累计 %.3f)"
            % (obs["now_diff_rows"], obs["rows"], obs["cum_diff_rows"], obs["rows"],
               obs["a_now_max"], obs["a_cum_max"],
               obs["b_now_max"], obs["b_cum_max"]))
        log("PASS 段1  两个限差**各作用在各自的列上**"
            "（全称「被夹」断言 + 跨配置逐行差异，确定性）")
    ok = (not bad1) and ok

    # ------------------------------------------------------------------ #
    # 段 2 · **真实噪声**（保留"真实抽样分布"下的覆盖度）
    #
    # ⚠ 这里**只断言两个「被夹」维度**（确定事件）；"未被夹"那半**不**在此断言
    # —— 那正是老判据概率性判红的来源（失败时累计 max 恰好 0.500、阈值 0.52）。
    # ⇒ "未被夹"的证据由段 1 的③④承担（逐行、直接、确定）。
    # ------------------------------------------------------------------ #
    log("==== 段 2 · 真实噪声（噪声区间 %s）====" % (NOISE_REAL,))
    a2 = _one("A2_real", 1000.0, 0.0, NOISE_REAL)
    b2 = _one("B2_real", 0.0, 1000.0, NOISE_REAL)
    _dump("A2_real", a2)
    _dump("B2_real", b2)
    bad2: list[str] = []
    for label, res, col in (("A2_real（本次限差=0）的「本次列」", a2, "nows"),
                            ("B2_real（累计限差=0）的「累计列」", b2, "cums")):
        vals = res.get(col) or []
        over = [x for x in vals if abs(x) > TOL]
        if over:
            bad2.append("%s 有 %d/%d 行未被夹（|值|>%.2f，例 %+.3f）"
                        % (label, len(over), len(vals), TOL, over[0]))
        else:
            log("      PASS 段2  %s 全部被夹（%d 行）" % (label, len(vals)))
    for msg in bad2:
        log("FAIL  段2  %s" % msg)
    ok = (not bad2) and ok

    log("")
    log("==> 总判定: %s" % ("PASS 双维度在真实链路上各自生效（确定性判据）"
                            if ok else "FAIL"))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
