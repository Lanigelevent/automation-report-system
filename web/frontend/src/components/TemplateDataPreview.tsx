// P3-13 数据快照浏览 + Phase 2 历史曲线（2026-10-09 自 TemplateConfigPanel 抽离，R6 第一步）
//
// 为什么单独成组件：预览岛拥有 6 个 state + 2 个 ref + 三段派生 + 三个函数，
// 与「配置表单 / 备份恢复 / 运维操作」无任何耦合，唯一外部输入是 templateId
// 与阈值。混在 1071 行的面板里，它既读不动也测不细。
//
// 抽离时的两处**有意**变化（其余逐字搬迁）：
//   ① 取数由「点按钮时调用 openDataPreview」改为 **effect 受控于 sheet**：
//      父组件只负责「哪张表开着」（sheet + onClose）。弹层是模态的，sheet 的
//      变化路径只会是 A → null → B，因此每次打开 effect 都会重跑，与原行为等价。
//   ② abort 仍只在**新请求开始前**触发（不在 cleanup 里补关）——与原实现一致，
//      不顺手加「关窗即 abort」，那会改变后端看到的请求生命周期。
//
// 行为守卫：本组件抽取前已在 TemplateConfigPanel.test.tsx 补了两例特征测试
// （matrix 先行 + 回落 table + 曲线视图三件套 + 图表 label 拼装），
// 变异实测（首次取数改 table）双双判红。
import { useEffect, useMemo, useRef, useState } from 'react'
import { Button, ConfirmDialog, Segmented } from './ui'
import { api } from '../lib/api'
import { errorMessage } from '../lib/errors'
import { LineChart } from './LineChart'

type PreviewData = Awaited<ReturnType<typeof api.dataPreview>>

/** 【F2-5】曲线/表格视图的 tabpanel id（把 aria-controls 与 role=tabpanel 关联起来）。 */
const VIEW_PANEL_ID = 'snapshot-view-panel'

export function TemplateDataPreview({
  templateId, thresholdMm, sheet, onClose,
}: {
  templateId: string
  thresholdMm?: number | null
  sheet: string | null
  onClose: () => void
}) {
  const [previewData, setPreviewData] = useState<PreviewData | null>(null)
  const [previewErr, setPreviewErr] = useState<string | null>(null)
  const [previewTab, setPreviewTab] = useState<'curve' | 'table'>('curve')
  const [filterN, setFilterN] = useState<10 | 30 | 0>(30)
  const [hiddenSeries, setHiddenSeries] = useState<Set<string>>(new Set())
  // R2 新鲜眼审查修正：预览必须用**独立**序号——与面板 load 共用一个序号时，
  // 任何一方发起请求都会把对方的在途响应判为过期（保存尾部 load 被预览顶掉 →
  // 面板停留旧 stamp → 下次保存 409；反向预览弹窗永停「正在读取」）。
  const previewSeqRef = useRef(0)
  // 2026-10-05：预览可能返回 MB 级数据 —— 除序号判过期外，再**真正 abort** 上一个在途
  // 请求，避免它跑完才被丢弃（白占带宽与后端负载）。序号判据保留作兜底双保险。
  const previewAbortRef = useRef<AbortController | null>(null)
  const _isAbort = (e: unknown) => (e as Error)?.name === 'AbortError'

  useEffect(() => {
    if (!sheet) {
      setPreviewData(null)
      setPreviewErr(null)
      return
    }
    previewAbortRef.current?.abort()
    const ctrl = new AbortController()
    previewAbortRef.current = ctrl
    const seq = ++previewSeqRef.current
    setPreviewData(null)
    setPreviewErr(null)
    setPreviewTab('curve')
    setHiddenSeries(new Set())
    void (async () => {
      try {
        const d = await api.dataPreview(templateId, sheet, 'matrix', 30, ctrl.signal)
        if (seq !== previewSeqRef.current) return // 过期响应（连点「查看数据」时后到者胜）
        setPreviewData(d)
      } catch (e) {
        if (_isAbort(e)) return // 被新请求取消：静默，不弹错误
        // matrix 不支持（测斜类等）→ 回落表格模式
        try {
          const d2 = await api.dataPreview(templateId, sheet, 'table', 100, ctrl.signal)
          if (seq !== previewSeqRef.current) return
          setPreviewData(d2)
        } catch (err2) {
          if (_isAbort(err2)) return
          if (seq !== previewSeqRef.current) return
          setPreviewErr(errorMessage(err2))
        }
      }
    })()
  }, [templateId, sheet])

  const toggleSeries = (id: string) => {
    setHiddenSeries((prev) => {
      const next = new Set(prev)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })
  }
  // matrix 派生：按 dates 顺序对齐每点值序列；期数过滤同步作用于曲线与表格
  const matrixData = previewData?.mode === 'matrix' && previewData.dates ? previewData : null
  // 【§313 续】filteredDates 必须**引用稳定**：原先 `allDates.slice(cut)` 每次渲染
  // 都新建数组 ⇒ 下面 matrixSeries 的 useMemo 恒失效，points × dates 嵌套 map
  // 每次重算（改前实测：切 tab 后内容逐字相同、引用却换了一份）。
  // 只依赖 matrixData / filterN —— 切 tab、显隐系列这类无关态变化不再触发重算。
  const filteredDates = useMemo(() => {
    const allDates = matrixData?.dates ?? []
    const cut = filterN > 0 ? Math.max(0, allDates.length - filterN) : 0
    return allDates.slice(cut)
  }, [matrixData, filterN])
  const matrixSeries = useMemo(() => {
    if (!matrixData) return []
    return (matrixData.points ?? []).map((p) => ({
      id: p.id,
      name: p.id,
      initial: p.initial,
      values: filteredDates.map((d) => p.values[d] ?? null),
    }))
  }, [matrixData, filteredDates])
  const exportSnapshotCsv = () => {
    const header = ['日期'].concat(matrixSeries.map((s) => s.name))
    const lines = [header]
    filteredDates.forEach((d, i) => {
      lines.push([d].concat(matrixSeries.map((s) => (s.values[i] == null ? '' : String(s.values[i])))))
    })
    const csv = '\ufeff' + lines.map((row) => row.map((c) => '"' + c.replace(/"/g, '""') + '"').join(',')).join('\r\n')
    const blob = new Blob([csv], { type: 'text/csv;charset=utf-8' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `数据快照_${sheet ?? '表'}_${new Date().toISOString().slice(0, 10)}.csv`
    document.body.appendChild(a)
    a.click()
    a.remove()
    setTimeout(() => URL.revokeObjectURL(url), 10_000)
  }

  if (sheet === null) return null

  return (
    <ConfirmDialog
      open={sheet !== null}
      title={`数据快照 · ${sheet ?? ''}`}
      confirmLabel="关闭"
      tone="primary"
      onCancel={onClose}
      onConfirm={onClose}
    >
      {previewErr ? (
        <p className="m-0 t-xs text-warn">{previewErr}</p>
      ) : !previewData ? (
        <p className="m-0 t-caption">正在读取…</p>
      ) : previewData.mode === 'matrix' && previewData.dates ? (
        <>
          <div className="mb-3 flex flex-wrap items-center gap-3">
            <Segmented<'curve' | 'table'>
              ariaLabel="快照视图"
              panelId={VIEW_PANEL_ID}
              value={previewTab}
              onChange={setPreviewTab}
              options={[
                { value: 'curve', label: '曲线' },
                { value: 'table', label: '表格' },
              ]}
            />
            <Segmented<'10' | '30' | 'all'>
              ariaLabel="期数过滤"
              value={filterN > 0 ? (String(filterN) as '10' | '30') : 'all'}
              onChange={(v) => setFilterN(v === 'all' ? 0 : (Number(v) as 10 | 30))}
              options={[
                { value: '10', label: '最近 10 期' },
                { value: '30', label: '最近 30 期' },
                { value: 'all', label: '全部' },
              ]}
            />
            <Button variant="quiet" onClick={() => void exportSnapshotCsv()}>导出 CSV</Button>
            <span className="ml-auto t-caption">
              共 {previewData.dates.length} 期 · 只读快照，非实时
            </span>
          </div>
          {/* 【F2-5】tabpanel 语义：内容容器与当前页签关联（display:contents 保持布局不变） */}
          <div role="tabpanel" id={VIEW_PANEL_ID}
               aria-labelledby={`${VIEW_PANEL_ID}-tab-${previewTab}`} className="contents">
          {previewTab === 'curve' ? (
            <LineChart
              dates={filteredDates}
              series={matrixSeries}
              hidden={hiddenSeries}
              onToggle={toggleSeries}
              thresholdMm={thresholdMm ?? null}
              label={`${sheet ?? ''} 历史曲线：${matrixSeries.length} 个测点，${filteredDates[0] ?? ''} 至 ${filteredDates[filteredDates.length - 1] ?? ''}`}
            />
          ) : (
            <div className="scroll-area max-h-[420px] overflow-auto rounded-1 border border-line">
              <table className="w-full border-collapse t-xs">
                <thead>
                  <tr>
                    <th className="sticky left-0 top-0 whitespace-nowrap border-b border-line bg-surface2 px-2 py-1.5 text-left font-semibold">日期</th>
                    {matrixSeries.map((s) => (
                      <th key={s.id} className="whitespace-nowrap border-b border-line bg-surface2 px-2 py-1.5 text-left font-semibold">{s.name}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {filteredDates.map((d, di) => (
                    <tr key={d} className="even:bg-surface2">
                      <td className="whitespace-nowrap px-2 py-1 font-medium">{d}</td>
                      {matrixSeries.map((s) => (
                        <td key={s.id} className="whitespace-nowrap px-2 py-1">{s.values[di] == null ? '—' : s.values[di]}</td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          </div>
        </>
      ) : (
        <>
          <p className="m-0 mb-2 t-caption">
            末尾 {previewData.rows?.length ?? 0} 行 · 已扫描 {previewData.scannedRows} 行
            {previewData.truncated ? "（超过扫描上限，仅展示已扫描部分的末尾）" : ""}
            · 只读快照，非实时（该表结构暂不支持曲线视图）
          </p>
          <div className="scroll-area max-h-[420px] overflow-auto rounded-1 border border-line">
            <table className="w-full border-collapse t-xs">
              <thead>
                <tr>
                  {(previewData.columns ?? []).map((c, i) => (
                    <th key={i} className="sticky top-0 whitespace-nowrap border-b border-line bg-surface2 px-2 py-1.5 text-left font-semibold">{c || `列${i + 1}`}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {(previewData.rows ?? []).map((r, ri) => (
                  <tr key={ri} className="even:bg-surface2">
                    {(previewData.columns ?? []).map((_, ci) => (
                      <td key={ci} className="max-w-[220px] truncate whitespace-nowrap px-2 py-1">{r[ci] ?? ""}</td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </ConfirmDialog>
  )
}
