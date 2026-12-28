import { useEffect, useRef, useState, type CSSProperties } from 'react'
import { Button, Card, Chip, Icons, PageHeader, SectionHead, StateBlock } from '../components/ui'
import { DataRow, KpiCard, RowSkeleton } from '../components/blocks'
import { OnboardingGuide } from '../components/OnboardingGuide'
import { RerunPeriodDialog } from '../components/RerunPeriodDialog'
import type { ActionBarConfig } from '../components/Shell'
import { useStagger } from '../hooks'
import { useToast } from '../toast'
import {exportDashboard} from '../lib/api'
import { fmtRelative, hourGreeting, projectName, today } from '../lib/format'
import type { AppData, Dataset, Report } from '../types'
import { errorMessage } from '../lib/errors'

interface Props {
  data: AppData
  onGenerate: (dataset: Dataset) => void
  /**
   * 【2026-10-23 · U3】「仅模板」运行入口（**不导入现场数据**）。
   *
   * 为什么必须有（真实用户审查 F3 · 上手成本的总闸门）：此前 Web 端**唯一**的建任务
   * 入口挂在「数据批次」行上 ⇒ 用户即使已拿着汇总表 + 日报表，也必须先上传一个
   * 现场数据文件（或点「生成示例数据」）才能跑通主线 ⇒ 纯流程摩擦。
   */
  onGenerateFromTemplate: (templateId: string) => void
  /**
   * 【2026-10-24 · §96】「重跑某一期」：回到该期之前的状态，把该期**及其后续期次**
   * 整段重跑（期与期之间是增量依赖链）；该期之前的数据不变。
   */
  onRerunPeriod: (templateId: string, round: number) => void
  onNavigate: (route: string) => void
  setActionBar: (cfg: ActionBarConfig | null) => void
  /**
   * 【W1-6】命令面板 / 快捷键送来的意图（`template`=聚焦「直接用汇总表生成」，
   * `rerun`=直接打开「重跑某一期」对话框）。消费后回调 `onIntentHandled` 清空，
   * 否则 App 每次重渲染都会把对话框重新弹出来。
   */
  intent?: 'template' | 'rerun' | null
  onIntentHandled?: () => void
  /**
   * 【W2-1 §4.2】首次使用三步引导是否显示（状态由 App 持有：
   * 命令面板的「重新查看上手引导」与这里的「跳过」必须是同一份状态）。
   */
  showOnboarding?: boolean
  /** 跳过引导（App 负责写 localStorage，刷新后不再出现） */
  onDismissOnboarding?: () => void
  /** 引导第 ③ 步：生成示例数据并直接建任务（仅沙箱模式在引导里开放） */
  onSampleRun?: () => Promise<void>
}

export function Dashboard({
  data, onGenerate, onGenerateFromTemplate, onRerunPeriod, onNavigate, setActionBar,
  intent = null, onIntentHandled,
  showOnboarding = false, onDismissOnboarding, onSampleRun,
}: Props) {
  const { stats, datasets, projects, reports, loading, error, templates } = data
  const toast = useToast()
  const [busyId, setBusyId] = useState<string | null>(null)
  const [exporting, setExporting] = useState(false)
  // 【U3】仅模板运行选用的汇总表（**显式**下拉，不替用户做选择）
  const [tplId, setTplId] = useState('')
  // 【2026-10-24 · §96】「重跑某一期」对话框的开关
  const [rerunOpen, setRerunOpen] = useState(false)
  const tplOptions = (templates ?? []).filter((t) => t.exists !== false)
  const effTplId = tplId || tplOptions[0]?.id || ''
  const selectRef = useRef<HTMLSelectElement | null>(null)

  // 仪表盘是只读总览页，没有唯一的「下一步」，因此不挂底部吸附栏
  useEffect(() => { setActionBar(null) }, [setActionBar])

  /* 【W1-6】命令面板 / 快捷键意图：
     · `rerun`  → 直接打开「重跑某一期」（对话框内还要选期次并确认，不是"一点就跑"）；
     · `template` → 把焦点送到「汇总表」下拉（不替用户按生成，避免一次误按键就开跑 WPS）。
     两种情况都**立即**清空意图：否则 App 的任何重渲染都会把对话框再弹一次。 */
  useEffect(() => {
    if (!intent) return
    if (!effTplId) {
      toast.show('没有可用的汇总表：请先把 .xlsm 放进模板目录', 'warn')
      onIntentHandled?.()
      return
    }
    if (intent === 'rerun') {
      setRerunOpen(true)
      onIntentHandled?.()
    } else {
      onIntentHandled?.()
      requestAnimationFrame(() => selectRef.current?.focus())
    }
  }, [intent, effTplId, toast, onIntentHandled])

  const pending = datasets.filter((d) => d.status !== 'validated').concat(
    datasets.filter((d) => d.status === 'validated'),
  ).slice(0, 4)
  const latest = reports.slice(0, 3)

  const kpiRef = useStagger<HTMLDivElement>([stats?.totalDatasets, loading])
  const listRef = useStagger<HTMLDivElement>([pending.map((d) => d.id).join(','), loading])
  const reportRef = useStagger<HTMLDivElement>([latest.map((r) => r.id).join(','), loading])

  const handleGenerate = async (dataset: Dataset) => {
    setBusyId(dataset.id)
    try {
      await onGenerate(dataset)
    } finally {
      setBusyId(null)
    }
  }

  /**
   * 导出总览 —— **这是真导出**：后端按真实数据生成 CSV，浏览器落盘。
   *
   * 曾经的实现是 `toast.show('总览已导出（占位演示）', 'ok')`：用**成功语气**回报一个
   * 什么都没发生的操作，用户会去找那个根本不存在的文件。这属于"假成功"，
   * 本项目 K8 红线明令禁止，也与「任何数据面都不允许静默空白」同一来由。
   *
   * 现在三种结果都如实说：
   *   · 失败 → 明确报错（不吞异常、不假装成功）
   *   · 成功且有条目 → 报出**真实行数**
   *   · 成功但零条目 → 明确警告"仅表头"，而不是庆祝
   */
  const handleExport = async () => {
    setExporting(true)
    try {
      const { blob, filename, rows } = await exportDashboard()
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = filename
      document.body.appendChild(a)
      a.click()
      a.remove()
      // 稍后再回收：立刻 revoke 在部分浏览器上会把刚发起的下载掐掉
      setTimeout(() => URL.revokeObjectURL(url), 10_000)
      if (rows > 0) toast.show(`总览已导出 · ${rows} 行`, 'ok')
      else toast.show('总览已导出，但当前没有可导出的记录（只有表头）', 'warn')
    } catch (err) {
      toast.show(`导出失败：${errorMessage(err)}`, 'error')
    } finally {
      setExporting(false)
    }
  }

  if (error) {
    return (
      <Card className="card-flat">
        <StateBlock
          tone="error"
          title="无法加载工作台数据"
          detail={error}
          action={<Button variant="primary" onClick={() => window.location.reload()}>重新加载</Button>}
        />
      </Card>
    )
  }

  return (
    <div className="flex flex-col gap-6 md:gap-8">
      <PageHeader
        eyebrow={`工作台 · ${today()}`}
        title={`${hourGreeting()}，今日概览`}
        description={stats
          ? `${stats.monitoredProjects ? `${stats.monitoredProjects} 个在监项目 · ` : ''}${stats.totalDatasets} 个数据批次 · 校验通过率 ${stats.validatedRatio}%`
          : '正在读取项目概况…'}
        actions={(
          <Button variant="quiet" icon={<Icons.download />} disabled={exporting} onClick={() => void handleExport()}>
            {exporting ? '正在导出…' : '导出总览'}
          </Button>
        )}
      />

      {/* 主路径单独成卡：选模板与生成是同一个动作，低频操作退到下方。 */}
      <section className="flow-card" aria-label="生成新报表">
        <div className="flex flex-col gap-5 lg:flex-row lg:items-center lg:justify-between">
          <div className="flex items-start gap-4">
            <span className="flow-icon"><Icons.doc className="h-6 w-6" /></span>
            <div className="flex min-w-0 flex-col gap-1">
              <h2 className="m-0 text-[19px] font-semibold tracking-[-.02em]">从汇总表生成新报表</h2>
              <p className="m-0 max-w-[56ch] text-sm leading-relaxed text-muted">
                选择一份汇总表，直接追加数据（是否导出 PDF 由当前运行参数决定）；不需要先上传现场数据。
              </p>
            </div>
          </div>
          <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
            <select
              ref={selectRef}
              aria-label="汇总表（直接用汇总表生成用）"
              className="field min-w-0 sm:w-[240px]"
              value={effTplId}
              onChange={(e) => setTplId(e.target.value)}
              disabled={!tplOptions.length}
            >
              {tplOptions.length === 0 ? <option value="">（没有可用汇总表）</option> : null}
              {tplOptions.map((t) => (
                <option key={t.id} value={t.id}>{t.name}</option>
              ))}
            </select>
            <Button
              variant="primary"
              icon={<Icons.plus />}
              disabled={!effTplId}
              onClick={() => void onGenerateFromTemplate(effTplId)}
              title="直接用这份汇总表追加数据并按当前运行参数导出 PDF，不需要先上传现场数据"
            >
              直接用汇总表生成
            </Button>
          </div>
        </div>
        <div className="mt-4 flex flex-wrap items-center gap-x-4 gap-y-2 border-t border-blue/10 pt-3">
          <span className="t-caption text-muted">需要修正某一期？</span>
          <Button
            variant="ghost"
            className="!min-h-8 !px-2 !py-1 t-caption"
            disabled={!effTplId}
            onClick={() => setRerunOpen(true)}
            title="回到某一期之前的状态，把该期及其后续期次重跑（该期之前的数据不变）"
          >
            重跑某一期
          </Button>
        </div>
      </section>

      {/* 【W2-1 §4.2】首启三步引导：横幅式（不遮罩），可跳过；判据全部取真实扫描结果 */}
      {showOnboarding && onDismissOnboarding ? (
        <OnboardingGuide
          templateCount={tplOptions.length}
          datasetCount={datasets.length}
          engine={data.engine}
          onSampleRun={onSampleRun ?? (async () => {})}
          onNavigate={onNavigate}
          onDismiss={onDismissOnboarding}
        />
      ) : null}

      <div ref={kpiRef} className="grid grid-cols-2 gap-3 md:grid-cols-4 md:gap-4">
        <KpiCard
          label="待处理数据" value={stats?.pendingDatasets ?? 0} unit="批"
          foot={stats?.pendingToday ? `其中 ${stats.pendingToday} 批今日新增` : '暂无今日新增批次'}
          footTone={stats?.pendingToday ? 'warn' : 'muted'}
          bar={Math.min(100, (stats?.pendingDatasets ?? 0) * 12)} barColor="rgb(var(--c-warn))"
          icon={<Icons.clock className="h-4 w-4" />}
        />
        <KpiCard
          label="生成中报表" value={stats?.runningTasks ?? 0} unit="份"
          foot={stats?.runningTasks ? '任务队列执行中' : '当前无排队任务'}
          bar={Math.min(100, (stats?.runningTasks ?? 0) * 34)} barColor="rgb(var(--c-blue))"
          icon={<Icons.refresh className="h-4 w-4" />}
        />
        <KpiCard
          label="累计已交付" value={stats?.deliveredThisWeek ?? 0} unit="份"
          foot="自动登记交付台账"
          footTone="ok"
          bar={Math.min(100, (stats?.deliveredThisWeek ?? 0) * 12)} barColor="rgb(var(--c-ok))"
          icon={<Icons.checkCircle className="h-4 w-4" />}
        />
        <KpiCard
          label="超限预警" value={stats?.overLimit ?? 0} unit="处"
          foot={stats?.overLimit ? '需现场复核确认' : '全部测点在阈值内'}
          footTone={stats?.overLimit ? 'danger' : 'muted'}
          bar={Math.min(100, (stats?.overLimit ?? 0) * 8)} barColor="rgb(var(--c-danger))"
          icon={<Icons.alert className="h-4 w-4" />}
        />
      </div>

      <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_420px]">
        <Card className="card-flat">
          <SectionHead
            title="待处理数据"
            action={<button className="link" onClick={() => onNavigate('import')}>共 {datasets.length} 批 · 全部</button>}
          />
          {loading && !datasets.length ? <RowSkeleton rows={3} /> : null}
          {!loading && !datasets.length ? (
            <StateBlock tone="empty" title="暂无数据批次"
              detail={'上传原始监测数据后，这里会出现可生成报表的批次。'
                + '只想让汇总表再追加一期？用上方「直接用汇总表生成」，不用上传现场数据。'}
              action={(
                <div className="flex flex-wrap items-center justify-center gap-2">
                  <Button variant="primary" onClick={() => onNavigate('import')}>去导入数据</Button>
                  <Button variant="ghost" disabled={!effTplId}
                          onClick={() => void onGenerateFromTemplate(effTplId)}>
                    直接用汇总表生成（不导入现场数据）
                  </Button>
                </div>
              )} />
          ) : null}
          <div ref={listRef} className="flex flex-col">
            {pending.map((d) => (
              <DataRow
                key={d.id}
                dataset={d}
                projectLabel={projectName(projects, d.projectId)}
                action={
                  d.status === 'validated' ? (
                    <Button variant="primary" disabled={busyId === d.id}
                            aria-label={`${busyId === d.id ? '已排队' : '生成报表'}：${d.name}`}
                            onClick={() => void handleGenerate(d)}>
                      {busyId === d.id ? '已排队' : '生成报表'}
                    </Button>
                  ) : (
                    <Button variant="ghost" aria-label={`${d.status === 'failed' ? '处理异常' : '去校验'}：${d.name}`}
                            onClick={() => onNavigate('import')}>
                      {d.status === 'failed' ? '处理异常' : '去校验'}
                    </Button>
                  )
                }
              />
            ))}
          </div>
        </Card>

        {/* 【2026-09-18 统一风格】此前这里是 `Card dark` —— 内容区里唯一的深色模块，
            与四张 KPI 卡、待处理数据卡分属两套视觉语言。用户明确要求「数据质量模块
            应当和其他模块风格统一」→ 改为与其他模块完全一致的白面卡
            （同一个 Card 基类：白底 + 1px 描边 + --sh-0，同圆角、同内距），
            只保留 64px 的大数字作为它自己的层级来源（不再是靠换底色）。
            因此这里不再需要任何 on-dark 专用类（text-white / text-ondarkmuted /
            rule-dark / link-on-dark）—— 它们在浅底上都是错的。 */}
        <Card>
          <SectionHead title="数据质量" />
          <div className="flex items-center gap-5">
            <div className="quality-ring" style={{ '--quality': `${stats?.validatedRatio ?? 0}%` } as CSSProperties}>
              <span>
                <b className="metric !text-[26px]">{stats ? stats.validatedRatio.toFixed(1) : '0.0'}%</b>
                <small className="t-caption text-muted">通过率</small>
              </span>
            </div>
            <div className="min-w-0">
              <div className="text-[15px] font-semibold">累计校验通过率</div>
              <p className="m-0 mt-1 t-caption leading-relaxed text-muted">全部在监项目的实时汇总，异常批次会同步出现在待处理列表中。</p>
            </div>
          </div>
          <div className="rule my-4" />
          <div className="flex flex-col gap-2.5">
            {[
              ['数据批次总数', `${stats?.totalDatasets ?? 0} 批`],
              ['待处理批次', `${stats?.pendingDatasets ?? 0} 批`],
              ['执行中任务', `${stats?.runningTasks ?? 0} 个`],
              ['超限预警', `${stats?.overLimit ?? 0} 处`],
            ].map(([k, v]) => (
              <div key={k} className="mini-row">
                <span className="text-muted">{k}</span>
                <span className="mv">{v}</span>
              </div>
            ))}
          </div>
          <div className="mt-4">
            <button className="link" onClick={() => onNavigate('import')}>查看校验明细</button>
          </div>
        </Card>
      </div>

      <section className="deferred-section">
        <SectionHead
          title="最近交付"
          action={<button className="link" onClick={() => onNavigate('task')}>查看全部任务</button>}
        />
        {loading && !latest.length ? <RowSkeleton rows={2} /> : null}
        <div ref={reportRef} className="grid gap-4 md:grid-cols-3">
          {latest.map((r: Report) => {
            const meta = r.status === 'delivered'
              ? { label: '已交付', tone: 'ok' as const }
              : r.status === 'warning'
                ? { label: '需复核', tone: 'warn' as const }
                : { label: '未交付', tone: 'bad' as const }
            return (
              <Card key={r.id} hover className="flex cursor-pointer flex-col gap-3"
                    onClick={() => onNavigate(r.taskId ? `task/${r.taskId}` : 'task')}>
                <div className="flex items-start justify-between gap-3">
                  <span className="row-file-icon !h-9 !w-9" aria-hidden="true"><Icons.doc className="h-[18px] w-[18px]" /></span>
                  <Icons.chevronRight className="card-arrow mt-1 h-4 w-4 text-muted2" />
                </div>
                <span className="t-title">{r.title}</span>
                <span className="row-meta">
                  {projectName(projects, r.projectId)} · {fmtRelative(r.deliveredAt)}
                </span>
                <span className="mt-auto flex items-center justify-between gap-3 pt-1">
                  <Chip tone={meta.tone}>{meta.label}</Chip>   {/* §387：原先写死 `ok/warn` 反推（此处输入只有 succeeded/cancelled 恰好对，但映射将来加 bad 就会静默错色） */}
                  <span className="t-caption font-medium text-blue">打开</span>
                </span>
              </Card>
            )
          })}
          {!loading && !latest.length ? (
            <Card className="card-flat md:col-span-3">
              <StateBlock tone="empty" title="还没有交付记录"
                detail="生成第一份报表后，交付记录会自动出现在这里。" />
            </Card>
          ) : null}
        </div>
      </section>

      {/* 【2026-10-24 · §96】「重跑某一期」对话框 */}
      <RerunPeriodDialog
        templateId={effTplId}
        open={rerunOpen}
        onClose={() => setRerunOpen(false)}
        onConfirm={(round) => onRerunPeriod(effTplId, round)}
      />
    </div>
  )
}
