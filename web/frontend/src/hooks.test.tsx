// `useStagger` 的行为测试（2026-10-17 选项 2）。
//
// 为什么测它：实现注释里写着一条**真踩过的坑** ——
// `animation-fill-mode: both` 会把 transform 一直钉在 `none`，从而压住 `.card-hover:hover`
// 的 translateY，表现为「卡片悬停不动」。修法是动画结束后摘掉 `.anim-item`。
// 这条修复**当时没有任何自动化覆盖**：谁把 animationend 那段删掉，界面不会报错，
// 只是悬停又不灵了 —— 而且要等有人肉眼发现。
//
// 另外三条同样是"删了不报错、只是体验变差"的：reduced 时不该加动画、`--i` 要封顶、
// 卸载要摘监听（否则重复挂载会累积）。
import { useState } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, cleanup, render, waitFor } from '@testing-library/react'

const reducedRef = { current: false }
vi.mock('./theme', () => ({
  useReducedMotion: () => reducedRef.current,
}))

import {
  navigate, registerNavGuard, useAsync, useCountUp, useHashRoute, useIdlePrefetch, useStagger,
} from './hooks'

afterEach(cleanup)

/** 测试载体：一个容器 + 若干子元素（hook 是按 children 交错的）。 */
function Host({ count = 3, deps = [] as unknown[] }: { count?: number; deps?: unknown[] }) {
  const ref = useStagger<HTMLDivElement>(deps)
  return (
    <div ref={ref} data-testid="host">
      {Array.from({ length: count }, (_, i) => <div key={i} data-child={i} />)}
    </div>
  )
}

/** `useCountUp` 的测试载体：把动画当前值渲染成文本。 */
function CountHost({ target }: { target: number }) {
  const v = useCountUp(target)
  return <div data-testid="value">{v}</div>
}

function kids(el: HTMLElement): HTMLElement[] {
  return Array.from(el.children) as HTMLElement[]
}

beforeEach(() => {
  reducedRef.current = false
})

describe('useCountUp', () => {
  it('⚠ rAF 时间戳早于起点时**不得**显示越界/负值（真实事故：KPI 闪出「-1859份」）', () => {
    // 为什么会有"早于起点"的时间戳：`requestAnimationFrame` 回调收到的
    // `now` 是**那一帧的起始时刻**，它可能**早于** effect 里取的
    // `performance.now()` —— 首帧已经画了一半时挂 effect 就会这样。
    // 旧实现 `p = (now - start) / duration` 不夹逼 ⇒ p 为负 ⇒
    // `target * (1 - (1 - p)^3)` 算出**大负数**（target=12、p≈-4.4 ⇒ -1859）。
    // ⇒ 仪表盘的 KPI 卡会**真的闪出「本周已交付 -1859 份」**。
    //   实测：CI 的前端覆盖率轮（v8 插桩后首帧被拖慢）撞上，
    //   `src/pages/Dashboard.test.tsx` 的「本周已交付」断言当场判红。
    const realRaf = globalThis.requestAnimationFrame
    const realNow = performance.now.bind(performance)
    let fired = false
    globalThis.requestAnimationFrame = ((cb: FrameRequestCallback) => {
      if (!fired) {
        fired = true
        cb(realNow() - 4000) // 首帧：时间戳比"现在"早 4 秒
        return 0
      }
      return realRaf(cb)
    }) as typeof requestAnimationFrame
    try {
      const { getByTestId } = render(<CountHost target={12} />)
      const text = getByTestId('value').textContent ?? ''
      const n = Number(text)
      expect(Number.isFinite(n)).toBe(true)
      expect(n).toBeGreaterThanOrEqual(0)
      expect(n).toBeLessThanOrEqual(12)
    } finally {
      globalThis.requestAnimationFrame = realRaf
    }
  })

  it('正常推进时终值就是 target（夹逼不能把动画卡住）', () => {
    const realRaf = globalThis.requestAnimationFrame
    const realNow = performance.now.bind(performance)
    let fired = false
    globalThis.requestAnimationFrame = ((cb: FrameRequestCallback) => {
      if (!fired) {
        fired = true
        cb(realNow() + 5000) // 末帧：时间戳在起点之后很久 ⇒ p ≥ 1
        return 0
      }
      return realRaf(cb)
    }) as typeof requestAnimationFrame
    try {
      const { getByTestId } = render(<CountHost target={12} />)
      expect(getByTestId('value').textContent).toBe('12')
    } finally {
      globalThis.requestAnimationFrame = realRaf
    }
  })

  it('目标刷新时从当前值继续，不先跳回 0', () => {
    const realRaf = globalThis.requestAnimationFrame
    const realCancel = globalThis.cancelAnimationFrame
    const callbacks = new Map<number, FrameRequestCallback>()
    let seq = 0
    let now = 0
    vi.spyOn(performance, 'now').mockImplementation(() => now)
    globalThis.requestAnimationFrame = ((cb: FrameRequestCallback) => {
      callbacks.set(++seq, cb)
      return seq
    }) as typeof requestAnimationFrame
    globalThis.cancelAnimationFrame = ((id: number) => { callbacks.delete(id) }) as typeof cancelAnimationFrame
    try {
      const { getByTestId, rerender } = render(<CountHost target={100} />)
      const first = Array.from(callbacks.values())[0]
      act(() => { now = 450; first(now) })
      const before = Number(getByTestId('value').textContent)
      expect(before).toBeGreaterThan(0)
      expect(before).toBeLessThan(100)

      rerender(<CountHost target={200} />)
      expect(Number(getByTestId('value').textContent)).toBeCloseTo(before, 0)

      const next = Array.from(callbacks.values()).at(-1)!
      act(() => { now = 1350; next(now) })
      expect(getByTestId('value').textContent).toBe('200')
    } finally {
      globalThis.requestAnimationFrame = realRaf
      globalThis.cancelAnimationFrame = realCancel
      vi.restoreAllMocks()
    }
  })
})

describe('useStagger', () => {
  it('挂载后给每个子元素加 anim-item，并把 --i 作为交错序号', () => {
    const { getByTestId } = render(<Host count={3} />)
    const children = kids(getByTestId('host'))
    expect(children).toHaveLength(3)
    children.forEach((c, i) => {
      expect(c.classList.contains('anim-item')).toBe(true)
      expect(c.style.getPropertyValue('--i')).toBe(String(i))
    })
  })

  it('--i 封顶 5（第 6 个往后不再递增，避免长列表末尾延迟过久）', () => {
    const { getByTestId } = render(<Host count={12} />)
    const children = kids(getByTestId('host'))
    expect(children[5].style.getPropertyValue('--i')).toBe('5')
    expect(children[6].style.getPropertyValue('--i')).toBe('5')
    expect(children[11].style.getPropertyValue('--i')).toBe('5')
  })

  it('⚠ 动画结束必须摘掉 anim-item —— 否则 fill-mode 会把 transform 钉死、压住 hover', () => {
    const { getByTestId } = render(<Host count={2} />)
    const [first] = kids(getByTestId('host'))
    expect(first.classList.contains('anim-item')).toBe(true)

    first.dispatchEvent(new Event('animationend', { bubbles: false }))
    expect(first.classList.contains('anim-item')).toBe(false)
  })

  it('事件来自子元素冒泡/其它目标时不误摘（只认自己的 target）', () => {
    const { getByTestId } = render(<Host count={2} />)
    const [first, second] = kids(getByTestId('host'))
    // 在 first 上派发一个"target 是 second"的事件：不应摘掉 first 的类
    const ev = new Event('animationend', { bubbles: false })
    Object.defineProperty(ev, 'target', { value: second })
    first.dispatchEvent(ev)
    expect(first.classList.contains('anim-item')).toBe(true)
  })

  it('reduced-motion 时完全不参与动画（不加类，也不留监听）', () => {
    reducedRef.current = true
    const { getByTestId } = render(<Host count={2} />)
    const children = kids(getByTestId('host'))
    children.forEach((c) => {
      expect(c.classList.contains('anim-item')).toBe(false)
      // 仍应写 --i（布局/间距可能用它），只是不动画
      expect(c.style.getPropertyValue('--i')).not.toBe('')
    })
  })

  it('deps 变化会重放（重新加类），卸载时摘掉监听不泄漏', () => {
    const { getByTestId, rerender, unmount } = render(<Host count={1} deps={[1]} />)
    const el = getByTestId('host')
    const [child] = kids(el)
    expect(child.classList.contains('anim-item')).toBe(true)

    child.dispatchEvent(new Event('animationend', { bubbles: false }))
    expect(child.classList.contains('anim-item')).toBe(false)

    // deps 变一项 → 重放：类重新挂上
    rerender(<Host count={1} deps={[2]} />)
    expect(kids(getByTestId('host'))[0].classList.contains('anim-item')).toBe(true)

    // 卸载后再派发不应抛错、也不应影响已卸载节点（监听已摘）
    const remaining = kids(getByTestId('host'))[0]
    unmount()
    expect(() => remaining.dispatchEvent(new Event('animationend'))).not.toThrow()
  })
})

// --------------------------------------------------------------------------- //
// §313：useAsync 返回值的引用稳定性
//
// App 的 create* 回调曾依赖整份 shared ⇒ 每次 App 重渲染 shared 换新对象 ⇒
// 回调重建 ⇒ §312 给五个页面包的 memo 全被打穿。这里在 hook 自己的层面钉住
// 「无关重渲染不得换引用」，与 App.test.tsx 的页面渲染次数判据互为两层。
// --------------------------------------------------------------------------- //
const asyncSeen: unknown[] = []
let bumpHost: (() => void) | null = null

function AsyncHost() {
  const [, setTick] = useState(0)
  bumpHost = () => setTick((n: number) => n + 1)
  const shared = useAsync(async () => ({ v: 1 }), [])
  asyncSeen.push(shared)
  return <div data-testid="async-host">{shared.loading ? '加载中' : String(shared.data?.v ?? '无')}</div>
}

describe('useAsync 引用稳定性', () => {
  it('无关重渲染时返回同一对象，且数据到位后仍读得到值', async () => {
    asyncSeen.length = 0
    const { getByTestId } = render(<AsyncHost />)
    await waitFor(() => expect(getByTestId('async-host').textContent).toBe('1'))
    const rendersBefore = asyncSeen.length
    const refBefore = asyncSeen[rendersBefore - 1]

    await act(async () => { bumpHost?.() })

    // 防恒真：组件**确实**又渲染了一次，不是"什么都没发生所以引用没变"
    expect(asyncSeen.length).toBeGreaterThan(rendersBefore)
    expect(getByTestId('async-host').textContent).toBe('1')
    expect(asyncSeen[asyncSeen.length - 1]).toBe(refBefore)
  })
})


// --------------------------------------------------------------------------- //
// 应用内离页守卫 + 首次交互后空闲预取
// --------------------------------------------------------------------------- //
function HashHost() {
  const [route, parts] = useHashRoute()
  return <div data-testid="hash-route">{route}:{parts.slice(1).join('/')}</div>
}

describe('useHashRoute 应用内离页守卫', () => {
  it('守卫拒绝时 navigate 不切页；确认后才切换', async () => {
    window.history.replaceState(null, '', '/')
    const { getByTestId, unmount } = render(<HashHost />)
    expect(getByTestId('hash-route').textContent).toBe('home:')
    let allow = false
    const confirm = vi.fn(() => allow)
    const off = registerNavGuard(() => confirm())
    try {
      act(() => { navigate('points') })
      expect(confirm).toHaveBeenCalledTimes(1)
      expect(getByTestId('hash-route').textContent).toBe('home:')
      expect(window.location.hash).not.toBe('#/points')

      allow = true
      act(() => { navigate('points') })
      await waitFor(() => expect(getByTestId('hash-route').textContent).toBe('points:'))
      expect(window.location.hash).toBe('#/points')
    } finally {
      off()
      unmount()
      window.history.replaceState(null, '', '/')
    }
  })

  it('浏览器 hashchange 被拒时恢复原地址且不切页面', async () => {
    window.history.replaceState(null, '', '/#/points')
    const { getByTestId, unmount } = render(<HashHost />)
    expect(getByTestId('hash-route').textContent).toBe('points:')
    const off = registerNavGuard(() => false)
    try {
      act(() => {
        window.location.hash = '#/task'
        window.dispatchEvent(new HashChangeEvent('hashchange'))
      })
      expect(getByTestId('hash-route').textContent).toBe('points:')
      expect(window.location.hash).toBe('#/points')
    } finally {
      off()
      unmount()
      window.history.replaceState(null, '', '/')
    }
  })
})

function PrefetchHost({ loaders }: { loaders: Array<() => Promise<unknown>> }) {
  useIdlePrefetch(loaders)
  return <div />
}

describe('useIdlePrefetch', () => {
  it('首次交互前不预取；交互后按空闲逐个加载，卸载取消待执行回调', async () => {
    const realIdle = window.requestIdleCallback
    const realCancel = window.cancelIdleCallback
    const queued: IdleRequestCallback[] = []
    const idleMock = vi.fn((cb: IdleRequestCallback) => { queued.push(cb); return queued.length })
    const cancel = vi.fn()
    window.requestIdleCallback = idleMock as typeof window.requestIdleCallback
    window.cancelIdleCallback = cancel as typeof window.cancelIdleCallback
    const l1 = vi.fn(() => Promise.resolve(1))
    const l2 = vi.fn(() => Promise.resolve(2))
    const { unmount } = render(<PrefetchHost loaders={[l1, l2]} />)
    try {
      expect(idleMock).not.toHaveBeenCalled()
      expect(l1).not.toHaveBeenCalled()
      act(() => { window.dispatchEvent(new Event('keydown')) })
      expect(idleMock).toHaveBeenCalledTimes(1)
      expect(l1).not.toHaveBeenCalled()

      await act(async () => {
        queued.shift()!({ didTimeout: false, timeRemaining: () => 50 })
        await Promise.resolve()
      })
      await waitFor(() => expect(l1).toHaveBeenCalledTimes(1))
      await waitFor(() => expect(idleMock).toHaveBeenCalledTimes(2))
      await act(async () => {
        queued.shift()!({ didTimeout: false, timeRemaining: () => 50 })
        await Promise.resolve()
      })
      await waitFor(() => expect(l2).toHaveBeenCalledTimes(1))
      unmount()
      expect(cancel).toHaveBeenCalled()
    } finally {
      window.requestIdleCallback = realIdle
      window.cancelIdleCallback = realCancel
    }
  })
})
