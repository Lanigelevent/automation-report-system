import { useCallback, useMemo } from 'react'
import { useAsync } from './hooks'
import { api } from './lib/api'
import { errorMessage } from './lib/errors'
import type { AppData, SharedDataKey } from './types'

/** App 级共享数据加载与定向重拉（从 App.tsx 抽出，纯搬移）。 */
export function useSharedData() {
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

  return { shared, data, onChangedScoped }
}
