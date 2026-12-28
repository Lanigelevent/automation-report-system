# -*- coding: utf-8 -*-
"""Web 侧真机端到端：走 HTTP API 建任务 —— 逐轮 K=3 + 导出 PDF + 指定日报表。

用法：
  1) web/backend/.venv/Scripts/python.exe web/backend/run.py --port 8811 --wps com
  2) PYTHONPATH= py -3 tools/_verify_web_rounds.py
  （端口可用 WEB_E2E_BASE 覆盖）

这是用户明确要求的那条验证：「真机跑一次有日报表 + K=3 + 导出 PDF，
确认逐轮模式与 PDF 真正可用（此前 PDF 永远导不出）」。

与 tests/verify_rounds_e2e.py 的区别：那个直接驱动 run_core（桌面路径），
本脚本走 **Web API**（/api/tasks → engine → RunConfig），验证的是本轮新接的
runParams 链路真的把参数送到了引擎，而不是只把界面做出来了。

用完即删（脚本本身与本脚本产生的临时模板/数据目录）。
"""
# 控制台编码兜底（2026-07-20 多角色审查）：中文 Windows 控制台默认 cp936，
# 打印 ✓/✗/⇒ 这类字符会 UnicodeEncodeError ⇒ 守卫“崩”与“判红”不可分。
# 只把“无法编码”降级为替换符（**不改编码本身**，中文仍可读）。
try:
    import sys as _sys_c
    for _st_c in (_sys_c.stdout, _sys_c.stderr):
        getattr(_st_c, "reconfigure", lambda **_k: None)(errors="replace")
except Exception:  # noqa: BLE001 — 启动期兜底，失败不影响脚本本身
    pass

import json
import os
import shutil
import sys
import time
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # tools/ 的上一级
# SSRF 收口（§125 轮）：HTTP 出口统一走 netguard（scheme/host 白名单）；
# netguard 是纯 stdlib 模块，以顶层模块名导入（不触发 app/__init__ 的 Flask 装载）。
sys.path.insert(0, os.path.join(ROOT, "web", "backend", "app"))
from netguard import open_guarded  # noqa: E402

BASE = os.environ.get("WEB_E2E_BASE", "http://127.0.0.1:8811")
FIX = os.path.join(ROOT, "data", "fixtures", "_测试基准")
TPL_NAME = "联调汇总表.xlsm"
DAILY_NAME = "联调日报表.xlsm"
DATA_DIR = r"C:\tmp\web_e2e"


def call(path, payload=None, method=None):
    url = BASE + path
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(
        url, data=data,
        headers={"Content-Type": "application/json"},
        method=method or ("POST" if data is not None else "GET"))
    try:
        with open_guarded(req, timeout=60) as r:  # mimosa-ignore ssrf base 是本机自起后端（WEB_E2E_BASE 默认 127.0.0.1，netguard 校验）
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")
        try:
            return e.code, json.loads(body)
        except Exception:                                      # noqa: BLE001
            return e.code, {"raw": body[:300]}


def main():
    # 1) 准备模板对（用独立文件名，不动 data/ 下已有的那份）
    src_tpl = os.path.join(FIX, "汇总表.xlsm")
    src_daily = os.path.join(FIX, "日报表.xlsm")
    tpl = os.path.join(ROOT, "data", TPL_NAME)
    daily = os.path.join(ROOT, "data", DAILY_NAME)
    shutil.copy2(src_tpl, tpl)
    shutil.copy2(src_daily, daily)
    print("模板对已就位：\n  %s\n  %s" % (tpl, daily))

    # 2) 找到这两个模板（kind=summary / daily）
    st, body = call("/api/templates?kind=summary")
    cand = [t for t in body["data"]["items"] if t["file"] == TPL_NAME]
    if not cand:
        print("FAIL  未在 summary 候选中找到 %s：%s"
              % (TPL_NAME, [t["file"] for t in body["data"]["items"]]))
        return 1
    tpl_id = cand[0]["id"]

    st, body = call("/api/templates?kind=daily")
    dcand = [t for t in body["data"]["items"] if t["file"] == DAILY_NAME]
    if not dcand:
        print("FAIL  未在 daily 候选中找到 %s：%s"
              % (DAILY_NAME, [t["file"] for t in body["data"]["items"]]))
        return 1
    print("templateId=%s  dailyPath=%s" % (tpl_id, daily))

    # 3) 建一个数据批次（run_core 不消费批次内容，Web 侧只用它做归属）
    st, body = call("/api/datasets", {"name": "联调批次.xlsm", "points": 3})
    if st not in (200, 201):
        print("FAIL  建批次失败：%s" % body)
        return 1
    ds_id = body["data"]["id"]

    # 4) 建任务：K=3 + 导出 PDF + 指定日报表（这就是本轮新接的参数）
    st, body = call("/api/tasks", {
        "datasetId": ds_id,
        "templateId": tpl_id,
        "title": "联调 · 逐轮K3+PDF",
        "rounds": 3,
        "exportPdf": True,
        "pdfMode": "com",
        "recalcMode": "full",
        "sleepScale": 1.0,
        "macro": "一键合并执行",
        "dailyPath": daily,
        "pdfAppendDate": True,
    })
    if st != 202:
        print("FAIL  建任务失败（HTTP %s）：%s" % (st, body))
        return 1
    task = body["data"]
    tid = task["id"]
    rp = task.get("runParams") or {}
    print("任务已建：%s  runParams.rounds=%r exportPdf=%r dailyPath=%r"
          % (tid, rp.get("rounds"), rp.get("exportPdf"), bool(rp.get("dailyPath"))))

    # 5) 等收敛
    deadline = time.time() + 600
    last = None
    while time.time() < deadline:
        st, body = call("/api/tasks/" + tid)
        if st != 200:
            print("FAIL  查询任务失败：%s" % body)
            return 1
        t = body["data"]
        cur = (t.get("status"), t.get("stageIndex"), t.get("progress"))
        if cur != last:
            print("  [%s] 阶段 %s 进度 %s%%" % (cur[0], cur[1], cur[2]))
            last = cur
        if t.get("status") in ("succeeded", "failed", "cancelled"):
            break
        time.sleep(3)
    else:
        print("FAIL  任务未在 600s 内收敛")
        return 1

    t = body["data"]
    print("\n=== 终态：%s ===" % t.get("status"))
    res = t.get("result") or {}
    print("摘要：%s" % (res.get("summary") or ""))
    for k in ("mode", "roundsRequested", "roundsDone", "pdfExported", "pdfSkipped", "pdfPath"):
        if k in res:
            print("  %-16s = %r" % (k, res[k]))

    files = t.get("files") or []
    print("登记产物 %d 项：" % len(files))
    pdfs = []
    for f in files:
        p = f.get("path")
        print("  %-10s %s  exists=%s" % (f.get("kind"), p, os.path.exists(p) if p else None))
        if p and str(p).lower().endswith(".pdf"):
            pdfs.append(p)

    print("\n=== 判定 ===")
    ok = True
    if t.get("status") != "succeeded":
        print("FAIL  任务未 succeeded")
        ok = False
    if res.get("mode") != "rounds":
        print("FAIL  未进入逐轮模式（mode=%r）" % res.get("mode"))
        ok = False
    if (res.get("roundsDone") or 0) < 3:
        print("FAIL  实际完成轮数不足：%r" % res.get("roundsDone"))
        ok = False
    if not pdfs:
        print("FAIL  没有产出任何 PDF")
        ok = False
    else:
        missing = [p for p in pdfs if not os.path.exists(p)]
        if missing:
            print("FAIL  登记的 PDF 不存在：%s" % missing)
            ok = False
        else:
            print("PDF 实产 %d 份，全部真实存在：%s" % (len(pdfs), [os.path.basename(p) for p in pdfs]))
    print("结果：%s" % ("PASS" if ok else "FAIL"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
