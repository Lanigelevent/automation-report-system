/** 与后端 /api 契约一一对应的类型。改接口必须同步改这里（唯一事实源）。 */

// 2026-10-16 P1-4：引擎模式枚举收敛到单源 `constants/engine.ts`。
// 此前 `'com' | 'simulated'` 在本文件重复出现多处，新增第三种引擎只能靠人肉全库搜
// —— 没有任何机制拦得住漏改。现由单源派生；与后端的枚举一致性由
// `tools/_verify_engine_modes.py` 双向守卫。
import type { EngineMode } from './constants/engine'
// 2026-10-17：状态枚举与中文标签收敛到单源 `constants/status.ts`。
// 此前 `TaskStatus` 在本文件重复写一遍字面量联合、Dataset.status 还声明了一个
// **永远不会出现**的 'warning'（它只存在于 store 种子数据的 projects 里），
// 而 `lib/format.ts` 又各写一份文案 → 与后端 CSV 导出漂移（running 两个中文名）。
import type { DatasetStatus, TaskStatus } from './constants/status'

export type ThemePref = 'system' | 'light' | 'dark'
export type ResolvedTheme = 'light' | 'dark'

export interface EngineInfo {
  requested: string
  mode: EngineMode
  available: boolean
  reason: string
  progIds: string[]
  registered: string[]
  pywin32: boolean
  version: string
  simulated: boolean
}

export interface SystemInfo {
  version: string
  /** 完整构建号（PROD-09：冻结态为 exe 文件版本四段，如 2026.12.29.1214） */
  buildVersion?: string
  python: string
  platform: string
  engine: EngineInfo
  spreadsheetProgIds: string[]
  /** 真实落盘位置（设置页展示用；本地桌面工具，路径本身即信息） */
  paths?: {
    dataDir: string
    uploadDir: string
    reportsDir: string
    templateDirs: string[]
    /** 运行日志文件绝对路径（与桌面端同一个文件；取不到时为空串） */
    logFile?: string
    frozen: boolean
  }
  limits?: {
    maxUploadMb: number
    allowedExt: string[]
  }
  /**
   * 【R4-4】当前生效的**路径策略**：日报表 / PDF 输出允许落在哪些根。
   * 界面据此提示用户"这个目录没被允许，去设置里登记"，而不是让人对着 400 猜。
   */
  pathPolicy?: {
    inputRoots: string[]
    outputRoots: string[]
    extraRootsEnv: string
    extraRootsSetting: string
  }
}

/**
 * 报表生成参数（需求规格 §6.1 的运行参数）。
 * 这些字段与桌面版面板一一对应，取值口径也一致（非法值一律回落默认，不报错中断）。
 */
export interface RunParams {
  /** 逐轮轮数 K（≥1）。K≥2 且导出 PDF 且有日报表时进入「逐轮模式」 */
  rounds: number
  exportPdf: boolean
  /** com = COM 直出（默认，快、不抢焦点）；dialog = WPS 原生对话框（慢约 15×，可肉眼校验分页） */
  pdfMode: 'com' | 'dialog'
  /** full = 全簿重算（最稳）；auto = 仅刷新链接；minimal = 跳过主动重算 */
  recalcMode: 'full' | 'auto' | 'minimal'
  /** 各阶段等待时间(s)乘数，>0；1.0 = 默认 */
  sleepScale: number
  /** 执行宏名（模板里不存在时会按内容指纹自动改探） */
  macro: string
  /** 日报表绝对路径；null = 不使用日报表 */
  dailyPath: string | null
  /** PDF 指定输出路径；null = 落到数据目录 */
  pdfPath: string | null
  /** PDF 文件名是否追加查询日期 */
  pdfAppendDate: boolean

  /**
   * 确定性随机种子（维护·诊断用，默认 0）。
   * 0 = 正常随机（正式出数必须保持 0）；非 0 = 把模板里的 RAND() 换成按
   * 种子+行号+列号 计算的确定性值 ⇒ 同种子多次运行逐格相同，便于复现/比对。
   * 放在折叠的维护区而非主参数区，正是为避免被当成随机强度误调。
   */
  randomSeed: number

  /**
   * 「新增列取值」——每张监测表的参数（运行期写回汇总表，不作为持久配置）。
   * 形状 {表名: {token: 数值}}；token 为 `let` 的 NoiseMin/NoiseMax/... 、
   * `block` 的单元格地址（I2…I16）、或 `inline` 的 min/max。
   * 空对象 = 未设置 → 引擎沿用汇总表内既有参数，**本次新增列取值与上次相同**
   * （引擎会就此打一条 warn 日志，不让用户对"数值没变"无从解释）。
   */
  randomParams?: Record<string, Record<string, number>>
}

export interface Settings {
  theme: ThemePref
  lowMotion: boolean
  runParams?: RunParams
  activeProjectId?: string
  validationRules?: {
    requiredColumns?: boolean
    pointWhitelist?: boolean
    displacementThreshold?: boolean
    thresholdMm?: number
  }
  /** 测点台账（客户评审 P0-2）：客户导入的测点编号清单，白名单规则据此真实比对 */
  pointLedger?: string[]
  /** 演练模式（P1-7）：开启后新任务强制走沙箱模拟，不驱动真实 WPS */
  preferSimulation?: boolean
  /**
   * 【R4-4】「允许的目录」：日报表 / PDF 输出可以落在这些根之外。
   * 默认空 = 只允许工具自己管理的目录（模板目录 + 数据目录）。
   */
  pathRoots?: string[]
  /** 【W2-6 · F-2】每日计划任务（服务端调度，跨重启持久；界面只是它的视图）。 */
  schedule?: ScheduleSettings
}

/**
 * 【W2-6 · F-2】每日计划任务设置（与后端 `app.scheduler.DEFAULT_SCHEDULE` 一一对应）。
 *
 * 配置字段（enabled/time/task）由用户经设置页 PATCH；状态字段
 * （lastFiredDate/lastError/lastTaskId）由**服务端调度器写、界面只读**——
 * 客户端不得伪造（后端对未知键回 400）。
 */
export interface ScheduleSettings {
  /** 是否启用每日计划（默认 false ⇒ 不起调度线程、不自动跑） */
  enabled: boolean
  /** 每日触发时刻 "HH:MM"（本地墙钟，00-23 时 / 00-59 分） */
  time: string
  /** 到点要建的任务体（与 POST /tasks 同形状；最小版暴露模板/轮数/是否出 PDF） */
  task: ScheduleTask
  /** 最近一次触发的日期 "YYYY-MM-DD"（同日幂等判据；调度器写） */
  lastFiredDate?: string | null
  /** 最近一次触发失败的原因（忙 / 模板失效 / 路径越界…；调度器写） */
  lastError?: string | null
  /** 最近一次成功建出的任务 id（界面可直达详情；调度器写） */
  lastTaskId?: string | null
}

/** 计划任务体：生成任务参数的子集（其余参数到点由后端 create_task 统一清洗/兜底）。 */
export interface ScheduleTask {
  templateId?: string
  rounds?: number
  exportPdf?: boolean
  /** 其余与生成任务同形状的参数原样透传（dailyPath/pdfPath/…），不在此逐一枚举。 */
  [key: string]: unknown
}

/* -------------------------------------------------------------------------- */
/* 汇总表配置（FR-03：把面板全部配置写回配置表）                                 */
/* -------------------------------------------------------------------------- */

/** 单个配置字段。字段定义的单一真源是后端 core.constants，前端只做渲染。 */
export interface TplConfigField {
  key: string
  label: string
  /** bool = 开关；int 需整数（部分键有上下界）；enum 必须落在 options 内；str 文本 */
  type: 'bool' | 'int' | 'str' | 'enum' | string
  default: string
  help: string
  options: string[] | null
  /** 密钥类字段（*_KEY）：按密码框渲染，避免肩窥/截图带走 */
  secret: boolean
  section: string
  tab: string
}

export interface TplConfigGroup {
  tab: string
  section: string
  /** 生成设置组：界面上要突出显示（期数/间隔/起始日期/日期清单是主参数） */
  primary: boolean
  fields: TplConfigField[]
}

export interface TplConfigSwitchSheet {
  name: string
  on: boolean
  /** 该表名是否已存在于配置表的开关区块内（否则保存时会追加） */
  inConfig: boolean
}

export interface TplConfigSnapshot {
  path: string
  configSheet: string | null
  /** 文件 mtime(Nano)。保存时原样回传 —— 拦住"读后被改、又拿旧值覆盖"。
   *  ⚠ 后端以**字符串**下发：ns 级时间戳超出 JS Number 安全整数范围（~9e15），
   *  按 number 收发会丢精度，导致保存恒报 409（2026-09-25 全量测试抓到） */
  stamp: number | string | null
  groups: TplConfigGroup[]
  /** 【A-30】这些字段已有专用入口（如「天气与联网」卡）⇒ 本页只显示一条「去哪改」的指针。
   *  ⚠ 它们的值仍在 `values` 里照读照写（专用入口就是靠它）—— 摘的只是**显示面**。 */
  moved?: { label: string; where: string; keys: string[] }[]
  values: Record<string, string>
  switches: {
    sheets: TplConfigSwitchSheet[]
    /** 配置表里有、但已识别不到的旧表名（摊出来不隐藏） */
    configOnly: string[]
    enabled: number
    total: number
  }
  detectedSheets: string[]
  /** 每张监测表识别出的「新增列取值」参数（桌面版「工作表开关与随机数阈值」的对应物） */
  randomParams: Record<string, TplRandomSheet>
  warnings: string[]
  /** 读配置时一并做的宏完整性自检（FR-09） */
  macro: TplMacroStatus
}

/** 单张表的参数规格：kind 决定字段集合，unit 供界面提示，params 由常量表给定 */
export interface TplRandomSheet {
  /** let = 命名公式(`_xlpm`) / block = 参数块单元格 / inline = RAND()*(max-min)+min */
  kind: 'let' | 'block' | 'inline'
  /** 单位（如 mm / mm/m / （叠加基准值）），仅展示用 */
  unit: string
  /** 版面白话描述，仅展示用 */
  desc: string
  params: TplRandomParam[]
}

export interface TplRandomParam {
  /** let 为名称、block 为单元格地址、inline 为 min/max */
  token: string
  /** 人类可读标签（如 随机下限 / 峰1·深度(m)） */
  label: string
  /** 模板默认值（读取失败时的兜底） */
  default: number
  /** 值类型：float / int / ratio01 / switch01 / sign */
  type: string
  /** 从模板中**实际读到**的当前值 */
  value: number
  /**
   * 该参数是否**在这张模板的公式里真实存在**（默认 true 以兼容旧后端）。
   *
   * 为 false 时界面必须置灰并说明"当前模板未使用该参数"——典型场景是
   * 升级前的老模板只有累计限差（`MaxDeviation`），没有本次限差
   * （`MaxDeviationNow`）。渲染成可编辑会让用户改一个写了不生效的数字。
   */
  available?: boolean
}

export interface TplConfigSaveResult {
  saved: boolean
  errors: string[]
  updated: number
  appended: number
  switchesWritten: number
  stamp: number | string | null
  savedAt?: string
}

/** 宏完整性自检（FR-09）：读配置时一并返回，让用户提前知道宏还在不在 */
export interface TplMacroStatus {
  ok: boolean
  hasBin: boolean
  patched: boolean
  parts: number
  detail: string
  /** 给人看的一句结论 + 下一步（无问题时为 null） */
  hint: string | null
}

export interface TplMacroRepairResult {
  error: string | null
  donor: string | null
  repaired: boolean
  patch?: string | null
}

/** 受管备份（`backups/` 下的 .自动备份_ / .预运行_ 两类） */
export interface TplBackupItem {
  name: string
  path: string
  kind: string
  at: string | null
  sizeMb: number | null
  sourceName: string
  describe: string
  /** 是否与当前汇总表同源。`backups/` 是同目录共享的，不同源=别人的表的备份 */
  sameSource: boolean
}

export interface TplBackupsPayload {
  items: TplBackupItem[]
  dir: string
  /** 「撤销本次运行」会回到哪一份（null = 还没有可撤销的写盘前备份） */
  latestAutoName: string | null
  latestAutoDescribe: string | null
  /**
   * 【2026-10-23 · U1】预运行快照（= 本次运行**开始前**）—— 撤销的**首选**目标。
   * 可选字段：旧载荷（后端未升级）里没有它 ⇒ 界面对齐旧行为。
   */
  latestPrerunName?: string | null
  latestPrerunDescribe?: string | null
  sameSourceCount: number
  otherSourceCount: number
  templateStem: string
}

/**
 * 「重跑某一期」的可重跑期次清单（2026-10-24）。
 *
 * 语义（与 core/rerun_period.py 一致）：回到该期**之前**的状态，把该期**及其后续期次**整段重跑（增量依赖链）；
 * 该期**之前**的数据逐字不变。
 */
export interface TplRerunOptions {
  /** 是否有可重跑的期次（false 时看 
eason，不要当成没有这个功能） */
  available: boolean
  /** 不可重跑的**原因**（不可为空） */
  reason: string | null
  items: Array<{
    /** 期次（1 起） */
    round: number
    /** 该期的日期（为空时表示日期未知） */
    date: string
    /** 快照是否还在（被清理了就不能重跑） */
    snapshotExists: boolean
    snapshotName: string
  }>
  /** 来源运行记录的文件名 */
  sourceName: string
}

export interface TplRestoreResult {
  restored: boolean
  backup: string
  preBackup: string | null
  verb: string
  /**
   * 【2026-10-23 · U1】撤销/恢复的**范围**：`本次运行` = 回到运行开始前；
   * `最后一次写盘前` = 只撤掉最后一期（**未撤干净**，界面必须明说）。
   */
  scope?: string
  /** 范围不足时的**如实告警**（界面必须显示，不许静默） */
  scopeWarning?: string
}

/**
 * 模板模块体检结果（`GET /templates/<id>/modules`）。
 *
 * 体检的是「天气查询」这条链路的**结构件**：天气表 / 天气 API 配置块 /
 * 地理缓存表 / 天气缓存表，以及（给了日报表时）日报表→汇总表的外链与天气区公式。
 */
export interface TplModulesReport {
  /** 汇总表里按内容指纹认出的各角色表名 {weather/config/geo/cache} */
  tpl: Record<string, string>
  /** 配置表里是否已有天气 API 配置块（ENABLE_ / COL_ / API_PRIORITY 等键） */
  tpl_has_weather_config: boolean
  /** 日报表认出的角色表名（未给日报表时为空） */
  daily: Record<string, string>
  /** 日报表→汇总表的外链序号（null = 没有指向本汇总表的外链） */
  daily_link_index: number | null
  /** 缺失项清单（空 = 模块齐全） */
  missing: string[]
  ok: boolean
}

/** 自动补全结果（`POST /templates/<id>/modules/autofill`） */
export interface TplAutofillResult {
  ok: boolean
  /** 新建的表（"汇总表·天气表（24 列表头）"…） */
  created: string[]
  /** 追加到已有表的配置行 */
  appended: string[]
  /** 写进日报表的外链公式 */
  written_formulas: string[]
  /** 改名的表（天气表统一为标准名） */
  renamed: string[]
  /** 没做的事（如"认不出配置表"）—— 逐条如实报，不静默 */
  skipped: string[]
  errors: string[]
  /** 日报表里被同步改名的引用处数 */
  daily_refs_renamed: number
  /** 写前自动备份名（null = 备份没生成） */
  backup: string | null
  /** 补全后的复检结果（null = 复检失败） */
  after: TplModulesReport | null
}

export interface Project {
  id: string
  name: string
  kind: string
  points: number
  status: 'monitoring' | 'warning' | string
  updatedAt: string
  datasetCount?: number
}

export interface Dataset {
  id: string
  projectId: string
  name: string
  sizeMb: number
  points: number
  period: string
  missingColumns: number
  unmatchedPoints: number
  overLimit: number
  status: DatasetStatus | string
  createdAt: string
  lastValidatedAt?: string
  /** 台账比对的原材料与列映射界面的表头清单（2026-09-25 客户评审 P0-2/P1-5） */
  pointIds?: string[]
  headers?: string[]
  columnMap?: Record<string, string>
  suggestedMap?: Record<string, string>
  storedPath?: string
}

export type CheckStatus = 'ok' | 'warn' | 'fail'

export interface ValidationCheck {
  key: string
  label: string
  status: CheckStatus
  detail: string
}

export interface ValidationResult {
  datasetId: string
  checkedAt: string
  ok: boolean
  status: string
  checks: ValidationCheck[]
  anomalies: Array<{ kind: string; label: string; detail: string }>
}

/** 报表任务状态（由 `constants/status.ts` 单源派生，勿在此重写字面量）。 */
export type { TaskStatus }

export interface TaskFile {
  name: string
  sizeMb?: number
  kind?: 'table' | 'doc' | 'image'
}

export interface StageDef {
  key: string
  name: string
}

export interface TaskResult {
  simulated?: boolean
  outcome: 'ok' | 'zero' | 'warn' | string
  mode?: string
  roundsRequested?: number
  roundsDone?: number
  appendedDates?: string[]
  stopReason?: string | null
  zeroAppend?: boolean
  macroOk?: boolean
  savedOk?: boolean
  alertErrors?: number
  pdfExported?: number
  pdfFailed?: boolean
  /** 请求了 PDF 但未导出时的**可读原因**（后端保证不静默跳过） */
  pdfSkipped?: string | null
  fatalErr?: string | null
  summary?: string[]
}

export interface Task {
  id: string
  datasetId: string
  projectId: string
  title: string
  templateId: string
  status: TaskStatus
  engine: EngineMode | string
  progress: number
  rounds: number
  exportPdf: boolean
  /**
   * 本次任务实际使用的运行参数（后端随任务落盘）。
   * 「重新执行」据此复现当初那一次 —— 而不是取"当前设置"，否则改过参数后重跑会跑出不同结果。
   */
  runParams?: RunParams
  simulated: boolean
  stageIndex: number
  files: TaskFile[]
  createdAt: string
  startedAt: string | null
  finishedAt: string | null
  result: TaskResult | null
  stages?: StageDef[]
  /**
   * 各阶段开始时间（`{ "0": "2026-09-17T18:32:05" }`）。
   * 后端从**已落盘的事件流**回放得出，因此终态任务也有值 ——
   * 只靠运行期 SSE 的 times 会让终态时间线永远只剩"已完成"三个字。
   */
  stageTimes?: Record<string, string>
  /**
   * 被丢弃的每表参数（值级坏值），2026-10-06 起由后端持久化并随任务记录回传。
   *
   * 【为什么必须展示】architect 的设计是"形状级拒绝、值级不阻断其它表"：
   * 越界值被**丢弃**（绝不写进模板），其余表照常生效。丢弃如果不可见，
   * 用户会以为设的全部参数都生效了 —— 这与 `_clean_random_params`
   * 当初被判定为缺陷是同一个问题，只是层级不同（形状级已拒绝，值级仍丢弃，
   * 所以留痕是它唯一的可观测出口）。
   *
   * 后端契约（api/common.py `_clean_random_params` 的 `_drop`）：
   * 每一项丢弃记 {sheet, token, label, value, reason} ——
   *   sheet  哪个表；token 哪个 token（I 列单元格地址）；label 中文标签；
   *   value  原值（后端 `_safe_repr` 截断到 40 字，可能是 bytes 之类 repr 巨大的东西）；
   *   reason 原因，三类：不是数值 / 非有限值（nan/inf）/ 超出值域（带域描述）。
   *
   * ⚠ **空数组是"明确没有丢弃"**，不是"字段缺失" —— 后端刻意在无丢弃时也写入 `[]`
   * （2026-10-06）。故界面在空数组时**必须什么都不显示**：反过来渲染成一条
   * "有参数被调整"的提示，等于凭空造出一个用户没遇到过的问题。
   */
  droppedParams?: DroppedParam[]
}

/** 单条丢弃留痕（字段名与后端 api/common.py `_drop` 产出的一致）。 */
export interface DroppedParam {
  sheet: string
  token: string
  /** 中文标签（如「噪声占比」）；后端取不到时回落为 token 本身 */
  label: string
  /** 原值（已被后端 _safe_repr 截断到 40 字） */
  value: string
  /** 原因：不是数值 / 非有限值（nan/inf）/ 超出值域（附域描述） */
  reason: string
}

export interface Report {
  id: string
  projectId: string
  title: string
  deliveredAt: string
  status: 'delivered' | 'warning' | string
  taskId?: string
}

export interface Stats {
  pendingDatasets: number
  pendingToday: number
  runningTasks: number
  deliveredThisWeek: number
  overLimit: number
  monitoredProjects: number
  totalDatasets: number
  validatedRatio: number
}

export interface TemplateItem {
  id: string
  name: string
  file: string
  path: string
  size: number
  updatedAt: string
  exists: boolean
  /** 后端按 FR-01 规则标注的类别（summary/daily/any） */
  kind?: string
}

export type TaskEventKind = 'status' | 'stage' | 'progress' | 'log' | 'result' | 'done'

export interface TaskEvent {
  seq: number
  kind: TaskEventKind
  at: string
  status?: TaskStatus
  engine?: string
  simulated?: boolean
  stages?: StageDef[]
  index?: number
  key?: string
  name?: string
  percent?: number
  note?: string
  level?: 'info' | 'warn' | 'error'
  message?: string
  done?: number
  total?: number
  result?: TaskResult
  files?: TaskFile[]
}

export interface ListResponse<T> {
  items: T[]
}

/** App 层统一持有的共享数据（由 App.tsx 一次性拉取后下发给各页，避免重复请求） */
export interface AppData {
  systemInfo: SystemInfo | null
  engine: EngineInfo | null
  stats: Stats | null
  projects: Project[]
  datasets: Dataset[]
  reports: Report[]
  templates: TemplateItem[]
  /** 被排除出候选列表的文件（锁文件 / 文件名自带 BROKEN 标记）——照实展示，不静默隐藏 */
  templatesExcluded?: Array<{ name: string; path: string; reason: string }>
  loading: boolean
  error: string | null
  /** 后端设置（含 runParams，供生成任务时带上参数） */
  settings?: Settings | null
}

// ---- 以下四个类型自 lib/api.ts 迁入（2026-10-07 审查低#6：域类型单源）----

export interface PurgeInventory {
  records: { tasks: number; datasets: number; reports: number; projects: number; events: number }
  files: { uploads: number; uploadMb: number; artifacts: number; artifactMb: number }
  recordsTotal: number
  /** 记录与文件都为空 → 按钮置灰（无事可清时不该让人误按） */
  empty: boolean
}

export interface PurgeResult {
  purged: Record<string, number>
  filesRemoved: { uploads: number; artifacts: number }
  message: string
}

/**
 * 【W2-2】批量删除的受理结果：删除**尚未发生**，窗口内可用 token 撤销。
 *
 * `ids` 是真正排程的批次；不存在/已在窗口内的批次会进 `skipped`（带原因），
 * 界面必须把它如实说出来 —— 静默少删比多删更难排查。
 */
export interface BatchDeleteResult {
  token: string
  ids: string[]
  kind: string
  delayMs: number
  /** epoch 秒（与后端 `time.time()` 同源；界面只用来展示剩余窗口） */
  executeAt: number
  remainingMs: number
  skipped: Array<{ id: string; reason: string }>
}

export interface BatchDeleteCancelResult {
  cancelled: boolean
  token: string
  ids: string[]
}

/**
 * 崩溃转储的**元数据**（W2-5 · `GET /maintenance/crash-reports`）。
 *
 * 后端只 `stat` 不读内容：转储正文可能有几 MB 且含现场数据，启动提示没有理由读它。
 * 要正文时走诊断包（`api.diagnose()`，那里会截尾部并脱敏）。
 */
export interface CrashReport {
  /** 文件名（`crash-<pid>.log`）。展示与「已忽略」签名都以它为准 */
  name: string
  sizeBytes: number
  /** 本地时间 ISO（秒级、无时区，与后端 `datetime.fromtimestamp().isoformat()` 同源） */
  modifiedAt: string
}

/** 崩溃扫描载荷：`scanError` 在场 = **没扫成功**，绝不等于「没有崩溃」。 */
export interface CrashReportsPayload {
  items: CrashReport[]
  /** 扫描失败的原始原因（类型名 + 消息）。前端必须把它与空列表区分开 */
  scanError?: string
}

/**
 * 无人引用的上传件（孤儿）扫描结果（后端 `GET /maintenance/uploads/orphans`）。
 *
 * `count` / `totalBytes` 是**全量**口径，`files` 只列前若干条（`truncated` 说明被截断）；
 * `inFlight` 是「宽限期内的在途件」—— 它们**不是**孤儿（可能正在落库），界面不得把它们
 * 算进可清理数量。
 */
export interface UploadOrphansPayload {
  count: number
  totalBytes: number
  files: Array<{ name: string; size: number; mtime: number }>
  truncated?: boolean
  inFlight: number
  skipped: number
  scanned: number
  referencedCount: number
  graceSeconds: number
}

/** 孤儿清理结果：`failed` 非空 = 有文件仍被占用 ⇒ 界面必须如实显示，不得报「清理成功」。 */
export interface UploadOrphanCleanResult {
  removed: number
  freedBytes: number
  failed: string[]
  skipped: number
  wasCount: number
}

export interface DataPreviewPayload {
  sheet: string
  mode?: 'table' | 'matrix'
  // table 模式
  columns?: string[]
  rows?: string[][]
  headerRow?: number
  // matrix 模式
  dates?: string[]
  points?: { id: string; initial: number | null; values: Record<string, number | null> }[]
  thresholdMm?: number | null
  ignoredColumns?: string[]
  // 共有
  scannedRows: number
  truncated: boolean
}

export interface ExportResult {
  blob: Blob
  filename: string
  /** 后端回传的**真实行数**，用于如实提示导出了多少行 */
  rows: number
}

/** App 共享数据包里可定向重拉的资源键（2026-10-07 审查 M9） */
export type SharedDataKey =
  | 'systemInfo' | 'stats' | 'settings' | 'projects'
  | 'datasets' | 'reports' | 'templates'

/* ---- 自动更新（W1-2 · F-1） ---------------------------------------------- */

/** 更新源配置 + 当前/暂存状态（`GET /api/update/status`）。 */
export interface UpdateStatus {
  /** 可完整走「检查 → 下载 → 安装」= 清单 URL 与签名指纹都已配置 */
  configured: boolean
  /** 只有清单 URL（可检查，但**不可下载** —— 没有信任锚就无法核对签名人） */
  sourceConfigured: boolean
  signerPinned: boolean
  /** 未配置/配置非法时的可读原因（配置正确时为空串） */
  reason: string
  currentVersion: string
  manifestHost: string
  allowedHosts: string[]
  staged: StagedUpdate | null
}

/** 已下载并双验通过的安装包（`pending.json` 的界面投影，只含文件名）。 */
export interface StagedUpdate {
  /** 记录损坏（不可安装；界面应提供「取消暂存」重新下载） */
  broken?: boolean
  reason?: string
  version?: string
  file?: string
  size?: number | null
  sha256?: string
  signerThumbprint?: string
  signerSubject?: string
  downloadedAt?: string
  installOnExit?: boolean
  lastError?: string | null
  launchedAt?: string | null
  /** 安装包是否仍在磁盘上（被手工删掉时界面必须能看出来） */
  fileExists?: boolean
  fileSize?: number | null
}

/** 一次检查的结论（`POST /api/update/check`）。 */
export interface UpdateCheck {
  currentVersion: string
  latest: string
  updateAvailable: boolean
  /** 低于最低支持版本（仍**不自动安装**，只是把紧迫性说清楚） */
  required: boolean
  minSupported: string
  notesUrl: string
  publishedAt: string
  installerSize: number
  sha256: string
  manifestHost: string
  signerPinned: boolean
  warnings: string[]
}

/* ---- 逐测点参数：每个工作表一页，每行一个测点 ---- */

/** 表格里的一行 = 一个测点。`merged` 为真时该测点由多行数据组成（测斜：一个孔 × N 个深度），
 *  **共享同一套参数** —— 界面上必须标出来，否则用户会以为漏了几十个测点。 */
export interface PointGroupItem {
  pointId: string
  block: number
  /** 该测点覆盖的工作表行号（后端权威给出，前端只读） */
  rows: number[]
  /** 副键（深度 / 埋深）；无副键列时为空串数组 */
  subKeys: string[]
  label: string
  merged: boolean
  rowCount: number
  initValue: number | null
  noiseMin: number | null
  noiseMax: number | null
  alarm: number | null
  step: number | null
}

export interface PointsSheet {
  name: string
  family: string
  /** 本表是否按测点合并（测斜类：副键列是"深度"） */
  merge: boolean
  /** 副键列表头文字（如「深度」「埋深」）；空串 = 无副键 */
  subKeyHeader: string
  unit: string
  pointCount: number
  rowCount: number
  /** 表级随机范围（未逐点覆盖时用的默认值），界面作为输入框的 placeholder */
  sheetParams: { noise_min?: number | null; noise_max?: number | null;
                 alarm?: number | null; step?: number | null }
  points: PointGroupItem[]
}

export interface PointsPayload {
  templatePath: string
  sheets: PointsSheet[]
  summary: { sheetCount: number; pointCount: number; rowCount: number; configured: number }
  /** `problems` 非空 = 现有配置与当前模板对不上（典型：换了一份模板）⇒ 界面必须红条提示 */
  config: { path: string; exists: boolean; count: number; problems: string[] }
}

export interface PointSaveItem {
  sheet: string
  block: number
  pointId: string
  noiseMin: number | null
  noiseMax: number | null
  alarm: number | null
  step: number | null
}
