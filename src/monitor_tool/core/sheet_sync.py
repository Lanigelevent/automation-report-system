"""工作表开关写入、COM/openpyxl 统一适配、宏稳健执行。"""

from __future__ import annotations

import contextlib
import os
import time
from collections.abc import Callable, Iterator
from typing import Any

from monitor_tool.core.common import is_plausible_switch_key as _is_plausible_switch_key
from monitor_tool.core.common import switch_section_title
from monitor_tool.core.constants import APPEND_MARKER, SWITCH_KEYWORD, XL_UP

# 2026-09-02（ADR-3）：_try_handle_wps_alert 为 wps_window 的**运行时弹窗消纳函数**
# （行为依赖，非纯常量）；XL_UP/SWITCH_KEYWORD 纯常量直连 core.constants。
# 2026-09-06 遗留③收口：行为依赖也改为直连属地 wps_window，不再经聚合层 2 跳。
from monitor_tool.wps.com_guard import ComCallTimeout, guard_com_call, macro_timeout
from monitor_tool.wps.wps_window import _try_handle_wps_alert


def _last_row(ws: Any, cols: Any = (1, 2)) -> int:
    """返回工作表【指定列中】最后一个有数据行号（兜底 200）。

    【2026-08-30 修复 · 末行语义不一致】原实现只按 **A 列** ``End(xlUp)`` 取末行，
    而 openpyxl 后端（``config_io.save_full_config`` / ``_plan_switch_writes``）用的是
    ``ws.max_row``（**全部列**）。当配置表末行出现「A 列为空、B 列有值」（如说明行、
    备注行）时，COM 后端算出的末行偏小，随后在 ``lr + 1`` 行追加会**覆盖 B 列已有数据**
    （静默键补建与工作表开关追加两条路径都会踩）。

    本模块的写入只涉及 A 列（键）与 B 列（值），故取这两列 ``End(xlUp)`` 的最大值，
    即与 openpyxl 的「全列末行」语义对齐。
    """
    best = 0
    # 逐列探测 End(xlUp)：某一列取不到（COM 拒绝/实例正在拆卸）只丢这一列的候选，
    # 其余列仍参与取最大值；全失败则落到既有的 200 兜底。两个层级都是**保守
    # 兜底**（宁可少算行数也不越界写入），不会让人误以为成功，故无需留痕。
    with contextlib.suppress(Exception):
        for c in cols:
            with contextlib.suppress(Exception):
                r = ws.Cells(ws.Rows.Count, c).End(XL_UP).Row
                if isinstance(r, int) and r > best:
                    best = r
    return best if best > 0 else 200

def _safe_com_val(ws: Any, r: int, c: int) -> Any:
    """COM 单元格安全读取（异常返回 None）。"""
    try:
        return ws.Cells(r, c).Value2
    except Exception:
        return None

def _iter_switch_rows(read_cell: Callable[[int, int], Any],
                      last_row: int) -> Iterator[tuple[int, str]]:
    """迭代配置表「工作表开关」区块内的 ``(row, key)``。

    【2026-08-31 抽出】原先只有写入路径（_plan_switch_writes）会扫这个区块，
    自检路径另按"本次请求了多少启用"统计，两边口径不一致导致误报（见
    _count_enabled_switches 的说明）。区块判定（=== 标题 + SWITCH_KEYWORD +
    _is_plausible_switch_key）必须只有这一份，写入与统计共用。
    """
    in_section = False
    for r in range(1, last_row + 1):
        k = read_cell(r, 1)
        if k is None:
            continue
        k = str(k).strip()
        if k.startswith("==="):
            in_section = (SWITCH_KEYWORD in k)
            continue
        if not in_section:
            continue
        if not _is_plausible_switch_key(k):
            continue
        yield r, k


def _count_enabled_switches(ws: Any) -> tuple[int, int]:
    """统计配置表开关区块的启用情况，返回 ``(启用数, 区块内条目数)``。

    【2026-08-31 修复 · 与宏侧语义对齐】run_core 的自检原先统计「本次请求写入的
    启用数」``sum(1 for on in sheet_values.values() if on)``。调用方传空 dict 时
    ——**合法场景**：只想跑宏、不改开关（GUI 未改动开关时同样走这条路径）——
    该数恒为 0，于是打印「⚠ 当前未启用任何工作表，宏不会为任何表追加数据」。

    但这句话**与宏的真实行为相反**。宏侧 ``MF_IsSheetEnabled`` 是刻意 fail-open：
        ``if (map.hasOwnProperty(name)) return map[name] !== false;``
        ``return true; // 不在开关表中 → 默认启用``
        ``return true; // 配置表缺失 → 默认启用``
    即**开关区块不存在或为空时，宏会为所有真实监测表追加数据**。E2E 实测命中：
    ``_测试基准/汇总表.xlsm`` 的 ``_WeatherConfig`` 根本没有开关区块（75 行全是
    天气 API 配置与帮助文本），告警照样打印，而宏照常追加了 3 期。

    因此判据必须同时给出"启用数"与"区块条目数"，由调用方按宏侧语义区分：
      · 条目数 == 0        -> 宏按默认全部启用，**不得告警**；
      · 条目数 > 0 且启用 0 -> 确属全关，才告警。

    值的真值判定与读取端 ``config_io.read_full_config`` 一致：``None`` 视为启用，
    否则 ``str(v).lower() == "true"``（兼容 WPS 把 "true" 自动存成布尔 True）。
    """
    last = _last_row(ws)
    n_enabled = 0
    n_entries = 0
    for r, _k in _iter_switch_rows(lambda rr, c: _safe_com_val(ws, rr, c), last):
        n_entries += 1
        v = _safe_com_val(ws, r, 2)
        if v is None:
            n_enabled += 1               # 有键无值 = 启用（对齐读取端）
        elif str(v).strip().lower() == "true":
            n_enabled += 1
    return n_enabled, n_entries


def _plan_switch_writes(read_cell: Callable[[int, int], Any], last_row: int, sheet_values: dict[str, bool]) -> tuple[list[tuple[int, str]], list[str], int]:
    """开关写入统一规划（COM / openpyxl 共用，消除两端算法漂移）。

    sheet_values: {name: bool} —— GUI 管理的全部开关（含要关闭的）。
    read_cell(r, c): 后端无关的单元格读取回调（COM 用 .Cells，openpyxl 用 .cell）。
    返回 (updates:[(row, newval)], missing_on:[name], section_end_row)。
    仅翻转 GUI 管理的开关（name in sheet_values）；配置表里其余开关保持原值，
    避免误关 GUI 未识别的历史开关。"""
    managed = set(sheet_values.keys())
    enabled = {n for n, on in sheet_values.items() if on}
    section_end_row = 0
    updates = []
    existing = set()
    # 区块判定统一走 _iter_switch_rows，与 _count_enabled_switches 同源
    for r, k in _iter_switch_rows(read_cell, last_row):
        existing.add(k)
        section_end_row = r
        if k in managed:
            updates.append((r, "true" if k in enabled else "false"))
    missing_on = [n for n in enabled if n not in existing]
    return updates, missing_on, section_end_row

def _write_sheet_switches(ws: Any, sheet_values: dict[str, bool]) -> list[str]:
    """COM 后端：把启用集合写回 _WeatherConfig 的开关区块（更新已有 + 追加缺失）。

    与 openpyxl 端 save_full_config 共用 _plan_switch_writes，算法保持一致。"""
    last = _last_row(ws)
    updates, missing_on, section_end_row = _plan_switch_writes(
        lambda r, c: _safe_com_val(ws, r, c), last, sheet_values)
    changed = []
    for r, newval in updates:
        try:
            ws.Cells(r, 2).Value2 = newval
            changed.append(newval)
        except Exception as e:
            print("  ! 写入开关失败 row %d: %s" % (r, e))
    # 模板里没有、用户希望启用的工作表 → 写入开关区
    if missing_on:
        n = len(missing_on)
        # 【2026-09-01 修复 · F6】追加基准直接复用 last（= _last_row(ws)，取 A、B 两列
        # 末行最大值），与 openpyxl 端 save_full_config 的 ws.max_row 语义对齐。
        # 原实现此处把 maxr 覆盖回「仅 A 列 End(xlUp)」，导致配置表存在「A 空、B 有值」
        # 的备注行时，缺失开关的追加会覆盖该 B 列数据——与 F4(_sync_config) 同源的
        # 末行口径不对称缺陷（2026-08-30 的 _last_row 修复只改了扫描口径，漏了这里的
        # 追加基准）。去掉覆盖即可消除。
        maxr = last
        if section_end_row > 0:
            # 已有开关区：紧接原区块末尾追加（保持同区块）
            if maxr > section_end_row:
                _ins_ok = False
                # 【2026-09-06 P2-2】插入失败重试 3 次（COM 瞬时忙常见）；仍失败则
                # **放弃追加缺失开关**而非按旧逻辑继续直接覆盖区块下方内容——
                # 旧路径会用新开关覆盖下方 A/B 列（如备注行），静默毁用户数据。
                # 宁可吵闹放弃本次持久化（本次运行仍按现有开关执行），绝不覆盖。
                for _try in range(3):
                    try:
                        ws.Rows("%d:%d" % (section_end_row + 1, section_end_row + n)).Insert()
                        _ins_ok = True
                        break
                    except Exception as e:
                        print("  ! 插入空行失败（第 %d/3 次）：%s" % (_try + 1, e))
                        time.sleep(0.4)
                if not _ins_ok:
                    print("! 已放弃追加 %d 个缺失开关：开关区块下方第 %d 行起有内容且"
                          "插入失败。本次运行按现有开关执行；如需启用新表，请手动在"
                          "区块内加行后重新「读取配置」。" % (n, section_end_row + 1))
                    missing_on = []
            base = section_end_row
        else:
            # 【修复】配置表根本没有开关区：在末尾新建区块。
            # 原实现此分支整块跳过 → 宏拿不到任何启用表 → 追加 0 列却报「完成」。
            base = maxr + 1
            try:
                # 以 "=" 开头会被 WPS 当公式解析 → 先置文本格式再赋值。
                # 【2026-09-02 P0-2】标题文本改由 common.switch_section_title 统一
                # 构造：此前本处写 "'=== X ==="（带前导撇号）、openpyxl 侧写
                # "=== X ==="，两条后端产物不一致。前导撇号是 UI 输入的约定，
                # 直接写进 Value2 会成为单元格可见内容的一部分。
                ws.Cells(base, 1).NumberFormat = "@"
                ws.Cells(base, 1).Value2 = switch_section_title(SWITCH_KEYWORD)
                print("! 配置表缺少「%s」区块，已在第 %d 行新建。" % (SWITCH_KEYWORD, base))
            except Exception as e:
                print(f"  ! 新建工作表开关区块失败：{e}")
        for i, name in enumerate(missing_on, start=1):
            r = base + i
            try:
                ws.Cells(r, 1).Value2 = name
                ws.Cells(r, 2).Value2 = "true"
                changed.append("true")
            except Exception as e:
                print(f"  ! 追加工作表开关失败 {name}: {e}")
    return changed

class _ComSheet:
    """COM 后端工作表适配器：以 .Cells/.Value2 读写并屏蔽 COM 异常。"""
    def __init__(self, ws: Any) -> None:
        """绑定 COM Worksheet 对象。"""
        self.ws = ws
    def max_row(self) -> int:
        """返回 A、B 两列中最后有数据的行号（兜底 200），与 openpyxl 全列末行语义对齐。

        【2026-09-01 修复 · 末行口径不对称（F4）】原实现仅按 A 列 End(xlUp) 取末行，
        而 ``_sync_config`` 在此末行 +1 处追加新键。当配置表存在「A 列为空、B 列有值」
        的备注/说明行（位于 A 列末行之下）时，COM 路径会误算末行并在该备注行之上覆盖
        写入，静默损坏 B 列数据。此缺陷与 2026-08-30 ``_last_row`` 修复同源，但当时只
        改了 ``_write_sheet_switches`` / ``_ensure_silent_mode`` / ``_count_enabled_switches``
        三条路径，漏了 ``_sync_config`` 这条 COM 路径（它走的是适配器 ``max_row()``）。

        改为直接复用模块级 ``_last_row``（取 A、B 列 End(xlUp) 的最大值），使 COM 与
        openpyxl 两端 ``_sync_config`` 的追加基准完全一致，彻底消除覆盖风险。
        """
        return _last_row(self.ws)
    def get(self, r: int, c: int) -> Any:
        """读单元格值（Value2）；取数异常返回 None。"""
        try:
            return self.ws.Cells(r, c).Value2
        except Exception:
            return None
    def set(self, r: int, c: int, v: Any) -> None:
        """写单元格：以 "=" 开头的文本改用**文本格式**写入，与 openpyxl 后端产物一致。

        【2026-09-17 修复 · 双后端产物不一致】原实现给以 "=" 开头的字符串前置撇号
        （``v = "'" + v``）再赋 ``Value2``。撇号只是 **Excel UI 输入**的文本约定，
        赋给 ``Range.Value2`` 会被原样存进单元格——`_sync_config` 的 APPEND_MARKER
        标记行因此写成可见的 ``'=== 由 exe 面板补全…``，且下次读取时
        ``startswith("===")`` 判为假，标记行被当成一个普通配置键收进 all_kv。

        本文件 2026-09-02 P0-2 已就开关区标题踩过同一个坑并改用
        「``NumberFormat = "@"`` + 写原值」（见 _plan_switch_writes 内注释）；
        当时漏改了本方法这条路径。现统一为等价文本写入：WPS 里显示与读回
       都是纯文本 ``=== …``，与 ``_OpxSheet.set`` 的 ``data_type='s'`` 产物等价。
        """
        try:
            if isinstance(v, str) and v.startswith("="):
                cell = self.ws.Cells(r, c)
                cell.NumberFormat = "@"   # 先置文本格式，避免 "=" 开头被当公式解析
                cell.Value2 = v
            else:
                self.ws.Cells(r, c).Value2 = v
        except Exception as e:
            print("  ! 写入单元格(%d,%d)失败: %s" % (r, c, e))

class _OpxSheet:
    """openpyxl 后端工作表适配器：以 .cell().value 读写并屏蔽异常。"""
    def __init__(self, ws: Any) -> None:
        """绑定 openpyxl Worksheet 并缓存当前最大行号。"""
        self.ws = ws
        self._mr = ws.max_row or 0
    def max_row(self) -> int:
        """返回缓存的最大行号（写入更靠下的行时同步更新缓存）。"""
        return self._mr
    def get(self, r: int, c: int) -> Any:
        """读单元格值；取数异常返回 None。"""
        try:
            return self.ws.cell(row=r, column=c).value
        except Exception:
            return None
    def set(self, r: int, c: int, v: Any) -> None:
        """写单元格（= 开头强制文本类型），并在越界写入时更新最大行缓存。"""
        try:
            cell = self.ws.cell(row=r, column=c, value=v)
            # 以 "=" 开头的字符串强制文本类型，避免 openpyxl 当成公式
            if isinstance(v, str) and v.startswith("="):
                cell.data_type = 's'
            self._mr = max(self._mr, r)
        except Exception as e:
            print("  ! 写入单元格(%d,%d)失败: %s" % (r, c, e))

def _sync_config(sheet: Any, values: dict[str, str], label_map: dict[str, str]) -> tuple[int, int]:
    """
    把 values {key: 字符串值} 同步进配置表：
      · 已存在的键 → 原地更新 col B；
      · 表中缺失的键 → 在末尾追加（首次追加前写一条标记 header）。
    sheet 为 _ComSheet 或 _OpxSheet 适配器。
    返回 (更新数, 新增数)。
    """
    maxr = sheet.max_row()
    key_row = {}
    for r in range(1, maxr + 1):
        a = sheet.get(r, 1)
        if a is not None and str(a).strip() != "":
            key_row[str(a).strip()] = r
    updated = 0
    appended = 0
    appended_block = False
    for k, v in values.items():
        if k in key_row:
            sheet.set(key_row[k], 2, v)
            updated += 1
        else:
            maxr += 1
            if not appended_block:
                sheet.set(maxr, 1, APPEND_MARKER)
                maxr += 1
                appended_block = True
            sheet.set(maxr, 1, k)
            sheet.set(maxr, 2, v)
            if k in label_map:
                sheet.set(maxr, 3, label_map[k])
            appended += 1
    return updated, appended

def _ensure_silent_mode(cfg: Any) -> tuple[int | None, Any, bool]:
    """运行期确保 _WeatherConfig 含 SILENT_MODE 键且值为 "true"（抑制宏内弹窗）。

    返回 (silent_row, orig_value, created)：
      · 键已存在 → 原地置 "true"，记原值，created=False；
      · 键缺失（如用户从模板另存出的新汇总表缺省该键）→ 末尾补建 "true"，created=True。

    旧实现仅“键存在时才强制置 true”，导致缺键文件静默永不起效、诊断 MsgBox 成串阻塞
    COM 流程。此函数即该防御性修复。任意异常交由调用方兜底（弹窗由看门狗消纳），不在此抛出。
    """
    lr = _last_row(cfg)
    for r in range(1, lr + 1):
        k = _safe_com_val(cfg, r, 1)
        if isinstance(k, str) and k.strip() == "SILENT_MODE":
            orig = _safe_com_val(cfg, r, 2)
            cfg.Cells(r, 2).Value2 = "true"
            return r, orig, False
    # 缺失 → 末尾补建（运行期强制 true，结束还原时整行清空回到“无此键”等价态）
    nr = lr + 1
    cfg.Cells(nr, 1).Value2 = "SILENT_MODE"
    cfg.Cells(nr, 2).Value2 = "true"
    return nr, None, True

def _is_macro_resolve_error(err: Exception) -> bool:
    """判定 app.Run 失败是否属于『宏名未解析到』——即宏**确定未执行**，换变体重试是安全的。

    【P0 · 2026-08-30】写类宏（MF_AppendNextDateColumn / 一键合并执行 等）一旦执行成功，
    数据即已落表。若 app.Run 仅因 COM 瞬时故障（RPC_E_CALL_REJECTED / 超时 / 弹窗打断）抛
    异常，盲目换变体重试会让【同一个宏被再次执行】-> 多追加一列，且不可逆写盘。
    因此必须区分两类失败：
      ·『宏名未解析到』：宏从未进入执行体 -> 换变体继续，安全；
      ·『执行期异常 / COM 故障』：宏可能已跑完 -> 立即停止，绝不重试。
    """
    s = str(err).lower()
    resolve_markers = (
        "cannot run the macro", "can't run the macro", "cannot find the macro",
        "the macro may not be available", "may not be available",
        "无法运行宏", "找不到宏", "未找到宏", "宏不存在", "没有找到宏",
        "800a03ec", "-2146827284",     # NAME? / 宏名不存在
    )
    return any(m in s for m in resolve_markers)


def run_macro_robust(app: Any, wb: Any, template_path: str, macro: str, main_hwnd: int, pid_set: Any | None = None, capture_return: bool = False, sleep: Any | None = None) -> Any:
    """调用宏。默认返回 True/False（成功/失败）；capture_return=True 时成功则返回宏的
    返回值（如 MF_AppendNextDateColumn 返回本轮实际追加的日期字符串），失败返回 False。

    **写类宏禁止变体重试（P0，无条件生效）**：
      仅当失败被判定为『宏名未解析到』（宏确定未执行）时才推进下一变体；其余任何错误
      一律立即停止、绝不重试——宏可能已执行成功，换变体会让它再跑一遍、多追加一列。

    【2026-08-31】原实现带 ``idempotent: bool = False`` 开关，允许调用方为“只读/幂等宏”
    打开多变体重试。但**全项目无任何调用方传 True**——它是未测试代码，同时是个脚枪：
    谁将来给写类宏误传 ``True``，就会静默重复写盘且不可逆。按“根因优于门控”处置：
    直接删除该参数，让安全行为**无条件**成立；若将来确需调用只读宏，应另建专门函数
    （如 run_macro_readonly）而非用布尔开关削弱既有保护。

    **sleep**：可注入的等待函数（默认 ``time.sleep``）。run_core 会传入 ``hooks.sleep``，
    使 fake 测试在失败路径上也能零耗时回归（失败路径最多 8 变体 × 2 轮 = 16 次等待）。
    """
    _sleep = sleep if sleep is not None else time.sleep
    workbook_name = os.path.basename(template_path)
    base_name = os.path.splitext(workbook_name)[0]
    # 【2026-09-02 全检 P1-5】限定工作簿名的变体优先，裸宏名退为兜底：
    # 裸名由"当前活动工作簿"解析，一旦活动簿不是目标簿，宏会跑错文件。
    # 原实现把裸名放第一、正确性只靠调用方前置 wb.Activate() 的隐式约定。
    # 现在前四个变体全部显式限定工作簿，即使 Activate 失效也不会写错簿；
    # 失败且被判定为"宏名未解析"时仍会推进变体，裸名兜底保留，行为兼容。
    # 【2026-09-06 P2-3】文件名含「'」或「!」时，`'名'!宏` 的限定语法会产生
    # 解析歧义（WPS 无法判断名字边界）——此类变体一律不尝试，退为裸宏名 +
    # 模块限定兜底，并响亮提示改名（歧义变体的失败会被误判为"宏名未解析"
    # 而空转全部变体，掩盖真实原因）。
    _ambiguous = any(ch in workbook_name for ch in "'!")
    if _ambiguous:
        print(f"! 汇总表文件名「{workbook_name}」含「'」或「!」，限定工作簿名的宏调用会产生解析"
              "歧义：本次仅尝试裸宏名（依赖当前活动工作簿）。建议把文件重命名为"
              "不含这两类字符后再运行。")
        variants = [macro, f"Module1.{macro}", f"ThisWorkbook.{macro}"]
    else:
        variants = [
            f"'{workbook_name}'!{macro}",
            f"'{base_name}'!{macro}",
            f"{workbook_name}!{macro}",
            f"{base_name}!{macro}",
            macro,
            f"'[{workbook_name}]'!{macro}",
            f"Module1.{macro}",
            f"ThisWorkbook.{macro}",
        ]
    for attempt in range(2):
        for v in variants:
            print(f"尝试调用宏：{v}")
            try:
                # 【W0-3】宏调用接入生产 COM 超时护栏：WPS 在宏里卡死时，
                # 超过 MONITOR_COM_MACRO_TIMEOUT（默认 1200s）即放弃并抛
                # ComCallTimeout，由 run_core 中止本轮（不再永久挂死）。
                ret = guard_com_call(app, ("Run",), v,
                                     timeout=macro_timeout(),
                                     operation="执行宏 %s" % macro)
                print(f"宏调用成功：{v}")
                return ret if capture_return else True
            except ComCallTimeout:
                # ⚠ **不得**落到下面的 return False：那会被当成“宏失败”，
                # 让 _finalize_session 继续去 Save/Close 一个已无响应的 WPS。
                # 原样上抛，让 run_core 走异常出口（带 run_result 载荷）。
                raise
            except Exception as e:
                print(f"  失败：{e!s}")
                _try_handle_wps_alert(main_hwnd, pid_set)
                if not _is_macro_resolve_error(e):
                    # 宏可能已执行（执行期异常 / COM 瞬时故障）：换变体会导致重复写入
                    print(f"  [安全] 「{macro}」可能已执行，停止重试以避免重复写入。")
                    return False
                _sleep(0.5)
        if attempt == 0:
            # 走到这里说明本轮所有变体都失败，且每个变体的失败都已被判定为
            # 『宏名未解析到』——宏确定从未执行，重试一轮是安全的。
            print("第一次尝试全部失败，等待弹窗清理后重试...")
            _sleep(2)
            _try_handle_wps_alert(main_hwnd, pid_set)
    return False
