import { describe, expect, it } from 'vitest'
import type { PointGroupItem } from '../types'
import {
  bulkFill, clearPoint, describeChange, filterPoints, nextTabIndex, pageSlice, parseField, rowKey,
  sameAsOrigin, pickItem, withEdit,
} from './pointsLogic'

function pt(pointId: string, over: Partial<PointGroupItem> = {}): PointGroupItem {
  return {
    pointId, block: 0, rows: [2], subKeys: [''], label: pointId,
    merged: false, rowCount: 1, initValue: null,
    noiseMin: null, noiseMax: null, alarm: null, step: null,
    ...over,
  }
}

describe('逐测点参数编辑逻辑', () => {
  it('rowKey 用 JSON 串：点号含分隔符也不会和另一个测点撞键', () => {
    const a = pt('A|0|B')
    const b = pt('A', { block: 0 })
    expect(rowKey('表', a)).not.toBe(rowKey('表', b))
    expect(rowKey('表', a)).toBe(rowKey('表', pt('A|0|B')))
  })

  it('parseField：空串 = 不覆盖；NaN / Infinity 一律拒绝', () => {
    expect(parseField('')).toEqual({ value: null, error: null })
    expect(parseField('  ')).toEqual({ value: null, error: null })
    expect(parseField('-0.5')).toEqual({ value: -0.5, error: null })
    expect(parseField('abc').error).toBeTruthy()
    expect(parseField('Infinity').error).toBeTruthy()
    expect(parseField('1e999').error).toBeTruthy()
  })

  it('withEdit：改回原值就把该点从改动表里删掉（不提交 = 不改动）', () => {
    const p = pt('P1')
    const k = rowKey('表', p)
    const e1 = withEdit({}, k, p, '表', 'alarm', 20)
    expect(e1[k].alarm).toBe(20)
    const e2 = withEdit(e1, k, p, '表', 'alarm', null)
    expect(e2[k]).toBeUndefined()
    expect(Object.keys(e2)).toHaveLength(0)
  })

  it('withEdit 只改目标字段，其它字段不丢', () => {
    const p = pt('P1', { noiseMin: -1 })
    const k = rowKey('表', p)
    const e1 = withEdit({}, k, p, '表', 'noiseMax', 1)
    const e2 = withEdit(e1, k, p, '表', 'alarm', 30)
    expect(e2[k].noiseMin).toBe(-1)
    expect(e2[k].noiseMax).toBe(1)
    expect(e2[k].alarm).toBe(30)
    expect(sameAsOrigin(pickItem(p, '表'), p)).toBe(true)
  })

  it('bulkFill 默认只填空的点：已经精心设好的值不被无声盖掉', () => {
    const points = [pt('A'), pt('B', { alarm: 12 }), pt('C', { noiseMin: -3 })]
    const filled = bulkFill(points, '表', { alarm: 30, noiseMin: -1 }, true)
    expect(filled[rowKey('表', points[0])].alarm).toBe(30)
    expect(filled[rowKey('表', points[0])].noiseMin).toBe(-1)
    // 逐字段判断空白：B 已有 alarm ⇒ 保留 12，但它的 noiseMin 是空 ⇒ 仍被填
    expect(filled[rowKey('表', points[1])].alarm).toBe(12)
    expect(filled[rowKey('表', points[1])].noiseMin).toBe(-1)
    expect(filled[rowKey('表', points[2])].alarm).toBe(30)
    expect(filled[rowKey('表', points[2])].noiseMin).toBe(-3)
  })

  it('filterPoints 按点号/副键搜索，并能只看已配置', () => {
    const points = [pt('D1-1'), pt('D1-2', { alarm: 20 }), pt('Z-01', { subKeys: ['5'], merged: true })]
    expect(filterPoints(points, '表', {}, 'd1', false).map((p) => p.pointId))
      .toEqual(['D1-1', 'D1-2'])
    expect(filterPoints(points, '表', {}, '5', false).map((p) => p.pointId))
      .toEqual(['Z-01'])
    expect(filterPoints(points, '表', {}, '', true).map((p) => p.pointId))
      .toEqual(['D1-2'])
    // 改动但还没保存，也算「已配置」
    const edits = withEdit({}, rowKey('表', points[0]), points[0], '表', 'alarm', 9)
    expect(filterPoints(points, '表', edits, '', true)).toHaveLength(2)
  })

  it('clearPoint 一次撤销该点四项覆盖；本来就没有覆盖则不制造改动', () => {
    const p = pt('P1', { noiseMin: -1, noiseMax: 1, alarm: 20, step: 0.5 })
    const k = rowKey('表', p)
    const e = clearPoint({}, k, p, '表')
    expect(e[k]).toEqual({
      sheet: '表', block: 0, pointId: 'P1',
      noiseMin: null, noiseMax: null, alarm: null, step: null,
    })
    expect(Object.keys(clearPoint({}, rowKey('表', pt('P2')), pt('P2'), '表'))).toHaveLength(0)
  })

  it('nextTabIndex：方向键循环、Home/End 跳两端，无关按键返回 null', () => {
    expect(nextTabIndex(1, 'ArrowRight', 3)).toBe(2)
    expect(nextTabIndex(2, 'ArrowRight', 3)).toBe(0)
    expect(nextTabIndex(0, 'ArrowLeft', 3)).toBe(2)
    expect(nextTabIndex(0, 'ArrowDown', 3)).toBe(1)
    expect(nextTabIndex(1, 'Home', 3)).toBe(0)
    expect(nextTabIndex(1, 'End', 3)).toBe(2)
    expect(nextTabIndex(1, 'Enter', 3)).toBeNull()
    expect(nextTabIndex(0, 'ArrowRight', 0)).toBeNull()
  })

  it('describeChange 说清空了哪个字段、改成了什么', () => {
    const p = pt('P1', { alarm: 20 })
    const cur = { ...pickItem(p, '表'), alarm: 35 }
    expect(describeChange(p, cur)).toContain('报警线 20 → 35')
  })

  it('pageSlice：越界页码钳到最后一页；0 = 全部；空列表不崩', () => {
    const items = Array.from({ length: 250 }, (_, i) => pt(`P${i + 1}`))
    const p1 = pageSlice(items, 0, 100)
    expect([p1.items.length, p1.page, p1.pages, p1.start, p1.end]).toEqual([100, 0, 3, 0, 100])
    const p3 = pageSlice(items, 2, 100)
    expect([p3.items.length, p3.start, p3.end]).toEqual([50, 200, 250])
    // 筛选后只剩 30 行，旧页码 2 必须钳回 0（否则用户停在空白页）
    const clamped = pageSlice(items.slice(0, 30), 2, 100)
    expect([clamped.page, clamped.pages, clamped.items.length]).toEqual([0, 1, 30])
    const all = pageSlice(items, 9, 0)
    expect([all.page, all.pages, all.items.length]).toEqual([0, 1, 250])
    const empty = pageSlice([] as ReturnType<typeof pt>[], 5, 100)
    expect([empty.page, empty.pages, empty.items.length, empty.end]).toEqual([0, 1, 0, 0])
  })
})
