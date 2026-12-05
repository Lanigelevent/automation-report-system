"""真机性能基准（§515）：在真实 WPS 上跑主链，产出**可复核**的分段耗时。

为什么要这个
------------
`README` 与开发日志里的"典型生成 82s"是**内部前后对比**（274s → 82s），
没有可复现的测量脚本 ⇒ 外部无法复核，也无法判断某次优化到底有没有生效。
`tools/_bench_offline.py` 只能守纯函数层，端到端（打开 → 追加期 → 宏重算 →
导出 PDF）必须真机测。

测法（为什么是两场景相减）
------------------------
`run_core` 一次跑完「追加 + 重算 + 可选导出 PDF」，内部阶段没有对外 seam。
硬拆会诱导给生产代码加埋点（那是为测量改产品，本仓不做）。改用**两场景相减**：

* 场景 A：`export_pdf=False` ⇒ 耗时 = 打开 + 追加 + 重算（记 ``t_append``）
* 场景 B：`export_pdf=True`  ⇒ 耗时 = 同 A + 导出 PDF（记 ``t_full``）
* ⇒ 导出段 ≈ ``t_full - t_append``

两场景各用**独立副本**（互不污染），交替执行 N 轮取中位数（压掉 WPS 冷启动抖动）。

诚实边界（写在报告里，别当全貌）
----------------------------
* ``config_values`` 为空 ⇒ **不含用户参数注入段**；该段耗时在真机套件里有覆盖，
  但不进本基准（V1 边界，见 §515）。
* 耗时随模板规模线性增长 ⇒ 读数只对**本模板 + 本机**可比，绝对值不可跨项目引用。
* 无 WPS 的机器上本脚本**直接报错退出**（不静默跳过、不返回 0）。

用法
----
    web/backend/.venv/Scripts/python.exe tools/_bench_live.py            # 3 轮，打印读数
    web/backend/.venv/Scripts/python.exe tools/_bench_live.py --rounds 5
    web/backend/.venv/Scripts/python.exe tools/_bench_live.py --md records/reports/性能基准_x.md

⚠ 会独占 WPS，**不得与真机批次 / 其它 COM 用例并行**。跑完自检 WPS 是否退净。
"""
from __future__ import annotations

import argparse
import os
import shutil
import statistics
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, os.path.join(ROOT, "tests"))
sys.path.insert(0, ROOT)

FIXTURES = os.path.join(ROOT, "data", "_uat_user")
TPL_NAME = "汇总表.xlsm"
DAILY_NAME = "日报表.xlsm"


def _prepare(tmp: str) -> tuple[str, str]:
    """把 UAT 对复制到 ``tmp`` 并重定向日报表外链；返回 (汇总表, 日报表)。"""
    from _daily_links import repoint_daily_links

    tpl = os.path.join(tmp, TPL_NAME)
    daily = os.path.join(tmp, DAILY_NAME)
    shutil.copy2(os.path.join(FIXTURES, TPL_NAME), tpl)
    shutil.copy2(os.path.join(FIXTURES, DAILY_NAME), daily)
    info = repoint_daily_links(daily, TPL_NAME)
    if info.get("repointed", 0) == 0 and info.get("already", 0) == 0:
        raise RuntimeError("日报表外链一条都没处理：%r ⇒ 夹具不对，别测出假数字" % (info,))
    return tpl, daily


def _run_once(tpl: str, daily: str, *, export_pdf: bool, pdf_path: str) -> float:
    """跑一次 run_core，返回墙钟秒数。"""
    from monitor_tool.core.com_support import com_initialized
    from monitor_tool.core.run_core import run_core
    from monitor_tool.core.run_result import RunConfig

    cfg = RunConfig(
        template_path=tpl,
        macro="一键合并执行",
        config_values={},          # V1 边界：不含参数注入段（见模块 docstring）
        sheet_values={},
        config_label_map={},
        daily_path=daily,
        export_pdf=export_pdf,
        pdf_path=pdf_path if export_pdf else None,
        pdf_append_date=False,
        rounds=1,
        sleep_scale=0.2,
        recalc_mode="full",
        auto_repatch_macro=False,
    )
    with com_initialized():
        t0 = time.perf_counter()
        res = run_core(cfg)
        dt = time.perf_counter() - t0
    ok = getattr(res, "ok", None)
    if ok is False:
        raise RuntimeError("run_core 返回失败：%r" % (getattr(res, "message", res),))
    return dt


def bench(rounds: int, workdir: str | None = None) -> dict[str, object]:
    """跑 ``rounds`` 轮两场景；返回读数（秒）。"""
    if not os.path.isdir(FIXTURES):
        raise RuntimeError("缺夹具目录 %s（首次运行或分发副本无 data/）" % FIXTURES)
    base = workdir or tempfile.mkdtemp(prefix="bench_live_")
    a_times: list[float] = []
    b_times: list[float] = []
    for i in range(rounds):
        d_a = os.path.join(base, "r%d_a" % i)
        d_b = os.path.join(base, "r%d_b" % i)
        os.makedirs(d_a, exist_ok=True)
        os.makedirs(d_b, exist_ok=True)
        tpl_a, daily_a = _prepare(d_a)
        t_a = _run_once(tpl_a, daily_a, export_pdf=False, pdf_path="")
        a_times.append(t_a)
        print("  轮 %d/%d  场景A（追加+重算）      %7.2fs" % (i + 1, rounds, t_a))

        tpl_b, daily_b = _prepare(d_b)
        t_b = _run_once(tpl_b, daily_b, export_pdf=True,
                        pdf_path=os.path.join(d_b, "out.pdf"))
        b_times.append(t_b)
        print("  轮 %d/%d  场景B（追加+重算+PDF）  %7.2fs  ⇒ PDF 段 ≈ %.2fs"
              % (i + 1, rounds, t_b, t_b - t_a))

    med_a = statistics.median(a_times)
    med_b = statistics.median(b_times)
    return {
        "rounds": rounds,
        "append_median": round(med_a, 2),
        "full_median": round(med_b, 2),
        "pdf_median": round(med_b - med_a, 2),
        "append_all": [round(x, 2) for x in a_times],
        "full_all": [round(x, 2) for x in b_times],
        "workdir": base,
        "fixtures": FIXTURES,
    }


def _md(r: dict[str, object]) -> str:
    import platform
    lines = [
        "# 真机性能基准读数（自动生成）",
        "",
        "> 由 `tools/_bench_live.py` 生成，**不要手改数字**。方法：两场景相减法（见脚本 docstring）。",
        "",
        "| 项 | 读数 |",
        "|---|---|",
        "| 轮数 | %s |" % r["rounds"],
        "| 场景A 追加+重算（中位数） | **%ss** |" % r["append_median"],
        "| 场景B 追加+重算+导出PDF（中位数） | **%ss** |" % r["full_median"],
        "| 推算 PDF 段 | **%ss** |" % r["pdf_median"],
        "| 逐轮 A | %s |" % r["append_all"],
        "| 逐轮 B | %s |" % r["full_all"],
        "| 夹具 | `data/_uat_user/`（用户生产对，link_compatible） |",
        "| 主机 | %s / Python %s |" % (platform.node(), platform.python_version()),
        "| 时间 | %s |" % time.strftime("%Y-%m-%d %H:%M"),
        "",
        "## 边界（不可忽略）",
        "",
        "- `config_values` 为空 ⇒ **不含用户参数注入段**；该段由真机套件覆盖，不进本基准。",
        "- 读数只对『本模板 + 本机』可比；模板规模变化后需重测，不得跨项目引用。",
        "- PDF 段是相减推算值，含两次运行的噪声；轮数越多越稳（建议 ≥3）。",
        "",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="真机性能基准（两场景相减法）")
    ap.add_argument("--rounds", type=int, default=3, help="轮数（默认 3，交替跑 A/B）")
    ap.add_argument("--md", default="", help="把读数写成 markdown（如 records/reports/xxx.md）")
    ap.add_argument("--workdir", default="", help="工作目录（默认临时目录；调试时可指定以便留档）")
    args = ap.parse_args(argv)

    print("===== _bench_live（真机 · 独占 WPS）=====")
    try:
        r = bench(args.rounds, args.workdir or None)
    except Exception as exc:
        print("判红：基准跑不起来（%s: %s）" % (type(exc).__name__, exc))
        print("  排查：① WPS 是否空闲（py -3 tools/_verify_wps_idle.py）；"
              "② data/_uat_user/ 是否齐；③ 是否与其它真机用例并行。")
        return 1
    print("  ---- 读数（中位数）----")
    print("  追加+重算        %ss" % r["append_median"])
    print("  追加+重算+PDF    %ss" % r["full_median"])
    print("  推算 PDF 段      %ss" % r["pdf_median"])
    print("  工作目录         %s" % r["workdir"])
    if args.md:
        path = args.md if os.path.isabs(args.md) else os.path.join(ROOT, args.md)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(_md(r))
        print("  已写 %s" % os.path.relpath(path, ROOT))
    print("----- 结果：EXECUTED（真机读数已产出） -----")
    return 0


if __name__ == "__main__":
    sys.exit(main())
