/**
 * 模态对话框的键盘与滚动契约（W1-6 抽出，ConfirmDialog 原实现搬入）。
 *
 * 为什么抽成钩子：命令面板与快捷键地图是**新的两个模态**，若各抄一遍焦点陷阱，
 * 迟早只有一处修对了「Tab 回绕 / Esc / 初始焦点 / 锁 body 滚动」。a11y 测试也只能
 * 覆盖到抄得最认真的那个。抽出来后三个对话框共用同一条实现，测试对每个都成立。
 *
 * 契约（与 `tools/_verify_ui_web.py` 的 A 系列、`a11y.test.tsx` 的 axe 判据一致）：
 *   · Esc 触发 `onClose`（`closeOnEsc=false` 时用于"执行中不许关窗"）；
 *   · Tab / Shift+Tab 在对话框内循环，焦点不得游走到背景页面；
 *   · 打开时初始焦点落到 `initialFocusRef`，缺省为第一个可聚焦元素；
 *   · 可选锁 `body` 滚动，关闭后还原原值（不是硬写成空串）。
 *
 * ⚠ `onClose` / `closeOnEsc` 用 ref 持有最新值：若把它们放进 effect 依赖，
 * 父组件每次渲染（内联箭头函数）都会让 effect 重跑 ⇒ 重复聚焦、反复锁滚动。
 */
import { useEffect, useRef, type RefObject } from 'react'

const FOCUSABLE = [
  'button:not([disabled])',
  '[href]',
  'input:not([disabled])',
  'select:not([disabled])',
  'textarea:not([disabled])',
  '[tabindex]:not([tabindex="-1"])',
].join(', ')

/**
 * 找对话框所在页面的**真实滚动容器**（`Shell.tsx` 的 `<main class="scroll-area">`）。
 *
 * 【F2-3 · 2026-12-11】弹层此前锁 `document.body.style.overflow`，而页面实际滚动的是
 * Shell 的 `main.scroll-area` ⇒ 弹层打开时背后照样能滚（锁了个不滚的元素）。
 * 从 dialog 根节点向上找最近祖先；找不到（弹层挂在 Shell 外 / 测试直接 render）
 * ⇒ 返回 null，由调用方回落 `document.body`（11 个共用调用点，不能假设都在 Shell 里）。
 */
function findScrollContainer(from: HTMLElement | null): HTMLElement | null {
  let el: HTMLElement | null = from
  while (el) {
    if (el.classList?.contains('scroll-area')) return el
    el = el.parentElement
  }
  return null
}

export interface DialogA11yOptions {
  open: boolean
  /** 对话框根节点（焦点陷阱的边界） */
  rootRef: RefObject<HTMLElement | null>
  /** 打开后先聚焦谁；缺省为根节点内第一个可聚焦元素 */
  initialFocusRef?: RefObject<HTMLElement | null>
  onClose: () => void
  /** false = Esc 无效（例如不可撤销操作正在执行） */
  closeOnEsc?: boolean
  /** 打开期间是否锁 body 滚动（默认锁） */
  lockScroll?: boolean
}

export function useDialogA11y({
  open, rootRef, initialFocusRef, onClose, closeOnEsc = true, lockScroll = true,
}: DialogA11yOptions): void {
  const closeRef = useRef(onClose)
  closeRef.current = onClose
  const escRef = useRef(closeOnEsc)
  escRef.current = closeOnEsc

  useEffect(() => {
    if (!open) return
    // 打开它的那个人：关闭后焦点要还回去。键盘用户按 Esc 关掉弹窗后焦点会落到
    // <body>，只能从头 Tab 一遍（实测：命令面板 / 快捷键地图 / 确认框都这样）。
    const opener = document.activeElement instanceof HTMLElement ? document.activeElement : null
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && escRef.current) {
        closeRef.current()
        return
      }
      if (e.key !== 'Tab') return
      const root = rootRef.current
      if (!root) return
      const focusables = Array.from(root.querySelectorAll<HTMLElement>(FOCUSABLE))
      if (focusables.length === 0) {
        e.preventDefault()
        return
      }
      const first = focusables[0]
      const last = focusables[focusables.length - 1]
      const active = document.activeElement
      if (!root.contains(active)) {
        e.preventDefault()
        first.focus()
      } else if (e.shiftKey && active === first) {
        e.preventDefault()
        last.focus()
      } else if (!e.shiftKey && active === last) {
        e.preventDefault()
        first.focus()
      }
    }
    document.addEventListener('keydown', onKey)
    // 锁**真实滚动容器**（找不到则回落 body）—— 见 findScrollContainer 的注释。
    const scrollEl = lockScroll
      ? (findScrollContainer(rootRef.current) ?? document.body)
      : null
    const prev = scrollEl ? scrollEl.style.overflow : ''
    if (scrollEl) scrollEl.style.overflow = 'hidden'
    const target = initialFocusRef?.current
      ?? rootRef.current?.querySelector<HTMLElement>(FOCUSABLE)
      ?? null
    // 延后一拍：对话框刚挂载时浏览器可能还没把 DOM 布置完，立即 focus 在部分 WebView 上会落空
    const timer = window.setTimeout(() => target?.focus(), 0)
    return () => {
      document.removeEventListener('keydown', onKey)
      if (scrollEl) scrollEl.style.overflow = prev
      window.clearTimeout(timer)
      // 只在元素还在文档里时还焦点：弹窗是"跳页后卸载"的话原元素可能已被换掉。
      if (opener && document.contains(opener)) opener.focus()
    }
  }, [open, lockScroll, rootRef, initialFocusRef])
}
