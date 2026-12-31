// ScheduleCard · 每日计划任务（W2-6 · F-2 最小版）。
//
// 这一卡是**服务端调度的视图**：它把开关/时刻/模板 PATCH 进 settings.schedule，
// 并只读展示调度器写回的状态。失败模式都很隐蔽 —— 启用却没选模板（后端 400，
// 用户对着报错猜）、坏时刻静默落库（计划永不触发）、保存失败被当成"点了没反应"、
// 状态假装实时（其实调度器在服务端独立跑）。故本文件钉：
//   ① 入口形状校验（启用需模板 / HH:MM / 轮数）先于 PATCH；
//   ② 保存携带正确的 schedule 形状（task 含 templateId/rounds/exportPdf）；
//   ③ 失败必须说出来（保存/刷新两条路径）；
//   ④ 回显服务端既有配置与调度器写回的状态（只读，不伪造）。
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, screen, waitFor } from '@testing-library/react'

import { ScheduleCard } from './ScheduleCard'
import { renderWithProviders, toastTexts } from '../test/helpers'
import type { ScheduleSettings, Settings, TemplateItem } from '../types'

vi.mock('../lib/api', () => ({
  api: {
    patchSettings: vi.fn(),
    settings: vi.fn(),
  },
}))

import { api } from '../lib/api'

const mocked = vi.mocked(api)

const TEMPLATES = [
  { id: 't1', name: '汇总表A' },
  { id: 't2', name: '汇总表B' },
] as unknown as TemplateItem[]

function settingsWith(schedule?: Partial<ScheduleSettings>, dailyPath: string | null = null): Settings {
  return {
    theme: 'light', lowMotion: false,
    // 2026-12-07：导出 PDF 依赖日报表工作簿 —— 没选日报表时本卡不再允许勾选
    // （与导入页 RunParamsFields 同一口径）。夹具默认无日报表。
    runParams: { dailyPath } as never,
    schedule: {
      enabled: false, time: '08:00', task: {},
      lastFiredDate: null, lastError: null, lastTaskId: null,
      ...schedule,
    },
  }
}

beforeEach(() => {
  vi.clearAllMocks()
  mocked.patchSettings.mockResolvedValue(settingsWith() as never)
  mocked.settings.mockResolvedValue(settingsWith() as never)
})

afterEach(() => cleanup())

describe('ScheduleCard · 渲染与回显', () => {
  it('默认未启用：显示「尚未执行」，保存按钮禁用（未编辑）', () => {
    renderWithProviders(<ScheduleCard settings={settingsWith()} templates={TEMPLATES} />)
    expect(screen.getByText('定时执行')).toBeTruthy()
    expect(screen.getByText('尚未执行')).toBeTruthy()
    expect((screen.getByLabelText('启用每日计划任务') as HTMLInputElement).checked).toBe(false)
    expect((screen.getByRole('button', { name: '保存计划' }) as HTMLButtonElement).disabled).toBe(true)
  })

  it('回显服务端既有配置：启用态/时刻/模板都如实反映', () => {
    renderWithProviders(
      <ScheduleCard
        settings={settingsWith({ enabled: true, time: '09:30', task: { templateId: 't2', rounds: 3, exportPdf: false } })}
        templates={TEMPLATES}
      />,
    )
    expect((screen.getByLabelText('启用每日计划任务') as HTMLInputElement).checked).toBe(true)
    expect((screen.getByLabelText('触发时刻') as HTMLInputElement).value).toBe('09:30')
    expect((screen.getByLabelText('汇总表模板') as HTMLSelectElement).value).toBe('t2')
    expect((screen.getByLabelText('轮数 K') as HTMLInputElement).value).toBe('3')
  })

  it('回显调度器写回的状态：上次执行日期 / 失败原因（只读）', () => {
    renderWithProviders(
      <ScheduleCard
        settings={settingsWith({ lastFiredDate: '2026-10-30', lastError: '引擎正忙', lastTaskId: 'T7' })}
        templates={TEMPLATES}
      />,
    )
    expect(screen.getByText('2026-10-30')).toBeTruthy()
    expect(screen.getByText('引擎正忙')).toBeTruthy()
    expect(screen.getByText('T7')).toBeTruthy()
  })
})

describe('ScheduleCard · 入口校验先于 PATCH', () => {
  it('⚠ 启用却没选模板 → 报错且不发 PATCH（后端会 400，入口先拦）', async () => {
    renderWithProviders(<ScheduleCard settings={settingsWith()} templates={TEMPLATES} />)
    fireEvent.click(screen.getByLabelText('启用每日计划任务'))
    fireEvent.click(screen.getByRole('button', { name: '保存计划' }))
    await waitFor(() => expect(toastTexts().join(' ')).toContain('启用前请选择汇总表模板'))
    expect(mocked.patchSettings).not.toHaveBeenCalled()
  })

  it('⚠ 坏时刻 → 报错且不发 PATCH', async () => {
    renderWithProviders(<ScheduleCard settings={settingsWith()} templates={TEMPLATES} />)
    fireEvent.change(screen.getByLabelText('触发时刻'), { target: { value: '25:00' } })
    fireEvent.click(screen.getByRole('button', { name: '保存计划' }))
    await waitFor(() => expect(toastTexts().join(' ')).toContain('时刻应为 HH:MM'))
    expect(mocked.patchSettings).not.toHaveBeenCalled()
  })

  it('⚠ 轮数非正整数 → 报错且不发 PATCH', async () => {
    renderWithProviders(<ScheduleCard settings={settingsWith()} templates={TEMPLATES} />)
    fireEvent.change(screen.getByLabelText('轮数 K'), { target: { value: '0' } })
    fireEvent.click(screen.getByRole('button', { name: '保存计划' }))
    await waitFor(() => expect(toastTexts().join(' ')).toContain('轮数应为 ≥1 的整数'))
    expect(mocked.patchSettings).not.toHaveBeenCalled()
  })
})

describe('ScheduleCard · 保存', () => {
  it('选好模板+启用（有日报表）→ PATCH 携带正确 schedule 形状并提示已启用', async () => {
    mocked.patchSettings.mockResolvedValue(
      settingsWith({ enabled: true, time: '08:00', task: { templateId: 't1', rounds: 1, exportPdf: true } }) as never)
    renderWithProviders(<ScheduleCard settings={settingsWith(undefined, 'D:/日报表.xlsm')} templates={TEMPLATES} />)
    fireEvent.click(screen.getByLabelText('启用每日计划任务'))
    fireEvent.change(screen.getByLabelText('汇总表模板'), { target: { value: 't1' } })
    fireEvent.click(screen.getByRole('button', { name: '保存计划' }))
    await waitFor(() => expect(mocked.patchSettings).toHaveBeenCalledWith({
      schedule: { enabled: true, time: '08:00', task: { templateId: 't1', rounds: 1, exportPdf: true } },
    }))
    await waitFor(() => expect(toastTexts().join(' ')).toContain('已启用每日计划：08:00'))
  })

  it('⚠ 没选日报表 → 「同时导出 PDF」置灰且写明原因，PATCH 里也不带 true', async () => {
    mocked.patchSettings.mockResolvedValue(settingsWith() as never)
    renderWithProviders(<ScheduleCard settings={settingsWith()} templates={TEMPLATES} />)
    const pdf = screen.getByLabelText(/同时导出 PDF/) as HTMLButtonElement
    expect(pdf.disabled).toBe(true)
    expect(screen.getByText(/依赖日报表工作簿/)).toBeTruthy()
    fireEvent.change(screen.getByLabelText('汇总表模板'), { target: { value: 't1' } })
    fireEvent.click(screen.getByRole('button', { name: '保存计划' }))
    await waitFor(() => expect(mocked.patchSettings).toHaveBeenCalledWith({
      schedule: { enabled: false, time: '08:00', task: { templateId: 't1', rounds: 1, exportPdf: false } },
    }))
  })

  it('保存成功后通知上层重拉 settings（切页回来不回显旧计划）', async () => {
    mocked.patchSettings.mockResolvedValue(settingsWith({ enabled: false }) as never)
    const onChanged = vi.fn()
    renderWithProviders(<ScheduleCard settings={settingsWith()} templates={TEMPLATES} onChanged={onChanged} />)
    fireEvent.change(screen.getByLabelText('触发时刻'), { target: { value: '09:30' } })
    fireEvent.click(screen.getByRole('button', { name: '保存计划' }))
    await waitFor(() => expect(onChanged).toHaveBeenCalledTimes(1))
  })

  it('⚠ 保存失败 → 明确报错（不静默）', async () => {
    mocked.patchSettings.mockRejectedValueOnce(new Error('schedule.task.templateId 不存在'))
    renderWithProviders(<ScheduleCard settings={settingsWith()} templates={TEMPLATES} />)
    fireEvent.change(screen.getByLabelText('汇总表模板'), { target: { value: 't1' } })
    fireEvent.click(screen.getByRole('button', { name: '保存计划' }))
    await waitFor(() => expect(toastTexts().join(' ')).toContain('保存失败：schedule.task.templateId 不存在'))
  })
})

describe('ScheduleCard · 刷新状态', () => {
  it('刷新 → 取服务端最新调度状态（不假装界面实时）', async () => {
    mocked.settings.mockResolvedValue(
      settingsWith({ lastFiredDate: '2026-10-31', lastTaskId: 'T9' }) as never)
    renderWithProviders(<ScheduleCard settings={settingsWith()} templates={TEMPLATES} />)
    expect(screen.getByText('尚未执行')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: '刷新状态' }))
    // 注：ThemeProvider 挂载时也会调 api.settings（同步主题），故不钉调用次数，
    // 只钉「界面状态确实被刷新到了服务端最新值」这一行为结果。
    await waitFor(() => expect(screen.getByText('2026-10-31')).toBeTruthy())
    expect(screen.getByText('T9')).toBeTruthy()
  })

  it('⚠ 刷新失败 → 报错不静默', async () => {
    // 持续拒绝（而非 Once）：ThemeProvider 挂载会先消费一次 settings 调用，
    // 用 Once 会让拒绝落在主题同步上、刷新反而拿到成功值 ⇒ 测不到刷新失败分支。
    mocked.settings.mockRejectedValue(new Error('后端不可用'))
    renderWithProviders(<ScheduleCard settings={settingsWith()} templates={TEMPLATES} />)
    fireEvent.click(screen.getByRole('button', { name: '刷新状态' }))
    await waitFor(() => expect(toastTexts().join(' ')).toContain('刷新失败：后端不可用'))
  })
})