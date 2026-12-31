import { useEffect, useRef, useState } from 'react'
import type { TemplateItem } from '../types'

/** 导入页模板选中与侧栏模板意图消费（2026-12-30 自 ImportData.tsx 抽出，纯搬移）。 */
export function useImportTemplateSelection(
  templates: TemplateItem[],
  templateIntent: string | null | undefined,
  onIntentHandled: (() => void) | undefined,
): [string, (id: string) => void] {
  const [templateId, setTemplateId] = useState(templates[0]?.id ?? '')
  // ⚠ 模板自动选中必须放在 effect 里，不能只靠 useState 的初值。
  // 首帧 data.templates 还是空的（异步加载），初值算出来是 ''，而 useState 的
  // 初始化函数**只跑一次** → 数据到了也不会补上，下拉永远停在「（未选择）」。
  // 后果不只是难看：配置面板出不来、needTemplate 在真实 COM 模式会误报
  // 「未选模板时无法创建生成任务」，而实际 createFrom 用的是 templates[0]。
  // 只自动选一次：用户手动选了「（未选择）」之后不再被强行改回去。
  const autoPicked = useRef(false)
  useEffect(() => {
    if (!templates.length) return
    if (!autoPicked.current) {
      autoPicked.current = true
      if (!templateId) {
        setTemplateId(templates[0].id)
        return
      }
    }
    // 选中的模板在重扫后消失了 → 回落第一个，避免下拉显示空白却仍按旧 id 建任务
    if (templateId && !templates.some((t) => t.id === templateId)) setTemplateId(templates[0].id)
  }, [templates, templateId])

  // 侧栏点模板带进来的意图：选中它并立刻清空，避免下次进页面被旧意图改回去。
  useEffect(() => {
    if (!templateIntent) return
    if (templates.some((t) => t.id === templateIntent)) {
      autoPicked.current = true
      setTemplateId(templateIntent)
    }
    onIntentHandled?.()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [templateIntent])

  return [templateId, setTemplateId]
}
