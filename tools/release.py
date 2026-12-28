# -*- coding: utf-8 -*-
"""发版流水线第 ⑦ 步自动化：打包 zip + 归档上一版 + 更新 release/README.md。

背景（F-05）：此前第 ⑦ 步纯手工，导致三个反复出现的偏差：
  * 命令写错（如把 verify_exe_pyz 指向不存在的 tools/ 路径）；
  * zip 误混入 ADR / 非交付文件；
  * 归档时移的是裸 exe 而非 zip。
本脚本把第 ⑦ 步固化成可重跑、可审计的命令，杜绝上述偏差。

设计要点
--------
* 版本单一源：语义版本取自 ``src/monitor_tool/utils/version.py`` 的 ``__version__``；
  构建版本（第四段 HHMM）取自 ``dist/*.exe`` 的文件版本资源（win32api），
  回退到 ``build/version_info.txt``，再回退到 ``--build-hhmm``。
* 严格白名单：zip 只收**四件套**（2026-09-28 起）——
  ① dist 的 exe、② **dist 的安装器 exe**（老大拍板「安装器随 zip 一起交付」）、
  ③ 由 ``docs/USAGE.md`` 现场生成的用户手册、④ ``records/releases/发布说明_<全版本>.md``。
  任一缺失即中止（绝不多放 / 少放；安装器缺失**不**静默降回三件套）。
  安装器文件名须为 ``监测数据自动添加工具_安装器_<全版本>.exe``，
  即第 ⑧ 步构建时须 ``ISCC /DAppVersion=<全版本> packaging/installer.iss``。
* 归档：把 ``release/`` 下既有的 ``监测数据自动添加工具_v*.zip`` 移入
  ``release/archive/``（移的是 zip，不是裸 exe）。
* 卫生：出包后把 dist 顶层的**历史 exe** 归档进 ``dist/archive/<构建号>/``、
  把**非交付物**（``backups/``、``logs/`` 这类运行长出来的目录与散落文件）隔离进
  ``dist/archive/_非交付物/<构建号>/`` —— 后者装的是**用户业务数据**，
  留在交付目录里即「整目录拷走 = 外发」（E9b，§123 轮 P2-5）。
* README：更新顶部「最近正式发版」行、现行可部署产物行，并在历史版本表插入旧版本一行。

用法
----
  py -3 tools/release.py                         # 真实执行第 ⑦ 步
  py -3 tools/release.py --dry-run               # 只打印计划，不写任何文件
  py -3 tools/release.py --root <dir> --build-hhmm 0304   # 测试：指向临时根 + 指定构建时分
  py -3 tools/release.py --desc "本次发布摘要"   # 指定「最近正式发版」行的描述
  py -3 tools/release.py --date 2026-09-17        # 指定日期（默认今天）

注意：执行前请确保第 ①~⑥ 步已全过，且 ``records/releases/发布说明_<全版本>.md`` 已写好。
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


import argparse
import contextlib
import datetime as _dt
import os
import re
import shutil
import sys
import zipfile
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _lib  # noqa: E402 - 版本号片段与数值比较口径的单一源（§161 A15 第二形态）

EXE_NAME = "监测数据自动添加工具.exe"
ZIP_PREFIX = "监测数据自动添加工具_v"
README_REL = os.path.join("release", "README.md")

#: 已验收证伪、绝不允许重新分发的构建（A 层写错列；见 release/README.md 历史表）。
BLOCKED_BUILDS = frozenset({"2026.10.21.1606"})


def blocked_build_reason(full: str | None) -> str | None:
    """返回构建号被禁止分发的原因；不在黑名单返回 ``None``。"""
    if full in BLOCKED_BUILDS:
        return ("构建 %s 含 A 层写错列缺陷，已由 2026.10.21.2251 修复；"
                "该构建仅可归档，不得重新打包或分发" % full)
    return None


# ---------------------------------------------------------------------------
# E9（2026-10-11，TODO §1.1）：dist 顶层历史 exe 自动归档
#
# 背景：dist/ 曾同时躺着 3 个安装器（当前 + 2 个改名 `_OLD勿交付` 的历史件），
# 「不得用于交付」的防线是**纪律**（README 红字）而非**机制**——真出过"差点装错"
# 的事故（历史件会装进旧 exe）。本函数把防线机制化：出包成功后，dist 顶层只留
# 白名单两件（当前 exe + 当前构建号安装器），其余 *.exe 一律移入
# dist/archive/<构建号>/（dist 不入仓，git 无关；构建号可从文件名追溯）。
# 配套守卫：tools/_verify_dist_hygiene.py（--selftest 判别力自检）。
# ---------------------------------------------------------------------------

def dist_archive_plan(dist_dir: str, full: str) -> list[tuple[str, str]]:
    """dist 顶层应归档的 exe 清单（**纯函数**：无 IO 副作用，供守卫与 --selftest 复用）。

    白名单：当前 exe（无构建号，恒为交付主体）+ 当前构建号的安装器。
    其余顶层 *.exe（历史安装器 / _OLD勿交付 改名件）→ dist/archive/<full>/。
    """
    keep = {EXE_NAME, "%s_安装器_%s.exe" % (EXE_NAME[:-4], full)}
    plan: list[tuple[str, str]] = []
    try:
        names = sorted(os.listdir(dist_dir))
    except OSError:
        return plan
    for fn in names:
        if not fn.lower().endswith(".exe") or fn in keep:
            continue
        src = os.path.join(dist_dir, fn)
        if os.path.isfile(src):
            plan.append((src, os.path.join(dist_dir, "archive", full, fn)))
    return plan


def archive_stale_dist(dist_dir: str, full: str) -> list[tuple[str, str]]:
    """执行归档，返回实际移动的 (src, dst)。单条失败留痕保留原位，不中断发版。"""
    moved: list[tuple[str, str]] = []
    for src, dst in dist_archive_plan(dist_dir, full):
        try:
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.move(src, dst)
            moved.append((src, dst))
        except OSError as e:
            print("  ! dist 历史产物归档失败（保留原位，请手工处理）：%s（%s）" % (src, e))
    return moved


# ---------------------------------------------------------------------------
# E9b（§123 轮 P2-5，2026-10-26）：dist 顶层**非交付物**隔离
#
# 背景：E9 只盯住了「顶层的 *.exe」，但 dist/ 会因**运行**而长出别的东西，且都不是产物：
#   · 真机外壳 E2E（``tools/_verify_shell_wps_e2e.py --template-dir <dist>``）把受测副本
#     落在 exe 旁边（打包后的 exe 只扫「exe 所在目录」），于是写盘前的**自动备份**
#     落在 ``dist/backups/`` —— 里面是**用户汇总表的内容**；
#   · exe 从 dist/ 启动 ⇒ 崩溃日志与运行日志落在 ``dist/logs/``（含本机路径与数据文件名）。
# 实测（2026-10-26）：``dist/backups/`` 5 份 .xlsm、``dist/logs/`` 3 份日志，一直躺在
# 交付目录里，而顶层卫生守卫只看 exe ⇒ **一路绿灯**。风险不是"脏"，是
# 「整目录打包 / 把 dist 拷给别人」即把业务数据外发（四件套 zip 用显式 arcname，
# 不受影响；坏的是人的手势与任何"打包整个 dist"的自动化）。
#
# 处置：白名单外的**任何**顶层条目（目录与文件）一律搬进
# ``dist/archive/_非交付物/<构建号>/`` —— 离开交付面，但**不删**（保留现场可回溯，
# 与 _plan_archive_cleanup 的"业务数据永不列为删除候选"同口径）。
#
# ⚠ 两个"为什么这样放是安全的"（后来人容易误判，实测过代码不是猜的）：
#   · 隔离区正好落在**冻结态模板扫描根** ``exe所在目录/archive`` 里 —— 但
#     ``config.find_templates`` 用的是 ``d.glob("*.xlsm")``（**不递归**），
#     条目在 ``archive/_非交付物/<构建号>/backups/`` 深三层 ⇒ 不会被扫成模板候选。
#   · 四件套 zip 用**显式 arcname** 逐个写（exe/安装器/手册/发布说明），不整目录打包
#     ⇒ 隔离既不会少打交付件，也不是靠"zip 恰好没带上"侥幸。
#
# 配套守卫：tools/_verify_dist_hygiene.py（子树判据 + --quarantine + --selftest）。
# ---------------------------------------------------------------------------

ARCHIVE_DIR_NAME = "archive"          # dist 顶层唯一允许的目录（归档去处）
QUARANTINE_DIR_NAME = "_非交付物"      # archive 下的隔离区：非产物条目在此静置，不删
#: 【2026-11-17 §344 onedir】``_internal/`` 是**交付物的一部分**（exe 依赖同级的
#: dll/pyd/datas，正因如此才免掉每次启动的自解压）⇒ 白名单第四项，必须随包发出。
#: ⚠ 与 `_verify_dist_hygiene` 的豁免口径**同源**（它从这里 import），不各写一份。
INTERNAL_DIR_NAME = "_internal"


def non_deliverable_plan(dist_dir: str, full: str,
                         skip: "set[str] | None" = None) -> list[tuple[str, str]]:
    """dist 顶层**白名单外**的一切（文件与目录）→ ``dist/archive/_非交付物/<full>/``。

    **纯函数**：无 IO 副作用，供守卫、``--dry-run`` 与测试复用。
    白名单三项：交付 exe、当版安装器、``archive/``（归档区本身）。
    ⚠ 历史 exe 由 :func:`dist_archive_plan` 处理（去处是 ``archive/<full>/``），
    本函数只收「根本不是产物」的条目 ⇒ 流水线里须**先**归档 exe **再**隔离本类，
    否则老 exe 会跑到 ``_非交付物/`` 里，与"历史产物"的追溯口径分家。
    ``skip``：已经**被归档计划认领**的源路径（绝对路径）⇒ 本计划**不得**再列
    （否则 ``--dry-run`` 会把同一个文件报成两笔「要搬」，真实执行靠的是
    「归档先跑、隔离再算」的时间差兜底，计划口径却不一致 —— §123 轮实测踩到：
    陈旧安装器同时出现在「将归档历史 exe」与「将隔离非交付物」两节）。
    """
    keep = {EXE_NAME, "%s_安装器_%s.exe" % (EXE_NAME[:-4], full), ARCHIVE_DIR_NAME,
            INTERNAL_DIR_NAME}
    dest_root = os.path.join(dist_dir, ARCHIVE_DIR_NAME, QUARANTINE_DIR_NAME, full)
    plan: list[tuple[str, str]] = []
    try:
        names = sorted(os.listdir(dist_dir))
    except OSError:
        return plan
    skipped = {os.path.normcase(os.path.abspath(p)) for p in (skip or ())}
    for fn in names:
        if fn in keep:
            continue
        src = os.path.join(dist_dir, fn)
        if os.path.normcase(os.path.abspath(src)) in skipped:
            continue
        plan.append((src, os.path.join(dest_root, fn)))
    return plan


def quarantine_non_deliverables(dist_dir: str, full: str,
                                skip: "set[str] | None" = None) -> list[tuple[str, str]]:
    """执行隔离，返回实际搬动的 (src, dst)。单条失败留痕保留原位，不中断发版。"""
    moved: list[tuple[str, str]] = []
    for src, dst in non_deliverable_plan(dist_dir, full, skip=skip):
        try:
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.move(src, dst)
            moved.append((src, dst))
        except OSError as e:
            print("  ! dist 非交付物隔离失败（保留原位，请手工处理）：%s（%s）" % (src, e))
    return moved


# ---------------------------------------------------------------------------
# 版本解析
# ---------------------------------------------------------------------------

def _strip_cross_doc_links_text(text: str) -> str:
    """把随包手册里**跨目录 md 链接**改写为纯文本，返回打包用内容。

    为什么需要（2026-10-06）：手册在 ``docs/`` 下时链接是有效的，但同一份文件被拷进
    ``release/`` 后，``[开发日志](开发日志.md)`` 这类相对路径就指向了不存在的位置 ——
    最终用户点一下就是死链。历史校验只做 ``diff docs/… release/…``（逐字节比对），
    只能证明"两处一样坏"，不能证明链接可用。

    口径：**只改写指向 .md/.html 的相对链接**（跨目录文档），保留可见文字；
    ``http(s)`` 外链、锚点链接、图片一律原样（外链在离线环境仍可识别为链接）。
    源文件不修改 —— ``docs/`` 下那些链接是有效的。
    """
    pattern = re.compile(r"\[([^\]\n]+)\]\((?!https?://|#)([^)\n]+\.(?:md|html))\)")

    def _repl(m: "re.Match[str]") -> str:
        return "%s（%s）" % (m.group(1), m.group(2).split("/")[-1])

    stripped, n = pattern.subn(_repl, text)
    if n:
        print("  随包手册：改写 %d 处跨目录链接为纯文本（避免死链）" % n)
    return stripped


def _strip_cross_doc_links(manual_path: str) -> str:
    """读取手册文件并改写跨目录链接；保留旧调用方兼容。"""
    with open(manual_path, "r", encoding="utf-8") as fh:
        return _strip_cross_doc_links_text(fh.read())


def render_manual(root: str, full: str, date: str | None = None) -> str:
    """从唯一手册源 ``docs/USAGE.md`` 生成随包手册，并注入本次 exe 版本。

    ``release/用户手册.md`` 只保留为仓库内可读镜像；打包不再信任这份可能陈旧的副本。
    """
    source = Path(root) / "docs" / "USAGE.md"
    if not source.is_file():
        raise RuntimeError("缺失用户手册源：%s" % source)
    body = source.read_text(encoding="utf-8")
    lines = body.splitlines()
    if lines and lines[0].startswith("# "):
        lines = lines[1:]
    day = date or _dt.date.today().isoformat()
    header = (
        "# 监测数据自动添加工具 · 用户手册\n\n"
        f"> **手册版本**：v{full} ｜ **对应 exe**：文件版本 `{full}` ｜ **最后更新**：{day}\n"
        "> 本手册由 `docs/USAGE.md` 在发版打包时自动生成；请维护源文档，不要直接编辑随包副本。\n\n"
    )
    return header + "\n".join(lines).lstrip() + "\n"


# 随包手册页首声明的「对应 exe 文件版本」。口径与生成手册页首一致：
#   > **手册版本**：v2026.10.6 ｜ **对应 exe**：文件版本 `2026.10.6.1617`（…）
# 只认「对应 exe … 文件版本 `全版本`」这一处，**不**去匹配「手册版本」那一段
# —— 语义版本（YYYY.M.D）与构建版本（YYYY.M.D.HHMM）是两个东西，混用会误判。
_MANUAL_EXE_VER = re.compile(r"对应\s*exe[^\n]{0,40}?文件版本\s*[`\"]?(\d{4}\.\d+\.\d+\.\d+)")


def manual_declared_exe_version_text(text: str) -> str | None:
    """从手册文本页首读取 exe 构建版本；读不到返回 ``None``。"""
    m = _MANUAL_EXE_VER.search(text[:4000])
    return m.group(1) if m else None


def manual_declared_exe_version(manual_path: str) -> str | None:
    """读取手册文件并解析页首版本；保留旧调用方兼容。"""
    with open(manual_path, "r", encoding="utf-8") as fh:
        return manual_declared_exe_version_text(fh.read())


def check_manual_text(text: str, full: str, source: str = "docs/USAGE.md") -> list[str]:
    """随包手册文本必须声明本次 exe 版本；不一致或读不到即中止。"""
    declared = manual_declared_exe_version_text(text)
    if declared is None:
        return ["无法从随包手册页首读出「对应 exe 文件版本」：%s\n"
                "      手册页首格式已变，请同步 tools/release.py::_MANUAL_EXE_VER 判据"
                "（绝不在读不到时静默放过 —— 那等于本闸失效）" % source]
    if declared != full:
        return ["随包手册声明的 exe 版本(%s)与本次打包版本(%s)不一致：%s\n"
                "      交付包会自相矛盾（四件套里三件是新版本、手册自称旧版本）。\n"
                "      修法：确认 docs/USAGE.md 与本次构建版本后重新运行打包。"
                % (declared, full, source)]
    return []


def check_manual_version(manual_path: str, full: str) -> list[str]:
    """文件形态兼容入口；实际打包使用 ``check_manual_text``。"""
    with open(manual_path, "r", encoding="utf-8") as fh:
        return check_manual_text(fh.read(), full, manual_path)


def _selftest_manual_version() -> list[str]:
    """`check_manual_version` 的判别力自检（纯内存，不碰磁盘）。

    为什么必须有：本函数是**发布阻断**型校验，一旦判据写错会卡死正常发版；
    而 release.py 的完整流程要 exe + 安装器 + 发布说明齐备才能跑通，
    不能靠「跑一次看看」来验证。纯函数 + 内存样例才是可反复验证的做法。
    """
    import tempfile
    problems: list[str] = []

    ok = "> **手册版本**：v2026.10.6 ｜ **对应 exe**：文件版本 `2026.10.6.1617`（…）\n"
    wrong = "> **手册版本**：v2026.10.3 ｜ **对应 exe**：文件版本 `2026.10.3.1715`（…）\n"
    fmt_changed = "> 本手册不再声明 exe 版本了。\n"

    fd, p = tempfile.mkstemp(suffix=".md", text=True)
    os.close(fd)
    try:
        def _write(s: str) -> None:
            with Path(p).open("w", encoding="utf-8") as fh:
                fh.write(s)

        _write(ok)
        if check_manual_version(p, "2026.10.6.1617"):
            problems.append("判别力自检失败：版本一致却判红（误报，会卡死正常发版）")
        if not check_manual_version(p, "2026.10.3.1715"):
            problems.append("判别力自检失败：注入错版本后**未**判红（断言恒真，闸门失效）")

        _write(wrong)
        if not check_manual_version(p, "2026.10.6.1617"):
            problems.append("判别力自检失败：旧版手册（1715）对新版本(1617)**未**判红 —— "
                            "这正是 2026-10-06 交付包自相矛盾的那一版")

        _write(fmt_changed)
        if not check_manual_version(p, "2026.10.6.1617"):
            problems.append("判别力自检失败：手册页首格式变更后**未**判红 —— "
                            "会出现「判据悄悄失效、闸门形同虚设」")
    finally:
        try:
            os.remove(p)
        except OSError:
            pass

    return problems


def _selftest_history_row_dedup() -> list[str]:
    """``update_readme`` 历史表插入的**去重**与**全版本号**判别力自检（纯内存）。

    为什么必须有：本函数是**发版链路本体**，而发版链路要 exe + 安装器 + 发布说明齐备
    才能跑通 ⇒ 不能靠"跑一次看看"验证。而"重出同一构建号"是**常规操作**
    ⇒ 无去重 ⇒ 历史表里出现**同一个版本的重复行**（本轮实测：重复了 4 遍）。

    判据：
      ① 历史表**已有**该版本行 ⇒ **不得**再插一行（去重）；
      ② 历史表**没有**该版本行 ⇒ 必须插入（防"去重写成永远不插"这种恒真修复）；
      ③ 新插入行的「已被 v… 取代」必须是**四段全版本**（不是三段语义版本）。
    """
    problems: list[str] = []
    head = ("**最近正式发版：v2026.10.22.1609**（2026-10-22：x，见 "
            "[docs/release/发布说明_2026.10.22.1609.md](../docs/release/发布说明_2026.10.22.1609.md)）\n")
    table_head = "## 历史版本（已归档 → archive/）\n\n| 版本 | 说明 | 位置 |\n|---|---|---|\n"
    old = {"sem": "2026.10.22.1216", "desc": "上一版摘要"}

    # ① 已有该版本行 ⇒ 不再插入
    readme = head + "\n" + table_head + "| v2026.10.22.1216 | 上一版摘要 | archive/ |\n"
    out = update_readme(readme, old, "2026.10.22", "2026.10.22.1609", "新摘要", "2026-10-22")
    if out.count("| v2026.10.22.1216 |") != 1:
        problems.append("判别力自检失败：历史表已有该版本行时仍插了第二行（无去重）")

    # ② 没有该版本行 ⇒ 必须插入
    readme2 = head + "\n" + table_head
    out2 = update_readme(readme2, old, "2026.10.22", "2026.10.22.1609", "新摘要", "2026-10-22")
    if out2.count("| v2026.10.22.1216 |") != 1:
        problems.append("判别力自检失败：历史表没有该版本行时**未**插入（去重写成永远不插 ⇒ 恒真）")

    # ③ 「已被 v… 取代」必须是四段全版本
    if "已被 v2026.10.22.1609 取代" not in out2:
        problems.append("判别力自检失败：新插入行的「已被 v… 取代」不是四段全版本")

    # ④ 重出**同一构建号** ⇒ 不得插行（否则写成「已被 v自己 取代」= 自我取代）
    #    【2026-11-10 §294 二轮实测】本轮正是踩这个：force 出一次包 + 干净再出一次，
    #    第二次把当前版当旧版插进历史表 ⇒ CI 的 test_release_tool 判红。
    old_same = {"sem": "2026.10.22.1609", "desc": "同一版摘要"}
    out3 = update_readme(head + "\n" + table_head, old_same, "2026.10.22",
                         "2026.10.22.1609", "新摘要", "2026-10-22")
    if "| v2026.10.22.1609 |" in out3:
        problems.append("判别力自检失败：重出同一构建号时仍插了历史行（自我取代）")
    if "已被 v2026.10.22 取代" in out2:
        problems.append("判别力自检失败：新插入行仍写三段语义版本（口径与同表其它行不一致）")

    return problems


def read_sem_version(root):
    """读取 version.py 的 ``__version__``（语义版本 年.月.日）。

    【S16 · 2026-10-15】原实现是「``exec`` 调 ``compile`` 执行读入的文件内容」——「文件内容即代码」。
    此刻 version.py 里只有字面量所以无害，但它是**单点提权面**：将来任何人往里写一行
    逻辑（哪怕 ``__version__ = f"{y}.{m}.{d}"``），发版脚本就会执行它，且这段代码不在
    任何测试/门禁覆盖范围内。改为解析 AST、只取该赋值的**字面量**：非字面量直接抛错
    （`ast.literal_eval` 对 f-string/函数调用会 ValueError），绝不执行。
    """
    import ast

    path = os.path.join(root, "src", "monitor_tool", "utils", "version.py")
    with open(path, encoding="utf-8") as fh:
        tree = ast.parse(fh.read(), path)
    for node in tree.body:
        if not isinstance(node, ast.Assign):
            continue
        for target in node.targets:
            if isinstance(target, ast.Name) and target.id == "__version__":
                return str(ast.literal_eval(node.value))
    raise RuntimeError("version.py 里找不到 __version__ 赋值（字面量）：%s" % path)


def read_build_version(root, hhmm_arg):
    """读取构建版本（全版本 年.月.日.HHMM）。

    优先顺序：exe 文件版本资源(win32api) → build/version_info.txt → --build-hhmm 合成。
    返回 (sem_str, full_str)；无法判定时 full_str 为 None。
    """
    sem = read_sem_version(root)
    exe_path = os.path.join(root, "dist", EXE_NAME)
    if os.path.exists(exe_path):
        fv = _exe_file_version(exe_path)
        if fv:
            return sem, fv
    vinfo = os.path.join(root, "build", "version_info.txt")
    if os.path.exists(vinfo):
        fv = _version_info_file_version(vinfo)
        if fv:
            return sem, fv
    if hhmm_arg:
        # 第四段是「时*100+分」的整数（03:04 -> 304），**必须按 %04d 补前导零**：
        # 口径是「年.月.日.HHMM」，而 int 化会吃掉前导零（00:22 -> "22"、09:59 -> "959"），
        # 与 spec 侧（同为 %04d）不一致，且 zip 基名在同一天内无法按字符串排序。
        # 【2026-09-18 修正】原注释写的是"须 int 化丢掉前导零，与 exe 资源保持一致" ——
        # 那个"一致"只在 ≥10 点构建时成立（下午到夜里构建时 hhmm ≥ 1000 本来就是 4 位），
        # 凌晨构建即现形。现三处（两个 spec + 本文件）统一为 %04d。
        return sem, "%s.%04d" % (sem, int(hhmm_arg))
    return sem, None


def _win32api():
    """取 `win32api`；导入失败（解释器没装 pywin32）返回 None —— 与「读不到版本」是两回事。"""
    try:
        import win32api  # type: ignore
    except Exception:  # noqa: BLE001 - 缺依赖就是缺依赖，由调用方按「解释器口径」处理
        return None
    return win32api


def exe_file_version(exe_path):
    """读 exe 的 FileVersion，返回 ``(版本串 | None, 原因串)``；成功时原因串为空。

    ⚠ 与 ``_exe_file_version`` 的分工：本函数**把「为什么读不到」说清楚**。
    「解释器缺 pywin32」与「版本资源缺失/格式异常」是两种完全不同的故障
    （前者是解释器口径问题、后者是产物问题），旧实现两者都返回 None ⇒ 调用方一律写成
    「版本资源缺失或格式异常」⇒ §507 实测误导：系统 `py -3`（无 pywin32）写的真机凭据
    `dist.build=None`，原因却指向产物，白查一圈。
    """
    if not os.path.isfile(exe_path):
        return None, "exe 不存在：%s" % exe_path
    api = _win32api()
    if api is None:
        return None, ("解释器缺 pywin32（win32api 不可导入）⇒ 该解释器读不了 exe 版本资源；"
                      "请改用 web/backend/.venv/Scripts/python.exe")
    try:
        info = api.GetFileVersionInfo(exe_path, "\\")
        ms = info["FileVersionMS"]
        ls = info["FileVersionLS"]
        # 第四段（HHMM）**必须 %04d**：Windows 的 16 位版本字段本身没有前导零概念
        # （00:22 与 22 在二进制里都是 22），前导零只存在于字符串形态。
        # 这里读的是二进制字段再用 %d 重组 → 会把 spec 写进资源的 "0024" 又还原成 "24"，
        # 于是 zip 名变成 ..._v2026.9.17.24.zip（本机实测，被本脚本的前置校验拦下）。
        # 故此处按口径补零，与 spec 的 %04d 对齐。
        return "%d.%d.%d.%04d" % (
            (ms >> 16) & 0xFFFF, ms & 0xFFFF,
            (ls >> 16) & 0xFFFF, ls & 0xFFFF,
        ), ""
    except Exception as exc:  # noqa: BLE001 - 读不到就如实回报原因
        return None, "读版本资源失败：%s: %s" % (type(exc).__name__, str(exc)[:120])


def _exe_file_version(exe_path):
    """薄壳：旧的调用契约（只给版本串，读不到返回 None）；要诊断原因用 ``exe_file_version``。"""
    return exe_file_version(exe_path)[0]


def _version_info_file_version(vinfo_path):
    try:
        txt = open(vinfo_path, encoding="utf-8").read()
    except Exception:
        return None
    m = re.search(r"FileVersion',\s*u'(\d+\.\d+\.\d+\.\d+)'", txt)
    return m.group(1) if m else None


# ---------------------------------------------------------------------------
# README 解析 / 编辑
# ---------------------------------------------------------------------------

def load_readme(root):
    return open(os.path.join(root, README_REL), encoding="utf-8").read()


#: 顶部那行的**标签**（两种都接受 —— 2026-10-25 §112 轮 A1 根治项）。
#:
#: 为什么要两种：「最近正式发版」是**已发版**轴；「最近构建」是 2026-10-22 验收轮
#: 为标注「该构建不得分发」而临时改的写法（见 §1.1b R1-8）。此前解析器**只认前者**
#: ⇒ 那行一被改，第 ⑦ 步立刻抛「无法解析」⇒ **整条发版链路当场失效**；
#: 而这条链路**只在真发版时才跑** ⇒ 无人发版时它不存在 ⇒ 门禁再全也照不到。
#:
#: ⚠ 两种标签的**语义不同**（前者＝已发版，后者＝仅构建）⇒ 解析时**保留原标签**、
#:   重写时按原标签写回 ⇒ 绝不擅自把「最近构建」改写成「最近正式发版」
#:   （那会把「不得分发」的构建说成已发版 ⇒ 误交付）。
HEADER_LABELS = ("最近正式发版", "最近构建")


def parse_current_version_block(readme):
    """从顶部那行解析旧语义版本、旧摘要、旧说明文件名与**原标签**。

    返回 dict: sem / desc / notefile（如 发布说明_2026.9.17.0036.md）/ label。

    ⚠ 2026-10-18 订正：本函数原按 ``**当前版本：v…**`` 解析，而 release/README.md
    在「两轴分开写」改造后用的标题是 ``**最近正式发版：v…**``（开发版本轴由
    version.py 承担，不再写进本文件）。格式漂移导致发版第 ⑦ 步直接抛
    「无法解析」——发版链路在无人发版时不会暴露，属典型的「守卫没跑就失效」。
    现统一按文档的**实际文案**解析。

    ⚠ 2026-10-25 §112 轮 A1：**兼容两种标签**（见 ``HEADER_LABELS``）⇒
    维护者把表头改成「最近构建」（标注"不得分发"）时，发版链路**不再当场崩**。
    """
    m = re.search(
        # 本块可能跨两行（「，」在行尾、「见 [...]」在次行），故用 re.S 让 . 匹配换行，
        # 且不要求「，」与「见」紧邻；[）)] 兼容全角/半角收尾。
        r"^\*\*(?P<label>%s)：v([\d.]+)\*\*（(.+?)见 \[[^\]]*\]\([^\]]*/(发布说明_[\d.]+\.md)\)[）)]"
        % "|".join(HEADER_LABELS),
        readme, re.M | re.S,
    )
    if not m:
        raise RuntimeError(
            "无法从 release/README.md 解析顶部那行（应形如 "
            "「**最近正式发版：v<版本>**（…见 [docs/release/发布说明_<版本>.md](…)）"
            "或「**最近构建：v<版本>**（…）」；两种标签都接受）")
    return {"sem": m.group(2), "desc": m.group(3).strip().rstrip("，"),
            "notefile": m.group(4), "label": m.group(1)}


def parse_current_zip_full(readme):
    """从「现行可部署产物」行解析旧全版本（zip 基名里的 年.月.日.HHMM）。"""
    m = re.search(r"\[" + re.escape(ZIP_PREFIX) + r"([\d.]+)\.zip\]", readme)
    return m.group(1) if m else None


def update_readme(readme, old, new_sem, new_full, new_desc, new_date):
    """返回更新后的 README 文本。

    操作：① 替换顶部「最近正式发版」行；② 替换「现行可部署产物」zip 基名；
          ③ 在历史版本表插入旧版本一行。
    """
    # ① 顶部那行（「最近正式发版」/「最近构建」—— **按原标签写回**）
    # ⚠ 版本号必须写**四段全版本**（年.月.日.HHMM），不能写三段语义版本：
    #   `docs/release/` 下的发布说明文件名带四段，`_verify_doc_meta` 的
    #   RE_LAST_RELEASE 会拿文档声明去与「数值最大的发布说明版本」比对 ——
    #   写三段会直接判红（2026-10-18 发版本实测）。语义版本由 version.py 承担。
    # ⚠ **保留原标签**（§112 轮 A1）：维护者把表头写成「最近构建」是在标注
    #   「该构建不得分发」⇒ 重写时若一律写成「最近正式发版」＝ 把不得分发的构建
    #   说成已发版 ⇒ **误交付**。故标签随原文走。
    label = old.get("label") or HEADER_LABELS[0]
    new_header = (
        "**%s：v%s**（%s：%s，见 "
        "[docs/release/发布说明_%s.md](../records/releases/发布说明_%s.md)）"
        % (label, new_full, new_date, new_desc, new_full, new_full)
    )
    readme, n1 = re.subn(
        # re.S：容忍该块跨两行；[）)] 兼容全角/半角收尾。
        r"^\*\*%s：v[\d.]+\*\*（.*?见 \[[^\]]*\]\([^\]]*\)[）)]" % re.escape(label),
        lambda _m: new_header, readme, count=1, flags=re.M | re.S,
    )
    if n1 != 1:
        raise RuntimeError("替换顶部「%s」行失败（命中 %d 次）" % (label, n1))

    # ② 现行可部署产物 zip 基名（旧全版本 → 新全版本）
    old_full = parse_current_zip_full(readme)
    if old_full:
        pat = re.escape(ZIP_PREFIX + old_full + ".zip")
        readme, n2 = re.subn(pat, ZIP_PREFIX + new_full + ".zip", readme, count=2)
        if n2 < 1:
            raise RuntimeError("替换「现行可部署产物」zip 基名失败")
    else:
        sys.stderr.write("⚠ 未能解析旧 zip 基名，未自动更新「现行可部署产物」行，请手改。\n")

    # ②b 同一段里的「构建版本 <全版本>」括注 —— **必须跟着走**。
    # ⚠【2026-10-27 实测】此前**只换 zip 基名、不换括注里的版本** ⇒ 该括注长期停在
    #   2026.10.25.1512（而 zip 已是 0912）⇒ **每发一版就漂一次** ⇒
    #   本轮被 `_verify_doc_meta` 的新宽锚 `RE_BUILD_VERSION` **当场抓到**。
    #   ⇒ 现在由脚本自动同步，不再依赖「人工复核」。
    readme, n2b = re.subn(
        rf"(构建版本\s*){_lib.VER_SEG}",
        lambda _m: _m.group(1) + new_full, readme)
    if n2b == 0:
        sys.stderr.write("⚠ 未找到「构建版本 …」括注（若该行已无此括注，可忽略）。\n")

    # ③ 历史版本表插入旧版本一行（在「## 历史版本」后首个分隔行之后）
    m = re.search(r"(## 历史版本\b.*?\n)(\|[-\s|]+\|\n)", readme, re.S)
    if not m:
        raise RuntimeError("未找到历史版本表分隔行，无法插入旧版本行")
    # 【2026-10-22 修复 · 一处真实缺陷】原实现**无去重** ⇒ 同一个旧版本被插入**多行**
    # （本轮实测：release/README.md 的历史表里 v2026.10.22.1216 那行**重复了 4 遍** ——
    #  原因是"重出同一版"时第 ⑦ 步会再跑一次，每次都插一行）。
    # 根因：发版链路**允许重跑**（重出同一构建号是常规操作），而插入逻辑假定"每个旧版本只出现一次"。
    # ⇒ 判据：历史表里**已有该版本行** ⇒ 不再插入（把重复行留给人工清理，不自动改历史）。
    existing = "| v%s |" % old["sem"]
    if old["sem"] == new_full:
        # 【2026-11-10 §294 二轮 · 实测缺陷】**重出同一构建号**时，header 里的"旧版本"
        # 就是它自己 ⇒ 再插行会写成「| v2026.11.10.1828 | … | 已被 v2026.11.10.1828 取代 |」
        # = **自我取代**（`tests/test_release_tool.py` 判红，且"已归档"是假话）。
        # 判据：**没有任何版本被取代** ⇒ 不插行。原去重只查"该版本行是否已存在"，
        # 挡不住这种"用当前版当旧版"的情形。
        sys.stderr.write("⚠ 本次重出同一构建号 v%s ⇒ 无版本被取代 ⇒ 跳过历史表插入。\n"
                         % new_full)
    elif existing in readme:
        sys.stderr.write("⚠ 历史版本表已有 %s 一行 ⇒ 跳过插入"
                         "（此前无去重 ⇒ 重出同一版会产生重复行）。\n" % existing)
    else:
        # 「已被 v… 取代」用**完整构建号**（new_full），不用三段语义版本（new_sem）：
        # 后者会写成「已被 v2026.10.22 取代」——看着像个版本号，实际指的是 2026.10.22.**1609**，
        # 而同表里其它行写的都是四段全版本 ⇒ 口径不一致。
        row = "| v%s | %s | archive/（已被 v%s 取代） |\n" % (old["sem"], old["desc"], new_full)
        readme = readme[:m.end()] + row + readme[m.end():]
    return readme


def readme_plan_lines(old, new_full, new_date, new_desc, zip_name, readme):
    """把「README 将被怎么改」摊成可打印的行（**与 `update_readme` 真写的字节同形**）。

    为什么单列成函数（§191）：原先 `--dry-run` 直接把**三段语义版本**印进计划
    （`「最近正式发版」行 -> v2026.11.04`），而 `update_readme` 写的是**四段全版本**
    （`v2026.11.4.0906`，函数里就有注释说明为什么必须四段）⇒ 发版前"人读一遍"读到的
    是另一种形态的号，核对现场会核对不上（与 A31 同族：错误一致地写着 ≠ 口径对）。
    ⇒ 计划和产出**共用这一段文字**，改一处必然另一处跟着变。（历史表那一行**含写侧的去重分支** ⇒ 同号重发时计划会说「不插入」）。
    """
    label = old.get("label") or HEADER_LABELS[0]
    history = ("  - 历史版本表插入：| v%s | %s | archive/（已被 v%s 取代） |"
               % (old["sem"], old["desc"], new_full))
    if ("| v%s |" % old["sem"]) in readme:
        # 与写侧同一判据（update_readme 的 existing 去重）：同号重发**不会**再插一行
        history = ("  - 历史版本表：已有 v%s 那一行 ⇒ **不插入**（重出同一版的常规形态）"
                   % old["sem"])
    return [
        "  - 「%s」行 -> v%s （%s：%s）" % (label, new_full, new_date, new_desc),
        "  - 现行可部署产物 zip -> %s" % zip_name,
        history,
    ]

# ---------------------------------------------------------------------------
# 版本轴判定（§192 · A31 的机制化）
# ---------------------------------------------------------------------------

def same_day_release_state(today: str, tag_dates: list[str]) -> dict:
    """判「今天是否已经发过一版」——**唯一依据是 tag 的创建日期**，不读提交文案。

    :param today: ``YYYY-MM-DD``（本地日期，与 `git --date=short` 同一形态）
    :param tag_dates: 现有发版 tag 的创建日期列表（同样 ``YYYY-MM-DD``）
    :return: ``{"already_today": bool, "date": today, "semantic": "YYYY.MM.DD"（补零两段日）,
                "build_prefix": "年.月.日"（**日不补零**，与 PyInstaller 版本资源同源）,
                "why": 人读的一句话}``

    ⚠ 两个形态是**故意不同**的：语义版本按文档口径补零（`2026.11.04`），
      构建号按 exe 的**数值**四段（`2026.11.4.0906`，日不补零 —— 前导零会让版本资源
      读不回，见陷阱 A15）。把它们混成一个形态就是 A31 的下一种踩法。
    """
    y, m, d = (int(x) for x in today.split("-")[:3])
    already = today in [str(x) for x in tag_dates]
    return {
        "already_today": already,
        "date": today,
        "semantic": "%04d.%02d.%02d" % (y, m, d),
        "build_prefix": "%d.%d.%d" % (y, m, d),
        "why": ("今天已有发版 tag ⇒ **语义版本不变**（发布日期轴），只换构建号 HHMM（§190 先例："
                "同日 .0149 / .0906 同为 2026.11.04）" if already
                else "今天还没有发版 tag ⇒ 语义版本 = 今天（新的一天首发）"),
    }


def tag_creation_dates(root: str) -> list[str]:
    """现取：本仓所有 `v*` 发版 tag 的创建日期（``YYYY-MM-DD``，本地时区）。

    读不到（无 tag / git 不可用）⇒ 返回空表并**如实打印**，让调用侧按「今天首发」判；
    ⚠ 但这不等于"确认没有同日 tag"——所以打印必须出现，别让空表看起来像一条负向凭据。
    """
    import subprocess
    try:
        p = subprocess.run(["git", "tag", "--format=%(refname:short)\t%(creatordate:short)"],
                           cwd=root, capture_output=True, text=True, timeout=30,
                           encoding="utf-8", errors="replace")
    except Exception as exc:  # noqa: BLE001 - git 读不到就明说，不静默
        print("[plan-version] 读 tag 失败（%r）⇒ 按「今天首发」判；⚠ 这不是「没有同日发版」的凭据"
              % (exc,), file=sys.stderr)
        return []
    out: list[str] = []
    for line in (p.stdout or "").splitlines():
        name, _sep, date = line.partition("\t")
        if name.startswith("v") and re.match(r"^\d{4}\.\d{1,2}\.\d{1,2}", name[1:]):
            if date:
                out.append(date.replace("/", "-"))
    return out
# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# W3-4（§208）：发版前置自检 —— 出包之前先问「这一版到底有没有被验过」
# ---------------------------------------------------------------------------
# 为什么挂在这里而不是构建之前：`_verify_evidence_reconciliation` 与 `_verify_pack_freshness`
# 判的都是「凭据 ↔ 现在这枚 exe」，而凭据**只能在构建之后**产生 ⇒ 把闸门放在构建前会造出
# 死锁（要凭据才能构建、要构建才有凭据）。正确位置是**第⑦步出包之前**：包已经打好、真机与
# 产物校验的凭据也已经落盘，此刻问"我现在要交付的这一版，凭据覆盖它吗"才有意义。
#
# 五道闸（collect 负责读现场，judge 只做判定 ⇒ 判别力可以在内存里验，不需要造 git 树）：
#   C1 工作树必须干净          —— 「先提交再构建」是 A10 那条次序红线；脏树出的包无法复现
#   C2 产物校验凭据必须新鲜    —— 直接复用 `_verify_pack_freshness.judge()`，不在这里重写一遍
#   C3 凭据背书的构建号 == 本次要交付的版本 —— 拦住"拿上一版的绿凭据交付新包"
#   C4 最后一次改随包代码的提交必须被凭据 head 覆盖 —— 凭据得**包含**这些字节
#   C5 逃生口必须带理由        —— `--force` 不带 `--force-reason` 一样拒；放行写进
#                                `logs/release_forced.jsonl`（append-only 留痕，不污染凭据文件本身）
FORCED_LOG_REL = ("logs", "release_forced.jsonl")


def judge_preflight(ctx: dict) -> tuple[list[str], list[str], list[str]]:
    """纯判定 ⇒ `(阻断项, 说明项, 留痕项)`。`ctx` 由 `collect_preflight_context()` 备好。

    两侧真值刻意不同源：C3 一边来自凭据文件、一边来自 exe 版本资源；C4 一边是 git 图、
    一边是凭据里记的 head（同一份 store 里读两次会恒真）。
    """
    blocks: list[str] = []
    notes: list[str] = []
    marks: list[str] = []

    if (ctx.get("status") or "").strip():
        blocks.append("C1 工作树不干净（%d 处改动）⇒ 发版必须先提交；脏树打出的包没人能复现"
                      % len([l for l in ctx["status"].splitlines() if l.strip()]))
    else:
        notes.append("C1 工作树干净 ✓")

    if ctx.get("pack_rc") is None:
        blocks.append("C2 跑不了产物校验对账（`_verify_pack_freshness` 不在场）⇒ 宁可拒发也不放行")
    elif ctx["pack_rc"] != 0:
        for r in ctx.get("pack_reds") or ["（没给出红因）"]:
            blocks.append("C2 %s" % r)
        if ctx["pack_rc"] == 2:
            blocks.append("C2 这台机器没有凭据面（无 logs/）⇒ 真机与产物校验的凭据无从可谈，拒发")
    else:
        notes.append("C2 凭据新鲜且含产物校验（EXECUTED + --with-pack）✓")

    ev_build = ctx.get("evidence_build") or ""
    want = ctx.get("want_build") or ""
    if not ev_build:
        blocks.append("C3 凭据里没有 dist.build ⇒ 无法确认它给哪枚字节背书")
    elif ev_build != want:
        blocks.append("C3 凭据背书的是 %s，而本次要交付 %s ⇒ 这一版的字节没被验过（别拿旧凭据交付新包）"
                      % (ev_build, want))
    else:
        notes.append("C3 凭据与本次交付同一构建号 %s ✓" % want)

    ship, head = ctx.get("ship_last_commit"), ctx.get("evidence_head")
    if not head:
        blocks.append("C4 凭据里没有 git.head ⇒ 无法核对它覆盖到哪次提交")
    elif not ship:
        blocks.append("C4 读不到「最后一次改随包代码的提交」⇒ 判据看不见扫描面，不静默放行")
    elif not ctx.get("covers"):
        blocks.append("C4 随包代码在凭据之后又改过（凭据 head=%s… 未覆盖 %s…）⇒ 重新跑真机与产物校验再出包"
                      % (head[:8], ship[:8]))
    else:
        notes.append("C4 凭据 head 覆盖最后一次随包代码改动 ✓")

    if blocks and ctx.get("force"):
        if not (ctx.get("force_reason") or "").strip():
            blocks.append("C5 用了 --force 却没给 --force-reason ⇒ 没有理由的放行等于没有闸门")
        else:
            marks.append("forced-by=%s reason=%s 放行了 %d 道闸：%s"
                         % (ctx.get("who") or "?", ctx["force_reason"].strip(), len(blocks),
                            " ‖ ".join(b for b in blocks if not b.startswith("C5"))))
            blocks = [b for b in blocks if b.startswith("C5")]
    return blocks, notes, marks


def collect_preflight_context(root: str, want_build: str, pack: tuple | None) -> dict:
    """读现场（git / 凭据 / 守卫），交给 `judge_preflight` 判定。I/O 全在这一层。"""
    import getpass
    import json
    import subprocess

    ctx: dict = {"status": "", "want_build": want_build, "covers": False}
    ctx["status"] = _git_out(root, ["status", "--porcelain"]) or ""
    ctx["pack_rc"], ctx["pack_reds"] = (pack if pack is not None else (None, []))
    ev_path = os.path.join(root, "logs", "e2e_evidence.json")
    try:
        with open(ev_path, "rb") as fh:
            ev = json.loads(fh.read().decode("utf-8", errors="replace"))
    except (OSError, ValueError):
        ev = {}
    ctx["evidence_build"] = str((ev.get("dist") or {}).get("build") or "")
    ctx["evidence_head"] = str((ev.get("git") or {}).get("head") or "")
    # C4 的"随包代码"与 dist 新鲜度守卫**同一口径**（单一源）：排除测试资产与
    # requirements.lock 这类不进入 exe 的输入。此前这里另有一份路径清单（含
    # web/backend/tests/），改一条契约测试就会把"随包代码在凭据之后又改过"判红，
    # 逼着为纯测试改动重跑真机；与 2026-10-24 在 _verify_dist_freshness 里修过的
    # 口径不一致。现在直接取那个守卫的 `_last_shipped_change(root)`。
    import _verify_dist_freshness as _dfresh
    _best, _why = _dfresh._last_shipped_change(root)
    ctx["ship_last_commit"] = (_best[0] if _best else "")
    if ctx["evidence_head"] and ctx["ship_last_commit"]:
        r = subprocess.run(["git", "merge-base", "--is-ancestor", ctx["ship_last_commit"],
                            ctx["evidence_head"]], cwd=root, capture_output=True,
                           text=True, encoding="utf-8", errors="replace", check=False)
        ctx["covers"] = r.returncode == 0
    try:
        ctx["who"] = getpass.getuser()
    except Exception:
        ctx["who"] = ""
    return ctx


def _git_out(root: str, args: list[str]) -> str:
    """只读 git 命令取 stdout；失败返回空串（由判定层当「看不见扫描面」处理，不静默放行）。"""
    import subprocess

    r = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", check=False)
    # ⚠ 必须 strip：`git log --format=%H` 的 stdout 以换行结尾，带着它去问 merge-base 会得到
    #   「同一个 sha 不覆盖自己」的**假红**（§208 首跑就被这一格骗到，先分诊才没去改事实）。
    return r.stdout.strip() if r.returncode == 0 else ""


def record_forced(root: str, mark: str) -> str:
    """留痕落 `logs/release_forced.jsonl`（append-only）——不动凭据文件，免得污染它的语义。"""
    path = os.path.join(root, *FORCED_LOG_REL)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    line = "%s %s\n" % (_dt.datetime.now().isoformat(timespec="seconds"), mark)
    with open(path, "a", encoding="utf-8", newline="\n") as fh:
        fh.write(line)
    return path


def _selftest_preflight() -> list[str]:
    """判别力自检（纯内存）：五道闸各一格"关掉它就会红"，外加逃生口两格。"""
    bad: list[str] = []

    def check(name: str, got: bool) -> None:
        if not got:
            bad.append(name)

    base = {"status": "", "pack_rc": 0, "pack_reds": [], "evidence_build": "2026.11.5.0910",
            "want_build": "2026.11.5.0910", "evidence_head": "a" * 40, "ship_last_commit": "b" * 40,
            "covers": True}
    b, n, m = judge_preflight(dict(base))
    check("① 现场齐备 ⇒ 不阻断且说明五项里含 C1~C4", not b and len(n) == 4 and not m)

    b, _n, _m = judge_preflight({**base, "status": " M src/a.py\n?? x\n"})
    check("② 工作树脏 ⇒ C1 阻断", any(x.startswith("C1") for x in b))
    b, _n, _m = judge_preflight({**base, "pack_rc": 1, "pack_reds": ["F3 凭据已超龄：34.6 天"]})
    check("③ 凭据不新鲜 ⇒ 复用守卫的红因原样端出来（不重写一遍判据）",
          any("34.6 天" in x for x in b))
    b, _n, _m = judge_preflight({**base, "pack_rc": 2})
    check("④ 没有凭据面 ⇒ 拒发（不把环境缺失读成可以放行）", any(x.startswith("C2") for x in b))
    b, _n, _m = judge_preflight({**base, "evidence_build": "2026.11.4.0906"})
    check("⑤ 凭据给的是上一版字节 ⇒ C3 阻断（这是本轮最要拦的形状）",
          any(x.startswith("C3") and "2026.11.4.0906" in x for x in b))
    b, _n, _m = judge_preflight({**base, "covers": False})
    check("⑥ 随包代码在凭据之后又改过 ⇒ C4 阻断", any(x.startswith("C4") for x in b))
    b, _n, _m = judge_preflight({**base, "evidence_head": ""})
    check("⑦ 凭据没记 head ⇒ 判据看不见扫描面，宁可拒发", any(x.startswith("C4") for x in b))

    dirty = {**base, "status": " M src/a.py\n"}
    b2, _n2, m2 = judge_preflight({**dirty, "force": True})
    check("⑧ 有阻断项 + --force 但没理由 ⇒ 仍然阻断（没有无声逃生口）",
          any(x.startswith("C5") for x in b2) and not m2)
    b3, _n3, m3 = judge_preflight({**dirty, "force": True, "force_reason": "hotfix 已口头评审",
                                   "who": "zcx"})
    check("⑨ 有阻断项 + --force + 理由 ⇒ 放行且生成留痕", not b3 and len(m3) == 1 and "hotfix" in m3[0])
    return bad


def build_arg_parser():
    p = argparse.ArgumentParser(description="发版第⑦步自动化：zip + 归档 + 更新 README")
    p.add_argument("--dry-run", action="store_true", help="只打印计划，不写任何文件")
    p.add_argument("--plan-version", action="store_true",
                   help="只打印版本轴判定（今天是否已发过版 ⇒ 换语义版本还是只换构建号），不写任何文件")
    p.add_argument("--selftest", action="store_true",
                   help="只跑判别力自检（手册版本闸 + 历史表去重 + 发版前置五道闸；纯内存，不需 exe）")
    p.add_argument("--preflight", action="store_true",
                   help="只跑「发版前置自检」（凭据新鲜度 + 它是否覆盖本次要交付的字节），不写任何文件")
    p.add_argument("--force", action="store_true",
                   help="逃生口：带着理由放行前置闸（必须同时给 --force-reason，否则一样拒）")
    p.add_argument("--force-reason", default=None,
                   help="为什么放行（写进 logs/release_forced.jsonl 留痕；不给就等于没开逃生口）")
    p.add_argument("--root", default=ROOT, help="项目根（测试用，默认仓库根）")
    p.add_argument("--build-hhmm", default=None,
                   help="构建时分 HHMM（如 0304）；缺省从 exe 版本资源 / build/version_info.txt 读取")
    p.add_argument("--desc", default=None, help="「最近正式发版」行的发布摘要（默认沿用旧行）")
    p.add_argument("--date", default=None, help="日期 YYYY-MM-DD（默认今天）")
    return p


# ---------------------------------------------------------------------------
# T3-b 历史归档清理（2026-10-25 维护者拍板：**自动**，挂进发版流程）
# ---------------------------------------------------------------------------
# 拍板结论：① `dist/archive/` 的旧安装器留最近 **5 个版本**；
#           ② `release/archive/` 的旧发版 zip 留最近 **3 个**；
#           ③ `logs/` 不设上限（真机证据**永不删**）⇒ 这三个数字是**单一事实源**
#           （`tools/_plan_archive_cleanup.py::KEEP_*`），改口径要同步改那里的常量。
#
# 为什么挂在这里：第 ⑦ 步刚把「上一版 zip / dist 历史产物」归档进 archive/ ⇒
# 此时清到保留期才**名副其实**（否则 archive/ 会单调膨胀 ⇒ 实测已到 3.2 GB）。
#
# 红线（与清理工具同款）：**不碰 `data/`**（用户业务数据）· **不碰 logs/**
# （本轮口径 logs 不删）· **不碰当前版本产物**（不在 archive/ 里）。
# 清理**失败不得阻断发版**（产物已经打好）⇒ 响亮留痕即可。
def run_archive_cleanup(root: str) -> int:
    """按已拍板口径把归档清到保留期（返回子进程 rc；0 = 成功）。

    ⚠ 走**子进程**（与本文件里其它工具一致）⇒ 清理工具自己的常量与默认值
    就是口径来源，不在这里复制第二份。
    """
    _tool = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "_plan_archive_cleanup.py")
    if not os.path.isfile(_tool):
        print("  ! 找不到归档清理工具：%s（本次不清理，请手工跑）" % _tool)
        return 1
    import subprocess as _sp
    p = _sp.run([sys.executable, _tool, "--apply", "--root", root],
                 cwd=root, capture_output=True, text=True,
                 encoding="utf-8", errors="replace")
    for _ln in (p.stdout or "").splitlines():
        if _ln.strip():
            print("  " + _ln)
    if p.returncode != 0:
        print("  ! 归档清理失败（rc=%d）——**发版不受影响**，请手工处理：%s"
              % (p.returncode, (p.stderr or "").strip()[:200]))
    return p.returncode


# ⚠ 位置有讲究：本文件里 `main()` 必须是**最后一个模块级 def** —— `tests/test_release_tool.py::test_readme_computed_before_side_effects` 用这条启发式
#   定位「真实执行段」（取最后一个 `def` 之后的行去找 shutil.move / zf.write 之类副作用，确认 README 更新排在它们之前）。
#   把任何函数追加到 main() 之后都会让那条守卫看不见扫描面而判红（§208 亲历）。将来它若换成 AST 判据，这条注释即可退役。
def _run_preflight(root: str, want_build: str, force: bool = False,
                   force_reason: str | None = None) -> int:
    """跑一遍前置闸并打印；`0` = 放行（含带留痕的强制放行），`2` = 拒绝出包。"""
    try:
        import _verify_pack_freshness as pf_mod

        rc, reds, _notes = pf_mod.judge(root)
        pack = (rc, reds)
    except Exception as exc:  # 守卫不在场也要能拒发，而不是"看不见就算过"
        pack = (None, ["_verify_pack_freshness 不可用：%s" % exc])
    ctx = collect_preflight_context(root, want_build, pack)
    ctx["force"] = force
    ctx["force_reason"] = force_reason or ""
    blocks, notes, marks = judge_preflight(ctx)
    print("===== 发版前置自检（W3-4）=====")
    for n in notes:
        print("  ✓ %s" % n)
    for b in blocks:
        print("  ✗ %s" % b)
    for m in marks:
        print("  ! 强制放行留痕：%s" % m)
        print("     已写入 %s" % record_forced(root, m))
    if blocks:
        print("----- 结果：REFUSE(2) 不出包 —— 先补齐上面这几格，或显式 --force --force-reason 留痕 -----")
        return 2
    print("----- 结果：PASS 可以出包 -----")
    return 0


def main(argv=None):
    args = build_arg_parser().parse_args(argv)
    root = os.path.abspath(args.root)

    if args.plan_version:
        # 发版前的第一件事：版本轴判定（§192 · A31）——只打印，不碰任何文件
        # （`_dt` 用模块顶部那个：这里再 import 一次会把顶层名字遮掉，ruff F401 会判未用）
        st = same_day_release_state(_dt.date.today().isoformat(), tag_creation_dates(root))
        print("[plan-version] 今天=%s ‖ 已有同日发版=%s" % (st["date"], st["already_today"]))
        print("[plan-version] 语义版本=%s ｜ %s" % (st["semantic"], st["why"]))
        print("[plan-version] 构建号形态=%s.HHMM（日不补零，与 exe 版本资源同源，见陷阱 A15）"
                      % st["build_prefix"])
        return 0
    if args.preflight:
        sem, full = read_build_version(root, args.build_hhmm)
        if not full:
            print("[preflight] 读不出本次构建版本 ⇒ 无法核对凭据覆盖哪枚字节")
            return 2
        blocked = blocked_build_reason(full)
        if blocked:
            print("✗ %s" % blocked)
            return 2
        return _run_preflight(root, full, force=args.force, force_reason=args.force_reason)
    if args.selftest:
        print("===== release.py --selftest（随包手册版本闸 + 历史表去重 + 发版前置五道闸）=====")
        sp = _selftest_manual_version()
        for pr in sp:
            print("  FAIL " + pr)
        dp = _selftest_history_row_dedup()
        for pr in dp:
            print("  FAIL " + pr)
        if sp or dp:
            print("----- 结果：FAIL -----")
            return 1
        print("  判别力自检（手册闸）：一致不误报 / 错版本判红 / 旧版手册判红 / 格式变更判红，"
              "四类均符合预期 ✓")
        print("  判别力自检（历史表）：已有同版本行不重复插入 / 无该行必插入 / "
              "「已被 v…」用四段全版本 / 重出同一构建号不插行（防自我取代），四类均符合预期 ✓")
        if not blocked_build_reason("2026.10.21.1606") or blocked_build_reason("2026.12.5.2221"):
            print("  FAIL 禁用构建黑名单判别力不符预期")
            return 1
        print("  判别力自检（禁用构建）：.1606 必须拒绝 / 当前构建必须放行，两类均符合预期 ✓")
        pp = _selftest_preflight()
        for pr in pp:
            print("  FAIL " + pr)
        if pp:
            print("----- 结果：FAIL（发版前置自检 %d 格不合预期）-----" % len(pp))
            return 1
        print("  判别力自检（发版前置五道闸）：齐备不阻断 / 脏树 / 凭据超龄 / 无凭据面 / "
              "凭据给旧字节 / 代码在凭据之后又改 / 无扫描面 / force 无理由仍拒 / force 有理由留痕，"
              "九类均符合预期 ✓")
        print("----- 结果：PASS -----")
        return 0

    sem, full = read_build_version(root, args.build_hhmm)
    if not full:
        print("✗ 无法确定构建版本（全版本）。请传 --build-hhmm HHMM，或确保 "
              "dist/%s 带版本资源 / build/version_info.txt 存在。" % EXE_NAME)
        return 2
    blocked = blocked_build_reason(full)
    if blocked:
        print("✗ %s" % blocked)
        return 2

    try:
        manual_text = render_manual(root, full, args.date or _dt.date.today().isoformat())
    except RuntimeError as exc:
        print("✗ %s" % exc)
        return 2

    # —— W3-4 发版前置自检（第⑦步出包之前的闸门）——
    pf = _run_preflight(root, full, force=args.force, force_reason=args.force_reason)
    if pf != 0:
        return pf

    zip_name = "%s%s.zip" % (ZIP_PREFIX, full)
    exe_path = os.path.join(root, "dist", EXE_NAME)
    note_path = os.path.join(root, "records", "releases", "发布说明_%s.md" % full)
    zip_path = os.path.join(root, "release", zip_name)
    # 安装器（第 ⑧ 步产物）。2026-09-28 老大拍板「安装器随 zip 一起交付」
    # → 白名单由三件套升级为**四件套**。版本须与 zip 的 full 一致，
    #   即构建时须 `ISCC /DAppVersion=<full> packaging/installer.iss`。
    installer_name = "%s_安装器_%s.exe" % (EXE_NAME[:-4], full)
    installer_path = os.path.join(root, "dist", installer_name)

    # ---- 前置校验（严格白名单：任一缺失即中止）----
    problems = []
    if not os.path.exists(exe_path):
        problems.append("缺失 exe：%s" % exe_path)
    if not os.path.exists(note_path):
        problems.append("缺失发布说明：%s（请先写 records/releases/发布说明_%s.md）" % (note_path, full))
    if not os.path.exists(installer_path):
        problems.append(
            "缺失安装器：%s\n"
            "      请先跑流水线表第 ⑨ 步：`ISCC /DAppVersion=%s packaging/installer.iss`\n"
            "      （安装器已定为随 zip 同发，故缺失即中止 —— 不静默降回三件套）"
            % (installer_path, full))
    if not problems:
        # 手册由 docs/USAGE.md 现场生成，页首版本必须与本次打包版本一致。
        problems += check_manual_text(manual_text, full, "docs/USAGE.md")
    if problems:
        print("✗ 第 ⑦ 步前置校验失败，已中止（绝不带病打包）：")
        for pr in problems:
            print("  - %s" % pr)
        return 2

    # 【2026-07-20 交付评审 · 阻断】**dist 新鲜度闸**：源码改了而 exe 落后 ⇒ 拒绝打包。
    # 背景：此前第 ⑦ 步**优先读 exe 自己的版本资源**、只查四件套「存在」⇒
    #   源码改了 8 个提交（含 R4 鉴权修复）后直接跑第⑦步，**会打旧 exe 并且全绿**
    #   ⇒ 照现状发版＝交付旧程序。
    _fresh = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                         "_verify_dist_freshness.py")
    if not os.path.isfile(_fresh):
        print("✗ 第 ⑦ 步缺少 dist 新鲜度守卫（%s）—— 判不出 exe 是否落后于源码，"
              "已中止（fail-closed：守卫缺位不得当成通过）" % _fresh)
        return 2
    import subprocess as _sp
    _p = _sp.run([sys.executable, _fresh], cwd=root, capture_output=True,
                  text=True, encoding="utf-8", errors="replace")
    for _ln in (_p.stdout or "").splitlines():
        if _ln.strip():
            print("  " + _ln)
    if _p.returncode != 0:
        if _p.returncode == 1:
            print("✗ dist 的 exe 落后于源码 —— 已中止（绝不打旧 exe）：")
            print("  修复：py -3 tools/dev.py build --version <全版本>")
        else:
            print("✗ dist 新鲜度守卫未能判定（rc=%d）—— 已中止（不得跳过该闸）"
                  % _p.returncode)
        return 2

    # ---- 归档上一版 zip（在生成新 zip 之前，避免把新 zip 也算作「上一版」）----
    release_dir = os.path.join(root, "release")
    prev_zips = sorted(
        fn for fn in os.listdir(release_dir)
        if fn.startswith(ZIP_PREFIX) and fn.endswith(".zip") and fn != zip_name
    )

    # ---- README 解析 ----
    readme = load_readme(root)
    old = parse_current_version_block(readme)
    new_desc = args.desc if args.desc else old["desc"]
    new_date = args.date if args.date else _dt.date.today().strftime("%Y-%m-%d")

    if args.dry_run:
        print("=== DRY-RUN：仅打印计划，不写任何文件 ===")
        print("语义版本 : %s" % sem)
        print("构建版本 : %s" % full)
        print("目标 zip : %s" % zip_path)
        print("白名单（严格四件套）：")
        print("  - %s" % exe_path)
        print("  - %s" % installer_path)
        print("  - docs/USAGE.md -> release/用户手册.md（打包时生成）")
        print("  - %s" % note_path)
        print("将归档上一版 zip（%d 个）：" % len(prev_zips))
        for z in prev_zips:
            print("  - %s  ->  release/archive/" % z)
        stale = dist_archive_plan(os.path.join(root, "dist"), full)
        print("将归档 dist 顶层历史 exe（%d 个）：" % len(stale))
        for src, dst in stale:
            print("  - %s  ->  %s" % (os.path.relpath(src, root), os.path.relpath(dst, root)))
        nd = non_deliverable_plan(os.path.join(root, "dist"), full,
                                  skip={src for src, _ in stale})
        print("将隔离 dist 顶层非交付物（%d 项，含业务数据）：" % len(nd))
        for src, dst in nd:
            print("  - %s  ->  %s" % (os.path.relpath(src, root), os.path.relpath(dst, root)))
        print("README 更新：")
        for _plan_line in readme_plan_lines(old, full, new_date, new_desc, zip_name, readme):
            print(_plan_line)
        return 0

    # ---- 真实执行 ----
    # 【P2-g 修复 2026-10-11】**先算好 README，再做任何有副作用的动作**。
    # 原顺序是「归档上一版 zip → 写新 zip → 归档 dist 历史 exe → update_readme()」，
    # 而 update_readme() 会抛 RuntimeError（版本号找不到 / 替换次数不符）。
    # 一旦它抛错，现场就是「旧 zip 已移走 + 新 zip 已生成 + dist 历史件已归档 +
    # README 未更新」——zip 与归档是不可逆的副作用，README 却是没更新的，
    # 状态自相矛盾且难以判断该回滚哪一步。现把这段纯计算提到最前面：
    # 它失败就一个文件都没动，失败模式回到「什么都没发生」。
    new_readme = update_readme(readme, old, sem, full, new_desc, new_date)

    archive_dir = os.path.join(release_dir, "archive")
    os.makedirs(archive_dir, exist_ok=True)
    for z in prev_zips:
        src = os.path.join(release_dir, z)
        dst = os.path.join(archive_dir, z)
        if os.path.exists(dst):
            os.remove(dst)
        shutil.move(src, dst)
        print("归档：%s -> release/archive/" % z)

    if os.path.exists(zip_path):
        os.remove(zip_path)
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.write(exe_path, arcname=EXE_NAME)
        # 【2026-11-17 §344 onedir】``_internal/`` 必须随包：onedir 形态下 exe 依赖
        # **同级目录**里的 dll/pyd/datas（这正是它免掉每次启动自解压的原因）。
        # 只打 exe 的话，用户解压后双击会立刻报「找不到 python314.dll」。
        # 仍然不用"整目录打包"：这里按 dist 内的相对路径显式写入，白名单外的
        # 东西（archive/、logs/、backups/）结构上不可能被带进来。
        internal_dir = os.path.join(os.path.dirname(os.path.abspath(exe_path)),
                                    INTERNAL_DIR_NAME)
        n_internal = 0
        if os.path.isdir(internal_dir):
            base = os.path.dirname(os.path.abspath(exe_path))
            for cur, _dirs, files in os.walk(internal_dir):
                for fn in files:
                    ap = os.path.join(cur, fn)
                    rel = os.path.relpath(ap, base).replace(os.sep, "/")
                    zf.write(ap, arcname=rel)
                    n_internal += 1
        # 2026-10-06（H 修复）：随包手册里的**跨目录 md 链接在 release/ 下全部解析不到**
        # —— 链接是按 docs/ 目录结构写的相对路径（开发日志.md / 项目总览.md 等），
        # 拷进 zip 后一点即 404，最终用户拿到的是"断链手册"。
        # 既有校验 `diff docs/USAGE.md release/用户手册.md` 只能证明"两处一样坏"。
        # 打包时把跨目录 md 链接**改写为纯文本**（保留可见文字，不丢信息），
        # 源文件不动（docs/ 下那些链接是有效的）。
        zf.writestr("用户手册.md", _strip_cross_doc_links_text(manual_text))
        zf.write(note_path, arcname="发布说明_%s.md" % full)
        zf.write(installer_path, arcname=installer_name)
    print("打包：%s（%d 项：exe + 安装器 + 手册 + 发布说明 + %s/ 内 %d 个文件）"
          % (zip_path, 4 + n_internal, INTERNAL_DIR_NAME, n_internal))
    if n_internal == 0:
        # 缺 _internal 的包是**装完就起不来**的包 —— 宁可这轮不出包也不能静默发出去。
        raise RuntimeError(
            "出包校验失败：dist 下没有 %s/（或为空）⇒ onedir 形态的 exe 缺依赖文件，"
            "这个 zip 发出去用户双击就报「找不到 python314.dll」。"
            "请先用 dev.py build 重新构建。\nzip 已写出但不完整：%s"
            % (INTERNAL_DIR_NAME, zip_path))

    # ---- R3-2（2026-10-19）：SBOM + SHA256SUMS 变成**流水线产物** ----
    # 此前这两样是**手工**产物：SBOM 只有 8 个 component（= requirements.txt 的直接依赖，
    # 而 lock 有 78 个包 ⇒ 少报 70 个），校验和则根本没生成过。
    # 现在随打包**一并产出** ⇒ 发版即自带，不再依赖"谁记得手做"。
    _gen = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "_gen_release_artifacts.py")
    _gen_failed = False
    if os.path.isfile(_gen):
        import subprocess
        for flag in ("--sbom", "--sha256sums"):
            p = subprocess.run([sys.executable, _gen, flag, "--version", full],
                               cwd=root, capture_output=True, text=True,
                               encoding="utf-8", errors="replace")
            out = (p.stdout or "").strip()
            print(out if out else "  ! 产物生成器无输出（rc=%d）" % p.returncode)
            if p.returncode != 0:
                _gen_failed = True
                print("  ! 产物生成失败（rc=%d）：%s" % (p.returncode, (p.stderr or "").strip()[:300]))
    else:
        _gen_failed = True
        print("  ! 找不到产物生成器：%s（SBOM / 校验和未生成）" % _gen)
    if _gen_failed:
        # 【2026-07-20 交付评审】产物生成失败**不得**还返回 0 ——
        #   此前只打印 "!"，第⑦步照样报"完成" ⇒ 发出去的是**没有 SBOM/校验和的包**。
        #   现在：明确失败并指出去哪补。
        print("✗ 第 ⑦ 步：SBOM / 校验和生成失败 —— 已中止（不带病交付）。")
        print("  修复：确认 %s 可用后重跑（py -3 tools/_gen_release_artifacts.py --sbom "
              "--sha256sums --version %s）" % (_gen, full))
        return 2

    # ---- E9：dist 顶层历史 exe 自动归档（白名单外一律进 dist/archive/<构建号>/）----
    # 先把归档计划**认领**的源路径记下来 ⇒ 下面隔离时跳过它们（两道工序认领同一文件
    # 的口径分裂，§123 轮 dry-run 实测：陈旧安装器同时报进「归档」与「隔离」两节）。
    _claimed_by_archive = {src for src, _ in
                           dist_archive_plan(os.path.join(root, "dist"), full)}
    for src, dst in archive_stale_dist(os.path.join(root, "dist"), full):
        print("归档 dist 历史产物：%s -> %s" % (os.path.relpath(src, root),
                                               os.path.relpath(dst, root)))
    # ---- E9b（§123 轮 P2-5）：再隔离**非交付物**（backups/ logs/ 等运行长出来的条目）----
    # 顺序要紧：上面刚把历史 exe 归进 archive/<构建号>/，这里收的才是"根本不是产物"的东西。
    # ⚠ 归档**失败留原位**的那条也不许被这里悄悄搬进 _非交付物/（skip 兜底）——
    #   让卫生守卫继续大声判红，比换个地方藏起来诚实。
    for src, dst in quarantine_non_deliverables(os.path.join(root, "dist"), full,
                                                skip=_claimed_by_archive):
        print("隔离 dist 非交付物：%s -> %s" % (os.path.relpath(src, root),
                                               os.path.relpath(dst, root)))

    # new_readme 已在**任何副作用之前**算好（见上方 P2-g 修复），此处只落盘
    backup = os.path.join(release_dir, "README.md.bak")
    shutil.copy2(os.path.join(release_dir, "README.md"), backup)
    try:
        with (Path(release_dir) / "README.md").open("w", encoding="utf-8") as fh:
            fh.write(new_readme)
    except Exception:
        # 写失败才保留备份（人工可据此还原），成功则不留下无价值残留
        print("写入 release/README.md 失败，已保留备份：%s" % backup)
        raise
    # 写成功：README 已入库、有 git 历史可回溯，.bak 属纯粹残留 ——
    # 2026-10-18 实测：每次发版都留一个，累积后与「清理无用备份」的整理目标冲突。
    with contextlib.suppress(OSError):
        os.remove(backup)
    print("更新：release/README.md（临时备份已清理）")

    # ---- T3-b：按已拍板口径把归档清到保留期（自动；失败不阻断发版）----
    _cleanup_rc = run_archive_cleanup(root)
    print()
    print("=== 第 ⑦ 步完成 ===")
    print("产物：%s" % zip_path)
    print("请人工复核「真机发版门禁」叙述行是否需同步更新（版本类括注已由脚本自动同步）。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
