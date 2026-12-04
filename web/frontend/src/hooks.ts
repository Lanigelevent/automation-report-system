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
      child.style.setProperty('--i', String(Math.min(i, 7)))
      child.classList.remove('anim-item')
      if (reduced) return
      void child.offsetWidth // 强制回流，保证重复触发时动画能重启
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

/** 数值滚动（900ms 三次缓出）。reduced 时直接给终值，不做动画。 */
export function useCountUp(target: number, decimals = 0, duration = 900): string {
  const reduced = useReducedMotion()
  const [value, setValue] = useState(() => (reduced ? target : 0))

  useEffect(() => {
    if (reduced) {
      setValue(target)
      return
    }
    let raf = 0
    const start = performance.now()
    setValue(0)
    const tick = (now: number) => {
      // ⚠ **必须夹逼到 [0,1]**（2026-10-25 修）：`requestAnimationFrame` 回调收到的
      //   `now` 是**那一帧的起始时刻**，它可能**早于**上面取的 `performance.now()`
      //   （首帧已经画了一半时才挂 effect 就会这样）⇒ `p` 为**负**
      //   ⇒ `target * (1 - (1 - p)^3)` 算出**大负数**（target=12、p≈-4.4 ⇒ -1859）
      //   ⇒ 仪表盘的 KPI 卡会**真的闪出「本周已交付 -1859 份」**。
      //   实测：CI 的前端覆盖率轮（v8 插桩后首帧被拖慢）撞上，
      //   `src/pages/Dashboard.test.tsx` 的「本周已交付」断言当场判红
      //   （本地按同样手法复现：旧实现渲染出 **-1924**）。
      const p = Math.min(1, Math.max(0, (now - start) / duration))
      setValue(target * (1 - Math.pow(1 - p, 3)))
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

/** 简易 hash 路由：#/home、#/import、#/task/t-demo、#/settings */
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

  useEffect(() => {
    const h = () => setParts(read())
    window.addEventListener('hashchange', h)
    return () => window.removeEventListener('hashchange', h)
  }, [])

  return [parts[0] || 'home', parts]
}

export function navigate(path: string): void {
  window.location.hash = `#/${path.replace(/^\/+/, '')}`
}
