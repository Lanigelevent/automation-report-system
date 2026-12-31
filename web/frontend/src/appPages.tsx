import { lazy, memo } from 'react'
import { Dashboard } from './pages/Dashboard'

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

export {
  MemoDashboard,
  MemoImportData,
  MemoPoints,
  MemoSettings,
  MemoTaskDetail,
  PAGE_TITLE,
  PageSkeleton,
  ROUTE_PREFETCHERS,
}
