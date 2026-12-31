// 报表任务详情口径（lib/taskview）单测 —— 2026-10-17 K3 拆分随带。
//
// 为什么值得独立测：这三段代码原先内联在 TaskDetail 的 JSX 上方，
// 前端测试只能"渲染整页再找文字"才能触达，边界无从覆盖。
// 拆分后可直接断言**每条口径的全部分支**，尤其是最容易出错的两类：
//   ① PDF「请求了但被跳过」不得显示成成功（与后端不静默跳过同一口径）；
//   ② 时钟异常（结束时间早于开始时间）不得显示负数。
import { describe, expect, it } from 'vitest'

import {
  estimateEtaSeconds,
  pdfExportLabel,
  resultFacts,
  resultVerdicts,
  taskElapsedSeconds,
  taskHeadline,
  taskStatusView,
  templateDisplayName,
} from './taskview'
import type { Task } from '../types'

describe('pdfExportLabel · 后端事实 → 界面措辞', () => {
  it('未开始/无结果：按是否请求过区分（进行中 vs 未请求）', () => {
    expect(pdfExportLabel({ result: null, exportPdf: true })).toBe('进行中…')
    expect(pdfExportLabel({ result: null, exportPdf: false })).toBe('未请求')
  })

  it('导出成功：报出份数（不是笼统的"已完成"）', () => {
    expect(pdfExportLabel({ result: { pdfExported: 3 } as never, exportPdf: true })).toBe('已导出 3 份')
  })

  it('⚠ 请求了但被跳过 → 必须说"未导出"并带原因，不得说成功', () => {
    expect(pdfExportLabel({ result: { pdfSkipped: '日报表缺失' } as never, exportPdf: true }))
      .toBe('未导出（日报表缺失）')
  })

  it('导出失败 → 指向执行日志（用户下一步动作明确）', () => {
    expect(pdfExportLabel({ result: { pdfFailed: true, pdfSkipped: 'x' } as never, exportPdf: true }))
      .toBe('导出失败（详见执行日志）')
  })

  it('成功份数优先于失败标记：两者同时在时以真实产物为准', () => {
    // 逐轮模式下可能「前 2 轮成功、第 3 轮失败」——只要真出了文件就不该报失败。
    expect(pdfExportLabel({ result: { pdfExported: 2, pdfFailed: true } as never, exportPdf: true }))
      .toBe('已导出 2 份')
  })

  it('有结果但一个 PDF 也没产出：请求过 → 未导出；没请求 → 未请求', () => {
    expect(pdfExportLabel({ result: {} as never, exportPdf: true })).toBe('未导出')
    expect(pdfExportLabel({ result: {} as never, exportPdf: false })).toBe('未请求')
  })
})

describe('templateDisplayName · 内部 ID 不外泄', () => {
  const templates = [{ id: 't1', name: '基坑监测汇总表' }]

  it('能解析出名字就显示名字（不摊 ID）', () => {
    expect(templateDisplayName({ templateId: 't1' }, templates)).toBe('基坑监测汇总表')
  })

  it('未选模板 → "未指定"', () => {
    expect(templateDisplayName({ templateId: '' }, templates)).toBe('未指定')
  })

  it('⚠ 选了但文件不在扫描目录 → 如实说明（与"未指定"补救动作不同，不可混用）', () => {
    expect(templateDisplayName({ templateId: 'gone' }, templates)).toBe('模板已不在扫描目录')
  })
})

describe('taskElapsedSeconds · 耗时口径', () => {
  it('未开始 → 0', () => {
    expect(taskElapsedSeconds({ startedAt: null, finishedAt: null })).toBe(0)
  })

  it('已结束 → 按 finishedAt 计算（与"现在"无关）', () => {
    const t: Pick<Task, 'startedAt' | 'finishedAt'> = {
      startedAt: '2026-10-06T10:00:00.000Z',
      finishedAt: '2026-10-06T10:00:07.500Z',
    }
    expect(taskElapsedSeconds(t, new Date('2030-01-01T00:00:00Z'))).toBe(7.5)
  })

  it('进行中 → 以传入的 now 为终点（页面每渲染一次自然获得跳动）', () => {
    const t = { startedAt: '2026-10-06T10:00:00.000Z', finishedAt: null }
    expect(taskElapsedSeconds(t, new Date('2026-10-06T10:00:03.000Z'))).toBe(3)
  })

  it('⚠ 时钟回拨（结束早于开始）不得产出负数', () => {
    const t = { startedAt: '2026-10-06T10:00:10.000Z', finishedAt: '2026-10-06T10:00:00.000Z' }
    expect(taskElapsedSeconds(t)).toBe(0)
  })
})

// --------------------------------------------------------------------------- //
// W2-1 §4.4 · ETA / 结果摘要（新增口径，逐分支覆盖）
// --------------------------------------------------------------------------- //
describe('estimateEtaSeconds · 轮次打卡的滑动平均', () => {
  it('信息不足（未开始 / 未知总轮次 / 只有一枚打卡）→ null，不编造秒数', () => {
    expect(estimateEtaSeconds([], 0, 5)).toBeNull()
    expect(estimateEtaSeconds([1000], 0, 5)).toBeNull()
    expect(estimateEtaSeconds([1000], 1, 0)).toBeNull()
    expect(estimateEtaSeconds([1000], 1, 5)).toBeNull()
  })

  it('两枚打卡、每轮 10s、还剩 4 轮 → 40s', () => {
    // 打卡 [0, 10000] ⇒ 一轮 10s；done=1 total=5 ⇒ 剩 4 轮
    expect(estimateEtaSeconds([0, 10_000], 1, 5)).toBe(40)
  })

  it('只取最近 3 个间隔（冷启动的首轮偏慢不应永久拖住估算）', () => {
    // 间隔：60000（首轮冷启动）、10000、10000、10000 ⇒ 最近 3 个平均 10s
    expect(estimateEtaSeconds([0, 60_000, 70_000, 80_000, 90_000], 4, 6)).toBe(20)
  })

  it('最后一轮（done >= total）→ 0（不再给"还需 N 秒"的假象）', () => {
    expect(estimateEtaSeconds([0, 10_000], 5, 5)).toBe(0)
    expect(estimateEtaSeconds([0, 10_000], 6, 5)).toBe(0)
  })

  it('⚠ 重复打卡 / 时钟回拨（间隔 <= 0）一律丢弃，不产出 0 秒假值', () => {
    // [5000, 5000, 9000] ⇒ 唯一有效间隔 4000ms
    expect(estimateEtaSeconds([5000, 5000, 9000], 2, 4)).toBe(8)
    // [9000, 5000] 回拨 ⇒ 无有效间隔 ⇒ 不知道
    expect(estimateEtaSeconds([9000, 5000], 1, 4)).toBeNull()
  })

  it('非有限值不参与计算', () => {
    expect(estimateEtaSeconds([Number.NaN, 1000, Number.POSITIVE_INFINITY, 11_000], 2, 4)).toBe(20)
  })
})

describe('resultFacts · 只陈列后端已给出的事实', () => {
  it('没有 result → 空数组（不渲染空壳摘要）', () => {
    expect(resultFacts({ result: null, rounds: 3, exportPdf: false })).toEqual([])
  })

  it('追加日期：有日期报期数，zeroAppend 明确说未追加', () => {
    const hit = resultFacts({
      result: { appendedDates: ['2026-10-01', '2026-10-02'] } as never,
      rounds: 2,
      exportPdf: false,
    })
    expect(hit).toContainEqual({ label: '追加日期', value: '2 期', tone: 'ok' })
    const zero = resultFacts({ result: { zeroAppend: true } as never, rounds: 1, exportPdf: false })
    expect(zero).toContainEqual({ label: '追加日期', value: '未追加', tone: 'warn' })
  })

  it('轮次未达请求数 → warn（停止/失败不该显示成"正常完成"）', () => {
    const short = resultFacts({
      result: { roundsDone: 2, roundsRequested: 5 } as never, rounds: 5, exportPdf: false,
    })
    expect(short).toContainEqual({ label: '执行轮次', value: '2 / 5 轮', tone: 'warn' })
    const full = resultFacts({
      result: { roundsDone: 5, roundsRequested: 5 } as never, rounds: 5, exportPdf: false,
    })
    expect(full).toContainEqual({ label: '执行轮次', value: '5 / 5 轮', tone: 'ok' })
  })

  it('PDF 复用同一口径：跳过带原因且标 warn', () => {
    const facts = resultFacts({
      result: { pdfSkipped: '日报表缺失' } as never, rounds: 1, exportPdf: true,
    })
    expect(facts).toContainEqual({ label: 'PDF', value: '未导出（日报表缺失）', tone: 'warn' })
  })

  it('宏 / 落盘只认布尔；告警数如实', () => {
    const facts = resultFacts({
      result: { macroOk: false, savedOk: true, alertErrors: ['a', 'b'] } as never,
      rounds: 1, exportPdf: false,
    })
    expect(facts).toContainEqual({ label: '宏执行', value: '未完成', tone: 'bad' })
    expect(facts).toContainEqual({ label: '数据落盘', value: '已完成', tone: 'ok' })
    expect(facts).toContainEqual({ label: '告警', value: '2 条', tone: 'warn' })
  })

  it('缺字段不猜：没有布尔/告警字段就不产出对应项', () => {
    const facts = resultFacts({ result: {} as never, rounds: 1, exportPdf: false })
    expect(facts.map((f) => f.label)).toEqual([])
  })
})

describe('resultVerdicts · 只取判官写的结论首行', () => {
  it('取到「值级回读」「限差判定」两行并去除首尾空白', () => {
    const out = resultVerdicts([
      '本次运行完成。',
      '  值级回读（观察期·只报告（不影响结果））：3/3 张表可判。',
      '逐表明细…',
      '限差判定（V2）：3 张表可判，0 行落盘值与模板公式不自洽。',
    ])
    expect(out).toEqual([
      { label: '值级回读', text: '值级回读（观察期·只报告（不影响结果））：3/3 张表可判。' },
      { label: '限差判定', text: '限差判定（V2）：3 张表可判，0 行落盘值与模板公式不自洽。' },
    ])
  })

  it('旧任务没有这些行 → 不编一句"未发现异常"', () => {
    expect(resultVerdicts(undefined)).toEqual([])
    expect(resultVerdicts(['本次运行完成。'])).toEqual([])
  })
})

describe('taskStatusView / taskHeadline · PROD-03 零追加不得称「完成/已交付」', () => {
  it('succeeded + zeroAppend → 标题「未追加数据」、徽标「已执行 · 未追加」warn', () => {
    expect(taskHeadline('succeeded', { zeroAppend: true } as never)).toBe('未追加数据')
    const v = taskStatusView({ status: 'succeeded', result: { zeroAppend: true } as never })
    expect(v.label).toBe('已执行 · 未追加')
    expect(v.tone).toBe('warn')
  })

  it('succeeded 非零追加仍显示「报表生成完成 / 已交付」', () => {
    expect(taskHeadline('succeeded', { zeroAppend: false } as never)).toBe('报表生成完成')
    expect(taskHeadline('succeeded', null)).toBe('报表生成完成')
    const v = taskStatusView({ status: 'succeeded', result: { zeroAppend: false } as never })
    expect(v.label).toBe('已交付')
  })

  it('非 succeeded 状态标题为「任务已结束」，徽标沿用状态标签', () => {
    expect(taskHeadline('failed', null)).toBe('任务已结束')
    expect(taskStatusView({ status: 'failed', result: null }).label).toBe('执行失败')
  })
})
