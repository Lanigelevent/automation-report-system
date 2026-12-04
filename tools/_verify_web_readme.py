# -*- coding: utf-8 -*-
"""web/README.md 行为断言守卫：文档所列的路径与端点数，必须与磁盘/代码实际一致。

为什么需要它
------------
`web/README.md` 曾长期整体过期却**没人发现**：目录树还画着 `app/api.py` 单文件
（2026-10-03 已拆成 `app/api/` 包），四处「N 项」互相矛盾（契约 85 / 20、联调 24 / 19），
接口表 12 条而实际 38 条。根因是它**不在 `tools/_verify_doc_meta.py` 的扫描范围内** ——
守卫不覆盖它，就没有任何东西会告诉它过期了。

**为什么不用数字守卫**（2026-10-06 评估结论）：修完过期数字后，本文件已不含任何
字面契约数/套件数（`RE_CONTRACT` / `RE_DEFAULT` / `RE_MAIN` 三条正则命中数均为 0），
纳入即空转；而 `verify_live` 的项数要起服务才能取得，硬加会破坏守卫「秒级、无依赖」
的定位。故改为**行为断言**：不查文档说了什么数字，只查**它列的东西是否真的存在**。

守什么
------
1. **目录树里列的每个路径都真实存在** —— 删掉磁盘上的文件、或文档里写错路径，立刻判红。
2. **§四 声明的端点数 == `web/backend/app/api/*.py` 里 `@bp` 路由的实际条数** ——
   新增/删除端点而忘记同步文档，立刻判红。

刻意**不**守什么（避免误报，误报风险大于一切）
------------------------------------------
- **不守 API 路径**（`/api/datasets/upload` 之类）：它们不是文件系统路径，
  拿 `os.path.exists` 去问必然全 MISS。本守卫**只解析目录树代码块**，
  不扫全文——实测全文扫会误抓 4 个 API 路径。
- **不守行尾注释里的散文**、不校验数字以外的措辞、不评价描述是否准确。
- **不把「文档里没列的文件」当问题**：那是遗漏，不是错误；本守卫只验证
  「列出来的都存在」，方向单一故不会因为文档写得少而判红。

判别力自检（`--selftest`）
-------------------------
断言恒真是这类守卫最常见的失效方式：正则写错 / 提取集为空 / 匹配恒为 0，
脚本永远 PASS。故本自检**只动内存**（零磁盘风险、可反复跑），三类注入都必须判红：
  1. **删掉一个真实存在的路径** → 必须判红（证明守的是真存在性，不是恒真）；
  2. **把端点声明数改错**（+1 与 -1 两个方向）→ 必须判红（证明端点数真的在比）；
  3. **把提取集清空**（模拟树区消失/正则失效）→ **必须单独判红**（防"扫不到就放过"）。
     这一条是本守卫最要紧的失效形态：今天 `run_all_tests.py` 的 `prefix_map`
     因键用绝对路径而永远 miss，钩子静默放行所有孤儿，同属一类。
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
import glob
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DOC = os.path.join(ROOT, "web", "README.md")
API_DIR = os.path.join(ROOT, "web", "backend", "app", "api")

# 目录树所在的第一个围栏代码块（以 `web/` 开头的那段）。
_TREE_BLOCK = re.compile(r"```\n(web/\n.*?)```", re.S)
# 树区里的一条条目：`├── xxx` / `└── xxx`，前缀每 4 字符一级缩进。
_TREE_LINE = re.compile(r"^([^│]*)(?:│\s{3})*\s*(?:├──|└──)\s*(.+?)\s*$")
# 业务端点声明：`当前端点总数：38`。
_DECL_COUNT = re.compile(r"当前端点总数[：:]\s*\**(\d+)\**")
# 代码里的路由定义行。
_ROUTE = re.compile(r'^@bp\.(?:get|post|patch|delete|put)\("([^"]+)"', re.M)

# 提取集下限：低于此值说明树区解析多半失效了（而不是文档真的只列了三行）。
MIN_TREE_PATHS = 20
# 端点数下限：真实项目远不止这么少，低于此值同样是解析/扫描出了问题。
MIN_ENDPOINTS = 10


def extract_tree_paths(doc_text: str) -> list[str]:
    """从目录树代码块还原**相对仓库根**的路径列表。

    按 `├──` 的缩进层级用栈还原父子关系；同一行内用「 / 」并列的多个文件展开为多条。
    刻意只取树区：全文里的 `/api/...` 是接口路径而非文件系统路径，会造成误报。
    """
    m = _TREE_BLOCK.search(doc_text)
    if not m:
        return []
    stack: dict[int, str] = {}
    root = ""
    out: list[str] = []
    for line in m.group(1).splitlines():
        if line.strip() == "web/":
            root = "web"
            continue
        if "──" not in line:
            continue
        left, right = line.split("──", 1)
        # 缩进级数 = 前缀里每 4 字符一级（`│   ` 或空格）
        depth = len(left) // 4
        item = re.split(r"\s{2,}", right.strip(), maxsplit=1)[0].strip()
        if not item:
            continue
        segs = [root] if root else []
        for d in range(depth):
            if d in stack:
                segs.append(stack[d])
        if item.endswith("/"):
            stack[depth] = item.rstrip("/")
            continue
        # 「 / 」并列多个纯文件名（目录路径不含空格，故不受影响）
        for one in ([x.strip() for x in item.split(" / ")] if " / " in item else [item]):
            out.append("/".join(segs + [one]))
    return out


def count_endpoints() -> tuple[int, list[str]]:
    """数 `api/*.py` 里的业务端点，返回 (条数, 明细)。"""
    detail: list[str] = []
    if not os.path.isdir(API_DIR):
        return 0, detail
    for f in sorted(glob.glob(os.path.join(API_DIR, "*.py"))):
        with open(f, encoding="utf-8", errors="replace") as fh:
            for p in _ROUTE.findall(fh.read()):
                detail.append("%s %s" % (os.path.basename(f), p))
    return len(detail), detail


def declared_endpoints(doc_text: str) -> int | None:
    m = _DECL_COUNT.search(doc_text)
    return int(m.group(1)) if m else None


def check(doc_text: str) -> list[str]:
    """返回问题列表（空 = 通过）。真实检查与判别力自检共用本函数。"""
    problems: list[str] = []

    # —— 防「提取集为空 / 异常小」：那通常意味着树区消失或解析失效，而非文档真的这么短
    paths = extract_tree_paths(doc_text)
    if not paths:
        problems.append("目录树未解析出任何路径 —— 树区代码块缺失或结构已变，解析器需同步更新")
    elif len(paths) < MIN_TREE_PATHS:
        problems.append("目录树只解析出 %d 条路径（下限 %d）—— 解析器可能已失效"
                        % (len(paths), MIN_TREE_PATHS))
    for p in paths:
        if not os.path.exists(os.path.join(ROOT, *p.split("/"))):
            problems.append("文档所列路径不存在：%s（文档目录树与磁盘不一致）" % p)

    # —— 端点数：文档声明 vs 代码实际
    actual, detail = count_endpoints()
    declared = declared_endpoints(doc_text)
    if declared is None:
        problems.append("§四 未找到「当前端点总数：N」声明 —— 断言已失效（不是文档没问题，是没得判）")
    if actual < MIN_ENDPOINTS:
        problems.append("只扫到 %d 个端点（下限 %d）—— 扫描范围可能已失效" % (actual, MIN_ENDPOINTS))
    if declared is not None and actual >= MIN_ENDPOINTS and declared != actual:
        problems.append("端点数不一致：文档声明 %d，实际 %d（新增/删除端点后须同步 web/README.md §四）"
                        % (declared, actual))
    return problems


def _selftest(doc_text: str) -> list[str]:
    """判别力自检：三类注入都必须判红，否则本守卫恒真。"""
    problems: list[str] = []
    paths = extract_tree_paths(doc_text)
    if not paths:
        return ["判别力自检无法执行：目录树未解析出路径（解析器已失效）"]

    # ① 往树里注入一条**磁盘上不存在**的路径 → 必须判红
    #    （方向说明：本守卫守的是「列出来的都存在」。所以注入必须往文档里**加**
    #    一条假声明，而不是删掉一条真声明——删掉一条声明不是错误，判红反而是错的。
    #    2026-10-06 首版自检就犯了这个错，误判为「守卫恒真」，已修正。）
    m = _TREE_BLOCK.search(doc_text)
    if not m:
        return ["判别力自检无法执行：找不到树区代码块"]
    fake = "does_not_exist_probe.py"
    anchor = "│   │   ├── __init__.py"
    if anchor not in m.group(1):
        anchor = next((ln for ln in m.group(1).splitlines() if "──" in ln), "")
    stem = anchor.split("──")[0].rstrip("├└ ")      # 只取缩进，去掉分支符
    injected_line = stem + "├── " + fake
    new_block = m.group(1).rstrip("\n") + "\n" + injected_line + "\n"
    mutated = doc_text[:m.start(1)] + new_block + doc_text[m.end(1):]
    got = extract_tree_paths(mutated)
    if not any(fake in p for p in got):            # 比对全路径，不是裸文件名
        problems.append("判别力自检失败：注入的假路径没进提取集，自检本身失效（解析器可能已变）")
    elif not check(mutated):
        problems.append("判别力自检失败：注入不存在的路径「%s」后守卫**未**判红（断言恒真）" % fake)

    # ② 端点声明改错（两个方向都试）→ 必须判红
    for delta in (+1, -1):
        m2 = _DECL_COUNT.search(doc_text)
        if not m2:
            problems.append("判别力自检失败：找不到端点声明，无法注入错误数字")
            break
        wrong_num = int(m2.group(1)) + delta
        mutated2 = doc_text[:m2.start(1)] + str(wrong_num) + doc_text[m2.end(1):]
        if not check(mutated2):
            problems.append("判别力自检失败：端点声明改成 %d 后守卫**未**判红（断言恒真）" % wrong_num)

    # ③ 提取集清空 → **必须单独判红**（防"扫不到就放过"这一最坏失效形态）
    if not check("（目录树已被整段删除）"):
        problems.append("判别力自检失败：目录树整段消失后守卫**未**判红（恒真）")
    return problems


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="web/README.md 行为断言守卫")
    ap.add_argument("--selftest", action="store_true",
                    help="判别力自检：删路径 / 改端点数 / 清空提取集，三类注入均须判红（不改磁盘）")
    args = ap.parse_args(argv)

    print("===== _verify_web_readme =====")
    if not os.path.isfile(DOC):
        print("  ✗ 文档不存在：web/README.md")
        print("----- 结果：FAIL（文档本身缺失，无法判定一致性）-----")
        return 2

    doc_text = open(DOC, encoding="utf-8").read()
    paths = extract_tree_paths(doc_text)
    actual, _detail = count_endpoints()
    declared = declared_endpoints(doc_text)
    print("  目录树路径 %d 条（下限 %d）· 端点：文档声明 %s / 实际 %d"
          % (len(paths), MIN_TREE_PATHS, declared if declared is not None else "无", actual))

    problems = check(doc_text)
    for p in problems:
        print("  FAIL " + p)

    if args.selftest:
        sp = _selftest(doc_text)
        for p in sp:
            print("  FAIL " + p)
        if not sp:
            print("  判别力自检：删路径 / 端点数 ±1 / 清空提取集，三类注入均判红 ✓")
        else:
            problems += sp

    if problems:
        print("----- 结果：FAIL -----")
        return 1
    print("----- 结果：PASS（目录树 %d 条路径全部存在；端点数 %d 与代码一致）-----" % (len(paths), actual))
    return 0


if __name__ == "__main__":
    sys.exit(main())
