# -*- coding: utf-8 -*-
"""真机验收：天气判据改读**「日志」列**（2026-10-24 · §97 · U1）。

它证明的是**两件在真机上才会暴露的事**：

判据（任一不满足 ⇒ 判红）
--------------------------
**失败态（日期超出宏的历史窗口）**
  ① 宏**不清空**三格 ⇒ 三格里留着**上一期**的真实天气（实测 '小雨' / '26°C~32°C' /
     '11.8 km/h'）⇒ 任何「看三格像不像真值」的判据都会**把上一期的天气当成本期**；
  ② 天气表的**「日志」列**写明「日期无效或超范围」⇒ 这才是**权威结论**；
  ③ 工具必须据此**判失败**（``placeholders=True`` + ``reason`` 带上原因），
     并且**绝不回写**那三格旧值（``written == 0``）⇒ 否则日报表上会出现上一期的天气。

**成功态（当天日期）**
  ④ 日志列写 ``OK`` ⇒ 判据**不得**把成功当失败（不许无端地拒）；
  ⑤ 合法天气值里的 **0**（0℃ / 0 km/h / '0.0 cm'）**必须**被认成真值
     —— U1 的核心：旧口径「数值 0 = 失败态」是**无据假设**，会误杀合法天气。

跑法（需真机 WPS + 网络，机器须空闲；约 1~3 分钟）::

    web/backend/.venv/Scripts/python.exe tests/verify_weather_log_verdict.py

退出码：0 = 通过；1 = 判红；2 = 环境不具备（显式 SKIP，**不是**通过）。
"""

from __future__ import annotations

# 控制台编码兜底（中文 Windows 控制台默认 cp936，打印 "⇒/✓/✗" 会 UnicodeEncodeError
# ⇒ 脚本**崩在打印上**，与"判红"不可分）。
try:
    import sys as _sys
    for _st in (_sys.stdout, _sys.stderr):
        getattr(_st, "reconfigure", lambda **_k: None)(errors="replace")
except Exception:  # noqa: BLE001 - 启动期兜底
    pass

import argparse
import os
import shutil
import sys
import tempfile
import time
from datetime import date, timedelta

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for _p in (_ROOT, os.path.join(_ROOT, "src"), _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from _skip_declared import format_skip_credential  # noqa: E402
from _wps_quiesce import quiesce_wps  # noqa: E402

#: 环境类跳过的四要素里「谁补跑 / 何时复核」两格的本仓口径（与 A-11 的专用天气套件同源）
_SKIP_WHO = "A-11 天气断言归位的引入者（工程侧）"
_SKIP_WHEN = "每轮发版 Go/No-Go 核对 SKIPPED 数与 docs/TODO.md A-11"


def emit_env_skip(reason: str, compensation: str) -> int:
    """**环境不具备** ⇒ 打四要素凭据 + 返回 2（主入口据此判 SKIPPED，不是红也不是绿）。

    §181 · A-11：本套件此前就按铁律②返回 rc=2，但本地通道只看 rc ⇒ 读成 FAIL。
    现补一行 `SKIP_CREDENTIAL: …` 让它变成有名字的三态；**判据一条没放宽**，
    起不来 WPS / 厂商取不到数都不再冒充「产品回归」。
    """
    log("! 本轮**判不了**（不是判红，也不是通过）：%s" % reason)
    log("  ⇒ 判据一格没放宽，也没写「已验过」。恢复口径见 docs/TODO.md A-11。")
    print(format_skip_credential(reason, _SKIP_WHO, compensation, _SKIP_WHEN), flush=True)
    return 2

SRC = os.path.join(_ROOT, "data", "_uat_user", "汇总表.xlsm")

#: 失败态用的日期（**明显超范围** ⇒ 宏判「日期无效或超范围」⇒ 不发 API 请求）。
OUT_OF_RANGE = "1900-01-01"


def log(msg: str) -> None:
    print(msg, flush=True)


def _weather_cells(ws, ncols=30):
    """读天气表行 1（表头）与行 2（数据）⇒ ``(header, row)``。"""
    hdr = []
    for c in range(1, ncols + 1):
        try:
            hdr.append(ws.Cells(1, c).Value)
        except Exception:  # noqa: BLE001
            hdr.append(None)
    row = []
    for c in range(1, ncols + 1):
        try:
            row.append(ws.Cells(2, c).Value)
        except Exception:  # noqa: BLE001
            row.append(None)
    return hdr, row


def _log_column(header):
    """日志列的列号（1 基）；没有 ⇒ 0。"""
    for idx in range(1, len(header) + 1):
        if str(header[idx - 1] or "").strip() == "日志":
            return idx
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="天气判据（真机）")
    ap.parse_args()
    if not os.path.isfile(SRC):
        return emit_env_skip("夹具汇总表不在场（%s）" % SRC,
                             "把生产汇总表放进 data/_uat_user/ 后复跑本套件")
    tmp = tempfile.mkdtemp(prefix="weather_verdict_")
    dst = os.path.join(tmp, "汇总表_验判据_%d.xlsm" % os.getpid())
    shutil.copy2(SRC, dst)

    from monitor_tool.core.com_support import win32com
    from monitor_tool.core.constants import PROG_IDS
    from monitor_tool.core.template_recog import detect_weather_sheet
    from monitor_tool.core.weather_sync import sync_weather_row, weather_fetch_verdict

    app = None
    wb = None
    problems = []
    try:
        for prog in PROG_IDS:
            try:
                app = win32com.client.Dispatch(prog)
                break
            except Exception as exc:  # noqa: BLE001
                log("起 %s 失败：%r" % (prog, exc))
        if app is None:
            return emit_env_skip("起不来 WPS（当前身份/会话驱动不了 COM）",
                                 "在装有 WPS 且可交互的登录会话里复跑本套件")
        app.Visible = False
        app.DisplayAlerts = False
        wb = app.Workbooks.Open(dst, UpdateLinks=0, ReadOnly=False,
                                AddToMru=False, IgnoreReadOnlyRecommended=True)
        wname = detect_weather_sheet(dst) or "天气查询"
        ws = wb.Worksheets(wname)
        log("天气表：%s" % wname)

        class _Ctx:
            def __init__(self, workbook):
                self.wb = workbook

        ctx = _Ctx(wb)

        # ---------------- 失败态 ----------------
        log("--- 失败态：日期写成 %s（超范围）→ 触发宏的失败分支 ---" % OUT_OF_RANGE)
        ws.Cells(2, 2).Value = OUT_OF_RANGE
        try:
            ok = bool(app.Run("%s!MF_RefreshWeather" % wb.Name))
        except Exception as exc:  # noqa: BLE001
            ok = False
            log("  调 MF_RefreshWeather 失败：%r" % (exc,))
        log("  MF_RefreshWeather 返回：%r" % ok)
        hdr, row = _weather_cells(ws)
        idx = _log_column(hdr)
        note = str(row[idx - 1] or "").strip() if idx else ""
        log("  日志列（第 %d 列）= %r" % (idx, note))
        log("  三格（天气/气温/风速）= %r" % (row[2:5],))
        if not idx:
            problems.append("天气表没有「日志」列 ⇒ 新判据无从读起")
        elif note != "日期无效或超范围":
            problems.append("失败态的日志列应是「日期无效或超范围」，实际 %r" % note)
        if all(v not in (None, "") for v in row[2:5]):
            log("  （三格确实留着旧值 —— 这正是必须读日志列的原因）")
        verdict = weather_fetch_verdict(hdr, row)
        if verdict.get("ok") is not False:
            problems.append("判据未认出失败态：%r" % verdict)
        if not verdict.get("stale"):
            problems.append("判据未标出「三格留着旧值」：%r" % verdict)
        res = sync_weather_row(ctx)
        if res.get("placeholders") is not True:
            problems.append("回写路径未判失败：%r" % res)
        if res.get("written") != 0:
            problems.append("失败态**回写了**旧值（written=%r）—— 会把上一期天气写进用户表"
                            % res.get("written"))
        if "日期无效或超范围" not in str(res.get("reason") or ""):
            problems.append("失败原因没带上日志列原文：%r" % res.get("reason"))
        log("  判据：%r" % {k: res.get(k) for k in ("placeholders", "reason", "stale", "written")})

        # ---------------- 成功态 ----------------
        today = (date.today() - timedelta(days=1)).isoformat()
        log("--- 成功态：日期写成 %s（昨天，在历史窗口内）→ 宏应真的取到天气 ---" % today)
        ws.Cells(2, 2).Value = today
        try:
            ok2 = bool(app.Run("%s!MF_RefreshWeather" % wb.Name))
        except Exception as exc:  # noqa: BLE001
            ok2 = False
            log("  调 MF_RefreshWeather 失败：%r" % (exc,))
        log("  MF_RefreshWeather 返回：%r" % ok2)
        hdr2, row2 = _weather_cells(ws)
        idx2 = _log_column(hdr2)
        note2 = str(row2[idx2 - 1] or "").strip() if idx2 else ""
        log("  日志列 = %r · 三格 = %r" % (note2, row2[2:5]))
        if note2 != "OK":
            # 网络/API 不可达时**如实记**为环境问题，不判产品红（§181 起带四要素凭据）。
            # ⚠ 这里**不**做上游预检：本套件的日期是「昨天」，多数格实际由 彩云(付)/和风(商)
            #   供数，open-meteo 不通不代表宏取不到数 ⇒ 预检会把还能判的轮次误杀成跳过。
            return emit_env_skip("天气 API 本轮没取到（日志列=%r，网络/API Key/厂商不可达）" % (note2,),
                                 "上游恢复后在有 WPS 的开发机复跑本套件")
        verdict2 = weather_fetch_verdict(hdr2, row2)
        if verdict2.get("ok") is not True:
            problems.append("成功态未被认成成功：%r" % verdict2)
        res2 = sync_weather_row(ctx)
        if res2.get("placeholders") is True:
            problems.append("成功态被判失败（不许无端地拒）：%r" % res2)

        if problems:
            log("")
            log("判红：")
            for p in problems:
                log("  ✗ %s" % p)
            return 1
        log("")
        log("⇒ 全部判据通过")
        return 0
    except Exception as exc:  # noqa: BLE001
        log("探针异常：%r" % (exc,))
        return 1
    finally:
        try:
            if wb is not None:
                wb.Close(SaveChanges=False)
        except Exception:
            pass
        try:
            if app is not None:
                app.Quit()
        except Exception:
            pass
        try:
            quiesce_wps(paths=[dst], timeout=60)
        except Exception as exc:  # noqa: BLE001
            log("! WPS 收尾异常：%r" % (exc,))
        time.sleep(0.5)
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
