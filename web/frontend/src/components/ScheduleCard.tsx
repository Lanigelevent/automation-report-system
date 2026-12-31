import { useEffect, useState } from 'react'
import { Button, Card, SectionHead, Toggle } from './ui'
import { api } from '../lib/api'
import type { ScheduleSettings, Settings, TemplateItem } from '../types'
import { errorMessage } from '../lib/errors'
import { useToast } from '../toast'

/* --------------------------------------------------------------------------- *
 * 「定时执行」卡片（W2-6 · F-2 最小版）—— 每日 HH:MM 自动建一次报表任务。
 *
 * 为什么是服务端调度的**视图**而非前端 setInterval：计划要跨换页/刷新/重启
 * 存活，事实存在后端 settings.schedule（app.scheduler 调度）。本卡片只负责把
 * 开关/时刻/模板如实 PATCH 进去，并展示调度器写回的状态（上次执行/失败原因）。
 *
 * 复用而非复制：到点由后端 services.tasks.create_task 建任务（继承忙闸/允许根/
 * 参数清洗）；本卡片不重写任何校验，只做入口形状检查（启用需选模板、HH:MM、轮数）。
 *
 * 自闭合子卡（同 ValidationCard/StorageCard 口径）：state/handler 都与本卡一一
 * 对应，Settings 主组件不持有也不读取其中任何一个 ⇒ 纯增量挂载。
 * --------------------------------------------------------------------------- */

// 输入框样式统一走 `.field-sm`（与主输入 `.field` 同源，带焦点环）；此前这里
// 复制了两份**逐字相同**的样式串，且都没有焦点环。
const SELECT_CLS = 'field-sm'
const INPUT_CLS = 'field-sm'

// 与后端 app.scheduler._TIME_RE 同口径（00-23 时 / 00-59 分）。入口先拦一道，
// 免得用户对着 400 猜；最终判定仍以后端为准（单一真源在后端）。
const TIME_RE = /^([01]\d|2[0-3]):([0-5]\d)$/

interface StatusView {
  lastFiredDate: string | null
  lastError: string | null
  lastTaskId: string | null
}

function statusOf(s?: ScheduleSettings | null): StatusView {
  return {
    lastFiredDate: s?.lastFiredDate ?? null,
    lastError: s?.lastError ?? null,
    lastTaskId: s?.lastTaskId ?? null,
  }
}

export function ScheduleCard({ settings, templates, onChanged }: {
  settings?: Settings | null
  templates: TemplateItem[]
  onChanged?: () => void
}) {
  const toast = useToast()
  const sched = settings?.schedule
  // 导出 PDF 依赖日报表工作簿（与导入页 RunParamsFields 同一口径）：没有日报表时
  // 勾了也只会在到点建任务时被跳过、失败原因留在「执行状态」里，用户当天根本不会去看。
  const dailyPath = settings?.runParams?.dailyPath ?? null

  const [enabled, setEnabled] = useState(false)
  const [time, setTime] = useState('08:00')
  const [templateId, setTemplateId] = useState('')
  const [rounds, setRounds] = useState('1')
  const [exportPdf, setExportPdf] = useState(true)
  const [dirty, setDirty] = useState(false)
  const [saving, setSaving] = useState(false)
  const [refreshing, setRefreshing] = useState(false)
  const [status, setStatus] = useState<StatusView>(statusOf(sched))

  // 未编辑时跟随服务端最新值（含调度器写回的状态）；编辑中不打断用户输入。
  useEffect(() => {
    if (dirty) return
    setEnabled(sched?.enabled ?? false)
    setTime(sched?.time ?? '08:00')
    setTemplateId((sched?.task?.templateId as string) ?? '')
    setRounds(String(sched?.task?.rounds ?? 1))
    setExportPdf(sched?.task?.exportPdf ?? true)
    setStatus(statusOf(sched))
  }, [sched, dirty])

  const save = async () => {
    if (enabled && !templateId) {
      toast.show('启用前请选择汇总表模板', 'error')
      return
    }
    if (!TIME_RE.test(time)) {
      toast.show('时刻应为 HH:MM（00-23 时 / 00-59 分）', 'error')
      return
    }
    const r = Number(rounds)
    if (!Number.isInteger(r) || r < 1) {
      toast.show('轮数应为 ≥1 的整数', 'error')
      return
    }
    setSaving(true)
    try {
      const next = await api.patchSettings({
        // 无日报表时强制 false：不让"勾了却做不到"的配置写进后端。
        schedule: { enabled, time, task: { templateId, rounds: r, exportPdf: dailyPath ? exportPdf : false } },
      })
      setDirty(false)
      setStatus(statusOf(next.schedule))
      toast.show(enabled ? `已启用每日计划：${time} 自动建任务` : '已保存计划（当前未启用）', 'ok')
      onChanged?.()
    } catch (err) {
      toast.show(`保存失败：${errorMessage(err)}`, 'error')
    } finally {
      setSaving(false)
    }
  }

  // 调度器在服务端独立运行：状态（上次执行/失败）不会自己冒到界面。给一个显式
  // 「刷新状态」让用户随时取最新，而不是假装界面是实时的。
  const refresh = async () => {
    setRefreshing(true)
    try {
      const s = await api.settings()
      setStatus(statusOf(s.schedule))
    } catch (err) {
      toast.show(`刷新失败：${errorMessage(err)}`, 'error')
    } finally {
      setRefreshing(false)
    }
  }

  return (
    <Card className="card-flat">
      <SectionHead
        title="定时执行"
        extra={<span className="t-body">每日到点自动建一次报表任务（复用生成队列）</span>}
      />

      <Toggle
        id="schedule-enabled"
        checked={enabled}
        label="启用每日计划任务"
        disabled={saving}
        onChange={(v) => { setEnabled(v); setDirty(true) }}
      />
      <p className="mt-1.5 mb-0 t-caption">
        每天 <b className="text-ink">{time}</b> 自动建一次任务；当天首次到点触发一次（同日不重复）。
        若到点时程序未开，打开后会补跑一次；到点时引擎正忙则跳过当日、不重试。
      </p>

      <div className="mt-4 flex flex-wrap items-end gap-x-6 gap-y-4">
        <div className="flex flex-col gap-1.5">
          <label className="t-title" htmlFor="schedule-time">触发时刻</label>
          <input
            id="schedule-time"
            type="time"
            step={60}
            className={`${INPUT_CLS} w-[140px]`}
            value={time}
            onChange={(e) => { setTime(e.target.value); setDirty(true) }}
          />
        </div>
        <div className="flex flex-col gap-1.5">
          <label className="t-title" htmlFor="schedule-template">汇总表模板</label>
          <select
            id="schedule-template"
            className={`${SELECT_CLS} w-[260px]`}
            value={templateId}
            onChange={(e) => { setTemplateId(e.target.value); setDirty(true) }}
          >
            <option value="">（请选择模板）</option>
            {templates.map((t) => (
              <option key={t.id} value={t.id}>{t.name}</option>
            ))}
          </select>
        </div>
        <div className="flex flex-col gap-1.5">
          <label className="t-title" htmlFor="schedule-rounds">轮数 K</label>
          <input
            id="schedule-rounds"
            type="number"
            min={1}
            step={1}
            className={`${INPUT_CLS} w-[100px]`}
            value={rounds}
            onChange={(e) => { setRounds(e.target.value); setDirty(true) }}
          />
        </div>
      </div>

      <div className="mt-4">
        <Toggle
          id="schedule-pdf"
          checked={dailyPath ? exportPdf : false}
          label="同时导出 PDF（文件名自动带当天日期，每日产物不互相覆盖）"
          disabled={saving || !dailyPath}
          onChange={(v) => { setExportPdf(v); setDirty(true) }}
        />
        {!dailyPath ? (
          <p className="mt-2 mb-0 t-caption">
            「同时导出 PDF」依赖日报表工作簿——请先在「数据导入」页选好日报表后再开启；当前保持关闭。
          </p>
        ) : null}
      </div>

      <div className="mt-4 flex flex-wrap items-center gap-3">
        <Button variant="primary" disabled={saving || !dirty} onClick={() => void save()}>
          {saving ? '正在保存…' : '保存计划'}
        </Button>
        <span className="t-caption">
          启用前必须选好模板；路径与参数合法性到点建任务时由后端统一校验（越界/忙会记一条失败原因）。
        </span>
      </div>

      {/* 调度器写回的状态（只读）—— 上次执行 / 上次任务 / 上次失败原因 */}
      <div className="rule my-5" />
      <div className="flex flex-col gap-3">
        <SectionHead
          title="执行状态"
          action={
            <Button variant="quiet" disabled={refreshing} onClick={() => void refresh()}>
              {refreshing ? '正在刷新…' : '刷新状态'}
            </Button>
          }
        />
        <dl className="grid grid-cols-1 gap-3 sm:grid-cols-3">
          <div className="info-item">
            <dt>上次执行日期</dt>
            <dd>{status.lastFiredDate ?? '尚未执行'}</dd>
          </div>
          <div className="info-item">
            <dt>上次任务</dt>
            <dd className="text-muted">{status.lastTaskId ?? '—'}</dd>
          </div>
          <div className="info-item">
            <dt>上次失败原因</dt>
            <dd className={status.lastError ? 'text-danger' : 'text-muted'}>
              {status.lastError ?? '无'}
            </dd>
          </div>
        </dl>
      </div>
    </Card>
  )
}