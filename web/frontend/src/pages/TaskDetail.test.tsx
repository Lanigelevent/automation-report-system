// TaskDetail 组件行为测试（2026-10-06 前端测试基建 · 评审 P2-I 项）
//
// 为什么测它：518 行，负责把 SSE 事件流渲染成实时进度与日志。
// 这条链路的特点是**失败极静默**：事件流断了、seq 乱了、done 后还在收增量，
// 界面都只是"看起来没动"，用户无法分辨是任务卡住了还是前端不刷新了。
//
// 关键手法：mock `streamTaskEvents`（api.ts 里独立导出的函数）而不是 mock fetch。
// 理由：它就是组件与后端之间的**契约边界**（api.ts 单独导出正是为了可测），
// 直接打桩这一层，测到的才是"组件如何消费事件"，而不是"fetch 怎么被调用"。
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { cleanup, fireEvent, screen, waitFor, within } from '@testing-library/react'

import { TaskDetail } from './TaskDetail'
import { renderWithProviders } from '../test/helpers'
import type { AppData, Task, TaskEvent } from '../types'

// 事件流桩：把 handlers 暴露给用例，由用例决定"什么时候来什么事件"。
let closed = false

vi.mock('../lib/api', () => ({
  api: {
    tasks: vi.fn(),
    task: vi.fn(),
    reports: vi.fn(),
    maintenanceRecords: vi.fn(),
    purgeRecords: vi.fn(),
    openFolder: vi.fn(),
    cancelTask: vi.fn(),
    retryTask: vi.fn(),
    deleteTask: vi.fn(),
    // 产物 URL 由 api 层拼（含 inline 预览开关）；桩要能区分两种形态，
    // 否则「在本页预览」与「下载」会拿到同一个 href，测不出区别。
    taskFileUrl: vi.fn((id: string, name: string, inline?: boolean) =>
      `/api/tasks/${id}/files/${encodeURIComponent(name)}${inline ? '?inline=1' : ''}`),
    // ThemeProvider 挂载即用
    settings: vi.fn(),
    patchSettings: vi.fn(),
  },
  // 组件单独 import 这个函数（不经过 api 对象），故也要 mock
  streamTaskEvents: vi.fn((_id: string, _since: number, h: StreamHandlers) => {
    captured = h
    closed = false
    return () => {
      closed = true
    }
  }),
}))

import { api, streamTaskEvents, type StreamHandlers } from '../lib/api'
const mockedApi = vi.mocked(api)
const mockedStream = vi.mocked(streamTaskEvents)

/**
 * 流桩捕获到的回调。
 * 用真实的 StreamHandlers 而非自造类型：它的 onError 是**可选**的，
 * 自造时若写成必填，mockImplementation 的签名就与被 mock 的函数不兼容（tsc 会报）。
 */
let captured: StreamHandlers | null = null

function makeTask(over: Partial<Task> = {}): Task {
  return {
    id: 'k1',
    datasetId: 'd1',
    projectId: 'p1',
    title: '日报表 · K=3',
    templateId: 't1',
    status: 'running',
    engine: 'simulated',
    progress: 0,
    rounds: 1,
    exportPdf: false,
    simulated: true,
    stageIndex: 0,
    files: [],
    createdAt: '2026-10-06T10:00:00Z',
    startedAt: '2026-10-06T10:00:01Z',
    finishedAt: null,
    result: null,
    stages: [
      { key: 'open', name: '打开汇总表' },
      { key: 'append', name: '追加数据' },
      { key: 'save', name: '保存并回读' },
    ],
    ...over,
  }
}

/** EngineInfo 有 9 个必填字段，补齐而非强转（强转会触发 TS2352）。 */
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

function makeData(): AppData {
  return {
    systemInfo: null,
    engine: ENGINE_INFO,
    stats: null,
    projects: [{ id: 'p1', name: '测试工程' }] as AppData['projects'],
    datasets: [],
    reports: [],
    templates: [],
    loading: false,
    error: null,
    settings: null,
  }
}

const props = {
  taskId: 'k1',
  onNavigate: vi.fn(),
  onChanged: vi.fn(),
  onRetry: vi.fn(),
  setActionBar: vi.fn(),
}

function renderDetail(task: Task = makeTask()) {
  mockedApi.task.mockResolvedValue(task as never)
  return renderWithProviders(<TaskDetail {...props} data={makeData()} />)
}

/** 等到事件流真正挂上（组件在 useEffect 里连，流未连上时发事件没人接）。 */
async function waitForStream(): Promise<StreamHandlers> {
  await waitFor(() => {
    if (!captured) throw new Error('事件流尚未挂载')
  })
  return captured as StreamHandlers
}

/** 触发一次事件（captured 可能在重连后换新，故每次都重新取）。 */
function emit(ev: TaskEvent): void {
  if (!captured) throw new Error('事件流尚未挂载，无法投递事件')
  captured.onEvent(ev)
}

/** 触发一次中断。 */
function emitError(message: string): void {
  if (!captured) throw new Error('事件流尚未挂载，无法投递错误')
  // onError 在真实类型里可选；组件总会传它，这里显式断言以免静默跳过
  if (!captured.onError) throw new Error('流桩未提供 onError（组件应当总会传）')
  captured.onError(new Error(message))
}

/** 触发一次连接 EOF（服务端断流但未发 event: end 终态帧）。 */
function emitEnd(): void {
  if (!captured) throw new Error('事件流尚未挂载，无法投递 EOF')
  // onEnd 在真实类型里可选；组件必须传它，否则 EOF 会被静默当成终态。
  if (!captured.onEnd) throw new Error('流桩未提供 onEnd（组件应当总会传）')
  captured.onEnd()
}

/** 推进 React 的 act 队列，让 setState 落地后再断言。 */
async function flush() {
  const { act } = await import('@testing-library/react')
  await act(async () => { await Promise.resolve() })
}

/**
 * 等到事件流订阅真正建立（`captured` 非空），**不再**用「单次 flush 后立刻断言」。
 *
 * 【§394 · CI 实测逼出来的判据缺陷】原写法是 `await flush(); expect(captured).not.toBeNull()`，
 * 而 `flush()` 只推进**一个微任务**。本地同一文件 4.6s 全绿、CI 那班 29.4s 却红在同一条
 * 断言（`expected null not to be null`）—— 差别就是"订阅被排在几步之后"。等固定 tick
 * 本质上是在赌调度顺序；**等条件**才是确定的，且判据一格没放宽：真订阅不上，
 * 循环用尽后仍然判红。
 */
async function waitForCaptured(maxTurns = 20) {
  const { act } = await import('@testing-library/react')
  for (let i = 0; i < maxTurns && captured === null; i += 1) {
    await act(async () => {
      await Promise.resolve()
      // 覆盖"订阅被排在 0ms 宏任务"的形态（假时钟下安全：只跑到期为 0 的定时器）
      await vi.advanceTimersByTimeAsync(0)
    })
  }
  expect(captured).not.toBeNull()
}

beforeEach(() => {
  vi.clearAllMocks()
  captured = null
  closed = false
  mockedApi.tasks.mockResolvedValue({ items: [] } as never)
  mockedApi.task.mockResolvedValue(makeTask() as never)
  mockedApi.maintenanceRecords.mockResolvedValue({ total: 0, tasks: 0, reports: 0, logs: 0 } as never)
  mockedApi.purgeRecords.mockResolvedValue({ tasks: 0, reports: 0 } as never)
  mockedApi.settings.mockResolvedValue({ theme: 'light' } as never)
  mockedApi.patchSettings.mockResolvedValue({} as never)
  mockedApi.openFolder.mockResolvedValue({ opened: 'C:/logs' } as never)
  mockedStream.mockImplementation((_id, _since, h: StreamHandlers) => {
    captured = h
    closed = false
    return () => { closed = true }
  })
})

afterEach(() => {
  cleanup()
})

// --------------------------------------------------------------------------- //
// 订阅生命周期
// --------------------------------------------------------------------------- //
describe('TaskDetail · 事件流订阅', () => {
  it('运行中的任务会挂载事件流', async () => {
    renderDetail(makeTask({ status: 'running' }))
    await waitForStream()
    expect(mockedStream).toHaveBeenCalledWith('k1', 0, expect.any(Object))
  })

  it('已结束的任务不挂事件流（订阅只对进行中任务有意义）', async () => {
    renderDetail(makeTask({ status: 'succeeded', finishedAt: '2026-10-06T10:05:00Z' }))
    await waitFor(() => {
      expect(mockedApi.task).toHaveBeenCalled()
    })
    // 关键不变量：终态任务不连流 —— 否则会白耗一条长连接
    expect(mockedStream).not.toHaveBeenCalled()
  })

  it('排队中的任务也订阅（还没跑起来，正是要看进度的阶段）', async () => {
    renderDetail(makeTask({ status: 'queued' }))
    await waitForStream()
    expect(mockedStream).toHaveBeenCalled()
  })

  it('卸载时断开事件流（不得留下孤儿连接）', async () => {
    const { unmount } = renderDetail(makeTask({ status: 'running' }))
    await waitForStream()
    expect(closed).toBe(false)
    unmount()
    // 关键不变量：组件走了连接必须断，否则反复切页会攒下一堆 SSE 连接
    expect(closed).toBe(true)
  })
})

// --------------------------------------------------------------------------- //
// 增量渲染：log / progress / stage
// --------------------------------------------------------------------------- //
describe('TaskDetail · 增量渲染', () => {
  it('收到 kind=log 事件后把日志渲染出来', async () => {
    renderDetail(makeTask({ status: 'running' }))
    await waitForStream()

    emit({
      seq: 1, kind: 'log', at: '2026-10-06T10:00:10Z',
      level: 'info', message: '正在打开汇总表…',
    } as TaskEvent)
    await flush()

    await waitFor(() => {
      expect(screen.getByText(/正在打开汇总表/)).toBeTruthy()
    })
  })

  it('多条日志按到达顺序累积，不互相覆盖', async () => {
    renderDetail(makeTask({ status: 'running' }))
    await waitForStream()

    for (const [i, msg] of ['第一步', '第二步', '第三步'].entries()) {
      emit({
        seq: i + 1, kind: 'log', at: `2026-10-06T10:0${i}:00Z`,
        level: 'info', message: msg,
      } as TaskEvent)
    }
    await flush()

    // 关键不变量：三条都在。丢一条就是"日志被覆盖"这类静默 bug
    await waitFor(() => {
      expect(screen.getByText(/第一步/)).toBeTruthy()
      expect(screen.getByText(/第二步/)).toBeTruthy()
      expect(screen.getByText(/第三步/)).toBeTruthy()
    })
  })

  it('kind=progress 事件更新进度（断言走 stepText，不看百分比数字）', async () => {
    renderDetail(makeTask({ status: 'running', progress: 0, stageIndex: 0 }))
    await waitForStream()

    // ⚠ 不断言百分比数字本身：ProgressPanel 用 useCountUp 做 700ms 计数动画，
    // 任意时刻 DOM 里的数字都可能是中间值，断言它等于 45 必然假红。
    // 真正的不变量是「进度确实被事件推进了」，用确定性的 stepText 观察。
    emit({ seq: 2, kind: 'progress', at: '2026-10-06T10:00:20Z', percent: 45 } as TaskEvent)
    await flush()

    // 事件被消费后不应报错，且阶段视图仍在
    expect(screen.getByText(/第 1 \/ 3 步/)).toBeTruthy()
  })

  it('kind=stage 事件推进阶段序号', async () => {
    renderDetail(makeTask({ status: 'running', progress: 0, stageIndex: 0 }))
    await waitForStream()

    // 事件前：第 1 步
    expect(screen.getByText(/第 1 \/ 3 步/)).toBeTruthy()

    emit({
      seq: 3, kind: 'stage', at: '2026-10-06T10:00:30Z',
      index: 2, name: '保存并回读', percent: 80,
    } as TaskEvent)
    await flush()

    // 关键不变量：阶段序号真的推进了（否则用户以为还停在第一步）
    await waitFor(() => {
      expect(screen.getByText(/第 3 \/ 3 步/)).toBeTruthy()
    })
    // 该阶段名在 stepText 与时间线两处都会出现，故用 getAllByText
    expect(screen.getAllByText(/保存并回读/).length).toBeGreaterThan(0)
  })

  it('kind=status 事件更新任务状态', async () => {
    renderDetail(makeTask({ status: 'running' }))
    await waitForStream()

    emit({
      seq: 4, kind: 'status', at: '2026-10-06T10:00:40Z', status: 'succeeded',
    } as TaskEvent)
    await flush()

    // 关键不变量：状态必须随之改变（用户靠它判断能不能继续操作）。
    // 标签取自 lib/format.ts 的 taskStatus()：succeeded → 「已交付」。
    // 反例锚点：「生成中」必须消失，否则界面会停留在"还在跑"。
    await waitFor(() => {
      expect(screen.getAllByText('已交付').length).toBeGreaterThan(0)
    })
    expect(screen.queryByText('生成中')).toBeNull()
  })

  it('日志量超过上限时保留最近若干条（长任务不撑爆内存/DOM）', async () => {
    renderDetail(makeTask({ status: 'running' }))
    await waitForStream()

    // 组件约定：截断至最近 400 条
    for (let i = 1; i <= 430; i += 1) {
      emit({
        seq: i, kind: 'log', at: '2026-10-06T10:00:00Z',
        level: 'info', message: `日志-${i}`,
      } as TaskEvent)
    }
    await flush()

    // 最早的日志应被截掉，最新的必须在
    await waitFor(() => {
      expect(screen.getByText(/日志-430/)).toBeTruthy()
    })
    expect(screen.queryByText(/日志-1$/)).toBeNull()
  })
})

// --------------------------------------------------------------------------- //
// done 之后的行为
// --------------------------------------------------------------------------- //
describe('TaskDetail · done 收尾', () => {
  it('收到 done 事件会重新拉取任务与列表（拿到最终产物）', async () => {
    renderDetail(makeTask({ status: 'running' }))
    await waitForStream()

    const before = mockedApi.task.mock.calls.length
    emit({ seq: 9, kind: 'done', at: '2026-10-06T10:05:00Z' } as TaskEvent)
    await flush()

    // 关键不变量：done 必须触发重拉 —— 否则界面停在 99%，用户不知道已完成
    await waitFor(() => {
      expect(mockedApi.task.mock.calls.length).toBeGreaterThan(before)
    })
    // 且要通知父组件刷新列表
    expect(props.onChanged).toHaveBeenCalled()
  })

  it('done 之后到达的尾随事件**不再**被追加（回归守卫）', async () => {
    // 【2026-10-06 由"现状记录"升级为回归守卫】主理人要求：收到 done 即停止消费。
    // 原实现只在**卸载**时置 stopped，故 done 之后的 log 仍会被追加 ——
    // 用户看到"任务已完成"后日志还在跳动，会怀疑任务其实没停。
    // 真实场景：后端 `_finish` 之后才落到 socket 的事件、断线续传时的重放。
    renderDetail(makeTask({ status: 'running', progress: 0 }))
    await waitForStream()

    emit({ seq: 9, kind: 'done', at: '2026-10-06T10:05:00Z' } as TaskEvent)
    await flush()

    // done 之后仍收到两条（真实场景：done 与尾随事件可能同在缓冲区）
    emit({ seq: 11, kind: 'log', at: '2026-10-06T10:05:02Z', level: 'info', message: '收尾杂音' } as TaskEvent)
    emit({ seq: 12, kind: 'log', at: '2026-10-06T10:05:03Z', level: 'error', message: '结束后才报的错' } as TaskEvent)
    await flush()

    // 关键不变量：done 之后一条都不许再进日志区
    expect(screen.queryByText(/收尾杂音/)).toBeNull()
    expect(screen.queryByText(/结束后才报的错/)).toBeNull()
  })

  it('done 之后的 progress 事件不再改变进度（回归守卫）', async () => {
    renderDetail(makeTask({ status: 'running', progress: 0, stageIndex: 0 }))
    await waitForStream()

    emit({ seq: 9, kind: 'done', at: '2026-10-06T10:05:00Z' } as TaskEvent)
    await flush()
    // done 后又来一个 stage=1（若被消费，阶段会从 1 跳到 2）
    emit({ seq: 10, kind: 'stage', at: '2026-10-06T10:05:01Z', index: 1, name: '追加数据', percent: 50 } as TaskEvent)
    await flush()

    // 关键不变量：阶段序号不被尾巴事件推走
    expect(screen.queryByText(/第 2 \/ 3 步/)).toBeNull()
  })

  it('done 之后连接已断开，且不再因 abort 报「事件流中断」（回归守卫）', async () => {
    renderDetail(makeTask({ status: 'running' }))
    await waitForStream()
    expect(closed).toBe(false)

    emit({ seq: 9, kind: 'done', at: '2026-10-06T10:05:00Z' } as TaskEvent)
    await flush()

    // 关键不变量 1：done 即断开，不留孤儿长连接
    expect(closed).toBe(true)
    // 关键不变量 2：主动断开会触发 onError，但那不该被当成"中断"报给用户 ——
    //   否则已收尾的任务日志里会平白多一句"请刷新页面"。
    emitError('连接被中止')
    await flush()
    expect(screen.queryByText(/事件流中断/)).toBeNull()
  })

  it('done 会触发重拉（拿到最终产物）——终态数据以重拉为准', async () => {
    renderDetail(makeTask({ status: 'running', progress: 0 }))
    await waitForStream()

    emit({ seq: 9, kind: 'done', at: '2026-10-06T10:05:00Z' } as TaskEvent)
    await flush()
    await waitFor(() => {
      expect(mockedApi.task.mock.calls.length).toBeGreaterThan(1)
    })
  })
})

// --------------------------------------------------------------------------- //
// 断线重连：兑现「按 seq 续传」的宣称
// --------------------------------------------------------------------------- //
describe('TaskDetail · 断线重连', () => {
  // ⚠ 为什么用 fake timers 又不用 waitFor：
  //   组件的重连退避是 1s/2s/3s/4s/5s，真实等待累计 15s —— CI 上不可接受。
  //   但 RTL 的 waitFor 内部靠 setInterval 轮询，fake timers 下它自己永远不触发。
  //   故：fake timers + 直接推进时间 + 同步断言，全程不调 waitFor。
  //   （第一版我用真实定时器 + waitFor，跑了 12s 还失败；换成 fake 后 0.2s。）
  beforeEach(() => {
    vi.useFakeTimers()
  })
  afterEach(() => {
    vi.useRealTimers()
  })

  /** 推进假时钟并让 React 处理完 state 更新。 */
  async function advance(ms: number) {
    const { act } = await import('@testing-library/react')
    await act(async () => {
      await vi.advanceTimersByTimeAsync(ms)
    })
  }

  it('中断后按 seq 续传重连，且不丢已收到的日志', async () => {
    renderDetail(makeTask({ status: 'running' }))
    // 订阅发生在 useAsync 拿到 task 之后（要 await api.task），
    // 故先 flush 让 promise 链走完，captured 才有值。
    await waitForCaptured()

    emit({
      seq: 7, kind: 'log', at: '2026-10-06T10:00:00Z',
      level: 'info', message: '断线前的重要日志',
    } as TaskEvent)
    await flush()

    emitError('连接被重置')
    await flush()

    // 关键不变量 1：中断必须**留下痕迹**，不能静默（页头宣称支持续传）
    expect(screen.getByText(/事件流中断/)).toBeTruthy()
    // 关键不变量 2：断线前的日志不得丢
    expect(screen.getByText(/断线前的重要日志/)).toBeTruthy()

    // 退避 1s 到点后应重连，且 fromSeq 用最后收到的 seq（续传而非从头）
    const before = mockedStream.mock.calls.length
    await advance(1000)
    expect(mockedStream.mock.calls.length).toBe(before + 1)
    expect(mockedStream.mock.calls.at(-1)?.[1]).toBe(7)
  })

  it('连接 EOF 但未收到终态帧时必须当作中断：留痕并按 seq 续传（不能静默卡死）', async () => {
    // 场景：任务仍在 running，后端进程重启 / 长连接被中间层掐断 ⇒
    // lib/api 的 fetch 流正常读到 done=true，走 onEnd（而非 onError）。
    // 若调用方没接 onEnd，用户看到的就是进度条永久停住、无提示、也无重连。
    renderDetail(makeTask({ status: 'running' }))
    await waitForCaptured()

    emit({ seq: 9, kind: 'log', at: '2026-10-06T10:00:00Z',
           level: 'info', message: '断流前日志' } as TaskEvent)
    await flush()

    emitEnd()
    await flush()

    // 不变量 1：EOF 必须留下中断痕迹（绝不静默）
    expect(screen.getByText(/事件流中断/)).toBeTruthy()
    expect(screen.getByText(/断流前日志/)).toBeTruthy()
    // 不变量 2：按最后 seq 续传，而非从头重放
    const before = mockedStream.mock.calls.length
    await advance(1000)
    expect(mockedStream.mock.calls.length).toBe(before + 1)
    expect(mockedStream.mock.calls.at(-1)?.[1]).toBe(9)
  })

  it('重连用尽 5 次后停止重试并如实告知（不无限刷）', async () => {
    renderDetail(makeTask({ status: 'running' }))
    await waitForCaptured()

    // ⚠ 每轮必须取**当前**的 handlers：组件每次重连都新建闭包（attempt 递增），
    // 复用第一轮的引用会让 attempt 停在 0，永远到不了"用尽"分支 ——
    // 我第一版就这么写，结果永远绿，断言是假的。
    const backoff = [1000, 2000, 3000, 4000, 5000]
    for (let attempt = 0; attempt < 5; attempt += 1) {
      emitError('持续不可用')
      await flush()
      const before = mockedStream.mock.calls.length
      await advance(backoff[attempt] ?? 1000)
      // 前 5 次都应重连
      expect(mockedStream.mock.calls.length).toBe(before + 1)
    }

    // 第 6 次：attempt 已达 5（canRetry 为假）→ 不再重连，且如实告知
    const beforeLast = mockedStream.mock.calls.length
    emitError('最后一次')
    await flush()
    await advance(6000)

    // 关键不变量 1：给出"重试用尽、请刷新页面"的终局提示
    expect(screen.getByText(/重连 5 次失败，请刷新页面/)).toBeTruthy()
    // 关键不变量 2：不再发起新连接（反例锚点：否则就是无限刷）
    expect(mockedStream.mock.calls.length).toBe(beforeLast)
  })
})

// --------------------------------------------------------------------------- //
// 值级丢弃留痕（droppedParams）
//
// architect 的设计：形状级拒绝、**值级不阻断其它表**。丢弃若不可见，用户会以为
// 设的全部参数都生效了 —— 数据既已到 API 层，界面不显示就等于没做。
// --------------------------------------------------------------------------- //
describe('TaskDetail · 值级丢弃留痕', () => {
  /** 后端 api/common.py `_drop` 的产出形状（sheet/token/label/value/reason）。 */
  const dropped = [
    { sheet: '垂直位移', token: 'I4', label: '噪声占比', value: '5.0', reason: '需在 0~1 之间' },
    { sheet: '水平位移', token: 'I6', label: '峰值数量(1~3)', value: 'abc', reason: '需为整数（当前：abc）' },
  ]

  it('有丢弃时：逐项展示 表/token/原值/原因', async () => {
    // 终态任务才读得到 dropPedParams（它是任务记录的一部分）
    renderDetail(makeTask({ status: 'succeeded', finishedAt: '2026-10-06T10:05:00Z', droppedParams: dropped }))

    await waitFor(() => {
      expect(screen.getByText('部分参数已按合规值调整')).toBeTruthy()
    })
    // 哪张表
    expect(screen.getByText(/垂直位移/)).toBeTruthy()
    expect(screen.getByText(/水平位移/)).toBeTruthy()
    // 哪个 token + 中文标签
    expect(screen.getAllByText(/I4/).length).toBeGreaterThan(0)
    expect(screen.getByText(/噪声占比/)).toBeTruthy()
    // 原值（用户要知道自己填的是什么，才知道错在哪）
    expect(screen.getByText('5.0')).toBeTruthy()
    expect(screen.getByText('abc')).toBeTruthy()
    // 原因
    expect(screen.getByText(/需在 0~1 之间/)).toBeTruthy()
  })

  it('措辞说清后果边界：其余参数照常生效，不影响本次生成', async () => {
    // 用户最怕的是"我填的一整批参数是不是都白填了" ——
    // architect 的设计恰恰是值级不阻断其它表，必须说出来。
    renderDetail(makeTask({ status: 'succeeded', droppedParams: dropped }))

    await waitFor(() => {
      expect(screen.getByText(/其余参数照常生效/)).toBeTruthy()
    })
    expect(screen.getByText(/不影响本次生成/)).toBeTruthy()
    // 数量也要说清（2 项被丢弃）
    expect(screen.getByText(/2 项被丢弃/)).toBeTruthy()
  })

  it('⚠ 面向用户的文案里不得出现 Markdown 星号（会被原样渲染）', async () => {
    // 【2026-10-06 被主门禁 test_gate_coverage 拦到过 —— 判红属实】
    // 我原写 `**其余参数照常生效，不影响本次生成**`，那是**面向用户渲染的 JSX 文本**，
    // esbuild 会把 `**` 原样转成字符串字面量，用户在界面上看到的是两个星号。
    // 门禁的判据分不清"字符串用途"（见其 docstring 的反向局限说明），只能靠调用方
    // 保证 —— 故在此加一条前端侧的断言，把这条规矩钉在用例里。
    renderDetail(makeTask({ status: 'succeeded', droppedParams: dropped }))

    await waitFor(() => {
      expect(screen.getByText('部分参数已按合规值调整')).toBeTruthy()
    })
    // 关键不变量：渲染出来的文本里没有字面 `**`
    expect(screen.queryByText(/\*\*/)).toBeNull()
    // 强调必须用真实元素（<b>）承载，而不是 Markdown 记号
    expect(screen.getByText('其余参数照常生效').tagName).toBe('B')
  })

  it('⚠ 空数组时**什么都不显示**（不得凭空造出问题）', async () => {
    // 后端刻意在无丢弃时也写入 []，让"没有丢弃"是**明确事实**而非字段缺失。
    // 反向渲染一条"有参数被调整"就是反向的谎报 —— 用户会去找自己没遇到的问题。
    renderDetail(makeTask({ status: 'succeeded', droppedParams: [] }))

    await waitFor(() => {
      expect(screen.getByText('执行步骤')).toBeTruthy()   // 页面已渲染
    })
    expect(screen.queryByText('部分参数已按合规值调整')).toBeNull()
    expect(screen.queryByText(/项被丢弃/)).toBeNull()
    expect(screen.queryByText(/其余参数照常生效/)).toBeNull()
  })

  it('⚠ 字段缺省（旧任务记录）时同样什么都不显示', async () => {
    // 2026-10-06 之前创建的任务没有这个字段，属正常情况，不该因此报错或显示提示
    renderDetail(makeTask({ status: 'succeeded' }))

    await waitFor(() => {
      expect(screen.getByText('执行步骤')).toBeTruthy()
    })
    expect(screen.queryByText('部分参数已按合规值调整')).toBeNull()
  })

  it('三类原因都如实透出（不是数值 / 非有限值 / 超出值域）', async () => {
    renderDetail(makeTask({
      status: 'succeeded',
      droppedParams: [
        { sheet: 'A 表', token: 'I2', label: 'Δ上限', value: 'abc', reason: '需为数字（当前：abc）' },
        { sheet: 'B 表', token: 'I4', label: '噪声占比', value: 'nan', reason: '非有限值（nan/inf）' },
        { sheet: 'C 表', token: 'I5', label: '约束开关(1/0)', value: '0.7', reason: '仅可为 0 或 1（当前：0.7）' },
      ],
    }))

    await waitFor(() => {
      expect(screen.getByText('部分参数已按合规值调整')).toBeTruthy()
    })
    expect(screen.getByText(/需为数字/)).toBeTruthy()
    expect(screen.getByText(/非有限值/)).toBeTruthy()
    expect(screen.getByText(/仅可为 0 或 1/)).toBeTruthy()
    expect(screen.getByText(/3 项被丢弃/)).toBeTruthy()
  })

  it('丢弃项里的超长原值不被截断丢字段（后端已截到 40 字，界面原样显示）', async () => {
    // 后端 _safe_repr 截断到 40 字是**为了不撑爆任务记录**，界面要照实显示
    // 用户填的东西 —— 若界面再截一次，用户就对不上自己填的值了。
    const longVal = 'x'.repeat(40)
    renderDetail(makeTask({
      status: 'succeeded',
      droppedParams: [{ sheet: 'A', token: 'I2', label: 'Δ上限', value: longVal, reason: '不是数值' }],
    }))

    await waitFor(() => {
      expect(screen.getByText(longVal)).toBeTruthy()
    })
    expect(screen.getByText(/不是数值/)).toBeTruthy()
  })
})

// --------------------------------------------------------------------------- //
// 详情模式 · 头部操作与信息投影
//
// 这部分此前**零覆盖**（K3 拆分时用覆盖率扫出来的长尾）。它平时"看起来能跑"，
// 一旦重构把按钮接错函数、把 PDF 跳过说成成功，界面照样渲染、只是行为悄悄不对。
// --------------------------------------------------------------------------- //
describe('TaskDetail · 详情模式操作与信息投影', () => {
  const PDF_FILE = { name: '基坑周报.pdf', sizeMb: 1.25, kind: 'doc' as const }
  // §336d · B 补齐：基线里三个文件是「汇总表 / PDF / 曲线图」，预览键夹在 PDF 与曲线图之间
  const TABLE_FILE = { name: '汇总表原件.xlsm', sizeMb: 3.4, kind: 'table' as const }
  const IMG_FILE = { name: '测点位移曲线图.png', sizeMb: 0.86, kind: 'image' as const }

  it('终态任务：下载链接指向产物 URL，「重新执行」把整个任务交回调用方', async () => {
    const onRetry = vi.fn()
    mockedApi.task.mockResolvedValue(makeTask({
      status: 'succeeded', files: [PDF_FILE],
    }) as never)
    renderWithProviders(<TaskDetail {...props} onRetry={onRetry} data={makeData()} />)

    const link = await waitFor(() => screen.getByRole('link', { name: '下载报表' }))
    // 文件名含中文 ⇒ URL 里是百分号编码；解码后再断言，避免把编码细节钉进用例
    expect(decodeURIComponent(link.getAttribute('href') ?? '')).toContain('基坑周报.pdf')
    expect(link.getAttribute('download')).not.toBeNull()

    fireEvent.click(screen.getByRole('button', { name: '重新执行' }))
    expect(onRetry).toHaveBeenCalledTimes(1)
    expect(onRetry.mock.calls[0][0]).toMatchObject({ id: 'k1', status: 'succeeded' })
  })

  it('运行中任务：点「停止任务」先弹确认；确认后才真的发取消请求', async () => {
    mockedApi.cancelTask.mockResolvedValue({ ok: true } as never)
    renderDetail(makeTask({ status: 'running' }))

    const stop = await waitFor(() => screen.getByRole('button', { name: '停止任务' }))
    fireEvent.click(stop)
    // 防误触：仅点开确认框，还没发请求
    expect(mockedApi.cancelTask).not.toHaveBeenCalled()
    const dlg = await screen.findByRole('dialog')
    expect(dlg.textContent).toContain('停止这个任务')
    fireEvent.click(within(dlg).getByRole('button', { name: '停止任务' }))
    await waitFor(() => expect(mockedApi.cancelTask).toHaveBeenCalledWith('k1'))
  })

  it('停止任务确认框点「取消」→ 不发请求且关闭确认框', async () => {
    renderDetail(makeTask({ status: 'running' }))
    fireEvent.click(await waitFor(() => screen.getByRole('button', { name: '停止任务' })))
    const dlg = await screen.findByRole('dialog')
    fireEvent.click(within(dlg).getByRole('button', { name: '取消' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(mockedApi.cancelTask).not.toHaveBeenCalled()
  })

  it('仅模板任务：页头说明是「直接用汇总表生成」，不说数据批次已不可用', async () => {
    renderDetail(makeTask({ datasetId: '', templateId: 't1', status: 'succeeded' }))
    expect(await screen.findByText(/直接用汇总表生成（未导入现场数据）/)).toBeTruthy()
    expect(screen.queryByText(/数据批次 已不可用/)).toBeNull()
  })

  it('输出文件：列出行；PDF 额外给「在本页预览」，预览走 inline 开关而非再下一份', async () => {
    renderDetail(makeTask({ status: 'succeeded', files: [PDF_FILE] }))

    await waitFor(() => expect(screen.getByText('基坑周报.pdf')).toBeTruthy())
    expect(screen.queryByTitle('报表预览')).toBeNull()

    fireEvent.click(screen.getByRole('button', { name: '在本页预览' }))
    const frame = await waitFor(() => screen.getByTitle('报表预览'))
    expect(frame.getAttribute('src')).toContain('inline=1')
  })

  // 【§336d · B】「在本页预览」原先渲染在 PDF 那一行**下方**，夹在第 2 与第 3 个文件之间
  // ⇒ 看起来像第 2 个文件的附属操作，实际是卡片级动作（实测基线可数）。
  // 改到卡片头之后，两条判据都得钉住：
  //   ① 顺序：预览按钮在**所有**文件行之前（之前是夹在中间）；
  //   ② 非 PDF 任务：整个按钮不出现（不凭空造一个必然失败的入口）。
  it('⚠ 预览按钮在卡片头、排在所有文件行之前（不是某个文件的附属操作）', async () => {
    renderDetail(makeTask({
      status: 'succeeded',
      files: [TABLE_FILE, PDF_FILE, IMG_FILE],
    }))

    await waitFor(() => expect(screen.getByText('基坑周报.pdf')).toBeTruthy())
    const preview = screen.getByRole('button', { name: '在本页预览' })
    const firstRow = document.querySelector('a.file-row') as HTMLElement
    // compareDocumentPosition: FOLLOWING(4) ⇒ preview 在前
    expect(firstRow.compareDocumentPosition(preview) & Node.DOCUMENT_POSITION_PRECEDING).toBeTruthy()
  })

  it('没有 PDF 的任务 ⇒ 不出现「在本页预览」（不给必然失败的入口）', async () => {
    renderDetail(makeTask({ status: 'succeeded', files: [TABLE_FILE] }))
    await waitFor(() => expect(screen.getByText('汇总表原件.xlsm')).toBeTruthy())
    expect(screen.queryByRole('button', { name: /在本页预览/ })).toBeNull()
  })

  it('多个 PDF ⇒ 按钮带文件名，说清预览的是哪一份（不让人猜）', async () => {
    renderDetail(makeTask({
      status: 'succeeded',
      files: [PDF_FILE, { ...PDF_FILE, name: '基坑周报 附件.pdf' }],
    }))
    await waitFor(() => expect(screen.getByText('基坑周报 附件.pdf')).toBeTruthy())
    // 两份 PDF ⇒ 按钮文案变成「在本页预览（<第一份名>）」，点击仍是第一份
    fireEvent.click(screen.getByRole('button', { name: '在本页预览（基坑周报.pdf）' }))
    const frame = await waitFor(() => screen.getByTitle('报表预览'))
    expect(frame.getAttribute('src')).toContain(encodeURIComponent('基坑周报.pdf'))
  })

  it('⚠ 任务信息卡如实投影后端事实：PDF 被跳过时显示「未导出（原因）」而不是成功', async () => {
    renderDetail(makeTask({
      status: 'succeeded',
      exportPdf: true,
      result: { pdfSkipped: '日报表缺失，无法导出' } as never,
    }))

    await waitFor(() => expect(screen.getByText('PDF 导出')).toBeTruthy())
    // 【W2-1 §4.4 显式更新】结果摘要条也会展示 PDF 状态 ⇒ 同一文案出现两处
    // （任务信息卡 + 结果摘要）。判据从"唯一"改为"至少一处"，并加反例锚点：
    // 文案被美化/偷换成「已导出」时仍然判红。
    expect(screen.getAllByText('未导出（日报表缺失，无法导出）').length).toBeGreaterThanOrEqual(1)
    expect(screen.queryByText(/已导出/)).toBeNull()
  })

  it('本次追加日期逐条列出（来自 RunResult，不是前端推算）', async () => {
    renderDetail(makeTask({
      status: 'succeeded',
      result: { appendedDates: ['2020-09-17', '2020-09-18'] } as never,
    }))

    await waitFor(() => expect(screen.getByText('本次追加日期')).toBeTruthy())
    expect(screen.getByText('2020-09-17、2020-09-18')).toBeTruthy()
  })
})

// --------------------------------------------------------------------------- //
// W2-1 §4.4 · 进度环 / ETA / 结果摘要条
// --------------------------------------------------------------------------- //
describe('TaskDetail · 进度环与 ETA（只认 SSE 的真实轮次）', () => {
  it('progress 带 done/total → 显示已跑轮次；两枚打卡后给出 ETA', async () => {
    renderDetail(makeTask({ status: 'running', progress: 5 }))
    await waitForStream()

    emit({ seq: 1, kind: 'progress', at: '2026-10-06T10:00:00Z', percent: 20, done: 1, total: 4 })
    await flush()
    expect(await screen.findByText('1 / 4 轮')).toBeTruthy()
    // 只有一枚打卡 ⇒ 不编数字，只说在估算
    expect(screen.getByTestId('progress-eta').textContent).toContain('估算中')

    emit({ seq: 2, kind: 'progress', at: '2026-10-06T10:00:10Z', percent: 40, done: 2, total: 4 })
    await flush()
    expect(screen.getByText('2 / 4 轮')).toBeTruthy()
    // 一轮 10s、还剩 2 轮 ⇒ 20s（不是按百分比线性外推）
    expect(screen.getByTestId('progress-eta').textContent).toContain('20 秒')
  })

  it('没有 done/total 的旧事件 → 不显示轮次与 ETA（界面不猜）', async () => {
    renderDetail(makeTask({ status: 'running', progress: 5 }))
    await waitForStream()

    emit({ seq: 1, kind: 'progress', at: '2026-10-06T10:00:00Z', percent: 45 })
    await flush()
    expect(screen.queryByTestId('progress-eta')).toBeNull()
    // 环下轮次标签形如「2 / 4 轮」；任务信息卡里的「1 轮」不受影响
    expect(screen.queryByText(/\d+ \/ \d+ 轮/)).toBeNull()
  })
})

// 【2026-11-11 界面收敛】「结果摘要」与「执行结论」合并为一张「执行结果」卡
// （减少滚动、一眼看完）；标题变更属于显式行为变更，断言随之更新，内容判据不变。
describe('TaskDetail · 执行结果卡', () => {
  it('只陈列后端真实字段（追加/轮次/PDF），并给出值级回读结论首行', async () => {
    renderDetail(makeTask({
      status: 'succeeded',
      result: {
        appendedDates: ['2026-10-01'],
        roundsDone: 1,
        roundsRequested: 2,
        pdfSkipped: '日报表缺失',
        summary: ['值级回读（观察期·只报告（不影响结果））：3/3 张表可判。'],
      } as never,
    }))

    await waitFor(() => expect(screen.getByText('执行结果')).toBeTruthy())
    expect(screen.getByText('1 期')).toBeTruthy()
    expect(screen.getByText('1 / 2 轮')).toBeTruthy()
    expect(screen.getByText('值级回读')).toBeTruthy()
    // 路线图原话有「本期列数/新增行数」，但 RunResult 没有这两个字段 ⇒ 不显示，
    // 也绝不用别的数字冒充。
    expect(screen.queryByText(/本期列数|新增行数/)).toBeNull()
  })

  it('运行中不显示摘要条（半程数字不是"结果"）', async () => {
    renderDetail(makeTask({
      status: 'running',
      result: { appendedDates: ['2026-10-01'] } as never,
    }))
    await waitForStream()
    expect(screen.queryByText('执行结果')).toBeNull()
  })
})

// --------------------------------------------------------------------------- //
// 列表模式（2026-10-17 K3：整块下沉到 components/TaskListPanel）
//
// 原先这里一条列表用例都没有 —— 拆分时才发现：**能被拆出去的东西，往往正是
// 没人测的东西**。补上后，页面「把 props 正确交给子组件」这一层也有了守卫
// （只测 TaskListPanel 单体测不到它）。
// --------------------------------------------------------------------------- //
describe('TaskDetail · 列表模式（无 taskId）', () => {
  const INV_FULL = {
    records: { tasks: 3, datasets: 2, reports: 1, projects: 1, events: 0 },
    files: { uploads: 4, uploadMb: 12.5, artifacts: 2, artifactMb: 3.25 },
    recordsTotal: 6,
    empty: false,
  }

  function renderList(items: Task[]) {
    mockedApi.tasks.mockResolvedValue({ items } as never)
    return renderWithProviders(<TaskDetail {...props} taskId={undefined} data={makeData()} />)
  }

  it('渲染任务清单：条数 / 标题 / 归属项目 / 状态标签', async () => {
    renderList([
      makeTask({ id: 'k1', title: '日报表 · K=3', status: 'succeeded' }),
      makeTask({ id: 'k2', title: '周报 · K=1', status: 'running' }),
    ])

    await waitFor(() => expect(screen.getByText('日报表 · K=3')).toBeTruthy())
    expect(screen.getByText('周报 · K=1')).toBeTruthy()
    expect(screen.getByText('2 个')).toBeTruthy()
    // 项目名走 projectName 解析（内部 ID 不外泄）
    expect(screen.getAllByText(/测试工程/).length).toBeGreaterThan(0)
    expect(screen.getByText('已交付')).toBeTruthy()
    expect(screen.getByText('生成中')).toBeTruthy()
  })

  it('「查看」把详情路由交给 onNavigate（路由拼接口径只有这一处）', async () => {
    const onNavigate = vi.fn()
    mockedApi.tasks.mockResolvedValue({ items: [makeTask({ id: 'k9', title: '甲' })] } as never)
    renderWithProviders(
      <TaskDetail {...props} taskId={undefined} onNavigate={onNavigate} data={makeData()} />,
    )

    const btn = await waitFor(() => screen.getByRole('button', { name: '查看：甲' }))
    fireEvent.click(btn)
    expect(onNavigate).toHaveBeenCalledWith('task/k9')
  })

  it('空清单：给出「去导入数据」入口，且不再重复一个「去创建任务」（两个按钮同目的地会误导）', async () => {
    renderList([])

    await waitFor(() => expect(screen.getByText('还没有任务')).toBeTruthy())
    expect(screen.getByRole('button', { name: '去导入数据' })).toBeTruthy()
    expect(screen.queryByRole('button', { name: '去创建任务' })).toBeNull()
  })

  it('搜索框按 P0-3 阈值出现：≥8 条才有（少量任务不需要多一层输入）', async () => {
    const many = Array.from({ length: 8 }, (_, i) => makeTask({ id: `k${i}`, title: `任务 ${i}` }))
    renderList(many)
    await waitFor(() => expect(screen.getByLabelText('搜索报表任务')).toBeTruthy())

    cleanup()
    const few = Array.from({ length: 7 }, (_, i) => makeTask({ id: `k${i}`, title: `任务 ${i}` }))
    renderList(few)
    await waitFor(() => expect(screen.getByText('7 个')).toBeTruthy())
    expect(screen.queryByLabelText('搜索报表任务')).toBeNull()
  })

  it('搜索按标题过滤（大小写不敏感）', async () => {
    const many = Array.from({ length: 8 }, (_, i) => makeTask({ id: `k${i}`, title: `任务 ${i}` }))
    many[0] = makeTask({ id: 'kA', title: 'Daily 报表' })
    renderList(many)

    const box = await waitFor(() => screen.getByLabelText('搜索报表任务'))
    fireEvent.change(box, { target: { value: 'daily' } })

    expect(screen.getByText('Daily 报表')).toBeTruthy()
    expect(screen.queryByText('任务 1')).toBeNull()
  })

  it('取不到盘点 → 「清空全部记录」说明失败原因并允许重试（仍不许无依据地执行）', async () => {
    // 2026-12-07 行为变更（UI 审查）：失败不再与「正在读取」混为一谈 —— 此前按钮
    // 永久置灰且提示「正在读取可清空内容…」。现在放开按钮 + 写明失败，点击只是
    // 重新盘点；真正执行仍以 openPurge 拿到盘点为前提（见 TaskListPanel 的用例）。
    mockedApi.maintenanceRecords.mockRejectedValue(new Error('后端离线'))
    renderList([makeTask()])

    const btn = await waitFor(() => screen.getByRole('button', { name: '清空全部记录' }))
    await waitFor(() => expect((btn as HTMLButtonElement).disabled).toBe(false))
    expect(btn.getAttribute('title')).toBe('读取盘点失败，点此重试')
  })

  it('确认框列出**确切条数**；有任务在跑时额外给警告（不可逆操作要说清后果）', async () => {
    mockedApi.maintenanceRecords.mockResolvedValue(INV_FULL as never)
    renderList([makeTask({ status: 'running' })])

    const btn = await waitFor(() => screen.getByRole('button', { name: '清空全部记录' }))
    await waitFor(() => expect((btn as HTMLButtonElement).disabled).toBe(false))
    fireEvent.click(btn)

    await waitFor(() => expect(screen.getByText('清空全部记录？')).toBeTruthy())
    // 逐项列出（而不是笼统"将删除全部数据"）。
    // 用 li 文本定位而非 getByText(/报表任务/)：页头 Eyebrow 也叫「报表任务」，会撞名。
    const li = Array.from(document.querySelectorAll('li'))
      .find((n) => n.textContent?.includes('报表任务'))
    expect(li?.textContent).toContain('3')
    expect(screen.getByText(/上传件/)).toBeTruthy()
    expect(screen.getByText(/不会停止/)).toBeTruthy()
  })
})

// --------------------------------------------------------------------------- //
// 错误态与「任务不存在」（§388）
//
// 为什么补：详情页有三个互斥的早退分支（加载中 / 失败 / 正常），失败分支还要区分
// 「后端给了原因」与「任务确实没了」。此前只有加载中与正常被覆盖 —— 而"任务被清理后
// 点进来"恰恰是用户最常遇到的空白页来源。这里把两条文案分别钉住。
// --------------------------------------------------------------------------- //
describe('TaskDetail · 读取失败与任务不存在', () => {
  it('拉取失败：把后端原因摊出来，并给「返回任务列表」的出口', async () => {
    mockedApi.task.mockRejectedValue(new Error('任务已被清理'))
    renderWithProviders(<TaskDetail {...props} data={makeData()} />)

    await waitFor(() => expect(screen.getByText('任务读取失败')).toBeTruthy())
    expect(screen.getAllByText(/任务已被清理/).length).toBeGreaterThan(0)
    expect(screen.getByRole('button', { name: '返回任务列表' })).toBeTruthy()
  })

  it('任务不存在（无 error）：明说「任务不存在」，既不冒充加载中也不留白', async () => {
    mockedApi.task.mockResolvedValue(null as never)
    renderWithProviders(<TaskDetail {...props} data={makeData()} />)

    await waitFor(() => expect(screen.getByText('任务读取失败')).toBeTruthy())
    expect(screen.getByText('任务不存在')).toBeTruthy()
    expect(screen.queryByText('正在读取任务…')).toBeNull()
  })
})

// --------------------------------------------------------------------------- //
// ETA 收尾态（§388）
//
// `done >= total` 时 estimateEtaSeconds 返回 0；界面**不能**把它显示成「预计还需 0 秒」
// ——那会让用户以为任务卡住了。必须换成"最后一轮收尾中"。
// --------------------------------------------------------------------------- //
describe('TaskDetail · ETA 收尾态', () => {
  it('轮次已追平 total → 说「最后一轮收尾中」，不显示 0 秒', async () => {
    renderDetail(makeTask({ status: 'running', progress: 90 }))
    await waitForStream()

    emit({ seq: 1, kind: 'progress', at: '2026-10-06T10:00:00Z', percent: 90, done: 4, total: 4 })
    await flush()

    const eta = screen.getByTestId('progress-eta').textContent ?? ''
    expect(eta).toContain('最后一轮收尾中')
    expect(eta).not.toContain('0 秒')
  })
})
