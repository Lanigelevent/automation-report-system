import { memo } from 'react'
import { FIELDS, type Field } from './pointsLogic'
import type { PointGroupItem } from '../types'

const INPUT = 'table-field'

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
