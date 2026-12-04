// 备份时间轴（P2-3）：把扁平清单按备份日期归组，回答「哪一天动过这张表」。
//
// 为什么单独抽出来：TemplateOps 是运维动作的编排者（忙态 / 确认闸 / 回执），
// 清单「怎么摆」属于另一套职责；本组件是纯展示 + 一个回调，分组与排序可以
// 独立测，不必搭起整套 API mock（ADR-6：行为判据优先，不看内部实现）。
//
// 🔴 不变量（改之前先读 TemplateConfigPanel.test.tsx 的对话流用例）：
//   · 「恢复此备份」是可访问名，测试按它取按钮并按下标选异源那份；
//   · 组内沿用后端 `backups_payload` 的顺序（同源优先、各自新→旧），不重排；
//   · 只有跨日期时把「组」排成新→旧，不改变用户的选择先后顺序。
import type { TplBackupItem } from '../types'
import { Button, Chip } from './ui'

/** 一个日期分组。`key` 为 YYYY-MM-DD；读不出时间的项统一收进 `unknown`。 */
export interface BackupDayGroup {
  key: string
  label: string
  items: TplBackupItem[]
}

const UNKNOWN_KEY = 'unknown'
const UNKNOWN_LABEL = '时间未知'

/** 取 ISO 时间戳的日期段；认不出就返回 null —— 不猜，也不拿文件名当时间。 */
function dayOf(at: string | null): string | null {
  if (!at) return null
  const m = /^(\d{4}-\d{2}-\d{2})/.exec(at)
  return m ? m[1] : null
}

/**
 * 按备份日期归组：有日期的组按新→旧，「时间未知」恒排最后；组内保持输入顺序。
 *
 * 为什么组内不按时间重排：后端已按「同源优先 + 文件名倒序」排好，重排会把别的
 * 汇总表的备份插到本表备份前面，选「恢复」时更容易选错对象。日期分组只解决
 * 可读性，不接管选择顺序；这也让既有对话流用例的下标语义保持不变。
 */
export function groupBackupsByDay(items: TplBackupItem[]): BackupDayGroup[] {
  const buckets = new Map<string, TplBackupItem[]>()
  for (const it of items) {
    const key = dayOf(it.at) ?? UNKNOWN_KEY
    const bucket = buckets.get(key)
    if (bucket) bucket.push(it)
    else buckets.set(key, [it])
  }
  const dated = [...buckets.keys()]
    .filter((k) => k !== UNKNOWN_KEY)
    .sort((a, b) => b.localeCompare(a))
  const keys = buckets.has(UNKNOWN_KEY) ? [...dated, UNKNOWN_KEY] : dated
  return keys.map((key) => ({
    key,
    label: key === UNKNOWN_KEY ? UNKNOWN_LABEL : key,
    items: buckets.get(key) ?? [],
  }))
}

/** 类型色标：两类混排靠它区分（验收口径见 `docs/用户手册.md` §8.2 的 P2-3 行）。 */
function kindTone(kind: string): 'ok' | 'blue' | 'dark' {
  if (kind.includes('预运行')) return 'ok'
  if (kind.includes('自动') || kind === 'auto') return 'blue'
  return 'dark'
}

/** 圆点色：与 Chip 同义，给不读文字的用户留一条形状线索。 */
function dotColor(kind: string): string {
  const tone = kindTone(kind)
  return tone === 'ok' ? 'text-ok' : tone === 'blue' ? 'text-blue' : 'text-muted2'
}

/**
 * 时间轴视图。竖线 + 圆点是纯装饰（aria-hidden），日期组用 section / h4 / ol，
 * 读屏用户拿到的是「某日 N 份」的分组而不是一堆平铺卡片。
 */
export function BackupTimeline({ items, onRestore, busy }: {
  items: TplBackupItem[]
  onRestore: (name: string) => void
  busy: boolean
}) {
  const groups = groupBackupsByDay(items)
  // 「最新」只给清单第一份且同源的备份，与改前的 `i === 0 && b.sameSource` 逐字同义。
  const latestName = items[0]?.sameSource ? items[0].name : null

  return (
    <div className="flex flex-col gap-3">
      {groups.map((g) => (
        <section key={g.key} aria-label={`${g.label} 的备份`}>
          <h4 className="m-0 mb-1.5 flex items-center gap-2 t-caption text-muted2">
            <span className="font-latin text-ink">{g.label}</span>
            <span>· {g.items.length} 份</span>
          </h4>
          {/* pl-4 + 1px 边框 ⇒ 圆点要往左回 21px 才落在竖线上；随间距调整时同步改这里 */}
          <ol className="relative ml-1.5 list-none border-l border-line pl-4">
            {g.items.map((b) => (
              <li key={b.name} className="relative py-1.5">
                <span aria-hidden="true"
                      className={`absolute -left-[21px] top-3.5 h-2 w-2 rounded-full bg-current ${dotColor(b.kind)}`} />
                <div className="flex flex-wrap items-center justify-between gap-3 rounded-1 border border-line px-3 py-2">
                  <span className="flex min-w-0 flex-col">
                    <span className="flex flex-wrap items-center gap-2 t-xs" title={b.name}>
                      {b.name === latestName ? <Chip tone="blue">最新</Chip> : null}
                      {!b.sameSource ? <Chip tone="warn">来源：{b.sourceName}</Chip> : null}
                      <Chip tone={kindTone(b.kind)}>{b.kind}</Chip>
                      <span className="font-latin">
                        {b.at ? b.at.slice(0, 16).replace('T', ' ') : UNKNOWN_LABEL}
                        {b.sizeMb != null ? ` · ${b.sizeMb.toFixed(2)} MB` : ''}
                      </span>
                    </span>
                    <span className="truncate font-mono t-xs text-muted2" title={b.name}>{b.name}</span>
                  </span>
                  <Button variant="quiet" disabled={busy} onClick={() => onRestore(b.name)}>
                    恢复此备份
                  </Button>
                </div>
              </li>
            ))}
          </ol>
        </section>
      ))}
    </div>
  )
}
