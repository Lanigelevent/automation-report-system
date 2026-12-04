/**
 * 语义列（必填列）的**前端单一事实源**（2026-10-16，方案 G5）。
 *
 * 为什么要有它：`date / point / value` 这三个语义列此前在 4 处各写一份
 * （ImportData 的 useState 类型与初值、setMapping 的对象字面量、列标签数组、
 * lib/api 的 remapDataset 签名），新增第四条列时只能靠人肉全库搜 —— 没有机制拦得住漏改。
 *
 * 与后端的关系：后端对应单源在 `web/backend/app/semantic_fields.py`。两个进程无法直接
 * import 共享，故由 `tools/_verify_semantic_fields.py` 做**双向一致性守卫**：任一侧
 * 多/少一个语义列、或标签不一致即判红。
 *
 * ⚠ 只放**枚举与展示文案**，不放解析规则（token 词表属后端职责）。
 */

/** 全部语义列（顺序即界面展示顺序）。新增语义列**只改这一行**（另需同步后端单源）。 */
export const SEMANTIC_FIELDS = ['date', 'point', 'value'] as const

/** 语义列联合类型（由数组派生，避免与上面各写一份而漂移）。 */
export type SemanticField = (typeof SEMANTIC_FIELDS)[number]

/** 语义列 → 中文名（与后端 `FIELD_LABELS` **逐字一致**，守卫会核对）。 */
export const SEMANTIC_FIELD_LABELS: Record<SemanticField, string> = {
  date: '日期',
  point: '测点编号',
  value: '本次累计值',
}

/** 列选择器标签（中文名 + 「列」后缀），如「日期列」。 */
export function semanticColumnLabel(key: SemanticField): string {
  return `${SEMANTIC_FIELD_LABELS[key]}列`
}

/** 三个语义列全空的映射（state 初值）；键集合由单源派生，不手写字面量。 */
export function emptySemanticMap(): Record<SemanticField, string> {
  return Object.fromEntries(SEMANTIC_FIELDS.map((k) => [k, ''])) as Record<SemanticField, string>
}
