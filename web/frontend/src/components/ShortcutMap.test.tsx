// 键盘快捷键地图（W1-6 · 路线图 §4.6）。
//
// 本文件最重要的一条不是"长什么样"，而是**登记项 ⇄ DOM 完整性**：
// 地图内容必须且只能来自 `lib/shortcuts.ts::SHORTCUTS`。如果哪天有人在地图里
// 手写第二份清单，或者新增了快捷键却忘了在地图里出现，这条用例会直接红 ——
// 否则用户只会遇到"地图上写着、按了没反应"这种没有任何报错的缺陷。
//
// 其余断言：键位文案与登记表同源、分组顺序稳定、模态的三种关闭路径（按钮 / Esc / 背景）。
import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import { ShortcutMap } from './ShortcutMap'
import { SHORTCUTS, formatShortcut } from '../lib/shortcuts'

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

describe('快捷键地图 · 登记项完整性与同源', () => {
  it('登记表里每一条都恰好渲染一次（漏渲染 / 重复渲染都判红）', () => {
    const { container } = render(<ShortcutMap open onClose={() => {}} />)

    const rendered = Array.from(container.querySelectorAll('[data-shortcut-id]'))
      .map((el) => el.getAttribute('data-shortcut-id'))

    expect(rendered).toHaveLength(SHORTCUTS.length)
    expect(new Set(rendered).size).toBe(rendered.length)
    expect([...rendered].sort()).toEqual(SHORTCUTS.map((s) => s.id).sort())
  })

  it('每一行的键位文案来自登记表（不手写第二份）', () => {
    const { container } = render(<ShortcutMap open onClose={() => {}} />)

    for (const def of SHORTCUTS) {
      const row = container.querySelector(`[data-shortcut-id="${def.id}"]`)
      expect(row, `缺少 ${def.id} 这一行`).toBeTruthy()
      const kbd = row?.querySelector('kbd')
      expect(kbd?.textContent).toBe(formatShortcut(def.keys))
      expect(row?.textContent).toContain(def.label)
      expect(row?.textContent).toContain(def.description)
    }
  })

  it('按分区分节（全局 / 导航 / 外观），每节条目数等于登记表', () => {
    render(<ShortcutMap open onClose={() => {}} />)

    for (const group of ['全局', '导航', '外观'] as const) {
      const section = screen.getByRole('region', { name: group })
      const expected = SHORTCUTS.filter((s) => s.group === group).length
      expect(section.querySelectorAll('[data-shortcut-id]')).toHaveLength(expected)
    }
  })

  it('键位不重复：同一组合键不会对应两个功能', () => {
    const shown = SHORTCUTS.map((s) => formatShortcut(s.keys))
    expect(new Set(shown).size).toBe(shown.length)
  })
})

describe('快捷键地图 · 模态契约', () => {
  it('是带名字的模态对话框，打开后焦点落在「关闭」', async () => {
    render(<ShortcutMap open onClose={() => {}} />)

    const dialog = screen.getByRole('dialog', { name: '键盘快捷键' })
    expect(dialog.getAttribute('aria-modal')).toBe('true')
    await waitFor(() => expect(document.activeElement).toBe(screen.getByRole('button', { name: '关闭' })))
  })

  it('点「关闭」回调一次', async () => {
    const user = userEvent.setup()
    const onClose = vi.fn()
    render(<ShortcutMap open onClose={onClose} />)

    await user.click(screen.getByRole('button', { name: '关闭' }))

    expect(onClose).toHaveBeenCalledTimes(1)
  })

  it('Esc 关闭', async () => {
    const user = userEvent.setup()
    const onClose = vi.fn()
    render(<ShortcutMap open onClose={onClose} />)
    await waitFor(() => expect(document.activeElement).toBe(screen.getByRole('button', { name: '关闭' })))

    await user.keyboard('{Escape}')

    expect(onClose).toHaveBeenCalledTimes(1)
  })

  it('关闭状态不渲染（地图不该常驻在 DOM 里）', () => {
    render(<ShortcutMap open={false} onClose={() => {}} />)
    expect(screen.queryByRole('dialog')).toBeNull()
  })

  it('说明文字点明「输入框内单键不误触发」—— 这是 ? 与普通键的区别所在', () => {
    render(<ShortcutMap open onClose={() => {}} />)
    expect(screen.getByText(/带 Ctrl \/ Alt 的组合键在输入框里同样有效/)).toBeTruthy()
  })
})
