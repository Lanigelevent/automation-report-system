import { useRef, useState } from 'react'
import { api } from '../lib/api'
import { errorMessage } from '../lib/errors'
import type { Dataset, ValidationResult } from '../types'

interface UploadOpts {
  activeProjectId: string | undefined
  templateId: string
  setStep: (n: number) => void
  toast: ReturnType<typeof import('../toast').useToast>
  onChanged: (scope?: import('../types').SharedDataKey[]) => void
}

/** 导入页的上传/校验/示例/模板目录动作（2026-12-31 自 ImportData.tsx 抽出，纯搬移）。 */
export function useImportUpload({ activeProjectId, templateId, setStep, toast, onChanged }: UploadOpts) {
  const [uploadError, setUploadError] = useState<string | null>(null)
  const [validateError, setValidateError] = useState<string | null>(null)
  const [uploading, setUploading] = useState(false)  // 2026-10-07 审查低#2 改名：原状态名与语义无关
  const [validation, setValidation] = useState<ValidationResult | null>(null)
  const [validatingId, setValidatingId] = useState<string | null>(null)
  // 「生成报表」在途集合：真实 WPS 模式下连点两下会发两次建任务请求（第二次 409），
  // 用户却以为排队成功。工作台侧早就有 busyId 防连点，导入页此前没有。
  const [uploadNotes, setUploadNotes] = useState<string[]>([])
  /** 最近一次上传成功的批次 id（供「校验全部」用） */
  const [lastUploadIds, setLastUploadIds] = useState<string[]>([])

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
      // 「校验未通过」与「请求本身就是失败」**必须分开计数**：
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


  return {
    uploadError, setUploadError, validateError, setValidateError, uploading, setUploading,
    validation, setValidation, validatingId, setValidatingId, uploadNotes, setUploadNotes,
    lastUploadIds, setLastUploadIds, validatingAll, handleFiles, runValidate, validateAll,
    openingTplDir, openTemplateDir, seeding, seedSample,
  }
}
