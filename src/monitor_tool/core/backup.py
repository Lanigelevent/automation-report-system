"""汇总表备份的列举 / 描述 / 恢复（FR-13 历史备份 · FR-15 撤销上次追加）。

**为什么独立成模块**：这套逻辑原先只存在于 `app_helpers.py`（该模块 import tkinter），
Web 后端无法复用 → 按项目红线「杜绝 Web 侧复制一份业务逻辑」，下沉到 core 由两端共用。
`app_helpers` 保留同名转发，既有导入路径不变。

三类受管备份（都落在「汇总表所在目录/backups/」）：
  · ``.自动备份_`` —— 每次**写模板前**自动生成（轮转保留最近 30 份 / 总量 2GB / 至少 5 份）
  · ``.预运行_``   —— 运行前的整表快照
  · 其余文件名    —— **不是**本工具的备份，一律不认（避免把用户自己的文件当备份恢复掉）

⚠ 「撤销上次追加」与「历史备份恢复」是**同一个核心**：前者只是"取最新那份自动备份"。
   两者恢复前都会先把**当前版本**另存一份，因此操作可链式回退，不会把状态弄丢。
"""
from __future__ import annotations

import contextlib
import datetime
import os
import shutil
from typing import Any

# 写前备份的创建/轮转已下沉到 core/auto_backup.py（2026-12-11 行数债拆分）：
# 依赖方向 backup → auto_backup（单向）；恢复侧只消费备份与完整性校验。
from monitor_tool.core.auto_backup import (
    _backup_template_before_write,
    assert_backup_zip_intact,
)

# 受管备份的两类标记（与 macro_patch._backup_template_before_write 的命名同源）
MARKER_AUTO = ".自动备份_"
MARKER_PRERUN = ".预运行_"
MARKERS = (MARKER_AUTO, MARKER_PRERUN)

# 备份类型的**用户可见名称**（单一事实源）。
#
# 【2026-10-22 统一】此前同一个事实有**三套说法**，且桌面时间轴还只认一个
# 生产**从不产出**的标记：
#   · ``describe_backup``  → 非自动备份一律叫「备份」（预运行快照也被叫「备份」）
#   · ``backup_info``      → 叫「预运行快照」
#   · 桌面时间轴 ``backup_line`` → 叫「预操作快照」，且只按「``.预操作_``」解析时间戳
# ⇒ 生产真正写出的「``.预运行_``」快照在时间轴上显示「**时间未知**」
# ⇒ 用户**无法按时间挑备份**——而"挑对备份"正是这个时间轴存在的唯一理由。
#
# 标记与名称都必须**只有一处定义**（本模块）⇒ 桌面端只消费，不各自抄一份。
# 判据见 tests/test_backup_restore_safety.py 与 tests/test_backup_line_summary.py。
KIND_AUTO = "写前自动备份"
KIND_PRERUN = "预运行快照"
KIND_OTHER = "备份"


def backup_dir(template_path: str) -> str:
    """备份目录：汇总表同目录下的 ``backups/``。"""
    return os.path.join(os.path.dirname(os.path.abspath(template_path)), "backups")


def backup_kind(bk_path: str) -> str:
    """备份的**类型名**（用户可见）：写前自动备份 / 预运行快照 / 备份。

    类型只由**文件名里的受管标记**决定，不受其它因素影响。
    """
    stem = os.path.splitext(os.path.basename(bk_path))[0]
    if MARKER_AUTO in stem:
        return KIND_AUTO
    if MARKER_PRERUN in stem:
        return KIND_PRERUN
    return KIND_OTHER


def source_name(bk_path: str, with_ext: bool = False) -> str:
    """备份的**来源文件名**（受管标记之前的那一段）。

    ⚠ ``with_ext`` 的差别**不是**笔误，两个口径各有用途：
      · ``with_ext=True`` —— 给人看的（「来源文件：汇总表.xlsm」）；
      · ``with_ext=False`` —— **比较键**（``backup_info["sourceName"]``）：
        Web 端 ``tplops.list_backups`` 用 ``splitext(...)[0]`` 与它比对来算
        ``sameSource``。两处口径若不一致（一个带扩展名一个不带）⇒
        ``sameSource`` **恒为 False** ⇒ 前端把**每一份**备份都标成「来源不同」。
    """
    name = os.path.basename(bk_path)
    stem, ext = os.path.splitext(name)
    for marker in MARKERS:
        if marker in stem:
            stem = stem.split(marker, 1)[0]
            break
    return stem + ext if with_ext else stem


def list_backups(template_path: str) -> list[str]:
    """列出该汇总表的全部受管备份，**新 → 旧**。

    按**文件名**倒序而非 mtime：文件名里含 ``%Y%m%d-%H%M%S-%f`` 时间戳，
    而备份是 ``shutil.copy2`` 复制的、mtime 会被改成复制时刻（原实现注释已记录这个坑）。
    """
    out: list[str] = []
    d = backup_dir(template_path)
    if not os.path.isdir(d):
        return out
    try:
        names = os.listdir(d)
    except OSError:
        return out
    for fn in names:
        if not fn.lower().endswith(".xlsm"):
            continue
        if not any(m in fn for m in MARKERS):
            continue            # 不是本工具的备份：绝不列出来给用户恢复
        p = os.path.join(d, fn)
        if os.path.isfile(p):
            out.append(p)
    out.sort(key=lambda p: os.path.basename(p), reverse=True)
    return out


def latest_auto_backup(template_path: str) -> str | None:
    """最新一份**自动备份**（不含预运行快照）—— 「撤销上次追加」的回退目标。"""
    d = backup_dir(template_path)
    if not os.path.isdir(d):
        return None
    name = os.path.splitext(os.path.basename(template_path))[0]
    pat = name + MARKER_AUTO
    try:
        files = [f for f in os.listdir(d) if f.startswith(pat) and f.lower().endswith(".xlsm")]
    except OSError:
        return None
    if not files:
        return None
    files.sort(reverse=True)
    return os.path.join(d, files[0])


def parse_backup_stamp(bk_path: str) -> datetime.datetime | None:
    """从备份文件名解析时间戳（``...自动备份_YYYYMMDD-HHMMSS-ffffff.xlsm``）。

    解析失败返回 None —— 调用方回退到文件 mtime，**绝不因为名字怪就拒绝恢复**。
    """
    import re
    base = os.path.splitext(os.path.basename(bk_path))[0]
    m = re.search(r"(\d{8})-(\d{6})(-\d+)?$", base)
    if not m:
        return None
    try:
        return datetime.datetime.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M%S")
    except ValueError:
        return None


def describe_backup(bk_path: str) -> str:
    """把一份备份描述成**能据以决策**的信息（多行文本）。

    仅显示文件名（如 ``汇总表.自动备份_20260901-143512-887431.xlsm``）用户看不出
    "这是多久以前的、属于哪个文件、多大" —— 等于让人盲签一个覆盖当前模板的破坏性操作。
    任一项取不到就省略该项，**不虚构**。
    """
    if not bk_path:
        return "（无备份）"

    # 【2026-10-22 统一到单一事实源】此前这里只按 MARKER_AUTO 切分 ⇒ **预运行快照**
    # 的「来源文件」显示成整串文件名（如「汇总表.预运行_20261022-153432-768954」），
    # 根本不是来源文件名；类型也只分两档（预运行快照被叫成「备份」）。
    src_name = source_name(bk_path, with_ext=True)
    kind = backup_kind(bk_path)

    ts = parse_backup_stamp(bk_path)
    if ts is None:
        try:
            ts = datetime.datetime.fromtimestamp(os.path.getmtime(bk_path))
        except OSError:
            ts = None

    size_txt = ""
    try:
        sz = os.path.getsize(bk_path)
        size_txt = "%.1f KB" % (sz / 1024.0) if sz < 1024 * 1024 else "%.1f MB" % (sz / 1024.0 / 1024.0)
    except OSError:
        pass

    lines = [f"来源文件：{src_name}"]
    if ts is not None:
        lines.append("备份时间：{}".format(ts.strftime("%Y年%m月%d日 %H:%M:%S")))
        try:
            delta = datetime.datetime.now() - ts
            secs = int(delta.total_seconds())
            if delta.days > 0:
                age = f"{delta.days} 天前"
            elif secs >= 3600:
                age = f"{secs // 3600} 小时前"
            elif secs >= 60:
                age = f"{secs // 60} 分钟前"
            else:
                age = "刚刚"
            lines.append(f"距今：{age}")
        except (OverflowError, OSError, ValueError):
            pass
    if size_txt:
        lines.append(f"大小：{size_txt}")
    lines.append(f"类型：{kind}")
    return "\n".join(lines)


def backup_info(bk_path: str) -> dict[str, Any]:
    """结构化版本的备份摘要（供 JSON 接口；字段缺就缺，不编造）。"""
    ts = parse_backup_stamp(bk_path)
    if ts is None:
        try:
            ts = datetime.datetime.fromtimestamp(os.path.getmtime(bk_path))
        except OSError:
            ts = None
    try:
        size = os.path.getsize(bk_path)
    except OSError:
        size = None
    return {
        "name": os.path.basename(bk_path),
        "path": bk_path,
        # 【2026-10-22】类型与来源名都改走 core 的**单一事实源**：
        #   · kind：此前「非自动备份」一律叫「预运行快照」——把**不受管**的文件也
        #     说成预运行快照（口径不实）；
        #   · sourceName：此前只切 MARKER_AUTO（预运行快照会带上整串时间戳），
        #     且**不带扩展名**——后者是**必须**的：Web 端 tplops.list_backups 用
        #     splitext(...)[0] 与它比对算 sameSource，两处口径不一致 ⇒ 恒为 False。
        "kind": backup_kind(bk_path),
        "at": ts.isoformat(timespec="seconds") if ts else None,
        "sizeMb": (size / 1048576.0) if size is not None else None,
        "sourceName": source_name(bk_path),
        "describe": describe_backup(bk_path),
    }


def restore_from_backup(template_path: str, bk_path: str) -> dict[str, Any]:
    """用指定备份覆盖汇总表。**恢复前先把当前版本另存一份**，因此可链式回退。

    返回 ``{"restored": True, "backup": 覆盖所用的备份, "preBackup": 恢复前的自动备份}``。
    失败抛异常（调用方据此给用户明确原因）。
    """
    if not os.path.isfile(bk_path):
        raise FileNotFoundError(f"备份文件不存在：{bk_path}")
    if not os.path.isfile(template_path):
        raise FileNotFoundError(f"汇总表不存在：{template_path}")

    # 2026-10-06（B3 修复）：补占用检查。`shutil.copy2` 在拿到共享句柄时会**成功** ——
    # 汇总表正在 WPS/Excel 里打开且有未保存改动时，恢复备份会把它静默覆盖；
    # 拿到独占句柄时又只会抛出 `PermissionError: [Errno 13]` 这种不像人话的错。
    # 其它写路径（config_io / random_inject / save_full_config）都先查，这里曾漏掉。
    from monitor_tool.core.common import file_is_locked

    if file_is_locked(template_path):
        raise RuntimeError(
            f"汇总表正被其它程序占用（可能已在 WPS/Excel 中打开）：{template_path}\n"
            "请先关闭该文件后重试——否则恢复备份会覆盖 WPS 中尚未保存的改动。")

    # 【F1-3】校验必须在 pre-backup 之前：轮转（keep=30）不得为好版本让路给坏源。
    assert_backup_zip_intact(bk_path)

    # 【2026-12-11 · F1-4】把本次选中的恢复源交给轮转保护：池满 30 份时，
    # pre-backup 触发的轮转不得删掉它（否则 copy2 在删掉之后才发生 ⇒ FileNotFoundError）。
    pre = _backup_template_before_write(
        template_path, protect=os.path.basename(bk_path))  # 先保全当前版本（并保护恢复源）
    # 【2026-10-23 · 开发者审查 F7】**原子替换**，不用 copy2 直接覆写。
    #
    # 为什么：`shutil.copy2(bk_path, template_path)` 是「打开目标 → 逐块写」，
    # 中途断电 / 磁盘满 ⇒ 汇总表留下一个**截断文件**（用户看到的是"汇总表打不开"，
    # 而真正的错因是"恢复动作把文件写坏了"）。同仓 `core/template_patch.py` 的
    # zip 重写路径早已用 `os.replace` 做原子替换 ⇒ 这里是**同一套口径**。
    #
    # ⚠ 临时文件必须与目标**同目录**（跨卷的 os.replace 不是原子操作）。
    tmp = template_path + ".__restore__"
    try:
        shutil.copy2(bk_path, tmp)
        os.replace(tmp, template_path)
    except Exception:
        # 失败必须清掉临时文件（否则盘上多一个半截的"汇总表.__restore__"）
        with contextlib.suppress(OSError):
            os.remove(tmp)
        raise
    return {"restored": True, "backup": os.path.basename(bk_path), "preBackup": pre}


def restore_result_message(pre_backup: str | None) -> str:
    """恢复/撤销完成后的**用户提示**（单一权威源；桌面端与 Web 端共用）。

    ⚠ ``pre_backup`` 为空 = 恢复前的自动备份**没能生成**（磁盘满 / 备份目录不可写等）
    ⇒ 本次覆盖**无法再撤销**。此时必须**如实**告知，不能沿用成功文案里的
    「可再次撤销回到」—— 那会让用户以为还有退路，实际已经没有了。

    【2026-10-22 · 一处说谎的修复】桌面端（``app_window._restore_from_backup``）
    此前**无条件**弹「已用备份恢复汇总表。当前版本已额外备份，可再次撤销回到。」，
    而 ``preBackup`` 为空时这句话是**假的**。对照 Web 端（``TemplateOps.tsx``）当时
    已经按 ``r.preBackup`` 分支处理 ⇒ 同一件事、两个界面、两种说法，桌面端在说谎。
    ⇒ 结论：**成功文案与失败文案都由本函数给**，两端都不再自己编。

    【为什么放在 core】桌面端属 ADR-7 冻结层（行数只许减不许增），而这段是
    **用户直接看到的话** ⇒ 按本仓既有惯例下沉到 core，冻结层只留一个转发。
    """
    if pre_backup:
        return "已用备份恢复汇总表。当前版本已额外备份，可再次撤销回到。"
    return ("已用备份恢复汇总表。\n\n"
            "⚠ 但**恢复前的自动备份没有生成成功**（磁盘空间不足、或备份目录不可写等）"
            "——本次恢复**无法再撤销**。\n"
            "请立即手动另存当前文件，再做其它操作。")


def latest_prerun_backup(template_path: str) -> str | None:
    """最新一份**预运行快照**（``.预运行_``）—— 「回到**本次运行开始前**」的回退目标。

    为什么需要它（2026-10-23 · 真实用户审查 F5）
    ----------------------------------------------
    多期运行时**每次写盘前**都会生成一份 ``.自动备份_`` ⇒ 滚动池里全是
    **运行中途**的状态 ⇒ 「撤销上次追加」若只取**最新一份自动备份**，
    实际只回退**最后一期**的写入，前面 29 期还在文件里
    ⇒ 用户**误以为已回滚** ⇒ 继续叠加操作（真实用户审查 F5 实测确认）。

    ⇒ 而 ``.预运行_`` 快照是**本次运行开始前**的干净起点（2026-10-23 起
    单趟与逐轮**两条路径都建**，见 ``core/run_core.py::_run_single``）
    ⇒ 取它 ⇒ 一次撤掉**整轮**的追加。
    """
    d = backup_dir(template_path)
    if not os.path.isdir(d):
        return None
    name = os.path.splitext(os.path.basename(template_path))[0]
    pat = name + MARKER_PRERUN
    try:
        files = [f for f in os.listdir(d) if f.startswith(pat) and f.lower().endswith(".xlsm")]
    except OSError:
        return None
    if not files:
        return None
    files.sort(reverse=True)
    return os.path.join(d, files[0])


def undo_last_append(template_path: str) -> dict[str, Any]:
    """「撤销上次追加」：**优先回到本次运行开始前**；无预运行快照才退回旧口径。

    为什么改口径（2026-10-23 · 真实用户审查 F5）
    --------------------------------------------
    旧口径取「最新一份 ``.自动备份_``」⇒ 多期场景下**只撤掉最后一期**，
    用户却以为整轮都撤了 ⇒ 误以为已回滚 = 误操作继续叠加。

    ⇒ 现在：
      · 有 ``.预运行_`` 快照 ⇒ 回到**本次运行开始前**（一次撤掉整轮）；
      · 没有 ⇒ 退回旧口径，但**必须明说**「只撤掉了最后一次写盘前的状态，
        整轮未撤」⇒ 不许让用户误以为已经回滚干净。
    """
    bk = latest_prerun_backup(template_path)
    if bk:
        res = restore_from_backup(template_path, bk)
        res["verb"] = "撤销"
        res["scope"] = "本次运行"
        return res
    bk = latest_auto_backup(template_path)
    if not bk:
        # 【2026-10-22 措辞修正】原话「（backups/ 为空）」**在多数失败场景里是错的**：
        # backups/ 可能**躺着别的表**的备份（用户给汇总表改过文件名就会这样），
        # 却把用户引去「去执行一次写操作」——方向完全不对。
        raise FileNotFoundError(
            "未找到当前汇总表的自动备份：backups/ 里可能只有**其它表**的备份"
            "（汇总表改过文件名就会出现这种情况），也可能尚未执行过写操作，"
            "或备份已被轮转清理。")
    res = restore_from_backup(template_path, bk)
    res["verb"] = "撤销"
    res["scope"] = "最后一次写盘前"
    res["scopeWarning"] = (
        "本次**没有**预运行快照 ⇒ 只能退回到**最后一次写盘前**的状态，"
        "本次运行的**更早几期仍在文件里**（未撤干净）。"
        "若要整轮撤干净，请在时间轴上选一份「预运行快照」恢复。")
    return res
