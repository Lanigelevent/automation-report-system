import type { CheckStatus, Dataset, TaskStatus } from '../types'
// 状态中文名的单一事实源（与后端 `app/status_labels.py` 由守卫双向核对）。
// ⚠ 这里导入的是**值**不是类型：标签文案必须取单源，不得在此重写字面量。
import {
  DATASET_STATUS_CHIP,
  DATASET_STATUS_LABELS,
  DATASET_STATUS_TONE,
  TASK_STATUS_CHIP,
  TASK_STATUS_LABELS,
  TASK_STATUS_TONE,
  isDatasetStatus,
  isTaskStatus,
  type ChipTone,
} from '../constants/status'

export function fmtSize(mb?: number): string {
  if (!mb || mb <= 0) return '—'
  // 不足 1 KB 的产物（模拟占位文件 ~200B）显示成"0 KB"会让用户以为文件是空的：
  // 用字节如实显示（2026-09-25 测试）
  const kb = mb * 1024
  if (kb < 1) return `${Math.max(1, Math.round(mb * 1024 * 1024))} B`
  if (mb < 1) return `${Math.round(kb)} KB`
  if (mb < 1024) return `${mb.toFixed(1)} MB`
  return `${(mb / 1024).toFixed(2)} GB`
}

export function fmtDateTime(iso?: string | null): string {
  if (!iso) return '—'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  const p = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`
}

export function fmtRelative(iso?: string | null): string {
  if (!iso) return '—'
  const t = new Date(iso).getTime()
  if (Number.isNaN(t)) return iso
  const diff = Date.now() - t
  const min = Math.round(diff / 60000)
  if (min < 1) return '刚刚'
  if (min < 60) return `${min} 分钟前`
  const hour = Math.round(min / 60)
  if (hour < 24) return `${hour} 小时前`
  return `${Math.round(hour / 24)} 天前`
}

export function fmtDuration(sec: number): string {
  const m = Math.floor(sec / 60)
  const s = Math.floor(sec % 60)
  return `${m} 分 ${String(s).padStart(2, '0')} 秒`
}

/**
 * 数据集状态 → 中文标签 + chip 语义色。状态色永远与文字标签同时出现，不单靠颜色传达含义。
 *
 * 2026-10-17：文案改由 `constants/status.ts` 单源提供（旧实现在此自带 switch，
 * 与后端 CSV 导出的 `_DS_STATUS` 是两份真源且已漂移；另有一条 `warning → 含异常`
 * 的死分支——datasets 状态**永远不会是 warning**）。
 *
 * 未知状态码回落到 `pending`（与旧 `default` 分支同语义：待校验 / chip-warn），
 * 不返回空也不抛错——状态是展示用，不该让整张卡片渲染失败。
 */
export function datasetStatus(
  status: Dataset['status'],
): { label: string; cls: string; tone: ChipTone } {
  const key = isDatasetStatus(status) ? status : 'pending'
  return {
    label: DATASET_STATUS_LABELS[key],
    cls: DATASET_STATUS_CHIP[key],
    tone: DATASET_STATUS_TONE[key],   // 【§387】语义单一来源，别再拿 cls 反推
  }
}

/** 报表任务状态 → 中文标签 + chip 语义色；未知状态码原样显示（界面上能看出是脏数据）。 */
export function taskStatus(
  status: TaskStatus,
): { label: string; cls: string; tone: ChipTone } {
  if (isTaskStatus(status)) {
    return {
      label: TASK_STATUS_LABELS[status],
      cls: TASK_STATUS_CHIP[status],
      tone: TASK_STATUS_TONE[status],   // 【§387】同 datasetStatus：语义单一来源
    }
  }
  return { label: status, cls: 'chip-blue', tone: 'blue' }
}

export function checkTone(status: CheckStatus): { cls: string; label: string } {
  switch (status) {
    case 'ok': return { cls: 'chip-ok', label: '通过' }
    case 'warn': return { cls: 'chip-warn', label: '告警' }
    default: return { cls: 'chip-bad', label: '未通过' }
  }
}

export function outcomeTone(outcome?: string): { label: string; cls: string } {
  switch (outcome) {
    case 'ok': return { label: '成功', cls: 'text-ok' }
    // 2026-09-25 用户视角审查：「零追加」是术语；停止任务的普通用户需要一眼看懂
    case 'zero': return { label: '未追加数据', cls: 'text-warn' }
    case 'warn': return { label: '需复核', cls: 'text-danger' }
    default: return { label: '未知', cls: 'text-muted' }
  }
}

export function today(): string {
  const d = new Date()
  const week = ['日', '一', '二', '三', '四', '五', '六'][d.getDay()]
  return `${d.getFullYear()} 年 ${d.getMonth() + 1} 月 ${d.getDate()} 日 星期${week}`
}

export function hourGreeting(): string {
  const h = new Date().getHours()
  if (h < 6) return '凌晨好'
  if (h < 12) return '上午好'
  if (h < 14) return '中午好'
  if (h < 18) return '下午好'
  return '晚上好'
}

export function projectName(projects: { id: string; name: string }[], id?: string | null): string {
  // 2026-09-25 用户视角审查：项目维度当前没有管理入口（无创建/关联操作），
  // 未关联的批次不再显示「未关联项目」这类无处解决的提示——直接不展示该段。
  return projects.find((p) => p.id === id)?.name || ''
}
