import { useMemo } from 'react'
import type { PaletteCommand } from './components/CommandPalette'
import { formatShortcut } from './lib/shortcuts'
import type { AppData } from './types'

export interface AppCommandsDeps {
  templates: AppData['templates']
  go: (route: string) => void
  askDashboard: (intent: 'template' | 'rerun') => void
  openFolder: (target: 'data' | 'reports' | 'logs') => void
  cycleTheme: () => void
  density: string
  toggleDensity: () => void
  reopenOnboarding: () => void
  openShortcuts: () => void
}

/** 命令面板条目装配（2026-12-30 自 App.tsx 抽出，纯搬移；依赖 memo 保持稳定）。 */
export function useAppCommands({
  templates, go, askDashboard, openFolder, cycleTheme, density, toggleDensity,
  reopenOnboarding, openShortcuts,
}: AppCommandsDeps) {
  /** 命令面板条目：全部走**已有**的回调（不另开一套建任务逻辑，避免两处语义漂移） */
  const commands = useMemo<PaletteCommand[]>(() => {
    const hasTemplate = templates.some((t) => t.exists !== false)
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
      { id: 'help', label: '查看快捷键地图', group: '帮助', hint: '?', run: () => openShortcuts() },
      { id: 'onboarding', label: '重新查看上手引导', group: '帮助', run: reopenOnboarding },
    ]
  }, [templates, go, askDashboard, openFolder, cycleTheme, density, toggleDensity, reopenOnboarding, openShortcuts])

  return commands
}
