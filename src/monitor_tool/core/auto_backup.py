# -*- coding: utf-8 -*-
"""受管自动备份的**创建 / 轮转 / 预运行快照**（2026-12-11 · 行数债拆分）。

从 ``core/macro_patch.py`` 原样搬出（只搬不改）：这两条写前路径与轮转策略
是 macro_patch 里体量最大、与宏补丁逻辑完全无关的一块。搬出后：

  · 定义（本文）= 单一事实源；``macro_patch`` 仍**再导出**同名符号 ⇒ 既有导入路径零改动；
  · 轮转常量（``AUTO_BACKUP_*`` / ``PRERUN_BACKUP_KEEP``）的**归属**也随函数搬到
    这里 —— 测试若 monkeypatch 常量，必须打到本模块（函数在这里解析全局名）。

【2026-12-11 · F1-2/F1-4】原子化与恢复源豁免也随本函数搬到这里（行为不变）。
"""
from __future__ import annotations

import contextlib
import datetime
import os
import shutil
import zipfile

# 备份保留策略（2026-09-02 全检 P1-5）。
#   原 keep=10：在「每天跑一次 + 偶尔保存配置」的频率下，回滚窗口只有 5~7 天；
#   用户隔一周发现数据错了，备份已被轮转删除，等于没有备份。
#   改为 **份数与总容量双重上限，先到先删**：
#     · 份数 30 —— 覆盖约一个月的日常使用；
#     · 总容量 2 GB —— 单个汇总表动辄数 MB~数十 MB，纯按份数在超大文件上会吃掉整块磁盘；
#     · 地板 5 —— 两个上限再怎么触发，也至少留 5 份，绝不清空（清空 = 备份形同虚设）。
AUTO_BACKUP_KEEP = 30
AUTO_BACKUP_MAX_TOTAL_BYTES = 2 * 1024 * 1024 * 1024
AUTO_BACKUP_MIN_KEEP = 5


def _backup_template_before_write(path: str, protect: str | None = None) -> str | None:
    """写模板前自动备份（时间戳命名）到同目录 backups/ 子目录。

    保留策略见 AUTO_BACKUP_KEEP / AUTO_BACKUP_MAX_TOTAL_BYTES（份数与总容量双上限）。
    返回备份路径；任何失败返回 None 且静默（备份失败不得阻断主写操作）。

    【2026-12-11 · F1-5′ 已知边界】本函数拿不到 ``RunResult``（调用点里有不带 ctx 的
    路径）⇒ 失败只落 ``_disk_log``，**不进摘要**；其余写前/预运行路径已把失败写进
    ``RunResult.backup_warnings``。要让这条也进摘要需改签名（连带三个调用点），
    当前按既定决策不做。

    ``protect``：本次操作**选中的那个备份文件名**（恢复路径专用）。
    轮转时绝不删除它 —— 否则「池满 30 份 + 用户手选最旧那份」会在 copy 之前
    把恢复源删掉（FileNotFoundError）。默认 None = 行为逐字不变。"""
    try:
        if not path or not os.path.exists(path):
            return None
        d = os.path.dirname(os.path.abspath(path))
        bk = os.path.join(d, "backups")
        os.makedirs(bk, exist_ok=True)
        ts = datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        name, ext = os.path.splitext(os.path.basename(path))
        dst = os.path.join(bk, f"{name}.自动备份_{ts}{ext}")
        # 【2026-12-11 · F1-2】先写**同目录**临时名再 os.replace：
        # 磁盘满 / 断电时留下的是临时件，而不是「截断的正式备份」被轮转池当成回滚点。
        # ⚠ 临时件必须与 dst 同目录（跨卷的 os.replace 不是原子操作）；
        #   临时名不含「.自动备份_」标记 ⇒ _rotate_auto_backups 不会把它当成备份。
        tmp = dst + ".__bk_tmp__"
        try:
            shutil.copy2(path, tmp)
            os.replace(tmp, dst)
        except Exception:
            with contextlib.suppress(OSError):
                os.remove(tmp)      # 失败必须清临时件，否则盘上多一个半截图
            raise
        _rotate_auto_backups(bk, name, protect=protect)
        return dst
    except Exception:  # noqa: BLE001 - 既有契约：备份失败返回 None 且静默（不得阻断主写）
        return None


def _rotate_auto_backups(bk_dir: str, name_prefix: str, keep: int | None = None,
                         marker: str = "自动备份", protect: str | None = None) -> None:
    """轮转同名前缀的备份：先按份数、再按总容量，但永不低于最小保留份数。

    文件按名倒序 = 时间倒序（文件名含 %Y%m%d-%H%M%S-%f 时间戳），
    因此**从列表尾部删**删的就是最老的。
    【2026-09-02 全检 P1-5 半项】增加 marker 参数：预运行备份（.预运行_）
    复用同一轮转逻辑，但独立于 .自动备份_ 池、份数上限更小。
    """
    keep = AUTO_BACKUP_KEEP if keep is None else keep
    # 轮转是**纯 housekeeping**：备份此刻已成功落盘（本函数返回值不参与任何判定），
    # 轮不过去只意味着多留几份旧备份，且下一次调用会重试。抑制整段即可 —— 留痕
    # 反而会在每次保存时刷屏，把真告警淹掉。
    with contextlib.suppress(Exception):
        pat = f"{name_prefix}.{marker}_"
        files = [f for f in os.listdir(bk_dir)
                 if f.startswith(pat) and f.lower().endswith(".xlsm")]
        files.sort(reverse=True)

        def _drop(f: str) -> bool:
            try:
                os.remove(os.path.join(bk_dir, f))
                return True
            except Exception:  # noqa: BLE001 - 删不动只影响多留几份，不是失败
                return False

        # 1) 份数上限
        for old in files[keep:]:
            if protect is not None and old == protect:
                continue        # 【F1-4】本次恢复选中的源：绝不删
            if _drop(old):
                files.remove(old)

        # 2) 总容量上限：从最老往回删，直到总大小回落或触到地板
        while len(files) > AUTO_BACKUP_MIN_KEEP:
            total = 0
            for f in files:
                try:
                    total += os.path.getsize(os.path.join(bk_dir, f))
                except OSError:
                    pass
            if total <= AUTO_BACKUP_MAX_TOTAL_BYTES:
                break
            oldest = files.pop()
            if protect is not None and oldest == protect:
                # 【F1-4】最老的就是恢复源 ⇒ 放回并停止（continue 会因列表已变而死循环）。
                # 代价是容量可临时超限一份：宁可多留，不删恢复源。
                files.append(oldest)
                break
            if not _drop(oldest):
                break       # 删不动（被占用/只读）就停，避免死循环


# 【2026-09-02 全检 P1-5 半项】预运行备份保留份数：独立于 .自动备份_ 池，
# 只为「整轮跑废了回到运行前」这一个场景服务，5 份足够覆盖最近 5 次逐轮运行。
PRERUN_BACKUP_KEEP = 5


def _backup_template_prerun(path: str) -> str | None:
    """逐轮运行首轮前另存一份 .预运行_ 快照（独立于 .自动备份_ 轮转池）。

    ## 为什么自动备份不够、非要单设预运行池
      .自动备份_ 是「每次写盘前」的滚动快照，保留 30 份、按份数+总容量轮转。
      逐轮一次运行会对同一文件写盘多次，跑完后 .自动备份_ 里全是**运行中途**
      的状态——想回到「本次运行开始前」的那一份，早已被轮转挤掉。
      .预运行_ 独立命名、独立轮转（keep=5），保证任何时刻都有最近 5 次运行的
      干净起点可回滚。

    返回备份路径；失败返回 None（调用方告警后继续，写盘仍有 .自动备份_ 兜底）。
    """
    try:
        if not path or not os.path.exists(path):
            return None
        d = os.path.dirname(os.path.abspath(path))
        bk = os.path.join(d, "backups")
        os.makedirs(bk, exist_ok=True)
        ts = datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        name, ext = os.path.splitext(os.path.basename(path))
        dst = os.path.join(bk, f"{name}.预运行_{ts}{ext}")
        # 与 _backup_template_before_write 同口径：先写同目录临时件再 os.replace；
        # 失败只留临时件（随即清掉），不会留下「截断的 .预运行_」被 undo 当成最新快照。
        tmp = dst + ".__prerun_tmp__"
        try:
            shutil.copy2(path, tmp)
            os.replace(tmp, dst)
        except Exception:
            with contextlib.suppress(OSError):
                os.remove(tmp)
            raise
        _rotate_auto_backups(bk, name, keep=PRERUN_BACKUP_KEEP, marker="预运行")
        return dst
    except Exception:  # noqa: BLE001 - 备份是旁路：失败返回 None，调用方告警后继续
        return None



def assert_backup_zip_intact(bk_path: str) -> None:
    """恢复前完整性校验：坏源不得原子覆盖到好文件（F1-3 · 2026-12-11）。

    只验 zip 结构（``testzip`` 是 C 级、够快）：备份是 xlsm，结构性损坏在这里拦下。
    文案必须**点名损坏的备份文件名**，且明说「当前汇总表未被修改」。
    """
    try:
        with zipfile.ZipFile(bk_path) as z:
            bad = z.testzip()
            if bad is not None:
                raise RuntimeError(
                    f"备份文件已损坏（部件 {bad!r} 无法解压），已拒绝恢复："
                    f"{os.path.basename(bk_path)}\n"
                    "请在备份列表里改选另一份；当前汇总表未被修改。")
    except zipfile.BadZipFile:
        raise RuntimeError(
            f"备份文件不是有效的 xlsm（zip 结构损坏），已拒绝恢复："
            f"{os.path.basename(bk_path)}\n"
            "请在备份列表里改选另一份；当前汇总表未被修改。")
