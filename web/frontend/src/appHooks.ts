import { useCallback, useEffect, useState } from 'react'
import { api } from './lib/api'
import { crashSignature } from './components/CrashNotice'
import type { CrashReport } from './types'

/**
 * 【W2-1 §4.2】首启引导的「已跳过」标记。
 *
 * 只存 localStorage：它是**上手辅助**，不属于报表配置，不该进后端 settings schema
 * （与侧栏折叠、密度同一先例，见 Shell.tsx:61）。隐私模式下读写可能抛错 ⇒ 静默降级：
 * 最多是每次打开都能看到引导（不丢数据、不影响任何运行行为）。
 */
const ONBOARDING_KEY = 'monitor.onboarding.dismissed'

function readOnboardingDismissed(): boolean {
  try {
    return window.localStorage.getItem(ONBOARDING_KEY) === '1'
  } catch {
    return false
  }
}

/**
 * 【W2-5】崩溃提示的「已忽略」标记（只存本机，与首启引导同一先例）。
 *
 * 值 = 那一批崩溃的**签名**（见 CrashNotice.crashSignature），**不是**布尔：
 * 用户忽略的是「这一次」，之后再出现**新的**转储必须重新提示。
 * 隐私模式下读写可能抛错 ⇒ 静默降级（最多每次启动都看到提示，不影响任何运行行为）。
 */
const CRASH_ACK_KEY = 'monitor.crash.ack'

function readCrashAck(): string | null {
  try {
    return window.localStorage.getItem(CRASH_ACK_KEY)
  } catch {
    return null
  }
}

export function useOnboardingDismissed() {
  const [onboardingDismissed, setOnboardingDismissed] = useState(readOnboardingDismissed)
  const dismiss = useCallback(() => {
    setOnboardingDismissed(true)
    try { window.localStorage.setItem(ONBOARDING_KEY, '1') } catch { /* 隐私模式：降级为仅本次隐藏 */ }
  }, [])
  const restore = useCallback(() => {
    setOnboardingDismissed(false)
    try { window.localStorage.removeItem(ONBOARDING_KEY) } catch { /* 隐私模式：本次仍可看 */ }
  }, [])
  return { dismissed: onboardingDismissed, dismiss, restore }
}

export function useCrashReports() {
  /* 【W2-5】启动扫描崩溃转储：只读元数据，**不**与首屏七接口绑在一起 ——
     它失败不该拖垮整页，也不该被当成「没有崩溃」（后端用 scanError 区分）。
     只扫一次（启动语义）；注入/清理文件后刷新界面即可看到新状态。 */
  const [crashReports, setCrashReports] = useState<CrashReport[]>([])
  const [crashScanError, setCrashScanError] = useState<string | null>(null)
  const [crashAck, setCrashAck] = useState<string | null>(readCrashAck)
  useEffect(() => {
    let alive = true
    api.crashReports()
      .then((r) => {
        if (!alive) return
        setCrashReports(r.items ?? [])
        setCrashScanError(r.scanError ?? null)
      })
      .catch(() => { /* 启动提示非关键路径；连接问题由离线横幅统一反馈，不在这里再弹一次 */ })
    return () => { alive = false }
  }, [])

  /** 当前这批崩溃的签名（无崩溃且无扫描错误时为 null ⇒ 不提示）。 */
  const crashSig = crashReports.length
    ? crashSignature(crashReports)
    : crashScanError ? `!${crashScanError}` : null
  const dismissCrash = useCallback(() => {
    if (!crashSig) return
    setCrashAck(crashSig)
    try { window.localStorage.setItem(CRASH_ACK_KEY, crashSig) } catch { /* 隐私模式：仅本次隐藏 */ }
  }, [crashSig])
  return {
    reports: crashReports,
    scanError: crashScanError,
    signature: crashSig,
    dismissed: crashAck,
    dismiss: dismissCrash,
  }
}
