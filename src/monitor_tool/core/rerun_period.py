# -*- coding: utf-8 -*-
"""「重跑某一期」的**规划与快照**层（纯逻辑 + 文件复制）。

为什么要有这个模块（2026-10-24 · §96 轮）
------------------------------------------------
评审报告 §八 剩下的 P3「**不能只重跑某一期**」：用户跑完 K 期后，若其中某一期
（天气没取到 / 抽样异常 / 参数写错）不对，只有两条路——**整批重跑**（会把好的一起改掉）
或**手工改表**（无留痕，且派生值链条会不自洽）。

⚠ **语义边界（先查实再定方案）**
------------------------------------------------
本工具的汇总表是「**每期一列**、值为静态数、期与期之间是增量依赖链」：

* 真机实测（只读探针，见开发日志 §96·二）：汇总表「垂直位移」**行 1 是日期表头**、
  行 2+ 是各监测点的**静态数值**；模板侧工作区 F 列是 ``LET(... RAND() ...)``
  抽样公式 ⇒ **抽样在模板公式里做**，**限差修正也在模板公式里做**（落盘值已被夹取）；
* 日报表只外链**工作区**（点号 / 变化速率 / 本次变量 / 累计变量）+ 期号 / 监测日期
  ⇒ **历史期的派生值没有物化在任何地方**。

⇒ 所以「重跑某一期」**不可能**是"只把那一期的格值改掉"：

* 该期之后的期次是基于它**增量**算出来的 ⇒ 改了它，后续期次必然不自洽；
* 该期的派生值（速率 / 累计）**无处可取** ⇒ 无法重建"该期当时"的那份报告。

⇒ 唯一**数据自洽**的做法是：**回到该期之前的状态，把该期及其后续期次整段重跑**
（重跑时每轮重新抽样、重新刷天气、重新导出该轮 PDF ⇒ 该期及之后的 PDF 都是对的；
该期之前的期次**逐字不变**）。

⇒ 本模块只负责**规划**：给定一份运行记录与目标期次，算出
「回退到哪份快照 / 重跑哪些日期 / 重跑几轮」，并把快照复制出来供回退。
真正的执行在 ``core.run_core``（恢复 + 跑）与 ``web/backend/app/engine.py``（接线）。

三条纪律
--------
* **纯函数优先**：:func:`plan_rerun` / :func:`list_rerun_options` 只吃普通 dict，
  不碰 WPS、不碰文件系统 ⇒ 单测可以喂假记录、假 ``exists``。
* **读不到 ≠ 正常**：快照文件不在了、旧运行记录没有快照 ⇒ 明确判红并说明，
  **绝不**当成"可以重跑"。
* **旁路降级**：快照是**可选项**（只是给"重跑"留退路），取快照失败只留痕，
  不影响本次运行本身。
"""
from __future__ import annotations

import datetime
import os
import shutil
from typing import Any, Callable

from monitor_tool.core import backup as core_backup
from monitor_tool.utils.log import _disk_log

#: 快照文件名标记（与 ``core.backup`` 的受管标记同源思路，但**独立**命名空间 ——
#: 快照不是"写前自动备份"，语义不同，混在一起会让「撤销」的口径变糊）。
SNAPSHOT_MARKER = ".重跑快照_"

#: 快照默认保留份数（超出按时间从旧到新删）。
#: 为什么要有上限：快照是**逐轮**产生的，长跑 K=365 会一次堆 365 份 180KB 的文件。
DEFAULT_KEEP_SNAPSHOTS = 60


# --------------------------------------------------------------------------- #
# 快照文件
# --------------------------------------------------------------------------- #
def snapshot_dir(template_path: str) -> str:
    """快照目录（= 汇总表同目录的 ``backups/``，与既有备份同池 ⇒ 用户一眼能找到）。

    :param template_path: 汇总表绝对路径
    :return: 备份目录绝对路径
    """
    return core_backup.backup_dir(template_path)


def snapshot_filename(template_path: str, round_no: int, stamp: str | None = None) -> str:
    """生成快照文件名（**只算名字，不落盘**）。

    形如 ``汇总表.重跑快照_第3轮_20261024-101500-123456.xlsm``：
    期次在前 ⇒ 用户在备份目录里一眼能看出"这是第 3 期之前的状态"。

    :param template_path: 汇总表绝对路径
    :param round_no: 期次（1 起）
    :param stamp: 时间戳（默认取当前时间；测试可注入固定值）
    :return: 文件名（不含目录）
    """
    stem = os.path.splitext(os.path.basename(template_path))[0]
    if stamp is None:
        stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    return "%s%s第%d轮_%s.xlsm" % (stem, SNAPSHOT_MARKER, int(round_no), stamp)


def copy_snapshot(template_path: str, round_no: int, *, stamp: str | None = None,
                  keep: int = DEFAULT_KEEP_SNAPSHOTS) -> str:
    """把当前汇总表复制成一份「第 N 轮之前」的快照，返回快照绝对路径。

    ⚠ **必须在保存之后调用**：本函数复制的是**磁盘上的文件**，若内存里还有
    未落盘的改动，复制到的是旧状态 ⇒ 快照与"第 N 轮之前"对不上。

    :param template_path: 汇总表绝对路径
    :param round_no: 期次（1 起）
    :param stamp: 时间戳（测试可注入）
    :param keep: 保留份数上限（超出删最旧的）
    :return: 快照绝对路径
    :raises FileNotFoundError: 汇总表不存在
    """
    if not os.path.isfile(template_path):
        raise FileNotFoundError("汇总表不存在，无法留快照：%s" % template_path)
    d = snapshot_dir(template_path)
    os.makedirs(d, exist_ok=True)
    dst = os.path.join(d, snapshot_filename(template_path, round_no, stamp))
    shutil.copy2(template_path, dst)
    prune_snapshots(template_path, keep=keep)
    return dst


def prune_snapshots(template_path: str, *, keep: int = DEFAULT_KEEP_SNAPSHOTS) -> list[str]:
    """删掉超出保留份数的**旧快照**（按时间从旧到新），返回被删的路径。

    ⚠ 只删**带快照标记**的文件 ⇒ 绝不误伤用户自己的备份或「写前自动备份」。

    :param template_path: 汇总表绝对路径
    :param keep: 保留份数上限
    :return: 被删掉的快照绝对路径列表
    """
    try:
        d = snapshot_dir(template_path)
        names = [n for n in os.listdir(d) if SNAPSHOT_MARKER in n]
    except OSError:
        return []
    if keep <= 0 or len(names) <= keep:
        return []
    # 文件名内嵌时间戳 ⇒ 按名字排序即按时间排序（同一命名空间内唯一）
    names.sort()
    removed: list[str] = []
    for name in names[: len(names) - keep]:
        p = os.path.join(d, name)
        try:
            os.remove(p)
            removed.append(p)
        except OSError:
            continue
    return removed


# --------------------------------------------------------------------------- #
# 运行期挂钩（留快照 / 运行前恢复）
# --------------------------------------------------------------------------- #
def capture_round_snapshot(ctx: Any, round_no: int) -> dict[str, Any] | None:
    """在第 N 轮宏执行**之前**留一份「第 N 轮之前」的快照。

    ⚠ **用 SaveCopyAs 另存内存态，不先 Save 原文件**：
      · 先 ``Save()`` 再复制磁盘文件 ⇒ **覆写了原文件** ⇒ 运行期间用户/别的程序
        对汇总表的**外部改动会被静默抹掉**（破坏 S12「外部改动不被覆写」这条
        数据安全承诺），且「所有宏调用早于首次保存」的顺序保证失效；
      · ``SaveCopyAs`` 把**内存里的当前状态**另存一份、**不碰原文件** ⇒ 既拿到
        正确的「第 N 轮之前」状态，又不破坏上面两条保证。
      · SaveCopyAs 不可用时**如实降级**为「该期没有快照」，**绝不**退回 Save。

    :param ctx: 运行上下文（鸭子类型：读 ``wb`` / ``template_path`` / ``result``）
    :param round_no: 期次（1 起）
    :return: 快照点 dict（``{"round", "date", "snapshot", "createdAt"}``）；
        **失败返回 None**（留快照是旁路，不得让主流程失败）
    """
    wb = getattr(ctx, "wb", None)
    path = str(getattr(ctx, "template_path", "") or "")
    if wb is None or not path:
        return None
    try:
        os.makedirs(snapshot_dir(path), exist_ok=True)
    except OSError as exc:  # noqa: BLE001 - 留快照失败只降级
        _disk_log("! 第 %d 轮留快照失败（备份目录不可写：%r）——该期之后将无法重跑\n"
                  % (round_no, exc))
        return None
    snap = os.path.join(snapshot_dir(path), snapshot_filename(path, round_no))
    save_copy = getattr(wb, "SaveCopyAs", None)
    if save_copy is None:
        _disk_log("! 本次会话的工作簿不支持 SaveCopyAs ⇒ 第 %d 轮没有快照"
                  "（该期之后不可重跑）\n" % round_no)
        return None
    try:
        save_copy(snap)
    except Exception as exc:  # noqa: BLE001 - 留快照失败只降级
        _disk_log("! 第 %d 轮留快照失败（另存副本出错：%r）——该期之后将无法重跑\n"
                  % (round_no, exc))
        return None
    point = {
        "round": int(round_no),
        "date": None,          # 宏返回后才知道该轮的日期；取不到时由记录里的日期序列兜底
        "snapshot": snap,
        "createdAt": datetime.datetime.now().isoformat(timespec="seconds"),
    }
    result = getattr(ctx, "result", None)
    if result is not None:
        # 登记到运行结果（下一轮的快照也进同一个列表）⇒ 运行记录里就有全部回退点
        result.rerun_points.append(point)
    return point


def restore_before_open(app: Any, template_path: str, snapshot: str, *,
                        find_open: Callable[[Any, str], Any]) -> dict[str, Any]:
    """运行前恢复快照（带留痕）——运行态的调用面（run_core 只负责调用）。

    :param app: WPS COM 实例
    :param template_path: 汇总表绝对路径
    :param snapshot: 快照绝对路径
    :param find_open: “按路径找已打开的工作簿”函数（由调用方注入）
    :return: 恢复结果 dict
    :raises RuntimeError: 快照不可信 / 汇总表有未保存改动 / 恢复失败
    """
    res = restore_snapshot_before_open(app, template_path, snapshot, find_open=find_open)
    _disk_log("%s\n" % restore_message(res))
    return res


def restore_snapshot_before_open(app: Any, template_path: str, snapshot: str, *,
                                 find_open: Callable[[Any, str], Any]) -> dict[str, Any]:
    """运行**之前**把汇总表恢复成快照状态（重跑某一期的第一步）。

    顺序**不可颠倒**：先把 WPS 里已打开的汇总表关掉 ⇒ 再覆盖磁盘文件。
    反过来做（WPS 还开着就覆盖文件）⇒ WPS 内存里仍是旧内容，随后宏照旧跑在旧数据上
    ⇒ 用户看到"重跑了但数据没变"，而日志显示一切正常（静默假绿）。

    :param app: WPS COM 实例
    :param template_path: 汇总表绝对路径
    :param snapshot: 快照绝对路径
    :param find_open: ``(app, path) -> 工作簿 | None`` 的查找函数（由调用方注入，
        避免本模块复制一份"按 FullName 找已打开工作簿"的实现）
    :return: ``{"restored": bool, "closed": bool, "backup": str, "preBackup": str|None}``
    :raises RuntimeError: 快照不可信 / 汇总表在 WPS 里有未保存改动 / 恢复失败
    """
    if not snapshot_path_is_valid(template_path, snapshot):
        raise RuntimeError("重跑快照不可信（不在本汇总表的备份目录内）：%s" % snapshot)
    if not os.path.isfile(snapshot):
        raise RuntimeError("重跑快照文件不存在：%s" % snapshot)
    closed = False
    wb = None
    try:
        wb = find_open(app, template_path)
    except Exception:  # noqa: BLE001 - 查不到就当没开（后续恢复会因占用而失败）
        wb = None
    if wb is not None:
        saved = False
        try:
            saved = bool(wb.Saved)
        except Exception as exc:  # noqa: BLE001 - 读不到就按"有未保存改动"处理
            raise RuntimeError(
                "无法确认汇总表在 WPS 里是否已保存（%r）——为免覆盖未保存的改动，"
                "已中止重跑。请在 WPS 里保存并关闭汇总表后重试。" % (exc,))
        if not saved:
            raise RuntimeError(
                "汇总表在 WPS 里还有**未保存的改动**——为免丢数据，已中止重跑。\n"
                "请先在 WPS 里保存（或关闭）汇总表，再执行「重跑某一期」。")
        try:
            wb.Close(SaveChanges=False)
            closed = True
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError("关闭 WPS 里已打开的汇总表失败（%r）——已中止重跑。" % (exc,))
    res = core_backup.restore_from_backup(template_path, snapshot)
    return {
        "restored": bool(res.get("restored")),
        "closed": closed,
        "backup": str(res.get("backup") or os.path.basename(snapshot)),
        "preBackup": res.get("preBackup"),
    }


def restore_message(result: dict[str, Any]) -> str:
    """把"运行前恢复"的结果翻成一句给用户看的话（纯函数）。

    ⚠ 恢复前的自动备份**没生成**时必须**如实**说"无法再撤销" ——
    沿用成功文案里的「可再次撤销」就是本仓明令禁止的"说谎"。

    :param result: :func:`restore_snapshot_before_open` 的返回值
    :return: 中文说明
    """
    if not result.get("restored"):
        return "未能按快照恢复汇总表（已中止重跑）。"
    tail = ("当前版本已另存为自动备份，需要时可再撤销。"
            if result.get("preBackup")
            else "⚠ 恢复前的自动备份**没有生成**（磁盘满 / 备份目录不可写等）"
                 "——本次恢复**无法再撤销**，请立即手动另存当前文件。")
    closed = "（已先关闭 WPS 里打开的汇总表）" if result.get("closed") else ""
    return "已回到重跑快照状态：%s%s %s" % (
        result.get("backup") or "(快照)", closed, tail)


# --------------------------------------------------------------------------- #
# 规划（纯逻辑）
# --------------------------------------------------------------------------- #
def _points(record: Any) -> list[dict]:
    """从运行记录里取快照点列表（旧记录没有该字段 ⇒ 空列表，不是错误）。"""
    if not isinstance(record, dict):
        return []
    pts = record.get("rerun_points")
    if not isinstance(pts, list):
        return []
    return [p for p in pts if isinstance(p, dict)]


def _dates(record: Any) -> list[str]:
    """从运行记录里取"本次实际追加的日期"序列（每轮一个）。"""
    if not isinstance(record, dict):
        return []
    ds = record.get("appended_dates")
    if not isinstance(ds, list):
        return []
    return [str(d) for d in ds if str(d).strip()]


def list_rerun_options(record: Any, *,
                       exists: Callable[[str], bool] = os.path.isfile) -> list[dict]:
    """列出这份运行记录里**可以重跑**的期次（供界面选择）。

    ⚠ 快照文件可能已被清理 ⇒ 这类期次**仍然列出**，但标 ``snapshotExists=False``；
    界面据此显示"快照已不存在，不能重跑"，而不是把它藏起来（藏起来 = 用户
    以为"没有这个功能"）。

    :param record: 运行记录 dict（可为空）
    :param exists: 存在性判定（测试可注入假实现）
    :return: 每项 ``{"round", "date", "snapshotExists", "snapshotName"}``
    """
    dates = _dates(record)
    out: list[dict] = []
    for p in _points(record):
        try:
            rno = int(p.get("round") or 0)
        except (TypeError, ValueError):
            continue
        snap = str(p.get("snapshot") or "")
        date = str(p.get("date") or "")
        if not date and 0 < rno <= len(dates):
            date = dates[rno - 1]
        out.append({
            "round": rno,
            "date": date,
            "snapshotExists": bool(snap) and bool(exists(snap)),
            "snapshotName": os.path.basename(snap) if snap else "",
        })
    out.sort(key=lambda it: it["round"])
    return out


def plan_rerun(record: Any, round_no: Any, *,
               exists: Callable[[str], bool] = os.path.isfile) -> dict[str, Any]:
    """算出「重跑第 N 期」的执行计划（**纯函数**：不碰文件、不碰 WPS）。

    计划的含义：**回退到第 N 期之前的状态，然后重跑第 N 期及其之后的期次**。
    为什么不是"只重跑第 N 期"—— 见模块 docstring 的语义边界（期次是增量依赖链）。

    :param record: 源运行记录 dict（可为空 / 旧版本）
    :param round_no: 目标期次（1 起）
    :param exists: 快照存在性判定（测试可注入）
    :return: 计划 dict::

        {"ok": bool, "reason": str | None, "roundNo": int, "targetDate": str,
         "dates": list[str], "rounds": int, "snapshot": str, "snapshotName": str}
    """
    fail = {"ok": False, "reason": "", "roundNo": 0, "targetDate": "",
            "dates": [], "rounds": 0, "snapshot": "", "snapshotName": ""}
    try:
        rno = int(round_no)
    except (TypeError, ValueError):
        fail["reason"] = "期次必须是整数（当前收到：%r）" % (round_no,)
        return fail
    if rno < 1:
        fail["reason"] = "期次从 1 起（当前收到：%d）" % rno
        return fail
    pts = _points(record)
    if not pts:
        fail["reason"] = ("这份运行记录里没有可重跑的期次"
                          "（逐轮运行时的每轮快照是本版才开始留的；"
                          "更早的运行无法重跑某一期）")
        return fail
    target = None
    for p in pts:
        try:
            if int(p.get("round") or 0) == rno:
                target = p
                break
        except (TypeError, ValueError):
            continue
    if target is None:
        fail["reason"] = "这份运行记录里没有第 %d 期的快照" % rno
        return fail
    snap = str(target.get("snapshot") or "")
    if not snap:
        fail["reason"] = "第 %d 期没有可用快照（当时留快照失败）" % rno
        return fail
    if not exists(snap):
        fail["reason"] = ("第 %d 期的快照文件已不存在（%s）"
                          "——可能是备份清理时删掉了，无法重跑"
                          % (rno, os.path.basename(snap)))
        return fail
    dates = _dates(record)
    if len(dates) < rno:
        fail["reason"] = ("这份运行记录里的期次信息不全（记录了 %d 期，"
                          "却要重跑第 %d 期）" % (len(dates), rno))
        return fail
    todo = dates[rno - 1:]
    return {
        "ok": True,
        "reason": None,
        "roundNo": rno,
        "targetDate": todo[0],
        "dates": list(todo),
        "rounds": len(todo),
        "snapshot": snap,
        "snapshotName": os.path.basename(snap),
    }


def rerun_plan_message(plan: dict[str, Any]) -> str:
    """把计划翻成一句**能据以决策**的话（用户直接看到，纯函数）。

    :param plan: :func:`plan_rerun` 的返回值
    :return: 中文说明（失败时是原因，成功时说明会动哪些期次）
    """
    if not plan.get("ok"):
        return str(plan.get("reason") or "无法重跑（原因不明）")
    rounds = int(plan.get("rounds") or 0)
    dates = list(plan.get("dates") or [])
    if rounds <= 1:
        return ("将回到第 %d 期之前的状态，并重跑该期（%s）"
                % (int(plan.get("roundNo") or 0), dates[0] if dates else ""))
    return ("将回到第 %d 期之前的状态，并重跑第 %d 期及其之后的 %d 期"
            "（%s ~ %s）——这些期次是基于前一期的增量算出来的，"
            "必须整段重算才自洽；第 %d 期**之前**的数据不会被改动。"
            % (int(plan.get("roundNo") or 0), int(plan.get("roundNo") or 0), rounds,
               dates[0] if dates else "", dates[-1] if dates else "",
               int(plan.get("roundNo") or 0) - 1))


def snapshot_path_is_valid(template_path: str, snapshot: str) -> bool:
    """校验快照路径**落在本汇总表的备份目录内**（防路径穿越把别的文件覆盖进来）。

    :param template_path: 汇总表绝对路径
    :param snapshot: 快照绝对路径
    :return: True 表示可信
    """
    if not snapshot:
        return False
    try:
        base = os.path.abspath(snapshot_dir(template_path))
        target = os.path.abspath(snapshot)
    except (OSError, ValueError):
        return False
    return os.path.dirname(target) == base and SNAPSHOT_MARKER in os.path.basename(target)


__all__ = [
    "DEFAULT_KEEP_SNAPSHOTS",
    "SNAPSHOT_MARKER",
    "capture_round_snapshot",
    "copy_snapshot",
    "list_rerun_options",
    "plan_rerun",
    "prune_snapshots",
    "rerun_plan_message",
    "restore_before_open",
    "restore_message",
    "restore_snapshot_before_open",
    "snapshot_dir",
    "snapshot_filename",
    "snapshot_path_is_valid",
]
