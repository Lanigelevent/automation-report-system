import { useRef, type ReactNode } from 'react'
import { useDialogA11y } from './useDialogA11y'
import { Button } from './Button'

/* --------------------------------------------------------------------------- *
 * 确认对话框（危险操作专用）
 *
 * 为什么要有它，而不是直接执行 + 事后弹 toast：
 * 清空记录**不可撤销**。这类操作必须"事前"让人看清影响面，而不是"事后"告诉他已经删了。
 *
 * 无障碍要点（本项目有 UI 门禁，会被实测）：
 *   · role="dialog" + aria-modal + aria-labelledby/describedby；
 *   · Esc 关闭；
 *   · **初始焦点落在「取消」上** —— 破坏性操作不该让回车直接落在确认键上；
 *   · 打开期间锁 body 滚动，关闭后还原。
 * --------------------------------------------------------------------------- */
export function ConfirmDialog({
  open, title, children, confirmLabel = '确认', cancelLabel = '取消',
  busy = false, confirmDisabled = false, tone = 'danger', onConfirm, onCancel,
}: {
  open: boolean
  title: string
  children: ReactNode
  confirmLabel?: string
  cancelLabel?: string
  busy?: boolean
  /**
   * 【2026-10-24】确认键**不可用**（例如还没选中要重跑的期次）。
   * ⚠ 不用「把文案改成提示」代替禁用 —— 那样用户会以为操作已经生效。
   */
  confirmDisabled?: boolean
  /**
   * 确认键的语义色。默认 `danger`（破坏性操作）；**非破坏性**的确认（如「按映射重新解析」
   * 「关闭」）必须传 `primary` —— 此前一律染红，用户会把"关个窗口"当成危险操作。
   */
  tone?: 'danger' | 'primary'
  onConfirm: () => void
  onCancel: () => void
}) {
  const cancelRef = useRef<HTMLButtonElement | null>(null)
  const dialogRef = useRef<HTMLDivElement | null>(null)

  // 【W1-6】焦点陷阱 / Esc / 锁滚动的实现已抽到 useDialogA11y（命令面板与键盘地图共用）。
  // 行为逐条保持：初始焦点落「取消」；busy 时 Esc 与点遮罩都不关窗（调用方已判 busy）。
  useDialogA11y({
    open,
    rootRef: dialogRef,
    initialFocusRef: cancelRef,
    onClose: onCancel,
    closeOnEsc: !busy,
  })

  if (!open) return null
  return (
    <div className="dialog-overlay">
      <div
        className="dialog-backdrop"
        onClick={() => { if (!busy) onCancel() }}
        aria-hidden="true"
      />
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby="confirm-title"
        className="dialog-surface max-w-[560px] p-6"
      >
        <h2 id="confirm-title" className="m-0 mb-3 text-[20px] font-semibold tracking-[-.02em]">{title}</h2>
        <div className="text-[15px] leading-relaxed text-ink2">{children}</div>
        <div className="mt-6 flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
          <Button ref={cancelRef} variant="quiet" disabled={busy} onClick={onCancel}>{cancelLabel}</Button>
          <Button variant={tone === 'primary' ? 'primary' : 'danger'}
                  disabled={busy || confirmDisabled} onClick={onConfirm}>
            {busy ? '正在执行…' : confirmLabel}
          </Button>
        </div>
      </div>
    </div>
  )
}
