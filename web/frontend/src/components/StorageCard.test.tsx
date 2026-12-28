// StorageCard · 复制路径 / 打开目录 / 清理上传件（2026-10-17 P2 补测）。
//
// 覆盖率扫描：`copy` 与几处 onClick **从未被触发**（funcs 76%）。这一卡的三件事
// 共同点是「失败必须说出来」：
//   · 复制失败不能让用户以为复制成功了（提示里还给出「可手动选中复制」的退路）；
//   · 打开目录失败要显式打「打开失败」标（白名单语义键被后端拒绝是真实场景）；
//   · 清理上传件是不可撤销的删除，确认框必须写清「保留台账、只删文件本体」。
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, screen, waitFor, within } from '@testing-library/react'

import { StorageCard } from './StorageCard'
import { renderWithProviders, toastTexts } from '../test/helpers'
import type { AppData } from '../types'

vi.mock('../lib/api', () => ({
  api: {
    maintenanceRecords: vi.fn(),
    openFolder: vi.fn(),
    pruneUploads: vi.fn(),
    diagnose: vi.fn(),
    settings: vi.fn().mockResolvedValue({ theme: 'light' }),
    patchSettings: vi.fn().mockResolvedValue({}),
  },
}))

import { api } from '../lib/api'

const mocked = vi.mocked(api)

function makeData(over: Record<string, unknown> = {}): AppData {
  return {
    systemInfo: {
      paths: {
        dataDir: 'C:/app/data', uploadDir: 'C:/app/data/uploads',
        reportsDir: 'C:/app/data/reports', templateDirs: ['C:/tpl'],
        logFile: 'C:/app/logs/run.log', frozen: false,
      },
      limits: { maxUploadMb: 50, allowedExt: ['.xlsx', '.csv'] },
    },
    templates: [{ id: 't1', name: '汇总表.xlsm' }],
    ...over,
  } as unknown as AppData
}

function inv(files: { uploads: number; uploadMb: number } = { uploads: 4, uploadMb: 1.25 }) {
  return {
    records: { tasks: 0, datasets: 0, reports: 0, projects: 0, events: 0 },
    files: { ...files, artifacts: 0, artifactMb: 0 },
    recordsTotal: 0, empty: true,
  }
}

beforeEach(() => {
  vi.clearAllMocks()
  mocked.maintenanceRecords.mockResolvedValue(inv() as never)
  mocked.openFolder.mockResolvedValue({ opened: 'C:/app/data' } as never)
  mocked.pruneUploads.mockResolvedValue({ removed: 3, freedMb: 0.75 } as never)
  Object.assign(navigator, {
    clipboard: { writeText: vi.fn().mockResolvedValue(undefined) },
  })
  // jsdom 不实现 createObjectURL，也不真的下载 —— 诊断包导出用的是同一条
  // 「blob → a.click()」路径，缺这两个替身会以「URL.createObjectURL is not a function」
  // 的形式失败（看着像组件坏了，其实是环境）。
  Object.assign(URL, {
    createObjectURL: vi.fn(() => 'blob:mock'),
    revokeObjectURL: vi.fn(),
  })
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
})

afterEach(() => {
  cleanup()
})

describe('StorageCard · 复制路径', () => {
  it('复制成功 → 写入剪贴板并提示', async () => {
    renderWithProviders(<StorageCard data={makeData()} />)
    // 「数据目录」那一行的复制按钮
    const row = screen.getByText('C:/app/data').closest('.info-item') as HTMLElement
    fireEvent.click(within(row).getByRole('button', { name: /^复制：/ }))
    await waitFor(() => expect(navigator.clipboard.writeText).toHaveBeenCalledWith('C:/app/data'))
    await waitFor(() => expect(toastTexts().join(' ')).toContain('路径已复制'))
  })

  it('⚠ 复制失败 → 明确报错并给出退路（不能让人以为已复制）', async () => {
    ;(navigator.clipboard.writeText as unknown as ReturnType<typeof vi.fn>)
      .mockRejectedValueOnce(new Error('权限被拒'))
    renderWithProviders(<StorageCard data={makeData()} />)
    const row = screen.getByText('C:/app/data').closest('.info-item') as HTMLElement
    fireEvent.click(within(row).getByRole('button', { name: /^复制：/ }))
    await waitFor(() => expect(toastTexts().join(' ')).toContain('复制失败：权限被拒'))
    expect(toastTexts().join(' ')).toContain('可手动选中复制')
  })
})

describe('StorageCard · 在这台电脑上打开目录', () => {
  it('成功 → 回报实际打开的路径', async () => {
    renderWithProviders(<StorageCard data={makeData()} />)
    fireEvent.click(screen.getByRole('button', { name: '数据目录' }))
    await waitFor(() => expect(mocked.openFolder).toHaveBeenCalledWith('data'))
    await waitFor(() => expect(screen.getByText('已打开：C:/app/data')).toBeTruthy())
  })

  it('⚠ 失败 → 显式「打开失败」标 + 原因（不静默）', async () => {
    mocked.openFolder.mockRejectedValueOnce(new Error('后端拒绝该目录'))
    renderWithProviders(<StorageCard data={makeData()} />)
    fireEvent.click(screen.getByRole('button', { name: '日志目录' }))
    await waitFor(() => expect(screen.getByText('打开失败')).toBeTruthy())
    expect(screen.getByText(/后端拒绝该目录/)).toBeTruthy()
  })

  it('打开进行中 → 五个目录按钮全部禁用（防重复点）', async () => {
    let release: (v: unknown) => void = () => {}
    mocked.openFolder.mockReturnValue(new Promise((r) => { release = r }) as never)
    renderWithProviders(<StorageCard data={makeData()} />)
    fireEvent.click(screen.getByRole('button', { name: '上传件' }))
    await waitFor(() =>
      expect((screen.getByRole('button', { name: '模板目录' }) as HTMLButtonElement).disabled).toBe(true))
    release({ opened: 'C:/app/data/uploads' })
    await waitFor(() =>
      expect((screen.getByRole('button', { name: '模板目录' }) as HTMLButtonElement).disabled).toBe(false))
  })
})

describe('StorageCard · 清理上传件', () => {
  it('统计回来前清理按钮禁用；有文件时可点', async () => {
    renderWithProviders(<StorageCard data={makeData()} />)
    const btn = () => screen.getByRole('button', { name: /清理 30 天前已处理批次的文件/ }) as HTMLButtonElement
    expect(btn().disabled).toBe(true)                       // 统计中…
    await waitFor(() => expect(btn().disabled).toBe(false))
    expect(screen.getByText(/4 个文件 \/ 1.25 MB/)).toBeTruthy()
  })

  it('统计失败 → 明确报错并可一键重试（不永久停在「统计中…」）', async () => {
    mocked.maintenanceRecords.mockRejectedValueOnce(new Error('后端超时'))
    renderWithProviders(<StorageCard data={makeData()} />)
    expect(await screen.findByText(/统计失败：后端超时/)).toBeTruthy()
    const retry = screen.getByRole('button', { name: '重试统计' })
    fireEvent.click(retry)
    expect(await screen.findByText(/4 个文件 \/ 1.25 MB/)).toBeTruthy()
    expect(screen.queryByText(/上传件统计失败/)).toBeNull()
  })

  it('没有上传件时按钮保持禁用（无事可清时不让人误按）', async () => {
    mocked.maintenanceRecords.mockResolvedValue(inv({ uploads: 0, uploadMb: 0 }) as never)
    renderWithProviders(<StorageCard data={makeData()} />)
    await waitFor(() => expect(screen.getByText(/0 个文件/)).toBeTruthy())
    expect((screen.getByRole('button', { name: /清理 30 天前/ }) as HTMLButtonElement).disabled).toBe(true)
  })

  it('确认框写清「只删文件本体、台账保留」；确认后回报实际清理量', async () => {
    renderWithProviders(<StorageCard data={makeData()} />)
    await waitFor(() =>
      expect((screen.getByRole('button', { name: /清理 30 天前/ }) as HTMLButtonElement).disabled).toBe(false))
    fireEvent.click(screen.getByRole('button', { name: /清理 30 天前/ }))

    const dlg = within(screen.getByRole('dialog'))
    expect(dlg.getByText(/批次记录、任务与交付台账/)).toBeTruthy()
    expect(dlg.getByText(/重新解析\/列映射」不可用/)).toBeTruthy()

    fireEvent.click(dlg.getByRole('button', { name: '清理' }))
    await waitFor(() => expect(mocked.pruneUploads).toHaveBeenCalledWith(30))
    await waitFor(() =>
      expect(toastTexts().join(' ')).toContain('已清理 3 个上传件（0.75 MB）；台账记录保留'))
  })

  it('清理失败 → 报错不静默', async () => {
    mocked.pruneUploads.mockRejectedValueOnce(new Error('文件被占用'))
    renderWithProviders(<StorageCard data={makeData()} />)
    await waitFor(() =>
      expect((screen.getByRole('button', { name: /清理 30 天前/ }) as HTMLButtonElement).disabled).toBe(false))
    fireEvent.click(screen.getByRole('button', { name: /清理 30 天前/ }))
    fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: '清理' }))
    await waitFor(() => expect(toastTexts().join(' ')).toContain('清理失败：文件被占用'))
  })
})

describe('StorageCard · 诊断包导出（P0-2）', () => {
  it('导出成功 → 触发下载并提示文件名', async () => {
    mocked.diagnose.mockResolvedValue({
      blob: new Blob(['zip']), filename: '诊断包_20261017_141500.zip',
    } as never)
    renderWithProviders(<StorageCard data={makeData()} />)
    fireEvent.click(screen.getByRole('button', { name: '导出诊断包' }))
    await waitFor(() => expect(mocked.diagnose).toHaveBeenCalledTimes(1))
    await waitFor(() =>
      expect(toastTexts().join(' ')).toContain('诊断包已导出：诊断包_20261017_141500.zip'))
  })

  it('⚠ 导出失败 → 明确报错（最容易被当成"点了没反应"）', async () => {
    mocked.diagnose.mockRejectedValue(new Error('磁盘已满'))
    renderWithProviders(<StorageCard data={makeData()} />)
    fireEvent.click(screen.getByRole('button', { name: '导出诊断包' }))
    await waitFor(() =>
      expect(toastTexts().join(' ')).toContain('导出诊断包失败：磁盘已满'))
  })
})
