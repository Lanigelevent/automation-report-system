// 启动崩溃提示（W2-5）· 组件行为判据。
//
// 为什么单独测：横幅有三条红线，改坏时常常还是绿的 ——
//   ① 只读元数据（不读转储正文）；② 扫描失败 ≠ 没有崩溃（禁静默假绿）；
//   ③ 忽略按签名而非布尔（新崩溃必须重新提示）。
// 其中 ③ 的「签名稳定性」是纯函数，最容易写错（顺序变化/同名字段碰撞），故重点钉。
import { describe, expect, it, vi, afterEach } from 'vitest'
import { cleanup, fireEvent, screen, waitFor } from '@testing-library/react'

import { CrashNotice, crashSignature } from './CrashNotice'
import { renderWithProviders } from '../test/helpers'
import type { CrashReport } from '../types'

afterEach(() => cleanup())

function makeCrash(over: Partial<CrashReport> = {}): CrashReport {
  return { name: 'crash-123.log', sizeBytes: 4200, modifiedAt: '2026-10-30T01:23:45', ...over }
}

function renderNotice(over: Partial<Parameters<typeof CrashNotice>[0]> = {}) {
  return renderWithProviders(
    <CrashNotice
      reports={[makeCrash()]}
      onExport={vi.fn().mockResolvedValue(undefined)}
      onOpenLogs={vi.fn().mockResolvedValue(undefined)}
      onDismiss={vi.fn()}
      {...over}
    />,
  )
}

describe('crashSignature · 忽略标记的键', () => {
  it('同一批（与顺序无关）⇒ 同一签名；名字/时间/大小任一变化 ⇒ 签名变', () => {
    const a = makeCrash({ name: 'crash-1.log' })
    const b = makeCrash({ name: 'crash-2.log' })
    expect(crashSignature([a, b])).toBe(crashSignature([b, a]))

    // 反例：新崩溃（名字不同）必须换签名，否则「忽略一次就永久哑掉」
    expect(crashSignature([a])).not.toBe(crashSignature([makeCrash({ name: 'crash-9.log' })]))
    expect(crashSignature([a])).not.toBe(
      crashSignature([makeCrash({ name: 'crash-1.log', modifiedAt: '2026-10-30T09:00:00' })]))
    expect(crashSignature([a])).not.toBe(
      crashSignature([makeCrash({ name: 'crash-1.log', sizeBytes: 9999 })]))
  })

  it('空列表 ⇒ 空串（App 据此不提示）', () => {
    expect(crashSignature([])).toBe('')
  })
})

describe('CrashNotice · 有崩溃', () => {
  it('显示数量、最新文件名/时间/大小，以及三个动作', () => {
    renderNotice({ reports: [makeCrash(), makeCrash({ name: 'crash-2.log' })] })

    expect(screen.getByRole('alert', { name: '崩溃记录提示' })).toBeTruthy()
    expect(screen.getByText('上次运行可能异常退出')).toBeTruthy()
    expect(screen.getByText(/2 个崩溃转储/)).toBeTruthy()
    expect(screen.getByText(/crash-123\.log/)).toBeTruthy()
    expect(screen.getByRole('button', { name: '导出诊断包' })).toBeTruthy()
    expect(screen.getByRole('button', { name: '打开日志文件夹' })).toBeTruthy()
    expect(screen.getByRole('button', { name: '忽略' })).toBeTruthy()
  })

  it('点导出 ⇒ 调用回调并进入忙碌态，完成后恢复（防连点出第二个下载）', async () => {
    let finish!: () => void
    const pending = new Promise<void>((r) => { finish = r })
    const onExport = vi.fn().mockReturnValue(pending)
    renderNotice({ onExport })

    fireEvent.click(screen.getByRole('button', { name: '导出诊断包' }))
    expect(await screen.findByRole('button', { name: '正在打包…' })).toBeTruthy()
    // 忙碌时其余动作也禁用，避免同时触发
    expect((screen.getByRole('button', { name: '打开日志文件夹' }) as HTMLButtonElement).disabled).toBe(true)

    finish()
    await waitFor(() => expect(onExport).toHaveBeenCalledTimes(1))
    await waitFor(() => expect(screen.getByRole('button', { name: '导出诊断包' })).toBeTruthy())
  })

  it('点打开日志 / 忽略 ⇒ 各调一次对应回调', async () => {
    const onOpenLogs = vi.fn().mockResolvedValue(undefined)
    const onDismiss = vi.fn()
    renderNotice({ onOpenLogs, onDismiss })

    // 先点「忽略」（同步、不进忙碌态）；若先点打开日志会进入忙碌态把忽略键禁用
    fireEvent.click(screen.getByRole('button', { name: '忽略' }))
    expect(onDismiss).toHaveBeenCalledTimes(1)

    fireEvent.click(screen.getByRole('button', { name: '打开日志文件夹' }))
    await waitFor(() => expect(onOpenLogs).toHaveBeenCalledTimes(1))
  })

  // 【§336d · D】三个按钮必须同处**一个**容器（= 一个视觉组）。
  // 原写法也在一组里，但用 `flex-wrap` ⇒ 窄屏（390px）下前两个占满两行、
  // 「忽略」被挤到第三行左对齐，看起来像一个孤立链接（实测
  // `logs/narrow-evidence/before/home.narrow.png`：三个按钮分处两行 + 第三行孤零零）。
  // 改法用网格 + `col-span` 保证"第三格至少与上面同宽"，结构判据：
  //   ① 三个按钮的父元素是同一个；② 父元素窄屏是 grid、宽屏回 flex。
  // jsdom 不做排版，故这里钉**结构**而不是"看起来齐不齐"。
  it('⚠ 三个动作同处一个容器：窄屏网格（第三格跨列）/ 宽屏横排（不靠 flex-wrap 挤行）', () => {
    renderNotice({})
    const group = screen.getByRole('button', { name: '忽略' }).parentElement as HTMLElement
    expect(group.contains(screen.getByRole('button', { name: '导出诊断包' }))).toBe(true)
    expect(group.contains(screen.getByRole('button', { name: '打开日志文件夹' }))).toBe(true)
    expect(group.className).toContain('grid')
    expect(group.className).toContain('grid-cols-2')
    expect(group.className).toContain('sm:flex')
    // 反例锚点：若哪天退回「裸 flex-wrap」，第三格就没有 col-span 兜底 ⇒ 又会被挤成孤行
    expect((screen.getByRole('button', { name: '忽略' }).className)).toContain('col-span-2')
  })
})

describe('CrashNotice · 扫描失败 ≠ 没有崩溃', () => {
  it('只有 scanError、无 items ⇒ 显示「扫描失败」并带上原因，不冒充正常', () => {
    renderNotice({ reports: [], scanError: 'PermissionError -> [Errno 13]' })

    expect(screen.getByText('崩溃记录扫描失败')).toBeTruthy()
    expect(screen.getByText(/PermissionError/)).toBeTruthy()
    expect(screen.queryByText('上次运行可能异常退出')).toBeNull()
    // 扫描失败时仍可导出诊断包 / 打开目录（诊断包仍带运行日志）
    expect(screen.getByRole('button', { name: '导出诊断包' })).toBeTruthy()
  })

  it('既无崩溃也无错误 ⇒ 不渲染提示（无事可提示）', () => {
    renderNotice({ reports: [], scanError: null })
    // 注：renderWithProviders 的 ToastProvider 自带一个 role=status 容器，
    // 故不能用 container.firstChild 判空，按语义角色判「没有这条提示」。
    expect(screen.queryByRole('alert', { name: '崩溃记录提示' })).toBeNull()
  })
})