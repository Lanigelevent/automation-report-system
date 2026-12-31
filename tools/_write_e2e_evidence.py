#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""真机 E2E 证据留存 + **跳过必须已登记**（B6，2026-07-20 交付评审）。

问题
----
2026-07-20 实测：夜间真机轮次撞上人工占用的 WPS 时，CI 只发一条
``::warning::`` 就把本轮 E2E 跳掉，**job 仍然绿** ⇒
「本轮没有真机证据」这件事在**门禁结论里完全看不出来**；
而且全仓没有任何地方留存"这一轮到底跑没跑真机"的记录。

⇒ 本工具做两件事：

1. **写机器可读证据**（``logs/e2e_evidence.json`` + 打进 job 日志）：
   结论 / 时刻 / 事件类型 / 探针结果 / 实际跑的参数 / 退出码。
2. **跳过必须已登记且未到期**：E2E 被跳过时，逐条查 ``tests/_skip_declared.py``
   的 ``E2E_SKIP_DECLARED``；缺登记 / 字段不全 / 非环境原因 / **已过期**
   ⇒ **判红**（退出码 1）。

   ⚠ 为什么"跳过也判红"：本仓铁律是「环境缺失要显式 SKIP（退出码 2）并说明，
   不得当『通过』」；而 T14c 进一步要求跳过**必须有四要素凭据**（reason / who /
   compensation / when）且**到期即失效** —— 凭据的全部意义就是"到期有人补跑"。
   没有凭据的跳过 = 覆盖缺口被沉默 ⇒ 那是本仓反复吃亏的形态。

用法
----
::

    web/backend/.venv/Scripts/python.exe tools/_write_e2e_evidence.py \
        --rc 0 --args="--with-e2e --with-pack" --event schedule
    web/backend/.venv/Scripts/python.exe tools/_write_e2e_evidence.py --selftest

⚠ **`--args` 一律用 `=` 形态**（§165 轮 A-6）：值本身以 `-` 开头，argparse 只在值**含空格**时才
特判成"值"。所以 `--args "--with-e2e --with-pack"`（本地两个参数）恰好能过，而 CI 夜间 PACK-only
那一支给的是单颗 `--with-pack` ⇒ 空格形态直接被拒成 `expected one argument`（rc=2，`run 1783`
实测）。`=` 形态两种值都成立 ⇒ 别再抄空格形态。判据：`tools/_verify_ci_forms.py` 判据⑧
+ 本文件 `--selftest` 的 ⑩ 格（真调用两条：`=` 必须读回值、空格形态必须被拒）。

退出码：0 = 已写证据（跑过或跳过但**凭据合格**）；1 = 跳过未登记/已过期；2 = 环境缺失。
"""
from __future__ import annotations

import argparse
import contextlib
import datetime as _dt
import io
import json
import os
import subprocess
import sys
from pathlib import Path

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
sys.path.insert(0, os.path.join(_ROOT, "tests"))
sys.path.insert(0, _HERE)

# 控制台编码兜底（2026-10-23）：中文 Windows 控制台默认 cp936，
# 打印 "✓/⇒" 这类字符会 UnicodeEncodeError ⇒ **工具自己崩在打印上**
# （实测：`--selftest` 走到最后一行汇总时崩，退出码 1，
#   看起来像"判据失败"，实则是编码问题）。
# 只把"无法编码"降级为替换符（**不改编码本身**，中文仍可读）。
try:
    for _st in (sys.stdout, sys.stderr):
        getattr(_st, "reconfigure", lambda **_k: None)(errors="replace")
except Exception:  # noqa: BLE001 - 启动期兜底，失败不影响脚本本身
    pass

EVIDENCE_REL = os.path.join("logs", "e2e_evidence.json")


def git_state(root: str | None = None) -> dict:
    """取当前**代码状态**（HEAD 提交 + 工作树是否干净）。

    为什么证据必须带它（2026-10-23 实测事故）
    -----------------------------------------
    另一个会话正在**并发改本仓库** ⇒ 真机批次跑到一半时，某个真机套件的文件
    正处于**半成品状态**（用了还没导入的符号）⇒ 套件判红 ⇒
    看起来像"产品缺陷"，实际是**并发编辑的瞬时产物**（单跑即绿）。

    ⇒ 若证据文件只记 ``rc`` 与逐套件摘要，就**答不了"这轮跑的是哪份代码"**
    ⇒ 审计无从下手 ⇒ 这正是本工具要根治的那类"证据说不清"。

    ⇒ 故证据必须带：**HEAD 提交号** + **工作树是否干净** + **脏文件清单**。
    ⇒ 读证据的人一眼能判断："这轮的结果**能不能从某个提交复现**"。

    ⚠ 拿不到 git（源码包、CI 镜像等）⇒ 返回空 dict（**不编造**），
      且**不**因此报问题（那是环境差异，不是证据造假）。
    """
    r = root or _ROOT
    out: dict = {}
    try:
        cp = subprocess.run(["git", "rev-parse", "HEAD"], cwd=r,
                            capture_output=True, text=True,
                            encoding="utf-8", errors="replace", timeout=30)
        if cp.returncode == 0 and (cp.stdout or "").strip():
            out["head"] = (cp.stdout or "").strip()
    except (OSError, subprocess.SubprocessError):
        return {}
    try:
        cp = subprocess.run(["git", "status", "--porcelain"], cwd=r,
                            capture_output=True, text=True,
                            encoding="utf-8", errors="replace", timeout=60)
        if cp.returncode == 0:
            lines = [ln for ln in (cp.stdout or "").splitlines() if ln.strip()]
            out["dirty"] = bool(lines)
            out["dirtyCount"] = len(lines)
            out["dirtyPaths"] = [ln[3:].strip() for ln in lines[:20]]
    except (OSError, subprocess.SubprocessError):
        pass
    return out



def _load_e2e_table():
    """取 E2E 组的跳过凭据表（缺表 ⇒ 视为"无凭据"）。"""
    try:
        from _skip_declared import E2E_SKIP_DECLARED
        return E2E_SKIP_DECLARED
    except Exception:  # noqa: BLE001 — 拿不到表 ⇒ 按"无凭据"处理（不假绿）
        return {}


def check_skip_credential(registry=None, now=None) -> list[str]:
    """E2E 整组被跳过时，检查它的跳过凭据。返回问题列表（空 = 合格）。"""
    from _skip_declared import skip_declared_verdict
    table = _load_e2e_table() if registry is None else registry
    # 复用同一套四要素/环境原因/到期判定（不另写一份 —— 那是本仓的明令禁止）
    verdict, why = skip_declared_verdict("E2E", now=now, registry=table)
    if verdict == "SKIPPED":
        return []
    if verdict == "NONE":
        return ["真机 E2E 本轮**被跳过**，但 `tests/_skip_declared.py::E2E_SKIP_DECLARED` "
                "里**没有登记**跳过凭据 ⇒ 按『未覆盖』计，**不得判绿**。"
                "（登记四要素：reason / who / compensation / when；reason 须为环境类）"]
    return ["真机 E2E 本轮**被跳过**，但跳过凭据**不合格**：%s" % why]


def read_evidence(path: str | None = None) -> dict:
    """读回证据文件（不存在 / 坏文件 ⇒ 空 dict）。"""
    p = path or os.path.join(_ROOT, EVIDENCE_REL)
    try:
        with open(p, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


#: verdict 的四个取值（**互斥**，不折叠成布尔 —— 布尔会让"失败"混进"通过"）：
#: · ``EXECUTED`` —— 跑了**且**全部通过（rc=0，且没有任何套件被跳过）
#: · ``EXECUTED-PARTIAL`` —— 跑了、rc=0，但**有套件被跳过**（SKIPPED 自带四要素凭据只说明
#:   "为什么没跑"，不说明"跑过"）⇒ **不得**读成全绿，发版闸门按设计拒收
#: · ``EXECUTED-FAILED`` —— 跑了**但有失败**（rc≠0）⇒ **不得**被读成"通过"
#: · ``SKIPPED`` —— 本轮**没有**真机 E2E 证据
VERDICT_PASS = "EXECUTED"
VERDICT_PARTIAL = "EXECUTED-PARTIAL"
VERDICT_FAIL = "EXECUTED-FAILED"
VERDICT_SKIP = "SKIPPED"

# 逐套件结果的**格式单一事实源**（写侧 = tests/run_all_tests.py，读侧 = 本文件）。
# ⚠ 两侧各写一份 ⇒ 改一处漏一处没有告警（§86 轮 F3「COM 展平双份实现」同型教训）。
# ⚠ 这里**硬导入**（不给回退）：缺了它就是仓库坏了 ⇒ 应当**响亮地崩**，
#    而不是静默产出空的 ``suites``（那正是 F9 要修的"看起来是绿的"）。
from _run_records import (  # noqa: E402
    RUN_RECORDS_ARCHIVE_REL,
    archive_run_records,
    read_identity,
    read_run_meta,
    read_run_records,
    same_head,
    summarize_run_records,
    unique_suite_count,
)


def live_records_path() -> str:
    """实时逐套件记录路径（放在函数里：测试可 monkeypatch，不碰真实 logs/）。"""
    return os.path.join(_ROOT, os.path.join("logs", "e2e_run_records.json"))


def archive_records_path() -> str:
    """真机批次归档副本路径（同上，函数化以便测试替换）。"""
    return os.path.join(_ROOT, RUN_RECORDS_ARCHIVE_REL)


def resolve_run_records(*, rc: int, args: str,
                        run_meta: dict | None = None,
                        run_records: list[dict] | None = None,
                        expect_head: str | None = None,
                        not_after: str | None = None
                        ) -> tuple[dict, list[dict], list[str], str]:
    """选出**本轮可信**的逐套件记录。

    返回 ``(meta, rows, issues, source)``：

    * ``source="explicit"`` —— 调用方直接给了数据（自检 / 合成用例）；
    * ``source="live"``     —— 实时记录 ``logs/e2e_run_records.json``；
    * ``source="archive"``  —— 实时记录**与本轮对不上**，回退到归档副本
      ``logs/e2e_run_records.withE2E.json``；
    * ``source="partial"``  —— 实时记录是**半程快照**（``partial=true``，批次没跑完）
      ⇒ **不属于任何一轮**：不采信、也**不回退归档**（上一轮的归档
      冒充本轮 = 静默假绿）。调用方拿它报**第三态**（判不了）。
      【§262 · A-32③】

    【2026-10-30 · F-3】为什么需要归档回退（§134 实测顺序颠倒）
    ----------------------------------------------------------
    正确顺序是「真机批次 → 写证据 → 再跑主套件」。一旦颠倒：主套件把实时记录
    覆写成 ``withE2E=false`` ⇒ 证据工具判"记录与本轮不符" ⇒ ``suites`` 被置空
    ⇒ **这一轮真机跑了哪些套件永久丢失**（实时文件已被覆写，无法恢复）。
    ⇒ 写侧在真机批次落盘时另存归档；这里在实时记录不可信时回退它。
    ⚠ 回退**仍必须过同一套一致性判据**（exitCode == rc 且不是 withE2E=false）：
      归档不是"免检金牌"—— 上一轮的归档照样不能冒充本轮。
    """
    if run_meta is not None or run_records is not None:
        meta = run_meta or {}
        rows = run_records if run_records is not None else read_run_records()
        return (meta, rows,
                check_records_consistency(meta, rc=rc, args=args,
                                          expect_head=expect_head,
                                          not_after=not_after), "explicit")

    live, arch = live_records_path(), archive_records_path()
    meta = read_run_meta(live)
    rows = read_run_records(live)
    if meta.get("partial") is True:
        # 【§262 · A-32③】半程快照（§237 的逐套件原子落盘）= **批次没跑完**
        # ⇒ 它不属于任何一轮。既不采信（拿 22 条半程计数当「本轮摘要」是假读数），
        # 也**不回退归档**（上一轮的归档冒充本轮 = F-3 docstring 自己警告的「静默假绿」）；
        # 交给调用方报第三态（issues 为空，由 source 承载）。
        return meta, [], [], "partial"
    issues = check_records_consistency(meta, rc=rc, args=args,
                                       expect_head=expect_head,
                                       not_after=not_after)
    executed = "--with-e2e" in (args or "")
    if executed and issues:
        a_meta = read_run_meta(arch)
        a_rows = read_run_records(arch)
        a_issues = check_records_consistency(a_meta, rc=rc, args=args,
                                             expect_head=expect_head,
                                             not_after=not_after)
        if a_meta and a_rows and not a_issues:
            return a_meta, a_rows, [], "archive"
    return meta, rows, issues, "live"


def _parse_ts(value) -> "_dt.datetime | None":
    """把身份里的 ISO 时刻解析成 datetime；解析不了 ⇒ None（**不猜**）。"""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return _dt.datetime.fromisoformat(value.strip())
    except ValueError:
        return None


def check_records_consistency(meta: dict, *, rc: int, args: str,
                              expect_head: str | None = None,
                              not_after: str | None = None) -> list[str]:
    """交叉核对**逐套件记录**与本轮 ``rc`` / 参数 / 身份；返回问题清单（空 = 一致）。

    为什么必须有这一步（2026-10-23 · F9 的**第二层**）
    ----------------------------------------------
    F9 让证据文件带上"逐套件结果"（答「18 个真机套件真跑过吗、哪几个没过」）。
    但**逐套件记录是跑者写下的** ⇒ **批次中途崩掉时它压根不会被更新**
    ⇒ 读侧若不核对，就会把**上一轮**的记录（"123 套件全过"）贴到**本轮**的 rc 上
    ⇒ 证据链**看起来是绿的** ⇒ **与 F9 要修的病是同一种**。

    ⇒ 判据（五条，都是**能证伪**的，不是"看起来像"）：

    ① **记录的 exitCode 必须等于本轮 rc** —— 不等 ⇒ 记录来自另一轮 ⇒ 不采信；
    ② **命令行要求 ``--with-e2e`` 时，记录必须也在跑真机**（``withE2E=true``）
       —— 不等 ⇒ 记录与本轮不符 ⇒ 不采信。
    ③ **要求跑真机却没有任何记录** ⇒ 无法证明真跑过 ⇒ 报问题。
    ④ 【§265 · A-32②】**记录自称的 HEAD 必须就是这一侧的 HEAD** ——
       ① ② 只能区分"结果类别"：**两次都是 rc=0 的批次在上面完全重合**，
       而「改了代码又跑一批」正是最需要分辨的场合（旧代码的记录给新代码背书）。
       任一侧缺（记录是旧格式 / 本侧拿不到 git）⇒ **不判红**（那是"比不了"，
       不是"不一致"），但调用方必须把这件事说出来（见 ``resolve_run_records`` 的说明）。
    ⑤ 【§265 · A-32②】**记录的开始时刻不得晚于凭据写入时刻** ——
       时间倒挂说明这份记录根本不可能是"当初写到凭据里那份"。

    ⚠ 返回**问题清单**而不是布尔：调用方要能**指名道姓**说清差在哪
    （"记录 exitCode=0 ≠ 本轮 rc=1" 与 "根本没有记录" 是两回事）。
    """
    problems: list[str] = []
    executed = "--with-e2e" in (args or "")
    if not meta:
        if executed:
            problems.append(
                "本轮真机 E2E **没有留下逐套件记录**（logs/e2e_run_records.json "
                "缺失或读不出）⇒ 无法证明真机套件真跑过")
        return problems
    rec_rc = meta.get("exitCode")
    if rec_rc is not None:
        try:
            same = int(rec_rc) == int(rc)
        except (TypeError, ValueError):
            same = False
        if not same:
            problems.append(
                "逐套件记录来自**另一轮**（记录 exitCode=%s ≠ 本轮 rc=%s）"
                "⇒ 该摘要**不予采信**" % (rec_rc, rc))
    rec_e2e = meta.get("withE2E")
    if executed and rec_e2e is False:
        problems.append(
            "逐套件记录显示本轮**没有**真机套件（withE2E=false），"
            "但命令行要求 --with-e2e ⇒ 记录与本轮不符")
    # ---- ④ / ⑤ 轮次身份（§265 · A-32②）----
    ident = read_identity(meta)
    rec_head, want_head = ident.get("head"), (expect_head or "").strip() or None
    if rec_head and want_head and not same_head(rec_head, want_head):
        problems.append(
            "逐套件记录自称在 HEAD %s 产生，而这一侧是 %s ⇒ 记录来自**另一份代码**"
            "（改了代码却没重跑真机批次？）⇒ 该摘要**不予采信**"
            % (rec_head[:12], want_head[:12]))
    rec_start, deadline = _parse_ts(ident.get("startedAt")), _parse_ts(not_after)
    if rec_start and deadline and rec_start > deadline:
        problems.append(
            "逐套件记录的批次开始时刻 %s **晚于**本凭据写入时刻 %s ⇒ 时间倒挂"
            "⇒ 这份记录不可能是当初那份"
            % (ident.get("startedAt"), not_after))
    return problems


#: 交付 exe 在 `dist/` 顶层的**固定名**（与 `tools/_verify_dist_hygiene.py` 同一口径：
#: 顶层只允许"交付 exe + 同构建号安装器 + archive/"，exe 文件名**不带**构建号，
#: 构建号在它的版本资源里 ⇒ 所以这里按名字定位、按版本资源对账。
DELIVERY_EXE = "监测数据自动添加工具.exe"


def dist_snapshot(root: str = _ROOT) -> dict:
    """写凭据**那一刻**的产物快照（A-10 三方对账的第一条腿）。

    三条读数：交付 exe 的 `FileVersion`（用 `tools/release.py::_exe_file_version` 这同一个
    读取源，不另写一份 PE 解析）‖ 它的 sha256（用 `tools/_gen_release_artifacts.sha256_file`，
    与 SBOM / SHA256SUMS 同一把尺子）‖ `docs/release/` 里**版本号最大**的发布说明。

    ⚠ `releaseNote` 走 ``_lib.latest_release_note``（**单一实现**：按版本号数值段比，不比字典序）。
      此前这里自己写了一份 ``sorted(glob(...))[-1]`` ⇒ 字典序把 ``2026.9.6.1452`` 排在
      ``2026.11.7.1831`` 之后 ⇒ 凭据里那个字段长期是 9 月那份，而它**没有读者**，错得完全静默
      （§266 轮修；详见 `_lib.latest_release_note` 的 docstring）。
    ⚠ 读不到就 **留 None + 写明原因**，绝不编造：干净检出（没构建过）是合法状态，
      对账守卫据此走**显式 SKIP**（铁律②），而不是当成"对得上"。
    ⚠ `releaseNote` 在 exe 存在性判断**之前**算：它是"当时最新那份说明"，与 exe 在不在无关
      （原来放在早返回之后 ⇒ 没构建过的检出连这个字段都不写，测试也无从覆盖）。
    """
    out: dict = {"exe": None, "build": None, "sha256": None, "releaseNote": None,
                 "at": _dt.datetime.now().isoformat(timespec="seconds"), "reason": ""}
    import _lib  # 同目录（`tools/`）；`sys.path` 已由本文件头部 insert
    _note = _lib.latest_release_note(root)
    out["releaseNote"] = _note  # None 是"一份都没有"，调用方读得到这个第三态
    exe = os.path.join(root, "dist", DELIVERY_EXE)
    if not os.path.isfile(exe):
        out["reason"] = ("dist 里没有交付 exe（%s）⇒ 本机尚未构建，本轮凭据**不带**产物快照"
                         % DELIVERY_EXE)
        return out
    out["exe"] = "dist/" + DELIVERY_EXE
    try:
        import release as _rel
        # 用带原因的读法（§509）：缺 pywin32 与「资源缺失」必须分开说，
        # 否则会像 §507 那样把「解释器不对」写成「产物有问题」，白查一圈。
        _ver, _why = _rel.exe_file_version(exe)
        out["build"] = _ver or None
        if not _ver:
            out["reason"] = _why or "读不到 exe 的 FileVersion（原因未明）"
    except Exception as exc:  # noqa: BLE001 - 读不到就是读不到，交对账守卫按缺信息处理
        out["reason"] = "读 exe 版本失败：%s: %s" % (type(exc).__name__, str(exc)[:120])
    try:
        from _gen_release_artifacts import sha256_file
        out["sha256"] = sha256_file(exe)
    except Exception as exc:  # noqa: BLE001
        _why = "算 sha256 失败：%s: %s" % (type(exc).__name__, str(exc)[:120])
        out["reason"] = (out["reason"] + " ‖ " + _why) if out["reason"] else _why
    return out


def write_evidence(*, rc: int, args: str, event: str, verdict: str,
                   out_path: str | None = None,
                   run_records: list[dict] | None = None,
                   run_meta: dict | None = None,
                   code: dict | None = None) -> str:
    """写机器可读证据；返回写入的路径。

    ⚠ ``run_meta`` = 逐套件记录的**元数据**（含 ``exitCode`` / ``withE2E``）。
    读侧据此**交叉核对**"这份记录是不是本轮产生的" ⇒ 不一致 ⇒ **不采信该摘要**
    （否则"上一轮全过"的记录会被贴到"本轮失败"的 rc 上 ⇒ 证据链看起来是绿的）。

    【§265 · A-32②】三处连带，都是"绑轮次身份"那一半：

    * ``code`` 可由调用方传入（``evaluate`` 已经取过一次 git）⇒ 免得同一轮里
      取两次、也免得两处取值不一致；
    * 解析记录时把 ``code["head"]`` 与**写入时刻**一起交下去 ⇒ 记录若自称
      在别的 HEAD 上产生、或开始时刻晚于此刻，就在这一步被判出来；
    * 凭据落 ``recordsIdentity``（从被采信那份记录抄来的 runId / head / startedAt）
      ⇒ 事后对账靠它答「凭据引用的到底是哪一次批次」，而不是靠 rc 猜。
      记录没有身份（旧格式）⇒ **不写这个键**（凭据格式也保持旧样子）。
    """
    path = out_path or os.path.join(_ROOT, EVIDENCE_REL)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    code = code if code is not None else git_state()
    stamp = _dt.datetime.now()
    # 【2026-10-30 · F-3】实时记录可信 ⇒ 顺手归档（等价于"写前归档"）；
    # 实时记录不可信 ⇒ 回退归档副本（顺序颠倒也能拿到上一份真机记录）。
    meta, rows, issues, records_source = resolve_run_records(
        rc=rc, args=args, run_meta=run_meta, run_records=run_records,
        expect_head=code.get("head"),
        not_after=stamp.isoformat(timespec="seconds"))
    executed = "--with-e2e" in (args or "")
    # 【§368 · 路线图 S5 / 手册 T04】**SKIPPED 套件不得被记成 EXECUTED**。
    #   自带四要素凭据只说明"为什么没跑"（环境类 + 补偿动作），**不说明跑过**；
    #   一旦写成 EXECUTED，事后读凭据的人会以为这一批全绿（§333 留下的那条副作用）。
    #   只在「记录了且可信」时降级（rows 非空、issues 空）——读不到就不猜，
    #   由既有的 ``suitesNote`` 如实说"摘要未采信"，绝不用猜测替代证据。
    skipped_suites: list[str] = []
    if executed and int(rc) == 0 and rows and not issues:
        skipped_suites = [str((r or {}).get("name") or (r or {}).get("rel") or "?")
                          for r in rows
                          if str((r or {}).get("status") or "").strip().upper() == "SKIPPED"]
    if skipped_suites and verdict == VERDICT_PASS:
        verdict = VERDICT_PARTIAL
    if executed and records_source == "live" and rows and not issues \
            and meta.get("withE2E") is True:
        # 归档失败返回 None（旁路），不得影响证据写入
        archive_run_records(src=live_records_path(), dst=archive_records_path())
    data = {
        "timestamp": stamp.isoformat(timespec="seconds"),
        "event": event,
        "args": args,
        "exitCode": rc,
        "verdict": verdict,
        "wpsE2EExecuted": executed,
        # 【2026-10-23】**代码状态**：这轮真机跑的到底是哪份代码。
        #   ⇒ 答"这轮的结果能不能从某个提交复现"（并发编辑事故的必备信息）。
        "git": code,
        # 【§183 · TODO A-10】**产物快照**：这份凭据到底在给哪一份字节背书。
        #   没有这一段时，"旧凭据给新 exe 背书"在结构上**无法被发现**（只有 head 与 rc，
        #   而 head 之后还能再走 docs 提交、dist 也能被重新构建）。
        "dist": dist_snapshot(_ROOT),
        # 【2026-10-23 · F9】逐套件结果摘要：**证据链要能回答"跑了哪些、哪几个没过"**。
        # ⚠ 读不到逐套件记录时为空 dict（**不编造**）⇒ 证据文件仍诚实。
        # ⚠ 与本轮 rc **对不上**时 ⇒ 摘要**不予采信**（空 dict）+ 写明原因
        #    ⇒ 绝不让"上一轮的全绿"冒充"本轮的全绿"。
        # ⚠ **本轮没跑真机**（SKIPPED）⇒ 一律**不挂**摘要
        #    ⇒ 否则"上一轮的全绿摘要"会挂在"本轮没跑"的证据上（同一类病）。
        "suites": (summarize_run_records(rows)
                   if (rows and not issues and executed) else {}),
        "note": "本文件是**夜间/手动真机轮次的证据**；"
                "『SKIPPED』表示本轮**没有**真机 E2E 证据（绝不可读成『通过』）；"
                "『EXECUTED-PARTIAL』表示跑了但有套件被跳过（**不是全绿**）；"
                "『EXECUTED-FAILED』表示**跑了但有失败**（同样不得读成『通过』）。",
    }
    if rows and not issues and executed:
        # QA-09：total 是行数（results+counts 双粒度）⇒ 另给去重后的独立套件数
        data["uniqueSuites"] = unique_suite_count(rows)
    if skipped_suites:
        # 把"哪些套件没跑"直接落进凭据：读凭据的人不必再回去翻逐套件记录。
        data["skippedSuites"] = skipped_suites
    _ident = read_identity(meta)
    if _ident:
        # 【§265 · A-32②】被采信那份记录的**批次身份**抄进凭据：事后对账才能答
        #   「凭据引用的到底是哪一次批次」。记录没有身份（旧格式）⇒ 不写这个键。
        data["recordsIdentity"] = _ident
    if records_source == "archive":
        # 必须写明"摘要来自归档副本"：读证据的人要能区分
        # 「本轮实时记录直读」与「实时记录被覆写后回退归档」。
        data["suitesSource"] = (
            "logs/e2e_run_records.withE2E.json（实时记录已被后续批次覆写 ⇒ 采用归档副本）")
    if issues:
        data["suitesNote"] = "逐套件摘要**未采信**：" + "；".join(issues)
    if code.get("dirty"):
        # ⚠ **不判红**（脏工作树不是"证据造假"，那是发布策略的事），
        #   但**必须如实标注** ⇒ 读证据的人一眼知道"这轮不能从提交复现"。
        data["codeStateNote"] = (
            "本轮证据产生时工作树**有 %d 个未提交改动** ⇒ 结果**不可从提交复现**"
            "（如：并发编辑导致的瞬时状态）。涉及文件（前 20）：%s"
            % (code.get("dirtyCount") or 0,
               "、".join(code.get("dirtyPaths") or []) or "（清单为空）"))
    with Path(path).open("w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")
    return path


def evaluate(*, rc: int, args: str, event: str, registry=None, now=None,
             out_path: str | None = None,
             run_meta: dict | None = None,
             code: dict | None = None) -> tuple[list[str], str]:
    """本步的**完整判定**：写证据 + （跳过时）查凭据。返回 ``(问题列表, 证据路径)``。

    主流程与自检**共用**它（不写两份判定 —— 那是本仓的明令禁止）。

    【§265 · A-32②】``code`` 可注入（缺省自取 ``git_state()``）：自检要能**控制**
    "这一侧的 HEAD 是什么"，否则合成记录里的 ``identity.head`` 会拿假的去比真仓库的
    HEAD ⇒ 那条判据在自检里永远红（看起来像"判据坏了"，其实是输入没控住）。
    """
    executed = "--with-e2e" in (args or "")
    # 【2026-10-23 · F9】verdict 由**实际结果**推导（此前只看命令行字符串 ⇒
    # 一批**失败**的真机轮次也被记成 verdict=EXECUTED ⇒ 证据链"看起来是绿的"）。
    if executed:
        verdict = VERDICT_PASS if int(rc) == 0 else VERDICT_FAIL
    else:
        verdict = VERDICT_SKIP
    # 【§265 · A-32②】git 只取一次，交给写盘与判定**同一个**字典：
    #   两处各取一次 ⇒ 中间有人提交就会让「写进去的 head」与「判据用的 head」不同 ⇒
    #   自己造出一条假红（本仓 A24 那一族的病）。
    code = code if code is not None else git_state()
    path = write_evidence(rc=rc, args=args, event=event, verdict=verdict,
                          out_path=out_path, run_meta=run_meta, code=code)
    # 【2026-10-23 · F9 第二层】逐套件记录与本轮**对不上** ⇒ 报问题（不得静默放过）。
    # 【2026-10-30 · F-3】判定与写盘共用同一个解析器：实时记录被覆写时会回退
    # 归档副本 ⇒ 这里必须同样回退，否则"证据里采信了归档、判定却报红"（自相矛盾）。
    _meta, _rows, problems, _source = resolve_run_records(
        rc=rc, args=args, run_meta=run_meta,
        expect_head=code.get("head"),
        not_after=_dt.datetime.now().isoformat(timespec="seconds"))
    if executed:
        if int(rc) != 0:
            # 跑了但有失败 ⇒ **必须**显式报出来（不得静默放过）
            problems.insert(0, "真机 E2E 本轮**跑了但有失败**（rc=%s）⇒ 证据 verdict=%s，"
                             "**不得**读成『通过』；请看 logs/_suite_failures/ 下的失败现场。"
                             % (rc, verdict))
        return problems, path
    return check_skip_credential(registry=registry, now=now), path


def verify_existing(*, registry=None, now=None,
                    out_path: str | None = None) -> tuple[list[str], str]:
    """**核查**已有证据（**不写盘**）：已是 EXECUTED 且 rc=0 ⇒ 无问题。

    为什么要有这个"核查"角色（2026-10-20 实测踩到）：
    本工具同时扮演两个角色 —— ① **记录**（CI 的 E2E 步：带 ``--rc/--args`` 调用）
    ② **核查**（本地交付守卫清单：``tools/dev.py guards`` 逐个**无参**调用）。
    旧实现里"无参"走的是**记录**角色 ⇒ 守卫一跑就把**已有的 EXECUTED 证据
    覆盖成 SKIPPED 占位**，紧接着自己判红 ⇒ 真机轮次明明跑过、证据却是红的
    （本仓最忌的"假红"，而且**不可逆**：跑一遍守卫就毁掉一次证据）。
    ⇒ 现在**无参＝核查**：已有合格证据 ⇒ 绿且**不动文件**；没有 / 不是"已执行"
    ⇒ 按"跳过 / 未覆盖"处理（要凭据），且**不写任何文件**（守卫不得凭空造
    SKIPPED 证据 —— 那同样是在毁"这一轮到底跑没跑"的事实）。
    """
    path = out_path or os.path.join(_ROOT, EVIDENCE_REL)
    data = read_evidence(path)
    try:
        rc = int(data.get("exitCode", 1))
    except (TypeError, ValueError):
        rc = 1
    if data.get("verdict") == VERDICT_PASS and rc == 0:
        return [], path
    if data.get("verdict") == VERDICT_FAIL:
        # 【F9】跑了但有失败 ⇒ **不得**当"通过"；但也**不是**"没跑" ⇒
        #   按"未达成合格证据"处理，理由要指名道姓。
        _sf = (data.get("suites") or {}).get("failed") or []
        return ["真机 E2E 上一轮**跑了但有失败**（verdict=%s）⇒ 那轮**不是**合格证据；"
                "失败套件：%s。请重跑整批真机 E2E 并写入 rc=0 的新证据。"
                % (VERDICT_FAIL, "、".join(map(str, _sf[:6])) or "（未落逐套件记录）")], path
    if data.get("verdict") == VERDICT_PARTIAL:
        # 【§368 · S5】跑了、rc=0，但**有套件被跳过** ⇒ 既不是"通过"也不是"没跑"
        #   （直接掉进 check_skip_credential 会把"部分执行"说成"跳过"，那是另一种失真）。
        _sk = data.get("skippedSuites") or (data.get("suites") or {}).get("skipped") or []
        return ["真机 E2E 上一轮**跑了但有套件被跳过**（verdict=%s）⇒ 那份凭据**不是全绿**、"
                "不给发版背书；被跳过的套件：%s。请关掉占用后重跑整批并写入 rc=0 的新证据。"
                % (VERDICT_PARTIAL, "、".join(map(str, _sk[:6])) or "（清单空）")], path
    return check_skip_credential(registry=registry, now=now), path


def _selftest() -> list[str]:
    """判别力自检（**全程临时目录**，绝不碰真实证据文件）。

    🔴 2026-10-20 实测缺陷：①~④ 原先直接 ``evaluate(...)`` 且**没给 ``out_path``**
    ⇒ 每条都写真实的 ``logs/e2e_evidence.json``，最后一条（过期凭据）把文件留在
    ``SKIPPED`` ⇒ **跑一次 --selftest 就毁掉上一轮真机 EXECUTED 证据**（不可逆）。
    ⇒ 现在所有写盘都落临时目录，并在末尾用**字节比对**证明真实证据文件没被动过。
    """
    problems: list[str] = []
    import tempfile

    real_path = os.path.join(_ROOT, EVIDENCE_REL)
    try:
        with open(real_path, "rb") as f:
            real_before: bytes | None = f.read()
    except OSError:
        real_before = None

    with tempfile.TemporaryDirectory() as td:
        ev = os.path.join(td, "evidence.json")
        # ⚠ **自检必须自足**：所有写盘都显式给 `run_meta`，**不读仓库里那份真实记录**
        #    ⇒ 否则真实记录的 withE2E / exitCode 会决定本自检的成败（不可复现）。
        _meta_ok = {"exitCode": 0, "withE2E": True}
        # ① 跑过（args 含 --with-e2e）⇒ 无凭据要求
        probs, _ = evaluate(rc=0, args="--with-e2e --with-pack", event="schedule",
                            registry={}, now=_dt.date(2026, 7, 20), out_path=ev,
                            run_meta=_meta_ok)
        if probs:
            problems.append("已执行 E2E 时不应要求跳过凭据：%s" % probs)
        # ② 跳过 + 无登记 ⇒ 判红
        probs, _ = evaluate(rc=0, args="--with-pack", event="schedule",
                            registry={}, now=_dt.date(2026, 7, 20), out_path=ev,
                            run_meta={})
        if not probs:
            problems.append("跳过且无凭据时未判红（恒绿）")
        # ③ 跳过 + 合格凭据 ⇒ 放行
        good = {"E2E": {"reason": "WPS 被人工占用（环境类）", "who": "维护者",
                        "compensation": "次日手跑 --with-e2e", "when": "2026-12-31"}}
        probs, _ = evaluate(rc=0, args="--with-pack", event="schedule",
                            registry=good, now=_dt.date(2026, 7, 20), out_path=ev,
                            run_meta={})
        if probs:
            problems.append("跳过且凭据合格时误判红（过判）：%s" % probs)
        # ④ 跳过 + 凭据已过期 ⇒ 判红
        expired = {"E2E": {"reason": "WPS 被人工占用（环境类）", "who": "维护者",
                           "compensation": "次日手跑 --with-e2e", "when": "2026-07-01"}}
        probs, _ = evaluate(rc=0, args="--with-pack", event="schedule",
                            registry=expired, now=_dt.date(2026, 7, 20), out_path=ev,
                            run_meta={})
        if not probs:
            problems.append("凭据已过期时未判红（到期不失效）")
        # ⑤ 证据文件：跑过时 verdict 必须是 EXECUTED
        #   【§368 · S5】显式喂「全 PASS」的逐套件记录：否则这一步会去读仓库真实
        #   `logs/e2e_run_records.json`，那份文件里有没有 SKIPPED 取决于上一轮环境
        #   ⇒ 自检结论会随环境漂（不是判据坏了，是输入没控住）。
        p_all = os.path.join(td, "rec_all_pass.json")
        with Path(p_all).open("w", encoding="utf-8") as fh:
            json.dump({"exitCode": 0, "withE2E": True, "results": [
                {"name": "甲", "status": "PASS"},
                {"name": "乙", "status": "PASS"},
            ]}, fh, ensure_ascii=False)
        p = write_evidence(rc=0, args="--with-e2e --with-pack", event="schedule",
                           verdict="EXECUTED", out_path=os.path.join(td, "e.json"),
                           run_records=read_run_records(p_all), run_meta=_meta_ok)
        data = json.load(open(p, encoding="utf-8"))
        if data["verdict"] != "EXECUTED" or not data["wpsE2EExecuted"]:
            problems.append("证据文件内容不对：%r" % data)
        # ⑤b0 【§368 · S5】**有套件被跳过 ⇒ 不得记成 EXECUTED**（第四态 EXECUTED-PARTIAL）
        p_skip = os.path.join(td, "rec_skip.json")
        with Path(p_skip).open("w", encoding="utf-8") as fh:
            json.dump({"exitCode": 0, "withE2E": True, "results": [
                {"name": "甲", "status": "PASS"},
                {"name": "乙(真机)", "status": "SKIPPED"},
            ]}, fh, ensure_ascii=False)
        p_part = write_evidence(rc=0, args="--with-e2e --with-pack", event="manual-local",
                                verdict=VERDICT_PASS, out_path=os.path.join(td, "part.json"),
                                run_records=read_run_records(p_skip), run_meta=_meta_ok)
        d_part = json.load(open(p_part, encoding="utf-8"))
        if d_part.get("verdict") != VERDICT_PARTIAL:
            problems.append("有套件被跳过却仍记 verdict=%r（SKIP 冒充全绿）"
                            % (d_part.get("verdict"),))
        if d_part.get("skippedSuites") != ["乙(真机)"]:
            problems.append("PARTIAL 凭据没说清哪些套件被跳过：%r" % (d_part.get("skippedSuites"),))
        # ⑤b 【2026-10-23 · F9】**跑了但失败** ⇒ verdict 必须是 EXECUTED-FAILED，
        #     且**必须**报出问题（不得静默放过 —— 此前只看命令行字符串 ⇒ 失败也记成
        #     verdict=EXECUTED ⇒ 证据链"看起来是绿的"）。
        probs, p_fail = evaluate(rc=1, args="--with-e2e --with-pack", event="manual-local",
                                 registry={}, now=_dt.date(2026, 7, 20), out_path=ev,
                                 run_meta={"exitCode": 1, "withE2E": True})
        data_fail = json.load(open(p_fail, encoding="utf-8"))
        if data_fail["verdict"] != VERDICT_FAIL:
            problems.append("失败的 E2E 轮次 verdict 不是 %s：%r" % (VERDICT_FAIL, data_fail))
        if not probs:
            problems.append("跑了但失败的 E2E 轮次**未被报出问题**（恒绿）")
        # ⑤c 逐套件结果摘要：读得到时必须进证据文件（答"跑了哪些、哪几个没过"）
        p_rec = os.path.join(td, "rec.json")
        with Path(p_rec).open("w", encoding="utf-8") as fh:
            json.dump({"results": [
                {"name": "E2E 甲", "status": "PASS"},
                {"name": "E2E 乙", "status": "FAIL"},
                {"name": "E2E 丙", "status": "SKIPPED"},
            ]}, fh, ensure_ascii=False)
        p_sum = write_evidence(rc=1, args="--with-e2e", event="manual-local",
                              verdict=VERDICT_FAIL, out_path=os.path.join(td, "e2.json"),
                              run_records=read_run_records(p_rec),
                              run_meta={"exitCode": 1, "withE2E": True})
        d_sum = json.load(open(p_sum, encoding="utf-8"))
        _s = d_sum.get("suites") or {}
        if _s.get("total") != 3 or _s.get("passed") != 1:
            problems.append("逐套件摘要不对（total/passed）：%r" % (_s,))
        if _s.get("failed") != ["E2E 乙"]:
            problems.append("逐套件摘要的失败清单不对：%r" % (_s,))
        # ⑤d 【2026-10-23 · F9 第二层】**陈旧记录**必须被识破：
        #     逐套件记录来自**另一轮**（exitCode=1 ≠ 本轮 rc=0）⇒
        #     ① 必须报出问题；② 证据里**不得**挂上那份"全绿"摘要。
        #     （不核对 ⇒ 上一轮的全绿会冒充本轮 ⇒ 证据链看起来是绿的。）
        probs, p_stale = evaluate(rc=0, args="--with-e2e --with-pack", event="manual-local",
                                  registry={}, now=_dt.date(2026, 7, 20),
                                  out_path=os.path.join(td, "stale.json"),
                                  run_meta={"exitCode": 1, "withE2E": True})
        if not probs:
            problems.append("陈旧逐套件记录**未被报出问题**（上一轮的全绿冒充本轮）")
        d_stale = json.load(open(p_stale, encoding="utf-8"))
        if d_stale.get("suites"):
            problems.append("陈旧记录仍被采信成 suites 摘要：%r" % (d_stale.get("suites"),))
        if not d_stale.get("suitesNote"):
            problems.append("陈旧记录未写明不采信的原因（证据没说实话）")
        # ⑤e 要求跑真机却**根本没有**逐套件记录 ⇒ 必须报出问题（无法证明真跑过）
        probs, _ = evaluate(rc=0, args="--with-e2e --with-pack", event="manual-local",
                            registry={}, now=_dt.date(2026, 7, 20),
                            out_path=os.path.join(td, "norec.json"), run_meta={})
        if not probs:
            problems.append("要求跑真机却无逐套件记录却**未被报出问题**（无法证明真跑过）")
        # ⑤h 【§265 · A-32②】**绑轮次身份**：记录自称在**另一个 HEAD** 上产生 ⇒ 判红
        #     （两次都是 rc=0、withE2E 都是 true ⇒ 旧判据在这上面完全重合）。
        #     ⚠ 这一侧必须**注入** `code`：否则合成的 head 会去比真实仓库的 HEAD
        #       ⇒ 永远不等 ⇒ 看起来像"判据坏了"，其实是输入没控住。
        _code_a = {"head": "a" * 40}
        probs, _ = evaluate(rc=0, args="--with-e2e", event="manual-local", registry={},
                            now=_dt.date(2026, 7, 20),
                            out_path=os.path.join(td, "ident1.json"),
                            run_meta={"exitCode": 0, "withE2E": True,
                                      "identity": {"runId": "R-1", "head": "b" * 40}},
                            code=_code_a)
        if not probs:
            problems.append("记录自称在另一个 HEAD 上产生却**未被报出问题**（跨代码冒充）")
        # ⑤i 同一 HEAD ⇒ 不判红（过判对照）
        probs, _ = evaluate(rc=0, args="--with-e2e", event="manual-local", registry={},
                            now=_dt.date(2026, 7, 20),
                            out_path=os.path.join(td, "ident2.json"),
                            run_meta={"exitCode": 0, "withE2E": True,
                                      "identity": {"runId": "R-1", "head": "a" * 40}},
                            code=_code_a)
        if probs:
            problems.append("同一 HEAD 却误判红（过判）：%s" % probs)
        # ⑤j **短哈希前缀兼容**：这一侧 40 位、记录侧 7 位 ⇒ 同一个提交 ⇒ 不判红
        probs, _ = evaluate(rc=0, args="--with-e2e", event="manual-local", registry={},
                            now=_dt.date(2026, 7, 20),
                            out_path=os.path.join(td, "ident3.json"),
                            run_meta={"exitCode": 0, "withE2E": True,
                                      "identity": {"runId": "R-1", "head": ("a" * 40)[:7]}},
                            code=_code_a)
        if probs:
            problems.append("短哈希与全长哈希指同一提交却误判红（过判）：%s" % probs)
        # ⑤k **时间倒挂**：记录的开始时刻晚于凭据写入时刻 ⇒ 不可能是当初那份
        _future = (_dt.datetime.now() + _dt.timedelta(days=1)).isoformat(timespec="seconds")
        probs, _ = evaluate(rc=0, args="--with-e2e", event="manual-local", registry={},
                            now=_dt.date(2026, 7, 20),
                            out_path=os.path.join(td, "ident4.json"),
                            run_meta={"exitCode": 0, "withE2E": True,
                                      "identity": {"runId": "R-1", "head": "a" * 40,
                                                   "startedAt": _future}},
                            code=_code_a)
        if not probs:
            problems.append("记录的开始时刻晚于凭据写入时刻却**未被报出问题**（时间倒挂）")
        # ⑤l 凭据必须把**被采信那份记录的身份**抄下来（否则第四腿永远"比不了"）
        p_id = write_evidence(rc=0, args="--with-e2e", event="manual-local",
                              verdict="EXECUTED", out_path=os.path.join(td, "id_ev.json"),
                              run_meta={"exitCode": 0, "withE2E": True,
                                        "identity": {"runId": "R-9", "head": "a" * 40}},
                              code=_code_a)
        d_id = json.load(open(p_id, encoding="utf-8"))
        if (d_id.get("recordsIdentity") or {}).get("runId") != "R-9":
            problems.append("凭据没有抄下被采信记录的批次身份（第四腿将永远「比不了」）")
        # ⑤m 记录**没有**身份（旧格式）⇒ 凭据也**不写**这个键（旧格式逐字不变）
        p_no = write_evidence(rc=0, args="--with-e2e", event="manual-local",
                              verdict="EXECUTED", out_path=os.path.join(td, "id_none.json"),
                              run_meta=_meta_ok, code=_code_a)
        d_no = json.load(open(p_no, encoding="utf-8"))
        if "recordsIdentity" in d_no:
            problems.append("记录没有身份时凭据仍写 recordsIdentity（旧格式被悄悄改了）")
        # ⑤f 【2026-10-23】证据必须带**代码状态**（HEAD + 工作树是否干净）
        #     ⇒ 答"这轮真机跑的到底是哪份代码"（并发编辑事故的必要信息）。
        p_state = write_evidence(rc=0, args="--with-e2e --with-pack", event="manual-local",
                                 verdict="EXECUTED", out_path=os.path.join(td, "state.json"),
                                 run_meta=_meta_ok)
        d_state = json.load(open(p_state, encoding="utf-8"))
        if "git" not in d_state:
            problems.append("证据文件里**没有代码状态**（答不了『这轮跑的是哪份代码』）")
        # ⑤g 【2026-10-30 · F-3】顺序颠倒（§134 实测）：实时记录被主套件覆写成
        #     withE2E=false ⇒ 写证据时必须**回退真机归档副本**，
        #     否则这一轮真机跑了哪些套件**永久丢失**（原文件已被覆写）。
        #     ⚠ 直接替换路径函数（工具自己的接缝），全程 td，不碰仓库真实 logs。
        global live_records_path, archive_records_path
        p_live = os.path.join(td, "live_rec.json")
        p_arch = os.path.join(td, "arch_rec.json")
        with Path(p_live).open("w", encoding="utf-8") as fh:
            json.dump({"exitCode": 0, "withE2E": False,
                       "results": [{"name": "主套件甲", "status": "PASS"}]},
                      fh, ensure_ascii=False)
        with Path(p_arch).open("w", encoding="utf-8") as fh:
            json.dump({"exitCode": 0, "withE2E": True,
                       "results": [{"name": "E2E 甲", "status": "PASS"},
                                   {"name": "E2E 乙", "status": "FAIL"}]},
                      fh, ensure_ascii=False)
        _orig_paths = (live_records_path, archive_records_path)
        live_records_path = lambda: p_live  # noqa: E731
        archive_records_path = lambda: p_arch  # noqa: E731
        try:
            probs, p_fb = evaluate(rc=0, args="--with-e2e --with-pack",
                                   event="manual-local", registry={},
                                   now=_dt.date(2026, 7, 20),
                                   out_path=os.path.join(td, "fallback.json"))
        finally:
            live_records_path, archive_records_path = _orig_paths
        d_fb = json.load(open(p_fb, encoding="utf-8"))
        _f = d_fb.get("suites") or {}
        if probs:
            problems.append("实时记录被覆写时应回退归档而非报问题：%s" % (probs,))
        if _f.get("failed") != ["E2E 乙"]:
            problems.append("顺序颠倒时未回退真机归档（覆盖永久丢失）：%r" % (_f,))
        if not d_fb.get("suitesSource"):
            problems.append("回退归档时未写明摘要来源（证据没说实话）")
        # ⑥⑦⑧ "核查模式"（无参）的三条判别力：
        #   已有 EXECUTED 证据 ⇒ 不判红**且不得改文件**（旧实现会覆盖 ⇒ 毁证据）；
        #   证据是 SKIPPED / 文件不存在 ⇒ 判红（要凭据）。
        p_ok = os.path.join(td, "ok.json")
        write_evidence(rc=0, args="--with-e2e --with-pack", event="manual-local",
                       verdict="EXECUTED", out_path=p_ok, run_meta=_meta_ok)
        before = open(p_ok, encoding="utf-8").read()
        probs, _ = verify_existing(out_path=p_ok, registry={},
                                   now=_dt.date(2026, 7, 20))
        if probs:
            problems.append("核查模式：已有 EXECUTED 证据却被判红：%s" % probs)
        if open(p_ok, encoding="utf-8").read() != before:
            problems.append("核查模式：把已有的 EXECUTED 证据**改写**了（毁证据）")
        p_skip = os.path.join(td, "skip.json")
        write_evidence(rc=0, args="--with-pack", event="schedule",
                       verdict="SKIPPED", out_path=p_skip)
        probs, _ = verify_existing(out_path=p_skip, registry={},
                                   now=_dt.date(2026, 7, 20))
        if not probs:
            problems.append("核查模式：证据是 SKIPPED 却未判红（恒绿）")
        # ⑧b 【§368 · S5】PARTIAL 证据：核查必须**指名道姓**说"有套件被跳过"，
        #   不得掉进"跳过凭据"那条分支（把"部分执行"说成"没跑"是另一种失真）。
        p_rec2 = os.path.join(td, "rec_part.json")
        with Path(p_rec2).open("w", encoding="utf-8") as fh:
            json.dump({"exitCode": 0, "withE2E": True, "results": [
                {"name": "甲", "status": "PASS"},
                {"name": "乙", "status": "SKIPPED"},
            ]}, fh, ensure_ascii=False)
        p_part2 = os.path.join(td, "part_check.json")
        write_evidence(rc=0, args="--with-e2e --with-pack", event="manual-local",
                       verdict=VERDICT_PASS, out_path=p_part2,
                       run_records=read_run_records(p_rec2), run_meta=_meta_ok)
        probs, _ = verify_existing(out_path=p_part2, registry={},
                                   now=_dt.date(2026, 7, 20))
        if not probs or VERDICT_PARTIAL not in probs[0]:
            problems.append("核查模式：PARTIAL 证据未被点名"
                            "（会被读成通过或『没跑』）：%r" % (probs,))
        probs, _ = verify_existing(out_path=os.path.join(td, "none.json"),
                                   registry={}, now=_dt.date(2026, 7, 20))
        if not probs:
            problems.append("核查模式：证据文件不存在却未判红（恒绿）")

        # ⑩【§165 轮 · A-6】CLI 的**值形态**：`--args=` 必须被当成值；空格形态传单颗 dash-token
        #     必须被 argparse 拒成 rc=2 —— 后者就是 `run 1783` 里 PACK-only 那一支判红的机制。
        #     判据写成"真调用 + 读回产物"（ADR-6：不读源码字面）。哪天 argparse 的行为或本工具的
        #     参数设计变了，这一格会先叫出来，而不是让 ci.yml 的形态悄悄失去依据。
        #     ⚠ 编号是 ⑩ 但**刻意排在 ⑨ 之前**：⑨ 那条「自检不得改写真实证据」必须能兜住
        #       本格的所有写盘（本格真的调用 main()，是最可能误写真实证据的一格）。
        p_cli = os.path.join(td, "cli_eq.json")
        _sink = io.StringIO()
        with contextlib.redirect_stdout(_sink):
            rc_eq = main(["--rc", "0", "--args=--with-pack", "--event", "schedule",
                          "--out", p_cli])
        if rc_eq not in (0, 1):
            problems.append("CLI 值形态：`--args=` 那次调用退出码异常（%s）⇒ 判定没跑起来" % rc_eq)
        d_cli = json.load(open(p_cli, encoding="utf-8"))
        if d_cli.get("args") != "--with-pack":
            problems.append("CLI 值形态：`--args=` 的值没被读回（%r）" % d_cli.get("args"))
        if d_cli.get("verdict") != VERDICT_SKIP:
            problems.append("CLI 值形态：PACK-only 那支应记 verdict=%s，实际 %r（不得读成通过）"
                            % (VERDICT_SKIP, d_cli.get("verdict")))
        # 空格形态：应当**被拒**（rc=2）。若哪天它"能吃下了"，说明前提变了 ⇒ 判据⑧要跟着重读。
        try:
            with contextlib.redirect_stdout(_sink), contextlib.redirect_stderr(_sink):
                rc_sp = main(["--rc", "0", "--args", "--with-pack", "--event", "schedule",
                              "--out", os.path.join(td, "cli_space.json")])
            problems.append("CLI 值形态：空格形态本应被 argparse 拒成 SystemExit(2)，却返回 %s "
                            "⇒ 判据⑧的前提（值以 - 开头会被当选项）已变，ci.yml 那一条要重读" % rc_sp)
        except SystemExit as exc:
            if int(getattr(exc, "code", 0) or 0) != 2:
                problems.append("CLI 值形态：空格形态的退出码不是 2（argparse 用法错）：%r" % exc)

    # ⑨【2026-10-20 新增】自检不得改写真实证据（上面所有写盘都必须在 td 内）。
    try:
        with open(real_path, "rb") as f:
            real_after: bytes | None = f.read()
    except OSError:
        real_after = None
    if real_after != real_before:
        problems.append("自检**改写了真实证据文件** %s —— 自检必须全程临时目录"
                        % EVIDENCE_REL)
    return problems


def fixture_sync_advisory(project_data: str | None = None,
                          fixture_dir: str | None = None) -> str:
    """真机轮收尾时**顺带**看一眼 CI 夹具镜像有没有被工程侧甩下（只产一行文字）。

    为什么挂在这个工具上（§158 轮 · 起因见 §157）：AGENTS 把本工具定为「真机批次 rc=0
    之后**立刻**执行」的那一条 ⇒ 它是真机轮里**唯一必然被跑到**的收尾点。而真机 / UAT 每跑
    一次都会把工程 ``data/_uat_user/`` 写新、runner 镜像留在旧版（§157 实测漂 4 个文件：
    ``gui_run_log.txt`` / ``日报表.xlsm`` / 两份带日期 PDF），但漂移要等**下一次** ``dev.py
    guards`` 才现形 ⇒ 现场与判红之间隔了一整班，下一班会以为是自己的改动炸了。
    ⇒ 把核查挪到这一刻，只解决一件事：**让漂移当场可见**。

    ⚠ 三条硬口径（缺一条这条提示就变成新的假绿源）：
      ① **永不改变退出码** —— 判据仍是 ``tools/_verify_ci_fixture_sync.py``，这里只借它的
         取径与比对函数（``resolve_fixture_dir`` 是**单一取法**，不在本文件另抄一份）；
      ② **目录不在场 = 未核查**，绝不写成"一致"（铁律 2：跳过 ≠ 通过）；
      ③ **只读** —— 不复制、不同步、不碰任何一边 ⇒ "同步夹具到底归谁"仍是 TODO 里挂着的
         问题，不由一条提示替维护者决定（那是扩范围）。
    """
    try:
        import _verify_ci_fixture_sync as _fs  # noqa: PLC0415 - 同目录，取它的单源判据
        fx = _fs.resolve_fixture_dir(fixture_dir)
        proj = project_data or os.path.join(_ROOT, "data")
        if not os.path.isdir(fx):
            return ("CI 夹具镜像**未核查**（目录不在场：%s）⇒ 换机 / 未初始化是预期状态，"
                    "**不等于一致**" % fx)
        if not os.path.isdir(proj):
            return "CI 夹具镜像**未核查**（工程 data/ 不在场：%s）" % proj
        problems = _fs.sync_problems(proj, fx)
        if problems:
            return ("CI 夹具镜像与工程 data/ **不一致（%d 项）**：%s"
                    " ⇒ 同步口径见 memory/工作现场.md §三；本提示**不改退出码**，"
                    "判据是 tools/_verify_ci_fixture_sync.py"
                    % (len(problems), "；".join(problems[:3])))
        return "CI 夹具镜像与工程 data/ 逐文件哈希一致（%d 个文件）" % len(_fs._hash_tree(fx))
    except Exception as exc:  # noqa: BLE001 - 一条提示不得把收尾工具带崩
        return "CI 夹具镜像**未核查**（读取失败：%r）" % (exc,)


def print_fixture_advisory() -> None:
    """打印收尾提示（前缀明写"不参与退出码"，免得被读成一道判据）。"""
    print("  收尾提示（**不参与退出码**）：%s" % fixture_sync_advisory())


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="真机 E2E 证据留存 + 跳过凭据检查")
    ap.add_argument("--rc", type=int, default=None,
                    help="E2E 步的退出码（不给 ⇒ 走『核查』模式）")
    ap.add_argument("--args", default=None,
                    help="实际传给 run_all_tests.py 的参数（不给 ⇒ 走『核查』模式）")
    ap.add_argument("--event", default="", help="事件类型（schedule / workflow_dispatch）")
    ap.add_argument("--out", default=None, help="证据文件路径")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args(argv)

    print("===== _write_e2e_evidence =====")
    if args.selftest:
        problems = _selftest()
        for p in problems:
            print("  FAIL " + p)
        if problems:
            print("----- 结果：FAIL -----")
            return 1
        print("  判别力自检：已执行不要求凭据 / 无凭据判红 / 有凭据放行 / 过期判红 / 证据内容 / "
              "跑了但失败必报出问题（verdict=EXECUTED-FAILED）/ 逐套件摘要 / "
              "有套件被跳过必记 EXECUTED-PARTIAL 且写明跳过清单（SKIP 不冒充全绿）/ "
              "陈旧记录必被识破且不采信 / 要求跑真机却无记录必报出问题 / "
              "证据必带代码状态（这轮跑的是哪份代码）/ "
              "顺序颠倒时回退真机归档（实时记录被覆写也不丢摘要）/ "
              "核查模式三条（已有 EXECUTED 不判红且不改文件 / SKIPPED 判红 / 文件缺失判红）/ "
              "CLI 值形态两条（`--args=` 读回值 + 空格形态必被 argparse 拒成 rc=2）/ "
              "轮次身份五条（跨 HEAD 必报 / 同 HEAD 不误伤 / 短哈希前缀兼容 / 时间倒挂必报 / "
              "凭据必抄身份且旧格式不写该键）/ "
              "自检不得改写真实证据，二十类均符合预期 ✓")
        print("----- 结果：PASS -----")
        return 0

    # 【2026-10-20 角色分流】**无参＝核查现状**（不写盘）；**有参＝记录现状**（写盘）。
    # 详见 `verify_existing()` 的 docstring（守卫一跑就毁证据的旧坑）。
    if args.rc is None and args.args is None and not args.event:
        problems, path = verify_existing(out_path=args.out)
        data = read_evidence(path)
        if not problems:
            print("  已有真机 E2E 证据（核查模式，不改文件）：%s" % path)
            print("    timestamp=%s event=%s args=%s rc=%s"
                  % (data.get("timestamp"), data.get("event"),
                     data.get("args"), data.get("exitCode")))
            print_fixture_advisory()
            print("----- 结果：PASS（上一轮真机 E2E 已执行且 rc=0）-----")
            return 0
        for p in problems:
            print("  FAIL " + p)
        print_fixture_advisory()
        print("----- 结果：FAIL（跳过未登记 / 凭据不合格）-----")
        print("  修复：① 关掉 WPS 后重跑本工作流（并用 --rc/--args 记录证据）；或")
        print("       ② 在 tests/_skip_declared.py 的 E2E_SKIP_DECLARED 里登记四要素")
        print("       凭据（reason/who/compensation/when，reason 须为环境类）。")
        return 1

    rc = 0 if args.rc is None else args.rc
    args_str = args.args or ""
    executed = "--with-e2e" in args_str
    problems, path = evaluate(rc=rc, args=args_str, event=args.event,
                              out_path=args.out)
    # verdict 只由 evaluate() 依 F9 规则算（跑了且 rc=0 ⇒ EXECUTED / rc≠0 ⇒ EXECUTED-FAILED /
    # 没跑 ⇒ SKIPPED）并写进文件。**打印时读回文件里那个值**，不再自己按"有没有 --with-e2e"
    # 猜第二遍：run 1795 的日志里同一块先打 `verdict=EXECUTED` 再说"实际是 EXECUTED-FAILED"，
    # 两处读数不一致 ⇒ 看日志的人会先信错的那个。
    verdict = read_evidence(path).get("verdict", "?")
    print("  证据已写入：%s（verdict=%s, rc=%d, event=%s）" % (path, verdict, rc, args.event))
    if verdict == VERDICT_PARTIAL:
        _sk = read_evidence(path).get("skippedSuites") or []
        print("  ⚠ 本轮有 %d 个套件被**跳过**（%s）⇒ 凭据记 %s，**不是**全绿："
              % (len(_sk), "、".join(_sk[:6]) or "清单空", VERDICT_PARTIAL))
        print("    发版闸门 `tools/_verify_pack_freshness.py` 的 F2 要求 verdict=EXECUTED"
              " ⇒ 这份凭据**不给发版背书**；关掉占用后重跑真机即可转全绿。")
    for p in problems:
        print("  FAIL " + p)
    # ⚠ **代码状态**：如实报出这轮跑的是哪份代码（并发编辑时这是关键信息）。
    _code = git_state()
    if _code.get("head"):
        print("  代码状态：HEAD=%s%s" % (
            _code["head"][:12],
            "，工作树**有 %d 个未提交改动**（本轮结果**不可从提交复现**）"
            % (_code.get("dirtyCount") or 0) if _code.get("dirty") else "，工作树干净"))
    if problems:
        print_fixture_advisory()
        print("----- 结果：FAIL（跳过未登记 / 凭据不合格）-----")
        print("  修复：① 关掉 WPS 后重跑本工作流；或 ② 在 tests/_skip_declared.py 的")
        print("       E2E_SKIP_DECLARED 里登记四要素凭据（reason/who/compensation/when，")
        print("       reason 须为环境类，when 到期自动转红）。")
        return 1
    if executed:
        print("  本轮**跑了**真机 E2E —— 无需跳过凭据。")
    else:
        print("  本轮跳过但**凭据已登记且未到期** ⇒ 放行（显式 SKIP，不是『通过』）。")
    print_fixture_advisory()
    return 0


if __name__ == "__main__":
    sys.exit(main())
