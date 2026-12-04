# -*- coding: utf-8 -*-
"""运行参数归一（**领域逻辑**，不依赖 Flask / request）。

【2026-10-30 · W2-3 · §144 服务层正式化】从 ``api/common.py`` **纯搬移**：
「把前端传来的运行参数按契约归一」本来就是领域能力，与服务层（``app/services/``）
同层；留在 ``api/common.py`` 会让服务层只能反向 import API 层（分层倒置）。

⇒ 本模块是 ``_clean_run_params`` / ``_clean_random_params`` 与
``BadRandomParams`` 的**唯一真源**；``api/common.py`` 只做同名再导出
（外部引用零改动，含 ``app.api.common._clean_run_params`` 的导入方式）。

⚠ **monkeypatch 接缝随之搬到本模块**：判别力自检（契约测试
``test_notes_...`` 那组）按 ``app.params._clean_random_params`` 打桩；
``_clean_run_params`` 与本模块内同名函数**同处一模块** ⇒ 打桩仍然生效。
（这正是没有把两者拆到两个文件的原因。）
"""
from __future__ import annotations

import math
from typing import Any

from monitor_tool.core import run_params
from monitor_tool.core.constants import _KIND_PARAMS
from monitor_tool.core.random_inject import coerce_param_input

# --------------------------------------------------------------------------- #
# token → ptype / 中文标签（2026-10-06 C 域第 ④步）
#
# 单源取自 core 的 `_KIND_PARAMS`（与 `RANDOM_PARAM_DOMAIN` 同源），**不在此处
# 另抄一份** —— 那正是本轮要消灭的"两端各写一份"。三个 kind 的 token 名互不重叠，
# 故可平铺成一张映射。
# --------------------------------------------------------------------------- #
_TOKEN_PTYPE: dict[str, str] = {}
_TOKEN_LABEL: dict[str, str] = {}
# 显式标注为 list[Any]：_KIND_PARAMS 三个 kind 的元组默认值类型异构（int/float），
# mypy 会把 .values() 推断成 object 导致不可迭代。标注只影响静态检查，不改行为。
_KIND_PARAM_LISTS: list = list(_KIND_PARAMS.values())
for _params in _KIND_PARAM_LISTS:
    for _tok, _label, _default, _ptype in _params:
        _TOKEN_PTYPE[_tok] = _ptype
        _TOKEN_LABEL[_tok] = _label
del _params, _tok, _label, _default, _ptype


def _clean_run_params(body: dict[str, Any], notes: list | None = None) -> dict[str, Any]:
    """把前端传来的运行参数按 §6.1 归一。

    【2026-10-03 工程化轮】标量口径（rounds / sleepScale / pdfMode / recalcMode /
    macro 的钳制与回落）收进 ``monitor_tool.core.run_params`` **单一权威源**，
    与桌面面板、run_core 入口三处共用 —— 本函数只负责 HTTP 形状的搬运：
    camelCase 键映射、路径字符串清洗、bool 收敛。
    此前"与桌面版同口径"靠注释约定，已产生真实分歧（Web 对 sleepScale 只要求 >0，
    inf 会被放行 → 执行线程挂起）；统一到桌面侧经审查的 [0,10] 有限数契约后，
    ``sleepScale: 0``（不等待）合法、``inf`` 落回 1.0。

    【2026-10-06】``notes`` 为可选 out-param，收集**值级丢弃**的留痕
    （哪个表/哪个 token/原值/原因）。签名用可选 out-param 而非返回值元组，
    与 C 域第⑤步 `_to_cell_value(..., notes)` 同一范式 —— 既有调用方不传即完全不变。
    """
    return {
        "rounds": run_params.coerce_rounds(body.get("rounds"))[0],
        # 【2026-10-06 审查#4】bool 归一也走 core.run_params 单一权威源，
        # 与 engine._run_com 共用同一个 coerce_bool（此前两处各自 bool(...)）。
        "exportPdf": run_params.coerce_bool(body.get("exportPdf")),
        "pdfMode": run_params.coerce_pdf_mode(body.get("pdfMode")),
        "recalcMode": run_params.coerce_recalc_mode(body.get("recalcMode")),
        "sleepScale": run_params.coerce_sleep_scale(body.get("sleepScale"))[0],
        "macro": run_params.coerce_macro(body.get("macro")),
        "dailyPath": (str(body.get("dailyPath") or "").strip() or None),
        "pdfPath": (str(body.get("pdfPath") or "").strip() or None),
        "pdfAppendDate": run_params.coerce_bool(body.get("pdfAppendDate", True)),
        # 【2026-10-18】确定性随机种子（维护·诊断用）。0=真随机，非法值回落 0。
        "randomSeed": run_params.coerce_seed(body.get("randomSeed"))[0],
        "randomParams": _clean_random_params(body.get("randomParams"), notes),
        # 【2026-10-24 · §96】「重跑某一期」：目标期次（1 起）+ 源运行记录文件名。
        # ⚠ **原样透传**（不做静默归一）：非法值必须在入口**报错**（400），
        # 否则会被悄悄当成"普通运行"⇒ 用户以为重跑了、其实整批重跑（静默假绿）。
        "rerunRound": body.get("rerunRound"),
        "rerunSource": (str(body.get("rerunSource") or "").strip() or None),
    }


class BadRandomParams(ValueError):
    """「每表参数」形状非法 —— **明确拒绝**，不再静默丢弃（2026-10-06）。

    与 `MissingStamp` 同一设计取向：形状不对是**调用方的 bug 或契约违规**，
    静默丢成 `{}` 会让用户以为"参数已生效"，实际一个都没写进去 ——
    这是"东西没生效却报成功"，比报错更伤。

    路由侧统一以 ``BadRandomParams`` 捕获（PEP 8：模块内实现与对外导出同名，
    下划线前缀只表示"模块私有"；曾有的 ``_BadRandomParams`` 反惯例别名已删）。
    """


def _safe_repr(v: Any) -> str:
    """把被丢弃的原值转成**短且可安全展示**的字符串（进日志/进任务记录）。

    为什么要 repr 而不是 str：值可能是 bytes 之类 repr 巨大或含不可见字符的东西，
    直接 str 会把日志/任务记录撑爆或写入控制字符。截断到 40 字保证可读。
    """
    try:
        t = repr(v)
    except Exception:
        t = "<无法 repr 的对象>"
    return t if len(t) <= 40 else t[:37] + "..."


def _clean_random_params(raw: Any, notes: list | None = None) -> dict[str, dict[str, float]]:
    """净化「每表新增列取值」参数：{表名: {token: 数值}}。

    与其它运行参数同口径 —— **单个坏值一律丢弃，绝不因为一个坏值中断**：
      · 表名/token 非字符串丢弃；
      · 值必须能转成**有限浮点数**（nan / inf / 文本全丢）—— 非有限值会让宏里的
        RAND 区间变成 nan，产出难以排查的脏数据，必须在入口就挡住；
      · 空表不保留（否则界面上会多出一堆没有参数的条目）。

    【2026-10-06 C 域第 ④步 · 本次收敛的关键一步】在形状/有限性之后**加值域判定**：
    改用 core 的 `coerce_param_input`（与桌面 `_collect_random_values` 同一函数）。

    为什么这一步最关键：在此之前 Web 侧**完全没有值域规则** ——
    `ratio01=5.0` 会被原样写进模板参数区，宏按"噪声占比 500%"计算，
    **静默产出错数据**（桌面侧在界面就拦住了）。这不是"报错文案不一致"，
    是"一端拦得住、一端拦不住"的数据安全问题。

    ⚠ 越界值在此**直接丢弃**（不报错、不中断），与本函数既有的"非法值一律丢弃"
      口径一致；`min ≤ max` 的语义校验仍在引擎运行前做（那里才中止）。
    ⚠ **形状错改为明确拒绝**（2026-10-06）：`randomParams` 本身或某个表的值不是
      dict 时抛 `BadRandomParams`（由路由转 400），不再静默丢成 `{}`。
      判据是"静默丢弃的表现与成功完全相同"—— 用户设了参数、界面不报错、
      实际一个都没写进去。与**值级**坏值（越界/非有限）仍保持丢弃：
      那是"这个参数不要了"，丢弃语义正确，且报错会中断其它表的正常参数。
    ⚠ **值级丢弃必须留痕**（2026-10-06 team-lead 要求）：`notes` 非 None 时逐条记录
      「哪个表 / 哪个 token / 原值 / 被丢弃的原因」。项目红线是「绝不静默」——
      用户设了 5 张表的参数、第 3 张某个 token 越界被丢，而界面什么都不说，
      他会以为全部生效。这与本函数最初被判定为缺陷是**同一个问题，只是层级不同**：
      形状级已改为拒绝，值级仍丢弃，所以留痕是它唯一的可观测出口。
      ⚠ 留痕**不阻断**其它表（保持"值级不该中断整体"的设计）。
    ⚠ 跨端一致性：值级判定两端共用 `core.random_inject.coerce_param_input`；
      形状级规则无桌面对应物（桌面参数来自控件，不可能非 dict），
      故桌面侧的等价保证是 `_read_random_values` 恒返回 dict —— 由
      `web/backend/tests/test_api_contract.py` 的形状用例一并锁住。
    ⚠ token → ptype 的映射取自 core 的 `_KIND_PARAMS`（值域表的同一来源）；
      映射不出来的 token 保持原行为（只做有限性校验）—— 不能因"认不出类型"
      就把用户参数丢掉，那是比脏数据更直接的功能损坏。
    """
    out: dict[str, dict[str, float]] = {}
    if raw is None:
        return out                      # 缺省 = 不传每表参数（合法，走"沿用既有参数"）
    if not isinstance(raw, dict):
        # 【2026-10-06】非 dict **明确拒绝**（此前静默返回 {}，用户以为设了参数）。
        raise BadRandomParams(
            "randomParams 必须是 JSON 对象（形如 {\"表名\": {\"token\": 数值}}），"
            "收到的是 %s。数组与字符串都不是合法取值。" % type(raw).__name__)
    for sheet, params in raw.items():
        if not isinstance(params, dict):
            # 单表层形状错同样拒绝：静默丢掉整张表 = 该表参数全部没生效
            raise BadRandomParams(
                "randomParams[%r] 必须是 JSON 对象（{token: 数值}），收到的是 %s。"
                % (sheet, type(params).__name__))
        if not isinstance(sheet, str) or not sheet.strip():
            continue
        sheet_name = sheet.strip()
        clean: dict[str, float] = {}
        for token, val in params.items():
            if not isinstance(token, str) or not token.strip():
                continue
            tk = token.strip()
            # 值级丢弃**必须留痕**（2026-10-06）：在丢弃的那一刻直接记，
            # 不做"先记后撤"—— 那种写法要么留痕里混进合法值（噪声），
            # 要么依赖 pop 补救，漏一处就又变成静默。
            def _drop(reason: str) -> None:
                if notes is not None:
                    notes.append({
                        "sheet": sheet_name, "token": tk, "label": _TOKEN_LABEL.get(tk, tk),
                        "value": _safe_repr(val), "reason": reason,
                    })

            try:
                f = float(val)
            except (TypeError, ValueError):
                _drop("不是数值")
                continue
            if not math.isfinite(f):                              # nan / ±inf
                _drop("非有限值（nan/inf）")
                continue
            ptype = _TOKEN_PTYPE.get(tk)
            if ptype is not None:
                # 已登记 ptype：走与桌面同一套值域判定（越界即丢弃，但**留痕**）
                v, msg_ = coerce_param_input(ptype, val, _TOKEN_LABEL.get(tk, tk), sheet_name)
                if msg_ is not None:
                    _drop(msg_.split("）")[-1] or "超出值域")
                    continue          # 越界 → 丢弃（绝不写进模板），但已留痕
                f = float(v)
            clean[tk] = f
        if clean:
            out[sheet_name] = clean
    return out
