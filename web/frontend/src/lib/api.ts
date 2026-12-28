import type {
  Dataset, EngineInfo, ListResponse, Project, Report, Settings, Stats,
  SystemInfo, Task, TaskEvent, TemplateItem, TplAutofillResult, TplBackupsPayload,
  TplConfigSaveResult, TplConfigSnapshot, TplMacroRepairResult, TplRerunOptions,
  TplModulesReport, TplRestoreResult, ValidationResult,
  PurgeInventory, PurgeResult, DataPreviewPayload, ExportResult,
  PointsPayload, PointSaveItem,
  BatchDeleteResult, BatchDeleteCancelResult, CrashReportsPayload,
  UpdateStatus, UpdateCheck, StagedUpdate, UploadOrphansPayload, UploadOrphanCleanResult,
} from '../types'

import { reportApiDown, reportApiUp } from './apiHealth'
import type { SemanticField } from '../constants/semanticFields'

const BASE = '/api'

/** 后端离线时的统一提示（2026-10-07 审查低#6 收口）：此前 request/requestForm
 *  两处文案各自漂移（一处让确认 run.py、一处让点桌面图标），现在单源。 */
const OFFLINE_HINT = '无法连接后端服务（请确认程序已启动；开发模式下是 web/backend/run.py）'

/** 同步请求超时（2026-10-16 补齐）：此前所有 fetch 都**没有超时** —— 后端进程挂死
 *  （或 TCP 半开、防火墙静默丢包）时 fetch 会永久 pending，界面停在 loading 自旋，
 *  用户既拿不到错误也点不动。超时后归入「后端不可用」并给出可照做的提示。
 *  30s 的取值：后端同步端点实测都在数百 ms 级（最慢的 data-preview matrix 也是秒级），
 *  留足两个数量级余量以免误伤；**长连接 SSE 不适用**（见 streamTaskEvents）。 */
const REQUEST_TIMEOUT_MS = 30_000
/** 安装包下载：几十 MB 的外网拉取，30s 常规窗口不够；10 分钟只防「永远挂着」。 */
const DOWNLOAD_TIMEOUT_MS = 10 * 60_000
/** 超时文案按**本次**窗口生成（此前只有一条 30s 文案，上传/导出实际窗口更长 ⇒ 谎报）。 */
function timeoutHint(ms: number): string {
  return `请求超时（${Math.round(ms / 1000)}s 无响应）——后端可能已挂死，请检查后重试`
}

/**
 * 给单次 fetch 装上超时，并把「调用方自己的取消信号」合并进来。
 *
 * 为什么不用 `AbortSignal.any`：它在较旧的 WebView2 / jsdom 上不一定存在，而本函数
 * 是**每条请求**的必经路径，用可选链探测只会把兼容问题推到运行时。手工监听外部
 * signal 更稳，且能区分「谁取消的」（见 request 的 catch）。
 */
function withTimeout(ms: number, outer?: AbortSignal | null) {
  const ctrl = new AbortController()
  const timer = setTimeout(
    () => ctrl.abort(new DOMException(`超时（${ms / 1000}s）`, 'TimeoutError')), ms)
  if (outer) {
    if (outer.aborted) ctrl.abort()
    else outer.addEventListener('abort', () => ctrl.abort(), { once: true })
  }
  return { signal: ctrl.signal, settled: () => clearTimeout(timer) }
}

export class ApiError extends Error {
  status: number
  constructor(message: string, status: number) {
    super(message)
    this.name = 'ApiError'
    this.status = status
  }
}

async function unwrap<T>(res: Response): Promise<T> {
  const text = await res.text()
  let body: { ok?: boolean; data?: T; error?: { message?: string } } | null
  try {
    body = text ? JSON.parse(text) : null
  } catch {
    throw new ApiError(`响应不是合法 JSON（HTTP ${res.status}）`, res.status)
  }
  if (!res.ok || !body?.ok) {
    const msg = body?.error?.message || `请求失败（HTTP ${res.status}）`
    // 只有 5xx 记为「后端离线」；4xx 是用户的输入问题（如任务不存在），不该挂红条
    if (res.status >= 500) reportApiDown(msg)
    throw new ApiError(msg, res.status)
  }
  reportApiUp()
  // 信封守卫（2026-10-07 审查低#6）：ok=true 但缺 data 字段时给出明确错误，
  // 而不是 undefined 静默穿透到调用方变成莫名白屏/undefined.message。
  if (body?.data === undefined) {
    throw new ApiError(`响应缺少 data 字段（HTTP ${res.status}）`, res.status)
  }
  return body.data as T
}

/**
 * 同一 GET 的**在途**合并（2026-11-13 性能优化）。
 *
 * 要消灭的真实重复：`ThemeProvider` 挂载即读一次 `/system/settings`（把后端外观
 * 偏好拉回来），而 `App` 的引导七个 GET 里也有 `/system/settings` —— 两个 effect
 * 在同一次提交里并发发出，同一份数据被拉两遍。侧栏「常用模板」与 App 的模板引导
 * 是同族问题（kind 不同 ⇒ URL 不同 ⇒ 不会被误合并，各自照常发）。
 *
 * 口径（刻意收窄，别放宽）：
 *   · 只合并**同一个 URL**（路径 + query 完全一致）的**并发**请求；
 *   · 只合并**在途**的：响应到手（无论成败）立即撤表 —— **绝不缓存结果**。
 *     设置页 PATCH 之后必须马上看得到新值；缓存会把「改完不生效」变成静默不一致；
 *   · 只合并**无外部 signal** 的 GET：带 signal 的调用方是**要能取消**的
 *     （数据预览连点时取消旧请求），合并会让取消语义跑到另一个调用方头上；
 *   · 写操作（POST/PATCH/DELETE）与 multipart 一律不合并 —— 语义上也不该合并。
 */
const inflightGets = new Map<string, Promise<unknown>>()

/** 派生 promise 的善后：只撤表，不改变调用方看到的成败（也不制造新的未处理拒绝）。 */
function settleInflight(key: string, p: Promise<unknown>): void {
  const drop = () => { if (inflightGets.get(key) === p) inflightGets.delete(key) }
  p.then(drop, drop)
}

async function request<T>(
  path: string,
  init?: RequestInit,
  /** 本次请求的窗口；缺省 30s。下载安装包等长任务显式给更长的值。 */
  timeoutMs: number = REQUEST_TIMEOUT_MS,
): Promise<T> {
  const method = (init?.method ?? 'GET').toUpperCase()
  // 在途合并只对「无外部取消信号」的 GET 生效（理由见 inflightGets 注释）。
  if (method === 'GET' && !init?.signal) {
    const key = BASE + path
    const hit = inflightGets.get(key)
    if (hit) return hit as Promise<T>
    const p = send<T>(path, init, timeoutMs)
    inflightGets.set(key, p)
    settleInflight(key, p)
    return p
  }
  if (method !== 'GET') {
    // 写操作结束（无论成败）后，写前发出的在途 GET 可能携带旧状态：清空在途表，
    // 避免写后的新 GET 合并到旧响应上（表现为刚保存的值又被旧配置回写）。
    return send<T>(path, init, timeoutMs).finally(() => { inflightGets.clear() })
  }
  return send<T>(path, init, timeoutMs)
}

/** request 的发送本体（超时 / 离线文案 / 信封解包），不含合并逻辑。 */
async function send<T>(
  path: string,
  init?: RequestInit,
  timeoutMs: number = REQUEST_TIMEOUT_MS,
): Promise<T> {
  const t = withTimeout(timeoutMs, init?.signal)
  let res: Response
  try {
    res = await fetch(BASE + path, {
      ...init,
      signal: t.signal,
      headers: { 'Content-Type': 'application/json', ...(init?.headers || {}) },
    })
  } catch (err) {
    // 【2026-10-16 修复】三种失败必须区分 —— 此前一律按「网络层失败」处理，其中两种是错的：
    //   · 调用方**主动取消**（如数据预览连点时取消旧请求）：不是故障，更不该挂出
    //     「连不上后端」横幅；原样上抛，由调用方按取消处理；
    //   · **超时**：后端不可用，用超时文案；
    //   · 其余（后端没起 / 断网 → TypeError）：离线文案。
    if (init?.signal?.aborted) throw err
    const msg = t.signal.aborted ? timeoutHint(timeoutMs) : OFFLINE_HINT
    // 上报离线态 —— 这是界面那条「连不上」横幅的唯一数据来源（UAT 缺陷修复）。
    reportApiDown(msg)
    throw new ApiError(msg, 0)
  }
  // 【F2-2 · 2026-12-11】超时窗口必须覆盖**响应体读取**（unwrap 里的 res.text）。
  // 旧实现 finally 里立刻 t.settled() ⇒ 头到了、体不到时定时器已被清掉 ⇒ 永久 loading。
  try {
    return await unwrap<T>(res)
  } catch (err) {
    if (err instanceof ApiError) throw err
    if (init?.signal?.aborted) throw err
    if (t.signal.aborted) {
      const msg = timeoutHint(timeoutMs)
      reportApiDown(msg)
      throw new ApiError(msg, 0)
    }
    throw err
  } finally {
    t.settled()
  }
}

/** multipart 专用出口（2026-10-04 R1 修复 F1）：**不得**经 request()——
 *  request 会强制塞 `Content-Type: application/json`，既没有 multipart boundary
 *  又向服务器谎报类型，后端 `request.files` 恒空（importLedger 曾因此整体不可用）。
 *  不设 Content-Type 时浏览器自动生成带 boundary 的 multipart 头。 */
async function requestForm<T>(path: string, form: FormData): Promise<T> {
  // 上传可能较大（模板 / 台账文件），给它更宽的窗口：4 倍常规超时
  const t = withTimeout(REQUEST_TIMEOUT_MS * 4)
  let res: Response
  try {
    // 不设 Content-Type：浏览器自动生成带 boundary 的 multipart 头
    res = await fetch(BASE + path, { method: 'POST', body: form, signal: t.signal })
  } catch {
    const msg = t.signal.aborted ? timeoutHint(REQUEST_TIMEOUT_MS * 4) : OFFLINE_HINT
    reportApiDown(msg)
    throw new ApiError(msg, 0)
  }
  // 【F2-2 · 2026-12-11】同 send()：超时窗口覆盖响应体读取。
  try {
    return await unwrap<T>(res)
  } catch (err) {
    if (err instanceof ApiError) throw err
    if (t.signal.aborted) {
      const msg = timeoutHint(REQUEST_TIMEOUT_MS * 4)
      reportApiDown(msg)
      throw new ApiError(msg, 0)
    }
    throw err
  } finally {
    t.settled()
  }
}

export const api = {
  systemInfo: () => request<SystemInfo>('/system/info'),
  // POST（2026-10-07 H2 收口）：端点有副作用（替换引擎实例），GET 语义不允许。
  recheckEngine: (mode?: string) =>
    request<EngineInfo>(`/engine/recheck${mode ? `?mode=${mode}` : ''}`, { method: 'POST' }),

  settings: () => request<Settings>('/system/settings'),
  patchSettings: (patch: Partial<Settings>) =>
    request<Settings>('/system/settings', { method: 'PATCH', body: JSON.stringify(patch) }),

  stats: () => request<Stats>('/stats'),
  projects: () => request<ListResponse<Project>>('/projects'),
  /** kind: summary（汇总表，FR-01 规则）/ daily（日报表，严格匹配）/ any */
  templates: (kind?: 'summary' | 'daily' | 'any') =>
    request<ListResponse<TemplateItem> & {
      scannedDirs: string[]
      /** 被剔除的候选（锁文件 / 文件名自带 BROKEN 标记）——照实展示，不静默隐藏 */
      excluded: Array<{ name: string; path: string; reason: string }>
    }>('/templates' + (kind ? `?kind=${kind}` : '')),

  datasets: (query?: { projectId?: string; status?: string }) => {
    const qs = new URLSearchParams(
      Object.entries(query || {}).filter(([, v]) => Boolean(v)) as [string, string][],
    ).toString()
    return request<ListResponse<Dataset>>(`/datasets${qs ? `?${qs}` : ''}`)
  },
  createDataset: (payload: Partial<Dataset>) =>
    request<Dataset>('/datasets', { method: 'POST', body: JSON.stringify(payload) }),
  /** 删除单个数据批次（记录 + 其上传件）。**不可恢复**——调用方必须先经确认框。 */
  deleteDataset: (id: string) =>
    request<{ deleted: string; fileRemoved: boolean }>(`/datasets/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  /**
   * 【W2-2】批量删除数据批次（**延迟执行**）：受理后窗口内可用 token 撤销。
   *
   * 与单条 DELETE 的差别是语义，不只是数量：单条 DELETE 立即删，本端点把删除
   * 推迟到 `delayMs` 之后 —— 界面据此展示 5 秒 undo toast。窗口内撤销 = 取消排程，
   * 记录从未离开过库（不是"回收站恢复"）。
   */
  batchDeleteDatasets: (ids: string[], delayMs = 5000) =>
    request<BatchDeleteResult>('/datasets/batch-delete', {
      method: 'POST',
      body: JSON.stringify({ ids, delayMs }),
    }),
  /** 撤销窗口内的批量删除；窗口已过会得到 410（调用方据此刷新列表）。 */
  cancelBatchDelete: (token: string) =>
    request<BatchDeleteCancelResult>(
      `/datasets/batch-delete/${encodeURIComponent(token)}/cancel`, { method: 'POST' }),

  /** 生成一份合成示例数据并入库（客户评审 P0-1：没有数据也能分钟级跑通全流程）。 */
  createSampleDataset: () =>
    request<Dataset & { parse?: { notes?: string[] } }>('/datasets/sample', { method: 'POST' }),

  /**
   * 列映射重解析（客户评审 P1-5）：把实际表头精确指认为语义列后重跑解析。
   * 统计依然全部来自文件本身；重解析后批次回到 pending，需重新校验。
   */
  remapDataset: (id: string, map: Partial<Record<SemanticField, string>>) =>
    request<{ dataset: Dataset; parse: { notes?: string[] } }>(
      `/datasets/${encodeURIComponent(id)}/remap`, { method: 'POST', body: JSON.stringify(map) }),

  /**
   * 数据快照浏览（P3-13）：只读查看模板监测表数据。
   * mode=table：末尾 N 行（列=原始表头）；mode=matrix：全量矩阵（历史曲线数据源，
   * 测斜类等不适用结构会 400 + 原因，前端回落表格）。
   */
  // signal（2026-10-05）：预览可能返回 MB 级数据，连点时旧请求应被**真正取消**，
  // 而不是等它跑完再丢弃响应（后者白占带宽与后端负载）。
  dataPreview: (
    templateId: string,
    sheet: string,
    mode: 'table' | 'matrix' = 'table',
    rows = 30,
    signal?: AbortSignal,
  ) =>
    request<DataPreviewPayload>(
      `/templates/${encodeURIComponent(templateId)}/data-preview?sheet=${encodeURIComponent(sheet)}&mode=${mode}&rows=${rows}`,
      { signal }),

  /* ---- 逐测点参数（§295）：按工作表分页列出每个测点，可逐点改随机范围/报警线 ---- */

  /** 读测点清单 + 当前逐点配置。行号由后端现场扫描决定，前端只做展示与编辑。 */
  getTemplatePoints: (templateId: string) =>
    request<PointsPayload>(`/templates/${encodeURIComponent(templateId)}/points`),

  /** 当前逐测点参数 CSV 原文（界面的「导出」用；文件不存在时返回空串）。 */
  getTemplatePointsConfig: (templateId: string) =>
    request<{ path: string; exists: boolean; csv: string }>(
      `/templates/${encodeURIComponent(templateId)}/points/config`),

  /**
   * 保存逐点参数。
   *
   * 只提交**被改动过的**测点：全量提交会把用户没碰过的点也写一遍，一旦某点的当前值是
   * "未覆盖"就会被实值固化，以后改表级参数再也带不动它。
   * 后端按 (表, 块, 点号) 现场定位行号 ⇒ 前端不传行号，也不该传。
   */
  saveTemplatePoints: (templateId: string, items: PointSaveItem[]) =>
    request<{ path: string; rows: number; points: number }>(
      `/templates/${encodeURIComponent(templateId)}/points`,
      { method: 'PUT', body: JSON.stringify({ items }) }),

  /** 台账文件导入（P0-2 强化）：只解析返回清单，回填后由客户确认保存。
   *  2026-10-04 R1：改走 requestForm——此前经 request() 被塞 JSON 头，功能整体不可用。 */
  importLedger: (file: File) => {
    const fd = new FormData()
    fd.append('file', file)
    return requestForm<{ points: string[]; total: number; note: string }>(
      '/settings/ledger-import', fd)
  },

  /** 清理已处理批次的上传件（客户评审 P2-8）：只删文件本体，台账保留。 */
  pruneUploads: (days: number) =>
    request<{ removed: number; freedMb: number; checked: number }>('/maintenance/uploads/prune', {
      method: 'POST', body: JSON.stringify({ days }),
    }),

  /** 真实 multipart 上传：不能走 request()，否则会被塞上 application/json 头。
   *  2026-10-07 审查低#6 收口：改走 requestForm（离线处理/unwrap 与全局一致），
   *  此前这里是第四套手写 fetch 包装，离线文案已与其它两处漂移。 */
  uploadDatasets: (files: FileList | File[], projectId?: string) => {
    const fd = new FormData()
    Array.from(files).forEach((f) => fd.append('file', f))
    if (projectId) fd.append('projectId', projectId)
    return requestForm<{ items: Dataset[]; savedIds: string[]; skipped: Array<{ name: string; reason: string }> }>(
      '/datasets/upload', fd)
  },
  validateDataset: (id: string, templateId?: string) =>
    request<ValidationResult>(`/datasets/${encodeURIComponent(id)}/validate`, {
      method: 'POST',
      body: JSON.stringify({ templateId: templateId || '' }),
    }),

  tasks: () => request<ListResponse<Task>>('/tasks'),
  /** 【2026-10-16 修复】id 一律编码。此前 task / cancelTask / validateDataset 三处直接
   *  拼裸 id，而同文件的 deleteDataset / remapDataset / 各模板端点早已 encodeURIComponent
   *  —— 同一文件两套口径。id 由后端派生（可能含空格 / 斜杠 / 非 ASCII），裸拼会打到
   *  错误路径或直接 404。三处已统一为编码，与既有口径一致。 */
  task: (id: string) => request<Task>(`/tasks/${encodeURIComponent(id)}`),
  /** 生成任务：运行参数按 §6.1 一并提交（后端会再归一一次，两层防护） */
  createTask: (payload: {
    /**
     * 数据批次 id。
     *
     * 【2026-10-23 · U3】**可缺省** ⇒ 变成「仅模板」任务（不导入现场数据，
     * 直接跑汇总表）。此前这里是必填 ⇒ 用户即使已拿着汇总表 + 日报表，
     * 也得先上传一个现场数据文件才能跑通主线（真实用户审查 F3：上手成本的总闸门）。
     * ⚠ 后端要求：数据批次与汇总表模板**至少给一个**。
     */
    datasetId?: string; templateId?: string; title?: string
    rounds?: number; exportPdf?: boolean
    pdfMode?: string; recalcMode?: string; sleepScale?: number
    macro?: string; dailyPath?: string | null
    pdfPath?: string | null; pdfAppendDate?: boolean
    /** 「新增列取值」每表参数 {表名: {token: 数值}}；缺省=沿用汇总表内既有参数 */
    randomParams?: Record<string, Record<string, number>>
    /**
     * 「重跑某一期」（2026-10-24 · §96）：目标期次（1 起）。
     *
     * 不传 = 普通运行（行为与改前逐字一致）。传了 = 回到该期**之前**的状态，
     * 把该期**及其后续期次**整段重跑（增量依赖链）。
     */
    rerunRound?: number
    rerunSource?: string | null
  }) => request<Task>('/tasks', { method: 'POST', body: JSON.stringify(payload) }),
  cancelTask: (id: string) =>
    request<{ cancelled: boolean }>(`/tasks/${encodeURIComponent(id)}/cancel`, { method: 'POST' }),

  reports: () => request<ListResponse<Report>>('/reports'),
  downloadUrl: (reportId: string, name?: string) =>
    `${BASE}/reports/${encodeURIComponent(reportId)}/download${name ? `?name=${encodeURIComponent(name)}` : ''}`,
  /**
   * 按任务下载产物：后端会校验文件名确实登记在该任务下，且强制 basename。
   * `inline=true`：PDF 应用内预览用（Content-Disposition: inline，客户评审 P1-4）。
   */
  taskFileUrl: (taskId: string, name: string, inline?: boolean) =>
    `${BASE}/tasks/${encodeURIComponent(taskId)}/files/${encodeURIComponent(name)}${inline ? '?inline=1' : ''}`,

  /** 清空前的盘点（只读）：确认对话框据此给出**真实计数**，而不是笼统的"确定吗" */
  maintenanceRecords: () => request<PurgeInventory>('/maintenance/records'),

  /**
   * 启动扫描崩溃转储（W2-5）：近期 `crash-*.log` 的**元数据**（只 stat 不读内容）。
   *
   * 为什么按需现扫而不是缓存启动快照：交付形态是桌面 exe，用户注入/清理崩溃文件后
   * 刷新界面就该看到新状态，不该要求重启后端。
   * ⚠ `scanError` 在场 = 本次没扫成功 —— 调用方必须与「没有崩溃」区分，不得当成正常。
   */
  crashReports: () => request<CrashReportsPayload>('/maintenance/crash-reports'),
  /**
   * 清空全部业务记录。**不可撤销** —— `confirm: true` 在此处写死，
   * 让调用方无法"忘记确认"（后端也另有校验，两层）。
   */
  purgeRecords: () =>
    request<PurgeResult>('/maintenance/records/purge', {
      method: 'POST',
      body: JSON.stringify({ confirm: true }),
    }),

  /* ---- 无人引用的上传件（孤儿，§152） -----------------------------------
   * 与 `/maintenance/uploads/prune` 不是一回事：prune 由**记录**驱动（清理已处理完毕
   * 的批次原料），本域由**目录**驱动（清理"已经没有记录指向"的文件）—— 两者互补，
   * 判据不同故不能共用一段代码。扫描只读；删除必须显式确认（`confirm` 在此写死）。 */

  /** 只读扫描：列出无人引用的上传件（不删任何字节）。 */
  uploadOrphans: () => request<UploadOrphansPayload>('/maintenance/uploads/orphans'),

  /**
   * 清理孤儿上传件。**破坏性** —— `confirm: true` 在此写死（与 purgeRecords 同一口径）；
   * 后端删前会逐个重新判定引用，删不掉的（仍被占用）回在 `failed` 里，界面不得吞掉。
   */
  cleanUploadOrphans: () =>
    request<UploadOrphanCleanResult>('/maintenance/uploads/orphans/clean', {
      method: 'POST',
      body: JSON.stringify({ confirm: true }),
    }),

  /* ---- 自动更新（W1-2 · F-1） -------------------------------------------
   * 信任锚（更新源 URL / 签名指纹）**只来自后端环境变量**，界面既不传也不覆盖：
   * 界面被 XSS 后能做的只有「检查/下载/确认」三件事，改不了「该信谁」。 */

  /** 当前更新配置 + 暂存状态。未配置不是错误：`reason` 给出可照做的原因。 */
  updateStatus: () => request<UpdateStatus>('/update/status'),

  /** 拉清单并比较版本（只读网络，不落盘）。 */
  checkUpdate: () => request<UpdateCheck>('/update/check', { method: 'POST' }),

  /**
   * 下载 → SHA256 + Authenticode 双验 → 暂存（**不安装**）。
   *
   * 用 10 分钟窗口而不是常规 30s：安装包几十 MB 的下载在中低速网络下必然超 30s，
   * 误报超时会让用户以为"下载坏了"。后端每次都重新拉清单再下载（结论不陈旧）。
   */
  downloadUpdate: () =>
    request<StagedUpdate>('/update/download', { method: 'POST' }, DOWNLOAD_TIMEOUT_MS),

  /**
   * 确认「退出时安装」（下载 ≠ 同意安装）。`confirm: true` 在此写死，
   * 让调用方无法"忘记确认"（后端另有严格 `is True` 校验，两层）。
   */
  confirmInstallOnExit: () =>
    request<StagedUpdate>('/update/install-on-exit', {
      method: 'POST',
      body: JSON.stringify({ confirm: true }),
    }),

  /** 取消暂存并删除安装包（未启动安装前都可反悔）。 */
  cancelUpdate: () => request<{ cleared: boolean }>('/update/cancel', { method: 'POST' }),

  /* ---- 汇总表配置（FR-03） ---- */

  /** 读取汇总表配置：字段目录 + 当前值 + 工作表开关。只读，不需要 WPS。 */
  templateConfig: (templateId: string) =>
    request<TplConfigSnapshot>(`/templates/${encodeURIComponent(templateId)}/config`),

  /**
   * 把配置写回汇总表。
   *
   * `stamp` 必传：它是读取时拿到的文件 mtime，后端据此拦住
   * 「读完后文件被 WPS 改过、又拿旧值覆盖回去」——那会把用户在表格里的改动静默抹掉。
   * 后端返回 409 时前端应提示「重新读取配置」。
   */
  saveTemplateConfig: (templateId: string, payload: {
    /** 后端以字符串下发（ns 时间戳超出 JS 安全整数），原样回传即可 */
    stamp: number | string | null
    values: Record<string, string>
    switches: Record<string, boolean>
  }) => request<TplConfigSaveResult>(`/templates/${encodeURIComponent(templateId)}/config`, {
    method: 'POST',
    body: JSON.stringify(payload),
  }),

  /* ---- 汇总表运维（FR-09 修补宏 / FR-13 备份恢复 / FR-15 撤销上次追加） ---- */

  /** 一键修补模板宏（幂等）。宏丢失或未打补丁时用。 */
  repairTemplateMacro: (templateId: string) =>
    request<TplMacroRepairResult>(`/templates/${encodeURIComponent(templateId)}/repair-macro`, {
      method: 'POST',
    }),

  /** 受管备份清单（新→旧）+ 撤销目标。只读。 */
  templateBackups: (templateId: string) =>
    request<TplBackupsPayload>(`/templates/${encodeURIComponent(templateId)}/backups`),

  /**
   * 用指定备份覆盖汇总表。**破坏性** —— `confirm: true` 在此写死，
   * 让调用方无法"忘记确认"（后端另有校验，两层）。
   * `name` 只接受备份文件名，不接受路径（后端会挡路径穿越）。
   */
  restoreTemplate: (templateId: string, name: string) =>
    request<TplRestoreResult>(`/templates/${encodeURIComponent(templateId)}/restore`, {
      method: 'POST',
      body: JSON.stringify({ name, confirm: true }),
    }),

  /**
   * 「重跑某一期」（2026-10-24 · §96）：可重跑的期次清单（只读）。
   *
   * 没有可重跑的期次时**不是 404**，而是 200 + `available=false` + 原因：
   * “没有可重跑的期次”与“不存在这个功能”是两件事，界面必须分开说。
   */
  rerunOptions: (templateId: string) =>
    request<TplRerunOptions>(`/templates/${encodeURIComponent(templateId)}/rerun-options`),

  /** 撤销上次追加：回到最近一份自动备份。同样写死 confirm。 */
  undoLastAppend: (templateId: string) =>
    request<TplRestoreResult>(`/templates/${encodeURIComponent(templateId)}/undo-last`, {
      method: 'POST',
      body: JSON.stringify({ confirm: true }),
    }),

  /**
   * 模板模块体检（只读）：汇总表缺哪些「天气查询」相关的结构件。
   * `dailyPath` 可选 —— 给了才连日报表的外链与天气区公式一起查。
   */
  templateModules: (templateId: string, dailyPath?: string | null) =>
    request<TplModulesReport>(
      `/templates/${encodeURIComponent(templateId)}/modules`
      + (dailyPath ? `?dailyPath=${encodeURIComponent(dailyPath)}` : '')),

  /**
   * 自动补全缺失模块（幂等；只补结构、**不补密钥**）。
   * ⚠ 会改文件 ⇒ 后端先做写前自动备份；补全完把「补了什么 / 没补成什么」如实带回。
   */
  autofillTemplateModules: (templateId: string, dailyPath?: string | null) =>
    request<TplAutofillResult>(
      `/templates/${encodeURIComponent(templateId)}/modules/autofill`, {
      method: 'POST',
      body: JSON.stringify({ dailyPath: dailyPath ?? '' }),
    }),

  /**
   * 在本机打开某个目录（FR-16）。**只认白名单语义键** —— 后端不接受任意路径。
   * `template` / `backups` 需要同时给 templateId；`templateDir` 打开模板扫描目录
   * （无模板时的"把 .xlsm 放哪"入口，2026-09-25）。
   */
  /**
   * 导出**诊断包**（2026-10-17 P0-2）：环境清单 + 日志尾部 + 崩溃转储 + 设置 + 最近任务事件。
   *
   * 与 `namedExport` 的差别：不需要 `X-Export-Rows`（它不是表格导出），但**必须**走同一套
   * 错误通道 —— 拿不到 zip 时要能显示后端给的原因（例如磁盘满），而不是静默失败。
   * 文件名用后端 `Content-Disposition` 里的值（已在后端带上时间戳），解析失败再兜底。
   */
  diagnose: async (): Promise<{ blob: Blob; filename: string }> => {
    // 【F2-2 · 2026-12-11】此前是**裸 fetch**（完全无超时）⇒ 后端挂死时永久 loading。
    // 诊断包可能较大，窗口与 requestForm 同口径（4 倍常规超时）。
    const t = withTimeout(REQUEST_TIMEOUT_MS * 4)
    let res: Response
    try {
      res = await fetch(`${BASE}/maintenance/diagnose`, { signal: t.signal })
    } catch {
      const msg = t.signal.aborted ? timeoutHint(REQUEST_TIMEOUT_MS * 4) : OFFLINE_HINT
      reportApiDown(msg)
      throw new ApiError(msg, 0)
    }
    try {
      if (!res.ok) throw new ApiError(await readErrorMessage(res), res.status)
      const disp = res.headers.get('Content-Disposition') ?? ''
      // filename*=UTF-8''xxx 优先，其次 filename="xxx"
      // §392：兜底名原为 `诊断包_2026-11-23053702.zip` —— 日期与时间**粘连**、还留着
      // 连字符，用户要把文件发给维护者时既难读也难口述。改成 `诊断包_20261123_053702.zip`。
      const stamp = new Date().toISOString().slice(0, 19).replace(/[-:]/g, '').replace('T', '_')
      let filename = `诊断包_${stamp}.zip`
      const star = /filename\*=UTF-8''([^;]+)/i.exec(disp)
      const plain = /filename="?([^";]+)"?/i.exec(disp)
      try {
        if (star) filename = decodeURIComponent(star[1])
        else if (plain) filename = plain[1]
      } catch { /* 头编码异常时保留兜底名，不影响下载 */ }
      return { blob: await res.blob(), filename }
    } catch (err) {
      if (err instanceof ApiError) throw err
      if (t.signal.aborted) {
        const msg = timeoutHint(REQUEST_TIMEOUT_MS * 4)
        reportApiDown(msg)
        throw new ApiError(msg, 0)
      }
      throw err
    } finally {
      t.settled()
    }
  },
  openFolder: (target: 'data' | 'reports' | 'uploads' | 'logs' | 'template' | 'backups' | 'templateDir',
               templateId?: string) =>
    request<{ opened: string }>('/system/open-folder', {
      method: 'POST',
      body: JSON.stringify({ target, templateId }),
    }),
}

// 域类型单源在 types.ts（2026-10-07 审查低#6 收口）：此前 Purge*/DataPreview*/
// Export 四个类型散落在本文件，与其余 30 余个域类型分裂成两处定义点。
// 这里 re-export 保持既有导入路径（TaskDetail 等从 '../lib/api' 取）不变。
export type {
  PurgeInventory, PurgeResult, DataPreviewPayload, ExportResult,
} from '../types'

/** 取出后端结构化错误里的 message（拿不到就给一句带状态码的兜底） */
async function readErrorMessage(res: Response): Promise<string> {
  try {
    const body = JSON.parse(await res.text()) as { error?: { message?: string } }
    if (body?.error?.message) return body.error.message
  } catch { /* 非 JSON：走兜底 */ }
  return `导出失败（HTTP ${res.status}）`
}

function defaultExportName(): string {
  const d = new Date()
  const p = (n: number) => String(n).padStart(2, '0')
  const stamp = `${d.getFullYear()}${p(d.getMonth() + 1)}${p(d.getDate())}_${p(d.getHours())}${p(d.getMinutes())}`
  return `监测数据总览_${stamp}.csv`
}

/**（ExportResult 已迁至 types.ts，见上方 re-export 注释） */

/**
 * 导出工作台总览（CSV）。
 *
 * 为什么不用 `window.location.href = url` 直接指过去：那样**拿不到失败**——
 * 后端出错时浏览器只会给一个错误页或干脆静默不动，界面无从告知用户，
 * 于是很容易退化回"看起来导出成功、其实没有"（本按钮原就是这种假成功，已整改）。
 * 改用 fetch + Blob：失败必定抛出可展示的错误；成功则从响应头读回真实行数。
 */
export async function exportDashboard(): Promise<ExportResult> {
  // 导出要序列化全量记录，给 2 倍常规窗口
  const t = withTimeout(REQUEST_TIMEOUT_MS * 2)
  let res: Response
  let blob: Blob
  try {
    res = await fetch(`${BASE}/dashboard/export`, { signal: t.signal })
    if (!res.ok) throw new ApiError(await readErrorMessage(res), res.status)
    // 响应体读取也在同一超时窗口内：只在头到达时 settled() 的话，体卡住会永久「正在导出」
    blob = await res.blob()
  } catch (e) {
    if (e instanceof ApiError) throw e
    throw new ApiError(t.signal.aborted ? timeoutHint(REQUEST_TIMEOUT_MS * 2) : OFFLINE_HINT, 0)
  } finally {
    t.settled()
  }

  // 【2026-10-16 修复】头部是垃圾值时不得让 NaN 流到界面：原实现 Number('lots') → NaN，
  // 直接渲染成「已导出 NaN 行」。非有限数一律回落 0 —— 行数只是附加信息，
  // 它缺失不应污染「导出成功」这件事本身。
  const rawRows = res.headers.get('X-Export-Rows')
  const parsedRows = rawRows === null ? 0 : Number(rawRows)
  const rows = Number.isFinite(parsedRows) ? parsedRows : 0
  let filename = defaultExportName()
  const raw = res.headers.get('X-Export-Filename')
  if (raw) {
    try {
      filename = decodeURIComponent(raw)
    } catch { /* 头没被正确编码时保留兜底名 */ }
  }
  return { blob, filename, rows }
}

export interface StreamHandlers {
  onEvent: (ev: TaskEvent) => void
  onEnd?: () => void
  onError?: (err: Error) => void
}

/** SSE 帧分隔（空行）：规范允许 LF / CRLF / 两者混合 —— 匹配「连续两个换行」。 */
const FRAME_SEP = /(?:\r\n|\r|\n){2}/
/** SSE 行分隔：块内单行同样可能是 CRLF。 */
const LINE_SEP = /\r\n|\r|\n/
/**
 * SSE 空闲看门狗：后端每 15s 发一次 `: keep-alive` 注释帧（`tasks.py`），
 * 前端窗口与后端对齐并留 5s 余量 ⇒ 20s 无**任何**帧即认为连接已失活。
 * 没有它时，连接被中间设备悄悄掐断后 `reader.read()` 永久挂起，
 * 界面停在「运行中」直到用户刷新。
 */
const SSE_IDLE_TIMEOUT_MS = 20_000

/**
 * 订阅任务事件流（SSE）。
 *
 * 用 fetch + ReadableStream 手工解析，而不是 EventSource：
 *   · EventSource 在服务端正常收流后会**自动重连**，与「任务已完成」的语义冲突；
 *   · 需要携带 since 游标，让**新挂载的订阅**从指定 seq 起收流，而不是从头重放整段
 *     历史（Last-Event-ID 只能表达「上次收到了什么」，无法表达初始游标）。
 *
 * ⚠ 本实现是**单次连接**：流结束（收到服务端 `event: end`，或连接断开）即经
 *   onEnd / onError 通知调用方，**不做自动重连** —— 任务语义上「流结束＝任务已终态」，
 *   重连只会拉长终态判定。故 `since` 仅在首帧使用，收流过程中**无需维护游标**。
 *   （2026-10-16 更正：此前注释写「做精确续传」，而代码从不重连，那句是空头承诺；
 *   同时删掉了一个赋值后无人读取的 `cursor` 变量。）
 *
 * 返回一个取消函数，组件卸载时务必调用，避免连接泄漏。
 */
export function streamTaskEvents(taskId: string, since: number, handlers: StreamHandlers): () => void {
  const ctrl = new AbortController()
  let closed = false
  let ended = false
  let idleTimer: number | null = null

  const clearIdle = () => {
    if (idleTimer !== null) {
      window.clearTimeout(idleTimer)
      idleTimer = null
    }
  }
  /** 每收到一块数据就重置；到点仍无帧 ⇒ 报错并断开（交给调用方重连/报错）。 */
  const armIdle = () => {
    clearIdle()
    idleTimer = window.setTimeout(() => {
      if (closed || ended) return
      closed = true          // 先置位：ctrl.abort 引发的 read 失败不得再报一次
      ctrl.abort()
      handlers.onError?.(new Error(
        `事件流 ${SSE_IDLE_TIMEOUT_MS / 1000}s 无任何帧（连接可能已失活，请重试）`))
    }, SSE_IDLE_TIMEOUT_MS)
  }

  const run = async () => {
    try {
      // 【2026-12-25 审查轮】连接阶段也纳入 idle 窗口：后端接受 TCP 却迟迟不返回响应头时，
      // 没有这行会永久 pending（armIdle 原只在响应到手后启动）。
      armIdle()
      const res = await fetch(`${BASE}/tasks/${encodeURIComponent(taskId)}/events?since=${since}`, {
        signal: ctrl.signal,
        headers: { Accept: 'text/event-stream' },
      })
      if (!res.ok || !res.body) throw new Error(`事件流建立失败（HTTP ${res.status}）`)

      const reader = res.body.getReader()
      const decoder = new TextDecoder()
      let buffer = ''
      armIdle()

      while (!closed) {
        const { value, done } = await reader.read()
        // 【2026-10-16 修复】取消可能发生在本次 read 在途期间：`while (!closed)` 只守
        // **下一轮**循环，read 兑现后若不复查就会继续解析并回调 —— React 里表现为
        // 对已卸载组件 setState（卸载后仍收到一次事件）。此处立即复查。
        if (done || closed) break
        armIdle()               // 任何帧（含 keep-alive 注释）都算连接活着
        buffer += decoder.decode(value, { stream: true })

        // 【2026-10-16 修复】帧分隔按 SSE 规范同时接受 LF 与 CRLF（原实现只找 '\n\n'，
        // 后端或反代一旦改用 CRLF，全流会静默一条事件都收不到）。
        let m = FRAME_SEP.exec(buffer)
        while (m) {
          const chunk = buffer.slice(0, m.index)
          buffer = buffer.slice(m.index + m[0].length)
          for (const line of chunk.split(LINE_SEP)) {
            // end 一旦置位，**本块内**其后的 data 行也必须丢弃：SSE 的 end 与 data
            // 可能落在同一次 read() 的缓冲区里，原实现只在处理完整块之后才 break，
            // 于是 end 之后的「迟到事件」仍会触发 onEvent。
            // 这里**不**再查 closed：取消由外层 `if (done || closed) break` 统一拦截 ——
            // 外层那次检查与本循环之间没有 await，单线程下 closed 不可能中途变化，
            // 重复检查只会让「外层检查失效」这一缺陷无法被测试区分。
            if (ended) break
            if (line.startsWith('data: ')) {
              const ev = JSON.parse(line.slice(6)) as TaskEvent
              handlers.onEvent(ev)
            } else if (line.startsWith('event: end')) {
              ended = true
            }
          }
          if (ended) break
          m = FRAME_SEP.exec(buffer)
        }
        if (ended) break
      }
      if (!closed) handlers.onEnd?.()
    } catch (err) {
      if (!closed) handlers.onError?.(err as Error)
    } finally {
      clearIdle()
    }
  }

  void run()
  return () => {
    closed = true
    clearIdle()
    ctrl.abort()
  }
}
