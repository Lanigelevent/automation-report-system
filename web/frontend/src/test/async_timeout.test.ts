// 测试基建自身的守卫：**异步等待窗口不许被调回 1s**。
//
// 背景（2026-10-19 接手方实测）：testing-library 的 `asyncUtilTimeout` 默认
// **1000ms**。在**机器有负载**时（CI 上 pytest 与 vitest 并行、开发机同时跑
// 别的任务），`src/pages/Settings.test.tsx` 的「打开目录」四条参数化用例
// **连续失败**（每条耗时 ~1080ms —— 正好卡在 1s 上），而**机器空闲时 3/3 全绿**。
// ⇒ 失败与被测代码无关，是**等待窗口**太短 ⇒ 用例变成"看运气"的 flaky。
//
// 为什么要给它写一条用例：setup.ts 里那句 `configure({ asyncUtilTimeout })`
// 是一行**很容易被"清理"掉**的代码 —— 有人嫌"等待 5s 太慢"就把它删了/改回
// 1s，**不会有任何测试变红**，flaky 只会悄悄回来（而 flaky 比红更糟：它会让
// 门禁的结论不可信）。
//
// 本用例把"等待窗口 ≥ 5s"变成**可执行判据**：谁改回去谁红。
import { describe, it, expect } from 'vitest'
import { getConfig } from '@testing-library/dom'

describe('测试基建 · 异步等待窗口', () => {
  it('asyncUtilTimeout 必须 ≥ 5s（1s 会在机器有负载时偶发超时 ⇒ flaky）', () => {
    const t = getConfig().asyncUtilTimeout
    expect(t).toBeGreaterThanOrEqual(5000)
  })
})
