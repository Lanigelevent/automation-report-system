/** 逐测点参数页的**纯编辑逻辑**（无 React / 无网络，便于行为判据直接覆盖）。

单列出来的原因：这些规则是产品语义（空 = 不覆盖、只提交改动、批量填充只填空的），
塞进组件里就只能靠"看界面点一下"验，回归了也没人知道。
*/
import type { PointGroupItem, PointSaveItem } from '../types'

export type Field = 'noiseMin' | 'noiseMax' | 'alarm' | 'step'
export type EditMap = Record<string, PointSaveItem>

export const FIELDS: ReadonlyArray<{ key: Field; label: string; hint: string }> = [
  { key: 'noiseMin', label: '噪声下限', hint: '单期随机变化的下限' },
  { key: 'noiseMax', label: '噪声上限', hint: '单期随机变化的上限' },
  { key: 'alarm', label: '报警线', hint: '累计偏差超过它就被拉回' },
  { key: 'step', label: '修正步长', hint: '每次修正按此步长向上取整' },
]

/** 键用 JSON 串而不是 `表|块|点号`：点号里出现分隔符会用碰撞，参数会串到另一个测点。 */
export function rowKey(sheet: string, p: PointGroupItem): string {
  return JSON.stringify([sheet, p.block, p.pointId])
}

export function pickItem(p: PointGroupItem, sheet: string): PointSaveItem {
  return {
    sheet,
    block: p.block,
    pointId: p.pointId,
    noiseMin: p.noiseMin,
    noiseMax: p.noiseMax,
    alarm: p.alarm,
    step: p.step,
  }
}

export function sameAsOrigin(a: PointSaveItem, p: PointGroupItem): boolean {
  return a.noiseMin === p.noiseMin && a.noiseMax === p.noiseMax
    && a.alarm === p.alarm && a.step === p.step
}

/** 改一个字段；回到原始值就把该点从 edits 里删掉（不提交 = 不改动）。 */
export function withEdit(
  edits: EditMap,
  key: string,
  origin: PointGroupItem,
  sheet: string,
  field: Field,
  value: number | null,
): EditMap {
  const cur = edits[key] ?? pickItem(origin, sheet)
  const next: PointSaveItem = { ...cur, sheet, [field]: value }
  const out = { ...edits }
  if (sameAsOrigin(next, origin)) delete out[key]
  else out[key] = next
  return out
}

/** 解析输入框。空串 = 不覆盖；非有限数（含 `NaN` / `Infinity`）一律拒绝，不让它进 edits。 */
export function parseField(raw: string): { value: number | null; error: string | null } {
  const s = raw.trim()
  if (!s) return { value: null, error: null }
  const n = Number(s)
  if (!Number.isFinite(n)) return { value: null, error: '请输入有效数字' }
  return { value: n, error: null }
}

export function fmt(v: number | null | undefined): string {
  return v === null || v === undefined ? '' : String(v)
}

export function isConfigured(p: PointGroupItem, edits: EditMap, sheet: string): boolean {
  const cur = edits[rowKey(sheet, p)] ?? p
  return FIELDS.some((f) => cur[f.key] !== null && cur[f.key] !== undefined)
}

/** 搜索：点号或副键包含关键字（大小写不敏感）；只看已配置时叠加过滤。 */
export function filterPoints(
  points: PointGroupItem[],
  sheet: string,
  edits: EditMap,
  query: string,
  onlyConfigured: boolean,
): PointGroupItem[] {
  const q = query.trim().toLowerCase()
  return points.filter((p) => {
    if (onlyConfigured && !isConfigured(p, edits, sheet)) return false
    if (!q) return true
    return p.pointId.toLowerCase().includes(q)
      || p.subKeys.some((k) => String(k).toLowerCase().includes(q))
  })
}

/** 批量填充：**默认只填空的点**，避免把用户已经精心设好的值无声盖掉。 */
export function bulkFill(
  points: PointGroupItem[],
  sheet: string,
  draft: Partial<Record<Field, number | null>>,
  onlyEmpty: boolean,
): EditMap {
  const out: EditMap = {}
  for (const p of points) {
    const base = pickItem(p, sheet)
    const next: PointSaveItem = { ...base }
    for (const f of FIELDS) {
      const v = draft[f.key]
      if (v === undefined || v === null) continue
      if (onlyEmpty && base[f.key] !== null && base[f.key] !== undefined) continue
      next[f.key] = v
    }
    if (!sameAsOrigin(next, p)) out[rowKey(sheet, p)] = next
  }
  return out
}

/** 一键撤销某个测点的逐点覆盖：四项全置空（空 = 沿用表级）。
 *  该点本来就没覆盖时不产生改动项；有草稿/批量值时也不会顺手改到别的点。 */
export function clearPoint(
  edits: EditMap,
  key: string,
  origin: PointGroupItem,
  sheet: string,
): EditMap {
  const cleared: PointSaveItem = {
    ...pickItem(origin, sheet),
    noiseMin: null, noiseMax: null, alarm: null, step: null,
  }
  const out = { ...edits }
  if (sameAsOrigin(cleared, origin)) delete out[key]
  else out[key] = cleared
  return out
}

/** WAI-ARIA tabs 的方向键口径（左右/上下同义，Home/End 跳两端）。 */
export function nextTabIndex(current: number, key: string, count: number): number | null {
  if (count <= 0) return null
  if (key === 'Home') return 0
  if (key === 'End') return count - 1
  if (key === 'ArrowRight' || key === 'ArrowDown') return (current + 1) % count
  if (key === 'ArrowLeft' || key === 'ArrowUp') return (current - 1 + count) % count
  return null
}

/** 测点表分页：0 = 全部；其余为每页行数。真实模板 364 点 × 4 输入框 = 1456 个受控输入，
 *  一次全渲染在低配机上会明显掉帧，分页后每页最多 200 行。 */
export const PAGE_SIZES = [50, 100, 200, 0] as const

export interface PageView<T> {
  items: T[]
  /** 归一后的页码（越界会钳到最后一页；空列表为 0） */
  page: number
  pages: number
  start: number
  end: number
}

/** 切片并**钳位页码**：筛选后行数变少时，旧页码不能把用户留在空白页。 */
export function pageSlice<T>(items: T[], page: number, size: number): PageView<T> {
  const total = items.length
  const per = size > 0 ? size : Math.max(total, 1)
  const pages = Math.max(1, Math.ceil(total / per))
  const cur = Math.min(Math.max(page, 0), pages - 1)
  const start = cur * per
  const end = Math.min(start + per, total)
  return { items: items.slice(start, end), page: cur, pages, start, end }
}

/** 一条人类可读的变更摘要（保存按钮旁与卡片里都用同一份，不各写一套）。 */
export function describeChange(origin: PointGroupItem, cur: PointSaveItem): string {
  const parts = FIELDS
    .filter((f) => cur[f.key] !== origin[f.key])
    .map((f) => `${f.label} ${fmt(origin[f.key]) || '空'} → ${fmt(cur[f.key]) || '空'}`)
  return `${origin.pointId}：${parts.join('、')}`
}
