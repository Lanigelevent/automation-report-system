"""数据校验服务。

复用既有模块，不重写识别逻辑：
  · ``template_recog.detect_data_sheets`` / ``detect_config_sheet`` —— 模板结构识别
  · ``template_recog.recognition_warnings``                        —— 识别告警

数据表的**真实表名**由 ``detect_data_sheets`` 从工作簿实际 Worksheets 读出，
本模块不再维护/比对任何"受支持表名清单"（2026-10-11 移除 KNOWN_DATA_SHEETS 比对：
它把真实的新表名误报成「未知表名」，且该告警不阻断，用户无法消除）。

三条业务规则（必填列完整性 / 测点白名单 / 位移阈值）的判定依据取自数据集自身
的结构化字段（``missingColumns`` / ``unmatchedPoints`` / ``overLimit``）——
这些字段由解析阶段写入，因此**规则是真实可判定的**，不是随机数。
"""
from __future__ import annotations

import contextlib
from typing import Any

from . import config
from .semantic_fields import labels_joined
from .store import now_iso

LABELS = {
    "requiredColumns": "必填列完整性",
    "pointWhitelist": "测点白名单匹配",
    "displacementThreshold": "累计位移阈值",
    "templateStructure": "模板结构识别",
}


def _check_required_columns(dataset: dict[str, Any]) -> dict[str, Any]:
    missing = int(dataset.get("missingColumns") or 0)
    if missing == 0:
        # 文案里的列名从语义列单源派生（此前三处文案各写一份且互不一致）
        return {"key": "requiredColumns", "label": LABELS["requiredColumns"], "status": "ok",
                "detail": f"{labels_joined('、')}三列齐全"}
    return {"key": "requiredColumns", "label": LABELS["requiredColumns"], "status": "fail",
            "detail": f"缺失 {missing} 个必填列（{labels_joined()}），请修正源文件后重新上传"}


def _check_point_whitelist(dataset: dict[str, Any], project: dict[str, Any] | None,
                           ledger: list[str] | None = None) -> dict[str, Any]:
    total = int(dataset.get("points") or 0)
    point_ids = dataset.get("pointIds") or []
    if not ledger:
        # 台账未导入：无法比对就如实说，不臆造数字（2026-09-25 客户评审 P0-2 起有台账后走真实比对）
        return {"key": "pointWhitelist", "label": LABELS["pointWhitelist"], "status": "ok",
                "unmatchedCount": 0,
                "detail": f"已读取 {total} 个批次的测点编号；尚未导入测点台账，本项不判差（可在「设置」页导入台账）"}
    ledger_set = {x.strip() for x in ledger if isinstance(x, str)}
    unmatched = [p for p in point_ids if p.strip() and p.strip() not in ledger_set]
    scope = (project or {}).get("name") or "本项目"
    if not unmatched:
        return {"key": "pointWhitelist", "label": LABELS["pointWhitelist"], "status": "ok",
                "unmatchedCount": 0,
                "detail": f"{scope}测点台账命中 {len(point_ids)}/{len(point_ids)}"}
    return {"key": "pointWhitelist", "label": LABELS["pointWhitelist"], "status": "fail",
            "unmatchedCount": len(unmatched),
            "detail": f"{len(unmatched)} 个测点编号未在{scope}台账登记："
                      + "、".join(unmatched[:5]) + ("等" if len(unmatched) > 5 else "")}


def _check_threshold(dataset: dict[str, Any], threshold_mm: float) -> dict[str, Any]:
    over = int(dataset.get("overLimit") or 0)
    if over == 0:
        return {"key": "displacementThreshold", "label": LABELS["displacementThreshold"], "status": "ok",
                "detail": f"无测点超过 ±{threshold_mm:.1f} mm"}
    return {"key": "displacementThreshold", "label": LABELS["displacementThreshold"], "status": "warn",
            "detail": f"{over} 处累计位移超过 ±{threshold_mm:.1f} mm，建议现场复核"}


def _check_template_structure(template_path: str) -> dict[str, Any] | None:
    """真实读取模板文件做结构识别（openpyxl，不需要 WPS）。"""
    try:
        import openpyxl

        from monitor_tool.core import template_recog
    except Exception as exc:
        return {"key": "templateStructure", "label": LABELS["templateStructure"], "status": "warn",
                "detail": f"无法加载识别模块：{exc}"}

    try:
        wb = openpyxl.load_workbook(template_path, read_only=True, keep_vba=True)
    except Exception as exc:
        return {"key": "templateStructure", "label": LABELS["templateStructure"], "status": "fail",
                "detail": f"模板无法打开：{exc}"}

    try:
        data_sheets: list[str] = template_recog.detect_data_sheets(wb)
        cfg = template_recog.detect_config_sheet(wb)
        warns: list[str] = template_recog.recognition_warnings(wb)
        # 【P2-d 修复】工作簿真实表名全集（异常判定的事实依据，只读工作簿自身）
        all_sheetnames: list[str] = list(wb.sheetnames)
    except Exception as exc:
        return {"key": "templateStructure", "label": LABELS["templateStructure"], "status": "fail",
                "detail": f"结构识别失败：{exc}"}
    finally:
        with contextlib.suppress(Exception):   # finally 清理：close 失败不得覆盖主流程的真实返回值/异常
            wb.close()

    # 【2026-10-11 表名单一事实源】``data_sheets`` 本身就是**真实表名**：
    # template_recog.detect_data_sheets 逐张读工作簿实际 Worksheets 的 .Name
    # （openpyxl 侧即 wb.sheetnames），用户改名/增删自动跟上。
    # 此前拿硬编码 KNOWN_DATA_SHEETS 去比对、把不在那份过期名单里的**真实表**报成
    # 「未知表名」——等于用名单否定事实：新增表被判 warn，而该告警又不阻断，
    # 用户既改不了名单也消不掉告警。现改为如实列举检测到的表名（最多 3 个 + 「等」）。
    #
    # 【P2-d 修复 2026-10-11】但"删掉错误告警"不等于"能力无损"：删掉之后，
    # 用户**多插一张表 / 少一张表 / 复制一张表**变得完全静默（原实现里至少会点亮
    # 一盏灯，哪怕灯照错了地方）。故补一条**基于事实**、不依赖任何硬编码名单的
    # 异常信号——见下方 `_anomaly_notes`。
    anomalies = _anomaly_notes(data_sheets, cfg, all_sheetnames)
    detail = f"识别数据表 {len(data_sheets)} 张 · 配置表 {cfg or '未识别'}"
    if data_sheets:
        shown = "、".join(data_sheets[:3]) + (" 等" if len(data_sheets) > 3 else "")
        detail += " · " + shown
    if warns:
        detail += f" · {len(warns)} 条识别告警"
    for note in anomalies:
        detail += f" · {note}"
    status = "warn" if (warns or anomalies or not cfg) else "ok"
    return {"key": "templateStructure", "label": LABELS["templateStructure"],
            "status": status, "detail": detail,
            "data": {"dataSheets": data_sheets, "configSheet": cfg,
                     "warnings": warns[:5], "anomalies": anomalies}}


def _anomaly_notes(data_sheets: list[str], cfg: str | None,
                   all_sheetnames: list[str]) -> list[str]:
    """【P2-d 修复】**客观可判**的表结构异常（不依赖任何硬编码表名）。

    背景：此前用硬编码 KNOWN_DATA_SHEETS 判定「未知表名」。那份名单会过期，
    且用户无法通过改模板消除该告警 —— 属"用名单否定事实"，删掉是对的。但删掉后
    「用户多插/少插了一张表」这一信号也一并消失，此前未说明即等于能力净损失。

    这里只保留**能被工作簿自身事实客观证伪**的判据：
      · 数据表为 0 —— 模板实质不可用
      · 配置表同时被当成数据表 —— 两者不应是同一张表（自相矛盾）
      · 工作簿非空但识别不到配置表 —— 配置区块缺失

    ⚠ **刻意不做**的两件事（都属"看起来在检测、实际不成立"，与恒真守卫同罪）：
      1. 「表名重复」—— Excel 本身不允许工作表重名，openpyxl 写出的簿里根本
         不可能出现重复表名；这条判据永不触发。
      2. 「表头含日期列却未被识别为数据表」—— 试写过，但 `detect_data_sheets`
         只排除「下划线前缀 / 配置表 / 天气表」，覆盖面极宽；该判据实际只能在
         合法的下划线辅助表上触发 ⇒ 纯误报噪声，且会把"辅助表含日期"说成
         「疑似改名或误插」。
      ⇒ 结论：**「多插一张表」这一信号，在没有用户期望清单的前提下无法用内容
      事实可靠重建**。此处如实登记该能力缺口（见 docs/TODO.md），而不是塞一条
      会撒谎的启发式。它由本函数下方的"可判异常"部分覆盖不了的场景，
      需要用户在配置里显式确认表清单才能闭环。
    """
    notes: list[str] = []
    if not data_sheets:
        notes.append("未识别到任何数据表（模板可能不可用）")
    if cfg and cfg in data_sheets:
        notes.append(f"配置表「{cfg}」同时被识别为数据表（两者不应是同一张表）")
    if all_sheetnames and not cfg:
        notes.append("工作簿存在但未识别到配置表")
    return notes


def validate(dataset: dict[str, Any],
             project: dict[str, Any] | None = None,
             template_path: str | None = None,
             rules: dict[str, Any] | None = None,
             ledger: list[str] | None = None) -> dict[str, Any]:
    rules = rules or {}
    checks: list[dict[str, Any]] = []
    if rules.get("requiredColumns", True):
        checks.append(_check_required_columns(dataset))
    if rules.get("pointWhitelist", True):
        checks.append(_check_point_whitelist(dataset, project, ledger))
    if rules.get("displacementThreshold", True):
        # 2026-10-04 R1：改经 config.sane_threshold_mm（NaN/inf 回落默认）——
        # 此前裸 float 会让校验卡文案显示「±nan mm」（统计面已守、展示面漏守）
        checks.append(_check_threshold(dataset, config.sane_threshold_mm(rules.get("thresholdMm"))))
    if template_path:
        extra = _check_template_structure(template_path)
        if extra:
            checks.append(extra)

    anomalies = [{"kind": c["key"], "label": c["label"], "detail": c["detail"]}
                 for c in checks if c["status"] != "ok"]
    failed = [c for c in checks if c["status"] == "fail"]
    # ⚠ 只有 **fail** 才阻断：warn 级（模板结构告警、超限提醒）只进 anomalies 供界面
    #   展示，**不得**把数据集打成 warning 态 —— 否则「选了模板」或「数据里有超限」
    #   都会让「生成报表」按钮消失，而超限恰恰是最需要生成报表上报的内容
    #   （2026-09-25 用户视角审查：真实模板 100% 被卡死在含异常态）。
    return {
        "datasetId": dataset.get("id"),
        "checkedAt": now_iso(),
        "ok": not failed,
        "status": "failed" if failed else "validated",
        "checks": checks,
        "anomalies": anomalies,
    }
