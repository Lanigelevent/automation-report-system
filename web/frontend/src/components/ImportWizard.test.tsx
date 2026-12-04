// 导入页「按步骤」向导（W2-1 §4.5）· 行为判据。
//
// 守两条最要命的线：
//   ① 每一步的「下一步」门槛必须真实生效 —— 未校验 / 校验未通过 / 真实 WPS 未选模板，
//      都不许被走到生成；
//   ② 换批次后旧校验结论不得冒充新批次（validation.datasetId 不匹配 → 视为未校验）。
import { describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, screen, waitFor } from '@testing-library/react'
import { afterEach } from 'vitest'

import { ImportWizard } from './ImportWizard'
import { renderWithProviders, rerenderWithProviders } from '../test/helpers'
import type { Dataset, RunParams, TemplateItem, ValidationResult } from '../types'

afterEach(() => cleanup())

const DS: Dataset = {
  id: 'ds1', projectId: 'p1', name: '现场数据.xlsx', sizeMb: 0.5, points: 120,
  period: '2026-10', missingColumns: 0, unmatchedPoints: 0, overLimit: 0,
  status: 'validated', createdAt: '2026-10-01T00:00:00Z',
}

const TPL: TemplateItem = {
  id: 'tpl1', name: '汇总表.xlsm', file: '汇总表.xlsm', path: 'C:/tpl/汇总表.xlsm',
  size: 1024 * 1024, updatedAt: '2026-10-01T09:00:00', exists: true,
}

const PARAMS: RunParams = {
  rounds: 3, exportPdf: false, pdfMode: 'com', recalcMode: 'full', sleepScale: 1,
  macro: 'GenerateReport', dailyPath: null, pdfPath: null, pdfAppendDate: false,
  randomSeed: 0, randomParams: {},
}

function makeValidation(overrides: Partial<ValidationResult> = {}): ValidationResult {
  return {
    datasetId: DS.id,
    checkedAt: '2026-10-01T10:00:00',
    ok: true,
    status: 'validated',
    checks: [{ key: 'columns', label: '必填列完整性', status: 'ok', detail: '三列齐全' }],
    anomalies: [],
    ...overrides,
  }
}

type Props = Parameters<typeof ImportWizard>[0]

function baseProps(overrides: Partial<Props> = {}): Props {
  return {
    datasets: [DS],
    templates: [TPL],
    dailyTemplates: [],
    dailyErr: null,
    engineMode: 'simulated',
    templateId: TPL.id,
    onTemplateId: vi.fn(),
    runParams: PARAMS,
    onSaveParams: vi.fn(),
    validation: null,
    validatingId: null,
    uploading: false,
    uploadNotes: [],
    uploadError: null,
    validateError: null,
    lastUploadIds: [],
    seeding: false,
    openingTplDir: false,
    onPickFiles: vi.fn(),
    onFiles: vi.fn(),
    onValidate: vi.fn(),
    onSeedSample: vi.fn(),
    onOpenTemplateDir: vi.fn(),
    onRescan: vi.fn(),
    onGenerate: vi.fn(),
    onNavigate: vi.fn(),
    ...overrides,
  }
}

function renderWizard(overrides: Partial<Props> = {}) {
  return renderWithProviders(<ImportWizard {...baseProps(overrides)} />)
}

function nextButton(): HTMLButtonElement {
  return screen.getByRole('button', { name: '下一步' }) as HTMLButtonElement
}

describe('ImportWizard · 步骤门槛', () => {
  it('没有可选批次 → 第一步不放行，并就地说明原因', () => {
    renderWizard({ datasets: [] })
    expect(nextButton().disabled).toBe(true)
    expect(screen.getByText('先上传或选择一个数据批次')).toBeTruthy()
    expect(screen.getByRole('button', { name: '生成示例数据（演练）' })).toBeTruthy()
  })

  it('已有批次 → 自动选中并进入「预览校验」；未校验时不许前进', () => {
    renderWizard()
    expect(nextButton().disabled).toBe(false)
    fireEvent.click(nextButton())

    expect(screen.getByText('2 · 预览校验').className).toContain('step-current')
    expect(screen.getByText('这个批次还没有校验结果')).toBeTruthy()
    expect(nextButton().disabled).toBe(true)
  })

  it('校验通过 → 放行；点「重新校验」把当前批次交回父页面', () => {
    const onValidate = vi.fn()
    renderWizard({ validation: makeValidation(), onValidate })
    fireEvent.click(nextButton())

    expect(nextButton().disabled).toBe(false)
    expect(screen.getByText('校验结论可用于继续生成。')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: '重新校验' }))
    expect(onValidate).toHaveBeenCalledWith(DS.id)
  })

  it('⚠ 校验未通过 → 不放行，失败原因就地显示（不是只弹一次 toast）', () => {
    renderWizard({
      validation: makeValidation({
        ok: false,
        checks: [{ key: 'columns', label: '必填列完整性', status: 'fail', detail: '缺少日期列' }],
      }),
    })
    fireEvent.click(nextButton())

    expect(nextButton().disabled).toBe(true)
    expect(screen.getAllByText(/校验未通过：1 项失败/).length).toBeGreaterThanOrEqual(1)
  })

  it('⚠ 后端判未通过却无失败项（数据不一致）→ 同样不放行', () => {
    renderWizard({ validation: makeValidation({ ok: false, checks: [] }) })
    fireEvent.click(nextButton())

    expect(nextButton().disabled).toBe(true)
    expect(screen.getAllByText(/后端判定未通过但没有具体失败项/).length).toBeGreaterThanOrEqual(1)
  })

  it('⚠ 换了批次，旧校验结论不得冒充新批次', () => {
    renderWizard({
      datasets: [DS, { ...DS, id: 'ds2', name: '别处数据.xlsx' }],
      validation: makeValidation({ datasetId: 'ds-other' }),
    })
    // 默认选中最新批次（ds2：createdAt 相同时排序稳定，这里直接切到 ds1）
    fireEvent.change(screen.getByLabelText('或选择一个已有数据批次'), { target: { value: DS.id } })
    fireEvent.click(nextButton())
    expect(screen.getByText('这个批次还没有校验结果')).toBeTruthy()
    expect(nextButton().disabled).toBe(true)
  })

  it('真实 WPS 且没有模板 → 第三步不放行，给出放置模板的两个动作', () => {
    const onOpenTemplateDir = vi.fn()
    const onRescan = vi.fn()
    renderWizard({
      templates: [], templateId: '', engineMode: 'com',
      validation: makeValidation(), onOpenTemplateDir, onRescan,
    })
    fireEvent.click(nextButton())
    fireEvent.click(nextButton())

    expect(screen.getByText('还没有可用的汇总表模板')).toBeTruthy()
    expect(nextButton().disabled).toBe(true)
    fireEvent.click(screen.getByRole('button', { name: '打开模板目录' }))
    fireEvent.click(screen.getByRole('button', { name: '我已放入，重新扫描' }))
    expect(onOpenTemplateDir).toHaveBeenCalledTimes(1)
    expect(onRescan).toHaveBeenCalledTimes(1)
  })

  it('真实 WPS 有模板但未选 → 也不放行（与自由形态 needTemplate 同口径）', () => {
    renderWizard({ engineMode: 'com', templateId: '', validation: makeValidation() })
    fireEvent.click(nextButton())
    fireEvent.click(nextButton())
    expect(nextButton().disabled).toBe(true)
    expect(screen.getAllByText(/真实 WPS 模式必须选择汇总表/).length).toBeGreaterThanOrEqual(1)
  })

  it('沙箱模式没有模板也可以继续（与配置卡「沙箱可跳过模板」一致）', () => {
    renderWizard({ engineMode: 'simulated', templates: [], templateId: '', validation: makeValidation() })
    fireEvent.click(nextButton())
    fireEvent.click(nextButton())
    expect(nextButton().disabled).toBe(false)
  })
})

describe('ImportWizard · 生成', () => {
  it('五步走完 → 摘要如实展示，生成把批次与模板一起交回父页面', () => {
    const onGenerate = vi.fn()
    renderWizard({ validation: makeValidation(), onGenerate })

    // 0 → 1 → 2 → 3 → 4
    for (let i = 0; i < 4; i += 1) fireEvent.click(nextButton())

    expect(screen.getByText('5 · 生成报表').className).toContain('step-current')
    expect(screen.getByText('现场数据.xlsx')).toBeTruthy()
    expect(screen.getByText('汇总表.xlsm')).toBeTruthy()
    expect(screen.getByText('3 轮')).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: '生成报表' }))
    expect(onGenerate).toHaveBeenCalledWith(DS, TPL.id)
  })

  it('上传失败 / 校验失败在步内可见（toast 消失后仍能回看）', () => {
    renderWizard({ uploadError: '文件超过 50 MB', validateError: '后端 500' })
    expect(screen.getByText('上传失败：文件超过 50 MB')).toBeTruthy()
    fireEvent.click(nextButton())
    // 无校验结果时先显示空态；错误提示在步内仍保留
    expect(screen.getByText('校验失败：后端 500')).toBeTruthy()
  })

  it('上一步可以回退（不会越过第 0 步）', () => {
    renderWizard()
    const back = screen.getByRole('button', { name: '上一步' }) as HTMLButtonElement
    expect(back.disabled).toBe(true)
    fireEvent.click(nextButton())
    fireEvent.click(back)
    expect(screen.getByText('1 · 上传数据').className).toContain('step-current')
  })
})

describe('ImportWizard · 上传完成后的自动接续与在飞态', () => {
  it('lastUploadIds 到达 ⇒ 自动选中第一个新批次并跳到「预览校验」（用户不必再手动挑一次）', async () => {
    const { rerender } = renderWizard({ datasets: [], lastUploadIds: [] })
    // 首帧无批次：停在上传步，不出现「当前批次」
    expect(screen.getByText(/第 1 \/ 5 步 · 上传数据/)).toBeTruthy()
    expect(screen.queryByText('当前批次')).toBeNull()

    // 上传成功：父页面把新批次与 ids 一起下发
    // ⚠ 必须整棵树重渲染：只换 ImportWizard 会把外层 Provider 拆掉（useToast 找不到上下文）
    rerenderWithProviders(rerender,
      <ImportWizard {...baseProps({ datasets: [DS], lastUploadIds: [DS.id] })} />)

    await waitFor(() => expect(screen.getByText(/第 2 \/ 5 步 · 预览校验/)).toBeTruthy())
    expect(screen.getByText('当前批次')).toBeTruthy()
    expect(screen.getByText(DS.name)).toBeTruthy()
  })

  it('uploading=true ⇒ 显示"正在上传并解析"且不误报上传失败（在飞 ≠ 失败）', () => {
    renderWizard({ uploading: true, uploadError: null })
    expect(screen.getByText('正在上传并解析文件…')).toBeTruthy()
    expect(screen.queryByText(/上传失败：/)).toBeNull()
  })

  it('当前批次的状态标签按真实状态落字（validated / failed / pending 三种都要对）', () => {
    for (const [status, label] of [
      ['validated', '已校验'], ['failed', '校验未通过'], ['pending', '待校验'],
    ] as const) {
      const { unmount } = renderWizard({
        datasets: [{ ...DS, status }],
        lastUploadIds: [DS.id],
      })
      expect(screen.getByText(`当前批次`)).toBeTruthy()
      expect(screen.getAllByText(label).length).toBeGreaterThan(0)
      unmount()
    }
  })
})

// --------------------------------------------------------------------------- //
// 日报表提示四态（§392）：这一段此前零覆盖，但它决定用户"能不能逐轮/导 PDF"的
// 心智 —— 文案错了会让人以为选了日报表其实没选，或反过来以为不选也能导 PDF。
// 四态互斥且各有真实场景：拉取失败 / 已选定 / 有可选但没选 / 根本没扫到。
// --------------------------------------------------------------------------- //
describe('ImportWizard · 日报表提示四态（step 2）', () => {
  const DAILY: TemplateItem = { ...TPL, id: 'd1', name: '日报表.xlsm', path: 'D:/data/日报表.xlsm' }

  function atStep2(overrides: Partial<Props> = {}) {
    const props = baseProps({ validation: makeValidation(), ...overrides })
    renderWithProviders(<ImportWizard {...props} />)
    fireEvent.click(nextButton())
    fireEvent.click(nextButton())
    expect(screen.getByText('3 · 选模板').className).toContain('step-current')
    return props
  }

  it('拉取失败 ⇒ 显示警告文案与原因（不是假装"没扫到"）', () => {
    atStep2({ dailyErr: '服务端 500', dailyTemplates: [DAILY] })
    expect(screen.getByText(/日报表列表拉取失败：服务端 500/)).toBeTruthy()
    expect(screen.queryByText(/未扫到日报表/)).toBeNull()
  })

  it('已选定 ⇒ 说明"运行时会刷新外链并保存"（用户最关心的副作用）', () => {
    atStep2({ dailyTemplates: [DAILY], runParams: { ...PARAMS, dailyPath: DAILY.path } })
    expect(screen.getByText(/已选定：运行时会刷新它指向汇总表的外部链接并保存/)).toBeTruthy()
  })

  it('有可选但未选 ⇒ 明说"无法逐轮、无法导 PDF"（不是沉默等用户猜）', () => {
    atStep2({ dailyTemplates: [DAILY] })
    expect(screen.getByText(/不选日报表时：无法进入逐轮模式，也无法导出 PDF/)).toBeTruthy()
  })

  it('根本没扫到 ⇒ 给出检索规则（文件名含「日报表/日报」或含外链）', () => {
    atStep2({ dailyTemplates: [] })
    expect(screen.getByText(/未扫到日报表（文件名含「日报表\/日报」，或含指向汇总表的外部链接）/)).toBeTruthy()
  })

  it('切换下拉：选空 ⇒ dailyPath 归 null；选具体 ⇒ 落它的 path', () => {
    const onSaveParams = vi.fn()
    atStep2({ dailyTemplates: [DAILY], onSaveParams })
    const sel = screen.getAllByRole('combobox')[1] as HTMLSelectElement  // 0=汇总表，1=日报表
    fireEvent.change(sel, { target: { value: DAILY.path } })
    expect(onSaveParams).toHaveBeenLastCalledWith({ dailyPath: DAILY.path })
    fireEvent.change(sel, { target: { value: '' } })
    expect(onSaveParams).toHaveBeenLastCalledWith({ dailyPath: null })
  })
})

// --------------------------------------------------------------------------- //
// 第 5 步摘要（§392）：用户按「生成」前看的最后一屏。它必须如实反映"选没选日报表"、
// "开没开 PDF"、以及为什么不能生成 —— 摘要说错，用户就会带着错误预期点下去。
// --------------------------------------------------------------------------- //
describe('ImportWizard · 第 5 步摘要如实', () => {
  const DAILY: TemplateItem = { ...TPL, id: 'd1', name: '日报表.xlsm', path: 'D:/data/日报表.xlsm' }
  function atStep5(overrides: Partial<Props> = {}) {
    renderWizard({ validation: makeValidation(), ...overrides })
    for (let i = 0; i < 4; i += 1) fireEvent.click(nextButton())
    expect(screen.getByText('5 · 生成报表').className).toContain('step-current')
  }

  it('日报表未选 ⇒ 摘要写「不使用」，不是空白/未定义', () => {
    atStep5()
    expect(screen.getByText('不使用')).toBeTruthy()
  })

  it('选了日报表 + 开 PDF ⇒ 摘要同时显示名字与「运行后导出 PDF」', () => {
    atStep5({
      dailyTemplates: [DAILY],
      runParams: { ...PARAMS, dailyPath: DAILY.path, exportPdf: true },
    })
    expect(screen.getByText('日报表.xlsm')).toBeTruthy()
    expect(screen.getByText(/3 轮 · 运行后导出 PDF/)).toBeTruthy()
    expect(screen.queryByText('不使用')).toBeNull()
  })
})
