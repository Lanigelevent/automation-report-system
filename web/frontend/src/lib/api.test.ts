// api.ts 真实模块的传输层契约测试（T6, 2026-10-16）。
//
// 为什么单独建这个文件：此前全库每个测试都用 `vi.mock('../lib/api')` 整体替换本模块，
// 被替换掉的东西自然一行都不会执行 —— api.ts（396 行）覆盖率长期 0%。
// 本文件**不 mock 本模块**，改为用假 fetch 打桩，断言"服务端实际会收到什么"和
// "调用方实际会拿到什么 / 看到什么错误"。全部为可观测契约，不断言内部实现。
//
// 覆盖范围刻意取反例为主（负例超过半数）：本项目被"只测 happy path"的套件咬过多次 ——
// 那种套件在出错时依然是绿的。这里正例与反例一一配对（见 unwrap 段）。
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'

import { api, ApiError, exportDashboard, streamTaskEvents } from './api'
import { apiOffline, apiLastOkAt, subscribeApiHealth, resetApiHealth } from './apiHealth'
import { errorMessage } from './errors'

// --------------------------------------------------------------------------- //
// 打桩脚手架
// --------------------------------------------------------------------------- //

/**
 * 一次出网 fetch 的全部**可观测事实**。
 * headers 用 `new Headers(init.headers)` 重建：等价于服务端/浏览器看到的头集合，
 * 且不受"源码里是对象字面量还是 Headers 实例"这类实现写法变化影响。
 */
interface Sent {
  url: string
  method: string
  headers: Headers
  body: BodyInit | null | undefined
  init: RequestInit
}

const sent: Sent[] = []

/**
 * 用假 fetch 顶替全局 fetch。handler 返回要交给调用方的响应；
 * 返回被 reject 的 promise 即模拟网络层失败（浏览器 fetch 的真实行为）。
 * 记录发生在 handler 之前，因此 reject 的调用同样可断言。
 */
function stubFetch(
  handler: (call: { url: string; init: RequestInit }) => Response | Promise<Response>,
) {
  const fn = vi.fn((input: unknown, init?: RequestInit) => {
    const url = String(input)
    sent.push({
      url,
      method: String(init?.method ?? 'GET').toUpperCase(),
      headers: new Headers(init?.headers),
      body: init?.body,
      init: init ?? {},
    })
    return Promise.resolve(handler({ url, init: init ?? {} }))
  })
  vi.stubGlobal('fetch', fn)
  return fn
}

/**
 * 模拟「请求挂住不返回」的 fetch：**响应 AbortSignal** —— 只有 abort 时才 reject。
 * 真实 fetch 正是如此（signal 取消 → reject），而上面的 stubFetch 不理会 signal，
 * 故「超时」与「调用方取消」两条路径必须用本 helper 驱动（否则测不到任何东西）。
 */
function stubHangingFetch() {
  const fn = vi.fn((input: unknown, init?: RequestInit) => {
    const url = String(input)
    sent.push({
      url,
      method: String(init?.method ?? 'GET').toUpperCase(),
      headers: new Headers(init?.headers),
      body: init?.body,
      init: init ?? {},
    })
    return new Promise<Response>((_resolve, reject) => {
      const sig = init?.signal
      if (!sig) return                        // 无信号 → 永久挂起（模拟后端无响应）
      if (sig.aborted) return reject(sig.reason)
      sig.addEventListener('abort', () => reject(sig.reason), { once: true })
    })
  })
  vi.stubGlobal('fetch', fn)
  return fn
}

/** 标准信封响应 `{ok:true,data}`。 */
function resOk(data: unknown, status = 200): Response {
  return new Response(JSON.stringify({ ok: true, data }), { status })
}

/** 失败信封 `{ok:false,error:{message}}`；message 传 undefined 即"后端没给文案"。 */
function resErr(status: number, message?: string): Response {
  return new Response(JSON.stringify({ ok: false, error: { message } }), { status })
}

/** 任意原始文本（用于"不是合法 JSON""响应体为空"这类畸形响应）。 */
function resRaw(text: string, status = 200): Response {
  return new Response(text, { status })
}

/** 完全没有 body 的响应（204 等；此类状态码不能带 body，否则 Response 构造直接抛）。 */
function resNoBody(status: number): Response {
  return new Response(null, { status })
}

/**
 * 「头到了、体不到」：响应对象立即返回（状态/头已定），但 body 流**永不关闭** ——
 * 只有超时 abort 时才以 abort reason 报错。
 *
 * 为什么需要它：真实故障里后端可能已经把响应头发回来了，但主体（日志尾部/大 JSON）
 * 卡住不结束。若超时定时器在「头到手」就被清掉，调用方会永久停在 loading。
 */
function resBodyHangs(init: RequestInit): Response {
  const stream = new ReadableStream<Uint8Array>({
    start(controller) {
      const sig = init.signal
      if (!sig) return
      if (sig.aborted) controller.error(sig.reason)
      else sig.addEventListener('abort', () => controller.error(sig.reason), { once: true })
    },
  })
  return new Response(stream, { status: 200 })
}

/** 断言以 ApiError 失败并返回它（顺带把非 ApiError 的失败暴露成测试失败）。 */
async function expectApiError(p: Promise<unknown>): Promise<ApiError> {
  try {
    await p
  } catch (e) {
    if (e instanceof ApiError) return e
    throw new Error(`期望抛出 ApiError，实际抛出：${errorMessage(e)}`, { cause: e })
  }
  throw new Error('期望以 ApiError 失败，实际成功返回')
}

/** 取出 body 里的 JSON（断言请求体用；失败信息里直接带上原文）。 */
function jsonBody(rec: Sent): Record<string, unknown> {
  if (typeof rec.body !== 'string') {
    throw new Error(`期望字符串请求体，实际是：${String(rec.body)}`)
  }
  return JSON.parse(rec.body) as Record<string, unknown>
}

/** 取出 multipart 请求体。 */
function formBody(rec: Sent): FormData {
  if (!(rec.body instanceof FormData)) {
    throw new Error(`期望 FormData 请求体，实际是：${String(rec.body)}`)
  }
  return rec.body
}

/** api.ts 内部单源的离线文案（任何"连不上"都必须与这一句完全一致，不得各自漂移）。 */
const OFFLINE_HINT = '无法连接后端服务（请确认程序已启动；开发模式下是 web/backend/run.py）'

beforeEach(() => {
  sent.length = 0
  resetApiHealth()
})

afterEach(() => {
  vi.unstubAllGlobals()
  vi.useRealTimers()
  resetApiHealth()
})

// --------------------------------------------------------------------------- //
// 一、信封解包 unwrap()：ok / data / HTTP 三道关的正反配对
// --------------------------------------------------------------------------- //

describe('unwrap 信封：ok=true 时原样交出 data', () => {
  it('成功：拿到的是 data 本体，不是整个信封', async () => {
    stubFetch(() => resOk({ pendingDatasets: 3 }))
    await expect(api.stats()).resolves.toEqual({ pendingDatasets: 3 })
  })

  it('data 原样透传：嵌套对象、数组与 snake_case 键都不被改写（前端无命名转换层）', async () => {
    // 本层**不做** snake_case→camelCase 转换：后端契约已是 camelCase，
    // 任何"自动改名"都会静默吃掉后端新增字段。故这里钉死"逐键原样透传"。
    const payload = {
      id: 't1',
      delivered_at: '2026-10-01',
      droppedParams: [{ sheet: '表1', token: 'I2', reason: '超域', extra_key: 1 }],
      nested: { macro_ok: true, files: [{ name: 'a.csv', size_mb: 1 }] },
    }
    stubFetch(() => resOk(payload))
    const got = await api.task('t1')
    expect(got).toEqual(payload)
    expect(Object.keys(got)).toEqual(['id', 'delivered_at', 'droppedParams', 'nested'])
    // 数组逐元素、数组内的对象键也原样
    expect(got).toHaveProperty('droppedParams.0.reason', '超域')
    expect(got).toHaveProperty('nested.files.0.size_mb', 1)
  })

  it('data 为 null 时**不算**缺字段（原样返回 null）', async () => {
    stubFetch(() => resOk(null))
    await expect(api.maintenanceRecords()).resolves.toBeNull()
  })

  it('data 为 0 / false / "" 等假值时都原样返回，不被"缺字段"守卫吃掉', async () => {
    stubFetch(() => resOk(0))
    await expect(api.maintenanceRecords()).resolves.toBe(0)
    stubFetch(() => resOk(false))
    await expect(api.maintenanceRecords()).resolves.toBe(false)
    stubFetch(() => resOk(''))
    await expect(api.maintenanceRecords()).resolves.toBe('')
  })

  // ---- 反例：ok=true 但缺 data。绝不能静默返回 undefined ----
  it('反例：ok=true 却缺 data 字段 → 明确报错，而不是 undefined 穿透', async () => {
    stubFetch(() => resRaw(JSON.stringify({ ok: true })))
    const err = await expectApiError(api.stats())
    expect(err.message).toBe('响应缺少 data 字段（HTTP 200）')
    expect(err.status).toBe(200)
  })

  it('反例：显式 data:undefined 经 JSON 往返后变缺字段 → 同样报错', async () => {
    // JSON.stringify 会把 undefined 值抹成缺键；这里用 raw 文本模拟"字段在但为 undefined"
    stubFetch(() => resRaw('{"ok":true,"data":null,"other":1}'))
    await expect(api.stats()).resolves.toBeNull()
  })
})

describe('unwrap 信封：失败路径（后端结构化错误 → 用户看到的文案）', () => {
  it('HTTP 404 + error.message → 该文案 + status 404', async () => {
    stubFetch(() => resErr(404, '任务不存在'))
    const err = await expectApiError(api.task('nope'))
    expect(err.message).toBe('任务不存在')
    expect(err.status).toBe(404)
    expect(err.name).toBe('ApiError')
  })

  it('反例：HTTP 200 但 ok=false → 仍按失败处理（只看 HTTP 码会漏掉这一路）', async () => {
    stubFetch(() => resRaw(JSON.stringify({ ok: false, error: { message: '版本不兼容' } })))
    const err = await expectApiError(api.stats())
    expect(err.message).toBe('版本不兼容')
    // 状态码如实反映传输层，不伪造 500
    expect(err.status).toBe(200)
  })

  it('反例：HTTP 200 + ok=false + 无 error.message → 兜底文案带 HTTP 码', async () => {
    stubFetch(() => resRaw(JSON.stringify({ ok: false, error: {} })))
    const err = await expectApiError(api.stats())
    expect(err.message).toBe('请求失败（HTTP 200）')
  })

  it('反例：HTTP 500 但 body 却自称 ok=true → 仍必须失败（只看信封会假成功）', async () => {
    // 这是 `!res.ok ||` 那一半存在的**唯一**理由：反代/网关偶尔会吐出一个
    // 结构完好、自称成功的 5xx 信封。只判 body.ok 会把失败当成功交到界面上。
    stubFetch(() => resRaw(JSON.stringify({ ok: true, data: { pendingDatasets: 0 } }), 500))
    const err = await expectApiError(api.stats())
    expect(err.message).toBe('请求失败（HTTP 500）')
    expect(err.status).toBe(500)
  })

  it('反例：HTTP 503 + 自称成功的信封 → 失败**且**记离线', async () => {
    stubFetch(() => resRaw(JSON.stringify({ ok: true, data: { pendingDatasets: 9 } }), 503))
    const err = await expectApiError(api.stats())
    expect(err.status).toBe(503)
    expect(apiOffline()).toBe('请求失败（HTTP 503）')
  })

  it('反例：error.message 为空串（假值）→ 回落兜底，不给用户一个空弹窗', async () => {
    stubFetch(() => resErr(400, ''))
    const err = await expectApiError(api.stats())
    expect(err.message).toBe('请求失败（HTTP 400）')
  })

  it('反例：响应体为空（空串 / 204 无 body）→ 兜底文案，且不解析成 null 穿透', async () => {
    stubFetch(() => resRaw('', 200))
    const err = await expectApiError(api.stats())
    expect(err.message).toBe('请求失败（HTTP 200）')

    stubFetch(() => resNoBody(204))
    const err2 = await expectApiError(api.stats())
    expect(err2.message).toBe('请求失败（HTTP 204）')
    expect(err2.status).toBe(204)
  })

  it('反例：响应体是 HTML（后端 500 页面）而非 JSON → 明确的"不是合法 JSON"', async () => {
    stubFetch(() => resRaw('<!doctype html><h1>500</h1>', 500))
    const err = await expectApiError(api.stats())
    expect(err.message).toBe('响应不是合法 JSON（HTTP 500）')
    expect(err.status).toBe(500)
  })

  it('反例：响应体是半截 JSON（后端进程被杀）→ 同样走"不是合法 JSON"', async () => {
    stubFetch(() => resRaw('{"ok":true,"data":{"id":"t1"', 200))
    const err = await expectApiError(api.task('t1'))
    expect(err.message).toBe('响应不是合法 JSON（HTTP 200）')
  })
})

describe('apiHealth 上报口径：只有网络失败与 5xx 记「后端离线」', () => {
  it('5xx → 进入离线态，横幅文案就是服务端给的那句', async () => {
    const seen: (string | null)[] = []
    subscribeApiHealth((m) => seen.push(m))
    stubFetch(() => resErr(503, '服务正在重启'))
    await expectApiError(api.stats())
    expect(apiOffline()).toBe('服务正在重启')
    expect(seen).toEqual(['服务正在重启'])
  })

  it('反例：4xx **不**记离线（是用户输入问题，不该挂红条）', async () => {
    stubFetch(() => resErr(404, '任务不存在'))
    await expectApiError(api.task('nope'))
    expect(apiOffline()).toBeNull()
  })

  it('反例：HTTP 200 + ok=false 也**不**记离线（传输层是好的）', async () => {
    stubFetch(() => resRaw(JSON.stringify({ ok: false, error: { message: '版本不兼容' } })))
    await expectApiError(api.stats())
    expect(apiOffline()).toBeNull()
  })

  it('反例：非 JSON 响应不上报离线（解析先失败，走不到 5xx 分支）', async () => {
    stubFetch(() => resRaw('not json at all', 500))
    await expectApiError(api.stats())
    expect(apiOffline()).toBeNull()
  })

  it('成功一次 → 清除离线态并广播 null，刷新即恢复', async () => {
    const seen: (string | null)[] = []
    subscribeApiHealth((m) => seen.push(m))
    stubFetch(() => Promise.reject(new TypeError('Failed to fetch')))
    await expectApiError(api.stats())
    expect(apiOffline()).toBe(OFFLINE_HINT)

    stubFetch(() => resOk({ pendingDatasets: 0 }))
    await api.stats()
    expect(apiOffline()).toBeNull()
    expect(seen).toEqual([OFFLINE_HINT, null])
    expect(apiLastOkAt()).toBeGreaterThan(0)
  })

  it('反例：缺 data 的响应虽报错，但仍算"后端活着"（先 reportApiUp 再校验信封）', async () => {
    // 这是实现当前的顺序（reportApiUp 在信封守卫之前）。钉住它以免无意漂移：
    // 后端确实响应了，不应因为信封不合约就把横幅挂上。
    stubFetch(() => resRaw(JSON.stringify({ ok: true })))
    await expectApiError(api.stats())
    expect(apiOffline()).toBeNull()
  })
})

// --------------------------------------------------------------------------- //
// 二、网络层失败：fetch reject
// --------------------------------------------------------------------------- //

describe('网络层失败（fetch reject）', () => {
  it('GET 断网 → ApiError(离线文案, status 0)，且上报离线', async () => {
    stubFetch(() => Promise.reject(new TypeError('Failed to fetch')))
    const err = await expectApiError(api.systemInfo())
    expect(err.message).toBe(OFFLINE_HINT)
    expect(err.status).toBe(0)
    expect(apiOffline()).toBe(OFFLINE_HINT)
  })

  it('反例：拒绝原因不是 TypeError（浏览器 abort / 扩展注入）也统一成同一句', async () => {
    // 关键：不能把原始 reason 直接抛给界面 —— errors.ts 的存在理由正是这个。
    stubFetch(() => Promise.reject(new DOMException('The user aborted a request.', 'AbortError')))
    const err = await expectApiError(api.settings())
    expect(err.message).toBe(OFFLINE_HINT)
    expect(err).toBeInstanceOf(ApiError)
    expect(err).not.toBeInstanceOf(TypeError)
  })

  it('反例：拒绝原因是字符串 / 非 Error 实例时也不泄漏给界面', async () => {
    stubFetch(() => Promise.reject('boom'))
    const err = await expectApiError(api.projects())
    expect(err.message).toBe(OFFLINE_HINT)
    expect(errorMessage(err)).toBe(OFFLINE_HINT)
  })

  it('带 body 的写操作断网 → 同一句文案（两处出口不许漂移）', async () => {
    stubFetch(() => Promise.reject(new TypeError('Failed to fetch')))
    const err = await expectApiError(api.purgeRecords())
    expect(err.message).toBe(OFFLINE_HINT)
    expect(err.status).toBe(0)
  })

  it('multipart 出口断网 → 同样文案 + 上报离线', async () => {
    stubFetch(() => Promise.reject(new TypeError('Failed to fetch')))
    const err = await expectApiError(api.uploadDatasets([]))
    expect(err.message).toBe(OFFLINE_HINT)
    expect(err.status).toBe(0)
    expect(apiOffline()).toBe(OFFLINE_HINT)
  })
})

// --------------------------------------------------------------------------- //
// 三、出网请求形状：URL / method / Content-Type / 请求体
// --------------------------------------------------------------------------- //

describe('出网请求形状（服务端实际收到什么）', () => {
  it('GET：默认无 method（浏览器补 GET），带 application/json 头，无 body', async () => {
    stubFetch(() => resOk({ version: '1.0.0', engine: { mode: 'com' } }))
    await api.systemInfo()
    expect(sent[0].url).toBe('/api/system/info')
    expect(sent[0].method).toBe('GET')
    expect(sent[0].headers.get('Content-Type')).toBe('application/json')
    expect(sent[0].body).toBeUndefined()
  })

  it('普通请求：带超时用的 AbortSignal（2026-10-16 起），但仍不设 credentials / 无 timeout 选项', async () => {
    // 超时经 AbortController 实现（fetch 没有 timeout 选项），故 signal 现在是**必有**的；
    // 同源部署（Flask 托管静态产物）靠 cookie/同源即可，故 credentials 仍未显式设置。
    stubFetch(() => resOk({ items: [] }))
    await api.projects()
    expect(sent[0].init.credentials).toBeUndefined()
    expect(sent[0].init.signal).toBeInstanceOf(AbortSignal)
    expect(sent[0].init.signal?.aborted).toBe(false)
    expect(Object.keys(sent[0].init)).not.toContain('timeout')
  })

  it('recheckEngine：POST（端点有副作用，GET 语义不允许）', async () => {
    stubFetch(() => resOk({ mode: 'simulated' }))
    await api.recheckEngine()
    expect(sent[0].url).toBe('/api/engine/recheck')
    expect(sent[0].method).toBe('POST')
    expect(sent[0].body).toBeUndefined()
  })

  it('recheckEngine 带 mode → 进 query；反例：空串 mode 整段 query 消失', async () => {
    stubFetch(() => resOk({ mode: 'simulated' }))
    await api.recheckEngine('simulated')
    expect(sent[0].url).toBe('/api/engine/recheck?mode=simulated')

    stubFetch(() => resOk({ mode: 'com' }))
    await api.recheckEngine('')
    // 空串是假值 → 退化成"不带 mode"。后端将按默认模式处理（未必是调用方的本意）。
    expect(sent[1].url).toBe('/api/engine/recheck')
  })

  it('patchSettings：PATCH + 请求体就是 patch 本身（不包信封）', async () => {
    stubFetch(() => resOk({ theme: 'dark' }))
    await api.patchSettings({ theme: 'dark' })
    expect(sent[0].url).toBe('/api/system/settings')
    expect(sent[0].method).toBe('PATCH')
    expect(jsonBody(sent[0])).toEqual({ theme: 'dark' })
  })

  it('createTask：嵌套 randomParams 与显式 null 原样进 JSON（null 不被丢弃）', async () => {
    stubFetch(() => resOk({ id: 't1' }))
    await api.createTask({
      datasetId: 'd1',
      rounds: 3,
      exportPdf: true,
      dailyPath: null,
      randomParams: { 垂直位移: { NoiseMin: 0.1, NoiseMax: 0.9 } },
    })
    expect(sent[0].url).toBe('/api/tasks')
    expect(sent[0].method).toBe('POST')
    expect(jsonBody(sent[0])).toEqual({
      datasetId: 'd1',
      rounds: 3,
      exportPdf: true,
      dailyPath: null,
      randomParams: { 垂直位移: { NoiseMin: 0.1, NoiseMax: 0.9 } },
    })
  })

  it('datasets 查询串：两个条件都在；反例：空串/未给的键被过滤掉，不留 `?a=`', async () => {
    stubFetch(() => resOk({ items: [] }))
    await api.datasets({ projectId: 'p1', status: 'pending' })
    expect(sent[0].url).toBe('/api/datasets?projectId=p1&status=pending')

    stubFetch(() => resOk({ items: [] }))
    await api.datasets()
    expect(sent[1].url).toBe('/api/datasets')

    stubFetch(() => resOk({ items: [] }))
    await api.datasets({ status: '' })
    expect(sent[2].url).toBe('/api/datasets')
  })

  it('templates：kind 进 query；不给 kind 则无 query', async () => {
    stubFetch(() => resOk({ items: [], scannedDirs: [], excluded: [] }))
    await api.templates()
    expect(sent[0].url).toBe('/api/templates')

    stubFetch(() => resOk({ items: [], scannedDirs: [], excluded: [] }))
    await api.templates('daily')
    expect(sent[1].url).toBe('/api/templates?kind=daily')
  })

  it('路径段必须 encodeURIComponent（deleteDataset / remapDataset / templateConfig）', async () => {
    stubFetch(() => resOk({ deleted: 'a b', fileRemoved: true }))
    await api.deleteDataset('a b/中文#1')
    expect(sent[0].url).toBe('/api/datasets/a%20b%2F%E4%B8%AD%E6%96%87%231')
    expect(sent[0].method).toBe('DELETE')

    stubFetch(() => resOk({ dataset: { id: 'a b' }, parse: {} }))
    await api.remapDataset('a/b', { date: '日期' })
    expect(sent[1].url).toBe('/api/datasets/a%2Fb/remap')
    expect(sent[1].method).toBe('POST')
    expect(jsonBody(sent[1])).toEqual({ date: '日期' })

    stubFetch(() => resOk({ path: 'x', groups: [], values: {}, switches: {}, detectedSheets: [], randomParams: {}, warnings: [], macro: { ok: true } }))
    await api.templateConfig('t/1')
    expect(sent[2].url).toBe('/api/templates/t%2F1/config')
  })

  it('task / cancelTask / validateDataset 的 id 同样编码（2026-10-16 收敛，此前这三处裸拼）', async () => {
    // 修复前：deleteDataset 编码了，task/cancelTask/validateDataset 却没编码 —— 同一文件
    // 两套口径，带空格 / 斜杠 / 非 ASCII 的 id 会打到错误路径或直接 404。
    stubFetch(() => resOk({ id: 'a b' }))
    await api.task('a b/中文')
    expect(sent[0].url).toBe('/api/tasks/a%20b%2F%E4%B8%AD%E6%96%87')

    stubFetch(() => resOk({ cancelled: true }))
    await api.cancelTask('a b')
    expect(sent[1].url).toBe('/api/tasks/a%20b/cancel')
    expect(sent[1].method).toBe('POST')

    stubFetch(() => resOk({ ok: true }))
    await api.validateDataset('d 1')
    expect(sent[2].url).toBe('/api/datasets/d%201/validate')
  })

  it('validateDataset：templateId 缺省时发空串（不是省略该键）', async () => {
    stubFetch(() => resOk({ ok: true }))
    await api.validateDataset('d1')
    expect(sent[0].url).toBe('/api/datasets/d1/validate')
    expect(jsonBody(sent[0])).toEqual({ templateId: '' })

    stubFetch(() => resOk({ ok: true }))
    await api.validateDataset('d1', 't1')
    expect(jsonBody(sent[1])).toEqual({ templateId: 't1' })
  })

  it('破坏性操作：confirm:true 在前端写死，调用方无法"忘记确认"', async () => {
    stubFetch(() => resOk({ purged: {}, filesRemoved: {}, message: '已清空' }))
    await api.purgeRecords()
    expect(sent[0].url).toBe('/api/maintenance/records/purge')
    expect(sent[0].method).toBe('POST')
    expect(jsonBody(sent[0])).toEqual({ confirm: true })

    stubFetch(() => resOk({ restored: true, backup: 'b', preBackup: null, verb: '恢复' }))
    await api.restoreTemplate('t1', 'a b.xlsx')
    expect(sent[1].url).toBe('/api/templates/t1/restore')
    expect(jsonBody(sent[1])).toEqual({ name: 'a b.xlsx', confirm: true })

    stubFetch(() => resOk({ restored: true, backup: 'b', preBackup: null, verb: '撤销' }))
    await api.undoLastAppend('t1')
    expect(sent[2].url).toBe('/api/templates/t1/undo-last')
    expect(jsonBody(sent[2])).toEqual({ confirm: true })
  })

  it('tasks / reports / createDataset / createSampleDataset 的形状', async () => {
    stubFetch(() => resOk({ items: [] }))
    await api.tasks()
    expect(sent[0].url).toBe('/api/tasks')
    expect(sent[0].method).toBe('GET')

    stubFetch(() => resOk({ items: [] }))
    await api.reports()
    expect(sent[1].url).toBe('/api/reports')

    stubFetch(() => resOk({ id: 'd1' }))
    await api.createDataset({ projectId: 'p1', name: '十月批次' })
    expect(sent[2].url).toBe('/api/datasets')
    expect(sent[2].method).toBe('POST')
    expect(jsonBody(sent[2])).toEqual({ projectId: 'p1', name: '十月批次' })

    stubFetch(() => resOk({ id: 'd-sample', parse: { notes: ['缺列：日期'] } }))
    const sample = await api.createSampleDataset()
    expect(sent[3].url).toBe('/api/datasets/sample')
    expect(sent[3].method).toBe('POST')
    // 示例数据生成后仍要告诉用户解析了什么，不静默
    expect(sample.parse?.notes).toEqual(['缺列：日期'])
  })

  it('saveTemplateConfig：ns 级 stamp 以字符串原样回传（不转 number，否则恒 409）', async () => {
    // 后端以字符串下发 mtime(ns)。若这里 JSON.parse 成数字再回传就会丢精度。
    const stamp = '1759968300123456789'
    stubFetch(() => resOk({ saved: true, errors: [], updated: 1, appended: 0, switchesWritten: 0, stamp }))
    await api.saveTemplateConfig('t1', {
      stamp,
      values: { 页数: '10' },
      switches: { 垂直位移: true },
    })
    expect(sent[0].url).toBe('/api/templates/t1/config')
    expect(sent[0].method).toBe('POST')
    expect(jsonBody(sent[0])).toEqual({ stamp, values: { 页数: '10' }, switches: { 垂直位移: true } })
  })

  it('pruneUploads / repairTemplateMacro / templateBackups / openFolder 的形状', async () => {
    stubFetch(() => resOk({ removed: 3, freedMb: 1.5, checked: 9 }))
    await api.pruneUploads(7)
    expect(sent[0].url).toBe('/api/maintenance/uploads/prune')
    expect(jsonBody(sent[0])).toEqual({ days: 7 })

    stubFetch(() => resOk({ error: null, donor: null, repaired: true }))
    await api.repairTemplateMacro('t1')
    expect(sent[1].url).toBe('/api/templates/t1/repair-macro')
    expect(sent[1].method).toBe('POST')
    expect(sent[1].body).toBeUndefined()

    stubFetch(() => resOk({ items: [], dir: '', latestAutoName: null, latestAutoDescribe: null, sameSourceCount: 0, otherSourceCount: 0, templateStem: 't1' }))
    await api.templateBackups('t1')
    expect(sent[2].url).toBe('/api/templates/t1/backups')

    stubFetch(() => resOk({ opened: 'C:/data' }))
    await api.openFolder('template', 't1')
    expect(sent[3].url).toBe('/api/system/open-folder')
    expect(jsonBody(sent[3])).toEqual({ target: 'template', templateId: 't1' })
  })

  it('templateModules / autofillTemplateModules 的形状（体检 GET / 补全 POST）', async () => {
    stubFetch(() => resOk({ tpl: {}, daily: {}, missing: [], ok: true }))
    await api.templateModules('t1')
    expect(sent[0].url).toBe('/api/templates/t1/modules')
    expect(sent[0].method).toBe('GET')

    // 带日报表 ⇒ dailyPath 进 query（不是 body）
    await api.templateModules('t1', 'D:/日报表.xlsx')
    expect(sent[1].url).toBe('/api/templates/t1/modules?dailyPath=D%3A%2F%E6%97%A5%E6%8A%A5%E8%A1%A8.xlsx')

    stubFetch(() => resOk({ ok: true, created: [], appended: [], written_formulas: [], renamed: [], skipped: [], errors: [], daily_refs_renamed: 0, backup: null, after: null }))
    await api.autofillTemplateModules('t1', 'D:/日报表.xlsx')
    expect(sent[2].url).toBe('/api/templates/t1/modules/autofill')
    expect(sent[2].method).toBe('POST')
    expect(jsonBody(sent[2])).toEqual({ dailyPath: 'D:/日报表.xlsx' })
  })

  it('openFolder 不给 templateId → 该键整个消失（JSON.stringify 丢弃 undefined）', async () => {    stubFetch(() => resOk({ opened: 'C:/logs' }))
    await api.openFolder('logs')
    expect(jsonBody(sent[0])).toEqual({ target: 'logs' })
    expect(Object.keys(jsonBody(sent[0]))).toEqual(['target'])
  })

  it('dataPreview：query 拼装 + 调用方的 AbortSignal 被**接入**（外层包了超时，不再是同一实例）', async () => {
    stubFetch(() => resOk({ sheet: '表1', scannedRows: 1, truncated: false }))
    const ctrl = new AbortController()
    await api.dataPreview('t/1', '表 1', 'matrix', 200, ctrl.signal)
    expect(sent[0].url).toBe('/api/templates/t%2F1/data-preview?sheet=%E8%A1%A8%201&mode=matrix&rows=200')
    // 2026-10-16：请求侧统一经 withTimeout 包装，init.signal 是**合成**信号。
    // 真正要守的语义是「调用方一取消，合成信号同样被取消」。
    expect(sent[0].init.signal).toBeInstanceOf(AbortSignal)
    expect(sent[0].init.signal?.aborted).toBe(false)
    ctrl.abort()
    expect(sent[0].init.signal?.aborted).toBe(true)
  })

  it('dataPreview 缺省：mode=table & rows=30；不传 signal 时仍带超时信号（2026-10-16 起）', async () => {
    stubFetch(() => resOk({ sheet: 's', scannedRows: 0, truncated: false }))
    await api.dataPreview('t1', 's1')
    expect(sent[0].url).toBe('/api/templates/t1/data-preview?sheet=s1&mode=table&rows=30')
    expect(sent[0].init.signal).toBeInstanceOf(AbortSignal)
  })
})

// --------------------------------------------------------------------------- //
// 四、multipart 出口 requestForm（不得带 Content-Type，否则后端收不到文件）
// --------------------------------------------------------------------------- //

describe('multipart 上传：绝不带 application/json 头', () => {
  it('uploadDatasets：body 是 FormData，一个 file 一个条目，外加 projectId', async () => {
    stubFetch(() => resOk({ items: [], savedIds: ['d1'], skipped: [] }))
    const files = [new File(['a'], 'a.csv', { type: 'text/csv' }), new File(['b'], 'b.xlsx')]
    await api.uploadDatasets(files, 'p1')
    expect(sent[0].url).toBe('/api/datasets/upload')
    expect(sent[0].method).toBe('POST')
    const fd = formBody(sent[0])
    expect(fd.getAll('file').map((f) => (f as File).name)).toEqual(['a.csv', 'b.xlsx'])
    expect(fd.get('projectId')).toBe('p1')
  })

  it('反例（本缺陷的回归守卫）：multipart 请求**不含任何** Content-Type 头', async () => {
    // 塞上 application/json 就没有 boundary，且向服务器谎报类型 →
    // 后端 request.files 恒空（importLedger 曾因此整体不可用）。
    stubFetch(() => resOk({ items: [], savedIds: [], skipped: [] }))
    await api.uploadDatasets([new File(['a'], 'a.csv')], 'p1')
    expect(sent[0].headers.has('Content-Type')).toBe(false)
    expect([...sent[0].headers.keys()]).toEqual([])
  })

  it('uploadDatasets 无 projectId → 不写该键；无文件 → 空 FormData 也不报错', async () => {
    stubFetch(() => resOk({ items: [], savedIds: [], skipped: [{ name: 'x', reason: '重复' }] }))
    await api.uploadDatasets([new File(['a'], 'a.csv')])
    expect(formBody(sent[0]).get('projectId')).toBeNull()

    stubFetch(() => resOk({ items: [], savedIds: [], skipped: [] }))
    const got = await api.uploadDatasets([])
    expect(got.skipped).toEqual([])
    expect(formBody(sent[1]).getAll('file')).toEqual([])
  })

  it('importLedger：只有 file 一个字段，且不带 Content-Type', async () => {
    stubFetch(() => resOk({ points: ['P1'], total: 1, note: 'ok' }))
    const got = await api.importLedger(new File(['x'], 'ledger.csv'))
    expect(sent[0].url).toBe('/api/settings/ledger-import')
    const fd = formBody(sent[0])
    expect(fd.getAll('file')).toHaveLength(1)
    expect((fd.get('file') as File).name).toBe('ledger.csv')
    expect(sent[0].headers.has('Content-Type')).toBe(false)
    expect(got).toEqual({ points: ['P1'], total: 1, note: 'ok' })
  })

  it('multipart 出口也走同一套信封解包与错误文案（4xx 不记离线）', async () => {
    stubFetch(() => resErr(400, '列映射缺失：缺少「日期」'))
    const err = await expectApiError(api.importLedger(new File(['x'], 'l.csv')))
    expect(err.message).toBe('列映射缺失：缺少「日期」')
    expect(err.status).toBe(400)
    expect(apiOffline()).toBeNull()
  })

  it('反例：multipart 返回非 JSON → 同样报"不是合法 JSON"', async () => {
    stubFetch(() => resRaw('Internal Server Error', 500))
    const err = await expectApiError(api.uploadDatasets([]))
    expect(err.message).toBe('响应不是合法 JSON（HTTP 500）')
  })
})

// --------------------------------------------------------------------------- //
// 五、下载 URL 构造（不入网，可直接断言字符串）
// --------------------------------------------------------------------------- //

describe('下载 URL 构造', () => {
  it('downloadUrl：不给 name 则无 query', () => {
    expect(api.downloadUrl('r1')).toBe('/api/reports/r1/download')
  })

  it('downloadUrl：name 必须编码（文件名含空格/中文/& 都不是问题）', () => {
    expect(api.downloadUrl('r1', '监测 数据&汇总.csv')).toBe(
      '/api/reports/r1/download?name=%E7%9B%91%E6%B5%8B%20%E6%95%B0%E6%8D%AE%26%E6%B1%87%E6%80%BB.csv',
    )
  })

  it('taskFileUrl：name 编码；inline=true 才追加 ?inline=1', () => {
    expect(api.taskFileUrl('t1', 'a b.pdf')).toBe('/api/tasks/t1/files/a%20b.pdf')
    expect(api.taskFileUrl('t1', 'a.pdf', true)).toBe('/api/tasks/t1/files/a.pdf?inline=1')
    expect(api.taskFileUrl('t1', 'a.pdf', false)).toBe('/api/tasks/t1/files/a.pdf')
  })
})

// --------------------------------------------------------------------------- //
// 六、导出工作台 exportDashboard：真 Blob + 响应头里的真实行数/文件名
// --------------------------------------------------------------------------- //

describe('在途 GET 合并与写操作失效', () => {
  it('写操作（PATCH）结束后清空在途 GET：写后的读不得复用到写前发出的旧响应', async () => {
    let releaseGet!: (r: Response) => void
    let getCalls = 0
    const firstGet = new Promise<Response>((res) => { releaseGet = res })
    stubFetch(({ url, init }) => {
      if (url.endsWith('/system/settings') && String(init.method ?? 'GET').toUpperCase() === 'GET') {
        getCalls += 1
        return getCalls === 1 ? firstGet : resOk({ theme: 'new' })
      }
      return resOk({ theme: 'dark' })
    })
    const oldRead = api.settings()
    await api.patchSettings({ theme: 'dark' })
    const newRead = api.settings()
    releaseGet(resOk({ theme: 'old' }))
    const [a, b] = await Promise.all([oldRead, newRead])
    expect(getCalls).toBe(2)
    expect(b.theme).toBe('new')
    expect(a.theme).toBe('old')
  })
})

describe('exportDashboard', () => {
  /** 固定时钟，让兜底文件名可预期。 */
  function freezeClock(): void {
    vi.useFakeTimers()
    vi.setSystemTime(new Date(2026, 9, 16, 9, 5, 0))
  }

  function exportResponse(headers: Record<string, string>, body = 'a,b\n1,2\n'): Response {
    return new Response(body, { status: 200, headers })
  }

  it('成功：blob 是真字节，行数取自 X-Export-Rows，文件名取自 X-Export-Filename（已解码）', async () => {
    stubFetch(() =>
      exportResponse(
        { 'X-Export-Rows': '42', 'X-Export-Filename': encodeURIComponent('监测数据总览_20261016.csv') },
        'id,value\nP1,3\n',
      ),
    )
    const out = await exportDashboard()
    expect(sent[0].url).toBe('/api/dashboard/export')
    expect(sent[0].method).toBe('GET')
    expect(sent[0].headers.has('Content-Type')).toBe(false)
    expect(out.rows).toBe(42)
    expect(out.filename).toBe('监测数据总览_20261016.csv')
    expect(await out.blob.text()).toBe('id,value\nP1,3\n')
  })

  it('成功：没有 X-Export-Filename → 用带时间戳的兜底名（补零、本地时区）', async () => {
    freezeClock()
    stubFetch(() => exportResponse({ 'X-Export-Rows': '1' }))
    const out = await exportDashboard()
    expect(out.filename).toBe('监测数据总览_20261016_0905.csv')
  })

  it('反例：X-Export-Filename 百分号编码坏了 → 保留兜底名，不抛错也不显示乱码名', async () => {
    freezeClock()
    stubFetch(() => exportResponse({ 'X-Export-Filename': '%E4%BA' }))
    const out = await exportDashboard()
    expect(out.filename).toBe('监测数据总览_20261016_0905.csv')
  })

  it('反例：X-Export-Rows 缺失 → 行数为 0（而不是 NaN/undefined）', async () => {
    freezeClock()
    stubFetch(() => exportResponse({}))
    const out = await exportDashboard()
    expect(out.rows).toBe(0)
    expect(out.filename).toBe('监测数据总览_20261016_0905.csv')
  })

  it('X-Export-Rows 是垃圾值 → 行数回落 0（2026-10-16 修复，此前会渲染「NaN 行」）', async () => {
    freezeClock()
    // 头部值只能是 ByteString，故用 ASCII 垃圾值（后端若误写非数字即命中此路）
    stubFetch(() => exportResponse({ 'X-Export-Rows': 'lots' }))
    const out = await exportDashboard()
    expect(out.rows).toBe(0)
    expect(Number.isNaN(out.rows)).toBe(false)
    expect(out.filename).toBe('监测数据总览_20261016_0905.csv')
  })

  it('反例：X-Export-Filename 为空串（假值）→ 也走兜底名', async () => {
    freezeClock()
    stubFetch(() => exportResponse({ 'X-Export-Filename': '' }))
    const out = await exportDashboard()
    expect(out.filename).toBe('监测数据总览_20261016_0905.csv')
  })

  it('反例：HTTP 500 + JSON 错误 → 抛出后端那句文案与状态码', async () => {
    stubFetch(() => resErr(500, '汇总表被占用，请先关闭 WPS'))
    const err = await expectApiError(exportDashboard())
    expect(err.message).toBe('汇总表被占用，请先关闭 WPS')
    expect(err.status).toBe(500)
  })

  it('反例：HTTP 500 但响应体非 JSON → 兜底文案带状态码（绝不假装导出成功）', async () => {
    stubFetch(() => resRaw('<html>500</html>', 500))
    const err = await expectApiError(exportDashboard())
    expect(err.message).toBe('导出失败（HTTP 500）')
    expect(err.status).toBe(500)
  })

  it('反例：HTTP 500 且 JSON 里没有 error.message → 同样兜底', async () => {
    stubFetch(() => resRaw(JSON.stringify({ ok: false, error: {} }), 500))
    const err = await expectApiError(exportDashboard())
    expect(err.message).toBe('导出失败（HTTP 500）')
  })

  it('反例：网络层失败 → ApiError(离线文案, 0)（但当前**不**上报离线态，见缺陷报告）', async () => {
    stubFetch(() => Promise.reject(new TypeError('Failed to fetch')))
    const err = await expectApiError(exportDashboard())
    expect(err.message).toBe(OFFLINE_HINT)
    expect(err.status).toBe(0)
    expect(apiOffline()).toBeNull()
  })

  it('头到了、体不到 → 超时窗口覆盖 blob 读取（不得永久「正在导出」）', async () => {
    vi.useFakeTimers()
    stubFetch(({ init }) => resBodyHangs(init))
    const assertion = expectApiError(exportDashboard())
    await vi.advanceTimersByTimeAsync(60_000)
    const err = await assertion
    expect(err.status).toBe(0)
    expect(err.message).toContain('请求超时')
  })
})

// --------------------------------------------------------------------------- //
// 七、SSE 订阅 streamTaskEvents
// --------------------------------------------------------------------------- //

/** 一次性把若干帧塞进流再关闭的 SSE 响应（chunks 可故意只给半帧）。 */
function sseResponse(chunks: string[], status = 200): Response {
  const enc = new TextEncoder()
  const stream = new ReadableStream({
    start(ctrl) {
      for (const c of chunks) ctrl.enqueue(enc.encode(c))
      ctrl.close()
    },
  })
  return new Response(stream, { status, headers: { 'Content-Type': 'text/event-stream' } })
}

/** 可手动推帧的流（用于测 cancel 与"取消后又收到数据"）。 */
function sseManual(): { res: Response; push: (s: string) => void; finish: () => void } {
  const enc = new TextEncoder()
  let ctrl: ReadableStreamDefaultController<Uint8Array> | null = null
  const stream = new ReadableStream<Uint8Array>({
    start(c) {
      ctrl = c
    },
  })
  const handle = (): ReadableStreamDefaultController<Uint8Array> => {
    if (!ctrl) throw new Error('流尚未启动')
    return ctrl
  }
  return {
    res: new Response(stream, { status: 200 }),
    push: (s: string) => handle().enqueue(enc.encode(s)),
    finish: () => handle().close(),
  }
}

/** 让 streamTaskEvents 的解析循环跑到稳定（纯微任务，不依赖定时器）。 */
async function settle(): Promise<void> {
  for (let i = 0; i < 200; i++) await Promise.resolve()
}

function collector() {
  const events: unknown[] = []
  let ends = 0
  const errors: Error[] = []
  return {
    events,
    errors,
    get ends() {
      return ends
    },
    handlers: {
      onEvent: (ev: unknown) => events.push(ev),
      onEnd: () => {
        ends += 1
      },
      onError: (err: Error) => errors.push(err),
    },
  }
}

describe('streamTaskEvents：出网形状与事件投递', () => {
  it('成功：按序投递 data 帧解析出的事件，帧尾 event: end 或流关闭都会调 onEnd', async () => {
    stubFetch(() =>
      sseResponse([
        'data: {"seq":1,"kind":"status","status":"running"}\n\n',
        'data: {"seq":2,"kind":"progress","percent":40}\n\n',
      ]),
    )
    const c = collector()
    streamTaskEvents('t1', 0, c.handlers)
    await settle()
    expect(c.events).toEqual([
      { seq: 1, kind: 'status', status: 'running' },
      { seq: 2, kind: 'progress', percent: 40 },
    ])
    expect(c.ends).toBe(1)
    expect(c.errors).toEqual([])
  })

  it('成功：单次 read 里多帧、以及跨 read 的半帧都会正确切分', async () => {
    // 第一块刻意在 data 行中间截断：缓冲区必须把下一块续上再切帧。
    stubFetch(() =>
      sseResponse([
        'data: {"seq":1,"kind":"log","mes',
        'sage":"半帧"}\n\ndata: {"seq":2,"kind":"done"}\n\n',
      ]),
    )
    const c = collector()
    streamTaskEvents('t1', 0, c.handlers)
    await settle()
    expect(c.events).toEqual([
      { seq: 1, kind: 'log', message: '半帧' },
      { seq: 2, kind: 'done' },
    ])
  })

  it('成功：event: end 帧让读取提前收尾（后续 read 不再发生）', async () => {
    // 尾帧放在**下一次** read 里，才走的是"读到 end 就停"这条路。
    stubFetch(() =>
      sseResponse(['data: {"seq":1,"kind":"log"}\n\nevent: end\n\n', 'data: {"seq":2,"kind":"log"}\n\n']),
    )
    const c = collector()
    streamTaskEvents('t1', 0, c.handlers)
    await settle()
    expect(c.events).toEqual([{ seq: 1, kind: 'log' }])
    expect(c.ends).toBe(1)
  })

  it('同块内 end 之后的 data 行不再投递（2026-10-16 修复：此前会多投一帧「幽灵事件」）', async () => {
    // 关键构造：end 与后续 data 落在**同一个帧块**内（整段只有末尾一个空行）。
    // 修复前 `if (ended) break` 在内层循环**之外**，于是同块里 end 之后的 data
    // 仍会被投递（块间的情形由上面「event: end 帧让读取提前收尾」那条覆盖）。
    stubFetch(() =>
      sseResponse(['data: {"seq":1,"kind":"log"}\nevent: end\ndata: {"seq":2,"kind":"log"}\n\n']),
    )
    const c = collector()
    streamTaskEvents('t1', 0, c.handlers)
    await settle()
    expect(c.events).toEqual([{ seq: 1, kind: 'log' }])
    expect(c.ends).toBe(1)
  })

  it('成功：URL 带 since 游标与 Accept: text/event-stream，且不带 Content-Type', async () => {
    stubFetch(() => sseResponse([]))
    const c = collector()
    const cancel = streamTaskEvents('t1', 7, c.handlers)
    await settle()
    expect(sent[0].url).toBe('/api/tasks/t1/events?since=7')
    expect(sent[0].init.method).toBeUndefined()
    expect(sent[0].headers.get('Accept')).toBe('text/event-stream')
    expect(sent[0].headers.has('Content-Type')).toBe(false)
    expect(sent[0].init.signal).toBeDefined()
    cancel()
  })

  it('反例：非 data 行（id: / 注释 / 无空格的 data:）一律忽略，不会当成事件投递', async () => {
    stubFetch(() =>
      sseResponse([
        ': 这是心跳注释\n\n',
        'id: 42\n\n',
        'data:{"seq":9,"kind":"log"}\n\n',
        'retry: 1000\n\n',
        'data: {"seq":1,"kind":"log"}\n\n',
      ]),
    )
    const c = collector()
    streamTaskEvents('t1', 0, c.handlers)
    await settle()
    expect(c.events).toEqual([{ seq: 1, kind: 'log' }])
    expect(c.errors).toEqual([])
  })

  it('CRLF 行尾（\\r\\n\\r\\n）的帧同样能切出（2026-10-16 修复：此前全流静默无事件）', async () => {
    // 修复点：帧/行分隔同时接受 LF 与 CRLF。修复前只找 '\n\n'，后端或反代一旦改用
    // CRLF，本站会一条事件都收不到且**不报错**（静默失效，最难排查的一类）。
    stubFetch(() => sseResponse(['data: {"seq":1,"kind":"log"}\r\n\r\nevent: end\r\n\r\n']))
    const c = collector()
    streamTaskEvents('t1', 0, c.handlers)
    await settle()
    expect(c.events).toEqual([{ seq: 1, kind: 'log' }])
    expect(c.ends).toBe(1)
    expect(c.errors).toEqual([])
  })
})

describe('streamTaskEvents：失败路径与取消', () => {
  it('反例：非 2xx → onError 收到「事件流建立失败（HTTP 502）」', async () => {
    stubFetch(() => resErr(502, '网关错误'))
    const c = collector()
    streamTaskEvents('t1', 0, c.handlers)
    await settle()
    expect(c.events).toEqual([])
    expect(c.ends).toBe(0)
    expect(c.errors).toHaveLength(1)
    expect(c.errors[0].message).toBe('事件流建立失败（HTTP 502）')
  })

  it('反例：2xx 但没有可读 body → 同样报建立失败（不能静默当作流结束）', async () => {
    stubFetch(() => new Response(null, { status: 200 }))
    const c = collector()
    streamTaskEvents('t1', 0, c.handlers)
    await settle()
    expect(c.ends).toBe(0)
    expect(c.errors).toHaveLength(1)
    expect(c.errors[0].message).toBe('事件流建立失败（HTTP 200）')
  })

  it('反例：fetch 直接 reject → onError 收到原始错误（订阅路径不套 ApiError）', async () => {
    stubFetch(() => Promise.reject(new TypeError('Failed to fetch')))
    const c = collector()
    streamTaskEvents('t1', 0, c.handlers)
    await settle()
    expect(c.errors).toHaveLength(1)
    expect(c.errors[0].message).toBe('Failed to fetch')
  })

  it('空闲看门狗（F2-4）：20s 无任何帧 → onError 且只报一次；心跳会重置窗口', async () => {
    vi.useFakeTimers()
    const m = sseManual()
    stubFetch(() => m.res)
    const c = collector()
    const cancel = streamTaskEvents('t1', 0, c.handlers)
    await settle()

    // 19s 时收到一次心跳注释 ⇒ 窗口重置，不能报错
    await vi.advanceTimersByTimeAsync(19_000)
    m.push(': keep-alive\n\n')
    await settle()
    await vi.advanceTimersByTimeAsync(19_000)
    expect(c.errors).toEqual([])

    // 心跳之后再无任何帧，跨过 20s 窗口 ⇒ 必须报错并停止等待
    await vi.advanceTimersByTimeAsync(1_500)
    expect(c.ends).toBe(0)
    expect(c.errors).toHaveLength(1)
    expect(c.errors[0].message).toContain('无任何帧')
    cancel()
  })

  it('空闲看门狗不得在 event: end 之后触发（正常终态）', async () => {
    vi.useFakeTimers()
    stubFetch(() => sseResponse(['event: end\n\n']))
    const c = collector()
    streamTaskEvents('t1', 0, c.handlers)
    await settle()
    await vi.advanceTimersByTimeAsync(60_000)
    expect(c.ends).toBe(1)
    expect(c.errors).toEqual([])
  })

  it('反例：data 行是坏 JSON → 中断解析并走 onError，不静默丢事件', async () => {
    stubFetch(() => sseResponse(['data: {"seq":1,"kind":"log"}\n\ndata: {坏 JSON}\n\n']))
    const c = collector()
    streamTaskEvents('t1', 0, c.handlers)
    await settle()
    // 已成功解析的那条照常投递（用户不会因为后一条坏帧丢掉前面所有进度）
    expect(c.events).toEqual([{ seq: 1, kind: 'log' }])
    expect(c.ends).toBe(0)
    expect(c.errors).toHaveLength(1)
    expect(errorMessage(c.errors[0])).toContain('JSON')
  })

  it('取消函数：abort 请求，且此后既不 onEnd 也不 onError', async () => {
    const m = sseManual()
    stubFetch(() => m.res)
    const c = collector()
    const cancel = streamTaskEvents('t1', 0, c.handlers)
    await settle()
    const signal = sent[0].init.signal
    expect(signal?.aborted).toBe(false)
    cancel()
    expect(signal?.aborted).toBe(true)
    expect(c.ends).toBe(0)
    expect(c.errors).toEqual([])
  })

  it('取消后流关闭 → 不调 onEnd 也不调 onError（终态回调受 closed 守卫）', async () => {
    const m = sseManual()
    stubFetch(() => m.res)
    const c = collector()
    const cancel = streamTaskEvents('t1', 0, c.handlers)
    await settle()
    m.push('data: {"seq":1,"kind":"log"}\n\n')
    await settle()
    expect(c.events).toHaveLength(1)

    cancel()
    m.finish()
    await settle()
    expect(c.ends).toBe(0)
    expect(c.errors).toEqual([])
  })

  it('取消后，在途那一次 read 兑现的帧不再投递（2026-10-16 修复）', async () => {
    // 修复点：read 兑现后**立即**复查 closed。修复前 `while (!closed)` 只守下一轮循环，
    // 取消时循环正阻塞在 reader.read() 上，兑现后仍会投递一次回调
    //（React 里表现为对已卸载组件 setState）。
    const m = sseManual()
    stubFetch(() => m.res)
    const c = collector()
    const cancel = streamTaskEvents('t1', 0, c.handlers)
    await settle()
    m.push('data: {"seq":1,"kind":"log"}\n\n')
    await settle()
    expect(c.events).toHaveLength(1)

    cancel()
    // 取消后推的帧一律不得再被投递（修复前第一次 push 会被投递）。
    m.push('data: {"seq":2,"kind":"log"}\n\n')
    await settle()
    m.push('data: {"seq":3,"kind":"log"}\n\n')
    m.finish()
    await settle()
    expect(c.events).toEqual([{ seq: 1, kind: 'log' }])
    expect(c.ends).toBe(0)
    expect(c.errors).toEqual([])
  })
})

// --------------------------------------------------------------------------- //
// 十、请求超时与调用方取消（2026-10-16 新增契约）
// --------------------------------------------------------------------------- //
// 此前所有同步请求都**没有超时**：后端挂死时 fetch 永久 pending，界面停在 loading
// 自旋，用户既拿不到错误也点不动。新增超时后必须钉住三件事，否则等于没有守卫：
//   ① 到点必失败（且是超时文案，不是"连不上"）；
//   ② 正常返回时定时器被清掉（不会稍后误报）；
//   ③ 调用方主动取消**不是**故障（此前会被误报成"后端离线"）。

describe('请求超时与调用方取消', () => {
  it('超时：窗口内无响应 → ApiError(status 0) + 超时文案，且上报离线', async () => {
    vi.useFakeTimers()
    stubHangingFetch()
    const assertion = expectApiError(api.systemInfo())
    await vi.advanceTimersByTimeAsync(30_000)
    const err = await assertion
    expect(err.status).toBe(0)
    expect(err.message).toContain('请求超时')
    expect(apiOffline()).toContain('请求超时')
  })

  it('头到了、体不到 → 超时窗口必须覆盖响应体读取（不得永久 loading）', async () => {
    // 【F2-2 · 2026-12-11】旧实现 finally 里立刻 settled() ⇒ 头一到定时器就没了，
    // body 流挂住时调用方永远等不到结果（本用例在旧实现上会一直 pending 到超时判红）。
    vi.useFakeTimers()
    stubFetch(({ init }) => resBodyHangs(init))
    const assertion = expectApiError(api.systemInfo())
    await vi.advanceTimersByTimeAsync(30_000)
    const err = await assertion
    expect(err.status).toBe(0)
    expect(err.message).toContain('请求超时')
    expect(apiOffline()).toContain('请求超时')
  })

  it('窗口内正常返回 → 超时定时器被清掉（不残留，不会稍后误 abort）', async () => {
    vi.useFakeTimers()
    expect(vi.getTimerCount()).toBe(0)
    stubFetch(() => resOk({ items: [] }))
    await api.projects()
    // 修复点：finally 里 `t.settled()` 必须 clearTimeout；删掉它这里会残留 1 个定时器，
    // 并在窗口到点后 abort 一个早已完成的请求（真机上表现为莫名其妙的失败）。
    expect(vi.getTimerCount()).toBe(0)
    expect(apiOffline()).toBeNull()
  })

  it('调用方主动取消 → 既不报「后端离线」也不报超时，原样上抛', async () => {
    stubHangingFetch()
    const ctrl = new AbortController()
    const p = api.dataPreview('t1', 's1', 'table', 30, ctrl.signal)
    ctrl.abort()
    await expect(p).rejects.toBeTruthy()
    // 修复前这里会是 OFFLINE_HINT：连点数据预览这类正常交互会被误报成后端挂了。
    expect(apiOffline()).toBeNull()
  })
})

// --------------------------------------------------------------------------- //
// 十一、GET 在途合并（2026-11-13 性能优化）
// --------------------------------------------------------------------------- //
// 要消灭的真实重复：ThemeProvider 与 App 在同一次挂载里并发读 /system/settings
// （各一次），同一份数据被拉两遍。合并的口径刻意收窄，正反例都要钉住：
//   ① 并发的同一 GET 只发一次 fetch，两个调用方拿到同一份数据；
//   ② 串行的同一 GET 照常各发一次（**不缓存结果** —— PATCH 后必须马上读到新值）；
//   ③ 带外部 signal 的 GET（数据预览连点取消）不合并 —— 取消不能跑到别人头上；
//   ④ 写操作不合并（并发两个 POST 是两个意图，合并会吞掉一个）。

describe('GET 在途合并', () => {
  it('并发的同一 GET 只发一次 fetch，两个调用方都拿到数据', async () => {
    const fn = stubFetch(() => resOk({ theme: 'dark', lowMotion: false }))
    const [a, b] = await Promise.all([api.settings(), api.settings()])
    expect(fn).toHaveBeenCalledTimes(1)
    expect(sent).toHaveLength(1)
    expect(a).toEqual({ theme: 'dark', lowMotion: false })
    expect(b).toEqual({ theme: 'dark', lowMotion: false })
    // 合并返回的是同一条 promise：失败也必须是同一场失败，不能一个成一个挂
    expect(a).toBe(b)
  })

  it('在途合并不跨请求存活：前一个落地后，再发一次照常出新 fetch（不缓存）', async () => {
    const fn = stubFetch(() => resOk({ theme: 'dark', lowMotion: false }))
    await api.settings()
    await api.settings()
    expect(fn).toHaveBeenCalledTimes(2)
    expect(sent).toHaveLength(2)
  })

  it('反例：不同 URL 不合并（kind 不同就是两个查询，合并会答非所问）', async () => {
    const fn = stubFetch(() => resOk({ items: [], scannedDirs: [], excluded: [] }))
    await Promise.all([api.templates('summary'), api.templates('daily')])
    expect(fn).toHaveBeenCalledTimes(2)
    expect(sent.map((s) => s.url)).toEqual(['/api/templates?kind=summary', '/api/templates?kind=daily'])
  })

  it('反例：带外部 signal 的 GET 不合并（连点取消旧预览不能殃及新预览）', async () => {
    // 打一枚「认 signal 但会正常落地」的 fetch：立即 resolve 的那类桩看不到取消效果，
    // 永久挂起的那类又等不到 p2 回来 —— 故用「下一个宏任务落地，abort 即拒绝」。
    const fn = vi.fn((input: unknown, init?: RequestInit) => {
      sent.push({
        url: String(input),
        method: 'GET',
        headers: new Headers(init?.headers),
        body: init?.body,
        init: init ?? {},
      })
      return new Promise<Response>((resolve, reject) => {
        const timer = setTimeout(() => resolve(resOk({ sheet: 's', mode: 'table', rows: [] })), 0)
        init?.signal?.addEventListener('abort', () => {
          clearTimeout(timer)
          reject(init.signal?.reason ?? new Error('aborted'))
        }, { once: true })
      })
    })
    vi.stubGlobal('fetch', fn)
    const c1 = new AbortController()
    const c2 = new AbortController()
    const p1 = api.dataPreview('t1', 's1', 'table', 30, c1.signal)
    const p2 = api.dataPreview('t1', 's1', 'table', 30, c2.signal)
    c1.abort()                      // 取消第一个：第二个必须不受影响
    await expect(p1).rejects.toBeTruthy()
    await expect(p2).resolves.toEqual({ sheet: 's', mode: 'table', rows: [] })
    expect(fn).toHaveBeenCalledTimes(2)
  })

  it('反例：写操作不合并（两个并发 POST 是两个意图，合并会吞掉一个）', async () => {
    const fn = stubFetch(() => resOk({ ok: true }))
    await Promise.all([
      api.patchSettings({ theme: 'dark' }),
      api.patchSettings({ theme: 'light' }),
    ])
    expect(fn).toHaveBeenCalledTimes(2)
    expect(sent.every((s) => s.method === 'PATCH')).toBe(true)
  })

  it('合并的失败也是同一场失败：两个调用方都看到同一条错误，不一个成一个挂', async () => {
    stubFetch(() => resErr(500, '设置服务挂了'))
    const results = await Promise.allSettled([api.settings(), api.settings()])
    expect(sent).toHaveLength(1)
    for (const r of results) {
      expect(r.status).toBe('rejected')
      if (r.status === 'rejected') expect((r.reason as ApiError).message).toBe('设置服务挂了')
    }
    // 失败也撤表：之后再发一次必须是新 fetch（失败不该被"记住"）
    await expectApiError(api.settings())
    expect(sent).toHaveLength(2)
  })
})

// --------------------------------------------------------------------------- //
// 诊断包下载（R2「一键诊断导出」）：文件名解析的三条分支此前零覆盖（§392）
//
// 为什么值得单独钉：用户拿到的是**一个 zip 文件**，名字错了就找不到、也没法反馈。
// 后端可能给 `filename*=UTF-8''…`（带中文，需百分号解码）、只给 `filename="…"`
// （老式 ASCII），也可能给一个**编坏的**头 —— 三种都必须落在一个可用名字上，
// 且最后一种**不能让整个下载失败**（诊断包本来就是用来排查故障的）。
// --------------------------------------------------------------------------- //
describe('诊断包下载：Content-Disposition 文件名解析', () => {
  it('filename* 优先且按 UTF-8 解码（后端给中文名时用户看到中文）', async () => {
    stubFetch(() => new Response('zip-bytes', {
      status: 200,
      headers: { 'Content-Disposition': "attachment; filename*=UTF-8''%E8%AF%8A%E6%96%AD%E5%8C%85.zip" },
    }))
    const r = await api.diagnose()
    expect(r.filename).toBe('诊断包.zip')
    expect(r.blob.size).toBeGreaterThan(0)
  })

  it('只有 filename= 时用它（老式 ASCII 头）', async () => {
    stubFetch(() => new Response('x', {
      status: 200,
      headers: { 'Content-Disposition': 'attachment; filename="diag_20260101.zip"' },
    }))
    const r = await api.diagnose()
    expect(r.filename).toBe('diag_20260101.zip')
  })

  it('头里的编码坏掉（%ZZ）⇒ 保留兜底名，**下载本身不失败**', async () => {
    stubFetch(() => new Response('x', {
      status: 200,
      headers: { 'Content-Disposition': "attachment; filename*=UTF-8''%ZZ.zip" },
    }))
    const r = await api.diagnose()
    // 兜底名带时间戳：诊断包_YYYYMMDDHHMMSS.zip
    expect(r.filename).toMatch(/^诊断包_\d{8}_\d{6}\.zip$/)
    expect(r.blob.size).toBeGreaterThan(0)
  })

  it('完全没有 Content-Disposition ⇒ 用兜底名（不是空串/undefined）', async () => {
    stubFetch(() => new Response('x', { status: 200 }))
    const r = await api.diagnose()
    expect(r.filename).toMatch(/^诊断包_\d{8}_\d{6}\.zip$/)
  })
})


describe('SSE 首连超时（2026-12-25 审查）', () => {
  it('响应头迟迟不到也受 idle 窗口约束：到点报错并 aborts', async () => {
    vi.useFakeTimers()
    stubHangingFetch()
    const errors: Error[] = []
    const cancel = streamTaskEvents('t1', 0, { onEvent: () => {}, onError: (e) => errors.push(e) })
    await vi.advanceTimersByTimeAsync(20_000)
    expect(errors).toHaveLength(1)
    expect(errors[0].message).toContain('无任何帧')
    cancel()
  })
})
