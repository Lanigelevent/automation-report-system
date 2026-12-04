# -*- coding: utf-8 -*-
"""B 层（T2 阶段 2 · 切片①）：Python 轨**自己插列** —— 检测 + WPS 原生 Insert + 写表头。

定位（**别把它当性能优化**）
----------------------------
真机实测（`docs/analysis/宏侧向量化_20261021.md`）：宏里
``Range(...).EntireColumn.Insert()`` 本身只占 **~34ms**（慢的是插列**之后**的逐格
占位填充 889ms）⇒ **本层不带来性能收益**。
它的价值是：**让新路径不依赖 JSA 宏的插列**（为 T2 阶段 3「脱离 WPS 宏」铺路），
**不是**提速 —— 台账与开发日志都必须这么写，否则下一个人会按性能项去评估它。

为什么**不自研**公式平移
----------------------
宏自己用的就是 WPS 原生 ``EntireColumn.Insert()``
（``core/template_vba.py::MF_APPEND_BATCH_FUNC``）⇒ **引用平移由 WPS 做**
（它把整块分析区连同全部公式与绝对引用一起右移，做对了）。
⚠ 独立评审（`docs/archive/engineering-assurance/perf-deep-archi-2026-10-18.md`）
点名「自研改写 6951 条公式（含 ~1500 条共享公式）是**静默损坏温床**」
⇒ 本模块**只调原生 Insert**，绝不自己改写公式。

本切片**只做三件事**（其余仍留在宏里，见文件末「本切片未做」）
-----------------------------------------------------------
① **检测**插入点：日期段末列 + 1 —— 与宏 ``MF_DetectSheet.appendCol`` **同源**
   （直接复用 ``core/sampling_wiring.py::date_run_columns_of``，**不另写一份**判据：
   那是本仓最忌的「同一语义两处实现」）；
② **WPS 原生插列**（与宏**逐字同款**调用：``Range(col).EntireColumn.Insert()``；
   不用 ``Columns().Insert()``，避免各版本 COM 的 Shift 默认值歧义）；
③ **写行 1 表头日期**（**序列号**，与宏 ``_mfDateToSerial`` **同口径** ——
   写 raw datetime 会被 WPS 当 UTC 存成「前一天 16:00」⇒ 回读全部偏移一天）。

⚠ **双块表：块头行同步**（2026-10-25 · §114 轮 A3 改判）：
   双块表（A 列有「方向」标签）的块 2 **另有一行块头** ⇒ 新列的日期必须
   **同时**写进块 2 的块头行，否则块 2 认不出新日期 ⇒ 宏的自动填充会**再插一列**
   ⇒ 同一日期出现两列 ⇒ 现按宏的 ``[BLOCK-HDR-V1]``（**同一段语义**）同步各块块头行
   ⇒ **实现见 ``core/block_header.py``**（行数棘轮的结构拆分；同一语义只一处实现）。

⚠ **默认关**：生产路径仍由宏插列；本模块是**能力就位 + 对照实验**。
   开关 ``B_LAYER_INSERT_ENABLED`` 置 False ⇒ 本模块**完全不生效**（一行回退）。

📌 **填值（预填）在切片③里搬到了 Python 侧** ⇒ 本模块**不再**调宏的零参预填
   入口（``MF_PrefillNewColumn``）：落点 ``core/column_prefill.py::fill_new_column``
   （复用 A 层既有的求值/写值实现，**一条新语义都不加**）。
"""
from __future__ import annotations

import datetime
from typing import Any

from monitor_tool.core.block_header import write_block_header_dates

# 列号→列字母的换算已收敛到 `core/column_ref.py`（§128 · N2 · 单一事实源）：
# 本模块**保留 `col_letter` 这个名字**（既有调用点、`tests/test_column_insert.py`
# 与真机套件都引它）⇒ 实现只转发，不再自写一份（同一语义两处实现是本仓红线）。
from monitor_tool.core.column_ref import col_letter

# 日期⇄序列号的换算是**同一个口径问题**，2026-11-03 §186 起收敛到 `core/date_conv.py`
# （纪元 + 上下界 + 四舍五入只那一处）；本模块保留同名再导出 ⇒ 既有调用点不用改。
from monitor_tool.core.date_conv import date_serial
from monitor_tool.core.sampling_wiring import (
    sampling_source_column_of,
)
from monitor_tool.core.sheet_profile import WsSnapshot, detect_sheet

#: **默认关**（阶段纪律：新路径一律有开关，默认走现路径；回退是一行开关）。
#:
#: ⚠ 本轮**不接生产**（宏仍然插列）⇒ 把它置 True 也不会改变任何行为；
#: 它存在的意义是：真机对照套件里显式打开，走"Python 自己插列"那一轨。
B_LAYER_INSERT_ENABLED = False


#: 列号 → Excel 列字母（1 → A）：见文件顶部 —— 实现在 `core/column_ref.py`，
#: 与宏 ``_mfColLetter`` 同口径（A..Z, AA..ZZ, AAA..），本模块只转发不另写一份。


def insert_point_of(ws: Any) -> int | None:
    """本表该插在哪一列（1-based）；判不出来 ⇒ ``None``。

    口径：**行 1 日期连续段的末列 + 1** —— 与宏 ``MF_DetectSheet.appendCol`` 同源
    （``date_run_columns_of`` 的 docstring 明写「与宏的 ``dateCols`` **同源**」，
    宏的 ``appendCol`` 就是「日期段之后的第一列」）。

    ⚠ 没有日期段 ⇒ **不插**（返回 None）：那种表不是监测表，或版式不认识 ⇒
    **宁可不动**（宏的同类降级语义）。
    """
    # §272：判据来自 core/sheet_profile（宏 MF_DetectSheet 九步同源）。
    try:
        cols = [d.col for d in detect_sheet(WsSnapshot(ws)).date_cols]
    except Exception:  # noqa: BLE001 - 定位失败按"不动"处理
        return None
    return int(cols[-1]) + 1 if cols else None


def is_insert_point_safe(ws: Any, col: int) -> tuple[bool, str]:
    """插列点的安全护栏（与宏的同类护栏同口径）。返回 ``(是否安全, 理由)``。

    三条（缺一即**拒绝插**）：

    ① 行 1 该格必须**空**（宏的 ``_mfCellEmpty(ws, 1, appendCol)``）——
       占用 ⇒ 说明我们认错了位置，插进去会覆盖已有表头；
    ② 插入点必须**左于生成列**（LET+RAND 所在列）—— 生成列在分析区最左，
       插入点若跑到它右边，新列会落进分析区 ⇒ 派生列被顶掉。
       ⚠ 这是**比宏更严**的保守护栏：宏用的是 ``analysisBoundary``（分析区左界），
       而 Python 侧目前只有"生成列"这一个可靠锚点 ⇒ 用它当上界**更安全**；
    ③ 插入点必须在第 1 列之后（不能插到最左把整表顶掉）。
    """
    if col < 2:
        return False, "插入点 %d 非法（必须 > 1）" % col
    try:
        val = ws.Cells(1, col).Value
    except Exception as exc:  # noqa: BLE001
        return False, "读行 1 第 %d 列失败：%r" % (col, exc)
    if val is not None and str(val).strip() != "":
        return False, "行 1 第 %d 列非空（%r）⇒ 认错位置，拒绝插" % (col, val)
    try:
        source = sampling_source_column_of(ws)
    except Exception as exc:  # noqa: BLE001
        return False, "定位生成列失败：%r" % (exc,)
    if source is None:
        return False, "未找到生成列（LET+RAND）⇒ 版式不认识，拒绝插"
    if int(source) <= col:
        return False, ("插入点 %d 不在生成列 %d 左侧 ⇒ 新列会落进分析区，"
                      "拒绝插" % (col, int(source)))
    return True, "插入点 %d（生成列 %d 右侧界）" % (col, int(source))


def insert_date_column(ws: Any, col: int, d: datetime.date) -> tuple[bool, str]:
    """在第 ``col`` 列**插入一列**并写行 1 表头日期。返回 ``(是否成功, 说明)``。

    ⚠ **只在 ``B_LAYER_INSERT_ENABLED`` 为 True 时才真的动手**（默认关）⇒
    调用方即使忘了判开关，也不会误改工作簿。

    插入用**与宏逐字同款**的调用：``Range("X:X").EntireColumn.Insert()``
    ⇒ WPS 负责把右侧整块（含分析区及其全部公式、绝对引用）同步右移
    ⇒ **我们一个公式都不改**（评审点名的"静默损坏温床"绝不碰）。

    ⚠⚠ **必须写「列:列」的范围，不能写单格**（2026-10-25 真机探针实测）：
    ``ws.Range("MT").EntireColumn.Insert()`` ⇒ WPS 报
    ``com_error(-2147352567, '参数错误。')``（DISP_E_EXCEPTION）；
    而 ``ws.Range("MT:MT").EntireColumn.Insert()`` **成功** ⇒ 插完分析区确实整体右移。
    ⇒ 判据（``tests/test_column_insert.py``）把**这个形态**钉死 ⇒ 免得哪天
    "顺手简化"成单格写法 ⇒ 真机才炸。
    """
    if not B_LAYER_INSERT_ENABLED:
        return False, "B 层插列开关关闭（默认关）⇒ 未动手"
    safe, why = is_insert_point_safe(ws, col)
    if not safe:
        return False, why
    # ⚠ 序列号**只算一次**：算两遍时，若它返回了非整数（例如被换成 datetime），
    #   第二遍会在**工作簿已经改完之后**抛异常 ⇒ 调用方收到「失败」，但列已经插进去了
    #   （"报失败却已改数据"是最难查的一类）。此处一次算、后面复用。
    serial = date_serial(d)
    try:
        # ⚠ 必须是「列:列」范围写法（单格 Range 会报 DISP_E_EXCEPTION「参数错误」，
        #   2026-10-25 真机探针实测）⇒ 与宏逐字同款。
        letter = col_letter(col)
        ws.Range("%s:%s" % (letter, letter)).EntireColumn.Insert()
    except Exception as exc:  # noqa: BLE001 - 插列失败如实报，不崩
        return False, "原生插列失败：%r" % (exc,)
    try:
        hdr = ws.Cells(1, col)
        hdr.Value2 = serial
        try:
            hdr.NumberFormat = "yyyy-mm-dd"
        except Exception:  # noqa: BLE001 - 数字格式失败不影响日期本身
            pass
    except Exception as exc:  # noqa: BLE001
        return False, "写行 1 表头失败：%r" % (exc,)
    # ⚠ 【§114 轮 A3】双块表：**块 2 另有一行块头行**（如立柱水平位移的行 47）
    #   ⇒ 只写行 1 的话，块 2 的 ``_mfFindDateCol`` 恒 -1 ⇒ 宏的自动填充会**再插一列**
    #   ⇒ 同一日期出现两列 ⇒ 按宏的 ``[BLOCK-HDR-V1]`` 同步各块块头行（**同一个序列号**）。
    #   ⚠ 写块头行失败**必须如实报**（否则块 2 会静默认不出本期 ⇒ 半残表）。
    ok_blk, blk_done, blk_why = write_block_header_dates(ws, col, serial)
    if not ok_blk:
        return False, ("%s ⇒ 已插列但**块 2 认不出本期** ⇒ 需人工处理" % blk_why)
    # ⚠ 用 %s 而不是 %d：序列号是 int 时输出一致，但类型意外时**不会在文案上炸**
    #   （炸了就变成"已经改完工作簿却报失败"，见上面 serial 的注释）。
    return True, ("已在第 %d 列插入日期 %s（序列号 %s）%s"
                  % (col, d, serial,
                     ("，并同步 %d 个块头行（双块表）" % blk_done) if blk_done else ""))


# 📌 **本模块不再调宏的零参预填入口**（2026-10-25 · T2 阶段 2 切片③）
# ----------------------------------------------------------------------
# 切片②时，这里有一个 ``prefill_new_column(app, wb_name)``：调宏的零参包装
# ``MF_PrefillNewColumn``，把新列的值交给**宏的** ``_mfPrefillFromPreviousDate`` 填。
# ⇒ 切片③把「填值」搬回 Python 后，B 轨**不再依赖宏** ⇒ 该调用面**删除**
# （不是留着当备选：留着就等于「同一条路径上有两个填值实现」⇒
#   哪天有人顺手调它，就会出现「Python 填一遍、宏再填一遍」的覆盖顺序问题）。
#
# ⇒ 现在的落点：``core/column_prefill.py::fill_new_column``
#   （复用 A 层既有的求值/写值实现 ⇒ **一条新语义都不加**）。
#
# ⚠ **宏侧那份预填仍在模板里**（宏轨的追加路径 ``MF_AppendDateColumn`` 内部要用它）
#   ⇒ 它是**宏轨**的实现，退休条件 = 阶段 3 宏轨退役（已登记在 TODO 台账）。
