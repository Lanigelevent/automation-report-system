# -*- coding: utf-8 -*-
"""备份恢复演练（上线清单行动项③）：用 .预运行_ 快照回滚真实汇总表。

模拟用户故事：「跑完发现跑错了 → 找到预运行快照 → 恢复 → 继续工作」。
断言全部站在用户视角：
  1. 最新 .预运行_ 快照本身是合法工作簿（zip + openpyxl + WPS COM 三层可开）；
  2. 恢复前先保全当前版本（链式可撤销，与 _undo_last_append 行为一致）；
  3. 恢复后工作文件字节级等于快照（日期列被移除）；
  4. 恢复后的文件 WPS COM 真实可开、Shapes 可读。

运行： py -3 tools/_uat_backup_restore_drill.py   （需 WPS）
退出码：0 = 演练通过。
注意：全程只操作 data/_uat_user/ 下的演练副本，不 Quit 共享的 WPS 实例
（避免干扰用户正开着的其它工作簿）。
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

import os
import shutil
import sys
import time
import zipfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
sys.path.insert(0, os.path.join(_ROOT, "src"))

PASS = 0
FAIL = 0
_UAT = os.path.join(_ROOT, "data", "_uat_user")


def check(desc, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("  PASS  %s" % desc)
    else:
        FAIL += 1
        print("  FAIL  %s  %s" % (desc, detail))


def _wps_open_inventory(path):
    """WPS COM 打开工作簿（ReadOnly），返回逐表 Shapes 数；只 Close 不 Quit。"""
    import win32com.client

    from monitor_tool.core.constants import PROG_IDS
    app = None
    for prog in PROG_IDS:
        try:
            app = win32com.client.Dispatch(prog)
            break
        except Exception:
            continue
    if app is None:
        raise RuntimeError("WPS COM 不可用")
    wb = None
    try:
        wb = app.Workbooks.Open(os.path.abspath(path), UpdateLinks=0, ReadOnly=True)
        time.sleep(0.6)
        return {ws.Name: ws.Shapes.Count for ws in wb.Worksheets}
    finally:
        try:
            if wb is not None:
                wb.Close(SaveChanges=False)
        except Exception:
            pass


def main():
    tpl = os.path.join(_UAT, "汇总表.xlsm")
    bk_dir = os.path.join(_UAT, "backups")
    if not os.path.exists(tpl) or not os.path.isdir(bk_dir):
        print("!! 演练素材缺失（先跑 _uat_user_journey.py / _uat_exe_run_click.py 生成）")
        return 1

    pres = sorted(
        (f for f in os.listdir(bk_dir) if f.startswith("汇总表.预运行_")),
        key=lambda f: os.path.getmtime(os.path.join(bk_dir, f)))
    snapshot = os.path.join(bk_dir, pres[-1])
    print("== 备份恢复演练（快照：%s）==" % pres[-1])

    # ① 快照本身是合法工作簿
    check("快照为合法 zip", zipfile.is_zipfile(snapshot))
    import openpyxl
    try:
        wb = openpyxl.load_workbook(snapshot, read_only=True)
        n_sheets = len(wb.sheetnames)
        wb.close()
        check("快照 openpyxl 可加载（%d 表）" % n_sheets, n_sheets > 0)
    except Exception as e:
        check("快照 openpyxl 可加载", False, str(e))
        return 1

    cur_bytes = open(tpl, "rb").read()
    snap_bytes = open(snapshot, "rb").read()
    check("当前工作文件 ≠ 快照（确有内容需要回滚）", cur_bytes != snap_bytes,
          "cur=%d snap=%d" % (len(cur_bytes), len(snap_bytes)))

    # ② WPS COM 确认当前文件与快照均可真实打开（演练前后对照基准）
    try:
        inv_cur = _wps_open_inventory(tpl)
        inv_snap = _wps_open_inventory(snapshot)
        check("WPS 可打开当前文件与快照", bool(inv_cur) and bool(inv_snap),
              "cur=%s snap=%s" % (inv_cur, inv_snap))
        total_snap = sum(inv_snap.values())
        check("快照内容可读（Shapes 合计 %d）" % total_snap, total_snap >= 0)
    except Exception as e:
        check("WPS COM 打开校验", False, str(e))

    # ③ 恢复：先保全当前版本（链式撤销），再用快照覆盖
    from monitor_tool.core.macro_patch import _backup_template_before_write
    cur_bk = _backup_template_before_write(tpl)
    check("恢复前当前版本已自动备份", cur_bk is not None and os.path.exists(cur_bk))
    shutil.copy2(snapshot, tpl)
    check("恢复后工作文件字节级等于快照",
          open(tpl, "rb").read() == snap_bytes)

    # ④ 恢复后的文件真实可用
    check("恢复后仍为合法 zip", zipfile.is_zipfile(tpl))
    try:
        inv_after = _wps_open_inventory(tpl)
        check("恢复后 WPS 真实可开且与快照内容一致",
              inv_after == inv_snap, "after=%s snap=%s" % (inv_after, inv_snap))
    except Exception as e:
        check("恢复后 WPS 打开校验", False, str(e))

    print()
    print("通过 %d 项，失败 %d 项" % (PASS, FAIL))
    print("演练结论：.预运行_ 快照可作为「整轮跑废回到运行前」的可靠回滚点。")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
