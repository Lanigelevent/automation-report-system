# -*- coding: utf-8 -*-
"""运行记录（Run Record）：每次运行落一份**可导出的 JSON 记录**（审计留痕）。

背景（2026-10-23 · 吸收外部经验）
----------------------------------
外部经验（python-excel-automation.com · *Automating Reporting Workflows*）里有一条
在本项目语境下尤其贴切：

    **Always save a dated copy, never over the template.**
    —— 带日期的副本本身就是**审计线索**。

本项目现状：运行日志（``logs/监测数据自动添加_运行日志.txt``）是**追加写**的纯文本流水，
能看出"发生过什么"，但**不能结构化地回答**："上周那批 30 期里，哪几期天气没取到？
哪几期模板契约没满足？产出的 PDF 是不是都落盘了？" ⇒ 要复盘就得人工翻文本。

⇒ 本模块给每次运行落一份**结构化**记录（JSON，一文件一次，带日期时间戳），
落在 ``logs/运行记录/`` 下 ⇒ 用户可以直接拷走、对账、归档。

三条纪律
--------
· **旁路**：写记录失败**绝不影响**主流程（记录是旁证，不是主链路的依赖）；
· **如实**：写进记录的是**运行事实**（outcome / 落盘轮数 / 天气结论 / 契约结论 /
  产物清单），不是"应该怎样" ⇒ 记录里的每一项都能在别处复核；
· **可核**：文件里带 ``schema`` 版本号 ⇒ 将来结构变了，老记录仍可按旧 schema 读。

纯函数优先
----------
:func:`build_run_record` 只吃一个普通对象（任何带这些属性的东西都行）⇒ 不依赖
WPS、不依赖 ``RunResult`` 的具体类 ⇒ 单测可以喂假对象。
"""
from __future__ import annotations

import datetime
import json
import os
from pathlib import Path
from typing import Any

#: 运行记录的结构版本（改字段时**加**版本号，老记录仍按旧版读）。
SCHEMA = "run-record-v2"

#: 运行记录目录名（放在 logs/ 下，与运行日志同级 ⇒ 随程序目录走，不写用户目录）。
RECORD_DIR_NAME = "运行记录"


def record_dir(base_dir: str | None = None) -> str:
    """运行记录目录的绝对路径（默认取程序目录下的 ``logs/运行记录/``）。

    ⚠ **不得由 ``__file__`` 推导**：onefile 打包后 ``__file__`` 在 ``_MEI*``，
    退出即删 ⇒ 记录会写进临时目录然后消失（同 ``_verify_observability_reachable``
    守卫的同一条理由）。这里复用 ``utils.log`` 的 ``_LOG_BASE``（程序目录）。
    """
    if base_dir:
        base = os.path.abspath(base_dir)
    else:
        # ADR-3-lazy: utils.log 只在真要落盘时才需要（其余判定都不碰它）
        from monitor_tool.utils.log import _LOG_BASE
        base = os.path.abspath(_LOG_BASE)
    return os.path.join(base, "logs", RECORD_DIR_NAME)


def _get(obj: Any, name: str, default: Any = None) -> Any:
    """安全取属性（记录对象可能来自旧版本、可能缺字段 ⇒ 缺就是缺，不许编）。"""
    return getattr(obj, name, default)


def build_run_record(result: Any, *, started_at: Any = None,
                     finished_at: Any = None,
                     template_path: str | None = None,
                     daily_path: str | None = None,
                     ok: bool = True) -> dict[str, Any]:
    """把一次运行的**事实**装配成一条记录（纯函数，不落盘）。

    :param result: 运行结果对象（``RunResult`` 或任何带同名属性的对象）
    :param started_at: 开始时间（``datetime`` 或 ISO 串）
    :param finished_at: 结束时间
    :param ok: 本次运行是否**正常收尾**（False = 中途异常/致命错误）
    :return: 可 JSON 序列化的 ``dict``
    """
    def _iso(v: Any) -> str | None:
        if v is None:
            return None
        if isinstance(v, datetime.datetime):
            return v.isoformat(timespec="seconds")
        return str(v)

    rb = _get(result, "readback", None)
    rec: dict[str, Any] = {
        "schema": SCHEMA,
        "started_at": _iso(started_at),
        "finished_at": _iso(finished_at),
        "ok": bool(ok),
        "mode": _get(result, "mode"),
        "outcome": None,
        "stop_reason": _get(result, "stop_reason"),
        "macro_ok": bool(_get(result, "macro_ok", False)),
        "saved_ok": bool(_get(result, "saved_ok", False)),
        "zero_append": bool(_get(result, "zero_append", False)),
        "alert_errors": int(_get(result, "alert_errors", 0) or 0),
        "rounds_requested": _get(result, "rounds_requested"),
        "rounds_done": _get(result, "rounds_done"),
        "rounds_saved": _get(result, "rounds_saved"),
        "appended_dates": list(_get(result, "appended_dates", None) or []),
        # 【2026-10-24 · §96】逐轮每轮之前留的快照（=「重跑某一期」的回退点）。
        # 每项 {"round", "date", "snapshot", "createdAt"}；老记录没有该键 ⇒ 读侧按
        # "没有可重跑的期次"处理（**读不到 ≠ 可以重跑**）。
        "rerun_points": list(_get(result, "rerun_points", None) or []),
        "pdf_exported": int(_get(result, "pdf_exported", 0) or 0),
        "pdf_failed": bool(_get(result, "pdf_failed", False)),
        "pdf_files": list(_get(result, "pdf_files", None) or []),
        "pdf_skipped": _get(result, "pdf_skipped"),
        "fatal_err": _get(result, "fatal_err"),
        "watchdog_exit": _get(result, "watchdog_exit"),
        "weather_ok": _get(result, "weather_ok"),
        "weather_note": _get(result, "weather_note"),
        "contract_state": _get(result, "contract_state"),
        "template_warnings": list(_get(result, "template_warnings", None) or []),
        # 【2026-12-11 · F1-5′】写前备份失败的用户可见通道（与 template_warnings 分列，
        # 两类告警语义不同）。旧记录没有该键 ⇒ 读侧按空列表处理。
        "backup_warnings": list(_get(result, "backup_warnings", None) or []),
        "macro_repatch_done": bool(_get(result, "macro_repatch_done", False)),
        "macro_repatch_error": _get(result, "macro_repatch_error"),
        "readback_ok": (None if rb is None else bool(getattr(rb, "ok", False))),
        "template_path": template_path,
        "daily_path": daily_path,
    }
    # outcome 是**派生属性**（可能在假对象上不存在）⇒ 取不到就留 None，
    # 绝不用"正常"之类的默认值顶替（那会把失败记成成功）。
    try:
        rec["outcome"] = _get(result, "outcome")
    except Exception:  # noqa: BLE001 - 派生属性异常不得让记录丢失
        rec["outcome"] = None
    return rec


def write_run_record(record: dict[str, Any], *, base_dir: str | None = None,
                     filename: str | None = None) -> str | None:
    """把记录落盘，返回**绝对路径**（失败返回 None —— 旁路，不抛）。

    文件名带时间戳（``运行记录_20261023_110500.json``）⇒ **不覆盖**任何历史记录
    （这正是外部经验那条建议的核心：dated copy, never overwrite）。
    """
    d = record_dir(base_dir)
    if filename is None:
        stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        filename = "运行记录_%s.json" % stamp
    # 防御性收口（Mimosa path-traversal · 2026-10-27）：文件名必须是**纯文件名**。
    # 调用方若传带目录成分的名字（``../x.json`` / ``sub/x.json``）⇒ 拒绝写入
    # （fail-closed，旁路返回 None），绝不拼出越过 record_dir 的路径。
    safe_name = os.path.basename(filename)
    if safe_name != filename or safe_name in ("", ".", ".."):
        print("! 运行记录文件名含路径成分，已拒绝写入：%r" % (filename,))
        return None
    path = Path(d) / safe_name  # mimosa-ignore path-traversal 文件名已按纯文件名校验（上行），d 由 record_dir 派生
    try:
        os.makedirs(d, exist_ok=True)
        with path.open("w", encoding="utf-8") as fh:
            json.dump(record, fh, ensure_ascii=False, indent=2, default=str)
    except Exception:  # noqa: BLE001 - 写记录失败不得影响主流程
        return None
    return str(path)


def list_run_records(base_dir: str | None = None) -> list[str]:
    """列出已有运行记录的绝对路径（**按时间倒序**，新的在前）。"""
    d = record_dir(base_dir)
    try:
        names = [n for n in os.listdir(d) if n.endswith(".json")]
    except Exception:  # noqa: BLE001 - 目录不存在 = 还没有记录
        return []
    out = [os.path.join(d, n) for n in names]
    out.sort(key=lambda p: os.path.basename(p), reverse=True)
    return out


def read_run_record(path: str) -> dict[str, Any] | None:
    """读回一条运行记录（读不到返回 None —— **读不到 ≠ 记录正常**）。"""
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except Exception:  # noqa: BLE001
        return None
    return data if isinstance(data, dict) else None


__all__ = [
    "RECORD_DIR_NAME",
    "SCHEMA",
    "build_run_record",
    "list_run_records",
    "read_run_record",
    "record_dir",
    "write_run_record",
]
