import {
  memo, useCallback, useEffect, useMemo, useRef, useState,
  type KeyboardEvent as ReactKeyboardEvent,
} from 'react'
import { Button, Card, Chip, PageHeader, StateBlock } from '../components/ui'
import { registerNavGuard } from '../hooks'
import { api } from '../lib/api'
import { errorMessage } from '../lib/errors'
import { useToast } from '../toast'
import type { AppData, PointGroupItem, PointsPayload } from '../types'
import {
  FIELDS, PAGE_SIZES, bulkFill, clearPoint, describeChange, filterPoints, fmt, isConfigured,
  nextTabIndex, pageSlice, parseField, rowKey, withEdit,
  type EditMap, type Field,
} from './pointsLogic'

/**
 * 逐测点参数页（§295）：**按用户文件里的工作表分页，每行一个测点**。
 *
 * 现场口径（2026-11-11 视觉复核后重写，别再退化回去）：
 *
 * 1. **测点 ≠ 点号**：测斜一个孔沿深度有几十行数据、共用同一个点号，它们共享一套设置与限差。
 *    副键表头写「深度」就合并成一行并标「N 行数据共享」，用户还能展开看每个深度。
 * 2. **模板列表是异步到达的**：初版把 `tplId` 用 `useState(data.templates[0]?.id)` 初始化，
 *    首帧模板还没到 ⇒ 永远是空串 ⇒ `/points` 请求根本没发出去 ⇒ 页面除了页头全黑。
 *    现用派生值 `effectiveTplId`，并对每个请求编号防「旧响应盖掉新选择」。
 * 3. **空 = 不覆盖**：输入框灰字是当前表级值；清空并保存 = 撤销该点覆盖。
 * 4. **只提交改动过的点**：全量提交会把没碰过的点固化成实值，之后改表级再也带不动它们。
 * 5. 保存后**留在当前页**：用户往往在编辑第 8 张表，保存完被踢回第 1 页等于丢失上下文。
 * 6. 【§296 第二轮真机视觉复核】批量填入原先是一排独立小输入框，浮在表格上方——
 *    宽屏下与表格四列完全错位、窄屏下 flex-wrap 把「报警线 / 修正步长」的标签甩到左列。
 *    现把批量行**放进 thead 的第二行**，列宽由 colgroup 统一给定，宽窄屏都与数据列对齐。
 * 7. 数字输入允许中间态（`-`、`0.`）：草稿串先留在本地，失焦才做合法性判定；
 *    未保存改动在切模板 / 重新识别 / 关窗口前一律确认，绝不静默丢弃。
 */

const INPUT = 'table-field'

/** 批量行内的输入框：与数据列同一 colgroup，宽度交给表格而不是硬编码 92px。 */
const BULK_INPUT = 'table-field !min-h-8 !px-2 !py-1 !text-xs'

type BulkDraft = Partial<Record<Field, number | null>>

/* --------------------------------------------------------------------------- */
/* 测点表格的一行（memo 化，2026-11-13 性能优化）                                   */
/* --------------------------------------------------------------------------- */
/* 为什么值得单独拆：真实模板 364 个测点 × 4 个输入框。任何一次按键都会让            */
/* `drafts`/`edits` 换成新对象 ⇒ 父组件重渲染 ⇒ **整页 100 行**跟着重建            */
/* （100 行 × 6 个受控输入 ≈ 600 次协调）。拆出来包 memo 后，只有值真的变了        */
/* 的那一行重渲染 —— 其余行的 props 全是原始类型且相等，浅比较即跳过。              */
/*                                                                              */
/* ⚠ 这决定了 props 的形状，**不能**为了方便传 drafts/edits 映射：对象每次渲染     */
/* 都是新身份，memo 会被逐个击穿（等于没优化）。四个显示值因此是四个字符串 prop；   */
/* 占位符是随表稳定的对象（父侧 useMemo）；回调全部由父侧 useCallback 钉死，       */
/* 内部经 ref 读最新状态 —— 三者缺一个，这一行就会在每次按键时重渲。               */
/* --------------------------------------------------------------------------- */
interface PointRowProps {
  p: PointGroupItem
  subKeyHeader: string
  /** 四个输入框的当前显示值（草稿串优先，否则已存改动/原始值；空串 = 留空） */
  vNoiseMin: string
  vNoiseMax: string
  vAlarm: string
  vStep: string
  /** 四个输入框的灰字占位（该表当前表级参数） */
  placeholders: Record<Field, string>
  dirty: boolean
  configured: boolean
  open: boolean
  disabled: boolean
  onChange: (p: PointGroupItem, field: Field, raw: string) => void
  onBlur: (p: PointGroupItem, field: Field) => void
  onToggleOpen: (p: PointGroupItem) => void
  onClear: (p: PointGroupItem) => void
}

export const PointRow = memo(function PointRow({
  p, subKeyHeader,
  vNoiseMin, vNoiseMax, vAlarm, vStep,
  placeholders, dirty, configured, open, disabled,
  onChange, onBlur, onToggleOpen, onClear,
}: PointRowProps) {
  const values: Record<Field, string> = {
    noiseMin: vNoiseMin, noiseMax: vNoiseMax, alarm: vAlarm, step: vStep,
  }
  return (
    <>
      <tr className={`border-t border-line/60 ${dirty ? 'bg-blue/5' : ''}`}>
        <td className="sticky left-0 z-[1] bg-surface px-3 py-1.5 whitespace-nowrap">
          {p.merged ? (
            <button
              className="mr-1.5 inline-flex h-5 w-5 items-center justify-center rounded-1 text-xs hover:bg-surface3"
              aria-expanded={open}
              aria-label={`展开 ${p.pointId} 的 ${p.rowCount} 行数据`}
              onClick={() => onToggleOpen(p)}
            >{open ? '▾' : '▸'}</button>
          ) : null}
          <span className="font-medium">{p.pointId}</span>
          {p.merged && (
            <span className="ml-2 text-blue t-caption font-medium">
              （{p.rowCount} 行数据共享）
            </span>
          )}
          {configured && (
            <span className="ml-2 rounded-1 bg-blue/10 px-1.5 py-0.5 t-caption text-blue">
              已配置
            </span>
          )}
          {dirty && <span className="ml-2 text-blue t-caption">已改</span>}
          {configured && (
            <button
              className="ml-2 rounded-1 px-1.5 py-0.5 t-caption text-muted hover:bg-surface3 hover:text-ink"
              aria-label={`清空 ${p.pointId} 的逐点参数`}
              title="撤销这个测点的逐点覆盖，回到表级默认"
              onClick={() => onClear(p)}
            >清空</button>
          )}
        </td>
        <td className="px-3 py-1.5 t-caption whitespace-nowrap">
          {subKeyHeader
            ? (p.merged
              ? `${p.subKeys[0]}…${p.subKeys[p.subKeys.length - 1]}`
              : (p.subKeys[0] || '—'))
            : (p.initValue ?? '—')}
        </td>
        {FIELDS.map((f) => (
          <td key={f.key} className="px-3 py-1.5">
            <input
              className={INPUT}
              type="text"
              inputMode="decimal"
              aria-label={`${p.pointId} 的${f.label}`}
              title={f.hint}
              placeholder={placeholders[f.key]}
              value={values[f.key]}
              onChange={(e) => onChange(p, f.key, e.target.value)}
              onBlur={() => onBlur(p, f.key)}
              disabled={disabled}
            />
          </td>
        ))}
      </tr>
      {open && (
        <tr className="border-t border-line/40 bg-surface2">
          <td colSpan={2 + FIELDS.length} className="px-6 py-2 t-caption">
            <b>{p.pointId}</b> 共 {p.rowCount} 行数据，共享上面这一套参数：
            <span className="ml-2 inline-flex flex-wrap gap-1.5">
              {p.subKeys.map((s, i) => (
                <span key={`${s}-${i}`} className="rounded-1 bg-surface px-2 py-0.5">
                  {subKeyHeader} {s} · 第 {p.rows[i]} 行
                </span>
              ))}
            </span>
          </td>
        </tr>
      )}
    </>
  )
})

export function Points({ data }: { data: AppData }) {
  const { show } = useToast()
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

  return (
    <div className="flex flex-col gap-4">
      <PageHeader
        eyebrow="测点参数 · 逐点覆盖"
        title="测点参数"
        description="按文件里的数据工作表分页，逐测点设置随机范围与报警线；留空即沿用表级参数。"
        actions={(
          <div className="action-primary">
            <Button variant="quiet" onClick={reload}
                    disabled={loading || saving}>重新识别</Button>
            <Button variant="quiet" onClick={() => void exportCsv()}
                    disabled={!effectiveTplId}>导出 CSV</Button>
            <Button variant="quiet" onClick={discardAll}
                    disabled={!dirtyItems.length || saving}>撤销改动</Button>
            <Button variant="primary" onClick={() => void save()} disabled={!dirtyItems.length || saving}
                    title={dirtyItems.length
                      ? '把改动写入逐点配置（只提交改动过的测点）'
                      : '先修改任意测点的参数，才能保存'}>
              {saving ? '保存中…' : dirtyItems.length ? `保存 ${dirtyItems.length} 处改动` : '保存'}
            </Button>
          </div>
        )}
      />

      <Card className="card-flat">
        <div className="flex flex-wrap items-center gap-3">
          <label className="t-title" htmlFor="points-tpl">汇总表</label>
          <select
            id="points-tpl"
            className="field min-w-0 sm:w-[280px]"
            value={effectiveTplId}
            onChange={(e) => switchTemplate(e.target.value)}
            disabled={saving}
          >
            {data.templates.map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}
          </select>
          {payload && (
            <span className="t-caption">
              {payload.summary.sheetCount} 张数据表 · {payload.summary.pointCount} 个测点 ·
              已配置 {payload.summary.configured} 个
            </span>
          )}
          {data.loading && !data.templates.length && <span className="t-caption">正在读取模板列表…</span>}
        </div>

        {payload && payload.config.problems.length > 0 && (
          <div className="notice notice-danger mt-3">
            <div className="t-title text-danger">
              现有配置与这份汇总表对不上（{payload.config.problems.length} 处）
            </div>
            <ul className="mt-1 list-disc pl-5 t-caption">
              {payload.config.problems.slice(0, 5).map((p) => <li key={p}>{p}</li>)}
            </ul>
            <p className="mt-1 t-caption">
              常见原因：配置来自另一份汇总表。请按需重填后再保存——保存会以本表为准改写整份配置。
            </p>
          </div>
        )}

        {dirtyItems.length > 0 && (
          <div className="notice notice-info mt-3">
            <div className="t-title">待保存的改动（{dirtyItems.length}）</div>
            <ul className="mt-1 list-disc pl-5 t-caption">
              {dirtyItems.slice(0, 3).map((it) => {
                const p = originOf(it.sheet, it.block, it.pointId)
                return (
                  <li key={`${it.sheet}-${it.block}-${it.pointId}`}>
                    {p ? describeChange(p, it) : `${it.sheet}/${it.pointId}`}
                  </li>
                )
              })}
              {dirtyItems.length > 3 && <li>…另有 {dirtyItems.length - 3} 处</li>}
            </ul>
          </div>
        )}
      </Card>

      {loading && <Card><span className="t-body">正在识别工作表与测点…</span></Card>}

      {error && (
        <StateBlock
          tone="error"
          title="识别失败"
          detail={error}
          action={<Button variant="quiet" onClick={() => void load(effectiveTplId)}>重试</Button>}
        />
      )}

      {!loading && !error && !effectiveTplId && (
        <StateBlock
          tone="empty"
          title="还没有可用的汇总表"
          detail="先在工作台选择或导入一份汇总表，程序才知道要识别哪些测点。"
        />
      )}

      {!loading && !error && effectiveTplId && !sheet && payload && (
        <StateBlock
          tone="empty"
          title="这份文件里没识别到测点"
          detail="可能它不是监测汇总表，或者表结构与已支持的四类形态都不同。"
        />
      )}

      {!loading && !error && sheet && (
        <Card>
          <div className="flex flex-wrap gap-1.5" role="tablist" aria-label="数据工作表"
               onKeyDown={onTabKeyDown}>
            {sheets.map((s, i) => (
              <button
                key={s.name}
                id={`points-tab-${i}`}
                role="tab"
                aria-selected={i === activeTab}
                aria-controls="points-tabpanel"
                tabIndex={i === activeTab ? 0 : -1}
                className={`rounded-full px-3 py-1.5 text-xs transition-colors duration-base ${
                  i === activeTab
                    ? 'bg-blue-solid text-white font-semibold shadow-[inset_0_0_0_1px_rgb(var(--c-blue-accent))]'
                    : 'bg-surface2 text-ink2 shadow-[inset_0_0_0_1px_rgb(var(--c-line-soft))] hover:bg-surface3'
                }`}
                onClick={() => { setTab(i); setQuery(''); setExpanded({}) }}
              >
                {i === activeTab && <span className="mr-1" aria-hidden="true">●</span>}
                {s.name}
                <span className="ml-1.5 opacity-70">{s.pointCount}</span>
              </button>
            ))}
          </div>

          <div className="mt-3 flex flex-wrap items-center gap-2">
            <span className="t-title">{sheet.name}</span>
            <Chip tone="blue">{sheet.pointCount} 个测点</Chip>
            <Chip tone="dark">{sheet.rowCount} 行数据</Chip>
            {sheet.unit && <Chip tone="warn">单位 {sheet.unit}</Chip>}
            {sheet.merge && <Chip tone="ok">按测点合并</Chip>}
          </div>

          {sheet.merge && (
            <p className="mt-2 t-caption">
              本表按测点合并：同一个点号的多行数据（{sheet.subKeyHeader || '深度'}不同）
              <b>共享这一套设置与限差</b>。点左侧箭头可展开看到每个深度。
            </p>
          )}

          {sheetDefaultLine() && (
            <p className="mt-1 t-caption text-blue">{sheetDefaultLine()}</p>
          )}
          {sheet.sheetParams.noise_min == null && sheet.sheetParams.noise_max == null && (
            <p className="mt-1 t-caption">
              这张表没有可读的表级参数（例如参数写在宏里或本表不用随机）；
              <b>留空即沿用</b>，填了就按点覆盖。
            </p>
          )}

          {/* 搜索 / 过滤：几百行不能只靠滚动找。批量填入移到表头第二行，与数据列逐列对齐。 */}
          <div className="mt-3 flex flex-wrap items-end gap-3 rounded-2 bg-surface2 px-4 py-3">
            <div className="flex flex-col gap-1">
              <label className="t-caption" htmlFor="points-search">查找测点</label>
              <input id="points-search"
                     className="field w-full sm:w-[220px]"
                     placeholder="点号 / 深度 / 埋深" value={query}
                     onChange={(e) => setQuery(e.target.value)} />
            </div>
            <label className="flex items-center gap-1.5 t-caption">
              <input type="checkbox" className="h-6 w-6 accent-blue" checked={onlyConfigured}
                     onChange={(e) => setOnlyConfigured(e.target.checked)} />
              只看已配置
            </label>
            <span className="t-caption text-muted">批量填入在下方表头第二行，按列填、只填空白的点</span>
          </div>

          <div id="points-tabpanel" role="tabpanel"
               aria-labelledby={`points-tab-${activeTab}`}
               className="mt-3 max-h-[56vh] overflow-auto rounded-2 border border-line">
            <table className="w-full min-w-[860px] table-fixed border-collapse text-sm">
              <caption className="sr-only">
                {sheet.name} 的测点参数：每行一个测点，留空表示沿用表级参数
              </caption>
              <colgroup>
                <col className="w-[200px]" />
                <col className="w-[140px]" />
                {FIELDS.map((f) => <col key={f.key} className="w-[130px]" />)}
              </colgroup>
              <thead className="sticky top-0 z-[1] bg-surface2">
                <tr className="text-left">
                  <th scope="col" className="sticky left-0 z-[2] bg-surface2 px-3 py-2 t-title">点号</th>
                  <th scope="col" className="px-3 py-2 t-title">{sheet.subKeyHeader || '初始值'}</th>
                  {FIELDS.map((f) => (
                    <th key={f.key} scope="col" className="px-3 py-2 t-title" title={f.hint}>
                      {f.label}
                      {sheet.unit
                        && <span className="ml-1 font-normal text-muted t-caption">({sheet.unit})</span>}
                    </th>
                  ))}
                </tr>
                <tr className="border-t border-line/60">
                  <td colSpan={2} className="px-3 py-2 align-middle">
                    <span className="t-caption">批量填入（当前筛选范围 · 仅填空的点）</span>
                    <Button variant="quiet" className="ml-2" onClick={applyBulk}>填充</Button>
                  </td>
                  {FIELDS.map((f) => (
                    <td key={f.key} className="px-3 py-1.5">
                      <input className={BULK_INPUT} type="text" inputMode="decimal"
                             aria-label={`批量${f.label}`} placeholder="—"
                             value={bulkDraft[f.key] ?? fmt(bulk[f.key])}
                             onChange={(e) => {
                               const raw = e.target.value
                               setBulkDraft((prev) => ({ ...prev, [f.key]: raw }))
                               const v = parseField(raw)
                               if (v.error) return
                               setBulk((prev) => ({ ...prev, [f.key]: v.value }))
                             }}
                             onBlur={() => {
                               // 失焦时把草稿定稿：无效输入按「不填」处理并清掉草稿，
                               // 免得框里留着永远不生效的字面量。
                               const raw = bulkDraft[f.key]
                               if (raw === undefined) return
                               const v = parseField(raw)
                               if (v.error) show(`${f.label}：${v.error}`, 'error')
                               setBulk((prev) => ({ ...prev, [f.key]: v.value }))
                               setBulkDraft((prev) => {
                                 const next = { ...prev }
                                 delete next[f.key]
                                 return next
                               })
                             }} />
                    </td>
                  ))}
                </tr>
              </thead>
              <tbody>
                {pagedPoints.length > 0 ? pagedPoints.map((p) => (
                  <PointRow
                    key={rowKey(sheet.name, p)}
                    p={p}
                    subKeyHeader={sheet.subKeyHeader}
                    vNoiseMin={rowValue(p, 'noiseMin')}
                    vNoiseMax={rowValue(p, 'noiseMax')}
                    vAlarm={rowValue(p, 'alarm')}
                    vStep={rowValue(p, 'step')}
                    placeholders={placeholders}
                    dirty={rowKey(sheet.name, p) in edits}
                    configured={isConfigured(p, edits, sheet.name)}
                    open={!!expanded[rowKey(sheet.name, p)]}
                    disabled={saving}
                    onChange={onChange}
                    onBlur={onBlur}
                    onToggleOpen={toggleOpen}
                    onClear={clearOne}
                  />
                )) : (
                  <tr>
                    <td colSpan={2 + FIELDS.length} className="px-3 py-6 text-center t-caption">
                      没有符合条件的测点。清空搜索词或关掉「只看已配置」再试。
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>

          <div className="mt-3 flex flex-wrap items-center gap-2">
            <Button variant="quiet" disabled={view.page <= 0}
                    onClick={() => setPage(view.page - 1)}>上一页</Button>
            <span className="t-caption">第 {view.page + 1} / {view.pages} 页</span>
            <Button variant="quiet" disabled={view.page >= view.pages - 1}
                    onClick={() => setPage(view.page + 1)}>下一页</Button>
            <label className="ml-auto flex items-center gap-1.5 t-caption">
              每页
              <select className="rounded-1 border border-line bg-surface px-2 py-1 t-caption"
                      aria-label="每页行数"
                      value={pageSize}
                      onChange={(e) => { setPageSize(Number(e.target.value)); setPage(0) }}>
                {PAGE_SIZES.map((s) => <option key={s} value={s}>{s === 0 ? '全部' : s}</option>)}
              </select>
              行
            </label>
          </div>

          <p className="mt-3 t-caption">
            {view.end > 0
              ? `本页显示第 ${view.start + 1}–${view.end} 个（共 ${visiblePoints.length} 个符合条件）`
              : '没有符合条件的测点'}
            ，本表共 {sheet.pointCount} 个测点。
            留空 = 沿用表级参数（灰字是当前表级值）；清空已填的值并保存 = 撤销该点覆盖。
            带「已配置」的点已单独设过参数，可用该行「清空」一键撤销。
            报警线单位：位移类为该表落盘单位，频率表为 Hz。窗口较窄时表格可左右滑动。
          </p>
          {payload?.config.path && <p className="mt-1 t-caption">配置存放：{payload.config.path}</p>}
        </Card>
      )}
    </div>
  )
}
