#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""**归档口径覆盖守卫**：仓根一级目录 **必须**都在「归档去向对照表」里有归属。

为什么需要它（2026-10-27 实测）
------------------------------
`docs/归档去向对照表.md`（T3-b）确立的口径是「**同一类东西散在三个地方 ⇒ 变成
一类东西一个去处 + 一个保留期 + 一个清理责任**」。但该表此前**只登记了产物侧**
（`dist/archive` · `release/archive` · `logs/` · `data/` · `archive/`），
而**仓根实际有 6 个目录不在任何口径内**：

    .workbuddy/  206.8 MB（会话临时产物，其中 tmp_regression 158.1 MB）
    deliverables/ 89.6 MB（手工拷贝的交付副本 · 含**陈旧版本**四件套）
    build/       101.5 MB（PyInstaller 中间产物）

⇒ 「口径完整」这件事**当时是假的**：目录可以无期限堆积，**也没有人负责**。
⇒ 本守卫把「口径完整」变成**机械判据**：仓根一级目录 **⊆**
（表内已登记 ∪ 红线豁免 ∪ 代码/文档/缓存白名单）⇒ 任何人往仓根扔一个新目录
而忘登记口径 ⇒ **当场判红**。

判定口径
--------
1. **扫描面** = 仓库根的**一级目录**（只列目录，不递归 ⇒ 与「残留」语义一致）。
2. **豁免**：
   * **红线**：`data/`（用户业务数据，永不碰）；
   * **代码 / 文档 / 工具 / 配置**：`.gitea/` · `.mimosa/` · `config/` · `docs/` ·
     `packaging/` · `src/` · `tests/` · `tools/` · `web/`；
   * **缓存**：`.mypy_cache/` · `.pytest_cache/` · `.ruff_cache/`（工具缓存，非产物）。
3. **必须出现在对照表**里（首列出现该目录名）⇒ 否则判红并**点名**。

⚠ 本守卫**只读**：不删、不改、不移动任何东西（归档去向是**维护者决策**，
工具只负责「口径不能有缺口」）。

用法::

    web/backend/.venv/Scripts/python.exe tools/_verify_archive_scope_coverage.py [--selftest]

退出码：0 = 口径完整 · 1 = 有目录没登记（判红）· 2 = 环境缺失（显式 SKIP）。
"""
from __future__ import annotations

import argparse
import os
import re
import sys

# 控制台编码兜底（中文 Windows 控制台默认 cp936，打印 ✓/⇒ 会 UnicodeEncodeError
# ⇒ 脚本**崩在打印上**，而「崩」与「判红」不可分 ⇒ 必须兜底）。
try:
    for _st in (sys.stdout, sys.stderr):
        getattr(_st, "reconfigure", lambda **_k: None)(errors="replace")
except Exception:  # noqa: BLE001 - 启动期兜底，失败不影响脚本本身
    pass

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)

#: 对照表（**单一事实源**：保留期与清理责任都写在这里）。
# §502 文档重构：该表是「唯一权威台账」性质 ⇒ 原文随归档保存，**仍以它为准**
# （迁移说明 §4 待确认 #7：若要求可编辑维护，应移回 docs/ 并单独登记）。
POLICY_DOC = os.path.join("records", "archive-2026-12-03-doc-restructure",
                          "归档去向对照表.md")

#: 红线豁免：用户业务数据，**永不碰** ⇒ 不需要口径。
REDLINE_DIRS = ("data",)

#: 代码 / 文档 / 工具 / 配置目录 ⇒ 不是「残留」，无需口径。
CODE_DOC_DIRS = (".gitea", ".mimosa", "config", "docs", "packaging",
                 "src", "tests", "tools", "web")

#: 工具缓存目录（可重建、非产物）。
#: 【W1-3 · 2026-10-30】``.hypothesis`` —— hypothesis 的 unicode 常量缓存，**导入即创建**
#: （与用例成败无关；属性用例已设 ``database=None`` ⇒ 不落样例，只留可重建的常量表）。
#: 它自带 ``.gitignore``（内容 ``*``）且删掉后下次运行自动重建 ⇒ 与 ``.mypy_cache`` 同类。
#: 【§160 · 2026-11-01 立，§163 · 2026-11-02 更新理由】``.pytest-tmp`` —— 曾经的 **CI 专属**：
#: ci.yml 的 R0-1 修复把 pytest 的 ``--basetemp`` 显式指到
#: ``$GITHUB_WORKSPACE/repo/.pytest-tmp/{main,contract,property,shell}``（实测：不指定 basetemp 时
#: Windows 收尾 ``cleanup_dead_symlinks`` 抛 ``PermissionError`` ⇒ 摘要不打印 ⇒ 覆盖率棘轮被静默跳过）
#: ⇒ 每次 CI 跑完仓根都会多出这一个目录（CI run 1716 的 gate-test 就是被本守卫判红的）。
#: ⚠ **§163 起 CI 不再在工作树里造它**：runner 身份从 SYSTEM 换成交互式 ZCX 之后，跨 run 复用的
#: workspace 里上一班身份建的用例目录删不掉也覆盖不了 ⇒ ``os.replace`` 抛 ``[WinError 5]``
#: （run 1769 的 gate-test 回归，陷阱清单 A19 同一形状第三个落点）⇒ basetemp 根改成
#: 「当前身份的 TEMP + run 号」，与 ``tests/run_all_tests.py`` 的 ``tempfile.gettempdir()`` 同口径。
#: 条目**继续保留**：``.gitignore`` 仍列它、旧 workspace 里可能仍有残留、手工按老写法跑也还会造它；
#: 它是 pytest 每次启动都会**清空重建**的临时根，不是产物、也不该有归档口径 ⇒ 与上面几个缓存同类。
#: 【2026-12-11】``.zwork`` —— 审查会话的子代理报告与后台日志（216 KB）。
#:   与上面几个同类：工具自动生成、删掉不影响任何判据、非产物、不入库。
#:   ⚠ 本守卫用 ``os.listdir`` 扫仓根 ⇒ **不认 .gitignore** ⇒ 光加 .gitignore 不够，
#:   必须同时登记在这里（doc_links 与 ledger_claims 则认 .gitignore，那两条靠 .gitignore 修）。
CACHE_DIRS = (".hypothesis", ".mypy_cache", ".pytest_cache", ".ruff_cache", ".pytest-tmp",
              ".zwork")

#: VCS 元数据（**不是残留** ⇒ 无需口径）。
VCS_DIRS = (".git",)

#: 允许出现在「口径之外」的目录（须有**明确理由**，改动本表即需改这里）。
KNOWN_EXEMPT = REDLINE_DIRS + CODE_DOC_DIRS + CACHE_DIRS + VCS_DIRS


def root_dirs(root: str) -> list[str]:
    """仓根的**一级目录**名（不含文件，不递归）。"""
    out = []
    try:
        for name in os.listdir(root):
            if os.path.isdir(os.path.join(root, name)):
                out.append(name)
    except OSError:
        return out
    return sorted(out)


def policy_text(root: str) -> str:
    """读对照表全文（读不到 ⇒ 空串 ⇒ 判红 ⇒ **不假绿**）。"""
    path = os.path.join(root, POLICY_DOC)
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            return fh.read()
    except OSError:
        return ""


def registered_dirs(policy: str) -> set[str]:
    """从对照表里抽出**已登记的目录名**。

    口径：表格首列（``| `xxx/` |`` 或 ``| **`xxx/`** |``）里出现的**目录名**。
    只认「以 / 结尾或带路径分隔符」的形式 ⇒ 避免把「装什么」列里的词误当成登记项。
    """
    found: set[str] = set()
    for line in policy.splitlines():
        if not line.lstrip().startswith("|"):
            continue
        cells = line.split("|")
        if len(cells) < 2:
            continue
        first = cells[1].strip()
        # 去掉 markdown 粗体与反引号
        first = first.replace("**", "").replace("`", "").strip()
        # 取 `路径/片段` 形态的**第一个**片段（``dist/archive/<目录>/`` ⇒ ``dist``）
        m = re.match(r"^([A-Za-z0-9_.\-]+)(/|$)", first)
        if m:
            found.add(m.group(1))
    return found


def missing_dirs(root: str, policy: str, exempt=KNOWN_EXEMPT) -> list[str]:
    """返回「仓根一级目录里、既没被对照表登记、也不在豁免清单」的那些。"""
    reg = registered_dirs(policy)
    return [d for d in root_dirs(root)
            if d not in reg and d not in exempt]


def _selftest() -> int:
    """判别力自检（纯内存）：注入一个没登记的目录 ⇒ 必须被判出来。"""
    problems = []
    fake_root = os.path.join(_ROOT, "tests", "_fixtures", "_scope_selftest_root")
    try:
        os.makedirs(os.path.join(fake_root, "brand_new_leftover_dir"), exist_ok=True)
        os.makedirs(os.path.join(fake_root, "logs"), exist_ok=True)
        try:
            miss = missing_dirs(fake_root, "| 位置 |\n| `logs/` | x |\n")
            if "brand_new_leftover_dir" not in miss:
                problems.append("自检失败：没登记的新目录**没被**判出来（守卫恒绿）")
            if "logs" in miss:
                problems.append("自检失败：已登记的目录被判成缺口（守卫误伤）")
        finally:
            import shutil
            shutil.rmtree(fake_root, ignore_errors=True)
    except OSError as exc:
        problems.append("自检失败：造夹具失败 %r" % (exc,))

    # 表读不到 ⇒ 必须判红（不假绿）
    if not policy_text(_ROOT):
        problems.append("自检失败：读不到对照表 ⇒ 守卫必须判红而不是静默放过")
    for p in problems:
        print("  FAIL " + p)
    if problems:
        print("----- 结果：FAIL -----")
        return 1
    print("  判别力自检：未登记目录必被抓住 / 已登记目录不误伤 / 对照表读不到即判红 ✓")
    print("----- 结果：PASS -----")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="归档口径覆盖守卫（仓根一级目录必须都有归属）")
    ap.add_argument("--selftest", action="store_true", help="只跑判别力自检（纯内存）")
    ap.add_argument("--root", default=_ROOT)
    args = ap.parse_args(argv)

    if args.selftest:
        return _selftest()

    print("===== _verify_archive_scope_coverage =====")
    policy = policy_text(args.root)
    if not policy:
        print("  SKIP 读不到 %s —— 本次**未做任何判定**（不是「通过」）" % POLICY_DOC)
        return 2
    dirs = root_dirs(args.root)
    miss = missing_dirs(args.root, policy)
    print("  仓根一级目录 %d 个 · 对照表已登记 %d 个 · 豁免 %d 个"
          % (len(dirs), len(registered_dirs(policy)), len(KNOWN_EXEMPT)))
    if miss:
        print("  FAIL 以下目录**没有归档口径**（对照表 %s 里找不到归属）：" % POLICY_DOC)
        for d in miss:
            print("    - %s/" % d)
        print("      ⇒ 请在对照表「保留期总表」里补一行（装什么 / 谁产生 / 保留期 / 谁来清）")
        print("      ⇒ 若它属红线或代码目录，请把它加进本守卫的 KNOWN_EXEMPT（并写明理由）")
        print("----- 结果：FAIL -----")
        return 1
    print("  全部目录都有归属 ✓（口径无缺口）")
    print("----- 结果：PASS -----")
    return 0


if __name__ == "__main__":
    sys.exit(main())
