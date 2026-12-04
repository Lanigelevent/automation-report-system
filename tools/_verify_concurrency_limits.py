# -*- coding: utf-8 -*-
"""客户端能力 UAT · 方向①：**并发与边界**（产品测试视角）。

补的是上一轮 UAT 明确留下的两个未覆盖项：**并发多任务** 与 **大文件 / 超长文件名**。
它们是最容易出「看起来没事、实际串号/丢单/静默截断」的地方：

  D1 并发建任务       —— N 个并发请求是否**全部受理**、id 互不相同、**不丢单**
  D2 产物不串号       —— 每个任务的产物**归自己**（并发下最容易把 A 的产物登记到 B）
  D3 并发上传         —— 多文件并发上传各自入库、id 不同、名称不串
  D4 配置读改并发     —— 并发保存时 `stamp` 能否拦住"读后被改又拿旧值盖回"
  D5 大文件           —— 造一个 ~8MB / 5 万行的 xlsx，能否解析、不崩、点数可信
  D6 超长文件名       —— 250 字符名是否被**明确处理**（拒绝或安全落盘），不炸路径
  D7 走完仍健康       —— 并发与边界压完，后端仍 up（无状态污染）

用法
----
  MONITOR_WEB_DATA=<临时目录> web/backend/.venv/Scripts/python web/backend/run.py --port 8794 --wps simulated
  PYTHONPATH= py -3 tools/_verify_concurrency_limits.py --base http://127.0.0.1:8794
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
import concurrent.futures as cf
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import os

# SSRF 收口（§125 轮）：HTTP 出口统一走 netguard（scheme/host 白名单）。
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                "web", "backend", "app"))
from netguard import open_guarded  # noqa: E402

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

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


def req(method, path, body=None, raw=None, ctype=None, timeout=120):
    url = BASE.rstrip("/") + urllib.parse.quote(path, safe="/?=&%")
    data, headers = None, {}
    if raw is not None:
        data, headers["Content-Type"] = raw, ctype
    elif body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    r = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with open_guarded(r, timeout=timeout) as resp:  # mimosa-ignore ssrf base 是本机自起后端（netguard 校验）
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


def make_xlsx(nrows, tag=""):
    rows = (("2026-08-%02d" % (i % 28 + 1), "Z4-1-%d" % (i % 40 + 1), round(i * 0.13, 2))
            for i in range(nrows))
    data = _lib.xlsx_bytes(["日期「, 」测点编号「, 」累计值"], rows)
    print("  [信息] 造出 %s：%.1f MB / %d 行" % (tag or "xlsx", len(data) / 1048576.0, nrows))
    return data


def main(argv=None) -> int:
    global BASE, PASS, FAIL
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8794")
    ap.add_argument("--n", type=int, default=6, help="并发任务数")
    args = ap.parse_args(argv)
    BASE = args.base

    st, _ = req("GET", "/api/health")
    if st != 200:
        print("===== 并发与边界 UAT =====")
        print("  FAIL  后端不可达：%s" % BASE)
        return 2
    print("===== 客户端能力 UAT · 并发与边界（%s）=====" % BASE)

    # 准备：一个数据集 + 一个汇总表
    good = make_xlsx(40, "基础数据")
    up, ct = multipart({}, "并发基础.xlsx", good)
    _, r = req("POST", "/api/datasets/upload", raw=up, ctype=ct)
    ds_id = ((((r or {}).get("data") or {}).get("items") or [{}])[0]).get("id") or ""
    _, tpls = req("GET", "/api/templates")
    items = ((tpls or {}).get("data") or {}).get("items") or []
    tpl_id = next((t["id"] for t in items if "汇总" in str(t.get("name"))), "")
    if not (ds_id and tpl_id):
        print("  FAIL  前置不足：ds_id=%r tpl_id=%r" % (ds_id, tpl_id))
        return 2

    # ---------------- D1 并发建任务 ----------------
    def _mk(i):
        s, b = req("POST", "/api/tasks", body={"datasetId": ds_id, "templateId": tpl_id,
                                               "title": "并发#%d" % i})
        return s, (((b or {}).get("data") or {}).get("id") or "")

    with cf.ThreadPoolExecutor(max_workers=args.n) as ex:
        res = list(ex.map(_mk, range(args.n)))
    codes = [s for s, _ in res]
    ids = [i for _, i in res]
    check("D1", "%d 个并发建任务全部受理（HTTP 2xx）" % args.n,
          all(200 <= c < 300 for c in codes), "状态码=%s" % codes)
    check("D1", "每个任务 id 互不相同（无串号/覆盖）",
          len(set(ids)) == len(ids) and all(ids), "ids=%s" % ids)
    time.sleep(2)
    _, tl = req("GET", "/api/tasks")
    listed = {t.get("id") for t in (((tl or {}).get("data") or {}).get("items") or [])}
    check("D1", "每个任务都在列表里（不丢单）",
          all(i in listed for i in ids if i), "缺 %s" % [i for i in ids if i not in listed])

    # ---------------- D2 产物不串号 ----------------
    deadline = time.time() + 60
    while time.time() < deadline:
        _, tl = req("GET", "/api/tasks")
        allt = {t.get("id"): t for t in (((tl or {}).get("data") or {}).get("items") or [])}
        if all(allt.get(i, {}).get("status") in ("succeeded", "failed") for i in ids if i):
            break
        time.sleep(3)
    mine = [allt.get(i) or {} for i in ids if i]
    print("  [信息] 各任务终态：%s" % [(t.get("title"), t.get("status"),
                                    len(t.get("files") or [])) for t in mine])
    titles_ok = all(("并发#" in str(t.get("title") or "")) for t in mine if t)
    check("D2", "每个任务标题与自己的请求对应（无错配）", titles_ok,
          "标题=%s" % [t.get("title") for t in mine])
    # 串号判据：每个任务的产物的下载必须能在**它自己**的 URL 下拿到
    crossed = []
    for t in mine:
        for f in (t.get("files") or [])[:2]:
            s, _ = req("GET", "/api/tasks/%s/files/%s" % (t["id"], f.get("name") or ""))
            if s != 200:
                crossed.append("%s 的 %s -> %s" % (t.get("title"), f.get("name"), s))
    check("D2", "产物按任务归属可下载（并发下不串号）", not crossed,
          "；".join(crossed[:3]))

    # ---------------- D3 并发上传 ----------------
    def _up(i):
        blob = make_xlsx(10, "并发上传#%d" % i) if i == 0 else make_xlsx(10)
        up, ct2 = multipart({}, "并发上传%d.xlsx" % i, blob)
        s, b = req("POST", "/api/datasets/upload", raw=up, ctype=ct2)
        idl = ((((b or {}).get("data") or {}).get("items") or [{}])[0]) if isinstance(b, dict) else {}
        return s, (idl or {}).get("id") or "", (idl or {}).get("name") or ""

    with cf.ThreadPoolExecutor(max_workers=4) as ex:
        ups = list(ex.map(_up, range(4)))
    check("D3", "4 个并发上传全部入库（2xx + 有 id）",
          all(200 <= s < 300 and i for s, i, _ in ups), "结果=%s" % [(s, bool(i)) for s, i, _ in ups])
    check("D3", "并发上传批次 id 互不相同（不覆盖）",
          len({i for _, i, _ in ups if i}) == len([i for _, i, _ in ups if i]),
          "ids=%s" % [i for _, i, _ in ups])
    check("D3", "批次名与各自文件名对应（不串名）",
          all(("并发上传%d" % k) in (ups[k][2] or "") for k in range(len(ups))),
          "names=%s" % [n for _, _, n in ups])

    # ---------------- D4 配置读改并发（stamp 拦截） ----------------
    s1, cfg = req("GET", "/api/templates/%s/config" % tpl_id)
    c = (cfg or {}).get("data") or {}
    if c.get("stamp") is not None:
        vals = c.get("values") or {}
        k = sorted(vals)[0] if vals else ""
        body_a = {"values": {k: str(vals.get(k, "")) + "x"}, "stamp": c.get("stamp")}
        with cf.ThreadPoolExecutor(max_workers=2) as ex:
            f1 = ex.submit(req, "POST", "/api/templates/%s/config" % tpl_id, body_a)
            f2 = ex.submit(req, "POST", "/api/templates/%s/config" % tpl_id, body_a)
            ra, rb = f1.result(), f2.result()
        codes4 = [ra[0], rb[0]]
        msgs = json.dumps([ra[1], rb[1]], ensure_ascii=False)
        check("D4", "并发保存配置**不会双双静默成功**（stamp 拦住其中一个或都拒）",
              codes4.count(200) <= 1 or ("覆盖「 in msgs or 」改动" in msgs or "stamp" in msgs.lower()),
              "状态码=%s（两个都 200 且无提示，就等于旧值盖回新值）" % codes4)
        s5, cfg2 = req("GET", "/api/templates/%s/config" % tpl_id)
        check("D4", "配置仍可正常读取（文件没被写坏）", s5 == 200,
              "status=%s" % s5)
    else:
        print("  [信息] 该模板无 stamp，D4 跳过")

    # ---------------- D5 大文件 ----------------
    big = make_xlsx(50000, "大文件 5 万行")
    big_mb = len(big) / 1048576.0
    t0 = time.time()
    up5, ct5 = multipart({}, "大文件5万行.xlsx", big)
    s5, r5 = req("POST", "/api/datasets/upload", raw=up5, ctype=ct5, timeout=600)
    dt = time.time() - t0
    big_ds = ((((r5 or {}).get("data") or {}).get("items") or [{}])[0]) if isinstance(r5, dict) else {}
    check("D5", "%.1fMB / 5 万行文件能被解析入库（2xx + 有 id）" % big_mb,
          200 <= s5 < 300 and big_ds.get("id"),
          "status=%s 耗时=%.1fs resp=%s" % (s5, dt, str(r5)[:140]))
    check("D5", "大文件耗时在可接受范围（< 180s，否则用户会以为卡死）", dt < 180,
          "耗时 %.1fs" % dt)
    n_pts = int(big_ds.get("points") or (big_ds.get("parse") or {}).get("points") or 0)
    check("D5", "解析结论非空（不是「大文件就放弃」）",
          n_pts > 0 or bool((big_ds.get("parse") or {}).get("dataSheets")),
          "points=%r parse=%s" % (big_ds.get("points"),
                                 sorted(big_ds.get("parse") or {})[:5]))
    print("  [信息] 大文件上传 + 解析耗时 %.1fs" % dt)

    # ---------------- D6 超长文件名 ----------------
    long_name = ("超长" * 120) + ".xlsx"          # 240 字符 + 扩展名
    up6, ct6 = multipart({}, long_name, make_xlsx(5))
    s6, r6 = req("POST", "/api/datasets/upload", raw=up6, ctype=ct6)
    ok6 = 200 <= s6 < 300
    msg6 = json.dumps(r6, ensure_ascii=False) if not isinstance(r6, str) else r6
    check("D6", "超长文件名被**明确处理**（要么安全入库、要么 4xx 说清原因；不能 500）",
          ok6 or 400 <= s6 < 500, "status=%s resp=%s" % (s6, msg6[:160]))
    if ok6:
        nm = ((((r6 or {}).get("data") or {}).get("items") or [{}])[0] or {}).get("name") or ""
        check("D6", "入库名不引发路径问题（长度可控或已安全落盘）",
              len(str(nm)) > 0, "name 长度=%s" % len(str(nm)))

    # ---------------- D7 仍健康 ----------------
    s7, h = req("GET", "/api/health")
    check("D7", "压完并发与边界后后端仍健康（无状态污染）",
          s7 == 200 and ((h or {}).get("data") or {}).get("status") == "up",
          "status=%s resp=%s" % (s7, str(h)[:140]))

    print("-" * 62)
    print("----- 结果：%d PASS / %d FAIL -----" % (PASS, FAIL))
    for d in DETAIL:
        print("  ! %s" % d)
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
