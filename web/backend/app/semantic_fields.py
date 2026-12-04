"""语义列（必填列）的**单一事实源**。

本模块回答一个问题：**「监测数据表有哪几个语义列、各叫什么、怎么认」**。
此前这套定义散落在 4 个交付文件里各写一份（parser 的两张词表 / api/datasets 的
字段元组与提示文案 / validator 的三列文案 / 前端 ImportData 的 useState 类型与
标签数组），改一处漏一处 —— 典型的分叉形态。

现集中于此：
  · ``SEMANTIC_FIELDS``  —— 语义列的**身份与顺序**（新增列的唯一入口）
  · ``FIELD_LABELS``     —— 中文名（界面 / 文案共用）
  · ``HEADER_TOKENS``    —— 窄表：**自动识别**判据（任一命中即认为该列存在）
  · ``HEADER_SYNONYMS``  —— 宽表：**列映射建议**评分用（精确/子串双向）
  · ``HINT_UNMAPPED``    —— remap 接口"至少指认一列"的提示文案

⚠ 前端有一份**镜像单源** ``web/frontend/src/constants/semanticFields.ts``
（TS 无法 import Python）。两侧集合与标签必须一致，由
``tools/_verify_semantic_fields.py`` 双向守卫（新增列只改两侧单源即通过）。

新增第四条语义列的最小改动面 = 本文件 + 前端镜像单源 = **2 处**。
"""
from __future__ import annotations

# ---- 语义列身份（顺序即界面展示顺序）--------------------------------------
SEMANTIC_FIELDS: tuple[str, ...] = ("date", "point", "value")

# ---- 中文名（界面标签 / 解析说明文案共用）--------------------------------
FIELD_LABELS: dict[str, str] = {
    "date": "日期",
    "point": "测点编号",
    "value": "本次累计值",
}

# ---- 窄表：自动识别 token（任一命中即认为该列存在）------------------------
HEADER_TOKENS: dict[str, tuple[str, ...]] = {
    "date": ("日期", "时间", "date"),
    "point": ("测点编号", "测点号", "编号", "点号", "测点", "point"),
    "value": ("本次累计", "累计值", "本次变化", "变化量", "累计", "位移", "value"),
}

# ---- 宽表：列映射建议评分（客户评审 P1-5）--------------------------------
# 现场列名超出 token 词表时，用更宽的同义词表做**精确/子串双向**评分，给界面预填建议。
HEADER_SYNONYMS: dict[str, tuple[str, ...]] = {
    "date": ("日期", "时间", "观测日", "采集日", "测量日", "date", "观测期", "日期时间"),
    "point": ("测点", "点号", "编号", "监测点", "观测点", "点 位", "point", "测杆", "sensor"),
    "value": ("累计", "变化", "沉降", "位移", "高程", "隆起", "值", "value", "量测"),
}

# ---- 派生文案 -------------------------------------------------------------
HINT_UNMAPPED = "至少指认一列（" + " / ".join(SEMANTIC_FIELDS) + "）"


def labels_joined(sep: str = " / ") -> str:
    """按语义列顺序拼接中文名，如「日期 / 测点编号 / 本次累计值」。"""
    return sep.join(FIELD_LABELS[k] for k in SEMANTIC_FIELDS)
