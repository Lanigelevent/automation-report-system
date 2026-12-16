import {
  createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode,
} from 'react'
import { api } from './lib/api'
import type { ResolvedTheme, Settings, ThemePref } from './types'

const THEME_KEY = 'monitor-theme'
const MOTION_KEY = 'monitor-low-motion'
/**
 * 列表密度（W1-6 · 路线图 §4.1）。
 *
 * 为什么不进后端 settings：与侧栏折叠同一判断 —— 这是**纯本机外观偏好**，
 * 动后端 schema 要连带迁移与校验，收益不成比例（见 Shell.tsx 的 NAV_PREF_KEY 注释）。
 */
const DENSITY_KEY = 'monitor.density'

export type Density = 'comfortable' | 'compact'

interface ThemeCtx {
  pref: ThemePref
  resolved: ResolvedTheme
  setPref: (p: ThemePref) => void
  cycle: () => void
  lowMotion: boolean
  setLowMotion: (v: boolean) => void
  /** 列表行密度：comfortable=舒适 / compact=紧凑（令牌驱动，见 index.css 的 --row-pad-y） */
  density: Density
  setDensity: (d: Density) => void
  toggleDensity: () => void
  /** 后端同步失败时的降级提示（不阻塞界面） */
  settingsSyncError: string | null
}

const Ctx = createContext<ThemeCtx | null>(null)

/** 读本地存储；隐私模式/禁用存储时抛错按「没有值」处理，不能让回填链路中断。 */
function readStored(key: string): string | null {
  try {
    return localStorage.getItem(key)
  } catch {
    return null
  }
}

/** URL 深链接主题（`?theme=...`）；没有则 null。必 localStorage / 后端值都优先。 */
function readUrlThemePref(): ThemePref | null {
  try {
    const q = new URLSearchParams(window.location.search).get('theme')
    if (q === 'light' || q === 'dark' || q === 'system') return q
  } catch {
    /* 隐私模式 */
  }
  return null
}

function readInitialPref(): ThemePref {
  // 支持 ?theme=dark 深链接：便于静态截图比对与视觉回归
  const urlPref = readUrlThemePref()
  if (urlPref) return urlPref
  const saved = readStored(THEME_KEY)
  if (saved === 'light' || saved === 'dark' || saved === 'system') return saved
  return 'system'
}

function readInitialMotion(): boolean {
  try {
    const q = new URLSearchParams(window.location.search).get('motion')
    if (q === 'low') return true
    if (q === 'full') return false
    return readStored(MOTION_KEY) === '1'
  } catch {
    return false
  }
}

/** 支持 ?density=compact 深链接（视觉回归按场景固定外观时用），其余读本地存储。 */
function readInitialDensity(): Density {
  try {
    const q = new URLSearchParams(window.location.search).get('density')
    if (q === 'compact' || q === 'comfortable') return q
    return readStored(DENSITY_KEY) === 'compact' ? 'compact' : 'comfortable'
  } catch {
    return 'comfortable'
  }
}

export function ThemeProvider({ children }: { children: ReactNode }) {
  const [pref, setPrefState] = useState<ThemePref>(readInitialPref)
  const [lowMotion, setLowMotionState] = useState<boolean>(readInitialMotion)
  const [density, setDensityState] = useState<Density>(readInitialDensity)
  const [systemDark, setSystemDark] = useState<boolean>(() =>
    typeof window !== 'undefined' && window.matchMedia
      ? window.matchMedia('(prefers-color-scheme: dark)').matches
      : false,
  )
  const [settingsSyncError, setSettingsSyncError] = useState<string | null>(null)
  // 【F2-1′ · 2026-12-11】后端偏好**回填完成**前，落 DOM/storage 的 effect 不得先写
  // localStorage —— 否则挂载瞬间就写入 `'system'`，把「本地无值」这一事实抹掉，
  // 后端 `settings.theme` 永无机会生效（挂载 effect 的 `!localStorage.getItem` 恒 false）。
  const [hydrated, setHydrated] = useState(false)
  // 用户在 hydration 完成**之前**就点过主题 ⇒ 后端值不得覆盖刚做的选择。
  const prefTouched = useRef(false)

  // 跟随系统：媒体查询一旦变化立即生效（用户在 OS 里切深色，页面无需刷新即可同步）
  // 2026-10-17 L2：不再在挂载时重复 setState —— 初始值已由上面的 lazy init 同步读取，
  // 挂载后再写一次同值是纯冗余（React 虽会 bail out，但仍多一次调度，且在测试里
  // 会以「not wrapped in act」的形式制造噪音，把真正的 act 问题淹没）。
  useEffect(() => {
    if (!window.matchMedia) return
    const mq = window.matchMedia('(prefers-color-scheme: dark)')
    const handler = (e: MediaQueryListEvent) => setSystemDark(e.matches)
    mq.addEventListener('change', handler)
    return () => mq.removeEventListener('change', handler)
  }, [])

  const resolved: ResolvedTheme = pref === 'system' ? (systemDark ? 'dark' : 'light') : pref

  // 落 DOM + 本地存储（hydration 前不写：见 hydrated 的注释）
  useEffect(() => {
    if (!hydrated) return
    const root = document.documentElement
    root.classList.toggle('dark', resolved === 'dark')
    root.style.colorScheme = resolved
    try {
      localStorage.setItem(THEME_KEY, pref)
    } catch { /* ignore */ }
  }, [pref, resolved, hydrated])

  useEffect(() => {
    document.documentElement.classList.toggle('low-motion', lowMotion)
    try {
      localStorage.setItem(MOTION_KEY, lowMotion ? '1' : '0')
    } catch { /* ignore */ }
  }, [lowMotion])

  // 密度落 DOM：index.css 用 html[data-density="compact"] 覆盖行内距令牌。
  // index.html 的首屏脚本也会先写一次，避免"先舒适后紧凑"的抖动。
  useEffect(() => {
    document.documentElement.dataset.density = density
    try {
      localStorage.setItem(DENSITY_KEY, density)
    } catch { /* ignore */ }
  }, [density])

  // 首次挂载：把后端的偏好拉回来（优先级：URL 深链接 > 用户本次点击 > 本地存储 > 后端）
  useEffect(() => {
    let alive = true
    api.settings()
      .then((s: Settings) => {
        if (!alive) return
        if (!readUrlThemePref() && !prefTouched.current
            && !readStored(THEME_KEY) && s.theme) {
          setPrefState(s.theme)
        }
        if (!readStored(MOTION_KEY) && typeof s.lowMotion === 'boolean') {
          setLowMotionState(s.lowMotion)
        }
        setHydrated(true)
      })
      .catch((err: Error) => {
        if (!alive) return
        setSettingsSyncError(err.message)
        // 失败也必须放行 hydration：否则用户此后的选择永远不写 localStorage。
        setHydrated(true)
      })
    return () => { alive = false }
  }, [])

  /**
   * 【§313 续】同字段写回的「在途合并 + 末次补发」。
   *
   * 旧实现每次 setPref / setLowMotion 都直接发一个 PATCH：快速连点会发出 N 个
   * 并发请求，服务端按到达顺序应用 ⇒ 最终落库的可能是**旧值**，而界面已经
   * 显示末次选择（静默不一致）。这里按 patch 的字段集合分队列：在途期间只
   * 更新「待发的最新值」，前一个请求落地后补发一次 ⇒
   *   ① 单次点击仍然**立即发**（不引入定时器、不制造关窗丢失窗口）；
   *   ② 连点收敛为 2 次请求，而不是 N 次；
   *   ③ 补发必在首个之后 ⇒ 服务端最终值必为末次选择，乱序写不回来。
   * 与 lib/api.ts 的 GET 在途合并同族；但写操作不合并中间语义，只保留末值。
   */
  const pendingPatches = useRef<Map<string, Partial<Settings>>>(new Map())
  const inflightKeys = useRef<Set<string>>(new Set())
  // drain 在自身回调里递归，用 ref 打破 useCallback 的自引用 TDZ。
  const drainRef = useRef<(key: string) => void>(() => {})

  const drain = useCallback((key: string) => {
    const patch = pendingPatches.current.get(key)
    if (!patch) return
    pendingPatches.current.delete(key)
    inflightKeys.current.add(key)
    api.patchSettings(patch)
      .then(() => setSettingsSyncError(null))
      .catch((err: Error) => setSettingsSyncError(err.message))
      .finally(() => {
        inflightKeys.current.delete(key)
        if (pendingPatches.current.has(key)) drainRef.current(key)
      })
  }, [])
  drainRef.current = drain

  const persist = useCallback((patch: Partial<Settings>) => {
    const key = Object.keys(patch).sort().join(',')
    pendingPatches.current.set(key, { ...(pendingPatches.current.get(key) ?? {}), ...patch })
    if (!inflightKeys.current.has(key)) drainRef.current(key)
  }, [])

  const setPref = useCallback((p: ThemePref) => {
    prefTouched.current = true
    setPrefState(p)
    persist({ theme: p })
  }, [persist])

  const setLowMotion = useCallback((v: boolean) => {
    setLowMotionState(v)
    persist({ lowMotion: v })
  }, [persist])

  const cycle = useCallback(() => {
    setPref(pref === 'system' ? 'light' : pref === 'light' ? 'dark' : 'system')
  }, [pref, setPref])

  const setDensity = useCallback((d: Density) => {
    setDensityState(d)
  }, [])

  const toggleDensity = useCallback(() => {
    setDensityState((d) => (d === 'compact' ? 'comfortable' : 'compact'))
  }, [])

  const value = useMemo<ThemeCtx>(
    () => ({
      pref, resolved, setPref, cycle, lowMotion, setLowMotion,
      density, setDensity, toggleDensity, settingsSyncError,
    }),
    [
      pref, resolved, setPref, cycle, lowMotion, setLowMotion,
      density, setDensity, toggleDensity, settingsSyncError,
    ],
  )

  return <Ctx.Provider value={value}>{children}</Ctx.Provider>
}

export function useTheme(): ThemeCtx {
  const ctx = useContext(Ctx)
  if (!ctx) throw new Error('useTheme 必须在 ThemeProvider 内使用')
  return ctx
}

/** 是否应当关闭位移动画：系统偏好 或 应用内开关，任一命中即降级 */
export function useReducedMotion(): boolean {
  const { lowMotion } = useTheme()
  // 初始值同步读（lazy init），effect 只负责订阅后续变化 —— 与 ThemeProvider 同口径。
  // 原先写成 useState(false) + 挂载时 setSystemLow(mq.matches)：在「系统确实开了
  // reduced-motion」时等于先渲染成 false 再改成 true（闪一帧动画），并且是所有组件
  // （Timeline / 列表 / 图表都用它）挂载后的统一 setState，测试里表现为大批 act 噪音。
  const [systemLow, setSystemLow] = useState(() =>
    typeof window !== 'undefined' && window.matchMedia
      ? window.matchMedia('(prefers-reduced-motion: reduce)').matches
      : false,
  )
  useEffect(() => {
    if (!window.matchMedia) return
    const mq = window.matchMedia('(prefers-reduced-motion: reduce)')
    const h = (e: MediaQueryListEvent) => setSystemLow(e.matches)
    mq.addEventListener('change', h)
    return () => mq.removeEventListener('change', h)
  }, [])
  return lowMotion || systemLow
}
