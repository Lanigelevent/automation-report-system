# -*- coding: utf-8 -*-
"""R0-4′ · `.zwork/` 同时击穿三个守卫的联立判据（回归锚）。

背景（2026-12-11 审查，已 grep 核实）：
    ``.zwork/``（上一轮审查会话的子代理报告）**不在任何口径内**，却同时让三个
    守卫判红 —— 因为三者扫描口径不同：

      | 守卫 | 扫描口径 | 认 .gitignore？ |
      | --- | --- | --- |
      | ``_verify_archive_scope_coverage`` | ``os.listdir(仓根)`` 一级目录 | ❌ 不认 |
      | ``_verify_doc_links`` | ``git ls-files --cached --others --exclude-standard`` | ✅ 认 |
      | ``_verify_ledger_claims``（N15） | 真调 ``_verify_doc_links.analyze()`` | 间接 |

⇒ 修法必须**两处同时**：``.gitignore`` 加 ``/.zwork/``（doc_links / N15 转绿）
   + 守卫 ``CACHE_DIRS`` 加 ``.zwork``（archive_scope 转绿，它不认 gitignore）。

本判据在**临时小仓**里逐条复现这三个口径，**绝不在真仓根造 .zwork/**：
    · 只加 .gitignore ⇒ doc_links 绿、N15 绿，但 archive_scope **仍红**；
    · 两处都加 ⇒ 三者全绿。
若将来有人只改一处（或把 ``.zwork`` 从 ``CACHE_DIRS`` 里删掉），本文件必红。
"""
from __future__ import annotations

import importlib.util
import subprocess
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_TOOLS = _ROOT / "tools"


def _load_guard(filename: str, alias: str):
    """从 ``tools/`` 按路径加载守卫模块（不是包，不能直接 import）。"""
    path = str(_TOOLS / filename)
    spec = importlib.util.spec_from_file_location(alias, path)
    assert spec is not None and spec.loader is not None, "无法加载守卫：%s" % path
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _write(root: Path, rel: str, text: str) -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def _git_files(root: Path) -> list[str]:
    """与守卫同口径的扫描集：已跟踪 ∪ 未忽略的新文件。"""
    out = subprocess.run(
        ["git", "-c", "core.quotepath=false", "ls-files", "-z",
         "--cached", "--others", "--exclude-standard"],
        cwd=str(root), capture_output=True, check=True)
    return [n for n in out.stdout.decode("utf-8").split("\0") if n]


def test_zwork_breaks_three_guards_and_two_registrations_fix_it(tmp_path):
    """`.zwork/` 的三种扫描口径 + 两处登记缺一不可。"""
    doc = _load_guard("_verify_doc_links.py", "_zwork_doc_links")
    asc = _load_guard("_verify_archive_scope_coverage.py", "_zwork_archive_scope")
    led = _load_guard("_verify_ledger_claims.py", "_zwork_ledger_claims")

    repo = tmp_path / "small_repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=str(repo), check=True)

    # 基线：两份额外正常文档（保证扫描集非空）
    _write(repo, "README.md", "# 说明\n\n见 [文档](docs/ok.md)。\n")
    _write(repo, "docs/ok.md", "# OK\n\n正文。\n")
    # .zwork：一份带**指不到**的相对链接的报告（模拟子代理报告指向真实仓源码树）
    _write(repo, ".zwork/reports/执行者.md",
           "# 报告\n\n见 [前端源码](../../web/frontend/src/App.tsx)。\n")

    # ---- 第一口径：doc_links（认 .gitignore）—— 未加 .gitignore 时判红
    problems_before, stats_before = doc.collect(
        str(repo), _git_files(repo), tracked=None, floors=False)
    assert any(".zwork/reports/执行者.md" in p for p in problems_before), (
        "现状复现：.zwork 里的断链必须被 doc_links 抽出；实际 problems=%r"
        % (problems_before,))
    assert stats_before["n_docs"] == 3, "扫描面应含 .zwork 报告；实际=%r" % (stats_before["n_docs"],)

    # 把**真仓的** .gitignore 原样搬进小仓（行为级：守卫靠 git 解析，不靠文本断言）
    (repo / ".gitignore").write_text(
        (_ROOT / ".gitignore").read_text(encoding="utf-8"), encoding="utf-8")
    files_after = _git_files(repo)
    assert ".zwork/reports/执行者.md" not in files_after, (
        "真仓 .gitignore 必须把 .zwork 排除出扫描集（若这条红 ⇒ /.zwork/ 被删了）")
    problems_after, stats_after = doc.collect(
        str(repo), files_after, tracked=None, floors=False)
    assert problems_after == [], (
        "加了 .gitignore 后 doc_links 应零发现；实际=%r" % (problems_after,))
    assert stats_after["n_docs"] == 2, "扫描面应只剩基线两份；实际=%r" % (stats_after["n_docs"],)

    # ---- 第二口径：archive_scope（**不认** .gitignore，只认 CACHE_DIRS）
    assert ".zwork" in asc.root_dirs(str(repo)), (
        "os.listdir 口径：.gitignore 拦不住它，.zwork 仍是仓根一级目录")
    exempt_without = tuple(x for x in asc.KNOWN_EXEMPT if x != ".zwork")
    assert ".zwork" in asc.missing_dirs(str(repo), "", exempt=exempt_without), (
        "判别力：不把 .zwork 登记进 CACHE_DIRS ⇒ archive_scope **必须**判红"
        "（只给 .gitignore 不够 —— 这正是它和另两个守卫的口径差异）")
    assert asc.missing_dirs(str(repo), "", exempt=asc.KNOWN_EXEMPT) == [], (
        "真仓的 CACHE_DIRS 必须已登记 .zwork；若这条红 ⇒ 有人把它删了")

    # ---- 第三口径：ledger_claims N15（间接：doc_links 有发现即判红）
    def _ctx(problems: list[str]) -> dict:
        return {
            "doc_links_guard": {
                "problems": list(problems),
                "n_docs": 70, "n_links": 140, "n_anchor": 1, "n_exempt": 0,
                "forms": {"fenced": True, "prose": True,
                          "count": True, "pairing": True},
            },
            "guards_registry": 'id = "_verify_doc_links"',
            "ci": "tools/_verify_doc_links.py --selftest",
        }

    assert led._probe_doc_links_guard(_ctx(problems_before)) is False, (
        "N15 必须随 doc_links 的发现转红（它真调 analyze()，不是自有口径）")
    assert led._probe_doc_links_guard(_ctx([])) is True, (
        "判别力自检：同一份阈值上下文在零发现时必须判绿，证明上一条不是恒红")


if __name__ == "__main__":
    import os
    import sys

    import pytest

    sys.exit(pytest.main([os.path.abspath(__file__), "-q"]))