import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { ApiError, api } from '../lib/api'
import { errorMessage } from '../lib/errors'
import { randomParamsProblem } from '../lib/runparams'
import type { TplConfigSaveResult, TplConfigSnapshot } from '../types'

interface Props {
  templateId: string
  onChanged: () => void
  randomValues: Record<string, Record<string, number>>
  onRandomValuesChange: (next: Record<string, Record<string, number>>) => void
  thresholdMm?: number
  onDirtyCount?: (n: number) => void
}

const GEN_PRIMARY = ['GEN_PERIODS', 'GEN_INTERVAL_DAYS', 'GEN_START_DATE', 'GEN_DATE_LIST']

/** 汇总表配置面板的数据加载/脏值计算/保存状态机（2026-12-31 自 TemplateConfigPanel.tsx 抽出，纯搬移）。 */
export function useTemplateConfigPanel({
  templateId, onChanged, randomValues, onRandomValuesChange, onDirtyCount,
}: Props) {
  const [snap, setSnap] = useState<TplConfigSnapshot | null>(null)
  const [values, setValues] = useState<Record<string, string>>({})
  const [switches, setSwitches] = useState<Record<string, boolean>>({})
  const [loading, setLoading] = useState(false)
  const [loadErr, setLoadErr] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)
  const [saveErr, setSaveErr] = useState<string | null>(null)
  const [result, setResult] = useState<TplConfigSaveResult | null>(null)
  // 播种去重：记录"已经为哪个模板播过参数"。用 ref 而非 state —— 它不参与渲染，
  // 且**副作用不能写在 setState 的更新函数里**（StrictMode 下更新函数会被调用两次）。
  const seededForRef = useRef<string>('')
  const randomValuesRef = useRef(randomValues)
  randomValuesRef.current = randomValues

  // —— 数据安全与修复（B3）：岛已抽为 TemplateOps（R6 第二步）——
  // opsNote / opsErr **留在父组件**：「恢复默认配置」（applyDefaults，表单职责）也要往
  // 同一个回执通道写字；留在这里两个写者都能用，不必给子组件开命令式句柄。
  const [opsNote, setOpsNote] = useState<string | null>(null)
  const [opsErr, setOpsErr] = useState<string | null>(null)
  // 恢复默认（#14）：与桌面版同口径 —— 配置回 schema 默认值、开关**全部勾选**。
  // 只改表单不写盘，用户看过再点「保存到汇总表」。
  const [confirmReset, setConfirmReset] = useState(false)
  // P3-13 数据快照浏览：岛已抽为 TemplateDataPreview（R6 第一步），父组件只留
  // 「哪张表开着」这一个选择态；取数/视图/过滤/CSV 全在子组件内。
  const [previewSheet, setPreviewSheet] = useState<string | null>(null)

  // latest-ref 模式：load 保持 [] 依赖（身份稳定 → [templateId, load] 的 effect
  // 不会因父组件重渲染而反复重拉），同时通过 ref 总是调用**最新**的回调，
  // 消除 [] 依赖对 prop 的陈旧闭包（eslint react-hooks/exhaustive-deps 指认处）。
  // 调用点（ImportData）传的是内联箭头，直接把 prop 加进依赖会因身份每次渲染
  // 都变化而使 effect 重跑 → 多余的网络重拉，属行为改变；ref 方案行为零变化。
  const onRandomValuesChangeRef = useRef(onRandomValuesChange)
  onRandomValuesChangeRef.current = onRandomValuesChange

  // 请求序号守卫（2026-10-04 R1 修复 F2）：快速切换模板时，A 的慢响应后到会用 A 的
  // 快照覆盖面板（标题/保存目标已是 B），用户此时点保存即把 A 的值提交给 B。
  // 序号比对让过期响应被丢弃；openDataPreview 同理（连点两个「查看数据」）。
  const loadSeqRef = useRef(0)

  const load = useCallback(async (id: string) => {
    const seq = ++loadSeqRef.current
    if (!id) {
      setSnap(null)
      return
    }
    setLoading(true)
    setLoadErr(null)
    setResult(null)
    setSaveErr(null)
    try {
      const s = await api.templateConfig(id)
      if (seq !== loadSeqRef.current) return // 过期响应：期间已发起更新的加载
      setSnap(s)
      setValues({ ...s.values })
      setSwitches(Object.fromEntries(s.switches.sheets.map((x) => [x.name, x.on])))
      // 把**模板里实际读到**的参数值播种为本次运行参数：
      //  · 用户不改 → 运行期写回的就是它读到的值（等价于"沿用"），但**会显式出现在任务里**、
      //    引擎也会如实打「写回 N 张表」，而不是悄悄跳过；
      //  · 用户改了 → 按改的值写回。
      // 只在"本次尚没有该模板的参数"时播种，避免把用户的编辑覆盖掉。
      if (seededForRef.current !== id) {
        seededForRef.current = id
        const seed: Record<string, Record<string, number>> = {}
        for (const [sheet, spec] of Object.entries(s.randomParams || {})) {
          seed[sheet] = Object.fromEntries(spec.params.map((pp) => [pp.token, pp.value]))
        }
        if (Object.keys(seed).length) onRandomValuesChangeRef.current(seed)
      }
    } catch (err) {
      if (seq !== loadSeqRef.current) return
      setSnap(null)
      setLoadErr(errorMessage(err))
    } finally {
      if (seq === loadSeqRef.current) setLoading(false)
    }
  }, [])

  useEffect(() => { void load(templateId) }, [templateId, load])

  /** #14 恢复默认：把表单填成 schema 默认值 + 开关全选；**不写盘**，等用户确认后保存 */
  const applyDefaults = () => {
    if (!snap) return
    const next: Record<string, string> = {}
    for (const g of snap.groups) for (const f of g.fields) next[f.key] = f.default
    setValues(next)
    setSwitches(Object.fromEntries(snap.switches.sheets.map((s) => [s.name, true])))
    setResult(null)
    setSaveErr(null)
    setOpsNote('已填入默认值（含工作表开关全选）。确认无误后点「保存到汇总表」才会写回文件。')
    setOpsErr(null)
  }

  const genFields = useMemo(
    // 日期清单有专用的多行输入框（见下方 textarea），这里必须排除它，
    // 否则同一个配置项会渲染出两个控件（一个空输入框 + 一个多行框）
    () => (snap?.groups.find((g) => g.primary)?.fields ?? [])
      .filter((f) => GEN_PRIMARY.includes(f.key) && f.key !== 'GEN_DATE_LIST'),
    [snap],
  )
  const silentField = useMemo(
    () => snap?.groups.find((g) => g.primary)?.fields.find((f) => f.key === 'SILENT_MODE') ?? null,
    [snap],
  )
  // 日期清单的字段定义（用于取它的 schema 说明）—— 它不在上面那个三列网格里
  const dateListField = useMemo(
    () => snap?.groups.find((g) => g.primary)?.fields.find((f) => f.key === 'GEN_DATE_LIST') ?? null,
    [snap],
  )
  const advanced = useMemo(() => (snap?.groups ?? []).filter((g) => !g.primary), [snap])

  // 只把**改动过**的配置项发出去：避免把读到的旧值整份覆盖回去
  const changedValues = useMemo(() => {
    if (!snap) return {}
    const out: Record<string, string> = {}
    for (const [k, v] of Object.entries(values)) {
      if ((snap.values[k] ?? '') !== v) out[k] = v
    }
    return out
  }, [snap, values])

  const changedSwitches = useMemo(() => {
    if (!snap) return {}
    const out: Record<string, boolean> = {}
    for (const s of snap.switches.sheets) {
      if (Boolean(switches[s.name]) !== s.on) out[s.name] = Boolean(switches[s.name])
    }
    return out
  }, [snap, switches])

  const dirtyCount = Object.keys(changedValues).length + Object.keys(changedSwitches).length
  useEffect(() => { onDirtyCount?.(dirtyCount) }, [dirtyCount, onDirtyCount])
  const enabledCount = Object.values(switches).filter(Boolean).length
  // 整张配置表都还没有开关区块时，逐行重复「配置表中暂无此项」是噪声 —— 改成一句总说明
  // 「新增列取值」区块的派生量
  const recognizedCount = Object.keys(snap?.randomParams || {}).length
  const paramProblems = randomParamsProblem(randomValues)

  const anyInConfig = snap?.switches.sheets.some((s) => s.inConfig) ?? false

  const save = async () => {
    if (!snap || !templateId) return
    setSaving(true)
    setSaveErr(null)
    setResult(null)
    try {
      const res = await api.saveTemplateConfig(templateId, {
        stamp: snap.stamp,
        // 开关按**全量**提交：配置表里需要表达"某表关掉"，只发变化项表达不出全关
        values: changedValues,
        switches,
      })
      // 先重读再回填成功回执：load() 会清空 result，写在前面的话
      // 「已写回汇总表：更新 N 项…」永远一闪而过甚至不可见（2026-09-25 测试发现）
      await load(templateId)          // 重新读取 → 刷新 stamp、清掉脏状态、回显落盘值
      setResult(res)
      onChanged()
    } catch (err) {
      const e = err as ApiError
      setSaveErr(e.status === 409
        ? `${e.message}`
        : e.message)
    } finally {
      setSaving(false)
    }
  }

  return {
    snap, setSnap, values, setValues, switches, setSwitches, loading, setLoading,
    loadErr, setLoadErr, saving, setSaving, saveErr, setSaveErr, result, setResult,
    opsNote, setOpsNote, opsErr, setOpsErr, confirmReset, setConfirmReset,
    previewSheet, setPreviewSheet, load, applyDefaults, genFields, silentField,
    dateListField, advanced, changedValues, changedSwitches, dirtyCount, enabledCount,
    recognizedCount, paramProblems, anyInConfig, save,
  }
}
