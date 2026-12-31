# -*- coding: utf-8 -*-
"""Store 的 schema 常量与初始状态构造（2026-12-30 自 store.py 抽出，纯搬移）。

提供 ``now_iso`` / ``SCHEMA_VERSION`` / ``_DEFAULT_RULES`` / ``_empty`` 给
``Store`` 与 ``StoreBackupMixin`` 共用（避免 store ⇄ store_backup 循环导入）。
``store.py`` 显式再导出同名符号，既有 ``from app.store import ...`` 路径不变。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from . import config
from .scheduler import DEFAULT_SCHEDULE


def now_iso() -> str:
    """本地时间 ISO 串（秒精度）；本工具桌面语义与界面展示一致，刻意不用 UTC。"""
    return datetime.now().isoformat(timespec="seconds")


# ⚠ 必须严格大于旧版写入的值（旧版是 1），否则 _migrate_demo_out 的版本判据永远不成立、
# 迁移静默不执行。2026-09-17：schema 1 → 2 对应「首启不再种入演示数据」这一次语义变更。
SCHEMA_VERSION = 2

# 校验规则默认值（真实运行与演示数据共用同一组键，避免两套漂移）
_DEFAULT_RULES: dict[str, Any] = {
    "requiredColumns": True,
    "pointWhitelist": True,
    "displacementThreshold": True,
    "thresholdMm": config.DEFAULT_THRESHOLD_MM,   # 单源：全后端唯一的 30.0 在 config
}


def _empty() -> dict[str, Any]:
    """**真实运行**的初始状态：零业务数据。

    为什么默认必须是空的（2026-09-17 根因整改）
    ------------------------------------------
    本工具产出的是**要给甲方看的监测报表**。原先首启无条件种入
    「4 个并不存在的项目 / 4 个虚构的原始数据批次 / 3 份虚构的交付记录」，
    而 ``/stats`` 的 KPI 又全由它们算出 —— **用户没有任何办法分辨哪些是真数据**。
    这与 K8 禁止的「假成功」是同一类问题：用看起来像真的东西顶上。

    界面本就有空态（``StateBlock`` / ``RowSkeleton``），第一屏就该是
    「还没有数据批次，去导入」。演示数据只在显式 ``--demo`` 下种入，见 :func:`_demo_seed`。
    """
    return {
        "meta": {"schema": SCHEMA_VERSION, "createdAt": now_iso()},
        "settings": {
            "theme": "system",          # system | light | dark
            "lowMotion": False,
            # 空库时不能指向一个不存在的项目（否则前端会拿到悬空引用）
            "activeProjectId": "",
            "validationRules": dict(_DEFAULT_RULES),
            # 测点台账（2026-09-25 客户评审 P0-2）：客户导入的测点编号清单，
            # 白名单规则据此真实比对；空 = 未导入（规则卡如实标注，不臆造数字）
            "pointLedger": [],
            # 演练模式（P1-7）：开启后新任务强制走沙箱模拟，不驱动真实 WPS、不写汇总表
            "preferSimulation": False,
            # 【R4-4】「允许的目录」：日报表 / PDF 输出可以落在这些根之外。
            # 默认空 = 只允许工具自己管理的目录（模板目录 + 数据目录）。
            "pathRoots": [],
            # 【W2-6 · F-2】每日计划任务（默认关闭 ⇒ 首启不起调度线程）。单一真源
            # 在 app.scheduler.DEFAULT_SCHEDULE（配置 enabled/time/task + 调度器写的状态）。
            "schedule": dict(DEFAULT_SCHEDULE),
        },
        "projects": [],
        "datasets": [],
        "tasks": [],
        "reports": [],
        "events": {},
    }
