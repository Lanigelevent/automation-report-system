// ThemeProvider 的后端写回行为（§313 续）。
//
// 旧实现每次 setPref / setLowMotion 都直接发一个 PATCH ⇒ 快速连点发出 N 个
// 并发请求，服务端按到达顺序应用 ⇒ 最终落库的可能是**旧值**，而界面已经显示
// 末次选择（静默不一致）。这里用 deferred 把「在途窗口」显式撑开，判据落在
// 用户可见后果 + 真实请求序列，而不是源码文本。
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, cleanup, fireEvent, screen } from '@testing-library/react'

import { renderWithProviders } from './test/helpers'
import { useTheme } from './theme'
import { api } from './lib/api'
import type { Settings } from './types'

vi.mock('./lib/api', () => ({
  api: {
    // ThemeProvider 挂载即读一次偏好；其余调用面与本套件无关。
    settings: vi.fn(),
    patchSettings: vi.fn(),
  },
}))

const mocked = vi.mocked(api)

/** 探针：把 useTheme 的动作与当前偏好摊成可点按钮 / 可读文本。 */
function PrefProbe() {
  const { pref, setPref, lowMotion, setLowMotion } = useTheme()
  return (
    <div>
      <span data-testid="pref">{pref}</span>
      <span data-testid="motion">{String(lowMotion)}</span>
      <button onClick={() => setPref('system')}>跟随系统</button>
      <button onClick={() => setPref('light')}>亮色</button>
      <button onClick={() => setPref('dark')}>暗色</button>
      <button onClick={() => setLowMotion(true)}>减弱动效</button>
    </div>
  )
}

function deferred() {
  let resolve!: (v: Settings) => void
  let reject!: (e: Error) => void
  const promise = new Promise<Settings>((res, rej) => { resolve = res; reject = rej })
  return { promise, resolve, reject }
}

beforeEach(() => {
  vi.clearAllMocks()
  window.localStorage.clear()
  // 【F2-1′】恰用 **dark** 而不是 light：light 恰好等于系统默认解析结果，
  // 会让「后端值没生效」这一缺陷被替身掩盖（旧版 mock 就是 light）。
  mocked.settings.mockResolvedValue({ theme: 'dark', lowMotion: false } as Settings)
  mocked.patchSettings.mockResolvedValue({} as Settings)
})

afterEach(() => {
  cleanup()
  window.history.replaceState({}, '', '/')
  vi.restoreAllMocks()
})

describe('ThemeProvider · 后端主题回填（F2-1′）', () => {
  it('空 localStorage + 后端 dark ⇒ 应用后端主题并落本地存储', async () => {
    renderWithProviders(<PrefProbe />)
    await act(async () => { /* 放行 api.settings 的微任务 */ })

    expect(screen.getByTestId('pref').textContent).toBe('dark')
    expect(window.localStorage.getItem('monitor-theme')).toBe('dark')
    expect(document.documentElement.classList.contains('dark')).toBe(true)
  })

  it('localStorage 读取抛错（隐私模式）⇒ 后端主题仍生效且不回退报错', async () => {
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('storage disabled')
    })
    renderWithProviders(<PrefProbe />)
    await act(async () => { /* 放行 api.settings 的微任务 */ })

    expect(screen.getByTestId('pref').textContent).toBe('dark')
    expect(document.documentElement.classList.contains('dark')).toBe(true)
  })

  it('?theme=light 深链接优先于后端值', async () => {
    window.history.replaceState({}, '', '/?theme=light')
    renderWithProviders(<PrefProbe />)
    await act(async () => { /* 放行 api.settings 的微任务 */ })

    expect(screen.getByTestId('pref').textContent).toBe('light')
    expect(window.localStorage.getItem('monitor-theme')).toBe('light')
  })

  it('回填完成前用户已点击 ⇒ 后端值不得覆盖刚做的选择', async () => {
    const pending = deferred()
    mocked.settings.mockImplementationOnce(() => pending.promise)

    renderWithProviders(<PrefProbe />)
    fireEvent.click(screen.getByRole('button', { name: '亮色' }))
    await act(async () => { pending.resolve({ theme: 'dark', lowMotion: false } as Settings) })

    expect(screen.getByTestId('pref').textContent).toBe('light')
    expect(window.localStorage.getItem('monitor-theme')).toBe('light')
  })
})

describe('ThemeProvider · 偏好写回', () => {
  it('单次点击仍立即发一次（不引入去抖延迟 / 丢失窗口）', () => {
    renderWithProviders(<PrefProbe />)
    fireEvent.click(screen.getByRole('button', { name: '暗色' }))

    expect(mocked.patchSettings).toHaveBeenCalledTimes(1)
    expect(mocked.patchSettings).toHaveBeenCalledWith({ theme: 'dark' })
    expect(screen.getByTestId('pref').textContent).toBe('dark')
  })

  it('在途连点：只补发末值，UI 与后端最终值一致', async () => {
    const first = deferred()
    const second = deferred()
    mocked.patchSettings
      .mockImplementationOnce(() => first.promise)
      .mockImplementationOnce(() => second.promise)

    renderWithProviders(<PrefProbe />)
    fireEvent.click(screen.getByRole('button', { name: '跟随系统' }))
    fireEvent.click(screen.getByRole('button', { name: '亮色' }))
    fireEvent.click(screen.getByRole('button', { name: '暗色' }))

    // 在途期间只发第一次，其余合并为「待发的最新值」
    expect(mocked.patchSettings).toHaveBeenCalledTimes(1)
    expect(mocked.patchSettings).toHaveBeenLastCalledWith({ theme: 'system' })
    // 用户可见后果：本地立即是末次选择（防「为了少发请求而吞掉点击」）
    expect(screen.getByTestId('pref').textContent).toBe('dark')

    await act(async () => { first.resolve({} as Settings) })

    expect(mocked.patchSettings).toHaveBeenCalledTimes(2)
    expect(mocked.patchSettings).toHaveBeenLastCalledWith({ theme: 'dark' })
    expect(screen.getByTestId('pref').textContent).toBe('dark')
    // 收尾：放行补发，别把挂起的 promise 甩给下一个用例
    await act(async () => { second.resolve({} as Settings) })
  })

  it('主题与动效是两条独立队列：一个在途不挡另一个', () => {
    const pend = deferred()
    mocked.patchSettings.mockImplementationOnce(() => pend.promise)

    renderWithProviders(<PrefProbe />)
    fireEvent.click(screen.getByRole('button', { name: '暗色' }))
    fireEvent.click(screen.getByRole('button', { name: '减弱动效' }))

    expect(mocked.patchSettings).toHaveBeenCalledTimes(2)
    expect(mocked.patchSettings).toHaveBeenNthCalledWith(1, { theme: 'dark' })
    expect(mocked.patchSettings).toHaveBeenNthCalledWith(2, { lowMotion: true })
    expect(screen.getByTestId('motion').textContent).toBe('true')
  })

  it('首个请求失败也照样补发末值（错误不吞掉用户最后一次选择）', async () => {
    const first = deferred()
    const second = deferred()
    mocked.patchSettings
      .mockImplementationOnce(() => first.promise)
      .mockImplementationOnce(() => second.promise)

    renderWithProviders(<PrefProbe />)
    fireEvent.click(screen.getByRole('button', { name: '亮色' }))
    fireEvent.click(screen.getByRole('button', { name: '暗色' }))
    expect(mocked.patchSettings).toHaveBeenCalledTimes(1)

    await act(async () => { first.reject(new Error('后端 500')) })

    expect(mocked.patchSettings).toHaveBeenCalledTimes(2)
    expect(mocked.patchSettings).toHaveBeenLastCalledWith({ theme: 'dark' })
    expect(screen.getByTestId('pref').textContent).toBe('dark')
    await act(async () => { second.resolve({} as Settings) })
  })
})
