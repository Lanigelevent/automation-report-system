# -*- coding: utf-8 -*-
"""逐测点参数：测点识别 / CSV 往返 / 配错即拒（2026-11-10 §295）。

## 为什么需要

现有随机参数与限差都是**表级**（每张表一套 ``NoiseMin/NoiseMax/MaxDeviation/…``），
而用户模板里一张表有几十个测点 —— 实测 305 个点：地表垂直位移 48、墙身测斜 65、
水压力 56、立柱垂直位移 44 … 不同测点的量级与允许偏差本来就不同，用一套表级参数
必然"要么太松、要么把别的点压死"。

## 测点标识 =(表, 块, 点号, 副键)

⚠ **只用点号不够**（实测）：墙身测斜 65 个数据行只有 **1 个**点号（区分靠"深度"），
水压力 56 行只有 **7 个**点号（区分靠"埋深"）⇒ 必须带副键才唯一（去重后 305 个）。

块与点号列/副键列的判定**全部复用** :func:`monitor_tool.core.sheet_profile.detect_sheet`
—— 本模块**不另立一套块识别**（同语义两处实现 = 修一处即半修，见 ADR-6）。

## CSV 的口径

* 首行表头固定（见 :data:`CSV_HEADER`），列序不可变；
* **空单元格 = 不覆盖**（沿用表级参数）—— 这是回退能力，不是缺省填充；
* 单位随表：位移类 ``mm``、测斜 ``mm/m``、频率类 ``Hz``（与 ``_KIND_UNIT`` 同源）；
* 配错**抛 :class:`PointParamsError`**（``RuntimeError`` 子类）：这些参数直接决定
  生成的数据，静默跳过比不配更危险。

本模块**纯函数**：不碰 COM、不读写盘、不持全局状态 ⇒ 可离线穷举单测。
"""

from __future__ import annotations

import csv
import io
import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

# ⚠ 只做**类型注解**用（本模块不依赖 sheet_profile 的运行时行为）。
# 必须放 TYPE_CHECKING：`point_params` 被 `point_effect` 导入，而 `sheet_profile`
# 又导入 `sampling_wiring`（它导入 `point_effect`）⇒ 模块级导入会成环
# （2026-11-10 实测：后端契约收集从 776 掉到 173，被 _verify_doc_meta 抓到）。
if TYPE_CHECKING:  # pragma: no cover - 仅类型期
    from monitor_tool.core.sheet_profile import SheetProfile, SheetSnapshot

#: CSV 表头（**列序不可变**：解析按列名取，但导出必须按这个顺序）
CSV_HEADER: tuple[str, ...] = (
    "表", "块", "行", "点号", "副键",
    "噪声下限", "噪声上限", "报警线", "修正步长", "单位",
)

#: 可覆盖的参数键 → CSV 列名
_FIELD_COLUMNS: dict[str, str] = {
    "noise_min": "噪声下限",
    "noise_max": "噪声上限",
    "alarm": "报警线",
    "step": "修正步长",
}

#: 各表族的参数单位（与 ``constants._KIND_UNIT`` 同口径，只用于导出时的提示列）
_UNIT_BY_FAMILY: dict[str, str] = {
    "let": "mm",
    "block": "mm/m",
    "inline": "（叠加基准值）",
}

#: 数据行的点号列里不该当成测点的取值
_NOT_A_POINT = ("点号", "监测点号")


class PointParamsError(RuntimeError):
    """逐测点参数不可用（**必须中止并说明**，不得静默跳过）。

    基类取 ``RuntimeError`` 而非 ``ValueError``：后者有大量泛化处理器，
    会把"配置写错"当成"某个值不对，继续跑"。
    """


@dataclass(frozen=True)
class PointKey:
    """一个测点的唯一标识。``row`` 是**工作表行号**（1-based，用于回写定位）。"""

    sheet: str
    block: int
    row: int
    point_id: str
    sub_key: str = ""

    def label(self) -> str:
        """人读标签：``表/点号[副键]``（日志与报错里统一用这个）。"""
        if self.sub_key:
            return "%s/%s[%s]" % (self.sheet, self.point_id, self.sub_key)
        return "%s/%s" % (self.sheet, self.point_id)


@dataclass(frozen=True)
class PointSpec:
    """一个测点的参数覆盖。``None`` = **不覆盖**（沿用表级）。"""

    noise_min: float | None = None
    noise_max: float | None = None
    alarm: float | None = None
    step: float | None = None

    def is_empty(self) -> bool:
        """四个参数是否**全部未填**（全空 = 该点沿用表级参数，不算配置项）。"""
        return all(getattr(self, k) is None for k in _FIELD_COLUMNS)


@dataclass(frozen=True)
class PointRow:
    """清单里的一行：测点标识 + 该点当前值 + 表级参数（导出时填进默认列）。"""

    key: PointKey
    init_value: float | None = None
    sheet_params: Mapping[str, float] = field(default_factory=dict)


def _as_number(v: Any) -> float | None:
    """空 ⇒ None；数值 ⇒ float；其余（含 bool/文本）⇒ None（由调用方判"填了但不是数"）。"""
    if v is None or (isinstance(v, str) and not v.strip()):
        return None
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        f = float(v)
        return f if math.isfinite(f) else None
    try:
        f = float(str(v).strip())
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _init_col(snap: SheetSnapshot, header_row: int, max_col: int) -> int:
    """按表头文字找「初始值」列（各表位置不同：col2 / col3 / col4 都有）。

    ⚠ **不按 ``点号列 − 1`` 猜**：实测 支撑轴力 是 点号/应力编号/初始值（col3）、
      水压力 是 点号/埋深/编号/初始频率（col4）⇒ 猜必错，且错了会把"编号"当初始值。
      找不到 ⇒ 返回 0（该字段就不填，绝不猜）。
    """
    hr = int(header_row or 0)
    if hr <= 0:
        return 0
    for c in range(1, int(max_col) + 1):
        v = snap.value(hr, c)
        if isinstance(v, str) and "初始" in v:
            return c
    return 0


def iter_points(sheet: str, profile: SheetProfile, snap: SheetSnapshot) -> list[PointRow]:
    """枚举一张表的全部测点（按块、块内按行号）。

    判据（与宏 ``MF_DetectSheet`` 的块口径一致，**不新立规则**）：
      * 行范围取 ``profile.blocks`` 的 ``first_row..last_row``；
      * 点号列 = ``profile.point_id_col``，空/表头/方向标签行不算测点；
      * 副键列 = ``profile.secondary_key_col``（0 表示该表没有副键）。

    ⚠ 同一 ``(块, 行)`` 只会出现一次；**同一 ``点号`` 可能出现多次**（测斜/水压力），
      这是正常的 —— 它们靠副键区分，不是重复数据。
    """
    out: list[PointRow] = []
    pid_col = int(getattr(profile, "point_id_col", 0) or 0)
    if pid_col <= 0:
        return out
    sub_col = int(getattr(profile, "secondary_key_col", 0) or 0)
    for block in getattr(profile, "blocks", ()) or ():
        init_col = _init_col(snap, getattr(block, "header_row", 0),
                             getattr(profile, "max_col", snap.max_col))
        for r in range(int(block.first_row), int(block.last_row) + 1):
            raw = snap.value(r, pid_col)
            pid = str(raw).strip() if isinstance(raw, str) else (
                "" if raw is None else str(raw).strip())
            if not pid or pid in _NOT_A_POINT or pid.endswith("方向"):
                continue
            sub = ""
            if sub_col > 0:
                sv = snap.value(r, sub_col)
                sub = "" if sv is None else str(sv).strip()
            init = _as_number(snap.value(r, init_col)) if init_col else None
            out.append(PointRow(key=PointKey(sheet=sheet, block=int(block.index),
                                             row=r, point_id=pid, sub_key=sub),
                                init_value=init))
    return out


def unit_for_kind(kind: str) -> str:
    """表族 → 参数单位（仅用于导出提示；未知族给空串，不猜）。"""
    return _UNIT_BY_FAMILY.get(kind, "")


def to_csv(rows: Sequence[PointRow], *, specs: Mapping[PointKey, PointSpec] | None = None,
           unit: str = "") -> str:
    """把清单导出成 CSV（含当前表级参数作为参考列）。已配置的点把覆盖值填进对应列。"""
    specs = specs or {}
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(CSV_HEADER)
    for row in rows:
        spec = specs.get(row.key) or PointSpec()
        cols = [row.key.sheet, row.key.block, row.key.row, row.key.point_id,
                row.key.sub_key]
        for key in ("noise_min", "noise_max", "alarm", "step"):
            v = getattr(spec, key)
            if v is None:
                v = row.sheet_params.get(key) if key in ("noise_min", "noise_max") else None
            cols.append("" if v is None else ("%g" % v))
        cols.append(unit)
        w.writerow(cols)
    return buf.getvalue()


def parse_csv(text: str) -> dict[PointKey, PointSpec]:
    """解析 CSV。**空单元格 = 不覆盖**；任何数值问题一律抛 :class:`PointParamsError`。

    ⚠ 未知列名 ⇒ 报错（防"改了表头却以为生效"）；缺必需列同样报错。
    """
    reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")))
    if reader.fieldnames is None:
        raise PointParamsError("逐测点参数 CSV 是空的（没有表头）")
    names = [str(n).strip() for n in reader.fieldnames]
    missing = [c for c in ("表", "块", "行", "点号") if c not in names]
    if missing:
        raise PointParamsError("逐测点参数 CSV 缺必需列：%s（现有列：%s）"
                               % ("、".join(missing), "、".join(names)))
    unknown = [n for n in names if n and n not in CSV_HEADER]
    if unknown:
        raise PointParamsError("逐测点参数 CSV 有不认识的列：%s（允许：%s）"
                               % ("、".join(unknown), "、".join(CSV_HEADER)))

    out: dict[PointKey, PointSpec] = {}
    for lineno, raw in enumerate(reader, start=2):
        sheet = str(raw.get("表") or "").strip()
        pid = str(raw.get("点号") or "").strip()
        if not sheet and not pid:
            continue                       # 整行空 ⇒ 跳过（Excel 另存常留空行）
        if not sheet or not pid:
            raise PointParamsError("第 %d 行：表/点号不能为空（表=%r 点号=%r）"
                                   % (lineno, sheet, pid))
        try:
            block = int(float(str(raw.get("块") or 0)))
            row = int(float(str(raw.get("行") or 0)))
        except (TypeError, ValueError) as exc:
            raise PointParamsError("第 %d 行：块/行必须是整数（块=%r 行=%r）"
                                   % (lineno, raw.get("块"), raw.get("行"))) from exc
        vals: dict[str, float | None] = {}
        for key, col in _FIELD_COLUMNS.items():
            cell = raw.get(col)
            txt = "" if cell is None else str(cell).strip()
            if not txt:
                vals[key] = None
                continue
            num = _as_number(txt)
            if num is None:
                raise PointParamsError("第 %d 行「%s」不是有限数值：%r"
                                       % (lineno, col, txt))
            vals[key] = num
        spec = PointSpec(**vals)
        if spec.is_empty():
            continue                       # 全空 ⇒ 该点用表级参数（不算错）
        _check_spec(spec, "第 %d 行（%s/%s）" % (lineno, sheet, pid))
        out[PointKey(sheet=sheet, block=block, row=row, point_id=pid,
                     sub_key=str(raw.get("副键") or "").strip())] = spec
    return out


def _check_spec(spec: PointSpec, where: str) -> None:
    """单点参数自洽性：**先排除非有限数**，再查区间/正值。

    🔴 §385 实测：下面 ``>=``/``<=`` 对 NaN 恒 False ⇒ ``alarm=nan`` 等绕过全部校验
    写进 CSV，运行时「位移>报警线」也恒 False ⇒ **超限静默漏检**；``+inf`` 同样绕过。
    放在公共校验层，HTTP 保存 / 模板体检 / 表级参数所有调用方一并受益。
    """
    for _name in ("noise_min", "noise_max", "alarm", "step"):
        _v = getattr(spec, _name)
        if _v is not None and not math.isfinite(_v):
            raise PointParamsError("%s：%s 必须是有限数（当前：%r）" % (where, _name, _v))
    if spec.noise_min is not None and spec.noise_max is not None:
        if spec.noise_min >= spec.noise_max:
            raise PointParamsError("%s：噪声下限(%g) 必须小于上限(%g)"
                                   % (where, spec.noise_min, spec.noise_max))
    if spec.step is not None and spec.step <= 0:
        raise PointParamsError("%s：修正步长必须为正（%g）" % (where, spec.step))
    if spec.alarm is not None and spec.alarm <= 0:
        raise PointParamsError("%s：报警线必须为正（%g）" % (where, spec.alarm))


def verify_against(inventory: Iterable[PointRow],
                   specs: Mapping[PointKey, PointSpec]) -> list[str]:
    """把配置与**当前模板**核对一遍，返回问题清单（空 = 一致）。

    为什么必须有（这条最容易漏）：CSV 是**行号定位**的，而用户随时会在模板里插行/删行。
    行号漂了却照抄 ⇒ 参数被套到**别的测点**上，数据看着正常、其实是错的。
    故核对三件事：① 该行确实在这个块里；② 该行的点号与副键与配置一致；
    ③ 配置里的点在当前清单里存在。
    """
    by_row = {(r.key.sheet, r.key.block, r.key.row): r for r in inventory}
    problems: list[str] = []
    for key, spec in sorted(specs.items(), key=lambda kv: (kv[0].sheet, kv[0].row)):
        if spec.is_empty():
            continue
        hit = by_row.get((key.sheet, key.block, key.row))
        if hit is None:
            problems.append("%s：第 %d 行不在块 %d 内（模板结构可能变了）"
                            % (key.label(), key.row, key.block))
            continue
        if hit.key.point_id != key.point_id:
            problems.append("%s：第 %d 行的点号现在是「%s」⇒ 参数会套错点"
                            % (key.label(), key.row, hit.key.point_id))
        elif hit.key.sub_key != key.sub_key:
            problems.append("%s：第 %d 行的副键现在是「%s」⇒ 参数会套错点"
                            % (key.label(), key.row, hit.key.sub_key))
    return problems


def validate_spec(spec: PointSpec, where: str) -> None:
    """校验一个测点的覆盖值域；不合法抛 :class:`PointParamsError`（供接口层逐条报错）。

    对外暴露而不是让调用方直接用 ``_check_spec``：接口层要把「哪一条不合法」原样回给
    用户，走私有函数会让调用方担心它随时改名。
    """
    _check_spec(spec, where)
