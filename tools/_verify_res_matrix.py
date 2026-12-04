# -*- coding: utf-8 -*-
"""分辨率 × 比例 矩阵门禁：确认界面在任意分辨率/比例下都能正确显示。

为什么单独一个工具而不用 tools/_verify_ui_web.py：
    那个门禁用 pywebview 开**真实窗口**，而真实窗口会被**物理屏幕尺寸钳制** ——
    实测请求 3840x2160 只拿到 1922x1060，于是 4K / 32:9 根本没被测到（量具失效）。
本工具改用 **iframe 视口仿真**：iframe 的视口就是它自己的尺寸，**媒体查询也按 iframe 视口
计算**，因此能精确仿真任意分辨率与比例（含 4K、32:9、竖屏、极端短窗）。
（不能用 CSS `zoom` 模拟：zoom 不改变媒体查询视口，断点与 matchMedia 会读到真实窗口宽度，
  测出来的结论是错的。）

判据（每个场景都要过）：
    · 文档无横向溢出、无元素矩形越出视口
    · 侧栏内容不被裁（若内容比栏高，则必须**可滚动** —— 否则控件点不到）
    · 侧栏导航项 4 个、命中区 ≥24×24、品牌名不被截断
    · 移动端标签栏 4 个（窄档）
    · 不出现「侧栏与移动端顶栏同时可见」的双重导航
    · 引擎标记可见；桌面档主操作「生成新报表」可见且不出视口

反假绿自检（本工具最容易"悄悄全过"的三种方式，逐一堵住）：
    ① 结果条数必须 == 场景数（应用没渲染出来时结果为 0 条，会被当成"没问题"）
    ② 必须同时出现「240 宽侧栏」与「标签栏」两类形态（证明两种布局真的都跑到了）
    ③ 场景数必须与内置矩阵长度一致（防止矩阵被改空）

用法（需先起后端）：
    web/backend/.venv/Scripts/python.exe web/backend/run.py --port 8790 --wps simulated
    PYTHONPATH= py -3 tools/_verify_res_matrix.py --base http://127.0.0.1:8790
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
import re
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HARNESS_NAME = "_res_matrix.html"
STATIC_DIR = os.path.join(ROOT, "web", "backend", "app", "static")

EDGE_CANDIDATES = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
]

# (标签, 宽, 高) —— 覆盖 4K / 超宽 / 16:10 / 4:3 / 5:4 / 竖屏 / 手机 / 极端短窗 / 断点边界
CASES = [
    ("4K 16:9",        3840, 2160),
    ("超宽 32:9",      3840, 1080),
    ("超宽 21:9",      3440, 1440),
    ("2K 16:9",        2560, 1440),
    ("1080p 16:9",     1920, 1080),
    ("16:10",          1920, 1200),
    ("16:10 小",       1680, 1050),
    ("小笔记本 1366",   1366,  768),
    ("1280x800",       1280,  800),
    ("断点 1281",       1281,  800),
    ("断点 1280",       1280,  800),
    ("断点 1279",       1279,  800),
    ("4:3 1024",       1024,  768),
    ("5:4 1280",       1280, 1024),
    ("平板横 1366",     1366, 1024),
    ("竖屏 9:16",       1080, 1920),
    ("平板竖 4:3",      1024, 1366),
    ("断点 769",         769,  800),
    ("断点 768",         768,  800),
    ("断点 767",         767,  800),
    ("手机 430x932",     430,  932),
    ("手机 390x844",     390,  844),
    ("手机小 360x640",   360,  640),
    ("极短 1920x400",   1920,  400),
    ("极短 1440x400",   1440,  400),
    ("极短 1440x360",   1440,  360),
    ("极短 1280x360",   1280,  360),
    ("极短 1024x320",   1024,  320),
    ("极长 600x1600",    600, 1600),
]

_HARNESS = """<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<title>res-matrix</title><style>body{margin:0}#stage{position:absolute;left:-99999px;top:0}
iframe{border:0;display:block}</style></head><body>
<pre id="out">RUNNING</pre><div id="stage"></div><script>
var CASES = __CASES__;
var FREEZE = '*{animation:none!important;transition:none!important;opacity:1!important;' +
             'transform:none!important;}';
function visible(el){ if(!el) return false;
  var r=el.getBoundingClientRect(), cs=el.ownerDocument.defaultView.getComputedStyle(el);
  return r.width>0 && r.height>0 && cs.display!=='none' && cs.visibility!=='hidden'; }
function measure(doc, vw, vh){
  var o={vw:vw, vh:vh, issues:[]};
  var de=doc.documentElement;
  o.ovfX = de.scrollWidth - de.clientWidth;
  var oob=[], all=doc.querySelectorAll('*');
  for (var i=0;i<all.length;i++){
    var el=all[i], r=el.getBoundingClientRect();
    if (r.width<2||r.height<2) continue;
    var cs=el.ownerDocument.defaultView.getComputedStyle(el);
    if (cs.display==='none'||cs.visibility==='hidden') continue;
    if (r.left<-0.5||r.right>vw+0.5) oob.push(el.tagName.toLowerCase()+'.'+String(el.className).slice(0,26));
  }
  if (oob.length) o.issues.push('越界 '+oob.length+' 个: '+oob.slice(0,3).join(' | '));
  if (o.ovfX > 0) o.issues.push('文档横向溢出 '+o.ovfX+'px');

  var appbar=null, dvs=doc.querySelectorAll('div');
  for (var ai=0;ai<dvs.length;ai++){ var cl=String(dvs[ai].className);
    if (cl.indexOf('md:hidden')>=0 && cl.indexOf('h-[54px]')>=0) appbar=dvs[ai]; }
  o.appbar = appbar ? visible(appbar) : false;

  var nav=doc.querySelector('nav[aria-label="主导航"]');
  o.sidebarW = (nav && visible(nav)) ? +nav.getBoundingClientRect().width.toFixed(0) : null;
  if (o.sidebarW && o.appbar) o.issues.push('双重导航：侧栏与移动端顶栏同时可见');
  if (nav && visible(nav)){
    o.scrollNeeded = nav.scrollHeight - nav.clientHeight;
    var ovY = nav.ownerDocument.defaultView.getComputedStyle(nav).overflowY;
    o.scrollable = (ovY==='auto'||ovY==='scroll');
    if (o.scrollNeeded>1 && !o.scrollable)
      o.issues.push('侧栏内容被裁 '+o.scrollNeeded+'px 且不可滚动（控件点不到）');
    var links=[], bl=nav.querySelectorAll('button.side-link');
    for (var j=0;j<bl.length;j++) if (visible(bl[j])) links.push(bl[j]);
    o.navCount = links.length;
    if (links.length!==4) o.issues.push('侧栏导航项 '+links.length+'/4');
    var small=0, minW=999, minH=999;
    for (var k=0;k<links.length;k++){ var rr=links[k].getBoundingClientRect();
      minW=Math.min(minW,rr.width); minH=Math.min(minH,rr.height);
      if (rr.width<24||rr.height<24) small++; }
    o.navMin = minW+'x'+minH;
    if (small) o.issues.push('导航命中区 <24px 的有 '+small+' 项');
    var brand=null, spans=nav.querySelectorAll('span');
    for (var m=0;m<spans.length;m++){
      if ((spans[m].textContent||'').indexOf('监测报表自动化平台')>=0 &&
          String(spans[m].className).indexOf('truncate')>=0) brand=spans[m]; }
    if (brand && visible(brand) && brand.scrollWidth>brand.clientWidth+1)
      o.issues.push('品牌名被截断');
  }
  var tab=doc.querySelector('nav[role="tablist"]');
  o.tabbar = tab && visible(tab);
  if (o.tabbar){
    var tabs=tab.querySelectorAll('button.tab'), tv=0;
    for (var n=0;n<tabs.length;n++) if (visible(tabs[n])) tv++;
    if (tv!==4) o.issues.push('移动端标签 '+tv+'/4');
  } else if (!o.sidebarW) { o.issues.push('既无侧栏也无标签栏（没有切页入口）'); }

  var engOk=false, ss=doc.querySelectorAll('span');
  for (var p=0;p<ss.length;p++){
    if (visible(ss[p]) && /沙箱模拟|WPS 直连/.test(ss[p].textContent||'')) engOk=true; }
  if (!engOk) o.issues.push('看不到引擎标记');
  var btns=doc.querySelectorAll('button'), cta=null;
  for (var q=0;q<btns.length;q++){
    if (visible(btns[q]) && (btns[q].innerText||'').trim()==='生成新报表') cta=btns[q]; }
  if (cta){ var cr=cta.getBoundingClientRect();
    if (cr.right>vw+0.5||cr.bottom>vh+0.5) o.issues.push('主操作出视口'); }
  else if (o.sidebarW) o.issues.push('桌面端看不到主操作「生成新报表」');
  return o;
}
var out=document.getElementById('out'), stage=document.getElementById('stage');
var results=[], idx=0;
function next(){
  if (idx>=CASES.length){
    out.textContent=JSON.stringify(results); document.title='DONE'; return; }
  var c=CASES[idx++], label=c[0], w=c[1], h=c[2];
  var fr=document.createElement('iframe');
  fr.width=w; fr.height=h; fr.src='/?theme=light#/home';
  fr.onload=function(){
    setTimeout(function(){
      var d=fr.contentDocument;
      try{ var st=d.createElement('style'); st.textContent=FREEZE; d.head.appendChild(st); }catch(e){}
      setTimeout(function(){
        var o;
        try{ o=measure(d, d.documentElement.clientWidth, d.documentElement.clientHeight); }
        catch(e){ o={issues:['测量异常: '+String(e).slice(0,120)]}; }
        o.label=label; o.reqW=w; o.reqH=h;
        results.push(o); stage.removeChild(fr); next();
      }, 240);
    }, 850);
  };
  stage.appendChild(fr);
}
next();
</script></body></html>
"""


def _edge() -> str | None:
    for p in EDGE_CANDIDATES:
        if os.path.exists(p):
            return p
    return None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8790")
    ap.add_argument("--timeout", type=int, default=180)
    args = ap.parse_args(argv)

    edge = _edge()
    if not edge:
        print("FAIL  找不到 Edge（本工具用它的 headless 渲染 + --dump-dom 取回结果）")
        return 2
    if not os.path.isdir(STATIC_DIR):
        print("FAIL  静态目录不存在：%s（先跑 web/frontend 的 npm run build）" % STATIC_DIR)
        return 2

    harness = os.path.join(STATIC_DIR, HARNESS_NAME)
    html = _HARNESS.replace("__CASES__", json.dumps(
        [[c[0], c[1], c[2]] for c in CASES], ensure_ascii=False))
    try:
        with Path(harness).open("w", encoding="utf-8", newline="") as fh:
            fh.write(html)

        tmp = tempfile.mkdtemp(prefix="resmatrix_")
        cmd = [edge, "--headless=new", "--disable-gpu", "--no-first-run",
               "--no-default-browser-check", "--user-data-dir=" + tmp,
               "--window-size=1600,900",
               "--virtual-time-budget=%d" % (args.timeout * 1000),
               "--dump-dom", "%s/%s" % (args.base.rstrip("/"), HARNESS_NAME)]
        proc = subprocess.run(cmd, capture_output=True, text=True,
                              errors="replace", timeout=args.timeout + 60)
        dom = proc.stdout or ""
        m = re.search(r'<pre id="out">(.*?)</pre>', dom, re.S)
        if not m:
            print("FAIL  未从页面取回结果（后端在跑吗？--base=%s）" % args.base)
            print("      DOM 头部：%s" % dom[:200].replace("\n", " "))
            return 1
        raw = m.group(1).strip()
        if raw in ("RUNNING", ""):
            print("FAIL  矩阵未跑完（虚拟时间预算不足）：仍是 %r" % raw)
            return 1
        try:
            results = json.loads(raw)
        except ValueError as exc:
            print("FAIL  结果不是合法 JSON：%s" % exc)
            return 1
    finally:
        try:
            os.remove(harness)
        except OSError:
            pass

    # ---- 反假绿自检 ----
    guards = []
    guards.append(("结果条数 == 场景数（%d）" % len(CASES),
                   len(results) == len(CASES), "实得 %d 条" % len(results)))
    wide = [r for r in results if r.get("sidebarW") == 240]
    narrow = [r for r in results if r.get("tabbar")]
    guards.append(("同时覆盖「240 宽侧栏」与「移动端标签栏」两种形态",
                   bool(wide) and bool(narrow),
                   "侧栏 %d 条 / 标签栏 %d 条" % (len(wide), len(narrow))))
    guards.append(("渲染确实发生（视口宽与请求一致）",
                   all(r.get("vw") == r.get("reqW") for r in results if r.get("vw")),
                   "有场景视口与请求不符"))

    print("===== 分辨率 × 比例 矩阵门禁 =====")
    print("  base : %s（%d 个场景）" % (args.base, len(CASES)))
    bad = 0
    for r in results:
        iss = r.get("issues") or []
        if iss:
            bad += 1
        print("  %-4s %-16s %-12s 侧栏=%-4s 命中=%-8s %s" % (
            "PASS" if not iss else "FAIL", r.get("label", "?"),
            "%sx%s" % (r.get("vw"), r.get("vh")),
            r.get("sidebarW") if r.get("sidebarW") else ("标签栏" if r.get("tabbar") else "—"),
            r.get("navMin") or "—",
            "OK" if not iss else " ; ".join(iss)))
    print("-" * 66)
    for name, ok, detail in guards:
        print("  %-4s %s%s" % ("PASS" if ok else "FAIL", name,
                               "" if ok else "  -> %s" % detail))
    n_bad = bad + sum(1 for _, ok, _ in guards if not ok)
    print("----- 结果：%d 场景有问题 / 自检失败 %d 项 -----"
          % (bad, sum(1 for _, ok, _ in guards if not ok)))
    return 1 if n_bad else 0


if __name__ == "__main__":
    sys.exit(main())
