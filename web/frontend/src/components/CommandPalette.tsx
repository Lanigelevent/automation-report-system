/**
 * 命令面板（W1-6 · 路线图 §4.2）：Ctrl/⌘+K 打开，聚合高频操作。
 *
 * 为什么自研而不引 cmdk 之类的库：
 *   · 交付产物是随 exe 分发的静态资源，bundle 预算有守卫（tools/_verify_bundle_budget.py）；
 *   · 需要的行为只有「过滤 + 上下选 + 回车执行 + 焦点陷阱 + listbox 语义」；
 *   · 自研才能把「登记项 ⇄ 实际绑定」交给 TypeScript 的 Record 约束（见 lib/shortcuts.ts）。
 *
 * 无障碍口径（a11y.test.tsx 会按 axe 的 critical/serious 判）：
 *   · role=dialog + aria-modal + aria-labelledby；
 *   · 输入框是 combobox：aria-expanded / aria-controls / aria-activedescendant；
 *   · 列表 role=listbox，条目 role=option（焦点始终留在输入框，靠 activedescendant 报读）；
 *   · Esc 关闭、Tab 在对话框内循环（useDialogA11y）；
 *   · 不可用的命令**仍然展示但跳过**（并写明原因）—— 直接隐藏会让用户以为功能不存在。
 *
 * 键盘：
 *   ↑ / ↓ 移动，Home / End 到首尾，Enter 执行，Esc 关闭。
 *   命令执行前先关闭面板（执行结果可能是跳页/开目录，浮层不该挡在结果前面）。
 */
import { useEffect, useId, useMemo, useRef, useState } from 'react'
import { Button } from './ui'
import { useDialogA11y } from './useDialogA11y'

export interface PaletteCommand {
  id: string
  label: string
  group: string
  /** 右侧的补充说明（快捷键 / 目的地） */
  hint?: string
  /** 额外可搜索词（没有展示位，只参与过滤） */
  keywords?: string
  disabled?: boolean
  /** 不可用原因：**必须写**，否则等于给了一个点不动的按钮却不解释 */
  disabledReason?: string
  run: () => void
}

interface Props {
  open: boolean
  commands: readonly PaletteCommand[]
  onClose: () => void
  /** 打开快捷键地图；不传则底栏不再显示「按 ?」提示（那句提示此前是死键） */
  onOpenShortcuts?: () => void
}

interface Group {
  name: string
  items: PaletteCommand[]
}

export function CommandPalette({ open, commands, onClose, onOpenShortcuts }: Props) {
  const dialogRef = useRef<HTMLDivElement | null>(null)
  const inputRef = useRef<HTMLInputElement | null>(null)
  const listRef = useRef<HTMLDivElement | null>(null)
  const [query, setQuery] = useState('')
  const [active, setActive] = useState(0)
  const baseId = useId().replace(/:/g, '')

  useDialogA11y({ open, rootRef: dialogRef, initialFocusRef: inputRef, onClose })

  // 每次打开都从「空查询 + 第一项」开始：上次的搜索词不该在下次打开时还留着。
  useEffect(() => {
    if (!open) return
    setQuery('')
    setActive(0)
  }, [open])

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase()
    if (!q) return commands
    return commands.filter((c) =>
      [c.label, c.group, c.keywords ?? '', c.hint ?? '']
        .some((text) => text.toLowerCase().includes(q)),
    )
  }, [commands, query])

  // 键盘移动只在**可用**的命令间进行（禁用的看得见、选不中）
  const enabled = useMemo(() => filtered.filter((c) => !c.disabled), [filtered])
  const groups = useMemo<Group[]>(() => {
    const order: string[] = []
    const map = new Map<string, PaletteCommand[]>()
    for (const item of filtered) {
      if (!map.has(item.group)) {
        map.set(item.group, [])
        order.push(item.group)
      }
      map.get(item.group)!.push(item)
    }
    return order.map((name) => ({ name, items: map.get(name)! }))
  }, [filtered])

  // 过滤结果变化后夹逼选中项；全部不可用时为 -1
  useEffect(() => {
    setActive((prev) => {
      if (enabled.length === 0) return -1
      return Math.min(Math.max(prev, 0), enabled.length - 1)
    })
  }, [enabled.length])

  const activeId = active >= 0 && active < enabled.length
    ? `${baseId}-opt-${enabled[active].id}`
    : undefined

  // 键盘移动后把选中项滚进视口（长列表里不滚 = 选中了但看不见）
  useEffect(() => {
    if (!open || active < 0) return
    const el = listRef.current?.querySelector<HTMLElement>('[data-active="true"]')
    el?.scrollIntoView({ block: 'nearest' })
  }, [active, open, query])

  const run = (cmd: PaletteCommand) => {
    if (cmd.disabled) return
    onClose()
    cmd.run()
  }

  const move = (delta: number) => {
    if (enabled.length === 0) return
    setActive((prev) => {
      const cur = prev < 0 ? 0 : prev
      return (cur + delta + enabled.length) % enabled.length
    })
  }

  if (!open) return null

  return (
    <div className="dialog-overlay items-start pt-[10vh]">
      <div
        className="dialog-backdrop"
        onClick={onClose}
        aria-hidden="true"
      />
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby={`${baseId}-title`}
        className="dialog-surface flex max-w-[640px] flex-col overflow-hidden"
      >
        <h2 id={`${baseId}-title`} className="sr-only">命令面板</h2>
        <div className="border-b border-linesoft px-4 py-3">
          <input
            ref={inputRef}
            role="combobox"
            aria-expanded="true"
            aria-controls={`${baseId}-list`}
            aria-activedescendant={activeId}
            aria-autocomplete="list"
            aria-label="搜索命令"
            type="text"
            className="w-full bg-transparent text-base text-ink outline-none placeholder:text-muted2"
            placeholder="输入命令或搜索：新建任务、打开目录、主题…"
            value={query}
            onChange={(e) => {
              setQuery(e.target.value)
              setActive(0)
            }}
            onKeyDown={(e) => {
              // IME 组字中的回车/方向键属于输入法，不抢
              if (e.nativeEvent.isComposing) return
              if (e.key === 'ArrowDown') { e.preventDefault(); move(1); return }
              if (e.key === 'ArrowUp') { e.preventDefault(); move(-1); return }
              if (e.key === 'Home' && enabled.length) { e.preventDefault(); setActive(0); return }
              if (e.key === 'End' && enabled.length) { e.preventDefault(); setActive(enabled.length - 1); return }
              if (e.key === 'Enter') {
                e.preventDefault()
                const cmd = active >= 0 ? enabled[active] : undefined
                if (cmd) run(cmd)
                return
              }
              // 面板内焦点在输入框里，全局快捷键的 `?` 会被 isTypingTarget 拦掉；
              // 底栏那句「按 ? 查看全部快捷键」此前是死键 —— 这里补一条局部处理。
              if (e.key === '?' && onOpenShortcuts) {
                e.preventDefault()
                onOpenShortcuts()
              }
            }}
          />
        </div>

        <div ref={listRef} tabIndex={0} aria-label="命令列表" className="max-h-[52vh] overflow-y-auto p-2 focus-visible:outline-none">
          {/* listbox 容器**始终存在**：combobox 的 aria-controls 指向的 id 不能悬空 */}
          <div id={`${baseId}-list`} role="listbox" aria-label="可用命令">
            {groups.map((group) => (
              <div key={group.name} role="group" aria-label={group.name}>
                <div aria-hidden="true" className="px-3 pb-1 pt-2 t-xs font-semibold text-muted2">
                  {group.name}
                </div>
                {group.items.map((cmd) => {
                  const index = enabled.indexOf(cmd)
                  const isActive = index >= 0 && index === active
                  return (
                    <div
                      key={cmd.id}
                      id={`${baseId}-opt-${cmd.id}`}
                      role="option"
                      aria-selected={isActive}
                      aria-disabled={cmd.disabled || undefined}
                      data-active={isActive ? 'true' : undefined}
                      data-command-id={cmd.id}
                      title={cmd.disabled ? cmd.disabledReason : undefined}
                      onMouseEnter={() => { if (index >= 0) setActive(index) }}
                      onClick={() => run(cmd)}
                      className={[
                        'flex cursor-pointer items-center gap-3 rounded-1 px-3 py-2 transition-colors duration-fast',
                        cmd.disabled ? 'cursor-not-allowed opacity-50' : '',
                        isActive ? 'bg-blue-soft text-blue' : 'text-ink',
                      ].filter(Boolean).join(' ')}
                    >
                      <span className="min-w-0 flex-1 truncate text-sm font-medium">{cmd.label}</span>
                      {cmd.disabled && cmd.disabledReason ? (
                        <span className="shrink-0 t-xs text-muted">{cmd.disabledReason}</span>
                      ) : cmd.hint ? (
                        <span className="shrink-0 t-xs text-muted">{cmd.hint}</span>
                      ) : null}
                    </div>
                  )
                })}
              </div>
            ))}
          </div>
          {groups.length === 0 ? (
            <p role="status" className="m-0 px-3 py-6 text-center t-body text-muted">
              没有匹配「{query.trim()}」的命令
            </p>
          ) : null}
        </div>

        <div className="flex items-center justify-between gap-3 border-t border-linesoft px-4 py-2">
          <span className="t-caption">
            {onOpenShortcuts
              ? '↑↓ 选择 · Enter 执行 · Esc 关闭 · 按 ? 查看全部快捷键'
              : '↑↓ 选择 · Enter 执行 · Esc 关闭'}
          </span>
          <Button variant="quiet" onClick={onClose}>关闭</Button>
        </div>
      </div>
    </div>
  )
}
