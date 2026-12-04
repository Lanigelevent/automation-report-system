// 首启三步引导（W2-1 §4.2）· 行为判据。
//
// 为什么值得单独测：引导的三步各自承诺一个动作（去放模板 / 去传数据 / 跑示例），
// 其中**第三步在真实 WPS 模式下必须禁用** —— 否则一键"演练"会把示例数据
// 真的追加进用户的正式汇总表。这条红线没有测试盯着就只剩注释。
import { describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, screen, waitFor } from '@testing-library/react'
import { afterEach } from 'vitest'

import { OnboardingGuide } from './OnboardingGuide'
import { renderWithProviders } from '../test/helpers'
import type { EngineInfo } from '../types'

afterEach(() => cleanup())

function makeEngine(mode: 'simulated' | 'com'): EngineInfo {
  return {
    requested: mode,
    mode,
    available: mode !== 'com',
    reason: '',
    progIds: [],
    registered: [],
    pywin32: true,
    version: 'test',
    simulated: mode !== 'com',
  }
}

function renderGuide(overrides: Partial<Parameters<typeof OnboardingGuide>[0]> = {}) {
  return renderWithProviders(
    <OnboardingGuide
      templateCount={0}
      datasetCount={0}
      engine={makeEngine('simulated')}
      onSampleRun={vi.fn().mockResolvedValue(undefined)}
      onNavigate={vi.fn()}
      onDismiss={vi.fn()}
      {...overrides}
    />,
  )
}

describe('OnboardingGuide · 三步状态取自真实扫描结果', () => {
  it('三步都在；未就位时显示"待放入 / 可跳过"，动作指向导入页', () => {
    const onNavigate = vi.fn()
    renderGuide({ onNavigate })

    expect(screen.getByText('还差什么，看这里')).toBeTruthy()
    expect(screen.getByText('放入汇总表')).toBeTruthy()
    expect(screen.getByText('准备数据来源')).toBeTruthy()
    expect(screen.getByText('跑一份示例')).toBeTruthy()
    expect(screen.getByText('待放入')).toBeTruthy()
    expect(screen.getByText('可跳过')).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: '去放入模板' }))
    fireEvent.click(screen.getByRole('button', { name: '去上传数据' }))
    expect(onNavigate.mock.calls.map((c) => c[0])).toEqual(['import', 'import'])
  })

  it('已就位时如实报数量（不把"有模板/有批次"说成"都完成了"）', () => {
    renderGuide({ templateCount: 2, datasetCount: 5 })
    expect(screen.getByText('已就位 2 份')).toBeTruthy()
    expect(screen.getByText('已有 5 个批次')).toBeTruthy()
    expect(screen.getByRole('button', { name: '去导入页查看' })).toBeTruthy()
    expect(screen.getByRole('button', { name: '查看数据批次' })).toBeTruthy()
  })

  it('「跳过引导」只是通知上层（持久化归 App，组件不碰 localStorage）', () => {
    const onDismiss = vi.fn()
    renderGuide({ onDismiss })
    fireEvent.click(screen.getByRole('button', { name: '跳过引导' }))
    expect(onDismiss).toHaveBeenCalledTimes(1)
  })
})

describe('OnboardingGuide · 示例运行只在沙箱模式开放', () => {
  it('沙箱：按钮可用，点击真的触发一次示例运行', async () => {
    const onSampleRun = vi.fn().mockResolvedValue(undefined)
    renderGuide({ onSampleRun, engine: makeEngine('simulated') })

    const btn = screen.getByRole('button', { name: '生成示例数据并运行' }) as HTMLButtonElement
    expect(btn.disabled).toBe(false)
    fireEvent.click(btn)
    await waitFor(() => expect(onSampleRun).toHaveBeenCalledTimes(1))
  })

  it('真实 WPS：按钮禁用并说明原因 —— 绝不向用户的汇总表追加"演练"数据', () => {
    const onSampleRun = vi.fn()
    renderGuide({ onSampleRun, engine: makeEngine('com') })

    const btn = screen.getByRole('button', { name: '生成示例数据并运行' }) as HTMLButtonElement
    expect(btn.disabled).toBe(true)
    expect(btn.getAttribute('title')).toContain('真实 WPS 模式')
    fireEvent.click(btn)
    expect(onSampleRun).not.toHaveBeenCalled()
  })

  it('运行中显示忙碌文案（不让用户重复点出第二个示例任务）', async () => {
    let finish!: () => void
    const pending = new Promise<void>((resolve) => { finish = resolve })
    renderGuide({ onSampleRun: vi.fn().mockReturnValue(pending) })

    fireEvent.click(screen.getByRole('button', { name: '生成示例数据并运行' }))
    expect(await screen.findByRole('button', { name: '正在创建示例任务…' })).toBeTruthy()
    finish()
    await waitFor(() => expect(screen.getByRole('button', { name: '生成示例数据并运行' })).toBeTruthy())
  })
})
