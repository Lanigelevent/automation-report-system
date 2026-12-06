/**
 * 面板类块：校验结果 / 进度面板 / 进度环 / 结果摘要条 / 时间线 / 事件日志
 * （§234 · A-22 后半从 `blocks.tsx` 平移）。
 *
 * 共同点：都读「运行态」那几样东西（percent / stageIndex / result / logs），
 * 与数据类块（纯展示行）分属两种变更节奏 ⇒ 拆开后改一处不用在 520 行里找。
 */
import type { CSSProperties, ReactNode } from 'react'
import { Button, Card, Chip, Icons, SectionHead } from './ui'
import { useCountUp } from '../hooks'
import { useToast } from '../toast'
import { api } from '../lib/api'
import { checkTone } from '../lib/format'
import type { ResultFact } from '../lib/taskview'
import type { StageDef, TaskStatus, ValidationResult } from '../types'
import { errorMessage } from '../lib/errors'


/* --------------------------------------------------------------------------- */
/* 校验结果                                                                      */
/* --------------------------------------------------------------------------- */
export function ValidationPanel({ result, onOpenDataset }: {
  result: ValidationResult; onOpenDataset?: () => void
}) {
  // 【2026-10-06】Chip 文案与判据修正（主理人授权，只改文案不顺手重构）。
  //
  // 改前：<Chip tone="bad">{result.anomalies.length} 项阻断</Chip>
  // 改后按 fail 项数（真正的"阻断"）措辞，且**无 fail 项时不说"0 项阻断"** ——
  // 那个措辞在确实没有阻断项时自相矛盾（"0 项阻断"到底是坏了还是没坏？）。
  //
  // ⚠ 为什么不能用 anomalies.length 当"阻断数"（实测 backend/validator.py L130-133）：
  //   anomalies = [c for c in checks if c["status"] != "ok"] —— **warn 也算**！
  //   而只有 status == "fail" 才真正阻断（ok 的定义是 `not failed`）。
  //   故原文案在"3 项告警 + 0 项失败"时会显示「3 项阻断」，把**告警说成阻断**，
  //   比"0 项阻断"更容易误导 —— 用户以为生成不了，实际只是需要复核。
  const failCount = result.checks.filter((c) => c.status === 'fail').length
  const warnCount = result.checks.filter((c) => c.status === 'warn').length
  return (
    <Card className="card-flat">
      <SectionHead
        title="校验结果"
        extra={<span className="t-body">{result.checkedAt.slice(11, 19)} 完成</span>}
        action={
          result.ok
            ? (
              <Chip tone={warnCount > 0 ? 'warn' : 'ok'}>
                {warnCount > 0 ? `通过 · ${warnCount} 项告警` : '全部通过'}
              </Chip>
            )
            : (
              <Chip tone="bad">
                {failCount > 0 ? `${failCount} 项未通过` : '后端判定未通过'}
              </Chip>
            )
        }
      />
      <div className="flex flex-col">
        {result.checks.map((c) => {
          const tone = checkTone(c.status)
          return (
            <div key={c.key} className="row">
              <div className="row-main">
                <span className="t-title">{c.label}</span>
                <span className="row-meta !font-cjk">{c.detail}</span>
              </div>
              <div className="row-act"><Chip tone={c.status === 'ok' ? 'ok' : c.status === 'warn' ? 'warn' : 'bad'}>{tone.label}</Chip></div>
            </div>
          )
        })}
      </div>
      {!result.ok && onOpenDataset ? (
        <div className="mt-4">
          <Button variant="danger" onClick={onOpenDataset}>处理异常</Button>
        </div>
      ) : null}
    </Card>
  )
}

/* --------------------------------------------------------------------------- */
/* 进度面板（深色焦点区）                                                          */
/* --------------------------------------------------------------------------- */
export function ProgressPanel({ title, percent, stepText, running, simulated, footer, action, rounds, eta }: {
  title: string
  percent: number
  stepText: string
  running: boolean
  simulated?: boolean
  footer: ReactNode
  action?: ReactNode
  /** 已执行轮次 / 总轮次（来自 SSE `progress` 事件的 done/total）。不知道就不传。 */
  rounds?: { done: number; total: number } | null
  /** 预计剩余时间的**已格式化**文案（口径见 `lib/taskview.estimateEtaSeconds`）。 */
  eta?: string | null
}) {
  const shown = useCountUp(percent, 0, 700)
  return (
    <div className="progress-panel">
      <div className="flex items-center justify-between gap-5">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2.5 text-[20px] font-semibold tracking-[-.02em]">
            {title}
            {simulated ? <span className="chip chip-warn">沙箱模拟</span> : null}
          </div>
          <div className="mt-1.5 text-sm text-muted">{stepText}</div>
          {running && eta ? (
            <div className="mt-1 t-caption text-muted" data-testid="progress-eta">{eta}</div>
          ) : null}
        </div>
        {/* 运行中改用进度环（W2-1 §4.4）：环心百分比，环下轮次。
            结束态仍用大号数字 —— 结果页要的是"多少"而不是"进行到哪"。 */}
        {running ? (
          <ProgressRing percent={percent} shown={shown}
            label={rounds ? `${rounds.done} / ${rounds.total} 轮` : undefined} />
        ) : (
          <div className="metric-xl">{shown}%</div>
        )}
      </div>
      <div className="track mt-5"><i style={{ '--progress': Math.max(0, Math.min(100, percent)) / 100 } as CSSProperties} /></div>
      <div className="mt-4 flex flex-wrap items-center gap-x-6 gap-y-2 text-sm text-muted">
        {footer}
        {action ? <span className="ml-auto">{action}</span> : null}
      </div>
      {/* 播报值必须与**屏幕上那个数字**同源。此前大号数字走 useCountUp 插值，
          这里却写真实 percent —— 同一时刻屏幕与播报是两个数（审计实测 73% vs 100%）。
          一个界面元素只能有一个真值，故两者都用 shown。 */}
      {running ? (
        <span className="sr-only" role="status">
          报表正在生成，当前进度 {shown}%
          {rounds ? `，已跑 ${rounds.done} / ${rounds.total} 轮` : ''}
        </span>
      ) : null}
    </div>
  )
}

/**
 * 进度环（W2-1 §4.4）。
 *
 * 为什么单独成组件而不是内联 SVG：环的几何（半径/线宽/viewBox）与数值层叠
 * 是纯展示细节，抽出来才能在 `blocks.test.tsx` 里直接断言"环真的按 percent 收放"，
 * 而不必渲染整张任务详情页。
 *
 * ⚠ 视觉与播报同源：环的周长偏移用真实 `percent`（过渡动画由 CSS 承担），
 *   环心数字用 `shown`（count-up 插值后的值），与 ProgressPanel 的大号数字一致。
 */
export function ProgressRing({ percent, shown, label }: {
  percent: number
  /** 与 ProgressPanel 大号数字同源的 count-up 值（字符串，已格式化）。 */
  shown: string
  label?: string
}) {
  const radius = 46
  const circumference = 2 * Math.PI * radius
  const clamped = Math.max(0, Math.min(100, percent))
  const offset = circumference * (1 - clamped / 100)
  return (
    <div className="progress-ring" role="img"
         aria-label={`当前进度 ${shown}%${label ? `，已跑 ${label}` : ''}`}>
      <svg className="progress-ring-svg" viewBox="0 0 108 108" aria-hidden="true" focusable="false">
        <circle className="progress-ring-track" cx="54" cy="54" r={radius} />
        <circle className="progress-ring-fill" cx="54" cy="54" r={radius}
          strokeDasharray={circumference} strokeDashoffset={offset} />
      </svg>
      <span className="progress-ring-value">
        <b>{shown}%</b>
        {label ? <em>{label}</em> : null}
      </span>
    </div>
  )
}

/* --------------------------------------------------------------------------- */
/* 结果摘要条（完成后的"一眼结论"）                                                 */

/**
 * 结果摘要条（W2-1 §4.4）：只陈列**后端已给出的事实**（`lib/taskview.resultFacts`），
 * 外加值级回读 / 限差判定的结论首行（`resultVerdicts`）。
 *
 * ⚠ 不造「本期列数 / 新增行数」——`RunResult` 不含这两个字段，编不出来就不能显示
 *   （理由与留档见 `lib/taskview.ts::resultFacts` 的 docstring）。
 * ⚠ 两类内容都为空时返回 null：旧任务没有这些字段，不渲染一个空壳条。
 */
export function ResultSummaryBar({ facts, verdicts, title = '结果摘要' }: {
  facts: ResultFact[]
  verdicts: Array<{ label: string; text: string }>
  /** 卡片标题：任务详情页把「执行结论」并入本卡时改叫「执行结果」。 */
  title?: string
}) {
  if (!facts.length && !verdicts.length) return null
  const toneCls = (tone?: ResultFact['tone']) => {
    if (tone === 'ok') return 'text-ok'
    if (tone === 'warn') return 'text-warn'
    if (tone === 'bad') return 'text-danger'
    return 'text-ink'
  }
  return (
    <Card className="card-flat">
      <SectionHead title={title} extra={<span className="t-body">来自本次运行结果</span>} />
      <div className="flex flex-wrap gap-x-10 gap-y-4">
        {facts.map((f) => (
          <div key={f.label} className="flex min-w-[96px] flex-col gap-1">
            <span className="t-xs text-muted">{f.label}</span>
            <b className={`text-sm font-semibold ${toneCls(f.tone)}`}>{f.value}</b>
          </div>
        ))}
      </div>
      {verdicts.length ? (
        <div className="mt-4 flex flex-col gap-1.5 border-t border-line pt-3">
          {verdicts.map((v) => (
            <p key={v.label} className="m-0 t-xs leading-relaxed text-muted">
              <b className="text-ink2">{v.label}</b> · {v.text}
            </p>
          ))}
        </div>
      ) : null}
    </Card>
  )
}

/* --------------------------------------------------------------------------- */
/* 执行步骤时间线                                                                 */
/* --------------------------------------------------------------------------- */
export function Timeline({ stages, stageIndex, status, times }: {
  stages: StageDef[]
  stageIndex: number
  status: TaskStatus
  times: Record<number, string>
}) {
  const finished = status === 'succeeded'
  return (
    <Card className="card-flat">
      <SectionHead
        title="执行步骤"
        extra={<span className="t-body">共 {stages.length} 个步骤 · 已完成 {Math.min(stageIndex, stages.length)} 个</span>}
      />
      <div className="flex flex-col">
        {stages.map((s, i) => {
          const done = i < stageIndex || (finished && i === stageIndex - 1)
          const current = status === 'running' && i === stageIndex
          const cls = done ? 'is-done' : current ? 'is-current' : 'is-todo'
          const stamp = times[i]
          return (
            <div key={s.key} className={`tl-row ${cls}`}>
              <span className={`tl-dot ${current ? 'is-current text-blue' : done ? 'text-ok' : 'text-muted2'}`}>
                {done ? <Icons.check /> : current ? <Icons.ring /> : <Icons.todo />}
              </span>
              <span className="tl-name">{s.name}</span>
              {/* 【§336d · C】右侧这一栏**只放时刻**，不再重复「已完成」。
                  实测基线：5 行步骤右侧是 5 个「已完成」，而左侧绿勾已经表达了同一件事
                  （勾 = 完成），那 5 个字纯占位、还让右栏看起来像一列可点的按钮。
                  改法：已完成 ⇒ 有时刻就只显示时刻；无时刻（时刻表未回填，旧任务）
                  就留空 —— 左侧绿勾 + 卡片头「已完成 N 个」已经把"完成"说清楚了。
                  ⚠ 只删**冗余**、不删信息：进行中 / 等待中**照旧带文字**（蓝环只表示
                  "当前"，"等待中"根本没有图标语义，删了就真丢信息）。 */}
              <span className="tl-time">
                {done ? (stamp || '')
                  : current ? (stamp ? `${stamp} · 进行中` : '进行中')
                    : '等待中'}
              </span>
            </div>
          )
        })}
      </div>
    </Card>
  )
}

/** 执行日志（FR-11 实时反馈 + FR-16 运维动作：复制 / 打开日志目录）。
 *
 * 桌面版面板的运行日志有「复制 / 清空 / 打开日志目录」三个动作；这里落两个：
 *   · 复制      —— 排障时最常见的下一步（贴进工单/邮件）；
 *   · 打开日志目录 —— 本任务的日志同时会落到磁盘（core 的 _disk_log），
 *                     只在界面上滚动是找不到"三天前那次"的。
 * 「清空」不做：这里清掉的只是当前视图，而任务事件流是**证据**，不留一键抹掉的入口。
 */
export function EventLog({ logs }: { logs: Array<{ seq: number; level?: string; message?: string; at: string }> }) {
  const toast = useToast()
  if (!logs.length) return null

  const copyAll = async () => {
    const text = logs
      .map((l) => `${(l.at || '').slice(11, 19)} [${l.level || 'info'}] ${l.message || ''}`)
      .join('\n')
    try {
      await navigator.clipboard.writeText(text)
      toast.show(`已复制 ${logs.length} 条日志`, 'ok')
    } catch (err) {
      toast.show(`复制失败：${errorMessage(err)}（可手动选中复制）`, 'error')
    }
  }

  const openLogDir = async () => {
    try {
      const r = await api.openFolder('logs')
      toast.show(`已打开：${r.opened}`, 'ok')
    } catch (err) {
      toast.show(errorMessage(err), 'error')
    }
  }

  return (
    <Card className="card-flat">
      <SectionHead
        title="执行日志"
        extra={
          <span className="flex flex-wrap items-center gap-2">
            <span className="t-body">{logs.length} 条</span>
            <Button variant="quiet" onClick={() => void copyAll()}>复制日志</Button>
            <Button variant="quiet" onClick={() => void openLogDir()}>打开日志目录</Button>
          </span>
        }
      />
      <div className="scroll-area max-h-[260px] overflow-y-auto rounded-2 bg-surface2 p-3 font-mono t-xs leading-[1.7]">
        {logs.map((l) => (
          <div key={l.seq} className={l.level === 'error' ? 'text-danger' : l.level === 'warn' ? 'text-warn' : 'text-muted'}>
            <span className="text-muted2">{l.at.slice(11, 19)}</span> {l.message}
          </div>
        ))}
      </div>
    </Card>
  )
}
