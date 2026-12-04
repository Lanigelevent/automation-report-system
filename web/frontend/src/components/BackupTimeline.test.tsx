// BackupTimeline · 按日期归组的备份时间轴（P2-3）。
//
// 判据一律是「用户看得见的事实」：日期组标题与份数、类型色标、最新/异源标记、
// 点恢复时把**哪一份**交回编排者。不看组件内部实现（ADR-6）。
// 为什么先补锚点再换 UI：TemplateConfigPanel.test.tsx 的对话流用例按
// 「恢复此备份」取按钮并按下标选异源那份，顺序与可访问名一旦漂了就会假绿。
import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, screen } from '@testing-library/react'

import { BackupTimeline, groupBackupsByDay } from './BackupTimeline'
import { renderWithProviders } from '../test/helpers'
import type { TplBackupItem } from '../types'

function item(over: Partial<TplBackupItem> = {}): TplBackupItem {
  return {
    name: '汇总表.自动备份_20261002-120000.xlsm',
    path: 'C:/templates/backups/汇总表.自动备份_20261002-120000.xlsm',
    kind: '写前自动备份',
    at: '2026-10-02T12:00:00Z',
    sizeMb: 0.2,
    sourceName: '汇总表.xlsm',
    describe: '自动备份 · 2026-10-02 12:00 · 0.2 MB',
    sameSource: true,
    ...over,
  }
}

function renderTimeline(items: TplBackupItem[], busy = false) {
  const onRestore = vi.fn()
  renderWithProviders(
    <BackupTimeline items={items} onRestore={onRestore} busy={busy} />,
  )
  return { onRestore }
}

afterEach(() => { cleanup() })

// --------------------------------------------------------------------------- //
// 分组纯函数：判别力落在「会不会把不同日期聚错 / 会不会擅自重排组内顺序」
// --------------------------------------------------------------------------- //
describe('groupBackupsByDay', () => {
  it('不同日期 ⇒ 组按新→旧，组内保持输入顺序', () => {
    const a = item({ name: 'a', at: '2026-10-02T12:00:00Z' })
    const b = item({ name: 'b', at: '2026-10-01T09:00:00Z' })
    const groups = groupBackupsByDay([b, a])
    expect(groups.map((g) => g.key)).toEqual(['2026-10-02', '2026-10-01'])
    expect(groups[0].items).toEqual([a])
    expect(groups[1].items).toEqual([b])
  })

  it('同一天多份只出一个组；日期交错也照样聚合，组内顺序不重排', () => {
    const first = item({ name: 'first', at: '2026-10-02T12:00:00Z' })
    const other = item({ name: 'other', at: '2026-10-01T09:00:00Z' })
    const later = item({ name: 'later', at: '2026-10-02T08:00:00Z' })
    const groups = groupBackupsByDay([first, other, later])
    expect(groups).toHaveLength(2)
    expect(groups[0].key).toBe('2026-10-02')
    // 组内保持后端给的顺序（同源优先），不按时刻再排一次
    expect(groups[0].items.map((x) => x.name)).toEqual(['first', 'later'])
    expect(groups[1].items.map((x) => x.name)).toEqual(['other'])
  })

  it('at 为 null 或非 ISO ⇒ 归「时间未知」，且恒排在有日期的组之后', () => {
    const good = item({ name: 'good', at: '2026-10-02T12:00:00Z' })
    const noAt = item({ name: 'noAt', at: null })
    const weird = item({ name: 'weird', at: '20261001-090000' })
    const groups = groupBackupsByDay([noAt, weird, good])
    expect(groups.map((g) => g.key)).toEqual(['2026-10-02', 'unknown'])
    expect(groups[0].label).toBe('2026-10-02')
    expect(groups[1].label).toBe('时间未知')
    expect(groups[1].items.map((x) => x.name)).toEqual(['noAt', 'weird'])
  })

  it('空清单 ⇒ 零组（不造一个空日期标题）', () => {
    expect(groupBackupsByDay([])).toEqual([])
  })
})

// --------------------------------------------------------------------------- //
// 视图：时间轴要能回答「哪天 / 哪一类 / 哪一份」，且破坏性动作只交回编排者
// --------------------------------------------------------------------------- //
describe('BackupTimeline · 渲染', () => {
  it('日期标题带份数，每行给出时间 · 类型 · 大小 · 文件名', () => {
    renderTimeline([item()])
    expect(screen.getByRole('heading', { name: /2026-10-02/ }).textContent).toContain('1 份')
    expect(screen.getByText('2026-10-02 12:00 · 0.20 MB')).toBeTruthy()
    expect(screen.getByText('写前自动备份')).toBeTruthy()
    expect(screen.getByText('汇总表.自动备份_20261002-120000.xlsm')).toBeTruthy()
  })

  it('两类混排靠类型 Chip 区分，首份同源标「最新」，异源标出来源', () => {
    renderTimeline([
      item({ name: 'a', kind: '写前自动备份' }),
      item({ name: 'b', kind: '预运行快照', at: '2026-10-02T08:00:00Z' }),
      item({ name: 'c', kind: '备份', at: '2026-10-01T09:00:00Z',
             sameSource: false, sourceName: '别的表.xlsm' }),
    ])
    expect(screen.getAllByText('最新')).toHaveLength(1)
    expect(screen.getByText('预运行快照')).toBeTruthy()
    expect(screen.getByText('备份')).toBeTruthy()
    expect(screen.getByText('来源：别的表.xlsm')).toBeTruthy()
    expect(screen.getAllByRole('heading').map((h) => h.textContent))
      .toEqual(['2026-10-02· 2 份', '2026-10-01· 1 份'])
  })

  it('第一份是异源 ⇒ 不谎报「最新」，但仍能识别并展示它', () => {
    renderTimeline([item({ name: 'foreign', sameSource: false, sourceName: '别的表.xlsm' })])
    expect(screen.queryByText('最新')).toBeNull()
    expect(screen.getByText('来源：别的表.xlsm')).toBeTruthy()
    expect(screen.getAllByRole('button', { name: '恢复此备份' })).toHaveLength(1)
  })

  it('点第二份「恢复此备份」⇒ 只把那一份的 name 交回编排者，不直接恢复', () => {
    const { onRestore } = renderTimeline([
      item({ name: 'a', at: '2026-10-02T12:00:00Z' }),
      item({ name: 'b', at: '2026-10-01T09:00:00Z', sameSource: false,
             sourceName: '别的表.xlsm' }),
    ])
    const rows = screen.getAllByRole('button', { name: '恢复此备份' })
    fireEvent.click(rows[1])
    expect(onRestore).toHaveBeenCalledTimes(1)
    expect(onRestore).toHaveBeenCalledWith('b')
  })

  it('busy ⇒ 恢复按钮禁用（不制造第二个并发的破坏性动作）', () => {
    renderTimeline([item()], true)
    const btn = screen.getByRole('button', { name: '恢复此备份' }) as HTMLButtonElement
    expect(btn.disabled).toBe(true)
  })

  it('空清单 ⇒ 无标题、无恢复按钮（空态由上层负责）', () => {
    renderTimeline([])
    expect(screen.queryAllByRole('heading')).toHaveLength(0)
    expect(screen.queryAllByRole('button', { name: '恢复此备份' })).toHaveLength(0)
  })
})
