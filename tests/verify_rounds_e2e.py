# -*- coding: utf-8 -*-
"""真实 WPS COM 端到端：**逐轮 rounds=K + PDF 导出**（日常主用路径）。

覆盖缺口（2026-08-31 验收时提出）：此前真实 COM E2E 只跑过**单趟追加**
（verify_dup_e2e / verify_rename_e2e，直接 app.Run 一个宏），从未测过
`run_core` 的完整编排 —— 而「逐轮 K 次(追加→刷新→导出) + PDF」正是日常主用路径。
fake 测试（test_run_core_fake）覆盖的是编排逻辑，但**没有真实 WPS**：
宏真实追加、外部链接真实联动、PDF 真实落盘这三件事只有本 E2E 能证。

**断言口径（重要）**：不能用 `ws.max_column` 判断"加了几列"。本汇总表是**双块表**——
第 1 行 col 3..357 是日期表头，col 358 起是分析区（'点号'/'变化速率'/…），
`max_column` 统计全表所有列（含更右侧的辅助公式列），追加日期列后其变化与 K 无确定关系。
正确口径是两条：
  · **日期列计数** +K（语义：确实追加了 K 期）；
  · **分析区首列位移** 恰好 +K（语义：没有多插，插入点正确）。

断言清单：
  1. K 轮后每表**日期列恰好 +K**（少 = 漏轮；多 = 写类宏被重试，P0 回归）；
  2. 分析区首列（'点号'）**恰好右移 K**（插入点正确、无多插）；
  3. 追加的 K 个日期**严格递增且接续原最大日期**（防"逐轮同日期"历史缺陷复发）；
  4. 产出 K 份 PDF，**文件名互不相同**，均为合法 PDF（`%PDF-` 且 > 5B）；
  5. PDF 页数与日报表工作表数一致（版式等价的粗粒度守卫）；
  6. 汇总表与日报表**都已保存**；运行结束后无残留独占锁。

运行： py -3 tests/verify_rounds_e2e.py [K]        （默认 K=3）
      py -3 tests/verify_rounds_e2e.py 3             （基准：无开关区块 -> 全启用）
      py -3 tests/verify_rounds_e2e.py 3 --dialog    （改用对话框导出做对照）
      py -3 tests/verify_rounds_e2e.py 3 --switchoff （全关变体：期望全表 0 追加）
      py -3 tests/verify_rounds_e2e.py 3 --partial   （部分启用：只启用的表 +K）
      py -3 tests/verify_rounds_e2e.py 3 --enable    （全开变体：期望全表 +K）
      py -3 tests/verify_rounds_e2e.py 3 --recalc auto --tag auto --keep
                                            （切换重算强度并保留产物，用于三种模式对照）

**期望值不是硬编码，而是从开关状态推导**——直接把宏侧 `MF_IsSheetEnabled` 的 fail-open
语义写进测试：
      某表期望增量 = K if switches.get(表名, True) else 0
（无开关区块时 switches 为空 -> 全部默认启用；区块里显式 false 的 -> 期望 0。）

三种开关变体覆盖了此前**从未在真实 WPS 上验证过**的两条路径：
  * 区块存在且条条为 false 时，宏必须**一列都不追加**；
  * **部分启用**时，宏必须只给启用的表追加、未启用的表**一列都不动**。
    ——这条信息量最大：若开关逻辑写反（给未启用的表也追加，或漏掉启用的表），
    "无区块全启用"与"全关零追加"两条测试**一条都发现不了**。
变体由 tools/build_switchoff_variant.py 生成。
退出码：0=ALL PASS，1=FAIL，2=环境不具备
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
import re
import shutil
import sys
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
_PARENT = os.path.dirname(_HERE)

# 2026-09-02：源码现驻 src/，补上 src 搜索路径（否则 ImportError: monitor_tool）
_SRC = os.path.join(_PARENT, "src")
for _p in (_PARENT, _SRC, _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

# W2-4（P-2）：宏阶段墙钟预算的**单一出处**（阈值与判据都在那里，见其 docstring）
import _e2e_budget as e2e_budget  # noqa: E402
import _e2e_fixture as fx  # noqa: E402

# 日期序列号区间：§129 · N12 收敛到 `core/sampling_wiring.py`（宏 `_mfIsDate` 的单源，
# 本文件只转发）。名字 `sw` 指向**同一个模块对象**，不是第二份口径。
from monitor_tool.core import sampling_wiring as sw  # noqa: E402

# 2026-09-17：绕过本机损坏/不兼容的 gen_py 早绑定缓存（否则 DispatchEx 报
# CLSIDToClassMap 缺失）。幂等；干净机器上 no-op。必须在首次 Dispatch 前执行。
from monitor_tool.core.com_support import ensure_late_binding  # noqa: E402

ensure_late_binding()

BASE = os.path.join(_PARENT, "data", "fixtures", "_测试基准")
SRC_TPL = os.path.join(BASE, "汇总表.xlsm")
SRC_TPL_SWITCHOFF = os.path.join(BASE, "开关全关_RECOG.xlsm")
SRC_TPL_PARTIAL = os.path.join(BASE, "开关部分_RECOG.xlsm")
SRC_TPL_SWITCHON = os.path.join(BASE, "开关全开_RECOG.xlsm")
SRC_DAILY = os.path.join(BASE, "日报表.xlsm")
WORK = os.path.join(BASE, "__e2e_run")
# --tag 时改用带后缀的目录，使多种 recalc_mode 的产物可以并存做对照。
# 注意：TPL / DAILY 是**导入期**由 WORK 算出的常量，改 WORK 后必须一起重算，
# 否则文件会被复制进新目录、而读写路径仍指向旧目录（FileNotFoundError）。
TPL = os.path.join(WORK, "汇总表.xlsm")
DAILY = os.path.join(WORK, "日报表.xlsm")

ANCHOR = "点号"          # 分析区首列的表头文本（用于位移断言）
SCAN_CAP = 600           # 第 1 行最大扫描列数


def log(msg):
    print(msg, flush=True)


def is_date_cell(v):
    """第 1 行某格是否为日期表头（datetime 或落在合理区间的序列号）。

    ✅ §129 · N12：区间**用单源**（`sampling_wiring.DATE_SERIAL_MIN/MAX` = 宏
    ``_mfIsDate`` 的 ``20000 < v < 80000``）。此前这里抄的是 `chart_rows` 的
    ``< 60000`` ⇒ 三份各写各的，2064-06 之后的日期表头**本套件与宏结论相反**
    （真机上会把真实日期列漏数 ⇒ 断言假红/假绿双向都可能）。
    """
    if isinstance(v, datetime.datetime):
        return True
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return sw.DATE_SERIAL_MIN < float(v) < sw.DATE_SERIAL_MAX
    return False


def scan_row1(ws):
    """扫描第 1 行，返回 (日期列索引列表, 分析区首列, 末个非空列)。"""
    dates, anchor, last = [], None, 0
    for c in range(1, min(ws.max_column, SCAN_CAP) + 1):
        v = ws.cell(row=1, column=c).value
        if v is None:
            continue
        last = c
        if is_date_cell(v):
            dates.append(c)
        elif anchor is None and str(v).strip() == ANCHOR and dates:
            # 分析区锚点必须出现在日期区之后（双块表的第二块）
            anchor = c
    return dates, anchor, last


def pdf_page_count(path):
    """零依赖统计 PDF 页数：数 /Type /Page（非 /Pages）；失败返回 None。"""
    try:
        with open(path, "rb") as fh:
            data = fh.read()
    except OSError:
        return None
    n = len(re.findall(rb"/Type\s*/Page[^s]", data))
    return n or None


def main():
    k = 3
    pdf_mode = "com"
    variant = None                      # None=基准(无区块) / off / partial / on
    recalc_mode = "full"
    tag = None                          # WORK 目录后缀，用于多模式对照时并存产物
    keep = False                        # 成功也保留产物（供 compare_pdf_exports 比对）
    args = list(sys.argv[1:])
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--dialog":
            pdf_mode = "dialog"
        elif a == "--switchoff":
            variant = "off"
        elif a == "--partial":
            variant = "partial"
        elif a == "--enable":
            variant = "on"
        elif a == "--keep":
            keep = True
        elif a == "--recalc" and i + 1 < len(args):
            recalc_mode = args[i + 1]
            i += 1
        elif a == "--tag" and i + 1 < len(args):
            tag = args[i + 1]
            i += 1
        elif a.isdigit():
            k = int(a)
        i += 1
    if recalc_mode not in ("full", "auto", "minimal"):
        log("ERROR: --recalc 只接受 full / auto / minimal，收到 %r" % recalc_mode)
        return 2
    global WORK, TPL, DAILY
    if tag:
        WORK = os.path.join(BASE, "__e2e_run_" + tag)
    TPL = os.path.join(WORK, "汇总表.xlsm")
    DAILY = os.path.join(WORK, "日报表.xlsm")
    src_tpl = {"off": SRC_TPL_SWITCHOFF,
               "partial": SRC_TPL_PARTIAL,
               "on": SRC_TPL_SWITCHON}.get(variant, SRC_TPL)

    for src in (src_tpl, SRC_DAILY):
        if not os.path.exists(src):
            log("ERROR: 缺少基准文件 %s" % src)
            if variant:
                log("       请先运行：py -3 tools/build_switchoff_variant.py %s"
                    % {"off": "", "partial": "--partial", "on": "--enable"}[variant])
            return 2
    try:
        import openpyxl
        import win32com.client  # noqa: F401

        from monitor_tool.core.config_io import read_full_config
        from monitor_tool.core.macro_patch import _verify_template_macro
        from monitor_tool.core.run_core import RunConfig, run_core
        from monitor_tool.core.template_recog import detect_data_sheets
    except Exception as e:
        log("SKIP: 环境不具备（%s）" % e)
        return 2

    # ---- 前置硬守卫：基准模板必须已打当前权威补丁 ----
    # 【2026-09-01 教训】本 E2E 曾长期用一份**落后 8 个补丁**的旧宏基准在跑
    # （_测试基准/汇总表.xlsm patched=False）。表面上"真实 WPS 全通过"，
    # 实际验证的是过期路径——[SWITCH-CACHE-V1] / [BLOCK-HDR-V1] /
    # [DETECT-BATCH-V1] / [RECOG-V1] 等新补丁一条都没被真实执行过。
    # 这个洞还是**静默**的：exe 启动时会打印宏告警，但 E2E 直接调 run_core，不看那条日志。
    # 故在此显式断言：基准未打补丁 -> 直接 FAIL，绝不带着过期宏跑完整流程。
    _rep = _verify_template_macro(src_tpl)
    if not _rep.get("patched"):
        log("FAIL  基准模板已打当前权威补丁 -> %s" % src_tpl)
        log("       缺失 %d 项：%s"
            % (len(_rep.get("missing_checks") or []),
               "；".join(_rep.get("missing_checks") or [])[:400]))
        log("       修复：py -3 tools/template_macro.py \"%s\"" % src_tpl)
        log("       （改了基准后，派生的开关变体也要重新生成："
            "build_switchoff_variant.py [--partial|--enable]）")
        return 1
    log("宏补丁自检：已打当前权威补丁（%s）" % os.path.basename(src_tpl))

    # ---- 准备副本（绝不碰基准文件）----
    if os.path.exists(WORK):
        shutil.rmtree(WORK, ignore_errors=True)
    os.makedirs(WORK, exist_ok=True)
    # 【2026-10-23 · F4 预防层】副本用**唯一文件名**（真机红线：同名文件不能同时打开）。
    # 工作目录仍在 __e2e_run（产物可留供比对），但**文件名**唯一 ⇒ 与其它真机套件
    # 的同名副本不再撞名。
    TPL = fx.copy_unique(src_tpl, WORK, "rounds_e2e")
    DAILY = fx.copy_unique(SRC_DAILY, WORK, "rounds_e2e")
    log("工作副本：%s" % WORK)
    log("基准汇总表：%s" % os.path.basename(src_tpl))

    # ---- 运行前快照 ----
    wb0 = openpyxl.load_workbook(TPL, read_only=True, data_only=False)
    sheets = detect_data_sheets(wb0)

    # 【核心】期望值由开关状态推导，而非硬编码。
    # 直接把宏侧 MF_IsSheetEnabled 的 fail-open 语义写进测试：
    #   无开关区块 -> switches 为空 -> 全部默认启用 -> 每表 +K
    #   区块里显式 false -> 该表期望 +0（一列都不许动）
    _kv, switches, _err = read_full_config(wb=wb0)
    switches = switches or {}
    expect_delta = {nm: (k if switches.get(nm, True) else 0) for nm in sheets}
    n_enabled = sum(1 for nm in sheets if switches.get(nm, True))
    expect_pdfs = k if n_enabled else 0
    log("模式：%s" % {"off": "开关全关", "partial": "开关部分启用",
                     "on": "开关全开"}.get(variant, "无开关区块(默认全启用)"))
    log("  开关状态：%s" % {nm: switches.get(nm, True) for nm in sheets})
    log("  期望增量：%s；期望 PDF %d 份" % (expect_delta, expect_pdfs))

    pre = {}
    for nm in sheets:
        pre[nm] = scan_row1(wb0[nm])
    log("监测表 %d 张：%s" % (len(sheets), sheets))
    # 探针取**第一张启用的表**（日期递增/接续只对被追加的表有意义）
    probe = next((nm for nm in sheets if switches.get(nm, True)), sheets[0])
    log("  探针表 %s：日期列 %d 个（%d..%d），分析区首列 %s，末日期 %s"
        % (probe, len(pre[probe][0]), pre[probe][0][0], pre[probe][0][-1],
           pre[probe][1], wb0[probe].cell(row=1, column=pre[probe][0][-1]).value))
    wb0.close()

    # ---- 看门狗兜底：整体超时后**只**收尾本测试自己的东西 ----
    # 【§124 轮 · 台账 S6-12】旧版是 ``taskkill /F /IM wps.exe``（**按映像名**杀
    # ⇒ 连用户自己正开着的文档一起杀，未保存内容直接丢）。新版：只关本测试的
    # 副本；必要时也只**按 PID** 结束**本次自己拉起来**的实例，绝不按映像名。
    from _wps_quiesce import SafeWatchdog, wps_pids
    before_pids = wps_pids()
    wd = SafeWatchdog(
        900,
        owned_paths=[TPL, DAILY],
        owned_pids=lambda: wps_pids() - before_pids,
        markers=[os.path.basename(TPL), os.path.basename(DAILY)],
        log=log,
    )
    wd.start()

    # ---- 真实 run_core 编排 ----
    t0 = time.time()
    err = None
    try:
        run_core(RunConfig(
            template_path=TPL,
            macro="一键合并执行",
            config_values={},
            sheet_values={},
            config_label_map={},
            daily_path=DAILY,
            export_pdf=True,
            pdf_path=None,
            pdf_append_date=True,
            rounds=k,
            pdf_mode=pdf_mode,
            recalc_mode=recalc_mode,
            sleep_scale=0.5,
            progress_cb=lambda i, n, s: log("  [进度] %s/%s %s" % (i, n, s)),
        ))
    except Exception as e:
        err = "%s: %s" % (type(e).__name__, e)
        import traceback
        traceback.print_exc()
    finally:
        wd.stop()
    if wd.triggered:
        log("! 看门狗已触发（处置事实见 logs/wps_watchdog_trace.jsonl）")
    elapsed = time.time() - t0
    log("run_core 耗时 %.1fs，异常=%s" % (elapsed, err or "无"))

    ok = True

    # (0b) 【W2-4 · P-2】宏阶段墙钟预算：只抓**数量级**退化（真机噪声单向且可达 2~3 倍，
    #      阈值口径见 _e2e_budget.py）。耗时单独成条判定，与「有无异常」互不掩盖。
    budget_ok, budget_msg = e2e_budget.judge_macro_wall(elapsed, k)
    log(("PASS  " if budget_ok else "FAIL  ") + budget_msg)
    if not budget_ok:
        ok = False

    # (0) 无致命异常
    if err:
        log("FAIL  run_core 无致命异常 -> %s" % err)
        ok = False

    # 1) 日期列 +K ；2) 分析区首列位移 +K
    try:
        wb1 = openpyxl.load_workbook(TPL, read_only=True, data_only=False)
        bad1, bad2 = [], []
        for nm in sheets:
            d0, a0, _ = pre[nm]
            d1, a1, _ = scan_row1(wb1[nm])
            want = expect_delta[nm]
            if len(d1) - len(d0) != want:
                bad1.append("%s(%d->%d,应+%d)" % (nm, len(d0), len(d1), want))
            if a0 and a1 and (a1 - a0) != want:
                bad2.append("%s(%d->%d,应+%d)" % (nm, a0, a1, want))
        if bad1:
            log("FAIL  日期列增量不符 -> %s" % bad1)
            ok = False
        else:
            log("PASS  每表日期列增量均符合开关预期（启用 +%d / 未启用 +0）" % k)
        if bad2:
            log("FAIL  分析区首列位移不符 -> %s" % bad2)
            ok = False
        else:
            log("PASS  分析区首列位移均符合开关预期（插入点正确、无多插）")
        wb1.close()

        # 3) 追加的日期严格递增且接续原最大日期（仅对启用的表有意义）
        if expect_delta.get(probe, 0) == 0:
            log("PASS  探针表 %s 未启用 -> 零追加（跳过递增性检查）" % probe)
        else:
            wb1 = openpyxl.load_workbook(TPL, read_only=True, data_only=False)
            ws = wb1[probe]
            d1, _, _ = scan_row1(ws)
            new_cols = d1[-expect_delta[probe]:]
            seq = []
            for c in new_cols:
                v = ws.cell(row=1, column=c).value
                seq.append(v.date() if isinstance(v, datetime.datetime) else v)
            log("  新增 %d 个日期：%s" % (expect_delta[probe], seq))
            strict = all(seq[i] < seq[i + 1] for i in range(len(seq) - 1)) \
                if expect_delta[probe] > 1 else True
            # 接续性：新首日期必须晚于运行前最大日期
            wb0b = openpyxl.load_workbook(src_tpl, read_only=True, data_only=False)
            d0b, _, _ = scan_row1(wb0b[probe])
            prev_date = wb0b[probe].cell(row=1, column=d0b[-1]).value
            wb0b.close()
            if isinstance(prev_date, datetime.datetime):
                prev_date = prev_date.date()
            cont = (bool(seq) and prev_date is not None and seq[0] > prev_date)
            if strict and cont:
                log("PASS  追加日期严格递增且接续原最大日期 %s" % prev_date)
            else:
                log("FAIL  日期递增/接续 -> 递增=%s 接续=%s（原最大 %s，新 %s）"
                    % (strict, cont, prev_date, seq))
                ok = False
            wb1.close()
    except Exception as e:
        log("FAIL  读取运行后汇总表 -> %s: %s" % (type(e).__name__, e))
        ok = False

    # 4) PDF 数量、互异、合法性
    pdfs = sorted(f for f in os.listdir(WORK) if f.lower().endswith(".pdf"))
    log("产出 PDF %d 份：%s" % (len(pdfs), pdfs))
    if len(pdfs) != expect_pdfs:
        log("FAIL  PDF 份数应为 %d，实际 %d" % (expect_pdfs, len(pdfs)))
        ok = False
    elif len(set(pdfs)) != len(pdfs):
        log("FAIL  PDF 文件名重复（各轮互相覆盖）")
        ok = False
    elif expect_pdfs == 0:
        log("PASS  无启用表 -> 未导出任何 PDF（逐轮在第 1 轮即停止）")
    else:
        bad = []
        for f in pdfs:
            p = os.path.join(WORK, f)
            with open(p, "rb") as fh:
                head = fh.read(8)
            size = os.path.getsize(p)
            if not head.startswith(b"%PDF-") or size <= 5:
                bad.append("%s(head=%r,size=%d)" % (f, head[:5], size))
        if bad:
            log("FAIL  PDF 合法性 -> %s" % bad)
            ok = False
        else:
            log("PASS  %d 份 PDF 均合法且文件名互异" % expect_pdfs)

    # 5) 页数与日报表工作表数一致
    if pdfs:
        try:
            dwb = openpyxl.load_workbook(DAILY, read_only=True, data_only=False)
            n_sheets = len(dwb.sheetnames)
            dwb.close()
        except Exception:
            n_sheets = None
        counts = {f: pdf_page_count(os.path.join(WORK, f)) for f in pdfs}
        log("  PDF 页数：%s （日报表工作表数=%s）" % (counts, n_sheets))
        if n_sheets and counts and all(v == n_sheets for v in counts.values()):
            log("PASS  PDF 页数与日报表工作表数一致（%d 页）" % n_sheets)
        else:
            log("FAIL  PDF 页数不一致 -> %s" % counts)
            ok = False

    # 6) 已保存 + 无残留独占锁
    for p, name in ((TPL, "汇总表"), (DAILY, "日报表")):
        try:
            if os.path.getmtime(p) < t0 - 2:
                log("FAIL  %s 未保存（mtime 未更新）" % name)
                ok = False
            with open(p, "r+b"):
                pass
        except OSError as e:
            log("FAIL  %s 仍被占用/不可访问 -> %s" % (name, e))
            ok = False
    if ok:
        log("PASS  两份工作簿均已保存且无残留独占锁")

    print("==== 总判定: %s ====" % ("ALL PASS" if ok else "FAIL"))
    if ok and not keep:
        shutil.rmtree(WORK, ignore_errors=True)
        log("已清理工作副本")
    elif ok:
        log("保留产物（--keep）：%s" % WORK)
    else:
        log("保留现场供排查：%s" % WORK)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
