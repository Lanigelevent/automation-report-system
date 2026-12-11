// ui.tsx · 确认对话框的可访问性契约 / 角标提示 / 分段控件的键盘模式（2026-10-17 O2 补测）。
//
// 覆盖率扫描：Dialog 的 ESC 与 **Tab 焦点陷阱**（2026-10-06 F8 修复）、Hint 的开合与
// 「下方放不下翻到上方」、Segmented 的方向键（F9 修复）**全部零覆盖**。
// 这三件事都是"改了也看不出来、坏了用户很难描述"的类型：
//   · 焦点能游走出模态 → 键盘用户按 Tab 会跑到背后的页面上（视觉上完全正常）；
//   · busy 时被 ESC 关掉 → 正在执行的不可撤销操作被半途关窗；
//   · 提示贴底时向上翻 → 否则提示被顶到屏幕外，用户以为没反应。
import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, screen, waitFor } from '@testing-library/react'

import { Card, Chip, ConfirmDialog, Hint, Pagination, Segmented } from './ui'
import { renderWithProviders } from '../test/helpers'

afterEach(() => {
  cleanup()
  document.body.style.overflow = ''
  vi.clearAllMocks()
})

function renderDialog(over: { busy?: boolean } = {}) {
  const onConfirm = vi.fn()
  const onCancel = vi.fn()
  const r = renderWithProviders(
    <ConfirmDialog open title="删除这个数据批次？" busy={over.busy}
                   onConfirm={onConfirm} onCancel={onCancel}>
      <p>将删除 12 条记录，不可恢复。</p>
    </ConfirmDialog>,
  )
  return { ...r, onConfirm, onCancel }
}

describe('ConfirmDialog · ESC 与忙碌保护', () => {
  it('ESC 关闭（走 onCancel，不是 onConfirm）', () => {
    const { onCancel, onConfirm } = renderDialog()
    fireEvent.keyDown(document, { key: 'Escape' })
    expect(onCancel).toHaveBeenCalledTimes(1)
    expect(onConfirm).not.toHaveBeenCalled()
  })

  it('⚠ 执行中（busy）ESC 不得关闭 —— 不可撤销操作不能被半途关窗', () => {
    const { onCancel } = renderDialog({ busy: true })
    fireEvent.keyDown(document, { key: 'Escape' })
    expect(onCancel).not.toHaveBeenCalled()
  })

  it('执行中点遮罩也不关闭', () => {
    const { onCancel, container } = renderDialog({ busy: true })
    fireEvent.click(container.querySelector('[aria-hidden="true"]') as HTMLElement)
    expect(onCancel).not.toHaveBeenCalled()
  })

  it('Shell 内：锁的是真实滚动容器 .scroll-area（不是 body）', async () => {
    // 【F2-3 · 2026-12-11】页面实际滚动的是 Shell 的 main.scroll-area；旧实现锁 body
    // ⇒ 弹层打开时背后照样能滚。判据钉在真实滚动容器上，且 body 不得被误锁。
    const { rerender } = renderWithProviders(
      <div className="scroll-area" data-testid="scroller">
        <ConfirmDialog open title="t" onConfirm={vi.fn()} onCancel={vi.fn()}>x</ConfirmDialog>
      </div>,
    )
    const scroller = screen.getByTestId('scroller')
    expect(scroller.style.overflow).toBe('hidden')
    expect(document.body.style.overflow).not.toBe('hidden')

    rerender(
      <div className="scroll-area" data-testid="scroller">
        <ConfirmDialog open={false} title="t" onConfirm={vi.fn()} onCancel={vi.fn()}>x</ConfirmDialog>
      </div>,
    )
    await waitFor(() => expect(scroller.style.overflow).not.toBe('hidden'))
  })

  it('没有 .scroll-area 祖先时回落锁 body（Shell 外的调用点）', async () => {
    const { rerender } = renderWithProviders(
      <ConfirmDialog open title="t" onConfirm={vi.fn()} onCancel={vi.fn()}>x</ConfirmDialog>,
    )
    expect(document.body.style.overflow).toBe('hidden')
    rerender(
      <ConfirmDialog open={false} title="t" onConfirm={vi.fn()} onCancel={vi.fn()}>x</ConfirmDialog>,
    )
    await waitFor(() => expect(document.body.style.overflow).not.toBe('hidden'))
  })
})

describe('ConfirmDialog · 焦点契约（F8 焦点陷阱）', () => {
  it('初始焦点落在「取消」——破坏性操作不该让回车直接确认', async () => {
    renderDialog()
    const cancel = screen.getByRole('button', { name: '取消' })
    await waitFor(() => expect(document.activeElement).toBe(cancel))
  })

  it('在最后一个可聚焦元素上按 Tab → 回绕到第一个（焦点不得游走出模态）', async () => {
    renderDialog()
    const cancel = screen.getByRole('button', { name: '取消' })
    const confirm = screen.getByRole('button', { name: '确认' })
    await waitFor(() => expect(document.activeElement).toBe(cancel))

    confirm.focus()
    fireEvent.keyDown(document, { key: 'Tab' })
    expect(document.activeElement).toBe(cancel)
  })

  it('在第一个元素上按 Shift+Tab → 到最后一个', async () => {
    renderDialog()
    const cancel = screen.getByRole('button', { name: '取消' })
    const confirm = screen.getByRole('button', { name: '确认' })
    await waitFor(() => expect(document.activeElement).toBe(cancel))

    fireEvent.keyDown(document, { key: 'Tab', shiftKey: true })
    expect(document.activeElement).toBe(confirm)
  })

  it('焦点在对话框外时按 Tab → 拉回第一个可聚焦元素', async () => {
    renderDialog()
    const cancel = screen.getByRole('button', { name: '取消' })
    await waitFor(() => expect(document.activeElement).toBe(cancel))

    ;(document.body as HTMLElement).focus?.()
    const outside = document.createElement('button')
    document.body.appendChild(outside)
    outside.focus()
    fireEvent.keyDown(document, { key: 'Tab' })
    expect(document.activeElement).toBe(cancel)
    outside.remove()
  })

  it('语义属性齐备：role=dialog + aria-modal + aria-labelledby 指向标题', () => {
    renderDialog()
    const dialog = screen.getByRole('dialog')
    expect(dialog.getAttribute('aria-modal')).toBe('true')
    const labelledBy = dialog.getAttribute('aria-labelledby')
    expect(labelledBy).toBeTruthy()
    expect(document.getElementById(labelledBy as string)?.textContent).toBe('删除这个数据批次？')
  })
})

describe('Hint · 角标提示', () => {
  it('悬停展开、移开收起', () => {
    renderWithProviders(<Hint label="阈值说明">阈值取自设置页，超限统计按它算。</Hint>)
    const btn = screen.getByRole('button', { name: '阈值说明' })
    expect(screen.queryByRole('tooltip')).toBeNull()
    fireEvent.mouseEnter(btn)
    expect(screen.getByRole('tooltip').textContent).toContain('阈值取自设置页')
    fireEvent.mouseLeave(btn)
    expect(screen.queryByRole('tooltip')).toBeNull()
  })

  it('键盘聚焦也能展开（不能只认 hover），ESC 关闭', () => {
    renderWithProviders(<Hint label="说明">正文</Hint>)
    const btn = screen.getByRole('button', { name: '说明' })
    fireEvent.focus(btn)
    expect(screen.getByRole('tooltip')).toBeTruthy()
    fireEvent.keyDown(btn, { key: 'Escape' })
    expect(screen.queryByRole('tooltip')).toBeNull()
  })

  it('下方空间不足时翻到上方（否则提示被顶到屏幕外）', () => {
    renderWithProviders(<Hint label="说明">正文</Hint>)
    const btn = screen.getByRole('button', { name: '说明' })
    // 角标贴着视口底部：bottom + 140 > innerHeight ⇒ up = true
    btn.parentElement!.getBoundingClientRect = () => ({
      top: window.innerHeight - 10, bottom: window.innerHeight - 2,
      left: 0, right: 24, width: 24, height: 24, x: 0, y: 0,
      toJSON: () => ({}),
    }) as DOMRect
    fireEvent.mouseEnter(btn)
    const tip = screen.getByRole('tooltip')
    expect(tip.className).toContain('bottom-full')
  })
})

describe('Segmented · 方向键（F9 WAI-ARIA tabs 键盘模式）', () => {
  const OPTIONS = [
    { value: 'full' as const, label: '全簿重算' },
    { value: 'auto' as const, label: '仅刷链接' },
    { value: 'minimal' as const, label: '跳过' },
  ]

  it('ArrowRight / ArrowLeft 循环切换并回调新值', () => {
    const onChange = vi.fn()
    renderWithProviders(
      <Segmented options={OPTIONS} value="full" onChange={onChange} ariaLabel="刷新强度" />,
    )
    const first = screen.getByRole('tab', { name: '全簿重算' })
    fireEvent.keyDown(first, { key: 'ArrowRight' })
    expect(onChange).toHaveBeenLastCalledWith('auto')
    fireEvent.keyDown(first, { key: 'ArrowLeft' })
    // 从第一个往左 ⇒ 回绕到最后一个
    expect(onChange).toHaveBeenLastCalledWith('minimal')
  })

  it('非方向键不触发切换', () => {
    const onChange = vi.fn()
    renderWithProviders(
      <Segmented options={OPTIONS} value="full" onChange={onChange} ariaLabel="刷新强度" />,
    )
    fireEvent.keyDown(screen.getByRole('tab', { name: '全簿重算' }), { key: 'a' })
    expect(onChange).not.toHaveBeenCalled()
  })

  it('给了 panelId ⇒ 每个页签带 aria-controls 与稳定 id（tabpanel 语义齐备）', () => {
    // 【F2-5 · 2026-12-11】tablist/tab 之前没有任何关联内容面板的语义；
    // 调用方提供 panelId 后必须能通过 aria-controls 追到那个 role=tabpanel。
    renderWithProviders(
      <div>
        <Segmented options={OPTIONS} value="full" onChange={() => {}} ariaLabel="刷新强度"
                   panelId="p1" />
        <div role="tabpanel" id="p1" aria-labelledby="p1-tab-full">内容</div>
      </div>,
    )
    for (const o of OPTIONS) {
      const tab = screen.getByRole('tab', { name: o.label })
      expect(tab.getAttribute('aria-controls')).toBe('p1')
      expect(tab.id).toBe(`p1-tab-${o.value}`)
    }
    expect(screen.getByRole('tabpanel')).toBeTruthy()
  })
})

describe('Chip · 可点击角标的键盘契约（与 Card 同口径）', () => {
  it('不带 onClick：不是按钮（无 role / 无 tabIndex / 按 Enter 什么也不做）', () => {
    renderWithProviders(<Chip tone="ok">已校验</Chip>)
    const el = screen.getByText('已校验')
    expect(el.getAttribute('role')).toBeNull()
    expect(el.getAttribute('tabindex')).toBeNull()
    fireEvent.keyDown(el, { key: 'Enter' })
    fireEvent.keyDown(el, { key: ' ' })
    // 无回调可断言，此处钉住"结构上就不是按钮"（否则屏幕阅读器会误报可点击）
  })

  it('带 onClick：role=button + 可聚焦 + Enter/空格都能触发（键盘用户点得动）', () => {
    const onClick = vi.fn()
    renderWithProviders(<Chip onClick={onClick}>筛选</Chip>)
    const el = screen.getByRole('button', { name: '筛选' })
    expect(el.getAttribute('tabindex')).toBe('0')
    fireEvent.keyDown(el, { key: 'Enter' })
    expect(onClick).toHaveBeenCalledTimes(1)
    fireEvent.keyDown(el, { key: ' ' })
    expect(onClick).toHaveBeenCalledTimes(2)
  })

  it('空格要 preventDefault（否则页面跟着向下滚 —— 可点击角标的经典 a11y 缺陷）', () => {
    const onClick = vi.fn()
    renderWithProviders(<Chip onClick={onClick}>筛选</Chip>)
    const el = screen.getByRole('button', { name: '筛选' })
    const ev = fireEvent.keyDown(el, { key: ' ' })
    expect(onClick).toHaveBeenCalledTimes(1)
    // fireEvent 返回 false ⇔ 默认行为被阻止
    expect(ev).toBe(false)
  })

  it('其它键不触发（只有 Enter / 空格算激活）', () => {
    const onClick = vi.fn()
    renderWithProviders(<Chip onClick={onClick}>筛选</Chip>)
    const el = screen.getByRole('button', { name: '筛选' })
    fireEvent.keyDown(el, { key: 'a' })
    fireEvent.keyDown(el, { key: 'Tab' })
    expect(onClick).not.toHaveBeenCalled()
  })

  it('tone 落到类名（默认 blue，其余按传入值），额外 className 拼接不丢', () => {
    const { container } = renderWithProviders(
      <>
        <Chip>默认</Chip>
        <Chip tone="bad" className="ml-1">危险</Chip>
      </>,
    )
    const spans = container.querySelectorAll('span.chip')
    expect(spans[0].className).toContain('chip-blue')
    expect(spans[1].className).toContain('chip-bad')
    expect(spans[1].className).toContain('ml-1')
  })
})

describe('Card · 可点击卡片与 hover/dark 组合', () => {
  it('不带 onClick：无 role / 无 tabIndex（普通容器，不给读屏器报假按钮）', () => {
    renderWithProviders(<Card>内容</Card>)
    const el = screen.getByText('内容')
    expect(el.getAttribute('role')).toBeNull()
    expect(el.getAttribute('tabindex')).toBeNull()
  })

  it('带 onClick：role=button + Enter/空格触发', () => {
    const onClick = vi.fn()
    renderWithProviders(<Card onClick={onClick}>可点</Card>)
    const el = screen.getByRole('button', { name: '可点' })
    expect(el.getAttribute('tabindex')).toBe('0')
    fireEvent.keyDown(el, { key: 'Enter' })
    expect(onClick).toHaveBeenCalledTimes(1)
    fireEvent.keyDown(el, { key: ' ' })
    expect(onClick).toHaveBeenCalledTimes(2)
  })

  it('四种类名组合各自成立（dark×hover 四种都要对）', () => {
    const { container } = renderWithProviders(
      <>
        <Card>普通</Card>
        <Card hover>悬停</Card>
        <Card dark>暗色</Card>
        <Card dark hover>暗色悬停</Card>
      </>,
    )
    const [a, b, c, d] = Array.from(container.querySelectorAll('div.card, div.card-dark'))
    expect(a.className.trim()).toBe('card')
    expect(b.className).toContain('card-hover')
    expect(b.className).not.toContain('card-dark')
    expect(c.className).toContain('card-dark')
    expect(c.className).not.toContain('card-hover')
    expect(d.className).toContain('card-dark')
    expect(d.className).toContain('card-hover')
  })
})

describe('Pagination · 长列表分页', () => {
  it('短列表不渲染分页噪音', () => {
    renderWithProviders(
      <Pagination page={0} pages={1} total={30} pageSize={50} onPageChange={vi.fn()} />,
    )
    expect(screen.queryByRole('navigation', { name: '分页' })).toBeNull()
  })

  it('长列表显示页码与上下页动作', () => {
    const onPageChange = vi.fn()
    renderWithProviders(
      <Pagination page={0} pages={10} total={500} pageSize={50} onPageChange={onPageChange} />,
    )
    expect(screen.getByText('第 1 / 10 页 · 共 500 条')).toBeTruthy()
    expect(screen.getByRole('button', { name: '上一页' })).toHaveProperty('disabled', true)
    fireEvent.click(screen.getByRole('button', { name: '下一页' }))
    expect(onPageChange).toHaveBeenCalledWith(1)
  })

  it('超过 50 条时允许调整每页数量', () => {
    const onPageSizeChange = vi.fn()
    renderWithProviders(
      <Pagination page={0} pages={10} total={500} pageSize={50}
                  onPageChange={vi.fn()} onPageSizeChange={onPageSizeChange} />,
    )
    fireEvent.change(screen.getByRole('combobox', { name: '每页行数' }), { target: { value: '100' } })
    expect(onPageSizeChange).toHaveBeenCalledWith(100)
  })
})
