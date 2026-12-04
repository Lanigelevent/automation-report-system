// 全局快捷键登记表与匹配规则（W1-6 · 路线图 §4.6）。
//
// 为什么这份测试重要：快捷键的失败模式全都是**静默**的 —— 按了没反应、输入框里
// 打字被吞掉、按 Alt+1 却跳错页，界面上都不会报错。这里把「登记表 ⇄ 匹配规则 ⇄ 分发」
// 三段分别钉住：
//   · 匹配规则：修饰键必须精确、repeat/IME 不抢、输入框里单键不误触；
//   · 分发：每登记一项就真的有一处理器被调到（反例：一个都没调 / 调错人）；
//   · 登记表自身：id 与键位唯一 —— 否则两个处理器会互相覆盖，且难查。
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { Mock } from 'vitest'
import { cleanup, render } from '@testing-library/react'

import {
  SHORTCUTS,
  formatShortcut,
  isTypingTarget,
  matchesShortcut,
  parseShortcut,
  useGlobalShortcuts,
  type ShortcutId,
} from './shortcuts'

/** 构造一个键盘事件（不派发，只用于 matchesShortcut 判定）。 */
function keyEvent(key: string, init: KeyboardEventInit = {}): KeyboardEvent {
  return new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true, ...init })
}

/** 把登记项的规范串还原成「真实按键事件」。 */
function eventOf(keys: string): KeyboardEvent {
  const p = parseShortcut(keys)
  return keyEvent(p.key, {
    ctrlKey: p.mod || p.ctrl,
    metaKey: p.meta,
    altKey: p.alt,
    shiftKey: p.shift,
  })
}

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

describe('parseShortcut', () => {
  it('拆出主键与修饰键（mod 单独标记，不混同 ctrl）', () => {
    expect(parseShortcut('mod+k')).toMatchObject({ key: 'k', mod: true, ctrl: false, alt: false })
    expect(parseShortcut('alt+1')).toMatchObject({ key: '1', alt: true, mod: false })
    expect(parseShortcut('ctrl+shift+k')).toMatchObject({ key: 'k', ctrl: true, shift: true })
  })

  it('符号键原样保留（? 不是修饰键）', () => {
    expect(parseShortcut('?')).toMatchObject({ key: '?', mod: false, shift: false })
  })

  it('大小写不敏感：MOD+K 与 mod+k 等价（CapsLock 不该让快捷键失效）', () => {
    expect(parseShortcut('MOD+K')).toEqual(parseShortcut('mod+k'))
  })
})

describe('matchesShortcut · 修饰键精确匹配', () => {
  it('mod+k 同时认 Ctrl+K 与 ⌘+K', () => {
    expect(matchesShortcut('mod+k', keyEvent('k', { ctrlKey: true }))).toBe(true)
    expect(matchesShortcut('mod+k', keyEvent('k', { metaKey: true }))).toBe(true)
  })

  it('反例：单按 k 不算，多按 Alt 也不算（多一个修饰键就是另一个意图）', () => {
    expect(matchesShortcut('mod+k', keyEvent('k'))).toBe(false)
    expect(matchesShortcut('mod+k', keyEvent('k', { ctrlKey: true, altKey: true }))).toBe(false)
  })

  it('mod+k 不匹配 Ctrl+Shift+K（Shift 对字母主键是严格判据）', () => {
    expect(matchesShortcut('mod+k', keyEvent('k', { ctrlKey: true, shiftKey: true }))).toBe(false)
  })

  it('字母主键大小写不敏感：Ctrl+K 的事件 key 是 "K" 也命中', () => {
    expect(matchesShortcut('mod+k', keyEvent('K', { ctrlKey: true }))).toBe(true)
  })

  it('符号主键允许 Shift：多数键盘上 ? 本来就要按 Shift', () => {
    expect(matchesShortcut('?', keyEvent('?', { shiftKey: true }))).toBe(true)
  })

  it('repeat 不匹配（按住 Ctrl+K 不该让面板反复开合）', () => {
    expect(matchesShortcut('mod+k', keyEvent('k', { ctrlKey: true, repeat: true }))).toBe(false)
  })

  it('显式 ctrl / meta 才是硬要求：写成 ctrl+k 时按 ⌘+K 不算', () => {
    // `mod` 是平台等价物（Ctrl 或 ⌘ 都认）；显式 `ctrl` / `meta` 必须**字面**命中。
    expect(matchesShortcut('ctrl+k', keyEvent('k', { ctrlKey: true }))).toBe(true)
    expect(matchesShortcut('ctrl+k', keyEvent('k', { metaKey: true }))).toBe(false)
    expect(matchesShortcut('meta+k', keyEvent('k', { metaKey: true }))).toBe(true)
    expect(matchesShortcut('meta+k', keyEvent('k', { ctrlKey: true }))).toBe(false)
  })

  it('空主键（只有修饰符）不匹配任何事件（防止登记表里写出 "ctrl+"）', () => {
    expect(matchesShortcut('ctrl+', keyEvent('', { ctrlKey: true }))).toBe(false)
  })

  it('IME 组字中不匹配（那是输入法在吃键，不是快捷键）', () => {
    expect(matchesShortcut('mod+k', keyEvent('k', { ctrlKey: true, isComposing: true }))).toBe(false)
  })
})

describe('matchesShortcut · 输入框边界', () => {
  /** 从指定元素派发事件（派发后 e.target 就是它）—— 与真实按键的 target 一致。 */
  function dispatchOn(target: HTMLElement, ev: KeyboardEvent): KeyboardEvent {
    target.dispatchEvent(ev)
    return ev
  }

  it('输入框里打 ? 是输入问号，不触发快捷键地图', () => {
    const input = document.createElement('input')
    expect(matchesShortcut('?', keyEvent('?', { shiftKey: true }))).toBe(true)
    // 事件目标决定判定：同一个事件从 input 里派发就不该命中
    expect(matchesShortcut('?', dispatchOn(input, keyEvent('?', { shiftKey: true })))).toBe(false)
  })

  it('带修饰的组合键在输入框里仍然有效（Ctrl+K 在搜索框里也要能关面板）', () => {
    const input = document.createElement('input')
    expect(matchesShortcut('mod+k', dispatchOn(input, keyEvent('k', { ctrlKey: true })))).toBe(true)
    expect(matchesShortcut('alt+1', dispatchOn(input, keyEvent('1', { altKey: true })))).toBe(true)
  })

  it('isTypingTarget 认 input/textarea/select，不认普通按钮', () => {
    expect(isTypingTarget(document.createElement('input'))).toBe(true)
    expect(isTypingTarget(document.createElement('textarea'))).toBe(true)
    expect(isTypingTarget(document.createElement('select'))).toBe(true)
    expect(isTypingTarget(document.createElement('button'))).toBe(false)
    expect(isTypingTarget(null)).toBe(false)
  })
})

describe('formatShortcut', () => {
  it('非 Mac 平台显示 Ctrl / Alt（交付形态是 Windows）', () => {
    expect(formatShortcut('mod+k')).toBe('Ctrl + K')
    expect(formatShortcut('alt+t')).toBe('Alt + T')
    expect(formatShortcut('ctrl+shift+k')).toBe('Ctrl + Shift + K')
  })

  it('符号键原样展示，不补 Shift', () => {
    expect(formatShortcut('?')).toBe('?')
  })

  // §392：下面四条补的是**此前零覆盖**的分支。它们都有真实用户场景：
  //   · 空格主键（播放/暂停类）显示成 "Space"，不能显示成一个看不见的空格；
  //   · 显式写 `meta`（⌘）而不是 `mod` —— 跨平台文档里会这么标，不能当成同一个字符串；
  //   · Mac 平台要把 Ctrl 显示成 ⌘、Alt 显示成 ⌥，否则 Mac 开发者照着显示按不出来。
  it('空格主键**当前无法表达**：parseShortcut 会过滤纯空白段 ⇒ 显示成 "Alt + "', () => {
    // 🔴 这是已知边界，不是断言"正确"：`parseShortcut` 用 `.map(trim).filter(Boolean)`
    // 把纯空白主键过滤掉了 ⇒ `formatShortcut` 里 `p.key === ' ' ? 'Space'` 是**死分支**。
    // 登记表目前没有空格键，所以没有用户可见影响；将来若要加（播放/暂停类），
    // **必须同时改 parseShortcut**，否则会得到一个永远不命中的快捷键且毫无报错。
    expect(formatShortcut('alt+ ')).toBe('Alt + ')
    // 多字符主键原样保留（F5 / Enter 这类）
    expect(formatShortcut('mod+F5')).toBe('Ctrl + F5')
  })

  it('显式 meta 与 mod 是两回事：非 Mac 上 meta 显示 ⌘、mod 显示 Ctrl', () => {
    // parseShortcut 里 `mod` 与 `meta` 走不同分支（前者是平台等价物、后者是字面 ⌘）
    expect(formatShortcut('meta+k')).toBe('⌘ + K')
    expect(formatShortcut('mod+k')).toBe('Ctrl + K')
    // 重复修饰符（mod+ctrl）不能让 Ctrl 出现两次，也不能把它当主键
    expect(formatShortcut('mod+ctrl+k')).toBe('Ctrl + K')
  })

  it('Mac 平台：mod→⌘、alt→⌥（开发机是 Mac 时显示必须跟着变）', () => {
    const desc = Object.getOwnPropertyDescriptor(navigator, 'platform')
    Object.defineProperty(navigator, 'platform', { value: 'MacIntel', configurable: true })
    try {
      expect(formatShortcut('mod+k')).toBe('⌘ + K')
      expect(formatShortcut('alt+1')).toBe('⌥ + 1')
    } finally {
      if (desc) Object.defineProperty(navigator, 'platform', desc)
      else Object.defineProperty(navigator, 'platform', { value: '', configurable: true })
    }
  })
})

describe('登记表自身', () => {
  it('id 唯一 —— 两个同 id 会让后一个处理器覆盖前一个', () => {
    const ids = SHORTCUTS.map((s) => s.id)
    expect(new Set(ids).size).toBe(ids.length)
  })

  it('键位唯一 —— 两个功能抢同一个按键时，只有一个会被调到', () => {
    const keys = SHORTCUTS.map((s) => s.keys)
    expect(new Set(keys).size).toBe(keys.length)
  })

  it('每一项都有可读的标签、说明与可用主键', () => {
    for (const s of SHORTCUTS) {
      expect(s.label.trim()).not.toBe('')
      expect(s.description.trim()).not.toBe('')
      expect(parseShortcut(s.keys).key).not.toBe('')
      expect(['全局', '导航', '外观']).toContain(s.group)
    }
  })

  it('八项全部登记（新增功能必须同步登记表，否则键盘地图看不见它）', () => {
    const expected: ShortcutId[] = [
      'palette.open', 'help.open',
      'nav.home', 'nav.import', 'nav.task', 'nav.system',
      'nav.points',
      'theme.cycle', 'density.toggle',
    ]
    expect(SHORTCUTS.map((s) => s.id).sort()).toEqual([...expected].sort())
  })
})

// --------------------------------------------------------------------------- //
// useGlobalShortcuts：每个登记项都必须真的分发到**它自己的**处理器
// --------------------------------------------------------------------------- //
function Harness({ handlers }: { handlers: Record<ShortcutId, () => void> }) {
  useGlobalShortcuts(handlers)
  return <input aria-label="任意输入框" />
}

// 【2026-11-19 · vitest 5 升级】vi.fn() 的返回类型在 v5 收紧为
// Mock<Procedure | Constructable>，不再隐式匹配 () => void；显式标注
// Mock<() => void> 并给 vi.fn 传类型参数，既过 tsc 又保留 mock 断言能力。
function handlersSpy(): Record<ShortcutId, Mock<() => void>> {
  const out = {} as Record<ShortcutId, Mock<() => void>>
  for (const s of SHORTCUTS) out[s.id] = vi.fn<() => void>()
  return out
}

describe('useGlobalShortcuts', () => {
  it('登记表里每一项都只触发自己的处理器（逐项遍历，漏绑/错绑必红）', () => {
    const handlers = handlersSpy()
    render(<Harness handlers={handlers} />)

    for (const def of SHORTCUTS) {
      for (const fn of Object.values(handlers)) fn.mockClear()
      const ev = eventOf(def.keys)
      document.dispatchEvent(ev)

      expect(handlers[def.id], `${def.keys} 应触发 ${def.id}`).toHaveBeenCalledTimes(1)
      const others = Object.entries(handlers)
        .filter(([id]) => id !== def.id)
        .filter(([, fn]) => fn.mock.calls.length > 0)
        .map(([id]) => id)
      expect(others, `${def.keys} 误触发了别的处理器`).toEqual([])
      // 命中后必须拦住浏览器默认行为（否则 Alt+1 会被 WebView 当成菜单快捷键）
      expect(ev.defaultPrevented).toBe(true)
    }
  })

  it('未登记的按键一个处理器都不调（守卫不能"见键就触发"）', () => {
    const handlers = handlersSpy()
    render(<Harness handlers={handlers} />)

    document.dispatchEvent(keyEvent('k', { ctrlKey: true, shiftKey: true }))
    document.dispatchEvent(keyEvent('x', { altKey: true }))

    for (const [id, fn] of Object.entries(handlers)) {
      expect(fn, `${id} 不该被触发`).not.toHaveBeenCalled()
    }
  })

  it('输入框里打 ? 不触发快捷键地图（用户是在输入问号）', () => {
    const handlers = handlersSpy()
    render(<Harness handlers={handlers} />)
    const input = document.querySelector('input') as HTMLInputElement
    input.focus()

    input.dispatchEvent(keyEvent('?', { shiftKey: true }))

    expect(handlers['help.open']).not.toHaveBeenCalled()
  })

  it('重渲染换了处理器后走**新**闭包（监听器不重装，也不会调旧函数）', () => {
    const first = handlersSpy()
    const second = handlersSpy()
    const { rerender } = render(<Harness handlers={first} />)
    document.dispatchEvent(eventOf('mod+k'))
    expect(first['palette.open']).toHaveBeenCalledTimes(1)

    rerender(<Harness handlers={second} />)
    document.dispatchEvent(eventOf('mod+k'))

    expect(first['palette.open']).toHaveBeenCalledTimes(1)
    expect(second['palette.open']).toHaveBeenCalledTimes(1)
  })

  it('卸载后不再响应（监听器随组件解绑，不留下全局副作用）', () => {
    const handlers = handlersSpy()
    const { unmount } = render(<Harness handlers={handlers} />)
    unmount()

    document.dispatchEvent(eventOf('mod+k'))

    expect(handlers['palette.open']).not.toHaveBeenCalled()
  })
})
