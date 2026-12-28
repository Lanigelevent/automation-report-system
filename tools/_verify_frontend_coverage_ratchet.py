"""P1-5 验收：证明覆盖率阈值**真的会阻断**，不是装饰。

做法：把 vite.config.ts 的 thresholds 临时抬到 99（不可能达到）→ 跑
`vitest run --coverage` → 必须**失败**且输出里点名 thresholds → 还原配置 →
复跑必须**通过**。

为什么必须实测：配置里写一个 thresholds 块，与 CI 真的会因为它变红，是两件事。
阈值写错键名、写进不被读取的位置、或被后续配置覆盖，都会导致「看着有、其实不挡」。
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


import os
import pathlib
import re
import subprocess
import sys
from pathlib import Path

# 从 __file__ 推导项目根（2026-10-17 L1）：原写死本机绝对路径，换机/换用户名即
# 「找不到路径」——而本守卫刻意不进 CI（要连跑两遍全量覆盖率），写错的代价不会被
# CI 拦住，只会在换机后突然发作。tool 位于 <root>/tools/ 下，故 parents[1] 即根。
ROOT = pathlib.Path(__file__).resolve().parents[1]
FE = ROOT / "web" / "frontend"
CFG = FE / "vite.config.ts"


def _find_node() -> str:
    """定位 node.exe：优先读 ``NODE_DIR``（与 ci.yml 同口径），再回落常见便携位置。

    【2026-10-16】原实现把本机绝对路径写死，换机即失效 —— 本守卫刻意**不进 CI**
    （要连跑两遍全量覆盖率，属发版前本地实证工具），所以写错的代价不会被 CI 拦住，
    只会在换机后以「找不到 node」的形态突然发作。改为环境变量优先 + 路径回落兜底。
    """
    cands: list[str] = []
    env = os.environ.get("NODE_DIR")
    if env:
        cands.append(os.path.join(env, "node.exe"))
    # 【2026-12-25 审查轮】按当前用户 home + 便携目录 glob 定位（不再写死 /Users/ZCX）
    home = os.path.expanduser("~")
    cands.append(os.path.join(home, "AppData", "Local", "node-portable",
                              "node-v26.13.1-win-x64", "node.exe"))
    import glob
    cands += sorted(glob.glob(os.path.join(
        home, "AppData", "Local", "node-portable", "node-v*", "node.exe")))
    for c in cands:
        if os.path.isfile(c):
            return c
    raise SystemExit(
        "找不到 node.exe —— 请设置 NODE_DIR 指向便携 Node 目录（与 ci.yml 的 NODE_DIR 同口径）")


NODE = _find_node()

KEYS = ("statements", "branches", "functions", "lines")


def _thresholds(text: str) -> dict[str, int]:
    """从 vite.config.ts 里**动态**读出当前阈值。

    2026-10-17 L2：原实现把阈值写死成 ("statements: 82", ...)。阈值一旦按棘轮上调
    （本轮 82→88），脚本就定位不到、直接 FAIL —— 报错本身是对的（不静默），
    但正确做法是**跟着配置走**：阈值是棘轮，守卫不该有第二份真值。
    """
    m = re.search(r"thresholds\s*:\s*\{(.*?)\}", text, re.S)
    if not m:
        return {}
    return {k: int(v) for k, v in re.findall(r"(\w+)\s*:\s*(\d+)", m.group(1))}


def _set_threshold(text: str, key: str, value: int) -> str:
    """把某个阈值键改成任意值（按正则，不依赖当前数字）。"""
    return re.sub(r"(%s\s*:\s*)\d+" % re.escape(key), r"\g<1>%d" % value, text, count=1)


def run_coverage() -> tuple[int, str]:
    p = subprocess.run(
        [NODE, "node_modules/vitest/vitest.mjs", "run", "--coverage"],
        cwd=FE, capture_output=True, text=True, encoding="utf-8", errors="replace",
        env={**__import__("os").environ, "NODE_OPTIONS": "--max-old-space-size=4096"},
    )
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def _dump_failure(out: str, stage: str) -> None:
    """把失败现场的**完整**输出落盘到系统临时目录，并打印路径。

    【2026-10-17 加固】为什么需要：本守卫存在**低频偶发失败**（实测约 1/5，
    表现为「基线就未通过」，单独跑与连跑 vitest 多次均不复现）。追查时最痛的是
    **终端输出被 `grep`/`tail` 截断** —— 真正的报错就在被截掉那几千字符里。
    落盘后无论终端怎么过滤，事后都能查；同时把 node 路径、NODE_OPTIONS、实际阈值
    一并写进去，下次失败一眼能分清「配置被污染 / node 找不到 / 覆盖率真掉了」三种情况。
    """
    try:
        import datetime
        import tempfile
        path = os.path.join(tempfile.gettempdir(), "coverage-ratchet-fail.log")
        with Path(path).open("w", encoding="utf-8") as fh:
            fh.write("阶段：%s\n时间：%s\nnode：%s\nNODE_OPTIONS=%s\n阈值配置：%s\n\n%s\n"
                     % (stage,
                        datetime.datetime.now().isoformat(timespec="seconds"),
                        NODE, os.environ.get("NODE_OPTIONS", ""),
                        _thresholds(CFG.read_text(encoding="utf-8")), out))
        print("  ↳ 完整输出已落盘：%s" % path)
    except Exception as exc:                     # 落盘失败不能盖住真问题
        print("  ↳ 完整输出落盘失败（%s），以下为末尾片段" % type(exc).__name__)


def main() -> int:
    backup = CFG.read_bytes()
    problems: list[str] = []
    text0 = backup.decode("utf-8")
    cur = _thresholds(text0)
    if set(cur) != set(KEYS):
        print("FAIL 未能从 vite.config.ts 解析出完整 thresholds 块：%r" % cur)
        return 1
    label = "/".join(str(cur[k]) for k in KEYS)

    # 探针有效性预检：每个键都必须**真的能被改写**，否则下面的"注入不阻断"判定是恒假
    for k in KEYS:
        if _set_threshold(text0, k, 99) == text0:
            print("FAIL 探针无法改写阈值 %s（正则需更新）" % k)
            return 1

    try:
        # ---- 基线：当前阈值必须通过 ----
        rc, out = run_coverage()
        if rc != 0:
            _dump_failure(out, "基线")
            print("FAIL 基线就未通过（阈值 %s 应当通过）" % label)
            print("  实际读到的阈值：%s" % (_thresholds(text0) or "解析失败"))
            print("  node：%s" % NODE)
            print(out[-1500:])
            return 1
        print("[基线] 阈值 %s → vitest 通过" % label)

        # ---- 抬到不可能达到 → 必须失败 ----
        text = text0
        for k in KEYS:
            text = _set_threshold(text, k, 99)
        CFG.write_text(text, encoding="utf-8")
        rc, out = run_coverage()
        if rc == 0:
            problems.append("阈值抬到 99 后 vitest 仍通过 —— thresholds **不阻断**，是装饰")
        else:
            hit = [l.strip() for l in out.splitlines() if "threshold" in l.lower()]
            print("[注入] 阈值抬到 99 → vitest 失败（rc=%d）" % rc)
            for h in hit[:3]:
                print("        " + h[:100])
            if not hit:
                problems.append("vitest 失败了但输出未点名 thresholds —— 可能因别的原因失败，判据不可信")
        CFG.write_bytes(backup)
    finally:
        CFG.write_bytes(backup)

    rc, out = run_coverage()
    if rc != 0:
        _dump_failure(out, "还原后")
        problems.append("还原后 vitest 仍未通过")
    else:
        print("[还原] 阈值 %s → vitest 通过" % label)

    if problems:
        print("----- 结果：FAIL -----")
        for p in problems:
            print("  FAIL " + p)
        return 1
    print("----- 结果：PASS（阈值确实阻断，且阈值口径与守卫一致）-----")
    return 0


if __name__ == "__main__":
    sys.exit(main())