/**
 * 执行引擎模式的**前端单一事实源**（2026-10-16，方案 P1-4）。
 *
 * 为什么要有它：此前 `'com' | 'simulated'` 这个联合类型在 `types.ts` 里**重复出现
 * 三处**（EngineInfo.mode / Task.engine / 别处），新增第三种引擎时只能靠人肉全库搜
 * —— 没有任何机制拦得住漏改。
 *
 * 与后端的关系：后端对应单源在 `web/backend/app/engine_modes.py`。两个进程无法直接
 * import 共享，故由 `tools/_verify_engine_modes.py` 做**双向一致性守卫**：任一侧
 * 多/少一个模式即判红（前端不能只靠注释说"要和后端对齐"）。
 *
 * ⚠ 只放**枚举与展示文案**，不放业务规则（并发上限等属后端职责）—— 前端拿到的是
 * 后端 `/api/system` 下发的 `engine` 字段，不自行推导。
 */

/** 全部引擎模式（顺序即界面展示顺序）。新增引擎**只改这一行**。 */
export const ENGINE_MODES = ['com', 'simulated'] as const

/** 引擎模式联合类型（由数组派生，避免与上面各写一份而漂移）。 */
export type EngineMode = (typeof ENGINE_MODES)[number]

/** 模式 → 面向用户的名称（与后端注册表的 label 同义，供界面/提示复用）。 */
export const ENGINE_LABELS: Record<EngineMode, string> = {
  com: 'WPS 直连',
  simulated: '沙箱模拟',
}

/** 该模式是否沙箱模拟（**仅作展示兜底**；判定仍以后端下发的 `simulated` 字段为准）。 */
export function isSimulated(mode: string | null | undefined): boolean {
  return mode === 'simulated'
}

/** 取展示名；未知模式原样回显（不隐藏异常，便于排障时看出后端下发了什么）。 */
export function engineLabel(mode: string | null | undefined): string {
  if (mode && (ENGINE_MODES as readonly string[]).includes(mode)) {
    return ENGINE_LABELS[mode as EngineMode]
  }
  return mode || '未知引擎'
}
