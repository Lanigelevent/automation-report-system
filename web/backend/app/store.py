"""极简 JSON 存储：项目 / 数据集 / 任务 / 报表 / 设置。

为什么不上数据库：本阶段目标是「打通前后端数据流并做接口验证」，用**单文件 JSON +
进程内锁 + 原子替换**足够，且零部署成本、可肉眼 diff。真正上线时把本模块换成
SQLite/Postgres 即可，调用方（api.py）无需改动。

【2026-10-11 E1/E6（TODO §1.1）两项持久化整改】
  · **E1 事件拆出主库 + 去抖落盘**：任务事件（SSE 重放数据）原先存主 store.json，
    且每条事件都触发**全量**序列化+写盘 —— `_RunLogTee` 把 run_core 每行 print
    都变成事件，K=30 逐轮任务 = 数百次全量重写，而主库还随 pointIds 等持续变大。
    现在：事件分片到 ``<数据目录>/events/<taskId>.json``（进程内缓存 + 原子替换），
    主库不再随事件增长；写入**去抖**（1s 合并窗，任务终态强制同步落盘）。
  · **E6 关键转换 fsync**：``update_task(force=True)`` / ``purge_records`` 在
    os.replace 前对临时文件 fsync——终态、清空这类不可丢的低频转换，断电窗口
    收敛到「已 fsync」；常规更新保持不 fsync（桌面工具的合理折中，注释见 _flush）。
"""
from __future__ import annotations

import contextlib
import json
import os
import re
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from . import config
from .file_io import atomic_copy, atomic_write_json, loads_strict
from .scheduler import DEFAULT_SCHEDULE
from .status_labels import is_running

# 读缓存里代表"整个 _data"的那个虚拟键名（取真实键名不可能撞上）。
_SNAPSHOT_KEY = "\x00__all__"


def now_iso() -> str:
    # 本机桌面工具：时间语义 = 本地时间（与界面展示一致），刻意不用 UTC
    return datetime.now().isoformat(timespec="seconds")


class _BucketPurged(Exception):
    """【P3-2 修复 2026-10-11】分片写盘途中该桶已被 ``purge_records`` 清空。

    刻意**不**继承 OSError/ValueError：调用方（``flush_pending_events`` 与
    legacy 迁移）据异常类型决定「重新标脏 + 退避重试」还是「放弃本桶」——
    被 purge 的桶数据本就该丢弃，重新标脏反而会把已清掉的记录写回内存并落盘。
    """

    def __init__(self, task_id: str) -> None:
        super().__init__(task_id)
        self.task_id = task_id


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


def _demo_seed() -> dict[str, Any]:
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


class Store:
    """线程安全的单文件存储。读走内存快照，写走「临时文件 + os.replace」原子替换。

    事件（SSE 重放数据）**不在主库**：分片在 ``<数据目录>/events/<taskId>.json``，
    进程内缓存 + 原子替换 + 去抖落盘（见 E1，模块 docstring）。
    """

    def __init__(self, path: Path | None = None, demo: bool = False) -> None:
        self.path = Path(path or config.STORE_PATH)
        # demo=True 时种入演示数据；**默认 False = 真实运行，零业务数据**（见 _empty 的说明）
        self.demo = bool(demo)
        self._lock = threading.RLock()
        # 读路径 JSON 串缓存（性能 P1）。失效点唯一：_flush()。
        self._read_cache: dict[str, str] = {}
        self._data: dict[str, Any] = {}
        # ---- E1：事件分片状态（全部由 self._lock 保护）----
        self._events_dir = self.path.parent / "events"
        self._events_dir.mkdir(parents=True, exist_ok=True)
        self._events_cache: dict[str, list[dict[str, Any]]] = {}
        self._dirty_event_ids: set[str] = set()
        self._events_flush_timer: threading.Timer | None = None
        # 【2026-10-16 修复】并发 flush 串行化锁（详见 flush_pending_events 的说明）。
        # 锁序固定为 _events_flush_lock → _lock：全部调用点（Timer 到期 / 退避重试 /
        # TaskRuntime._finish）进入本函数时都不持 _lock，故不会反向嵌套。
        self._events_flush_lock = threading.Lock()
        # 【P3-1 修复 2026-10-11】落盘失败的退避重试排程（详见 EVENT_FLUSH_RETRY_*）
        self._events_retry_timer: threading.Timer | None = None
        self._events_retry_attempts = 0
        # 【P3-2 修复 2026-10-11】purge 代际号：`purge_records` 自增它，
        # `_write_events_bucket` 在 replace 前比对，从而识别「自己正在写的这个桶
        # 已被 purge 清空」。原实现 purge 在锁内删文件、_write_events_bucket 在
        # 锁外 replace，二者交错时 purge 删完、飞行中的 flush 随后把**旧内容**
        # os.replace 回磁盘 ⇒ 已清空的业务数据在磁盘上复活，且下次
        # purge_counts 会把它重新计数。
        self._events_purge_generation = 0
        # O2（2026-10-11）：桶最后访问时刻（monotonic）——空闲卸载的计时基准
        self._events_last_access: dict[str, float] = {}
        self._load()

    # ---------- 持久化 ----------
    def _base(self) -> dict[str, Any]:
        return _demo_seed() if self.demo else _empty()

    def _migrate_demo_out(self) -> bool:
        """把「旧版无条件种入的演示数据」从既有 store 里清出去（一次性，按 schema 判版本）。

        判据刻意保守：**只有当四个业务集合逐一都是演示记录的子集时**才清理 ——
        也就是"用户从未添加过自己的东西"。只要他加过任何一条（或删过导致集合为空），
        就原样保留、一律不动。settings（主题 / 减弱动效 / 校验规则）永远保留。
        """
        meta = self._data.setdefault("meta", {})
        try:
            cur_schema = int(meta.get("schema") or 1)
        except (TypeError, ValueError):
            cur_schema = 1
        if cur_schema >= SCHEMA_VERSION:
            return False

        demo = _demo_seed()
        keys = ("projects", "datasets", "tasks", "reports")
        only_demo = True
        for k in keys:
            cur = {it.get("id") for it in (self._data.get(k) or [])}
            ref = {it.get("id") for it in demo[k]}
            if not cur or not cur <= ref:
                only_demo = False
                break

        meta["schema"] = SCHEMA_VERSION
        if not only_demo:
            return False
        for k in keys:
            self._data[k] = []
        if isinstance(self._data.get("settings"), dict):
            self._data["settings"]["activeProjectId"] = ""
        meta["demoPurgedAt"] = now_iso()
        return True

    def _load(self) -> None:
        # 见下方 P6 注释：本次启动是否改动了 _data（决定末尾要不要落盘）。
        changed = False
        with self._lock:
            base = self._base()
            if self.path.exists():
                try:
                    raw = loads_strict(self.path.read_text(encoding="utf-8"))
                    # 【R0-2 修复 2026-10-19】顶层必须是**对象**。
                    #
                    # 为什么必须在这里判：只判"JSON 能不能解析"是不够的 ——
                    # `[]` / `"just a string"` / `123` 都是**合法 JSON**，
                    # `json.loads` 不抛异常 ⇒ 走不到下面的隔离分支 ⇒ 紧接着
                    # `self._data[key] = default`（:283-285）对 list 抛 TypeError
                    # （"list indices must be integers or slices, not str"），
                    # 该异常**逃出 Store.__init__** ⇒ create_app 失败 ⇒
                    # **整个后端服务起不来**；而「系统信息 → 数据完整性」与
                    # 「恢复」这两个唯一能救场的界面**也在同一个进程里** ⇒ 一并不可达。
                    # 实测（修复前）：`[]` → TypeError: list indices must be integers
                    # or slices, not str；`"just a string"` → TypeError: 'str' object
                    # does not support item assignment。
                    #
                    # 抛 **ValueError** 是为了**落进既有的隔离分支**
                    # （下面的 except (OSError, ValueError)）⇒ 损坏文件被隔离成
                    # `.corrupt-*`、服务以空库继续运行 —— 与「JSON 本身坏了」同款处置，
                    # 而不是让服务起不来。JSONDecodeError 是 ValueError 的子类，
                    # 故原有分支的行为完全不变。
                    # ⚠ 判据措辞与 restore_backup 的同类检查（:496-497「顶层不是对象」）
                    #   保持一致，避免两处写法漂移。
                    if not isinstance(raw, dict):
                        raise ValueError("顶层不是对象（JSON 合法但结构不合法）")
                    self._data = raw
                except (OSError, ValueError) as e:
                    # 【S3-3 整改 2026-10-12】原实现在此备份后**只 print**，而 exe
                    # 打包后 stdout → devnull，用户完全无感：既不知道数据曾损坏，
                    # 也不知道备份存在哪，更没有界面能找回。备份文件形同"黑盒"，
                    # 与"失败必须留痕"铁律相悖。
                    self._quarantine_corrupt(e)
                    self._data = base
                    # 损坏现场被隔离后必须落一份合法的新库：否则主库位置**空着**，
                    # 界面/后续写入都对着一个不存在的文件（"新库（空库）"是既有约定）。
                    changed = True
            else:
                self._data = base
                # 首次启动（主库还不存在）：必须**建出来**。不落盘的话，
                # store.json 位置会一直空着，而"登记即存在"是本层的既有约定
                # （后续所有 _flush 都以它为前提）。注意这一路只在真的没有文件时走，
                # 与"库已存在但没变化"是两件事。
                changed = True
            # 【P6 · 2026-10-15】`_flush` 从"每次启动无条件执行"改为**只在真有变化时**。
            # 原实现在本函数末尾无条件 `_flush()`：即便没有任何迁移发生（绝大多数
            # 正常启动都是如此），也会把整库原子重写一遍 —— 大库的启动 I/O 与
            # SSD 写入量凭空翻倍，而磁盘内容与上次**逐字节相同**。
            #
            # 下面每一处改动都自己置位 `changed`（包括上面两处新建/隔离分支），
            # 唯独"读到了正常库、且不需要任何迁移"这一路不动它 ⇒ 启动零写盘。
            for key, default in base.items():
                if key not in self._data:
                    self._data[key] = default
                    changed = True              # 补齐缺失键 = 结构变了，值得落盘
            # 仅真实运行（非 demo）才做这次清理：demo 模式本来就要展示演示数据
            if not self.demo and self._migrate_demo_out():
                print("[store] 已清出旧版随包种入的演示数据（该 store 内除演示记录外没有其它记录）")
                changed = True
            # ---- E1② 一次性迁移：旧版事件随主库存放 → 拆分片文件 ----
            legacy = self._data.get("events") or {}
            if isinstance(legacy, dict) and legacy:
                moved = 0
                failed: list[str] = []
                # 逐桶删除 legacy[tid] ⇒ 必须遍历 key 的快照副本（否则迭代中改字典）
                for tid in list(legacy.keys()):
                    bucket = legacy.get(tid)
                    if not isinstance(bucket, list) or not bucket:
                        continue
                    try:
                        self._events_cache[str(tid)] = list(bucket)
                        self._write_events_bucket(str(tid))
                    except _BucketPurged:
                        # 迁移途中发生了 purge_records：该桶已被判"清空"，跳过即可
                        self._events_cache.pop(str(tid), None)
                        failed.append(str(tid))
                        continue
                    except (OSError, ValueError) as e:
                        # 【P1-3 修复 2026-10-11】迁移失败时**只丢弃本桶的内存副本**，
                        # 主库里的该键原样保留，下次启动继续重试。
                        # 原实现在此只 pop 缓存，随后却 `self._data["events"] = {}`
                        # **整键清空** —— 只要有一个桶成功迁移，全部未迁移成功的桶
                        # （含上面的失败桶）连同主库与分片两处副本一起被永久销毁，
                        # 且只有一行普通 print。实测：合法 id 桶 + 含 "." 的 id 桶
                        # → 后者数据在主库与分片均不可恢复。
                        print(f"! 事件分片迁移失败（task={tid!r}，{e}）——原事件保留在主库，"
                              "下次启动重试")
                        self._events_cache.pop(str(tid), None)
                        failed.append(str(tid))
                        continue
                    else:
                        moved += 1
                        # 仅在该桶**确实落盘**后才从主库移除（逐桶删，不是整键清空）
                        del legacy[tid]
                if moved:
                    changed = True          # 主库确实少了一批事件，必须落盘
                    print(f"[store] 已把 {moved} 个任务的事件从主库迁出为独立分片"
                          f"（{self._events_dir}）——主库自此不再随事件增长")
                if failed:
                    # 迁不掉的桶已留在主库；此处的 print 只作汇总提示（逐桶的
                    # 失败原因已在上方逐条留痕），避免"看起来迁移干净了"的错觉。
                    print(f"[store] 另有 {len(failed)} 个任务的事件未能迁出"
                          f"（仍在主库，下次启动重试）：{failed}")
            # 【P6】只有真的改过 _data 才落盘。正常启动（库完好、无迁移）走不到
            # 任何置位点 ⇒ **启动零写盘**；且此时读缓存也没被清，无需重建。
            if changed:
                self._flush()

    # ---------- S3-3：损坏隔离 + 可达备份 + 滚动快照 ----------

    #: 保留的历史快照份数（每次"低频高影响"写盘后滚动留存）
    SNAPSHOT_KEEP = 5
    #: 快照文件名前缀片段（拼成 ``<store>.snapshot-<ts>.json``）。
    #: ⚠ **不要**在这里带前导点：各处都是 ``f"{stem}.{SNAPSHOT_PREFIX}…"`` 拼接，
    #: 带了就会拼出 ``store..snapshot-…`` 的双点文件名。
    SNAPSHOT_PREFIX = "snapshot-"

    def _disk_log(self, msg: str) -> None:
        """把 store 的**数据完整性事件**同时落盘到运行日志。

        为什么不能只 ``print``：exe 打包后 stdout → devnull（见 desktop_shell
        ``_install_stdio_guard``），print 的内容在用户侧**不可达**。而"数据曾损坏
        并被隔离"恰恰是最需要事后能查到的信息之一。
        """
        line = f"[store] {msg}"
        print(line)
        # 日志系统不可用不能连带影响主流程（数据完整性优先）
        with contextlib.suppress(Exception):
            # ADR-3-lazy: 日志缺席时隔离/快照流程照常
            from monitor_tool.utils.log import _disk_log as _to_disk
            _to_disk(line)

    def _quarantine_corrupt(self, err: Exception) -> None:
        """把损坏的主库改名隔离成 ``.corrupt-*``，并把**位置**告知用户。

        改名而非删除：现场字节仍在，可人工抢救，也让 :meth:`store_health` /
        :meth:`restore_backup` 有东西可指。
        """
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        bak = self.path.with_name(f"{self.path.stem}.corrupt-{stamp}{self.path.suffix}")
        # 同秒内二次损坏时不要覆盖上一份现场（Path.replace 会覆盖 → 丢证据）
        n = 1
        while bak.exists():
            bak = self.path.with_name(
                f"{self.path.stem}.corrupt-{stamp}-{n}{self.path.suffix}")
            n += 1
        try:
            self.path.replace(bak)
        except OSError as e:
            # 2026-10-04 R1 留痕：备份失败用户必须知道（原现场数据已不可读且未留档）
            self._disk_log(f"⚠ 损坏 store 的隔离备份失败（{e}）——损坏文件仍留在 "
                           f"{self.path.name}，下次写盘会被新库覆盖；如需抢救请立即"
                           f"停止使用并手工复制该文件。")
            return
        self._last_corrupt_backup = bak
        self._disk_log(
            f"⚠ 主库 {self.path.name} 已损坏（{type(err).__name__}: {err}），"
            f"已隔离为 {bak.name}，并以空库继续运行。"
            f"如该库存有业务记录，请到「系统信息 → 数据完整性」查看隔离文件并恢复；"
            f"在此之前请勿清空记录，否则现场无法找回。")

    @staticmethod
    def _safe_size(p) -> int:
        """文件字节数；文件在 ``stat`` 前被移走/改名时返回 0 而不是抛异常。

        【2026-10-15 S13】原先写的是 ``p.stat().st_size if p.exists() else 0``：
        ``exists()`` 与 ``stat()`` 之间存在 TOCTOU 窗口（外层还套了把 ``glob``
        结果物化成 list 的动作），文件在窗口内消失即抛 ``FileNotFoundError`` →
        「系统信息 → 数据完整性」整页 500，而页面本就是为了**排障**存在的——
        越需要它时越打不开。故判据只留 ``stat()`` 的异常这一道。
        """
        try:
            return p.stat().st_size
        except OSError:
            return 0

    def store_health(self) -> dict[str, Any]:
        """数据完整性视图：隔离备份清单 + 滚动快照清单 + 当前库概况。

        这是让备份**可达**的关键——原先 ``.corrupt-*`` 只存在于文件系统里，
        用户既不知道它存在，也没有界面能看到。
        """
        with self._lock:
            corrupt = sorted(self.path.parent.glob(f"{self.path.stem}.corrupt-*.json"))
            snaps = sorted(self.path.parent.glob(f"{self.path.stem}.{self.SNAPSHOT_PREFIX}*.json"))
            return {
                "storePath": str(self.path),
                "storeExists": self.path.exists(),
                "storeSize": self._safe_size(self.path),
                "counts": {k: len(self._data.get(k) or []) for k in self.PURGE_KEYS},
                "corruptBackups": [
                    {"name": p.name, "path": str(p), "size": self._safe_size(p),
                     "mtime": self._safe_mtime(p)}
                    for p in corrupt],
                "snapshots": [
                    {"name": p.name, "path": str(p), "size": self._safe_size(p),
                     "mtime": self._safe_mtime(p)}
                    for p in snaps],
                "lastCorruptBackup": getattr(self, "_last_corrupt_backup", None) and
                str(self._last_corrupt_backup),
            }

    @staticmethod
    def _safe_mtime(p) -> str:
        """mtime 的 ISO 串；文件已消失时返回空串（与 :attr:`_safe_size` 同源问题）。"""
        try:
            return datetime.fromtimestamp(p.stat().st_mtime).isoformat(timespec="seconds")
        except OSError:
            return ""

    def take_snapshot(self, reason: str = "") -> Path | None:
        """滚动留存一份当前主库副本（低频调用：清空记录 / 终态转换前）。

        用途：主库**能解析但内容错了**（误清空、误覆盖）时，``.corrupt-*`` 帮不上忙
        ——那份现场本身是好的、只是语义错了。这里留的是"已知良好"的历史副本。
        """
        with self._lock:
            if not self.path.exists():
                return None
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            snap = self.path.with_name(
                f"{self.path.stem}.{self.SNAPSHOT_PREFIX}{stamp}{self.path.suffix}")
            n = 1
            while snap.exists():
                snap = self.path.with_name(
                    f"{self.path.stem}.{self.SNAPSHOT_PREFIX}{stamp}-{n}{self.path.suffix}")
                n += 1
            try:
                atomic_copy(self.path, snap)
            except OSError as e:
                self._disk_log(f"⚠ 滚动快照写入失败（{e}）——本次不留存快照（主库不受影响）")
                return None
            self._prune_snapshots()
            self._disk_log(f"已留存数据快照 {snap.name}" + (f"（原因：{reason}）" if reason else ""))
            return snap

    def _prune_snapshots(self) -> None:
        """只保留最近 ``SNAPSHOT_KEEP`` 份快照，避免数据目录无限增长。"""
        snaps = sorted(self.path.parent.glob(f"{self.path.stem}.{self.SNAPSHOT_PREFIX}*.json"))
        for old in snaps[: max(0, len(snaps) - self.SNAPSHOT_KEEP)]:
            try:
                old.unlink()
            except OSError:
                pass

    def restore_backup(self, name: str) -> dict[str, Any]:
        """从隔离备份 / 快照恢复主库。**恢复前先给当前主库留快照**（可回退）。

        只接受同目录下的 ``.corrupt-*`` / ``.snapshot-*`` 文件名，拒绝任何路径
        成分（防目录穿越）：``name`` 必须是纯文件名。
        """
        with self._lock:
            if not name or os.path.basename(name) != name or any(
                    sep in name for sep in ("/", "\\", "..")):
                return {"ok": False, "error": "备份名非法（只接受纯文件名）"}
            src = self.path.parent / name
            allowed = (f"{self.path.stem}.corrupt-", f"{self.path.stem}.{self.SNAPSHOT_PREFIX}")
            if not name.startswith(allowed) or src.suffix != self.path.suffix:
                return {"ok": False, "error": "不是本工具的隔离备份/快照文件"}
            if not src.exists():
                return {"ok": False, "error": "备份文件不存在"}
            # 恢复出来的库必须能解析，否则会把坏数据写回主库
            try:
                probe = loads_strict(src.read_text(encoding="utf-8"))
                if not isinstance(probe, dict):
                    raise ValueError("顶层不是对象")
            except (OSError, ValueError) as e:
                return {"ok": False, "error": f"备份本身无法解析（{e}），已拒绝恢复"}
            self.take_snapshot(reason="恢复前自动留存")
            old_data = self._data
            # 归一化：旧快照可能缺顶层键或 settings 子键，补齐默认值后再落盘，
            # 否则恢复后 settings()/stats() 会 KeyError 500（与 _load 的补齐口径一致）。
            merged = dict(_empty())
            merged.update(probe)
            if isinstance(merged.get("settings"), dict):
                defaults = dict(_empty()["settings"])
                defaults.update(merged["settings"])
                merged["settings"] = defaults
            self._data = merged
            try:
                self._flush(force=True)
            except (OSError, ValueError, TypeError) as e:
                self._data = old_data
                self._read_cache.clear()
                self._disk_log(f"⚠ 恢复失败（{e}）——主库未被改动")
                return {"ok": False, "error": f"写入主库失败：{e}"}
            # 事件缓存与恢复后的库对齐；代际号自增让在飞的事件 flush 放弃写回旧桶
            self._events_cache.clear()
            self._dirty_event_ids.clear()
            self._events_last_access.clear()
            self._events_purge_generation += 1
            self._disk_log(f"已从 {name} 恢复主库（{len(merged)} 个顶层键），"
                           "进程内缓存已同步；重启后生效的界面状态请刷新一次。")
            return {"ok": True, "restoredFrom": name}

    def _flush(self, force: bool = False) -> None:
        """主库原子替换（临时件 + os.replace，失败清理临时件并保留旧库）。

        ``force=True`` 走 fsync（终态/清空/恢复等不可丢转换）；常规更新不 fsync。
        """
        try:
            atomic_write_json(self.path, self._data, force=force)
        finally:
            # 读缓存失效：落盘成功 = _data 已变；落盘失败 = _data 也可能已改
            # ⇒ 两种都要清，否则 _list() 走缓存看到旧值、task() 直读 _data 看到新值（分叉）。
            self._read_cache.clear()

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            blob = self._read_json(_SNAPSHOT_KEY)
            return json.loads(blob)

    # ---------- 维护：清空业务记录 ----------
    PURGE_KEYS = ("tasks", "datasets", "reports", "projects")

    def purge_counts(self) -> dict[str, int]:
        """统计「清空全部记录」会删掉多少条（确认对话框用**真实计数**，不做笼统提示）。"""
        with self._lock:
            out = {k: len(self._data.get(k) or []) for k in self.PURGE_KEYS}
            out["events"] = self._count_events_locked()
            return out

    def _count_events_locked(self) -> int:
        """事件总数（E1 后事件在分片文件里）：缓存计数 + 未加载分片的磁盘计数。"""
        total = sum(len(b) for b in self._events_cache.values())
        try:
            names = os.listdir(self._events_dir)
        except OSError:
            names = []
        for fn in names:
            tid = fn[:-5] if fn.endswith(".json") else ""
            if not tid or tid in self._events_cache:
                continue
            try:
                bucket = json.loads((self._events_dir / fn).read_text(encoding="utf-8"))
                if isinstance(bucket, list):
                    total += len(bucket)
            except (OSError, ValueError):
                continue
        return total

    def purge_records(self) -> dict[str, int]:
        """清空全部业务记录（任务 / 数据批次 / 交付记录 / 在监项目 + 任务事件）。

        **保留** ``settings``（外观 / 减弱动效 / 校验规则）与 ``meta`` —— 清的是业务数据，
        不是用户偏好。**也绝不触碰** exe 旁的 ``backups/``（那是用户的安全网）。

        为什么要连 ``projects`` 一起清：本项目没有"创建在监项目"的界面入口，
        projects 只可能来自随包种入的演示数据 —— 留着它就等于永远留着一批
        **用户无法分辨真假**的项目（与「首启零业务数据」同一条红线）。

        E6：清空是不可恢复的关键转换，落盘走 fsync（force=True）。

        【S3-3】清空前先滚动留一份快照：这是全局唯一的"一键清空全部记录"入口，
        误操作（如把演示数据当真实数据批量清掉）后此前**没有任何回退手段**
        ——``.corrupt-*`` 只在解析失败时才产生，而误清空产生的主库是完全合法的
        JSON，快照也救不了。现在有 ``SNAPSHOT_KEEP`` 份可回退副本。
        """
        with self._lock:
            counts = {k: len(self._data.get(k) or []) for k in self.PURGE_KEYS}
            counts["events"] = self._count_events_locked()
            if sum(counts.values()):
                self.take_snapshot(reason="清空全部记录前自动留存")
            for k in self.PURGE_KEYS:
                self._data[k] = []
            self._data["events"] = {}
            # E1：事件分片文件一并删除（缓存清空 + 磁盘清理，单个失败不影响整体）
            self._events_cache.clear()
            self._dirty_event_ids.clear()
            self._events_last_access.clear()
            self._events_retry_attempts = 0
            # 代际号自增：让此刻正在锁外写盘的 flush 在 replace 前发现"已被清空"并放弃
            self._events_purge_generation += 1
            if self._events_flush_timer is not None:
                self._events_flush_timer.cancel()
                self._events_flush_timer = None
            if self._events_retry_timer is not None:
                self._events_retry_timer.cancel()
                self._events_retry_timer = None
            try:
                names = os.listdir(self._events_dir)
            except OSError:
                names = []
            for fn in names:
                try:
                    (self._events_dir / fn).unlink()
                except OSError:
                    pass
            settings = self._data.get("settings")
            if isinstance(settings, dict):
                # 清掉记录后不能留一个悬空的"当前项目"
                settings["activeProjectId"] = ""
            self._data.setdefault("meta", {})["recordsPurgedAt"] = now_iso()
            self._flush(force=True)
            return counts

    # ---------- 设置 ----------
    def settings(self) -> dict[str, Any]:
        # 深拷贝隔离：浅拷贝会让 validationRules/schedule/pointLedger 等嵌套值成为活引用，
        # 调用方原地修改会绕过 _flush（读缓存不失效、不落盘），与 _list/_get 的隔离契约不一致。
        with self._lock:
            return json.loads(self._read_json("settings"))

    def patch_settings(self, patch: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            self._data["settings"].update(patch or {})
            self._flush()
            return dict(self._data["settings"])

    def update_schedule(self, fn: Callable[[dict[str, Any]], dict[str, Any]]) -> dict[str, Any]:
        """**锁内原子**地读-改-写 ``settings.schedule``（防调度器状态写回与设置 PATCH 互相覆盖）。

        调用方给出 ``fn(当前 schedule 的副本) -> 新 schedule``；整个过程在 ``_lock`` 内完成并落盘。
        ``fn`` 抛异常 ⇒ 不改动任何状态、原样上抛（供调用方做校验失败分支）。
        """
        with self._lock:
            cur = self._data["settings"].get("schedule")
            base = dict(cur) if isinstance(cur, dict) else {}
            new = fn(base)
            self._data["settings"]["schedule"] = new
            self._flush()
            return json.loads(json.dumps(new, ensure_ascii=False))

    # ---------- 通用集合 ----------
    # 【2026-10-15 性能 P1】读路径的深拷贝是**隔离契约**（调用方绝不能拿到活引用，
    # 见 _add 的注释），不能取消，但可以让"序列化"那一半只做一次：
    # 原来每次读都 `json.loads(json.dumps(...))`，其中 dumps 是纯重复劳动——
    # 同一份数据在两次读之间没变却重新序列化一遍。实测（100 任务 / 1.2 MB 库）：
    #   dumps 3.68ms + loads 2.96ms = 6.84ms/次，其中 54% 花在重复序列化上。
    # 现在缓存「键 → JSON 串」，由 `_flush()`（全库唯一写入口，见各 mutator）失效，
    # 读路径只剩 loads 一半。**每次仍返回全新对象**，隔离语义逐字不变。
    #
    # 失效口径：本模块所有对 `_data` 的写入（_add/_update/patch_settings/
    # delete_*/purge_records/_load/_migrate）**无一例外**都以 `_flush()` 收尾，
    # 故 _flush 是唯一失效点。超过 _READ_CACHE_MAX_BYTES 的大键不缓存，
    # 避免为省一次 dumps 而常驻一份同体积字符串。
    _READ_CACHE_MAX_BYTES = 8 * 1024 * 1024

    def _read_json(self, key: str) -> str:
        """取该键的 JSON 串（带缓存）；调用方须已持锁。

        ``key == _SNAPSHOT_KEY`` 表示「整个 _data」（``snapshot()`` 用），它是
        **虚拟键**，不在 ``_data`` 里，直接下标会 KeyError。
        """
        blob = self._read_cache.get(key)
        if blob is None:
            src = self._data if key == _SNAPSHOT_KEY else self._data[key]
            blob = json.dumps(src, ensure_ascii=False)
            if len(blob) <= self._READ_CACHE_MAX_BYTES:
                self._read_cache[key] = blob
        return blob

    def _list(self, key: str) -> list[dict[str, Any]]:
        with self._lock:
            return json.loads(self._read_json(key))

    def _get(self, key: str, item_id: str) -> dict[str, Any] | None:
        """取单条。**只深拷贝命中那一项**，不再为了找一条把整个集合拷一遍。

        原实现 `for it in self._list(key)` 会先深拷贝全表再线性查找：
        100 任务时单条查询 7.05ms（比全表拷贝还贵，因为拷完只用一个）。
        心跳快照（`_hb_snapshot`）、任务详情、状态轮询都走这里，是真实热点。
        语义不变：命中即返回**快照**（活引用会让后台线程反改调用方的对象）。
        """
        with self._lock:
            for it in self._data[key]:
                if it["id"] == item_id:
                    return json.loads(json.dumps(it, ensure_ascii=False))
        return None

    def _add(self, key: str, item: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            self._data[key].insert(0, item)
            self._flush()
            # 必须返回**快照**：返回活引用会让后台线程后续的 update 反向改掉
            # 调用方手里的"创建时"对象（曾导致 POST /tasks 返回 status=running，
            # 而不是 202 语义下的 queued）。
            return json.loads(json.dumps(item, ensure_ascii=False))

    def _update(self, key: str, item_id: str, patch: dict[str, Any],
                force: bool = False) -> dict[str, Any] | None:
        """force=True → 本次落盘带 fsync（E6：终态等不可丢转换专用，见 _flush）。"""
        with self._lock:
            for it in self._data[key]:
                if it["id"] == item_id:
                    old = dict(it)
                    it.update(patch)
                    try:
                        self._flush(force=force)
                    except Exception:
                        # 落盘失败 ⇒ 回滚内存并清读缓存：否则内存已改、磁盘未改、读缓存仍是旧值
                        # （task() 直读 _data、tasks() 走缓存 ⇒ 两个接口互相矛盾）
                        it.clear()
                        it.update(old)
                        self._read_cache.clear()
                        raise
                    return json.loads(json.dumps(it, ensure_ascii=False))
        return None

    # 领域快捷方法
    def projects(self) -> list[dict[str, Any]]:
        return self._list("projects")

    def project(self, pid: str) -> dict[str, Any] | None:
        return self._get("projects", pid)

    def datasets(self, project_id: str | None = None, status: str | None = None) -> list[dict[str, Any]]:
        items = self._list("datasets")
        if project_id:
            items = [d for d in items if d["projectId"] == project_id]
        if status:
            items = [d for d in items if d["status"] == status]
        return items

    def dataset(self, did: str) -> dict[str, Any] | None:
        return self._get("datasets", did)

    def create_dataset(self, **fields: Any) -> dict[str, Any]:
        item = {
            "id": "d-" + uuid.uuid4().hex[:8],
            "sizeMb": 0.0, "points": 0, "period": "",
            "missingColumns": 0, "unmatchedPoints": 0, "overLimit": 0,
            "status": "pending", "createdAt": now_iso(),
        }
        item.update(fields)
        return self._add("datasets", item)

    def update_dataset(self, did: str, patch: dict[str, Any]) -> dict[str, Any] | None:
        return self._update("datasets", did, patch)

    def update_datasets_bulk(self, patches: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
        """批量改写数据批次记录，**只落盘一次**，返回被改记录的快照（顺序同原表）。

        【§313 · 与 ``delete_datasets`` 同口径】``uploads/prune`` 这类维护动作会给
        N 条记录写同一个字段；逐条调 ``update_dataset`` 会让每条都触发一次
        ``_flush()``（全库 ``json.dumps`` + ``os.replace`` + 读缓存失效），成本随
        N 线性放大。这里在锁内一次性应用全部 patch，末尾只落盘一次。

        不存在的 id 静默跳过（与 ``_update`` 同语义）；空 patches 或无命中都
        **不落盘**（不制造无谓写）。返回深拷贝快照，与 ``_add`` / ``delete_datasets``
        一致 —— 返回活引用会让调用方拿到后台线程后续改写的对象。
        """
        if not patches:
            return []
        with self._lock:
            changed: list[dict[str, Any]] = []
            for it in self._data["datasets"]:
                patch = patches.get(it.get("id"))
                if patch:
                    it.update(patch)
                    changed.append(it)
            if not changed:
                return []
            self._flush()
            return json.loads(json.dumps(changed, ensure_ascii=False))

    def delete_dataset(self, did: str) -> dict[str, Any] | None:
        """删除单个数据批次（记录本身；上传文件由接口层按 storedPath 另行清理）。"""
        with self._lock:
            for i, it in enumerate(self._data["datasets"]):
                if it["id"] == did:
                    removed = self._data["datasets"].pop(i)
                    self._flush()
                    return removed
        return None

    def delete_datasets(self, ids: list[str]) -> list[dict[str, Any]]:
        """批量删除数据批次记录，**只落盘一次**，返回被删记录的快照（顺序同原表）。

        【W2-2】撤销窗口到期后走这里。与 ``delete_dataset`` 同口径：Store 只碰
        记录，上传件由接口层按 ``storedPath`` 清理（那里才掌握 UPLOAD_DIR 边界）。
        存在的 id 才会被删；重复 id 自然去重（按集合匹配）。
        """
        wanted = set(ids)
        if not wanted:
            return []
        with self._lock:
            keep: list[dict[str, Any]] = []
            removed: list[dict[str, Any]] = []
            for it in self._data["datasets"]:
                (removed if it.get("id") in wanted else keep).append(it)
            if not removed:
                return []
            self._data["datasets"] = keep
            self._flush()
            return json.loads(json.dumps(removed, ensure_ascii=False))

    def tasks(self) -> list[dict[str, Any]]:
        return self._list("tasks")

    def task(self, tid: str) -> dict[str, Any] | None:
        return self._get("tasks", tid)

    def create_task(self, **fields: Any) -> dict[str, Any]:
        item = {
            "id": "t-" + uuid.uuid4().hex[:8],
            "title": "未命名报表任务", "templateId": "", "status": "queued",
            "engine": "simulated", "progress": 0, "rounds": 1, "exportPdf": False,
            "simulated": True, "stageIndex": 0, "files": [],
            "createdAt": now_iso(), "startedAt": None, "finishedAt": None, "result": None,
        }
        item.update(fields)
        return self._add("tasks", item)

    def update_task(self, tid: str, patch: dict[str, Any],
                    force: bool = False) -> dict[str, Any] | None:
        """任务更新。终态（succeeded/failed/cancelled）与启动收敛请传 force=True
        —— 那 4 类写入丢了不可接受，走 fsync（E6）；进度/阶段等高频更新不 fsync。"""
        return self._update("tasks", tid, patch, force=force)

    def reports(self) -> list[dict[str, Any]]:
        return self._list("reports")

    def report(self, rid: str) -> dict[str, Any] | None:
        return self._get("reports", rid)

    def add_report(self, **fields: Any) -> dict[str, Any]:
        item = {"id": "r-" + uuid.uuid4().hex[:8], "status": "delivered",
                "deliveredAt": now_iso()}
        item.update(fields)
        return self._add("reports", item)

    # ---------- 任务事件（供 SSE 重放；E1 后为独立分片文件） ----------
    # 2026-10-06 验收对齐：与 TaskRuntime 的进程内窗口（600）一致——store 侧若保留
    # 更少，断线跨越窗口的 SSE 重连会丢 runtime 仍持有的至多 200 条进度事件。
    MAX_EVENTS = 600
    # 去抖合并窗（秒）：窗口内多条事件只落盘一次（E1①）。1s 内的 SSE 日志突发
    # （_RunLogTee 逐行转发 print）从「每行一次全量重写」变为「每秒每任务一次小文件写」。
    # 终态不进窗口：TaskRuntime._finish 收尾时调 flush_pending_events() 立即同步落盘。
    EVENT_FLUSH_DEBOUNCE_SECONDS = 1.0
    # 【P3-1 修复 2026-10-11】落盘失败后的**有界退避重试**：磁盘满 / 杀软占用这类
    # 故障常是暂时的，原实现失败即放弃且不再标脏，任务终态后这 600 条事件永远只在
    # 内存里。重试间隔固定（无墙钟 deadline 的确定性设计），次数上限封顶防线程风暴。
    EVENT_FLUSH_RETRY_SECONDS = 5.0
    EVENT_FLUSH_RETRY_MAX = 12
    _EVENT_ID_RE = re.compile(r"[A-Za-z0-9_\-]{1,64}")

    def _events_file(self, task_id: str) -> Path:
        """分片路径。任务 id 一律服务端生成（``t-``+hex），这里仍做白名单校验——
        分片路径由 id 拼出，绝不给调用方注入 ``../`` 的机会。"""
        if not task_id or not self._EVENT_ID_RE.fullmatch(task_id):
            raise ValueError("非法任务 id，拒绝事件分片读写：%r" % (task_id,))
        return self._events_dir / f"{task_id}.json"

    def _read_events_bucket(self, task_id: str) -> list[dict[str, Any]]:
        """读分片（锁内调用）。损坏/缺失一律空桶并留痕，绝不让历史坏文件挡住新事件。"""
        try:
            bucket = loads_strict(self._events_file(task_id).read_text(encoding="utf-8"))
            return bucket if isinstance(bucket, list) else []
        except FileNotFoundError:
            return []
        except (OSError, ValueError) as e:
            print(f"! 事件分片读取失败（task={task_id!r}，{e}）——按空桶继续（旧分片保留在磁盘）")
            return []

    def _write_events_bucket(self, task_id: str) -> None:
        """单任务分片原子替换（只写这一桶，与主库无关）。

        ⚠ 必须先在**锁内取快照副本**再序列化：本函数的调用方 `flush_pending_events`
        在锁外逐桶写盘（否则单次 flush 会长时间持有全局锁，挡住所有请求），
        而另一线程可能正 `append_event` 同一桶——直接 json.dumps 活列表是
        「边遍历边变更」的竞态（轻则撕裂快照、重则 RuntimeError）。

        【P2-a 修复 2026-10-11】临时文件名带 **pid + 线程 ident**，不再用固定的
        ``<tid>.tmp``。原实现下两个 flush 线程可并发处理同一桶（flusher1 取走脏
        集合尚未 replace，append 又把同桶标脏并被 flusher2 取走），两者写同一个
        临时文件并并发 ``os.replace`` ⇒ 内容交错时磁盘上是**半截 JSON**，而
        ``_read_events_bucket`` 对它的处理是**静默降级为空桶**（仅一行 print），
        该任务 600 条 SSE 重放历史一次性归零且不可恢复；另一方还可能 FileNotFound。
        加唯一后缀后各写各的临时文件，replace 仍是原子覆盖，语义不变。
        """
        path = self._events_file(task_id)
        with self._lock:
            bucket = list(self._events_cache.get(task_id, []))
            generation = self._events_purge_generation
        tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        try:
            tmp.write_text(json.dumps(bucket, ensure_ascii=False, allow_nan=False),
                      encoding="utf-8")
            with self._lock:
                if generation != self._events_purge_generation:
                    # 【P3-2 修复】取快照之后发生过 purge_records ⇒ 本桶已被判"清空"，
                    # 此时落盘等于把已清掉的业务数据写回磁盘。放弃本次替换。
                    raise _BucketPurged(task_id)
                # 校验与 replace 必须同锁完成：否则 purge 可在「校验通过 → replace」之间
                # 删光分片并代际自增，随后这里的 replace 把已清空的桶复活回磁盘。
                os.replace(tmp, path)
        except BaseException:
            # 写/替换失败时不留垃圾临时文件（下次写会再生成新的唯一名）
            try:
                tmp.unlink()
            except OSError:
                pass
            raise

    def append_event(self, task_id: str, ev: dict[str, Any]) -> None:
        """追加事件并**去抖落盘**（E1①）。

        事件先进进程内缓存（按任务分桶，懒加载自分片文件），标脏后交给 1s 合并窗；
        窗口到期由 daemon Timer 线程写盘。主库（store.json）自此**不含事件**。
        """
        with self._lock:
            bucket = self._events_cache.get(task_id)
            if bucket is None:
                bucket = self._read_events_bucket(task_id)
                self._events_cache[task_id] = bucket
            bucket.append(ev)
            if len(bucket) > self.MAX_EVENTS:
                del bucket[: len(bucket) - self.MAX_EVENTS]
            self._dirty_event_ids.add(task_id)
            self._events_last_access[task_id] = time.monotonic()
            if self._events_flush_timer is None:
                timer = threading.Timer(self.EVENT_FLUSH_DEBOUNCE_SECONDS,
                                        self._deferred_events_flush)
                timer.daemon = True
                self._events_flush_timer = timer
                timer.start()

    def _deferred_events_flush(self) -> None:
        """去抖窗口到期：同步写掉全部脏分片。失败留痕不重试（下次写入会再触发）。"""
        with self._lock:
            self._events_flush_timer = None
        self.flush_pending_events()

    def flush_pending_events(self) -> int:
        """立即同步落盘全部脏事件分片，返回成功写盘的分片数。

        调用方：去抖 Timer 到期（_deferred_events_flush）与 **任务终态**
        （TaskRuntime._finish 收尾时调用——终态事件绝不留在合并窗里过夜）。

        【2026-10-16 根因修复】**本函数可被并发调用**（去抖 Timer 线程与终态收尾
        可能同时进来）。原实现「取脏集合即清空 → 锁外写盘」，后到者会取到已被前者
        清空的集合而**空转返回 0**，此刻数据其实还没落盘 —— 调用方（`_finish`）
        据返回值认为「已落盘」，若进程随之退出，这至多 600 条事件静默丢失，
        E6「终态强制落盘」的承诺落空；测试侧则表现为偶发读到滞后文件（CI 假红）。
        现用 `_events_flush_lock` 把并发 flush **串行化**：后到者在前者写完之前
        不会取脏集合，故「返回即代表此前全部脏数据确已落盘」成为真语义。
        """
        with self._events_flush_lock:
            with self._lock:
                dirty = list(self._dirty_event_ids)
                self._dirty_event_ids.clear()
            written = 0
            for tid in dirty:
                try:
                    self._write_events_bucket(tid)
                    written += 1
                except _BucketPurged:
                    # 取快照后发生了 purge_records：该桶已被判"清空"，放弃写入是正确行为
                    # （既不算失败，也不重新标脏——否则等于把已清掉的记录写回磁盘）
                    continue
                except (OSError, ValueError) as e:
                    # 【P3-1 修复 2026-10-11】失败必须**重新标脏**，否则数据永远只活在内存：
                    # 原实现的注释写「后续事件/终态会再触发」，但任务已终态时
                    # ``_finish`` 已 flush 过并清脏，此后既无新事件也无新终态 ⇒ 这 600 条
                    # 事件在进程退出时静默丢失，E6「终态强制落盘」的承诺落空。
                    # 重新标脏后由有界退避重试线程兜底（磁盘满这类故障常是暂时的）。
                    print(f"! 事件分片落盘失败（task={tid!r}，{e}）——已重新标脏，进入退避重试")
                    with self._lock:
                        self._dirty_event_ids.add(tid)
                        self._schedule_events_retry_locked()
            if written:
                with self._lock:
                    # 本轮有分片成功落盘 ⇒ 之前的故障已恢复，重试计数归零
                    self._events_retry_attempts = 0
            return written

    def _schedule_events_retry_locked(self) -> None:
        """安排一次退避重试 flush（调用方须持 ``_lock``）。已在排程则不重复安排。"""
        if self._events_retry_timer is not None:
            return
        timer = threading.Timer(self.EVENT_FLUSH_RETRY_SECONDS, self._retry_events_flush)
        timer.daemon = True
        self._events_retry_timer = timer
        timer.start()

    def _retry_events_flush(self) -> None:
        """退避重试：把上次落盘失败的脏分片再写一次。连续失败达上限即停止重试，
        但**保持标脏**并在退出前由 ``flush_pending_events`` 的调用方再兜一次
        （宁可让调用方看到"未落盘"，也不静默宣告成功）。"""
        with self._lock:
            self._events_retry_timer = None
            self._events_retry_attempts += 1
            exhausted = self._events_retry_attempts >= self.EVENT_FLUSH_RETRY_MAX
        if exhausted:
            with self._lock:
                pending = len(self._dirty_event_ids)
            print(f"! 事件分片退避重试已达 {self.EVENT_FLUSH_RETRY_MAX} 次仍未成功"
                  f"（{pending} 个分片待落盘）——停止自动重试，数据仍在内存，"
                  "请检查磁盘空间/权限后重启服务")
            return
        self.flush_pending_events()
        with self._lock:
            if self._dirty_event_ids and not exhausted:
                self._schedule_events_retry_locked()

    def events(self, task_id: str) -> list[dict[str, Any]]:
        """读某任务的全部事件（缓存优先，懒加载分片文件；返回深拷贝快照）。"""
        with self._lock:
            bucket = self._events_cache.get(task_id)
            if bucket is None:
                bucket = self._read_events_bucket(task_id)
                self._events_cache[task_id] = bucket
            self._events_last_access[task_id] = time.monotonic()
            return json.loads(json.dumps(bucket, ensure_ascii=False))

    # ---------- O2（2026-10-11）：空闲事件桶卸载（内存卫生） ----------
    # 与 RuntimeRegistry 的终态运行时保留窗同量级：任务结束后详情页/SSE 重放
    # 还会读事件，超过空闲窗未访问的桶即可卸载——磁盘分片不动，读路径懒加载
    # 自动回装。接线点：TaskRuntime._finish（每个任务收尾时顺手清一轮）。
    EVENT_CACHE_IDLE_SECONDS = 600.0

    def prune_event_cache(self, idle_seconds: float | None = None) -> int:
        """卸载空闲超过阈值且**不脏**的事件桶，返回卸载数。纯内存卫生，绝不丢数据：
        只清缓存不清磁盘分片；脏桶（未落盘）永不清。"""
        limit = (float(idle_seconds) if idle_seconds is not None
                 else float(self.EVENT_CACHE_IDLE_SECONDS))
        now = time.monotonic()
        with self._lock:
            unloaded = 0
            for tid in list(self._events_cache.keys()):
                if tid in self._dirty_event_ids:
                    continue
                last = self._events_last_access.get(tid)
                if last is not None and (now - last) < limit:
                    continue
                self._events_cache.pop(tid, None)
                self._events_last_access.pop(tid, None)
                unloaded += 1
            return unloaded

    # ---------- 派生统计（供仪表盘，避免前端写死数字） ----------
    def stats(self) -> dict[str, Any]:
        with self._lock:
            datasets = self._data["datasets"]
            tasks = self._data["tasks"]
            projects = self._data["projects"]
            reports = self._data["reports"]
            over_limit = sum(int(d.get("overLimit") or 0) for d in datasets)
            pending = [d for d in datasets if d["status"] in ("pending", "failed")]
            running = [t for t in tasks if is_running(t["status"])]
            delivered = [r for r in reports if r["status"] == "delivered"]
            today = now_iso()[:10]
            return {
                "pendingDatasets": len(pending),
                "pendingToday": sum(1 for d in pending if (d.get("createdAt") or "").startswith(today)),
                "runningTasks": len(running),
                "deliveredThisWeek": len(delivered),
                "overLimit": over_limit,
                "monitoredProjects": len(projects),
                "totalDatasets": len(datasets),
                "validatedRatio": round(
                    sum(1 for d in datasets if d["status"] == "validated") / len(datasets) * 100, 1
                ) if datasets else 0.0,
            }
