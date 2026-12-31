import { reportApiDown, reportApiUp } from './apiHealth'
import { API_BASE as BASE } from './httpBase'

export const OFFLINE_HINT = '无法连接后端服务（请确认程序已启动；开发模式下是 web/backend/run.py）'

/** 同步请求超时（2026-10-16 补齐）：此前所有 fetch 都**没有超时** —— 后端进程挂死
 *  （或 TCP 半开、防火墙静默丢包）时 fetch 会永久 pending，界面停在 loading 自旋，
 *  用户既拿不到错误也点不动。超时后归入「后端不可用」并给出可照做的提示。
 *  30s 的取值：后端同步端点实测都在数百 ms 级（最慢的 data-preview matrix 也是秒级），
 *  留足两个数量级余量以免误伤；**长连接 SSE 不适用**（见 streamTaskEvents）。 */
export const REQUEST_TIMEOUT_MS = 30_000
/** 安装包下载：几十 MB 的外网拉取，30s 常规窗口不够；10 分钟只防「永远挂着」。 */
export const DOWNLOAD_TIMEOUT_MS = 10 * 60_000
/** 超时文案按**本次**窗口生成（此前只有一条 30s 文案，上传/导出实际窗口更长 ⇒ 谎报）。 */
export function timeoutHint(ms: number): string {
  return `请求超时（${Math.round(ms / 1000)}s 无响应）——后端可能已挂死，请检查后重试`
}

/**
 * 给单次 fetch 装上超时，并把「调用方自己的取消信号」合并进来。
 *
 * 为什么不用 `AbortSignal.any`：它在较旧的 WebView2 / jsdom 上不一定存在，而本函数
 * 是**每条请求**的必经路径，用可选链探测只会把兼容问题推到运行时。手工监听外部
 * signal 更稳，且能区分「谁取消的」（见 request 的 catch）。
 */
export function withTimeout(ms: number, outer?: AbortSignal | null) {
  const ctrl = new AbortController()
  const timer = setTimeout(
    () => ctrl.abort(new DOMException(`超时（${ms / 1000}s）`, 'TimeoutError')), ms)
  if (outer) {
    if (outer.aborted) ctrl.abort()
    else outer.addEventListener('abort', () => ctrl.abort(), { once: true })
  }
  return { signal: ctrl.signal, settled: () => clearTimeout(timer) }
}

export class ApiError extends Error {
  status: number
  constructor(message: string, status: number) {
    super(message)
    this.name = 'ApiError'
    this.status = status
  }
}

async function unwrap<T>(res: Response): Promise<T> {
  const text = await res.text()
  let body: { ok?: boolean; data?: T; error?: { message?: string } } | null
  try {
    body = text ? JSON.parse(text) : null
  } catch {
    throw new ApiError(`响应不是合法 JSON（HTTP ${res.status}）`, res.status)
  }
  if (!res.ok || !body?.ok) {
    const msg = body?.error?.message || `请求失败（HTTP ${res.status}）`
    // 只有 5xx 记为「后端离线」；4xx 是用户的输入问题（如任务不存在），不该挂红条
    if (res.status >= 500) reportApiDown(msg)
    throw new ApiError(msg, res.status)
  }
  reportApiUp()
  // 信封守卫（2026-10-07 审查低#6）：ok=true 但缺 data 字段时给出明确错误，
  // 而不是 undefined 静默穿透到调用方变成莫名白屏/undefined.message。
  if (body?.data === undefined) {
    throw new ApiError(`响应缺少 data 字段（HTTP ${res.status}）`, res.status)
  }
  return body.data as T
}

/**
 * 同一 GET 的**在途**合并（2026-11-13 性能优化）。
 *
 * 要消灭的真实重复：`ThemeProvider` 挂载即读一次 `/system/settings`（把后端外观
 * 偏好拉回来），而 `App` 的引导七个 GET 里也有 `/system/settings` —— 两个 effect
 * 在同一次提交里并发发出，同一份数据被拉两遍。侧栏「常用模板」与 App 的模板引导
 * 是同族问题（kind 不同 ⇒ URL 不同 ⇒ 不会被误合并，各自照常发）。
 *
 * 口径（刻意收窄，别放宽）：
 *   · 只合并**同一个 URL**（路径 + query 完全一致）的**并发**请求；
 *   · 只合并**在途**的：响应到手（无论成败）立即撤表 —— **绝不缓存结果**。
 *     设置页 PATCH 之后必须马上看得到新值；缓存会把「改完不生效」变成静默不一致；
 *   · 只合并**无外部 signal** 的 GET：带 signal 的调用方是**要能取消**的
 *     （数据预览连点时取消旧请求），合并会让取消语义跑到另一个调用方头上；
 *   · 写操作（POST/PATCH/DELETE）与 multipart 一律不合并 —— 语义上也不该合并。
 */
const inflightGets = new Map<string, Promise<unknown>>()

/** 派生 promise 的善后：只撤表，不改变调用方看到的成败（也不制造新的未处理拒绝）。 */
function settleInflight(key: string, p: Promise<unknown>): void {
  const drop = () => { if (inflightGets.get(key) === p) inflightGets.delete(key) }
  p.then(drop, drop)
}

export async function request<T>(
  path: string,
  init?: RequestInit,
  /** 本次请求的窗口；缺省 30s。下载安装包等长任务显式给更长的值。 */
  timeoutMs: number = REQUEST_TIMEOUT_MS,
): Promise<T> {
  const method = (init?.method ?? 'GET').toUpperCase()
  // 在途合并只对「无外部取消信号」的 GET 生效（理由见 inflightGets 注释）。
  if (method === 'GET' && !init?.signal) {
    const key = BASE + path
    const hit = inflightGets.get(key)
    if (hit) return hit as Promise<T>
    const p = send<T>(path, init, timeoutMs)
    inflightGets.set(key, p)
    settleInflight(key, p)
    return p
  }
  if (method !== 'GET') {
    // 写操作结束（无论成败）后，写前发出的在途 GET 可能携带旧状态：清空在途表，
    // 避免写后的新 GET 合并到旧响应上（表现为刚保存的值又被旧配置回写）。
    return send<T>(path, init, timeoutMs).finally(() => { inflightGets.clear() })
  }
  return send<T>(path, init, timeoutMs)
}

/** request 的发送本体（超时 / 离线文案 / 信封解包），不含合并逻辑。 */
async function send<T>(
  path: string,
  init?: RequestInit,
  timeoutMs: number = REQUEST_TIMEOUT_MS,
): Promise<T> {
  const t = withTimeout(timeoutMs, init?.signal)
  let res: Response
  try {
    res = await fetch(BASE + path, {
      ...init,
      signal: t.signal,
      headers: { 'Content-Type': 'application/json', ...(init?.headers || {}) },
    })
  } catch (err) {
    // 【2026-10-16 修复】三种失败必须区分 —— 此前一律按「网络层失败」处理，其中两种是错的：
    //   · 调用方**主动取消**（如数据预览连点时取消旧请求）：不是故障，更不该挂出
    //     「连不上后端」横幅；原样上抛，由调用方按取消处理；
    //   · **超时**：后端不可用，用超时文案；
    //   · 其余（后端没起 / 断网 → TypeError）：离线文案。
    if (init?.signal?.aborted) throw err
    const msg = t.signal.aborted ? timeoutHint(timeoutMs) : OFFLINE_HINT
    // 上报离线态 —— 这是界面那条「连不上」横幅的唯一数据来源（UAT 缺陷修复）。
    reportApiDown(msg)
    throw new ApiError(msg, 0)
  }
  // 【F2-2 · 2026-12-11】超时窗口必须覆盖**响应体读取**（unwrap 里的 res.text）。
  // 旧实现 finally 里立刻 t.settled() ⇒ 头到了、体不到时定时器已被清掉 ⇒ 永久 loading。
  try {
    return await unwrap<T>(res)
  } catch (err) {
    if (err instanceof ApiError) throw err
    if (init?.signal?.aborted) throw err
    if (t.signal.aborted) {
      const msg = timeoutHint(timeoutMs)
      reportApiDown(msg)
      throw new ApiError(msg, 0)
    }
    throw err
  } finally {
    t.settled()
  }
}

/** multipart 专用出口（2026-10-04 R1 修复 F1）：**不得**经 request()——
 *  request 会强制塞 `Content-Type: application/json`，既没有 multipart boundary
 *  又向服务器谎报类型，后端 `request.files` 恒空（importLedger 曾因此整体不可用）。
 *  不设 Content-Type 时浏览器自动生成带 boundary 的 multipart 头。 */
export async function requestForm<T>(path: string, form: FormData): Promise<T> {
  // 上传可能较大（模板 / 台账文件），给它更宽的窗口：4 倍常规超时
  const t = withTimeout(REQUEST_TIMEOUT_MS * 4)
  let res: Response
  try {
    // 不设 Content-Type：浏览器自动生成带 boundary 的 multipart 头
    res = await fetch(BASE + path, { method: 'POST', body: form, signal: t.signal })
  } catch {
    const msg = t.signal.aborted ? timeoutHint(REQUEST_TIMEOUT_MS * 4) : OFFLINE_HINT
    reportApiDown(msg)
    throw new ApiError(msg, 0)
  }
  // 【F2-2 · 2026-12-11】同 send()：超时窗口覆盖响应体读取。
  try {
    return await unwrap<T>(res)
  } catch (err) {
    if (err instanceof ApiError) throw err
    if (t.signal.aborted) {
      const msg = timeoutHint(REQUEST_TIMEOUT_MS * 4)
      reportApiDown(msg)
      throw new ApiError(msg, 0)
    }
    throw err
  } finally {
    t.settled()
  }
}
