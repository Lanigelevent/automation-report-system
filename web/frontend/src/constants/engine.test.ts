// 引擎模式单源（constants/engine）测试 —— 2026-10-17 K4：覆盖率扫描发现该文件 **0%**。
//
// 为什么值得补：它是「com / simulated」这个联合类型的唯一定义处（此前在 types.ts
// 里重复三处）。两侧一致性由 `tools/_verify_engine_modes.py` 守卫，但**前端侧的行为**
// （未知模式怎么回显、空值怎么办）没有任何断言 —— 而这些分支恰好是排障时唯一线索：
// 后端下发了没见过的模式，界面必须原样显示，而不是假装自己认识。
import { describe, expect, it } from 'vitest'

import { ENGINE_LABELS, ENGINE_MODES, engineLabel, isSimulated } from './engine'

describe('引擎模式单源', () => {
  it('标签表覆盖全部模式（漏配会让界面显示英文码）', () => {
    expect(ENGINE_MODES.length).toBeGreaterThan(0)
    for (const m of ENGINE_MODES) {
      expect(ENGINE_LABELS[m]).toBeTruthy()
    }
  })

  it('isSimulated 只认 simulated（判定仍以后端下发字段为准，这里只是展示兜底）', () => {
    expect(isSimulated('simulated')).toBe(true)
    expect(isSimulated('com')).toBe(false)
    expect(isSimulated(null)).toBe(false)
    expect(isSimulated(undefined)).toBe(false)
    expect(isSimulated('unknown-engine')).toBe(false)
  })

  it('engineLabel：已知模式给中文名', () => {
    expect(engineLabel('com')).toBe('WPS 直连')
    expect(engineLabel('simulated')).toBe('沙箱模拟')
  })

  it('⚠ 未知模式原样回显 —— 不隐藏异常，排障时要能看出后端下发了什么', () => {
    expect(engineLabel('engine-from-future')).toBe('engine-from-future')
  })

  it('空值回「未知引擎」（不是空白，也不是编造一个模式名）', () => {
    expect(engineLabel(null)).toBe('未知引擎')
    expect(engineLabel(undefined)).toBe('未知引擎')
    expect(engineLabel('')).toBe('未知引擎')
  })
})
