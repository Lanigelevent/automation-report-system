/**
 * 值级丢弃留痕的显式展示（§234 · A-22 后半从 `pages/TaskDetail.tsx` 平移，内容一字未改）。
 */
import { Card, Chip, SectionHead } from './ui'
import type { DroppedParam } from '../types'

/**
 * 值级丢弃留痕的显式展示（2026-10-06）。
 *
 * 【为什么必须有这个组件】architect 的设计是"形状级拒绝、**值级不阻断其它表**"：
 * 越界值被丢弃（绝不写进模板），其余表照常生效。丢弃若不可见，用户会以为
 * 设的全部参数都生效了 —— 这与 `_clean_random_params` 当初被判定为缺陷是
 * **同一个问题，只是层级不同**（形状级已拒绝，值级仍丢弃，所以留痕是它
 * 唯一的可观测出口）。数据既已到 API 层，不显示等于没做。
 *
 * ⚠ **绝不可折进"全部通过"式的静默处理**：那正是我们刚在 ValidationPanel
 * 与 runValidate 上修掉的那类谎报（详见 lib/format.ts 与 pages/ImportData 的注释）。
 *
 * ⚠ **空数组 / 缺字段 → 什么都不渲染**（返回 null）。后端刻意在无丢弃时也写入
 * `[]`，让"没有丢弃"是一个**明确事实**而非字段缺失；界面若把空数组渲染成一条
 * "有参数被调整"，等于凭空造出一个用户从未遇到的问题 —— 那是反向的谎报。
 */
export function DroppedParamsNotice({ dropped }: { dropped?: DroppedParam[] }) {
  if (!dropped || dropped.length === 0) return null
  // 卡片不加彩色边框：全库一律 `card-flat` 不加边框色（颜色由内部 Chip 承载），
  // 此处沿用同一约定 —— 既不破坏视觉一致性，也不往产物 CSS 里引入此前不存在
  // 的类名（那会让"只加一个组件"也改动 app/static 产物）。
  return (
    <Card className="card-flat">
      <SectionHead
        title="部分参数已按合规值调整"
        extra={<span className="t-body">{dropped.length} 项被丢弃</span>}
        action={<Chip tone="warn">已调整</Chip>}
      />
      {/* 措辞要说清后果边界：architect 的设计是"值级不阻断其它表"，
          用户最怕的是"我填的一整批参数是不是都白填了"。

          ⚠ 这里的强调**必须用真实 HTML 元素**（<b>），不能用 Markdown 的 `**`：
          这是**面向用户渲染的 JSX 文本**，esbuild 会把 `**` 原样转成字符串字面量，
          用户在界面上看到的就是两个星号而非加粗。门禁 test_gate_coverage 的
          「无会被原样渲染的 Markdown 星号」正是守这一点（2026-10-06 被它拦到过，
          判红属实：那次是真缺陷，不是误伤）。**不要为此放宽那条守卫** ——
          它分不清"字符串用途"，只能靠调用方保证面向用户的文案不带 Markdown 记号。 */}
      <p className="m-0 mb-3 t-caption leading-relaxed text-muted">
        下列取值不符合要求，已丢弃并改用合规值；<b>其余参数照常生效</b>，不影响本次生成。
      </p>
      <div className="flex flex-col">
        {dropped.map((d, i) => (
          <div key={`${d.sheet}-${d.token}-${i}`} className="row">
            <div className="row-main">
              <span className="row-name">
                {d.sheet} · {d.label}
                <span className="text-muted2">（{d.token}）</span>
              </span>
              {/* 原值必须回显：用户要知道自己填的是什么，才知道错在哪 */}
              <span className="row-meta !font-cjk">
                原值 <b className="text-danger">{d.value}</b> · 原因：{d.reason}
              </span>
            </div>
            <div className="row-act">
              <Chip tone="bad">已丢弃</Chip>
            </div>
          </div>
        ))}
      </div>
    </Card>
  )
}
