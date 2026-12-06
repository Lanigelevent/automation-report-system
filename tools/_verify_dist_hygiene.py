#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""dist 交付卫生守卫（E9，2026-10-11，TODO §1.1；E9b 子树，2026-10-26 §123 轮 P2-5）。

守什么
------
dist/ 顶层只允许**同源两件 + 归档区**：交付 exe（``监测数据自动添加工具.exe``）+
与其构建号一致的安装器 + ``archive/``。历史上 dist 曾同时躺着 3 个安装器（当前 + 2 个
改名 ``_OLD勿交付`` 的历史件），「不得用于交付」只靠 README 红字这一道纪律——
而历史件会装进旧 exe，真出过"差点装错"的事故。release.py 现已在出包成功后
自动归档历史 exe（``dist_archive_plan``）；本守卫负责**盯住 dist 的实际状态**，
防止归档被绕过或手工操作把混版本重新堆回顶层。

E9b 补的是另一半：**exe 之外的顶层条目**。原判据只看 ``*.exe``，于是运行时长出来的
目录一路绿灯 —— ``dist/backups/`` 里是**用户汇总表的自动备份**（真机外壳 E2E 把受测
副本落在 exe 旁边，写盘前备份就落在同目录的 ``backups/``），``dist/logs/`` 里是崩溃
日志与运行日志（含本机路径）。实测 2026-10-26：5 份 .xlsm + 3 份日志静静躺在交付目录。
四件套 zip 用显式 arcname 不受影响，坏的是「把 dist 整目录拷给别人」这类手势与任何
"打包整个目录"的自动化 ⇒ 顶层判据从「exe 白名单」扩到「一切白名单外条目」。

判据（全部数据级，非字面断言）
------------------------------
  · dist 不存在            → 退出码 2（显式 SKIP，CI 干净 clone 的预期状态）
  · 交付 exe 缺失           → 红
  · 顶层无安装器            → 红（安装器已定为随 zip 同发，缺失属流水线断链）
  · 安装器构建号 >1 种      → 红（混版本共存 = 误交付陷阱）
  · 文件名含 _OLD勿交付     → 红（历史件回到顶层）
  · 白名单外的其它顶层 exe  → 红
  · build/version_info.txt 的构建号 ≠ 安装器构建号 → 红（exe 与安装器不同源）
  · 顶层出现 archive/ 以外的**目录**  → 红（业务数据/运行痕迹，按内容分级说明）
  · 顶层出现非 .exe 的**散落文件**    → 红（同上）

清理入口：``--quarantine`` 打印隔离计划（默认 dry-run），``--quarantine --apply`` 真的搬
进 ``dist/archive/_非交付物/<构建号>/`` —— **不删**，只让它离开交付面。

判别力自检（--selftest）
------------------------
临时目录造 10 类假 dist：干净两件（绿）/ 混版本 / OLD勿交付 / 缺安装器 / 版本错位 /
多余 exe / 子树业务数据 / 运行痕迹 / archive 豁免（绿）/ **隔离器口径绑定**（先跑
release 的归档+隔离，再要求守卫判绿且业务数据确实落在隔离区）。零注入即恒真 =
守卫自失效，与判红同罪。

手跑：``web/backend/.venv/Scripts/python.exe tools/_verify_dist_hygiene.py [--selftest|--quarantine [--apply]]``
"""
from __future__ import annotations

# 控制台编码兜底（2026-07-20 多角色审查）：中文 Windows 控制台默认 cp936，
# 打印 ✓/✗/⇒ 这类字符会 UnicodeEncodeError ⇒ 守卫“崩”与“判红”不可分。
# 只把“无法编码”降级为替换符（**不改编码本身**，中文仍可读）。
try:
    import sys as _sys_c
    for _st_c in (_sys_c.stdout, _sys_c.stderr):
        getattr(_st_c, "reconfigure", lambda **_k: None)(errors="replace")
except Exception:  # noqa: BLE001 — 启动期兜底，失败不影响脚本本身
    pass


import datetime as _dt
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from release import (  # noqa: E402  单一事实源：exe 名/归档目录名/隔离器与发版流水线同源
    ARCHIVE_DIR_NAME,
    BLOCKED_BUILDS,
    EXE_NAME,
    INTERNAL_DIR_NAME,
    QUARANTINE_DIR_NAME,
    archive_stale_dist,
    non_deliverable_plan,
    quarantine_non_deliverables,
)

INSTALLER_RE = re.compile(r"^%s_安装器_(\d+\.\d+\.\d+\.\d+)\.exe$" % re.escape(EXE_NAME[:-4]))

#: 【2026-11-17 §344 onedir】``_internal/`` 是**交付目录的一部分**，不是"非交付物"：
#: onedir 形态下 exe 依赖同级 ``_internal/`` 里的 dll/pyd/datas（正因如此才免掉
#: 每次启动的自解压）。缺了它 exe 直接起不来，所以它必须随 dist 一起交付。
#: ⚠ 名单**单源在 release.py**（与 quarantine 计划同源）；此处只做本地别名与完整性阈值。

#: 两种打包形态的**完整性下限**（口径见下方 hygiene_problems 的二选一判据）。
#: ⚠ onedir 的下限判**关键条目存在**而不是"条目总数"：`_internal/` 顶层只有约 50 项
#: （1139 是递归文件数），拿总数当阈值既贵又容易设错。下面这几样缺任一，exe 都起不来。
INTERNAL_MIN_ITEMS = 20
INTERNAL_REQUIRED_FILES = ("base_library.zip",)
INTERNAL_REQUIRED_DIRS = ("app",)
ONEFILE_MIN_BYTES = 15 * 1024 * 1024

# 判"外发的是什么"用的扩展名分组（**风险描述**，不是判据本身：白名单外一律判红，
# 这里只决定消息里写「业务数据」还是「运行痕迹」，让审查者一眼看出严重性）。
BIZ_EXT = frozenset({".xlsm", ".xlsx", ".xls", ".xlst", ".csv", ".db", ".sqlite"})
LOG_EXT = frozenset({".log", ".txt", ".json", ".jsonl", ".md"})


def entry_risk(path: str) -> str:
    """把一个「白名单外条目」翻译成**风险描述**（顶层看一层，不递归漫游）。

    为什么值得单独一个函数：本守卫的真实价值不是"dist 脏了"，而是「脏的是不是
    用户业务数据」—— ``dist/backups/*.xlsm`` 是汇总表内容，外发即泄密；
    ``dist/logs/*.log`` 是本机路径与文件名。两类都必须判红，但要分开说。
    """
    if os.path.isdir(path):
        try:
            names = sorted(os.listdir(path))
        except OSError:
            return "不可读目录"
    else:
        names = [os.path.basename(path)]
    exts = {os.path.splitext(n)[1].lower() for n in names}
    biz = exts & BIZ_EXT
    logs = exts & LOG_EXT
    if biz:
        return "业务数据（%s ×%d）—— 含用户表格内容，随目录外发即泄密" % (
            "/".join(sorted(biz)), len(names))
    if logs:
        return "运行痕迹（%s ×%d）—— 含本机路径与数据文件名" % (
            "/".join(sorted(logs)), len(names))
    return "非产物条目（%d 项）" % len(names)


def hygiene_problems(dist_dir: str, build_info_full: str | None = None) -> list[str]:
    """检查 dist 顶层卫生，返回问题列表（空 = 通过）。只读，不改任何文件。"""
    problems: list[str] = []
    if not os.path.isdir(dist_dir):
        return problems  # 由调用方转 SKIP；此处不算问题
    try:
        names = sorted(os.listdir(dist_dir))
    except OSError as e:
        return ["dist 目录不可读：%s" % e]

    exes = [fn for fn in names
            if fn.lower().endswith(".exe") and os.path.isfile(os.path.join(dist_dir, fn))]
    installers = {fn: INSTALLER_RE.match(fn) for fn in exes if INSTALLER_RE.match(fn)}
    stamps = sorted({m.group(1) for m in installers.values()})
    blocked = sorted(set(stamps) & set(BLOCKED_BUILDS))
    if blocked:
        problems.append("顶层存在已证伪、不得分发的构建：%s —— 仅可归档，绝不能重新交付"
                        % "、".join(blocked))
    if build_info_full in BLOCKED_BUILDS:
        problems.append("build/version_info.txt 指向不得分发构建 %s —— 拒绝作为交付产物"
                        % build_info_full)

    if EXE_NAME not in exes:
        problems.append("交付 exe 缺失：%s（dist 顶层必须是可交付状态）" % EXE_NAME)
    if "OLD勿交付" in "".join(exes):
        problems.append("顶层存在改名「_OLD勿交付」的历史件 —— 应进 dist/archive/，"
                        "留在顶层即是误交付陷阱")
    if not installers:
        problems.append("顶层无安装器（*_安装器_*.exe）—— 安装器随 zip 同发，缺失属流水线断链")
    else:
        if len(stamps) > 1:
            problems.append("顶层安装器构建号混版本：%s —— 只允许与交付 exe 同源的那一份，"
                            "其余必须归档（dist_archive_plan / 手工移入 dist/archive/）" % "、".join(stamps))
        if build_info_full and stamps and build_info_full not in stamps:
            problems.append("安装器构建号（%s）与 build/version_info.txt（%s）不一致 —— "
                            "exe 与安装器不同源" % ("、".join(stamps), build_info_full))
    others = [fn for fn in exes if fn != EXE_NAME and fn not in installers]
    if others:
        problems.append("顶层存在白名单外的 exe：%s —— 只允许交付 exe 与当版安装器"
                        % "、".join(others))

    # —— E9b（§123 轮 P2-5）：顶层**子树**卫生 ——
    # 此前只判 *.exe，于是 dist/backups/（用户汇总表自动备份）与 dist/logs/（运行日志）
    # 长期"绿"，而把 dist 整目录拷给别人 = 业务数据外发。现按「一切白名单外条目」判：
    #   · 目录：除归档区 archive/ 外一律红（exe 运行/真机 E2E 长出来的都是非交付物）
    #   · 非 .exe 文件：一律红（.exe 的处置由上面几条负责，不重复报）
    # 豁免口径与 release.non_deliverable_plan 的白名单**必须一致** —— 一致性由
    # _selftest 的「先扫后判必须绿」用例行为绑定（不是注释里说一致就算一致）。
    extra_dirs = [fn for fn in names
                  if os.path.isdir(os.path.join(dist_dir, fn))
                  and fn not in (ARCHIVE_DIR_NAME, INTERNAL_DIR_NAME)]
    extra_files = [fn for fn in names
                   if os.path.isfile(os.path.join(dist_dir, fn))
                   and fn != EXE_NAME and fn not in installers
                   and not fn.lower().endswith(".exe")]
    for fn in extra_dirs + extra_files:
        problems.append("顶层混入非交付物：%s（%s）—— dist 顶层只允许「交付 exe + 当版安装器 + %s/」；"
                        "请用 `--quarantine --apply` 隔离进 %s/%s/"
                        % (fn, entry_risk(os.path.join(dist_dir, fn)), ARCHIVE_DIR_NAME,
                           ARCHIVE_DIR_NAME, QUARANTINE_DIR_NAME))

    # —— §344：**形态完整性**二选一 ——
    # 迁移期允许 onefile/onedir 两种形态，但**都不能是残废**：
    #   · 有 _internal/  ⇒ onedir：条目数不足说明 COLLECT 没铺全（exe 会因缺 dll 起不来）
    #   · 无 _internal/  ⇒ onefile：exe 必须"胖"（binaries 全在里面），否则同上
    # 这条守的是"平铺被中断/构建产物被部分删除"，不是守"必须用哪种形态"。
    internal_dir = os.path.join(dist_dir, INTERNAL_DIR_NAME)
    if os.path.isdir(internal_dir):
        try:
            inner_names = os.listdir(internal_dir)
        except OSError as e:
            inner_names = None
            problems.append("%s/ 不可读：%s" % (INTERNAL_DIR_NAME, e))
        if inner_names is not None:
            if len(inner_names) < INTERNAL_MIN_ITEMS:
                problems.append("%s/ 只有 %d 项（下限 %d）—— onedir 布局不完整，"
                                "exe 会因缺 dll/datas 起不来；重新构建（dev.py build）"
                                % (INTERNAL_DIR_NAME, len(inner_names), INTERNAL_MIN_ITEMS))
            missing = [n for n in INTERNAL_REQUIRED_FILES
                       if not os.path.isfile(os.path.join(internal_dir, n))]
            missing += ["%s/" % n for n in INTERNAL_REQUIRED_DIRS
                        if not os.path.isdir(os.path.join(internal_dir, n))]
            if not any(n.startswith("python3") and n.endswith(".dll") for n in inner_names):
                missing.append("python3xx.dll")
            if missing:
                problems.append("%s/ 缺关键条目：%s —— 平铺中断或构建产物被部分删除，"
                                "exe 起不来" % (INTERNAL_DIR_NAME, "、".join(missing)))
    else:
        exe_path = os.path.join(dist_dir, EXE_NAME)
        if os.path.isfile(exe_path):
            size = os.path.getsize(exe_path)
            if size < ONEFILE_MIN_BYTES:
                problems.append("既无 %s/、exe 又只有 %.1f MB（onefile 下限 %.0f MB）"
                                "—— 两种形态都不完整：平铺中断，或 exe 被截断"
                                % (INTERNAL_DIR_NAME, size / 1048576,
                                   ONEFILE_MIN_BYTES / 1048576))
    return problems


def _read_build_info_full(root: str) -> str | None:
    """从 build/version_info.txt 取构建号（写 version_info 的流水线产物；取不到回 None）。"""
    path = os.path.join(root, "build", "version_info.txt")
    try:
        text = open(path, encoding="utf-8", errors="replace").read()
    except OSError:
        return None
    m = re.search(r"(\d+\.\d+\.\d+\.\d+)", text)
    return m.group(1) if m else None


def _selftest() -> list[str]:
    """临时目录造各类假 dist，逐一断言判红/判绿 —— 恒真即 FAIL。"""
    problems: list[str] = []

    # §344 加了「onefile 形态下限 15 MB」后，原来 6 字节的 `MZ-fake` 会让**所有**
    # "应当判绿"的自检样本先被形态判据判红 ⇒ 三格假红（本地与 CI 都踩到）。
    # 用**稀疏文件**造够大的假 exe：保留 MZ 头给隔离器/版本判据认，尾部 truncate
    # 到下限 ⇒ 磁盘几乎不占空间，也不用真写 15 MB。
    _FAT = object()

    def make(files: dict[str, object]) -> str:
        """在临时目录里铺出给定结构（键含 "/" 即建父目录，用于造子树）。"""
        d = tempfile.mkdtemp(prefix="dist_hygiene_")
        for fn, content in files.items():
            p = os.path.join(d, fn)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with Path(p).open("wb") as f:
                if content is _FAT:
                    f.write(b"MZ-fake")
                    f.truncate(ONEFILE_MIN_BYTES)
                else:
                    assert isinstance(content, bytes)
                    f.write(content)
        return d

    exe = _FAT
    full = "2026.10.6.0141"
    inst = "监测数据自动添加工具_安装器_%s.exe" % full
    clean = make({EXE_NAME: exe, inst: exe})
    if hygiene_problems(clean):
        problems.append("干净两件被判红（误报）：%s" % hygiene_problems(clean))

    mixed = make({EXE_NAME: exe, inst: exe,
                  "监测数据自动添加工具_安装器_2026.10.6.1506.exe": exe})
    if not hygiene_problems(mixed):
        problems.append("混版本共存未判红（守卫恒真）")

    old = make({EXE_NAME: exe, inst: exe,
                "监测数据自动添加工具_安装器_2026.10.6.1506_OLD勿交付.exe": exe})
    if not any("勿交付" in p for p in hygiene_problems(old)):
        problems.append("OLD勿交付 回到顶层未判红（守卫恒真）")

    blocked = make({EXE_NAME: exe,
                    "监测数据自动添加工具_安装器_2026.10.21.1606.exe": exe})
    if not any("不得分发" in p for p in hygiene_problems(blocked)):
        problems.append("已证伪构建 .1606 回到顶层未判红（守卫恒真）")

    no_inst = make({EXE_NAME: exe})
    if not hygiene_problems(no_inst):
        problems.append("缺安装器未判红（守卫恒真）")

    # §344 形态完整性：无 _internal/ 的 onefile 若 exe 被截断 ⇒ 必须判红。
    truncated = make({EXE_NAME: b"MZ-fake", inst: exe})
    if not any("onefile 下限" in p for p in hygiene_problems(truncated)):
        problems.append("onefile 被截断未判红（形态完整性判据恒真）")

    mismatch = make({EXE_NAME: exe, inst: exe})
    if not any("不同源" in p for p in hygiene_problems(mismatch, build_info_full="2026.10.6.9999")):
        problems.append("版本错位未判红（守卫恒真）")

    extra = make({EXE_NAME: exe, inst: exe, "说明文档.exe": exe})
    if not any("白名单外" in p for p in hygiene_problems(extra)):
        problems.append("白名单外 exe 未判红（守卫恒真）")

    # ---- E9b（§123 轮 P2-5）：子树判据 —— 业务数据/运行痕迹不得留在交付面 ----
    dirty = make({EXE_NAME: exe, inst: exe,
                  "backups/汇总表_外壳E2E.自动备份_20261011-155710.xlsm": b"PK-fake",
                  "logs/crash-125700.log": b"x",
                  "随手记.txt": b"x"})
    dirty_problems = hygiene_problems(dirty)
    if not any("非交付物" in p for p in dirty_problems):
        problems.append("顶层子树里的非交付物（backups/ logs/ 散落文件）未判红（守卫恒真）")
    if not any("非交付物" in p and "backups" in p for p in dirty_problems):
        problems.append("业务数据目录 backups/ 未被单独报出问题（条目级判据糊成一团）")
    if not any("非交付物" in p and "随手记.txt" in p for p in dirty_problems):
        problems.append("顶层散落文件未被报出（非 .exe 文件那一半判据失效）")
    if not any("业务数据" in p and "backups" in p for p in dirty_problems):
        problems.append("含 .xlsm 的目录未被判成「业务数据」（风险分级失效）：%s" % dirty_problems)
    if not any("运行痕迹" in p for p in dirty_problems):
        problems.append("日志/文本条目未被判成「运行痕迹」（风险分级失效）：%s" % dirty_problems)

    # 只剩"一个 txt"的极端现场：证明散文件那一半判据不靠目录也能独立判红。
    stray_only = make({EXE_NAME: exe, inst: exe, "会议纪要.txt": b"x"})
    if not any("非交付物" in p and "会议纪要.txt" in p for p in hygiene_problems(stray_only)):
        problems.append("顶层只有一个散文件时未判红（目录判据与文件判据里有一边是摆设）")

    # 归档区必须豁免：它是"非交付物的去处"，把它判红等于把守卫自己逼成常驻红。
    with_archive = make({EXE_NAME: exe, inst: exe,
                         "archive/2026.10.5.0900/旧.exe": exe,
                         "archive/_非交付物/%s/backups/表.xlsm" % full: b"PK"})
    if hygiene_problems(with_archive):
        problems.append("archive/ 豁免失效（把归档区自己也判红了）：%s" % hygiene_problems(with_archive))

    # 行为绑定：流水线的隔离器扫过的 dist，守卫必须判绿 ——
    # 两边白名单一旦漂移（例如 release 少豁免 archive/、守卫多豁免某个目录名），
    # 这条立刻红。这是"同一语义两处实现"的**唯一可执行防线**。
    swept = make({EXE_NAME: exe, inst: exe,
                  "监测数据自动添加工具_安装器_2026.10.6.1506.exe": exe,
                  "backups/表.xlsm": b"PK", "logs/crash-1.log": b"x", "随手记.txt": b"x"})
    archive_stale_dist(swept, full)
    quarantine_non_deliverables(swept, full)
    if hygiene_problems(swept):
        problems.append("流水线扫过的 dist 仍被判红（守卫与隔离器的白名单漂移）：%s"
                        % hygiene_problems(swept))
    if not os.path.isfile(os.path.join(swept, ARCHIVE_DIR_NAME, QUARANTINE_DIR_NAME,
                                       full, "backups", "表.xlsm")):
        problems.append("隔离器没把业务数据搬进 %s/<构建号>/（只判绿不搬 = 防线是空的）"
                        % QUARANTINE_DIR_NAME)
    if not os.path.isdir(os.path.join(swept, ARCHIVE_DIR_NAME)):
        problems.append("隔离器把归档区 %s/ 自己也搬走了（白名单漂移）" % ARCHIVE_DIR_NAME)
    if not (os.path.isfile(os.path.join(swept, EXE_NAME))
            and os.path.isfile(os.path.join(swept, inst))):
        problems.append("隔离器把当版交付件也卷走了（= 发版产物丢失）")

    for d in (clean, mixed, old, no_inst, truncated, mismatch, extra, dirty, stray_only,
              with_archive, swept):
        shutil.rmtree(d, ignore_errors=True)
    return problems


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="dist 交付卫生守卫（E9 / E9b）")
    ap.add_argument("--selftest", action="store_true", help="判别力自检（临时目录，零残留）")
    ap.add_argument("--root", default=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    ap.add_argument("--quarantine", action="store_true",
                    help="打印（并配合 --apply 执行）把 dist 顶层非交付物隔离进 "
                         "archive/" + QUARANTINE_DIR_NAME + "/<构建号>/ 的计划 —— "
                         "默认 dry-run，绝不擅自搬文件")
    ap.add_argument("--apply", action="store_true",
                    help="与 --quarantine 同用：真的搬（业务数据不删，只离开交付面）")
    args = ap.parse_args(argv)

    print("===== _verify_dist_hygiene =====")
    if args.selftest:
        problems = _selftest()
        for p in problems:
            print("  FAIL " + p)
        if problems:
            print("----- 结果：FAIL -----")
            return 1
        print("  判别力自检：干净两件绿 / 混版本 / OLD勿交付 / 缺安装器 / 版本错位 / 白名单外 exe /"
              " 子树业务数据 / 运行痕迹 / archive 豁免 / 隔离器口径绑定，十一类均符合预期 ✓")
        print("----- 结果：PASS -----")
        return 0

    dist_dir = os.path.join(args.root, "dist")
    if not os.path.isdir(dist_dir):
        print("  SKIP：dist/ 不存在（CI 干净 clone 的预期状态；产物校验在发版流水线做）")
        return 2
    build_full = _read_build_info_full(args.root)

    if args.quarantine:
        # 构建号取不到时用带时间戳的隔离批次名，保证不同次手工隔离不互相覆盖。
        stamp = build_full or "手工-%s" % _dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        plan = non_deliverable_plan(dist_dir, stamp)
        if not plan:
            print("  无顶层非交付物需要隔离（白名单外条目为 0）")
        for src, dst in plan:
            print("  %s %s（%s）-> %s" % ("搬" if args.apply else "将搬",
                                          os.path.relpath(src, args.root),
                                          entry_risk(src),
                                          os.path.relpath(dst, args.root)))
        if not args.apply:
            print("  DRY-RUN：未改动任何文件（确认无误后加 --apply）")
            return 0
        moved = quarantine_non_deliverables(dist_dir, stamp)
        print("  已隔离 %d/%d 项进 %s/%s/" % (len(moved), len(plan),
                                              ARCHIVE_DIR_NAME, QUARANTINE_DIR_NAME))
        if len(moved) != len(plan):
            print("----- 结果：PARTIAL（有条目搬不动，多为文件被占用；见上方 ! 行）-----")
            return 1
        print("----- 结果：已隔离 -----")
        return 0

    problems = hygiene_problems(dist_dir, build_full)
    for p in problems:
        print("  FAIL " + p)
    if problems:
        print("----- 结果：FAIL（%d 项）-----" % len(problems))
        print("  一键清理非交付物：web/backend/.venv/Scripts/python.exe "
              "tools/_verify_dist_hygiene.py --quarantine --apply")
        return 1
    print("  dist 顶层 = 交付 exe + 同构建号安装器（%s），卫生通过" % (build_full or "构建号未读取"))
    print("----- 结果：PASS -----")
    return 0


if __name__ == "__main__":
    sys.exit(main())
