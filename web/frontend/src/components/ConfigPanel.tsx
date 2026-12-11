/**
 * 「汇总表配置与报表生成参数」卡（FR-01 数据源 / FR-03 写回 / FR-04/05 运行参数）。
 *
 * 【2026-10-17 G9 收尾】从 `pages/ImportData.tsx` 抽出（该页 778 行里的最后一大块）。
 * 卡片自身只解决三件事：折叠头、数据源两块、把下面两块拼起来；
 * 运行参数与高级选项在 `RunParamsFields`，汇总表写回在 `TemplateConfigPanel`。
 *
 * ⚠ **折叠状态下沉但语义不变**：`open` 由本组件持有（只影响自身展开），
 * 「默认是否展开」由 `defaultOpen` 传入（页面按 `datasets.length === 0` 给）。
 * 故仍保留原语义 —— 用户没手动点过时，一旦有批次了会自动收起；
 * 手动点过之后就不再被自动改回去。
 */
import { useCallback, useState } from 'react'
import { Card, ConfirmDialog } from './ui'
import { TemplateConfigPanel } from './TemplateConfigPanel'
import { RunParamsFields } from './RunParamsFields'
import { fmtSize } from '../lib/format'
import type { RunParams, TemplateItem } from '../types'
import type { SharedDataKey } from '../types'

/** 被排除出候选列表的文件（照实展示，不静默隐藏） */
type Excluded = { name: string; path: string; reason: string }

export function ConfigPanel({
  defaultOpen,
  templates,
  excluded,
  templateId,
  onTemplateId,
  dailyTemplates,
  dailyErr,
  runParams,
  onSave,
  thresholdMm,
  needTemplate,
  onChanged,
}: {
  /** 用户未手动点过折叠头时的展开默认值（页面按「是否有批次」给） */
  defaultOpen: boolean
  templates: TemplateItem[]
  excluded?: Excluded[]
  templateId: string
  onTemplateId: (id: string) => void
  dailyTemplates: TemplateItem[]
  dailyErr: string | null
  runParams: RunParams
  onSave: (patch: Partial<RunParams>) => void
  thresholdMm: number
  /** 真实 WPS 模式下未选模板 → 建不了任务，必须显性提示 */
  needTemplate: boolean
  onChanged: (scope?: SharedDataKey[]) => void
}) {
  const [open, setOpen] = useState<boolean | null>(null)
  // 切换汇总表会整份重载配置：面板里有未保存改动时必须先问一句（此前直接切，改动静默丢失）。
  const [dirtyCount, setDirtyCount] = useState(0)
  const [pendingTpl, setPendingTpl] = useState<string | null>(null)
  // 稳定引用：子组件把它放进 effect 依赖，内联箭头会让那个 effect 每次渲染都重跑。
  const handleDirtyCount = useCallback((n: number) => setDirtyCount(n), [])
  const reallyOpen = open ?? defaultOpen
  const tplName = templates.find((t) => t.id === templateId)?.name ?? '未选模板'

  return (
    <Card className="card-flat">
      {/* P2-9 导入页分层：配置是"跑之前调一次"的东西——有批次后默认收起，突出上传区。
          模板下拉在面板里，但自动选中逻辑不依赖面板展开，收起不影响校验与生成。 */}
      <div
        role="button"
        tabIndex={0}
        className="cursor-pointer select-none"
        onClick={() => setOpen(!reallyOpen)}
        onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') setOpen(!reallyOpen) }}
        aria-expanded={reallyOpen}
      >
        {/* 【§335 信息架构】折叠头原来挂的是一句「什么时候写回」的说明（40+ 字），
            折叠态占 60px 却只有解释、没有**当前值** —— 用户收起后完全看不出
            现在配的是什么，只能再展开确认。现改为**状态摘要**：
            模板名 · 期数 · 是否导出 PDF · 阈值。「何时写回」这类帮助文字移到展开区顶部。

            【§336d · D】窄屏（390px）下这个 12 字标题在 22px 字号里放不进
            「标题 + 摘要 + 展开」同一条横排：可用宽约 338px，标题本身 264px，
            剩余 58px 既装不下摘要也装不下「展开 ▼」⇒ 原写法出现两种事故 ——
            改造前是末字「数」被挤成单独一行（`logs/narrow-evidence/before/import.narrow.png`），
            仅把展开挪到 SectionHead 的 action 槽后则「展开」被挤到第三行、
            与摘要脱开（`.../after/import.narrow.png` 第一版）。
            最终改法：**显式两行**，不指望 flex-wrap 自己排好看 ——
              · 窄屏：第 1 行标题（整行）；第 2 行「摘要 …… 展开 ▼」（两端对齐）
              · 宽屏（md+）：标题 + 摘要 + 展开回到一行，与其它卡片一致
            ⚠ 不缩写标题、不缩字号：「汇总表配置与报表生成参数」每个词各对应一处真实配置，
            砍掉哪个都会让用户以为少了一项；字号是卡片标题的视觉基线，单独改会显得"这不是标题"。 */}
        <div className="section-head flex-col items-stretch gap-1 md:flex-row md:items-center md:gap-4">
          <h2 className="m-0 text-[18px] font-semibold tracking-[-.02em]">汇总表配置与报表生成参数</h2>
          {/* `items-start` + 展开控件的 `mt-[3px]`：摘要可能折成两行（模板名长时），
              展开控件若垂直居中会悬在第二行基线旁、看起来像"配错了行"。
              顶对齐 + 3px 微调 = 与摘要**首行**基线齐平（`t-body` 17px 与 `t-caption`
              14px 的行高差约 3px；纯顶层对齐会让它偏高）。 */}
          <div className="flex items-start justify-between gap-3 md:ml-auto md:items-center md:justify-start">
            <span className="t-body flex flex-wrap items-center gap-x-2 gap-y-1 text-muted2">
              <b className={templateId ? 'text-ink' : 'text-warn'}>{tplName}</b>
              <span aria-hidden>·</span>
              <span>{runParams.rounds} 期</span>
              <span aria-hidden>·</span>
              <span>{runParams.exportPdf ? '导出 PDF' : '不导出 PDF'}</span>
              <span aria-hidden>·</span>
              <span>阈值 {thresholdMm} mm</span>
            </span>
            <span className="mt-[3px] shrink-0 t-caption text-muted2 md:mt-0">{reallyOpen ? '收起 ▲' : '展开 ▼'}</span>
          </div>
        </div>
      </div>

      {reallyOpen ? (<>
        {/* 「何时写回」的说明：从折叠头移到这里 —— 展开后才是用户真正要动手的时候，
            此时解释"哪些改动会写进汇总表文件"才有用。 */}
        <p className="m-0 t-caption">
          「生成期数与日期 / 工作表开关」点保存才写回<b className="text-ink">汇总表文件</b>；
          「运行参数」改完即时存本机，下次沿用。
        </p>
        {/* —— ① 数据源：汇总表 + 日报表（FR-01）—— */}
      <div className="grid gap-4 md:grid-cols-2">
        <div className="flex flex-col gap-1.5">
          <label className="t-title" htmlFor="tpl">报表模板（汇总表）</label>
          <select
            id="tpl"
            className="field"
            value={templateId}
            onChange={(e) => {
              const next = e.target.value
              if (dirtyCount > 0 && next !== templateId) { setPendingTpl(next); return }
              onTemplateId(next)
            }}
          >
            <option value="">（未选择）</option>
            {templates.map((t) => (
              <option key={t.id} value={t.id}>{t.name} · {fmtSize(t.size / 1024 / 1024)}</option>
            ))}
          </select>
          <span className="t-caption">
            {templates.length
              ? `共扫到 ${templates.length} 个模板 · 更新于 ${templates[0].updatedAt.slice(0, 16).replace('T', ' ')}`
              : '还没有可用模板 —— 按上方「第 1 步」放入汇总表后点「重新扫描」。沙箱模拟模式可跳过模板；真实 WPS 模式必须先放入。'}
          </span>
          {/* 被排除的候选照实列出来：剔掉是不让用户点到注定失败的文件，不是把信息藏起来 */}
          {excluded?.length ? (
            <span className="t-xs text-muted2">
              另有 {excluded.length} 个文件未列入候选（
              {excluded.slice(0, 3).map((x) => `${x.name}：${x.reason}`).join('；')}
              {excluded.length > 3 ? ' …' : ''}）
            </span>
          ) : null}
          {needTemplate ? (
            <span className="t-xs text-warn">当前为真实 WPS 模式，未选模板时无法创建生成任务。</span>
          ) : null}
        </div>

        <div className="flex flex-col gap-1.5">
          <label className="t-title" htmlFor="daily">日报表（可选）</label>
          <select
            id="daily"
            className="field"
            value={runParams.dailyPath ?? ''}
            onChange={(e) => onSave({ dailyPath: e.target.value || null })}
          >
            <option value="">不使用日报表（仅处理汇总表）</option>
            {dailyTemplates.map((t) => (
              <option key={t.id} value={t.path}>{t.name}</option>
            ))}
          </select>
          {/* 这一句是整张卡最有信息量的一句：日报表决定了逐轮与 PDF 能不能用 */}
          <span className={`t-xs ${dailyErr ? 'text-warn' : 'text-muted'}`}>
            {dailyErr
              ? `日报表列表拉取失败：${dailyErr}`
              : runParams.dailyPath
                ? '已选定：运行时会打开它、刷新其指向汇总表的外部链接并保存，使报告随数据更新。'
                : dailyTemplates.length
                  ? '不选日报表时：无法进入逐轮模式，也无法导出 PDF（PDF 依赖日报表工作簿）。'
                  : '未扫到日报表（文件名含「日报表/日报」，或含指向汇总表的外部链接——两者都认；请确认日报表已放在模板目录里）。'}
          </span>
        </div>
      </div>

      <div className="rule my-5" />

      {/* —— ② 汇总表自身的配置（FR-03：期数/间隔/起始/日期清单 + 工作表开关）——
           这几项与下面「运行参数」是两码事：那几项是本次运行怎么跑，
           这几项是**写进汇总表文件**的配置，决定追加几期与哪些表。 */}
      <TemplateConfigPanel
        templateId={templateId}
        onChanged={onChanged}
        randomValues={runParams.randomParams ?? {}}
        onRandomValuesChange={(next) => onSave({ randomParams: next })}
        thresholdMm={thresholdMm}
        onDirtyCount={handleDirtyCount}
      />

      <ConfirmDialog
        open={pendingTpl !== null}
        title="放弃未保存的改动？"
        confirmLabel="放弃改动并切换"
        onCancel={() => setPendingTpl(null)}
        onConfirm={() => {
          const id = pendingTpl
          setPendingTpl(null)
          if (id !== null) onTemplateId(id)
        }}
      >
        <p className="m-0">
          当前汇总表有 <b>{dirtyCount}</b> 项改动尚未保存。切换到另一份汇总表会
          <b>丢弃这些改动</b>（不会写回任何文件）。
        </p>
      </ConfirmDialog>

      <div className="rule my-5" />

      <RunParamsFields runParams={runParams} onSave={onSave} />
      </>) : null}
    </Card>
  )
}
