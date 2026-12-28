import { useEffect, useState } from 'react'
import { Button, Card, Chip, ConfirmDialog, SectionHead } from './ui'
import { api } from '../lib/api'
import type { AppData } from '../types'
import { errorMessage } from '../lib/errors'
import { useToast } from '../toast'

/* --------------------------------------------------------------------------- *
 * 「数据与存储」卡片 —— 2026-10-15 接手 P2-2 第三阶段时从 Settings.tsx 抽出。
 *
 * 覆盖范围：落盘位置展示（FR-16，含复制）+「在这台电脑上打开」目录（白名单
 * 语义键）+ 上传件占用治理与清理（P2-8，含确认框）。三块的 state 与 handler
 * 都与本卡片**一一对应**（copy / openDir / refreshInv / pruneUploads），主组件
 * 不再持有也不读取其中任何一个，因此是纯结构搬迁：DOM 逐字保留。
 *
 * 为什么 props 收整个 data 而不是收窄字段：本卡片读 data.systemInfo?.paths、
 * data.systemInfo?.limits 与 data.templates.length 三处，且 PathRow 子件的
 * 取用面与「数据与存储」语义强绑定；整体传入让「本卡片依赖 data 的哪几个面」
 * 由 JSX 直接可见，避免再造一个一次性聚合类型。
 * --------------------------------------------------------------------------- */

/** 一行路径 + 复制按钮（复制失败会如实报错，不假装成功）
 *
 *  §233 · 台账 A-19：每行的「复制」可访问名带上这一行的标签 —— 设置页有多行路径，
 *  读屏用户连按 Tab 只听到「复制、复制、复制」时不知道会复制哪一行。 */
function PathRow({ label, value, onCopy }: { label: string; value: string; onCopy: (v: string) => void }) {
  return (
    <div className="info-item">
      <dt>{label}</dt>
      <dd className="flex items-start gap-2">
        <code className="min-w-0 flex-1 break-all rounded-1 bg-surface2 px-2 py-1 font-mono t-xs text-ink2">
          {value}
        </code>
        <button className="link shrink-0 t-xs" aria-label={`复制：${label}`} onClick={() => onCopy(value)}>复制</button>
      </dd>
    </div>
  )
}

export function StorageCard({ data }: { data: AppData }) {
  const toast = useToast()
  // 「打开目录」（FR-16）：忙态与结果都如实展示，失败不静默
  const [opening, setOpening] = useState<string | null>(null)
  const [openNote, setOpenNote] = useState<string | null>(null)
  const [openErr, setOpenErr] = useState<string | null>(null)
  // 2026-10-17 P0-2：诊断包导出（环境 + 日志尾部 + 崩溃转储 + 设置 + 最近任务事件）
  const [diagBusy, setDiagBusy] = useState(false)

  /**
   * 导出诊断包：现场报"追加失败"时，支持人员要的五样东西散在五处，用户不会收集 ——
   * 让他点一下就得到一个 zip。走与其它下载相同的「先 blob 再 a.click()」路径，
   * 失败**必须说出来**（磁盘满/后端异常时最容易被当成"点了没反应"）。
   */
  const exportDiagnose = async () => {
    setDiagBusy(true)
    try {
      const { blob, filename } = await api.diagnose()
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = filename
      document.body.appendChild(a)
      a.click()
      a.remove()
      setTimeout(() => URL.revokeObjectURL(url), 10_000)
      toast.show(`诊断包已导出：${filename}`, 'ok')
    } catch (err) {
      toast.show(`导出诊断包失败：${errorMessage(err)}`, 'error')
    } finally {
      setDiagBusy(false)
    }
  }

  const paths = data.systemInfo?.paths
  const limits = data.systemInfo?.limits

  const copy = async (value: string) => {
    try {
      await navigator.clipboard.writeText(value)
      toast.show('路径已复制', 'ok')
    } catch (err) {
      toast.show(`复制失败：${errorMessage(err)}（可手动选中复制）`, 'error')
    }
  }

  /** 在本机打开目录（FR-16）。后端只认白名单语义键；打开结果如实回报。 */
  const openDir = async (target: 'data' | 'reports' | 'uploads' | 'logs' | 'templateDir') => {
    setOpening(target)
    setOpenNote(null)
    setOpenErr(null)
    try {
      const r = await api.openFolder(target)
      setOpenNote(`已打开：${r.opened}`)
    } catch (err) {
      setOpenErr(errorMessage(err))
    } finally {
      setOpening(null)
    }
  }

  // —— P2-8 上传件占用治理 ——
  const [uploadsInv, setUploadsInv] = useState<{ files: { uploads: number; uploadMb: number } } | null>(null)
  const [uploadsErr, setUploadsErr] = useState<string | null>(null)
  const [pruning, setPruning] = useState(false)
  const [pruneOpen, setPruneOpen] = useState(false)
  const refreshInv = async () => {
    try {
      setUploadsInv(await api.maintenanceRecords())
      setUploadsErr(null)
    } catch (err) {
      setUploadsInv(null)
      setUploadsErr(errorMessage(err))
    }
  }
  useEffect(() => { void refreshInv() }, [])
  const pruneUploads = async () => {
    setPruning(true)
    try {
      const r = await api.pruneUploads(30)
      toast.show(`已清理 ${r.removed} 个上传件（${r.freedMb} MB）；台账记录保留`, 'ok')
      await refreshInv()
    } catch (err) {
      toast.show(`清理失败：${errorMessage(err)}`, 'error')
    } finally {
      setPruning(false)
    }
  }

  return (
    <>
      {/* ---------------- 数据与存储 ---------------- */}
      <Card className="card-flat">
        <SectionHead
          title="数据与存储"
          extra={<span className="t-body">本工具的全部落盘位置</span>}
        />
        {paths ? (
          // 【2026-09-17 布局整改】原顺序是 数据目录｜上传件目录 / 报表产物目录｜(空) /
          // 模板扫描目录(跨两列) / 上传上限｜文件类型 / 运行日志(跨两列) ——
          // 跨两列的项一旦落在右列已占用的行，右列就留出**一整块空洞**：
          // 实测截图里「上传件目录」到「允许的文件类型」之间空了一大片。
          // 现按语义重排并让跨列项落在行首，四条单值项两两成对 → 空洞消失：
          //   ① 落盘位置（数据 / 上传件）  ② 模板扫描源（跨两列）
          //   ③ 产物目录 ｜ 运行日志        ④ 上传限制（上限 ｜ 类型）
          <dl className="grid grid-cols-1 gap-4 lg:grid-cols-2">
            <PathRow label="数据目录（任务记录 / 上传件 / 报表产物）" value={paths.dataDir} onCopy={copy} />
            <PathRow label="上传件目录" value={paths.uploadDir} onCopy={copy} />
            <div className="info-item lg:col-span-2">
              <dt>模板汇总表扫描目录（把 .xlsm 放这里就能被识别）</dt>
              <dd className="flex flex-col gap-1.5">
                {paths.templateDirs.map((p) => (
                  <span key={p} className="flex items-start gap-2">
                    <code className="min-w-0 flex-1 break-all rounded-1 bg-surface2 px-2 py-1 font-mono t-xs text-ink2">{p}</code>
                    <button className="link shrink-0 t-xs" aria-label={`复制：模板目录 ${p}`} onClick={() => copy(p)}>复制</button>
                  </span>
                ))}
                <span className="t-caption">
                  已扫到 {data.templates.length} 个模板
                  {paths.frozen ? '（打包运行模式）' : '（源码运行模式）'}
                </span>
              </dd>
            </div>
            <PathRow label="报表产物目录" value={paths.reportsDir} onCopy={copy} />
            {paths.logFile ? (
              <div className="info-item">
                <dt>运行日志文件（与桌面版同一个文件）</dt>
                <dd className="flex items-start gap-2">
                  <code className="min-w-0 flex-1 break-all rounded-1 bg-surface2 px-2 py-1 font-mono t-xs text-ink2">{paths.logFile}</code>
                  <button className="link shrink-0 t-xs" aria-label={`复制：运行日志 ${paths.logFile}`} onClick={() => copy(paths.logFile as string)}>复制</button>
                </dd>
              </div>
            ) : <div />}
            <div className="info-item">
              <dt>单文件上传上限</dt>
              <dd>{limits ? `${limits.maxUploadMb} MB` : '—'}</dd>
            </div>
            <div className="info-item">
              <dt>允许的文件类型</dt>
              <dd>{limits ? `${limits.allowedExt.join(' / ')}` : '—'}</dd>
            </div>
          </dl>
        ) : (
          <p className="m-0 t-body">后端未返回路径信息（可能是较旧的后端版本）。</p>
        )}

        {/* 本工具是**本机**桌面程序（服务只绑 127.0.0.1），所以"打开目录"就是在这台
            机器上开资源管理器。后端只认白名单语义键，不接受任意路径。 */}
        {paths ? (
          <div className="mt-5 flex flex-col gap-3">
            <div className="flex flex-wrap items-center gap-3">
              <span className="t-title">在这台电脑上打开</span>
              <Button variant="quiet" disabled={opening !== null} onClick={() => openDir('data')}>数据目录</Button>
              <Button variant="quiet" disabled={opening !== null} onClick={() => openDir('templateDir')}>模板目录</Button>
              <Button variant="quiet" disabled={opening !== null} onClick={() => openDir('reports')}>报表产物</Button>
              <Button variant="quiet" disabled={opening !== null} onClick={() => openDir('uploads')}>上传件</Button>
              <Button variant="quiet" disabled={opening !== null} onClick={() => openDir('logs')}>日志目录</Button>
            </div>
            {openNote ? <p className="m-0 t-xs text-ok">{openNote}</p> : null}
            {openErr ? (
              <p className="m-0 flex items-start gap-2 t-xs text-warn">
                <Chip tone="bad">打开失败</Chip>
                <span>{openErr}</span>
              </p>
            ) : null}
            {/* 排障：把「现场说不清、支持人员要不到」的五样东西打成一个包 */}
            <div className="mt-1 flex flex-wrap items-center gap-3">
              <span className="t-title">排障</span>
              <Button variant="quiet" disabled={diagBusy} onClick={() => void exportDiagnose()}>
                {diagBusy ? '正在打包…' : '导出诊断包'}
              </Button>
              <span className="t-caption">
                环境 · 日志尾部 · 崩溃转储 · 设置 · 最近任务事件（路径已脱敏，可直接发回）
              </span>
            </div>
          </div>
        ) : null}
        {/* P2-8 上传件占用治理：备份有轮转，上传件此前只会涨——透明化 + 可清理 */}
        {paths ? (
          <div className="mt-4 flex flex-wrap items-center gap-3 t-caption">
            <span>
              上传件：{uploadsInv
                ? `${uploadsInv.files.uploads} 个文件 / ${uploadsInv.files.uploadMb} MB`
                : uploadsErr ? `统计失败：${uploadsErr}` : '统计中…'}
            </span>
            {uploadsErr ? (
              <Button variant="quiet" onClick={() => void refreshInv()}>重试统计</Button>
            ) : null}
            <Button variant="quiet" disabled={pruning || !uploadsInv || uploadsInv.files.uploads === 0}
                    onClick={() => setPruneOpen(true)}>
              {pruning ? '正在清理…' : '清理 30 天前已处理批次的文件'}
            </Button>
            <span className="text-muted2">只删文件本体，台账与状态保留；待校验批次不动。</span>
          </div>
        ) : null}
        {/* 清空是**破坏性**操作，只在一处提供入口（报表任务页＝记录的家），
            这里只负责告诉用户去哪儿、以及不会被删掉什么 —— 避免同一个危险动作有两个按钮。 */}
        <div className="rule my-5" />
        <p className="m-0 t-xs leading-relaxed text-muted">
          <b className="text-ink2">清空全部记录</b>：需要清空任务 / 数据批次 / 交付记录 / 上传件 / 报表产物时，
          到「<b>报表任务</b>」页点右上角的「清空全部记录」。该操作<b>不可撤销</b>，会先列出确切条数供你确认；
          它<b>不会</b>删除本页这些目录之外的东西 —— 尤其不会碰 exe 旁的 <code>backups/</code> 备份
          与你自己的汇总表。
        </p>
      </Card>

      {/* P2-8 清理确认框 */}
      <ConfirmDialog
        open={pruneOpen}
        title="清理 30 天前已处理批次的上传件？"
        confirmLabel="清理"
        busy={pruning}
        onCancel={() => { if (!pruning) setPruneOpen(false) }}
        onConfirm={() => { setPruneOpen(false); void pruneUploads() }}
      >
        <p className="m-0 text-sm">
          将删除「已校验 / 校验未通过」且创建超过 30 天的批次的上传文件本体；
          批次记录、任务与交付台账<b>全部保留</b>。待校验批次不受影响。
        </p>
        <p className="mt-2 mb-0 t-caption">
          清理后这些批次的「重新解析/列映射」不可用（源件已删），其余操作不受影响。
        </p>
      </ConfirmDialog>
    </>
  )
}
