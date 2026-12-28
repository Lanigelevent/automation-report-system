"""维护域：清空记录 / 库健康 / 审计 / 诊断包 / 库恢复 / 上传件清理。

【2026-10-30 · §144 W2-3③】**按职责从 ``api/system.py`` 原样搬出**（判定、文案、
顺序逐字未改）。为什么单独成模块：这里的端点**风险等级与调用频率**都和系统信息类
端点不同 —— 多数不可逆（清空 / 恢复）且必须显式 ``confirm``。放在同一个 900 行
模块里，review 时无法一眼区分「哪些端点会删数据」；拆开后本文件即「破坏性操作清单」。

【2026-10-30 · §146 W2-5④】崩溃回路（启动扫描 + 转储收集）整块下沉到 ``api/crash.py``
（只读的问题发现链路，与本文件的破坏性操作风险等级不同）。W2-5 曾让本文件涨到 525 行、
撞穿超大模块行数预算；按预算闸「先做结构拆分」的要求拆出后回落到预算内。诊断包的
崩溃收集改调 ``crash.collect_crash_dumps``（与启动扫描同一谓词，单一事实源）。

⚠ 纯搬移：路由路径、错误文案、审计事件名全部不动 ⇒ 前端与契约测试零改动。
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from flask import request, send_file

from .. import audit, config
from .blueprint import bp
from .common import _ctx, _err, _inside_upload_dir, _json_body, _ok
from .crash import collect_crash_dumps


# --------------------------------------------------------------------------- #
# 维护：清空全部业务记录
# --------------------------------------------------------------------------- #
def _purge_inventory(store) -> dict[str, Any]:
    """统计「清空全部记录」的真实影响面（记录条数 + 可直接删掉的文件）。

    确认对话框必须给**真实计数**，而不是一句笼统的"确定清空吗" ——
    用户在按下之前就该知道自己会失去什么。
    """
    counts = store.purge_counts()

    def _scan(d: Path) -> tuple[int, float]:
        n, size = 0, 0
        try:
            for p in d.iterdir():
                if p.is_file():
                    n += 1
                    try:
                        size += p.stat().st_size
                    except OSError:
                        pass
        except OSError:
            pass
        return n, round(size / 1024 / 1024, 3)

    up_n, up_mb = _scan(config.UPLOAD_DIR)
    ar_n, ar_mb = _scan(config.REPORTS_DIR)
    records_total = sum(counts.values())
    return {
        "records": counts,
        "files": {"uploads": up_n, "uploadMb": up_mb,
                  "artifacts": ar_n, "artifactMb": ar_mb},
        "recordsTotal": records_total,
        # 记录与文件都为空 → 前端据此把按钮置灰（无事可清时不该让人误按）
        "empty": records_total == 0 and up_n == 0 and ar_n == 0,
    }


@bp.get("/maintenance/records")
def maintenance_records():
    """清空前的盘点（只读，不改任何东西）。"""
    return _ok(_purge_inventory(_ctx()["store"]))


@bp.get("/maintenance/store-health")
def maintenance_store_health():
    """数据完整性视图（【S3-3】）：隔离备份 + 滚动快照 + 当前库概况。

    存在的意义：主库损坏时系统会把现场隔离成 ``.corrupt-*`` 并以空库继续运行。
    但**若用户完全不知情**，就等于数据"凭空消失"了 —— 且 exe 的 stdout 不可达
    （打包后 → devnull），原先只有 print 的一行提示用户根本看不到。本端点让
    界面能主动查询并展示，从而可恢复。
    """
    return _ok(_ctx()["store"].store_health())


@bp.get("/maintenance/audit")
def maintenance_audit():
    """最近的审计事件（【S3-4】）：谁、何时、做了什么破坏性操作、清了多少。

    支持跨重启查询（从 ``audit.log`` 补读）—— 审计的价值恰恰在事后。
    """
    try:
        limit = int(request.args.get("limit", 100))
    except (TypeError, ValueError):
        limit = 100
    return _ok({"events": audit.recent(limit)})


def _sanitize_structure(value: Any, sanitize) -> Any:
    """递归脱敏结构化数据里的每个字符串值（设置 / 备注里的路径）。

    不能只对 ``json.dumps`` 之后的文本跑 ``sanitize_path``：JSON 里 Windows 路径的
    反斜杠被转义成双反斜杠（``C:\\\\Users\\\\…``），主目录正则（按单反斜杠写）匹配不到
    ⇒ 设置里的用户名会随诊断包离开本机。先按结构逐字段脱敏再序列化，语义不变。
    """
    if isinstance(value, str):
        return sanitize(value)
    if isinstance(value, list):
        return [_sanitize_structure(v, sanitize) for v in value]
    if isinstance(value, dict):
        return {k: _sanitize_structure(v, sanitize) for k, v in value.items()}
    return value


@bp.get("/maintenance/diagnose")
def maintenance_diagnose():
    """导出**诊断包**（zip）：环境清单 + 日志尾部 + 崩溃转储 + 设置 + 最近任务事件。

    【2026-10-17 P0-2】为什么需要：现场报「追加失败」时，支持人员要的东西散在五处
    （日志目录、events 分片、store、环境信息、崩溃转储），而用户不会收集 ——
    常见结果是一张截图 + 一句"就是不行"。本端点把五样打成一个 zip，用户点一下即可发回。

    三条硬约束（都对应本项目踩过的坑）：
      · **全部文本脱敏**：日志走 ``sanitize_path``（写盘时已脱敏，此处再兜一次），
        事件 message 与路径字段也过一遍 —— 诊断包会离开这台机器；
      · **不造"看起来成功其实是空包"**：日志读不到就在 manifest 里写 ``logMissing``，
        崩溃目录为空就写 ``crashFiles: []``，绝不塞占位内容；
      · **只读**：不改 store、不触发备份、不动 WPS。
    """
    import io
    import json as _json
    import platform
    import sys as _sys
    import zipfile
    from datetime import datetime as _dt

    from monitor_tool.utils.log import run_log_path, sanitize_path

    ctx = _ctx()
    store = ctx["store"]
    now = _dt.now()
    stamp = now.strftime("%Y%m%d_%H%M%S")
    notes: dict[str, object] = {}
    buf = io.BytesIO()

    # —— ① 环境清单（不含用户名：路径一律脱敏）——
    try:
        from monitor_tool.utils.version import __version__ as _ver
    except Exception:
        _ver = "unknown"
    engine = ctx.get("engine")
    # 【2026-10-17 类型标注】本字典既有 str 值也有 counts/crashFiles 等结构值，
    # 不标注时 mypy 推成 `dict[str, object]`，下游 `manifest.get("counts", {}).get(...)`
    # 会报 3 条 union-attr。显式 dict[str, Any] 与它的实际用法一致（异构清单）。
    manifest: dict[str, Any] = {
        "exportedAt": now.isoformat(timespec="seconds"),
        "version": _ver,
        "engineMode": getattr(engine, "mode", None),
        "os": platform.platform(),
        "python": _sys.version.split()[0],
        "frozen": bool(getattr(_sys, "frozen", False)),
        "logPath": sanitize_path(run_log_path()),
        "counts": {},
    }
    try:
        tasks = store.tasks()
        manifest["counts"] = {
            "tasks": len(tasks),
            "datasets": len(store.datasets()) if hasattr(store, "datasets") else None,
        }
    except Exception as exc:            # 清单不完整也要能导出，但要如实写出为什么
        notes["countsError"] = "%s -> %s" % (type(exc).__name__, exc)

    # —— ② 日志尾部（最多 256 KB；读不到就明确标注，不造空文件）——
    def _sanitize_bytes(raw: bytes) -> bytes:
        """诊断包离开本机前**再过一遍**脱敏。

        不能只依赖 `_disk_log` 写入时的那次脱敏：日志文件可能是历史版本写的、
        也可能是用户/工具手工追加的，其内容未经脱敏。诊断包会发微信/邮件，
        这里必须自己兜住（本轮补测正是靠这条抓到的：原实现直接打包原始字节）。
        解码用 ``errors="replace"``：截断点可能落在多字节字符中间，不能因此丢整包。
        """
        try:
            return sanitize_path(raw.decode("utf-8", "replace")).encode("utf-8")
        except Exception:
            return raw

    log_tail = b""
    try:
        lp = run_log_path()
        if os.path.isfile(lp):
            size = os.path.getsize(lp)
            with open(lp, "rb") as fh:
                if size > 256 * 1024:
                    fh.seek(size - 256 * 1024)
                    log_tail = _sanitize_bytes(
                        "[... 已截断，仅含末尾 256 KB ...]\n".encode() + fh.read())
                else:
                    log_tail = _sanitize_bytes(fh.read())
            manifest["logBytes"] = size
        else:
            manifest["logMissing"] = True
    except Exception as exc:
        manifest["logError"] = "%s -> %s" % (type(exc).__name__, exc)

    # —— ③ 崩溃转储（faulthandler 落的那种；没有就空列表，不占位）——
    # 【W2-5】与启动扫描同一谓词（`crash.collect_crash_dumps` 单一事实源）：按 mtime 取
    # 最新真崩溃 ≤3 份、跳过「# 备注」占位；【§302 复跑】转储带绝对路径栈帧 ⇒ 打包前
    # 与日志一样过 _sanitize_bytes（否则 README 的「全脱敏」是谎话；判据见 test_diagnose）。
    try:
        crash_files, crash_err = collect_crash_dumps(os.path.dirname(run_log_path()))
    except Exception as exc:              # noqa: BLE001 —— 取路径失败也要如实回报
        crash_files, crash_err = [], "%s -> %s" % (type(exc).__name__, exc)
    if crash_err:
        notes["crashScanError"] = crash_err
    manifest["crashFiles"] = [n for n, _ in crash_files]

    # —— ④ 设置（原样导出；本工具的设置里没有密钥，路径类字段已脱敏）——
    try:
        settings = store.settings()
        settings_text = _json.dumps(_sanitize_structure(settings, sanitize_path),
                                    ensure_ascii=False, indent=2)
    except Exception as exc:
        settings_text = '{"error": "%s"}' % type(exc).__name__

    # —— ⑤ 最近任务与事件（事件 message 含路径，逐条脱敏）——
    try:
        recent = sorted(tasks, key=lambda t: t.get("createdAt") or "", reverse=True)[:10]
        payload = []
        for t in recent:
            item = {k: t.get(k) for k in
                    ("id", "title", "status", "progress", "engine", "simulated",
                     "createdAt", "startedAt", "finishedAt", "error")}
            try:
                evs = store.events(t["id"])[-30:]
            except Exception:
                evs = []
            item["recentEvents"] = [
                {k: (sanitize_path(v) if isinstance(v, str) else v)
                 for k, v in e.items() if k in ("seq", "level", "type", "message", "ts", "at")}
                for e in evs
            ]
            if item.get("error"):
                item["error"] = sanitize_path(str(item["error"]))
            payload.append(item)
        tasks_text = _json.dumps(payload, ensure_ascii=False, indent=2)
    except Exception as exc:
        tasks_text = '{"error": "%s -> %s"}' % (type(exc).__name__, sanitize_path(str(exc)))

    manifest["notes"] = _sanitize_structure(notes, sanitize_path)
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("manifest.json",
                    _json.dumps(manifest, ensure_ascii=False, indent=2))
        if log_tail:
            zf.writestr("run-log.tail.txt", log_tail)
        for name, data in crash_files:
            zf.writestr("crash/" + name, _sanitize_bytes(data))
        zf.writestr("settings.json", settings_text)
        zf.writestr("tasks-recent.json", tasks_text)
        zf.writestr("README.txt",
                    "诊断包 · 由「监测数据自动添加工具」导出\n"
                    "内容：环境清单 / 运行日志尾部 / 崩溃转储 / 设置 / 最近任务事件\n"
                    "所有路径已脱敏（主目录 → ~）。仅用于排障，不包含汇总表与原始数据文件。\n")
    buf.seek(0)
    audit.record("diagnose_export", actor=audit.actor_from_request(request),
                 detail={"crashFiles": len(crash_files),
                         "logBytes": len(log_tail),
                         "tasks": int(manifest.get("counts", {}).get("tasks") or 0)})
    resp = send_file(buf, mimetype="application/zip", as_attachment=True,
                     download_name="诊断包_%s.zip" % stamp)
    return resp


@bp.post("/maintenance/store/restore")
def maintenance_store_restore():
    """从隔离备份 / 滚动快照恢复主库。

    同样需要显式 ``{"confirm": true}`` —— 恢复会用备份**覆盖**当前主库。
    恢复前 store 自身会再留一份快照，因此这一步本身可回退。
    """
    body, bad = _json_body()
    if bad:
        return bad
    if body.get("confirm") is not True:
        return _err("恢复会用备份覆盖当前主库，需显式确认（confirm=true）")
    name = str(body.get("name") or "").strip()
    store = _ctx()["store"]
    res = store.restore_backup(name)
    if not res.get("ok"):
        return _err(str(res.get("error") or "恢复失败"), 400)
    # 与启动收敛同一实现：旧快照可能含 queued/running 任务，而进程内没有对应 runtime
    # （= 执行被中断）⇒ 不收敛会让它们永久占位（真机模式后续全部 409），重启后也会被改判。
    # ADR-3-lazy: `_converge_orphan_tasks` 定义在 app/__init__.py 且晚于 api 导入 ⇒ 模块级导入会成环。
    from .. import _converge_orphan_tasks
    converged = _converge_orphan_tasks(store)
    res["convergedTasks"] = converged
    audit.record("store_restore", actor=audit.actor_from_request(request),
                 detail={"restoredFrom": res.get("restoredFrom"),
                         "convergedTasks": converged})
    return _ok(res)


@bp.post("/maintenance/records/purge")
def maintenance_purge():
    """清空全部业务记录（任务 / 数据批次 / 交付记录 / 在监项目 + 上传件 + 报表产物）。

    **不可撤销**，故必须显式 `{"confirm": true}`；只传空 body 一律拒绝 ——
    防的是"误触/误调用"这类最不该发生的破坏。

    **刻意不碰**：`settings`（外观 / 减弱动效 / 校验规则）、exe 旁的 `backups/`（用户的安全网）、
    以及用户自己放在别处的汇总表。清的是**本工具产生的记录与产物**。
    """
    body, bad = _json_body()
    if bad:
        return bad
    if body.get("confirm") is not True:
        return _err("清空不可撤销，需显式确认（confirm=true）")
    ctx = _ctx()
    store = ctx["store"]
    before = _purge_inventory(store)

    counts = store.purge_records()
    removed_files = {"uploads": 0, "artifacts": 0}
    for key, d in (("uploads", config.UPLOAD_DIR), ("artifacts", config.REPORTS_DIR)):
        try:
            for p in d.iterdir():
                if p.is_file():
                    try:
                        p.unlink()
                        removed_files[key] += 1
                    except OSError:
                        pass
        except OSError:
            pass

    # 【S3-4】审计留痕：不可逆动作必须能事后回答"谁、何时、清了多少"
    audit.record("purge_records",
                 actor=audit.actor_from_request(request),
                 detail={"counts": counts, "filesRemoved": removed_files})

    return _ok({
        "purged": counts,
        "filesRemoved": removed_files,
        "before": before,
        "message": (f"已清空：报表任务 {counts.get('tasks', 0)} 条、数据批次 {counts.get('datasets', 0)} 条、"
                    f"交付记录 {counts.get('reports', 0)} 条、在监项目 {counts.get('projects', 0)} 个；"
                    f"删除上传件 {removed_files['uploads']} 个、报表产物 {removed_files['artifacts']} 个。"
                    "外观与校验规则等设置、以及 exe 旁的 backups/ 与你的汇总表均未改动。"),
    })


@bp.post("/maintenance/uploads/prune")
def maintenance_uploads_prune():
    """清理已处理批次的上传件（客户评审 P2-8）：只删**文件本体**，台账记录保留。

    上传件此前没有保留策略（备份有轮转，上传件没有）——长期使用磁盘只会涨。
    口径：状态为 validated/failed 且创建时间超过 N 天的批次，其上传件视为
    "已处理完毕的原料"，可清理；pending 批次随时可能还要用，不动。
    """
    body, bad = _json_body()
    if bad:
        return bad
    # 非法 days 一律 400（2026-10-07 审查低#3 收口）：此前静默回落 30，与同文件
    # 其它 PATCH 路径「非法值回 400」的口径不一 —— 用户输错天数会被当成"清理 30 天"。
    # 注意 0 是合法 int 却非法天数：不能写 `int(x or 30)`（0 会被 or 吃掉）。
    try:
        days = 30 if body.get("days") is None else int(body["days"])
    except (TypeError, ValueError):
        return _err("days 必须是整数（单位：天）", 400)
    if days < 1 or days > 3650:
        return _err("days 必须在 1~3650 之间", 400)
    from datetime import datetime as _dt
    from datetime import timedelta as _td
    # 与 store.now_iso 同语义：本机工具按本地时间口径（DTZ005 刻意豁免）
    cutoff = (_dt.now() - _td(days=days)).isoformat(timespec="seconds")
    store = _ctx()["store"]
    removed, freed, checked = 0, 0, 0
    # 【§313】攒齐所有 storedPath 清空动作，末尾一次批量落盘。原先逐条
    # update_dataset 会让每条都触发一次全库序列化 + os.replace（N 条 = N 次写盘），
    # 与同文件 delete_datasets「只落盘一次」的既有口径不一致（同类一处修一处漏）。
    # 文件删除本身仍逐条做：它要按 UPLOAD_DIR 边界独立判、独立吞 OSError。
    patches: dict[str, dict[str, str]] = {}
    for ds in store.datasets():
        if ds.get("status") not in ("validated", "failed"):
            continue
        if (ds.get("createdAt") or "") >= cutoff:
            continue
        checked += 1
        p = Path(str(ds.get("storedPath") or ""))
        if str(ds.get("storedPath") or "") and p.is_file() and _inside_upload_dir(p):
            try:
                size = p.stat().st_size
                p.unlink()
                removed += 1
                freed += size
                patches[ds["id"]] = {"storedPath": ""}
            except OSError:
                pass
    if patches:
        store.update_datasets_bulk(patches)
    if removed:
        audit.record("uploads_prune", actor=audit.actor_from_request(request),
                     detail={"removed": removed, "freedMb": round(freed / 1024 / 1024, 2),
                             "checked": checked, "days": days})
    return _ok({"removed": removed, "freedMb": round(freed / 1024 / 1024, 2),
                "checked": checked, "days": days})
