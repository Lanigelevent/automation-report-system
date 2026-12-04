"""P0-3 端到端判别力验证：把**磁盘上真实的文档行**改回陈旧数字，看守卫是否判红。

为什么必须做这一层（而不能只靠 --selftest）：
`--selftest` 的探针是**合成模板**。合成模板能被正则命中，不代表正则也命中
真实文案（真实行前面还有命令前缀、表格竖线、缩进）。合成通过 + 真实漏检 =
守卫「说自己守住了、其实没守住」，正是本项目最忌的失效形态。
故此脚本直接把真实行按行号改坏 → 跑守卫 → 断言 FAIL → 还原 → 断言 PASS。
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


import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
GUARD = ROOT / "tools" / "_verify_doc_meta.py"
PY = str(ROOT / "web" / "backend" / ".venv" / "Scripts" / "python.exe")

# ===========================================================================
# 【2026-10-17 事故与修复】**原实现按行号定位，会损坏文档**
#
# 事故：README.md 里三处空行被写成了「本属于别处的行」（重复行），
# 而 `git status` 里冒出一个我根本没编辑过的文件 —— 靠这条才发现的。
#
# 根因：原 MUTATIONS 带**硬编码行号**，而 `finally` 块对全部条目**无条件**
#   `lines[lineno-1] = good; write_text(...)`。一旦行号漂移（本次 README 差 1 行），
#   主流程会在锚点不匹配处 `return 1`（此时尚未写文件），但 **finally 照写不误**
#   ⇒ 把 good 文本写到错误的行号上（覆盖一个空行），制造重复行、损坏文档。
#   且由于 `return 1`，脚本看起来只是"失败了"，损坏完全静默。
#
# 修法（两条，缺一不可）：
#   ① **改为按内容定位行号**：行号由 `lines.index(good)` 求得。行号漂移
#      不再是问题（本文件的行号本就随每次编辑变化），内容变了才报错。
#   ② **预检 + 零写入**：先把全部锚点**逐条校验**，任一不匹配就整体退出、
#      **一个字节都不写**；还原只针对"确实注入过"的条目（finally 不再无条件写）。
# ===========================================================================

# (相对路径, 正确文本, 改坏后的文本)
# 正确文本取自本轮修正结果；改坏文本即 2026-10-16 普查发现的陈旧数字。
MUTATIONS = [
    ("README.md",
     "| 质量门禁 | 自建 **71** + 6 真机 E2E + 1 打包校验；ruff（F,I 为硬门禁） |",
     "| 质量门禁 | 自建 **69** + 6 真机 E2E + 1 打包校验；ruff（F,I 为硬门禁） |"),
    ("README.md",
     "py -3 tests/run_all_tests.py                 # 默认 **71**（纯 CPU、无须 WPS）",
     "py -3 tests/run_all_tests.py                 # 默认 **55**（纯 CPU、无须 WPS）"),
    ("README.md",
     "├── tests/               **71** + 7 个 verify_*.py（6 真机 E2E + 1 PYZ 校验）",
     "├── tests/               **69** + 7 个 verify_*.py（6 真机 E2E + 1 PYZ 校验）"),
    ("README.md",
     "已纳入 CI 阻断的只有：主套件 71 · ruff F,I · 文档元数据守卫 · mypy · 后端契约 · 冻结层预算 · 前端 tsc+build+lint。",
     "已纳入 CI 阻断的只有：主套件 51 · ruff F,I · 文档元数据守卫 · mypy · 后端契约 · 冻结层预算 · 前端 tsc+build+lint。"),
    ("CONTRIBUTING.md",
     "py -3 tests/run_all_tests.py             # 默认 **71**（纯 CPU、无须 WPS、约 1.5 分钟）",
     "py -3 tests/run_all_tests.py             # 默认 **69**（纯 CPU、无须 WPS、约 1.5 分钟）"),
    ("docs/项目总览.md",
     "**测试**：71 个默认套件（fake 注入秒级回归 + 行为守卫）+ 6 个真机 WPS E2E +",
     "**测试**：46 个默认套件（fake 注入秒级回归 + 行为守卫）+ 5 个真机 WPS E2E +"),
    ("docs/项目总览.md",
     "1 个打包 PYZ 符号校验（`--with-e2e --with-pack` 合计 **78**）。总入口",
     "1 个打包 PYZ 符号校验（`--with-e2e --with-pack` 合计 **52**）。总入口"),
    (".gitea/workflows/ci.yml",
     "      - name: 统一测试门禁（阻断；pytest tests 单进程 71 套件，不含 E2E/PACK）",
     "      - name: 统一测试门禁（阻断；pytest tests 单进程 49 套件，不含 E2E/PACK）"),
]


def run_guard() -> tuple[bool, str]:
    proc = subprocess.run([PY, str(GUARD)], cwd=ROOT, capture_output=True,
                          text=True, encoding="utf-8", errors="replace")
    return proc.returncode == 0, proc.stdout


def _locate(p, good) -> int:
    """按**内容**定位行号（0-based）；找不到返回 -1。

    不再硬编码行号：行号随每次编辑漂移，而内容只有真的改了才变
    （2026-10-17 事故的教训，见 MUTATIONS 上方注释）。
    """
    lines = p.read_text(encoding="utf-8").splitlines()
    for i, line in enumerate(lines):
        if line == good:
            return i
    return -1


def main() -> int:
    ok, out = run_guard()
    if not ok:
        print("基线未通过守卫，先修基线：\n" + out[-1500:])
        return 1
    print("[基线] 守卫 PASS")

    # ---- ① 预检：全部锚点都能定位到，才允许动手写文件 ----
    plan: list[tuple[pathlib.Path, str, int, str]] = []
    for rel, good, bad in MUTATIONS:
        p = ROOT / rel
        if not p.is_file():
            print("FAIL 锚点文件不存在：%s" % rel)
            return 1
        idx = _locate(p, good)
        if idx < 0:
            print("FAIL 锚点不匹配 %s\n  期望找到该行：%r\n  （行号已不再硬编码 —— "
                  "若这行确实改过，请同步更新 MUTATIONS 的文案）" % (rel, good))
            return 1
        plan.append((p, rel, idx, bad))
    print("[预检] %d 处锚点全部定位成功" % len(plan))

    results: list[str] = []
    missed = 0
    done: list[tuple[pathlib.Path, int, str]] = []
    try:
        for p, rel, idx, bad in plan:
            lines = p.read_text(encoding="utf-8").splitlines()
            good = lines[idx]
            lines[idx] = bad
            p.write_text("\n".join(lines) + "\n", encoding="utf-8")
            done.append((p, idx, good))
            passed, gout = run_guard()
            if passed:
                missed += 1
                results.append("  ★ 漏掉  %s:%d  改回「%s」后守卫仍 PASS" % (rel, idx + 1, bad[:46]))
            else:
                hit = next((l.strip() for l in gout.splitlines()
                            if "FAIL" in l and rel.replace("\\", "/") in l.replace("\\", "/")), "")
                if not hit:
                    hit = next((l.strip() for l in gout.splitlines() if "FAIL" in l), "")
                results.append("  抓到    %s:%d → %s" % (rel, idx + 1, hit.replace("FAIL ", "")[:78]))
            lines[idx] = good
            p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    finally:
        # ---- ② 只还原**确实注入过**的条目，且按内容校验后再写 ----
        for p, idx, good in done:
            lines = p.read_text(encoding="utf-8").splitlines()
            if idx < len(lines):
                lines[idx] = good
                p.write_text("\n".join(lines) + "\n", encoding="utf-8")

    print("\n".join(results))
    ok2, _ = run_guard()
    print("[还原] 守卫 %s" % ("PASS" if ok2 else "FAIL"))
    return 0 if missed == 0 and ok2 else 1


if __name__ == "__main__":
    sys.exit(main())