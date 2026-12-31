/**
 * 报表任务**列表模式**（无 taskId 时的整页内容）。
 *
 * 【为什么单独成组件（2026-10-17 K3 拆分）】原先与详情模式同住 `pages/TaskDetail.tsx`
 * （605 行）。两者共用甚少：列表侧真正需要的只是「任务数组 + 项目表」，
 * 却因此把 5 个只服务列表的状态（盘点/确认框/忙碌/在跑计数/搜索词）与两组
 * 请求编排（盘点刷新、清空）全压在页面作用域里，详情路径读起来要在 200 行
 * 无关代码之间跳。拆出后页面只剩编排，本文件自带全部列表态。
 *
 * 【DOM 等价】搬移时 JSX 逐字保留（含注释），仅把 `data.templates.length` 的
 * stagger 依赖改为 `items.length` —— stagger 是**列表行**的入场动画，
 * 原依赖模板数是早期复制粘贴的残留，行数变化才是该触发重排的信号。
 */
import { useEffect, useMemo, useState } from 'react'
import { Button, Card, Chip, ConfirmDialog, Icons, PageHeader, Pagination, SectionHead, StateBlock } from './ui'
import { RowSkeleton } from './blocks'
import { isTaskRunning } from '../constants/status'
import { useStagger } from '../hooks'
import { useToast } from '../toast'
import { api } from '../lib/api'
import { fmtDateTime, fmtSize, projectName } from '../lib/format'
import { taskStatusView } from '../lib/taskview'
import { errorMessage } from '../lib/errors'
import type { AppData, PurgeInventory, Task } from '../types'

interface Props {
  /** 任务列表（由页面持有的 useAsync 提供，详情模式的 SSE 收尾也靠它重拉）。 */
  items: Task[]
  loading: boolean
  projects: AppData['projects']
  onNavigate: (r: string) => void
  onChanged: () => void
  /** 清空后重拉列表（页面的 reloadList）。 */
  onReload: () => void
  /**
   * 【W2-1 §4.3】空态直达「仅模板运行」：把 U3 入口前移到「还没有任务」处。
   * 不传则整块不渲染（独立单测只测清空流程时不必构造模板数据）。
   */
  templates?: AppData['templates']
  onGenerateFromTemplate?: (templateId: string) => void
  /** C-6：批量重跑选中的历史任务（每次新建任务，不覆盖历史记录）。 */
  onBatchRerun?: (tasks: Task[]) => void | Promise<void>
}

export function TaskListPanel({
  items, loading, projects, onNavigate, onChanged, onReload,
  templates = [], onGenerateFromTemplate, onBatchRerun,
}: Props) {
  const toast = useToast()
  // 【W2-1】空态里的汇总表选择：与工作台同一个口径 —— 显式下拉，不替用户选第一个
  const [emptyTplId, setEmptyTplId] = useState('')
  const tplOptions = templates.filter((t) => t.exists !== false)
  const effEmptyTpl = emptyTplId || tplOptions[0]?.id || ''

  /* ---------- 清空全部记录（破坏性操作） ----------
     触发：需要先拿到**真实盘点**才允许点开（无事可清时按钮置灰）。
     反馈：确认框内列出确切条数 → 执行后 toast 报出实际删除量 → 列表与共享数据一并刷新。 */
  // P0-3 对齐：任务列表检索（客户评审指出批次有检索而任务没有）
  const [taskQuery, setTaskQuery] = useState('')
  const [page, setPage] = useState(0)
  const [pageSize, setPageSize] = useState(50)
  const [inv, setInv] = useState<PurgeInventory | null>(null)
  // 盘点读取失败与「正在读取」必须可区分：此前失败也置 null，按钮永久置灰且提示
  // 「正在读取可清空内容…」，用户以为还在加载。
  const [invErr, setInvErr] = useState(false)
  const [purgeOpen, setPurgeOpen] = useState(false)
  const [purging, setPurging] = useState(false)
  // 「正在执行任务」警告必须用**打开确认框当下**的任务状态：
  // 页面级的任务列表可能是陈旧快照（此前实测把已交付任务警告成"执行中"），
  // 双向都会误导这个不可逆操作 —— 所以打开时与盘点一起重新拉一次任务列表。
  const [purgeRunningCount, setPurgeRunningCount] = useState(0)
  const [selected, setSelected] = useState<Set<string>>(new Set())
  const [batchBusy, setBatchBusy] = useState(false)

  const refreshInv = useMemo(() => async () => {
    try {
      setInv(await api.maintenanceRecords())
      setInvErr(false)
    } catch {
      setInv(null)          // 取不到就不做无依据的破坏
      setInvErr(true)
    }
  }, [])
  useEffect(() => { void refreshInv() }, [refreshInv])

  const filteredItems = useMemo(() => {
    const q = taskQuery.trim().toLowerCase()
    return q ? items.filter((t) => (t.title || '').toLowerCase().includes(q)) : items
  }, [items, taskQuery])
  const pageCount = Math.max(1, Math.ceil(filteredItems.length / pageSize))
  const safePage = Math.min(page, pageCount - 1)
  const pagedItems = filteredItems.slice(safePage * pageSize, (safePage + 1) * pageSize)
  const listRef = useStagger<HTMLDivElement>([pagedItems.length])
  useEffect(() => { setPage(0) }, [taskQuery])
  useEffect(() => { if (page !== safePage) setPage(safePage) }, [page, safePage])
  useEffect(() => {
    setSelected((prev) => {
      if (!prev.size) return prev
      const live = new Set(items.map((t) => t.id))
      const next = new Set([...prev].filter((id) => live.has(id)))
      return next.size === prev.size ? prev : next
    })
  }, [items])

  const toggleSelect = (id: string) => {
    setSelected((prev) => {
      const next = new Set(prev)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })
  }

  const runBatchRerun = async () => {
    const chosen = items.filter((t) => selected.has(t.id))
    if (!chosen.length || !onBatchRerun || batchBusy) return
    setBatchBusy(true)
    try {
      await onBatchRerun(chosen)
      setSelected(new Set())
    } finally {
      setBatchBusy(false)
    }
  }

  const openPurge = async () => {
    // 打开前刷新计数：确认框里的数字必须是当下的
    const inventory = await api.maintenanceRecords().then((v) => { setInv(v); return v }).catch(() => null)
    await api.tasks()
      .then((r) => {
        const list = r.items ?? []
        setPurgeRunningCount(list.filter((t) => isTaskRunning(t.status)).length)
      })
      .catch(() => { setPurgeRunningCount(0) })
    if (inventory === null) {
      // 盘点拿不到就不弹框（不做无依据的破坏），但必须出声 —— 静默 return 会让
      // 「点重试」看起来毫无反应。
      setInvErr(true)
      toast.show('读取盘点失败，未执行清空；请稍后重试', 'error')
      return
    }
    setPurgeOpen(true)
  }

  const runPurge = async () => {
    setPurging(true)
    try {
      const res = await api.purgeRecords()
      setPurgeOpen(false)
      toast.show(res.message, 'ok')
      await refreshInv()
      onReload()
      onChanged()
    } catch (err) {
      toast.show(`清空失败：${errorMessage(err)}`, 'error')
    } finally {
      setPurging(false)
    }
  }

  return (
    <div className="flex flex-col gap-6 md:gap-8">
      <PageHeader
        eyebrow="报表任务 · 执行队列与历史"
        title="报表任务"
        description="进度会自动更新；网络短暂中断后接着显示，不用重新打开。"
        actions={items.length ? (
          <Button variant="primary" icon={<Icons.plus />} onClick={() => onNavigate('import')}>去创建任务</Button>
        ) : undefined}
      />

      <Card className="card-flat">
        <SectionHead
          title="全部任务"
          extra={<span className="t-body">{items.length} 个</span>}
          action={
            <div className="ml-auto flex flex-wrap items-center gap-3">
              {/* 列表为空时不显示「去创建任务」：空状态块里已有同一目的地的主按钮
                  （「去导入数据」）。两个按钮相隔几十像素却做同一件事，
                  用户会以为它们不同 —— 留一个更清楚。有任务时才作为头部快捷入口保留。 */}

              {/* 「清空全部记录」是**不可逆**的破坏性动作，此前与左侧
                  「去创建任务」同为普通描边按钮，只在文案上区分 ⇒ 视觉层级把两者
                  摆在同一位阶（实测基线截图：两个按钮边框色、字号完全一致）。
                  改两处：① 与「去创建任务」之间加一条竖直分隔线，先声明"这是另一组"；
                  ② 给按钮补垃圾桶图标，让"删除"在扫视时就被认出来（文案仍是唯一
                  语义来源，图标 aria-hidden，不改变可访问名）。
                  样式仍走 `btn-danger`（danger 描边 + 悬停填充），不改成实心红 ——
                  破坏性操作在常态下不该抢过主操作，只在悬停时加重。 */}
              <span aria-hidden className="hidden h-5 w-px shrink-0 bg-linesoft sm:block" />
              {/* 触发条件：取不到盘点、或盘点显示已无可清空 → 置灰并说明原因 */}
              <Button
                variant="danger"
                className="px-3.5 py-2 text-xs leading-[1.5]"
                icon={<Icons.trash />}
                disabled={purging || (!inv && !invErr) || Boolean(inv?.empty)}
                title={invErr ? '读取盘点失败，点此重试'
                  : !inv ? '正在读取可清空内容…'
                    : inv.empty ? '当前没有可清空的记录' : undefined}
                onClick={() => void openPurge()}
              >
                清空全部记录
              </Button>
            </div>
          }
        />
        {onBatchRerun && items.length ? (
          <div className="mb-3 flex flex-wrap items-center gap-2">
            <Button
              disabled={!selected.size || batchBusy}
              onClick={() => void runBatchRerun()}
            >
              {batchBusy ? '正在提交…' : `批量重跑${selected.size ? `（${selected.size}）` : ''}`}
            </Button>
            {selected.size ? (
              <Button variant="quiet" onClick={() => setSelected(new Set())}>清空选择</Button>
            ) : null}
            <span className="t-caption text-muted">已选 {selected.size} 个任务</span>
          </div>
        ) : null}
        {loading && !items.length ? <RowSkeleton rows={2} /> : null}
        {!loading && !items.length ? (
          <StateBlock tone="empty" title="还没有任务"
            detail="在「数据导入」页校验通过后点「生成报表」即可创建任务；如果只想把汇总表再追加一期（并按运行参数导出 PDF），不需要现场数据，选好汇总表直接运行即可。"
            action={(
              <div className="flex flex-wrap items-center justify-center gap-2">
                <Button variant="primary" onClick={() => onNavigate('import')}>去导入数据</Button>
                {onGenerateFromTemplate ? (
                  <>
                    {tplOptions.length > 1 ? (
                      <select
                        aria-label="选择汇总表（直接用汇总表生成）"
                        className="rounded-1 border border-line bg-surface2 px-3 py-2.5 text-sm outline-none transition-colors duration-base focus:border-blue"
                        value={effEmptyTpl}
                        onChange={(e) => setEmptyTplId(e.target.value)}
                      >
                        {tplOptions.map((t) => (
                          <option key={t.id} value={t.id}>{t.name}</option>
                        ))}
                      </select>
                    ) : null}
                    <Button
                      disabled={!effEmptyTpl}
                      title={effEmptyTpl
                        ? '用这份汇总表追加数据并按当前运行参数导出 PDF，不需要先上传现场数据'
                        : '没有可用汇总表：请先把 .xlsm 放进模板目录（导入页有「打开模板目录」）'}
                      onClick={() => { if (effEmptyTpl) onGenerateFromTemplate(effEmptyTpl) }}
                    >
                      直接用汇总表生成
                    </Button>
                  </>
                ) : null}
              </div>
            )} />
        ) : null}
        {items.length >= 8 ? (
          <div className="mb-3">
            <input
              type="search"
              placeholder="按标题搜索任务…"
              aria-label="搜索报表任务"
              className="field w-full md:w-[320px]"
              value={taskQuery}
              onChange={(e) => setTaskQuery(e.target.value)}
            />
          </div>
        ) : null}
        <div ref={listRef} className="flex flex-col">
          {pagedItems.map((t) => {
            const meta = taskStatusView(t)
            const StatusIcon = t.status === 'succeeded'
              ? Icons.checkCircle
              : isTaskRunning(t.status)
                ? Icons.refresh
                : t.status === 'failed'
                  ? Icons.alert
                  : Icons.clock
            return (
              <div key={t.id} className="row deferred-row">
                {onBatchRerun ? (
                  <input
                    type="checkbox"
                    className="h-6 w-6 shrink-0 accent-blue"
                    aria-label={`选择任务：${t.title}`}
                    checked={selected.has(t.id)}
                    onChange={() => toggleSelect(t.id)}
                  />
                ) : null}
                <span className={`row-status-icon is-${meta.tone}`} aria-hidden="true">
                  <StatusIcon className="h-5 w-5" />
                </span>
                <div className="row-main">
                  <span className="row-name">{t.title}</span>
                  <span className="row-meta">
                    {projectName(projects, t.projectId)} · {fmtDateTime(t.createdAt)}
                    {t.simulated ? ' · 沙箱模拟' : ' · WPS 直连'}
                  </span>
                </div>
                <div className="row-act">
                  <Chip tone={meta.tone}>
                    {meta.label}
                  </Chip>
                  {/* **已交付**的任务不再显示百分比。
                      实测基线：已完成的任务右侧是「已交付 100%」并排 —— 两个词说的是
                      同一件事（终态 + 跑满），占位却等于一行进度信息。百分比只在
                      「没跑满」的时候有信息量（跑到哪了 / 停在哪了）⇒ 只对 succeeded
                      隐藏；失败 / 停止 / 超时待收尾的百分比是**真实信息**（用户据此判断
                      卡在哪一步），照旧显示。判据锚点见 TaskListPanel.test.tsx
                      「已交付不出现百分比」。 */}
                  {t.status === 'succeeded' ? null : (
                    <span className="hidden t-xs text-muted2 sm:inline">{t.progress}%</span>
                  )}
                  {/* 行内「查看」每行一个 ⇒ 可访问名必须带任务标题，
                      否则读屏用户连按 Tab 只听到「查看、查看、查看」（J4 的类锚点盯着这层）。 */}
                  <Button aria-label={`查看：${t.title}`} onClick={() => onNavigate(`task/${t.id}`)}>查看</Button>
                </div>
              </div>
            )
            })}
        </div>
        {items.length > 0 && filteredItems.length === 0 ? (
          <StateBlock
            tone="empty"
            title="没有匹配的任务"
            detail={`没有标题包含「${taskQuery.trim()}」的任务。`}
            action={<Button onClick={() => setTaskQuery('')}>清除搜索</Button>}
          />
        ) : null}
        <Pagination
          page={safePage}
          pages={pageCount}
          total={filteredItems.length}
          pageSize={pageSize}
          onPageChange={setPage}
          onPageSizeChange={(size) => { setPageSize(size); setPage(0) }}
        />
      </Card>

      {purgeOpen ? (
        <ConfirmDialog
          open
          title="清空全部记录？"
          confirmLabel="清空全部记录"
          busy={purging}
          onCancel={() => { if (!purging) setPurgeOpen(false) }}
          onConfirm={() => void runPurge()}
        >
          <p className="m-0 mb-3">
            将<strong>永久删除</strong>以下内容，且<strong>不可撤销</strong>
            {inv ? '：' : '（正在读取计数…）'}
          </p>
          {inv ? (
            <ul className="m-0 mb-4 flex list-none flex-col gap-1 p-0">
              <li>· 报表任务 <b>{inv.records.tasks}</b> 条</li>
              <li>· 数据批次 <b>{inv.records.datasets}</b> 条</li>
              <li>· 交付记录 <b>{inv.records.reports}</b> 条</li>
              <li>· 在监项目 <b>{inv.records.projects}</b> 个</li>
              <li>· 上传件 <b>{inv.files.uploads}</b> 个文件（{fmtSize(inv.files.uploadMb)}）</li>
              <li>· 报表产物 <b>{inv.files.artifacts}</b> 个文件（{fmtSize(inv.files.artifactMb)}）</li>
            </ul>
          ) : null}
          <p className="m-0 mb-3">
            <b>不会</b>删除：外观与校验规则等设置、exe 旁的 <code>backups/</code> 备份，
            以及你自己放在其它目录的汇总表。
          </p>
          {purgeRunningCount ? (
            <p className="m-0 text-warn">
              ⚠ 当前有 <b>{purgeRunningCount}</b> 个任务在排队或执行中：清空会删掉它们的记录，
              但<b>不会停止</b>正在进行的 WPS 操作，其产物可能在稍后重新出现在数据目录。
              建议等任务结束再清空。
            </p>
          ) : null}
        </ConfirmDialog>
      ) : null}
    </div>
  )
}
