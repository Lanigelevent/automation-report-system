import { useCallback, useEffect, useRef, useState } from 'react'
import { api } from '../lib/api'
import { errorMessage } from '../lib/errors'
import { normalizeRunParams } from '../lib/runparams'
import { useToast } from '../toast'
import type { RunParams, Settings, SharedDataKey, TemplateItem } from '../types'

/** 导入页的报表生成参数镜像 + 日报表模板拉取（2026-12-30 自 ImportData.tsx 抽出，纯搬移）。
 *
 * 单一真源在后端 settings.runParams；本地 state 只是镜像，改一次存一次（400ms 去抖）。
 * 卸载时若仍有未提交编辑必须补发一次（否则静默丢数据）。
 */
export function useImportRunParams(
  settings: Settings | null | undefined,
  onChanged: (scope?: SharedDataKey[]) => void,
) {
  const toast = useToast()
  // —— 报表生成参数（B1 批）——
  // 单一真源在后端 settings.runParams；本地 state 只是它的镜像，改一次存一次。
  const [runParams, setRunParams] = useState<RunParams>(() => normalizeRunParams(settings?.runParams))
  const [dailyTemplates, setDailyTemplates] = useState<TemplateItem[]>([])
  const [dailyErr, setDailyErr] = useState<string | null>(null)
  // 最新值的旁路：save() 要拿到「本次改动前」的值来合并，必须避免闭包里的过期引用
  const rpRef = useRef(runParams)

  // 后端 settings 加载完成后（App 的 data 变化）把镜像同步过来。
  // 若用户此刻正在本页改参数，后到的旧值会覆盖 —— 用 dirtyRef 挡住这种回灌。
  const dirtyRef = useRef(false)
  useEffect(() => {
    if (dirtyRef.current) return
    const next = normalizeRunParams(settings?.runParams)
    rpRef.current = next
    setRunParams(next)
  }, [settings])

  // 日报表要单独按 kind=daily 拉一次：AppData.templates 是汇总表口径（FR-01），
  // 混在一起会让「日报表」下拉里出现汇总表。
  // 【2026-12-25 审查轮】重扫模板时也重新拉一次（原只在挂载拉一次 ⇒ 新放进的日报表
  // 或首次失败后无法在页内恢复，只能刷新整页）。序号防旧响应覆盖新结果。
  const dailyReqRef = useRef(0)
  const refreshDailyTemplates = useCallback(() => {
    const seq = ++dailyReqRef.current
    api.templates('daily')
      .then((r) => {
        if (dailyReqRef.current !== seq) return
        setDailyTemplates(r.items); setDailyErr(null)
      })
      .catch((err) => {
        if (dailyReqRef.current !== seq) return
        setDailyTemplates([]); setDailyErr(errorMessage(err))
      })
  }, [])
  useEffect(() => {
    refreshDailyTemplates()
    return () => { dailyReqRef.current += 1 }
  }, [refreshDailyTemplates])

  /**
   * 改一项 → 本地立即回显（不卡输入）→ 归一 → 落库 → 让 App 重新拉一次。
   * 副作用不放进 setState 的 updater：updater 必须是纯函数（StrictMode 会调两次），
   * 否则一次改动会打两次 PATCH。
   */
  // 2026-10-04 R1 修复 F4：PATCH 去抖 400ms（trailing）。此前每个按键 = 1 次 PATCH
  // + 1 次全站重拉（App useAsync 并发 7 个 GET），输入「执行宏名」6 个字符 = 42 个
  // 请求；且连续 PATCH 无序返回时镜像同步可能用旧响应覆盖用户正在输入的值。
  // 本地回显保持即时（rpRef + setRunParams 同步），只有落库被去抖。
  const saveTimerRef = useRef<number | null>(null)
  const save = useCallback((patch: Partial<RunParams>) => {
    const next = normalizeRunParams({ ...rpRef.current, ...patch })
    rpRef.current = next
    setRunParams(next)
    dirtyRef.current = true
    if (saveTimerRef.current !== null) window.clearTimeout(saveTimerRef.current)
    saveTimerRef.current = window.setTimeout(() => {
      saveTimerRef.current = null
      // `dirtyRef` 的语义是「**有未提交给后端的编辑**」⇒ 提交动作一发生就清。
      // 原实现把它写在请求的 `.finally` 里（响应回来才清），有两个后果：
      //   ① 重复补发：慢网络下 PATCH 已发出但未 resolve 时用户关页面/切页 ⇒ dirty
      //      仍为真 ⇒ cleanup 又补发一次（CI run 2859 的 `expected 1, got 2` 就是这个）；
      //   ② 🔴 **静默丢数据**：改 A → PATCH_A 在飞 → 改 B（dirty=true）→ A 的
      //      `.finally` 把 dirty 清掉（B 未提交却被标记为已提交）→ 卸载认为干净 ⇒
      //      不补发 ⇒ B 的编辑永久丢失且无任何提示。
      // 判据：`ImportData.test.tsx` 的「前一次 PATCH 还没回来时又改了参数…」。
      dirtyRef.current = false
      api.patchSettings({ runParams: rpRef.current })
        .then(() => onChanged(['settings']))  // 只动了 runParams（M9 定向重拉）
        .catch((err) => toast.show(`参数未保存：${errorMessage(err)}`, 'error'))
    }, 400)
  }, [onChanged, toast])

  // 卸载时：未触发的去抖定时器**不能只是清掉**。
  // 审查低#6 的原意是"卸载后不该再偷偷 PATCH + 触发全站重拉"，但"清掉定时器"
  // 同时也把**最后一次编辑一起扔了**：用户在 400ms 内改完就走，那次 PATCH 永不
  // 发出，本地镜像 rpRef 也随组件销毁 —— 界面显示的值与落库值就此分叉，且无任何提示
  // （静默丢数据）。现改为：脏了就**立刻补发一次**，干净才真正丢弃。
  useEffect(() => () => {
    if (saveTimerRef.current !== null) window.clearTimeout(saveTimerRef.current)
    if (!dirtyRef.current) return
    dirtyRef.current = false
    // 注意：这是在组件卸载后发出的请求，promise 仍会 resolve —— 故 onChanged /
    // toast 都取自 cleanup 闭包当刻的引用（父组件的稳定引用），不会再触碰本组件状态。
    api.patchSettings({ runParams: rpRef.current })
      .then(() => onChanged(['settings']))
      .catch((err) => toast.show(`参数未保存：${errorMessage(err)}`, 'error'))
  }, [onChanged, toast])

  return { runParams, save, dailyTemplates, dailyErr, refreshDailyTemplates }
}
