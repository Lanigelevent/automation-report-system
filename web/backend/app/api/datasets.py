"""数据批次域：列表/详情/删除/建库/上传/校验/重解析/示例数据。"""
from __future__ import annotations

import math
import os
import secrets
from pathlib import Path

from flask import request

from .. import config, validator
from ..semantic_fields import HINT_UNMAPPED, SEMANTIC_FIELDS
from .blueprint import bp
from .common import (
    _ctx,
    _err,
    _inside_upload_dir,
    _json_body,
    _mask_paths,
    _ok,
    _paged,
    _threshold_mm,
)


class _SkipFile(Exception):
    """上传循环内部：跳过当前文件（已由调用方负责删掉落盘文件）。

    存在的唯一理由是让「解析失败」与「落库失败」共用**同一段清理逻辑**：
    两者都是"文件已在盘上、但不会出现在任何批次记录里"的孤儿，必须 unlink。
    修复前只有解析失败那条路补了 unlink（2026-10-04 R1），落库失败那条没有
    （S11）——用异常把两条路汇到一处，从结构上堵死"下次再加一种失败又忘了删"。
    """


# --------------------------------------------------------------------------- #
# 数值字段校验（R4-2）
# --------------------------------------------------------------------------- #
def _num_field(body: dict, key: str, *, as_int: bool):
    """取一个数值字段。返回 ``(值, 错误响应)``；非法时 ``(None, 400 响应)``。

    为什么必须校验（实测缺陷，非推演）：
      · ``points="abc"``   → ``int()`` 抛 ValueError ⇒ **500**（用户只看到"服务端错误"，
        拿不到任何"哪个字段错了"的提示）；
      · ``points=1e999``   → ``int()`` 抛 **OverflowError**（不是 ValueError！）⇒ 同样 500；
      · ``sizeMb="1e999"`` → ``float()`` 得 ``inf`` ⇒ 落盘成 ``{"sizeMb": Infinity}`` ——
        这是**非 RFC JSON** ⇒ 浏览器的 ``JSON.parse`` 直接抛 ⇒
        **整个数据批次列表页挂掉**（不只是那一条记录），且磁盘上的 store
        对任何非 Python 读取器都不是合法 JSON（下次启动即解析失败）。
    ⇒ 非数字与非有限值一律 **400**（给可执行提示），**不入库**。
    """
    raw = body.get(key)
    if raw is None or raw == "":
        return (0 if as_int else 0.0), None
    try:
        v = int(raw) if as_int else float(raw)
    except (TypeError, ValueError, OverflowError):
        return None, _err("%s 必须是%s（收到 %r）" % (key, "整数" if as_int else "数字", raw))
    if not as_int and not math.isfinite(v):
        return None, _err("%s 必须是有限数值（收到 %r）" % (key, raw))
    return v, None


# --------------------------------------------------------------------------- #
# 数据批次（对用户统一叫「数据批次」；"数据集"只是内部存储的历史叫法）
# --------------------------------------------------------------------------- #
@bp.get("/datasets")
def datasets():
    store = _ctx()["store"]
    items = store.datasets(
        project_id=request.args.get("projectId"),
        status=request.args.get("status"),
    )
    return _paged(items)


@bp.get("/datasets/<dataset_id>")
def dataset_detail(dataset_id: str):
    ds = _ctx()["store"].dataset(dataset_id)
    if not ds:
        return _err(f"数据批次不存在：{dataset_id}", 404)
    return _ok(ds)


@bp.delete("/datasets/<dataset_id>")
def delete_dataset(dataset_id: str):
    """删除单个数据批次（记录 + 其上传件）。**不可恢复**。

    与「清空全部记录」互补：传错的、修不好的批次不该永远挂在列表里。
    上传件只删**落在本服务上传目录内**的文件（storedPath 必须位于 UPLOAD_DIR 之下
    才动手——防历史记录里的异常路径误删用户其它文件）；任务与交付台账是历史事实，
    不随批次删除（任务详情页会把找不到的批次如实显示为「已不可用」）。
    """
    store = _ctx()["store"]
    ds = store.dataset(dataset_id)
    if not ds:
        return _err(f"数据批次不存在：{dataset_id}", 404)
    store.delete_dataset(dataset_id)
    removed_file = False
    sp = str(ds.get("storedPath") or "")
    try:
        p = Path(sp)
        if sp and p.is_file() and _inside_upload_dir(p):
            p.unlink()
            removed_file = True
    except OSError:
        pass
    return _ok({"deleted": dataset_id, "fileRemoved": removed_file})


@bp.post("/datasets")
def create_dataset():
    """登记一条批次记录（**内部/联调种子端点**，界面不上传走这里）。

    与 ``POST /datasets/upload`` 的事实来源不同：本端点**不落任何文件**，
    points/overLimit 等统计由调用方自报 —— 仅供 tools/_verify_web_rounds 等
    联调脚本种数据用。真实数据一律走 upload（统计来自文件解析本身）。
    """
    body, bad = _json_body()
    if bad:
        return bad
    name = (body.get("name") or "").strip()
    if not name:
        return _err("name 必填")
    store = _ctx()["store"]
    if body.get("projectId") and not store.project(body["projectId"]):
        return _err("projectId 不存在：{}".format(body["projectId"]), 404)
    # 【R0-2 修复 2026-10-19】数值字段逐个校验（见 _num_field 的 docstring）。
    size_mb, err = _num_field(body, "sizeMb", as_int=False)
    if err is not None:
        return err
    points, err = _num_field(body, "points", as_int=True)
    if err is not None:
        return err
    missing_cols, err = _num_field(body, "missingColumns", as_int=True)
    if err is not None:
        return err
    unmatched_pts, err = _num_field(body, "unmatchedPoints", as_int=True)
    if err is not None:
        return err
    over_limit, err = _num_field(body, "overLimit", as_int=True)
    if err is not None:
        return err
    ds = store.create_dataset(
        name=name,
        projectId=body.get("projectId") or store.settings().get("activeProjectId"),
        sizeMb=size_mb,
        points=points,
        period=body.get("period") or "",
        missingColumns=missing_cols,
        unmatchedPoints=unmatched_pts,
        overLimit=over_limit,
    )
    return _ok(ds), 201


def _upload_project_id(ctx) -> str | None:
    """上传落哪个工程：表单 projectId 优先，其次设置里的 activeProjectId；都不存在则 None。"""
    project_id = request.form.get("projectId") or ctx["store"].settings().get("activeProjectId")
    if not ctx["store"].project(project_id or ""):
        return None
    return project_id


_WIN_RESERVED_NAMES = ({"CON", "PRN", "AUX", "NUL"}
                       | {"COM%d" % i for i in range(1, 10)}
                       | {"LPT%d" % i for i in range(1, 10)})


def _upload_intake(f) -> tuple[str, str | None, dict | None]:
    """扩展名 / 文件名清洗 / 大小前置检查。返回 ``(原始文件名, 落盘名, skip 记录)``。

    ``落盘名为 None`` 且 skip 也为 None ⇒ 该文件**静默跳过**（原文件名缺失的旧行为）。

    大小检查刻意**独立于落盘**（审查低#4 收口）：先 seek 到尾读大小，超限即拒 ——
    不再把 200MB 先写盘再 unlink；且它放在占位之前，超限文件不该占用过任何文件名名额。
    """
    import re

    raw = f.filename or ""
    if not raw:
        return "", None, None
    ext = os.path.splitext(raw)[1].lower()
    if ext in config.REJECTED_EXT_HINTS:
        # 【R4-3 修复 2026-10-19】明确拒收但**给可执行指引**（另存为 .xlsx），
        # 而不是让用户撞上 openpyxl 的库错误原文。
        return raw, None, {"name": raw, "reason": config.REJECTED_EXT_HINTS[ext]}
    if ext not in config.ALLOWED_EXT:
        return raw, None, {"name": raw, "reason": "不支持的扩展名 %s" % (ext or "（无）")}
    safe = re.sub(r"[^\w\u4e00-\u9fff.\-]+", "_", os.path.basename(raw))
    # SEC-12：Windows 保留设备名（CON/NUL/COM1…）不能作普通文件名（落盘/删除会异常）
    if os.path.splitext(safe)[0].upper() in _WIN_RESERVED_NAMES:
        return raw, None, {"name": raw,
                           "reason": "文件名使用了 Windows 保留设备名（%s），请改名后重传"
                                     % os.path.splitext(safe)[0].upper()}
    f.seek(0, 2)
    upfront_mb = f.tell() / 1024 / 1024
    f.seek(0)
    if upfront_mb > config.MAX_UPLOAD_MB:
        return raw, None, {"name": raw,
                           "reason": f"超过 {config.MAX_UPLOAD_MB:g} MB 上限"}
    return raw, safe, None


def _reserve_upload_dest(safe: str) -> tuple[Path | None, str | None]:
    """为落盘抢一个**独占**文件名（S10）：``O_CREAT|O_EXCL`` 原子占位。

    原实现是 `while dest.exists(): dest = f"{stem}_{n}{ext}"` —— 纯 check-then-act：
    两个并发请求可同时"看到空位"并写同一个名字，于是先传者被覆盖、且两条批次登记
    **同一个 storedPath**（删掉一个批次，另一个的源文件也跟着没了）。
    现在占位成功即"这个名字归我"，并发者必然占失败并另择名（加随机后缀）。
    """
    stem, ext = os.path.splitext(safe)
    for attempt in range(10):
        cand = (config.UPLOAD_DIR / safe if attempt == 0
                else config.UPLOAD_DIR / f"{stem}_{secrets.token_hex(3)}{ext}")
        try:
            os.close(os.open(str(cand), os.O_CREAT | os.O_EXCL | os.O_WRONLY))
        except FileExistsError:
            continue
        except OSError as exc:
            return None, f"落盘失败：{_mask_paths(str(exc))}"
        return cand, None
    return None, "同名文件过多，请稍后重试"


def _persist_uploaded(ctx, f, dest: Path, project_id: str | None,
                      safe: str) -> tuple[dict, dict]:
    """落盘 → 解析 → 落库。返回 ``(批次记录, 解析事实)``。

    解析失败抛 ``_SkipFile``（调用方负责 unlink 刚落盘的文件）——它不在任何批次记录里，
    维护清理（uploads/prune 只认有 storedPath 的批次）与批次删除都碰不到它，
    留下即是永久孤儿（含可能的敏感监测数据）。
    """
    from .. import parser

    f.save(str(dest))            # 覆盖掉空占位（名字已归本请求独占）
    # 3 位小数：<10KB 的真实文件 sizeMb 才不为 0（此前 2 位小数把小文件取整成 0，
    # 界面只能显示「—」，用户看不到文件大小——2026-09-25 用户视角审查）
    size_mb = round(dest.stat().st_size / 1024 / 1024, 3)
    try:
        # 列名学习闭环：客户人工指认过的现场列名（settings.columnSynonyms）
        # 在后续上传中作为一等 token 自动识别，无需再次手动映射
        learned = ctx["store"].settings().get("columnSynonyms") or {}
        extra_tokens = {k: tuple(v) for k, v in learned.items() if v}
        extra_synonyms = {k: list(v) for k, v in learned.items() if v}
        facts = parser.parse_uploaded(dest, threshold_mm=_threshold_mm(ctx["store"]),
                                      extra_tokens=extra_tokens or None,
                                      extra_synonyms=extra_synonyms or None)
    except Exception as exc:
        raise _SkipFile(f"解析失败：{_mask_paths(str(exc))}") from exc
    ds = ctx["store"].create_dataset(
        name=safe, projectId=project_id, sizeMb=size_mb,
        points=int(facts["records"]), period=request.form.get("period") or "",
        missingColumns=int(facts["missingColumns"]),
        overLimit=int(facts["overLimit"]),
        storedPath=str(dest),
        parseNotes=facts["notes"],
        # 台账比对的原材料与列映射界面所需的表头清单（存储层有上限保护）
        pointIds=[str(x) for x in (facts.get("pointIds") or [])[:2000]],
        headers=[str(x) for x in (facts.get("headers") or [])[:64]],
        suggestedMap=dict(facts.get("suggestedMap") or {}),
    )
    return ds, facts


@bp.post("/datasets/upload")
def upload_dataset():
    """真实接收 multipart 文件 → openpyxl 解析 → 落库。

    解析出的 points / missingColumns / overLimit **全部来自文件本身**，
    因此后续 validate 的结论是有据可查的（见 tests 中的 CSV/Excel 往返用例）。

    【2026-10-17 M1 拆分】原为 cc44 / 120 行的单块（全仓后端复杂度最高）。
    按「单文件从进来到落库」的四段拆出 ``_upload_intake``（扩展名/清洗/大小）、
    ``_reserve_upload_dest``（原子占位）、``_persist_uploaded``（落盘/解析/落库）
    与 ``_upload_project_id``，本函数只留「循环 + 错误归集 + 响应」。
    **行为零变更**：错误文案逐字未动、每个文件仍只产生一条 skip 记录、
    两条 unlink 路径（解析失败 / 落库失败）语义不变。守护用例见
    ``test_upload_orphan_and_race.py``（8 条，含 S10 竞态与 S11 孤儿）与
    ``test_api_contract.py`` 的 9 条上传用例。
    """
    ctx = _ctx()
    project_id = _upload_project_id(ctx)

    uploaded = request.files.getlist("file")
    if not uploaded:
        return _err("未收到文件（字段名应为 file）")

    saved, parsed_files, skipped = [], [], []
    for f in uploaded:
        raw, safe, skip = _upload_intake(f)
        if skip is not None:
            skipped.append(skip)
            continue
        if safe is None:
            continue                      # 文件名缺失：静默跳过（既有行为）
        dest, reason = _reserve_upload_dest(safe)
        if dest is None:
            skipped.append({"name": raw, "reason": reason or "落盘失败"})
            continue
        try:
            ds, facts = _persist_uploaded(ctx, f, dest, project_id, safe)
        except _SkipFile as skip_file:
            dest.unlink(missing_ok=True)
            skipped.append({"name": raw, "reason": str(skip_file)})
            continue
        except Exception as exc:
            # 落盘/落库这一段的任何失败都不得留下无人认领的文件（S11）
            dest.unlink(missing_ok=True)
            skipped.append({"name": raw, "reason": f"保存失败：{_mask_paths(str(exc))}"})
            continue
        parsed_files.append({**ds, "parse": facts})
        saved.append(ds["id"])

    if not parsed_files and skipped:
        return _err(
            f"全部文件均被拒绝（{len(skipped)} 个）："
            + "；".join("{}（{}）".format(s["name"], s["reason"]) for s in skipped[:10])
            + ("…其余略" if len(skipped) > 10 else ""), 400)
    return _ok({"items": parsed_files, "savedIds": saved, "skipped": skipped}), 201


@bp.post("/datasets/<dataset_id>/validate")
def validate_dataset(dataset_id: str):
    ctx = _ctx()
    store = ctx["store"]
    ds = store.dataset(dataset_id)
    if not ds:
        return _err(f"数据批次不存在：{dataset_id}", 404)

    settings = store.settings()
    rules = settings.get("validationRules") or {}
    body, bad = _json_body()
    if bad:
        return bad
    template_id = body.get("templateId") or ""
    # 明确报错而不是静默跳过模板结构检查：用户以为"选了模板"，
    # 实际这条检查根本没跑 —— 校验结论会比用户认知少一项（2026-09-25 测试）
    template_path = None
    if template_id:
        template_path = (config.resolve_template(template_id) or {}).get("path")
        if not template_path:
            return _err(f"templateId 不存在（模板可能已被移动或删除）：{template_id}", 404)

    result = validator.validate(ds, project=store.project(ds["projectId"]),
                                template_path=template_path, rules=rules,
                                ledger=settings.get("pointLedger") or [])
    # 白名单真实比对后，把未登记数写回批次（列表页与台账口径一致）
    wl = next((c for c in result["checks"] if c["key"] == "pointWhitelist"), None)
    store.update_dataset(dataset_id, {"status": result["status"],
                                      "lastValidatedAt": result["checkedAt"],
                                      "unmatchedPoints": int((wl or {}).get("unmatchedCount") or 0)})
    return _ok(result)


# --------------------------------------------------------------------------- #
# 列映射（客户评审 P1-5）· 示例数据（P0-1）
# --------------------------------------------------------------------------- #
@bp.post("/datasets/<dataset_id>/remap")
def remap_dataset(dataset_id: str):
    """列映射：把实际表头**精确指认**为必填列后重新解析。

    现场仪器导出的列名五花八门（"累计沉降量" vs "本次累计值"），token 自动识别
    覆盖不到时，此前只能回改源文件。解析期已保存表头清单——界面把三列指认给
    语义列，后端按映射重跑解析，统计依然全部来自文件本身。
    """
    ctx = _ctx()
    store = ctx["store"]
    ds = store.dataset(dataset_id)
    if not ds:
        return _err(f"数据批次不存在：{dataset_id}", 404)
    sp = str(ds.get("storedPath") or "")
    if not sp or not Path(sp).is_file():
        return _err("源上传件已不存在，无法重新解析（可删除本批次后重新上传）", 404)
    body, bad = _json_body()
    if bad:
        return bad
    column_map = {k: str(body.get(k) or "").strip() for k in SEMANTIC_FIELDS}
    column_map = {k: v for k, v in column_map.items() if v}
    if not column_map:
        return _err(HINT_UNMAPPED)
    from .. import parser
    try:
        facts = parser.parse_uploaded(Path(sp), column_map=column_map,
                                      threshold_mm=_threshold_mm(store))
    except Exception as exc:
        return _err(f"重新解析失败：{_mask_paths(str(exc))}", 400)
    store.update_dataset(dataset_id, {
        "points": int(facts["records"]),
        "missingColumns": int(facts["missingColumns"]),
        "overLimit": int(facts["overLimit"]),
        "pointIds": [str(x) for x in (facts.get("pointIds") or [])[:2000]],
        "headers": [str(x) for x in (facts.get("headers") or [])[:64]],
        "columnMap": column_map,
        "suggestedMap": dict(facts.get("suggestedMap") or {}),
        "status": "pending",          # 重新解析后待重新校验
        "parseNotes": facts["notes"],
    })
    # 列名学习闭环：凡内置 **token** 未自动识别的确认映射，一律记住——
    # 下次上传同格式文件时自动识别（同义词只影响"建议"，确认过的映射应升级为
    # 自动识别，这才是学习闭环的意义；客户评审 P1-5 完整闭环）
    learned = []
    syn = dict(store.settings().get("columnSynonyms") or {})
    syn_changed = False
    for key, header in column_map.items():
        covered = any(t.lower() in header.lower() for t in parser.HEADER_TOKENS.get(key, ()))
        if covered:
            continue
        learned.append((key, header))
        names = list(syn.get(key) or [])
        if header not in names:
            names.append(header)
            syn[key] = names
            syn_changed = True
    if syn_changed:
        store.patch_settings({"columnSynonyms": syn})
    return _ok({"dataset": store.dataset(dataset_id), "parse": facts,
                "learned": [{"key": k, "header": h} for k, h in learned]})


@bp.post("/datasets/sample")
def create_sample_dataset():
    """生成一份示例监测数据并入库（客户评审 P0-1：没有数据也能分钟级跑通全流程）。

    数据为**合成示例**（模拟现场格式：日期/测点编号/本次累计值，含 2 条超限），
    非真实监测数据 —— 供沙箱演练、界面走查与培训使用。
    """
    import datetime as _dt
    import io

    import openpyxl
    ctx = _ctx()
    wb = openpyxl.Workbook()
    ws = wb.active
    if ws is None:  # 理论不可达：新建工作簿必有活动表（openpyxl 类型侧允许 None）
        ws = wb.create_sheet()
    ws.title = "垂直位移"
    ws.append(["日期", "测点编号", "本次累计值"])
    d0 = _dt.date.today()
    rows = [("CX-01", 1.2), ("CX-02", 3.4), ("CX-03", 31.5), ("CX-01", 2.1),
            ("CX-02", 0.8), ("CX-03", 1.9), ("CX-01", 33.0), ("CX-02", 1.5)]
    for i, (pid, v) in enumerate(rows):
        ws.append([(d0 - _dt.timedelta(days=len(rows) - i)).isoformat(), pid, v])
    buf = io.BytesIO()
    wb.save(buf)
    wb.close()

    safe = "示例监测数据.xlsx"
    dest = config.UPLOAD_DIR / safe
    stem, ext = os.path.splitext(safe)
    if dest.exists():
        dest = config.UPLOAD_DIR / f"{stem}_{secrets.token_hex(3)}{ext}"
    dest.write_bytes(buf.getvalue())
    from .. import parser
    facts = parser.parse_uploaded(dest, threshold_mm=_threshold_mm(ctx["store"]))
    ds = ctx["store"].create_dataset(
        name=dest.name, projectId=ctx["store"].settings().get("activeProjectId") or None,
        sizeMb=round(dest.stat().st_size / 1024 / 1024, 3),
        points=int(facts["records"]), missingColumns=int(facts["missingColumns"]),
        overLimit=int(facts["overLimit"]), storedPath=str(dest),
        parseNotes=facts["notes"],
        pointIds=[str(x) for x in (facts.get("pointIds") or [])[:2000]],
        headers=[str(x) for x in (facts.get("headers") or [])[:64]],
        suggestedMap=dict(facts.get("suggestedMap") or {}),
    )
    return _ok({**ds, "parse": facts}), 201

