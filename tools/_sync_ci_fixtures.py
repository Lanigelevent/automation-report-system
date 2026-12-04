#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""CI 基准夹具的**显式同步器**（§159 轮 · 维护者拍板：保持人触发，只加一条子命令）。

要解决的是"最后一公里"
----------------------
漂移本身早有判据（``tools/_verify_ci_fixture_sync.py``），§158 又把它挪到真机轮收尾那一刻
显示（``_write_e2e_evidence.py`` 的那行提示）。但**看见 ≠ 处理**：处理动作一直是"人肉复制
四个文件 + 手工备份旧的那份"，口径只写在 ``memory/工作现场.md`` 里 ⇒ 换个人接手就得先读文档。
本模块把这套动作收成一个**可重放、可回退、默认不写**的命令。

⚠ 为什么不自动：镜像目录 ``C:\\Users\\ZCX\\<ci-fixtures>\\data`` 在**仓库之外**，
而 CI 的基准来自它。让脚本自己决定什么时候写它，等于把"标准答案"的所有权交给一个工具
⇒ 维护者本轮明确选择「保持人触发」（TODO 〇之二 §159）。

四条安全口径（缺一条就不该上生产）
----------------------------------
1. **默认 dry-run**：不加 ``--apply`` 只打印计划（逐条 rel + 两侧 sha256），**一个字节都不写**。
2. **覆盖前先备份**：要覆盖/要删的镜像侧文件，先按原相对路径复制进 ``--backup-dir``
   （默认 ``logs/_tmp/fixture_sync_<UTC 时刻>/``）；备份没落盘就**不动**那个文件。
3. **工程侧是单向真值**：只读 ``data/``，只写镜像；反向复制（镜像 ⇒ 工程）本工具**不做**
   —— 那会把 CI 基准灌进用户业务数据，是本仓最不能接受的方向。
4. **排除白名单沿用守卫那一份**（``__e2e_run`` / ``backups``）：那两个目录是运行产物，
   同步它们 = 把测试痕迹洗成 CI 基准（陷阱清单里"基准不可污染"的同一条红线）。

多余文件（夹具有、工程无）怎么办
------------------------------
判据把它们记成红（残留脏数据会让 clone 与工程行为分叉）。本工具默认**列出来但不删** ⇒
同步后守卫仍会因 ``夹具多文件`` 红，报告会明说"要真一致请加 ``--prune``"。
``--prune`` 才删，且同样先备份。这么定的理由：删仓库外的文件比复制风险高一级，
不该由一次 ``--apply`` 顺带发生。

用法::

    py -3 -X utf8 tools/_sync_ci_fixtures.py                 # 看计划（不写）
    py -3 -X utf8 tools/_sync_ci_fixtures.py --apply         # 补齐 + 覆盖（先备份）
    py -3 -X utf8 tools/_sync_ci_fixtures.py --apply --prune # 再把多余文件删掉（先备份）
    py -3 -X utf8 tools/_sync_ci_fixtures.py --selftest

退出码：0 = 计划已打印 / 同步后两侧一致；1 = 同步后**仍**不一致（或写失败）；
2 = 环境缺失（工程 ``data/`` 或镜像目录不在场 ⇒ **显式 SKIP，不等于成功**）。
"""
from __future__ import annotations

# 控制台编码兜底：中文 Windows 默认 cp936，打印 ⇒/✗ 会 UnicodeEncodeError ⇒ "崩"与"判红"不可分
try:
    import sys as _sys_c
    for _st_c in (_sys_c.stdout, _sys_c.stderr):
        getattr(_st_c, "reconfigure", lambda **_k: None)(errors="replace")
except Exception:  # noqa: BLE001 - 启动期兜底，失败不影响脚本本身
    pass

import argparse
import datetime as _dt
import hashlib
import os
import shutil
import sys

_TOOLS_DIR = os.path.dirname(os.path.abspath(__file__))
if _TOOLS_DIR not in sys.path:
    sys.path.insert(0, _TOOLS_DIR)

# 单源复用：两侧哈希与排除白名单都由**守卫**定义（这里另抄一份 = 同步器与判据可能各说一套，
# 那就会出现"同步器自称已一致、守卫照样判红"的自相矛盾现场）。
import _verify_ci_fixture_sync as _guard  # noqa: E402

PROJECT_ROOT = os.path.dirname(_TOOLS_DIR)
MODULE_NAME = "_sync_ci_fixtures"


def _sha(path: str) -> str:
    """单文件 sha256（读不了就返回 ``<unreadable>``，让它按漂移处理而不是跳过）。"""
    try:
        with open(path, "rb") as fh:
            return hashlib.sha256(fh.read()).hexdigest()
    except OSError:
        return "<unreadable>"


def plan(project_data: str, fixture_data: str) -> dict:
    """算出三类差异（缺 / 漂移 / 多余），每项是 ``(相对路径, 工程 sha, 镜像 sha)``。

    只列**普通文件**；目录由调用方按需创建。相对路径一律正斜杠（与守卫的键口径一致）。
    """
    proj = _guard._hash_tree(project_data)
    fix = _guard._hash_tree(fixture_data) if os.path.isdir(fixture_data) else {}
    missing = [(r, proj[r], None) for r in sorted(set(proj) - set(fix))]
    extra = [(r, None, fix[r]) for r in sorted(set(fix) - set(proj))]
    drift = [(r, proj[r], fix[r]) for r in sorted(set(proj) & set(fix)) if proj[r] != fix[r]]
    return {"missing": missing, "drift": drift, "extra": extra,
            "project_files": len(proj), "fixture_files": len(fix)}


def _safe_rel(rel: str) -> bool:
    """相对路径必须是"镜像目录内相对"形态。

    ⚠ 别只靠 ``os.path.isabs`` —— 本仓只在 Windows 跑，而 **Windows 的 ``isabs`` 对
    ``/etc/passwd``、``\\\\server\\\\share`` 都返回 ``False``**（POSIX 绝对与 UNC 在 ntpath
    眼里"不是绝对"）。⇒ 显式拒：空串 / 含盘符冒号 / 以斜杠开头 / 任何 ``..`` 段 / 平台 isabs。
    这条不是洁癖：本工具写的是**仓库之外**的目录，越界一笔就是往别人盘上乱写。
    """
    r = rel.replace("\\", "/")
    if not r or ":" in r or r.startswith("/"):
        return False
    parts = [p for p in r.split("/") if p not in ("", ".")]
    if not parts or any(p == ".." for p in parts):
        return False
    return not os.path.isabs(r)


def _backup(src_file: str, backup_root: str, rel: str) -> str | None:
    """把镜像侧那个文件按原相对路径存进备份目录；**失败返回 None**（调用方据此不动它）。"""
    dst = os.path.join(backup_root, rel.replace("/", os.sep))
    try:
        os.makedirs(os.path.dirname(dst) or backup_root, exist_ok=True)
        shutil.copy2(src_file, dst)
    except OSError:
        return None
    return dst if os.path.isfile(dst) else None


def apply_sync(project_data: str, fixture_data: str, backup_root: str,
               prune: bool = False) -> dict:
    """按 ``plan()`` 落地：缺的补、漂移的覆盖、（可选）多余的删；**每个动作先备份**。

    返回 ``{"copied": [...], "pruned": [...], "refused": [...], "backup_dir": str,
    "after": [守卫口径的问题清单]}``。``refused`` 记的是"备份没成功 ⇒ 拒绝动作"的那些，
    它**不是**错误（不静默：报告里必须打印），因为硬写才是更坏的结果。
    """
    report = {"copied": [], "pruned": [], "refused": [], "backup_dir": backup_root, "after": []}
    pl = plan(project_data, fixture_data)
    os.makedirs(backup_root, exist_ok=True)

    for rel, _ps, _fs in pl["missing"] + pl["drift"]:
        if not _safe_rel(rel):
            report["refused"].append((rel, "相对路径不合法（绝对 / .. / 盘符）"))
            continue
        src = os.path.join(project_data, rel.replace("/", os.sep))
        dst = os.path.join(fixture_data, rel.replace("/", os.sep))
        if not os.path.isfile(src):
            report["refused"].append((rel, "工程侧文件在算完计划后消失"))
            continue
        if os.path.exists(dst):                       # 覆盖前必须先有备份
            if not _backup(dst, backup_root, rel):
                report["refused"].append((rel, "镜像侧旧副本备份失败 ⇒ 拒绝覆盖"))
                continue
        try:
            os.makedirs(os.path.dirname(dst) or fixture_data, exist_ok=True)
            shutil.copy2(src, dst)
        except OSError as exc:
            report["refused"].append((rel, "复制失败：%r" % (exc,)))
            continue
        report["copied"].append(rel)

    if prune:
        for rel, _ps, _fs in pl["extra"]:
            if not _safe_rel(rel):
                report["refused"].append((rel, "相对路径不合法（绝对 / .. / 盘符）"))
                continue
            victim = os.path.join(fixture_data, rel.replace("/", os.sep))
            if not _backup(victim, backup_root, rel):
                report["refused"].append((rel, "备份失败 ⇒ 拒绝删除"))
                continue
            try:
                os.remove(victim)
            except OSError as exc:
                report["refused"].append((rel, "删除失败：%r" % (exc,)))
                continue
            report["pruned"].append(rel)

    report["after"] = _guard.sync_problems(project_data, fixture_data)
    report["plan"] = pl
    return report


def default_backup_root(root: str) -> str:
    """默认备份目录：``logs/<MODULE 名>_<UTC 时刻>/``（``logs/`` 不入库 ⇒ 不会污染工作树）。"""
    stamp = _dt.datetime.now(_dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return os.path.join(root, "logs", MODULE_NAME + "_" + stamp)


def render_plan(pl: dict) -> list[str]:
    """把计划打成人类可读行（每行带两侧 sha256 前 8 位，便于事后对账）。"""
    out = []
    for tag, rows in (("补", pl["missing"]), ("覆盖", pl["drift"]), ("多余", pl["extra"])):
        for rel, ps, fs in rows:
            out.append("  %-4s %-46s 工程=%s 镜像=%s"
                       % (tag, rel, (ps or "-")[:8], (fs or "-")[:8]))
    return out


def selftest() -> int:
    """判别力自检：四类必须全对，否则同步器就是一把没有保险的螺丝刀。"""
    import tempfile

    bad = []
    with tempfile.TemporaryDirectory(prefix="sync_fix_") as td:
        proj = os.path.join(td, "data")
        fix = os.path.join(td, "fixture")
        for d in (proj, fix):
            os.makedirs(d)

        def w(base, rel, content):
            fp = os.path.join(base, rel.replace("/", os.sep))
            os.makedirs(os.path.dirname(fp) or base, exist_ok=True)
            with open(fp, "wb") as fh:
                fh.write(content.encode("utf-8"))

        # ① 缺文件 + 漂移：补齐与覆盖都要发生，且覆盖前旧镜像被备份
        w(proj, "templates/a.xlsm", "NEW")
        w(proj, "b/c.txt", "P")
        w(fix, "b/c.txt", "OLD")
        bk = os.path.join(td, "bk1")
        rep = apply_sync(proj, fix, bk)
        if sorted(rep["copied"]) != ["b/c.txt", "templates/a.xlsm"]:
            bad.append("① 该补/该覆盖的没做全：%s" % rep["copied"])
        if not os.path.isfile(os.path.join(bk, "b", "c.txt")):
            bad.append("① 覆盖前没把镜像旧副本备份 ⇒ 不可回退")
        if rep["after"]:
            bad.append("① 同步后守卫口径仍报问题：%s" % rep["after"])

        # ② 多余文件：默认不删（否则一次 --apply 顺带删掉仓库外的东西）
        w(fix, "stray.log", "X")
        bk2 = os.path.join(td, "bk2")
        rep = apply_sync(proj, fix, bk2)
        if rep["pruned"]:
            bad.append("② 没给 --prune 却删了文件：%s" % rep["pruned"])
        if not any("stray.log" in p for p in rep["after"]):
            bad.append("② 多余文件必须留在守卫判据里（'要真一致请加 --prune' 得是真话）")
        if rep["copied"]:
            bad.append("② 已一致还要复制（误报漂移）：%s" % rep["copied"])

        # ③ --prune：删之前必须先备份成功
        rep = apply_sync(proj, fix, os.path.join(td, "bk3"), prune=True)
        if rep["pruned"] != ["stray.log"]:
            bad.append("③ --prune 没删掉多余文件：%s" % rep["pruned"])
        if not os.path.isfile(os.path.join(td, "bk3", "stray.log")):
            bad.append("③ 删除前没备份 ⇒ 不可回退")
        if rep["after"]:
            bad.append("③ prune 后仍不一致：%s" % rep["after"])

        # ④ 排除白名单：运行产物目录既不进计划、也**真的不被复制进镜像**。
        #    ⚠ 第一版这里只断言"计划里没有它们"，而计划本来就是空的 ⇒ **恒真**
        #    （ruff 的 F821 顺手把这行拆开看才发现的）。⇒ 现在三条一起查：
        #    输入侧确实存在这些文件（非空）  哈希面确实看不见它们（白名单生效） 
        #    真跑一次 apply 后镜像里不许出现它们（行为的最后一环）。
        def _all_files(base):
            return sum(len(fns) for _d, _dd, fns in os.walk(base))

        products = ("fixtures/_测试基准/__e2e_run/副本.xlsm",
                    "backups/自动备份_20261101.xlsm")
        w(proj, "templates/模板.xlsm", "BASE")
        for rel in products:
            w(proj, rel, "RUN")
        if any(not os.path.isfile(os.path.join(proj, r.replace("/", os.sep))) for r in products):
            bad.append("④ 输入侧的产物文件没造出来 ⇒ 这一格什么都没测")
        hashed = set(_guard._hash_tree(proj))
        if _all_files(proj) <= len(hashed):
            bad.append("④ 白名单没有真的排掉任何东西（磁盘计数 == 哈希计数）⇒ 这一格恒真")
        if any(r in hashed for r in products):
            bad.append("④ 守卫的哈希面居然包含了运行产物目录 ⇒ 白名单已失效")
        apply_sync(proj, fix, os.path.join(td, "bk4"))
        for rel in products:
            if os.path.isfile(os.path.join(fix, rel.replace("/", os.sep))):
                bad.append("④ 运行产物被同步进镜像：%s" % rel)

        # ⑤ 路径护栏：绝对 / .. / 盘符 / 空串都必须被拒（防"计划之后有人往里塞奇怪的东西"，
        #    也防将来有人拿这个函数去同步非 _hash_tree 来源的清单）
        for evil in ("/etc/passwd", "//server/share/x", "../outside.txt",
                    "C:/Windows/x", "..\\outside.txt", "a/../../b", ""):
            if _safe_rel(evil):
                bad.append("⑤ 非法相对路径被放行：%r" % evil)
        for good in ("templates/a.xlsm", "fixtures/_测试基准/联调汇总表.xlsm", "a/./b.txt"):
            if not _safe_rel(good):
                bad.append("⑤ 合法相对路径被误拒：%r" % good)

    print("  判别力自检：%s" % ("五类全部符合预期 ✓" if not bad else "BAD %d 项" % len(bad)))
    for b in bad:
        print("    ✗ %s" % b)
    return 1 if bad else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=MODULE_NAME)
    ap.add_argument("--root", default=PROJECT_ROOT, help="工程根（取 data/ 用）")
    ap.add_argument("--fixture-dir", default=None,
                    help="镜像目录（缺省按 GITEA_CI_FIXTURES ⇄ 守卫里的默认值取）")
    ap.add_argument("--apply", action="store_true",
                    help="真写（默认只打印计划；不加这个开关 ⇒ 一个字节都不动）")
    ap.add_argument("--prune", action="store_true",
                    help="删除镜像里工程侧没有的文件（仅与 --apply 同时生效；同样先备份）")
    ap.add_argument("--backup-dir", default=None,
                    help="备份目录（默认 logs/%s_<UTC 时刻>/）" % MODULE_NAME)
    ap.add_argument("--selftest", action="store_true", help="判别力自检（临时目录，零残留）")
    args = ap.parse_args(argv)

    print("===== %s =====" % MODULE_NAME)
    if args.selftest:
        return selftest()

    fixture = _guard.resolve_fixture_dir(args.fixture_dir)
    project_data = os.path.join(args.root, "data")
    if not os.path.isdir(project_data):
        print("  SKIP：工程 data/ 不在场（%s）⇒ 无从取真值，**不等于已同步**" % project_data)
        return 2
    if not os.path.isdir(fixture):
        print("  SKIP：镜像目录不在场（%s）⇒ 换机/未初始化是预期状态，本工具不猜它该在哪"
              "（**不等于已同步**）" % fixture)
        return 2

    pl = plan(project_data, fixture)
    if not args.apply:
        print("  计划（**未写盘**）：补 %d · 覆盖 %d · 多余 %d ‖ 工程 %d 个 / 镜像 %d 个"
              % (len(pl["missing"]), len(pl["drift"]), len(pl["extra"]),
                 pl["project_files"], pl["fixture_files"]))
        for line in render_plan(pl):
            print(line)
        if pl["missing"] or pl["drift"] or pl["extra"]:
            print("  ⇒ 要落地请再加 --apply（覆盖前自动备份；多余文件需 --prune 才删）")
        else:
            print("  两侧已一致 ⇒ 无需同步")
        return 0

    backup_root = args.backup_dir or default_backup_root(args.root)
    rep = apply_sync(project_data, fixture, backup_root, prune=args.prune)
    print("  已同步：%d 个（补 + 覆盖）‖ 备份目录：%s" % (len(rep["copied"]), backup_root))
    for rel in rep["copied"]:
        print("    ✓ %s" % rel)
    if args.prune:
        print("  已删除多余文件：%d 个" % len(rep["pruned"]))
        for rel in rep["pruned"]:
            print("    − %s" % rel)
    else:
        print("  多余文件（镜像有、工程无）：%d 个 ⇒ **默认不删**，要真一致请加 --prune"
              % len(rep["plan"]["extra"]))
    if rep["refused"]:
        print("  拒绝执行的动作（备份失败 / 路径不合法 / 竞态消失）：%d 个 ⇒ 不算成功也不算红"
              % len(rep["refused"]))
        for rel, why in rep["refused"]:
            print("    ! %s —— %s" % (rel, why))

    problems = rep["after"]
    if problems:
        print("----- 结果：FAIL（同步后守卫仍判红 %d 项）-----" % len(problems))
        for p in problems[:8]:
            print("  FAIL %s" % p)
        print("  ⚠ 同步器不自夸一致：以 tools/_verify_ci_fixture_sync.py 的退出码为准")
        return 1
    if rep["refused"]:
        print("----- 结果：FAIL（有动作被拒绝 ⇒ 未完成，不得读成一致）-----")
        return 1
    print("----- 结果：PASS（同步后与守卫逐文件哈希一致）-----")
    return 0


if __name__ == "__main__":
    sys.exit(main())
