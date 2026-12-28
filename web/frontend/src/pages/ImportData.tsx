import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Button, Card, ConfirmDialog, Hint, Icons, PageHeader, Pagination, SectionHead, Segmented, StateBlock } from '../components/ui'
import { Dropzone, RuleCard, RowSkeleton, Stepper, ValidationPanel } from '../components/blocks'
import { ConfigPanel } from '../components/ConfigPanel'
import { ImportWizard } from '../components/ImportWizard'
import type { ActionBarConfig } from '../components/Shell'
import { useStagger } from '../hooks'
import { useToast } from '../toast'
import {api} from '../lib/api'
import { fmtSize } from '../lib/format'
import { normalizeRunParams } from '../lib/runparams'
import type { AppData, Dataset, RunParams, TemplateItem, ValidationResult } from '../types'
import type { SharedDataKey } from '../types'
import { errorMessage } from '../lib/errors'
import { SEMANTIC_FIELDS, emptySemanticMap } from '../constants/semanticFields'
import type { SemanticField } from '../constants/semanticFields'
import { ColumnMapDialog } from '../components/ColumnMapDialog'
import { BatchRow } from '../components/BatchRow'
// 状态枚举与中文名的单源（与后端 app/status_labels.py 由守卫双向核对）
import { DATASET_STATUSES, DATASET_STATUS_LABELS } from '../constants/status'
import type { DatasetStatus } from '../constants/status'

// 2026-09-25 用户视角审查：原四步里的「字段映射」并没有对应的界面能力，
// 摆出来只会让人点了一个不存在的步骤。收敛为三个真实阶段；
// 步骤条也已改为纯进度指示（不可点击，见 blocks.Stepper）。
const STEPS = ['上传数据', '数据校验', '生成报表']

interface Props {
  data: AppData
  /** templateId 由调用方带出去：不能默认用"第一个模板"，否则用户在下拉里选的会被忽略 */
  onGenerate: (dataset: Dataset, templateId: string) => void | Promise<void>
  /**
   * 【W2-2】批量生成：多选批次后逐个提交为任务（调用方负责并发闸门的如实反馈）。
   * 不传则不出现批量生成按钮（独立单测/旧调用方无需构造该方法）。
   */
  onGenerateMany?: (datasets: Dataset[], templateId: string) => void
  onChanged: (scope?: SharedDataKey[]) => void
  onNavigate: (route: string) => void
  setActionBar: (cfg: ActionBarConfig | null) => void
  /** 侧栏「常用模板」点进来的模板 id：消费一次即选中它（见 App 的 pickTemplate） */
  templateIntent?: string | null
  onIntentHandled?: () => void
}

/** 【W2-2】撤销窗口（与后端 `UndoQueue.DEFAULT_DELAY_MS` 同值，界面口径 5 秒）。 */
const UNDO_DELAY_MS = 5000

export function ImportData({ data, onGenerate, onGenerateMany, onChanged, onNavigate, setActionBar, templateIntent, onIntentHandled }: Props) {
  const { datasets, projects, templates, engine, loading } = data
  const toast = useToast()
  const fileRef = useRef<HTMLInputElement>(null)

  /* 【W2-1 §4.5】「自由填写」仍是默认主线（既有界面与测试都以它为前提）；
     「按步骤」只是并列的第二条主线，切换不影响任何共享状态。 */
  const [mode, setMode] = useState<'free' | 'wizard'>('free')
  const [step, setStep] = useState(0)
  const [templateId, setTemplateId] = useState(templates[0]?.id ?? '')
  // 向导的就地错误提示：toast 会消失，向导回到某一步时要能看到"上一次为什么失败"。
  // 自由形态不渲染它们（DOM 与既有测试保持不变）。
  const [uploadError, setUploadError] = useState<string | null>(null)
  const [validateError, setValidateError] = useState<string | null>(null)
  const [uploading, setUploading] = useState(false)  // 2026-10-07 审查低#2 改名：原状态名与语义无关
  const [validation, setValidation] = useState<ValidationResult | null>(null)
  const [validatingId, setValidatingId] = useState<string | null>(null)
  // 「生成报表」在途集合：真实 WPS 模式下连点两下会发两次建任务请求（第二次 409），
  // 用户却以为排队成功。工作台侧早就有 busyId 防连点，导入页此前没有。
  const [generatingIds, setGeneratingIds] = useState<string[]>([])

  const handleGenerate = (d: Dataset) => {
    if (generatingIds.includes(d.id)) return
    setGeneratingIds((prev) => [...prev, d.id])
    Promise.resolve(onGenerate(d, templateId)).finally(() => {
      setGeneratingIds((prev) => prev.filter((id) => id !== d.id))
    })
  }
  const [uploadNotes, setUploadNotes] = useState<string[]>([])
  /** 最近一次上传成功的批次 id（供「校验全部」用） */
  const [lastUploadIds, setLastUploadIds] = useState<string[]>([])

  // —— 报表生成参数（B1 批）——
  // 单一真源在后端 settings.runParams；本地 state 只是它的镜像，改一次存一次。
  const [runParams, setRunParams] = useState<RunParams>(() => normalizeRunParams(data.settings?.runParams))
  const [dailyTemplates, setDailyTemplates] = useState<TemplateItem[]>([])
  const [dailyErr, setDailyErr] = useState<string | null>(null)
  // 最新值的旁路：save() 要拿到「本次改动前」的值来合并，必须避免闭包里的过期引用
  const rpRef = useRef(runParams)

  // ⚠ 模板自动选中必须放在 effect 里，不能只靠 useState 的初值。
  // 首帧 data.templates 还是空的（异步加载），初值算出来是 ''，而 useState 的
  // 初始化函数**只跑一次** → 数据到了也不会补上，下拉永远停在「（未选择）」。
  // 后果不只是难看：配置面板出不来、needTemplate 在真实 COM 模式会误报
  // 「未选模板时无法创建生成任务」，而实际 createFrom 用的是 templates[0]。
  // 只自动选一次：用户手动选了「（未选择）」之后不再被强行改回去。
  const autoPicked = useRef(false)
  useEffect(() => {
    if (!templates.length) return
    if (!autoPicked.current) {
      autoPicked.current = true
      if (!templateId) {
        setTemplateId(templates[0].id)
        return
      }
    }
    // 选中的模板在重扫后消失了 → 回落第一个，避免下拉显示空白却仍按旧 id 建任务
    if (templateId && !templates.some((t) => t.id === templateId)) setTemplateId(templates[0].id)
  }, [templates, templateId])

  // 侧栏点模板带进来的意图：选中它并立刻清空，避免下次进页面被旧意图改回去。
  useEffect(() => {
    if (!templateIntent) return
    if (templates.some((t) => t.id === templateIntent)) {
      autoPicked.current = true
      setTemplateId(templateIntent)
    }
    onIntentHandled?.()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [templateIntent])

  // 后端 settings 加载完成后（App 的 data 变化）把镜像同步过来。
  // 若用户此刻正在本页改参数，后到的旧值会覆盖 —— 用 dirtyRef 挡住这种回灌。
  const dirtyRef = useRef(false)
  useEffect(() => {
    if (dirtyRef.current) return
    const next = normalizeRunParams(data.settings?.runParams)
    rpRef.current = next
    setRunParams(next)
  }, [data.settings])

  // 日报表要单独按 kind=daily 拉一次：AppData.templates 是汇总表口径（FR-01），
  // 混在一起会让「日报表」下拉里出现汇总表。
  // 【2026-12-25 审查轮】重扫模板时也重新拉一次（原只在挂载拉一次 ⇒ 新放进的日报表
  // 或首次失败后无法在页内恢复，只能刷新整页）。序号防旧响应覆盖新结果。
  const dailyReqRef = useRef(0)
  const refreshDailyTemplates = useCallback(() => {
    const seq = ++dailyReqRef.current
    api.templates('daily')
      .then((r) => {
        if (dailyReqRef.current !== seq) return
        setDailyTemplates(r.items); setDailyErr(null)
      })
      .catch((err) => {
        if (dailyReqRef.current !== seq) return
        setDailyTemplates([]); setDailyErr(errorMessage(err))
      })
  }, [])
  useEffect(() => {
    refreshDailyTemplates()
    return () => { dailyReqRef.current += 1 }
  }, [refreshDailyTemplates])

  /**
   * 改一项 → 本地立即回显（不卡输入）→ 归一 → 落库 → 让 App 重新拉一次。
   * 副作用不放进 setState 的 updater：updater 必须是纯函数（StrictMode 会调两次），
   * 否则一次改动会打两次 PATCH。
   */
  // 2026-10-04 R1 修复 F4：PATCH 去抖 400ms（trailing）。此前每个按键 = 1 次 PATCH
  // + 1 次全站重拉（App useAsync 并发 7 个 GET），输入「执行宏名」6 个字符 = 42 个
  // 请求；且连续 PATCH 无序返回时镜像同步可能用旧响应覆盖用户正在输入的值。
  // 本地回显保持即时（rpRef + setRunParams 同步），只有落库被去抖。
  const saveTimerRef = useRef<number | null>(null)
  const save = useCallback((patch: Partial<RunParams>) => {
    const next = normalizeRunParams({ ...rpRef.current, ...patch })
    rpRef.current = next
    setRunParams(next)
    dirtyRef.current = true
    if (saveTimerRef.current !== null) window.clearTimeout(saveTimerRef.current)
    saveTimerRef.current = window.setTimeout(() => {
      saveTimerRef.current = null
      // §339：`dirtyRef` 的语义是「**有未提交给后端的编辑**」⇒ 提交动作一发生就清。
      // 原实现把它写在请求的 `.finally` 里（响应回来才清），有两个后果：
      //   ① 重复补发：慢网络下 PATCH 已发出但未 resolve 时用户关页面/切页 ⇒ dirty
      //      仍为真 ⇒ cleanup 又补发一次（CI run 2859 的 `expected 1, got 2` 就是这个）；
      //   ② 🔴 **静默丢数据**：改 A → PATCH_A 在飞 → 改 B（dirty=true）→ A 的
      //      `.finally` 把 dirty 清掉（B 未提交却被标记为已提交）→ 卸载认为干净 ⇒
      //      不补发 ⇒ B 的编辑永久丢失且无任何提示。
      // 判据：`ImportData.test.tsx` 的「前一次 PATCH 还没回来时又改了参数…」。
      dirtyRef.current = false
      api.patchSettings({ runParams: rpRef.current })
        .then(() => onChanged(['settings']))  // 只动了 runParams（M9 定向重拉）
        .catch((err) => toast.show(`参数未保存：${errorMessage(err)}`, 'error'))
    }, 400)
  }, [onChanged, toast])

  // 卸载时：未触发的去抖定时器**不能只是清掉**。
  // 审查低#6 的原意是"卸载后不该再偷偷 PATCH + 触发全站重拉"，但"清掉定时器"
  // 同时也把**最后一次编辑一起扔了**：用户在 400ms 内改完就走，那次 PATCH 永不
  // 发出，本地镜像 rpRef 也随组件销毁 —— 界面显示的值与落库值就此分叉，且无任何提示
  // （静默丢数据）。现改为：脏了就**立刻补发一次**，干净才真正丢弃。
  useEffect(() => () => {
    if (saveTimerRef.current !== null) window.clearTimeout(saveTimerRef.current)
    if (!dirtyRef.current) return
    dirtyRef.current = false
    // 注意：这是在组件卸载后发出的请求，promise 仍会 resolve —— 故 onChanged /
    // toast 都取自 cleanup 闭包当刻的引用（父组件的稳定引用），不会再触碰本组件状态。
    api.patchSettings({ runParams: rpRef.current })
      .then(() => onChanged(['settings']))
      .catch((err) => toast.show(`参数未保存：${errorMessage(err)}`, 'error'))
  }, [onChanged, toast])

  const activeProjectId = data.projects[0]?.id
  const comMode = engine?.mode === 'com'
  const needTemplate = comMode && !templateId

  const rows = useMemo(
    () => [...datasets].sort((a, b) => (a.createdAt < b.createdAt ? 1 : -1)),
    [datasets],
  )
  const ruleRef = useStagger<HTMLDivElement>([])

  const onPickFiles = useCallback(() => fileRef.current?.click(), [])

  // 导入页有明确主操作：把选文件放到拇指可达的底部吸附栏。
  // 向导模式下没有单一主操作（每步不同）⇒ 摘掉吸附栏，避免它把当前步的按钮
  // 挤到第二屏、或诱导用户跳过门槛直接"选择文件"。
  useEffect(() => {
    if (mode === 'wizard') {
      setActionBar(null)
      return
    }
    setActionBar({ label: uploading ? '正在上传…' : '选择文件并校验', onClick: onPickFiles, disabled: uploading })
  }, [setActionBar, onPickFiles, uploading, mode])

  const uploadingRef = useRef(false)
  const handleFiles = async (files: FileList) => {
    // 重入守卫：双击/并发拖放时第二次直接忽略（否则两次 upload 结果互相覆盖 uploadNotes）
    if (uploadingRef.current) return
    uploadingRef.current = true
    setUploading(true)
    setUploadNotes([])
    setUploadError(null)
    setStep(0)
    try {
      const res = await api.uploadDatasets(files, activeProjectId)
      const notes: string[] = []
      res.items.forEach((d) => {
        const p = (d as Dataset & { parse?: { notes?: string[] } }).parse
        notes.push(`${d.name}：${d.points} 条记录 · ${d.missingColumns} 列缺失 · ${d.overLimit} 条超限`)
        ;(p?.notes ?? []).forEach((n) => notes.push(`  · ${n}`))
      })
      res.skipped.forEach((s) => notes.push(`× ${s.name}：${s.reason}`))
      setUploadNotes(notes)
      setLastUploadIds(res.items.map((d) => d.id))
      toast.show(`已解析 ${res.items.length} 个文件${res.skipped.length ? `，${res.skipped.length} 个被拒` : ''}`,
        res.skipped.length ? 'warn' : 'ok')
      onChanged(['datasets', 'stats'])
      // 上传后立刻校验第一个文件，把「上传→校验」串成一条线
      if (res.items[0]) await runValidate(res.items[0].id)
    } catch (err) {
      setUploadError(errorMessage(err))
      toast.show(errorMessage(err), 'error')
    } finally {
      uploadingRef.current = false
      setUploading(false)
    }
  }

  const runValidate = async (datasetId: string) => {
    setValidatingId(datasetId)
    setValidateError(null)
    setStep(1)
    try {
      const result = await api.validateDataset(datasetId, templateId)
      setValidation(result)
      setStep(2)
      // 2026-09-25 用户视角审查：告警与未通过曾混称"异常"，与面板的绿色
      // 「全部通过」打架。分开说，并明确告警不阻断生成。
      //
      // ======================================================================
      // 【2026-10-06 设计原则】校验结论的判据顺序：**具体项数优先，ok 只兜底**
      // ======================================================================
      // 这不是实现细节，是一条**原则**。改这段代码前先读完下面三行，
      // 不要因为"看起来啰嗦"而简化掉任一条 —— 每条都对应一个真实缺陷。
      //
      // ① 失败**项数**一律取 `checks.filter(c => c.status === 'fail').length`，
      //    **即使 result.ok 为 true 也照样算**。用户据此知道要改哪几项，
      //    这是校验结果最有价值的信息。
      // ② `result.ok` **只用来兜住"一个 fail 项都没有"的情形**：
      //    ok=false 而 fails=0 → 数据不一致（后端判了未通过，却没有任何
      //    可指认的失败项），必须显式提示，不得静默放过。
      // ③ 因此**不要**把本段简化成"只看 result.ok"。那样会引入比原缺陷
      //    更费解的表现：用户看到绿色「全部通过」却配着一排红色检查项。
      //    主理人 2026-10-06 明确采纳了 ①② 并撤回了"ok 是唯一权威"的取向。
      //
      // 【为什么不能只看 fails】那种情形下 fails=0，原逻辑会走 else 分支报
      // 「全部通过」—— 那是**谎报**。用户据此认为数据没问题而继续下一批，
      // 等真出问题才发现，代价远高于多显示一条警告。项目红线是
      // 「宁可吵闹不可错数」，故此处显式提示而非静默放过。
      //
      // ⚠ 与 ValidationPanel（components/blocks.tsx）的一致性：面板以
      //   `result.ok` 决定绿/红 Chip（兜底用），失败项数由 checks 逐行渲染。
      //   修复前两者会**互相打架** —— 面板红着说「0 项阻断」、
      //   toast 绿着说「全部通过」。修复后同源同色。
      //   ⚠ 改这里时**同步**看 blocks.tsx 的 ValidationPanel，两处判据
      //   必须一致，否则会重新出现同屏自相矛盾。
      const fails = result.checks.filter((c) => c.status === 'fail').length
      const warns = result.checks.filter((c) => c.status === 'warn').length
      // 数据不一致：后端判了未通过，却没有任何可指认的失败项（原则 ②）
      const inconsistent = !result.ok && fails === 0
      if (inconsistent) {
        toast.show(
          '后端判定未通过，但没有具体失败项，请检查数据一致性',
          'error',
        )
      } else if (fails) {
        toast.show(`校验未通过：${fails} 项未通过${warns ? ` · 另有 ${warns} 项告警` : ''}`, 'error')
      } else if (warns) {
        toast.show(`校验通过：${result.checks.length} 项检查 · ${warns} 项告警（不阻断生成）`, 'warn')
      } else {
        toast.show(`校验通过：${result.checks.length} 项检查全部通过`, 'ok')
      }
      onChanged(['datasets', 'stats'])
    } catch (err) {
      setValidateError(errorMessage(err))
      // 同一批次的旧"全部通过"不得继续挂在面板上冒充本次结论（换批次保留各自旧结果? 无归属则清）
      setValidation((prev) => (prev && prev.datasetId === datasetId ? null : prev))
      toast.show(errorMessage(err), 'error')
    } finally {
      setValidatingId(null)
    }
  }

  /** 校验全部（多文件上传后）：逐个校验，面板显示最后一个结果，toast 汇总通过情况 */
  const [validatingAll, setValidatingAll] = useState(false)
  const validateAll = async () => {
    setValidatingAll(true)
    try {
      let pass = 0
      let fail = 0
      // 【§387】「校验未通过」与「请求本身就是失败」**必须分开计数**：
      // 前者要用户去改数据，后者是网络/服务异常、重试即可。此前两者都并进 `fail`，
      // toast 只说「未通过 1」⇒ 用户可能对着好数据改半天，最后发现只是网络断了。
      let errs = 0
      let firstErr = ''
      for (const id of lastUploadIds) {
        try {
          const result = await api.validateDataset(id, templateId)
          setValidation(result)
          if (result.ok) pass += 1
          else fail += 1
        } catch (e) {
          errs += 1
          if (!firstErr) firstErr = errorMessage(e)
        }
      }
      setStep(2)
      let msg = `已校验 ${lastUploadIds.length} 个批次：通过 ${pass}`
      if (fail) msg += ` · 未通过 ${fail}`
      if (errs) msg += ` · 请求失败 ${errs}（${firstErr}）—— 可重试`
      toast.show(msg, fail || errs ? 'warn' : 'ok')
      onChanged()
    } finally {
      setValidatingAll(false)
    }
  }

  /** 删除批次（#2：失败/传错的批次不该永远挂在列表里）。
   *
   * 【W2-2】不再是"点了就抹掉"：后端先排程 5 秒，窗口内 toast 上有「撤销」。
   * 单条也走同一个延迟通道 —— 删除类操作的可恢复性不该取决于删了几条。
   */
  const [pendingDelete, setPendingDelete] = useState<Dataset | null>(null)
  const [batchDeleteOpen, setBatchDeleteOpen] = useState(false)
  const [deleting, setDeleting] = useState(false)
  const undoTimers = useRef<Map<string, number>>(new Map())

  /* ---------- 【W2-2】多选 + 删除撤销窗口 ----------
     删除受理后界面**乐观隐藏**选中的行（即时反馈），窗口结束后再与服务端对账；
     撤销成功则把行放回来。窗口本身在后端（见 app/undo.py），刷新页面不会让
     删除提前发生，也不会让撤销窗口"消失得比提示条更早"。 */
  const [selectMode, setSelectMode] = useState(false)
  const [selectedIds, setSelectedIds] = useState<string[]>([])
  const [hiddenIds, setHiddenIds] = useState<string[]>([])

  // 卸载时清掉对账定时器：它们会 setState / 触发 reload，组件已不在就没有意义。
  useEffect(() => () => {
    for (const h of undoTimers.current.values()) window.clearTimeout(h)
    undoTimers.current.clear()
  }, [])

  // 列表变化时修剪失效选择：删除/重扫后不能让"已选 3 项"里混着已不存在的 id。
  useEffect(() => {
    const alive = new Set(datasets.map((d) => d.id))
    setSelectedIds((prev) => prev.filter((id) => alive.has(id)))
    setHiddenIds((prev) => prev.filter((id) => alive.has(id)))
  }, [datasets])

  /** 撤销：取消后端排程；窗口已过（410）则如实刷新，绝不假装恢复成功。 */
  const undoDelete = async (token: string, ids: string[]) => {
    const handle = undoTimers.current.get(token)
    if (handle !== undefined) {
      window.clearTimeout(handle)
      undoTimers.current.delete(token)
    }
    try {
      await api.cancelBatchDelete(token)
      setHiddenIds((prev) => prev.filter((id) => !ids.includes(id)))
      toast.show(`已撤销删除：${ids.length} 个批次已恢复`, 'ok')
    } catch (err) {
      toast.show(`撤销失败：${errorMessage(err)}`, 'warn')
      setHiddenIds((prev) => prev.filter((id) => !ids.includes(id)))
      onChanged()
    }
  }

  /** 排程删除（单条与批量共用）：受理后立刻隐藏，并用 5 秒 toast 提供撤销。 */
  const scheduleDelete = async (items: Dataset[]) => {
    if (!items.length) return
    setDeleting(true)
    try {
      const res = await api.batchDeleteDatasets(items.map((d) => d.id), UNDO_DELAY_MS)
      const ids = res.ids
      setHiddenIds((prev) => Array.from(new Set([...prev, ...ids])))
      setSelectedIds((prev) => prev.filter((id) => !ids.includes(id)))
      setPendingDelete(null)
      setBatchDeleteOpen(false)
      const skipped = res.skipped?.length ?? 0
      toast.show(
        `已删除 ${ids.length} 个批次${skipped ? `（${skipped} 个不存在，已跳过）` : ''}`
        + ` · ${UNDO_DELAY_MS / 1000} 秒内可撤销`,
        'ok',
        {
          durationMs: UNDO_DELAY_MS,
          action: { label: '撤销', onClick: () => void undoDelete(res.token, ids) },
        },
      )
      // 窗口结束后与服务端对账：此时记录才真正消失，重新拉列表把计数/选择都归位。
      const handle = window.setTimeout(() => {
        undoTimers.current.delete(res.token)
        setHiddenIds((prev) => prev.filter((id) => !ids.includes(id)))
        onChanged()
      }, UNDO_DELAY_MS + 400)
      undoTimers.current.set(res.token, handle)
    } catch (err) {
      toast.show(`删除失败：${errorMessage(err)}`, 'error')
    } finally {
      setDeleting(false)
    }
  }

  const doDelete = async () => {
    if (pendingDelete) await scheduleDelete([pendingDelete])
  }

  /** #6 首用引导：无模板时给出显性的"把模板放哪 + 怎么继续"，而不是藏在下拉小字里 */
  const [openingTplDir, setOpeningTplDir] = useState(false)
  const openTemplateDir = async () => {
    setOpeningTplDir(true)
    try {
      const r = await api.openFolder('templateDir')
      toast.show(`已打开模板目录：${r.opened}`, 'ok')
    } catch (err) {
      toast.show(errorMessage(err), 'error')
    } finally {
      setOpeningTplDir(false)
    }
  }

  /** P0-1：没有数据也能分钟级跑通——一键生成合成示例数据（模拟现场格式，含超限样本） */
  const [seeding, setSeeding] = useState(false)
  const seedSample = async () => {
    setSeeding(true)
    try {
      const ds = await api.createSampleDataset()
      toast.show(`已生成示例数据「${ds.name}」：${ds.points} 条记录 · ${ds.overLimit} 条超限`, 'ok')
      // 与真实上传同一口径：记录"最近一次拿到的新批次"，向导据此自动选中并前进。
      setLastUploadIds([ds.id])
      onChanged()
      await runValidate(ds.id)
    } catch (err) {
      toast.show(`生成失败：${errorMessage(err)}`, 'error')
    } finally {
      setSeeding(false)
    }
  }

  /** P0-3 批次检索：长期使用批次过百后，查找不应靠肉眼滚动 */
  const [query, setQuery] = useState('')
  const [statusFilter, setStatusFilter] = useState<'all' | 'pending' | 'validated' | 'failed'>('all')
  const [page, setPage] = useState(0)
  const [pageSize, setPageSize] = useState(50)
  const filteredRows = useMemo(() => {
    const q = query.trim().toLowerCase()
    return rows.filter((d) => {
      if (statusFilter !== 'all' && d.status !== statusFilter) return false
      if (q && !d.name.toLowerCase().includes(q)) return false
      return true
    })
  }, [rows, query, statusFilter])

  /* ---------- 【W2-2】多选派生状态 ----------
     隐藏集合只影响"列表里看不看得见"：数据仍以 datasets 为准，
     窗口结束/撤销后由服务端重拉归位。 */
  const visibleRows = useMemo(
    () => filteredRows.filter((d) => !hiddenIds.includes(d.id)),
    [filteredRows, hiddenIds],
  )
  const pageCount = Math.max(1, Math.ceil(visibleRows.length / pageSize))
  const safePage = Math.min(page, pageCount - 1)
  const pagedRows = visibleRows.slice(safePage * pageSize, (safePage + 1) * pageSize)
  const listRef = useStagger<HTMLDivElement>([pagedRows.map((r) => `${r.id}:${r.status}`).join(','), loading])
  useEffect(() => { setPage(0) }, [query, statusFilter])
  useEffect(() => { if (page !== safePage) setPage(safePage) }, [page, safePage])
  const selectedRows = useMemo(
    () => rows.filter((d) => selectedIds.includes(d.id)),
    [rows, selectedIds],
  )
  const selectedValidated = selectedRows.filter((d) => d.status === 'validated')
  const allSelected = visibleRows.length > 0 && visibleRows.every((d) => selectedIds.includes(d.id))
  const visibleCount = Math.max(
    0, datasets.length - rows.filter((d) => hiddenIds.includes(d.id)).length)
  const toggleSelect = (id: string) => setSelectedIds((prev) => (
    prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]
  ))
  const toggleSelectAll = () => setSelectedIds(allSelected ? [] : visibleRows.map((d) => d.id))
  const exitSelectMode = () => { setSelectMode(false); setSelectedIds([]) }
  const batchGenerate = () => {
    if (!onGenerateMany || !selectedValidated.length) return
    if (selectedValidated.length < selectedRows.length) {
      toast.show(`已跳过 ${selectedRows.length - selectedValidated.length} 个未校验批次；请先校验再生成`,
        'warn')
    }
    onGenerateMany(selectedValidated, templateId)
    setSelectedIds([])
  }

  const ledgerCount = data.settings?.pointLedger?.length ?? 0
  const thresholdMm = data.settings?.validationRules?.thresholdMm ?? 30

  /** P1-5 列映射：现场列名不一致时的自救通道（不再要求回改源文件） */
  const [mappingDs, setMappingDs] = useState<Dataset | null>(null)
  // 语义列键集合由单源派生（此前手写 { date, point, value } 字面量）
  const [mapping, setMapping] = useState<Record<SemanticField, string>>(() => emptySemanticMap())
  const [remapping, setRemapping] = useState(false)
  const openMapping = (d: Dataset) => {
    const saved = d.columnMap ?? {}
    const suggest = d.suggestedMap ?? {}
    // 优先级：已保存的 columnMap 压过 suggestedMap（现场确认过的映射更权威）
    const next = {} as Record<SemanticField, string>
    for (const k of SEMANTIC_FIELDS) next[k] = saved[k] ?? suggest[k] ?? ''
    setMapping(next)
    setMappingDs(d)
  }
  const doRemap = async () => {
    const d = mappingDs
    if (!d) return
    setRemapping(true)
    try {
      const r = await api.remapDataset(d.id, mapping)
      setMappingDs(null)
      const out = r.dataset
      toast.show(`已按映射重新解析：${out.points} 条记录 · ${out.missingColumns} 列缺失 · ${out.overLimit} 条超限，请重新校验`, 'ok')
      onChanged()
    } catch (err) {
      toast.show(`重新解析失败：${errorMessage(err)}`, 'error')
    } finally {
      setRemapping(false)
    }
  }

  return (
    <div className="flex flex-col gap-6 md:gap-8">
      <input
        ref={fileRef}
        type="file"
        multiple
        accept=".xlsm,.xlsx"
        className="hidden"
        onChange={(e) => {
          const files = e.target.files
          if (files && files.length) void handleFiles(files)
          e.target.value = ''   // 允许重复选同一个文件
        }}
      />

      {/* 【§335 信息架构】原 header 挤了两个层次各两层：左侧「Eyebrow → h1 → 副标题」
          三层文字，右侧「模式切换 → 步骤条」两层控件上下叠，且 `lg:items-end` 把右侧
          底对齐到副标题底部 ⇒ 四个层级压在同一块高度里，读起来不知道先看哪。
          现拆成两段：
            · header 只回答「这是什么页」（标签 / 标题 / 副标题）；
            · 紧跟一条工具条回答「怎么用」（左：模式切换；右：进度指示）。
          进度指示放在工具条里而不是标题旁，是因为它描述的是**下面的流程**，
          贴在内容上方比挂在标题右侧更符合阅读顺序。 */}
      <PageHeader
        eyebrow="数据 · 自动校验 · 阈值预警 · 一键生成"
        title="导入原始监测数据"
        description="选择 .xlsm / .xlsx 文件（旧版 .xls 请先另存为 .xlsx），工具会核对测点与超限情况，再生成报表。"
      />

      {/* 工具条：模式是「怎么用这页」，进度是「走到哪一步」—— 同一行里左模式右进度。 */}
      <div className="mt-1 flex flex-col gap-3 border-b border-linesoft pb-4 md:flex-row md:items-center md:justify-between">
        <Segmented<'free' | 'wizard'>
          ariaLabel="导入模式"
          value={mode}
          onChange={setMode}
          options={[
            { value: 'free', label: '自由填写' },
            { value: 'wizard', label: '按步骤' },
          ]}
        />
        {mode === 'free' ? <Stepper steps={STEPS} current={step} /> : null}
      </div>

      {mode === 'wizard' ? (
        <ImportWizard
          datasets={datasets}
          templates={templates}
          dailyTemplates={dailyTemplates}
          dailyErr={dailyErr}
          engineMode={engine?.mode}
          templateId={templateId}
          onTemplateId={setTemplateId}
          runParams={runParams}
          onSaveParams={save}
          validation={validation}
          validatingId={validatingId}
          uploading={uploading}
          uploadNotes={uploadNotes}
          uploadError={uploadError}
          validateError={validateError}
          lastUploadIds={lastUploadIds}
          seeding={seeding}
          openingTplDir={openingTplDir}
          onPickFiles={onPickFiles}
          onFiles={(files) => { if (files.length) void handleFiles(files) }}
          onValidate={(id) => void runValidate(id)}
          onSeedSample={() => void seedSample()}
          onOpenTemplateDir={() => void openTemplateDir()}
          onRescan={() => { onChanged(); refreshDailyTemplates() }}
          onGenerate={onGenerate}
          onNavigate={onNavigate}
        />
      ) : (
        <>

      {/* —— #6 首用引导：无模板是新手的第一道坎，显性给出"放哪 + 怎么继续" —— */}
      {!templates.length ? (
        <Card className="card-flat">
          <StateBlock
            tone="empty"
            title="第 1 步：放入报表模板（汇总表 .xlsm）"
            detail="把你的汇总表文件放进模板扫描目录（程序所在目录、或其 data / archive 子目录），放好后点「重新扫描」，它就会出现在下方「汇总表配置与报表生成参数」的下拉框里。"
            action={
              <div className="flex flex-wrap justify-center gap-3">
                <Button variant="primary" disabled={openingTplDir} onClick={() => void openTemplateDir()}>
                  {openingTplDir ? '正在打开…' : '打开模板目录'}
                </Button>
                <Button onClick={() => { onChanged(); refreshDailyTemplates() }}>我已放入，重新扫描</Button>
              </div>
            }
          />
        </Card>
      ) : null}

      {/* 配置卡已抽为独立组件（G9 收尾，见 components/ConfigPanel.tsx）。
          defaultOpen 保留原语义：没手动点过时，「有批次了就自动收起」。 */}
      <ConfigPanel
        defaultOpen={datasets.length === 0}
        templates={templates}
        excluded={data.templatesExcluded}
        templateId={templateId}
        onTemplateId={setTemplateId}
        dailyTemplates={dailyTemplates}
        dailyErr={dailyErr}
        runParams={runParams}
        onSave={save}
        thresholdMm={thresholdMm}
        needTemplate={needTemplate}
        onChanged={onChanged}
      />

      {/* 2026-10-04 R1 修复 F5：补上真实拖放（此前文案承诺拖拽但无处理逻辑） */}
      <Dropzone disabled={uploading} onPick={onPickFiles} onFiles={(files) => { if (files.length) void handleFiles(files) }} />

      {uploading ? (
        <Card className="card-flat">
          <StateBlock tone="loading" title="正在上传并解析文件…" detail="正在读取文件并核对测点；大文件（几万行）解析约需数秒到数十秒，请勿关闭页面" />
        </Card>
      ) : null}

      {uploadNotes.length ? (
        <Card className="card-flat">
          <SectionHead
            title="解析结果"
            extra={<span className="t-body">来自文件本身，非估算</span>}
            action={lastUploadIds.length > 1 ? (
              <Button disabled={validatingAll} onClick={() => void validateAll()}>
                {validatingAll ? '正在校验…' : `校验全部（${lastUploadIds.length} 个）`}
              </Button>
            ) : null}
          />
          <div className="scroll-area max-h-[200px] overflow-y-auto rounded-2 bg-surface2 p-3 font-mono t-xs leading-[1.9] text-muted">
            {uploadNotes.map((n, i) => (<div key={i}>{n}</div>))}
          </div>
        </Card>
      ) : null}

      {validation ? <ValidationPanel result={validation} onOpenDataset={() => onNavigate('home')} /> : null}

      <section>
        <SectionHead
          title="数据批次"
          extra={<span className="t-body">{visibleCount} 个文件 · 共 {fmtSize(datasets.reduce((s, d) => s + d.sizeMb, 0))}</span>}
          action={rows.length ? (
            <div className="ml-auto flex flex-wrap items-center gap-2">
              {selectMode ? (
                <>
                  <span className="t-body">已选 <b>{selectedRows.length}</b> 项</span>
                  <Button onClick={toggleSelectAll}>{allSelected ? '取消全选' : '全选'}</Button>
                  {onGenerateMany ? (
                    <Button
                      variant="primary"
                      disabled={!selectedValidated.length}
                      title={selectedValidated.length
                        ? '把选中的已校验批次逐个提交为报表任务'
                        : '选中的批次里没有已校验项；请先校验再生成'}
                      onClick={batchGenerate}
                    >
                      批量生成报表（{selectedValidated.length}）
                    </Button>
                  ) : null}
                  <Button
                    variant="danger"
                    disabled={!selectedRows.length || deleting}
                    onClick={() => setBatchDeleteOpen(true)}
                  >
                    批量删除{selectedRows.length ? `（${selectedRows.length}）` : ''}
                  </Button>
                  <Button variant="ghost" onClick={exitSelectMode}>退出多选</Button>
                </>
              ) : (
                <Button onClick={() => setSelectMode(true)}>多选</Button>
              )}
            </div>
          ) : null}
        />
        <Card className="card-flat">
          {loading && !datasets.length ? <RowSkeleton rows={3} /> : null}
          {/* 【2026-09-18 审查修正】空态这里原先也叫「选择文件」，与上方上传区的按钮
              同文案同动作、相距约 300px —— 用户会怀疑"这两个是不是不一样"。
              空态 CTA 改用能自述用途的说法，说明文案也不再指向那个同名按钮。
              （注：注释必须放在三元表达式**之外** —— 放进分支位置会变成两个子节点，是语法错误。） */}
          {!loading && !datasets.length ? (
            <StateBlock tone="empty" title="还没有数据批次"
              detail="把 .xlsm / .xlsx 拖到上面的上传区直接选文件；手头没有数据也可以先生成一份合成示例，分钟级跑通全流程。"
              action={
                <div className="flex flex-wrap justify-center gap-3">
                  <Button variant="primary" onClick={onPickFiles}>上传监测数据</Button>
                  <Button disabled={seeding} onClick={() => void seedSample()}>
                    {seeding ? '正在生成…' : '生成示例数据（演练）'}
                  </Button>
                </div>
              } />
          ) : null}
          {/* P0-3 批次检索：批次过百后查找不应靠肉眼滚动 */}
          {datasets.length >= 8 ? (
            <div className="mb-3 flex flex-wrap items-center gap-3">
              <input
                type="search"
                placeholder="按文件名搜索…"
                aria-label="搜索数据批次"
                className="field w-full sm:w-[260px]"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
              />
              {/* 2026-10-17：选项由状态单源派生。原实现在此手写一份
                  `{ value: 'pending', label: '待校验' }` —— 那是**第三份**状态真源
                  （另两份是后端的 CSV 标签表与本侧 constants/status.ts），
                  后端新增状态时它不会跟着变，界面会静默漏掉一个筛选项。 */}
              <Segmented<'all' | DatasetStatus>
                ariaLabel="按状态筛选"
                value={statusFilter}
                onChange={setStatusFilter}
                options={[
                  { value: 'all', label: `全部 ${datasets.length}` },
                  ...DATASET_STATUSES.map((s) => ({ value: s, label: DATASET_STATUS_LABELS[s] })),
                ]}
              />
            </div>
          ) : null}
          {!loading && datasets.length && !filteredRows.length ? (
            <StateBlock tone="empty" title="没有匹配的批次"
              detail="换个关键词，或把状态筛选切回「全部」。"
              action={<Button onClick={() => { setQuery(''); setStatusFilter('all') }}>清除筛选</Button>} />
          ) : null}
          <div ref={listRef} className="flex flex-col">
            {pagedRows.map((d) => (
              <BatchRow
                key={d.id}
                d={d}
                busy={validatingId === d.id}
                projects={projects}
                templateId={templateId}
                deleting={deleting}
                selectable={selectMode}
                selected={selectedIds.includes(d.id)}
                onToggleSelect={toggleSelect}
                onValidate={runValidate}
                onGenerate={handleGenerate}
                generating={generatingIds.includes(d.id)}
                onMap={openMapping}
                onDelete={setPendingDelete}
              />
            ))}
          </div>
          <Pagination
            page={safePage}
            pages={pageCount}
            total={visibleRows.length}
            pageSize={pageSize}
            onPageChange={setPage}
            onPageSizeChange={(size) => { setPageSize(size); setPage(0) }}
          />
        </Card>
      </section>

      {/* P1-5 列映射对话框（已抽为独立组件，见 components/ColumnMapDialog.tsx） */}
      <ColumnMapDialog
        ds={mappingDs}
        mapping={mapping}
        setMapping={setMapping}
        busy={remapping}
        onClose={() => { if (!remapping) setMappingDs(null) }}
        onConfirm={() => void doRemap()}
      />

      <ConfirmDialog
        open={pendingDelete !== null}
        title="删除这个数据批次？"
        confirmLabel="删除"
        busy={deleting}
        onCancel={() => { if (!deleting) setPendingDelete(null) }}
        onConfirm={() => void doDelete()}
      >
        <p className="m-0 text-sm">
          将删除批次 <b>{pendingDelete?.name}</b>（{pendingDelete?.points} 条记录）
          及其上传文件。
        </p>
        <p className="mt-2 mb-0 t-caption">
          已生成的报表任务与交付台账是历史事实，不会随之删除。
          删除会在 5 秒后执行，期间可在底部提示条点「撤销」；窗口结束后不可恢复。
        </p>
      </ConfirmDialog>

      {/* 【W2-2】批量删除：确认 + 5 秒撤销窗口。计数取的是**选中项**，不是列表总数。 */}
      <ConfirmDialog
        open={batchDeleteOpen}
        title={`删除选中的 ${selectedRows.length} 个数据批次？`}
        confirmLabel={`删除 ${selectedRows.length} 个批次`}
        busy={deleting}
        onCancel={() => { if (!deleting) setBatchDeleteOpen(false) }}
        onConfirm={() => void scheduleDelete(selectedRows)}
      >
        <p className="m-0 text-sm">
          将删除选中的 <b>{selectedRows.length}</b> 个批次及其上传文件；
          已生成的报表任务与交付台账是历史事实，不会随之删除。
        </p>
        <p className="mt-2 mb-0 t-caption">
          删除会在 5 秒后执行，期间可在底部提示条点「撤销」整批恢复；窗口结束后不可恢复。
        </p>
      </ConfirmDialog>

      <section className="deferred-section">
        <SectionHead title="数据校验规则" action={<span className="t-body">阈值可在「设置」页调整</span>} />
        <div ref={ruleRef} className="grid gap-4 md:grid-cols-3">
          <RuleCard title="必填列完整性" chip="已启用" chipTone="ok"
            desc="日期、测点编号、本次累计值三列不得为空；缺列的文件会被判为「校验未通过」。" />
          {/* P0-2 后两张卡的 chip/desc 反映真实设置：台账从 settings.pointLedger，
              阈值从 settings.validationRules.thresholdMm —— 硬编码会在客户改了设置后说谎
              （2026-09-25 目视审查：种了 3 点台账/阈值 25.5 后卡片仍写"未建模/30 mm"） */}
          <RuleCard title="测点白名单匹配"
            chip={ledgerCount ? `已登记 ${ledgerCount} 点` : '台账未导入'} chipTone={ledgerCount ? 'ok' : 'warn'}
            desc={ledgerCount
              ? `解析批次时读取「测点编号」列并与台账比对（${ledgerCount} 点）；未登记的判「校验未通过」。`
              : "尚未导入测点台账——可在「设置」页导入；导入后本项真实比对，未导入时不判差。"} />
          <RuleCard title="累计位移阈值" chip={`阈值 ${thresholdMm} mm`} chipTone="ok"
            desc="解析累计值列，|值| ≥ 阈值记为超限提醒（不阻断生成）；可在「设置」页调整。" />
        </div>
      </section>

      {/* 2026-09-18 排版精简：落盘路径属实现细节，收进角标 */}
      <p className="m-0 flex items-center gap-2 t-xs text-muted2">
        <Icons.refresh className="w-3.5 h-3.5" />
        解析结果可直接用于生成报表
        <Hint label="上传的文件存在哪">
          保存在 web/backend/.data/uploads，解析结果落在数据批次记录中。
        </Hint>
      </p>
        </>
      )}
    </div>
  )
}
