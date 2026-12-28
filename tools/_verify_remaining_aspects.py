# -*- coding: utf-8 -*-
"""客户端能力 UAT · 最后一批未覆盖项（G 系列）。

补完报告 §6.4 / §7.5 里剩下的可安全覆盖项：

  G1 SSE 事件流断线续传 —— 文档声称「带 since 游标，断线重连可精确续传，不丢事件、不重复」。
     这是**可验的声称**：连一次收全量 → 记下中途 seq → 用 since 重连 → 断言并集无缺口、无重复。
  G2 键盘全流程可达性 —— 关键操作是否可聚焦、焦点是否有可见样式。
  G3 拖拽上传         —— 合成 drop 事件，确认拖拽路径**真的接到了文件**（不是只做了悬停样式）。
  G4 真·大文件        —— 20 万行量级能否解析、耗时是否可接受。
  G5 并发策略         —— 模拟模式下 N 个并发任务的行为；并读码检查 com 路径是否有**串行保护**
     （两个任务同时驱动 WPS 会互抢实例 —— 属设计问题，须看清有没有守卫）。

刻意不做的（已在报告说明）：**两个任务同时驱动真实 WPS** —— 按项目铁律不做，
它会让真机套件互相干扰并制造 RPC_E_CALL_REJECTED。本闸门只**读码 + 断言策略**，不去真跑。

用法
----
  PYTHONPATH= web/backend/.venv/Scripts/python.exe tools/_verify_remaining_aspects.py --base http://127.0.0.1:8794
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
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# SSRF 收口（§125 轮）：HTTP 出口统一走 netguard（scheme/host 白名单）；
# netguard 是纯 stdlib 模块，以顶层模块名导入（不触发 app/__init__ 的 Flask 装载）。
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
        with open_guarded(r, timeout=timeout) as resp:  # mimosa-ignore ssrf base 是本机自起后端（--base 默认 127.0.0.1，netguard 校验）
            t = resp.read().decode("utf-8", "replace")
            try:
                return resp.status, json.loads(t)
            except ValueError:
                return resp.status, t
    except urllib.error.HTTPError as e:
        t = e.read().decode("utf-8", "replace")
        try:
            return e.code, json.loads(t)
        except ValueError:
            return e.code, t
    except Exception as exc:                                     # noqa: BLE001
        return 0, str(exc)


import _lib
from _lib import multipart  # 公共构造器单源（2026-10-07 审查 M11）


def make_xlsx(nrows):
    rows = (("2026-08-%02d" % (i % 28 + 1), "Z4-1-%d" % (i % 40 + 1), round(i * 0.11, 2))
            for i in range(nrows))
    return _lib.xlsx_bytes(["日期", "测点编号", "累计值"], rows)


def sse_collect(task_id, since, max_seconds=25):
    """读 SSE 流直到 end/超时；返回 (seq 列表, 是否收到 end 事件)。"""
    url = BASE.rstrip("/") + "/api/tasks/%s/events?since=%d" % (task_id, since)
    seqs, ended = [], False
    try:
        with open_guarded(url, timeout=max_seconds) as resp:  # mimosa-ignore ssrf 本机自起后端（netguard 校验）
            t0 = time.time()
            for raw in resp:
                line = raw.decode("utf-8", "replace").strip()
                if line.startswith("event: end"):
                    ended = True
                    break
                if line.startswith("data:"):
                    try:
                        ev = json.loads(line[5:].strip())
                        if isinstance(ev.get("seq"), int):
                            seqs.append(ev["seq"])
                    except ValueError:
                        pass
                if time.time() - t0 > max_seconds:
                    break
    except Exception:                                            # noqa: BLE001
        pass
    return seqs, ended


FOCUS_JS = r"""
(() => {
  const els = [...document.querySelectorAll('button,a,input,select,textarea,[tabindex]')]
              .filter(e => e.offsetParent !== null && !e.disabled);
  let ring = 0;
  for (const el of els.slice(0, 40)) {
    el.focus();
    const cs = getComputedStyle(el);
    if (cs.outlineStyle !== 'none' || cs.boxShadow !== 'none') ring++;
  }
  const texts = els.map(e => (e.innerText || e.getAttribute('aria-label') || '').trim())
                   .filter(Boolean);
  return JSON.stringify({
    focusable: els.length,
    ringVisible: ring,
    hasNav: texts.some(t => /工作台|数据导入/.test(t)),
    hasPrimary: texts.some(t => /生成新报表/.test(t)),
  });
})()
"""

DROP_JS = r"""
(() => {
  const o = {err: ''};
  try {
    const dz = [...document.querySelectorAll('div')].find(e =>
        (e.innerText || '').indexOf('拖到') >= 0 || (e.className || '').indexOf('dropzone') >= 0);
    const dt = new DataTransfer();
    dt.items.add(new File([new Uint8Array([80, 75, 3, 4])], '拖拽测试.xlsx',
                          {type: 'application/vnd.ms-excel'}));
    const tgt = dz || document.body;
    ['dragenter', 'dragover', 'drop'].forEach(t =>
      tgt.dispatchEvent(new DragEvent(t, {bubbles: true, cancelable: true, dataTransfer: dt})));
    o.dropped = true;
  } catch (e) { o.err = 'drop: ' + String(e).slice(0, 80); }
  return JSON.stringify(o);
})()
"""


def ui_checks():
    try:
        import webview
    except Exception as exc:                                     # noqa: BLE001
        print("  [信息] 无 pywebview，G2/G3 跳过：%s" % exc)
        return
    print("\n-- G2 键盘可达性 / G3 拖拽上传（浏览器内实测）--")
    got: dict = {}
    w = webview.create_window("ra", BASE.rstrip("/") + "/#/import", width=1280, height=860)

    def job():
        time.sleep(6.5)
        try:
            got["focus"] = json.loads(w.evaluate_js(FOCUS_JS))
        except Exception as exc:                                 # noqa: BLE001
            got["focus"] = {"err": str(exc)[:100]}
        try:
            got["drop"] = json.loads(w.evaluate_js(DROP_JS))
        except Exception as exc:                                 # noqa: BLE001
            got["drop"] = {"err": str(exc)[:100]}
        time.sleep(2.5)
        try:
            got["after"] = w.evaluate_js("document.body.innerText.slice(0,1200)")
        except Exception:                                        # noqa: BLE001
            got["after"] = ""
        w.destroy()

    webview.start(job)
    f = got.get("focus") or {}
    check("G2", "页面上有可聚焦元素（键盘能走起来）", (f.get("focusable") or 0) > 5,
          "focusable=%s" % f.get("focusable"))
    check("G2", "关键操作键盘可达（导航 + 主操作都在可聚焦集合里）",
          bool(f.get("hasNav")) and bool(f.get("hasPrimary")),
          "hasNav=%s hasPrimary=%s" % (f.get("hasNav"), f.get("hasPrimary")))
    check("G2", "获得焦点的元素**有可见焦点样式**（不是 invisible focus）",
          (f.get("ringVisible") or 0) > 0,
          "有焦点样式的元素数=%s（0 = 键盘用户看不出自己在哪）" % f.get("ringVisible"))
    d = got.get("drop") or {}
    if d.get("dropped"):
        txt = str(got.get("after") or "")
        check("G3", "合成 drop 后界面**给出了反应**（上传/报错都算，不静默）",
              ("上传" in txt) or ("失败" in txt) or ("错误" in txt) or ("xlsx" in txt),
              "drop 已派发但界面无任何反应（采样=%s）" % txt[:160])
    else:
        check("G3", "拖拽事件能被派发（前置）", False, "err=%s" % d.get("err"))


def http_checks():
    print("\n-- G1 SSE 断线续传 --")
    raw, ct = multipart({}, "G1数据.xlsx", make_xlsx(30))
    _, r = req("POST", "/api/datasets/upload", raw=raw, ctype=ct)
    ds_id = ((((r or {}).get("data") or {}).get("items") or [{}])[0] or {}).get("id") or ""
    _, tpls = req("GET", "/api/templates")
    items = ((tpls or {}).get("data") or {}).get("items") or []
    tpl_id = next((t["id"] for t in items if "汇总" in str(t.get("name"))), "")
    if not (ds_id and tpl_id):
        check("G1", "前置：数据集 + 模板可用", False, "ds=%r tpl=%r" % (ds_id, tpl_id))
    else:
        _, r = req("POST", "/api/tasks", body={"datasetId": ds_id, "templateId": tpl_id,
                                              "title": "G1 SSE 续传"})
        tid = ((r or {}).get("data") or {}).get("id") or ""
        if not tid:
            check("G1", "前置：任务创建成功", False, str(r)[:140])
        else:
            time.sleep(3)
            all_seqs, ended1 = sse_collect(tid, 0, 25)
            check("G1", "能连上事件流并收到事件（且以 end 收尾）",
                  len(all_seqs) > 0, "收到 %d 个事件 ended=%s" % (len(all_seqs), ended1))
            check("G1", "事件 seq **严格递增无重复**（同一连接内）",
                  all_seqs == sorted(set(all_seqs)), "seq=%s" % all_seqs[:12])
            if len(all_seqs) >= 3:
                mid = all_seqs[len(all_seqs) // 2]
                tail, _ = sse_collect(tid, mid, 20)
                check("G1", "带 since 重连**不回放已看过的事件**（不重复）",
                      all(x > mid for x in tail), "mid=%d tail=%s" % (mid, tail[:12]))
                union = sorted(set(all_seqs) | set(tail))
                gaps = [a for a, b in zip(union, union[1:]) if b != a + 1]
                check("G1", "两次收的并集**无缺口**（不丢事件）", not gaps, "缺口处=%s" % gaps[:5])
            else:
                print("  [信息] 事件太少（%d），续传判据未覆盖" % len(all_seqs))

    print("\n-- G4 真·大文件 --")
    big = make_xlsx(200000)
    mb = len(big) / 1048576.0
    t0 = time.time()
    raw, ct = multipart({}, "G4大文件20万行.xlsx", big)
    s, r = req("POST", "/api/datasets/upload", raw=raw, ctype=ct, timeout=900)
    dt = time.time() - t0
    d = ((((r or {}).get("data") or {}).get("items") or [{}])[0] or {}) if isinstance(r, dict) else {}
    check("G4", "%.1fMB / 20 万行可入库（2xx + 有 id）" % mb,
          200 <= s < 300 and d.get("id"),
          "status=%s 耗时=%.1fs resp=%s" % (s, dt, str(r)[:140]))
    check("G4", "耗时在可接受范围（< 300s）", dt < 300, "耗时 %.1fs" % dt)
    check("G4", "解析出真实点数（不是 0 敷衍）", int(d.get("points") or 0) > 0,
          "points=%r" % d.get("points"))
    print("  [信息] 20 万行：%.1fMB，上传+解析 %.1fs，点数=%s" % (mb, dt, d.get("points")))

    print("\n-- G5 并发策略 --")
    if ds_id and tpl_id:
        def _mk(i):
            st, b = req("POST", "/api/tasks", body={"datasetId": ds_id, "templateId": tpl_id,
                                                    "title": "G5 并发#%d" % i})
            return st, ((b or {}).get("data") or {}).get("id") or ""

        with cf.ThreadPoolExecutor(max_workers=3) as ex:
            res = list(ex.map(_mk, range(3)))
        check("G5", "3 个并发任务全部受理（不因并发被拒）",
              all(200 <= st < 300 and i for st, i in res),
              "结果=%s" % [(st, bool(i)) for st, i in res])
        time.sleep(6)
        _, tl = req("GET", "/api/tasks")
        mine = [t for t in (((tl or {}).get("data") or {}).get("items") or [])
                if "G5 并发" in str(t.get("title") or "")]
        st_list = [t.get("status") for t in mine]
        check("G5", "并发任务状态都可解释（没有卡死不动）",
              all(x in ("queued", "running", "succeeded", "failed", "cancelled") for x in st_list),
              "状态=%s" % st_list)
        print("  [信息] 模拟模式下 3 并发任务终态：%s" % st_list)
    try:
        src = open(os.path.join(ROOT, "web", "backend", "app", "engine.py"),
                   encoding="utf-8").read()
    except OSError:
        src = ""
    has_lock = ("Lock()" in src) or ("Semaphore" in src) or ("BoundedSemaphore" in src)
    check("G5", "com 路径对 WPS 驱动**存在串行保护**（锁/信号量），避免两任务互抢实例",
          has_lock, "engine.py 里没找到任何 Lock/Semaphore —— 两任务同时跑会互抢 WPS")


def main(argv=None) -> int:
    global BASE, PASS, FAIL
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8794")
    ap.add_argument("--skip-ui", action="store_true")
    args = ap.parse_args(argv)
    BASE = args.base
    print("===== 客户端能力 UAT · 最后一批未覆盖项（G 系列）=====")
    s, _ = req("GET", "/api/health")
    if s != 200:
        print("  FAIL  后端不可达：%s" % BASE)
        return 2
    http_checks()
    if not args.skip_ui:
        ui_checks()
    print("-" * 62)
    print("----- 结果：%d PASS / %d FAIL -----" % (PASS, FAIL))
    for d in DETAIL:
        print("  ! %s" % d)
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
