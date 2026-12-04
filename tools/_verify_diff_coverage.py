"""增量（diff）覆盖率守卫（【R1-1】2026-10-19）。

**为什么需要它**（评审报告 R1-1 / 优化路线图 §二 R1-1）：

本仓的覆盖率棘轮是**总量百分比**（src 84 / web 85）。这个机制有个**结构性缺陷**：
分母会随新增源文件一起变大，于是**加代码会被误伤**。实测（2026-10-19，基线
src 5595 语句 / 840 未覆盖 / 85%）：

===========================  ==================
本次变更                       变更后总覆盖率
===========================  ==================
+200 语句，覆盖 50%           **83.78% ⇒ 判红**
+500 语句，覆盖 50%           82.12% ⇒ 判红
+2000 语句，覆盖 80%          **83.67% ⇒ 判红**
===========================  ==================

注意第三行：**新增代码覆盖得相当好，照样判红**。这会产生两个反向激励 ——
"别写代码"、或"用 `# pragma: no cover` 刷分母"。后者尤其恶劣：
它把"覆盖率"从度量变成了可被刷的数字。

**行业标准解法是 diff coverage（增量覆盖率）**：总量棘轮保留（但只升不降），
另立一条「**本次变更行**的覆盖率 ≥ 阈值」。本工具实现后者。

**口径**（与本仓既有判据同源）：

  · 变更行 = ``git diff -U0 <base>...HEAD`` 的**新增侧**行号（只算新增/修改，
    删除的行不参与 —— 删代码不降低覆盖率）；
  · 覆盖判定读 pytest-cov 的 **JSON 报告**（``--cov-report=json:...``）：
    ``executed_lines`` 算已覆盖，``missing_lines`` 算未覆盖；
  · **既不在 executed 也不在 missing 的行** = 非可执行行（空行/注释/续行）
    ⇒ **不计入分母**（coverage.py 的行集合本就不含它们）；
  · 分母为 0（本次没有可执行的新增行）⇒ **判绿**并注明"无新增可执行行"
    （不是"跳过了判据"，是真的没有可判的东西）。

**退出码**：

  * ``0`` —— 增量覆盖率达标（或本次无可判的新增行）；
  * ``1`` —— **判红**：增量覆盖率不足 / 产物缺失 / git 失败；
  * ``2`` —— **显式 SKIP**：**基线提交取不到**（本仓铁律：环境缺失必须显式跳过，
    既不静默假绿、也不留一个"永久红"的门禁）。

**用法**::

    python tools/_verify_diff_coverage.py --coverage-json coverage.json \\
        --base origin/master --source src/monitor_tool --threshold 90
    python tools/_verify_diff_coverage.py --selftest

**判别力**（本仓纪律：守卫必须自证会红）：``--selftest`` 用**合成**的
coverage.json + 合成 diff，验证四类形态：

  ① 新增行全部被覆盖        ⇒ 判绿
  ② 新增行有未被覆盖的      ⇒ **判红**（并点名行号）
  ③ 无任何变更行            ⇒ 判绿（注明"无新增可执行行"）
  ④ 基线取不到              ⇒ 退出码 2（显式 SKIP，不是判绿）
"""
from __future__ import annotations

# 控制台编码兜底（2026-07-20 多角色审查）：中文 Windows 控制台默认 cp936，
# 打印 ✓/✗/⇒ 这类字符会 UnicodeEncodeError ⇒ 守卫“崩”与“判红”不可分。
# 只把“无法编码”降级为替换符（**不改编码本身**，中文仍可读）。
try:
    import sys as _sys_c
    for _st_c in (_sys_c.stdout, _sys_c.stderr):
        getattr(_st_c, "reconfigure", lambda **_k: None)(errors="replace")
except Exception:  # noqa: BLE001 — 启动期兜底，失败不影响脚本本身
    pass


import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# 公共脚手架（tools/_lib.py）。显式自举 sys.path：脚本式运行时 sys.path[0] 已是
# tools/，但被 importlib 当模块加载时不是 —— 自举一行省掉一类「换个入口就 ImportError」。
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _lib  # noqa: E402 — 产物新鲜度判据的单源实现（同一语义不在两处写）

# git diff 的 hunk 头：@@ -old_start,old_count +new_start,new_count @@
_HUNK_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")
# diff 里的文件头：--- a/xxx / +++ b/xxx
_FILE_RE = re.compile(r"^\+\+\+ b/(.+)$")


# --------------------------------------------------------------------------- #
# 纯函数区（便于判别力自检注入，不依赖真实 git 状态）
# --------------------------------------------------------------------------- #
def parse_diff(diff_text: str) -> dict[str, set[int]]:
    """解析 ``git diff -U0`` 文本 ⇒ ``{仓库相对路径: {新增侧行号集合}}``。

    只取**新增侧**行：删除的行不该拖低覆盖率（删代码不是"没测"）。
    非 ``.py`` 文件与 ``/dev/null`` 一律跳过。
    """
    out: dict[str, set[int]] = {}
    cur: str | None = None
    for line in (diff_text or "").splitlines():
        if line.startswith("+++ "):
            m = _FILE_RE.match(line)
            cur = None
            if m:
                p = m.group(1).strip()
                if p != "/dev/null" and p.endswith(".py"):
                    cur = p.replace("\\", "/")
                    out.setdefault(cur, set())
            continue
        if line.startswith("--- ") or line.startswith("diff --git"):
            if not line.startswith("--- "):
                cur = None
            continue
        if cur is None:
            continue
        m = _HUNK_RE.match(line)
        if m:
            start = int(m.group(1))
            count = int(m.group(2)) if m.group(2) is not None else 1
            if count > 0:
                out[cur].update(range(start, start + count))
    return {k: v for k, v in out.items() if v}


def load_coverage(path: str) -> dict[str, dict]:
    """读 pytest-cov 的 JSON 报告 ⇒ ``{文件: {executed_lines, missing_lines}}``。

    键统一成**仓库相对路径**（正斜杠），与 git diff 的路径形态对齐。
    """
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    files = data.get("files") or {}
    out: dict[str, dict] = {}
    for raw, rec in files.items():
        p = str(raw).replace("\\", "/")
        if p.startswith("./"):
            p = p[2:]
        out[p] = {
            "executed": set(rec.get("executed_lines") or []),
            "missing": set(rec.get("missing_lines") or []),
        }
    return out


def judge(changed: dict[str, set[int]],
          coverage: dict[str, dict],
          threshold: float) -> tuple[int, str, list[str]]:
    """判定增量覆盖率。返回 ``(rc, why, details)``。

    * rc=0 达标（或本次无可判的新增行）；
    * rc=1 不足；
    * rc=2 **口径失配**（变更范围与覆盖报告**完全对不上**）⇒ 显式 SKIP。

    ``details`` 逐条列出未覆盖的新增行（供人直接定位）。
    """
    covered = 0
    uncovered: list[str] = []
    in_scope = 0
    for rel in sorted(changed):
        rec = coverage.get(rel)
        if rec is None:
            # 该文件不在覆盖报告里 ⇒ 它没被 --cov 纳入（口径外），不是"没测到"
            continue
        if not (rec["executed"] or rec["missing"]):
            # 报告里**有**这个文件名、却**没有任何行数据** ⇒ 它根本没描述这个文件
            # （schema 不符 / 该文件未被 --cov 收集）⇒ **不算"在口径内"**。
            # 这一条是「假绿洞」的另一半：只看文件名会把它当成"在口径内、只是没判到行"。
            continue
        in_scope += 1
        for ln in sorted(changed[rel]):
            if ln in rec["executed"]:
                covered += 1
            elif ln in rec["missing"]:
                uncovered.append("%s:%d" % (rel, ln))
    total = covered + len(uncovered)

    # 【2026-10-19 接手方修复 · 假绿洞】**变更范围与覆盖报告完全对不上 ⇒ 显式 SKIP，
    # 绝不判绿**。原先这里只有「一行都没判到 ⇒ 绿」，于是下面两种情况会**静默假绿**：
    #   ① 覆盖报告用了别的 schema（例如键名不是 executed_lines/missing_lines）；
    #   ② `--cov` 的口径压根没覆盖到本次变更的目录（如改了 web/ 却只测了 src/）。
    # 这两种情况下**本轮根本没有产出增量覆盖率证据** —— 报「PASS（不适用）」等于
    # 把「没测」说成「测了且达标」，正是本仓要消灭的假绿。
    # （部分文件在口径内、部分在外时仍照常判定：口径外的那部分不计入分母。）
    if changed and in_scope == 0:
        return 2, ("变更范围与覆盖报告**完全不匹配**（%d 个变更文件都不在报告里）"
                   "⇒ 本轮不判增量覆盖率" % len(changed)), []
    if total == 0:
        return 0, "本次没有可判的新增可执行行（增量覆盖率不适用）", []
    pct = covered * 100.0 / total
    if pct + 1e-9 < threshold:
        why = ("增量覆盖率 %.2f%% < 阈值 %.0f%%（已覆盖 %d 行 / 未覆盖 %d 行）"
               % (pct, threshold, covered, len(uncovered)))
        return 1, why, uncovered[:40]
    return 0, ("增量覆盖率 %.2f%% ≥ 阈值 %.0f%%（已覆盖 %d 行 / 未覆盖 %d 行）"
               % (pct, threshold, covered, len(uncovered))), []


# --------------------------------------------------------------------------- #
# git 交互
# --------------------------------------------------------------------------- #
def _git(args: list[str]) -> tuple[int, str]:
    p = subprocess.run(["git"] + args, cwd=str(ROOT), capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def resolve_base(base: str) -> tuple[str | None, str]:
    """把 ``--base`` 解析成提交 sha。返回 ``(sha, 原因)``；sha 为 None ⇒ 取不到。"""
    rc, out = _git(["rev-parse", "--verify", "-q", base + "^{commit}"])
    if rc != 0:
        return None, "基线 %r 解析不到（%s）" % (base, (out or "").strip().splitlines()[:1])
    sha = (out or "").strip().splitlines()[0].strip()
    return (sha or None), ""


def changed_lines(base: str, source: str) -> tuple[dict[str, set[int]] | None, str]:
    """``git diff -U0 base...HEAD -- <source>`` ⇒ 变更行集合。"""
    rc, out = _git(["diff", "--unified=0", base + "...HEAD", "--", source])
    if rc != 0:
        return None, "git diff 失败：%s" % (out or "").strip()[:200]
    return parse_diff(out), ""


# --------------------------------------------------------------------------- #
# 入口
# --------------------------------------------------------------------------- #
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="增量（diff）覆盖率守卫")
    ap.add_argument("--coverage-json", help="pytest-cov 的 JSON 报告路径")
    ap.add_argument("--base", default="origin/master", help="基线提交（ref 或 sha）")
    ap.add_argument("--source", default="src/monitor_tool", help="变更范围（路径前缀）")
    ap.add_argument("--threshold", type=float, default=90.0, help="增量覆盖率阈值（%%）")
    ap.add_argument("--selftest", action="store_true", help="判别力自检")
    args = ap.parse_args(argv)

    if args.selftest:
        return _selftest()

    if not args.coverage_json:
        print("用法：--coverage-json <coverage.json> [--base <ref>] [--source <path>]（或 --selftest）")
        return 2
    if not os.path.isfile(args.coverage_json):
        print("FAIL 覆盖报告不存在：%s" % args.coverage_json)
        return 1

    # 【§326】产物**新鲜度**：只读数值不问出处 ⇒ 谁手工留一份旧 coverage.json、
    # 之后改了源码却不重跑，本守卫就会拿过期数值判 PASS（「绿着但已失去判别力」）。
    # 判**红**而不是 SKIP：过期产物是「拿旧数据当证据」，必须响亮拦下。
    _stale, _why = _lib.artifact_staleness(args.coverage_json, args.source, str(ROOT))
    if _stale:
        print("FAIL %s" % _why)
        print("     ⇒ 这份产物不代表当前代码，拿它判增量覆盖率就是假绿。")
        print("       修法：删掉该产物，或重跑 `py -3 tools/dev.py precheck --base <基线>`。")
        return 1

    sha, why = resolve_base(args.base)
    if not sha:
        # 环境缺失 ⇒ **显式 SKIP**（退出码 2）。绝不静默放行（那是假绿），
        # 也绝不留一个"永久红"的门禁（那等于没有门禁）。
        print("SKIP 基线提交取不到 ⇒ 本次不判增量覆盖率：%s" % why)
        print("     （这不是「通过」：本轮**没有**产出增量覆盖率证据）")
        return 2

    changed, err = changed_lines(sha, args.source)
    if changed is None:
        print("FAIL %s" % err)
        return 1
    try:
        coverage = load_coverage(args.coverage_json)
    except Exception as exc:  # noqa: BLE001  产物坏了必须判红，不能当"没变更"
        print("FAIL 覆盖报告解析失败：%r" % (exc,))
        return 1

    rc, why, details = judge(changed, coverage, args.threshold)
    print("===== _verify_diff_coverage =====")
    print("  基线提交: %s" % sha[:12])
    print("  变更范围: %s" % args.source)
    print("  变更文件: %d 个" % len(changed))
    if details:
        print("----- 未覆盖的新增行（前 %d 条）-----" % len(details))
        for d in details:
            print("  MISS %s" % d)
    if rc == 0:
        print("----- 结果：PASS（%s）-----" % why)
    elif rc == 2:
        # 口径失配 ⇒ **显式 SKIP**，绝不报 PASS（那是假绿：没测 ≠ 测了且达标）
        print("SKIP %s" % why)
        print("     （这不是「通过」：本轮**没有**产出增量覆盖率证据）")
    else:
        print("----- 结果：FAIL（%s）-----" % why)
    return rc


# --------------------------------------------------------------------------- #
# 判别力自检
# --------------------------------------------------------------------------- #
def _selftest() -> int:
    """四类形态：①全覆盖⇒绿 ②有未覆盖⇒红 ③无变更⇒绿 ④基线取不到⇒退出码 2。"""
    problems: list[str] = []

    # 合成 diff：新增 3 行（10/11/12），改动 1 行（20）
    diff = (
        "diff --git a/src/x.py b/src/x.py\n"
        "--- a/src/x.py\n"
        "+++ b/src/x.py\n"
        "@@ -9,0 +10,3 @@\n"
        "+a\n"
        "+b\n"
        "+c\n"
        "@@ -20 +23 @@\n"
        "-old\n"
        "+new\n"
    )
    changed = parse_diff(diff)
    if changed.get("src/x.py") != {10, 11, 12, 23}:
        problems.append("parse_diff 解析错误：%r" % (changed,))

    cov_all = {"src/x.py": {"executed": {10, 11, 12, 23}, "missing": set()}}
    cov_part = {"src/x.py": {"executed": {10, 11}, "missing": {12, 23}}}
    cov_none = {"src/x.py": {"executed": set(), "missing": {10, 11, 12, 23}}}

    # ① 全部被覆盖 ⇒ 绿
    rc, why, _ = judge(changed, cov_all, 90.0)
    if rc != 0:
        problems.append("注入①「新增行全覆盖」竟判红：%s" % why)

    # ② 有未覆盖 ⇒ 红，且 details 点名行号
    rc, why, details = judge(changed, cov_part, 90.0)
    if rc == 0:
        problems.append("注入②「新增行未覆盖」竟判绿 —— 守卫无判别力")
    if not any("src/x.py:12" in d for d in details):
        problems.append("注入②的 details 没点名未覆盖行：%r" % (details,))

    # ③ 无变更 ⇒ 绿（不是红）
    rc, why, _ = judge({}, cov_none, 90.0)
    if rc != 0:
        problems.append("注入③「无变更」竟判红：%s" % why)

    # ④ 基线取不到 ⇒ 退出码 2（显式 SKIP）
    sha, _why = resolve_base("__不存在的基线__")
    if sha is not None:
        problems.append("注入④「基线取不到」竟解析出提交 —— 守卫会误判")

    # ⑤ 覆盖报告里**一个**变更文件都没有 ⇒ 口径失配 ⇒ 显式 SKIP（rc=2），
    #    **不是**判绿（本轮根本没产出增量覆盖率证据，报 PASS 就是假绿）。
    rc, why, _ = judge(changed, {}, 90.0)
    if rc != 2:
        problems.append("注入⑤「变更范围与覆盖报告完全不匹配」竟判 rc=%s（应为 2=显式 SKIP）" % rc)

    # ⑥ **部分**文件在口径内 ⇒ 照常判定（口径外的那部分不计入分母，不算失配）。
    cov_half = {"src/x.py": {"executed": {10, 11, 12, 23}, "missing": set()}}
    changed_half = dict(changed)
    changed_half["src/other.py"] = {5, 6}
    rc, why, _ = judge(changed_half, cov_half, 90.0)
    if rc != 0:
        problems.append("注入⑥「部分文件在口径内」竟判 rc=%s（应为 0：口径外文件不计入分母）" % rc)

    # ⑦ 【§326】产物新鲜度：过期产物必须被识别为 stale —— 否则「手工留一份旧
    #    coverage.json、之后改源码不重跑」就是一条假绿通道（守卫拿旧数值判 PASS）。
    #    ⚠ 造**真文件 + 真 mtime**（不 mock mtime）：本判据就是在比 mtime，
    #    用 mock 等同于让判据自己证明自己（本仓红线「拿读侧函数自读自比」）。
    with tempfile.TemporaryDirectory() as _td:
        _r = Path(_td)
        _pkg = _r / "src" / "pkg"
        _pkg.mkdir(parents=True)
        _py = _pkg / "m.py"
        _py.write_text("x = 1\n", encoding="utf-8")
        _art = _r / "cov.json"
        _art.write_text("{}", encoding="utf-8")
        os.utime(_py, (1_600_000_000, 1_600_000_000))
        os.utime(_art, (1_500_000_000, 1_500_000_000))   # 产物更旧
        _st, _why = _lib.artifact_staleness(str(_art), "src/pkg", str(_r))
        if not _st:
            problems.append("注入⑦「产物比源码旧」竟判新鲜 —— 假绿通道还在：%s" % _why)
        os.utime(_art, (1_700_000_000, 1_700_000_000))   # 产物更新
        _st2, _why2 = _lib.artifact_staleness(str(_art), "src/pkg", str(_r))
        if _st2:
            problems.append("注入⑦「产物比源码新」竟判过期 —— 误红：%s" % _why2)
        # 覆盖面写错 ⇒ 必须 fail-closed（不能读成「新鲜」）
        _st3, _why3 = _lib.artifact_staleness(str(_art), "src/not-here", str(_r))
        if not _st3:
            problems.append("注入⑦「覆盖面不存在」竟判新鲜 —— fail-closed 破了：%s" % _why3)

    print("===== _verify_diff_coverage --selftest =====")
    if problems:
        print("----- 结果：FAIL -----")
        for p in problems:
            print("  FAIL %s" % p)
        return 1
    print("  ①全覆盖⇒绿 ②有未覆盖⇒红(点名行号) ③无变更⇒绿 ④基线取不到⇒SKIP(2) "
          "⑤口径完全不匹配⇒SKIP(2) ⑥部分在口径内⇒照常判定 "
          "⑦产物过期⇒拦下/新鲜⇒放行/覆盖面不存在⇒fail-closed ✓")
    print("----- 结果：PASS -----")
    return 0


if __name__ == "__main__":
    sys.exit(main())
