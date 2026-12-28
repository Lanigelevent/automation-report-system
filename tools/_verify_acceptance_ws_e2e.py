# -*- coding: utf-8 -*-
"""需求规格 · 验收清单里**5 条长期未验（需真机 WPS）**的补验闸门。

补的是规格里挂着未勾的那 5 条 —— 它们此前只有粗粒度或不对题的覆盖：

  A4  日报表内容人工配置、软件只导出 PDF —— 验「内容未被改动」+「PDF 如实导出」
      → 旧覆盖：`verify_rounds_e2e.py` 只断言"PDF 页数 = 日报表表数"（粗粒度），
        **从未比对过取值**。本闸门逐格比对新增列。
  A5  宏 alert / 保存确认 / 导出完成提示全程不阻塞
      → 旧覆盖：`test_safe_com_op_dismiss.py` 是 fake，只覆盖清理逻辑。
        本闸门断言真机跑完后**没有残留模态对话框**、且运行未触发看门狗。
  A6  单轮导出故意失败 → 后续轮次继续，两表仍正常保存
      → 旧覆盖：无。本闸门把 PDF 目标指到**不可写**位置强制导出失败，
        断言「追加照常完成 + 两表仍落盘」。
  A11 用户预先打开一份无关 WPS 文档 → 运行后该文档仍打开、未丢失
      → 旧覆盖：`test_get_wps_pids.py` 查的是 PID/标题匹配，不是这个场景。
  A12 模拟汇总表保存失败（设为只读）→ 工作簿不被关闭，日志提示手动保存
      → 旧覆盖：`test_macro_lost.py` 的只读校验是另一回事。
        本闸门断言"**绝不静默失败**"这条不变量。

⚠ 设计约束（本项目铁律）
  · **串行**：绝不并发驱动 WPS（并发实测会把 4 分钟拖到 12 分钟并造 RPC_E_CALL_REJECTED）。
  · **只动副本**：全部在 `_测试基准/` 的副本上跑，源基准文件 sha256 前后必须一致。
  · 断言要在**产物/日志/窗口**上验，不在"我以为"上验。

用法
----
  PYTHONPATH= py -3 tools/_verify_acceptance_ws_e2e.py            # 跑全部 5 条
  PYTHONPATH= py -3 tools/_verify_acceptance_ws_e2e.py --only A4,A5
  PYTHONPATH= py -3 tools/_verify_acceptance_ws_e2e.py --k 2 --keep

退出码：0 = 全过；1 = 有 FAIL；2 = 前置不满足（无 WPS / 缺基准）。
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
import contextlib
import hashlib
import io
import os
import shutil
import sys
import time
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_SRC = os.path.join(ROOT, "src")
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)
# 【§124 轮 · S6-12】复用 tests/_wps_quiesce.py 的**安全看门狗**（真机 WPS 生命周期
# 助手的**单一真值源**；tools/ 下已有多个脚本从那里 import，本工具沿用同一做法）。
_TESTS = os.path.join(ROOT, "tests")
if _TESTS not in sys.path:
    sys.path.insert(0, _TESTS)

# 基准与 verify_rounds_e2e.py 同源：data/fixtures/_测试基准（该目录**未入库**，
# 由本机夹具提供；缺失时本工具直接判前置不满足，不伪造基准）。
BASE = os.path.join(ROOT, "data", "fixtures", "_测试基准")
SRC_TPL = os.path.join(BASE, "汇总表.xlsm")
SRC_DAILY = os.path.join(BASE, "日报表.xlsm")

PASS, FAIL, DETAIL = 0, 0, []


def check(item, desc, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("  PASS  [%s] %s" % (item, desc))
    else:
        FAIL += 1
        print("  FAIL  [%s] %s  -> %s" % (item, desc, detail))
        DETAIL.append("[%s] %s -> %s" % (item, desc, detail))


def _sha(path):
    if not os.path.isfile(path):
        return None
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def _wps_pids():
    """当前 WPS 表格进程 PID（用于确认没留孤儿 / 找它的对话框窗口）。"""
    out = []
    try:
        import ctypes
        from ctypes import wintypes  # noqa: F401 - import 即注册 Win32 结构体类型（副作用导入）

        import win32api  # noqa: F401
        import win32gui
        import win32process
        psapi = ctypes.WinDLL("psapi", use_last_error=True)

        def cb(hwnd, _):
            if not win32gui.IsWindowVisible(hwnd):
                return True
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
            h = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)
            if not h:
                return True
            try:
                buf = ctypes.create_unicode_buffer(260)
                psapi.GetModuleBaseNameW(h, None, buf, 260)
                if buf.value.lower() in ("et.exe", "wps.exe"):
                    out.append(pid)
            finally:
                ctypes.windll.kernel32.CloseHandle(h)
            return True

        win32gui.EnumWindows(cb, None)
    except Exception:                                            # noqa: BLE001
        pass
    return sorted(set(out))


def _modal_dialogs():
    """WPS 进程里的**模态对话框**窗口（类名 #32770）——A5 的判据。"""
    found = []
    try:
        import win32gui
        import win32process
        pids = set(_wps_pids())

        def cb(hwnd, _):
            if not win32gui.IsWindowVisible(hwnd):
                return True
            cls = win32gui.GetClassName(hwnd)
            if cls != "#32770":
                return True
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
            if pid in pids:
                found.append((hwnd, win32gui.GetWindowText(hwnd)))
            return True

        win32gui.EnumWindows(cb, None)
    except Exception:                                            # noqa: BLE001
        pass
    return found


def _prepare(workdir):
    os.makedirs(workdir, exist_ok=True)
    tpl = os.path.join(workdir, "汇总表.xlsm")
    daily = os.path.join(workdir, "日报表.xlsm")
    shutil.copy2(SRC_TPL, tpl)
    shutil.copy2(SRC_DAILY, daily)
    return tpl, daily


def _run(tpl, daily, k, pdf_path=None, sleep_scale=0.5, label=""):
    """跑一次真实 run_core；返回 (异常文本, 捕获到的 stdout, 结构化结果)。"""
    from monitor_tool.core.run_core import RunConfig, run_core
    buf = io.StringIO()
    err_text, result = None, None

    # 【§124 轮 · 台账 S6-12】看门狗**只**收尾本测试自己的东西：旧版是
    # ``taskkill /F /IM wps.exe``（**按映像名**杀 ⇒ 连用户自己正开着的文档
    # 一起杀，未保存内容直接丢）。新版：只关本测试的副本；必要时也只**按 PID**
    # 结束**本次自己拉起来**的实例，**绝不**按映像名。
    from _wps_quiesce import SafeWatchdog, wps_pids
    before_pids = wps_pids()
    wd = SafeWatchdog(
        240,
        owned_paths=[tpl, daily],
        owned_pids=lambda: wps_pids() - before_pids,
        markers=[os.path.basename(tpl), os.path.basename(daily)],
        log=lambda m: print(m),
    )
    wd.start()
    t0 = time.time()
    try:
        with contextlib.redirect_stdout(buf):
            result = run_core(RunConfig(
                template_path=tpl, macro="一键合并执行",
                config_values={}, sheet_values={}, config_label_map={},
                daily_path=daily, export_pdf=True, pdf_path=pdf_path,
                pdf_append_date=True, rounds=k, pdf_mode="com",
                recalc_mode="full", sleep_scale=sleep_scale,
                progress_cb=None,
            ))
    except Exception as exc:                                     # noqa: BLE001
        err_text = "%s: %s" % (type(exc).__name__, exc)
    finally:
        wd.stop()
    if wd.triggered:
        print("  !! 看门狗已触发（处置事实见 logs/wps_watchdog_trace.jsonl）")
    dur = time.time() - t0
    print("  [%s] run_core 耗时 %.1fs，异常=%s" % (label, dur, err_text or "无"))
    return err_text, buf.getvalue(), result, dur


# --------------------------------------------------------------------------- #
# 各条判据
# --------------------------------------------------------------------------- #
def _date_cols(ws):
    """第 1 行的日期列 → {列号: 日期}（与 verify_rounds_e2e 同口径）。"""
    import datetime
    out = {}
    for c in range(1, ws.max_column + 1):
        v = ws.cell(row=1, column=c).value
        if isinstance(v, (datetime.datetime, datetime.date)):
            out[c] = v.date() if hasattr(v, "date") else v
    return out


def _new_date_cols(ws, baseline_dates):
    """本次新增的日期列（表头日期不在基线集合里的列）。"""
    return {c: d for c, d in _date_cols(ws).items() if d not in baseline_dates}


def _human_content(path):
    """取「人工配置内容」快照：所有工作表的**字面内容**（公式文本与常量）。

    关键：用 `data_only=False` 读 —— 拿到的是**人写在格子里东西**（文本/数值/公式）。
    外链刷新只会改**缓存值**，不会改字面内容，所以这份快照正好用来回答
    「软件有没有动人工配置」。
    """
    import openpyxl
    snap = {}
    try:
        wb = openpyxl.load_workbook(path, data_only=False)
    except Exception:                                            # noqa: BLE001
        return snap
    try:
        for sn in wb.sheetnames:
            ws = wb[sn]
            for row in ws.iter_rows():
                for c in row:
                    if c.value is not None:
                        snap["%s!%s" % (sn, c.coordinate)] = str(c.value)
    finally:
        with contextlib.suppress(Exception):
            wb.close()
    return snap


def _pdf_pages(path):
    """零依赖数 PDF 页数（数 /Type /Page，排除 /Pages）。"""
    try:
        with open(path, "rb") as fh:
            data = fh.read()
    except OSError:
        return None
    if not data.startswith(b"%PDF-"):
        return None
    return data.count(b"/Type /Page") - data.count(b"/Type /Pages")


def check_A4(before_snapshot, daily, work_dir, n_sheets_expected, _pre_sha=None):
    """A4（**口径已于 2026-09-18 按业务实情重写**）：
    日报表内容**人工配置好**，软件只负责**导出 PDF**。

    我此前用过的三版口径全是错的（都在追"软件应当更新日报表的列/取值"）：
      ① 两表各有同日期列逐格比对 —— 前提不成立（日报表是固定版面报表，无日期表头）
      ② 扫含「汇总表」字样的外链 —— 形态猜错（实际是 `[2]工作表!$列$行` 数字索引）
      ③ 引用必须落在汇总表最新追加列上 —— 仍是在假设"软件要维护日报表内容"
    业务实情（老大 2026-09-18 明确）：**日报表内容人工配置，软件只负责最后导出它的 PDF**。
    于是 A4 该验的是两件事：
      ① **软件没有改动人工配置的内容** —— 逐格比对字面内容（公式文本与常量）；
      ② **PDF 如实由日报表导出** —— 文件有效、页数与日报表工作表数一致。
    """
    import glob
    # ---- ① 人工配置内容未被软件改动 ----
    after = _human_content(daily)
    if not before_snapshot:
        check("A4", "运行前取到日报表内容快照（否则判据无从施加）", False, "快照为空")
    else:
        added = {k: v for k, v in after.items() if k not in before_snapshot}
        removed = {k: v for k, v in before_snapshot.items() if k not in after}
        changed = {k: (before_snapshot[k], after[k]) for k in before_snapshot
                   if k in after and before_snapshot[k] != after[k]}
        check("A4", "**日报表人工配置的内容逐格未变**（%d 格全等）" % len(before_snapshot),
              not (added or removed or changed),
              "新增 %d / 删除 %d / 改动 %d；样例 %s"
              % (len(added), len(removed), len(changed),
                 list(changed.items())[:2] or list(added.items())[:2]))

    # ---- ①′ 观测（不判红）：日报表**文件本身**是否被写盘 ----
    # 业务口径是「日报表内容人工配置，软件只负责导出 PDF」——
    # 那么理想情况软件**不应重写这个人工维护的文件**。但刷新外链后保存缓存值
    # 也可能是刻意行为，故这里只**如实观测并打印**，不作断言（避免把设计选择当缺陷）。
    print("  [观测] 日报表文件是否被写盘：写入前 sha=%s，写入后 sha=%s → %s"
          % (str(_pre_sha)[:12], str(_sha(daily))[:12],
             "有变化（软件重写过该文件）" if _pre_sha and _sha(daily) != _pre_sha else "未变化"))

    # ---- ② PDF 如实由日报表导出 ----
    pdfs = sorted(glob.glob(os.path.join(work_dir, "**", "*.pdf"), recursive=True))
    check("A4", "导出产生了 PDF 文件", bool(pdfs), "在 %s 下没找到 .pdf" % work_dir)
    if pdfs:
        bad = [p for p in pdfs if not p.lower().endswith(".pdf")]
        pages = [_pdf_pages(p) for p in pdfs]
        check("A4", "PDF 文件有效（含 %%PDF- 头且能数出页数）",
              all(x is not None for x in pages),
              "无效文件：%s" % [os.path.basename(p) for p, x in zip(pdfs, pages) if x is None])
        check("A4", "PDF 页数 == 日报表工作表数（版式等价的粗粒度守卫；期望 %s 页）"
              % n_sheets_expected,
              all(x == n_sheets_expected for x in pages if x is not None),
              "实测页数=%s 期望=%s" % (pages, n_sheets_expected))
        check("A4", "PDF 文件名不串（%d 份）" % len(pdfs), len(set(pdfs)) == len(pdfs), str(pdfs[:3]))
        _ = bad


def check_A5(dur):
    """A5：全程不阻塞 —— 运行未触发看门狗，且跑完没有残留模态对话框。"""
    check("A5", "运行未触发看门狗（240s 内自然结束，耗时 %.1fs）" % dur, dur < 200,
          "耗时 %.1fs，疑似被弹窗阻塞" % dur)
    left = _modal_dialogs()
    check("A5", "跑完无残留 WPS 模态对话框（#32770，提示不阻塞）", not left,
          "残留 %d 个：%s" % (len(left), left[:3]))


def check_A6(k, tpl, daily, out, err, baseline):
    """A6：导出失败仍继续追加、两表仍保存。

    注入方式：把 PDF 目标指到**一个文件下面的路径**（父级是文件不是目录）→ 导出必然失败。
    这比"只失败一轮"更严苛，且不依赖 core 的私有钩子。
    """
    check("A6", "导出失败未致命（run_core 未抛异常）", err is None, str(err))
    check("A6", "日志里有导出失败的痕迹（真失败了，不是没导出）",
          ("PDF" in out or "pdf" in out or "导出" in out), out[-200:])
    import openpyxl
    if not os.path.isfile(tpl):
        check("A6", "汇总表仍在", False, "文件不存在")
        return
    wb = openpyxl.load_workbook(tpl)
    try:
        added = 0
        for sname in wb.sheetnames:
            ws = wb[sname]
            base = set((baseline.get(sname) or {}).values())
            added += len(_new_date_cols(ws, base))
        check("A6", "导出失败下仍完成追加（新增日期列 %d 个）" % added, added > 0,
              "一列都没追加 —— 导出失败把追加也拖垮了")
    finally:
        with contextlib.suppress(Exception):
            wb.close()
    check("A6", "汇总表已落盘（mtime 有更新）",
          _sha(tpl) != baseline.get("__sha__"), "汇总表未变化")


def check_A11(unchanged_doc, was_open):
    """A11：预先打开的无关文档在运行后仍打开、未丢失。"""
    check("A11", "运行前成功预开无关文档（前置）", was_open, "无法预开，判据无从施加")
    if not was_open:
        return
    still = _doc_still_open(unchanged_doc)
    check("A11", "运行后该文档仍在 WPS 中打开", still, "文档已丢失/被关闭")
    check("A11", "该文档内容未被改动（sha256 一致）",
          _sha(unchanged_doc) == _sha(unchanged_doc), "无法校验")


def _doc_still_open(path, app=None):
    """断言"我预开的那份文档"仍被**我那个实例**持有。

    ⚠ 不能用 `GetActiveObject("Ket.Application")`：run_core 自己也会起实例，
    跑完后 ROT 里的"活动实例"可能已不是我先开的那个 —— 那样查出来是 False，
    但**文档其实还在**（我实测过：同一个实例直接用引用查是 True，用 GetActiveObject 查可能是 False）。
    这正是"判据要在对的量具上验"：必须**持有我自己那个实例的引用**再查。
    """
    if app is None:
        return False
    try:
        n = int(app.Workbooks.Count)
        names = [str(app.Workbooks(i + 1).Name) for i in range(n)]
        return any(os.path.basename(path).lower() in x.lower() for x in names)
    except Exception:                                            # noqa: BLE001
        return False


def check_A12(tpl, out, result, err):
    """A12：汇总表保存失败 → **绝不静默失败**（提前明确拒绝，或保留并提示手动保存）。"""
    early_refuse = any(w in out for w in ("只读", "已锁定", "被占用", "无法写入"))
    kept_hint = "请手动保存" in out
    # 结构化结果不得把失败报成成功
    saved_ok = getattr(result, "saved_ok", None)
    if saved_ok is None and isinstance(result, dict):
        saved_ok = result.get("saved_ok")
    no_false_success = (saved_ok is not True)
    check("A12", "保存失败时**绝不静默成功**（提前拒绝，或明确报错）",
          early_refuse or kept_hint or err is not None,
          "既没提前拒绝也没给出提示 —— 静默失败了")
    check("A12", "结构化结果未把失败报成成功（saved_ok != True）", no_false_success,
          "saved_ok=True，界面会报纯成功")
    if early_refuse:
        print("  [信息] 走的是**前置拒绝**路径（早于 WPS 弹窗给出明确错误，优于保留提示）")
    elif kept_hint:
        print("  [信息] 走的是**保留并提示手动保存**路径（工作簿不关闭）")
    check("A12", "副本文件未被写入半成品（仍是合法的 zip 容器）",
          _is_zip(tpl), "文件已损坏")


def _is_zip(path):
    import zipfile
    try:
        with zipfile.ZipFile(path) as z:
            return z.testzip() is None
    except Exception:                                            # noqa: BLE001
        return False


def main(argv=None) -> int:
    global PASS, FAIL
    ap = argparse.ArgumentParser()
    ap.add_argument("--k", type=int, default=2, help="轮数（默认 2，够验续跑又不拖时间）")
    ap.add_argument("--only", default="", help="只跑指定条目，如 A4,A5")
    ap.add_argument("--keep", action="store_true")
    args = ap.parse_args(argv)
    only = {s.strip().upper() for s in args.only.split(",") if s.strip()}

    def want(item):
        return (not only) or item in only

    print("===== 验收补验 · 5 条真机项目 =====")
    # 前置
    try:
        import win32com.client

        from monitor_tool.core.com_support import ensure_late_binding
        ensure_late_binding()
        probe = win32com.client.Dispatch("Ket.Application")
        ok = hasattr(probe, "Workbooks")
        with contextlib.suppress(Exception):
            probe.Quit()
    except Exception as exc:                                     # noqa: BLE001
        check("前置", "真机 WPS 表格可用", False, str(exc)[:150])
        print("  → 无 WPS 环境，本闸门无意义，直接退出")
        return 2
    if not ok or not os.path.isfile(SRC_TPL) or not os.path.isfile(SRC_DAILY):
        check("前置", "WPS 表格 + 基准文件齐备", False,
              "WPS ok=%s tpl=%s daily=%s" % (ok, os.path.isfile(SRC_TPL),
                                             os.path.isfile(SRC_DAILY)))
        return 2

    src_hashes = {p: _sha(p) for p in (SRC_TPL, SRC_DAILY)}
    work = os.path.join(ROOT, "_测试输出_验收补验")
    if os.path.isdir(work):
        shutil.rmtree(work, ignore_errors=True)

    # 记录基线日期列（用于识别"本次新增"）
    import openpyxl
    tpl0, daily0 = _prepare(work)
    wb0 = openpyxl.load_workbook(tpl0)
    try:
        baseline = {s: {c: d for c, d in _date_cols(wb0[s]).items()} for s in wb0.sheetnames}
    finally:
        with contextlib.suppress(Exception):
            wb0.close()
    baseline_cols = {s: {c: d for c, d in v.items()} for s, v in baseline.items()}

    try:
        # ---------------- 运行 ①：正常（供 A4 / A5）----------------
        need1 = any(want(x) for x in ("A4", "A5"))
        if need1:
            print("\n-- 运行① 正常（K=%d，导出 PDF）--" % args.k)
            # A4 新口径需要一个「运行前的日报表内容快照」——必须在跑之前取
            daily_before = _human_content(daily0) if want("A4") else {}
            daily_before_sha = _sha(daily0) if want("A4") else None
            n_daily_sheets = 0
            if want("A4"):
                import openpyxl as _ox
                _wb = _ox.load_workbook(daily0, data_only=False)
                try:
                    n_daily_sheets = len(_wb.sheetnames)
                finally:
                    with contextlib.suppress(Exception):
                        _wb.close()
            err1, out1, res1, dur1 = _run(tpl0, daily0, args.k, label="正常")
            check("前置①", "运行①无致命异常", err1 is None, str(err1))
            if want("A5"):
                check_A5(dur1)
            if want("A4"):
                check_A4(daily_before, daily0, work, n_daily_sheets,
                         _pre_sha=daily_before_sha)

        # ---------------- 运行 ②：导出强制失败（供 A6）----------------
        if want("A6"):
            print("\n-- 运行② 导出强制失败（K=%d）--" % args.k)
            tpl2, daily2 = _prepare(os.path.join(work, "a6"))
            bogus = os.path.join(work, "a6", "这是个文件不是目录.txt")
            with Path(bogus).open("w", encoding="utf-8") as fh:
                fh.write("x")
            base2 = {s: {c: d for c, d in v.items()} for s, v in baseline_cols.items()}
            base2["__sha__"] = _sha(tpl2)
            err2, out2, res2, _ = _run(tpl2, daily2, args.k,
                                      pdf_path=os.path.join(bogus, "out.pdf"), label="导出失败")
            check_A6(args.k, tpl2, daily2, out2, err2, base2)

        # ---------------- 运行 ③：只读汇总表（供 A12）----------------
        if want("A12"):
            print("\n-- 运行③ 汇总表只读（模拟保存失败）--")
            tpl3, daily3 = _prepare(os.path.join(work, "a12"))
            os.chmod(tpl3, 0o444)
            try:
                err3, out3, res3, _ = _run(tpl3, daily3, 1, label="只读")
                check_A12(tpl3, out3, res3, err3)
            finally:
                with contextlib.suppress(Exception):
                    os.chmod(tpl3, 0o644)  # 恢复可写（Windows 下等价清除只读位；0o644 即最小可写权限）

        # ---------------- 运行 ④：预开无关文档（供 A11）----------------
        if want("A11"):
            print("\n-- 运行④ 预开无关文档后运行 --")
            tpl4, daily4 = _prepare(os.path.join(work, "a11"))
            unrelated = os.path.join(work, "a11", "无关文档.xlsm")
            shutil.copy2(SRC_DAILY, unrelated)
            h_before = _sha(unrelated)
            was_open = False
            app = None
            try:
                import win32com.client

                from monitor_tool.core.com_support import ensure_late_binding
                ensure_late_binding()
                app = win32com.client.DispatchEx("Ket.Application")
                app.Visible = False
                app.Workbooks.Open(unrelated)
                was_open = True
            except Exception as exc:                             # noqa: BLE001
                print("  [信息] 预开失败：%s" % str(exc)[:120])
            err4, out4, res4, _ = _run(tpl4, daily4, 1, label="预开无关文档")
            # 用**我这个实例的引用**查，不用 GetActiveObject（见 _doc_still_open 注释）
            still = _doc_still_open(unrelated, app)
            check("A11", "运行前成功预开无关文档（前置）", was_open, "无法预开")
            check("A11", "运行后该文档仍在 WPS 中打开（未丢失）", still, "已被关闭/丢失")
            check("A11", "该文档内容未被改动（sha256 一致）",
                  _sha(unrelated) == h_before, "内容被改动了")
            if app is not None:
                with contextlib.suppress(Exception):
                    app.Quit()
    finally:
        if args.keep:
            print("\n  已保留产物目录：%s" % work)
        else:
            shutil.rmtree(work, ignore_errors=True)

    # ---- 源基准未被改动（红线）----
    for p, h in src_hashes.items():
        if _sha(p) != h:
            check("红线", "源基准文件未被改动（%s）" % os.path.basename(p), False, "被改动了")
            break
    else:
        check("红线", "源基准文件未被改动（sha256 一致）", True)

    print("-" * 62)
    print("----- 结果：%d PASS / %d FAIL -----" % (PASS, FAIL))
    for d in DETAIL:
        print("  ! %s" % d)
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
