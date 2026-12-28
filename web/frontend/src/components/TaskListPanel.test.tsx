// TaskListPanel · 清空全部记录（破坏性操作的确认流程）（2026-10-17 P1 补测）。
//
// 覆盖率扫描：`runPurge` 与确认框的 onCancel/onConfirm **从未被触发**（funcs 50%）。
// 这条链路值得单独测，因为它同时踩了三个项目原则：
//   ① 破坏性操作必须**事前**让人看清影响面（框里列确切条数与"不会删什么"）；
//   ② **无依据不做破坏** —— 盘点拿不到时按钮置灰，而不是让人按了再说；
//   ③ 失败**不静默** —— 报错后框保持打开（可重试），不是关掉让人以为成功了。
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, cleanup, fireEvent, screen, waitFor, within } from '@testing-library/react'

import { TaskListPanel } from './TaskListPanel'
import { renderWithProviders, toastTexts } from '../test/helpers'
import type { PurgeInventory, Task } from '../types'

vi.mock('../lib/api', () => ({
  api: {
    maintenanceRecords: vi.fn(),
    tasks: vi.fn(),
    purgeRecords: vi.fn(),
    settings: vi.fn().mockResolvedValue({ theme: 'light' }),
    patchSettings: vi.fn().mockResolvedValue({}),
  },
}))

import { api } from '../lib/api'

const mocked = vi.mocked(api)

function inv(over: Partial<PurgeInventory> = {}): PurgeInventory {
  return {
    records: { tasks: 3, datasets: 2, reports: 1, projects: 1, events: 0 },
    files: { uploads: 4, uploadMb: 1.25, artifacts: 2, artifactMb: 0.5 },
    recordsTotal: 6,
    empty: false,
    ...over,
  }
}

const TASK: Task = {
  id: 't1', title: '汇总表 10 月', projectId: 'p1', createdAt: '2026-10-01T08:00:00Z',
  status: 'succeeded', progress: 100, simulated: false,
} as Task

const RUNNING: Task = { ...TASK, id: 't2', status: 'running', progress: 40 } as Task

function render(over: Partial<Parameters<typeof TaskListPanel>[0]> = {}) {
  const onReload = vi.fn()
  const onChanged = vi.fn()
  const r = renderWithProviders(
    <TaskListPanel
      items={[TASK]}
      loading={false}
      projects={[{ id: 'p1', name: '示例工程' }] as never}
      onNavigate={vi.fn()}
      onChanged={onChanged}
      onReload={onReload}
      {...over}
    />,
  )
  return { ...r, onReload, onChanged }
}

// 触发按钮与确认框里的确认按钮**同名**，故用 within(dialog) 区分：
// 触发按钮只在框未打开时唯一；框内取确认键一律走 dialog()。
const purgeBtn = () => screen.getAllByRole('button', { name: '清空全部记录' })[0] as HTMLButtonElement
const dialog = () => within(screen.getByRole('dialog'))

beforeEach(() => {
  vi.clearAllMocks()
  mocked.maintenanceRecords.mockResolvedValue(inv())
  mocked.tasks.mockResolvedValue({ items: [TASK] } as never)
  mocked.purgeRecords.mockResolvedValue({
    purged: {}, filesRemoved: { uploads: 0, artifacts: 0 }, message: '已清空 6 条记录、6 个文件',
  } as never)
})

afterEach(() => {
  cleanup()
})

describe('TaskListPanel · 无事可清时按钮必须置灰', () => {
  it('盘点为空 → disabled 且说明原因', async () => {
    mocked.maintenanceRecords.mockResolvedValue(inv({ empty: true }))
    render()
    await waitFor(() => expect(purgeBtn().disabled).toBe(true))
    expect(purgeBtn().getAttribute('title')).toBe('当前没有可清空的记录')
  })

  it('⚠ 盘点拿不到 → 不做破坏，但按钮可点重试并出声（不能永久置灰装作还在加载）', async () => {
    // 2026-12-07 行为变更（UI 审查）：原先失败也置 null ⇒ 按钮永久置灰且提示
    // 「正在读取可清空内容…」，用户以为还在加载、再也点不动。现在区分「读取失败」：
    // 按钮放开、title 说明失败、点击重新盘点；仍然**不做破坏**（不弹框、不调 purge）。
    mocked.maintenanceRecords.mockRejectedValue(new Error('后端 500'))
    render()
    await waitFor(() => expect(purgeBtn().disabled).toBe(false))
    expect(purgeBtn().getAttribute('title')).toBe('读取盘点失败，点此重试')
    fireEvent.click(purgeBtn())
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(mocked.purgeRecords).not.toHaveBeenCalled()
    // 失败必须出声：点了「重试」毫无反应会让人以为界面卡死
    await waitFor(() => expect(toastTexts().some((t) => t.includes('读取盘点失败'))).toBe(true))
  })

  it('⚠ 打开时二次盘点失败 → 不弹框（不能拿旧数字当依据去做破坏）', async () => {
    // 这一条才真正覆盖 openPurge 里的 `if (inventory === null) return`：
    // 上一条的「点不动」是因为按钮 disabled、点击压根不触发 handler —— 断言"不弹框"
    // 在那个场景下**恒真**（判别力自检就是靠这条发现它的：把守卫改成 if(false) 仍然全绿）。
    // 这里让挂载时取盘点成功（按钮可点），而打开时再取失败 ⇒ 走的是真守卫。
    mocked.maintenanceRecords
      .mockResolvedValueOnce(inv())
      .mockRejectedValueOnce(new Error('后端 500'))
    render()
    await waitFor(() => expect(purgeBtn().disabled).toBe(false))
    fireEvent.click(purgeBtn())
    await waitFor(() => expect(mocked.maintenanceRecords).toHaveBeenCalledTimes(2))
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(mocked.purgeRecords).not.toHaveBeenCalled()
  })
})

describe('TaskListPanel · 确认框要说清影响面', () => {
  it('点开后刷新盘点（数字必须是当下的），并逐条列出条数', async () => {
    render()
    await waitFor(() => expect(purgeBtn().disabled).toBe(false))
    fireEvent.click(purgeBtn())
    await waitFor(() => expect(screen.getByRole('dialog')).toBeTruthy())
    // 打开时会**再取一次**盘点，避免拿开场时的旧数字去吓人或轻描淡写
    expect(mocked.maintenanceRecords).toHaveBeenCalledTimes(2)
    // 「报表任务」在页面标题里也有，故限定在对话框内取
    expect(dialog().getByText(/报表任务/)).toBeTruthy()
    expect(dialog().getByText(/数据批次/)).toBeTruthy()
    expect(dialog().getByText(/交付记录/)).toBeTruthy()
    expect(dialog().getByText(/在监项目/)).toBeTruthy()
    expect(dialog().getByText(/上传件/)).toBeTruthy()
    expect(dialog().getByText(/报表产物/)).toBeTruthy()
    // 「不会删什么」也要写明，否则用户不敢点。
    // ⚠ 不能匹配整句：「不会」外面套了 <b>，会把文本节点切断，按整句匹配必然失败。
    expect(dialog().getByText(/外观与校验规则等设置/)).toBeTruthy()
  })

  it('有任务在跑 → 明确警告「不会停止正在进行的 WPS 操作」', async () => {
    mocked.tasks.mockResolvedValue({ items: [RUNNING] } as never)
    render()
    await waitFor(() => expect(purgeBtn().disabled).toBe(false))
    fireEvent.click(purgeBtn())
    await waitFor(() => expect(screen.getByRole('dialog')).toBeTruthy())
    expect(screen.getByText(/不会停止/)).toBeTruthy()
  })
})

describe('TaskListPanel · 执行与失败', () => {
  it('确认 → 调 purgeRecords → toast 报实际删除量 → 刷新列表与共享数据', async () => {
    const { onReload, onChanged } = render()
    await waitFor(() => expect(purgeBtn().disabled).toBe(false))
    fireEvent.click(purgeBtn())
    await waitFor(() => expect(screen.getByRole('dialog')).toBeTruthy())

    fireEvent.click(dialog().getByRole('button', { name: '清空全部记录' }))
    await waitFor(() => expect(mocked.purgeRecords).toHaveBeenCalledTimes(1))
    await waitFor(() => expect(toastTexts().join(' ')).toContain('已清空 6 条记录、6 个文件'))
    expect(onReload).toHaveBeenCalledTimes(1)
    expect(onChanged).toHaveBeenCalledTimes(1)
    // 成功后确认框关闭
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  })

  it('⚠ 失败 → 报错且**框保持打开**（可重试，不是关掉让人以为成功了）', async () => {
    mocked.purgeRecords.mockRejectedValue(new Error('权限不足'))
    render()
    await waitFor(() => expect(purgeBtn().disabled).toBe(false))
    fireEvent.click(purgeBtn())
    await waitFor(() => expect(screen.getByRole('dialog')).toBeTruthy())

    fireEvent.click(dialog().getByRole('button', { name: '清空全部记录' }))
    await waitFor(() => expect(toastTexts().join(' ')).toContain('清空失败：权限不足'))
    expect(screen.getByRole('dialog')).toBeTruthy()
  })

  it('取消 → 不执行清空', async () => {
    render()
    await waitFor(() => expect(purgeBtn().disabled).toBe(false))
    fireEvent.click(purgeBtn())
    await waitFor(() => expect(screen.getByRole('dialog')).toBeTruthy())

    fireEvent.click(dialog().getByRole('button', { name: '取消' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(mocked.purgeRecords).not.toHaveBeenCalled()
  })
})

// --------------------------------------------------------------------------- //
// §336d · A · 破坏性操作的视觉分级 + 终态不再复述百分比
// --------------------------------------------------------------------------- //
describe('TaskListPanel · 清空按钮的视觉分级（§336d · A）', () => {
  // 判据为什么落在**类名与图标**上、而不是「看起来更红」：
  // 这是本仓唯一定量得出来的东西（CSS 变量在测试环境里不解析成 RGB）。
  // 两条断言各自对应一个真实失败模式：
  //   ① 退回 `variant="quiet"` ⇒ 与「去创建任务」完全同款（实测基线就是这样）；
  //   ② 删掉分隔线 ⇒ 两个按钮又并成一个视觉组，看不出「前面是导航、后面是破坏」。
  it('破坏性按钮走 danger 变体且带垃圾桶图标（与「去创建任务」不同款）', async () => {
    render()
    await waitFor(() => expect(purgeBtn().disabled).toBe(false))
    expect(purgeBtn().className).toContain('btn-danger')
    // 图标是 aria-hidden 的：可访问名仍是纯文案（不念成「垃圾桶 清空全部记录」）
    expect(purgeBtn().querySelector('svg[aria-hidden="true"]')).toBeTruthy()
    expect(purgeBtn().getAttribute('aria-label')).toBeNull()
    const create = screen.getByRole('button', { name: '去创建任务' })
    expect(create.className).not.toContain('btn-danger')
  })

  it('两个动作之间有分隔线（aria-hidden，不参与可访问名）', async () => {
    render()
    await waitFor(() => expect(purgeBtn().disabled).toBe(false))
    const sep = purgeBtn().parentElement?.querySelector('span[aria-hidden="true"].h-5')
    expect(sep).toBeTruthy()
    // 分隔线必须在清空键**之前**，否则分组的语义反了
    const kids = Array.from(purgeBtn().parentElement?.children ?? [])
    expect(kids.indexOf(sep as Element)).toBeLessThan(kids.indexOf(purgeBtn()))
  })
})

describe('TaskListPanel · 已交付不再复述百分比（§336d · A）', () => {
  it('已交付 ⇒ 只显示 chip，不显示 100%（两个词说的是同一件事）', async () => {
    render({ items: [TASK] })
    await waitFor(() => expect(screen.getByText('已交付')).toBeTruthy())
    expect(screen.queryByText('100%')).toBeNull()
  })

  it('⚠ 反例锚点：运行中 / 失败 / 已停止 ⇒ 百分比必须还在（那是真实信息）', async () => {
    render({ items: [RUNNING, { ...TASK, id: 't3', status: 'failed', progress: 35 } as Task,
      { ...TASK, id: 't4', status: 'cancelled', progress: 60 } as Task] })
    await waitFor(() => expect(screen.getByText('40%')).toBeTruthy())
    expect(screen.getByText('35%')).toBeTruthy()
    expect(screen.getByText('60%')).toBeTruthy()
  })
})

// --------------------------------------------------------------------------- //
// W2-1 §4.3 · 空态直达「仅模板运行」
// --------------------------------------------------------------------------- //
const TPL_A = {
  id: 'tpl-a', name: '汇总表 A.xlsm', file: '汇总表 A.xlsm', path: 'C:/tpl/a.xlsm',
  size: 1024, updatedAt: '2026-10-01T09:00:00', exists: true,
}
const TPL_B = { ...TPL_A, id: 'tpl-b', name: '汇总表 B.xlsm', file: '汇总表 B.xlsm', path: 'C:/tpl/b.xlsm' }

describe('TaskListPanel · 空态直达「仅模板运行」', () => {
  it('未提供回调 → 不渲染半套操作（只有「去导入数据」）', () => {
    render({ items: [] })
    expect(screen.getByText('还没有任务')).toBeTruthy()
    expect(screen.queryByRole('button', { name: '直接用汇总表生成' })).toBeNull()
  })

  it('提供回调 → 默认选第一份可用模板，点击交给调用方', () => {
    const onGenerateFromTemplate = vi.fn()
    render({ items: [], templates: [TPL_A], onGenerateFromTemplate })
    fireEvent.click(screen.getByRole('button', { name: '直接用汇总表生成' }))
    expect(onGenerateFromTemplate).toHaveBeenCalledWith(TPL_A.id)
  })

  it('多份模板 → 出现下拉，选哪份就生成哪份（不替用户做选择）', () => {
    const onGenerateFromTemplate = vi.fn()
    render({ items: [], templates: [TPL_A, TPL_B], onGenerateFromTemplate })
    fireEvent.change(screen.getByLabelText('选择汇总表（直接用汇总表生成）'), {
      target: { value: TPL_B.id },
    })
    fireEvent.click(screen.getByRole('button', { name: '直接用汇总表生成' }))
    expect(onGenerateFromTemplate).toHaveBeenCalledWith(TPL_B.id)
  })

  it('⚠ 没有可用模板 → 按钮置灰并写明原因（不是点了才报错）', () => {
    const onGenerateFromTemplate = vi.fn()
    render({ items: [], templates: [{ ...TPL_A, exists: false }], onGenerateFromTemplate })
    const btn = screen.getByRole('button', { name: '直接用汇总表生成' }) as HTMLButtonElement
    expect(btn.disabled).toBe(true)
    expect(btn.getAttribute('title')).toContain('没有可用汇总表')
    fireEvent.click(btn)
    expect(onGenerateFromTemplate).not.toHaveBeenCalled()
  })
})


describe('TaskListPanel · C-6 批量重跑', () => {
  it('未选禁用；选择后可批量重跑并清空选择；提交中防重', async () => {
    let resolve!: () => void
    const onBatchRerun = vi.fn(() => new Promise<void>((r) => { resolve = r }))
    render({ items: [TASK, RUNNING], onBatchRerun })
    const btn = screen.getByRole('button', { name: /批量重跑/ }) as HTMLButtonElement
    expect(btn.disabled).toBe(true)
    fireEvent.click(screen.getAllByLabelText('选择任务：汇总表 10 月')[0])
    expect(btn.disabled).toBe(false)
    expect(btn.textContent).toContain('（1）')
    fireEvent.click(btn)
    expect(onBatchRerun).toHaveBeenCalledWith([TASK])
    await waitFor(() => expect(btn.textContent).toContain('正在提交'))
    expect(btn.disabled).toBe(true)
    await act(async () => { resolve() })
    await waitFor(() => expect(btn.textContent).toContain('批量重跑'))
    expect(btn.disabled).toBe(true)
  })

  it('不传 onBatchRerun 时不渲染选择框/批量按钮（独立使用无侵入）', () => {
    render()
    expect(screen.queryByRole('button', { name: /批量重跑/ })).toBeNull()
    expect(screen.queryByLabelText('选择任务：汇总表 10 月')).toBeNull()
  })
})
