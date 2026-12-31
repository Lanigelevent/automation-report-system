"""系统域：健康 / 信息 / 设置 / 打开目录 / 统计 / 总览导出 / 引擎复检。

【2026-10-30】维护动作与台账导入已按职责拆出（**纯搬移**）：
``api/maintenance.py``（不可逆端点：清空 / 恢复 / 清理，均需显式 confirm）与
``api/ledger.py``（不可信客户文件的台账解析，公式注入防线所在）。
本模块只剩读多写少的本机配置端点。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

from flask import Response, request

from .. import config, pathguard, tplconfig
from ..engine import SPREADSHEET_PROG_IDS, detect_engine
from ..engine_modes import ENGINE_SIMULATED, is_simulated
from ..scheduler import clean_schedule
from ..status_labels import (
    DATASET_STATUS_LABELS,
    TASK_STATUS_LABELS,
    dataset_status_label,
    task_status_label,
)
from ..store import now_iso
from . import common
from .blueprint import bp
from .common import BadRandomParams, _clean_run_params, _ctx, _err, _json_body, _ok, _tpl_or_404


# --------------------------------------------------------------------------- #
# 系统
# --------------------------------------------------------------------------- #
@bp.get("/health")
def health():
    """健康检查（OPS-11）：除 status=up 外给最小就绪信号（数据目录可写 / 当前引擎模式）。"""
    return _ok({
        "status": "up",
        "at": now_iso(),
        "storeWritable": bool(os.access(str(config.DATA_DIR), os.W_OK)),
        "engineMode": str(_ctx()["engine"].mode),
    })


def _log_file_path() -> str:
    """运行日志落点（单源在 core 的 utils.log.run_log_path；取不到时如实回空串）。"""
    try:
        from monitor_tool.utils.log import run_log_path
        return os.path.abspath(run_log_path())
    except Exception:
        return ""


def _active_tasks(ctx) -> list:
    """在跑任务遥测（2026-10-06 A2）。取不到一律回空列表，不让观测功能拖垮信息接口。

    刻意**不抛错**：这是纯观测字段，为它让 `/system/info` 500 是不划算的取舍
    （信息页在设置页与任务页都会被读）。真实故障另有 `_log_file_path()` 兜底。
    """
    try:
        return ctx["registry"].active_telemetry()
    except Exception:
        return []


def _build_version(fallback: str) -> str:
    """完整构建号（PROD-09）：冻结态读 exe 文件版本四段；源码态回退语义版本。"""
    try:
        if not getattr(sys, "frozen", False):
            return fallback
        import win32api  # ADR-3-lazy: 仅冻结态读 exe 版本资源，源码态不付导入成本
        info = win32api.GetFileVersionInfo(sys.executable, "\\")
        ms, ls = info["FileVersionMS"], info["FileVersionLS"]
        return "%d.%d.%d.%d" % ((ms >> 16) & 0xffff, ms & 0xffff,
                               (ls >> 16) & 0xffff, ls & 0xffff)
    except Exception:
        return fallback


@bp.get("/system/info")
def system_info():
    ctx = _ctx()
    import platform

    from monitor_tool.utils.version import __version__

    # 演练模式（客户评审 P1-7）：设置页可自助开启，开启后界面与任务都按沙箱模拟执行
    # 2026-10-16 P1-4：模式串与判定改由**注册表单源**（原为就地硬编码 "com"/"simulated"）
    prefer_sim = bool(ctx["store"].settings().get("preferSimulation"))
    engine_dict = ctx["engine"].as_dict()
    if prefer_sim and not is_simulated(engine_dict.get("mode")):
        engine_dict = {**engine_dict, "mode": ENGINE_SIMULATED, "available": False,
                       "simulated": True,
                       "reason": "已开启演练模式（设置页）：不驱动真实 WPS、不写真实汇总表"}

    return _ok({
        "version": __version__,
        "buildVersion": _build_version(__version__),
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "engine": engine_dict,
        # 明确告知前端：只接受表格 ProgID，Kwps（文字）永不参与回退
        "spreadsheetProgIds": list(SPREADSHEET_PROG_IDS),
        # 「设置」页要把真实落盘位置摊开给用户看（本地桌面工具，路径即信息）
        "paths": {
            "dataDir": str(config.DATA_DIR),
            "uploadDir": str(config.UPLOAD_DIR),
            "reportsDir": str(config.REPORTS_DIR),
            "templateDirs": [str(p) for p in config.TEMPLATE_DIRS],
            # 运行日志实际落点（与桌面端同一个文件，单源在 utils.log.run_log_path）
            "logFile": _log_file_path(),
            "frozen": config.FROZEN,
        },
        "limits": {
            "maxUploadMb": config.MAX_UPLOAD_MB,
            "allowedExt": sorted(config.ALLOWED_EXT),
        },
        # 【R4-4】当前生效的**路径策略**（日报表 / PDF 输出允许落在哪些根）。
        # 界面据此提示用户"这个目录没被允许，去设置里登记"，
        # 而不是让人对着 400 猜「路径非法」是什么意思。
        "pathPolicy": pathguard.policy(_ctx()["store"].settings()),
        # 【2026-10-06 A2】在跑任务的运行时遥测：已运行时长 / 最后心跳 / 距上次
        # 进度推进的秒数。**纯新增键**，不改动任何既有键。
        # 为什么必须有：改动前任务卡死（WPS 弹窗未消纳 / RPC 挂死）时界面上
        # 没有任何数字能说明"它已经 40 分钟没动"，用户无法判断该等还是该杀进程；
        # 这是「不知道死了没有」本身就是风险的状态。
        "activeTasks": _active_tasks(ctx),
    })


@bp.get("/system/settings")
def get_settings():
    return _ok(_ctx()["store"].settings())


@bp.post("/system/open-folder")
def open_folder():
    """打开本机某个目录（白名单）。body: ``{"target": "...", "templateId": "..."}``"""
    body, bad = _json_body()
    if bad:
        return bad
    target = str(body.get("target") or "").strip()
    fixed = {"data": config.DATA_DIR, "reports": config.REPORTS_DIR,
             "uploads": config.UPLOAD_DIR}
    if target in fixed:
        path = str(fixed[target])
    elif target == "logs":
        from monitor_tool.utils.log import run_log_path
        path = os.path.dirname(os.path.abspath(run_log_path()))
    elif target in ("template", "backups"):
        tpl, bad = _tpl_or_404(str(body.get("templateId") or ""))
        if bad:
            return bad
        tp = tplconfig.template_path_of(tpl)
        if target == "template":
            path = os.path.dirname(os.path.abspath(tp))
        else:
            from monitor_tool.core import backup as core_backup
            path = core_backup.backup_dir(tp)
    elif target == "templateDir":
        # 模板扫描目录本身（2026-09-25 用户视角审查）：无模板时用户需要知道把
        # .xlsm 放哪 —— 打开第一个存在的候选目录，而不是要求先有一个模板。
        path = ""
        for d in config.TEMPLATE_DIRS:
            if d.is_dir():
                path = str(d)
                break
        if not path:
            return _err("模板扫描目录均不存在：{}".format(
                "、".join(str(p) for p in config.TEMPLATE_DIRS)), 404)
    else:
        return _err("target 不在白名单内（data / reports / uploads / logs / "
                    "template / backups / templateDir）")

    # 经 common 属性晚绑定：契约测试按 app.api.common._open_folder 打桩。
    # 返回结构化三元组 (成功, 说明, 建议状态码) —— 状态码由打开方按失败原因
    # 给出，不再靠中文文案子串反推（文案一改状态码就漂移的隐患已消除）。
    ok, detail, code = common._open_folder(path)
    if not ok:
        return _err(detail, code)
    return _ok({"opened": detail})


_FORBIDDEN_ROOT_ENVS = (
    "SystemRoot", "WINDIR", "ProgramFiles", "ProgramFiles(x86)",
    "ProgramData", "ProgramW6432",
)


def _forbidden_root_reason(text: str) -> str | None:
    """SEC-05：拒绝把盘符根目录 / 系统目录登记为「允许的目录」（写盘面收窄）。"""
    try:
        p = Path(text).expanduser().resolve()
    except (OSError, RuntimeError, ValueError):
        return "路径无法解析"
    _drive, rest = os.path.splitdrive(str(p))
    if rest.strip("\\/") == "":
        return "不允许把盘符根目录（如 C:\\）登记为允许目录"
    blocked: list[Path] = []
    for env in _FORBIDDEN_ROOT_ENVS:
        val = os.environ.get(env)
        if val:
            try:
                blocked.append(Path(val).resolve())
            except (OSError, RuntimeError, ValueError):
                pass
    if os.name != "nt":
        blocked.extend(Path(x) for x in ("/etc", "/usr", "/bin", "/var", "/Windows"))
    for b in blocked:
        try:
            if p == b or p.is_relative_to(b):
                return "不允许登记系统目录或其子目录（命中 %s）" % b
        except (OSError, ValueError):
            continue
    return None


def _clean_path_roots(roots: object) -> tuple[list[str] | None, str | None]:
    """「允许的目录」校验（R4-4）：字符串数组 → 去空白 / 去重 / 限量。

    返回 ``(清单, 错误)``；错误非空即 400（不静默丢弃 —— 用户以为自己登记了，
    实际没生效，下次写盘时才被拒，那种"设置看着存了却不生效"最难查）。
    """
    if not isinstance(roots, list) or any(not isinstance(x, str) for x in roots):
        return None, "pathRoots 应为字符串数组（每行一个目录路径）"
    seen: dict[str, None] = {}
    for x in roots:
        t = x.strip()
        if not t:
            continue
        if len(t) > 400:
            return None, "pathRoots 里的目录路径过长（上限 400 字符）：%r" % t[:60]
        # ⚠ **必须绝对路径**：相对路径会按**服务端进程的工作目录**解析，而那个目录
        # 随启动方式变化（源码直跑 = 仓库根，冻结态 = 用户目录）⇒ 同一份配置在两种
        # 形态下指向不同地方 ⇒ "我明明登记了交付目录" 却报不在允许列表内，且无从排查。
        if not os.path.isabs(t):
            return None, "pathRoots 里的目录必须是**绝对路径**（当前：%r）" % t
        _forbid = _forbidden_root_reason(t)
        if _forbid:
            return None, "pathRoots 里的目录不被允许：%r（%s）" % (t, _forbid)
        seen[t] = None
        if len(seen) > 32:
            return None, "pathRoots 最多登记 32 个目录（当前已超）"
    return list(seen), None


def _clean_point_ledger(ledger: object) -> tuple[list[str] | None, str | None]:
    """台账清单校验：字符串数组 → 去空白 / 去重 / 限量。返回 ``(清单, 错误)``。"""
    if not isinstance(ledger, list) or any(not isinstance(x, str) for x in ledger):
        return None, "pointLedger 应为字符串数组（每行一个测点编号）"
    # 去空白、去重、限量：台账是客户手输/导入的清单，防误传大对象
    seen: dict[str, None] = {}
    for x in ledger:
        x = x.strip()
        if x:
            seen.setdefault(x, None)
    if len(seen) > 20000:
        return None, "pointLedger 过大（>20000 个测点编号），请精简后重试"
    return list(seen), None


def _clean_validation_rules(vr: object) -> tuple[dict | None, str | None]:
    """校验规则字段：未知键 / 布尔三项 / 阈值区间。返回 ``(规则, 错误)``。

    ``thresholdMm`` 的 NaN 不必单独拦：``0 < nan <= 100000`` 恒 False ⇒ 走同一条 400 文案，
    与 ``common.sane_threshold_mm`` 的回落口径互补（这里拒绝写入，那里兜住历史脏值）。
    """
    if not isinstance(vr, dict):
        return None, "validationRules 应为对象"
    allowed_rules = {"requiredColumns", "pointWhitelist", "displacementThreshold", "thresholdMm"}
    unknown = set(vr) - allowed_rules
    if unknown:
        return None, "validationRules 含未知键：{}（允许：{}）".format(
            "、".join(sorted(unknown)), "、".join(sorted(allowed_rules)))
    for key in ("requiredColumns", "pointWhitelist", "displacementThreshold"):
        if key in vr and not isinstance(vr[key], bool):
            return None, f"validationRules.{key} 应为布尔值（当前：{vr[key]!r}）"
    if "thresholdMm" in vr:
        try:
            tm = float(vr["thresholdMm"])
        except (TypeError, ValueError):
            return None, "validationRules.thresholdMm 应为数值（当前：{!r}）".format(vr["thresholdMm"])
        # 与界面口径一致：阈值必须为正且在合理量级内（毫米）
        if not (0 < tm <= 100000):
            return None, f"validationRules.thresholdMm 应在 0~100000 之间（当前：{tm:g}）"
        vr["thresholdMm"] = tm
    return vr, None


@bp.patch("/system/settings")
def patch_settings():
    """保存设置。**白名单字段自身也要过校验**：否则 API 直调可写入 theme=banana、
    thresholdMm=-5 这类破坏界面映射与超限判定的值（2026-09-25 测试）。非法一律 400，不做静默回落。

    【2026-10-17 N1 拆分】原为 cc22 的单块。抽出 ``_clean_point_ledger`` 与
    ``_clean_validation_rules`` 两个校验器（第三个 runParams 的清洗早已下沉到
    ``_clean_run_params``），本函数只留「白名单 + 分派 + 落库」。**错误文案逐字未动**。
    """
    patch, bad = _json_body()
    if bad:
        return bad
    # runParams：报表生成参数的持久化（FR-10 参数持久化）——下次打开沿用，与桌面版一致
    allowed = {"theme", "lowMotion", "activeProjectId", "validationRules", "runParams",
               "pointLedger", "preferSimulation", "pathRoots", "schedule"}
    clean = {k: v for k, v in patch.items() if k in allowed}
    if not clean:
        return _err(f"没有可更新的字段（允许：{'、'.join(sorted(allowed))}）")
    if "theme" in clean and clean["theme"] not in ("system", "light", "dark"):
        return _err(f"theme 取值非法（应为 system / light / dark 之一，当前：{clean['theme']!r}）")
    if "lowMotion" in clean:
        clean["lowMotion"] = bool(clean["lowMotion"])
    if "preferSimulation" in clean:
        clean["preferSimulation"] = bool(clean["preferSimulation"])
    if "pointLedger" in clean:
        ledger, ledger_err = _clean_point_ledger(clean["pointLedger"])
        if ledger_err:
            return _err(ledger_err)
        clean["pointLedger"] = ledger
    if "validationRules" in clean:
        rules, rules_err = _clean_validation_rules(clean["validationRules"])
        if rules_err:
            return _err(rules_err)
        clean["validationRules"] = rules
    if "runParams" in clean:
        # 2026-10-06（B2 修复）：此前是 `isinstance(..., dict)` 才清洗，**非 dict 时原样落库**——
        # 传 `runParams: "abc"` / `[1,2]` 会写进 store，下次 engine 执行 `rp.get("rounds")`
        # 抛 AttributeError → 500，且脏值已持久化、界面再也读不回配置。
        # 与 theme / pointLedger 同口径：类型不符即 400，不接受"原样存着"。
        if not isinstance(clean["runParams"], dict):
            return _err("runParams 应为对象（当前：{!r}）".format(clean["runParams"]))
        try:
            clean["runParams"] = _clean_run_params(clean["runParams"])
        except BadRandomParams as exc:
            return _err(str(exc), 400)
    if "pathRoots" in clean:
        # 【R4-4】"允许的目录"列表：字符串数组，元素是**绝对目录路径**。
        # 非数组 ⇒ 400（同 runParams 口径：不接受"原样存着"的脏值）。
        roots, roots_err = _clean_path_roots(clean["pathRoots"])
        if roots_err:
            return _err(roots_err)
        clean["pathRoots"] = roots
    _sched_patch = clean.pop("schedule") if "schedule" in clean else None
    if _sched_patch is not None:
        # 【2026-12-25 审查轮】schedule 的「读当前 → 合并校验 → 写回」必须在 store 锁内
        # 原子完成，否则会与调度器 _persist_status 的状态写回互相覆盖（丢用户改动）。
        def _merge_sched(cur: dict[str, Any]) -> dict[str, Any]:
            sched, sched_err = clean_schedule(_sched_patch, base=cur)
            if sched_err or sched is None:
                raise ValueError(sched_err or "schedule 形状校验未通过")
            return sched

        try:
            _ctx()["store"].update_schedule(_merge_sched)
        except ValueError as exc:
            return _err(str(exc))
    new_settings = _ctx()["store"].patch_settings(clean) if clean else _ctx()["store"].settings()
    # 【W2-6】schedule 改动后刷新调度器：启用⇒起 tick 线程、停用⇒停、
    # 改时刻/模板⇒下个 tick 生效。reload 幂等（已起线程不重复起）。
    if _sched_patch is not None:
        _ctx()["scheduler"].reload(new_settings)
    return _ok(new_settings)


@bp.get("/stats")
def stats():
    return _ok(_ctx()["store"].stats())


# 导出用的中文标签不再自带一份——原 ``_DS_STATUS`` / ``_TASK_STATUS`` 与前端
# ``lib/format.ts`` 是两份真源且已漂移（running：这里「执行中」/ 前端「生成中」），
# 而**两侧都没有任何测试盯着**（后端契约零断言、前端测试整体 mock）。
# 现统一取 ``app.status_labels`` 单源（前端镜像见
# ``web/frontend/src/constants/status.ts``，一致性由
# ``tools/_verify_status_labels.py`` 双向守卫）。


@bp.get("/dashboard/export")
def dashboard_export():
    """把工作台总览导出为 CSV（UTF-8 BOM + CRLF，WPS / Excel 直接打开不乱码）。

    设计取舍
    --------
    · **长表**（一行一个事实）而不是宽表：工作台四类内容（总览指标 / 数据批次 /
      报表任务 / 交付记录）字段并不同构，硬塞进同一组列会得到一堆空列或含义漂移的列。
      长表每行自描述，在 WPS 里也能直接做透视。
    · **数据为空也照实导出**（只剩表头 + 图例），绝不返回"看起来成功其实是空文件"。
    · 真实行数回写 ``X-Export-Rows``，前端据此**如实**提示导出了多少行。
    """
    import csv
    import io
    from datetime import datetime
    from urllib.parse import quote

    store = _ctx()["store"]
    st = store.stats()
    projects = {p["id"]: p for p in store.projects()}

    def pname(pid: str) -> str:
        return (projects.get(pid or "") or {}).get("name") or (pid or "")

    rows: list = []
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    # ---- 总览指标 ----
    for label, value in (
        ("在监项目数", st["monitoredProjects"]),
        ("数据批次总数", st["totalDatasets"]),
        ("待处理批次", st["pendingDatasets"]),
        ("其中今日新增", st["pendingToday"]),
        ("执行中任务", st["runningTasks"]),
        ("累计已交付", st["deliveredThisWeek"]),
        ("超限预警(处)", st["overLimit"]),
        ("校验通过率(%)", st["validatedRatio"]),
    ):
        rows.append(["总览", "", "全部在监项目", "", label, value, stamp, ""])

    # ---- 数据批次（一个批次多行，指标逐项列出）----
    for d in store.datasets():
        base = ["数据批次", pname(d.get("projectId")), d.get("name", ""),
                dataset_status_label(d.get("status", "")), ]
        when = d.get("createdAt", "")
        for label, value in (("测点数", d.get("points")), ("文件大小(MB)", d.get("sizeMb")),
                             ("期数", d.get("period")), ("缺失列", d.get("missingColumns")),
                             ("未登记测点", d.get("unmatchedPoints")), ("超限处数", d.get("overLimit"))):
            rows.append(base + [label, value, when, ""])

    # ---- 报表任务 ----
    for t in store.tasks():
        base = ["报表任务", pname(t.get("projectId")), t.get("title", ""),
                task_status_label(t.get("status", ""))]
        engine_note = "沙箱模拟" if t.get("simulated") else "WPS 直连"
        for label, value in (("进度(%)", t.get("progress")), ("执行轮次", t.get("rounds")),
                             ("输出文件数", len(t.get("files") or [])),
                             ("是否导出PDF", "是" if t.get("exportPdf") else "否")):
            rows.append(base + [label, value, t.get("createdAt", ""), engine_note])
        rows.append(base + ["完成时间", t.get("finishedAt") or "—", t.get("finishedAt") or "",
                            engine_note])

    # ---- 交付记录 ----
    for r in store.reports():
        rows.append(["交付记录", pname(r.get("projectId")), r.get("title", ""),
                     "已交付" if r.get("status") == "delivered" else "待确认",
                     "交付时间", "", r.get("deliveredAt", ""), r.get("id", "")])

    # ---- 图例（让 CSV 自描述，不必回头翻文档）----
    for code, label in sorted(DATASET_STATUS_LABELS.items()):
        rows.append(["图例", "数据批次状态", code, label, "", "", "", ""])
    for code, label in sorted(TASK_STATUS_LABELS.items()):
        rows.append(["图例", "报表任务状态", code, label, "", "", "", ""])

    buf = io.StringIO()
    def _csv_safe(cell: Any) -> Any:
        """中和公式注入（2026-09-25 审查 🔴#2）。

        csv.writer 只做引号转义；以 ``= + - @`` 或制表符开头的**文本**在 Excel/WPS
        里会被当公式/DDE 执行（实测 ``=HYPERLINK(...)`` 与 ``=cmd|' /C calc'!A1``
        均原样进入导出）。这些内容来自用户可控的批次名 / 任务标题，导出物又常被
        转发给他人 —— 写盘前统一加 ``'`` 前缀（OWASP CSV Injection 惯例）。
        数值类型不受影响（它们不以这些前缀开头）。
        """
        if isinstance(cell, str) and cell[:1] in ("=", "+", "-", "@", "\t"):
            return "'" + cell
        return cell

    writer = csv.writer(buf, lineterminator="\r\n")   # CRLF：WPS / Excel 兼容性最好
    writer.writerow(["分区", "项目", "对象", "状态", "指标", "数值", "发生时间", "备注"])
    writer.writerows([[_csv_safe(c) for c in row] for row in rows])

    name = "监测数据总览_{}.csv".format(datetime.now().strftime("%Y%m%d_%H%M"))
    resp = Response("\ufeff" + buf.getvalue(), mimetype="text/csv")   # Flask 会补 charset=utf-8
    resp.headers["Content-Disposition"] = (
        f"attachment; filename=overview.csv; filename*=UTF-8''{quote(name)}")
    # 前端据此如实提示"导出了 N 行"，并显示与后端一致的文件名
    resp.headers["X-Export-Rows"] = str(len(rows))
    resp.headers["X-Export-Filename"] = quote(name)
    resp.headers["Cache-Control"] = "no-store"
    return resp


@bp.post("/engine/recheck")
def engine_recheck():
    """把探测结果写回实例，便于现场切换 WPS 状态后热刷新。

    **必须 POST**（2026-10-07 独立审查 H2 收口）：本端点有副作用（替换引擎
    实例），而 GET 的 HTTP 语义要求安全/幂等 —— 预取器、链接检查器、浏览器
    缓存都可能无差别触发 GET，探测动作不该挂在它上面。
    """
    ctx = _ctx()
    ctx["engine"] = detect_engine(request.args.get("mode"))
    return _ok(ctx["engine"].as_dict())
