# -*- coding: utf-8 -*-
"""交付隐私扫描 / 隔离（2026-09-06 全量审查 安全 P1-1/P1-2）。

背景：本项目的交付物不只有 dist/*.exe——把**整个项目目录**打包外发也是
真实场景（回传排查、移交、归档）。此前审查发现三类会随目录整体外发的
敏感残留：
  ① data/backups/ 下大量含**真实监测数据**的 .xlsm 备份、源码 zip、exe/gpy 备份；
  ② logs/build_pyinstaller_*.log 构建日志含本机用户名路径（C:\\Users\\<名>）；
  ③ src/monitor_tool/utils/ 下脱敏改造前的旧运行日志 .txt 残留在源码树内。

用法：
  py -3 tools/_privacy_scan.py            # 报告模式：只列出命中项，不动任何文件
  py -3 tools/_privacy_scan.py --apply    # 隔离模式：把命中项**移动**到
                                          # archive/_隐私隔离_<日期>/（保留相对路径，
                                          # 可整体移回，绝不直接删除）

设计取舍：默认报告模式 + 隔离而非删除——这些文件本体是用户的业务数据，
工具只负责「外发前把它们挪出交付面」，删除由用户确认后自行执行。
退出码：0=无命中或隔离全部完成；1=参数错误；2=报告模式发现命中项（可作 CI 提示）；
        3=隔离模式存在跳过/失败项。
"""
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
import datetime

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)

# 扫描规则：(相对路径/通配, 说明)。命中即列入报告。
_RULES_FILES = [
    ("data/backups", "备份目录（含真实监测数据的 .xlsm、审计副本、源码/ exe 备份）——整目录外发即泄露"),
    ("logs/build_pyinstaller_*.log", "PyInstaller 构建日志（含本机用户名路径 PII，脱敏管线不覆盖构建期）"),
    ("src/monitor_tool/utils/*.txt", "源码树内的旧运行日志残留（脱敏改造前的历史文件）"),
]


def _glob_hits(pattern_abs):
    import glob as _glob
    return sorted(p for p in _glob.glob(pattern_abs) if os.path.isdir(p) or os.path.isfile(p))


def _excluded_name(name: str) -> bool:
    """命中排除清单的文件名（非业务数据 / 测试动态输入）。"""
    return name.startswith("模板.xlsm.宏备份_")


def _dir_has_reportable(d: str) -> bool:
    """目录内是否存在未被排除的条目（全部为排除项时不命中，防 --apply 误隔离测试输入）。"""
    try:
        for root, _dirs, files in os.walk(d):
            for f in files:
                if not _excluded_name(f):
                    return True
            # 空子目录不算命中
    except OSError:
        return True
    return False


def scan():
    """返回 [(绝对路径, 说明), ...] 命中清单（只读，无副作用）。"""
    hits = []
    for rel, why in _RULES_FILES:
        pat = os.path.join(_ROOT, rel)
        for p in _glob_hits(pat):
            # 2026-09-06 发版轮修正：data/backups 下的 模板.xlsm.宏备份_* 是**通用模板**
            # 的宏备份（不含业务数据），且为 tests/test_template_macro.py T7 的动态
            # glob 测试输入——排除之，防止 --apply 隔离后测试假红。
            if os.path.isfile(p) and _excluded_name(os.path.basename(p)):
                continue
            if os.path.isdir(p) and not _dir_has_reportable(p):
                continue
            hits.append((p, why))
    return hits


def _du(path):
    """文件/目录总字节数（失败按 0）。"""
    total = 0
    try:
        if os.path.isfile(path):
            return os.path.getsize(path)
        for root, _dirs, files in os.walk(path):
            for f in files:
                try:
                    total += os.path.getsize(os.path.join(root, f))
                except OSError:
                    pass
    except OSError:
        pass
    return total


def _fmt_size(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return "%.1f %s" % (n, unit)
        n /= 1024.0
    return "%d B" % n


def apply_quarantine(hits):
    """把命中项移动到 archive/_隐私隔离_<日期>/（保留相对路径结构，可整体还原）。"""
    stamp = datetime.date.today().strftime("%Y%m%d")
    dest_root = os.path.join(_ROOT, "archive", "_隐私隔离_%s" % stamp)
    moved = []
    for src, _why in hits:
        rel = os.path.relpath(src, _ROOT)
        dest = os.path.join(dest_root, rel)
        if os.path.exists(dest):
            print("  [跳过] 目标已存在：%s" % rel)
            continue
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        try:
            shutil.move(src, dest)
            moved.append(rel)
        except Exception as e:
            print("  [失败] %s：%s" % (rel, e))
    return dest_root, moved


def main(argv):
    apply_mode = "--apply" in argv
    if [a for a in argv if a not in ("--apply",)]:
        print("用法：py -3 tools/_privacy_scan.py [--apply]")
        return 1
    hits = scan()
    print("=" * 60)
    print("交付隐私扫描（项目目录整体外发场景）")
    print("=" * 60)
    if not hits:
        print("未发现敏感残留，交付面干净。")
        return 0
    total = 0
    for p, why in hits:
        rel = os.path.relpath(p, _ROOT)
        size = _du(p)
        total += size
        kind = "目录" if os.path.isdir(p) else "文件"
        print("  [%s] %s（%s）\n        %s" % (kind, rel, _fmt_size(size), why))
    print("-" * 60)
    print("命中 %d 项，合计 %s。" % (len(hits), _fmt_size(total)))
    if not apply_mode:
        print("当前为报告模式（未改动任何文件）。确认后执行隔离：")
        print("  py -3 tools/_privacy_scan.py --apply")
        print("隔离会把命中项移动到 archive/_隐私隔离_<日期>/（不删除，可移回）。")
        return 2
    dest_root, moved = apply_quarantine(hits)
    print("已隔离 %d/%d 项 -> %s" % (len(moved), len(hits),
                                     os.path.relpath(dest_root, _ROOT)))
    if len(moved) < len(hits):
        print("（存在跳过/失败项，请核对上方输出；确认无误后可手动删除隔离目录）")
        return 3  # 部分失败：让自动化链路可感知（双向验证修复）
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
