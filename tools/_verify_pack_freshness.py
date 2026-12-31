"""产物校验（PACK）这一环的凭据新鲜度与说法对账守卫（Wave 3 · W3-2）。

为什么是它（不是"再写一个凭据文件"）
------------------------------------
`release-gate` 每晚那一班**确实验**打包产物：探针步在两格里输出 `--with-pack`
（WPS 空闲 = `--with-e2e --with-pack`，被人工占用 = 只摘 `--with-e2e`），批次跑完把读数写进
`logs/e2e_evidence.json`（含 `verdict` / `args` / `dist` 产物快照）。§203 现量时抓到四处文档写着
「CI **从不跑** `--with-pack`」——那是**低报覆盖**（同一族里"高报"的反面，两者都会骗人）。
所以缺的不是凭据，而是**没人盯着这份凭据**：它新鲜吗？它背书的是现在这枚 exe 吗？
文档今天还在说别的吗？三问各一条判据。

判据
----
  F1 **输入面 fail-closed**：`logs/` 在（= 这是一台真跑过批次的工作机）而凭据读不到 / 解析不了 ⇒ 判红；
     `logs/` 根本不在 ⇒ 显式 **rc=2 跳过**并说明（CI 的新克隆就是这种，绝不当"验过"）。
  F2 **它到底验没验 PACK**：`verdict` 必须是 `EXECUTED` **且** `args` 里有 `--with-pack` ⇒
     否则判红并点名 `verdict` / `args` 原值（`SKIPPED` 不是通过，`--with-e2e` 单独跑也不含产物校验）。
  F3 **新鲜度**：`timestamp` 距 `now` ≤ `MAX_AGE_DAYS`（3 天）。上限的来源不是拍脑袋：`ci.yml` 的
     `schedule` cron 是 `0 18 * * *`（每日一次），3 天 = 每晚一班的两次缓冲 + 一天余量。
  F4 **它背书的是现在这枚字节吗**：凭据里的 `dist.build` / `dist.sha256` ⇄ 现在 `dist/` 里那枚 exe
     ——读法**直接 import `_verify_evidence_reconciliation` 的现成函数**（`exe_build_and_sha` ‖ `same_build`），
     不重写规则、不造第二套信任锚；`dist/` 不在场 ⇒ 这一格显式记 SKIP 并打印（不静默、也不算通过）。
  F5 **文档的说法 ⇄ `ci.yml` 的事实**：按 YAML 解析 `release-gate` —— `if` 必须含 `schedule` 与
     `workflow_dispatch`，且探针步的两处 `args` 输出里至少一处含 `--with-pack`；`on.schedule` 的
     cron 必须是合法 5 段表达式（`'0 18 * * *-'` 这类尾巴会让 Gitea 解析失败 ⇒ 夜间班次静默不跑）；
     同时全仓活动文档里
     **不许再出现**「CI 从不跑 `--with-pack`」这类已被证伪的覆盖范围句（§203 订正过一次，别再漂回去），
     并必须仍能读到一句带「`release-gate` 那一班」的实话（README ‖ CONTRIBUTING 至少一处）。
     ⇒ 这一条就是 §1.1g 里 W3-2 第④条要的「一句话 ⇄ 配置文件」对账：不做 = 下一轮又会漂。

退出码：`0` 全过 ‖ `1` 任一判据红 ‖ `2` 前置不满足（没有 `logs/`、YAML 解析器不在、CI 里没有该文件）。
用法：`py -3 tools/_verify_pack_freshness.py`（现取）‖ `--selftest`（判别力自检，合成树，不碰真仓）
      ‖ `--now 2030-01-01T00:00:00`（给 F3 一个可控时钟，让"超龄"这一格真的能被验到）。
"""
from __future__ import annotations

try:  # 控制台编码兜底：中文 Windows 默认 cp936，打印 ⇒/✗ 会 UnicodeEncodeError ⇒ 崩与判红不可分
    import sys as _sys_c

    for _st_c in (_sys_c.stdout, _sys_c.stderr):
        getattr(_st_c, "reconfigure", lambda **_k: None)(errors="replace")
except Exception:
    pass

import argparse
import datetime as _dt
import json
import os
import re
import sys
import tempfile

_TOOLS = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(_TOOLS)
sys.path.insert(0, _TOOLS)

# 产物读回与构建号比较**复用三方对账守卫的实现**（同一套口径 ⇒ 不造第二套信任锚）
import _verify_evidence_reconciliation as er

EVIDENCE_REL = er.EVIDENCE_REL
CI_REL = os.path.join(".gitea", "workflows", "ci.yml")
MAX_AGE_DAYS = 3                       # 来源见 docstring F3（cron 每日一次 + 缓冲）
FALSE_CLAIM_RE = re.compile(r"CI\s*\**\s*从不跑\s*`?--with-pack")
TRUE_CLAIM_RE = re.compile(r"release-gate[^\n]{0,40}那一班")


def _load_evidence(root: str) -> tuple[dict | None, str | None]:
    """读凭据 ⇒ `(内容, 失效原因)`；`logs/` 不在场是"环境不满足"，不是红。"""
    log_dir = os.path.join(root, "logs")
    if not os.path.isdir(log_dir):
        return None, "NO_LOGS_DIR"
    path = os.path.join(root, EVIDENCE_REL)
    if not os.path.isfile(path):
        return None, "凭据文件不在场：%s（本机有 logs/ 目录却没有凭据 ⇒ 要么批次没跑完写盘，要么被删）" % EVIDENCE_REL
    try:
        with open(path, "rb") as fh:
            return json.loads(fh.read().decode("utf-8", errors="replace")), None
    except (OSError, ValueError) as exc:
        return None, "凭据解析失败：%s" % exc


def _load_ci_doc(root: str) -> tuple[dict | None, str | None]:
    """按 YAML 解析整份 `ci.yml` ⇒ `(doc, 失效原因)`（grep 到的注释不算判据）。"""
    try:
        import yaml
    except ImportError:
        return None, "NO_YAML"
    path = os.path.join(root, CI_REL)
    if not os.path.isfile(path):
        return None, "读不到 %s ⇒ 判据没有扫描面" % CI_REL
    try:
        with open(path, "rb") as fh:
            doc = yaml.safe_load(fh.read().decode("utf-8", errors="replace"))
    except Exception as exc:
        return None, "ci.yml 解析失败：%s" % exc
    return (doc if isinstance(doc, dict) else {}), None


def parse_ci(root: str, doc: dict | None = None) -> tuple[dict | None, str | None]:
    """按 YAML 解析 `ci.yml` 的 `release-gate` ⇒ `(job, 失效原因)`（grep 到的注释不算判据）。"""
    if doc is None:
        doc, err = _load_ci_doc(root)
        if err:
            return None, err
    job = (doc or {}).get("jobs", {}).get("release-gate")
    if not isinstance(job, dict):
        return None, "ci.yml 里没有 jobs.release-gate ⇒ 这一班被改名或删了（文档那句要跟着改）"
    return job, None


# cron 五段（分 时 日 月 周）取值范围；周允许 7（周日）。
_CRON_RANGES = ((0, 59), (0, 23), (1, 31), (1, 12), (0, 7))


def _cron_field_problem(token: str, lo: int, hi: int) -> str | None:
    """校验 cron 单段（支持 ``*`` / ``a`` / ``a-b`` / ``*/n`` / ``a-b/n`` / 逗号列表）。"""
    if not token:
        return "空字段"
    for part in token.split(","):
        if not part:
            return "空列表项"
        main, slash, step = part.partition("/")
        if slash:
            if not step.isdigit() or int(step) < 1:
                return "步长非法 %r" % part
        if main == "*":
            continue
        if "-" in main:
            a, _, b = main.partition("-")
            if not (a.isdigit() and b.isdigit()) or "-" in b:
                return "范围非法 %r" % part
            av, bv = int(a), int(b)
            if av > bv or av < lo or bv > hi:
                return "范围越界 %r（允许 %d-%d）" % (part, lo, hi)
        elif main.isdigit():
            v = int(main)
            if v < lo or v > hi:
                return "取值越界 %r（允许 %d-%d）" % (part, lo, hi)
        else:
            return "无法解析 %r" % part
    return None


def cron_problem(expr: str) -> str | None:
    """校验 5 段 cron 表达式；合法返回 ``None``，否则返回问题描述（含非法字段）。"""
    fields = (expr or "").split()
    if len(fields) != 5:
        return "应为 5 段（分 时 日 月 周），实际 %d 段：%r" % (len(fields), expr)
    for i, (tok, (lo, hi)) in enumerate(zip(fields, _CRON_RANGES), 1):
        prob = _cron_field_problem(tok, lo, hi)
        if prob:
            return "第 %d 段 %s：%s" % (i, prob, tok)
    return None


def schedule_crons(doc: dict) -> tuple[list[str], str | None]:
    """取 ``ci.yml`` 的 ``on.schedule`` cron 列表；缺失/形状不对 ⇒ ``([], 原因)``。

    ⚠ PyYAML 按 YAML 1.1 会把裸 ``on`` 解析成布尔 ``True``（``ci.yml`` 里就是裸 ``on:``）
    ⇒ 两种键都要认，否则「读不到 schedule」会被误读成「没有 schedule」。
    """
    triggers = doc.get("on")
    if triggers is None:
        triggers = doc.get(True)
    if not isinstance(triggers, dict):
        return [], "ci.yml 没有 on 触发块 ⇒ schedule 无从校验"
    sched = triggers.get("schedule")
    if not isinstance(sched, list) or not sched:
        return [], "ci.yml 没有 schedule 触发块 ⇒ 夜间班次不成立"
    out: list[str] = []
    for item in sched:
        if isinstance(item, dict) and item.get("cron") is not None:
            out.append(str(item.get("cron")))
        else:
            out.append("")
    return out, None


def ci_pack_claims(job: dict, root: str | None = None) -> tuple[str, list[str]]:
    """从 `release-gate` 里取「触发条件」与两处 args 输出。

    WP-08 把 WPS 探针步下沉到 `tools/ci_wps_probe.sh`（args 输出去脚本里了）⇒
    有 ``root`` 时同时读该脚本的 ``args=`` 行；仍要求 ci.yml 的 release-gate
    确实引用它（否则「脚本写着」不等于「这班在跑」）。
    """
    cond = str(job.get("if") or "")
    args_out = []
    job_steps_text = ""
    for step in job.get("steps") or []:
        if not isinstance(step, dict):
            continue
        run = str(step.get("run") or "")
        job_steps_text += run + "\n"
        for line in run.splitlines():
            if "GITHUB_OUTPUT" in line and "args=" in line:
                args_out.append(line.strip())
    if root and "ci_wps_probe.sh" in job_steps_text:
        helper = os.path.join(root, "tools", "ci_wps_probe.sh")
        try:
            with open(helper, "rb") as fh:
                helper_text = fh.read().decode("utf-8", errors="replace")
        except OSError:
            helper_text = ""
        if not helper_text:
            # fail-closed：CI 调用该脚本但脚本不在场 ⇒ 判据失去对象（不静默通过）
            args_out.append("MISSING tools/ci_wps_probe.sh")
        for line in helper_text.splitlines():
            if "GITHUB_OUTPUT" in line and "args=" in line:
                args_out.append(line.strip())
    return cond, args_out


def scan_docs(root: str) -> tuple[list[str], list[str], int]:
    """活动文档面：假陈述的残留（红）+ 实话那句在不在（一条都没有 ⇒ 红）。"""
    false_hits: list[str] = []
    true_hits: list[str] = []
    scanned = 0
    for rel in ("README.md", "CONTRIBUTING.md", os.path.join("docs", "维护者指南.md"),
                os.path.join("docs", "项目总览.md"), os.path.join("docs", "故障排查Runbook.md")):
        path = os.path.join(root, rel)
        if not os.path.isfile(path):
            continue
        scanned += 1
        try:
            with open(path, "rb") as fh:
                text = fh.read().decode("utf-8", errors="replace")
        except OSError:
            continue
        for i, line in enumerate(text.replace("\r\n", "\n").split("\n"), 1):
            if FALSE_CLAIM_RE.search(line):
                false_hits.append("%s:%d" % (rel.replace(os.sep, "/"), i))
            if TRUE_CLAIM_RE.search(line):
                true_hits.append("%s:%d" % (rel.replace(os.sep, "/"), i))
    return false_hits, true_hits, scanned


def judge(root: str, now: _dt.datetime | None = None) -> tuple[int, list[str], list[str]]:
    """跑五判 ⇒ `(退出码, 判红项, 只列出不判红的说明)`。"""
    now = now or _dt.datetime.now()
    reds: list[str] = []
    notes: list[str] = []

    ev, why = _load_evidence(root)
    if why == "NO_LOGS_DIR":
        return 2, [], ["没有 logs/ 目录 ⇒ 这不是一台跑过批次的工作机，本守卫无扫描面（不等于通过）"]
    if why:
        return 1, ["F1 凭据读不到：%s" % why], []

    verdict = str(ev.get("verdict") or "")
    args = str(ev.get("args") or "")
    if verdict != "EXECUTED" or "--with-pack" not in args:
        _why = ""
        if verdict == "EXECUTED-PARTIAL":
            _why = ("（本轮有套件被跳过 ⇒ 凭据是**部分执行**，见 skippedSuites；"
                    "关掉占用后重跑真机方能转 EXECUTED）")
        reds.append("F2 这一轮**没有**验产物：verdict=%r ‖ args=%r（要 EXECUTED 且 args 含 --with-pack）%s"
                    % (verdict, args, _why))
    ts = str(ev.get("timestamp") or "")
    try:
        age = (now - _dt.datetime.fromisoformat(ts)).total_seconds() / 86400.0
    except ValueError:
        age = None
        reds.append("F3 凭据时间戳读不出：%r" % ts)
    if age is not None and age > MAX_AGE_DAYS:
        reds.append("F3 凭据已超龄：%.1f 天 > %d 天（夜间每班产一次 ⇒ 说明这几天没有成功的产物校验轮次）"
                    % (age, MAX_AGE_DAYS))
    elif age is not None:
        notes.append("凭据龄期 %.1f 天（上限 %d）‖ verdict=%s ‖ args=%s" % (age, MAX_AGE_DAYS, verdict, args))

    dist = ev.get("dist") or {}
    exe_rel = str(dist.get("exe") or "")
    exe_abs = os.path.join(root, *exe_rel.split("/")) if exe_rel else ""
    if exe_rel and os.path.isfile(exe_abs):
        live_build, live_sha, _live_note = er.exe_build_and_sha(exe_abs)
        if not er.same_build(str(dist.get("build") or ""), str(live_build or "")):
            reds.append("F4 凭据背书的是构建号 %r 的字节，而 dist 里现在是 %r ⇒ 这份凭据不给现在这枚 exe 背书"
                        % (dist.get("build"), live_build))
        elif live_sha and str(dist.get("sha256") or "") != live_sha:
            reds.append("F4 同一构建号但 sha256 不同（凭据 %s… ‖ 现在 %s…）⇒ 字节被换过"
                        % (str(dist.get("sha256"))[:8], live_sha[:8]))
        else:
            notes.append("F4 凭据与 dist 同一枚字节（%s ‖ sha %s…）" % (live_build, live_sha[:8]))
    else:
        notes.append("F4 记 SKIP：dist 里那枚 exe 不在场（%s）⇒ 不算通过，只报数" % (exe_rel or "未登记路径"))

    doc, derr = _load_ci_doc(root)
    job, cwhy = (None, derr) if derr else parse_ci(root, doc)
    if cwhy == "NO_YAML":
        # fail-closed：缺 PyYAML ⇒ 这条判据根本没跑（不是通过）。本仓门禁用 venv 解释器，
        # 它装得起 PyYAML；若走到了这里，应补装/换解释器而不是把 F5 静默跳过。
        reds.append("F5 本机没有 PyYAML ⇒ 解析不了 ci.yml（不 grep 注释充数）"
                    "—— 判据没跑成，按 fail-closed 判红；请用带 PyYAML 的 venv 解释器")
    elif cwhy:
        reds.append("F5 %s" % cwhy)
    else:
        crons, cerr = schedule_crons(doc or {})
        if cerr:
            reds.append("F5 %s" % cerr)
        else:
            bad = [(c, cron_problem(c)) for c in crons]
            bad = [(c, p) for c, p in bad if p]
            for c, p in bad:
                reds.append("F5 schedule cron 非法：%r ⇒ %s（cron 解析失败 ⇒ 夜间门禁永不触发）"
                            % (c, p))
            if not bad:
                notes.append("F5 schedule cron 合法：%s" % " ‖ ".join(crons))
        cond, outs = ci_pack_claims(job or {}, root)
        if "schedule" not in cond or "workflow_dispatch" not in cond:
            reds.append("F5 release-gate 的触发条件变了（%r）⇒ 文档那句「夜间/手动那一班」不再成立" % cond)
        if not any("--with-pack" in o for o in outs):
            reds.append("F5 release-gate 里两处 args 输出都不含 --with-pack 了：%s ⇒ 产物校验不在这班了，"
                        "文档与 README 的覆盖范围句必须一起改" % " ‖ ".join(outs) or "（一条都没找到）")
        else:
            notes.append("F5 ci.yml 侧成立：if=%s ‖ %d 处 args 输出含 --with-pack" % (cond, len(outs)))
        false_hits, true_hits, scanned = scan_docs(root)
        if false_hits:
            reds.append("F5 活动文档里又出现被证伪的覆盖范围句（CI 从不跑 --with-pack）：%s"
                        % " ‖ ".join(false_hits))
        if not true_hits:
            reds.append("F5 扫了 %d 份活动文档，没有一处还在说实话「产物校验只在 release-gate 那一班」⇒ "
                        "这句被删/改后本判据失去比对对象，宁可判红也别静默" % scanned)
        else:
            notes.append("F5 文档侧在位：%s（共扫 %d 份活动文档）" % (" ‖ ".join(true_hits[:3]), scanned))
    return (1 if reds else 0), reds, notes


def _write(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(text.replace("\n", "\r\n").encode("utf-8"))


def selftest() -> int:
    """合成一棵小树（凭据 + ci.yml + 两份文档），逐格验"改坏了会不会红"。"""
    rows: list[tuple] = []

    def tree(tmp: str, evidence: str | None, ci: str | None, readme: str) -> str:
        root = os.path.join(tmp, os.path.basename(tempfile.mkdtemp()))
        os.makedirs(os.path.join(root, "logs"), exist_ok=True)
        if evidence is not None:
            _write(os.path.join(root, EVIDENCE_REL), evidence)
        if ci is not None:
            _write(os.path.join(root, CI_REL), ci)
        _write(os.path.join(root, "README.md"), readme)
        return root

    good_ev = json.dumps({"verdict": "EXECUTED", "args": "--with-e2e --with-pack",
                          "timestamp": "2026-11-04T09:46:35", "dist": {"exe": "dist/nope.exe",
                                                                       "build": "2026.11.4.0906",
                                                                       "sha256": "aa"}},
                         ensure_ascii=False)
    good_ci = ("on:\n  schedule:\n    - cron: '0 18 * * *'\n"
               "jobs:\n  release-gate:\n    if: github.event_name == 'workflow_dispatch' "
               "|| github.event_name == 'schedule'\n    steps:\n      - name: 探针\n        run: |\n"
               "          echo \"args=--with-e2e --with-pack\" >> \"$GITHUB_OUTPUT\"\n"
               "          echo \"args=--with-pack\" >> \"$GITHUB_OUTPUT\"\n")
    good_doc = "# T\n\n产物校验只在 `release-gate` 那一班跑（夜间定时或手动）。\n"
    now = _dt.datetime(2026, 11, 5, 12, 0, 0)

    with tempfile.TemporaryDirectory() as tmp:
        rc, _reds, notes = judge(tree(tmp, good_ev, good_ci, good_doc), now)
        rows.append(("① 全绿基线（含 F4 因 exe 不在场而记 SKIP，不静默）", rc == 0
                     and any("SKIP" in n for n in notes)))

        # logs/ 在、凭据不在 ⇒ 这才是「有工作现场却没有凭据」的形状（区别于下一格的「没有 logs/」）
        root = tree(tmp, None, good_ci, good_doc)
        rc2, reds2, _n = judge(root, now)
        rows.append(("② 有 logs/ 却没凭据 ⇒ F1 判红（不静默放行）",
                     rc2 == 1 and any("F1" in r for r in reds2)))

        no_logs = os.path.join(tmp, "bare")
        os.makedirs(no_logs, exist_ok=True)
        rc3, _r3, n3 = judge(no_logs, now)
        rows.append(("③ 没有 logs/ ⇒ rc=2 显式跳过（绝不当通过）", rc3 == 2 and bool(n3)))

        skip_ev = good_ev.replace("EXECUTED", "SKIPPED")
        rc4, reds4, _n4 = judge(tree(tmp, skip_ev, good_ci, good_doc), now)
        rows.append(("④ verdict=SKIPPED ⇒ 判红（跳过不等于验过）",
                     rc4 == 1 and any("F2" in r for r in reds4)))

        pack_less = good_ev.replace("--with-e2e --with-pack", "--with-e2e")
        rc5, reds5, _n5 = judge(tree(tmp, pack_less, good_ci, good_doc), now)
        rows.append(("⑤ args 里没有 --with-pack ⇒ 判红（这一轮只跑真机，产物没验）",
                     rc5 == 1 and any("F2" in r for r in reds5)))

        old_ev = good_ev.replace("2026-11-04T09:46:35", "2026-10-20T09:46:35")
        rc6, reds6, _n6 = judge(tree(tmp, old_ev, good_ci, good_doc), now)
        rows.append(("⑥ 凭据超龄 ⇒ 判红（可控时钟喂进来，不是靠系统时间碰运气）",
                     rc6 == 1 and any("F3" in r for r in reds6)))

        ci_changed = good_ci.replace("|| github.event_name == 'schedule'", "")
        rc7, reds7, _n7 = judge(tree(tmp, good_ev, ci_changed, good_doc), now)
        rows.append(("⑦ ci.yml 的触发条件少了 schedule ⇒ 判红（文档那句失效）",
                     rc7 == 1 and any("F5" in r for r in reds7)))

        ci_nopack = good_ci.replace("args=--with-e2e --with-pack", "args=--with-e2e").replace(
            "args=--with-pack", "args=--with-e2e")
        rc8, reds8, _n8 = judge(tree(tmp, good_ev, ci_nopack, good_doc), now)
        rows.append(("⑧ 两处 args 输出都不含 --with-pack ⇒ 判红", rc8 == 1 and any("F5" in r for r in reds8)))

        rc9, reds9, _n9 = judge(tree(tmp, good_ev, good_ci,
                                     "# T\n\nCI 从不跑 `--with-pack`。\n"), now)
        rows.append(("⑨ 文档又写回被证伪的那句 ⇒ 判红", rc9 == 1 and any("F5" in r for r in reds9)))

        rc10, reds10, _n10 = judge(tree(tmp, good_ev, good_ci, "# T\n\n只字不提覆盖范围。\n"), now)
        rows.append(("⑩ 实话那句被删光 ⇒ 判红（宁可不静默，也不让判据对着空集自嗨）",
                     rc10 == 1 and any("F5" in r for r in reds10)))

        # ⑪/⑫（§554 · OPS-01/QA-01）：schedule cron 合法性与缺失面
        bad_cron_ci = good_ci.replace("cron: '0 18 * * *'", "cron: '0 18 * * *-'")
        rc11, reds11, _n11 = judge(tree(tmp, good_ev, bad_cron_ci, good_doc), now)
        rows.append(("⑪ schedule cron 带非法尾巴（'0 18 * * *-'）⇒ 判红（夜间门禁静默不跑）",
                     rc11 == 1 and any("F5" in r and "cron" in r for r in reds11)))

        no_sched_ci = good_ci.replace("  schedule:\n    - cron: '0 18 * * *'\n", "")
        rc12, reds12, _n12 = judge(tree(tmp, good_ev, no_sched_ci, good_doc), now)
        rows.append(("⑫ ci.yml 没有 schedule 触发块 ⇒ 判红（不静默当成当日班次）",
                     rc12 == 1 and any("F5" in r for r in reds12)))

    ok = 0
    for row in rows:
        name, passed = row[0], row[1]
        extra = row[2] if len(row) > 2 and not passed else ""
        print("  [%s] %s%s" % ("OK  " if passed else "FAIL", name, ("  —— " + extra) if extra else ""))
        ok += 1 if passed else 0
    print("[SELFTEST] %d/%d 格合预期" % (ok, len(rows)))
    return 0 if ok == len(rows) else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="产物校验（PACK）凭据新鲜度与说法对账（W3-2）")
    ap.add_argument("--selftest", action="store_true", help="判别力自检（合成树，不碰真仓）")
    ap.add_argument("--now", default=None, help="可控时钟（ISO），只用于自检/复现超龄那一格")
    args = ap.parse_args(argv)
    if args.selftest:
        return selftest()
    now = _dt.datetime.fromisoformat(args.now) if args.now else None
    rc, reds, notes = judge(ROOT, now)
    print("===== _verify_pack_freshness =====")
    for n in notes:
        print("  · %s" % n)
    for r in reds:
        print("  FAIL  %s" % r)
    print("----- 结果：%s -----" % {0: "PASS", 1: "FAIL", 2: "SKIP（无 logs/ 目录，不等于通过）"}[rc])
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
