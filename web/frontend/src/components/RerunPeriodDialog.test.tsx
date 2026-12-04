/**
 * 「重跑某一期」对话框的行为守卫（2026-10-24 · §96）。
 *
 * 钉住三条**用户可见**的不变量：
 *  R1 没有可重跑的期次 ⇒ 显示**原因**（不是空列表、不是"没这个功能"）；
 *  R2 快照已被清理的期次**仍要列出**但**不可选**（禁用态）；
 *  R3 确认键在**未选中**任何期次时**不可用**；选中后回传**正确的期次号**。
 *
 * 判别力（实测打坏必红）：
 *  · 去掉「未选中 ⇒ 确认键禁用」⇒ R3 红（用户能点出一个空操作）；
 *  · 把 `snapshotExists=false` 的项也放进可选集合 ⇒ R2 红；
 *  · 把 available=false 的分支改成空列表 ⇒ R1 红。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import { RerunPeriodDialog } from './RerunPeriodDialog'
import { renderWithProviders } from '../test/helpers'

/** 记录被调用过的 fetch（api.ts 统一走 fetch）。 */
let calls: Array<{ url: string; method: string }> = []

function stubFetch(payload: unknown, ok = true) {
  calls = []
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = typeof input === 'string' ? input : String(input)
    calls.push({ url, method: init?.method ?? 'GET' })
    // ⚠ api.ts 的 unwrap 走的是 `res.text()`（不是 json()）⇒ 替身必须提供 text()。
    return new Response(
      JSON.stringify(ok ? { ok: true, data: payload } : { ok: false, error: { message: '炸了' } }),
      { status: ok ? 200 : 500, headers: { 'Content-Type': 'application/json' } },
    )
  }))
}

const OPTIONS = {
  available: true,
  reason: null,
  items: [
    { round: 1, date: '2026-01-01', snapshotExists: true, snapshotName: 'a.xlsm' },
    { round: 2, date: '2026-01-02', snapshotExists: true, snapshotName: 'b.xlsm' },
    { round: 3, date: '2026-01-03', snapshotExists: false, snapshotName: 'c.xlsm' },
  ],
  sourceName: '运行记录_20260101_000000.json',
}

describe('RerunPeriodDialog · 重跑某一期', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
  })
  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('R1：没有可重跑的期次 ⇒ 显示原因（不是空列表）', async () => {
    stubFetch({ available: false, reason: '没有找到带每轮快照的运行记录', items: [], sourceName: '' })
    renderWithProviders(
      <RerunPeriodDialog templateId="t1" open onClose={() => {}} onConfirm={() => {}} />,
    )
    await waitFor(() => {
      expect(screen.getByText(/没有找到带每轮快照的运行记录/)).toBeTruthy()
    })
    expect(calls[0]?.url).toContain('/api/templates/t1/rerun-options')
  })

  it('R2：快照被清理的期次仍列出但不可选', async () => {
    stubFetch(OPTIONS)
    renderWithProviders(
      <RerunPeriodDialog templateId="t1" open onClose={() => {}} onConfirm={() => {}} />,
    )
    await waitFor(() => {
      expect(screen.getByText(/第 1 期（2026-01-01）/)).toBeTruthy()
    })
    const gone = screen.getByLabelText('第 3 期（2026-01-03）') as HTMLInputElement
    expect(gone.disabled).toBe(true)
    expect(screen.getByText(/快照已被清理，不能重跑/)).toBeTruthy()
  })

  it('R3：未选中时确认键禁用；选中后回传正确的期次号', async () => {
    stubFetch(OPTIONS)
    const onConfirm = vi.fn()
    const user = userEvent.setup()
    renderWithProviders(
      <RerunPeriodDialog templateId="t1" open onClose={() => {}} onConfirm={onConfirm} />,
    )
    await waitFor(() => {
      expect(screen.getByText(/第 1 期（2026-01-01）/)).toBeTruthy()
    })
    const confirmBtn = screen.getByRole('button', { name: /重跑/ }) as HTMLButtonElement
    expect(confirmBtn.disabled).toBe(true)

    await user.click(screen.getByLabelText('第 2 期（2026-01-02）'))
    expect((screen.getByRole('button', { name: /重跑第 2 期/ }) as HTMLButtonElement).disabled).toBe(false)
    await user.click(screen.getByRole('button', { name: /重跑第 2 期/ }))
    expect(onConfirm).toHaveBeenCalledWith(2)
  })
})
