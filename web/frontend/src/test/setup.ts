// vitest 全局 setup（2026-10-06 前端测试基建 · 评审 P2-I 项）
//
// 为什么需要这个文件：
//   jsdom 不实现 jsdom 之外的浏览器 API，而本项目组件在渲染时会碰到下面几类。
//   缺了它们，轻则报 "X is not a function"，重则**整页白屏**——
//   后者在测试里表现为"组件根本没挂载"，很容易被误判成组件的 bug。

import { configure } from '@testing-library/react'

/**
 * 异步等待的默认超时是 **1000ms** —— 在**机器有负载**时会偶发超时，
 * 于是用例变成"看运气"的 flaky。
 *
 * 实测形态（2026-10-19 接手方撞到）：`src/pages/Settings.test.tsx` 的
 * 「打开目录」四条参数化用例，在**另有一个 pytest 套件占满 CPU** 时
 * 连续失败（`expected "spy" to be called with ['templateDir']`，实得 `['data']`，
 * 每条耗时 ~1080ms —— 正好卡在 1s 默认超时上）；**机器空闲时 3/3 全绿**。
 * ⇒ 失败与**被测代码**无关，是**等待窗口**太短。
 *
 * 为什么抬到 5000ms 而不是"把用例改快"：
 *   · 这些等待等的是**被 mock 掉的 API** —— 正常情况下微秒级返回，
 *     之所以慢是**事件循环被 CPU 抢占**（CI 上 pytest 与 vitest 并行、
 *     开发机同时跑别的东西都会这样）；
 *   · 改用例去迁就"机器忙"是把**环境问题写进测试**；
 *   · 抬等待窗口 = 让"慢"只影响**耗时**，不影响**结论** ——
 *     真失败时仍然红，且报的是**真正的断言**而不是超时。
 *
 * ⚠ 与 vitest 的 `testTimeout` 的关系：等待不该比用例本身更早放弃
 *   （`testTimeout: 20000` 见 vite.config.ts）—— 否则先超时的是用例，
 *   报出来的是"用例超时"而不是"这条断言不成立"，把问题指错方向。
 */
configure({ asyncUtilTimeout: 5000 })

/**
 * matchMedia —— Tailwind 暗色变体与 theme.tsx 都读它决定配色。
 * jsdom 默认不实现，组件里 `window.matchMedia(...)` 会直接抛 TypeError。
 * 统一返回 matches: false（亮色），测试因此有确定的初始配色。
 */
if (!window.matchMedia) {
  Object.defineProperty(window, 'matchMedia', {
    writable: true,
    value: (query: string) => ({
      matches: false,
      media: query,
      onchange: null,
      addEventListener: () => {},
      removeEventListener: () => {},
      addListener: () => {},
      removeListener: () => {},
      dispatchEvent: () => false,
    }),
  })
}

/**
 * ResizeObserver —— LineChart 与 blocks 里的自适应布局用它观察容器尺寸。
 * jsdom 无此 API，且**没有布局引擎**，所以回调永远不触发是正确行为：
 * 我们只需要"调用它不抛异常"，不需要真的量出宽高。
 */
if (!('ResizeObserver' in globalThis)) {
  class ResizeObserverStub {
    observe() {}
    unobserve() {}
    disconnect() {}
  }
  ;(globalThis as unknown as { ResizeObserver: unknown }).ResizeObserver = ResizeObserverStub
}

/** IntersectionObserver —— 同上：存在即可，不触发回调。 */
if (!('IntersectionObserver' in globalThis)) {
  class IntersectionObserverStub {
    readonly root = null
    readonly rootMargin = ''
    readonly thresholds: readonly number[] = []
    observe() {}
    unobserve() {}
    disconnect() {}
    takeRecords(): IntersectionObserverEntry[] {
      return []
    }
  }
  ;(globalThis as unknown as { IntersectionObserver: unknown }).IntersectionObserver =
    IntersectionObserverStub
}

/**
 * scrollIntoView —— TaskDetail 切阶段时会滚到对应位置，jsdom 未实现。
 * 注：只补"不抛异常"，**不模拟滚动**。断言滚动行为属于测实现细节，
 * 本项目测试一律断言 DOM 状态与调用结果，不断言浏览器 API 的副作用。
 */
if (!Element.prototype.scrollIntoView) {
  Element.prototype.scrollIntoView = function scrollIntoView() {}
}

/**
 * AbortController —— jsdom 已有，但 requests/AbortSignal 的类型在
 * TS DOM lib 与 vitest 的 node 类型间会打架。显式声明让 tsc 有据可依。
 */
if (!('AbortController' in globalThis)) {
  ;(globalThis as unknown as { AbortController: unknown }).AbortController = class {
    signal: AbortSignal = { aborted: false } as AbortSignal
    abort() { this.signal = { aborted: true } as AbortSignal }
  }
}

/**
 * React `act(...)` 警告降噪 —— **只对已登记来源生效，且折叠条数可见**（2026-10-17 L2）。
 *
 * 现状：`Shell.test.tsx` 单文件就刷 174 条
 * `An update to SideExtras inside a test was not wrapped in act(...)`。
 * 根因是**必要行为**而非缺陷：`SideExtras` 用两个 `useAsync` 拉最近任务/常用模板，
 * `ThemeProvider` 挂载后拉一次 `/api/settings` —— promise 落地必然发生在同步测试体
 * 之外，与断言无关。这不是"测试写错了"，也不该为它给每条用例加一轮 await。
 *
 * 但它有真实代价：海量噪音会把**新引入**的 act 问题淹没（本项目最忌的"静默"的反面）。
 * 故按**来源**降噪，而不是全局静音：
 *   · 白名单内 → 折叠计数（运行结束打印一行汇总，不是丢掉）
 *   · 白名单外 → 原样打印，任何其它组件引入的 act 问题照旧可见
 *
 * 扩白名单前必须先确认该来源确实是「挂载期异步数据落地」；别为了画面安静而加名字。
 */
const ACT_QUIET_SOURCES = ['SideExtras', 'ThemeProvider'] as const
const _origConsoleError = console.error.bind(console)
let _actQuieted = 0

console.error = (...args: unknown[]) => {
  // ⚠ 必须把**全部参数**拼起来再判：React 的警告形如
  //   console.error("Warning: An update to %s inside a test was not wrapped in act(...)", "SideExtras")
  // —— 组件名在**第二个参数**里，只匹配 args[0] 永远命不中（本机制首版就是这么失效的）。
  const joined = args.map((a) => (typeof a === 'string' ? a : '')).join(' ')
  if (joined.includes('not wrapped in act')
      && ACT_QUIET_SOURCES.some((s) => joined.includes(s))) {
    _actQuieted += 1
    return
  }
  _origConsoleError(...args)
}

afterAll(() => {
  if (_actQuieted) {
    _origConsoleError(
      `[act 降噪] 折叠 ${_actQuieted} 条挂载期异步落地警告（登记来源：` +
      `${ACT_QUIET_SOURCES.join(' / ')}；白名单外来源仍会原样打印）`,
    )
  }
})

