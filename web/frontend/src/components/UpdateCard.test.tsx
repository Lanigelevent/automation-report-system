// UpdateCard · 软件更新（W1-2 · F-1）。
//
// 这一卡的失败形态同样"安静"，故逐条钉：
//   ① 未配置更新源时**如实说**（含管理员该设哪个变量），且不提供会必然失败的按钮；
//   ② 检查结论要区分「有新版本 / 已是最新 / 低于最低支持」；
//   ③ 下载成功才出现「退出时安装」，且**必须经确认框**（下载 ≠ 同意安装）；
//   ④ 下载/检查/设置失败都要说出后端给的具体原因（哈希/签名/主机白名单），
//      不能用「请重试」掩盖；
//   ⑤ 损坏的暂存记录必须显眼，且不给「安装」按钮（只能取消重下）。
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, screen, waitFor, within } from '@testing-library/react'

import { UpdateCard } from './UpdateCard'
import { renderWithProviders, toastTexts } from '../test/helpers'
import type { StagedUpdate, UpdateCheck, UpdateStatus } from '../types'

vi.mock('../lib/api', () => ({
  api: {
    updateStatus: vi.fn(),
    checkUpdate: vi.fn(),
    downloadUpdate: vi.fn(),
    confirmInstallOnExit: vi.fn(),
    cancelUpdate: vi.fn(),
    // ThemeProvider 挂载时会同步偏好（与本卡无关，但 mock 必须给全）
    settings: vi.fn(),
  },
}))

import { api } from '../lib/api'

const mocked = vi.mocked(api)

function statusWith(over: Partial<UpdateStatus> = {}): UpdateStatus {
  return {
    configured: true,
    sourceConfigured: true,
    signerPinned: true,
    reason: '',
    currentVersion: '2026.10.30',
    manifestHost: 'updates.example.test',
    allowedHosts: ['updates.example.test'],
    staged: null,
    ...over,
  }
}

function checkWith(over: Partial<UpdateCheck> = {}): UpdateCheck {
  return {
    currentVersion: '2026.10.30',
    latest: '2026.11.1',
    updateAvailable: true,
    required: false,
    minSupported: '',
    notesUrl: 'https://updates.example.test/notes',
    publishedAt: '2026-10-31',
    installerSize: 12 * 1024 * 1024,
    sha256: 'a'.repeat(64),
    manifestHost: 'updates.example.test',
    signerPinned: true,
    warnings: [],
    ...over,
  }
}

function stagedWith(over: Partial<StagedUpdate> = {}): StagedUpdate {
  return {
    version: '2026.11.1',
    file: 'installer-2026.11.1.exe',
    size: 12 * 1024 * 1024,
    sha256: 'a'.repeat(64),
    signerSubject: 'CN=MonitorTool Internal Code Signing',
    signerThumbprint: 'AB'.repeat(20),
    downloadedAt: '2026-10-31T09:00:00',
    installOnExit: false,
    fileExists: true,
    fileSize: 12 * 1024 * 1024,
    ...over,
  }
}

beforeEach(() => {
  vi.clearAllMocks()
  mocked.updateStatus.mockResolvedValue(statusWith())
  mocked.checkUpdate.mockResolvedValue(checkWith())
  mocked.downloadUpdate.mockResolvedValue(stagedWith())
  mocked.confirmInstallOnExit.mockResolvedValue(stagedWith({ installOnExit: true }))
  mocked.cancelUpdate.mockResolvedValue({ cleared: true })
  mocked.settings.mockResolvedValue({ theme: 'light', lowMotion: false } as never)
})

afterEach(() => cleanup())

describe('UpdateCard · 配置状态', () => {
  it('已配置：显示当前版本/更新源，并给出「检查更新」', async () => {
    renderWithProviders(<UpdateCard />)
    await waitFor(() => expect(screen.getByText('2026.10.30')).toBeTruthy())
    expect(screen.getByText(/updates\.example\.test/)).toBeTruthy()
    expect(screen.getByRole('button', { name: '检查更新' })).toBeTruthy()
  })

  it('⚠ 未配置：如实说原因 + 管理员配置项，**不提供**检查按钮', async () => {
    mocked.updateStatus.mockResolvedValue(statusWith({
      configured: false,
      sourceConfigured: false,
      signerPinned: false,
      reason: '未配置 MONITOR_UPDATE_MANIFEST_URL（版本清单地址）',
    }))
    renderWithProviders(<UpdateCard />)
    await waitFor(() => expect(screen.getByText('未启用在线更新')).toBeTruthy())
    expect(screen.getByText(/未配置 MONITOR_UPDATE_MANIFEST_URL/)).toBeTruthy()
    expect(screen.queryByRole('button', { name: '检查更新' })).toBeNull()
    expect(screen.getByText('MONITOR_UPDATE_MANIFEST_URL')).toBeTruthy()
    expect(screen.getByText('MONITOR_UPDATE_SIGNER_THUMBPRINT')).toBeTruthy()
  })

  it('⚠ 读取状态失败 → 明确报错（不假装"没有更新"）', async () => {
    mocked.updateStatus.mockRejectedValue(new Error('后端不可用'))
    renderWithProviders(<UpdateCard />)
    await waitFor(() => expect(screen.getByText(/读取更新状态失败：后端不可用/)).toBeTruthy())
  })
})

describe('UpdateCard · 检查', () => {
  it('有新版本 → 显示版本/大小/发布说明与下载入口', async () => {
    renderWithProviders(<UpdateCard />)
    await waitFor(() => expect(screen.getByRole('button', { name: '检查更新' })).toBeTruthy())
    fireEvent.click(screen.getByRole('button', { name: '检查更新' }))
    await waitFor(() => expect(screen.getByText('2026.11.1')).toBeTruthy())
    expect(screen.getByRole('button', { name: '下载并校验' })).toBeTruthy()
    expect(screen.getByText(/12\.0 MB/)).toBeTruthy()
    expect(screen.getByRole('link', { name: /https:\/\/updates\.example\.test\/notes/ })).toBeTruthy()
  })

  it('已是最新 → 明确说「已是最新版本」且不给下载按钮', async () => {
    mocked.checkUpdate.mockResolvedValue(checkWith({
      latest: '2026.10.30', updateAvailable: false,
    }))
    renderWithProviders(<UpdateCard />)
    await waitFor(() => expect(screen.getByRole('button', { name: '检查更新' })).toBeTruthy())
    fireEvent.click(screen.getByRole('button', { name: '检查更新' }))
    await waitFor(() => expect(screen.getByText(/已是最新版本（2026\.10\.30）/)).toBeTruthy())
    expect(screen.queryByRole('button', { name: '下载并校验' })).toBeNull()
  })

  it('⚠ 检查失败 → toast 带后端原因', async () => {
    mocked.checkUpdate.mockRejectedValue(new Error('版本清单主机不在允许列表'))
    renderWithProviders(<UpdateCard />)
    await waitFor(() => expect(screen.getByRole('button', { name: '检查更新' })).toBeTruthy())
    fireEvent.click(screen.getByRole('button', { name: '检查更新' }))
    await waitFor(() => expect(toastTexts().join(' '))
      .toContain('检查更新失败：版本清单主机不在允许列表'))
  })
})

describe('UpdateCard · 下载与安装', () => {
  it('下载成功 → 暂存信息齐全，出现「退出时安装」', async () => {
    renderWithProviders(<UpdateCard />)
    await waitFor(() => expect(screen.getByRole('button', { name: '检查更新' })).toBeTruthy())
    fireEvent.click(screen.getByRole('button', { name: '检查更新' }))
    await waitFor(() => expect(screen.getByRole('button', { name: '下载并校验' })).toBeTruthy())
    fireEvent.click(screen.getByRole('button', { name: '下载并校验' }))
    await waitFor(() => expect(screen.getByText('已下载的更新')).toBeTruthy())
    expect(screen.getByText('installer-2026.11.1.exe', { exact: false })).toBeTruthy()
    expect(screen.getByText(/MonitorTool Internal Code Signing/)).toBeTruthy()
    expect(screen.getByRole('button', { name: '退出时安装' })).toBeTruthy()
    await waitFor(() => expect(toastTexts().join(' ')).toContain('双验'))
  })

  it('⚠ 下载失败 → 说出具体原因（哈希/签名），且**不**出现安装入口', async () => {
    mocked.downloadUpdate.mockRejectedValue(new Error('安装包 SHA256 与清单不符'))
    renderWithProviders(<UpdateCard />)
    await waitFor(() => expect(screen.getByRole('button', { name: '检查更新' })).toBeTruthy())
    fireEvent.click(screen.getByRole('button', { name: '检查更新' }))
    await waitFor(() => expect(screen.getByRole('button', { name: '下载并校验' })).toBeTruthy())
    fireEvent.click(screen.getByRole('button', { name: '下载并校验' }))
    await waitFor(() => expect(toastTexts().join(' '))
      .toContain('下载失败：安装包 SHA256 与清单不符'))
    expect(screen.queryByText('已下载的更新')).toBeNull()
    expect(screen.queryByRole('button', { name: '退出时安装' })).toBeNull()
  })

  it('⚠「退出时安装」必须经确认框；确认后展示已设置状态', async () => {
    mocked.updateStatus.mockResolvedValue(statusWith({ staged: stagedWith() }))
    renderWithProviders(<UpdateCard />)
    await waitFor(() => expect(screen.getByText('已下载的更新')).toBeTruthy())
    fireEvent.click(screen.getByRole('button', { name: '退出时安装' }))
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByText(/退出时安装更新？/)).toBeTruthy()
    fireEvent.click(within(dialog).getByRole('button', { name: '退出时安装' }))
    await waitFor(() => expect(mocked.confirmInstallOnExit).toHaveBeenCalledTimes(1))
    await waitFor(() => expect(screen.getByText(/已设置：关闭本程序后安装 2026\.11\.1/)).toBeTruthy())
  })

  it('取消暂存 → 调后端并清空本卡暂存区', async () => {
    mocked.updateStatus.mockResolvedValue(statusWith({ staged: stagedWith() }))
    renderWithProviders(<UpdateCard />)
    await waitFor(() => expect(screen.getByText('已下载的更新')).toBeTruthy())
    fireEvent.click(screen.getByRole('button', { name: '取消暂存' }))
    await waitFor(() => expect(mocked.cancelUpdate).toHaveBeenCalledTimes(1))
    await waitFor(() => expect(screen.queryByText('已下载的更新')).toBeNull())
  })

  it('⚠ 暂存记录损坏 → 显眼说明，安装按钮禁用（仍可取消重下）', async () => {
    mocked.updateStatus.mockResolvedValue(statusWith({
      staged: { broken: true, reason: 'pending.json 不是合法 JSON', installOnExit: false },
    }))
    renderWithProviders(<UpdateCard />)
    await waitFor(() => expect(screen.getByText(/暂存记录损坏/)).toBeTruthy())
    expect(screen.getByText(/pending\.json 不是合法 JSON/)).toBeTruthy()
    // 用「禁用 + 原因」而不是把按钮藏掉：用户要能看出「这里本来可以安装」。
    expect((screen.getByRole('button', { name: '退出时安装' }) as HTMLButtonElement).disabled).toBe(true)
    expect(screen.getByRole('button', { name: '取消暂存' })).toBeTruthy()
  })

  it('上次退出时安装失败的原因要显示（而不是无声无息）', async () => {
    mocked.updateStatus.mockResolvedValue(statusWith({
      staged: stagedWith({ lastError: '签名指纹不符：期望 AA，实际 BB' }),
    }))
    renderWithProviders(<UpdateCard />)
    await waitFor(() => expect(screen.getByText(/上次退出时安装未执行/)).toBeTruthy())
    expect(screen.getByText(/签名指纹不符/)).toBeTruthy()
  })

  it('⚠ 安装包被清理工具删掉 → 明确提示并禁用安装', async () => {
    mocked.updateStatus.mockResolvedValue(statusWith({
      staged: stagedWith({ fileExists: false }),
    }))
    renderWithProviders(<UpdateCard />)
    await waitFor(() => expect(screen.getByText(/安装包已不在磁盘上/)).toBeTruthy())
    expect((screen.getByRole('button', { name: '退出时安装' }) as HTMLButtonElement).disabled).toBe(true)
  })
})
