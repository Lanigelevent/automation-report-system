# -*- coding: utf-8 -*-
"""真机段 / ADR-7 冻结层的**逐文件覆盖率下限**守卫（2026-10-22）。

为什么需要它（口径诚实化轮）
--------------------------
`pyproject [tool.coverage.run] omit` 曾经把 4 个文件**移出分母**：

  · ``src/monitor_tool/wps/wps_pdf.py``      （真机 PDF 导出段）
  · ``src/monitor_tool/wps/wps_com.py``      （真机 COM 会话段）
  · ``src/monitor_tool/app_window.py``       （ADR-7 Tk 兜底主窗）
  · ``src/monitor_tool/app_helpers.py``      （ADR-7 Tk 兜底辅助）

⇒ 实测（2026-10-22，本机 `pytest tests` 全量，无豁免）：
**全量覆盖率只有 75.28%**，而报出去的是 **84~85%** —— 差值全部来自
"把最弱的 4 个文件移出分母"。而这 4 个文件**并非测不到**：
它们的真实覆盖率分别是 27.91% / 48.86% / 44.72% / 52.38%
⇒ 豁免的前提（"纯 CPU 测不到"）**本来就不成立**，豁免只是"降低分母"。

⇒ 处置（分两条，缺一不成立）：
  ① **分母不再被人为缩小** —— 4 个文件全部照常测量；
     总阈值按**全量实测**重基线（75.28% ⇒ 阈值 74，留 1.3pt 余量），
     并由 `tools/_verify_cov_thresholds_locked.py` 的登记下限锁住（看得见的 diff）。
  ② **这 4 个文件改由本守卫逐文件守住** —— 它们从"看不见"变成"有下限"：
     实测覆盖率低于登记下限即判红，且**下限只能升不能降**
     （下调 = 改本文件里的常量 = 看得见的代码 diff，与既有阈值锁同款机制）。

本守卫做什么
------------
读 CI 产出的覆盖率 JSON（``coverage-main.json``），对**登记在册的每个文件**断言：

  · 该文件**出现在产物里** ⇒ 它真的被测量了（不是被 omit 掉的）；
  · 该文件的**行口径**实测覆盖率 **≥ 登记下限**（§189：由 JSON 的
    ``num_statements`` / ``missing_lines`` 自算，**不读** ``percent_covered`` —— 后者
    会随 CI 的 ``--cov-branch`` 切换含义，把口径变化读成水位退步）。

⚠ 产物缺失 ⇒ **退出码 2（显式 SKIP）**，不是"通过"—— 覆盖率产物是 CI 产物，
本地默认没有；本地要判它请先按 §复现 里的命令产出一份。

判别力自检（``--selftest``，纯 CPU）
------------------------------------
合成覆盖率 JSON，逐条验证「文件不在产物里（被 omit 了）」「实测低于下限」
「下限被抬高」「**分支口径漂移而行口径未变**」四类注入的期望，外加
「**行口径退步而合成口径好看**」这格反向对照 —— 后两格是 §189（A-12③）补的：
它们证明本判据看的是**行口径**，不会随 CI 加没加 ``--cov-branch`` 一起漂。

用法::

    web/backend/.venv/Scripts/python.exe tools/_verify_frozen_layer_coverage.py
    web/backend/.venv/Scripts/python.exe tools/_verify_frozen_layer_coverage.py \\
        --coverage-json <coverage.json>
    web/backend/.venv/Scripts/python.exe tools/_verify_frozen_layer_coverage.py --selftest
"""
from __future__ import annotations

# 控制台编码兜底（2026-10-22）：中文 Windows 控制台默认 cp936，打印 "✓/✗/⇒" 这类字符
# 会 UnicodeEncodeError ⇒ 守卫"崩"与"判红"不可分。
try:
    import sys as _sys_c
    for _st_c in (_sys_c.stdout, _sys_c.stderr):
        getattr(_st_c, "reconfigure", lambda **_k: None)(errors="replace")
except Exception:  # noqa: BLE001 — 启动期兜底，失败不影响脚本本身
    pass

import argparse
import json
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# 公共脚手架（tools/_lib.py）；自举 sys.path 以兼容「当模块被加载」的入口。
import sys as _sys  # noqa: E402 — 只为自举 path，避免与文件内已有名字冲突

_sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _lib  # noqa: E402 — 产物新鲜度判据的单源实现

#: CI 产出的覆盖率 JSON（相对仓库根）。
DEFAULT_COVERAGE_JSON = os.path.join(ROOT, "coverage-main.json")

#: 逐文件覆盖率下限：路径（仓库相对，正斜杠） → (下限%, 由谁覆盖/为什么是这个下限)
#:
#: ⚠ **下限只能升不能降**：下调 = 改这里 = 看得见的代码 diff（与
#:   `tools/_verify_cov_thresholds_locked.py` 的登记下限同款机制）。
#: ⚠ 数值来自 2026-10-22 本机全量实测（`pytest tests`，无豁免口径），
#:   各留约 1pt 余量；口径变更（新增/删除文件、omit 变动）会让实测漂移，
#:   届时应**重测后调整**，并在提交信息里写明来历。
#:
#: 【§217 · W3-5③ · 2026-11-05 现量重标】按上面那句"届时应重测后调整"兑现一次。
#:   本轮实测（与 CI **完全同一条命令**：`pytest tests … --cov=src/monitor_tool --cov-branch
#:   --cov-report=json:coverage-main.json` ‖ 2133 passed / 1 skipped ‖ 233.52s ‖ 主套件 rc=0）：
#:     app_helpers 62.71% ‖ app_window 44.72% ‖ core/errors 93.75% ‖ ui/backup_dialog 56.41%
#:     ‖ wps_com 98.26% ‖ **core/backup 100.00%** ‖ **wps_pdf 46.40%**
#:   ⇒ 动两条：**wps_pdf 27 → 45** ‖ **core/backup 98 → 99**，其余五条**不动**（理由与
#:   不追到实测值的口径写在各条目里）。"只升不降"本轮只做了正向的一次动作，没有下调。
#:   ⚠ 诚实边界：登记面仍只覆盖"真机段 + ADR-7 冻结层"这一族，**不是** src 全量逐文件下限；
#:   本轮现量另有两条同族文件在门外（`core/com_support.py` 59.76% ‖ `wps/com_guard.py` 64.44%，
#:   各 82 / 239 语句）⇒ 已在台账记为"纳入登记"的下一步，**没有**顺手在本轮把扩面与标定混在一起
#:   （混起来一旦出现 CI 红就分不清是标定顶的还是扩面顶的）。
FILE_FLOORS: dict[str, tuple[int, str]] = {
    "src/monitor_tool/wps/wps_pdf.py": (
        45,
        "真机 PDF 导出段（原生对话框 + UIA 点击回退）：CPU 只能覆盖到分支骨架；"
        "真机 E2E 覆盖真实导出路径"
        "【§217 · 2026-11-05 现量重标 27 → 45】本轮实测 **46.40%**（584 语句 / 313 未覆盖）。"
        "涨幅**不是分母变小**：语句数与 2026-10-22 标定那一刻逐字相同（584 ⇒ 见 "
        "`docs/ADR-7_Tk兜底边界.md` 的水位表），而该文件自 2026-10-22 起**零提交**"
        "（`git log --since=2026-10-22 -- src/monitor_tool/wps/wps_pdf.py` 为空）"
        "⇒ 未覆盖 421 行 → 313 行全部来自**测试侧**：10-23 落 `test_pdf_export_failure.py`"
        "（导出失败不谎报成功）‖ 10-24 落 `test_pdf_mainline_behavior.py`（F8 主链路行为收口）。"
        "地板取 **45** 而不是 46：留 1.40pt 余量 —— 同 §209 总量棘轮那条口径"
        "「地板定在实测下方，不把余量吃干净」（78.21% 实测 ⇒ 地板 76，也不是 78）"),
    "src/monitor_tool/wps/wps_com.py": (
        98,
        "真机 COM 会话建立/回收段：CPU 侧只能用假对象覆盖；真机 E2E 覆盖真实会话。"
        "【2026-10-22 下限 48 → 98】补测了日期解析（序列号/datetime/7 种字符串形态）、"
        "查询日期读取（PDF 封面期号的来源）与重试耗尽/兜底分支 ⇒ 实测 48.86% → **98.86%**"),
    "src/monitor_tool/app_window.py": (
        44,
        "ADR-7 Tk 兜底主窗（只保可开）：交互走手跑 UAT，"
        "但纯逻辑（参数装配/口径拼接）必须被 CPU 测到"),
    "src/monitor_tool/app_helpers.py": (
        62,
        "ADR-7 Tk 兜底辅助：随 app_window 一并守住。"
        "【2026-10-22】用户可见的错误文案**下沉到 core/errors.py** ⇒ 本文件少了那 20 余行；"
        "补测后实测 52.38% → 65.10%（下沉前）→ **62.78%**（下沉后，"
        "其中那 20 余行已计入 core/errors.py）"),
    "src/monitor_tool/core/errors.py": (
        93,
        "【2026-10-22 新增】用户可见的错误文案**单一权威源**（从 ADR-7 冻结层下沉而来："
        "不依赖 tkinter ⇒ 可被纯 CPU 覆盖）。实测 **93.75%**"),
    "src/monitor_tool/core/backup.py": (
        99,
        "【2026-10-22 新增】备份的**数据安全路径**（恢复 / 撤销 / 摘要 / 占用闸门）。"
        "此前实测只有 **61.24%**，且缺口恰好落在**最要命的语义**上（"
        "restore_from_backup / undo_last_append / 描述与摘要 / 「被占用时拒绝恢复」"
        "这道防数据丢失闸门 —— **全零覆盖**）⇒ 本轮补测 42 例后实测 **98.60%**（141/143）。"
        "⚠ 该文件同时是**用户可见文案**的单一事实源（类型名 / 来源文件名 / 恢复后提示），"
        "故必须被 CPU 用例钉住，不能只靠真机手跑"
        "【§217 · 2026-11-05 现量重标 98 → 99】本轮实测 **100.00%**（173 语句 / 0 未覆盖）："
        "标定那一刻是 141/143，之后文件**长了 30 行而一行没落下** ⇒ 这类"
        "「新增代码自带用例」的水位正是棘轮该记住的。地板取 **99** 而不是 100："
        "100 等于把「新写一行还没测」直接变成阻断，而这条守的正是**数据安全路径**"
        "（恢复 / 撤销 / 占用闸门）⇒ 留 1pt 让人**先补用例再落地**，而不是先被门禁顶住"),
    "src/monitor_tool/ui/backup_dialog.py": (
        56,
        "【2026-10-22 新增】桌面「历史备份」时间轴的行摘要与对话框。"
        "此前**只认一个生产从不产出的标记**（``.预操作_``）⇒ 真实的预运行快照"
        "在时间轴上显示「**时间未知**」⇒ 用户无法按时间挑备份（而配套守卫当时是绿的，"
        "因为它的夹具也用了那个假标记 ⇒ **假绿**）。本轮夹具改用生产命名并补判别力后实测 **56.58%**"),
}

#: 外壳层逐文件下限（§554 · QA-03）：单独由 coverage-shell.json 守护
#: （3 个外壳套件 `test_shell_geometry` / `test_desktop_shell_token` /
#: `test_shell_closing_guard` 采集）。此前外壳覆盖率 63.19% 没有任何下限。
#: 下限取 62（实测 63.19% 留约 1.2pt 余量）；只升不降。
SHELL_FILE_FLOORS: dict[str, tuple[int, str]] = {
    "web/desktop_shell.py": (
        62,
        "桌面外壳（exe 真正入口）：单实例/令牌/几何/降级路径由 3 个外壳套件覆盖；"
        "真机交互走 UAT。2026-12-29 实测 63.19%（321/508 行）⇒ 地板取 62，防退步"),
}


def _norm(path: str) -> str:
    """路径归一化：反斜杠 → 正斜杠（Windows 上的 JSON 键是 ``src\\monitor_tool\\...``）。"""
    return str(path or "").replace("\\", "/")


def load_coverage(path: str) -> dict:
    """读覆盖率 JSON（pytest-cov 的 ``--cov-report=json`` 产物）。

    :raises ValueError: 产物结构不符（缺 ``files`` / ``totals``）⇒ 判红，不当"没数据"
    """
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict) or "files" not in data or "totals" not in data:
        raise ValueError("覆盖率产物结构不符（缺 files / totals）：%s" % path)
    return data


def file_percent(data: dict, rel_path: str) -> float | None:
    """取某个仓库相对路径的**行口径**实测覆盖率（%）；产物里没有 ⇒ ``None``。

    键可能是相对路径（``src/monitor_tool/...``）也可能是绝对路径
    （CI 上未开 ``relative_files`` 时）⇒ 两种都认（按后缀匹配）。

    ⚠ **为什么不用 ``summary.percent_covered``（§189 · A-12③）**：CI 的两条覆盖率步
    从 §189 起带 ``--cov-branch`` ⇒ 同一个 JSON 里 ``percent_covered`` 的含义**变成
    「行 + 分支」合成口径**（coverage.py 的分子分母同时并入分支弧）。而本文件的
    ``FILE_FLOORS`` 是 2026-10-22 按**行口径**标定的 ⇒ 直接读 ``percent_covered``
    会把口径切换本身读成"真实水位退步"：**实测** app_window 44.72% ⇒ 39.52%、
    wps_com 98.26% ⇒ 97.55% —— 一个字节的产品代码和测试都没改，两个下限却会红。
    ⇒ 判据必须**钉死自己的口径**：由 ``num_statements`` 与 ``missing_lines``
    自己算行覆盖率（这两个字段在分支模式下不变）。
    ⚠ 反过来也别把"分支口径没守住"读成通过：分支口径由**总量阈值**
    （src 那一路的 `--cov-fail-under`，自 §189 起读的是分支口径；**数值不在这里复述**——
    §218 之前这句抄的是 74，而 §209 早已升 76，抄写没人对账 ⇒ 现值只看
    `.gitea/workflows/ci.yml`，由 `_verify_cov_thresholds_locked.py` 的 F6/F7 守）
    与增量覆盖率守住，不归本文件。
    """
    want = _norm(rel_path)
    files = data.get("files") or {}
    for key, info in files.items():
        norm = _norm(key)
        if norm != want and not norm.endswith("/" + want):
            continue
        summary = (info or {}).get("summary") or {}
        try:
            stmts = int(summary["num_statements"])
            missing = int(summary["missing_lines"])
        except (KeyError, TypeError, ValueError):
            # 行口径字段缺失 = 产物结构不符 ⇒ 判红（不当"没数据"，也不退回
            # percent_covered —— 那正是本函数要避开的那个会被口径牵着走的数）
            return None
        if stmts <= 0:
            return None
        return 100.0 * (stmts - missing) / stmts
    return None


def check(data: dict, floors: dict[str, tuple[int, str]]) -> list[str]:
    """对登记在册的每个文件断言「出现在产物里」且「实测 ≥ 下限」。

    :returns: 问题列表（空 = 通过）
    """
    problems: list[str] = []
    for rel, (floor, why) in sorted(floors.items()):
        pct = file_percent(data, rel)
        if pct is None:
            problems.append(
                "%s 不在覆盖率产物里 ⇒ 它**没有被测量**（被 omit 掉了？）"
                "——分母不得被人为缩小；该文件应由逐文件下限守住（%d%%）：%s"
                % (rel, floor, why))
            continue
        if pct + 1e-9 < floor:
            problems.append(
                "%s 实测覆盖率 %.2f%% < 登记下限 %d%%（降了 %.2f 个百分点）"
                "⇒ 真实水位退步；下限只能升不能降。理由：%s"
                % (rel, pct, floor, floor - pct, why))
    return problems


def _selftest() -> int:
    """判别力自检：合成产物，验证三种注入都会判红、正常样本判绿（纯 CPU，不需真跑）。"""
    problems: list[str] = []

    def _make(per_file: dict[str, float], total: float = 90.0) -> dict:
        files = {}
        for rel, pct in per_file.items():
            stmts = 100
            cov = int(round(stmts * pct / 100.0))
            files[_norm(rel)] = {
                "summary": {"percent_covered": pct, "num_statements": stmts,
                            "covered_lines": cov, "missing_lines": stmts - cov},
                "executed_lines": cov,
            }
        return {"files": files,
                "totals": {"percent_covered": total, "num_statements": 100 * len(files)}}

    def _expect(label: str, got: list[str], want_red: bool) -> None:
        if want_red and not got:
            problems.append("%s：坏数据未被判红（判据恒绿）" % label)
        if not want_red and got:
            problems.append("%s：好数据被判红（%s）" % (label, got))

    good = _make({rel: floor + 0.5 for rel, (floor, _w) in FILE_FLOORS.items()})
    _expect("好数据", check(good, FILE_FLOORS), want_red=False)

    # 注入①：某文件被 omit 掉（不在产物里）⇒ 判红
    missing = _make({rel: floor + 0.5 for rel, (floor, _w) in FILE_FLOORS.items()
                     if rel != "src/monitor_tool/app_window.py"})
    _expect("文件不在产物里（被 omit）", check(missing, FILE_FLOORS), want_red=True)

    # 注入②：某文件实测低于下限 ⇒ 判红
    below = _make({rel: (floor - 1.0 if rel == "src/monitor_tool/wps/wps_pdf.py"
                          else floor + 0.5)
                    for rel, (floor, _w) in FILE_FLOORS.items()})
    _expect("实测低于下限", check(below, FILE_FLOORS), want_red=True)

    # 注入③：下限被抬高到实测之上 ⇒ 判红（证明下限真的在起作用）
    tight = dict(FILE_FLOORS)
    tight["src/monitor_tool/app_window.py"] = (99, "注入：下限抬到 99")
    _expect("下限抬到实测之上", check(good, tight), want_red=True)

    # 注入④（§189 · A-12③ 口径钉死）：**合成分支口径**的 percent_covered 掉到下限之下，
    # 而行口径字段（num_statements / missing_lines）没变 ⇒ 本守卫**必须仍判绿**。
    # 这一格杀的是"跟着 coverage.py 的口径一起漂"：加了 `--cov-branch` 就成片假红。
    branch_skewed = _make({rel: floor + 0.5 for rel, (floor, _w) in FILE_FLOORS.items()})
    for info in branch_skewed["files"].values():
        info["summary"]["percent_covered"] = 0.0      # 伪造：合成口径 = 0%
    branch_skewed["totals"]["percent_covered"] = 0.0
    _expect("分支口径漂移（行口径未变）不得判红", check(branch_skewed, FILE_FLOORS),
            want_red=False)

    # 注入⑤：反向对照 —— **行口径**真的退步（percent_covered 仍好看）⇒ 必须判红。
    # 没有这一格，④ 只是"恒绿"的另一种形态，证不出判据看的是行口径。
    line_regressed = _make({rel: floor + 0.5 for rel, (floor, _w) in FILE_FLOORS.items()})
    _pdf = _norm("src/monitor_tool/wps/wps_pdf.py")
    _s = line_regressed["files"][_pdf]["summary"]
    _s["missing_lines"] = _s["num_statements"] - 1        # 行口径打到约 1%
    _s["percent_covered"] = FILE_FLOORS["src/monitor_tool/wps/wps_pdf.py"][0] + 0.5
    _expect("行口径退步（合成口径仍好看）必须判红", check(line_regressed, FILE_FLOORS),
            want_red=True)

    # ⑧ 【§554 · QA-03】外壳层逐文件下限（SHELL_FILE_FLOORS）也要有判别力
    _shell_good = _make({rel: floor + 0.5 for rel, (floor, _w) in SHELL_FILE_FLOORS.items()})
    _expect("外壳好数据", check(_shell_good, SHELL_FILE_FLOORS), want_red=False)
    _shell_below = _make({rel: floor - 1.0 for rel, (floor, _w) in SHELL_FILE_FLOORS.items()})
    _expect("外壳实测低于下限", check(_shell_below, SHELL_FILE_FLOORS), want_red=True)
    _shell_missing = _make({})
    _expect("外壳文件不在产物里", check(_shell_missing, SHELL_FILE_FLOORS), want_red=True)

    # ⑦ 【§326】新鲜度判据的**接线**：本文件把覆盖面写死成 src/monitor_tool。
    #    若目录改名 / 写错，新鲜度判据会永远 fail-closed（或更糟：永远放行）
    #    —— 这一格守的是那个字符串本身还对不对。
    _newest = _lib.newest_file_mtime(os.path.join(ROOT, "src", "monitor_tool"))
    if _newest is None:
        problems.append("注入⑦ 覆盖面 src/monitor_tool 下扫不到 .py "
                        "—— 新鲜度判据的 source 写错了或目录已改名")

    for p in problems:
        print("  FAIL %s" % p)
    if problems:
        print("----- 结果：FAIL -----")
        return 1
    print("  判别力自检：好数据判绿 / 文件缺失·实测不足·下限抬高·**分支口径漂移**"
          "四类注入判红 + **行口径退步**注入判红 + **新鲜度 source 真实存在** ✓")
    print("----- 结果：PASS -----")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="真机段/冻结层逐文件覆盖率下限守卫")
    ap.add_argument("--coverage-json", default=DEFAULT_COVERAGE_JSON,
                    help="pytest-cov 的 json 产物（默认 coverage-main.json）")
    ap.add_argument("--shell-coverage-json", default=None,
                    help="外壳覆盖率 json（coverage-shell.json）；给出时同时判 SHELL_FILE_FLOORS")
    ap.add_argument("--selftest", action="store_true", help="纯 CPU 判别力自检")
    args = ap.parse_args(argv)

    print("===== _verify_frozen_layer_coverage =====")
    if args.selftest:
        return _selftest()

    if not os.path.isfile(args.coverage_json):
        print("  SKIP：覆盖率产物不存在：%s" % args.coverage_json)
        print("        （覆盖率产物是 CI 产物；本地要判请先跑主套件并加 --cov-report=json）")
        print("        ⚠ SKIP **不等于通过** —— 没有产物就无从判定。")
        return 2

    # 【§326】产物**新鲜度**（覆盖面固定是 src/monitor_tool，见 FILE_FLOORS）。
    # 判红而非 SKIP：本文件判的是「逐文件下限」，用过期数值过线 = 假绿。
    _stale, _why = _lib.artifact_staleness(args.coverage_json, "src/monitor_tool", ROOT)
    if _stale:
        print("  FAIL %s" % _why)
        print("        ⇒ 这份产物不代表当前代码，逐文件下限判定无意义。")
        print("        修法：删掉该产物，或重跑 `py -3 tools/dev.py precheck --base <基线>`。")
        print("----- 结果：FAIL -----")
        return 1
    try:
        data = load_coverage(args.coverage_json)
    except Exception as exc:  # noqa: BLE001 — 产物坏了即判红，不当"没数据"
        print("  FAIL 覆盖率产物读不出来：%r" % (exc,))
        print("----- 结果：FAIL -----")
        return 1

    problems = check(data, FILE_FLOORS)
    total = float((data.get("totals") or {}).get("percent_covered") or 0.0)
    for rel, (floor, _why) in sorted(FILE_FLOORS.items()):
        pct = file_percent(data, rel)
        print("  %-40s 实测 %s / 下限 %d%%" % (rel, "缺失" if pct is None else "%.2f%%" % pct, floor))
    print("  逐文件下限：按**行口径**判（num_statements / missing_lines 自算，"
          "不读 percent_covered ⇒ `--cov-branch` 不会把这些下限带漂）")
    print("  产物里的合计 percent_covered：%.2f%%（CI 自 §189 起是**行+分支**合成口径，"
          "仅作观测，与本文件的上限判定无关）" % total)
    # ---- 外壳层逐文件下限（§554 · QA-03；由 --shell-coverage-json 触发）----
    shell_skip = False
    if args.shell_coverage_json:
        sh_path = args.shell_coverage_json
        if not os.path.isfile(sh_path):
            print("  SKIP 外壳覆盖率产物不存在：%s（显式跳过，不等于通过）" % sh_path)
            shell_skip = True
        else:
            _stale2, _why2 = _lib.artifact_staleness(sh_path, "web/desktop_shell.py", ROOT)
            if _stale2:
                problems.append("外壳覆盖率产物新鲜度：%s" % _why2)
            else:
                try:
                    sh_data = load_coverage(sh_path)
                except Exception as exc:  # noqa: BLE001
                    problems.append("外壳覆盖率产物读不出来：%r" % (exc,))
                else:
                    problems.extend(check(sh_data, SHELL_FILE_FLOORS))
                    for rel, (floor, _why) in sorted(SHELL_FILE_FLOORS.items()):
                        pct = file_percent(sh_data, rel)
                        print("  %-40s 实测 %s / 下限 %d%%（外壳层）"
                              % (rel, "缺失" if pct is None else "%.2f%%" % pct, floor))
    for p in problems:
        print("  · %s" % p)
    if problems:
        print("----- 结果：FAIL -----")
        return 1
    if shell_skip:
        print("----- 结果：SKIP（外壳产物缺失；主检查已过，不等于全通过）-----")
        return 2
    print("----- 结果：PASS -----")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
