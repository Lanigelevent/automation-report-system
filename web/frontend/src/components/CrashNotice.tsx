/**
 * 启动崩溃提示（路线图 W2-5 · 本地聚合 + 导出，**不做网络上报**）。
 *
 * 形态与首启引导（OnboardingGuide）同源：**横幅式**、可随时忽略，不拦整个工作台。
 * 差别在于它由 App 在启动时扫一次崩溃转储目录驱动 —— 有**新的** `crash-*.log`
 * 就提示「上次运行可能异常退出」，把问题发现从「用户报」提前到「启动提示」。
 *
 * 三条红线（都对应真实失败模式）：
 *   ① **只读元数据**：横幅只显示文件名/大小/时间，不读转储正文（可能几 MB、含现场数据）；
 *      要正文走「导出诊断包」（后端截尾部 + 脱敏）。
 *   ② **扫描失败 ≠ 没有崩溃**：后端用 `scanError` 区分二者；本组件在只有 scanError、
 *      没有 items 时显示「扫描失败」而非装作一切正常（禁静默假绿）。
 *   ③ **忽略按签名、不是布尔**：`crashSignature` 由 App 存进 localStorage；
 *      出现**新的**转储（名字/时间变了）签名就变 ⇒ 提示重新出现，不会「忽略一次就永久哑掉」。
 *
 * 持久化归 App（与 OnboardingGuide 同一先例）：本组件只发出 `onDismiss`，不碰 localStorage。
 */
import { useState } from 'react'
import { Button } from './ui'
import { fmtDateTime, fmtSize } from '../lib/format'
import type { CrashReport } from '../types'

/**
 * 「同一批崩溃」的稳定签名 —— App 用它做「已忽略」标记的键。
 *
 * 名字 + 修改时间 + 大小三元组：任一变化都意味着**新的一次**崩溃（或文件被改写），
 * 必须重新提示。先 `sort` 再拼，避免后端返回顺序变化被误判成新崩溃。
 */
export function crashSignature(reports: CrashReport[]): string {
  return reports
    .map((r) => `${r.name}@${r.modifiedAt}@${r.sizeBytes}`)
    .sort()
    .join('|')
}

/** 忙碌中的动作（导出 / 打开目录）：同一时刻只允许一个，避免重复触发下载。 */
type Busy = 'export' | 'logs' | null

export function CrashNotice({
  reports,
  scanError,
  onExport,
  onOpenLogs,
  onDismiss,
}: {
  /** 扫到的崩溃转储（后端已按最新在前排序）。空数组 + 无 scanError ⇒ 本组件渲染 null */
  reports: CrashReport[]
  /** 扫描失败的原始原因（在场 = 没扫成功，**不**等于没有崩溃） */
  scanError?: string | null
  /** 导出诊断包（App 负责 blob 下载 + toast） */
  onExport: () => Promise<void>
  /** 打开日志文件夹（App 负责 api.openFolder('logs') + toast） */
  onOpenLogs: () => Promise<void>
  /** 忽略本次提示（App 按签名持久化） */
  onDismiss: () => void
}) {
  const [busy, setBusy] = useState<Busy>(null)

  // 既没有崩溃、也没有扫描错误 ⇒ 无事可提示（App 通常已在外层挡住，这里再兜一层）
  if (!reports.length && !scanError) return null

  const scanning = !reports.length && Boolean(scanError)
  const newest = reports[0]

  const run = async (kind: Exclude<Busy, null>, action: () => Promise<void>) => {
    setBusy(kind)
    try {
      await action()
    } finally {
      setBusy(null)
    }
  }

  return (
    // 【§335 信息架构】原来是**单行 flex-wrap 平铺 5 个元素**（标题 / 细节 / 提示 /
    //   主按钮 / 两个次按钮）⇒ 换行位置由文本长度决定：窄一点时按钮被挤到第二行、
    //   `ml-auto` 也跟着失效，同一块横幅在不同宽度下长得完全不一样。
    //   现改为「左：三段文字竖排 / 右：按钮成组」，文字按层级从上到下读，
    //   按钮不再散落在文字之间（Vercel / Linear 的 banner 都是这个结构）。
    <div
      role="alert"
      aria-label="崩溃记录提示"
      className="mb-4 flex flex-col gap-3 rounded-3 border border-warn/30 bg-warn-soft/70 p-4 md:flex-row md:items-start md:gap-4"
    >
      <div className="flex min-w-0 flex-1 flex-col gap-0.5">
        <span className="t-title text-warn">
          {scanning ? '崩溃记录扫描失败' : '上次运行可能异常退出'}
        </span>
        <span className="t-caption">
          {scanning
            ? `本次启动没能读取日志目录（${scanError}）——这不代表没有崩溃。`
            : `发现 ${reports.length} 个崩溃转储；最新 ${newest.name}`
              + `（${fmtDateTime(newest.modifiedAt)} · ${fmtSize(newest.sizeBytes / (1024 * 1024))}）。`}
        </span>
        <span className="t-xs text-muted2">
          {scanning
            ? '可先打开日志文件夹确认；诊断包仍会带上运行日志与已有转储。'
            : '程序已保留现场；导出诊断包（路径已脱敏）即可发回排查。'}
        </span>
      </div>
      {/* 【§336d · D】窄屏（390px）下「忽略」原来会掉到**第三行单独一行**：
          按钮组是 `flex-wrap`，主按钮 + 次按钮先占满两行宽度，「忽略」被挤到新行
          且左对齐 ⇒ 看起来像一个孤立的小链接，而不是「这次提示的其余两个动作之一」。
          实测证据：`logs/narrow-evidence/before/home.narrow.png`。
          改法：① 窄屏下按钮组**两列网格**（三个按钮排成 2+1，第三格跨列或自然左对齐
          在网格内，视觉上仍成组）；② 「忽略」在窄屏占满剩余整行宽度、与上方按钮同宽，
          不再是个瘦小孤块。宽屏（md+）恢复原来的横排。
          ⚠ 不动任何文案与动作语义：三个按钮仍是同样的三个回调。 */}
      <div className="grid shrink-0 grid-cols-2 gap-2 sm:flex sm:flex-wrap sm:items-center">
        <Button
          variant="primary"
          disabled={busy !== null}
          onClick={() => void run('export', onExport)}
        >
          {busy === 'export' ? '正在打包…' : '导出诊断包'}
        </Button>
        <Button
          variant="quiet"
          disabled={busy !== null}
          onClick={() => void run('logs', onOpenLogs)}
        >
          {busy === 'logs' ? '正在打开…' : '打开日志文件夹'}
        </Button>
        {/* 第三个按钮跨两列 ⇒ 与前两个同宽，视觉上仍在同一组里（不是散落的孤立链接） */}
        <Button variant="quiet" className="col-span-2 sm:col-span-1" disabled={busy !== null} onClick={onDismiss}>
          忽略
        </Button>
      </div>
    </div>
  )
}