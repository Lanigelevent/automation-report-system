import {
  lazy, memo, Suspense, useCallback, useEffect, useMemo, useState, useSyncExternalStore,
} from 'react'
import { Shell, type ActionBarConfig } from './components/Shell'
import { Button, Card, StateBlock } from './components/ui'
import { CommandPalette, type PaletteCommand } from './components/CommandPalette'
import { ShortcutMap } from './components/ShortcutMap'
import { CrashNotice, crashSignature } from './components/CrashNotice'
import { Dashboard } from './pages/Dashboard'
import { navigate, useAsync, useHashRoute, useIdlePrefetch } from './hooks'
import { useToast } from './toast'
import { api, ApiError } from './lib/api'
import type { SharedDataKey } from './types'
import { normalizeRunParams } from './lib/runparams'
import { apiOffline, subscribeApiHealth } from './lib/apiHealth'
import { getPageError, subscribePageError } from './lib/pageError'
import type { AppData, CrashReport, Dataset, RunParams, Task } from './types'
import { errorMessage } from './lib/errors'
import { formatShortcut, useGlobalShortcuts } from './lib/shortcuts'
import { useTheme } from './theme'

/* --------------------------------------------------------------------------- */
/* 路由级代码分割（2026-11-13 性能优化）                                            */
/*                                                                              */
/* 四个非落地页按需加载：首屏只需要 Shell + Dashboard + 两个全局浮层，把          */
/* ImportData（导入向导/列映射/参数面板）、TaskDetail（SSE 订阅/时间线/预览）、     */
/* Points（测点表格）、Settings（十余张子卡）从入口 chunk 里拆出去，               */
/* 首屏 JS 的解析/编译量随之下降；切到对应路由时才拉该 chunk（同源本地服务，       */
/* 一次往返，之后命中 HTTP 缓存）。                                               */
/* Dashboard **不**拆：它是默认落地页，首屏反正要渲染它，拆了只会多一次往返。      */
/* 加载期间的占位见 PageSkeleton —— 不白屏，也不假装页面已经好了。                 */
/* --------------------------------------------------------------------------- */
const ImportData = lazy(() =>
  import('./pages/ImportData').then((m) => ({ default: m.ImportData })))
const TaskDetail = lazy(() =>
  import('./pages/TaskDetail').then((m) => ({ default: m.TaskDetail })))
const Points = lazy(() =>
  import('./pages/Points').then((m) => ({ default: m.Points })))
const Settings = lazy(() =>
  import('./pages/Settings').then((m) => ({ default: m.Settings })))

/** 路由 chunk 预取清单：由 useIdlePrefetch 在用户首次交互后的空闲时段逐个加载。 */
const ROUTE_PREFETCHERS: Array<() => Promise<unknown>> = [
  () => import('./pages/ImportData'),
  () => import('./pages/TaskDetail'),
  () => import('./pages/Points'),
  () => import('./pages/Settings'),
]

/**
 * memo 化的页面组件。
 *
 * 为什么值得包：App 持有若干**全局**状态（命令面板开关、崩溃提示、路由意图…），
 * 它们变化时整棵树会重渲染 —— 而页面props（data 已被 useMemo 钉住、各回调经
 * useCallback 稳定）其实没变。包上 memo 后这些全局切换不再惊动页面子树，
 * 测点表格（一页 100 行 × 6 输入框）这类重页面收益最明显。
 */
const MemoDashboard = memo(Dashboard)
const MemoImportData = memo(ImportData)
const MemoTaskDetail = memo(TaskDetail)
const MemoPoints = memo(Points)
const MemoSettings = memo(Settings)

/**
 * 路由 chunk 加载期间的骨架占位。
 *
 * 形状取「页头 + 两块内容卡」的轮廓，与真实页面首屏结构同族：用户看到的是
 * 「页面正在来」，而不是空白或转个不停的全局 spinner。aria-busy 让读屏知道
 * 这一区还在加载；文案同时充当可见提示（不只是给读屏）。
 */
function PageSkeleton() {
  return (
    <div className="flex flex-col gap-6 md:gap-8" aria-busy="true">
      <span className="sr-only">页面加载中…</span>
      <div className="flex flex-col gap-3">
        <div className="skel h-3.5 w-24" />
        <div className="skel h-9 w-72" />
        <div className="skel h-4 w-full max-w-[560px]" />
      </div>
      <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_420px]">
        <div className="skel h-56 w-full" />
        <div className="skel h-56 w-full" />
      </div>
      <div className="skel h-40 w-full" />
    </div>
  )
}

const PAGE_TITLE: Record<string, string> = {
  home: '工作台',
  import: '数据导入',
  task: '报表任务',
  points: '测点参数',
  // 与一级导航的文字必须一致：此前导航叫「设计规范」、用户点进去看到的 H1 却是
  // 「外观与动效」，同一页面两个名字（2026-09-17 审计）。
  system: '设置',
}

/**
 * 【W2-1 §4.2】首启引导的「已跳过」标记。
 *
 * 只存 localStorage：它是**上手辅助**，不属于报表配置，不该进后端 settings schema
 * （与侧栏折叠、密度同一先例，见 Shell.tsx:61）。隐私模式下读写可能抛错 ⇒ 静默降级：
 * 最多是每次打开都能看到引导（不丢数据、不影响任何运行行为）。
 */
const ONBOARDING_KEY = 'monitor.onboarding.dismissed'

function readOnboardingDismissed(): boolean {
  try {
    return window.localStorage.getItem(ONBOARDING_KEY) === '1'
  } catch {
    return false
  }
}

/**
 * 【W2-5】崩溃提示的「已忽略」标记（只存本机，与首启引导同一先例）。
 *
 * 值 = 那一批崩溃的**签名**（见 CrashNotice.crashSignature），**不是**布尔：
 * 用户忽略的是「这一次」，之后再出现**新的**转储必须重新提示。
 * 隐私模式下读写可能抛错 ⇒ 静默降级（最多每次启动都看到提示，不影响任何运行行为）。
 */
const CRASH_ACK_KEY = 'monitor.crash.ack'

function readCrashAck(): string | null {
  try {
    return window.localStorage.getItem(CRASH_ACK_KEY)
  } catch {
    return null
  }
}

export function App() {
  const [route, parts] = useHashRoute()
  const taskId = route === 'task' ? parts[1] : undefined
  const pageTitle = route === 'task' && taskId ? '任务详情' : PAGE_TITLE[route] ?? '工作台'
  const toast = useToast()
  const { cycle: cycleTheme, density, toggleDensity } = useTheme()
  const [actionBar, setActionBar] = useState<ActionBarConfig | null>(null)
  /* 浏览器标签页/历史记录也跟随当前路由，便于多标签与读屏用户辨认页面。 */
  useEffect(() => {
    document.title = `${pageTitle} · 工程监测报表自动化平台`
  }, [pageTitle])
  /* 【W1-6】全局浮层与跨页意图。
     · paletteOpen / shortcutsOpen：命令面板与快捷键地图（互斥，打开一个就关另一个）；
     · dashboardIntent：命令面板把用户送到工作台后要它做什么（聚焦下拉 / 开重跑对话框）。 */
  const [paletteOpen, setPaletteOpen] = useState(false)
  const [shortcutsOpen, setShortcutsOpen] = useState(false)
  const [dashboardIntent, setDashboardIntent] = useState<'template' | 'rerun' | null>(null)
  const anyDialogOpen = paletteOpen || shortcutsOpen
  const clearDashboardIntent = useCallback(() => setDashboardIntent(null), [])

  /* 首次交互后的空闲时段分批预取路由 chunk：首次点击不再同时承担下载 + 解析成本，
     同时不在挂载即预取，避免与首屏数据请求/渲染争抢主线程（见 useIdlePrefetch）。 */
  useIdlePrefetch(ROUTE_PREFETCHERS)

  /* 【W2-1 §4.2】首启引导：状态放在 App 而不是 Dashboard ——
     命令面板要有「重新查看上手引导」，两处必须是同一份状态。 */
  const [onboardingDismissed, setOnboardingDismissed] = useState(readOnboardingDismissed)
  const dismissOnboarding = useCallback(() => {
    setOnboardingDismissed(true)
    try { window.localStorage.setItem(ONBOARDING_KEY, '1') } catch { /* 隐私模式：降级为仅本次隐藏 */ }
  }, [])

  /* 【W2-5】启动扫描崩溃转储：只读元数据，**不**与首屏七接口绑在一起 ——
     它失败不该拖垮整页，也不该被当成「没有崩溃」（后端用 scanError 区分）。
     只扫一次（启动语义）；注入/清理文件后刷新界面即可看到新状态。 */
  const [crashReports, setCrashReports] = useState<CrashReport[]>([])
  const [crashScanError, setCrashScanError] = useState<string | null>(null)
  const [crashAck, setCrashAck] = useState<string | null>(readCrashAck)
  useEffect(() => {
    let alive = true
    api.crashReports()
      .then((r) => {
        if (!alive) return
        setCrashReports(r.items ?? [])
        setCrashScanError(r.scanError ?? null)
      })
      .catch(() => { /* 启动提示非关键路径；连接问题由离线横幅统一反馈，不在这里再弹一次 */ })
    return () => { alive = false }
  }, [])

  /** 当前这批崩溃的签名（无崩溃且无扫描错误时为 null ⇒ 不提示）。 */
  const crashSig = crashReports.length
    ? crashSignature(crashReports)
    : crashScanError ? `!${crashScanError}` : null
  const dismissCrash = useCallback(() => {
    if (!crashSig) return
    setCrashAck(crashSig)
    try { window.localStorage.setItem(CRASH_ACK_KEY, crashSig) } catch { /* 隐私模式：仅本次隐藏 */ }
  }, [crashSig])

  /** 共享数据一次拉齐，各页共用；单个接口失败不拖垮整页，但要如实回报第一条错误 */
  const shared = useAsync(async () => {
    let firstError: string | null = null
    const safe = async <T,>(p: Promise<T>, fallback: T): Promise<T> => {
      try {
        return await p
      } catch (err) {
        firstError = firstError ?? errorMessage(err)
        return fallback
      }
    }
    const [systemInfo, stats, settings, projects, datasets, reports, templates] = await Promise.all([
      safe(api.systemInfo(), null),
      safe(api.stats(), null),
      safe(api.settings(), null),
      safe(api.projects(), { items: [] }),
      safe(api.datasets(), { items: [] }),
      safe(api.reports(), { items: [] }),
      // 汇总表槽位按 FR-01 规则过滤（含「汇总表」，回退「模板」）：
      // 不过这层就会把日报表也扫进来，而 createFrom 取的是 templates[0]，
      // 一旦日报表排在前面就会被当成汇总表送进引擎（数据错位）。
      safe(api.templates('summary'), { items: [], scannedDirs: [], excluded: [] }),
    ])
    return {
      systemInfo,
      stats,
      settings,
      projects: projects.items,
      datasets: datasets.items,
      reports: reports.items,
      templates: templates.items,
      templatesExcluded: templates.excluded ?? [],
      error: firstError as string | null,
    }
  }, [])

  const data: AppData = useMemo(
    () => ({
      systemInfo: shared.data?.systemInfo ?? null,
      engine: shared.data?.systemInfo?.engine ?? null,
      stats: shared.data?.stats ?? null,
      projects: shared.data?.projects ?? [],
      datasets: shared.data?.datasets ?? [],
      reports: shared.data?.reports ?? [],
      templates: shared.data?.templates ?? [],
      templatesExcluded: shared.data?.templatesExcluded ?? [],
      settings: shared.data?.settings ?? null,
      loading: shared.loading,
      error: shared.data?.error ?? shared.error,
    }),
    [shared.data, shared.loading, shared.error],
  )

  /** 定向重拉（2026-10-07 审查 M9）：此前任一写操作都全站重拉 7 个 GET。
   *  页面按实际改动传资源键（如 settings PATCH 后只刷 settings）；不传键 =
   *  全量 reload（保持既有语义）。定向失败兜底全量，绝不静默吞错。 */
  const { reload: reloadAll, setData: patchShared } = shared
  const onChangedScoped = useCallback((scope?: SharedDataKey[]) => {
    if (!scope?.length) {
      reloadAll()
      return
    }
    const fetchers: Record<SharedDataKey, () => Promise<unknown>> = {
      systemInfo: () => api.systemInfo(),
      stats: () => api.stats(),
      settings: () => api.settings(),
      projects: () => api.projects(),
      datasets: () => api.datasets(),
      reports: () => api.reports(),
      templates: () => api.templates('summary'),
    }
    Promise.all(scope.map(async (k) => [k, await fetchers[k]()] as const))
      .then((pairs) => {
        patchShared((prev) => {
          if (!prev) return prev
          const patch: Record<string, unknown> = {}
          for (const [k, v] of pairs) {
            // 列表端点回 {total, items}，bundle 存 items；单对象直接存
            patch[k] = (v !== null && typeof v === 'object' && 'items' in (v as object))
              ? (v as { items: unknown }).items
              : v
          }
          return { ...prev, ...patch }
        })
      })
      .catch(() => reloadAll())
  }, [reloadAll, patchShared])

  const go = useCallback((r: string) => {
    setActionBar(null)
    navigate(r)
  }, [])

  /** 打开本机目录（命令面板 + 崩溃提示用）：后端只认白名单语义键；失败如实报，不假装已打开 */
  const openFolder = useCallback(async (target: 'data' | 'reports' | 'logs') => {
    try {
      const r = await api.openFolder(target)
      toast.show(`已打开：${r.opened}`, 'ok')
    } catch (err) {
      toast.show(`打开失败：${errorMessage(err)}`, 'error')
    }
  }, [toast])

  /**
   * 【W2-5】导出诊断包（崩溃提示的主动作）。
   *
   * 与 StorageCard 的导出同一条「blob → a.click()」路径：失败**必须说出来**
   * （磁盘满/后端异常最容易被当成"点了没反应"）。诊断包已在后端脱敏，可直接发回。
   */
  const exportDiagnose = useCallback(async () => {
    try {
      const { blob, filename } = await api.diagnose()
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = filename
      document.body.appendChild(a)
      a.click()
      a.remove()
      setTimeout(() => URL.revokeObjectURL(url), 10_000)
      toast.show(`诊断包已导出：${filename}`, 'ok')
    } catch (err) {
      toast.show(`导出诊断包失败：${errorMessage(err)}`, 'error')
    }
  }, [toast])

  /** 把用户送到工作台并交代「到了之后做什么」（Dashboard 消费后回调清空） */
  const askDashboard = useCallback((intent: 'template' | 'rerun') => {
    setDashboardIntent(intent)
    go('home')
  }, [go])

  /** 侧栏点某个模板：跳到导入页并把那份模板选中（否则用户点「模板：X」却落在未选 X 的页面） */
  const [importTemplateIntent, setImportTemplateIntent] = useState<string | null>(null)
  const pickTemplate = useCallback((id: string) => {
    setImportTemplateIntent(id)
    go('import')
  }, [go])
  const clearImportTemplateIntent = useCallback(() => setImportTemplateIntent(null), [])

  /** 【W2-1】命令面板「重新查看上手引导」：清掉跳过标记并回到工作台 */
  const reopenOnboarding = useCallback(() => {
    setOnboardingDismissed(false)
    try { window.localStorage.removeItem(ONBOARDING_KEY) } catch { /* 隐私模式：本次仍可看 */ }
    go('home')
  }, [go])

  /**
   * 全局快捷键（W1-6）。处理器按 ShortcutId 收齐 —— 登记表新增一项而这里漏写，
   * tsc 直接报红（这是"键盘地图与实际绑定同源"的一半，另一半是 ShortcutMap 的渲染）。
   *
   * 浮层打开时：只允许 Ctrl+K / ? 继续切换浮层，导航与外观快捷键一律让路
   * （否则用户在命令面板里按 Alt+1 会一边跳页一边把面板留在屏幕上）。
   */
  useGlobalShortcuts({
    'palette.open': () => { setShortcutsOpen(false); setPaletteOpen((v) => !v) },
    'help.open': () => { setPaletteOpen(false); setShortcutsOpen((v) => !v) },
    'nav.home': () => { if (!anyDialogOpen) go('home') },
    'nav.import': () => { if (!anyDialogOpen) go('import') },
    'nav.task': () => { if (!anyDialogOpen) go('task') },
    'nav.system': () => { if (!anyDialogOpen) go('system') },
    'nav.points': () => { if (!anyDialogOpen) go('points') },
    'theme.cycle': () => { if (!anyDialogOpen) cycleTheme() },
    'density.toggle': () => { if (!anyDialogOpen) toggleDensity() },
  })

  /** 命令面板条目：全部走**已有**的回调（不另开一套建任务逻辑，避免两处语义漂移） */
  const commands = useMemo<PaletteCommand[]>(() => {
    const hasTemplate = data.templates.some((t) => t.exists !== false)
    const noTemplate = '没有可用汇总表'
    return [
      { id: 'new-task', label: '新建报表任务', group: '操作', hint: '去数据导入', run: () => go('import') },
      {
        id: 'template-run', label: '直接用汇总表生成', group: '操作',
        hint: '不导入现场数据', keywords: '仅模板运行 模板 汇总表',
        disabled: !hasTemplate, disabledReason: hasTemplate ? undefined : noTemplate,
        run: () => askDashboard('template'),
      },
      {
        id: 'rerun-period', label: '重跑某一期', group: '操作',
        disabled: !hasTemplate, disabledReason: hasTemplate ? undefined : noTemplate,
        run: () => askDashboard('rerun'),
      },
      { id: 'open-data', label: '打开数据目录', group: '本机', run: () => void openFolder('data') },
      { id: 'open-reports', label: '打开 PDF / 报表产物目录', group: '本机', run: () => void openFolder('reports') },
      {
        id: 'theme-cycle', label: '切换外观主题', group: '外观',
        hint: formatShortcut('alt+t'), run: cycleTheme,
      },
      {
        id: 'density-toggle',
        label: density === 'compact' ? '切换为舒适密度' : '切换为紧凑密度',
        group: '外观', hint: formatShortcut('alt+d'), run: toggleDensity,
      },
      { id: 'nav-home', label: '去工作台', group: '导航', hint: formatShortcut('alt+1'), run: () => go('home') },
      { id: 'nav-import', label: '去数据导入', group: '导航', hint: formatShortcut('alt+2'), run: () => go('import') },
      { id: 'nav-task', label: '去报表任务', group: '导航', hint: formatShortcut('alt+3'), run: () => go('task') },
      { id: 'nav-system', label: '去设置', group: '导航', hint: formatShortcut('alt+4'), run: () => go('system') },
      { id: 'nav-points', label: '去测点参数', group: '导航', hint: formatShortcut('alt+5'), run: () => go('points') },
      { id: 'help', label: '查看快捷键地图', group: '帮助', hint: '?', run: () => setShortcutsOpen(true) },
      { id: 'onboarding', label: '重新查看上手引导', group: '帮助', run: reopenOnboarding },
    ]
  }, [data.templates, go, askDashboard, openFolder, cycleTheme, density, toggleDensity, reopenOnboarding])

  /**
   * 运行参数载荷（**单一事实源**）：新建任务与「仅模板」运行共用同一份口径。
   *
   * 取自「设置 → 报表生成参数」（持久化，FR-10）；调用方给了 `runParams` 就用它
   * （「重新执行」必须传 —— 任务记录里写着"重跑能复用"，而此前它取的是**当前设置**：
   * 用户改过参数后再点重跑，跑的其实不是当初那一次）。
   */
  const runParamsPayload = useCallback((override?: Partial<RunParams>) => {
    const rp = normalizeRunParams({ ...(data.settings?.runParams), ...(override) })
    return {
      randomParams: rp.randomParams,
      rounds: rp.rounds,
      exportPdf: rp.exportPdf,
      pdfMode: rp.pdfMode,
      recalcMode: rp.recalcMode,
      sleepScale: rp.sleepScale,
      macro: rp.macro,
      dailyPath: rp.dailyPath,
      pdfPath: rp.pdfPath,
      pdfAppendDate: rp.pdfAppendDate,
      // 维护·诊断：确定性随机种子。漏这一行 = 面板填了也不生效（且 202 + 零提示）
      randomSeed: rp.randomSeed,
    }
  }, [data.settings?.runParams])

  /**
   * 创建生成任务。
   *
   * `templateId` 由调用方**显式传入**：导入页的下拉里用户可能选了别的（或刻意选了
   * 「（未选择）」）。此前一律取 `templates[0]` —— 等于把用户的选择当空气，
   * 而界面还显示着他选的那个，属于"界面说的和实际跑的"不一致。
   * 未传时才回落第一个（工作台的一键生成没有模板下拉，走回落是对的）。
   */
  const createFrom = useCallback(async (dataset: Dataset, opts?: {
    title?: string
    templateId?: string
    /**
     * 沿用这套运行参数（不传则取当前设置）。
     * 「重新执行」必须传 —— 任务记录里写着"重跑能复用"，而此前它取的是**当前设置**：
     * 用户改过参数后再点重跑，跑的其实不是当初那一次（声称与实际不符）。
     */
    runParams?: Partial<RunParams>
  }) => {
    const templateId = opts?.templateId ?? data.templates[0]?.id ?? ''
    if (data.engine?.mode === 'com' && !templateId) {
      toast.show('真实 WPS 模式需要先把模板汇总表放进 data/ 目录', 'warn')
      go('import')
      return
    }
    try {
      const task = await api.createTask({
        datasetId: dataset.id,
        templateId,
        title: opts?.title ?? `${dataset.name.replace(/\.[^.]+$/, '')} 报表`,
        // 运行参数取自「设置 → 报表生成参数」（持久化，FR-10）；
        // 用户在导入页改了参数也会即时写回设置，所以这里拿到的就是他要跑的那套。
        ...runParamsPayload(opts?.runParams),
      })
      toast.show('任务已创建，正在排队…', 'ok')
      dismissOnboarding()
      go(`task/${task.id}`)
      shared.reload()
    } catch (err) {
      toast.show(errorMessage(err), 'error')
    }
    // 【§383 · FE-1】依赖里**不列** `data.settings`：函数体只经 `runParamsPayload`（其自身
    //   依赖 `data.settings?.runParams`）间接读它 ⇒ 已由 `runParamsPayload` 传递。多列一项会让
    //   本 callback 在 settings 的**任何**字段变化时重建（外观/引导偏好也算）⇒ 下游 memo 白失效。
  }, [data.engine, data.templates, dismissOnboarding, go, toast, shared, runParamsPayload])

  /**
   * 【2026-10-23 · U3】「仅模板」运行入口：**不导入现场数据**，直接跑汇总表。
   *
   * 为什么必须有这个入口（真实用户审查 F3 · 上手成本的总闸门）
   * -------------------------------------------------------
   * 手册 §一·二 写的主线是「已有汇总表 + 日报表，只想追加一期数据并出 PDF」，
   * 但**默认交付形态是 WebView2**，而 Web 端此前**唯一的建任务入口挂在数据批次行上**
   * ⇒ 用户即使材料齐备，也必须先上传一个现场数据文件（或点「生成示例数据」）
   * ⇒ 纯流程摩擦，且**不懂电脑的现场人员大概率卡在第一次**。
   *
   * ⚠ `templateId` 由调用方**显式传入**（界面上有下拉）⇒ 不用 `templates[0]`
   * 把用户的选择当空气。
   */
  const createFromTemplate = useCallback(async (templateId: string, opts?: {
    title?: string
    runParams?: Partial<RunParams>
    /** 重新执行原任务时沿用其期次重跑参数 */
    rerunRound?: number
    rerunSource?: string | null
  }) => {
    if (data.engine?.mode === 'com' && !templateId) {
      toast.show('真实 WPS 模式需要先把模板汇总表放进 data/ 目录', 'warn')
      go('import')
      return
    }
    try {
      const task = await api.createTask({
        templateId,
        title: opts?.title ?? '报表 · 汇总表（不导入现场数据）',
        ...runParamsPayload(opts?.runParams),
        ...(opts?.rerunRound ? { rerunRound: opts.rerunRound } : {}),
        ...(opts?.rerunSource ? { rerunSource: opts.rerunSource } : {}),
      })
      toast.show('任务已创建，正在排队…', 'ok')
      dismissOnboarding()
      go(`task/${task.id}`)
      shared.reload()
    } catch (err) {
      toast.show(errorMessage(err), 'error')
    }
  }, [data.engine, dismissOnboarding, go, toast, shared, runParamsPayload])

  /**
   * 【W2-1 §4.2】引导第 ③ 步：生成一份合成示例数据并**立即建任务**。
   *
   * 与导入页的「生成示例数据」不同：那个只造数据、停在页面上供用户检查；
   * 引导要的是「分钟级看到第一份报表」，故数据造好后直接走 `createFrom`。
   * ⚠ 只在**沙箱模式**由引导开放（OnboardingGuide 侧判据）——真实 WPS 下
   * 这会向用户的正式汇总表追加一期，不能当作演练。
   */
  const runSample = useCallback(async () => {
    try {
      const ds = await api.createSampleDataset()
      await createFrom(ds)
    } catch (err) {
      toast.show(`生成示例数据失败：${errorMessage(err)}`, 'error')
    }
  }, [createFrom, toast])

  /**
   * 「重跑某一期」（2026-10-24 · §96）。
   *
   * 语义（与后端 `core/rerun_period.py` 同源，界面不另编一套）：回到**该期之前**的状态，
   * 把该期**及其后续期次**整段重跑（期与期之间是增量依赖链）⇒ 该期之前的数据不变。
   *
   * ⚠ 运行参数取**当前设置**（与「仅模板」运行同一口径）：重跑按当前参数重新抽样，
   * 这正是"重跑"的意义（参数写错了就靠它重来一次）。
   */
  const createRerun = useCallback(async (templateId: string, round: number) => {
    if (!templateId) {
      toast.show('请先选择要重跑的汇总表', 'warn')
      return
    }
    try {
      const task = await api.createTask({
        templateId,
        title: `重跑第 ${round} 期`,
        rerunRound: round,
        ...runParamsPayload(),
      })
      toast.show('重跑任务已创建，正在排队…', 'ok')
      dismissOnboarding()
      go(`task/${task.id}`)
      shared.reload()
    } catch (err) {
      toast.show(errorMessage(err), 'error')
    }
  }, [dismissOnboarding, go, toast, shared, runParamsPayload])

  /**
   * 【W2-2】批量生成报表：把导入页多选的**已校验**批次逐个提交为任务。
   *
   * 为什么逐个 `POST /tasks` 而不是后端批量端点：任务创建闸门本身就是并发红线
   * （真实 WPS 同时只允许一个任务）。逐个提交让"受理了几个"是**逐条真实结果**，
   * 而不是一个笼统的 202；遇到 409（WPS 正忙）立即停 —— 后面再提交也只会继续 409。
   *
   * ⚠ 已知边界（与引擎容量同源，交给 W2-6 的排队/定时执行解决）：真实 WPS 模式下
   * 多选 N 个批次通常只有第 1 个被受理，其余会如实报「未受理」。这里**绝不**
   * 假装全部成功 —— 那会让用户以为报表都在路上。
   */
  const createMany = useCallback(async (datasets: Dataset[], templateId: string) => {
    if (!datasets.length) return
    if (data.engine?.mode === 'com' && !templateId) {
      toast.show('真实 WPS 模式需要先把模板汇总表放进 data/ 目录', 'warn')
      go('import')
      return
    }
    let ok = 0
    let firstErr = ''
    for (const ds of datasets) {
      try {
        await api.createTask({
          datasetId: ds.id,
          templateId,
          title: `${ds.name.replace(/\.[^.]+$/, '')} 报表`,
          ...runParamsPayload(),
        })
        ok += 1
      } catch (err) {
        firstErr = firstErr || errorMessage(err)
        if (err instanceof ApiError && err.status === 409) break
      }
    }
    if (!ok) {
      toast.show(`批量生成失败：${firstErr || '没有任务被受理'}`, 'error')
      return
    }
    if (ok === datasets.length) {
      toast.show(`已提交 ${ok} 个报表任务，正在排队…`, 'ok')
    } else {
      toast.show(
        `已提交 ${ok}/${datasets.length} 个任务；其余未受理：${firstErr || '后端未说明原因'}`
        + '（真实 WPS 同时只能执行一个任务，请等当前任务结束后再生成）', 'warn')
    }
    go('task')
    shared.reload()
  }, [data.engine, go, toast, shared, runParamsPayload])

  /**
   * 【C-6】任务列表批量重跑：为选中的历史任务**各新建一个任务**（保留历史记录与产物）。
   * 逐条 POST /tasks 与 createMany 同口径：409（WPS 忙）立即停止，如实报告已受理数。
   */
  const rerunMany = useCallback(async (tasks: Task[]) => {
    if (!tasks.length) return
    let ok = 0
    let firstErr = ''
    for (const t of tasks) {
      const datasetId = t.datasetId && data.datasets.some((d) => d.id === t.datasetId)
        ? t.datasetId : ''
      const templateId = t.templateId || ''
      if (!datasetId && !templateId) {
        firstErr = firstErr || '原数据批次与模板均已不存在'
        continue
      }
      if (data.engine?.mode === 'com' && !templateId) {
        firstErr = firstErr || '真实 WPS 模式缺少可用模板'
        continue
      }
      try {
        await api.createTask({
          ...(datasetId ? { datasetId } : {}),
          ...(templateId ? { templateId } : {}),
          title: t.title,
          ...runParamsPayload(t.runParams),
        })
        ok += 1
      } catch (err) {
        firstErr = firstErr || errorMessage(err)
        if (err instanceof ApiError && err.status === 409) break
      }
    }
    if (!ok) {
      toast.show(`批量重跑失败：${firstErr || '没有任务被受理'}`, 'error')
      return
    }
    if (ok === tasks.length) {
      toast.show(`已提交 ${ok} 个重跑任务，正在排队…`, 'ok')
    } else {
      toast.show(
        `已提交 ${ok}/${tasks.length} 个重跑任务；其余未受理：${firstErr || '后端未说明原因'}`,
        'warn',
      )
    }
    shared.reload()
  }, [data.datasets, data.engine, runParamsPayload, toast, shared])

  const onRetry = useCallback((task: Task) => {
    // 仅模板 / 重跑某一期的任务没有数据批次（datasetId 为空串）——按原模板回放，
    // 不能走「找数据集」分支，否则会把可重跑的任务误报成“原数据批次已不存在”。
    if (!task.datasetId) {
      if (!task.templateId) {
        toast.show('原任务缺少数据批次与模板信息，无法重跑', 'error')
        return
      }
      const rp = task.runParams as (RunParams & {
        rerunRound?: number; rerunSource?: string | null
      }) | undefined
      void createFromTemplate(task.templateId, {
        title: task.title,
        runParams: rp,
        rerunRound: typeof rp?.rerunRound === 'number' ? rp.rerunRound : undefined,
        rerunSource: rp?.rerunSource ?? null,
      })
      return
    }
    const dataset = data.datasets.find((d) => d.id === task.datasetId)
    if (!dataset) {
      toast.show('原数据批次已不存在，无法重跑', 'error')
      return
    }
    // 重跑沿用**原任务的模板与运行参数**，而不是"当前的模板 / 当前的设置" ——
    // 只有这样「重新执行」才是真正复现那一次；否则改过参数后重跑会跑出不同结果。
    void createFrom(dataset, {
      title: task.title, templateId: task.templateId, runParams: task.runParams,
    })
  }, [data.datasets, createFrom, createFromTemplate, toast])

  /* ---- 传给页面的稳定回调（配合页面 memo：全局状态切换不重渲染页面子树）---- */
  const handleDashboardGenerate = useCallback(
    (d: Dataset) => createFrom(d), [createFrom])
  // 返回 Promise（不再 void）：导入页要按在途态禁用「生成报表」，否则真实 WPS 模式下
  // 连点两下会发两次 POST /tasks（第二次 409），用户却以为排队成功。
  const handleImportGenerate = useCallback(
    (d: Dataset, tid: string) => createFrom(d, { templateId: tid }), [createFrom])
  const handleImportGenerateMany = useCallback(
    (ds: Dataset[], tid: string) => void createMany(ds, tid), [createMany])
  const handleGenerateFromTemplate = useCallback(
    (tid: string) => void createFromTemplate(tid), [createFromTemplate])
  const handleRerunPeriod = useCallback(
    (tid: string, round: number) => void createRerun(tid, round), [createRerun])
  const handleOpenShortcuts = useCallback(() => {
    setPaletteOpen(false)
    setShortcutsOpen(true)
  }, [])

  /**
   * 后端离线态（UAT 缺陷修复 2026-09-18）。
   *
   * 缺陷：原先请求失败只在**初次加载**时体现为 `data.error`；「已加载过、之后刷新/切页时
   * 后端挂掉」这条路完全没有反馈 —— 用户看到「0 个任务 / 还没有任务」，分不清
   * 「没数据」与「连不上」。修法：由 `api.ts` 的统一出口上报成败，这里订阅并挂横幅。
   */
  const offline = useSyncExternalStore(subscribeApiHealth, apiOffline, apiOffline)
  // 页面已经在渲染自己的错误块时不再叠横幅（同一句话 + 两个重试按钮，见 lib/pageError.ts）
  const pageError = useSyncExternalStore(subscribePageError, getPageError, getPageError)

  const backendDown = Boolean(data.error) && !data.loading && data.projects.length === 0

  let page: React.ReactNode
  if (backendDown) {
    page = (
      <Card className="card-flat">
        <StateBlock
          tone="error"
          title="无法连接后端服务"
          detail={`${data.error ?? ''}\n请通过桌面图标重新启动程序（开发环境可运行 web/backend/run.py）`}
          action={<Button variant="primary" onClick={() => shared.reload()}>重试连接</Button>}
        />
      </Card>
    )
  } else if (route === 'import') {
    page = (
      <MemoImportData
        data={data}
        onGenerate={handleImportGenerate}
        onGenerateMany={handleImportGenerateMany}
        onChanged={onChangedScoped}
        onNavigate={go}
        setActionBar={setActionBar}
        templateIntent={importTemplateIntent}
        onIntentHandled={clearImportTemplateIntent}
      />
    )
  } else if (route === 'task') {
    page = (
      <MemoTaskDetail
        taskId={taskId}
        data={data}
        onNavigate={go}
        onChanged={shared.reload}
        onRetry={onRetry}
        onBatchRerun={rerunMany}
        onGenerateFromTemplate={handleGenerateFromTemplate}
        setActionBar={setActionBar}
      />
    )
  } else if (route === 'points') {
    page = <MemoPoints data={data} />
  } else if (route === 'system') {
    page = <MemoSettings data={data} onOpenShortcuts={handleOpenShortcuts}
                         onChanged={onChangedScoped} />
  } else {
    // 2026-10-04 R1 修复 F6：去掉 `void`——Dashboard 需 await onGenerate 才能维持
    // 「已排队」防连点态；void 打断 async 契约使 await 立即通过、busy 形同虚设
    page = <MemoDashboard data={data} onGenerate={handleDashboardGenerate}
                      onGenerateFromTemplate={handleGenerateFromTemplate}
                      onRerunPeriod={handleRerunPeriod}
                      intent={dashboardIntent} onIntentHandled={clearDashboardIntent}
                      showOnboarding={!onboardingDismissed}
                      onDismissOnboarding={dismissOnboarding}
                      onSampleRun={runSample}
                      onNavigate={go} setActionBar={setActionBar} />
  }

  // 非任务页不挂底部吸附栏（工作台与设置页没有「下一步」）
  const shellAction = route === 'task' || route === 'import' ? actionBar : null

  const activeProject = data.projects.find(
    (p) => p.id === (shared.data?.settings?.activeProjectId ?? ''),
  ) ?? data.projects[0] ?? null

  return (
    <>
      <Shell
        route={route}
        onNavigate={go}
        project={activeProject}
        engine={data.engine}
        title={pageTitle}
        onBack={route === 'task' && taskId ? () => go('task') : undefined}
        actionBar={shellAction}
        onOpenPalette={() => setPaletteOpen(true)}
        templates={data.templates}
        onPickTemplate={pickTemplate}
      >
        {offline && !pageError ? (
          <div
            role="alert"
            className="notice notice-danger mb-4 flex flex-wrap items-center gap-x-3 gap-y-2"
          >
            <span className="t-title text-danger">与后端连接中断</span>
            <span className="t-caption">{offline}</span>
            <span className="t-xs text-muted2">页面上的数据可能不是最新的</span>
            <Button
              variant="primary"
              className="ml-auto"
              onClick={() => {
                shared.reload()
              }}
            >
              重试连接
            </Button>
          </div>
        ) : null}
        {crashSig && crashSig !== crashAck ? (
          <CrashNotice
            reports={crashReports}
            scanError={crashScanError}
            onExport={exportDiagnose}
            onOpenLogs={() => openFolder('logs')}
            onDismiss={dismissCrash}
          />
        ) : null}
        {/* 路由 chunk 按需加载：期间显示骨架而非白屏；加载失败由 ErrorBoundary 兜底 */}
        <Suspense fallback={<PageSkeleton />}>{page}</Suspense>
      </Shell>

      {/* 全局浮层（W1-6）：命令面板与快捷键地图互斥；内容都来自同一份回调/登记表 */}
      <CommandPalette
        open={paletteOpen}
        commands={commands}
        onClose={() => setPaletteOpen(false)}
        onOpenShortcuts={handleOpenShortcuts}
      />
      <ShortcutMap open={shortcutsOpen} onClose={() => setShortcutsOpen(false)} />
    </>
  )
}
