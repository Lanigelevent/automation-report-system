// TemplateConfigPanel 组件行为测试（2026-10-06 前端测试基建 · 评审 P2-I 项）
//
// 为什么测它：1071 行，负责「把面板上的配置写回汇总表」。**写坏了是静默的** ——
// 用户点完保存看到"已保存"，但配置表里其实没生效，或者生效了一半。
//
// ⚠ 本文件只测不改：本轮该组件的业务逻辑被冻结（架构师在改后端）。
//   故此处一律用 `vi.mock('../lib/api')` 注入假实现，不碰组件内部。
//   这也是本文件成立的前提：断言的是**组件与后端契约之间的行为**，
//   而非组件内部实现 —— 后端契约变了，这里会红，那正是我们想要的。
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { act, cleanup, fireEvent, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import { TemplateConfigPanel } from './TemplateConfigPanel'
import { renderWithProviders, rerenderWithProviders, expectNoToast } from '../test/helpers'
import type { TplBackupsPayload, TplConfigField, TplConfigSnapshot } from '../types'

vi.mock('../lib/api', () => ({
  api: {
    templateConfig: vi.fn(),
    saveTemplateConfig: vi.fn(),
    templateBackups: vi.fn(),
    repairTemplateMacro: vi.fn(),
    restoreTemplate: vi.fn(),
    undoLastAppend: vi.fn(),
    openFolder: vi.fn(),
    dataPreview: vi.fn(),
    // ThemeProvider 挂载即调用
    settings: vi.fn(),
    patchSettings: vi.fn(),
  },
}))

import { api } from '../lib/api'
const mocked = vi.mocked(api)

/** 字段定义须给齐 9 个必填项（types.ts 的 TplConfigField），否则组件读 options.length 会炸。 */
function makeField(over: Partial<TplConfigField> = {}): TplConfigField {
  return {
    key: 'GEN_PERIODS',
    label: '连续生成期数',
    type: 'int',
    default: '3',
    help: '一次追加多少期',
    options: null,
    secret: false,
    section: '生成设置',
    tab: '生成',
    ...over,
  }
}

/**
 * 夹具必须**字段齐全**：TplConfigSnapshot 有 9 个必填字段。
 * 此前漏了 detectedSheets / warnings / macro / groups 的完整形状，
 * 组件读 undefined.length 直接崩 —— 那是夹具不合格，不是组件缺陷。
 */
/** 备份载荷同样要字段齐全：组件渲染时读 items.length 与 latestAutoName。 */
function makeBackups(over: Partial<TplBackupsPayload> = {}): TplBackupsPayload {
  return {
    items: [],
    dir: 'C:/templates/backups',
    latestAutoName: null,
    latestAutoDescribe: null,
    sameSourceCount: 0,
    otherSourceCount: 0,
    templateStem: '汇总表',
    ...over,
  }
}

function makeSnapshot(over: Partial<TplConfigSnapshot> = {}): TplConfigSnapshot {
  return {
    path: 'C:/templates/汇总表.xlsm',
    configSheet: '_WeatherConfig',
    stamp: '1735689600000000000',
    groups: [
      {
        tab: '生成',
        section: '生成设置',
        primary: true,
        fields: [
          makeField(),
          makeField({
            key: 'GEN_INTERVAL_DAYS',
            label: '每期间隔天数',
            help: '相邻两期的天数间隔',
          }),
          // ⚠ 必须有 GEN_DATE_LIST：组件用
          // `snap.groups.find(g => g.primary).fields.find(f => f.key === 'GEN_DATE_LIST')`
          // 取该字段并在渲染时读 dateList.ok.length。缺了它组件会崩（空 primary 组）。
          makeField({
            key: 'GEN_DATE_LIST',
            label: '日期清单',
            type: 'str',
            default: '',
            help: '留空则按期数自动生成',
          }),
        ],
      },
    ],
    values: { GEN_PERIODS: '3', GEN_INTERVAL_DAYS: '1' },
    switches: {
      sheets: [
        { name: '垂直位移', on: true, inConfig: true },
        { name: '水平位移', on: false, inConfig: true },
      ],
      configOnly: [],
      enabled: 1,
      total: 2,
    },
    detectedSheets: ['垂直位移', '水平位移'],
    randomParams: {},
    warnings: [],
    macro: { ok: true, hasBin: true, patched: true, parts: 12, detail: '宏容器完整', hint: null },
    ...over,
  }
}

const props = {
  templateId: 't1',
  onChanged: vi.fn(),
  randomValues: {} as Record<string, Record<string, number>>,
  onRandomValuesChange: vi.fn(),
}

/**
 * 渲染面板。
 *
 * ⚠ 刻意**不**在这里设 templateConfig 的 mock —— 默认值放在 beforeEach。
 * 若在此处设默认，各用例想 mock 失败时会被这里覆盖掉（我踩过：设了 rejection
 * 却被本函数的无参默认值改回成功，表现为"错误态永远不出现"）。
 */
function renderPanel() {
  return renderWithProviders(<TemplateConfigPanel {...props} />)
}

beforeEach(() => {
  vi.clearAllMocks()
  mocked.settings.mockResolvedValue({ theme: 'light' } as never)
  mocked.patchSettings.mockResolvedValue({} as never)
  mocked.templateConfig.mockResolvedValue(makeSnapshot() as never)
  mocked.templateBackups.mockResolvedValue(makeBackups() as never)
  mocked.saveTemplateConfig.mockResolvedValue({ updated: 1, appended: 0 } as never)
  mocked.openFolder.mockResolvedValue({ opened: 'C:/logs' } as never)
  mocked.dataPreview.mockResolvedValue({ columns: [], rows: [] } as never)
})

afterEach(() => {
  cleanup()
})

// --------------------------------------------------------------------------- //
// 脏检查：三条核心不变量
// --------------------------------------------------------------------------- //
describe('TemplateConfigPanel · 脏检查', () => {
  it('初始加载后无未保存改动', async () => {
    renderPanel()
    await waitFor(() => {
      expect(screen.getByText('没有未保存的改动')).toBeTruthy()
    })
    // 反例锚点：刚加载完不得报"有 N 项未保存"（否则用户会误以为一进来就脏）
    expect(screen.queryByText(/有 \d+ 项未保存/)).toBeNull()
  })

  it('改动配置项后出现「有 N 项未保存」，且保存按钮由禁用变可点', async () => {
    const user = userEvent.setup()
    renderPanel()
    await waitFor(() => expect(screen.getByText('没有未保存的改动')))

    const saveBtn = screen.getByRole('button', { name: '保存到汇总表' }) as HTMLButtonElement
    // 关键不变量：无改动时**不得**能点保存（防误触写盘）
    expect(saveBtn.disabled).toBe(true)

    const period = screen.getByDisplayValue('3')
    await user.clear(period)
    await user.type(period, '5')

    await waitFor(() => {
      expect(screen.getByText('有 1 项未保存')).toBeTruthy()
    })
    // 反例锚点：此时"没有未保存"必须消失，否则脏检查是假的
    expect(screen.queryByText('没有未保存的改动')).toBeNull()
    await waitFor(() => {
      expect((screen.getByRole('button', { name: '保存到汇总表' }) as HTMLButtonElement).disabled)
        .toBe(false)
    })
  })

  it('改动开关同样计入未保存（不只配置项）', async () => {
    const user = userEvent.setup()
    renderPanel()
    await waitFor(() => expect(screen.getByText('没有未保存的改动')))

    // 水平位移初始为关，打开它 → 应计 1 项
    const horizontal = screen.getByRole('checkbox', { name: /水平位移/ })
    await user.click(horizontal)

    await waitFor(() => {
      expect(screen.getByText('有 1 项未保存')).toBeTruthy()
    })
  })

  it('「放弃修改」把表单还原到落盘值，未保存标识随之清零', async () => {
    const user = userEvent.setup()
    renderPanel()
    await waitFor(() => expect(screen.getByText('没有未保存的改动')))

    const period = screen.getByDisplayValue('3')
    await user.clear(period)
    await user.type(period, '5')
    await waitFor(() => expect(screen.getByText('有 1 项未保存')))

    await user.click(screen.getByRole('button', { name: '放弃修改' }))

    // 三件事必须同时成立：标识清零、值回填、按钮重新禁用
    await waitFor(() => {
      expect(screen.getByText('没有未保存的改动')).toBeTruthy()
    })
    expect((screen.getByDisplayValue('3') as HTMLInputElement).value).toBe('3')
    expect((screen.getByRole('button', { name: '保存到汇总表' }) as HTMLButtonElement).disabled)
      .toBe(true)
  })

  it('保存成功后未保存标识清零（重读落盘事实，而非乐观清零）', async () => {
    const user = userEvent.setup()
    // saveTemplateConfig 返回后，组件会 load() 重读 —— 让重读返回落盘后的新值
    mocked.saveTemplateConfig.mockResolvedValue({ updated: 1, appended: 0 } as never)
    mocked.templateConfig
      .mockResolvedValueOnce(makeSnapshot() as never)                 // 首次加载
      .mockResolvedValueOnce(makeSnapshot({ values: { GEN_PERIODS: '5', GEN_INTERVAL_DAYS: '1' } }) as never) // 保存后重读

    renderPanel()
    await waitFor(() => expect(screen.getByText('没有未保存的改动')))

    const period = screen.getByDisplayValue('3')
    await user.clear(period)
    await user.type(period, '5')
    await waitFor(() => expect(screen.getByText('有 1 项未保存')))

    await user.click(screen.getByRole('button', { name: '保存到汇总表' }))

    await waitFor(() => {
      expect(screen.getByText('没有未保存的改动')).toBeTruthy()
    })
    // 反例锚点：不得停留在"有未保存"（那说明是本地乐观清零，而非重读落盘事实）
    expect(screen.queryByText(/有 \d+ 项未保存/)).toBeNull()
    // 且值应来自重读结果
    expect((screen.getByDisplayValue('5') as HTMLInputElement).value).toBe('5')
  })
})

// --------------------------------------------------------------------------- //
// 保存的契约：stamp 必带、只发改动项、开关全量
// --------------------------------------------------------------------------- //
describe('TemplateConfigPanel · 写回契约', () => {
  it('保存时回传 stamp（防「读后被改、又拿旧值覆盖」）', async () => {
    const user = userEvent.setup()
    renderPanel()
    await waitFor(() => expect(screen.getByText('没有未保存的改动')))

    const period = screen.getByDisplayValue('3')
    await user.clear(period)
    await user.type(period, '5')
    await waitFor(() => expect(screen.getByText('有 1 项未保存')))

    await user.click(screen.getByRole('button', { name: '保存到汇总表' }))

    await waitFor(() => {
      expect(mocked.saveTemplateConfig).toHaveBeenCalledWith('t1', expect.objectContaining({
        stamp: '1735689600000000000',
      }))
    })
  })

  it('只提交**变化**的配置项，不整表回传', async () => {
    const user = userEvent.setup()
    renderPanel()
    await waitFor(() => expect(screen.getByText('没有未保存的改动')))

    const period = screen.getByDisplayValue('3')
    await user.clear(period)
    await user.type(period, '5')
    await waitFor(() => expect(screen.getByText('有 1 项未保存')))

    await user.click(screen.getByRole('button', { name: '保存到汇总表' }))

    await waitFor(() => {
      const call = mocked.saveTemplateConfig.mock.calls.at(-1)
      expect(call).toBeTruthy()
      const payload = call?.[1] as { values: Record<string, string> }
      // 只应有 GEN_PERIODS 一项；GEN_INTERVAL_DAYS 未动，不得出现
      expect(Object.keys(payload.values)).toEqual(['GEN_PERIODS'])
      expect(payload.values.GEN_PERIODS).toBe('5')
    })
  })

  it('开关按全量提交（表达「某表关掉」需要全量，改动项表达不出）', async () => {
    const user = userEvent.setup()
    renderPanel()
    await waitFor(() => expect(screen.getByText('没有未保存的改动')))

    await user.click(screen.getByRole('checkbox', { name: /水平位移/ }))
    await waitFor(() => expect(screen.getByText('有 1 项未保存')))

    await user.click(screen.getByRole('button', { name: '保存到汇总表' }))

    await waitFor(() => {
      const call = mocked.saveTemplateConfig.mock.calls.at(-1)
      const payload = call?.[1] as { switches: Record<string, boolean> }
      // 关键不变量：两张表都要在（关掉的那张也在），否则"关闭"永远传不出去
      expect(Object.keys(payload.switches).sort()).toEqual(['垂直位移', '水平位移'])
      expect(payload.switches['水平位移']).toBe(true)
    })
  })

  it('无改动时点不动保存：按钮禁用，且不产生写盘请求', async () => {
    const user = userEvent.setup()
    renderPanel()
    await waitFor(() => expect(screen.getByText('没有未保存的改动')))

    const saveBtn = screen.getByRole('button', { name: '保存到汇总表' }) as HTMLButtonElement
    expect(saveBtn.disabled).toBe(true)
    await user.click(saveBtn)   // disabled 状态下点击应无副作用

    expect(mocked.saveTemplateConfig).not.toHaveBeenCalled()
    // 反例锚点：也不该冒成功提示（那会让人以为写过了）
    expectNoToast('已写回')
  })
})

// --------------------------------------------------------------------------- //
// 失败路径：不得谎报成功
// --------------------------------------------------------------------------- //
describe('TemplateConfigPanel · 失败路径', () => {
  it('保存失败时如实报错，且保留未保存状态（不丢用户改动）', async () => {
    const user = userEvent.setup()
    mocked.saveTemplateConfig.mockRejectedValue(new Error('汇总表已被其它程序占用'))

    renderPanel()
    await waitFor(() => expect(screen.getByText('没有未保存的改动')))
    const period = screen.getByDisplayValue('3')
    await user.clear(period)
    await user.type(period, '5')
    await waitFor(() => expect(screen.getByText('有 1 项未保存')))

    await user.click(screen.getByRole('button', { name: '保存到汇总表' }))

    await waitFor(() => {
      expect(screen.getByText(/汇总表已被其它程序占用/)).toBeTruthy()
    })
    // 关键不变量：失败后**仍**是脏的 —— 否则用户会以为改好了而离开
    expect(screen.getByText('有 1 项未保存')).toBeTruthy()
    // 且不得出现成功回执
    expect(screen.queryByText(/已写回汇总表/)).toBeNull()
  })

  it('加载失败时显示错误态 + 重试入口，且不渲染出可编辑的表单', async () => {
    mocked.templateConfig.mockRejectedValue(new Error('配置文件被占用'))
    renderPanel()
    await waitFor(() => {
      expect(screen.getByText('无法读取配置')).toBeTruthy()
    })
    // 错误原文必须透出（用户要据此判断是占用还是损坏）
    expect(screen.getByText('配置文件被占用')).toBeTruthy()
    // 关键不变量：失败态不得同时显示"没有未保存的改动"（那会假装一切正常）
    expect(screen.queryByText('没有未保存的改动')).toBeNull()
    // 不得出现可编辑表单的核心控件
    expect(screen.queryByRole('button', { name: '保存到汇总表' })).toBeNull()
    // 必须给一条自救路径
    expect(screen.getByRole('button', { name: '重试' })).toBeTruthy()
  })

  it('后端 409（stamp 失效）必须透出，不得静默重试覆盖', async () => {
    const user = userEvent.setup()
    mocked.saveTemplateConfig.mockRejectedValue(
      Object.assign(new Error('配置表已被其它程序修改（409）'), { status: 409 }),
    )
    renderPanel()
    await waitFor(() => expect(screen.getByText('没有未保存的改动')))
    const period = screen.getByDisplayValue('3')
    await user.clear(period)
    await user.type(period, '5')
    await waitFor(() => expect(screen.getByText('有 1 项未保存')))

    await user.click(screen.getByRole('button', { name: '保存到汇总表' }))

    await waitFor(() => {
      expect(screen.getByText(/409/)).toBeTruthy()
    })
    // 改动必须还在 —— 静默覆盖会丢用户填的东西
    expect((screen.getByDisplayValue('5') as HTMLInputElement).value).toBe('5')
  })
})

// --------------------------------------------------------------------------- //
// 备份 / 恢复：破坏性操作必须可见
// --------------------------------------------------------------------------- //
describe('TemplateConfigPanel · 备份与恢复', () => {
  it('有写前自动备份时，「撤销本次运行」可用且说明将回到哪一份', async () => {
    // 「撤销」是破坏性操作，界面上必须先讲清回到哪个版本（盲签覆盖是真实踩过的坑）
    mocked.templateBackups.mockResolvedValue(
      makeBackups({
        items: [
          {
            name: '汇总表.自动备份_20261001-120000.xlsm',
            path: 'C:/templates/backups/汇总表.自动备份_20261001-120000.xlsm',
            kind: 'auto',
            at: '2026-10-01T12:00:00Z',
            sizeMb: 0.2,
            sourceName: '汇总表.xlsm',
            describe: '自动备份 · 2026-10-01 12:00 · 0.2 MB',
            sameSource: true,
          },
        ],
        sameSourceCount: 1,
        latestAutoName: '汇总表.自动备份_20261001-120000.xlsm',
      }) as never,
    )
    renderPanel()
    await waitFor(() => {
      expect(screen.getByText('历史备份（1）')).toBeTruthy()
    })
    // 关键不变量：无写前备份时"撤销"必须禁用（否则点了才知道没得撤）
    const undo = screen.getByRole('button', { name: /撤销本次运行/ }) as HTMLButtonElement
    expect(undo.disabled).toBe(false)
  })

  it('无备份时「撤销」禁用，并如实说明「还没有可用备份」', async () => {
    mocked.templateBackups.mockResolvedValue(makeBackups() as never)
    renderPanel()
    await waitFor(() => {
      expect(screen.getByText(/还没有可用备份/)).toBeTruthy()
    })
    // 反例锚点：没有可撤销目标时按钮必须禁用，否则是给用户一个必然失败的入口
    const undo = screen.getByRole('button', { name: /撤销本次运行/ }) as HTMLButtonElement
    expect(undo.disabled).toBe(true)
    // 不得谎报有历史备份
    expect(screen.queryByText(/历史备份（[1-9]/)).toBeNull()
  })
})

// --------------------------------------------------------------------------- //
// 数据快照预览（P3-13）：抽取为 TemplateDataPreview 子组件前的**特征测试**
//
// 为什么先写它：预览岛（取数 + 曲线/表格两视图 + 期数过滤 + CSV 导出）此前
// **零测试覆盖**，而它即将被抽成独立组件。没有特征测试就动手，等于凭肉眼
// 判断"搬过去一样"——那正是本项目纪律反对的（先补锚点，再改实现）。
// 断言口径：组件与 api 契约之间的可观测事实（调了什么、渲染了什么），
// 不碰内部实现；matrix/table 回落与表格视图是两条独立路径。
// --------------------------------------------------------------------------- //
describe('TemplateConfigPanel · 数据快照预览（P3-13）', () => {
  it('点「查看数据」→ 弹层拉 matrix(30期)；matrix 失败回落 table(100行)', async () => {
    const user = userEvent.setup()
    // 用 mockImplementation 而非 Once 队列：对 once 队列的跨用例泄漏免疫
    mocked.dataPreview.mockImplementation(((_tid: string, _sheet: string, mode: string) =>
      mode === 'matrix'
        ? Promise.reject(new Error('该表结构暂不支持曲线视图'))
        : Promise.resolve({
            mode: 'table',
            columns: ['日期', '测值'],
            rows: [['2026-10-01', '1.20']],
            scannedRows: 2,
            truncated: false,
          })) as never)
    renderPanel()
    await waitFor(() => expect(screen.getByText('没有未保存的改动')))

    // 有多个表各带一个「查看数据」，点第一张（垂直位移）
    await user.click(screen.getAllByRole('button', { name: '查看数据' })[0])

    // 弹层标题带表名（用户必须知道自己在看哪张表）
    await waitFor(() => {
      expect(screen.getByText(/数据快照 · 垂直位移/)).toBeTruthy()
    })
    expect(mocked.dataPreview).toHaveBeenCalledWith(
      't1', '垂直位移', 'matrix', 30, expect.anything())
    // 关键不变量：matrix 不支持时必须回落 table，且**如实说明**结构原因
    await waitFor(() => {
      expect(mocked.dataPreview).toHaveBeenCalledWith(
        't1', '垂直位移', 'table', 100, expect.anything())
    })
    expect(screen.getByText(/末尾 1 行/)).toBeTruthy()
    expect(screen.getByText(/该表结构暂不支持曲线视图/)).toBeTruthy()
  })

  it('matrix 成功 → 曲线视图：期数过滤 + 导出 CSV + 阈值透传', async () => {
    const user = userEvent.setup()
    // mode-aware 夹具：只有**先问 matrix** 才给曲线数据。若实现改成先问 table，
    // 这里就取不到矩阵 payload → 曲线视图断言整块判红（否则 mock 无视 mode 会漏放行）。
    mocked.dataPreview.mockImplementation(((_tid: string, _sheet: string, mode: string) =>
      mode !== 'matrix'
        ? Promise.reject(new Error('夹具只接受 matrix 请求'))
        : Promise.resolve({
            mode: 'matrix',
            sheet: '垂直位移',
            dates: ['2026-10-01', '2026-10-02'],
            // ⚠ initial 必须是 number|null（types.ts DataPreviewPayload）——字符串会让
            // LineChart 的 toFixed 炸，那是夹具不合格而非组件缺陷（本文件既有教训）。
            points: [{ id: 'J1', initial: 1.0, values: { '2026-10-01': 1.2, '2026-10-02': 1.3 } }],
            scannedRows: 4,
            truncated: false,
          })) as never)
    renderPanel()
    await waitFor(() => expect(screen.getByText('没有未保存的改动')))
    await user.click(screen.getAllByRole('button', { name: '查看数据' })[0])
    await waitFor(() => {
      expect(screen.getByText(/数据快照 · 垂直位移/)).toBeTruthy()
    })
    // 曲线视图的三件套：视图切换、期数过滤、CSV 导出（缺一即预览岛不全）
    // Segmented 的真实角色是 tablist/tab（ui.tsx:199），不是 radiogroup
    expect(screen.getByRole('tablist', { name: '快照视图' })).toBeTruthy()
    expect(screen.getByRole('tablist', { name: '期数过滤' })).toBeTruthy()
    expect(screen.getByRole('button', { name: '导出 CSV' })).toBeTruthy()
    expect(screen.getByText(/共 2 期 · 只读快照，非实时/)).toBeTruthy()
    // 图表 label 由 previewSheet + 序列数 + 首尾日期拼成（换表必须跟着变）——
    // LineChart 把它渲染为 aria-label（LineChart.tsx:92），故按 accessible name 查
    expect(screen.getByLabelText(/垂直位移 历史曲线：1 个测点/)).toBeTruthy()
  })
})

// --------------------------------------------------------------------------- //
// 运维岛：修补宏 / 备份恢复 / 撤销 / 打开目录 的**对话流**特征测试
//
// 为什么先写它：该岛即将抽为 TemplateOps（R6 第二步）。现成的 14 例只覆盖
// 「有无备份 → 撤销按钮禁用态」这一**静态**事实，完全不覆盖其中最危险的一段：
// 选一份备份 → 确认框说清覆盖后果 → 确认 → 真调 restoreTemplate → 回执。
// 恢复是**覆盖当前汇总表**的破坏性操作，确认框漏警示/漏调 API 都是真事故，
// 却没有机器判据。以下用例把契约钉住，再动刀。
// --------------------------------------------------------------------------- //
describe('TemplateConfigPanel · 运维操作对话流', () => {
  /** 造一份同源 + 一份异源备份，用于验证确认框的两种形态 */
  function withTwoBackups() {
    mocked.templateBackups.mockResolvedValue(makeBackups({
      items: [
        {
          name: '汇总表.自动备份_20261002-120000.xlsm',
          path: 'C:/templates/backups/汇总表.自动备份_20261002-120000.xlsm',
          kind: 'auto', at: '2026-10-02T12:00:00Z', sizeMb: 0.2,
          sourceName: '汇总表.xlsm', describe: '自动备份 · 2026-10-02 12:00 · 0.2 MB',
          sameSource: true,
        },
        {
          name: '别的表.自动备份_20261001-090000.xlsm',
          path: 'C:/templates/backups/别的表.自动备份_20261001-090000.xlsm',
          kind: 'auto', at: '2026-10-01T09:00:00Z', sizeMb: 0.1,
          sourceName: '别的表.xlsm', describe: '自动备份 · 2026-10-01 09:00 · 0.1 MB',
          sameSource: false,
        },
      ],
      sameSourceCount: 1,
      otherSourceCount: 1,
      latestAutoName: '汇总表.自动备份_20261002-120000.xlsm',
    }) as never)
  }

  it('选一份备份 → 确认框说清覆盖后果（含异源警示）→ 确认才调 restoreTemplate', async () => {
    const user = userEvent.setup()
    withTwoBackups()
    mocked.restoreTemplate.mockResolvedValue({
      restored: true, backup: '汇总表.自动备份_20261002-120000.xlsm',
      preBackup: '汇总表.自动备份_20261003-100000.xlsm', verb: '恢复',
    } as never)
    renderPanel()
    await waitFor(() => expect(screen.getByText('历史备份（2）')).toBeTruthy())

    // 展开时间轴并选**异源**那份：确认框必须警示"会把别的表的版面与宏盖过来"
    await user.click(screen.getByRole('button', { name: /历史备份/ }))
    const rows = screen.getAllByRole('button', { name: '恢复此备份' })
    await user.click(rows[1])
    await waitFor(() => {
      expect(screen.getByText('用这份备份覆盖当前汇总表？')).toBeTruthy()
    })
    expect(screen.getByText(/来源不同/)).toBeTruthy()
    // 文案中间有 <b> 包装（断行），故匹配尾句；头句另用 /来源不同/ 覆盖\n    expect(screen.getByText(/盖到当前表上/)).toBeTruthy()
    // 关键不变量：确认之前**不得**调 API（破坏性操作不能一选就执行）
    expect(mocked.restoreTemplate).not.toHaveBeenCalled()

    await user.click(screen.getByRole('button', { name: '恢复' }))
    await waitFor(() => {
      expect(mocked.restoreTemplate).toHaveBeenCalledWith(
        't1', '别的表.自动备份_20261001-090000.xlsm')
    })
    // 回执要说清"用哪份恢复的" + 覆盖前另存过（可链式回退）
    await waitFor(() => {
      expect(screen.getByText(/已恢复（用 .*） · 恢复前的版本已另存，可再次撤销/)).toBeTruthy()
    })
  })

  it('恢复时若覆盖前的版本**没能**另存 ⇒ 明说"本次无法再撤销"（不许只字不提）', async () => {
    const user = userEvent.setup()
    withTwoBackups()
    mocked.restoreTemplate.mockResolvedValue({
      restored: true, backup: '汇总表.自动备份_20261002-120000.xlsm',
      preBackup: null, verb: '恢复',
    } as never)
    renderPanel()
    await waitFor(() => expect(screen.getByText('历史备份（2）')).toBeTruthy())

    await user.click(screen.getByRole('button', { name: /历史备份/ }))
    const rows = screen.getAllByRole('button', { name: '恢复此备份' })
    await user.click(rows[0])
    await waitFor(() => {
      expect(screen.getByText('用这份备份覆盖当前汇总表？')).toBeTruthy()
    })
    await user.click(screen.getByRole('button', { name: '恢复' }))
    await waitFor(() => {
      expect(screen.getByText(/已恢复（用 .*） · ⚠ 恢复前的版本未能另存，本次无法再撤销/)).toBeTruthy()
    })
  })

  it('修补宏：调 repairTemplateMacro 并把回执摆出来', async () => {
    const user = userEvent.setup()
    mocked.repairTemplateMacro.mockResolvedValue({
      repaired: true, donor: 'C:/donor.xlsm', error: null,
    } as never)
    renderPanel()
    await waitFor(() => expect(screen.getByText('没有未保存的改动')))
    await user.click(screen.getByRole('button', { name: '修补宏' }))
    await waitFor(() => {
      expect(mocked.repairTemplateMacro).toHaveBeenCalledWith('t1')
    })
    expect(screen.getByText(/宏已修复\/确认完整（donor：C:\/donor\.xlsm）/)).toBeTruthy()
  })

  it('撤销本次运行：调 undoLastAppend 并回执回到哪一份', async () => {
    const user = userEvent.setup()
    withTwoBackups()   // 无 latestAutoName 时撤销按钮是禁用的（不得调 API）
    mocked.undoLastAppend.mockResolvedValue({
      restored: true, backup: '汇总表.自动备份_20261002-120000.xlsm',
      preBackup: null, verb: '撤销',
    } as never)
    renderPanel()
    await waitFor(() => expect(screen.getByText('没有未保存的改动')))
    // 2026-12-07：撤销是破坏性操作，点了先弹确认框（此前一点就直接执行）。
    await user.click(screen.getByRole('button', { name: /撤销本次运行/ }))
    const dlg = await screen.findByRole('dialog')
    await user.click(within(dlg).getByRole('button', { name: '撤销本次运行' }))
    await waitFor(() => {
      expect(mocked.undoLastAppend).toHaveBeenCalledWith('t1')
    })
    // 【2026-10-22 更新断言 · 理由】此前只断言「已撤销（回到 X）」，而本例的
    // preBackup 是 **null**（撤销前的版本**没能**另存）⇒ 这次撤销**无法再撤销**。
    // 旧断言对此毫无反应 ⇒ 前端哪怕把"可再次撤销"喊出来也会绿。
    // 现在必须**明说**"本次无法再撤销"（不许只字不提，也不许谎称可撤销）。
    expect(screen.getByText(/已撤销上次追加（回到 .*） · ⚠ 撤销前的版本未能另存，本次无法再撤销/)).toBeTruthy()
  })

  it('撤销时若撤销前的版本确实另存了 ⇒ 明说"可再次撤销"（两种分支都不得含糊）', async () => {
    const user = userEvent.setup()
    withTwoBackups()
    mocked.undoLastAppend.mockResolvedValue({
      restored: true, backup: '汇总表.自动备份_20261002-120000.xlsm',
      preBackup: '汇总表.自动备份_20261003-100000.xlsm', verb: '撤销',
    } as never)
    renderPanel()
    await waitFor(() => expect(screen.getByText('没有未保存的改动')))
    await user.click(screen.getByRole('button', { name: /撤销本次运行/ }))
    await user.click(within(await screen.findByRole('dialog')).getByRole('button', { name: '撤销本次运行' }))
    await waitFor(() => {
      expect(screen.getByText(/已撤销上次追加（回到 .*） · 撤销前的版本已另存，可再次撤销/)).toBeTruthy()
    })
  })

  it('运维失败时如实报错（操作失败 chip + 原因），不假装成功', async () => {
    const user = userEvent.setup()
    withTwoBackups()
    mocked.undoLastAppend.mockRejectedValue(new Error('备份文件已被移走'))
    renderPanel()
    await waitFor(() => expect(screen.getByText('没有未保存的改动')))
    await user.click(screen.getByRole('button', { name: /撤销本次运行/ }))
    await user.click(within(await screen.findByRole('dialog')).getByRole('button', { name: '撤销本次运行' }))
    await waitFor(() => {
      expect(screen.getByText('操作失败')).toBeTruthy()
    })
    expect(screen.getByText('备份文件已被移走')).toBeTruthy()
    // 失败时不得残留成功回执
    expect(screen.queryByText(/已撤销上次追加/)).toBeNull()
  })

  it('运维执行中其它按钮禁用（同一时刻只允许一个破坏性操作）', async () => {
    const user = userEvent.setup()
    // 用带初值的声明而非 |null：TS 的闭包窄化会把 `let x: T | null = null` 在后面
    // 推成 never（赋值发生在 Promise executor 里，CFA 看不见），运行时其实无碍。
    let release: () => void = () => {}
    withTwoBackups()
    mocked.undoLastAppend.mockImplementation((() => new Promise((res) => {
      release = () => res({ restored: true, backup: 'b', preBackup: null, verb: '撤销' })
    })) as never)
    renderPanel()
    await waitFor(() => expect(screen.getByText('没有未保存的改动')))
    await user.click(screen.getByRole('button', { name: /撤销本次运行/ }))
    await user.click(within(await screen.findByRole('dialog')).getByRole('button', { name: '撤销本次运行' }))
    // 忙态：文案变「撤销中…」，且修补宏/恢复按钮同步禁用
    await waitFor(() => expect(screen.getByText('撤销中…')).toBeTruthy())
    expect((screen.getByRole('button', { name: '修补宏' }) as HTMLButtonElement).disabled).toBe(true)
    release()
    await waitFor(() => expect(screen.getByText(/已撤销上次追加/)).toBeTruthy())
  })
});

// --------------------------------------------------------------------------- //
// 日期清单编辑器 / 高级字段区：抽取为 DateListEditor + ConfigFieldsForm 前的特征测试
//
// 为什么先写它：这两块此前**零专门覆盖**——夹具里的 GEN_DATE_LIST 只是为了避免组件
// 崩溃而填的必填项。它们承载两条用户可见的判据：① 日期清单的实时解析摘要（已识别
// N 个 + 无效日期列出）——用户靠它判断清单有没有写错；② 高级字段按 type 分派控件
// （bool→开关 / enum→下拉 / int→数字 / secret→密码）。抽成子组件前先钉住。
// --------------------------------------------------------------------------- //
describe('TemplateConfigPanel · 日期清单编辑器', () => {
  /** 在日期清单文本框键入内容（label 无 htmlFor 关联，按 placeholder 定位） */
  async function typeDateList(user: ReturnType<typeof userEvent.setup>, text: string) {
    const ta = document.querySelector('#GEN_DATE_LIST') as HTMLTextAreaElement
    await user.clear(ta)
    await user.type(ta, text)
  }

  it('键入合法清单 → 实时摘要「已识别 N 个日期」，且计入未保存改动', async () => {
    const user = userEvent.setup()
    renderPanel()
    await waitFor(() => expect(screen.getByText('没有未保存的改动')))
    await typeDateList(user, '2026-01-05;2026/02/10')

    // 摘要：两个合法日期按 y-M-D 归一并升序（与后端同一正则口径）
    await waitFor(() => {
      expect(screen.getByText(/已识别 2 个日期/)).toBeTruthy()
    })
    expect(screen.getByText(/2026-01-05、2026-02-10/)).toBeTruthy()
    // 关键不变量：清单也算脏项——不计数的话用户改完清单保存按钮还是灰的
    await waitFor(() => expect(screen.getByText('有 1 项未保存')).toBeTruthy())
    // 反例锚点：合法清单不得出现「无效日期」警示
    expect(screen.queryByText(/无效日期/)).toBeNull()
  })

  it('写错格式 → 不识别；格式对但非真实日历 → 单独列为无效日期', async () => {
    const user = userEvent.setup()
    renderPanel()
    await waitFor(() => expect(screen.getByText('没有未保存的改动')))
    // 2026-02-30 能被正则认出、但不是真实日历日期（Date 会静默进位到 3 月）
    await typeDateList(user, '2026-02-30')
    await waitFor(() => {
      expect(screen.getByText(/已识别 0 个日期/)).toBeTruthy()
    })
    expect(screen.getByText(/无效日期 1 个：2026-02-30/)).toBeTruthy()

    // 纯垃圾文本：正则都不命中 → 摘要整块不出现（不是"识别 0 个"）
    await typeDateList(user, '这段文字里没有日期')
    await waitFor(() => {
      expect(screen.queryByText(/已识别 0 个日期/)).toBeNull()
    })
  })

  it('去重 + 升序：重复值与乱序写入都归一成一份清单', async () => {
    const user = userEvent.setup()
    renderPanel()
    await waitFor(() => expect(screen.getByText('没有未保存的改动')))
    await typeDateList(user, '2026-03-01\n2026-01-01\n2026-03-01')
    await waitFor(() => {
      expect(screen.getByText(/已识别 2 个日期/)).toBeTruthy()
    })
    expect(screen.getByText(/2026-01-01、2026-03-01/)).toBeTruthy()
  })

  it('从文件导入清单：解析出的日期进入输入框并给出回执', async () => {
    renderPanel()
    await waitFor(() => expect(screen.getByText('没有未保存的改动')))
    const file = new File(
      ['日期\n2026-05-06\n2026/05/07\n垃圾行\n'],
      '清单.csv', { type: 'text/csv' })
    // ⚠ 本项目 jsdom 未实现 File.prototype.text（浏览器 2019 年起就有）——
    // 组件用的 file.text() 在这里会抛、走 catch 显示「读取文件失败」。
    // 这是**测试环境缺口，不是组件缺陷**；给实例补一个 text() 才能验证真实路径。
    if (typeof file.text !== 'function') {
      Object.defineProperty(file, 'text', {
        value: async () => '日期\n2026-05-06\n2026/05/07\n垃圾行\n',
      })
    }
    const input = document.querySelector('input[type="file"]') as HTMLInputElement
    // 隐藏的 file input 不能用 user.upload（指针事件检查会跳过 hidden 元素），
    // 用 fireEvent.change 直接喂 files —— 触发点就是组件真正的 onChange 路径。
    fireEvent.change(input, { target: { files: [file] } })
    await waitFor(() => {
      expect(screen.getByText(/已识别 2 个日期/)).toBeTruthy()
    })
    expect((document.querySelector('#GEN_DATE_LIST') as HTMLTextAreaElement).value)
      .toContain('2026-05-06')
    // 回执文案（源码原样）：已从「清单.csv」导入 2 个日期（排序去重）
    expect(screen.getByText(/已从「清单\.csv」导入 2 个日期（排序去重）/)).toBeTruthy()
  })
})

describe('TemplateConfigPanel · 高级字段控件分派', () => {
  /** 造一个含四种字段类型的高级组，验证按 type 分派控件 */
  function withAdvancedGroup() {
    const base = makeSnapshot()
    // ⚠ 表单值来自 snap.values（**不**用 field.default 播种）——缺项在界面上就是空值，
    // 这是既有行为；故这里显式把 ADV_BOOL 的初值放进 values，否则断言默认值生效会假红。
    base.values = { ...base.values, ADV_BOOL: 'true' }
    base.groups.push({
      tab: '高级', section: '高级配置', primary: false,
      fields: [
        makeField({ key: 'ADV_BOOL', label: '布尔项', type: 'bool', default: 'true', section: '高级配置', tab: '高级' }),
        makeField({ key: 'ADV_ENUM', label: '枚举项', type: 'enum', options: ['a', 'b'], default: 'a', section: '高级配置', tab: '高级' }),
        makeField({ key: 'ADV_INT', label: '整型项', type: 'int', default: '7', section: '高级配置', tab: '高级' }),
        makeField({ key: 'ADV_SECRET', label: '密钥项', type: 'str', secret: true, default: '', section: '高级配置', tab: '高级' }),
      ],
    })
    mocked.templateConfig.mockResolvedValue(base as never)
  }

  it('按 type 分派：bool→开关 / enum→下拉 / int→数字框 / secret→密码框', async () => {
    const user = userEvent.setup()
    withAdvancedGroup()
    renderPanel()
    await waitFor(() => expect(screen.getByText('没有未保存的改动')))
    // 高级区默认折叠（<details>），先展开
    await user.click(screen.getByText(/高级配置（API 与密钥/))

    const boolToggle = document.querySelector('#ADV_BOOL') as HTMLInputElement
    expect(boolToggle).toBeTruthy()
    expect(boolToggle.getAttribute('type')).toBe('checkbox')   // Toggle 渲染为 checkbox
    expect(boolToggle.checked).toBe(true)                     // 默认值 true 已生效

    const enumSel = document.querySelector('#ADV_ENUM') as HTMLSelectElement
    expect(enumSel.tagName).toBe('SELECT')
    expect([...enumSel.options].map((o) => o.value)).toEqual(['a', 'b'])

    const intInput = document.querySelector('#ADV_INT') as HTMLInputElement
    expect(intInput.type).toBe('number')

    const secretInput = document.querySelector('#ADV_SECRET') as HTMLInputElement
    expect(secretInput.type).toBe('password')                 // 密钥不得明文
    expect(secretInput.autocomplete).toBe('new-password')
  })

  it('改高级字段同样进脏检查（不区分主/高级区）', async () => {
    const user = userEvent.setup()
    withAdvancedGroup()
    renderPanel()
    await waitFor(() => expect(screen.getByText('没有未保存的改动')))
    await user.click(screen.getByText(/高级配置（API 与密钥/))
    const intInput = document.querySelector('#ADV_INT') as HTMLInputElement
    await user.clear(intInput)
    await user.type(intInput, '9')
    await waitFor(() => expect(screen.getByText('有 1 项未保存')).toBeTruthy())
  })
})

// --------------------------------------------------------------------------- //
// 每表参数（新增列取值）—— 2026-10-17 Q1
// 这整块此前**从未被渲染过**（夹具的 randomParams 恒为空），而它是本面板里唯一
// 「改了会直接进运行期」的输入：写坏了不会有人发现，只是那一期的随机区间不对。
// --------------------------------------------------------------------------- //

const RANDOM_SNAP = makeSnapshot({
  randomParams: {
    垂直位移: {
      kind: 'let', unit: 'mm', desc: '单块·点号在B列',
      params: [
        { token: 'NoiseMin', label: '随机下限', default: -1.6, type: 'float', value: -1.6 },
        { token: 'NoiseMax', label: '随机上限', default: 1.6, type: 'float', value: 1.6 },
      ],
    },
    水平位移: {
      kind: 'inline', unit: 'mm', desc: '',
      params: [{ token: 'min', label: '下限', default: -2, type: 'float', value: -2 }],
    },
  } as never,
})

describe('TemplateConfigPanel · 每表参数（Q1）', () => {
  it('逐表渲染参数：表名 / 写法类型 / 单位 / 参数值都来自实际识别结果', async () => {
    mocked.templateConfig.mockResolvedValue(RANDOM_SNAP as never)
    renderPanel()
    await waitFor(() => expect(screen.getByText('新增列取值（每表参数）')).toBeTruthy())
    // 「垂直位移」在开关区也有一个 Toggle 标签，这里只断言"至少渲染出来了"
    expect(screen.getAllByText('垂直位移').length).toBeGreaterThan(0)
    expect(screen.getByText('命名公式参数')).toBeTruthy()   // let → 桌面版同款白话
    expect(screen.getByText('内联随机式')).toBeTruthy()     // inline
    expect(screen.getAllByText('单位：mm')).toHaveLength(2)
    // 值来自模板（-1.6），不是回落默认
    expect(screen.getByDisplayValue('-1.6')).toBeTruthy()
  })

  it('⚠ 表被关闭 → 该表输入框禁用并说明「本次不参与」（不是静默忽略）', async () => {
    mocked.templateConfig.mockResolvedValue(RANDOM_SNAP as never)
    mocked.templateConfig.mockResolvedValue({
      ...RANDOM_SNAP,
      switches: {
        sheets: [
          { name: '垂直位移', on: false, inConfig: true },
          { name: '水平位移', on: true, inConfig: true },
        ],
        configOnly: [], enabled: 1, total: 2,
      },
    } as never)
    renderPanel()
    const minInput = await screen.findByDisplayValue('-1.6')
    expect((minInput as HTMLInputElement).disabled).toBe(true)
    expect(screen.getByText('该表已关闭，本次不参与')).toBeTruthy()
    // 另一张开着的表不受影响
    expect((screen.getByDisplayValue('-2') as HTMLInputElement).disabled).toBe(false)
  })

  it('改一个参数 → 回调带上**完整** map（不能只回传被改的那一个）', async () => {
    mocked.templateConfig.mockResolvedValue(RANDOM_SNAP as never)
    // 组件的 onChange 是「展开自身持有的 randomValues + 改一个 token」——
    // 它持有的是**父组件传进来的那份**（加载时由 panel 调 onRandomValuesChange(seed) 播种）。
    // 所以这里必须模拟"已播种"：传一份完整的 randomValues。
    // 若传 {}，回调里就只有被改的那一个 token（那不是缺陷，是父组件还没接住 seed）。
    const onRandomValuesChange = vi.fn()
    renderWithProviders(
      <TemplateConfigPanel
        {...props}
        randomValues={{ 垂直位移: { NoiseMin: -1.6, NoiseMax: 1.6 } }}
        onRandomValuesChange={onRandomValuesChange}
      />,
    )
    const minInput = await screen.findByDisplayValue('-1.6')
    fireEvent.change(minInput, { target: { value: '2.5' } })
    expect(onRandomValuesChange).toHaveBeenCalled()
    const payload = onRandomValuesChange.mock.calls.at(-1)![0]
    // 同表其它 token 不得丢失（否则只改一项就会把兄弟参数一起抹掉）
    expect(payload['垂直位移']).toEqual({ NoiseMin: 2.5, NoiseMax: 1.6 })
  })

  it('清空输入 → 回落该参数的默认值（不是 0，也不是 NaN）', async () => {
    mocked.templateConfig.mockResolvedValue(RANDOM_SNAP as never)
    const onRandomValuesChange = vi.fn()
    renderWithProviders(
      <TemplateConfigPanel {...props} randomValues={{}} onRandomValuesChange={onRandomValuesChange} />,
    )
    const minInput = await screen.findByDisplayValue('-1.6')
    fireEvent.change(minInput, { target: { value: '' } })
    const payload = onRandomValuesChange.mock.calls.at(-1)![0]
    expect(payload['垂直位移'].NoiseMin).toBe(-1.6)
  })

  it('输入不完整（只敲一个「-」）→ 浏览器把它规范化为空串，按「空即默认」处理', async () => {
    // ⚠ 这里不再断言「NaN 被 Number.isFinite 拦下」：`<input type="number">` 的 value
    // 由浏览器 sanitize，非法串读回来就是空串 —— NaN 分支在真实 DOM 里**不可达**，
    // 写「不应回调」会是一条测不到的断言。那条 if 是防御性代码（组件也可能被
    // 非受控/程序化调用），保留但不必为它造一个不存在的路径。
    mocked.templateConfig.mockResolvedValue(RANDOM_SNAP as never)
    const onRandomValuesChange = vi.fn()
    renderWithProviders(
      <TemplateConfigPanel {...props} randomValues={{}} onRandomValuesChange={onRandomValuesChange} />,
    )
    const minInput = await screen.findByDisplayValue('-1.6')
    fireEvent.change(minInput, { target: { value: '-' } })
    const payload = onRandomValuesChange.mock.calls.at(-1)![0]
    expect(payload['垂直位移'].NoiseMin).toBe(-1.6)   // 回落默认，绝不是 NaN
  })

  it('没有识别到参数时如实说明（而不是留一片空白让人以为坏了）', async () => {
    mocked.templateConfig.mockResolvedValue(makeSnapshot({ randomParams: {} }) as never)
    renderPanel()
    await waitFor(() =>
      expect(screen.getByText(/没有识别到需要设置的参数/)).toBeTruthy())
  })
})

// --------------------------------------------------------------------------- //
// 恢复默认（Q2）：只重置**表单**，不写盘
// --------------------------------------------------------------------------- //

describe('TemplateConfigPanel · 恢复默认（Q2）', () => {
  it('确认框列明重置范围，并明确「不会写回文件」', async () => {
    renderPanel()
    await waitFor(() => expect(screen.getByText('新增列取值（每表参数）')).toBeTruthy())
    fireEvent.click(screen.getByRole('button', { name: /恢复默认/ }))
    const dlg = screen.getByRole('dialog')
    expect(dlg.textContent).toContain('恢复默认配置？')
    expect(dlg.textContent).toMatch(/生成设置与高级配置：共 \d+ 项/)
    expect(dlg.textContent).toMatch(/工作表启用开关：2 项（全部恢复为勾选）/)
    expect(dlg.textContent).toContain('不会写回文件')
  })

  it('⚠ 确认后只填表单：开关全选 + 出现未保存标识，但**不发起写盘**', async () => {
    renderPanel()
    await waitFor(() => expect(screen.getByText('新增列取值（每表参数）')).toBeTruthy())
    fireEvent.click(screen.getByRole('button', { name: /恢复默认/ }))
    fireEvent.click(screen.getByRole('button', { name: '填入默认值' }))

    await waitFor(() => expect(screen.getByText(/填入默认值（含工作表开关全选）/)).toBeTruthy())
    // 「还要点保存才写回」⇒ 现在必须有未保存标识，且没有发出保存请求
    expect(screen.getByText(/有 \d+ 项未保存/)).toBeTruthy()
    // 开关**全选**：原本关着的「水平位移」必须被勾上（漏了这一步就只是"改了值"）
    expect((screen.getByLabelText('水平位移') as HTMLInputElement).checked).toBe(true)
    expect(mocked.saveTemplateConfig).not.toHaveBeenCalled()
    expect(screen.queryByRole('dialog')).toBeNull()
  })
})

// --------------------------------------------------------------------------- //
// 开关区与识别告警（Q3）：把"将要发生什么"摊在明面上
// --------------------------------------------------------------------------- //

describe('TemplateConfigPanel · 开关区与识别告警（Q3）', () => {
  it('配置表里没有该表、但用户勾了启用 → 提示「保存后新增开关项」', async () => {
    mocked.templateConfig.mockResolvedValue({
      ...makeSnapshot(),
      switches: {
        sheets: [
          { name: '垂直位移', on: true, inConfig: true },
          { name: '新表', on: true, inConfig: false },
        ],
        configOnly: [], enabled: 2, total: 2,
      },
    } as never)
    renderPanel()
    await waitFor(() => expect(screen.getByText('保存后新增开关项')).toBeTruthy())
  })

  it('配置表里有、但已识别不到工作表 → 说明「保留不动，不会被清掉」', async () => {
    mocked.templateConfig.mockResolvedValue({
      ...makeSnapshot(),
      switches: {
        sheets: [{ name: '垂直位移', on: true, inConfig: true }],
        configOnly: ['已删除的表', '改名前的表'], enabled: 1, total: 1,
      },
    } as never)
    renderPanel()
    await waitFor(() => expect(screen.getByText(/还有 2 个开关没有对应的现有工作表/)).toBeTruthy())
    expect(screen.getByText(/保留不动，不会被本次保存清掉/)).toBeTruthy()
  })

  it('识别告警逐条列出（不汇总成"有告警"了事）', async () => {
    mocked.templateConfig.mockResolvedValue({
      ...makeSnapshot(),
      warnings: ['表「垂直位移」参数区疑似被观测数据覆盖', '天气表未找到'],
    } as never)
    renderPanel()
    await waitFor(() => expect(screen.getByText('识别告警（2）')).toBeTruthy())
    expect(screen.getByText(/参数区疑似被观测数据覆盖/)).toBeTruthy()
    expect(screen.getByText(/天气表未找到/)).toBeTruthy()
  })

  it('整表都没有开关区块 → 说明保存时会「按需新建」', async () => {
    mocked.templateConfig.mockResolvedValue({
      ...makeSnapshot(),
      switches: {
        sheets: [{ name: '垂直位移', on: true, inConfig: false }],
        configOnly: [], enabled: 1, total: 1,
      },
    } as never)
    renderPanel()
    await waitFor(() => expect(screen.getByText(/还没有开关区块，保存时会/)).toBeTruthy())
  })

  it('【A-30】已被专用入口接管的字段：只显示「去哪改」的指针，不再重复渲染开关', async () => {
    mocked.templateConfig.mockResolvedValue({
      ...makeSnapshot(),
      moved: [{ label: '天气 API 开关', where: '设置 → 天气与联网', keys: ['ENABLE_CAIYUN'] }],
    } as never)
    renderPanel()
    // 指针在位，且点名了去处（用户不会以为"这个功能没了"）
    await waitFor(() => expect(screen.getByText(/天气 API 开关/)).toBeTruthy())
    expect(screen.getByText('设置 → 天气与联网')).toBeTruthy()
    // 反面对照：字段被摘掉后本页**不该**再渲染它的旧标签
    expect(screen.queryByText('启用彩云天气')).toBeNull()
  })
})

describe('TemplateConfigPanel · 过期响应保护（切模板的竞态）', () => {
  // 组件里 `if (seq !== loadSeqRef.current) return` 防的就是这件事：切模板后上一份
  // 响应才到 ⇒ 不许把界面拽回旧模板的值（用户会看到"模板对不上参数"的假象）。
  // 这条分支很难被人工发现（要恰好慢网络 + 快速切换），但坏了后果是**静默写错模板**。
  it('A 的响应迟到时不得覆盖 B 的数据（显示 B，A 被丢弃）', async () => {
    let resolveA: ((v: TplConfigSnapshot) => void) | undefined
    const slowA = new Promise<TplConfigSnapshot>((res) => { resolveA = res })
    mocked.templateConfig.mockImplementation(((id: string) => (
      id === 't1' ? slowA : Promise.resolve(makeSnapshot({ configSheet: '_B' }))
    )) as never)

    const { rerender } = renderPanel()          // t1 发起、挂起
    rerenderWithProviders(rerender, <TemplateConfigPanel {...props} templateId="t2" />)

    // B 先到 ⇒ 界面显示 B
    await waitFor(() => expect(screen.getByText('_B')).toBeTruthy())

    // A 此时才回来：必须被丢弃
    await act(async () => { resolveA?.(makeSnapshot({ configSheet: '_A' })) })
    expect(screen.getByText('_B')).toBeTruthy()
    expect(screen.queryByText('_A')).toBeNull()
  })

  it('A 的**失败**迟到时同样不得把 B 的界面打成错误态', async () => {
    let rejectA: ((e: Error) => void) | undefined
    const slowA = new Promise<TplConfigSnapshot>((_res, rej) => { rejectA = rej })
    mocked.templateConfig.mockImplementation(((id: string) => (
      id === 't1' ? slowA : Promise.resolve(makeSnapshot({ configSheet: '_B' }))
    )) as never)

    const { rerender } = renderPanel()
    rerenderWithProviders(rerender, <TemplateConfigPanel {...props} templateId="t2" />)
    await waitFor(() => expect(screen.getByText('_B')).toBeTruthy())

    await act(async () => { rejectA?.(new Error('旧模板读取失败')) })
    // B 仍在、未出现旧模板的错误态（迟到失败不该污染现任）
    expect(screen.getByText('_B')).toBeTruthy()
    expect(screen.queryByText(/旧模板读取失败/)).toBeNull()
  })
})
