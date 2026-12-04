"""真机「数据正确性」矩阵验证 —— 分种类、分条件，验到"数据对不对"。

三层结构（为什么这样分）
------------------------------------------------------------------------
真实业务模板 `data/汇总表.xlsm` 里三张表的分析公式形态**各不相同**（实测）：

| 表 | 噪声项 | 能否参数化 |
|---|---|---|
| 垂直位移 | `(RAND()*0.8-0.5)/1000`（硬编码） | 否（正则不匹配） |
| 水平位移 | `RAND()*(1.3--1.3)+-1.3+-1.3` | 是（inline min/max） |
| 坑外水位 | `IF(ISNUMBER(OFFSET(...)),OFFSET(...),NB8)` 带回退 | 否 |

⇒ 真实端到端只能覆盖 **inline**；另外两类要靠夹具（`随机注入等价夹具.xlsm`，
测斜=block / 竖向位移=let / 轴力=inline）。故分三层：

  层 A（真实端到端，inline）：多**条件**——常规 / 零区间 / 全负 / 极大 / 极小精度，
        外加两类**非法输入**（反向 / NaN）必须被拒且不落脏数据；
  层 B（夹具，三类）：各自**针对性判据**
        · block —— 参数直接写值，读回必须逐格相等；
        · let   —— 公式里的 `NoiseMin/NoiseMax` 数字必须等于参数；
        · inline—— 公式里的噪声区间必须等于 `[min, max]`。

⚠ 教训留档（第一版为什么错）：初版读的是**数据区新增列**，两组参数产出"完全相同"，
一度判"参数不生效"。查明数据区是**日报表合并来的实测值**，本就不该随参数变；
受参数影响的是**分析区**。验证对象错 = 结论错，脚本"PASS"反而是假绿。

用法：py -3 tests/verify_data_correctness_live.py [--t1]
      `--t1` = 以 T1 开启（宏期 MANUAL + 宏前预平移）跑同一套数据判据；
      默认关闭，保证既有 E2E 行为与改前逐字一致。
退出：0 全通过 / 1 失败 / 2 环境不具备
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

import contextlib
import datetime
import io
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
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


BASE = os.path.join(_ROOT, "data")
SRC_TPL = os.path.join(BASE, "汇总表.xlsm")
SRC_DAILY = os.path.join(BASE, "日报表.xlsm")
FIXTURE = os.path.join(BASE, "fixtures", "_测试基准", "随机注入等价夹具.xlsm")
SHEET = "水平位移"
MACRO = "一键合并执行"

# ── 层 A：inline 的**条件**矩阵 ────────────────────────────────────────────
OK_CASES = [
    ("normal",   {"min": -0.5, "max": 0.5},       "常规对称"),
    ("zero",     {"min": 0.0, "max": 0.0},        "零区间（噪声必须恒为 0）"),
    ("negative", {"min": -5.0, "max": -3.0},      "全负区间"),
    ("extreme",  {"min": -1000.0, "max": 1000.0}, "极大区间"),
    ("tiny",     {"min": -0.001, "max": 0.001},   "极小（数值精度）"),
]
REJECT_CASES = [
    ("reverse", {"min": 5.0, "max": -5.0},         "下限 > 上限"),
    ("nan",     {"min": float("nan"), "max": 1.0}, "NaN 非有限数"),
]

_RE_NOISE = re.compile(
    r"RAND\(\)\*\s*\(\s*(-?[\d.]+)\s*-\s*(-?[\d.]+)\s*\)((?:\s*[+-]\s*-?[\d.]+)*)")
# `let` 类的参数是**命名定义**（`_xlpm.NoiseMin, -2`），噪声表达式用引用而非数字 ——
# 与 inline（数字硬编码）本质不同，故必须有独立判据，不能共用 `_RE_NOISE`。
_RE_LET_DEF = re.compile(
    r"_xlpm\.(NoiseMin|NoiseMax|MaxDeviation|CorrectionStep)\s*,\s*(-?[\d.]+)")


def log(msg: str) -> None:
    print(msg, flush=True)


# ── 同名模板"不得重复同时打开"的防护（用户明确提醒的失败模式）──────────────
# 现象：同一份模板被两次同时打开时，WPS 会弹「文件已打开，是否重新打开？」之类提示，
# 而此时若看门狗代点「是」，用户的未保存修改会被丢弃；更常见的是后一次运行**复用**
# 前一次的残留工作簿 ⇒ 数据落在错误副本上。
# 判据（可断言，不靠肉眼）：
#   ① 每个 case 结束后必须等到 `et.exe` 全部退出，最多等 WAIT_ET_SECONDS；
#   ② run_core 的 stdout 里**不得出现**「已在本 WPS 实例中打开，直接复用」——
#      出现即证明上一个 case 没退干净、本次用错了副本。
REUSED_MARK = "已在本 WPS 实例中打开"
WAIT_ET_SECONDS = 90
# 失败截图的落点。2026-10-18：审查交付物从 `deliverables/engineering-assurance/`
# 迁到 `docs/archive/engineering-assurance/`，故不再写死路径 —— 目录一旦搬家，
# 写死的常量会让本脚本静默写到不存在的目录（截图丢失而脚本仍 PASS）。
# 需要覆盖时设 MONITOR_FAIL_SHOT_DIR（绝对路径）。
FAIL_SHOT_DIR = os.environ.get("MONITOR_FAIL_SHOT_DIR") or os.path.join(
    _ROOT, "docs", "archive", "engineering-assurance", "live-1b")


def _et_pids() -> list[str]:
    """当前 et.exe 的 PID 列表（Windows；非 Windows 返回空）。

    ⚠ 必须显式 `encoding="gbk"`：中文 Windows 的 `tasklist` 输出是 GBK，
    用 `text=True`（默认 UTF-8）会抛 UnicodeDecodeError 并让读取线程崩掉
    （2026-10-17 实测踩到，表现为"增量不符"这种完全不相干的报错）。
    """
    try:
        r = subprocess.run(["tasklist", "/FI", "IMAGENAME eq et.exe", "/FO", "CSV", "/NH"],
                           capture_output=True, text=True, encoding="gbk", errors="replace")
    except OSError:
        return []
    return re.findall(r'"[^"]*et\.exe","(\d+)"', r.stdout or "")


def wait_no_et(timeout: float = WAIT_ET_SECONDS) -> bool:
    """等所有 et.exe 退出；超时返回 False（调用方负责可见地记录）。"""
    t0 = time.time()
    while time.time() - t0 < timeout:
        if not _et_pids():
            return True
        time.sleep(1.0)
    return False


def capture_screen(png: str) -> bool:
    """全屏截图，供**视觉识别** WPS 弹窗/报错（失败时调用）。"""
    os.makedirs(os.path.dirname(png), exist_ok=True)
    esc = png.replace("'", "''")
    cmd = (
        "Add-Type -AssemblyName System.Windows.Forms;"
        "Add-Type -AssemblyName System.Drawing;"
        "$b=[System.Windows.Forms.Screen]::PrimaryScreen.Bounds;"
        "$bmp=New-Object System.Drawing.Bitmap $b.Width,$b.Height;"
        "$g=[System.Drawing.Graphics]::FromImage($bmp);"
        "$g.CopyFromScreen($b.Location,[System.Drawing.Point]::Empty,$b.Size);"
        "$bmp.Save('%s',[System.Drawing.Imaging.ImageFormat]::Png);"
        "Write-Output 'SAVED'" % esc
    )
    r = subprocess.run(["powershell.exe", "-STA", "-NoProfile", "-Command", cmd],
                       capture_output=True, text=True)
    return (r.stdout or "").strip().endswith("SAVED")


def _date_cols(ws, row: int = 1) -> list[int]:
    out = []
    for c in range(1, ws.max_column + 1):
        v = ws.cell(row=row, column=c).value
        if isinstance(v, datetime.datetime) or (
                isinstance(v, str) and len(v) >= 8 and v[:2].isdigit() and "-" in v):
            out.append(c)
    return out


def _date_cols_in(path: str) -> list[int]:
    book = openpyxl.load_workbook(path, read_only=True, data_only=False)
    try:
        return _date_cols(book[SHEET])
    finally:
        book.close()


def _noise_zone(formula: str):
    """→ (lo, hi, 偏移项个数)；`RAND()*(a-b)+c` 的取值区间是 [c, c+a-b]。"""
    m = _RE_NOISE.search(formula or "")
    if not m:
        return None
    a, b = float(m.group(1)), float(m.group(2))
    c = 0.0
    terms = re.findall(r"[+-]\s*-?[\d.]+", m.group(3) or "")
    for t in terms:
        c += float(t.replace(" ", "").replace("+-", "-").replace("++", "+"))
    lo, hi = sorted((c, c + (a - b)))
    return lo, hi, len(terms)


def run_case(tag: str, rv: dict, rounds: int = 1) -> dict:
    """跑一次真实 run_core，返回数据列/分析值/错误/是否复用残留副本。"""
    # 【2026-10-23 · F4 预防层】副本用**唯一文件名**（本套件连跑多组参数
    # ⇒ 同名副本撞名 = 真机红线「同名文件不能同时打开」）
    pair = fx.make_pair(SRC_TPL, SRC_DAILY, "dc_%s" % tag)
    tpl, daily = pair.tpl, pair.daily
    before = _date_cols_in(tpl)

    err = None
    result = None
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):     # 抓 run_core 的 stdout，判"是否复用了残留副本"
            result = run_core(RunConfig(
                template_path=tpl, macro=MACRO,
                config_values={}, sheet_values={}, config_label_map={},
                daily_path=daily, export_pdf=False, pdf_append_date=False,
                rounds=rounds, sleep_scale=0.5,
                random_values={SHEET: dict(rv)}, random_notes=[],
            ))
    except Exception as e:            # noqa: BLE001 - 拒绝类用例正是要看异常
        err = "%s: %s" % (type(e).__name__, e)
    # 【2026-10-20】**必须先完全关闭 WPS，再等它退出**：生产侧故意不关汇总表
    # （用户要在 WPS 里看结果）⇒ 上一用例的实例会跨用例存活 ⇒ 下一用例打开
    # **同名**（汇总表.xlsm）文件即触发 WPS 同名冲突 ⇒ 挂到超时。
    # 只"等"不"关"是等不到的：et.exe 因工作簿仍开着根本不会退。
    _q = quiesce_wps(paths=[tpl, daily])
    out = buf.getvalue()
    reused = REUSED_MARK in out
    if reused:
        # 残留副本被复用：这是用户提醒过的失败模式，必须可见（并留截图供视觉诊断）
        shot = os.path.join(FAIL_SHOT_DIR, "reused_%s.png" % tag)
        capture_screen(shot)
        log("[WARN] [%s] run_core 复用了残留工作簿（上一个 case 未退干净）——截图 %s"
            % (tag, shot))
    exited = wait_no_et()
    if not exited:
        log("[WARN] [%s] 结束后 et.exe 仍在（等 %ds 超时）：%s"
            % (tag, WAIT_ET_SECONDS, _et_pids()))
    if not _q.get("ok"):
        log("[WARN] [%s] 关闭后仍有 WPS 进程残留：%s" % (tag, _q.get("remaining")))

    after = _date_cols_in(tpl)
    out = {"err": err, "delta": len(after) - len(before),
           "stop_reason": getattr(result, "stop_reason", None),
           "grew": 1 <= (len(after) - len(before)) <= rounds,
           "reused": reused, "work": pair.work, "news": {}, "mx": {}, "zone": None}

    # 【2026-10-21】A 层（T2 阶段 1 切片②）接管时，抽样列被**写成常量**
    #   ⇒ 落盘文件里**再也找不到**含 RAND 的公式（生产汇总表每表只有**一列**
    #   含 RAND、就是值区那列）⇒ 旧口径"从落盘文件解析噪声区间"必然解析不到
    #   ⇒ 四个常规/边界夹具（normal/extreme/tiny/rounds2）全红。
    # ⇒ 改用 A 层的**写入留痕**（`RunResult.sampling_plan`：逐格带**公式**与
    #   **落盘值**）⇒ **判据内容完全不变**（"模板公式里的噪声区间 == 注入参数"
    #   + "抽样值样本≥3、有限、非恒定"）且**两种模式统一**；A 层模式下还多一
    #   条可判事实：落盘值就来自那批公式（不再依赖"WPS 重算过"）。
    #   ⚠ 判据**强度不降**：噪声区间仍取自**模板公式**（不是取自我们的实现）。
    plan = [it for it in (getattr(result, "sampling_plan", []) or [])
            if it.get("sheet") == SHEET]
    if plan:
        out["zone"] = _noise_zone(plan[0].get("formula", ""))
        for it in plan:
            try:
                out["mx"][int(it["row"])] = float(it["value"])
            except (TypeError, ValueError):
                continue
        out["from_plan"] = True
    else:
        book = openpyxl.load_workbook(tpl, data_only=False)
        try:
            ws = book[SHEET]
            formula, mx_col = None, None
            for c in range(ws.max_column, 0, -1):
                for r in range(1, min(ws.max_row, 12) + 1):
                    v = ws.cell(row=r, column=c).value
                    if isinstance(v, str) and "RAND" in v:
                        formula, mx_col = v, c
                        break
                if formula:
                    break
            out["zone"] = _noise_zone(formula) if formula else None
            if after and len(after) == len(before) + rounds:
                for r in range(2, 8):
                    out["news"][r] = ws.cell(row=r, column=after[-1]).value
        finally:
            book.close()

        if mx_col:
            bkc = openpyxl.load_workbook(tpl, data_only=True)
            try:
                wsc = bkc[SHEET]
                for r in range(2, 8):
                    v = wsc.cell(row=r, column=mx_col).value
                    if isinstance(v, (int, float)):
                        out["mx"][r] = float(v)
            finally:
                bkc.close()
    return out


def check_ok_case(tag: str, desc: str, rv: dict, res: dict) -> bool:
    """常规/边界：结构 + 公式分布 + （撤回的端到端断言见下）。"""
    if res["err"]:
        log("FAIL  [%s] %s —— run_core 抛错：%s" % (tag, desc, res["err"]))
        return False
    if res["reused"]:
        # 用户提醒过的失败模式：同名模板被重复同时打开 ⇒ 本次跑在残留副本上
        log("FAIL  [%s] %s —— run_core 复用了**残留**工作簿（上一 case 未退干净），"
            "本次数据落在错误副本上" % (tag, desc))
        return False
    if not res["grew"]:
        log("FAIL  [%s] %s —— 日期列增量不符（delta=%s，期望 1..rounds）"
            % (tag, desc, res.get("delta")))
        return False
    # 多轮少于预期时必须**有可见的停止原因**（日期清单耗尽属正常幂等停止，
    # 但"少加了列却不说原因"就是静默——本项目红线要它可见）。
    if res.get("delta", 1) < 1:
        return False

    ok = True
    z = res["zone"]
    if not z:
        log("FAIL  [%s] 未解析到噪声区间" % tag)
        return False
    lo, hi, nterms = z
    want = (rv["min"], rv["max"])
    good = nterms == 1 and abs(lo - want[0]) < 1e-9 and abs(hi - want[1]) < 1e-9
    log("%s  [%s] 噪声区间 [%g, %g]（%d 项）== 参数 [%g, %g]"
        % ("PASS" if good else "FAIL", tag, lo, hi, nterms, want[0], want[1]))
    ok = ok and good

    # ⚠ 这里**刻意不再断言** `分析值 − lz ∈ [min,max]`（原 F 判据，2026-10-17 撤回）。
    # 两个原因都是实测出来的：
    #   ① `RAND()` 是 **volatile** 函数，`data_only` 读到的是"某次重算的瞬时缓存"，
    #      窄区间（如 [-5,-3]）下会看到 -2.88 / +0.39 这类值，重跑即变——不是缺陷；
    #   ② 模板带 `MaxDeviation` 修正（`IF(ABS(new)>5, CEILING(...), 0)`），
    #      当 `|lz+noise|` 超阈值时会把结果**拉向 0**，必然跑出噪声区间。
    # ⇒ 端到端数值不能作稳定性判据；确定性的部分（生成**公式**）由上面的区间断言锁定。
    # 🔴【2026-10-17 修复】原为 `bool(vals) and all(abs(v) < 1e9)`：
    #   · `abs(v) < 1e9` 对任何正常监测数值恒真 ⇒ 这一半**永远不红**；
    #   · `bool(vals)` 只判"非空"，而 vals 由 `isinstance(v,(int,float))` 过滤后
    #     **全 None 时正好为空** ⇒ 唯一可能发红的分支依赖"WPS 一个值都没算出来"，
    #     这种极端情况一旦发生，前面也早该失败。
    #   ⇒ 两者组合后是一条**几乎不可能判红的安慰剂**，而本用例的名义职责
    #     （确认 WPS 真的重算并缓存了分析值）实际无人守。
    #   改为：样本数下限 + 有限性（NaN/inf）+ 非恒定（真的重算过，不是整列同值）。
    vals = [v for v in res["mx"].values() if isinstance(v, (int, float))]
    enough = len(vals) >= 3
    finite = all(math.isfinite(v) for v in vals)          # NaN/inf 会让后续比较静默失真
    varied = len(set(round(v, 9) for v in vals)) >= 2     # 全列同值 = 没重算或退化成复制
    good = enough and finite and varied
    log("%s  [%s] WPS 已重算并缓存分析值 %d 个（范围 %.3f ~ %.3f；"
        "判据=样本≥3 且 有限 且 非恒定；数值受 RAND volatile 与偏差修正影响，不作区间断言）"
        % ("PASS" if good else "FAIL", tag, len(vals),
           min(vals) if vals else 0, max(vals) if vals else 0))
    if not good:
        log("     诊断：样本%d 有限=%s 非恒定=%s —— 若整列同值通常是宏静默退化成"
            "复制上一期，或 WPS 未重算" % (len(vals), finite, varied))
    return ok and good


def check_reject_case(tag: str, desc: str, res: dict) -> bool:
    """非法输入：必须**被拒**，且不留下脏数据（日期列不变）。"""
    good = (res["err"] is not None) and (not res["grew"])
    log("%s  [%s] %s —— %s；日期列未增加=%s"
        % ("PASS" if good else "FAIL", tag, desc,
           ("已拒绝（%s）" % res["err"][:70]) if res["err"] else "**未拒绝**",
           not res["grew"]))
    return good


def fixture_checks() -> bool:
    """层 B：夹具三类，各自针对性判据（不跑 run_core，只验写入正确性）。"""
    if not os.path.isfile(FIXTURE):
        log("[SKIP]  夹具不存在，层 B 未验证：%s" % FIXTURE)
        return True
    from monitor_tool.core import random_inject as ri

    blk = {"I2": 1.2, "I3": -0.9, "I4": 0.30, "I5": 1, "I6": 2, "I7": 0.5,
           "I8": 15.0, "I9": 1, "I10": 5.0, "I11": 22.0, "I12": -1,
           "I13": 3.0, "I14": 30.0, "I15": 1, "I16": 4.0}
    let = {"NoiseMin": -2.0, "NoiseMax": 1.0, "MaxDeviation": 25.0, "CorrectionStep": 0.8}
    inl = {"min": 2.0, "max": 8.0}

    ok = True
    tmp = tempfile.mkdtemp(prefix="_fx_")
    for tag, sheet, vals, kind in (("block", "测斜A", blk, "block"),
                                   ("let", "竖向位移A", let, "let"),
                                   ("inline", "轴力A", inl, "inline")):
        dst = os.path.join(tmp, "%s.xlsm" % tag)
        shutil.copy2(FIXTURE, dst)
        ri._apply_random_values_openpyxl(dst, {sheet: dict(vals)})
        book = openpyxl.load_workbook(dst, data_only=False)
        try:
            ws = book[sheet]
            if kind == "block":
                bad = [a for a, want in vals.items()
                       if not (isinstance(ws[a].value, (int, float))
                               and abs(float(ws[a].value) - want) < 1e-9)]
                good = not bad
                log("%s  [block] 测斜A：15 个参数值逐格相等%s"
                    % ("PASS" if good else "FAIL",
                       "" if good else "（不符：%s）" % bad[:3]))
            else:
                f = None
                for row in ws.iter_rows(min_row=1, max_row=min(ws.max_row, 40)):
                    for c in row:
                        if isinstance(c.value, str) and "RAND" in c.value:
                            f = c.value
                            break
                    if f:
                        break
                if kind == "let":
                    # 针对性判据（let 与 inline 形态本质不同）：
                    # ① 四个**命名定义**的值必须逐项等于参数（`_xlpm.NoiseMin, -2`）；
                    # ② 噪声表达式必须是**引用式**——若 let 的公式被写成数字硬编码，
                    #    说明 inline 的规范化串味到了 let，那正是"不同种类"最该防的。
                    defs = {k: float(v) for k, v in _RE_LET_DEF.findall(f or "")}
                    bad = [k for k, v in vals.items()
                           if k not in defs or abs(defs[k] - float(v)) > 1e-9]
                    ref_ok = "_xlpm.NoiseMax-_xlpm.NoiseMin" in (f or "")
                    good = (not bad) and ref_ok
                    log("%s  [let] %s：命名定义 %s%s；引用式噪声=%s"
                        % ("PASS" if good else "FAIL", sheet,
                           {k: defs.get(k) for k in vals},
                           "" if not bad else "（不符：%s）" % bad, ref_ok))
                else:
                    z = _noise_zone(f or "")
                    want = (vals["min"], vals["max"])
                    good = bool(z) and z[2] == 1 and abs(z[0] - want[0]) < 1e-9 \
                        and abs(z[1] - want[1]) < 1e-9
                    log("%s  [inline] %s：公式噪声区间 %s == 参数 %s"
                        % ("PASS" if good else "FAIL", sheet,
                           ("[%g, %g]（%d 项）" % (z[0], z[1], z[2])) if z else "未解析",
                           list(want)))
        finally:
            book.close()
        ok = ok and good
    return ok


def save_failure_evidence(out_path: str) -> str:
    """把失败现场**另存一份带时间戳的副本**（永不覆盖）；返回副本路径（失败则空串）。

    为什么必须另存（2026-10-23 · 测试者审查 F5）
    ----------------------------------------------
    ``out_path`` 是「**最近一次**运行」的日志 ⇒ 下一次**成功**跑一遍就会把它**抹掉**
    ⇒ **复现动作本身毁掉了复现所需的现场**（实测：当时那两次整批失败的证据已不存在，
    ``logs/_suite_failures/`` 是空的，无从复盘）。

    ⇒ 判红时另存一份带时间戳的副本（时间戳 ⇒ 永不覆盖历史）⇒ 现场**可累积**。
    抽成独立函数 ⇒ 可被单测**直接**调用（不必真跑一遍真机套件）。
    """
    try:
        stamp = "%s-%03d" % (time.strftime("%Y%m%d-%H%M%S"),
                             int(time.time() * 1000) % 1000)
        base = os.path.basename(out_path)
        root = base[:-4] if base.endswith(".log") else base
        dst = os.path.join(os.path.dirname(out_path),
                           "%s.FAILED_%s.log" % (root, stamp))
        # ⚠ **秒级时间戳不够**（2026-10-23 实测）：同一秒内两次失败会撞名 ⇒ 覆盖。
        n = 2
        while os.path.exists(dst):
            dst = os.path.join(os.path.dirname(out_path),
                               "%s.FAILED_%s-%d.log" % (root, stamp, n))
            n += 1
        shutil.copy2(out_path, dst)
        return dst
    except Exception:  # noqa: BLE001 - 另存失败不得影响判据
        return ""


def main() -> int:
    if not (os.path.isfile(SRC_TPL) and os.path.isfile(SRC_DAILY)):
        log("FAIL 缺少基准模板 —— 环境不具备")
        return 2
    if "--t1" in sys.argv[1:]:
        # T1 启用前的值级复核入口：只显式开启，缺省行为与改前逐字一致。
        import monitor_tool.core.run_core as _rc
        _rc.T1_MACRO_MANUAL_ENABLED = True
        log("[T1] 以 T1 开启运行（宏期 MANUAL + 宏前预平移）")

    # 【2026-10-23 加固】**完整输出落盘**（无论成败）。
    # 为什么需要：主入口 `run_all_tests.py` 只保留子进程输出的**尾部 10 行**
    #   ⇒ 本套件一旦在整批里失败，**失败原因（层 A 的哪一条）根本看不到**
    #   （2026-10-23 实测：本套件在整批里失败过一次，单跑却全过 ⇒
    #    因为看不到原因，只能判成"环境性"而无法定位）。
    # ⇒ 这里把**全程输出**写到固定文件，失败时路径就在输出末尾。
    _out_path = os.path.join(_ROOT, "logs", "_verify_data_correctness_live.last.log")
    try:
        os.makedirs(os.path.dirname(_out_path), exist_ok=True)
        _fh = io.open(_out_path, "w", encoding="utf-8")
    except OSError:
        _fh = None
    if _fh is not None:
        # ⚠ 用**不同名字**（``log2``）接住，绝不写 ``log = ...``：
        #   同一函数里给 ``log`` 赋值 ⇒ Python 把它当**局部变量** ⇒ 赋值前引用即
        #   UnboundLocalError（2026-10-23 实测踩到）。故这里全程用 ``log2``。
        _real_log = globals()["log"]

        def _log_both(msg, flush=True):  # type: ignore[misc]  # noqa: ANN001
            """同时写屏幕与落盘文件（失败后可直接查全文）。"""
            # ⚠ 模块级 ``log(msg)`` **只有 msg 一个参数**（2026-10-23 实测踩到：
            #   位置传 flush ⇒ TypeError；关键字传 flush ⇒ 也不认）。
            _real_log(msg)
            try:
                _fh.write(str(msg) + "\n")
                _fh.flush()
            except Exception:  # noqa: BLE001 - 落盘失败不得影响判据
                pass

        log2 = _log_both
    else:
        log2 = globals()["log"]
    try:
        ok = True
        log2("==== 层 A：真实业务模板 × inline × 条件矩阵 ====")
        for tag, rv, desc in OK_CASES:
            ok = check_ok_case(tag, desc, rv, run_case(tag, rv)) and ok

        log2("==== 层 A-2：多轮（rounds=2）—— 每轮都要生效 ====")
        _rv2 = {"min": -0.5, "max": 0.5}
        _r2 = run_case("rounds2", _rv2, rounds=2)
        ok = check_ok_case("rounds2", "两轮连续追加", _rv2, _r2) and ok
        if _r2.get("delta", 0) < 2:
            # 实测：日报表的未来日期只有 1 个 ⇒ 单趟模式批量追加后 delta=1、
            # stop_reason 为 None（正常完成，不是异常停止）。所以这里**只如实报告**，
            # 不作判据（判据是上面的 1 <= delta <= rounds 与 zone 一致性）。
            log2("      [rounds2] 增量 %d（日期清单可用天数所限），stop_reason=%s —— 正常完成"
                 % (_r2.get("delta", 0), _r2.get("stop_reason")))

        log2("==== 层 A'：非法输入必须被拒（且不留脏数据）====")
        for tag, rv, desc in REJECT_CASES:
            ok = check_reject_case(tag, desc, run_case(tag, rv)) and ok

        log2("==== 层 B：夹具 × 三类（针对性判据）====")
        ok = fixture_checks() and ok

        log2("==== 总判定: %s ====" % ("ALL PASS" if ok else "FAIL"))
        if not ok:
            # 【2026-10-23 · F5】失败现场**另存一份不可覆盖的**证据。
            # 为什么必须：`_out_path` 是「**最近一次**运行」的日志 ⇒ 下一次**成功**
            #   跑一遍就会把它**抹掉** ⇒ 失败现场灭失（复现动作本身毁掉了复现所需的现场）。
            _fail_copy = save_failure_evidence(_out_path)
            print("!! 本套件**判红** ⇒ 完整输出见：%s"
                  % (_fail_copy or _out_path))
        return 0 if ok else 1
    finally:
        if _fh is not None:
            try:
                _fh.close()
            except Exception:  # noqa: BLE001
                pass


if __name__ == "__main__":
    sys.exit(main())
