/**
 * 页面级错误块的"在场"信号（极小全局计数，供 App 决定要不要再挂离线横幅）。
 *
 * 为什么需要：`App` 的离线横幅与页面自己的错误块（`StateBlock tone="error"`）
 * 会**同时**出现，两处文案与重试按钮重复 —— 实测（/api/stats 500）工作台同时显示
 * 「与后端连接中断 · 重试连接」与「无法加载工作台数据 · 重新加载」，同一句话说了两遍。
 * 横幅的价值在于「页面还显示着旧数据时提醒它可能过期」；页面已经在报错时它没有增量信息。
 *
 * 口径：只要当前有错误块在渲染，横幅就让路。计数而非布尔 —— 多个错误块共存时
 * 任意一个卸载都不该把横幅放回来。
 */
import { useEffect } from 'react'

let count = 0
const subs = new Set<() => void>()

function emit(): void {
  for (const fn of subs) fn()
}

export function subscribePageError(cb: () => void): () => void {
  subs.add(cb)
  return () => { subs.delete(cb) }
}

export function getPageError(): boolean {
  return count > 0
}

/** 由 `StateBlock` 在 `tone === 'error'` 时调用；`active=false` 时不占位。 */
export function usePageErrorSignal(active: boolean): void {
  useEffect(() => {
    if (!active) return
    count += 1
    emit()
    return () => {
      count -= 1
      emit()
    }
  }, [active])
}
