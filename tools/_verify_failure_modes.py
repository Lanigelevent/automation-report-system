# -*- coding: utf-8 -*-
"""客户端能力 UAT · 补齐其余方面：**失败模式与剩余能力面**。

上一轮报告 §6.4 列的未覆盖项里，这批补掉四块（都是"用户迟早会撞上"的）：

  A1 后端不可达         —— 界面应给出**可读的连不上提示 + 重试入口**，不是白屏
  A2 请求失败（500/超时）—— 界面应给出可读提示、**不白屏、不抛未捕获异常**
  B1 校验三条规则       —— 齐备性 + **正反例**（正常文件三条 ok；缺列文件必 fail）
  B2 任务取消           —— 404（不存在） / 409（不在运行中、已结束）三级语义可读
  B3 模板备份·恢复·撤销 —— 清单可读；**恢复是破坏性操作必须 confirm**；撤销可用或有明确说明
  B4 只读能力面         —— stats / 引擎重探 / 总览导出 / 打开目录 都可用且结构非空

不在本批（如实说明）：
  · settings 损坏恢复：已由 A13 套件覆盖（写截断内容 → 启动告警 + .corrupt 备份），不重复
  · 真机并发：按项目铁律不做（并发驱动 WPS 会拖慢并造 RPC_E_CALL_REJECTED）
  · 拖拽上传 / 键盘全流程：需真人走查

用法
----
  # HTTP 段需要后端；UI 段需要 pywebview（用 venv 解释器）
  PYTHONPATH= web/backend/.venv/Scripts/python.exe tools/_verify_failure_modes.py --base http://127.0.0.1:8790
  PYTHONPATH= web/backend/.venv/Scripts/python.exe tools/_verify_failure_modes.py --dead http://127.0.0.1:9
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


def req(method, path, body=None, raw=None, ctype=None, base=None, timeout=90):
    b = (base or BASE).rstrip("/")
    url = b + urllib.parse.quote(path, safe="/?=&%")
    data, headers = None, {}
    if raw is not None:
        data, headers["Content-Type"] = raw, ctype
    elif body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    r = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with open_guarded(r, timeout=timeout) as resp:  # mimosa-ignore ssrf base 是本机自起后端（--dead 时指向本机 9 号端口，netguard 校验）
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


def make_xlsx(rows, headers=("日期", "测点编号", "累计值")):
    return _lib.xlsx_bytes(headers, rows)


# --------------------------------------------------------------------------- #
# UI 段：网络异常下的界面表现
# --------------------------------------------------------------------------- #
# A1 的正确做法：**界面从活着的服务加载，再把 API 打成不可达**。
# 我第一版指向死端口 —— 那是错的：本产品的**静态文件也由后端伺服**，
# 死端口等于"什么都没加载"，量到的是空页面，说明不了"后端挂了界面表现如何"。
KILL_API_JS = r"""
(() => {
  window.__fm = {errors: [], killed: 0};
  window.addEventListener('error', (e) => window.__fm.errors.push(String(e.message).slice(0, 100)));
  window.addEventListener('unhandledrejection',
    (e) => window.__fm.errors.push('rejection:' + String(e.reason).slice(0, 100)));
  const of = window.fetch;
  window.fetch = function (u, o) {
    try {
      if (String(u).indexOf('/api/') >= 0) {
        window.__fm.killed++;
        return Promise.reject(new TypeError('Failed to fetch'));   // 等价于后端不可达
      }
    } catch (e) {}
    return of.apply(this, arguments);
  };
  return 'api-killed';
})()
"""

DEAD_PORT_JS = r"""
(() => {
  const t = document.body ? document.body.innerText : '';
  return JSON.stringify({
    len: t.length,
    hasConnect: /无法连接|连接不上|后端|服务/.test(t),
    hasRetry: /重试/.test(t),
    rootChildren: (document.querySelector('#root') || {}).children
                  ? document.querySelector('#root').children.length : -1,
  });
})()
"""

INJECT_FAIL_JS = r"""
(() => {
  window.__fm = {errors: [], mode: ''};
  window.addEventListener('error', (e) => window.__fm.errors.push(String(e.message).slice(0, 100)));
  window.addEventListener('unhandledrejection',
    (e) => window.__fm.errors.push('rejection:' + String(e.reason).slice(0, 100)));
  const of = window.fetch;
  window.fetch = function (u, o) {
    window.__fm.mode = 'intercepted';
    return Promise.resolve(new Response('{"ok":false,"error":{"message":"UAT 注入的 500"}}',
      {status: 500, headers: {'Content-Type': 'application/json'}}));
  };
  return 'ok';
})()
"""

AFTER_FAIL_JS = r"""
(() => {
  const t = document.body ? document.body.innerText : '';
  return JSON.stringify({
    len: t.length,
    hasErrHint: /失败|错误|异常|无法|出错|重试/.test(t),
    mode: (window.__fm || {}).mode || '',
    errors: (window.__fm || {}).errors || [],
    rootChildren: (document.querySelector('#root') || {}).children
                  ? document.querySelector('#root').children.length : -1,
  });
})()
"""


def run_ui_checks(args):
    try:
        import webview
    except Exception as exc:                                     # noqa: BLE001
        print("  [信息] 无 pywebview（用 web/backend/.venv 解释器跑才有），UI 段跳过：%s" % exc)
        return
    print("\n-- A 段：网络异常下的界面表现 --")
    # A1 后端不可达（界面活着 + API 全部 reject）
    w = webview.create_window("dead", args.base.rstrip("/") + "/#/home",
                              width=1200, height=800)
    got: dict = {}

    def job1():
        time.sleep(6.0)
        try:
            w.evaluate_js(KILL_API_JS)
        except Exception as exc:                                 # noqa: BLE001
            got["kill"] = str(exc)[:120]
        time.sleep(1.5)
        try:
            w.evaluate_js("location.hash='#/task'")              # 触发重新拉数据
        except Exception:                                        # noqa: BLE001
            pass
        time.sleep(4.0)
        try:
            got["dead"] = json.loads(w.evaluate_js(DEAD_PORT_JS))
        except Exception as exc:                                 # noqa: BLE001
            got["dead"] = {"err": str(exc)[:120]}
        w.destroy()

    webview.start(job1)
    d = got.get("dead") or {}
    check("A1", "后端不可达时界面**不是白屏**（有文字内容）",
          (d.get("len") or 0) > 20, "可见文本长度=%s" % d.get("len"))
    check("A1", "且给出了**可读的连不上提示**（不是空白页/英文堆栈）",
          bool(d.get("hasConnect")), "文本里没有连接相关提示（采样=%s）" % str(d)[:160])
    check("A1", "且提供了**重试入口**（用户不至于只能重启）",
          bool(d.get("hasRetry")), "文本里没有「重试」")

    # A2 请求失败注入
    w2 = webview.create_window("fail", args.base.rstrip("/") + "/#/home", width=1200, height=800)
    got2: dict = {}

    def job2():
        time.sleep(6.0)
        try:
            w2.evaluate_js(INJECT_FAIL_JS)
        except Exception as exc:                                 # noqa: BLE001
            got2["inject"] = str(exc)[:120]
        time.sleep(2.0)
        try:
            w2.evaluate_js("location.hash='#/task'")             # 触发一次会拉数据的路由切换
        except Exception:                                        # noqa: BLE001
            pass
        time.sleep(3.0)
        try:
            got2["after"] = json.loads(w2.evaluate_js(AFTER_FAIL_JS))
        except Exception as exc:                                 # noqa: BLE001
            got2["after"] = {"err": str(exc)[:120]}
        w2.destroy()

    webview.start(job2)
    a = got2.get("after") or {}
    check("A2", "注入 500 后界面**仍非白屏**",
          (a.get("len") or 0) > 20 and (a.get("rootChildren") or 0) > 0,
          "len=%s rootChildren=%s" % (a.get("len"), a.get("rootChildren")))
    check("A2", "且给出了**可读的错误提示**（不是静默失败）",
          bool(a.get("hasErrHint")), "文本里没有失败/重试类字样（采样=%s）" % str(a)[:200])
    check("A2", "且**没有未捕获异常**（界面没崩）",
          not (a.get("errors") or []), "errors=%s" % str(a.get("errors"))[:200])


# --------------------------------------------------------------------------- #
# HTTP 段：校验规则 / 取消 / 备份恢复 / 只读能力面
# --------------------------------------------------------------------------- #
def run_http_checks():
    print("\n-- B 段：校验规则 / 取消 / 备份恢复 / 只读能力面 --")
    good = make_xlsx([("2026-08-01", "Z4-1-1", 12.5), ("2026-08-02", "Z4-1-2", 8.4)])
    up, ct = multipart({}, "FM正常.xlsx", good)
    s, r = req("POST", "/api/datasets/upload", raw=up, ctype=ct)
    ds_id = ((((r or {}).get("data") or {}).get("items") or [{}])[0] or {}).get("id") or ""

    # B1 校验三条规则
    if ds_id:
        s, v = req("POST", "/api/datasets/%s/validate" % ds_id, body={})
        vd = (v or {}).get("data") or {}
        items = vd.get("checks") or vd.get("items") or []
        keys = {i.get("key") for i in items if isinstance(i, dict)}
        check("B1", "校验给出的规则条数齐备（3 条：必填列/测点白名单/位移阈值）",
              len(items) >= 3, "实得 %d 条 keys=%s" % (len(items), sorted(k for k in keys if k)))
        check("B1", "每条规则带**人类可读标签与状态**（界面能逐条显示）",
              all(isinstance(i.get("label"), str) and i.get("status") for i in items if isinstance(i, dict)),
              "items=%s" % str(items)[:200])
        normal_ok = all(i.get("status") == "ok" for i in items if isinstance(i, dict))
        print("  [信息] 正常文件三条规则状态：%s" % [(i.get("label"), i.get("status")) for i in items][:3])
        check("B1", "正常文件三条规则**全部 ok**（不是一律报错）", normal_ok,
              "正常文件却报 fail：%s" % str(items)[:200])
        # 反例：必填列缺失必须 requiredColumns=fail
        bad = make_xlsx([("2026-08-01", "Z4-1-1")], headers=("日期", "测点编号"))
        up2, ct2 = multipart({}, "FM缺列.xlsx", bad)
        _, r2 = req("POST", "/api/datasets/upload", raw=up2, ctype=ct2)
        bad_id = ((((r2 or {}).get("data") or {}).get("items") or [{}])[0] or {}).get("id") or ""
        if bad_id:
            _, v2 = req("POST", "/api/datasets/%s/validate" % bad_id, body={})
            # 真实键是 **checks**（我第一版只读 items → 空 → 假 FAIL）
            it2 = ((v2 or {}).get("data") or {}).get("checks") or []
            req_col = next((i for i in it2 if isinstance(i, dict) and i.get("key") == "requiredColumns"), None)
            check("B1", "缺列文件的「必填列完整性」**必须判 fail**（不漏检）",
                  bool(req_col) and req_col.get("status") == "fail",
                  "requiredColumns=%s（缺列却 ok 就是漏检）" % str(req_col)[:160])
    else:
        check("B1", "前置：能上传一个正常文件", False, "上传失败")

    # B2 任务取消
    s, r = req("POST", "/api/tasks/不存在的任务/cancel")
    check("B2", "取消不存在的任务 → 404 且错误可读", s == 404 and "不存在" in json.dumps(r, ensure_ascii=False),
          "status=%s resp=%s" % (s, str(r)[:140]))
    _, tl = req("GET", "/api/tasks")
    tasks = ((tl or {}).get("data") or {}).get("items") or []
    done = next((t for t in tasks if t.get("status") in ("succeeded", "failed", "cancelled")), None)
    if done:
        s, r = req("POST", "/api/tasks/%s/cancel" % done["id"])
        msg = json.dumps(r, ensure_ascii=False) if not isinstance(r, str) else r
        check("B2", "取消**已结束**的任务 → 409 且说明原因（不是静默成功）",
              s == 409 and ("无法" in msg or "已结束" in msg),
              "status=%s resp=%s" % (s, msg[:160]))
    else:
        print("  [信息] 没有终态任务，B2 的『已结束』情形未覆盖")

    # B3 模板备份 / 恢复 / 撤销
    _, tpls = req("GET", "/api/templates")
    items = ((tpls or {}).get("data") or {}).get("items") or []
    tpl_id = next((t["id"] for t in items if "汇总" in str(t.get("name"))), "")
    if tpl_id:
        s, bk = req("GET", "/api/templates/%s/backups" % tpl_id)
        bd = (bk or {}).get("data") or {}
        check("B3", "备份清单可读（结构非空）", s == 200 and isinstance(bd, dict),
              "status=%s resp=%s" % (s, str(bk)[:160]))
        n_bk = len(bd.get("items") or bd.get("backups") or []) if isinstance(bd, dict) else 0
        print("  [信息] 受管备份 %d 份；payload keys=%s" % (n_bk, sorted(bd)[:6]))
        s, r = req("POST", "/api/templates/%s/restore" % tpl_id, body={})
        check("B3", "恢复**不带 confirm 必须被拒**（破坏性操作的防误触）",
              400 <= s < 500, "status=%s resp=%s（直接覆盖就是灾难）" % (s, str(r)[:140]))
        s, r = req("POST", "/api/templates/%s/undo-last" % tpl_id, body={})
        check("B3", "撤销上次追加可用，或给出**明确说明**（不是 500）", s < 500,
              "status=%s resp=%s" % (s, str(r)[:160]))
    else:
        print("  [信息] 环境里没有汇总表，B3 跳过")

    # B4 只读能力面
    for path, label in (("/api/stats", "统计"), ("/api/engine/recheck", "引擎重探"),
                        ("/api/dashboard/export", "总览导出"), ("/api/reports", "报表清单")):
        s, r = req("GET", path, timeout=60)
        ok = 200 <= s < 300
        has_body = bool(r)
        check("B4", "%s（%s）可用且返回非空" % (label, path), ok and has_body,
              "status=%s resp=%s" % (s, str(r)[:120]))
    s, r = req("POST", "/api/system/open-folder", body={"target": "data"})
    check("B4", "打开数据目录：成功或**如实报错**（绝不假装打开了）",
          s < 500, "status=%s resp=%s" % (s, str(r)[:140]))


def main(argv=None) -> int:
    global BASE, PASS, FAIL
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8790")
    ap.add_argument("--dead", default="http://127.0.0.1:9", help="用于 A1 的不可达地址")
    ap.add_argument("--skip-ui", action="store_true")
    args = ap.parse_args(argv)
    BASE = args.base
    print("===== 客户端能力 UAT · 失败模式与剩余能力面 =====")
    s, _ = req("GET", "/api/health")
    if s != 200:
        print("  FAIL  后端不可达：%s（HTTP 段无法执行）" % BASE)
        return 2
    if not args.skip_ui:
        run_ui_checks(args)
    run_http_checks()
    print("-" * 62)
    print("----- 结果：%d PASS / %d FAIL -----" % (PASS, FAIL))
    for d in DETAIL:
        print("  ! %s" % d)
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
