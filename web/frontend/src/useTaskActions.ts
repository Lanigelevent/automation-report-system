import { useCallback } from 'react'
import { api, ApiError } from './lib/api'
import { errorMessage } from './lib/errors'
import { normalizeRunParams } from './lib/runparams'
import type { AppData, Dataset, RunParams, Task } from './types'

interface ToastLike {
  show: (message: string, tone?: 'info' | 'ok' | 'warn' | 'error') => void
}

export interface TaskActionsDeps {
  data: AppData
  go: (route: string) => void
  reload: () => void
  dismissOnboarding: () => void
  toast: ToastLike
}

/** 任务创建/批量提交/重跑动作与页面稳定回调（2026-12-30 自 App.tsx 抽出，纯搬移）。 */
export function useTaskActions({ data, go, reload, dismissOnboarding, toast }: TaskActionsDeps) {
  /**
   * 运行参数载荷（**单一事实源**）：新建任务与「仅模板」运行共用同一份口径。
   *
   * 取自「设置 → 报表生成参数」（持久化，FR-10）；调用方给了 `runParams` 就用它
   * （「重新执行」必须传 —— 任务记录里写着"重跑能复用"，而此前它取的是**当前设置**：
   * 用户改过参数后再点重跑，跑的其实不是当初那一次）。
   */
  const runParamsPayload = useCallback((override?: Partial<RunParams>) => {
    const rp = normalizeRunParams({ ...(data.settings?.runParams), ...(override) })
    return {
      randomParams: rp.randomParams,
      rounds: rp.rounds,
      exportPdf: rp.exportPdf,
      pdfMode: rp.pdfMode,
      recalcMode: rp.recalcMode,
      sleepScale: rp.sleepScale,
      macro: rp.macro,
      dailyPath: rp.dailyPath,
      pdfPath: rp.pdfPath,
      pdfAppendDate: rp.pdfAppendDate,
      // 维护·诊断：确定性随机种子。漏这一行 = 面板填了也不生效（且 202 + 零提示）
      randomSeed: rp.randomSeed,
    }
  }, [data.settings?.runParams])

  /**
   * 创建生成任务。
   *
   * `templateId` 由调用方**显式传入**：导入页的下拉里用户可能选了别的（或刻意选了
   * 「（未选择）」）。此前一律取 `templates[0]` —— 等于把用户的选择当空气，
   * 而界面还显示着他选的那个，属于"界面说的和实际跑的"不一致。
   * 未传时才回落第一个（工作台的一键生成没有模板下拉，走回落是对的）。
   */
  const createFrom = useCallback(async (dataset: Dataset, opts?: {
    title?: string
    templateId?: string
    /**
     * 沿用这套运行参数（不传则取当前设置）。
     * 「重新执行」必须传 —— 任务记录里写着"重跑能复用"，而此前它取的是**当前设置**：
     * 用户改过参数后再点重跑，跑的其实不是当初那一次（声称与实际不符）。
     */
    runParams?: Partial<RunParams>
  }) => {
    const templateId = opts?.templateId ?? data.templates[0]?.id ?? ''
    if (data.engine?.mode === 'com' && !templateId) {
      toast.show('真实 WPS 模式需要先把模板汇总表放进 data/ 目录', 'warn')
      go('import')
      return
    }
    try {
      const task = await api.createTask({
        datasetId: dataset.id,
        templateId,
        title: opts?.title ?? `${dataset.name.replace(/\.[^.]+$/, '')} 报表`,
        // 运行参数取自「设置 → 报表生成参数」（持久化，FR-10）；
        // 用户在导入页改了参数也会即时写回设置，所以这里拿到的就是他要跑的那套。
        ...runParamsPayload(opts?.runParams),
      })
      toast.show('任务已创建，正在排队…', 'ok')
      dismissOnboarding()
      go(`task/${task.id}`)
      reload()
    } catch (err) {
      toast.show(errorMessage(err), 'error')
    }
    // 【FE-1】依赖里**不列** `data.settings`：函数体只经 `runParamsPayload`（其自身
    //   依赖 `data.settings?.runParams`）间接读它 ⇒ 已由 `runParamsPayload` 传递。多列一项会让
    //   本 callback 在 settings 的**任何**字段变化时重建（外观/引导偏好也算）⇒ 下游 memo 白失效。
  }, [data.engine, data.templates, dismissOnboarding, go, toast, reload, runParamsPayload])

  /**
   * 【2026-10-23 · U3】「仅模板」运行入口：**不导入现场数据**，直接跑汇总表。
   *
   * 为什么必须有这个入口（真实用户审查 F3 · 上手成本的总闸门）
   * -------------------------------------------------------
   * 手册 §一·二 写的主线是「已有汇总表 + 日报表，只想追加一期数据并出 PDF」，
   * 但**默认交付形态是 WebView2**，而 Web 端此前**唯一的建任务入口挂在数据批次行上**
   * ⇒ 用户即使材料齐备，也必须先上传一个现场数据文件（或点「生成示例数据」）
   * ⇒ 纯流程摩擦，且**不懂电脑的现场人员大概率卡在第一次**。
   *
   * ⚠ `templateId` 由调用方**显式传入**（界面上有下拉）⇒ 不用 `templates[0]`
   * 把用户的选择当空气。
   */
  const createFromTemplate = useCallback(async (templateId: string, opts?: {
    title?: string
    runParams?: Partial<RunParams>
    /** 重新执行原任务时沿用其期次重跑参数 */
    rerunRound?: number
    rerunSource?: string | null
  }) => {
    if (data.engine?.mode === 'com' && !templateId) {
      toast.show('真实 WPS 模式需要先把模板汇总表放进 data/ 目录', 'warn')
      go('import')
      return
    }
    try {
      const task = await api.createTask({
        templateId,
        title: opts?.title ?? '报表 · 汇总表（不导入现场数据）',
        ...runParamsPayload(opts?.runParams),
        ...(opts?.rerunRound ? { rerunRound: opts.rerunRound } : {}),
        ...(opts?.rerunSource ? { rerunSource: opts.rerunSource } : {}),
      })
      toast.show('任务已创建，正在排队…', 'ok')
      dismissOnboarding()
      go(`task/${task.id}`)
      reload()
    } catch (err) {
      toast.show(errorMessage(err), 'error')
    }
  }, [data.engine, dismissOnboarding, go, toast, reload, runParamsPayload])

  /**
   * 【W2-1 §4.2】引导第 ③ 步：生成一份合成示例数据并**立即建任务**。
   *
   * 与导入页的「生成示例数据」不同：那个只造数据、停在页面上供用户检查；
   * 引导要的是「分钟级看到第一份报表」，故数据造好后直接走 `createFrom`。
   * ⚠ 只在**沙箱模式**由引导开放（OnboardingGuide 侧判据）——真实 WPS 下
   * 这会向用户的正式汇总表追加一期，不能当作演练。
   */
  const runSample = useCallback(async () => {
    try {
      const ds = await api.createSampleDataset()
      await createFrom(ds)
    } catch (err) {
      toast.show(`生成示例数据失败：${errorMessage(err)}`, 'error')
    }
  }, [createFrom, toast])

  /**
   * 「重跑某一期」（2026-10-24）。
   *
   * 语义（与后端 `core/rerun_period.py` 同源，界面不另编一套）：回到**该期之前**的状态，
   * 把该期**及其后续期次**整段重跑（期与期之间是增量依赖链）⇒ 该期之前的数据不变。
   *
   * ⚠ 运行参数取**当前设置**（与「仅模板」运行同一口径）：重跑按当前参数重新抽样，
   * 这正是"重跑"的意义（参数写错了就靠它重来一次）。
   */
  const createRerun = useCallback(async (templateId: string, round: number) => {
    if (!templateId) {
      toast.show('请先选择要重跑的汇总表', 'warn')
      return
    }
    try {
      const task = await api.createTask({
        templateId,
        title: `重跑第 ${round} 期`,
        rerunRound: round,
        ...runParamsPayload(),
      })
      toast.show('重跑任务已创建，正在排队…', 'ok')
      dismissOnboarding()
      go(`task/${task.id}`)
      reload()
    } catch (err) {
      toast.show(errorMessage(err), 'error')
    }
  }, [dismissOnboarding, go, toast, reload, runParamsPayload])

  /**
   * 【W2-2】批量生成报表：把导入页多选的**已校验**批次逐个提交为任务。
   *
   * 为什么逐个 `POST /tasks` 而不是后端批量端点：任务创建闸门本身就是并发红线
   * （真实 WPS 同时只允许一个任务）。逐个提交让"受理了几个"是**逐条真实结果**，
   * 而不是一个笼统的 202；遇到 409（WPS 正忙）立即停 —— 后面再提交也只会继续 409。
   *
   * ⚠ 已知边界（与引擎容量同源，交给 W2-6 的排队/定时执行解决）：真实 WPS 模式下
   * 多选 N 个批次通常只有第 1 个被受理，其余会如实报「未受理」。这里**绝不**
   * 假装全部成功 —— 那会让用户以为报表都在路上。
   */
  const createMany = useCallback(async (datasets: Dataset[], templateId: string) => {
    if (!datasets.length) return
    if (data.engine?.mode === 'com' && !templateId) {
      toast.show('真实 WPS 模式需要先把模板汇总表放进 data/ 目录', 'warn')
      go('import')
      return
    }
    let ok = 0
    let firstErr = ''
    for (const ds of datasets) {
      try {
        await api.createTask({
          datasetId: ds.id,
          templateId,
          title: `${ds.name.replace(/\.[^.]+$/, '')} 报表`,
          ...runParamsPayload(),
        })
        ok += 1
      } catch (err) {
        firstErr = firstErr || errorMessage(err)
        if (err instanceof ApiError && err.status === 409) break
      }
    }
    if (!ok) {
      toast.show(`批量生成失败：${firstErr || '没有任务被受理'}`, 'error')
      return
    }
    if (ok === datasets.length) {
      toast.show(`已提交 ${ok} 个报表任务，正在排队…`, 'ok')
    } else {
      toast.show(
        `已提交 ${ok}/${datasets.length} 个任务；其余未受理：${firstErr || '后端未说明原因'}`
        + '（真实 WPS 同时只能执行一个任务，请等当前任务结束后再生成）', 'warn')
    }
    go('task')
    reload()
  }, [data.engine, go, toast, reload, runParamsPayload])

  /**
   * 【C-6】任务列表批量重跑：为选中的历史任务**各新建一个任务**（保留历史记录与产物）。
   * 逐条 POST /tasks 与 createMany 同口径：409（WPS 忙）立即停止，如实报告已受理数。
   */
  const rerunMany = useCallback(async (tasks: Task[]) => {
    if (!tasks.length) return
    let ok = 0
    let firstErr = ''
    for (const t of tasks) {
      const datasetId = t.datasetId && data.datasets.some((d) => d.id === t.datasetId)
        ? t.datasetId : ''
      const templateId = t.templateId || ''
      if (!datasetId && !templateId) {
        firstErr = firstErr || '原数据批次与模板均已不存在'
        continue
      }
      if (data.engine?.mode === 'com' && !templateId) {
        firstErr = firstErr || '真实 WPS 模式缺少可用模板'
        continue
      }
      try {
        await api.createTask({
          ...(datasetId ? { datasetId } : {}),
          ...(templateId ? { templateId } : {}),
          title: t.title,
          ...runParamsPayload(t.runParams),
        })
        ok += 1
      } catch (err) {
        firstErr = firstErr || errorMessage(err)
        if (err instanceof ApiError && err.status === 409) break
      }
    }
    if (!ok) {
      toast.show(`批量重跑失败：${firstErr || '没有任务被受理'}`, 'error')
      return
    }
    if (ok === tasks.length) {
      toast.show(`已提交 ${ok} 个重跑任务，正在排队…`, 'ok')
    } else {
      toast.show(
        `已提交 ${ok}/${tasks.length} 个重跑任务；其余未受理：${firstErr || '后端未说明原因'}`,
        'warn',
      )
    }
    reload()
  }, [data.datasets, data.engine, runParamsPayload, toast, reload])

  const onRetry = useCallback((task: Task) => {
    // 仅模板 / 重跑某一期的任务没有数据批次（datasetId 为空串）——按原模板回放，
    // 不能走「找数据集」分支，否则会把可重跑的任务误报成“原数据批次已不存在”。
    if (!task.datasetId) {
      if (!task.templateId) {
        toast.show('原任务缺少数据批次与模板信息，无法重跑', 'error')
        return
      }
      const rp = task.runParams as (RunParams & {
        rerunRound?: number; rerunSource?: string | null
      }) | undefined
      void createFromTemplate(task.templateId, {
        title: task.title,
        runParams: rp,
        rerunRound: typeof rp?.rerunRound === 'number' ? rp.rerunRound : undefined,
        rerunSource: rp?.rerunSource ?? null,
      })
      return
    }
    const dataset = data.datasets.find((d) => d.id === task.datasetId)
    if (!dataset) {
      toast.show('原数据批次已不存在，无法重跑', 'error')
      return
    }
    // 重跑沿用**原任务的模板与运行参数**，而不是"当前的模板 / 当前的设置" ——
    // 只有这样「重新执行」才是真正复现那一次；否则改过参数后重跑会跑出不同结果。
    void createFrom(dataset, {
      title: task.title, templateId: task.templateId, runParams: task.runParams,
    })
  }, [data.datasets, createFrom, createFromTemplate, toast])

  /* ---- 传给页面的稳定回调（配合页面 memo：全局状态切换不重渲染页面子树）---- */
  const handleDashboardGenerate = useCallback(
    (d: Dataset) => createFrom(d), [createFrom])
  // 返回 Promise（不再 void）：导入页要按在途态禁用「生成报表」，否则真实 WPS 模式下
  // 连点两下会发两次 POST /tasks（第二次 409），用户却以为排队成功。
  const handleImportGenerate = useCallback(
    (d: Dataset, tid: string) => createFrom(d, { templateId: tid }), [createFrom])
  const handleImportGenerateMany = useCallback(
    (ds: Dataset[], tid: string) => void createMany(ds, tid), [createMany])
  const handleGenerateFromTemplate = useCallback(
    (tid: string) => void createFromTemplate(tid), [createFromTemplate])
  const handleRerunPeriod = useCallback(
    (tid: string, round: number) => void createRerun(tid, round), [createRerun])
  return {
    handleDashboardGenerate,
    handleImportGenerate,
    handleImportGenerateMany,
    handleGenerateFromTemplate,
    handleRerunPeriod,
    runSample,
    onRetry,
    rerunMany,
  }
}
