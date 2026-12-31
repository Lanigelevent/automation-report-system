import { useEffect, useMemo, useState } from 'react'
import { Button, Card, Chip, ConfirmDialog, Icons, PageHeader, SectionHead, StateBlock } from '../components/ui'
import { EventLog, ProgressPanel, ResultSummaryBar } from '../components/blocks'
import { TaskDetailSide } from '../components/TaskDetailSide'
import { DroppedParamsNotice } from '../components/DroppedParamsNotice'
import { TaskListPanel } from '../components/TaskListPanel'
import { isTaskRunning } from '../constants/status'
import type { ActionBarConfig } from '../components/Shell'
import { useAsync } from '../hooks'
import { useToast } from '../toast'
import {api, streamTaskEvents} from '../lib/api'
import { fmtDateTime, fmtDuration, outcomeTone, projectName } from '../lib/format'
import {
  estimateEtaSeconds,
  pdfExportLabel,
  resultFacts,
  resultVerdicts,
  taskElapsedSeconds,
  taskHeadline,
  taskStatusView,
  templateDisplayName,
} from '../lib/taskview'
import type { AppData, Task, TaskEvent } from '../types'
import { errorMessage } from '../lib/errors'

interface Props {
  taskId?: string
  data: AppData
  onNavigate: (r: string) => void
  onChanged: () => void
  onRetry: (task: Task) => void
  /** C-6：任务列表批量重跑（每次新建任务；回调内部负责逐条受理与 409 停止）。 */
  onBatchRerun?: (tasks: Task[]) => void | Promise<void>
  /**
   * 列表空态「仅模板运行」入口（W2-1 §4.3）。
   * 可选：既有单测与调用方不传时，空态只保留「去导入数据」，不渲染半套操作。
   */
  onGenerateFromTemplate?: (templateId: string) => void
  setActionBar: (cfg: ActionBarConfig | null) => void
}

interface LogLine { seq: number; level?: string; message?: string; at: string }

export function TaskDetail({ taskId, data, onNavigate, onChanged, onRetry, onBatchRerun, onGenerateFromTemplate, setActionBar }: Props) {
  const toast = useToast()
  const { data: taskList, loading: listLoading, reload: reloadList } = useAsync(() => api.tasks(), [])
  // 显式可空泛型（2026-10-07 审查低#3 收口）：列表视图下 taskId 为空、
  // 请求返回 null 是**合法状态**，不需要 `null as unknown as Task` 双重断言。
  const { data: taskRaw, loading, error, reload } = useAsync<Task | null>(
    () => (taskId ? api.task(taskId) : Promise.resolve(null)),
    [taskId],
  )
  // 切换任务时 useAsync 在 B 返回前仍保留 A 的旧数据：旧任务绝不能当新任务渲染或操作
  // （否则页面显示 A 的信息，而「停止任务」会拿新 taskId 去取消 B）。
  const task = taskRaw && taskRaw.id === taskId ? taskRaw : null

  // `rounds` 来自 SSE progress 事件的 done/total；`roundMarks` 是每次轮次推进的
  // 本地时间戳（ms），仅供 ETA 滑动平均使用（口径见 lib/taskview.estimateEtaSeconds）。
  // 两者都不从 percent 反推 —— 百分比混入打开/保存/PDF 阶段耗时，推出来的 ETA 偏乐观。
  const [live, setLive] = useState<{
    status?: Task['status']
    progress?: number
    stageIndex?: number
    logs: LogLine[]
    times: Record<number, string>
    rounds?: { done: number; total: number }
    roundMarks: number[]
  }>({ logs: [], times: {}, roundMarks: [] })

  /* ---------- 详情模式：报表应用内预览（P1-4，生成→核对不断链） ---------- */
  const [previewUrl, setPreviewUrl] = useState<string | null>(null)
  const [stopOpen, setStopOpen] = useState(false)
  const [stopping, setStopping] = useState(false)

  // 「进行中」的判据取单源（constants/status.isTaskRunning），不在此手写状态名 ——
  // 本文件此前有 3 处同义写法（下同），新增一个非终态时漏一处就是静默不一致。
  const running = task ? isTaskRunning(task.status) : false


  // 订阅事件流：进行中挂载长连接；**终态任务也连一次** —— 后端对终态任务不占线程，
  // 写完历史就 `event: end` 返回（见 api/tasks.py 的 `rt is None` 分支）。
  // 此前终态直接 return，导致「任务已结束」后执行日志恒为空：用户看不到失败前
  // 最后几行日志，只能看到一句「任务已结束」。
  // 2026-10-04 R1 修复 F3：此前 onError 只追加一行「事件流中断」，从不重连——
  // 而页头宣称「支持断线按 seq 续传」。现在实现真重连：cursor 由 onEvent 维护，
  // 中断后按 seq 续传（最多 5 次、退避 1s/2s/3s/4s/5s），兑现宣称的语义。
  // 2026-10-04 R1 修复 F12：日志数组截断至最近 400 条（此前无上限，长任务 O(n) 增长）。
  useEffect(() => {
    if (!taskId || !task) return
    const terminal = !isTaskRunning(task.status)

    setLive({
      status: task.status,
      progress: task.progress,
      stageIndex: task.stageIndex,
      logs: [],
      times: {},
      roundMarks: [],
    })
    const errSeqRef = { n: 0 } // 错误行用负数 seq（与真实事件序号隔离，且互不相同）
    let stopped = false
    let stopFn: (() => void) | null = null
    let lastSeq = 0
    // 【2026-10-06】done 之后不再消费事件。
    // 此前只在**卸载**时置 stopped，故排在 done 之后的 log/progress 仍会被追加 ——
    // 真实场景会发生：后端 `_finish` 之后才落到 socket 的事件、以及断线续传时的
    // 重放，都会带来"尾巴"。用户看到"任务已完成"后日志还在跳动，会怀疑任务没停。
    //
    // ⚠ 只拦 done **之后**的事件，done 自身仍要处理（要触发重拉拿最终产物）。
    // ⚠ 与断线重连的两条语义无冲突：那两条测的是"**未 done 时**仍要能续传"，
    //   而 doneSeen 只在 done 到达后才置位。
    let doneSeen = false

    /**
     * 断线统一处理（onError 与「无终态帧的 EOF」共用）。
     * 用函数声明而非 const：connect 的回调会在运行时回头调用它，函数声明无 TDZ 问题。
     *
     * 三道闸门缺一不可：
     *   · `stopped` —— 组件卸载后不再 setState；
     *   · `doneSeen` —— 主动 abort 触发的 onError 不是中断，不许往已完成任务里写"请刷新"；
     *   · `attempt < 5` —— 退避上限，失败要如实说"请刷新页面"，不能无限刷。
     */
    function onDisconnect(reason: string, attempt: number) {
      // 终态任务的连接是「一次回放」：正常 EOF 就是拿完了，不算中断、不重连。
      if (stopped || doneSeen || terminal) return
      const es = --errSeqRef.n
      const canRetry = attempt < 5
      setLive((prev) => ({
        ...prev,
        logs: [...prev.logs, {
          seq: es, level: 'error',
          message: canRetry
            ? `事件流中断（${reason}），${attempt + 1}s 后按 seq 续传重连…`
            : `事件流中断：${reason}（重连 5 次失败，请刷新页面）`,
          at: new Date().toISOString(),
        }],
      }))
      if (canRetry) {
        window.setTimeout(() => { if (!stopped) connect(lastSeq, attempt + 1) }, 1000 * (attempt + 1))
      }
    }

    const connect = (fromSeq: number, attempt: number) => {
      if (stopped) return
      stopFn = streamTaskEvents(taskId, fromSeq, {
        onEvent: (ev: TaskEvent) => {
          if (doneSeen) return
          if (typeof ev.seq === 'number') lastSeq = ev.seq
          setLive((prev) => {
            const next = { ...prev, logs: prev.logs, times: { ...prev.times } }
            if (ev.kind === 'status' && ev.status) next.status = ev.status
            if (ev.kind === 'stage') {
              next.stageIndex = ev.index ?? 0
              next.progress = ev.percent ?? prev.progress
              next.times = { ...next.times, [ev.index ?? 0]: ev.at.slice(11, 19) }
            }
            if (ev.kind === 'progress') {
              if (typeof ev.percent === 'number') next.progress = ev.percent
              if (typeof ev.done === 'number' && typeof ev.total === 'number' && ev.total > 0) {
                next.rounds = { done: ev.done, total: ev.total }
                // 只在 done **真的推进**时打点：同一轮可能收到多条 progress
                // （中间落盘、提示语），重复打点会把间隔算成 0，ETA 被压成"马上完成"。
                if (ev.done !== prev.rounds?.done) {
                  const at = Date.parse(ev.at)
                  next.roundMarks = [
                    ...prev.roundMarks,
                    Number.isFinite(at) ? at : Date.now(),
                  ].slice(-12)
                }
              }
            }
            if (ev.kind === 'log') {
              const logs = [...prev.logs, { seq: ev.seq, level: ev.level, message: ev.message, at: ev.at }]
              next.logs = logs.length > 400 ? logs.slice(logs.length - 400) : logs
            }
            return next
          })
          if (ev.kind === 'done') {
            doneSeen = true
            // 任务已收尾，主动断开：留着这条长连接只是白耗资源。
            // stopFn 的实现（closed=true + ctrl.abort）幂等，cleanup 里再调一次无副作用。
            stopFn?.()
            reload()
            reloadList()
            onChanged()
          }
        },
        onError: (err) => onDisconnect(errorMessage(err), attempt),
        // 连接**正常 EOF**但没收到 `event: end` 终态帧，同样是中断：
        // 后端进程重启 / 反向代理掐断长连接时 fetch 流读到的就是 done=true，
        // lib/api 走 onEnd 而非 onError。此前调用方没接 onEnd ⇒ 进度条永久卡住、
        // 无提示也无重连（用户以为任务挂死）。终态由 done 事件的 `doneSeen` 区分，
        // 两条断线路径共用 onDisconnect，避免语义分叉。
        onEnd: () => onDisconnect('连接已断开', attempt),
      })
    }
    connect(0, 0)
    return () => { stopped = true; stopFn?.() }
    // 仅在任务身份/状态切换时重连，避免每次事件都重建连接
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [taskId, task?.id, task?.status])

  /* ---------- 移动端吸附栏：按任务状态给出唯一主操作 ---------- */
  useEffect(() => {
    // 列表模式（无 taskId）不挂吸附栏：列表自己有空态主按钮，底部再常驻一条
    // 「去导入数据」是重复且误导的（此前实测任务列表页底部一直显示它）。
    if (!taskId) {
      setActionBar(null)
      return
    }
    if (!task) {
      // 详情加载中：等任务到了再决定主操作，别先闪一条「去导入数据」。
      setActionBar(null)
      return
    }
    if (running) {
      setActionBar({
        label: '停止任务',
        variant: 'quiet',
        onClick: () => setStopOpen(true),
      })
      return
    }
    setActionBar({
      label: '下载报表',
      disabled: !task.files.length,
      onClick: () => {
        const first = task.files[0]
        if (first) window.location.href = api.taskFileUrl(task.id, first.name)
      },
    })
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [task?.id, task?.status, task?.files.length, running])

  const merged = useMemo(() => {
    if (!task) return null
    // 服务端一旦给出**终态**就以它为准：live 里的状态来自事件流，比任务真正结束略滞后。
    // 若继续优先用 live.status，跑完的那一瞬间时间线会残留一个"当前步"、完成数少 1
    // （2026-09-17 审计实测：结束后约 1 秒内是 当前1/完成4/待0，之后才自纠）。
    const settled = !isTaskRunning(task.status)
    return {
      ...task,
      status: settled ? task.status : (live.status ?? task.status),
      progress: settled ? task.progress : (live.progress ?? task.progress),
      stageIndex: settled ? task.stageIndex : (live.stageIndex ?? task.stageIndex),
    }
  }, [task, live])

  const handleCancel = async () => {
    if (!taskId || stopping) return
    setStopping(true)
    try {
      await api.cancelTask(taskId)
      toast.show('已发送停止指令，将在安全点结束', 'warn')
      setStopOpen(false)
      reload()
    } catch (err) {
      toast.show(errorMessage(err), 'error')
    } finally {
      setStopping(false)
    }
  }

  /* ---------- 任务列表模式 ---------- */
  // 列表态与它的全部编排（检索 / 盘点 / 清空确认）已下沉到 TaskListPanel（2026-10-17 K3）。
  // 页面仍持有 taskList：详情模式的 SSE 收尾要 reloadList() 拿最终产物，两模式共享同一份。
  if (!taskId) {
    return (
      <TaskListPanel
        items={taskList?.items ?? []}
        loading={listLoading}
        projects={data.projects}
        onNavigate={onNavigate}
        onChanged={onChanged}
        onReload={reloadList}
        templates={data.templates}
        onGenerateFromTemplate={onGenerateFromTemplate}
        onBatchRerun={onBatchRerun}
      />
    )
  }

  /* ---------- 详情模式 ---------- */
  if (loading && !merged) {
    return <Card className="card-flat"><StateBlock tone="loading" title="正在读取任务…" /></Card>
  }
  if (error || !merged) {
    return (
      <Card className="card-flat">
        <StateBlock tone="error" title="任务读取失败" detail={error ?? '任务不存在'}
          action={<Button variant="primary" onClick={() => onNavigate('task')}>返回任务列表</Button>} />
      </Card>
    )
  }

  const statusMeta = taskStatusView(merged)
  const stages = merged.stages ?? []
  const pct = Math.round(merged.progress)
  const currentStage = stages[Math.min(merged.stageIndex, Math.max(0, stages.length - 1))]
  // 内部 ID 不该直接摊给用户：能解析出名字就显示名字（2026-09-17 审计）
  const datasetName = data.datasets.find((d) => d.id === merged.datasetId)?.name ?? ''
  // 模板名 / PDF 状态 / 耗时三段口径已抽到 lib/taskview（可单测，见 taskview.test.ts）。
  // ⚠ 这里**不能**用 useMemo：它位于上面那几个提前 return 之后，属"条件调用 Hook"——
  // 首渲染（loading 分支）与次渲染（详情分支）的 hook 数量不一致，React 会直接抛错**白屏**。
  // 这个坑是 2026-09-17 用真实点击探针实测抓到的（详情页整页空白），故留下警示。
  const templateLabel = templateDisplayName(merged, data.templates)
  // PDF 状态如实映射后端事实：「请求了但跳过」绝不能显示成成功。
  const pdfLabel = pdfExportLabel(merged)
  // 阶段时间来自**后端回放的事件流**，因此终态任务也有值；运行中再用 SSE 的最新值覆盖。
  const stageTimes = { ...(merged.stageTimes ?? {}), ...live.times }
  const elapsed = taskElapsedSeconds(merged)
  const outcome = merged.result ? outcomeTone(merged.result.outcome) : null
  /* 【W2-1 §4.4】轮次与 ETA：只认 SSE 真实推进的 done/total。
     未知（还没收到轮次事件、或任务已结束）就不显示 —— 界面不猜一个数出来。 */
  const rounds = running ? live.rounds ?? null : null
  const etaSec = rounds ? estimateEtaSeconds(live.roundMarks, rounds.done, rounds.total) : null
  const etaText = !rounds
    ? null
    : etaSec === null
      ? '剩余时间估算中…'
      : etaSec <= 0
        ? '最后一轮收尾中'
        : `预计还需约 ${fmtDuration(etaSec)}`

  return (
    <div className="flex flex-col gap-6 md:gap-8">
      <PageHeader
        eyebrow={`报表任务 · ${projectName(data.projects, merged.projectId)}`}
        title={merged.title}
        description={`${fmtDateTime(merged.createdAt)} 开始 · ${merged.datasetId
          ? `数据批次 ${datasetName || '已不可用'}`
          : (merged.templateId ? '直接用汇总表生成（未导入现场数据）' : '模板信息已不可用')}`}
        status={(
          <Chip tone={statusMeta.tone}>
            {running ? <span className="dot dot--pulse" /> : null}
            {statusMeta.label}
          </Chip>
        )}
        actions={(
          <div className="hidden items-center gap-2 md:flex">
            {running ? (
              <Button variant="danger" icon={<Icons.stop />} onClick={() => setStopOpen(true)}>停止任务</Button>
            ) : (
              <Button variant="quiet" icon={<Icons.refresh />} onClick={() => onRetry(merged)}>重新执行</Button>
            )}
            {merged.files[0] ? (
              <a className="btn btn-primary" href={api.taskFileUrl(merged.id, merged.files[0].name)} download>
                <Icons.download />下载报表
              </a>
            ) : (
              <Button variant="primary" disabled>下载报表</Button>
            )}
          </div>
        )}
      />

      <ProgressPanel
        title={running ? '正在生成报表' : taskHeadline(merged.status, merged.result)}
        percent={pct}
        stepText={
          running
            ? `第 ${Math.min(merged.stageIndex + 1, stages.length)} / ${stages.length} 步 · ${currentStage?.name ?? '准备中'}`
            : merged.result?.summary?.[0] ?? '—'
        }
        running={running}
        simulated={merged.simulated}
        rounds={rounds}
        eta={etaText}
        footer={
          <>
            <span>开始 <b className="text-ink">{merged.startedAt ? merged.startedAt.slice(11, 19) : '—'}</b></span>
            <span>耗时 <b className="text-ink">{elapsed ? fmtDuration(elapsed) : '—'}</b></span>
            <span>输出 <b className="text-ink">{merged.files.length} 个文件</b></span>
            {outcome ? <span className={outcome.cls}>结论 <b>{outcome.label}</b></span> : null}
          </>
        }
      />

      <TaskDetailSide
        merged={merged}
        stages={stages}
        times={stageTimes}
        running={running}
        templateLabel={templateLabel}
        pdfLabel={pdfLabel}
        onPreview={setPreviewUrl}
      />

      {/* 【W2-1 §4.4】完成后的结果总览：把「执行结论」与「结果摘要」合并为一张卡，
          减少滚动、一眼看完。running 时不显示 —— 半程数字不是"结果"。 */}
      {!running && merged.result ? (
        <ResultSummaryBar
          title="执行结果"
          facts={resultFacts(merged)}
          verdicts={resultVerdicts(merged.result.summary)}
        />
      ) : null}

      {/* P1-4 报表应用内预览：生成→核对不断链（PDF 由浏览器内建查看器渲染）。
          「在本页预览」按钮在右侧「输出文件」卡里，这里只负责承载 iframe。 */}
      {previewUrl ? (
        <Card className="card-flat">
          <SectionHead
            title="报表预览"
            action={<Button variant="quiet" onClick={() => setPreviewUrl(null)}>关闭预览</Button>}
          />
          <iframe
            src={previewUrl}
            title="报表预览"
            className="h-[70vh] w-full rounded-1 border border-line bg-white"
          />
        </Card>
      ) : null}

      {/* 值级丢弃留痕（2026-10-06）。位置紧跟「执行结果」——它是对本次运行结果的
          重要修正说明，不该藏在页尾日志里让用户找不到。 */}
      <DroppedParamsNotice dropped={merged.droppedParams} />

      {/* 执行结论（原有卡片保留向后兼容，内容合并到上方「执行结果」） */}
      {merged.result?.summary?.length ? (
        <Card className="card-flat">
          <SectionHead title="执行结论（详细）" extra={<span className="t-body">来自后端执行结果</span>} />
          <ul className="m-0 list-none p-0">
            {merged.result.summary.map((line, i) => (
              <li key={i} className="flex gap-2.5 py-1.5 text-sm text-ink2">
                <span className="text-muted2">·</span>
                <span>{line}</span>
              </li>
            ))}
          </ul>
        </Card>
      ) : null}

      <EventLog logs={live.logs} />

      <ConfirmDialog
        open={stopOpen}
        title="停止这个任务？"
        confirmLabel="停止任务"
        tone="danger"
        busy={stopping}
        onConfirm={() => void handleCancel()}
        onCancel={() => { if (!stopping) setStopOpen(false) }}
      >
        会向任务发送停止指令，任务将在当前安全点结束后停止；已写入的中间结果与已有历史记录都会保留。
      </ConfirmDialog>
    </div>
  )
}
