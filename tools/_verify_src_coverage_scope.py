# -*- coding: utf-8 -*-
"""src 覆盖率**分母口径**守卫（2026-10-16 建 · 2026-10-22 口径诚实化后**反转判据**）。

判据反转的来由
--------------
`pyproject [tool.coverage.run] omit` 是"把模块移出分母"的高危开关：把没测的模块
塞进去，覆盖率立刻"达标"——这是最省事的作弊手法，且**完全静默**（数字还变好看了）。

2026-10-16（方案 G1）本守卫的判据是「**豁免需审批**」：维护一份登记表
（``EXEMPT_REGISTRY``），每个被豁免的模块要写明由谁替代覆盖，登记表 ⇄ pyproject
双向一致。

2026-10-22 **实测证明那条路走不通**，判据因此**反转**为「**一律不许豁免**」：

  · 当时登记了 4 个豁免（wps_pdf / wps_com / app_window / app_helpers），
    理由都是"纯 CPU 测不到、由真机 E2E / 手跑 UAT 覆盖"；
  · 但全量实测（无任何 omit）显示这 4 个文件分别有
    **27.91% / 48.86% / 44.72% / 52.38%** 的**真实**覆盖率
    ⇒ 前提"测不到"**不成立**，它们**测得到一部分**；
  · 于是豁免的实际效果 = 把**最弱的 4 个文件移出分母**
    ⇒ 全量真实覆盖率 **75.28%**，报出去的却是 **84~85%**。

⇒ 处置：① 取消 omit（分母不再被人为缩小），总量阈值按全量实测重基线；
   ② 这 4 个文件改由 **逐文件下限**守住
   （`tools/_verify_frozen_layer_coverage.py` 的 ``FILE_FLOORS``），
   从"看不见"变成"有下限、只升不降"。

本守卫现在做两件事（缺一不成立）
--------------------------------
① **pyproject 的 ``omit`` 必须为空** —— 任何豁免都判红；
   要豁免某文件 ⇒ 先给它定**逐文件下限**（在
   `tools/_verify_frozen_layer_coverage.py` 的 ``FILE_FLOORS`` 里登记），
   再改本守卫的判据并写明理由 ⇒ **不得**直接往 omit 里加。
② **不得有"既不测量、又无下限"的夹缝** —— 口径变更前那 4 个文件必须都能在
   逐文件下限表里找到对应条目（否则它就退回到"看不见也不守"的状态）。

判别力自检（``--selftest``）：注入一个 omit 项必须判红，且真仓必须零发现。
"""
from __future__ import annotations

# 控制台编码兜底（2026-07-20 多角色审查）：中文 Windows 控制台默认 cp936，
# 打印 ✓/✗/⇒ 这类字符会 UnicodeEncodeError ⇒ 守卫"崩"与"判红"不可分。
# 只把"无法编码"降级为替换符（**不改编码本身**，中文仍可读）。
try:
    import sys as _sys_c
    for _st_c in (_sys_c.stdout, _sys_c.stderr):
        getattr(_st_c, "reconfigure", lambda **_k: None)(errors="replace")
except Exception:  # noqa: BLE001 — 启动期兜底，失败不影响脚本本身
    pass


import argparse
import os
import tomllib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PYPROJECT = os.path.join(ROOT, "pyproject.toml")

#: 口径变更（2026-10-22）前被豁免的 4 个文件 —— 现在**必须**逐文件有下限，
#: 否则就出现"既不测量、又无下限"的夹缝（比原来的豁免更糟：连数字都看不到）。
MUST_HAVE_FLOOR: tuple[str, ...] = (
    "src/monitor_tool/wps/wps_pdf.py",
    "src/monitor_tool/wps/wps_com.py",
    "src/monitor_tool/app_window.py",
    "src/monitor_tool/app_helpers.py",
)

#: 逐文件下限守卫的模块（**导入**以取得真值源，不另抄一份）
FLOOR_GUARD = "_verify_frozen_layer_coverage"


def _read_omit(path: str) -> list[str]:
    """读 pyproject 的 ``[tool.coverage.run] omit``（缺键 ⇒ 空列表）。"""
    with open(path, "rb") as fh:
        data = tomllib.load(fh)
    return list(data.get("tool", {}).get("coverage", {}).get("run", {}).get("omit", []))


def _load_floor_guard():
    """加载逐文件下限守卫模块（与它共用 ``FILE_FLOORS``，不另抄一份）。"""
    import importlib.util

    path = os.path.join(ROOT, "tools", FLOOR_GUARD + ".py")
    if not os.path.isfile(path):
        return None
    spec = importlib.util.spec_from_file_location(FLOOR_GUARD, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def check(omit: list[str], floors: dict | None, root: str) -> list[str]:
    """口径判据：omit 必须为空 + 4 个硬文件必须有逐文件下限。

    :param floors: 逐文件下限表（``{路径: (下限%, 理由)}``）；``None`` = 取不到该表
    :returns: 问题列表（空 = 通过）
    """
    problems: list[str] = []
    omi = [o.replace("\\", "/") for o in omit]
    for rel in omi:
        problems.append(
            "pyproject 的 coverage omit 里有 %s ⇒ **分母被人为缩小**（覆盖率立刻"
            "「达标」且完全静默）。要豁免某文件：① 先在 tools/%s.py 的 FILE_FLOORS "
            "里给它定**逐文件下限**；② 再改本守卫的判据并写明理由 —— 不得直接加 omit。"
            % (rel, FLOOR_GUARD))

    if floors is None:
        problems.append("取不到逐文件下限表（tools/%s.py）⇒ 无法核对「既不测量又无下限」"
                        "的夹缝" % FLOOR_GUARD)
        return problems
    known = {k.replace("\\", "/") for k in floors}
    for rel in MUST_HAVE_FLOOR:
        if rel not in known:
            problems.append(
                "%s 既不在 omit 里、也不在 tools/%s.py 的 FILE_FLOORS 里 ⇒ "
                "它处在「既不测量、又无下限」的夹缝里（比原豁免更糟：连数字都看不到）"
                % (rel, FLOOR_GUARD))
        elif not os.path.isfile(os.path.join(root, rel.replace("/", os.sep))):
            problems.append("逐文件下限表里的 %s 不存在（文件已删/改名？）" % rel)
    return problems


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="src 覆盖率分母口径守卫（禁止 omit 豁免）")
    ap.add_argument("--root", default=ROOT)
    ap.add_argument("--selftest", action="store_true", help="判别力自检（内存注入，不改磁盘）")
    args = ap.parse_args(argv)
    root = os.path.abspath(args.root)
    pyproject = os.path.join(root, "pyproject.toml")

    print("===== _verify_src_coverage_scope =====")
    omit = _read_omit(pyproject)
    floors = getattr(_load_floor_guard(), "FILE_FLOORS", None)
    print("  pyproject omit %d 项（必须为 0）· 逐文件下限表 %d 项"
          % (len(omit), len(floors or {})))

    problems = check(omit, floors, root)

    if args.selftest:
        def probe_extra() -> bool:
            """注入一个豁免 ⇒ 必须判红"""
            return bool(check(omit + ["src/monitor_tool/core/run_core.py"], floors, root))

        def probe_missing_floor() -> bool:
            """把某个硬文件的下限抽掉 ⇒ 必须判红（夹缝）"""
            if not floors:
                return True
            thin = {k: v for k, v in floors.items()
                    if k.replace("\\", "/") != MUST_HAVE_FLOOR[0]}
            return bool(check(omit, thin, root))

        probes = [
            ("omit 多一项（分母被人为缩小）", probe_extra),
            ("硬文件缺逐文件下限（夹缝）", probe_missing_floor),
        ]
        if problems:
            problems.append("判别力自检失败：真仓本应零发现，实得 %d 条" % len(problems))
        bad = 0
        for label, fn in probes:
            try:
                r = bool(fn())
            except Exception as exc:                       # noqa: BLE001
                problems.append("判别力自检失败：探针「%s」异常 %r" % (label, exc))
                continue
            if r:
                bad += 1
            else:
                problems.append("判别力自检失败：探针「%s」未判红（判据恒真）" % label)
        if not problems:
            bad += 1                                       # 反向：真仓不误报
        else:
            problems.append("判别力自检失败：反向探针（真仓不应报警）未通过")
        print("  判别力自检：%d/%d 条注入均判红（含 1 条反向不误报）" % (bad, len(probes) + 1))

    if problems:
        for p in problems:
            print("  FAIL %s" % p)
        print("----- 结果：FAIL -----")
        return 1
    print("----- 结果：PASS -----")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
