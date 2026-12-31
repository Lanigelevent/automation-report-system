import {
  useCallback, useEffect, useLayoutEffect, useRef, useState,
  type ReactElement, type ReactNode,
} from 'react'
import { useTheme } from '../theme'
import { usePageErrorSignal } from '../lib/pageError'
import type { ThemePref } from '../types'

import { Icons, type IconProps } from './icons'
import { Button } from './Button'

export { Icons }
export { Button }
export { ConfirmDialog } from './ConfirmDialog'
export { Hint } from './Hint'

/** 长列表分页：仅在超过一页或需要调整每页数量时出现，避免短列表增加噪音。 */
export function Pagination({ page, pages, total, pageSize, onPageChange, onPageSizeChange, className = '' }: {
  page: number
  pages: number
  total: number
  pageSize: number
  onPageChange: (page: number) => void
  onPageSizeChange?: (size: number) => void
  className?: string
}) {
  const safePages = Math.max(1, pages)
  const showSize = Boolean(onPageSizeChange) && total > 50
  if (total === 0 || (safePages <= 1 && !showSize)) return null
  return (
    <nav aria-label="分页" className={`mt-4 flex flex-wrap items-center gap-2 ${className}`}>
      <Button variant="quiet" disabled={page <= 0} onClick={() => onPageChange(page - 1)}>上一页</Button>
      <span className="t-caption text-muted" aria-live="polite">
        第 {page + 1} / {safePages} 页 · 共 {total} 条
      </span>
      <Button variant="quiet" disabled={page >= safePages - 1} onClick={() => onPageChange(page + 1)}>下一页</Button>
      {showSize ? (
        <label className="ml-auto flex items-center gap-1.5 t-caption text-muted">
          每页
          <select
            className="field !min-h-9 !w-auto !py-1.5 !text-sm"
            aria-label="每页行数"
            value={pageSize}
            onChange={(e) => onPageSizeChange?.(Number(e.target.value))}
          >
            {[50, 100, 200].map((size) => <option key={size} value={size}>{size}</option>)}
          </select>
          条
        </label>
      ) : null}
    </nav>
  )
}

/* --------------------------------------------------------------------------- */
/* 分段控件（滑动指示器）                                                          */
/* --------------------------------------------------------------------------- */
interface SegmentedProps<T extends string> {
  options: Array<{ value: T; label: string }>
  value: T
  onChange: (v: T) => void
  onDark?: boolean
  className?: string
  ariaLabel?: string
  /**
   * 【F2-5 · 2026-12-11】受控内容面板的 id（调用方渲染 `role="tabpanel"` 的那个节点）。
   * 给了才补 `aria-controls` / 页签 `id`；不给则保持现状 —— 本控件也常被用作
   * **分段选择器**（Settings 的主题 / 刷新强度），那里没有可关联的 tabpanel，
   * 硬编一个指向不存在节点的 aria-controls 反而是坏语义。
   */
  panelId?: string
}

export function Segmented<T extends string>({
  options, value, onChange, onDark, className = '', ariaLabel, panelId,
}: SegmentedProps<T>) {
  const wrapRef = useRef<HTMLDivElement | null>(null)
  const [ind, setInd] = useState({ x: 0, w: 0 })

  const measure = useCallback(() => {
    const wrap = wrapRef.current
    if (!wrap) return
    const idx = options.findIndex((o) => o.value === value)
    const btn = wrap.querySelectorAll('button')[idx] as HTMLElement | undefined
    if (btn) setInd({ x: btn.offsetLeft, w: btn.offsetWidth })
  }, [options, value])

  useLayoutEffect(measure, [measure])
  useEffect(() => {
    window.addEventListener('resize', measure)
    if (document.fonts?.ready) void document.fonts.ready.then(measure)
    return () => window.removeEventListener('resize', measure)
  }, [measure])

  return (
    <div ref={wrapRef} role="tablist" aria-label={ariaLabel}
         className={`seg ${onDark ? 'seg-on-dark' : ''} ${className}`}>
      <span className="seg-ind" style={{ transform: `translateX(${ind.x}px)`, width: ind.w }} aria-hidden="true" />
      {options.map((o) => (
        <button key={o.value} role="tab" aria-selected={o.value === value}
                id={panelId ? `${panelId}-tab-${o.value}` : undefined}
                aria-controls={panelId || undefined}
                tabIndex={o.value === value ? 0 : -1} data-value={o.value}
                onClick={() => onChange(o.value)}
                onKeyDown={(e) => {
                  // 2026-10-06 F9：WAI-ARIA tabs 键盘模式——方向键移动并激活
                  // （automatic activation，与点击语义一致），roving tabindex
                  // 保证 Tab 键只停在选中项上。
                  const dir = e.key === 'ArrowRight' || e.key === 'ArrowDown' ? 1
                    : e.key === 'ArrowLeft' || e.key === 'ArrowUp' ? -1 : 0
                  if (!dir) return
                  e.preventDefault()
                  const idx = options.findIndex((x) => x.value === o.value)
                  const next = options[(idx + dir + options.length) % options.length]
                  onChange(next.value)
                  const nav = wrapRef.current
                  // 2026-10-17：按**索引**取下一个按钮，不再拼 `[data-value="…"]` 选择器。
                  // 原实现用 `CSS.escape(next.value)` 转义 —— 两个问题：
                  //   ① `CSS` 对象并非到处都有（jsdom、部分老 WebView），缺失时这里是
                  //      `undefined.escape` 直接崩；而它跑在 rAF 回调里，**不会被任何
                  //      try/catch 或 React 错误边界兜住** —— 真机表现为控制台报错 +
                  //      「值切了但焦点没跟过去」，键盘用户会瞬间失去位置感；
                  //   ② 我们的 data-value 是自家字面量（com/auto/minimal…），本就不需要
                  //      全套 CSS 转义。索引法与上方 `measure()` 取按钮的方式一致，零转义。
                  const nextIdx = (idx + dir + options.length) % options.length
                  requestAnimationFrame(() => {
                    nav?.querySelectorAll<HTMLElement>('[role="tab"]')[nextIdx]?.focus()
                  })
                }}>
          {o.label}
        </button>
      ))}
    </div>
  )
}

/* --------------------------------------------------------------------------- */
/* 开关                                                                          */
/* --------------------------------------------------------------------------- */
/**
 * 语义用原生 checkbox 承载（不是 div+role=switch 的手搓件）：
 * 键盘 Tab/Space、读屏「复选框 已选中」全部免费拿到，且 label 点击区域天然生效。
 * 视觉与 Settings.tsx 的「减弱动效」开关完全一致，两处不会再各长一副样子。
 */
export function Toggle({ id, checked, label, disabled = false, onChange }: {
  id: string
  checked: boolean
  label: string
  disabled?: boolean
  onChange: (v: boolean) => void
}) {
  return (
    <label
      htmlFor={id}
      className={`flex select-none items-center gap-2.5 ${disabled ? 'cursor-not-allowed opacity-45' : 'cursor-pointer'}`}
    >
      <span className={`relative h-[31px] w-[51px] shrink-0 rounded-full transition-colors duration-base ease-std ${checked ? 'bg-blue-solid' : 'bg-linesoft'}`}>
        <input
          id={id}
          type="checkbox"
          className="sr-only"
          checked={checked}
          disabled={disabled}
          onChange={(e) => onChange(e.target.checked)}
        />
        <span
          className={`absolute top-[2px] h-[27px] w-[27px] rounded-full bg-white shadow-0 transition-transform duration-slow ease-spring ${checked ? 'translate-x-[22px]' : 'translate-x-[2px]'}`}
        />
      </span>
      <span className={`text-sm ${disabled ? 'text-muted2' : ''}`}>{label}</span>
    </label>
  )
}

/* --------------------------------------------------------------------------- */
/* 主题切换：跟随系统 / 亮色 / 暗色                                                */
/* --------------------------------------------------------------------------- */
// 【2026-11-19 · React 19 升级】全局 JSX 命名空间被移除，改用 ReactElement。
const THEME_OPTIONS: Array<{ value: ThemePref; label: string; Icon: (p: IconProps) => ReactElement }> = [
  { value: 'system', label: '跟随系统', Icon: Icons.display },
  { value: 'light', label: '亮色', Icon: Icons.sun },
  { value: 'dark', label: '暗色', Icon: Icons.moon },
]

export function ThemeSwitch({ onDark = false, compact = false }: {
  onDark?: boolean; compact?: boolean
}) {
  const { pref, setPref } = useTheme()
  // 紧凑形态：**单键循环**。侧栏折叠成 64px 图标栏时放不下三段组
  // （实测三段组宽 104px，会被挤到栏外 20px —— UI 门禁的零溢出断言会判红）。
  // 循环键与桌面版 Tkinter 面板的 next_mode 是同一套交互，不是新造的模式。
  if (compact) {
    const i = Math.max(0, THEME_OPTIONS.findIndex((o) => o.value === pref))
    const cur = THEME_OPTIONS[i]
    const next = THEME_OPTIONS[(i + 1) % THEME_OPTIONS.length]
    const CurIcon = cur.Icon
    return (
      <button
        type="button"
        className="theme-cycle"
        title={`外观：${cur.label} · 点击切到「${next.label}」`}
        aria-label={`外观：${cur.label}，点击切到${next.label}`}
        onClick={() => setPref(next.value)}
      >
        <CurIcon />
      </button>
    )
  }
  return (
    <div className={`theme-switch ${onDark ? '!bg-white/10' : ''}`} role="group" aria-label="外观主题">
      {THEME_OPTIONS.map(({ value, label, Icon }) => (
        <button
          key={value}
          type="button"
          title={label}
          aria-label={label}
          aria-pressed={pref === value}
          onClick={() => setPref(value)}
          className={onDark ? 'text-white/65 hover:text-white' : ''}
        >
          <Icon />
        </button>
      ))}
    </div>
  )
}

/* --------------------------------------------------------------------------- */
/* 其它原子                                                                      */
/* --------------------------------------------------------------------------- */
export function Card({ children, className = '', hover = false, dark = false, onClick }: {
  children: ReactNode; className?: string; hover?: boolean; dark?: boolean; onClick?: () => void
}) {
  const cls = dark ? `card-dark ${hover ? 'card-hover' : ''}` : hover ? 'card card-hover' : 'card'
  return (
    <div
      className={`${cls} ${className}`}
      onClick={onClick}
      role={onClick ? 'button' : undefined}
      tabIndex={onClick ? 0 : undefined}
      onKeyDown={onClick
        ? (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); onClick() } }
        : undefined}
    >
      {children}
    </div>
  )
}

export function Chip({ tone = 'blue', children, className = '', onClick }: {
  tone?: 'ok' | 'warn' | 'bad' | 'blue' | 'dark'
  children: ReactNode; className?: string; onClick?: () => void
}) {
  return (
    <span
      className={`chip chip-${tone} ${className}`}
      onClick={onClick}
      role={onClick ? 'button' : undefined}
      tabIndex={onClick ? 0 : undefined}
      /* role=button + tabIndex 却不处理键盘 = 键盘用户根本点不动。
         同文件的 Card 一直是对的，这里补齐，两处口径一致。 */
      onKeyDown={onClick
        ? (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); onClick() } }
        : undefined}
    >
      {children}
    </span>
  )
}

export function Skeleton({ className = '' }: { className?: string }) {
  return <span className={`skel block ${className}`} />
}

export function SectionHead({ title, extra, action }: {
  title: ReactNode; extra?: ReactNode; action?: ReactNode
}) {
  return (
    <div className="section-head">
      <h2>{title}</h2>
      {extra}
      {action}
    </div>
  )
}

/** 全站统一的 iOS 式大标题页头，保证所有操作页面的信息层级一致。 */
export function PageHeader({ eyebrow, meta, title, description, actions, status }: {
  eyebrow?: string
  meta?: ReactNode
  title: ReactNode
  description?: ReactNode
  actions?: ReactNode
  status?: ReactNode
}) {
  return (
    <header className="page-header">
      <div className="page-header-main">
        {eyebrow || meta ? (
          <p className="page-eyebrow">
            {eyebrow}{meta ? <span>{meta}</span> : null}
          </p>
        ) : null}
        <div className="flex min-w-0 flex-wrap items-center gap-3">
          <h1 className="page-title">{title}</h1>
          {status}
        </div>
        {description ? <p className="page-description">{description}</p> : null}
      </div>
      {actions ? <div className="page-header-actions">{actions}</div> : null}
    </header>
  )
}

export function Eyebrow({ label, children }: { label: string; children?: ReactNode }) {
  return (
    <div className="eyebrow">
      {label}
      {children ? <span>{children}</span> : null}
    </div>
  )
}

/** 错误 / 空态的统一呈现：任何数据面都不允许「静默空白」 */
export function StateBlock({ tone, title, detail, action }: {
  tone: 'error' | 'empty' | 'loading'
  title: string
  detail?: string
  action?: ReactNode
}) {
  const iconCls = tone === 'error' ? 'text-danger' : 'text-muted'
  // 错误块在场时，App 的离线横幅让路（两处文案与重试按钮重复，见 lib/pageError.ts）
  usePageErrorSignal(tone === 'error')
  return (
    <div className="flex flex-col items-center justify-center gap-3 py-8 text-center">
      <div className={iconCls}>
        {tone === 'loading'
          ? <span className="block w-6 h-6 rounded-full border-2 border-current border-t-transparent animate-spin" />
          : tone === 'error'
            ? <Icons.todo className="w-7 h-7" />
            : <EmptyIllustration />}
      </div>
      <div className="t-title">{title}</div>
      {detail ? <div className="t-caption max-w-[420px] leading-relaxed">{detail}</div> : null}
      {action}
    </div>
  )
}

/**
 * 空态轻量插画（路线图 W2-1 §4.3）。
 *
 * 约束（有意为之，别"顺手"换成图片或图标库）：
 *   · **内联 SVG**：不新增网络请求、不进 bundle 预算的图标依赖；
 *   · 颜色全部走 `--c-*` 令牌 ⇒ 亮/暗两主题同源，不会出现"暗色下白底图";
 *   · `aria-hidden`：纯装饰，语义由下面的标题/说明承载，读屏不重复。
 */
function EmptyIllustration() {
  return (
    <svg width="104" height="72" viewBox="0 0 104 72" fill="none"
         aria-hidden="true" focusable="false">
      <rect x="14" y="6" width="76" height="60" rx="10"
            fill="rgb(var(--c-surface-3))" stroke="rgb(var(--c-line))" />
      <rect x="26" y="20" width="52" height="4" rx="2" fill="rgb(var(--c-line))" />
      <rect x="26" y="32" width="36" height="4" rx="2" fill="rgb(var(--c-line-soft))" />
      <rect x="26" y="44" width="44" height="4" rx="2" fill="rgb(var(--c-line-soft))" />
      <circle cx="84" cy="56" r="14" fill="rgb(var(--c-blue-soft))" stroke="rgb(var(--c-blue))" />
      <path d="M84 49v14M77 56h14" stroke="rgb(var(--c-blue))" strokeWidth="2.5" strokeLinecap="round" />
    </svg>
  )
}
