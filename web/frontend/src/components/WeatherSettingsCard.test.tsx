// WeatherSettingsCard（§244 天气入设置页）的行为测试。
//
// 盯的是四件"看不见就会出事"的事实：
//   · 开关的**当前状态来自配置表读回**，不是前端自己的默认值（否则显示与实际相反）；
//   · 一键全开/全关写下去的是那四个键，且 **stamp 原样回传**（后端靠它拦"读完后文件被 WPS
//     改过又拿旧值覆盖"⇒ 丢了 stamp 就等于把用户在表里的改动抹掉）；
//   · 读不到配置 / 写失败必须**在面板上说话**，不许只 console（静默假绿的老形状）；
//   · 单个开关点下去的入参方向正确（当前 true ⇒ 写 'false'）。
import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, screen } from '@testing-library/react'

import { WeatherSettingsCard } from './WeatherSettingsCard'
import { renderWithProviders } from '../test/helpers'
import type { TemplateItem, TplConfigSnapshot } from '../types'

// Provider 自己会读设置（`api.settings`）⇒ mock 必须带上它，否则渲染即抛。
vi.mock('../lib/api', () => ({
  api: {
    settings: vi.fn().mockResolvedValue({ theme: 'light' }),
    patchSettings: vi.fn().mockResolvedValue({}),
    templateConfig: vi.fn(),
    saveTemplateConfig: vi.fn(),
  },
}))

import { api } from '../lib/api'

const snap = (over: Record<string, string> = {}): TplConfigSnapshot =>
  ({
    path: '/p/汇总表.xlsm',
    configSheet: '_WeatherConfig',
    stamp: '771',
    detectedSheets: [],
    randomParams: {},
    macro: '一键合并执行',
    groups: [],
    values: {
      ENABLE_CAIYUN: 'True',
      ENABLE_QWEATHER: 'True',
      ENABLE_SENIVERSE: 'False',
      ENABLE_OPENMETEO: 'True',
      ...over,
    },
    switches: { sheets: [], configOnly: [], enabled: 0, total: 0 },
    warnings: [],
  }) as unknown as TplConfigSnapshot

const templates = [{ id: 't1', name: '汇总表', path: '/p/汇总表.xlsm' }] as unknown as TemplateItem[]

afterEach(() => {
  cleanup()
  vi.mocked(api.templateConfig).mockReset()
  vi.mocked(api.saveTemplateConfig).mockReset()
})

describe('WeatherSettingsCard · 开关状态与写入', () => {
  it('开关计数取自配置表读回的值（3 真 1 假 ⇒ 3/4，不是前端默认）', async () => {
    vi.mocked(api.templateConfig).mockResolvedValue(snap())
    renderWithProviders(<WeatherSettingsCard templates={templates} />)
    expect(await screen.findByText(/3\/4 个来源已开启/)).toBeTruthy()
    expect(api.templateConfig).toHaveBeenCalledWith('t1')
  })

  it('一键全关：四个键都写成 false，且 stamp 原样回传', async () => {
    vi.mocked(api.templateConfig).mockResolvedValue(snap())
    vi.mocked(api.saveTemplateConfig).mockResolvedValue({} as never)
    renderWithProviders(<WeatherSettingsCard templates={templates} />)
    fireEvent.click(await screen.findByRole('button', { name: /全部关闭天气 API/ }))
    await vi.waitFor(() => expect(api.saveTemplateConfig).toHaveBeenCalledTimes(1))
    const [id, payload] = vi.mocked(api.saveTemplateConfig).mock.calls[0]
    expect(id).toBe('t1')
    expect(payload.stamp).toBe('771')
    for (const k of ['ENABLE_CAIYUN', 'ENABLE_QWEATHER', 'ENABLE_SENIVERSE', 'ENABLE_OPENMETEO']) {
      expect(payload.values[k]).toBe('false')
    }
  })

  it('单个开关：当前是开的 ⇒ 点下去写 false（方向不能反）', async () => {
    vi.mocked(api.templateConfig).mockResolvedValue(snap())
    vi.mocked(api.saveTemplateConfig).mockResolvedValue({} as never)
    renderWithProviders(<WeatherSettingsCard templates={templates} />)
    fireEvent.click(await screen.findByRole('button', { name: '已开启：和风' }))
    await vi.waitFor(() => expect(api.saveTemplateConfig).toHaveBeenCalled())
    expect(vi.mocked(api.saveTemplateConfig).mock.calls[0][1].values.ENABLE_QWEATHER).toBe('false')
  })

  it('初始加载中不误报「天气来源全部关闭」，读回后再显示真实计数', async () => {
    let resolve!: (v: TplConfigSnapshot) => void
    vi.mocked(api.templateConfig).mockReturnValue(new Promise((r) => { resolve = r }))
    renderWithProviders(<WeatherSettingsCard templates={templates} />)
    expect((await screen.findAllByText('正在读取…')).length).toBeGreaterThan(0)
    expect(screen.queryByText('天气来源全部关闭')).toBeNull()
    resolve(snap())
    expect(await screen.findByText('3/4 个来源已开启')).toBeTruthy()
  })

  it('无可用模板：给可行动的空态，不说成「读不到配置」', () => {
    renderWithProviders(<WeatherSettingsCard templates={[]} />)
    expect(screen.getByText(/还没有可用的汇总表/)).toBeTruthy()
    expect(screen.queryByText(/读不到这份表的配置/)).toBeNull()
    expect(screen.queryByRole('alert')).toBeNull()
  })

  it('读不到配置 ⇒ 面板上明说（不许静默空白）', async () => {
    vi.mocked(api.templateConfig).mockRejectedValue(new Error('未找到配置表 _WeatherConfig'))
    renderWithProviders(<WeatherSettingsCard templates={templates} />)
    // 钉在**面板那块**（role=alert），而不是 toast：toast 几秒后自己消失，
    // 且 findByText 会退回去匹配 toast ⇒ 曾量出「摘掉面板报错仍然绿」的假承重（§245 变异 M5）。
    const box = await screen.findByRole('alert')
    expect(box.textContent).toContain('未找到配置表')
    // 失败后「重新读取」必须仍可点（此前 disabled={busy || !snap} 把它永久锁死）
    const retry = screen.getByRole('button', { name: '重新读取' }) as HTMLButtonElement
    expect(retry.disabled).toBe(false)
    vi.mocked(api.templateConfig).mockResolvedValueOnce(snap())
    fireEvent.click(retry)
    expect(await screen.findByText('3/4 个来源已开启')).toBeTruthy()
    expect(vi.mocked(api.templateConfig).mock.calls.length).toBe(2)
  })

  it('写失败（含 409 那类）⇒ 报错可见并指向「重新读取」，不自动覆盖', async () => {
    vi.mocked(api.templateConfig).mockResolvedValue(snap())
    vi.mocked(api.saveTemplateConfig).mockRejectedValue(new Error('文件已被 WPS 改动（409）'))
    renderWithProviders(<WeatherSettingsCard templates={templates} />)
    fireEvent.click(await screen.findByRole('button', { name: /全部开启天气 API/ }))
    // 2026-12-07 起错误 toast 也在 role=alert 容器里（assertive），页面上可能同时有
    // 两个 alert ⇒ 取面板上那条（带「重新读取」指引的）。
    const boxes = await screen.findAllByRole('alert')
    const box = boxes.find((b) => b.textContent?.includes('重新读取')) ?? boxes[0]
    expect(box.textContent).toContain('文件已被 WPS 改动')
    expect(box.textContent).toContain('重新读取')
    // 覆盖只在"读回之后"发生 ⇒ 失败后不得偷改快照
    expect(vi.mocked(api.templateConfig).mock.calls.length).toBe(1)
  })
})
