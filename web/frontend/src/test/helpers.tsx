// 测试共用渲染辅助（2026-10-06 前端测试基建 · 评审 P2-I 项）
//
// 为什么需要：项目的 `ui.tsx` / `blocks.tsx` / `LineChart` 等组件经 `useTheme`
// 与 `useToast` 取上下文，**不在对应 Provider 内直接渲染会抛**：
//   Error: useTheme 必须在 ThemeProvider 内使用
// 这不是组件的 bug，而是它们的设计（App.tsx 在最外层包了两个 Provider）。
// 逐个测试文件各写一遍包裹逻辑会重复且易漏，故收在此处。
//
// ⚠ 只做**渲染容器**的组装，不 mock 业务逻辑 —— 上下文是真的，
// 这样测到的才是真实渲染路径。
import type { ReactElement } from 'react'
import { render, screen, type RenderResult } from '@testing-library/react'

import { ThemeProvider } from '../theme'
import { ToastProvider } from '../toast'

/**
 * 带上全部必需 Provider 的 render。
 * 未来若 App 再引入新 Provider，只需在此处补一次，所有测试自动受益。
 */
export function renderWithProviders(ui: ReactElement): RenderResult {
  return render(
    <ThemeProvider>
      <ToastProvider>{ui}</ToastProvider>
    </ThemeProvider>,
  )
}

/** 转义正则元字符，让调用方可以传含 `·` `（` 等标点的原文。 */
function escapeRe(s: string): string {
  return s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
}

/**
 * 取出当前所有 toast 的文案。
 *
 * 为什么要按 `role="status"` 定位而不是全屏 `queryByText`：
 * 页面上还有大量**静态说明文字**（如"缺列的文件会被判为「校验未通过」"），
 * 用全屏匹配会把这些常驻文案误当成 toast —— 曾导致一条"通过时不该出现未通过"
 * 的断言假红。toast 区域有 `role="status"`（见 toast.tsx，同时补上了
 * WCAG 4.1.3），按语义定位既准确，也不受样式改动影响。
 */
export function toastTexts(): string[] {
  // 2026-12-07：toast 拆成两个容器 —— 普通回执 role=status（polite）、
  // 错误回执 role=alert（assertive）。两个都要读，否则「报错要如实说出来」这一族
  // 用例会因为找不到容器而假红。
  return screen
    .queryAllByRole('status')
    .concat(screen.queryAllByRole('alert'))
    .flatMap((region) => region.textContent ? [region.textContent] : [])
}

/** 断言「某段 toast 文案出现过」。 */
export function expectToast(text: string): void {
  const re = new RegExp(escapeRe(text))
  if (!toastTexts().some((t) => re.test(t))) {
    throw new Error(
      `期望出现 toast「${text}」，实际 toast：\n${toastTexts().join(' | ') || '(无)'}`,
    )
  }
}

/**
 * 断言「某段 toast 文案**没有**出现」。
 *
 * 与 expectToast 配对使用：正例断言"说了什么"，反例断言"没说什么" ——
 * 两者同时在，才不会出现"错误分支也吐了同一句话所以测试照样绿"。
 */
export function expectNoToast(text: string): void {
  const re = new RegExp(escapeRe(text))
  const hit = toastTexts().filter((t) => re.test(t))
  if (hit.length > 0) {
    throw new Error(`不应出现 toast「${text}」，但出现了：${hit.join(' | ')}`)
  }
}

/**
 * 断言「某段文案出现」，并可同时断言「对立文案不出现」。
 *
 * 为什么建议把反例一起钉在同一条用例里：只断言"该出现的出现了"的测试，
 * 在改坏时常常还是绿的 —— 文案可能恰好同时出现在别处，或错误分支也走到了这里。
 * 把相反命题绑在一起，这条用例才对缺陷真正敏感。
 *
 * 失败时把当前可见文本一并打出来，省掉"再加个 screen.debug()"的一轮往返。
 */
export function expectText(text: string, absent?: string): void {
  const hits = screen.queryAllByText(new RegExp(escapeRe(text)))
  if (hits.length === 0) {
    throw new Error(
      `期望看到文案「${text}」，但界面上没有。\n当前可见文本：\n${dumpVisibleText()}`,
    )
  }
  if (absent) {
    const bad = screen.queryAllByText(new RegExp(escapeRe(absent)))
    if (bad.length > 0) {
      throw new Error(
        `不应出现文案「${absent}」，但界面上出现了 —— 说明该用例对它要守的缺陷不敏感`,
      )
    }
  }
}

/** 断言「某段文案不出现」，失败时打出可见文本便于定位。 */
export function expectNoText(text: string): void {
  const bad = screen.queryAllByText(new RegExp(escapeRe(text)))
  if (bad.length > 0) {
    throw new Error(
      `不应出现文案「${text}」，但界面上出现了。\n当前可见文本：\n${dumpVisibleText()}`,
    )
  }
}

function dumpVisibleText(): string {
  return screen
    .getAllByText(/.*/)
    .map((n) => n.textContent)
    .join(' | ')
    .slice(0, 800)
}

/**
 * 带 Provider 的 rerender。
 *
 * RTL 的 `rerender` 只替换你传给它的整棵树 —— 若第一次渲染时把 Provider
 * 写在被测组件外层，rerender 时必须**连 Provider 一起重传**，否则上下文丢失，
 * 报 "useToast 必须在 ToastProvider 内使用"。这个坑很容易被误读成组件缺陷，
 * 故在此封装：调用方只传新的被测元素。
 */
export function rerenderWithProviders(
  rerender: (ui: ReactElement) => void,
  ui: ReactElement,
): void {
  rerender(
    <ThemeProvider>
      <ToastProvider>{ui}</ToastProvider>
    </ThemeProvider>,
  )
}
