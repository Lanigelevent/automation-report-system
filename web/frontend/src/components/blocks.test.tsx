// blocks.tsx · 拖放上传 / 步骤指示（2026-10-17 O1 补测）。
//
// 为什么优先补这里：`Dropzone` 的拖放是 2026-10-04 R1「F5 修复」的落点 ——
// 标题一直宣称「把监测原始数据拖到这里」，但此前**没有任何拖拽处理**，
// 拖文件上去走的是浏览器默认行为（某些情况下直接导航打开该文件）。
// 那次修复至今**无任何自动化覆盖**（TODO 里登记的「拖放假成功」观察项），
// 只能靠手跑 UAT。本文件把它变成可回归的判据。
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, cleanup, createEvent, fireEvent, screen, waitFor } from '@testing-library/react'


import {
  DataRow,
  Dropzone,
  EventLog,
  FileRow,
  ProgressPanel,
  ProgressRing,
  ResultSummaryBar,
  Stepper,
  Timeline,
  useSmoothNumber,
} from './blocks'
import { renderWithProviders, rerenderWithProviders, toastTexts } from '../test/helpers'
import type { Dataset } from '../types'

// §228：EventLog 的「打开日志目录」走 `api.openFolder('logs')` ⇒ 只替这一枚方法。
// ⚠ 第一版照 StorageCard.test.tsx 写成整模块工厂（工厂里只给 openFolder）⇒ 本文件 29 条用例**全红**在
//   `api.settings is not a function`：renderWithProviders 里的 ThemeProvider 也要真 api。
//   正解 = importOriginal 展开后只覆盖需要的那一枚，其余方法保持真身（替身不该顺手缩小别人的面）。
vi.mock('../lib/api', async (importOriginal) => {
  const mod = await importOriginal<typeof import('../lib/api')>()
  return { ...mod, api: { ...mod.api, openFolder: vi.fn() } }
})

import { api } from '../lib/api'

const mocked = vi.mocked(api)

afterEach(() => {
  cleanup()
  vi.clearAllMocks()
})

/** jsdom 不实现 DataTransfer：造一个普通对象，组件的写回也能被断言到。 */
function dtWithFiles(files: File[]) {
  return { files, dropEffect: 'none' } as unknown as DataTransfer & { dropEffect: string }
}

const FILE = new File(['x'], '现场数据.xlsx', { type: 'application/vnd.ms-excel' })

describe('Dropzone · 拖放（F5 修复的回归判据）', () => {
  it('dragover：必须 preventDefault，否则浏览器不允许 drop', () => {
    const el = renderWithProviders(<Dropzone onPick={vi.fn()} onFiles={vi.fn()} />).container
      .querySelector('.dropzone') as HTMLElement
    const dt = dtWithFiles([FILE])
    const ev = createEvent.dragOver(el, { dataTransfer: dt })
    el.dispatchEvent(ev)
    expect(ev.defaultPrevented).toBe(true)
    expect(dt.dropEffect).toBe('copy')      // 光标提示「复制」，而不是「禁止」
  })

  it('drop：真的把文件交给 onFiles（不是只改样式假装成功）', () => {
    const onFiles = vi.fn()
    const el = renderWithProviders(<Dropzone onPick={vi.fn()} onFiles={onFiles} />).container
      .querySelector('.dropzone') as HTMLElement
    const dt = dtWithFiles([FILE])
    const ev = createEvent.drop(el, { dataTransfer: dt })
    el.dispatchEvent(ev)
    expect(ev.defaultPrevented).toBe(true)
    expect(onFiles).toHaveBeenCalledTimes(1)
    expect(onFiles.mock.calls[0][0]).toBe(dt.files)
  })

  it('drop 空列表：不触发上传（否则会白跑一次空批次）', () => {
    const onFiles = vi.fn()
    const el = renderWithProviders(<Dropzone onPick={vi.fn()} onFiles={onFiles} />).container
      .querySelector('.dropzone') as HTMLElement
    el.dispatchEvent(createEvent.drop(el, { dataTransfer: dtWithFiles([]) }))
    expect(onFiles).not.toHaveBeenCalled()
  })

  it('未提供 onFiles 时不吞浏览器默认行为（不做半套拖放）', () => {
    const el = renderWithProviders(<Dropzone onPick={vi.fn()} />).container
      .querySelector('.dropzone') as HTMLElement
    const over = createEvent.dragOver(el, { dataTransfer: dtWithFiles([FILE]) })
    el.dispatchEvent(over)
    const drop = createEvent.drop(el, { dataTransfer: dtWithFiles([FILE]) })
    el.dispatchEvent(drop)
    expect(over.defaultPrevented).toBe(false)
    expect(drop.defaultPrevented).toBe(false)
  })
})

describe('Dropzone · 点击与键盘', () => {
  it('鼠标点空白区 → onPick；键盘可达性由内部真实按钮提供', () => {
    const onPick = vi.fn()
    const { container } = renderWithProviders(<Dropzone onPick={onPick} onFiles={vi.fn()} />)
    const el = container.querySelector('.dropzone') as HTMLElement
    fireEvent.click(el)
    expect(onPick).toHaveBeenCalledTimes(1)

    // 【2026-10-17 P1-2】外层不再 role=button（否则 axe 判 nested-interactive：
    // 按钮里套按钮）。键盘用户走内部**真实按钮** —— 这比"整个 div 占一个 Tab 位"更好：
    // 少一次空停靠，且语义准确。此处断言它确实可聚焦、可激活（不是把可达性删掉）。
    const btn = screen.getByRole('button', { name: '选择文件' })
    btn.focus()
    expect(document.activeElement).toBe(btn)
  })

  it('⚠ 点「选择文件」按钮只触发**一次**（stopPropagation 丢了会弹两次文件选择器）', () => {
    const onPick = vi.fn()
    renderWithProviders(<Dropzone onPick={onPick} onFiles={vi.fn()} />)
    fireEvent.click(screen.getByRole('button', { name: '选择文件' }))
    expect(onPick).toHaveBeenCalledTimes(1)
  })
})

describe('FileRow · 下载行', () => {
  it('带 download 属性的链接，文件名与大小照实显示', () => {
    const { container } = renderWithProviders(
      <FileRow name="汇总表.xlsm" sizeMb={1.5} kind="table" href="/api/files/a.xlsm" />,
    )
    const a = container.querySelector('a.file-row') as HTMLAnchorElement
    expect(a.getAttribute('href')).toBe('/api/files/a.xlsm')
    expect(a.hasAttribute('download')).toBe(true)
    expect(screen.getByText('汇总表.xlsm')).toBeTruthy()
    expect(screen.getByText('1.5 MB')).toBeTruthy()
  })
})

describe('ProgressRing · 进度环（W2-1 §4.4）', () => {
  it('25% → 弧长偏移为周长的 75%；环心数字与轮次都来自入参', () => {
    const { container } = renderWithProviders(
      <ProgressRing percent={25} shown="25" label="2 / 8 轮" />,
    )
    const fill = container.querySelector('.progress-ring-fill') as SVGCircleElement
    const circumference = Number(fill.getAttribute('stroke-dasharray'))
    expect(Number(fill.getAttribute('stroke-dashoffset'))).toBeCloseTo(circumference * 0.75, 5)
    expect(screen.getByText('25%')).toBeTruthy()
    expect(screen.getByText('2 / 8 轮')).toBeTruthy()
    expect(screen.getByRole('img').getAttribute('aria-label')).toContain('25%')
  })

  it('⚠ 越界百分比被夹到 0..100（不画反方向或溢出的环）', () => {
    const { container, rerender } = renderWithProviders(<ProgressRing percent={-20} shown="0" />)
    const fill = container.querySelector('.progress-ring-fill') as SVGCircleElement
    const circumference = Number(fill.getAttribute('stroke-dasharray'))
    expect(Number(fill.getAttribute('stroke-dashoffset'))).toBeCloseTo(circumference, 5)

    rerenderWithProviders(rerender, <ProgressRing percent={140} shown="100" />)
    expect(Number(fill.getAttribute('stroke-dashoffset'))).toBeCloseTo(0, 5)
  })
})

describe('ResultSummaryBar · 结果摘要条（W2-1 §4.4）', () => {
  it('事实按 tone 着色；值级回读 / 限差判定作为结论行展示', () => {
    const { container } = renderWithProviders(
      <ResultSummaryBar
        facts={[
          { label: '追加日期', value: '2 期', tone: 'ok' },
          { label: '告警', value: '1 条', tone: 'warn' },
        ]}
        verdicts={[{ label: '值级回读', text: '值级回读（观察期）：3/3 张表可判。' }]}
      />,
    )
    expect(screen.getByText('结果摘要')).toBeTruthy()
    expect(screen.getByText('2 期').className).toContain('text-ok')
    expect(screen.getByText('1 条').className).toContain('text-warn')
    expect(screen.getByText('值级回读')).toBeTruthy()
    expect(container.textContent).toContain('3/3 张表可判')
  })

  it('两类内容都为空 → 什么都不渲染（旧任务不出现空壳条）', () => {
    const { container } = renderWithProviders(<ResultSummaryBar facts={[]} verdicts={[]} />)
    // renderWithProviders 自带全局 toast 容器（role=status），不能拿 firstChild 判空；
    // 以"没有卡片、没有标题"为准 —— 空数组时组件必须返回 null。
    expect(screen.queryByText('结果摘要')).toBeNull()
    expect(container.querySelector('.card-flat')).toBeNull()
  })
})

describe('Stepper · 纯进度指示（不得回退成可点击）', () => {
  it('只有当前步带 aria-current，前面步是 done、后面步不标完成', () => {
    const { container } = renderWithProviders(
      <Stepper steps={['上传', '校验', '生成']} current={1} />,
    )
    const spans = Array.from(container.querySelectorAll('.step'))
    expect(spans).toHaveLength(3)
    expect(spans[1].getAttribute('aria-current')).toBe('step')
    expect(spans[0].className).toContain('step-done')
    expect(spans[2].className).not.toContain('step-done')
  })

  it('⚠ 不可点击：页面内容不随步骤切换，把 step 做成按钮会让前面步骤"假装完成"', () => {
    const { container } = renderWithProviders(
      <Stepper steps={['上传', '校验']} current={0} />,
    )
    expect(container.querySelectorAll('button, [role="button"]')).toHaveLength(0)
  })
})
/* =========================================================================== */
/* §228 · A-22 第二刀的前半：blocks.tsx 里「从没被跑过」的那五处行为面            */
/* =========================================================================== */
/* 缘起（现量，不是猜）：`vitest run --coverage` 的 coverage-final.json 按 fnMap 数 ⇒
/* blocks.tsx 共 23 个函数、**5 个从没被跑过**（copyAll ‖ openLogDir ‖ 两个内联 onClick ‖
/* useSmoothNumber），另有 9 处分支只走了一半。这一批是 **characterization**：钉的是
/* 「今天真的怎么表现」，不是「应该怎样」——第二刀真去拆文件时，这些钉子就是等价尺子。
/* 每个正例都配一条反例（口径同 §224 的 ImportData 十三钉）：否则「失败分支也吐同一句话」
/* 照样绿。                                 */

function ds(over: Record<string, unknown> = {}): Dataset {
  return {
    id: 'd1', name: '现场监测.xlsx', points: 30, sizeMb: 1.5, status: 'validated',
    missingColumns: 2, unmatchedPoints: 3, lastValidatedAt: '2026-11-06T08:31:05',
    ...over,
  } as unknown as Dataset
}

const LOGS = [
  { seq: 1, level: 'error', message: '追加失败', at: '2026-11-06T08:30:12' },
  { seq: 2, message: '完成', at: '2026-11-06T08:31:05' },
]

describe('EventLog · 复制日志（copyAll 第一次被钉住）', () => {
  beforeEach(() => {
    Object.assign(navigator, { clipboard: { writeText: vi.fn().mockResolvedValue(undefined) } })
  })

  it('写进剪贴板的是「时刻 [级别] 消息」逐行文本——不是把 DOM 原文或 JSON 贴进工单', async () => {
    renderWithProviders(<EventLog logs={LOGS} />)
    fireEvent.click(screen.getByRole('button', { name: '复制日志' }))
    await waitFor(() => expect(navigator.clipboard.writeText).toHaveBeenCalledTimes(1))
    expect(navigator.clipboard.writeText).toHaveBeenCalledWith(
      '08:30:12 [error] 追加失败\n08:31:05 [info] 完成',
    )
  })

  it('成功只说成功：报「已复制 2 条日志」，且失败句一个都不出现', async () => {
    renderWithProviders(<EventLog logs={LOGS} />)
    fireEvent.click(screen.getByRole('button', { name: '复制日志' }))
    await waitFor(() => expect(toastTexts().join(' ')).toContain('已复制 2 条日志'))
    expect(toastTexts().join(' ')).not.toContain('复制失败')
    expect(toastTexts().join(' ')).not.toContain('可手动选中复制')
  })

  it('⚠ 剪贴板被拒：说「复制失败：<原因>」并给出「可手动选中复制」的退路，且不许再报成功', async () => {
    ;(navigator.clipboard.writeText as unknown as ReturnType<typeof vi.fn>)
      .mockRejectedValueOnce(new Error('权限被拒'))
    renderWithProviders(<EventLog logs={LOGS} />)
    fireEvent.click(screen.getByRole('button', { name: '复制日志' }))
    await waitFor(() => expect(toastTexts().join(' ')).toContain('复制失败：权限被拒'))
    expect(toastTexts().join(' ')).toContain('可手动选中复制')
    expect(toastTexts().join(' ')).not.toContain('已复制')
  })

  it('级别缺失回落 info、消息缺失留空：不许把 undefined 贴进工单', async () => {
    renderWithProviders(<EventLog logs={[{ seq: 1, at: '2026-11-06T09:00:00' } as never]} />)
    fireEvent.click(screen.getByRole('button', { name: '复制日志' }))
    await waitFor(() => expect(navigator.clipboard.writeText).toHaveBeenCalledWith('09:00:00 [info] '))
  })
})

describe('EventLog · 打开日志目录（openLogDir 第一次被钉住）', () => {
  beforeEach(() => { mocked.openFolder.mockResolvedValue({ opened: 'C:/app/logs' } as never) })

  it('请求的就是 logs 这一语义键，并把**实际打开的路径**回报给用户', async () => {
    renderWithProviders(<EventLog logs={LOGS} />)
    fireEvent.click(screen.getByRole('button', { name: '打开日志目录' }))
    await waitFor(() => expect(mocked.openFolder).toHaveBeenCalledWith('logs'))
    await waitFor(() => expect(toastTexts().join(' ')).toContain('已打开：C:/app/logs'))
    expect(toastTexts().join(' ')).not.toContain('失败')
  })

  it('打开失败：报后端原文（路径不在允许根是真场景），且不许出现「已打开」', async () => {
    mocked.openFolder.mockRejectedValueOnce(new Error('目录不在允许根内'))
    renderWithProviders(<EventLog logs={LOGS} />)
    fireEvent.click(screen.getByRole('button', { name: '打开日志目录' }))
    await waitFor(() => expect(toastTexts().join(' ')).toContain('目录不在允许根内'))
    expect(toastTexts().join(' ')).not.toContain('已打开')
  })
})

describe('useSmoothNumber · rAF 插值（此前整个 hook 零覆盖）', () => {
  let frames: Array<(t: number) => void> = []
  let cancelled = 0

  beforeEach(() => {
    frames = []
    cancelled = 0
    vi.stubGlobal('requestAnimationFrame', (cb: (t: number) => void) => {
      frames.push(cb)
      return frames.length
    })
    vi.stubGlobal('cancelAnimationFrame', () => { cancelled += 1 })
    vi.spyOn(performance, 'now').mockReturnValue(0)
  })
  afterEach(() => { vi.unstubAllGlobals() })

  function Probe({ target }: { target: number }) {
    return <span data-testid="v">{useSmoothNumber(target, 100)}</span>
  }

  it('中间帧不是端点值、末帧恰好落在 target（播报数字不许停在 99.99…）', () => {
    const { getByTestId, rerender } = renderWithProviders(<Probe target={0} />)
    rerenderWithProviders(rerender, <Probe target={100} />)
    const last = () => frames[frames.length - 1]
    act(() => { last()(50) })                          // p = 0.5 ⇒ 1 - (1-0.5)^3 = 0.875
    expect(getByTestId('v').textContent).toBe('87.5')
    act(() => { last()(100) })                         // p = 1 ⇒ 正好等于 target
    expect(getByTestId('v').textContent).toBe('100')
    expect(frames).toHaveLength(3)                     // 1 帧(0→0) + 2 帧 ⇒ p=1 后不再续帧
  })

  it('target 变化与卸载都会取消上一帧（不清理就是卸载后继续 setV）', () => {
    const { rerender, unmount } = renderWithProviders(<Probe target={0} />)
    rerenderWithProviders(rerender, <Probe target={40} />)
    expect(cancelled).toBe(1)                          // 换 target ⇒ 旧帧必须先取消
    unmount()
    expect(cancelled).toBe(2)
  })
})

describe('DataRow · meta 的两个可选片段与「校验于」（分支补齐）', () => {
  it('缺列 / 未登记测点：有值才进 meta，0 不许留下空片段', () => {
    const { container, rerender } = renderWithProviders(
      <DataRow dataset={ds()} projectLabel="现场" action={<span />} />)
    const meta = () => (container.querySelector('.row-meta') as HTMLElement).textContent
    expect(meta()).toContain('2 列缺失映射')
    expect(meta()).toContain('3 个未登记测点')
    rerenderWithProviders(rerender, <DataRow dataset={ds({ missingColumns: 0, unmatchedPoints: 0 })} projectLabel="现场" action={<span />} />)
    expect(meta()).not.toContain('列缺失映射')
    expect(meta()).not.toContain('未登记测点')
    expect(meta()).not.toContain('· ·')                // filter(Boolean) 失效就会留下双分隔符
  })

  it('「校验于 HH:MM」只在 showValidated 且有校验时刻时出现（读的是时刻部分，不是整串 ISO）', () => {
    const { container, rerender } = renderWithProviders(
      <DataRow dataset={ds()} projectLabel="现场" action={<span />} showValidated />)
    expect(container.textContent).toContain('校验于 08:31')
    rerenderWithProviders(rerender, <DataRow dataset={ds()} projectLabel="现场" action={<span />} />)
    expect(container.textContent).not.toContain('校验于')
    rerenderWithProviders(rerender, <DataRow dataset={ds({ lastValidatedAt: '' })} projectLabel="现场" action={<span />} showValidated />)
    expect(container.textContent).not.toContain('校验于')
  })
})

describe('ResultSummaryBar · toneCls 的 bad 与缺省（此前只走过 ok/warn）', () => {
  it('bad 用 text-danger，没标 tone 的落回 text-ink（不许悄悄借上一个颜色）', () => {
    const { container } = renderWithProviders(<ResultSummaryBar
      facts={[{ label: '超限条数', value: '3', tone: 'bad' }, { label: '追加记录', value: '12' }]}
      verdicts={[]} />)
    const bolds = Array.from(container.querySelectorAll('b'))
    expect(bolds.some((b) => b.className.includes('text-danger'))).toBe(true)
    expect(bolds.some((b) => b.className.includes('text-ink'))).toBe(true)
  })
})

describe('ProgressPanel · simulated / action / rounds / eta 四处分支', () => {
  it('沙箱模拟标记只在 simulated 时出现；action 存在才有 .ml-auto 容器', () => {
    const { container, rerender } = renderWithProviders(<ProgressPanel
      title="生成日报" percent={40} stepText="追加中" running simulated footer={<span>页脚</span>} />)
    expect(screen.getByText('沙箱模拟')).toBeTruthy()  // 播报区与 toast 区同为 role=status ⇒ 只能按 class 分
    expect(container.querySelector('.ml-auto')).toBeNull()      // 没传 action ⇒ 不渲染空壳
    rerenderWithProviders(rerender, <ProgressPanel title="生成日报" percent={40} stepText="追加中" running
      simulated={false} footer={<span>页脚</span>} action={<button type="button">停止</button>} />)
    expect(screen.queryByText('沙箱模拟')).toBeNull()
    expect(container.querySelector('.ml-auto')).toBeTruthy()
  })

  it('播报串里的轮次与环心轮次**同源**；eta 只在 running 且有估时时出现', () => {
    const { container, rerender } = renderWithProviders(<ProgressPanel
      title="生成日报" percent={40} stepText="追加中" running footer={<span />}
      rounds={{ done: 1, total: 2 }} eta="约 20 秒" />)
    expect(container.querySelector('span.sr-only[role="status"]')?.textContent).toContain('已跑 1 / 2 轮')
    expect(container.querySelector('[data-testid="progress-eta"]')?.textContent).toBe('约 20 秒')
    rerenderWithProviders(rerender, <ProgressPanel title="生成日报" percent={40} stepText="追加中" running={false}
      footer={<span />} />)
    expect(container.querySelector('span.sr-only[role="status"]')).toBeNull()             // 结束态不再播报进度
    expect(container.querySelector('[data-testid="progress-eta"]')).toBeNull()
  })
})

describe('Timeline · 步骤时刻的四种组合（行 396 那条嵌套三元）', () => {
  const stages = [{ key: 'a', name: '读取模板' }, { key: 'b', name: '追加数据' }, { key: 'c', name: '联动日报表' }]

  function timesOf(row: number) {
    return (document.querySelectorAll('.tl-time')[row] as HTMLElement).textContent
  }

  // 【§336d · C】右栏不再复述「已完成」：左侧绿勾 + 卡片头「已完成 N 个」已表达完成，
  // 原来 5 行右侧挂 5 个「已完成」纯占位（实测基线可数）。断言随语义更新：
  //   · 有时刻 ⇒ **只**剩时刻（不是「<时刻> · 已完成」）
  //   · 无时刻的已完成 ⇒ 空串（不是「已完成」）
  //   · 进行中 / 等待中 ⇒ 文字照旧（这两类没有图标语义，删了就真丢信息）
  // 另补一条反例锚点：右栏**任何**已完成的格子里都不许再出现「已完成」字样。
  it('已完成带时刻 ⇒ 只显示时刻；进行中无时刻 ⇒ 只有「进行中」', () => {
    renderWithProviders(<Timeline stages={stages} stageIndex={1} status="running" times={{ 0: '08:30:12' }} />)
    expect(timesOf(0)).toBe('08:30:12')
    expect(timesOf(1)).toBe('进行中')
    expect(timesOf(2)).toBe('等待中')
  })

  it('已交付且时刻表为空 ⇒ 留空，不写出「undefined · 已完成」也不写出「已完成」', () => {
    renderWithProviders(<Timeline stages={stages} stageIndex={3} status="succeeded" times={{}} />)
    expect(timesOf(0)).toBe('')
    expect(timesOf(2)).toBe('')
    expect(document.querySelector('.tl-time')?.textContent).not.toContain('已完成')
  })

  it('⚠ 钉住今天的真实行为：status 已 succeeded 但 stageIndex 未走完 ⇒ 末步仍写「等待中」', () => {
    renderWithProviders(<Timeline stages={stages} stageIndex={2} status="succeeded" times={{ 1: '08:32:00' }} />)
    expect(timesOf(1)).toBe('08:32:00')
    expect(timesOf(2)).toBe('等待中')
  })

  it('⚠ 反例锚点：右栏不许复述「已完成」（卡片头已经写了「已完成 N 个」）', () => {
    renderWithProviders(<Timeline stages={stages} stageIndex={3} status="succeeded"
      times={{ 0: '08:30:12', 1: '08:31:00', 2: '08:32:00' }} />)
    const texts = Array.from(document.querySelectorAll('.tl-time')).map((n) => n.textContent)
    expect(texts.filter((t) => t && t.includes('已完成'))).toEqual([])
    // 正例：时刻本身还在（删的是冗余词，不是信息）
    expect(texts[0]).toBe('08:30:12')
  })
})
