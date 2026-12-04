/**
 * 「重跑某一期」对话框（2026-10-24 · §96）。
 *
 * 语义（与 `core/rerun_period.py` 一致，界面**必须**说清，否则用户会以为
 * "只改那一期、别的期次不动"）：
 *   · 回到「该期之前」的状态 ⇒ 把该期及其后续期次整段重跑
 *     （期与期之间是**增量依赖链**：后续期次是基于前一期的增量算出来的，
 *      改一格会让后面全不自洽 ⇒ 整段重算才自洽）；
 *   · 该期**之前**的数据**逐字不变**；
 *   · 重跑按当前参数面板重新抽样 ⇒ 该期及之后的数值会变（这是"重跑"的意义）。
 *
 * 状态三态（不许塌成两态）：
 *   · `available=false` ⇒ 没有可重跑的期次 ⇒ 显示**原因**（不是空列表）；
 *   · 某期 `snapshotExists=false` ⇒ 该期**不可重跑**（快照被清理了）⇒ 仍列出、但禁用；
 *   · 正常 ⇒ 可选可重跑。
 */
import { useEffect, useState } from 'react'

import type { TplRerunOptions } from '../types'
import { api } from '../lib/api'
import { errorMessage } from '../lib/errors'
import { Button, ConfirmDialog } from './ui'

export function RerunPeriodDialog({
  templateId, open, onClose, onConfirm,
}: {
  /** 要重跑的汇总表 id（空 = 不打开） */
  templateId: string
  open: boolean
  onClose: () => void
  /** 确认重跑第 N 期 */
  onConfirm: (round: number) => void
}) {
  const [opts, setOpts] = useState<TplRerunOptions | null>(null)
  const [loading, setLoading] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const [round, setRound] = useState<number | null>(null)
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    if (!open || !templateId) return
    let alive = true
    setLoading(true)
    setErr(null)
    setRound(null)
    api.rerunOptions(templateId)
      .then((o) => { if (alive) setOpts(o) })
      .catch((e) => { if (alive) { setOpts(null); setErr(errorMessage(e)) } })
      .finally(() => { if (alive) setLoading(false) })
    return () => { alive = false }
  }, [open, templateId])

  const items = opts?.items ?? []
  const pickable = items.filter((it) => it.snapshotExists)
  const chosen = round !== null ? pickable.find((it) => it.round === round) ?? null : null

  const confirm = async () => {
    if (chosen === null) return
    setBusy(true)
    try {
      onConfirm(chosen.round)
      onClose()
    } finally {
      setBusy(false)
    }
  }

  return (
    <ConfirmDialog
      open={open}
      title="重跑某一期"
      confirmLabel={chosen ? `重跑第 ${chosen.round} 期（${chosen.date}）` : '重跑'}
      busy={busy}
      confirmDisabled={chosen === null}
      onCancel={onClose}
      onConfirm={() => void confirm()}
    >
      {loading ? (
        <p className="m-0 t-caption">正在读取可重跑的期次…</p>
      ) : err ? (
        <p className="m-0 t-caption" role="alert">读取失败：{err}</p>
      ) : opts && !opts.available ? (
        <p className="m-0 t-caption">
          这份汇总表目前没有可重跑的期次：{opts.reason || '原因未说明'}
        </p>
      ) : items.length === 0 ? (
        <p className="m-0 t-caption">这份汇总表目前没有可重跑的期次。</p>
      ) : (
        <div className="flex flex-col gap-2">
          <p className="m-0 t-caption">
            选一期来重跑。工具会先回到「该期之前」的状态，再把该期及其后续期次整段重跑
            （期与期之间是增量依赖链，后续期次必须一起重算才自洽）；该期之前的数据不会变。
          </p>
          {items.map((it) => (
            <label key={it.round} className="flex items-center gap-2 text-sm">
              <input
                type="radio"
                name="rerun-round"
                aria-label={`第 ${it.round} 期${it.date ? `（${it.date}）` : ''}`}
                checked={round === it.round}
                disabled={!it.snapshotExists}
                onChange={() => setRound(it.round)}
              />
              <span className={it.snapshotExists ? '' : 't-muted'}>
                第 {it.round} 期{it.date ? `（${it.date}）` : ''}
                {it.snapshotExists ? '' : ' —— 快照已被清理，不能重跑'}
              </span>
            </label>
          ))}
          {chosen ? (
            <p className="m-0 t-caption">
              将重跑第 {chosen.round} 期及其之后的期次；重跑按当前参数面板重新抽样，
              该期及之后的数值会变。需要保留当前版本的话，工具会在覆盖前自动另存一份。
            </p>
          ) : null}
          <p className="m-0 t-caption">
            小提示：如果 WPS 里还开着重跑前的那个汇总表窗口（内容是旧的），请先把它关掉 ——
            在那个窗口里保存会把旧内容写回去，盖掉这次重跑的结果。
          </p>
        </div>
      )}
      <div className="mt-3 flex justify-end">
        <Button variant="ghost" onClick={onClose}>取消</Button>
      </div>
    </ConfirmDialog>
  )
}
