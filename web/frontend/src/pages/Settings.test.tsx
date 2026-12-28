// Settings 组件行为测试（2026-10-15 P2-2 重构前置 · 补零覆盖）
//
// 为什么先补这个文件：`Settings.tsx` 735 行，是**唯一**能改后端配置的页面，
// 而覆盖率测量显示它是全项目覆盖最差的大组件之一（语句 0%、函数 0%）。
// 换句话说：现在改它，**没有任何东西会在改坏时叫红**。
//
// P2-2 的原计划是"拆分 Settings.tsx"。本文件是拆分的前置条件，不是拆分本身：
//   · 拆分 = 把一个 735 行的组件拆成几个，**必然**先改结构；
//   · 结构一改，接缝（哪段逻辑归哪个子组件）就会漂移；
//   · 先把 6 个 api 接缝的**用户可见后果**钉住，之后无论怎么搬，
//     "阈值必须为正数""已保存 N 个测点编号"这些行为都不会被悄悄改掉。
//
// 断言策略（同 ADR-6 / 同 ImportData）：
//   · 断言用户可见后果（toast 文案、按钮可用性、渲染出的路径文字），
//     不断言内部 state、不做 DOM 快照。
//   · 每条用例都过 mock 的 api 边界 —— 后端改返回值形状，这里会红。
//   · 反例成对：非法输入、接口报错、空白行过滤，都要有对应用例。
//     只测 happy path 的测试在改坏时常常还是绿的（教训来自
//     tests/run_all_tests 中那条恒真的 watcher 用例）。
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { cleanup, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import { Settings } from './Settings'
import { renderWithProviders, expectToast, expectNoToast } from '../test/helpers'
import type { AppData, Settings as AppSettings } from '../types'

// --------------------------------------------------------------------------- //
// api mock
//
// 按被测页面的**实际调用面**列全，少 mock 一个就会因"网络请求失败"而红 ——
// 那是环境噪声不是缺陷。Settings 本体调 6 个：
//   recheckEngine / patchSettings / importLedger /
//   maintenanceRecords / pruneUploads / openFolder
// 另外 ThemeProvider 挂载即调 api.settings()，缺了会红。
// --------------------------------------------------------------------------- //
vi.mock('../lib/api', () => ({
  api: {
    // Settings 本体
    recheckEngine: vi.fn().mockResolvedValue({ mode: 'simulated', reason: '未检测到 WPS' }),
    patchSettings: vi.fn().mockResolvedValue({}),
    importLedger: vi.fn().mockResolvedValue({ total: 2, points: ['CX-01', 'CX-02'], note: '正常' }),
    maintenanceRecords: vi.fn().mockResolvedValue({ files: { uploads: 3, uploadMb: 12.5 } }),
    pruneUploads: vi.fn().mockResolvedValue({ removed: 4, freedMb: 8 }),
    openFolder: vi.fn().mockResolvedValue({ opened: 'C:/data' }),
    // ThemeProvider 挂载即调用（与被测逻辑无关，但缺了会红）
    settings: vi.fn().mockResolvedValue({ theme: 'light' }),
    templates: vi.fn().mockResolvedValue({ items: [] }),
  },
}))

import { api } from '../lib/api'
const mocked = vi.mocked(api)

const ENGINE_INFO: NonNullable<AppData['engine']> = {
  requested: 'simulated',
  mode: 'simulated',
  available: true,
  reason: '',
  progIds: ['KET.Application'],
  registered: ['KET.Application'],
  pywin32: true,
  version: 'test',
  simulated: true,
}

/** api.recheckEngine 返回的是**完整** EngineInfo（9 个必填字段），不是个 mode 简报。 */
function makeEngine(over: Partial<NonNullable<AppData['engine']>> = {}): NonNullable<AppData['engine']> {
  return { ...ENGINE_INFO, ...over }
}

const PATHS: NonNullable<AppData['systemInfo']>['paths'] = {
  dataDir: 'C:/data',
  uploadDir: 'C:/uploads',
  reportsDir: 'C:/reports',
  templateDirs: ['C:/templates'],
  logFile: 'C:/logs/run.log',
  frozen: false,
}

/** 造一个让 Settings 走满全部渲染分支的最小 AppData。 */
function makeData(over: Partial<AppData> = {}): AppData {
  return {
    systemInfo: {
      version: '2026.10.14',
      python: '3.14',
      platform: 'win32',
      engine: ENGINE_INFO!,
      spreadsheetProgIds: ['KET.Application'],
      paths: PATHS,
      limits: { maxUploadMb: 200, allowedExt: ['.xlsx', '.xlsm'] },
    },
    engine: makeEngine(),
    stats: null,
    projects: [],
    datasets: [],
    reports: [],
    templates: [],
    loading: false,
    error: null,
    settings: {
      theme: 'light',
      lowMotion: false,
      validationRules: { requiredColumns: true, thresholdMm: 5 },
      pointLedger: ['CX-01'],
      preferSimulation: false,
    },
    ...over,
  }
}

function makeSettings(over: Partial<AppSettings> = {}): AppSettings {
  return { theme: 'light', lowMotion: false, ...over }
}

/** 账本 textarea 有稳定 aria-label，比 CSS 选择器耐改。 */
function ledgerBox(): HTMLTextAreaElement {
  return screen.getByLabelText('测点台账（每行一个测点编号）') as HTMLTextAreaElement
}

/** 阈值 input 由 `<label htmlFor="threshold">` 关联，按 label 取最贴近用户。 */
function thresholdBox(): HTMLInputElement {
  return screen.getByLabelText(/累计位移阈值/) as HTMLInputElement
}

beforeEach(() => {
  vi.clearAllMocks()
  mocked.settings.mockResolvedValue(makeSettings())
  mocked.patchSettings.mockResolvedValue(makeSettings())
  mocked.recheckEngine.mockResolvedValue(makeEngine({ mode: 'simulated', reason: '未检测到 WPS' }))
  mocked.maintenanceRecords.mockResolvedValue({
    records: { tasks: 1, datasets: 2, reports: 3, projects: 0, events: 0 },
    files: { uploads: 3, uploadMb: 12.5, artifacts: 2, artifactMb: 4 },
    recordsTotal: 6,
    empty: false,
  })
  mocked.pruneUploads.mockResolvedValue({ removed: 4, freedMb: 8, checked: 12 })
  mocked.openFolder.mockResolvedValue({ opened: 'C:/data' })
  mocked.importLedger.mockResolvedValue({ total: 2, points: ['CX-01', 'CX-02'], note: '正常' })
})

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

// --------------------------------------------------------------------------- //
// 1. 落盘位置（FR-16）
// --------------------------------------------------------------------------- //
describe('落盘位置展示', () => {
  it('如实展示后端返回的真实路径，让用户知道数据落在哪', async () => {
    renderWithProviders(<Settings data={makeData()} />)
    expect(await screen.findByText('C:/data')).toBeTruthy()
    expect(screen.getByText('C:/reports')).toBeTruthy()
  })

  it('后端没给路径时如实说明「可能是较旧的后端版本」，不编造路径', () => {
    const data = makeData()
    // 老后端不返回 systemInfo.paths —— 组件必须走空态分支
    ;(data.systemInfo as { paths?: unknown }).paths = undefined
    renderWithProviders(<Settings data={data} />)
    expect(screen.getByText(/后端未返回路径信息/)).toBeTruthy()
  })
})

// --------------------------------------------------------------------------- //
// 2. 阈值保存 —— 「必须为正数」是唯一挡住脏配置的闸门
// --------------------------------------------------------------------------- //
describe('累计位移阈值', () => {
  it('未改动时保存按钮不可点（防止无谓写入 config）', () => {
    renderWithProviders(<Settings data={makeData()} />)
    expect(screen.getByRole('button', { name: '保存阈值' })).toHaveProperty('disabled', true)
  })

  it('保存时把阈值并进**完整** validationRules，不整块覆盖其它规则', async () => {
    const user = userEvent.setup()
    renderWithProviders(<Settings data={makeData()} />)

    const box = thresholdBox()
    await user.clear(box)
    await user.type(box, '12')
    await user.click(screen.getByRole('button', { name: '保存阈值' }))

    await waitFor(() => expect(mocked.patchSettings).toHaveBeenCalledTimes(1))
    // 关键：thresholdMm 之外，requiredColumns 必须还在 ——
    // 少传它就等于静默关掉了用户的必填列校验。
    expect(mocked.patchSettings).toHaveBeenCalledWith({
      validationRules: { requiredColumns: true, thresholdMm: 12 },
    })
    expectToast('已更新：累计位移阈值 12 mm')
  })

  it.each([
    ['零', '0'],
    ['负数', '-3'],
    ['非数字', 'abc'],
  ])('拒绝%s：给出明确报错，且**不**调用 patchSettings', async (_name, bad) => {
    const user = userEvent.setup()
    renderWithProviders(<Settings data={makeData()} />)

    const box = thresholdBox()
    await user.clear(box)
    await user.type(box, bad)
    await user.click(screen.getByRole('button', { name: '保存阈值' }))

    expectToast('阈值必须为正数（毫米）')
    // 反例的另一半：不能"报了错却照样写下去"
    expect(mocked.patchSettings).not.toHaveBeenCalled()
  })

  it('保存失败时如实报错，不谎报成功', async () => {
    const user = userEvent.setup()
    mocked.patchSettings.mockRejectedValueOnce(new Error('config 目录只读'))
    renderWithProviders(<Settings data={makeData()} />)

    const box = thresholdBox()
    await user.clear(box)
    await user.type(box, '9')
    await user.click(screen.getByRole('button', { name: '保存阈值' }))

    expectToast('保存失败：config 目录只读')
    expectNoToast('已更新：累计位移阈值 9 mm')
  })
})

// --------------------------------------------------------------------------- //
// 3. 测点台账 —— 白名单规则的唯一数据源
// --------------------------------------------------------------------------- //
describe('测点台账', () => {
  it('保存前把空行与首尾空白剔除，只提交真实测点编号', async () => {
    const user = userEvent.setup()
    renderWithProviders(<Settings data={makeData()} />)

    const box = ledgerBox()
    // 先清空：夹具预填了 'CX-01'，不清会测成"追加"而非"纯过滤"
    await user.clear(box)
    await user.type(box, '  CX-09  \n\n  CX-10\n   \n')
    await user.click(screen.getByRole('button', { name: '保存台账' }))

    await waitFor(() => expect(mocked.patchSettings).toHaveBeenCalledTimes(1))
    expect(mocked.patchSettings).toHaveBeenCalledWith({ pointLedger: ['CX-09', 'CX-10'] })
    expectToast('已保存台账：2 个测点编号')
  })

  it('未编辑时保存按钮不可点（避免把空台账写回后端、误清用户的清单）', () => {
    renderWithProviders(<Settings data={makeData()} />)
    expect(screen.getByRole('button', { name: '保存台账' })).toHaveProperty('disabled', true)
  })

  it('导入文件后回填测点编号并标脏，用户能复核再保存', async () => {
    const user = userEvent.setup()
    renderWithProviders(<Settings data={makeData()} />)

    const input = document.querySelector('input[type="file"]') as HTMLInputElement
    const file = new File(['CX-01\nCX-02'], '台账.xlsx', {
      type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    })
    await user.upload(input, file)

    await waitFor(() => expect(mocked.importLedger).toHaveBeenCalledTimes(1))
    expect(mocked.importLedger.mock.calls[0][0]).toBeInstanceOf(File)
    // 导入只是回填+标脏，**不**直接落盘 —— 需要用户点保存才写后端
    expect(mocked.patchSettings).not.toHaveBeenCalled()
    await waitFor(() => expect(ledgerBox().value).toBe('CX-01\nCX-02'))
    expectToast('已从「台账.xlsx」导入 2 个测点编号（正常），请确认后保存')
    // 导入后按钮变为可点
    expect(screen.getByRole('button', { name: '保存台账' })).toHaveProperty('disabled', false)
  })

  it('导入失败时保留用户已编辑的内容，不清空重来', async () => {
    const user = userEvent.setup()
    mocked.importLedger.mockRejectedValueOnce(new Error('文件缺少编号列'))
    renderWithProviders(<Settings data={makeData()} />)

    const box = ledgerBox()
    await user.type(box, 'CX-77')
    const input = document.querySelector('input[type="file"]') as HTMLInputElement
    await user.upload(input, new File(['x'], '坏文件.csv', { type: 'text/csv' }))

    expectToast('导入失败：文件缺少编号列')
    expect(box.value).toContain('CX-77')
  })
})

// --------------------------------------------------------------------------- //
// 4. 允许的目录（R4-4 路径策略）—— 交付目录必须显式登记一次
//
// 为什么要有这条：R4-4 起日报表 / PDF 只能落在「被允许的目录」之内。
// 用户第一次填 D:\交付\ 会被拒 —— 若没有这个登记入口，界面上就只剩
// 一句"路径非法"，用户无从下手（那正是本仓反复吃过的亏）。
// --------------------------------------------------------------------------- //
describe('允许的目录', () => {
  it('登记一个目录 → 写入 pathRoots，并回报已保存几个', async () => {
    const user = userEvent.setup()
    renderWithProviders(<Settings data={makeData()} />)

    const box = screen.getByLabelText('允许的目录（每行一个目录路径）')
    await user.clear(box)
    await user.type(box, 'D:\\交付\\')
    await user.click(screen.getByRole('button', { name: '保存允许的目录' }))

    await waitFor(() => expect(mocked.patchSettings).toHaveBeenCalledTimes(1))
    expect(mocked.patchSettings).toHaveBeenCalledWith({ pathRoots: ['D:\\交付\\'] })
    expectToast('已保存允许的目录：1 个')
  })

  it('空白行被过滤（与台账同口径：用户手输常带空行）', async () => {
    const user = userEvent.setup()
    renderWithProviders(<Settings data={makeData()} />)

    const box = screen.getByLabelText('允许的目录（每行一个目录路径）')
    await user.clear(box)
    await user.type(box, 'D:\\交付\\\n\n  E:\\输出\\  \n')
    await user.click(screen.getByRole('button', { name: '保存允许的目录' }))

    await waitFor(() => expect(mocked.patchSettings).toHaveBeenCalledTimes(1))
    expect(mocked.patchSettings).toHaveBeenCalledWith({ pathRoots: ['D:\\交付\\', 'E:\\输出\\'] })
  })

  it('未编辑时保存按钮不可点（避免把已登记的目录误清空）', () => {
    renderWithProviders(<Settings data={makeData()} />)
    const btn = screen.getByRole('button', { name: '保存允许的目录' })
    expect((btn as HTMLButtonElement).disabled).toBe(true)
  })

  it('保存失败要如实报错（不能静默吞掉，用户会以为已登记）', async () => {
    const user = userEvent.setup()
    mocked.patchSettings.mockRejectedValueOnce(new Error('后端 500'))
    renderWithProviders(<Settings data={makeData()} />)

    const box = screen.getByLabelText('允许的目录（每行一个目录路径）')
    await user.clear(box)
    await user.type(box, 'D:\\交付\\')
    await user.click(screen.getByRole('button', { name: '保存允许的目录' }))

    await waitFor(() => expectToast('保存失败：后端 500'))
  })
})

// --------------------------------------------------------------------------- //
// 5. 演练模式 —— 有 WPS 的客户也要能安全试配置
// --------------------------------------------------------------------------- //
describe('演练模式', () => {
  it('开启后写入 preferSimulation=true，并说明新任务会走沙箱', async () => {
    const user = userEvent.setup()
    renderWithProviders(<Settings data={makeData({ settings: makeSettings() })} />)

    await user.click(screen.getByRole('checkbox', { name: /演练模式/ }))

    await waitFor(() =>
      expect(mocked.patchSettings).toHaveBeenCalledWith({ preferSimulation: true }),
    )
    expectToast('已开启演练模式：新任务按沙箱模拟执行')
  })

  it('关闭时写入 false，并说明将回到真实执行', async () => {
    const user = userEvent.setup()
    renderWithProviders(
      <Settings data={makeData({ settings: makeSettings({ preferSimulation: true }) })} />,
    )

    await user.click(screen.getByRole('checkbox', { name: /演练模式/ }))

    await waitFor(() =>
      expect(mocked.patchSettings).toHaveBeenCalledWith({ preferSimulation: false }),
    )
    expectToast('已关闭演练模式：恢复真实执行')
  })
})

// --------------------------------------------------------------------------- //
// 5. 引擎探测 —— 只认白名单 ProgID，探测失败要看得见
// --------------------------------------------------------------------------- //
describe('引擎探测', () => {
  it('探测到 WPS 直连时如实报告"直连"，不谎称沙箱', async () => {
    const user = userEvent.setup()
    mocked.recheckEngine.mockResolvedValueOnce(
      makeEngine({ mode: 'com', reason: '已注册 KET.Application' }),
    )
    renderWithProviders(<Settings data={makeData()} />)

    await user.click(screen.getByRole('button', { name: '重新探测引擎' }))

    await waitFor(() => expect(mocked.recheckEngine).toHaveBeenCalledTimes(1))
    // 断言**具体整串**而非 /WPS 直连/：页面别处（模式说明、演练模式文案）
    // 也含这些字，模糊匹配会因文案微调而假红，也会漏掉真正该变的部分。
    expect(await screen.findByText('WPS 直连 · 已注册 KET.Application')).toBeTruthy()
    expectToast('引擎重探：WPS 直连')
  })

  it('重探成功 → 同一张卡的执行引擎 Chip 同步更新，并通知上层刷新顶栏 engine', async () => {
    const user = userEvent.setup()
    const onChanged = vi.fn()
    mocked.recheckEngine.mockResolvedValueOnce(
      makeEngine({ mode: 'com', reason: '已注册 KET.Application' }),
    )
    renderWithProviders(<Settings data={makeData()} onChanged={onChanged} />)
    await user.click(screen.getByRole('button', { name: '重新探测引擎' }))
    await waitFor(() => expect(onChanged).toHaveBeenCalledWith(['systemInfo']))
    expect(screen.getByText('执行引擎').closest('.info-item')?.textContent).toContain('WPS 直连')
  })

  it('未探测到 WPS 时如实报告"沙箱模拟"，并带上原因', async () => {
    const user = userEvent.setup()
    mocked.recheckEngine.mockResolvedValueOnce(
      makeEngine({ mode: 'simulated', reason: '未检测到已注册的表格 ProgID' }),
    )
    renderWithProviders(<Settings data={makeData()} />)

    await user.click(screen.getByRole('button', { name: '重新探测引擎' }))

    await waitFor(() => expect(mocked.recheckEngine).toHaveBeenCalledTimes(1))
    expect(await screen.findByText('沙箱模拟 · 未检测到已注册的表格 ProgID')).toBeTruthy()
    expectToast('引擎重探：沙箱模拟')
  })

  it('探测抛错时显示"重探失败"，不把异常吞掉', async () => {
    const user = userEvent.setup()
    mocked.recheckEngine.mockRejectedValueOnce(new Error('后端无响应'))
    renderWithProviders(<Settings data={makeData()} />)

    await user.click(screen.getByRole('button', { name: '重新探测引擎' }))

    expectToast('重探失败：后端无响应')
  })
})

// --------------------------------------------------------------------------- //
// 6. 打开目录 —— 后端只认白名单语义键
// --------------------------------------------------------------------------- //
describe('打开目录', () => {
  it('点击后把**语义键**交给后端，而不是任意路径', async () => {
    const user = userEvent.setup()
    mocked.openFolder.mockResolvedValueOnce({ opened: 'C:/data' })
    renderWithProviders(<Settings data={makeData()} />)

    await user.click(screen.getByRole('button', { name: '数据目录' }))

    await waitFor(() => expect(mocked.openFolder).toHaveBeenCalledWith('data'))
    expect(await screen.findByText(/已打开：C:\/data/)).toBeTruthy()
  })

  it.each([
    ['模板目录', 'templateDir'],
    ['报表产物', 'reports'],
    ['上传件', 'uploads'],
    ['日志目录', 'logs'],
  ])('「%s」映射到后端白名单键 %s', async (label, key) => {
    const user = userEvent.setup()
    renderWithProviders(<Settings data={makeData()} />)

    await user.click(screen.getByRole('button', { name: label }))

    await waitFor(() => expect(mocked.openFolder).toHaveBeenCalledWith(key))
  })

  it('打开失败时如实报错，而不是假装已打开', async () => {
    const user = userEvent.setup()
    mocked.openFolder.mockRejectedValueOnce(new Error('资源管理器启动失败'))
    renderWithProviders(<Settings data={makeData()} />)

    await user.click(screen.getByRole('button', { name: '数据目录' }))

    await waitFor(() =>
      expect(screen.getByText(/资源管理器启动失败/)).toBeTruthy(),
    )
    expectNoToast('已打开')
  })
})

// --------------------------------------------------------------------------- //
// 7. 上传件治理（P2-8）—— 清理是**不可逆**操作
// --------------------------------------------------------------------------- //
describe('上传件清理', () => {
  it('挂载即拉取占用情况，让用户先看到再决定', async () => {
    renderWithProviders(<Settings data={makeData()} />)
    await waitFor(() => expect(mocked.maintenanceRecords).toHaveBeenCalledTimes(1))
  })

  it('清理必须先过确认框 —— 不可逆操作不能一点就删', async () => {
    const user = userEvent.setup()
    renderWithProviders(<Settings data={makeData()} />)
    await waitFor(() => expect(mocked.maintenanceRecords).toHaveBeenCalled())

    await user.click(screen.getByRole('button', { name: /清理 30 天前/ }))
    // 点了入口还没删：确认框是唯一的闸门
    expect(mocked.pruneUploads).not.toHaveBeenCalled()
    expect(screen.getByText(/清理 30 天前已处理批次的上传件？/)).toBeTruthy()
  })

  it('取消确认框后不执行清理', async () => {
    const user = userEvent.setup()
    renderWithProviders(<Settings data={makeData()} />)
    await waitFor(() => expect(mocked.maintenanceRecords).toHaveBeenCalled())

    await user.click(screen.getByRole('button', { name: /清理 30 天前/ }))
    await user.click(screen.getByRole('button', { name: /取消/ }))

    expect(mocked.pruneUploads).not.toHaveBeenCalled()
  })

  it('确认后按 30 天清理，并刷新占用数据', async () => {
    const user = userEvent.setup()
    renderWithProviders(<Settings data={makeData()} />)
    await waitFor(() => expect(mocked.maintenanceRecords).toHaveBeenCalledTimes(1))

    await user.click(screen.getByRole('button', { name: /清理 30 天前/ }))
    await user.click(screen.getByRole('button', { name: '清理' }))

    await waitFor(() => expect(mocked.pruneUploads).toHaveBeenCalledWith(30))
    expectToast('已清理 4 个上传件（8 MB）；台账记录保留')
    // 清理后必须重新拉占用，否则界面上的数字是过期的
    await waitFor(() => expect(mocked.maintenanceRecords).toHaveBeenCalledTimes(2))
  })

  it('清理失败时如实报错，不谎报"已清理"', async () => {
    const user = userEvent.setup()
    mocked.pruneUploads.mockRejectedValueOnce(new Error('文件被占用'))
    renderWithProviders(<Settings data={makeData()} />)
    await waitFor(() => expect(mocked.maintenanceRecords).toHaveBeenCalled())

    await user.click(screen.getByRole('button', { name: /清理 30 天前/ }))
    await user.click(screen.getByRole('button', { name: '清理' }))

    expectToast('清理失败：文件被占用')
    expectNoToast('已清理')
  })

  it('拉取占用失败时不让页面白屏 —— 静默降级为未知', async () => {
    mocked.maintenanceRecords.mockRejectedValue(new Error('维护接口 404'))
    renderWithProviders(<Settings data={makeData()} />)
    // 组件内部 catch 后置 null；其余区块仍应正常渲染
    await waitFor(() => expect(mocked.maintenanceRecords).toHaveBeenCalled())
    expect(screen.getByText(/清理 30 天前/)).toBeTruthy()
  })
})

// --------------------------------------------------------------------------- //
// 8. 列表密度（W1-6）—— 本机偏好，立即生效，不写后端 schema
//
// 为什么在这里测而不是单独测 theme.tsx：密度真正的用户可见后果是「列表行高」，
// 由 index.css 的 `html[data-density="compact"]` 令牌驱动。测试只需钉住
// **开关 ⇄ html 属性 ⇄ localStorage** 这条链，样式本身由视觉回归兜。
// --------------------------------------------------------------------------- //
describe('列表密度', () => {
  function densityTabs(): HTMLElement {
    return screen.getByRole('tablist', { name: '列表密度' })
  }

  // 密度是**本机持久偏好**：不清掉就会把上一条用例的选择带进来（假绿/假红两头都坑）
  beforeEach(() => {
    window.localStorage.removeItem('monitor.density')
    delete document.documentElement.dataset.density
  })

  it('默认舒适：开关初始选中「舒适」，html 上不留紧凑标记', async () => {
    renderWithProviders(<Settings data={makeData()} />)

    expect(within(densityTabs()).getByRole('tab', { name: '舒适' })
      .getAttribute('aria-selected')).toBe('true')
    await waitFor(() => expect(document.documentElement.dataset.density).toBe('comfortable'))
  })

  it('切到紧凑：html 打上 data-density="compact" 并写入 localStorage', async () => {
    const user = userEvent.setup()
    renderWithProviders(<Settings data={makeData()} />)

    await user.click(within(densityTabs()).getByRole('tab', { name: '紧凑' }))

    await waitFor(() => expect(document.documentElement.dataset.density).toBe('compact'))
    expect(window.localStorage.getItem('monitor.density')).toBe('compact')
    expect(within(densityTabs()).getByRole('tab', { name: '紧凑' })
      .getAttribute('aria-selected')).toBe('true')
  })

  it('记忆上次选择：localStorage 里是紧凑时，下次打开仍是紧凑', () => {
    window.localStorage.setItem('monitor.density', 'compact')
    renderWithProviders(<Settings data={makeData()} />)

    expect(within(densityTabs()).getByRole('tab', { name: '紧凑' })
      .getAttribute('aria-selected')).toBe('true')
  })

  it('脏值降级为舒适（localStorage 被手工改坏时不该把界面搞成第三态）', () => {
    window.localStorage.setItem('monitor.density', '超紧凑')
    renderWithProviders(<Settings data={makeData()} />)

    expect(within(densityTabs()).getByRole('tab', { name: '舒适' })
      .getAttribute('aria-selected')).toBe('true')
  })
})

// --------------------------------------------------------------------------- //
// 9. 快捷键入口（W1-6）—— 快捷键是"知道才用得上"的功能，必须有可见入口
// --------------------------------------------------------------------------- //
describe('快捷键地图入口', () => {
  it('传了回调才渲染入口，点击只叫一次、不做别的事', async () => {
    const user = userEvent.setup()
    const onOpenShortcuts = vi.fn()
    renderWithProviders(<Settings data={makeData()} onOpenShortcuts={onOpenShortcuts} />)

    await user.click(screen.getByRole('button', { name: '查看快捷键地图' }))

    expect(onOpenShortcuts).toHaveBeenCalledTimes(1)
  })

  it('不传回调时不渲染入口（嵌入场景不给一个点不动的按钮）', () => {
    renderWithProviders(<Settings data={makeData()} />)
    expect(screen.queryByRole('button', { name: '查看快捷键地图' })).toBeNull()
  })

  it('无障碍清单首条说清两个入口键位（与登记表一致）', () => {
    renderWithProviders(<Settings data={makeData()} />)
    expect(screen.getByText(/Ctrl\+K 随时打开命令面板/)).toBeTruthy()
  })
})

// --------------------------------------------------------------------------- //
// 6. 外观：实际生效的主题（§388）
//
// 为什么补：这一行是用户判断"我的主题设置到底生效了没有"的唯一依据。它有两个
// 容易写错的组合 —— ① 跟随系统时要**同时**说明系统偏好是暗还是亮（只说"跟随系统"
// 用户仍不知道现在看到的是什么）；② 显式选了亮/暗时**不能**再挂"跟随系统"后缀
// （否则用户以为自己选没生效）。两处此前都没有用例。
// --------------------------------------------------------------------------- //
describe('外观：实际生效的主题如实展示', () => {
  beforeEach(() => { window.localStorage.clear() })

  it('跟随系统：写明「（跟随系统 · 系统偏好X）」，用户能对上眼前看到的颜色', () => {
    window.localStorage.setItem('monitor-theme', 'system')
    renderWithProviders(<Settings data={makeData()} />)

    // 组件内 systemDark 初值 false（jsdom 无 matchMedia 时不谎报暗色）⇒ 应说「亮色」
    expect(screen.getByText(/实际生效：/)).toBeTruthy()
    expect(screen.getByText(/跟随系统 · 系统偏好亮色/)).toBeTruthy()
  })

  it('显式选择暗色：说的是「暗色」，且不挂「跟随系统」后缀（否则用户以为没生效）', () => {
    window.localStorage.setItem('monitor-theme', 'dark')
    renderWithProviders(<Settings data={makeData()} />)

    // ⚠ 「暗色」在页面上有多处（主题按钮标签 + 这一行的 <b>）；而「跟随系统」也出现在
    //   页面常驻说明里 ⇒ 断言必须落在"实际生效"那一行自身的文本上，不能全屏匹配。
    const line = screen.getByText(/实际生效：/).textContent ?? ''
    expect(line).toContain('暗色')
    expect(line).not.toContain('跟随系统')
  })
})

// --------------------------------------------------------------------------- //
// 7. 运行信息：缺字段与「未注册 ProgID」的如实呈现（§388）
//
// 这两项是用户排障时的第一手证据：后端没回 systemInfo 时页面**不能崩**、也不能把
// undefined 打出来；而"本机没检测到已注册的表格 ProgID"正是"生成失败"最常见的原因，
// 这条警告必须在。
// --------------------------------------------------------------------------- //
describe('运行信息：后端缺字段 / ProgID 未注册', () => {
  it('systemInfo 缺失时逐项显示「—」而不是 undefined，页面不崩', () => {
    renderWithProviders(<Settings data={makeData({ systemInfo: undefined })} />)

    // 程序版本 / 平台 都走 `?? '—'`
    expect(screen.getAllByText('—').length).toBeGreaterThan(0)
    expect(screen.queryByText(/undefined/)).toBeNull()
  })

  it('一个已注册 ProgID 都没有时，明确警告（这是"生成失败"最常见的原因）', () => {
    renderWithProviders(
      <Settings data={makeData({
        systemInfo: { ...makeData().systemInfo!, spreadsheetProgIds: [] },
        engine: makeEngine({ registered: [] }),
      })} />,
    )

    expect(screen.getByText('本机未检测到已注册的表格 ProgID')).toBeTruthy()
    expect(screen.queryByText(/已注册：/)).toBeNull()
  })

  it('有已注册 ProgID 时列出它们、不报「未检测到」（反例，防警告挂反）', () => {
    renderWithProviders(
      <Settings data={makeData({
        systemInfo: { ...makeData().systemInfo!, spreadsheetProgIds: ['Ket.Application'] },
        engine: makeEngine({ registered: ['Ket.Application'] }),
      })} />,
    )

    expect(screen.getByText(/已注册：Ket\.Application/)).toBeTruthy()
    expect(screen.queryByText('本机未检测到已注册的表格 ProgID')).toBeNull()
  })
})
