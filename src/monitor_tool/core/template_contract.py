# -*- coding: utf-8 -*-
"""模板契约（Template Contract）：把「模板必须长成什么样」写成**可执行的契约**。

背景（2026-10-23 · 吸收外部经验）
----------------------------------
外部经验（python-excel-automation.com · *Automating Reporting Workflows /
Generating Excel Reports from Templates*）给了两条明确建议：

1. **Preflight the template** —— 模板被改过 ⇒ 产出「**看起来完整、实际空**」；
   二十行前置检查能把**静默失败**变成**可行动的消息**；
2. **Templates are a contract** —— 表名 / 命名区域 / 要清空的块应写成契约并
   **前置断言**（而不是散落在各处的事后补救）。

本项目原有的前置体检（``core/template_health.py``）覆盖的是**规模与耗时**
（幻影 UsedRange / 公式总量 / 写入量预算），**不覆盖结构契约** ——
即「这张模板现在还具备跑出完整产物的结构吗」。
⇒ 本模块把结构要求写成契约，在**宏之前**断言一次，产出人话清单。

三条设计纪律（与本仓既有口径一致）
----------------------------------
· **只告警不阻断**（同 G1/G2/G3 口径）：契约不满足 ≠ 必然产出错数据
  （没有天气表只是天气栏空，监测数据仍然正确）⇒ 不拦运行，但**必须让用户看见**。
· **读不到必须显式说「未验证」**（不许把「没验」渲染成「满足」——
  本仓反复在治的形态就是「读不到盘当校验通过」）。
· **按名字 / 指纹锚定，不按坐标**（外部经验第 3 条）：坐标会随模板改版漂移，
  契约一旦按坐标写死就会假红；本模块只认**表名**与**表头关键词**。

纯函数优先
----------
判定全部落在**纯函数**上（:func:`check_contract` 只吃一个普通 dataclass），
COM 只出现在 :func:`build_view` 里 ⇒ 单测不需要 WPS 也能覆盖每条契约。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from monitor_tool.core.template_recog import (
    detect_config_sheet,
    detect_data_sheets,
    detect_weather_sheet,
)

# ADR-3-lazy: 只为复用 COM 二维数组的展平口径（`_com_row`）——那是本仓踩过两次的坑，
# 另写一份必然漂移；weather_sync 本模块无重依赖，导入成本可忽略。
from monitor_tool.core.weather_sync import _com_row

#: 天气表必须具备的三类表头（报告封面要读、天气回写要写）。
#:
#: ⚠ 口径与 ``core/weather_sync.py`` 的 ``_WEATHER_KEYWORDS`` **同源**
#: （宏侧 ``MF_IsAuxSheet`` 也是按这几个关键词认辅助表）⇒ 契约认的表 = 宏认的表。
WEATHER_REQUIRED_HEADERS: tuple[str, ...] = ("天气", "气温", "风速")

#: 天气表的日期列表头（宏的天气步**只读**日期格，从不写它 ⇒ 缺了整列天气失效）。
WEATHER_REQUIRED_DATE_HEADER = "日期"


@dataclass(frozen=True)
class ContractView:
    """模板结构契约的**输入快照**（纯数据 ⇒ 判定可脱离 WPS 单测）。

    每个字段都是「结构事实」而不是「坐标」：

    * ``config_sheet``  —— 能定位到的配置表名（None = 定位不到）；
    * ``weather_sheet`` —— 能定位到的天气表名（None = 定位不到）；
    * ``data_sheets``   —— 参与追加的监测数据表清单；
    * ``weather_headers`` —— 天气表第 1 行的表头文本；
    * ``daily_provided`` / ``daily_readable`` —— 日报表的提供与可读状态；
    * ``unverified``    —— 非空表示**契约未能验证**（读不到模板），
      此时**不得**输出「契约已满足」。
    """

    config_sheet: str | None = None
    weather_sheet: str | None = None
    data_sheets: tuple[str, ...] = ()
    weather_headers: tuple[str, ...] = ()
    daily_provided: bool = False
    daily_readable: bool | None = None
    unverified: str | None = None


def _has_header(headers: tuple[str, ...], keyword: str) -> bool:
    """表头里是否含该关键词（**包含**匹配，允许用户改过表头全名）。"""
    return any(keyword in str(h) for h in headers)


def check_contract(view: ContractView) -> list[str]:
    """按契约逐条断言，返回**人话告警清单**（空列表 = 契约已满足）。

    ⚠ **只告警不阻断**：返回的每一条都是「跑之前就该知道的结构缺口」，
    交给调用方进 ``RunResult.template_warnings`` ⇒ 经摘要进界面。

    ⚠ **未验证 ≠ 满足**：``view.unverified`` 非空时只返回一条「未验证」，
    **绝不**返回空列表（那会被读成「验过了，一切正常」）。
    """
    if view.unverified:
        return ["模板契约未验证：%s —— 未验证，非正常（结构是否符合契约未知）"
                % view.unverified]

    msgs: list[str] = []

    # C1：配置表 —— 面板设置要写进它；定位不到时运行路径本来就会拦，
    #     但契约**独立**断言一次：将来若有人改了那条闸，契约仍在。
    if not view.config_sheet:
        msgs.append(
            "模板契约未满足：定位不到配置表（工作簿里没有含配置签名键的表）—— "
            "面板里的设置无处写入，本次运行的配置不会生效。")

    # C2：监测数据表 —— 没有它就没有「可追加的对象」。
    if not view.data_sheets:
        msgs.append(
            "模板契约未满足：工作簿里没有监测数据表（除配置表/天气表/下划线辅助表外一张都没有）—— "
            "本次运行无处追加数据，产出会是「看起来完整、实际空」。")

    # C3：天气表 —— 缺它则整个天气功能静默失效（宏找不到表就跳过，不报错）。
    if not view.weather_sheet:
        msgs.append(
            "模板契约未满足：工作簿里没有天气表（按内容指纹认不出：第 1 行需含"
            "「天气/气温/风速」等关键词）—— 本次运行的天气栏会是空的，"
            "日报表封面天气将为 0 或 N/A。")
    else:
        # C4：天气表的三类表头 —— 缺一格，封面与回写就读/写不到那一项。
        missing = [h for h in WEATHER_REQUIRED_HEADERS
                   if not _has_header(view.weather_headers, h)]
        if missing:
            msgs.append(
                "模板契约未满足：天气表「%s」缺少表头 %s —— "
                "该字段既不会被回写，报告封面也读不到。"
                % (view.weather_sheet, "、".join(missing)))
        # C5：天气表的日期列 —— 宏的天气步只读它，缺了整列天气不生效。
        if not _has_header(view.weather_headers, WEATHER_REQUIRED_DATE_HEADER):
            msgs.append(
                "模板契约未满足：天气表「%s」没有「日期」列 —— "
                "宏的天气步取不到查询日期，天气会整列不生效。" % view.weather_sheet)

    # C6：日报表 —— 提供了却读不到 ⇒ 联动刷新与 PDF 导出都会落空。
    if view.daily_provided and view.daily_readable is False:
        msgs.append(
            "模板契约未满足：日报表读不到（路径无效或已被 WPS 占用）—— "
            "联动刷新与 PDF 导出都会落空，本次只产出汇总表。")

    return msgs


def contract_state(view: ContractView, msgs: list[str]) -> str:
    """契约结论标签（供运行记录留痕）：``满足`` / ``未满足`` / ``未验证``。

    ⚠ 三态**不可压成两态**（同 T1 前置④的口径）：把「未验证」读成「满足」
    就是本仓反复在治的「静默假绿」。
    """
    if view.unverified:
        return "未验证"
    return "未满足" if msgs else "满足"


def build_view(wb: Any, daily_provided: bool = False,
               daily_readable: bool | None = None,
               scores: dict[str, list[tuple[str, int]]] | None = None,
               failed: set[str] | None = None) -> ContractView:
    """从工作簿（COM 或 openpyxl）构建契约快照。

    ⚠ **任何读取异常都不得冒泡** —— 契约是诊断旁路，读不到就标"未验证"，
    绝不把异常抛给主链路（那会让「体检失败」变成「运行失败」）。

    ``scores`` 可选（§317）：调用方若已跑过
    :func:`template_recog.score_sheets`，把那份快照传进来即可省掉配置/天气两次
    重复全表打分；**不传时逐字走原路径**。

    ``failed`` 可选（§337）：``score_sheets(failed_out=...)`` 收集到的「打分抛错的
    表名」。传了它 ``detect_data_sheets`` 才会吃分数快照（省掉一次全表实算）；
    ⚠ 那些表仍在 ``detect_data_sheets`` 里**抛错** ⇒ 本函数照样标「未验证」——
    「逐表记 0」的口径**没有**被用来替代「读不出来」这个信号，这正是本条的前提。
    """
    try:
        cfg = detect_config_sheet(wb, scores=scores)
        wx = detect_weather_sheet(wb, scores=scores)
        data = tuple(detect_data_sheets(wb, cfg, wx, scores=scores, failed=failed))
    except Exception as exc:  # noqa: BLE001 - 契约读不到 ≠ 运行失败
        return ContractView(unverified="定位工作表结构时出错：%r" % (exc,))

    headers: tuple[str, ...] = ()
    if wx:
        try:
            headers = tuple(_read_headers(wb, wx))
        except Exception as exc:  # noqa: BLE001
            return ContractView(
                config_sheet=cfg, weather_sheet=wx, data_sheets=data,
                daily_provided=daily_provided, daily_readable=daily_readable,
                unverified="读天气表表头时出错：%r" % (exc,))

    return ContractView(
        config_sheet=cfg, weather_sheet=wx, data_sheets=data,
        weather_headers=headers, daily_provided=daily_provided,
        daily_readable=daily_readable)


def _read_headers(wb: Any, sheet_name: str, ncol: int = 60) -> list[str]:
    """读一张表第 1 行的表头文本（最多 ``ncol`` 列）。

    ⚠ **复用** ``core/weather_sync.py::_com_row``：COM 的 ``Range.Value2`` 对 1 行 N 列
    返回 **1×N 二维数组** ⇒ 必须按实际形状展平（展平错了，指纹永远匹配不上 ⇒ 会把
    「有天气表」误判成「没有天气表」）。这里是本仓**第二次**踩同一个坑的地方，
    所以直接复用既有实现，不另写一份。
    """
    ws = wb.Worksheets(sheet_name)
    used = ws.UsedRange
    # 末列下标 = 起始列 + 列数 - 1（UsedRange 不一定从 A 列开始）
    last_col = (used.Column or 1) + (used.Columns.Count or 1) - 1
    return [str(v) for v in _com_row(ws, 1, min(int(last_col), ncol))]


__all__ = [
    "WEATHER_REQUIRED_DATE_HEADER",
    "WEATHER_REQUIRED_HEADERS",
    "ContractView",
    "build_view",
    "check_contract",
    "contract_state",
]
