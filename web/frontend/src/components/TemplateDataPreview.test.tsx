// TemplateDataPreview · 数据快照弹层（2026-10-17 N4 补测）。
//
// 覆盖率扫描显示该组件 funcs 仅 33%（lines 72.67%）：`toggleSeries`、
// `exportSnapshotCsv`、表格回落失败分支、表格视图整体都**从未被触发**。
// 其中「导出 CSV」是最该有测试的 —— 它自己拼 CSV（BOM / 引号转义 / CRLF / 文件名），
// 拼错了用户拿到的是一份打不开或乱码的文件，而界面不会有任何报错。
import type { ComponentProps } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, screen, waitFor } from '@testing-library/react'

import { TemplateDataPreview } from './TemplateDataPreview'
import { renderWithProviders } from '../test/helpers'
import type { DataPreviewPayload } from '../types'

// 【§313 续】LineChart 探针：记录收到的 series **引用**与渲染次数。
// ⚠ 必须**包一层真实 LineChart**，不能整个替身 —— 图例按钮（显隐开关）就是
// LineChart 自己渲染的，换掉它现有 2 条用例会红成环境噪声（不是产品回归）。
// 不用 <Profiler> —— 它在子树被 memo 跳过时照样触发，数重渲染会恒真（§312 实测）。
const chartProbe: { renders: number; lastSeries: unknown } = { renders: 0, lastSeries: null }
vi.mock('./LineChart', async (importOriginal) => {
  const actual = await importOriginal<typeof import('./LineChart')>()
  return {
    ...actual,
    LineChart: (p: ComponentProps<typeof actual.LineChart>) => {
      chartProbe.renders += 1
      chartProbe.lastSeries = p.series
      return <actual.LineChart {...p} />
    },
  }
})

vi.mock('../lib/api', () => ({
  api: {
    dataPreview: vi.fn(),
    // ThemeProvider 挂载即调这两个（与被测逻辑无关，但缺了会以「is not a function」
    // 的形式炸掉整棵树 —— 报错还指向组件，极易误判成组件坏了）
    settings: vi.fn().mockResolvedValue({ theme: 'light' }),
    patchSettings: vi.fn().mockResolvedValue({}),
  },
}))

import { api } from '../lib/api'

const mocked = vi.mocked(api)

function matrixPayload(over: Partial<DataPreviewPayload> = {}): DataPreviewPayload {
  return {
    sheet: '墙身测斜',
    mode: 'matrix',
    dates: ['2020-08-01', '2020-08-02', '2020-08-03'],
    points: [
      { id: 'JC1', initial: 1.5,
        values: { '2020-08-01': 1, '2020-08-02': 2, '2020-08-03': null } },
      { id: 'JC2', initial: null,
        values: { '2020-08-01': 3, '2020-08-02': 4, '2020-08-03': 5 } },
    ],
    thresholdMm: 30,
    ignoredColumns: [],
    scannedRows: 10,
    truncated: false,
    ...over,
  }
}

const TABLE: DataPreviewPayload = {
  sheet: '墙身测斜', mode: 'table', columns: ['测点', '值'], rows: [['JC1', '1']],
  scannedRows: 5, truncated: false,
}

function render(sheet: string | null = '墙身测斜') {
  return renderWithProviders(
    <TemplateDataPreview templateId="t1" thresholdMm={30} sheet={sheet} onClose={vi.fn()} />,
  )
}

// —— 导出 CSV 需要三件替身：Blob 构造、createObjectURL、a.click() ——
// jsdom 不实现 createObjectURL，也不真的下载；这里捕获 Blob 的**原始字符串**再断言，
// 不依赖 jsdom 的 Blob 是否实现 text()。
// 文件名从**组件创建出来的那个 a 元素**上读（download 属性在 click 前已设好）——
// 用 createElement 挂钩而不是把 click 里的 this 别名出来（后者会触发 no-this-alias）。
let blobs: { parts: unknown[] }[] = []
let anchors: HTMLAnchorElement[] = []

class FakeBlob {
  parts: unknown[]
  constructor(parts: unknown[]) {
    this.parts = parts
    blobs.push(this)
  }
}

beforeEach(() => {
  vi.clearAllMocks()
  // ⚠ clearAllMocks 会清掉 mockResolvedValue 的实现 ⇒ ThemeProvider 挂载时
  // `api.settings().then` 会炸在 undefined 上（报错还指向组件）。故每次重建默认行为。
  mocked.settings.mockResolvedValue({ theme: 'light' } as never)
  mocked.patchSettings.mockResolvedValue({} as never)
  blobs = []
  anchors = []
  vi.stubGlobal('Blob', FakeBlob as unknown as typeof Blob)
  Object.assign(URL, {
    createObjectURL: vi.fn(() => 'blob:mock'),
    revokeObjectURL: vi.fn(),
  })
  const createElement = document.createElement.bind(document)
  vi.spyOn(document, 'createElement').mockImplementation(((tag: string, opts?: ElementCreationOptions) => {
    const el = createElement(tag, opts)
    if (tag === 'a') anchors.push(el as HTMLAnchorElement)
    return el
  }) as typeof document.createElement)
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
})

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('TemplateDataPreview · 曲线视图', () => {
  it('matrix 载荷 → 显示总期数、图例与曲线', async () => {
    mocked.dataPreview.mockResolvedValue(matrixPayload())
    render()
    await waitFor(() => expect(screen.getByText(/共 3 期/)).toBeTruthy())
    // 图例列出两个测点，且默认都是「显示」状态
    expect(screen.getByRole('button', { name: /JC1/ }).getAttribute('aria-pressed')).toBe('true')
    expect(screen.getByRole('button', { name: /JC2/ }).getAttribute('aria-pressed')).toBe('true')
  })

  it('点图例可隐藏/恢复系列（显隐状态由本组件持有）', async () => {
    mocked.dataPreview.mockResolvedValue(matrixPayload())
    render()
    const legend = await screen.findByRole('button', { name: /JC1/ })
    fireEvent.click(legend)
    expect(legend.getAttribute('aria-pressed')).toBe('false')
    fireEvent.click(legend)
    expect(legend.getAttribute('aria-pressed')).toBe('true')
  })

  it('切到「表格」视图：null 显示为「—」而不是 0 或空', async () => {
    mocked.dataPreview.mockResolvedValue(matrixPayload())
    render()
    await waitFor(() => expect(screen.getByText(/共 3 期/)).toBeTruthy())
    fireEvent.click(screen.getByRole('tab', { name: '表格' }))
    // 表头 + 三个日期行；JC1 在 08-03 是 null → 必须显示「—」
    expect(screen.getAllByText('—').length).toBeGreaterThan(0)
    expect(screen.getByText('2020-08-03')).toBeTruthy()
  })
})

describe('TemplateDataPreview · 导出 CSV', () => {
  it('BOM + 全字段加引号 + CRLF + 文件名带表名与日期', async () => {
    mocked.dataPreview.mockResolvedValue(matrixPayload())
    render()
    await waitFor(() => expect(screen.getByText(/共 3 期/)).toBeTruthy())
    fireEvent.click(screen.getByRole('button', { name: '导出 CSV' }))

    expect(blobs).toHaveLength(1)
    const csv = blobs[0].parts[0] as string
    expect(csv.startsWith('\ufeff')).toBe(true)          // WPS/Excel 打开不乱码
    expect(csv).toContain('"日期","JC1","JC2"')
    expect(csv).toContain('\r\n')                        // CRLF，不是 LF
    // 缺失值在 CSV 里是**空串**（表格视图才显示「—」）
    expect(csv).toContain('"2020-08-03","","5"')
    // 文件名：数据快照_<表名>_<YYYY-MM-DD>.csv
    expect(anchors[0]?.download).toMatch(/^数据快照_墙身测斜_\d{4}-\d{2}-\d{2}\.csv$/)
  })

  it('值里含引号时按 CSV 规则转义成双引号', async () => {
    mocked.dataPreview.mockResolvedValue(matrixPayload({
      points: [{ id: 'A"B', initial: null,
                 values: { '2020-08-01': 1, '2020-08-02': 2, '2020-08-03': 3 } }],
    }))
    render()
    await waitFor(() => expect(screen.getByText(/共 3 期/)).toBeTruthy())
    fireEvent.click(screen.getByRole('button', { name: '导出 CSV' }))
    const csv = blobs[0].parts[0] as string
    expect(csv).toContain('"A""B"')                      // 引号翻倍
  })
})

describe('TemplateDataPreview · 取数失败与回落', () => {
  it('matrix 不支持时回落表格模式，并如实报扫描行数', async () => {
    mocked.dataPreview
      .mockRejectedValueOnce(new Error('该表结构暂不支持曲线视图'))
      .mockResolvedValueOnce(TABLE)
    render()
    await waitFor(() => expect(screen.getByText(/末尾 1 行/)).toBeTruthy())
    expect(screen.getByText(/已扫描 5 行/)).toBeTruthy()
    // 第一次 matrix、第二次 table（两次都带 abort signal）
    expect(mocked.dataPreview).toHaveBeenCalledTimes(2)
    expect(mocked.dataPreview.mock.calls[1][2]).toBe('table')
  })

  it('两种模式都失败 → 如实显示错误（不停在「正在读取…」）', async () => {
    mocked.dataPreview
      .mockRejectedValueOnce(new Error('matrix boom'))
      .mockRejectedValueOnce(new Error('table boom'))
    render()
    await waitFor(() => expect(screen.getByText(/table boom/)).toBeTruthy())
    expect(screen.queryByText('正在读取…')).toBeNull()
  })

  it('sheet 为 null 时不渲染弹层', () => {
    mocked.dataPreview.mockResolvedValue(matrixPayload())
    const { container } = render(null)
    expect(container.textContent).toBe('')
    expect(mocked.dataPreview).not.toHaveBeenCalled()
  })
})

// --------------------------------------------------------------------------- //
// §313 续：矩阵序列的引用稳定性
//
// 改前 `filteredDates = allDates.slice(cut)` 每次渲染都新建数组 ⇒
// matrixSeries 的 useMemo 恒失效，points × dates 嵌套 map 每次重算。
// 这里用「切 tab」这种真实用户路径触发无关重渲染，看 series 引用会不会换。
// --------------------------------------------------------------------------- //
describe('TemplateDataPreview · 无关重渲染不重建矩阵序列（§313 续）', () => {
  it('切到表格再切回曲线：组件确实重渲染，但 series 引用不变', async () => {
    mocked.dataPreview.mockResolvedValue(matrixPayload())
    chartProbe.lastSeries = null
    render()
    await waitFor(() => expect(screen.getByText(/共 3 期/)).toBeTruthy())
    const rendersBefore = chartProbe.renders
    const seriesBefore = chartProbe.lastSeries
    expect(seriesBefore).toBeTruthy() // 探针确实读到过，防空断言

    fireEvent.click(screen.getByRole('tab', { name: '表格' }))
    fireEvent.click(screen.getByRole('tab', { name: '曲线' }))

    // 防恒真：组件/图表**确实**又渲染了，不是「什么都没发生所以引用没变」
    expect(chartProbe.renders).toBeGreaterThan(rendersBefore)
    expect(chartProbe.lastSeries).toBe(seriesBefore)
  })
})
