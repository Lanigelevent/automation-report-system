"""配置表读写与字段默认值/开关键判定。"""

from __future__ import annotations

import contextlib
from typing import Any

from monitor_tool.core.common import file_is_locked, is_plausible_switch_key, switch_section_title

# 2026-09-02（ADR-3）：CONFIG_SHEET/SWITCH_KEYWORD 单源在 core.constants，
# 原先经 wps_automation barrel 取（会把整个 WPS 自动化依赖树拉进配置序列化模块）。
# 按 ADR-3 决策①：core 模块只从 core.* 取纯常量 → 直连 core.constants。
from monitor_tool.core.constants import (
    CONFIG_SCHEMA,
    CONFIG_SHEET,
    GEN_SETTINGS_FIELDS,
    SWITCH_KEYWORD,
)

# 2026-09-02（ADR-3）：下列跨模块符号原置于文件尾（历史 config_io↔sheet_sync↔
# random_inject↔macro_patch 破环残留）。对应环均已解耦（见下方 _is_plausible_switch_key
# 下沉注释），Archi 已实测无真实环 → 按决策③前移至顶部，末尾 import 只剩确需者。
from monitor_tool.core.macro_patch import _save_xlsm_preserve_macro
from monitor_tool.core.random_inject import (
    _RANDOM_WRITE_BACKEND,
    _apply_random_to_wb,
    com_random_write,
)
from monitor_tool.core.sheet_sync import _OpxSheet, _plan_switch_writes, _sync_config
from monitor_tool.core.template_recog import (
    detect_config_sheet,
    recognition_warnings,
    score_sheets,
)


def read_full_config(path: str | None = None,
                     wb: Any = None) -> tuple[dict[str, str] | None, dict[str, bool] | None, str | None]:
    """
    读取 _WeatherConfig 全表：
      返回 (all_kv, switches, err)
        all_kv   : {任意 colA 键: colB 字符串值}（含开关等，不含 === 标题行）
        switches : {工作表名: bool}（仅“工作表自动新增数据开关”区块内）

    优先使用调用方已加载的 wb（避免重复开簿）；未提供时才按 path 打开。
    """
    try:
        import openpyxl
    except ImportError:
        return None, None, "缺少 openpyxl，请运行：pip install openpyxl"
    close_wb = False
    if wb is None:
        if not path:
            return None, None, "未提供模板路径或工作簿"
        try:
            wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
            close_wb = True
        except Exception as e:
            return None, None, f"读取配置失败：{e}"
    try:
        # 【§316】一次遍历同时打两类指纹，供下面两个探测复用；此前
        # detect_config_sheet + recognition_warnings 会把同一工作簿扫 3 遍。
        _scores = score_sheets(wb)
        _cfg_name = detect_config_sheet(wb, scores=_scores) or CONFIG_SHEET
        for _w in recognition_warnings(wb, scores=_scores):
            print("⚠ " + _w)
        ws = wb[_cfg_name]
    except Exception as e:
        if close_wb:
            # 错误路径上的收尾：关不掉只读工作簿不影响「未找到配置表」这个结论，
            # 该结论已如实返回给调用方（openpyxl 的 close 本身也不抛）。
            with contextlib.suppress(Exception):
                wb.close()
        return None, None, f"未找到配置表（按内容指纹定位失败，回退名 {CONFIG_SHEET}）：{e}"

    try:
        all_kv = {}
        switches = {}
        in_section = False
        for row in ws.iter_rows(values_only=True):
            cells = list(row)
            a = cells[0] if len(cells) > 0 else None
            b = cells[1] if len(cells) > 1 else None
            if a is None:
                continue
            a = str(a).strip()
            if a.startswith("==="):
                in_section = (SWITCH_KEYWORD in a)
                continue
            if in_section and _is_plausible_switch_key(a):
                switches[a] = (str(b).strip().lower() == "true") if b is not None else True
            # 全表键值（用于普通配置项；标题行/说明行不会成为配置键）
            if a and not a.startswith("==="):
                all_kv[a] = ("" if b is None else str(b).strip())
        return all_kv, switches, None
    finally:
        if close_wb:
            # 只读工作簿的句柄释放：失败不影响已解析出的 all_kv/switches（已 return），
            # 遗留句柄最多到进程退出，故抑制即可，无需留痕。
            with contextlib.suppress(Exception):
                wb.close()

def save_full_config(path: str, config_values: dict[str, str],
                      sheet_values: dict[str, bool], config_label_map: dict[str, str],
                      random_values: dict[str, dict[str, float]] | None = None) -> tuple[int, int, int, int]:
    """用 openpyxl 把面板全部配置写回 _WeatherConfig（关闭文件时用）。
    R1：单次加载 + 单次原子保全保存（配置 + 开关 + 随机一次写完）。
    random_values 提供时一并写回各表随机参数。返回 (更新数, 新增数, 随机表数, 随机单元格数)。

    【2026-09-02 审查 🟠-1】本函数是 openpyxl 写回路径之一（GUI「保存配置」），
    与 ``_apply_random_values`` 同属“先落盘、随后可能被 WPS 内存旧版 wb.Save 回滚”
    的风险族。common.file_is_locked 的 docstring 声称“供所有写回路径共用”，
    但此前仅随机注入路径调用了它——本函数漏用，导致模板已在 WPS/Excel 打开时
    保存配置会被静默回滚。故在此统一加占用检查，失败即明确中止。
    """
    if file_is_locked(path):
        raise RuntimeError(
            f"汇总表正被其它程序占用（可能已在 WPS/Excel 中打开）：{path}\n"
            "请先关闭该文件后重试——否则本次保存的配置会被 WPS 中已打开的版本覆盖，"
            "导致修改被静默丢弃。")
    import openpyxl
    wb = openpyxl.load_workbook(path)
    # 【§316】与 read_full_config 同口径：一次遍历的分数在两个探测间复用。
    _scores = score_sheets(wb)
    _cfg_name = detect_config_sheet(wb, scores=_scores) or CONFIG_SHEET
    for _w in recognition_warnings(wb, scores=_scores):
        print("⚠ " + _w)
    ws = wb[_cfg_name]
    sheet = _OpxSheet(ws)
    upd, appd = _sync_config(sheet, config_values, config_label_map)
    # 工作表开关：复用 _plan_switch_writes 与 COM 端统一算法（更新已有 + 追加缺失）
    updates, missing_on, section_end_row = _plan_switch_writes(
        lambda r, c: ws.cell(row=r, column=c).value, ws.max_row, sheet_values)
    for r, newval in updates:
        ws.cell(row=r, column=2, value=newval)
    if missing_on:
        # openpyxl 3.x 支持 insert_rows；若后续行非空则下移
        n = len(missing_on)
        if section_end_row > 0:
            # 【2026-09-17 修复 · 与 COM 侧对齐】原实现插入失败时只打印一行
            # "忽略，继续直接覆盖"，随后照样从 section_end_row+1 起写开关——
            # 等于把开关区块下方的既有行（备注、说明等）静默覆盖掉。
            # COM 侧（sheet_sync._plan_switch_writes）2026-09-06 已确立正确策略：
            # **插入失败即放弃本次追加**，宁可吵闹也绝不覆盖用户数据。
            # openpyxl 侧当时漏改，现补齐（重试 2 次，失败则清空 missing_on）。
            if ws.max_row > section_end_row:
                _ins_ok = False
                for _try in range(2):
                    try:
                        ws.insert_rows(section_end_row + 1, amount=n)
                        _ins_ok = True
                        break
                    except Exception as e:
                        print("  ! 插入空行失败（第 %d/2 次）：%s" % (_try + 1, e))
                if not _ins_ok:
                    print("! 已放弃追加 %d 个缺失开关：开关区块下方第 %d 行起有内容且"
                          "插入失败。本次保存的其余配置已正常写入；如需启用新表，"
                          "请手动在区块内插入空行后重新「读取配置」。"
                          % (n, section_end_row + 1))
                    missing_on = []
            base = section_end_row
        else:
            # 【修复】配置表缺少开关区：在末尾新建区块（与 COM 端同一策略）。
            # 原实现此分支整块跳过 → 宏拿不到任何启用表 → 追加 0 列却报「完成」。
            base = ws.max_row + 1
            _hdr = ws.cell(row=base, column=1, value=switch_section_title(SWITCH_KEYWORD))
            _hdr.data_type = 's'  # 以 "=" 开头：强制按文本存储，避免被当作公式
            print("! 配置表缺少「%s」区块，已在第 %d 行新建。" % (SWITCH_KEYWORD, base))
        for i, name in enumerate(missing_on, start=1):
            r = base + i
            ws.cell(row=r, column=1, value=name)
            ws.cell(row=r, column=2, value="true")
    cs = cc = 0
    if random_values:
        if _RANDOM_WRITE_BACKEND == "openpyxl":
            cs, cc = _apply_random_to_wb(wb, random_values)
        else:
            # 【2026-09-05 I3】随机注入走 COM 后端：先落盘配置（不含随机），关闭 openpyxl
            # 后交由 com_random_write 写随机。两步顺序、openpyxl 先关，杜绝同文件双后端
            # 内存态并发（即原「万恶之源」静默回滚），最终以 COM 的 wb.Save 为权威写。
            _save_xlsm_preserve_macro(wb, path)
            wb.close()
            cs, cc = com_random_write(path, random_values)
            return upd, appd, cs, cc
    _save_xlsm_preserve_macro(wb, path)
    return upd, appd, cs, cc

def _all_config_fields() -> list[tuple[str, ...]]:
    """返回扁平的全部非工作表开关配置字段定义（含执行区生成设置）。"""
    out: list[tuple[str, ...]] = []
    for grp in CONFIG_SCHEMA:
        for sec in grp["sections"]:
            out.extend(sec["fields"])
    out.extend(GEN_SETTINGS_FIELDS)
    return out

def _config_defaults() -> dict[str, str]:
    """返回 配置键 -> 默认值 的映射（取自 _all_config_fields 的默认项）。"""
    d = {}
    for f in _all_config_fields():
        d[f[0]] = f[3]
    return d

# 【2026-08-31 解耦】原实现在此定义，但 sheet_sync 也需要它，导致
# config_io <-> sheet_sync 双向依赖（靠双方文件末尾 import 破环）。
# 现下沉到无依赖的 core.common：本模块改为转发，保持对外符号不变
# （app_window 等仍可从 config_io 导入 _is_plausible_switch_key）。
def _is_plausible_switch_key(k: str) -> bool:
    """col A 是否像“工作表开关”的键名（而非区块说明/标题）。转发至 core.common。"""
    return is_plausible_switch_key(k)
