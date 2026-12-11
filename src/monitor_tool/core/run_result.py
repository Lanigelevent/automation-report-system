# -*- coding: utf-8 -*-
"""一次运行的**参数与结果事实**（**从 run_core.py 拆出** · §98 行数债轮）。

为什么拆
--------
``run_core.py`` 曾把「执行的编排」与「执行的入参 / 出参」混在一起 ⇒ 想看
``RunResult`` 有哪些字段、摘要怎么说话，得在 3800 行里翻。

⇒ 本模块只放**数据与文案**（``RunConfig`` / ``RunResult`` / ``_STOP_REASON_TEXT``），
  它们**不碰 COM、不碰磁盘** ⇒ 可被单独读、单独测；``run_core`` 显式导入
  ⇒ ``from monitor_tool.core.run_core import RunResult`` 等旧路径**继续可用**。

⚠ **搬移不改行为**：字段、默认值、``outcome`` 判定、``summary_lines()`` 文案
  **逐字保留**（摘要文案是用户直接看到的，动一个字就是用户可见变更）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

from monitor_tool.core import readback as _readback_mod
from monitor_tool.core.limit_judge import LimitJudgeReport
from monitor_tool.core.readback import ReadbackReport, ValueReadbackReport

# --------------------------------------------------------------------------- #

# T1 状态：**三态**（2026-10-20 · 重新启用的前置④）

# --------------------------------------------------------------------------- #

# 为什么**不能**用两态（"开着 / 关着"）：真正要抓的中间态是

# **"开关开着、但异常回退成了不优化"** —— 它在两态下会被读成"开着"（或"关着"），

# 两者都**掩盖**了"这轮其实没提速、也没出问题"的事实 ⇒ E2E 无法据此判红。

# ⇒ 三态：disabled（本次没启用）／applied（启用且预平移真的生效）／

#   fallback（启用但**回退**：闸门关 / 0 张表 / 异常 ⇒ 速度回退、数据路径不变）。

T1_STATE_DISABLED = "disabled"

T1_STATE_APPLIED = "applied"

T1_STATE_FALLBACK = "fallback"

T1_STATES = (T1_STATE_DISABLED, T1_STATE_APPLIED, T1_STATE_FALLBACK)





def t1_state(*, enabled: bool, applied: bool) -> str:

    """T1 状态的三态判定（纯函数，可单测）。



    :param enabled: 本次是否**尝试**该优化（构建期常量 + 运行期条件）

    :param applied: 预平移是否**真的生效**（≥1 张表被平移且未回退）

    :returns: ``T1_STATE_DISABLED`` / ``T1_STATE_APPLIED`` / ``T1_STATE_FALLBACK``

    """

    if not enabled:

        return T1_STATE_DISABLED

    return T1_STATE_APPLIED if applied else T1_STATE_FALLBACK


@dataclass
class RunConfig:
    """run_core 的参数对象（2026-09-02 · 方案 C 落地）。

    背景：run_core 原有 16 个位置/关键字参数，调用方（app_window）早已把它们
    装配进一个 ``types.SimpleNamespace``，却在传参时又逐个展开回 16 个实参——
    9 行展开一眼看不出对错，且 ``pdf_mode``/``recalc_mode`` 等字段缺失时只能靠
    散落的 ``getattr(ns, "pdf_mode", "com")`` 兜底。

    改法：把这个临时的 SimpleNamespace 升级为**带类型标注与默认值的 dataclass**，
    run_core 直接接受它。收益：
      · 调用点从 16 实参展开收敛为 1 个对象；
      · 默认值集中在本类，兜底逻辑不再散落（新增字段时不必回头改调用方）；
      · IDE 可补全、可静态检查，字段拼写错误在构造时即暴露。

    注意：``_hooks`` 是测试 seam（非业务参数），**不进本类**，仍由 run_core 单独接受。
    """
    template_path: str
    macro: str
    config_values: dict[str, str]
    sheet_values: dict[str, bool]
    config_label_map: dict[str, str]
    daily_path: str | None = None
    export_pdf: bool = False
    pdf_path: str | None = None
    pdf_append_date: bool = True
    rounds: int = 1
    pdf_mode: str = "com"
    recalc_mode: str = "full"
    sleep_scale: float = 1.0
    progress_cb: Callable[[int, int, str], None] | None = None
    cancel_event: Any | None = None
    # 【A-29② · §257】软件侧天气取数的**注入回调**：`f(本期日期) -> ({表头: 串}, 说明)`。
    # 字段默认 None；实际由引擎装配（§264 起 `maybe_fetcher` 默认开，`MONITOR_WEATHER_TAKEOVER=0` 可关）。
    # 为什么是回调而不是让 src 自己发请求：`src/**` 整层零网络出口（§253 现量），出口只在 web 层；
    # 坐标由那个闭包自己知道，运行路径只给「本期日期」⇒ src 仍不认识网络。
    weather_fetch: Callable[[Any], tuple[dict[str, str], str]] | None = None
    # 【ADR-1 决策① · 2026-10-17】运行路径的每表随机参数。
    #
    # 为什么必须**进 run_core**：S1 会复用用户已打开的汇总表；编排层若先用 DispatchEx
    # 另起实例写盘，run_core 随后复用的是 WPS 内存里的**旧副本** ⇒ 参数"写成功了"
    # 但宏跑的是旧参数（静默错数据）。写进本对象后，写入点落在 _open_session 之后、
    # 宏执行之前，与宏共用同一个 COM 会话，接缝消失。
    #
    # 默认空 ⇒ 不改变任何既有调用方行为（既有 S1–S12 行为用例全部不受影响）。
    random_values: dict[str, dict[str, float]] = field(default_factory=dict)
    # 归一留痕（out-param）：与 random_inject 的 notes 同一口径，供界面提示"已按规则归一"。
    random_notes: list[str] | None = None
    # 【2026-10-18】确定性随机种子：0=保持真随机（默认，正式出数）；非 0=把 RAND()
    # 换成按「种子+行号+列号」计算的确定性表达式 ⇒ 同种子逐格可复现。
    #
    # 为什么不塞进 config_values：那是**每表参数**字典（键=参数名，值=参数值），
    # 混入一个全局运行开关会让"参数是否可用"的判定（查公式文本）出现歧义；
    # 且面板的维护区与本参数区语义不同，独立字段便于审计与日志留痕。
    random_seed: int = 0
    # 【2026-10-23 · F2】老模板**宏补丁自动重打**开关（默认开 = 兑现发布说明的承诺）。
    #
    # 为什么必须留这个开关（2026-10-23 真机回归**实证**，不是推演）
    # ------------------------------------------------------
    # 真机套件 ``verify_block_hdr_sync`` 的**反面对照**会**删掉**宏里的块头行同步机制
    # （那两段代码里就带着 ``[BLOCK-HDR-V1]`` / ``[BLOCK-HDR-RESTORE-V1]`` 标记）
    # ⇒ 自动重打看到"缺标记"就把机制**补了回去** ⇒ 反面对照被**中和**
    # ⇒ 该闸报「反向对照没有判出缺口 ⇒ 本闸无分辨力」（2026-10-23 实测复现）。
    #
    # ⇒ 产品**无法**区分「老模板待升级」与「反面对照刻意删机制」
    # （两者在标记口径上完全同形）⇒ 只能由**调用方**显式关闭：
    # 该套件的两个用例都传 ``auto_repatch_macro=False``，
    # 让宏**按原样**跑 —— 那才是这个闸要测的东西。
    auto_repatch_macro: bool = True
    restore_snapshot: str | None = None   # 【§96】运行前恢复到某份快照（重跑某一期用）；None = 不恢复


# 【2026-09-06 审查 P0-1】结构化运行结果：此前 run_core 只靠 print/异常与 GUI 通信，
# 「零追加 / 部分轮失败 / PDF 失败」只能翻日志发现，界面一律绿色「完成」。
# 现把运行事实收敛为本对象：run_core 返回它、失败时挂在异常的 run_result 属性上，
# GUI 据此弹结构化摘要（_run_thread -> _ui_q -> _show_run_summary）。
_STOP_REASON_TEXT = {
    "cancelled": "已按「停止」指令在安全点提前结束（已完成的轮次数据已落盘）",
    "macro_failed": "宏执行失败，其后轮次未执行（此前轮次的数据已落盘）",
    "date_exhausted": "日期清单已耗尽，提前结束（属正常幂等停止）",
    "all_switches_off": "执行开关全部为关闭，未追加任何数据（请在「执行开关」页勾选后重试）",
}


@dataclass
class RunResult:
    """一次 run_core 运行的结构化事实（纯数据，可单测）。"""
    mode: str = "single"                       # "single" | "rounds"
    rounds_requested: int = 1
    rounds_done: int = 0                       # 逐轮：实际完成（含追加+刷新+导出）的轮数
    appended_dates: list[str] = field(default_factory=list)  # 逐轮：每轮宏返回的日期
    stop_reason: str | None = None          # _STOP_REASON_TEXT 的键；None=按请求完整执行
    zero_append: bool = False                  # 一列都没追加（逐轮模式可确证）
    macro_ok: bool = False                     # 宏调用是否成功（单趟与逐轮的成功路径均置位；
                                               # 逐轮先成后败保持 True，失败语义由 stop_reason 承载）
    saved_ok: bool = False                     # 汇总表是否成功落盘（保存失败时界面绝不能报纯成功）
    # 【2026-10-06 A1】逐轮模式下「已确认落盘到第几轮」。与 rounds_done 区分：
    # rounds_done 是**内存里跑完**的轮数，中间保存之前它可能远大于落盘进度；
    # 崩溃/断电时只有这个字段代表真正保住的数据。0 = 一轮都还没落盘。
    rounds_saved: int = 0
    # 【2026-10-06 A3】看门狗因超时退出时的说明（None = 未超时，属常态）。
    # 此前看门狗超时是静默 break，用户只看到"任务卡住"，日志里无线索。
    watchdog_exit: str | None = None
    alert_errors: int = 0                      # 运行期间被自动确认的【异常/失败】类弹窗数（K8）
    pdf_exported: int = 0
    pdf_failed: bool = False
    # 实际导出**且确认存在**的 PDF 绝对路径（逐轮模式下每轮一份，故是列表）。
    # 【2026-09-17 补齐】原先只有计数 `pdf_exported`，路径不进结果 —— 于是 Web 端
    # 「登记产物」只能登记引擎自己算出来的那一个路径，**逐轮的 K 份 PDF 一份也登记不上**：
    # 实测真机跑 K=3 得到 pdf_exported=3、磁盘上确实有 3 份 PDF，但界面的产物列表里
    # 一份都没有 —— 用户看不到也下载不了自己刚生成的报告。
    # 口径与产物登记一致：**只收真实存在的文件**（写入过程失败的不进列表，
    # 因此 len(pdf_files) 可能小于 pdf_exported，差额即"声称导出但没落盘"的那部分）。
    pdf_files: list[str] = field(default_factory=list)
    # 【2026-10-20 T2 阶段 1 A 层 · 切片②】A 层自算抽样的**写入计划**（逐格事实）。
    # 默认空 ⇒ 开关关时**零行为变化**；开启时每格记 ``{sheet, cell, value, formula,
    # rand, corrected}`` ⇒ 真机可用它逐格核对"落盘值 == 计划值"（E1-b 的事实基础：
    # **工具知道本次抽样**）。不记"修正量"之外的敏感信息，只记数值与公式文本。
    sampling_plan: list[dict] = field(default_factory=list)
    rerun_points: list[dict] = field(default_factory=list)   # 【§96】每轮之前留的快照（重跑某一期的回退点）
    # 请求了 PDF 但**没有导出**时的可读原因。存在这个字段的理由：
    # 「勾了导出 PDF → 既没有 PDF、也不报失败、界面还说成功」是最坏的一种失败 ——
    # 用户只能自己去翻目录才发现什么都没有（2026-09-17 实测：Web 外壳走的正是这条路径，
    # 因为它的流程里没有日报表工作簿，而 PDF 导出的前置条件就是它）。
    pdf_skipped: str | None = None
    fatal_err: str | None = None
    readback: ReadbackReport | None = None
    # 【R2-1 · 2026-10-19】**值级**回读结论。
    # 与 readback（日期级，结构事实）**互补**：readback 只核对"日期表头行的最末日期"，
    # 而本字段核对"新一期列里的**值**"（漏写 / Excel 错误值 / 平推拷贝）。
    # 【2026-10-20 升第 ② 档（半开）】V1（漏写）/ V2（错误值）**进 outcome=warn**；
    # V3 类（平推拷贝）仍只报告。依据：路线图 §R2-4「半开」档 + 连续 30 次真机零误报。
    value_readback: ValueReadbackReport | None = None
    # 【E1 · 2026-10-20】**限差**判定结论。
    # 与 value_readback 互补：值级回读管"这一列的值对不对"，限差判官管
    # "这批值**是不是模板公式能算出来的**"（不自洽 ⇒ 公式被改/缓存值失配），
    # 并给出"抽样被模板夹取的概率"（关于配置的精确事实）。
    # ⚠ **观察期：只报告，不进 outcome**（升档开关 core/limit_judge.py::
    #   LIMIT_JUDGE_JUDGE，默认关）—— 新判官必须先有真机零误报证据。
    limit_judge: LimitJudgeReport | None = None
    # 【2026-10-19 P7-1②】模板体检告警（幻影 UsedRange 等）。**只告警不进 outcome**：
    # 幻影列只影响耗时、不影响数据正确性，若让它把 outcome 打成 warn，
    # 就会重演「噪音守卫被加豁免」的老路。留在这里是为了让 UI 能显式展示"这次为什么慢"。
    template_warnings: list[str] = field(default_factory=list)
    # 【2026-12-11 · F1-5′】写前备份失败的**用户可见通道**。
    # 为什么需要：备份失败原本只 print（任务期 print 虽被 _TeeRouter 接到 SSE 实时日志，
    # 但**不进摘要** ⇒ 用户跑完看摘要写着「完成」，不会去翻实时日志）。
    # 与预运行备份同口径（run_single.py 已这样做且有判据）。
    # ⚠ **只告警不阻断**：备份失败不得阻断主写（macro_patch 既有契约），
    #   fail-closed 的只有 Web 补全端点（api/templates.py）。
    backup_warnings: list[str] = field(default_factory=list)
    # 【2026-10-23 · F2】老模板**自动重打宏补丁**的结论。
    #
    # 为什么要有这两个字段（2026-10-23 · 三方审查 F2）
    # --------------------------------------------------
    # 发布说明承诺「宏会被自动重打补丁」，而运行路径从不调用修补逻辑 ⇒ 老用户升级后
    # 跑回填历史期时天气仍是 N/A、界面无任何提示 ⇒ **升级本身反而引入新坑**。
    # ⇒ 现在运行前按唯一权威源（``common.MACRO_PATCH_MARKERS`` 全清单）判一次，
    #    缺项就**自动重打**（幂等、自带写前备份）。
    #
    # ⚠ 重打会**改写用户的模板文件** ⇒ 即便成功也必须让用户看见（否则用户不知道
    #   自己的文件被改过）；失败更必须明说（"个别功能静默不生效"是本仓铁律第 2 条
    #   明令禁止的静默假绿）⇒ 失败时 ``outcome`` 降级为 **warn**。
    #: 本次是否真的重打过（True = 用户模板文件被改写过）。
    macro_repatch_done: bool = False
    #: 自动重打**未成功**的原因（None = 未触发 或 重打成功）。
    macro_repatch_error: str | None = None
    # 【2026-10-23】**模板契约**结论（三态）：``满足`` / ``未满足`` / ``未验证``。
    # ⚠ 三态不可压成两态：把「未验证」读成「满足」就是静默假绿。
    contract_state: str = "未验证"
    # 【2026-10-23】本次运行的**运行记录**落盘路径（审计留痕；None = 没写成）。
    run_record_path: str | None = None
    # 【2026-10-23 · F1】**天气是否真的取到了**（三态）。
    #
    # 为什么要有这个字段（开发者视角审查抓到的真缺陷）
    # --------------------------------------------------
    # 宏在「日期超出历史窗口 / API 不可达 / 厂商字段缺失」时写的是**占位符**
    # （``"N/A"``）。旧口径用「非空」判有无数据 ⇒ ``"N/A"`` 被当成真数据
    # ⇒ 回写进用户天气表 ⇒ 日报表封面显示 ``N/A``，而运行结果报"完成"、
    # 日志无任何告警 —— 这正是本仓铁律第 2 条禁止的「静默假绿」。
    # ⇒ 现在用 ``core.weather_sync.weather_row_is_real`` 判定，并把结论**带出来**。
    #
    # 三态：``None`` = 本次不涉及天气（没跑天气步/没天气表，不作判断）；
    # ``True`` = 取到了真实天气；``False`` = 只取到占位符（天气没到手）。
    weather_ok: bool | None = None
    #: 天气没到手时的**可执行**说明（给用户看，不是给开发者看）。
    weather_note: str | None = None
    # 【T1 前置④】三态：disabled（未启用）／applied（启用且生效）／
    # fallback（启用但回退：闸门关 / 0 张表 / 异常 ⇒ 速度回退、数据路径不变）。
    # **不可用两态**：两态会把"开着但回退"读成"开着"⇒ 掩盖"这轮其实没提速"。
    t1_state: str = T1_STATE_DISABLED

    @property
    def outcome(self) -> str:
        """弹窗基调："ok" | "zero" | "warn"（纯派生，便于 GUI 与测试共用口径）。"""
        if self.alert_errors:
            # K8 留痕：错误/失败类弹窗被自动确认 = 宏可能未完整成功，压倒一切成功信号
            return "warn"
        if self.fatal_err or self.pdf_failed or not self.saved_ok:
            # 失败类信号必须压过 zero：标题不能比正文更乐观
            # （双向验证修复：原顺序 zero 在前，「零追加+保存失败」会被标成中性）
            return "warn"
        if self.watchdog_exit:
            # 【2026-10-06 A3】看门狗超时 = 弹窗消纳能力已失，超时之后的轮次
            # 随时可能挂死。即便数据都落盘了，也不能报"完成"让人以为全程可控。
            return "warn"
        if self.zero_append:
            return "zero"
        if self.readback is not None and not self.readback.ok:
            return "warn"
        # 【R2-1 · 半开档（开关**已开启**，见 core/readback.py::VALUE_READBACK_V1V2_JUDGE = True）】
        # 值级判官：**V1（漏写）+ V2（错误值/非有限）** 进 outcome —— 只压到 **warn**
        # （不是 fail）：数据仍然落盘，UI 仍显示"完成（带告警）"。
        #
        # ⚠ 开启条件（**已达成**）：「连续 30 次真机运行零误报」（路线图 §R2-4；台账
        #   logs/uat_value_readback_batch.json）。2026-10-20 归零后重跑补齐 30 轮全干净即开启；
        #   出现误报则关闭并重累积（§377 按 M6 更正：本段原为开启前的过时表述）。
        # ⚠ **V3 类（identical_to_prev / 平推拷贝）不在本档**：它要判"新列与上期的差是否在
        #   容差内"，而"哪一列是累计量"**因表而异** ⇒ 尚未能判（见 readback.py 的说明段）。
        # ⚠ 不可判（judged=False）**不**升级为 warn：它不是"有问题"，是"没验" ——
        #   但摘要里会逐表如实列出（readback.py 的「不可判」分支），不得被读成"没问题"。
        if (_readback_mod.VALUE_READBACK_V1V2_JUDGE
                and self.value_readback is not None
                and self.value_readback.v1_v2_findings):
            return "warn"
        # 【2026-10-23 · F1】天气只取到占位符（N/A）⇒ 降级为 **warn**（不是 fail）：
        #   天气是**附带能力**，监测数据本身正确、已落盘 ⇒ 不能让标题比正文更悲观；
        #   但也**不能报"完成"** —— 用户拿到的是封面写着 N/A 的日报表。
        #   与值级回读（V1/V2）同级：数据仍落盘，UI 显示"完成（带告警）"。
        if self.weather_ok is False:
            return "warn"
        # 【2026-10-23 · F2】老模板的宏补丁**自动重打失败** ⇒ 降级为 warn：
        #   宏仍是旧世代 ⇒ 个别功能（如回填历史期的天气）会**静默不生效**。
        #   数据本身仍然落盘正确 ⇒ 不报 fail；但也**不能报"完成"**。
        if self.macro_repatch_error:
            return "warn"
        return "ok"

    def summary_lines(self) -> list[str]:
        """生成结果摘要文案（纯函数，供日志打印与 GUI 弹窗共用；实现见 run_result_summary）。"""
        from monitor_tool.core.run_result_summary import summary_lines
        return summary_lines(self)
