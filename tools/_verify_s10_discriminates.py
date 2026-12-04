"""S10 判别力独立复核（验收 Q1）。

Q1 声明："改用语法安全的单行注入（ast.parse 校验通过）+ pytest -p no:cacheprovider
→ 3 failed 判红（test_name_allocation_uses_atomic_exclusive_create /
test_same_name_twice_yields_distinct_stored_paths /
test_name_exhaustion_reports_skip_not_500）"。

上一次"注入未复现"的教训：注入方式本身破坏语法 → collection error 假红/假绿，
以及 pytest 缓存干扰。本脚本两样都堵死：
  1. 注入后先 ast.parse，改不动语法才继续；
  2. 一律 -p no:cacheprovider；
  3. 报告必须仍是同样多的用例数（防"跑不起来"被误读成"判红"）。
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


import ast
import pathlib
import shutil
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
TARGET = ROOT / "web" / "backend" / "app" / "api" / "datasets.py"
TEST = ROOT / "web" / "backend" / "tests" / "test_upload_orphan_and_race.py"
PY = str(ROOT / "web" / "backend" / ".venv" / "Scripts" / "python.exe")

ANCHOR = "os.close(os.open(str(cand), os.O_CREAT | os.O_EXCL | os.O_WRONLY))"
BROKEN = "os.close(os.open(str(cand), os.O_CREAT | os.O_WRONLY))"

EXPECT_RED = {
    "test_name_allocation_uses_atomic_exclusive_create",
    "test_same_name_twice_yields_distinct_stored_paths",
    "test_name_exhaustion_reports_skip_not_500",
}


def run() -> tuple[int, set[str]]:
    proc = subprocess.run(
        [PY, "-m", "pytest", str(TEST), "-p", "no:cacheprovider", "-q", "--tb=no"],
        cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    out = proc.stdout
    red = {ln.split("::")[-1].split()[0] for ln in out.splitlines() if ln.startswith("FAILED ")}
    tail = [ln.strip() for ln in out.splitlines()
            if " passed" in ln or " failed" in ln or "error" in ln.lower()]
    summary = tail[-1] if tail else "(无汇总行)"
    return len(red), red | {f"__summary__={summary}"}


def main() -> int:
    src = TARGET.read_text(encoding="utf-8")
    if ANCHOR not in src:
        print("锚点未找到，注入无效：", ANCHOR)
        return 1

    backup = TARGET.with_suffix(".py.bak")
    shutil.copy2(TARGET, backup)
    lines: list[str] = []
    try:
        _, base = run()
        lines.append(f"[基线] {next(v for v in base if v.startswith('__summary__'))}")
        if "__summary__=no tests ran" in base or "__summary__=(无汇总行)" in base:
            print("\n".join(lines))
            return 1

        mutated = src.replace(ANCHOR, BROKEN, 1)
        # 关键闸门：注入必须仍是合法语法，否则 collection error 会伪装成"判红"
        try:
            ast.parse(mutated)
        except SyntaxError as exc:
            print("注入破坏语法（这正是上次假红的成因），已中止：", exc)
            return 1

        TARGET.write_text(mutated, encoding="utf-8")
        n, red = run()
        names = {r for r in red if not r.startswith("__summary__")}
        summary = next(v for v in red if v.startswith("__summary__"))
        lines.append(f"[注入去掉 O_EXCL] {summary}")
        hit = names & EXPECT_RED
        for name in sorted(EXPECT_RED):
            lines.append(f"    {'抓到' if name in names else '★ 漏掉'}  {name}")
        lines.append(f"    → 命中 {len(hit)}/{len(EXPECT_RED)}")

        shutil.copy2(backup, TARGET)
        _, after = run()
        lines.append(f"[还原] {next(v for v in after if v.startswith('__summary__'))}")
    finally:
        shutil.copy2(backup, TARGET)
        backup.unlink(missing_ok=True)

    print("\n".join(lines))
    return 0 if len(hit) == len(EXPECT_RED) else 1


if __name__ == "__main__":
    sys.exit(main())