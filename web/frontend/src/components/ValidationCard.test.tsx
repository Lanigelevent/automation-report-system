// ValidationCard · 「数据校验」子卡（阈值 / 测点台账 / P1-7 演练模式 / R4-4 允许的目录）。
//
// 这一组用例是 **W3-1 的前端跨页 E2E 抓出来的真缺陷**留下的疤：`tools/_fe_flow_e2e.py`
// 用真实浏览器在设置页点「演练模式」，PATCH 成功、toast 也说「已开启」，但**开关弹回未开启**
// —— 本卡片所有显示值都来自 props `settings`，而 `api.patchSettings` 只改服务端，保存后没人
// 请求重拉。后端已经改好、界面却坚持说没改（用户症状：开关点了没反应，于是反复点，每点一次
// 都在把同一个值再写一遍）。阈值 / 台账 / 允许的目录三处是同一形状：保存后 `dirty=false`
// ⇒ `useEffect` 拿**旧 props** 回填 ⇒ 输入框跳回旧值。
//
// 所以这里钉的不是"点下去发了请求"（那一半本来就绿），而是：
//   ① 四处保存成功后都必须请求**定向重拉** `onChanged(['settings'])`；
//   ② 合演：父层把服务端新值传下来时，开关要停在用户放的位置（漏掉 ① 就红在这格 ——
//      只断言"发没发 PATCH"的组件测试抓不到这个症状）；
//   ③ 保存失败**不得**请求重拉（不拿失败去刷新，也不静默）；
//   ④ 非法阈值（0 / NaN）入口即拦，不发 PATCH。
import { useState } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, waitFor } from '@testing-library/react'

import { ValidationCard } from './ValidationCard'
import { renderWithProviders, toastTexts } from '../test/helpers'
import type { Settings } from '../types'

vi.mock('../lib/api', () => ({
  api: {
    patchSettings: vi.fn(),
    // renderWithProviders 里套了 ThemeProvider，它在挂载时会 `api.settings()` 同步主题
    // —— 不 stub 这一条，整棵树在渲染阶段就抛错（第一版就是这么 6 格全红）。
    settings: vi.fn(),
  },
}))

import { api } from '../lib/api'

const mocked = vi.mocked(api)

/** 服务端的既有配置：阈值 30mm ‖ 台账两条 ‖ 演练模式关 ‖ 允许的目录空。 */
const OLD = {
  theme: 'light',
  lowMotion: false,
  validationRules: { thresholdMm: 30 },
  pointLedger: ['ZD-001', 'ZD-002'],
  preferSimulation: false,
  pathRoots: [],
  schedule: { enabled: false, time: '08:00', task: {} },
} as unknown as Settings

/** PATCH 之后服务端的样子（四格各改一处，便于分辨是哪一处保存触发的重拉）。 */
const NEXT = {
  ...OLD,
  validationRules: { thresholdMm: 45 },
  pointLedger: ['ZD-001', 'ZD-002', 'ZD-003'],
  preferSimulation: true,
  pathRoots: ['D:/交付'],
} as unknown as Settings

const simToggle = () => document.querySelector('input#prefersim') as HTMLInputElement
const thresholdBox = () => document.querySelector('input#threshold') as HTMLInputElement
const ledgerArea = () => document.querySelector('textarea[aria-label^="测点台账"]') as HTMLTextAreaElement
const rootsArea = () => document.querySelector('textarea[aria-label^="允许的目录"]') as HTMLTextAreaElement

/** 按可见文案取按钮（本仓按钮没有 data-testid，文案即契约；找不到就把现有按钮全列出来）。 */
function button(name: string): HTMLElement {
  const hit = Array.from(document.querySelectorAll('button')).find((b) => b.textContent?.includes(name))
  if (!hit) {
    throw new Error(`找不到按钮「${name}」；现有：${
      Array.from(document.querySelectorAll('button')).map((b) => b.textContent).join(' | ')}`)
  }
  return hit
}

beforeEach(() => {
  cleanup()
  mocked.patchSettings.mockReset()
  mocked.patchSettings.mockResolvedValue(NEXT)
  mocked.settings.mockReset()
  mocked.settings.mockResolvedValue(OLD)
})

describe('演练模式开关（W3-1 E2E 抓到的那一格）', () => {
  it('点开关 ⇒ PATCH 成功后请求定向重拉 settings', async () => {
    const onChanged = vi.fn()
    renderWithProviders(<ValidationCard settings={OLD} onChanged={onChanged} />)
    expect(simToggle().checked).toBe(false)

    fireEvent.click(simToggle())
    await waitFor(() => expect(mocked.patchSettings).toHaveBeenCalledWith({ preferSimulation: true }))
    await waitFor(() => expect(onChanged).toHaveBeenCalledWith(['settings']))
    expect(toastTexts().join(' ')).toContain('已开启演练模式')
  })

  it('合演：父层按请求把服务端新值传下来后，开关停在"开"（漏掉重拉就红在这格）', async () => {
    // 复刻 App 的真实通道：卡片请求 onChanged(['settings']) ⇒ 父层把服务端读回的 settings 传下来。
    function Harness() {
      const [s, setS] = useState(OLD)
      return (
        <ValidationCard
          settings={s}
          onChanged={(scope) => {
            if (scope?.includes('settings')) setS(NEXT)
          }}
        />
      )
    }
    renderWithProviders(<Harness />)
    expect(simToggle().checked).toBe(false)

    fireEvent.click(simToggle())
    await waitFor(() => expect(simToggle().checked).toBe(true))
  })

  it('PATCH 失败 ⇒ 不请求重拉，且把失败说出来（不静默）', async () => {
    mocked.patchSettings.mockRejectedValueOnce(new Error('boom'))
    const onChanged = vi.fn()
    renderWithProviders(<ValidationCard settings={OLD} onChanged={onChanged} />)

    fireEvent.click(simToggle())
    await waitFor(() => expect(toastTexts().join(' ')).toContain('保存失败'))
    expect(onChanged).not.toHaveBeenCalled()
    expect(simToggle().checked).toBe(false)   // 没落库就别装作落上了
  })
})

describe('阈值 / 台账 / 允许的目录（同一形状的另外三处）', () => {
  it('非法阈值入口即拦；合法值保存后请求重拉', async () => {
    const onChanged = vi.fn()
    renderWithProviders(<ValidationCard settings={OLD} onChanged={onChanged} />)

    fireEvent.change(thresholdBox(), { target: { value: '0' } })
    fireEvent.click(button('保存阈值'))
    expect(mocked.patchSettings).not.toHaveBeenCalled()
    expect(toastTexts().join(' ')).toContain('阈值必须为正数')
    expect(onChanged).not.toHaveBeenCalled()

    fireEvent.change(thresholdBox(), { target: { value: '45' } })
    fireEvent.click(button('保存阈值'))
    await waitFor(() => expect(mocked.patchSettings)
      .toHaveBeenCalledWith({ validationRules: { thresholdMm: 45 } }))
    await waitFor(() => expect(onChanged).toHaveBeenCalledWith(['settings']))
  })

  it('保存台账后请求重拉（旧缺陷：文本框被旧 props 回填）', async () => {
    const onChanged = vi.fn()
    renderWithProviders(<ValidationCard settings={OLD} onChanged={onChanged} />)

    fireEvent.change(ledgerArea(), { target: { value: 'ZD-001\nZD-002\nZD-003' } })
    fireEvent.click(button('保存台账'))
    await waitFor(() => expect(mocked.patchSettings)
      .toHaveBeenCalledWith({ pointLedger: ['ZD-001', 'ZD-002', 'ZD-003'] }))
    await waitFor(() => expect(onChanged).toHaveBeenCalledWith(['settings']))
  })

  it('保存允许的目录后请求重拉', async () => {
    const onChanged = vi.fn()
    renderWithProviders(<ValidationCard settings={OLD} onChanged={onChanged} />)

    fireEvent.change(rootsArea(), { target: { value: 'D:/交付' } })
    fireEvent.click(button('保存允许的目录'))
    await waitFor(() => expect(mocked.patchSettings).toHaveBeenCalledWith({ pathRoots: ['D:/交付'] }))
    await waitFor(() => expect(onChanged).toHaveBeenCalledWith(['settings']))
  })
})
