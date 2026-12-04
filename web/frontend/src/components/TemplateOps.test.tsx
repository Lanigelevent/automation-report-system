// TemplateOps · 模板模块体检 / 自动补全（2026-10-23 ·「天气查询集成进面板」）。
//
// 为什么测它：这两个按钮是用户**唯一能主动看到**「汇总表缺哪些天气模块」的入口。
// 写坏了不会报错，只会静默地「体检通过」或「补全了但其实没补」——
// 用户拿到的报告上气温/天气/风速却是空的，且面板一路绿灯。
//
// 判据一律是**行为**（点了按钮调了哪个端点、界面把什么摊开给人看），
// 不看组件内部实现（ADR-6 同一口径）。
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, screen, waitFor } from '@testing-library/react'

import { TemplateOps } from './TemplateOps'
import { renderWithProviders } from '../test/helpers'
import type {
  TplAutofillResult, TplBackupsPayload, TplConfigSnapshot, TplModulesReport,
} from '../types'

vi.mock('../lib/api', () => ({
  api: {
    templateModules: vi.fn(),
    autofillTemplateModules: vi.fn(),
    templateBackups: vi.fn(),
    repairTemplateMacro: vi.fn(),
    restoreTemplate: vi.fn(),
    undoLastAppend: vi.fn(),
    openFolder: vi.fn(),
    settings: vi.fn().mockResolvedValue({ theme: 'light' }),
    patchSettings: vi.fn().mockResolvedValue({}),
  },
}))

import { api } from '../lib/api'

const mocked = vi.mocked(api)

function makeBackups(): TplBackupsPayload {
  return {
    items: [], dir: 'C:/templates/backups', latestAutoName: null,
    latestAutoDescribe: null, sameSourceCount: 0, otherSourceCount: 0,
    templateStem: '汇总表',
  }
}

function makeModules(over: Partial<TplModulesReport> = {}): TplModulesReport {
  return {
    tpl: { weather: '天气查询', config: '_WeatherConfig' },
    tpl_has_weather_config: true,
    daily: {},
    daily_link_index: null,
    missing: [],
    ok: true,
    ...over,
  }
}

function makeAutofill(over: Partial<TplAutofillResult> = {}): TplAutofillResult {
  return {
    ok: true, created: [], appended: [], written_formulas: [], renamed: [],
    skipped: [], errors: [], daily_refs_renamed: 0, backup: null, after: null,
    ...over,
  }
}

const MACRO: TplConfigSnapshot['macro'] = {
  ok: true, hasBin: true, patched: true, parts: 30, detail: '', hint: null,
}

function render() {
  const onNote = vi.fn()
  const onErr = vi.fn()
  const onChanged = vi.fn()
  renderWithProviders(
    <TemplateOps
      templateId="t1"
      macro={MACRO}
      reloadConfig={vi.fn()}
      onChanged={onChanged}
      note={null}
      onNote={onNote}
      err={null}
      onErr={onErr}
    />,
  )
  return { onNote, onErr, onChanged }
}

beforeEach(() => {
  vi.clearAllMocks()
  mocked.templateBackups.mockResolvedValue(makeBackups() as never)
  mocked.templateModules.mockResolvedValue(makeModules() as never)
  mocked.autofillTemplateModules.mockResolvedValue(makeAutofill() as never)
})

afterEach(() => { cleanup() })

describe('模板模块体检', () => {
  it('点「体检」→ 调体检端点；缺什么逐条列出来', async () => {
    mocked.templateModules.mockResolvedValue(makeModules({
      missing: ['汇总表·天气表（行1 含 城市/日期/天气/气温…）', '汇总表·地理缓存表（城市/纬度/经度）'],
      ok: false,
    }) as never)
    render()
    fireEvent.click(screen.getByRole('button', { name: '体检' }))
    await waitFor(() => { expect(mocked.templateModules).toHaveBeenCalledWith('t1') })
    expect(await screen.findByText(/汇总表·天气表/)).toBeTruthy()
    expect(await screen.findByText(/汇总表·地理缓存表/)).toBeTruthy()
    expect(screen.getByText(/缺 2 项/)).toBeTruthy()
  })

  it('模块齐全 → 显示「模块齐全」，不列缺失清单', async () => {
    render()
    fireEvent.click(screen.getByRole('button', { name: '体检' }))
    await waitFor(() => { expect(screen.getByText('模块齐全')).toBeTruthy() })
    expect(screen.queryByText(/汇总表·天气表/)).toBeNull()
  })

  it('体检失败 → 如实报错，不得显示「模块齐全」', async () => {
    mocked.templateModules.mockRejectedValue(new Error('模板已被占用'))
    const { onErr } = render()
    fireEvent.click(screen.getByRole('button', { name: '体检' }))
    await waitFor(() => { expect(onErr).toHaveBeenCalled() })
    expect(screen.queryByText('模块齐全')).toBeNull()
  })
})

describe('自动补全', () => {
  it('点「自动补全」→ 调补全端点；补了什么、没补成什么都摊开', async () => {
    mocked.autofillTemplateModules.mockResolvedValue(makeAutofill({
      created: ['汇总表·天气表（24 列表头）'],
      appended: ['汇总表·「_WeatherConfig」追加天气 API 配置 41 项'],
      skipped: ['汇总表里已存在同名「_WeatherConfig」但认不出是配置表'],
      backup: '汇总表.自动备份_20261023-120000-000001.xlsm',
    }) as never)
    render()
    fireEvent.click(screen.getByRole('button', { name: '自动补全' }))
    await waitFor(() => { expect(mocked.autofillTemplateModules).toHaveBeenCalledWith('t1') })
    expect(await screen.findByText(/汇总表·天气表（24 列表头）/)).toBeTruthy()
    expect(await screen.findByText(/追加天气 API 配置 41 项/)).toBeTruthy()
    // 没补成的必须看得见（否则用户以为全补上了）
    expect(await screen.findByText(/认不出是配置表/)).toBeTruthy()
  })

  it('有未处理项 → 回执里说明数量，不得只报「已补全」', async () => {
    mocked.autofillTemplateModules.mockResolvedValue(makeAutofill({
      created: ['汇总表·天气表（24 列表头）'],
      skipped: ['汇总表·地理缓存表（城市名读不出）'],
    }) as never)
    const { onNote } = render()
    fireEvent.click(screen.getByRole('button', { name: '自动补全' }))
    await waitFor(() => {
      expect(onNote).toHaveBeenCalledWith(expect.stringContaining('另有 1 项未处理'))
    })
  })

  it('补全失败 → 如实报错', async () => {
    mocked.autofillTemplateModules.mockRejectedValue(new Error('文件被占用'))
    const { onErr } = render()
    fireEvent.click(screen.getByRole('button', { name: '自动补全' }))
    await waitFor(() => { expect(onErr).toHaveBeenCalled() })
  })
})
