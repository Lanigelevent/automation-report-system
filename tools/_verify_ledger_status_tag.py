# -*- coding: utf-8 -*-
"""台账状态列**必须带标记**（✅/❌/👁/⚠/◑/🏃/⏳/⛔ 任一）。

为什么要有这条
--------------
台账"状态列"是**第一把尺子**看落地状态的入口：没有标记的行，
读者无法一眼区分「已闭环」与「还在动」，而**数字/状态滞后于代码**是本仓
反复踩过的第三类问题（§491 TM-27 / §492 CI 夹具 / §494 B3 数字过期）。

本守卫只管**格式**（首字符是标记），不管结论对不对 —— 结论由
`_verify_ledger_table_structure` 与各条目的判据负责。

判别力
------
改坏必红：把任一已标记行的首字符换成字母 ⇒ 判红；还原 ⇒ 复绿。
"""
from __future__ import annotations

import pathlib
import re
import sys

#: 允许的状态标记（首字符）
ALLOWED_TAGS = ("✅", "❌", "👁", "⚠", "◑", "🏃", "⏳", "⛔")

#: 台账表行的识别：`| 编号 | ... | 状态 |`
_ROW_RE = re.compile(r"^\|\s*([A-Z]{1,3}-?\d+|W\d+-\d*|S\d+|OPT-\d+|B\d+|M\d+-[a-z]|\d+\.\d+[a-z]?)\s*\|")


def _check(path: pathlib.Path) -> list[str]:
    """返回问题描述列表；空 = PASS。"""
    bad: list[str] = []
    for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if line.startswith("#### ") or line.startswith("### ") or line.startswith("## "):
            continue
        if line.startswith("|"):
            m = _ROW_RE.match(line)
            if not m:
                continue
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if len(cells) < 3:
                continue
            ident, state = cells[0], cells[-1]
            if not state:
                bad.append("L%-5s %-8s 状态列为空" % (lineno, ident))
            elif not state.startswith(ALLOWED_TAGS):
                bad.append("L%-5s %-8s 状态列无标记（首字符 %r）：%s"
                           % (lineno, ident, state[:1], state[:60]))
    return bad


def main() -> int:
    root = pathlib.Path(__file__).resolve().parents[1]
    # §502 文档重构：台账迁入 records/（说明性文档才留在 docs/）
    ledger = root / "records" / "TODO.md"
    if not ledger.is_file():
        print("找不到台账：%s" % ledger)
        return 2
    bad = _check(ledger)
    if bad:
        print("状态列无标记（必须以 %s 任一开头）：" % "".join(ALLOWED_TAGS))
        for item in bad:
            print("  " + item)
        print("----- 结果：FAIL（%d 处）-----" % len(bad))
        return 1
    print("----- 结果：PASS（状态列均带标记）-----")
    return 0


def selftest() -> int:
    """判别力自检：带标记行判绿 / 无标记或空状态判红（合成台账，零副作用）。"""
    import tempfile

    cases = [
        ("带标记行（✅ 开头）判绿", "| A-1 | 描述 | ✅ 已闭环 |", True),
        ("无标记行（中文状态）判红", "| A-2 | 描述 | 待处理 |", False),
        ("状态列为空判红", "| A-3 | 描述 |  |", False),
        ("非台账行忽略（不误报）", "| 普通表格 | 内容 | 嗯 |", True),
    ]
    bad = 0
    with tempfile.TemporaryDirectory() as td:
        for name, row, want_ok in cases:
            f = pathlib.Path(td) / "TODO.md"
            f.write_text("# T\n\n| 编号 | 描述 | 状态 |\n|---|---|---|\n" + row + "\n",
                         encoding="utf-8")
            got_ok = not _check(f)
            good = (got_ok == want_ok)
            print("  [%s] %s" % ("OK" if good else "FAIL", name))
            if not good:
                bad += 1
    print("[SELFTEST] %d/%d 格合预期" % (len(cases) - bad, len(cases)))
    return 0 if bad == 0 else 2


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(selftest())
    sys.exit(main())
