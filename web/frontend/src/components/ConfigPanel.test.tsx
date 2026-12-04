// ConfigPanel · 数据源选择卡的信息可见性（2026-10-17 O3 补测）。
//
// 覆盖率扫描：funcs 33%、lines 90% —— 缺的**全是渲染分支**，说明此前只测了 happy path
// （有模板、无被排除候选、日报表已选）。而这几条分支恰恰是"信息不藏起来"的落点：
//   · 被排除的候选文件要**照实列出原因**（剔掉只是不让用户点到注定失败的文件）；
//   · 真实 WPS 模式下未选模板要**显性提示**（否则用户点「生成」才发现建不了任务）；
//   · 日报表的状态要能说明「为什么这次不能逐轮 / 不能导 PDF」。
import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, screen } from '@testing-library/react'

import { ConfigPanel } from './ConfigPanel'
import { renderWithProviders } from '../test/helpers'
import type { RunParams, TemplateItem } from '../types'

vi.mock('../lib/api', () => ({
  api: {
    settings: vi.fn().mockResolvedValue({ theme: 'light' }),
    patchSettings: vi.fn().mockResolvedValue({}),
    templateConfig: vi.fn().mockResolvedValue({
      configSheet: '_Config', detectedSheets: [], randomParams: {}, stamp: '1',
      groups: { fields: [] }, values: {}, switches: { sheets: [], configOnly: [], enabled: 0, total: 0 },
      warnings: [],
    }),
  },
}))

afterEach(() => {
  cleanup()
  vi.clearAllMocks()
})

const RUN_PARAMS: RunParams = {
  rounds: 1, exportPdf: false, pdfMode: 'com', recalcMode: 'full',
  sleepScale: 1, macro: 'MF_AppendData', dailyPath: null, pdfPath: null, pdfAppendDate: false, randomSeed: 0,
}

function makeTemplate(over: Partial<TemplateItem> = {}): TemplateItem {
  return {
    id: 't1', name: '汇总表.xlsm', file: '汇总表.xlsm', path: 'C:/t/汇总表.xlsm',
    size: 1024, updatedAt: '2026-10-01T08:00:00Z', exists: true, kind: 'summary', ...over,
  }
}

function render(over: Partial<Parameters<typeof ConfigPanel>[0]> = {}) {
  const onSave = vi.fn()
  const r = renderWithProviders(
    <ConfigPanel
      defaultOpen
      templates={[makeTemplate()]}
      templateId=""
      onTemplateId={vi.fn()}
      dailyTemplates={[]}
      dailyErr={null}
      runParams={RUN_PARAMS}
      onSave={onSave}
      thresholdMm={30}
      needTemplate={false}
      onChanged={vi.fn()}
      {...over}
    />,
  )
  return { ...r, onSave }
}

describe('ConfigPanel · 被排除的候选要照实列出', () => {
  it('列出数量与各自原因（不把信息藏起来）', () => {
    render({ excluded: [{ name: '旧表.xlsx', path: 'C:/t/旧表.xlsx', reason: '缺少配置表' },
                        { name: '报表.xlsx', path: 'C:/t/报表.xlsx', reason: '文件名像日报表' }] })
    expect(screen.getByText(/另有 2 个文件未列入候选/)).toBeTruthy()
    expect(screen.getByText(/旧表\.xlsx：缺少配置表/)).toBeTruthy()
    expect(screen.getByText(/报表\.xlsx：文件名像日报表/)).toBeTruthy()
  })

  it('超过 3 个时只列前 3 个并标「…」', () => {
    render({
      excluded: [1, 2, 3, 4, 5].map((i) => ({
        name: `f${i}.xlsx`, path: `C:/t/f${i}.xlsx`, reason: '不符合',
      })),
    })
    expect(screen.getByText(/另有 5 个文件未列入候选/)).toBeTruthy()
    expect(screen.getByText(/f1\.xlsx/)).toBeTruthy()
    expect(screen.queryByText(/f4\.xlsx/)).toBeNull()
    expect(screen.getByText(/…/)).toBeTruthy()
  })
})

describe('ConfigPanel · 真实 WPS 模式缺模板必须显性提示', () => {
  it('needTemplate → 说明「无法创建生成任务」', () => {
    render({ needTemplate: true })
    expect(screen.getByText(/当前为真实 WPS 模式，未选模板时无法创建生成任务/)).toBeTruthy()
  })

  it('不缺模板时不显示该提示', () => {
    render({ needTemplate: false })
    expect(screen.queryByText(/无法创建生成任务/)).toBeNull()
  })
})

describe('ConfigPanel · 日报表状态文案（四态）', () => {
  it('拉取失败 → 如实报错', () => {
    render({ dailyErr: '后端 500' })
    expect(screen.getByText(/日报表列表拉取失败：后端 500/)).toBeTruthy()
  })

  it('已选定 → 说明运行时会刷新外链并保存', () => {
    render({ runParams: { ...RUN_PARAMS, dailyPath: 'D:/日报表.xlsx' } })
    expect(screen.getByText(/已选定：运行时会打开它、刷新其指向汇总表的外部链接并保存/)).toBeTruthy()
  })

  it('有候选但未选 → 点明「无法逐轮 / 无法导 PDF」的后果', () => {
    render({ dailyTemplates: [makeTemplate({ id: 'd1', kind: 'daily' })] })
    expect(screen.getByText(/无法进入逐轮模式，也无法导出 PDF/)).toBeTruthy()
  })

  it('一个候选都没有 → 说明两条发现依据（文件名 **或** 指向汇总表的外链）', () => {
    render({ dailyTemplates: [] })
    expect(screen.getByText(/未扫到日报表（文件名含「日报表\/日报」，或含指向汇总表的外部链接/)).toBeTruthy()
  })

  it('选择日报表 → onSave({dailyPath})；清空 → null', () => {
    const { onSave } = render({
      dailyTemplates: [makeTemplate({ id: 'd1', name: '日报表.xlsx', path: 'D:/日报表.xlsx', kind: 'daily' })],
    })
    const sel = screen.getByLabelText('日报表（可选）')
    fireEvent.change(sel, { target: { value: 'D:/日报表.xlsx' } })
    expect(onSave).toHaveBeenCalledWith({ dailyPath: 'D:/日报表.xlsx' })
    fireEvent.change(sel, { target: { value: '' } })
    expect(onSave).toHaveBeenCalledWith({ dailyPath: null })
  })
})

describe('ConfigPanel · 折叠头', () => {
  it('点击与 Enter/Space 都能切换 aria-expanded', () => {
    const { container } = render({ defaultOpen: true })
    const head = container.querySelector('[role="button"][aria-expanded]') as HTMLElement
    expect(head.getAttribute('aria-expanded')).toBe('true')
    fireEvent.click(head)
    expect(head.getAttribute('aria-expanded')).toBe('false')
    fireEvent.keyDown(head, { key: 'Enter' })
    expect(head.getAttribute('aria-expanded')).toBe('true')
    fireEvent.keyDown(head, { key: ' ' })
    expect(head.getAttribute('aria-expanded')).toBe('false')
  })
})
