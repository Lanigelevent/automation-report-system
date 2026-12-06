// 日期清单编辑器（2026-10-09 自 TemplateConfigPanel 抽离，R6 第三步）
//
// 抽离的最小自包含块：多行/分号输入 + 从文件导入 + 实时解析摘要 + 导入回执。
// 解析口径（parseDateList，与后端同一正则）随本组件一起搬走——父组件只认原始
// 字符串（脏检查/提交都按原值），不需要知道解析细节。
//
// 「导入回执」note 状态也随之搬进本组件：它只被这块 UI 读（父组件原先持有一个
// 只为它服务的 importNote），搬进来即闭环，不必占父组件的状态。
//
// 行为守卫：抽取前已在 TemplateConfigPanel.test.tsx 补 4 例特征测试
// （合法清单摘要/计入脏项、格式错不识别、非真实日历单列无效日期、去重升序、
// 文件导入与回执），两类变异各自判红。
import { useRef, useState } from 'react'
import { Button } from './ui'
import { errorMessage } from '../lib/errors'
import type { TplConfigField } from '../types'

const INPUT = 'field font-mono !text-sm'

/** 与后端同一正则口径：YYYY-MM-DD / YYYY/MM/DD / YYYY年M月D日（随本组件从面板搬来） */
const DATE_TOKEN = /(\d{4})[-/.年](\d{1,2})[-/.月](\d{1,2})日?/g

function pad(n: number) {
  return String(n).padStart(2, '0')
}

/** 解析日期清单：与后端同一个正则口径，多格式、去重、升序。纯解析，不推断行为。 */
export function parseDateList(text: string): { ok: string[]; bad: string[] } {
  const ok: string[] = []
  const bad: string[] = []
  const seen = new Set<string>()
  for (const m of text.matchAll(DATE_TOKEN)) {
    const [y, mo, d] = [Number(m[1]), Number(m[2]), Number(m[3])]
    const dt = new Date(y, mo - 1, d)
    // 真实日历日期吗？（拦 2026-02-30 这类会被 Date 静默进位成 3 月的假日期）
    if (dt.getFullYear() !== y || dt.getMonth() !== mo - 1 || dt.getDate() !== d) {
      bad.push(`${m[0]}`)
      continue
    }
    const key = `${y}-${pad(mo)}-${pad(d)}`
    if (!seen.has(key)) {
      seen.add(key)
      ok.push(key)
    }
  }
  ok.sort()
  return { ok, bad }
}

export function DateListEditor({
  value, field, onChange,
}: {
  value: string
  field: TplConfigField | null
  onChange: (v: string) => void
}) {
  const [note, setNote] = useState<string | null>(null)
  const dateFileRef = useRef<HTMLInputElement>(null)
  const dateList = parseDateList(value ?? '')

  const importDateList = async (file: File) => {
    try {
      const text = await file.text()
      const { ok, bad } = parseDateList(text)
      if (!ok.length) {
        setNote(`「${file.name}」里没有识别到任何日期（需 YYYY-MM-DD / YYYY/MM/DD / YYYY年M月D日）`)
        return
      }
      onChange(ok.join('; '))
      setNote(
        `已从「${file.name}」导入 ${ok.length} 个日期（排序去重）` +
        (bad.length ? `；另有 ${bad.length} 个无效日期已跳过：${bad.slice(0, 3).join('、')}` : ''))
    } catch (err) {
      setNote(`读取文件失败：${errorMessage(err)}`)
    }
  }

  return (
    /* 日期清单是"多行/分号"输入，单独给整行 */
    <div className="mt-4 flex flex-col gap-1.5">
      <div className="flex flex-wrap items-center gap-3">
        <label className="t-title" htmlFor="GEN_DATE_LIST">
          日期清单（可选 · 多行或分号分隔）
        </label>
        <input
          ref={dateFileRef}
          type="file"
          accept=".csv,.txt,text/plain,text/csv"
          className="hidden"
          onChange={(e) => {
            const f = e.target.files?.[0]
            if (f) void importDateList(f)
            e.target.value = ''       // 允许重复选同一个文件
          }}
        />
        <Button variant="quiet" onClick={() => dateFileRef.current?.click()}>
          从文件导入清单…
        </Button>
        <span className="t-xs text-muted2">支持 .csv / .txt，自动抽取日期、排序去重</span>
      </div>
      <textarea
        id="GEN_DATE_LIST"
        rows={3}
        className={`${INPUT} font-mono`}
        value={value ?? ''}
        placeholder={'2026-10-01; 2026-10-08\n2026年10月15日'}
        onChange={(e) => onChange(e.target.value)}
      />
      <span className="t-caption">{field?.help ?? ''}</span>
      {dateList.ok.length || dateList.bad.length ? (
        <span className="t-xs">
          <b className="text-ink">已识别 {dateList.ok.length} 个日期</b>
          <span className="text-muted2">
            ：{dateList.ok.slice(0, 12).join('、')}
            {dateList.ok.length > 12 ? ` …等 ${dateList.ok.length} 个` : ''}
          </span>
          {dateList.bad.length ? (
            <span className="text-warn"> · 无效日期 {dateList.bad.length} 个：{dateList.bad.slice(0, 5).join('、')}</span>
          ) : null}
        </span>
      ) : null}
      {note ? <span className="t-xs text-ok">{note}</span> : null}
    </div>
  )
}
