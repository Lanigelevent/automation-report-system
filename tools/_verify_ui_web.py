# -*- coding: utf-8 -*-
"""Web 面板 UI 门禁：真实渲染后按「可测量事实」判定，而不是靠人眼看截图。

为什么要它
----------
Tkinter 侧早就有 `tests/test_gui_a11y.py`（双主题 WCAG 对比度配对 + 判别力自检），
**Web 侧一份守卫都没有** —— `.card` / `.chip` / `.btn` 全靠人眼。
2026-09-17 的面板 UI 审计实测出多处对比度不达 AA，并与 `docs/用户手册.md` §2.5.2
「两套主题下均满足 WCAG AA」的**公开声明相冲突**。本门禁就是那个缺口的补位。

渲染路径与 exe 完全一致（pywebview + WebView2），只是窗口是审计用的尺寸 ——
**不用 headless 浏览器截图**，因为截图会被入场动画中间帧、最小窗宽裁剪等假象污染
（2026-09-17 两次踩到，见 `docs/reports/面板UI审计报告_20260917.md` §六）。

三个「不这么写就会测错」的关键点（都是实测踩出来的）
----------------------------------------------------
1. **主题必须让应用自己切**（`?theme=` 深链接），不能在外部 `classList.toggle('dark')`：
   `ThemeProvider` 会在任何一次重渲染时按自己的偏好把 class 写回去，
   于是同一次测量里会混进两套主题的颜色（曾量出"前景是暗色 ink、底却是一个不存在的灰"）。
   切完还要**断言 `--c-ink` 与预期一致**（D1 前提自检），否则整场数据都是废的。
2. **必须跳过未渲染元素**：折叠 `<details>` 的子元素 `innerText` 为空，
   但 Chromium 的 `getBoundingClientRect()` 仍返回折叠前的布局尺寸。
   权威判据是 `el.checkVisibility()`。不加这一步会同时制造两类假信号：
   「无可访问名」与「对比度不达标」——2026-09-17 实测各命中一次。
3. **判别力自检不能拿"把某个令牌调浅"来做**：令牌在不同底色上方向相反
   （浅灰配深底反而更易达标），合计会不升反降。改为注入一条必然破坏对比度的样式。

判定口径
--------
**硬断言（不过即判红）**
  D1 主题确实按 `?theme=` 生效（`--c-ink` 校验）—— 测量前提自检
  A1/A2 每个场景横向零溢出、无越界元素
  A3 可交互元素都有可访问名
  A4 页面真渲染（节点数下限 + `#root` 有子节点）—— 防"白屏也算过"
  A5 每种视口都能看到引擎模式徽标 —— 项目红线：绝不让人误判引擎
  A6 可交互元素命中区 ≥24×24（WCAG 2.5.8；`.sr-only` 与 disabled 豁免）
  C1 对比度全部达 AA（命中数必须为 0）
  S1 判别力自检：注入破坏性样式后对比度命中数必须上升

  > C1 是**硬**的：2026-09-17 审计发现的 6 类不达 AA 已全部修掉（命中数 104 → 0），
  > 此时上锁正是时候 —— 先立闸门再调色，才不会复发。排障时可用 `--allow-contrast` 放宽。

运行
----
  # 先起后端（模拟引擎，不需要 WPS）
  MONITOR_WEB_PORT=8781 web/backend/.venv/Scripts/python.exe web/backend/run.py --port 8781 --wps simulated
  PYTHONPATH= web/backend/.venv/Scripts/python.exe tools/_verify_ui_web.py --base http://127.0.0.1:8781

退出码：0 = 硬断言全过；1 = 有 FAIL；2 = 前置不满足（后端不可达）。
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

# SSRF 收口（§125 轮）：HTTP 出口统一走 netguard（scheme/host 白名单）。
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                "web", "backend", "app"))
from netguard import open_guarded  # noqa: E402

# 前提自检：两套主题的 --c-ink 必须不同，用它证明"切主题真的切成功了"
THEME_INK = {"light": "28 28 30", "dark": "245 245 247"}

AUDIT_JS = r"""
(function () {
  const vw = window.innerWidth, de = document.documentElement;
  const res = {
    vw: vw, nodes: document.querySelectorAll('*').length,
    rootChildren: (document.querySelector('#root') || {}).children
      ? document.querySelector('#root').children.length : 0,
    scrollW: de.scrollWidth, overflowX: de.scrollWidth - vw,
    ink: getComputedStyle(de).getPropertyValue('--c-ink').trim(),
    title: document.title,
  };

  /* 未渲染（折叠 details 内 / display:none / content-visibility 隐藏）的元素一律不计。
     不加这一步会把"折叠区里的东西"当成真实可见内容判，两头都错：
     innerText 为空会被判成"无可访问名"，而 rect 仍是折叠前尺寸又会被判成"对比度不达标"。 */
  function rendered(el) {
    if (typeof el.checkVisibility === 'function') {
      return el.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true,
                                  contentVisibilityAuto: true });
    }
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0 && el.offsetParent !== null;
  }

  function sel(el) {
    if (!el || el.nodeType !== 1) return String(el);
    const t = el.tagName.toLowerCase();
    const cls = (typeof el.className === 'string' && el.className)
      ? '.' + el.className.trim().split(/\s+/).slice(0, 2).join('.') : '';
    return t + cls;
  }
  function parse(c) {
    if (!c) return null;
    const m = c.match(/rgba?\(([^)]+)\)/);
    if (!m) return null;
    const p = m[1].split(/[,\s\/]+/).filter(Boolean).map(parseFloat);
    if (p.some(isNaN)) return null;
    return { r: p[0], g: p[1], b: p[2], a: p.length > 3 ? p[3] : 1 };
  }
  function lin(v) { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); }
  function lum(c) { return 0.2126 * lin(c.r) + 0.7152 * lin(c.g) + 0.0722 * lin(c.b); }
  function ratio(a, b) { const la = lum(a), lb = lum(b);
    return (Math.max(la, lb) + 0.05) / (Math.min(la, lb) + 0.05); }
  function over(fg, bg) {
    if (fg.a >= 0.999) return fg;
    return { r: fg.r * fg.a + bg.r * (1 - fg.a), g: fg.g * fg.a + bg.g * (1 - fg.a),
             b: fg.b * fg.a + bg.b * (1 - fg.a), a: 1 };
  }
  function rgb(c) { return 'rgb(' + Math.round(c.r) + ',' + Math.round(c.g) + ',' + Math.round(c.b) + ')'; }
  function effBg(el) {
    let n = el, glass = false;
    while (n && n.nodeType === 1) {
      const cs = getComputedStyle(n);
      const p = parse(cs.backgroundColor);
      if ((cs.backgroundImage && cs.backgroundImage !== 'none')
          || (cs.backdropFilter && cs.backdropFilter !== 'none')) glass = true;
      if (p && p.a > 0.92) return { bg: p, glass: glass };
      if (p && p.a > 0.02) glass = true;
      n = n.parentElement;
    }
    const cs2 = getComputedStyle(document.documentElement);
    return { bg: parse(cs2.backgroundColor) || { r: 255, g: 255, b: 255, a: 1 }, glass: true };
  }

  /* ---- A2 越界元素 ---- */
  const ovf = [];
  document.querySelectorAll('body *').forEach((el) => {
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden' || cs.position === 'fixed') return;
    if (!rendered(el)) return;
    const r = el.getBoundingClientRect();
    if (r.width < 1 || r.height < 1) return;
    if (r.right > vw + 1 || r.left < -1) {
      let n = el.parentElement, scrolls = false;
      while (n && n !== document.body) {
        const c2 = getComputedStyle(n);
        if (c2.overflowX === 'auto' || c2.overflowX === 'scroll') { scrolls = true; break; }
        n = n.parentElement;
      }
      if (!scrolls) ovf.push({ sel: sel(el), left: Math.round(r.left), right: Math.round(r.right) });
    }
  });
  res.overflow = ovf;
  res.overflowCount = ovf.length;

  /* ---- A3 可访问名 ---- */
  const noName = [];
  document.querySelectorAll('button, a[href], [role=button], [role=tab]').forEach((el) => {
    if (!rendered(el)) return;
    let name = (el.getAttribute('aria-label') || '').trim()
      || (el.innerText || '').trim() || (el.getAttribute('title') || '').trim();
    if (!name) noName.push({ sel: sel(el), html: el.outerHTML.slice(0, 80) });
  });
  res.noName = noName;
  res.noNameCount = noName.length;

  /* ---- A6 命中区（WCAG 2.5.8；.sr-only 视觉隐藏与 disabled 豁免）---- */
  const small = [];
  document.querySelectorAll('button, a[href], [role=button], [role=tab], input, select, textarea')
    .forEach((el) => {
      if (!rendered(el)) return;
      if (el.closest('[disabled],[aria-disabled=true]')) return;
      if (el.classList.contains('sr-only')) return;
      const r = el.getBoundingClientRect();
      if (r.width < 1 || r.height < 1) return;
      if (r.width < 24 || r.height < 24) {
        small.push({ sel: sel(el), w: Math.round(r.width), h: Math.round(r.height),
                     text: (el.innerText || el.getAttribute('aria-label') || '').trim().slice(0, 22) });
      }
    });
  res.smallTargets = small;
  res.smallTargetCount = small.length;

  /* ---- C1 对比度（软报告）---- */
  const contrast = [];
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  const seen = new Set();
  let tn;
  while ((tn = walker.nextNode())) {
    const txt = (tn.nodeValue || '').trim();
    if (!txt) continue;
    const el = tn.parentElement;
    if (!el || seen.has(el)) continue;
    seen.add(el);
    const cs = getComputedStyle(el);
    if (!rendered(el)) continue;
    if (el.closest('[disabled],[aria-disabled=true]')) continue;    // WCAG 1.4.3 豁免
    const fs = Math.round(parseFloat(cs.fontSize) * 10) / 10;
    const fw = parseInt(cs.fontWeight, 10) || 400;
    const need = (fs >= 24 || (fs >= 18.66 && fw >= 700)) ? 3.0 : 4.5;
    const fgRaw = parse(cs.color);
    if (!fgRaw) continue;
    const b = effBg(el);
    if (b.glass) continue;                                          // 毛玻璃底测不准
    const fg = over(fgRaw, b.bg);
    const cr = ratio(fg, b.bg);
    if (cr < need) {
      contrast.push({ sel: sel(el), text: txt.slice(0, 26),
                      ratio: Math.round(cr * 100) / 100, need: need,
                      fontSize: fs, weight: fw, fg: rgb(fgRaw), bg: rgb(b.bg) });
    }
  }
  res.contrast = contrast;
  res.contrastCount = contrast.length;
  res.engineBadge = document.body.innerText.indexOf('沙箱模拟') >= 0
    || document.body.innerText.indexOf('WPS 直连') >= 0;
  return JSON.stringify(res);
})()
"""

# 判别力自检用的注入：把卡片内全部文字压成近画布色 —— 无关任何具体令牌，
# 只在验"检测器不是恒真的"。
INJECT_JS = ("(function(){var s=document.createElement('style');"
             "s.id='__contrast_probe';"
             "s.textContent='.card,.card *,.row,.row *{color:#F4F4F6 !important}';"
             "document.head.appendChild(s);return 1;})()")

ROUTES = ["", "#/import", "#/task", "#/points", "#/system"]
VIEWPORTS = [("desktop-1440", 1440, 900), ("narrow-834", 834, 760), ("phone-420", 420, 860)]
THEMES = ["light", "dark"]

MIN_NODES = 80          # 低于此值说明没真渲染（白屏/错误页）


def _wait_js(win, expr, *, timeout=8.0, interval=0.15):
    """轮询页面 JS 条件直到为真（替代固定 sleep，快机器不白等、慢机器不假红）。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if win.evaluate_js(expr):
                return True
        except Exception:  # noqa: BLE001 - 导航切换瞬间 evaluate_js 可能抛错，重试
            pass
        time.sleep(interval)
    return False


def load(win, base, route, theme):
    """整页导航到 (route, theme)，等到渲染完成且主题生效（不靠固定等待时长）。"""
    win.evaluate_js("location.href=%r" % ("%s/?theme=%s%s" % (base, theme, route)))
    route_ok = "true" if not route else "(window.location.hash === %r)" % route
    ready = ("(document.readyState === 'complete' && %s"
             " && document.querySelectorAll('*').length >= %d"
             " && getComputedStyle(document.documentElement).getPropertyValue('--c-ink').trim() === %r)"
             % (route_ok, MIN_NODES, THEME_INK[theme]))
    if not _wait_js(win, ready, timeout=10.0):
        try:
            probe = win.evaluate_js(
                "JSON.stringify({href: location.href, ready: document.readyState,"
                " hash: location.hash, nodes: document.querySelectorAll('*').length,"
                " ink: getComputedStyle(document.documentElement).getPropertyValue('--c-ink').trim(),"
                " title: document.title})")
        except Exception as exc:  # noqa: BLE001
            probe = repr(exc)
        raise RuntimeError("页面未在超时内就绪：%s/%s 实测=%s" % (route or "home", theme, probe))


def sweep(win):
    out = []
    for name, w, h in VIEWPORTS:
        try:
            win.resize(w, h)
        except Exception:  # noqa: BLE001
            pass
        _wait_js(win, "Math.abs(window.innerWidth - %d) <= 1 && Math.abs(window.innerHeight - %d) <= 1"
                 % (w, h), timeout=2.0, interval=0.1)
        time.sleep(0.12)
        try:
            d = json.loads(win.evaluate_js(AUDIT_JS))
        except Exception as exc:  # noqa: BLE001
            d = {"_parse_error": str(exc)[:200]}
        d["scenario"] = name
        out.append(d)
    return out


def run(base, strict_contrast):
    import webview

    results = []
    checks = []
    theme_bad = []
    win = webview.create_window("ui-gate", base + "/", width=1440, height=900)

    def job():
        try:
            _wait_js(win, "document.readyState === 'complete' && document.querySelectorAll('*').length >= %d"
                     % MIN_NODES, timeout=12.0)
            for route in ROUTES:
                for theme in THEMES:
                    load(win, base, route, theme)
                    got = sweep(win)
                    for d in got:
                        d.update(route=route or "home", theme=theme)
                    results.extend(got)
                    inks = {d.get("ink") for d in got}
                    if inks != {THEME_INK[theme]}:
                        theme_bad.append("%s/%s 实测 --c-ink=%s 预期 %s"
                                         % (route or "home", theme,
                                            sorted(x for x in inks if x), THEME_INK[theme]))
                    def _mx(key):
                        return max((d.get(key) or 0) for d in got)
                    print("  [扫描] %-9s %-5s 视口x%d 节点(最小)=%-4s ovX(最大)=%-3s "
                          "对比度(总)=%-3s 小命中区(总)=%-3s 无名(总)=%-3s"
                          % (route or "home", theme, len(got),
                             min((d.get("nodes") or 0) for d in got), _mx("overflowX"),
                             sum((d.get("contrastCount") or 0) for d in got),
                             sum((d.get("smallTargetCount") or 0) for d in got),
                             sum((d.get("noNameCount") or 0) for d in got)))

            checks.append((not theme_bad, "D1 主题按 ?theme= 生效（--c-ink 校验）",
                           "; ".join(theme_bad[:3])))

            bad_ovf = [r for r in results if r.get("overflowX", 0) > 0 or r.get("overflowCount", 0) > 0]
            checks.append((not bad_ovf, "A1/A2 各场景横向零溢出（无越界元素）",
                           "" if not bad_ovf else "越界：%s" % [
                               "%s/%s/%s ovfX=%s n=%s" % (r.get("route"), r.get("theme"),
                                                          r.get("scenario"), r.get("overflowX"),
                                                          r.get("overflowCount")) for r in bad_ovf[:4]]))

            bad_names = [r for r in results if r.get("noNameCount", 0) > 0]
            checks.append((not bad_names, "A3 可交互元素均有可访问名",
                           "" if not bad_names else "; ".join(
                               "%s/%s: %s" % (r.get("route"), r.get("scenario"),
                                              [x["sel"] for x in r.get("noName") or []][:3])
                               for r in bad_names[:3])))

            thin = [r for r in results if r.get("nodes", 0) < MIN_NODES or r.get("rootChildren", 1) < 1]
            checks.append((not thin, "A4 页面真渲染（节点 ≥ %d 且有 #root 子节点）" % MIN_NODES,
                           "" if not thin else "可疑：%s" % [
                               "%s/%s/%s nodes=%s" % (r.get("route"), r.get("theme"),
                                                      r.get("scenario"), r.get("nodes"))
                               for r in thin[:4]]))

            no_badge = [r for r in results if not r.get("engineBadge")]
            checks.append((not no_badge, "A5 每种视口都能看到引擎模式徽标（沙箱模拟 / WPS 直连）",
                           "" if not no_badge else "缺失：%s" % [
                               "%s/%s/%s" % (r.get("route"), r.get("theme"), r.get("scenario"))
                               for r in no_badge[:4]]))

            small_all = [r for r in results if r.get("smallTargetCount", 0) > 0]
            checks.append((not small_all, "A6 可交互元素命中区 ≥24×24（WCAG 2.5.8）",
                           "" if not small_all else "; ".join(
                               "%s/%s: %s" % (r.get("route"), r.get("scenario"),
                                              ["%s %sx%s" % (x["sel"], x["w"], x["h"])
                                               for x in r.get("smallTargets") or []][:3])
                               for r in small_all[:3])))

            # ---- 软报告：对比度 ----
            base_count = sum(r.get("contrastCount", 0) for r in results)
            print("  [报告] 对比度未达 AA 的文本节点命中数（全部场景合计）：%d" % base_count)
            sig = {}
            for r in results:
                for c in r.get("contrast") or []:
                    k = (c["sel"], c["fg"], c["bg"])
                    sig.setdefault(k, {"ratio": c["ratio"], "need": c["need"], "fs": c["fontSize"],
                                       "fw": c["weight"], "text": c["text"], "n": 0})
                    sig[k]["n"] += 1
            for (s, fg, bg), v in sorted(sig.items(), key=lambda x: x[1]["ratio"]):
                print("         %5.2f:1 (需 %.1f)  %-32s %s on %s  [%d 场景]  「%s」"
                      % (v["ratio"], v["need"], s[:32], fg, bg, v["n"], v["text"]))
            if strict_contrast:
                checks.append((base_count == 0, "C1 对比度全部达 AA（命中数须为 0）",
                               "仍有 %d 处未达 AA" % base_count))
            else:
                print("  [报告] 对比度暂列为软项（修完再开 --strict-contrast）")

            # ---- S1 判别力自检 ----
            # 【2026-09-18 修复】原实现是**结构性 flaky**，而且方向随机：
            #   扫描顺序是 `for route: for theme:`，最后一次是 theme=dark，
            #   而这里循环 THEMES 却**不导航**（只是给两次审计贴 light/dark 标签），
            #   于是 `inj_light` 实际取到的是**深色**下的计数；而深色上"近白字"仍达 AA
            #   （命中 0），比不过浅色基线 → 判红。它此前"偶尔绿"只是**导航有没有落定的时序运气**。
            # 改法：让「切主题 → 注入 → 审计」三者**同源** ——
            #   先用与基线相同的机制（`?theme=` 深链接）切到浅色，再注入探针，再审计。
            #   这样 base_light 与 inj_light 才是同一主题、同一页面状态下的两次测量。
            load(win, base, "", "light")
            win.evaluate_js(INJECT_JS)
            _wait_js(win, "document.getElementById('__contrast_probe') !== null", timeout=2.0)
            time.sleep(0.12)
            inj = json.loads(win.evaluate_js(AUDIT_JS))
            win.evaluate_js("var e=document.getElementById('__contrast_probe'); if(e)e.remove();")
            base_light = sum(r.get("contrastCount", 0) for r in results if r.get("theme") == "light")
            inj_light = inj.get("contrastCount", 0)
            checks.append((inj_light > base_light,
                           "S1 判别力自检：注入破坏性样式后（浅色）命中数必须上升",
                           "浅色 注入前 %d → 注入后 %d" % (base_light, inj_light)))
        except Exception as exc:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            checks.append((False, "执行期异常", str(exc)[:200]))
        finally:
            print()
            print("=" * 78)
            for ok, label, detail in checks:
                print("  %-5s %s" % ("PASS" if ok else "FAIL", label))
                if not ok and detail:
                    print("        %s" % detail)
            print("=" * 78)
            failed = [c for c in checks if not c[0]]
            print("----- 结果：%d PASS / %d FAIL -----" % (len(checks) - len(failed), len(failed)))
            win.destroy()
            # 零条 check 不是「零失败」：没量到任何东西不得判通过
            _EXIT["code"] = 0 if (checks and not failed) else 1

    # 默认 1（fail-closed）：只有 job 正常跑完并把判定写进来才可能是 0。
    # 旧默认 0 ⇒ 窗口被提前关闭 / job 中途抛错 / checks 为空时仍返回「通过」。
    _EXIT = {"code": 1}
    webview.start(job)
    return _EXIT["code"]


def main(argv=None):
    ap = argparse.ArgumentParser(description="Web 面板 UI 门禁（真实渲染测量）")
    ap.add_argument("--base", default="http://127.0.0.1:8781", help="后端地址")
    ap.add_argument("--allow-contrast", action="store_true",
                    help="放宽对比度为软报告（只在排障/评估时用；**默认是硬断言**）")
    args = ap.parse_args(argv)
    try:
        open_guarded(args.base + "/api/health", timeout=5).read()  # mimosa-ignore ssrf base 是本机自起后端（netguard 校验）
    except Exception as exc:  # noqa: BLE001
        print("!! 后端不可达（%s）：请先起 web/backend/run.py" % exc)
        return 2
    return run(args.base, not args.allow_contrast)


if __name__ == "__main__":
    raise SystemExit(main())
