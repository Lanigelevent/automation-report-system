"""测点参数域：按工作表分页列出每个测点，并读写逐测点参数配置。

分工（**只有一份实现**，别在别处再写一遍扫描逻辑）：

* 扫描口径 → :mod:`monitor_tool.core.point_scan`（命令行工具也调它）；
* CSV 语义 / 校验 → :mod:`monitor_tool.core.point_params`；
* 本模块只做 HTTP 适配 + 落盘原子化。

⚠ **前端不传行号**：读和写都由后端现场扫模板取行号。理由是行号是"模板当前状态"的
产物，前端一旦缓存就会在用户插行/删行后把参数套到**别的测点**上（数据看着正常、
其实是错的）。前端只传 ``(表, 块, 点号)`` + 四个参数值，行号由后端当场算。
"""
from __future__ import annotations

import io
import math
import os
from typing import Any

from monitor_tool.core import point_effect, point_params, point_scan

from .. import tplconfig
from .blueprint import bp
from .common import _err, _json_body, _mask_paths, _ok, _tpl_or_404

#: 参数列的 JSON 名 ↔ ``PointSpec`` 字段
_FIELDS = (("noiseMin", "noise_min"), ("noiseMax", "noise_max"),
           ("alarm", "alarm"), ("step", "step"))


def _scan(tpl: Any) -> tuple[Any, str]:
    """打开模板并扫描；返回 ``(sheets, path)``。打不开就抛，由调用方转 400。"""
    path = tplconfig.template_path_of(tpl)
    return point_scan.scan_cached(path), path


def _group_payload(sp: Any, spec_by_point: dict[tuple[int, str], Any]) -> list[dict]:
    """把一张表的测点组转成前端可直接渲染的行。"""
    out = []
    for g in sp.groups:
        spec = spec_by_point.get((g.key.block, g.key.point_id))
        item: dict[str, Any] = {
            "pointId": g.key.point_id,
            "block": g.key.block,
            "rows": list(g.rows),
            "subKeys": list(g.sub_keys),
            "label": g.label(),
            "merged": g.merged,
            "rowCount": len(g.rows),
            "initValue": g.init_value,
        }
        for js_key, py_key in _FIELDS:
            v = None if spec is None else getattr(spec, py_key, None)
            item[js_key] = v
        out.append(item)
    return out


@bp.get("/templates/<template_id>/points")
def template_points(template_id: str):
    """按工作表分页的测点清单 + 每点当前配置（未配置的字段为 ``null``）。

    响应里的 ``config.problems`` 是**已配置但与当前模板对不上**的条目：典型场景是用户
    先给 A 模板配了逐点参数，后来又打开 B 模板。这时**不能静默套用**——界面据此在顶部
    显示红条并提示"清空重配"，否则用户会以为 B 模板已经在管限差。
    """
    tpl, bad = _tpl_or_404(template_id)
    if bad:
        return bad
    try:
        scanned, path = _scan(tpl)
    except Exception as exc:                  # noqa: BLE001 - 打不开模板属用户可见错误
        return _err("模板无法打开：%s" % (_mask_paths(str(exc)),), 400)

    overrides = point_effect.active()
    spec_by_sheet: dict[str, dict[tuple[int, str], Any]] = {}
    for sp in scanned:
        by_point: dict[tuple[int, str], Any] = {}
        for r in sp.point_rows:
            spec = overrides.by_row.get((sp.name, r.key.row))
            if spec is not None and not spec.is_empty():
                by_point[(r.key.block, r.key.point_id)] = spec
        spec_by_sheet[sp.name] = by_point

    inventory = [r for sp in scanned for r in sp.point_rows]
    problems = point_effect.problems_against(overrides, inventory)

    sheets = [{
        "name": sp.name,
        "family": sp.family,
        "merge": sp.merge,
        "subKeyHeader": sp.sub_key_header,
        "unit": sp.unit,
        "pointCount": len(sp.groups),
        "rowCount": len(sp.point_rows),
        "sheetParams": sp.sheet_params,
        "points": _group_payload(sp, spec_by_sheet.get(sp.name, {})),
    } for sp in scanned]

    return _ok({
        "templatePath": path,
        "sheets": sheets,
        "summary": {
            "sheetCount": len(sheets),
            "pointCount": sum(len(s["points"]) for s in sheets),
            "rowCount": sum(s["rowCount"] for s in sheets),
            "configured": sum(1 for s in sheets for p in s["points"]
                              if any(p[k] is not None for k, _ in _FIELDS)),
        },
        "config": {
            "path": point_effect.default_path(),
            "exists": os.path.isfile(point_effect.default_path()),
            "count": len(overrides.by_row),
            "problems": problems,
        },
    })


@bp.get("/templates/<template_id>/points/config")
def template_points_config(template_id: str):
    """当前逐测点参数 CSV 原文（界面的"导出/下载"用；不存在 ⇒ 空串）。"""
    _tpl, bad = _tpl_or_404(template_id)
    if bad:
        return bad
    path = point_effect.default_path()
    text = ""
    if os.path.isfile(path):
        text = io.open(path, encoding="utf-8-sig").read()
    return _ok({"path": path, "exists": os.path.isfile(path), "csv": text})


@bp.put("/templates/<template_id>/points")
def template_points_save(template_id: str):
    """保存逐测点参数。**行号由后端现场扫描决定**，前端只给（表, 块, 点号）+ 四个值。

    body: ``{"items": [{"sheet","block","pointId","noiseMin","noiseMax","alarm","step"}]}``

    全空的行 = 不覆盖（不写进 CSV）。**任何非法值整批拒绝**（不写半个文件）：
    限差配错却只生效一半，比完全不生效更难查。
    """
    tpl, bad = _tpl_or_404(template_id)
    if bad:
        return bad
    body, bad_body = _json_body()
    if bad_body:
        return bad_body
    items = body.get("items")
    if not isinstance(items, list):
        return _err("请求缺少 items 数组", 400)
    try:
        scanned, _path = _scan(tpl)
    except Exception as exc:                  # noqa: BLE001
        return _err("模板无法打开：%s" % (_mask_paths(str(exc)),), 400)

    index: dict[tuple[str, int, str], Any] = {}
    for sp in scanned:
        for g in sp.groups:
            index[(sp.name, g.key.block, g.key.point_id)] = g

    inventory = [r for sp in scanned for r in sp.point_rows]
    key_of = {(r.key.sheet, r.key.row): r.key for r in inventory}

    # ① **先承载现有配置**：保存是「全量重写 CSV」，若只放提交项，用户没碰过的点会被清掉
    #    （界面只提交改动过的点，这一点必须由后端兜住，否则"改一个点顺手删掉另外三个"）。
    specs: dict[Any, Any] = {}
    for (sheet, row), spec in point_effect.active().by_row.items():
        key = key_of.get((sheet, row))
        if key is not None:
            specs[key] = spec

    bad_items: list[str] = []
    for i, raw in enumerate(items, start=1):
        if not isinstance(raw, dict):
            bad_items.append("第 %d 项不是对象" % i)
            continue
        sheet = str(raw.get("sheet") or "").strip()
        pid = str(raw.get("pointId") or "").strip()
        try:
            block = int(raw.get("block") or 0)
        except (TypeError, ValueError):
            bad_items.append("第 %d 项的块号不是整数" % i)
            continue
        group = index.get((sheet, block, pid))
        if group is None:
            bad_items.append("%s 的测点「%s」在当前模板里不存在（模板可能已被改动）"
                             % (sheet or "?", pid or "?"))
            continue
        vals: dict[str, float | None] = {}
        for js_key, py_key in _FIELDS:
            v = raw.get(js_key)
            if v is None or v == "":
                vals[py_key] = None
                continue
            try:
                f = float(v)
            except (TypeError, ValueError):
                bad_items.append("%s/%s 的 %s 不是数字（%r）" % (sheet, pid, js_key, v))
                break
            # 🔴 JSON 可带 NaN/Infinity/1e999（Python json 默认接受），float() 不抛异常
            # ⇒ 入口就拒（§385）：报警线=nan 会让位移>nan 恒 False ⇒ 超限静默漏检。
            # 与 core 的 isfinite 纵深：这里报字段名，那里兜所有调用方。
            if not math.isfinite(f):
                bad_items.append("%s/%s 的 %s 必须是有限数（%r）" % (sheet, pid, js_key, v))
                break
            vals[py_key] = f
        else:
            spec = point_params.PointSpec(**vals)
            # 用**模板真实键**（含副键）：`to_csv` 按 `row.key` 取 spec，键里副键对不上
            # 就会"配了却导出为空"（2026-11-10 实测：报警线列全空）。
            keys = [key_of[(sheet, row)] for row in group.rows
                    if (sheet, row) in key_of]
            if spec.is_empty():
                # 全空 = **撤销该点的覆盖**（界面上清空输入框就是"恢复用表级参数"）
                for k in keys:
                    specs.pop(k, None)
                continue
            try:
                point_params.validate_spec(spec, "%s/%s" % (sheet, pid))
            except point_params.PointParamsError as exc:
                bad_items.append(str(exc))
                continue
            for k in keys:
                specs[k] = spec
    if bad_items:
        return _err("逐测点参数不合法，未写入任何内容：\n" + "\n".join(bad_items[:20]), 400)

    # 序列化：按表分块（``to_csv`` 的单位列是单表口径）
    chunks = []
    for sp in scanned:
        rows = [r for r in sp.point_rows if (sp.name, r.key.row) in
                {(s.sheet, s.row) for s in specs}]
        if not rows:
            continue
        chunks.append(point_params.to_csv(rows, specs=specs, unit=sp.unit))
    text = "".join(chunks)
    if not text:
        text = ",".join(point_params.CSV_HEADER) + "\n"

    path = point_effect.default_path()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with io.open(tmp, "w", encoding="utf-8-sig", newline="") as fh:
            fh.write(text)
        os.replace(tmp, path)                  # 原子替换：不留半个文件
    except OSError as exc:
        return _err("写入逐测点参数失败：%s" % (_mask_paths(str(exc)),), 500)
    point_effect.reset_cache()                 # 下一次运行按新配置生效
    return _ok({"path": path, "rows": len(specs),
                "points": len({(k.sheet, k.point_id) for k in specs})})
