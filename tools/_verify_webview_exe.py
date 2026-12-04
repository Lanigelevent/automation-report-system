# -*- coding: utf-8 -*-
"""A2 桌面外壳（WebView2）exe 验收闸门。

为什么需要它：A2 版的交付物是**换渲染器**后的 exe，它的成败标准与传统 GUI 不同 ——
不是"控件在不在"，而是"**Chromium 内核真的把 Web 页面渲染出来了吗**"。
本脚本用 exe **自带的自检模式**取证：`--selftest` 会建 WebView2 窗口 → 等页面加载 →
读回 DOM（标题/节点数/卡片数/#root）→ 关窗 → 把结论落盘成 JSON。
于是"渲染成功"这件事有了**可复现的机器判据**，而不是靠人眼看一眼。

判据（全部来自 exe 自己读回的 DOM）：
  · 构建完整性（不依赖运行）：exe 内确实含 WebView2Loader.dll / Python.Runtime(或 clr.pyd)
    / app/static —— 防止"用没装 pywebview 的解释器构建"产出的残废 exe 蒙混过关
  · ok == true
  · #root 挂载点存在
  · 侧栏导航项 ≥ 4 / 可见文本长度 ≥ 200 / .card ≥ 5 —— **与数据量无关**的结构判据
  · DOM 节点数 ≥ 80（宽松兜底）—— 排除"白屏但窗口正常"这类假绿
    （原先写死 > 200，实测那只是"测试机数据目录里有记录"时的数字，
      对真实首启空库会误判 → 已改为上面这组稳定判据）
  · engine 字段回填           —— 顺带确认打包后仍能判定 WPS 引擎

用法：
  PYTHONPATH= py -3 tools/_verify_webview_exe.py
  PYTHONPATH= py -3 tools/_verify_webview_exe.py --exe "dist/监测数据自动添加工具.exe" --timeout 120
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
import json
import os
import subprocess
import sys
import time
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_EXE = _ROOT / "dist" / "监测数据自动添加工具.exe"   # 正式交付物（A2 外壳）
REPORT = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "MonitorReportShell" / "selftest_report.json"

PASS = 0
FAIL = 0
DETAIL = []


def check(desc, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("  PASS ", desc)
    else:
        FAIL += 1
        print("  FAIL ", desc, "  ->", detail)
        DETAIL.append("%s -> %s" % (desc, detail))


def _mei_dirs():
    import glob
    return set(glob.glob(os.path.join(os.environ.get("TEMP", "."), "_MEI*")))


def _kill_by_image(name: str) -> int:
    """按映像名终止（onefile 有父子两个同名进程，按名一次收全）。"""
    r = subprocess.run(["taskkill", "/F", "/IM", name],
                       capture_output=True, text=True, errors="replace")
    return r.returncode


def _archive_names(exe: Path):
    """列出 exe 内 CArchive 的条目名；失败返回 None（不抛，交给断言判红）。"""
    try:
        from PyInstaller.archive.readers import CArchiveReader
        return sorted(CArchiveReader(str(exe)).toc.keys())
    except Exception:  # noqa: BLE001
        return None


def _check_build_integrity(exe: Path) -> None:
    """构建完整性：这份 exe 到底有没有把「WebView 那条链路」打进去。

    为什么非查不可（2026-09-17 差点出货）：如果构建用的是**没装 pywebview / pythonnet
    的解释器**（例如系统的 `py -3` 而不是 `web/backend/.venv`），PyInstaller 只会给一条
    "missing module" 警告，然后**照常产出 exe** —— 体积少约 7MB、跑起来没有 WebView2 窗口，
    而 `verify_exe_pyz.py` 照样全绿（它只查 monitor_tool 与业务符号）。
    本函数把"体积靠人眼发现"变成机器判据。
    """
    names = _archive_names(exe)
    if names is None:
        check("可读取 exe 归档清单", False, "CArchiveReader 读取失败")
        return
    check("可读取 exe 归档清单（%d 项）" % len(names), True)
    low = [n.lower() for n in names]
    check("内含 WebView2 加载器（WebView2Loader.dll）",
          any("webview2loader" in n for n in low),
          "未找到 → 构建解释器很可能没装 pywebview/pythonnet"
          "（须用 web/backend/.venv/Scripts/python 构建）")
    check("内含 .NET 运行时桥（Python.Runtime.dll / clr.pyd）",
          any(("python.runtime" in n or n.endswith("clr.pyd")) for n in low),
          "未找到 → pythonnet 未打包")
    check("内含前端产物（app/static/*.html）",
          any("static" in n and n.endswith(".html") for n in low),
          "未找到 → 前端未构建或未收集")


def _check_simulated_startup(exe: Path, port: int) -> None:
    """行为断言：以「沙箱模拟」模式启动时**不得崩**。

    为什么必须专门测这一档（2026-09-17 实测踩到）：该模式会打印一句带 `⚠` 的提示，
    而中文 Windows 的控制台代码页是 GBK、**编码不了 `⚠`** → `print` 抛
    `UnicodeEncodeError` → **整个进程启动即崩**（不是少一行提示，是起不来）。

    此前没被发现，是因为本闸门的自检把 stdout 重定向到 **UTF-8 文件**，
    恰好把唯一的触发条件遮住了。所以这里刻意用 **PIPE**：子进程的 stdout 编码
    取自本机 locale（GBK），复现真实控制台场景，再断言服务真的起来了。
    """
    import urllib.request

    proc = subprocess.Popen(
        [str(exe), "--wps", "simulated", "--no-browser", "--allow-multi",
         "--port", str(port)],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        cwd=str(exe.parent), text=True, errors="replace",
    )
    ok, saw = False, ""
    deadline = time.time() + 45
    while time.time() < deadline:
        try:
            # 只打本机 127.0.0.1；豁免已登记在 .mimosa/security-policy.json 的 network.egressExemptions
            with urllib.request.urlopen(  # nosec B310
                    "http://127.0.0.1:%d/api/health" % port, timeout=2) as r:
                ok = r.status == 200
            if ok:
                break
        except Exception:  # noqa: BLE001
            pass
        if proc.poll() is not None:
            break
        time.sleep(0.5)

    if not ok:
        try:
            saw = (proc.stdout.read() or "")[-400:] if proc.stdout else ""
        except Exception:  # noqa: BLE001
            saw = ""
    check("沙箱模拟模式启动不崩（GBK 控制台/PIPE 下服务可达）", ok,
          "rc=%s；输出尾部=%r —— 若是 UnicodeEncodeError，检查入口的 _install_stdio_guard"
          % (proc.poll(), saw))

    if proc.poll() is None:
        _kill_by_image(exe.name)
        time.sleep(2)
    try:
        if proc.stdout:
            proc.stdout.close()
    except Exception:  # noqa: BLE001
        pass


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--exe", default=str(DEFAULT_EXE))
    ap.add_argument("--timeout", type=float, default=120.0)
    ap.add_argument("--port", type=int, default=8815)
    args = ap.parse_args(argv)

    exe = Path(args.exe)
    print("===== A2 桌面外壳 exe 验收 =====")
    print("  exe : %s" % exe)
    if not exe.is_file():
        print("  !! exe 不存在，请先构建：")
        print("     web/backend/.venv/Scripts/python -m PyInstaller --noconfirm"
              " \"packaging/监测报表平台_WebView.spec\"")
        return 2

    # 先查构建完整性（不依赖运行），再看真的渲染得出来
    _check_build_integrity(exe)

    before_mei = _mei_dirs()
    if REPORT.exists():
        try:
            REPORT.unlink()
        except OSError:
            pass

    log = _ROOT / "logs" / "_verify_webview_exe.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("w", encoding="utf-8") as fh:
        proc = subprocess.Popen([str(exe), "--selftest", "--port", str(args.port)],
                                stdout=fh, stderr=subprocess.STDOUT, cwd=str(exe.parent))
        check("exe 已启动（pid=%d）" % proc.pid, True)

        deadline = time.time() + args.timeout
        data = None
        while time.time() < deadline:
            if REPORT.exists():
                try:
                    data = json.loads(REPORT.read_text(encoding="utf-8"))
                    break
                except (OSError, ValueError):
                    pass
            if proc.poll() is not None and not REPORT.exists():
                break
            time.sleep(0.5)

    if data is None:
        check("exe 自检报告已生成", False, "超时或异常退出，见 %s" % log)
    else:
        check("exe 自检报告已生成", True, str(REPORT))
        check("自检判定 ok=true", data.get("ok") is True, repr(data))
        check("#root 挂载点存在", bool(data.get("root")) is True, repr(data.get("root")))
        # 【2026-09-17 修正】原判据是 `nodes > 200`，那个 200 是照着"数据目录里塞着测试
        # 数据时的首页"调出来的；实测把交付数据目录清成**真实首启空库**后首页只有 180 个
        # 节点 —— 该阈值对**每一个真实新用户首启都会判红**（此前长绿只是因为测试机有数据）。
        # 改用**与数据量无关**的结构判据：导航项数 + 可见文本长度 + `.card` 数，
        # 节点数只留一个宽松兜底（白屏通常 < 30）。
        nav = data.get("navItems") or 0
        check("侧栏导航项 ≥ 4（与库状态无关的稳定结构）",
              isinstance(nav, int) and nav >= 4, "navItems=%r" % nav)
        tlen = data.get("textLen") or 0
        check("可见文本长度 ≥ 200（防挂载了但没内容）",
              isinstance(tlen, int) and tlen >= 200, "textLen=%r" % tlen)
        cards = data.get("cards") or 0
        check(".card 卡片数 ≥ 5（样式真的生效）", isinstance(cards, int) and cards >= 5,
              "cards=%r" % cards)
        nodes = data.get("nodes") or 0
        check("DOM 节点数 ≥ 80（宽松兜底，排除白屏）",
              isinstance(nodes, int) and nodes >= 80, "nodes=%r" % nodes)
        title = str(data.get("title") or "")
        check("页面标题为预期站点", "监测" in title, "title=%r" % title)
        check("engine 字段已回填（打包后仍能判定引擎）",
              data.get("engine") in ("com", "simulated"), "engine=%r" % data.get("engine"))

    # 收尾：进程应已自然退出（自检会关窗 → pywebview 退出 → bootloader 回收 _MEI）
    time.sleep(2)
    if proc.poll() is None:
        print("  (进程未自行退出，按映像名终止)")
        _kill_by_image(exe.name)
        time.sleep(3)
        check("exe 进程已退出", False, "需强制终止")
    else:
        check("exe 进程已自然退出（未强杀）", True, "rc=%s" % proc.returncode)

    leaked = _mei_dirs() - before_mei
    check("无本轮新增 _MEI* 泄漏", not leaked, "新增 %r" % sorted(leaked)[:3])

    # 另一档渲染/引擎组合：沙箱模拟（既是渲染验收，也是"入口 stdio 防护"的行为闸门）
    _check_simulated_startup(exe, args.port + 1)

    print("\n----- 结果：%d PASS / %d FAIL -----" % (PASS, FAIL))
    for d in DETAIL[:6]:
        print("   × %s" % d)
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
