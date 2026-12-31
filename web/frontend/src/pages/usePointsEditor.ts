import {
  useCallback, useEffect, useMemo, useRef, useState,
  type KeyboardEvent as ReactKeyboardEvent,
} from 'react'
import { api } from '../lib/api'
import { registerNavGuard } from '../hooks'
import { errorMessage } from '../lib/errors'
import {
  FIELDS, bulkFill, clearPoint, filterPoints, fmt,
  nextTabIndex, pageSlice, parseField, rowKey, withEdit,
  type EditMap, type Field,
} from './pointsLogic'
import type { AppData, PointGroupItem, PointsPayload } from '../types'

type ToastCtx = ReturnType<typeof import('../toast').useToast>

type BulkDraft = Partial<Record<Field, number | null>>

/** 测点参数页的数据加载/编辑/保存状态机（2026-12-31 自 Points.tsx 抽出，纯搬移）。 */
export function usePointsEditor(data: AppData, show: ToastCtx['show']) {
  const [tplId, setTplId] = useState<string>('')
  const [payload, setPayload] = useState<PointsPayload | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [tab, setTab] = useState(0)
  const [edits, setEdits] = useState<EditMap>({})
  const [saving, setSaving] = useState(false)
  const [query, setQuery] = useState('')
  const [onlyConfigured, setOnlyConfigured] = useState(false)
  const [bulk, setBulk] = useState<BulkDraft>({})
  // 批量行的**输入草稿**：与数据行同理（见 PointRow 的 drafts），输入过程不能被
  // 解析结果回写 —— 否则敲 `-` 立刻被清空、敲 `1.5` 变成 `15`（parseField 对
  // `'-'`/`'1.'` 判为无效/截断，fmt(null) 又把框清空）。失焦或回车才提交。
  const [bulkDraft, setBulkDraft] = useState<Record<string, string>>({})
  const [expanded, setExpanded] = useState<Record<string, boolean>>({})
  /** 分页：真实模板 364 测点 × 4 输入框，全量渲染会拖慢首屏；默认每页 100。 */
  const [page, setPage] = useState(0)
  const [pageSize, setPageSize] = useState(100)
  /** 输入中间态：`-` / `0.` 这类串还不能进 edits，但必须留在输入框里让用户继续打完。 */
  const [drafts, setDrafts] = useState<Record<string, string>>({})
  /** 请求序号：切模板时旧响应不得覆盖新结果。 */
  const seq = useRef(0)

  const effectiveTplId = tplId || data.templates[0]?.id || ''
  const templateName = data.templates.find((t) => t.id === effectiveTplId)?.name || '汇总表'

  /** 有未保存改动时，任何会清空草稿的动作都要先问一次（不静默丢数据）。 */
  const discardOk = (what: string): boolean =>
    !Object.keys(edits).length
    || window.confirm(`还有未保存的测点改动，${what}会丢弃它们。确定继续吗？`)

  const load = useCallback(async (id: string, keepTab = false) => {
    const mine = ++seq.current
    if (!id) {
      setPayload(null)
      setLoading(false)
      return
    }
    setLoading(true)
    setError(null)
    try {
      const p = await api.getTemplatePoints(id)
      if (mine !== seq.current) return
      setPayload(p)
      setEdits({})
      setDrafts({})
      setExpanded({})
      if (!keepTab) {
        setTab(0)
        setQuery('')
        setOnlyConfigured(false)
      }
    } catch (e) {
      if (mine !== seq.current) return
      setPayload(null)
      setError(errorMessage(e))
    } finally {
      if (mine === seq.current) setLoading(false)
    }
  }, [])

  useEffect(() => {
    void load(effectiveTplId)
  }, [effectiveTplId, load])

  /** 关窗口 / 刷新也要拦：几百个测点手工填一遍，被一次误刷新清空是最痛的丢失。 */
  useEffect(() => {
    if (!Object.keys(edits).length) return
    const guard = (e: BeforeUnloadEvent) => { e.preventDefault(); e.returnValue = '' }
    window.addEventListener('beforeunload', guard)
    return () => window.removeEventListener('beforeunload', guard)
  }, [edits])

  /** 应用内改 hash 切页（侧栏 / 快捷键 / 后退）同样会卸载本页，必须先确认。 */
  useEffect(() => {
    if (!Object.keys(edits).length) return
    return registerNavGuard(() =>
      window.confirm('还有未保存的测点改动，离开本页会丢弃它们。确定继续吗？'))
  }, [edits])

  const sheets = useMemo(() => payload?.sheets ?? [], [payload])
  const activeTab = Math.min(tab, Math.max(0, sheets.length - 1))
  const sheet = sheets[activeTab]
  const dirtyItems = useMemo(() => Object.values(edits), [edits])

  const visiblePoints = useMemo(
    () => (sheet ? filterPoints(sheet.points, sheet.name, edits, query, onlyConfigured) : []),
    [sheet, edits, query, onlyConfigured],
  )
  /** 分页视图：页码越界会自动钳位（筛选/搜索把行数变少时不会停在空白页）。 */
  const view = useMemo(
    () => pageSlice(visiblePoints, page, pageSize),
    [visiblePoints, page, pageSize],
  )
  const pagedPoints = view.items

  // 换表 / 搜索 / 过滤变化 ⇒ 回到第 1 页（否则用户会停在旧页码的空白页）。
  useEffect(() => { setPage(0) }, [query, onlyConfigured, activeTab, effectiveTplId])
  // 行数变少导致页码越界 ⇒ 钳到最后一页（不能靠用户手动点回来）。
  useEffect(() => {
    if (view.page !== page) setPage(view.page)
  }, [view.page, page])

  const originOf = (sheetName: string, block: number, pointId: string): PointGroupItem | undefined =>
    sheets.find((s) => s.name === sheetName)?.points
      .find((p) => p.pointId === pointId && p.block === block)

  /* ---- 行组件的稳定回调（2026-11-13 行 memo 化的前提）----
     经 ref 读最新状态：回调身份钉死，行组件的 memo 才不会被逐个击穿。 */
  const sheetNameRef = useRef('')
  sheetNameRef.current = sheet?.name ?? ''
  const draftsRef = useRef(drafts)
  draftsRef.current = drafts

  /** 输入框的当前显示值：草稿串优先（中间态 `-` / `0.`），否则已存改动/原始值。 */
  const rowValue = (p: PointGroupItem, field: Field): string => {
    const name = sheetNameRef.current
    const dk = `${rowKey(name, p)}|${field}`
    if (dk in drafts) return drafts[dk]
    const e = edits[rowKey(name, p)]
    return fmt(e ? e[field] : p[field])
  }

  /** 输入框灰字（表级参数）：随表稳定的对象 —— 行组件 memo 的 props 之一。 */
  const placeholders = useMemo<Record<Field, string>>(() => {
    const s = sheet?.sheetParams
    return {
      noiseMin: fmt(s?.noise_min),
      noiseMax: fmt(s?.noise_max),
      alarm: fmt(s?.alarm),
      step: fmt(s?.step),
    }
  }, [sheet])

  /** 合法值立即进 edits；非法中间态只留在 drafts，等失焦才提示，输入过程不被打断。 */
  const onChange = useCallback((p: PointGroupItem, field: Field, raw: string) => {
    const name = sheetNameRef.current
    const dk = `${rowKey(name, p)}|${field}`
    const parsed = parseField(raw)
    setDrafts((prev) => {
      const out = { ...prev }
      if (parsed.error) out[dk] = raw
      else delete out[dk]
      return out
    })
    if (parsed.error) return
    setEdits((prev) => withEdit(prev, rowKey(name, p), p, name, field, parsed.value))
  }, [])

  const onBlur = useCallback((p: PointGroupItem, field: Field) => {
    const dk = `${rowKey(sheetNameRef.current, p)}|${field}`
    const raw = draftsRef.current[dk]
    if (raw === undefined) return
    const parsed = parseField(raw)
    setDrafts((prev) => { const out = { ...prev }; delete out[dk]; return out })
    if (parsed.error) {
      show(`${p.pointId} 的${FIELDS.find((f) => f.key === field)?.label ?? field}：${parsed.error}`, 'error')
    }
  }, [show])

  /** 清空单个测点的四项覆盖（保存后才真正写回配置）。 */
  const clearOne = useCallback((p: PointGroupItem) => {
    const name = sheetNameRef.current
    const key = rowKey(name, p)
    setEdits((prev) => clearPoint(prev, key, p, name))
    setDrafts((prev) => {
      const out = { ...prev }
      for (const f of FIELDS) delete out[`${key}|${f.key}`]
      return out
    })
  }, [])

  const toggleOpen = useCallback((p: PointGroupItem) => {
    const key = rowKey(sheetNameRef.current, p)
    setExpanded((prev) => ({ ...prev, [key]: !prev[key] }))
  }, [])

  const discardAll = () => {
    setEdits({})
    setDrafts({})
    setBulk({})
    show('已撤销本次全部未保存改动', 'info')
  }

  const save = async () => {
    if (!effectiveTplId || !dirtyItems.length) return
    setSaving(true)
    try {
      const r = await api.saveTemplatePoints(effectiveTplId, dirtyItems)
      show(`已保存 ${r.points} 个测点（覆盖 ${r.rows} 行数据）`, 'ok')
      await load(effectiveTplId, true)      // 关键：留在当前页
    } catch (e) {
      // 后端整批拒绝（一条都不写），所以不需要回滚草稿
      show(errorMessage(e), 'error')
    } finally {
      setSaving(false)
    }
  }

  const exportCsv = async () => {
    try {
      const r = await api.getTemplatePointsConfig(effectiveTplId)
      const blob = new Blob([r.csv || '\ufeff'], { type: 'text/csv;charset=utf-8' })
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      // 带模板名：多份汇总表导出的清单不会互相覆盖（原实现只有日期）。
      const safeName = templateName.replace(/[\\/:*?"<>|]/g, '_')
      a.download = `测点参数_${safeName}_${new Date().toISOString().slice(0, 10)}.csv`
      // 挂到 DOM 再点（Firefox/部分 WebView 要求节点在文档里）；URL 延迟回收：
      // 立即 revoke 可能中断 WebView2 的下载（与 Dashboard 导出口径一致）。
      document.body.appendChild(a)
      a.click()
      a.remove()
      setTimeout(() => URL.revokeObjectURL(url), 10_000)
      show(r.exists ? '已导出当前测点参数 CSV' : '当前没有逐点配置，导出的是空清单', 'ok')
    } catch (e) {
      show(errorMessage(e), 'error')
    }
  }

  const applyBulk = () => {
    if (!sheet) return
    // 只在**当前筛选范围**内填：用户搜了「P2」却把全表空点都改掉，是很危险的意外。
    const filled = bulkFill(visiblePoints, sheet.name, bulk, true)
    const n = Object.keys(filled).length
    if (!n) {
      show('当前范围内没有空白可填（或没填批量值）', 'info')
      return
    }
    setEdits((prev) => ({ ...prev, ...filled }))
    show(`已把批量值填到当前范围的 ${n} 个尚未配置的测点（保存后才生效）`, 'ok')
  }

  const switchTemplate = (id: string) => {
    if (id === effectiveTplId) return
    if (!discardOk('切换汇总表')) return
    setTplId(id)
  }

  const reload = () => {
    if (!discardOk('重新识别')) return
    void load(effectiveTplId, true)
  }

  /** 页签是 role=tablist，键盘用户必须能用方向键换表（WAI-ARIA automatic activation）。 */
  const onTabKeyDown = (e: ReactKeyboardEvent<HTMLDivElement>) => {
    const n = nextTabIndex(activeTab, e.key, sheets.length)
    if (n === null) return
    e.preventDefault()
    setTab(n)
    setQuery('')
    setExpanded({})
    const btn = e.currentTarget.querySelectorAll<HTMLElement>('[role="tab"]')[n]
    btn?.focus()
  }

  const sheetDefaultLine = (): string => {
    if (!sheet) return ''
    const p = sheet.sheetParams
    const parts: string[] = []
    if (p.noise_min != null && p.noise_max != null) {
      parts.push(`噪声 ${fmt(p.noise_min)} ~ ${fmt(p.noise_max)}`)
    }
    if (p.alarm != null) parts.push(`报警线 ${fmt(p.alarm)}`)
    if (p.step != null) parts.push(`步长 ${fmt(p.step)}`)
    return parts.length ? `表级默认：${parts.join(' · ')}${sheet.unit ? `（${sheet.unit}）` : ''}` : ''
  }

  return {
    tplId, payload, loading, error, tab, setTab, edits, saving, query, setQuery, onlyConfigured, setOnlyConfigured, bulk, setBulk, bulkDraft, setBulkDraft, expanded, setExpanded, page, setPage, pageSize, setPageSize, drafts, setDrafts, effectiveTplId, templateName, sheets, activeTab, sheet, dirtyItems, visiblePoints, view, pagedPoints, originOf, rowValue, placeholders, onChange, onBlur, clearOne, toggleOpen, discardAll, save, exportCsv, applyBulk, switchTemplate, reload, onTabKeyDown, sheetDefaultLine, load
  }
}
