#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""CI 基准夹具同步守卫（2026-10-11 事故整改，TODO 观察项「CI 全绿依赖 runner 本机两项资源」）。

守什么
------
CI（.gitea/workflows/ci.yml）的「注入基准夹具」步从 runner 本机固定目录
（默认 ``C:\\Users\\ZCX\\<ci-fixtures>\\data``）把 ``data/`` 复制进干净 clone——
``data/`` 因隐私红线不入仓，该目录是 CI 里 9+ 个依赖基准模板的套件的**唯一数据源**。

**2026-10-11 真实事故**：R11 轮更新了工程 ``data/templates/模板.xlsm``
（sha256 e762f5fb… → 2b6b2c83…，幂等修补）却漏同步夹具目录 → 新鲜 clone 重放
CI 抓出 **5 个宏补丁校验套件失败**（旧模板缺新补丁标记）——若非重放，推送后的
CI 会直接红。本守卫把「工程 data/ 与夹具目录一致」从口头纪律变成可执行判据。

判据（双向、数据级）
--------------------
· 逐文件 sha256 对比（相对路径为键）：
  工程有、夹具无 → 红（CI 缺数据源）；
  工程有、夹具内容不同 → 红（夹具过期——本次事故形态）；
  夹具有、工程无 → 红（夹具残留脏数据，同样会让 clone 与工程行为分叉）。
· 只哈希不读内容、不打印任何文件内容（data/ 属用户隐私边界）。
· 夹具目录不存在 → 退出码 2 显式 SKIP（非开发机/夹具未初始化的预期状态）。
· 空 data/ 视为「工程侧异常」，按缺文件红处理（data/ 恒有 templates/ 等基准）。

⚠ 【2026-10-23 · F4 修复】**CI 里这次比对是"按构造恒真"的** ⇒ 必须显式 SKIP
---------------------------------------------------------------------------
审查（测试者视角）抓出：CI 的「注入基准夹具」步把 ``$FIXTURE_DATA`` **复制**进
检出的 ``data/``，紧接着本守卫又拿**检出里的 data/** 去比 ``$FIXTURE_DATA``
⇒ 两侧**按构造必然相同** ⇒ 这个"绿灯"什么也没证明（守卫失效，且是**静默**失效）。

⇒ 处置：**不**假装通过。CI 侧调用时必须带 ``--injected``，本守卫会显式
返回 **退出码 2（SKIP）** 并说明"未验证、非通过"；真实漂移由**开发机本地**
跑本守卫抓住（本地两侧是**互相独立**的两份拷贝：工程 data/ 与 runner 镜像目录）。

⚠ **SKIPPED ≠ 通过**（AGENTS.md 铁律第 2 条）：所以这里用的是退出码 2 而不是 0，
   CI 侧也据此打印 ``FIXTURE_SYNC=SKIPPED`` 而不是 ``EXECUTED PASS``。

判别力自检（--selftest）
------------------------
临时目录构造：完全一致（绿）/ 文件漂移（红）/ 夹具缺文件（红）/ 夹具多文件（红）。
四类必须全符合预期，否则守卫恒真。

手跑：``web/backend/.venv/Scripts/python.exe tools/_verify_ci_fixture_sync.py [--selftest]``
（runner/换机后路径不同时：``--fixture-dir <路径>`` 或环境变量 ``GITEA_CI_FIXTURES``）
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
import hashlib
import os
import sys
from pathlib import Path

DEFAULT_FIXTURE = r"C:\Users\ZCX\<ci-fixtures>\data"

# 【2026-10-19 修假红】比对时**排除运行期产物目录**。
#
# 为什么要排除：`data/fixtures/_测试基准/__e2e_run/` 是**真机 E2E 的工作副本目录**
# （`tests/verify_rounds_e2e.py` 每轮把基准复制进去跑，跑完就留下文件），
# `backups/` 是**写前自动备份**的落点 —— 两者都是**运行产物**，不是「CI 需要的数据源」。
# 本仓**早已有**这条约定，只是没同步到本守卫：
#   · `docs/质量流程手册_20261018.md`「基准不可污染」段：「排除白名单只含 `__e2e_run` 与 `backups`」；
#   · `tests/run_all_tests.py::_E2E_FIXTURE_EXCLUDE_DIRS` 用的就是同一份白名单
#     （E2E 夹具污染守卫每套件跑完复核 sha256 时排除这两个目录）。
#
# 不排除的后果（**实测**，不是推演）：E2E 跑完一轮后本守卫必红：
#   FAIL 夹具缺文件：fixtures/_测试基准/__e2e_run/日报表.xlsm（工程有而夹具无——CI 将缺数据源）
#   FAIL 夹具缺文件：fixtures/_测试基准/__e2e_run/汇总表.xlsm（同上）
# —— 而 CI 的「注入基准夹具」步只需要**源基准**，根本不需要这两个目录。
# 换句话说：这是**假红**（守卫在自己不负责的维度上报警），不是夹具真的缺了。
#
# ⚠ 排除只针对这两个**目录名**（任意层级），不排除任何**基准文件本体** ——
#   基准漂移（`联调汇总表.xlsm` 那类）仍然照红，那是本守卫的本职。
_EXCLUDE_DIR_NAMES = frozenset({"__e2e_run", "backups"})


def _hash_tree(root: str) -> dict[str, str]:
    """相对路径 → sha256（跳过目录；读失败记为 '<unreadable>' 使其按漂移判红）。

    【2026-10-19】跳过 ``_EXCLUDE_DIR_NAMES`` 里的**运行期产物目录**（见上方说明）：
    它们不是 CI 的数据源，把它们算进来只会让守卫在每次 E2E 之后必然假红。
    """
    out: dict[str, str] = {}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in _EXCLUDE_DIR_NAMES]
        for fn in filenames:
            full = os.path.join(dirpath, fn)
            rel = os.path.relpath(full, root).replace("\\", "/")
            try:
                with open(full, "rb") as f:
                    out[rel] = hashlib.sha256(f.read()).hexdigest()
            except OSError:
                out[rel] = "<unreadable>"
    return out


def sync_problems(project_data: str, fixture_data: str) -> list[str]:
    """双向逐文件哈希对比，返回问题列表（空 = 同步）。只读，零副作用。"""
    problems: list[str] = []
    proj = _hash_tree(project_data)
    fix = _hash_tree(fixture_data)
    for rel in sorted(set(proj) - set(fix)):
        problems.append("夹具缺文件：%s（工程有而夹具无——CI 将缺数据源）" % rel)
    for rel in sorted(set(fix) - set(proj)):
        problems.append("夹具多文件：%s（工程无而夹具有——残留脏数据）" % rel)
    for rel in sorted(set(proj) & set(fix)):
        if proj[rel] != fix[rel]:
            problems.append("夹具内容漂移：%s（工程已更新而夹具仍是旧版——本次事故形态）" % rel)
    if not proj:
        problems.append("工程 data/ 为空或不可读——按缺文件处理（data/ 恒含基准模板）")
    return problems


def _selftest() -> list[str]:
    import tempfile

    problems: list[str] = []
    import shutil

    def make(files: dict[str, bytes]) -> str:
        d = tempfile.mkdtemp(prefix="fixture_sync_")
        for rel, content in files.items():
            fp = os.path.join(d, rel.replace("/", os.sep))
            os.makedirs(os.path.dirname(fp), exist_ok=True)
            with Path(fp).open("wb") as f:
                f.write(content)
        return d

    same = make({"templates/模板.xlsm": b"A", "fixtures/x.xlsm": b"B"})
    if sync_problems(same, same):
        problems.append("完全一致被判红（误报）：%s" % sync_problems(same, same))

    drifted = make({"templates/模板.xlsm": b"OLD", "fixtures/x.xlsm": b"B"})
    if not any("内容漂移" in p for p in sync_problems(drifted, same)):
        problems.append("文件漂移未判红（恒真）")

    missing = make({"fixtures/x.xlsm": b"B"})
    if not any("缺文件" in p for p in sync_problems(same, missing)):
        problems.append("夹具缺文件未判红（恒真）")

    extra = make({"templates/模板.xlsm": b"A", "fixtures/x.xlsm": b"B", "junk/tmp.txt": b"C"})
    if not any("多文件" in p for p in sync_problems(same, extra)):
        problems.append("夹具多文件未判红（恒真）")

    # 【2026-10-19 新增】运行期产物目录（__e2e_run / backups）必须**被排除**：
    #   · 排除后，一侧有运行产物、另一侧没有 ⇒ **不得**判红（否则每次 E2E 后必假红）；
    #   · 反向：排除**不得**掩盖基准本体的漂移（否则就成了"用排除掩盖真缺陷"）。
    with_run_dirs = make({"templates/模板.xlsm": b"A", "fixtures/x.xlsm": b"B",
                          "fixtures/__e2e_run/汇总表.xlsm": b"C",
                          "fixtures/backups/backup.xlsm": b"D"})
    _fp = sync_problems(with_run_dirs, same)
    if _fp:
        problems.append("运行期产物目录（__e2e_run/backups）被算进比对 → 假红：%s" % _fp)
    if not any("内容漂移" in p for p in sync_problems(with_run_dirs, drifted)):
        problems.append("排除运行期目录后，基准漂移被漏报（恒绿）")

    for d in (same, drifted, missing, extra, with_run_dirs):
        shutil.rmtree(d, ignore_errors=True)

    # 【2026-10-23 · F4】CI 侧的"按构造恒真"必须**显式 SKIP**（rc=2），
    # 绝不许报 PASS —— 否则就是一个"什么也没证明的绿灯"。
    _rc = main(["--injected", "--fixture-dir", "C:/不存在的夹具目录"])
    if _rc != 2:
        problems.append("--injected 模式必须返回 2（显式 SKIP），实际 %r" % (_rc,))
    if "未验证" not in _injected_notice():
        problems.append("--injected 的说明必须写明「未验证，非通过」")
    return problems


def _injected_notice() -> str:
    """构造性恒真的说明文案（CI 里 data/ 由夹具目录注入 ⇒ 比对必然相同）。

    抽成独立函数 ⇒ ``--selftest`` 能**行为级**断言它（而不是读源码找字面量，
    那正是 ADR-6 禁止的写法）。
    """
    return ("本次比对**按构造恒真**：工程 data/ 刚由夹具目录注入 ⇒ 两侧必然相同 ⇒ "
            "**未验证，非通过**（真实漂移只能由开发机本地跑本守卫抓住）")


def resolve_fixture_dir(override: str | None = None) -> str:
    """夹具目录的**单一取法**：显式参数 > 环境变量 ``GITEA_CI_FIXTURES`` > 本机默认。

    为什么抽出来（§158 轮）：``tools/_write_e2e_evidence.py`` 要在**真机轮收尾那一刻**
    顺带提示"镜像是不是又漂了"（§157 实测：每次 UAT / 真机都会把工程 ``data/_uat_user/``
    写新、镜像留在旧版，而要等下一次 ``dev.py guards`` 才现形）。取法若在各调用点各写一份
    ⇒ 就是"同一语义两处实现"（本仓头号禁忌）⇒ 环境变量一改，提示会去查错的那一份。
    """
    return override or os.environ.get("GITEA_CI_FIXTURES") or DEFAULT_FIXTURE


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="CI 基准夹具同步守卫（工程 data/ ↔ runner 夹具目录）")
    ap.add_argument("--selftest", action="store_true", help="判别力自检（临时目录，零残留）")
    ap.add_argument("--fixture-dir", default=None,
                    help="夹具目录（默认按 GITEA_CI_FIXTURES ⇄ 本机默认目录取，见 resolve_fixture_dir）")
    ap.add_argument("--root", default=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    ap.add_argument("--injected", action="store_true",
                    help="声明「工程 data/ 由夹具目录注入」⇒ 本次比对按构造恒真 ⇒ 显式 SKIP(rc=2)")
    args = ap.parse_args(argv)

    print("===== _verify_ci_fixture_sync =====")
    if args.selftest:
        problems = _selftest()
        for p in problems:
            print("  FAIL " + p)
        if problems:
            print("----- 结果：FAIL -----")
            return 1
        print("  判别力自检：一致不误报 / 漂移 / 缺文件 / 多文件，四类均符合预期 ✓")
        print("----- 结果：PASS -----")
        return 0

    # 【F4】CI 侧：显式 SKIP，不许报"通过"（按构造恒真的绿灯什么也没证明）。
    if args.injected:
        print("  SKIP：" + _injected_notice())
        print("----- 结果：SKIPPED（未验证，非通过）-----")
        return 2

    fixture = resolve_fixture_dir(args.fixture_dir)
    if not os.path.isdir(fixture):
        print("  SKIP：夹具目录不存在（%s）——非开发机/未初始化的预期状态" % fixture)
        return 2
    project_data = os.path.join(args.root, "data")
    problems = sync_problems(project_data, fixture)
    for p in problems:
        print("  FAIL " + p)
    if problems:
        print("----- 结果：FAIL（%d 项）-----" % len(problems))
        print("  修复方式（CI 同款口径）：从工程目录复制 data/ 到夹具目录后复跑本守卫。")
        return 1
    print("  工程 data/ 与夹具目录逐文件哈希一致（%d 个文件）" % len(_hash_tree(fixture)))
    print("----- 结果：PASS -----")
    return 0


if __name__ == "__main__":
    sys.exit(main())
