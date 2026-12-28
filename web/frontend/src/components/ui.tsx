import {
  forwardRef, useCallback, useEffect, useId, useLayoutEffect, useRef, useState,
  type ButtonHTMLAttributes, type ReactElement, type ReactNode,
} from 'react'
import { useTheme } from '../theme'
import { usePageErrorSignal } from '../lib/pageError'
import type { ThemePref } from '../types'
import { useDialogA11y } from './useDialogA11y'

/* --------------------------------------------------------------------------- */
/* 图标 · 一律用 SVG（禁止用 emoji / Unicode 字符充当图标）                        */
/* --------------------------------------------------------------------------- */
type IconProps = { className?: string }
const base = 'w-[18px] h-[18px]'

export const Icons = {
  mark: ({ className = 'w-[22px] h-[22px]' }: IconProps) => (
    <svg className={className} viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <path d="M12 1.8 21.2 7.1v9.8L12 22.2 2.8 16.9V7.1Z" stroke="currentColor" strokeWidth="1.6" strokeLinejoin="round" />
      {/* 走令牌，不写硬编码回退值：原写法 `var(--blue-accent, #2997FF)` 少了一个 `c-`，
          该变量**根本不存在** → 永远吃回退值，与 ADR-2「令牌单源」相悖。 */}
      <path d="M7.4 14.6l2.8-3.2 2.7 1.8 3.7-4.6" stroke="rgb(var(--c-blue-accent))"
            strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  ),
  /** 设置（齿轮）。替换原先用作「设计规范」的 Icons.person（人像语义不符） */
  settings: ({ className = base }: IconProps) => (
    <svg className={className} viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <circle cx="12" cy="12" r="3.1" stroke="currentColor" strokeWidth="1.8" />
      <path d="M12 2.9v2.2M12 18.9v2.2M4.6 4.6l1.6 1.6M17.8 17.8l1.6 1.6M2.9 12h2.2M18.9 12h2.2M4.6 19.4l1.6-1.6M17.8 6.2l1.6-1.6"
            stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" />
    </svg>
  ),
  grid: ({ className = base }: IconProps) => (
    <svg className={className} viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <rect x="3" y="3" width="7.6" height="7.6" rx="2.2" stroke="currentColor" strokeWidth="1.8" />
      <rect x="13.4" y="3" width="7.6" height="7.6" rx="2.2" stroke="currentColor" strokeWidth="1.8" />
      <rect x="3" y="13.4" width="7.6" height="7.6" rx="2.2" stroke="currentColor" strokeWidth="1.8" />
      <rect x="13.4" y="13.4" width="7.6" height="7.6" rx="2.2" stroke="currentColor" strokeWidth="1.8" />
    </svg>
  ),
  upload: ({ className = base }: IconProps) => (
    <svg className={className} viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <path d="M12 16.5V4.2M12 4.2 7.6 8.6M12 4.2l4.4 4.4" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
      <path d="M4.2 16v2.6A1.4 1.4 0 0 0 5.6 20h12.8a1.4 1.4 0 0 0 1.4-1.4V16" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />
    </svg>
  ),
  doc: ({ className = base }: IconProps) => (
    <svg className={className} viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <path d="M6 3h7.6L19 8.4V21H6z" stroke="currentColor" strokeWidth="1.8" strokeLinejoin="round" />
      <path d="M13.3 3v5.6H19" stroke="currentColor" strokeWidth="1.8" strokeLinejoin="round" />
    </svg>
  ),
  /** 命令面板入口（W1-6） */
  search: ({ className = base }: IconProps) => (
    <svg className={className} viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <circle cx="10.8" cy="10.8" r="6.4" stroke="currentColor" strokeWidth="1.8" />
      <path d="m15.6 15.6 4.2 4.2" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />
    </svg>
  ),
  /** 快捷键地图入口 */
  keyboard: ({ className = base }: IconProps) => (
    <svg className={className} viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <rect x="2.6" y="6" width="18.8" height="12" rx="2.6" stroke="currentColor" strokeWidth="1.7" />
      <path d="M6.4 10h.01M9.6 10h.01M12.8 10h.01M16 10h.01M7.6 13.8h8.8"
            stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />
    </svg>
  ),
  table: ({ className = base }: IconProps) => (
    <svg className={className} viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <rect x="3.2" y="3.5" width="17.6" height="17" rx="3" stroke="currentColor" strokeWidth="1.7" />
      <path d="M3.2 9.2h17.6M9.4 9.2v11.3M3.2 14.6h17.6" stroke="currentColor" strokeWidth="1.4" />
    </svg>
  ),
  image: ({ className = base }: IconProps) => (
    <svg className={className} viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <rect x="3.2" y="4.5" width="17.6" height="15" rx="3" stroke="currentColor" strokeWidth="1.7" />
      <circle cx="8.6" cy="9.6" r="1.6" fill="currentColor" />
      <path d="M4.2 17.4l5-4.4 4.2 3.4 3.2-2.6 3.2 3" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  ),
  person: ({ className = base }: IconProps) => (
    <svg className={className} viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <circle cx="12" cy="8.4" r="3.8" stroke="currentColor" strokeWidth="1.8" />
      <path d="M4.9 20c0-3.5 3.2-5.7 7.1-5.7s7.1 2.2 7.1 5.7" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />
    </svg>
  ),
  back: ({ className = 'w-5 h-5' }: IconProps) => (
    <svg className={className} viewBox="0 0 20 20" fill="none" aria-label="返回">
      <path d="M12.5 4 6.5 10l6 6" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  ),
  arrowRight: ({ className = 'w-3 h-3' }: IconProps) => (
    <svg className={className} viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <path d="M5 12h14M13 6l6 6-6 6" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  ),
  close: ({ className = 'w-5 h-5' }: IconProps) => (
    <svg className={className} viewBox="0 0 20 20" fill="none" aria-label="移除">
      <circle cx="10" cy="10" r="8.4" stroke="currentColor" strokeOpacity="0.45" strokeWidth="1.8" />
      <path d="M7.6 7.6l4.8 4.8M12.4 7.6l-4.8 4.8" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />
    </svg>
  ),
  camera: ({ className = 'w-10 h-10' }: IconProps) => (
    <svg className={className} viewBox="0 0 40 40" fill="none" aria-hidden="true">
      <path d="M6.5 13h5l2.3-3.4h11.4L27.5 13h6a3 3 0 0 1 3 3v14a3 3 0 0 1-3 3h-27a3 3 0 0 1-3-3V16a3 3 0 0 1 3-3Z" stroke="currentColor" strokeWidth="2.2" strokeLinejoin="round" />
      <circle cx="20" cy="22.4" r="5.6" stroke="currentColor" strokeWidth="2.2" />
    </svg>
  ),
  check: ({ className = 'w-[18px] h-[18px]' }: IconProps) => (
    <svg className={className} viewBox="0 0 20 20" fill="none" aria-hidden="true">
      <circle cx="10" cy="10" r="9" fill="currentColor" />
      <path d="M6.1 10.4l2.6 2.6 5.2-5.4" stroke="#fff" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  ),
  ring: ({ className = 'w-[18px] h-[18px]' }: IconProps) => (
    <svg className={className} viewBox="0 0 20 20" fill="none" aria-hidden="true">
      <circle cx="10" cy="10" r="8.6" stroke="currentColor" strokeWidth="2" />
      <circle cx="10" cy="10" r="4" fill="currentColor" />
    </svg>
  ),
  todo: ({ className = 'w-[18px] h-[18px]' }: IconProps) => (
    <svg className={className} viewBox="0 0 20 20" fill="none" aria-hidden="true">
      <circle cx="10" cy="10" r="8.6" stroke="currentColor" strokeOpacity="0.42" strokeWidth="2" />
    </svg>
  ),
  sun: ({ className = 'w-[18px] h-[18px]' }: IconProps) => (
    <svg className={className} viewBox="0 0 24 24" fill="none" aria-label="亮色">
      <circle cx="12" cy="12" r="4.4" stroke="currentColor" strokeWidth="1.8" />
      <path d="M12 2.6v2.4M12 19v2.4M2.6 12h2.4M19 12h2.4M5.4 5.4l1.7 1.7M16.9 16.9l1.7 1.7M18.6 5.4l-1.7 1.7M7.1 16.9l-1.7 1.7" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />
    </svg>
  ),
  moon: ({ className = 'w-[18px] h-[18px]' }: IconProps) => (
    <svg className={className} viewBox="0 0 24 24" fill="none" aria-label="暗色">
      <path d="M20.2 14.6A8.6 8.6 0 0 1 9.4 3.8 8.8 8.8 0 1 0 20.2 14.6Z" stroke="currentColor" strokeWidth="1.8" strokeLinejoin="round" />
    </svg>
  ),
  display: ({ className = 'w-[18px] h-[18px]' }: IconProps) => (
    <svg className={className} viewBox="0 0 24 24" fill="none" aria-label="跟随系统">
      <rect x="2.8" y="4" width="18.4" height="12.4" rx="2.4" stroke="currentColor" strokeWidth="1.8" />
      <path d="M8.6 20h6.8" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />
    </svg>
  ),
  refresh: ({ className = 'w-3.5 h-3.5' }: IconProps) => (
    <svg className={className} viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <path d="M20 12a8 8 0 1 1-2.4-5.7" stroke="currentColor" strokeWidth="2" strokeLinecap="round" />
      <path d="M20 3.6V8h-4.4" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  ),
  stop: ({ className = 'w-3.5 h-3.5' }: IconProps) => (
    <svg className={className} viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <rect x="6" y="6" width="12" height="12" rx="3" fill="currentColor" />
    </svg>
  ),
  /** 【§336d】破坏性操作（清空/删除）的辅助图标。**只作视觉提示**：
   *  `aria-hidden` ⇒ 不改变按钮的可访问名（文案仍是唯一语义来源），
   *  否则读屏会念成「垃圾桶 清空全部记录」这类冗余串。 */
  trash: ({ className = 'w-3.5 h-3.5' }: IconProps) => (
    <svg className={className} viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <path d="M4.5 7h15M9.5 7V4.8h5V7M6.6 7l.8 12.2A1.6 1.6 0 0 0 9 20.7h6a1.6 1.6 0 0 0 1.6-1.5L17.4 7"
            stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" />
      <path d="M10.4 10.8v6M13.6 10.8v6" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" />
    </svg>
  ),
  plus: ({ className = base }: IconProps) => (
    <svg className={className} viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <path d="M12 5v14M5 12h14" stroke="currentColor" strokeWidth="2" strokeLinecap="round" />
    </svg>
  ),
  clock: ({ className = base }: IconProps) => (
    <svg className={className} viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <circle cx="12" cy="12" r="8.5" stroke="currentColor" strokeWidth="1.8" />
      <path d="M12 7.5V12l3.2 2" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  ),
  checkCircle: ({ className = base }: IconProps) => (
    <svg className={className} viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <circle cx="12" cy="12" r="8.5" stroke="currentColor" strokeWidth="1.8" />
      <path d="m8.4 12.2 2.3 2.3 4.9-5" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  ),
  alert: ({ className = base }: IconProps) => (
    <svg className={className} viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <path d="M10.3 4.9 3.1 17.2A1.8 1.8 0 0 0 4.7 20h14.6a1.8 1.8 0 0 0 1.6-2.8L13.7 4.9a2 2 0 0 0-3.4 0Z" stroke="currentColor" strokeWidth="1.7" strokeLinejoin="round" />
      <path d="M12 9v4.2M12 16.7h.01" stroke="currentColor" strokeWidth="2" strokeLinecap="round" />
    </svg>
  ),
  folder: ({ className = base }: IconProps) => (
    <svg className={className} viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <path d="M3.5 7.5A2.5 2.5 0 0 1 6 5h4l2 2h6a2.5 2.5 0 0 1 2.5 2.5v7A2.5 2.5 0 0 1 18 19H6a2.5 2.5 0 0 1-2.5-2.5Z" stroke="currentColor" strokeWidth="1.7" strokeLinejoin="round" />
    </svg>
  ),
  download: ({ className = base }: IconProps) => (
    <svg className={className} viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <path d="M12 4v11m0 0 4-4m-4 4-4-4M5 16v3h14v-3" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  ),
  chevronRight: ({ className = 'w-4 h-4' }: IconProps) => (
    <svg className={className} viewBox="0 0 20 20" fill="none" aria-hidden="true">
      <path d="m7.5 5 5 5-5 5" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  ),
}

/* --------------------------------------------------------------------------- */
/* 按钮                                                                          */
/* --------------------------------------------------------------------------- */
type Variant = 'primary' | 'ghost' | 'quiet' | 'danger'

interface BtnProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: Variant
  block?: boolean
  icon?: ReactNode
}

export const Button = forwardRef<HTMLButtonElement, BtnProps>(function Button(
  { variant = 'quiet', block, icon, children, className = '', ...rest }, ref,
) {
  const cls = ['btn', variant === 'primary' ? 'btn-primary' : `btn-${variant}`, block ? 'btn-block' : '', className]
    .filter(Boolean)
    .join(' ')
  return (
    <button ref={ref} className={cls} {...rest}>
      {icon}
      {children}
    </button>
  )
})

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

/* --------------------------------------------------------------------------- *
 * 确认对话框（危险操作专用）
 *
 * 为什么要有它，而不是直接执行 + 事后弹 toast：
 * 清空记录**不可撤销**。这类操作必须"事前"让人看清影响面，而不是"事后"告诉他已经删了。
 *
 * 无障碍要点（本项目有 UI 门禁，会被实测）：
 *   · role="dialog" + aria-modal + aria-labelledby/describedby；
 *   · Esc 关闭；
 *   · **初始焦点落在「取消」上** —— 破坏性操作不该让回车直接落在确认键上；
 *   · 打开期间锁 body 滚动，关闭后还原。
 * --------------------------------------------------------------------------- */
export function ConfirmDialog({
  open, title, children, confirmLabel = '确认', cancelLabel = '取消',
  busy = false, confirmDisabled = false, tone = 'danger', onConfirm, onCancel,
}: {
  open: boolean
  title: string
  children: ReactNode
  confirmLabel?: string
  cancelLabel?: string
  busy?: boolean
  /**
   * 【2026-10-24 · §96】确认键**不可用**（例如还没选中要重跑的期次）。
   * ⚠ 不用「把文案改成提示」代替禁用 —— 那样用户会以为操作已经生效。
   */
  confirmDisabled?: boolean
  /**
   * 确认键的语义色。默认 `danger`（破坏性操作）；**非破坏性**的确认（如「按映射重新解析」
   * 「关闭」）必须传 `primary` —— 此前一律染红，用户会把"关个窗口"当成危险操作。
   */
  tone?: 'danger' | 'primary'
  onConfirm: () => void
  onCancel: () => void
}) {
  const cancelRef = useRef<HTMLButtonElement | null>(null)
  const dialogRef = useRef<HTMLDivElement | null>(null)

  // 【W1-6】焦点陷阱 / Esc / 锁滚动的实现已抽到 useDialogA11y（命令面板与键盘地图共用）。
  // 行为逐条保持：初始焦点落「取消」；busy 时 Esc 与点遮罩都不关窗（调用方已判 busy）。
  useDialogA11y({
    open,
    rootRef: dialogRef,
    initialFocusRef: cancelRef,
    onClose: onCancel,
    closeOnEsc: !busy,
  })

  if (!open) return null
  return (
    <div className="dialog-overlay">
      <div
        className="dialog-backdrop"
        onClick={() => { if (!busy) onCancel() }}
        aria-hidden="true"
      />
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby="confirm-title"
        className="dialog-surface max-w-[560px] p-6"
      >
        <h2 id="confirm-title" className="m-0 mb-3 text-[20px] font-semibold tracking-[-.02em]">{title}</h2>
        <div className="text-[15px] leading-relaxed text-ink2">{children}</div>
        <div className="mt-6 flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
          <Button ref={cancelRef} variant="quiet" disabled={busy} onClick={onCancel}>{cancelLabel}</Button>
          <Button variant={tone === 'primary' ? 'primary' : 'danger'}
                  disabled={busy || confirmDisabled} onClick={onConfirm}>
            {busy ? '正在执行…' : confirmLabel}
          </Button>
        </div>
      </div>
    </div>
  )
}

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
