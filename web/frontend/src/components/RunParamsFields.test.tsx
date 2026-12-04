// RunParamsFields · 每个运行参数字段都能正确写回父级（2026-10-17 L2 补测）。
//
// 为什么补：K3 把它从 ImportData 配置卡里抽出来时，页面级测试只渲染、**从不触发**
// 这些字段的 onChange —— 覆盖率显示 7 个 onChange 全部未被触达（funcs 22%）。
// 这类缺口很隐蔽：字段"看着在页面上"，但谁也没验证过改它到底会写回哪个键。
// 一旦 onChange 里的键名写错（例如把 sleepScale 写进 rounds），界面照旧渲染、
// 用户改完看不到任何异常，只有行为悄悄错。
import { describe, expect, it, vi } from 'vitest'
import { fireEvent, screen } from '@testing-library/react'

import { RunParamsFields } from './RunParamsFields'
import { renderWithProviders } from '../test/helpers'
import type { RunParams } from '../types'

const BASE: RunParams = {
  rounds: 1,
  exportPdf: false,
  pdfMode: 'com',
  recalcMode: 'full',
  sleepScale: 1,
  macro: 'MF_AppendData',
  dailyPath: null,
  pdfPath: null,
  pdfAppendDate: false, randomSeed: 0,
}

function render(params: Partial<RunParams> = {}) {
  const onSave = vi.fn()
  renderWithProviders(<RunParamsFields runParams={{ ...BASE, ...params }} onSave={onSave} />)
  return onSave
}

describe('RunParamsFields · 字段 → patch 键一一对应', () => {
  it('轮数 K → onSave({rounds})', () => {
    const onSave = render()
    fireEvent.change(screen.getByLabelText('逐轮轮数 K'), { target: { value: '5' } })
    expect(onSave).toHaveBeenCalledWith({ rounds: 5 })
  })

  it('导出 PDF 开关 → onSave({exportPdf})', () => {
    const onSave = render({ dailyPath: 'D:/交付/日报表.xlsx' })
    fireEvent.click(screen.getByLabelText('运行后自动导出报表 PDF'))
    expect(onSave).toHaveBeenCalledWith({ exportPdf: true })
  })

  it('追加查询日期开关 → onSave({pdfAppendDate})', () => {
    const onSave = render({ exportPdf: true, dailyPath: 'D:/交付/日报表.xlsx' })
    fireEvent.click(screen.getByLabelText('PDF 文件名追加查询日期'))
    expect(onSave).toHaveBeenCalledWith({ pdfAppendDate: true })
  })

  it('等待系数 / 宏名 / PDF 路径 → 各自的键（含空串转 null 的口径）', () => {
    const onSave = render({ pdfPath: 'D:/旧路径.pdf' })
    fireEvent.change(screen.getByLabelText('等待时间系数'), { target: { value: '0.3' } })
    expect(onSave).toHaveBeenCalledWith({ sleepScale: 0.3 })
    fireEvent.change(screen.getByLabelText('执行宏名'), { target: { value: 'MF_Other' } })
    expect(onSave).toHaveBeenCalledWith({ macro: 'MF_Other' })
    // 清空 PDF 路径必须写回 null（空串会被后端当成"指定到空路径"）
    fireEvent.change(screen.getByLabelText('PDF 保存路径（留空 = 落到数据目录）'),
                     { target: { value: '' } })
    expect(onSave).toHaveBeenCalledWith({ pdfPath: null })
  })
})

describe('RunParamsFields · 联动与前置校验（PDF 依赖日报表）', () => {
  it('未选日报表：两个 PDF 开关都禁用，并说明原因', () => {
    render({ dailyPath: null })
    expect((screen.getByLabelText('运行后自动导出报表 PDF') as HTMLInputElement).disabled).toBe(true)
    expect((screen.getByLabelText('PDF 文件名追加查询日期') as HTMLInputElement).disabled).toBe(true)
    expect(screen.getByText(/依赖日报表工作簿/)).toBeTruthy()
  })

  it('选了日报表：开关可用，依赖提示消失', () => {
    render({ dailyPath: 'D:/交付/日报表.xlsx' })
    expect((screen.getByLabelText('运行后自动导出报表 PDF') as HTMLInputElement).disabled).toBe(false)
    expect(screen.queryByText(/依赖日报表工作簿/)).toBeNull()
  })

  it('导出方式仅在勾了导出 PDF 时出现；切换 → onSave({pdfMode})', () => {
    const onSave = render({ exportPdf: false })
    expect(screen.queryByLabelText('PDF 导出方式')).toBeNull()

    const onSave2 = render({ exportPdf: true, dailyPath: 'D:/交付/日报表.xlsx' })
    fireEvent.click(screen.getByRole('tab', { name: /WPS 原生对话框/ }))
    expect(onSave2).toHaveBeenCalledWith({ pdfMode: 'dialog' })
    expect(onSave).not.toHaveBeenCalled()
  })

  it('联动刷新强度 → onSave({recalcMode})', () => {
    const onSave = render()
    fireEvent.click(screen.getByRole('tab', { name: /minimal 跳过/ }))
    expect(onSave).toHaveBeenCalledWith({ recalcMode: 'minimal' })
  })
})

describe('RunParamsFields · 「这次跑哪种模式」必须提前说清', () => {
  it('逐轮模式（K≥2 + 导出 PDF + 有日报表）→ 说明第几轮、附带轮数', () => {
    render({ rounds: 3, exportPdf: true, dailyPath: 'D:/交付/日报表.xlsx' })
    expect(screen.getByText(/将按「逐轮模式」运行：追加 3 轮/)).toBeTruthy()
  })

  it('⚠ 单趟模式且 K≥2 却缺日报表 → 明确点出「无法进入逐轮模式」', () => {
    render({ rounds: 3, exportPdf: true, dailyPath: null })
    expect(screen.getByText(/将按「单趟模式」运行/)).toBeTruthy()
    expect(screen.getByText(/无法进入逐轮模式/)).toBeTruthy()
  })
})
