"""前端**跨页交互** E2E（Wave 3 · W3-1）：真实浏览器点通「生成报表」全旅程 + 跨页/跨层一致性断言。

这一层本来有什么（先把话说准，别低报覆盖）
------------------------------------------
本仓的前端验证不是零：
  · `tools/_visual_regression.py`（W1-5）—— Playwright + 系统 Edge **起真后端**截图，
    5 场景 × 2 主题与入库基线逐像素对拍；它验"长什么样"，**不驱动交互**。
  · `tools/_uat_keyboard.py`（W1-6/W2-1/W2-2）—— 真实按键（CDP `Input.dispatchKeyEvent`）
    走查 K1~K12：焦点可见 / 键盘陷阱 / 命令面板 / 首启引导 / 「自由填写 ⇄ 按步骤」不并存 /
    批量删除 + 5 秒撤销（UI 与后端双判据）。**它是键盘可达性 + 四条功能片段**，且要求
    **人先把后端起在 `--base`**（发版前手跑，见 `tests/run_all_tests.py::_TOOLS_DECLARED`）。
  · `web/frontend` 的 vitest 676 例是**组件级**（jsdom），跨页路由与服务端事实不在它面内。

那还缺什么（本脚本要补的那一块，不是"从零造通道"）
------------------------------------------------
1. **「点生成 ⇒ 任务详情 ⇒ 结果摘要 ⇒ 刷新后仍在」这条最核心的用户旅程没有任何浏览器级断言**：
   API 侧有契约（`test_api_contract.py::test_task_lifecycle_and_event_stream`，五阶段 + 终态 +
   产物落盘），UI 侧有组件测试，但"按钮点下去真的把人带到对的页、显示对的结论、并且那是
   服务端真事实而不是前端内存态"从没被走过一遍。
2. **跨层对账**：界面显示的设置态 ⇄ 后端 store 里同一字段，过去只有单侧测试。
3. **自起后端**：`_uat_keyboard.py` 要人手工起服务 ⇒ 这一层今天"跑不跑"取决于有人记得跑
   （与 W3-2 / W3-4 同一族）。本脚本复用 `_visual_regression._Backend` 自己起、自己收。

判定口径（实跑读数：**36 PASS / 0 FAIL** ⇒ §216 现取；J1~J3 那 20 条是 §204 现取，J4 那 16 条是 §216 新加。改动判据时同步改这里）
--------
  J1 生成全旅程 12 条（J1-1 … J1-11，其中 J1-2 拆成 2a + 2）：导入页就绪 ‖ 演示批次行真的拉回来
     ‖ 目标行内有「生成报表」‖ 点击后 toast「任务已创建」‖ 路由切到 `#/task/t-*` ‖ 详情渲染「执行步骤」
     ‖ 终态徽标「已交付」‖ **后端 `stages` 那 5 步的名字逐个在 DOM 里可见**（不是"数出 5 行"，是
     拿后端的真值去问界面画没画）‖「结果摘要」卡片出现 ‖ 产物文件条目 ≥ 2 ‖ 后端 `result.outcome == ok`
     ‖ 页面无 `NaN`/`undefined`/`Infinity`（并**记下**当时观测到的 ETA 形态，不为 ETA 算法设判据 —— 那归 vitest）
  J2 跨页 + 持久 4 条：任务列表出现该任务标题 ‖ 列表状态也是「已交付」‖ **重新加载后仍在**
     （= 服务端真落盘，不是前端内存态）‖ 工作台 `#/home` 非白屏（可交互元素数 ≥ 下限）
  J3 设置跨层 4 条：初始态 `aria` 可读且 DOM ⇄ `GET /api/system/settings` 一致 ‖ 切换后 toast 与方向一致
     ‖ 切换后两侧**同时**变成新值 ‖ 复位后两侧同时回到初始态
     （两侧真值不同源：一边是浏览器 DOM 的 `is_checked()`，一边是 HTTP JSON。⚠ React 受控组件在 PATCH
     之后**下一次渲染**才更新 ⇒ 必须轮询等收敛，第一版立刻读把这条误报成"没落到服务端"）
  J4 键盘可达与焦点顺序 16 条（1 条登记表自校验 + 5 条路由 × 3 格）—— 台账 W3-7 的 ②③：
     J4-0 登记表自身成立（id 唯一 ‖ kind 合法 ‖ 每条路由 ≥6 条 ‖ 总量 ≥24 条）⇒ 表被掏空即红；
     J4-1 **可达集合 ⇄ tabbable 集合相等**（摸到几个、漏了哪几个逐个点名）—— 不是「≥ N」那种
        计数：31 个里漏 1 个，计数判据照样绿；
     J4-2 **焦点顺序单调** ‖ 无显式**正 tabIndex**（正数会把焦点从 DOM 序里拎出来）‖ 焦点不中途
        掉出文档。相邻重复**不算**倒置 —— `<input type="time">` 一类控件在 Chromium 里吃两次 Tab；
     J4-3 **登记表逐条对账**：每条锚点必须在场、必须真被 Tab 摸到、相对顺序必须符合。
        **两种锚点口径**（§233 · A-19 加的第二种，**没有**放宽第一种）：
        · 精确身份（`aria` / `text`）—— 全场唯一命中；命中两个 ⇒ 红「身份不唯一」。
        · **类锚点**（`aria_prefix` / `text_prefix`）—— 同一前缀的**多实例**（每行一个
          「校验：<批次名>」）：命中 **≥1 且每一个都可达**、**不要求唯一**、**不参与**相对顺序
          （行内先后归 J4-2 单调性）；前缀必须以 `：` 收尾（结构校验会红）。
        文案在页面上却不在可 Tab 集合里 ⇒ 说「被从键盘上摘掉 ⇒ 只能靠鼠标」；连页面都没有 ⇒
        说「登记表在说谎」。两种成因不能混（M1 变异实测到的正是这一刀）。
     边界（别读成「键盘可达已全面看护」）：判的是**桌面 1440×900 + 浅色 + 演示数据**这一套现场；
       窄视口那套底部标签栏（`md:hidden` 的 tablist，走方向键 + roving tabindex）与暗色主题不在
       本格；焦点有没有可见轮廓归 K3。**「行内按钮该带行标识」已由类锚点接管**（台账 A-19 于 §233 闭环）。
     ⚠ 元素身份不能拿可见文案：导入页有 4 个「校验」、设置页有 6 个「复制」，任务列表里
       「查看」每行一个 ⇒ 走位前给每个应当可 Tab 到的元素打**临时序号**（只活在这次会话里）；
       而"每行一个"那一类**现在正靠类锚点**把「都可达」钉住（不是靠文案唯一）。
  S1 `--selftest` **18 格**（§233 现取 + 壳层 absent_routes）：一条都没登记 ⇒ 判红（防空跑冒充通过）‖ 注入假失败 ⇒ 判红 ‖ 全绿 ⇒ 判绿 ‖
     产物齐备且不比源码旧 ⇒ 前置检查返回 None（阴性对照）‖ 产物比源码旧 ⇒ 返回**带理由的 SKIP 文案** ‖
     产物不在场 ⇒ 同样给理由（缺文件不得静默放行）
     ⚠ 造"齐备现场"要落在**仓库之内**（`logs/_tmp/…`）：`_visual_regression._rel()` 按 ROOT 归一路径，
     用系统临时目录会当场抛 ValueError
     ⑦~⑪ 这六格判的是 J4：合成现场（不依赖浏览器）分别钉住「少摸一个 ⇒ 红」‖「表说有、页面没有
     ⇒ 说谎」‖「在页面上但摸不到 ⇒ 摘掉」‖「锚点命中两个 ⇒ 身份不唯一」‖「顺序倒置 ⇒ 红，而
     相邻重复与回绕不红（反向对照）」‖「表被掏空 ⇒ 结构校验红，改回来不红」
     ⑫~⑮（§233 · A-19）判**类锚点**：「两个同前缀实例都可达 ⇒ 零红，且不走唯一性规则」‖
     「这一页一个都没命中 ⇒ 红（不许静默算过）」‖「命中了但有实例摸不到 ⇒ 红并点名」‖
     「前缀不以 `：` 收尾 ⇒ 结构校验红」

退出码：`0` = 全过；`1` = 有 FAIL；`2` = 前置不满足（缺 Playwright / 没有 Edge / 前端未构建
或产物比源码旧 / 后端起不来）⇒ **显式跳过并说明，绝不当通过**（AGENTS 铁律 2）。

为什么不进 CI：需要 Edge + 前端构建产物 + 起真后端 ⇒ 与 `_visual_regression.py` 同一口径
（`tools/_guards.toml` 里 `scope = "local"`）。CI 里跑的是不依赖浏览器的那几把元数据守卫。

用法
----
    web/backend/.venv/Scripts/python.exe tools/_fe_flow_e2e.py            # 四条旅程 + J4
    web/backend/.venv/Scripts/python.exe tools/_fe_flow_e2e.py --verbose  # 打现场文本，便于校准
    web/backend/.venv/Scripts/python.exe tools/_fe_flow_e2e.py --selftest # 判别力自检（不起浏览器）
"""
from __future__ import annotations

# 控制台编码兜底：中文 Windows 默认 cp936，打印 ⇒/✗ 会 UnicodeEncodeError ⇒ "崩"与"判红"
# 不可分。只把不可编码字符降级为替换符（与 tools 下其它脚本同口径）。
try:
    import sys as _sys_c

    for _st_c in (_sys_c.stdout, _sys_c.stderr):
        getattr(_st_c, "reconfigure", lambda **_k: None)(errors="replace")
except Exception:
    pass

import argparse
import json
import os
import re
import shutil
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
TOOLS = ROOT / "tools"
sys.path.insert(0, str(TOOLS))

import _visual_regression as vr

# 出口单源：本机自起后端的读写也走 netguard（与 `_uat_keyboard.py` 同一条口径，
# 免得本脚本变成 `_verify_egress_single_source` 数到的第四处裸 urlopen）。
# netguard 是纯 stdlib 模块 ⇒ 以**顶层模块名**导入（走 `app` 包会触发 Flask 装载）。
sys.path.insert(0, str(ROOT / "web" / "backend" / "app"))
from netguard import open_guarded

DATA_DIR = vr.WORK_DIR / "fe_e2e_data"
TARGET_DATASET = "W37_基坑沉降_原始数据.xlsm"     # store.py::_demo_seed 里 status=validated 的那条
TARGET_TITLE_HINT = "W37_基坑沉降_原始数据 报表"   # App.tsx 建任务时的默认标题（去扩展名 + 「 报表」）
MIN_HOME_INTERACTIVE = 12                          # 工作台"不是白屏"的下限（真实按键走查用的同型判据）
ETA_OK = ("估算中", "预计还需约", "收尾中")        # 进度环 ETA 的三个合法形态（W2-1 §4.4）


class Checks:
    """判据收集器：登记**每一条**断言的名字、结果与实际值。

    刻意把"一条都没登记"判红 —— 空转的 runner 报"0 FAIL"是最容易骗过人的假绿。
    """

    def __init__(self) -> None:
        self.rows: list[tuple[str, bool, str]] = []

    def add(self, name: str, ok: bool, detail: str = "") -> bool:
        self.rows.append((name, bool(ok), detail))
        return bool(ok)

    def failed(self) -> list[tuple[str, bool, str]]:
        return [r for r in self.rows if not r[1]]

    def report(self) -> int:
        """返回退出码：0 全绿 / 1 有红或空跑（空跑不配当绿）。"""
        if not self.rows:
            print("[FE-E2E] FAIL：一条判据都没登记 ⇒ 这就是「空跑」，不当通过")
            return 1
        for name, ok, detail in self.rows:
            tail = "" if ok else ("  —— " + detail if detail else "")
            print("  [%s] %s%s" % ("OK  " if ok else "FAIL", name, tail))
        bad = self.failed()
        print("[FE-E2E] %d PASS / %d FAIL / 共 %d 条"
              % (len(self.rows) - len(bad), len(bad), len(self.rows)))
        if bad:
            print("[FE-E2E] 判红项：%s" % " ‖ ".join(n for n, _o, _d in bad))
            return 1
        return 0


def _api_json(base: str, path: str, method: str = "GET", body: dict[str, Any] | None = None) -> Any:
    """读写本机后端的 JSON（走 netguard 单源出口；返回响应里的 `data` 字段）。"""
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(base + path, data=data, method=method,
                                 headers={"Content-Type": "application/json"} if data else {})
    with open_guarded(req, timeout=15) as resp:  # mimosa-ignore ssrf base 是本机自起后端（netguard 校验）
        payload = json.loads(resp.read().decode("utf-8"))
    return payload.get("data", payload)


def _precondition_problem() -> str | None:
    """前置缺失 ⇒ 返回**带理由的一句话**（调用方据此 rc=2 显式跳过）；齐备 ⇒ None。"""
    return vr._build_freshness_problem() or vr._playwright_missing_reason()


def _text(page: Any) -> str:
    """整页可见文本（只用于判"这段文字在场"，不做逐字基线）。"""
    return page.inner_text("body")


def _wait_any(page: Any, texts: tuple[str, ...], timeout_ms: int = 30000) -> str:
    """等若干文案里任意一个出现，返回命中的那个；超时返回空串。"""
    deadline = time.time() + timeout_ms / 1000.0
    while time.time() < deadline:
        body = _text(page)
        for t in texts:
            if t in body:
                return t
        page.wait_for_timeout(200)
    return ""


def expand_details(page: Any) -> int:
    """按真实用户路径展开页面上的原生 ``<details>``，返回展开数量。

    ⚠ 不是放宽判据，是**够到判据本该覆盖的元素**：``<details>`` 未展开时 Chromium
    用 ``content-visibility: hidden`` 隐藏内部内容 —— 元素仍有布局盒（rect 非零、
    visibility/display 都正常），却**不参与 Tab 顺序**、读屏也读不到。
    ``KB_MARK_JS`` 的可见性判据看不到这一层 ⇒ 会把它们误算进 tabbable 集合，
    于是 J4 报「28 个入口键盘摸不到」、J3 找不到那枚 checkbox（其实都在折叠区里）。
    本仓设置页 §270 把低频子卡收进「高级设置」折叠区，展开等价于用户点了一下 summary。
    """
    return int(page.evaluate(
        "() => { const ds = [...document.querySelectorAll('details')];"
        " ds.forEach(d => { d.open = true }); return ds.length }"))


def _wait_until(fn: Any, want: bool, timeout_ms: int = 6000) -> bool:
    """轮询等 DOM 状态变成 `want`（React 受控组件在 PATCH 之后**下一次渲染**才更新，
    立刻读会读到旧值 —— 第一版就是这么误报成"没落到服务端"的）。到点仍不是 ⇒ False。"""
    deadline = time.time() + timeout_ms / 1000.0
    while time.time() < deadline:
        try:
            if fn() is want:
                return True
        except Exception:
            pass
        time.sleep(0.15)
    return False


def flow_generate_journey(page: Any, base: str, c: Checks, verbose: bool) -> str | None:
    """J1：导入页点「生成报表」⇒ 详情 ⇒ 阶段齐 ⇒ 终态 ⇒ 摘要 ⇒ 产物。返回任务 id（拿不到则 None）。"""
    page.goto(base + "/#/import", wait_until="domcontentloaded")
    c.add("J1-1 导入页就绪", bool(_wait_any(page, ("导入原始监测数据",))), "未见「导入原始监测数据」")
    # 批次行是**异步**拉回来的（页面标题先到、数据后到），所以先等行出现再断言具体那一条。
    page.wait_for_selector("div.row", timeout=20000)
    c.add("J1-2a 演示批次真的拉回列表（行 > 0）", page.locator("div.row").count() > 0,
          "20s 内没有任何批次行")
    if verbose:
        print("    [明细] 导入页行数=%d；片段：%s"
              % (page.locator("div.row").count(), _text(page)[:300].replace("\n", " ⏎ ")))

    _wait_any(page, (TARGET_DATASET,), 20000)
    row = page.locator("div.row").filter(has_text=TARGET_DATASET).first
    if row.count() == 0:
        c.add("J1-2 目标批次行存在", False, "列表里没有 %s" % TARGET_DATASET)
        return None
    c.add("J1-2 目标批次行存在（已校验 ⇒ 有生成入口）",
          row.get_by_role("button", name=re.compile(r"^生成报表：")).count() == 1,
          "该行没有「生成报表：<批次名>」按钮（说明 status 不是 validated）")

    row.get_by_role("button", name=re.compile(r"^生成报表：")).first.click()
    hit = _wait_any(page, ("任务已创建",), 12000)
    c.add("J1-3 点击后给出「任务已创建」反馈", hit == "任务已创建", "toast 没出现（实际路由 %s）" % page.evaluate("location.hash"))

    hash_now = str(page.evaluate("location.hash"))
    c.add("J1-4 路由切到该任务详情页", hash_now.startswith("#/task/t-"), "hash=%s" % hash_now)
    task_id = hash_now.split("/")[-1] if hash_now.startswith("#/task/") else ""
    if not task_id:
        return None

    c.add("J1-5 详情页渲染「执行步骤」", bool(_wait_any(page, ("执行步骤",), 20000)),
          "详情页没渲染执行步骤")

    hit = _wait_any(page, ("已交付",), 60000)
    c.add("J1-6 终态徽标为「已交付」（事件流真的推进到 succeeded）", hit == "已交付", "60s 内没到终态")

    detail = _api_json(base, "/api/tasks/%s" % task_id)
    stage_names = [str(s.get("name") or "") for s in (detail.get("stages") or []) if s.get("name")]
    body = _text(page)
    missing = [n for n in stage_names if n not in body]
    c.add("J1-7 后端说有几步，界面就画出几步（%d 步逐个可见）" % len(stage_names),
          len(stage_names) == 5 and not missing,
          "后端 stages=%s ‖ 界面缺=%s" % (stage_names, missing))

    # 2026-11-13 判据同步：TaskDetail 给 ResultSummaryBar 传 title="执行结果"，
    # 覆盖了组件默认文案「结果摘要」⇒ 界面实际出现的是「执行结果」。断言强度不变：
    # 仍要求刚跑完的新任务真的渲染出结果条（不为旧任务摆空壳）。
    c.add("J1-8 「执行结果」卡片出现", bool(_wait_any(page, ("执行结果",), 10000)),
          "结果条没渲染（旧任务没有 result ⇒ 不渲染空壳是设计，但刚跑完的新任务必须有）")
    c.add("J1-9 产物文件条目 ≥ 2（界面说有，后端也得有）",
          len(detail.get("files") or []) >= 2, "files=%d" % len(detail.get("files") or []))
    c.add("J1-10 后端结论是 ok（摘要条不许在 warn/bad 上仍摆成功语气）",
          (detail.get("result") or {}).get("outcome") == "ok",
          "result=%s" % json.dumps(detail.get("result"), ensure_ascii=False)[:180])
    junk = [w for w in ("NaN", "undefined", "Infinity") if w in body]
    seen_eta = [t for t in ETA_OK if t in body]
    c.add("J1-11 页面无 NaN/undefined/Infinity 泄漏（ETA 形态=%s）" % (seen_eta or ["未观测到三态文案"]),
          not junk, "出现 %s" % junk)
    return task_id


def flow_cross_page(page: Any, base: str, task_id: str, c: Checks) -> None:
    """J2：任务列表 ⇄ 详情 ⇄ **刷新后**仍在（服务端真事实，不是前端内存态）。"""
    page.goto(base + "/#/task", wait_until="domcontentloaded")
    c.add("J2-1 任务列表出现该任务标题", bool(_wait_any(page, (TARGET_TITLE_HINT,), 20000)),
          "列表里没有「%s」" % TARGET_TITLE_HINT)
    c.add("J2-2 列表里的状态也是「已交付」", "已交付" in _text(page), "列表状态没跟上")

    page.reload(wait_until="domcontentloaded")
    c.add("J2-3 **重新加载后**该任务仍在列表（= 已落盘，不是前端内存态）",
          bool(_wait_any(page, (TARGET_TITLE_HINT,), 20000)), "刷新后任务消失")

    page.goto(base + "/#/home", wait_until="domcontentloaded")
    n = page.locator("button, a, input, [role=button]").count()
    c.add("J2-4 工作台非白屏（可交互元素 ≥ %d）" % MIN_HOME_INTERACTIVE, n >= MIN_HOME_INTERACTIVE,
          "只数到 %d 个" % n)


def flow_settings_parity(page: Any, base: str, c: Checks) -> None:
    """J3：演练模式开关 —— DOM 状态 ⇄ `GET /api/system/settings` 逐字段对账（两侧不同真值）。

    开关本体是 `ui.tsx::Toggle`：`<input type=checkbox class="sr-only">` 被 `<label htmlFor>`
    包住，可访问名 = 那段 label 文案。**点 checkbox 会因 sr-only 被判"不可见"** ⇒ 点 label
    （浏览器原生行为：点标签等于点控件），状态用 `is_checked()` 读（DOM 真值，不是类名猜测）。
    """
    page.goto(base + "/#/system", wait_until="domcontentloaded")
    # §270 起「数据校验」等低频子卡收进原生 <details> 高级设置（默认折叠）。
    # 折叠时内部控件被 content-visibility:hidden 挡在可见性/Tab 之外 ⇒ 判据须按
    # 真实用户路径先展开，才读得到那枚 checkbox。不是放宽：J3 的四条 DOM⇄后端
    # 对账一条不少，恢复的是 J3-1 失败时提前 return 而跳过的 3 条。
    # ⚠ 展开前必须等 React 首屏：domcontentloaded 时 <details> 还没渲染，
    # 实测「立即展开」拿到 0 个 details、只有 1 个 checkbox，等 1s 才是 2 个 / 4 个。
    page.wait_for_selector("text=本机偏好与运行环境", timeout=20000)
    expanded = expand_details(page)
    if expanded < 1:
        c.add("J3-0 高级设置折叠区在场", False,
              "一个 <details> 都没找到 ⇒ DOM 变了，不能当成「没有折叠区」放行")
        return
    page.wait_for_timeout(300)
    _wait_any(page, ("演练模式",), 20000)
    box = page.get_by_role("checkbox", name="演练模式")
    label = page.locator("label").filter(has_text="演练模式").first
    if box.count() == 0 or label.count() == 0:
        c.add("J3-1 演练模式开关可读（checkbox + label 都在）", False,
              "设置页里找不到那个开关（DOM 变了 ⇒ 判据要跟着改，别悄悄少一条）")
        return

    def dom_state() -> bool:
        return bool(box.first.is_checked())

    def api_state() -> bool:
        return bool(_api_json(base, "/api/system/settings").get("preferSimulation"))

    before = dom_state()
    c.add("J3-1 开关的 DOM 状态可读，且初始态 DOM ⇄ 后端一致", before == api_state(),
          "DOM=%s 后端=%s" % (before, api_state()))

    label.click()
    want = not before
    hit = _wait_any(page, ("已开启演练模式", "已关闭演练模式"), 8000)
    expect_toast = "已开启演练模式" if want else "已关闭演练模式"
    c.add("J3-2 切换后 toast 与方向一致", hit == expect_toast,
          "toast=%r 期望=%r" % (hit, expect_toast))
    dom_converged = _wait_until(dom_state, want)
    c.add("J3-3 切换后 DOM ⇄ 后端同时变成新值（写真的落到了服务端）",
          dom_converged and api_state() is want,
          "DOM=%s（等 6s 后）后端=%s 期望=%s" % (dom_state(), api_state(), want))

    label.click()      # 复位：不给下一轮留状态（临时库每次新造，但"靠每次新库"不是判据）
    _wait_any(page, ("已开启演练模式", "已关闭演练模式"), 8000)
    back = _wait_until(dom_state, before)
    c.add("J3-4 复位后回到初始态", back and api_state() is before,
          "DOM=%s 后端=%s 期望=%s" % (dom_state(), api_state(), before))


# --------------------------------------------------------------------------- #
# J4 · 键盘可达登记表 ⇄ 真实 Tab 走位（Wave 3 · W3-7 ②③ ‖ §216）
# --------------------------------------------------------------------------- #
# 这一格补的不是「键盘到底能不能用」（`_uat_keyboard.py` 的 K1~K12 已经在真按键上验过），而是两件事：
#   ② 焦点顺序 —— 此前只有「Tab 可达元素 ≥ N」（K2）这种**计数**判据：31 个可 Tab 元素里摸到 30 个
#      照样 ≥ N，顺序错了也照样绿。本格改成**集合相等 + 相对顺序**。
#   ③ 「全部交互入口都能被键盘到达」的**会红的登记表判据** —— 抄 `lib/shortcuts.ts` 那个形状：
#      登记项与实测**逐条对账**，漏一项即红；不是"数一数有几个 aria 属性"。
# 身份口径是探针量出来的，不是想的（v1 探针在这里翻过车）：可见文案**不唯一** —— 导入页有 4 个
# 「校验」、设置页有 6 个「复制」，拿文案当身份会让去重逻辑提前收工，把 26 步当成全部（DOM 里
# tabbable 实为 31/44）。所以走位前给每个"应当可 Tab 到"的元素打**临时序号**（只活在这次会话里，
# 不改源码、不入库），两侧真值同源于同一批 DOM 节点，才谈得上集合相等。
# 另一条实测形状：`<input type="time">` 这类控件在 Chromium 里**吃两次 Tab**（内部时分两段）⇒
# 走位序列会出现相邻重复。判据按「单调不减」而不是「严格等于 0..N-1」，否则会把浏览器行为判成缺陷
# （S 组反向对照格把这条钉住）。
MIN_ANCHORS_PER_ROUTE = 6    # 每条路由（壳层 + 本页）至少登记几条锚点：表被删空 = 没判 ⇒ 红
MIN_TOTAL_ANCHORS = 24       # 登记表总量下限（§216 现取 32 条 ⇒ 取七成半）
#: 合法 kind（§233 · A-19 加了后两种「类锚点」）：精确身份 = 全场唯一命中；
#: 类锚点 = 同一前缀的**多实例**（每行一个「校验：批次名」），判的是「≥1 且**全部**可达」。
KB_KINDS = ("aria", "text", "aria_prefix", "text_prefix")
#: 类锚点前缀的收尾符（行上下文一律用全角冒号分隔 ⇒ 前缀必须收在这里，别用更短的前缀）。
KB_PREFIX_SEP = "："

# 壳层锚点：五条路由都必须在场，且**按这个相对顺序**出现（导航 → 命令面板 → 主题 → 收起侧栏 → 主 CTA）。
KB_SHELL_ANCHORS: tuple[dict[str, str], ...] = (
    {"id": "shell.nav.home", "kind": "aria", "label": "工作台"},
    {"id": "shell.nav.import", "kind": "aria", "label": "数据导入"},
    {"id": "shell.nav.task", "kind": "aria", "label": "报表任务"},
    {"id": "shell.nav.system", "kind": "aria", "label": "设置"},
    {"id": "shell.palette", "kind": "aria", "label": "打开命令面板，Ctrl K"},
    {"id": "shell.theme.auto", "kind": "aria", "label": "跟随系统"},
    {"id": "shell.theme.light", "kind": "aria", "label": "亮色"},
    {"id": "shell.theme.dark", "kind": "aria", "label": "暗色"},
    {"id": "shell.collapse", "kind": "aria", "label": "收起侧栏"},
    # §516/§549 之后侧栏顶部二级栏的全局主操作文案是「去导入数据」（文案避免让人误以为点一下就出报表）；
    # §549 起导入页不再显示这条冗余 CTA（它就是跳导入页自身）⇒ 仅 import 路由不在场。
    {"id": "shell.cta.import", "kind": "text", "label": "去导入数据", "absent_routes": ("import",)},
)

# 本页锚点（顺序即**期望的相对顺序**）：全部取 §216 探针在同一批夹具上的实测唯一命中。
KB_ROUTE_ANCHORS: dict[str, tuple[dict[str, str], ...]] = {
    "home": (
        # §516 改版后「导出总览」在 PageHeader 右侧 → DOM 序在主卡之前；
        # §549 起首启引导成功后自动收起，「跳过引导」在旅程后不在场 ⇒ 不再登记为常驻锚点
        # （它只在首启且未完成任何任务时出现，由 UAT 首启用例覆盖）。
        {"id": "home.export", "kind": "text", "label": "导出总览"},
        {"id": "home.mode.summary", "kind": "text", "label": "直接用汇总表生成"},
        {"id": "home.mode.rerun", "kind": "text", "label": "重跑某一期"},
        {"id": "home.batch.all", "kind": "text", "label": "查看全部任务"},
    ),
    "import": (
        {"id": "import.mode.free", "kind": "text", "label": "自由填写"},
        {"id": "import.pick.file", "kind": "text", "label": "选择文件"},
        {"id": "import.pick.multi", "kind": "text", "label": "多选"},
        {"id": "import.help.where", "kind": "aria", "label": "上传的文件存在哪"},
        # §233 · A-19：批次行的三个动作（每行一个 ⇒ 类锚点；可访问名带批次名）
        {"id": "import.row.validate", "kind": "aria_prefix", "label": "校验："},
        {"id": "import.row.generate", "kind": "aria_prefix", "label": "生成报表："},
        {"id": "import.row.delete", "kind": "aria_prefix", "label": "删除："},
    ),
    "task-list": (
        {"id": "tasklist.create", "kind": "text", "label": "去创建任务"},
        {"id": "tasklist.clear", "kind": "text", "label": "清空全部记录"},
        # ✅ §233 · A-19：行内「查看」原来是**可辨识性**缺陷（每行一个、可访问名不含行标识）
        #    而不是可达性缺陷 —— 修法是给 aria-label 带上任务标题，然后**登记成类锚点**
        #    （同一前缀 ≥1 且全部可达），而不是把唯一性规则放宽。
        {"id": "tasklist.row.view", "kind": "aria_prefix", "label": "查看："},
    ),
    "task-detail": (
        {"id": "taskdetail.rerun", "kind": "text", "label": "重新执行"},
        {"id": "taskdetail.download", "kind": "text", "label": "下载报表"},
        {"id": "taskdetail.preview", "kind": "text", "label": "在本页预览"},
    ),
    "settings": (
        {"id": "system.points", "kind": "aria", "label": "测点台账（每行一个测点编号）"},
        {"id": "system.allowdirs", "kind": "aria", "label": "允许的目录（每行一个目录路径）"},
        # §312：展开「高级设置」后「导出诊断包」在设置页与崩溃提示横幅各有一处
        # ⇒ 精确 text 锚点命中 2 个（身份不唯一）。按本脚本自己写的两条修法之一
        # （「要么改用 aria、要么把这条从登记表里去掉」）去掉该锚点：
        # 两个按钮仍由 J4-1「tabbable 集合 ⇄ 走位集合相等」逐个覆盖，
        # 表内其余锚点 + 总量 34 条仍高于 6/24 两条防恒真下限，**不是少验一条**。
        {"id": "system.admin.note", "kind": "text", "label": "管理员配置说明"},
        {"id": "system.rescan", "kind": "text", "label": "重新扫描"},
        {"id": "system.reprobe", "kind": "text", "label": "重新探测引擎"},
        {"id": "system.keymap", "kind": "text", "label": "查看快捷键地图"},
        # §233 · A-19：设置页每行一个「复制」（路径多行 ⇒ 类锚点，可访问名带这一行的标签）
        {"id": "system.row.copy", "kind": "aria_prefix", "label": "复制："},
    ),
}

KB_MARK_JS = r"""
() => {
  const sel = 'a[href],button,input,select,textarea,[tabindex],summary,[contenteditable="true"]';
  const rows = [];
  let i = 0;
  for (const e of document.querySelectorAll(sel)) {
    if (e.tabIndex < 0 || e.disabled) continue;
    const r = e.getBoundingClientRect();
    const st = getComputedStyle(e);
    if (r.width < 1 || r.height < 1 || st.visibility === 'hidden' || st.display === 'none') continue;
    e.setAttribute('data-kbprobe', String(i));
    rows.push({i, tag: e.tagName.toLowerCase(),
               role: e.getAttribute('role') || '',
               aria: e.getAttribute('aria-label') || '',
               text: ((e.innerText || e.value || '') + '').trim().replace(/\s+/g, ' ').slice(0, 40)});
    i += 1;
  }
  return rows;
}
"""

KB_READ_JS = r"""
() => {
  const a = document.activeElement;
  if (!a || a === document.body || a === document.documentElement)
    return {i: -1, tag: 'BODY', aria: '', text: ''};
  const v = a.getAttribute && a.getAttribute('data-kbprobe');
  return {i: v === null ? -2 : Number(v),
          tag: a.tagName.toLowerCase(),
          aria: a.getAttribute('aria-label') || '',
          text: ((a.innerText || a.value || '') + '').trim().replace(/\s+/g, ' ').slice(0, 40)};
}
"""

KB_PRESENCE_JS = r"""
() => {
  const sel = 'a[href],button,input,select,textarea,[tabindex],summary,[contenteditable="true"]';
  const out = [];
  for (const e of document.querySelectorAll(sel)) {
    const r = e.getBoundingClientRect();
    const st = getComputedStyle(e);
    if (r.width < 1 || r.height < 1 || st.visibility === 'hidden' || st.display === 'none') continue;
    out.push({tag: e.tagName.toLowerCase(), role: e.getAttribute('role') || '',
              aria: e.getAttribute('aria-label') || '',
              text: ((e.innerText || e.value || '') + '').trim().replace(/\s+/g, ' ').slice(0, 40),
              tabbable: e.tabIndex >= 0 && e.disabled !== true});
  }
  return out;
}
"""


KB_POSITIVE_TABINDEX_JS = r"""
() => {
  const out = [];
  for (const e of document.querySelectorAll('[tabindex]')) {
    const t = Number(e.getAttribute('tabindex'));
    if (t > 0) out.push({t, aria: e.getAttribute('aria-label') || '',
                         text: ((e.innerText || '') + '').trim().slice(0, 24)});
  }
  return out;
}
"""


def kb_anchors(route_id: str) -> list[dict[str, str]]:
    """该路由的登记项 = 壳层 + 本页（列表顺序即期望的相对顺序）。

    壳层项可带 ``absent_routes``：该入口在设计上只在该路由隐藏（如导入页隐藏跳导入页的
    CTA），其余路由仍逐条对账。隐藏列表本身写进登记表，新增隐藏就会在其它路由判红。
    """
    shell = [a for a in KB_SHELL_ANCHORS if route_id not in a.get("absent_routes", ())]
    return shell + list(KB_ROUTE_ANCHORS.get(route_id, ()))


def kb_registry_problems() -> list[str]:
    """登记表**自身**的结构校验（纯函数，不需要浏览器）：id 唯一 ‖ kind 合法 ‖ 每条路由够数 ‖ 总量够数。

    为什么要单独判：登记表是这条判据的分子，它可以被悄悄改空 —— 「一条都没登记」的 runner 报
    0 条判红，正是本文件 `Checks.report()` 早就防住的那种空跑假绿；这里要防的是**表被掏空**，
    而不是**跑被跳过**。
    """
    problems: list[str] = []
    seen: dict[str, str] = {}
    for route, anchors in (("<壳层>", KB_SHELL_ANCHORS),) + tuple(
            (r, a) for r, a in sorted(KB_ROUTE_ANCHORS.items())):
        for a in anchors:
            if a["id"] in seen:
                problems.append("登记表里 id 重复：%s（%s 与 %s 各登记了一次）"
                                % (a["id"], seen[a["id"]], route))
            seen[a["id"]] = route
            if a["kind"] not in KB_KINDS:
                problems.append("锚点 %s 的 kind=%r 不合法（只认 %s）"
                                % (a["id"], a["kind"], " / ".join(KB_KINDS)))
            elif a["kind"].endswith("_prefix") and not a["label"].endswith(KB_PREFIX_SEP):
                # 类锚点的前缀必须收在一个分隔符上：写成「删」会同时吃进「删除」「删除全部」，
                # 那时它已经不是"同一类行内动作"，却仍会判绿（§233 的边界）。
                problems.append("类锚点 %s 的前缀 %r 没有以 %r 收尾 ⇒ 它会吸进不相干的入口"
                                % (a["id"], a["label"], KB_PREFIX_SEP))
        if route != "<壳层>" and len(kb_anchors(route)) < MIN_ANCHORS_PER_ROUTE:
            problems.append("路由 %s 的登记项只有 %d 条（下限 %d）⇒ 覆盖面塌了不许当『全部可达』"
                            % (route, len(kb_anchors(route)), MIN_ANCHORS_PER_ROUTE))
    if len(seen) < MIN_TOTAL_ANCHORS:
        problems.append("登记表总量 %d 条（下限 %d）⇒ 有人删表还能判绿的话，这条判据就是装饰"
                        % (len(seen), MIN_TOTAL_ANCHORS))
    return problems


def _kb_match(row: dict[str, Any], anchor: dict[str, str]) -> bool:
    """锚点 ⇄ 元素：按登记时选的口径比（aria 在本仓唯一且不随换行/长度变 ⇒ 优先用它）。

    四种 kind（§233 加的后两种）：``aria`` / ``text`` = **精确身份**；``aria_prefix`` /
    ``text_prefix`` = **类锚点**（同一前缀的多实例，例如每行一个「校验：批次名」）。
    """
    kind = anchor["kind"]
    val = row.get("aria") if kind.startswith("aria") else row.get("text")
    if kind.endswith("_prefix"):
        return bool(val) and val.startswith(anchor["label"])
    return val == anchor["label"]


def judge_kb_route(route_id: str, rows: list[dict[str, Any]], visited: list[int],
                   positive_tabindex: list[dict[str, Any]],
                   presence: list[dict[str, Any]] | None = None) -> tuple[dict[str, Any], list[str]]:
    """一条路由的 J4 判定（**纯函数**）：可达集合相等 ‖ 顺序单调 ‖ 登记表逐条对账。

    :param rows: 走位前标记好的"应当可 Tab 到"元素（含序号 i 与 tag/role/aria/text）
    :param visited: 依次按 Tab 后 activeElement 上的序号（``-1`` = 焦点离开文档 ‖ ``-2`` = 落到没标记的可聚焦元素）
    :param positive_tabindex: DOM 里显式**正** ``tabIndex`` 的元素（会打乱 DOM 序 ⇒ 本身就是要抓的缺陷）
    :return: ``(读数, 判红列表)``；读数一律打印，判红必须点名到具体元素 / 具体锚点。

    三处口径是量出来的，不是想的：① ``visited`` 到 ``-1``（焦点离开文档）为止才算顺序 —— 之后浏览器
    把焦点交回页面开头，那是**回绕**不是倒置；② 相邻重复不算倒置（``<input type="time">`` 一类
    控件在 Chromium 里吃两次 Tab）；③ ``-2`` 不静默：探针与页面失配（懒渲染换节点也会造成）时
    绝不允许读成「可达」。
    """
    problems: list[str] = []
    anchors = kb_anchors(route_id)
    want = set(range(len(rows)))
    got = {v for v in visited if v >= 0}
    for m in sorted(want - got):
        problems.append("键盘摸不到（是 tabbable 但走位没走到）：%s"
                        % json.dumps(rows[m], ensure_ascii=False)[:120])
    stray = [v for v in visited if v == -2]
    if stray:
        problems.append("走位落到**没被标记的可聚焦元素** %d 次 ⇒ 探针与页面不同源（懒渲染换掉节点也会这样），"
                        "这种现场不许读成『可达』" % len(stray))
    stop = next((n for n, v in enumerate(visited) if v == -1), len(visited))
    body_early = [n for n, v in enumerate(visited[:stop], 1) if v == -1]
    if body_early:
        problems.append("焦点在文档内中途掉出（第 %s 步落在 BODY）⇒ 键盘用户到这里就丢了位置" % body_early[:4])
    if positive_tabindex:
        problems.append("有显式**正 tabIndex** %d 处（%s）⇒ 正数会把焦点从 DOM 序里拎出来，"
                        "键盘用户按 Tab 走的不是页面阅读顺序"
                        % (len(positive_tabindex),
                           " ‖ ".join("t%s:%s" % (p.get("t"), p.get("aria") or p.get("text"))
                                      for p in positive_tabindex[:3])))
    idx = [v for v in visited[:stop] if v >= 0]
    inv = [(n, idx[n - 1], idx[n]) for n in range(1, len(idx)) if idx[n] < idx[n - 1]]
    if inv:
        n, a, b = inv[0]
        problems.append("焦点顺序在第 %d 步倒置：%s → %s（前一步 %s ‖ 后一步 %s）"
                        % (n, a, b, json.dumps(rows[a], ensure_ascii=False)[:60],
                           json.dumps(rows[b], ensure_ascii=False)[:60]))

    order_pos: list[tuple[str, int]] = []
    n_class = 0
    n_passed = 0
    for a in anchors:
        is_class = a["kind"].endswith("_prefix")
        hits = [r["i"] for r in rows if _kb_match(r, a)]
        if not hits:
            # 两种成因要分开说，否则读的人分不清"表过期了"与"键盘可达被破坏了"：
            # presence 是**不过滤 tabIndex/disabled** 的在场探针 —— 元素在页面上却不在可 Tab 集合里，
            # 是可达性缺陷（M1 变异实测到的就是这一支）；连页面都没有，才是登记表过期。
            there = presence is not None and any(_kb_match(p, a) for p in presence)
            if there:
                problems.append("登记的入口 %s（%s=%s）**在页面上但摸不到** ⇒ 它被从键盘上摘掉了"
                                "（tabIndex<0 / disabled / 只在鼠标悬停里出现），只能靠鼠标"
                                % (a["id"], a["kind"], a["label"]))
            elif is_class:
                problems.append("类锚点 %s（%s=%s）在这一页**一个都没命中** ⇒ 要么这一页没有行内入口、"
                                "要么行内按钮的可访问名丢了行标识（两者都要人看一眼，不许静默算过）"
                                % (a["id"], a["kind"], a["label"]))
            else:
                problems.append("登记表说 %s 这一页有「%s=%s」这个入口，但它**不在场** ⇒ 登记表在说谎"
                                % (route_id, a["kind"], a["label"]))
            continue
        if is_class:
            n_class += 1
            # 类锚点（§233 · A-19）：同一前缀的**多实例** ⇒ 判「≥1 且**全部**可达」，
            # 不要求唯一（那正是行内动作的形态），也**不参与**相对顺序断言 —— 行内先后由
            # J4-2 的单调性管；把它塞进顺序表会把"行数变了"变成假红。
            missing = [i for i in hits if i not in got]
            if missing:
                problems.append("类锚点「%s=%s」命中 %d 个，其中 %d 个**摸不到**（%s）⇒ 有行内入口只能靠鼠标"
                                % (a["kind"], a["label"], len(hits), len(missing), missing[:4]))
            else:
                n_passed += 1
            continue
        if len(hits) > 1:
            problems.append("锚点「%s=%s」在本页命中 %d 个（%s）⇒ 身份不唯一，集合相等无从谈起；"
                            "要么改用 aria、要么把这条从登记表里去掉，别让它蒙"
                            % (a["kind"], a["label"], len(hits), hits))
            continue
        if hits[0] not in got:
            problems.append("登记的入口 %s（%s=%s）摸不到 ⇒ 这个功能只能靠鼠标"
                            % (a["id"], a["kind"], a["label"]))
            continue
        order_pos.append((a["id"], hits[0]))
        n_passed += 1

    first_hit = {i: idx.index(i) if i in idx else len(idx) for _n, i in order_pos}
    for (e1, i1), (e2, i2) in zip(order_pos, order_pos[1:]):
        if first_hit[i1] > first_hit[i2]:
            problems.append("焦点顺序不符合登记：应该先摸到 %s 再摸到 %s" % (e1, e2))

    readout = {"tabbable": len(rows), "摸到": len(got), "漏": len(want - got),
               "登记": len(anchors), "对账通过": n_passed, "类锚点": n_class,
               "顺序断言": max(0, len(order_pos) - 1)}
    return readout, problems


def flow_keyboard_a11y(page: Any, base: str, c: Checks, verbose: bool) -> None:
    """J4：在五条路由上把 Tab 走完，拿实测序列跑 `judge_kb_route`（判据本身是纯函数）。

    与 `_uat_keyboard.py` K2/K4 的分工要说准：那两格是「可达数 ≥ 下限」与「遍历到多个不同元素」
    —— **计数与下限**；本格判**集合相等**（少摸一个就红）+ **相对顺序** + **登记表逐条对账**
    （漏一项就红）。不是把 K 组重做一遍，是把"够多了"换成"一个都不能少"。
    """
    reg = kb_registry_problems()
    c.add("J4-0 登记表自身成立（id 唯一 ‖ kind 合法 ‖ 每条路由 ≥%d ‖ 总量 ≥%d）"
          % (MIN_ANCHORS_PER_ROUTE, MIN_TOTAL_ANCHORS), not reg, " ‖ ".join(reg[:4]))

    for sc_id, hash_route, ready in vr.SCENARIOS:
        page.goto("%s/?theme=light&motion=low&shot=j4-%s#%s" % (base, sc_id, hash_route),
                  wait_until="networkidle", timeout=45_000)
        try:
            page.wait_for_selector("text=%s" % ready, timeout=15_000)
        except Exception:  # noqa: BLE001 - 就绪没等到要走 FAIL 分支，别让异常把整条判据面吞掉
            c.add("J4-1[%s] 页面就绪（等「%s」）" % (sc_id, ready), False, "15s 内没等到就绪文案")
            continue
        # 同 J3：折叠区子元素躲得过 KB_MARK_JS 的可见性判据、又进不了 Tab 序列。
        # 展开后它们**真的**进入 Tab 序列 ⇒ 集合相等判据覆盖的元素更多（不是排除）。
        expanded = expand_details(page)
        if sc_id == "settings" and expanded < 1:
            c.add("J4-0b[settings] 高级设置折叠区在场", False,
                  "一个 <details> 都没找到 ⇒ DOM 变了，不能当成「没有折叠区」放行")
            continue
        page.wait_for_timeout(300)
        rows = []
        for _ in range(24):                       # 最多等 ~7s：连续两次计数相同才算"页面停下来"
            cur = page.evaluate(KB_MARK_JS)
            if len(cur) == len(rows) and all(a["text"] == b["text"] for a, b in zip(cur, rows)):
                rows = cur
                break
            rows = cur
            page.wait_for_timeout(300)

        positive = page.evaluate(KB_POSITIVE_TABINDEX_JS)
        presence = page.evaluate(KB_PRESENCE_JS)

        def walk() -> list[int]:
            """从文档开头一路 Tab 到离开文档 + 回绕一次；返回落点序号序列。"""
            page.evaluate("() => document.activeElement && document.activeElement.blur()")
            seq: list[int] = []
            for _ in range(len(rows) + 3):
                page.keyboard.press("Tab")
                seq.append(int(page.evaluate(KB_READ_JS)["i"]))
            return seq

        visited = walk()
        if any(v == -2 for v in visited):
            # 懒渲染会换掉节点 ⇒ 序号丢失。重走一次；**两次都失配才判红**，但重试这件事要打出来，
            # 不许悄悄重试到绿（那等于用采样冒充判据）。
            print("    [J4] %s 首走有未标记落点 ⇒ 重走一次确认" % sc_id)
            visited = walk()
        readout, problems = judge_kb_route(sc_id, rows, visited, positive, presence)
        if verbose:
            print("    [明细] J4/%s %s" % (sc_id, readout))

        def hit(*keys: str) -> str:
            """按关键词挑出属于本格的判红（一条路由的 problems 分三格汇报，别混成一锅）。"""
            return " ‖ ".join(p for p in problems if any(k in p for k in keys))[:300]

        c.add("J4-1[%s] 可达集合 ⇄ tabbable 集合相等（摸到 %d/%d ‖ 漏 %d ‖ 登记 %d 条对账通过 %d）"
              % (sc_id, readout["摸到"], readout["tabbable"], readout["漏"],
                 readout["登记"], readout["对账通过"]),
              readout["漏"] == 0 and not hit("摸不到", "未标记", "说谎", "命中", "只能靠鼠标", "摘掉"),
              hit("摸不到", "未标记", "说谎", "命中", "只能靠鼠标", "摘掉") or "登记表 %d 条全在场且全摸到"
              % readout["登记"])
        c.add("J4-2[%s] 焦点顺序单调 ‖ 无正 tabIndex ‖ 焦点不掉出文档（tabbable=%d）"
              % (sc_id, readout["tabbable"]),
              not hit("倒置", "正 tabIndex", "掉出"), hit("倒置", "正 tabIndex", "掉出"))
        c.add("J4-3[%s] 登记表 %d 条锚点全部摸到且相对顺序符合（顺序断言 %d 条）"
              % (sc_id, readout["登记"], readout["顺序断言"]),
              readout["对账通过"] == readout["登记"]
              and not hit("只能靠鼠标", "摸不到", "顺序不符合", "命中", "说谎"),
              hit("只能靠鼠标", "摸不到", "顺序不符合", "命中", "说谎"))


def run_flows(base: str, verbose: bool) -> tuple[int, Checks]:
    """起浏览器跑三条旅程；返回退出码与判据收集器。"""
    from playwright.sync_api import sync_playwright

    c = Checks()
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", headless=True)
        ctx = browser.new_context(viewport={"width": vr.VIEWPORT[0], "height": vr.VIEWPORT[1]},
                                  device_scale_factor=1, reduced_motion="reduce")
        page = ctx.new_page()
        try:
            task_id = flow_generate_journey(page, base, c, verbose)
            if task_id:
                flow_cross_page(page, base, task_id, c)
            flow_settings_parity(page, base, c)
            flow_keyboard_a11y(page, base, c, verbose)
        finally:
            ctx.close()
            browser.close()
    return c.report(), c


def selftest() -> int:
    """判别力自检：证明"这条判据真的会红"，而不是只会打印 PASS。"""
    rows: list[tuple[str, bool]] = []

    c = Checks()
    rows.append(("① 一条判据都没登记 ⇒ report() 必须判红（防空跑冒充通过）", c.report() == 1))

    c = Checks()
    c.add("假绿项", True, "")
    c.add("假红项", False, "注入")
    rc = c.report()
    rows.append(("② 注入一条失败 ⇒ 判红且点名判红项", rc == 1))

    c = Checks()
    c.add("全绿项 A", True, "")
    c.add("全绿项 B", True, "")
    rows.append(("③ 全绿 ⇒ 退出码 0", c.report() == 0))

    # ⚠ 造"齐备现场"必须落在**仓库之内**：`_visual_regression._rel()` 会把源码路径
    #   相对 ROOT 归一，临时目录在仓库外会直接抛 ValueError（第一次跑就是这么崩的）。
    fake_static = ROOT / "logs" / "_tmp" / "s204_selftest_static"
    saved = vr.STATIC_DIR
    try:
        (fake_static / "assets").mkdir(parents=True, exist_ok=True)
        index = fake_static / "index.html"
        index.write_text("<html></html>", encoding="utf-8")
        future = time.time() + 3600
        os.utime(index, (future, future))                       # 产物比任何源码都新 ⇒ 齐备
        vr.STATIC_DIR = fake_static
        rows.append(("④ 产物齐备且不比源码旧 ⇒ 前置检查返回 None（不是把齐备误报成缺失）",
                     vr._build_freshness_problem() is None))
        os.utime(index, (1_700_000_000, 1_700_000_000))         # 产物退到源码之前
        reason = vr._build_freshness_problem()
        rows.append(("⑤ 产物比源码旧 ⇒ 给出**带理由的 SKIP 文案**而不是 None",
                     isinstance(reason, str) and "旧" in reason))
        vr.STATIC_DIR = ROOT / "logs" / "_tmp" / "s204_no_such_dir"
        rows.append(("⑥ 产物不在场 ⇒ 同样给理由（缺文件不得静默放行）",
                     isinstance(vr._build_freshness_problem(), str)))
    finally:
        vr.STATIC_DIR = saved
        shutil.rmtree(fake_static, ignore_errors=True)

    # J4 的判据是纯函数 ⇒ 用**合成现场**注入，不必起浏览器、也不必真页面。
    anchors_h = kb_anchors("home")
    rows_h = [{"i": n, "tag": "button", "role": "",
               "aria": anchors_h[n]["label"] if anchors_h[n]["kind"] == "aria" else "",
               "text": anchors_h[n]["label"] if anchors_h[n]["kind"] == "text" else ""}
              for n in range(len(anchors_h))]
    good = list(range(len(anchors_h)))
    _ro, _pr = judge_kb_route("home", rows_h, good, [])
    rows.append(("⑦ 合成全绿现场 ⇒ 零判红（否则这条判据会把正常实现判红）", _pr == [] and _ro["漏"] == 0))
    _ro, _pr = judge_kb_route("home", rows_h, [i for i in good if i != 3], [])
    rows.append(("⑧ 少摸到一个 tabbable ⇒ 判红并点名（计数判据在这种现场照样绿 ⇒ 正是要换掉它的理由）",
                 any("摸不到" in p for p in _pr) and _ro["漏"] == 1))
    _ro, _pr = judge_kb_route("home", rows_h[:5], [0, 1, 2, 3, 4], [])
    rows.append(("⑨ 登记表说页面有那个入口、实际没有 ⇒ 判红『登记表在说谎』（表与实现互相咬）",
                 any("说谎" in p for p in _pr)))
    _keep = [r for r in rows_h if r["aria"] != "打开命令面板，Ctrl K" and r["text"] != "打开命令面板，Ctrl K"]
    _rows_np = [dict(r, i=n) for n, r in enumerate(_keep)]          # 把命令面板从**可 Tab 集合**里摘掉
    _ro, _pr = judge_kb_route("home", _rows_np, list(range(len(_rows_np))), [],
                              [{"aria": "打开命令面板，Ctrl K", "text": "", "tabbable": False}])
    rows.append(("⑨c 入口在页面上但不在可 Tab 集合 ⇒ 判红文案是「被从键盘上摘掉」而不是「说谎」"
                 "（M1 变异实测到的分支：两种成因不能混成一条）",
                 any("摘掉" in p and "只能靠鼠标" in p for p in _pr)
                 and not any("说谎" in p for p in _pr)))
    _ro, _pr = judge_kb_route("home", rows_h + [rows_h[0]], good + [999], [])
    rows.append(("⑨b 锚点命中两个 ⇒ 判红『身份不唯一』（v1 探针就是拿文案当身份才漏掉 5 个元素）",
                 any("身份不唯一" in p for p in _pr)))
    swapped = good[:3] + [good[4], good[3]] + good[5:]
    dup = good[:2] + [good[1]] + good[2:]
    _ro, _pr = judge_kb_route("home", rows_h, swapped, [])
    _ro2, _pr2 = judge_kb_route("home", rows_h, dup, [])
    _ro3, _pr3 = judge_kb_route("home", rows_h, good + [-1] + good[:2], [])
    _ro4, _pr4 = judge_kb_route("home", rows_h, good, [{"t": 5, "aria": "抢序按钮", "text": ""}])
    rows.append(("⑩ 顺序倒置 ⇒ 判红点名两步 ‖ 同序号相邻重复**不**判红（time 控件吃两次 Tab 的反向对照）"
                 " ‖ 回绕（离开文档后再回开头）不判红 ‖ 正 tabIndex ⇒ 判红",
                 any("倒置" in p for p in _pr) and _pr2 == []
                 and not any("倒置" in p for p in _pr3) and any("正 tabIndex" in p for p in _pr4)))
    saved_shell, saved_routes = KB_SHELL_ANCHORS, KB_ROUTE_ANCHORS
    try:
        globals()["KB_SHELL_ANCHORS"] = KB_SHELL_ANCHORS[:2]
        globals()["KB_ROUTE_ANCHORS"] = {"home": KB_ROUTE_ANCHORS["home"][:1]}
        thin = kb_registry_problems()
    finally:
        globals()["KB_SHELL_ANCHORS"] = saved_shell
        globals()["KB_ROUTE_ANCHORS"] = saved_routes
    rows.append(("⑪ 登记表被掏空 ⇒ 结构校验判红（空表冒充『全部可达』没有出路）‖ 改回来不红（不是恒真）",
                 bool(thin) and kb_registry_problems() == []))

    # —— §233 · A-19：类锚点（同一前缀的多实例）的四格 ——
    PX = {"id": "demo.row.view", "kind": "aria_prefix", "label": "查看："}
    shell_rows = [{"i": n, "tag": "button", "role": "",
                   "aria": a["label"] if a["kind"] == "aria" else "",
                   "text": a["label"] if a["kind"] == "text" else ""}
                  for n, a in enumerate(KB_SHELL_ANCHORS)]

    def _judge_with(anchors, rws, visited, presence=None):
        saved = KB_ROUTE_ANCHORS
        try:
            globals()["KB_ROUTE_ANCHORS"] = {"home": tuple(anchors)}
            return judge_kb_route("home", rws, visited, [], presence)
        finally:
            globals()["KB_ROUTE_ANCHORS"] = saved

    rows_px = shell_rows + [
        {"i": len(shell_rows), "tag": "button", "role": "", "aria": "查看：甲", "text": "查看"},
        {"i": len(shell_rows) + 1, "tag": "button", "role": "", "aria": "查看：乙", "text": "查看"},
    ]
    allv = list(range(len(rows_px)))
    _ro, _pr = _judge_with([PX], rows_px, allv)
    rows.append(("⑫ 类锚点：两个同前缀实例都可达 ⇒ 零判红，且**不**走唯一性规则（行内动作的形态）",
                 _pr == [] and _ro["类锚点"] == 1
                 and _ro["对账通过"] == len(shell_rows) + 1))
    _ro, _pr = _judge_with([PX], shell_rows, list(range(len(shell_rows))))
    rows.append(("⑬ 类锚点：这一页一个都没命中 ⇒ 判红点明『一个都没命中』（不是静默算过）",
                 any("一个都没命中" in p for p in _pr)))
    _ro, _pr = _judge_with([PX], rows_px, allv[:len(shell_rows) + 1])
    rows.append(("⑭ 类锚点：命中了但有实例摸不到 ⇒ 判红并点名（多实例也得每一个都可达）",
                 any("摸不到" in p and "命中 2 个" in p for p in _pr)))
    _saved = KB_ROUTE_ANCHORS
    try:
        globals()["KB_ROUTE_ANCHORS"] = {"home": ({"id": "demo.bad",
                                                   "kind": "aria_prefix", "label": "删"},)}
        _badp = kb_registry_problems()
    finally:
        globals()["KB_ROUTE_ANCHORS"] = _saved
    rows.append(("⑮ 类锚点前缀不以「：」收尾 ⇒ 结构校验判红（宽前缀会把不相干入口吸进来还判绿）",
                 any("没有以" in p for p in _badp)))
    rows.append(("⑯ 壳层入口 absent_routes 只在指定路由隐藏（import 不要求，home 仍逐条对账）",
                 not any(a["id"] == "shell.cta.import" for a in kb_anchors("import"))
                 and any(a["id"] == "shell.cta.import" for a in kb_anchors("home"))))

    ok = 0
    for name, passed in rows:
        print("  [%s] %s" % ("OK  " if passed else "FAIL", name))
        ok += 1 if passed else 0
    print("[SELFTEST] %d/%d 格合预期" % (ok, len(rows)))
    return 0 if ok == len(rows) else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="前端跨页交互 E2E（W3-1）")
    ap.add_argument("--verbose", action="store_true", help="打印页面现场文本，便于校准判据")
    ap.add_argument("--selftest", action="store_true", help="只跑判别力自检（不起浏览器、不起后端）")
    args = ap.parse_args(argv)

    if args.selftest:
        return selftest()

    problem = _precondition_problem()
    if problem:
        print("[FE-E2E] SKIPPED（rc=2，**不等于通过**）：%s" % problem)
        return 2

    vr.WORK_DIR.mkdir(parents=True, exist_ok=True)
    with vr._Backend(DATA_DIR) as bk:
        if not bk.wait_ready():
            print("[FE-E2E] SKIPPED（rc=2）：后端 45s 内没就绪（demo + 沙箱模拟起不来）。"
                  "末 15 行日志：\n%s" % bk.log_tail(15))
            return 2
        if not _api_json(bk.base, "/api/system/settings"):
            print("[FE-E2E] FAIL：设置端点读不回内容，但服务已就绪 —— 判据面缺一块，不当通过")
            return 1
        rc, _c = run_flows(bk.base, args.verbose)
        if rc == 1:
            print("    [现场] 后端日志末 12 行：\n%s" % bk.log_tail(12))
        return rc


if __name__ == "__main__":
    raise SystemExit(main())
