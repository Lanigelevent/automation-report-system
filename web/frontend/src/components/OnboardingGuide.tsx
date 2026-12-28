/**
 * 首次使用三步引导（路线图 W2-1 §4.2）。
 *
 * 形态选择：**横幅式**，不是遮罩式 Tour。遮罩会拦住整个工作台、逼用户先走完
 * 一段与手头材料无关的动线；而本项目用户常常是"已经拿着汇总表来交付"的现场人员，
 * 他们只需要知道**还差什么**。故这里只占工作台顶部一张卡，可随时「跳过引导」。
 *
 * 「就位」判据全部取**真实扫描结果**，不做额外探测：
 *   ① 汇总表 = `api.templates('summary')` 里 `exists !== false` 的条目（与导入页
 *      的下拉同源；Web 侧没有 `template_health` 接口，路线图里的那个判据不可达，
 *      以扫描结果为准并在开发日志留档）；
 *   ② 数据来源 = 手上已有的批次（>0 即就位；「仅模板运行」是明确的可选捷径）；
 *   ③ 示例运行 = **仅沙箱模式提供**。真实 WPS 模式下点它会向用户的正式汇总表
 *      追加一期数据 —— 那不是"演练"，不能放在引导里一键完成。
 *
 * 持久化由上层（App）负责：本组件只发出 `onDismiss`，不碰 localStorage，
 * 这样命令面板的「重新查看上手引导」与横幅用的是同一份状态，不会两处各存一份。
 */
import { useState, type ReactNode } from 'react'
import { Button, Card, Chip, Eyebrow } from './ui'
import type { EngineInfo } from '../types'

export function OnboardingGuide({
  templateCount,
  datasetCount,
  engine,
  onSampleRun,
  onNavigate,
  onDismiss,
}: {
  /** 可用汇总表数（已过滤 exists === false） */
  templateCount: number
  /** 现有数据批次数 */
  datasetCount: number
  /** 引擎信息：示例运行只在沙箱模式开放（真实 WPS 会写入正式汇总表） */
  engine: EngineInfo | null
  /** 生成示例数据并直接建任务（App 负责，引导自身只显示忙碌态） */
  onSampleRun: () => Promise<void>
  onNavigate: (route: string) => void
  onDismiss: () => void
}) {
  const [sampleBusy, setSampleBusy] = useState(false)
  const simulated = engine?.mode !== 'com'
  const sampleReason = simulated
    ? undefined
    : '当前是真实 WPS 模式：示例运行会向你的汇总表追加一期数据，不能当作演练。请先放入汇总表，用「直接用汇总表生成」跑正式数据。'

  const runSample = async () => {
    setSampleBusy(true)
    try {
      await onSampleRun()
    } finally {
      setSampleBusy(false)
    }
  }

  return (
    <Card className="card-flat card-compact">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="flex min-w-0 flex-col gap-1.5">
          <Eyebrow label="上手引导">第一次使用 · 三步跑通</Eyebrow>
          <h2 className="m-0 text-[22px] font-semibold tracking-[-.01em]">
            还差什么，看这里
          </h2>
          <p className="m-0 t-body">
            不用先读手册：下面三项按顺序做完，就能拿到第一份报表。任何一项已就位会直接标出来。
          </p>
        </div>
        <Button variant="ghost" onClick={onDismiss}>跳过引导</Button>
      </div>

      <div className="mt-3 grid gap-2 md:grid-cols-3">
        <StepCard
          index={1}
          title="放入汇总表"
          done={templateCount > 0}
          doneText={`已就位 ${templateCount} 份`}
          todoText="待放入"
          desc={templateCount > 0
            ? '模板已扫到，可直接用本页「直接用汇总表生成」，也可去导入页查看汇总表配置。'
            : '把 .xlsm 汇总表放进模板扫描目录（程序所在目录或其 data / archive 子目录），再让程序重新扫描。'}
          action={(
            <Button variant={templateCount > 0 ? 'ghost' : 'primary'}
                    onClick={() => onNavigate('import')}>
              {templateCount > 0 ? '去导入页查看' : '去放入模板'}
            </Button>
          )}
        />

        <StepCard
          index={2}
          title="准备数据来源"
          done={datasetCount > 0}
          doneText={`已有 ${datasetCount} 个批次`}
          todoText="可跳过"
          desc={datasetCount > 0
            ? '已有可用的现场数据批次；校验通过的批次能在工作台直接生成报表。'
            : '有现场原始数据就上传；没有也可以跳过 —— 只把汇总表再追加一期（并按运行参数导出 PDF），用「直接用汇总表生成」即可。'}
          action={(
            <Button variant={datasetCount > 0 ? 'ghost' : 'primary'}
                    onClick={() => onNavigate('import')}>
              {datasetCount > 0 ? '查看数据批次' : '去上传数据'}
            </Button>
          )}
        />

        <StepCard
          index={3}
          title="跑一份示例"
          done={false}
          doneText=""
          todoText={simulated ? '随时可跑' : '需沙箱模式'}
          desc={simulated
            ? '生成一份合成现场数据并立即建任务 —— 全程不碰真实 WPS，用来确认整条链路能跑通。'
            : '真实 WPS 模式下，运行会真的写入汇总表；示例数据不适合在这里一键开跑。'}
          action={(
            <Button variant="primary" disabled={sampleBusy || !simulated}
                    title={sampleReason}
                    onClick={() => void runSample()}>
              {sampleBusy ? '正在创建示例任务…' : '生成示例数据并运行'}
            </Button>
          )}
        />
      </div>
    </Card>
  )
}

/** 单个引导步骤卡：编号 + 状态 chip + 说明 + 一个动作。 */
function StepCard({
  index, title, done, doneText, todoText, desc, action,
}: {
  index: number
  title: string
  done: boolean
  doneText: string
  todoText: string
  desc: string
  action: ReactNode
}) {
  return (
    <div className="flex flex-col gap-2.5 rounded-2 bg-surface2 p-4">
      <div className="flex flex-wrap items-center gap-2">
        <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-blue-solid text-xs font-semibold text-white">
          {index}
        </span>
        <span className="t-title">{title}</span>
        <Chip tone={done ? 'ok' : index === 3 ? 'blue' : 'warn'}>
          {done ? doneText : todoText}
        </Chip>
      </div>
      <p className="m-0 t-caption leading-relaxed text-muted">{desc}</p>
      <div className="mt-auto pt-1">{action}</div>
    </div>
  )
}
