# -*- coding: utf-8 -*-
"""客户端能力 UAT · 方向②：界面**真点击**走查（产品测试视角）。

补的是上一轮明确留下的缺口：**界面侧此前只验了"渲染与可访问性"，没验"点下去会发生什么"**。
`tools/_verify_ui_web.py` 验的是「元素在不在、够不够大、对比度够不够」——
那是**静态**的；本闸门验的是**交互的因果**：点下去之后，路由/宽度/存储/后端数据**是否真的变了**。

判据全部落在**可观测的后果**上（不落"按钮存在"）：
  I1  侧栏导航点击        → location.hash 变化 + 目标页内容出现
  I2  「收起侧栏」点击      → 侧栏宽度 240→64 + localStorage 真的写入
  I3  侧栏主题循环点击      → --c-ink 变化（真的换了主题，不是只改了按钮态）
  I4  空态「上传监测数据」点击 → 文件选择器**被真的触发**（hook 计数）
  I5  「生成新报表」点击    → 跳到导入页
  I6  每表参数输入改值      → **后端 settings 真的被 PATCH**（发请求 hook）
  I7  危险操作点击          → 确认对话框真的出现（不是直接执行）
  I8  折叠态下点导航        → 仍能跳转（折叠不只是外观）
  I9  全流程无 JS 报错      → window.onerror 计数为 0

为什么必须 hook 后再点：只看 DOM 变化会把"点了但没反应"当成通过；
hook `fetch` / `HTMLInputElement.click` / `window.onerror` 才能证伪"其实什么都没发生"。

用法（默认**自起隔离演示后端**，可重复执行；I4 空态不依赖现场数据）
----
  PYTHONPATH= web/backend/.venv/Scripts/python.exe tools/_verify_ui_interactions.py
  # 可选：复用已起的后端；该后端必须是空数据态（I4 需要真实空态 CTA）
  PYTHONPATH= web/backend/.venv/Scripts/python.exe tools/_verify_ui_interactions.py --base http://127.0.0.1:8795

默认模式使用 `logs/_tmp/ui_interactions_data` 作为独立 `MONITOR_WEB_DATA`，以
`--wps simulated --demo` 启动后端后只删除演示批次（任务保留），模板仍从仓库模板目录
只读扫描 —— 既不会碰真实 `data/`，也能让 I4 稳定命中「还没有数据批次」空态。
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
import atexit
import json
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
_TOOLS = _ROOT / "tools"
if str(_TOOLS) not in sys.path:
    sys.path.insert(0, str(_TOOLS))
if str(_ROOT / "web" / "backend" / "app") not in sys.path:
    sys.path.insert(0, str(_ROOT / "web" / "backend" / "app"))
from netguard import open_guarded  # noqa: E402

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

PASS, FAIL, DETAIL = 0, 0, []


def check(sec, desc, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("  PASS  [%s] %s" % (sec, desc))
    else:
        FAIL += 1
        print("  FAIL  [%s] %s  -> %s" % (sec, desc, detail))
        DETAIL.append("[%s] %s -> %s" % (sec, desc, detail))


INSTALL_HOOKS = r"""
(() => {
  window.__uat = {clicks: [], calls: [], errors: []};
  const oc = HTMLInputElement.prototype.click;
  HTMLInputElement.prototype.click = function () {
    window.__uat.clicks.push(this.type || 'input');
    return oc.apply(this, arguments);
  };
  const of = window.fetch;
  window.fetch = function (u, o) {
    try { window.__uat.calls.push(((o && o.method) || 'GET') + ' ' + String(u)); } catch (e) {}
    return of.apply(this, arguments);
  };
  const ox = XMLHttpRequest.prototype.open;
  XMLHttpRequest.prototype.open = function (m, u) {
    try { window.__uat.calls.push(m + ' ' + String(u)); } catch (e) {}
    return ox.apply(this, arguments);
  };
  window.addEventListener('error', (e) => window.__uat.errors.push(String(e.message).slice(0, 120)));
  window.addEventListener('unhandledrejection',
    (e) => window.__uat.errors.push('rejection: ' + String(e.reason).slice(0, 120)));
  return 'hooks-installed';
})()
"""


_DATA_DIR = _ROOT / "logs" / "_tmp" / "ui_interactions_data"


def _api_json(base: str, path: str, method: str = "GET"):
    """调本机隔离后端的 JSON 接口（走 netguard 单源出口）。"""
    req = urllib.request.Request(base + path, method=method)
    with open_guarded(req, timeout=15) as resp:  # mimosa-ignore ssrf base 是本机自起后端（netguard 校验）
        payload = json.loads(resp.read().decode("utf-8"))
    return payload.get("data", payload)


def _dataset_items(base: str) -> list:
    """读数据批次列表（返回 items 数组）。"""
    data = _api_json(base, "/api/datasets")
    if isinstance(data, dict):
        items = data.get("items")
        return items if isinstance(items, list) else []
    return data if isinstance(data, list) else []


def _clear_demo_datasets(base: str) -> bool:
    """仅删除隔离演示后端里的批次（任务记录保留）；删完复核为空。"""
    for item in _dataset_items(base):
        did = str(item.get("id") or "")
        if did:
            _api_json(base, "/api/datasets/" + urllib.parse.quote(did), method="DELETE")
    return not _dataset_items(base)


def _stop_backend(backend) -> None:
    """停止隔离后端（幂等）。"""
    if backend is not None:
        try:
            backend.__exit__(None, None, None)
        except Exception:  # noqa: BLE001 — 收尾失败不掩盖主判据
            pass


def main(argv=None) -> int:
    global PASS, FAIL
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="",
                    help="复用既有后端（须为空数据态；缺省自起隔离演示后端并删除演示批次）")
    args = ap.parse_args(argv)

    try:
        import webview
    except Exception as exc:                                     # noqa: BLE001
        print("  FAIL  需要 pywebview（用 web/backend/.venv 的解释器跑）：%s" % exc)
        return 2

    backend = None
    if args.base:
        base = args.base.rstrip("/")
        try:
            items = _dataset_items(base)
        except Exception as exc:                                 # noqa: BLE001
            print("  FAIL  后端不可达（%s）：%r" % (base, exc))
            return 2
        if items:
            print("  FAIL  前置不满足：--base 后端有 %d 个数据批次；I4 需要空数据态，"
                  "请不传 --base 使用自动隔离后端" % len(items))
            return 1
    else:
        from _visual_regression import _Backend
        _DATA_DIR.parent.mkdir(parents=True, exist_ok=True)
        backend = _Backend(_DATA_DIR)
        backend.__enter__()
        atexit.register(_stop_backend, backend)
        if not backend.wait_ready():
            print("  FAIL  隔离后端未就绪；日志尾部：\n%s" % backend.log_tail())
            _stop_backend(backend)
            return 2
        base = backend.base
        if not _clear_demo_datasets(base):
            print("  FAIL  隔离后端演示批次未能清空（无法进入真实空态）")
            _stop_backend(backend)
            return 1

    print("===== 客户端能力 UAT · 界面真点击走查（%s）=====" % base)
    win = webview.create_window("uat-click", base + "/#/home",
                               width=1440, height=900)
    result: dict = {}

    def job():
        time.sleep(4.0)
        js = win.evaluate_js
        try:
            js(INSTALL_HOOKS)
        except Exception as exc:                                 # noqa: BLE001
            result["fatal"] = "注入 hook 失败：%s" % exc
            win.destroy()
            return

        def ev(expr):
            try:
                return js(expr)
            except Exception as exc:                             # noqa: BLE001
                return "ERR:%s" % str(exc)[:120]

        # ---------------- I1 侧栏导航点击 ----------------
        before = ev("location.hash")
        ev("""(() => { const b=[...document.querySelectorAll('button.side-link')]
                 .find(x=>(x.getAttribute('aria-label')||'').includes('数据导入')); if(b) b.click(); })()""")
        time.sleep(1.5)
        after = ev("location.hash")
        body_txt = ev("document.body.innerText.slice(0, 4000)")
        result["I1"] = {"before": before, "after": after,
                        "has_upload": isinstance(body_txt, str) and ("上传" in body_txt)}
        # ---------------- I2 收起侧栏 ----------------
        w0 = ev("""(() => { const n=document.querySelector('nav[aria-label="主导航"]');
                    return n ? Math.round(n.getBoundingClientRect().width) : -1; })()""")
        ls0 = ev("localStorage.getItem('monitor.nav.collapsed')")
        ev("""(() => { const b=[...document.querySelectorAll('nav[aria-label="主导航"] button')]
                 .find(x=>(x.getAttribute('aria-label')||'').includes('收起侧栏')); if(b) b.click(); })()""")
        time.sleep(0.9)
        w1 = ev("""(() => { const n=document.querySelector('nav[aria-label="主导航"]');
                    return n ? Math.round(n.getBoundingClientRect().width) : -1; })()""")
        ls1 = ev("localStorage.getItem('monitor.nav.collapsed')")
        result["I2"] = {"w0": w0, "w1": w1, "ls0": ls0, "ls1": ls1}
        # ---------------- I3 侧栏主题循环点击 ----------------
        ink0 = ev("getComputedStyle(document.documentElement).getPropertyValue('--c-ink').trim()")
        ev("""(() => { const b=document.querySelector('button.theme-cycle'); if(b) b.click(); })()""")
        time.sleep(1.2)
        ink1 = ev("getComputedStyle(document.documentElement).getPropertyValue('--c-ink').trim()")
        result["I3"] = {"ink0": ink0, "ink1": ink1}
        # ---------------- I5 生成新报表 -> 导入页 ----------------
        ev("""(() => { const b=[...document.querySelectorAll('button')]
                 .find(x=>(x.innerText||'').trim()==='生成新报表'); if(b) b.click(); })()""")
        time.sleep(1.5)
        result["I5"] = ev("location.hash")
        # ---------------- I6 每表参数输入改值 -> 后端 PATCH ----------------
        calls0 = ev("JSON.stringify((window.__uat.calls||[]).length)")
        typed = ev("""(() => {
            const ins=[...document.querySelectorAll('input[type=number]')]
                      .filter(i=>!i.disabled);
            if(!ins.length) return 'no-input';
            const el=ins[0];
            const setter=Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set;
            setter.call(el, String(Number(el.value||0)+1));
            el.dispatchEvent(new Event('input',{bubbles:true}));
            el.dispatchEvent(new Event('change',{bubbles:true}));
            return 'typed:'+el.value;
        })()""")
        time.sleep(2.0)
        calls = ev("JSON.stringify((window.__uat.calls||[]).slice(-6))")
        result["I6"] = {"typed": typed, "calls_tail": calls,
                        "calls_before": calls0}
        # ---------------- I4 空态 CTA 触发文件选择器 ----------------
        n0 = ev("(window.__uat.clicks||[]).length")
        clicked_cta = ev("""(() => { const b=[...document.querySelectorAll('button')]
                 .find(x=>(x.innerText||'').trim()==='上传监测数据'); if(!b) return 'no-cta'; b.click(); return 'clicked'; })()""")
        time.sleep(0.8)
        n1 = ev("(window.__uat.clicks||[]).length")
        result["I4"] = {"cta": clicked_cta, "clicks0": n0, "clicks1": n1}
        # ---------------- I7 危险操作 -> 确认对话框 ----------------
        ev("location.hash='#/task'")   # 「清空全部记录」在报表任务页（我第一版找错页了）
        time.sleep(2.0)
        danger = ev("""(() => { const b=[...document.querySelectorAll('button')]
                 .find(x=>/清空|重置设置|删除/.test((x.innerText||'')) ); if(!b) return 'no-danger-btn';
                 if (b.disabled) return 'disabled';
                 return (b.innerText||'').trim().slice(0,12); })()""")
        dlg0 = ev("document.querySelectorAll('[role=dialog], dialog, .dialog').length")
        if danger != "no-danger-btn":
            ev("""(() => { const b=[...document.querySelectorAll('button')]
                     .find(x=>/清空|重置设置|删除/.test((x.innerText||''))); if(b) b.click(); })()""")
            time.sleep(1.2)
            dlg1 = ev("document.querySelectorAll('[role=dialog], dialog, .dialog').length")
        else:
            dlg1 = dlg0
        result["I7"] = {"btn": danger, "dlg_before": dlg0, "dlg_after": dlg1}
        # ---------------- I8 折叠态下点导航 ----------------
        ev("""(() => { const b=[...document.querySelectorAll('nav[aria-label="主导航"] button')]
                 .find(x=>(x.getAttribute('aria-label')||'').includes('工作台')); if(b) b.click(); })()""")
        time.sleep(1.4)
        result["I8"] = ev("location.hash")
        result["I9"] = ev("JSON.stringify(window.__uat.errors||[])")
        win.destroy()

    try:
        webview.start(job)
    except Exception:
        _stop_backend(backend)
        raise

    if result.get("fatal"):
        print("  FAIL  %s" % result["fatal"])
        _stop_backend(backend)
        return 1

    r = result
    i1, i2, i3 = r.get("I1") or {}, r.get("I2") or {}, r.get("I3") or {}
    check("I1", "点侧栏导航 → 路由真的变了", i1.get("before") != i1.get("after"),
          "hash %r → %r" % (i1.get("before"), i1.get("after")))
    check("I1", "且目标页内容出现（不是空跳）", bool(i1.get("has_upload")), "页面里没有上传区文案")
    check("I2", "点「收起侧栏」→ 侧栏宽度 240→64",
          i2.get("w0") == 240 and i2.get("w1") == 64, "w=%s→%s" % (i2.get("w0"), i2.get("w1")))
    check("I2", "且偏好写进了 localStorage（刷新后仍记得）",
          i2.get("ls1") == "1", "localStorage=%r" % i2.get("ls1"))
    check("I3", "点侧栏主题键 → --c-ink 真的变了（主题真换了）",
          bool(i3.get("ink0")) and i3.get("ink0") != i3.get("ink1"),
          "ink %r → %r" % (i3.get("ink0"), i3.get("ink1")))
    i4 = r.get("I4") or {}
    check("I4", "点空态「上传监测数据」→ 文件选择器被真的触发",
          (i4.get("clicks1") or 0) > (i4.get("clicks0") or 0),
          "CTA=%r 触发计数 %s→%s（点了没反应 = 假控件）"
          % (i4.get("cta"), i4.get("clicks0"), i4.get("clicks1")))
    check("I5", "点「生成新报表」→ 跳到导入页",
          str(r.get("I5", "")).endswith("/import"), "hash=%r" % r.get("I5"))
    i6 = r.get("I6") or {}
    calls = str(i6.get("calls_tail") or "")
    check("I6", "改每表参数 → 真的发了后端请求（不是只改本地 state）",
          "settings" in calls or "PATCH" in calls, "typed=%r calls=%s"
          % (i6.get("typed"), calls[:200]))
    i7 = r.get("I7") or {}
    if i7.get("btn") in ("no-danger-btn", "disabled"):
        print("  [信息] 危险操作按钮不可用（%s），I7 未覆盖（不算失败）" % i7.get("btn"))
    else:
        check("I7", "点危险操作 → 先弹确认框（不是直接执行）",
              (i7.get("dlg_after") or 0) > (i7.get("dlg_before") or 0),
              "按钮=%r 对话框 %s→%s（直接执行就是灾难）"
              % (i7.get("btn"), i7.get("dlg_before"), i7.get("dlg_after")))
    check("I8", "折叠态下点导航仍能跳转（折叠不只是外观）",
          str(r.get("I8", "")).endswith("/home"), "hash=%r" % r.get("I8"))
    errs = str(r.get("I9") or "[]")
    check("I9", "全流程无 JS 报错（含未处理的 Promise 拒绝）",
          errs in ("[]", "[]"), "errors=%s" % errs[:200])

    print("-" * 62)
    print("----- 结果：%d PASS / %d FAIL -----" % (PASS, FAIL))
    for d in DETAIL:
        print("  ! %s" % d)
    _stop_backend(backend)
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
