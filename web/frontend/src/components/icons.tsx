/** 图标目录（2026-12-30 自 ui.tsx 抽出，纯搬移；ui.tsx 再导出保持既有导入路径）。
 *
 * 一律用 SVG（禁止用 emoji / Unicode 字符充当图标）。
 */
/* --------------------------------------------------------------------------- */
/* 图标 · 一律用 SVG（禁止用 emoji / Unicode 字符充当图标）                        */
/* --------------------------------------------------------------------------- */
export type IconProps = { className?: string }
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
  /** 破坏性操作（清空/删除）的辅助图标。**只作视觉提示**：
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
