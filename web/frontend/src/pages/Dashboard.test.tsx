// Dashboard 组件行为测试（2026-10-16 补零覆盖 · 240 行语句 0%）
//
// 为什么先补这个文件：Dashboard 是 App 的首屏总览，240 行却没有任何自动化。
// 它恰好是用户**第一眼**看到的东西，而它的三条主分支（数据到位 / 空态 /
// 后端不可用）与那条「真导出」链路都是**失败即静默**的地方：
//   · 数字错位（概况行说 21 批、脚注说 0 批）没人会发现；
//   · 加载中闪一句「暂无数据批次」，用户以为真没数据；
//   · 导出假成功（本项目 K8 红线）——界面庆祝，文件不存在。
//
// 断言策略（同 Settings / ImportData）：
//   · 只断言**用户可见后果**：概况行/脚注原文、空态与错误态文案、按钮可用性、
//     toast 文案、文件是否真的交给浏览器落盘。不断言内部 state、不做 DOM 快照。
//   · 每条用例都过 mock 的 api 边界：Dashboard 单独 import 的 exportDashboard
//     （它唯一的数据出口）+ ThemeProvider 挂载即调的 api.settings。
//   · 正反成对：空态 vs 加载态、已交付 vs 已停止、成功导出 vs 零条目 vs 失败、
//     有今日到期批次 vs 无。只会测 happy path 的套件，改坏时常常还是绿的。
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import type { Mock } from 'vitest'
import { act, cleanup, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import { Dashboard } from './Dashboard'
import { renderWithProviders, expectToast, expectNoToast } from '../test/helpers'
import type { ActionBarConfig } from '../components/Shell'
import type { AppData, Dataset, ExportResult, Project, Report, Stats } from '../types'

// --------------------------------------------------------------------------- //
// api mock
//
// Dashboard 从 '../lib/api' **单独** import 了 exportDashboard（不经过 api 对象），
// 故除了 api 之外还要给出这个具名导出 —— 少一个就是整页 import 失败。
// ThemeProvider 挂载即调 api.settings()，同样要 mock。
// --------------------------------------------------------------------------- //
vi.mock('../lib/api', () => ({
  api: {
    settings: vi.fn(),
    patchSettings: vi.fn(),
    // 「重跑某一期」对话框打开即调（W1-6 的 intent 用例会打开它）
    rerunOptions: vi.fn(),
  },
  // Dashboard 本体唯一的网络出口
  exportDashboard: vi.fn(),
}))

import { api, exportDashboard } from '../lib/api'
const mockedApi = vi.mocked(api)
const mockedExport = vi.mocked(exportDashboard)

// --------------------------------------------------------------------------- //
// theme mock（R6 根治 · 2026-10-25）
//
// 为什么必须**模块级**覆盖 `useReducedMotion`：
//   `api.settings` 是**异步**的 ⇒ 即便 mock 成 `{ lowMotion: true }`，**首帧**仍然
//   拿到 lowMotion=false ⇒ `useCountUp` 的 900ms 真实时钟动画**已经启动** ⇒
//   用例仍要等动画 ⇒ 依赖机器负载 ⇒ flaky。
//   —— 这正是本条用例在 CI 上撞出「本周已交付 **-1859** 份」的机制：
//   实测（插桩）**jsdom + 覆盖率**下 rAF 给的时间戳（683ms）与
//   `performance.now()`（2138ms）**不在同一个时钟** ⇒ 动画进度算成负数。
//   ⇒ 真实浏览器里两者同源（只闪一帧负值，已由 `useCountUp` 的夹逼兜住），
//   但**测试环境**里会让动画要么越界、要么卡在 0。
//
// 覆盖后：`useReducedMotion()` 恒为 true ⇒ `useCountUp` 直接给**终值**
// ⇒ 用例**确定性**、不依赖任何时钟 ⇒ CI 不再抖。
// ⚠ 动画分支的覆盖率由 `src/hooks.test.tsx` 的 useCountUp 用例保住
//   （含「rAF 时间戳早于起点 ⇒ 不得越界」这条判别力用例）。
vi.mock('../theme', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../theme')>()
  return { ...actual, useReducedMotion: () => true }
})

// --------------------------------------------------------------------------- //
// 夹具：每个类型的必填字段一律补齐（`as X` 强转会触发 TS2352）
// --------------------------------------------------------------------------- //
const STATS: Stats = {
  pendingDatasets: 7,
  pendingToday: 2,
  runningTasks: 1,
  deliveredThisWeek: 12,
  overLimit: 3,
  monitoredProjects: 4,
  totalDatasets: 21,
  validatedRatio: 87.46,
}

/** 一切为零的对照夹具：用来钉住"没有"时的措辞（脚注不许复述数字）。 */
const ZERO_STATS: Stats = {
  pendingDatasets: 0,
  pendingToday: 0,
  runningTasks: 0,
  deliveredThisWeek: 0,
  overLimit: 0,
  monitoredProjects: 0,
  totalDatasets: 0,
  validatedRatio: 0,
}

/** 让相对时间可预期：基准是"现在"，断言时不会因跨天而漂。 */
function agoMinutes(min: number): string {
  return new Date(Date.now() - min * 60_000).toISOString()
}

function makeProject(over: Partial<Project> = {}): Project {
  return {
    id: 'p1',
    name: '一号基坑',
    kind: '基坑',
    points: 128,
    status: 'monitoring',
    updatedAt: '2026-10-10T08:00:00Z',
    ...over,
  }
}

function makeDataset(over: Partial<Dataset> = {}): Dataset {
  return {
    id: 'd1',
    projectId: 'p1',
    name: '现场数据.xlsx',
    sizeMb: 2.4,
    points: 128,
    period: '2026-10',
    missingColumns: 0,
    unmatchedPoints: 0,
    overLimit: 0,
    status: 'pending',
    createdAt: '2026-10-10T00:00:00Z',
    ...over,
  }
}

function makeReport(over: Partial<Report> = {}): Report {
  return {
    id: 'r1',
    projectId: 'p1',
    title: '日报表 · K=3',
    deliveredAt: agoMinutes(2),
    status: 'delivered',
    taskId: 'k1',
    ...over,
  }
}

function makeData(over: Partial<AppData> = {}): AppData {
  return {
    systemInfo: null,
    engine: null,
    stats: STATS,
    projects: [makeProject()],
    datasets: [],
    reports: [],
    templates: [],
    loading: false,
    error: null,
    settings: null,
    ...over,
  }
}

interface Handlers {
  onGenerate: Mock<(dataset: Dataset) => Promise<void>>
  /** 【U3】「仅模板」运行（不导入现场数据） */
  onGenerateFromTemplate: Mock<(templateId: string) => void>
  /** 【2026-10-24 · §96】「重跑某一期」 */
  onRerunPeriod: Mock<(templateId: string, round: number) => void>
  onNavigate: Mock<(route: string) => void>
  setActionBar: Mock<(cfg: ActionBarConfig | null) => void>
}

/** 渲染并把三个上层回调交回给用例断言（它们就是与 App 的接缝）。 */
function renderDash(
  data: AppData,
  over: Partial<Handlers> = {},
  intentOpts: { intent?: 'template' | 'rerun' | null; onIntentHandled?: () => void } = {},
): Handlers {
  const handlers: Handlers = {
    onGenerate: vi.fn<(dataset: Dataset) => Promise<void>>().mockResolvedValue(undefined),
    onGenerateFromTemplate: vi.fn<(templateId: string) => void>(),
    onRerunPeriod: vi.fn<(templateId: string, round: number) => void>(),
    onNavigate: vi.fn<(route: string) => void>(),
    setActionBar: vi.fn<(cfg: ActionBarConfig | null) => void>(),
    ...over,
  }
  renderWithProviders(
    <Dashboard
      data={data}
      {...handlers}
      intent={intentOpts.intent ?? null}
      onIntentHandled={intentOpts.onIntentHandled}
    />,
  )
  return handlers
}

/** 一份「存在」的汇总表（U3 / 重跑入口可用性的前提）。 */
const TPL = {
  id: 'tpl-1', name: '汇总表.xlsm', file: '汇总表.xlsm',
  path: 'C:/t/汇总表.xlsm', size: 1024, updatedAt: '2026-10-23T00:00:00Z',
  exists: true,
}

/**
 * 某张 KPI 卡里用户读到的整段文字（标签 / 数值 / 单位 / 脚注）。
 *
 * 两个坑，都在这一个函数里处理掉：
 *   · 「待处理数据」既是 KPI 卡标签、又是下方区块标题 —— 用 tagName 区分
 *     （KPI 标签是 span，区块标题是 h2），不去碰 CSS 类名（那是样式实现）。
 *   · 不用 CSS 类名定位卡：类名改一次样式就误伤测试。KpiCard 的结构是
 *     「标签 span 的父元素 = 整张卡」，按文本向上取父级即可。
 */
function kpiCardText(label: string): string {
  const node = screen.getAllByText(label).find((el) => el.tagName === 'SPAN')
  if (!node) throw new Error(`页面上找不到 KPI 卡标签「${label}」`)
  return node.parentElement?.textContent ?? ''
}

beforeEach(() => {
  mockedApi.settings.mockResolvedValue({ theme: 'light', lowMotion: false })
  mockedApi.patchSettings.mockResolvedValue({ theme: 'light', lowMotion: false })
  mockedApi.rerunOptions.mockResolvedValue({
    available: false, reason: '还没有可重跑的期次', items: [], sourceName: '',
  })
})

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

// --------------------------------------------------------------------------- //
// 1. 数据到位：用户读到的数字与措辞
// --------------------------------------------------------------------------- //
describe('Dashboard · 数据到位', () => {
  it('概况行如实串出在监项目数、批次总数与校验通过率', () => {
    renderDash(makeData())

    expect(screen.getByRole('heading', { name: /今日概览/ })).toBeTruthy()
    expect(screen.getByText('4 个在监项目 · 21 个数据批次 · 校验通过率 87.46%')).toBeTruthy()
  })

  it('没有在监项目时不硬凑出「N 个在监项目」这一段', () => {
    renderDash(makeData({ stats: { ...STATS, monitoredProjects: 0 } }))

    expect(screen.getByText('21 个数据批次 · 校验通过率 87.46%')).toBeTruthy()
    expect(screen.queryByText(/个在监项目/)).toBeNull()
  })

  it('四张 KPI 卡各自给出该读的数字与脚注', async () => {
    // 【2026-10-17 定位到一个追了两轮的 flaky】这条用例依赖 `useCountUp` 的 **900ms 真实
    // 时钟动画**；`dev.py guards` 连跑 24 个守卫时动画被负载拉长，`waitFor` 超时偶发失败
    // （实测约 20%）—— 那就是 `coverage_ratchet` 反复报"基线未通过"的根因。
    //
    // 已做的缓解：让 reduced-motion 生效（`useCountUp` 在 reduced 时直接给终值）。
    // **但这只是缓解、不是根治**：settings 是异步加载的，首帧仍是 `lowMotion=false`，
    // 动画已经启动；实测该用例仍耗 ~2.7s（贴近 3s 上限）。彻底修法需要模块级
    // `vi.mock('../theme', ...)` 覆盖 `useReducedMotion`，并给 `useCountUp` 补测试
    // 保住动画分支的覆盖率 —— 已登记 TODO（R6），不在本轮做。
    // 故此处把超时放宽到 6s：**在已知根因、已记录彻底方案的前提下**留足负载余量，
    // 而不是用超时掩盖一个未知问题。
    mockedApi.settings.mockResolvedValue({ theme: 'light', lowMotion: true })
    renderDash(makeData())

    await waitFor(() => expect(kpiCardText('待处理数据')).toMatch(/7\s*批/), { timeout: 6000 })
    await waitFor(() => expect(kpiCardText('生成中报表')).toMatch(/1\s*份/), { timeout: 6000 })
    await waitFor(() => expect(kpiCardText('累计已交付')).toMatch(/12\s*份/), { timeout: 6000 })
    await waitFor(() => expect(kpiCardText('超限预警')).toMatch(/3\s*处/), { timeout: 6000 })
    expect(kpiCardText('待处理数据')).toContain('其中 2 批今日新增')
    expect(kpiCardText('生成中报表')).toContain('任务队列执行中')
    expect(kpiCardText('超限预警')).toContain('需现场复核确认')
  })

  it('全为零时脚注改口说"没有"，而不是照抄一个 0', async () => {
    renderDash(makeData({ stats: ZERO_STATS }))

    await waitFor(() => expect(kpiCardText('待处理数据')).toMatch(/0\s*批/), { timeout: 6000 })
    expect(kpiCardText('待处理数据')).toContain('暂无今日新增批次')
    expect(kpiCardText('生成中报表')).toContain('当前无排队任务')
    expect(kpiCardText('超限预警')).toContain('全部测点在阈值内')
    // 反例的另一半：把"确实没有"说成"有"，同样是不可接受的谎报
    expect(screen.queryByText('需现场复核确认')).toBeNull()
  })

  it('数据质量卡按一位小数展示通过率，并逐条列出四项计数', () => {
    renderDash(makeData())

    expect(screen.getByText('87.5%')).toBeTruthy()
    expect(screen.getByText('21 批')).toBeTruthy()
    expect(screen.getByText('7 批')).toBeTruthy()
    expect(screen.getByText('1 个')).toBeTruthy()
    expect(screen.getByText('3 处')).toBeTruthy()
  })

  it('仪表盘不挂底部吸附栏（没有唯一的"下一步"）', () => {
    const h = renderDash(makeData())
    expect(h.setActionBar).toHaveBeenCalledWith(null)
  })
})

// --------------------------------------------------------------------------- //
// 2. 待处理数据列表：排谁、列几条、每行给什么动作
// --------------------------------------------------------------------------- //
describe('Dashboard · 待处理数据', () => {
  it('未校验的排在前面、已校验的沉底，且最多只列 4 批', () => {
    renderDash(makeData({
      datasets: [
        makeDataset({ id: 'd-ok1', name: '已校验甲.xlsx', status: 'validated' }),
        makeDataset({ id: 'd-p1', name: '待校验乙.xlsx', status: 'pending' }),
        makeDataset({ id: 'd-f1', name: '校验失败丙.xlsx', status: 'failed' }),
        // 2026-10-17：原夹具用 status:'warning' —— 数据集状态没有这一档
        // （warning 属 projects），守的是死分支；改为真实存在的 pending。
        makeDataset({ id: 'd-w1', name: '待校验丁.xlsx', status: 'pending' }),
        makeDataset({ id: 'd-p2', name: '待校验戊.xlsx', status: 'pending' }),
        makeDataset({ id: 'd-ok2', name: '已校验己.xlsx', status: 'validated' }),
      ],
    }))

    // 列表头部如实说明"共几批"，让用户知道还有多少没展示
    expect(screen.getByRole('button', { name: '共 6 批 · 全部' })).toBeTruthy()
    // 用户是从上往下读的：顺序本身就是行为。行名是页面上唯一以 .xlsx 结尾的文本
    const listed = screen.getAllByText(/\.xlsx$/).map((el) => el.textContent)
    expect(listed).toEqual([
      '待校验乙.xlsx', '校验失败丙.xlsx', '待校验丁.xlsx', '待校验戊.xlsx',
    ])
    // 已被挤出 4 条上限的（尤其是"已校验"沉底的那两条）
    expect(screen.queryByText('已校验甲.xlsx')).toBeNull()
    expect(screen.queryByText('已校验己.xlsx')).toBeNull()
  })

  it('每行按状态给对应动作：已校验可生成、失败去处理异常、其余去校验', async () => {
    const user = userEvent.setup()
    const h = renderDash(makeData({
      datasets: [
        makeDataset({ id: 'd-ok', name: '已校验甲.xlsx', status: 'validated' }),
        makeDataset({ id: 'd-f', name: '校验失败乙.xlsx', status: 'failed' }),
        makeDataset({ id: 'd-p', name: '待校验丙.xlsx', status: 'pending' }),
        makeDataset({ id: 'd-w', name: '待校验丁.xlsx', status: 'pending' }),
      ],
    }))

    expect(screen.getByRole('button', { name: /^生成报表：/ })).toBeTruthy()
    // 状态标签也不含糊：失败说"校验未通过"、未校验说"待校验"
    expect(screen.getByText('校验未通过')).toBeTruthy()
    expect(screen.getAllByText('待校验').length).toBeGreaterThanOrEqual(2)

    await user.click(screen.getByRole('button', { name: /^处理异常：/ }))
    await user.click(screen.getAllByRole('button', { name: /^去校验：/ })[0])
    expect(h.onNavigate).toHaveBeenCalledTimes(2)
    expect(h.onNavigate).toHaveBeenLastCalledWith('import')
  })

  it('点「生成报表」把该批次交给上层，入队期间按钮置灰并改口「已排队」', async () => {
    const user = userEvent.setup()
    const ds = makeDataset({ id: 'd-ok', name: '已校验甲.xlsx', status: 'validated' })
    let release: (() => void) | undefined
    const gate = new Promise<void>((res) => { release = () => res() })
    const h = renderDash(makeData({ datasets: [ds] }), {
      onGenerate: vi.fn<(dataset: Dataset) => Promise<void>>(() => gate),
    })

    await user.click(screen.getByRole('button', { name: /^生成报表：/ }))

    expect(h.onGenerate).toHaveBeenCalledWith(ds)
    // 排队中：置灰 + 改口，用户不会以为没点上而连点
    await waitFor(() => expect(screen.getByRole('button', { name: /^已排队：/ })).toBeTruthy())
    expect((screen.getByRole('button', { name: /^已排队：/ }) as HTMLButtonElement).disabled).toBe(true)

    await act(async () => { release?.() })
    await waitFor(() => expect(screen.getByRole('button', { name: /^生成报表：/ })).toBeTruthy())
    expect((screen.getByRole('button', { name: /^生成报表：/ }) as HTMLButtonElement).disabled).toBe(false)
  })

  it('列表为空时给「暂无数据批次」空态与导入入口，而不是留一片空白', async () => {
    const user = userEvent.setup()
    const h = renderDash(makeData({ datasets: [] }))

    expect(screen.getByText('暂无数据批次')).toBeTruthy()
    expect(screen.getByText(/上传原始监测数据后，这里会出现可生成报表的批次/)).toBeTruthy()
    expect(screen.queryByText('没有可导出的记录')).toBeNull()
    await user.click(screen.getByRole('button', { name: '去导入数据' }))
    expect(h.onNavigate).toHaveBeenCalledWith('import')
  })

  it('「查看校验明细」「共 N 批」都把人带到导入页', async () => {
    const user = userEvent.setup()
    const h = renderDash(makeData({ datasets: [makeDataset()] }))

    await user.click(screen.getByRole('button', { name: '共 1 批 · 全部' }))
    await user.click(screen.getByRole('button', { name: '查看校验明细' }))
    expect(h.onNavigate).toHaveBeenCalledTimes(2)
    expect(h.onNavigate).toHaveBeenNthCalledWith(1, 'import')
    expect(h.onNavigate).toHaveBeenNthCalledWith(2, 'import')
  })
})

// --------------------------------------------------------------------------- //
// 3. 最近交付
// --------------------------------------------------------------------------- //
describe('Dashboard · 最近交付', () => {
  const REPORTS: Report[] = [
    makeReport({ id: 'r1', taskId: 'k1', title: '日报表 · K=3', status: 'delivered', deliveredAt: agoMinutes(2) }),
    // 后端可能不登记 taskId（老数据）：Report.taskId 是可选字段，用 undefined 表达"没有"
    makeReport({ id: 'r2', taskId: undefined, title: '周报 · K=5', status: 'warning', deliveredAt: agoMinutes(30) }),
    makeReport({ id: 'r3', taskId: 'k3', title: '月报 · K=1', status: 'delivered', deliveredAt: agoMinutes(120) }),
    makeReport({ id: 'r4', taskId: 'k4', title: '年报 · K=1', status: 'delivered', deliveredAt: agoMinutes(200) }),
  ]

  it('最多列 3 条，卡片给出标题、项目与相对时间', () => {
    renderDash(makeData({ reports: REPORTS }))

    expect(screen.getByText('日报表 · K=3')).toBeTruthy()
    expect(screen.getByText('周报 · K=5')).toBeTruthy()
    expect(screen.getByText('月报 · K=1')).toBeTruthy()
    expect(screen.queryByText('年报 · K=1')).toBeNull()
    // 相对时间逐条不同 —— 说明每张卡用的是**自己那条** deliveredAt，
    // 而不是全表共用一个时间（三张卡同时显示"2 分钟前"就是串味的信号）
    expect(screen.getByText('一号基坑 · 2 分钟前')).toBeTruthy()
    expect(screen.getByText('一号基坑 · 30 分钟前')).toBeTruthy()
    expect(screen.getByText('一号基坑 · 2 小时前')).toBeTruthy()
  })

  it('已交付标"已交付"，warning 标"需复核"（不是误标已停止）', () => {
    renderDash(makeData({ reports: REPORTS }))

    expect(screen.getAllByText('已交付')).toHaveLength(2)
    expect(screen.getAllByText('需复核')).toHaveLength(1)
    expect(screen.queryByText('已停止')).toBeNull()
  })

  it('未知交付状态不冒充已交付/已停止：如实标"未交付"', () => {
    renderDash(makeData({ reports: [makeReport({ id: 'r-x', title: '异常记录', status: 'failed' })] }))
    expect(screen.getByText('未交付')).toBeTruthy()
    expect(screen.queryByText('已交付')).toBeNull()
  })

  it('点卡片跳到对应任务；没有 taskId 的落到任务列表', async () => {
    const user = userEvent.setup()
    const h = renderDash(makeData({ reports: REPORTS }))

    await user.click(screen.getByRole('button', { name: /日报表 · K=3/ }))
    expect(h.onNavigate).toHaveBeenLastCalledWith('task/k1')
    await user.click(screen.getByRole('button', { name: /周报 · K=5/ }))
    expect(h.onNavigate).toHaveBeenLastCalledWith('task')
  })

  it('没有交付记录时给空态与解释，不画一张假卡片', () => {
    renderDash(makeData({ reports: [] }))

    expect(screen.getByText('还没有交付记录')).toBeTruthy()
    expect(screen.getByText(/生成第一份报表后，交付记录会自动出现在这里/)).toBeTruthy()
  })

  it('「查看全部任务」把人带到任务页', async () => {
    const user = userEvent.setup()
    const h = renderDash(makeData({ reports: REPORTS }))

    await user.click(screen.getByRole('button', { name: '查看全部任务' }))
    expect(h.onNavigate).toHaveBeenCalledWith('task')
  })
})

// --------------------------------------------------------------------------- //
// 4. 加载中 / 统计未到位 —— "还没拿到"与"确实没有"必须说得不一样
// --------------------------------------------------------------------------- //
describe('Dashboard · 加载中与数据未到位', () => {
  it('加载中且无数据时显示骨架，不抢先闪「暂无数据批次」', () => {
    renderDash(makeData({ loading: true, datasets: [], reports: [] }))

    // "正在加载"不是"没有"：这两句话混了，用户会去导一份其实已经在传的数据
    expect(screen.queryByText('暂无数据批次')).toBeNull()
    expect(screen.queryByText('还没有交付记录')).toBeNull()
    expect(screen.queryByRole('button', { name: '去导入数据' })).toBeNull()
    // 页面外壳仍在（不是白屏），批次计数也如实是 0
    expect(screen.getByRole('heading', { name: /今日概览/ })).toBeTruthy()
    expect(screen.getByRole('button', { name: '共 0 批 · 全部' })).toBeTruthy()
  })

  it('加载完成且确实为空时才给空态（与上一条成对）', () => {
    renderDash(makeData({ loading: false, datasets: [], reports: [] }))

    expect(screen.getByText('暂无数据批次')).toBeTruthy()
    expect(screen.getByText('还没有交付记录')).toBeTruthy()
  })

  it('stats 未到位时概况行说"正在读取…"，不编一个 0% 通过率出来', () => {
    renderDash(makeData({ stats: null, datasets: [makeDataset()] }))

    expect(screen.getByText('正在读取项目概况…')).toBeTruthy()
    // 数据质量卡此时只能如实显示 0.0% —— 它没有别的数可显示，但**不能**说谎
    expect(screen.getByText('0.0%')).toBeTruthy()
    // 反例：还没读到就不该出现具体数字口径
    expect(screen.queryByText(/校验通过率 0%/)).toBeNull()
  })
})

// --------------------------------------------------------------------------- //
// 5. 后端不可用
// --------------------------------------------------------------------------- //
describe('Dashboard · 后端不可用', () => {
  it('整页换成「无法加载工作台数据」并原样展示后端给的原因', () => {
    renderDash(makeData({ error: '后端 503：服务未就绪', datasets: [makeDataset()] }))

    expect(screen.getByText('无法加载工作台数据')).toBeTruthy()
    expect(screen.getByText('后端 503：服务未就绪')).toBeTruthy()
    // 唯一的出口就是刷新整页
    expect(screen.getByRole('button', { name: '重新加载' })).toBeTruthy()
    // 反例的另一半：出错的页不该还留着半截内容（KPI 标签就是证据）
    expect(screen.queryByText('待处理数据')).toBeNull()
    expect(screen.queryByText('今日概览')).toBeNull()
  })

  it('后端不可用时不提供导出入口（导出的数据没有来源）', () => {
    renderDash(makeData({ error: '后端 503：服务未就绪' }))

    expect(screen.queryByRole('button', { name: '导出总览' })).toBeNull()
  })

  it('点「重新加载」确实触发整页刷新动作', async () => {
    const user = userEvent.setup()
    // 【2026-11-19 · jsdom 31 升级】旧写法靠观察 jsdom 打到 console.error 的
    // "not implemented: navigation" 文本；jsdom 31 改了该行为（实测 window.location
    // 已 configurable），文本不再出现 ⇒ 断言恒空。改为直接替换 location 对象、
    // 断言 reload 被调用一次：语义更准确（守"按钮接上了刷新"），也不再依赖
    // jsdom 内部实现细节。替换后必须还原，避免污染同文件其它用例。
    const reload = vi.fn()
    const originalLoc = Object.getOwnPropertyDescriptor(window, 'location')
    Object.defineProperty(window, 'location', {
      configurable: true,
      value: { reload, href: 'http://localhost/', origin: 'http://localhost', assign: vi.fn(), replace: vi.fn() },
    })
    try {
      renderDash(makeData({ error: '后端 503：服务未就绪' }))
      await user.click(screen.getByRole('button', { name: '重新加载' }))
      expect(reload).toHaveBeenCalledTimes(1)
    } finally {
      if (originalLoc) Object.defineProperty(window, 'location', originalLoc)
    }
  })
})

// --------------------------------------------------------------------------- //
// 6. 导出总览 —— 真导出，三种结果都必须如实说（K8 红线：禁止假成功）
// --------------------------------------------------------------------------- //
describe('Dashboard · 导出总览', () => {
  function exportResult(over: Partial<ExportResult> = {}): ExportResult {
    return {
      blob: new Blob(['a,b\n1,2'], { type: 'text/csv' }),
      filename: '工作台总览.csv',
      rows: 5,
      ...over,
    }
  }

  /** 本次导出到底有没有真的把文件交给浏览器（而不是"看起来导出了"）。 */
  let downloaded: { href: string; download: string } | null = null

  beforeEach(() => {
    downloaded = null
    // jsdom 不实现 URL.createObjectURL；也不该让 <a download> 触发"未实现导航"的噪声
    URL.createObjectURL = vi.fn(() => 'blob:dashboard')
    URL.revokeObjectURL = vi.fn()
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (
      this: HTMLAnchorElement,
    ) {
      downloaded = { href: this.href, download: this.download }
    })
  })

  it('成功时按后端回报的**真实行数**报喜，并把文件交给浏览器落盘', async () => {
    const user = userEvent.setup()
    mockedExport.mockResolvedValueOnce(exportResult())
    renderDash(makeData())

    await user.click(screen.getByRole('button', { name: '导出总览' }))

    await waitFor(() => expect(mockedExport).toHaveBeenCalledTimes(1))
    await waitFor(() => expect(downloaded).toEqual({
      href: 'blob:dashboard',
      download: '工作台总览.csv',
    }))
    await waitFor(() => expectToast('总览已导出 · 5 行'))
    // 不能立刻回收 blob —— 立刻 revoke 会在部分浏览器上把刚发起的下载掐掉
    expect(URL.revokeObjectURL).not.toHaveBeenCalled()
  })

  it('零条目时明确警告"只有表头"，而不是庆祝一次空导出', async () => {
    const user = userEvent.setup()
    mockedExport.mockResolvedValueOnce(exportResult({ rows: 0 }))
    renderDash(makeData())

    await user.click(screen.getByRole('button', { name: '导出总览' }))

    await waitFor(() => expectToast('总览已导出，但当前没有可导出的记录（只有表头）'))
    expectNoToast('总览已导出 · 0 行')
  })

  it('失败时明确报错、按钮恢复可点，且一个"已导出"都不许出现', async () => {
    const user = userEvent.setup()
    mockedExport.mockRejectedValueOnce(new Error('后端 503：服务未就绪'))
    renderDash(makeData())

    await user.click(screen.getByRole('button', { name: '导出总览' }))

    await waitFor(() => expectToast('导出失败：后端 503：服务未就绪'))
    expectNoToast('总览已导出')
    // 失败后按钮必须能再点（不能卡在"正在导出…"）
    await waitFor(() =>
      expect((screen.getByRole('button', { name: '导出总览' }) as HTMLButtonElement).disabled)
        .toBe(false),
    )
    expect(downloaded).toBeNull()
  })

  it('导出进行中按钮置灰并改口，连点不会重复导出', async () => {
    const user = userEvent.setup()
    let release: (() => void) | undefined
    mockedExport.mockImplementationOnce(() => new Promise<ExportResult>((res) => {
      release = () => res(exportResult())
    }))
    renderDash(makeData())

    await user.click(screen.getByRole('button', { name: '导出总览' }))

    await waitFor(() => expect(screen.getByRole('button', { name: '正在导出…' })).toBeTruthy())
    expect((screen.getByRole('button', { name: '正在导出…' }) as HTMLButtonElement).disabled).toBe(true)
    // 置灰期间再点一次：不该发出第二次请求（重复导出会同时弹两个下载）
    await user.click(screen.getByRole('button', { name: '正在导出…' }))
    expect(mockedExport).toHaveBeenCalledTimes(1)

    await act(async () => { release?.() })
    await waitFor(() => expect(screen.getByRole('button', { name: '导出总览' })).toBeTruthy())
    await waitFor(() => expectToast('总览已导出 · 5 行'))
  })

  // ---- 【2026-10-23 · U3】「仅模板」运行入口（不导入现场数据）----
  //
  // 为什么必须测：此前 Web 端**唯一**的建任务入口挂在「数据批次」行上 ⇒ 用户即使
  // 已拿着汇总表 + 日报表，也必须先上传一个现场数据文件（或点「生成示例数据」）
  // 才能跑通主线 ⇒ 纯流程摩擦（真实用户审查 F3：上手成本的总闸门）。
  // ⇒ 本组用例钉住「**没有数据批次也能跑**」这条路径存在且真的会发出去。
  it('【U3】没有数据批次时，「直接用汇总表生成」照样能发起运行', async () => {
    const user = userEvent.setup()
    const h = renderDash(makeData({
      datasets: [],
      templates: [{
        id: 'tpl-1', name: '汇总表.xlsm', file: '汇总表.xlsm',
        path: 'C:/t/汇总表.xlsm', size: 1024, updatedAt: '2026-10-23T00:00:00Z',
        exists: true,
      }],
    }))
    await user.click(screen.getByRole('button', { name: '直接用汇总表生成' }))
    expect(h.onGenerateFromTemplate).toHaveBeenCalledWith('tpl-1')
    // ⚠ 不得顺带触发"按批次生成"（那会把现场数据也带进来，与本入口的语义不同）
    expect(h.onGenerate).not.toHaveBeenCalled()
  })

  it('【U3】空态里也给出「不导入现场数据」的出路（不再是死胡同）', async () => {
    const user = userEvent.setup()
    const h = renderDash(makeData({
      datasets: [],
      templates: [{
        id: 'tpl-9', name: '汇总表.xlsm', file: '汇总表.xlsm',
        path: 'C:/t/汇总表.xlsm', size: 1024, updatedAt: '2026-10-23T00:00:00Z',
        exists: true,
      }],
    }))
    expect(screen.getByText('暂无数据批次')).toBeTruthy()
    await user.click(
      screen.getByRole('button', { name: '直接用汇总表生成（不导入现场数据）' }),
    )
    expect(h.onGenerateFromTemplate).toHaveBeenCalledWith('tpl-9')
  })
})

// --------------------------------------------------------------------------- //
// 【W1-6】命令面板送来的意图
//
// 命令面板里的「仅模板运行」「重跑某一期」不是直接调用 API，而是先把用户送到
// 工作台并交代"到了之后做什么"（intent）。这条跨页链路有两个静默失败点：
//   ① 意图没有被消费 —— App 每次重渲染都会重弹对话框（用户会以为闹鬼）；
//   ② 意图被消费了但什么也没发生 —— 点了命令却停在原地。
// 这里把两半都钉住。
// --------------------------------------------------------------------------- //
describe('Dashboard · 命令面板意图（W1-6）', () => {
  it('intent=rerun + 有汇总表：直接打开「重跑某一期」，并立即清空意图', async () => {
    const onIntentHandled = vi.fn()
    renderDash(makeData({ templates: [TPL] }), {}, { intent: 'rerun', onIntentHandled })

    expect(await screen.findByRole('dialog', { name: '重跑某一期' })).toBeTruthy()
    await waitFor(() => expect(onIntentHandled).toHaveBeenCalledTimes(1))
  })

  it('intent=template + 有汇总表：焦点落到汇总表下拉，且**不**替用户按生成', async () => {
    const onIntentHandled = vi.fn()
    const h = renderDash(makeData({ templates: [TPL] }), {}, { intent: 'template', onIntentHandled })

    const select = screen.getByLabelText('汇总表（直接用汇总表生成用）')
    await waitFor(() => expect(document.activeElement).toBe(select))
    expect(onIntentHandled).toHaveBeenCalledTimes(1)
    // 反例：自动开跑会让一次误按直接驱动 WPS —— 这里必须只是"把手指到位置"
    expect(h.onGenerateFromTemplate).not.toHaveBeenCalled()
    expect(h.onGenerate).not.toHaveBeenCalled()
  })

  it('intent 但没有任何可用汇总表：说清原因，不弹空对话框', async () => {
    const onIntentHandled = vi.fn()
    renderDash(makeData({ templates: [] }), {}, { intent: 'rerun', onIntentHandled })

    expectToast('没有可用的汇总表：请先把 .xlsm 放进模板目录')
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(onIntentHandled).toHaveBeenCalledTimes(1)
  })

  it('intent=null 时什么都不发生（正常首屏不该自己弹东西）', () => {
    const onIntentHandled = vi.fn()
    renderDash(makeData({ templates: [TPL] }), {}, { onIntentHandled })

    expect(screen.queryByRole('dialog')).toBeNull()
    expect(onIntentHandled).not.toHaveBeenCalled()
  })
})