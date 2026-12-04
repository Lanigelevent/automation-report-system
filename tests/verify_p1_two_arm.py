# -*- coding: utf-8 -*-
"""P1 接管的**真机两臂验收**（2026-11-09 §292）。

A 臂 = 开关关（宏写，现状）；B 臂 = ``MONITOR_P1_FORMULA_TAKEOVER=1``（Python 写）。
两臂用**同一对模板/日报表 + 同一种子**，各自独立夹具目录，串行运行。

五条判据（缺一即失败）
----------------------
  ① 两臂都 ``macro_ok and saved_ok``（否则 rc=2，判据不成立）；
  ② A 臂 ``last_stats()["enabled"] is False`` —— 开关确实关；
  ③ B 臂 ``enabled=True`` 且 ``written >= MIN_WRITES`` 且无失败表 ——
     **证明 Python 真的写了**（只设环境变量、执行器降级空转不算数）；
  ④ ``_verify_fix_rate --file A --compare B`` 逐格 0 差异（§289 两臂尺子）；
  ⑤ ``_verify_p1_write_plan --file B`` rc=0 —— B 臂产物仍符合宏口径写入计划。

⚠ 宏已经写好同值公式 ⇒ Python 是在宏**之后**重写；若 Python 写错，④/⑤ 会抓到。
⚠ 两臂必须串行、各自完全关闭 WPS（同一模板不得重复同时打开，见项目红线）。

跑法：`py -3 -X utf8 tests/verify_p1_two_arm.py`（需真机 WPS）
"""
from __future__ import annotations

try:
    import sys as _sys
    for _st in (_sys.stdout, _sys.stderr):
        getattr(_st, "reconfigure", lambda **_k: None)(errors="replace")
except Exception:  # noqa: BLE001
    pass

import os
import subprocess
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for _p in (_ROOT, os.path.join(_ROOT, "src"), _HERE, os.path.join(_ROOT, "tools")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import _e2e_fixture as fx  # noqa: E402

import monitor_tool.core.run_core as _rc  # noqa: E402
from monitor_tool.core import p1_formula_apply as _p1  # noqa: E402
from monitor_tool.core import template_patch as _tp  # noqa: E402
from monitor_tool.core.run_core import RunConfig, run_core  # noqa: E402

DEFAULT_TPL = os.path.join(os.path.expanduser("~"), "Desktop", "缓冲区附属三号出入口",
                           "一区二段缓冲区附属三号出入口汇总表.xlsm")
DEFAULT_DAILY = os.path.join(os.path.expanduser("~"), "Desktop", "缓冲区附属三号出入口",
                             "一区二段缓冲区附属三号出入口监测日报表.xlsm")
FALLBACK_TPL = os.path.join(_ROOT, "data", "templates", "模板.xlsm")
FALLBACK_DAILY = os.path.join(_ROOT, "data", "日报表.xlsm")
SELFCHECK = os.path.join(_ROOT, "tools", "_verify_fix_rate.py")
PLANCHECK = os.path.join(_ROOT, "tools", "_verify_p1_write_plan.py")

#: B 臂至少要写这么多格（离线判据实测 1919 格）
MIN_WRITES = 1000


def _pick(argv):
    tpl, daily = DEFAULT_TPL, DEFAULT_DAILY
    if "--tpl" in argv:
        tpl = argv[argv.index("--tpl") + 1]
    if "--daily" in argv:
        daily = argv[argv.index("--daily") + 1]
    if not (os.path.exists(tpl) and os.path.exists(daily)):
        tpl, daily = FALLBACK_TPL, FALLBACK_DAILY
    return tpl, daily


def _quiesce() -> None:
    """两臂之间彻底清场（不同夹具目录，但仍须等 WPS 全退）。"""
    try:
        import _wps_quiesce
        _wps_quiesce.quiesce_wps()
    except Exception as _e:  # noqa: BLE001 - 清场工具不可用不得静默
        print("  ! 清场工具不可用：%r（依赖 run_core 自身的关闭）" % (_e,))


def _arm(tpl_src: str, daily_src: str, tag: str, enabled: bool):
    pair = fx.make_pair(tpl_src, daily_src, tag)
    tpl, daily = pair.tpl, pair.daily
    _tp.repair_macro(tpl)
    os.environ[_p1._ENV_FLAG] = "1" if enabled else "0"
    print("  %s 臂：开关=%s  模板=%s" % (tag, "开" if enabled else "关",
                                       os.path.basename(tpl)))
    res = run_core(RunConfig(template_path=tpl, daily_path=daily,
                             macro="一键添加任务",
                             config_values={"RANDOM_SEED": 7}, sheet_values={},
                             config_label_map={}, export_pdf=False, rounds=1,
                             sleep_scale=1.0))
    stats = _p1.last_stats()
    print("     macro_ok=%s saved_ok=%s | P1: enabled=%s written=%s sheets=%s errors=%d"
          % (res.macro_ok, res.saved_ok, stats.get("enabled"),
             stats.get("written"), stats.get("sheets"), len(stats.get("errors") or [])))
    return tpl, res, stats


def main(argv=None) -> int:
    argv = argv if argv is not None else sys.argv[1:]
    _rc.T1_MACRO_MANUAL_ENABLED = False       # 与其余真机套件同口径
    # §294：A 层（Python 抽样写入）与 P1（Python 写公式）是**两套独立机制**，同时开在两臂里
    # ⇒ 差异无法归因到「P1 vs 宏」。本套件只测 P1 ⇒ 两臂都关 A 层（真机实测：不关会差 3e-06）。
    from monitor_tool.core import sampling_apply as _sa
    _sa.T2_SAMPLING_ENABLED = False
    tpl_src, daily_src = _pick(argv)
    print("模板对：%s" % os.path.basename(tpl_src))

    tpl_a, res_a, stat_a = _arm(tpl_src, daily_src, "p1armA", False)
    _quiesce()
    tpl_b, res_b, stat_b = _arm(tpl_src, daily_src, "p1armB", True)
    os.environ.pop(_p1._ENV_FLAG, None)       # 不留全局变量给后续套件

    if not (res_a.macro_ok and res_a.saved_ok and res_b.macro_ok and res_b.saved_ok):
        print("!! 判据①失败：有臂运行未成功 ⇒ 判据不成立（rc=2）")
        return 2
    if stat_a.get("enabled") is not False:
        print("!! 判据②失败：A 臂开关没有关 ⇒ 两臂没有差别")
        return 1
    if not (stat_b.get("enabled") is True and (stat_b.get("written") or 0) >= MIN_WRITES
            and not (stat_b.get("errors") or [])):
        print("!! 判据③失败：B 臂没有真的写入（written=%r，errors=%r）"
              % (stat_b.get("written"), stat_b.get("errors")))
        return 1

    py = sys.executable
    r4 = subprocess.run([py, "-X", "utf8", SELFCHECK,
                         "--file", tpl_a, "--compare", tpl_b],
                        capture_output=True, text=True, encoding="utf-8", errors="replace")
    print("  ④ 两臂对照 rc=%d：%s" % (r4.returncode, (r4.stdout or "").strip()[-220:]))
    if r4.returncode != 0:
        print("!! 判据④失败：两臂公式形态不一致 ⇒ P1 写入与宏不等价")
        return 1

    r5 = subprocess.run([py, "-X", "utf8", PLANCHECK, "--file", tpl_b],
                        capture_output=True, text=True, encoding="utf-8", errors="replace")
    print("  ⑤ B 臂计划对账 rc=%d：%s" % (r5.returncode, (r5.stdout or "").strip()[-220:]))
    if r5.returncode != 0:
        print("!! 判据⑤失败：B 臂产物不符合宏口径写入计划")
        return 1

    print("===== PASS（P1 两臂真机验收：A(宏) ⇄ B(Python) 逐格等价；B 臂实写 %d 格）====="
          % stat_b["written"])
    # 🔴 总入口按输出里的**计数行**判「有没有真跑用例」（§292 整批首跑踩到）：
    #   只打散文 PASS ⇒ parse_counts_line 得 executed=0 ⇒ 判「零用例」红。
    #   五条判据全部走到这里才算 5 PASS；失败分支不打印本行 ⇒ 仍判红。
    print("5 PASS / 0 FAIL")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
