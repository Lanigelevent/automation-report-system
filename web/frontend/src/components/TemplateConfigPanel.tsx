import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Button, Chip, ConfirmDialog, Hint, Icons, Toggle } from './ui'
import { ConfigFieldsForm } from './ConfigFieldsForm'
import { DateListEditor } from './DateListEditor'
import { TemplateDataPreview } from './TemplateDataPreview'
import { TemplateOps } from './TemplateOps'
import { ApiError, api } from '../lib/api'
import { errorMessage } from '../lib/errors'
import { randomParamsProblem } from '../lib/runparams'
import type {
  TplConfigSaveResult, TplConfigSnapshot,
} from '../types'

/**
 * 汇总表配置面板（FR-03「把面板全部配置写回配置表」/ FR-01 数据源）。
 *
 * 三层信息，按"用得多 → 用得少"排列：
 *   ① 生成期数与日期 —— 期数/间隔/起始日期/日期清单 + 静默运行，决定追加几期、哪些日期
 *   ② 工作表开关     —— 本次给哪些表加数据（全选/全不选/已启用 N/M）
 *   ③ 高级配置       —— API 密钥 / 列名映射 / 校验边界 / 性能（折叠）
 *
 * 为什么不做"预估将追加哪几期"的日期预览：**日期不归 exe 管**。
 * 逐轮模式每轮由模板宏 `MF_AppendNextDateColumn` 按「各表已有最大日期 + 间隔」顺延
 * （有日期清单时取清单里下一个未用日期），该入口不读期数与起始日期；
 * 单趟模式才由主宏按这四项生成。把两种语义混成一句"将追加 X 期"会**说得比事实多**，
 * 所以这里只显示字段自身的说明，以及**可解析验证**的日期清单解析结果。
 */

/** 三种参数写法的白话说明（与 core/constants._KIND_PARAMS 的三种 kind 对应） */
const KIND_LABEL: Record<string, string> = {
  let: '命名公式参数',
  block: '参数块（按单元格）',
  inline: '内联随机式',
}

const INPUT = 'field'

const GEN_PRIMARY = ['GEN_PERIODS', 'GEN_INTERVAL_DAYS', 'GEN_START_DATE', 'GEN_DATE_LIST']

interface Props {
  templateId: string
  onChanged: () => void
  /** 「新增列取值」当前值 {表名: {token: 数值}}；单一真源在后端 settings.runParams */
  randomValues: Record<string, Record<string, number>>
  onRandomValuesChange: (next: Record<string, Record<string, number>>) => void
  /** 曲线阈值线联动设置页（客户评审决策点 #2 确认联动） */
  thresholdMm?: number
}

export function TemplateConfigPanel({
  templateId, onChanged, randomValues, onRandomValuesChange, thresholdMm,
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

  if (!templateId) {
    return (
      <p className="m-0 t-caption">
        选择上面的「报表模板（汇总表）」后，这里会显示它的配置项与工作表开关。
      </p>
    )
  }

  if (loading && !snap) {
    return <p className="m-0 t-caption">正在读取汇总表配置…</p>
  }

  if (loadErr) {
    return (
      <div className="flex flex-col gap-2">
        <Chip tone="bad">无法读取配置</Chip>
        <p className="m-0 t-xs text-warn">{loadErr}</p>
        <div>
          <Button variant="quiet" onClick={() => void load(templateId)}>重试</Button>
        </div>
      </div>
    )
  }

  if (!snap) return null

  return (
    <div className="flex flex-col gap-6">
      {/* —— ① 生成期数与日期 —— */}
      <div>
        <div className="mb-3 flex flex-wrap items-baseline justify-between gap-2">
          <h3 className="m-0 t-title">生成期数与日期</h3>
          <span className="t-caption">
            配置表：<b className="text-ink">{snap.configSheet ?? '未识别'}</b>
          </span>
        </div>

        <div className="grid gap-4 md:grid-cols-3">
          {genFields.map((f) => (
            <div key={f.key} className="flex flex-col gap-1.5">
              <label className="t-title" htmlFor={f.key}>{f.label}</label>
              <input
                id={f.key}
                type={f.type === 'int' ? 'number' : 'text'}
                className={INPUT}
                value={values[f.key] ?? ''}
                placeholder={f.key === 'GEN_START_DATE' ? 'YYYY-MM-DD（留空=自今天往前递推）' : ''}
                onChange={(e) => setValues((v) => ({ ...v, [f.key]: e.target.value }))}
              />
              <span className="t-caption">{f.help}</span>
            </div>
          ))}
        </div>

        {/* 日期清单（R6 第三步：已抽为 DateListEditor；解析/导入/摘要随组件闭环） */}
        <DateListEditor
          value={values.GEN_DATE_LIST ?? ''}
          field={dateListField}
          onChange={(v) => setValues((s) => ({ ...s, GEN_DATE_LIST: v }))}
        />

        {silentField ? (
          <div className="mt-4">
            <Toggle
              id="SILENT_MODE"
              checked={(values.SILENT_MODE ?? 'false').toLowerCase() === 'true'}
              label={silentField.label}
              onChange={(v) => setValues((s) => ({ ...s, SILENT_MODE: v ? 'true' : 'false' }))}
            />
            <p className="mt-1.5 mb-0 t-caption">{silentField.help}</p>
          </div>
        ) : null}

        {/* 两条路径的触发条件摆到明面上 —— 免得用户改了期数却不知道逐轮模式不读它 */}
        {/* 2026-09-18 排版精简：**关键结论**留明面（逐轮不读期数），**原理**收进角标 */}
        <p className="mt-3 mb-0 flex items-center gap-1 t-caption">
          <b className="text-ink">逐轮模式不读期数与起始日期</b>
          <Hint label="两种模式读的参数差异">
            单趟模式由汇总表内的主宏按上面四项一次生成多期；
            <b className="text-ink">逐轮模式</b>每轮由 MF_AppendNextDateColumn 按
            「各监测表已有最大日期 + 间隔天数」顺延（有日期清单时取清单里下一个未用日期）。
          </Hint>
        </p>
      </div>

      <div className="rule" />

      {/* —— ② 工作表开关 —— */}
      <div>
        <div className="mb-3 flex flex-wrap items-center gap-3">
          <h3 className="m-0 t-title">工作表开关</h3>
          <Button variant="quiet" onClick={() => setSwitches(Object.fromEntries(snap.switches.sheets.map((s) => [s.name, true])))}>
            全选
          </Button>
          <Button variant="quiet" onClick={() => setSwitches(Object.fromEntries(snap.switches.sheets.map((s) => [s.name, false])))}>
            全不选
          </Button>
          <Button variant="quiet" disabled={loading} onClick={() => void load(templateId)}>
            重新读取配置
          </Button>
          <span className="ml-auto t-caption">
            已启用 <b className="text-ink">{enabledCount}</b> / {snap.switches.total} 张
          </span>
        </div>

        {/* 2026-09-18 排版精简：只留"勾选=为该表添加数据"，口径细节进角标 */}
        <p className="mt-0 mb-3 flex items-center gap-1 t-caption">
          勾选 = 本次为该表添加数据，表清单由程序<b className="text-ink">自动识别</b>
          <Hint label="开关的写入口径">
            关闭的表<b className="text-ink">不会</b>在配置表里留下 false 行 ——
            配置表里没有这一项就是「关闭」，这与桌面版口径一致。
          </Hint>
        </p>

        {!anyInConfig && snap.switches.sheets.length ? (
          <p className="mt-0 mb-3 t-xs text-muted2">
            这张汇总表的配置表里还没有开关区块，保存时会<b className="text-ink">按需新建</b>
            （只写入你勾选启用的表）。
          </p>
        ) : null}

        {snap.switches.sheets.length ? (
          <div className="grid gap-3 md:grid-cols-2 lg:grid-cols-3">
            {snap.switches.sheets.map((s) => (
              <div key={s.name}
                   className="flex items-center justify-between gap-3 rounded-1 border border-line bg-surface2 px-3 py-2.5">
                <Toggle
                  id={`sw-${s.name}`}
                  checked={Boolean(switches[s.name])}
                  label={s.name}
                  onChange={(v) => setSwitches((m) => ({ ...m, [s.name]: v }))}
                />
                <div className="flex shrink-0 items-center gap-2">
                  {/* P3-13 最小兑现：只读浏览该监测表的末尾数据（数据工具方向第一步） */}
                  <button className="link t-xs" onClick={() => setPreviewSheet(s.name)}>
                    查看数据
                  </button>
                  {/* 措辞必须与真实行为一致：写回时**只为"要启用的表"补建开关项**，
                      关闭的表不会在配置表里留一行 false（与桌面版共用同一实现）。
                      整表都没有区块时上面已有一句总说明，这里不再逐行重复。 */}
                  {anyInConfig && !s.inConfig && switches[s.name]
                    ? <Chip tone="warn">保存后新增开关项</Chip>
                    : null}
                </div>
              </div>
            ))}
          </div>
        ) : (
          <p className="m-0 t-xs text-warn">
            没有识别到任何监测数据表。若汇总表里确实有表，请检查它们是否以 <code>_</code> 开头
            （下划线开头的辅助表会被跳过）。
          </p>
        )}

        {snap.switches.configOnly.length ? (
          <p className="mt-3 mb-0 t-xs text-muted2">
            配置表里还有 {snap.switches.configOnly.length} 个开关没有对应的现有工作表
            （{snap.switches.configOnly.slice(0, 6).join('、')}
            {snap.switches.configOnly.length > 6 ? ' …' : ''}）—— 保留不动，不会被本次保存清掉。
          </p>
        ) : null}

        {snap.warnings.length ? (
          <div className="mt-3 rounded-1 border border-line bg-surface2 p-3">
            <p className="m-0 mb-1 t-xs font-semibold">识别告警（{snap.warnings.length}）</p>
            <div className="font-mono t-xs leading-[1.8] text-muted">
              {snap.warnings.map((w, i) => <div key={i}>· {w}</div>)}
            </div>
          </div>
        ) : null}
      </div>

      {/* —— ③′ 新增列取值（每表参数）——
          桌面版把「工作表开关」与「随机参数」放在同一页签，这里紧随开关区，
          保持"每张表的设置集中在一处"。参数**不写回配置表**，只在运行时写回汇总表，
          与桌面版「运行期参数，不写回模板」是同一口径。 */}
      <div>
        <h3 className="m-0 mb-3 t-title">新增列取值（每表参数）</h3>
        {recognizedCount ? (
          <>
            {/* 2026-09-18 排版精简：区块标题已说明用途，参数来源与写入口径收进角标 */}
            <p className="mt-0 mb-3 flex items-center gap-1 t-caption">
              运行期写入、不写回配置表；关闭的表不参与（输入框置灰）
              <Hint label="这些参数是怎么来的">
                参数由程序按该表在模板里的<b className="text-ink">实际写法</b>逐表识别 ——
                参数块单元格 / 命名公式 / 内联随机式三种，识别到什么就显示什么。
              </Hint>
            </p>
            {paramProblems.length ? (
              <p className="mt-0 mb-3 t-xs text-warn">
                参数不合法：{paramProblems.join('；')} —— 运行前会被拦下，请先改正。
              </p>
            ) : null}
            <div className="flex flex-col gap-3">
              {Object.entries(snap.randomParams || {}).map(([sheet, spec]) => {
                const off = !switches[sheet]
                return (
                  <div key={sheet}
                       className={`rounded-1 border border-line bg-surface2 p-3 ${off ? 'opacity-60' : ''}`}>
                    <div className="mb-2 flex flex-wrap items-center gap-2">
                      <span className="t-title">{sheet}</span>
                      <Chip tone="blue">{KIND_LABEL[spec.kind] || spec.kind}</Chip>
                      {spec.unit ? <span className="t-caption">单位：{spec.unit}</span> : null}
                      {off ? <span className="t-xs text-muted2">该表已关闭，本次不参与</span> : null}
                    </div>
                    <div className="grid gap-2.5 md:grid-cols-3 lg:grid-cols-4">
                      {spec.params.map((pp) => {
                        const cur = randomValues[sheet]?.[pp.token]
                        const shown = Number.isFinite(cur as number) ? (cur as number) : pp.value
                        // 该参数在这张模板的公式里不存在（典型：老模板没有"本次变化量限差"）
                        // → 置灰 + 说明，绝不渲染成可编辑（改了不起作用比不显示更糟）。
                        const unsupported = pp.available === false
                        return (
                          <label key={pp.token} className="flex flex-col gap-1.5">
                            <span
                              className="t-caption"
                              title={unsupported
                                ? '当前模板的公式未使用该参数，修改不会生效'
                                : pp.label}
                            >
                              {pp.label}
                              <span className="ml-1 font-mono t-xs text-muted2">{pp.token}</span>
                            </span>
                            <input
                              type="number"
                              step="any"
                              className={`${INPUT} font-latin`}
                              disabled={off || unsupported}
                              value={String(shown)}
                              onChange={(e) => {
                                const raw = e.target.value
                                const v = raw === '' ? pp.default : Number(raw)
                                if (!Number.isFinite(v)) return
                                onRandomValuesChange({
                                  ...randomValues,
                                  [sheet]: { ...(randomValues[sheet] || {}), [pp.token]: v },
                                })
                              }}
                            />
                            {unsupported ? (
                              <span className="t-xs text-muted2">模板未使用</span>
                            ) : null}
                          </label>
                        )
                      })}
                    </div>
                  </div>
                )
              })}
            </div>
          </>
        ) : (
          <p className="m-0 t-caption">
            这张汇总表里没有识别到需要设置的参数 —— 各表的随机写法既不是可编辑的参数块，
            也不是命名公式或内联随机式（或该表是天气表）。此时新增列取值沿用模板内既有公式，
            无需在此设置。
          </p>
        )}
      </div>

      {/* 高级配置（R6 第三步：已抽为 ConfigFieldsForm；AdvField 随组件搬走）
          【A-30 · §264】已被专用入口接管的字段不在这里重复出现，只留一条「去哪改」的指针。 */}
      {(snap.moved ?? []).map((m) => (
        <p key={m.label} className="t-caption">
          「{m.label}」已移到 <strong>{m.where}</strong> —— 同一份配置，这里不再重复显示。
        </p>
      ))}
      <ConfigFieldsForm
        groups={advanced}
        values={values}
        onChange={(k, v) => setValues((s) => ({ ...s, [k]: v }))}
      />

      {/* 数据安全与修复（R6 第二步：已抽为 TemplateOps；父组件只留回执通道
          与 applyDefaults 需要的表单状态） */}
      <TemplateOps
        templateId={templateId}
        macro={snap.macro}
        reloadConfig={() => load(templateId)}
        onChanged={onChanged}
        note={opsNote}
        onNote={setOpsNote}
        err={opsErr}
        onErr={setOpsErr}
      />

      {/* —— 保存条 —— */}
      <div className="flex flex-col gap-3">
        <div className="rule" />
        <div className="flex flex-wrap items-center gap-3">
          <Button variant="primary" disabled={saving || !dirtyCount} onClick={() => void save()}>
            {saving ? '正在保存…' : '保存到汇总表'}
          </Button>
          <Button variant="quiet" disabled={saving || !dirtyCount}
                  onClick={() => { setValues({ ...snap.values }); setSwitches(Object.fromEntries(snap.switches.sheets.map((s) => [s.name, s.on]))) }}>
            放弃修改
          </Button>
          {dirtyCount ? (
            <Chip tone="warn">有 {dirtyCount} 项未保存</Chip>
          ) : (
            <span className="t-caption">没有未保存的改动</span>
          )}
          {/* 【2026-10-17 Q2 修复 · 一个被重构吞掉的功能入口】
              R6 第二步（1f4e9e4，抽运维岛为 TemplateOps）连带删掉了「⚙ 恢复默认配置」
              的**触发按钮**（它当时夹在运维区中间），却把 `applyDefaults`、`confirmReset`
              state 与下方整个 ConfirmDialog 都保留了下来 —— 于是 #14 这个功能变成**死代码**：
              确认框永远弹不出，`setConfirmReset(true)` 在全仓零调用，用户再也点不到。
              存活期间**全量门禁全绿**：没有任何用例断言"这个入口存在"（本轮补测才发现）。
              它属**表单职责**（只改 values / switches，不写盘），本就不该跟着运维岛走，
              现放回保存条与「放弃修改」并列。守护：TemplateConfigPanel.test.tsx 的
              「恢复默认（Q2）」两条（能点到、且确认后不发起写盘）。 */}
          <Button variant="quiet" disabled={saving} onClick={() => setConfirmReset(true)}>
            ⚙ 恢复默认配置
          </Button>
          <span className="ml-auto flex items-center gap-1.5 t-xs text-muted2">
            <Icons.refresh className="h-3.5 w-3.5" />
            保存前会校验文件是否被改动过；被 WPS/Excel 打开时会明确拒绝写入
          </span>
        </div>

        {saveErr ? (
          <p className="m-0 flex items-start gap-2 t-xs text-warn">
            <Chip tone="bad">保存失败</Chip>
            <span>{saveErr}</span>
          </p>
        ) : null}

        {result?.saved ? (
          <p className="m-0 t-xs text-ok">
            已写回汇总表：更新 <b>{result.updated}</b> 项 · 新增 <b>{result.appended}</b> 项 ·
            开关 <b>{result.switchesWritten}</b> 个
            <span className="text-muted2">
              （数值来自写盘结果，不是界面推断；同时已在同目录 <code>backups/</code> 留了写前备份）
            </span>
          </p>
        ) : null}
      </div>

      {/* P3-13 数据快照浏览弹层（R6 第一步：已抽为 TemplateDataPreview，
          父组件只传 sheet 选择态 + onClose） */}
      <TemplateDataPreview
        templateId={templateId}
        thresholdMm={thresholdMm}
        sheet={previewSheet}
        onClose={() => setPreviewSheet(null)}
      />

      {/* 恢复默认：列明重置范围（与桌面版确认框同口径），且明确"还没写盘" */}
      <ConfirmDialog
        open={confirmReset}
        title="恢复默认配置？"
        confirmLabel="填入默认值"
        onCancel={() => setConfirmReset(false)}
        onConfirm={() => { setConfirmReset(false); applyDefaults() }}
      >
        <p className="m-0 text-sm">
          即将把下列内容在<b className="text-ink">表单里</b>重置为默认值：
        </p>
        <ul className="mt-2 mb-0 pl-5 t-body">
          <li>生成设置与高级配置：共 {snap.groups.reduce((n, g) => n + g.fields.length, 0)} 项</li>
          <li>工作表启用开关：{snap.switches.total} 项（全部恢复为勾选）</li>
        </ul>
        <p className="mt-2 mb-0 t-caption">
          这一步<b className="text-ink">不会写回文件</b> —— 确认后还需要点「保存到汇总表」才生效；
          想要退回改动前的状态，点「放弃修改」即可。
        </p>
      </ConfirmDialog>
    </div>
  )
}

