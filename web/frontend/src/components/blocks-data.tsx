/**
 * 数据类块：指标卡 / 数据集行 / 文件行 / 骨架屏 / 数值平滑（§234 · A-22 后半从 `blocks.tsx` 平移）。
 *
 * 为什么单独成文件：`blocks.tsx` 原来是 15 个互不相干的 UI 块挤在一个 520 行的文件里
 * （页面级复用件 + 三类语义混在一起）⇒ 拆成「数据 / 面板 / 其余」三块，**只做代码平移**，
 * `blocks.tsx` 保留原导出名并 re-export 本文件的符号 ⇒ 7 个导入点一行都不用改。
 */
import { useEffect, useState, type ReactNode } from 'react'
import { Card, Chip, Icons } from './ui'
import { useCountUp } from '../hooks'
import { datasetStatus, fmtSize } from '../lib/format'
import type { Dataset } from '../types'


/* --------------------------------------------------------------------------- */
/* 指标卡                                                                        */
/* --------------------------------------------------------------------------- */
export function KpiCard({ label, value, unit, foot, footTone = 'muted', bar, barColor, decimals = 0, icon }: {
  label: string
  value: number
  unit: string
  foot: ReactNode
  footTone?: 'muted' | 'ok' | 'warn' | 'danger'
  bar: number
  barColor: string
  decimals?: number
  icon?: ReactNode
}) {
  const shown = useCountUp(value, decimals)
  const toneCls = footTone === 'muted' ? 'text-muted' : `text-${footTone}`
  return (
    <Card hover className="relative flex flex-col gap-3">
      <span className="t-body font-medium text-muted">{label}</span>
      {icon ? <span aria-hidden className="absolute right-5 top-5 flex h-8 w-8 items-center justify-center rounded-[10px] bg-surface2 text-muted md:right-6 md:top-6">{icon}</span> : null}
      <span className="flex items-baseline gap-1.5">
        <b className="metric-kpi !text-[40px]">{shown}</b>
        <span className="text-sm text-muted">{unit}</span>
      </span>
      <span className="h-1 overflow-hidden rounded-full bg-linesoft">
        <i className="block h-full rounded-full transition-[width] duration-progress ease-rise"
           style={{ width: `${bar}%`, background: barColor }} />
      </span>
      <span className={`t-caption ${toneCls}`}>{foot}</span>
    </Card>
  )
}

/* --------------------------------------------------------------------------- */
/* 数据集行                                                                      */
/* --------------------------------------------------------------------------- */
export function DataRow({ dataset, projectLabel, action, showValidated }: {
  dataset: Dataset
  projectLabel: string
  action: ReactNode
  showValidated?: boolean
}) {
  const meta = datasetStatus(dataset.status)
  const bits = [
    projectLabel,
    // 与「数据导入」页同一字段同一措辞（都是解析出的记录条数，不叫"测点"）
    `${dataset.points} 条记录`,
    fmtSize(dataset.sizeMb),
    dataset.missingColumns ? `${dataset.missingColumns} 列缺失映射` : '',
    dataset.unmatchedPoints ? `${dataset.unmatchedPoints} 个未登记测点` : '',
  ].filter(Boolean)

  return (
    <div className="row">
      <div className="row-main">
        <span className="row-name" title={dataset.name}>{dataset.name}</span>
        <span className="row-meta">{bits.join(' · ')}</span>
      </div>
      <div className="row-act">
        <Chip tone={meta.tone}>{meta.label}</Chip>
        {showValidated && dataset.lastValidatedAt ? (
          <span className="hidden t-xs text-muted2 lg:inline">
            校验于 {dataset.lastValidatedAt.slice(11, 16)}
          </span>
        ) : null}
        {action}
      </div>
    </div>
  )
}

/* --------------------------------------------------------------------------- */
/* 文件行                                                                        */
/* --------------------------------------------------------------------------- */
const KIND_ICON = { table: Icons.table, doc: Icons.doc, image: Icons.image } as const

export function FileRow({ name, sizeMb, kind = 'doc', href }: {
  name: string; sizeMb?: number; kind?: 'table' | 'doc' | 'image'; href: string
}) {
  const Icon = KIND_ICON[kind]
  return (
    <a className="file-row" href={href} download>
      <span className="shrink-0 text-muted"><Icon /></span>
      {/* min-w-0 + truncate：窄列下长文件名省略号截断，不再把「下载」按钮挤到换行错位 */}
      <span className="fr-name min-w-0 truncate" title={name}>{name}</span>
      <span className="hidden shrink-0 t-xs text-muted2 sm:inline">{fmtSize(sizeMb)}</span>
      <span className="dl shrink-0">下载 <Icons.arrowRight /></span>
    </a>
  )
}


/** 让「加载中」也有形状：骨架屏而不是转圈空白 */
export function RowSkeleton({ rows = 3 }: { rows?: number }) {
  return (
    <div className="flex flex-col">
      {Array.from({ length: rows }).map((_, i) => (
        <div key={i} className="row">
          <span className="flex flex-1 flex-col gap-2">
            <SkeletonLine w="62%" />
            <SkeletonLine w="38%" h="11px" />
          </span>
        </div>
      ))}
    </div>
  )
}

function SkeletonLine({ w, h = '13px' }: { w: string; h?: string }) {
  return <span className="skel block" style={{ width: w, height: h }} />
}


/** 用 rAF 驱动的进度条平滑跟随（避免 SSE 跳动） */
export function useSmoothNumber(target: number, duration = 700): number {
  const [v, setV] = useState(target)
  useEffect(() => {
    let raf = 0
    const from = v
    const start = performance.now()
    const tick = (now: number) => {
      const p = Math.min(1, (now - start) / duration)
      setV(from + (target - from) * (1 - Math.pow(1 - p, 3)))
      if (p < 1) raf = requestAnimationFrame(tick)
    }
    raf = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(raf)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [target])
  return v
}
