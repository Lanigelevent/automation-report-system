// LineChart · 悬停提示 / 阈值线 / 刻度抽稀（2026-10-17 L2 补测）。
//
// 覆盖率扫描显示该文件 43 条语句、3 个交互函数**全未触发**：图"画出来了"，
// 但鼠标移上去会发生什么、阈值超出量程时怎么标注、点多了日期刻度会不会糊成一片，
// 都没有任何断言。曲线是"看趋势"的唯一出口，这三件事恰恰是它的全部交互面。
import { describe, expect, it, vi } from 'vitest'
import { fireEvent, screen } from '@testing-library/react'

import { LineChart } from './LineChart'
import { renderWithProviders } from '../test/helpers'

const W = 900
const H = 420
const PAD_L = 56
const PAD_R = 16

function makeDates(n: number): string[] {
  return Array.from({ length: n }, (_, i) => `2020-01-${String(i + 1).padStart(2, '0')}`)
}

/** 把 svg 的 rect 造出来：jsdom 默认全 0，会让 hoverIdx 算成 NaN。 */
function stubRect(svg: SVGElement) {
  svg.getBoundingClientRect = () => ({
    left: 0, top: 0, width: W, height: H, right: W, bottom: H, x: 0, y: 0,
    toJSON: () => ({}),
  }) as DOMRect
}

/** 第 i 个数据点对应的鼠标 x 坐标（与组件内的换算保持一致）。 */
function clientXOf(i: number, n: number): number {
  return PAD_L + (i / (n - 1)) * (W - PAD_L - PAD_R)
}

function renderChart(props: Partial<Parameters<typeof LineChart>[0]> = {}) {
  const dates = props.dates ?? ['2020-01-01', '2020-01-02', '2020-01-03']
  const series = props.series ?? [
    { id: 's1', name: '甲测点', values: [1, 2, 3], initial: 0.5 },
    { id: 's2', name: '乙测点', values: [3, 2, null], initial: null },
  ]
  const onToggle = vi.fn()
  const r = renderWithProviders(
    <LineChart dates={dates} series={series} hidden={props.hidden ?? new Set()} onToggle={onToggle}
               thresholdMm={props.thresholdMm} label="历史曲线" />,
  )
  const svg = r.container.querySelector('svg') as SVGElement
  stubRect(svg)
  return { onToggle, svg }
}

describe('LineChart · 悬停提示', () => {
  it('鼠标移到某点：出现竖线 + 该点各系列数值；移开即消失', () => {
    const { svg } = renderChart()
    expect(screen.queryByText(/已选日期/)).toBeNull()

    fireEvent.mouseMove(svg, { clientX: clientXOf(1, 3) })
    // tooltip 逐行列出：首个系列名 + 值（乙测点在 idx=1 有值）
    expect(screen.getByText('甲测点: 2.00')).toBeTruthy()
    expect(screen.getByText('乙测点: 2.00')).toBeTruthy()
    // 图例下方同步显示选中的日期（键盘用户也能读到）
    expect(screen.getByText('已选日期：2020-01-02')).toBeTruthy()

    fireEvent.mouseLeave(svg)
    expect(screen.queryByText(/已选日期/)).toBeNull()
  })

  it('缺失点（null）在提示里显示「—」而不是编造数值', () => {
    const { svg } = renderChart()
    fireEvent.mouseMove(svg, { clientX: clientXOf(2, 3) })
    expect(screen.getByText('乙测点: —')).toBeTruthy()
  })
})

describe('LineChart · 阈值线', () => {
  it('阈值落在量程内 → 画虚线并标注数值', () => {
    renderChart({ thresholdMm: 2.5 })
    expect(screen.getByText('阈值 2.50 mm')).toBeTruthy()
  })

  it('⚠ 阈值超出量程 → 不画线（否则真实数据被压成直线），但要如实标注', () => {
    renderChart({ thresholdMm: 30 })
    expect(screen.getByText(/阈值 30\.00 mm（超出当前量程）/)).toBeTruthy()
  })
})

describe('LineChart · 刻度与图例', () => {
  it('点少（≤6）时每个日期都标出', () => {
    // ⚠ x 轴标签是 iso.slice(2)（省掉「20」），完整值只出现在悬停提示里
    const r = renderChart({ dates: ['2020-01-01', '2020-01-02'] })
    expect(r.svg.querySelectorAll('text').length).toBeGreaterThan(0)
    expect(screen.getByText('20-01-01')).toBeTruthy()
    expect(screen.getByText('20-01-02')).toBeTruthy()
  })

  it('点多时抽稀成 首/中/末 三个刻度（避免标签糊成一片）', () => {
    const r = renderChart({ dates: makeDates(10) })
    // 中位索引 floor(10/2)=5 → dates[5] 是第 6 个日期
    for (const lbl of ['20-01-01', '20-01-06', '20-01-10']) {
      expect(screen.getByText(lbl)).toBeTruthy()
    }
    expect(screen.queryByText('20-01-02')).toBeNull()
    // 3 个 x 标签 + 5 条 y 刻度 = 8，远小于「10 个日期全标」的 15
    expect(r.svg.querySelectorAll('text').length).toBeLessThan(12)
  })

  it('图例点击把 id 交回父级（显隐状态归父级持有）', () => {
    const { onToggle } = renderChart()
    fireEvent.click(screen.getByText('甲测点'))
    expect(onToggle).toHaveBeenCalledWith('s1')
  })

  it('图例列出初值（有则显示，无则不编造）', () => {
    renderChart()
    expect(screen.getByText('（初 0.50）')).toBeTruthy()
    expect(screen.queryByText('（初 —）')).toBeNull()
  })
})

// --------------------------------------------------------------------------- //
// 键盘探索与配色稳定性（2026-11-13 新增）
// --------------------------------------------------------------------------- //
describe('LineChart · 键盘探索（鼠标不是唯一的读数方式）', () => {
  it('聚焦图表后方向键移动十字线，Home/End 跳两端，Esc 收起', () => {
    const { svg } = renderChart({ dates: makeDates(5) })
    // 与鼠标同一份 hoverIdx：键盘给出的读数与悬停完全一致
    svg.focus()
    expect(screen.queryByText(/已选日期/)).toBeNull()

    fireEvent.keyDown(svg, { key: 'ArrowRight' })
    expect(screen.getByText('已选日期：2020-01-01')).toBeTruthy()
    fireEvent.keyDown(svg, { key: 'ArrowRight' })
    expect(screen.getByText('已选日期：2020-01-02')).toBeTruthy()
    fireEvent.keyDown(svg, { key: 'End' })
    expect(screen.getByText('已选日期：2020-01-05')).toBeTruthy()
    fireEvent.keyDown(svg, { key: 'ArrowRight' })      // 末端不越界
    expect(screen.getByText('已选日期：2020-01-05')).toBeTruthy()
    fireEvent.keyDown(svg, { key: 'Home' })
    expect(screen.getByText('已选日期：2020-01-01')).toBeTruthy()
    fireEvent.keyDown(svg, { key: 'ArrowLeft' })       // 首端不越界
    expect(screen.getByText('已选日期：2020-01-01')).toBeTruthy()

    fireEvent.keyDown(svg, { key: 'Escape' })
    expect(screen.queryByText(/已选日期/)).toBeNull()
  })

  it('键盘读数带数值：与悬停提示同一口径（甲测点: 1.00）', () => {
    const { svg } = renderChart({ dates: makeDates(3) })
    svg.focus()
    fireEvent.keyDown(svg, { key: 'ArrowRight' })
    expect(screen.getByText('甲测点: 1.00')).toBeTruthy()
  })

  it('空数据（0 个日期）时方向键不炸', () => {
    const { svg } = renderChart({ dates: [] })
    svg.focus()
    fireEvent.keyDown(svg, { key: 'ArrowRight' })
    fireEvent.keyDown(svg, { key: 'End' })
    expect(screen.queryByText(/已选日期/)).toBeNull()
  })
})

describe('LineChart · 配色按原数组下标（隐藏系列不挪动别人的颜色）', () => {
  it('隐藏第一个系列后，第二个系列仍用调色板第 2 色', () => {
    const r = renderChart({ hidden: new Set(['s1']) })
    const strokes = Array.from(r.svg.querySelectorAll('path'))
      .map((p) => p.getAttribute('stroke'))
      .filter((s): s is string => s !== null)
    // 乙测点是 series[1] ⇒ PALETTE[1] = #f28e2b；若按 visible 下标取会错拿 #4e79a7
    expect(strokes).toContain('#f28e2b')
    expect(strokes).not.toContain('#4e79a7')
  })

  it('无隐藏时两个系列各按原下标取色', () => {
    const r = renderChart()
    const strokes = Array.from(r.svg.querySelectorAll('path'))
      .map((p) => p.getAttribute('stroke'))
      .filter((s): s is string => s !== null)
    expect(strokes).toContain('#4e79a7')      // series[0]
    expect(strokes).toContain('#f28e2b')      // series[1]
  })
})
