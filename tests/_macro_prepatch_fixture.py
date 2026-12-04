# -*- coding: utf-8 -*-
"""宏备份夹具的**单一选取口径**（§162 轮 · CI 抖动根因修复）。

为什么要有这个文件（一句话）
--------------------------
`data/backups/模板.xlsm.宏备份_*.xlsm` 是四份测试共用的夹具源，而它们原来各自
写了一句 ``sorted(glob(...), key=os.path.getmtime, reverse=True)`` —— **按修改时间挑最新的那个**。

踩到的现场（CI 独有、且**抖动**）
------------------------------
本机备份文件的 mtime 就是真实 chronology ⇒ "最新"确实是有锚点的那份 ⇒ 绿。
CI 的 `data/` 由夹具镜像**整体复制**注入（`cp -r` 不保时间戳）⇒ 镜像里所有文件
mtime **完全相同** ⇒ mtime 排序退化成**全等** ⇒ 稳定排序保持的是 `glob()` 的目录枚举顺序，
而那个顺序在两台机 / 两次运行之间不保证一致 ⇒ 于是可能挑到
`模板.xlsm.宏备份_1785995752.xlsm`（**锚点已缺损**的那份，JS 无法被重打）⇒
两条用例当场判红，而同一提交重跑又可能绿。⇒ 这与工程陷阱清单 **A13**（工作树 sha
跨机两种指纹）**同型**：**把"环境提供的稳定性"当成判据输入**。

本文件的口径（两处一起做才算修完）
--------------------------------
1. **排序按文件名里的 epoch**（文件名自描述、跨机一致），不再用 mtime；
2. **按内容筛**：只有真正满足"未打补丁 + 锚点完好（可被重打）"的备份才算候选，
   不满足的**跳过并记入 rejected 明细**，而不是挑中它再断言死。
   ⇒ 判别力不降级：没有任何候选合格时，调用方仍拿到显式的 None + 明细，**照旧判红**
     （fail-closed），只是不再"因为挑错人就判红"。

用法见 `tests/test_template_macro.py` 的 `_unpatched_no_rels_copy` /
`test_recog_functions_injected_inside_codetext` / `test_shift_snapshot_two_phase_for_buggy_roll`
与 `tests/test_run_core_fake.py`。
"""
from __future__ import annotations

import os
import re
import zipfile

__all__ = ["BACKUP_GLOB", "describe_rejections", "pick_prepatch_backup", "read_backup_js"]

#: 夹具源的文件名模式（`<epoch>` 是备份时刻，10 位，字典序 == 数值序）
BACKUP_GLOB = "模板.xlsm.宏备份_*.xlsm"

_EPOCH_RE = re.compile(r"宏备份_(\d+)")


def _sort_key(name: str) -> tuple[int, str]:
    """按文件名里的 epoch **降序**（最新优先，与原意图一致）；解析不出 epoch 的排在最后。

    ⚠ 不用 `os.path.getmtime`：CI 注入的夹具目录里所有文件时间戳相同，
      mtime 排序会退化成目录枚举顺序 ⇒ **跨机 / 跨次运行不稳定**（本文件存在的理由）。
    """
    m = _EPOCH_RE.search(os.path.basename(name))
    return (-(int(m.group(1)) if m else 0), os.path.basename(name))


def read_backup_js(tm, path: str):
    """读出备份里的宏 JS（公开：新用例要能独立核对往返编码后的内容）；缺 `BIN` 部件 / 打不开 / 解码失败 ⇒ ``None``（调用方记为拒绝原因）。"""
    try:
        with zipfile.ZipFile(path) as zb:
            if tm.BIN not in zb.namelist():
                return None
            return tm.decode_bin(zb.read(tm.BIN))
    except Exception:  # noqa: BLE001 —— 夹具源坏损属于"该候选不可用"，不是本守卫的判红对象
        return None


def pick_prepatch_backup(backups_dir: str, tm, *, require_repatchable: bool = True,
                         must_not_contain: str | None = None,
                         require_recog_patchable: bool = False) -> dict:
    """在 `backups_dir` 里挑一个合适的 pre-patch 宏备份。

    参数都按**内容**判定，绝不依赖时间戳：

    * ``require_repatchable``：该 JS 必须能被 ``tm.patch_macro_incr`` 重打成
      ``is_patched=True``（= 锚点完好）。关掉它就只能保证"未打补丁"，
      那些锚点缺损的备份会被选中 —— 那正是 CI 抖动的来源。
    * ``must_not_contain``：JS 里**不得**含该子串（例如 ``tm.RECOG_VER``，
      T7 要的是"还没注入识别函数"的备份）。
    * ``require_recog_patchable``：重打结果还必须真的把 RECOG 分支打到
      ``rep["recog"] == "patched"``（T7 用例的绿色极需要这一条）。

    返回 ``{"path": str|None, "js": str|None, "examined": int, "rejected": [(名字, 原因)]}``。
    挑不出合格候选时 ``path`` / ``js`` 是 ``None`` —— **调用方必须显式判红并把
    ``describe_rejections(...)`` 写进断言文案**，不许静默少验（铁律 2）。
    """
    examined = 0
    rejected: list[tuple[str, str]] = []
    try:
        names = [os.path.join(backups_dir, fn)
                 for fn in os.listdir(backups_dir) if fn.endswith(".xlsm")
                 and _EPOCH_RE.search(fn) and fn.startswith("模板.xlsm.宏备份_")]
    except OSError as exc:
        return {"path": None, "js": None, "examined": 0,
                "rejected": [("<目录>", "目录读不出：%r" % exc)]}
    for path in sorted(names, key=_sort_key):
        examined += 1
        base = os.path.basename(path)
        js = read_backup_js(tm, path)
        if js is None:
            rejected.append((base, "缺 %s 部件或解码失败" % tm.BIN))
            continue
        if tm.is_patched(js):
            rejected.append((base, "已打补丁（要的是 pre-patch 态）"))
            continue
        if must_not_contain and must_not_contain in js:
            rejected.append((base, "已含 %r（该标记必须在之后）" % must_not_contain))
            continue
        if require_repatchable or require_recog_patchable:
            out, rep = tm.patch_macro_incr(js)
            if require_repatchable and not tm.is_patched(out):
                rejected.append((base, "锚点已缺损：重打后 is_patched=False"))
                continue
            if require_recog_patchable and (rep or {}).get("recog") != "patched":
                rejected.append((base, "重打后 recog 未落到 patched"))
                continue
        return {"path": path, "js": js, "examined": examined, "rejected": rejected}
    return {"path": None, "js": None, "examined": examined, "rejected": rejected}


def describe_rejections(pick: dict, backups_dir: str) -> str:
    """把"看了几个、各为什么不合格"压成一行，供断言文案用（失败时要能定位，不要只说没有）。"""
    rej = pick.get("rejected") or []
    detail = "; ".join("%s→%s" % (n, why) for n, why in rej[:6])
    return ("目录 %s：看了 %d 个宏备份，%d 个不合格%s"
            % (backups_dir, pick.get("examined", 0), len(rej),
               "（%s%s）" % (detail, "…" if len(rej) > 6 else "") if detail else ""))
