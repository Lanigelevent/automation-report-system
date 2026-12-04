# -*- coding: utf-8 -*-
"""把软件算好的天气行**写回**「天气查询」表（A-29② 的写侧，2026-11-07 §249 立项）。

这块只干两件事：① 按表头把 `{表头: 串}` 映射成"第几列写什么"；② 把那张计划交给 COM 落盘。
**取数不在这里**（单源在 `tools/_verify_weather_upstream.py`，搬进 `src/` 是另一轮，见 TODO A-29②）。

四条不写就会出事的口径
----------------------
1. **日期那一列永远不写**。宏按「天气表第 2 行日期格当时求到的值」去取数，而那一格在真实模板里
   是一条公式链（``B2 → 垂直位移!MU1 → =NJ2 → =NI2+1``）。直写它会把链**永久改成常量**
   —— 普查 316 份里已有 25 份是这么变成常量的化石（`weather_align.py` 模块 docstring 与陷阱 **A30**）。
   接管之后取数日期仍由 `weather_align.align_weather_date` 管，本模块只碰数值格。
2. **交出去的是串，不是"算好的值"**：与 §247/§248 同一条 —— 百分比那两格必须交 ``88%`` 让 WPS 自己解析，
   Python 里先 `/100` 会丢掉 `0%` 格式（陷阱 **A29** 同族：不报错，只有读回来才看得见）。
   ⇒ 所以本模块只接 `dict[str, str]`，**不**接 float。
3. **只写表头认得出的列**：认不出 ⇒ 进 `skipped` 并给出原因，绝不"按位置猜一列"。
4. **覆盖前把原值抄进返回值**：接管就是把宏写的那一行盖掉（宏在 `ENABLE_*=False` 时写 `N/A`），
   所以每张被盖的格子都留下 `before` 值与（若是公式）`before_formula` ⇒ 出问题时可还原、可审计。

与宏的顺序关系（接线时务必守住）
--------------------------------
`apply_after_macro`（对齐取数日期）⇒ **本模块** ⇒ `sync_weather_row`（回写到用户实际在用的那张）
⇒ 日报表联动刷新。写早了会被对齐覆盖，写晚了日报表已经把 `N/A` 取走。
"""
from __future__ import annotations

from typing import Any

from monitor_tool.core.weather_sync import _com_row, _find_weather_sheet

#: 天气表里**不许**本模块写的列（见模块 docstring 第 1 条）。
PROTECTED_HEADERS = ("日期", "城市")


def map_plan(headers: list[Any], texts: dict[str, str]) -> tuple[list[tuple[int, str, str]], list[str]]:
    """表头 + ``{表头: 串}`` ⇒ ``([(列号, 表头, 要写的串)], [跳过原因])``（**纯函数**，不需要 COM）。

    列号从 1 起（COM 的 `Cells(row, col)` 口径）。表头里找不到 ⇒ 记进 `skipped`，不猜位置。
    """
    plan: list[tuple[int, str, str]] = []
    skipped: list[str] = []
    name_to_col: dict[str, int] = {}
    for i, h in enumerate(headers, start=1):
        name = str(h).strip() if h is not None else ""
        if name and name not in name_to_col:      # 重名表头取第一列（与宏一致：按名索引）
            name_to_col[name] = i
    for header, text in texts.items():
        if header in PROTECTED_HEADERS:
            skipped.append("「%s」受保护（%s）⇒ 不写" % (header, "取数日期由 weather_align 管" if header == "日期" else "它是输入不是产出"))
            continue
        col = name_to_col.get(header)
        if col is None:
            skipped.append("表头里没有「%s」这一列 ⇒ 不写（不猜位置）" % header)
            continue
        plan.append((col, header, text))
    return plan, skipped


def plan_write(ctx: Any, texts: dict[str, str], *, row_no: int = 2) -> dict[str, Any]:
    """认出天气表并算出「第 row_no 行要写哪些格」+ **被盖掉的现值**（覆盖前抄下来）。

    :return: ``{"ok", "sheet", "row", "plan":[{col,header,value,before,before_formula}],
                "skipped":[...], "reason"}`` —— 任何不写的分支都必须带 `reason`（不许静默）。
    """
    out: dict[str, Any] = {"ok": False, "sheet": "", "row": row_no, "plan": [],
                           "skipped": [], "reason": ""}
    found = _find_weather_sheet(ctx)
    if not found:
        out["reason"] = "工作簿里没有天气表（按内容指纹认不出）⇒ 本轮不接管"
        return out
    name, ws, ncol = found
    out["sheet"] = name
    headers = _com_row(ws, 1, min(ncol, 60))
    if not headers:
        out["reason"] = "天气表「%s」第 1 行读不出来 ⇒ 不猜列号" % name
        return out
    pairs, skipped = map_plan(headers, texts)
    out["skipped"].extend(skipped)
    if not pairs:
        out["reason"] = "没有任何一列对得上表头 ⇒ 一格不写（宁可整轮不接管，也不按位置猜）"
        return out
    items = []
    for col, header, text in pairs:
        before: Any = None
        before_formula = ""
        try:
            cell = ws.Cells(row_no, col)
            before = getattr(cell, "Value2", None)
            f = str(getattr(cell, "Formula", "") or "").strip()
            before_formula = f if f.startswith("=") else ""
        except Exception as exc:  # noqa: BLE001 - 取证读失败不挡写（与 set_weather_date 同一口径）
            out["skipped"].append("读「%s」第 2 行原值失败：%r" % (header, exc))
        items.append({"col": col, "header": header, "value": text,
                      "before": before, "before_formula": before_formula})
    out["plan"] = items
    out["ok"] = True
    return out


def apply_write(ctx: Any, plan: dict[str, Any], *, say: Any = None, log: Any = None) -> dict[str, Any]:
    """把 `plan_write` 的结果交给 COM 落盘（**只交串**），并回报写了几格 / 毁了几个公式。

    :return: ``{"written", "skipped", "overwrote_formulas":[...], "reason"}``
    """
    res: dict[str, Any] = {"written": 0, "skipped": [], "overwrote_formulas": [], "reason": ""}
    if not plan.get("ok"):
        res["reason"] = str(plan.get("reason") or "没有可写的计划")
        return res
    found = _find_weather_sheet(ctx)
    if not found:
        res["reason"] = "落盘时再认一次天气表失败了 ⇒ 一格不写"
        return res
    _name, ws, _ncol = found
    row_no = int(plan.get("row") or 2)
    for item in plan.get("plan") or []:
        try:
            ws.Cells(row_no, int(item["col"])).Value = item["value"]
            res["written"] += 1
            if item.get("before_formula"):
                res["overwrote_formulas"].append("%s!行%d列%d 原=%s"
                                                 % (plan.get("sheet"), row_no, item["col"],
                                                    item["before_formula"]))
        except Exception as exc:  # noqa: BLE001 - 单格失败不中断（宏也是逐格写），但必须说出来
            res["skipped"].append("写「%s」失败：%r" % (item["header"], exc))
    if say is not None and res["written"]:
        try:
            say("天气行已由软件侧覆盖：「%s」第 %d 行 %d 格。" % (plan.get("sheet"), row_no, res["written"]))
        except Exception:  # noqa: BLE001 - 提示通道失败不影响判定
            pass
    if log is not None:
        for line in res["skipped"]:
            try:
                log("! 天气接管：%s\n" % line)
            except Exception:  # noqa: BLE001
                pass
    return res
