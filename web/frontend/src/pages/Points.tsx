import { Button, Card, Chip, PageHeader, StateBlock } from '../components/ui'
import { PointRow } from './PointRow'
import { usePointsEditor } from './usePointsEditor'
import { useToast } from '../toast'
import type { AppData } from '../types'
import { FIELDS, PAGE_SIZES, describeChange, fmt, isConfigured, parseField, rowKey } from './pointsLogic'

export { PointRow }

/**
 * 逐测点参数页：**按用户文件里的工作表分页，每行一个测点**。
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
 * 6. 【第二轮真机视觉复核】批量填入原先是一排独立小输入框，浮在表格上方——
 *    宽屏下与表格四列完全错位、窄屏下 flex-wrap 把「报警线 / 修正步长」的标签甩到左列。
 *    现把批量行**放进 thead 的第二行**，列宽由 colgroup 统一给定，宽窄屏都与数据列对齐。
 * 7. 数字输入允许中间态（`-`、`0.`）：草稿串先留在本地，失焦才做合法性判定；
 *    未保存改动在切模板 / 重新识别 / 关窗口前一律确认，绝不静默丢弃。
 */


/** 批量行内的输入框：与数据列同一 colgroup，宽度交给表格而不是硬编码 92px。 */
const BULK_INPUT = 'table-field !min-h-8 !px-2 !py-1 !text-xs'

export function Points({ data }: { data: AppData }) {
  const { show } = useToast()
  const {
    payload, loading, error, setTab, edits, saving, query, setQuery,
    onlyConfigured, setOnlyConfigured, bulk, setBulk, bulkDraft, setBulkDraft,
    expanded, setExpanded, setPage, pageSize, setPageSize,
    effectiveTplId, sheets, activeTab, sheet, dirtyItems, visiblePoints,
    view, pagedPoints, originOf, rowValue, placeholders, onChange, onBlur, clearOne,
    toggleOpen, discardAll, save, exportCsv, applyBulk, switchTemplate, reload,
    onTabKeyDown, sheetDefaultLine, load,
  } = usePointsEditor(data, show)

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
