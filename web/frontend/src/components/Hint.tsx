import { useId, useLayoutEffect, useRef, useState, type ReactNode } from 'react'

/* --------------------------------------------------------------------------- */
/* 角标提示 Hint —— 把"非关键说明"收进悬停/聚焦提示（2026-09-18 排版精简）        */
/* --------------------------------------------------------------------------- */
/**
 * 用法：把原来大段铺在版面上的**原理解释 / 实现口径**收进角标，界面只留必要信息。
 *
 * 设计约束（每条都有来历）：
 *  · **命中区 ≥24×24**：外层 button 就是 24×24，视觉圆点在内部 16px ——
 *    `tools/_verify_ui_web.py` 的 A6 会按 `getBoundingClientRect()` 判 ≥24×24，
 *    做成 16px 会直接判红。
 *  · **可访问名必须有**（A3）：`aria-label`；提示内容用 `aria-describedby` 关联，`role="tooltip"`。
 *  · **键盘可达**：`onFocus` 也展开（不能只认 hover），`Esc` 关闭。
 *  · **不遮挡主要信息**：默认在角标**下方**弹出；若下方空间不足则**自动翻到上方**
 *    （打开时量一次视口，避免贴底的卡片把提示顶到屏幕外）。
 *  · **字号/行高遵守新排版规则**：提示正文 12px（唯一小字档）+ 行高 1.6（正文级），
 *    **不再引入 11px 及以下**（那正是本次审计要清掉的问题）。
 */
export function Hint({ children, label = '查看说明', className = '' }: {
  children: ReactNode
  label?: string
  className?: string
}) {
  const [open, setOpen] = useState(false)
  const [up, setUp] = useState(false)
  const wrapRef = useRef<HTMLSpanElement>(null)
  const tipId = useId()

  useLayoutEffect(() => {
    if (!open) return
    const el = wrapRef.current
    if (!el) return
    const r = el.getBoundingClientRect()
    setUp(r.bottom + 140 > window.innerHeight)      // 下方放不下 → 翻到上方
  }, [open])

  return (
    <span ref={wrapRef} className={'relative inline-flex align-middle ' + className}>
      <button
        type="button"
        aria-label={label}
        aria-describedby={open ? tipId : undefined}
        onMouseEnter={() => setOpen(true)}
        onMouseLeave={() => setOpen(false)}
        onFocus={() => setOpen(true)}
        onBlur={() => setOpen(false)}
        onKeyDown={(e) => { if (e.key === 'Escape') setOpen(false) }}
        className="flex h-6 w-6 items-center justify-center rounded-full outline-none transition-colors duration-fast focus-visible:ring-2 focus-visible:ring-blue"
      >
        <span className="flex h-4 w-4 items-center justify-center rounded-full border border-line t-xs leading-none text-muted">
          ?
        </span>
      </button>
      {open ? (
        <span
          id={tipId}
          role="tooltip"
          className={
            'absolute left-1/2 z-30 w-64 max-w-[80vw] -translate-x-1/2 rounded-1 border border-line ' +
            'bg-surface px-3 py-2 t-xs leading-1.6 text-muted shadow-lg ' +
            (up ? 'bottom-full mb-1.5' : 'top-full mt-1.5')
          }
        >
          {children}
        </span>
      ) : null}
    </span>
  )
}
