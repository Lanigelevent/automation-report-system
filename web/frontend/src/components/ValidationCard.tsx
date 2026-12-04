import { useEffect, useRef, useState } from 'react'
import { Button, Card, SectionHead, Toggle } from './ui'
import { api } from '../lib/api'
import type { Settings, SharedDataKey } from '../types'
import { errorMessage } from '../lib/errors'
import { useToast } from '../toast'

/* --------------------------------------------------------------------------- *
 * 「数据校验」卡片 —— 2026-10-15 接手 P2-2 第二阶段时从 Settings.tsx 抽出。
 *
 * 覆盖范围：累计位移阈值（FR：设置页真实入口）+ P0-2 测点台账（含文件导入）
 * + P1-7 演练模式开关。三块的 state 与 handler 都与本卡片**一一对应**，
 * 主组件不再持有也不读取其中任何一个，因此是纯结构搬迁：DOM 逐字保留。
 *
 * 为什么 props 只收 settings 而不是整个 data：本卡片只读
 * `settings.validationRules` / `settings.pointLedger` / `settings.preferSimulation`，
 * 不碰 systemInfo / engine —— 收窄入参让依赖面显式可见。
 * --------------------------------------------------------------------------- */

/**
 * 「数据校验」子卡：阈值 + 测点台账 + 演练模式（P1-7）。
 *
 * ⚠ 三处保存都必须回调 `onChanged(['settings'])`（W3-1 的 E2E 抓出来的真缺陷）：
 * 本卡片的显示值**全部来自 props `settings`**，而 `api.patchSettings` 只改服务端。
 * 原先保存后不请求重拉 ⇒ 开关"弹回去"、阈值与台账回到旧值 —— 后端已经改好，
 * 界面却说自己没改（用户症状：演练模式点了没用，于是反复点，每点一次都在把同一个值再写一遍）。
 * 同类卡片 `ScheduleCard` 一直是用 PATCH 的返回值更新本地 state 的；这里走 App 已有的
 * 定向重拉通道（`onChangedScoped`），不新建第二份"本地猜测的状态"。
 */
export function ValidationCard({ settings, onChanged }: {
  settings?: Settings | null
  /** 写成功后请求**定向重拉**（App 传 `onChangedScoped`）；不传则退化为"保存后不刷新"（仅供独立单测） */
  onChanged?: (scope?: SharedDataKey[]) => void
}) {
  const toast = useToast()

  // 数据校验阈值（2026-09-25 用户视角审查：此前规则卡说"可在 /api/system/settings
  // 调整"，设置页却根本没有入口——现在补上真实的编辑器）
  const rules = settings?.validationRules
  const [threshold, setThreshold] = useState<string>('')
  const [thresholdDirty, setThresholdDirty] = useState(false)
  const [savingThreshold, setSavingThreshold] = useState(false)
  useEffect(() => {
    if (!thresholdDirty) setThreshold(String(rules?.thresholdMm ?? 30))
  }, [rules, thresholdDirty])

  /** 保存校验阈值：必须携带**完整** validationRules（后端按整对象替换，缺键会被丢掉） */
  const saveThreshold = async () => {
    const v = Number(threshold)
    if (!Number.isFinite(v) || v <= 0) {
      toast.show('阈值必须为正数（毫米）', 'error')
      return
    }
    setSavingThreshold(true)
    try {
      await api.patchSettings({
        validationRules: { ...(rules ?? {}), thresholdMm: v },
      })
      setThresholdDirty(false)
      onChanged?.(['settings'])
      toast.show(`已更新：累计位移阈值 ${v} mm`, 'ok')
    } catch (err) {
      toast.show(`保存失败：${errorMessage(err)}`, 'error')
    } finally {
      setSavingThreshold(false)
    }
  }

  // —— P0-2 测点台账：白名单规则的真实比对依据 ——
  const [ledgerText, setLedgerText] = useState('')
  const [ledgerDirty, setLedgerDirty] = useState(false)
  const [savingLedger, setSavingLedger] = useState(false)
  useEffect(() => {
    if (!ledgerDirty) setLedgerText((settings?.pointLedger ?? []).join('\n'))
  }, [settings, ledgerDirty])
  const saveLedger = async () => {
    setSavingLedger(true)
    try {
      const lines = ledgerText.split('\n').map((x) => x.trim()).filter(Boolean)
      await api.patchSettings({ pointLedger: lines })
      setLedgerDirty(false)
      onChanged?.(['settings'])
      toast.show(`已保存台账：${lines.length} 个测点编号`, 'ok')
    } catch (err) {
      toast.show(`保存失败：${errorMessage(err)}`, 'error')
    } finally {
      setSavingLedger(false)
    }
  }

  // —— P0-2 强化：台账文件导入（xlsx/csv/txt）。只解析回填，客户看过再保存 ——
  const ledgerFileRef = useRef<HTMLInputElement>(null)
  const [importingLedger, setImportingLedger] = useState(false)
  const importLedgerFile = async (file: File) => {
    setImportingLedger(true)
    try {
      const r = await api.importLedger(file)
      setLedgerText(r.points.join('\n'))
      setLedgerDirty(true)
      toast.show(`已从「${file.name}」导入 ${r.total} 个测点编号（${r.note}），请确认后保存`, 'ok')
    } catch (err) {
      toast.show(`导入失败：${errorMessage(err)}`, 'error')
    } finally {
      setImportingLedger(false)
    }
  }

  // —— P1-7 演练模式 ——
  const preferSim = settings?.preferSimulation ?? false
  const [savingPreferSim, setSavingPreferSim] = useState(false)
  const savePreferSim = async (v: boolean) => {
    setSavingPreferSim(true)
    try {
      await api.patchSettings({ preferSimulation: v })
      onChanged?.(['settings'])
      toast.show(v ? '已开启演练模式：新任务按沙箱模拟执行' : '已关闭演练模式：恢复真实执行', 'ok')
    } catch (err) {
      toast.show(`保存失败：${errorMessage(err)}`, 'error')
    } finally {
      setSavingPreferSim(false)
    }
  }

  // —— R4-4「允许的目录」：日报表 / PDF 输出可以落在哪些目录 ——
  // 为什么需要它：R4-4 起 dailyPath / pdfPath 必须落在**已配置的根**之内（越界 ⇒ 400），
  // 否则「把 PDF 写进任意已存在目录」这件事对局域网上的调用者是开着的。
  // 但交付目录（如 D:\交付\）不在默认根里 —— 用户必须**显式登记**一次，
  // 这正是「允许任意路径」与「拒绝任意路径」之间那条可审计的中间地带。
  const [rootsText, setRootsText] = useState('')
  const [rootsDirty, setRootsDirty] = useState(false)
  const [savingRoots, setSavingRoots] = useState(false)
  useEffect(() => {
    if (!rootsDirty) setRootsText((settings?.pathRoots ?? []).join('\n'))
  }, [settings, rootsDirty])
  const saveRoots = async () => {
    setSavingRoots(true)
    try {
      const lines = rootsText.split('\n').map((x) => x.trim()).filter(Boolean)
      await api.patchSettings({ pathRoots: lines })
      setRootsDirty(false)
      onChanged?.(['settings'])
      toast.show(`已保存允许的目录：${lines.length} 个`, 'ok')
    } catch (err) {
      toast.show(`保存失败：${errorMessage(err)}`, 'error')
    } finally {
      setSavingRoots(false)
    }
  }

  return (
    <Card className="card-flat">
      <SectionHead
        title="数据校验"
        extra={<span className="t-body">上传批次时按这些规则判定</span>}
      />
      <div className="flex flex-wrap items-end gap-x-6 gap-y-4">
        <div className="flex flex-col gap-1.5">
          <label className="t-title" htmlFor="threshold">累计位移阈值（mm）</label>
          <input
            id="threshold"
            type="number"
            min={0.1}
            step={0.5}
            className="w-[140px] rounded-1 border border-line bg-surface2 px-3 py-2.5 text-sm outline-none transition-colors duration-base focus:border-blue"
            value={threshold}
            onChange={(e) => { setThreshold(e.target.value); setThresholdDirty(true) }}
          />
          <span className="t-caption">|累计值| ≥ 阈值记为超限提醒。告警只提示、不阻断生成报表。</span>
        </div>
        <Button
          variant="primary"
          disabled={savingThreshold || !thresholdDirty}
          onClick={() => void saveThreshold()}
        >
          {savingThreshold ? '正在保存…' : '保存阈值'}
        </Button>
      </div>

      {/* P0-2 测点台账：白名单规则据它真实比对（此前恒报 0 且界面无处导入） */}
      <div className="rule my-5" />
      <div className="flex flex-col gap-3">
        <SectionHead
          title="测点台账"
          extra={
            <span className="t-body">
              {settings?.pointLedger?.length
                ? `已登记 ${settings.pointLedger.length} 个测点编号`
                : '尚未导入——导入后白名单规则真实比对'}
            </span>
          }
        />
        <textarea
          aria-label="测点台账（每行一个测点编号）"
          rows={5}
          className={`${'rounded-1 border border-line bg-surface2 px-3 py-2.5 font-mono text-sm outline-none transition-colors duration-base focus:border-blue'}`}
          placeholder={'每行一个测点编号，例如：\nCX-01\nCX-02\nCX-03'}
          value={ledgerText}
          onChange={(e) => { setLedgerText(e.target.value); setLedgerDirty(true) }}
        />
        <div className="flex flex-wrap items-center gap-3">
          <Button variant="primary" disabled={savingLedger || !ledgerDirty}
                  onClick={() => void saveLedger()}>
            {savingLedger ? '正在保存…' : '保存台账'}
          </Button>
          {/* P0-2 强化：台账文件导入（xlsx/csv/txt），替代纯手输 */}
          <input
            ref={ledgerFileRef}
            type="file"
            accept=".xlsx,.csv,.txt"
            className="hidden"
            onChange={(e) => {
              const f = e.target.files?.[0]
              if (f) void importLedgerFile(f)
              e.target.value = ''
            }}
          />
          <Button variant="quiet" disabled={importingLedger} onClick={() => ledgerFileRef.current?.click()}>
            {importingLedger ? '正在导入…' : '从文件导入台账…'}
          </Button>
          <span className="t-caption">
            解析批次时会读取「测点编号」列并与台账比对；未登记的测点判为「校验未通过」。
          </span>
        </div>
      </div>

      {/* P1-7 演练模式：有 WPS 的客户也能安全试配置，不再依赖命令行 */}
      <div className="rule my-5" />
      <Toggle
        id="prefersim"
        checked={preferSim}
        label="演练模式（不驱动真实 WPS、不写真实汇总表）"
        disabled={savingPreferSim}
        onChange={(v) => void savePreferSim(v)}
      />
      <p className="mt-1.5 mb-0 t-caption">
        开启后，即便本机装有 WPS，新生成的任务也按沙箱模拟执行（产物为标注「（模拟）」的占位文件）。
        适合安全试配置、演示与培训；关闭即恢复真实执行。
      </p>

      {/* R4-4 路径策略：日报表 / PDF 输出只能落在「被允许的目录」内 */}
      <div className="rule my-5" />
      <div className="flex flex-col gap-3">
        <SectionHead
          title="允许的目录"
          extra={
            <span className="t-body">
              {settings?.pathRoots?.length
                ? `已登记 ${settings.pathRoots.length} 个目录`
                : '未登记——日报表 / PDF 只能落在模板目录与数据目录'}
            </span>
          }
        />
        <textarea
          aria-label="允许的目录（每行一个目录路径）"
          rows={3}
          className="rounded-1 border border-line bg-surface2 px-3 py-2.5 font-mono text-sm outline-none transition-colors duration-base focus:border-blue"
          placeholder={'每行一个目录路径，例如：\nD:\\交付\\\nE:\\报表输出\\'}
          value={rootsText}
          onChange={(e) => { setRootsText(e.target.value); setRootsDirty(true) }}
        />
        <div className="flex flex-wrap items-center gap-3">
          <Button variant="primary" disabled={savingRoots || !rootsDirty}
                  onClick={() => void saveRoots()}>
            {savingRoots ? '正在保存…' : '保存允许的目录'}
          </Button>
          <span className="t-caption">
            出于安全，日报表与 PDF <b>不允许</b>写到未登记的目录（防止本机任意程序借本服务改动文件）。
            模板目录与数据目录默认已允许；此处用于追加交付目录。
          </span>
        </div>
      </div>
    </Card>
  )
}
