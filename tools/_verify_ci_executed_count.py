"""CI 侧「某个套件其实一条都没执行」的检测（【R1-2】2026-10-19）。

**为什么需要它**（评审报告 P3 / 路线图 R1-2）：
``pytest`` 的「整文件跳过」返回 **rc=0** —— 退出码根本不编码「一条都没执行」。
本地通道（``tests/run_all_tests.py``）早就为此建了判据（T14b/T14g：逐套件子进程 +
``executed == 0`` 即红 + 跳过凭据登记），但 **CI 通道没有**：
CI 直接跑单进程 ``pytest tests`` ⇒ 某个套件整体被跳过时，日志里照样是
「963 passed」⇒ **「看不见的未覆盖」**。
《质量流程手册》T14d 写的是「CI 侧 per-file 统计必须落地」—— 本工具就是那条落地。

**本工具做什么**：把 CI 产出的 junit XML（**必须** ``-o junit_family=xunit1``）
解析成**逐文件**计数，与「应执行文件清单」做**双向差集**：

  · 清单里有、但 ``executed == 0`` ⇒ 判红
    （除非有**未过期**的跳过凭据 ``tests/_skip_declared.py::SKIP_DECLARED``）；
  · **部分跳过**（``executed > 0`` 且 ``skipped > 0``，【A-37 · WP-05】2026-12-27）⇒
    逐条核对 junit 里的 skip 文案：**内联四要素**或**登记在册的已知跳过点**
    （``_skip_declared.SKIP_SITES``，按 ``文件::用例名``，到期作废）二者任一才放行；
    取不到逐条文案 / 条数对不上 ⇒ 判红（「无法核对」不是「没问题」）。
    ⚠ 此前这里只要 ``executed > 0`` 就 ``continue`` ⇒ 新加一个 ``skipif`` 就能把一条用例
    永远静默跳过，而 CI 照绿（全面审查 R2-20）。
  · junit 里有、但不在清单里 ⇒ 判红（防「删套件 / 改文件名绕过」）；
  · 登记了凭据、但那个文件其实**执行了** ⇒ 判红（**凭据过期/陈旧**，
    双向校验：否则过期凭据会永远躺在表里）。

**口径与本地通道严格同源**（避免两套真相）：

  · ``executed = passed + failed``（**不含 error**：error 是「没跑成的」，
    不是「跑过的」；``skipped`` 亦不计入）—— 与 ``run_all_tests.parse_counts_line``
    完全一致；
  · 跳过凭据的判定直接 **import** ``tests/_skip_declared.py``（单一真值源），
    本工具**不自己**实现一套。

**用法**::

    python tools/_verify_ci_executed_count.py --junit <junit.xml>
    python tools/_verify_ci_executed_count.py --junit <xml> --expected-dir web/backend/tests
    python tools/_verify_ci_executed_count.py --selftest

**判别力**（本仓纪律：守卫必须自证会红）：``--selftest`` 构造四份合成 junit，
逐条验证「零执行文件 / 无凭据 / 清单外文件 / 陈旧凭据」四种注入都会判红，
且正常样本判绿。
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
import importlib.util
import os
import sys
import tempfile
import xml.etree.ElementTree as ET
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TESTS_DIR = ROOT / "tests"


# --------------------------------------------------------------------------- #
# 加载共享判据（不自己实现一套）
# --------------------------------------------------------------------------- #
def _load_module(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


def _load_skip_declared():
    """加载 ``tests/_skip_declared.py``（跳过凭据的**单一真值源**）。

    走 importlib 而非普通 import：``tests/`` 不是包，且本工具可能被从任意
    cwd 调用（CI 里 cwd = 仓库根，但本地手跑未必）。
    """
    return _load_module(TESTS_DIR / "_skip_declared.py", "_skip_declared")


def _expected_suites() -> set[str]:
    """「应执行文件清单」= 已提交的 ``SUITES`` 列表（**不是**文件系统扫描）。

    为什么必须是**已提交的清单**而不是扫目录：若按目录现扫，删掉一个套件文件
    它就自动从清单里消失 ⇒ 守卫永远发现不了「删套件绕过」。清单进版本库，
    删文件就成了**可见的 diff**。
    """
    mod = _load_module(TESTS_DIR / "run_all_tests.py", "_rt")
    return {"tests/%s" % name for _, name, _ in mod.SUITES}


def _expected_dir(rel_dir: str) -> set[str]:
    """「应执行文件清单」= 指定目录下的 ``test_*.py``（用于后端契约套件）。

    ⚠ 该口径**不防**「删套件绕过」（清单来自文件系统）；主套件走 ``SUITES``
    （已提交清单）才有那个能力。
    """
    d = ROOT / rel_dir
    if not d.is_dir():
        return set()
    return {"%s/%s" % (rel_dir.replace("\\", "/"), p.name)
            for p in sorted(d.glob("test_*.py"))}


# --------------------------------------------------------------------------- #
# junit 解析
# --------------------------------------------------------------------------- #
def _norm(path: str) -> str:
    """规范化路径：反斜杠 → 正斜杠，并去掉 ``./`` 前缀。

    ⚠ 必须规范化：Windows 上 junit 的 ``file`` 属性是 ``tests\\test_x.py``
    （**反斜杠**），Linux 上是 ``tests/test_x.py`` —— 不归一则两个平台的守卫
    行为不同（CI runner 是 Windows，本机也是 Windows，但文档/示例是 Linux 形态）。
    """
    p = str(path or "").replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    return p


def parse_junit(path: str) -> dict[str, dict[str, int]]:
    """解析 junit XML（xunit1）→ ``{归一化文件路径: {passed,failed,error,skipped}}``。

    xunit1 的每个 ``<testcase>`` 带 ``file`` 属性；xunit2 **没有**该属性
    （《质量流程手册》T14d 已记：必须显式 ``-o junit_family=xunit1``）。
    没有 ``file`` 属性的 testcase 归到 ``"(unknown)"`` 桶 —— 由调用方判红。
    """
    out: dict[str, dict[str, int]] = {}
    # 来源受控：本仓 pytest 自己产出的 junit XML（非客户输入）⇒ 行级豁免；若改吃外部 junit 须换 defusedxml
    root = ET.parse(path).getroot()  # nosec B314
    for case in root.iter("testcase"):
        f = _norm(case.get("file") or "(unknown)")
        slot = out.setdefault(f, {"passed": 0, "failed": 0, "error": 0, "skipped": 0})
        if case.find("failure") is not None:
            slot["failed"] += 1
        elif case.find("error") is not None:
            slot["error"] += 1
        elif case.find("skipped") is not None:
            slot["skipped"] += 1
        else:
            slot["passed"] += 1
    return out


def parse_junit_skip_reasons(path: str) -> dict[str, list[str]]:
    """解析 junit 里每个文件的 **skip reason**（xunit1 的 ``<skipped message="…">``）。

    【§104 轮 · 2026-10-25】为什么需要它（实测依据）：
    共享登记表 ``SKIP_DECLARED`` 表达不了「**这个文件在本机执行、在 CI 全跳过**」
    —— 登记 ⇒ 本地反向校验判红；不登记 ⇒ 本守卫判红。⇒ 凭据必须**跟着 skip 走**：
    ``tests/conftest.py`` 把 WPS-COM 环境失败转成 skip 时，四要素已**内联进文案**
    ⇒ 而 junit XML **完整携带**该文案（实测：``<skipped message="【环境跳过】…
    四要素：原因=…责任人=…补跑=…复核=…">``）⇒ 本守卫据此判定「整文件空转**有凭据**」。

    与 :func:`parse_junit` 分开实现：那个的返回值是**纯计数**（多处消费），
    这里另起一份，避免改动既有返回结构。
    """
    out: dict[str, list[str]] = {}
            # 来源受控：本仓 pytest 自己产出的 junit XML（非客户输入）⇒ 行级豁免；若改吃外部 junit 须换 defusedxml
    root = ET.parse(path).getroot()  # nosec B314
    for case in root.iter("testcase"):
        f = _norm(case.get("file") or "(unknown)")
        skipped = case.find("skipped")
        if skipped is None:
            continue
        msg = skipped.get("message") or (skipped.text or "")
        out.setdefault(f, []).append(msg)
    return out


def parse_junit_skipped_cases(path) -> dict[str, list[tuple[str, str]]]:
    """解析 junit 里每个文件**逐条**被跳过的用例 ⇒ ``{文件: [(用例名, skip 文案)]}``。

    【A-37 · WP-05】与 :func:`parse_junit_skip_reasons` 的区别：那个只收文案（给「整文件
    全跳过」用），这里**连用例名一起收** —— 部分跳过要按 ``文件::用例名`` 查登记表。
    参数化用例的 ``name`` 带 ``[…]`` 后缀，原样返回（查表时再去掉）。
    """
    out: dict[str, list[tuple[str, str]]] = {}
            # 来源受控：本仓 pytest 自己产出的 junit XML（非客户输入）⇒ 行级豁免；若改吃外部 junit 须换 defusedxml
    root = ET.parse(path).getroot()  # nosec B314
    for case in root.iter("testcase"):
        skipped = case.find("skipped")
        if skipped is None:
            continue
        f = _norm(case.get("file") or "(unknown)")
        msg = skipped.get("message") or (skipped.text or "")
        out.setdefault(f, []).append((case.get("name") or "", msg))
    return out


# --------------------------------------------------------------------------- #
# 判定
# --------------------------------------------------------------------------- #
def _partial_skip_problems(rel: str, c: dict[str, int], skipped_cases, skip_mod,
                           now=None, site_groups=None, site_registry=None) -> tuple[list[str], str | None]:
    """核对一个「部分跳过」文件里每一条被跳过用例的凭据 ⇒ ``(problems, note)``。

    放行条件（任一）：文案内联四要素；``文件::用例名`` 登记在册且所在组未过期 ——
    判定**单源**在 ``tests/_skip_declared.py::skip_site_verdict``，这里不另写一套。
    取不到逐条文案 / 条数对不上 ⇒ 判红（无法核对 ≠ 没问题）。
    """
    cases = (skipped_cases or {}).get(rel)
    if not cases:
        return ["%s：跳过 %d 条，但 junit 里取不到逐条 skip 文案 —— 部分跳过无法核对凭据"
                % (rel, c["skipped"])], None
    if len(cases) != c["skipped"]:
        return ["%s：跳过计数 %d 与逐条 skip 文案数 %d 对不上 —— 无法核对凭据"
                % (rel, c["skipped"], len(cases))], None
    bad = [(name, msg) for name, msg in cases
           if skip_mod.skip_site_verdict(rel, name.split("[")[0], msg, now=now,
                                         groups=site_groups, sites=site_registry)[0] != "SKIPPED"]
    if bad:
        name, msg = bad[0]
        return ["%s：跳过 %d 条里有 %d 条没有凭据（既未内联四要素、也未登记在册）—— 例如 %s：%s"
                % (rel, len(cases), len(bad), name, msg[:120])], None
    return [], "%s：部分跳过 %d 条，凭据齐全" % (rel, len(cases))


def check(junit_counts: dict[str, dict[str, int]],
          expected: set[str],
          declared: dict[str, dict],
          now=None,
          skip_reasons: dict[str, list[str]] | None = None,
          skipped_cases: dict[str, list[tuple[str, str]]] | None = None,
          site_groups: dict[str, dict] | None = None,
          site_registry: dict[str, tuple[str, ...]] | None = None
          ) -> tuple[list[str], list[str]]:
    """返回 ``(problems, notes)``：problems 非空即判红。

    ``notes`` 记录「已凭据放行的全跳过 / 部分跳过文件」（信息，不是问题）。

    ``skip_reasons`` = junit 里各文件的 skip 文案（**内联凭据**通道，§104 轮）。
    缺省 None ⇒ 不启用该通道（判据更严：只认表里的凭据）。

    ``skipped_cases`` = junit 里各文件**逐条**被跳过的用例（``parse_junit_skipped_cases``）。
    部分跳过的文件缺它 ⇒ 判红（无法核对）。
    ``site_groups`` / ``site_registry`` 可注入（判别力自检用），缺省用 ``_skip_declared`` 的表。
    """
    problems: list[str] = []
    notes: list[str] = []
    skip_mod = _load_skip_declared()
    reasons = skip_reasons or {}
    # ---- ① 清单里有、但没执行 ----
    for rel in sorted(expected):
        c = junit_counts.get(rel)
        if c is None:
            problems.append("%s：junit 里没有这个文件（该套件**完全没跑**）" % rel)
            continue
        executed = c["passed"] + c["failed"]
        if executed > 0:
            # 【A-37 · WP-05】部分跳过也须凭据：此前这里直接 continue ⇒ 新加一个 `skipif`
            #   就能把一条用例永远静默跳过，而 CI 照绿。逐条核对；取不到文案时判红不猜。
            if c["skipped"] > 0:
                part, note = _partial_skip_problems(rel, c, skipped_cases, skip_mod, now,
                                                    site_groups, site_registry)
                problems.extend(part)
                if note:
                    notes.append(note)
            continue
        if c["error"] > 0:
            problems.append("%s：收集错误 %d（一条都没跑成）" % (rel, c["error"]))
            continue
        if c["skipped"] > 0:
            # 【§104 轮】先认**内联凭据**（skip 文案里的四要素）—— 共享表表达不了
            #   「本机执行 / CI 全跳过」这种形态（登记 ⇒ 本地反向校验红；不登记 ⇒
            #   本守卫红）⇒ 凭据必须跟着 skip 走（conftest 已内联四要素）。
            inline_verdict, inline_why = "RED", "无 skip 文案"
            for _r in reasons.get(rel, []):
                v, w = skip_mod.skip_reason_verdict(_r)
                if v == "SKIPPED":
                    inline_verdict, inline_why = v, w
                    break
            if inline_verdict == "SKIPPED":
                notes.append("%s：全跳过，凭据内联在 skip 文案里（%s）" % (rel, inline_why))
                continue
            # ⚠ 必须把**传入的** declared 传下去：调用方（判别力自检）可能持有
            #   一张临时注入凭据的表；本函数若去读模块级那张表，注入就看不见
            #   ⇒ 自检会假红（"有凭据却被判无凭据"）。
            verdict, why = skip_mod.skip_declared_verdict(rel, now=now, registry=declared)
            if verdict == "SKIPPED":
                notes.append("%s：全跳过，凭据有效（%s）" % (rel, why))
                continue
            problems.append("%s：全部跳过且无有效凭据（%s；skip 文案里也没有四要素）"
                            "—— 覆盖缺口不得沉默" % (rel, why))
            continue
        problems.append("%s：零用例（executed=0 & skipped=0 & error=0）" % rel)

    # ---- ② junit 里有、但不在清单里（防「删套件 / 改文件名绕过」）----
    for rel in sorted(junit_counts):
        if rel == "(unknown)":
            problems.append("junit 里有 %d 个 testcase **没有 file 属性**"
                            "（是否用了 xunit2？必须显式 -o junit_family=xunit1）"
                            % junit_counts[rel]["passed"])
            continue
        if rel not in expected:
            problems.append("%s：不在应执行清单里（可能被删/改名绕过，或未收录）" % rel)

    # ---- ③ 凭据反向校验：登记了却其实执行了 ⇒ 陈旧凭据 ----
    for rel in sorted(declared):
        if rel not in expected:
            problems.append("%s：凭据登记了一个**不在清单里**的文件（陈旧凭据）" % rel)
            continue
        c = junit_counts.get(rel) or {}
        if c.get("passed", 0) + c.get("failed", 0) > 0:
            problems.append("%s：登记了跳过凭据，但本次**实际执行了**（凭据陈旧）" % rel)
    return problems, notes


# --------------------------------------------------------------------------- #
# 入口
# --------------------------------------------------------------------------- #
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="CI 侧逐文件 executed 统计守卫")
    ap.add_argument("--junit", help="junit XML 路径（xunit1）")
    ap.add_argument("--expected-dir", default="",
                    help="应执行清单取该目录下的 test_*.py（用于后端契约套件）；"
                         "**不给**则用已提交的 SUITES 清单（主套件）")
    ap.add_argument("--selftest", action="store_true", help="判别力自检")
    args = ap.parse_args(argv)

    if args.selftest:
        return _selftest()

    if not args.junit:
        print("用法：--junit <junit.xml>（或 --selftest）")
        return 2
    if not os.path.isfile(args.junit):
        print("FAIL junit 文件不存在：%s" % args.junit)
        return 1

    # ⚠ 口径由「有没有给 --expected-dir」**唯一**决定 —— 曾经设计成
    #   `--expected suites|dir` + `--expected-dir` 两个开关，漏给 `--expected dir`
    #   时会静默按「主套件清单」去比契约套件 ⇒ 契约的 24 个文件全被报成
    #   「清单外文件」（实测踩过）。一个开关决定一件事，少一个能漏的组合。
    if args.expected_dir:
        expected = _expected_dir(args.expected_dir)
        if not expected:
            print("FAIL --expected-dir 下没有找到任何 test_*.py：%s" % args.expected_dir)
            return 1
    else:
        expected = _expected_suites()

    counts = parse_junit(args.junit)
    reasons = parse_junit_skip_reasons(args.junit)
    skipped_cases = parse_junit_skipped_cases(args.junit)
    declared = _load_skip_declared().SKIP_DECLARED
    problems, notes = check(counts, expected, declared, skip_reasons=reasons,
                            skipped_cases=skipped_cases)

    print("===== _verify_ci_executed_count =====")
    print("  junit 文件数（出现用例的）: %d" % len(counts))
    print("  应执行清单: %d 个" % len(expected))
    total_exec = sum(c["passed"] + c["failed"] for c in counts.values())
    print("  executed 合计（passed+failed）: %d" % total_exec)
    for n in notes:
        print("  [凭据放行] %s" % n)
    if problems:
        print("----- 结果：FAIL -----")
        for p in problems:
            print("  FAIL %s" % p)
        return 1
    print("----- 结果：PASS（清单内每个文件都执行了用例；跳过逐条有凭据；无清单外文件；无陈旧凭据）-----")
    return 0


# --------------------------------------------------------------------------- #
# 判别力自检
# --------------------------------------------------------------------------- #
def _write_junit(path: Path, cases: list[tuple[str, str] | tuple[str, str, str]]) -> str:
    """写一份合成 junit（xunit1）。

    cases = ``[(file, kind)]`` / ``[(file, kind, reason)]`` / ``[(file, kind, reason, name)]``；
    kind ∈ passed/failed/skipped/error。给了 reason 时写进
    ``<skipped message="…">``（与 pytest 真实产物同形，见 parse_junit_skip_reasons）；
    ``name`` 缺省为 ``t``（部分跳过要按用例名查登记表，故可指定）。
    """
    body = []
    for item in cases:
        f, kind = item[0], item[1]
        reason = item[2] if len(item) > 2 else ""
        name = item[3] if len(item) > 3 else "t"
        if kind == "skipped":
            child = '<skipped type="pytest.skip" message="%s">%s</skipped>' % (reason, reason)
        else:
            child = {"passed": "", "failed": "<failure/>",
                     "error": "<error/>", "skipped": "<skipped/>"}[kind]
        body.append('    <testcase classname="c" name="%s" file="%s">%s</testcase>'
                    % (name, f, child))
    xml = ('<?xml version="1.0" encoding="utf-8"?>\n'
           '<testsuites name="selftest">\n  <testsuite name="s" errors="0" failures="0" '
           'skipped="0" tests="%d">\n%s\n  </testsuite>\n</testsuites>\n'
           % (len(cases), "\n".join(body)))
    path.write_text(xml, encoding="utf-8")
    return str(path)


def _selftest() -> int:
    """判别力自检：各注入必须**判红**，正常样本必须**判绿**。

    注入点：
      ① 清单内文件 executed==0 且无凭据 ⇒ 红
      ② 清单内文件 executed==0 但**有**有效凭据 ⇒ 绿（放行）
      ③ junit 里有清单外文件 ⇒ 红
      ④ 登记了凭据但该文件**实际执行了** ⇒ 红（陈旧凭据）
      ⑤ 全跳过 + 文案内联四要素 ⇒ 绿（§104 内联凭据通道）
      ⑥ 全跳过 + 文案缺四要素 ⇒ 红
      ⑦–⑩【A-37 · WP-05】部分跳过：无凭据 ⇒ 红 / 内联四要素 ⇒ 绿 / 登记在册 ⇒ 绿、
        组过期 ⇒ 红、同文件未登记用例 ⇒ 红 / 取不到逐条文案 ⇒ 红
    """
    problems: list[str] = []
    expected = {"tests/test_a.py", "tests/test_b.py"}
    skip_mod = _load_skip_declared()
    saved = dict(skip_mod.SKIP_DECLARED)
    try:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)

            # ① 零执行、无凭据 ⇒ 红
            j = _write_junit(tmp / "j1.xml", [("tests/test_a.py", "passed")])
            p, _ = check(parse_junit(j), expected, {})
            if not p:
                problems.append("注入①「清单内文件零执行」竟判绿 —— 守卫无判别力")

            # ② 零执行 + 有效凭据 ⇒ 绿
            skip_mod.SKIP_DECLARED["tests/test_b.py"] = {
                "reason": "缺 Tk 环境", "who": "本机 Tk 补跑",
                "compensation": "发版前手跑补齐", "when": "2099-01-01"}
            j = _write_junit(tmp / "j2.xml", [("tests/test_a.py", "passed"),
                                             ("tests/test_b.py", "skipped")])
            p, notes = check(parse_junit(j), expected, skip_mod.SKIP_DECLARED)
            if p:
                problems.append("注入②「有有效凭据的全跳过」竟判红：%s" % p)
            if not notes:
                problems.append("注入②「有有效凭据的全跳过」未记入 notes（放行依据不可见）")

            # ③ 清单外文件 ⇒ 红
            j = _write_junit(tmp / "j3.xml", [("tests/test_a.py", "passed"),
                                             ("tests/test_x.py", "passed")])
            p, _ = check(parse_junit(j), expected, {})
            if not p:
                problems.append("注入③「清单外文件」竟判绿 —— 守卫无判别力")

            # ④ 陈旧凭据 ⇒ 红
            j = _write_junit(tmp / "j4.xml", [("tests/test_a.py", "passed"),
                                             ("tests/test_b.py", "passed")])
            p, _ = check(parse_junit(j), expected, skip_mod.SKIP_DECLARED)
            if not p:
                problems.append("注入④「陈旧凭据」竟判绿 —— 守卫无判别力")

            # 正常样本 ⇒ 绿
            j = _write_junit(tmp / "j5.xml", [("tests/test_a.py", "passed"),
                                             ("tests/test_b.py", "failed")])
            p, _ = check(parse_junit(j), expected, {})
            if p:
                problems.append("正常样本被判红：%s" % p)

            # ⑤【§104 轮】全跳过 + **skip 文案自带四要素** ⇒ 绿（内联凭据通道）
            #   这条通道存在的理由：共享表表达不了「本机执行 / CI 全跳过」——
            #   登记 ⇒ 本地反向校验红；不登记 ⇒ 本守卫红。
            _msg = ("【环境跳过】WPS COM 不可用 | 四要素：原因=…；责任人=…；"
                    "补跑=…；复核=…")
            j = _write_junit(tmp / "j6.xml", [("tests/test_a.py", "passed"),
                                               ("tests/test_b.py", "skipped", _msg)])
            p, notes = check(parse_junit(j), expected, {},
                             skip_reasons=parse_junit_skip_reasons(j))
            if p:
                problems.append("注入⑤「全跳过 + 文案带四要素」竟判红：%s" % p)
            if not notes:
                problems.append("注入⑤「全跳过 + 文案带四要素」未记入 notes（放行依据不可见）")

            # ⑥ 全跳过 + 文案**缺**四要素 ⇒ 红（不得静默放行）
            j = _write_junit(tmp / "j7.xml", [("tests/test_a.py", "passed"),
                                               ("tests/test_b.py", "skipped", "环境问题")])
            p, _ = check(parse_junit(j), expected, {},
                         skip_reasons=parse_junit_skip_reasons(j))
            if not p:
                problems.append("注入⑥「全跳过 + 文案缺四要素」竟判绿 —— 守卫无判别力")

            # ⑦【A-37 · WP-05】部分跳过（有执行也有跳过）+ 无凭据 + 未登记 ⇒ 红，且要点名用例
            _inline = "【环境跳过】… | 四要素：原因=…；责任人=…；补跑=…；复核=…"
            # 清单里两个文件都得在场（test_b 整文件通过，test_a 才是「部分跳过」的那个）
            _both = [("tests/test_a.py", "passed", "", "t_ok"), ("tests/test_b.py", "passed", "", "t_b")]
            _sk = ("tests/test_a.py", "skipped")
            j = _write_junit(tmp / "j8.xml", [*_both, _sk + ("生产模板不在场", "t_skip")])
            p, _ = check(parse_junit(j), expected, {}, skip_reasons=parse_junit_skip_reasons(j),
                         skipped_cases=parse_junit_skipped_cases(j))
            if not p:
                problems.append("注入⑦「部分跳过无凭据」竟判绿 —— 守卫无判别力")
            elif not any("t_skip" in x for x in p):
                problems.append("注入⑦判红了但没点名是哪条用例：%s" % p)

            # ⑧ 部分跳过 + 文案内联四要素 ⇒ 绿，且记 note
            j = _write_junit(tmp / "j9.xml", [*_both, _sk + (_inline, "t_skip")])
            p, notes = check(parse_junit(j), expected, {}, skip_reasons=parse_junit_skip_reasons(j),
                             skipped_cases=parse_junit_skipped_cases(j))
            if p:
                problems.append("注入⑧「部分跳过 + 内联四要素」竟判红：%s" % p)
            if not notes:
                problems.append("注入⑧ 未记入 notes（放行依据不可见）")

            # ⑨ 部分跳过 + 登记在册的已知跳过点 ⇒ 绿（参数化名按 `[` 前匹配）；
            #   ⑨b 组过期 ⇒ 红；⑨c 同文件里未登记的另一条 ⇒ 红（登记不是整文件通行证）
            _groups = {"G": {"reason": "缺夹具", "who": "维护者", "compensation": "补跑", "when": "2099-01-01"}}
            _sites = {"tests/test_a.py::t_skip": ("G",)}
            j = _write_junit(tmp / "j10.xml", [*_both, _sk + ("生产模板不在场", "t_skip[p1]")])
            _cases = parse_junit_skipped_cases(j)
            p, notes = check(parse_junit(j), expected, {}, skip_reasons=parse_junit_skip_reasons(j),
                             skipped_cases=_cases, now=date(2027, 1, 1),
                             site_groups=_groups, site_registry=_sites)
            if p or not notes:
                problems.append("注入⑨「部分跳过 + 登记在册」竟判红或没留痕：%s / %s" % (p, notes))
            _expired = {"G": dict(_groups["G"], when="2026-01-01")}
            p, _ = check(parse_junit(j), expected, {}, skip_reasons=parse_junit_skip_reasons(j),
                         skipped_cases=_cases, now=date(2027, 1, 1),
                         site_groups=_expired, site_registry=_sites)
            if not p:
                problems.append("注入⑨b「登记的组已过期」竟判绿 —— 凭据到期不作废")
            j = _write_junit(tmp / "j11.xml", [*_both, _sk + ("生产模板不在场", "t_other")])
            p, _ = check(parse_junit(j), expected, {}, skip_reasons=parse_junit_skip_reasons(j),
                         skipped_cases=parse_junit_skipped_cases(j), now=date(2027, 1, 1),
                         site_groups=_groups, site_registry=_sites)
            if not p:
                problems.append("注入⑨c「同文件里未登记的另一条用例」竟判绿 —— 登记成了整文件通行证")

            # ⑩ 部分跳过但取不到逐条文案 ⇒ 红（无法核对 ≠ 没问题）
            j = _write_junit(tmp / "j12.xml", [*_both, _sk + ("生产模板不在场", "t_skip")])
            p, _ = check(parse_junit(j), expected, {})
            if not p:
                problems.append("注入⑩「部分跳过但无逐条文案」竟判绿 —— 无法核对被读成通过")
    finally:
        skip_mod.SKIP_DECLARED.clear()
        skip_mod.SKIP_DECLARED.update(saved)

    print("===== _verify_ci_executed_count --selftest =====")
    if problems:
        print("----- 结果：FAIL -----")
        for p in problems:
            print("  FAIL %s" % p)
        return 1
    print("  注入①零执行/②有凭据/③清单外/④陈旧凭据 四种形态均判红；正常样本判绿 ✓")
    print("  注入⑤全跳过+文案带四要素判绿（内联凭据通道）/⑥文案缺四要素判红 ✓")
    print("  注入⑦部分跳过无凭据判红/⑧内联四要素判绿/⑨登记在册判绿·过期判红·未登记判红/⑩无逐条文案判红 ✓")
    print("----- 结果：PASS -----")
    return 0


if __name__ == "__main__":
    sys.exit(main())
