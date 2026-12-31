# -*- coding: utf-8 -*-
"""Store 批量改/删数据批次（单次落盘；从 ``app/store.py`` 抽出）。"""
from __future__ import annotations

import json
from typing import Any


def update_datasets_bulk(store, patches: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """批量改写数据批次记录，**只落盘一次**，返回被改记录的快照（顺序同原表）。

    【与 ``delete_datasets`` 同口径】``uploads/prune`` 这类维护动作会给
    N 条记录写同一个字段；逐条调 ``update_dataset`` 会让每条都触发一次
    ``_flush()``（全库 ``json.dumps`` + ``os.replace`` + 读缓存失效），成本随
    N 线性放大。这里在锁内一次性应用全部 patch，末尾只落盘一次。

    不存在的 id 静默跳过（与 ``_update`` 同语义）；空 patches 或无命中都
    **不落盘**（不制造无谓写）。返回深拷贝快照，与 ``_add`` / ``delete_datasets``
    一致 —— 返回活引用会让调用方拿到后台线程后续改写的对象。
    """
    if not patches:
        return []
    with store._lock:
        changed: list[dict[str, Any]] = []
        for it in store._data["datasets"]:
            patch = patches.get(it.get("id"))
            if patch:
                it.update(patch)
                changed.append(it)
        if not changed:
            return []
        store._flush()
        return json.loads(json.dumps(changed, ensure_ascii=False))


def delete_datasets(store, ids: list[str]) -> list[dict[str, Any]]:
    """批量删除数据批次记录，**只落盘一次**，返回被删记录的快照（顺序同原表）。

    【W2-2】撤销窗口到期后走这里。与 ``delete_dataset`` 同口径：Store 只碰
    记录，上传件由接口层按 ``storedPath`` 清理（那里才掌握 UPLOAD_DIR 边界）。
    存在的 id 才会被删；重复 id 自然去重（按集合匹配）。
    """
    wanted = set(ids)
    if not wanted:
        return []
    with store._lock:
        keep: list[dict[str, Any]] = []
        removed: list[dict[str, Any]] = []
        for it in store._data["datasets"]:
            (removed if it.get("id") in wanted else keep).append(it)
        if not removed:
            return []
        store._data["datasets"] = keep
        store._flush()
        return json.loads(json.dumps(removed, ensure_ascii=False))
