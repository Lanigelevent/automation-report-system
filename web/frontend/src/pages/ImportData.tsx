import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Button, Card, ConfirmDialog, Hint, Icons, PageHeader, Pagination, SectionHead, Segmented, StateBlock } from '../components/ui'
import { Dropzone, RuleCard, RowSkeleton, Stepper, ValidationPanel } from '../components/blocks'
import { ConfigPanel } from '../components/ConfigPanel'
import { ImportWizard } from '../components/ImportWizard'
import type { ActionBarConfig } from '../components/Shell'
import { useStagger } from '../hooks'
import { useToast } from '../toast'
import { useImportRunParams } from './useImportRunParams'
import { useImportTemplateSelection } from './useImportTemplateSelection'
import { useImportUpload } from './useImportUpload'
import { useDatasetDeletion } from './useDatasetDeletion'
import { useColumnMapping } from './useColumnMapping'
import { fmtSize } from '../lib/format'
import type { AppData, Dataset } from '../types'
import type { SharedDataKey } from '../types'
import { ColumnMapDialog } from '../components/ColumnMapDialog'
import { BatchRow } from '../components/BatchRow'
// 状态枚举与中文名的单源（与后端 app/status_labels.py 由守卫双向核对）
import { DATASET_STATUSES, DATASET_STATUS_LABELS } from '../constants/status'
import type { DatasetStatus } from '../constants/status'

// 2026-09-25 用户视角审查：原四步里的「字段映射」并没有对应的界面能力，
// 摆出来只会让人点了一个不存在的步骤。收敛为三个真实阶段；
// 步骤条也已改为纯进度指示（不可点击，见 blocks.Stepper）。
const STEPS = ['上传数据', '数据校验', '生成报表']

interface Props {
  data: AppData
  /** templateId 由调用方带出去：不能默认用"第一个模板"，否则用户在下拉里选的会被忽略 */
  onGenerate: (dataset: Dataset, templateId: string) => void | Promise<void>
  /**
   * 【W2-2】批量生成：多选批次后逐个提交为任务（调用方负责并发闸门的如实反馈）。
   * 不传则不出现批量生成按钮（独立单测/旧调用方无需构造该方法）。
   */
  onGenerateMany?: (datasets: Dataset[], templateId: string) => void
  onChanged: (scope?: SharedDataKey[]) => void
  onNavigate: (route: string) => void
  setActionBar: (cfg: ActionBarConfig | null) => void
  /** 侧栏「常用模板」点进来的模板 id：消费一次即选中它（见 App 的 pickTemplate） */
  templateIntent?: string | null
  onIntentHandled?: () => void
}

export function ImportData({ data, onGenerate, onGenerateMany, onChanged, onNavigate, setActionBar, templateIntent, onIntentHandled }: Props) {
  const { datasets, projects, templates, engine, loading } = data
  const toast = useToast()
  const fileRef = useRef<HTMLInputElement>(null)

  /* 【W2-1 §4.5】「自由填写」仍是默认主线（既有界面与测试都以它为前提）；
     「按步骤」只是并列的第二条主线，切换不影响任何共享状态。 */
  const [mode, setMode] = useState<'free' | 'wizard'>('free')
  const [step, setStep] = useState(0)
  // 模板选中与侧栏模板意图（2026-12-30 抽到 useImportTemplateSelection）
  const [templateId, setTemplateId] = useImportTemplateSelection(templates, templateIntent, onIntentHandled)
  // 向导的就地错误提示：toast 会消失，向导回到某一步时要能看到"上一次为什么失败"。
  // 自由形态不渲染它们（DOM 与既有测试保持不变）。
  const [generatingIds, setGeneratingIds] = useState<string[]>([])


  const activeProjectId = data.projects[0]?.id
  const {
    uploadError, validateError, uploading, validation, validatingId, uploadNotes,
    lastUploadIds, validatingAll, handleFiles, runValidate, validateAll,
    openingTplDir, openTemplateDir, seeding, seedSample,
  } = useImportUpload({ activeProjectId, templateId, setStep, toast, onChanged })

  const {
    pendingDelete, setPendingDelete, batchDeleteOpen, setBatchDeleteOpen, deleting,
    selectMode, setSelectMode, selectedIds, setSelectedIds, hiddenIds,
    scheduleDelete, doDelete,
  } = useDatasetDeletion({ datasets, toast, onChanged })

  const handleGenerate = (d: Dataset) => {
    if (generatingIds.includes(d.id)) return
    setGeneratingIds((prev) => [...prev, d.id])
    Promise.resolve(onGenerate(d, templateId)).finally(() => {
      setGeneratingIds((prev) => prev.filter((id) => id !== d.id))
    })
  }
  // 报表生成参数镜像 + 日报表模板拉取（2026-12-30 抽到 useImportRunParams）
  const { runParams, save, dailyTemplates, dailyErr, refreshDailyTemplates } =
    useImportRunParams(data.settings, onChanged)
  const comMode = engine?.mode === 'com'
  const needTemplate = comMode && !templateId

  const rows = useMemo(
    () => [...datasets].sort((a, b) => (a.createdAt < b.createdAt ? 1 : -1)),
    [datasets],
  )
  const ruleRef = useStagger<HTMLDivElement>([])

  const onPickFiles = useCallback(() => fileRef.current?.click(), [])

  // 导入页有明确主操作：把选文件放到拇指可达的底部吸附栏。
  // 向导模式下没有单一主操作（每步不同）⇒ 摘掉吸附栏，避免它把当前步的按钮
  // 挤到第二屏、或诱导用户跳过门槛直接"选择文件"。
  useEffect(() => {
    if (mode === 'wizard') {
      setActionBar(null)
      return
    }
    setActionBar({ label: uploading ? '正在上传…' : '选择文件并校验', onClick: onPickFiles, disabled: uploading })
  }, [setActionBar, onPickFiles, uploading, mode])

  /** P0-3 批次检索：长期使用批次过百后，查找不应靠肉眼滚动 */
  const [query, setQuery] = useState('')
  const [statusFilter, setStatusFilter] = useState<'all' | 'pending' | 'validated' | 'failed'>('all')
  const [page, setPage] = useState(0)
  const [pageSize, setPageSize] = useState(50)
  const filteredRows = useMemo(() => {
    const q = query.trim().toLowerCase()
    return rows.filter((d) => {
      if (statusFilter !== 'all' && d.status !== statusFilter) return false
      if (q && !d.name.toLowerCase().includes(q)) return false
      return true
    })
  }, [rows, query, statusFilter])

  /* ---------- 【W2-2】多选派生状态 ----------
     隐藏集合只影响"列表里看不看得见"：数据仍以 datasets 为准，
     窗口结束/撤销后由服务端重拉归位。 */
  const visibleRows = useMemo(
    () => filteredRows.filter((d) => !hiddenIds.includes(d.id)),
    [filteredRows, hiddenIds],
  )
  const pageCount = Math.max(1, Math.ceil(visibleRows.length / pageSize))
  const safePage = Math.min(page, pageCount - 1)
  const pagedRows = visibleRows.slice(safePage * pageSize, (safePage + 1) * pageSize)
  const listRef = useStagger<HTMLDivElement>([pagedRows.map((r) => `${r.id}:${r.status}`).join(','), loading])
  useEffect(() => { setPage(0) }, [query, statusFilter])
  useEffect(() => { if (page !== safePage) setPage(safePage) }, [page, safePage])
  const selectedRows = useMemo(
    () => rows.filter((d) => selectedIds.includes(d.id)),
    [rows, selectedIds],
  )
  const selectedValidated = selectedRows.filter((d) => d.status === 'validated')
  const allSelected = visibleRows.length > 0 && visibleRows.every((d) => selectedIds.includes(d.id))
  const visibleCount = Math.max(
    0, datasets.length - rows.filter((d) => hiddenIds.includes(d.id)).length)
  const toggleSelect = (id: string) => setSelectedIds((prev) => (
    prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]
  ))
  const toggleSelectAll = () => setSelectedIds(allSelected ? [] : visibleRows.map((d) => d.id))
  const exitSelectMode = () => { setSelectMode(false); setSelectedIds([]) }
  const batchGenerate = () => {
    if (!onGenerateMany || !selectedValidated.length) return
    if (selectedValidated.length < selectedRows.length) {
      toast.show(`已跳过 ${selectedRows.length - selectedValidated.length} 个未校验批次；请先校验再生成`,
        'warn')
    }
    onGenerateMany(selectedValidated, templateId)
    setSelectedIds([])
  }

  const ledgerCount = data.settings?.pointLedger?.length ?? 0
  const thresholdMm = data.settings?.validationRules?.thresholdMm ?? 30

  const {
    mappingDs, setMappingDs, mapping, setMapping, remapping, openMapping, doRemap,
  } = useColumnMapping({ toast, onChanged })

  return (
    <div className="flex flex-col gap-6 md:gap-8">
      <input
        ref={fileRef}
        type="file"
        multiple
        accept=".xlsm,.xlsx"
        className="hidden"
        onChange={(e) => {
          const files = e.target.files
          if (files && files.length) void handleFiles(files)
          e.target.value = ''   // 允许重复选同一个文件
        }}
      />

      {/* 【信息架构】原 header 挤了两个层次各两层：左侧「Eyebrow → h1 → 副标题」
          三层文字，右侧「模式切换 → 步骤条」两层控件上下叠，且 `lg:items-end` 把右侧
          底对齐到副标题底部 ⇒ 四个层级压在同一块高度里，读起来不知道先看哪。
          现拆成两段：
            · header 只回答「这是什么页」（标签 / 标题 / 副标题）；
            · 紧跟一条工具条回答「怎么用」（左：模式切换；右：进度指示）。
          进度指示放在工具条里而不是标题旁，是因为它描述的是**下面的流程**，
          贴在内容上方比挂在标题右侧更符合阅读顺序。 */}
      <PageHeader
        eyebrow="数据 · 自动校验 · 阈值预警 · 一键生成"
        title="导入原始监测数据"
        description="选择 .xlsm / .xlsx 文件（旧版 .xls 请先另存为 .xlsx），工具会核对测点与超限情况，再生成报表。"
      />

      {/* 工具条：模式是「怎么用这页」，进度是「走到哪一步」—— 同一行里左模式右进度。 */}
      <div className="mt-1 flex flex-col gap-3 border-b border-linesoft pb-4 md:flex-row md:items-center md:justify-between">
        <Segmented<'free' | 'wizard'>
          ariaLabel="导入模式"
          value={mode}
          onChange={setMode}
          options={[
            { value: 'free', label: '自由填写' },
            { value: 'wizard', label: '按步骤' },
          ]}
        />
        {mode === 'free' ? <Stepper steps={STEPS} current={step} /> : null}
      </div>

      {mode === 'wizard' ? (
        <ImportWizard
          datasets={datasets}
          templates={templates}
          dailyTemplates={dailyTemplates}
          dailyErr={dailyErr}
          engineMode={engine?.mode}
          templateId={templateId}
          onTemplateId={setTemplateId}
          runParams={runParams}
          onSaveParams={save}
          validation={validation}
          validatingId={validatingId}
          uploading={uploading}
          uploadNotes={uploadNotes}
          uploadError={uploadError}
          validateError={validateError}
          lastUploadIds={lastUploadIds}
          seeding={seeding}
          openingTplDir={openingTplDir}
          onPickFiles={onPickFiles}
          onFiles={(files) => { if (files.length) void handleFiles(files) }}
          onValidate={(id) => void runValidate(id)}
          onSeedSample={() => void seedSample()}
          onOpenTemplateDir={() => void openTemplateDir()}
          onRescan={() => { onChanged(); refreshDailyTemplates() }}
          onGenerate={onGenerate}
          onNavigate={onNavigate}
        />
      ) : (
        <>

      {/* —— #6 首用引导：无模板是新手的第一道坎，显性给出"放哪 + 怎么继续" —— */}
      {!templates.length ? (
        <Card className="card-flat">
          <StateBlock
            tone="empty"
            title="第 1 步：放入报表模板（汇总表 .xlsm）"
            detail="把你的汇总表文件放进模板扫描目录（程序所在目录、或其 data / archive 子目录），放好后点「重新扫描」，它就会出现在下方「汇总表配置与报表生成参数」的下拉框里。"
            action={
              <div className="flex flex-wrap justify-center gap-3">
                <Button variant="primary" disabled={openingTplDir} onClick={() => void openTemplateDir()}>
                  {openingTplDir ? '正在打开…' : '打开模板目录'}
                </Button>
                <Button onClick={() => { onChanged(); refreshDailyTemplates() }}>我已放入，重新扫描</Button>
              </div>
            }
          />
        </Card>
      ) : null}

      {/* 配置卡已抽为独立组件（G9 收尾，见 components/ConfigPanel.tsx）。
          defaultOpen 保留原语义：没手动点过时，「有批次了就自动收起」。 */}
      <ConfigPanel
        defaultOpen={datasets.length === 0}
        templates={templates}
        excluded={data.templatesExcluded}
        templateId={templateId}
        onTemplateId={setTemplateId}
        dailyTemplates={dailyTemplates}
        dailyErr={dailyErr}
        runParams={runParams}
        onSave={save}
        thresholdMm={thresholdMm}
        needTemplate={needTemplate}
        onChanged={onChanged}
      />

      {/* 2026-10-04 R1 修复 F5：补上真实拖放（此前文案承诺拖拽但无处理逻辑） */}
      <Dropzone disabled={uploading} onPick={onPickFiles} onFiles={(files) => { if (files.length) void handleFiles(files) }} />

      {uploading ? (
        <Card className="card-flat">
          <StateBlock tone="loading" title="正在上传并解析文件…" detail="正在读取文件并核对测点；大文件（几万行）解析约需数秒到数十秒，请勿关闭页面" />
        </Card>
      ) : null}

      {uploadNotes.length ? (
        <Card className="card-flat">
          <SectionHead
            title="解析结果"
            extra={<span className="t-body">来自文件本身，非估算</span>}
            action={lastUploadIds.length > 1 ? (
              <Button disabled={validatingAll} onClick={() => void validateAll()}>
                {validatingAll ? '正在校验…' : `校验全部（${lastUploadIds.length} 个）`}
              </Button>
            ) : null}
          />
          <div className="scroll-area max-h-[200px] overflow-y-auto rounded-2 bg-surface2 p-3 font-mono t-xs leading-[1.9] text-muted">
            {uploadNotes.map((n, i) => (<div key={i}>{n}</div>))}
          </div>
        </Card>
      ) : null}

      {validation ? <ValidationPanel result={validation} onOpenDataset={() => onNavigate('home')} /> : null}

      <section>
        <SectionHead
          title="数据批次"
          extra={<span className="t-body">{visibleCount} 个文件 · 共 {fmtSize(datasets.reduce((s, d) => s + d.sizeMb, 0))}</span>}
          action={rows.length ? (
            <div className="ml-auto flex flex-wrap items-center gap-2">
              {selectMode ? (
                <>
                  <span className="t-body">已选 <b>{selectedRows.length}</b> 项</span>
                  <Button onClick={toggleSelectAll}>{allSelected ? '取消全选' : '全选'}</Button>
                  {onGenerateMany ? (
                    <Button
                      variant="primary"
                      disabled={!selectedValidated.length}
                      title={selectedValidated.length
                        ? '把选中的已校验批次逐个提交为报表任务'
                        : '选中的批次里没有已校验项；请先校验再生成'}
                      onClick={batchGenerate}
                    >
                      批量生成报表（{selectedValidated.length}）
                    </Button>
                  ) : null}
                  <Button
                    variant="danger"
                    disabled={!selectedRows.length || deleting}
                    onClick={() => setBatchDeleteOpen(true)}
                  >
                    批量删除{selectedRows.length ? `（${selectedRows.length}）` : ''}
                  </Button>
                  <Button variant="ghost" onClick={exitSelectMode}>退出多选</Button>
                </>
              ) : (
                <Button onClick={() => setSelectMode(true)}>多选</Button>
              )}
            </div>
          ) : null}
        />
        <Card className="card-flat">
          {loading && !datasets.length ? <RowSkeleton rows={3} /> : null}
          {/* 【2026-09-18 审查修正】空态这里原先也叫「选择文件」，与上方上传区的按钮
              同文案同动作、相距约 300px —— 用户会怀疑"这两个是不是不一样"。
              空态 CTA 改用能自述用途的说法，说明文案也不再指向那个同名按钮。
              （注：注释必须放在三元表达式**之外** —— 放进分支位置会变成两个子节点，是语法错误。） */}
          {!loading && !datasets.length ? (
            <StateBlock tone="empty" title="还没有数据批次"
              detail="把 .xlsm / .xlsx 拖到上面的上传区直接选文件；手头没有数据也可以先生成一份合成示例，分钟级跑通全流程。"
              action={
                <div className="flex flex-wrap justify-center gap-3">
                  <Button variant="primary" onClick={onPickFiles}>上传监测数据</Button>
                  <Button disabled={seeding} onClick={() => void seedSample()}>
                    {seeding ? '正在生成…' : '生成示例数据（演练）'}
                  </Button>
                </div>
              } />
          ) : null}
          {/* P0-3 批次检索：批次过百后查找不应靠肉眼滚动 */}
          {datasets.length >= 8 ? (
            <div className="mb-3 flex flex-wrap items-center gap-3">
              <input
                type="search"
                placeholder="按文件名搜索…"
                aria-label="搜索数据批次"
                className="field w-full sm:w-[260px]"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
              />
              {/* 2026-10-17：选项由状态单源派生。原实现在此手写一份
                  `{ value: 'pending', label: '待校验' }` —— 那是**第三份**状态真源
                  （另两份是后端的 CSV 标签表与本侧 constants/status.ts），
                  后端新增状态时它不会跟着变，界面会静默漏掉一个筛选项。 */}
              <Segmented<'all' | DatasetStatus>
                ariaLabel="按状态筛选"
                value={statusFilter}
                onChange={setStatusFilter}
                options={[
                  { value: 'all', label: `全部 ${datasets.length}` },
                  ...DATASET_STATUSES.map((s) => ({ value: s, label: DATASET_STATUS_LABELS[s] })),
                ]}
              />
            </div>
          ) : null}
          {!loading && datasets.length && !filteredRows.length ? (
            <StateBlock tone="empty" title="没有匹配的批次"
              detail="换个关键词，或把状态筛选切回「全部」。"
              action={<Button onClick={() => { setQuery(''); setStatusFilter('all') }}>清除筛选</Button>} />
          ) : null}
          <div ref={listRef} className="flex flex-col">
            {pagedRows.map((d) => (
              <BatchRow
                key={d.id}
                d={d}
                busy={validatingId === d.id}
                projects={projects}
                templateId={templateId}
                deleting={deleting}
                selectable={selectMode}
                selected={selectedIds.includes(d.id)}
                onToggleSelect={toggleSelect}
                onValidate={runValidate}
                onGenerate={handleGenerate}
                generating={generatingIds.includes(d.id)}
                onMap={openMapping}
                onDelete={setPendingDelete}
              />
            ))}
          </div>
          <Pagination
            page={safePage}
            pages={pageCount}
            total={visibleRows.length}
            pageSize={pageSize}
            onPageChange={setPage}
            onPageSizeChange={(size) => { setPageSize(size); setPage(0) }}
          />
        </Card>
      </section>

      {/* P1-5 列映射对话框（已抽为独立组件，见 components/ColumnMapDialog.tsx） */}
      <ColumnMapDialog
        ds={mappingDs}
        mapping={mapping}
        setMapping={setMapping}
        busy={remapping}
        onClose={() => { if (!remapping) setMappingDs(null) }}
        onConfirm={() => void doRemap()}
      />

      <ConfirmDialog
        open={pendingDelete !== null}
        title="删除这个数据批次？"
        confirmLabel="删除"
        busy={deleting}
        onCancel={() => { if (!deleting) setPendingDelete(null) }}
        onConfirm={() => void doDelete()}
      >
        <p className="m-0 text-sm">
          将删除批次 <b>{pendingDelete?.name}</b>（{pendingDelete?.points} 条记录）
          及其上传文件。
        </p>
        <p className="mt-2 mb-0 t-caption">
          已生成的报表任务与交付台账是历史事实，不会随之删除。
          删除会在 5 秒后执行，期间可在底部提示条点「撤销」；窗口结束后不可恢复。
        </p>
      </ConfirmDialog>

      {/* 【W2-2】批量删除：确认 + 5 秒撤销窗口。计数取的是**选中项**，不是列表总数。 */}
      <ConfirmDialog
        open={batchDeleteOpen}
        title={`删除选中的 ${selectedRows.length} 个数据批次？`}
        confirmLabel={`删除 ${selectedRows.length} 个批次`}
        busy={deleting}
        onCancel={() => { if (!deleting) setBatchDeleteOpen(false) }}
        onConfirm={() => void scheduleDelete(selectedRows)}
      >
        <p className="m-0 text-sm">
          将删除选中的 <b>{selectedRows.length}</b> 个批次及其上传文件；
          已生成的报表任务与交付台账是历史事实，不会随之删除。
        </p>
        <p className="mt-2 mb-0 t-caption">
          删除会在 5 秒后执行，期间可在底部提示条点「撤销」整批恢复；窗口结束后不可恢复。
        </p>
      </ConfirmDialog>

      <section className="deferred-section">
        <SectionHead title="数据校验规则" action={<span className="t-body">阈值可在「设置」页调整</span>} />
        <div ref={ruleRef} className="grid gap-4 md:grid-cols-3">
          <RuleCard title="必填列完整性" chip="已启用" chipTone="ok"
            desc="日期、测点编号、本次累计值三列不得为空；缺列的文件会被判为「校验未通过」。" />
          {/* P0-2 后两张卡的 chip/desc 反映真实设置：台账从 settings.pointLedger，
              阈值从 settings.validationRules.thresholdMm —— 硬编码会在客户改了设置后说谎
              （2026-09-25 目视审查：种了 3 点台账/阈值 25.5 后卡片仍写"未建模/30 mm"） */}
          <RuleCard title="测点白名单匹配"
            chip={ledgerCount ? `已登记 ${ledgerCount} 点` : '台账未导入'} chipTone={ledgerCount ? 'ok' : 'warn'}
            desc={ledgerCount
              ? `解析批次时读取「测点编号」列并与台账比对（${ledgerCount} 点）；未登记的判「校验未通过」。`
              : "尚未导入测点台账——可在「设置」页导入；导入后本项真实比对，未导入时不判差。"} />
          <RuleCard title="累计位移阈值" chip={`阈值 ${thresholdMm} mm`} chipTone="ok"
            desc="解析累计值列，|值| ≥ 阈值记为超限提醒（不阻断生成）；可在「设置」页调整。" />
        </div>
      </section>

      {/* 2026-09-18 排版精简：落盘路径属实现细节，收进角标 */}
      <p className="m-0 flex items-center gap-2 t-xs text-muted2">
        <Icons.refresh className="w-3.5 h-3.5" />
        解析结果可直接用于生成报表
        <Hint label="上传的文件存在哪">
          保存在 web/backend/.data/uploads，解析结果落在数据批次记录中。
        </Hint>
      </p>
        </>
      )}
    </div>
  )
}
