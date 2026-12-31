"""极简 JSON 存储：项目 / 数据集 / 任务 / 报表 / 设置。

为什么不上数据库：本阶段目标是「打通前后端数据流并做接口验证」，用**单文件 JSON +
进程内锁 + 原子替换**足够，且零部署成本、可肉眼 diff。⚠ 2026-12-29 审阅订正：旧注释
「换 SQLite 调用方（api.py）无需改动」不成立（调用方已在 api/* 与 services/*）；若真迁移须按 store 方法面适配，当前不做。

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

import json
import os
import threading
import uuid
from pathlib import Path
from typing import Any, Callable

from . import config
from .event_store import EventStoreMixin
from .event_store import _BucketPurged as _BucketPurged
from .file_io import atomic_write_json, loads_strict
from .status_labels import is_running

# 2026-12-30 store 架构拆分：schema/初始状态与备份恢复分别搬到 store_schema.py /
# store_backup.py（纯搬移，行为不变）；这里显式再导出，保持既有 import 路径可见。
from .store_backup import StoreBackupMixin
from .store_bulk import delete_datasets as _delete_datasets
from .store_bulk import update_datasets_bulk as _update_datasets_bulk
from .store_schema import _DEFAULT_RULES as _DEFAULT_RULES
from .store_schema import SCHEMA_VERSION as SCHEMA_VERSION
from .store_schema import _empty as _empty
from .store_schema import now_iso as now_iso
from .store_seed import demo_seed as _demo_seed
from .store_seed import migrate_demo_out as migrate_demo_out

# 读缓存里代表"整个 _data"的那个虚拟键名（取真实键名不可能撞上）。
_SNAPSHOT_KEY = "\x00__all__"


class Store(EventStoreMixin, StoreBackupMixin):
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
        self._init_event_store()
        self._load()

    # ---------- 持久化 ----------
    def _base(self) -> dict[str, Any]:
        return _demo_seed() if self.demo else _empty()

    def _migrate_demo_out(self) -> bool:
        """把旧版演示数据从既有 store 清出（实现见 store_seed）。"""
        return migrate_demo_out(self._data)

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

    def delete_dataset(self, did: str) -> dict[str, Any] | None:
        """删除单个数据批次（记录本身；上传文件由接口层按 storedPath 另行清理）。"""
        with self._lock:
            for i, it in enumerate(self._data["datasets"]):
                if it["id"] == did:
                    removed = self._data["datasets"].pop(i)
                    self._flush()
                    return removed
        return None

    def update_datasets_bulk(self, patches: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
        """批量改写数据批次（单次落盘；实现见 store_bulk）。"""
        return _update_datasets_bulk(self, patches)

    def delete_datasets(self, ids: list[str]) -> list[dict[str, Any]]:
        """批量删除数据批次（单次落盘；实现见 store_bulk）。"""
        return _delete_datasets(self, ids)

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
