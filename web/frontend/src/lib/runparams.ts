import type { RunParams } from '../types'

/**
 * 报表生成参数的默认值 —— 与桌面版面板、以及后端 §6.1 的归一默认值**三处一致**。
 * 改这里必须同步 `web/backend/app/api/common.py::_clean_run_params`
 * （该模块已从 app.py 拆出为 api/ 包），否则"界面显示的默认"与"实际跑的默认"
 * 会不一致（用户看不出来，但结果不同）。
 *
 * ⚠ 光靠注释约定不够：两端"各测各的"会让分歧溜过去。曾出现前端把
 * `sleepScale=0` 静默改成 1.0、而前端明确 0 合法，两侧测试却都全绿。
 * 现由 `web/backend/tests/test_api_contract.py::
 * test_frontend_run_params_contract_matches_backend` 实跑比对两侧输出来钉死。
 */
export const DEFAULT_RUN_PARAMS: RunParams = {
  rounds: 1,
  exportPdf: false,
  pdfMode: 'com',
  recalcMode: 'full',
  sleepScale: 1.0,
  // 维护·诊断：默认 0（真随机）。归一与后端 coerce_seed 对齐：
  // 非整数/负数/超界一律回落 0，绝不静默当成某个种子。
  randomSeed: 0,
  macro: '一键合并执行',
  dailyPath: null,
  pdfPath: null,
  pdfAppendDate: true,
  randomParams: {},
}

/**
 * 轮数上限 —— 必须与后端 `monitor_tool.core.constants.ROUNDS_MAX` **数值相同**。
 * 后端会把超上限的 rounds **钳制**（不是回落 1），前端原样不钳 ⇒ 用户在 Web 界面
 * 填 400，界面显示 400，实际只跑 365，且无从察觉。
 * 两侧一致性由 `web/backend/tests/test_api_contract.py::
 * test_frontend_run_params_contract_matches_backend` 实跑比对钉死。
 */
export const ROUNDS_MAX = 365

/** 与后端同口径的归一：非法值一律回落默认，绝不因为一个坏值中断 */
export function normalizeRunParams(raw?: Partial<RunParams> | null): RunParams {
  const r = raw || {}
  const n = Number(r.rounds)
  const s = Number(r.sleepScale)
  return {
    ...DEFAULT_RUN_PARAMS,
    rounds: Number.isFinite(n) && n >= 1
      ? Math.min(Math.floor(n), ROUNDS_MAX)
      : DEFAULT_RUN_PARAMS.rounds,
    // 【P1-4 修复】与后端 `core.run_params.coerce_sleep_scale(lo=0, hi=10)` 对齐：
    // 合法域是 **[0, 10]**，而 **0 是合法值（= 不等待）**。原写成 `s > 0`，把用户
    // 显式设的 0 静默改写成 1.0 —— 界面输入框当场显示 1.0、无任何提示，用户以为
    // 调速没生效而后端其实也没收到 0，属"静默不生效"（后端 engine.py 专门为此写过
    // 注释解释为什么不能用 `or 1.0` 吞掉 0）。
    // inf/nan 仍必须回落（后端同为回落）：前者令线程永久挂起。
    sleepScale: Number.isFinite(s) && s >= 0 && s <= 10 ? s : DEFAULT_RUN_PARAMS.sleepScale,
    randomSeed:
      Number.isInteger(Number(r.randomSeed)) && Number(r.randomSeed) >= 0
        ? Number(r.randomSeed)
        : DEFAULT_RUN_PARAMS.randomSeed,
    exportPdf: Boolean(r.exportPdf),
    pdfMode: r.pdfMode === 'dialog' ? 'dialog' : 'com',
    recalcMode: r.recalcMode === 'auto' || r.recalcMode === 'minimal' ? r.recalcMode : 'full',
    macro: (r.macro || '').trim() || DEFAULT_RUN_PARAMS.macro,
    dailyPath: r.dailyPath || null,
    pdfPath: r.pdfPath || null,
    pdfAppendDate: r.pdfAppendDate === undefined ? true : Boolean(r.pdfAppendDate),
    randomParams: normalizeRandomParams(r.randomParams),
  }
}

/** 是否满足「逐轮模式」的触发条件（FR-05）：K≥2 且导出 PDF 且日报表可用 */
export function isPerRound(p: RunParams): boolean {
  return p.rounds >= 2 && p.exportPdf && Boolean(p.dailyPath)
}

/**
 * 「新增列取值」参数的归一：{表名: {token: 数值}}。
 * 与后端 `api._clean_random_params` **同口径**：非对象/非有限数一律丢弃，绝不因一个坏值中断。
 * 双端同口径是刻意的 —— 否则"界面显示的值"与"真正写回模板的值"会不一致，而且看不出来。
 */
export function normalizeRandomParams(
  raw?: Record<string, Record<string, number>> | null,
): Record<string, Record<string, number>> {
  const out: Record<string, Record<string, number>> = {}
  if (!raw || typeof raw !== 'object') return out
  for (const [sheet, params] of Object.entries(raw)) {
    if (!sheet.trim() || !params || typeof params !== 'object') continue
    const clean: Record<string, number> = {}
    for (const [token, val] of Object.entries(params)) {
      const f = Number(val)
      if (!token.trim() || !Number.isFinite(f)) continue
      clean[token] = f
    }
    if (Object.keys(clean).length) out[sheet] = clean
  }
  return out
}

/** 每表参数的语义校验（下限 > 上限会产出范围异常的取值）：返回问题列表，空为通过 */
export function randomParamsProblem(values: Record<string, Record<string, number>>): string[] {
  const out: string[] = []
  for (const [sheet, p] of Object.entries(values || {})) {
    const low = 'min' in p ? p.min : 'NoiseMin' in p ? p.NoiseMin : undefined
    const high = 'max' in p ? p.max : 'NoiseMax' in p ? p.NoiseMax : undefined
    if (low !== undefined && high !== undefined && low > high) {
      out.push(`${sheet} 的下限(${low})大于上限(${high})`)
    }
  }
  return out
}
