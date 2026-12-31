# -*- coding: utf-8 -*-
"""跳过凭据的**内联通道**守卫（2026-11-03 · §181 · TODO A-11 的机制半边）。

要治的病
--------
`.2034` 那一晚真机批次整批红，根因是天气厂商 `archive-api` 返回 `503 overloaded`：
宏对「比 7 天更早」的日期必须走 archive，而真机夹具的日期钉在 2026-08 ⇒ **必然**走它。
第三方一抖，本地门禁就把它读成**我们的**回归。当时能做的只有等 + 重跑（约 70 分钟 + 一整批）。

`tests/run_all_tests.py` 的本地通道此前只有两态能用：

  · 脚本套件按铁律②「环境缺失 ⇒ 显式 SKIP（退出码 2）」返回 rc=2，而 `counts is None`
    那条路只看 rc ⇒ **FAIL**；「跑不了」与「跑挂了」在结论里长得一模一样。
  · pytest 套件整文件全跳过 ⇒ 只认 `SKIP_DECLARED` **那张长期表**：登记 ⇒ 真跑的那轮
    判「过期凭据」红，不登记 ⇒ 判「未登记的整文件跳过」红 ⇒ 表**表达不了**
    「本机常执行、本轮因环境全跳过」这种形态（§104 已为 CI 通道开过内联凭据这一味药，
    本地半边一直缺）。

修法（本文件逐条钉住，每条都做了「打坏必红」的变异验证，见开发日志 §181）
--------------------------------------------------------------------------
  ① 套件在自己的输出里打一行 `SKIP_CREDENTIAL: 原因=…；责任人=…；补跑=…；复核=…`
     ⇒ 本地通道据此判 **SKIPPED**（三态，`ok=False`，**绝不**等于 PASS）；
  ② 四要素**必须齐且非空**（先按分隔符切段、再要求每段以对应标记开头）——
     空话一行骗不到跳过名额；同字段出现两次也算不合格；
  ③ 只在「一条都没跑成」时看它：rc=1（真挂了）、rc=0（真绿了）、executed>0 全走不到 ⇒
     **本通道没有把红洗成灰的能力**（③ 是这批改动唯一真正危险的地方，故分向用例守）；
  ④ 表里登记了但**不合格**（缺字段 / 非环境原因 / 已过期）⇒ 仍判红，**不**用内联通道救它
     ——那是我们自己登记错了，必须看得见；
  ⑤ 对账（`_skip_reconcile`）是纯函数：内联凭据只对**本轮真的全 skip** 的那些有效，
     不进长期表，也不给没全 skip 的套件发名额。

跑法
----
    py -3 tests/test_inline_skip_credential.py            # 纯 CPU（含 6 次子进程冒烟，约 3s）
"""
from __future__ import annotations

import datetime
import json
import sys
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[1]
for _p in (_ROOT, _ROOT / "src", _ROOT / "tests"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import _skip_declared as sd  # noqa: E402
import run_all_tests as rat  # noqa: E402

#: 一条**合格**的凭据行（四要素齐、原因非空；故意不含任何 pytest 计数词）
CRED_LINE = ("SKIP_CREDENTIAL: 原因=天气上游 archive-api 过载，本机无法判定；"
             "责任人=A-11 断言归位的引入者；补跑=上游恢复后在有 WPS 的开发机复跑本套件；"
             "复核=每轮发版 Go/No-Go 核对 SKIPPED 数")


def _script(lines: list[str], code: int) -> str:
    """把「要打印的行 + 退出码」变成一段只依赖标准库的子进程脚本体。

    ⚠ 一律用 `json.dumps` 生成**字面量**而不用 `%r`：`repr` 会在串首多一个引号 ⇒
    `SKIP_CREDENTIAL:` 不再是该行的**开头** ⇒ 解析器按口径必须拒（这条如果写成 `%r`
    用例会假红，而且红得让人以为是解析器错了）。
    """
    return "".join("print(%s)\n" % json.dumps(x) for x in lines) + \
        "import sys; sys.exit(%d)\n" % code


def _run_suite(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, body: str,
               name: str = "fake_suite.py"):
    """在临时目录造一个「假套件」并让 `run_one` 真跑它（**真子进程**，不是替身）。

    · `_HERE` 指到 tmp：`run_one` 按 `_HERE/script` 找文件；
    · `_ROOT` 指到 tmp：失败落盘（`_dump_suite_output`）不污染真实 `logs/_suite_failures/`；
    · `_INLINE_SKIP_DECLARED` **换成一张干净表**：那是模块级累积容器，不隔离的话
      上一条用例记下的条目会被下一条看见（用例之间互相染绿 / 染红）。
    """
    (tmp_path / name).write_text(body, encoding="utf-8")
    monkeypatch.setattr(rat, "_HERE", str(tmp_path))
    monkeypatch.setattr(rat, "_ROOT", str(tmp_path))
    monkeypatch.setattr(rat, "_INLINE_SKIP_DECLARED", {})
    return lambda: rat.run_one("假套件", name, 60)


# --------------------------------------------------------------------------- #
# ① 口径同源：内联字段名必须由 CI 通道那批标记词推导，不许两处各写一份
# --------------------------------------------------------------------------- #
def test_inline_fields_are_derived_from_ci_channel_markers() -> None:
    """`_INLINE_CREDENTIAL_FIELDS` 与 `SKIP_REASON_MARKERS`/`SKIP_FIELDS` 逐位对齐。

    §104 的教训就是「同一语义两处各写一份 ⇒ 必漂」：CI 通道认 `原因=/责任人=/补跑=/复核=`，
    本地通道若把字段名另写一套，同一条凭据就会「CI 认、本地不认」（或反之），
    而两边都**绿得心安理得**。这条用例把配对关系钉死。
    """
    assert [m[:-1] for m in sd.SKIP_REASON_MARKERS] == \
        [cn for cn, _k in sd._INLINE_CREDENTIAL_FIELDS]
    assert [k for _cn, k in sd._INLINE_CREDENTIAL_FIELDS] == list(sd.SKIP_FIELDS)


# --------------------------------------------------------------------------- #
# ② 解析：四要素齐且非空才算凭据
# --------------------------------------------------------------------------- #
def test_format_and_parse_round_trip_keeps_every_field() -> None:
    """**往返**：`format_skip_credential` 写出来的行必须能被解析器逐字段读回。

    为什么单独立一条：写侧与读侧都在 `tests/_skip_declared.py`，但"同一文件"不等于
    "同一格式" —— 任何一侧改了分隔符或标记词，套件打出去的凭据就会**没人认**，
    现场表现为"明明 SKIP 了却判红"，而写它的人完全看不出是格式问题（本轮实测踩过：
    值里混进分隔符时，宽松正则会把下一段吞进来 ⇒ 空值也能骗过判定）。
    """
    line = sd.format_skip_credential("上游不通", "某位工程侧", "恢复后补跑", "2026-11-10")
    assert line.startswith(sd.SKIP_CREDENTIAL_MARK), line
    assert sd.parse_inline_skip_credential(line) == {
        "reason": "上游不通", "who": "某位工程侧",
        "compensation": "恢复后补跑", "when": "2026-11-10"}
    # 值里混进分隔符 ⇒ 往返**不再相等**（宁可读成无凭据而判红，也不静默错读出字段）
    dirty = sd.format_skip_credential("上游；不通", "某人", "补跑", "2026-11-10")
    assert sd.parse_inline_skip_credential(dirty).get("reason") != "上游；不通"
    assert sd.parse_inline_skip_credential(dirty) == {}, sd.parse_inline_skip_credential(dirty)


def test_parse_accepts_full_credential_line() -> None:
    got = sd.parse_inline_skip_credential("前面一行\n" + CRED_LINE + "\n后面一行")
    assert set(got) == set(sd.SKIP_FIELDS), got
    assert got["reason"].startswith("天气上游 archive-api"), got
    assert got["when"].startswith("每轮发版"), got
    assert sd.inline_skip_credential(CRED_LINE)[0] == "SKIPPED"


@pytest.mark.parametrize("text", [
    ("原因留空", "SKIP_CREDENTIAL: 原因= 责任人=x；补跑=y；复核=z"),
    ("缺一个字段", "SKIP_CREDENTIAL: 原因=a；责任人=x；补跑=y"),
    ("同一字段出现两次", "SKIP_CREDENTIAL: 原因=a；原因=b；责任人=x；补跑=y；复核=z"),
    ("只有前缀没有内容", "SKIP_CREDENTIAL:"),
    ("整行没有该前缀", "原因=a；责任人=x；补跑=y；复核=z"),
    ("前缀粘在句中（必须是**独立一行**）", "日志 SKIP_CREDENTIAL: 原因=a；责任人=x；补跑=y；复核=z"),
])
def test_parse_rejects_incomplete_or_malformed(text) -> None:
    """六种坏形状一律返回 `{}` ⇒ 调用方按「无凭据」处理（红），**不猜、不放宽**。"""
    name, body = text
    assert sd.parse_inline_skip_credential(body) == {}, name
    assert sd.inline_skip_credential(body)[0] == "NONE", name


# --------------------------------------------------------------------------- #
# ③ 脚本套件的 rc=2 三态：有凭据 ⇒ SKIPPED，无凭据 ⇒ 红；真挂了 / 真绿了碰不到本通道
# --------------------------------------------------------------------------- #
def test_script_rc2_with_credential_is_skipped_not_passed(tmp_path, monkeypatch) -> None:
    run = _run_suite(tmp_path, monkeypatch, _script(["套件自检输出", CRED_LINE], 2))
    ok, detail, status = run()
    assert status == "SKIPPED", detail
    assert ok is False, "SKIPPED 不是 PASS（B1：折叠成布尔就会混进「全部套件通过」）"
    assert "凭据内联" in detail, detail
    assert "原因=天气上游" in detail, detail


def test_script_rc2_without_credential_stays_fail(tmp_path, monkeypatch) -> None:
    run = _run_suite(tmp_path, monkeypatch, _script(["套件自检输出"], 2))
    ok, detail, status = run()
    assert status == "FAIL" and ok is False, detail
    assert "rc=2" in detail, detail


def test_script_rc1_with_credential_stays_fail(tmp_path, monkeypatch) -> None:
    """**最关键的一条**：真判红（rc=1）时那行凭据**不作数** ⇒ 本通道无洗红能力。

    变异验证：把 `if rc == 2:` 放宽成 `if rc != 0:` ⇒ 本用例必红（红了的产品可以靠
    打一行字变成灰的），而仓库其余用例都不会注意到。
    """
    run = _run_suite(tmp_path, monkeypatch, _script(["判红现场", CRED_LINE], 1))
    ok, detail, status = run()
    assert status == "FAIL", "rc=1 被凭据洗成 SKIPPED ⇒ 判红可以自赎"
    assert ok is False, detail


def test_script_rc0_with_credential_stays_pass(tmp_path, monkeypatch) -> None:
    """真绿（rc=0）照旧 PASS，且不因为顺带打了凭据行就占一个跳过名额。"""
    run = _run_suite(tmp_path, monkeypatch, _script(["全绿", CRED_LINE], 0))
    ok, detail, status = run()
    assert status == "PASS" and ok is True, detail
    assert rat._INLINE_SKIP_DECLARED == {}, \
        "rc=0 的套件也被记进内联表 ⇒ 汇总段会给它白扣一个「未登记」"


def test_inline_table_only_records_the_qualifying_runs(tmp_path, monkeypatch) -> None:
    """模块级容器只在**真的走内联通道**时才有该套件条目，且四要素原样留存。"""
    run = _run_suite(tmp_path, monkeypatch, _script(["自检", CRED_LINE], 2), name="fake2.py")
    run()
    table = rat._INLINE_SKIP_DECLARED
    assert set(table) == {"fake2.py"}, table
    assert table["fake2.py"]["reason"].startswith("天气上游"), table
    assert table["fake2.py"]["who"] == "A-11 断言归位的引入者", table


# --------------------------------------------------------------------------- #
# ④ pytest 形态的全跳过：表优先、内联兜底、两条都没有 ⇒ 红
# --------------------------------------------------------------------------- #
def test_pytest_all_skip_without_any_credential_is_red(tmp_path, monkeypatch) -> None:
    run = _run_suite(tmp_path, monkeypatch, _script(["1 skipped in 0.01s"], 0))
    ok, detail, status = run()
    assert status == "FAIL", detail
    assert "all_skipped" in detail, detail


def test_pytest_all_skip_with_inline_credential_is_skipped(tmp_path, monkeypatch) -> None:
    run = _run_suite(tmp_path, monkeypatch,
                     _script(["1 skipped in 0.01s", CRED_LINE], 0))
    ok, detail, status = run()
    assert status == "SKIPPED" and ok is False, detail
    # 留痕行（B2 的固定格式）必须带上**真实**的责任人与补跑口径，不能是 none
    assert "SKIP_REASON=all_skipped evidence=A-11 断言归位的引入者" in detail, detail
    assert "compensation=上游恢复后在有 WPS 的开发机复跑本套件" in detail, detail


def test_pytest_all_skip_when_some_tests_ran_is_not_skipped(tmp_path, monkeypatch) -> None:
    """executed>0 且**没有** skip ⇒ 绿就是绿，不会被输出里的别的行拖成 SKIPPED。"""
    run = _run_suite(tmp_path, monkeypatch,
                     _script(["4 passed in 0.01s", CRED_LINE], 0))
    ok, detail, status = run()
    assert status == "PASS" and ok is True, detail
    assert rat._INLINE_SKIP_DECLARED == {}, detail


def test_pytest_partial_skip_without_per_skip_lines_cannot_be_verified(tmp_path, monkeypatch) -> None:
    """【A-37 · WP-05 · 行为变更】`3 passed, 1 skipped` 但输出里没有逐条 skip 摘要 ⇒ 红。

    此前这条是绿的（只要有一条执行就算过，skip 只留一句「非全绿」）。现在部分跳过要
    逐条核对凭据，取不到就判红：「无法核对」不是「没问题」。整文件用的
    `SKIP_CREDENTIAL:` 行救不了部分跳过——它说的是「为什么一条都没跑」，
    不是某一条用例的凭据。
    """
    run = _run_suite(tmp_path, monkeypatch,
                     _script(["3 passed, 1 skipped in 0.01s", CRED_LINE], 0))
    ok, detail, status = run()
    assert status == "FAIL" and ok is False, detail
    assert "部分跳过" in detail and "无法核对" in detail, detail
    assert rat._INLINE_SKIP_DECLARED == {}, detail


# --------------------------------------------------------------------------- #
# ⑦【A-37 · WP-05】部分跳过：每条 skip 文案都要有凭据（内联四要素或登记过的文案前缀）
# --------------------------------------------------------------------------- #
_SUMMARY_HEAD = "=========== short test summary info ==========="
_INLINE4 = ("【环境跳过】WPS COM 不可用 | 四要素：原因=runner 以 SYSTEM 账户运行；"
            "责任人=改动 WPS 拉起路径的引入者；补跑=在有 WPS 的开发机上跑本套件；"
            "复核=每轮发版 Go/No-Go 核对")
_REL = "tests/fake_suite.py"


def test_pytest_partial_skip_with_inline_credentials_passes_but_says_not_all_green(
        tmp_path, monkeypatch) -> None:
    run = _run_suite(tmp_path, monkeypatch, _script([
        _SUMMARY_HEAD, "SKIPPED [2] fake_suite.py:12: " + _INLINE4,
        "3 passed, 2 skipped in 0.01s"], 0))
    ok, detail, status = run()
    assert status == "PASS" and ok is True, detail
    assert "非全绿：3 passed / 2 skipped（跳过逐条有凭据）" in detail, detail


def test_pytest_partial_skip_without_credentials_is_red_and_names_the_skip(
        tmp_path, monkeypatch) -> None:
    run = _run_suite(tmp_path, monkeypatch, _script([
        _SUMMARY_HEAD,
        "SKIPPED [1] fake_suite.py:12: 模板被外部进程长期占用，无法快照（未验证，非通过）",
        "3 passed, 1 skipped in 0.01s"], 0))
    ok, detail, status = run()
    assert status == "FAIL" and ok is False, detail
    assert "部分跳过 1 条无凭据" in detail and "模板被外部进程长期占用" in detail, detail
    assert "四要素" in detail, detail  # 红因要给出修法，不是只说「红了」


def test_pytest_partial_skip_counts_mismatch_is_red(tmp_path, monkeypatch) -> None:
    """摘要只有 1 条、口径说跳了 2 条 ⇒ 对不上就红（不拿残缺的摘要当核对过）。"""
    run = _run_suite(tmp_path, monkeypatch, _script([
        _SUMMARY_HEAD, "SKIPPED [1] fake_suite.py:12: " + _INLINE4,
        "3 passed, 2 skipped in 0.01s"], 0))
    ok, detail, status = run()
    assert status == "FAIL" and ok is False, detail
    assert "无法核对" in detail, detail


def test_partial_skip_parser_ignores_other_files_and_accepts_windows_paths() -> None:
    """摘要行按**本套件文件**归属：别的文件（嵌套 pytest 的产物）不算，反斜杠 / 绝对路径都认。"""
    out = "\n".join([
        _SUMMARY_HEAD,
        "SKIPPED [1] other\\test_x.py:9: 没有四要素的文案",      # 别的文件：不归本套件管
        "SKIPPED [1] C:\\repo\\tests\\fake_suite.py:12: " + _INLINE4,  # 绝对路径 + 反斜杠：算
        "3 passed, 1 skipped in 0.01s",
    ])
    assert rat._partial_skip_uncredentialed(_REL, out, 1) == []
    assert rat._partial_skip_uncredentialed(_REL, out, 2) != []  # 条数对不上 ⇒ 无法核对
    stripped = out.replace("复核=", "再核=")  # 去掉四要素里的一个 ⇒ 这条 skip 就没有凭据
    bad = rat._partial_skip_uncredentialed(_REL, stripped, 1)
    assert len(bad) == 1 and bad[0][0] == 1, bad


def test_skip_site_verdict_registered_parametrized_expired_and_prefix() -> None:
    """`skip_site_verdict` 的三条放行路与三条判红路。"""
    groups = dict(sd.SKIP_SITE_GROUPS, G={
        "reason": "缺夹具", "who": "维护者", "compensation": "补跑", "when": "2099-01-01"})
    sites = {"tests/test_a.py::test_known": ("G",)}
    now = datetime.date(2027, 1, 1)

    def verdict(name, reason, grp=groups):
        return sd.skip_site_verdict("tests/test_a.py", name, reason, now=now,
                                    groups=grp, sites=sites)[0]

    assert verdict("test_known", "生产模板不在场") == "SKIPPED"            # 登记在册
    assert verdict("test_known[p1]", "生产模板不在场") == "SKIPPED"         # 参数化后缀按 `[` 前匹配
    assert verdict("test_unknown", "生产模板不在场") == "RED"              # 未登记：登记不是整文件通行证
    assert verdict(None, "生产模板不在场") == "RED"                         # 本地通道拿不到用例名 ⇒ 不查表
    assert verdict("test_known", "原因=x；责任人=y；补跑=z；复核=w") == "SKIPPED"  # 内联四要素优先
    expired = dict(groups, G=dict(groups["G"], when="2026-01-01"))
    assert verdict("test_known", "生产模板不在场", expired) == "RED"        # 到期作废
    assert verdict("test_any", "无法在 127.0.0.1 起回环服务器：10048") == "SKIPPED"  # 文案前缀兜底


def test_skip_site_registry_points_at_real_tests() -> None:
    """登记表不得陈旧：每个 `文件::用例名` 都指向仓内真实存在的测试函数，组都有四要素。

    这条是登记表的**反向校验**（与整文件凭据的「登记了却其实执行了」同构）：
    用例改名 / 删除后旧条目留在表里不会害人，但它会让「这张表 = 真实的跳过面」失真。
    """
    import ast

    missing = []
    for key, grp in sd.SKIP_SITES.items():
        rel, name = key.split("::", 1)
        path = _ROOT / rel
        if not path.is_file():
            missing.append("%s（文件不存在）" % key)
            continue
        names = {n.name for n in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
                 if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
        if name not in names:
            missing.append("%s（用例已改名或删除）" % key)
        if not grp or any(g not in sd.SKIP_SITE_GROUPS for g in grp):
            missing.append("%s（组未定义）" % key)
    assert not missing, "SKIP_SITES 陈旧条目：\n  " + "\n  ".join(missing)
    for gid, entry in sd.SKIP_SITE_GROUPS.items():
        assert all(str(entry.get(k, "")).strip() for k in sd.SKIP_FIELDS), gid


# --------------------------------------------------------------------------- #
# ⑤ `_all_skip_verdict`：表的优先级与「登记表不合格不许内联救」
# --------------------------------------------------------------------------- #
def _table_entry(reason: str = "缺 WPS COM 组件",
                 when: str = datetime.date(2099, 1, 1).isoformat()) -> dict:
    """造一条**合格**的表内凭据（四要素齐、原因为环境类、when 未到期）。"""
    return {"reason": reason, "who": "测试者", "compensation": "有环境的机器补跑",
            "when": when}


def test_all_skip_verdict_prefers_the_registry_table(monkeypatch) -> None:
    monkeypatch.setattr(rat, "_SKIP_DECLARED", {"tests/x.py": _table_entry()})
    monkeypatch.setattr(rat, "_today", lambda: datetime.date(2026, 11, 3))
    status, why, rec = rat._all_skip_verdict("tests/x.py", "1 skipped in 0.1s")
    assert status == "SKIPPED" and why.startswith("凭据有效"), why
    assert rec == {}, "走表通道时不该再产内联条目（两条通道各留各的痕）"


def test_all_skip_verdict_falls_back_to_inline(monkeypatch) -> None:
    monkeypatch.setattr(rat, "_SKIP_DECLARED", {})
    status, why, rec = rat._all_skip_verdict("tests/y.py", "1 skipped\n" + CRED_LINE)
    assert status == "SKIPPED" and "内联" in why, why
    assert rec["who"] == "A-11 断言归位的引入者", rec


def test_all_skip_verdict_does_not_rescue_a_bad_registry_entry(monkeypatch) -> None:
    """登记了但**过期**的凭据 ⇒ 红；**不许**用内联通道把它救成灰（自己的错要看得见）。"""
    monkeypatch.setattr(rat, "_SKIP_DECLARED",
                        {"tests/z.py": _table_entry(when=datetime.date(2020, 1, 1).isoformat())})
    monkeypatch.setattr(rat, "_today", lambda: datetime.date(2026, 11, 3))
    status, why, rec = rat._all_skip_verdict("tests/z.py", "1 skipped\n" + CRED_LINE)
    assert status == "FAIL", why
    assert "已过期" in why, why
    assert rec == {}, why


def test_all_skip_verdict_reports_both_channels_missing(monkeypatch) -> None:
    monkeypatch.setattr(rat, "_SKIP_DECLARED", {})
    status, why, rec = rat._all_skip_verdict("tests/w.py", "1 skipped in 0.1s")
    assert status == "FAIL" and why.startswith("all_skipped："), why
    assert rec == {}


# --------------------------------------------------------------------------- #
# ⑥ 汇总段的对账（纯函数）
# --------------------------------------------------------------------------- #
def test_reconcile_treats_inline_as_valid_only_for_real_all_skips() -> None:
    all_skip = {"tests/a.py"}
    inline = {"tests/a.py": {"reason": "r"}, "tests/b.py": {"reason": "r"}}
    stale, undeclared, inline_ok = rat._skip_reconcile(all_skip, set(), inline)
    assert stale == []
    assert undeclared == [], "a 有内联凭据 ⇒ 不得再判「未登记的整文件跳过」"
    assert inline_ok == ["tests/a.py"], "b 自报了凭据但本轮没全 skip ⇒ 不给它发名额"


def test_reconcile_still_reds_an_unregistered_all_skip() -> None:
    stale, undeclared, inline_ok = rat._skip_reconcile({"tests/c.py"}, set(), {})
    assert undeclared == ["tests/c.py"]
    assert inline_ok == []
    assert stale == []


def test_reconcile_reds_a_stale_table_entry() -> None:
    """登记了却本轮没全 skip ⇒ 过期凭据（反向校验半边，不能被内联通道顺手抹掉）。"""
    stale, undeclared, _ok = rat._skip_reconcile(set(), {"tests/d.py"}, {"tests/d.py": {}})
    assert stale == ["tests/d.py"]
    assert undeclared == []


# --------------------------------------------------------------------------- #
# ⑦ **闭环**：A-11 那个专用天气套件的 skip 出口，必须打出本地通道认得的凭据
# --------------------------------------------------------------------------- #
def test_weather_suite_skip_emits_a_credential_the_harness_accepts(capsys) -> None:
    """套件传进去的参数真的能穿过解析器 —— 不是"两边各自格式对"就完事。

    为什么单独钉一条：写侧（`_skip_declared.format_skip_credential`）与读侧同在一个文件，
    但**入参是套件给的**（`tests/verify_weather_live.py::skip_with_credential`）⇒
    只要有人在 `reason` 里打一个分隔符、或把责任人留空，凭据就**静默失效**，
    现场表现是"上游明明不通、批次却判红"——正是 A-11 要治的那条病换了个方向复发。
    """
    import verify_weather_live as wl

    rc = wl.skip_with_credential("天气上游 UNREACHABLE ⇒ 无从判起", "上游恢复后复跑本套件")
    out = capsys.readouterr().out
    assert rc == 2, "环境类出口必须是 2（显式 SKIP），不是 0（通过）也不是 1（判红）"
    fields = sd.parse_inline_skip_credential(out)
    assert set(fields) == set(sd.SKIP_FIELDS), "套件打出来的四要素没被读回：%r" % out
    assert fields["reason"].startswith("天气上游"), fields
    assert fields["who"] == wl._WHO and fields["when"] == wl._WHEN, fields
    # 反向对照：值里混进分隔符 ⇒ 这条凭据**作废**（宁可判红，不许错读出字段）
    wl.skip_with_credential("上游不通；顺手写了第二个原因", "补跑")
    out2 = capsys.readouterr().out
    assert sd.parse_inline_skip_credential(out2) == {}, "分隔符没被拒 ⇒ 凭据可以被静默改写"


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))
