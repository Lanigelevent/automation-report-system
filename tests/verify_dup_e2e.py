# -*- coding: utf-8 -*-
"""宏侧端到端验证：重复配置表歧义场景，宏必须确定性选优（已知名优先）且不阻塞、不误写。

对齐「进一步加固」：用户若复制配置表得到同名结构副本，识别模块应
  · exe 侧：detect_config_sheet 确定性选 _WeatherConfig（已知名优先），recognition_warnings 告警；
  · 宏侧：MF_FindConfigSheet 确定性选 _WeatherConfig，MF_IsAuxSheet 把副本当辅助表跳过，
          静默模式不弹窗（由 exe 侧告警），运行期无阻塞。

变体 重复配置表_RECOG.xlsm：_WeatherConfig + 副本「配置表副本」(同结构) + 10 张监测表。

运行： py -3 tests/verify_dup_e2e.py
"""
# 控制台编码兜底（2026-10-20）：中文 Windows 控制台默认 cp936，
# 打印 "⇒/✓/✗" 这类字符会 UnicodeEncodeError ⇒ 脚本**崩在打印上**
# （而"崩"与"判红"不可分，真机套件会死在一个毫无信息量的位置）。
# 只把"无法编码"降级为替换符（**不改编码本身**，中文仍可读）。
try:
    import sys as _sys
    for _st in (_sys.stdout, _sys.stderr):
        getattr(_st, "reconfigure", lambda **_k: None)(errors="replace")
except Exception:  # noqa: BLE001 - 启动期兜底，失败不影响脚本本身
    pass

import os
import shutil
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_PARENT = os.path.dirname(_HERE)

# 2026-09-02：源码现驻 src/，补上 src 搜索路径（否则 ImportError: monitor_tool）
_SRC = os.path.join(_PARENT, "src")
for _p in (_PARENT, _SRC, _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import _e2e_fixture as fx  # noqa: E402

# 2026-09-17：绕过本机损坏/不兼容的 gen_py 早绑定缓存（否则 DispatchEx 报
# CLSIDToClassMap 缺失）。幂等；干净机器上 no-op。必须在首次 Dispatch 前执行。
from monitor_tool.core.com_support import ensure_late_binding  # noqa: E402

ensure_late_binding()

# 【§123 轮 · P1-5】表格 ProgID 候选表**只有一份**（生产单源）：原先本脚本自带一份
# 五元组、且把 `Kwps.Application / kwps.application` 写了回去 ⇒ 直接违反
# `constants.PROG_IDS` 里那条红线（Ket/Kwps/KWPP 的 LocalServer32 同指一个 `wps.exe`，
# 靠命令行开关分组件；一旦 dispatch 到**文字版**，后面 `.Workbooks` /
# `AskToUpdateLinks` 等表格专有属性就报 `AttributeError: can not be set`，
# 现场离根因极远）。私藏那份与常量那份已经漂成 5 项 vs 3 项 —— 旧 AST 红线
# 只扫 `src/monitor_tool/**`，扫不到 `tests/`，所以漂了很久没人知道。
import openpyxl  # noqa: E402

from monitor_tool.core.constants import PROG_IDS  # noqa: E402
from monitor_tool.core.template_recog import (  # noqa: E402
    detect_config_sheet,
    detect_data_sheets,
    recognition_warnings,
)

XL_UP = -4162
VARIANT = os.path.join(_PARENT, "data", "fixtures", "_测试基准", "重复配置表_RECOG.xlsm")
# 【2026-10-23 · F4 预防层】副本**不落在基准目录**，改放系统临时目录：
#   ① 唯一文件名 ⇒ 真机红线「同名文件不能同时打开」不再撞名；
#   ② 不落基准目录 ⇒ 本套件崩了也不会给**下一个**套件留"基准污染"现场
#      （基准污染守卫会把残留文件算成下一个套件污染 ⇒ 假红）。
#   ③ 在临时目录 ⇒ §84 的残留清理层（按"位于系统临时目录"判归属）能关掉它。
COPY = ""        # main() 里赋值（唯一名 + 临时目录）
CONFIG = "_WeatherConfig"
DUP = "配置表副本"


def last_data_col(ws, cap=600):
    uc = min(ws.UsedRange.Columns.Count, cap)
    for c in range(uc, 0, -1):
        try:
            if ws.Cells(1, c).Value is not None:
                return c
        except Exception:
            pass
    return 0


def drive():
    import win32com.client

    # 【§124 轮 · 台账 S6-12】看门狗**只**收尾本测试自己的东西 ⇒ 先记下
    # "运行前已经存在的 WPS 进程"，运行期间**新出现**的那些才是本次拉起来的。
    from _wps_quiesce import SafeWatchdog, wps_pids
    before_pids = wps_pids()
    # 候选表引单源（见文件头的 §123 轮说明），**不再**自带一份含 Kwps 的五元组。
    app = None
    for prog in PROG_IDS:
        try:
            app = win32com.client.DispatchEx(prog)
            break
        except Exception as e:
            print("  DispatchEx 失败 %s: %s" % (prog, e))
    if app is None:
        for prog in PROG_IDS:
            try:
                app = win32com.client.Dispatch(prog)
                break
            except Exception as e:
                print("  Dispatch 失败 %s: %s" % (prog, e))
    if app is None:
        raise RuntimeError("无法启动 WPS 自动化实例")

    app.Visible = False
    app.DisplayAlerts = False
    try:
        app.Calculation = -4105
    except Exception:
        pass

    # 【§124 轮 · S6-12】**安全看门狗**替换旧的自抄版
    # ``taskkill /F /IM wps.exe``：旧版按**映像名**杀 ⇒ 连用户自己正开着的
    # 文档一起杀（未保存内容直接丢）；新版只关**本测试的副本**，必要时也只
    # **按 PID** 结束本次自己拉起来的实例，**绝不**按映像名杀。
    wd = SafeWatchdog(
        90,
        owned_paths=[COPY],
        owned_pids=lambda: wps_pids() - before_pids,
        markers=[os.path.basename(COPY)],
        log=print,
    )

    wb = app.Workbooks.Open(COPY)
    try:
        if app.Workbooks.Count != 1:
            names = [w.Name for w in app.Workbooks]
            raise RuntimeError("WPS 实例中存在其它工作簿，已中止: %s" % names)

        # 写 SILENT_MODE=true 到 _WeatherConfig（已知名配置表）。
        # 注意：模板可能已含 SILENT_MODE 行 —— 必须定位已有行原地置 true，
        # 不能盲目追加，否则 MF_RecogIsSilent 读到的首个命中为旧值 -> 误判非静默 -> 弹窗阻塞。
        cfg = wb.Worksheets(CONFIG)
        last = cfg.Cells(cfg.Rows.Count, 1).End(XL_UP).Row
        found = None
        for r in range(1, last + 1):
            v = cfg.Cells(r, 1).Value
            if v is not None and str(v).strip() == "SILENT_MODE":
                found = r
                break
        if found is None:
            found = last + 1
            cfg.Cells(found, 1).Value = "SILENT_MODE"
        cfg.Cells(found, 2).Value = "true"
        print("[com] 已在", CONFIG, "第 %d 行置 SILENT_MODE=true" % found)
        # 回读探针：确认 WPS 实际存储的值（字符串/布尔）
        rv = cfg.Cells(found, 2).Value
        print("[com] 回读 SILENT_MODE 值=%r 类型=%s" % (rv, type(rv).__name__))

        wb.Activate()
        assert app.ActiveWorkbook.Name == os.path.basename(COPY)

        # 监测表 = 排除配置/天气/副本后的数据表
        MONITOR = detect_data_sheets(wb)  # 含 COM 后端适配
        print("[com] 监测表 %d 张: %s" % (len(MONITOR), MONITOR[:3]))

        before = {}
        for nm in MONITOR + [CONFIG, DUP]:
            ws = wb.Worksheets(nm)
            before[nm] = last_data_col(ws)
        print("[com] 追加前末列 OK")

        wd.start()
        try:
            ret = app.Run("MF_AppendNextDateColumn")
        except Exception as e:
            import traceback
            traceback.print_exc()
            print("[com] app.Run 抛错:", type(e).__name__, e)
            wd.stop()
            raise
        wd.stop()
        print("[com] MF_AppendNextDateColumn 返回:", repr(ret))

        wb.Save()

        after = {}
        for nm in MONITOR + [CONFIG, DUP]:
            ws = wb.Worksheets(nm)
            after[nm] = last_data_col(ws)

        print("=== 断言 ===")
        allok = True
        for nm in MONITOR:
            ok = after[nm] == before[nm] + 1
            print("  %-16s 末列 %d->%d  追加1列? %s" % (nm, before[nm], after[nm], ok))
            allok = allok and ok
        # 副本：被识别为辅助表，跳过（列数不变）
        dup_ok = after[DUP] == before[DUP]
        print("  %-16s 末列 %d->%d  副本被跳过(不变)? %s" % (DUP, before[DUP], after[DUP], dup_ok))
        allok = allok and dup_ok
        # 配置表：未新建第二份、仍以内容找到
        cfg_count = sum(1 for s in app.ActiveWorkbook.Worksheets if s.Name == CONFIG)
        print("  _WeatherConfig 数量=%d（应=1，未新建）? %s" % (cfg_count, cfg_count == 1))
        allok = allok and (cfg_count == 1)
        return allok
    finally:
        try:
            wb.Close(SaveChanges=False)
        except Exception:
            pass
        try:
            app.Quit()
        except Exception:
            pass


def main():
    global COPY
    if not os.path.exists(VARIANT):
        print("ERROR: 找不到变体", VARIANT, "（请先运行 build_dup_config_variant.py）")
        return 2
    _work = tempfile.mkdtemp(prefix="_dup_e2e_")
    COPY = fx.copy_unique(VARIANT, _work, "dup_e2e")

    print("=== 运行前 exe 侧识别（副本）===")
    wb = openpyxl.load_workbook(COPY, read_only=True, data_only=False)
    cfg = detect_config_sheet(wb)
    ds = detect_data_sheets(wb)
    warns = recognition_warnings(wb)
    print("  config=", cfg, " | 数据表数=", len(ds), " | 副本在数据表中? ", DUP in ds)
    print("  告警(%d):" % len(warns))
    for w in warns:
        print("    -", w)
    pre_ok = (cfg == CONFIG and DUP not in ds and len(warns) == 1 and DUP in warns[0])
    try:
        wb.close()
    except Exception:
        pass

    print("=== WPS COM 驱动宏（重复配置表）===")
    try:
        macro_ok = drive()
    except Exception as e:
        import traceback
        traceback.print_exc()
        print("COM 驱动异常:", type(e).__name__, e)
        macro_ok = False

    print("=== 运行后 exe 侧识别（保存后的副本）===")
    try:
        wb2 = openpyxl.load_workbook(COPY, read_only=True, data_only=False)
        cfg2 = detect_config_sheet(wb2)
        ds2 = detect_data_sheets(wb2)
        post_ok = (cfg2 == CONFIG and DUP not in ds2)
        print("  config=", cfg2, " | 数据表数=", len(ds2), " | 副本在数据表中? ", DUP in ds2)
        try:
            wb2.close()
        except Exception:
            pass
    except Exception as e:
        print("运行后识别异常:", e)
        post_ok = False

    ok = pre_ok and macro_ok and post_ok
    print("==== 总判定: %s ====" % ("ALL PASS" if ok else "FAIL"))
    # 清理副本（**整个临时目录**一起删；变体本体保留供检视）
    try:
        shutil.rmtree(_work, ignore_errors=True)
    except Exception:
        pass
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
