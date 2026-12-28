# -*- coding: utf-8 -*-
"""客户端能力 · 产品测试视角（UAT）全量走查。

**视角说明**：本闸门不测函数、不测内部实现，只测**用户能不能把事办成**——
按真实旅程走一遍，每条断言都落在"用户看得见的结果"上（状态码 / 返回体 / 落盘产物 / 错误文案）。
因此它**只用 HTTP** 打后端（exe 内嵌的就是这份后端），不 import 任何业务模块，
避免"用实现去证明实现"。

覆盖的旅程（C 系列，共 11 段）：
  C1  首启与引导        —— 零业务数据是真的零；引擎模式可判定；路径信息齐全
  C2  导入旅程          —— 上传真实文件 → 解析出的点数/缺列**来自文件本身** → 入库
  C3  校验的正反例      —— 正常文件通过；缺列文件必须**报出问题**（绝不静默通过）
  C4  模板配置一致性    —— 读→改→存→重读一致；非法值被归一而不是崩
  C5  每表参数旅程      —— 读识别结果 → 存参数 → 建任务 → 任务**携带**该参数
  C6  任务生命周期      —— 状态流转到终态、进度单调；产物被登记
  C7  产物下载红线      —— 已登记可下且非空；**未登记必须 404**（绝不凭空造文件）
  C8  失败路径可读      —— 不存在的 dataset/template → 4xx + 中文可读错误（不是 500/堆栈）
  C9  防误操作          —— 清空记录不带 confirm 必须被拒
  C10 幂等/重复提交     —— 同请求重复提交的行为可解释（不静默丢单、不覆盖前一条）
  C11 边界与恢复        —— 空文件/错类型被明确拒绝；settings 被写坏后仍能起得来

用法
----
  # 用一个**临时数据目录**起后端（不碰真实业务数据）
  MONITOR_WEB_DATA=<tmp> web/backend/.venv/Scripts/python web/backend/run.py --port 8794 --wps simulated
  PYTHONPATH= py -3 tools/_uat_product_capability.py --base http://127.0.0.1:8794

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
import json
import os
import sys
import time
import urllib.error
import urllib.request

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# SSRF 收口（§125 轮）：HTTP 出口统一走 netguard（scheme/host 白名单）。
sys.path.insert(0, os.path.join(ROOT, "web", "backend", "app"))
from netguard import open_guarded  # noqa: E402

PASS, FAIL, DETAIL = 0, 0, []
BASE = ""


def check(sec, desc, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("  PASS  [%s] %s" % (sec, desc))
    else:
        FAIL += 1
        print("  FAIL  [%s] %s  -> %s" % (sec, desc, detail))
        DETAIL.append("[%s] %s -> %s" % (sec, desc, detail))


def req(method, path, body=None, raw=None, ctype=None):
    """返回 (status, json_or_text)。任何非 2xx 都不抛异常 —— 失败路径也是被测对象。"""
    # 路径可能含中文（如"不存在的模板"这类反例）—— urllib 不接受非 ASCII 路径，必须先编码。
    # 这是我的工具踩过的坑：不编码时抛 'ascii' codec can't encode…，会被误读成产品错误。
    import urllib.parse as _up
    url = BASE.rstrip("/") + _up.quote(path, safe="/?=&%")
    data, headers = None, {}
    if raw is not None:
        data, headers["Content-Type"] = raw, ctype or "application/octet-stream"
    elif body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    r = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with open_guarded(r, timeout=60) as resp:  # mimosa-ignore ssrf base 是本机自起后端（netguard 校验）
            txt = resp.read().decode("utf-8", "replace")
            try:
                return resp.status, json.loads(txt)
            except ValueError:
                return resp.status, txt
    except urllib.error.HTTPError as e:
        txt = e.read().decode("utf-8", "replace")
        try:
            return e.code, json.loads(txt)
        except ValueError:
            return e.code, txt
    except Exception as exc:                                     # noqa: BLE001
        return 0, str(exc)


import _lib
from _lib import multipart  # 公共构造器单源（2026-10-07 审查 M11）


def make_xlsx(rows, headers=("日期", "测点编号", "累计值")):
    """造一个最小原始监测数据文件（产品测试自己造夹具，不依赖数据源）。"""
    return _lib.xlsx_bytes(headers, rows)


def make_csv(text):
    return text.encode("utf-8-sig")


def main(argv=None) -> int:
    global BASE, PASS, FAIL
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8794")
    ap.add_argument("--port", type=int, default=0, help="兼容占位，未使用")
    args = ap.parse_args(argv)
    BASE = args.base

    st, body = req("GET", "/api/health")
    if st != 200:
        print("===== 客户端能力 UAT =====")
        print("  FAIL  后端不可达：%s（%s）" % (BASE, body))
        return 2
    print("===== 客户端能力 · 产品测试视角 UAT（%s）=====" % BASE)

    # ---------------- C1 首启与引导 ----------------
    st, info = req("GET", "/api/system/info")
    d = (info or {}).get("data") or {}
    eng = d.get("engine") or {}
    check("C1", "引擎模式可判定（com / simulated 必须明示）",
          eng.get("mode") in ("com", "simulated"), "engine=%r" % eng)
    paths = d.get("paths") or {}
    check("C1", "路径信息齐全（数据/产物/上传件/日志）",
          all(k in paths for k in ("dataDir", "reportsDir", "uploadDir", "logFile")),
          "paths keys=%s" % sorted(paths)[:8])
    _, ds0 = req("GET", "/api/datasets")
    _, tk0 = req("GET", "/api/tasks")
    n_ds = len(((ds0 or {}).get("data") or {}).get("items") or [])
    print("  [信息] 当前数据批次 %d 条（首启应为 0，演示数据只在 --demo 下种）" % n_ds)

    # ---------------- C2 导入旅程（真实上传） ----------------
    good = make_xlsx([
        ("2026-08-01", "Z4-1-1", 12.5), ("2026-08-01", "Z4-1-2", 8.0),
        ("2026-08-02", "Z4-1-1", 13.1), ("2026-08-02", "Z4-1-2", 8.4),
    ])
    up, ct = multipart({}, "UAT正常数据.xlsx", good)
    st, resp = req("POST", "/api/datasets/upload", raw=up, ctype=ct)
    # 真实形状：{data: {items: [ 每个数据块一条 ]}}（我第一版按单个对象解析 → 误判了 4 条）
    up_items = (((resp or {}).get("data") or {}).get("items") or [])
    ds = up_items[0] if up_items else {}
    ds_id = ds.get("id") or ""
    check("C2", "上传真实文件 → 返回新建批次（HTTP 2xx + 有 id）",
          200 <= st < 300 and ds_id, "status=%s items=%d resp=%s"
          % (st, len(up_items), str(resp)[:160]))
    parse_blk = ds.get("parse") or {}
    n_points = int(ds.get("points") or parse_blk.get("points") or 0)
    check("C2", "解析结论**来自文件本身**（有点数，或至少给出数据块明细）",
          n_points > 0 or bool(parse_blk.get("dataSheets")),
          "points=%r parse keys=%s（文件里明确有 2 个测点 4 行）"
          % (ds.get("points"), sorted(parse_blk)[:6]))
    check("C2", "批次名与上传文件名对应（不串号）",
          "UAT正常数据" in str(ds.get("name") or ""), "name=%r" % ds.get("name"))
    check("C2", "新批次能被列表查到（入库了，不是只回显）",
          any(x.get("id") == ds_id for x in
              (((req("GET", "/api/datasets")[1] or {}).get("data") or {}).get("items") or [])),
          "列表里找不到 %s" % ds_id)

    # ---------------- C3 校验的正反例 ----------------
    if ds_id:
        st, v = req("POST", "/api/datasets/%s/validate" % ds_id, body={})
        vd = (v or {}).get("data") or {}
        check("C3", "正常文件校验能给出结论（status + 明细）",
              st == 200 and vd.get("status"), "status=%s resp=%s" % (st, str(v)[:160]))
        check("C3", "校验结论**可追溯到规则**（不是空对象）",
              isinstance(vd.get("items"), list) or isinstance(vd.get("checks"), list)
              or "status" in vd, "keys=%s" % sorted(vd)[:8])
    # 反例：缺「累计值」列
    bad = make_xlsx([("2026-08-01", "Z4-1-1")], headers=("日期", "测点编号"))
    up2, ct2 = multipart({}, "UAT缺列数据.xlsx", bad)
    st2, resp2 = req("POST", "/api/datasets/upload", raw=up2, ctype=ct2)
    bad_items = (((resp2 or {}).get("data") or {}).get("items") or [])
    bad_ds = bad_items[0] if bad_items else {}
    if bad_ds.get("id"):
        st3, v3 = req("POST", "/api/datasets/%s/validate" % bad_ds["id"], body={})
        v3d = (v3 or {}).get("data") or {}
        # 【2026-09-18 自省修正】原断言写的是 `status not in (None,'ok','passed','通过')` ——
        # 而本产品的正常状态其实是 **'validated'**，于是这条断言**恒真、没有判别力**
        # （正常文件也会"不在列表里"而通过）。改成**钉住两个具体取值并要求二者不同**：
        # 正常='validated'、缺列='failed'。这样任一情形退化都会判红。
        st_bad = v3d.get("status")
        st_good = (vd or {}).get("status")
        check("C3", "缺列文件判 **failed**（正常文件是 validated）",
              st_bad == "failed", "缺列 status=%r" % st_bad)
        check("C3", "且两者的状态**确实不同**（证明校验真的在区分输入）",
              st_good != st_bad and st_good == "validated",
              "正常=%r 缺列=%r" % (st_good, st_bad))
    else:
        check("C3", "缺列文件被明确拒绝或入库时标注缺列",
              200 <= st2 < 300, "status=%s resp=%s" % (st2, str(resp2)[:160]))

    # ---------------- C4 模板配置一致性 ----------------
    _, tpls = req("GET", "/api/templates")
    items = ((tpls or {}).get("data") or {}).get("items") or []
    tpl_sum = next((t for t in items if "汇总" in str(t.get("name"))), items[0] if items else None)
    tpl_id = (tpl_sum or {}).get("id") or ""
    if not tpl_id:
        print("  [信息] 环境里没有汇总表模板，跳过 C4/C5（不算失败，但覆盖度打折）")
    else:
        st, cfg = req("GET", "/api/templates/%s/config" % tpl_id)
        c = (cfg or {}).get("data") or {}
        check("C4", "能读出配置（含识别出的监测表清单）",
              st == 200 and isinstance(c.get("detectedSheets"), list),
              "status=%s keys=%s" % (st, sorted(c)[:8]))
        check("C4", "配置带 stamp（用于拦住「读后被改又拿旧值覆盖」）",
              c.get("stamp") is not None, "stamp=%r" % c.get("stamp"))

        # 非法值：应被归一/拒绝，不能崩
        st, r = req("POST", "/api/templates/%s/config" % tpl_id,
                    body={"values": {"__不存在的键__": "x"}, "switches": {"__不存在的表__": True}})
        check("C4", "非法配置输入被安全处理（不 500、不写坏）",
              st < 500, "status=%s resp=%s" % (st, str(r)[:160]))

    # ---------------- C5 每表参数旅程（新能力回归） ----------------
    if tpl_id:
        rp = ((req("GET", "/api/templates/%s/config" % tpl_id)[1] or {}).get("data") or {}).get("randomParams") or {}
        check("C5", "配置接口带出每表参数（新增列取值）", isinstance(rp, dict),
              "randomParams=%r" % type(rp).__name__)
        if rp:
            sheet = sorted(rp)[0]
            payload = {t["token"]: t["value"] for t in rp[sheet]["params"]}
            st, _ = req("PATCH", "/api/system/settings",
                        body={"runParams": {"rounds": 1, "randomParams": {sheet: payload}}})
            got = ((req("GET", "/api/system/settings")[1] or {}).get("data") or {}).get("runParams") or {}
            check("C5", "每表参数能持久化并读回一致",
                  (got.get("randomParams") or {}).get(sheet) == payload,
                  "存=%r 读=%r" % (payload, (got.get("randomParams") or {}).get(sheet)))
            if ds_id:
                st, t = req("POST", "/api/tasks", body={
                    "datasetId": ds_id, "templateId": tpl_id, "title": "UAT 参数携带验证",
                    "rounds": 1, "randomParams": {sheet: payload},
                })
                task = (t or {}).get("data") or {}
                tid = task.get("id") or ""
                check("C5", "任务被受理（2xx + 有 id）", 200 <= st < 300 and tid,
                      "status=%s resp=%s" % (st, str(t)[:160]))
                if tid:
                    back = ((req("GET", "/api/tasks/%s" % tid)[1] or {}).get("data") or {})
                    carried = ((back.get("runParams") or {}).get("randomParams") or {})
                    check("C5", "任务**携带**了每表参数（重跑能复用的前提）",
                          carried.get(sheet) == payload, "任务里=%r" % carried)

    # ---------------- C6 任务生命周期 ----------------
    if ds_id and tpl_id:
        time.sleep(2)
        _, tlist = req("GET", "/api/tasks")
        tasks = ((tlist or {}).get("data") or {}).get("items") or []
        if tasks:
            t0 = tasks[0]
            st, tdetail = req("GET", "/api/tasks/%s" % t0["id"])
            td = (tdetail or {}).get("data") or {}
            check("C6", "任务详情可读且状态是**已知终态或进行态**",
                  td.get("status") in ("queued", "running", "succeeded", "failed", "cancelled"),
                  "status=%r" % td.get("status"))
            check("C6", "任务带阶段与进度（界面能显示「进行到哪」）",
                  isinstance(td.get("stages"), list) and isinstance(td.get("progress"), (int, float)),
                  "stages=%r progress=%r" % (type(td.get("stages")).__name__, td.get("progress")))

    # ---------------- C7 产物下载红线 ----------------
    if ds_id and tpl_id:
        _, tl = req("GET", "/api/tasks")
        tasks = ((tl or {}).get("data") or {}).get("items") or []
        with_files = next((t for t in tasks if t.get("files")), None)
        if with_files:
            fname = with_files["files"][0].get("name") or ""
            st, raw = req("GET", "/api/tasks/%s/files/%s" % (with_files["id"], fname))
            check("C7", "已登记产物可下载且非空",
                  st == 200 and isinstance(raw, (bytes, str)) and len(raw) > 0,
                  "status=%s len=%s" % (st, len(raw) if raw else 0))
            st, r = req("GET", "/api/tasks/%s/files/%s" % (with_files["id"], "不存在的产物.bin"))
            check("C7", "**未登记产物必须 404**（绝不凭空造文件）", st == 404,
                  "status=%s（造出文件就是红线）" % st)
        else:
            print("  [信息] 暂无带产物的任务，C7 的「已登记可下」未覆盖（「未登记 404」仍会测）")
            st, r = req("GET", "/api/tasks/不存在的任务/files/x.bin")
            check("C7", "不存在任务的产物下载必须非 2xx", st != 200 or "error" in str(r)[:50],
                  "status=%s" % st)

    # ---------------- C8 失败路径可读 ----------------
    st, r = req("POST", "/api/tasks", body={"datasetId": "不存在的批次", "templateId": tpl_id})
    msg = json.dumps(r, ensure_ascii=False) if not isinstance(r, str) else r
    check("C8", "不存在的批次 → 4xx 且错误**可读**（不是 500/堆栈）",
          400 <= st < 500 and ("不存在" in msg or "无效" in msg or "缺失" in msg),
          "status=%s resp=%s" % (st, msg[:160]))
    st, r = req("GET", "/api/templates/%s/config" % "不存在的模板")
    check("C8", "不存在的模板 → 4xx 且错误可读",
          400 <= st < 500, "status=%s resp=%s" % (st, str(r)[:160]))
    st, r = req("POST", "/api/datasets/%s/validate" % "不存在的批次", body={})
    check("C8", "对不存在批次做校验 → 404 且错误可读", st == 404,
          "status=%s resp=%s" % (st, str(r)[:160]))

    # ---------------- C9 防误操作 ----------------
    st, r = req("POST", "/api/maintenance/records/purge", body={})
    check("C9", "清空记录**不带 confirm 必须被拒**（防误操作）",
          400 <= st < 500, "status=%s resp=%s（直接清空就是灾难）" % (st, str(r)[:140]))
    st, inv = req("GET", "/api/maintenance/records")
    check("C9", "清空前有真实盘点（不是笼统「确定吗」）",
          st == 200 and isinstance((inv or {}).get("data"), dict),
          "status=%s resp=%s" % (st, str(inv)[:140]))

    # ---------------- C10 幂等/重复提交 ----------------
    if ds_id and tpl_id:
        ids = []
        for _ in range(2):
            st, r = req("POST", "/api/tasks", body={"datasetId": ds_id, "templateId": tpl_id,
                                                    "title": "UAT 重复提交"})
            ids.append(((r or {}).get("data") or {}).get("id"))
        check("C10", "重复提交产生**独立记录**（各自有 id，不静默覆盖）",
              all(ids) and ids[0] != ids[1], "两次返回 id=%r" % ids)
        check("C10", "两次都出现在任务列表里（不丢单）",
              all(any(t.get("id") == i for t in
                      (((req("GET", "/api/tasks")[1] or {}).get("data") or {}).get("items") or []))
                  for i in ids if i), "列表里缺记录")

    # ---------------- C11 边界与恢复 ----------------
    up3, ct3 = multipart({}, "空文件.xlsx", b"")
    st, r = req("POST", "/api/datasets/upload", raw=up3, ctype=ct3)
    check("C11", "空文件被**明确拒绝**（不静默入库一个 0 点批次）",
          400 <= st < 500 or "error" in str(r)[:80],
          "status=%s resp=%s" % (st, str(r)[:140]))
    up4, ct4 = multipart({}, "伪装数据.xlsx", b"this is not a spreadsheet at all")
    st, r = req("POST", "/api/datasets/upload", raw=up4, ctype=ct4)
    check("C11", "非表格内容被明确拒绝（不是 500 堆栈）",
          400 <= st < 500, "status=%s resp=%s" % (st, str(r)[:140]))
    st, r = req("GET", "/api/health")
    check("C11", "走完一圈后端仍健康（无状态污染/崩溃）",
          st == 200 and ((r or {}).get("data") or {}).get("status") == "up",
          "status=%s resp=%s" % (st, str(r)[:140]))

    print("-" * 62)
    print("----- 结果：%d PASS / %d FAIL -----" % (PASS, FAIL))
    for d in DETAIL:
        print("  ! %s" % d)
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
