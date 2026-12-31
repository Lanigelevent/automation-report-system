# -*- coding: utf-8 -*-
"""Store 演示数据与一次性演示数据清理（从 ``app/store.py`` 抽出）。"""
from __future__ import annotations

from typing import Any

from .store_schema import SCHEMA_VERSION, _empty, now_iso


def demo_seed() -> dict[str, Any]:
    """**演示数据**（界面走查 / 截图 / 培训用）—— 仅 ``--demo`` 时种入。

    真实交付运行绝不加载这些内容：它们与真数据结构完全一致，
    一旦混进生产界面就无法与被真实数据区分。
    """
    data = _empty()
    data["settings"]["activeProjectId"] = "p-mtr6"
    return {
        **data,
        "projects": [
            {"id": "p-mtr6", "name": "南京地铁 6 号线", "kind": "基坑变形监测",
             "points": 14, "status": "monitoring", "updatedAt": "2026-09-17T09:24:00"},
            {"id": "p-pipe", "name": "江北新区综合管廊", "kind": "管廊收敛监测",
             "points": 26, "status": "monitoring", "updatedAt": "2026-09-17T08:50:00"},
            {"id": "p-hexi", "name": "河西中心基坑", "kind": "基坑测斜监测",
             "points": 9, "status": "warning", "updatedAt": "2026-09-16T19:05:00"},
            {"id": "p-bridge", "name": "秦淮河大桥引道", "kind": "沉降监测",
             "points": 11, "status": "monitoring", "updatedAt": "2026-09-15T16:12:00"},
        ],
        "datasets": [
            {"id": "d-w37cz", "projectId": "p-mtr6", "name": "W37_基坑沉降_原始数据.xlsm",
             "sizeMb": 84.2, "points": 14, "period": "W37",
             "missingColumns": 0, "unmatchedPoints": 0, "overLimit": 3,
             "status": "validated", "createdAt": "2026-09-17T09:24:00"},
            {"id": "d-w37gl", "projectId": "p-pipe", "name": "W37_管廊收敛_原始数据.xlsm",
             "sizeMb": 112.6, "points": 26, "period": "W37",
             "missingColumns": 0, "unmatchedPoints": 0, "overLimit": 0,
             "status": "pending", "createdAt": "2026-09-17T08:50:00"},
            {"id": "d-w37cx", "projectId": "p-hexi", "name": "W37_基坑测斜_原始数据.xlsm",
             "sizeMb": 47.8, "points": 9, "period": "W37",
             "missingColumns": 0, "unmatchedPoints": 0, "overLimit": 0,
             "status": "validated", "createdAt": "2026-09-16T19:05:00"},
            {"id": "d-w37zc", "projectId": "p-pipe", "name": "W37_支撑轴力_原始数据.xlsm",
             "sizeMb": 63.5, "points": 18, "period": "W37",
             "missingColumns": 2, "unmatchedPoints": 1, "overLimit": 0,
             "status": "failed", "createdAt": "2026-09-17T08:12:00"},
        ],
        "tasks": [
            {"id": "t-demo", "datasetId": "d-w37cz", "projectId": "p-mtr6",
             "title": "基坑监测周报 W37", "templateId": "",
             "status": "succeeded", "engine": "simulated", "progress": 100,
             "rounds": 1, "exportPdf": True, "simulated": True,
             "createdAt": "2026-09-17T09:41:00", "startedAt": "2026-09-17T09:41:00",
             "finishedAt": "2026-09-17T09:47:22",
             "stageIndex": 5,
             "result": {"outcome": "ok", "macroOk": True, "savedOk": True,
                        "zeroAppend": False, "alertErrors": 0, "pdfExported": 1,
                        "appendedDates": ["2026-09-17"], "roundsRequested": 1, "roundsDone": 1,
                        "summary": ["执行模式：单趟批量追加", "宏执行：完成",
                                    "数据落盘：汇总表已保存", "PDF 导出：成功 1 份"]},
             "files": [
                 {"name": "基坑监测周报 W37.xlsm", "sizeMb": 3.4, "kind": "table"},
                 {"name": "基坑监测周报 W37.pdf", "sizeMb": 1.8, "kind": "doc"},
                 {"name": "测点位移曲线图 W37.png", "sizeMb": 0.86, "kind": "image"},
             ]},
        ],
        "reports": [
            {"id": "r-w37cz", "projectId": "p-mtr6", "title": "基坑监测周报 W37",
             "deliveredAt": "2026-09-16T18:20:00", "status": "delivered", "taskId": "t-demo"},
            {"id": "r-202608", "projectId": "p-pipe", "title": "管廊收敛月报 2026-08",
             "deliveredAt": "2026-09-15T17:40:00", "status": "delivered"},
            {"id": "r-w36cx", "projectId": "p-hexi", "title": "基坑测斜周报 W36",
             "deliveredAt": "2026-09-09T19:05:00", "status": "warning"},
        ],
        "events": {},
    }


def migrate_demo_out(data: dict[str, Any]) -> bool:
    """把「旧版无条件种入的演示数据」从既有 store 里清出去（一次性，按 schema 判版本）。

    判据刻意保守：**只有当四个业务集合逐一都是演示记录的子集时**才清理 ——
    也就是"用户从未添加过自己的东西"。只要他加过任何一条（或删过导致集合为空），
    就原样保留、一律不动。settings（主题 / 减弱动效 / 校验规则）永远保留。
    """
    meta = data.setdefault("meta", {})
    try:
        cur_schema = int(meta.get("schema") or 1)
    except (TypeError, ValueError):
        cur_schema = 1
    if cur_schema >= SCHEMA_VERSION:
        return False

    demo = demo_seed()
    keys = ("projects", "datasets", "tasks", "reports")
    only_demo = True
    for k in keys:
        cur = {it.get("id") for it in (data.get(k) or [])}
        ref = {it.get("id") for it in demo[k]}
        if not cur or not cur <= ref:
            only_demo = False
            break

    meta["schema"] = SCHEMA_VERSION
    if not only_demo:
        return False
    for k in keys:
        data[k] = []
    if isinstance(data.get("settings"), dict):
        data["settings"]["activeProjectId"] = ""
    meta["demoPurgedAt"] = now_iso()
    return True
