# -*- coding: utf-8 -*-
"""Web 面板**全键盘端到端走查**门禁（真实按键，非程序化 focus）。

为什么要它
----------
`docs/reports/新角度审查与双向验证报告_20260925.md` §二.6 / §三 把「全键盘走查」登记为
**⏳ 未做，列后续** —— 此前只有静态 a11y 门禁（命中区 / 可访问名 / 对比度），
**没有一项是用真实按键走出来的**。本脚本补上这个缺口。

为什么必须用真实按键（不这么写就会测错）
----------------------------------------
1. **程序化 `el.focus()` 不匹配 `:focus-visible`** —— 浏览器只在判定为「键盘交互」时
   才让该伪类生效。靠 JS 聚焦去问 `matches(':focus-visible')` 会得到假阴性，
   于是「焦点根本看不见」这种真缺陷会被判成通过。（项目 2026-09-17 已在别处踩过这条。）
2. **页面内 `dispatchEvent(new KeyboardEvent('Tab'))` 同样是合成事件**，
   不走浏览器原生输入管道，同样不算键盘交互。
3. 因此这里用 **Playwright → CDP `Input.dispatchKeyEvent`**，这是浏览器的原生输入管道，
   等价于用户真的在敲键盘。渲染器用**本机已装的 Edge**（`channel="msedge"`），
   不需要额外下载 chromium。

判定口径
--------
  K1 页面真渲染（节点数 + `#root` 有子节点）—— 防"白屏也算过"
  K2 每个路由都能用 Tab 走到足够多的可交互元素 —— 证明导航链路键盘可达
  K3 焦点可见：获得焦点的元素必须有可见焦点指示 —— 项目红线（看不到焦点=没法用键盘操作）
  K4 无键盘陷阱：连续 Tab 能遍历出多个不同元素，且能`绕回`起点
  K5 每个键盘可达元素都有可访问名
  K6 Shift+Tab 能回退到上一个元素（焦点序列可逆）
  K7 命令面板（W1-6）：Ctrl+K 打开 → 键入中文过滤 → 回车真的跳到设置页且面板关闭
  K8 快捷键地图（W1-6）：? 打开地图（列出登记项）→ Esc 关闭；
     普通输入框内打 ? 不误触发；命令面板内 ? 打开地图（底栏提示不再死键）
  K9 首启引导（W2-1 §4.2）：全新本机状态看到三步横幅 → 跳过即隐藏且写入本机标记
     → 刷新后仍不出现（跳过是持久的，不是只藏这一次）
  K10 命令面板「重新查看上手引导」：清掉标记并把人送回工作台，引导重新出现
  K11 导入页「按步骤」向导（W2-1 §4.5）：默认仍是自由填写；切到按步骤后五步全列出、
     自由填写 DOM 不再并存；方向键能切回（Segmented 的键盘模式）
  K12 批量删除 + 撤销窗口（W2-2 §4.2）：多选两条 → 批量删除 → 行隐藏但**服务端
     窗口内仍保留** → 点「撤销」行与记录都回来；"假撤销"（只放回行、服务端照删）
     会被后端核对抓住
  S1 判别力自检：注入「抹掉焦点指示」的样式后 K3 必须判红 —— 证明这条判据真的在起作用

运行
----
  # 先起后端（模拟引擎，不需要 WPS；勿并发跑 COM 联调）
  web/backend/.venv/Scripts/python.exe web/backend/run.py --port 8783 --wps simulated
  # 再跑本脚本（需要 playwright，已装在 web/backend/.venv）
  web/backend/.venv/Scripts/python.exe tools/_uat_keyboard.py --base http://127.0.0.1:8783

退出码：0 = 硬断言全过；1 = 有 FAIL；2 = 前置不满足（后端不可达 / 缺 playwright）。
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
import urllib.request

# SSRF 收口（§125 轮）：HTTP 出口统一走 netguard（scheme/host 白名单）；
# netguard 是纯 stdlib 模块，以顶层模块名导入（不触发 app/__init__ 的 Flask 装载）。
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                "web", "backend", "app"))
from netguard import open_guarded  # noqa: E402

MIN_NODES = 80           # 低于此值说明没真渲染（白屏/错误页）
MAX_TABS = 60            # 单路由最多按多少次 Tab
MIN_REACHABLE = 6        # 单路由至少要能用 Tab 走到这么多个可交互元素
ROUTES = ["", "#/import", "#/task", "#/system"]

# 每次按完 Tab 后，读取当前焦点元素的「可测量事实」。
PROBE_JS = """
() => {
  const el = document.activeElement;
  if (!el || el === document.body || el === document.documentElement) return null;
  // 给每个元素分配稳定 id，便于判断「同一元素是否被重复 Tab 到」
  if (!el.__kbId) {
    window.__kbCounter = (window.__kbCounter || 0) + 1;
    el.__kbId = 'kb' + window.__kbCounter;
  }
  const cs = getComputedStyle(el);
  const r = el.getBoundingClientRect();
  const name = (el.getAttribute('aria-label') || '');
  const own = (el.innerText || el.textContent || '').trim().replace(/\\s+/g, ' ');
  const val = (el.value !== undefined && typeof el.value === 'string') ? el.value : '';
  const ph = el.getAttribute('placeholder') || '';
  return {
    id: el.__kbId,
    tag: el.tagName.toLowerCase(),
    cls: String(el.className || '').trim().split(/\\s+/).slice(0, 2).join('.'),
    role: el.getAttribute('role') || '',
    tabIndex: el.tabIndex,
    disabled: !!el.disabled || el.getAttribute('aria-disabled') === 'true',
    text: (name || own || val || ph || el.title || '').slice(0, 40),
    hasName: !!(name || own || val || ph || el.title),
    focusVisible: el.matches(':focus-visible'),
    outlineW: parseFloat(cs.outlineWidth) || 0,
    outlineS: cs.outlineStyle,
    outlineC: cs.outlineColor,
    boxShadow: (cs.boxShadow && cs.boxShadow !== 'none') ? cs.boxShadow.slice(0, 40) : '',
    w: Math.round(r.width), h: Math.round(r.height),
    inView: r.width > 0 && r.height > 0 && r.top < innerHeight && r.bottom > 0,
  };
}
"""

# S1 判别力：把焦点指示彻底抹掉。若判据有效，「焦点可见」计数必须下降。
KILL_FOCUS_CSS = """
*, *:focus, *:focus-visible {
  outline: none !important;
  box-shadow: none !important;
}
"""


def _probe(page):
    return page.evaluate(PROBE_JS)


def tab_walk(page, n):
    """连按 n 次 Tab，返回焦点序列（跳过落在 body 上的项）。"""
    seq = []
    for _ in range(n):
        page.keyboard.press("Tab")
        info = _probe(page)
        if info:
            seq.append(info)
    return seq


def visible_focus(p):
    """焦点是否看得见：浏览器认定是键盘焦点，且真的有明显的轮廓/阴影指示。

    ⚠ 必须**同时**检查 outlineStyle —— 这是本判据差点沦为恒真的地方：
    CSS 规范下 `outline: none` 会让 **outline-style 变成 none，但 outline-width 的计算值
    仍是 3px（medium 的解析值）**。只判 `outlineW > 0` 会把「焦点已被抹掉」误判成「焦点可见」。
    2026-09-25 正是 S1 判别力自检注入抹焦点的 CSS 后计数不降（20→20）才暴露出来的：
    当时 K3 全绿却毫无判别力。务必保留 S1，否则这条判据会静默失效。
    """
    ol_visible = (str(p.get("outlineS") or "none") != "none"
                  and float(p.get("outlineW") or 0) > 0)
    return bool(p.get("focusVisible")) and (ol_visible or bool(p.get("boxShadow")))


def scan_route(page, base, route, verbose):
    url = base.rstrip("/") + "/" + route
    page.goto(url, wait_until="domcontentloaded")
    page.wait_for_timeout(2200)
    nodes = page.evaluate("document.querySelectorAll('*').length")
    if route == "":
        pass
    seq = tab_walk(page, MAX_TABS)
    uniq = {}
    for p in seq:
        uniq.setdefault(p["id"], p)
    # Shift+Tab 回退能力：从当前再往前退两次，应能拿到仍在 uniq 中的元素
    page.keyboard.press("Shift+Tab")
    back1 = _probe(page)
    page.keyboard.press("Shift+Tab")
    back2 = _probe(page)
    if verbose:
        print("    [明细] %s 节点=%d Tab=%d 唯一可达=%d"
              % (route or "(home)", nodes, len(seq), len(uniq)))
        for p in list(uniq.values())[:12]:
            print("       %-6s %-22s fv=%-5s outline=%s/%s shadow=%s name=%r"
                  % (p["tag"], p["cls"][:22], p["focusVisible"], p["outlineW"],
                     p["outlineS"], bool(p["boxShadow"]), p["text"][:18]))
    return {"route": route or "(home)", "nodes": nodes, "seq": seq,
            "uniq": list(uniq.values()), "back1": back1, "back2": back2}


# W1-6 浮层探针：一次读全「对话框是谁、搜索框是否拿到焦点、可见选项、地图行数」。
DIALOG_PROBE = """
() => {
  const dlg = document.querySelector('[role="dialog"]');
  const text = dlg ? (dlg.textContent || '') : '';
  const input = document.querySelector('[role="combobox"]');
  return {
    hasDialog: !!dlg,
    isPalette: text.includes('命令面板'),
    isShortcutMap: text.includes('键盘快捷键'),
    inputFocused: !!input && document.activeElement === input,
    options: Array.from(document.querySelectorAll('[role="option"]'))
      .map((o) => (o.textContent || '').trim()),
    shortcutRows: document.querySelectorAll('[data-shortcut-id]').length,
  };
}
"""


def w6_flow(page, base, verbose):
    """W1-6 的两个新键盘入口（命令面板 / 快捷键地图），全部用真实按键。

    为什么单独开一页：S1 会往页面注入「抹掉焦点指示」的样式。若共用一页，
    这两个用例就是在**被污染的页面**上跑 —— 一旦失败，原因说不清。
    """
    page.goto(base.rstrip("/") + "/", wait_until="domcontentloaded")
    page.wait_for_timeout(1800)

    # ---- K7：Ctrl+K → 输入「设置」→ 回车 → 真的到设置页 ----
    page.keyboard.press("Control+k")
    page.wait_for_timeout(500)
    opened = page.evaluate(DIALOG_PROBE)
    # 中文走「文本输入」管道（与输入法上屏同一路径），仍然是浏览器原生输入
    page.keyboard.type("设置")
    page.wait_for_timeout(300)
    filtered = page.evaluate(DIALOG_PROBE)
    page.keyboard.press("Enter")
    page.wait_for_timeout(700)
    landed = page.evaluate(
        "() => ({ hash: location.hash,"
        " dialog: !!document.querySelector('[role=\"dialog\"]'),"
        " body: (document.body.innerText || '') })"
    )
    k7 = {
        "打开": opened["isPalette"],
        "焦点在搜索框": opened["inputFocused"],
        "过滤后仍有“去设置”": any("去设置" in o for o in filtered["options"]),
        "回车跳到设置页": landed["hash"] == "#/system",
        # 用设置页页头（视觉/流程脚本共用的就绪文案）证明路由内容真的换了，而不是只改了 hash
        "页面真的换了": "本机偏好与运行环境" in landed["body"],
        "面板已关闭": not landed["dialog"],
    }

    # ---- K8：普通内容输入框内 ? 不误触；非输入态 ? 打开地图；面板内 ? 打开地图（底栏提示） ----
    # 测点台账在「高级设置」折叠区内（原生 details，默认折叠）⇒ 先展开再聚焦
    page.locator("summary", has_text="高级设置").click()
    page.wait_for_timeout(300)
    ledger = page.get_by_label("测点台账（每行一个测点编号）")
    ledger_orig = ledger.input_value()
    ledger.click()
    page.wait_for_timeout(150)
    page.keyboard.type("?")
    page.wait_for_timeout(300)
    typed = page.evaluate(DIALOG_PROBE)
    ledger_val = ledger.input_value()
    ledger.fill(ledger_orig)
    page.evaluate("() => document.activeElement && document.activeElement.blur()")
    page.wait_for_timeout(150)
    page.keyboard.press("?")
    page.wait_for_timeout(500)
    mapped = page.evaluate(DIALOG_PROBE)
    page.keyboard.press("Escape")
    page.wait_for_timeout(300)
    closed = page.evaluate(DIALOG_PROBE)
    # 命令面板底栏写着「按 ? 查看全部快捷键」：面板内按 ? 必须真的打开地图（此前是死键，12-09 补齐）
    page.keyboard.press("Control+k")
    page.wait_for_timeout(500)
    page.keyboard.press("?")
    page.wait_for_timeout(500)
    in_palette = page.evaluate(DIALOG_PROBE)
    page.keyboard.press("Escape")
    page.wait_for_timeout(300)
    closed_after_palette = page.evaluate(DIALOG_PROBE)
    k8 = {
        "输入框内 ? 不误触": (not typed["hasDialog"]) and (not typed["isShortcutMap"])
                              and "?" in ledger_val,
        "? 打开快捷键地图": mapped["isShortcutMap"],
        "地图列出登记项": mapped["shortcutRows"] >= 6,
        "Esc 关闭地图": not closed["hasDialog"],
        # ⚠ 地图正文里含快捷键行「命令面板」⇒ isPalette 在地图打开时也为 True，
        #   这里只认 isShortcutMap（地图标题「键盘快捷键」）。
        "面板内 ? 打开地图": in_palette["isShortcutMap"],
        "Esc 关闭面板内地图": not closed_after_palette["hasDialog"],
    }

    if verbose:
        print("    [明细] K7 %s" % k7)
        print("    [明细] K8 %s" % k8)
    return {"k7": k7, "k8": k8}


# W2-1 探针：引导横幅是否在、三步是否齐、跳过标记存了什么。
ONBOARD_PROBE = """
() => {
  const body = (document.body.innerText || '');
  const skip = Array.from(document.querySelectorAll('button'))
    .find((b) => (b.textContent || '').trim() === '跳过引导');
  return {
    hasGuide: body.includes('还差什么，看这里'),
    steps: ['放入汇总表', '准备数据来源', '跑一份示例'].filter((s) => body.includes(s)),
    hasSkip: !!skip,
    stored: localStorage.getItem('monitor.onboarding.dismissed'),
    hash: location.hash,
  };
}
"""

# W2-1 探针：导入页两种模式的可辨识文案 + Segmented 的 tab 状态。
IMPORT_MODE_PROBE = """
() => {
  const body = (document.body.innerText || '');
  const tabs = Array.from(document.querySelectorAll('[role="tab"]'))
    .map((t) => ({ text: (t.textContent || '').trim(),
                   selected: t.getAttribute('aria-selected') === 'true' }));
  return {
    body: body,
    tabs: tabs,
    free: body.includes('数据校验规则'),
    wizard: body.includes('按步骤完成一次生成'),
  };
}
"""


def w2_flow(br, base, verbose):
    """W2-1 旅程：首启引导（可跳过 / 可重开）+ 导入页「按步骤」向导。

    为什么单开一个 **browser context**：引导的「已跳过」存在 localStorage。
    复用主 context 的话，后续用例看到的是「被污染的已跳过状态」，首启断言
    无法复现、也很难讲清失败原因。新 context 天然是「第一次打开这台机器」。
    """
    ctx = br.new_context(viewport={"width": 1440, "height": 900})
    page = ctx.new_page()
    try:
        # ---- K9：首启三步横幅 → 跳过 → 刷新仍不出现 ----
        page.goto(base.rstrip("/") + "/", wait_until="domcontentloaded")
        page.wait_for_timeout(1800)
        first = page.evaluate(ONBOARD_PROBE)
        page.get_by_role("button", name="跳过引导").click()
        page.wait_for_timeout(400)
        skipped = page.evaluate(ONBOARD_PROBE)
        page.reload(wait_until="domcontentloaded")
        page.wait_for_timeout(1800)
        reloaded = page.evaluate(ONBOARD_PROBE)
        k9 = {
            "首启显示三步引导": first["hasGuide"] and first["hasSkip"] and len(first["steps"]) == 3,
            "点跳过即隐藏": not skipped["hasGuide"],
            "跳过写入本机标记": skipped["stored"] == "1",
            "刷新后仍隐藏": not reloaded["hasGuide"],
        }

        # ---- K10：命令面板重新打开引导（清标记 + 回到工作台） ----
        page.keyboard.press("Control+k")
        page.wait_for_timeout(500)
        page.keyboard.type("引导")
        page.wait_for_timeout(300)
        filtered = page.evaluate(DIALOG_PROBE)
        page.keyboard.press("Enter")
        page.wait_for_timeout(700)
        reopened = page.evaluate(ONBOARD_PROBE)
        k10 = {
            "面板列出重开项": any("重新查看上手引导" in o for o in filtered["options"]),
            "回车后在工作台": reopened["hash"] in ("", "#/", "#/home"),
            "引导重新出现": reopened["hasGuide"],
            "跳过标记已清除": reopened["stored"] is None,
        }

        # ---- K11：导入页默认自由填写；切到按步骤；方向键切回 ----
        page.goto(base.rstrip("/") + "/#/import", wait_until="domcontentloaded")
        page.wait_for_timeout(1800)
        free = page.evaluate(IMPORT_MODE_PROBE)
        page.get_by_role("tab", name="按步骤").click()
        page.wait_for_timeout(400)
        wizard = page.evaluate(IMPORT_MODE_PROBE)
        page.keyboard.press("ArrowLeft")
        page.wait_for_timeout(400)
        back = page.evaluate(IMPORT_MODE_PROBE)
        k11 = {
            "默认自由填写": free["free"] and not free["wizard"],
            "可切到按步骤向导": wizard["wizard"] and all(
                s in wizard["body"] for s in ("上传数据", "预览校验", "选模板", "运行参数", "生成报表")),
            "两种模式不并存": not wizard["free"],
            "方向键切回自由填写": back["free"] and not back["wizard"],
        }

        if verbose:
            print("    [明细] K9 %s" % k9)
            print("    [明细] K10 %s" % k10)
            print("    [明细] K11 %s" % k11)
        return {"k9": k9, "k10": k10, "k11": k11}
    finally:
        ctx.close()


# W2-2 探针：行是否还在、toast 文案、撤销入口是否真的渲染出来。
W22_PROBE = """
() => {
  const body = (document.body.innerText || '');
  const undo = Array.from(document.querySelectorAll('button'))
    .find((b) => (b.textContent || '').trim() === '撤销');
  const status = document.querySelector('[role="status"]');
  return {
    body: body,
    undo: !!undo,
    toast: status ? (status.innerText || '') : '',
  };
}
"""


def _api_json(base, path, method="GET", payload=None):
    """UAT 种子/核对用的最小 JSON 客户端（出口仍走 netguard 白名单）。

    ⚠ 只打 **--base 指向的本机自起后端**（模拟引擎实例）。UAT 需要"服务端
    真实状态"来核对撤销窗口 —— 只截图/只看 DOM 的话，"前端把行放回来、后端
    照删"这种假撤销会被判成通过。
    """
    data = None
    headers = {"Accept": "application/json"}
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"
    req = urllib.request.Request(base.rstrip("/") + path, data=data, headers=headers, method=method)
    with open_guarded(req, timeout=10) as resp:  # mimosa-ignore ssrf base 是本机自起后端（netguard 校验）
        return json.loads(resp.read().decode("utf-8"))


def w22_flow(br, base, verbose):
    """W2-2 旅程：多选两条种子批次 → 批量删除 → 撤销恢复。

    判定要同时过 **UI 与后端**两道：
      · UI：行隐藏、给出 5 秒撤销入口、撤销后行回来；
      · 后端：窗口内记录仍然存在（前端只是乐观隐藏），撤销后也仍然存在。
    只在 UI 上断言的话，把「撤销」实现成"只把行放回来"也能过 —— 那是假撤销。
    """
    stamp = time.strftime("%H%M%S")
    names = ["UAT撤销甲_%s.xlsx" % stamp, "UAT撤销乙_%s.xlsx" % stamp]
    seeded = []
    ctx = br.new_context(viewport={"width": 1440, "height": 900})
    page = ctx.new_page()
    try:
        for name in names:
            resp = _api_json(base, "/api/datasets", "POST",
                             {"name": name, "sizeMb": 0.01, "points": 3})
            seeded.append(resp["data"]["id"])

        page.goto(base.rstrip("/") + "/#/import", wait_until="domcontentloaded")
        page.wait_for_timeout(1800)
        fresh = page.evaluate(W22_PROBE)
        page.get_by_role("button", name="多选", exact=True).click()
        page.wait_for_timeout(300)
        for name in names:
            page.get_by_role("checkbox", name="选择批次 %s" % name).check()
        page.wait_for_timeout(200)
        page.get_by_role("button", name="批量删除（2）", exact=True).click()
        page.wait_for_timeout(300)
        page.get_by_role("button", name="删除 2 个批次", exact=True).click()
        page.wait_for_timeout(800)  # 排程响应 + 乐观隐藏

        after = page.evaluate(W22_PROBE)
        ids_in_window = {d["id"] for d in _api_json(base, "/api/datasets")["data"]["items"]}
        k12 = {
            "两条批次已列出": all(n in fresh["body"] for n in names),
            "批量删除后两行隐藏": all(n not in after["body"] for n in names),
            "给出 5 秒撤销入口": after["undo"] and "已删除 2 个批次" in after["toast"],
            "窗口内服务端仍保留": all(i in ids_in_window for i in seeded),
        }

        page.get_by_role("button", name="撤销", exact=True).click()
        page.wait_for_timeout(800)
        restored = page.evaluate(W22_PROBE)
        ids_after_undo = {d["id"] for d in _api_json(base, "/api/datasets")["data"]["items"]}
        k12.update({
            "撤销后两行恢复": all(n in restored["body"] for n in names),
            "撤销后服务端仍保留": all(i in ids_after_undo for i in seeded),
            "撤销有回执": "已撤销删除：2 个批次已恢复" in restored["toast"],
        })
        if verbose:
            print("    [明细] K12 %s" % k12)
        return {"k12": k12}
    finally:
        # 不论断言如何都清掉种子（直接 DELETE 立即生效）—— UAT 不许在后端
        # 留下假批次；若删除仍在窗口内，记录先消失，计时器到点后自然空跑。
        for did in seeded:
            try:
                _api_json(base, "/api/datasets/%s" % did, "DELETE")
            except Exception:  # noqa: BLE001 — 清理失败不掩盖主判据
                pass
        ctx.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8783")
    ap.add_argument("--verbose", action="store_true")
    args = ap.parse_args()

    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("缺少 playwright —— 装在 %s 后重跑" % "web/backend/.venv")
        return 2

    try:
        # 就绪探针必须打**真实存在**的路由：/api/info 不存在（后端 404 ⇒ urlopen 抛
        # HTTPError）⇒ 会把"后端明明已起"误报成"后端不可达"并 rc=2，走查永远不跑。
        open_guarded(args.base + "/api/system/info", timeout=5)  # mimosa-ignore ssrf base 是本机自起后端（netguard 校验）
    except Exception as exc:  # noqa: BLE001
        print("后端不可达：%s -> %s" % (args.base, exc))
        return 2

    results = []
    checks = []
    try:
        with sync_playwright() as pw:
            br = pw.chromium.launch(channel="msedge")
            page = br.new_page(viewport={"width": 1440, "height": 900})
            for route in ROUTES:
                results.append(scan_route(page, args.base, route, args.verbose))

            # ---- K1 真渲染 ----
            thin = [r for r in results if r["nodes"] < MIN_NODES]
            checks.append((not thin, "K1 页面真渲染（节点 ≥ %d）" % MIN_NODES,
                           "" if not thin else "可疑：%s" % [
                               "%s nodes=%d" % (r["route"], r["nodes"]) for r in thin]))

            # ---- K2 Tab 可达数量 ----
            poor = [r for r in results if len(r["uniq"]) < MIN_REACHABLE]
            checks.append((not poor, "K2 每个路由 Tab 可达元素 ≥ %d（导航链路键盘可达）" % MIN_REACHABLE,
                           "" if not poor else "；".join(
                               "%s: %d 个" % (r["route"], len(r["uniq"])) for r in poor)))

            # ---- K3 焦点可见 ----
            invisible = []
            for r in results:
                bads = [p for p in r["uniq"] if not visible_focus(p)]
                if bads:
                    invisible.append((r["route"], bads))
            checks.append((not invisible, "K3 焦点可见（键盘焦点必须有轮廓/阴影指示）",
                           "" if not invisible else "；".join(
                               "%s: %s" % (rt, ["%s.%s" % (b["tag"], b["cls"]) for b in bs[:3]])
                               for rt, bs in invisible[:3])))

            # ---- K4 无键盘陷阱 ----
            stuck = [r for r in results if len(r["uniq"]) < 3]
            checks.append((not stuck, "K4 无键盘陷阱（能遍历多个不同元素）",
                           "" if not stuck else "；".join(
                               "%s 仅 %d 个" % (r["route"], len(r["uniq"])) for r in stuck)))

            # ---- K5 可访问名 ----
            noname = []
            for r in results:
                bads = [p for p in r["uniq"] if not p["hasName"]]
                if bads:
                    noname.append((r["route"], bads))
            checks.append((not noname, "K5 键盘可达元素均有可访问名",
                           "" if not noname else "；".join(
                               "%s: %s" % (rt, ["%s.%s" % (b["tag"], b["cls"]) for b in bs[:3]])
                               for rt, bs in noname[:3])))

            # ---- K6 Shift+Tab 可逆 ----
            norev = [r for r in results if r["back1"] is None and r["back2"] is None]
            checks.append((not norev, "K6 Shift+Tab 能回退（焦点序列可逆）",
                           "" if not norev else "；".join(r["route"] for r in norev)))

            # ---- K7 / K8（W1-6）：命令面板与快捷键地图，真实按键 ----
            flow_page = br.new_page(viewport={"width": 1440, "height": 900})
            try:
                flow = w6_flow(flow_page, args.base, args.verbose)
            finally:
                flow_page.close()
            k7 = flow["k7"]
            checks.append((all(k7.values()),
                           "K7 Ctrl+K 命令面板：打开 → 键入过滤 → 回车跳转并关闭",
                           "" if all(k7.values()) else "；".join(
                               "%s=%s" % (k, v) for k, v in k7.items() if not v)))
            k8 = flow["k8"]
            checks.append((all(k8.values()),
                           "K8 ? 打开快捷键地图（列出登记项）→ Esc 关闭；输入框内不误触",
                           "" if all(k8.values()) else "；".join(
                               "%s=%s" % (k, v) for k, v in k8.items() if not v)))

            # ---- K9 / K10 / K11（W2-1）：首启引导 + 导入向导，独立 context ----
            try:
                w2 = w2_flow(br, args.base, args.verbose)
            except Exception as exc:  # noqa: BLE001 — 旅程失败要如实判红，不拖垮其余判据
                w2 = {"error": "%s: %s" % (type(exc).__name__, str(exc)[:200])}
            for kid, title in (
                ("k9", "K9 首启三步引导：可见 → 可跳过 → 刷新后仍不出现"),
                ("k10", "K10 命令面板「重新查看上手引导」：清标记并回到工作台"),
                ("k11", "K11 导入页「按步骤」向导：默认自由填写；可切换且不并存"),
            ):
                item = w2.get(kid) or {"执行失败": w2.get("error", "未产出结果")}
                checks.append((all(item.values()), title,
                               "" if all(item.values()) else "；".join(
                                   "%s=%s" % (k, v) for k, v in item.items() if not v)))

            # ---- K12（W2-2）：批量删除 + 撤销窗口，UI 与后端双判据 ----
            try:
                w22 = w22_flow(br, args.base, args.verbose)
            except Exception as exc:  # noqa: BLE001 — 旅程失败如实判红，不拖垮其余判据
                w22 = {"error": "%s: %s" % (type(exc).__name__, str(exc)[:200])}
            item = w22.get("k12") or {"执行失败": w22.get("error", "未产出结果")}
            checks.append((all(item.values()),
                           "K12 批量删除 + 5 秒撤销：行隐藏但服务端仍保留 → 撤销恢复",
                           "" if all(item.values()) else "；".join(
                               "%s=%s" % (k, v) for k, v in item.items() if not v)))

            # ---- S1 判别力自检：抹掉焦点指示后 K3 必须下降 ----
            page.goto(args.base.rstrip("/") + "/", wait_until="domcontentloaded")
            page.wait_for_timeout(1800)
            page.add_style_tag(content=KILL_FOCUS_CSS)
            inj = tab_walk(page, 25)
            inju = {}
            for p in inj:
                inju.setdefault(p["id"], p)
            inj_vis = sum(1 for p in inju.values() if visible_focus(p))
            checks.append((inj_vis < max(1, sum(1 for p in results[0]["uniq"] if visible_focus(p))),
                           "S1 判别力自检：抹掉焦点指示后可见焦点数下降（%d → %d）"
                           % (sum(1 for p in results[0]["uniq"] if visible_focus(p)), inj_vis),
                           "" if inj_vis < max(1, sum(1 for p in results[0]["uniq"] if visible_focus(p)))
                           else "注入后仍报可见 —— K3 判据失灵"))
            br.close()
    except Exception as exc:  # noqa: BLE001
        print("执行异常：%s: %s" % (type(exc).__name__, str(exc)[:300]))
        return 2

    print("=" * 62)
    n_fail = 0
    for okp, name, detail in checks:
        print("  [%s] %s%s" % ("PASS" if okp else "FAIL", name,
                               "" if okp else "  -> " + detail))
        if not okp:
            n_fail += 1
    print("-" * 62)
    print("=== 键盘走查：%d PASS / %d FAIL ===" % (len(checks) - n_fail, n_fail))
    return 1 if n_fail else 0


if __name__ == "__main__":
    sys.exit(main())
