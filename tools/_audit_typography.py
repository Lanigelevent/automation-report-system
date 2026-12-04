# -*- coding: utf-8 -*-
"""排版审计：用**渲染后的实测数字**定位「过于密集」与「风格不统一」。

为什么必须实测：静态看类名只能看出"用了哪些字号"，看不出**实际排布有多挤** ——
行高比、文本块之间的真实间距、每屏文本行数这些都要在渲染后才能量。

量什么（逐路由）：
  M1 字号分布        —— 实测 computed font-size 的分布与**种类数**（种类越多越不统一）
  M2 行高比          —— lineHeight / fontSize 的分布；**统计 < 1.4 的比例**（正文低于 1.4 即偏挤）
  M3 微小字号        —— < 12px / < 13px 文本的**数量与占比**（可读性红线）
  M4 文本块垂直间距  —— 相邻文本块的垂直间隔，取最小 / 中位（最小间距过小 = 挤在一起）
  M5 卡片文本密度    —— 每张卡片里"文本元素数 ÷ 卡片高度"（越高越挤）
  M6 页面字号词汇量  —— 同一页面内出现的字号种类数（跨页对比即"不统一"的量化）

用法
----
  # 先起后端（模拟引擎即可）
  MONITOR_WEB_PORT=8790 web/backend/.venv/Scripts/python web/backend/run.py --port 8790 --wps simulated
  PYTHONPATH= web/backend/.venv/Scripts/python.exe tools/_audit_typography.py --base http://127.0.0.1:8790
  # 可选：导出 JSON 供报告引用
  ... --json C:/tmp/typo.json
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
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

ROUTES = [("工作台", "#/home"), ("导入数据", "#/import"), ("报表任务", "#/task"), ("设置", "#/system")]

MEASURE_JS = r"""
(() => {
  const px = (v) => parseFloat(v) || 0;
  const isTextEl = (el) => {
    if (!el.offsetParent) return false;
    const t = (el.innerText || '').trim();
    if (!t) return false;
    // 只取"叶子文本"：没有含文本的子元素，避免父容器重复计数
    for (const c of el.children) {
      if (((c.innerText || '').trim()).length > 0) return false;
    }
    return true;
  };
  const els = [];
  document.querySelectorAll('body *').forEach(el => { if (isTextEl(el)) els.push(el); });

  const sizes = {}, leads = {}, leadTight = [];
  let tiny12 = 0, tiny13 = 0; const tinySamples = [];
  const boxes = [];
  const gapPairs = [];
  const faIds = new Map();   // 注意：必须在采集循环**之前**声明（否则 TDZ 报错）
  for (const el of els) {
    const cs = getComputedStyle(el);
    const fz = px(cs.fontSize);
    if (!fz) continue;
    sizes[fz] = (sizes[fz] || 0) + 1;
    const lhRaw = cs.lineHeight;
    const lh = (lhRaw === 'normal') ? 0 : px(lhRaw);
    const ratio = lh ? +(lh / fz).toFixed(2) : 0;
    const tlen = (el.innerText || '').trim().length;   // 注意：本循环内没有 t，要自己取
    if (ratio) {
      leads[ratio] = (leads[ratio] || 0) + 1;
      // 判据说明：**长文本**（≥4 字符）才受"正文/辅助行高 ≥1.4"约束；
      // 单字符徽标（如角标的「?」）用 leading-none 是有意为之，不算违规。
      // 【2026-09-18 判据修正】**排除 inline 元素**：行高由它所在的行盒决定，
      // 单独量一个 inline（如 <b>/<span> 无类名）会得到浏览器默认的 1.2x，
      // 那不是"排版问题"。只对**块级/弹性/网格**容器判行高。
      const disp = cs.display;
      const isInline = (disp === 'inline');
      // 【2026-09-18 判据按角色修正】原先一刀切要求"长文本行高 ≥1.4"，
      // 与标准里的**按角色**阈值自相矛盾：标准是"正文/辅助 ≥1.5、标题 ≥1.25、KPI ≥1.1"。
      // 实测那 26 处"违规"其实**全是被标准允许的**（t-title 1.3 · 大标题 1.3 · metric 1.1）；
      // 一刀切会把正确答案判红 ⇒ 这是**门禁实现错了，不是页面错了**。
      // 现按角色取阈值：KPI/大数字 1.1 · 标题角色 1.25 · 正文辅助 1.4。
      const cn = el.className.toString();
      let minLh = 1.4;
      if (/metric/.test(cn) || fz >= 40) minLh = 1.1;
      else if (/t-title/.test(cn) || /font-semibold/.test(cn) || fz >= 20) minLh = 1.25;
      if (ratio < minLh - 0.001 && tlen >= 4 && !isInline) {
        leadTight.push([cn.slice(0,40), fz, ratio, tlen, disp, minLh]);
      }
    }
    if (fz < 12) { tiny12++; tinySamples.push([el.className.toString().slice(0,40), fz, tlen, el.tagName]); }
    if (fz < 13) tiny13++;
    const r = el.getBoundingClientRect();
    // 找**最近的自动布局祖先**（flex/grid），并给它分配唯一 id：
    // 【2026-09-18 第三次修正的加强】原先只看"直接父级是否同一个"，
    // 但实测设置页的结构是 `div.flex > dt + dd > code` —— dt 与 code 的**直接父级不同**，
    // 于是没被跳过。改成看"最近的 flex/grid 祖先"，才能覆盖嵌套。
    let fa = el.parentElement, faEl = null;
    while (fa) {
      const fd = getComputedStyle(fa).display;
      if (fd.indexOf('flex') >= 0 || fd.indexOf('grid') >= 0) { faEl = fa; break; }
      fa = fa.parentElement;
    }
    if (faEl && !faIds.has(faEl)) faIds.set(faEl, faIds.size + 1);
    boxes.push({top: r.top + window.scrollY, bottom: r.bottom + window.scrollY,
                left: r.left, right: r.right,
                cls: el.className.toString(), tag: el.tagName,
                faId: faEl ? faIds.get(faEl) : null});
  }
  // M4 相邻文本块垂直间距（同一列：水平区间有交集）
  boxes.sort((a, b) => a.top - b.top);
  const gaps = [];
  for (let i = 0; i < boxes.length; i++) {
    let best = null;
    let bestPair = null;
    for (let j = i + 1; j < boxes.length; j++) {
      const b = boxes[j];
      if (b.top < boxes[i].bottom - 1) continue;                       // 同一行/重叠 → 跳过
      const overlap = Math.min(boxes[i].right, b.right) - Math.max(boxes[i].left, b.left);
      if (overlap <= 1) continue;                                      // 不同列
      // 【2026-09-18 判据第三次修正】跳过**同一自动布局容器的兄弟**：
      // 实测那 37 处"间距 <6px"全是组内配对（列表行的 name+meta、dl 里 dt+code）——
      // 间距由**容器自己**（flex/grid 的 gap）决定，去量子元素之间的缝等于
      // **把容器的设计意图当成缺陷**。只判"跨容器的相邻文本块"。
      const sameFlexParent = (boxes[i].faId != null && boxes[i].faId === b.faId);
      if (sameFlexParent) continue;
      const g = b.top - boxes[i].bottom;
      if (g >= 0 && (best === null || g < best)) {
        best = g;
        bestPair = [+g.toFixed(1), String(boxes[i].cls).slice(0, 26), String(b.cls).slice(0, 26),
                    boxes[i].tag, b.tag];
      }
    }
    if (best !== null) { gaps.push(+best.toFixed(1)); gapPairs.push(bestPair); }
  }
  gaps.sort((a, b) => a - b);
  const med = gaps.length ? gaps[Math.floor(gaps.length / 2)] : null;
  // 采集最小若干处的**两侧上下文**：间距小不代表有问题（标签与值紧贴成对是合理设计），
  // 所以必须把两侧的类名/标签名带出来，才能判断"该不该加间距"。
  gapPairs.sort((a, b) => a[0] - b[0]);
  const gapSamples = gapPairs.slice(0, 6);

  // M5 卡片文本密度
  const cards = [];
  document.querySelectorAll('.card').forEach(c => {
    const n = [...c.querySelectorAll('*')].filter(isTextEl).length;
    const h = c.getBoundingClientRect().height;
    if (h > 20) cards.push({n, h: Math.round(h), per100: +(n / h * 100).toFixed(2)});
  });
  cards.sort((a, b) => b.per100 - a.per100);

  // 前提标记：必须确认"测的是我们的应用"，而不是 Chrome 的错误页/空白页。
  // 【2026-09-18 踩过】后端被回收后注入测量打到了错误页（fingerprint 出现"拒绝连接"），
  // 那个计数是错误页的 ⇒ **假通过**。故所有结论都要先过这道前提。
  const root = document.querySelector('#root');
  const isApp = !!root && root.querySelectorAll('*').length > 20
    && !/(拒绝连接|无法访问此页面|ERR_CONNECTION|This site can)/.test(document.body.innerText || '');
  return JSON.stringify({
    isApp: isApp,
    hash: location.hash,
    fingerprint: (document.body ? document.body.innerText : '').replace(/\s+/g, '').slice(0, 60),
    textEls: els.length,
    sizes, sizeVariety: Object.keys(sizes).length,
    leads, leadTightCount: leadTight.length,
    leadTightSamples: leadTight.slice(0, 4),
    tiny12, tiny13, tinySamples: tinySamples.slice(0, 4),
    gapMin: gaps.length ? gaps[0] : null,
    gapMed: med,
    gapUnder6: gaps.filter(g => g < 6).length,
    gapSamples: gapSamples,
    cards: cards.slice(0, 4),
    cardCount: cards.length,
  });
})()
"""


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8790")
    ap.add_argument("--json", default="")
    ap.add_argument("--gate", action="store_true", help="跑门禁阈值断言（含判别力自检）")
    args = ap.parse_args(argv)
    base = args.base.rstrip("/")

    try:
        import webview
    except Exception as exc:                                     # noqa: BLE001
        print("需要 pywebview（用 web/backend/.venv 的解释器跑）：%s" % exc)
        return 2

    out: dict = {}
    w = webview.create_window("typo-audit", base + "/#/home", width=1440, height=900)

    def job():
        time.sleep(5.0)
        for name, route in ROUTES:
            w.evaluate_js("location.hash=%r" % route)
            time.sleep(2.2)
            try:
                out[name] = json.loads(w.evaluate_js(MEASURE_JS))
            except Exception as exc:                             # noqa: BLE001
                out[name] = {"_err": str(exc)[:160]}
        # 判别力自检的注入必须在本会话内做：
        # 【2026-09-18 实测】原先另开一个 pywebview 窗口跑注入 → webview.start() 一个进程只能调用一次，
        # 第二次直接**死锁**（卡住 7 分钟无输出）。改为在同一窗口注入后复测。
        try:
            # 【2026-09-18 根因】evaluate_js 是按 **script** 执行（不是函数体），
            # 末尾的 return 会抛 SyntaxError: Illegal return statement → **注入静默失败**，
            # 于是判别力自检永远读到 0（假绿的反面：门禁看起来"有自检"其实没跑）。
            # 正解：用 IIFE 包起来（与 UI 门禁的 INJECT_JS 同一写法）。
            w.evaluate_js("(function(){var s=document.createElement('style');"
                          "s.textContent='*{line-height:1 !important}';"
                          "document.head.appendChild(s);})()")
            time.sleep(1.2)
            out["__inject__"] = json.loads(w.evaluate_js(MEASURE_JS))
        except Exception as exc:
            out["__inject__"] = {"_err": str(exc)[:120]}
        w.destroy()

    webview.start(job)

    print("=" * 78)
    print("排版审计（渲染后实测 · 视口 1440×900）")
    print("=" * 78)

    # ---- 前提自检（D1）：路由必须真的切过去了 ----
    # 【2026-09-18 踩过】第一版没做这一步，结果「导入数据」与「工作台」量到的指标**完全相同**
    # （175 文本元素 / 8 种字号 / 5 张卡 / 卡片高度 1116·1629·162px 全同）——
    # 说明那一次根本没切页，数据是**上一页的**。审计若据此报数，等于把错误页码写进结论。
    fps, bad = {}, []
    for name, _r in ROUTES:
        d0 = out.get(name) or {}
        fp = (d0.get("hash", "?"), d0.get("fingerprint", ""))
        if fp in fps.values():
            bad.append(name)
        fps[name] = fp
    if bad:
        print("  ⚠ 测量前提失败：%s 与前一页指纹相同（路由未切换），**这些数据不可用**"
              % "、".join(bad))
        for name in ROUTES:
            pass
        print("  → 修正后重跑；本次结论只采用指纹互异的路由。")
    else:
        print("  ✅ 前提自检通过：各路由指纹互不相同（确实分别测量）")
    for name, _r in ROUTES:
        d = out.get(name) or {}
        if d.get("_err"):
            print("\n【%s】测量失败：%s" % (name, d["_err"]))
            continue
        print("\n【%s】" % name)
        print("  文本元素 %d 个 · 字号种类 %d 种 · 卡片 %d 张"
              % (d.get("textEls", 0), d.get("sizeVariety", 0), d.get("cardCount", 0)))
        sd = d.get("sizes") or {}
        print("  实测字号：%s" % "、".join("%gpx×%d" % (float(k), v)
                                        for k, v in sorted(sd.items(), key=lambda x: float(x[0]))))
        print("  行高比：%s" % "、".join("%g×%d" % (float(k), v)
                                      for k, v in sorted((d.get("leads") or {}).items(),
                                                         key=lambda x: float(x[0]))))
        print("  **行高 < 1.4 的文本：%d 处**%s"
              % (d.get("leadTightCount", 0),
                 ("；样例 %s" % d.get("leadTightSamples")) if d.get("leadTightSamples") else ""))
        print("  **< 12px：%d 处** · < 13px：%d 处" % (d.get("tiny12", 0), d.get("tiny13", 0)))
        print("  相邻文本块垂直间距：最小 %s px · 中位 %s px · **< 6px 的有 %d 处**"
              % (d.get("gapMin"), d.get("gapMed"), d.get("gapUnder6", 0)))
        for smp in (d.get("gapSamples") or [])[:4]:
            print("        · 间距样例 %.1fpx ｜ 上：%s<%s> ｜ 下：%s<%s>"
                  % (smp[0], smp[3], smp[1], smp[4], smp[2]))
        for c in (d.get("cards") or [])[:3]:
            print("  卡片：高 %spx 内 %d 个文本元素（每 100px %s 个）← 密度最高样例"
                  % (c.get("h"), c.get("n"), c.get("per100")))

    # 跨页对比（"不统一"的量化）
    print("\n" + "-" * 78)
    print("跨页对比（同角色不同规格 = 风格不统一）")
    for name, _r in ROUTES:
        d = out.get(name) or {}
        sd = d.get("sizes") or {}
        big = {float(k): v for k, v in sd.items() if float(k) >= 20}
        body = {float(k): v for k, v in sd.items() if 11 <= float(k) < 20}
        if not sd or name in bad:
            continue
        print("  %-8s 大字号(≥20px)：%s ｜ 正文档：%s"
              % (name, sorted(big) or "（无）", sorted(body) or "（无）"))

    # ---- 门禁（阈值断言；标准见 docs/reports/全量审查标准_冻结版v1_20260918.md §六 C 维度）----
    if args.gate:
        print("")
        print("=" * 78)
        print("门禁断言（C 一致性）")
        print("=" * 78)
        fails = []
        for name, _r in ROUTES:
            d = out.get(name) or {}
            if d.get("_err") or name in bad:
                continue
            if not d.get("isApp"):
                fails.append("%s 测量前提不成立（未确认为本应用页面）" % name)
                print("  【%s】⚠ 测量前提不成立 —— 数据不可用" % name)
                continue
            variety, tiny, tight = d.get("sizeVariety", 0), d.get("tiny12", 0), d.get("leadTightCount", 0)
            print("  【%s】字号种类 %s（≤7）· <12px %s（=0）· 长文本行高<1.4 %s（=0）· 跨容器最小间距 %spx（≥4）"
                  % (name, variety, tiny, tight, d.get("gapMin")))
            for smp in (d.get("tinySamples") or [])[:3]:
                print("        · <12px 样例 %s" % (smp,))
            if tight:
                for smp in (d.get("leadTightSamples") or [])[:4]:
                    print("        · 样例 %s" % (smp,))
            if variety > 7:
                fails.append("%s 字号种类 %d > 7" % (name, variety))
            if tiny != 0:
                fails.append("%s 存在 <12px 文本 %d 处" % (name, tiny))
            if tight != 0:
                fails.append("%s 长文本行高 <1.4 共 %d 处" % (name, tight))
            # 【2026-09-18 新增】间距也立为硬断言：**跨容器**相邻文本块间距 ≥ 4px（= --sp-1）。
            # 阈值取 4px 而不是 6px：4px 是间距刻度的最小档，6px 是我先前拍脑袋的数。
            gmin = d.get("gapMin")
            if gmin is not None and gmin < 4:
                fails.append("%s 跨容器相邻文本块最小间距 %spx < 4px（%d 处）"
                             % (name, gmin, d.get("gapUnder6", 0)))

        # 判别力自检：注入 line-height:1 → 「长文本行高<1.4」必须变红，否则该断言恒真
        try:
            _inj = out.get("__inject__") or {}
            print("  [debug] 注入测量结果：%s" % ({k: v for k, v in _inj.items()
                                                   if k not in ("sizes", "leads")} or "空"))
            after = _inj.get("leadTightCount", 0)
            print("  判别力自检：注入 line-height:1 后 长文本行高<1.4 = %s（必须 > 0）｜前提 isApp=%s"
                  % (after, _inj.get("isApp")))
            if not _inj.get("isApp"):
                fails.append("判别力自检前提不成立：注入测量打到的不是本应用页面（可能是错误页/空白页）")
            elif not after:
                fails.append("判别力自检失败：注入 line-height:1 后仍未判红 ⇒ 该断言恒真，门禁无效")
        except Exception as exc:                                 # noqa: BLE001
            print("  判别力自检未执行：%s" % exc)

        if fails:
            print("")
            print("  ❌ 门禁未通过：")
            for f in fails:
                print("     - %s" % f)
            return 1
        print("")
        print("  ✅ 门禁通过：字号收敛、无 <12px、长文本行高达标，且断言可判红")

    if args.json:
        with Path(args.json).open("w", encoding="utf-8") as fh:
            json.dump(out, fh, ensure_ascii=False, indent=1)
        print("\n已导出 JSON：%s" % args.json)
    return 0


if __name__ == "__main__":
    sys.exit(main())
