/**
 * 后端健康状态（跨组件共享的「连不上」信号）。
 *
 * 为什么需要它（2026-09-18 UAT 查出的实缺陷）：
 *   原先「请求失败」只在**初次加载**时体现为 `data.error`，
 *   而「已经加载过、之后刷新/切页时后端挂掉」这条路**完全没有反馈** ——
 *   实测：API 全部 reject 后连续 5 次采样（3.5s）都没有 toast、没有横幅、没有任何连接字样，
 *   界面停在旧内容，切到「报表任务」显示「0 个任务 / 还没有任务」。
 *   **用户分不清「确实没数据」与「连不上后端」**，甚至可能以为数据被清空了。
 *
 * 做法：在 `api.ts` 的统一请求出口登记成败 ——
 *   · 网络层失败（后端没起 / 断网）与 5xx → 记为「离线」并广播；
 *   · 任何一次请求成功 → 清除离线态（后端回来了就别一直挂着红条）；
 *   · **4xx 不算离线**：那是用户的输入问题（比如任务不存在），不是后端挂了。
 *
 * 为什么不做成 store/context：它是个**跨层的横切信号**（`api.ts` 是普通模块，
 * 不能依赖 React 上下文），用最薄的订阅模型最不容易出错，也便于单测。
 */

type Listener = (offline: string | null) => void

let offlineMessage: string | null = null
let lastOkAt: number | null = null
const listeners = new Set<Listener>()

/** 记一次失败：进入离线态并广播（重复失败不重复通知，避免横幅闪烁） */
export function reportApiDown(message: string): void {
  const msg = message || '无法连接后端服务'
  if (offlineMessage === msg) return
  offlineMessage = msg
  listeners.forEach((fn) => fn(offlineMessage))
}

/** 记一次成功：清除离线态（只有确实从离线切回在线时才广播） */
export function reportApiUp(): void {
  lastOkAt = Date.now()
  if (offlineMessage === null) return
  offlineMessage = null
  listeners.forEach((fn) => fn(null))
}

export function apiOffline(): string | null {
  return offlineMessage
}

export function apiLastOkAt(): number | null {
  return lastOkAt
}

export function subscribeApiHealth(fn: Listener): () => void {
  listeners.add(fn)
  return () => {
    listeners.delete(fn)
  }
}

/** 仅供测试：重置内部状态 */
export function resetApiHealth(): void {
  offlineMessage = null
  lastOkAt = null
  listeners.clear()
}
