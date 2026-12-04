/**
 * BatchRow · **行内动作的可访问名必须带行标识**（§233 · 台账 A-19 的回归钉）。
 *
 * 为什么单钉这一层：元素本来就能 Tab 到（J4-1 早已证明），缺的是**可辨识性** ——
 * 读屏用户连按 Tab 只会听到「校验、校验、校验」，不知道自己在哪一行。J4 的**类锚点**
 * 盯的是「活页面上多实例都可达且前缀命中 ≥1」，这里盯的是「名字里带着这一行的身份」；
 * 两者输入不同源（一个是真浏览器 DOM，一个是组件渲染），缺一条就会各自变绿。
 */
import { describe, expect, it } from 'vitest'
import { render, screen } from '@testing-library/react'

import { BatchRow } from './BatchRow'
import type { Dataset } from '../types'

function makeDataset(over: Partial<Dataset> = {}): Dataset {
  return {
    id: 'd1',
    projectId: 'p1',
    name: '现场数据甲.xlsx',
    sizeMb: 0.1,
    points: 12,
    period: '2026-10',
    missingColumns: 0,
    unmatchedPoints: 0,
    overLimit: 0,
    status: 'pending',
    createdAt: '2026-10-01T00:00:00Z',
    ...over,
  }
}

function renderRow(over: Partial<Dataset> = {}, extra: Partial<Parameters<typeof BatchRow>[0]> = {}) {
  const d = makeDataset(over)
  render(
    <BatchRow
      d={d}
      busy={false}
      projects={[]}
      templateId="t1"
      deleting={false}
      onValidate={() => {}}
      onGenerate={() => {}}
      onMap={() => {}}
      onDelete={() => {}}
      {...extra}
    />,
  )
  return d
}

describe('BatchRow · 行内动作的可访问名带行标识（A-19）', () => {
  it('校验 / 删除：可访问名 = 动作 + 批次名，可见文本只描述当前动作', () => {
    renderRow({ status: 'pending' })
    const validate = screen.getByRole('button', { name: '校验：现场数据甲.xlsx' })
    expect(screen.getByRole('button', { name: '删除：现场数据甲.xlsx' })).toBeTruthy()
    // 【2026-11-11】可见文本按状态说人话（待校验=去校验 / 校验失败=重新校验）；
    // 可访问名保持「动作 + 行标识」不变 —— 改的是视觉文案，不是无障碍契约。
    expect(validate.textContent).toBe('去校验')
  })

  it('已校验的行：生成报表也带行标识', () => {
    renderRow({ status: 'validated' })
    expect(screen.getByRole('button', { name: '生成报表：现场数据甲.xlsx' })).toBeTruthy()
  })

  it('校验未通过且有表头：列映射带行标识', () => {
    renderRow({ status: 'failed', headers: ['日期', '测点编号'] })
    expect(screen.getByRole('button', { name: '列映射：现场数据甲.xlsx' })).toBeTruthy()
  })

  it('同页两行的同名动作**名字互不相同** —— 这正是 A-19 要修的那件事', () => {
    renderRow({ id: 'd1', name: '甲.xlsx' })
    renderRow({ id: 'd2', name: '乙.xlsx' })
    const btns = screen.getAllByRole('button', { name: /^校验：/ })
    expect(btns).toHaveLength(2)
    const names = btns.map((b) => b.getAttribute('aria-label'))
    expect(new Set(names).size).toBe(2)
    expect(names).toEqual(['校验：甲.xlsx', '校验：乙.xlsx'])
  })
})