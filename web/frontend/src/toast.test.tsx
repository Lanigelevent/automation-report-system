import { act, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { renderWithProviders, toastTexts } from './test/helpers'
import { type ToastOptions, useToast } from './toast'

/**
 * toast 是**全局唯一的成功/失败提示出口**（role="status" + aria-live）。
 *
 * 为什么本轮才补它自己的测试（§386）：此前只有 App.test 通过 `role="status"`
 * 间接看过文案，**组件自身的行为没人钉** —— 自动消失、堆叠上限、卸载清定时器、
 * 多行渲染。而 §385 让后端开始返回**多行整批拒绝**（最多 20 条），多行塞进
 * 单行胶囊（`inline-flex rounded-full`）会撑成巨大药丸、读不清"哪一条错了"。
 * 改它之前先把既有行为钉住，再给多行单独钉一条。
 */

const TONE_BY_TONE = { info: '', ok: 'text-ok', warn: 'text-warn', error: 'text-danger' } as const

/** 测试用触发器：把 show() 的调用参数摆到按钮上，避免每个用例都写一遍 hook。 */
function Trigger({
  msg, tone, opts, label = 'fire',
}: { msg: string; tone?: 'info' | 'ok' | 'warn' | 'error'; opts?: ToastOptions; label?: string }) {
  const { show } = useToast()
  return (
    <button type="button" onClick={() => show(msg, tone, opts)}>{label}</button>
  )
}

function fire(label = 'fire') {
  act(() => {
    screen.getByRole('button', { name: label }).click()
  })
}

beforeEach(() => {
  vi.useFakeTimers()
})

afterEach(() => {
  vi.runOnlyPendingTimers()
  vi.useRealTimers()
})

describe('toast · 既有行为（改动前先钉住，防回归）', () => {
  it('单行消息：出现在 role=status 区域，且不带多行变体类', () => {
    renderWithProviders(<Trigger msg="已保存 3 个测点" tone="ok" />)
    fire()

    expect(toastTexts().join('')).toContain('已保存 3 个测点')
    const item = document.querySelector('.toast-item')
    expect(item).not.toBeNull()
    expect(item!.classList.contains('toast-item--multiline')).toBe(false)
  })

  it('tone 落到文字颜色类（error/ok/warn/info 各自成立）', () => {
    for (const [tone, cls] of Object.entries(TONE_BY_TONE)) {
      const { unmount } = renderWithProviders(
        <Trigger msg={`t-${tone}`} tone={tone as keyof typeof TONE_BY_TONE} />,
      )
      fire()
      const span = screen.getByText(`t-${tone}`)
      if (cls) expect(span.className).toContain(cls)
      else expect(span.className).not.toMatch(/text-(ok|warn|danger)/)
      unmount()
    }
  })

  it('单行默认 2600ms 自动消失（时长不变）', () => {
    renderWithProviders(<Trigger msg="短提示" />)
    fire()
    expect(toastTexts().join('')).toContain('短提示')

    act(() => { vi.advanceTimersByTime(2599) })
    expect(toastTexts().join('')).toContain('短提示')     // 还没到点
    act(() => { vi.advanceTimersByTime(1) })
    expect(toastTexts().join('')).not.toContain('短提示')  // 到点消失
  })

  it('堆叠上限 3 条：连发 4 条只保留最后 3 条（最早那条被挤掉）', () => {
    // 同一棵树里连点 4 次（每次点之前改文案不方便，故用计数式消息）
    let n = 0
    function SeqTrigger() {
      const { show } = useToast()
      return <button type="button" onClick={() => show(`m${++n}`)}>fire</button>
    }
    renderWithProviders(<SeqTrigger />)
    fire(); fire(); fire(); fire()

    const items = document.querySelectorAll('.toast-item')
    expect(items.length).toBe(3)                       // 上限 3，不是 4
    const txt = toastTexts().join('')
    expect(txt).toContain('m2')                        // 最后 3 条 = m2/m3/m4
    expect(txt).toContain('m3')
    expect(txt).toContain('m4')
    expect(txt).not.toContain('m1')                    // 最早那条被挤掉
  })

  it('卸载后推进定时器不抛错（定时器随 Provider 卸载被清）', () => {
    const { unmount } = renderWithProviders(<Trigger msg="要消失的" />)
    fire()
    unmount()
    // 关键：Provider 已卸载，若定时器没清就会对已卸载组件 setState ⇒ jsdom 已拆 ⇒ 抛错
    expect(() => act(() => { vi.advanceTimersByTime(5000) })).not.toThrow()
  })

  it('带 action 的 toast：点按钮后先移除该条、再执行回调（且只执行一次）', () => {
    const onClick = vi.fn()
    function ActionTrigger() {
      const { show } = useToast()
      return (
        <button
          type="button"
          onClick={() => show('已删除 1 个批次', 'ok', { action: { label: '撤销', onClick } })}
        >fire
        </button>
      )
    }
    renderWithProviders(<ActionTrigger />)
    fire()
    expect(toastTexts().join('')).toContain('已删除 1 个批次')

    act(() => { screen.getByRole('button', { name: '撤销' }).click() })
    expect(onClick).toHaveBeenCalledTimes(1)
    expect(toastTexts().join('')).not.toContain('已删除 1 个批次')  // toast 被摘掉
  })
})

describe('toast · 多行报错（§386：整批拒绝最多 20 行，单行胶囊装不下）', () => {
  const MULTI = '逐测点参数不合法，未写入任何内容：\n垂直位移/P1 的 alarm 不是数字（abc）\n垂直位移/P2 的 alarm 必须是有限数（nan）'

  it('多行消息带 toast-item--multiline 变体类（换成可换行的块状样式）', () => {
    renderWithProviders(<Trigger msg={MULTI} tone="error" />)
    fire()

    const item = document.querySelector('.toast-item')
    expect(item).not.toBeNull()
    expect(item!.classList.contains('toast-item--multiline')).toBe(true)
    // 换行必须被保留（否则 20 条挤成一行，等于没提示）
    expect(toastTexts().join('')).toContain('\n')
    expect(toastTexts().join('')).toContain('P2 的 alarm 必须是有限数')
  })

  it('多行默认停留更久（8000ms）：2600ms 时还在，8000ms 后才消失', () => {
    renderWithProviders(<Trigger msg={MULTI} tone="error" />)
    fire()

    act(() => { vi.advanceTimersByTime(2600) })
    expect(toastTexts().join('')).toContain('P1 的 alarm 不是数字')   // 单行时长已过，多行仍在
    act(() => { vi.advanceTimersByTime(5400) })                       // 累计 8000
    expect(toastTexts().join('')).not.toContain('P1 的 alarm 不是数字')
  })

  it('显式 durationMs 优先于多行默认时长（调用方可覆盖）', () => {
    renderWithProviders(<Trigger msg={MULTI} tone="error" opts={{ durationMs: 1000 }} />)
    fire()
    act(() => { vi.advanceTimersByTime(1000) })
    expect(toastTexts().join('')).not.toContain('P1 的 alarm')
  })
})
