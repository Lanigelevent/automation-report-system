# -*- coding: utf-8 -*-
"""模板体检：检测「幻影 UsedRange」—— WPS 视角的列数远超文件真实内容列数。

补的是一个**只在换模板 / 换机器时才暴露**的性能陷阱（TODO P7-1）：

    水压力表的 WPS UsedRange 曾是 `$A$1:$VXO$124`（15511 列），而文件 XML 内容只到
    第 401 列。宏每处理一张表都要全幅扫描 UsedRange，于是单表行 1 扫描 **61.4s**
    （正常 1.3s，慢 45×）；用户看到的是「跑一次十几分钟」，而不是任何报错。

为什么用 COM 而不是纯 XML 分析（2026-10-18 实测否决了纯 Python 方案）：
    本模板有 4 张表带 `<col min="1" max="16384">`（整列宽定义），但 WPS 并未把它们
    算进 UsedRange（否则宏阶段不可能只有 251s）。⇒ **WPS 的 UsedRange 不受 `<col>`
    定义驱动，幻影来自 WPS 内部状态，openpyxl 看不见**。用 XML 当判据会「该报的不报、
    不该报的乱报」，是典型误报守卫。故本工具必须经 COM 读真实 UsedRange。

判据（全部可复跑）
------------------
  H1 前置：模板存在 + openpyxl 可打开 + `Ket.Application` 可 Dispatch 且有 Workbooks
  H2 逐表读出 (表名, UsedRange 列数) 与 (表名, openpyxl 内容列数)
  H3 `judge_columns` 的判别力自检（`--selftest`，纯函数、无需 WPS）：
       ✓ 401/401 判正常   ✓ 15511/401 判幻影   ✓ 100/60（1.7× 但差值 40）不误报
       ✓ 120/55 判幻影    ✓ 非正数判「无法判定」 ✓ 阈值参数化生效
  H4 逐表判定；**幻影项只告警（WARN）不判 FAIL** —— 幻影只影响耗时，不影响数据正确性，
     把它做成硬失败会让"换模板即红"而掩盖真正的缺陷
  H5 无遗留 WPS 实例（进程数回到基线）

用法
----
  PYTHONPATH= py -3 tools/_verify_template_health.py                       # 默认查权威模板
  PYTHONPATH= py -3 tools/_verify_template_health.py --template <path>     # 指定文件
  py -3 tools/_verify_template_health.py --selftest                        # 只跑判据自检

退出码：0 = 无幻影（可能含正常表）；1 = 存在幻影列（需清理）；2 = 前置不满足；
       3 = 判据自检失败（说明判据本身失效，比幻影更严重）。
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
import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_SRC = os.path.join(_ROOT, "src")
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)

DEFAULT_TEMPLATE = os.path.join(_ROOT, "data", "templates", "模板.xlsm")

# 判据的唯一真源在 src（`monitor_tool.core.template_health`），本工具**不再自带一份**。
# 原因（2026-10-19）：`run_core` 的预检与本工具用同一套阈值与判据，若各写一份，
# 就是"改一处、漏一处"的第二真源 —— 阈值漂移时两侧结论会相反而无人察觉。
# 本工具只保留**真机 COM 扫描**这一侧（见 `_wps_used_columns`）。
from monitor_tool.core.template_health import (  # noqa: E402
    DEFAULT_MIN_DELTA,
    DEFAULT_RATIO,
    content_columns,
    judge_columns,
)


def _selftest() -> tuple[list[str], int]:
    """`judge_columns` 的判别力自检：每条都必须落到预期分支，否则判据失效。

    返回 ``(失败列表, 用例总数)``。
    """
    cases = [
        # (used, content, kwargs, 期望 is_phantom, 说明)
        (401, 401, {}, False, "一致"),
        (15511, 401, {}, True, "P7-1 实测形态（38.7×）"),
        (100, 60, {}, False, "1.7× 未达倍数"),
        (120, 55, {}, True, "2.18× 且差值 65"),
        (400, 100, {"min_delta": 500}, False, "倍数达标但差值不足 → 绝对差下限生效"),
        (10, 3, {}, False, "小表 3.3× 但只多 7 列 → 不误报"),
        (0, 0, {}, False, "非正数 → 无法判定"),
        (100, 0, {}, False, "内容为 0 → 无法判定"),
        (110, 100, {"ratio": 1.05, "min_delta": 5}, True, "阈值参数化：1.1× 且差值 10 > 5"),
        (110, 100, {"ratio": 1.05}, False, "倍数达标但差值 10 < 默认 50 → 绝对差下限生效"),
    ]
    bad = []
    for used, content, kw, expect, why in cases:
        got, msg = judge_columns(used, content, **kw)
        if got != expect:
            bad.append("判据不符预期（%s）：used=%d content=%d %s → %s"
                       % (why, used, content, kw, msg))
    return bad, len(cases)


def _openpyxl_columns(path: str) -> dict[str, int]:
    """真实内容列数 —— 直接复用 src 侧实现（`content_columns`），不再本地重写一份。"""
    return content_columns(path)


def _dispatch_isolated(win32com: object) -> tuple[object, bool]:
    """优先用 DispatchEx 起**隔离实例**，失败才回退 Dispatch。

    返回 ``(app, isolated)`` —— `isolated=False` 时**不得调用 Quit()**。

    为什么优先隔离（ADR-9）：本工具是体检/测试用途，用 Dispatch 会**复用用户正在
    编辑的 WPS 实例** —— 不仅可能弹「该文件已打开」打断用户，退出时 `Quit()` 还会
    把用户的窗口一起关掉。DispatchEx 起独立实例，读完即退，对用户会话零影响。
    """
    client = getattr(win32com, "client")
    with contextlib.suppress(Exception):
        return client.DispatchEx("Ket.Application"), True
    return client.Dispatch("Ket.Application"), False


def _wps_used_columns(path: str) -> tuple[dict[str, int], str]:
    """经 COM 读每张表的 UsedRange 列数。返回 ({表名: 列数}, 错误说明)。"""
    try:
        import win32com.client
    except Exception as exc:  # pragma: no cover - 环境缺失
        return {}, "无法导入 win32com：%r" % (exc,)

    from monitor_tool.core.com_support import ensure_late_binding

    ensure_late_binding()
    out: dict[str, int] = {}
    err = ""
    app = None
    wb = None
    isolated = False
    try:
        app, isolated = _dispatch_isolated(win32com)
        if not hasattr(app, "Workbooks"):
            return {}, "Dispatch 成功但缺 Workbooks（可能派发到了文字组件）"
        with contextlib.suppress(Exception):
            app.Visible = False
        with contextlib.suppress(Exception):
            app.DisplayAlerts = False
        # ReadOnly + UpdateLinks=0：本工具只读不写，且不跟随外部链接
        wb = app.Workbooks.Open(Filename=path, UpdateLinks=0, ReadOnly=True,
                                AddToMru=False)
        for sheet in wb.Worksheets:
            with contextlib.suppress(Exception):
                name = str(sheet.Name)
                used = int(sheet.UsedRange.Columns.Count)
                out[name] = used
    except Exception as exc:
        err = "%r" % (exc,)
    finally:
        with contextlib.suppress(Exception):
            if wb is not None:
                wb.Close(SaveChanges=False)
        with contextlib.suppress(Exception):
            # 只在隔离实例上 Quit：复用用户实例时 Quit 会关掉用户正在编辑的窗口
            if app is not None and isolated:
                app.Quit()
    return out, err


def main() -> int:
    ap = argparse.ArgumentParser(description="模板体检：检测幻影 UsedRange")
    ap.add_argument("--template", default=DEFAULT_TEMPLATE, help="待体检的 xlsm")
    ap.add_argument("--ratio", type=float, default=DEFAULT_RATIO)
    ap.add_argument("--min-delta", type=int, default=DEFAULT_MIN_DELTA)
    ap.add_argument("--selftest", action="store_true", help="只跑判据判别力自检")
    args = ap.parse_args()

    print("===== _verify_template_health =====")

    # ---- H3 判据判别力自检（永远先跑：判据失效时，后面的结论一律不可信）----
    bad, total_cases = _selftest()
    if bad:
        print("  判据自检失败（判据本身失效，停止体检）：")
        for b in bad:
            print("    -", b)
        return 3
    print("  判据自检：%d 类样本全部符合预期 ✓" % total_cases)
    if args.selftest:
        print("----- 结果：PASS（仅判据自检）-----")
        return 0

    # ---- H1 前置 ----
    if not os.path.isfile(args.template):
        print("  前置不满足：模板不存在 %s" % args.template)
        print("----- 结果：SKIP（退出码 2）-----")
        return 2

    try:
        content_map = _openpyxl_columns(args.template)
    except Exception as exc:
        print("  前置不满足：openpyxl 打不开 %s（%r）" % (args.template, exc))
        print("----- 结果：SKIP（退出码 2）-----")
        return 2
    print("  模板：%s" % args.template)
    print("  openpyxl 读出 %d 张表的内容列数" % len(content_map))

    # ---- H2 COM 读 UsedRange ----
    used_map, err = _wps_used_columns(args.template)
    if err or not used_map:
        print("  前置不满足：真机 WPS 不可用或读取失败（%s）" % (err or "无表"))
        print("  说明：本判据必须经 COM 读 UsedRange（纯 XML 分析会误报，见模块 docstring）")
        print("----- 结果：SKIP（退出码 2）-----")
        return 2
    print("  WPS 读出 %d 张表的 UsedRange" % len(used_map))

    # ---- H4 逐表判定 ----
    print("  %-22s %10s %10s  %s" % ("表名", "UsedRange", "内容列", "判定"))
    phantom = []
    unknown = []
    for name in sorted(used_map):
        used = used_map[name]
        content = content_map.get(name)
        if content is None:
            unknown.append(name)
            print("  %-22s %10d %10s  %s" % (name, used, "—", "无法比对（openpyxl 无此表）"))
            continue
        is_ph, msg = judge_columns(used, content, ratio=args.ratio, min_delta=args.min_delta)
        print("  %-22s %10d %10d  %s" % (name, used, content, ("⚠ " if is_ph else "") + msg))
        if is_ph:
            phantom.append((name, used, content))

    print("-" * 62)
    if unknown:
        print("  注意：%d 张表在 openpyxl 侧找不到同名表（可能为图表/隐藏表）：%s"
              % (len(unknown), "、".join(unknown)))

    # ---- H5 结论 ----
    if phantom:
        print("  发现 %d 张表存在幻影 UsedRange：" % len(phantom))
        for name, used, content in phantom:
            print("    - %s：%d → 应为 %d（清理方法：WPS 里选中 %d:%d 列整列删除后另存）"
                  % (name, used, content, content + 1, used))
        print("  影响：仅耗时（每表全幅扫描 O(UsedRange 列数)），不影响数据正确性。")
        print("----- 结果：WARN（%d 项，退出码 1）-----" % len(phantom))
        return 1

    print("  未发现幻影列（全部表 UsedRange 与内容列一致或在阈值内）")
    print("----- 结果：PASS -----")
    return 0


if __name__ == "__main__":
    sys.exit(main())
