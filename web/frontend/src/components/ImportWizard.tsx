/**
 * 导入页「按步骤」向导（W2-1 §4.5）。
 *
 * 与自由形态的关系：**不是替代，是并列的第二条主线**。自由形态（上传区 + 批次列表
 * + 配置卡）保持不变，向导只是把同一条链路（上传 → 校验 → 选模板 → 运行参数 → 生成）
 * 按步拆开，每步只露出当下要做的决定。切换由 `pages/ImportData` 的模式开关完成。
 *
 * 设计红线：
 *   · **不另造一套校验/生成逻辑** —— 上传、校验、示例数据、生成全部回调父页面既有
 *     处理函数（同一套 toast / 同一条 `createFrom`），向导只负责编排与就地提示；
 *   · **每步的「下一步」都有显式门槛**，门槛原因就地写在按钮旁，不靠点下去才弹错；
 *   · 校验未通过（或后端判未通过却无可指认失败项）**不放行** —— 与自由形态的
 *     判据顺序（失败项数优先，ok 兜底）同源，见 `pages/ImportData::runValidate`；
 *   · 失败原因（上传 / 校验）除 toast 外**在步内也显示**：toast 会消失，用户回头
 *     看这一步时不能只剩一个空面板。
 */
import { useEffect, useMemo, useRef, useState } from 'react'
import { Button, Card, Chip, SectionHead, StateBlock } from './ui'
import { Dropzone, Stepper, ValidationPanel } from './blocks'
import { RunParamsFields } from './RunParamsFields'
import { datasetStatus, fmtSize } from '../lib/format'
import type { Dataset, RunParams, TemplateItem, ValidationResult } from '../types'

const WIZARD_STEPS = ['上传数据', '预览校验', '选模板', '运行参数', '生成报表']
const SELECT_CLS = 'field-sm'

interface Props {
  datasets: Dataset[]
  templates: TemplateItem[]
  dailyTemplates: TemplateItem[]
  dailyErr: string | null
  /** `'com'` = 真实 WPS；其余按沙箱处理（沙箱可跳过模板） */
  engineMode?: string
  templateId: string
  onTemplateId: (id: string) => void
  runParams: RunParams
  onSaveParams: (patch: Partial<RunParams>) => void
  validation: ValidationResult | null
  validatingId: string | null
  uploading: boolean
  uploadNotes: string[]
  uploadError: string | null
  validateError: string | null
  /** 最近一次上传成功的批次 id（父页面在完成上传后写入） */
  lastUploadIds: string[]
  seeding: boolean
  openingTplDir: boolean
  onPickFiles: () => void
  onFiles: (files: FileList) => void
  onValidate: (id: string) => void
  onSeedSample: () => void
  onOpenTemplateDir: () => void
  onRescan: () => void
  onGenerate: (dataset: Dataset, templateId: string) => void | Promise<void>
  onNavigate: (route: string) => void
}

export function ImportWizard(props: Props) {
  const {
    datasets, templates, dailyTemplates, dailyErr, engineMode, templateId, onTemplateId,
    runParams, onSaveParams, validation, validatingId, uploading, uploadNotes,
    uploadError, validateError, lastUploadIds, seeding, openingTplDir,
    onPickFiles, onFiles, onValidate, onSeedSample, onOpenTemplateDir, onRescan,
    onGenerate, onNavigate,
  } = props

  const [step, setStep] = useState(0)
  const [selectedId, setSelectedId] = useState('')
  const [generating, setGenerating] = useState(false)
  const comMode = engineMode === 'com'

  const rows = useMemo(
    () => [...datasets].sort((a, b) => (a.createdAt < b.createdAt ? 1 : -1)),
    [datasets],
  )

  // 当前选择失效（被删 / 还没选）时回落到最近一个批次。
  useEffect(() => {
    if (selectedId && datasets.some((d) => d.id === selectedId)) return
    const next = rows[0]?.id ?? ''
    if (next !== selectedId) setSelectedId(next)
  }, [datasets, rows, selectedId])

  // 上传成功后自动选中新批次并进入「预览校验」：用户刚传完文件，下一个动作
  // 只可能是校验，不该让他再回第一步手动挑一次。
  const uploadKeyRef = useRef('')
  useEffect(() => {
    const key = lastUploadIds.join(',')
    if (!key || key === uploadKeyRef.current) return
    uploadKeyRef.current = key
    setSelectedId(lastUploadIds[0])
    setStep(1)
  }, [lastUploadIds])

  const selected = datasets.find((d) => d.id === selectedId) ?? null
  // 校验结果必须**属于当前选中的批次**：换批次后旧结果不能冒充新批次的结论。
  const currentValidation = validation && validation.datasetId === selectedId ? validation : null
  const failCount = currentValidation
    ? currentValidation.checks.filter((c) => c.status === 'fail').length
    : 0
  // 与自由形态同一判据顺序：失败项数优先，ok 只兜底（数据不一致要显式拦下）。
  const validationBlocked = currentValidation
    ? failCount > 0 || (!currentValidation.ok && failCount === 0)
    : false
  const validating = validatingId !== null && validatingId === selectedId
  const noTemplateInCom = comMode && (!templates.length || !templateId)
  const dailySelected = dailyTemplates.find((t) => t.path === runParams.dailyPath)
  const templateSelected = templates.find((t) => t.id === templateId)

  const canNext = (() => {
    if (step === 0) return Boolean(selected)
    if (step === 1) return Boolean(currentValidation) && !validationBlocked && !validating
    if (step === 2) return !noTemplateInCom
    return true
  })()

  /** 下一步被卡住时，就地说清为什么（与按钮同屏，不靠 toast）。 */
  const blockHint = (() => {
    if (step === 0 && !selected) return '先上传或选择一个数据批次'
    if (step === 1 && !currentValidation) return '先完成这一步的校验'
    if (step === 1 && validating) return '正在校验…'
    if (step === 1 && validationBlocked) {
      return failCount > 0
        ? `校验未通过：${failCount} 项失败，请处理后重新校验`
        : '后端判定未通过但没有具体失败项，请检查数据一致性'
    }
    if (step === 2 && noTemplateInCom) return '真实 WPS 模式必须选择汇总表；沙箱模式可跳过'
    return null
  })()

  return (
    <Card className="card-flat">
      <SectionHead
        title="按步骤完成一次生成"
        extra={<span className="t-body">第 {step + 1} / {WIZARD_STEPS.length} 步 · {WIZARD_STEPS[step]}</span>}
      />
      <Stepper steps={WIZARD_STEPS} current={step} />

      <div className="mt-6 flex flex-col gap-4">
        {/* —— ① 上传数据 —— */}
        {step === 0 ? (
          <>
            <Dropzone disabled={uploading} onPick={onPickFiles} onFiles={(files) => { if (files.length) onFiles(files) }} />
            {uploading ? (
              <StateBlock tone="loading" title="正在上传并解析文件…"
                detail="正在读取文件并核对测点；大文件（几万行）解析约需数秒到数十秒，请勿关闭页面" />
            ) : null}
            {uploadError ? (
              <p className="m-0 t-xs text-danger">上传失败：{uploadError}</p>
            ) : null}
            <div className="flex flex-col gap-1.5">
              <label className="t-title" htmlFor="wizard-dataset">或选择一个已有数据批次</label>
              <select
                id="wizard-dataset"
                className={SELECT_CLS}
                value={selectedId}
                onChange={(e) => setSelectedId(e.target.value)}
              >
                <option value="">（未选择）</option>
                {rows.map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.name} · {d.points} 条记录 · {datasetStatus(d.status).label}
                  </option>
                ))}
              </select>
              <span className="t-caption">
                手头没有数据？可以先生成一份合成示例（模拟现场格式，含超限样本）。
              </span>
              <div>
                <Button disabled={seeding} onClick={onSeedSample}>
                  {seeding ? '正在生成…' : '生成示例数据（演练）'}
                </Button>
              </div>
            </div>
          </>
        ) : null}

        {/* —— ② 预览校验 —— */}
        {step === 1 ? (
          <>
            {selected ? (
              <div className="flex flex-wrap items-center gap-2 t-body">
                <span>当前批次</span>
                <b className="text-ink">{selected.name}</b>
                <Chip tone={selected.status === 'validated' ? 'ok' : selected.status === 'failed' ? 'bad' : 'warn'}>
                  {datasetStatus(selected.status).label}
                </Chip>
                <span className="text-muted">· {selected.points} 条记录 · {fmtSize(selected.sizeMb)}</span>
              </div>
            ) : null}
            {uploadNotes.length ? (
              <div className="scroll-area max-h-[180px] overflow-y-auto rounded-2 bg-surface2 p-3 font-mono t-xs leading-[1.9] text-muted">
                {uploadNotes.map((n, i) => (<div key={i}>{n}</div>))}
              </div>
            ) : null}
            {validateError ? (
              <p className="m-0 t-xs text-danger">校验失败：{validateError}</p>
            ) : null}
            {!currentValidation ? (
              <StateBlock
                tone="empty"
                title="这个批次还没有校验结果"
                detail={validating ? '正在校验…' : '校验会检查必填列、测点台账与累计位移阈值，几秒内完成。'}
                action={
                  <Button variant="primary" disabled={!selected || validating}
                    onClick={() => { if (selected) onValidate(selected.id) }}>
                    {validating ? '正在校验…' : '开始校验'}
                  </Button>
                }
              />
            ) : (
              <>
                <ValidationPanel result={currentValidation} onOpenDataset={() => onNavigate('home')} />
                <div className="flex flex-wrap items-center gap-3">
                  <Button disabled={validating} onClick={() => onValidate(currentValidation.datasetId)}>
                    {validating ? '正在校验…' : '重新校验'}
                  </Button>
                  {validationBlocked ? (
                    <span className="t-xs text-danger">{blockHint}</span>
                  ) : (
                    <span className="t-xs text-ok">校验结论可用于继续生成。</span>
                  )}
                </div>
              </>
            )}
          </>
        ) : null}

        {/* —— ③ 选模板 —— */}
        {step === 2 ? (
          <>
            {!templates.length ? (
              <StateBlock
                tone="empty"
                title="还没有可用的汇总表模板"
                detail={comMode
                  ? '真实 WPS 模式必须有汇总表才能生成：把 .xlsm 放进模板扫描目录，然后重新扫描。'
                  : '沙箱模拟模式可以跳过模板；要跑真实报表，把汇总表放进模板扫描目录后重新扫描。'}
                action={
                  <div className="flex flex-wrap justify-center gap-3">
                    <Button variant="primary" disabled={openingTplDir} onClick={onOpenTemplateDir}>
                      {openingTplDir ? '正在打开…' : '打开模板目录'}
                    </Button>
                    <Button onClick={onRescan}>我已放入，重新扫描</Button>
                  </div>
                }
              />
            ) : (
              <div className="grid gap-4 md:grid-cols-2">
                <div className="flex flex-col gap-1.5">
                  <label className="t-title" htmlFor="wizard-tpl">报表模板（汇总表）</label>
                  <select
                    id="wizard-tpl"
                    className={SELECT_CLS}
                    value={templateId}
                    onChange={(e) => onTemplateId(e.target.value)}
                  >
                    <option value="">（未选择）</option>
                    {templates.map((t) => (
                      <option key={t.id} value={t.id}>{t.name} · {fmtSize(t.size / 1024 / 1024)}</option>
                    ))}
                  </select>
                  <span className="t-caption">
                    共扫到 {templates.length} 个模板 · 更新于 {templates[0].updatedAt.slice(0, 16).replace('T', ' ')}
                  </span>
                  {noTemplateInCom ? (
                    <span className="t-xs text-warn">当前为真实 WPS 模式，未选模板时无法创建生成任务。</span>
                  ) : null}
                </div>
                <div className="flex flex-col gap-1.5">
                  <label className="t-title" htmlFor="wizard-daily">日报表（可选）</label>
                  <select
                    id="wizard-daily"
                    className={SELECT_CLS}
                    value={runParams.dailyPath ?? ''}
                    onChange={(e) => onSaveParams({ dailyPath: e.target.value || null })}
                  >
                    <option value="">不使用日报表（仅处理汇总表）</option>
                    {dailyTemplates.map((t) => (
                      <option key={t.id} value={t.path}>{t.name}</option>
                    ))}
                  </select>
                  <span className={`t-xs ${dailyErr ? 'text-warn' : 'text-muted'}`}>
                    {dailyErr
                      ? `日报表列表拉取失败：${dailyErr}`
                      : runParams.dailyPath
                        ? '已选定：运行时会刷新它指向汇总表的外部链接并保存。'
                        : dailyTemplates.length
                          ? '不选日报表时：无法进入逐轮模式，也无法导出 PDF。'
                          : '未扫到日报表（文件名含「日报表/日报」，或含指向汇总表的外部链接）。'}
                  </span>
                </div>
              </div>
            )}
            <p className="m-0 t-caption">
              需要调整模板级设置（期数 / 工作表开关 / 随机参数）？切回「自由填写」模式，
              在配置卡里修改后再回来生成。
            </p>
          </>
        ) : null}

        {/* —— ④ 运行参数 —— */}
        {step === 3 ? (
          <RunParamsFields runParams={runParams} onSave={onSaveParams} />
        ) : null}

        {/* —— ⑤ 生成报表 —— */}
        {step === 4 ? (
          <>
            <div className="flex flex-col gap-2 rounded-2 bg-surface2 p-4">
              <div className="flex flex-wrap items-baseline gap-2">
                <span className="t-xs text-muted">数据批次</span>
                <b className="text-sm text-ink">{selected ? selected.name : '未选择'}</b>
                {selected ? <span className="t-xs text-muted">· {selected.points} 条记录</span> : null}
              </div>
              <div className="flex flex-wrap items-baseline gap-2">
                <span className="t-xs text-muted">汇总表</span>
                <b className="text-sm text-ink">{templateSelected ? templateSelected.name : '未选择（沙箱模拟可跳过）'}</b>
              </div>
              <div className="flex flex-wrap items-baseline gap-2">
                <span className="t-xs text-muted">日报表</span>
                <b className="text-sm text-ink">{dailySelected ? dailySelected.name : '不使用'}</b>
              </div>
              <div className="flex flex-wrap items-baseline gap-2">
                <span className="t-xs text-muted">运行方式</span>
                <b className="text-sm text-ink">
                  {runParams.rounds} 轮{runParams.exportPdf ? ' · 运行后导出 PDF' : ''}
                </b>
              </div>
            </div>
            {!selected ? (
              <p className="m-0 t-xs text-danger">还没有选择数据批次，无法生成。</p>
            ) : validationBlocked ? (
              <p className="m-0 t-xs text-danger">{blockHint}</p>
            ) : (
              <p className="m-0 t-xs text-muted">
                点击右下角「生成报表」后任务在后台执行；进度与结果在「报表任务」页实时可见。
              </p>
            )}
          </>
        ) : null}
      </div>

      <div className="mt-6 flex flex-wrap items-center justify-between gap-3 border-t border-line pt-4">
        <Button variant="quiet" disabled={step === 0} onClick={() => setStep((s) => Math.max(0, s - 1))}>
          上一步
        </Button>
        <div className="flex flex-wrap items-center gap-3">
          {blockHint ? <span className="t-xs text-warn">{blockHint}</span> : null}
          {step < WIZARD_STEPS.length - 1 ? (
            <Button variant="primary" disabled={!canNext} onClick={() => setStep((s) => s + 1)}>
              下一步
            </Button>
          ) : (
            <Button variant="primary"
              disabled={!selected || validationBlocked || noTemplateInCom || generating}
              onClick={() => {
                if (!selected || generating) return
                setGenerating(true)
                Promise.resolve(onGenerate(selected, templateId)).finally(() => setGenerating(false))
              }}>
              {generating ? '正在提交…' : '生成报表'}
            </Button>
          )}
        </div>
      </div>
    </Card>
  )
}
