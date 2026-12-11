"""RunResult 的结果摘要文案（§297 从 run_result.py 拆出，纯函数）。

为什么拆：`run_result.py` 已顶到受管模块预算（413 行），U-1 需要往里加
「PDF 路径逐行进摘要」。摘要是**只读展示逻辑**，与 RunConfig/RunResult 的
数据契约没有耦合 ⇒ 拆成独立模块后，`run_result.summary_lines()` 只做转发，
调用方（日志 / GUI 弹窗 / Web 端）零改动。

约束：本模块只读 `result` 的字段，**不得**回写；文案口径的变化要同步
`tests/test_readback_summary.py` 与快照（`tests/fixtures/run_snapshot/`）。
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from monitor_tool.core.run_result import _STOP_REASON_TEXT

if TYPE_CHECKING:  # pragma: no cover - 仅类型检查
    from monitor_tool.core.run_result import RunResult

def summary_lines(result: "RunResult") -> list[str]:
    """生成结果摘要文案（纯函数，供日志打印与 GUI 弹窗共用）。"""
    lines: list[str] = []
    if result.mode == "rounds":
        lines.append("执行模式：逐轮追加（请求 %d 轮，实际完成 %d 轮）"
                     % (result.rounds_requested, result.rounds_done))
        if result.appended_dates:
            lines.append("本次追加日期：%d 期（%s ~ %s）"
                         % (len(result.appended_dates),
                            result.appended_dates[0], result.appended_dates[-1]))
        else:
            lines.append("本次追加日期：无（0 期）")
        # 【2026-10-03】补「宏执行」行，与单趟口径对齐（cfca6aa 同族的字段-日志一致性）：
        #   · macro_ok=True 但 stop_reason=macro_failed（先成后败）必须显示「失败」——
        #     否则字段说成功、结束原因说失败，重演「字段与日志各说各话」；
        #   · macro_ok=False 且未跑任何一轮（轮前取消）→ 如实报「跳过」，措辞与单趟取消一致
        #     （macro_ok=False 且 rounds_done>0 不可达：完成轮数>0 蕴含宏至少成功过一次）。
        if result.macro_ok:
            lines.append("宏执行：%s"
                         % ("完成" if result.stop_reason != "macro_failed" else "失败"))
        else:
            lines.append("已按「停止」指令跳过宏执行（面板配置仍会落盘）")
    else:
        lines.append("执行模式：单趟批量追加")
        if result.stop_reason == "cancelled":
            # 双向验证修复：单趟取消时宏并未执行，"宏执行：失败"与绿色基调自相矛盾
            lines.append("已按「停止」指令跳过宏执行（面板配置仍会落盘）")
        elif result.stop_reason == "all_switches_off" and not result.macro_ok:
            # 【E12a】开关全关预判跳过：宏未执行（非失败），措辞口径与取消一致；
            # 结束原因行会给出 all_switches_off 的可执行指引（去「执行开关」页勾选）
            lines.append("已按「开关全部关闭」跳过宏执行（面板配置仍会落盘）")
        else:
            lines.append("宏执行：%s" % ("完成" if result.macro_ok else "失败"))
    if result.stop_reason:
        lines.append(f"结束原因：{_STOP_REASON_TEXT.get(result.stop_reason, result.stop_reason)}")
    if result.alert_errors:
        lines.append("! 运行期间 WPS 弹出并被自动确认了 %d 次【异常/失败】类对话框"
                     "——宏可能未完整成功，请务必核对结果（详见日志）。"
                     % result.alert_errors)
    lines.append("数据落盘：%s"
                 % ("汇总表已保存" if result.saved_ok
                    else "保存失败（文件已保留在 WPS 中，请手动保存）"))
    if result.mode == "rounds" and result.rounds_saved:
        # 落盘进度与内存进度分开陈述：崩溃/断电时只有落盘过的轮次真正保住。
        # 两者不等时必须让用户看见差值，否则会以为"跑完了就都在盘上了"。
        if result.rounds_saved < result.rounds_done:
            lines.append("逐轮落盘进度：已落盘 %d 轮 / 已完成 %d 轮"
                         "（余下 %d 轮若遇 WPS 崩溃或断电将丢失）"
                         % (result.rounds_saved, result.rounds_done,
                            result.rounds_done - result.rounds_saved))
        else:
            lines.append("逐轮落盘进度：已落盘 %d 轮（与已完成轮数一致）"
                         % result.rounds_saved)
    if result.pdf_exported:
        _pdf = "PDF 导出：成功 %d 份" % result.pdf_exported
        if result.pdf_failed:
            _pdf += "（另有失败轮次，详见日志）"
        lines.append(_pdf)
        # 【U-1 · 2026-11-11 真实用户模拟】PDF 路径必须进摘要：
        #   旧行为只在日志里有一行，而日常用户不会主动翻日志找文件；
        #   摘要（弹窗 / 执行结论）才是用户会看的那一面。
        #   pdf_files 是**真实落盘**的路径（len 可能小于 pdf_exported，
        #   差额即"声称导出但没落盘"的部分，此处在日志已由 pdf_failed 提示）。
        for _p in result.pdf_files:
            lines.append("  📄 %s" % _p)
    elif result.pdf_skipped:
        # 静默跳过必须变成**看得见的事实**：否则用户勾了导出却什么也没拿到，
        # 无从知道是"失败了"还是"根本没做"。
        lines.append(f"PDF 导出：未导出（{result.pdf_skipped}）")
    # 【2026-10-23 · F1】天气只取到占位符 ⇒ 摘要必须**明说**，
    #   否则用户拿到封面写着 N/A 的日报表，而弹窗/日志说"完成" ⇒ 静默假绿。
    if result.weather_ok is False:
        lines.append("! 天气：未取到（%s）" % (result.weather_note or "宏只写到了占位符"))
    elif result.weather_ok is True:
        lines.append("天气：已取到真实数据")
    # 【2026-10-23 · F2】老模板宏补丁**自动重打**的结论必须进摘要：
    #   重打会改写用户的模板文件（用户有权知道）；失败则必须明说
    #   （否则"个别功能静默不生效"与铁律第 2 条冲突）。
    if result.macro_repatch_done:
        lines.append("汇总表宏已自动重打补丁（重打前已自动备份）")
    if result.macro_repatch_error:
        lines.append("! 宏补丁自动重打未成功：%s —— 个别功能（如回填历史期的天气）"
                     "不会生效；请用「修补宏…」按钮手动重打。" % result.macro_repatch_error)
    # 【2026-10-23】模板体检告警必须**进摘要**（此前只有写、没有读）。
    # ⚠ 缺陷形态与 F1 同类：``template_warnings`` 被写进 RunResult，却**没有任何
    #   消费者**（全仓仅测试在读）⇒ 幻影列/规模护栏的告警止于内存，用户在
    #   弹窗里永远看不到 ⇒ 「跑之前就知道」这个承诺在产品侧是空的。
    for _w in result.template_warnings:
        _t = str(_w).lstrip("!").strip()
        if _t:
            lines.append("! " + _t)
    # 【2026-12-11 · F1-5′】写前备份失败必须进摘要（同 F1 形态：写进结果对象 ≠ 用户看得见）。
    # 用 getattr 兜底：旧运行记录反序列化时可能没有该键。
    for _w in getattr(result, "backup_warnings", None) or []:
        _t = str(_w).lstrip("!").strip()
        if _t:
            lines.append("! " + _t)
    # 【2026-10-23】模板契约结论：只有"满足"以外的状态才出声。
    # ⚠ 「未满足」的明细已在上面逐条列出；这里再给一个总标签，
    #   免得用户在长摘要里漏看其中一条。
    if result.contract_state and result.contract_state != "满足":
        lines.append("模板契约：%s" % result.contract_state)
    if result.watchdog_exit:
        lines.append("! " + result.watchdog_exit)
    if result.readback is not None:
        lines.append("―" * 24)
        lines.extend(result.readback.summary_lines())
    if result.value_readback is not None:
        # 【R2-1 · 半开档】值级回读的结论：V1/V2 已进 outcome=warn，V3 类只报告。
        # 文案仍带"不等于数值正确"字样，避免被读成"数值已校验通过"。
        lines.append("―" * 24)
        lines.extend(result.value_readback.summary_lines())
    if result.limit_judge is not None:
        # 【E1】限差判定：观察期只报告（升档开关在 core/limit_judge.py）。
        lines.append("―" * 24)
        lines.extend(result.limit_judge.summary_lines())
    # 【2026-10-23】运行记录（审计留痕）的落盘路径 —— 让用户知道去哪找那份记录。
    # ⚠ 这一行只有**在 run_core 返回之后**再读摘要时才有（记录在收尾时写）。
    if result.run_record_path:
        lines.append("运行记录：%s" % result.run_record_path)
    return lines
