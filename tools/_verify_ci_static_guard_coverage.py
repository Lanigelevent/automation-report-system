# -*- coding: utf-8 -*-
"""CI 静态守卫覆盖审计 —— 防「手跑守卫躺在 CI 外」复发。

为什么要有这个守卫
------------------------------------------------------------------
2026-10-14 独立验收发现两处漂移，根因是同一个：**守卫写了、但只在本机手跑**：

    · ``_verify_web_readme.py``     端点数 38→41 漂移多日无人拦（CI 跑不到）
    · ``_verify_feature_coverage.py`` FR-10 锚点指向已拆包的 api.py ⇒ 长期假红

两处都是纯静态秒级、零依赖，完全可以进 CI。**不在 CI 的守卫等于没有守卫**
（人会忘跑），而这类漂移恰恰是"静默"的：没人会天天手跑一圈。

本守卫把这条防线**机制化**：维护一份「应在 CI 阻断的静态守卫」清单，与
``.gitea/workflows/ci.yml`` 做**双向**比对：

    ① 清单里每个脚本必须真实存在（tools/ 下）；
    ② 清单里每个脚本必须真的被 ci.yml 引用（这是主判据）；
    ③ 反向：ci.yml 引用到的每个 tools 脚本必须真实存在（防改名 / 删文件后残留）；
    ④ 反向：ci.yml 引用到的每个 tools 脚本必须在清单里（防"往 CI 加了新守卫
       却没登记"，那样下次同样没人维护）。

【2026-10-22 · 清单改为由注册表派生】上列"清单"此前是**本文件里手写的 32 条**，
与孤儿闸门登记（`_TOOLS_DECLARED`）、ci.yml 的步骤三处各写一份 ⇒
「一天连踩三次守卫陈旧」不是偶发，是**结构性税负**（路线图 R5-1）。
⇒ 现在清单来自 **`tools/_guards.toml`（声明式注册表，守卫的单一事实源；
条目数以其文件为准，本文件不写死数字以免陈旧）**，
本守卫顺带把**登记一致性**也一并守住（判据 ⑤⑥）：

    ⓪ 注册表读不出来 ⇒ 判红（**不得**当成"零守卫通过"）；
    ⑤ 注册表 ⇄ 磁盘 双向：磁盘上每个守卫脚本都必须在注册表里
       （防"新守卫没登记 ⇒ 门禁体系根本不知道它存在"）；
    ⑥ 注册表标 local_consumer 的守卫 ⇄ 本地消费者表 双向
       （防"没有消费者的守卫"——本仓吃过这个亏：CI 通道腐烂时本地一直全绿）。

判定只做文本比对 + 存在性检查，秒级、零依赖（无需 exe / WPS / dist / 服务）。

用法
----
    py -3 tools/_verify_ci_static_guard_coverage.py              # 实检
    py -3 tools/_verify_ci_static_guard_coverage.py --selftest    # 判别力自检

判别力自检（**全部在内存里做文本变换，零写盘**）：
    a) 从 ci.yml 文本删掉一条引用  → 必须判红（② 有判别力）
    b) 清单里塞一个不存在的脚本    → 必须判红（① 有判别力）
    c) 往 ci.yml 注入一个不存在的脚本名 → 必须判红（③ 有判别力）
    d) 干净输入                    → 必须判绿（不误报）
    e) 注册表漏登记一个磁盘守卫    → 必须判红（⑤ 有判别力）
    f) 注册表标 local_consumer 但表里没有 → 必须判红（⑥ 有判别力）
    g) 表里有但注册表没标 local_consumer → 必须判红（⑥ 有判别力）
    h) 注册表 ⇄ 磁盘一致          → 必须判绿（⑤ 反向不误报）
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
import os
import re
import sys
import tomllib

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
CI_REL = os.path.join(".gitea", "workflows", "ci.yml")

# 应在 CI 阻断的**纯静态**守卫（无需 exe / WPS / dist / 后端服务 / 浏览器）。
# 新增静态守卫时：① 加进这里；② 在 ci.yml 加阻断步。两处缺一即判红。
# 依赖环境的守卫（_uat_* / _smoke_* / _verify_random_com 等）**不**在此列，
# 它们维持手跑口径（见 run_all_tests.py 的 _TOOLS_DECLARED 说明）。
# 应在 CI 阻断的**纯静态**守卫（无需 exe / WPS / dist / 后端服务 / 浏览器）。
#
# 【2026-10-22】本清单**由 `tools/_guards.toml`（声明式注册表）派生** ⇒
# 新增静态守卫只需在注册表里加一条（``scope = "static"``），**不必**再在这里手抄一遍。
# 此前这里是**手写的 32 条**，与孤儿登记（`_TOOLS_DECLARED`）、ci.yml 的步骤
# 三处各写一份 ⇒ 「一天连踩三次守卫陈旧」不是偶发，是**结构性税负**（路线图 R5-1）。
# ⚠ 依赖环境的守卫（_uat_* / _smoke_* / _verify_random_com 等）**不在** scope=static 里，
# 它们维持手跑口径（见 run_all_tests.py 的 `_TOOLS_DECLARED` 说明）。
#
# ⚠ 注册表读不出来 ⇒ **判红**（不是"零守卫通过"）：本模块把错误存进
#   `_REGISTRY_ERROR`，由 `audit()` 报出 ⇒ 守卫崩与判红仍然可分。
_REGISTRY_REL = os.path.join("tools", "_guards.toml")


def _registry_static_guards() -> list[str]:
    """从注册表派生 CI 静态守卫清单（``scope = "static"`` 的条目文件名）。"""
    path = os.path.join(_ROOT, _REGISTRY_REL)
    with open(path, "rb") as fh:
        data = tomllib.load(fh)
    out = [str(g.get("path") or "").split("/")[-1]
           for g in data.get("guard", []) if g.get("scope") == "static"]
    if not out:
        raise ValueError("守卫注册表里没有 scope=static 的条目：%s" % path)
    return out


try:
    CI_STATIC_GUARDS = _registry_static_guards()
    _REGISTRY_ERROR = ""
except Exception as exc:  # noqa: BLE001 — 读不出来即判红，不静默变空清单
    CI_STATIC_GUARDS = []
    _REGISTRY_ERROR = repr(exc)

# 【2026-10-15 修正】此处原用 ``[A-Za-z0-9_]+``，而判别力自检注入的假脚本名含中文
# ⇒ 正则不命中 ⇒ "ci.yml 注入不存在的脚本" 用例**判绿**（守住在 selftest 里就是漏的）。
# ``\w`` 在 Python 3 下匹配 Unicode 词字符（含中文），可覆盖本仓库的中文脚本名。
_REF_RE = re.compile(r"tools/(_[\w]+\.py)")


def _read_ci() -> str:
    with open(os.path.join(_ROOT, CI_REL), encoding="utf-8", errors="replace") as fh:
        return fh.read()


def _cmd_lines(ci_text: str) -> str:
    """**去掉注释行**的 ci.yml 文本（YAML 注释以 ``#`` 开头）。

    【2026-07-20 测试评审修正】原判据用"整份 ci.yml 里有没有出现这个文件名" ⇒
    **注释里提一句也算数** ⇒ 实测 `_verify_frontend_coverage_ratchet.py` 只出现在
    `ci.yml:1137` 的**注释**里、从无执行，审计却 PASS ——
    守卫声称"它进了 CI"，而它其实没进。⇒ 现在只认**非注释**的行。
    """
    out = []
    for ln in ci_text.splitlines():
        if ln.lstrip().startswith("#"):
            continue
        out.append(ln)
    return "\n".join(out)


def audit(ci_text: str, guards: list[str] | None = None) -> list[str]:
    """返回问题清单（空列表 = 通过）。纯函数，便于判别力自检在内存里喂变换后的文本。"""
    guards = list(CI_STATIC_GUARDS if guards is None else guards)
    problems: list[str] = []
    # ⚠ 只认**非注释**的行（见 _cmd_lines 的说明：注释里提到不算"进了 CI"）
    ci_cmd = _cmd_lines(ci_text)

    # ⓪ 注册表读不出来 ⇒ 判红（**不得**当成"零守卫通过"）
    if _REGISTRY_ERROR and guards is None:
        problems.append("守卫注册表读不出来：%s（注册表是 CI 静态守卫清单的单一事实源）"
                        % _REGISTRY_ERROR)

    # ① 清单里的脚本必须存在
    for name in guards:
        if not os.path.isfile(os.path.join(_HERE, name)):
            problems.append("清单里的脚本不存在：tools/%s" % name)

    # ② 主判据：清单里的脚本必须被 ci.yml **真正执行**（非注释行里出现）
    for name in guards:
        if name not in ci_cmd:
            problems.append(
                "★ 静态守卫 tools/%s 未在 %s 的**执行行**中出现 —— 不进 CI 的守卫等于没有守卫"
                % (name, CI_REL.replace(os.sep, "/")))

    referenced = sorted(set(_REF_RE.findall(ci_cmd)))

    # ③ 反向：ci.yml 引用的脚本必须存在
    for name in referenced:
        if not os.path.isfile(os.path.join(_HERE, name)):
            problems.append("ci.yml 引用了不存在的脚本：tools/%s（改名/删除后残留？）" % name)

    # ④ 反向：ci.yml 引用的脚本必须在清单里
    for name in referenced:
        if name not in guards:
            problems.append(
                "ci.yml 引用了未登记的静态守卫 tools/%s —— 请补进注册表（tools/_guards.toml，"
                "scope=static）" % name)

    # ⑤【2026-10-22】注册表 ⇄ 磁盘 双向：磁盘上每个守卫脚本都必须在注册表里
    #    （防"新守卫没登记 ⇒ 门禁体系根本不知道它存在"）。
    problems.extend(_registry_vs_disk(
        {str(g.get("path") or "").split("/")[-1] for g in _registry_entries()}))

    # ⑥【2026-10-22】注册表标 local_consumer 的守卫必须真在本地消费者表里
    #    （防"没有消费者的守卫"——本仓吃过这个亏：CI 通道腐烂时本地一直全绿）。
    problems.extend(_local_consumer_vs_table(*_local_consumer_sets()))

    # ⑦【2026-12-29】local 守卫必须能证明判别力：带 --selftest，或在注册表明写
    #    selftest_waiver（≥24 字理由）。防止"悄悄没有自检"的守卫混进注册表。
    problems.extend(_selftest_policy_problems(_registry_entries()))
    return problems


def _selftest_policy_problems(entries: list[dict]) -> list[str]:
    """local 守卫的判别力政策：``selftest = true`` 或非空/够长的 ``selftest_waiver``。"""
    problems: list[str] = []
    for g in entries:
        if g.get("scope") != "local":
            continue
        if g.get("selftest") is True:
            continue
        waiver = str(g.get("selftest_waiver") or "").strip()
        if len(waiver) < 24:
            problems.append(
                "local 守卫 %s 既无 --selftest 也未写 selftest_waiver（或理由少于 24 字）"
                "⇒ 判别力无从证明；请补 --selftest 或在 tools/_guards.toml 写明豁免理由"
                % g.get("id"))
    return problems


def _local_consumer_sets() -> tuple[set, set]:
    """（注册表标 local_consumer 的路径集, 本地消费者表实际路径集）。"""
    entries = _registry_entries()
    want = {str(g.get("path") or "") for g in entries if g.get("local_consumer")}
    table_path = os.path.join(_ROOT, "tests", "test_ci_only_guards_locally.py")
    have: set = set()
    if os.path.isfile(table_path):
        try:
            import importlib.util

            spec = importlib.util.spec_from_file_location(
                "_ci_only_consumers", table_path)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            have = {str(row[2]) for row in mod._GUARDS}
        except Exception:  # noqa: BLE001 — 读不到表 ⇒ have 留空 ⇒ 由判据判红
            have = set()
    return want, have


def _registry_entries() -> list[dict]:
    """读注册表条目（读不出来 ⇒ 返回空列表，由调用方按"判红"处理）。"""
    path = os.path.join(_ROOT, _REGISTRY_REL)
    try:
        with open(path, "rb") as fh:
            data = tomllib.load(fh)
    except Exception:  # noqa: BLE001 — 读不出来由 ⓪ 判红
        return []
    return list(data.get("guard") or [])


def _registry_vs_disk(reg_names: set) -> list[str]:
    """磁盘上的守卫脚本 ⇄ 注册表 双向一致性（``reg_names`` = 注册表里的守卫文件名）。"""
    problems: list[str] = []
    if not reg_names:
        return problems          # 注册表读不出来已由 ⓪ 判红
    for fn in sorted(os.listdir(_HERE)):
        if not fn.endswith(".py"):
            continue
        if not (fn.startswith("_verify_") or fn == "_write_e2e_evidence.py"):
            continue
        if fn not in reg_names:
            problems.append(
                "磁盘上的守卫 tools/%s **不在注册表**（tools/_guards.toml）⇒ 门禁体系不知道它"
                "存在（新增守卫必须在注册表加一条）" % fn)
    return problems


def _local_consumer_vs_table(want: set, have: set) -> list[str]:
    """注册表标 local_consumer 的守卫 ⇄ 本地消费者表 双向一致性。"""
    problems: list[str] = []
    for p in sorted(want - have):
        problems.append("注册表标 local_consumer 的 %s **不在本地消费者表里** ⇒ "
                        "它成了『没有消费者的守卫』" % p)
    for p in sorted(have - want):
        problems.append("本地消费者表里有 %s，但注册表没标 local_consumer ⇒ 两处不一致" % p)
    return problems


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="CI 静态守卫覆盖审计")
    ap.add_argument("--selftest", action="store_true", help="判别力自检（内存变换，零写盘）")
    args = ap.parse_args(argv)

    print("=" * 66)
    print("CI 静态守卫覆盖审计")
    print("=" * 66)

    if args.selftest:
        return _selftest()

    try:
        ci_text = _read_ci()
    except OSError as exc:
        print("  [FAIL] 读取 %s 失败：%s" % (CI_REL, exc))
        return 1

    problems = audit(ci_text)
    # ⚠ 计数口径必须与**判据**一致（都只看非注释行）⇒ 否则输出会与判定矛盾，
    #   让人以为"引用了 31 个、清单 29 个"是漏登记，其实那 2 个只在注释里。
    _referenced = sorted(set(_REF_RE.findall(_cmd_lines(ci_text))))
    print("  清单静态守卫 %d 个 · ci.yml 引用 tools 脚本 %d 个（只数非注释行）"
          % (len(CI_STATIC_GUARDS), len(_referenced)))
    for p in problems:
        print("  [FAIL] %s" % p)
    if problems:
        print("-" * 66)
        print("----- 结果：FAIL（%d 项）-----" % len(problems))
        return 1
    print("----- 结果：PASS（双向一致）-----")
    return 0


def _selftest() -> int:
    """四类注入，全部在内存做文本变换，不碰磁盘。"""
    try:
        ci_text = _read_ci()
    except OSError as exc:
        print("  [FATAL] 读取 %s 失败：%s" % (CI_REL, exc))
        return 1

    cases: list[tuple[str, bool, list[str]]] = []

    # a) 删掉一条引用 → 必须判红
    victim = "_verify_web_readme.py"
    stripped = "\n".join(ln for ln in ci_text.splitlines() if victim not in ln)
    cases.append(("删除一条 ci.yml 引用 → 必须判红", True, audit(stripped)))

    # b) 清单里塞不存在的脚本 → 必须判红
    cases.append(("清单塞入不存在的脚本 → 必须判红", True,
                  audit(ci_text, CI_STATIC_GUARDS + ["_verify_不存在的脚本.py"])))

    # c) ci.yml 注入不存在的脚本名 → 必须判红
    injected = ci_text + "\n          python tools/_verify_不存在的脚本.py\n"
    cases.append(("ci.yml 注入不存在的脚本 → 必须判红", True, audit(injected)))

    # d) 干净输入 → 必须判绿
    cases.append(("干净输入 → 必须判绿", False, audit(ci_text)))

    # e)【2026-10-22】注册表 ⇄ 磁盘：漏登记一个磁盘上的守卫 → 必须判红
    real_disk = {fn for fn in os.listdir(_HERE)
                 if fn.endswith(".py")
                 and (fn.startswith("_verify_") or fn == "_write_e2e_evidence.py")}
    thin = set(real_disk) - {"_verify_doc_meta.py"}
    cases.append(("注册表漏登记磁盘守卫 → 必须判红", True,
                  _registry_vs_disk(thin)))

    # f)【2026-10-22】本地消费者表：注册表标了但表里没有 → 必须判红
    want_lc, have_lc = _local_consumer_sets()
    cases.append(("local_consumer 与表不一致 → 必须判红", True,
                  _local_consumer_vs_table(want_lc | {"tools/_verify_x.py"}, have_lc)))

    # g)【2026-10-22】本地消费者表：表里有但注册表没标 → 必须判红
    cases.append(("表里有但注册表没标 local_consumer → 必须判红", True,
                  _local_consumer_vs_table(want_lc, have_lc | {"tools/_verify_y.py"})))

    # h)【2026-10-22】注册表与磁盘一致 → 必须判绿（反向不误报）
    cases.append(("注册表 ⇄ 磁盘一致 → 必须判绿", False,
                  _registry_vs_disk(real_disk)))

    # i)【2026-12-29】local 守卫既无 selftest 也无豁免 → 必须判红；补上豁免/自检 → 判绿
    entries = [dict(g) for g in _registry_entries()]
    sample = next(g for g in entries if g.get("scope") == "local" and not g.get("selftest"))
    sample.pop("selftest_waiver", None)
    cases.append(("local 守卫缺少 selftest/豁免 → 必须判红", True,
                  _selftest_policy_problems(entries)))
    sample["selftest_waiver"] = "这是一条用于自检的足够长的豁免理由说明（内存注入对照）"
    cases.append(("local 守卫补齐 selftest_waiver → 必须判绿", False,
                  _selftest_policy_problems(entries)))

    bad = 0
    for label, want_red, problems in cases:
        got_red = bool(problems)
        ok = (got_red == want_red)
        if not ok:
            bad += 1
        print("  [%s] %s（期望%s → 实际%s）"
              % ("OK " if ok else "NG ", label,
                 "判红" if want_red else "判绿",
                 "判红" if got_red else "判绿"))
        if not ok:
            for p in problems:
                print("        %s" % p)
    print("-" * 66)
    print("  判别力自检：%d / %d 通过" % (len(cases) - bad, len(cases)))
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
