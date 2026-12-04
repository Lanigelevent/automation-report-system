import { useCallback, useEffect, useState } from 'react'
import { Button, Card, Chip, ConfirmDialog, SectionHead } from './ui'
import { api } from '../lib/api'
import type { UploadOrphansPayload } from '../types'
import { errorMessage } from '../lib/errors'
import { useToast } from '../toast'

/* --------------------------------------------------------------------------- *
 * 「无人引用的上传件」卡片（§152 · 台账 C-9 的后半）
 *
 * 为什么会有这种文件：批量删除的真实删除发生在服务端的延迟队列里，次序是**先摘记录、
 * 后删文件**；如果文件当时被别的程序占用，删除会失败 —— 记录已经没了，于是这个文件
 * 既不出现在任何批次里（维护清理按记录的 storedPath 认文件，看不见它），也没人再提它。
 * §151 已经让它「不再无声」（失败会写进运行日志），本卡负责另一半：**让人看见、并能一键清掉**。
 *
 * 三条界面口径（与后端一致，不各说一套）：
 *  1. 扫描是**只读**的：本卡任何时候都不会自己删东西，删除必须走确认框；
 *  2. 「在途件」不计入可清理数量 —— 那可能是正在落库的上传，删它就是删用户刚给的数据；
 *  3. 读失败 ≠ 没有孤儿 —— 后端不可用时必须显示错误，不得渲染成「一切正常」的空态。
 *
 * 自闭合子卡（同 UpdateCard / ScheduleCard）：state 与 handler 全在本卡内，
 * Settings 主组件不持有任何一个 ⇒ 纯增量挂载，不牵动既有页面。
 * --------------------------------------------------------------------------- */

/** 文件名最多列这么多个（计数与释放空间仍是全量口径，列表只是给人看个样子）。 */
const LIST_LIMIT = 5

function fmtBytes(n: number): string {
  if (!n || n <= 0) return '0 KB'
  const mb = n / (1024 * 1024)
  return mb >= 1 ? `${mb.toFixed(1)} MB` : `${Math.max(1, Math.round(n / 1024))} KB`
}

export function UploadsOrphansCard() {
  const toast = useToast()
  const [data, setData] = useState<UploadOrphansPayload | null>(null)
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [confirmOpen, setConfirmOpen] = useState(false)
  /** 上一次清理**没删掉**的文件（仍被占用）；不清零就一直显示，直到用户重扫或再清。 */
  const [leftover, setLeftover] = useState<string[]>([])

  const load = useCallback(async () => {
    setLoading(true)
    setLoadError(null)
    try {
      setData(await api.uploadOrphans())
    } catch (err) {
      // 读失败与"真的没有孤儿"是两件事：这里必须显式区分，不得用空数据冒充正常。
      setData(null)
      setLoadError(errorMessage(err))
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => { void load() }, [load])

  const clean = useCallback(async () => {
    setBusy(true)
    try {
      const r = await api.cleanUploadOrphans()
      setLeftover(r.failed ?? [])
      if ((r.failed ?? []).length) {
        toast.show(`已清理 ${r.removed} 个，仍有 ${r.failed.length} 个被占用删不掉，请关闭占用程序后重试`, 'warn')
      } else {
        toast.show(`已清理 ${r.removed} 个上传件，释放 ${fmtBytes(r.freedBytes)}`, 'ok')
      }
      setConfirmOpen(false)
      await load()
    } catch (err) {
      toast.show(`清理失败：${errorMessage(err)}`, 'error')
    } finally {
      setBusy(false)
    }
  }, [load, toast])

  const count = data?.count ?? 0
  const files = (data?.files ?? []).slice(0, LIST_LIMIT)

  return (
    <Card>
      <SectionHead
        title="无人引用的上传件"
        action={(
          <Button variant="quiet" disabled={loading || busy} onClick={() => void load()}>
            重新扫描
          </Button>
        )}
      />
      <p className="mt-0 mb-3 t-caption text-muted">
        已删除批次遗留下来的上传文件；扫描是只读的，删除需要你确认。
      </p>

      {loading ? <p className="m-0 t-body text-muted">正在扫描上传目录…</p> : null}

      {!loading && loadError ? (
        <p className="m-0 t-body text-danger">
          扫描失败：{loadError}
          <span className="block t-caption text-muted">
            这不是「没有孤儿」——只是这次没读到。可稍后点「重新扫描」。
          </span>
        </p>
      ) : null}

      {!loading && !loadError && data ? (
        <>
          {count === 0 ? (
            <p className="m-0 t-body text-muted">
              没有无人引用的上传件
              {data.inFlight > 0 ? `（${data.inFlight} 个正在处理的文件不计入）` : ''}。
            </p>
          ) : (
            <>
              <div className="flex flex-wrap items-center gap-3">
                <Chip tone="warn">{count} 个 · 约 {fmtBytes(data.totalBytes)}</Chip>
                <span className="t-caption text-muted">
                  这些文件已不属于任何批次记录，维护清理按记录识别、看不到它们。
                </span>
              </div>
              <ul className="mt-3 mb-0 grid gap-1 t-body">
                {files.map((f) => (
                  <li key={f.name} className="flex items-center justify-between gap-3">
                    <span className="break-all">{f.name}</span>
                    <span className="shrink-0 t-caption text-muted">{fmtBytes(f.size)}</span>
                  </li>
                ))}
                {data.truncated ? (
                  <li className="t-caption text-muted">另有 {count - files.length} 个未列出（清理会一并处理）。</li>
                ) : null}
              </ul>
              {data.inFlight > 0 ? (
                <p className="mt-2 mb-0 t-caption text-muted">
                  另有 {data.inFlight} 个文件刚上传不久（{Math.round(data.graceSeconds / 60)} 分钟内），
                  可能正在入库，<b className="text-ink">不会</b>被清理。
                </p>
              ) : null}
              <div className="mt-4">
                <Button variant="primary" disabled={busy} onClick={() => setConfirmOpen(true)}>
                  清理这 {count} 个文件
                </Button>
              </div>
            </>
          )}

          {leftover.length ? (
            <p className="mt-3 mb-0 t-caption text-danger">
              上次清理仍有 {leftover.length} 个文件删不掉（多半正被其它程序打开）：
              {leftover.slice(0, LIST_LIMIT).join('、')}
              <span className="block text-muted">关闭占用它们的程序后再点一次清理即可。</span>
            </p>
          ) : null}
        </>
      ) : null}

      <ConfirmDialog
        open={confirmOpen}
        title="清理无人引用的上传件？"
        busy={busy}
        confirmLabel="确认清理"
        onConfirm={() => void clean()}
        onCancel={() => setConfirmOpen(false)}
      >
        <p className="m-0 t-body">
          将删除 <b className="text-ink">{count}</b> 个文件（约 {fmtBytes(data?.totalBytes ?? 0)}）。
          它们已不属于任何批次记录，<b className="text-ink">不影响</b>任务台账、汇总表与你的数据文件。
        </p>
        <p className="mt-2 mb-0 t-caption">
          删除前会逐个再核对一次是否仍无记录引用；正在入库的文件不会被算进来。此操作不可撤销。
        </p>
      </ConfirmDialog>
    </Card>
  )
}
