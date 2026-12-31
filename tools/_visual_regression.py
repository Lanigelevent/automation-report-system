# -*- coding: utf-8 -*-
"""视觉回归 runner（路线图 W1-5）：真实渲染 5 个界面 × 2 主题，与入库基线逐像素对拍。

为什么是「Playwright + 系统 Edge 通道」而不是 Playwright 自带 Chromium
----------------------------------------------------------------------
路线图 W1-5 原话是「Playwright 截图 5 页×2 主题；噪声地板法定阈值」。本机实测：
  · npm registry **不可达**（`npm view @playwright/test` 直接 network error）⇒
    装不了 `@playwright/test`、也下不了 Chromium 构建；
  · `%LOCALAPPDATA%\\ms-playwright` 里只有 firefox / webkit / ffmpeg，**没有 chromium**；
  · 但 venv 里已有 **Playwright 1.63.0 的 Python 包**（历史上作为环境继承噪音存在，
    不在 requirements 契约里），且系统装有 Edge（WebView2 同族 Chromium）。
⇒ 用 `p.chromium.launch(channel="msedge")`：**API 仍是 Playwright**，浏览器用系统 Edge。
  Playwright 不在依赖契约里 ⇒ 本 runner **只在本地跑**（CI 缺包时显式 rc=2，不装绿）。
  这条取舍与 W1-4（mutmut 在原生 Windows 不可用 ⇒ 自建确定性 runner）同一先例。

确定性从哪来（缺一条基线就会天天漂）
------------------------------------
  1. **冻结时钟**：注入 init script 覆盖 `Date`，固定到 2026-09-17 10:00（+08:00）。
     首页抬头「N 年 N 月 N 日 星期X / 上午好」是唯一的时间派生文案，不冻结就一天一红。
  2. **系统主题仿真**：`color_scheme="light"` ⇒「设置 → 当前偏好」一行也不随宿主机 OS 变。
  3. **两个只读接口桩**：`/api/templates` 与 `/api/maintenance/crash-reports`。
     * 模板列表：否则截图会带出 `data/` 里**用户的真实文件/项目名**
       （data/ 不入库，也可能涉密），且用户一加模板基线就漂。
     * 崩溃转储（2026-11-15 §334 补）：该接口扫**本机日志目录**的 `crash-*.log`，
       每跑一次真机、每崩一次，首页横幅那句「发现 N 个崩溃转储；最新 …」就变
       ⇒ **10 个场景一起判红且差异像素数完全相同**（实测 dark 489 / light 499，
       差异全落在 bbox 472,111–812,120 那条文字带上）。那类"把今天跑过真机
       当成 UI 改了"的假红，比漏判更消耗信任。
     其余仍走真后端（演示数据）。**新增会带出本机运行痕迹的只读接口时，必须一并加桩**。
  4. **演示数据**：后端 `--demo` 种入固定种子（store.py::_demo_seed，时间戳全是写死的）。
  5. `reduced_motion="reduce"` + `screenshot(animations="disabled")`：不留入场动画中间帧。
  6. 固定视口 1440×900 / DPR=1 / locale=zh-CN / timezone=Asia/Shanghai。

噪声地板（实测）
----------------
同一场景连跑两遍，**10 张全部逐字节相同**（sha256 相等，changed=0）
⇒ 噪声地板 = 0；阈值取 `MAX_CHANGED_RATIO = 0.00005`（1440×900 的 0.005% ≈ 65 像素）
作为「非零但极小」的护栏，既不被噪声占满，也不会把真实改色放过去。

用法
----
    # 先构建前端（本 runner 只读 web/backend/app/static，不代跑构建）
    web/backend/.venv/Scripts/python.exe tools/_visual_regression.py
    # 有意的 UI 改动后：显式重建基线（必须写理由，留痕在 logs/visual_env/update_history.jsonl）
    web/backend/.venv/Scripts/python.exe tools/_visual_regression.py --update --reason "…"
    # 只看某几个场景（调试）
    web/backend/.venv/Scripts/python.exe tools/_visual_regression.py --only home,task-detail

退出码：0 = 与基线一致；1 = 有视觉差异；2 = 前置不满足（未构建/缺 Playwright/后端起不来/环境漂移）。
基线文件：`tests/visual_baseline/`（manifest.json + 10 张 PNG，**入库**）。
"""
from __future__ import annotations

# 控制台编码兜底：中文 Windows 默认 cp936，打印 ⇒/✗ 会 UnicodeEncodeError
# ⇒ 崩与判红不可分。只把不可编码字符降级为替换符（与其它 tools 脚本同口径）。
try:
    import sys as _sys_c

    for _st_c in (_sys_c.stdout, _sys_c.stderr):
        getattr(_st_c, "reconfigure", lambda **_k: None)(errors="replace")
except Exception:  # noqa: BLE001 — 启动期兜底，失败不影响脚本本身
    pass

import argparse
import hashlib
import json
import os
import shutil
import socket
import subprocess
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
VENV_PY = ROOT / "web" / "backend" / ".venv" / "Scripts" / "python.exe"
BACKEND_RUN = ROOT / "web" / "backend" / "run.py"
STATIC_DIR = ROOT / "web" / "backend" / "app" / "static"
BROWSER_SRC = ROOT / "web" / "frontend" / "src"
BASELINE_DIR = ROOT / "tests" / "visual_baseline"
MANIFEST_REL = "manifest.json"
WORK_DIR = ROOT / "logs" / "visual_env"
LAST_DIR = WORK_DIR / "last"

SCHEMA = 1
VIEWPORT = (1440, 900)
THEMES = ("light", "dark")
CLOCK = "2026-09-17T10:00:00+08:00"
# 冻结时钟的注入脚本：只覆盖「无参 new Date()」与 Date.now()，其它构造方式原样透传。
CLOCK_JS = (
    "(function(){var FIXED=new Date(%r).getTime();var R=Date;"
    "function F(){var a=Array.prototype.slice.call(arguments);"
    "if(!a.length){return new R(FIXED);}return new (Function.prototype.bind.apply(R,[null].concat(a)))();}"
    "F.now=function(){return FIXED;};F.parse=R.parse;F.UTC=R.UTC;"
    "F.prototype=R.prototype;window.Date=F;"
    "try{Object.defineProperty(window,'Date',{value:F,configurable:true});}catch(e){}"
    "})();" % CLOCK
)

# 场景：id → (hash 路由, 就绪判据文案)。判据文案必须**在本页唯一**（不能撞导航文字）。
SCENARIOS: tuple[tuple[str, str, str], ...] = (
    ("home", "home", "今日概览"),
    ("import", "import", "导入原始监测数据"),
    ("task-list", "task", "全部任务"),
    ("task-detail", "task/t-demo", "执行步骤"),
    ("settings", "system", "本机偏好与运行环境"),
)

# 模板接口桩：**假文件名**（刻意不用 data/ 里的真实名称 —— 基线 PNG 会入库）。
TEMPLATE_STUB: dict[str, Any] = {
    "total": 2,
    "items": [
        {"id": "tpl-visual-1", "name": "汇总表_视觉基线.xlsm", "file": "汇总表_视觉基线.xlsm",
         "path": "C:/visual-fixtures/汇总表_视觉基线.xlsm", "size": 123456,
         "updatedAt": "2026-09-17T09:00:00", "exists": True, "kind": "summary"},
        {"id": "tpl-visual-2", "name": "日报表_视觉基线.xlsm", "file": "日报表_视觉基线.xlsm",
         "path": "C:/visual-fixtures/日报表_视觉基线.xlsm", "size": 234567,
         "updatedAt": "2026-09-17T09:00:00", "exists": True, "kind": "daily"},
    ],
    "scannedDirs": ["C:/visual-fixtures"],
    "excluded": [],
}

#: 崩溃转储列表桩 —— **必须桩掉**，否则基线绑在本机的崩溃历史上。
#:
#: 2026-11-15 实测（§334）：本机多出两份 `crash-*.log` 后，**10 个场景一起判红**，
#: 且差异像素数完全相同（dark 489 / light 499）—— 差异全部落在首页横幅那句
#: 「发现 N 个崩溃转储；最新 crash-xxxxx.log（…）」上（bbox 472,111–812,120）。
#: 这类"基线随本机运行痕迹漂"的判据最坑：它把「今天跑过真机」当成「UI 改了」。
#:
#: 取值必须与**入库基线里那张截图**一致（1 条 / crash-63008.log / 27 KB），
#: 否则等于把基线从"有告警"改成"无告警"，那是另一种漂。
CRASH_STUB: dict[str, Any] = {
    "items": [
        {"name": "crash-63008.log", "modifiedAt": "2026-11-12T14:33:07",
         "sizeBytes": 27 * 1024},
    ],
    "scanError": None,
}

PIXEL_DELTA = 8          # 单通道差值 ≤ 8 视为抗锯齿噪声（实测 0，仍留一点余量）
MAX_CHANGED_RATIO = 0.00005  # 65 / 1_296_000 像素；噪声地板实测 0
MIN_PNG_BYTES = 20_000   # 白屏/单色页会远小于此（实测各页 79KB~223KB）
MIN_REASON_LEN = 6


def _rel(p: Path) -> str:
    """转成仓库相对路径（正斜杠），用于 manifest 与终端输出。"""
    return p.relative_to(ROOT).as_posix()


def _sha256(path: Path) -> str:
    """流式计算文件 sha256（基线完整性/新鲜度的判据）。"""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _free_port() -> int:
    """向系统要一个空闲回环端口（绑定后立刻释放，交给后端子进程）。"""
    s = socket.socket()
    try:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])
    finally:
        s.close()


def _wait_health(base: str, timeout: float) -> bool:
    """轮询 `/api/health` 直到 200 或超时；返回是否就绪（不抛异常）。"""
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            # 只打本机 127.0.0.1；豁免已登记在 .mimosa/security-policy.json 的 network.egressExemptions
            with urllib.request.urlopen(base + "/api/health", timeout=2) as r:  # nosec B310
                if r.status == 200:
                    return True
        except (urllib.error.URLError, OSError):
            time.sleep(0.3)
    return False


def _build_freshness_problem() -> str | None:
    """静态产物不存在或**比源码旧** ⇒ 截图会用旧 CSS ⇒ 必须显式拒绝，不装绿。"""
    index = STATIC_DIR / "index.html"
    if not index.is_file():
        return "web/backend/app/static/index.html 不存在：先构建前端（py -3 tools/dev.py build 或 vite build）"
    if not (STATIC_DIR / "assets").is_dir():
        return "web/backend/app/static/assets 不存在：前端产物不完整，请重新构建"
    if not BROWSER_SRC.is_dir():
        return "web/frontend/src 不存在：仓库结构异常"
    newest = 0.0
    newest_rel = ""
    for p in BROWSER_SRC.rglob("*"):
        if p.is_file():
            m = p.stat().st_mtime
            if m > newest:
                newest, newest_rel = m, _rel(p)
    if newest > index.stat().st_mtime + 1.0:
        return ("前端产物比源码旧（最新源码 %s），截图会用**旧 CSS** ⇒ 先重建前端"
                % newest_rel)
    return None


def _playwright_missing_reason() -> str | None:
    """Playwright 不在依赖契约里 ⇒ 缺包时显式 SKIP(rc=2)，不得当成"视觉通过"。"""
    try:
        import playwright  # noqa: F401
    except Exception as exc:  # noqa: BLE001 — 任何导入失败都如实回报
        return ("Playwright 不可用（%s: %s）。本机 npm 不可达且 ms-playwright 无 chromium，"
                "路线图 W1-5 的落地方式是「Python Playwright + 系统 Edge 通道」；"
                "缺包时请在本机 venv 安装后重试（不入口依赖契约，故 CI 显式 SKIP）"
                % (type(exc).__name__, exc))
    return None


class _Backend:
    """`run.py --demo --wps simulated` 子进程（只读公开 API，绝不驱动 WPS）。"""

    def __init__(self, data_dir: Path) -> None:
        """准备端口、数据目录与日志路径（此时尚未启动子进程）。"""
        self.data_dir = data_dir
        self.port = _free_port()
        self.base = "http://127.0.0.1:%d" % self.port
        self.proc: subprocess.Popen | None = None
        self.log_path = WORK_DIR / "backend.log"
        self._log = None

    def __enter__(self) -> "_Backend":
        """清空专用数据目录并启动后端（`--wps simulated --demo`，不碰真实 WPS）。"""
        if self.data_dir.is_dir():
            shutil.rmtree(self.data_dir, ignore_errors=True)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self._log = open(self.log_path, "w", encoding="utf-8")
        env = dict(os.environ)
        env["MONITOR_WEB_DATA"] = str(self.data_dir)
        env["PYTHONIOENCODING"] = "utf-8"
        self.proc = subprocess.Popen(
            [str(VENV_PY), str(BACKEND_RUN), "--host", "127.0.0.1",
             "--port", str(self.port), "--wps", "simulated", "--demo"],
            cwd=str(ROOT), env=env, stdout=self._log, stderr=subprocess.STDOUT,
        )
        return self

    def wait_ready(self, timeout: float = 45.0) -> bool:
        """等待后端健康检查通过（`_wait_health` 的实例包装）。"""
        return _wait_health(self.base, timeout)

    def log_tail(self, n: int = 25) -> str:
        """返回后端日志末尾 n 行（失败时给人看现场）。"""
        try:
            lines = self.log_path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            return "（后端日志读不出）"
        return "\n".join(lines[-n:])

    def __exit__(self, *exc: object) -> None:
        """terminate 后最多等 10 s，超时 kill；并关闭日志句柄。"""
        if self.proc is not None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        if self._log is not None:
            self._log.close()


#: 桩被命中的次数（key = 登记路径）。**行为判据的原料**：全量截图时每个桩都该 > 0，
#: 否则说明「桩没注册上」或「前端已不再调它」—— 二者都要人看一眼。
STUB_HITS: dict[str, int] = {}


def _hit(path: str) -> None:
    STUB_HITS[path] = STUB_HITS.get(path, 0) + 1


def _stub_route(route: Any) -> None:
    """把模板列表接口换成固定夹具（只影响这一条只读 GET）。"""
    _hit("/templates")
    route.fulfill(status=200, content_type="application/json",
                  body=json.dumps({"ok": True, "data": TEMPLATE_STUB}, ensure_ascii=False))


def _stub_crash_route(route: Any) -> None:
    """把崩溃转储列表换成固定夹具（只影响这一条只读 GET）。

    为什么不桩就必红：该接口扫的是**本机日志目录**里的 ``crash-*.log``，
    每跑一次真机、每崩一次，横幅文案就变一次 ⇒ 基线跟着本机运行痕迹漂。
    """
    _hit("/maintenance/crash-reports")
    route.fulfill(status=200, content_type="application/json",
                  body=json.dumps({"ok": True, "data": CRASH_STUB}, ensure_ascii=False))


# --------------------------------------------------------------------------- #
# 接口覆盖面登记（**唯一源**）—— §336
#
# 为什么需要它（2026-11-15 现场）：本 runner 原来只桩了 `/api/templates`，而首页横幅
# 那句「发现 N 个崩溃转储」来自 `/api/maintenance/crash-reports`，它**扫本机日志目录**
# ⇒ 每跑一次真机就多一个 crash 文件 ⇒ 10 个场景一起判红，且差异像素数完全相同
# （dark 489 / light 499）。当时的状态是「加桩靠记得」——纪律写在注释里，没有任何判据。
#
# 三类 + 判据（`audit_api_coverage`）：
#   stub   必须桩。响应依赖本机文件系统/环境（文件名、崩溃日志、进程、路径）。
#   stable 不桩。同一份 repo 数据 + 冻结时钟下响应确定（实测两轮像素差 0 佐证）。
#   absent 只在用户点击后才调，截图路径不会碰到 ⇒ 若**运行时真被请求**说明登记表过时。
#
# 四条静态判据（任一不成立 ⇒ 判红）：未登记 / 悬空 / stub 无桩 / 理由过短。
# 一条运行时判据：实际请求里出现 `absent` 的 ⇒ 判红（ADR-6 行为判据，抓登记表腐化）。
# --------------------------------------------------------------------------- #

#: 前端接口调用集中层（2026-12-30 A4：SSE 流解析随 api.ts 拆分搬到 taskEvents.ts）。
#: 若哪天有人绕过它们在各组件里直接 fetch，静态扫描会漏 —— 运行时判据（见下）兜这一层。
API_SRC_RELS = (
    "web/frontend/src/lib/api.ts",
    "web/frontend/src/lib/taskEvents.ts",
)
API_SRC_REL = "、".join(API_SRC_RELS)

#: 路径 → (类别, 理由, 桩handler)。`stub` 项的路由模式由路径**自动生成**
#: （`**/api<path>*`），不另写一份 —— 否则"登记了 stub 但忘了注册"这种半修会发生。
API_COVERAGE: dict[str, tuple[str, str, Any]] = {
    "/templates": (
        "stub",
        "含本机真实模板文件名与绝对路径（可能涉密，且用户一加模板基线就漂）",
        _stub_route,
    ),
    "/maintenance/crash-reports": (
        "stub",
        "扫本机日志目录的 crash-*.log：每跑一次真机就多一份 ⇒ 基线绑在本机崩溃历史上",
        _stub_crash_route,
    ),
    "/stats": ("stable", "概览计数来自演示夹具（冻结时钟下确定）", None),
    "/datasets": ("stable", "任务/数据集列表来自演示夹具", None),
    "/system/info": ("stable", "版本与环境信息；演示后端每次给出同一组值", None),
    "/system/settings": ("stable", "本机偏好，截图前由演示数据固定", None),
    "/projects": ("stable", "项目清单来自演示夹具", None),
    "/tasks": ("stable", "任务清单来自演示夹具", None),
    "/tasks/:x": ("stable", "任务详情取自固定夹具 t-demo", None),
    "/tasks/:x/events": ("stable", "SSE 事件流；夹具任务的事件序列固定", None),
    "/update/status": ("stable", "更新状态在演示环境下恒为「未配置源」", None),
    "/maintenance/records": ("stable", "维护记录列表取自固定夹具", None),
    "/datasets/sample": ("absent", "只在点击「载入示例」时调用", None),
    "/datasets/upload": ("absent", "只在拖放/选择文件后调用", None),
    "/datasets/batch-delete": ("absent", "只在批量删除确认后调用", None),
    "/dashboard/export": ("absent", "只在导出诊断/报表时调用", None),
    "/maintenance/diagnose": ("absent", "只在点击「诊断」时调用", None),
    "/maintenance/records/purge": ("absent", "只在清理确认后调用", None),
    "/maintenance/uploads/orphans/clean": ("absent", "只在清理孤儿上传时调用", None),
    "/maintenance/uploads/prune": ("absent", "只在清理上传目录时调用", None),
    "/settings/ledger-import": ("absent", "只在导入台账时调用", None),
    "/system/open-folder": ("absent", "只在点击「打开文件夹」时调用", None),
    "/update/check": ("absent", "只在点击「检查更新」时调用", None),
    "/update/download": ("absent", "只在确认下载更新时调用", None),
    "/update/cancel": ("absent", "只在取消下载时调用", None),
    "/update/install-on-exit": ("absent", "只在设置「退出时安装」时调用", None),
    # ── 以下 3 条是**运行时判据纠正**过的（2026-11-16 实测）：初判为 absent，
    #    一跑就被 `audit_runtime_requests` 判红 —— 它们在页面加载时就真被请求了。
    #    「稳定」的依据：后端用 `WORK_DIR/data` 临时夹具目录，且实测两轮截图
    #    像素差 0（`noise_floor=0`）⇒ 这些响应在两次运行间确定。
    "/reports": ("stable", "报告清单取自临时夹具目录（实测两轮像素差 0）", None),
    "/maintenance/uploads/orphans": (
        "stable", "上传孤儿清单扫临时夹具目录（干净）⇒ 响应确定", None),
    "/templates/:x/config": (
        "stable", "选中模板的配置从夹具读；import 页加载时即请求", None),
    # ── 以下 16 条是**带函数调用的模板串**（`/templates/${id}/config` 之类），
    #    2026-11-16 补扫描正则后才被看见 —— 它们此前完全在覆盖面之外。
    #    初判「点击才调」，随后用**运行时判据**校准：若某条在截图过程中真被请求，
    #    `audit_runtime_requests` 会判红并把人叫回来改类别（判据校准登记表，不是反的）。
    "/datasets/:x": ("absent", "只在打开某份数据集时调用", None),
    "/datasets/:x/remap": ("absent", "只在做字段重映射时调用", None),
    "/datasets/:x/validate": ("absent", "只在点「校验」时调用", None),
    "/datasets/batch-delete/:x/cancel": ("absent", "只在取消批量删除时调用", None),
    "/tasks/:x/cancel": ("absent", "只在取消任务时调用", None),
    "/templates/:x/backups": ("absent", "只在展开备份列表时调用", None),
    "/templates/:x/data-preview": ("absent", "只在展开数据预览时调用", None),
    "/templates/:x/modules": ("absent", "只在检测模板模块时调用", None),
    "/templates/:x/modules/autofill": ("absent", "只在请求自动填充建议时调用", None),
    "/templates/:x/points": ("absent", "只在加载测点清单时调用", None),
    "/templates/:x/points/config": ("absent", "只在保存测点配置时调用", None),
    "/templates/:x/repair-macro": ("absent", "只在点「修复宏」时调用", None),
    "/templates/:x/rerun-options": ("absent", "只在打开重跑选项时调用", None),
    "/templates/:x/restore": ("absent", "只在还原备份时调用", None),
    "/templates/:x/undo-last": ("absent", "只在点「撤销上一步」时调用", None),
}

#: `/api` 本身是 `const BASE = '/api'`，不是端点。
API_BASE_LITERAL = "/api"

MIN_COVERAGE_REASON = 6


def _stub_pattern(path: str) -> str:
    """把登记路径变成 Playwright 路由模式（单源：登记即注册）。"""
    return "**/api%s*" % path


def _register_stubs(ctx: Any) -> list[str]:
    """按登记表注册全部桩；返回**实际注册的模式**（供 audit 交叉核对）。"""
    registered: list[str] = []
    for path, (kind, _reason, handler) in sorted(API_COVERAGE.items()):
        if kind != "stub":
            continue
        if handler is None:
            raise RuntimeError("接口 %s 登记为 stub 却没有 handler（登记表坏了）" % path)
        pattern = _stub_pattern(path)
        ctx.route(pattern, handler)
        registered.append(pattern)
    return registered


def _scan_api_paths(src_text: str) -> set[str]:
    """从 `api.ts` 里提取接口路径并归一化动态段。

    覆盖两种写法：`'/xxx'` 字面量、`` `${BASE}/xxx` `` 模板串。归一化把 `${…}` 与
    纯数字段换成占位符，避免 id 不同就当成"新接口"。
    """
    import re as _re

    out: set[str] = set()
    pats = (
        _re.compile(r"""(?<![\w$])['"]([/][A-Za-z][A-Za-z0-9/_${}.-]*)['"]"""),
        # 字符类必须含 `()` —— `${encodeURIComponent(id)}` 里就有，漏了会让整条匹配失败
        _re.compile(r"`\$\{BASE\}([/][A-Za-z0-9/_${}.?=&%()-]*)`"),
        # 反引号里**不带 BASE** 的写法：`/tasks/${encodeURIComponent(id)}`
        # （`request()` 内部统一拼 BASE，所以这些路径没有前缀 —— 2026-11-16 实测踩到）
        _re.compile(r"`(/[A-Za-z][A-Za-z0-9/_${}.?=&%()-]*)`"),
    )
    for ln in src_text.split("\n"):
        # 注释行不参与（否则注释里举例的路径会被当真实端点）
        stripped = ln.strip()
        if stripped.startswith("//") or stripped.startswith("*"):
            continue
        for pat in pats:
            for m in pat.finditer(ln):
                p = m.group(1).split("?")[0]
                p = _re.sub(r"\$\{[^}]*\}", ":x", p)
                p = _re.sub(r"/(\d+)(?=/|$)", "/:n", p)
                if p and p != API_BASE_LITERAL:
                    out.add(p.rstrip("/"))
    return out


def _path_to_regex(path: str) -> "Any":
    """登记路径 → 正则：`:x` 匹配一段，`:n` 匹配数字段。"""
    import re as _re

    parts = []
    for seg in path.strip("/").split("/"):
        if seg == ":x":
            parts.append(r"[^/]+")
        elif seg == ":n":
            parts.append(r"\d+")
        else:
            parts.append(_re.escape(seg))
    return _re.compile(r"^/api/" + "/".join(parts) + r"/?$")


def audit_api_coverage(src_text: str) -> list[str]:
    """静态对账（纯函数，便于 --selftest 喂合成输入）。返回问题清单，空 = 一致。

    ⚠ **刻意不检查「登记为 stub 但没注册桩」**：注册模式由登记表派生
    （`_stub_pattern`），那一格恒真 ⇒ 是「恒真断言」不是判据。桩是否真生效由
    **行为**证明：`STUB_HITS`（handler 被调用次数，见 `audit_stub_hits`）。
    """
    problems: list[str] = []
    found = _scan_api_paths(src_text)

    for p in sorted(found - set(API_COVERAGE)):
        problems.append(
            "接口 %s 出现在 %s 里，但没在 API_COVERAGE 登记 ⇒ 不知道它稳不稳定"
            "（若它读本机文件/环境，基线就会随运行痕迹漂）" % (p, API_SRC_REL))

    for p in sorted(set(API_COVERAGE) - found):
        problems.append(
            "登记表里的 %s 在 %s 里已经找不到 ⇒ 悬空条目（接口删了/改名了？）"
            % (p, API_SRC_REL))

    for p, (kind, reason, handler) in sorted(API_COVERAGE.items()):
        if kind not in ("stub", "stable", "absent"):
            problems.append("接口 %s 的类别 %r 非法（只允许 stub/stable/absent）" % (p, kind))
        if kind == "stub" and handler is None:
            problems.append("接口 %s 登记为 stub 却没有 handler" % p)
        if len((reason or "").strip()) < MIN_COVERAGE_REASON:
            problems.append("接口 %s 的登记理由过短（< %d 字）—— 没有理由的登记等于没有判据"
                            % (p, MIN_COVERAGE_REASON))
    return problems


def audit_stub_hits(hits: dict[str, int], scenarios: set[str]) -> list[str]:
    """**行为**判据：全量截图时每个桩至少要被命中一次。

    否则两种可能都是坏的：① 桩没注册上（改了 `_register_stubs` 而漏了某项）；
    ② 前端不再调它（登记表过时）。只跑 `--only` 子集时跳过（子集本就不覆盖全部页面）。
    """
    problems: list[str] = []
    if scenarios != {s[0] for s in SCENARIOS}:
        return problems
    for p, (kind, _reason, _h) in sorted(API_COVERAGE.items()):
        if kind == "stub" and hits.get(p, 0) == 0:
            problems.append(
                "桩 %s 在全量截图里**一次都没被命中** ⇒ 要么没注册上，要么前端已不再调它"
                "（登记表过时）" % p)
    return problems


# --------------------------------------------------------------------------- #
# 窄视口溢出检查（§336b）—— **不建像素基线**，只做 DOM 行为判据
#
# 为什么不做窄屏像素基线：多一个视口就要多 10 张入库 PNG，且字体渲染对视口极敏感，
# 换 Edge 小版本就可能漂。而窄屏最容易坏的是「横向溢出 / 元素越界 / 被挤没」，
# 这些用 DOM 量更准、更抗噪。
# 实测（2026-11-16）5 个场景在 390×844 下 scrollWidth==innerWidth、越界元素 0。
# --------------------------------------------------------------------------- #

NARROW_VIEWPORT = (390, 844)
NARROW_JS = r"""() => {
  const iw = window.innerWidth;
  const sw = document.documentElement.scrollWidth;
  const bad = [];
  for (const e of document.querySelectorAll('body *')) {
    const r = e.getBoundingClientRect();
    if (r.width < 4 || r.height < 4) continue;
    const cs = getComputedStyle(e);
    if (cs.visibility === 'hidden' || cs.display === 'none' || cs.opacity === '0') continue;
    if (r.right > iw + 2 || r.left < -2) {
      bad.push((e.tagName || '?').toLowerCase() + '.' +
               (typeof e.className === 'string' ? e.className : '').slice(0, 40) +
               '[' + Math.round(r.left) + ',' + Math.round(r.right) + ']');
      if (bad.length >= 6) break;
    }
  }
  return {innerWidth: iw, scrollWidth: sw, overflow: sw - iw, bad};
}"""


def audit_narrow_metrics(scenario: str, m: dict) -> list[str]:
    """窄屏判据（纯函数，供 --selftest 喂合成输入）：溢出 > 1 或元素越界 ⇒ 红。"""
    problems: list[str] = []
    if not isinstance(m, dict) or "overflow" not in m or "bad" not in m:
        return ["窄屏 %s 量不出结果（缺字段）⇒ **不静默通过**" % scenario]
    try:
        overflow = int(m.get("overflow") or 0)
    except (TypeError, ValueError):
        return ["窄屏 %s 的溢出值不是数字（%r）⇒ 判红不猜" % (scenario, m.get("overflow"))]
    bad = m.get("bad") or []
    if overflow > 1:
        problems.append("窄屏 %s 横向溢出 %dpx（scrollWidth %s > innerWidth %s）"
                        "⇒ 用户要左右拖才能看全" % (scenario, overflow,
                                                m.get("scrollWidth"), m.get("innerWidth")))
    if bad:
        problems.append("窄屏 %s 有 %d 个元素越出视口：%s"
                        % (scenario, len(bad), "、".join(str(x) for x in bad[:3])))
    return problems


def _check_narrow(base: str, only: set[str] | None = None) -> list[str]:
    """另开一个窄视口浏览器跑 5 场景的 DOM 检查（不截图、不动基线）。"""
    from playwright.sync_api import sync_playwright

    problems: list[str] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", headless=True)
        ctx = browser.new_context(
            viewport={"width": NARROW_VIEWPORT[0], "height": NARROW_VIEWPORT[1]},
            device_scale_factor=1, color_scheme="light", reduced_motion="reduce",
            locale="zh-CN", timezone_id="Asia/Shanghai", is_mobile=True, has_touch=True)
        ctx.add_init_script(CLOCK_JS)
        _register_stubs(ctx)
        page = ctx.new_page()
        for sc_id, hash_route, ready_text in SCENARIOS:
            if only and sc_id not in only:
                continue
            url = "%s/?theme=light&motion=low&shot=%s-narrow#%s" % (
                base, sc_id, hash_route)
            try:
                page.goto(url, wait_until="networkidle", timeout=45_000)
                page.wait_for_selector("text=%s" % ready_text, timeout=20_000)
                metrics = page.evaluate(NARROW_JS)
                problems.extend(audit_narrow_metrics(sc_id, metrics))
            except Exception as exc:  # noqa: BLE001 — 量不到要判红，不能当「没问题」
                problems.append("窄屏 %s 检查异常（%s: %s）⇒ 判红不猜"
                                % (sc_id, type(exc).__name__, str(exc)[:100]))
        ctx.close()
        browser.close()
    return problems


def audit_runtime_requests(seen: set[str]) -> list[str]:
    """运行时对账：实际请求过的路径必须落在登记表内，且 `absent` 不得出现。"""
    problems: list[str] = []
    known = {p: _path_to_regex(p) for p in API_COVERAGE}
    for raw in sorted(seen):
        path = raw.split("?")[0]
        hit = [p for p, rx in known.items() if rx.match(path)]
        if not hit:
            problems.append(
                "运行时请求了未登记的接口 %s ⇒ 要么补登记，要么说明它从哪来"
                "（可能在 api.ts 之外直接 fetch）" % path)
            continue
        # 最具体的那条（段数最多）说了算
        best = max(hit, key=lambda p: p.count("/"))
        kind = API_COVERAGE[best][0]
        if kind == "absent":
            problems.append(
                "登记为 absent 的 %s 在截图过程中**真被请求**了 ⇒ 登记表过时"
                "（页面开始依赖它了），请改成 stable 或 stub" % best)
    return problems


def _read_api_sources() -> tuple[str, list[str]]:
    """读取全部前端接口调用层源码；任一文件读不出都记为问题（不静默通过）。"""
    texts: list[str] = []
    problems: list[str] = []
    for rel in API_SRC_RELS:
        try:
            texts.append((ROOT / rel).read_text(encoding="utf-8"))
        except OSError as exc:
            problems.append("读不出 %s（%s）⇒ 无法判定接口覆盖面，**不静默通过**" % (rel, exc))
    return "\n".join(texts), problems


def _static_audit() -> list[str]:
    """读前端接口调用层源码做静态对账；读不出也算问题（**不静默通过**）。"""
    src, problems = _read_api_sources()
    if problems:
        return problems
    return audit_api_coverage(src)


def _report_api_audit(problems: list[str], *, phase: str) -> None:
    print("\n===== 接口覆盖面（%s）=====" % phase)
    if not problems:
        print("  %d 条登记项，%d 类：stub %d / stable %d / absent %d ✓"
              % (len(API_COVERAGE),
                 len({v[0] for v in API_COVERAGE.values()}),
                 sum(1 for v in API_COVERAGE.values() if v[0] == "stub"),
                 sum(1 for v in API_COVERAGE.values() if v[0] == "stable"),
                 sum(1 for v in API_COVERAGE.values() if v[0] == "absent")))
        return
    for p in problems:
        print("  ✗ " + p)


def _capture_all(base: str, only: set[str] | None = None
                 ) -> tuple[dict[tuple[str, str], Path], str, set[str]]:
    """按 5 场景 × 2 主题截图。

    返回 `({(场景, 主题): png 路径}, 浏览器版本, 实际请求过的 API 路径集合)`。
    第三项供 `audit_runtime_requests` 做**行为级**对账（抓「登记为 absent 却被请求」
    与「api.ts 之外偷偷 fetch」）。
    """
    from playwright.sync_api import sync_playwright

    LAST_DIR.mkdir(parents=True, exist_ok=True)
    out: dict[tuple[str, str], Path] = {}
    seen: set[str] = set()
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", headless=True)
        version = browser.version
        ctx = browser.new_context(
            viewport={"width": VIEWPORT[0], "height": VIEWPORT[1]},
            device_scale_factor=1,
            color_scheme="light",
            reduced_motion="reduce",
            locale="zh-CN",
            timezone_id="Asia/Shanghai",
        )
        ctx.add_init_script(CLOCK_JS)
        _register_stubs(ctx)
        page = ctx.new_page()

        def _on_request(req: Any) -> None:
            url = req.url or ""
            if "/api/" not in url:
                return
            idx = url.find("/api/")
            seen.add(url[idx:].split("#")[0])

        page.on("request", _on_request)
        for sc_id, hash_route, ready_text in SCENARIOS:
            if only and sc_id not in only:
                continue
            for theme in THEMES:
                url = "%s/?theme=%s&motion=low&shot=%s-%s#%s" % (
                    base, theme, sc_id, theme, hash_route)
                page.goto(url, wait_until="networkidle", timeout=45_000)
                page.wait_for_selector("text=%s" % ready_text, timeout=20_000)
                page.wait_for_function(
                    "document.fonts && document.fonts.status === 'loaded'", timeout=10_000)
                page.wait_for_timeout(200)
                png = LAST_DIR / ("%s.%s.png" % (sc_id, theme))
                page.screenshot(path=str(png), animations="disabled", caret="hide")
                if not png.is_file() or png.stat().st_size < MIN_PNG_BYTES:
                    raise RuntimeError("截图异常（%s：%s bytes < 下限 %d）——大概率白屏/未渲染"
                                       % (png.name, png.stat().st_size if png.is_file() else "缺文件",
                                          MIN_PNG_BYTES))
                out[(sc_id, theme)] = png
                print("  截图 %-26s %7d bytes" % (png.name, png.stat().st_size))
        ctx.close()
        browser.close()
    return out, version, seen


def _load_rgb(path: Path):
    """读成 (H, W, 3) int16 数组；缺依赖时抛出可读错误（交由 main 判 rc=2）。"""
    import numpy as np
    from PIL import Image

    with Image.open(path) as im:
        return np.asarray(im.convert("RGB"), dtype=np.int16)


def _diff(a, b) -> tuple[int, int, int]:
    """返回 (差异像素数, 最大通道差, 总像素数)。差异判据：任一通道 > PIXEL_DELTA。"""
    import numpy as np

    if a.shape != b.shape:
        return -1, -1, int(a.shape[0] * a.shape[1])
    d = np.abs(a - b).max(axis=2)
    changed = int((d > PIXEL_DELTA).sum())
    return changed, int(d.max()), int(d.size)


def _manifest_from(shots: dict[tuple[str, str], Path], engine_version: str,
                   noise: float) -> dict[str, Any]:
    """由本次截图生成 manifest（**唯一事实源**：守卫与 runner 都读它）。"""
    files = []
    for sc_id, _route, _ready in SCENARIOS:
        for theme in THEMES:
            png = shots[(sc_id, theme)]
            files.append({
                "scenario": sc_id, "theme": theme, "file": png.name,
                "sha256": _sha256(png), "bytes": png.stat().st_size,
                "width": VIEWPORT[0], "height": VIEWPORT[1],
            })
    return {
        "schema": SCHEMA,
        "created": datetime.now().strftime("%Y-%m-%d"),
        "tool": "tools/_visual_regression.py",
        "engine": "msedge",
        "engine_version": engine_version,
        "playwright_note": "venv 内 Python Playwright（非 npm 依赖）；浏览器用系统 Edge 通道",
        "viewport": list(VIEWPORT),
        "themes": list(THEMES),
        "scenarios": [s[0] for s in SCENARIOS],
        "clock": CLOCK,
        "template_stub": True,
        "pixel_delta": PIXEL_DELTA,
        "max_changed_ratio": MAX_CHANGED_RATIO,
        "noise_floor_ratio": round(noise, 8),
        "shots": files,
    }


def _write_manifest(manifest: dict[str, Any]) -> None:
    """把 manifest 写成带缩进的 JSON（`ensure_ascii=False` 保留中文场景说明）。"""
    (BASELINE_DIR / MANIFEST_REL).write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _load_manifest() -> dict[str, Any]:
    """读基线 manifest；缺失/损坏由调用方转成 rc=2 的显式说明。"""
    return json.loads((BASELINE_DIR / MANIFEST_REL).read_text(encoding="utf-8"))


def _measure_noise(shots: dict[tuple[str, str], Path]) -> tuple[float, dict[tuple[str, str], Path]]:
    """**重拍一遍**并逐张对比，返回 (最大噪声比例, 第二轮截图)。

    为什么基线更新要重拍：如果环境本身会抖（字体/动画/时间），把第一轮存成基线
    就等于把噪声固化 ⇒ 之后每天随机判红。宁可在这里多花 20 秒。
    """
    print("\n[噪声地板] 同场景重拍一遍，量自身复现误差…")
    tmp_dir = WORK_DIR / "noise"
    if tmp_dir.is_dir():
        shutil.rmtree(tmp_dir, ignore_errors=True)
    tmp_dir.mkdir(parents=True, exist_ok=True)
    second, _version = _capture_all_into(tmp_dir)
    worst = 0.0
    worst_key = ""
    for key, png in shots.items():
        changed, maxd, total = _diff(_load_rgb(png), _load_rgb(second[key]))
        # 尺寸不一致按 1.0 计（绝不当成"零噪声"）
        ratio = 1.0 if changed < 0 else changed / total
        if ratio > worst:
            worst, worst_key = ratio, "%s/%s" % key
        print("  %-22s changed=%-6d ratio=%.8f maxdelta=%s" % (
            "%s/%s" % key, changed, ratio, maxd))
    if worst > 0:
        print("  ⚠ 最大噪声出现在 %s" % worst_key)
    return worst, second


def _capture_all_into(target: Path) -> tuple[dict[tuple[str, str], Path], str]:
    """与 `_capture_all` 相同，但截图落到指定目录（供噪声地板复测）。"""
    from playwright.sync_api import sync_playwright

    backend_dir = WORK_DIR / "data"
    out: dict[tuple[str, str], Path] = {}
    with _Backend(backend_dir) as be:
        if not be.wait_ready():
            raise RuntimeError("后端未就绪（噪声复测）\n" + be.log_tail())
        with sync_playwright() as p:
            browser = p.chromium.launch(channel="msedge", headless=True)
            version = browser.version
            ctx = browser.new_context(
                viewport={"width": VIEWPORT[0], "height": VIEWPORT[1]},
                device_scale_factor=1, color_scheme="light", reduced_motion="reduce",
                locale="zh-CN", timezone_id="Asia/Shanghai",
            )
            ctx.add_init_script(CLOCK_JS)
            _register_stubs(ctx)  # 单源：与 _capture_all 共用同一份登记表
            page = ctx.new_page()
            for sc_id, hash_route, ready_text in SCENARIOS:
                for theme in THEMES:
                    url = "%s/?theme=%s&motion=low&shot=%s-%s#%s" % (
                        be.base, theme, sc_id, theme, hash_route)
                    page.goto(url, wait_until="networkidle", timeout=45_000)
                    page.wait_for_selector("text=%s" % ready_text, timeout=20_000)
                    page.wait_for_function(
                        "document.fonts && document.fonts.status === 'loaded'", timeout=10_000)
                    page.wait_for_timeout(200)
                    png = target / ("%s.%s.png" % (sc_id, theme))
                    page.screenshot(path=str(png), animations="disabled", caret="hide")
                    out[(sc_id, theme)] = png
            ctx.close()
            browser.close()
    return out, version


def cmd_check(only: set[str] | None) -> int:
    """校验模式：截图并与基线逐张比对。

    退出码：0 = 全部在阈值内；1 = 有超阈值差异（附差异图目录）；2 = 环境/基线不满足
    （前端产物过期、Playwright 缺失、后端起不来、Edge 大版本变化）—— **不是通过**。
    """
    problem = _build_freshness_problem() or _playwright_missing_reason()
    if problem:
        print("SKIP(rc=2)：%s" % problem)
        return 2
    # 静态对账放**最前**：不跑浏览器也能拦住「api.ts 多了个没登记的接口」，
    # 否则要等 2 分钟截图完才发现，且此时人容易顺手 --update 把它固化。
    static_problems = _static_audit()
    if static_problems:
        _report_api_audit(static_problems, phase="静态 · 未跑浏览器")
        print("\n----- 结果：FAIL（接口覆盖面登记不全，先补 API_COVERAGE 再校验）-----")
        return 1
    try:
        manifest = _load_manifest()
    except (OSError, ValueError) as exc:
        print("SKIP(rc=2)：基线清单读不出（%s）——先确认 tests/visual_baseline/ 已入库，"
              "有意重建请走 --update --reason" % exc)
        return 2
    expected = {(s, t) for s in manifest["scenarios"] for t in manifest["themes"]}
    if only:
        expected = {k for k in expected if k[0] in only}
    with _Backend(WORK_DIR / "data") as be:
        if not be.wait_ready():
            print("SKIP(rc=2)：后端未就绪\n" + be.log_tail())
            return 2
        try:
            shots, version, seen = _capture_all(be.base, only)
        except Exception as exc:  # noqa: BLE001 — 截图链路失败必须如实回报
            print("SKIP(rc=2)：截图失败（%s: %s）\n%s" % (type(exc).__name__, exc, be.log_tail()))
            return 2
        try:
            narrow_problems = _check_narrow(be.base, only)
        except Exception as exc:  # noqa: BLE001 — 量不到要判红，不能当「没问题」
            narrow_problems = ["窄屏检查链路失败（%s: %s）⇒ 判红不猜"
                               % (type(exc).__name__, str(exc)[:100])]
    major_now = version.split(".")[0]
    major_base = str(manifest.get("engine_version", "")).split(".")[0]
    if major_now and major_base and major_now != major_base:
        print("SKIP(rc=2)：浏览器大版本变了（基线 %s → 当前 %s）⇒ 渲染器换了，"
              "先确认差异来源再 --update" % (manifest.get("engine_version"), version))
        return 2
    # 运行时对账（行为判据）：实际请求必须落在登记表内，且 absent 不得出现。
    run_problems = (audit_runtime_requests(seen)
                    + audit_stub_hits(
                        STUB_HITS, {s[0] for s in SCENARIOS} if not only else set(only))
                    + narrow_problems)
    _report_api_audit(
        run_problems,
        phase="运行时对账 · 实际请求 %d 条 + 窄屏 %d 场景"
              % (len(seen), len({s[0] for s in SCENARIOS} if not only else only)))
    if run_problems:
        print("\n----- 结果：FAIL（接口覆盖面 / 窄屏溢出 有问题 ⇒ 基线不可信）-----")
        return 1
    files = {(s["scenario"], s["theme"]): s for s in manifest["shots"]}
    fails = 0
    print("\n%-14s %-6s %10s %10s %10s  %s" % ("场景", "主题", "差异像素", "比例", "最大差", "判定"))
    for key in sorted(expected):
        png = shots.get(key)
        if png is None:
            print("  %-14s %-6s  ——  缺截图" % key)
            fails += 1
            continue
        base_png = BASELINE_DIR / Path(files[key]["file"]).name
        if not base_png.is_file():
            print("  %-14s %-6s  ——  基线文件不在：%s" % (key[0], key[1], base_png.name))
            fails += 1
            continue
        changed, maxd, total = _diff(_load_rgb(base_png), _load_rgb(png))
        ratio = 0.0 if changed < 0 else changed / total
        ok = changed >= 0 and ratio <= MAX_CHANGED_RATIO
        if changed < 0:
            print("  %-14s %-6s  尺寸不一致" % key)
        else:
            print("  %-14s %-6s %10d %10.6f %10d  %s" % (
                key[0], key[1], changed, ratio, maxd, "PASS" if ok else "FAIL"))
        if not ok:
            fails += 1
    print("\n----- 结果：%d PASS / %d FAIL（阈值：差异像素比例 ≤ %.6f，单通道 > %d 计差异）-----"
          % (len(expected) - fails, fails, MAX_CHANGED_RATIO, PIXEL_DELTA))
    if fails:
        print("提示：差异图落在 logs/visual_env/last/；确认是有意改动后执行 --update --reason \"…\"")
        return 1
    return 0


def cmd_update(reason: str) -> int:
    """重建基线：截图 → **噪声复测通过** → 才替换旧基线 → 写 manifest 与理由留痕。

    退出码：0 = 已重建；2 = 理由缺失/过短、环境不满足或噪声 > 0（**旧基线保持原样**）。
    """
    if len(reason.strip()) < MIN_REASON_LEN:
        print("拒绝：--update 必须同时给 --reason（≥%d 字），把「为什么重建基线」写清楚、可追溯"
              % MIN_REASON_LEN)
        return 2
    problem = _build_freshness_problem() or _playwright_missing_reason()
    if problem:
        print("SKIP(rc=2)：%s" % problem)
        return 2
    # 重建基线时同样要过接口覆盖面：否则「漏桩导致的漂」会被**固化成新基线**。
    static_problems = _static_audit()
    if static_problems:
        _report_api_audit(static_problems, phase="静态 · 重建前")
        print("\n拒绝重建：接口覆盖面登记不全（漏桩的漂会被固化成基线）")
        return 2
    with _Backend(WORK_DIR / "data") as be:
        if not be.wait_ready():
            print("SKIP(rc=2)：后端未就绪\n" + be.log_tail())
            return 2
        try:
            shots, version, seen = _capture_all(be.base)
        except Exception as exc:  # noqa: BLE001
            print("SKIP(rc=2)：截图失败（%s: %s）\n%s" % (type(exc).__name__, exc, be.log_tail()))
            return 2
    run_problems = audit_runtime_requests(seen) + audit_stub_hits(
        STUB_HITS, {s[0] for s in SCENARIOS})
    _report_api_audit(run_problems, phase="运行时 · 实际请求 %d 条" % len(seen))
    if run_problems:
        print("\n拒绝重建：接口覆盖面与运行时不符（先把漏桩的环境依赖改成 stub）")
        return 2
    noise, _second = _measure_noise(shots)
    if noise > 0:
        print("SKIP(rc=2)：环境复现误差 %.8f > 0 —— 基线会被噪声固化，先查为什么两次不一样"
              % noise)
        return 2
    # 确认两轮一致后才替换旧基线：截图/噪声任何一步失败都保留原基线，不制造"无基线"空档。
    if BASELINE_DIR.is_dir():
        shutil.rmtree(BASELINE_DIR)
    BASELINE_DIR.mkdir(parents=True)
    for key, png in shots.items():
        shutil.copy2(png, BASELINE_DIR / png.name)
    manifest = _manifest_from(shots, version, noise)
    _write_manifest(manifest)
    history = WORK_DIR / "update_history.jsonl"
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    with open(history, "a", encoding="utf-8") as f:
        f.write(json.dumps({
            "at": datetime.now().isoformat(timespec="seconds"),
            "reason": reason.strip(),
            "engine_version": version,
            "files": len(manifest["shots"]),
            "noise": noise,
        }, ensure_ascii=False) + "\n")
    print("\n已重建基线：%s（%d 张，引擎 %s，噪声地板 %.8f）" % (
        _rel(BASELINE_DIR), len(manifest["shots"]), version, noise))
    print("理由已留痕：%s" % _rel(history))
    return 0


def _selftest() -> list[str]:
    """判别力自检：每条判据都要能被**注入的缺陷**触发（恒真的断言也是绿的）。

    不跑浏览器、不碰基线 —— 只喂合成输入给纯函数，外加对真实 `api.ts` 的正例。
    """
    problems: list[str] = []
    real = dict(API_COVERAGE)
    src_real, errs = _read_api_sources()
    if errs:
        problems.extend(errs)

    def expect(cond: bool, msg: str) -> None:
        if not cond:
            problems.append(msg)

    def restore() -> None:
        API_COVERAGE.clear()
        API_COVERAGE.update(real)

    # 0) 正例：真实 api.ts + 真实登记表 ⇒ 必须 0 问题（否则本判据日常就在假红）
    base = audit_api_coverage(src_real)
    expect(not base, "正例不成立（真实数据被判 %d 条）：%s" % (len(base), base[:2]))

    # 1) 新增接口未登记 ⇒ 必须抓出
    got = audit_api_coverage(src_real + "\nconst z = '/brand-new-endpoint'\n")
    expect(any("brand-new-endpoint" in p for p in got), "未登记的新接口没被抓出")

    # 2) 悬空条目（登记了但代码里没有）⇒ 必须抓出
    API_COVERAGE["/ghost-endpoint"] = ("stable", "合成用例：登记表腐化", None)
    got = audit_api_coverage(src_real)
    expect(any("ghost-endpoint" in p for p in got), "悬空条目没被抓出")
    restore()

    # 3) 理由过短 ⇒ 必须抓出（没有理由的登记等于没有判据）
    API_COVERAGE["/stats"] = ("stable", "短", None)
    got = audit_api_coverage(src_real)
    expect(any("过短" in p for p in got), "过短理由没被抓出")
    restore()

    # 4) 类别非法 ⇒ 必须抓出
    API_COVERAGE["/projects"] = ("maybe", "合成用例：类别写错", None)
    got = audit_api_coverage(src_real)
    expect(any("非法" in p for p in got), "非法类别没被抓出")
    restore()

    # 5) 登记为 stub 但没有 handler ⇒ 必须抓出
    API_COVERAGE["/templates"] = ("stub", real["/templates"][1], None)
    got = audit_api_coverage(src_real)
    expect(any("没有 handler" in p for p in got), "stub 缺 handler 没被抓出")
    restore()

    # 6) 运行时：未登记请求 ⇒ 必须抓出
    got = audit_runtime_requests({"/api/never-registered/x"})
    expect(any("never-registered" in p for p in got), "运行时未登记请求没被抓出")

    # 7) 运行时：absent 被真请求 ⇒ 必须抓出（登记表腐化）
    got = audit_runtime_requests({"/api/update/check"})
    expect(any("absent" in p for p in got), "absent 违规没被抓出")

    # 8) 运行时：正常请求（含动态段与查询串）⇒ 必须 0 问题
    got = audit_runtime_requests({
        "/api/templates", "/api/tasks/t-demo", "/api/tasks/t-demo/events?since=0",
        "/api/system/info?x=1",
    })
    expect(not got, "正常请求被误判：%s" % got[:2])

    # 9) 桩命中：全量跑时某桩 0 命中 ⇒ 必须抓出
    got = audit_stub_hits({}, {s[0] for s in SCENARIOS})
    expect(len(got) >= 1, "全量跑时桩 0 命中没被抓出")
    got = audit_stub_hits({p: 1 for p, v in API_COVERAGE.items() if v[0] == "stub"},
                          {s[0] for s in SCENARIOS})
    expect(not got, "桩都命中时被误判：%s" % got[:2])

    # 10) 子集跑（--only）不要求全部桩命中 ⇒ 不许误伤
    got = audit_stub_hits({}, {"settings"})
    expect(not got, "--only 子集被误判：%s" % got[:2])

    # 11) 窄屏：横向溢出 ⇒ 必须抓出
    got = audit_narrow_metrics("home", {
        "innerWidth": 390, "scrollWidth": 410, "overflow": 20, "bad": []})
    expect(any("溢出" in p for p in got), "窄屏横向溢出没被抓出")

    # 12) 窄屏：元素越界 ⇒ 必须抓出
    got = audit_narrow_metrics("home", {
        "innerWidth": 390, "scrollWidth": 390, "overflow": 0, "bad": ["div.x[0,410]"]})
    expect(any("越出视口" in p for p in got), "窄屏越界元素没被抓出")

    # 13) 窄屏：正例（实测 5 场景都是这个形态）⇒ 0 问题
    got = audit_narrow_metrics("home", {
        "innerWidth": 390, "scrollWidth": 390, "overflow": 0, "bad": []})
    expect(not got, "窄屏正常被误判：%s" % got[:2])

    # 14) 窄屏：量不出 / 值非法 ⇒ 判红不猜
    got = audit_narrow_metrics("home", {"overflow": "oops"})
    expect(bool(got), "窄屏量不出结果时没判红（不能静默通过）")
    got = audit_narrow_metrics("home", {
        "innerWidth": 390, "scrollWidth": 390, "overflow": "x", "bad": []})
    expect(bool(got), "窄屏溢出值非法时没判红")
    return problems


def main(argv: list[str] | None = None) -> int:
    """CLI 入口：默认校验；`--update --reason` 重建；`--only` 只校验指定场景。"""
    ap = argparse.ArgumentParser(description="视觉回归 runner（W1-5）")
    ap.add_argument("--update", action="store_true", help="重建基线（必须配 --reason）")
    ap.add_argument("--reason", default="", help="重建基线的原因（留痕用，≥6 字）")
    ap.add_argument("--only", default="", help="只跑这些场景（逗号分隔）")
    ap.add_argument("--selftest", action="store_true",
                    help="判别力自检：不跑浏览器，只验接口覆盖面判据能被缺陷触发")
    args = ap.parse_args(argv)
    if args.selftest:
        problems = _selftest()
        for p in problems:
            print("  FAIL " + p)
        if problems:
            print("----- 结果：FAIL（%d 条判别力不成立）-----" % len(problems))
            return 1
        print("  判别力自检：正例 / 未登记 / 悬空 / 理由过短 / 类别非法 / stub 缺 handler / "
              "运行时未登记 / absent 违规 / 正常请求不误伤 / 桩 0 命中 / --only 不误伤 / "
              "窄屏溢出 / 窄屏越界 / 窄屏正例 / 窄屏量不出判红 "
              "—— 十五类均符合预期 ✓")
        print("----- 结果：PASS -----")
        return 0
    only = {s.strip() for s in args.only.split(",") if s.strip()} or None
    if only:
        unknown = only - {s[0] for s in SCENARIOS}
        if unknown:
            print("未知场景：%s（可选：%s）" % (
                ", ".join(sorted(unknown)), ", ".join(s[0] for s in SCENARIOS)))
            return 2
        if args.update:
            print("拒绝：--update 必须覆盖全部场景（--only 只能用于校验）")
            return 2
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    try:
        if args.update:
            return cmd_update(args.reason)
        return cmd_check(only)
    except ImportError as exc:
        print("SKIP(rc=2)：缺依赖（%s）——本 runner 需 Pillow + numpy，且 Playwright 本地可用" % exc)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
