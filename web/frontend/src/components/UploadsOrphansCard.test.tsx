// UploadsOrphansCard · 无人引用的上传件（§152 · 台账 C-9 后半）。
//
// 这一卡最危险的失败形态是**假绿**：读不到却显示"没有孤儿"，用户以为磁盘是干净的。
// 故逐条钉：
//   ① 有孤儿时如实给数量 / 大小 / 文件名，并给清理入口；
//   ② 没有孤儿时给的是"扫过了，确实没有"，而不是空壳；
//   ③ ⚠ 读失败必须显式说"这次没读到"，**不得**复用②的文案；
//   ④ 在途件（刚上传、可能正在入库）单独说明，不计入可清理数量；
//   ⑤ 删除必须经过确认框；取消 ⇒ 一次都不调后端；
//   ⑥ 删不掉的（仍被占用）必须留在界面上并说下一步做什么，不得报"清理成功"。
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, screen, waitFor } from '@testing-library/react'

import { UploadsOrphansCard } from './UploadsOrphansCard'
import { renderWithProviders, toastTexts } from '../test/helpers'
import type { UploadOrphanCleanResult, UploadOrphansPayload } from '../types'

vi.mock('../lib/api', () => ({
  api: {
    uploadOrphans: vi.fn(),
    cleanUploadOrphans: vi.fn(),
    // ThemeProvider 挂载时会同步偏好（与本卡无关，但 mock 必须给全）
    settings: vi.fn(),
  },
}))

import { api } from '../lib/api'

const mocked = vi.mocked(api)

function payloadWith(over: Partial<UploadOrphansPayload> = {}): UploadOrphansPayload {
  return {
    count: 2,
    totalBytes: 3 * 1024 * 1024,
    files: [
      { name: '删过的批次A.xlsx', size: 1024 * 1024, mtime: 1_700_000_000 },
      { name: '删过的批次B.xlsx', size: 2 * 1024 * 1024, mtime: 1_700_000_100 },
    ],
    truncated: false,
    inFlight: 0,
    skipped: 0,
    scanned: 12,
    referencedCount: 9,
    graceSeconds: 600,
    ...over,
  }
}

function cleanWith(over: Partial<UploadOrphanCleanResult> = {}): UploadOrphanCleanResult {
  return { removed: 2, freedBytes: 3 * 1024 * 1024, failed: [], skipped: 0, wasCount: 2, ...over }
}

beforeEach(() => {
  vi.clearAllMocks()
  // ThemeProvider 挂载时会同步外观偏好 —— 不给它 resolved 值会让每条用例都崩在挂载上。
  mocked.settings.mockResolvedValue({ theme: 'light', lowMotion: false } as never)
  mocked.uploadOrphans.mockResolvedValue(payloadWith())
  mocked.cleanUploadOrphans.mockResolvedValue(cleanWith())
})

describe('UploadsOrphansCard', () => {
  it('① 有孤儿：数量 / 大小 / 文件名都摆出来，并给清理入口', async () => {
    renderWithProviders(<UploadsOrphansCard />)
    await waitFor(() => expect(screen.getByText(/2 个 · 约 3\.0 MB/)).toBeTruthy())
    expect(screen.getByText('删过的批次A.xlsx')).toBeTruthy()
    expect(screen.getByRole('button', { name: /清理这 2 个文件/ })).toBeTruthy()
  })

  it('② 没有孤儿：明说"扫过了，没有"（不是空壳、也不是没读到）', async () => {
    mocked.uploadOrphans.mockResolvedValue(payloadWith({ count: 0, totalBytes: 0, files: [] }))
    renderWithProviders(<UploadsOrphansCard />)
    await waitFor(() => expect(screen.getByText(/没有无人引用的上传件/)).toBeTruthy())
    expect(screen.queryByRole('button', { name: /清理这/ })).toBeNull()
  })

  it('⚠ ③ 读失败 ≠ 没有孤儿：必须显示失败原因，并说明"这不是没有孤儿"', async () => {
    mocked.uploadOrphans.mockRejectedValue(new Error('无法连接后端服务'))
    renderWithProviders(<UploadsOrphansCard />)
    await waitFor(() => expect(screen.getByText(/扫描失败/)).toBeTruthy())
    expect(screen.getByText(/这不是「没有孤儿」/)).toBeTruthy()
    expect(screen.queryByText(/没有无人引用的上传件/)).toBeNull()
    expect(screen.getByRole('button', { name: '重新扫描' })).toBeTruthy()
  })

  it('④ 在途件单列说明，且不进可清理数量', async () => {
    mocked.uploadOrphans.mockResolvedValue(payloadWith({ inFlight: 3 }))
    renderWithProviders(<UploadsOrphansCard />)
    await waitFor(() => expect(screen.getByText(/另有 3 个文件刚上传不久/)).toBeTruthy())
    expect(screen.getByText(/不会/)).toBeTruthy()
    expect(screen.getByText(/2 个 · 约 3\.0 MB/)).toBeTruthy()   // 仍是 count=2，不是 5
  })

  it('④b 全空但有在途件：仍要说清"有 N 个在处理"，不能只显示"没有"', async () => {
    mocked.uploadOrphans.mockResolvedValue(payloadWith({ count: 0, totalBytes: 0, files: [], inFlight: 2 }))
    renderWithProviders(<UploadsOrphansCard />)
    await waitFor(() => expect(screen.getByText(/2 个正在处理的文件不计入/)).toBeTruthy())
  })

  it('⑤ 列表被截断时如实说"另有 N 个未列出（清理会一并处理）"', async () => {
    const many = Array.from({ length: 5 }, (_, i) => ({
      name: `f${i}.xlsx`, size: 10, mtime: 1_700_000_000 + i,
    }))
    mocked.uploadOrphans.mockResolvedValue(payloadWith({ count: 8, files: many, truncated: true }))
    renderWithProviders(<UploadsOrphansCard />)
    await waitFor(() => expect(screen.getByText(/另有 3 个未列出/)).toBeTruthy())
  })

  it('⚠ ⑥ 删除必须经确认框；**取消**就一次都不调后端', async () => {
    renderWithProviders(<UploadsOrphansCard />)
    await waitFor(() => expect(screen.getByRole('button', { name: /清理这 2 个文件/ })).toBeTruthy())
    fireEvent.click(screen.getByRole('button', { name: /清理这 2 个文件/ }))
    await waitFor(() => expect(screen.getByText(/将删除/)).toBeTruthy())
    fireEvent.click(screen.getByRole('button', { name: '取消' }))
    await waitFor(() => expect(mocked.cleanUploadOrphans).not.toHaveBeenCalled())
  })

  it('⑦ 确认后才清理：调后端 + 重新扫描 + 报告释放空间', async () => {
    renderWithProviders(<UploadsOrphansCard />)
    await waitFor(() => expect(screen.getByRole('button', { name: /清理这 2 个文件/ })).toBeTruthy())
    fireEvent.click(screen.getByRole('button', { name: /清理这 2 个文件/ }))
    await waitFor(() => expect(screen.getByRole('button', { name: '确认清理' })).toBeTruthy())
    fireEvent.click(screen.getByRole('button', { name: '确认清理' }))
    await waitFor(() => expect(mocked.cleanUploadOrphans).toHaveBeenCalledTimes(1))
    // 首扫 + 清理后重扫 = 2 次；不重扫的话界面会一直挂着已经删掉的文件名
    await waitFor(() => expect(mocked.uploadOrphans).toHaveBeenCalledTimes(2))
    await waitFor(() => expect(toastTexts().join(' ')).toContain('已清理 2 个'))
  })

  it('⚠ ⑧ 删不掉时不得报"清理成功"：toast 与界面都要留证据并给下一步', async () => {
    mocked.cleanUploadOrphans.mockResolvedValue(cleanWith({
      removed: 1, failed: ['占用中.xlsx（PermissionError: 被占用）'],
    }))
    renderWithProviders(<UploadsOrphansCard />)
    await waitFor(() => expect(screen.getByRole('button', { name: /清理这 2 个文件/ })).toBeTruthy())
    fireEvent.click(screen.getByRole('button', { name: /清理这 2 个文件/ }))
    await waitFor(() => expect(screen.getByRole('button', { name: '确认清理' })).toBeTruthy())
    fireEvent.click(screen.getByRole('button', { name: '确认清理' }))
    await waitFor(() => expect(toastTexts().join(' ')).toContain('仍有 1 个被占用删不掉'))
    expect(toastTexts().join(' ')).not.toMatch(/已清理 1 个，释放/)
    await waitFor(() => expect(screen.getByText(/仍有 1 个文件删不掉/)).toBeTruthy())
    expect(screen.getByText(/占用中\.xlsx/)).toBeTruthy()
    expect(screen.getByText(/关闭占用它们的程序后再点一次清理即可/)).toBeTruthy()
  })
})
