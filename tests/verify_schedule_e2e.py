# -*- coding: utf-8 -*-
"""真实 WPS COM 端到端：**定时执行调度触发链**（W2-6 · F-2）。

证明什么
--------
单元/契约层（``web/backend/tests/test_schedule.py``）用注入时钟与假 create 证明了
调度语义（到点/同日幂等/忙跳过/补跑），但**没有真实 WPS**：「调度器到点 ⇒ 经
``services.tasks.create_task`` 建真实任务（engine=com）⇒ 真机跑通产出报表」这条
**触发链与手动建任务等价**只有本 E2E 能证。它同时守住「不破坏既有真机流程」：
调度复用 create_task ⇒ 继承忙闸 / 允许根 / 参数清洗，不另开一条写 WPS 的路。

做法（测试钩子强制触发，不真等到 HH:MM）
--------------------------------------
* 夹具用 ``_e2e_fixture.make_pair(repoint=True)`` 造**唯一命名**副本并重定向日报表
  外链（链接兼容的 ``_测试基准`` 对）⇒ 不撞同名红线、PDF 封面内容级判据不假红。
* ``config.TEMPLATE_DIRS`` 指向副本工作目录 ⇒ ``resolve_template`` 扫得到、
  ``pathguard`` 允许根覆盖 dailyPath；PDF 落隔离 ``REPORTS_DIR``（输出允许根）。
* ``create_app(wps_mode="com")`` 起真实引擎；把 ``ctx["scheduler"]`` 换成
  ``Scheduler(ctx, tick=1.0)``（**仅缩短 tick 间隔**的测试钩子，类/reload/maybe_fire/
  _fire_create 全走生产代码），schedule.time="00:00"（当日早已到点 ⇒ 补跑语义）。
* 等 tick 真的 firing 建出任务 ⇒ 等任务终态 ⇒ 断言报表产出与调度留痕。

断言清单
--------
1. 调度留痕：lastFiredDate=今天、lastTaskId=该任务、lastError=None；
2. 任务 engine=com、simulated=False、标题为注入的「计划报表 · <今天>」；
3. 任务终态 succeeded（真实 WPS 跑通），且**只建了一个任务**；
4. 同日再 fire 一次 ⇒ already-fired（幂等，不建第二个）；
5. 隔离 REPORTS_DIR 产出 ≥1 份合法 PDF（%PDF- 头）；
6. 汇总表每启用表日期列 +1（rounds=1）、已保存、无残留独占锁；
7. 宏阶段墙钟在预算内（_e2e_budget 单源）。

纪律：开工前须 WPS 空闲；SafeWatchdog 只收尾本测试副本；结束 quiesce_wps 完全关 WPS。
退出码：0=ALL PASS，1=FAIL，2=环境不具备（缺 WPS/pywin32/夹具/宏未打补丁/venv）。

为什么需要「重执行到工程 venv」（2026-10-31 真机批次抓出的假红根因）
------------------------------------------------------------------
本套件是 E2E_SUITES 里**唯一在进程内 import flask app** 的（要在进程里直接拿
``ctx["scheduler"]`` / ``store`` 做细粒度断言，故不能像 ``verify_shell_real_machine``
那样把整个后端丢进子进程）。而真机批次用 ``sys.executable``（系统 ``py -3``）拉起
E2E 脚本 —— 那里装了 monitor_tool/win32com，**却没有 flask**（flask 只装在
``web/backend/.venv``，见 run_all_tests.py 对 A2 用例的同款说明）。⇒ 直接跑会得到
``ModuleNotFoundError: No module named 'flask'`` 的**假红**（与产品无关）。
⇒ 启动时若当前解释器缺 flask，就**重执行到工程 venv 解释器**（至多一次，哨兵
``_SCHED_E2E_REEXEC`` 防循环）；venv 缺失则**显式 SKIP(2)**，绝不静默假绿（铁律2）。
"""
# 控制台编码兜底（与其它真机套件同口径）：cp936 打印 ⇒/✓ 会 UnicodeEncodeError
# ⇒ 崩与判红不可分。只把不可编码字符降级为替换符。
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
import time
from pathlib import Path

_HERE = os.path.dirname(os.path.abspath(__file__))
_PARENT = os.path.dirname(_HERE)
_SRC = os.path.join(_PARENT, "src")
_BACKEND = os.path.join(_PARENT, "web", "backend")
for _p in (_PARENT, _SRC, _HERE, _BACKEND):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import _e2e_budget as e2e_budget  # noqa: E402
import _e2e_fixture as fx  # noqa: E402

from monitor_tool.core import sampling_wiring as sw  # noqa: E402  日期序列号单源(N12)
from monitor_tool.core.com_support import ensure_late_binding  # noqa: E402

ensure_late_binding()

BASE = os.path.join(_PARENT, "data", "fixtures", "_测试基准")
SRC_TPL = os.path.join(BASE, "汇总表.xlsm")
SRC_DAILY = os.path.join(BASE, "日报表.xlsm")
ANCHOR = "点号"
SCAN_CAP = 600
TERMINAL = ("succeeded", "failed", "cancelled")


def log(msg):
    """带 flush 的打印（真机批次日志要能实时看到进度）。"""
    print(msg, flush=True)


def _ensure_venv():
    """当前解释器缺 flask 时重执行到工程 venv（flask 只装在那里）。

    返回 ``None`` = 已就绪（flask 可导入，继续在本进程跑）；返回 ``2`` = 环境
    不具备（venv 缺失 / 重执行后仍缺 flask）⇒ 调用方据此 SKIP，绝不静默假绿。
    重执行成功时本函数**不返回**（子进程接管，父进程透传其退出码）。

    哨兵 ``_SCHED_E2E_REEXEC=1`` 保证至多重执行一次：venv 若损坏（仍缺 flask），
    子进程不会再 exec，而是走 SKIP(2) 分支 ⇒ 不会无限自我拉起。
    """
    try:
        import flask  # noqa: F401 - 可用性探测：导入成功即判据
        return None
    except Exception:  # noqa: BLE001 - 缺 flask 正是本函数要兜的情形
        pass
    if os.environ.get("_SCHED_E2E_REEXEC") == "1":
        log("SKIP: 重执行到工程 venv 后仍缺 flask（venv 损坏？）")
        return 2
    venv_py = os.path.join(_BACKEND, ".venv", "Scripts", "python.exe")
    if not os.path.isfile(venv_py):
        log("SKIP: 工程 venv 缺失：%s（flask 只装在那里）" % venv_py)
        return 2
    import subprocess
    log("… 当前解释器（%s）缺 flask ⇒ 重执行到工程 venv：%s" % (sys.executable, venv_py))
    env = dict(os.environ, _SCHED_E2E_REEXEC="1", PYTHONIOENCODING="utf-8")
    proc = subprocess.run([venv_py, "-u", os.path.abspath(__file__), *sys.argv[1:]], env=env)
    return proc.returncode


def is_date_cell(v):
    """第 1 行某格是否日期表头（区间用 sampling_wiring 单源，N12）。"""
    if isinstance(v, datetime.datetime):
        return True
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return sw.DATE_SERIAL_MIN < float(v) < sw.DATE_SERIAL_MAX
    return False


def scan_row1(ws):
    """扫描第 1 行，返回 (日期列索引列表, 分析区首列)。"""
    dates, anchor = [], None
    for c in range(1, min(ws.max_column, SCAN_CAP) + 1):
        v = ws.cell(row=1, column=c).value
        if v is None:
            continue
        if is_date_cell(v):
            dates.append(c)
        elif anchor is None and str(v).strip() == ANCHOR and dates:
            anchor = c
    return dates, anchor


def main():
    """跑一遍「调度到点 ⇒ 真实建任务 ⇒ 真机产出报表」并逐条断言。"""
    _rc = _ensure_venv()                 # 缺 flask ⇒ 重执行到 venv（或 SKIP 2）
    if _rc is not None:
        return _rc
    for src in (SRC_TPL, SRC_DAILY):
        if not os.path.exists(src):
            log("SKIP: 缺少基准文件 %s" % src)
            return 2
    try:
        import openpyxl  # noqa: F401
        import win32com.client  # noqa: F401

        from monitor_tool.core.macro_patch import _verify_template_macro
        from monitor_tool.core.template_recog import detect_data_sheets
    except Exception as e:  # noqa: BLE001 - 环境缺失显式 SKIP
        log("SKIP: 环境不具备（%s）" % e)
        return 2

    _rep = _verify_template_macro(SRC_TPL)
    if not _rep.get("patched"):
        log("SKIP: 基准模板未打当前权威补丁（先跑 tools/template_macro.py）")
        return 2

    # 隔离数据目录（必须在 import app.config 之前设环境变量）。
    data_dir = tempfile.mkdtemp(prefix="%sscheddata_" % fx.WORKDIR_PREFIX)
    os.environ["MONITOR_WEB_DATA"] = data_dir

    from app.scheduler import Scheduler, clean_schedule  # noqa: E402

    from app import config as app_config
    from app import create_app  # noqa: E402

    pair = fx.make_pair(SRC_TPL, SRC_DAILY, "schedule_e2e", repoint=True)
    log("工作副本：%s" % pair.work)
    if not pair.aligned:
        log("SKIP: 日报表外链未对齐本次副本（%s）⇒ 内容级判据会假红" % pair.bad_links)
        return 2
    # 让 resolve_template / pathguard 都认得副本目录。
    app_config.TEMPLATE_DIRS = [Path(pair.work)]

    import openpyxl
    wb0 = openpyxl.load_workbook(pair.tpl, read_only=True, data_only=False)
    sheets = detect_data_sheets(wb0)
    pre = {nm: scan_row1(wb0[nm]) for nm in sheets}
    wb0.close()
    log("监测表 %d 张：%s" % (len(sheets), sheets))

    app = create_app(store_path=Path(data_dir) / "store.json", wps_mode="com")
    ctx = app.extensions["monitor"]
    engine = ctx["engine"]
    if engine.mode != "com" or not engine.available:
        log("SKIP: 真实 WPS 不可用（mode=%s available=%s：%s）"
            % (engine.mode, engine.available, engine.reason))
        return 2
    store = ctx["store"]
    reports_dir = Path(app_config.REPORTS_DIR)
    reports_dir.mkdir(parents=True, exist_ok=True)

    tpls = [t for t in app_config.find_templates() if t["path"] == pair.tpl]
    if not tpls:
        log("SKIP: resolve_template 扫不到副本汇总表")
        return 2
    tid_tpl = tpls[0]["id"]

    # 与 HTTP PATCH 同一条校验链：clean_schedule → patch_settings → reload。
    raw = {"enabled": True, "time": "00:00", "task": {
        "templateId": tid_tpl, "rounds": 1, "exportPdf": True,
        "dailyPath": pair.daily, "pdfPath": str(reports_dir / "sched_e2e.pdf"),
        "pdfAppendDate": True,
    }}
    sched_cfg, err = clean_schedule(raw, base=store.settings().get("schedule"))
    if err:
        log("FAIL: clean_schedule 拒绝合法配置 -> %s" % err)
        return 1
    store.patch_settings({"schedule": sched_cfg})

    from _wps_quiesce import SafeWatchdog, quiesce_wps, wps_pids
    before_pids = wps_pids()
    wd = SafeWatchdog(
        600, owned_paths=[pair.tpl, pair.daily],
        owned_pids=lambda: wps_pids() - before_pids,
        markers=[os.path.basename(pair.tpl), os.path.basename(pair.daily)],
        log=log,
    )
    wd.start()

    # 测试钩子：仅缩短 tick 间隔，其余全走生产 Scheduler。
    scheduler = Scheduler(ctx, tick=1.0)
    ctx["scheduler"] = scheduler
    scheduler.reload(store.settings())

    ok = True
    t_fire = time.time()
    task_id = None
    try:
        # 等 tick 真的 firing 建出任务（30s 上限）。
        deadline = time.time() + 30
        while time.time() < deadline:
            tasks = store.tasks()
            if tasks:
                task_id = tasks[0]["id"]
                break
            time.sleep(0.5)
        if not task_id:
            log("FAIL: 30s 内调度器未建出任务（schedule=%s）"
                % store.settings().get("schedule"))
            return 1
        log("调度已建任务：%s（耗时 %.1fs）" % (task_id, time.time() - t_fire))

        # 等任务终态（真实 WPS，300s 上限）。
        deadline = time.time() + 300
        status = None
        while time.time() < deadline:
            status = (store.task(task_id) or {}).get("status")
            if status in TERMINAL:
                break
            time.sleep(1)
        elapsed = time.time() - t_fire
        log("任务终态=%s，fire→终态 %.1fs" % (status, elapsed))

        budget_ok, budget_msg = e2e_budget.judge_macro_wall(elapsed, 1)
        log(("PASS  " if budget_ok else "FAIL  ") + budget_msg)
        ok = ok and budget_ok

        sch = store.settings().get("schedule") or {}
        today = datetime.date.today().isoformat()
        if sch.get("lastFiredDate") == today and sch.get("lastTaskId") == task_id \
                and not sch.get("lastError"):
            log("PASS  调度留痕：lastFiredDate=%s lastTaskId=%s lastError=None" % (today, task_id))
        else:
            log("FAIL  调度留痕不符 -> %s" % sch)
            ok = False

        task = store.task(task_id) or {}
        if task.get("engine") == "com" and not task.get("simulated"):
            log("PASS  任务走真实 COM（engine=com, simulated=False）")
        else:
            log("FAIL  任务引擎不符 -> engine=%s simulated=%s"
                % (task.get("engine"), task.get("simulated")))
            ok = False
        if (task.get("title") or "").startswith("计划报表"):
            log("PASS  标题为注入的「%s」" % task.get("title"))
        else:
            log("FAIL  标题未注入 -> %r" % task.get("title"))
            ok = False
        if status == "succeeded":
            log("PASS  任务 succeeded（真实 WPS 跑通）")
        else:
            log("FAIL  任务终态非 succeeded -> %s（result=%s）"
                % (status, (task.get("result") or {}).get("fatalErr")))
            ok = False

        # 同日幂等：再 fire 一次不得建第二个任务。
        again = scheduler.maybe_fire()
        n_tasks = len(store.tasks())
        if again.get("reason") == "already-fired" and n_tasks == 1:
            log("PASS  同日再 fire ⇒ already-fired，任务数仍为 1")
        else:
            log("FAIL  同日幂等失效 -> again=%s 任务数=%d" % (again, n_tasks))
            ok = False

        pdfs = sorted(p for p in reports_dir.glob("*.pdf"))
        bad = []
        for p in pdfs:
            with open(p, "rb") as fh:
                if not fh.read(8).startswith(b"%PDF-") or p.stat().st_size <= 5:
                    bad.append(p.name)
        if pdfs and not bad:
            log("PASS  产出 %d 份合法 PDF：%s" % (len(pdfs), [p.name for p in pdfs]))
        else:
            log("FAIL  PDF 产出不符 -> %s（坏=%s）" % ([p.name for p in pdfs], bad))
            ok = False

        wb1 = openpyxl.load_workbook(pair.tpl, read_only=True, data_only=False)
        bad_delta = []
        for nm in sheets:
            d0, _ = pre[nm]
            d1, _ = scan_row1(wb1[nm])
            if len(d1) - len(d0) != 1:
                bad_delta.append("%s(%d->%d,应+1)" % (nm, len(d0), len(d1)))
        wb1.close()
        if bad_delta:
            log("FAIL  日期列增量不符 -> %s" % bad_delta)
            ok = False
        else:
            log("PASS  每表日期列 +1（rounds=1）")
        for p, name in ((pair.tpl, "汇总表"), (pair.daily, "日报表")):
            try:
                with open(p, "r+b"):
                    pass
            except OSError as e:
                log("FAIL  %s 仍被占用 -> %s" % (name, e))
                ok = False
        if ok:
            log("PASS  工作簿无残留独占锁")
    finally:
        scheduler.stop()
        wd.stop()
        facts = quiesce_wps(paths=[pair.tpl, pair.daily], timeout=30)
        log("收尾 quiesce_wps：%s" % facts)
        if not facts.get("ok"):
            log("! 仍有残留 WPS（下一个真机用例可能撞车）")
        shutil.rmtree(data_dir, ignore_errors=True)

    if wd.triggered:
        log("! 看门狗已触发（处置事实见 logs/wps_watchdog_trace.jsonl）")
    print("==== 总判定: %s ====" % ("ALL PASS" if ok else "FAIL"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())