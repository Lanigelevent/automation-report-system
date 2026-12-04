// lib 纯函数守卫（T5，2026-10-11 顶尖冲刺）：format / runparams / errors / apiHealth
// 这四个模块此前零测试覆盖（前端 38.9% 的主要洼地之一）。全部纯函数、零 DOM 依赖。
import { describe, expect, it, vi, beforeEach, afterEach } from 'vitest'
import {
  fmtSize, fmtDateTime, fmtRelative, fmtDuration,
  datasetStatus, taskStatus, checkTone, outcomeTone, projectName,
} from './format'
import { errorMessage } from './errors'
import {
  reportApiDown, reportApiUp, apiOffline, apiLastOkAt,
  subscribeApiHealth, resetApiHealth,
} from './apiHealth'
import {
  DEFAULT_RUN_PARAMS, normalizeRunParams, normalizeRandomParams, randomParamsProblem,
  isPerRound, ROUNDS_MAX,
} from './runparams'

// --------------------------------------------------------------------------- //
// format.ts
// --------------------------------------------------------------------------- //
describe('fmtSize', () => {
  it('零/负值与缺省显示占位符', () => {
    expect(fmtSize(undefined)).toBe('—')
    expect(fmtSize(0)).toBe('—')
    expect(fmtSize(-1)).toBe('—')
  })
  it('不足 1 KB 显示字节（模拟占位文件 ~200B 不显示为 0 KB）', () => {
    expect(fmtSize(0.0002)).toBe('210 B')
  })
  it('KB / MB / GB 三档', () => {
    expect(fmtSize(0.5)).toBe('512 KB')
    expect(fmtSize(3.456)).toBe('3.5 MB')
    expect(fmtSize(2048)).toBe('2.00 GB')
  })
})

describe('fmtDateTime / fmtRelative / fmtDuration', () => {
  it('非法 ISO 原样返回，不抛错', () => {
    expect(fmtDateTime('不是日期')).toBe('不是日期')
    expect(fmtRelative('仍是垃圾')).toBe('仍是垃圾')
  })
  it('空值显示占位符', () => {
    expect(fmtDateTime(null)).toBe('—')
    expect(fmtRelative(undefined)).toBe('—')
  })
  it('fmtRelative 边界：刚刚 / 分钟 / 小时 / 天', () => {
    const now = Date.now()
    expect(fmtRelative(new Date(now - 20_000).toISOString())).toBe('刚刚')
    expect(fmtRelative(new Date(now - 5 * 60_000).toISOString())).toBe('5 分钟前')
    expect(fmtRelative(new Date(now - 3 * 3600_000).toISOString())).toBe('3 小时前')
    expect(fmtRelative(new Date(now - 2 * 86400_000).toISOString())).toBe('2 天前')
  })
  it('fmtDuration 补零秒', () => {
    expect(fmtDuration(65)).toBe('1 分 05 秒')
    expect(fmtDuration(0)).toBe('0 分 00 秒')
  })
})

describe('状态 → 标签 + chip 语义色（色永远与文字同现）', () => {
  // 2026-10-17：原用 'warning' 当第四条用例，但数据集状态**永远不会是 warning**
  // （warning 只存在于 store 种子数据的 projects 里，与 datasets 不是同一张表）
  // ⇒ 那条断言守的是一个死分支。改为守真正会发生的场景：后端下发一个本侧还不
  // 认识的状态码（新状态先上后端 / 旧数据残留）时，界面必须给出**可理解的中文**
  // 而不是 undefined 或英文原样。
  it('datasetStatus 三态 + 未知态回落为「待校验」', () => {
    expect(datasetStatus('validated')).toEqual({ label: '已校验', cls: 'chip-ok', tone: 'ok' })
    expect(datasetStatus('failed')).toEqual({ label: '校验未通过', cls: 'chip-bad', tone: 'bad' })
    expect(datasetStatus('pending')).toEqual({ label: '待校验', cls: 'chip-warn', tone: 'warn' })
    expect(datasetStatus('后端刚加的新状态' as never))
      .toEqual({ label: '待校验', cls: 'chip-warn', tone: 'warn' })
  })
  it('taskStatus 五态 + 未知态原样透出', () => {
    expect(taskStatus('running').label).toBe('生成中')
    expect(taskStatus('failed').cls).toBe('chip-bad')
    expect(taskStatus('failed').tone).toBe('bad')
    expect(taskStatus('不认识的状态' as never))
      .toEqual({ label: '不认识的状态', cls: 'chip-blue', tone: 'blue' })
  })

  it('【§387】语义色 tone 与外观 cls 一一对应——两张表不许漂移', () => {
    // 为什么必须钉：`tone` 是**独立于 `cls` 的第二张表**（CHIP 管外观、TONE 管语义）。
    // 一旦有人只改其中一张，界面就会出现"内容说失败、颜色是告警黄"这种更难发现的错。
    // 这条断言把两者绑死：新增状态只改一张表 ⇒ 这里立刻红。
    for (const st of ['pending', 'validated', 'failed'] as const) {
      const m = datasetStatus(st)
      expect(m.cls, `datasetStatus(${st}) 的 tone 与 cls 不同档`).toBe(`chip-${m.tone}`)
    }
    for (const st of ['queued', 'running', 'timeout_pending',
      'succeeded', 'failed', 'cancelled'] as const) {
      const m = taskStatus(st)
      expect(m.cls, `taskStatus(${st}) 的 tone 与 cls 不同档`).toBe(`chip-${m.tone}`)
    }
  })
  it('checkTone / outcomeTone', () => {
    expect(checkTone('ok')).toEqual({ cls: 'chip-ok', label: '通过' })
    expect(outcomeTone('zero')).toEqual({ label: '未追加数据', cls: 'text-warn' })
    expect(outcomeTone(undefined).label).toBe('未知')
  })
})

it('projectName 未关联项目返回空串（不显示无处解决的提示）', () => {
  const projects = [{ id: 'p1', name: '管廊' }]
  expect(projectName(projects, 'p1')).toBe('管廊')
  expect(projectName(projects, '不存在')).toBe('')
  expect(projectName(projects, null)).toBe('')
})

// --------------------------------------------------------------------------- //
// errors.ts
// --------------------------------------------------------------------------- //
describe('errorMessage（catch unknown 统一取文案）', () => {
  it('Error 实例取 message；字符串原样', () => {
    expect(errorMessage(new Error('boom'))).toBe('boom')
    expect(errorMessage('纯文本拒绝')).toBe('纯文本拒绝')
  })
  it('对象 JSON 序列化、循环引用回落 String()', () => {
    expect(errorMessage({ code: 7 })).toBe('{"code":7}')
    const circular: Record<string, unknown> = {}
    circular.self = circular
    expect(errorMessage(circular)).toContain('object')
  })
})

// --------------------------------------------------------------------------- //
// apiHealth.ts（跨层横切信号：4xx 不算离线由 api.ts 保证，此处守状态机）
// --------------------------------------------------------------------------- //
describe('apiHealth 状态机', () => {
  beforeEach(() => resetApiHealth())
  afterEach(() => resetApiHealth())

  it('失败进入离线态并广播；重复失败不重复通知（防横幅闪烁）', () => {
    const fn = vi.fn()
    subscribeApiHealth(fn)
    reportApiDown('连不上')
    reportApiDown('连不上')
    expect(apiOffline()).toBe('连不上')
    expect(fn).toHaveBeenCalledTimes(1)
  })
  it('成功清除离线态并广播 null；在线期间成功不广播', () => {
    const fn = vi.fn()
    subscribeApiHealth(fn)
    reportApiUp()
    expect(fn).not.toHaveBeenCalled()
    reportApiDown('挂了')
    reportApiUp()
    expect(apiOffline()).toBeNull()
    expect(fn).toHaveBeenLastCalledWith(null)
    expect(apiLastOkAt()).toBeGreaterThan(0)
  })
  it('退订后不再收到广播', () => {
    const fn = vi.fn()
    const unsub = subscribeApiHealth(fn)
    unsub()
    reportApiDown('x')
    expect(fn).not.toHaveBeenCalled()
  })
  it('空消息回落默认文案', () => {
    reportApiDown('')
    expect(apiOffline()).toBe('无法连接后端服务')
  })
})

// --------------------------------------------------------------------------- //
// runparams.ts（与后端 §6.1 同口径的归一）
// --------------------------------------------------------------------------- //
describe('normalizeRunParams（非法值一律回落默认）', () => {
  it('空/缺省 → 与 DEFAULT_RUN_PARAMS 一致', () => {
    expect(normalizeRunParams(null)).toEqual(DEFAULT_RUN_PARAMS)
    expect(normalizeRunParams({})).toEqual(DEFAULT_RUN_PARAMS)
  })
  it('rounds：非有限/小于 1 回落；小数向下取整', () => {
    expect(normalizeRunParams({ rounds: Number.NaN }).rounds).toBe(1)
    expect(normalizeRunParams({ rounds: 0 }).rounds).toBe(1)
    expect(normalizeRunParams({ rounds: -3 }).rounds).toBe(1)
    expect(normalizeRunParams({ rounds: 5.9 }).rounds).toBe(5)
  })

  it('rounds：超上限**钳制**到 ROUNDS_MAX（与后端 coerce_rounds 同口径，不回落 1）', () => {
    // 【P1-4 修复】前端原先完全不钳制上限：界面填 400 显示 400，后端实际只跑 365，
    // 用户无从察觉。跨层守卫
    // (test_api_contract.py::test_frontend_run_params_contract_matches_backend)
    // 正是靠这条把两处分歧抓出来的。
    expect(ROUNDS_MAX).toBe(365)
    expect(normalizeRunParams({ rounds: 400 }).rounds).toBe(ROUNDS_MAX)
    expect(normalizeRunParams({ rounds: 9999 }).rounds).toBe(ROUNDS_MAX)
    expect(normalizeRunParams({ rounds: ROUNDS_MAX }).rounds).toBe(ROUNDS_MAX)
  })
  it('sleepScale：0 合法（= 不等待），与后端 coerce_sleep_scale 同口径', () => {
    // 【P1-4 修复】原先断言 0 → 1.0，与后端 `lo=0`（0 合法）**相反**，
    // 且把"用户显式设 0 提速"静默改成 1.0。合法域对齐为后端同款 [0, 10]。
    expect(normalizeRunParams({ sleepScale: 0 }).sleepScale).toBe(0)
    expect(normalizeRunParams({ sleepScale: 10 }).sleepScale).toBe(10)
    expect(normalizeRunParams({ sleepScale: 0.3 }).sleepScale).toBe(0.3)
    // 越界/非有限值回落（后端同为回落，其中 inf 会让线程永久挂起）
    expect(normalizeRunParams({ sleepScale: Number.POSITIVE_INFINITY }).sleepScale).toBe(1.0)
    expect(normalizeRunParams({ sleepScale: Number.NaN }).sleepScale).toBe(1.0)
    expect(normalizeRunParams({ sleepScale: -1 }).sleepScale).toBe(1.0)
    expect(normalizeRunParams({ sleepScale: 10.001 }).sleepScale).toBe(1.0)
  })
  it('枚举值：非法 pdfMode/recalcMode 回落默认', () => {
    expect(normalizeRunParams({ pdfMode: '对话框' as never }).pdfMode).toBe('com')
    expect(normalizeRunParams({ pdfMode: 'dialog' }).pdfMode).toBe('dialog')
    expect(normalizeRunParams({ recalcMode: 'minimal' }).recalcMode).toBe('minimal')
    expect(normalizeRunParams({ recalcMode: '随便' as never }).recalcMode).toBe('full')
  })
  it('macro 空白回落默认；pdfAppendDate 缺省 true、显式 false 保留', () => {
    expect(normalizeRunParams({ macro: '   ' }).macro).toBe(DEFAULT_RUN_PARAMS.macro)
    expect(normalizeRunParams({}).pdfAppendDate).toBe(true)
    expect(normalizeRunParams({ pdfAppendDate: false }).pdfAppendDate).toBe(false)
  })
})

describe('normalizeRandomParams（与后端 _clean_random_params 同口径）', () => {
  it('非对象/空 → 空对象', () => {
    expect(normalizeRandomParams(null)).toEqual({})
    expect(normalizeRandomParams('abc' as never)).toEqual({})
  })
  it('非有限数/空 token/空表名丢弃；合法值保留', () => {
    const out = normalizeRandomParams({
      '垂直位移': { NoiseMin: 1.5, bad: Number.NaN, inf: Number.POSITIVE_INFINITY, '': 9 },
      '': { x: 1 },
      '表但值非对象': '垃圾' as never,
    })
    expect(out).toEqual({ '垂直位移': { NoiseMin: 1.5 } })
  })
})

describe('randomParamsProblem（min>max 语义校验）', () => {
  it('反区间逐表报问题；两套 token 名都认', () => {
    const problems = randomParamsProblem({
      '垂直位移': { min: 5, max: 1 },
      '支撑轴力': { NoiseMin: 9, NoiseMax: 2 },
      '正常表': { min: 1, max: 5 },
    })
    expect(problems).toHaveLength(2)
    expect(problems[0]).toContain('垂直位移')
    expect(problems[1]).toContain('支撑轴力')
  })
  it('缺下限或缺上限不校验', () => {
    expect(randomParamsProblem({ '表': { min: 5 } })).toEqual([])
  })
})

// --------------------------------------------------------------------------- //
// isPerRound（FR-05 逐轮触发条件）
// --------------------------------------------------------------------------- //
describe('isPerRound', () => {
  const base = { ...DEFAULT_RUN_PARAMS }
  it('K≥2 + 导出 + 日报表 三条件缺一不可', () => {
    expect(isPerRound({ ...base, rounds: 3, exportPdf: true, dailyPath: 'd.xlsx' })).toBe(true)
    expect(isPerRound({ ...base, rounds: 1, exportPdf: true, dailyPath: 'd.xlsx' })).toBe(false)
    expect(isPerRound({ ...base, rounds: 3, exportPdf: false, dailyPath: 'd.xlsx' })).toBe(false)
    expect(isPerRound({ ...base, rounds: 3, exportPdf: true })).toBe(false)
  })
})
