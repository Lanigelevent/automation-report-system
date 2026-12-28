import { useCallback, useEffect, useMemo, useRef, useState, type DependencyList } from 'react'
import { useReducedMotion } from './theme'

/**
 * 元素入场交错。
 *
 * 关键点（踩过的坑）：动画结束后必须把 .anim-item 摘掉——`animation-fill-mode: both`
 * 会持续把 transform 钉在 `none`，从而压住 `.card-hover:hover` 的 translateY，
 * 表现为「卡片悬停不动」。所以这里挂类 + 监听 animationend 再摘类。
 */
export function useStagger<T extends HTMLElement>(deps: DependencyList = []) {
  const ref = useRef<T | null>(null)
  const reduced = useReducedMotion()

  useEffect(() => {
    const el = ref.current
    if (!el) return
    const kids = Array.from(el.children) as HTMLElement[]
    const teardown: Array<() => void> = []

    kids.forEach((child, i) => {
      child.style.setProperty('--i', String(Math.min(i, 5)))
      child.classList.remove('anim-item')
    })
    if (reduced) return
    // 只在整组触发时强制一次回流：旧实现每个子项各读一次 offsetWidth，
    // 长列表会变成 N 次布局抖动。这里把回流成本从 O(N) 降到 O(1)。
    void el.offsetWidth
    kids.forEach((child) => {
      child.classList.add('anim-item')
      const onEnd = (e: AnimationEvent) => {
        if (e.target !== child) return
        child.classList.remove('anim-item')
        child.removeEventListener('animationend', onEnd)
      }
      child.addEventListener('animationend', onEnd)
      teardown.push(() => child.removeEventListener('animationend', onEnd))
    })

    return () => teardown.forEach((fn) => fn())
    // 变参 hook 的设计语义：deps 数组的**逐项**比较（新增/删除一项都触发重放），
    // 数组身份无关 —— spread 是此处唯一正确写法，eslint 的静态告警不适用。
  }, [
    // eslint-disable-next-line react-hooks/exhaustive-deps -- 变参逐项比较，见上
    ...deps,
    reduced,
  ])

  return ref
}

/** 数值滚动（三次缓出）。从当前值继续，刷新时不再先跳回 0；reduced 时直接给终值。 */
export function useCountUp(target: number, decimals = 0, duration = 900): string {
  const reduced = useReducedMotion()
  const [value, setValue] = useState(() => (reduced ? target : 0))
  const valueRef = useRef(value)
  valueRef.current = value

  useEffect(() => {
    const from = valueRef.current
    if (reduced || Math.abs(target - from) < 1e-9) {
      valueRef.current = target
      setValue(target)
      return
    }
    let raf = 0
    const start = performance.now()
    const tick = (now: number) => {
      // 夹逼到 [0,1]：首帧时间可能早于 effect 内的 performance.now()。
      const p = Math.min(1, Math.max(0, (now - start) / duration))
      const next = from + (target - from) * (1 - Math.pow(1 - p, 3))
      valueRef.current = next
      setValue(next)
      if (p < 1) raf = requestAnimationFrame(tick)
    }
    raf = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(raf)
  }, [target, duration, reduced])

  return value.toFixed(decimals)
}

export interface AsyncState<T> {
  data: T | null
  error: string | null
  loading: boolean
  reload: () => void
  /** 局部合并（2026-10-07 审查 M9）：定向刷新后无需整包重拉时使用 */
  setData: (updater: (prev: T | null) => T | null) => void
}

export function useAsync<T>(fn: () => Promise<T>, deps: DependencyList = []): AsyncState<T> {
  const [data, setData] = useState<T | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  const [nonce, setNonce] = useState(0)
  const fnRef = useRef(fn)
  fnRef.current = fn

  useEffect(() => {
    let alive = true
    setLoading(true)
    fnRef.current()
      .then((d) => {
        if (!alive) return
        setData(d)
        setError(null)
      })
      .catch((e: Error) => {
        if (alive) setError(e.message)
      })
      .finally(() => {
        if (alive) setLoading(false)
      })
    return () => {
      alive = false
    }
    // 同上：变参逐项比较是设计语义，数组身份无关（nonce 单独承担"手动刷新"）。
  }, [
    // eslint-disable-next-line react-hooks/exhaustive-deps -- 变参逐项比较，见上
    ...deps,
    nonce,
  ])

  const reload = useCallback(() => setNonce((n) => n + 1), [])
  // 【§313】返回对象必须**引用稳定**：App 的 create* 回调依赖整份 shared
  // （这本身是合法用法），此前每次 App 重渲染都让这个对象换身份 ⇒ 四个回调
  // 全重建 ⇒ §312 给页面包的 memo 被 props 打穿（改前实测工作台多渲染一次）。
  // setState 的 setter 与 reload 都稳定，故只有真实数据态变化才换引用。
  // ⚠ 只修这一处，**不改调用侧依赖**：双注入实证显示「把依赖收窄到 reloadAll」
  // 在 useMemo 在场时没有任何可观察行为差异（判据抓不到），属无牙改动，已撤销。
  return useMemo(
    () => ({ data, error, loading, reload, setData }),
    [data, error, loading, reload, setData],
  )
}

/** 视口是否达到某个宽度（用于「移动端才渲染底部吸附栏」这类结构性差异） */
export function useMediaQuery(query: string): boolean {
  const [matches, setMatches] = useState(() =>
    typeof window !== 'undefined' && window.matchMedia ? window.matchMedia(query).matches : false,
  )
  useEffect(() => {
    if (!window.matchMedia) return
    const mq = window.matchMedia(query)
    setMatches(mq.matches)
    const h = (e: MediaQueryListEvent) => setMatches(e.matches)
    mq.addEventListener('change', h)
    return () => mq.removeEventListener('change', h)
  }, [query])
  return matches
}

/** 应用内路由离页守卫：返回 false 阻止路由切换。 */
export type NavGuard = (target: string) => boolean
const navGuards = new Set<NavGuard>()

/** 注册离页守卫并返回注销函数；多守卫全部放行才切页。 */
export function registerNavGuard(guard: NavGuard): () => void {
  navGuards.add(guard)
  return () => { navGuards.delete(guard) }
}

/** 是否有任意守卫拒绝切到 target（target 不含前导 #/）。 */
export function canNavigate(target: string): boolean {
  for (const guard of navGuards) {
    if (!guard(target)) return false
  }
  return true
}

/** 下一次 hashchange 若是 navigate() 已确认过的目标就跳过重复守卫询问。 */
let bypassHash: string | null = null

/** 简易 hash 路由：#/home、#/import、#/task/t-demo、#/settings、#/points */
export function useHashRoute(): [string, string[]] {
  const read = (): string[] => window.location.hash.replace(/^#\/?/, '').split('/').filter(Boolean)

  // ⚠ `parts` 必须是 **state**，不能在渲染期从 window.location.hash 现算。
  // 曾经的写法是「route 走 state、parts 现算」，于是重渲染只由 route 这个**字符串**驱动：
  // 列表与详情同属 `task` 段（#/task → #/task/t-xxx），route 两次都是 'task'，
  // setRoute('task') 值不变 → React bail out → parts 不更新 → 页面不换。
  // 表现：**浏览器后退/前进在 列表↔详情 之间失效**（地址栏变了、内容不变）。
  // 应用内部导航之所以"看着正常"，只是因为它顺带调了 setActionBar(...) 强行触发渲染 —— 侥幸。
  // 修法：把 parts 提为 state，并每次 set 一个**新数组**（引用必变，永远不 bail）。
  const [parts, setParts] = useState<string[]>(read)
  const acceptedHash = useRef<string>(window.location.hash)

  useEffect(() => {
    const h = () => {
      const nextHash = window.location.hash
      const bypassed = bypassHash === nextHash
      bypassHash = null
      const target = nextHash.replace(/^#\/?/, '')
      if (!bypassed && !canNavigate(target)) {
        // 浏览器后退/手动改 hash 无法被 beforeunload 拦住：守卫拒绝时把地址静默改回
        // 已接受的路由（replaceState 不再触发 hashchange），React 状态保持原页面。
        const prev = acceptedHash.current
        const url = prev || `${window.location.pathname}${window.location.search}`
        window.history.replaceState(null, '', url)
        return
      }
      acceptedHash.current = nextHash
      setParts(read())
    }
    window.addEventListener('hashchange', h)
    return () => window.removeEventListener('hashchange', h)
  }, [])

  return [parts[0] || 'home', parts]
}

export function navigate(path: string): void {
  const target = `#/${path.replace(/^\/+/, '')}`
  if (target === window.location.hash) return
  if (!canNavigate(target.replace(/^#\/?/, ''))) return
  bypassHash = target
  window.location.hash = target
}

const PREFETCH_EVENTS = ['pointerdown', 'keydown', 'touchstart', 'wheel']

/**
 * 首次真实交互后才在空闲时段分批预取路由 chunk。
 *
 * 不在挂载即预取：首屏还要拉数据与绘制，立即解析四个页面会抢占主线程；
 * 第一次 pointerdown/keydown/touchstart/wheel 之后说明用户大概率继续操作，再按
 * requestIdleCallback 逐个加载，逐批之间让出主线程。
 */
export function useIdlePrefetch(loaders: ReadonlyArray<() => Promise<unknown>>): void {
  const loadersRef = useRef(loaders)
  loadersRef.current = loaders
  useEffect(() => {
    let cancelled = false
    let idleId = 0
    let timerId = 0
    let started = false
    let index = 0
    const schedule = () => {
      if (cancelled || started === false) return
      if (window.requestIdleCallback) {
        idleId = window.requestIdleCallback(step, { timeout: 2500 })
      } else {
        timerId = window.setTimeout(step, 350)
      }
    }
    const step = () => {
      if (cancelled || index >= loadersRef.current.length) return
      const loader = loadersRef.current[index++]
      void loader()
        .catch(() => { /* 预取失败不阻塞页面；真正导航时由 lazy 重试 */ })
        .finally(schedule)
    }
    const onInteract = () => {
      if (started) return
      started = true
      for (const ev of PREFETCH_EVENTS) window.removeEventListener(ev, onInteract, true)
      schedule()
    }
    for (const ev of PREFETCH_EVENTS) {
      window.addEventListener(ev, onInteract, { passive: true, capture: true })
    }
    return () => {
      cancelled = true
      for (const ev of PREFETCH_EVENTS) window.removeEventListener(ev, onInteract, true)
      if (idleId) window.cancelIdleCallback?.(idleId)
      if (timerId) window.clearTimeout(timerId)
    }
  }, [])
}
