// 逐测点参数页的**用户可见行为**判据（§295 视觉复核后补）。
//
// 最重要的一条是「模板列表异步到达」：初版页面除了页头全黑，服务日志里连
// `/points` 请求都没有 —— 因为 tplId 用 `useState(data.templates[0]?.id)` 初始化，
// 首帧模板还没到就永远是空串。这里用「先空后到」的 rerender 钉住它。
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { act, cleanup, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { ReactElement } from 'react'

import { Points } from './Points'
import { canNavigate } from '../hooks'
import { api } from '../lib/api'
import { ThemeProvider } from '../theme'
import { ToastProvider } from '../toast'
import { renderWithProviders } from '../test/helpers'
import type { AppData, PointsPayload, TemplateItem } from '../types'

vi.mock('../lib/api', () => ({
  api: {
    settings: vi.fn().mockResolvedValue({}),
    getTemplatePoints: vi.fn(),
    saveTemplatePoints: vi.fn(),
    getTemplatePointsConfig: vi.fn(),
  },
}))

const mocked = vi.mocked(api)

const TPL: TemplateItem = { id: 't1', name: '汇总表' } as TemplateItem

const PAYLOAD: PointsPayload = {
  templatePath: 'C:/fake/汇总表.xlsm',
  sheets: [
    {
      name: '垂直位移', family: 'F1', merge: false, subKeyHeader: '', unit: '',
      pointCount: 2, rowCount: 2,
      sheetParams: { noise_min: -1.6, noise_max: 0.5, alarm: 19.6, step: 0.5 },
      points: [
        { pointId: 'P1', block: 0, rows: [2], subKeys: [''], label: '垂直位移/P1',
          merged: false, rowCount: 1, initValue: 6.6,
          noiseMin: null, noiseMax: null, alarm: null, step: null },
        { pointId: 'P2', block: 0, rows: [3], subKeys: [''], label: '垂直位移/P2',
          merged: false, rowCount: 1, initValue: 6.7,
          noiseMin: null, noiseMax: null, alarm: null, step: null },
      ],
    },
    {
      name: '墙身测斜', family: 'F4', merge: true, subKeyHeader: '深度', unit: 'mm/m',
      pointCount: 1, rowCount: 5, sheetParams: {},
      points: [
        { pointId: 'Z-01', block: 0, rows: [2, 3, 4, 5, 6],
          subKeys: ['1', '2', '3', '4', '5'], label: 'Z-01（5 行数据共享）',
          merged: true, rowCount: 5, initValue: null,
          noiseMin: null, noiseMax: null, alarm: null, step: null },
      ],
    },
  ],
  summary: { sheetCount: 2, pointCount: 3, rowCount: 7, configured: 0 },
  config: { path: 'C:/fake/point_params.csv', exists: false, count: 0, problems: [] },
}

function makeData(templates: TemplateItem[], loading = false): AppData {
  return {
    systemInfo: null, engine: null, stats: null, projects: [], datasets: [],
    reports: [], templates, templatesExcluded: [], loading, error: null, settings: null,
  }
}

/** rerender 时保留同一批 Provider，只换 data —— 模拟真实 App 的数据异步到达。 */
function wrapped(data: AppData): ReactElement {
  return <ThemeProvider><ToastProvider><Points data={data} /></ToastProvider></ThemeProvider>
}

beforeEach(() => {
  cleanup()
  vi.clearAllMocks()
  mocked.settings.mockResolvedValue({} as never)
  mocked.getTemplatePoints.mockResolvedValue(PAYLOAD as never)
  mocked.saveTemplatePoints.mockResolvedValue({ path: 'x', rows: 1, points: 1 } as never)
  mocked.getTemplatePointsConfig.mockResolvedValue({ path: 'x', exists: false, csv: '' } as never)
})

describe('逐测点参数页', () => {
  it('模板列表异步到位后必须真的发出识别请求（回归：首帧全黑、零请求）', async () => {
    const { rerender } = renderWithProviders(<Points data={makeData([], true)} />)
    expect(mocked.getTemplatePoints).not.toHaveBeenCalled()

    rerender(wrapped(makeData([TPL])))
    await waitFor(() => expect(mocked.getTemplatePoints).toHaveBeenCalledWith('t1'))
    expect(await screen.findByRole('tab', { name: /墙身测斜/ })).toBeTruthy()
    expect(await screen.findByText(/2 张数据表/)).toBeTruthy()
  })

  it('测斜合并行标出「N 行数据共享」，展开能看到每个深度与行号', async () => {
    renderWithProviders(<Points data={makeData([TPL])} />)
    const tab = await screen.findByRole('tab', { name: /墙身测斜/ })
    await userEvent.click(tab)
    expect(screen.getByText(/5 行数据共享/)).toBeTruthy()

    await userEvent.click(screen.getByRole('button', { name: /展开 Z-01/ }))
    expect(screen.getByText(/共 5 行数据，共享上面这一套参数/)).toBeTruthy()
    expect(screen.getByText(/深度 1 · 第 2 行/)).toBeTruthy()
  })

  it('保存后仍留在当前工作表（回归：保存完被踢回第 1 页）', async () => {
    renderWithProviders(<Points data={makeData([TPL])} />)
    const tab = await screen.findByRole('tab', { name: /墙身测斜/ })
    await userEvent.click(tab)

    const input = screen.getByLabelText('Z-01 的报警线')
    await userEvent.type(input, '35')
    await userEvent.click(screen.getByRole('button', { name: /保存 1 处改动/ }))

    await waitFor(() => expect(mocked.saveTemplatePoints).toHaveBeenCalled())
    expect(mocked.getTemplatePoints.mock.calls.length).toBeGreaterThanOrEqual(2) // 重载
    await waitFor(() => expect(
      screen.getByRole('tab', { name: /墙身测斜/ }).getAttribute('aria-selected'),
    ).toBe('true'))
    expect(screen.getByRole('tab', { name: /垂直位移/ }).getAttribute('aria-selected')).toBe('false')
  })

  it('表级默认值显示为摘要与四个输入框的灰字', async () => {
    renderWithProviders(<Points data={makeData([TPL])} />)
    await screen.findByRole('tab', { name: /垂直位移/ })
    expect(screen.getByText(/表级默认：噪声 -1.6 ~ 0.5 · 报警线 19.6 · 步长 0.5/)).toBeTruthy()
    expect((screen.getByLabelText('P1 的报警线') as HTMLInputElement).placeholder).toBe('19.6')
    expect((screen.getByLabelText('P1 的修正步长') as HTMLInputElement).placeholder).toBe('0.5')
  })

  it('搜索按点号/副键过滤，并给出「显示 N / M」的计数', async () => {
    renderWithProviders(<Points data={makeData([TPL])} />)
    await screen.findByRole('tab', { name: /垂直位移/ })
    await userEvent.type(screen.getByLabelText('查找测点'), 'P2')
    expect(screen.getByText(/本页显示第 1–1 个（共 1 个符合条件）/)).toBeTruthy()
    expect(screen.queryByLabelText('P1 的报警线')).toBeNull()
  })

  it('批量填入只作用于空白点，并在保存前显示改动条数', async () => {
    renderWithProviders(<Points data={makeData([TPL])} />)
    await screen.findByRole('tab', { name: /垂直位移/ })
    await userEvent.type(screen.getByLabelText('批量报警线'), '30')
    await userEvent.click(screen.getByRole('button', { name: '填充' }))
    expect(screen.getByRole('button', { name: /保存 2 处改动/ })).toBeTruthy()
    expect(screen.getByText(/待保存的改动（2）/)).toBeTruthy()
  })

  it('批量填入尊重当前筛选范围：搜 P2 后不会把 P1 也改掉', async () => {
    renderWithProviders(<Points data={makeData([TPL])} />)
    await screen.findByRole('tab', { name: /垂直位移/ })
    await userEvent.type(screen.getByLabelText('查找测点'), 'P2')
    await userEvent.type(screen.getByLabelText('批量报警线'), '30')
    await userEvent.click(screen.getByRole('button', { name: '填充' }))
    expect(screen.getByRole('button', { name: /保存 1 处改动/ })).toBeTruthy()

    await userEvent.clear(screen.getByLabelText('查找测点'))
    expect((screen.getByLabelText('P1 的报警线') as HTMLInputElement).value).toBe('')
    expect((screen.getByLabelText('P2 的报警线') as HTMLInputElement).value).toBe('30')
  })
})

/** §296 第二轮真机视觉复核后的增量行为判据（批量行列对齐 / 中间态 / 防丢失 / a11y）。 */
describe('逐测点参数页 · 体验补强', () => {
  const TPL2: TemplateItem = { id: 't2', name: '另一份汇总表' } as TemplateItem

  const withConfigured = (): PointsPayload => {
    const p = JSON.parse(JSON.stringify(PAYLOAD)) as PointsPayload
    p.sheets[0].points[0].alarm = 20
    p.summary.configured = 1
    return p
  }

  it('批量输入在表头第二行、与四个数据列同宽；窄屏靠 colgroup 保底不挤扁', async () => {
    renderWithProviders(<Points data={makeData([TPL])} />)
    await screen.findByRole('tab', { name: /垂直位移/ })
    const table = document.querySelector('table') as HTMLTableElement
    expect(table.classList.contains('table-fixed')).toBe(true)
    expect(table.querySelectorAll('colgroup col')).toHaveLength(2 + 4)
    expect(document.querySelector('thead tr:nth-child(2) input[aria-label="批量报警线"]')).toBeTruthy()
    expect(document.querySelector('thead tr:nth-child(2)')?.querySelectorAll('td')).toHaveLength(5)
  })

  it('表头标出单位，已配置的点有标记且能一键清空该点', async () => {
    mocked.getTemplatePoints.mockResolvedValue(withConfigured() as never)
    renderWithProviders(<Points data={makeData([TPL])} />)
    await screen.findByRole('tab', { name: /垂直位移/ })
    expect(screen.getByText('已配置')).toBeTruthy()

    await userEvent.click(screen.getByRole('button', { name: '清空 P1 的逐点参数' }))
    expect(screen.getByRole('button', { name: /保存 1 处改动/ })).toBeTruthy()
    expect((screen.getByLabelText('P1 的报警线') as HTMLInputElement).value).toBe('')
    // 四项都得置空，只清报警线会让残留的覆盖值继续生效（判据要有判别力）
    await userEvent.click(screen.getByRole('button', { name: /保存 1 处改动/ }))
    await waitFor(() => expect(mocked.saveTemplatePoints).toHaveBeenCalled())
    const items = mocked.saveTemplatePoints.mock.calls[0][1]
    expect(items[0]).toMatchObject({
      sheet: '垂直位移', pointId: 'P1',
      noiseMin: null, noiseMax: null, alarm: null, step: null,
    })
  })

  it('输入中间态不被回退，失焦才判非法且不产生改动', async () => {
    renderWithProviders(<Points data={makeData([TPL])} />)
    await screen.findByRole('tab', { name: /垂直位移/ })
    const input = screen.getByLabelText('P1 的报警线') as HTMLInputElement
    await userEvent.type(input, '-')
    expect(input.value).toBe('-')                 // 关键：不能一输入负号就被打回空串
    await userEvent.tab()
    expect(input.value).toBe('')
    expect(screen.getByRole('button', { name: '保存' })).toBeTruthy()
  })

  it('撤销改动一键丢弃全部草稿；有改动时关窗口会拦截', async () => {
    renderWithProviders(<Points data={makeData([TPL])} />)
    await screen.findByRole('tab', { name: /垂直位移/ })
    await userEvent.type(screen.getByLabelText('P1 的报警线'), '25')
    expect(screen.getByRole('button', { name: /保存 1 处改动/ })).toBeTruthy()

    const e = new Event('beforeunload', { cancelable: true })
    window.dispatchEvent(e)
    expect(e.defaultPrevented).toBe(true)

    await userEvent.click(screen.getByRole('button', { name: '撤销改动' }))
    expect(screen.getByRole('button', { name: '保存' })).toBeTruthy()
    expect((screen.getByLabelText('P1 的报警线') as HTMLInputElement).value).toBe('')
  })

  it('未保存改动时应用内切页被离页守卫拦截（取消不放行、确认才放行）', async () => {
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false)
    const { unmount } = renderWithProviders(<Points data={makeData([TPL])} />)
    await screen.findByRole('tab', { name: /垂直位移/ })
    expect(canNavigate('task')).toBe(true)
    await userEvent.type(screen.getByLabelText('P1 的报警线'), '25')
    expect(canNavigate('task')).toBe(false)
    expect(confirm).toHaveBeenCalledTimes(1)
    confirm.mockReturnValue(true)
    expect(canNavigate('task')).toBe(true)
    confirm.mockRestore()
    unmount()
  })

  it('未保存改动时切模板要先确认，取消就留在原模板', async () => {
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false)
    renderWithProviders(<Points data={makeData([TPL, TPL2])} />)
    await screen.findByRole('tab', { name: /垂直位移/ })
    await userEvent.type(screen.getByLabelText('P1 的报警线'), '25')

    await userEvent.selectOptions(screen.getByLabelText('汇总表'), 't2')
    expect(confirm).toHaveBeenCalled()
    expect(mocked.getTemplatePoints).not.toHaveBeenCalledWith('t2')
    expect((screen.getByLabelText('汇总表') as HTMLSelectElement).value).toBe('t1')

    confirm.mockReturnValue(true)
    await userEvent.selectOptions(screen.getByLabelText('汇总表'), 't2')
    await waitFor(() => expect(mocked.getTemplatePoints).toHaveBeenCalledWith('t2'))
    confirm.mockRestore()
  })

  it('页签支持方向键，且 tabpanel 与当前页签关联', async () => {
    renderWithProviders(<Points data={makeData([TPL])} />)
    const first = await screen.findByRole('tab', { name: /垂直位移/ })
    first.focus()
    await userEvent.keyboard('{ArrowRight}')
    expect(screen.getByRole('tab', { name: /墙身测斜/ }).getAttribute('aria-selected')).toBe('true')
    const panel = document.querySelector('[role="tabpanel"]')
    expect(panel?.getAttribute('aria-labelledby')).toBe('points-tab-1')
  })

  it('表头带单位后缀（合并表 mm/m），导出文件名带模板名', async () => {
    let downloaded = ''
    const clickSpy = vi.spyOn(HTMLAnchorElement.prototype, 'click')
      .mockImplementation(function (this: HTMLAnchorElement) { downloaded = this.download })
    Object.defineProperty(URL, 'createObjectURL', { value: () => 'blob:fake', configurable: true })
    Object.defineProperty(URL, 'revokeObjectURL', { value: () => undefined, configurable: true })

    renderWithProviders(<Points data={makeData([TPL])} />)
    await screen.findByRole('tab', { name: /垂直位移/ })
    await userEvent.click(screen.getByRole('tab', { name: /墙身测斜/ }))
    expect(screen.getAllByText('(mm/m)')).toHaveLength(4)

    await userEvent.click(screen.getByRole('button', { name: '导出 CSV' }))
    expect(downloaded).toContain('汇总表')
    expect(downloaded).toMatch(/^测点参数_.+_\d{4}-\d{2}-\d{2}\.csv$/)
    clickSpy.mockRestore()
  })

  it('大表分页：默认每页 100，可翻页/切全部；搜索后回到第 1 页', async () => {
    const many = JSON.parse(JSON.stringify(PAYLOAD)) as PointsPayload
    many.sheets[0].points = Array.from({ length: 250 }, (_, i) => ({
      pointId: `P${i + 1}`, block: 0, rows: [i + 2], subKeys: [''], label: `P${i + 1}`,
      merged: false, rowCount: 1, initValue: null,
      noiseMin: null, noiseMax: null, alarm: null, step: null,
    }))
    many.sheets[0].pointCount = 250
    many.summary.pointCount = 250
    mocked.getTemplatePoints.mockResolvedValue(many as never)

    renderWithProviders(<Points data={makeData([TPL])} />)
    await screen.findByRole('tab', { name: /垂直位移/ })
    expect(screen.getAllByLabelText(/的报警线/)).toHaveLength(100)

    await userEvent.click(screen.getByRole('button', { name: '下一页' }))
    expect(screen.getAllByLabelText(/的报警线/)).toHaveLength(100)
    expect(screen.getByLabelText('P101 的报警线')).toBeTruthy()

    await userEvent.selectOptions(screen.getByLabelText('每页行数'), '0')
    expect(screen.getAllByLabelText(/的报警线/)).toHaveLength(250)

    await userEvent.type(screen.getByLabelText('查找测点'), 'P250')
    await waitFor(() => expect(screen.getAllByLabelText(/的报警线/)).toHaveLength(1))
    expect(screen.getByLabelText('P250 的报警线')).toBeTruthy()
    expect(screen.queryByLabelText('P1 的报警线')).toBeNull()
  })

  it('横向滚动时首列吸附（sticky left-0），不跟着表格滑走', async () => {
    renderWithProviders(<Points data={makeData([TPL])} />)
    await screen.findByRole('tab', { name: /垂直位移/ })
    const th = document.querySelector('thead tr:first-child th') as HTMLElement
    expect(th.className).toContain('sticky')
    expect(th.className).toContain('left-0')
    const td = document.querySelector('tbody tr td') as HTMLElement
    expect(td.className).toContain('sticky')
    expect(td.className).toContain('left-0')
  })
})

describe('逐测点参数页 · 未保存改动的保护（discardOk）', () => {
  it('有未保存改动时点「重新识别」⇒ 弹确认；选「取消」一个请求都不发（不丢用户改动）', async () => {
    const confirmSpy = vi.spyOn(window, 'confirm').mockReturnValue(false)
    renderWithProviders(<Points data={makeData([TPL])} />)
    await userEvent.click(await screen.findByRole('tab', { name: /墙身测斜/ }))

    const input = screen.getByLabelText('Z-01 的报警线')
    await userEvent.clear(input)
    await userEvent.type(input, '9.9')
    const before = mocked.getTemplatePoints.mock.calls.length

    await userEvent.click(screen.getByRole('button', { name: /重新识别/ }))
    expect(confirmSpy).toHaveBeenCalled()                    // 确实问了
    expect(mocked.getTemplatePoints.mock.calls.length).toBe(before)  // 但没重新拉
    confirmSpy.mockRestore()
  })

  it('没有未保存改动 ⇒ 不弹确认，直接重新识别（短路分支，别让用户白点一次确认）', async () => {
    const confirmSpy = vi.spyOn(window, 'confirm')
    renderWithProviders(<Points data={makeData([TPL])} />)
    await screen.findByRole('tab', { name: /墙身测斜/ })
    const before = mocked.getTemplatePoints.mock.calls.length

    await userEvent.click(screen.getByRole('button', { name: /重新识别/ }))
    expect(confirmSpy).not.toHaveBeenCalled()
    await waitFor(() => expect(mocked.getTemplatePoints.mock.calls.length)
      .toBeGreaterThan(before))
    confirmSpy.mockRestore()
  })
})

// --------------------------------------------------------------------------- //
// 竞态守卫（§392）：切模板时**后到的旧响应**不许覆盖新模板
//
// 为什么值得单钉：`load()` 里三处 `if (mine !== seq.current)` 是"过期响应丢弃"，
// 出现在成功、失败、收尾各一处。**改坏了完全看不出来** —— 界面照常渲染，只是偶尔
// 显示上一个模板的测点/错误/加载态。这是"静默错数据"最典型的形状（用户按新模板
// 改了参数，写的却是旧模板）。三条分支各钉一次。
// --------------------------------------------------------------------------- //
describe('Points · 切换模板时的竞态守卫', () => {
  const TPL_A = { id: 'A', name: '模板A' } as TemplateItem
  const TPL_B = { id: 'B', name: '模板B' } as TemplateItem
  const withSheet = (name: string): PointsPayload => ({
    ...PAYLOAD,
    sheets: [{ ...PAYLOAD.sheets[0], name }],
  })

  beforeEach(() => {
    cleanup()
    vi.clearAllMocks()
    mocked.settings.mockResolvedValue({} as never)
    mocked.getTemplatePointsConfig.mockResolvedValue({} as never)
  })

  it('成功路径：旧模板的响应后到 ⇒ 丢弃（界面停在新模板）', async () => {
    let releaseA: ((v: PointsPayload) => void) | null = null
    mocked.getTemplatePoints.mockImplementation(((id: string) => {
      if (id === 'A') return new Promise<PointsPayload>((res) => { releaseA = res })
      return Promise.resolve(withSheet('B表'))
    }) as never)

    const { rerender } = renderWithProviders(<Points data={makeData([TPL_A])} />)
    await waitFor(() => expect(mocked.getTemplatePoints).toHaveBeenCalledWith('A'))

    rerender(wrapped(makeData([TPL_B])))
    await waitFor(() => expect(mocked.getTemplatePoints).toHaveBeenCalledWith('B'))
    expect(await screen.findByRole('tab', { name: /B表/ })).toBeTruthy()

    // 旧响应此刻才到 ⇒ 必须被丢弃，不得把界面切回 A表
    await act(async () => { (releaseA as unknown as (v: PointsPayload) => void)(withSheet('A表')) })
    expect(screen.queryByRole('tab', { name: /A表/ })).toBeNull()
    expect(screen.getByRole('tab', { name: /B表/ })).toBeTruthy()
  })

  it('失败路径：旧模板的请求失败后到 ⇒ 不许把错误挂到新模板上', async () => {
    let rejectA: ((e: Error) => void) | null = null
    mocked.getTemplatePoints.mockImplementation(((id: string) => {
      if (id === 'A') return new Promise<PointsPayload>((_res, rej) => { rejectA = rej })
      return Promise.resolve(withSheet('B表'))
    }) as never)

    const { rerender } = renderWithProviders(<Points data={makeData([TPL_A])} />)
    await waitFor(() => expect(mocked.getTemplatePoints).toHaveBeenCalledWith('A'))
    rerender(wrapped(makeData([TPL_B])))
    expect(await screen.findByRole('tab', { name: /B表/ })).toBeTruthy()

    await act(async () => { (rejectA as unknown as (e: Error) => void)(new Error('A 模板读取失败')) })
    // 新模板的数据仍在，且**没有**冒出 A 的错误
    expect(screen.getByRole('tab', { name: /B表/ })).toBeTruthy()
    expect(screen.queryByText(/A 模板读取失败/)).toBeNull()
  })

  it('收尾路径：旧请求的 finally 不许把新模板的 loading 关掉', async () => {
    let releaseA: ((v: PointsPayload) => void) | null = null
    let releaseB: ((v: PointsPayload) => void) | null = null
    mocked.getTemplatePoints.mockImplementation(((id: string) => {
      if (id === 'A') return new Promise<PointsPayload>((res) => { releaseA = res })
      return new Promise<PointsPayload>((res) => { releaseB = res })
    }) as never)

    const { rerender } = renderWithProviders(<Points data={makeData([TPL_A])} />)
    await waitFor(() => expect(mocked.getTemplatePoints).toHaveBeenCalledWith('A'))
    rerender(wrapped(makeData([TPL_B])))
    await waitFor(() => expect(mocked.getTemplatePoints).toHaveBeenCalledWith('B'))

    // A 先完成（过期）⇒ 它的 finally 不能把 B 的"加载中"清掉。
    // ⚠ 观测点必须是**只有 loading=true 才出现**的元素：「正在识别工作表与测点…」。
    //   我第一版用「B 的数据表还没出现」当断言 ⇒ 变异实证 M3（去掉收尾守卫）**照样绿**
    //   —— 因为 loading 被误清后 payload 仍是 null，界面本来也不显示数据表。
    //   这是"断言选错观测点 ⇒ 判据恒真"的教科书例子（同 §388 那两条）。
    await act(async () => { (releaseA as unknown as (v: PointsPayload) => void)(withSheet('A表')) })
    expect(screen.getByText(/正在识别工作表与测点/)).toBeTruthy()
    // B 回来后才渲染
    await act(async () => { (releaseB as unknown as (v: PointsPayload) => void)(withSheet('B表')) })
    expect(await screen.findByRole('tab', { name: /B表/ })).toBeTruthy()
  })
})
