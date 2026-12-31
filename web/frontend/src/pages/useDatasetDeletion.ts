import { useEffect, useRef, useState } from 'react'
import { api } from '../lib/api'
import { errorMessage } from '../lib/errors'
import type { Dataset, SharedDataKey } from '../types'

const UNDO_DELAY_MS = 5000

interface DeleteOpts {
  datasets: Dataset[]
  toast: ReturnType<typeof import('../toast').useToast>
  onChanged: (scope?: SharedDataKey[]) => void
}

/** 导入页的批次删除/撤销/多选状态（2026-12-31 自 ImportData.tsx 抽出，纯搬移）。 */
export function useDatasetDeletion({ datasets, toast, onChanged }: DeleteOpts) {
  /** 删除批次（#2：失败/传错的批次不该永远挂在列表里）。
   *
   * 【W2-2】不再是"点了就抹掉"：后端先排程 5 秒，窗口内 toast 上有「撤销」。
   * 单条也走同一个延迟通道 —— 删除类操作的可恢复性不该取决于删了几条。
   */
  const [pendingDelete, setPendingDelete] = useState<Dataset | null>(null)
  const [batchDeleteOpen, setBatchDeleteOpen] = useState(false)
  const [deleting, setDeleting] = useState(false)
  const undoTimers = useRef<Map<string, number>>(new Map())

  /* ---------- 【W2-2】多选 + 删除撤销窗口 ----------
     删除受理后界面**乐观隐藏**选中的行（即时反馈），窗口结束后再与服务端对账；
     撤销成功则把行放回来。窗口本身在后端（见 app/undo.py），刷新页面不会让
     删除提前发生，也不会让撤销窗口"消失得比提示条更早"。 */
  const [selectMode, setSelectMode] = useState(false)
  const [selectedIds, setSelectedIds] = useState<string[]>([])
  const [hiddenIds, setHiddenIds] = useState<string[]>([])

  // 卸载时清掉对账定时器：它们会 setState / 触发 reload，组件已不在就没有意义。
  useEffect(() => () => {
    for (const h of undoTimers.current.values()) window.clearTimeout(h)
    undoTimers.current.clear()
  }, [])

  // 列表变化时修剪失效选择：删除/重扫后不能让"已选 3 项"里混着已不存在的 id。
  useEffect(() => {
    const alive = new Set(datasets.map((d) => d.id))
    setSelectedIds((prev) => prev.filter((id) => alive.has(id)))
    setHiddenIds((prev) => prev.filter((id) => alive.has(id)))
  }, [datasets])

  /** 撤销：取消后端排程；窗口已过（410）则如实刷新，绝不假装恢复成功。 */
  const undoDelete = async (token: string, ids: string[]) => {
    const handle = undoTimers.current.get(token)
    if (handle !== undefined) {
      window.clearTimeout(handle)
      undoTimers.current.delete(token)
    }
    try {
      await api.cancelBatchDelete(token)
      setHiddenIds((prev) => prev.filter((id) => !ids.includes(id)))
      toast.show(`已撤销删除：${ids.length} 个批次已恢复`, 'ok')
    } catch (err) {
      toast.show(`撤销失败：${errorMessage(err)}`, 'warn')
      setHiddenIds((prev) => prev.filter((id) => !ids.includes(id)))
      onChanged()
    }
  }

  /** 排程删除（单条与批量共用）：受理后立刻隐藏，并用 5 秒 toast 提供撤销。 */
  const scheduleDelete = async (items: Dataset[]) => {
    if (!items.length) return
    setDeleting(true)
    try {
      const res = await api.batchDeleteDatasets(items.map((d) => d.id), UNDO_DELAY_MS)
      const ids = res.ids
      setHiddenIds((prev) => Array.from(new Set([...prev, ...ids])))
      setSelectedIds((prev) => prev.filter((id) => !ids.includes(id)))
      setPendingDelete(null)
      setBatchDeleteOpen(false)
      const skipped = res.skipped?.length ?? 0
      toast.show(
        `已删除 ${ids.length} 个批次${skipped ? `（${skipped} 个不存在，已跳过）` : ''}`
        + ` · ${UNDO_DELAY_MS / 1000} 秒内可撤销`,
        'ok',
        {
          durationMs: UNDO_DELAY_MS,
          action: { label: '撤销', onClick: () => void undoDelete(res.token, ids) },
        },
      )
      // 窗口结束后与服务端对账：此时记录才真正消失，重新拉列表把计数/选择都归位。
      const handle = window.setTimeout(() => {
        undoTimers.current.delete(res.token)
        setHiddenIds((prev) => prev.filter((id) => !ids.includes(id)))
        onChanged()
      }, UNDO_DELAY_MS + 400)
      undoTimers.current.set(res.token, handle)
    } catch (err) {
      toast.show(`删除失败：${errorMessage(err)}`, 'error')
    } finally {
      setDeleting(false)
    }
  }

  const doDelete = async () => {
    if (pendingDelete) await scheduleDelete([pendingDelete])
  }


  return {
    pendingDelete, setPendingDelete, batchDeleteOpen, setBatchDeleteOpen, deleting,
    selectMode, setSelectMode, selectedIds, setSelectedIds, hiddenIds, setHiddenIds,
    undoDelete, scheduleDelete, doDelete,
  }
}
