import { useState } from 'react'
import { Card, Chip, SectionHead, Skeleton, Button } from './ui'
import { useStagger } from '../hooks'

/* --------------------------------------------------------------------------- *
 * 开发参考（设计令牌与组件陈列）—— 原在 Settings.tsx 页尾，2026-10-15 接手
 * P2-2 时抽出。
 *
 * 为什么能整体搬走：这块**自闭合**——它自己的 state（barsOn / skelOn /
 * chipDone）、handler（replayBars / replaySkel）与三个 useStagger ref 都只服务
 * 本块，Settings 主组件其余部分一个都不读。因此抽取是纯结构搬迁：
 * DOM 逐字保留，渲染结果与拆分前一致（29 条 Settings 测试 + 判别力工具守着）。
 *
 * 【2026-09-18 审查修正保留】这块是给开发者看的令牌/组件陈列，属于**开发内容混进
 * 用户界面**：上一轮把一级导航的「设计规范」改成「设置」时只换了入口、没清内容。
 * 现在按 `import.meta.env.DEV` 收口 —— 开发态照旧可用，交付给监测工程师的版本里
 * 不出现。
 * --------------------------------------------------------------------------- */

const DURATIONS = [
  { ms: '140ms', w: 16, label: '按压反馈 / 即时确认' },
  { ms: '220ms', w: 26, label: '颜色 / 透明度淡入' },
  { ms: '320ms', w: 38, label: '悬停抬升 / 指示器位移' },
  { ms: '620ms', w: 68, label: '元素入场 / 页面切换' },
  { ms: '900ms', w: 100, label: '进度推进 / 数值滚动' },
]

export function DevReference() {
  const [barsOn, setBarsOn] = useState(true)
  const [skelOn, setSkelOn] = useState(true)
  const [chipDone, setChipDone] = useState(false)

  const principleRef = useStagger<HTMLDivElement>([])
  const matrixRef = useStagger<HTMLDivElement>([])
  const durRef = useStagger<HTMLDivElement>([])

  const replayBars = () => {
    setBarsOn(false)
    window.requestAnimationFrame(() => window.requestAnimationFrame(() => setBarsOn(true)))
  }
  const replaySkel = () => {
    setSkelOn(false)
    window.setTimeout(() => setSkelOn(true), 80)
  }

  return (
    <details className="card card-flat group">
      <summary className="cursor-pointer list-none">
        <span className="inline-flex items-center gap-2 text-[22px] font-semibold tracking-[-.01em]">
          开发参考：设计令牌与组件
          <span className="t-xs font-normal text-muted group-open:hidden">（点开查看）</span>
        </span>
      </summary>
      <p className="mt-3 mb-5 t-body">
        以下内容面向维护者：全部颜色、圆角、阴影与动效时长都走 CSS 变量令牌，
        亮暗两套主题共用同一组语义变量，不存在两套样式漂移。
      </p>

      <div ref={principleRef} className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        {[
          { num: '4 条', sub: '动效原则', desc: '只表达三件事：元素从哪来、状态变成什么、操作是否被听见。不做无意义循环动效。', tone: '' },
          { num: '320ms', sub: '标准过渡时长', desc: '悬停 / 指示器位移 / 卡片抬升统一 320ms；按压反馈 140ms；进度推进 900ms。', tone: 'text-blue' },
          { num: 'cubic-bezier(.22, 1, .36, 1)', sub: '入场曲线', desc: '快起缓收，收尾有落位感；弹性曲线只用于小图标的位移与缩放。', tone: 'text-blue', code: true },
          { num: '55ms', sub: '交错间隔', desc: '列表与卡片组按 55ms 依次入场，上限 8 项；超出部分同时出场，避免等待。', tone: '' },
        ].map((c) => (
          <Card key={c.sub} hover className="flex flex-col gap-2">
            {c.code
              ? <div className="mo-code">{c.num}</div>
              : <div className={`metric !text-[34px] ${c.tone}`}>{c.num}</div>}
            <div className="t-body">{c.sub}</div>
            <p className="m-0 t-xs leading-relaxed text-muted">{c.desc}</p>
          </Card>
        ))}
      </div>

      <div className="mt-4 grid gap-4 lg:grid-cols-2">
        <Card className="card-flat">
          <SectionHead
            title="时长阶梯"
            action={<button className="link ml-auto" onClick={replayBars}>重播</button>}
          />
          <div ref={durRef}>
            {DURATIONS.map((d) => (
              <div className="dur-bar" key={d.ms}>
                <span className="dl">{d.ms}</span>
                <span className="dt"><i style={{ width: barsOn ? `${d.w}%` : '0%' }} /></span>
                <span className="dd">{d.label}</span>
              </div>
            ))}
          </div>
        </Card>

        <Card className="card-flat">
          <SectionHead
            title="加载态"
            extra={<span className="t-body">骨架屏优于转圈空白</span>}
            action={<button className="link ml-auto" onClick={replaySkel}>重播加载</button>}
          />
          {skelOn ? (
            <div className="flex flex-col gap-4">
              <div className="flex items-center gap-3">
                <Skeleton className="!h-11 !w-11 !rounded-2" />
                <span className="flex flex-1 flex-col gap-2">
                  <Skeleton className="!h-[13px] !w-[62%]" />
                  <Skeleton className="!h-[11px] !w-[38%]" />
                </span>
              </div>
              <Skeleton className="!h-3 !w-full" />
              <Skeleton className="!h-3 !w-[82%]" />
            </div>
          ) : (
            <div className="flex flex-col gap-4">
              <div className="mini-row"><span className="font-semibold">W37_基坑沉降_原始数据.xlsm</span><Chip tone="ok">已就绪</Chip></div>
              <div className="row-meta">南京地铁 6 号线 · 14 条记录 · 84.2 MB</div>
              <div className="mini-row"><span className="font-semibold">W37_管廊收敛_原始数据.xlsm</span><Chip tone="warn">校验中</Chip></div>
              <div className="row-meta">江北新区综合廊道 · 26 条记录 · 112.6 MB</div>
            </div>
          )}
        </Card>
      </div>

      <section className="mt-4">
        <SectionHead title="组件状态矩阵" extra={<span className="t-body">下排样件可直接悬停 / 按压</span>} />
        <div ref={matrixRef} className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-5">
          {[
            { node: <Button variant="primary">主按钮</Button>, cap: '默认 → 悬停 → 按压' },
            { node: <Button variant="ghost">次按钮</Button>, cap: '描边幽灵' },
            { node: <Button variant="quiet">安静按钮</Button>, cap: '低权重、成组出现' },
            { node: <Button variant="danger">危险操作</Button>, cap: '红描边、需二次确认' },
            { node: <Button disabled>不可用</Button>, cap: '灰底、不响应' },
          ].map((s) => (
            <div className="state-cell" key={s.cap}>
              {s.node}
              <small>{s.cap}</small>
            </div>
          ))}
        </div>

        <div className="mt-4 grid gap-4 md:grid-cols-3">
          <Card hover className="flex flex-col gap-2">
            <span className="text-body font-semibold">卡片悬停</span>
            <p className="m-0 t-xs leading-relaxed text-muted">上浮 3px + 阴影由 hairline 层升到 elevation-1，320ms 缓出；移开回落。</p>
          </Card>
          <Card dark hover className="flex flex-col gap-2">
            <span className="text-body font-semibold">深色面板</span>
            <p className="m-0 t-xs leading-relaxed text-ondarkmuted">暗色下改用更深的底 + 蓝色径向光晕，悬停时阴影扩散更大。</p>
          </Card>
          <Card className="card-flat flex flex-col gap-2">
            <span className="text-body font-semibold">状态切换</span>
            <p className="m-0 t-xs leading-relaxed text-muted">标签在 220ms 内完成底色与文字色交叉过渡，不做位移，避免列表抖动。</p>
            <div className="mt-1 flex gap-2">
              <Chip tone={chipDone ? 'ok' : 'warn'} onClick={() => setChipDone((v) => !v)}>
                {chipDone ? '已校验' : '待校验'}
              </Chip>
              <Chip tone={chipDone ? 'warn' : 'ok'}>{chipDone ? '待校验' : '已校验'}</Chip>
            </div>
          </Card>
        </div>
      </section>
    </details>
  )
}
