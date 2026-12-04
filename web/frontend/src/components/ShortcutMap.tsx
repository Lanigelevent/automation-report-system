/**
 * 键盘快捷键地图（W1-6 · 路线图 §4.6）。
 *
 * 内容**只从 `lib/shortcuts.ts::SHORTCUTS` 渲染** —— 不许在这里手写第二份清单。
 * 理由：地图与实际绑定必须同源，否则"地图上写着、按了没反应"这种缺陷没有任何守卫
 * 能抓到（`ShortcutMap.test.tsx` 的登记项 ⇄ DOM 完整性用例就是这条的判据）。
 *
 * 语义：role=dialog + aria-modal（复用 useDialogA11y 的焦点陷阱 / Esc / 锁滚动），
 * 初始焦点落「关闭」，每个条目带 `data-shortcut-id` 供守卫逐项核对。
 */
import { useId, useRef } from 'react'
import { Button } from './ui'
import { useDialogA11y } from './useDialogA11y'
import { SHORTCUTS, formatShortcut, type ShortcutDef } from '../lib/shortcuts'

const GROUP_ORDER = ['全局', '导航', '外观'] as const

function byGroup(): Array<{ name: string; items: ShortcutDef[] }> {
  const names = [...GROUP_ORDER, ...new Set(SHORTCUTS.map((s) => s.group))]
  return [...new Set(names)]
    .map((name) => ({ name, items: SHORTCUTS.filter((s) => s.group === name) }))
    .filter((g) => g.items.length > 0)
}

export function ShortcutMap({ open, onClose }: { open: boolean; onClose: () => void }) {
  const dialogRef = useRef<HTMLDivElement | null>(null)
  const closeRef = useRef<HTMLButtonElement | null>(null)
  const baseId = useId().replace(/:/g, '')

  useDialogA11y({ open, rootRef: dialogRef, initialFocusRef: closeRef, onClose })

  if (!open) return null
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-5">
      <div
        className="absolute inset-0 bg-black/45 backdrop-blur-[2px]"
        onClick={onClose}
        aria-hidden="true"
      />
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby={`${baseId}-title`}
        className="card relative z-10 max-h-[82vh] w-full max-w-[640px] overflow-y-auto !p-6 md:!p-7"
      >
        <div className="mb-4 flex items-start justify-between gap-4">
          <div>
            <h2 id={`${baseId}-title`} className="m-0 text-[22px] font-semibold tracking-[-.01em]">
              键盘快捷键
            </h2>
            <p className="mt-1 mb-0 t-caption">
              带 Ctrl / Alt 的组合键在输入框里同样有效；单键（?）只在非输入状态触发。
            </p>
          </div>
          <Button ref={closeRef} variant="quiet" onClick={onClose}>关闭</Button>
        </div>

        <div className="flex flex-col gap-5">
          {byGroup().map((group) => (
            <section key={group.name} aria-label={group.name}>
              <h3 className="m-0 mb-1 t-xs font-semibold uppercase tracking-[.08em] text-muted2">
                {group.name}
              </h3>
              <ul className="m-0 flex list-none flex-col p-0">
                {group.items.map((s) => (
                  <li
                    key={s.id}
                    data-shortcut-id={s.id}
                    className="flex items-start justify-between gap-4 border-b border-linesoft py-2 last:border-b-0"
                  >
                    <span className="min-w-0">
                      <span className="block text-sm font-medium text-ink">{s.label}</span>
                      <span className="block t-caption text-muted">{s.description}</span>
                    </span>
                    <kbd className="shrink-0 rounded-1 border border-line bg-surface2 px-2 py-0.5 font-mono t-xs text-ink2">
                      {formatShortcut(s.keys)}
                    </kbd>
                  </li>
                ))}
              </ul>
            </section>
          ))}
        </div>

        <p className="mt-5 mb-0 t-caption">
          小提示：Esc 关闭当前浮层；命令面板（Ctrl+K）里可以搜索并执行同样的操作。
        </p>
      </div>
    </div>
  )
}
