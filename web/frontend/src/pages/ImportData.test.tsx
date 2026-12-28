// ImportData 组件行为测试（2026-10-06 前端测试基建 · 评审 P2-I 项）
//
// 为什么先测这个文件：774 行，是「数据能不能进来」的唯一关口，
// 且**失败是静默的** —— 校验不过时用户只看到一句 toast，
// 没有任何地方会说"我们其实没检查这件事"。改坏了不会自己浮出来。
//
// 断言策略（ADR-6 行为守卫精神在 React 侧的同款纪律）：
//   · 断言**用户可见的后果**（toast 文案、按钮是否出现、是否可点），
//     不断言内部 state / 实现细节 / DOM 结构快照。
//   · 每条用例都走 mock 的 api 边界（validateDataset / remapDataset），
//     因为那才是与后端约定的真实接缝 —— 后端改了返回值形状，这里会红。
//   · 反例与正例成对写：只测"通过"路径的测试在改坏时常常还是绿的。
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { cleanup, fireEvent, screen, waitFor, within, act } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import { ImportData } from './ImportData'
import {
  renderWithProviders,
  rerenderWithProviders,
  expectToast,
  expectNoToast,
  toastTexts,
} from '../test/helpers'
import type { AppData, Dataset, TemplateItem, ValidationResult } from '../types'
import { DATASET_STATUSES, DATASET_STATUS_LABELS } from '../constants/status'

// --------------------------------------------------------------------------- //
// api mock：用 vi.mock 替换整个模块（组件只依赖它的导出函数形状）
//
// 覆盖面要够：ThemeProvider 挂载时会拉 `api.settings()`、blocks 的日志按钮会调
// `api.openFolder()`。漏 mock 任何一个，测试就会因"网络请求失败"而红 ——
// 那是环境噪声不是缺陷，会让人误以为组件坏了。故此处按被测组件的**实际调用面**
// 列全，并在 beforeEach 里给每个都装上默认实现。
// --------------------------------------------------------------------------- //
vi.mock('../lib/api', () => ({
  api: {
    // ImportData 本体
    templates: vi.fn().mockResolvedValue({ items: [] }),
    validateDataset: vi.fn(),
    remapDataset: vi.fn(),
    upload: vi.fn(),
    // 2026-10-17 L2 补测：上传 / 示例数据是导入页的第一主操作，此前**零覆盖**，
    // 且 mock 里原本连名字都没有（写成 upload，与真实导出名 uploadDatasets 不符，
    // 一旦有用例真走到这条路径就会以 "not a function" 的形式假红）。按真实导出名补齐。
    uploadDatasets: vi.fn(),
    createSampleDataset: vi.fn(),
    deleteDataset: vi.fn(),
    // W2-2：删除改走「延迟执行 + 撤销」。两个方法都要在 mock 里，
    // 否则一旦有用例真走到这条路径就会以 "not a function" 假红。
    batchDeleteDatasets: vi.fn(),
    cancelBatchDelete: vi.fn(),
    // ThemeProvider 挂载即调用（与被测逻辑无关，但缺了会红）
    settings: vi.fn().mockResolvedValue({ theme: 'light' }),
    patchSettings: vi.fn().mockResolvedValue({}),
    // blocks.tsx 的「打开日志目录」按钮
    openFolder: vi.fn().mockResolvedValue({ opened: 'C:/logs' }),
  },
}))

import { api } from '../lib/api'
const mocked = vi.mocked(api)

/**
 * EngineInfo 有 9 个必填字段。此前用 `as AppData['engine']` 强转绕过，
 * tsc 会报"两个类型不充分重叠"（TS2352）—— 强转不是解法，补齐字段才是。
 */
const ENGINE_INFO: AppData['engine'] = {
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

/** 造一个满足 AppData 的最小对象（其余字段组件不读，缺了也不会炸）。 */
function makeData(over: Partial<AppData> = {}): AppData {
  return {
    systemInfo: null,
    engine: ENGINE_INFO,
    stats: null,
    projects: [{ id: 'p1', name: '测试工程' }] as AppData['projects'],
    datasets: [],
    reports: [],
    templates: [makeTemplate()],
    loading: false,
    error: null,
    settings: null,
    ...over,
  }
}

/** TemplateItem 有 7 个必填字段；夹具必须给齐，否则组件读 updatedAt.slice 会炸。 */
function makeTemplate(over: Partial<TemplateItem> = {}): TemplateItem {
  return {
    id: 't1',
    name: '汇总表.xlsm',
    file: '汇总表.xlsm',
    path: 'C:/templates/汇总表.xlsm',
    size: 1024,
    updatedAt: '2026-10-01T08:00:00Z',
    exists: true,
    kind: 'summary',
    ...over,
  }
}

function makeDataset(over: Partial<Dataset> = {}): Dataset {
  return {
    id: 'd1',
    projectId: 'p1',
    name: '现场数据.xlsx',
    sizeMb: 0.1,
    points: 12,
    period: '2026-10',
    missingColumns: 0,
    unmatchedPoints: 0,
    overLimit: 0,
    status: 'pending',
    createdAt: '2026-10-01T00:00:00Z',
    ...over,
  }
}

function makeValidation(over: Partial<ValidationResult> = {}): ValidationResult {
  return {
    datasetId: 'd1',
    checkedAt: '2026-10-01T10:00:00Z',
    ok: true,
    status: 'ok',
    checks: [
      { key: 'columns', label: '必填列', status: 'ok', detail: '识别到日期/测点/数值三列' },
    ],
    anomalies: [],
    ...over,
  }
}

/** 组件的其余 props 与被测点无关，统一在此造，避免每条用例重复。 */
const props = {
  onGenerate: vi.fn(),
  onGenerateMany: vi.fn(),
  onChanged: vi.fn(),
  onNavigate: vi.fn(),
  setActionBar: vi.fn(),
}

function renderImport(data: AppData) {
  return renderWithProviders(<ImportData data={data} {...props} />)
}

// 显式清理：screen 查的是整个 document，若上一条用例的 DOM 残留下来，
// 本条的"不该出现"断言就会被上一条污染 —— 这类串味极难排查。
// RTL 的 auto-cleanup 依赖 globals.autoCleanup，在本配置下不生效，故手写。
afterEach(() => {
  cleanup()
})

beforeEach(() => {
  vi.clearAllMocks()
  // clearAllMocks 会清掉 mockResolvedValue 的实现，故每次重建默认行为。
  // templates：ImportData 挂载即拉日报表清单
  mocked.templates.mockResolvedValue({ items: [], scannedDirs: [], excluded: [] })
  // settings / patchSettings：ThemeProvider 挂载即用；抛错会让整页白屏
  mocked.settings.mockResolvedValue({ theme: 'light' } as never)
  mocked.patchSettings.mockResolvedValue({} as never)
  mocked.openFolder.mockResolvedValue({ opened: 'C:/logs' } as never)
})

// --------------------------------------------------------------------------- //
// 正例：全部通过
// --------------------------------------------------------------------------- //
describe('ImportData · 上传入口口径', () => {
  it('文件选择只接受 .xlsm/.xlsx，并提示旧版 .xls 先另存（与后端 ALLOWED_EXT 一致）', () => {
    const { container } = renderImport(makeData())
    const input = container.querySelector('input[type=file]') as HTMLInputElement
    expect(input.getAttribute('accept')).toBe('.xlsm,.xlsx')
    expect(screen.getByText(/旧版 \.xls 请先另存为 \.xlsx/)).toBeTruthy()
    expect(screen.queryByText(/选择 \.xlsm \/ \.xlsx \/ \.xls 文件/)).toBeNull()
  })
})

describe('ImportData · 数据校验正例', () => {
  it('全部检查通过时给出「全部通过」回执，且不出现错误色', async () => {
    mocked.validateDataset.mockResolvedValue(makeValidation())
    const user = userEvent.setup()
    renderImport(makeData({ datasets: [makeDataset()] }))

    await user.click(screen.getByRole('button', { name: /^校验：/ }))

    await waitFor(() => expectToast('校验通过：1 项检查全部通过'))
    // 反例锚点：通过时不得说"未通过"（改坏 fails 分支时这里会红）
    expectNoToast('校验未通过')
  })

  it('有告警但无失败时，明确说明「不阻断生成」', async () => {
    mocked.validateDataset.mockResolvedValue(
      makeValidation({
        ok: true,
        checks: [
          { key: 'columns', label: '必填列', status: 'ok', detail: 'ok' },
          { key: 'threshold', label: '阈值', status: 'warn', detail: '2 条接近限值' },
          { key: 'points', label: '测点', status: 'warn', detail: '1 个未登记测点' },
        ],
      }),
    )
    const user = userEvent.setup()
    renderImport(makeData({ datasets: [makeDataset()] }))

    await user.click(screen.getByRole('button', { name: /^校验：/ }))

    await waitFor(() => expectToast('2 项告警（不阻断生成）'))
    // 关键不变量：告警不得被说成"未通过"（历史缺陷：两者混称"异常"与面板绿色打架）
    expectNoToast('校验未通过')
  })

  it('「生成报表」入口只对已校验批次开放', async () => {
    // 入口判据是**批次状态**（d.status，由后端在校验成功后落库），
    // 不是本次校验的返回值 —— 组件读的是 props 里的 datasets。
    // 因此本用例构造两种 props 状态，不靠点击后的重渲染（那需要父组件刷新列表）。
    const { unmount } = renderImport(
      makeData({ datasets: [makeDataset({ status: 'pending' })] }),
    )
    // 反例锚点：pending 不得有生成入口
    expect(screen.queryByRole('button', { name: /^生成报表：/ })).toBeNull()
    // 校验动作仍可发起（不被"未通过"误伤）
    expect(screen.getByRole('button', { name: /^校验：/ })).toBeTruthy()
    unmount()

    renderImport(makeData({ datasets: [makeDataset({ status: 'validated' })] }))
    await waitFor(() => {
      expect(screen.getByRole('button', { name: /^生成报表：/ })).toBeTruthy()
    })
  })
})

// --------------------------------------------------------------------------- //
// 反例：未通过
// --------------------------------------------------------------------------- //
describe('ImportData · 数据校验反例', () => {
  it('存在失败项时给出「校验未通过」并计入失败数', async () => {
    mocked.validateDataset.mockResolvedValue(
      makeValidation({
        ok: false,
        checks: [
          { key: 'columns', label: '必填列', status: 'fail', detail: '缺日期列' },
          { key: 'rows', label: '行数', status: 'fail', detail: '0 条记录' },
        ],
      }),
    )
    const user = userEvent.setup()
    renderImport(makeData({ datasets: [makeDataset()] }))

    await user.click(screen.getByRole('button', { name: /^校验：/ }))

    await waitFor(() => expectToast('校验未通过：2 项未通过'))
    expectNoToast('全部通过')
  })

  it('失败与告警同时存在时，两个数字分别报（不混称）', async () => {
    mocked.validateDataset.mockResolvedValue(
      makeValidation({
        ok: false,
        checks: [
          { key: 'columns', label: '必填列', status: 'fail', detail: '缺列' },
          { key: 'threshold', label: '阈值', status: 'warn', detail: '接近限值' },
        ],
      }),
    )
    const user = userEvent.setup()
    renderImport(makeData({ datasets: [makeDataset()] }))

    await user.click(screen.getByRole('button', { name: /^校验：/ }))

    await waitFor(() => expectToast('校验未通过：1 项未通过 · 另有 1 项告警'))
    // 关键不变量：失败数与告警数必须**分别**报出来。
    // 历史缺陷是把两者混称为「异常」，与面板绿色「全部通过」打架。
    // 故反例锚点：不得出现混称文案里的"项异常"。
    expectNoToast('项异常')
    // 且告警数必须真的被数出来（不是被漏掉）
    expectToast('另有 1 项告警')
  })

  it('校验接口抛错时如实报错，不得静默（不假装通过）', async () => {
    mocked.validateDataset.mockRejectedValue(new Error('后端不可达'))
    const user = userEvent.setup()
    renderImport(makeData({ datasets: [makeDataset()] }))

    await user.click(screen.getByRole('button', { name: /^校验：/ }))

    await waitFor(() => expectToast('后端不可达'))
    expectNoToast('校验通过')
  })

  it('校验未通过的批次不得出现「生成报表」入口', async () => {
    // ⚠ 判据说明：组件的失败计数是 `checks.filter(c => c.status === 'fail').length`，
    // **不看** `result.ok`。故反例夹具必须带 status='fail' 的 check；
    // 只把 ok 设成 false 而 checks 为空，组件（正确地）会认为"没有失败项"。
    // 这条差异本身也是契约的一部分：后端若只改 ok 不改 checks，界面就会误报通过。
    mocked.validateDataset.mockResolvedValue(
      makeValidation({
        ok: false,
        checks: [{ key: 'columns', label: '必填列', status: 'fail', detail: '缺日期列' }],
      }),
    )
    const user = userEvent.setup()
    // 批次仍是 pending（后端未落库为 validated）→ 不得给出生成入口
    renderImport(makeData({ datasets: [makeDataset({ status: 'pending' })] }))

    await user.click(screen.getByRole('button', { name: /^校验：/ }))
    await waitFor(() => expectToast('校验未通过'))
    // 关键不变量：失败批次绝不能被引导去生成报表（会产出一份错数据）
    expect(screen.queryByRole('button', { name: /^生成报表：/ })).toBeNull()
  })

  it('ok=false 但无 fail 检查项时：显式提示数据不一致，**不得**显示「全部通过」', async () => {
    // 【2026-10-06 由"现状记录"升级为回归守卫】主理人拍板采信 result.ok。
    // 依据：项目红线「宁可吵闹不可错数」—— 后端判未通过却无 fail 项时，
    // 原实现因 fails=0 而走 else 分支报「全部通过」，那是**谎报**。
    // 用户据此认为数据没问题而继续下一批，等真出问题才发现。
    mocked.validateDataset.mockResolvedValue(
      makeValidation({ ok: false, checks: [], status: 'weird' }),
    )
    const user = userEvent.setup()
    renderImport(makeData({ datasets: [makeDataset({ status: 'pending' })] }))

    await user.click(screen.getByRole('button', { name: /^校验：/ }))

    // 关键不变量 1：必须显式提示，而不是沉默放过
    await waitFor(() =>
      expectToast('后端判定未通过，但没有具体失败项，请检查数据一致性'),
    )
    // 关键不变量 2（反例锚点）：绝不能出现「全部通过」
    expectNoToast('全部通过')
    expectNoToast('校验通过')
  })

  it('ok=true 但 checks 里有 fail 项：按具体项数报「未通过」（不被 ok 带偏）', async () => {
    // 反向边界：采信 ok **不等于**"ok 说了算"。若后端 ok 与 checks 自相矛盾
    // （ok=true 却有 fail 项），仍须按 fail 项数报未通过 —— 否则用户会拿到
    // 「全部通过」却看见一排红色检查项，比原来的谎报更费解。
    mocked.validateDataset.mockResolvedValue(
      makeValidation({
        ok: true,
        checks: [{ key: 'columns', label: '必填列', status: 'fail', detail: '缺日期列' }],
      }),
    )
    const user = userEvent.setup()
    renderImport(makeData({ datasets: [makeDataset({ status: 'pending' })] }))

    await user.click(screen.getByRole('button', { name: /^校验：/ }))
    await waitFor(() => expectToast('校验未通过：1 项未通过'))
    expectNoToast('全部通过')
  })

  it('面板与 toast 对同一结果的口径一致（不再互相打架）', async () => {
    // ValidationPanel（components/blocks.tsx）本来就以 result.ok 决定绿/红 Chip。
    // 修复前：ok=false/无 fail 时面板红着说「0 项阻断」、toast 绿着说「全部通过」
    // —— 同屏自相矛盾。修复后两者同为红色。
    mocked.validateDataset.mockResolvedValue(
      makeValidation({ ok: false, checks: [], status: 'weird' }),
    )
    const user = userEvent.setup()
    renderImport(makeData({ datasets: [makeDataset({ status: 'pending' })] }))

    await user.click(screen.getByRole('button', { name: /^校验：/ }))
    await waitFor(() => expectToast('后端判定未通过'))

    // 面板必须显示红色 Chip（而非绿色「全部通过」），且措辞自洽
    expect(screen.queryByText('全部通过')).toBeNull()
    // 【2026-10-06 文案修正】无 fail 项时不再显示「0 项阻断」——
    // 那个措辞在确实没有阻断项时自相矛盾（"0 项阻断"到底是坏了还是没坏？）。
    expect(screen.getByText('后端判定未通过')).toBeTruthy()
    expect(screen.queryByText(/项阻断/)).toBeNull()
  })

  it('有 warn 但无 fail 时：面板说「通过 · N 项告警」，不得把告警说成阻断', async () => {
    // 【2026-10-06 实测发现的第二个缺陷】ValidationPanel 原用
    // `{result.anomalies.length} 项阻断` 措辞，而 backend/validator.py L130 是
    // `[c for c in checks if c["status"] != "ok"]` —— **warn 也进 anomalies**。
    // 于是"3 项告警 + 0 项失败"会显示「3 项阻断」，把告警说成阻断：
    // 用户以为生成不了，实际只是需要复核。比原「0 项阻断」更误导。
    // 本用例钉住：warn 走黄色 Chip 且措辞含「告警」而非「阻断」。
    mocked.validateDataset.mockResolvedValue(
      makeValidation({
        ok: true,
        checks: [
          { key: 'columns', label: '必填列', status: 'ok', detail: 'ok' },
          { key: 'threshold', label: '阈值', status: 'warn', detail: '接近限值' },
          { key: 'points', label: '测点', status: 'warn', detail: '未登记测点' },
        ],
      }),
    )
    const user = userEvent.setup()
    renderImport(makeData({ datasets: [makeDataset({ status: 'pending' })] }))

    await user.click(screen.getByRole('button', { name: /^校验：/ }))
    await waitFor(() => expectToast('2 项告警（不阻断生成）'))

    // 关键不变量：面板措辞必须是"告警"而非"阻断"。
    // 用 getAllByText：toast 与 Chip 都会显示「2 项告警」，两处都该在。
    expect(screen.getAllByText(/2 项告警/).length).toBeGreaterThan(0)
    expect(screen.queryByText(/项阻断/)).toBeNull()
  })

  it('有 fail 项时：面板报具体项数（与 toast 的项数一致）', async () => {
    mocked.validateDataset.mockResolvedValue(
      makeValidation({
        ok: false,
        checks: [
          { key: 'columns', label: '必填列', status: 'fail', detail: '缺日期列' },
          { key: 'rows', label: '行数', status: 'fail', detail: '0 条记录' },
        ],
      }),
    )
    const user = userEvent.setup()
    renderImport(makeData({ datasets: [makeDataset({ status: 'pending' })] }))

    await user.click(screen.getByRole('button', { name: /^校验：/ }))
    await waitFor(() => expectToast('校验未通过：2 项未通过'))

    // 面板与 toast 的项数必须一致（都取 fail 项数）
    expect(screen.getAllByText(/2 项/).length).toBeGreaterThan(0)
  })
})

// --------------------------------------------------------------------------- //
// 列映射：现场列名不一致时的自救通道
// --------------------------------------------------------------------------- //
describe('ImportData · 列映射（P1-5）', () => {
  const failedDs = () =>
    makeDataset({
      status: 'failed',
      headers: ['观测日期', '测点编号', '读数'],
      suggestedMap: { date: '观测日期', point: '测点编号' },
      columnMap: {},
    })

  it('仅在「失败且检测到表头」时提供列映射入口', () => {
    // 正例：failed + 有表头 → 有入口
    const { unmount } = renderImport(makeData({ datasets: [failedDs()] }))
    expect(screen.getByRole('button', { name: /^列映射：/ })).toBeTruthy()
    unmount()

    // 反例①：pending（未必是列名问题）→ 不给入口，避免用户被引去改映射
    const r2 = renderImport(makeData({ datasets: [makeDataset({ status: 'pending', headers: ['a'] })] }))
    expect(r2.container.querySelector('button') &&
      screen.queryByRole('button', { name: /^列映射：/ })).toBeNull()
    r2.unmount()

    // 反例②：failed 但没检测到表头 → 没东西可指认，不给入口
    const r3 = renderImport(
      makeData({ datasets: [makeDataset({ status: 'failed', headers: [] })] }),
    )
    expect(screen.queryByRole('button', { name: /^列映射：/ })).toBeNull()
    r3.unmount()
  })

  it('打开映射对话框时按「已存映射 > 建议映射」预填', async () => {
    const user = userEvent.setup()
    renderImport(
      makeData({
        datasets: [
          makeDataset({
            status: 'failed',
            headers: ['观测日期', '测点编号', '读数'],
            // 已有 columnMap 的项应压过 suggestedMap
            columnMap: { date: '观测日期' },
            suggestedMap: { date: '其它日期列', point: '测点编号' },
          }),
        ],
      }),
    )

    await user.click(screen.getByRole('button', { name: /^列映射：/ }))

    const dialog = await screen.findByRole('dialog')
    // 三个字段是 <select>（不是 input），故按 combobox 取 value。
    // 优先级的关键：columnMap 已存的「观测日期」必须压过 suggestedMap 的「其它日期列」；
    // 未存的项才回落到建议值。
    const dateSel = within(dialog).getByRole('combobox', { name: '日期列' }) as HTMLSelectElement
    const pointSel = within(dialog).getByRole('combobox', { name: '测点编号列' }) as HTMLSelectElement
    const valueSel = within(dialog).getByRole('combobox', { name: '本次累计值列' }) as HTMLSelectElement

    expect(dateSel.value).toBe('观测日期')       // columnMap 优先
    expect(pointSel.value).toBe('测点编号')      // 回落到 suggestedMap
    expect(valueSel.value).toBe('')              // 两处都没有 → 留空按"缺失"处理
    // 反例锚点：suggestedMap 的 date（其它日期列）不得被选中
    expect(dateSel.value).not.toBe('其它日期列')
  })

  it('按映射重新解析成功后回显统计并关闭对话框', async () => {
    const user = userEvent.setup()
    mocked.remapDataset.mockResolvedValue({
      dataset: makeDataset({ points: 30, missingColumns: 1, overLimit: 2 }),
      parse: { notes: [] },
    })
    renderImport(makeData({ datasets: [failedDs()] }))

    await user.click(screen.getByRole('button', { name: /^列映射：/ }))
    const dialog = await screen.findByRole('dialog')
    await user.click(within(dialog).getByRole('button', { name: '按映射重新解析' }))

    await waitFor(() => expectToast('已按映射重新解析：30 条记录 · 1 列缺失 · 2 条超限'))
    // 统计来自后端返回，不得由前端自己编
    expect(mocked.remapDataset).toHaveBeenCalledWith('d1', expect.objectContaining({
      date: '观测日期', point: '测点编号',
    }))
  })

  it('重新解析失败时如实报错，对话框保持打开（不吞错误）', async () => {
    const user = userEvent.setup()
    mocked.remapDataset.mockRejectedValue(new Error('列名仍无法识别'))
    renderImport(makeData({ datasets: [failedDs()] }))

    await user.click(screen.getByRole('button', { name: /^列映射：/ }))
    const dialog = await screen.findByRole('dialog')
    await user.click(within(dialog).getByRole('button', { name: '按映射重新解析' }))

    await waitFor(() => expectToast('重新解析失败：列名仍无法识别'))
    // 反例锚点：失败后对话框不该消失（否则用户填的映射白填）
    expect(screen.getByRole('dialog')).toBeTruthy()
  })
})

// --------------------------------------------------------------------------- //
// 模板自动选中：改坏时会让 COM 模式误报「未选模板」
// --------------------------------------------------------------------------- //
describe('ImportData · 模板自动选中', () => {
  it('首帧 templates 为空、随后到达时，必须补上默认选中', async () => {
    // 组件注释记录过的真实缺陷：useState 初值只算一次，
    // 数据异步到达后不补 → 下拉永远停在「（未选择）」。
    // 首帧 templates 为空（真实启动时序：App 异步拉数据，首帧必然是空）
    const { rerender } = renderImport(makeData({ datasets: [], templates: [] }))

    // rerender 必须**整棵树一起**重渲染：只换 ImportData 会把外层 Provider 拆掉，
    // 于是 useToast/useTheme 找不到上下文 —— 那是测试写法错了，不是组件缺陷。
    const later = makeData({
      datasets: [],
      templates: [makeTemplate()],
    })
    rerenderWithProviders(rerender, <ImportData {...props} data={later} />)

    await waitFor(() => {
      // 选中项应体现为「非未选择」：用生成按钮可点来间接观察
      // （COM 模式下未选模板会禁用生成，见下一条）
      expect(screen.getAllByRole('combobox').length).toBeGreaterThan(0)
    })
    // 直接断言下拉里出现了该模板名
    await waitFor(() => {
      expect(screen.getAllByText(/汇总表\.xlsm/).length).toBeGreaterThan(0)
    })
  })
})

// --------------------------------------------------------------------------- //
// 参数保存：卸载前必须补发最后一次编辑（S8 · 2026-10-15）
//
// 缺陷形态：PATCH 去抖 400ms（trailing），而卸载 cleanup 只是 `clearTimeout`。
// 用户改完 400ms 内就离开页面 → 那次 PATCH 永不发出，本地镜像随组件销毁，
// 界面显示的值与落库值就此分叉，且**无任何提示**（静默丢数据）。
//
// 断言口径：PATCH 是否真的发出去了（用户可见后果 = 值有没有落库），
// 不断言定时器 / 内部 state —— 换任何一种去抖实现，只要卸载前不补发就红。
//
// 为什么用真定时器而不是 vi.useFakeTimers：userEvent 与假定时器组合在本档会
// 直接挂死（实测 5s 超时）。而真定时器下这三条用例**不会 flaky-red**：核心那条
// 无论 400ms 内还是恰好越过窗口，PATCH 都必然带着新值发出（只是判定来源不同）。
// ⚠ **2026-11-16 §339 更正**：上面那句「不会 flaky-red」被 CI 实测**否证**了 ——
// run 2859 的「去抖窗口正常到期后再卸载」报 `expected 1, got 2`，本机单跑三次全绿。
// 追下去不是测试问题而是产品竞态（详见下面第四条用例的说明），修在
// `ImportData.tsx::save`（提交即清 dirty）+ cleanup。**结论要写准**：
// 真定时器本身不保证不 flaky，能保证的是「断言的是用户可见后果」。
// --------------------------------------------------------------------------- //
const MACRO_LABEL = '执行宏名'

describe('ImportData · 参数保存（卸载补发，S8）', () => {
  it('改完 400ms 内立刻卸载，最后一次编辑仍要 PATCH 出去', async () => {
    const user = userEvent.setup()
    const view = renderImport(makeData())
    // ThemeProvider 挂载也会打 patchSettings，先清掉，只看"编辑引发的那次"
    mocked.patchSettings.mockClear()

    const input = screen.getByLabelText(MACRO_LABEL) as HTMLInputElement
    await user.clear(input)
    await user.type(input, 'MACRO_X')

    // ⚠ 必须把 unmount 包进 `act` 并冲掉微任务：卸载补发是**异步**的，
    // 若让 promise 在用例结束后才 resolve，那次 state 更新会落在 act 之外 →
    // React 打出 "not wrapped in act(...)"，且 vitest 记一条 unhandled error。
    // 实测不加这层包裹时约 1/4 概率复现（本轮曾抓到），属必须消除的 flaky 源。
    await act(async () => {
      view.unmount()                      // 立刻"离开页面"
      await Promise.resolve()
      await Promise.resolve()
    })

    // 断言"用户敲进去的字样出现在 PATCH 载荷里"，而不是逐字符相等：
    // `normalizeRunParams` 会给宏名补前缀（实测 MACRO_X → 一键合并执行MACRO_X），
    // 锁死归一后的全文会把用例和归一规则焊死；真正的性质是**这次编辑没丢**。
    const sent = mocked.patchSettings.mock.calls.at(-1)?.[0] as
      | { runParams?: { macro?: string } }
      | undefined
    expect(sent?.runParams?.macro).toContain('MACRO_X')
  })

  it('没有未落库的编辑时，卸载不得发出多余的 PATCH', async () => {
    // 反例锚点：若把修复做成一坨"卸载就无条件补发"，本条立刻红。
    const view = renderImport(makeData())
    mocked.patchSettings.mockClear()

    view.unmount()                        // 什么都不改就走
    await new Promise((r) => setTimeout(r, 600))   // 把去抖窗口完整走完

    expect(mocked.patchSettings).not.toHaveBeenCalled()
  })

  it('去抖窗口正常到期后再卸载，不得重复发第二次', async () => {
    const user = userEvent.setup()
    const view = renderImport(makeData())
    mocked.patchSettings.mockClear()

    const input = screen.getByLabelText(MACRO_LABEL) as HTMLInputElement
    await user.clear(input)
    await user.type(input, 'MACRO_Y')
    await new Promise((r) => setTimeout(r, 600))   // 去抖到期 → 已落库
    expect(mocked.patchSettings).toHaveBeenCalledTimes(1)

    view.unmount()                        // 此刻已干净，不该再补发
    await new Promise((r) => setTimeout(r, 600))

    expect(mocked.patchSettings).toHaveBeenCalledTimes(1)
  })

  // §339：上面那条用例在 CI（run 2859 · gate-frontend）上真红过一次
  // （expected 1, got 2），本机单跑三次全绿 ⇒ 时序敏感。追下去发现**不是测试问题，
  // 是产品代码的竞态**，两个后果：
  //   ① 补发重复：PATCH 已发出但 promise 未 resolve 时卸载 ⇒ dirty 仍为真 ⇒ 补发第二次；
  //   ② **静默丢数据**：改 A → PATCH_A 在飞 → 改 B（dirty=true）→ PATCH_A 的
  //      `.finally` 把 dirty 清掉（B 未提交却被标记为已提交）→ 卸载认为干净 ⇒ 不补发
  //      ⇒ B 的编辑永久丢失且无任何提示。
  // 根因：dirty 的语义是「有未提交给后端的编辑」，而它在**请求发出后**仍保持 true、
  // 由**响应回来时**才清 ⇒ 清早了会误伤后来的编辑，清晚了会重复补发。
  // 修法：提交动作一发生就清 dirty（语义对齐），并把 `.finally` 里的清除删掉。
  it('前一次 PATCH 还没回来时又改了参数，卸载必须补发**后一次**（否则静默丢失）', async () => {
    const user = userEvent.setup()
    const view = renderImport(makeData())
    mocked.patchSettings.mockClear()

    // 让下一次 PATCH（= A 那次）一直挂着，模拟慢网络。
    // 用 `Promise<never>`：never 是任何类型的子类型 ⇒ 与 patchSettings 的返回类型兼容，
    // 同时表达「这个 promise 的 resolve 值我们不关心，只关心放行时机」。
    let resolveA: (v: never) => void = () => {}
    mocked.patchSettings.mockImplementationOnce(
      () => new Promise<never>((r) => { resolveA = r }),
    )

    const input = screen.getByLabelText(MACRO_LABEL) as HTMLInputElement
    await user.clear(input)
    await user.type(input, 'MACRO_A')
    await new Promise((r) => setTimeout(r, 600))   // A 的 PATCH 已发出并挂着
    expect(mocked.patchSettings).toHaveBeenCalledTimes(1)

    // B：A 的响应还没回来就开始改
    await user.clear(input)
    await user.type(input, 'MACRO_B')
    // 让 A resolve —— 修复前这里会把 B 的 dirty 一起清掉
    await act(async () => {
      resolveA(undefined as never)
      await Promise.resolve()
      await Promise.resolve()
    })

    await act(async () => {
      view.unmount()
      await Promise.resolve()
      await Promise.resolve()
    })
    await new Promise((r) => setTimeout(r, 150))

    const sent = mocked.patchSettings.mock.calls.map(
      (c) => (c[0] as { runParams?: { macro?: string } }).runParams?.macro ?? '',
    )
    expect(
      sent.some((m) => m.includes('MACRO_B')),
      `B 的编辑被静默丢弃了（实际发出 ${sent.length} 次：${JSON.stringify(sent)}）`,
    ).toBe(true)
  })
})

// --------------------------------------------------------------------------- //
// 配置卡折叠语义（G9 收尾：配置卡抽为 components/ConfigPanel 后的回归守卫）
//
// 拆分中**唯一**改变的是「折叠状态归谁持有」：原先在页面（configOpen），
// 现下沉到 ConfigPanel。语义必须逐条保持：
//   ① 没手动点过时，展开与否跟随「是否有批次」（有批次则收起，突出上传区）；
//   ② 手动点过之后，批次再变也不得把用户的选择改回去。
// 若把实现写成 `useState(defaultOpen)`（初值只算一次），① 会失效（用例 3 判红，已实测）；
// 若写成受控于 defaultOpen（手动点了也被覆盖），② 会失效（用例 4 判红，已实测）。
// 两条缺一条即为恒真守卫。
// --------------------------------------------------------------------------- //
describe('ImportData · 配置卡折叠语义（ConfigPanel）', () => {
  const header = () => screen.getByRole('button', { name: /汇总表配置与报表生成参数/ })

  it('无批次时默认展开（首用必须先配参数）', () => {
    renderImport(makeData({ datasets: [] }))
    expect(screen.getByLabelText(MACRO_LABEL)).toBeTruthy()
  })

  it('有批次时默认收起（突出上传区）', () => {
    renderImport(makeData({ datasets: [makeDataset()] }))
    expect(screen.queryByLabelText(MACRO_LABEL)).toBeNull()
  })

  it('由「无批次」变为「有批次」：未手动点过则自动收起', async () => {
    const { rerender } = renderImport(makeData({ datasets: [] }))
    expect(screen.getByLabelText(MACRO_LABEL)).toBeTruthy()

    rerenderWithProviders(
      rerender,
      <ImportData {...props} data={makeData({ datasets: [makeDataset()] })} />,
    )
    await waitFor(() => expect(screen.queryByLabelText(MACRO_LABEL)).toBeNull())
  })

  it('手动展开后，批次数再变也不得把用户的选择改回去', async () => {
    const user = userEvent.setup()
    const { rerender } = renderImport(makeData({ datasets: [makeDataset()] }))
    expect(screen.queryByLabelText(MACRO_LABEL)).toBeNull()

    await user.click(header())
    expect(screen.getByLabelText(MACRO_LABEL)).toBeTruthy()

    rerenderWithProviders(
      rerender,
      <ImportData
        {...props}
        data={makeData({ datasets: [makeDataset(), makeDataset({ id: 'd2' })] })}
      />,
    )
    expect(screen.getByLabelText(MACRO_LABEL)).toBeTruthy()
  })

  // 【§336d · D】折叠头的**结构**：窄屏必须能变成「标题独占一行 / 摘要+展开在下一行」。
  // 为什么这条值得钉：原写法把「标题 + 摘要 + 展开」塞进同一条 `justify-between` 横排，
  // 窄屏（390px）可用宽 338px、标题本身 264px ⇒ 末字「数」单独成行（实测证据
  // `logs/narrow-evidence/before/import.narrow.png`）。而**单测环境是 jsdom、不做排版**，
  // 判不了"看起来孤不孤"——只能钉**结构前提**（三点，各自对应一种失败写法）：
  //   ① 外层 `.section-head` 窄屏是 `flex-col`（不是单行横排）⇒ 标题能吃到整行；
  //   ② 展开控件与摘要**同处第二行那个容器**（不是 h2 内部，也不掉到第三行）；
  //   ③ 宽屏（md:）回到单行（`md:flex-row`）⇒ 宽屏版式与其它卡片一致。
  // 结构不成立 ⇒ 排版必然回到两种事故之一（孤字 / 展开飞走），这条会红。
  it('⚠ 折叠头：窄屏标题独占一行、摘要与展开同处第二行、宽屏回单行', () => {
    renderImport(makeData({ datasets: [] }))
    const h2 = header().querySelector('h2')
    expect(h2?.textContent).toContain('汇总表配置与报表生成参数')
    const head = h2?.parentElement as HTMLElement
    expect(head.className).toContain('section-head')
    expect(head.className).toContain('flex-col')
    expect(head.className).toContain('md:flex-row')

    // ② 第二行容器：同时含摘要（模板名）与展开控件
    const second = Array.from(head.children).find((n) => n !== h2) as HTMLElement
    expect(second).toBeTruthy()
    expect(second.textContent).toContain('期')
    expect(second.textContent).toMatch(/展开|收起/)
    expect(second.className).toContain('justify-between')   // 两端对齐：摘要左、展开右
    expect(second.className).toContain('items-start')       // 摘要折两行时展开不悬在中间
    expect(second.className).toContain('md:items-center')   // 宽屏回单行时恢复居中
    // 反例锚点：展开控件不许再挂在 h2 里
    expect(h2?.textContent).not.toMatch(/展开|收起/)
  })
})

// --------------------------------------------------------------------------- //
// 上传与批次操作（2026-10-17 L2 补测）
//
// 覆盖率扫描发现这是该页**最大的空白**：handleFiles / validateAll / doDelete /
// openTemplateDir / seedSample 五个函数一个都没被触发（funcs 22%）。而它们恰恰是
// 导入页的主操作链 —— "传文件 → 自动校验 → 看台账 → 删掉传错的"。
// 空白能存活这么久，是因为页面测试都在测"校验结果怎么措辞"，而没人测"文件怎么进来"。
// --------------------------------------------------------------------------- //
describe('ImportData · 上传与批次操作', () => {
  const fileInput = (c: HTMLElement) => c.querySelector('input[type="file"]') as HTMLInputElement

  function pickFile(el: HTMLInputElement, name = '现场数据.xlsx') {
    const f = new File(['x'], name, { type: 'application/vnd.ms-excel' })
    fireEvent.change(el, { target: { files: [f] } })
  }

  it('上传成功：被拒文件如实列出原因，并自动接着校验第一份', async () => {
    mocked.uploadDatasets.mockResolvedValue({
      items: [{ ...makeDataset(), parse: { notes: ['列「位移」匹配到 12 个测点'] } }],
      skipped: [{ name: '坏文件.xls', reason: '不是有效的工作簿' }],
    } as never)
    mocked.validateDataset.mockResolvedValue(makeValidation() as never)

    const { container } = renderImport(makeData())
    pickFile(fileInput(container))

    await waitFor(() => expect(mocked.uploadDatasets).toHaveBeenCalledTimes(1))
    // 被拒的文件必须带原因（不是静默丢弃），与后端 res.skipped 一一对应
    await waitFor(() => expect(screen.getByText(/坏文件\.xls：不是有效的工作簿/)).toBeTruthy())
    // 解析备注逐条透出
    expect(screen.getByText(/列「位移」匹配到 12 个测点/)).toBeTruthy()
    // 「上传 → 校验」串成一条线：上传成功后自动校验第一份
    await waitFor(() => expect(mocked.validateDataset).toHaveBeenCalledWith('d1', 't1'))
  })

  it('上传失败：如实报错，不得静默（界面不能停在"没反应"）', async () => {
    mocked.uploadDatasets.mockRejectedValue(new Error('后端 500：磁盘写满') as never)
    const { container } = renderImport(makeData())
    pickFile(fileInput(container))

    await waitFor(() => expect(mocked.uploadDatasets).toHaveBeenCalled())
    await waitFor(() => expect(toastTexts().join(' / ')).toContain('后端 500：磁盘写满'))
  })

  it('删除批次：必须先确认，确认后进入 5 秒撤销窗口（不再当场不可逆）', async () => {
    mocked.batchDeleteDatasets.mockResolvedValue({
      token: 'tok-1', ids: ['d1'], kind: 'dataset', delayMs: 5000,
      executeAt: 0, remainingMs: 5000, skipped: [],
    } as never)
    renderImport(makeData({ datasets: [makeDataset({ name: '传错的.xlsx' })] }))

    fireEvent.click(await screen.findByRole('button', { name: /^删除：/ }))
    // 确认框出现；此刻页面里有两个「删除」（行内 + 确认键），取最后一个 = 确认键
    await waitFor(() => expect(screen.getByText('删除这个数据批次？')).toBeTruthy())
    expect(mocked.batchDeleteDatasets).not.toHaveBeenCalled()

    // §233：行内「删除」的名字带批次名，确认框里那个仍是纯「删除」 ⇒ 按 dialog 取，别再靠"最后一个"
    const dialog = await screen.findByRole('dialog')
    fireEvent.click(within(dialog).getByRole('button', { name: '删除' }))

    await waitFor(() => expect(mocked.batchDeleteDatasets).toHaveBeenCalledWith(['d1'], 5000))
    await waitFor(() => expect(toastTexts().join(' / ')).toContain('已删除 1 个批次'))
    expect(toastTexts().join(' / ')).toContain('5 秒内可撤销')
    // 窗口内行已被乐观隐藏（即时反馈），但「撤销」按钮必须还在
    expect(screen.queryByText('传错的.xlsx')).toBeNull()
    expect(screen.getByRole('button', { name: '撤销' })).toBeTruthy()
  })

  it('生成示例数据：无现场数据也能分钟级跑通（生成 → 校验一条线）', async () => {
    mocked.createSampleDataset.mockResolvedValue(
      { ...makeDataset({ id: 'dx', name: '示例数据', points: 120, overLimit: 3 }) } as never)
    mocked.validateDataset.mockResolvedValue(makeValidation({ datasetId: 'dx' }) as never)

    renderImport(makeData())
    fireEvent.click(await screen.findByRole('button', { name: /生成示例数据/ }))

    await waitFor(() => expect(mocked.createSampleDataset).toHaveBeenCalledTimes(1))
    await waitFor(() => expect(toastTexts().join(' / ')).toContain('已生成示例数据「示例数据」：120 条记录 · 3 条超限'))
    expect(mocked.validateDataset).toHaveBeenCalledWith('dx', 't1')
  })

  it('无模板时给「打开模板目录」的显性入口（不把首用引导藏在下拉小字里）', async () => {
    renderImport(makeData({ templates: [] }))
    fireEvent.click(await screen.findByRole('button', { name: /打开模板目录/ }))

    await waitFor(() => expect(mocked.openFolder).toHaveBeenCalledWith('templateDir'))
  })
})

// --------------------------------------------------------------------------- //
// W2-2 · 批量操作 + 撤销窗口
//
// 守两件事：
//   ① 多选是**真实选择**（批量删除只删选中的，不是"整个列表"）；
//   ② 撤销窗口不是装饰：撤销失败（410）必须如实刷新，绝不假装恢复成功。
// --------------------------------------------------------------------------- //
describe('ImportData · W2-2 多选批次 + 撤销窗口', () => {
  const dsA = makeDataset({ id: 'd1', name: '已校验甲.xlsx', status: 'validated' })
  const dsB = makeDataset({ id: 'd2', name: '已校验乙.xlsx', status: 'validated' })
  const dsC = makeDataset({ id: 'd3', name: '待校验丙.xlsx', status: 'pending' })

  const pick = (name: string) =>
    fireEvent.click(screen.getByRole('checkbox', { name: `选择批次 ${name}` }))

  function deleteResult(ids: string[], token = 'tok-x') {
    return {
      token, ids, kind: 'dataset', delayMs: 5000,
      executeAt: 0, remainingMs: 5000, skipped: [],
    } as never
  }

  it('多选 → 批量删除：确认后排程两条，窗口内可整批撤销并恢复行', async () => {
    mocked.batchDeleteDatasets.mockResolvedValue(deleteResult(['d1', 'd2'], 'tok-2'))
    mocked.cancelBatchDelete.mockResolvedValue(
      { cancelled: true, token: 'tok-2', ids: ['d1', 'd2'] } as never)
    renderImport(makeData({ datasets: [dsA, dsB, dsC] }))

    fireEvent.click(screen.getByRole('button', { name: '多选' }))
    pick('已校验甲.xlsx')
    pick('已校验乙.xlsx')
    fireEvent.click(screen.getByRole('button', { name: '批量删除（2）' }))
    await waitFor(() => expect(screen.getByText('删除选中的 2 个数据批次？')).toBeTruthy())
    fireEvent.click(screen.getByRole('button', { name: '删除 2 个批次' }))

    // 契约只承诺"这批 id"，不承诺顺序（列表按 createdAt 排序，选择顺序≠列表顺序）
    await waitFor(() => expect(mocked.batchDeleteDatasets).toHaveBeenCalledTimes(1))
    const [sentIds, delayMs] = mocked.batchDeleteDatasets.mock.calls[0] as [string[], number]
    expect([...sentIds].sort()).toEqual(['d1', 'd2'])
    expect(delayMs).toBe(5000)
    // 只隐藏选中的两条；未选中的必须原样还在（批量不是"清空"）
    await waitFor(() => expect(screen.queryByText('已校验甲.xlsx')).toBeNull())
    expect(screen.queryByText('已校验乙.xlsx')).toBeNull()
    expect(screen.getByText('待校验丙.xlsx')).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: '撤销' }))
    await waitFor(() => expect(mocked.cancelBatchDelete).toHaveBeenCalledWith('tok-2'))
    await waitFor(() => expect(screen.getByText('已校验甲.xlsx')).toBeTruthy())
    expect(screen.getByText('已校验乙.xlsx')).toBeTruthy()
    expect(toastTexts().join(' / ')).toContain('已撤销删除：2 个批次已恢复')
  })

  it('撤销失败（窗口已过）：如实报错并刷新，不假装恢复', async () => {
    mocked.batchDeleteDatasets.mockResolvedValue(deleteResult(['d1']))
    mocked.cancelBatchDelete.mockRejectedValue(
      new Error('撤销窗口已结束（批次已删除或 token 不存在），请刷新列表') as never)
    renderImport(makeData({ datasets: [dsA] }))

    fireEvent.click(screen.getByRole('button', { name: '多选' }))
    pick('已校验甲.xlsx')
    fireEvent.click(screen.getByRole('button', { name: '批量删除（1）' }))
    await waitFor(() => expect(screen.getByText('删除选中的 1 个数据批次？')).toBeTruthy())
    fireEvent.click(screen.getByRole('button', { name: '删除 1 个批次' }))

    fireEvent.click(await screen.findByRole('button', { name: '撤销' }))
    await waitFor(() => expect(toastTexts().join(' / ')).toContain('撤销失败'))
    expect(toastTexts().join(' / ')).toContain('撤销窗口已结束')
    expect(props.onChanged).toHaveBeenCalled()
    // 以服务端为准把行放回来 —— 不让用户面对"提示撤销失败但列表空白"
    await waitFor(() => expect(screen.getByText('已校验甲.xlsx')).toBeTruthy())
  })

  it('批量生成：只提交已校验批次，未校验的如实跳过并说明', async () => {
    renderImport(makeData({ datasets: [dsA, dsC] }))

    fireEvent.click(screen.getByRole('button', { name: '多选' }))
    pick('已校验甲.xlsx')
    pick('待校验丙.xlsx')
    // 计数只算已校验项：按钮文案必须让用户预知"只会跑 1 个"
    const generate = screen.getByRole('button', { name: '批量生成报表（1）' })
    fireEvent.click(generate)

    await waitFor(() => expect(props.onGenerateMany).toHaveBeenCalledTimes(1))
    const [items, templateId] = props.onGenerateMany.mock.calls[0] as [Dataset[], string]
    expect(items.map((d) => d.id)).toEqual(['d1'])
    expect(templateId).toBe('t1')
    expect(toastTexts().join(' / ')).toContain('已跳过 1 个未校验批次')
  })
})

// --------------------------------------------------------------------------- //
// W2-1 §4.5 · 「按步骤」向导模式
//
// 守的是"可选、不替换"：默认自由填写逐字不变；切过去才出现五步向导，
// 且吸附栏必须摘掉（否则它会诱导用户跳过当前步的门槛）。
// --------------------------------------------------------------------------- //
describe('ImportData · 向导模式开关', () => {
  it('默认自由填写；切到按步骤后出现向导，自由形态的配置与规则区不再占屏', () => {
    renderImport(makeData({ datasets: [makeDataset({ status: 'validated' })] }))

    expect(screen.queryByText('按步骤完成一次生成')).toBeNull()
    expect(screen.getByText('数据校验规则')).toBeTruthy()
    expect(screen.getByText('1 · 上传数据').className).toContain('step-current')

    fireEvent.click(screen.getByRole('tab', { name: '按步骤' }))

    expect(screen.getByText('按步骤完成一次生成')).toBeTruthy()
    expect(screen.queryByText('数据校验规则')).toBeNull()
    expect(screen.getByLabelText('导入模式')).toBeTruthy()
    expect(props.setActionBar).toHaveBeenLastCalledWith(null)
  })

  it('切回自由填写 → 旧界面与吸附栏原样恢复', () => {
    renderImport(makeData())
    fireEvent.click(screen.getByRole('tab', { name: '按步骤' }))
    fireEvent.click(screen.getByRole('tab', { name: '自由填写' }))

    expect(screen.queryByText('按步骤完成一次生成')).toBeNull()
    expect(screen.getByText('数据校验规则')).toBeTruthy()
    expect(props.setActionBar).toHaveBeenLastCalledWith(
      expect.objectContaining({ label: '选择文件并校验' }),
    )
  })
})

// --------------------------------------------------------------------------- //
// 【A-22 第一刀 · characterization】下面四个 describe 是**行为钉**，不是新功能：
// 它们钉住的是「拆分 ImportData.tsx（813 行）时最容易被静默改坏」的语义。
// 选面依据是实测覆盖率（`vitest run --coverage` 现取：stmts 90.8% ‖ branches 80.76% ‖
// **funcs 55.26%（38 个函数里 17 个从没被跑过）**）——未跑过的函数集中在三处：
//   ① 批次检索 / 状态筛选 / 与「全选」的集合关系（L418-448、L684-713）
//   ② validateAll「校验全部」整条聚合路径（L273-295，18 条语句零覆盖）
//   ③ 拖放上传与「重新扫描」两条接线（L554-577、L602）
// 断言策略沿用本文件开头那条纪律：**只断用户可见的后果**（行在不在、按钮文案、
// 禁用态、toast 原文），不读内部 state、不快照 DOM 结构。
// --------------------------------------------------------------------------- //

/** 造 N 个批次（名字带序号，便于按文件名搜索）。 */
function makeDatasets(n: number): Dataset[] {
  return Array.from({ length: n }, (_unused, i) =>
    makeDataset({ id: `d${i + 1}`, name: `批次${String.fromCharCode(65 + i)}.xlsx` }))
}

describe('ImportData · 批次检索与状态筛选（P0-3）', () => {
  it('批次不足 8 个时不出现搜索栏与状态筛选（门槛是设计，不是漏写）', () => {
    const seven = renderImport(makeData({ datasets: makeDatasets(7) }))
    expect(screen.queryByLabelText('搜索数据批次')).toBeNull()
    expect(screen.queryByRole('tablist', { name: '按状态筛选' })).toBeNull()
    seven.unmount()

    renderImport(makeData({ datasets: makeDatasets(8) }))
    expect(screen.getByLabelText('搜索数据批次')).toBeTruthy()
    expect(screen.getByRole('tablist', { name: '按状态筛选' })).toBeTruthy()
  })

  it('搜索按文件名过滤：大小写与首尾空格都不该影响命中', async () => {
    const user = userEvent.setup()
    renderImport(makeData({
      datasets: [
        makeDataset({ id: 'd1', name: 'SUMMIT-甲.xlsx' }),
        ...Array.from({ length: 8 }, (_unused, i) =>
          makeDataset({ id: `x${i}`, name: `无关${i}.xlsx` })),
      ],
    }))
    const input = screen.getByLabelText('搜索数据批次') as HTMLInputElement
    await user.type(input, '  summit  ')

    await waitFor(() => expect(screen.getByText('SUMMIT-甲.xlsx')).toBeTruthy())
    expect(screen.queryByText('无关0.xlsx')).toBeNull()
    // 输入的原始值照实回显（不做「看起来更干净」的静默 trim）
    expect(input.value).toBe('  summit  ')
  })

  it('状态筛选项由单源派生：每个在册状态一个选项，不许漏、也不许多', () => {
    renderImport(makeData({ datasets: makeDatasets(9) }))
    const tabs = within(screen.getByRole('tablist', { name: '按状态筛选' }))
      .getAllByRole('tab')
    const names = tabs.map((t) => t.textContent)
    // 少一个状态（后端加了状态而界面没跟上）或多写一份手写项 ⇒ 这条先红
    for (const s of DATASET_STATUSES) {
      expect(names).toContain(DATASET_STATUS_LABELS[s])
    }
    expect(names).toContain('全部 9')
    expect(tabs.length).toBe(DATASET_STATUSES.length + 1)
  })

  it('筛到零条时给空态，且「清除筛选」把关键词与状态一起复位', async () => {
    const user = userEvent.setup()
    renderImport(makeData({ datasets: makeDatasets(9) }))

    await user.type(screen.getByLabelText('搜索数据批次'), '一定不存在的答案')
    await waitFor(() => expect(screen.getByText('没有匹配的批次')).toBeTruthy())
    // 空态必须给出口，而不是让用户对着空白列表猜
    expect(screen.getByText(/换个关键词，或把状态筛选切回/)).toBeTruthy()

    await user.click(screen.getByRole('button', { name: '清除筛选' }))
    await waitFor(() => expect(screen.getByText('批次A.xlsx')).toBeTruthy())
    expect((screen.getByLabelText('搜索数据批次') as HTMLInputElement).value).toBe('')
    expect(screen.queryByText('没有匹配的批次')).toBeNull()
  })

  it('头部计数是**全库口径**：筛选时列表变小，它不跟着变小（钉住现口径）', async () => {
    const user = userEvent.setup()
    const { container } = renderImport(makeData({ datasets: makeDatasets(9) }))
    await user.type(screen.getByLabelText('搜索数据批次'), '批次A')

    await waitFor(() => expect(screen.getByText('批次A.xlsx')).toBeTruthy())
    expect(screen.queryByText('批次B.xlsx')).toBeNull()
    // 这行把「两种数不同源」这件事钉住：列表 1 行，头部仍报 9 个文件（= datasets 去 hidden）
    expect(container.textContent).toContain('9 个文件')
  })

  it('「全选」选的是**当前筛选可见**的行，不是全库；再点取消全选清空', async () => {
    const user = userEvent.setup()
    const { container } = renderImport(makeData({ datasets: makeDatasets(9) }))

    await user.click(screen.getByRole('button', { name: '多选' }))
    await user.type(screen.getByLabelText('搜索数据批次'), '批次A')
    await waitFor(() => expect(screen.queryByText('批次B.xlsx')).toBeNull())

    await user.click(screen.getByRole('button', { name: '全选' }))
    // 若改成 rows.map(...)（全库），这里就是 9 —— 拆分时最容易顺手改坏的一处
    await waitFor(() => expect(container.textContent).toContain('已选 1 项'))
    expect(container.textContent).toContain('批量生成报表（0）')

    await user.click(screen.getByRole('button', { name: '取消全选' }))
    await waitFor(() => expect(container.textContent).toContain('已选 0 项'))
  })

  it('退出多选必须清空选择集（再进来时不许残留「已选 N 项」）', async () => {
    const user = userEvent.setup()
    const { container } = renderImport(makeData({ datasets: makeDatasets(9) }))

    await user.click(screen.getByRole('button', { name: '多选' }))
    await user.click(screen.getByRole('checkbox', { name: '选择批次 批次B.xlsx' }))
    await waitFor(() => expect(container.textContent).toContain('已选 1 项'))

    await user.click(screen.getByRole('button', { name: '退出多选' }))
    await user.click(screen.getByRole('button', { name: '多选' }))
    await waitFor(() => expect(container.textContent).toContain('已选 0 项'))
    expect(screen.getByRole('checkbox', { name: '选择批次 批次B.xlsx' })).toHaveProperty('checked', false)
  })
})

describe('ImportData · 校验全部（validateAll 聚合路径）', () => {
  /** 上传两份文件后的 api.uploadDatasets 回执（notes 决定「解析结果」卡是否出现）。 */
  const twoItems = () => ({
    items: [
      { ...makeDataset({ id: 'd1', name: '甲.xlsx' }), parse: { notes: ['甲：匹配 12 点'] } },
      { ...makeDataset({ id: 'd2', name: '乙.xlsx' }), parse: { notes: ['乙：匹配 9 点'] } },
    ],
    skipped: [],
  })

  it('只有一份时不给「校验全部」入口（聚合只对多份有意义）', async () => {
    const { container } = renderImport(makeData())
    mocked.uploadDatasets.mockResolvedValue({
      // 汇总行取的是**后端回执里的数据集**，不是 File 对象的名字 —— 两者都写成「甲」才对得上
      items: [{ ...makeDataset({ id: 'd1', name: '甲.xlsx' }), parse: { notes: ['一份'] } }], skipped: [],
    } as never)
    mocked.validateDataset.mockResolvedValue(makeValidation() as never)

    fireEvent.change(container.querySelector('input[type="file"]') as HTMLInputElement, {
      target: { files: [new File(['x'], '甲.xlsx')] },
    })
    // 「解析结果」卡里那条汇总行（备注前面的「  · 」是组件加的缩进标记，别拿它当锚）
    await waitFor(() => expect(screen.getByText(/甲\.xlsx：12 条记录/)).toBeTruthy())
    expect(screen.queryByRole('button', { name: /校验全部/ })).toBeNull()
  })

  it('逐条校验后聚合报数：一条通过 + 一条**校验未通过** ⇒ 记「未通过 1」，且不卡在「正在校验…」', async () => {
    const { container } = renderImport(makeData())
    mocked.uploadDatasets.mockResolvedValue(twoItems() as never)

    // 调用次序：① 上传后自动校验 d1 ② 聚合的第 1 条（挂在空中，用来验禁用态）
    //           ③ 聚合的第 2 条 —— 返回 ok:false（**校验未通过**，不是请求失败）
    let call = 0
    let release: ((v: ValidationResult) => void) | null = null
    mocked.validateDataset.mockImplementation((() => {
      call += 1
      if (call === 1) return Promise.resolve(makeValidation())
      if (call === 2) return new Promise<ValidationResult>((res) => { release = res })
      return Promise.resolve(makeValidation({ ok: false, status: 'fail' }))
    }) as never)

    fireEvent.change(container.querySelector('input[type="file"]') as HTMLInputElement, {
      target: { files: [new File(['x'], '甲.xlsx'), new File(['y'], '乙.xlsx')] },
    })
    const allBtn = await screen.findByRole('button', { name: /校验全部（2 个）/ })
    fireEvent.click(allBtn)

    await waitFor(() => expect(screen.getByRole('button', { name: /正在校验/ })).toBeTruthy())
    expect(screen.getByRole('button', { name: /正在校验/ })).toHaveProperty('disabled', true)

    act(() => { (release as unknown as (v: ValidationResult) => void)(makeValidation()) })

    // 一条通过 + 一条校验未通过 ⇒ 「通过 1 · 未通过 1」，且**不该**出现「请求失败」
    await waitFor(() => expect(toastTexts().join(' / '))
      .toContain('已校验 2 个批次：通过 1 · 未通过 1'))
    expect(toastTexts().join(' / ')).not.toContain('请求失败')
    expect(mocked.validateDataset).toHaveBeenCalledWith('d2', 't1')
    // finally 必须把禁用态解除：卡在「正在校验…」= 整个页面再也点不动
    await waitFor(() => expect(screen.getByRole('button', { name: /校验全部（2 个）/ }))
      .toHaveProperty('disabled', false))
    expect(props.onChanged).toHaveBeenCalled()
  })

  it('【§387】一条通过 + 一条**请求失败** ⇒ 单独记「请求失败 1」并给出原因（不并进「未通过」）', async () => {
    // 为什么这条必须存在：请求失败（网络/服务异常）要**重试**，校验未通过要**改数据**。
    // 此前两者都并进 `fail`，toast 只说「未通过 1」⇒ 用户可能对着好数据改半天。
    const { container } = renderImport(makeData())
    mocked.uploadDatasets.mockResolvedValue(twoItems() as never)

    let call = 0
    mocked.validateDataset.mockImplementation((() => {
      call += 1
      if (call === 1) return Promise.resolve(makeValidation())
      if (call === 2) return Promise.resolve(makeValidation())
      return Promise.reject(new Error('后端 500：校验服务不可用'))
    }) as never)

    fireEvent.change(container.querySelector('input[type="file"]') as HTMLInputElement, {
      target: { files: [new File(['x'], '甲.xlsx'), new File(['y'], '乙.xlsx')] },
    })
    fireEvent.click(await screen.findByRole('button', { name: /校验全部（2 个）/ }))

    await waitFor(() => expect(toastTexts().join(' / ')).toContain('通过 1 · 请求失败 1'))
    const txt = toastTexts().join(' / ')
    expect(txt).toContain('校验服务不可用')     // 带出首条原因，用户知道该怎么办
    expect(txt).toContain('可重试')
    expect(txt).not.toContain('未通过')          // 绝不能把"请求失败"说成"数据未通过"
  })
})

describe('ImportData · 拖放与重新扫描的接线', () => {
  it('把文件拖到 Dropzone 走的必须是与点「选择文件」同一条上传路', async () => {
    const { container } = renderImport(makeData())
    mocked.uploadDatasets.mockResolvedValue({ items: [], skipped: [] } as never)

    const zone = container.querySelector('.dropzone') as HTMLElement
    expect(zone).toBeTruthy()
    fireEvent.drop(zone, { dataTransfer: { files: [new File(['x'], '拖进来的.xlsx')] } })

    // 曾经这里是「文案承诺拖拽、逻辑没有」——拖上去会被浏览器当成导航打开文件
    await waitFor(() => expect(mocked.uploadDatasets).toHaveBeenCalledTimes(1))
  })

  it('空拖放（没带文件）不得误触发上传', () => {
    const { container } = renderImport(makeData())
    mocked.uploadDatasets.mockResolvedValue({ items: [], skipped: [] } as never)

    fireEvent.drop(container.querySelector('.dropzone') as HTMLElement, { dataTransfer: { files: [] } })
    expect(mocked.uploadDatasets).not.toHaveBeenCalled()
  })

  it('无模板时「我已放入，重新扫描」必须真的触发重拉（不是只改文案）', async () => {
    renderImport(makeData({ templates: [] }))
    fireEvent.click(await screen.findByRole('button', { name: '我已放入，重新扫描' }))
    expect(props.onChanged).toHaveBeenCalled()
  })
})

describe('ImportData · 列映射在飞时对话框不许关', () => {
  it('重新解析挂起时：取消键禁用、确认键换成「正在执行…」、对话框仍在', async () => {
    renderImport(makeData({
      datasets: [makeDataset({
        status: 'failed',
        headers: ['观测日期', '测点编号', '读数'],
        suggestedMap: { date: '观测日期', point: '测点编号' },
        columnMap: {},
      })],
    }))

    fireEvent.click(await screen.findByRole('button', { name: /^列映射：/ }))
    const dialog = await screen.findByRole('dialog')

    let releaseRemap: ((v: never) => void) | null = null
    mocked.remapDataset.mockImplementation((() =>
      new Promise((res) => { releaseRemap = res as never })) as never)

    fireEvent.click(within(dialog).getByRole('button', { name: '按映射重新解析' }))

    // busy 接线一旦丢在重构里，这三条会同时红 —— 用户就会在「服务端还在写」时把窗口关掉
    await waitFor(() => expect(within(dialog).getByRole('button', { name: '正在执行…' }))
      .toBeTruthy())
    expect(within(dialog).getByRole('button', { name: '取消' })).toHaveProperty('disabled', true)
    expect(screen.getByRole('dialog')).toBeTruthy()

    act(() => {
      (releaseRemap as unknown as (v: unknown) => void)({
        dataset: makeDataset({ status: 'validated', columnMap: { date: '观测日期' } }),
      })
    })
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  })
})

describe('ImportData · 日报表模板清单拉取失败要可见（不能静默当成「没有日报表」）', () => {
  it('templates("daily") 失败：把后端原因摊在向导里，且不影响汇总表模板那份清单', async () => {
    // 两份清单共用同一个 api.templates，按 kind 区分：daily 失败、summary 正常
    mocked.templates.mockImplementation(((kind?: string) => (
      kind === 'daily'
        ? Promise.reject(new Error('目录不可读'))
        : Promise.resolve({ items: [makeTemplate()], scannedDirs: [], excluded: [] })
    )) as never)

    renderImport(makeData())

    await waitFor(() => expect(screen.getByText(/日报表列表拉取失败：目录不可读/)).toBeTruthy())
    // 汇总表模板照常可用（一份失败不该把另一份拖下水）
    expect(screen.queryByText(/汇总表列表拉取失败/)).toBeNull()
  })

  it('templates("daily") 成功：不显示失败提示（反例：把上一条的拦截做过头的误伤）', async () => {
    mocked.templates.mockResolvedValue({ items: [makeTemplate()], scannedDirs: [], excluded: [] })
    renderImport(makeData())
    await waitFor(() => expect(screen.queryByText(/日报表列表拉取失败/)).toBeNull())
  })
})

describe('ImportData · 检索与状态筛选的短路组合', () => {
  // ⚠ 检索栏/状态筛选有**批次门槛（不足 8 个不出现）**——这是设计（见 P0-3 那条用例），
  //   故这里必须造够 8 个批次，否则查不到控件（不是"功能坏了"）。
  const fill = (n: number) => Array.from({ length: n }, (_u, i2) =>
    makeDataset({ id: `pad${i2}`, name: `无关${i2}.xlsx`, status: 'pending' }))

  it('状态筛「全部」时不过滤状态（statusFilter !== "all" 的短路分支）', () => {
    renderImport(makeData({
      datasets: [
        makeDataset({ id: 'd1', name: '甲坑.xlsx', status: 'pending' }),
        makeDataset({ id: 'd2', name: '乙坑.xlsx', status: 'validated' }),
        ...fill(8),
      ],
    }))
    // 默认落在「全部」：两种状态的批次都应出现
    expect(screen.getByText('甲坑.xlsx')).toBeTruthy()
    expect(screen.getByText('乙坑.xlsx')).toBeTruthy()
  })

  it('搜索框为空时不做名字过滤（q 的短路分支），有值时按名字收窄', async () => {
    const user = userEvent.setup()
    renderImport(makeData({
      datasets: [
        makeDataset({ id: 'd1', name: '甲坑.xlsx', status: 'pending' }),
        makeDataset({ id: 'd2', name: '乙坑.xlsx', status: 'pending' }),
        ...fill(8),
      ],
    }))
    const box = screen.getByLabelText('搜索数据批次')
    expect(screen.getByText('甲坑.xlsx')).toBeTruthy()
    expect(screen.getByText('乙坑.xlsx')).toBeTruthy()

    await user.type(box, '甲坑')
    await waitFor(() => expect(screen.queryByText('乙坑.xlsx')).toBeNull())
    expect(screen.getByText('甲坑.xlsx')).toBeTruthy()
  })

  it('状态与搜索同时生效（两个条件都要满足，任一不满足即排除）', async () => {
    const user = userEvent.setup()
    renderImport(makeData({
      datasets: [
        makeDataset({ id: 'd1', name: '甲坑.xlsx', status: 'validated' }),
        makeDataset({ id: 'd2', name: '甲坑二号.xlsx', status: 'pending' }),
        makeDataset({ id: 'd3', name: '乙坑.xlsx', status: 'validated' }),
        ...fill(8),
      ],
    }))
    const tabs = within(screen.getByRole('tablist', { name: '按状态筛选' }))
    await user.click(tabs.getByRole('tab', { name: /已校验/ }))
    await user.type(screen.getByLabelText('搜索数据批次'), '甲坑')

    await waitFor(() => expect(screen.queryByText('乙坑.xlsx')).toBeNull())
    expect(screen.getByText('甲坑.xlsx')).toBeTruthy()
    // 名字匹配但状态不符 ⇒ 同样排除（两个条件是与关系，不是或）
    expect(screen.queryByText('甲坑二号.xlsx')).toBeNull()
  })
})

describe('ImportData · 校验规则卡如实反映真实设置（不许硬编码说谎）', () => {
  it('已导入测点台账 + 自定义阈值 ⇒ 卡片写真实的点数与阈值（不是「未导入/30 mm」）', () => {
    renderImport(makeData({
      settings: {
        pointLedger: ['P-01', 'P-02', 'P-03'],
        validationRules: { thresholdMm: 25.5 },
      } as never,
    }))
    // 台账：3 点；阈值：25.5 —— 都在卡片 chip 上
    expect(screen.getByText(/已登记 3 点/)).toBeTruthy()
    // 「阈值」在卡片 chip 与其说明里各出现一次 ⇒ 用 getAllByText 而非 getByText
    expect(screen.getAllByText(/阈值 25\.5 mm/).length).toBeGreaterThan(0)
    // 反例：不得同时出现「未导入」的旧口径
    expect(screen.queryByText('台账未导入')).toBeNull()
  })

  it('台账为空 ⇒ 如实说「台账未导入」且不评判（未导入时不判差）', () => {
    renderImport(makeData({ settings: { pointLedger: [], validationRules: {} } as never }))
    expect(screen.getByText('台账未导入')).toBeTruthy()
    expect(screen.getByText(/未导入时不判差/)).toBeTruthy()
  })
})

describe('ImportData · 删除受理中不许关窗（服务端还在写）', () => {
  it('批量删除已提交、后端未返回 ⇒ 点「取消」不关闭对话框（避免半途关窗）', async () => {
    let resolveDel: ((v: unknown) => void) | undefined
    mocked.batchDeleteDatasets.mockImplementation(
      (() => new Promise((r) => { resolveDel = r })) as never)

    renderImport(makeData({
      datasets: [
        makeDataset({ id: 'd1', name: '甲.xlsx', status: 'validated' }),
        makeDataset({ id: 'd2', name: '乙.xlsx', status: 'validated' }),
      ],
    }))
    fireEvent.click(screen.getByRole('button', { name: '多选' }))
    fireEvent.click(screen.getByRole('checkbox', { name: '选择批次 甲.xlsx' }))
    fireEvent.click(screen.getByRole('button', { name: '批量删除（1）' }))
    await waitFor(() => expect(screen.getByText('删除选中的 1 个数据批次？')).toBeTruthy())
    fireEvent.click(screen.getByRole('button', { name: '删除 1 个批次' }))

    // 请求挂起期间点「取消」：对话框必须还在（deleting 挡住了关闭）
    const cancel = screen.getByRole('button', { name: '取消' })
    fireEvent.click(cancel)
    expect(screen.getByText('删除选中的 1 个数据批次？')).toBeTruthy()

    // 后端返回后才允许关闭
    await act(async () => {
      resolveDel?.({ token: 't', ids: ['d1'], delayMs: 5000, executeAt: 0,
                     remainingMs: 5000, skipped: [] })
    })
    await waitFor(() => expect(screen.queryByText('删除选中的 1 个数据批次？')).toBeNull())
  })
})
