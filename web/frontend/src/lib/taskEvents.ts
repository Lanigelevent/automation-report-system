import type { TaskEvent } from '../types'
import { API_BASE as BASE } from './httpBase'

export interface StreamHandlers {
  onEvent: (ev: TaskEvent) => void
  onEnd?: () => void
  onError?: (err: Error) => void
}

/** SSE 帧分隔（空行）：规范允许 LF / CRLF / 两者混合 —— 匹配「连续两个换行」。 */
const FRAME_SEP = /(?:\r\n|\r|\n){2}/
/** SSE 行分隔：块内单行同样可能是 CRLF。 */
const LINE_SEP = /\r\n|\r|\n/
/**
 * SSE 空闲看门狗：后端每 15s 发一次 `: keep-alive` 注释帧（`tasks.py`），
 * 前端窗口与后端对齐并留 5s 余量 ⇒ 20s 无**任何**帧即认为连接已失活。
 * 没有它时，连接被中间设备悄悄掐断后 `reader.read()` 永久挂起，
 * 界面停在「运行中」直到用户刷新。
 */
const SSE_IDLE_TIMEOUT_MS = 20_000

/**
 * 订阅任务事件流（SSE）。
 *
 * 用 fetch + ReadableStream 手工解析，而不是 EventSource：
 *   · EventSource 在服务端正常收流后会**自动重连**，与「任务已完成」的语义冲突；
 *   · 需要携带 since 游标，让**新挂载的订阅**从指定 seq 起收流，而不是从头重放整段
 *     历史（Last-Event-ID 只能表达「上次收到了什么」，无法表达初始游标）。
 *
 * ⚠ 本实现是**单次连接**：流结束（收到服务端 `event: end`，或连接断开）即经
 *   onEnd / onError 通知调用方，**不做自动重连** —— 任务语义上「流结束＝任务已终态」，
 *   重连只会拉长终态判定。故 `since` 仅在首帧使用，收流过程中**无需维护游标**。
 *   （2026-10-16 更正：此前注释写「做精确续传」，而代码从不重连，那句是空头承诺；
 *   同时删掉了一个赋值后无人读取的 `cursor` 变量。）
 *
 * 返回一个取消函数，组件卸载时务必调用，避免连接泄漏。
 */
export function streamTaskEvents(taskId: string, since: number, handlers: StreamHandlers): () => void {
  const ctrl = new AbortController()
  let closed = false
  let ended = false
  let idleTimer: number | null = null

  const clearIdle = () => {
    if (idleTimer !== null) {
      window.clearTimeout(idleTimer)
      idleTimer = null
    }
  }
  /** 每收到一块数据就重置；到点仍无帧 ⇒ 报错并断开（交给调用方重连/报错）。 */
  const armIdle = () => {
    clearIdle()
    idleTimer = window.setTimeout(() => {
      if (closed || ended) return
      closed = true          // 先置位：ctrl.abort 引发的 read 失败不得再报一次
      ctrl.abort()
      handlers.onError?.(new Error(
        `事件流 ${SSE_IDLE_TIMEOUT_MS / 1000}s 无任何帧（连接可能已失活，请重试）`))
    }, SSE_IDLE_TIMEOUT_MS)
  }

  const run = async () => {
    try {
      // 【2026-12-25 审查轮】连接阶段也纳入 idle 窗口：后端接受 TCP 却迟迟不返回响应头时，
      // 没有这行会永久 pending（armIdle 原只在响应到手后启动）。
      armIdle()
      const res = await fetch(`${BASE}/tasks/${encodeURIComponent(taskId)}/events?since=${since}`, {
        signal: ctrl.signal,
        headers: { Accept: 'text/event-stream' },
      })
      if (!res.ok || !res.body) throw new Error(`事件流建立失败（HTTP ${res.status}）`)

      const reader = res.body.getReader()
      const decoder = new TextDecoder()
      let buffer = ''
      armIdle()

      while (!closed) {
        const { value, done } = await reader.read()
        // 【2026-10-16 修复】取消可能发生在本次 read 在途期间：`while (!closed)` 只守
        // **下一轮**循环，read 兑现后若不复查就会继续解析并回调 —— React 里表现为
        // 对已卸载组件 setState（卸载后仍收到一次事件）。此处立即复查。
        if (done || closed) break
        armIdle()               // 任何帧（含 keep-alive 注释）都算连接活着
        buffer += decoder.decode(value, { stream: true })

        // 【2026-10-16 修复】帧分隔按 SSE 规范同时接受 LF 与 CRLF（原实现只找 '\n\n'，
        // 后端或反代一旦改用 CRLF，全流会静默一条事件都收不到）。
        let m = FRAME_SEP.exec(buffer)
        while (m) {
          const chunk = buffer.slice(0, m.index)
          buffer = buffer.slice(m.index + m[0].length)
          for (const line of chunk.split(LINE_SEP)) {
            // end 一旦置位，**本块内**其后的 data 行也必须丢弃：SSE 的 end 与 data
            // 可能落在同一次 read() 的缓冲区里，原实现只在处理完整块之后才 break，
            // 于是 end 之后的「迟到事件」仍会触发 onEvent。
            // 这里**不**再查 closed：取消由外层 `if (done || closed) break` 统一拦截 ——
            // 外层那次检查与本循环之间没有 await，单线程下 closed 不可能中途变化，
            // 重复检查只会让「外层检查失效」这一缺陷无法被测试区分。
            if (ended) break
            if (line.startsWith('data: ')) {
              const ev = JSON.parse(line.slice(6)) as TaskEvent
              handlers.onEvent(ev)
            } else if (line.startsWith('event: end')) {
              ended = true
            }
          }
          if (ended) break
          m = FRAME_SEP.exec(buffer)
        }
        if (ended) break
      }
      if (!closed) handlers.onEnd?.()
    } catch (err) {
      if (!closed) handlers.onError?.(err as Error)
    } finally {
      clearIdle()
    }
  }

  void run()
  return () => {
    closed = true
    clearIdle()
    ctrl.abort()
  }
}
