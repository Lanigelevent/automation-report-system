import React from 'react'
import { createRoot } from 'react-dom/client'
import './index.css'
import { App } from './App'
import { ThemeProvider } from './theme'
import { ToastProvider } from './toast'
import { ErrorBoundary } from './components/ErrorBoundary'

const host = document.getElementById('root')
if (!host) {
  throw new Error('缺少 #root 挂载点，请检查 index.html')
}

createRoot(host).render(
  <React.StrictMode>
    <ThemeProvider>
      <ToastProvider>
        {/* 全局渲染期兜底（审查 M9）：渲染异常给可恢复 UI，而不是整页白屏 */}
        <ErrorBoundary>
          <App />
        </ErrorBoundary>
      </ToastProvider>
    </ThemeProvider>
  </React.StrictMode>,
)
