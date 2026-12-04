# -*- coding: utf-8 -*-
"""UAT 场景 C（已退役，并入 UAT-A）——2026-10-03 WebView 形态重定基线时处置。

历史与处置理由
--------------
本场景原为 Tk 时代 exe 的「真实点击 ▶ 运行」端到端（UAT-2 教训：exe 的 GUI 线程
路径必须有真正点击过的验证）。2026-09-17 交付形态切换 WebView 后，其两项前提失效：
  · 「▶ 运行」按钮是 WebView2 内的 HTML 元素，Win32 定位不复存在（实测 cands=[]）；
  · config/settings.json 预置路径不再被壳读取。
原断言的**覆盖承接**（均已真机验证，无需重复建设）：
  · 运行链路（按钮触发的同一 API 路径 POST /api/tasks → engine → run_core → WPS）
    → ``tools/_verify_shell_wps_e2e.py``（2026-10-03 实测单趟 16/16 + 逐轮 18/18）；
  · exe 窗口出现 / 服务就绪 / 渲染完整 → ``tools/_verify_webview_exe.py``（A2，17 项）；
  · 首启存活 / 优雅退出 → ``tools/_uat_exe_first_launch.py``（UAT-A，已重定基线）。

运行本脚本 = 打印处置说明并返回 0（孤儿闸门登记仍在，_TOOLS_DECLARED 不留死链接）。
"""
# 控制台编码兜底（2026-07-20 多角色审查）：中文 Windows 控制台默认 cp936，
# 打印 ✓/✗/⇒ 这类字符会 UnicodeEncodeError ⇒ 守卫“崩”与“判红”不可分。
# 只把“无法编码”降级为替换符（**不改编码本身**，中文仍可读）。
try:
    import sys as _sys_c
    for _st_c in (_sys_c.stdout, _sys_c.stderr):
        getattr(_st_c, "reconfigure", lambda **_k: None)(errors="replace")
except Exception:  # noqa: BLE001 — 启动期兜底，失败不影响脚本本身
    pass

import sys

PASS, FAIL = 1, 0  # 处置本身视为已完成的检查


def main() -> int:
    print("== 场景 C：已退役（并入 UAT-A + 外壳链路真机闸门） ==")
    print("  原「真实点击 ▶ 运行」的 Win32 前提在 WebView 形态下失效（详见本文件 docstring）。")
    print("  覆盖承接：运行链路 = tools/_verify_shell_wps_e2e.py；")
    print("            exe 窗口/服务 = tools/_verify_webview_exe.py（A2）；")
    print("            首启/优雅退出 = tools/_uat_exe_first_launch.py（UAT-A）。")
    print("----- 结果：%d PASS / %d FAIL（退役处置） -----" % (PASS, FAIL))
    return 0


if __name__ == "__main__":
    sys.exit(main())
