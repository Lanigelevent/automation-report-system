import { Button, Card, Chip, Icons } from './ui'

// §234 · A-22 后半：本文件从 520 行降到「页面级复用件」三块；
// 数据类与面板类已平移到 `blocks-data.tsx` / `blocks-panels.tsx`，这里只 re-export 保持 API 不变。
export { KpiCard, DataRow, FileRow, RowSkeleton, useSmoothNumber } from './blocks-data'
export { ValidationPanel, ProgressPanel, ProgressRing, ResultSummaryBar, Timeline, EventLog } from './blocks-panels'


/* --------------------------------------------------------------------------- */
/* 拖拽上传区                                                                     */
/* --------------------------------------------------------------------------- */
export function Dropzone({ onPick, onFiles, disabled = false }: {
  onPick: () => void; onFiles?: (files: FileList) => void; disabled?: boolean
}) {
  // 2026-10-04 R1 修复 F5：标题宣称「拖到这里」但此前无任何拖拽处理——拖文件上去
  // 是浏览器默认行为（部分情况直接导航打开该文件）。现实现 HTML5 拖放；
  // onDragOver 必须 preventDefault 才允许 drop。
  const handleDragOver = (e: React.DragEvent<HTMLDivElement>) => {
    if (disabled || !onFiles) return
    e.preventDefault()
    e.dataTransfer.dropEffect = 'copy'
  }
  const handleDrop = (e: React.DragEvent<HTMLDivElement>) => {
    if (disabled || !onFiles) return
    e.preventDefault()
    if (e.dataTransfer.files.length) onFiles(e.dataTransfer.files)
  }
  return (
    <div
      aria-disabled={disabled || undefined}
      className={`dropzone h-auto px-6 py-7 md:h-[188px] md:px-6 md:py-0${disabled ? ' pointer-events-none opacity-60' : ''}`}
      // 【2026-10-17 P1-2 · a11y 修复】原为 role="button" + tabIndex={0}，但内部
      // 还有一个真实的「选择文件」按钮 —— axe 判 `nested-interactive`（serious）：
      // 读屏/键盘用户会遇到"按钮里的按钮"，外层会把内层按钮的文字算进自己的可访问名，
      // 部分 AT 无法激活内层。现改为：外层只承担**鼠标**点击（无 role、不占 Tab 序），
      // 键盘可达性由内部真实按钮提供（少一次空 Tab，是改进而非回退）。
      onClick={disabled ? undefined : onPick}
      onDragOver={handleDragOver}
      onDrop={handleDrop}
    >
      {/* 图标语义：这里是「把 Excel 数据放进工具」，用 upload（箭头+托盘）而不是
          camera —— 相机图形会被读成「拍照/截图」，与导入表格毫无关系（§334 审查）。 */}
      <span className="dz-icon text-blue"><Icons.upload className="h-8 w-8" /></span>
      {/* 标题层级：原来是 h3 却排在页面的 h2 区块之前（H1→H3→H2 跳级）。
          这块内容是"上传区"的标题，与后面的 H2 区块同级，故用 h2。 */}
      <h2 className="m-0 w-full px-1 text-[20px] font-semibold tracking-[-.02em] md:text-[24px]">把监测原始数据拖到这里</h2>
      <p className="m-0 w-full px-1 t-body">或点击选择文件 · 单次最多 20 个文件 · 单文件不超过 50 MB</p>
      <div className="mt-1.5 flex w-full flex-col gap-3 sm:w-auto sm:flex-row">
        {/* 2026-09-25 审查：曾并排一个「从项目模板导入」，实际与「选择文件」共用同一
            文件选择器——标签承诺了不存在的功能。删除，只留真实可用的入口。 */}
        <Button variant="primary" disabled={disabled} onClick={(e) => { e.stopPropagation(); onPick() }}>选择文件</Button>
      </div>
    </div>
  )
}

/* --------------------------------------------------------------------------- */
/* 步骤指示器                                                                     */
/* --------------------------------------------------------------------------- */
export function Stepper({ steps, current }: {
  steps: string[]; current: number
}) {
  // 2026-09-25 用户视角审查：曾做成可点击（onPick），但页面内容并不随步骤切换，
  // 且点击会让前面的步骤变绿"假装完成"——纯误导。现收敛为**纯进度指示**：
  // 只由真实流程推进（上传 → 校验 → 生成），不可点击、不虚报完成态。
  return (
    <div className="flex flex-wrap items-center gap-2">
      {steps.map((s, i) => (
        <span
          key={s}
          className={`step ${i === current ? 'step-current' : i < current ? 'step-done' : ''}`}
          aria-current={i === current ? 'step' : undefined}
        >
          {`${i + 1} · ${s}`}
        </span>
      ))}
    </div>
  )
}

/* --------------------------------------------------------------------------- */
/* 规则卡                                                                        */
/* --------------------------------------------------------------------------- */
export function RuleCard({ title, desc, chip, chipTone }: {
  title: string; desc: string; chip: string; chipTone: 'ok' | 'warn'
}) {
  return (
    <Card hover className="flex flex-col items-start gap-2.5">
      {/* h3：它是「数据校验规则」这个 h2 区块下的子项（原来是 h4，跳过了一级） */}
      <h3 className="m-0 t-title">{title}</h3>
      <p className="m-0 t-xs leading-relaxed text-muted">{desc}</p>
      <Chip tone={chipTone}>{chip}</Chip>
    </Card>
  )
}

/* --------------------------------------------------------------------------- */
/* 事件日志                                                                      */
