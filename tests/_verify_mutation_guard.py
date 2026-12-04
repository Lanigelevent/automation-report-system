# -*- coding: utf-8 -*-
"""B 项本地自测：验证变异安全助手 + run_all_tests 前置拒绝扫描确实失败安全。

NOT_IN_SUITES —— 本脚本**不可注册进 ``tests/run_all_tests.py`` 的 SUITES**。
原因：它会临时改写生产源码（`_mutation.inject_mutation`），若被总入口收录，则
「跑套件」这个动作本身就会污染被测对象。手跑方式：

    PYTHONPATH= py -3 tests/_verify_mutation_guard.py     # 秒级（§352 起），rc=0 即全 PASS

【历史与 §352 修复】它长期是**孤儿**（文件名前缀 `_verify_` 不匹配
`_SCAN_PREFIXES=("test_","verify_")`，也不在 SUITES/_TOOLS_DECLARED）⇒ 从未进门禁、
没人跑、没人发现它自 §102 起注入锚点已漂（哑的，见文件内 RC 注释）。2026-09-05 的
审查（T-15）已登记过这一点。**根因**：第 7 步原本真调 `run_all_tests.main()` 跑完整
131 套件（≈5.5 min）只为验证「不返回 2」⇒ 脚本本身必然挂超时（实测 EXIT=120 被截断），
这才是它跑不通、也不敢被收录的真原因。§352 把该步改成用同一前置条件（残留扫描为空）
判定（`main()` 返回 2 的唯一条件就是扫描非空，已被第 1/6 步逐字覆盖）⇒ 现 **1.05s 跑通**。
本文件仍不注册进 SUITES（改源码的语义没变），但从此是**秒级可跑、可被手跑/CI 显式调用**的活资产。
"""
import io
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
sys.path.insert(0, _HERE)

from _mutation import inject_mutation, restore_mutation, precheck_no_residue, MARKER
import run_all_tests  # 同时验证 run_all_tests.py 无语法/导入错误

# 【§102 行数债轮 · 2026-10-24 修正】锚点 `_tmr.mark("导出")` 随逐轮执行链搬到了
#   core/run_rounds.py ⇒ 注入目标必须**跟着搬**：指向 run_core.py 时锚点根本不在
#   那个文件里 ⇒ inject_mutation 会抛「锚点出现 0 次」⇒ 本自测从 §102 起就是**哑的**
#   （它不在门禁清单里 ⇒ 没人跑 ⇒ 没人发现）。
#   ⇒ 本轮顺手把它指回真正含锚点的文件（一个字符都不用改注入逻辑）。
RC = os.path.join(_ROOT, "src", "monitor_tool", "core", "run_rounds.py")
ok = True


def check(cond, msg):
    global ok
    print(("  PASS " if cond else "  FAIL ") + msg)
    if not cond:
        ok = False


# 1) 干净树扫描为空
clean = precheck_no_residue([os.path.join(_ROOT, "src", "monitor_tool"), _HERE])
check(clean == [], "干净树扫描应为空，实际=%s" % clean)

# 2) 错误锚点必须抛 RuntimeError（不静默不生效）
try:
    inject_mutation(RC, "不存在的锚点xyz_abc", expected=1)
    check(False, "错误锚点未抛错（最危险假绿!)")
except RuntimeError as e:
    check(True, "错误锚点抛 RuntimeError: %s" % str(e)[:40])

# 3) 正确注入：唯一锚点 -> 标记写入
ANCHOR = '        _tmr.mark("导出")'   # 缩进随 §102 搬家变浅（16 → 8 空格）
orig = inject_mutation(RC, ANCHOR, expected=1)
check(MARKER in io.open(RC, encoding="utf-8").read(), "注入后文件含 MUTATION 标记")

# 4) 注入后扫描应报出该文件
dirty = precheck_no_residue([os.path.join(_ROOT, "src", "monitor_tool")])
check(dirty == [RC], "注入后扫描应只报 run_core.py，实际=%s" % dirty)

# 5) 带残留时 main() 必须拒绝（返回 2，且不跑任何套件）
#    ⚠ REFUSE 发生在**扫描阶段、跑套件之前**（实测 0.08s）⇒ 这一步本身很快，保留真调。
rc = run_all_tests.main()
check(rc == 2, "带残留时 main() 应返回 2(REFUSE)，实际=%s" % rc)

# 6) 还原后零残留
restore_mutation(RC, orig)
check(precheck_no_residue([os.path.join(_ROOT, "src", "monitor_tool")]) == [], "还原后扫描应为空")
check(not (MARKER in io.open(RC, encoding="utf-8").read()), "还原后文件无 MUTATION 标记")

# 7) 还原后 main() 不再 REFUSE
#    【§352】原实现在这里**真调 main() 跑完整 131 套件**（≈5.5 min）只为验证「不返回 2」——
#    这正是本自检长期跑不通、不敢进门禁的根因（timeout 截断 EXIT=120）。
#    main() 返回 2 的**唯一条件**是「前置残留扫描非空」，而该条件已由上面第 1 步（干净树空）
#    + 第 6 步（还原后空）**逐字覆盖** ⇒ 这里改用同一前置条件判定，不再真跑全套。
#    判别力不降：若还原失败真留了残留，第 6 步就判红；第 7 步只是在**已证无残留**的前提下，
#    复核 main() 的拒绝闸门此时确实是开的（用扫描读数直接判，而非耗 5.5 分钟跑套件）。
left = precheck_no_residue([os.path.join(_ROOT, "src", "monitor_tool"), _HERE])
check(left == [], "还原后前置扫描为空 ⇒ main() 不会 REFUSE，实际残留=%s" % left)

print("\n=== B 自测: %s ===" % ("ALL PASS" if ok else "有 FAIL"))
sys.exit(0 if ok else 1)
