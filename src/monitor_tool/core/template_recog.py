"""模板识别：内容/结构指纹探测（与表名解耦，改名鲁棒）。

背景
----
exe 原先按「写死的表名」定位关键工作表：
  · 配置表固定叫 ``_WeatherConfig``（config_io / run_core 按名取表）；
  · 天气表固定叫 ``天气查询``（wps_automation._get_query_date 按名取表）；
  · 跳过表固定叫 ``天气查询``/``日报表``（宏侧按名 continue）。
用户按工程实际需要**改名工作表**后，这些按名查找会 KeyError / 整段跳过，
导致无法读写配置、无法读取查询日期、宏不追加数据。

本模块提供与表名无关的**内容指纹探测**：
  · 配置表  —— col A 含一组强签名键（SILENT_MODE / GEN_PERIODS / 工作表自动新增数据开关 …）；
  · 天气表  —— 行1表头含天气类关键词（天气/气温/城市/降水量/风速 …）；
  · 数据表  —— 排除配置表 + 天气表 + 下划线前缀辅助表后的全部表；
  · 开关区  —— 区块标题含 SWITCH_KEYWORD 文本（与表名无关，本就稳健）；
  · 默认宏  —— 解码 JSA 后优先用 MACRO_DEFAULT，缺失则按指纹探测。

全部函数**回退到既有常量**（CONFIG_SHEET / "天气查询" / MACRO_DEFAULT），
保证模板未改名时行为完全不变；改名后自动按内容重新定位。

统一适配 openpyxl 工作簿与 WPS COM 工作簿两种后端：
  _iter_sheets(wb)  yield (name, ws)
  _make_cell_getter(ws, ...)  读单元格（openpyxl 走 iter_rows 矩阵，兼容只读模式；
                              COM 走**一次 Range.Value2 批量读**，形状不符时回退逐格 .Cells）

依赖方向定位（2026-09-02 · ADR-3）：
  · 本模块是**被 core 与 wps 自动化层共同依赖的纯识别层**——只从 core.constants 取
    常量、不 import 任何 wps_* 模块、无 COM/UIA 副作用；
  · 允许 wps_com 反向引用本模块（detect_weather_sheet 等），这是 ADR-3 决策②
    明示的例外，不得再扩大反向引用面。
"""
from __future__ import annotations

import contextlib
import os
import re
from typing import Any

# 【2026-10-23 · F2】宏补丁标记清单取自**唯一权威源** ``core/common.py``。
# 提到模块级：``common`` 是 core 包内的**无依赖叶子模块**（只 import re）⇒ 无环风险，
# 且本模块多处要用同一份清单。
from monitor_tool.core.common import MACRO_PATCH_MARKERS
from monitor_tool.core.constants import (
    CONFIG_SHEET,
    MACRO_DEFAULT,
)

# 【§320】指纹读取层下沉到 template_fingerprint（单表级纯读取，不依赖 _iter_sheets）。
# 这里按**模块名**重新绑定这些名字：既让 __all__ / 测试的 `tr._config_hits` 仍可用，
# 也让 patch 语义不变（既有多条判据依赖这一点）。
from monitor_tool.core.template_fingerprint import (
    _CONFIG_SIG,
    _WEATHER_HDR,
    _col_a_sig,
    _config_hits,
    _make_cell_getter,
    _norm_com_block,
    _read_com_block,
    _weather_hits,
)

# 唯一落盘口：识别层漏扫工作表 = 对账少核一张表 = 假绿，必须可达可查。
from monitor_tool.utils.log import _disk_log

# 回退天气表名（模板未改名时的默认名）
_WEATHER_FALLBACK = "天气查询"


# ----------------------------- 后端无关适配 -----------------------------

def _iter_sheets(wb: Any) -> list[tuple[str, Any]]:
    """yield (name, sheet_obj)。兼容 openpyxl 工作簿与 WPS COM 工作簿。

    【2026-10-16 S110 · A 类】本函数返回的表清单是**下游的权威集合**，不是参考值：

    · ``detect_data_sheets`` 据它得出对账名单，``readback.verify_append_readback``
      再用 ``sheet_names ∩ auto`` 取交集 —— 这里少一张表，对账就少核一张，
      而 ``ok`` 只判 ``not behind and not no_dates`` ⇒ **对账假绿**（正是本项目
      登记的头号红线，参见 run_core:1470 的说明）；
    · 整段枚举中途抛异常时，调用方拿到的是一份「看起来完整」的残缺清单，
      与「模板本来就没这张表」在下游**完全不可区分**。

    故三处吞异常（COM 取表、取表名、openpyxl 取表对象）一律落盘留痕：
    少扫到哪张表、抛的是什么，必须能从运行日志复原。
    """
    out = []
    if hasattr(wb, "Worksheets"):  # WPS COM
        n = int(wb.Worksheets.Count)
        for i in range(1, n + 1):
            try:
                ws = wb.Worksheets(i)
            except Exception as e:
                # 逐表查询可能与 WPS 拆卸竞态，但「少一张」对下游是致命的看不见，
                # 故必须留痕（每轮至多数十行，非热路径）。
                _disk_log(f"! [识别] 枚举工作表失败（第 {i}/{n} 张）："
                          f"{type(e).__name__} -> {e}——该表不会参与识别与对账\n")
                continue
            try:
                name = ws.Name
            except Exception as e:
                _disk_log(f"! [识别] 读取工作表名失败（第 {i}/{n} 张）："
                          f"{type(e).__name__} -> {e}——该表不会参与识别与对账\n")
                name = None
            if name is not None:
                out.append((name, ws))
    else:  # openpyxl
        for name in getattr(wb, "sheetnames", []):
            try:
                out.append((name, wb[name]))
            except Exception as e:
                _disk_log(f"! [识别] 取工作表对象失败（{name!r}）："
                          f"{type(e).__name__} -> {e}——该表不会参与识别与对账\n")
                continue
    return out


def _all_names(wb: Any) -> set[str]:
    return {n for n, _ in _iter_sheets(wb)}


def _names_from_scores(scores: dict[str, list[tuple[str, int]]]) -> set[str]:
    """分数快照里的表名集合（等价 ``_all_names(wb)``，但**不再枚举一遍**）。"""
    return {n for n, _ in scores["config"]}


#: 两类指纹的命中阈值（**唯一来源**）——实算路径与「用已算好的分数判定」那条路径
#: （``detect_data_sheets(scores=...)``）必须同口径，否则省算会悄悄改变判定结果。
_MIN_HITS = 2


def _is_config_sheet(ws: Any) -> bool:
    """内容判定：该 sheet 是否为配置表（col A 命中 ≥``_MIN_HITS`` 个强签名键）。"""
    return _config_hits(ws) >= _MIN_HITS


def _is_weather_sheet(ws: Any) -> bool:
    """内容判定：该 sheet 是否为天气表（行1表头命中 ≥``_MIN_HITS`` 个天气关键词）。"""
    return _weather_hits(ws) >= _MIN_HITS


# 已知常量名（用于多候选时的确定性优先）：命中同分时已知名优先，避免静默选错。
_CONFIG_KNOWN = frozenset({CONFIG_SHEET})
_WEATHER_KNOWN = frozenset({_WEATHER_FALLBACK})

#: 【§318】「调用方没传」哨兵 —— **必须**与 ``None`` 区分开。``None`` 在这几个探测
#: 函数的入参语义里是「已探测过、结论是没有」，若与「没传」共用 ``None``，就会对着
#: 「模板没有天气表」这个常见形态白跑几遍全表枚举（read_only 工作簿每遍重解析 XML）。
_UNSET: Any = object()


def _score_all(wb: Any, scorer) -> list[tuple[str, int]]:
    """对所有表打分，返回 [(name, score), ...]（保持原表序）。"""
    pairs: list[tuple[str, int]] = []
    for name, ws in _iter_sheets(wb):
        try:
            pairs.append((name, int(scorer(ws) or 0)))
        except Exception:
            pairs.append((name, 0))
    return pairs


def score_sheets(wb: Any,
                 failed_out: list[str] | None = None) -> dict[str, list[tuple[str, int]]]:
    """一次枚举给所有表**同时**打两类指纹分（§316）。

    此前 ``detect_config_sheet`` + ``recognition_warnings`` 会把同一工作簿
    全表枚举/打分 3 遍（config 2 + weather 1），config_io 读/存配置各付一次。
    本函数把两类打分合进一次 ``_iter_sheets`` 遍历；返回值与分别调用
    ``_score_all(wb, _config_hits)`` / ``_score_all(wb, _weather_hits)``
    逐项相等（逐表异常一律记 0，与 ``_score_all`` 同口径）。

    ⚠ **不缓存 wb**：分数只是本次调用的快照，工作簿在 WPS 里是可变的；
    复用窗口由调用方在一次读/存动作内自行决定，绝不跨请求持有。

    ``failed_out`` 可选（§337）：本函数为保住「一张表读不出来不连累整本」而逐表吞
    异常记 0，但**「读不出来」与「命中 0」是两件事**。调用方若要把快照交给
    ``detect_data_sheets(scores=...)`` 省掉一次全表实算，就必须同时知道哪些表没读成，
    否则它们会被当成普通数据表（「没验」被渲染成「满足」）。传 list 进来即按表序
    append 表名（两次打分任一抛错即算）；不传时行为与返回值**逐字不变**。
    """
    cfg: list[tuple[str, int]] = []
    wx: list[tuple[str, int]] = []
    for name, ws in _iter_sheets(wb):
        _bad = False
        try:
            cfg.append((name, int(_config_hits(ws) or 0)))
        except Exception:
            cfg.append((name, 0))
            _bad = True
        try:
            wx.append((name, int(_weather_hits(ws) or 0)))
        except Exception:
            wx.append((name, 0))
            _bad = True
        if _bad and failed_out is not None:
            failed_out.append(name)
    return {"config": cfg, "weather": wx}


def _pick(pairs: list[tuple[str, int]], known, min_hits: int = 2):
    """确定性选优：已知常量名 > 命中数高 > 原表序（sorted 稳定，表序兜底）。

    返回 (chosen_or_None, candidates_sorted)。candidates_sorted 为命中 ≥min_hits
    的全部候选，按优先级降序；长度 >1 即存在歧义，调用方应告警。
    """
    cands = [(n, h) for (n, h) in pairs if h >= min_hits]
    # 排序键：(已知名权重, -命中数)；ties 保持原表序（sorted 稳定）
    cands_sorted = sorted(cands, key=lambda p: (0 if p[0] in known else 1, -p[1]))
    chosen = cands_sorted[0][0] if cands_sorted else None
    return chosen, cands_sorted


# ----------------------------- 顶层探测 API -----------------------------

def detect_config_sheet(wb: Any, scores: dict[str, list[tuple[str, int]]] | None = None) -> str | None:
    """返回配置表名（内容探测优先；命中不足则回退常量名；再回退 None）。

    ``scores`` 可选：由调用方先跑一次 :func:`score_sheets` 再传入，省掉重复
    全表打分；**不传时逐字走原路径**，既有调用方无需改动。
    """
    chosen, _ = detect_config_sheet_candidates(wb, scores=scores)
    if chosen is not None:
        return chosen
    names = _names_from_scores(scores) if scores is not None else _all_names(wb)
    if CONFIG_SHEET in names:
        return CONFIG_SHEET
    return None


def detect_config_sheet_candidates(
    wb: Any, scores: dict[str, list[tuple[str, int]]] | None = None,
) -> tuple[str | None, list[tuple[str, int]]]:
    """返回 (选定配置表名, 候选清单[(name,hits)...]按优先级降序)。

    候选清单长度 >1 表示多张表同时命中配置签名（歧义），调用方应告警。
    ``scores`` 由调用方一次遍历后传入，不传时自行全表打分。
    """
    pairs = scores["config"] if scores is not None else _score_all(wb, _config_hits)
    return _pick(pairs, _CONFIG_KNOWN, 2)


def detect_weather_sheet(wb: Any, scores: dict[str, list[tuple[str, int]]] | None = None) -> str | None:
    """返回天气表名（内容探测优先；命中不足则回退默认名；再回退 None）。"""
    chosen, _ = detect_weather_sheet_candidates(wb, scores=scores)
    if chosen is not None:
        return chosen
    names = _names_from_scores(scores) if scores is not None else _all_names(wb)
    if _WEATHER_FALLBACK in names:
        return _WEATHER_FALLBACK
    return None


def detect_weather_sheet_candidates(
    wb: Any, scores: dict[str, list[tuple[str, int]]] | None = None,
) -> tuple[str | None, list[tuple[str, int]]]:
    """返回 (选定天气表名, 候选清单[(name,hits)...]按优先级降序)。"""
    pairs = scores["weather"] if scores is not None else _score_all(wb, _weather_hits)
    return _pick(pairs, _WEATHER_KNOWN, 2)


def recognition_warnings(
    wb: Any, scores: dict[str, list[tuple[str, int]]] | None = None,
) -> list[str]:
    """歧义告警：当配置表/天气表存在多张指纹命中的候选时，返回人话告警列表。

    数据完整性关键：用户若复制配置表做备份或误建两张结构相同的表，
    工具会确定性选优（已知名 > 命中高 > 表序），但必须明示，避免静默写入错误位置。
    ``scores`` 由调用方一次遍历后传入，不传时逐字走原路径。
    """
    msgs: list[str] = []
    cfg_chosen, cfg_cands = detect_config_sheet_candidates(wb, scores=scores)
    if len(cfg_cands) > 1:
        names = "、".join(n for n, _ in cfg_cands)
        msgs.append(
            "配置表指纹歧义：检测到 %d 张结构相同的表 [%s]，已选用「%s」。"
            "请检查是否误复制/新建了配置表，避免数据写入错误位置。" % (len(cfg_cands), names, cfg_chosen))
    wx_chosen, wx_cands = detect_weather_sheet_candidates(wb, scores=scores)
    if len(wx_cands) > 1:
        names = "、".join(n for n, _ in wx_cands)
        msgs.append(
            "天气表指纹歧义：检测到 %d 张结构相同的表 [%s]，已选用「%s」。"
            "请检查是否误复制了天气表。" % (len(wx_cands), names, wx_chosen))
    return msgs


def detect_data_sheets(wb: Any,
                       cfg_name: Any = _UNSET,
                       weather_name: Any = _UNSET,
                       scores: dict[str, list[tuple[str, int]]] | None = None,
                       failed: set[str] | None = None) -> list[str]:
    """返回需参与的数据表清单：排除配置表 + 天气表 + 下划线前缀辅助表。

    内容兜底：即使副本表名不以下划线/已知名开头（如用户复制配置表得到的
    「配置表副本」），也按内容指纹排除，避免误当作监测数据表写入。与宏侧
    MF_IsAuxSheet 行为对齐。

    ⚠ 【§318】``_UNSET`` 与 ``None`` 是**两种意思**，不可混用：``None`` = 调用方
    已探测过、结论是「没有」⇒ **不得再探测一遍**；只有不传（``_UNSET``）才自行探测。
    此前两者共用 ``None`` ⇒「模板没有天气表」这个常见形态会白跑 3 遍全表枚举
    （read_only 工作簿每遍都要重新解析该表 XML，实测单次 ``_config_hits`` ≈44ms）。

    ⚠ 【§337】``scores`` / ``failed`` 可选：调用方若已跑过 :func:`score_sheets`，
    把快照与「打分失败的表名」一起传进来即可省掉**一次全表实算**（实测 10 表真模板
    占 _read_recognition 全程 48%、≈303ms）。语义**必须**逐字保住：``failed`` 里的表
    仍要**抛错**而不是当普通数据表 —— 否则「读不出来」会被渲染成「这是一张正常数据表」
    （``build_view`` 正是靠这个异常标「未验证」）。不传 ``scores`` 时逐字走原路径。
    """
    if cfg_name is _UNSET:
        cfg_name = detect_config_sheet(wb, scores=scores)
    if weather_name is _UNSET:
        weather_name = detect_weather_sheet(wb, scores=scores)
    cfg_by_name: dict[str, int] = {}
    wx_by_name: dict[str, int] = {}
    if scores is not None and failed is not None:
        cfg_by_name = {n: int(v or 0) for n, v in scores["config"]}
        wx_by_name = {n: int(v or 0) for n, v in scores["weather"]}
    elif scores is not None:
        # fail-closed：给了分数快照却**没**说清哪些表打分时抛过错 ⇒ 不敢用。
        # scores 里那些表记的是 0（与「命中 0」同形），照用就会把「没验过」渲染成
        # 「这是一张正常数据表」—— 本仓头号形态。回落实算，宁可慢一次。
        scores = None
    out = []
    for name, ws in _iter_sheets(wb):
        if name.startswith("_"):
            continue
        if cfg_name is not None and name == cfg_name:
            continue
        if weather_name is not None and name == weather_name:
            continue
        if scores is not None:
            # 走到这里 failed 必然非 None（上面 fail-closed 已把「scores 有、failed 无」
            # 的情形置回 scores=None）；显式判一次是为了让类型窄化成立，不是死分支。
            if failed is not None and name in failed:
                # 打分时抛过错 ⇒ 这张表**没验过**，不得当成普通数据表静默放行
                raise RuntimeError(
                    "读取工作表 %r 的指纹失败（打分时抛错）⇒ 未能判定它是否数据表" % (name,))
            if (cfg_by_name.get(name, 0) >= _MIN_HITS
                    or wx_by_name.get(name, 0) >= _MIN_HITS):
                continue
        elif _is_config_sheet(ws) or _is_weather_sheet(ws):
            continue
        out.append(name)
    return out


def _zero_arg_funcs(bin_text: str) -> set[str]:
    """返回宏中所有**零参**函数名（`(`` 内为空）的集合。

    【2026-10-14 新增 · O3 修复核心判据】``app.Run`` 只能调用零参函数：
    带参的内部 API（如 ``MF_AddColumnsToSheets(sheetList, label)``）被
    ``app.Run`` 调用时**静默无效**——不抛异常、不报错。
    真机实测对照（2026-10-14 独立复测轮 · 完整取证已入库，见
    ``docs/reports/真机取证结论入库_20261028.md`` §二）：
        · ``一键合并执行()``        零参 → 正常执行，10/10 表全部追加；
        · ``MF_AddColumnsToSheets(sheetList, label)`` 带参 → 静默无效，
          0/10 表零产出，但 ``macro_ok=True`` / ``saved_ok=True``。
    故判据取「零参」而非维护函数名单：实施前先在真机**枚举 137 个函数签名**做对照，
    确认约束就是「``app.Run`` 只能调零参函数」⇒ 与真实约束一致，
    模板增删函数时无需同步维护名单（名单制正是本缺陷的成因形态）。
    """
    return {name for name, params in re.findall(
        r"function\s+([A-Za-z_一-龥][A-Za-z0-9_一-龥]*)\s*\(([^)]*)\)", bin_text)
        if not params.strip()}


def _has_defined_func(bin_text: str, name: str) -> bool:
    """宏中是否**定义**了名为 name 的函数（不限参数）。"""
    return re.search(
        r"function\s+%s\s*\(" % re.escape(name), bin_text) is not None


def resolve_run_macro(bin_text: str, preferred: str = MACRO_DEFAULT) -> str:
    """从解码后的 JSA 文本解析实际应调用的执行宏名。

    - 若 preferred（默认 一键合并执行）在宏中**零参**定义，优先用之（兼容未改名）；
    - 否则按指纹探测一个「一键…」命名的**零参**入口宏；
    - 兜底返回 preferred（调用时由 run_macro_robust 多变体重试，行为不变）。

    【2026-10-14 修复 · O3】原实现只判 ``f"function {preferred}(" in bin_text``，
    **不看参数表**⇒ 传内部 API 名（如 ``MF_AddColumnsToSheets``）会被静默
    判定为"可用"并原样返回；``app.Run`` 对带参函数静默无效，于是
    ``macro_ok=True`` 而实际零产出（真机 0/10 表）。现要求零参。
    判别力：传入带参的内部 API 名必须不再被原样放行 ——
    见 tests/test_resolve_macro_entry.py。
    """
    if preferred and preferred in _zero_arg_funcs(bin_text):
        return preferred
    # preferred 带参（内部 API）或未定义：只在**零参**函数里找「一键…」入口。
    zero = _zero_arg_funcs(bin_text)
    m = re.search(r"function\s+(一键\S+?)\s*\(\s*\)", bin_text)
    if m and m.group(1) in zero:
        return m.group(1)
    return preferred


def _read_bin_text(path: str) -> str:
    """从 xlsm 抽取并解码 JDEData.bin 文本（仅用于宏名探测；失败返回空串）。"""
    try:
        import html as _html
        import zipfile
        with zipfile.ZipFile(path) as z:
            if "xl/JDEData.bin" not in z.namelist():
                return ""
            raw = z.read("xl/JDEData.bin")
        text = raw.decode("utf-8", "ignore")
        # 与 macro_patch 同理：html 是标准库、unescape 接受任意 str，失败即退化
        # 为「保持实体态」；调用方拿到的是残缺文本 → 宏名探测**判不出来**（返回
        # None / 空集，走既有回退），不会误判成「宏在」，故无需留痕。
        with contextlib.suppress(Exception):
            text = _html.unescape(text)
        return text
    except Exception:
        return ""


def is_runnable_macro(path: str, name: str) -> bool:
    """模板中 ``name`` 是否为**可编程入口**（零参函数）。

    【2026-10-14 · O3】供 run_core 在启动 WPS **之前**做硬校验：
    ``app.Run`` 只能调用零参函数；带参内部 API 被调用时静默无效
    （真机实测：macro_ok=True 但 10/10 表零产出）。

    与 ``resolve_run_macro`` 的区别：那个负责"选哪个宏"，这个负责
    "选出来的到底能不能被 Run 调用"——两者都要求零参，故实现同源。
    宏读取失败时**放行**（返回 True）：读不出文本不等于宏不可用，
    真正的硬闸是 K12 ``check_macro_lost``（缺 JDEData.bin 才拦）。
    """
    if not name:
        return False
    try:
        text = _read_bin_text(path)
    except Exception:
        return True                      # 读不出文本不作为拒绝依据（见 docstring）
    if not text:
        return True
    return name in _zero_arg_funcs(text)


def resolve_run_macro_from_file(path: str, preferred: str = MACRO_DEFAULT) -> str:
    """从模板文件探测执行宏名（便捷封装）。"""
    return resolve_run_macro(_read_bin_text(path), preferred)


# ---------------------------------------------------------------------------
# 【2026-09-02 · K12】运行前 JSA 宏存在性硬校验
#
# 背景（对应开发日志 §14.5 遗留风险）：模板宏是 WPS 专有 JSA（存于
# ``xl/JDEData.bin``）。用 Microsoft Excel 打开并另存该 xlsm 会**静默剥离**
# JDEData.bin（Excel 只认 VBA，不认 JSA）。此后模板看起来完好、照常能打开，
# 但一切依赖宏的操作都会失败。
#
# 此前的实际表现（缺口）：``_read_bin_text`` 在宏丢失时**静默返回空串**，
# ``resolve_run_macro`` 于是兜底返回 ``MACRO_DEFAULT``。run_core 因此完全不
# 察觉，照常启动 WPS、打开工作簿、调用一个不存在的宏，最后在 run_macro_robust
# 重试一圈后失败 —— 用户看到的是一个与「宏丢失」毫无关系的报错，无从自行定位。
#
# 修法：在 run_core 入口（**启动 WPS 之前**）加前置校验，宏丢失即快速失败并
# 给出可执行指引。放在 start_app 之前还顺带避免白启动一个 WPS 进程。
#
# 防误报的关键设计：**只在能确证这是一份 xlsm 时才下断言**。
#   · 非 zip / 解包失败 / 不具 OOXML 工作簿结构 → 返回 None（放行）
#     —— 下游自然会因「打不开」报错；单元测试的 4 字节占位文件即属此列；
#   · 确为 xlsm 却缺 xl/JDEData.bin → 返回归因字符串（阻断）。
# 这条边界正是 §14.5 当初顾虑「拦截成本高且易误报」的化解点：宁可放过无法
# 确证的文件、交给下游自然报错，也绝不对可疑文件误下「宏已丢失」的结论。
# ---------------------------------------------------------------------------
_OOXML_WORKBOOK_PART = "xl/workbook.xml"
_BIN_MACRO = "xl/JDEData.bin"

MACRO_LOST_HINT = (
    "模板的 WPS 宏（JSA）已丢失，无法执行数据追加。"
    "最常见原因：用 Microsoft Excel 打开并保存过该 .xlsm —— Excel 只支持 VBA，"
    "会静默丢弃 WPS 专有的宏（xl/JDEData.bin）。"
    "处理办法：改用未被 Excel 保存过的模板副本，且今后只用 WPS 表格打开该文件。"
)


def check_macro_lost(path: str) -> str | None:
    """判定 xlsm 的 JSA 宏是否已丢失。

    返回 None = 无需阻断（文件不存在 / 非合法 xlsm / 宏健在）；
    返回非空字符串 = 确证宏已丢失，内容为面向用户的归因与处理指引。
    """
    if not path or not os.path.exists(path):
        return None
    try:
        import zipfile
        with zipfile.ZipFile(path) as z:
            names = z.namelist()
    except Exception:
        # 不是合法 zip（含测试用的占位文件）：无法确证，放行交给下游报错
        return None
    # 不具 OOXML 工作簿结构，同样无法确证
    if _OOXML_WORKBOOK_PART not in names:
        return None
    if _BIN_MACRO in names:
        return None
    return MACRO_LOST_HINT


# ---------------------------------------------------------------------------
# 【2026-09-06 审查 P0-5】日期时区修复（TZFIX）标记检测
#
# 逐轮同日期的根因（docs/_根因分析报告_逐轮同日期.html）：旧版宏把日期表头
# 写成 raw jsDate，WPS 按 UTC 存成「前一天 16:00」序列号 → 回读变昨天 →
# 每轮追加在同一列。修复（[TZFIX-BATCH-V1]）只存在于**打补丁后的模板**；
# 仓库源码有修复 ≠ 用户的汇总表打过补丁。运行前探测标记并告警，可把
# 「用户侧模板未重新打补丁」这一部署层风险提前暴露。
# ---------------------------------------------------------------------------

_TZFIX_MARKER = "[TZFIX-BATCH-V1]"

# 【E08 · 2026-10-14】单列路径 TZFIX 的形态判据（与 template_patch._step_12_block_hdr
# 的 A0 段替换目标一致）：批量标记在 + 序列号函数已定义 + 单列表头确实写序列号，
# 三者齐备才算「 TZFIX 完整」。仅有标记 = 用旧版补丁打的（2026-10-14 前），单趟
# 路径仍写 raw jsDate → 表头被按 UTC 存成「前一天 16:00」→ 支撑轴力等表 #DIV/0!。
_TZFIX_SINGLE_HEADER = "hdrCell.Value2 = _mfDateToSerial(date);"
_TZFIX_SERIAL_FN = "function _mfDateToSerial("

TZFIX_MISSING_HINT = (
    f"汇总表内嵌宏未检出日期时区修复标记（{_TZFIX_MARKER}）：这可能是一份尚未打补丁的旧模板，"
    "追加时日期表头会被写错（曾导致「逐轮都写进同一列」的缺陷）。"
    "请先用本工具的「修复模板宏」功能（或最新补丁流程）更新模板宏后再运行。"
)

TZFIX_INCOMPLETE_HINT = (
    "汇总表内嵌宏检出了日期时区修复标记，但**单趟路径**的表头仍写 raw 日期"
    "（2026-10-14 E08：旧版补丁只修了逐轮/批量路径，单趟路径漏修 ⇒ 单趟追加的"
    "新表头日期被按 UTC 存成「前一天 16:00」，支撑轴力等表出现 #DIV/0!）。"
    "请重新执行一次「修复模板宏」即可自动补齐（重打幂等、自愈）。"
)


def check_tzfix_patch(path: str) -> str | None:
    """判定 xlsm 的 JSA 宏的 TZFIX 修复是否**完整**（E08 起为两级判定）。

    返回 None = 完整（标记在 + _mfDateToSerial 已定义 + 单列表头确实写序列号），
    或无法确证（文件不存在/宏文本读不到——宏丢失由 check_macro_lost 单独确证，
    此处不重复报错）；
    返回非空字符串 = 宏健在但 TZFIX 缺失/不完整，内容为面向用户的告警与指引
    （不阻断）。两级：
      · 无 [TZFIX-BATCH-V1] 标记 → TZFIX_MISSING_HINT（完全未打补丁的旧模板）；
      · 有标记但单列路径未归一   → TZFIX_INCOMPLETE_HINT（旧版补丁打的，E08）。
    """
    if not path or not os.path.exists(path):
        return None
    text = _read_bin_text(path)
    if not text:
        # 空文本有两种可能：宏丢失（K12 会另行阻断）或读取失败——都不在此下结论
        return None
    if _TZFIX_MARKER not in text:
        return TZFIX_MISSING_HINT
    if _TZFIX_SERIAL_FN not in text or _TZFIX_SINGLE_HEADER not in text:
        return TZFIX_INCOMPLETE_HINT
    return None


def check_macro_current(path: str) -> str | None:
    """判定 xlsm 的 JSA 宏是否**已是当前世代**（按 ``MACRO_PATCH_MARKERS`` 全清单）。

    为什么需要这个函数（2026-10-23 · F2）
    --------------------------------------
    ``check_tzfix_patch`` 只查 **TZFIX 三项**（``[TZFIX-BATCH-V1]`` /
    ``_mfDateToSerial`` / 单列表头写序列号）⇒ **查不到后来新增的标记**
    （如 ``[WEATHER-HISTORY-V1]`` 天气历史窗口）。

    后果（已发布的 v2026.10.23.0858 发布说明承诺与实现**不一致**）：
    发布说明写「宏会被自动重打补丁：老模板缺 ``[WEATHER-HISTORY-V1]`` ⇒ 自动重打」，
    而**运行路径从不调用**修补逻辑（只有手动「修补宏…」按钮会调）⇒
    老用户升级后跑**回填历史期**时，天气**仍是 N/A**，且界面**无任何提示**
    ⇒ 升级本身反而引入新坑。

    ⇒ 这里按**唯一权威源** ``common.MACRO_PATCH_MARKERS`` 全清单判一次，
    缺项会被运行前自检捕获并**自动重打**（幂等、自带写前备份）。

    :return: None = 已是当前世代（或无法确证）；非空 = 缺项清单（面向用户）
    """
    if not path or not os.path.exists(path):
        return None
    text = _read_bin_text(path)
    if not text:
        # 空文本：宏丢失（K12 另行阻断）或读取失败 ⇒ 都不在此下结论
        return None
    missing = [desc for token, desc in MACRO_PATCH_MARKERS if token not in text]
    if not missing:
        return None
    shown = missing[:3]
    more = "" if len(missing) <= 3 else "（另有 %d 项）" % (len(missing) - 3)
    return (
        "汇总表内嵌宏**不是当前世代**（缺 %d 项补丁标记%s）：%s。"
        "这可能是一份尚未重打补丁的旧模板 —— 部分功能（如回填历史期的天气）会**静默不生效**。"
        "请用本工具的「修补宏…」功能一键更新（幂等、重打前自动备份）后再运行。"
        % (len(missing), more, "、".join(shown)))


__all__ = [
    "_CONFIG_SIG",
    "_WEATHER_HDR",
    "_col_a_sig",
    "_config_hits",
    "_norm_com_block",
    "_read_com_block",
    "_weather_hits",
    "MACRO_LOST_HINT",
    "TZFIX_MISSING_HINT",
    "TZFIX_INCOMPLETE_HINT",
    "_is_config_sheet",
    "_is_weather_sheet",
    "_iter_sheets",
    "_make_cell_getter",
    "check_macro_current",
    "check_macro_lost",
    "check_tzfix_patch",
    "detect_config_sheet",
    "detect_config_sheet_candidates",
    "detect_data_sheets",
    "detect_weather_sheet",
    "detect_weather_sheet_candidates",
    "recognition_warnings",
    "resolve_run_macro",
    "resolve_run_macro_from_file",
]
