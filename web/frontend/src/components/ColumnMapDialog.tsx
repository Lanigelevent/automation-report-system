/**
 * 列映射对话框（客户评审 P1-5 的「自救通道」）。
 *
 * 【2026-10-16 G9】从 `pages/ImportData.tsx` 抽出 —— 该页原为 832 行巨型组件，
 * 本对话框自成一个内聚单元（三列指认 → 重新解析）。抽出只做 **JSX 平移**、
 * 不改写任何结构，故 DOM 逐字不变（缩进变化在 JSX 里会被折叠为单个空格，不影响渲染）。
 * state 与提交逻辑仍由页面持有，本组件只是展示 + 回调。
 */
import type { Dispatch, SetStateAction } from 'react'

import { SEMANTIC_FIELDS, semanticColumnLabel } from '../constants/semanticFields'
import type { SemanticField } from '../constants/semanticFields'
import type { Dataset } from '../types'
import { ConfirmDialog } from './ui'

export function ColumnMapDialog({
  ds, mapping, setMapping, busy, onClose, onConfirm,
}: {
  /** 正在映射的批次；null = 对话框关闭 */
  ds: Dataset | null
  mapping: Record<SemanticField, string>
  setMapping: Dispatch<SetStateAction<Record<SemanticField, string>>>
  busy: boolean
  onClose: () => void
  onConfirm: () => void
}) {
  return (
    <ConfirmDialog
      open={ds !== null}
      title="列映射（把实际表头指认为必填列）"
      confirmLabel="按映射重新解析"
      tone="primary"
      busy={busy}
      // 文案写着「至少指认一列」，按钮却一直可点 —— 没指认就点会直接失败。
      confirmDisabled={!(ds?.headers?.length) || !SEMANTIC_FIELDS.some((k) => mapping[k])}
      onCancel={onClose}
      onConfirm={onConfirm}
    >
      <p className="m-0 mb-3 text-sm">
        批次「{ds?.name}」的必填列未能自动识别。请从检测到的表头中指认对应列
        （至少指认一列；留空的语义列按"缺失"处理）：
      </p>
      {(ds?.headers?.length ?? 0) ? (
        <div className="flex flex-col gap-3">
          {SEMANTIC_FIELDS.map((key) => {
            const label = semanticColumnLabel(key)
            return (
              <label key={key} className="flex items-center gap-3 text-sm">
                <span className="w-[110px] shrink-0 t-title">{label}</span>
                <select
                  aria-label={label}
                  className="field min-w-0 flex-1"
                  value={mapping[key]}
                  onChange={(e) => setMapping((m) => ({ ...m, [key]: e.target.value }))}
                >
                  <option value="">（未指认）</option>
                  {(ds?.headers ?? []).filter(Boolean).map((h) => (
                    <option key={h} value={h}>
                      {h}{ds?.suggestedMap?.[key] === h ? '（建议）' : ''}
                    </option>
                  ))}
                </select>
              </label>
            )
          })}
        </div>
      ) : (
        <p className="m-0 t-caption">本批次没有保存表头清单（较早版本上传），请删除后重新上传。</p>
      )}
      <p className="mt-3 mb-0 t-caption">
        重新解析后所有统计仍来自文件本身；批次会回到「待校验」，请重新校验确认。
      </p>
    </ConfirmDialog>
  )
}
