import {
  createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode,
} from 'react'

type Tone = 'info' | 'ok' | 'warn' | 'error'

/** toast 上的操作按钮（W2-2：删除后的「撤销」）。 */
export interface ToastAction {
  label: string
  onClick: () => void
}

export interface ToastOptions {
  /**
   * 存活时长（毫秒）。默认 2600ms（既有行为逐字不变）。
   *
   * 【W2-2】删除撤销需要**与后端延迟窗口同长**（5000ms）：toast 先消失而窗口还在，
   * 用户就会看到"提示没了但记录还没删"的错位；反过来窗口先结束、按钮还挂着，
   * 点下去只会得到 410。两边用同一个常量（见 ImportData 的 UNDO_DELAY_MS）。
   */
  durationMs?: number
  /** 操作按钮；点击后 toast 立即消失，再执行回调。 */
  action?: ToastAction
}

interface ToastItem {
  id: number
  message: string
  tone: Tone
  action?: ToastAction
}

interface ToastCtx {
  show: (message: string, tone?: Tone, opts?: ToastOptions) => void
}

const Ctx = createContext<ToastCtx | null>(null)

const TONE_CLS: Record<Tone, string> = {
  info: '',
  ok: 'text-ok',
  warn: 'text-warn',
  error: 'text-danger',
}

export function ToastProvider({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<ToastItem[]>([])
  const seq = useRef(0)
  /**
   * 自动消失的定时器句柄。
   *
   * 为什么要记：原来 `show()` 里的 `window.setTimeout` **无人持有**。toast 只活
   * 2600ms，而 Provider 可能先卸载（路由切换、用例结束）——定时器照样到点执行，
   * 对已卸载组件 setState。浏览器里这无害（React 直接丢弃），但测试环境下
   * jsdom 已被拆除，`window` 都不在了 → `ReferenceError: window is not defined`
   * 抛成**未捕获异常**，vitest 记一条 unhandled error 并警告"可能造成假通过"。
   *
   * 该泄漏是既有的（本轮实测约 1/4 概率被计时扰动触发），但它会污染**整个套件**的
   * 可信度判读：出现 unhandled error 时，谁也说不清是不是自己的用例有问题。
   * 卸载时统一清干净，两种环境都正确。
   */
  const timers = useRef<number[]>([])

  useEffect(() => () => {
    for (const id of timers.current) window.clearTimeout(id)
    timers.current = []
  }, [])

  const show = useCallback((message: string, tone: Tone = 'info', opts?: ToastOptions) => {
    const id = ++seq.current
    setItems((prev) => [...prev.slice(-2), { id, message, tone, action: opts?.action }])
    const handle = window.setTimeout(() => {
      setItems((prev) => prev.filter((t) => t.id !== id))
      timers.current = timers.current.filter((h) => h !== handle)
      // 【§386】多行报错（如后端整批拒绝，最多 20 条）默认停留 8s：2.6s 来不及读完，
      // 用户就只能重按一次保存来"再看一眼"。单行仍 2600ms —— 既有行为逐字不变。
      // 2026-12-07：单行**错误**回执抬到 6s（成功/提示仍 2.6s）—— 错误是用户最需要
      // 读完的那条，2.6s 只够扫一眼标题。
    }, opts?.durationMs ?? (message.includes('\n') ? 8000 : tone === 'error' ? 6000 : 2600))
    timers.current.push(handle)
  }, [])

  /** 点操作按钮：先摘掉这条 toast，再执行回调（回调负责真正的业务动作）。 */
  const act = useCallback((id: number, action: ToastAction) => {
    setItems((prev) => prev.filter((t) => t.id !== id))
    action.onClick()
  }, [])

  const value = useMemo(() => ({ show }), [show])

  return (
    <Ctx.Provider value={value}>
      {children}
      {/*
        role="status" + aria-live="polite"（2026-10-06 前端测试基建）：
        此前 toast 区域是纯视觉容器 —— 屏幕阅读器用户**听不到**任何操作回执
        （"校验未通过"、"参数未保存"这类关键信息只出现在这里）。
        加上后既补上了 WCAG 4.1.3（Status Messages），也让测试能按语义定位
        toast 文案，而不必去匹配 CSS 类名（那是实现细节，改样式就会误伤测试）。
      */}
      {/*
        两个容器：普通回执 polite、错误 assertive —— 错误此前也走 polite，
        读屏用户要等当前朗读结束才听到「保存失败」，容易错过。
        位置：移动端底部有 68px 标签栏 + 吸附操作栏，bottom-7 会把 toast 压在它们下面。
      */}
      <div
        role="status"
        aria-live="polite"
        className="pointer-events-none fixed inset-x-0 bottom-[calc(96px+env(safe-area-inset-bottom))] z-[90] flex flex-col items-center gap-2 px-4 md:bottom-7"
      >
        {items.filter((t) => t.tone !== 'error').map((t) => (
          <div
            key={t.id}
            // 【§386】多行报错走 `--multiline` 变体：胶囊（inline-flex + rounded-full）
            // 装不下最多 20 行的整批拒绝——会撑成横跨屏幕的巨大药丸、把"哪一条错了"
            // 糊成一片。单行不加该类，视觉与既有完全一致（零回归由 toast.test 钉住）。
            className={t.message.includes('\n')
              ? 'toast-item toast-item--multiline pointer-events-auto'
              : 'toast-item pointer-events-auto'}
          >
            <span className={TONE_CLS[t.tone]}>{t.message}</span>
            {t.action ? (
              <button
                type="button"
                className="toast-action"
                onClick={() => act(t.id, t.action as ToastAction)}
              >
                {t.action.label}
              </button>
            ) : null}
          </div>
        ))}
      </div>
      {/* 仅在真有错误回执时挂载：常驻一个空的 role=alert 会让"页面上有没有告警"的
          判据（含读屏与测试的 getByRole('alert')）恒真。 */}
      {items.some((t) => t.tone === 'error') ? (
      <div
        role="alert"
        aria-live="assertive"
        className="pointer-events-none fixed inset-x-0 bottom-[calc(96px+env(safe-area-inset-bottom))] z-[91] flex flex-col items-center gap-2 px-4 md:bottom-7"
      >
        {items.filter((t) => t.tone === 'error').map((t) => (
          <div
            key={t.id}
            className={t.message.includes('\n')
              ? 'toast-item toast-item--multiline pointer-events-auto'
              : 'toast-item pointer-events-auto'}
          >
            <span className={TONE_CLS[t.tone]}>{t.message}</span>
            {t.action ? (
              <button
                type="button"
                className="toast-action"
                onClick={() => act(t.id, t.action as ToastAction)}
              >
                {t.action.label}
              </button>
            ) : null}
          </div>
        ))}
      </div>
      ) : null}
    </Ctx.Provider>
  )
}

export function useToast(): ToastCtx {
  const ctx = useContext(Ctx)
  if (!ctx) throw new Error('useToast 必须在 ToastProvider 内使用')
  return ctx
}
