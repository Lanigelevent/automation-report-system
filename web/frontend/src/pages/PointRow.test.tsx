// PointRow（测点表格行）的 memo 契约判据（2026-11-13 性能优化配套）。
//
// 为什么值得单独立一个文件：这个组件存在的唯一理由就是「按键时只重渲那一行」。
// 而这条优化**坏了是没有报错的** —— 界面照常工作、值照常保存，只是每次按键多付
// 几百次协调。没有判据的话，将来任何人加一个不稳定的 prop（传个新对象、内联
// 箭头、丢了 useCallback）都会把它悄悄卸掉，且没有任何测试会红。
//
// 观测手法：`FIELDS.map` 是 PointRow 每次渲染必然调用一次的方法（四个输入框那一
// 行），也是页面自身每次渲染固定调用三次的方法（colgroup / 表头 / 批量行）。
// 于是「一次交互后 FIELDS.map 被调了几次」就是**真实渲染次数**的可断言投影：
//   · 只打一个字的按键 ⇒ 页面 3 次 + 被打字那一行 1 次 = 4 次；
//   · memo 被击穿 ⇒ 3 + 行数（40 行时 43 次）。
// 不用 <Profiler>：它的 onRender 在子树被 memo 跳过时**照样触发**（实测），
// 量到的是 Profiler 自己的更新，不是子树渲染 —— 拿它当判据会恒真。
import { describe, it, expect, vi, afterEach } from 'vitest'
import { cleanup, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { ReactElement } from 'react'

import { PointRow, Points } from './Points'
import { FIELDS } from './pointsLogic'
import { api } from '../lib/api'
import { ThemeProvider } from '../theme'
import { ToastProvider } from '../toast'
import { renderWithProviders } from '../test/helpers'
import type { AppData, PointGroupItem, PointsPayload, TemplateItem } from '../types'

vi.mock('../lib/api', () => ({
  api: {
    settings: vi.fn().mockResolvedValue({}),
    getTemplatePoints: vi.fn(),
    saveTemplatePoints: vi.fn(),
    getTemplatePointsConfig: vi.fn(),
  },
}))

const mocked = vi.mocked(api)

const P: PointGroupItem = {
  pointId: 'P1', block: 0, rows: [2], subKeys: [''], label: '垂直位移/P1',
  merged: false, rowCount: 1, initValue: 6.6,
  noiseMin: null, noiseMax: null, alarm: null, step: null,
} as PointGroupItem

function baseProps() {
  return {
    p: P,
    subKeyHeader: '',
    vNoiseMin: '', vNoiseMax: '', vAlarm: '', vStep: '',
    placeholders: { noiseMin: '-1.6', noiseMax: '0.5', alarm: '19.6', step: '0.5' },
    dirty: false,
    configured: false,
    open: false,
    disabled: false,
    onChange: vi.fn(),
    onBlur: vi.fn(),
    onToggleOpen: vi.fn(),
    onClear: vi.fn(),
  }
}

/** 给 FIELDS.map 装上计数间谍（调用照常透传，只记录次数）。 */
function spyFieldMap() {
  return vi.spyOn(FIELDS as unknown as { map: typeof FIELDS.map }, 'map')
}

beforeEach(() => {
  // ⚠ restoreAllMocks 会把 vi.fn 的实现清空 ⇒ 每个用例前必须重新贴回返回值，
  // 否则 ThemeProvider 挂载时拿到 undefined.then 当场崩（与 Points.test 同口径）。
  mocked.settings.mockResolvedValue({} as never)
})

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()          // 只还原 FIELDS.map 间谍；api mock 由 beforeEach 重新贴值
})

describe('PointRow：memo 契约（单元）', () => {
  it('props 逐项相等 ⇒ 不重渲染（FIELDS.map 只被挂件那一次调用）', () => {
    const spy = spyFieldMap()
    const props = baseProps()
    const view = render(<PointRow {...props} />)
    expect(spy).toHaveBeenCalledTimes(1)                    // 挂件本身

    view.rerender(<PointRow {...props} />)                  // 全新元素、逐项相等的 props
    view.rerender(<PointRow {...props} dirty={false} />)
    expect(spy).toHaveBeenCalledTimes(1)                    // 仍然只有挂件那次
  })

  it('显示值真的变了 ⇒ 照常重渲染（memo 不是把行焊死）', () => {
    const spy = spyFieldMap()
    const props = baseProps()
    const view = render(<PointRow {...props} />)
    view.rerender(<PointRow {...props} vAlarm="20" />)
    expect(spy).toHaveBeenCalledTimes(2)
  })

  it('任一维度变化都会重渲染：dirty / configured / open / disabled', () => {
    for (const patch of [{ dirty: true }, { configured: true }, { open: true }, { disabled: true }]) {
      const spy = spyFieldMap()
      const props = baseProps()
      const view = render(<PointRow {...props} />)
      view.rerender(<PointRow {...props} {...patch} />)
      expect(spy, `patch=${JSON.stringify(patch)} 应触发一次重渲染`).toHaveBeenCalledTimes(2)
      vi.restoreAllMocks()
    }
  })

  it('回调身份变了也会重渲染（父侧 useCallback 就是为守住这条）', () => {
    const spy = spyFieldMap()
    const props = baseProps()
    const view = render(<PointRow {...props} />)
    view.rerender(<PointRow {...props} onChange={vi.fn()} />)
    expect(spy).toHaveBeenCalledTimes(2)
  })

  it('反例：占位符对象每次给新对象 ⇒ memo 被击穿（钉住 props 形状约定）', () => {
    const spy = spyFieldMap()
    const props = baseProps()
    const view = render(<PointRow {...props} />)
    view.rerender(<PointRow {...props} placeholders={{ ...props.placeholders }} />)  // 内容同、身份新
    expect(spy).toHaveBeenCalledTimes(2)
  })

  it('行内交互照常工作：清空按钮与展开按钮都点到父侧回调上', async () => {
    const props = baseProps()
    props.configured = true
    const user = userEvent.setup()
    render(<PointRow {...props} />)

    await user.click(screen.getByRole('button', { name: '清空 P1 的逐点参数' }))
    expect(props.onClear).toHaveBeenCalledTimes(1)

    const merged = baseProps()
    merged.p = { ...P, merged: true, rowCount: 3, subKeys: ['1', '2', '3'] }
    render(<PointRow {...merged} />)
    await user.click(screen.getByRole('button', { name: /展开 P1 的 3 行数据/ }))
    expect(merged.onToggleOpen).toHaveBeenCalledTimes(1)
  })
})

/* --------------------------------------------------------------------------- */
/* 集成：整页打字时，只有那一行重渲染（父侧 props 稳定性的真正判据）                 */
/* --------------------------------------------------------------------------- */

const ROW_COUNT = 40

function bigPayload(): PointsPayload {
  const points: PointGroupItem[] = Array.from({ length: ROW_COUNT }, (_, i) => ({
    pointId: `P${String(i + 1).padStart(2, '0')}`,
    block: 0, rows: [i + 2], subKeys: [''], label: `垂直位移/P${i + 1}`,
    merged: false, rowCount: 1, initValue: 6.6,
    noiseMin: null, noiseMax: null, alarm: null, step: null,
  })) as PointGroupItem[]
  return {
    templatePath: 'C:/fake/汇总表.xlsm',
    sheets: [{
      name: '垂直位移', family: 'F1', merge: false, subKeyHeader: '', unit: '',
      pointCount: ROW_COUNT, rowCount: ROW_COUNT,
      sheetParams: { noise_min: -1.6, noise_max: 0.5, alarm: 19.6, step: 0.5 },
      points,
    }],
    summary: { sheetCount: 1, pointCount: ROW_COUNT, rowCount: ROW_COUNT, configured: 0 },
    config: { path: 'C:/fake/point_params.csv', exists: false, count: 0, problems: [] },
  } as PointsPayload
}

const TPL: TemplateItem = { id: 't1', name: '汇总表' } as TemplateItem

function bigData(): AppData {
  return {
    systemInfo: null, engine: null, stats: null, projects: [], datasets: [],
    reports: [], templates: [TPL], templatesExcluded: [], loading: false, error: null, settings: null,
  }
}

function wrappedBig(): ReactElement {
  return <ThemeProvider><ToastProvider><Points data={bigData()} /></ToastProvider></ThemeProvider>
}

describe('PointRow：memo 契约（集成：整页打字只惊动那一行）', () => {
  it('在 40 行里打一个字符：FIELDS.map 调用数 = 页面 3 次 + 1 行，远小于 43', async () => {
    mocked.getTemplatePoints.mockResolvedValue(bigPayload() as never)
    renderWithProviders(wrappedBig())
    await waitFor(() => expect(screen.getByLabelText('P01 的噪声下限')).toBeTruthy())

    const spy = spyFieldMap()
    spy.mockClear()                                       // 只量打字这一刻
    const user = userEvent.setup()
    await user.type(screen.getByLabelText('P01 的噪声下限'), '1')

    // 下界钉住「页面确实重渲染了」——否则打字没触发任何渲染时，本断言会假绿；
    // 上界钉住「其余 39 行没有跟着重渲染」——memo 被击穿时这里是 3 + 40 = 43。
    const calls = spy.mock.calls.length
    expect(calls).toBeGreaterThan(2)
    expect(calls).toBeLessThan(10)
  })

  it('对照：切换搜索词让整页重算时，行数不变多（行 props 仍逐项相等）', async () => {
    mocked.getTemplatePoints.mockResolvedValue(bigPayload() as never)
    renderWithProviders(wrappedBig())
    await waitFor(() => expect(screen.getByLabelText('P01 的噪声下限')).toBeTruthy())

    const spy = spyFieldMap()
    spy.mockClear()
    const user = userEvent.setup()
    await user.type(screen.getByLabelText('查找测点'), 'P')

    // 搜索只改 query：页面自身重渲染（query 一次 + setPage(0) effect 一次 = 6 次
    // FIELDS.map），行们 props 逐项相等 ⇒ 一行都不重渲。memo 被击穿时这里会变成
    // 6 + 40 = 46。阈值取 12：放行 effect 带来的那一倍，仍远低于 46。
    const calls = spy.mock.calls.length
    expect(calls).toBeGreaterThan(2)
    expect(calls).toBeLessThan(12)
  })
})
