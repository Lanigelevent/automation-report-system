// 运维岛：数据安全与修复（2026-10-09 自 TemplateConfigPanel 抽离，R6 第二步）
//
// 覆盖四类操作：修补宏（FR-09）/ 备份恢复（FR-13）/ 撤销上次追加（FR-15）/ 打开备份目录，
// 外加备份时间轴的展示与「选一份 → 确认 → 恢复」对话流。
//
// 抽离时的状态归属（本轮最关键的设计决定）：
//   · **子组件自有**：backups / showBackups / opsBusy / pendingRestore，以及
//     loadBackups / runOp / doRepair / doRestore / doUndo / openDir —— 这些只有
//     本岛在读在写，搬走即闭环。
//   · **父组件持有**：opsNote / opsErr。因为「恢复默认配置」（applyDefaults，属
//     **表单**职责）也要往同一个回执通道写一句话；若把通道锁在子组件里，父组件
//     就不得不拿命令式句柄去戳它。故回执通道做成受控 prop（note/onNote/err/onErr），
//     两个写者都能用，且没有隐藏的 API。
//   · **reloadConfig 回调**：runOp 成功后必须重读面板配置 + 备份清单 + 通知父组件。
//     配置加载是表单的职责，故由父组件把 `load` 包成回调传下来，不在本岛重复实现。
//
// 行为守卫：抽取前已在 TemplateConfigPanel.test.tsx 补了 5 例对话流特征测试
// （确认闸 / 异源警示 / 三个 API 调用与回执 / 失败报错 / 忙态互斥），
// 两类变异（绕过确认框、吞掉 setOpsErr）实测各自判红。
import { useCallback, useEffect, useState } from 'react'
import { Button, Chip, ConfirmDialog, Hint } from './ui'
import { BackupTimeline } from './BackupTimeline'
import { api } from '../lib/api'
import { errorMessage } from '../lib/errors'
import type {
  TplAutofillResult, TplBackupsPayload, TplConfigSnapshot, TplModulesReport,
} from '../types'

export function TemplateOps({
  templateId, macro, reloadConfig, onChanged, note, onNote, err, onErr,
}: {
  templateId: string
  macro: TplConfigSnapshot['macro']
  reloadConfig: () => Promise<void> | void
  onChanged: () => void
  note: string | null
  onNote: (v: string | null) => void
  err: string | null
  onErr: (v: string | null) => void
}) {
  const [backups, setBackups] = useState<TplBackupsPayload | null>(null)
  const [showBackups, setShowBackups] = useState(false)
  const [opsBusy, setOpsBusy] = useState<string | null>(null)
  const [pendingRestore, setPendingRestore] = useState<string | null>(null)
  // 「撤销本次运行」同样是破坏性操作（回滚已写进汇总表的数据），此前点下去直接执行。
  const [confirmUndo, setConfirmUndo] = useState(false)
  // —— 模板模块体检 / 自动补全（2026-10-23 · 「天气查询集成进面板」）——
  const [modules, setModules] = useState<TplModulesReport | null>(null)
  const [autofill, setAutofill] = useState<TplAutofillResult | null>(null)

  /** 拉备份清单。跟着模板变化走 —— 「撤销上次追加」必须显示"会回到哪一份"。 */
  const loadBackups = useCallback(async (id: string) => {
    if (!id) {
      setBackups(null)
      return
    }
    try {
      setBackups(await api.templateBackups(id))
    } catch {
      setBackups(null)             // 清单拉不到不该阻塞主流程；界面上会退化为"先读一次再撤"
    }
  }, [])

  useEffect(() => { void loadBackups(templateId) }, [templateId, loadBackups])

  /** 运维动作的统一包裹：忙态、错误、成功回执，并**重新读一遍**确保界面反映落盘事实 */
  const runOp = useCallback(async (key: string, fn: () => Promise<string>) => {
    setOpsBusy(key)
    onErr(null)
    onNote(null)
    try {
      onNote(await fn())
      await reloadConfig()
      await loadBackups(templateId)
      onChanged()
    } catch (e) {
      onErr(errorMessage(e))
    } finally {
      setOpsBusy(null)
    }
  }, [templateId, reloadConfig, loadBackups, onChanged, onNote, onErr])

  const doRepair = () => runOp('repair', async () => {
    const r = await api.repairTemplateMacro(templateId)
    return r.repaired
      ? `宏已修复/确认完整${r.donor ? `（donor：${r.donor}）` : ''}`
      : '修补指令已执行，但宏状态仍需人工确认（详见下方宏状态）'
  })

  /**
   * 模板模块体检（只读）：看汇总表缺哪些「天气查询」链路上的结构件。
   * ⚠ 体检**不猜**：认不出的模块一律列进"缺失"，让人看到事实而不是看到"已就绪"。
   */
  const doInspect = useCallback(async () => {
    if (!templateId) return
    setOpsBusy('inspect')
    onErr(null)
    try {
      const rep = await api.templateModules(templateId)
      setModules(rep)
      setAutofill(null)
      onNote(rep.missing.length
        ? `体检发现 ${rep.missing.length} 项缺失（见下方清单），可点「自动补全」修复。`
        : '体检通过：天气查询所需的模块都在。')
    } catch (e) {
      onErr(errorMessage(e))
    } finally {
      setOpsBusy(null)
    }
  }, [templateId, onNote, onErr])

  /**
   * 自动补全缺失模块（幂等；只补结构、**不补密钥**）。
   * 补完把"补了什么 / 什么没补成"逐条摊开 —— 没补成的必须看得见。
   */
  const doAutofill = useCallback(async () => {
    if (!templateId) return
    setOpsBusy('autofill')
    onErr(null)
    try {
      const r = await api.autofillTemplateModules(templateId)
      setAutofill(r)
      setModules(r.after ?? null)
      const done = r.created.length + r.appended.length + r.renamed.length
      const undone = r.skipped.length + r.errors.length
      onNote(undone
        ? `已补全 ${done} 项；另有 ${undone} 项未处理（见下方清单）。`
        : `已补全 ${done} 项${r.backup ? `（写前已备份：${r.backup}）` : ''}。`)
      onChanged()
    } catch (e) {
      onErr(errorMessage(e))
    } finally {
      setOpsBusy(null)
    }
  }, [templateId, onNote, onErr, onChanged])

  const doRestore = (name: string) => runOp('restore', async () => {
    const r = await api.restoreTemplate(templateId, name)
    // 【2026-10-22】preBackup 为空 = 恢复前的自动备份**没能生成** ⇒ 本次覆盖**无法再撤销**。
    // 此前这里只是"不显示那句话"，用户看不到任何提示 ⇒ 以为还能撤销。必须**明说**。
    return `已恢复（用 ${r.backup}）${r.preBackup ? ' · 恢复前的版本已另存，可再次撤销' : ' · ⚠ 恢复前的版本未能另存，本次无法再撤销'}`
  })

  const doUndo = () => runOp('undo', async () => {
    const r = await api.undoLastAppend(templateId)
    // 【2026-10-23 · U1】撤销的**范围**必须说出来：回到「本次运行开始前」= 整轮撤干净；
    // 只有「最后一次写盘前」= **只撤了最后一期**，其余几期还在文件里（用户会误以为已回滚）。
    const scope = r.scope === '本次运行' ? ' · 已回到「本次运行开始前」（整轮撤干净）'
      : r.scope ? ` · ⚠ 只退回到「${r.scope}」（本次运行的更早几期仍在文件里，未撤干净）` : ''
    const warn = r.scopeWarning ? ` · ⚠ ${r.scopeWarning}` : ''
    return `已撤销上次追加（回到 ${r.backup}）${scope}${warn}${r.preBackup ? ' · 撤销前的版本已另存，可再次撤销' : ' · ⚠ 撤销前的版本未能另存，本次无法再撤销'}`
  })

  /** 打开本机目录（面包屑式透明：把后端真正打开的路径回显出来） */
  const openDir = (target: 'template' | 'backups' | 'logs') => runOp(`open-${target}`, async () => {
    const r = await api.openFolder(target, templateId)
    return `已打开：${r.opened}`
  })

  return (
    <>
      {/* —— ④ 数据安全与修复（FR-09 修补宏 / FR-13 备份恢复 / FR-15 撤销）—— */}
      <div>
        <h3 className="m-0 mb-3 t-title">数据安全与修复</h3>

        {/* 宏完整性：读配置时就已经自检过，这里只是把结论摆出来 */}
        <div className="flex flex-wrap items-center gap-3 rounded-1 border border-line bg-surface2 px-3 py-2.5">
          <Chip tone={macro.ok ? 'ok' : 'warn'}>
            {macro.ok ? '宏完整' : macro.hasBin ? '宏未打补丁' : '宏缺失'}
          </Chip>
          <span className="min-w-0 flex-1 t-caption">
            {macro.hint
              ?? `模板内嵌宏自检通过（${macro.parts} 个 OOXML 部件）`}
          </span>
          <Button variant="quiet" disabled={opsBusy !== null} onClick={() => void doRepair()}>
            {opsBusy === 'repair' ? '修补中…' : '修补宏'}
          </Button>
        </div>

        {/* 模板模块体检 / 自动补全（2026-10-23 ·「天气查询集成进面板」） */}
        <div className="mt-3 flex flex-wrap items-center gap-3 rounded-1 border border-line bg-surface2 px-3 py-2.5">
          <Chip tone={modules && modules.missing.length === 0 ? 'ok' : modules ? 'warn' : 'blue'}>
            {modules
              ? (modules.missing.length ? `缺 ${modules.missing.length} 项` : '模块齐全')
              : '未体检'}
          </Chip>
          <span className="min-w-0 flex-1 t-caption">
            体检天气查询所需的结构件（天气表 / 天气 API 配置块 / 地理缓存表 / 天气缓存表）；
            自动补全只补结构，<b className="text-ink">不写入任何密钥</b>，缺 Key 时由免费接口兜底。
          </span>
          <Button variant="quiet" disabled={opsBusy !== null || !templateId}
                  onClick={() => void doInspect()}>
            {opsBusy === 'inspect' ? '体检中…' : '体检'}
          </Button>
          <Button variant="quiet" disabled={opsBusy !== null || !templateId}
                  onClick={() => void doAutofill()}>
            {opsBusy === 'autofill' ? '补全中…' : '自动补全'}
          </Button>
        </div>

        {modules && modules.missing.length > 0 ? (
          <ul className="mt-2 mb-0 flex list-disc flex-col gap-1 pl-5 t-xs text-warn">
            {modules.missing.map((m) => <li key={m}>{m}</li>)}
          </ul>
        ) : null}

        {autofill ? (
          <div className="mt-2 flex flex-col gap-1 t-xs text-muted2">
            {[...autofill.created, ...autofill.renamed, ...autofill.appended,
              ...autofill.written_formulas].map((m) => (
              <span key={`ok-${m}`}>✓ {m}</span>
            ))}
            {[...autofill.skipped, ...autofill.errors].map((m) => (
              <span key={`skip-${m}`} className="text-warn">! {m}</span>
            ))}
          </div>
        ) : null}

        {/* 备份与撤销 */}
        <div className="mt-3 flex flex-wrap items-center gap-3">
          <Button variant="quiet" disabled={opsBusy !== null || !(backups?.latestPrerunName || backups?.latestAutoName)}
                  onClick={() => setConfirmUndo(true)}>
            {opsBusy === 'undo' ? '撤销中…' : '↺ 撤销本次运行'}
          </Button>
          <Button variant="quiet" onClick={() => setShowBackups((v) => !v)}>
            {showBackups ? '收起历史备份' : `历史备份（${backups?.items.length ?? 0}）`}
          </Button>
          <Button variant="quiet" disabled={opsBusy !== null} onClick={() => openDir('backups')}>
            打开备份目录
          </Button>
          <Button variant="quiet" disabled={opsBusy !== null} onClick={() => openDir('template')}>
            打开模板目录
          </Button>
          <span className="min-w-0 flex-1 t-xs text-muted2">
            {backups?.latestPrerunName
              ? '撤销会回到「本次运行开始前」（预运行快照，整轮撤干净）；恢复前会先把当前版本另存，可链式回退。'
              : backups?.latestAutoName
                ? '⚠ 没有预运行快照 ⇒ 撤销只会退回到「最后一次写盘前」（本次运行的更早几期仍在文件里）；恢复前会先把当前版本另存，可链式回退。'
                : '还没有可用备份：尚未执行过写操作，或备份已被轮转清理。'}
          </span>
        </div>

        {showBackups ? (
          <div className="mt-3 rounded-1 border border-line bg-surface2 p-3">
            {/* 2026-09-18 排版精简：计数留明面（是数据），列举口径收进角标 */}
            <p className="m-0 mb-2 flex items-center gap-1 t-xs text-muted2">
              共 {backups?.items.length ?? 0} 份受管备份（同源优先，各自按新 → 旧）
              <Hint label="什么会被列为备份">
                只列本工具生成的 <code>.自动备份_</code> / <code>.预运行_</code>，
                <b className="text-ink">你自己的文件不会被当成备份</b>。
                {backups?.otherSourceCount
                  ? ` 其中 ${backups.otherSourceCount} 份来自其他汇总表（backups/ 是同目录共享的），已标出来。`
                  : ''}
              </Hint>
            </p>
            {backups?.items.length ? (
              // 【P2-3】扁平清单换成按日期归组的时间轴。清单顺序 / 恢复按钮可访问名 /
              // 确认闸与异源警示一律留在模板层，视觉层只负责「哪天动过表」。
              <div className="max-h-[320px] overflow-y-auto pr-1">
                <BackupTimeline
                  items={backups.items}
                  onRestore={(name) => setPendingRestore(name)}
                  busy={opsBusy !== null}
                />
              </div>
            ) : (
              <p className="m-0 t-caption">目录里还没有受管备份（{backups?.dir ?? 'backups/'}）。</p>
            )}
          </div>
        ) : null}

        {note ? <p className="mt-3 mb-0 t-xs text-ok">{note}</p> : null}
        {err ? (
          <p className="mt-3 mb-0 flex items-start gap-2 t-xs text-warn">
            <Chip tone="bad">操作失败</Chip>
            <span>{err}</span>
          </p>
        ) : null}
      </div>

      {/* 恢复是**覆盖当前汇总表**的破坏性操作：确认框必须说清要回到哪一份，
          且初始焦点落在「取消」上（ConfirmDialog 已保证）。 */}
      <ConfirmDialog
        open={confirmUndo}
        title="撤销本次运行？"
        confirmLabel="撤销本次运行"
        busy={opsBusy === 'undo'}
        onCancel={() => setConfirmUndo(false)}
        onConfirm={() => {
          setConfirmUndo(false)
          void doUndo()
        }}
      >
        <p className="m-0 mb-3 text-sm">
          将把汇总表回滚到<b>本次运行之前</b>的备份，本次追加的数据会从文件里去掉。
        </p>
        <p className="m-0 text-sm text-warn">
          ⚠ 回滚范围取决于备份点：若只退到「最后一次写盘前」，本次运行的更早几期仍留在文件里，
          回执里会写明实际退到哪一步。撤销前会自动另存一份当前版本（生成失败时回执会明说无法再撤销）。
        </p>
      </ConfirmDialog>

      <ConfirmDialog
        open={pendingRestore !== null}
        title="用这份备份覆盖当前汇总表？"
        confirmLabel="恢复"
        busy={opsBusy === 'restore'}
        onCancel={() => setPendingRestore(null)}
        onConfirm={() => {
          const name = pendingRestore
          setPendingRestore(null)
          if (name) void doRestore(name)
        }}
      >
        <p className="m-0 text-sm">
          将用下面这份备份覆盖当前汇总表：
        </p>
        <pre className="mt-2 mb-0 whitespace-pre-wrap break-all rounded-1 bg-surface2 p-2.5 font-mono t-caption">
          {backups?.items.find((b) => b.name === pendingRestore)?.describe ?? pendingRestore ?? ''}
        </pre>
        {/* 不同源的备份恢复进来 = 把别的表的版面/宏盖到当前表上 —— 必须明确警示 */}
        {(() => {
          const it = backups?.items.find((b) => b.name === pendingRestore)
          if (!it || it.sameSource) return null
          return (
            <p className="mt-2 mb-0 flex items-start gap-2 t-xs text-warn">
              <Chip tone="bad">来源不同</Chip>
              <span>
                这份备份来自 <b className="text-ink">{it.sourceName}</b>，不是当前的
                <b className="text-ink">{backups?.templateStem}</b>。用它覆盖会把别的表的
                版面与宏盖到当前表上，通常不是你想要的。
              </span>
            </p>
          )
        })()}
        <p className="mt-2 mb-0 t-caption">
          覆盖前会自动把<b className="text-ink">当前版本</b>另存一份到 <code>backups/</code>，
          因此可以再次撤销回到。
        </p>
      </ConfirmDialog>
    </>
  )
}
