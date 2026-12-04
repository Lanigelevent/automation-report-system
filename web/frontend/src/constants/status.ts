/**
 * 状态枚举与其**中文标签**的前端单一事实源（2026-10-17）。
 *
 * 为什么要有它：此前「一个状态该叫什么」有两份、且**已经漂移**——
 *   后端 `api/system.py` 的 `_DS_STATUS` / `_TASK_STATUS`（CSV 导出与图例）写
 *   `running: 执行中`，而本侧 `lib/format.ts` 写「生成中」；
 *   本侧 `datasetStatus` 还有一条 `warning → 含异常` 的**死分支**（`warning` 只
 *   存在于 store 种子数据的 **projects** 里，datasets 的状态永远是
 *   pending / validated / failed 三者之一）。
 * 而两侧**没有任何测试盯着**（后端契约零断言、前端测试把 lib/format 整体 mock）。
 *
 * 与后端的关系：后端对应单源在 `web/backend/app/status_labels.py`。由
 * `tools/_verify_status_labels.py` 做**双向一致性守卫**：任一侧多/少一个状态、
 * 或中文名不一致即判红。
 *
 * ⚠ chip 语义色（CSS class）是**本侧专属**：后端 CSV 不需要颜色，故不进共享单源，
 *   但仍由同一张键集合派生（新增状态忘配颜色即编译报错）。
 * ⚠ 状态色永远与文字标签**同时出现**，不单靠颜色传达含义（无障碍要求）。
 */

/** 数据集状态（顺序即 CSV 图例展示顺序，与后端逐字一致）。 */
export const DATASET_STATUSES = ['pending', 'validated', 'failed'] as const
export type DatasetStatus = (typeof DATASET_STATUSES)[number]

/** 报表任务状态。 */
export const TASK_STATUSES = [
  'queued',
  'running',
  'timeout_pending',
  'succeeded',
  'failed',
  'cancelled',
] as const
export type TaskStatus = (typeof TASK_STATUSES)[number]

/** 数据集状态 → 中文名（与后端 `DATASET_STATUS_LABELS` **逐字一致**，守卫会核对）。 */
export const DATASET_STATUS_LABELS: Record<DatasetStatus, string> = {
  pending: '待校验',
  validated: '已校验',
  failed: '校验未通过',
}

/** 报表任务状态 → 中文名（与后端 `TASK_STATUS_LABELS` **逐字一致**）。 */
export const TASK_STATUS_LABELS: Record<TaskStatus, string> = {
  queued: '排队中',
  running: '生成中',
  timeout_pending: '超时待收尾',
  succeeded: '已交付',
  failed: '执行失败',
  cancelled: '已停止',
}

/**
 * 运行时收窄：后端下发的状态码是 `string`，未必落在枚举内（旧数据 / 新状态未同步）。
 * 两个谓词让调用方**必须**显式处理未知值，避免 `Record` 下标拿到 `undefined`。
 */
export function isDatasetStatus(v: string): v is DatasetStatus {
  return (DATASET_STATUSES as readonly string[]).includes(v)
}

export function isTaskStatus(v: string): v is TaskStatus {
  return (TASK_STATUSES as readonly string[]).includes(v)
}

/**
 * **运行态**（未到终态）—— 「进行中」在这份单源里只定义一次。
 *
 * 为什么值得单独定义：此前前端 4 处手写 `'running' || 'queued'`
 * （TaskDetail 的 `running` / 事件流挂载条件 / `settled` 判定，TaskListPanel 的在跑计数），
 * 后端另有 4 处同义写法（并发占位、停止校验、启动收敛、仪表盘 KPI）。
 * 新增一个非终态（设想 `paused`）要改 8 处，漏一处就是「KPI 少算 / 停止按钮失灵 /
 * 事件流不挂」这类**静默不一致** —— 没有测试会红，只是数字和按钮悄悄不对。
 *
 * ⚠ 必须 ⊆ `TASK_STATUSES`（守卫核对）：写错字面量会得到一个**永不命中**的死集合，
 *   而它的表现恰好是「所有任务都不算进行中」（进度条不动、停止按钮变下载）。
 *
 * 【R0-3 修复 2026-10-19】`timeout_pending`（超时待收尾）**算进行中**：
 *   超时后任务线程仍阻塞在 WPS COM 里，**单实例名额尚未释放** ⇒ 此时若不算
 *   进行中，前端会把它当已结束（停止按钮变成下载、进度条停住），
 *   用户据此再点一次「生成」⇒ 两个任务并发驱动同一份汇总表。
 *   等任务线程真正退出，后端落终态 `failed`，该集合自然不再命中。
 */
export const RUNNING_STATUSES = ['queued', 'running', 'timeout_pending'] as const

/** 该任务状态是否仍占用资源（未到终态）。未知状态码按「非运行中」处理。 */
export function isTaskRunning(v: string): boolean {
  return (RUNNING_STATUSES as readonly string[]).includes(v)
}

/** chip 语义色（本侧专属；键集合由上面派生，漏配即编译报错）。 */
export const DATASET_STATUS_CHIP: Record<DatasetStatus, string> = {
  pending: 'chip-warn',
  validated: 'chip-ok',
  failed: 'chip-bad',
}

export const TASK_STATUS_CHIP: Record<TaskStatus, string> = {
  queued: 'chip-blue',
  running: 'chip-blue',
  timeout_pending: 'chip-warn',
  succeeded: 'chip-ok',
  failed: 'chip-bad',
  cancelled: 'chip-warn',
}

/**
 * 语义色 token（`Chip` 的 tone 口径）。
 *
 * 【§387】为什么要在 CHIP 之外**再存一份 TONE**：此前各处是用
 * `meta.cls.includes('ok') ? 'ok' : meta.cls.includes('bad') ? 'bad' : 'warn'`
 * **从 CSS 类名反推语义** —— 5 处各写一遍（BatchRow / blocks-data / TaskListPanel /
 * Dashboard / TaskDetail），两处风险都真实发生过：
 *   ① **改名即静默变色**：`chip-ok` 若改成 `chip-success`，反推失败 ⇒ 状态标签掉到
 *      兜底色，"成功/失败"看不出区别（改了样式才发现）；
 *   ② **反推链漏档**：Dashboard 那处只写 `includes('ok') ? 'ok' : 'warn'`，**丢了两档**
 *      （bad / blue）。⚠ 如实说明：它当前输入只有 `succeeded|cancelled`，所以**现在恰好不错**；
 *      但只要那张映射将来出现 `failed`，就会静默显示成**告警黄**——是潜伏的错色，不是现存 bug。
 * 现在语义由本表单一给出，CHIP 只管外观，两者键集合都由 `DatasetStatus`/`TaskStatus`
 * 派生（漏配即编译报错），5 处直接 `tone={meta.tone}`。
 */
export type ChipTone = 'ok' | 'warn' | 'bad' | 'blue' | 'dark'

export const DATASET_STATUS_TONE: Record<DatasetStatus, ChipTone> = {
  pending: 'warn',
  validated: 'ok',
  failed: 'bad',
}

export const TASK_STATUS_TONE: Record<TaskStatus, ChipTone> = {
  queued: 'blue',
  running: 'blue',
  timeout_pending: 'warn',
  succeeded: 'ok',
  failed: 'bad',
  cancelled: 'warn',
}
