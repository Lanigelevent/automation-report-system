"""汇总表的运维操作：宏完整性自检与修补（FR-09）、历史备份与恢复（FR-13）、
撤销上次追加（FR-15）。

全部**不需要 WPS**：宏自检与修补是 stdlib zipfile + core SSOT（`template_patch`），
备份是文件复制。与桌面版面板的「修补宏…」「历史备份…」「↺ 撤销上次追加」
共用**同一套 core 实现**（`core.template_patch` / `core.backup`），
Web 只是把它们接到 HTTP 上 —— 不在这里重写任何判定逻辑。

⚠ 恢复类操作会**覆盖**汇总表，因而：
  · 只接受 `backups/` 里**受管备份的 basename**（不接受任意路径 —— 防路径穿越把
    用户的其它文件当成备份覆盖进来）；
  · 恢复前由 core 自动另存当前版本，因此可链式回退，不会把状态弄丢。
"""
from __future__ import annotations

import os
from typing import Any

from . import tplconfig


class UnknownBackup(ValueError):
    """请求的备份不在受管备份清单里（拒绝据此恢复）。"""


def macro_status(template_path: str) -> dict[str, Any]:
    """宏完整性自检（只读），返回**驼峰键**（与全站 API 口径一致）。

    core 的 `_verify_template_macro` 返回 snake_case（`has_bin`）；这里统一转驼峰，
    否则前端 TS 类型与线上载荷会静默不一致（类型写着 hasBin、实际是 has_bin）。
    这是 FR-09 的"自检"部分在 Web 侧的入口 —— 读配置时就该告诉用户宏还在不在，
    而不是等运行到一半才拦。
    """
    from monitor_tool.core.macro_patch import _verify_template_macro
    try:
        raw = dict(_verify_template_macro(template_path))
    except Exception as exc:
        raw = {"ok": False, "has_bin": False, "patched": False, "parts": 0,
               "detail": f"宏自检失败：{exc}"}
    return {
        "ok": bool(raw.get("ok")),
        "hasBin": bool(raw.get("has_bin")),
        "patched": bool(raw.get("patched")),
        "parts": int(raw.get("parts") or 0),
        "detail": str(raw.get("detail") or ""),
    }


def repair_macro(template_path: str) -> dict[str, Any]:
    """一键修补宏（FR-09 的修复部分）。

    与桌面版同样**先看 error 再看 after** —— `repair_macro` 有多条早退分支只往
    `report["error"]` 写原因、`after` 仍是修复前状态；只看 `after` 会让用户拿到
    「未知问题，详见日志」而不是真正的原因。

    【D04 修复 2026-10-14】占用一律抛 `tplconfig.FileBusy`（HTTP 层据此回 409）：
    修复前这里抛裸 `RuntimeError`，api 层不捕获 → 占用场景穿透成 500。
    """
    from monitor_tool.core.common import file_is_locked
    from monitor_tool.core.template_patch import patch_template

    # 2026-10-06（B3 修复）：补占用检查。修补宏要重写汇总表（zip 原地替换），
    # 文件正被 WPS 打开时既有丢失写入的风险，失败也只会得到不像人话的 PermissionError。
    # 与 `restore_from_backup` 同批修——两处都是"覆盖汇总表"却漏了占用检查的写路径。
    if file_is_locked(template_path):
        raise tplconfig.FileBusy(
            f"汇总表正被其它程序占用（可能已在 WPS/Excel 中打开）：{template_path}\n"
            "请先关闭该文件后重试——否则修补宏可能覆盖 WPS 中尚未保存的改动。")
    try:
        rep = patch_template(template_path)
    except PermissionError as exc:
        # core 的 repair_macro 只把「备份以下可变段」包了 try；verify_macro 等
        # 前置读若撞占用，PermissionError 仍会裸抛 —— 这里一并归一。
        raise tplconfig.FileBusy(
            f"汇总表正被其它程序占用（可能已在 WPS/Excel 中打开，或有读取/写入尚未结束）："
            f"{template_path}\n"
            "请先关闭该文件、或等待其它操作完成后重试——否则修补宏无法原子替换文件。") from exc
    except RuntimeError as exc:
        # 【D04 修复 2026-10-14】预检拦不住的占用，在落点兜住。
        # `file_is_locked` 只探**独占句柄**（open(path,"r+b") 被拒）；而本服务自己的
        # 读路径（GET /config 的 openpyxl 加载可持续 45-56s）持的是 **CRT 共享读句柄**
        # ——那种句柄下 open(r+b) 照样成功（实测判「未占用」），但
        # `safe_rewrite_zip` 末尾的 `os.replace(tmp, path)` 需要目标文件的 DELETE 共享，
        # 读句柄不含 FILE_SHARE_DELETE → 撞上 WinError 5（全功能回归实测堆栈
        # ref=58717eb0：并发 config 读取尚未结束时 repair-macro → 异常穿透成 500）。
        # core（A16/C32/D19）已把该 PermissionError 归一成中文 RuntimeError
        # （「模板文件损坏或已被占用……」）并以 `from e` 保留因果链 —— 占用语义按
        # **__cause__ 是否为 PermissionError** 判别，不匹配文案（文案会漂移，
        # 因果链是结构事实）。损坏包（BadZipFile 因果）不在此列：原样上抛，
        # 由既有中文护栏与 500 语义处理（那是数据问题，不是「关掉文件就能解决」）。
        if isinstance(exc.__cause__, PermissionError):
            raise tplconfig.FileBusy(
                f"汇总表正被其它程序占用（可能已在 WPS/Excel 中打开，或有读取/写入尚未结束）："
                f"{template_path}\n"
                "请先关闭该文件、或等待其它操作完成后重试——否则修补宏无法原子替换文件。") from exc
        raise
    rep = dict(rep or {})
    return {
        "error": rep.get("error"),
        "donor": rep.get("donor"),
        "before": rep.get("before"),
        "after": rep.get("after"),
        "patch": rep.get("patch"),
        "repaired": bool(rep.get("after", {}).get("ok")) and not rep.get("error"),
    }


def list_backups(template_path: str) -> list[dict[str, Any]]:
    """受管备份清单，每项带结构化摘要 + **是否与当前汇总表同源**。

    ⚠ `backups/` 是**同目录共享**的：同一目录下多个汇总表（如 `汇总表.xlsm` 与
    `汇总表_外壳E2E.xlsm`）的备份都堆在一起。实测本地该目录里就躺着 6 份、分属 3 个
    不同来源文件。不过滤掉不同源的备份会让用户把**别人的表**恢复进当前汇总表 ——
    但一律过滤又会在"用户改过文件名"时把合法回退点藏起来（那种情况下旧备份正是救命稻草）。
    故：**不隐藏，但标注来源并把同源的排在前面**，恢复确认框里再明确警示。
    """
    from monitor_tool.core import backup as core_backup
    cur = os.path.splitext(os.path.basename(template_path))[0]
    items: list[dict[str, Any]] = []
    for p in core_backup.list_backups(template_path):
        info = core_backup.backup_info(p)
        info["sameSource"] = (info.get("sourceName") == cur)
        items.append(info)
    # 同源优先；Python 排序稳定 → 组内保持 core 给出的"新 → 旧"
    items.sort(key=lambda it: (not it["sameSource"]))
    return items


def backups_payload(template_path: str) -> dict[str, Any]:
    from monitor_tool.core import backup as core_backup
    items = list_backups(template_path)
    latest = core_backup.latest_auto_backup(template_path)
    # 【2026-10-23 · U1】撤销的**首选**目标 = 「本次运行开始前」的预运行快照。
    # 旧口径只有 latest_auto（= 写盘前状态）⇒ 多期场景只撤得掉最后一期。
    prerun = core_backup.latest_prerun_backup(template_path)
    same = sum(1 for it in items if it["sameSource"])
    return {
        "items": items,
        "dir": core_backup.backup_dir(template_path),
        # 「撤销本次运行」的回退目标（前端据此显示"将回到哪一份"）
        "latestAutoName": os.path.basename(latest) if latest else None,
        "latestAutoDescribe": core_backup.describe_backup(latest) if latest else None,
        # 【2026-10-23】预运行快照（= 本次运行开始前）—— 撤销的**首选**目标
        "latestPrerunName": os.path.basename(prerun) if prerun else None,
        "latestPrerunDescribe": core_backup.describe_backup(prerun) if prerun else None,
        "sameSourceCount": same,
        "otherSourceCount": len(items) - same,
        "templateStem": os.path.splitext(os.path.basename(template_path))[0],
    }


def _resolve_backup(template_path: str, name: str) -> str:
    """把前端传来的 basename 解析成受管备份的**绝对路径**。

    只认同一次实时列举出来的名字 —— 这样路径穿越（`..\\..\\别人的文件.xlsm`）
    与"指向非受管文件"两类问题一次挡掉；比对用 basename，避免大小写/分隔符歧义。
    """
    from monitor_tool.core import backup as core_backup
    if not name or os.path.basename(name) != name:
        raise UnknownBackup(f"备份名不合法（只接受备份文件名，不接受路径）：{name}")
    for p in core_backup.list_backups(template_path):
        if os.path.basename(p) == name:
            return p
    raise UnknownBackup(f"备份不存在或不属于本汇总表：{name}")


def _ensure_template_free(template_path: str) -> None:
    """恢复/撤销前占用检查 → 统一抛 ``tplconfig.FileBusy``（HTTP 409，不是 500）。

    【2026-12-25 审查轮】core.backup 在占用时抛裸 RuntimeError，路由兜底成 500，
    用户看不到「关掉 WPS 再重试」的指引；按 repair_macro 的既有口径映射成 409。
    """
    # ADR-3-lazy: 仅恢复/撤销路径检查文件占用，按需引 monitor_tool
    from monitor_tool.core.common import file_is_locked
    if file_is_locked(template_path):
        raise tplconfig.FileBusy(
            "汇总表正被其它程序占用（可能已在 WPS/Excel 中打开）：%s\n"
            "请先关闭该文件后重试——否则恢复备份会覆盖 WPS 中尚未保存的改动。"
            % template_path)


def restore(template_path: str, name: str) -> dict[str, Any]:
    """用指定受管备份覆盖汇总表（恢复前自动另存当前版本）。"""
    from monitor_tool.core.backup import restore_from_backup
    bk = _resolve_backup(template_path, name)
    _ensure_template_free(template_path)
    res = restore_from_backup(template_path, bk)
    res["verb"] = "恢复"
    return res


def undo_last_append(template_path: str) -> dict[str, Any]:
    """撤销上次追加：回到最近一份自动备份（恢复前自动另存当前版本）。"""
    from monitor_tool.core.backup import undo_last_append as _impl
    _ensure_template_free(template_path)
    return _impl(template_path)


# --------------------------------------------------------------------------- #
# 「重跑某一期」（2026-10-24 · §96）
#
# 语义（先查实再定方案，见 core/rerun_period.py 文件头）：汇总表里每期一列、
# 期与期之间是**增量依赖链**，日报表只外链**工作区**（当前期的派生值）⇒
# 历史期的派生值没有物化 ⇒ 「只把那一期的格值改掉」既不自洽也重建不出报告。
# ⇒ 唯一数据自洽的做法：**回到该期之前的状态，把该期及其后续期次整段重跑**。
# --------------------------------------------------------------------------- #
def _norm_path(p: str) -> str:
    """路径归一（比较用）：绝对化 + Windows 大小写折叠。"""
    return os.path.normcase(os.path.abspath(str(p or "")))


def _find_source_record(template_path: str,
                        source: str | None = None) -> tuple[dict[str, Any] | None, str]:
    """找出可作为「重跑」来源的运行记录（返回 ``(记录, 记录文件路径)``）。

    口径：
    · 指定了 ``source``（运行记录**文件名**）⇒ 只认这一份（不接受路径，防穿越）；
    · 没指定 ⇒ 取**最新**一份「属于本汇总表**且**留了每轮快照」的记录
      （没留快照的旧记录**不能**当来源 —— 读不到 ≠ 可以重跑）。

    :param template_path: 汇总表绝对路径
    :param source: 运行记录文件名（可选）
    :return: ``(记录 dict | None, 记录路径)``；找不到时记录为 None
    """
    # ADR-3-lazy: 后端延迟引 monitor_tool（无 WPS 的机器也要起得来；本模块是纯 Python，不碰 WPS）
    from monitor_tool.core import run_record
    try:
        paths = run_record.list_run_records()
    except Exception:  # noqa: BLE001 - 读不到记录目录 = 没有记录
        return None, ""
    target = _norm_path(template_path)
    if source:
        want = os.path.basename(str(source))
        for p in paths:
            if os.path.basename(p) == want:
                rec = run_record.read_run_record(p)
                if not isinstance(rec, dict):
                    return None, ""
                # 【2026-12-25 审查轮】显式指定的运行记录也必须属于当前汇总表：否则可借
                # 他表记录的期次信息（且要到打开 WPS 后才发现快照不归本表而失败）。
                tp = str(rec.get("template_path") or "")
                if tp and _norm_path(tp) == target:
                    return rec, p
                return None, ""
        return None, ""
    for p in paths:
        rec = run_record.read_run_record(p)
        if not isinstance(rec, dict):
            continue
        tp = str(rec.get("template_path") or "")
        if tp and _norm_path(tp) == target and rec.get("rerun_points"):
            return rec, p
    return None, ""


def rerun_options(template_path: str, source: str | None = None) -> dict[str, Any]:
    """列出这份汇总表**可以重跑**的期次（供界面下拉）。

    :param template_path: 汇总表绝对路径
    :param source: 运行记录文件名（可选；默认取最新一份带快照的）
    :return: ``{"ok", "reason", "items", "source", "runRecord"}``
    """
    # ADR-3-lazy: 后端延迟引 monitor_tool（无 WPS 的机器也要起得来；本模块是纯 Python，不碰 WPS）
    from monitor_tool.core import rerun_period
    rec, path = _find_source_record(template_path, source)
    if rec is None:
        return {
            "ok": False,
            "reason": ("没有找到带「每轮快照」的运行记录——快照是本版之后的逐轮运行"
                       "才开始留的，更早的运行无法重跑某一期。"),
            "items": [],
            "source": "",
            "runRecord": "",
        }
    return {
        "ok": True,
        "reason": None,
        "items": rerun_period.list_rerun_options(rec),
        "source": os.path.basename(path) if path else "",
        "runRecord": path,
    }


def rerun_plan(template_path: str, round_no: Any,
               source: str | None = None) -> dict[str, Any]:
    """算出「重跑第 N 期」的执行计划（快照 + 要重跑的日期序列 + 轮数）。

    :param template_path: 汇总表绝对路径
    :param round_no: 目标期次（1 起）
    :param source: 运行记录文件名（可选）
    :return: :func:`core.rerun_period.plan_rerun` 的结果 + ``source`` / ``message``
    """
    # ADR-3-lazy: 后端延迟引 monitor_tool（无 WPS 的机器也要起得来；本模块是纯 Python，不碰 WPS）
    from monitor_tool.core import rerun_period
    rec, path = _find_source_record(template_path, source)
    if rec is None:
        return {
            "ok": False,
            "reason": ("没有找到带「每轮快照」的运行记录——快照是本版之后的逐轮运行"
                       "才开始留的，更早的运行无法重跑某一期。"),
            "roundNo": 0, "targetDate": "", "dates": [], "rounds": 0,
            "snapshot": "", "snapshotName": "", "source": "", "message": "",
        }
    plan = rerun_period.plan_rerun(rec, round_no)
    plan["source"] = os.path.basename(path) if path else ""
    plan["message"] = rerun_period.rerun_plan_message(plan)
    return plan


def macro_hint(status: dict[str, Any]) -> str | None:
    """把宏自检结果翻成一句给人看的话（无问题时返回 None）。"""
    if status.get("ok"):
        return None
    if not status.get("hasBin"):
        return "汇总表里没有宏（xl/JDEData.bin 缺失）—— 多半是被 Excel/WPS 另存过。可用「修补宏」重注入。"
    if not status.get("patched"):
        return "宏存在但未打补丁（期数上限/累计判别等修复缺失）。可用「修补宏」幂等修复。"
    return status.get("detail") or "宏状态异常，可用「修补宏」尝试修复。"


# 便于 api 层直接取模板路径
template_path_of = tplconfig.template_path_of
