import {
  Suspense, useCallback, useEffect, useState, useSyncExternalStore,
} from 'react'
import { Shell, type ActionBarConfig } from './components/Shell'
import { Button, Card, StateBlock } from './components/ui'
import { CommandPalette } from './components/CommandPalette'
import { ShortcutMap } from './components/ShortcutMap'
import { CrashNotice } from './components/CrashNotice'
import { navigate, useHashRoute, useIdlePrefetch } from './hooks'
import { useToast } from './toast'
import { api } from './lib/api'
import { apiOffline, subscribeApiHealth } from './lib/apiHealth'
import { getPageError, subscribePageError } from './lib/pageError'
import { errorMessage } from './lib/errors'
import { useGlobalShortcuts } from './lib/shortcuts'
import { useTheme } from './theme'
import {
  MemoDashboard, MemoImportData, MemoPoints, MemoSettings, MemoTaskDetail,
  PAGE_TITLE, PageSkeleton, ROUTE_PREFETCHERS,
} from './appPages'
import { useCrashReports, useOnboardingDismissed } from './appHooks'
import { useSharedData } from './useSharedData'
import { useAppCommands } from './useAppCommands'
import { useTaskActions } from './useTaskActions'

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
  const {
    dismissed: onboardingDismissed, dismiss: dismissOnboarding, restore: restoreOnboarding,
  } = useOnboardingDismissed()

  /* 【W2-5】启动扫描崩溃转储：只读元数据，**不**与首屏七接口绑在一起 ——
     它失败不该拖垮整页，也不该被当成「没有崩溃」（后端用 scanError 区分）。
     只扫一次（启动语义）；注入/清理文件后刷新界面即可看到新状态。 */
  const {
    reports: crashReports, scanError: crashScanError, signature: crashSig,
    dismissed: crashAck, dismiss: dismissCrash,
  } = useCrashReports()

  /** 共享数据一次拉齐，各页共用；单个接口失败不拖垮整页，但要如实回报第一条错误 */
  const { shared, data, onChangedScoped } = useSharedData()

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
    restoreOnboarding()
    go('home')
  }, [go, restoreOnboarding])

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

  const {
    handleDashboardGenerate,
    handleImportGenerate,
    handleImportGenerateMany,
    handleGenerateFromTemplate,
    handleRerunPeriod,
    runSample,
    onRetry,
    rerunMany,
  } = useTaskActions({ data, go, reload: shared.reload, dismissOnboarding, toast })

  const handleOpenShortcuts = useCallback(() => {
    setPaletteOpen(false)
    setShortcutsOpen(true)
  }, [])


  const commands = useAppCommands({
    templates: data.templates, go, askDashboard, openFolder, cycleTheme, density,
    toggleDensity, reopenOnboarding, openShortcuts: handleOpenShortcuts,
  })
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
