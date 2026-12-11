/**
 * 数据批次列表的一行（状态 chip + 校验 / 生成 / 列映射 / 删除）。
 *
 * 【2026-10-16 G9】从 `pages/ImportData.tsx` 抽出：该页原为 832 行巨型组件，
 * 列表行是其中重复度最高、耦合最低的一块。抽取只做 **JSX 平移**、不改写结构，
 * 故 DOM 逐字不变；父级只负责提供数据与回调。
 *
 * 【§233 · 台账 A-19】行内四个动作的**可访问名带上行标识**（`aria-label={...：批次名}`）：
 * 元素本来就能 Tab 到（J4-1 已证），缺的是**可辨识性** —— 读屏用户连按 Tab 只会听到
 * 「校验、校验、校验」。可见文本保持不变（视觉无误），只补无障碍名。
 */
import { datasetStatus, fmtSize, projectName } from '../lib/format'
import type { Dataset, Project } from '../types'
import { Button, Chip, Icons } from './ui'

export function BatchRow({
  d, busy, projects, templateId, deleting, generating = false,
  onValidate, onGenerate, onMap, onDelete,
  selectable, selected, onToggleSelect,
}: {
  d: Dataset
  /** 该行是否正在校验（校验中禁用按钮） */
  busy: boolean
  projects: Project[]
  templateId: string
  /** 是否有删除进行中（禁用删除按钮，防重复提交） */
  deleting: boolean
  /** 该行的「生成报表」是否已提交在途（防连点发出两次建任务请求） */
  generating?: boolean
  onValidate: (id: string) => void
  onGenerate: (d: Dataset, templateId: string) => void
  onMap: (d: Dataset) => void
  onDelete: (d: Dataset) => void
  /** 【W2-2】多选模式：不在模式里时 DOM 与旧版逐字一致（不渲染复选框）。 */
  selectable?: boolean
  selected?: boolean
  onToggleSelect?: (id: string) => void
}) {
  const meta = datasetStatus(d.status)
  return (
    <div className={`row deferred-row ${selected ? 'row-selected' : ''}`}>
      {selectable ? (
        <input
          type="checkbox"
          className="mr-1 h-4 w-4 shrink-0"
          style={{ accentColor: 'rgb(var(--c-blue-solid))' }}
          aria-label={`选择批次 ${d.name}`}
          checked={!!selected}
          onChange={() => onToggleSelect?.(d.id)}
        />
      ) : null}
      <span className="row-file-icon" aria-hidden="true"><Icons.table className="h-5 w-5" /></span>
      <div className="row-main">
        <span className="row-name" title={d.name}>{d.name}</span>
        {/* 【简洁易懂优化】元信息精简：去掉冗余字段名，只保留数值 */}
        <span className="row-meta">
          {[projectName(projects, d.projectId), `${d.points} 条记录`, fmtSize(d.sizeMb),
            d.overLimit ? `${d.overLimit} 条超限` : null].filter(Boolean).join(' · ')}
        </span>
      </div>
      <div className="row-act">
        <Chip tone={meta.tone}>{meta.label}</Chip>
        {/* 【简洁易懂优化】操作按钮文案精简；失败且有headers才显示列映射 */}
        {d.status === 'validated' ? (
          <Button variant="primary" aria-label={`生成报表：${d.name}`}
                  disabled={generating}
                  onClick={() => onGenerate(d, templateId)}>
            {generating ? '生成中…' : '生成报表'}
          </Button>
        ) : d.status === 'failed' ? (
          <Button variant="ghost" disabled={busy} aria-label={`校验：${d.name}，${busy ? '校验中…' : '重新校验'}`}
                  onClick={() => void onValidate(d.id)}>
            {busy ? '校验中…' : '重新校验'}
          </Button>
        ) : (
          <Button variant="ghost" disabled={busy} aria-label={`校验：${d.name}，${busy ? '校验中…' : '去校验'}`}
                  onClick={() => void onValidate(d.id)}>
            {busy ? '校验中…' : '去校验'}
          </Button>
        )}
        {d.status === 'failed' && (d.headers?.length ?? 0) > 0 ? (
          <Button variant="ghost" aria-label={`列映射：${d.name}`} onClick={() => onMap(d)}>
            列映射
          </Button>
        ) : null}
        {/* 删除与「校验 / 生成报表 / 列映射」之间加一条竖分隔：这几颗按钮本来就
            紧挨着（row-act 的 gap-3），危险操作与主操作在视觉上没有边界，误点成本高
            （§334 审查）。分隔线只做分组，不改变命中区大小。 */}
        <span aria-hidden className="mx-0.5 hidden h-4 w-px shrink-0 bg-linesoft md:block" />
        <Button variant="ghost" disabled={deleting} aria-label={`删除：${d.name}`}
                onClick={() => onDelete(d)}>
          删除
        </Button>
      </div>
    </div>
  )
}
