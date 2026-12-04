// 高级配置字段区（2026-10-09 自 TemplateConfigPanel 抽离，R6 第三步）
//
// 自包含块：按 schema 分组折叠展示全部高级字段，并按 type 分派控件
// （bool→开关 / enum→下拉 / int→数字框 / secret→密码框）。字段值由父组件持有
// （脏检查与只提交变化项都在父组件算），本组件只做"渲染 + 上报改动"。
// AdvField 随本组件搬走——它只服务高级字段（主参数区是另一套内联渲染）。
//
// 行为守卫：抽取前已在 TemplateConfigPanel.test.tsx 补 2 例特征测试
// （四种 type 的控件分派 + 改高级字段同样进脏检查），secret 不走 password 的
// 变异实测判红。
import { Hint, Toggle } from './ui'
import type { TplConfigField, TplConfigSnapshot } from '../types'

const INPUT = 'rounded-1 border border-line bg-surface px-2.5 py-1.5 t-body'

type TplConfigSnapshotGroup = TplConfigSnapshot['groups'][number]

export function AdvField({ field, value, onChange }: {
  field: TplConfigField
  value: string
  onChange: (v: string) => void
}) {
  if (field.type === 'bool') {
    return (
      <div className="flex flex-col gap-1">
        <Toggle id={field.key} checked={(value ?? 'false').toLowerCase() === 'true'}
                label={field.label} onChange={(v) => onChange(v ? 'true' : 'false')} />
        <span className="t-caption">{field.help}</span>
      </div>
    )
  }
  return (
    <div className="flex flex-col gap-1.5">
      <label className="text-sm" htmlFor={field.key}>{field.label}</label>
      {field.type === 'enum' && field.options ? (
        <select id={field.key} className={INPUT} value={value} onChange={(e) => onChange(e.target.value)}>
          {field.options.map((o) => <option key={o} value={o}>{o}</option>)}
        </select>
      ) : (
        <input
          id={field.key}
          type={field.type === 'int' ? 'number' : field.secret ? 'password' : 'text'}
          autoComplete={field.secret ? 'new-password' : 'off'}
          className={`${INPUT} ${field.secret ? 'font-mono' : ''}`}
          value={value}
          onChange={(e) => onChange(e.target.value)}
        />
      )}
      <span className="t-caption">{field.help}</span>
    </div>
  )
}

export function ConfigFieldsForm({ groups, values, onChange }: {
  groups: TplConfigSnapshotGroup[]
  values: Record<string, string>
  onChange: (key: string, v: string) => void
}) {
  return (
    /* —— ③ 高级配置（折叠；46 项，按 schema 分组）—— */
    <details>
      <summary className="cursor-pointer text-sm text-blue">
        高级配置（API 与密钥 / 列名映射 / 校验边界 / 性能）
      </summary>
      {/* 2026-09-18 排版精简：写回时机留明面，字段来源收进角标 */}
      <p className="mt-3 mb-0 flex items-center gap-1 t-caption">
        改动只在点「保存到汇总表」时才写回
        <Hint label="这些字段是什么">
          汇总表配置表里的全部字段，与桌面版「高级选项」<b className="text-ink">同一套键名</b>。
        </Hint>
      </p>
      <div className="mt-4 flex flex-col gap-4">
        {groups.map((g) => (
          <details key={`${g.tab}|${g.section}`} className="rounded-1 border border-line bg-surface2 p-3">
            <summary className="cursor-pointer t-title">
              {g.section} <span className="t-xs font-normal text-muted">（{g.fields.length} 项 · {g.tab}）</span>
            </summary>
            <div className="mt-3 grid gap-4 md:grid-cols-2">
              {g.fields.map((f) => <AdvField key={f.key} field={f}
                                             value={values[f.key] ?? ''}
                                             onChange={(v) => onChange(f.key, v)} />)}
            </div>
          </details>
        ))}
      </div>
    </details>
  )
}
