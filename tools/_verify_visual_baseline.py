# -*- coding: utf-8 -*-
"""视觉回归基线守卫（路线图 W1-5）：入库的那 10 张基线必须「齐、真、没被悄悄放宽」。

为什么需要它（而不是只靠 `_visual_regression.py`）
--------------------------------------------------
视觉对比本身要 Playwright + Edge + 已构建的前端 ⇒ 只能在本地跑（CI 显式 SKIP）。
而**基线文件是入库资产**：最容易发生的腐烂不是"比对算法坏了"，而是：
  · 有人删了几张图 / 改了文件名 ⇒ 少一个场景也照样绿；
  · 有人把阈值从 0.005% 改成 5% ⇒ 比对形同虚设；
  · 有人换掉 PNG 却不改 manifest ⇒ sha256 对不上（或更糟：只改 manifest 让差异合法化）；
  · 有人把冻结时钟改掉 / 撤掉模板接口桩 ⇒ 下一次 `--update` 会把**用户真实文件名**
    和当天日期拍进 PNG（隐私 + 天天漂）。
本守卫用**纯标准库**（不依赖 Pillow/numpy/Playwright）把这些可判定的腐烂点守死，
所以它可以在 CI 阻断。像素级比对仍在 `tools/_visual_regression.py`（本地消费者）。

判据（任一不成立 ⇒ 判红）
------------------------
  ① manifest schema 可读，`engine=msedge`、`viewport=1440×900`、主题恰为 light/dark；
  ② 场景集合与 runner 的 `SCENARIOS` 逐字一致，截图组合恰为 5×2，无重复无缺项；
  ③ 每张 PNG：存在、字节数 ≥ 20KB（白屏会远小于此）、IHDR 尺寸 == 视口、CRC 正确；
  ④ 每张 PNG 的 sha256 与 manifest 一致（换图必须同步改 manifest，不能"图变了还绿"）；
  ⑤ 阈值只能收紧：0 < max_changed_ratio ≤ 5e-5 的上限常量、pixel_delta ∈ [1,16]；
  ⑥ 噪声地板已记录且不高于阈值（否则基线把噪声固化）；
  ⑦ 冻结时钟 == runner 里的常量；`template_stub` 必须为真（防真实文件名入库）。

判别力自检（`--selftest`，全部在临时目录里做，零写仓）
----------------------------------------------------
  a) 干净副本              → 判绿
  b) 删一张基线            → 判红
  c) sha256 与磁盘不符      → 判红
  d) 尺寸字段被改           → 判红
  e) 少一个组合（9 张）     → 判红
  f) 阈值被放宽到 0.01      → 判红
  g) 噪声地板高于阈值       → 判红
  h) 冻结时钟被改           → 判红
  i) 模板桩被关             → 判红
  j) PNG 被截断到 100 字节  → 判红
  k) IHDR CRC 被破坏        → 判红
  l) 同一组合重复出现       → 判红
  m) engine 被改成其它浏览器 → 判红

运行
----
    web/backend/.venv/Scripts/python.exe tools/_verify_visual_baseline.py
    web/backend/.venv/Scripts/python.exe tools/_verify_visual_baseline.py --selftest

退出码：0 = PASS；1 = FAIL。
"""
from __future__ import annotations

try:
    import sys as _sys_c

    for _st_c in (_sys_c.stdout, _sys_c.stderr):
        getattr(_st_c, "reconfigure", lambda **_k: None)(errors="replace")
except Exception:  # noqa: BLE001 — 启动期兜底，失败不影响脚本本身
    pass

import copy
import hashlib
import json
import shutil
import sys
import tempfile
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BASELINE_DIR = ROOT / "tests" / "visual_baseline"
MANIFEST = BASELINE_DIR / "manifest.json"
MIN_PNG_BYTES = 20_000
# 阈值上限：**只准收紧**。实测噪声地板为 0 时取 5e-5；谁把它放大到 >5e-5 就判红。
MAX_RATIO_CEILING = 0.00005
PIXEL_DELTA_MAX = 16
PNG_SIG = b"\x89PNG\r\n\x1a\n"


def _runner_module():
    """把 `tools/` 加进 sys.path 后导入 runner，**常量只认它一份**（防两处漂移）。"""
    tools_dir = str(ROOT / "tools")
    if tools_dir not in sys.path:
        sys.path.insert(0, tools_dir)
    import _visual_regression as r  # noqa: PLC0415 — 延迟导入，避免与脚本同目录的路径问题

    return r


def _png_ihdr(path: Path) -> tuple[int, int] | str:
    """读 PNG 的 IHDR 宽高并校验 CRC；返回 (w,h) 或错误说明（**不**依赖 Pillow）。"""
    try:
        with open(path, "rb") as f:
            if f.read(8) != PNG_SIG:
                return "不是 PNG（签名不符）"
            raw_len = f.read(4)
            if len(raw_len) != 4:
                return "文件过短（缺 IHDR 长度）"
            length = int.from_bytes(raw_len, "big")
            ctype = f.read(4)
            if ctype != b"IHDR" or length < 8:
                return "首个块不是合法 IHDR"
            data = f.read(length)
            crc_raw = f.read(4)
            if len(data) != length or len(crc_raw) != 4:
                return "IHDR 数据不完整"
            if zlib.crc32(ctype + data) & 0xFFFFFFFF != int.from_bytes(crc_raw, "big"):
                return "IHDR CRC 不符（文件损坏）"
            return int.from_bytes(data[0:4], "big"), int.from_bytes(data[4:8], "big")
    except OSError as exc:
        return "读不出（%s）" % exc


def _sha256(path: Path) -> str:
    """流式计算文件 sha256（与 manifest 记录的逐张比对）。"""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def check_manifest(manifest: dict, base_dir: Path, runner) -> list[str]:
    """对**一份 manifest + 一个基线目录**做全部可判定检查；返回问题清单（空=通过）。

    抽成纯函数是为了让 `--selftest` 能在内存里注入漂移，而不必改仓内文件。
    """
    problems: list[str] = []
    expected_scenarios = [s[0] for s in runner.SCENARIOS]
    expected_themes = list(runner.THEMES)
    viewport = list(runner.VIEWPORT)

    if manifest.get("schema") != 1:
        problems.append("schema 不是 1（%r）" % manifest.get("schema"))
    if manifest.get("engine") != "msedge":
        problems.append("engine 不是 msedge（%r）——系统 Edge 通道是 W1-5 的取证前提"
                        % manifest.get("engine"))
    if not str(manifest.get("engine_version") or "").strip():
        problems.append("engine_version 为空（基线必须记住渲染器版本）")
    if list(manifest.get("viewport") or []) != viewport:
        problems.append("viewport=%r ≠ 期望 %r" % (manifest.get("viewport"), viewport))
    if list(manifest.get("themes") or []) != expected_themes:
        problems.append("themes=%r ≠ 期望 %r" % (manifest.get("themes"), expected_themes))
    if list(manifest.get("scenarios") or []) != expected_scenarios:
        problems.append("scenarios=%r ≠ runner.SCENARIOS 的 %r（少/多/改名都要同步）"
                        % (manifest.get("scenarios"), expected_scenarios))
    if manifest.get("clock") != runner.CLOCK:
        problems.append("冻结时钟=%r ≠ runner.CLOCK 的 %r（改了时钟 ⇒ 基线必然天天漂）"
                        % (manifest.get("clock"), runner.CLOCK))
    if manifest.get("template_stub") is not True:
        problems.append("template_stub 必须为 true —— 否则截图会带出 data/ 里的真实文件名入库")

    delta = manifest.get("pixel_delta")
    if not isinstance(delta, int) or not (1 <= delta <= PIXEL_DELTA_MAX):
        problems.append("pixel_delta=%r 不在 [1,%d]" % (delta, PIXEL_DELTA_MAX))
    ratio = manifest.get("max_changed_ratio")
    if not isinstance(ratio, (int, float)) or not (0 < float(ratio) <= MAX_RATIO_CEILING):
        problems.append("max_changed_ratio=%r 不在 (0, %.6f] —— 阈值只准收紧"
                        % (ratio, MAX_RATIO_CEILING))
    noise = manifest.get("noise_floor_ratio")
    if not isinstance(noise, (int, float)) or noise < 0:
        problems.append("noise_floor_ratio=%r 缺失或为负" % (noise,))
    elif isinstance(ratio, (int, float)) and float(noise) > float(ratio):
        problems.append("noise_floor_ratio=%r 高于阈值 %r —— 基线把噪声固化了"
                        % (noise, ratio))

    shots = manifest.get("shots")
    if not isinstance(shots, list) or len(shots) != len(expected_scenarios) * len(expected_themes):
        n = len(shots) if isinstance(shots, list) else "非列表"
        problems.append("shots 条数=%s ≠ 期望 %d（5 场景 × 2 主题）"
                        % (n, len(expected_scenarios) * len(expected_themes)))
        return problems  # 结构不成立时后面逐条检查没有意义

    seen: set[tuple[str, str]] = set()
    for i, shot in enumerate(shots):
        where = "shots[%d]" % i
        if not isinstance(shot, dict):
            problems.append("%s 不是对象" % where)
            continue
        sc = shot.get("scenario")
        theme = shot.get("theme")
        key = (sc, theme)
        if sc not in expected_scenarios:
            problems.append("%s 的场景 %r 不在登记集合里" % (where, sc))
        if theme not in expected_themes:
            problems.append("%s 的主题 %r 不在登记集合里" % (where, theme))
        if key in seen:
            problems.append("%s 组合 %r 重复出现" % (where, key))
        seen.add(key)
        name = shot.get("file")
        if not isinstance(name, str) or not name:
            problems.append("%s 缺 file" % where)
            continue
        if name != "%s.%s.png" % (sc, theme):
            problems.append("%s 文件名 %r ≠ 约定的 %r" % (where, name, "%s.%s.png" % (sc, theme)))
        png = base_dir / name
        if not png.is_file():
            problems.append("%s 基线文件不在：%s" % (where, name))
            continue
        size = png.stat().st_size
        if size < MIN_PNG_BYTES:
            problems.append("%s 只有 %d 字节（< %d）——白屏/未渲染的典型特征"
                            % (where, size, MIN_PNG_BYTES))
        wh = _png_ihdr(png)
        if isinstance(wh, str):
            problems.append("%s PNG 不可读：%s" % (where, wh))
        elif list(wh) != viewport:
            problems.append("%s PNG 尺寸 %r ≠ 视口 %r" % (where, list(wh), viewport))
        want = str(shot.get("sha256") or "")
        got = _sha256(png)
        if got != want:
            problems.append("%s sha256 与 manifest 不符（图被换过却未重建基线）" % where)
        if shot.get("bytes") != size:
            problems.append("%s bytes=%r 与磁盘 %d 不符" % (where, shot.get("bytes"), size))
        if [shot.get("width"), shot.get("height")] != viewport:
            problems.append("%s 记录的尺寸 %r ≠ 视口 %r"
                            % (where, [shot.get("width"), shot.get("height")], viewport))

    missing = {(s, t) for s in expected_scenarios for t in expected_themes} - seen
    if missing:
        problems.append("缺少组合：%s" % sorted(missing))
    return problems


def _load(path: Path) -> dict:
    """读 JSON 文件；调用方须把 OSError/ValueError 转成显式 FAIL（不可静默当绿）。"""
    return json.loads(path.read_text(encoding="utf-8"))


def cmd_check() -> int:
    """校验入库基线：读 manifest + 逐张核对磁盘；返回 0=PASS / 1=FAIL。"""
    print("=" * 66)
    print("视觉回归基线守卫（W1-5）")
    print("=" * 66)
    runner = _runner_module()
    if not MANIFEST.is_file():
        print("FAIL：基线清单不在 %s —— 先跑 tools/_visual_regression.py --update --reason …"
              % MANIFEST.relative_to(ROOT).as_posix())
        return 1
    try:
        manifest = _load(MANIFEST)
    except (OSError, ValueError) as exc:
        print("FAIL：基线清单读不出/不是合法 JSON（%s: %s）" % (type(exc).__name__, exc))
        return 1
    problems = check_manifest(manifest, BASELINE_DIR, runner)
    n = len(manifest.get("shots") or [])
    print("  基线：%s（%d 张 · 引擎 %s · 噪声地板 %s · 阈值 %s）"
          % (BASELINE_DIR.relative_to(ROOT).as_posix(), n,
             manifest.get("engine_version"), manifest.get("noise_floor_ratio"),
             manifest.get("max_changed_ratio")))
    print("  场景：%s" % "、".join(manifest.get("scenarios") or []))
    if problems:
        for p in problems:
            print("  ✗ %s" % p)
        print("----- 结果：FAIL（%d 条）-----" % len(problems))
        return 1
    print("----- 结果：PASS（基线齐全、sha 新鲜、尺寸/CRC 正确、阈值未放宽、时钟与桩在位）-----")
    return 0


def _expect(problems: list[str], label: str, want_red: bool, hits: list[int]) -> bool:
    """打印一格自检结果并记账：hits[0]=符合预期，hits[1]=不符。"""
    ok = bool(problems) == want_red
    hits[0 if ok else 1] += 1
    print("  [%s] %s（%d 条）" % ("OK " if ok else "BAD", label, len(problems)))
    return ok


def cmd_selftest() -> int:
    """判别力自检：把真实基线复制到临时目录，注入 14 格漂移并逐格断言；返回 0/1。"""
    print("=" * 66)
    print("视觉回归基线守卫 · 判别力自检（临时目录，零写仓）")
    print("=" * 66)
    runner = _runner_module()
    if not MANIFEST.is_file():
        print("FAIL：没有现成基线，无法做注入自检 —— 先 --update 建基线")
        return 1
    try:
        base_manifest = _load(MANIFEST)
    except (OSError, ValueError) as exc:
        print("FAIL：基线清单读不出/不是合法 JSON（%s: %s）" % (type(exc).__name__, exc))
        return 1
    tmp = Path(tempfile.mkdtemp(prefix="visguard_", dir=str(ROOT / "logs")))
    hits = [0, 0]
    try:
        for png in BASELINE_DIR.glob("*.png"):
            shutil.copy2(png, tmp / png.name)
        clean = check_manifest(copy.deepcopy(base_manifest), tmp, runner)
        ok = _expect(clean, "干净副本 → 判绿", False, hits)

        def inject_manifest(label: str, mutate) -> None:
            """深拷贝基线并注入一处 manifest 漂移；断言必须判红并累积 ok。"""
            nonlocal ok
            m = copy.deepcopy(base_manifest)
            mutate(m)
            ok = _expect(check_manifest(m, tmp, runner), label, True, hits) and ok

        inject_manifest("阈值被放宽到 0.01 → 判红",
                        lambda m: m.__setitem__("max_changed_ratio", 0.01))
        inject_manifest("噪声地板高于阈值 → 判红",
                        lambda m: m.__setitem__("noise_floor_ratio", 0.001))
        inject_manifest("冻结时钟被改 → 判红",
                        lambda m: m.__setitem__("clock", "2026-10-30T10:00:00+08:00"))
        inject_manifest("模板桩被关 → 判红",
                        lambda m: m.__setitem__("template_stub", False))
        inject_manifest("engine 换成其它浏览器 → 判红",
                        lambda m: m.__setitem__("engine", "chromium-download"))
        inject_manifest("少一个组合（9 张）→ 判红",
                        lambda m: m["shots"].pop())
        inject_manifest("同一组合重复出现 → 判红",
                        lambda m: m["shots"].__setitem__(1, copy.deepcopy(m["shots"][0])))
        inject_manifest("某张图的 sha256 被改 → 判红",
                        lambda m: m["shots"][0].__setitem__("sha256", "0" * 64))
        inject_manifest("某张图的尺寸字段被改 → 判红",
                        lambda m: m["shots"][0].__setitem__("width", 1280))

        victim = tmp / base_manifest["shots"][0]["file"]
        backup = tmp / "_backup.png"
        shutil.copy2(victim, backup)
        victim.unlink()
        ok = _expect(check_manifest(copy.deepcopy(base_manifest), tmp, runner),
                     "删一张基线 → 判红", True, hits) and ok
        shutil.copy2(backup, victim)

        victim.write_bytes(victim.read_bytes()[:100])
        ok = _expect(check_manifest(copy.deepcopy(base_manifest), tmp, runner),
                     "PNG 被截断到 100 字节 → 判红", True, hits) and ok
        shutil.copy2(backup, victim)

        raw = bytearray(victim.read_bytes())
        raw[29] ^= 0xFF  # IHDR 数据区里翻一位 ⇒ CRC 必不符
        victim.write_bytes(bytes(raw))
        ok = _expect(check_manifest(copy.deepcopy(base_manifest), tmp, runner),
                     "IHDR CRC 被破坏 → 判红", True, hits) and ok
        shutil.copy2(backup, victim)

        clean2 = check_manifest(copy.deepcopy(base_manifest), tmp, runner)
        ok = _expect(clean2, "还原后 → 判绿（不误报）", False, hits) and ok
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("-" * 66)
    print("  自检：%d / %d 通过" % (hits[0], hits[0] + hits[1]))
    print("----- 结果：%s -----" % ("PASS" if ok and hits[1] == 0 else "FAIL"))
    return 0 if ok and hits[1] == 0 else 1


def main(argv: list[str] | None = None) -> int:
    """CLI 入口：默认校验；`--selftest` 跑判别力自检。"""
    import argparse

    ap = argparse.ArgumentParser(description="视觉回归基线守卫（W1-5）")
    ap.add_argument("--selftest", action="store_true", help="判别力自检（注入漂移 → 必须判红）")
    args = ap.parse_args(argv)
    return cmd_selftest() if args.selftest else cmd_check()


if __name__ == "__main__":
    raise SystemExit(main())
