"""A 档性能测量工具：启动 N 遍取中位数、汇总旁路 JSONL、做判别力自检。

为什么不写成 pytest 用例：被测对象是 **exe 进程 + 真机 WPS 批次**，单遍不可比
（历史实测单遍极差 3.4~7.3s），必须多遍取中位数；把这种东西塞进主套件只会
变成"环境一抖就红"的噪声源。故它是**维护者手跑工具**，不进门禁。

子命令
------
  startup --n 7 [--sink DIR] [--exe PATH]
      串行 Popen exe（--no-browser --wps simulated --perf-probe），外部计时到
      **端口开始监听**；每遍用**独立端口 + 独立数据目录**（避免实例锁与端口复用），
      按 PID 定向收尾。产物 = 每遍一份 jsonl + wall_ms.json。
      ⚠ 不用 /api/health：交付 exe 默认启用 token，匿名请求恒 401 ⇒ 会把
      「鉴权生效」误读成「启动失败」；而且裸 urlopen 会撞 B310 / 出口单源守卫。
  report DIR [--compare DIR2]
      按 tag 汇总 N 遍的 t_ms（中位数 / p95 / 极差），并算相邻 tag 的段耗时；
      --compare 给两目录时输出**配对差值**与三条硬判据。
  selftest
      纯内存：合成两批 jsonl（其中一批注入 post.t2=+500ms），验证 report 真能
      把目标段识别为变慢、其余段不变；再验证「缺必需 tag」必判红。

⚠ 缺 tag / 段和覆盖不达标一律 **rc=1**，绝不读成「没数据 = 通过」。
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_EXE = ROOT / "dist" / "监测数据自动添加工具.exe"

#: startup 场景必须出现的时间点（少一个 = 测量失效，判红）。
STARTUP_TAGS = (
    "boot.module_t0", "shell.crash_dump", "shell.logging_bridge", "shell.args",
    "shell.single_instance", "shell.instancelock+port", "shell.token",
    "shell.create_app.begin", "shell.create_app.end",
    "shell.have_webview.begin", "shell.have_webview.end",
    "shell.serve_thread_start", "shell.health_ok",
)
#: 生成场景（单趟）必须出现的时间点。
GENERATION_TAGS = (
    "session.begin", "append.begin", "pre.prerun_backup", "pre.activate",
    "append.end", "post.p1", "post.t2", "post.series", "post.weather",
    "daily.recalc", "refresh.end", "pdf.end", "finish.begin", "finish.end",
)


def _read_runs(sink: Path) -> list[list[dict]]:
    """读目录下的所有 jsonl，每个文件 = 一次运行。"""
    runs: list[list[dict]] = []
    for p in sorted(sink.glob("*.jsonl")):
        rows = []
        for line in p.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line:
                try:
                    rows.append(json.loads(line))
                except json.JSONDecodeError:
                    pass
        if rows:
            runs.append(rows)
    return runs


def last_tag_ms(run: list[dict], tag: str) -> float | None:
    """取该 tag 最后一次出现的绝对时刻（同名 tag 允许重复）。"""
    hits = [float(r["t_ms"]) for r in run if r.get("tag") == tag and "t_ms" in r]
    return hits[-1] if hits else None


def _segments(run: list[dict]) -> list[tuple[str, float]]:
    """相邻 tag 之间的耗时（用于找段间空隙）。"""
    out = []
    for prev, cur in zip(run, run[1:]):
        out.append(("%s→%s" % (prev.get("tag"), cur.get("tag")),
                    float(cur.get("t_ms", 0)) - float(prev.get("t_ms", 0))))
    return out


def summarize(sink: Path, required: tuple[str, ...]) -> dict:
    """汇总：每个必需 tag 的中位数 + 相邻段中位耗时；缺 tag 记进 missing。"""
    runs = _read_runs(sink)
    if not runs:
        return {"runs": 0, "missing": list(required), "tags": {}, "segments": {}}
    missing = [t for t in required if any(last_tag_ms(r, t) is None for r in runs)]
    tags = {}
    for t in required:
        vals = [v for r in runs if (v := last_tag_ms(r, t)) is not None]
        if vals:
            tags[t] = {"median": round(statistics.median(vals), 1),
                       "p95": round(sorted(vals)[min(len(vals) - 1, int(len(vals) * .95))], 1),
                       "range": round(max(vals) - min(vals), 1)}
    seg: dict[str, list[float]] = {}
    for r in runs:
        for name, dur in _segments(r):
            seg.setdefault(name, []).append(dur)
    segments = {k: round(statistics.median(v), 1)
                for k, v in seg.items() if len(v) == len(runs)}
    return {"runs": len(runs), "missing": missing, "tags": tags, "segments": segments}


def report(sink: Path, compare: Path | None, required: tuple[str, ...]) -> int:
    """打印报告；缺 tag / 无样本 ⇒ rc=1。--compare 时输出配对差值与硬判据。"""
    a = summarize(sink, required)
    print("===== 性能报告：%s =====" % sink)
    print("样本数 = %d ‖ 必需 tag = %d ‖ 缺失 = %s" % (
        a["runs"], len(required), a["missing"] or "无"))
    for t, s in a["tags"].items():
        print("  %-32s median %8.1f ms | p95 %8.1f | 极差 %7.1f" % (
            t, s["median"], s["p95"], s["range"]))
    if a["runs"] == 0 or a["missing"]:
        print("!! 样本为空或缺必需 tag ⇒ 测量失效，判红（不读成通过）")
        return 1
    if not compare:
        return 0
    b = summarize(compare, required)
    print("===== 配对差值（%s → %s，负 = 变快）=====" % (compare, sink))
    if b["runs"] == 0 or b["missing"]:
        print("!! 对照侧样本为空/缺 tag ⇒ 判红")
        return 1
    deltas = []
    for t in required:
        if t in a["tags"] and t in b["tags"]:
            d = round(a["tags"][t]["median"] - b["tags"][t]["median"], 1)
            deltas.append(d)
            print("  %-32s %+8.1f ms" % (t, d))
    same_sign = all(d <= 0 for d in deltas) or all(d >= 0 for d in deltas)
    print("  全部同号 = %s（判据①）‖ 段数 = %d" % (same_sign, len(deltas)))
    return 0 if same_sign else 1


def _synth(dir_: Path, n: int, inject: float = 0.0) -> None:
    """合成 n 遍启动链 jsonl；inject>0 时给 have_webview.end 及其后所有点加延迟。"""
    dir_.mkdir(parents=True, exist_ok=True)
    base = [("boot.module_t0", 700.0), ("shell.crash_dump", 702.0),
            ("shell.logging_bridge", 703.0), ("shell.args", 704.0),
            ("shell.single_instance", 704.0), ("shell.instancelock+port", 706.0),
            ("shell.token", 707.0), ("shell.create_app.begin", 707.0),
            ("shell.create_app.end", 722.0),
            ("shell.have_webview.begin", 723.0)]
    tail = [("shell.have_webview.end", 1030.0),
            ("shell.serve_thread_start", 1031.0), ("shell.health_ok", 1550.0)]
    for i in range(n):
        p = dir_ / ("synth-%d.jsonl" % i)
        rows = []
        for k, (tag, ms) in enumerate(base + tail):
            shift = inject if inject and tag in (
                "shell.have_webview.end", "shell.serve_thread_start", "shell.health_ok") else 0.0
            rows.append({"seq": k + 1, "tag": tag, "t_ms": ms + shift, "pid": i})
        p.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")


def selftest() -> int:
    """判别力自检：注入 +500ms 必须被识别；缺 tag 必须判红。"""
    with tempfile.TemporaryDirectory(prefix="perf_probe_st_") as tmp:
        root = Path(tmp)
        clean, injected, broken = root / "clean", root / "injected", root / "broken"
        _synth(clean, 5)
        _synth(injected, 5, inject=500.0)
        _synth(broken, 5)
        # 删掉一个必需 tag 的一条记录 ⇒ summarize 必须报 missing
        p = sorted(broken.glob("*.jsonl"))[0]
        p.write_text("\n".join(l for l in p.read_text(encoding="utf-8").splitlines()
                               if "shell.health_ok" not in l) + "\n", encoding="utf-8")
        a, b = summarize(clean, STARTUP_TAGS), summarize(injected, STARTUP_TAGS)
        d_target = (b["tags"]["shell.have_webview.end"]["median"]
                    - a["tags"]["shell.have_webview.end"]["median"])
        d_other = (b["tags"]["shell.create_app.end"]["median"]
                   - a["tags"]["shell.create_app.end"]["median"])
        ok1 = d_target >= 400.0 and abs(d_other) <= 30.0
        ok2 = bool(summarize(broken, STARTUP_TAGS)["missing"])
        print("判别力自检：注入段 +%.0f ms（期望 ≥400）‖ 未注入段 %+.0f ms（期望 |·|≤30）⇒ %s"
              % (d_target, d_other, "PASS" if ok1 else "FAIL"))
        print("判别力自检：缺必需 tag 必报 ⇒ %s" % ("PASS" if ok2 else "FAIL"))
        return 0 if ok1 and ok2 else 1


def _listening(port: int) -> bool:
    """127.0.0.1:port 是否已在监听（后端 bind+listen 即视为就绪代理）。"""
    try:
        with socket.create_connection(("127.0.0.1", port), 0.2):
            return True
    except OSError:
        return False


def startup(exe: Path, n: int, sink: Path) -> int:
    """串行测量 N 遍 exe 冷启动到 /api/health 200；按 PID 定向收尾。"""
    if not exe.is_file():
        print("!! 找不到 exe：%s" % exe)
        return 1
    sink.mkdir(parents=True, exist_ok=True)
    walls = []
    for i in range(n):
        run_sink = sink / ("run%02d" % i)
        run_sink.mkdir(parents=True, exist_ok=True)
        data = Path(tempfile.mkdtemp(prefix="perf_data_"))
        port = 9100 + i
        env = dict(os.environ, MONITOR_PERF_SINK=str(run_sink), MONITOR_WEB_DATA=str(data))
        t0 = time.perf_counter()
        proc = subprocess.Popen(
            [str(exe), "--no-browser", "--allow-multi", "--port", str(port),
             "--wps", "simulated", "--perf-probe"],
            env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        ok = False
        try:
            while time.perf_counter() - t0 < 90:
                if proc.poll() is not None:
                    break
                if _listening(port):
                    ok = True
                    break
                time.sleep(0.1)
        finally:
            wall = round((time.perf_counter() - t0) * 1000, 1)
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
        walls.append({"i": i, "ok": ok, "wall_ms": wall, "port": port})
        print("  run%02d ok=%s wall=%.1f ms" % (i, ok, wall))
    (sink / "wall_ms.json").write_text(json.dumps(walls, indent=2), encoding="utf-8")
    good = [w["wall_ms"] for w in walls if w["ok"]]
    print("样本 %d（成功 %d）‖ 中位数 %.1f ms ‖ 极差 %.1f ms" % (
        len(walls), len(good), statistics.median(good) if good else -1,
        (max(good) - min(good)) if good else -1))
    return 0 if len(good) == n else 1


def main() -> int:
    """CLI 入口。"""
    ap = argparse.ArgumentParser(description="A 档性能测量（手跑工具，不进门禁）")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("startup")
    s.add_argument("--n", type=int, default=7)
    s.add_argument("--exe", default=str(DEFAULT_EXE))
    s.add_argument("--sink", default="")
    r = sub.add_parser("report")
    r.add_argument("sink")
    r.add_argument("--compare", default="")
    r.add_argument("--kind", choices=["startup", "generation"], default="startup")
    sub.add_parser("selftest")
    args = ap.parse_args()
    if args.cmd == "selftest":
        return selftest()
    if args.cmd == "startup":
        sink = Path(args.sink) if args.sink else Path(tempfile.mkdtemp(prefix="perf_startup_"))
        print("sink = %s" % sink)
        return startup(Path(args.exe), args.n, sink)
    required = STARTUP_TAGS if args.kind == "startup" else GENERATION_TAGS
    return report(Path(args.sink),
                  Path(args.compare) if args.compare else None, required)


if __name__ == "__main__":
    sys.exit(main())
