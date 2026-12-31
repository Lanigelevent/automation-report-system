# -*- coding: utf-8 -*-
"""tplconfig 的纯 helper：密钥掩码/异常/字段形状/路径时间戳/开关清洗（2026-12-31 A4e 抽出，纯搬移）。

``tplconfig`` 再导出同名符号；``_truthy`` 保留 ``ADR-3-lazy`` 函数级导入（单一实现委托）。
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

_SECRET_SUFFIX = "_KEY"


# --------------------------------------------------------------------------- #
# 密钥掩码：**格式的唯一定义处**（读写两侧共用，见下方两处调用）
# --------------------------------------------------------------------------- #
def _mask_secret(val: Any) -> str:
    """密钥字段的掩码形态：留前 4 位便于辨认，其余定长掩码符；空值仍返回空串。

    【S9 · 2026-10-15】此前掩码格式只写在 ``read_config`` 内部的一个闭包里，
    而 ``write_config`` 判断"用户是否原样回传掩码"用的是**另一套判据**
    （``"*" in v``）。两套判据同源不同形，必然漂移——且已经漂移出实质缺陷：
    合法**本身含 ``*``** 的新 API Key 会被当成"用户没改"，从磁盘还原旧值，
    界面却显示保存成功（静默不生效）。现在两侧共用本函数，形态**不可能**再不一致。
    """
    s = "" if val is None else str(val)
    if not s:
        return ""
    return s[:4] + "*" * max(8, len(s) - 4)


def _is_mask_of(v: Any, old: Any) -> bool:
    """回传值 v 是否**恰好**是 old 的掩码形态（即"用户没改这个字段"）。

    结构化匹配而非"含 ``*`` 即算"：只有与当前磁盘值掩码**逐字符相等**才算原样回传。
    含 ``*`` 的合法新 Key（如 ``sk-ab*cd...``）前缀与长度都与旧值掩码不同，
    因而被正确识别为"新值"并写入。
    """
    if not isinstance(v, str) or not v:
        return False
    if old is None or old == "":
        return False          # 旧值为空 → 其掩码也是 ""，空串另有"显式清空"语义
    return v == _mask_secret(old)


class StaleRead(RuntimeError):
    """读取后文件被改动 —— 拒绝用旧值覆盖（会把用户的新改动静默抹掉）。"""


class FileBusy(RuntimeError):
    """文件被 WPS/Excel 占用 —— 拒绝写入（否则改动会被静默回滚）。"""


class MissingStamp(RuntimeError):
    """调用方未提供 stamp —— 拒绝写入（审查#1）。

    与 `StaleRead` 分开是**语义要求**：前者是"你没读就写"（400，客户端契约问题），
    后者是"你读了、但文件之后变了"（409，冲突）。两者都要拒绝写入，状态码不同，
    混成一个会让前端无法区分"该重新读取"与"该报冲突"。
    """

def template_path_of(tpl: dict[str, Any]) -> str:
    """模板记录 → 绝对路径。"""
    return str(Path(tpl["path"]))


def _file_stamp(path: str) -> int | None:
    try:
        return os.stat(path).st_mtime_ns
    except OSError:
        return None


def _stamp_of(path: str) -> str | None:
    """mtime(Nano) 的**字符串**形态（下发给 JS 不丢精度，见 read_config 说明）。"""
    ns = _file_stamp(path)
    return None if ns is None else str(ns)

def _sheet_switch_rows(sheets: list[str],
                       switches: dict[str, bool]) -> tuple[list[dict], list[str]]:
    """工作表开关 → 界面行 + 「配置表里有、但已识别不到」的旧表名（摊开不隐藏）。"""
    rows = [{"name": n, "on": bool(switches.get(n, False)), "inConfig": n in switches}
            for n in sheets]
    known = set(sheets)
    return rows, sorted(n for n in switches if n not in known)

def _param_available_in_formula(kind: str, token: str, formula: str | None) -> bool:
    """该参数是否**真实存在于这张模板的公式里**（决定界面是否可编辑）。

    🔴 不能用 `token in _read_random_values(...)` 判定：读侧会先用
    `{p[0]: p[2]}` 铺一层**默认值兜底**（`random_inject` 的 `out[sheet] = ...`），
    于是"公式里没有这个参数"与"有且等于默认值"在读回结果里**长得一样**。
    实测：单维度老模板 `_read_random_values` 仍返回 `MaxDeviationNow: 5.0`，
    据此判定会让界面显示一个改了不生效的输入框。

    故一律回到**公式文本**判断：
      let   —— `_xlpm.<token>`（可带 `_mm` 之类后缀）后跟逗号，即"定义处存在"；
      block —— token 是单元格地址（I2/I17…），公式里以 `$I$n` 被引用；
      inline—— `min/max` 是 `RAND()*(max-min)+min` 的结构参数，恒可用。
    """
    if kind == "inline":
        return True
    if not formula:
        return False
    if kind == "block":
        m = re.fullmatch(r"([A-Za-z]+)(\d+)", token or "")
        if not m:
            return False
        return ("$%s$%s" % (m.group(1).upper(), m.group(2))) in formula
    # let：`_xlpm.MaxDeviation_mm,` 命中；`_xlpm.MaxDeviationNow,` 不命中
    return re.search(
        r"_xlpm\." + re.escape(token) + r"(?:_\w+)?\s*,", formula) is not None

def _truthy(v: Any) -> bool:
    """布尔字符串归一（工作表开关）—— 委托 `core.config_validate._truthy` 单一实现（DEV-05）。"""
    from monitor_tool.core import config_validate as _cv  # ADR-3-lazy: 单一实现委托（DEV-05）
    return _cv._truthy(v)


def clean_switches(raw: dict[str, Any] | None,
                   allowed: list[str]) -> tuple[dict[str, bool], list[str]]:
    """只接受**当前识别得出的监测表**作为开关键。

    拒绝未识别表名：配置表的开关区块是宏的数据源，写进不存在的工作表名只会在区块里
    堆垃圾键；而"某张表没被识别到"更该在界面上提示，不是靠写开关解决。
    """
    raw = raw or {}
    allow = set(allowed)
    out: dict[str, bool] = {}
    errors: list[str] = []
    for name, val in raw.items():
        if name not in allow:
            errors.append(f"工作表「{name}」不在当前识别结果内，拒绝写入开关")
            continue
        out[name] = _truthy(val)
    return out, errors


def _field_dict(raw: tuple) -> dict[str, Any]:
    """core 的字段元组 → 前端可渲染的形状。

    元组历史上是两种长度：``(key, label, type, default, help)`` 与
    ``(key, label, type, default, help, options)``。按长度取，不做猜测。
    """
    key, label, ftype, default = raw[0], raw[1], raw[2], raw[3]
    help_text = raw[4] if len(raw) > 4 else ""
    options = raw[5] if len(raw) > 5 else None
    return {
        "key": key,
        "label": label,
        "type": ftype,                       # bool / int / str / enum
        "default": str(default),
        "help": help_text,
        "options": list(options) if options else None,
        # 密钥类字段：界面按密码框渲染（值仍原样返回 —— 这是本机桌面工具，
        # 与桌面版面板明文显示同口径；标出来是为了不被肩窥/截图带走）
        "secret": key.endswith(_SECRET_SUFFIX),
    }


def _read_current_values(config_io: Any, template_path: str) -> dict[str, str]:
    """从磁盘读回配置键值（不掩码），供 write_config 还原"用户未改动的密钥字段"。

    ``config_io`` 由调用方传入而非在此 import：``write_config`` 顶部已有该模块的
    函数级引用（ADR-3-lazy 已登记），复用它可避免重复声明依赖边。

    失败一律返回空字典 —— 读不到时上层会退回字段默认值，行为退化为
    "该字段被写成默认"，与修复前一致，不会比原来更糟。
    """
    try:
        kv_raw, _sw, _err = config_io.read_full_config(template_path)
        return dict(kv_raw or {})
    except Exception as exc:
        print(f"! 读取当前配置以还原未改动的密钥字段失败（{exc}）——相关字段将回落默认值")
        return {}
