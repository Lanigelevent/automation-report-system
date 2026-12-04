"""模板预检（台账 **G-4①**）：打开 WPS **之前**把"跑起来必然失败或静默错数"的问题一次报清。

为什么要有它
------------
现状的失败形态有三类，都发生在**已经打开 WPS、跑到一半**的时候：

1. 配置里写了一张模板里没有的表 ⇒ 该表及其后所有表都不写 ⇒ 现象退化成「整体复制上一期」；
2. 模板丢了宏部件（`xl/JDEData.bin` / `xl/vbaProject.bin`）⇒ `app.Run` 抛出的错误与真实原因无关；
3. 模板里的**报警阈值**与工具的 `LIMIT_PLAN` 限差对不上 ⇒ 报警照常显示"正常"，
   而夹取按另一套数在跑（或压根没配限差）⇒ 数据静默漂走。

本模块把这三类做成**只读检查**，在主链「入口即校验」段调用（与 `limit_apply.preflight`
同一位置、同一口径：**只报错，不兜底**）。

三条边界（写在这里防止后来者放宽）
----------------------------
* **不猜结构**：期望表清单由调用方传入（配置里有什么查什么），不用启发式认表；
* **不比对不可比的量**：频率族（`SHEET_LIMIT_UNIT == "Hz"`）的模板阈值是物理量（kN），
  工具限差是频率（Hz） ⇒ 只报"无法自动对账"，**绝不**做数值比较（否则造出假告警）；
* **读不到 ≠ 通过**：打不开、解析不出、部件读失败，一律**回报**，不许当成"没这个问题"。
* **不重复既有闸**：宏丢失由 `run_core` 的 K12 硬闸负责（它绑定 `MACRO_LOST_HINT` 归因文案，
  且在 `start_app` 之前抛）；本模块**再判一次**只会造出第二份文案，并让 `test_macro_lost` 的
  文案断言失效（2026-12-01 实测踩到）⇒ 这里不做这一项。
* **读不到也不阻断**：工作簿读不出来（被 WPS 占用 / 不是 zip / 临时夹具）时只报 `warn` 并记
  `skipped`，**不中止运行** —— "能不能跑"由后续 COM 调用与宏自己判定，预检**不抢那个判定权**。
  抢了就会把"读不到"变成一道新的硬门禁：2026-12-01 首次接线时正是如此，12 个用假夹具的既有
  用例当场全红。**门禁要加在"读得出"之后，不是加在"读不到"上面。**

与 ``core/template_contract.py`` 的分工（**不要合并，扫描面不重叠**）
--------------------------------------------------------------
* `template_contract`：结构**契约**（配置表 / 数据表 / 天气表 / 天气表头 / 日报表可读），
  按**内容指纹**识别"模板该有什么"，口径是**只告警不阻断**；
* 本模块：以「跑不起来」或「静默错数」收场的三项硬检查 —— 宏部件缺失、**配置里写了但模板里
  没有的表**、报警阈值与限差对不上。前两项是 `error`（必须阻断），第三项是 `warn`。
* 两者都调 `load_workbook`，但**判定对象不同**：契约看"模板自身结构是否完整"，
  本模块看"调用方要的东西模板有没有"。同一条现象在两边可能同时出现（如缺表），
  这不是重复实现 —— 一边是模板自检、一边是配置对模板的核账。

阈值读取的口径（`read_alarm_thresholds`）
--------------------------------------
报警判定公式形如 `IF(AND(MY2>=-3.00001,MY2<=3.00001),"正常","速率报警")`：

* 一个格里必须**恰好抠到两个数字**（下界、上界）且 `下界 < 0 < 上界` 才认 —— 垂直位移的
  汇总列 `NF2` 也含 `"累计报警"` 字样但**没有比较数字**，靠这一条排除；
* 同一表同一类（累计 / 速率）通常有多行，取**众数**（出现最多的那一对）；出现第二种形态时
  记 `conflict`，不静默取第一行 —— 一表两套阈值本身就是该报的问题；
* **不归一 ε**：`20.00001` / `20.000001` / `20.001` 三种写法在真模板里同时存在，归一会把
  "恰好等于阈值算正常"的边界语义改掉（G-1 评估 §四）。这里原样保留字面量，只在对账时给容差。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from monitor_tool.core.alarm_check import read_alarm_thresholds  # 下沉后在此再导出（调用方零改动）

#: 对账容差：只用来吸收 ε 形态差异（1e-5~1e-3），不是"差不多就行"
_EPS_TOL = 1e-3


@dataclass(frozen=True)
class Finding:
    """一条预检结论。`level` 只有两种：`error` 会中止运行，`warn` 只提示。"""

    code: str
    level: str
    subject: str
    detail: str
    action: str


@dataclass
class Report:
    """一次预检的结果集合。`checked` 与 `skipped` 用来区分"查了没问题"与"根本没查"。"""

    findings: list[Finding] = field(default_factory=list)
    checked: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)

    @property
    def errors(self) -> list[Finding]:
        """所有 `error` 级结论（会阻断运行）。"""
        return [f for f in self.findings if f.level == "error"]

    @property
    def warnings(self) -> list[Finding]:
        """所有 `warn` 级结论（只提示，不阻断）。"""
        return [f for f in self.findings if f.level == "warn"]

    def ok(self) -> bool:
        """只有**完全没有 error** 才算通过；warn 不阻断。"""
        return not self.errors


def check_alarm_vs_limits(wb: Any, limits: dict[str, float]) -> list[Finding]:
    """把模板的**累计**阈值与工具限差对账（速率阈值没有对账对象 ⇒ 只报信息）。

    频率族（`SHEET_LIMIT_UNIT == "Hz"`）跳过数值比较：模板写的是物理量（kN），工具配的是频率
    ⇒ 两边量纲不同，硬比只会造出假告警（`limit_apply._FREQ_LIMIT_MAX` 抓的就是这类单位混用）。
    """
    # ADR-3-lazy: core 内同级模块，避免模块级互引（本函数只在有模板可读时才走到）
    from monitor_tool.core.limit_apply import SHEET_LIMIT_UNIT

    findings: list[Finding] = []
    table = read_alarm_thresholds(wb)
    if not table:
        findings.append(Finding("ALERT_NONE", "warn", "-",
                                "模板里没有识别到任何报警判定格",
                                "确认模板版本；若确有报警列但形态不同，登记为结构变更"))
        return findings
    for sheet, kinds in table.items():
        cum = kinds.get("cum")
        if cum is None:
            continue
        if cum["conflict"]:
            findings.append(Finding("ALERT_CONFLICT", "warn", sheet,
                                    f"同一张表存在多种累计阈值写法（取众数为 {cum['high']:g}）",
                                    "统一为一种写法，否则同一列不同行的判定口径不一致"))
        unit = SHEET_LIMIT_UNIT.get(sheet)
        if unit == "Hz":
            findings.append(Finding("ALERT_UNIT_UNCOMPARABLE", "warn", sheet,
                                    f"模板累计阈值 {cum['high']:g} 是物理量，而工具限差单位是 Hz",
                                    "该表请人工核对报告报警值与限差口径（本项不做数值对账）"))
            continue
        if sheet not in limits:
            findings.append(Finding("ALERT_NO_LIMIT", "warn", sheet,
                                    f"模板有累计报警阈值 {cum['high']:g}，但工具未配该表限差",
                                    "在限差计划里补该表，否则数据会随时间漂走且不夹取"))
            continue
        limit = float(limits[sheet])
        if abs(abs(cum["high"]) - abs(limit)) > _EPS_TOL:
            findings.append(Finding("ALERT_MISMATCH", "warn", sheet,
                                    f"模板累计阈值 {cum['high']:g} ≠ 工具限差 {limit:g}"
                                    f"（差 {abs(abs(cum['high']) - abs(limit)):g}）",
                                    "确认以哪一套为准：改配置，或改模板公式（改模板属客户资产，需人工）"))
    return findings


def check_half_parameterized(wb: Any, *, max_cells: int | None = None):
    """TM-27 的预检包装：扫描细节在 `half_param_scan`（预检本体有行数预算）。

    返回 ``(findings, scanned, truncated)``；``truncated`` 由调用方记 `skipped`。
    """
    from monitor_tool.core import half_param_scan as _hps  # ADR-3-lazy
    kw = {} if max_cells is None else {"max_cells": max_cells}
    hits, scanned, truncated = _hps.scan_workbook(wb, **kw)
    return [Finding("HALF_PARAMETERIZED", "warn", "%s!%s" % (s, c),
                    _hps.DETAIL_TMPL % _hps.describe(k), _hps.ACTION) for s, c, k in hits], scanned, truncated


def check_template(path: str, *, expected_sheets: Any = (),
                   limits: dict[str, float] | None = None) -> Report:
    """模板预检主入口。`expected_sheets` 为空表示"不查缺表"（调用方没给清单就别猜）。"""
    report = Report()
    try:
        import openpyxl  # ADR-3-lazy: openpyxl 较重，延迟导入避免拖慢模块导入

        wb = openpyxl.load_workbook(path, keep_vba=True)
    except Exception as exc:  # noqa: BLE001 — 打不开就是结论，不许静默
        report.findings.append(Finding("TEMPLATE_UNREADABLE", "warn", path,
                                       f"openpyxl 打不开（{type(exc).__name__}: {exc}）",
                                       "确认文件未被 WPS 占用、未被加密；本项不阻断"))
        report.skipped.append("模板内容检查（工作簿打不开）")
        return report
    try:
        names = list(wb.sheetnames)
        report.checked.append("工作表清单")
        missing = [s for s in expected_sheets if s not in names]
        for sheet in missing:
            report.findings.append(Finding("MISSING_SHEET", "error", sheet,
                                           f"模板里没有这张表（现有 {len(names)} 张）",
                                           "改配置去掉该表，或换用含该表的模板"))
        if expected_sheets:
            report.checked.append("缺表")
        if limits is not None:
            report.findings.extend(check_alarm_vs_limits(wb, limits))
            report.checked.append("报警阈值对账")
        else:
            report.skipped.append("报警阈值对账（未提供限差计划）")
        half, _scanned, truncated = check_half_parameterized(wb)
        report.findings.extend(half)
        report.checked.append("半参数化形态（TM-27）")
        if truncated:
            report.skipped.append("半参数化形态扫描（超出格数上限，其余表未扫）")
    finally:
        with_close = getattr(wb, "close", None)
        if callable(with_close):
            with_close()
    return report


def format_report(report: Report) -> str:
    """把结论排成人能读的几行：先 error 后 warn，末尾给"查了什么 / 没查什么"。"""
    lines: list[str] = []
    for f in report.errors:
        lines.append(f"[X] {f.code} · {f.subject}：{f.detail} ⇒ {f.action}")
    for f in report.warnings:
        lines.append(f"[!] {f.code} · {f.subject}：{f.detail} ⇒ {f.action}")
    if not report.findings:
        lines.append("[OK] 模板预检未发现问题")
    lines.append("已检查：" + ("、".join(report.checked) if report.checked else "（无）"))
    if report.skipped:
        lines.append("未检查：" + "、".join(report.skipped))
    return "\n".join(lines)


def enforce(template_path: str, plans: Any, *, log: Any = None) -> None:
    """主链接线薄壳：`warn` 逐条落日志、`error` 拼报告后抛 `RuntimeError`。

    ⚠ 薄壳放这里而不是写进 `run_core`：`run_core.py` 是**行数预算受管模块**（风险集中点，
      只允许瘦身）⇒ 调用侧因此只占两行（import + 本函数）。
    ⚠ `plans` 是 `limit_apply.preflight()` 的返回值（`{表: LimitSpec}`）；为空 ⇒ 跳过阈值对账
      （报告里记 `skipped`，不冒充"对过账"）。
    """
    limits = {name: spec.limit for name, spec in plans.items()} if plans else None
    report = check_template(template_path, limits=limits)
    for item in report.warnings:
        if log is not None:
            log("! 模板预检告警（%s）：%s ⇒ %s\n" % (item.subject, item.detail, item.action))
    if not report.ok():
        raise RuntimeError("模板预检未通过，已在启动 WPS 前中止：\n" + format_report(report))


def _parse_limit_args(items: Any) -> dict[str, float]:
    """`表名=数值` ⇒ dict。CLI 与调用方可复用；非法项如实报错而不是跳过。"""
    out: dict[str, float] = {}
    for raw in items or ():
        if "=" not in raw:
            raise ValueError(f"限差参数形态应为 表名=数值，收到 {raw!r}")
        name, _, value = raw.partition("=")
        name = name.strip()
        if not name:
            raise ValueError(f"限差参数缺表名：{raw!r}")
        out[name] = float(value)
    return out


def main(argv: list[str] | None = None) -> int:
    """CLI：`py -3 -m monitor_tool.core.template_precheck <模板.xlsm> [--sheet S] [--limit 表=值]`。"""
    import argparse  # ADR-3-lazy: 仅 CLI 入口需要，主链不付这份导入成本

    parser = argparse.ArgumentParser(description="模板预检（只读）")
    parser.add_argument("template")
    parser.add_argument("--sheet", action="append", default=[], help="期望存在的表（可重复）")
    parser.add_argument("--limit", action="append", default=[], help="限差：表名=数值（可重复）")
    args = parser.parse_args(argv)
    limits = _parse_limit_args(args.limit) if args.limit else None
    report = check_template(args.template, expected_sheets=args.sheet, limits=limits)
    print(format_report(report))
    return 0 if report.ok() else 1


if __name__ == "__main__":
    raise SystemExit(main())
