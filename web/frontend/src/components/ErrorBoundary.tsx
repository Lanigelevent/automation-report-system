import { Component, type ErrorInfo, type ReactNode } from 'react'

interface Props { children: ReactNode }
interface State { error: Error | null }

/** 全局兜底（2026-10-07 审查 M9）：渲染期异常不再整页白屏。
 *
 * 此前 main.tsx 直接挂 App，任何渲染期异常（如条件 Hook）都会把整棵树掀掉，
 * 用户只看到白屏、无任何提示。挂一层 ErrorBoundary 后：兜底 UI 给出可照做的
 * 指引（刷新 / 回首页），控制台仍保留完整堆栈供排障。
 * 注意：只兜「渲染期」——事件回调里的异步错误由各调用点的 toast/ApiError 负责。
 */
export class ErrorBoundary extends Component<Props, State> {
  state: State = { error: null }

  static getDerivedStateFromError(error: Error): State {
    return { error }
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    // 控制台留全量信息（dev 才看得见；生产是打包后的压缩堆栈，聊胜于无）
    console.error('[ErrorBoundary] 渲染期异常：', error, info.componentStack)
  }

  render() {
    const { error } = this.state
    if (!error) return this.props.children
    return (
      <div className="min-h-screen flex items-center justify-center p-8
                      bg-slate-50 text-slate-800 dark:bg-slate-900 dark:text-slate-100">
        <div className="max-w-lg w-full space-y-4 text-center">
          <h1 className="text-lg font-semibold">界面出了点问题</h1>
          <p className="text-sm opacity-80">
            页面渲染时发生错误，下面的操作通常可以恢复；若反复出现，请把右侧信息反馈给维护者：
          </p>
          <pre className="text-xs text-left bg-slate-100 dark:bg-slate-800 rounded p-3 overflow-auto max-h-40 whitespace-pre-wrap">
            {error.message}
          </pre>
          <div className="flex justify-center gap-3">
            <button
              className="px-4 py-2 rounded-md bg-slate-200 hover:bg-slate-300
                         dark:bg-slate-700 dark:hover:bg-slate-600 text-sm"
              onClick={() => this.setState({ error: null })}
            >
              重试渲染
            </button>
            <button
              className="px-4 py-2 rounded-md bg-blue-600 hover:bg-blue-500 text-white text-sm"
              onClick={() => { window.location.hash = '#/'; this.setState({ error: null }) }}
            >
              回首页
            </button>
          </div>
        </div>
      </div>
    )
  }
}
