// 无障碍（a11y）自动护栏（2026-10-17 P1-2）。
//
// 为什么需要：本项目的 a11y 是**手工做对**的（Dialog 的焦点陷阱、初始焦点落"取消"、
// Segmented 的 roving tabindex、Hint 的 aria-describedby + role=tooltip），
// 但没有任何自动检查 —— 重构一次就可能悄悄丢掉，而**视觉上完全正常**。
// 覆盖率低从来不是问题，问题是没有判据。
//
// 判据收窄：只对 **critical / serious** 级别违规判红。
// 全量（含 moderate/minor）在 jsdom 里会有大量与真实观感无关的噪音（如颜色对比度，
// jsdom 不算真实样式），噪音守卫的下场是被加豁免、进而整体失效。
import { afterEach, describe, expect, it } from 'vitest'
import { cleanup, render } from '@testing-library/react'

import axe from 'axe-core'

import { ConfirmDialog, Segmented } from './ui'
import { Dropzone } from './blocks'
import { CommandPalette } from './CommandPalette'
import { ShortcutMap } from './ShortcutMap'

afterEach(cleanup)

/** 只保留 critical / serious —— 这两级才是"读屏用户直接用不了"。 */
async function seriousViolations(container: HTMLElement) {
  const results = await axe.run(container, {
    resultTypes: ['violations'],
    rules: {
      // jsdom 不解析真实 CSS，颜色对比度必然误报；真实对比度由设计 token 保证
      'color-contrast': { enabled: false },
    },
  })
  return results.violations
    .filter((v) => v.impact === 'critical' || v.impact === 'serious')
    .map((v) => `${v.id}: ${v.help} (${v.nodes.length} 处)`)
}

describe('a11y · 关键交互组件无 critical/serious 违规', () => {
  it('确认对话框：有 role=dialog + aria-modal + 可访问名', async () => {
    const { container } = render(
      <ConfirmDialog open title="清空全部记录？" confirmLabel="清空" onConfirm={() => {}}
                     onCancel={() => {}}>
        <p>将永久删除 6 条记录。</p>
      </ConfirmDialog>,
    )
    expect(await seriousViolations(container)).toEqual([])
  })

  it('分段控件：tablist/tab 角色与可访问名齐备', async () => {
    const { container } = render(
      <Segmented<'a' | 'b'> options={[{ value: 'a', label: '全簿重算' },
                                      { value: 'b', label: '仅刷链接' }]}
                 value="a" onChange={() => {}} ariaLabel="刷新强度" />,
    )
    expect(await seriousViolations(container)).toEqual([])
  })

  it('拖放区：role=button + 可访问名 + 键盘可达（tabindex）', async () => {
    const { container } = render(
      <Dropzone onPick={() => {}} onFiles={() => {}} />,
    )
    expect(await seriousViolations(container)).toEqual([])
  })

  // W1-6：命令面板是本项目最复杂的组合控件（combobox + listbox + activedescendant），
  // 属性一改错读屏用户就整个用不了，而画面完全正常 —— 必须纳入 axe。
  it('命令面板：combobox/listbox/option 的角色与可访问名齐备', async () => {
    const { container } = render(
      <CommandPalette
        open
        commands={[
          { id: 'a', label: '新建报表任务', group: '操作', run: () => {} },
          { id: 'b', label: '打开数据目录', group: '本机', hint: 'Alt + D', run: () => {} },
        ]}
        onClose={() => {}}
      />,
    )
    expect(await seriousViolations(container)).toEqual([])
  })

  it('快捷键地图：分节列表与模态语义无 critical/serious 违规', async () => {
    const { container } = render(<ShortcutMap open onClose={() => {}} />)
    expect(await seriousViolations(container)).toEqual([])
  })
})
