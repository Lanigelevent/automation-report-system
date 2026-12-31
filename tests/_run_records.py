# -*- coding: utf-8 -*-
"""逐套件运行结果的**落盘格式**（单一事实源）。

为什么要有这个模块
------------------
【2026-10-23 · F9】真机证据链要能回答「18 个真机套件真跑过吗、哪几个没过」
⇒ 需要两侧共用**同一份格式**：

* **写侧**：``tests/run_all_tests.py``（每跑完一个套件就攒一条，最后落盘）
* **读侧**：``tools/_write_e2e_evidence.py``（把逐套件结果汇进证据文件的 ``suites`` 摘要）

⚠ **两侧各写一份是同型病**：写侧就地拼 dict、读侧自己解析 ⇒
**改一处、漏一处不会有任何告警** ⇒ 这与 §86 轮 F3（COM 二维展平**两份逐字等价**实现）
是**一模一样**的形态 ⇒ 不该在同一轮里重演 ⇒ 现收敛到本模块，两侧都**委托**。

⚠ **为什么"落盘"这一半也必须有守卫**
-----------------------------------
F9 修的是「证据链看起来是绿的」（verdict 只看命令行字符串）。但如果
**写**那一半没有守卫 ⇒ 有人把落盘代码删掉 ⇒ 证据文件**照样生成**，
只是 ``suites`` 静默变成空 dict ⇒ **看起来还是绿的** ⇒
与 F9 要修的病**是同一种**。⇒ 故"真的落盘了、格式对、读得回来"必须被**直接测到**
（见 ``tests/test_run_records.py``）。
"""
from __future__ import annotations

import io
import json
import os
import time
import uuid
from typing import Any, Iterable, Sequence

#: 逐套件结果文件（**相对仓库根**）。
RUN_RECORDS_REL = os.path.join("logs", "e2e_run_records.json")

#: 真机批次的**归档副本**（**相对仓库根**）。
#:
#: 【2026-10-30 · F-3】为什么必须另存一份：``RUN_RECORDS_REL`` 是**每轮批次都覆写**
#: 的单一文件 —— 主套件重跑会把它写成 ``withE2E=false`` 的版本。正确顺序是
#: 「真机批次 → 写证据 → 再跑主套件」，但人一旦颠倒：写证据时读到的已是主套件的
#: 记录 ⇒ 「记录与本轮不符」⇒ ``suites`` 摘要被**置空** ⇒ 这一轮真机跑了哪些
#: 套件**永久丢失**（原文件已被覆写，无可恢复）。
#: ⇒ 写侧在真机批次落盘时**顺手归档**，读侧在实时记录对不上时回退归档副本。
#: 这样"先写证据还是先跑主套件"不再是证据链的单点故障。
RUN_RECORDS_ARCHIVE_REL = os.path.join("logs", "e2e_run_records.withE2E.json")

#: 仓库根（本模块在 ``tests/`` 下 ⇒ 上一级就是）。
_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

#: 单条 ``detail`` 的最大长度（落盘时截断，避免失败现场把文件撑爆）。
DETAIL_MAX = 400

#: 轮次身份的键名（**格式单一源**：写侧只在这里拼，读侧只在这里解析）。
IDENTITY_KEY = "identity"

#: 身份里允许出现的字段。**只认这三个**：多出来的键不解析，
#: 免得"写侧加了个字段、读侧以为自己在核它"。
IDENTITY_FIELDS = ("runId", "head", "startedAt")


def new_identity(head: str | None = None, *, now: str | None = None) -> dict:
    """构造一份**轮次身份**（§265 · TODO A-32②）。

    要治的病
    --------
    在 §265 之前，读侧判定「这份逐套件记录是不是本轮的」只有两条依据
    （``exitCode == rc`` 与 ``withE2E``）。**两次都是 rc=0 的真机批次**
    在这两条上一模一样 ⇒ 上一轮的记录可以原样冒充这一轮；
    更隐蔽的是「代码改了 ⇒ 又跑一批」——两批的 rc 都是 0，而归档里那份
    属于**旧代码**，读侧看不出来。

    ⇒ 身份三件（都取自**写侧当时的事实**，不是事后推断）：

    * ``runId`` —— 每批次唯一（时间戳 + PID + 随机尾）。同一秒内起两次也不撞；
    * ``head`` —— 批次开始时的 git HEAD（**全长**，比较时按前缀兼容短哈希）；
      拿不到 git（源码包 / CI 浅克隆）⇒ **不写这个键**，绝不编造；
    * ``startedAt`` —— 批次**开始**时刻（不是结束），供读侧查时间倒挂。

    ⚠ 三个键都是**可选写入**（``head`` 缺就少一个），读侧 :func:`read_identity`
      只认能读成字符串的，缺的键不补默认值 ⇒ 「没记」与「记了空串」不会混为一谈。
    """
    stamp = now or time.strftime("%Y-%m-%dT%H:%M:%S")
    ident = {
        "runId": "%s-%d-%s" % (time.strftime("%Y%m%dT%H%M%S"), os.getpid(),
                               uuid.uuid4().hex[:8]),
        "startedAt": stamp,
    }
    if head and str(head).strip():
        ident["head"] = str(head).strip()
    return ident


def read_identity(meta: dict | None) -> dict:
    """从整份记录元数据里解析**轮次身份**；旧格式（没有这个键）⇒ 空 dict。

    ⚠ 空 dict 的意思是「这批记录**证明不了**自己属于哪一轮」——
    调用方**不得**把它读成「身份一致」，也不得因此判红（那是历史格式，
    当时确实没记）。正确的处置是：退回旧判据 + **显式说明这一格靠不住**。
    """
    if not isinstance(meta, dict):
        return {}
    raw = meta.get(IDENTITY_KEY)
    if not isinstance(raw, dict):
        return {}
    out: dict = {}
    for key in IDENTITY_FIELDS:
        val = raw.get(key)
        if isinstance(val, str) and val.strip():
            out[key] = val.strip()
    return out


def same_head(left: str | None, right: str | None) -> bool:
    """两个 HEAD 是否指同一个提交（**前缀兼容**，大小写不敏感）。

    为什么要前缀兼容：写侧 `run_all_tests` 取的是全长哈希，而人/脚本在别处
    常写 7 位短哈希（`git log --oneline` 的样子）⇒ 若只认全等，
    「同一个提交」会被判成"两轮" ⇒ 判据自己造出假红（本仓 A24 那一族的病）。

    ⚠ 缺任意一侧 ⇒ ``False``（"比不了"**绝不等于**"一样"）；
    ⚠ 短于 7 位的一侧**不吃**前缀规则 —— 那是残缺数据、不是合法缩写，
      拿 3 个字符去比会把不相干的提交判成"同一个"。
    """
    if not left or not right:
        return False
    a, b = str(left).strip().lower(), str(right).strip().lower()
    if a == b:
        return True
    if min(len(a), len(b)) < 7:
        return False
    return a.startswith(b) or b.startswith(a)



def build_rows(results: Iterable[Sequence[Any]],
               run_records: Iterable[dict] | None = None) -> list[dict]:
    """把两类逐套件记录汇成**统一的行结构**。

    参数
    ----
    results:
        ``run_all_tests.py`` 里的 ``[(name, ok, detail, status), ...]``
        —— 每个**套件**一条（status 取 ``PASS`` / ``SKIPPED`` / ``FAIL``）。
    run_records:
        ``_RUN_RECORDS`` 里的 ``[{"name","rel","ok","status","counts"}, ...]``
        —— 带 pytest 计数明细的条目（同一套件的**另一视角**）。

    ⇒ 两类条目**都**保留：前者答"这个套件过没过"，后者答"它跑了多少条用例"。
    ⚠ 同名套件会出现两条（前者没有 counts，后者有）⇒ 这是**有意**的
    （不是重复落盘，而是两种粒度的证据）。
    """
    rows: list[dict] = []
    for item in results or ():
        try:
            name, ok, detail, status = item
        except (TypeError, ValueError):
            continue
        rows.append({"name": name, "ok": bool(ok), "status": status,
                     "detail": str(detail)[:DETAIL_MAX]})
    for rec in run_records or ():
        if not isinstance(rec, dict):
            continue
        rows.append({"name": rec.get("name"), "rel": rec.get("rel"),
                     "status": rec.get("status"), "counts": rec.get("counts")})
    return rows


def write_run_records(rows: list[dict], path: str,
                      *, timestamp: str | None = None,
                      exit_code: int | None = None,
                      with_e2e: bool | None = None,
                      partial: bool | None = None,
                      identity: dict | None = None) -> str:
    """把逐套件结果写成 JSON；返回写入的路径。

    ⚠ **写失败由调用方决定是否致命**（本仓的取证是**旁路**：
    证据写不出来不该让"测试跑没跑过"这件事变成不可判定 ⇒
    调用方通常只打印提示，不改判据）。

    ⚠ **必须带上本轮的身份**（``exitCode`` / ``withE2E``）：
    读侧要靠它**交叉核对**"这份逐套件记录是不是本轮产生的" ⇒
    否则"上一轮的记录"会被贴到"本轮的 rc"上 ⇒ 证据链**看起来是绿的**
    （这正是 F9 要修的病，见 ``tools/_write_e2e_evidence.py::check_records_consistency``）。

    【§237 · 台账 A-18 ②】两个新东西，都是为「批次跑到一半被砍也要有读数」服务的：

    * ``partial``：半程快照标记。``True`` 表示「这份是**进行中**的批次，还没算 rc」⇒
      读侧不该把它当"本轮已完成"。缺省不写这个键 ⇒ **旧格式逐字不变**（读侧无需改）。
    * **原子替换**：先写同目录的 ``.tmp`` 再 ``os.replace`` ⇒ 进程在任何一刻被杀，
      读者看到的要么是**上一份完整快照**、要么是**这一份完整快照**，
      **不会读到半截 JSON**（原来直接 ``open(..., "w")`` ⇒ 被杀时可能留半个文件）。

    【§265 · 台账 A-32②】``identity`` = 批次身份（:func:`new_identity` 产出）。
    **缺省不写这个键 ⇒ 旧格式逐字不变**（读侧与既有归档无需迁移）；
    传了就在顶层多一个 ``identity`` 子对象。它答的是原来答不了的那个问题：
    「这份记录属于**哪一次**批次」——``exitCode`` 只能答「哪一类结果」，
    而两次都是 rc=0 的批次在它上面完全重合。
    """
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    payload = {
        "timestamp": timestamp or time.strftime("%Y-%m-%dT%H:%M:%S"),
        "results": list(rows or []),
    }
    if exit_code is not None:
        payload["exitCode"] = int(exit_code)
    if with_e2e is not None:
        payload["withE2E"] = bool(with_e2e)
    if partial is not None:
        payload["partial"] = bool(partial)
    if identity:
        payload[IDENTITY_KEY] = dict(identity)
    tmp = os.path.abspath(path) + ".tmp"
    with io.open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    os.replace(tmp, path)
    return path


def archive_run_records(src: str | None = None, dst: str | None = None) -> str | None:
    """把一份**真机批次**的逐套件记录另存为归档副本；成功返回目标路径，失败 None。

    只在 ``withE2E=true`` 的批次落盘后调用（由写侧 ``run_all_tests`` 决定）；
    本函数**不判定**"该不该归档"（避免两处各写一份判定）。

    ⚠ 归档失败是**旁路失败**：返回 None，不抛错 —— 取证不该打断测试批次本身。
    ⚠ 写入时补 ``archivedAt`` / ``archivedFrom``：读侧看到归档副本时能答
      "它是从哪份文件、什么时候存的"（否则一堆同名 JSON 无法互相区分）。
    """
    s = src or os.path.join(_ROOT, RUN_RECORDS_REL)
    d = dst or os.path.join(_ROOT, RUN_RECORDS_ARCHIVE_REL)
    try:
        with io.open(s, encoding="utf-8") as fh:
            data = json.load(fh)
        if not isinstance(data, dict):
            return None
        data["archivedAt"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        data["archivedFrom"] = os.path.basename(s)
        parent = os.path.dirname(os.path.abspath(d))
        if parent:
            os.makedirs(parent, exist_ok=True)
        with io.open(d, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
        return d
    except (OSError, ValueError):
        return None


def _read_json(path: str) -> Any:
    """读一个 JSON 文件；读不到 / 解析失败 ⇒ 返回 ``None``（不抛错）。"""
    try:
        with io.open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def read_run_meta(path: str | None = None) -> dict:
    """读回逐套件记录的**整份元数据**（含 ``exitCode`` / ``withE2E``）。

    ⚠ 读不到 ⇒ 返回空 dict（**不编造、不抛错**）。
    ⚠ 与 :func:`read_run_records` 的区别：那个只给行，这个给**身份**
    （读侧靠它判断"这份记录是不是本轮的"）。
    """
    p = path or os.path.join(_ROOT, RUN_RECORDS_REL)
    data = _read_json(p)
    return data if isinstance(data, dict) else {}


def read_run_records(path: str | None = None) -> list[dict]:
    """读回逐套件结果；**读不到就返回空列表**（不编造、不抛错）。

    ⚠ 返回空列表时，调用方**不得**把它读成"全部通过"——
    证据文件的 ``suites`` 会是空 dict ⇒ 一眼能看出"这轮没有逐套件记录"。
    ⚠ 两种载荷都认：``{"results": [...]}``（写侧产出的形状）与裸数组。
    """
    p = path or os.path.join(_ROOT, RUN_RECORDS_REL)
    data = _read_json(p)
    if isinstance(data, dict):
        rows = data.get("results")
        return [r for r in (rows or []) if isinstance(r, dict)]
    if isinstance(data, list):
        return [r for r in data if isinstance(r, dict)]
    return []


def summarize_run_records(rows: list[dict]) -> dict:
    """把逐套件结果汇成**可审计**的摘要（总数 / 通过 / 失败清单 / 跳过清单）。

    ⚠ 判据用**大写比较**（``status`` 在不同来源里大小写可能不一致）
    ⇒ 避免 ``"fail"`` 被当成"没失败" ⇒ **失败被静默放过**。
    """
    def _st(row: dict) -> str:
        return str(row.get("status") or "").strip().upper()

    def _name(row: dict) -> str:
        return row.get("name") or row.get("rel") or "?"

    failed = [_name(r) for r in rows if _st(r) == "FAIL"]
    skipped = [_name(r) for r in rows if _st(r) == "SKIPPED"]
    passed = [r for r in rows if _st(r) == "PASS"]
    return {"total": len(rows), "passed": len(passed),
            "failed": failed, "skipped": skipped}


def unique_suite_count(rows: list[dict]) -> int:
    """去重后的独立套件数（QA-09：records 里 results/counts 两粒度同名各占一行）。

    单列函数而不并入 ``summarize_run_records``：后者与**已落盘证据**的 ``suites``
    做逐键复现比对（``_verify_evidence_reconciliation`` 第四腿），改返回键会让
    旧凭据假红。
    """
    return len({str(r.get("name") or r.get("rel") or "?") for r in rows})
