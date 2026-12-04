// 命令面板行为测试（W1-6 · 路线图 §4.2）。
//
// 为什么值得单独一套：命令面板是**键盘用户的主入口**，而它的失败模式几乎都不可见 ——
// 过滤把要的命令滤掉、回车执行了错误的那一条、禁用项被选中后"点了没反应"、
// 面板开着却把焦点漏到背景页。这些都是"看起来正常、用起来不能用"的缺陷。
//
// 断言策略：只断言用户可见后果（条目出现/消失、aria-selected、执行回调、面板是否关闭），
// 不断言内部 state、不做 DOM 快照。正反成对：有匹配 vs 无匹配、可用 vs 禁用、
// 键入 vs IME 组字、Esc vs Enter。
import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import { CommandPalette, type PaletteCommand } from './CommandPalette'

/** 造一组覆盖「可用 / 禁用 / 分组 / 关键词」的命令。 */
function makeCommands(over: { disabledRerun?: boolean } = {}): {
  commands: PaletteCommand[]
  calls: string[]
} {
  const calls: string[] = []
  const run = (id: string) => () => { calls.push(id) }
  const commands: PaletteCommand[] = [
    { id: 'new-task', label: '新建报表任务', group: '操作', hint: '去数据导入', run: run('new-task') },
    {
      id: 'rerun', label: '重跑某一期', group: '操作', keywords: '历史 期次',
      disabled: over.disabledRerun, disabledReason: over.disabledRerun ? '没有可用汇总表' : undefined,
      run: run('rerun'),
    },
    { id: 'theme', label: '切换外观主题', group: '外观', hint: 'Alt + T', run: run('theme') },
    { id: 'open-data', label: '打开数据目录', group: '本机', run: run('open-data') },
  ]
  return { commands, calls }
}

function renderPalette(
  opts: { open?: boolean; disabledRerun?: boolean } = {},
): { calls: string[]; onClose: ReturnType<typeof vi.fn>; commands: PaletteCommand[] } {
  const { commands, calls } = makeCommands(opts)
  const onClose = vi.fn()
  render(<CommandPalette open={opts.open ?? true} commands={commands} onClose={onClose} />)
  return { calls, onClose, commands }
}

/** 当前被标记为选中的命令文案（没有选中时返回 null）。 */
function activeLabel(): string | null {
  const active = screen.queryAllByRole('option').filter((o) => o.getAttribute('aria-selected') === 'true')
  if (active.length === 0) return null
  return active[0].textContent ?? ''
}

async function input(): Promise<HTMLInputElement> {
  const el = screen.getByRole('combobox', { name: '搜索命令' }) as HTMLInputElement
  // 初始焦点是异步落的（useDialogA11y 延后一拍），等它到位再开始敲
  await waitFor(() => expect(document.activeElement).toBe(el))
  return el
}

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

describe('命令面板 · 结构与可访问性', () => {
  it('打开后是带名字的模态对话框，焦点自动落在搜索框', async () => {
    renderPalette()

    const dialog = screen.getByRole('dialog', { name: '命令面板' })
    expect(dialog.getAttribute('aria-modal')).toBe('true')
    await input()
  })

  it('combobox 的 aria-controls 指向真实存在的 listbox（不悬空）', () => {
    renderPalette()
    const box = screen.getByRole('combobox', { name: '搜索命令' })
    const listId = box.getAttribute('aria-controls')
    expect(listId).toBeTruthy()
    expect(document.getElementById(listId as string)).toBeTruthy()
    expect(document.getElementById(listId as string)?.getAttribute('role')).toBe('listbox')
  })

  it('按分组列出全部命令，group 容器带可访问名', () => {
    renderPalette()

    expect(screen.getAllByRole('option')).toHaveLength(4)
    for (const name of ['操作', '外观', '本机']) {
      const group = screen.getByRole('group', { name })
      expect(within(group).getAllByRole('option').length).toBeGreaterThan(0)
    }
  })

  it('打开时只有第一项被标记选中，且 activedescendant 指向它', () => {
    renderPalette()

    expect(activeLabel()).toContain('新建报表任务')
    const box = screen.getByRole('combobox', { name: '搜索命令' })
    const activeId = box.getAttribute('aria-activedescendant')
    expect(activeId).toBeTruthy()
    expect(document.getElementById(activeId as string)?.textContent).toContain('新建报表任务')
  })

  it('关闭状态不渲染任何东西（不占 DOM、不拦事件）', () => {
    renderPalette({ open: false })
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(screen.queryByRole('combobox')).toBeNull()
  })
})

describe('命令面板 · 过滤', () => {
  it('键入中文只留匹配项，其余消失', async () => {
    const user = userEvent.setup()
    renderPalette()
    await user.type(await input(), '主题')

    expect(screen.getAllByRole('option')).toHaveLength(1)
    expect(activeLabel()).toContain('切换外观主题')
  })

  it('关键词参与搜索（用户记得"期次"却不记得命令全名时也能找到）', async () => {
    const user = userEvent.setup()
    renderPalette()
    await user.type(await input(), '期次')

    expect(screen.getAllByRole('option')).toHaveLength(1)
    expect(activeLabel()).toContain('重跑某一期')
  })

  it('无匹配时给出空态说明，listbox 仍在（aria-controls 不悬空）', async () => {
    const user = userEvent.setup()
    renderPalette()
    await user.type(await input(), '绝对不存在的命令')

    expect(screen.queryAllByRole('option')).toHaveLength(0)
    expect(screen.getByRole('status').textContent).toContain('没有匹配「绝对不存在的命令」的命令')
    expect(screen.getByRole('listbox', { name: '可用命令' })).toBeTruthy()
  })

  it('空态下按回车什么也不执行（不会误触上一条命令）', async () => {
    const user = userEvent.setup()
    const { calls, onClose } = renderPalette()
    await user.type(await input(), '绝对不存在的命令')
    await user.keyboard('{Enter}')

    expect(calls).toEqual([])
    expect(onClose).not.toHaveBeenCalled()
  })

  it('重新打开时清空上次的查询（上次搜的东西不该留在下一次）', async () => {
    const user = userEvent.setup()
    const { commands, calls } = makeCommands()
    const onClose = vi.fn()
    const { rerender } = render(<CommandPalette open commands={commands} onClose={onClose} />)
    const box = await input()
    await user.type(box, '主题')
    expect(screen.getAllByRole('option')).toHaveLength(1)

    rerender(<CommandPalette open={false} commands={commands} onClose={onClose} />)
    rerender(<CommandPalette open commands={commands} onClose={onClose} />)

    expect((screen.getByRole('combobox', { name: '搜索命令' }) as HTMLInputElement).value).toBe('')
    expect(screen.getAllByRole('option')).toHaveLength(4)
    expect(calls).toEqual([])
  })
})

describe('命令面板 · 键盘导航', () => {
  it('↓ 逐项下移，末尾绕回第一项', async () => {
    const user = userEvent.setup()
    renderPalette()
    await input()

    await user.keyboard('{ArrowDown}')
    expect(activeLabel()).toContain('重跑某一期')
    await user.keyboard('{ArrowDown}{ArrowDown}')
    expect(activeLabel()).toContain('打开数据目录')
    await user.keyboard('{ArrowDown}')
    expect(activeLabel()).toContain('新建报表任务')
  })

  it('↑ 从第一项绕到末项', async () => {
    const user = userEvent.setup()
    renderPalette()
    await input()

    await user.keyboard('{ArrowUp}')
    expect(activeLabel()).toContain('打开数据目录')
  })

  it('Home / End 直达首尾（长列表里不用按几十次）', async () => {
    const user = userEvent.setup()
    renderPalette()
    await input()

    await user.keyboard('{End}')
    expect(activeLabel()).toContain('打开数据目录')
    await user.keyboard('{Home}')
    expect(activeLabel()).toContain('新建报表任务')
  })

  it('Enter 先关面板再执行（浮层不该挡在执行结果前面）', async () => {
    const user = userEvent.setup()
    const events: string[] = []
    const commands: PaletteCommand[] = [
      { id: 'a', label: '甲命令', group: '操作', run: () => events.push('run:a') },
      { id: 'b', label: '乙命令', group: '操作', run: () => events.push('run:b') },
    ]
    render(<CommandPalette open commands={commands} onClose={() => events.push('close')} />)
    await input()
    await user.keyboard('{ArrowDown}{Enter}')

    // 选中第二项（乙），并且「关闭」发生在「执行」之前
    expect(events).toEqual(['close', 'run:b'])
  })

  it('点击条目同样执行并关闭', async () => {
    const user = userEvent.setup()
    const { calls, onClose } = renderPalette()

    await user.click(screen.getByText('切换外观主题'))

    expect(calls).toEqual(['theme'])
    expect(onClose).toHaveBeenCalledTimes(1)
  })

  it('Esc 关闭面板', async () => {
    const user = userEvent.setup()
    const { onClose } = renderPalette()
    await input()

    await user.keyboard('{Escape}')

    expect(onClose).toHaveBeenCalledTimes(1)
  })

  it('IME 组字中的回车属于输入法，不执行命令', async () => {
    renderPalette()
    const box = await input()

    fireEvent.keyDown(box, { key: 'Enter', isComposing: true })

    // 断言没执行：面板仍在（真实执行会先 onClose）
    expect(screen.getByRole('dialog', { name: '命令面板' })).toBeTruthy()
  })
})

describe('命令面板 · 不可用命令', () => {
  it('禁用的命令仍然展示并写明原因（隐藏会让用户以为功能不存在）', () => {
    renderPalette({ disabledRerun: true })

    const rerun = screen.getAllByRole('option').find((o) => o.textContent?.includes('重跑某一期'))
    expect(rerun).toBeTruthy()
    expect(rerun?.getAttribute('aria-disabled')).toBe('true')
    expect(rerun?.textContent).toContain('没有可用汇总表')
  })

  it('方向键跳过禁用项（选中一个按 Enter 没反应的项是最差的手感）', async () => {
    const user = userEvent.setup()
    renderPalette({ disabledRerun: true })
    await input()

    await user.keyboard('{ArrowDown}')
    expect(activeLabel()).toContain('切换外观主题')
  })

  it('点禁用项什么也不发生：不执行、也不关面板', async () => {
    const user = userEvent.setup()
    const { calls, onClose } = renderPalette({ disabledRerun: true })

    await user.click(screen.getByText('重跑某一期'))

    expect(calls).toEqual([])
    expect(onClose).not.toHaveBeenCalled()
  })

  it('全部禁用时没有选中项、Enter 不执行', async () => {
    const user = userEvent.setup()
    const calls: string[] = []
    const commands: PaletteCommand[] = [
      { id: 'a', label: '甲', group: '操作', disabled: true, disabledReason: '不可用', run: () => calls.push('a') },
      { id: 'b', label: '乙', group: '操作', disabled: true, disabledReason: '不可用', run: () => calls.push('b') },
    ]
    render(<CommandPalette open commands={commands} onClose={() => {}} />)
    await input()

    expect(activeLabel()).toBeNull()
    await user.keyboard('{Enter}')
    expect(calls).toEqual([])
  })
})

describe('命令面板 · 焦点陷阱', () => {
  it('Tab 从最后一个可聚焦元素绕回搜索框', async () => {
    const user = userEvent.setup()
    renderPalette()
    const box = await input()
    const close = screen.getByRole('button', { name: '关闭' })
    close.focus()

    await user.tab()

    expect(document.activeElement).toBe(box)
  })

  it('Shift+Tab 从搜索框绕到最后一个可聚焦元素', async () => {
    const user = userEvent.setup()
    renderPalette()
    await input()

    await user.keyboard('{Shift>}{Tab}{/Shift}')

    expect(document.activeElement).toBe(screen.getByRole('button', { name: '关闭' }))
  })
})
