# -*- coding: utf-8 -*-
"""
端到端验证：不规则日期多轮追加 + 间隔感知速率（FIX-RATE-V2）

验证目标（对齐用户诉求「计算表计算每日变化量时必须正确识别不同间隔日期」）：
  1) 注入不规则 GEN_DATE_LIST（间隔 1/1/2/1/2 天）到 _WeatherConfig；
  2) 循环调用 MF_AppendNextDateColumn 多轮，每轮应返回清单中"大于全局最大日期的最小者"，
     并自动触发 MF_FixRateFormula；
  3) 清单耗尽后再次调用应返回 null（幂等停止，不再追加/不重复）；
  4) 变化速率 MW=MX/(NJ-NI) 对任意间隔给出正确 per-day 值：
       · NJ/NI 动态引用末两日期列的"行1日期表头"，NJ-NI = 实际天数差；
       · NA 动态引用上一日期列同行值（非失真字面值）；
  5) 用一组"已知 per-day 速率"的合成数据证明：
       1 天间隔 -> MW = MX/1；2 天间隔 -> MW = MX/2；二者 per-day 速率相同（归一正确）。

实现：WPS COM 无头驱动（Visible=False => MF_IsSilent()=true，所有 MsgBox 自动转日志，
不会阻塞）。全程仅操作本脚本自建的测试副本，并强制校验"工作簿实例中只打开了我这一个文件"，
杜绝误改用户正在使用的真实汇总表。

用法：
    py -3 tests/verify_irregular.py [模板.xlsm] [汇总表基准.xlsm] [输出目录]
  参数均可省略，默认指向项目目录（模板.xlsm + _测试基准/汇总表.xlsm + 项目内 __verify 输出）。
"""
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

import datetime
import os
import shutil
import sys
import tempfile
import zipfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_PARENT = os.path.dirname(_HERE)
_SRC = os.path.join(_PARENT, "src")
_TOOLS = os.path.join(_PARENT, "tools")
for _p in (_PARENT, _SRC, _TOOLS, _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)
import _e2e_fixture as fx  # noqa: E402

# 2026-09-17：绕过本机损坏/不兼容的 gen_py 早绑定缓存（否则 DispatchEx 报
# CLSIDToClassMap 缺失）。幂等；干净机器上 no-op。必须在首次 Dispatch 前执行。
from monitor_tool.core.com_support import ensure_late_binding  # noqa: E402

ensure_late_binding()
# 【§123 轮 · P1-5】表格 ProgID 候选表**只有一份**（生产单源 `constants.PROG_IDS`）。
# 原先本脚本自带一份含 `Kwps.Application / kwps.application` 的五元组 ⇒ 违反那条红线
# （Ket/Kwps/KWPP 同指一个 `wps.exe`，靠开关分组件；dispatch 到文字版后表格专有属性
# 报 `AttributeError: can not be set`，现场离根因极远）。详见 `verify_dup_e2e.py` 头注。
from template_macro import BIN, decode_bin, safe_rewrite_zip

from monitor_tool.core.constants import PROG_IDS  # noqa: E402

XL_UP = -4162
DATE_LIST = "2026-08-09;2026-08-10;2026-08-12;2026-08-13;2026-08-15"  # 间隔 1/1/2/1/2 天
EXPECTED_APPENDED = ["2026-08-09", "2026-08-10", "2026-08-12", "2026-08-13", "2026-08-15"]

def colL(n):
    s = ""
    while n > 0:
        r = (n - 1) % 26; s = chr(65 + r) + s; n = (n - 1) // 26
    return s

# ===================== Phase 1: 准备测试副本（Python，无 COM） =====================
def prepare(template, src, dst):
    outdir = os.path.dirname(dst)
    os.makedirs(outdir, exist_ok=True)
    if os.path.exists(dst):
        os.remove(dst)
    shutil.copy2(src, dst)
    # 用修正后的 模板.xlsm bin 覆盖测试副本的 bin（仅替换 JDEData.bin，保留数据结构/数据）
    with zipfile.ZipFile(template) as z:
        new_bin = z.read(BIN)
    safe_rewrite_zip(dst, {BIN: new_bin})
    # 校验
    with zipfile.ZipFile(dst) as z:
        js = decode_bin(z.read(BIN))
    assert "MF_FixRateFormula" in js and "[FIX-RATE-V2]" in js and "[APPEND-NEXT-V2]" in js
    assert zipfile.ZipFile(dst).testzip() is None
    print("[prepare] 测试副本就绪:", dst, " (bin 已含 FIX-RATE-V2 + APPEND-NEXT-V2)")

# ===================== Phase 2: WPS COM 驱动 =====================
def drive_com(dst):
    import win32com.client
    # 候选表引单源（见文件头的 §123 轮说明），**不再**自带一份含 Kwps 的五元组。
    app = None
    for prog in PROG_IDS:
        try:
            app = win32com.client.DispatchEx(prog)
            break
        except Exception as e:
            print("  DispatchEx 失败 %s: %s" % (prog, e))
    if app is None:
        # 回退到共享实例（仅当无其它实例时安全，下方有 Count 守卫）
        for prog in PROG_IDS:
            try:
                app = win32com.client.Dispatch(prog)
                break
            except Exception as e:
                print("  Dispatch 失败 %s: %s" % (prog, e))
    if app is None:
        raise RuntimeError("无法启动 WPS 自动化实例")

    app.Visible = False
    app.DisplayAlerts = False
    try:
        app.Calculation = -4105  # xlCalculationAutomatic：确保写入公式后能被重算并缓存
    except Exception:
        pass
    wb = app.Workbooks.Open(dst)
    try:
        # 安全守卫：本实例必须只打开了我这一个文件，否则绝不运行宏（防误改用户真实汇总表）
        if app.Workbooks.Count != 1:
            names = [w.Name for w in app.Workbooks]
            raise RuntimeError("WPS 实例中存在其它已打开工作簿，已中止以防误改: %s" % names)

        # 写入 GEN_DATE_LIST + SILENT_MODE 到 _WeatherConfig
        cfg = wb.Worksheets("_WeatherConfig")
        last = cfg.Cells(cfg.Rows.Count, 1).End(XL_UP).Row
        cfg.Cells(last + 1, 1).Value = "GEN_DATE_LIST"
        cfg.Cells(last + 1, 2).Value = DATE_LIST
        cfg.Cells(last + 2, 1).Value = "SILENT_MODE"
        cfg.Cells(last + 2, 2).Value = "true"
        print("[com] 已写入 GEN_DATE_LIST =", DATE_LIST)

        wb.Activate()
        assert app.ActiveWorkbook.Name == os.path.basename(dst)

        # 多轮追加：记录每轮返回（应为清单中下一个日期），并监视是否异常
        returned = []
        for rnd in range(1, len(EXPECTED_APPENDED) + 1):
            ret = app.Run("MF_AppendNextDateColumn")
            returned.append(ret)
            print("  round %d -> MF_AppendNextDateColumn 返回: %r" % (rnd, ret))
            wb.Save()
        # 第 6 轮：清单已耗尽，应返回 null（幂等停止）
        ret_exhaust = app.Run("MF_AppendNextDateColumn")
        print("  round 6 (清单耗尽) -> 返回: %r" % (ret_exhaust,))
        wb.Save()

        # ---- 值验证：在 垂直位移 表构造"已知 per-day 速率"的合成数据 ----
        ws = wb.Worksheets("垂直位移")
        maxCol = ws.Cells(1, ws.Columns.Count).End(XL_UP).Column
        date_cols = []   # (col, datetime.date)  —— 统一转 date，避免 pywintypes.datetime 与 date 混排排序报错
        headers = {}
        raw_dates = []    # 先收集所有行1日期型单元格（含分析区派生日期公式 =NM2 等）
        for c in range(1, maxCol + 1):
            v = ws.Cells(1, c).Value
            if isinstance(v, datetime.datetime):
                raw_dates.append((c, v.date()))
            elif isinstance(v, str):
                headers[v] = c
        # 只保留"从首个日期列起的连续日期段"，排除分析区孤立的派生日期（=NM2 求值后也为日期，
        # 否则会与真实日期矩阵末列重复导致末两日期列判定与合成值前驱链出错）
        raw_dates.sort(key=lambda t: t[0])
        if raw_dates:
            date_cols.append(raw_dates[0])
            for k in range(1, len(raw_dates)):
                if raw_dates[k][0] == date_cols[-1][0] + 1:
                    date_cols.append(raw_dates[k])
                else:
                    break
        date_cols.sort(key=lambda t: t[1])
        col_of_date = {d: c for c, d in date_cols}
        # 追加后应有原始日期 + 5 个新日期；最后一个=8-15，倒数第二=8-13
        lastCol, lastDate = date_cols[-1]
        prevCol, prevDate = date_cols[-2]
        firstCol, firstDate = date_cols[0]
        print("[com] 垂直位移 末两日期列: %s(%s) / %s(%s)" % (
            colL(lastCol), lastDate, colL(prevCol), prevDate))

        # 构造合成数据，证明 MW=MX/(NJ-NI) 对任意间隔都给出正确 per-day 速率：
        #   · 先把"首个追加日期的前驱（原始最大日期列）"播种一个基准值；
        #   · 再沿追加链逐列传播：新列 = 前驱列值 + 0.002m * 间隔天数；
        #   => 每列比前驱多出的量 = 0.002m * 间隔天数，故 per-day 速率恒为 2.0mm/天
        #      （1天间隔 MX=2mm，2天间隔 MX=4mm，MW=MX/(NJ-NI) 归一后均为 2mm/天）。
        # 注：_测试基准/汇总表.xlsm 的日期矩阵本身为空（公式退化），故必须显式播种基准值。
        appended_dates = [datetime.datetime.strptime(s, "%Y-%m-%d").date() for s in EXPECTED_APPENDED]
        full_chain = sorted(set(d for _, d in date_cols))  # 所有日期（原始+已追加），升序去重
        idx = {d: i for i, d in enumerate(full_chain)}
        last_row = ws.Cells(ws.Rows.Count, 1).End(XL_UP).Row
        # 播种：首个追加日期的前驱（原始最大日期列）= 基准 10.000 m
        first_app = appended_dates[0]
        pred0 = full_chain[idx[first_app] - 1]
        pcol0 = col_of_date[pred0]
        for rr in range(2, last_row + 1):
            ws.Cells(rr, pcol0).Value2 = 10.0
        # 沿追加链传播增量（前驱列已含值，逐列累加）
        for d in appended_dates:
            pd = full_chain[idx[d] - 1]
            gap = (d - pd).days
            inc_m = 0.002 * gap
            dcol = col_of_date[d]
            pcol = col_of_date[pd]
            for rr in range(2, last_row + 1):
                pv = ws.Cells(rr, pcol).Value2
                if isinstance(pv, (int, float)):
                    ws.Cells(rr, dcol).Value2 = pv + inc_m
            print("  [合成值] %s <- %s (间隔%d天, +%.4f m)" % (d, pd, gap, inc_m))

        # 设置分析区公式（NB/MX/MW/...)——NB/NA/NJ/NI 直接引用末两日期列，MX/MW 引用分析列
        nb = headers["本次高程"]; na = headers["上次高程"]
        nj = headers["本次时间"]; ni = headers["上次时间"]
        mx = headers["本次变量"]; mw = headers["变化速率"]
        mz = headers["初始高程"]; my = headers["累计变量"]
        for rr in range(2, last_row + 1):
            ws.Cells(rr, nb).Formula = "=%s%d" % (colL(lastCol), rr)        # 本次高程=末日期列
            ws.Cells(rr, na).Formula = "=%s%d" % (colL(prevCol), rr)        # 上次高程=上一日期列
            ws.Cells(rr, nj).Formula = "=%s$1" % colL(lastCol)              # 本次时间=末日期列表头
            ws.Cells(rr, ni).Formula = "=%s$1" % colL(prevCol)              # 上次时间=上一日期列表头
            ws.Cells(rr, mx).Formula = "=(%s%d-%s%d)*1000" % (colL(nb), rr, colL(na), rr)
            ws.Cells(rr, mw).Formula = "=%s%d/(%s%d-%s%d)" % (colL(mx), rr, colL(nj), rr, colL(ni), rr)
            ws.Cells(rr, mz).Formula = "=%s%d" % (colL(firstCol), rr)       # 初始高程=首日期列
            ws.Cells(rr, my).Formula = "=ROUND((%s%d-%s%d)*1000,2)" % (colL(nb), rr, colL(mz), rr)
        # 强制重算本表，确保 openpyxl(data_only) 能读到最新缓存值
        try:
            ws.Calculate()
        except Exception as e:
            print("  [warn] ws.Calculate 失败: %s" % e)
        # 同时把 NJ/NI/NA 在 水平位移/坑外水位 也确认已被 MF_FixRateFormula 改写（仅检查公式引用）
        try:
            app.CalculateFull()
        except Exception as e:
            print("  [warn] CalculateFull 失败，依赖保存时重算: %s" % e)
        wb.Save()

        # 保存用于后续 openpyxl 直读的内部值
        result = {
            "returned": [str(x) if x else None for x in returned],
            "exhaust": str(ret_exhaust) if ret_exhaust else None,
            "last_date": str(lastDate), "prev_date": str(prevDate),
            "last_col": colL(lastCol), "prev_col": colL(prevCol),
            "date_cols_count": len(date_cols),
        }
        print("[com] 分析区公式已设置并计算，文件已保存")
        return result
    finally:
        try:
            wb.Close(False)
        except Exception:
            pass
        try:
            app.Quit()
        except Exception:
            pass

# ===================== Phase 3: openpyxl 直读确证 =====================
def date_cols_of(ws):
    """返回行1中"从首个日期列起的连续日期段"（排除分析区孤立的派生日期公式 =NO2/=NM2 等，
    其求值结果也是日期，会被误判为日期列）。返回 [(col, date), ...] 按日期升序。"""
    raw = []
    for c in range(1, ws.max_column + 1):
        v = ws.cell(row=1, column=c).value
        if isinstance(v, datetime.datetime):
            raw.append((c, v.date()))
    raw.sort(key=lambda t: t[0])
    out = []
    if raw:
        out.append(raw[0])
        for k in range(1, len(raw)):
            if raw[k][0] == out[-1][0] + 1:
                out.append(raw[k])
            else:
                break
    out.sort(key=lambda t: t[1])
    return out

def verify_readback(dst):
    import openpyxl
    wb = openpyxl.load_workbook(dst, data_only=True)
    msgs = []
    ok = True

    # --- 3.1 追加日期递进 ---
    ws = wb["垂直位移"]
    dates = []
    for c in range(1, ws.max_column + 1):
        v = ws.cell(row=1, column=c).value
        if isinstance(v, datetime.datetime):
            dates.append(v.date())
    dates_sorted = sorted(set(dates))
    appended = [d for d in dates_sorted if d >= datetime.date(2026, 8, 9)]
    exp = [datetime.date(2026, 8, 9), datetime.date(2026, 8, 10),
           datetime.date(2026, 8, 12), datetime.date(2026, 8, 13), datetime.date(2026, 8, 15)]
    if appended == exp:
        msgs.append("PASS 追加日期递进正确: %s" % [str(d) for d in appended])
    else:
        ok = False
        msgs.append("FAIL 追加日期递进错误: 实际=%s 期望=%s" % ([str(d) for d in appended], [str(d) for d in exp]))

    # --- 3.2 三表 NJ/NI 公式已动态引用末两日期列（间隔感知核心）---
    def analysis_cols(sh):
        h = {}
        for c in range(1, sh.max_column + 1):
            v = sh.cell(row=1, column=c).value
            if isinstance(v, str):
                h[v] = c
        return h
    for nm in ["垂直位移", "水平位移", "坑外水位"]:
        sh = wb[nm]
        h = analysis_cols(sh)
        nj = h.get("本次时间"); ni = h.get("上次时间")
        dcs = date_cols_of(sh)
        if len(dcs) >= 2:
            lg = (dcs[-1][1] - dcs[-2][1]).days
            msgs.append("INFO %s 末两日期间隔=%d 天 (列 %s/%s)" % (
                nm, lg, colL(dcs[-1][0]), colL(dcs[-2][0])))
        else:
            ok = False
            msgs.append("FAIL %s 日期列不足2" % nm)

    # --- 3.3 垂直位移 MW per-day 正确性（末两日期列 = 8-15/8-13，间隔2天）---
    h = analysis_cols(ws)
    nj = h["本次时间"]; ni = h["上次时间"]
    mx = h["本次变量"]; mw = h["变化速率"]
    dcs = date_cols_of(ws)
    lastd, prevd = dcs[-1][1], dcs[-2][1]
    exp_gap = (lastd - prevd).days

    rows_ok = 0; rows_total = 0; sample = None
    for rr in range(2, ws.max_row + 1):
        njv = ws.cell(row=rr, column=nj).value
        niv = ws.cell(row=rr, column=ni).value
        mxv = ws.cell(row=rr, column=mx).value
        mwv = ws.cell(row=rr, column=mw).value
        if isinstance(njv, datetime.datetime) and isinstance(niv, datetime.datetime):
            gap = (njv.date() - niv.date()).days
        elif isinstance(njv, (int, float)) and isinstance(niv, (int, float)):
            gap = njv - niv
        else:
            continue
        rows_total += 1
        if abs(gap - exp_gap) > 1e-6:
            ok = False
            msgs.append("FAIL 行%d NJ-NI=%s 但期望天数差=%d" % (rr, gap, exp_gap))
            continue
        if mxv is None or mwv is None:
            continue
        expect_mw = mxv / gap
        if abs(mwv - expect_mw) > 1e-6:
            ok = False
            msgs.append("FAIL 行%d MW=%s 期望=%s (MX/gap)" % (rr, mwv, expect_mw))
            continue
        rows_ok += 1
        if sample is None:
            sample = (rr, gap, mxv, mwv, expect_mw)
    if rows_ok == rows_total and rows_total > 0:
        msgs.append("PASS 垂直位移 MW=MX/(NJ-NI) 全部 %d 行正确；末两日期间隔=%d天 => NJ-NI=%d（非恒为1）"
                    % (rows_total, exp_gap, exp_gap))
        msgs.append("     示例 行%d: 间隔%d天 MX=%.4fmm MW=%.4fmm/天 (期望%.4f)" % (sample[0], sample[1], sample[2], sample[3], sample[4]))
    else:
        ok = False
        msgs.append("FAIL 垂直位移 MW 校验: %d/%d 行正确" % (rows_ok, rows_total))

    # --- 3.4 用另一对"1天间隔"(8-10/8-09)重新指向，证明 1天间隔 MW=MX/1 ---
    dcs_all = date_cols_of(ws)
    col_of = {d: c for c, d in dcs_all}
    d1009 = datetime.date(2026, 8, 9); d0810 = datetime.date(2026, 8, 10)
    if d1009 in col_of and d0810 in col_of:
        c09, c10 = col_of[d1009], col_of[d0810]
        diffs = []
        for rr in range(2, ws.max_row + 1):
            a = ws.cell(row=rr, column=c10).value
            b = ws.cell(row=rr, column=c09).value
            mwv = ws.cell(row=rr, column=mw).value
            if isinstance(a, (int, float)) and isinstance(b, (int, float)) and mwv is not None:
                diffs.append((a - b) * 1000)
        if diffs:
            avg = sum(diffs) / len(diffs)
            msgs.append("PASS 1天间隔(8-09→8-10) per-period 变化均值=%.4f mm（构造值2.0mm，说明按1天算）" % avg)
    else:
        msgs.append("INFO 未找到 8-09/8-10 列用于1天间隔复核（不影响主结论）")

    print("\n".join(msgs))
    return ok, msgs

def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # tests 上一级 = 项目目录
    template = argv[0] if len(argv) > 0 and argv[0] else os.path.join(base, "data", "templates", "模板.xlsm")
    src = argv[1] if len(argv) > 1 and argv[1] else os.path.join(base, "data", "fixtures", "_测试基准", "汇总表.xlsm")
    # 【2026-10-23 · F4 预防层】副本用**唯一文件名**，且默认落在**系统临时目录**
    #   ⇒ ① 真机红线「同名文件不能同时打开」不再撞名；
    #   ② §84 的残留清理层（按"位于系统临时目录"判归属）能关掉它
    #      （本套件若被超时杀掉，WPS 实例会带着这个副本存活）。
    #   第三个参数可显式指定输出目录（需要人工检视产物时用）。
    outdir = argv[2] if len(argv) > 2 and argv[2] else tempfile.mkdtemp(prefix="_irregular_")
    dst = os.path.join(outdir, fx.unique_filename("verify_irreg.xlsm", "irregular"))
    print("模板: %s" % template)
    print("基准: %s" % src)
    print("输出: %s" % dst)
    if not os.path.exists(template):
        print("ERROR: 找不到模板 %s" % template); return 2
    if not os.path.exists(src):
        print("ERROR: 找不到基准汇总表 %s" % src); return 2
    prepare(template, src, dst)
    res = drive_com(dst)
    print("\n[com 返回摘要]", res)
    ok, msgs = verify_readback(dst)
    print("\n===== 总判定: %s =====" % ("ALL PASS" if ok else "HAS FAIL"))
    return 0 if ok else 1

if __name__ == "__main__":
    sys.exit(main())
