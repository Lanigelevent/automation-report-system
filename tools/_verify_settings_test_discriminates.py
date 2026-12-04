"""P2-2 判别力验证：往 Settings.tsx 注入缺陷，看新测试是否会红。

纪律来源：tests/test_silent_except_logging.py 里那条恒真的 watcher 用例
（"严格注入实测 2/6"）。测试全绿不等于测试有用 —— 必须证明它抓得住改坏。

做法：备份 → 逐个注入 → 跑 Settings.test.tsx → 记录 → 还原 → 还原后复跑。
任何一次注入后仍然全绿，都说明该用例是摆设，必须补断言或改实现。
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


import json
import pathlib
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "web" / "frontend"
# 【2026-10-15 接手 P2-2 注】注入目标**按变异分别指定**：拆分后阈值/台账类代码
# 已迁到 components/ValidationCard.tsx，数据与存储类（打开目录 / 清理确认框）
# 已迁到 components/StorageCard.tsx。若仍用单一 TARGET，迁走的那批变异会因
# 「锚点未找到」被跳过 —— 工具会如实报「跳过」而非假绿（这是它的设计优点），
# 但判别力就此失去，必须同步维护。
VALIDATION = FRONTEND / "src" / "components" / "ValidationCard.tsx"
STORAGE = FRONTEND / "src" / "components" / "StorageCard.tsx"
SETTINGS = FRONTEND / "src" / "pages" / "Settings.tsx"
TEST = "src/pages/Settings.test.tsx"
NODE = r"C:\Users\ZCX\AppData\Local\node-portable\node-v22.20.0-win-x64\node.exe"

MUTATIONS = [
    (
        VALIDATION,
        "阈值整块覆盖 validationRules（丢掉 requiredColumns 等规则）",
        "validationRules: { ...(rules ?? {}), thresholdMm: v },",
        "validationRules: { thresholdMm: v },",
    ),
    (
        VALIDATION,
        "阈值去掉正数校验（0/负数/NaN 直接落盘）",
        "if (!Number.isFinite(v) || v <= 0) {",
        "if (false) {",
    ),
    (
        VALIDATION,
        "台账保存不过滤空行（空白行当成测点编号写进后端）",
        ".map((x) => x.trim()).filter(Boolean)",
        ".map((x) => x.trim())",
    ),
    (
        VALIDATION,
        "导入台账后不标脏（用户看不到需要保存的提示，改动被静默丢弃）",
        "setLedgerText(r.points.join('\\n'))\n      setLedgerDirty(true)",
        "setLedgerText(r.points.join('\\n'))\n      setLedgerDirty(false)",
    ),
    (
        STORAGE,
        "清理绕过确认框（点一下就不可逆删除 30 天前文件）",
        "onClick={() => setPruneOpen(true)}",
        "onClick={() => { void pruneUploads(); setPruneOpen(true) }}",
    ),
    (
        STORAGE,
        "打开目录硬编码 data（白名单语义键失效，传任意路径的后门）",
        "const r = await api.openFolder(target)",
        "const r = await api.openFolder('data')",
    ),
]
ALL_TARGETS = [VALIDATION, STORAGE, SETTINGS]


def run_tests() -> tuple[int, int, list[str]]:
    out = pathlib.Path(tempfile.gettempdir()) / "mut_res.json"
    if out.exists():
        out.unlink()
    subprocess.run(
        [NODE, "node_modules/vitest/vitest.mjs", "run", TEST,
         "--reporter=json", f"--outputFile={out}"],
        cwd=FRONTEND, capture_output=True,
    )
    if not out.exists():
        return 0, 1, ["vitest 未产出报告（可能编译失败）"]
    data = json.loads(out.read_text(encoding="utf-8"))
    tr = data["testResults"][0]["assertionResults"]
    bad = [t["fullName"] for t in tr if t["status"] != "passed"]
    return len(tr) - len(bad), len(tr), bad


def main() -> int:
    backups = {t: t.with_suffix(t.suffix + ".bak") for t in ALL_TARGETS}
    for t, b in backups.items():
        shutil.copy2(t, b)
    results: list[str] = []
    try:
        ok, total, _ = run_tests()
        results.append(f"[基线] {ok}/{total} 通过 —— 基线不绿则本轮无意义")
        if ok != total:
            print("\n".join(results))
            return 1

        for target, label, old, new in MUTATIONS:
            src = target.read_text(encoding="utf-8")
            if old not in src:
                results.append(f"[跳过] 锚点未找到，注入无效：{label}（{target.name}）")
                print("\n".join(results))
                return 1
            target.write_text(src.replace(old, new, 1), encoding="utf-8")
            ok, total, bad = run_tests()
            if total != 29:
                results.append(f"[异常] {label}  →  报告用例数异常({total})，判据不可信")
                shutil.copy2(backups[target], target)
                print("\n".join(results))
                return 1
            verdict = "抓到" if ok < total else "★ 漏掉（该用例无判别力）"
            results.append(f"[{verdict}] {label}  →  {total - ok}/{total} 条转红")
            for name in bad[:3]:
                results.append(f"        · {name.split(' > ')[-1][:70]}")
            shutil.copy2(backups[target], target)

        ok, total, _ = run_tests()
        results.append(f"[还原] {ok}/{total} 通过")
    finally:
        for t, b in backups.items():
            shutil.copy2(b, t)
            b.unlink(missing_ok=True)

    print("\n".join(results))
    return 0


if __name__ == "__main__":
    sys.exit(main())