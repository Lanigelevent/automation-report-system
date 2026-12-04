# -*- coding: utf-8 -*-
"""M1-a 真机注入验证（§375 · 独占 WPS）：超时清场能秒级 kill WPS 进程树。

安全前置（不满足就拒绝执行，绝不误杀用户文档）
------------------------------------------
1. ``_verify_wps_idle`` 口径确认 WPS 表格空闲；
2. 全机白名单内 WPS 家族进程**数必须为 0**（云服务 wpscloudsvr 不在白名单，允许在）；
   ⇒ 执行期间只有本脚本 DispatchEx 出的隔离实例在白名单内，kill 只杀它。
3. flag 只在脚本内临时设 ``WPS_JOB_KILL_ENABLED=1``，``finally`` 无条件还原；
4. 只用 DispatchEx 隔离实例，不碰用户已开文档；结束后复核 WPS 空闲。

流程
----
① 前置检查；② DispatchEx 起隔离 WPS，记录新增的白名单 PID；
③ 开 flag；④ 直接调 ``job_tree.kill_wps_tree``（走真实 win32 路径）验证秒级 kill；
⑤ 断言新增 PID 全部消失、`guard_call` 语义（另由单测覆盖，此处只验真 kill）；
⑥ 关 flag + 复核空闲。

退出码：0 = 通过；1 = 失败；2 = 前置不满足（未执行，不是通过）。
"""
from __future__ import annotations

import argparse
import csv
import io
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))


def _wps_family() -> dict[int, str]:
    """全机 WPS 家族进程 {pid: image}（与 job_tree 白名单同源）。"""
    from monitor_tool.wps.job_tree import WPS_IMAGE_NAMES
    out = subprocess.run(["tasklist", "/NH", "/FO", "CSV"], capture_output=True,
                         encoding="gbk", errors="replace").stdout
    res: dict[int, str] = {}
    for row in csv.reader(io.StringIO(out)):
        if not row or len(row) < 2:
            continue
        if row[0].strip().lower() in WPS_IMAGE_NAMES:
            try:
                res[int(row[1].strip())] = row[0].strip().lower()
            except ValueError:
                continue
    return res


def _idle() -> bool:
    r = subprocess.run([sys.executable, "-X", "utf8", "tools/_verify_wps_idle.py"],
                       cwd=str(ROOT), capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    return "WPS_IDLE=EXECUTED" in (r.stdout or "")


def run() -> tuple[int, list[str]]:
    bad: list[str] = []
    # ① 前置
    if not _idle():
        return 2, ["WPS 非空闲（_verify_wps_idle 未判 EXECUTED）⇒ 拒绝执行"]
    before = _wps_family()
    if before:
        return 2, ["全机已有 WPS 家族进程 %s ⇒ 可能是用户文档，拒绝 kill（防误杀）" % before]

    app = None
    old_flag = os.environ.get("WPS_JOB_KILL_ENABLED")
    try:
        # ② DispatchEx 隔离实例（不碰用户文档）
        import win32com.client
        app = win32com.client.DispatchEx("Ket.Application")
        try:
            app.Visible = False
        except Exception:  # noqa: BLE001
            pass
        time.sleep(1.5)
        after = _wps_family()
        new_pids = sorted(set(after) - set(before))
        if not new_pids:
            return 1, ["DispatchEx 后没有新增 WPS 家族进程 ⇒ 无法验证 kill"]

        # ③ 开 flag + ④ 真实 kill
        from monitor_tool.wps.job_tree import kill_wps_tree

        os.environ["WPS_JOB_KILL_ENABLED"] = "1"
        t0 = time.time()
        did, why = kill_wps_tree()
        elapsed = time.time() - t0

        # ⑤ 断言
        if not did:
            bad.append("kill_wps_tree 未执行：%s" % why)
        remain = sorted(set(new_pids) & set(_wps_family()))
        if remain:
            bad.append("kill 后仍有残留 WPS 进程：%s（新增 %s）" % (remain, new_pids))
        if elapsed > 5:
            bad.append("kill 用时 %.2fs > 5s（不是秒级恢复）" % elapsed)
        print("  新增 PID=%s；kill did=%s 用时=%.2fs；残留=%s"
              % (new_pids, did, elapsed, remain))
        return (1 if bad else 0), bad
    except Exception as exc:  # noqa: BLE001
        return 1, ["真机验证抛异常：%r" % exc]
    finally:
        # ⑥ 关 flag + 尽量 Quit + 复核
        if old_flag is None:
            os.environ.pop("WPS_JOB_KILL_ENABLED", None)
        else:
            os.environ["WPS_JOB_KILL_ENABLED"] = old_flag
        if app is not None:
            try:
                app.Quit()
            except Exception:  # noqa: BLE001
                pass
        time.sleep(1.0)
        print("  收尾后 WPS 家族进程：%s" % _wps_family())


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="M1-a 真机注入验证（独占 WPS）")
    ap.parse_args(argv)
    rc, problems = run()
    for p in problems:
        print("  FAIL " + p)
    print("----- 结果：%s（rc=%d）-----" %
          ({0: "PASS", 1: "FAIL", 2: "SKIP 前置未满足"}[rc], rc))
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
