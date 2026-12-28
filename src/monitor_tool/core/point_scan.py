"""openpyxl 侧的「逐测点参数」扫描：给界面与命令行共用同一份实现。

分工（避免同一语义两处实现）：

* :mod:`monitor_tool.core.point_params` —— 纯语义：清单 / CSV 往返 / 校验，不依赖 openpyxl；
* 本模块 —— openpyxl 适配 + 整簿扫描（哪些表是数据表、每表怎么分组、表级参数是多少）。

⚠ ``tools/point_params_csv.py`` 与 Web 接口**都调这里**：第一版的快照适配器只在工具里，
接口要复用时很容易复制一份 ⇒ 改一处等于半修。现收口到本模块。
"""
from __future__ import annotations

import sys
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any

from monitor_tool.core.point_params import (
    PointKey,
    PointRow,
    PointSpec,
    iter_points,
    unit_for_kind,
)
from monitor_tool.core.sheet_profile import detect_sheet, normalize_date
from monitor_tool.utils.applog import app_logger


class OpenpyxlSnapshot:
    """把 openpyxl 工作表包成 :class:`SheetSnapshot`（1-based，与 WPS 一致）。"""

    def __init__(self, ws: Any) -> None:
        self._ws = ws
        self.max_row = int(ws.max_row or 0)
        self.max_col = int(ws.max_column or 0)
        self._merged: set[tuple[int, int]] = set()
        for rng in ws.merged_cells.ranges:
            for r in range(rng.min_row, rng.max_row + 1):
                for c in range(rng.min_col, rng.max_col + 1):
                    self._merged.add((r, c))

    def row_values(self, r: int) -> tuple[Any, ...]:
        """整行取值（1-based 行号，列从 1 起）。"""
        return tuple(self._ws.cell(r, c).value for c in range(1, self.max_col + 1))

    def value(self, r: int, c: int) -> Any:
        """单格取值；越界返 ``None``（不抛，调用方的匹配逻辑靠这个判断"没有"）。"""
        if r < 1 or c < 1 or r > self.max_row or c > self.max_col:
            return None
        return self._ws.cell(r, c).value

    def is_merged(self, r: int, c: int) -> bool:
        """该格是否落在合并区域内（块头/方向标签的识别依赖它）。"""
        return (r, c) in self._merged

    def merged_value(self, r: int, c: int) -> Any:
        """合并区的值（openpyxl 只在左上角存值，这里与 ``value`` 同口径）。"""
        return self.value(r, c)


#: 合并口径的判据：副键列表头含这些词 ⇒ 该表「同一测点由多行数据组成、共享一套设置」
_MERGE_HEADER_HINTS = ("深度",)


@dataclass(frozen=True)
class PointGroup:
    """界面/配置里的一行 = **一个测点**。

    ``merged`` 为真时该测点由多行数据组成（测斜类：一个孔 × N 个深度），
    **共享同一套参数**；写回 CSV 时展开成 N 行（同参数），A 层按行取值即命中。
    """

    key: PointKey
    rows: tuple[int, ...]
    sub_keys: tuple[str, ...]
    init_value: float | None = None

    @property
    def merged(self) -> bool:
        """是否由多行数据组成（共享设置）。"""
        return len(self.rows) > 1

    def label(self) -> str:
        """人读标签；合并组会标出「N 行数据共享」，避免用户以为漏了测点。"""
        if self.merged:
            return "%s（%d 行数据共享）" % (self.key.point_id, len(self.rows))
        return self.key.label()


def sub_key_header(profile: Any, snap: Any) -> str:
    """副键列的表头文字（没有副键列 ⇒ 空串）。"""
    col = int(getattr(profile, "secondary_key_col", 0) or 0)
    blocks = getattr(profile, "blocks", ()) or ()
    if col <= 0 or not blocks:
        return ""
    hr = int(getattr(blocks[0], "header_row", 1) or 1)
    v = snap.value(hr, col)
    return "" if v is None else str(v).strip()


def should_merge_by_point(profile: Any, snap: Any) -> bool:
    """该表是否「一个点号多行数据共享一套设置」（测斜类）。

    判据 = **副键列的表头文字含「深度」**，**不看表名**：表名用户可改
    （「墙身测斜」「测斜」「深层水平位移」都可能），而"深度"是这类数据的物理属性 ——
    一个孔沿深度有几十个测点，报警针对**该孔的最大位移**，逐深度各设一条限差没有
    工程含义。水压力的副键是「埋深」，逐埋深是**不同传感器**，故不合并
    （实测 7 个点 × 8 个埋深）。
    """
    return any(h in sub_key_header(profile, snap) for h in _MERGE_HEADER_HINTS)


def group_points(rows: Iterable[PointRow], *, merge: bool) -> list[PointGroup]:
    """按「测点」聚合清单行（``merge=False`` ⇒ 每行一组，与 CSV 口径一致）。"""
    items = list(rows)
    if not merge:
        return [PointGroup(key=r.key, rows=(r.key.row,),
                           sub_keys=(r.key.sub_key,), init_value=r.init_value)
                for r in items]
    order: list[tuple[int, str]] = []
    buckets: dict[tuple[int, str], list[PointRow]] = {}
    for r in items:
        k = (r.key.block, r.key.point_id)
        if k not in buckets:
            buckets[k] = []
            order.append(k)
        buckets[k].append(r)
    return [PointGroup(key=buckets[k][0].key,
                       rows=tuple(r.key.row for r in buckets[k]),
                       sub_keys=tuple(r.key.sub_key for r in buckets[k]),
                       init_value=buckets[k][0].init_value)
            for k in order]


def expand_group_specs(groups: Sequence[PointGroup],
                       specs: Mapping[tuple[int, str], PointSpec]) -> dict[PointKey, PointSpec]:
    """把「按测点」的设置展开成「按行」的 CSV 条目（测斜 65 行写同一套参数）。

    ``specs`` 的键是 ``(块, 点号)``。空 spec 不展开（= 该点沿用表级）。
    """
    out: dict[PointKey, PointSpec] = {}
    for g in groups:
        spec = specs.get((g.key.block, g.key.point_id))
        if spec is None or spec.is_empty():
            continue
        for row in g.rows:
            out[PointKey(sheet=g.key.sheet, block=g.key.block, row=row,
                         point_id=g.key.point_id, sub_key="")] = spec
    return out


@dataclass(frozen=True)
class SheetPoints:
    """一张数据表的扫描结果：怎么分组 + 每个测点有哪些数据行 + 表级默认参数。"""

    name: str
    family: str
    merge: bool
    sub_key_header: str
    unit: str
    groups: tuple[PointGroup, ...]
    sheet_params: dict[str, float | None] = field(default_factory=dict)
    point_rows: tuple[PointRow, ...] = ()

    def row_count(self) -> int:
        """该表参与参数配置的**数据行**总数（合并组会大于组数）。"""
        return len(self.point_rows)


def sheet_kinds(wb: Any) -> dict[str, str]:
    """``{表名: kind}``（``let`` / ``block`` / ``inline``）；拿不到只影响单位提示。"""
    from monitor_tool.core.random_inject import _iter_random_targets

    out: dict[str, str] = {}
    try:
        for name, spec in _iter_random_targets(wb):
            out[name] = str(spec.get("kind") or "")
    except Exception as exc:                       # noqa: BLE001 - 只影响单位列
        sys.stderr.write("⚠ 读不到各表随机写法（%r）⇒ 单位列留空\n" % (exc,))
    return out


def sheet_level_params(wb: Any, formula_wb: Any = None) -> dict[str, dict[str, float | None]]:
    """``{表名: {noise_min, noise_max, alarm, step}}`` —— 表级参数，界面作为"默认值"展示。

    两个来源互补：参数格（block 表）走 ``_read_random_values``；**LET 表把参数写死在公式
    字面量里**，没有参数格，只能从 ``formula_wb``（``data_only=False``）读，见 ``let_params``。
    读不到 ⇒ 留空（界面显示「留空即沿用」而不是 0，0 会被误当成真实默认值）。
    """
    from monitor_tool.core.random_inject import _read_random_values

    try:
        raw = _read_random_values(wb) or {}
    except Exception as exc:                       # noqa: BLE001
        app_logger.warning("⚠ 读不到表级随机参数（%r）⇒ 默认列留空" % (exc,),
                          extra={"stream": "stderr"})
        raw = {}
    out: dict[str, dict[str, float | None]] = {
        name: {"noise_min": toks.get("NoiseMin"), "noise_max": toks.get("NoiseMax")}
        for name, toks in raw.items()}
    if formula_wb is not None:
        from monitor_tool.core.let_params import read_let_spec

        for name in wb.sheetnames:
            if name not in formula_wb.sheetnames:
                continue
            got = read_let_spec(formula_wb[name])
            if not got:
                continue
            cur = out.get(name, {})
            out[name] = {
                "noise_min": cur.get("noise_min") if cur.get("noise_min") is not None
                             else got.get("noise_min"),
                "noise_max": cur.get("noise_max") if cur.get("noise_max") is not None
                             else got.get("noise_max"),
                "alarm": got.get("alarm"),
                "step": got.get("step"),
            }
    return out


def scan(wb: Any, *, only: Any = None, min_rows: int = 2,
         formula_wb: Any = None) -> tuple[SheetPoints, ...]:
    """扫全簿 → 每张数据表一条 :class:`SheetPoints`。

    ⚠ 数据表集合必须复用 ``template_recog.detect_data_sheets``：实测模板里
      ``_WeatherConfig`` 也有 18 行"像点号"的内容，只按"有没有点号列"筛会把它当成
      第 11 张数据表（446 vs 428），随后用户就会给天气配置设"报警线"。
    ``only`` 给定时只扫这些表（按给定顺序），用于"只看某一页"的场景。
    """
    from monitor_tool.core.template_recog import detect_data_sheets

    names = list(only) if only is not None else list(detect_data_sheets(wb))
    kinds = sheet_kinds(wb)
    params = sheet_level_params(wb, formula_wb)
    let_units: dict[str, str] = {}
    if formula_wb is not None:
        from monitor_tool.core.let_params import unit_of_let

        let_units = {n: unit_of_let(formula_wb[n]) for n in names
                     if n in formula_wb.sheetnames}
    out: list[SheetPoints] = []
    for name in names:
        if name not in wb.sheetnames:
            continue
        ws = wb[name]
        snap = OpenpyxlSnapshot(ws)
        try:
            profile = detect_sheet(snap)
        except Exception as exc:                   # noqa: BLE001 - 单表失败不连累其它表
            sys.stderr.write("⚠ %s：画像失败（%r），跳过\n" % (name, exc))
            continue
        hdr = sub_key_header(profile, snap)
        rows = iter_points(name, profile, snap)
        if hdr and normalize_date(hdr) is not None:
            # 副键列其实是**日期列**（画像把日期列当副键）⇒ 按「无副键」处理，见函数注释
            rows = [replace(r, key=replace(r.key, sub_key="")) for r in rows]
            hdr = ""
        if len(rows) < min_rows:
            continue
        merge = should_merge_by_point(profile, snap) and bool(hdr)
        out.append(SheetPoints(
            name=name,
            family=str(getattr(profile, "family", "") or ""),
            merge=merge,
            sub_key_header=hdr,
            unit=unit_for_kind(kinds.get(name, "")) or let_units.get(name, ""),
            groups=tuple(group_points(rows, merge=merge)),
            sheet_params=params.get(name, {}),
            point_rows=tuple(rows),
        ))
    return tuple(out)


# 说明：副键列可能是画像误判出来的**日期列**（实测「立柱水平位移」的
# `secondary_key_col` 指向日期列 ⇒ 界面副键栏会显示 `2020-08-06 00:00:00`，
# 用户无法据此区分测点，还会以为同一测点有几十个"日期子测点"）。
# 判据 = 副键列的表头文字能解成日期；处置 = **只在展示层当作无副键**，
# 不动 `sheet_profile` 的识别结果（它与宏 ``MF_DetectSheet`` 的 12 个字段一一对应，
# 改识别口径要同步宏，风险与本功能不成比例）。

#: 整簿扫描缓存：`(模板路径, mtime_ns, sheets)`。切页/保存都会重入，不该每次重扫 10 张表。
#: 键里带**纳秒 mtime**：用户在 WPS 里改了模板并存盘，下一次请求必须重扫 —— 否则界面会
#: 拿着旧行号继续给测点套参数（数据看着正常、其实是错的）。
_SCAN_CACHE: list[tuple[str, int, tuple[SheetPoints, ...]]] = []


def scan_cached(path: str) -> tuple[SheetPoints, ...]:
    """打开模板并扫描，按 ``(路径, mtime_ns)`` 缓存。缓存与失效都在**扫描层**，
    HTTP 层不该自己揣着一份 openpyxl 细节（两处实现必然漂移）。
    """
    import os

    try:
        stamp = os.stat(path).st_mtime_ns
    except OSError:
        stamp = -1
    if _SCAN_CACHE and _SCAN_CACHE[0][0] == path and _SCAN_CACHE[0][1] == stamp:
        return _SCAN_CACHE[0][2]

    import openpyxl

    wb = openpyxl.load_workbook(path, data_only=True)
    wb_f = openpyxl.load_workbook(path, data_only=False)
    try:
        sheets = scan(wb, formula_wb=wb_f)
    finally:
        for book in (wb, wb_f):
            try:
                book.close()
            except Exception:                 # noqa: BLE001, S110 - 关不掉不影响结果
                pass
    _SCAN_CACHE[:] = [(path, stamp, sheets)]
    return sheets

