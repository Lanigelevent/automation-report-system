# -*- coding: utf-8 -*-
"""真机路径的**行为快照**（2026-10-17 P2-2 第一阶段）。

为什么需要（要解决的痛点）
--------------------------
`_run`(cc26) / `_run_rounds`(cc24) 是项目里仅剩的两个复杂度热点，动它们必须先有
**快速反馈环**。现状只有真机 E2E 兜底 —— 单次 6 分钟，改一行要等 1 分钟以上才见分晓，
于是"不敢拆"。本文件把那两个函数的**可观测行为**固化成 JSON 快照：
拆分前后各跑一次，秒级就能回答「行为变了没有」。

快照抓什么（都是**语义级**证据，不含时间戳/绝对路径）
----------------------------------------------------
  ① `macroCalls` —— 宏调用**序列**（次数与顺序；逐轮=3 就该正好 3 次）
  ② `saved` —— 汇总表/日报表各自被保存几次
  ③ `result` —— `RunResult` 的语义字段（rounds_done / appended_dates / stop_reason /
     macro_ok / saved_ok / rounds_saved / pdf_exported …）
  ④ `stdout` —— 用户会看到的**关键行**（完成/失败/追加），归一化后比对
  ⑤ `error` —— 异常类型（保存失败场景必须是 PermissionError 而不是被吞掉）

**刻意不做**：单元格级写入流水（`FakeSheet.writes`）。现有 fake 场景用 `MagicMock`
作 workbook，没有单元格面 —— 要拿到它得把 fake 换成 `FakeBook`/`FakeSheet`，
那是**另一个量级**的改造（属 P2-2 第二阶段，已在 TODO 登记）。
现在这套抓不到"写错了值"，但能抓"少跑一轮 / 顺序变了 / 退出铁律破了 / 摘要文案漂了"。

快照怎么更新
------------
**只认显式开关** `UPDATE_SNAPSHOTS=1`：默认模式下快照缺失或不一致一律判红，
绝不"没有就顺手生成"。否则 CI 里一次误跑就会把回归固化成"预期"，回归从此静默通过
（这是本项目反复强调的形态：**没有断言的绿是假绿**）。
"""
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[1]
for _p in (_ROOT, _ROOT / "src", _ROOT / "tests"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

SNAPSHOT_DIR = Path(__file__).resolve().parent / "fixtures" / "run_snapshot"

# RunResult 里**语义级**、可稳定比较的字段（刻意排除路径与时间）
RESULT_KEYS = (
    "mode", "rounds_requested", "rounds_done", "appended_dates", "stop_reason",
    "zero_append", "macro_ok", "saved_ok", "rounds_saved", "watchdog_exit",
    "alert_errors", "pdf_exported", "pdf_failed",
    # 【2026-10-23 · F1/F2/契约】新增的**语义级**字段（纳入快照 ⇒ 快照从此能看见
    # 「天气取没取到」「模板契约满不满足」「老模板宏补丁有没有自动重打」）。
    # ⚠ 刻意**不加** ``template_warnings``：它含**绝对路径**（体检未执行时）⇒
    #    进快照就会随 tmp_path 变而 flaky ⇒ 那正是本仓反复在治的"红的原因与代码无关"。
    "weather_ok", "contract_state", "macro_repatch_done", "macro_repatch_error",
)

# stdout 归一化：绝对路径 → <PATH>，日期 → <DATE>，行首时间戳 → 去掉，墙钟耗时 → <ELAPSED>
_TS = re.compile(r"^\[\d{2}:\d{2}:\d{2}\]\s*")
_DATE = re.compile(r"\b\d{4}-\d{1,2}-\d{1,2}\b")
_WINPATH = re.compile(r"[A-Za-z]:\\[^\s，。）)]+")
# 【2026-10-17 修 · 与 _verify_refactor_equivalence._norm_line 对齐】
# 原先"耗时"行原样入快照（`追加 0.0s | 刷新 0.0s | …`）。当前 35× 余量（阶段实测
# ≤1.4ms vs 0.5ms 舍入边界）所以**还不会 flaky**，但这是结构性风险：
# 它把**墙钟文本**写进了"预期"，一旦 CI 机器慢到舍入进 0.1s，快照就红，
# 而红的原因与代码无关 —— 与刚修过的 `bf61b2b`（前端 waitFor 超时）完全同型。
# 只在含「耗时」的行内归一，避免误伤其它以 s 结尾的数值。
_ELAPSED = re.compile(r"\d+\.\d+s")

# 只保留这些关键词所在的行：用户真正会看、且拆分时最容易被改动的那些
# 【2026-10-23】加「契约」：模板契约的告警与结论行是本轮**新增的用户可见输出**，
#   快照若看不见它们 ⇒ 这条新增行为就没有回归保护。
KEEP = ("宏执行", "追加", "保存", "导出", "失败", "完成", "停止", "轮", "契约")


def _normalize_line(line: str) -> str:
    s = _TS.sub("", line.rstrip("\r\n"))
    s = _DATE.sub("<DATE>", s)
    s = _WINPATH.sub("<PATH>", s)
    if "耗时" in s:
        s = _ELAPSED.sub("<ELAPSED>", s)
    return s.strip()


def _keep_stdout(out: str) -> list[str]:
    lines = (_normalize_line(l) for l in out.splitlines())
    picked = [l for l in lines if l and any(k in l for k in KEEP)]
    # 去重保序（同一句重复出现多次不算新信息，反而让快照对"多跑了一轮"过度敏感）
    seen, uniq = set(), []
    for l in picked:
        if l not in seen:
            seen.add(l)
            uniq.append(l)
    return uniq


def _collect_writes(hooks: Any, case: str) -> list | None:
    """收集本场景的单元格写入流水；非 grid 场景返回 None（表示"本场景不采集"）。

    每行 `[sheet, row, col, value]` —— **位置是核心证据**（写到哪一格），
    值只做日期/路径归一化（否则 tmp_path 一变就全红）。
    """
    if case != "rounds1_grid":
        return None
    book = getattr(hooks, "wb", None)
    sheets = getattr(book, "_sheets", None)
    if sheets is None:
        return None
    out: list[list[Any]] = []
    for sheet in sheets:
        for row, col, value in sheet.writes:
            if isinstance(value, str):
                value = _DATE.sub("<DATE>", value)
                value = _WINPATH.sub("<PATH>", value)
            out.append([sheet.Name, row, col, value])
    return out


def capture(case: str, tmp_path: Path) -> dict:
    """跑一个场景并返回归一化后的观测（**不改任何全局状态**）。"""
    # 延迟导入：本模块也给非测试调用方用，导入 test_run_core_fake 会连带加载
    # 它依赖的整条 core 链路（纯 CPU，但没必要在只读快照时付这个成本）
    from test_run_core_fake import FakeHooks, _make_files, _run_quiet_res

    tpl, daily = _make_files(tmp_path)

    if case == "rounds3":
        kw = dict(template_path=tpl, macro="MF_AppendNextDateColumn",
                  config_values={}, sheet_values={}, config_label_map={},
                  daily_path=daily, export_pdf=True, rounds=3,
                  pdf_mode="com", recalc_mode="full")
        hooks = FakeHooks()
    elif case == "single":
        kw = dict(template_path=tpl, macro="MF_AppendNextDateColumn",
                  config_values={}, sheet_values={}, config_label_map={},
                  daily_path=None, export_pdf=False, rounds=1,
                  pdf_mode="com", recalc_mode="full")
        hooks = FakeHooks()
    elif case == "rounds1_grid":
        # 2026-10-17 P2-2 第二阶段（TODO R7）：唯一会**真的写单元格**的场景。
        # 其余场景的 fake 模板只是 PK 占位，`_sync_config` 匹配不到任何键、一个格子都不写，
        # 所以它们的 writes 恒为 None（不是空数组 —— 空数组会被误读成"已覆盖"）。
        from _fake_book import make_book
        kw = dict(template_path=tpl, macro="MF_AppendNextDateColumn",
                  config_values={"SILENT_MODE": "1", "GEN_PERIODS": "4"},
                  sheet_values={}, config_label_map={},
                  daily_path=None, export_pdf=False, rounds=1,
                  pdf_mode="com", recalc_mode="full")
        hooks = FakeHooks()
        grid_book = make_book()
        hooks.wb = grid_book
    elif case == "save_fail":
        kw = dict(template_path=tpl, macro="MF_AppendNextDateColumn",
                  config_values={}, sheet_values={}, config_label_map={},
                  daily_path=None, export_pdf=False, rounds=1,
                  pdf_mode="com", recalc_mode="full")
        hooks = FakeHooks(save_error=PermissionError("模拟保存失败（文件被占用）"))
    else:
        raise AssertionError("未知场景：%r" % case)

    err, hooks, out, res = _run_quiet_res(**kw, hooks=hooks)
    return {
        "case": case,
        "error": type(err).__name__ if err is not None else None,
        "macroCalls": list(hooks.macro_calls),
        "saved": dict(hooks.saved),
        "pdfExports": len(hooks.pdf_exports),
        "directOpens": len(hooks.direct_open_calls),
        "startAppCalls": hooks.start_app_calls,
        "result": ({k: getattr(res, k, None) for k in RESULT_KEYS}
                   if res is not None else None),
        "stdout": _keep_stdout(out),
        # 单元格写入流水：只有 rounds1_grid 场景有（其余场景的夹具不写单元格）。
        # 值为 None = 本场景不采集；[] = 采集了但确实没写 —— 两者含义不同，不能混。
        "writes": _collect_writes(hooks, case),
        # ⚠ 这里**刻意没有** writes（单元格写入流水）。2026-10-17 实测：现有 fake 场景
        # 的模板只是 `PK` 占位，`_sync_config` 从 MagicMock 读到的值全是
        # MagicMock、匹配不到任何模板键 ⇒ **一个格子都不写**。塞一个空数组进来会让人
        # 以为"写入已被覆盖"，比不写更危险。代理本身已就绪且有单测
        # （`tests/test_recording_proxy.py` 7 条），要接入需先重建夹具，见 TODO R7。
    }


def snapshot_path(case: str) -> Path:
    return SNAPSHOT_DIR / ("%s.json" % case)


def load(case: str) -> dict | None:
    p = snapshot_path(case)
    if not p.is_file():
        return None
    return json.loads(p.read_text(encoding="utf-8"))


def save(case: str, data: dict) -> Path:
    SNAPSHOT_DIR.mkdir(parents=True, exist_ok=True)
    p = snapshot_path(case)
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
                 encoding="utf-8")
    return p


def updating() -> bool:
    """是否处于显式更新模式（**只有** UPDATE_SNAPSHOTS=1 才算）。"""
    return os.environ.get("UPDATE_SNAPSHOTS") == "1"


def diff(expected: dict, actual: dict) -> str:
    """逐键比对，返回**可直接阅读**的差异说明（空串 = 一致）。"""
    problems = []
    for key in sorted(set(expected) | set(actual)):
        e, a = expected.get(key, "<缺失>"), actual.get(key, "<缺失>")
        if e != a:
            problems.append("  · %s\n      快照: %r\n      实际: %r" % (key, e, a))
    return "\n".join(problems)
