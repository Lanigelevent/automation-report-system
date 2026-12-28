// App 组件行为测试（2026-10-16 补零覆盖 · 285 行语句 0%，全项目最后一个零覆盖文件）
//
// 为什么先补这个文件：App 是**应用根**，它自己拥有三件全站唯一的东西 ——
//   1. 数据引导：七个 GET 一次拉齐（systemInfo/stats/settings/projects/datasets/
//      reports/templates），各页共用；单个接口挂掉不许拖垮整页，但第一条错误必须如实上报；
//   2. 全局动作：创建任务 / 重跑 / 定向刷新（onChanged(scope)）/ 导航 —— 页面只负责"叫"，
//      真正"做"在 App；
//   3. 后端离线态（lib/apiHealth 的横幅）与「首次全挂」的整页错误面板。
// 这些逻辑改坏了**四个页面一起坏**，而每个页面自己的套件都不会红。
//
// 断言策略（同 Shell / Settings / Dashboard）：
//   · 只断言**用户可见的后果**：mock 子页把收到的 props 摊成可见文字（DataPanel），
//     交互一律走语义角色（getByRole(name)），外壳相关的断言走**真实 Shell**
//     （标题 / 项目上下文 / 引擎标记 / 返回键 / 底部吸附栏都是 App 传给它的）。
//   · 重子页面（Dashboard/ImportData/TaskDetail/Settings）按 Shell.test.tsx 的路子 mock 成
//     薄壳：既不依赖页面内部实现，又能让"App 传下去的 handler"被真正点到。
//   · api mock 按 App 的**实际调用面**列全；另加真实 Shell 与 ThemeProvider 挂载即调的
//     tasks / settings / patchSettings —— 少 mock 一个就是环境噪声红。
//     （2026-11-13 起 Shell 不再自拉 templates('any')：模板由 App 的引导数据作 prop
//     传下去，见 Shell.tsx 的 SideExtras 注释。）
//   · 正反成对：正常加载 vs 部分失败 vs 首次全挂、创建成功 vs 拒绝、模板回退 vs 显式模板、
//     原批次还在 vs 已删、定向刷新成功 vs 失败兜底。只测 happy path 的套件改坏时常常还是绿的。
//
// ⚠ 关于假定时器：App.tsx 内**没有**任何轮询/定时器（刷新全部由用户动作触发：
//   错误面板「重试连接」、离线横幅「重试连接」、页面 onChanged、创建成功后 reload），
//   因此这里不需要也不使用假定时器 —— 用真定时器顺带保证 toast 的 2600ms 生命周期
//   与 userEvent 的异步推进按真实节奏跑。
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import type { Mock } from 'vitest'
import { act, cleanup, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import { renderWithProviders } from './test/helpers'
import { reportApiDown, reportApiUp, resetApiHealth } from './lib/apiHealth'
import type { ActionBarConfig } from './components/Shell'
import type {
  AppData, CrashReport, Dataset, EngineInfo, ListResponse, Project, Report, RunParams,
  Settings as AppSettings, SharedDataKey, Stats, SystemInfo, Task, TemplateItem,
} from './types'

// --------------------------------------------------------------------------- //
// api mock：按 App + 真实 Shell + ThemeProvider 的**实际调用面**列全。
// 少 mock 一个就是"因网络请求失败而红"，那是环境噪声，会被误读成产品缺陷。
// --------------------------------------------------------------------------- //
vi.mock('./lib/api', async (importOriginal) => {
  // 【§382】`ApiError` 必须用**真实的类**：`createMany` 靠 `err instanceof ApiError`
  // 判断 409（容量满 ⇒ 停），用测试里另造一个类会让 instanceof 恒 false ⇒ 那条分支
  // 永远测不到（假绿）。故只 mock `api` 的方法，错误类原样透传。
  const actual = await importOriginal<typeof import('./lib/api')>()
  return {
    ApiError: actual.ApiError,
    api: {
      // App 的七个引导 GET
      systemInfo: vi.fn(),
      stats: vi.fn(),
      settings: vi.fn(),
      projects: vi.fn(),
      datasets: vi.fn(),
      reports: vi.fn(),
      templates: vi.fn(),
      // App 的写操作
      createTask: vi.fn(),
      // 命令面板「打开数据目录 / 报表产物目录」
      openFolder: vi.fn(),
      // 真实 Shell 的「最近任务」与 ThemeProvider 的写回
      tasks: vi.fn(),
      patchSettings: vi.fn(),
      // W2-5：启动崩溃扫描 + 诊断包导出（崩溃提示横幅用）
      crashReports: vi.fn(),
      diagnose: vi.fn(),
    },
  }
})

// 页面 mock：薄壳把 props 摊开成可见文字/按钮。
// 组件定义在文件顶层，由工厂里的箭头函数在**渲染时**引用 —— 工厂在 import 阶段就求值，
// 直接写 `Dashboard: DashboardStub` 会撞 TDZ。
vi.mock('./pages/Dashboard', () => ({
  Dashboard: (p: DashboardProps) => <DashboardStub {...p} />,
}))
vi.mock('./pages/ImportData', () => ({
  ImportData: (p: ImportDataProps) => <ImportDataStub {...p} />,
}))
vi.mock('./pages/TaskDetail', () => ({
  TaskDetail: (p: TaskDetailProps) => <TaskDetailStub {...p} />,
}))
vi.mock('./pages/Settings', () => ({
  Settings: (p: { data: AppData; onOpenShortcuts?: () => void }) => <SettingsStub {...p} />,
}))

import { App } from './App'
import { crashSignature } from './components/CrashNotice'
import { ApiError, api } from './lib/api'
const mocked = vi.mocked(api)

// --------------------------------------------------------------------------- //
// 薄壳的 props：字段与真实页面一致，签名漂移时 tsc 会红
// --------------------------------------------------------------------------- //
interface DashboardProps {
  data: AppData
  onGenerate: (dataset: Dataset) => void
  onNavigate: (route: string) => void
  setActionBar: (cfg: ActionBarConfig | null) => void
  /** W1-6：命令面板送来的意图（stub 把它摊成可见文字） */
  intent?: 'template' | 'rerun' | null
  onIntentHandled?: () => void
  /** W2-1：首启引导的开关与动作（stub 摊成文字/按钮） */
  showOnboarding?: boolean
  onDismissOnboarding?: () => void
  onSampleRun?: () => Promise<void>
}

interface ImportDataProps {
  data: AppData
  onGenerate: (dataset: Dataset, templateId: string) => void
  /** 【§382】批量生成：与真实页面同签名（`onGenerateMany?.(已校验批次, 模板号)`）。
   *  §382 前 stub 没接这个 prop ⇒ App 的 `createMany`（含「绝不假装全部成功」的 409 中断）
   *  在测试里**完全够不着**，分支覆盖率长期空缺。 */
  onGenerateMany?: (datasets: Dataset[], templateId: string) => void
  onChanged: (scope?: SharedDataKey[]) => void
  onNavigate: (route: string) => void
  setActionBar: (cfg: ActionBarConfig | null) => void
}

interface TaskDetailProps {
  taskId?: string
  data: AppData
  onNavigate: (r: string) => void
  onChanged: () => void
  onRetry: (task: Task) => void
  onBatchRerun?: (tasks: Task[]) => void | Promise<void>
  setActionBar: (cfg: ActionBarConfig | null) => void
}

function noop(): void { /* 薄壳只关心"App 传下来的回调存在且可点" */ }

/** 七个资源键的完整集合（供薄壳模拟"一次写操作改动了所有资源"）。 */
const ALL_KEYS: SharedDataKey[] = [
  'systemInfo', 'stats', 'settings', 'projects', 'datasets', 'reports', 'templates',
]

const THEME_CN: Record<AppSettings['theme'], string> = {
  system: '跟随系统', light: '亮色', dark: '暗色',
}

/** 把 App 下发的共享数据摊成可见文字：断言的是"页面读到的东西"，不是内部 state。 */
function DataPanel({ data }: { data: AppData }) {
  return (
    <div>
      <p>{`页面数据·项目：${data.projects.map((p) => p.name).join('、') || '无'}`}</p>
      <p>{`页面数据·批次：${data.datasets.map((d) => d.name).join('、') || '无'}`}</p>
      <p>{`页面数据·模板：${data.templates.map((t) => t.name).join('、') || '无'}`}</p>
      <p>{`页面数据·剔除：${(data.templatesExcluded ?? []).map((t) => t.name).join('、') || '无'}`}</p>
      <p>{`页面数据·引擎：${data.engine?.mode ?? '未知'}`}</p>
      <p>{`页面数据·待校验：${data.stats ? String(data.stats.pendingDatasets) : '无统计'}`}</p>
      <p>{`页面数据·报表：${data.reports.map((r) => r.title).join('、') || '无'}`}</p>
      <p>{`页面数据·轮数：${data.settings?.runParams ? String(data.settings.runParams.rounds) : '无设置'}`}</p>
      <p>{`页面数据·主题：${THEME_CN[data.settings?.theme ?? 'system']}`}</p>
      <p>{`页面数据·错误：${data.error ?? '无'}`}</p>
      <p>{`页面数据·加载中：${data.loading ? '是' : '否'}`}</p>
    </div>
  )
}

/**
 * §313 页面 memo 判别力探针（模块顶层，stub 在**渲染时**读写）。
 *
 * 为什么不用 <Profiler>：它的 onRender 在子树被 memo 跳过时照样触发，
 * 拿它数"重渲染次数"会恒真（§312 实测踩过）。这里直接数薄壳组件体被执行了几次。
 */
const memoProbe: {
  dashboardRenders: number
  importRenders: number
  settingsRenders: number
  lastGenerate: unknown
} = { dashboardRenders: 0, importRenders: 0, settingsRenders: 0, lastGenerate: null }

function DashboardStub({
  data, onGenerate, onNavigate, setActionBar, intent, onIntentHandled,
  showOnboarding, onDismissOnboarding, onSampleRun,
}: DashboardProps) {
  memoProbe.dashboardRenders += 1
  memoProbe.lastGenerate = onGenerate
  const first = data.datasets[0]
  return (
    <section aria-label="工作台页面">
      <DataPanel data={data} />
      <p>{`页面数据·意图：${intent ?? '无'}`}</p>
      <p>{`页面数据·引导：${showOnboarding ? '显示' : '隐藏'}`}</p>
      <button onClick={() => first && onGenerate(first)}>一键生成报表</button>
      <button onClick={() => setActionBar({ label: '开始生成报表', onClick: noop })}>挂载操作栏</button>
      <button onClick={() => onNavigate('import')}>跳转导入页</button>
      <button onClick={() => onIntentHandled?.()}>消费意图</button>
      <button onClick={() => onDismissOnboarding?.()}>关闭引导</button>
      <button onClick={() => void onSampleRun?.()}>跑示例</button>
    </section>
  )
}

function ImportDataStub({
  data, onGenerate, onGenerateMany, onChanged, onNavigate, setActionBar,
}: ImportDataProps) {
  memoProbe.importRenders += 1
  const first = data.datasets[0]
  return (
    <section aria-label="导入数据页面">
      <DataPanel data={data} />
      <button onClick={() => first && onGenerate(first, 'tpl-from-dropdown')}>按所选模板生成</button>
      {/* 【§382】批量生成的三个入口，逐一对应 createMany 的分支：
          全部批次（全成功/部分成功/全失败）、空选（提前返回）、无模板（COM 模式守卫）。 */}
      <button onClick={() => void onGenerateMany?.(data.datasets, 'tpl-from-dropdown')}>
        批量生成（全部批次）
      </button>
      <button onClick={() => void onGenerateMany?.([], 'tpl-from-dropdown')}>
        批量生成（空选）
      </button>
      <button onClick={() => void onGenerateMany?.(data.datasets, '')}>
        批量生成（无模板）
      </button>
      <button onClick={() => onChanged(['settings'])}>保存后仅刷新设置</button>
      <button onClick={() => onChanged(['datasets'])}>保存后仅刷新批次</button>
      <button onClick={() => onChanged([...ALL_KEYS])}>保存后刷新全部资源</button>
      <button onClick={() => onChanged()}>保存后全量刷新</button>
      <button onClick={() => setActionBar({ label: '确认生成', onClick: noop })}>挂载操作栏</button>
      <button onClick={() => onNavigate('system')}>跳转设置页</button>
    </section>
  )
}

function TaskDetailStub({ taskId, data, onNavigate, onChanged, onRetry, onBatchRerun, setActionBar }: TaskDetailProps) {
  // 「原任务」：批次取当前数据里的第一条（这样"批次还在/已删"两种夹具都造得出来），
  // 标题与运行参数固定为**当初那一次**的值 —— 与当前设置刻意不同，好分辨取的是哪一套。
  const task = makeTask({
    id: 'k-old',
    datasetId: data.datasets[0]?.id ?? 'd-gone',
    title: '十月报表',
    templateId: 'tpl-original',
    runParams: OLD_RUN_PARAMS,
  })
  const task2 = makeTask({
    id: 'k-old-2',
    datasetId: data.datasets[0]?.id ?? 'd-gone',
    title: '十一月报表',
    templateId: 'tpl-original',
    runParams: OLD_RUN_PARAMS,
  })
  return (
    <section aria-label="任务详情页面">
      <p>{`页面数据·任务：${taskId ?? '无'}`}</p>
      <DataPanel data={data} />
      <button onClick={() => onRetry(task)}>重新执行原任务</button>
      <button onClick={() => onRetry(makeTask({ id: 'k-tpl', datasetId: '', projectId: '', title: '仅汇总表报表', templateId: 'tpl-original', runParams: OLD_RUN_PARAMS }))}>重新执行仅模板任务</button>
      <button onClick={() => onRetry(makeTask({ id: 'k-rr', datasetId: '', projectId: '', title: '重跑第 2 期', templateId: 'tpl-original', runParams: { ...OLD_RUN_PARAMS, rerunRound: 2, rerunSource: 'snap.xlsm' } as RunParams }))}>重新执行重跑任务</button>
      <button onClick={() => onRetry(makeTask({ id: 'k-bad', datasetId: '', projectId: '', title: '坏任务', templateId: '' }))}>重新执行无模板任务</button>
      <button onClick={() => void onBatchRerun?.([task, task2])}>批量重跑原任务</button>
      <button onClick={() => onChanged()}>刷新任务数据</button>
      <button onClick={() => setActionBar({ label: '重新执行', onClick: noop })}>挂载操作栏</button>
      <button onClick={() => onNavigate('home')}>跳转工作台</button>
    </section>
  )
}

function SettingsStub({ data, onOpenShortcuts }: { data: AppData; onOpenShortcuts?: () => void }) {
  memoProbe.settingsRenders += 1
  return (
    <section aria-label="设置页面">
      <DataPanel data={data} />
      {/* W1-6：设置页的「查看快捷键地图」入口（真实页面在无障碍卡里） */}
      {onOpenShortcuts ? (
        <button onClick={onOpenShortcuts}>打开快捷键地图（设置页）</button>
      ) : null}
    </section>
  )
}

// --------------------------------------------------------------------------- //
// 夹具：必填字段一律补齐（`as X` 强转会触发 TS2352）
// --------------------------------------------------------------------------- //
function makeEngine(over: Partial<EngineInfo> = {}): EngineInfo {
  return {
    requested: 'auto',
    mode: 'simulated',
    available: false,
    reason: '未检测到 WPS',
    progIds: ['KET.Application'],
    registered: [],
    pywin32: true,
    version: '',
    simulated: true,
    ...over,
  }
}

/** 真 WPS 直连引擎：外壳会据此显示「WPS 直连 · 版本」。 */
const COM_ENGINE = makeEngine({
  mode: 'com',
  available: true,
  reason: '已注册 KET.Application',
  registered: ['KET.Application'],
  version: '2026.09.1',
  simulated: false,
})

function makeSystemInfo(over: Partial<SystemInfo> = {}): SystemInfo {
  return {
    version: '2026.10.16',
    python: '3.12',
    platform: 'win32',
    engine: makeEngine(),
    spreadsheetProgIds: ['KET.Application'],
    ...over,
  }
}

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
    deliveredAt: '2026-10-16T08:00:00Z',
    status: 'delivered',
    taskId: 'k1',
    ...over,
  }
}

/** TemplateItem 有 8 个必填字段。 */
function makeTemplate(over: Partial<TemplateItem> = {}): TemplateItem {
  return {
    id: 'tpl-1',
    name: '汇总表.xlsm',
    file: '汇总表.xlsm',
    path: 'C:/templates/汇总表.xlsm',
    size: 1024,
    updatedAt: '2026-10-01T08:00:00Z',
    exists: true,
    kind: 'summary',
    ...over,
  }
}

/** templates 还带扫描元数据（scannedDirs / excluded），少字段 tsc 会红。 */
function templateList(
  items: TemplateItem[],
  excluded: Array<{ name: string; path: string; reason: string }> = [],
): Awaited<ReturnType<typeof api.templates>> {
  return { items, scannedDirs: ['C:/templates'], excluded }
}

/** 设置里持久化的运行参数（"用户刚改过的那套"）。 */
const CURRENT_RUN_PARAMS: RunParams = {
  rounds: 3,
  exportPdf: true,
  pdfMode: 'dialog',
  recalcMode: 'auto',
  sleepScale: 2,
  macro: '当前宏',
  dailyPath: 'C:/daily.xlsx',
  pdfPath: 'C:/out.pdf',
  pdfAppendDate: false, randomSeed: 0,
  randomParams: { 监测表1: { NoiseMin: 1, NoiseMax: 2 } },
}

/** 「重新执行」必须复现的**原任务**参数：与上面刻意不同，好分辨取的是哪一套。 */
const OLD_RUN_PARAMS: RunParams = {
  rounds: 7,
  exportPdf: false,
  pdfMode: 'com',
  recalcMode: 'full',
  sleepScale: 0.5,
  macro: '原任务宏',
  dailyPath: null,
  pdfPath: null,
  pdfAppendDate: true, randomSeed: 0,
  randomParams: {},
}

function makeSettings(over: Partial<AppSettings> = {}): AppSettings {
  return { theme: 'light', lowMotion: false, runParams: CURRENT_RUN_PARAMS, ...over }
}

/** Task 有 17 个必填字段。 */
function makeTask(over: Partial<Task> = {}): Task {
  return {
    id: 'k-1',
    datasetId: 'd1',
    projectId: 'p1',
    title: '十月报表',
    templateId: 'tpl-1',
    status: 'succeeded',
    engine: 'simulated',
    progress: 100,
    rounds: 1,
    exportPdf: false,
    simulated: true,
    stageIndex: 2,
    files: [],
    createdAt: '2026-10-12T09:00:00Z',
    startedAt: '2026-10-12T09:00:10Z',
    finishedAt: '2026-10-12T09:03:00Z',
    result: { outcome: 'ok' },
    ...over,
  }
}

function listOf<T>(items: T[]): ListResponse<T> {
  return { items }
}

// --------------------------------------------------------------------------- //
// 打桩 / 查询辅助
// --------------------------------------------------------------------------- //
const SHARED_KEYS: SharedDataKey[] = [
  'systemInfo', 'stats', 'settings', 'projects', 'datasets', 'reports', 'templates',
]

/** 默认七接口全部正常（各用例在此之上按需覆盖）。 */
function primeApi(): void {
  mocked.systemInfo.mockResolvedValue(makeSystemInfo())
  mocked.stats.mockResolvedValue(STATS)
  mocked.settings.mockResolvedValue(makeSettings({ activeProjectId: 'p1' }))
  mocked.projects.mockResolvedValue(
    listOf([
      makeProject({ id: 'p1', name: '一号基坑', kind: '基坑' }),
      makeProject({ id: 'p2', name: '二号基坑', kind: '边坡' }),
    ]),
  )
  mocked.datasets.mockResolvedValue(listOf([makeDataset({ id: 'd1', name: '现场数据.xlsx' })]))
  mocked.reports.mockResolvedValue(listOf([makeReport()]))
  mocked.templates.mockResolvedValue(templateList([makeTemplate({ id: 'tpl-1', name: '汇总表.xlsm' })]))
  mocked.createTask.mockResolvedValue(makeTask({ id: 'k-new', status: 'queued', progress: 0 }))
  // 命令面板「打开数据目录 / 报表产物目录」
  mocked.openFolder.mockResolvedValue({ opened: 'C:/data' })
  // 真实 Shell 的侧栏与 ThemeProvider
  mocked.tasks.mockResolvedValue(listOf<Task>([]))
  mocked.patchSettings.mockResolvedValue(makeSettings())
  // W2-5：默认无崩溃（各崩溃用例在此之上覆盖）
  mocked.crashReports.mockResolvedValue({ items: [] })
}

/** 七个引导 GET 各自被调用了几次 —— 用于断言"定向刷新没有偷偷全量重拉"。 */
function callCounts(): Record<SharedDataKey, number> {
  const out = {} as Record<SharedDataKey, number>
  for (const k of SHARED_KEYS) out[k] = (mocked[k] as Mock).mock.calls.length
  return out
}

/**
 * 挂载时除 App 的七个引导 GET 之外还有一处额外读取：
 *   · ThemeProvider 挂载即读一次 `settings`（把后端的外观偏好拉回来）。
 *     ⚠ 这是 **mock 层**的计数：生产里这次读取与 App 引导里的 `settings` 被
 *     `lib/api` 的 GET 在途合并成**一次** fetch（2026-11-13），但本套件整体 mock
 *     掉了 api 模块，合并发生在被测代码之外 ⇒ 这里仍记 2 次。合并本身的行为
 *     判据在 `lib/api.test.ts`「GET 在途合并」六条。
 *   · 侧栏「常用模板」**不再**自拉 `templates('any')`（2026-11-13）：改由 App 把
 *     引导结果作 prop 传下来，首屏少一次同数据往返。
 * 写死在这里，免得每条断言都散落一堆 `+ (k === ... ? 1 : 0)` 而漏掉某一处。
 */
const MOUNT_EXTRA: Partial<Record<SharedDataKey, number>> = { settings: 1 }

/** 首屏挂载后的期望值（见 MOUNT_EXTRA）。 */
function mountCallCount(key: SharedDataKey): number {
  return 1 + (MOUNT_EXTRA[key] ?? 0)
}

/** 后端一个都不在线。 */
function offlineAll(reason = '后端无响应'): void {
  for (const k of SHARED_KEYS) mocked[k].mockRejectedValue(new Error(reason))
}

/** 取薄壳里某个字段的可见值（"标签：值"里的"值"部分）。 */
function stubField(label: string): string {
  return (screen.getByText(new RegExp(`^${label}：`)).textContent ?? '').slice(label.length + 1)
}

/** 让挂起的 promise 回调（useAsync 的 setState）跑完，避免 act 警告与时序抖动。 */
async function settle(): Promise<void> {
  await act(async () => {
    await Promise.resolve()
  })
}

function deferred<T>(): {
  promise: Promise<T>
  resolve: (v: T) => void
  reject: (e: unknown) => void
} {
  let resolve!: (v: T) => void
  let reject!: (e: unknown) => void
  const promise = new Promise<T>((res, rej) => {
    resolve = res
    reject = rej
  })
  return { promise, resolve, reject }
}

/** 在给定 hash 下渲染应用（hash 先落定，路由由它决定 —— 与用户敲地址栏等价）。 */
function renderAt(hash: string): void {
  window.location.hash = hash
  renderWithProviders(<App />)
}

/**
 * 渲染并**等首屏数据真正落到页面上**。
 *
 * 为什么不能只 `findByLabelText(页面)` 就走：页面外壳在第一次同步渲染就有了，
 * 而七个 GET 的 promise 链 + setState 要再跑几个 tick。只等外壳的话，
 * 紧接着读「页面数据·…」字段的断言就是**抢跑** —— 实测会让整份套件偶发假红。
 * 这里以 App 自己下发的 `loading=false` 为准，与用户视角一致。
 */
async function renderPage(hash: string, label: string): Promise<void> {
  renderAt(hash)
  await screen.findByLabelText(label)
  await waitFor(() => expect(stubField('页面数据·加载中')).toBe('否'))
}

/** 只改地址栏、不经 App 的导航（等价于浏览器前进/后退）。 */
async function gotoHash(hash: string): Promise<void> {
  await act(async () => {
    window.location.hash = hash
  })
}

/** 渲染工作台并等首屏数据到位。 */
async function renderApp(hash = '#/home'): Promise<void> {
  await renderPage(hash, '工作台页面')
}

/** 渲染任务详情页（同样等数据到位：重跑要靠 data.datasets 找原批次）。 */
async function renderTask(hash = '#/task/k-old'): Promise<void> {
  await renderPage(hash, '任务详情页面')
}

beforeEach(() => {
  vi.clearAllMocks()
  resetApiHealth()
  window.localStorage.clear()
  window.location.hash = '#/'
  primeApi()
})

afterEach(async () => {
  // 先让挂起的请求收尾：否则 useAsync 的 setState 会漏出 act 警告，
  // 还会把更新甩到下一个用例里，制造难以复现的时序抖动。
  await settle()
  cleanup()
  vi.restoreAllMocks()
  resetApiHealth()
  window.localStorage.clear()
  window.location.hash = '#/'
  document.title = '工程监测报表自动化平台'
})

describe('浏览器标题', () => {
  it('随路由更新（首页 / 任务详情 / 设置），便于多标签与读屏辨认', async () => {
    await renderApp()
    expect(document.title).toBe('工作台 · 工程监测报表自动化平台')
    await gotoHash('#/task/k-9')
    await waitFor(() => expect(document.title).toBe('任务详情 · 工程监测报表自动化平台'))
    await gotoHash('#/system')
    await waitFor(() => expect(document.title).toBe('设置 · 工程监测报表自动化平台'))
  })
})

// --------------------------------------------------------------------------- //
// 1. 首次加载 —— 一次拉齐，各页共用同一包数据
// --------------------------------------------------------------------------- //
describe('首次加载', () => {
  it('七个接口一次拉齐，项目/批次/模板/统计/设置都落到各页读的位置', async () => {
    await renderApp()

    const counts = callCounts()
    for (const k of SHARED_KEYS) expect(counts[k]).toBe(mountCallCount(k))

    expect(stubField('页面数据·项目')).toBe('一号基坑、二号基坑')
    expect(stubField('页面数据·批次')).toBe('现场数据.xlsx')
    expect(stubField('页面数据·模板')).toBe('汇总表.xlsm')
    expect(stubField('页面数据·报表')).toBe('日报表 · K=3')
    expect(stubField('页面数据·待校验')).toBe('7')
    expect(stubField('页面数据·轮数')).toBe('3')
    expect(stubField('页面数据·主题')).toBe('亮色')
    expect(stubField('页面数据·错误')).toBe('无')
    expect(stubField('页面数据·加载中')).toBe('否')
  })

  it('汇总表槽位按「summary」口径拉取（FR-01 过滤），不把日报表当汇总表', async () => {
    await renderApp()

    expect(mocked.templates).toHaveBeenCalledWith('summary')
    // 反例：传 any/daily 就等于没做这层过滤 —— 创建任务时会把日报表当成汇总表送进引擎
    expect(mocked.templates).not.toHaveBeenCalledWith('daily')
  })

  it('被排除的候选文件照实下发给页面，不静默隐藏', async () => {
    mocked.templates.mockResolvedValue(
      templateList(
        [makeTemplate({ id: 'tpl-1', name: '汇总表.xlsm' })],
        [{ name: '~$汇总表.xlsm', path: 'C:/templates/~$汇总表.xlsm', reason: '临时锁文件' }],
      ),
    )
    await renderApp()

    expect(stubField('页面数据·模板')).toBe('汇总表.xlsm')
    expect(stubField('页面数据·剔除')).toBe('~$汇总表.xlsm')
  })

  it('一个模板都没有时下发空列表（页面拿到的是"没有"，不是 undefined）', async () => {
    mocked.templates.mockResolvedValue(templateList([], [{ name: '~$汇总表.xlsm', path: 'C:/t/~$x.xlsm', reason: '锁文件' }]))
    await renderApp()

    expect(stubField('页面数据·模板')).toBe('无')
    expect(stubField('页面数据·剔除')).toBe('~$汇总表.xlsm')
  })

  it('加载挂起时页面照样在（骨架态），不会白屏', async () => {
    const slow = deferred<SystemInfo>()
    mocked.systemInfo.mockReturnValueOnce(slow.promise)
    renderAt('#/home')

    // 首个同步渲染：数据还没到，但页面外壳与内容区已经在了
    expect(screen.getByLabelText('工作台页面')).toBeTruthy()
    expect(stubField('页面数据·加载中')).toBe('是')
    expect(stubField('页面数据·项目')).toBe('无')

    await act(async () => {
      slow.resolve(makeSystemInfo())
    })
    await waitFor(() => expect(stubField('页面数据·加载中')).toBe('否'))
    expect(stubField('页面数据·引擎')).toBe('simulated')
  })
})

// --------------------------------------------------------------------------- //
// 2. 首次全挂 —— 整页错误面板，绝不是白屏
// --------------------------------------------------------------------------- //
describe('首次加载全部失败', () => {
  const RETRY_HINT = /请通过桌面图标重新启动程序（开发环境可运行 web\/backend\/run\.py）/

  it('给出可照做的整页错误面板（含错误原文），而不是空白页', async () => {
    offlineAll()
    renderAt('#/home')

    expect(await screen.findByText('无法连接后端服务')).toBeTruthy()
    const detail = screen.getByText(RETRY_HINT)
    expect(detail.textContent).toContain('后端无响应')
    // 面板顶掉了页面内容，但**导航仍在** —— 用户能自己走去别的页或回头重试
    expect(screen.queryByLabelText('工作台页面')).toBeNull()
    expect(screen.getByRole('button', { name: '工作台' })).toBeTruthy()
    expect(screen.getByRole('button', { name: '数据导入' })).toBeTruthy()
    expect(screen.getByRole('button', { name: '报表任务' })).toBeTruthy()
    expect(screen.getByRole('button', { name: '设置' })).toBeTruthy()
  })

  it('点「重试连接」重拉七接口；后端恢复后错误面板消失、数据回来', async () => {
    offlineAll()
    const user = userEvent.setup()
    renderAt('#/home')
    await screen.findByText('无法连接后端服务')

    primeApi()
    await user.click(screen.getByRole('button', { name: '重试连接' }))

    await waitFor(() => expect(screen.getByLabelText('工作台页面')).toBeTruthy())
    expect(screen.queryByText('无法连接后端服务')).toBeNull()
    expect(stubField('页面数据·项目')).toBe('一号基坑、二号基坑')
    // 挂载一次 + 重试一次（settings 另算 ThemeProvider 那次）
    for (const k of SHARED_KEYS) expect(callCounts()[k]).toBe(mountCallCount(k) + 1)
  })

  it('重试仍失败时错误面板原样回来，且确实又请求了一遍', async () => {
    offlineAll()
    const user = userEvent.setup()
    renderAt('#/home')
    await screen.findByText('无法连接后端服务')

    await user.click(screen.getByRole('button', { name: '重试连接' }))

    await waitFor(() => expect(callCounts().projects).toBe(2))
    expect(await screen.findByText('无法连接后端服务')).toBeTruthy()
  })

  it('重试进行中先回页面（加载态），数据回来后才换成新内容 —— 不闪错误面板', async () => {
    offlineAll()
    const slow = deferred<ListResponse<Project>>()
    const user = userEvent.setup()
    renderAt('#/home')
    await screen.findByText('无法连接后端服务')

    mocked.projects.mockReturnValueOnce(slow.promise)
    await user.click(screen.getByRole('button', { name: '重试连接' }))

    await waitFor(() => expect(screen.getByLabelText('工作台页面')).toBeTruthy())
    expect(stubField('页面数据·加载中')).toBe('是')

    await act(async () => {
      slow.resolve(listOf([makeProject({ id: 'p9', name: '恢复后的项目' })]))
    })
    await waitFor(() => expect(stubField('页面数据·项目')).toBe('恢复后的项目'))
  })
})

// --------------------------------------------------------------------------- //
// 3. 单个接口失败 —— 不拖垮整页，但第一条错误必须如实上报
// --------------------------------------------------------------------------- //
describe('单个接口失败', () => {
  it('统计接口挂了仍显示完整页面，并把第一条错误如实摊给页面', async () => {
    mocked.stats.mockRejectedValue(new Error('统计接口 500'))
    await renderApp()

    // 反例的关键：错误面板只在"全站无可用数据"时出现，不能因为一个统计接口就顶掉整页
    expect(screen.queryByText('无法连接后端服务')).toBeNull()
    expect(stubField('页面数据·项目')).toBe('一号基坑、二号基坑')
    expect(stubField('页面数据·待校验')).toBe('无统计')
    expect(stubField('页面数据·错误')).toBe('统计接口 500')
  })

  it('多个接口失败时上报的是**第一条**错误，不把错误堆砌糊在页面上', async () => {
    mocked.stats.mockRejectedValue(new Error('统计接口 500'))
    mocked.reports.mockRejectedValue(new Error('报表接口 500'))
    await renderApp()

    expect(stubField('页面数据·错误')).toBe('统计接口 500')
  })

  it('七个接口全成功时不向上面报任何错误（happy path 也得钉住这条反例）', async () => {
    await renderApp()
    expect(stubField('页面数据·错误')).toBe('无')
  })

  it('只有项目列表为空、其余正常时仍不当成"后端挂了"（空数据 ≠ 连不上）', async () => {
    mocked.projects.mockResolvedValue(listOf<Project>([]))
    await renderApp()

    expect(screen.queryByText('无法连接后端服务')).toBeNull()
    expect(stubField('页面数据·项目')).toBe('无')
  })
})

// --------------------------------------------------------------------------- //
// 4. 后端离线横幅（lib/apiHealth → App 渲染）
// --------------------------------------------------------------------------- //
describe('后端连接中断横幅', () => {
  it('已加载过之后后端掉线：挂出横幅说明原因，并给出重连入口', async () => {
    await renderApp()
    expect(screen.queryByRole('alert')).toBeNull()

    await act(async () => {
      reportApiDown('无法连接后端服务（请确认程序已启动）')
    })

    const banner = screen.getByRole('alert')
    expect(banner.textContent).toContain('与后端连接中断')
    expect(banner.textContent).toContain('无法连接后端服务（请确认程序已启动）')
    // 关键文案：用户得知道"屏幕上的数据可能过期"，否则会把旧数据当成新的
    expect(banner.textContent).toContain('页面上的数据可能不是最新的')
  })

  it('点横幅里的「重试连接」重新拉一遍共享数据', async () => {
    const user = userEvent.setup()
    await renderApp()
    await act(async () => {
      reportApiDown('连接中断')
    })
    const before = callCounts()

    await user.click(screen.getByRole('button', { name: '重试连接' }))

    await waitFor(() => expect(callCounts().projects).toBe(before.projects + 1))
    for (const k of SHARED_KEYS) expect(callCounts()[k]).toBe(before[k] + 1)
  })

  it('后端恢复后横幅消失，旧数据仍在（不是整页重来一次）', async () => {
    await renderApp()
    await act(async () => {
      reportApiDown('连接中断')
    })
    expect(screen.getByRole('alert')).toBeTruthy()

    await act(async () => {
      reportApiUp()
    })

    expect(screen.queryByRole('alert')).toBeNull()
    expect(stubField('页面数据·项目')).toBe('一号基坑、二号基坑')
  })
})

// --------------------------------------------------------------------------- //
// 5. 全局动作：创建任务（Dashboard / ImportData 的 onGenerate）
// --------------------------------------------------------------------------- //
describe('创建生成任务', () => {
  it('一键生成：带当前设置里的运行参数提交，提示已排队并跳到任务详情', async () => {
    const user = userEvent.setup()
    await renderApp()
    const before = callCounts()

    await user.click(screen.getByRole('button', { name: '一键生成报表' }))

    await waitFor(() =>
      expect(mocked.createTask).toHaveBeenCalledWith({
        datasetId: 'd1',
        templateId: 'tpl-1',
        title: '现场数据 报表',
        randomParams: { 监测表1: { NoiseMin: 1, NoiseMax: 2 } },
        rounds: 3,
        exportPdf: true,
        pdfMode: 'dialog',
        recalcMode: 'auto',
        sleepScale: 2,
        macro: '当前宏',
        dailyPath: 'C:/daily.xlsx',
        pdfPath: 'C:/out.pdf',
        pdfAppendDate: false, randomSeed: 0,
      }),
    )
    expect(toastText()).toContain('任务已创建，正在排队…')
    await waitFor(() => expect(window.location.hash).toBe('#/task/k-new'))
    expect(await screen.findByLabelText('任务详情页面')).toBeTruthy()
    expect(stubField('页面数据·任务')).toBe('k-new')
    expect(screen.getByRole('heading', { level: 1, name: '任务详情' })).toBeTruthy()
    // 创建后必须刷新共享数据（任务数、报表数都变了）
    await waitFor(() => expect(callCounts().projects).toBe(before.projects + 1))
  })

  it('导入页显式选的模板优先于 templates[0]（界面说的和实际跑的一致）', async () => {
    const user = userEvent.setup()
    mocked.templates.mockResolvedValue(
      templateList([
        makeTemplate({ id: 'tpl-1', name: '汇总表.xlsm' }),
        makeTemplate({ id: 'tpl-2', name: '二号汇总表.xlsm' }),
      ]),
    )
    await renderPage('#/import', '导入数据页面')

    await user.click(screen.getByRole('button', { name: '按所选模板生成' }))

    await waitFor(() =>
      expect(mocked.createTask).toHaveBeenCalledWith(
        expect.objectContaining({ templateId: 'tpl-from-dropdown' }),
      ),
    )
  })

  it('真 WPS 模式下没有模板：拦住不提交，并说明该把汇总表放哪、去哪一步解决', async () => {
    const user = userEvent.setup()
    mocked.systemInfo.mockResolvedValue(makeSystemInfo({ engine: COM_ENGINE }))
    mocked.templates.mockResolvedValue(templateList([]))
    await renderApp()

    await user.click(screen.getByRole('button', { name: '一键生成报表' }))

    expect(toastText()).toContain(
      '真实 WPS 模式需要先把模板汇总表放进 data/ 目录',
    )
    expect(mocked.createTask).not.toHaveBeenCalled()
    // 兜底路径：直接把人送到能解决问题的页面，而不是丢在原地
    await waitFor(() => expect(window.location.hash).toBe('#/import'))
    expect(await screen.findByLabelText('导入数据页面')).toBeTruthy()
  })

  it('真 WPS 模式下有模板：照常提交（反例：把上一条拦过头就误伤正常用户）', async () => {
    const user = userEvent.setup()
    mocked.systemInfo.mockResolvedValue(makeSystemInfo({ engine: COM_ENGINE }))
    await renderApp()

    await user.click(screen.getByRole('button', { name: '一键生成报表' }))

    await waitFor(() => expect(mocked.createTask).toHaveBeenCalledTimes(1))
  })

  it('沙箱模式没有模板：照样提交（空模板号交后端决定，不在此处拦死）', async () => {
    const user = userEvent.setup()
    mocked.templates.mockResolvedValue(templateList([]))
    await renderApp()

    await user.click(screen.getByRole('button', { name: '一键生成报表' }))

    await waitFor(() => expect(mocked.createTask).toHaveBeenCalledTimes(1))
    expect(mocked.createTask).toHaveBeenCalledWith(expect.objectContaining({ templateId: '' }))
  })

  it('创建失败：如实报错、停在原地，绝不谎报"已排队"', async () => {
    const user = userEvent.setup()
    mocked.createTask.mockRejectedValue(new Error('模板缺宏，无法执行'))
    await renderApp()

    await user.click(screen.getByRole('button', { name: '一键生成报表' }))

    await waitFor(() =>
      expect(toastText()).toContain('模板缺宏，无法执行'),
    )
    expect(toastText()).not.toContain('任务已创建')
    expect(window.location.hash).toBe('#/home')
    expect(screen.getByLabelText('工作台页面')).toBeTruthy()
  })

  it('后端没给运行参数时提交归一后的默认值，不把猜测权交给后端', async () => {
    const user = userEvent.setup()
    mocked.settings.mockResolvedValue({ theme: 'light', lowMotion: false })
    await renderApp()

    await user.click(screen.getByRole('button', { name: '一键生成报表' }))

    await waitFor(() => expect(mocked.createTask).toHaveBeenCalledTimes(1))
    expect(mocked.createTask).toHaveBeenCalledWith(
      expect.objectContaining({
        rounds: 1,
        exportPdf: false,
        pdfMode: 'com',
        recalcMode: 'full',
        sleepScale: 1,
        macro: '一键合并执行',
        dailyPath: null,
        pdfPath: null,
        pdfAppendDate: true, randomSeed: 0,
        randomParams: {},
      }),
    )
  })
})

// --------------------------------------------------------------------------- //
// 5b. 批量生成（ImportData 的 onGenerateMany → App.createMany）
//
// 为什么单列一段：`createMany` 是「绝不假装全部成功」的落点（409 ⇒ 停 + 如实报
// 已受理 N/总），但 §382 之前 importData 的 stub 没接 onGenerateMany ⇒ 这条链在测试里
// **完全够不着**，分支覆盖长期空缺。四个用例逐一钉住它的分支。
// --------------------------------------------------------------------------- //
describe('批量生成（多选批次逐个提交）', () => {
  const ds = (id: string, name: string) =>
    makeDataset({ id, name, status: 'validated' })

  it('全部受理：逐个提交、标题按批次名去扩展名、提示已排队 N 个并跳任务页', async () => {
    const user = userEvent.setup()
    mocked.datasets.mockResolvedValue(listOf([ds('d1', '甲坑.xlsx'), ds('d2', '乙坑.xlsx')]))
    await renderPage('#/import', '导入数据页面')
    const before = callCounts()      // 基准必须取在首屏数据落地**之后**（否则是 0）

    await user.click(screen.getByRole('button', { name: '批量生成（全部批次）' }))

    await waitFor(() => expect(mocked.createTask).toHaveBeenCalledTimes(2))
    expect(mocked.createTask).toHaveBeenNthCalledWith(1, expect.objectContaining({
      datasetId: 'd1', templateId: 'tpl-from-dropdown', title: '甲坑 报表',
    }))
    expect(mocked.createTask).toHaveBeenNthCalledWith(2, expect.objectContaining({
      datasetId: 'd2', title: '乙坑 报表',
    }))
    expect(toastText()).toContain('已提交 2 个报表任务，正在排队…')
    await waitFor(() => expect(window.location.hash).toBe('#/task'))
    // 提交后必须刷新共享数据（任务数变了）—— 与单条生成同一口径
    await waitFor(() => expect(callCounts().datasets).toBe(before.datasets + 1))
  })

  it('遇到 409 就停：不再提交后面的批次，如实报「已受理 1/3」并说明容量限制', async () => {
    const user = userEvent.setup()
    mocked.datasets.mockResolvedValue(
      listOf([ds('d1', '甲.xlsx'), ds('d2', '乙.xlsx'), ds('d3', '丙.xlsx')]))
    mocked.createTask
      .mockResolvedValueOnce(makeTask({ id: 'k1', status: 'queued', progress: 0 }))
      .mockRejectedValueOnce(new ApiError('同时只能执行一个任务', 409))

    await renderPage('#/import', '导入数据页面')
    await user.click(screen.getByRole('button', { name: '批量生成（全部批次）' }))

    // 409 = 本机容量满 ⇒ 后面的批次必然同样被拒 ⇒ 必须停，不能刷一串失败
    await waitFor(() => expect(toastText())
      .toContain('已提交 1/3 个任务'))
    expect(mocked.createTask).toHaveBeenCalledTimes(2)   // d3 没被提交
    const txt = toastText() ?? ''
    expect(txt).toContain('同时只能执行一个任务')
    expect(txt).toContain('真实 WPS 同时只能执行一个任务')
    expect(txt).not.toContain('已提交 3 个报表任务')       // 绝不假装全成功
  })

  it('非 409 的失败不中断：继续尝试后面的批次，最后按已受理数如实汇总', async () => {
    const user = userEvent.setup()
    mocked.datasets.mockResolvedValue(
      listOf([ds('d1', '甲.xlsx'), ds('d2', '乙.xlsx')]))
    mocked.createTask
      .mockRejectedValueOnce(new Error('模板缺宏'))
      .mockResolvedValueOnce(makeTask({ id: 'k2', status: 'queued', progress: 0 }))

    await renderPage('#/import', '导入数据页面')
    await user.click(screen.getByRole('button', { name: '批量生成（全部批次）' }))

    await waitFor(() => expect(mocked.createTask).toHaveBeenCalledTimes(2))
    const txt = toastText() ?? ''
    expect(txt).toContain('已提交 1/2 个任务')
    expect(txt).toContain('模板缺宏')
  })

  it('一个都没受理：报「批量生成失败」并停在原地，不跳任务页', async () => {
    const user = userEvent.setup()
    mocked.datasets.mockResolvedValue(listOf([ds('d1', '甲.xlsx'), ds('d2', '乙.xlsx')]))
    mocked.createTask.mockRejectedValue(new Error('后端炸了'))

    await renderPage('#/import', '导入数据页面')
    const hashBefore = window.location.hash
    await user.click(screen.getByRole('button', { name: '批量生成（全部批次）' }))

    await waitFor(() => expect(toastText())
      .toContain('批量生成失败：后端炸了'))
    expect(window.location.hash).toBe(hashBefore)      // 停在导入页
  })

  it('空选：一个请求都不发（提前返回，不是"发 N 个空请求"）', async () => {
    const user = userEvent.setup()
    await renderPage('#/import', '导入数据页面')
    const hashBefore = window.location.hash
    await user.click(screen.getByRole('button', { name: '批量生成（空选）' }))
    // 给足 tick：若实现漏了 `if (!datasets.length) return`，这里会看到调用或跳转
    await act(async () => { await new Promise((r) => setTimeout(r, 20)) })
    expect(mocked.createTask).not.toHaveBeenCalled()
    expect(window.location.hash).toBe(hashBefore)
  })

  it('真 WPS 模式且没有模板：拦住整批不提交，提示该把汇总表放哪并跳导入页', async () => {
    const user = userEvent.setup()
    mocked.systemInfo.mockResolvedValue(makeSystemInfo({ engine: COM_ENGINE }))
    mocked.templates.mockResolvedValue(templateList([]))
    mocked.datasets.mockResolvedValue(listOf([ds('d1', '甲.xlsx')]))

    await renderPage('#/import', '导入数据页面')
    await user.click(screen.getByRole('button', { name: '批量生成（无模板）' }))

    await waitFor(() => expect(toastText())
      .toContain('真实 WPS 模式需要先把模板汇总表放进 data/ 目录'))
    expect(mocked.createTask).not.toHaveBeenCalled()
    await waitFor(() => expect(window.location.hash).toBe('#/import'))
  })
})

// --------------------------------------------------------------------------- //
// 6. 全局动作：重新执行（TaskDetail 的 onRetry）
// --------------------------------------------------------------------------- //
describe('任务列表批量重跑（C-6）', () => {
  it('逐个新建并复用原模板/数据批次/运行参数', async () => {
    const user = userEvent.setup()
    await renderTask('#/task')
    mocked.createTask.mockClear()

    await user.click(screen.getByRole('button', { name: '批量重跑原任务' }))

    await waitFor(() => expect(mocked.createTask).toHaveBeenCalledTimes(2))
    expect(mocked.createTask).toHaveBeenNthCalledWith(1, expect.objectContaining({
      datasetId: 'd1', title: '十月报表', templateId: 'tpl-original', rounds: 7,
    }))
    expect(mocked.createTask).toHaveBeenNthCalledWith(2, expect.objectContaining({
      datasetId: 'd1', title: '十一月报表', templateId: 'tpl-original', rounds: 7,
    }))
    await waitFor(() => expect(toastText()).toContain('已提交 2 个重跑任务'))
  })

  it('遇 409 停止后续提交并如实报告已受理数量', async () => {
    const user = userEvent.setup()
    mocked.createTask
      .mockResolvedValueOnce(makeTask({ id: 'k-new', status: 'queued', progress: 0 }))
      .mockRejectedValueOnce(new ApiError('同时只能执行一个任务', 409))
    await renderTask('#/task')

    await user.click(screen.getByRole('button', { name: '批量重跑原任务' }))

    await waitFor(() => expect(toastText()).toContain('已提交 1/2 个重跑任务'))
    expect(mocked.createTask).toHaveBeenCalledTimes(2)
    expect(toastText()).toContain('同时只能执行一个任务')
  })
})

describe('重新执行原任务', () => {
  it('复现的是**原任务**的标题/模板/运行参数，而不是当前设置', async () => {
    const user = userEvent.setup()
    await renderTask()

    await user.click(screen.getByRole('button', { name: '重新执行原任务' }))

    await waitFor(() =>
      expect(mocked.createTask).toHaveBeenCalledWith(
        expect.objectContaining({
          datasetId: 'd1',
          title: '十月报表',
          templateId: 'tpl-original',
          rounds: 7,
          exportPdf: false,
          macro: '原任务宏',
          sleepScale: 0.5,
        }),
      ),
    )
  })

  it('重跑同样提示已排队并跳到新任务页', async () => {
    const user = userEvent.setup()
    await renderTask()

    await user.click(screen.getByRole('button', { name: '重新执行原任务' }))

    expect(toastText()).toContain('任务已创建，正在排队…')
    await waitFor(() => expect(window.location.hash).toBe('#/task/k-new'))
  })

  it('仅模板任务重新执行：按原模板/标题/运行参数重放，不误报批次不存在', async () => {
    const user = userEvent.setup()
    await renderTask()

    await user.click(screen.getByRole('button', { name: '重新执行仅模板任务' }))

    await waitFor(() => expect(mocked.createTask).toHaveBeenCalledWith(expect.objectContaining({
      templateId: 'tpl-original', title: '仅汇总表报表', rounds: 7, macro: '原任务宏', sleepScale: 0.5,
    })))
    expect(mocked.createTask.mock.calls[0][0].datasetId).toBeUndefined()
    expect(toastText()).not.toContain('原数据批次已不存在')
  })

  it('重跑某一期任务重新执行：保留 rerunRound / rerunSource 并走模板回放', async () => {
    const user = userEvent.setup()
    await renderTask()

    await user.click(screen.getByRole('button', { name: '重新执行重跑任务' }))

    await waitFor(() => expect(mocked.createTask).toHaveBeenCalledWith(expect.objectContaining({
      templateId: 'tpl-original', title: '重跑第 2 期', rerunRound: 2, rerunSource: 'snap.xlsm',
    })))
  })

  it('既无数据批次也无模板信息：明确说无法重跑，不提交空任务', async () => {
    const user = userEvent.setup()
    await renderTask()

    await user.click(screen.getByRole('button', { name: '重新执行无模板任务' }))

    await waitFor(() => expect(toastText()).toContain('原任务缺少数据批次与模板信息，无法重跑'))
    expect(mocked.createTask).not.toHaveBeenCalled()
  })

  it('原数据批次已删：如实说清并停止，不提交一个必然失败的任务', async () => {
    const user = userEvent.setup()
    mocked.datasets.mockResolvedValue(listOf<Dataset>([]))
    await renderTask()

    await user.click(screen.getByRole('button', { name: '重新执行原任务' }))

    await waitFor(() =>
      expect(toastText()).toContain('原数据批次已不存在，无法重跑'),
    )
    expect(mocked.createTask).not.toHaveBeenCalled()
  })
})

// --------------------------------------------------------------------------- //
// 7. 全局动作：刷新（onChanged）—— 定向 vs 全量 vs 失败兜底
// --------------------------------------------------------------------------- //
describe('页面写操作后的刷新', () => {
  async function renderImport(): Promise<void> {
    await renderPage('#/import', '导入数据页面')
  }

  it('带资源键时只重拉那一个接口，其余数据不重拉', async () => {
    const user = userEvent.setup()
    await renderImport()
    const before = callCounts()

    await user.click(screen.getByRole('button', { name: '保存后仅刷新设置' }))

    await waitFor(() => expect(callCounts().settings).toBe(before.settings + 1))
    expect(callCounts()).toEqual({ ...before, settings: before.settings + 1 })
  })

  it('定向刷新回来的新值要落到页面上（局部合并，不必等下一次全量）', async () => {
    const user = userEvent.setup()
    mocked.settings.mockResolvedValue(makeSettings({ theme: 'light', activeProjectId: 'p1' }))
    await renderImport()
    expect(stubField('页面数据·主题')).toBe('亮色')

    mocked.settings.mockResolvedValue(makeSettings({ theme: 'dark', activeProjectId: 'p1' }))
    await user.click(screen.getByRole('button', { name: '保存后仅刷新设置' }))

    await waitFor(() => expect(stubField('页面数据·主题')).toBe('暗色'))
  })

  it('列表接口定向刷新时拆出 items 下发页面（否则页面收到的是一坨 {items:[...]}）', async () => {
    const user = userEvent.setup()
    await renderImport()
    expect(stubField('页面数据·批次')).toBe('现场数据.xlsx')

    mocked.datasets.mockResolvedValue(listOf([makeDataset({ id: 'd2', name: '十一月数据.xlsx' })]))
    await user.click(screen.getByRole('button', { name: '保存后仅刷新批次' }))

    await waitFor(() => expect(stubField('页面数据·批次')).toBe('十一月数据.xlsx'))
  })

  it('不带资源键 = 全量重拉七个接口', async () => {
    const user = userEvent.setup()
    await renderImport()
    const before = callCounts()

    await user.click(screen.getByRole('button', { name: '保存后全量刷新' }))

    await waitFor(() => expect(callCounts().projects).toBe(before.projects + 1))
    for (const k of SHARED_KEYS) expect(callCounts()[k]).toBe(before[k] + 1)
  })

  it('七个资源键一起传时按键各拉一遍（每个键都要有自己的取数口，不能漏）', async () => {
    const user = userEvent.setup()
    await renderImport()
    const before = callCounts()

    await user.click(screen.getByRole('button', { name: '保存后刷新全部资源' }))

    await waitFor(() => expect(callCounts().projects).toBe(before.projects + 1))
    expect(callCounts()).toEqual(
      Object.fromEntries(SHARED_KEYS.map((k) => [k, before[k] + 1])) as Record<SharedDataKey, number>,
    )
  })

  it('写操作赶在首屏数据到达之前：静默跳过局部合并，数据到达后页面照常', async () => {
    const user = userEvent.setup()
    const slow = deferred<ListResponse<Project>>()
    mocked.projects.mockReturnValueOnce(slow.promise)
    renderAt('#/import')
    await screen.findByLabelText('导入数据页面')

    // 此时共享数据还没到（局部合并拿不到底）—— 不许崩、不许白屏
    await user.click(screen.getByRole('button', { name: '保存后仅刷新设置' }))
    expect(screen.getByLabelText('导入数据页面')).toBeTruthy()

    await act(async () => {
      slow.resolve(listOf([makeProject({ id: 'p7', name: '迟到但完整的项目' })]))
    })
    await waitFor(() => expect(stubField('页面数据·项目')).toBe('迟到但完整的项目'))
    expect(stubField('页面数据·加载中')).toBe('否')
  })

  it('定向刷新失败时兜底全量重拉（绝不静默吞错、也绝不停在旧值上）', async () => {
    const user = userEvent.setup()
    await renderImport()
    const before = callCounts()
    mocked.settings.mockRejectedValueOnce(new Error('settings 502'))

    await user.click(screen.getByRole('button', { name: '保存后仅刷新设置' }))

    await waitFor(() => expect(callCounts().projects).toBe(before.projects + 1))
    // settings 被打了两次：定向刷新一次（失败）+ 兜底全量一次；其余各一次
    for (const k of SHARED_KEYS) {
      expect(callCounts()[k]).toBe(before[k] + (k === 'settings' ? 2 : 1))
    }
    expect(screen.getByLabelText('导入数据页面')).toBeTruthy()
  })

  it('任务页的「刷新」是全量重拉（它没有资源键语义）', async () => {
    const user = userEvent.setup()
    await renderTask()
    const before = callCounts()

    await user.click(screen.getByRole('button', { name: '刷新任务数据' }))

    await waitFor(() => expect(callCounts().projects).toBe(before.projects + 1))
    for (const k of SHARED_KEYS) expect(callCounts()[k]).toBe(before[k] + 1)
  })
})

// --------------------------------------------------------------------------- //
// 8. 路由、底部吸附栏与外壳上下文（App 算好再交给 Shell 的东西）
// --------------------------------------------------------------------------- //
/**
 * toast 文案：2026-12-07 起错误回执走独立的 role=alert（assertive）容器，
 * 普通回执仍走 role=status。断言要同时读两个区域，否则「如实报错」这一族会假红。
 */
function toastText(): string {
  return [...screen.queryAllByRole('status'), ...screen.queryAllByRole('alert')]
    .map((r) => r.textContent ?? '')
    .join(' | ')
}

describe('路由与外壳上下文', () => {
  it.each([
    ['#/home', '工作台', '工作台页面'],
    // 2026-12-07：移动端顶栏标题与侧栏导航同名（此前是「导入数据」，与导航「数据导入」两个名字）。
  ['#/import', '数据导入', '导入数据页面'],
    ['#/system', '设置', '设置页面'],
    ['#/task', '报表任务', '任务详情页面'],
    ['#/task/k-old', '任务详情', '任务详情页面'],
  ])('%s 显示标题「%s」并挂上对应页面', async (hash, title, label) => {
    await renderPage(hash, label)

    expect(screen.getByRole('heading', { level: 1, name: title })).toBeTruthy()
  })

  it('未知路由回落到工作台：不白屏，也不空标题', async () => {
    await renderPage('#/nope', '工作台页面')

    expect(screen.getByRole('heading', { level: 1, name: '工作台' })).toBeTruthy()
  })

  it('任务详情页给返回键，回到任务列表；列表页不给返回键', async () => {
    const user = userEvent.setup()
    await renderTask()
    expect(screen.getByRole('heading', { level: 1, name: '任务详情' })).toBeTruthy()

    await user.click(screen.getByRole('button', { name: '返回' }))

    await waitFor(() => expect(window.location.hash).toBe('#/task'))
    expect(screen.getByRole('heading', { level: 1, name: '报表任务' })).toBeTruthy()
    expect(stubField('页面数据·任务')).toBe('无')
    expect(screen.queryByRole('button', { name: '返回' })).toBeNull()
  })

  it('浏览器前进/后退换页时跟着换（地址栏 → 页面这一段没断层）', async () => {
    await renderPage('#/import', '导入数据页面')

    await gotoHash('#/system')

    await screen.findByLabelText('设置页面')
    expect(screen.getByRole('heading', { level: 1, name: '设置' })).toBeTruthy()
  })

  it('项目上下文取设置里指定的那个项目', async () => {
    mocked.settings.mockResolvedValue(makeSettings({ activeProjectId: 'p2' }))
    await renderApp()

    expect(screen.getByText('二号基坑 · 边坡')).toBeTruthy()
    expect(screen.queryByText('一号基坑 · 基坑')).toBeNull()
  })

  it('设置里的项目已不存在时回落到第一个项目，不留空上下文', async () => {
    mocked.settings.mockResolvedValue(makeSettings({ activeProjectId: 'p-gone' }))
    await renderApp()

    expect(screen.getByText('一号基坑 · 基坑')).toBeTruthy()
    expect(screen.queryByText('二号基坑 · 边坡')).toBeNull()
  })

  it('一个项目都没有时整段隐去，不给用户一句无处解决的提示', async () => {
    mocked.projects.mockResolvedValue(listOf<Project>([]))
    mocked.settings.mockResolvedValue(makeSettings({ activeProjectId: 'p1' }))
    await renderApp()

    expect(screen.queryByText('项目')).toBeNull()
    expect(screen.queryByText(/一号基坑/)).toBeNull()
  })

  it('引擎标记取自 systemInfo.engine，外壳如实显示"直连 · 版本"', async () => {
    mocked.systemInfo.mockResolvedValue(makeSystemInfo({ engine: COM_ENGINE }))
    await renderApp()

    expect(screen.getAllByText('WPS 直连 · 2026.09.1').length).toBeGreaterThan(0)
  })

  it('拿不到引擎信息时一个字都不标（不假装知道；此时也不弹整页错误）', async () => {
    mocked.systemInfo.mockRejectedValue(new Error('系统信息接口 500'))
    await renderApp()

    expect(screen.queryByText(/WPS 直连/)).toBeNull()
    expect(screen.queryByText('沙箱模拟')).toBeNull()
    expect(stubField('页面数据·引擎')).toBe('未知')
    expect(screen.queryByText('无法连接后端服务')).toBeNull()
  })

  it('底部吸附栏只在任务页与导入页出现，工作台挂也不显示', async () => {
    const user = userEvent.setup()
    await renderApp()

    await user.click(screen.getByRole('button', { name: '挂载操作栏' }))

    expect(screen.queryByRole('button', { name: '开始生成报表' })).toBeNull()
    expect(screen.getByLabelText('工作台页面')).toBeTruthy()
  })

  it('导入页挂上操作栏就出现，浏览器后退离开即消失（同一规则，不靠导航回调）', async () => {
    const user = userEvent.setup()
    await renderPage('#/import', '导入数据页面')
    await user.click(screen.getByRole('button', { name: '挂载操作栏' }))
    expect(screen.getByRole('button', { name: '确认生成' })).toBeTruthy()

    // 直接改地址栏（等价于后退）：actionBar 状态仍在，但非任务页/导入页就不挂
    await gotoHash('#/home')

    await screen.findByLabelText('工作台页面')
    expect(screen.queryByRole('button', { name: '确认生成' })).toBeNull()
  })

  it('侧栏导航跳页时顺手撤掉上一页的操作栏（别让旧按钮留在新页）', async () => {
    const user = userEvent.setup()
    await renderPage('#/import', '导入数据页面')
    await user.click(screen.getByRole('button', { name: '挂载操作栏' }))
    expect(screen.getByRole('button', { name: '确认生成' })).toBeTruthy()

    await user.click(screen.getByRole('button', { name: '报表任务' }))

    await waitFor(() => expect(window.location.hash).toBe('#/task'))
    await screen.findByLabelText('任务详情页面')
    expect(screen.queryByRole('button', { name: '确认生成' })).toBeNull()
  })

  it('页面给的 onNavigate 真的改地址栏（刷新/后退仍停在那一页）', async () => {
    const user = userEvent.setup()
    await renderApp()

    await user.click(screen.getByRole('button', { name: '跳转导入页' }))

    await waitFor(() => expect(window.location.hash).toBe('#/import'))
    expect(await screen.findByLabelText('导入数据页面')).toBeTruthy()
  })
})

// --------------------------------------------------------------------------- //
// 9. 全局快捷键 / 命令面板 / 快捷键地图（W1-6）
//
// 这三样东西的接线**只存在于 App**：登记表在 lib/shortcuts.ts，浮层组件各自
// 有独立套件，但"按键 → 打开哪个浮层 → 执行哪条命令 → 跳到哪一页"这条链
// 没有任何单测能覆盖到别处。失败模式全是静默的：按了没反应、跳错页、
// 浮层开着却把导航键漏给了背景页。
// --------------------------------------------------------------------------- //
describe('全局快捷键与命令面板', () => {
  /** 模拟真实按键（走 app 的 document 监听）。 */
  async function press(user: ReturnType<typeof userEvent.setup>, combo: string): Promise<void> {
    await user.keyboard(combo)
  }

  it('Ctrl+K 打开命令面板，再按一次关闭（toggle，不是只能开）', async () => {
    const user = userEvent.setup()
    await renderApp()

    await press(user, '{Control>}k{/Control}')
    expect(screen.getByRole('dialog', { name: '命令面板' })).toBeTruthy()

    await press(user, '{Control>}k{/Control}')
    expect(screen.queryByRole('dialog', { name: '命令面板' })).toBeNull()
  })

  it('? 打开快捷键地图，Esc 关闭', async () => {
    const user = userEvent.setup()
    await renderApp()

    await press(user, '?')
    expect(screen.getByRole('dialog', { name: '键盘快捷键' })).toBeTruthy()

    await press(user, '{Escape}')
    expect(screen.queryByRole('dialog', { name: '键盘快捷键' })).toBeNull()
  })

  it('Alt+1..4 分别跳到四个一级页面', async () => {
    const user = userEvent.setup()
    await renderApp()

    await press(user, '{Alt>}2{/Alt}')
    await waitFor(() => expect(window.location.hash).toBe('#/import'))
    await screen.findByLabelText('导入数据页面')

    await press(user, '{Alt>}3{/Alt}')
    await waitFor(() => expect(window.location.hash).toBe('#/task'))

    await press(user, '{Alt>}4{/Alt}')
    await waitFor(() => expect(window.location.hash).toBe('#/system'))

    await press(user, '{Alt>}1{/Alt}')
    await waitFor(() => expect(window.location.hash).toBe('#/home'))
  })

  it('Alt+D 切到紧凑密度、Alt+T 切换主题（外观类快捷键真的生效）', async () => {
    const user = userEvent.setup()
    // 先把外观钉在「亮色」：否则初始 pref 依赖后端回填的时序，测到的可能是 system
    window.localStorage.setItem('monitor-theme', 'light')
    await renderApp()

    await press(user, '{Alt>}d{/Alt}')
    await waitFor(() => expect(document.documentElement.dataset.density).toBe('compact'))
    expect(window.localStorage.getItem('monitor.density')).toBe('compact')

    await press(user, '{Alt>}t{/Alt}')
    await waitFor(() => expect(document.documentElement.classList.contains('dark')).toBe(true))
  })

  it('浮层打开时不响应导航快捷键（不许一边跳页一边把面板留在屏幕上）', async () => {
    const user = userEvent.setup()
    await renderApp()
    await press(user, '{Control>}k{/Control}')
    expect(screen.getByRole('dialog', { name: '命令面板' })).toBeTruthy()

    await press(user, '{Alt>}2{/Alt}')

    expect(window.location.hash).toBe('#/home')
    expect(screen.getByRole('dialog', { name: '命令面板' })).toBeTruthy()
  })

  it('命令面板里按 ? 打开快捷键地图（底栏那句提示必须是真的）', async () => {
    // 2026-12-07 行为变更（UI 审查）：面板底栏写着「按 ? 查看全部快捷键」，而全局
    // 快捷键的 `?` 会被 isTypingTarget 拦掉（焦点就在输入框里）⇒ 那句提示此前是**死键**。
    // 现在面板自己接这个键：关掉面板、打开快捷键地图。
    const user = userEvent.setup()
    await renderApp()
    await press(user, '{Control>}k{/Control}')
    const box = screen.getByRole('combobox', { name: '搜索命令' }) as HTMLInputElement
    await waitFor(() => expect(document.activeElement).toBe(box))

    await press(user, '?')

    expect(await screen.findByRole('dialog', { name: '键盘快捷键' })).toBeTruthy()
    expect(screen.queryByRole('dialog', { name: '命令面板' })).toBeNull()
    expect(box.value).not.toContain('?')
  })

  it('「去设置」命令真的改地址栏并换页', async () => {
    const user = userEvent.setup()
    await renderApp()
    await press(user, '{Control>}k{/Control}')
    const box = screen.getByRole('combobox', { name: '搜索命令' })
    await waitFor(() => expect(document.activeElement).toBe(box))

    await user.type(box, '去设置')
    await press(user, '{Enter}')

    await waitFor(() => expect(window.location.hash).toBe('#/system'))
    expect(await screen.findByLabelText('设置页面')).toBeTruthy()
    expect(screen.queryByRole('dialog', { name: '命令面板' })).toBeNull()
  })

  it('「打开数据目录」走 api.openFolder 并如实回报路径', async () => {
    const user = userEvent.setup()
    await renderApp()
    await press(user, '{Control>}k{/Control}')
    const box = screen.getByRole('combobox', { name: '搜索命令' })
    await waitFor(() => expect(document.activeElement).toBe(box))

    await user.type(box, '数据目录')
    await press(user, '{Enter}')

    await waitFor(() => expect(mocked.openFolder).toHaveBeenCalledWith('data'))
    await waitFor(() => expect(toastText()).toContain('已打开：C:/data'))
  })

  it('没有可用汇总表时，「仅模板运行」可见但禁用并写明原因', async () => {
    const user = userEvent.setup()
    mocked.templates.mockResolvedValue(templateList([]))
    await renderApp()
    await press(user, '{Control>}k{/Control}')

    const option = screen.getAllByRole('option')
      .find((o) => o.textContent?.includes('直接用汇总表生成'))
    expect(option).toBeTruthy()
    expect(option?.getAttribute('aria-disabled')).toBe('true')
    expect(option?.textContent).toContain('没有可用汇总表')
  })

  it('「仅模板运行」把意图送到工作台，且消费一次后不留残余', async () => {
    const user = userEvent.setup()
    // 从别的页面发起，才能证明命令确实**把人送去了工作台**（而不只是改了状态）
    await renderPage('#/import', '导入数据页面')

    await press(user, '{Control>}k{/Control}')
    const box = screen.getByRole('combobox', { name: '搜索命令' })
    await waitFor(() => expect(document.activeElement).toBe(box))
    await user.type(box, '仅模板')
    await press(user, '{Enter}')

    await waitFor(() => expect(window.location.hash).toBe('#/home'))
    await screen.findByLabelText('工作台页面')
    expect(stubField('页面数据·意图')).toBe('template')

    // 工作台消费后必须清空 —— 否则 App 每次重渲染都会把动作再做一遍
    await user.click(screen.getByRole('button', { name: '消费意图' }))
    expect(stubField('页面数据·意图')).toBe('无')
  })

  it('设置页的「查看快捷键地图」入口能打开地图（App 持有浮层状态）', async () => {
    const user = userEvent.setup()
    await renderPage('#/system', '设置页面')

    await user.click(screen.getByRole('button', { name: '打开快捷键地图（设置页）' }))

    expect(screen.getByRole('dialog', { name: '键盘快捷键' })).toBeTruthy()
  })

  it('地图与命令面板互斥：地图开着按 Ctrl+K 先关地图', async () => {
    const user = userEvent.setup()
    await renderApp()
    await press(user, '?')
    expect(screen.getByRole('dialog', { name: '键盘快捷键' })).toBeTruthy()

    await press(user, '{Control>}k{/Control}')

    expect(screen.queryByRole('dialog', { name: '键盘快捷键' })).toBeNull()
    expect(screen.getByRole('dialog', { name: '命令面板' })).toBeTruthy()
  })
})
// --------------------------------------------------------------------------- //
// 10. 首启引导（W2-1 §4.2）
//
// App 持有一份引导状态并在命令面板开了「重新查看」入口 —— 这两件事只存在于
// 根组件，单独测 OnboardingGuide / CommandPalette 都覆盖不到接线。
// --------------------------------------------------------------------------- //
describe('首启引导的持久化与重新打开', () => {
  it('首次进入工作台显示引导；跳过 → 写入本机标记并立即隐藏', async () => {
    const user = userEvent.setup()
    await renderApp()
    expect(stubField('页面数据·引导')).toBe('显示')

    await user.click(screen.getByRole('button', { name: '关闭引导' }))

    expect(stubField('页面数据·引导')).toBe('隐藏')
    expect(window.localStorage.getItem('monitor.onboarding.dismissed')).toBe('1')
  })

  it('成功创建任务后自动收起引导并写入本机标记（已拿到第一份报表）', async () => {
    const user = userEvent.setup()
    await renderApp()
    expect(stubField('页面数据·引导')).toBe('显示')

    await user.click(screen.getByRole('button', { name: '一键生成报表' }))

    // 创建成功后先跳任务详情；回到工作台时引导已收起且本机标记已写入
    await waitFor(() => expect(window.location.hash.startsWith('#/task/')).toBe(true))
    await gotoHash('#/home')
    await screen.findByLabelText('工作台页面')
    expect(stubField('页面数据·引导')).toBe('隐藏')
    expect(window.localStorage.getItem('monitor.onboarding.dismissed')).toBe('1')
  })

  it('已跳过的用户重新打开应用不再看到引导', async () => {
    window.localStorage.setItem('monitor.onboarding.dismissed', '1')
    await renderApp()
    expect(stubField('页面数据·引导')).toBe('隐藏')
  })

  it('命令面板「重新查看上手引导」清掉标记并把人送回工作台', async () => {
    const user = userEvent.setup()
    window.localStorage.setItem('monitor.onboarding.dismissed', '1')
    await renderPage('#/import', '导入数据页面')

    await user.keyboard('{Control>}k{/Control}')
    await user.click(screen.getByRole('option', { name: /重新查看上手引导/ }))

    await screen.findByLabelText('工作台页面')
    expect(stubField('页面数据·引导')).toBe('显示')
    expect(window.localStorage.getItem('monitor.onboarding.dismissed')).toBeNull()
  })
})

// --------------------------------------------------------------------------- //
// 11. 启动崩溃提示（W2-5）
//
// 接线只在 App：启动扫一次崩溃转储 → 有新记录就挂横幅；忽略按**签名**持久化，
// 出现新崩溃必须重新提示。单独测 CrashNotice 覆盖不到「启动扫描 + 签名忽略」这条链。
// 验收口径（路线图）：注入 crash 文件 ⇒ 提示出现。
// --------------------------------------------------------------------------- //
function makeCrash(over: Partial<CrashReport> = {}): CrashReport {
  return {
    name: 'crash-123.log',
    sizeBytes: 4200,
    modifiedAt: '2026-10-30T01:23:45',
    ...over,
  }
}

/** jsdom 不实现 createObjectURL / 真下载：导出诊断包用的是 blob → a.click() 路径。 */
function stubDownload(): void {
  Object.assign(URL, {
    createObjectURL: vi.fn(() => 'blob:mock'),
    revokeObjectURL: vi.fn(),
  })
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
}

describe('启动崩溃提示（W2-5）', () => {
  const banner = () => screen.queryByRole('alert', { name: '崩溃记录提示' })

  it('有崩溃转储 ⇒ 启动提示出现（注入即提示），且页面照常渲染', async () => {
    const items = [makeCrash()]
    mocked.crashReports.mockResolvedValue({ items })
    await renderApp()

    const el = await screen.findByRole('alert', { name: '崩溃记录提示' })
    expect(el.textContent).toContain('上次运行可能异常退出')
    expect(el.textContent).toContain('1 个崩溃转储')
    expect(el.textContent).toContain('crash-123.log')
    // 反例：提示不该顶掉页面（它是横幅，不是整页错误面板）
    expect(screen.getByLabelText('工作台页面')).toBeTruthy()
    expect(mocked.crashReports).toHaveBeenCalledTimes(1)
  })

  it('没有崩溃 ⇒ 一个字都不提示（happy path 的反例也要钉住）', async () => {
    await renderApp()
    expect(banner()).toBeNull()
  })

  it('忽略 ⇒ 写入本机**签名**并隐藏；同一批重启不再提示', async () => {
    const user = userEvent.setup()
    const items = [makeCrash()]
    mocked.crashReports.mockResolvedValue({ items })
    await renderApp()
    await screen.findByRole('alert', { name: '崩溃记录提示' })

    await user.click(screen.getByRole('button', { name: '忽略' }))

    expect(banner()).toBeNull()
    expect(window.localStorage.getItem('monitor.crash.ack')).toBe(crashSignature(items))
  })

  it('已忽略的同一批崩溃 ⇒ 重新打开应用不再提示', async () => {
    const items = [makeCrash()]
    window.localStorage.setItem('monitor.crash.ack', crashSignature(items))
    mocked.crashReports.mockResolvedValue({ items })
    await renderApp()

    expect(banner()).toBeNull()
  })

  it('忽略后又出现**新**崩溃 ⇒ 提示重新出现（不是"忽略一次就永久哑掉"）', async () => {
    const user = userEvent.setup()
    const old = [makeCrash({ name: 'crash-123.log' })]
    mocked.crashReports.mockResolvedValue({ items: old })
    await renderApp()
    await screen.findByRole('alert', { name: '崩溃记录提示' })
    await user.click(screen.getByRole('button', { name: '忽略' }))
    expect(banner()).toBeNull()

    // 模拟「下一次启动扫到了新转储」：旧签名仍在 localStorage，新签名不同 ⇒ 重新提示
    cleanup()
    mocked.crashReports.mockResolvedValue({ items: [makeCrash({ name: 'crash-999.log' })] })
    renderAt('#/home')

    expect(await screen.findByRole('alert', { name: '崩溃记录提示' })).toBeTruthy()
  })

  it('扫描失败 ⇒ 提示「扫描失败」，绝不装作没有崩溃（禁静默假绿）', async () => {
    mocked.crashReports.mockResolvedValue({ items: [], scanError: 'PermissionError -> [Errno 13]' })
    await renderApp()

    const el = await screen.findByRole('alert', { name: '崩溃记录提示' })
    expect(el.textContent).toContain('崩溃记录扫描失败')
    expect(el.textContent).toContain('PermissionError')
    expect(screen.queryByText('上次运行可能异常退出')).toBeNull()
  })

  it('导出诊断包 ⇒ 触发下载并提示文件名', async () => {
    stubDownload()
    mocked.crashReports.mockResolvedValue({ items: [makeCrash()] })
    mocked.diagnose.mockResolvedValue({
      blob: new Blob(['zip']), filename: '诊断包_20261030_012345.zip',
    })
    const user = userEvent.setup()
    await renderApp()
    await screen.findByRole('alert', { name: '崩溃记录提示' })

    await user.click(screen.getByRole('button', { name: '导出诊断包' }))

    await waitFor(() => expect(mocked.diagnose).toHaveBeenCalledTimes(1))
    await waitFor(() =>
      expect(toastText()).toContain('诊断包已导出：诊断包_20261030_012345.zip'))
  })

  it('导出失败 ⇒ 如实报错，绝不谎报"已导出"', async () => {
    mocked.crashReports.mockResolvedValue({ items: [makeCrash()] })
    mocked.diagnose.mockRejectedValue(new Error('磁盘已满'))
    const user = userEvent.setup()
    await renderApp()
    await screen.findByRole('alert', { name: '崩溃记录提示' })

    await user.click(screen.getByRole('button', { name: '导出诊断包' }))

    await waitFor(() =>
      expect(toastText()).toContain('导出诊断包失败：磁盘已满'))
    expect(toastText()).not.toContain('诊断包已导出')
  })

  it('打开日志文件夹 ⇒ 走 api.openFolder(\'logs\') 并如实回报', async () => {
    mocked.crashReports.mockResolvedValue({ items: [makeCrash()] })
    mocked.openFolder.mockResolvedValue({ opened: 'C:/app/logs' })
    const user = userEvent.setup()
    await renderApp()
    await screen.findByRole('alert', { name: '崩溃记录提示' })

    await user.click(screen.getByRole('button', { name: '打开日志文件夹' }))

    await waitFor(() => expect(mocked.openFolder).toHaveBeenCalledWith('logs'))
    await waitFor(() =>
      expect(toastText()).toContain('已打开：C:/app/logs'))
  })

  it('扫描接口本身失败 ⇒ 静默不弹提示（连接问题由离线横幅统一反馈）', async () => {
    mocked.crashReports.mockRejectedValue(new Error('后端无响应'))
    await renderApp()

    expect(banner()).toBeNull()
    expect(screen.getByLabelText('工作台页面')).toBeTruthy()
  })
})

// --------------------------------------------------------------------------- //
// N. 页面 memo 的引用稳定性（§313）
//
// §312 给五个页面包了 memo，但 useAsync 每次渲染返回**新对象**，而 App 的
// create* 回调依赖整份 shared ⇒ 全局态一变，回调全重建、页面 props 全变，
// memo 形同虚设。这里用「真的触发一次全局态」来量，而不是看代码里有没有 memo。
// --------------------------------------------------------------------------- //
describe('页面 memo 不被全局态打穿（§313）', () => {
  it('离线横幅出现时工作台不重渲染、下发的 onGenerate 引用不变', async () => {
    await renderApp()
    const rendersBefore = memoProbe.dashboardRenders
    const handlerBefore = memoProbe.lastGenerate
    expect(handlerBefore).toBeTruthy() // 探针确实读到过，防空断言

    await act(async () => { reportApiDown('连接中断') })

    // 防恒真：全局态**确实**变了（否则"没重渲染"只是因为什么都没发生）
    expect(screen.getByRole('alert')).toBeTruthy()
    expect(memoProbe.dashboardRenders).toBe(rendersBefore)
    expect(memoProbe.lastGenerate).toBe(handlerBefore)
  })

  it('设置页同样不被全局态打穿（props 稳定的对照组）', async () => {
    await renderPage('#/system', '设置页面')
    const rendersBefore = memoProbe.settingsRenders

    await act(async () => { reportApiDown('连接中断') })

    expect(screen.getByRole('alert')).toBeTruthy()
    expect(memoProbe.settingsRenders).toBe(rendersBefore)
  })
})
