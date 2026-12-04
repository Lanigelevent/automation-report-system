# -*- coding: utf-8 -*-
"""T3-b 历史归档清理：**默认只预演、显式才删**（删用户磁盘上的东西必须留人工确认位）。

为什么需要这个工具（2026-10-20）
------------------------------
实测磁盘压力**不在日志**（`logs/` 一个月才 14 MB，可忽略），而在**发版产物的归档**：
`dist/archive` 1.65 GB + `release/archive` 717 MB ≈ **2.4 GB**。
⇒ 第一个动作是给"旧安装器 / 旧 zip"定**保留期**，而不是给日志加轮转。

**三处归档的语义不同**（混在一起清就会删错东西）：

| 位置 | 是什么 | 本工具口径 |
|---|---|---|
| `dist/archive/<目录>/` | **旧安装器**（每个 ~23 MB；目录名 = 移走它的那次发版版本，文件名 = 安装器自身版本） | 按**文件名版本号分组**，保留最近 **5** 个版本（同版本同进同出）；候选认「`.exe` **或** PE 文件头（MZ）」 |
| `release/archive/` | **旧发版 zip**（每个 ~44 MB） | 保留最近 **3** 个（`--keep-release` 可改） |
| `logs/` | 运行日志 / 真机证据 | **不删**（`--keep-logs-days 0` = 默认不设上限）；⚠ `logs/e2e_evidence.json` 是**判定凭据**，**永不删** |

🔴 **红线**（不可越过）：
- **不碰 `data/`**（用户业务数据；归档只做副本+索引，原件不动）；
- **不碰当前版本的产物**（`dist/` 顶层的 exe + 同构建号安装器、`release/` 当前 zip）；
- 默认**只打印计划、不删**；真删必须显式 `--apply`，且**先写清单**到 `logs/` 留痕。

跑法::

    # ① 预演（默认，不删任何东西）
    web/backend/.venv/Scripts/python.exe tools/_plan_archive_cleanup.py
    # ② 真删（需你拍板后执行；会先写清单）
    web/backend/.venv/Scripts/python.exe tools/_plan_archive_cleanup.py --apply

退出码：0 = 预演/执行完成（**"没东西可删"也是 0**）；1 = 出错。
"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
from pathlib import Path
import shutil
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)

DIST_ARCHIVE = os.path.join(_ROOT, "dist", "archive")
RELEASE_ARCHIVE = os.path.join(_ROOT, "release", "archive")
EVIDENCE = os.path.join("logs", "e2e_evidence.json")

# ---------------------------------------------------------------------------
# **已拍板的保留期口径**（2026-10-25 · 维护者拍板 ⇒ 见 docs/TODO.md 的 T3-b）
# ---------------------------------------------------------------------------
# ① `dist/archive/`（旧安装器）：保留**最近 5 个版本**（同版本整体留/整体删）
# ② `release/archive/`（旧发版 zip）：保留**最近 3 个**
# ③ `logs/`：**不设上限**（14 MB/月，可忽略）⇒ 但**真机证据文件永不删**（判定凭据）
#
# ⚠ 这三个数字是**单一事实源**：CLI 默认值取自这里，发版流水线的自动清理也用它
#   ⇒ 想改口径 = 改这里 + 同步 `tests/test_archive_cleanup_plan.py` 的断言
#   （测试会钉住这三个值 ⇒ 改口径必然被看见，不会"悄悄变了"）。
KEEP_DIST = 5
KEEP_RELEASE = 3
KEEP_LOGS_DAYS = 0


def _dir_size_mb(path: str) -> float:
    total = 0
    for dirpath, _dirs, names in os.walk(path):
        for n in names:
            try:
                total += os.path.getsize(os.path.join(dirpath, n))
            except OSError:
                pass
    return total / (1024.0 * 1024.0)


def _file_size_mb(path: str) -> float:
    try:
        return os.path.getsize(path) / (1024.0 * 1024.0)
    except OSError:
        return 0.0


def _is_pe_binary(path: str) -> bool:
    """判断文件是不是 **PE 可执行文件**（MZ 文件头）。

    🔴 **为什么不能只看扩展名**（2026-10-25 实测踩到）：
    ``dist/archive/`` 里躺着一个叫 ``2026.10.14.1630`` 的 **24.2 MB 无扩展名** 文件，
    读头两字节是 ``MZ`` ⇒ 它**就是**一个旧安装器（早期流程改名留下的）。
    原口径只认 ``*.exe`` ⇒ 它**永远不在删除计划内** ⇒ 工具"清掉了 1.6 GB 却把这个
    漏网件留在原地" ⇒ 与本工具的存在意义**正好相反**（清理工具自己漏掉最大的那类）。

    ⇒ 候选判定放宽为「扩展名是 .exe **或** 文件头是 MZ」。
    只读**前 2 字节** ⇒ 对几百个文件的开销可忽略。
    """
    try:
        with open(path, "rb") as fh:
            return fh.read(2) == b"MZ"
    except OSError:
        return False


def _sort_key(name: str) -> tuple:
    """按**版本号数值**排序（⚠ 不是字符串比较）。

    实测坑：字符串比较下 ``"2026.9.6" > "2026.10.13"``（'9' > '1'）⇒
    用字符串排序"保留最近 N 个"会**把九月的当新的留下、把十月的当旧的删掉**
    ⇒ 恰恰删掉**最新**的产物。本工具要删用户磁盘上的东西 ⇒ 必须按数值排序。

    取名里的全部数字段（``2026.10.20.1743`` → ``(2026, 10, 20, 1743)``）
    ⇒ 段数不同也能比较（短的补 0）。
    """
    nums = [int(x) for x in re.findall(r"\d+", name or "")]
    return tuple(nums + [0] * (4 - len(nums))) if nums else (0,)


def plan_dist(keep: int) -> list[tuple[str, float]]:
    """`dist/archive/` 下的旧安装器：保留最近 keep 个**版本**（同版本的安装器**整体**留/整体删）。

    ⚠ **口径订正（2026-10-20）**：原实现只把**版本目录**当条目
      （``os.path.isdir`` 过滤）⇒ 目录里躺着的一堆**散装旧安装器**
      （``dist/archive/监测数据自动添加工具_安装器_*.exe``，实测 26 个 ≈ 841 MB）
      **完全不在计划内** ⇒ 工具会"清掉 997 MB 却留下 841 MB"，
      且报告口径（"保留最近 5 个"）与实际不符 ⇒ **误导**。
      ⇒ 改为：把 dist/archive 下每一个 ``*.exe`` 安装器当一个条目。

    ⚠ **口径再订正（2026-10-25 · T3-b 拍板前自查）**：按**文件**留 keep 个会
      **把某个版本删成半残** —— 例如同一个版本号有 2 个安装器（一个在版本目录里、
      一个散装在 archive 根），按文件数留 5 个可能只留下其中一个 ⇒ 那一版
      **回退不完整**（用户想退回上一版时拿到的是残套）⇒ 与「保留最近 N 个**版本**」
      的本意不符。
      ⇒ 改为**按版本号分组**：同一版本号的安装器**同进同出**，
      保留版本号**数值序**最新的 keep 个 ⇒ 不会出现残缺的版本。

    ⚠ **版本号取自「文件名」而不是「所在目录名」**（2026-10-25 实测）：
    ``dist/archive/<目录名>/`` 里的目录名 = **移走它的那次发版版本**
    （``release.py::dist_archive_plan`` 按当前构建号建目录），而里面的安装器
    文件名 = **它自己的构建版本**（实测 ``archive/2026.10.25.0714/`` 里躺着的是
    ``..._安装器_2026.10.25.0615.exe``）⇒ 「可回退的版本」是**文件名**那个 ⇒
    按文件名分组才对得上用户的「保留最近 N 个版本」语义。
    （目录名只是**归档位置**，拿它排序会把版本整体错位一格。）
    """
    if not os.path.isdir(DIST_ARCHIVE):
        return []
    groups: dict[tuple, list[tuple[str, float]]] = {}
    for dirpath, _dirs, names in os.walk(DIST_ARCHIVE):
        for n in names:
            p = os.path.join(dirpath, n)
            if not (n.lower().endswith(".exe") or _is_pe_binary(p)):
                continue
            groups.setdefault(_sort_key(n), []).append((p, _file_size_mb(p)))
    if not groups:
        return []
    ordered = sorted(groups.items(), key=lambda kv: kv[0])
    drop_groups = ordered[:-keep] if keep > 0 else ordered
    out: list[tuple[str, float]] = []
    for _k, items in drop_groups:
        out.extend(items)
    return out


def plan_release(keep: int) -> list[tuple[str, float]]:
    """`release/archive/` 下的旧发版 zip：保留最近 keep 个。"""
    if not os.path.isdir(RELEASE_ARCHIVE):
        return []
    entries = sorted((f for f in os.listdir(RELEASE_ARCHIVE)
                      if f.lower().endswith(".zip")), key=_sort_key)
    drop = entries[:-keep] if keep > 0 else entries
    return [(os.path.join(RELEASE_ARCHIVE, f), _file_size_mb(os.path.join(RELEASE_ARCHIVE, f)))
            for f in drop]


def plan_logs(keep_days: int) -> list[tuple[str, float]]:
    """`logs/` 下超过保留期的普通日志；⚠ **真机证据文件永不进计划**（判定凭据）。

    抽出成独立函数（2026-10-25）：原先这段逻辑内联在 ``main()`` 里 ⇒ **无法被单测覆盖**
    ⇒ 「证据文件永不删」这条红线当时**只能靠读代码确认** ⇒ 现在由
    ``tests/test_archive_cleanup_plan.py`` 钉住。
    """
    out: list[tuple[str, float]] = []
    if keep_days <= 0:
        return out
    logs_dir = os.path.join(_ROOT, "logs")
    if not os.path.isdir(logs_dir):
        return out
    cut = time.time() - keep_days * 86400
    for n in sorted(os.listdir(logs_dir)):
        p = os.path.join(logs_dir, n)
        if not os.path.isfile(p) or n == os.path.basename(EVIDENCE):
            continue
        try:
            if os.path.getmtime(p) < cut:
                out.append((p, _file_size_mb(p)))
        except OSError:
            pass
    return out


def _append_history(manifest: dict, path: str | None = None) -> str:
    """把本次执行**追加**到留痕历史（每行一条 JSON）⇒ 上一次删了什么不会被覆盖。

    为什么必须有（2026-10-25 实测踩到）：规范清单 ``logs/_archive_cleanup_manifest.json``
    是**单份**文件，每次执行都**覆盖** ⇒ 自动模式下"事后可查删了什么"只剩**最后一次**。
    实测：第一轮删掉 **3212.4 MB**，那份明细被第二轮（删 23.1 MB）覆盖 ⇒ **查不到了**
    ⇒ 工具自己宣传的"先写清单再删 ⇒ 事后可查"在自动模式下**只成立一半**。
    ⇒ 追加式历史文件（append-only）兜底。
    """
    hist = path or os.path.join(_ROOT, "logs", "_archive_cleanup_history.jsonl")
    os.makedirs(os.path.dirname(hist), exist_ok=True)
    with open(hist, "a", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(manifest, ensure_ascii=False) + "\n")
    return hist


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="T3-b 历史归档清理（默认只预演）")
    ap.add_argument("--keep-dist", type=int, default=KEEP_DIST,
                    help="dist/archive 保留最近几个**版本**（已拍板 %d）" % KEEP_DIST)
    ap.add_argument("--keep-release", type=int, default=KEEP_RELEASE,
                    help="release/archive 保留最近几个（已拍板 %d）" % KEEP_RELEASE)
    ap.add_argument("--keep-logs-days", type=int, default=KEEP_LOGS_DAYS,
                    help="logs 保留天数（已拍板 %d = 不删；**真机证据永不删**）" % KEEP_LOGS_DAYS)
    ap.add_argument("--apply", action="store_true", help="**真删**（默认只预演）")
    ap.add_argument("--root", default=None,
                   help="项目根（默认按本文件位置推断；测试/沙箱用）")
    ap.add_argument("--out", default=None, help="清单落盘路径（默认 logs/_archive_cleanup_manifest.json）")
    args = ap.parse_args(argv)
    if args.root:
        # 测试/沙箱用：把三处根都指到给定根（**不碰** `data/` 的语义不变）
        global _ROOT, DIST_ARCHIVE, RELEASE_ARCHIVE
        _ROOT = os.path.abspath(args.root)
        DIST_ARCHIVE = os.path.join(_ROOT, "dist", "archive")
        RELEASE_ARCHIVE = os.path.join(_ROOT, "release", "archive")

    dist_plan = plan_dist(args.keep_dist)
    rel_plan = plan_release(args.keep_release)

    # logs：默认不删；即便给了天数，**真机证据文件也排除**（判定凭据）。
    logs_plan = plan_logs(args.keep_logs_days)

    total_mb = sum(sz for _p, sz in dist_plan + rel_plan + logs_plan)
    print("===== T3-b 历史归档清理（%s）=====" % ("**执行**" if args.apply else "预演·不删"))
    print("口径：dist/archive 留最近 %d 个 · release/archive 留最近 %d 个 · logs 保留 %s"
          % (args.keep_dist, args.keep_release,
             ("%d 天（真机证据永不删）" % args.keep_logs_days) if args.keep_logs_days > 0 else "不设上限"))
    if not (dist_plan or rel_plan or logs_plan):
        print("  当前**无需清理**（已在保留期之内）。")
        return 0
    for title, plan in (("dist/archive（旧安装器）", dist_plan),
                        ("release/archive（旧发版 zip）", rel_plan),
                        ("logs（过期日志）", logs_plan)):
        if not plan:
            continue
        print("  %s：%d 项，合计 %.1f MB" % (title, len(plan), sum(sz for _p, sz in plan)))
        for p, sz in plan:
            print("    - %s（%.1f MB）" % (os.path.relpath(p, _ROOT), sz))
    print("  合计可回收：%.1f MB" % total_mb)

    manifest = {
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "mode": "apply" if args.apply else "dry-run",
        "keep_dist": args.keep_dist,
        "keep_release": args.keep_release,
        "keep_logs_days": args.keep_logs_days,
        "would_delete": [{"path": os.path.relpath(p, _ROOT), "mb": round(sz, 2)}
                         for p, sz in dist_plan + rel_plan + logs_plan],
        "freed_mb": round(total_mb, 2),
    }
    out_path = args.out or os.path.join(_ROOT, "logs", "_archive_cleanup_manifest.json")
    if args.apply:
        os.makedirs(os.path.dirname(out_path), exist_ok=True)
        with Path(out_path).open("w", encoding="utf-8", newline="\n") as fh:
            json.dump(manifest, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
        print("  清单已留痕：%s" % os.path.relpath(out_path, _ROOT))
        # 追加式**历史**留痕（本次不清空历史 ⇒ 上一轮删了什么永远查得到）
        _hist = _append_history(manifest)
        print("  执行历史已追加：%s" % os.path.relpath(_hist, _ROOT))
        # ⚠ **2026-10-20 修**：原先只删 dist+release 两份计划，**logs 计划被漏掉**
        #   （清单里写着"要删"，实际没删 ⇒ 清单与事实不符 ⇒ 用户以为清了其实没清）。
        #   ⇒ 三份计划一起执行；且**真机证据再挡一次**（双保险：它已在计划阶段排除）。
        evidence_abs = os.path.abspath(os.path.join(_ROOT, EVIDENCE))
        for p, _sz in dist_plan + rel_plan + logs_plan:
            if os.path.abspath(p) == evidence_abs:
                print("  ! 跳过真机证据文件（判定凭据，永不删）：%s" % p)
                continue
            if os.path.isdir(p):
                shutil.rmtree(p, ignore_errors=True)
            elif os.path.exists(p):
                try:
                    os.remove(p)
                except OSError as exc:
                    print("  ! 删除失败：%s（%r）" % (p, exc))
        # 删完安装器后**清空归档目录**（否则留下一堆空壳目录，仍占着"归档位"）
        if os.path.isdir(DIST_ARCHIVE):
            for d in os.listdir(DIST_ARCHIVE):
                dp = os.path.join(DIST_ARCHIVE, d)
                with contextlib.suppress(OSError):
                    if os.path.isdir(dp) and not os.listdir(dp):
                        os.rmdir(dp)
        print("  已执行删除。")
    else:
        print("  （预演：未删除任何文件；确认后加 --apply 执行）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
