/**
 * 运行参数区（FR-04 轮数 / FR-05 模式 · PDF · 高级选项）。
 *
 * 【2026-10-17 G9 收尾】从 `pages/ImportData.tsx` 的配置卡里抽出。
 * 抽出只做 **JSX 平移**、不改写结构（含注释），故 DOM 逐字不变。
 * 所有改动都通过 `onSave(patch)` 回父级 —— 去抖 PATCH 与「卸载补发」
 * 的逻辑仍在页面里（那是数据完整性的关键路径，不上提也不下放）。
 */
import { useState } from 'react'
import { Segmented, Toggle } from './ui'
import { isPerRound } from '../lib/runparams'
import type { RunParams } from '../types'

const INPUT = 'field'

/**
 * 数字输入：输入过程走草稿，只有**能解析成有限数**才提交。
 *
 * 为什么不能直接 `onSave({ x: Number(e.target.value) })`：清空输入框时
 * `Number('') === 0`，而 0 落在合法域内 —— 用户只是想清空重填，却把
 * 「等待时间系数」改成了 0（= 不等待），轮数被归一成 1。空串一律不提交，
 * 失焦时回落到已提交值。
 */
function NumberField({ id, value, min, max, step, className, inputMode, onCommit }: {
  id: string
  value: number
  min?: number
  max?: number
  step?: number
  className: string
  inputMode?: 'numeric' | 'decimal'
  onCommit: (n: number) => void
}) {
  const [draft, setDraft] = useState<string | null>(null)
  return (
    <input
      id={id} type="number" min={min} max={max} step={step} inputMode={inputMode}
      className={className}
      value={draft ?? String(value)}
      onChange={(e) => {
        const raw = e.target.value
        setDraft(raw)
        if (raw.trim() === '') return
        const n = Number(raw)
        if (Number.isFinite(n)) onCommit(n)
      }}
      onBlur={() => setDraft(null)}
    />
  )
}

export function RunParamsFields({
  runParams,
  onSave,
}: {
  runParams: RunParams
  onSave: (patch: Partial<RunParams>) => void
}) {
  const perRound = isPerRound(runParams)

  return (
    <>
      {/* —— ③ 运行参数：轮数 + 模式预览（FR-04 / FR-05）—— */}
      <div className="flex flex-wrap items-end gap-x-8 gap-y-4">
        <div className="flex flex-col gap-1.5">
          {/* P1-6 PDF 前置校验：导出依赖日报表工作簿——事前禁用并说明，
              而不是让客户等运行完才看到「跳过」。 */}
          <label className="t-title" htmlFor="k">逐轮轮数 K</label>
          <NumberField
            id="k" min={1} max={365} step={1}
            className="field w-[120px]"
            value={runParams.rounds}
            onCommit={(n) => onSave({ rounds: n })}
          />
          {/* 与桌面版同口径：超过上限会被钳到 365（core.constants.ROUNDS_MAX 单一源） */}
          <span className="t-caption">上限 365（与桌面版一致）</span>
        </div>
        <Toggle id="pdf" checked={runParams.exportPdf} label="运行后自动导出报表 PDF"
                disabled={!runParams.dailyPath}
                onChange={(v) => onSave({ exportPdf: v })} />
        <Toggle id="pdfdate" checked={runParams.pdfAppendDate} label="PDF 文件名追加查询日期"
                disabled={!runParams.exportPdf || !runParams.dailyPath}
                onChange={(v) => onSave({ pdfAppendDate: v })} />
      </div>
      {!runParams.dailyPath ? (
        <p className="mt-3 mb-0 t-caption">
          「自动导出 PDF」依赖日报表工作簿——请先在上方选择日报表后再开启；当前保持关闭。
        </p>
      ) : null}

      {runParams.exportPdf ? (
        <div className="mt-4 flex flex-wrap items-center gap-x-6 gap-y-3">
          <span className="t-title">导出方式</span>
          <Segmented<'com' | 'dialog'>
            ariaLabel="PDF 导出方式"
            value={runParams.pdfMode}
            onChange={(v) => onSave({ pdfMode: v })}
            options={[
              { value: 'com', label: 'COM 直出（默认·快）' },
              { value: 'dialog', label: 'WPS 原生对话框（慢·可肉眼校验分页）' },
            ]}
          />
          <span className="t-caption">
            两条路径共用同一个 WPS 渲染引擎，实测像素差异 0.0000%；对话框方式约慢 15×，首次可手动校验一次分页。
          </span>
        </div>
      ) : null}

      {/* 把 FR-04/05 的触发条件**摆到明面上**：用户能预知这次跑的是哪种模式 */}
      <p className={`mt-4 mb-0 t-xs ${perRound ? 'text-ok' : 'text-muted'}`}>
        {perRound
          ? `将按「逐轮模式」运行：追加 ${runParams.rounds} 轮，每轮导出 1 份 PDF（文件名带该轮实际追加日期）。`
          : `将按「单趟模式」运行：一次性追加。${
              runParams.rounds >= 2 && runParams.exportPdf && !runParams.dailyPath
                ? '（K≥2 且勾了导出 PDF，但未选日报表 → 无法进入逐轮模式，这点与原版面板一致）'
                : ''}`}
      </p>

      {/* —— 高级：与原版面板「显示高级选项」对应 —— */}
      <details className="mt-4">
        <summary className="cursor-pointer text-sm text-blue">高级选项（刷新强度 / 等待系数 / 执行宏 / PDF 路径）</summary>
        <div className="mt-4 flex flex-col gap-4">
          <div className="flex flex-wrap items-center gap-x-6 gap-y-3">
            <span className="t-title">联动刷新强度</span>
            <Segmented<'full' | 'auto' | 'minimal'>
              ariaLabel="联动刷新强度"
              value={runParams.recalcMode}
              onChange={(v) => onSave({ recalcMode: v })}
              options={[
                { value: 'full', label: 'full 全簿重算' },
                { value: 'auto', label: 'auto 仅刷链接' },
                { value: 'minimal', label: 'minimal 跳过' },
              ]}
            />
            <span className="t-caption">full 最稳最慢；auto/minimal 更快，但依赖 WPS 自动重算已开启。</span>
          </div>
          <div className="flex flex-wrap items-end gap-x-8 gap-y-4">
            <div className="flex flex-col gap-1.5">
              <label className="t-title" htmlFor="ss">等待时间系数</label>
              <NumberField
                id="ss" min={0.1} step={0.1}
                className={`w-[120px] ${INPUT}`}
                value={runParams.sleepScale}
                onCommit={(n) => onSave({ sleepScale: n })}
              />
              <span className="t-caption">各阶段等待(s)乘数：1.0=默认，0.3=加速（已验证等价）。</span>
            </div>
            <div className="flex flex-col gap-1.5 md:w-[280px]">
              <label className="t-title" htmlFor="macro">执行宏名</label>
              <input
                id="macro" type="text"
                className={INPUT}
                value={runParams.macro}
                onChange={(e) => onSave({ macro: e.target.value })}
              />
              <span className="t-caption">模板里找不到该宏时会按内容指纹自动改探，不会因此失败。</span>
            </div>
          </div>
          <div className="flex flex-col gap-1.5 md:w-[560px]">
            <label className="t-title" htmlFor="pdfp">PDF 保存路径（留空 = 落到数据目录）</label>
            <input
              id="pdfp" type="text" placeholder="例如 D:\\交付\\基坑周报.pdf"
              className={INPUT}
              value={runParams.pdfPath ?? ''}
              onChange={(e) => onSave({ pdfPath: e.target.value || null })}
            />
            {/* 【R4-4】PDF 是"先删后写"的写目标 ⇒ 只能落在**被允许的目录**内。
                这句提示必须在这里说清楚：否则用户填了 D:\交付\ 却收到一句
                "路径非法"，根本不知道该去哪儿登记。 */}
            <span className="t-caption">
              只能落在本工具管理的目录内（数据目录 / 模板目录 / 「设置 · 允许的目录」登记过的目录）；
              越界会被拒绝，并回传当前允许的目录清单。
            </span>
          </div>
        </div>
      </details>

      {/* —— 维护 · 诊断（默认折叠，**刻意不放主参数区**）——
          为什么藏起来：这个开关一开，每一期的随机数值都会完全一样（可复现）。
          用户若把它当"随机强度"来调，会得到"每期数据不变"却以为正常出数 ——
          那是会直接毁掉报告可信度的误用。所以：折叠 + 明确警示 + 默认 0。 */}
      <details className="mt-4">
        <summary className="cursor-pointer text-sm text-blue">
          维护 · 诊断（默认关闭；仅用于复现与排查，正式出数请勿使用）
        </summary>
        <div className="mt-4 flex flex-col gap-3 rounded-1 border border-line bg-surface2 p-4">
          <div className="flex flex-wrap items-end gap-x-8 gap-y-4">
            <div className="flex flex-col gap-1.5">
              <label className="t-title" htmlFor="seed">随机种子</label>
              <NumberField
                id="seed" min={0} step={1} inputMode="numeric"
                className={`w-[160px] ${INPUT}`}
                value={runParams.randomSeed}
                onCommit={(n) => onSave({ randomSeed: n })}
              />
              <span className="t-caption">0 = 正常随机（默认）。非 0 = 确定性模式。</span>
            </div>
          </div>
          <p className="t-caption text-wrap border-t border-line pt-3">
            ⚠ 非 0 时，本次运行会把模板里的随机函数换成按「种子 + 行号 + 列号」计算的确定性值：
            <strong>同一种子多次运行，结果逐格相同</strong>，用于复现问题、比对两次改动是否等价。
            <br />
            代价是<strong>每一期数据都会完全一样</strong>——正式出报告时请务必保持 0。
            运行日志会明确记录本次使用的种子，便于事后区分。
          </p>
        </div>
      </details>
    </>
  )
}
