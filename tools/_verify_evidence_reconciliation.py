# -*- coding: utf-8 -*-
"""真机凭据的**三方对账**（§183 · 结 TODO A-10）：凭据 ⇄ dist 字节 ⇄ 最新发布说明。

要治的病（A-10 登记时的原文）
--------------------------------
`tools/_write_e2e_evidence.py` 只认 `verdict=EXECUTED + rc=0`。§177 审查那一轮实测到：
写凭据之前那份文件还是上一版 `.1427` 的绿证，而 records 已是 `.2034` 的批次、`dist` 里已是
`.2034` 的 exe ⇒ **旧凭据可以给新字节背书**（PM 视角抽查里最坏的一类冒充：读的人以为
"有 EXECUTED 就是这版验过"）。而 `.2034` 之后 HEAD 还会继续走 docs 提交 ⇒ 光比 head 也不够。

四条腿（任一条对不上 ⇒ 判红）
------------------------------
  ① **凭据自己的产物快照**（`dist` 字段，§183 起由写侧记下）：交付 exe 的 `FileVersion` +
     它的 sha256 + 当时最新发布说明的文件名；
  ② **现在** `dist/` 里那枚 exe 的 `FileVersion` 与 sha256 ⇒ ①⇄② 不等 ⇒ "凭据证的是那份字节，
     dist 现在躺着另一份"；
  ③ `docs/release/` 里**按文件名排序最新**的发布说明的构建号 ⇄ ② 的构建号 ⇒
     不等 ⇒ "最新发布说明说的是另一版，凭据却说不上话"；
  ④ **摘要的可复现性**：凭据里那份逐套件摘要，今天必须还能从**实时记录或归档副本**
     （`logs/e2e_run_records[.withE2E].json`）原样复现一份，且被采信记录的
     `exitCode` / `withE2E` 与凭据一致 ⇒ 对不上就是"有一份不是这一轮的"。
     ⚠ 这里**故意不用 mtime 判"事后重跑"**：写完凭据之后再跑主套件是**正常操作**，
       而主套件必然把实时记录覆写成 `withE2E=false` —— 写侧早有归档回退（F-3），
       拿 mtime 判红等于把常态判成缺陷，那种守卫活不过一轮就会被绕过。
  ④′ 【§265 · A-32②】**同一批次**（只在两侧都记了身份时成立）：凭据抄下的
     `recordsIdentity.runId` / `.head` 必须与现存那份记录自称的一致。
     为什么④不够：`exitCode` 与摘要都相同的**两次 rc=0 批次**在④上完全重合
     ⇒ 上一轮的摘要可以原样冒充这一轮。身份不一 ⇒ "凭据引用的那份记录已经不在了"。
     ⚠ 旧凭据 / 旧格式记录没有这个字段 ⇒ **不判红**（追溯判红就是逼人改历史），
       但必须留一条「身份比不了」的说明 —— 不许沉默。

三态（铁律②）
--------------
`0` 对得上 ‖ `1` 对不上（逐条点名，给"下一步该重跑还是重写凭据"）‖
`2` **判不了**：没有凭据文件 / 没有 dist（干净检出）⇒ 显式 SKIP 并说明，**绝不当成"对上了"**。

用法
----
`py -3 tools/_verify_evidence_reconciliation.py [--selftest] [--json]`
"""
from __future__ import annotations

import argparse
import datetime as _dt
import hashlib
import json
import os
import re
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
sys.path.insert(0, _HERE)
# 身份字段的语义（`same_head` 的前缀兼容规则）只有一份实现，在 `tests/_run_records.py`。
# ⚠ 硬导入、不给回退：缺了它就是仓库坏了 ⇒ 应当响亮地崩，
#   而不是静默退化成"HEAD 一律算相同"（那会让第四腿失去这条判据）。
sys.path.insert(0, os.path.join(_ROOT, "tests"))
from _run_records import same_head as _same_head  # noqa: E402

EVIDENCE_REL = os.path.join("logs", "e2e_evidence.json")
RECORDS_REL = os.path.join("logs", "e2e_run_records.json")
DELIVERY_EXE = "监测数据自动添加工具.exe"
NOTE_DIR = os.path.join("records", "releases")
# ⚠ 文件名正则**不在这里**：取"哪份最新"的单一是 `_lib.latest_release_note`
#   （§266 起写侧与读侧共用；此前本文件有一份、`_write_e2e_evidence` 另有一份且是错的）。


# --------------------------------------------------------------------------- #
# 读数（全部走仓内既有的单一源，不另写一份 PE 解析）
# --------------------------------------------------------------------------- #
def exe_build_and_sha(exe_path: str) -> tuple[str | None, str | None, str]:
    """返回 `(FileVersion, sha256, 说明)`；文件不在场 ⇒ 两者 None + 原因。"""
    if not os.path.isfile(exe_path):
        return None, None, "dist 里没有交付 exe（%s）" % os.path.basename(exe_path)
    build = None
    why = []
    try:
        import release as _rel
        build = _rel._exe_file_version(exe_path) or None
        if not build:
            why.append("读不到 FileVersion")
    except Exception as exc:  # noqa: BLE001
        why.append("读版本失败 %s" % type(exc).__name__)
    try:
        h = hashlib.sha256()
        with open(exe_path, "rb") as fh:
            for blk in iter(lambda: fh.read(1 << 20), b""):
                h.update(blk)
        sha = h.hexdigest()
    except OSError as exc:
        sha = None
        why.append("算 sha256 失败 %s" % exc.__class__.__name__)
    return build, sha, "；".join(why)


def latest_note_build(root: str = _ROOT) -> str | None:
    """`docs/release/发布说明_<构建号>.md` 里**最新**那一份的构建号（按段比数值，不比字典序）。

    ⚠ 这里一开始写的是 `sorted(hits)[-1]` ⇒ 实跑当场判错（`"2026.9.6.1452"` 字典序**大于**
      `"2026.11.2.2034"`，字符 `9` 比 `1` 大）⇒ 守卫反过来把"我自己拿错尺子"报成
      "三方不同轮"。版本号比较一律走 `_lib.version_segments`（与 A15 前导零同族的老坑）。

    【§266】现在**取文件**那一步也收进 `_lib.latest_release_note`（**单一实现**）：
    写侧凭据快照此前自己写了一份字典序版本，两份口径分裂、只有这一份是对的
    ⇒ 本轮把"哪份最新 + 怎么排序"一起收口，本函数只剩"从文件名里抽构建号"。
    """
    import _lib
    name = _lib.latest_release_note(root)
    if not name:
        return None
    m = re.search(_lib.VER_SEG, name)
    return m.group(0) if m else None


def resolve_records(evidence: dict) -> dict | None:
    """按**写侧同一口径**取"凭据那份摘要现在还能不能复现"。

    复用 `tools/_write_e2e_evidence.py::resolve_run_records`（F-3 那套 live ⇄ 归档回退），
    不在这里再写一份选择逻辑 —— 两处各写一份正是本仓头号禁忌。
    `tests/` 的入路径由那个模块自己负责（它 import 时已 insert），所以这里
    `import _write_e2e_evidence` 之后就能拿到 `_run_records`。

    【§265 · A-32②】同时把**轮次身份**带回来（凭据的 ``git.head`` 当期望值）：

    * ``meta.identity`` —— 现存那份记录自称的 runId / head / startedAt；
    * 解析时把 ``expect_head`` 交下去 ⇒ 记录若自称在**另一个 HEAD** 上产生，
      这一步就进 ``issues``（不必等第四腿的摘要比）。

    ⚠ 记录是旧格式（没有 identity）⇒ ``identity`` 为空 dict，
      **不是**错误也不是"一致"——第四腿据此走"比不了"的说明通道。
    """
    try:
        import _write_e2e_evidence as we
        from _run_records import read_identity, summarize_run_records
    except Exception as exc:  # noqa: BLE001 - 读不到记录就是"判不了"，不是"对上了"
        return None if not isinstance(evidence, dict) else {"error": repr(exc)[:160]}
    meta, rows, issues, source = we.resolve_run_records(
        rc=evidence.get("exitCode"), args=evidence.get("args") or "",
        run_meta=None, run_records=None,
        expect_head=(evidence.get("git") or {}).get("head"),
        not_after=evidence.get("timestamp"))
    return {"source": source, "issues": list(issues),
            "summary": summarize_run_records(rows) if rows else {},
            "meta": {"exitCode": meta.get("exitCode"), "withE2E": meta.get("withE2E"),
                     "identity": read_identity(meta)}}


def load_json(rel: str, root: str = _ROOT):
    p = os.path.join(root, rel)
    try:
        with open(p, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


# --------------------------------------------------------------------------- #
# 判据（**纯函数**：`--selftest` 与实跑共用同一份，喂假数据即可验判别力）
# --------------------------------------------------------------------------- #
def same_build(left: str | None, right: str | None) -> bool:
    """构建号**按段比数值** ⇒ 抗住 exe 的 FileVersion 存不下前导零那一族（A15）。

    `2026.11.01.1214`（语义源）与 `2026.11.1.1214`（exe 资源里读出来的）是**同一版**；
    缺任何一侧 ⇒ False（"比不了"绝不等于"对上了"）。
    """
    if not left or not right:
        return False
    a, b = str(left).split("."), str(right).split(".")
    if len(a) != len(b):
        return False
    return all(int(x) == int(y) for x, y in zip(a, b))


def _mtime_iso(rel: str, root: str) -> str | None:
    p = os.path.join(root, rel)
    if not os.path.isfile(p):
        return None
    return _dt.datetime.fromtimestamp(os.path.getmtime(p)).isoformat(timespec="seconds")


def reconcile(evidence: dict | None, live: dict) -> tuple[list[str], list[str], list[str]]:
    """四条腿的判定 ⇒ `(问题清单, 说明清单, 判不了清单)`。

    * ``problems`` 非空 ⇒ **判红**；
    * ``unjudged`` 非空（且 problems 空）⇒ **第三态：本轮判不了**（退出码 2，不当通过）。

    【§262 · A-32③】第四腿为何要第三态：live 若是**半程快照**（批次被砍），
    它不属于任何一轮 ⇒ 拿它去比「摘要是不是这一轮的」必然报「有一份不是这一轮的」；
    结果虾然也是红，但**因说错了** ⇒ 下一个人会照错的因去改判据。而回退归档又是禁忌的静默假绿。

    `live` = `{"build":…, "sha256":…, "reason":…, "noteBuild":…, "recordsMeta":…,
              "recordsMtime":…}`（实跑由读盘填，自检由合成 dict 喂）。
    """
    problems: list[str] = []
    notes_out: list[str] = []
    unjudged: list[str] = []
    if not isinstance(evidence, dict):
        return ["读不到凭据文件"], notes_out, unjudged
    snap = evidence.get("dist")
    rc_ev = evidence.get("exitCode")
    verdict = evidence.get("verdict")
    executed = bool(evidence.get("wpsE2EExecuted"))

    # ---- ⓪ 凭据自身的自洽（rc / verdict / 是否跑了真机）----
    if verdict == "EXECUTED" and (rc_ev != 0 or not executed):
        problems.append("凭据 verdict=EXECUTED 但 exitCode=%r / wpsE2EExecuted=%r"
                        "⇒『通过』与读数不自洽" % (rc_ev, executed))
    # 【§368 · S5】第四态：跑了、rc=0，但**有套件被跳过** ⇒ 只算部分执行。
    #   这条既要"承认它合法"（不得当非法值），也要"钉住它不自相矛盾"：
    #   没有跳过清单的 PARTIAL 是**凭空降级**（同样会让凭据失真），必须判红。
    if verdict == "EXECUTED-PARTIAL":
        if rc_ev != 0 or not executed:
            problems.append("凭据 verdict=EXECUTED-PARTIAL 但 exitCode=%r / wpsE2EExecuted=%r"
                            "⇒『部分执行』与读数不自洽" % (rc_ev, executed))
        _sk = evidence.get("skippedSuites") or (evidence.get("suites") or {}).get("skipped") or []
        if not _sk:
            problems.append("凭据 verdict=EXECUTED-PARTIAL 却说不清**哪些套件被跳过**"
                            "（skippedSuites 与 suites.skipped 都空）⇒ 降级没有依据")
    if verdict == "EXECUTED-FAILED" and rc_ev == 0:
        problems.append("凭据 verdict=EXECUTED-FAILED 但 exitCode=0 ⇒ 结论与 rc 相反")

    # ---- ① 有没有产物快照（写侧是 §183 才加的 ⇒ 旧凭据必须被看见，而不是被放过）----
    if not isinstance(snap, dict) or not snap.get("build"):
        if live.get("build"):
            problems.append(
                "dist **有**交付 exe（%s）而凭据**没有**产物快照 ⇒ 这份凭据写于快照字段"
                "之前（或写侧被绕过），无法证明它证的是哪份字节 ⇒ 重跑真机批次后重写凭据"
                % live["build"])
        else:
            notes_out.append("凭据没有产物快照，dist 也不在场 ⇒ 两缺，只判次序与自洽那两条")
        snap = {}

    # ---- ② 凭据 ⇄ dist 字节 ----
    if snap.get("build") and live.get("build"):
        if not same_build(snap["build"], live["build"]):
            problems.append("凭据证的是 exe 版本 %s，而 dist 现在是 %s ⇒ **旧凭据给新字节背书**"
                            % (snap["build"], live["build"]))
        if snap.get("sha256") and live.get("sha256") and snap["sha256"] != live["sha256"]:
            problems.append("exe 的 sha256 变了（凭据 %s… ／ 现在 %s…）⇒ 版本号没动但**字节动了**"
                            % (snap["sha256"][:12], live["sha256"][:12]))
        elif snap.get("sha256") and not live.get("sha256"):
            problems.append("凭据记了 sha256，现在却读不到 dist 的 sha256（%s）⇒ 无从对账"
                            % live.get("reason", ""))
    elif snap.get("build") and not live.get("build"):
        problems.append("凭据证的是 exe %s，而 dist 里**没有**交付 exe（%s）⇒ 交付面已消失"
                        % (snap["build"], live.get("reason", "")))

    # ---- ③ dist ⇄ 最新发布说明 ----
    if live.get("build"):
        if live.get("noteBuild") is None:
            notes_out.append("docs/release 里没有发布说明 ⇒ 尚未正式发版，第三腿无从比（如实记录）")
        elif not same_build(live["build"], live["noteBuild"]):
            problems.append("最新发布说明说的是 %s，而 dist 里的 exe 是 %s ⇒ 三者不是同一轮"
                            % (live["noteBuild"], live["build"]))

    # ---- ④ 摘要的可复现性（**不是**"records 必须比凭据旧"）----
    #      写完凭据之后再跑主套件是**正常操作**，而主套件必然把实时 records 覆写成
    #      `withE2E=false` ⇒ 拿 mtime 判红等于把常态判成缺陷（这种守卫活不过一轮）。
    #      正确的问句：凭据里那份摘要，今天还能不能从 live **或**归档里原样复现一份？
    ev_sum = evidence.get("suites")
    rep_ = live.get("recordsResolve")
    if isinstance(ev_sum, dict) and ev_sum:
        if not isinstance(rep_, dict) or rep_.get("error"):
            problems.append("第四腿判不了：读不到逐套件记录（%s）⇒ 凭据摘要无从复现"
                            % (rep_.get("error") if isinstance(rep_, dict) else "None"))
        elif rep_.get("source") == "partial":
            # 【§262 · A-32③】半程快照 ⇒ **本腿判不了**：不红（红线是「有一份不是这一轮的」，
            # 而这里根本没有「本轮的一份」），也不绿（不许拿半程计数冒充摘要）。
            unjudged.append("④ 逐套件记录：live 是**半程快照**（批次没跑完）⇒ 本腿无法判定"
                            "（不拿它当本轮记录比，也不回退归档）")
        elif rep_.get("issues"):
            problems.append("逐套件记录与凭据不同轮：%s（来源=%s）"
                            % ("；".join(rep_["issues"]), rep_.get("source")))
        elif rep_.get("summary") != ev_sum:
            problems.append("凭据摘要 %s 与现存记录（来源=%s）的 %s **对不上** ⇒ 有一份不是这一轮的"
                            % (ev_sum, rep_.get("source"), rep_.get("summary")))
        else:
            notes_out.append("摘要可从 **%s** 复现（total=%s passed=%s）"
                             % (rep_["source"], ev_sum.get("total"), ev_sum.get("passed")))
    elif executed and not (isinstance(ev_sum, dict) and ev_sum):
        notes_out.append("凭据跑了真机但**没挂**逐套件摘要 ⇒ 第四腿只能核对 rc 与 withE2E 那两条")
    if isinstance(rep_, dict) and not rep_.get("error") and rep_.get("source") != "partial":
        m = rep_.get("meta") or {}
        if m and m.get("exitCode") != rc_ev:
            problems.append("被采信那份记录的 exitCode=%r 与凭据的 %r 不一致 ⇒ 摘要**不是这一轮**的"
                            % (m.get("exitCode"), rc_ev))
        if m and bool(m.get("withE2E")) != executed:
            problems.append("被采信那份记录的 withE2E=%r 与凭据 wpsE2EExecuted=%r 不一致"
                            "⇒「跑没跑真机」两说" % (m.get("withE2E"), executed))
        # ---- 【§265 · A-32②】**同一批次**：凭据抄下的身份 ⇄ 现存记录自称的身份 ----
        #   为什么这条不可省：上面两条（exitCode / withE2E）只能区分"结果类别"，
        #   而**两次都是 rc=0 的真机批次**在它们上面完全重合 ⇒ 上一轮的摘要可以
        #   原样冒充这一轮。runId 是写侧当时的事实、凭据又是从那份记录抄的
        #   ⇒ 两者不等就等于说"凭据引用的那份记录已经不在了"。
        ev_ident = evidence.get("recordsIdentity")
        rep_ident = m.get("identity")
        ev_ident = ev_ident if isinstance(ev_ident, dict) else {}
        rep_ident = rep_ident if isinstance(rep_ident, dict) else {}
        run_ev, run_rep = ev_ident.get("runId"), rep_ident.get("runId")
        if run_ev and run_rep:
            if run_ev != run_rep:
                problems.append("凭据引用的是批次 **%s**，而现在这份记录属于批次 **%s**"
                                "⇒ 有一份不是这一轮的（凭据那份摘要已无从复现）"
                                % (run_ev, run_rep))
        else:
            # 「比不了」既不是"一致"也不是"不一致" ⇒ 说出来，但不判红
            # （旧凭据 / 旧格式记录确实没有这个字段，追溯判红就是逼人改历史）。
            notes_out.append("轮次身份比不了（凭据 recordsIdentity=%s，现存记录 identity=%s）"
                             "⇒ 本腿只能靠 exitCode / withE2E / 摘要那三条"
                             % ("有" if run_ev else "无", "有" if run_rep else "无"))
        head_ev = ev_ident.get("head")
        head_rep = rep_ident.get("head")
        if head_ev and head_rep and not _same_head(head_ev, head_rep):
            problems.append("凭据那份记录自称在 HEAD %s 产生，现存记录自称 %s"
                            "⇒ 记录被换过（或凭据不是从这份记录抄的）"
                            % (str(head_ev)[:12], str(head_rep)[:12]))
    return problems, notes_out, unjudged


# --------------------------------------------------------------------------- #
# 判别力自检（合成输入，不碰真实 dist / logs）
# --------------------------------------------------------------------------- #
SUM = {"total": 300, "passed": 300, "failed": [], "skipped": []}


def _good_evidence():
    return {"exitCode": 0, "verdict": "EXECUTED", "wpsE2EExecuted": True,
            "timestamp": "2026-11-03T12:39:15", "suites": dict(SUM),
            "dist": {"build": "2026.11.3.2034", "sha256": "a" * 64}}


def _good_live():
    return {"build": "2026.11.3.2034", "sha256": "a" * 64, "noteBuild": "2026.11.3.2034",
            "recordsResolve": {"source": "live", "issues": [], "summary": dict(SUM),
                               "meta": {"exitCode": 0, "withE2E": True}},
            "reason": ""}


def selftest() -> int:
    """11 格：一致必须绿，每种坏必须**各红各的**（禁止恒真 / 禁止一条红冒充另一条）。"""
    cases = [
        ("干净一致 ⇒ 零问题", _good_evidence(), _good_live(), False),
        ("sha 变了（版本号没动）⇒ 红", _good_evidence(), {**_good_live(), "sha256": "b" * 64}, True),
        ("build 不同 ⇒ 红", _good_evidence(), {**_good_live(), "build": "2026.11.3.9999"}, True),
        ("最新发布说明是另一版 ⇒ 红", _good_evidence(),
         {**_good_live(), "noteBuild": "2026.11.2.1427"}, True),
        ("没有发布说明（尚未发版）⇒ 不红，只记一条说明", _good_evidence(),
         {**_good_live(), "noteBuild": None}, False),
        ("被采信记录的 rc 与凭据不一致 ⇒ 红", _good_evidence(),
         {**_good_live(),
          "recordsResolve": {"source": "live", "issues": [], "summary": dict(SUM),
                             "meta": {"exitCode": 1, "withE2E": True}}}, True),
        ("实时记录被主套件覆写 ⇒ 回退归档 ⇒ **不红**（常态，F-3 的原设计）", _good_evidence(),
         {**_good_live(),
          "recordsResolve": {"source": "archive", "issues": [], "summary": dict(SUM),
                             "meta": {"exitCode": 0, "withE2E": True}}}, False),
        ("摘要与记录对不上 ⇒ 红", _good_evidence(),
         {**_good_live(),
          "recordsResolve": {"source": "live", "issues": [],
                             "summary": {"total": 299, "passed": 299, "failed": [],
                                         "skipped": []},
                             "meta": {"exitCode": 0, "withE2E": True}}}, True),
        ("记录自己说不同轮（issues 非空）⇒ 红", _good_evidence(),
         {**_good_live(),
          "recordsResolve": {"source": "live", "issues": ["记录与本轮不符"],
                             "summary": dict(SUM),
                             "meta": {"exitCode": 0, "withE2E": True}}}, True),
        ("凭据没快照而 dist 在场 ⇒ 红（旧凭据不许冒充有快照）",
         {k: v for k, v in _good_evidence().items() if k != "dist"}, _good_live(), True),
        ("凭据没快照且 dist 也不在场 ⇒ 不红（干净检出，两缺）",
         {k: v for k, v in _good_evidence().items() if k != "dist"},
         {**_good_live(), "build": None, "sha256": None, "reason": "没 exe"}, False),
        ("verdict=EXECUTED 但 rc=1 ⇒ 红（自洽腿）",
         {**_good_evidence(), "exitCode": 1}, _good_live(), True),
        ("前导零版本（2026.11.03 vs 2026.11.3）⇒ **不误伤**",
         {**_good_evidence(), "dist": {"build": "2026.11.03.2034", "sha256": "a" * 64}},
         {**_good_live(), "build": "2026.11.3.2034"}, False),
        ("凭据文件读不到 ⇒ 红（不是「跳过」；调用方负责先把「没有凭据文件」分流成 SKIP）",
         None, _good_live(), True),
        # 【§262 · A-32③】半程快照：**不判红**（本腿判不了），且不能读成通过
        ("live 是半程快照 ⇒ 不判红（第三态）", _good_evidence(),
         {**_good_live(), "recordsResolve": {"source": "partial", "issues": [], "summary": {},
                                           "meta": {"partial": True}}}, False),
        # 【§265 · A-32②】同一批次：**两次都是 rc=0** 的批次靠 runId 区分
        #   （前三格都相等：rc=0 / withE2E=true / 摘要相同 ⇒ 旧判据完全重合）
        ("凭据引用的 runId 与现存记录不同 ⇒ 红（rc 与摘要都一样也不放过）",
         {**_good_evidence(), "recordsIdentity": {"runId": "R-1", "head": "a" * 40}},
         {**_good_live(), "recordsResolve": {"source": "live", "issues": [], "summary": dict(SUM),
                                            "meta": {"exitCode": 0, "withE2E": True,
                                                     "identity": {"runId": "R-2",
                                                                  "head": "a" * 40}}}},
         True),
        ("runId 相同（同一批次）⇒ 不红",
         {**_good_evidence(), "recordsIdentity": {"runId": "R-1", "head": "a" * 40}},
         {**_good_live(), "recordsResolve": {"source": "live", "issues": [], "summary": dict(SUM),
                                            "meta": {"exitCode": 0, "withE2E": True,
                                                     "identity": {"runId": "R-1",
                                                                  "head": "a" * 40}}}},
         False),
        ("runId 相同但 head 不一致 ⇒ 红（记录被换过 / 凭据不是从这份抄的）",
         {**_good_evidence(), "recordsIdentity": {"runId": "R-1", "head": "a" * 40}},
         {**_good_live(), "recordsResolve": {"source": "live", "issues": [], "summary": dict(SUM),
                                            "meta": {"exitCode": 0, "withE2E": True,
                                                     "identity": {"runId": "R-1",
                                                                  "head": "b" * 40}}}},
         True),
        # 【§368 · S5】第四态 EXECUTED-PARTIAL：合法降级（不得当非法值），
        #   但**必须说得出哪些套件被跳过** —— 否则是"凭空降级"，同样让凭据失真。
        ("verdict=EXECUTED-PARTIAL + 跳过清单 ⇒ 合法（不红）",
         {**_good_evidence(), "verdict": "EXECUTED-PARTIAL",
          "skippedSuites": ["E2E 甲"]}, _good_live(), False),
        ("verdict=EXECUTED-PARTIAL 却说不清哪些套件被跳过 ⇒ 红",
         {**_good_evidence(), "verdict": "EXECUTED-PARTIAL"}, _good_live(), True),
        ("verdict=EXECUTED-PARTIAL 但 rc≠0 ⇒ 红（『部分执行』与失败不自洽）",
         {**_good_evidence(), "verdict": "EXECUTED-PARTIAL", "exitCode": 1,
          "skippedSuites": ["E2E 甲"]},
         {**_good_live(), "recordsResolve": {"source": "live", "issues": [], "summary": dict(SUM),
                                            "meta": {"exitCode": 1, "withE2E": True}}}, True),
    ]
    bad = 0
    for name, ev, live, want_problem in cases:
        problems, notes, unjudged = reconcile(ev, live)
        got = bool(problems)
        ok = got == want_problem
        print("  %s %s%s" % ("PASS" if ok else "FAIL", name,
                             ("  ← " + problems[0][:120]) if problems else
                             (("  · " + notes[0][:80]) if notes else "")))
        bad += 0 if ok else 1
    # 【§262 · A-32③】半程快照只判「不红」不够：读成「通过」同样是错 ⇒ 必须显式报「判不了」
    _p, _n, _u = reconcile(_good_evidence(), {**_good_live(), "recordsResolve": {
        "source": "partial", "issues": [], "summary": {}, "meta": {"partial": True}}})
    ok_u = (not _p) and bool(_u)
    print("  %s 半程快照 ⇒ 显式报「本腿判不了」（problems 空 + unjudged 非空）"
          % ("PASS" if ok_u else "FAIL"))
    bad += 0 if ok_u else 1
    # 【§265 · A-32②】**"比不了"不许沉默**：旧格式（凭据与记录都没有身份）不判红，
    #   但必须留一条说明 —— 否则"这一格其实没核"会被读成"核过了没问题"（A24 同族）。
    _p2, _n2, _u2 = reconcile(_good_evidence(), _good_live())
    ok_n2 = (not _p2) and any("轮次身份比不了" in x for x in _n2)
    print("  %s 旧格式（无身份）⇒ 不判红，但必须显式说「身份比不了」"
          % ("PASS" if ok_n2 else "FAIL"))
    bad += 0 if ok_n2 else 1

    # 同一把尺子还要能"只错一条也红"：把干净输入的每个字段逐个打破 ⇒ 至少各自被抓到一次
    for field, mut in [("sha256", {"sha256": "f" * 64}), ("build", {"build": "2020.1.1.1"}),
                       ("noteBuild", {"noteBuild": "2020.1.1.1"}),
                       ("recordsResolve.meta",
                        {"recordsResolve": {"source": "live", "issues": [], "summary": dict(SUM),
                                            "meta": {"exitCode": 1, "withE2E": True}}}),
                       ("recordsResolve.summary",
                        {"recordsResolve": {"source": "live", "issues": [],
                                             "summary": {"total": 1, "passed": 1, "failed": [],
                                                         "skipped": []},
                                             "meta": {"exitCode": 0, "withE2E": True}}})]:
        one = {**_good_live(), **mut}
        if not reconcile(_good_evidence(), one)[0]:
            print("  FAIL 单独打破 %s 没被抓到（判据对该字段无判别力）" % field)
            bad += 1
    # ---- 两格"尺子"专项：**真造两份发布说明文件名**，断言最新那按数值段取 ----
    import tempfile
    tmp = tempfile.mkdtemp(prefix="_recon_selftest_")
    try:
        rel_note = os.path.join(tmp, NOTE_DIR)
        os.makedirs(rel_note, exist_ok=True)
        for nm in ("发布说明_2026.9.6.1452.md", "发布说明_2026.11.2.2034.md",
                   "发布说明_2026.10.31.2006.md"):
            with open(os.path.join(rel_note, nm), "w", encoding="utf-8") as fh:
                fh.write("x\n")
        got = latest_note_build(tmp)
        ok = got == "2026.11.2.2034"
        print("  %s latest_note_build 按数值段取最新（字典序会取成 2026.9.6.1452）⇒ %s"
              % ("PASS" if ok else "FAIL", got))
        bad += 0 if ok else 1
        ok2 = (same_build("2026.11.03.2034", "2026.11.3.2034")
               and not same_build("2026.11.3.2034", "2026.11.3.2035"))
        print("  %s same_build：前导零不误伤 + 末段不同必须判不同 ⇒ %s"
              % ("PASS" if ok2 else "FAIL", (ok2,)))
        bad += 0 if ok2 else 1
    finally:
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)
    print("----- selftest：%d/%d 格符合预期 -----" % (len(cases) + 9 - bad, len(cases) + 9))
    return 1 if bad else 0


# --------------------------------------------------------------------------- #
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="真机凭据三方对账（凭据 ⇄ dist 字节 ⇄ 最新发布说明）")
    ap.add_argument("--selftest", action="store_true", help="判别力自检（合成输入，不碰真实盘）")
    ap.add_argument("--json", action="store_true", help="输出机器可读结果")
    args = ap.parse_args(list(sys.argv[1:] if argv is None else argv))
    if args.selftest:
        return selftest()

    evidence = load_json(EVIDENCE_REL)
    if evidence is None:
        # 干净检出 / 本机从没跑过真机 ⇒ **显式 SKIP**（铁律②），不当通过也不当缺陷
        print("EVIDENCE=ABSENT ⇒ 判不了（没有 %s）" % EVIDENCE_REL.replace(os.sep, "/"))
        print("RECONCILE=SKIP rc=2")
        return 2
    exe_path = os.path.join(_ROOT, "dist", DELIVERY_EXE)
    build, sha, why = exe_build_and_sha(exe_path)
    live = {"build": build, "sha256": sha, "reason": why,
            "noteBuild": latest_note_build(),
            "recordsResolve": resolve_records(evidence)}
    problems, notes, unjudged = reconcile(evidence, live)
    if args.json:
        print(json.dumps({"problems": problems, "notes": notes,
                          "unjudged": unjudged, "live": {
            k: v for k, v in live.items() if k != "recordsMeta"}},
            ensure_ascii=False, indent=2))
        return 1 if problems else 0
    print("===== _verify_evidence_reconciliation =====")
    print("  凭据  : verdict=%s rc=%s head=%s"
          % (evidence.get("verdict"), evidence.get("exitCode"),
             (evidence.get("git") or {}).get("head", "")[:7]))
    snap = evidence.get("dist") or {}
    print("  快照  : build=%s sha=%s…" % (snap.get("build"), (snap.get("sha256") or "")[:12]))
    print("  dist  : build=%s sha=%s… %s" % (build, (sha or "")[:12], ("(" + why + ")") if why else ""))
    print("  发布说明: %s" % live["noteBuild"])
    _rr = live["recordsResolve"] or {}
    print("  records: 来源=%s meta=%s issues=%s"
          % (_rr.get("source"), _rr.get("meta"), _rr.get("issues") or "（无）"))
    _eid = evidence.get("recordsIdentity") or {}
    _rid = (_rr.get("meta") or {}).get("identity") or {}
    print("  批次身份: 凭据=%s ／ 现存记录=%s %s"
          % (_eid.get("runId") or "（旧凭据没记）", _rid.get("runId") or "（旧格式没记）",
             "（同一批）" if (_eid.get("runId") and _eid.get("runId") == _rid.get("runId"))
             else ""))
    for n in notes:
        print("  · %s" % n)
    if problems:
        for p in problems:
            print("  FAIL %s" % p)
        print("RECONCILE=FAIL rc=1")
        return 1
    if unjudged:
        for u in unjudged:
            print("  SKIP %s" % u)
        print("RECONCILE=SKIP rc=2（本轮判不了 —— 不当通过）")
        return 2
    print("RECONCILE=OK rc=0")
    return 0


if __name__ == "__main__":
    try:
        for _st in (sys.stdout, sys.stderr):
            getattr(_st, "reconfigure", lambda **_k: None)(errors="replace")
    except Exception:  # noqa: BLE001
        pass
    raise SystemExit(main())
