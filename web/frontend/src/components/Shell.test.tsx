// Shell 组件行为测试（2026-10-16 补零覆盖 · 429 行语句 0%）
//
// 为什么先补这个文件：Shell 是**全站唯一的导航与布局外壳** —— 一级导航、当前路由
// 指示、移动端底栏与顶栏、侧栏折叠、最近任务/常用模板、引擎标记、外观同步失败横幅
// 都在这里。它改坏了**下面每一个页面都还在**，但用户哪儿也去不了（静默到极致的失效）。
//
// 断言策略（同 Settings / ImportData / Dashboard）：
//   · 只断言**用户可见的后果**：按钮可访问名、aria-current / aria-selected、
//     哪段文字出现或消失、横幅文案、按钮能不能点。不断言内部 state、不做 DOM 快照。
//   · 每条用例都过 mock 的 api 边界：Shell 本体只用 `api.tasks` 与 `api.templates('any')`
//     （SideExtras），另有 ThemeProvider 挂载即调的 `api.settings` / `api.patchSettings`
//     —— 后两者决定外壳顶部那条「外观偏好未能同步」横幅。
//   · 正反成对：展开/折叠、有项目上下文/无上下文、接口成功/失败/挂起、有条目/空列表。
//     只测 happy path 的套件在改坏时常常还是绿的。
//
// 关于 hash 路由：解析本身在 hooks.ts 的 useHashRoute、外壳在 App.tsx，Shell 只消费
// 传进来的 `route` 段。因此这里用**真实 hash** 驱动一个小外壳（HashShell），
// 钉住「地址栏 → 外壳指示」这条链在用户看得到的层面没有断层（含非法路由的回落）。
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { useCallback } from 'react'
import { act, cleanup, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import { ROUTES, Shell } from './Shell'
import type { ActionBarConfig } from './Shell'
import { renderWithProviders, rerenderWithProviders } from '../test/helpers'
import { navigate, useHashRoute } from '../hooks'
import type { EngineInfo, ListResponse, Project, Task, TemplateItem } from '../types'

// --------------------------------------------------------------------------- //
// api mock：按 Shell 的**实际调用面**列全，少一个就会因"网络请求失败"而红 ——
// 那是环境噪声不是缺陷，会让人误以为外壳坏了。
// --------------------------------------------------------------------------- //
vi.mock('../lib/api', () => ({
  api: {
    // SideExtras「最近任务」
    tasks: vi.fn(),
    // SideExtras「常用模板」（Shell 显式传 'any'）
    templates: vi.fn(),
    // ThemeProvider 挂载即调；Shell 渲染它派生的「外观偏好未能同步到后端」横幅
    settings: vi.fn(),
    patchSettings: vi.fn(),
  },
}))

import { api } from '../lib/api'
const mocked = vi.mocked(api)

// --------------------------------------------------------------------------- //
// 夹具：每个类型的必填字段一律补齐（`as X` 强转会触发 TS2352）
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

const COM_ENGINE = makeEngine({
  mode: 'com',
  available: true,
  reason: '已注册 KET.Application',
  registered: ['KET.Application'],
  version: '2026.09.1',
  simulated: false,
})

const SIM_ENGINE = makeEngine()

/** 模拟态徽标的完整悬浮说明（源码里拼出来的那一整句）。 */
const SIM_TIP =
  '沙箱模拟：只演练流程与界面，不驱动 WPS、不写真实汇总表；产物是标注「（模拟）」的占位文件。（未检测到 WPS）'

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

/** Task 有 17 个必填字段；只用到 id/title，但缺一个就会让 tsc 报红。 */
function makeTask(over: Partial<Task> = {}): Task {
  return {
    id: 't-1',
    datasetId: 'd-1',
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

/** TemplateItem 有 7 个必填字段。 */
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

/**
 * api.templates 的返回值不止 items，还有 scannedDirs 与 excluded（后端扫描元数据）。
 * 少了任一个字段 tsc 会判红 —— 补齐而不是强转。
 */
function templateList(items: TemplateItem[]): Awaited<ReturnType<typeof api.templates>> {
  return { items, scannedDirs: ['C:/templates'], excluded: [] }
}

// --------------------------------------------------------------------------- //
// 定位辅助：语义优先，不碰 CSS 类名
// --------------------------------------------------------------------------- //

/** 桌面端左侧一级导航。 */
function sideNav(): HTMLElement {
  return screen.getByRole('navigation', { name: '主导航' })
}

/** 移动端底部标签栏（role=tablist，与 Segmented 同语义但此处只有一个）。 */
function tabBar(): HTMLElement {
  return screen.getByRole('tablist')
}

/** 移动端顶栏：外壳里唯一的 <h1>（页面标题）所在那一行。 */
function mobileBar(): HTMLElement {
  const bar = screen.getByRole('heading', { level: 1 }).parentElement
  if (!bar) throw new Error('移动端顶栏未渲染')
  return bar
}

function currentSideLabels(): string[] {
  return within(sideNav())
    .getAllByRole('button')
    .filter((b) => b.getAttribute('aria-current') === 'page')
    .map((b) => b.getAttribute('aria-label') ?? '')
}

function selectedTabLabels(): string[] {
  return within(tabBar())
    .getAllByRole('tab')
    .filter((t) => t.getAttribute('aria-selected') === 'true')
    .map((t) => t.textContent ?? '')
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

// --------------------------------------------------------------------------- //
// 窄屏模拟：外壳自己用 matchMedia('(max-width: 1279px)') 判断自动折叠，
// setup.ts 的默认桩恒为 matches:false（宽屏）。这里装一个可切换、可派发 change 的真桩。
// --------------------------------------------------------------------------- //
const NAV_NARROW_QUERY = '(max-width: 1279px)'
type ChangeHandler = (e: MediaQueryListEvent) => void
const REAL_MATCH_MEDIA = window.matchMedia

function installMatchMedia(narrow: boolean): { resize: (narrow: boolean) => void } {
  const narrowHandlers = new Set<ChangeHandler>()
  const value = (query: string) =>
    ({
      media: query,
      get matches() {
        return query === NAV_NARROW_QUERY ? narrow : false
      },
      onchange: null,
      addEventListener: (_type: string, fn: ChangeHandler) => {
        if (query === NAV_NARROW_QUERY) narrowHandlers.add(fn)
      },
      removeEventListener: (_type: string, fn: ChangeHandler) => {
        narrowHandlers.delete(fn)
      },
      addListener: (fn: ChangeHandler) => narrowHandlers.add(fn),
      removeListener: (fn: ChangeHandler) => narrowHandlers.delete(fn),
      dispatchEvent: () => false,
    }) as unknown as MediaQueryList

  Object.defineProperty(window, 'matchMedia', {
    writable: true,
    configurable: true,
    value,
  })
  return {
    /** 模拟用户把窗口拖过 1280 断点。 */
    resize(next: boolean) {
      narrow = next
      for (const fn of [...narrowHandlers]) {
        fn({ matches: next, media: NAV_NARROW_QUERY } as MediaQueryListEvent)
      }
    },
  }
}

// --------------------------------------------------------------------------- //
// 渲染外壳
// --------------------------------------------------------------------------- //
interface ShellOpts {
  route?: string
  onNavigate?: (r: string) => void
  project?: Project | null
  engine?: EngineInfo | null
  title?: string
  onBack?: () => void
  actionBar?: ActionBarConfig | null
  /** W1-6：命令面板入口（不传则不渲染） */
  onOpenPalette?: () => void
  /** 「常用模板」的数据源（App 引导数据作 prop 传入，2026-11-13 起 Shell 不再自拉） */
  templates?: TemplateItem[]
}

function renderShell(o: ShellOpts = {}) {
  return renderWithProviders(
    <Shell
      route={o.route ?? 'home'}
      onNavigate={o.onNavigate ?? vi.fn()}
      project={o.project}
      engine={o.engine}
      title={o.title ?? '工作台'}
      onBack={o.onBack}
      actionBar={o.actionBar}
      onOpenPalette={o.onOpenPalette}
      templates={o.templates}
    >
      <p>页面正文</p>
    </Shell>,
  )
}

/** 用真实 hash 路由驱动外壳的小挂件：钉住「地址栏 → 外壳指示」这条链。 */
function HashShell() {
  const [route] = useHashRoute()
  const go = useCallback((r: string) => {
    navigate(r)
  }, [])
  return (
    <Shell route={route} onNavigate={go} title="外壳">
      <p>页面正文</p>
    </Shell>
  )
}

beforeEach(() => {
  vi.clearAllMocks()
  window.localStorage.clear()
  window.location.hash = '#/'
  document.documentElement.classList.remove('dark', 'low-motion')
  installMatchMedia(false)
  mocked.tasks.mockResolvedValue({ items: [] })
  mocked.templates.mockResolvedValue(templateList([]))
  mocked.settings.mockResolvedValue({ theme: 'light', lowMotion: false })
  mocked.patchSettings.mockResolvedValue({ theme: 'light', lowMotion: false })
})

afterEach(async () => {
  // 先让挂起的请求收尾：否则 SideExtras 的 setState 会漏出 act 警告，
  // 还会把更新甩到下一个用例里，制造难以复现的时序抖动。
  await settle()
  cleanup()
  vi.restoreAllMocks()
  window.localStorage.clear()
  window.location.hash = '#/'
  document.documentElement.classList.remove('dark', 'low-motion')
  Object.defineProperty(window, 'matchMedia', {
    writable: true,
    configurable: true,
    value: (q: string) => REAL_MATCH_MEDIA.call(window, q),
  })
})

// --------------------------------------------------------------------------- //
// 1. 一级导航 —— 用户能到达的每个页面都要有一个入口
// --------------------------------------------------------------------------- //
describe('一级导航', () => {
  it('展开态把四个入口都列出来，可访问名与页面标题一致', () => {
    renderShell({ route: 'home' })
    for (const r of ROUTES) {
      expect(within(sideNav()).getByRole('button', { name: r.full })).toBeTruthy()
    }
    expect(within(sideNav()).getByText('监测报表自动化平台')).toBeTruthy()
    // 反例：旧的「设计规范」是给开发者看的组件陈列页，不该再占一级导航的位置
    expect(within(sideNav()).queryByRole('button', { name: '设计规范' })).toBeNull()
  })

  it.each(ROUTES.map((r) => [r.full, r.value] as [string, string]))(
    '点「%s」只请求跳到 %s，不顺手多跳',
    async (full, value) => {
      const onNavigate = vi.fn()
      const user = userEvent.setup()
      renderShell({ route: 'home', onNavigate })

      await user.click(within(sideNav()).getByRole('button', { name: full }))

      expect(onNavigate).toHaveBeenCalledTimes(1)
      expect(onNavigate).toHaveBeenCalledWith(value)
    },
  )

  it('没点导航时不会自己跳页', () => {
    const onNavigate = vi.fn()
    renderShell({ route: 'home', onNavigate })
    expect(onNavigate).not.toHaveBeenCalled()
  })

  it.each(ROUTES.map((r) => [r.label, r.value] as [string, string]))(
    '移动端底栏点「%s」同样跳到 %s',
    async (label, value) => {
      const onNavigate = vi.fn()
      const user = userEvent.setup()
      renderShell({ route: 'home', onNavigate })

      await user.click(within(tabBar()).getByRole('tab', { name: label }))

      expect(onNavigate).toHaveBeenCalledTimes(1)
      expect(onNavigate).toHaveBeenCalledWith(value)
    },
  )

  it('底栏用短名、侧栏用全名，同一目的地两种叫法但指向同一路由', () => {
    renderShell({ route: 'import' })
    const tabs = within(tabBar()).getAllByRole('tab')
    expect(tabs.map((t) => t.textContent)).toEqual(['工作台', '数据', '任务', '测点', '设置'])
    expect(within(sideNav()).getByRole('button', { name: '数据导入' })).toBeTruthy()
  })

  it('展开态每个入口的可见文字与可访问名一致（不许"看到 A、念出来是 B"）', () => {
    renderShell({ route: 'home' })
    for (const r of ROUTES) {
      expect(within(sideNav()).getByRole('button', { name: r.full }).textContent).toBe(r.full)
    }
    // 折叠键同理：可见文案就是它的名字
    expect(within(sideNav()).getByRole('button', { name: '收起侧栏' }).textContent).toBe('收起侧栏')
  })

  it('折叠态入口没有可见文字，但可访问名一个不少（读屏用户照样找得到）', () => {
    installMatchMedia(true)
    renderShell({ route: 'home' })
    for (const r of ROUTES) {
      const btn = within(sideNav()).getByRole('button', { name: r.full })
      expect(btn.textContent).toBe('')
    }
  })
})

// --------------------------------------------------------------------------- //
// 2. 当前路由指示 —— 唯一且准确，否则用户不知道自己在哪
// --------------------------------------------------------------------------- //
describe('当前路由指示', () => {
  it.each(ROUTES.map((r) => [r.full, r.value] as [string, string]))(
    '停在「%s」时，侧栏只有它被标为当前页',
    (full, value) => {
      renderShell({ route: value })
      expect(currentSideLabels()).toEqual([full])
    },
  )

  it('侧栏与底栏指向同一段：列表与详情同属 task 时都停在「任务」', () => {
    renderShell({ route: 'task' })
    expect(currentSideLabels()).toEqual(['报表任务'])
    expect(selectedTabLabels()).toEqual(['任务'])
  })

  it('底栏只有当前标签是选中态，其余三个是可点的未选中态', () => {
    renderShell({ route: 'system' })
    expect(selectedTabLabels()).toEqual(['设置'])
    const unselected = within(tabBar())
      .getAllByRole('tab')
      .filter((t) => t.getAttribute('aria-selected') === 'false')
    expect(unselected).toHaveLength(4)
  })

  it('roving tabindex：只有当前标签能被 Tab 键停留', () => {
    renderShell({ route: 'import' })
    const tabs = within(tabBar()).getAllByRole('tab')
    expect(tabs.map((t) => t.getAttribute('tabindex'))).toEqual(['-1', '0', '-1', '-1', '-1'])
  })

  it('路由切过去后指示跟着走，不粘在上一个页面', () => {
    const onNavigate = vi.fn()
    const { rerender } = renderShell({ route: 'home', onNavigate })
    expect(currentSideLabels()).toEqual(['工作台'])

    rerenderWithProviders(
      rerender,
      <Shell route="system" onNavigate={onNavigate} title="设置">
        <p>页面正文</p>
      </Shell>,
    )

    expect(currentSideLabels()).toEqual(['设置'])
    expect(selectedTabLabels()).toEqual(['设置'])
  })
})

// --------------------------------------------------------------------------- //
// 3. hash 路由（含非法路由的回落）
// --------------------------------------------------------------------------- //
describe('hash 路由', () => {
  it('地址栏 #/task/t-1（列表↔详情同段）时指示停在「任务」段', async () => {
    window.location.hash = '#/task/t-1'
    renderWithProviders(<HashShell />)
    await settle()

    expect(currentSideLabels()).toEqual(['报表任务'])
    expect(selectedTabLabels()).toEqual(['任务'])
  })

  it('空 hash 回落到首个入口（工作台），不会停在空白态', async () => {
    window.location.hash = '#/'
    renderWithProviders(<HashShell />)
    await settle()

    expect(currentSideLabels()).toEqual(['工作台'])
  })

  it('未知路由 #/nope 不误标任何入口，也不白屏', async () => {
    window.location.hash = '#/nope'
    renderWithProviders(<HashShell />)
    await settle()

    // 反例：宁可不标，也不能把用户骗到某个无关页面
    expect(currentSideLabels()).toEqual([])
    expect(selectedTabLabels()).toEqual([])
    expect(screen.getByText('页面正文')).toBeTruthy()
    expect(within(sideNav()).getAllByRole('button').length).toBeGreaterThan(0)
  })

  it('点底栏标签会改写地址栏，让刷新/后退仍停在那一页', async () => {
    const user = userEvent.setup()
    window.location.hash = '#/home'
    renderWithProviders(<HashShell />)
    await settle()

    await user.click(within(tabBar()).getByRole('tab', { name: '数据' }))
    await waitFor(() => expect(window.location.hash).toBe('#/import'))
  })

  it('方向键在底栏循环移动，末项绕回首项', async () => {
    const onNavigate = vi.fn()
    const user = userEvent.setup()
    renderShell({ route: 'system', onNavigate })
    const tabs = within(tabBar()).getAllByRole('tab')

    // 末项按**导航条实际长度**取：本用例守的是「环绕」这个行为，
    // 不是「恰好 4 项」——写死下标会在增加导航项时误报。
    tabs[tabs.length - 1].focus()
    await user.keyboard('{ArrowRight}')
    expect(onNavigate).toHaveBeenLastCalledWith('home')
    await waitFor(() => expect(document.activeElement).toBe(tabs[0]))

    await user.keyboard('{ArrowLeft}')
    expect(onNavigate).toHaveBeenLastCalledWith('system')
  })

  it('无关按键不触发切页（方向键模式不该劫持普通输入）', async () => {
    const onNavigate = vi.fn()
    const user = userEvent.setup()
    renderShell({ route: 'home', onNavigate })
    within(tabBar()).getAllByRole('tab')[0].focus()

    await user.keyboard('{ArrowDown}')
    await user.keyboard('b')

    expect(onNavigate).not.toHaveBeenCalled()
  })
})

// --------------------------------------------------------------------------- //
// 4. 引擎标记（项目红线：沙箱跑的还是真 WPS 跑的，必须无法被误读）
// --------------------------------------------------------------------------- //
describe('引擎标记', () => {
  it('真 WPS 直连如实报「WPS 直连 · 版本」，悬浮说明给出探测原因', () => {
    renderShell({ route: 'home', engine: COM_ENGINE })
    expect(screen.getAllByText('WPS 直连 · 2026.09.1')).toHaveLength(2)
    expect(screen.getAllByTitle('已注册 KET.Application')).toHaveLength(2)
  })

  it('取不到版本时不编版本号，也不留下悬空的「·」', () => {
    renderShell({ route: 'home', engine: makeEngine({ mode: 'com', version: '' }) })
    expect(screen.getAllByText('WPS 直连')).toHaveLength(2)
    expect(screen.queryByText(/·/)).toBeNull()
  })

  it('沙箱态先说人话（产物是占位文件），再附技术原因', () => {
    renderShell({ route: 'home', engine: SIM_ENGINE })
    expect(screen.getAllByText('沙箱模拟')).toHaveLength(2)
    expect(screen.getAllByTitle(SIM_TIP)).toHaveLength(2)
  })

  it('探测原因为空时悬浮说明也不留空括号', () => {
    renderShell({ route: 'home', engine: makeEngine({ reason: '' }) })
    const tip = screen.getAllByTitle(
      '沙箱模拟：只演练流程与界面，不驱动 WPS、不写真实汇总表；产物是标注「（模拟）」的占位文件。',
    )
    expect(tip).toHaveLength(2)
  })

  it('没有引擎信息时一个字都不标（不假装知道）', () => {
    renderShell({ route: 'home', engine: null })
    expect(screen.queryAllByTitle(SIM_TIP)).toHaveLength(0)
    expect(screen.queryByText('沙箱模拟')).toBeNull()
    expect(screen.queryByText(/WPS 直连/)).toBeNull()
  })

  it('移动端顶栏同样有标记 —— 桌面有、手机整缺是不行的', () => {
    renderShell({ route: 'home', engine: SIM_ENGINE })
    expect(within(mobileBar()).getByTitle(SIM_TIP)).toBeTruthy()
    expect(within(mobileBar()).getByText('沙箱模拟')).toBeTruthy()
  })

  it('侧栏折叠成图标栏时引擎标记仍在（贴住主操作，不被挤没）', () => {
    installMatchMedia(true)
    renderShell({ route: 'home', engine: SIM_ENGINE })
    expect(within(sideNav()).getByRole('button', { name: '展开侧栏' })).toBeTruthy()
    // 桌面二级栏 + 移动顶栏各一处，一处都不能少
    expect(screen.getAllByTitle(SIM_TIP)).toHaveLength(2)
  })
})

// --------------------------------------------------------------------------- //
// 5. 项目上下文与全局主操作（二级栏）
// --------------------------------------------------------------------------- //
describe('项目上下文与全局主操作', () => {
  it('有项目上下文时在二级栏说明「项目 · 名称 · 类型」', () => {
    renderShell({ route: 'home', project: makeProject({ name: '二号基坑', kind: '边坡' }) })
    expect(screen.getByText('项目')).toBeTruthy()
    expect(screen.getByText('二号基坑 · 边坡')).toBeTruthy()
  })

  it('没有项目上下文时整段隐去，不给用户一句无处解决的提示', () => {
    renderShell({ route: 'home', project: null })
    expect(screen.queryByText('项目')).toBeNull()
    expect(screen.queryByText(/一号基坑/)).toBeNull()
  })

  it('顶栏主按钮把用户送到数据导入页（2026-12-07 起文案改为「去导入数据」：它只是跳转）', async () => {
    const onNavigate = vi.fn()
    const user = userEvent.setup()
    renderShell({ route: 'home', onNavigate })

    await user.click(screen.getByRole('button', { name: '去导入数据' }))

    expect(onNavigate).toHaveBeenCalledTimes(1)
    expect(onNavigate).toHaveBeenCalledWith('import')
  })

  it('已经在数据导入页时不显示「去导入数据」冗余主按钮（项目上下文与引擎徽标仍保留）', () => {
    renderShell({ route: 'import', engine: SIM_ENGINE })
    expect(screen.queryByRole('button', { name: '去导入数据' })).toBeNull()
    // 反例：顶栏本身仍渲染着，不是整条栏被隐藏
    expect(screen.getAllByTitle(SIM_TIP).length).toBeGreaterThanOrEqual(1)
  })
})

// --------------------------------------------------------------------------- //
// 6. 移动端顶栏与返回
// --------------------------------------------------------------------------- //
describe('移动端顶栏', () => {
  it('把页面标题作为 h1 展示（详情页与列表页能一眼分开）', () => {
    renderShell({ route: 'task', title: '任务详情' })
    expect(screen.getByRole('heading', { level: 1, name: '任务详情' })).toBeTruthy()
  })

  it('不给返回回调时不渲染返回键（列表页不该有个点不动的箭头）', () => {
    renderShell({ route: 'task', title: '报表任务' })
    expect(screen.queryByRole('button', { name: '返回' })).toBeNull()
  })

  it('给了返回回调才出现返回键，点击只走返回、不改路由', async () => {
    const onNavigate = vi.fn()
    const onBack = vi.fn()
    const user = userEvent.setup()
    renderShell({ route: 'task', title: '任务详情', onBack, onNavigate })

    await user.click(screen.getByRole('button', { name: '返回' }))

    expect(onBack).toHaveBeenCalledTimes(1)
    expect(onNavigate).not.toHaveBeenCalled()
  })
})

// --------------------------------------------------------------------------- //
// 7. 底部吸附操作栏
// --------------------------------------------------------------------------- //
describe('底部吸附操作栏', () => {
  it('传入时渲染文案并把点击交给页面', async () => {
    const onClick = vi.fn()
    const user = userEvent.setup()
    renderShell({ route: 'import', actionBar: { label: '开始生成报表', onClick } })

    await user.click(screen.getByRole('button', { name: '开始生成报表' }))

    expect(onClick).toHaveBeenCalledTimes(1)
  })

  it('disabled 时按钮不可点，点下去什么也不发生', async () => {
    const onClick = vi.fn()
    const user = userEvent.setup()
    renderShell({
      route: 'import',
      actionBar: { label: '开始生成报表', onClick, disabled: true },
    })

    const btn = screen.getByRole('button', { name: '开始生成报表' })
    expect(btn).toHaveProperty('disabled', true)
    await user.click(btn)
    expect(onClick).not.toHaveBeenCalled()
  })

  it('quiet 形态同样可点（只是外观不同，不是另一种控件）', async () => {
    const onClick = vi.fn()
    const user = userEvent.setup()
    renderShell({
      route: 'task',
      actionBar: { label: '重新执行', onClick, variant: 'quiet' },
    })

    await user.click(screen.getByRole('button', { name: '重新执行' }))

    expect(onClick).toHaveBeenCalledTimes(1)
  })

  it('没传时不凭空多出一个底部主操作', () => {
    renderShell({ route: 'home', actionBar: null })
    expect(screen.queryByRole('button', { name: '开始生成报表' })).toBeNull()
    expect(screen.queryByRole('button', { name: '重新执行' })).toBeNull()
  })
})

// --------------------------------------------------------------------------- //
// 8. 侧栏折叠：自动适配 + 用户手动偏好（手动必须压过自动）
// --------------------------------------------------------------------------- //
describe('侧栏折叠', () => {
  it('宽屏默认展开：文字标签在、最近任务/常用模板也在', async () => {
    mocked.tasks.mockResolvedValue({ items: [makeTask({ title: '十月报表' })] })
    renderShell({ route: 'home' })
    await settle()

    expect(within(sideNav()).getByRole('button', { name: '收起侧栏' }).getAttribute('aria-expanded')).toBe('true')
    expect(within(sideNav()).getByText('数据导入')).toBeTruthy()
    expect(within(sideNav()).getByRole('group', { name: '最近任务' })).toBeTruthy()
    expect(within(sideNav()).getByRole('group', { name: '常用模板' })).toBeTruthy()
  })

  it('窄屏（<1280）自动收成图标栏：文字与两组清单让位，入口仍全部可点', () => {
    installMatchMedia(true)
    mocked.tasks.mockResolvedValue({ items: [makeTask({ title: '十月报表' })] })
    renderShell({ route: 'home' })

    expect(within(sideNav()).getByRole('button', { name: '展开侧栏' }).getAttribute('aria-expanded')).toBe('false')
    expect(within(sideNav()).queryByText('数据导入')).toBeNull()
    expect(within(sideNav()).queryByRole('group', { name: '最近任务' })).toBeNull()
    expect(within(sideNav()).queryByRole('group', { name: '常用模板' })).toBeNull()
    // 折叠后文字没了，可访问名必须还在（否则读屏用户直接找不到入口）
    for (const r of ROUTES) {
      expect(within(sideNav()).getByRole('button', { name: r.full })).toBeTruthy()
    }
  })

  it('窗口拖窄后自动收起，拖宽后自动展开', async () => {
    const mql = installMatchMedia(false)
    renderShell({ route: 'home' })
    expect(within(sideNav()).getByRole('button', { name: '收起侧栏' })).toBeTruthy()

    await act(async () => {
      mql.resize(true)
    })
    expect(within(sideNav()).getByRole('button', { name: '展开侧栏' })).toBeTruthy()

    await act(async () => {
      mql.resize(false)
    })
    expect(within(sideNav()).getByRole('button', { name: '收起侧栏' })).toBeTruthy()
  })

  it('用户手动收起后，窗口再变窄也不把偏好撤销回去', async () => {
    const mql = installMatchMedia(false)
    const user = userEvent.setup()
    renderShell({ route: 'home' })

    await user.click(within(sideNav()).getByRole('button', { name: '收起侧栏' }))
    expect(within(sideNav()).getByRole('button', { name: '展开侧栏' })).toBeTruthy()

    await act(async () => {
      mql.resize(true)
    })
    expect(within(sideNav()).getByRole('button', { name: '展开侧栏' })).toBeTruthy()
  })

  it('记住的手动偏好压过窗口宽度：选了展开，窄屏也保持展开', () => {
    window.localStorage.setItem('monitor.nav.collapsed', '0')
    installMatchMedia(true)
    renderShell({ route: 'home' })

    expect(within(sideNav()).getByRole('button', { name: '收起侧栏' })).toBeTruthy()
    expect(within(sideNav()).getByText('数据导入')).toBeTruthy()
  })

  it('记住的手动偏好压过窗口宽度：选了折叠，宽屏也保持折叠', () => {
    window.localStorage.setItem('monitor.nav.collapsed', '1')
    renderShell({ route: 'home' })

    expect(within(sideNav()).getByRole('button', { name: '展开侧栏' })).toBeTruthy()
    expect(within(sideNav()).queryByText('数据导入')).toBeNull()
  })

  it('手动折叠来回切换，并把偏好写进本地存储', async () => {
    const user = userEvent.setup()
    renderShell({ route: 'home' })
    // 没有偏好时不写任何东西（保持"自动"这一态）
    expect(window.localStorage.getItem('monitor.nav.collapsed')).toBeNull()

    await user.click(within(sideNav()).getByRole('button', { name: '收起侧栏' }))
    expect(window.localStorage.getItem('monitor.nav.collapsed')).toBe('1')
    expect(within(sideNav()).getByRole('button', { name: '展开侧栏' })).toBeTruthy()
    expect(within(sideNav()).queryByRole('group', { name: '最近任务' })).toBeNull()

    await user.click(within(sideNav()).getByRole('button', { name: '展开侧栏' }))
    expect(window.localStorage.getItem('monitor.nav.collapsed')).toBe('0')
    expect(within(sideNav()).getByRole('group', { name: '最近任务' })).toBeTruthy()
  })

  it('本地存储写不进去（隐私模式）也不影响本次折叠', async () => {
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('denied')
    })
    const user = userEvent.setup()
    renderShell({ route: 'home' })

    await user.click(within(sideNav()).getByRole('button', { name: '收起侧栏' }))

    expect(within(sideNav()).getByRole('button', { name: '展开侧栏' })).toBeTruthy()
  })

  it('本地存储读不出来时静默降级为「自动」，窄屏照样收成图标栏', async () => {
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('denied')
    })
    installMatchMedia(true)
    renderShell({ route: 'home' })

    expect(within(sideNav()).getByRole('button', { name: '展开侧栏' })).toBeTruthy()
    await settle()
  })

  it('折叠态把三段主题组换成单键循环（64px 图标栏塞不下三段）', async () => {
    installMatchMedia(true)
    window.localStorage.setItem('monitor-theme', 'light')
    mocked.patchSettings.mockResolvedValue({ theme: 'dark', lowMotion: false })
    const user = userEvent.setup()
    renderShell({ route: 'home' })

    expect(within(sideNav()).queryByRole('group', { name: '外观主题' })).toBeNull()
    const cycle = within(sideNav()).getByRole('button', { name: /点击切到/ })
    expect(cycle.textContent).toBe('')

    await user.click(cycle)
    await waitFor(() => expect(mocked.patchSettings).toHaveBeenCalledWith({ theme: 'dark' }))
  })
})

// --------------------------------------------------------------------------- //
// 9. 最近任务 / 常用模板（侧栏自带的两组快捷入口）
// --------------------------------------------------------------------------- //
describe('最近任务与常用模板', () => {
  it('只列最近三条任务，第四条不占位', async () => {
    mocked.tasks.mockResolvedValue({
      items: [
        makeTask({ id: 't-1', title: '十月报表' }),
        makeTask({ id: 't-2', title: '九月报表' }),
        makeTask({ id: 't-3', title: '八月报表' }),
        makeTask({ id: 't-4', title: '七月报表' }),
      ],
    })
    renderShell({ route: 'home' })
    await settle()

    const group = within(sideNav()).getByRole('group', { name: '最近任务' })
    expect(within(group).getByRole('button', { name: '最近任务：十月报表' })).toBeTruthy()
    expect(within(group).getByRole('button', { name: '最近任务：九月报表' })).toBeTruthy()
    expect(within(group).getByRole('button', { name: '最近任务：八月报表' })).toBeTruthy()
    expect(within(group).queryByRole('button', { name: '最近任务：七月报表' })).toBeNull()
    expect(within(group).queryByText('暂无任务')).toBeNull()
  })

  it('点最近任务直接进那条任务的详情页', async () => {
    mocked.tasks.mockResolvedValue({
      items: [makeTask({ id: 't-1', title: '十月报表' }), makeTask({ id: 't-2', title: '九月报表' })],
    })
    const onNavigate = vi.fn()
    const user = userEvent.setup()
    renderShell({ route: 'home', onNavigate })
    await settle()

    await user.click(within(sideNav()).getByRole('button', { name: '最近任务：九月报表' }))

    expect(onNavigate).toHaveBeenCalledWith('task/t-2')
  })

  it('没有任务时说「暂无任务」，不留空白', async () => {
    renderShell({ route: 'home' })
    await settle()

    const group = within(sideNav()).getByRole('group', { name: '最近任务' })
    // 空列表（无错误）仍说「暂无任务」—— 只有**读取失败**才显示「读取失败 · 重试」。
    expect(within(group).getByText('暂无任务')).toBeTruthy()
    expect(within(group).queryByRole('button', { name: /读取失败/ })).toBeNull()
    expect(within(group).queryByRole('button', { name: /^最近任务：/ })).toBeNull()
  })

  it('任务接口挂起时给的是"暂无"，侧栏其余部分照常可用', async () => {
    const d = deferred<ListResponse<Task>>()
    mocked.tasks.mockReturnValueOnce(d.promise)
    renderShell({ route: 'home' })

    const group = within(sideNav()).getByRole('group', { name: '最近任务' })
    // 挂起（未返回）不是失败：仍按「暂无任务」占位，等结果回来再换成条目。
    expect(within(group).getByText('暂无任务')).toBeTruthy()
    expect(within(group).queryByRole('button', { name: /读取失败/ })).toBeNull()
    expect(within(sideNav()).getByRole('button', { name: '工作台' })).toBeTruthy()

    await act(async () => {
      d.resolve({ items: [makeTask({ id: 't-9', title: '刚回来的报表' })] })
    })
    await waitFor(() =>
      expect(within(sideNav()).getByRole('button', { name: '最近任务：刚回来的报表' })).toBeTruthy(),
    )
    expect(within(sideNav()).queryByText('暂无任务')).toBeNull()
  })

  it('任务接口失败时侧栏不白屏（其余导航照常可点）', async () => {
    mocked.tasks.mockRejectedValue(new Error('后端无响应'))
    renderShell({ route: 'home' })
    await settle()

    const group = within(sideNav()).getByRole('group', { name: '最近任务' })
    // 2026-12-07 行为变更（UI 审查）：读取失败不再显示「暂无任务」—— 那与"真的没有
    // 任务"无法区分，后端抖动时用户会以为历史丢了。现在显示可点的「读取失败 · 重试」。
    expect(within(group).getByRole('button', { name: /读取失败/ })).toBeTruthy()
    expect(within(group).queryByText('暂无任务')).toBeNull()
    for (const r of ROUTES) {
      expect(within(sideNav()).getByRole('button', { name: r.full })).toBeTruthy()
    }
    expect(within(sideNav()).getByRole('button', { name: '收起侧栏' })).toBeTruthy()
  })

  it('模板只列真实存在的文件，缺失的模板不上架', async () => {
    // 2026-11-13 起模板由 App 的引导数据作 prop 传入（Shell 不再自拉 templates('any')），
    // 「只上架真实存在的文件」这条过滤仍由 SideExtras 负责，故照原样断言。
    renderShell({
      route: 'home',
      templates: [
        makeTemplate({ id: 'k1', name: '汇总表.xlsm', exists: true }),
        makeTemplate({ id: 'k2', name: '已删除的表.xlsm', exists: false }),
      ],
    })
    await settle()

    const group = within(sideNav()).getByRole('group', { name: '常用模板' })
    expect(within(group).getByRole('button', { name: '模板：汇总表.xlsm' })).toBeTruthy()
    expect(within(group).queryByRole('button', { name: '模板：已删除的表.xlsm' })).toBeNull()
    expect(within(group).queryByText('暂无模板')).toBeNull()
  })

  it('模板全部缺失时说「暂无模板」，不把坏文件当可选项端上', async () => {
    renderShell({ route: 'home', templates: [makeTemplate({ exists: false })] })
    await settle()

    const group = within(sideNav()).getByRole('group', { name: '常用模板' })
    expect(within(group).getByText('暂无模板')).toBeTruthy()
    expect(within(group).queryByRole('button', { name: /^模板：/ })).toBeNull()
  })

  it('App 引导数据还没到位（不传 templates）时侧栏不白屏', async () => {
    // 取代原先的「模板接口失败时侧栏不白屏」：模板改 prop 后它没有自己的失败路径了，
    // 真实世界对应的场面是「首屏七个 GET 还没回来」——那一幕同样不能白屏。
    renderShell({ route: 'home' })
    await settle()

    const group = within(sideNav()).getByRole('group', { name: '常用模板' })
    expect(within(group).getByText('暂无模板')).toBeTruthy()
    expect(within(sideNav()).getByRole('button', { name: '设置' })).toBeTruthy()
  })

  it('点常用模板去数据导入页选表，而不是直接开跑', async () => {
    const onNavigate = vi.fn()
    const user = userEvent.setup()
    renderShell({
      route: 'home', onNavigate,
      templates: [makeTemplate({ id: 'k1', name: '汇总表.xlsm' })],
    })
    await settle()

    await user.click(within(sideNav()).getByRole('button', { name: '模板：汇总表.xlsm' }))

    expect(onNavigate).toHaveBeenCalledWith('import')
  })

  it('模板不再由 Shell 自拉（2026-11-13 收口：与 App 引导同源，消灭重复往返）', async () => {
    renderShell({ route: 'home', templates: [makeTemplate({ id: 'k1', name: '汇总表.xlsm' })] })
    await settle()

    // 清单内容来自 prop，而模板接口一次都不该被 Shell 调用
    expect(within(sideNav()).getByRole('button', { name: '模板：汇总表.xlsm' })).toBeTruthy()
    expect(mocked.templates).not.toHaveBeenCalled()
  })
})

// --------------------------------------------------------------------------- //
// 10. 全局横幅：外观偏好同步失败
// --------------------------------------------------------------------------- //
describe('外观同步失败横幅', () => {
  it('后端正常时不显示任何横幅', async () => {
    renderShell({ route: 'home' })
    await settle()
    expect(screen.queryByText(/外观偏好未能同步到后端/)).toBeNull()
  })

  it('拉设置失败时如实说明"本地设置仍然生效"，而不是让用户以为界面坏了', async () => {
    mocked.settings.mockRejectedValue(new Error('后端无响应'))
    renderShell({ route: 'home' })
    await settle()

    expect(
      screen.getByText('外观偏好未能同步到后端（后端无响应）；本地设置仍然生效。'),
    ).toBeTruthy()
    // 反例：横幅是降级提示，不是阻断 —— 正文照常渲染
    expect(screen.getByText('页面正文')).toBeTruthy()
  })

  it('改外观并写回成功后横幅消失（用户知道自己已经补上了）', async () => {
    mocked.settings.mockRejectedValue(new Error('后端无响应'))
    mocked.patchSettings.mockResolvedValue({ theme: 'dark', lowMotion: false })
    window.localStorage.setItem('monitor-theme', 'light')
    const user = userEvent.setup()
    renderShell({ route: 'home' })
    await settle()
    expect(screen.queryByText(/外观偏好未能同步到后端/)).not.toBeNull()

    await user.click(within(sideNav()).getByRole('button', { name: '暗色' }))

    await waitFor(() => expect(mocked.patchSettings).toHaveBeenCalledWith({ theme: 'dark' }))
    await waitFor(() => expect(screen.queryByText(/外观偏好未能同步到后端/)).toBeNull())
  })

  it('写回也失败时横幅换成新的失败原因，不假装已经生效', async () => {
    mocked.settings.mockRejectedValue(new Error('后端无响应'))
    mocked.patchSettings.mockRejectedValue(new Error('config 目录只读'))
    window.localStorage.setItem('monitor-theme', 'light')
    const user = userEvent.setup()
    renderShell({ route: 'home' })
    await settle()

    await user.click(within(sideNav()).getByRole('button', { name: '暗色' }))

    await waitFor(() =>
      expect(
        screen.getByText('外观偏好未能同步到后端（config 目录只读）；本地设置仍然生效。'),
      ).toBeTruthy(),
    )
    expect(screen.queryByText('外观偏好未能同步到后端（后端无响应）；本地设置仍然生效。')).toBeNull()
  })
})

// --------------------------------------------------------------------------- //
// 11. 外壳自带的全局控件：主题切换
// --------------------------------------------------------------------------- //
describe('侧栏主题控件', () => {
  it('展开态给出三种外观，点中哪档就写哪档到后端并立刻生效', async () => {
    window.localStorage.setItem('monitor-theme', 'light')
    mocked.patchSettings.mockResolvedValue({ theme: 'dark', lowMotion: false })
    const user = userEvent.setup()
    renderShell({ route: 'home' })

    const group = within(sideNav()).getByRole('group', { name: '外观主题' })
    for (const label of ['跟随系统', '亮色', '暗色']) {
      expect(within(group).getByRole('button', { name: label })).toBeTruthy()
    }
    expect(document.documentElement.classList.contains('dark')).toBe(false)

    await user.click(within(group).getByRole('button', { name: '暗色' }))

    await waitFor(() => expect(mocked.patchSettings).toHaveBeenCalledWith({ theme: 'dark' }))
    expect(document.documentElement.classList.contains('dark')).toBe(true)
  })

  it('移动端顶栏不再重复放置主题控件，外观统一由设置页修改', () => {
    renderShell({ route: 'home', onOpenPalette: vi.fn() })

    expect(within(mobileBar()).queryByRole('group', { name: '外观主题' })).toBeNull()
    expect(within(mobileBar()).queryByRole('button', { name: '暗色' })).toBeNull()
    expect(within(mobileBar()).getByRole('button', { name: '打开命令面板' })).toBeTruthy()
  })

  it('静态头像只是标识，不假装能点', () => {
    renderShell({ route: 'home' })
    // iOS 式移动端顶栏做减法：头像只保留在桌面侧栏，移动端不再重复占位。
    expect(screen.getAllByRole('img', { name: '用户头像（静态标识）' })).toHaveLength(1)
  })
})

// --------------------------------------------------------------------------- //
// 命令面板入口（W1-6）—— 快捷键是"知道才用得上"的功能，必须有可见入口
// --------------------------------------------------------------------------- //
describe('命令面板入口', () => {
  it('不传回调时不渲染入口（嵌入场景不给一个点不动的按钮）', () => {
    renderShell({ route: 'home' })
    expect(screen.queryByRole('button', { name: '打开命令面板' })).toBeNull()
  })

  it('传了就渲染：桌面侧栏与移动顶栏各一处，点击只叫一次', async () => {
    const onOpenPalette = vi.fn()
    const user = userEvent.setup()
    renderShell({ route: 'home', onOpenPalette })

    const entries = screen.getAllByRole('button', { name: /打开命令面板/ })
    // 手机没有侧栏，入口只能在顶栏 —— 桌面有、手机整缺是不行的
    expect(entries).toHaveLength(2)
    await user.click(entries[0])
    expect(onOpenPalette).toHaveBeenCalledTimes(1)
  })

  it('侧栏折叠成图标栏时入口仍在（没有可见文字，但可访问名不变）', () => {
    installMatchMedia(true)
    renderShell({ route: 'home', onOpenPalette: vi.fn() })

    expect(within(sideNav()).getByRole('button', { name: /打开命令面板/ }).textContent).toBe('')
    expect(screen.getAllByRole('button', { name: /打开命令面板/ })).toHaveLength(2)
  })
})

// --------------------------------------------------------------------------- //
// 跳转到主要内容 / 折叠态不拉取最近任务（2026-12-16）
// --------------------------------------------------------------------------- //
describe('跳过导航与请求节流', () => {
  it('「跳到主要内容」可键盘聚焦，激活后把焦点交给 main 且不改 hash 路由', async () => {
    const user = userEvent.setup()
    renderShell({ route: 'home' })

    const skip = screen.getByRole('link', { name: '跳到主要内容' })
    expect(skip.getAttribute('href')).toBe('#main-content')
    await user.click(skip)

    const main = document.getElementById('main-content')
    expect(main?.tagName).toBe('MAIN')
    expect(main?.getAttribute('tabindex')).toBe('-1')
    expect(document.activeElement).toBe(main)
    expect(window.location.hash, '普通锚点不得改写 hash 路由').toBe('#/')
  })

  it('侧栏窄屏折叠时不请求 /tasks（每次切页省掉一次无用往返）', async () => {
    installMatchMedia(true)
    renderShell({ route: 'home' })
    await settle()
    expect(within(sideNav()).getByRole('button', { name: '展开侧栏' })).toBeTruthy()
    expect(mocked.tasks).not.toHaveBeenCalled()
  })

  it('路由或页面标题变化时把内容区滚回顶部', () => {
    const r = renderShell({ route: 'home', title: '工作台' })
    const main = document.getElementById('main-content') as HTMLElement
    const scrollTo = vi.fn()
    Object.defineProperty(main, 'scrollTo', { value: scrollTo, writable: true, configurable: true })

    rerenderWithProviders(r.rerender,
      <Shell route="system" onNavigate={vi.fn()} title="设置">
        <p>页面正文</p>
      </Shell>)

    expect(scrollTo).toHaveBeenCalledWith(0, 0)
  })
})
