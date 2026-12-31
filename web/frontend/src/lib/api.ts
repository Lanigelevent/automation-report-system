import type {
  Dataset, EngineInfo, ListResponse, Project, Report, Settings, Stats,
  SystemInfo, Task, TemplateItem, TplAutofillResult, TplBackupsPayload,
  TplConfigSaveResult, TplConfigSnapshot, TplMacroRepairResult, TplRerunOptions,
  TplModulesReport, TplRestoreResult, ValidationResult,
  PurgeInventory, PurgeResult, DataPreviewPayload, ExportResult,
  PointsPayload, PointSaveItem,
  BatchDeleteResult, BatchDeleteCancelResult, CrashReportsPayload,
  UpdateStatus, UpdateCheck, StagedUpdate, UploadOrphansPayload, UploadOrphanCleanResult,
} from '../types'

import { reportApiDown } from './apiHealth'
import { API_BASE as BASE } from './httpBase'
import { ApiError, DOWNLOAD_TIMEOUT_MS, OFFLINE_HINT, REQUEST_TIMEOUT_MS, request, requestForm, timeoutHint, withTimeout } from './http'

export { ApiError }
import { streamTaskEvents as _streamTaskEvents, type StreamHandlers as _StreamHandlers } from './taskEvents'
import type { SemanticField } from '../constants/semanticFields'

/** 后端离线时的统一提示（2026-10-07 审查低#6 收口）：此前 request/requestForm
 *  两处文案各自漂移（一处让确认 run.py、一处让点桌面图标），现在单源。 */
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

  /* ---- 逐测点参数：按工作表分页列出每个测点，可逐点改随机范围/报警线 ---- */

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
     * 「重跑某一期」（2026-10-24）：目标期次（1 起）。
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

  /* ---- 无人引用的上传件（孤儿） -----------------------------------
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
   * 「重跑某一期」（2026-10-24）：可重跑的期次清单（只读）。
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
      // 兜底名原为 `诊断包_2026-11-23053702.zip` —— 日期与时间**粘连**、还留着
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

export type { StreamHandlers } from './taskEvents'

/** 订阅任务事件流（SSE）：实现已抽到 taskEvents.ts，自动注入 BASE，既有调用签名不变。 */
export function streamTaskEvents(taskId: string, since: number, handlers: _StreamHandlers): () => void {
  return _streamTaskEvents(taskId, since, handlers)
}
