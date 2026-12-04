"""状态枚举与其**中文标签**的单一事实源。

本模块回答一个问题：**「一个状态在该叫什么」**。此前这个答案有两份且已经漂移：

  · ``api/system.py`` 的 ``_DS_STATUS`` / ``_TASK_STATUS``（CSV 导出 + 图例）
  · 前端 ``lib/format.ts`` 的 ``datasetStatus()`` / ``taskStatus()``（界面 chip）

两侧**没有任何测试盯着**（后端契约零断言、前端测试整体 mock），于是：

  · ``running`` 后端写「执行中」、前端写「生成中」——同一个状态两个中文名，
    界面与导出的 CSV 各说各话；
  · 前端 ``datasetStatus`` 有一条 ``warning → 含异常`` 分支，而数据集状态
    **永远不会是 warning**（``warning`` 只出现在 store 种子数据的 **projects**
    里，与 datasets 不是同一张表）⇒ 死分支、且误导后来者以为有这个状态。

现集中于此：
  · ``DATASET_STATUS_LABELS`` —— 数据集状态 → 中文名
  · ``TASK_STATUS_LABELS``    —— 报表任务状态 → 中文名
  · ``dataset_status_label()`` / ``task_status_label()`` —— 取值（未知码原样回退，
    **不抛错**：状态是展示用，未知不该让导出整份失败）

⚠ 前端有一份**镜像单源** ``web/frontend/src/constants/status.ts``（TS 无法 import
Python）。两侧键集合与文案必须逐项一致，由 ``tools/_verify_status_labels.py``
双向守卫。新增一个状态的最小改动面 = 本文件 + 前端镜像 = **2 处**。

⚠ 措辞以**前端界面**为准（用户看界面远多于看 CSV）；本轮换轨后 ``running``
由旧的「执行中」统一为**「生成中」**（与界面一致，也更贴合「生成报表」语义）。
"""
from __future__ import annotations

# ---- 数据集状态（顺序即 CSV 图例展示顺序）--------------------------------
# 取值来源：store.add_dataset() 落 pending；validator.validate() 落 validated/failed。
DATASET_STATUS_LABELS: dict[str, str] = {
    "pending": "待校验",
    "validated": "已校验",
    "failed": "校验未通过",
}

# ---- 报表任务状态 --------------------------------------------------------
# 取值来源：api/tasks.py 落 queued；engine 落 running/succeeded/failed/cancelled。
#
# 【R0-3 修复 2026-10-19】新增 ``timeout_pending``（"超时待收尾"）：
#   巡检线程判超时后，**任务线程此刻仍阻塞在 COM 里**（宏卡在未关闭的对话框上，
#   正是超时判据针对的场景）。此时把 status 直接写成终态 ``failed`` ⇒
#   ① 界面显示"执行失败"，而任务**其实还没结束**（用户会以为可以立刻重跑）；
#   ② 「并发占位」判据若看持久化 status（api/tasks.py 的忙碌检查），
#      ``failed`` 不在运行态里 ⇒ **名额被释放** ⇒ 第二个任务开始驱动同一份
#      汇总表 —— 直接违反本仓红线「勿并发驱动 WPS」。
#   故超时落 ``timeout_pending``（**仍算占位**），等任务线程**真正退出**
#   后由 ``_finish`` 改判终态 ``failed``。
#   ⚠ 「仍算占位」的判据优先级：**活对象 > 快照**（见 api/tasks.py 的 _still_running：
#      runtime 存在时只看 ``rt.finished``，快照只在 runtime 缺失时兜底）。
TASK_STATUS_LABELS: dict[str, str] = {
    "queued": "排队中",
    "running": "生成中",
    "timeout_pending": "超时待收尾",
    "succeeded": "已交付",
    "failed": "执行失败",
    "cancelled": "已停止",
}


def dataset_status_label(code: str) -> str:
    """数据集状态 → 中文名；未知状态码**原样回退**（不抛错、不丢信息）。"""
    return DATASET_STATUS_LABELS.get(code, code)


def task_status_label(code: str) -> str:
    """报表任务状态 → 中文名；未知状态码原样回退。"""
    return TASK_STATUS_LABELS.get(code, code)


# ---- 运行态（未到终态）：**「进行中」只有一个定义** ------------------------
# 此前 4 处各写一遍 ``("queued", "running")``：
#   · ``api/tasks.py`` 的并发占位判定与「能否停止」校验（各 1 处）
#   · ``app/__init__.py`` 的启动收敛（把遗留非终态改判 failed）
#   · ``store.py`` 的仪表盘 KPI（运行中任务数）
# 前端另有 4 处手写 ``=== 'running' || === 'queued'``（TaskDetail ×3、TaskListPanel ×1）。
# 新增一个非终态（设想 ``paused``）要改 8 处，漏一处就是「KPI 少算 / 停止按钮失灵 /
# 事件流不挂」这类**静默不一致**——没有测试会红，只是数字和按钮悄悄不对。
#
# ⚠ 本集合必须 ⊆ ``TASK_STATUS_LABELS`` 的键（守卫核对）：写错字面量会得到一个
#   **永不命中**的死集合，而它的表现恰好是"所有任务都不算运行中"（KPI 恒 0）。
#
# 【R0-3 修复 2026-10-19】``timeout_pending`` **算占位**：超时后任务线程仍阻塞在
#   COM 里，WPS 单实例名额**尚未释放** —— 此时若不算运行中，第二个任务会被放行去
#   并发驱动同一份汇总表（红线「勿并发驱动 WPS」）。等任务线程真正退出，
#   ``_finish`` 落终态 ``failed``，该集合自然不再命中。
RUNNING_STATUSES: tuple[str, ...] = ("queued", "running", "timeout_pending")


def is_running(code: str) -> bool:
    """该任务状态是否**仍占用资源**（未到终态）。

    未知状态码按「非运行中」处理 —— 保守方向与旧实现逐字等价：不占并发额度、
    不拦停止校验（让 API 走它本来那套 404/409 分支），不参与启动收敛。
    """
    return code in RUNNING_STATUSES
