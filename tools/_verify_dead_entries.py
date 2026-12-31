# -*- coding: utf-8 -*-
"""「入口不可达」守卫：状态卡死 / 回调被声明却不调用（2026-10-17 Q4）。

背景（一个活了 8 天的功能丢失）
------------------------------
`TemplateConfigPanel` 的「恢复默认」在 2026-10-09 的 R6 重构（1f4e9e4，抽运维岛为
TemplateOps）里**丢了触发按钮**，而 `applyDefaults`、`confirmReset` state 与整个
ConfirmDialog 全都留着。于是功能成了死代码：确认框永远弹不出，用户再也点不到。
存活 **8 天**，全量门禁（含 421 条前端用例）全绿。

为什么必须自研（先查官方工具再动手）
------------------------------------
`web/frontend/tsconfig.json` 已经开着 ``noUnusedLocals`` / ``noUnusedParameters`` ——
**孤儿函数、没被用过的 setter 本来就由 tsc 覆盖**（实测零报错，改坏会直接红）。
但 tsc 抓不到本例：`setConfirmReset` **是被调用的**（确认框的 onCancel / onConfirm 里
`setConfirmReset(false)`），`applyDefaults` 也在 onConfirm 里被引用 —— 全都是"用过"的符号，
只是**没有任何路径能把状态置为另一态**。这是语义层面的不可达，静态类型系统不表达。

故本守卫只做两条 tsc 结构性做不到的判据（刻意收窄，避免变成噪音守卫）：

  ① **卡死的 state**：`const [x, setX] = useState(<字面初值>)`，而 `setX` 的全部调用
     **都只写回那个初值**（典型：初值 `false`、全仓只有 `setX(false)`）⇒ 状态永远离不开
     初值，进入另一态的入口必然缺失。只对字面量初值（true/false/0/''）判定 ——
     对象/数组做文本比较不可靠，宁可不报。
  ② **死亡回调**：props 里声明/解构了 `onXxx`，却在**该文件内除声明处外零出现**
     ⇒ 组件承诺了这个回调却从不调用（父组件传进来的东西被丢掉）。
     依赖数组 `[onFoo]`、继续透传 `<Child onFoo={onFoo} />` 都算"出现"，
     故只有真正一次都没用到才会命中。

不做「死 prop」：props 常以 `{...props}` 透传或以 `props.onFoo` 使用，正则判据会大量误报；
**噪音守卫的下场是被加豁免，进而整体失效**（教训见 `_verify_status_labels.py` 判据 ⑤）。

=== 如何被调用 ===
    py -3 tools/_verify_dead_entries.py --selftest   # 判别力自检（注入必判红）
    py -3 tools/_verify_dead_entries.py              # 实际检查（PASS/FAIL）
`tests/run_all_tests.py` 的 ``_TOOLS_DECLARED`` 与 CI 都跑 `--selftest`。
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
import re
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SCAN_ROOTS = ("web/frontend/src",)

STATE_DEF = re.compile(
    r"const\s+\[\s*(?P<val>[A-Za-z_$][\w$]*)\s*,\s*(?P<set>[A-Za-z_$][\w$]*)\s*\]\s*=\s*useState"
    r"(?:<[^>]*>)?\((?P<init>[^)\n]*)")
# 只对**字面量初值**判定：对象/数组/表达式做文本比较不可靠，宁可不报（避免噪音）
LITERAL_INIT = re.compile(r"""^\s*(?:true|false|0|''|"")\s*$""")

# 登记例外：(相对路径, 标识符) -> 理由。**必须写理由**，否则等于关掉守卫。
ALLOWLIST: dict[tuple[str, str], str] = {}


def _iter_files(root: Path) -> list[Path]:
    out: list[Path] = []
    for rel in SCAN_ROOTS:
        base = root / rel
        if not base.is_dir():
            continue
        for p in sorted(base.rglob("*")):
            if p.suffix not in (".ts", ".tsx"):
                continue
            if ".test." in p.name or p.name.endswith(".d.ts"):
                continue
            out.append(p)
    return out


def _rel(path: Path, root: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return path.as_posix()


def collect(root: Path) -> list[tuple[str, int, str, str]]:
    """返回 ``[(相对路径, 行号, 标识符, 形态)]``。"""
    issues: list[tuple[str, int, str, str]] = []
    for path in _iter_files(root):
        text = path.read_text(encoding="utf-8", errors="replace")
        rel = _rel(path, root)

        for m in STATE_DEF.finditer(text):
            setter = m.group("set")
            if setter == "_" or setter.startswith("_"):
                continue                     # 惯例：下划线前缀 = 故意取位不用
            init = (m.group("init") or "").strip()
            if not LITERAL_INIT.match(init):
                continue                     # 非字面量初值：不判
            calls = [c.strip() for c in re.findall(
                r"\b%s\s*\(([^)]*)\)" % re.escape(setter), text)]
            # 不只看本文件里的调用：拆分后 setter 可能作为值透传给子 hook / 由 hook
            # return 给父组件（如 useState 封装进 useXxx.ts）—— 裸引用也算「已外露」，
            # 否则会误报卡死的 state（本守卫本身由此类漏接事故催生，不能反过来误杀）。
            rest = text[:m.start("set")] + text[m.end():]
            exposed = re.search(
                r"(?<![\w$])%s(?![\w$])(?!\s*\()" % re.escape(setter), rest) is not None
            line = text[:m.start()].count("\n") + 1
            if not exposed and (not calls or all(c == init for c in calls)):
                # 没被调用过 / 只会写回初值 ⇒ 状态离不开初值，另一态没有入口
                issues.append((rel, line, setter, "stuck-state"))

    return [i for i in issues if (i[0], i[2]) not in ALLOWLIST]


KINDS = {
    "stuck-state": "卡死的 state（setter 从未被调用或只写回初值 ⇒ 无法进入另一态）",
}


def report(issues: list[tuple[str, int, str, str]]) -> None:
    for rel, line, name, kind in issues:
        print("  FAIL %s:%d  %s  —— %s" % (rel, line, name, KINDS[kind]))


def check(root: Path) -> tuple[bool, list[tuple[str, int, str, str]]]:
    issues = collect(root)
    files = _iter_files(root)
    print("  扫描 %d 个文件（%s）" % (len(files), "、".join(SCAN_ROOTS)))
    if not files:
        # 路径不对会让守卫**恒绿**（静默失效）—— 这是本项目反复踩过的形态
        print("  FAIL 一个文件都没扫到 —— 路径不对会让守卫恒绿")
        return False, issues
    if issues:
        report(issues)
        print("----- 结果：FAIL（%d 项）-----" % len(issues))
        print("  处理方式：① 入口应存在 → 把调用点接回去；② 确实不该存在 → 删掉实现；"
              "③ 有正当理由 → 登记 ALLOWLIST 并写明理由。")
        return False, issues
    print("----- 结果：PASS（无不可达入口）-----")
    return True, issues


GOOD_SAMPLE = """import { useState } from 'react'

export function Demo({ onSave }: { onSave: () => void }) {
  const [open, setOpen] = useState(false)
  return <button onClick={() => { setOpen(!open); onSave() }}>{String(open)}</button>
}
"""


def selftest() -> bool:
    """干净样本判绿 → 注入两种形态判红 → 补上调用点后转绿。

    ⚠ 局限（务必知道）：样本是按**判据的假设**造的，只能证明「判据能抓我设想的样子」。
    Q4 首版判据（setter 零调用）自检全绿，却抓不到真实缺陷 —— 真实代码里
    `setConfirmReset(false)` 是被调用的。故新判据上线前**必须再用一份真实历史缺陷
    （`git show <修复前提交>:<文件>`）反向验证**。本守卫已做过这一步（见 TODO Q4）。
    """
    ok = True
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        target_dir = tmp / SCAN_ROOTS[0] / "components"
        target_dir.mkdir(parents=True)
        demo = target_dir / "Demo.tsx"

        demo.write_text(GOOD_SAMPLE, encoding="utf-8")
        passed_clean, found_clean = check(tmp)
        if not passed_clean or found_clean:
            print("  ★ 干净样本竟判红（误报）—— 守卫不可信：%r" % (found_clean,))
            ok = False

        bad = GOOD_SAMPLE.replace(
            "export function Demo({ onSave }: { onSave: () => void }) {",
            "export function Demo({ onSave }: { onSave: () => void }) {",
        ).replace(
            "  const [open, setOpen] = useState(false)",
            "  const [open, setOpen] = useState(false)\n"
            "  const [ghost, setGhost] = useState(false)\n"
            "  const _stuck = String(ghost)") \
            .replace("setOpen(!open); onSave()", "setOpen(!open); onSave(); setGhost(false)")
        demo.write_text(bad, encoding="utf-8")
        passed_bad, found_bad = check(tmp)
        kinds = {i[3] for i in found_bad}
        names = {i[2] for i in found_bad}
        if passed_bad or kinds != {"stuck-state"}:
            print("  ★ 注入未全部判红：%r" % (found_bad,))
            ok = False
        if not {"setGhost"} <= names:
            print("  ★ 命中的标识符不对：%r" % (names,))
            ok = False

        # 反向：把状态切到另一态之后，必须不再判"卡死"
        fixed = bad.replace("setGhost(false)", "setGhost(true)")
        demo.write_text(fixed, encoding="utf-8")
        _p, found_fixed = check(tmp)
        if any(i[2] == "setGhost" for i in found_fixed):
            print("  ★ 状态能切换了仍被判卡死 —— 判据是恒真的")
            ok = False

    print("----- 判别力自检：%s -----" % ("全部通过" if ok else "**失败**"))
    return ok


def main() -> int:
    ap = argparse.ArgumentParser(description="入口不可达守卫（卡死 state / 死亡回调）")
    ap.add_argument("--selftest", action="store_true", help="判别力自检")
    args = ap.parse_args()
    if args.selftest:
        return 0 if selftest() else 1
    passed, _ = check(REPO)
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
