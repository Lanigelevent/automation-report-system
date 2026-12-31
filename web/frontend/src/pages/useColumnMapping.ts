import { useState } from 'react'
import { api } from '../lib/api'
import { errorMessage } from '../lib/errors'
import { SEMANTIC_FIELDS, emptySemanticMap } from '../constants/semanticFields'
import type { SemanticField } from '../constants/semanticFields'
import type { Dataset, SharedDataKey } from '../types'

interface MappingOpts {
  toast: ReturnType<typeof import('../toast').useToast>
  onChanged: (scope?: SharedDataKey[]) => void
}

/** 列映射对话框状态与重新解析动作（2026-12-31 自 ImportData.tsx 抽出，纯搬移）。 */
export function useColumnMapping({ toast, onChanged }: MappingOpts) {
  /** P1-5 列映射：现场列名不一致时的自救通道（不再要求回改源文件） */
  const [mappingDs, setMappingDs] = useState<Dataset | null>(null)
  // 语义列键集合由单源派生（此前手写 { date, point, value } 字面量）
  const [mapping, setMapping] = useState<Record<SemanticField, string>>(() => emptySemanticMap())
  const [remapping, setRemapping] = useState(false)
  const openMapping = (d: Dataset) => {
    const saved = d.columnMap ?? {}
    const suggest = d.suggestedMap ?? {}
    // 优先级：已保存的 columnMap 压过 suggestedMap（现场确认过的映射更权威）
    const next = {} as Record<SemanticField, string>
    for (const k of SEMANTIC_FIELDS) next[k] = saved[k] ?? suggest[k] ?? ''
    setMapping(next)
    setMappingDs(d)
  }
  const doRemap = async () => {
    const d = mappingDs
    if (!d) return
    setRemapping(true)
    try {
      const r = await api.remapDataset(d.id, mapping)
      setMappingDs(null)
      const out = r.dataset
      toast.show(`已按映射重新解析：${out.points} 条记录 · ${out.missingColumns} 列缺失 · ${out.overLimit} 条超限，请重新校验`, 'ok')
      onChanged()
    } catch (err) {
      toast.show(`重新解析失败：${errorMessage(err)}`, 'error')
    } finally {
      setRemapping(false)
    }
  }

  return { mappingDs, setMappingDs, mapping, setMapping, remapping, openMapping, doRemap }
}
