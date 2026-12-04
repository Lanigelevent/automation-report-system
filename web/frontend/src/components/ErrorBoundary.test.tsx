// ErrorBoundary 行为测试（2026-10-16 补零覆盖 · 58 行语句 0%）
//
// 为什么先补这个文件：ErrorBoundary 是**整页白屏的最后一道闸**。渲染期一旦抛错
// （条件 Hook、读 undefined 的字段…），没有它用户就只看到一片白，界面连"出事了"
// 都不会说；而它此前 0% 覆盖 —— 兜底文案少一句、按钮点不动，都不会自己浮出来。
//
// 断言策略（同 Settings / ImportData）：
//   · 只断言**用户可见后果**：兜底标题/指引原文、错误原文是否被摊出来、
//     两个恢复入口点击后的界面结果；不断言组件内部 state、不做 DOM 快照。
//   · 正反成对：没抛错时必须**完全透明**（连一句兜底文案都不许出现，也不打排障
//     日志）；抛错时必须把原文摊出来 + 留日志。
//   · 「重试渲染」在"病因已除"与"病因仍在"两种情形下结果必须不同 —— 只测其中
//     一种的话，改坏另一种时测试照样是绿的。
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import type { ReactElement } from 'react'
import { cleanup, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import { ErrorBoundary } from './ErrorBoundary'
import { renderWithProviders } from '../test/helpers'

// --------------------------------------------------------------------------- //
// api mock
//
// ErrorBoundary 自身**零** api 调用；这里 mock 的是 renderWithProviders 里
// ThemeProvider 挂载那一刻调的 api.settings()。不 mock 就会在测试里真发 fetch，
// 让"组件行为"和"网络噪声"混在一起 —— 那正是本项目吃过假红的来源。
// --------------------------------------------------------------------------- //
vi.mock('../lib/api', () => ({
  api: {
    settings: vi.fn(),
    patchSettings: vi.fn(),
  },
}))

import { api } from '../lib/api'
const mockedApi = vi.mocked(api)

/**
 * 子组件是否抛错由用例控制。
 *
 * 为什么需要这个开关：「重试渲染」只把 boundary 的 error 清空，改不了子组件会不会
 * 再炸。开关交给用例，"病因还在不在"就成了可编排的前提，于是重试之后的界面结果
 * 才是真正的观察对象（而不是又炸一次、无从判断是好了还是没好的假绿）。
 */
let armed = true

function Boom(): ReactElement {
  if (armed) throw new Error('渲染期炸了：条件 Hook 顺序变了')
  return <p>子页面正常内容</p>
}

/** 抛错时 React 必打 console.error（组件自己的排障日志 + React 的组件栈）。
 *  断言行为、静音噪声；还原交给 afterEach 的 restoreAllMocks。 */
function silence() {
  return vi.spyOn(console, 'error').mockImplementation(() => {})
}

beforeEach(() => {
  armed = true
  // 上一条用例可能把 hash 拨到 '#/'（回首页），归零避免跨用例串味
  window.location.hash = ''
  // restoreAllMocks 会把 mock 的实现一并还原掉，故每条用例重新装填（Settings 同款）
  mockedApi.settings.mockResolvedValue({ theme: 'light', lowMotion: false })
  mockedApi.patchSettings.mockResolvedValue({ theme: 'light', lowMotion: false })
})

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

// --------------------------------------------------------------------------- //
// 1. 透明性：没事发生时它必须不存在
// --------------------------------------------------------------------------- //
describe('ErrorBoundary · 无异常时', () => {
  it('子内容原样渲染，连一句兜底文案与恢复入口都不出现', () => {
    const logs = silence()
    armed = false
    renderWithProviders(
      <ErrorBoundary><Boom /></ErrorBoundary>,
    )

    expect(screen.getByText('子页面正常内容')).toBeTruthy()
    expect(screen.queryByText('界面出了点问题')).toBeNull()
    expect(screen.queryByRole('button', { name: '重试渲染' })).toBeNull()
    expect(screen.queryByRole('button', { name: '回首页' })).toBeNull()
    // 透明的另一面：没出事就不该刷排障日志（否则日志会被无声污染）
    expect(logs).not.toHaveBeenCalled()
  })
})

// --------------------------------------------------------------------------- //
// 2. 兜底 UI：用户看到的到底是哪几句话
// --------------------------------------------------------------------------- //
describe('ErrorBoundary · 抛错时', () => {
  it('给出可照做的兜底 UI，并把错误原文摊给用户', () => {
    silence()
    renderWithProviders(
      <ErrorBoundary><Boom /></ErrorBoundary>,
    )

    expect(screen.getByRole('heading', { name: '界面出了点问题' })).toBeTruthy()
    expect(screen.getByText(/页面渲染时发生错误，下面的操作通常可以恢复/)).toBeTruthy()
    // 原文必须摊出来：指引文案让用户"把右侧信息反馈给维护者"，
    // 而"右侧信息"就是这一段 —— 少了它，用户无据可报。
    expect(screen.getByText('渲染期炸了：条件 Hook 顺序变了')).toBeTruthy()
    // 反例的另一半：出事之后原内容**不该**还在（否则等于骗用户"页面是好的"）
    expect(screen.queryByText('子页面正常内容')).toBeNull()
  })

  it('两个恢复入口都在（重试渲染 / 回首页）', () => {
    silence()
    renderWithProviders(
      <ErrorBoundary><Boom /></ErrorBoundary>,
    )

    expect(screen.getByRole('button', { name: '重试渲染' })).toBeTruthy()
    expect(screen.getByRole('button', { name: '回首页' })).toBeTruthy()
  })

  it('控制台留下带标记的排障日志，组件栈与异常原文都在里面', () => {
    const logs = silence()
    renderWithProviders(
      <ErrorBoundary><Boom /></ErrorBoundary>,
    )

    const printed = logs.mock.calls.map((call) => call.map(String).join(' ')).join('\n')
    expect(printed).toContain('[ErrorBoundary] 渲染期异常：')
    expect(printed).toContain('渲染期炸了：条件 Hook 顺序变了')
  })

  it('一处抛错即兜住整棵子树：兄弟内容也一并消失，不是局部补丁', () => {
    silence()
    renderWithProviders(
      <ErrorBoundary>
        <p>侧边栏正常内容</p>
        <Boom />
      </ErrorBoundary>,
    )

    expect(screen.getByRole('heading', { name: '界面出了点问题' })).toBeTruthy()
    // React 的错误边界语义就是整棵子树替换；这里钉住它，免得有人改成"只遮一块"
    // 却让用户以为遮住的那块之外都是好的。
    expect(screen.queryByText('侧边栏正常内容')).toBeNull()
  })
})

// --------------------------------------------------------------------------- //
// 3. 恢复入口：点了到底发生什么
// --------------------------------------------------------------------------- //
describe('ErrorBoundary · 恢复', () => {
  it('病因已除时点「重试渲染」恢复渲染，兜底 UI 随之消失', async () => {
    silence()
    const user = userEvent.setup()
    renderWithProviders(
      <ErrorBoundary><Boom /></ErrorBoundary>,
    )

    // 病因已除（数据就绪 / 那个条件 Hook 已被修掉）
    armed = false
    await user.click(screen.getByRole('button', { name: '重试渲染' }))

    expect(screen.getByText('子页面正常内容')).toBeTruthy()
    expect(screen.queryByText('界面出了点问题')).toBeNull()
  })

  it('病因仍在时点「重试渲染」不谎报恢复：兜底 UI 原样还在', async () => {
    silence()
    const user = userEvent.setup()
    renderWithProviders(
      <ErrorBoundary><Boom /></ErrorBoundary>,
    )

    // armed 保持 true —— 病因没除，重试应当重新撞上同一个异常
    await user.click(screen.getByRole('button', { name: '重试渲染' }))

    expect(screen.queryByText('子页面正常内容')).toBeNull()
    expect(screen.getByRole('heading', { name: '界面出了点问题' })).toBeTruthy()
    // 兜底按钮仍可继续点（没被这次重试弄成死按钮）
    expect(screen.getByRole('button', { name: '重试渲染' })).toBeTruthy()
  })

  it('点「回首页」既把路由拨回首页，又恢复渲染', async () => {
    silence()
    const user = userEvent.setup()
    renderWithProviders(
      <ErrorBoundary><Boom /></ErrorBoundary>,
    )

    armed = false
    await user.click(screen.getByRole('button', { name: '回首页' }))

    // 用户可见的后果：地址回到应用首页路由
    expect(window.location.hash).toBe('#/')
    expect(screen.getByText('子页面正常内容')).toBeTruthy()
    expect(screen.queryByText('界面出了点问题')).toBeNull()
  })
})