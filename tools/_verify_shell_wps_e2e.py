# -*- coding: utf-8 -*-
"""A2 桌面外壳 → 真机 WPS 端到端闸门。

补的是一个**别的闸门都覆盖不到**的集成面：

    WebView 界面点「生成报表」 → POST /api/tasks → engine.TaskRuntime 线程
    → engine._run_com → 既有 run_core(RunConfig) → 驱动 WPS 打开汇总表
    → 跑 JSA 宏追加日期列 → 落盘 → 事件流回报

为什么必须单独有它（2026-09-17 的实证）：
  · 主套件 42 + 真机 E2E 5 + PACK 1 **全绿**，但外壳这条链路**根本跑不通** ——
    因为它跑在自己的线程上，而该线程没做 `CoInitialize`，真实 COM 分支直接报
    `CO_E_NOTINITIALIZED（尚未调用 CoInitialize）`，2 秒即失败。
    `--with-e2e` 那 5 个套件验的是**业务链路**（脚本直调 run_core，线程已初始化），
    与外壳链路是两个不同的集成面。
  · 反过来，A2 的 `--selftest` 只验"界面渲染出来了"，Web UI 门禁只验"样式与可访问性"，
    两者都不会去点一次「生成报表」。**界面能开 ≠ 业务能跑**。

⚠ 前置自检（本脚本的 D1）：先确认 `engine.mode == 'com'`。
若后端因 WPS 不可达而悄悄退化成 simulated，任务照样 succeed，但那是**沙箱模拟**跑出来的 ——
正是本项目最忌讳的假绿。所以这一步必须先断言，不通过就直接退出。

用法
----
  # 1) 以真实 WPS 模式起后端（venv 解释器）
  MONITOR_WEB_PORT=8782 web/backend/.venv/Scripts/python web/backend/run.py --port 8782 --wps com
  # 2) 跑本闸门
  PYTHONPATH= py -3 tools/_verify_shell_wps_e2e.py --base http://127.0.0.1:8782
  # 可选：跑完删掉受测副本（默认保留，便于反复复跑）
  PYTHONPATH= py -3 tools/_verify_shell_wps_e2e.py --clean

退出码：0 = 全过；1 = 有 FAIL；2 = 前置不满足（后端不可达）。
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
import hashlib
import json
import os
import re
import shutil
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# SSRF 收口（§125 轮）：本仓 HTTP 出口统一走 netguard（scheme/host 白名单）。
# netguard 是纯 stdlib 模块，直接把 app 包目录插进 path、以顶层模块名导入
# （不触发 app/__init__ 的 Flask 装载）。
sys.path.insert(0, os.path.join(_ROOT, "web", "backend", "app"))
from netguard import open_guarded  # noqa: E402

TEMPLATE_SRC = os.path.join(_ROOT, "data", "templates", "模板.xlsm")
# 受测副本必须落在后端**扫得到的目录**里。源码头下是 PROJECT_ROOT/data（非递归扫描）；
# 打包后的 exe 则扫「exe 所在目录 + exe/data + exe/archive」，故必须支持 --template-dir。
TEMPLATE_DST_NAME = "汇总表_外壳E2E.xlsm"

PASS, FAIL, DETAIL = 0, 0, []


def check(desc, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("  PASS  %s" % desc)
    else:
        FAIL += 1
        print("  FAIL  %s  -> %s" % (desc, detail))
        DETAIL.append("%s -> %s" % (desc, detail))


def req(base, path, method="GET", payload=None, timeout=30):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    r = urllib.request.Request(base + path, method=method, data=data,
                               headers={"Content-Type": "application/json"})
    with open_guarded(r, timeout=timeout) as resp:  # mimosa-ignore ssrf base 是本机自起后端（--base 默认 127.0.0.1，netguard 校验 scheme/host）
        return json.loads(resp.read().decode("utf-8"))


def sha(path):
    return hashlib.sha256(open(path, "rb").read()).hexdigest()


def date_headers(path):
    """用 openpyxl 独立读回"日期/期数"表头，不采信 run_core 的自述。"""
    import openpyxl
    wb = openpyxl.load_workbook(path, read_only=True, data_only=False)
    out = []
    try:
        for ws in wb.worksheets:
            row = next(ws.iter_rows(min_row=1, max_row=3, values_only=True), None)
            if not row:
                continue
            hits = [c for c in row if c is not None and ("日期" in str(c) or "期数" in str(c))]
            if hits:
                out.append((ws.title, len(hits)))
    finally:
        wb.close()
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="A2 外壳 → 真机 WPS 端到端闸门")
    ap.add_argument("--base", default="http://127.0.0.1:8782")
    ap.add_argument("--timeout", type=float, default=300.0)
    ap.add_argument("--rounds", type=int, default=1)
    ap.add_argument("--pdf", action="store_true", help="顺带验 PDF 导出（更慢）")
    ap.add_argument("--daily", default=None,
                    help="日报表 .xlsm 绝对路径；给了它 + --rounds>1 + --pdf 才会真正进入"
                         "**逐轮模式**（FR-05 前置：K≥2 且勾选导出且日报表可用）。"
                         "不给则引擎正确降级为单趟，D7c 会跳过并标注。")
    ap.add_argument("--template-dir", default=os.path.join(_ROOT, "data"),
                    help="受测副本落盘的目录，必须是后端扫得到的（源码=data；exe=exe 所在目录）")
    ap.add_argument("--clean", action="store_true", help="跑完删除受测副本")
    ap.add_argument("--reuse-fixture", action="store_true",
                    help="复用既有受测副本（**默认不复用**：每次从基准模板重建）。"
                         "副本只在首次创建意味着状态跨轮累积（日期逐轮推进、开关写回留存），"
                         "会让复跑结论不可比——排查「既有红 vs 本次引入」时必须先排除它。")
    args = ap.parse_args(argv)

    print("===== A2 外壳 → 真机 WPS 端到端 =====")
    try:
        open_guarded(args.base + "/api/health", timeout=5).read()  # mimosa-ignore ssrf 本机自起后端（netguard 校验）
    except Exception as exc:  # noqa: BLE001
        print("  !! 后端不可达（%s）" % exc)
        print("     请先：MONITOR_WEB_PORT=8782 web/backend/.venv/Scripts/python"
              " web/backend/run.py --port 8782 --wps com")
        return 2

    template_dst = os.path.join(args.template_dir, TEMPLATE_DST_NAME)
    if not os.path.isfile(TEMPLATE_SRC):
        print("  !! 缺少模板源文件：%s" % TEMPLATE_SRC)
        return 2
    os.makedirs(args.template_dir, exist_ok=True)
    # 【§123 轮 · P2-5 预防层】副本落在 dist/ 里 ⇒ 写盘前的自动备份就落在
    # ``dist/backups/``（**用户汇总表内容**），和交付 exe 躺一起 —— 实测真出过
    # 5 份 .xlsm 常驻交付目录。打包后的 exe 只扫「exe 所在目录」，所以指向 dist
    # 是**合法用法**，不能禁；这里只把后果说清，并交给 E9b 卫生守卫兜底。
    _td_abs = os.path.abspath(args.template_dir)
    if _td_abs == os.path.join(_ROOT, "dist") or _td_abs.startswith(
            os.path.join(_ROOT, "dist", "")):
        print("  ⚠ 受测副本落在交付目录（dist/）内：跑完请核 "
              "``tools/_verify_dist_hygiene.py --quarantine --apply``，"
              "否则自动备份/日志会与交付 exe 同处一个目录（业务数据随目录外发）。")
    if args.reuse_fixture and os.path.isfile(template_dst):
        print("  复用既有受测副本（--reuse-fixture）：%s" % template_dst)
    else:
        # 【2026-10-10 修正】此前是 `if not isfile: copy`，副本只建一次、之后跨轮复用，
        # 状态逐轮累积（日期推进、开关写回留存）→ 复跑结论不可比。默认改为每次重建，
        # 使本闸门幂等；确需累积态（如验「连续多轮推进」）再显式 --reuse-fixture。
        shutil.copy2(TEMPLATE_SRC, template_dst)
        print("  已准备受测副本（自基准模板重建）：%s" % template_dst)
    before_sha, before_mtime = sha(template_dst), os.path.getmtime(template_dst)
    print("  受测表：%s（执行前 sha=%s）" % (template_dst, before_sha[:24]))

    # ---------- D1 前置自检：引擎必须真的是 COM ----------
    info = req(args.base, "/api/system/info")["data"]
    eng = info.get("engine") or {}
    print("  引擎：mode=%s available=%s version=%s" % (eng.get("mode"), eng.get("available"), eng.get("version")))
    print("        依据：%s" % eng.get("reason"))
    check("D1 执行引擎确为真实 COM（不是沙箱模拟）", eng.get("mode") == "com",
          "mode=%r —— 若为 simulated，后续结果不能当作真机证据" % eng.get("mode"))
    check("D2 engine.available 为真", bool(eng.get("available")), repr(eng.get("available")))
    if eng.get("mode") != "com":
        print("\n  !! 引擎不是 com，停止（否则会拿沙箱结果当真机结论）。")
        return 1

    # ---------- 模板必须能被后端扫到 ----------
    items = req(args.base, "/api/templates")["data"]["items"]
    target_name = os.path.basename(template_dst)
    mine = [t for t in items if t.get("file") == target_name or os.path.basename(t.get("path", "")) == target_name]
    check("D3 后端扫到受测汇总表", bool(mine),
          "扫描到 %s" % [t.get("file") for t in items][:5])
    if not mine:
        return 1
    tpl_id = mine[0]["id"]

    # ---------- 建数据集 + 建任务 ----------
    stamp = time.strftime("%H%M%S")
    ds_id = req(args.base, "/api/datasets", "POST",
                {"name": "外壳E2E_%s.xlsm" % stamp, "sizeMb": 1.0,
                 "points": 12, "period": "E2E"})["data"]["id"]
    _payload = {"datasetId": ds_id, "templateId": tpl_id,
                "title": "外壳E2E %s" % stamp, "rounds": args.rounds,
                "exportPdf": bool(args.pdf)}
    if args.daily:
        # ⚠ dailyPath 必须放**顶层**：后端 create_task 是 `_clean_run_params(body)` ——
        #   直接吃整个 body，不是 `body["runParams"]`（2026-09-30 首次加此入参时放错层级，
        #   导致日报表没生效、仍报"未提供日报表工作簿"，已修正）。
        _payload["dailyPath"] = os.path.abspath(args.daily)
    try:
        task = req(args.base, "/api/tasks", "POST", _payload)["data"]
    except urllib.error.HTTPError as exc:
        # 2026-10-03 整改：此前 404（如 --daily 给了不存在的路径）会以裸 traceback 崩溃，
        # 绕过 PASS/FAIL 汇总格式。转为结构化 FAIL 后按既有早退约定返回。
        body = ""
        try:
            body = exc.read().decode("utf-8", "replace")[:200]
        except Exception:  # noqa: BLE001
            pass
        print("  FAIL  建任务被后端拒绝（HTTP %d）：%s" % (exc.code, body))
        print("        常见原因：--daily 指向的日报表不存在；templateId 未被后端扫到。")
        return 1
    tid = task["id"]
    print("  任务：%s（%s 轮，导出PDF=%s）" % (tid, args.rounds, bool(args.pdf)))

    # ---------- 轮询到终态 ----------
    deadline, t0, last, stages = time.time() + args.timeout, time.time(), {}, []
    while time.time() < deadline:
        time.sleep(2.0)
        last = req(args.base, "/api/tasks/" + tid)["data"]
        idx = last.get("stageIndex")
        if idx is not None and idx not in stages:
            stages.append(idx)
        if last.get("status") not in ("queued", "running"):
            break
    dur = time.time() - t0
    print("  终态：status=%s progress=%s 耗时=%.0fs 阶段推进=%s"
          % (last.get("status"), last.get("progress"), dur, stages))

    res = last.get("result") or {}
    check("D4 任务到达终态且 succeeded", last.get("status") == "succeeded",
          "status=%r fatalErr=%r" % (last.get("status"), (res.get("fatalErr") or "")[:160]))

    # 2026-10-03 起 macro_ok 在**两个分支都会置位**（逐轮分支已补，见 run_core._run_rounds
    # 中 `ctx.result.macro_ok = True`），故 D5 恢复为与模式无关的统一判据。
    # （此前逐轮下该字段恒 False、而日志却显示「宏执行：完成」，属字段与日志不一致，
    #   已在 src 侧根治，不再需要在判据侧按模式分叉。）
    check("D5 宏真的执行了（macroOk）", res.get("macroOk") is True,
          "macroOk=%r" % res.get("macroOk"))
    check("D6 工作簿真的保存了（savedOk）", res.get("savedOk") is True, "savedOk=%r" % res.get("savedOk"))

    # appendedDates 的**设计口径**（2026-09-17 实测纠偏，勿再写成"必须非空"）：
    #   · 逐轮模式（rounds>1）：每轮宏返回的日期累积进该字段；
    #   · 单趟批量追加（rounds==1）：走另一分支，该字段本就为空，
    #     追加结果由「回读对账」那行 summary 体现。
    # 我第一版断言直接要求非空 → 单趟模式恒假红。真正通用的判据是
    # 「非零追加」+「回读对账拿到日期」这两条与模式无关的证据。
    check("D7 非零追加（zeroAppend=False）", res.get("zeroAppend") is False,
          "zeroAppend=%r appendedDates=%r" % (res.get("zeroAppend"), res.get("appendedDates")))
    # D7b（2026-10-03 判别力整改）：此前只断言 summary 中「存在含『回读对账』字样的行」，
    # 而回读失败的三类行 —— 「! 回读对账未完成」「回读对账：未识别到监测表」
    # 「! 对账不一致」—— **全都含这四个字**，即回读明确报失败时本断言照样 PASS，
    # 恰好放过回读功能专为抓取的静默漏写场景。现改为：
    #   ① 必须出现「成功且带日期」的对账行（表数 + YYYY-MM-DD 表头）；
    #   ② 且不得出现任何异常行。两者同时成立才算过。
    _summary = res.get("summary") or []
    rb_ok = [l for l in _summary
             if re.search(r"回读对账：\d+ 张监测表，最末日期表头 \d{4}-\d{2}-\d{2}", l)]
    rb_bad = [l for l in _summary
              if ("对账不一致" in l or "回读对账未完成" in l or "未识别到监测表" in l)]
    check("D7b 回读对账拿到了日期（独立于执行方自述）",
          bool(rb_ok) and not rb_bad,
          "成功行=%r 异常行=%r" % (rb_ok[:1], rb_bad[:1]))
    if args.rounds > 1:
        # 逐轮模式的真实前置（FR-05）：K≥2 **且** 勾选 PDF 导出 **且** 日报表可用。
        # 若日报表不可用，引擎会正确降级为单趟批量追加 —— 此时 appendedDates 本就为空
        # （正是上方 09-17 纠偏注释所说的情况），直接断言非空**必然假红**
        # （2026-09-30 真机首次跑出该假红：未提供日报表 → 执行模式=单趟 → D7c 红）。
        # 因此只在**确实进入逐轮模式**时才断言累积；否则显式标注「未验证，非通过」，
        # 绝不把"没跑到"粉饰成"通过"。
        mode_line = next((l for l in _summary if "执行模式" in l), "")
        if "逐轮" in mode_line:
            check("D7c 逐轮模式：appendedDates 已按轮累积", bool(res.get("appendedDates")),
                  "appendedDates=%r" % res.get("appendedDates"))
        else:
            # 走到这里 = 引擎按 FR-05 前置**正确降级**为单趟（--daily 未给 / 日报表不可用）。
            # 逐轮与日报表联动并非没验：--daily 入参已支持（2026-09-30 起，5910f0e），
            # 加上 E2E 套件「E2E 逐轮+PDF导出」真机覆盖（2026-09-30 实测 rc=0）。
            print("  【跳过】D7c：本次未进入逐轮模式（%s）—— 未验证，非通过；"
                  "逐轮与日报表联动由 E2E 套件「逐轮+PDF导出」真机覆盖"
                  % (mode_line.strip() or "执行模式行缺失"))

    check("D8 无致命错误", not res.get("fatalErr"), "fatalErr=%r" % res.get("fatalErr"))
    # D8b（2026-10-03 新增）：outcome 是 run_core 弹窗基调的派生属性（ok/zero/warn），
    # warn 压倒式覆盖「对账不一致 / 异常弹窗被确认 / PDF 失败 / 保存失败」——
    # 这些信号都**不置 fatal**，此前 D8 拦不住。健康真机跑（D7 已要求非零追加）
    # 应恒为 ok；对账不一致正是靠这条拦下（它走 warn 而非 fatal）。
    check("D8b 结果基调无告警（outcome 非 warn）", res.get("outcome") in ("ok", "zero"),
          "outcome=%r —— warn = 存在告警级信号（对账不一致/异常弹窗/导出或保存失败）"
          % res.get("outcome"))
    check("D9 任务标记为非模拟（真机执行）", last.get("simulated") is False,
          "simulated=%r" % last.get("simulated"))

    # ---------- 独立复核产物（不采信自述） ----------
    after_sha, after_mtime = sha(template_dst), os.path.getmtime(template_dst)
    print("  执行后 sha=%s（mtime %+.0fs）" % (after_sha[:24], after_mtime - before_mtime))
    check("D10 受测汇总表确实被改写（sha256 变化）", after_sha != before_sha,
          "两次 sha 相同 = 根本没写盘")
    try:
        cols = date_headers(template_dst)
        print("  日期/期数列：%s" % cols)
        check("D11 openpyxl 独立读回日期/期数列", bool(cols), "读到 %r" % (cols,))
    except Exception as exc:  # noqa: BLE001
        check("D11 openpyxl 独立读回日期/期数列", False, "打开失败：%s" % exc)

    # ---------- 产物真实性：登记即存在、能下载、缺失如实 404 ----------
    # 这一段是 2026-09-17 根因整改后新加的：旧实现会「虚构文件名 + 下载时凭空造文件」，
    # 界面列着一堆点不开的"输出文件"。只用 files 非空做断言是拦不住它的。
    files = last.get("files") or []
    missing = [f["name"] for f in files
               if f.get("path") and not os.path.isfile(f["path"])]
    check("D12 登记的每个产物都真实存在于磁盘（登记即存在）",
          bool(files) and not missing, "files=%d 缺失=%s" % (len(files), missing))

    dl_ok, dl_bad = [], []
    for f in files:
        url = "%s/api/tasks/%s/files/%s" % (args.base, tid, urllib.parse.quote(f["name"]))
        try:
            with open_guarded(url, timeout=30) as r:  # mimosa-ignore ssrf 本机自起后端（netguard 校验）
                body = r.read()
            (dl_ok if r.status == 200 and body else dl_bad).append(f["name"])
        except Exception as exc:  # noqa: BLE001
            dl_bad.append("%s(%s)" % (f["name"], exc))
    check("D13 每个登记产物都能下载到非空内容", len(dl_bad) == 0,
          "失败：%s" % dl_bad)

    try:
        # 只打本机 127.0.0.1；豁免已登记在 .mimosa/security-policy.json 的 network.egressExemptions
        urllib.request.urlopen(  # nosec B310
            "%s/api/tasks/%s/files/%s" % (args.base, tid, urllib.parse.quote("不存在.bin")),
            timeout=15)
        ok404 = False
    except urllib.error.HTTPError as exc:
        ok404 = exc.code == 404
    except Exception:  # noqa: BLE001
        ok404 = False
    check("D14 未登记的产物必须 404（不得凭空造文件）", ok404, "未返回 404")

    if args.pdf:
        # 本流程（上传原始数据 → 选汇总表 → 生成报表）里**没有日报表工作簿**，
        # 而 PDF 导出的前置条件正是它 —— 所以"不产 PDF"本身是合理的。
        # 要守的是**不许静默**：请求了 PDF 就必须给出可读原因（pdfSkipped），
        # 否则用户勾了导出、什么也没拿到、界面还说成功（2026-09-17 实测就是如此）。
        kinds = {f.get("kind") for f in files}
        if "doc" in kinds:
            check("D15 请求 PDF：已产出并登记 doc 产物", True)
        else:
            reason = (res.get("pdfSkipped") or "").strip()
            check("D15 请求 PDF 但未产出时，必须给出可读的跳过原因（不得静默）",
                  bool(reason), "pdfSkipped 为空 → 这就是『静默跳过』")
            if reason:
                print("       PDF 未产出，后端给出的原因：%s" % reason)

    for line in (res.get("summary") or [])[:5]:
        print("      · %s" % line)

    if args.clean:
        try:
            os.remove(template_dst)
            print("  已删除受测副本（--clean）")
        except OSError as exc:
            print("  !! 删除受测副本失败：%s" % exc)

    print()
    print("-" * 78)
    print("  结果：%d PASS / %d FAIL" % (PASS, FAIL))
    for d in DETAIL[:6]:
        print("   × %s" % d)
    print("-" * 78)
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
