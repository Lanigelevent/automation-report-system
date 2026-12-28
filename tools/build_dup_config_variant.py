# -*- coding: utf-8 -*-
"""构建「重复配置表」歧义变体：在标准 模板.xlsm 基础上复制一份配置表（配置表副本），
验证识别模块与宏在「多张结构相同的表」场景下能确定性选优并告警，而非静默写入错误位置。

构建步骤：
  1) 复制 模板.xlsm -> _测试基准/重复配置表_RECOG.xlsm
  2) openpyxl 复制 _WeatherConfig 的 col A/B 到新表「配置表副本」（同结构 -> 命中配置签名）
  3) inject_macro_from_donor 从已修好的 模板.xlsm 回注宏（openpyxl 保存会剥离 JDEData.bin）
  4) 自检：detect_config_sheet 应确定性选 _WeatherConfig（已知名优先）；
     recognition_warnings 应返回 1 条含「配置表副本」的告警。

运行： py -3 tools/build_dup_config_variant.py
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
from template_macro import ensure_macro_relationship, inject_macro_from_donor  # noqa: E402

from monitor_tool.core.template_recog import (  # noqa: E402
    detect_config_sheet,
    detect_data_sheets,
    recognition_warnings,
)

TPL = os.path.join(_PARENT, "data", "templates", "模板.xlsm")
OUT = os.path.join(_PARENT, "data", "fixtures", "_测试基准", "重复配置表_RECOG.xlsm")
CONFIG = "_WeatherConfig"
DUP = "配置表副本"


def main():
    if not os.path.exists(TPL):
        print("ERROR: 找不到", TPL)
        return 2
    if os.path.exists(OUT):
        os.remove(OUT)
    shutil.copy2(TPL, OUT)
    print("已复制 模板.xlsm ->", OUT)

    wb = openpyxl.load_workbook(OUT)
    if CONFIG not in wb.sheetnames:
        print("ERROR: 模板缺少配置表", CONFIG)
        return 2
    src = wb[CONFIG]
    dst = wb.create_sheet(DUP)
    maxr = src.max_row
    for r in range(1, maxr + 1):
        for c in (1, 2):
            dst.cell(row=r, column=c).value = src.cell(row=r, column=c).value
    print("已复制配置表结构到「%s」（共 %d 行）" % (DUP, maxr))
    wb.save(OUT)

    # 回注宏（openpyxl 保存剥离了 JDEData.bin）
    inject_macro_from_donor(OUT, TPL)
    ensure_macro_relationship(OUT)
    print("已回注宏并修复关系")

    # 打到**当前世代**：donor（``data/templates/模板.xlsm``）刻意停留在旧世代
    # （它是"用户手上的老模板"模拟对象），而本变体的用途是**识别歧义配置表**，
    # 不该顺带引入"运行时被自动重打"这个额外变量。
    # 判据：``tools/_verify_fixture_generation.py``。
    from monitor_tool.core.template_patch import repair_macro as _repair_generation

    _gen = _repair_generation(OUT)
    print("补丁世代:", "ok" if (_gen.get("after") or {}).get("ok") else "未成功")

    # 自检
    wb2 = openpyxl.load_workbook(OUT, read_only=True, data_only=False)
    chosen = detect_config_sheet(wb2)
    warns = recognition_warnings(wb2)
    ds = detect_data_sheets(wb2)
    print("=== 自检 ===")
    print("  detect_config_sheet ->", chosen)
    print("  recognition_warnings (%d):" % len(warns))
    for w in warns:
        print("    -", w)
    print("  detect_data_sheets 数=%d，是否含副本? %s" % (len(ds), DUP in ds))

    ok = (chosen == CONFIG and len(warns) == 1 and DUP in warns[0] and DUP not in ds)
    print("==== 构建%s ====" % ("成功" if ok else "失败"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
