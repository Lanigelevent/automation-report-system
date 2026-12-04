"""把 ``python -X importtime`` 的输出解析成「谁把启动拖慢了」的可读清单。

用法：
  py -3 -X utf8 tools/_probe_import_time.py                 # 自己起一次子进程测桌面外壳
  py -3 -X utf8 tools/_probe_import_time.py --file logs/perf/.../importtime.txt

为什么单独一个脚本：``importtime`` 的行是 ``self | cumulative | module``，
嵌套用缩进表示层级，**直接 tail 出来的最大 self 不是最慢的那条链**。
本脚本按 cumulative 排序，并保留模块名前缀，便于定位「哪个顶层 import 拉起了 openpyxl」。

⚠ 这是**源码态**测量（与 exe 内 import 成本同构，但不含 PyInstaller 解压）。
  exe 形态的解压段请用 ``_measure_perf.py startup`` 的外部墙钟 − boot.module_t0 分离。
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_LINE = re.compile(r"^import time:\s+(\d+) \|\s+(\d+) \|\s+(.*)$")


def parse(text: str) -> list[tuple[int, int, str]]:
    """返回 [(self_us, cumulative_us, module), ...]，按 cumulative 降序。"""
    rows = []
    for line in text.splitlines():
        m = _LINE.match(line)
        if m:
            rows.append((int(m.group(1)), int(m.group(2)), m.group(3).strip()))
    return sorted(rows, key=lambda r: -r[1])


def measure() -> str:
    """在源码态起一次子进程，抓 importtime 的 stderr。"""
    env = dict(os.environ, PYTHONPATH="%s;%s" % (ROOT / "src", ROOT / "web"))
    cmd = [sys.executable, "-X", "importtime", "-c", "import desktop_shell"]
    p = subprocess.run(cmd, cwd=str(ROOT / "web"), env=env,
                       capture_output=True, text=True, timeout=120)
    return p.stderr or ""


def main() -> int:
    """CLI 入口。"""
    ap = argparse.ArgumentParser(description="importtime 解析（手跑工具）")
    ap.add_argument("--file", default="")
    ap.add_argument("--top", type=int, default=20)
    args = ap.parse_args()
    text = Path(args.file).read_text(encoding="utf-8", errors="replace") if args.file else measure()
    if not text.strip():
        print("!! importtime 输出为空 ⇒ 没测到，不读成通过")
        return 1
    rows = parse(text)
    if not rows:
        print("!! 解析不到 import time 行 ⇒ 判红")
        return 1
    print("解析到 %d 条 import 记录；按 cumulative 前 %d：" % (len(rows), args.top))
    for self_us, cum_us, mod in rows[:args.top]:
        print("  %10d us cumulative | %9d us self | %s" % (cum_us, self_us, mod))
    return 0


if __name__ == "__main__":
    sys.exit(main())
