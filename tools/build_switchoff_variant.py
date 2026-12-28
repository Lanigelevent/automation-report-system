# -*- coding: utf-8 -*-
"""派生「工作表开关全关」变体，用于 E2E 验证“全关时宏确实不追加任何数据”。

背景：`_测试基准/汇总表.xlsm` 的 `_WeatherConfig` **根本没有开关区块**（75 行全是天气 API
配置与帮助文本）。按宏侧 `MF_IsSheetEnabled` 的 fail-open 语义，此时**所有真实监测表默认
启用** —— 这条路径已由 verify_rounds_e2e.py 覆盖。但反过来那条路径（区块存在且条条为 false）
**从未在真实 WPS 上验证过**，一旦开关逻辑写反或读取失效，用户会拿到"报完成却零追加"的假成功。

本脚本在 `_WeatherConfig` 末尾追加开关区块，按参数生成三种变体：

  （默认）     全部 false  -> `_测试基准/开关全关_RECOG.xlsm`
  --partial   只启用第 1 张，其余 false -> `_测试基准/开关部分_RECOG.xlsm`
  --enable    全部 true   -> `_测试基准/开关全开_RECOG.xlsm`

**`--partial` 是三种里信息量最大的**：它验证"宏只给**启用的**表追加、未启用的表一列都不动"。
这条路径在真实 WPS 上从未测过——若开关逻辑写反（给未启用的表也追加，或漏掉启用的表），
现有测试（无区块默认全启用 / 全关零追加）**一条都发现不了**。

写法必须与生产代码一致，否则测的不是同一套逻辑：
  * 区块标题 = `"=== %s ===" % SWITCH_KEYWORD`（见 config_io.save_full_config）；
  * 标题以 `=` 开头，**必须强制 `data_type = 's'`**，否则 openpyxl 会当公式存储；
  * 存盘走 `_save_xlsm_preserve_macro`，保全 WPS JS 宏（xl/JDEData.bin）。

运行： py -3 tools/build_switchoff_variant.py [--enable | --partial]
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

_HERE = os.path.dirname(os.path.abspath(__file__))
_PARENT = os.path.dirname(_HERE)
if _PARENT not in sys.path:
    sys.path.insert(0, _PARENT)

import openpyxl  # noqa: E402

from monitor_tool.core.constants import SWITCH_KEYWORD  # noqa: E402
from monitor_tool.core.macro_patch import _save_xlsm_preserve_macro  # noqa: E402
from monitor_tool.core.template_recog import detect_data_sheets  # noqa: E402

SRC = os.path.join(_PARENT, "data", "fixtures", "_测试基准", "汇总表.xlsm")
DST_OFF = os.path.join(_PARENT, "data", "fixtures", "_测试基准", "开关全关_RECOG.xlsm")
DST_ON = os.path.join(_PARENT, "data", "fixtures", "_测试基准", "开关全开_RECOG.xlsm")
DST_PARTIAL = os.path.join(_PARENT, "data", "fixtures", "_测试基准", "开关部分_RECOG.xlsm")


def build(dst, state):
    """state: 'off'（全关）/ 'on'（全开）/ 'partial'（只启用第 1 张）。"""
    if not os.path.exists(SRC):
        raise SystemExit("ERROR: 缺少基准 %s" % SRC)
    shutil.copy2(SRC, dst)

    wb = openpyxl.load_workbook(dst)
    sheets = detect_data_sheets(wb)          # 与生产同一套识别，避免手写表名漂移
    if not sheets:
        raise SystemExit("ERROR: 基准里没识别出任何监测表")

    if state == "off":
        flags = [False] * len(sheets)
    elif state == "on":
        flags = [True] * len(sheets)
    elif state == "partial":
        flags = [True] + [False] * (len(sheets) - 1)
    else:
        raise ValueError(state)

    cfg = wb["_WeatherConfig"]
    base = cfg.max_row + 2                   # 空一行再起新区块
    hdr = cfg.cell(row=base, column=1, value="=== %s ===" % SWITCH_KEYWORD)
    hdr.data_type = 's'                      # 以 "=" 开头：强制文本，防被当公式
    for i, (name, on) in enumerate(zip(sheets, flags), start=1):
        cfg.cell(row=base + i, column=1, value=name)
        cfg.cell(row=base + i, column=2, value="true" if on else "false")

    _save_xlsm_preserve_macro(wb, dst)       # 保全 xl/JDEData.bin

    # 回读自验
    wb2 = openpyxl.load_workbook(dst, read_only=True)
    cfg2 = wb2["_WeatherConfig"]
    rows = [(cfg2.cell(row=r, column=1).value, cfg2.cell(row=r, column=2).value)
            for r in range(base, base + len(sheets) + 1)]
    wb2.close()
    print("已生成：%s" % dst)
    print("  区块标题：%r" % rows[0][0])
    for k, v in rows[1:]:
        print("    %-12s = %r" % (k, v))
    bad = [(k, v) for (k, v), want in zip(rows[1:], flags)
           if str(v) != ("true" if want else "false")]
    if bad:
        raise SystemExit("ERROR: 回读不符：%s" % bad)
    n_on = sum(1 for f in flags if f)
    print("  回读自验通过（启用 %d / 共 %d 张）" % (n_on, len(sheets)))


def main():
    if "--enable" in sys.argv:
        build(DST_ON, "on")
    elif "--partial" in sys.argv:
        build(DST_PARTIAL, "partial")
    else:
        build(DST_OFF, "off")
    return 0


if __name__ == "__main__":
    sys.exit(main())
