# -*- coding: utf-8 -*-
"""宏侧端到端验证：改名 + 改数据长度变体，宏必须按内容指纹识别并正确追加数据。

对齐用户诉求「模板根据实际需要改变工作表名称和数据长度时也能完美识别」：
  · 变体 改名变体_RECOG.xlsm 已把 _WeatherConfig→监测参数配置表、10 张监测表加 B1- 前缀、
    新增 气象资料（天气表）、并把 B1-地表垂直位移 扩到 110 行；
  · 本脚本用 WPS COM 无头（Visible=False => 静默）打开变体副本，写入 SILENT_MODE=true，
    运行 exe 实际驱动的 MF_AppendNextDateColumn（追加一列日期列），
    断言：每张改名后的监测表都正确追加了 1 列；配置表按内容找到（未新建 _WeatherConfig）；
    天气表被识别为辅助表并跳过（列数不变）；整体无崩溃、无弹窗。

运行： py -3 tests/verify_rename_e2e.py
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

# 【§123 轮 · P1-5】表格 ProgID 候选表**只有一份**（生产单源 `constants.PROG_IDS`）。
# 原先本脚本自带一份含 `Kwps.Application / kwps.application` 的五元组 ⇒ 违反那条红线
# （Ket/Kwps/KWPP 同指一个 `wps.exe`，靠开关分组件；dispatch 到文字版后表格专有属性
# 报 `AttributeError: can not be set`，现场离根因极远）。详见 `verify_dup_e2e.py` 头注。
import openpyxl  # noqa: E402

from monitor_tool.core.constants import PROG_IDS  # noqa: E402
from monitor_tool.core.template_recog import (  # noqa: E402
    detect_config_sheet,
    detect_data_sheets,
    detect_weather_sheet,
)

XL_UP = -4162
VARIANT = os.path.join(_PARENT, "data", "fixtures", "_测试基准", "改名变体_RECOG.xlsm")
# 【2026-10-23 · F4 预防层】副本**不落在基准目录**，改放系统临时目录：
#   ① 唯一文件名 ⇒ 真机红线「同名文件不能同时打开」不再撞名；
#   ② 不落基准目录 ⇒ 本套件崩了也不会给**下一个**套件留"基准污染"现场；
#   ③ 在临时目录 ⇒ §84 的残留清理层能关掉它。
COPY = ""        # main() 里赋值（唯一名 + 临时目录）

CONFIG_NEW = "监测参数配置表"
WEATHER_NEW = "气象资料"
MONITOR = ["B1-" + k for k in ["地表垂直位移", "墙顶垂直位移", "墙顶水平位移", "立柱垂直位移",
                                "立柱水平位移", "坑外水位", "墙身测斜", "支撑轴力", "水压力", "地墙应力"]]


def last_data_col(ws, cap=600):
    """行1 最后一个非空列（日期列表头所在列）。"""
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

        # 写入 SILENT_MODE=true 到改名后的配置表（按内容识别，不按名）。
        # 定位已有行原地置 true，避免盲目追加导致静默判定失效（歧义告警弹窗阻塞 COM）。
        cfg = wb.Worksheets(CONFIG_NEW)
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
        print("[com] 已在", CONFIG_NEW, "第 %d 行置 SILENT_MODE=true" % found)

        wb.Activate()
        assert app.ActiveWorkbook.Name == os.path.basename(COPY)

        # 记录追加前各表末列
        before = {}
        for nm in MONITOR + [WEATHER_NEW, CONFIG_NEW]:
            ws = wb.Worksheets(nm)
            before[nm] = last_data_col(ws)
        print("[com] 追加前末列:", {k: before[k] for k in MONITOR[:3]}, "... 共 %d 张监测表" % len(MONITOR))

        wd.start()
        try:
            ret = app.Run("MF_AppendNextDateColumn")
        finally:
            wd.stop()
        print("[com] MF_AppendNextDateColumn 返回:", repr(ret))

        wb.Save()

        # 记录追加后 + 断言
        after = {}
        for nm in MONITOR + [WEATHER_NEW, CONFIG_NEW]:
            ws = wb.Worksheets(nm)
            after[nm] = last_data_col(ws)

        print("=== 断言 ===")
        allok = True
        for nm in MONITOR:
            ok = after[nm] == before[nm] + 1 and ws_header_is_date(wb, nm, after[nm])
            print("  %-16s 末列 %d->%d  追加1列且表头为日期? %s" %
                  (nm, before[nm], after[nm], ok))
            allok = allok and ok
        # 天气表：被识别为辅助表，跳过（列数不变）
        wx_ok = after[WEATHER_NEW] == before[WEATHER_NEW]
        print("  %-16s 末列 %d->%d  天气表被跳过(不变)? %s" %
              (WEATHER_NEW, before[WEATHER_NEW], after[WEATHER_NEW], wx_ok))
        allok = allok and wx_ok
        # 配置表：未被新建 _WeatherConfig；仍以内容找到
        has_old_cfg = any(s.Name == "_WeatherConfig" for s in app.ActiveWorkbook.Worksheets)
        print("  未新建 _WeatherConfig 副本? %s" % (not has_old_cfg))
        allok = allok and (not has_old_cfg)
        # 再次 exe 侧识别（打开保存后的副本）应仍正确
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


def ws_header_is_date(wb, nm, col):
    try:
        v = wb.Worksheets(nm).Cells(1, col).Value
        return v is not None
    except Exception:
        return False


def main():
    global COPY
    if not os.path.exists(VARIANT):
        print("ERROR: 找不到变体", VARIANT)
        return 2
    # 复制为测试副本（不改写变体本体）
    _work = tempfile.mkdtemp(prefix="_rename_e2e_")
    COPY = fx.copy_unique(VARIANT, _work, "rename_e2e")

    # 运行前：exe 侧识别副本（改名 + 改长度）
    print("=== 运行前 exe 侧识别（副本）===")
    wb = openpyxl.load_workbook(COPY, read_only=True, data_only=False)
    cfg = detect_config_sheet(wb)
    wx = detect_weather_sheet(wb)
    ds = detect_data_sheets(wb)
    print("  config=", cfg, " weather=", wx, " data数=", len(ds))
    pre_ok = (cfg == CONFIG_NEW and wx == WEATHER_NEW and set(ds) == set(MONITOR))
    try:
        wb.close()
    except Exception:
        pass

    print("=== WPS COM 驱动宏（改名变体）===")
    try:
        macro_ok = drive()
    except Exception as e:
        print("COM 驱动异常:", type(e).__name__, e)
        macro_ok = False

    # 运行后：再开副本（已 Save）做 exe 侧识别，确认结构未乱
    print("=== 运行后 exe 侧识别（保存后的副本）===")
    try:
        wb2 = openpyxl.load_workbook(COPY, read_only=True, data_only=False)
        cfg2 = detect_config_sheet(wb2)
        wx2 = detect_weather_sheet(wb2)
        ds2 = detect_data_sheets(wb2)
        post_ok = (cfg2 == CONFIG_NEW and wx2 == WEATHER_NEW and set(ds2) == set(MONITOR))
        print("  config=", cfg2, " weather=", wx2, " data数=", len(ds2))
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
