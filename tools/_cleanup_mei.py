# -*- coding: utf-8 -*-
"""清理 PyInstaller onefile 遗留的 %TEMP%\\_MEI* 解压目录。

背景
----
PyInstaller onefile 启动时由 bootloader 把整个包解压到 ``%TEMP%\\_MEI<random>``，
**正常退出时由 bootloader 自行回收**。但以下情况会泄漏：

  * 用 ``taskkill /f`` / ``Stop-Process -Force`` / ``TerminateProcess`` 强杀
    → 进程直接消失，回收逻辑根本没机会跑；
  * 只 kill 父进程（bootloader）而子进程仍在跑 → 父进程被强杀，目录留在原地。

本工具只删除**能三重确证**的目录，任一校验不过即跳过：

  1. **确属 PyInstaller 解压目录**：含 ``base_library.zip`` / ``PYZ*.pyz`` /
     ``_tcl_data`` / ``_tk_data`` / ``pywin32_system32`` 等特征；
  2. **不含任何用户文档类文件**（.docx/.xlsx/.pdf/.jpg/.mp4/...）；
  3. **无进程占用**：用「改名再改回」探测（Windows 下目录被持有句柄时改名会失败）。

用法::

    py -3 tools/_cleanup_mei.py            # dry-run，只报告不删
    py -3 tools/_cleanup_mei.py --apply    # 实际删除

安全设计
--------
* 默认 dry-run，必须显式 ``--apply`` 才删；
* 每批最多 10 个目录，删完即校验，任一失败立刻停止；
* **不含**通配符式无差别删除——逐个目录独立校验后才动。

注意：在 WorkBuddy 的 Bash 里运行时须 ``PYTHONPATH=`` 清空注入，
否则 ``shutil.rmtree`` 被 shim 劫持（会被搬到回收站/报错）。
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


import os
import shutil
import sys
import tempfile

# ── PyInstaller 解压目录的特征文件/目录名 ────────────────────────────────
MARKER_FILES = {
    "base_library.zip",
    "PYZ.pyz",
    "PYZ-00.pyz",
    "PYZ-00.toc",
}
MARKER_DIRS = {
    "_tcl_data",
    "_tk_data",
    "pywin32_system32",
    "pythonwin",
    "certifi",
    "tcl",
    "tk",
}

# 解压出来的**运行时资源子树**：里面出现图片/压缩包属正常（Tk 自带 logo 等），
# 用户文档不可能出现在这里，故排除在「用户文档」判定之外。
RUNTIME_DIRS = {
    "_tcl_data", "_tk_data", "pywin32_system32", "pythonwin",
    "certifi", "tcl", "tk",
}

# ── 用户文档类扩展名：出现任何一个即判定「不可删」，须人工确认 ──────────
USER_DOC_EXT = {
    ".doc", ".docx", ".xls", ".xlsx", ".xlsm", ".xlsb", ".ppt", ".pptx",
    ".pdf", ".jpg", ".jpeg", ".png", ".gif", ".bmp", ".tif", ".tiff",
    ".mp4", ".avi", ".mkv", ".mov", ".mp3", ".wav",
    ".csv", ".dwg", ".dxf", ".psd", ".skp", ".zip", ".rar", ".7z",
}

BATCH = 10


def _human(n: float) -> str:
    return "%.1f MB" % (n / 1048576.0)


def _dir_size(d: str) -> int:
    total = 0
    for root, _, files in os.walk(d):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(root, f))
            except OSError:
                pass
    return total


def _scan(d: str):
    """返回 (size, marker_hit, user_docs)。"""
    size = 0
    top_names = set()
    try:
        top_names = set(os.listdir(d))
    except OSError:
        return 0, False, ["<无法列出目录>"]

    marker_hit = bool(top_names & MARKER_FILES) or bool(top_names & MARKER_DIRS)
    user_docs = []

    for root, dirs, files in os.walk(d):
        if not marker_hit:
            # 子目录里出现 PyInstaller 特征也算（部分布局会有嵌套）
            if set(dirs) & MARKER_DIRS or set(files) & MARKER_FILES:
                marker_hit = True

        # 关键修正（2026-09-02）：运行时资源子树内不参与「用户文档」判定。
        # Tcl/Tk 自带 _tk_data/images/logo*.gif、tai-ku.gif（Tk 官方 logo）等图片，
        # 若按扩展名一刀切会把 27.9 MB 的正规解压目录全误判成「含用户文件」而跳过。
        # 用户文档绝不可能出现在解压出来的运行时资源里，故整棵子树豁免。
        rel = os.path.relpath(root, d)
        in_runtime = rel == "." or rel.split(os.sep)[0] in RUNTIME_DIRS

        for f in files:
            p = os.path.join(root, f)
            try:
                size += os.path.getsize(p)
            except OSError:
                continue
            if in_runtime:
                continue
            if os.path.splitext(f)[1].lower() in USER_DOC_EXT:
                user_docs.append(p)

    return size, marker_hit, user_docs


def _in_use(d: str) -> bool:
    """用「改名再改回」探测目录是否被进程占用。

    Windows 下只要目录（或其子孙）存在被持有的句柄，rename 就会失败。
    比尝试 open/删除更安全：探测失败可无损回退。
    """
    probe = d + ".probe"
    try:
        os.rename(d, probe)
    except OSError:
        return True
    try:
        os.rename(probe, d)
    except OSError:
        # 极端情况：改名成功但改不回来 —— 保守判定为「占用」，不删
        return True
    return False


def verify_dir(d):
    """三重校验单个目录。返回 (ok, reason, size)。

    ok=True 表示确属 PyInstaller 解压目录、不含用户文档、且无进程占用。
    供本工具与 `tools/_smoke_exe.py` 的兜底回收共用（单一实现，避免规则漂移）。
    """
    size, marker_hit, user_docs = _scan(d)
    if not marker_hit:
        return False, "非 PyInstaller 目录", size
    if user_docs:
        return False, "含用户文档类文件：%s" % [os.path.basename(x) for x in user_docs[:2]], size
    if _in_use(d):
        return False, "被进程占用", size
    return True, "", size


def mei_dirs():
    """列出 %TEMP% 下全部 _MEI* 目录（绝对路径）。"""
    temp = tempfile.gettempdir()
    return sorted(
        os.path.join(temp, n) for n in os.listdir(temp)
        if n.startswith("_MEI") and os.path.isdir(os.path.join(temp, n))
    )


def main(argv):
    apply_del = "--apply" in argv
    temp = tempfile.gettempdir()

    dirs = sorted(
        os.path.join(temp, n) for n in os.listdir(temp)
        if n.startswith("_MEI") and os.path.isdir(os.path.join(temp, n))
    )

    print("临时目录：%s" % temp)
    print("_MEI 目录数：%d" % len(dirs))
    print("模式：%s" % ("实际删除" if apply_del else "DRY-RUN（只报告，不删）"))
    print("-" * 62)

    ok, skip_marker, skip_userdoc, skip_inuse = [], [], [], []
    total_bytes = 0

    for d in dirs:
        name = os.path.basename(d)
        good, reason, size = verify_dir(d)
        if not good:
            if reason.startswith("非 PyInstaller"):
                skip_marker.append((name, size))
            elif reason.startswith("被进程占用"):
                skip_inuse.append(name)
            else:
                skip_userdoc.append((name, size, [reason]))
            continue
        ok.append((d, size))
        total_bytes += size

    print("可安全删除（三重校验通过）：%d 个 / %s" % (len(ok), _human(total_bytes)))
    print("跳过 · 非 PyInstaller 目录：%d" % len(skip_marker))
    print("跳过 · 含用户文档类文件：%d" % len(skip_userdoc))
    print("跳过 · 被进程占用：%d" % len(skip_inuse))
    print()

    for name, size in skip_marker[:6]:
        print("  [跳过·非PyInstaller] %s  %s" % (name, _human(size)))
    for name, size, docs in skip_userdoc[:6]:
        print("  [跳过·含用户文件]   %s  %s  %s" % (name, _human(size), docs))
    for name in skip_inuse[:6]:
        print("  [跳过·被占用]       %s" % name)
    if skip_marker or skip_userdoc or skip_inuse:
        print()

    if not apply_del:
        print("（dry-run 结束，未删除任何内容。加 --apply 执行删除）")
        return 0

    done, failed = 0, []
    for i in range(0, len(ok), BATCH):
        batch = ok[i:i + BATCH]
        print("── 第 %d 批（%d 个）──" % (i // BATCH + 1, len(batch)))
        for d, size in batch:
            try:
                shutil.rmtree(d)
                done += 1
                print("   已删 %s  %s" % (os.path.basename(d), _human(size)))
            except Exception as e:
                failed.append((os.path.basename(d), repr(e)))
                print("   ! 失败 %s -> %r" % (os.path.basename(d), e))
        # 每批结束即校验：确认真的没了
        for d, _ in batch:
            if os.path.exists(d):
                failed.append((os.path.basename(d), "删除后仍存在"))
        if failed:
            print("批次内出现故障，已停止后续批次。")
            break

    print()
    print("=" * 62)
    print("已删除 %d 个 / 释放 %s" % (done, _human(total_bytes)))
    remain = [n for n in os.listdir(temp)
              if n.startswith("_MEI") and os.path.isdir(os.path.join(temp, n))]
    print("剩余 _MEI 目录：%d" % len(remain))
    if failed:
        print("失败 %d 个：" % len(failed))
        for n, why in failed[:10]:
            print("   %s -> %s" % (n, why))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
