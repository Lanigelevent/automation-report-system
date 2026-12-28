# -*- coding: utf-8 -*-
"""发版 README 表头守卫（2026-10-25 · §112 轮 A1 · TODO §1.1b **R1-8 根治②**）。

为什么需要它
------------
``tools/release.py::parse_current_version_block()`` 靠**正则**从 ``release/README.md``
顶部那行解析旧版本；那行被手改过一次（2026-10-22 验收轮改成「最近构建」）⇒
第 ⑦ 步当场抛「无法解析」⇒ **整条发版链路失效**。

⚠ **为什么长期没被发现**：这条链路**只在真发版时才跑**（无人发版时它不存在）⇒
门禁再全也照不到；而 ``--dry-run`` 会**先**撞上「发布说明缺失」而提前退出 ⇒
连**演练**都跑不到解析那一步 ⇒ 缺陷被完美地藏住了。

本守卫做什么
------------
**真调用** ``parse_current_version_block()`` / ``update_readme()``
（**不是**「读源码文本做字面断言」⇒ 合 ADR-6）：

  ① **本体**：读真实 ``release/README.md`` ⇒ 解析 ⇒ 打印当前版本 ⇒ 解析不出即判红；
     并查**它指向的发布说明文件必须真实存在**（指向不存在的文件 = 表头坏了）；
  ② **兼容两种标签**：「最近正式发版」与「最近构建」都要能解析（§112 轮 A1①）；
  ③ **保留原标签**：重写不得把「最近构建」改成「最近正式发版」——
     那会把「不得分发」的构建说成已发版 ⇒ **误交付**（§112 轮 A1①）。

判别力自检（``--selftest``，纯内存零磁盘）
------------------------------------------
四类注入，**逐条都要符合预期**：
  ① 两种标签都必能解析（少一种即判红）；
  ② 残缺表头（去掉「见 [..](..)」）⇒ 必须判红；
  ③ 表头指向**不存在的**发布说明 ⇒ 必须判红；
  ④ 正常表头（两种标签各一）⇒ 必须不判红。

用法
----
    web/backend/.venv/Scripts/python.exe tools/_verify_release_readme_header.py
    web/backend/.venv/Scripts/python.exe tools/_verify_release_readme_header.py --selftest
"""
from __future__ import annotations

import argparse
import os
import sys

# 控制台编码兜底（中文 Windows 控制台默认 cp936 ⇒ 打印 ✓ 会 UnicodeEncodeError
# ⇒ 守卫**崩在打印上**，与"判红"不可分）。只把「无法编码」降级为替换符。
try:
    for _s in (sys.stdout, sys.stderr):
        getattr(_s, "reconfigure", lambda **_k: None)(errors="replace")
except Exception:  # noqa: BLE001 - 启动期兜底，失败不影响守卫本身
    pass

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
sys.path.insert(0, _HERE)

from release import (  # noqa: E402  （同一份实现 ⇒ 守卫与发版脚本**永不分家**）
    HEADER_LABELS,
    ZIP_PREFIX,
    load_readme,
    parse_current_version_block,
    update_readme,
)


#: 合成一份**最小可解析**的 release/README.md（供自检用；零磁盘）。
def _synthetic_readme(label: str, full: str) -> str:
    """造一份含顶部那行 + 现行产物行 + 历史表的合成 README。"""
    return (
        "**%s：v%s**（2026-10-20：某摘要，见 "
        "[records/releases/发布说明_%s.md](../records/releases/发布说明_%s.md)）\n"
        "\n"
        "- **现行可部署产物**：[%s%s.zip](%s%s.zip)\n"
        "\n"
        "## 历史版本\n"
        "\n"
        "| 版本 | 摘要 | 位置 |\n"
        "|---|---|---|\n"
        "| v2026.10.19.1200 | 更早的一版 | archive/ |\n"
    ) % (label, full, full, full, ZIP_PREFIX, full, ZIP_PREFIX, full)


def check_header(readme_text: str, root: str) -> list[str]:
    """检查顶部那行：能解析 + 指向的发布说明真实存在。返回问题列表（空 = 通过）。"""
    problems: list[str] = []
    try:
        parsed = parse_current_version_block(readme_text)
    except RuntimeError as exc:
        problems.append("顶部那行解析不出来：%s" % exc)
        return problems
    note = os.path.join(root, "records", "releases", parsed["notefile"])
    if not os.path.isfile(note):
        problems.append("顶部那行指向的发布说明**不存在**：records/releases/%s" % parsed["notefile"])
    return problems


def check_labels_supported() -> list[str]:
    """两种标签都必须能被解析（§112 轮 A1① 的兼容性判据）。"""
    problems: list[str] = []
    for label in HEADER_LABELS:
        text = _synthetic_readme(label, "2026.10.20.1606")
        try:
            parsed = parse_current_version_block(text)
        except RuntimeError as exc:
            problems.append("标签「%s」解析失败（发版链路会当场崩）：%s" % (label, exc))
            continue
        if parsed.get("label") != label:
            problems.append("标签「%s」解析出的 label 是 %r" % (label, parsed.get("label")))
        if parsed.get("sem") != "2026.10.20.1606":
            problems.append("标签「%s」解析出的版本是 %r" % (label, parsed.get("sem")))
    return problems


def check_label_preserved() -> list[str]:
    """重写时**必须保留原标签**（「最近构建」不得被改成「最近正式发版」）。"""
    problems: list[str] = []
    text = _synthetic_readme("最近构建", "2026.10.20.1606")
    old = parse_current_version_block(text)
    new_text = update_readme(text, old, "2026.10.25", "2026.10.25.1512",
                             "新摘要", "2026-10-25")
    if "**最近构建：v2026.10.25.1512**" not in new_text:
        problems.append("重写后**没有**保留「最近构建」标签（可能把不得分发的构建说成已发版）")
    if "最近正式发版" in new_text:
        problems.append("重写后把「最近构建」改写成了「最近正式发版」⇒ 误交付风险")
    return problems


def _selftest() -> list[str]:
    """四类注入：逐条断言符合预期（恒真即 FAIL）。"""
    problems: list[str] = []
    root = _ROOT

    # ① 两种标签都必须能解析
    p = check_labels_supported()
    if p:
        problems.append("① 两种标签的兼容性判据未通过：%s" % "；".join(p))

    # ② 残缺表头 ⇒ 必须判红
    broken = "**最近正式发版：v2026.10.20.1606**（2026-10-20：某摘要，没有链接）\n"
    p = check_header(broken, root)
    if not p:
        problems.append("② 残缺表头（无「见 [..](..)」）未被判红（守卫恒真）")

    # ③ 指向不存在的发布说明 ⇒ 必须判红
    missing = _synthetic_readme("最近正式发版", "2026.10.20.9999").replace(
        "发布说明_2026.10.20.9999.md", "发布说明_2026.10.20.9998.md")
    p = check_header(missing, root)
    if not p:
        problems.append("③ 指向不存在的发布说明未被判红（守卫恒真）")

    # ④ 正常表头（两种标签各一）⇒ 必须不判红
    for label in HEADER_LABELS:
        text = _synthetic_readme(label, "2026.10.25.1512")
        p = check_header(text, root)
        if p:
            problems.append("④ 正常表头（标签「%s」）被误判：%s" % (label, "；".join(p)))

    # ⑤ 重写必须保留原标签
    p = check_label_preserved()
    if p:
        problems.append("⑤ 标签保留判据未通过：%s" % "；".join(p))
    return problems


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="发版 README 表头守卫（解析 + 指向存在 + 标签兼容/保留）")
    ap.add_argument("--selftest", action="store_true", help="判别力自检（纯内存，零磁盘）")
    ap.add_argument("--root", default=_ROOT)
    args = ap.parse_args(argv)

    print("===== _verify_release_readme_header =====")
    if args.selftest:
        problems = _selftest()
        for p in problems:
            print("  FAIL " + p)
        if problems:
            print("----- 结果：FAIL -----")
            return 1
        print("  判别力自检：两种标签均可解析 / 残缺表头判红 / 指向不存在判红 / "
              "正常表头不误报 / 标签保留成立，五类均符合预期 ✓")
        print("----- 结果：PASS -----")
        return 0

    readme_path = os.path.join(args.root, "release", "README.md")
    if not os.path.isfile(readme_path):
        print("  SKIP：release/README.md 不存在（CI 干净 clone 的预期状态）")
        return 2
    text = load_readme(args.root)
    problems = check_header(text, args.root)
    problems += check_labels_supported()
    problems += check_label_preserved()
    if problems:
        for p in problems:
            print("  FAIL " + p)
        print("  修复：把 release/README.md 顶部那行改回机器可解析形态 —— "
              "形如「**最近正式发版：v<全版本>**（…见 [records/releases/发布说明_<全版本>.md](…)）」"
              "（标签也接受「最近构建」，重写时会按原标签写回）")
        print("----- 结果：FAIL -----")
        return 1
    parsed = parse_current_version_block(text)
    print("  顶部那行：标签=%s · 版本=%s · 发布说明=%s（存在 ✓）"
          % (parsed["label"], parsed["sem"], parsed["notefile"]))
    print("----- 结果：PASS -----")
    return 0


if __name__ == "__main__":
    sys.exit(main())
