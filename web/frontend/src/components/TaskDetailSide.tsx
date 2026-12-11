/**
 * 任务详情页的右列：时间线 + 输出文件 + 任务信息（§234 · A-22 后半从 `pages/TaskDetail.tsx` 平移）。
 *
 * 为什么整列搬：这三块只读「任务已落盘的字段 + 阶段时间」，与页面上半段（运行态、SSE、操作栏）
 * 的依赖面完全不同 ⇒ 拆开后改右列不用在 500 行里翻；`merged` 整体传入（同 `StorageCard` 的口径：
 * 让「本块依赖任务的哪几个面」由 JSX 直接可见，不再造一次性的聚合类型）。
 */
import { Button, Card, SectionHead, StateBlock } from './ui'
import { FileRow, Timeline } from './blocks'
import { api } from '../lib/api'
import type { StageDef, Task } from '../types'

/** 该文件是不是可内联预览的 PDF（`kind=doc` 且扩展名 .pdf —— 后端 engine 的判定同口径）。
 *  `kind` 在 `TaskFile` 上是**可选**的（旧任务记录可能没有这个字段）⇒ 形参按可选写，
 *  缺字段时 `=== 'doc'` 自然为假 ⇒ 当作"不可预览"，不猜。 */
function isPdfName(f: { kind?: string; name: string }): boolean {
  return f.kind === 'doc' && f.name.toLowerCase().endsWith('.pdf')
}

export function TaskDetailSide({ merged, stages, times, running, templateLabel, pdfLabel, onPreview }: {
  merged: Task
  stages: StageDef[]
  times: Record<string, string>
  running: boolean
  templateLabel: string
  pdfLabel: string
  onPreview: (url: string) => void
}) {
  const pdfs = merged.files.filter(isPdfName)
  const firstPdf = pdfs[0]?.name ?? ''
  // 失败/中断原因：后端一直填 `fatalErr` / `stopReason`，前端此前零引用 ——
  // 任务超时或崩溃后详情页只剩「任务已结束」+ 空日志，用户无从判断是 WPS 没装、
  // 文件被占用还是断电。这两个字段是唯一的一手原因，必须露出来。
  const failReason = merged.result?.fatalErr || merged.result?.stopReason || ''
  return (
    <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_420px] lg:items-start">
      {stages.length ? (
        <Timeline stages={stages} stageIndex={merged.stageIndex} status={merged.status} times={times} />
      ) : null}

      <div className="flex flex-col gap-4">
        {failReason ? (
          <Card className="card-flat">
            <SectionHead title="未完成原因" />
            <p className="m-0 t-body text-danger" role="alert">{failReason}</p>
          </Card>
        ) : null}
        <Card className="card-flat">
          {/* 【§336d · B】「在本页预览」原先渲染在**第 2 个文件行下方**（PDF 那行），
              于是它看起来像那个文件的附属操作 —— 实测基线里它夹在「汇总表.xlsm」与
              「曲线图.png」之间，层级上属于**卡片级**动作却长在行级位置。
              改法：提到卡片头（SectionHead 的 action 位），与「N 个」并列 ⇒
              「整张卡里有一份可预览的报表」这个语义才对齐。
              判据：PDF 存在时才出现（数据源仍是 merged.files 里 kind=doc 且 .pdf），
              不新增任何推断；多个 PDF 时预览**第一个**（与下载行顺序一致，且按钮上
              带文件名，避免"预览的是哪一份"含糊）。 */}
          {firstPdf ? (
            <SectionHead
              title="输出文件"
              extra={<span className="t-body">{merged.files.length} 个</span>}
              action={
                <Button
                  variant="ghost"
                  className="ml-auto px-3.5 py-2 text-xs"
                  onClick={() => onPreview(api.taskFileUrl(merged.id, firstPdf, true))}
                >
                  在本页预览{pdfs.length > 1 ? `（${firstPdf}）` : ''}
                </Button>
              }
            />
          ) : (
            <SectionHead
              title="输出文件"
              extra={<span className="t-body">{merged.files.length} 个</span>}
            />
          )}
          {merged.files.length ? (
            merged.files.map((f) => (
              <div key={f.name}>
                <FileRow name={f.name} sizeMb={f.sizeMb} kind={f.kind}
                  href={api.taskFileUrl(merged.id, f.name)} />
              </div>
            ))
          ) : (
            <StateBlock tone="empty" title="暂无输出文件"
              detail={running ? '任务完成后产物会出现在这里。' : '任务未产出交付物（被停止或执行失败）。'} />
          )}
        </Card>

        <Card className="card-flat">
          <SectionHead title="任务信息" />
          {/* 【简洁易懂优化】任务信息精简为最常用的3项：模板、PDF状态、耗时 */}
          <div className="flex flex-col gap-3">
            <div className="flex justify-between items-center">
              <span className="text-xs text-muted">报表模板</span>
              <span className="text-sm font-medium">{templateLabel}</span>
            </div>
            <div className="flex justify-between items-center">
              <span className="text-xs text-muted">PDF 导出</span>
              <span className="text-sm font-medium">{pdfLabel}</span>
            </div>
            <div className="flex justify-between items-center">
              <span className="text-xs text-muted">执行引擎</span>
              <span className="text-sm font-medium">{merged.engine === 'com' ? 'WPS COM' : '沙箱模拟'}</span>
            </div>
            {merged.result?.appendedDates?.length ? (
              <div className="flex flex-col gap-1">
                <span className="text-xs text-muted">本次追加日期</span>
                <span className="text-sm font-medium">{merged.result.appendedDates.join('、')}</span>
              </div>
            ) : null}
          </div>
        </Card>
      </div>
    </div>
  )
}
