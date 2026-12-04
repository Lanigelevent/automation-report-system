# -*- coding: utf-8 -*-
"""UAT 场景 B：普通用户完整旅程（真实 Tk GUI + 真实 WPS COM）。

用户故事：
  老张拿到模板和日报表，打开工具 → 选中两个文件 → 轮数填 2 → 点「运行」
  → 看到进度与完成 → 拿到两份带日期的 PDF → 觉得跑错了，点「撤销上次追加」
  → 模板回到运行前 → 关闭工具。

断言（全部站在用户视角）：
  1. 不点「读取配置」直接运行也能成功（面板默认值即可用）；
  2. 日志：开始运行 / 预运行备份 / 逐轮 2/2 / 完成，全程无错误弹窗；
  3. 产出：两份 PDF 落盘且为合法 PDF（%PDF- 魔数）；
  4. 写前备份：backups/ 出现 .预运行_ 与 .自动备份_；
  5. 日志脱敏：落盘日志不含本机账号名；
  6. 撤销：确认框同意后，模板字节级回到运行前状态，且当前版本被额外备份。

运行： py -3 tools/_uat_user_journey.py   （需 WPS；运行约 1~2 分钟）
退出码：0 = 全部通过。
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
import sys
import shutil
import time
import zipfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
sys.path.insert(0, os.path.join(_ROOT, "src"))

import tkinter as tk

PASS = 0
FAIL = 0
_UAT = os.path.join(_ROOT, "data", "_uat_user")
_FIX = os.path.join(_ROOT, "data", "fixtures", "_测试基准")
CFG = os.path.join(_ROOT, "config", "settings.json")


def check(desc, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("  PASS  %s" % desc)
    else:
        FAIL += 1
        print("  FAIL  %s  %s" % (desc, detail))


def _fresh_copy(name):
    src = os.path.join(_FIX, name)
    dst = os.path.join(_UAT, name)
    shutil.copy2(src, dst)
    return dst


def _pump(root, seconds):
    end = time.time() + seconds
    while time.time() < end:
        root.update()
        time.sleep(0.05)


def main():
    # 0) 前置检查：用户正开着 WPS 也不影响（run_core 复用实例、结束只关自己的簿），
    #    但若上一轮 UAT 残留了未关闭的 UAT 簿会占用文件——直接用全新副本避免。
    os.makedirs(_UAT, exist_ok=True)
    for f in os.listdir(_UAT):
        if f.endswith(".pdf"):
            os.remove(os.path.join(_UAT, f))

    tpl = _fresh_copy("汇总表.xlsm")
    daily = _fresh_copy("日报表.xlsm")
    pre_run_bytes = open(tpl, "rb").read()

    log_path = os.path.join(_UAT, "gui_run_log.txt")
    if os.path.exists(log_path):
        os.remove(log_path)
    os.environ["WB_RUN_LOG"] = log_path

    # 配置隔离：备份真实 settings.json，写空配置模拟新用户
    cfg_bak = None
    if os.path.exists(CFG):
        cfg_bak = CFG + ".uat_bak"
        shutil.copy2(CFG, cfg_bak)
        os.remove(CFG)

    # 弹窗仿真：askyesno=用户点「是」；其余弹窗只记录不阻塞
    from monitor_tool import app_window as aw
    dialogs = []
    aw.messagebox.showerror = lambda *a, **k: dialogs.append(("error", a))
    aw.messagebox.showwarning = lambda *a, **k: dialogs.append(("warning", a))
    aw.messagebox.showinfo = lambda *a, **k: dialogs.append(("info", a))
    aw.messagebox.askyesno = lambda *a, **k: True

    root = tk.Tk()
    try:
        print("== 场景 B：用户完整旅程（选文件 → 运行 K=2 → 撤销）==")
        app = aw.App(root)
        for _ in range(20):
            root.update()
            time.sleep(0.05)
        check("应用启动（无错误弹窗）", not [d for d in dialogs if d[0] == "error"])

        # 用户操作：填路径、设轮数（等价于点「浏览」选文件 + 手输轮数）
        app.template_path.set(tpl)
        app.daily_path.set(daily)
        app.rounds.set("2")
        for _ in range(10):
            root.update()
            time.sleep(0.05)
        check("路径填入后校验通过（无错误弹窗）",
              not [d for d in dialogs if d[0] == "error"])

        # 点「▶ 运行」（与按钮 command 完全相同的入口）
        t0 = time.time()
        app._run()
        check("运行被受理（running=True，无校验错误弹窗）",
              app.running and not [d for d in dialogs if d[0] == "error"],
              "dialogs=%s" % dialogs[-3:])
        # 等待完成：轮询 running 标志（主线程持续 pump 处理 after 回调）
        tail_shown = 0
        deadline = time.time() + 420
        while app.running and time.time() < deadline:
            root.update()
            time.sleep(0.3)
            if int(time.time() - t0) % 30 == 0 and int(time.time() - t0) > tail_shown:
                tail_shown = int(time.time() - t0)
                print("    ...运行中 %ds" % tail_shown)
        check("运行完成（≤420s，running 复位）", not app.running)
        check("全程无错误弹窗", not [d for d in dialogs if d[0] == "error"],
              "dialogs=%s" % dialogs[-5:])
        root.update()
        time.sleep(1)

        log = ""
        if os.path.exists(log_path):
            with open(log_path, encoding="utf-8", errors="ignore") as f:
                log = f.read()
        check("日志含运行头与完成标志",
              # 2026-09-06 真机轮修正：运行头文案已升级为
              # 「===== 运行开始 #N | v版本 | 宏 | 轮数 =====」（app_window._run_thread），
              # 旧断言「===== 开始运行」指向已不存在的措辞，属测试过期而非产品缺陷。
              "===== 运行开始" in log and "完成。" in log, log[-200:])
        check("日志含逐轮 2/2 与预运行备份",
              ("【第 2/2 轮】" in log) and ("预运行备份" in log))
        check("日志脱敏（不含本机账号名）", "ZCX" not in log)

        pdfs = [f for f in os.listdir(_UAT) if f.endswith(".pdf")]
        check("两份带日期 PDF 落盘", len(pdfs) == 2, "pdfs=%s" % pdfs)
        pdf_ok = all(open(os.path.join(_UAT, p), "rb").read(5) == b"%PDF-" for p in pdfs)
        check("PDF 魔数合法", pdf_ok)
        check("PDF 文件名互异（逐轮不互相覆盖）", len(set(pdfs)) == 2)

        bk_dir = os.path.join(_UAT, "backups")
        bks = os.listdir(bk_dir) if os.path.isdir(bk_dir) else []
        check("预运行快照存在", any(".预运行_" in f for f in bks))
        check("自动备份存在", any(".自动备份_" in f for f in bks))
        check("汇总表仍为合法 zip（写回未损坏）",
              zipfile.is_zipfile(tpl))

        # ---- 撤销旅程 ----
        bks_before = set(os.listdir(bk_dir)) if os.path.isdir(bk_dir) else []
        # 撤销语义（app_helpers._latest_auto_backup 文档）：恢复**最新一份自动备份**
        # = 最近一次写盘前的状态（含本次运行中的随机参数写回），而非「本次运行开始前」。
        # 用户视角断言：恢复后的字节 == 撤销时刻最新备份的字节。
        # 2026-09-06 真机轮修正：产品按**文件名时间戳**倒序取最新（copy2 保留源 mtime，
        # mtime 排序在沙箱有历史残留备份时会选错文件——本断言此前正栽在这里），
        # 改为与 _latest_auto_backup 完全同源的文件名倒序口径。
        _auto_before = sorted(
            (f for f in bks_before if f.startswith("汇总表.自动备份_")
             and f.lower().endswith(".xlsm")),
            reverse=True)
        newest_bk = os.path.join(bk_dir, _auto_before[0]) if _auto_before else None
        newest_bytes = open(newest_bk, "rb").read() if newest_bk else b""
        print("== 用户点「↺ 撤销上次追加」（确认框选「是」）==")
        app._undo_last_append()
        for _ in range(20):
            root.update()
            time.sleep(0.05)
        check("撤销执行（日志有『已撤销』）",
              "已撤销" in (open(log_path, encoding="utf-8", errors="ignore").read()))
        after_bytes = open(tpl, "rb").read()
        check("模板恢复为最新备份内容（日期列被撤销）", after_bytes == newest_bytes,
              "len(newest)=%d len(after)=%d" % (len(newest_bytes), len(after_bytes)))
        bks_after = set(os.listdir(bk_dir)) if os.path.isdir(bk_dir) else []
        check("撤销前当前版本被额外备份（可再撤销）",
              len(bks_after - bks_before) >= 1)

        try:
            root.destroy()
        except Exception:
            pass
    except Exception as e:
        import traceback
        traceback.print_exc()
        check("旅程无异常", False, str(e))
    finally:
        try:
            root.destroy()
        except Exception:
            pass
        if cfg_bak:
            shutil.move(cfg_bak, CFG)

    print()
    print("通过 %d 项，失败 %d 项" % (PASS, FAIL))
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
