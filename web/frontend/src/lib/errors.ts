/** catch 的 unknown 统一取文案（2026-10-07 审查低#6 收口）：
 *  `(e as Error).message` 强转在 rejection 非 Error 实例时得到 undefined。
 *  全库统一走本函数，绝不直接强转。
 *  独立成模块（不在 lib/api）的原因：错误文案格式化不是 API 职责，
 *  且测试常用 vi.mock 整体替换 lib/api —— 放同一模块会逼着每个测试工厂
 *  重复实现这个工具函数。 */
export function errorMessage(e: unknown): string {
  if (e instanceof Error) return e.message
  if (typeof e === 'string') return e
  try {
    return JSON.stringify(e)
  } catch {
    return String(e)
  }
}
