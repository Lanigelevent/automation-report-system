import {
  useCallback, useMemo, useRef, useState,
  type KeyboardEvent as ReactKeyboardEvent,
} from 'react'

/**
 * 历史曲线（P3-13 Phase 2）：手写 SVG 折线图。
 *
 * 为什么不引图表库：本图只需折线 + 坐标轴 + 阈值线 + 悬浮提示，手写约 200 行且零依赖。
 *   （产物体积的**单一事实源**在 ``tools/_verify_bundle_budget.py``：预算 / 实测基线 /
 *   口径都在那里，判据是 ``tests/test_perf_budget.py``。此处**故意不写数字** ——
 *   §129 轮台账 N9 的案情就是「注释里抄一个数、判据里另一个数」，两处必然再漂。）
 * 主题适配：颜色走 CSS 变量（--c-*），深浅两主题共用。
 * 三个坑（目视 QA / 实测抓获）：
 *   ① 必须走 style 而非 fill=/stroke= 属性——Chromium 对 SVG 表现属性里的 var()
 *      一律按无效处理，整图退化成黑填充/无描边；
 *   ② 主题变量存的是裸 RGB 通道三元组（如 "34 35 39"），必须包 rgb(var(--c-*))；
 *   ③ 系列配色取**原 series 数组的下标**（不是过滤后的 visible）——否则隐藏一个
 *      系列会让后面所有系列换色，用户会以为"曲线被别人顶了位"。
 *
 * 性能口径（2026-11-13）：
 *   · 路径串按 [visible, dates, 量程] memo —— 悬停移动只改十字线，不该重算
 *     全部折线（400 点抽稀后仍是几十段 path 字符串拼接）；
 *   · 系列配色经 id→下标 映射 O(1) 取，不用 indexOf（n 个系列就是 n² 次扫描）；
 *   · 键盘可探索（tabIndex + 方向键）：鼠标不是唯一的读数方式，悬停态与键盘
 *     共用同一份 hoverIdx —— 两条输入路径不各存一份状态。
 */

export interface ChartSeries {
  id: string
  name: string
  /** 与 dates 等长；null = 缺失（断线） */
  values: (number | null)[]
  initial?: number | null
}

const PALETTE = [
  '#4e79a7', '#f28e2b', '#e15759', '#76b7b2', '#59a14f',
  '#b07aa1', '#edc949', '#ff9da7', '#9c755f', '#86bcb6',
  '#d37295', '#5f7d8c', '#8cd17d', '#e7ba52',
]

const W = 900
const H = 420
const PAD = { l: 56, r: 16, t: 16, b: 36 }

export function LineChart({ dates, series, hidden, onToggle, thresholdMm, label }: {
  dates: string[]
  series: ChartSeries[]
  hidden: Set<string>
  onToggle: (id: string) => void
  thresholdMm?: number | null
  label: string
}) {
  const [hoverIdx, setHoverIdx] = useState<number | null>(null)
  const svgRef = useRef<SVGSVGElement | null>(null)
  const visible = series.filter((s) => !hidden.has(s.id))

  // 量程只跟数据走：阈值若撑量程，7mm 的真实数据对 30mm 阈值会被压成
  // 一条看不出趋势的直线（目视 QA 抓获）。阈值线仅在量程内绘制，
  // 量程外如实标注（设置页改阈值到量程内即恢复虚线）。
  const { yMin, yMax } = useMemo(() => {
    let lo = Infinity
    let hi = -Infinity
    for (const s of visible) {
      if (s.initial != null) { lo = Math.min(lo, s.initial); hi = Math.max(hi, s.initial) }
      for (const v of s.values) {
        if (v == null) continue
        lo = Math.min(lo, v)
        hi = Math.max(hi, v)
      }
    }
    if (!Number.isFinite(lo)) { lo = 0; hi = 1 }
    const span = Math.max(hi - lo, 0.5)
    const pad = span * 0.08
    return { yMin: lo - pad, yMax: hi + pad }
  }, [visible])

  const xOf = (i: number) =>
    PAD.l + (dates.length <= 1 ? (W - PAD.l - PAD.r) / 2 : (i / (dates.length - 1)) * (W - PAD.l - PAD.r))
  const yOf = (v: number) =>
    PAD.t + (1 - (v - yMin) / (yMax - yMin)) * (H - PAD.t - PAD.b)

  // 单系列超 400 点等距抽稀（形态不变；悬浮仍用全量索引）
  const stride = Math.max(1, Math.ceil(dates.length / 400))

  /**
   * 系列 id ⇒ 原数组下标（配色按它取，隐藏系列不挪动别人的颜色）。
   * 渲染期每次新建很便宜（n 是个位数），但 indexOf 放进渲染循环就是 n²。
   */
  const colorIndexOf = useMemo(() => {
    const m = new Map<string, number>()
    series.forEach((s, i) => m.set(s.id, i))
    return m
  }, [series])
  const colorOf = (s: ChartSeries): string =>
    PALETTE[(colorIndexOf.get(s.id) ?? 0) % PALETTE.length]

  const tickIdx = useMemo(() => {
    const n = dates.length
    if (n === 0) return []
    if (n <= 6) return dates.map((_, i) => i)
    return [0, Math.floor(n / 2), n - 1]
  }, [dates])

  const yTicks = useMemo(
    () => Array.from({ length: 5 }, (_, i) => yMin + ((yMax - yMin) * i) / 4),
    [yMin, yMax],
  )

  /**
   * 折线路径串：只在「数据 / 显隐 / 量程」变化时重算。
   * 悬停移动只动十字线，不进这里 —— 否则每次 mousemove 都要把几十段 path
   * 字符串重新拼一遍（400 点抽稀后每系列仍是几十个点）。
   */
  const paths = useMemo(() => visible.map((s) => {
    const color = colorOf(s)
    const segs: string[] = []
    let cur = ''
    for (let i = 0; i < dates.length; i++) {
      const v = s.values[i]
      if (i % stride !== 0 && i !== dates.length - 1) continue
      if (v == null) { if (cur) { segs.push(cur); cur = '' } continue }
      cur += (cur ? ' L' : 'M') + `${xOf(i).toFixed(1)} ${yOf(v).toFixed(1)}`
    }
    if (cur) segs.push(cur)
    return { id: s.id, color, segs }
    // xOf/yOf 是纯函数（只依赖上面的量程与 PAD 常量），量程已在依赖里
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }), [visible, dates, yMin, yMax, stride, colorIndexOf])

  const fmtVal = (v: number) => (Math.abs(v) >= 100 ? v.toFixed(0) : v.toFixed(2))
  const fmtDate = (iso: string) => iso.slice(2)

  /** 鼠标 x ⇒ 数据下标（越界钳住；空数据返回 null）。 */
  const idxFromClientX = useCallback((clientX: number): number | null => {
    const svg = svgRef.current
    if (!svg || dates.length === 0) return null
    const rect = svg.getBoundingClientRect()
    if (!rect.width) return null
    const rel = ((clientX - rect.left) / rect.width) * W
    const i = Math.round(((rel - PAD.l) / (W - PAD.l - PAD.r)) * (dates.length - 1))
    return Math.min(dates.length - 1, Math.max(0, i))
  }, [dates.length])

  /** 键盘探索：与鼠标共用 hoverIdx（不另存一份"键盘选中"状态）。
   *  进入语义：从「未选中」按右键落在**第一个**点，按左键落在**最后一个**点 ——
   *  等价于光标从对应一端进入序列；不会一上来就跳过第一个点。 */
  const onKeyDown = useCallback((e: ReactKeyboardEvent<SVGSVGElement>) => {
    if (!dates.length) return
    const cur = hoverIdx
    let next: number | null = null
    if (e.key === 'ArrowRight') next = cur === null ? 0 : Math.min(dates.length - 1, cur + 1)
    else if (e.key === 'ArrowLeft') next = cur === null ? dates.length - 1 : Math.max(0, cur - 1)
    else if (e.key === 'Home') next = 0
    else if (e.key === 'End') next = dates.length - 1
    else if (e.key === 'Escape') { setHoverIdx(null); return }
    if (next === null) return
    e.preventDefault()
    setHoverIdx(next)
  }, [dates.length, hoverIdx])

  return (
    <div>
      <svg
        ref={svgRef}
        viewBox={`0 0 ${W} ${H}`}
        role="img"
        aria-label={label}
        // 键盘可探索（2026-11-13）：方向键移动十字线，Home/End 跳两端，Esc 收起。
        // 焦点环由全局 :focus-visible 提供；读数同步进下方「已选日期」一行，
        // 键盘用户不依赖"看见"tooltip 也能拿到数值。
        tabIndex={0}
        onKeyDown={onKeyDown}
        className="w-full"
        onMouseMove={(e) => {
          const i = idxFromClientX(e.clientX)
          if (i !== null) setHoverIdx(i)
        }}
        onMouseLeave={() => setHoverIdx(null)}
      >
        {yTicks.map((v, i) => (
          <g key={i}>
            <line x1={PAD.l} x2={W - PAD.r} y1={yOf(v)} y2={yOf(v)}
                  style={{ stroke: 'rgb(var(--c-line-soft))' }} strokeWidth="1" />
            <text x={PAD.l - 6} y={yOf(v) + 4} textAnchor="end" fontSize="11"
                  style={{ fill: 'rgb(var(--c-muted-2))' }}>{fmtVal(v)}</text>
          </g>
        ))}
        {tickIdx.map((i) => (
          <text key={i} x={xOf(i)} y={H - 12}
                textAnchor={i === dates.length - 1 ? 'end' : 'middle'} fontSize="11"
                style={{ fill: 'rgb(var(--c-muted-2))' }}>{fmtDate(dates[i])}</text>
        ))}
        <line x1={PAD.l} x2={W - PAD.r} y1={H - PAD.b} y2={H - PAD.b}
              style={{ stroke: 'rgb(var(--c-line))' }} strokeWidth="1" />

        {thresholdMm != null && thresholdMm > yMin && thresholdMm < yMax ? (
          <g>
            <line x1={PAD.l} x2={W - PAD.r} y1={yOf(thresholdMm)} y2={yOf(thresholdMm)}
                  style={{ stroke: 'rgb(var(--c-danger))' }} strokeWidth="1.5" strokeDasharray="6 4" />
            <text x={W - PAD.r - 4} y={yOf(thresholdMm) - 5} textAnchor="end" fontSize="11"
                  style={{ fill: 'rgb(var(--c-danger))' }}>阈值 {fmtVal(thresholdMm)} mm</text>
          </g>
        ) : thresholdMm != null ? (
          <text x={W - PAD.r - 4} y={PAD.t + 10} textAnchor="end" fontSize="11"
                style={{ fill: 'rgb(var(--c-muted-2))' }}>阈值 {fmtVal(thresholdMm)} mm（超出当前量程）</text>
        ) : null}

        {paths.map(({ id, color, segs }) => (
          <g key={id}>
            {segs.map((d, i2) => (
              <path key={i2} d={d} fill="none" stroke={color} strokeWidth="1.8"
                    strokeLinejoin="round" strokeLinecap="round" />
            ))}
          </g>
        ))}

        {hoverIdx != null && dates.length ? (
          <g>
            <line x1={xOf(hoverIdx)} x2={xOf(hoverIdx)} y1={PAD.t} y2={H - PAD.b}
                  style={{ stroke: 'rgb(var(--c-muted-2))' }} strokeWidth="1" strokeDasharray="3 3" />
            {visible.map((s) => {
              const v = s.values[hoverIdx]
              if (v == null) return null
              return <circle key={s.id} cx={xOf(hoverIdx)} cy={yOf(v)} r="3.5" fill={colorOf(s)} />
            })}
            {(() => {
              const lines = [dates[hoverIdx]].concat(
                visible.map((s) => `${s.name}: ${s.values[hoverIdx] == null ? '—' : fmtVal(s.values[hoverIdx] as number)}`),
              )
              const boxW = Math.max(...lines.map((l) => l.length)) * 7 + 16
              const boxH = lines.length * 16 + 10
              const bx = Math.min(xOf(hoverIdx) + 10, W - PAD.r - boxW)
              const by = PAD.t + 8
              return (
                <g>
                  <rect x={bx} y={by} width={boxW} height={boxH} rx="4"
                        style={{ fill: 'rgb(var(--c-surface-2))', stroke: 'rgb(var(--c-line))' }} />
                  {lines.map((l, i) => (
                    <text key={i} x={bx + 8} y={by + 18 + i * 16} fontSize="11"
                          style={{ fill: 'rgb(var(--c-ink))' }}>{l}</text>
                  ))}
                </g>
              )
            })()}
          </g>
        ) : null}
      </svg>

      <div className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1.5">
        {series.map((s, si) => {
          const color = PALETTE[si % PALETTE.length]
          const dim = hidden.has(s.id)
          return (
            <button key={s.id}
                    className={`flex items-center gap-1.5 t-xs ${dim ? 'opacity-40' : ''}`}
                    aria-pressed={!dim}
                    onClick={() => onToggle(s.id)}>
              <span className="inline-block h-2.5 w-2.5 rounded-full" style={{ background: color }} />
              <span className={dim ? 'line-through' : ''}>{s.name}</span>
              {s.initial != null ? <span className="text-muted2">（初 {fmtVal(s.initial)}）</span> : null}
            </button>
          )
        })}
        {hoverIdx != null && dates[hoverIdx] ? (
          <span className="t-xs text-muted2">已选日期：{dates[hoverIdx]}</span>
        ) : null}
      </div>
    </div>
  )
}
