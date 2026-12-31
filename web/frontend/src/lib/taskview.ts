/**
 * 报表任务**详情视图的派生口径**（2026-10-17 K3 拆分）。
 *
 * 从 `pages/TaskDetail` 抽出的三段纯计算：原先以 IIFE / 三元表达式埋在 JSX 上方，
 * 既无法单测，也把「后端事实 → 界面措辞」的映射散在页面里。抽到 lib 后：
 *   ① 页面只做编排（谁渲染什么），口径集中在这里（怎么措辞）；
 *   ② 每条口径有直接单测（`taskview.test.ts`），改动立刻可见。
 *
 * ⚠ 三个函数的共同红线：**不把「请求了但没做成」说成成功**。
 * PDF 被跳过、模板已不在扫描目录，都必须如实说出，不得静默美化 ——
 * 这与后端「绝不静默跳过」（`pdfSkipped` 带原因）是同一口径的两端。
 */
import type { Task } from '../types'
import type { ChipTone } from '../constants/status'
import { taskStatus } from './format'

/**
 * 【§554 · PROD-03】任务状态徽标展示口径：后端 `status` 仍为 `succeeded`（契约/历史数据
 * 不迁移），但 `result.zeroAppend` 为真时**不得**显示「已交付」—— USAGE 承诺
 * 「未追加或部分失败绝不显示『完成』」。
 */
export function taskStatusView(
  task: Pick<Task, 'status' | 'result'>,
): { label: string; cls: string; tone: ChipTone } {
  const base = taskStatus(task.status)
  if (task.status === 'succeeded' && task.result?.zeroAppend) {
    return { ...base, label: '已执行 · 未追加', tone: 'warn' }
  }
  return base
}

/** 进度面板标题口径：零追加不叫「报表生成完成」（同 USAGE 承诺）。 */
export function taskHeadline(
  status: Task['status'],
  result?: Task['result'] | null,
): string {
  if (status !== 'succeeded') return '任务已结束'
  return result?.zeroAppend ? '未追加数据' : '报表生成完成'
}

/**
 * 【W2-1 §4.4】由轮次打卡估算剩余时间（秒）；无法给出可信估算时返回 `null`。
 *
 * 数据来源是 SSE `progress` 事件的 `done / total / at`（后端每轮末尾与中间落盘
 * 都会推进 `done`，见 `app/engine.py::_on_progress`），**不是**按百分比线性外推：
 * 百分比含「打开/保存/PDF」等阶段耗时的混入，用它算 ETA 会把等待时间说得过短，
 * 用户会在「还差 5%」上卡几分钟。
 *
 * 口径（刻意保守，宁可晚给也不瞎给）：
 *   · `total <= 0` 或 `done <= 0` → 不知道一轮要多久 ⇒ `null`（界面显示"估算中"）；
 *   · `done >= total` → 0（最后一轮收尾，不再给"还需 N 秒"的假象）；
 *   · 至少两枚**有效**打卡才估；只取最近 3 个间隔的滑动平均
 *     （早期轮次可能受冷启动/首次宏扫描拖慢，越靠后的间隔越接近真实节奏）；
 *   · 时钟回拨/同一时刻重复打卡（间隔 ≤0）一律丢弃，不产出负数或 0 秒假值。
 */
export function estimateEtaSeconds(
  roundMarks: ReadonlyArray<number>,
  done: number,
  total: number,
): number | null {
  if (!Number.isFinite(done) || !Number.isFinite(total) || total <= 0 || done <= 0) return null
  if (done >= total) return 0
  // 只剔除"不是时间"的打卡（NaN / ±Infinity）；0 是合法时间点（epoch），
  // 不按值域猜"缺失"。真正该丢的是间隔 ≤0 的情况，交给下面的 gaps 过滤。
  const stamps = roundMarks.filter((v) => Number.isFinite(v))
  const gaps: number[] = []
  for (let i = 1; i < stamps.length; i += 1) {
    const d = stamps[i] - stamps[i - 1]
    if (d > 0) gaps.push(d)
  }
  if (!gaps.length) return null
  const recent = gaps.slice(-3)
  const avgMs = recent.reduce((a, b) => a + b, 0) / recent.length
  if (!Number.isFinite(avgMs) || avgMs <= 0) return null
  return Math.max(0, Math.round((avgMs * (total - done)) / 1000))
}

/** 结果摘要条的一项（只承载**后端已给出的事实**，不推算）。 */
export interface ResultFact {
  label: string
  value: string
  tone?: 'ok' | 'warn' | 'bad'
}

/**
 * 【W2-1 §4.4】完成后的结果摘要条：把 RunResult 里可直接读的字段折成 4~5 项事实。
 *
 * ⚠ 路线图 §4.4 写的是「本期列数 / 新增行数 / 值级回读结论」，但实测
 * `RunResult`（`src/monitor_tool/core/run_result.py`）与后端 payload
 * （`app/engine.py` 的 `payload`）**都没有「列数 / 新增行数」字段**：
 * 只有 `roundsRequested / roundsDone / appendedDates / macroOk / savedOk /
 * alertErrors / pdfExported / pdfFailed / pdfSkipped`。按本项目红线，
 * **不得用别的数字冒充**（例如拿批次里的测点数当"新增行数"）。
 * 故这里只报真实字段；「列数/行数」的缺口以"不显示"呈现，并在开发日志留档。
 *
 * 判据口径：
 *   · 追加：优先 `appendedDates`（引擎真实追加的日期）——`zeroAppend` 为真时
 *     明确说「未追加」，不静默省略（用户最关心"这次到底写没写进去"）；
 *   · 轮次：`roundsDone / roundsRequested`，未达请求数时标 warn（停止/失败）；
 *   · PDF：复用 `pdfExportLabel`（同一口径，避免摘要条与任务信息卡打架）；
 *   · 宏 / 落盘：只有后端明确给出布尔值时才显示；缺字段不猜。
 */
export function resultFacts(
  task: Pick<Task, 'result' | 'rounds' | 'exportPdf'>,
): ResultFact[] {
  const r = task.result
  if (!r) return []
  const facts: ResultFact[] = []
  const appended = r.appendedDates?.length ?? 0
  if (appended) {
    facts.push({ label: '追加日期', value: `${appended} 期`, tone: 'ok' })
  } else if (r.zeroAppend) {
    facts.push({ label: '追加日期', value: '未追加', tone: 'warn' })
  }
  if (typeof r.roundsDone === 'number') {
    const requested = r.roundsRequested ?? task.rounds
    const short = requested > 0 && r.roundsDone < requested
    facts.push({
      label: '执行轮次',
      value: `${r.roundsDone} / ${requested} 轮`,
      tone: short ? 'warn' : 'ok',
    })
  }
  if (r.pdfExported || r.pdfFailed || r.pdfSkipped || task.exportPdf) {
    const label = pdfExportLabel(task)
    const tone: ResultFact['tone'] = (r.pdfExported ?? 0) > 0
      ? 'ok'
      : r.pdfFailed ? 'bad' : 'warn'
    facts.push({ label: 'PDF', value: label, tone })
  }
  if (typeof r.macroOk === 'boolean') {
    facts.push({
      label: '宏执行',
      value: r.macroOk ? '已完成' : '未完成',
      tone: r.macroOk ? 'ok' : 'bad',
    })
  }
  if (typeof r.savedOk === 'boolean') {
    facts.push({
      label: '数据落盘',
      value: r.savedOk ? '已完成' : '未完成',
      tone: r.savedOk ? 'ok' : 'bad',
    })
  }
  if (Array.isArray(r.alertErrors)) {
    const n = r.alertErrors.length
    facts.push({ label: '告警', value: n ? `${n} 条` : '无', tone: n ? 'warn' : 'ok' })
  }
  return facts
}

/**
 * 【W2-1 §4.4】值级回读 / 限差判定的**结论首行**（来自 `result.summary`）。
 *
 * 只取以模块名开头的**首行**，因为那是判官自己写的总述（"N/M 张表可判…"）；
 * 其后的逐表明细仍留在「执行结论」卡里，摘要条不重复整段。
 * 找不到就**不显示** —— 旧任务没有这些行，不能因此编一句"未发现异常"。
 */
export function resultVerdicts(summary?: string[]): Array<{ label: string; text: string }> {
  if (!summary?.length) return []
  const out: Array<{ label: string; text: string }> = []
  const hit = (prefix: string) => summary.find((line) => line.trim().startsWith(prefix))
  const v = hit('值级回读')
  if (v) out.push({ label: '值级回读', text: v.trim() })
  const l = hit('限差判定')
  if (l) out.push({ label: '限差判定', text: l.trim() })
  return out
}

/** PDF 导出的**真实状态**文案：已导出 / 失败 / 跳过并带原因 / 未请求。 */
export function pdfExportLabel(task: Pick<Task, 'result' | 'exportPdf'>): string {
  const r = task.result
  if (!r) return task.exportPdf ? '进行中…' : '未请求'
  if ((r.pdfExported ?? 0) > 0) return `已导出 ${r.pdfExported} 份`
  if (r.pdfFailed) return '导出失败（详见执行日志）'
  if (r.pdfSkipped) return `未导出（${r.pdfSkipped}）`
  return task.exportPdf ? '未导出' : '未请求'
}

/**
 * 模板显示名：内部 ID 不该直接摊给用户（2026-09-17 审计）。
 * 能解析出名字就显示名字；解析不出也要说清是哪一种「没有」——
 * 「未指定」是用户没选，「已不在扫描目录」是选了但文件被挪走，两者补救动作不同。
 */
export function templateDisplayName(
  task: Pick<Task, 'templateId'>,
  templates: ReadonlyArray<{ id: string; name: string }>,
): string {
  if (!task.templateId) return '未指定'
  return templates.find((t) => t.id === task.templateId)?.name || '模板已不在扫描目录'
}

/**
 * 已耗时（秒）。未开始 → 0；未结束 → 以 `now` 为终点（页面每次渲染自然获得跳动）。
 *
 * 时钟跳变（系统时间被改、夏令时）不得产出负数：对外显示 `-3s` 比显示 `0s` 更糟。
 */
export function taskElapsedSeconds(
  task: Pick<Task, 'startedAt' | 'finishedAt'>,
  now: Date = new Date(),
): number {
  if (!task.startedAt) return 0
  const end = task.finishedAt ? new Date(task.finishedAt) : now
  return Math.max(0, (end.getTime() - new Date(task.startedAt).getTime()) / 1000)
}
