#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""冻结层「行数只减不增」守卫（E13，2026-10-11，TODO §1.1）。

守什么
------
ADR-7 把 Tk 兜底层（``app_window.py`` + ``app_helpers.py``）冻结在「只保可开」水位：
不投入类型化、不进任何门禁的保证范围（mypy 已 exclude）。但「冻结」此前只是文档
约定——没有任何机制阻止有人往里继续加代码。本守卫把冻结变成**可执行判据**：
两文件总行数不得超过 BUDGET（⚠ **数值只看本文件的 `FROZEN_BUDGET_LINES` 常量，
本文档不复述** —— §128 轮实测此处 prose 早已漂：写着「登记值 3008」时常量已两度
下调到 2990。历史锚点：建立时实测 3008，与 `wc -l` 的 3007 差 1，源于 app_window.py
无末尾换行，详见下方口径注释）。

口径
----
· **只允许调小**：修 bug / 清理使行数下降 → 同步把 BUDGET 调小（本文件一处）；
· **顶格相等**（2026-10-29 · §129 轮 D3 起，与 D2 那条闸同口径）：BUDGET **高于**实测
  也算红。余量就是「下次往兜底层加代码时**不用改常量**」的那笔**隐式上调**——
  对一条语义是"冻结"的闸来说，这种上调比超预算更隐蔽（它让守卫看起来一直是绿的）。
  ⇒ 瘦身必须**当场把 BUDGET 调到实测**（锁定成果），否则本守卫判红并说明根因；
· 行数超 BUDGET → 判红。唯一合法的变红理由是「确实需要在兜底层加代码」，
  那必须先过 ADR-7 的边界评审，再显式上调 BUDGET 并在提交信息写明理由——
  让"冻结层变大"从无感漂移变成一次显式决策；
· `wc -l` 语义（物理行，含空行/注释）：兜底层的债务包括注释堆积，故不剔除。

判别力自检（--selftest）
------------------------
三条注入必须分别判红/判绿：**实测-1** 判红（超预算那条路径真实存在）、
**实测+1** 判红（留余量那条路径真实存在 = 「只允许调小」有牙齿）、
**实测=实测** 放行（否则守卫是恒红）。
⚠ 全部用**实测**加减，不用「常量 ± 1」（常量一旦高于实测，−1 注入永不触发，
自检反而报"守卫恒真"——2026-10-19 就栽过一次）。

手跑：``web/backend/.venv/Scripts/python.exe tools/_verify_frozen_layer_budget.py [--selftest]``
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
import os
import sys

# 【冻结预算 · 只允许调小】2026-10-11 建立时的实测值。
# 计数口径 = 本守卫的 Python 逐行迭代（app_window 2604 + app_helpers 404 = 3008）。
# ⚠ 与 `wc -l` 差 1：app_window.py 文件末尾无换行符，wc -l 少计最后一行（3007）——
#   预算以**本守卫自己的计数**为准，勿用 wc -l 回填，否则每次跑都会差 1 造成假红。
# 上调本值 = 显式扩大冻结层，须先过 ADR-7 边界评审并在提交信息写明理由。
#
# 【2026-10-15 上调 3008 → 3014】理由（ADR-7 边界决策，双向验收时补记）：
#   d7f0ba2「S14 静默吞异常留痕五处」给 app_window.py 加了 6 行**真实修复**
#   （外观设置保存失败 / 工作表卡片填充失败两处静默 pass 改为留痕，行为不变），
#   属"兜底层必要的健壮性补漏"而非结构膨胀，评审结论 = 接受并显式上调预算。
#   为什么不上调更多、也不把这 6 行挤出去：那 6 行里 5 行是**解释为何必须留痕**的
#   注释，挤掉它们等于让后来人再次把 pass 改回来（这正是本守卫要防的事）。
#   ⚠ 该提交**没有**同步上调本预算，导致 master 上本守卫一度判红——预算与代码
#     在两个提交里同步，是本守卫唯一的软肋（已在此登记，勿重犯）。
# 【2026-10-22 下调 3014 → 2991】理由（**第一次下调**，此前只有上调）：
#   本轮把 `app_helpers._friendly_error`（用户可见的错误文案）**下沉到 core**
#   （`monitor_tool/core/errors.py`）⇒ 冻结层只留一个转发 ⇒ 行数 **3016 → 2991**（-25）。
#   为什么值得下沉（而不只是"把行数挤出去"）：
#     ① 那段是**用户直接看到的话**，放在冻结层里 ⇒ 改一次文案就要"上调冻结层预算"
#        （要过 ADR-7 边界评审）⇒ 把"改文案"和"解冻兜底层"绑在一起，不必要的耦合；
#     ② 下沉后**不依赖 tkinter** ⇒ 可被纯 CPU 用例直接覆盖 —— 此前它藏在冻结层里，
#        真实覆盖率只有 52%，其中一段**用户可见的缺陷**潜伏了很久
#        （`"errno 2" in msg` 会命中 `"errno 28"` ⇒ 磁盘满被误报成"文件不存在"）。
#   ⚠ 调小预算是**锁定这次瘦身**（守卫只允许调小）⇒ 冻结层不能再长回来。
# 【2026-10-22 下调 2991 → 2990】理由（**第二次下调**）：
#   本轮修掉桌面端「恢复前的自动备份没生成，却仍弹『可再次撤销回到』」的说谎缺陷
#   （`app_window._restore_from_backup`）。修法按本仓既有惯例：用户可见文案
#   **下沉到 core**（`core.backup.restore_result_message`）⇒ 冻结层只留一个转发
#   ⇒ 行数不增反减 1（docstring 两行并成一行）。
#   为什么值得下沉：这段文案是**用户直接看到的话**，放在冻结层里 ⇒ 改一次就要
#   "上调冻结层预算"（要过 ADR-7 边界评审）⇒ 把"改文案"和"解冻兜底层"绑在一起。
#   ⚠ 调小预算是**锁定这次瘦身**（守卫只允许调小）⇒ 冻结层不能再长回来。
# 【2026-10-29 · §129 轮 · D3 第三次下调 2990 → 2981（-9）】
#   §128 轮 N3（零引用符号处置）删掉了 `app_helpers._parse_backup_stamp`（备份文件名
#   时间戳解析的**无人调用**副本，真值在 core/backup.py）⇒ 实测 2599 + 382 = **2981**，
#   预算当时**没跟着调** ⇒ 留下 9 行余量。
#   ⚠ 路线文档 §三 D3 写的是「2599 + 391 = 2990 **顶格、零余量**」——那是它当时的快照；
#     本轮按**当前实测**重数 ⇒ 真相是"已经瘦了 9 行但没锁住"。
#   同轮把口径对齐 §129 轮 D2（`_verify_big_module_budget.py`）：**预算必须与实测顶格相等**
#   ——留余量也是红（余量就是「下次加代码不用改常量」那笔隐式上调，与"冻结"这个语义直接冲突）。
#   ⚠ 本轮**没有**给冻结层加任何代码，也没动 ADR-7 的边界结论（仍是"只保可开"）。
# 【2026-11-11 上调 3040 → 3104（+64）】理由（ADR-7 边界评审 · §298 接手遗留项）：
#   本轮接手并发会话遗留的三条用户可见项，并补一处运行期日志体验：
#     J-1 首次启动不自动读（首次打开就弹「读取失败」是最糟的第一印象）
#     J-3 「选完自动读取」可关（选错文件时不必等后台读取跑完才能重选）
#     J-6 运行中日志区 9→16 行、收尾恢复（大量输出时不必手动滚）
#   可下沉的纯决策**全部下沉**：`is_first_run` / `should_auto_load` / `log_height`
#   收进 `core/ui_prefs.py`（零 Tk 依赖，纯 CPU 用例穷举）；Tk 侧只剩
#   「读偏好 → 问函数 → 改控件」的接线与一个 Checkbutton。
#   ⇒ 评审结论：接受 +59，并把预算**顶格锁到实测**（不留余量；下次再加代码必须
#     重新显式上调）。⚠ 冻结层仍在「只保可开」水位，不因此扩大类型化投入。
# 【2026-11-12 上调 3104 → 3109（+5）】理由（ADR-7 边界评审 · §300 修 CI 红）：
#   这不是新增能力，是**修一条真实布局溢出回归**：CI 在 820×640 下判红
#   `TFrame req=839 > avail=781`。根因是「① 数据源」的次操作行把 5 个按钮挤在一排
#   （保存配置/打开目录/修补宏…/历史备份…/⚙ 恢复默认…）—— 2026-09-17 那次修复只把
#   **说明文字**下沉成独立行，5 个按钮本身仍同排；宽字族回退时该行实测 852px。
#   修法：拆成 3+2 两排（+2 行代码），并把根因与实测值写进 2 行注释（+3 行），
#   同时把两处「按字符数定宽」的 Entry 改成 `width=1` + `expand` 撑满（0 行增量）。
#   ⇒ 评审结论：接受 +5，预算**顶格锁到实测 3109**（不留余量）。
#   ⚠ 冻结层仍在「只保可开」水位；这是止损，不是扩编。
# 【2026-11-12 上调 3109 → 3151（+42）】理由（ADR-7 边界评审 · J-1 补充）：
#   「使用前须知」可折叠：首屏默认收起两行说明文字，只留一行可展开入口。纯决策
#   `should_hint_expanded` 下沉 `core/ui_prefs.py`（零 Tk 依赖，纯 CPU 穷举）；Tk 侧只剩
#   「读偏好 → 问函数 → 改控件」的接线：_build_hint 折叠接线 + _apply_hint_expanded
#   显隐单一实现 + _on_hint_toggle 落盘，以及三段中文 docstring。
#   另有 +4 行是**布局判据的结构保护**：折叠按钮单独放进一个 Frame，否则 hint 卡片的
#   inner 会因含 TButton 被 `test_ui_layout_overflow` 当成「控件行」，而 inner 里的
#   `_dyn_wrap` 标签 wraplength 贴着可用宽度 ⇒ 拿恒等式当判据，宽字族下必然假红。
#   另 +5 行是 ruff I001 硬门禁要求把超长的 ui_prefs 导入拆成多行（不是新增能力）。
#   守卫实测：app_window.py 2727 → 2769（+42），app_helpers.py 382 未动 ⇒ 合计 3151。
#   ⚠ 收进二级必须配对补「可达」判据：入口是带 underline/takefocus 的按钮（鼠标与键盘
#     都能切换），`tests/test_ui_layout_overflow.py` 新增真渲染用例验「默认收起 → 展开 →
#     收起」且说明文字逐字仍在；`tests/test_gui_a11y.py` 的按钮计数锁 27 → 28 同步。
#   ⚠ 按 §300「本机绿 ≠ CI 绿」的教训，另用 Marlett 字族临时替换 theme 复现宽字族
#     回退，两种字族下布局溢出套件均 7/7 绿，替换后按原始字节还原（已核 sha）。
#   ⇒ 评审结论：接受 +42，预算**顶格锁到实测 3151**（不留余量）。
#   ⚠ 冻结层仍在「只保可开」水位；这是首屏信息密度调整，不是扩编。
# 【2026-12-26 上调 3151 → 3152（+1）】理由（ADR-7 边界评审 · C-1 日志收敛）：
#   全部 242 处桌面 print 迁到 stdlib logging 后，兜底层 `app_window.py` 只新增
#   1 行 `from monitor_tool.utils.applog import app_logger`（实际日志调用为逐行替换，
#   无新增逻辑/文案/分支）；属收敛既有输出通道的必要接线，不是扩编。
#   守卫实测：app_window.py 2770 + app_helpers.py 382 = 合计 3152；预算顶格锁到实测。
FROZEN_BUDGET_LINES = 3152   # C-1 日志收敛：app_window 仅加 1 行 app_logger 导入（顶格锁实测）

FROZEN_FILES = (
    os.path.join("src", "monitor_tool", "app_window.py"),
    os.path.join("src", "monitor_tool", "app_helpers.py"),
)


def frozen_line_count(root: str) -> int:
    """两文件物理行数合计（wc -l 语义）。文件缺失按 0 计并由调用方判红。"""
    total = 0
    for rel in FROZEN_FILES:
        path = os.path.join(root, rel)
        try:
            with open(path, "rb") as f:
                total += sum(1 for _ in f)
        except OSError:
            continue
    return total


def missing_files(root: str) -> list[str]:
    out = []
    for rel in FROZEN_FILES:
        if not os.path.isfile(os.path.join(root, rel)):
            out.append(rel)
    return out


def budget_verdict(actual: int, budget: int) -> str | None:
    """预算判定（**生产判据的唯一实现**，main 与自检都走这里）。

    抽成函数是为了让自检能**直接调用被测逻辑**：原实现把
    `if not actual > tightened` 抄在自检里，等于「测试重写了一遍判据」——
    判据写错时自检照样绿（本仓反复在治的形态）。

    两个方向都管（§129 轮 D3 起 = 「顶格相等」口径）：
      · ``actual > budget`` ⇒ 冻结层**长大** ⇒ 判红（原来那半）；
      · ``budget > actual`` ⇒ 预算**留了余量** ⇒ 也判红：瘦身没被锁住，
        而余量就是下一次「不用改常量的加代码」。真要冻结 ⇒ 把 BUDGET 调到实测。
    """
    if actual > budget:
        return ("冻结层超预算：%d > %d。ADR-7 冻结层不得增长——"
                "若确需在兜底层加代码，先过 ADR-7 边界评审，再显式上调 BUDGET 并写明理由。"
                % (actual, budget))
    if budget > actual:
        return ("冻结层预算高于实测（留余量）：%d > %d ⇒ 「只允许调小」没被锁住："
                "余量就是下一次「不用改常量的加代码」。瘦身请把 BUDGET 同步调到实测。"
                % (budget, actual))
    return None


#: 自检的注入表（**数据驱动**，与 `tools/_verify_big_module_budget.py` 同口径）。
#: 为什么要做成表：§129 轮 D2 变异实证 M10 实测「把一行手写断言摘掉 ⇒ 四条通道全绿」
#: ⇒ 新立的「顶格相等」口径只靠自检咬住，而自检自己没有守卫。做成表 + 结尾名册核账
#: 后三种卸牙改法都被咬：删表行 ⇒ 名册缺格；翻转 `want_red` ⇒ 与生产判据真实结果不符；
#: 摘掉循环里的断言/登记 ⇒ 名册缺格。
_INJECTIONS = (
    ("实测-1", lambda actual: bool(budget_verdict(actual, actual - 1)), True),
    ("实测+1", lambda actual: bool(budget_verdict(actual, actual + 1)), True),
    ("预算=实测放行", lambda actual: bool(budget_verdict(actual, actual)), False),
)

#: 自检必须跑到的格。⚠ **必须是手写字面量，不许从 `_INJECTIONS` 生成** —— §129 轮
#: D2 变异实证第二轮实测：从表生成的名册在「删掉表里一行」时**永远不缺格**（表少
#: 一行名册也少一格）⇒ 四条通道全绿，正是「判据跟着被测对象一起动 = 没有判据」。
_INJECTION_CLASSES = ("实测-1", "实测+1", "预算=实测放行", "顶格相等核账")


def _check(ran: set, problems: list, cid: str, ok: bool, msg: str) -> None:
    """核账格的**唯一写法**：登记与判定绑成一次调用（与 big_module 闸同口径）。

    分成 `ran.add(...)` + `if not ok: ...` 两行时，「只删掉 if 那一行」仍会登记
    ⇒ 名册不缺格 ⇒ 摘掉判据的牙齿没人管（§129 轮 D2 变异实证第二轮实测出来的）。
    """
    ran.add(cid)
    if not ok:
        problems.append(msg)


def _selftest() -> list[str]:
    """判别力：注入表每一格都必须符合预期。

    ⚠ 必须用 `actual - 1` / `actual + 1` 而不是 `FROZEN_BUDGET_LINES ± 1`：后者是**写死的常量**，
    一旦实测跌到它下面（本次：实测 3004 < 3013），注入就永远不触发，自检反而
    报「守卫恒真」—— 一个只在「实测恰好等于预算」这一刀边缘才通过的判别力。
    2026-10-19 实测：该自检已坏了很久，只因 CI 从未跑过而无人发现。
    """
    problems: list[str] = []
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    missing = missing_files(root)
    if missing:
        return ["判别力自检无法执行：冻结层文件缺失 %s" % missing]
    actual = frozen_line_count(root)
    if actual <= 0:
        return ["判别力自检无法执行：冻结层行数实测为 0"]
    ran: set[str] = set()
    # 每一格都走**生产判据**（表里的 lambda 直接调 budget_verdict），不在自检里另抄比较
    for cid, probe, want_red in _INJECTIONS:
        got = probe(actual)
        _check(ran, problems, cid, got == want_red,
               "注入「%s」判据与预期不符（预期判红=%s，实际判红=%s）："
               "actual=%d —— 该格的判据被卸牙或生产判据被改坏"
               % (cid, want_red, got, actual))
    _check(ran, problems, "顶格相等核账", FROZEN_BUDGET_LINES == actual,
           "现仓预算与实测不顶格：BUDGET=%d 实测=%d ⇒ "
           "要么冻结层又长了，要么瘦身没锁住（main 会判红）"
           % (FROZEN_BUDGET_LINES, actual))
    # ---- 名册核账（必须放在最后：前面每一格都要先登记上）----
    missed = [c for c in _INJECTION_CLASSES if c not in ran]
    if missed:
        problems.append("自检的注入名册缺格：%s ⇒ 这些格被删了或根本没跑到；"
                        "「摘掉一条断言」必须让自检变红，否则新立的口径没有牙齿" % missed)
    orphan = [c for c, _p, _w in _INJECTIONS if c not in _INJECTION_CLASSES]
    if orphan:
        problems.append("注入表里有格没进名册：%s ⇒ 名册不是从表生成的（故意的），"
                        "新增注入要同时补名册" % orphan)
    return problems


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="冻结层行数只减不增守卫（E13 / ADR-7）")
    ap.add_argument("--selftest", action="store_true", help="判别力自检（内存注入预算-1 必须判红）")
    ap.add_argument("--root", default=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    args = ap.parse_args(argv)

    print("===== _verify_frozen_layer_budget =====")
    if args.selftest:
        problems = _selftest()
        for p in problems:
            print("  FAIL " + p)
        if problems:
            print("----- 结果：FAIL -----")
            return 1
        print("  判别力自检：注入表逐格符合预期（%s）✓ ‖ 注入名册 %d 格全部跑到（缺格即判红）✓"
              % ("、".join("%s→%s" % (c, "判红" if w else "放行")
                          for c, _p, w in _INJECTIONS),
                 len(_INJECTION_CLASSES)))
        print("----- 结果：PASS -----")
        return 0

    missing = missing_files(args.root)
    if missing:
        print("  FAIL 冻结层文件缺失：%s" % missing)
        return 1
    actual = frozen_line_count(args.root)
    # 逐文件明细（便于定位是谁涨的）
    detail = []
    for rel in FROZEN_FILES:
        with open(os.path.join(args.root, rel), "rb") as f:
            detail.append("%s=%d" % (os.path.basename(rel), sum(1 for _ in f)))
    print("  当前：%s，合计 %d / 预算 %d" % (" + ".join(detail), actual, FROZEN_BUDGET_LINES))
    verdict = budget_verdict(actual, FROZEN_BUDGET_LINES)
    if verdict:
        print("  FAIL " + verdict)
        return 1
    print("----- 结果：PASS -----")
    return 0


if __name__ == "__main__":
    sys.exit(main())
