import { useCallback, useEffect, useState } from 'react'
import { Button, Card, Chip, ConfirmDialog, SectionHead } from './ui'
import { api } from '../lib/api'
import type { StagedUpdate, UpdateCheck, UpdateStatus } from '../types'
import { errorMessage } from '../lib/errors'
import { useToast } from '../toast'

/* --------------------------------------------------------------------------- *
 * 「软件更新」卡片（W1-2 · F-1）—— 检查 → 下载双验 → **退出时**静默安装。
 *
 * 为什么只有「退出时安装」：安装器要替换的正是本程序自己的 exe/模块，
 * 程序还活着时文件被占用，安装必失败；且 Windows 不允许覆盖正在运行的 exe。
 * 故这里只做到「下载 + 双验 + 暂存 + 记下用户确认」，真正启动安装器由桌面外壳
 * 在窗口关闭后执行（web/desktop_shell.py::_apply_pending_update_on_exit）。
 *
 * 信任锚不在这里：更新源 URL 与签名指纹**只来自后端环境变量**，界面既不传也不
 * 覆盖（界面被 XSS 后改不了「该信谁」）。界面只如实展示配置状态与原因。
 *
 * 自闭合子卡（同 ScheduleCard/ValidationCard）：state/handler 与本卡一一对应，
 * Settings 主组件不持有也不读取其中任何一个 ⇒ 纯增量挂载。
 * --------------------------------------------------------------------------- */

function fmtSize(n?: number | null): string {
  if (!n || n <= 0) return '—'
  const mb = n / (1024 * 1024)
  return mb >= 1 ? `${mb.toFixed(1)} MB` : `${Math.max(1, Math.round(n / 1024))} KB`
}

function shortSha(s?: string): string {
  return s ? `${s.slice(0, 12)}…` : '—'
}

export function UpdateCard() {
  const toast = useToast()
  const [status, setStatus] = useState<UpdateStatus | null>(null)
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [checking, setChecking] = useState(false)
  const [check, setCheck] = useState<UpdateCheck | null>(null)
  const [downloading, setDownloading] = useState(false)
  const [confirmOpen, setConfirmOpen] = useState(false)
  const [busy, setBusy] = useState(false)

  const staged: StagedUpdate | null = status?.staged ?? null
  const configured = status?.configured ?? false

  const load = useCallback(async () => {
    setLoading(true)
    setLoadError(null)
    try {
      setStatus(await api.updateStatus())
    } catch (err) {
      setLoadError(errorMessage(err))
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => { void load() }, [load])

  const runCheck = async () => {
    setChecking(true)
    try {
      const res = await api.checkUpdate()
      setCheck(res)
      if (!res.updateAvailable) toast.show(`已是最新版本（${res.currentVersion}）`, 'ok')
    } catch (err) {
      toast.show(`检查更新失败：${errorMessage(err)}`, 'error')
    } finally {
      setChecking(false)
    }
  }

  const download = async () => {
    setDownloading(true)
    try {
      const next = await api.downloadUpdate()
      setStatus((prev) => (prev ? { ...prev, staged: next } : prev))
      toast.show('已下载并通过 SHA256 + 数字签名双验（尚未安装）', 'ok')
    } catch (err) {
      // 后端把原因说得很具体（哈希不符 / 签名不受信 / 指纹不符 / 主机不在白名单），
      // 照实转达 —— 这里最忌讳「下载失败，请重试」这种让人无限重试的空话。
      toast.show(`下载失败：${errorMessage(err)}`, 'error')
    } finally {
      setDownloading(false)
    }
  }

  const confirmInstall = async () => {
    setBusy(true)
    try {
      const next = await api.confirmInstallOnExit()
      setStatus((prev) => (prev ? { ...prev, staged: next } : prev))
      setConfirmOpen(false)
      toast.show('已设置：关闭本程序后将静默安装更新', 'ok')
    } catch (err) {
      toast.show(`设置失败：${errorMessage(err)}`, 'error')
    } finally {
      setBusy(false)
    }
  }

  const cancelStaged = async () => {
    setBusy(true)
    try {
      await api.cancelUpdate()
      setStatus((prev) => (prev ? { ...prev, staged: null } : prev))
      setCheck(null)
      toast.show('已取消暂存并删除安装包', 'ok')
    } catch (err) {
      toast.show(`取消失败：${errorMessage(err)}`, 'error')
    } finally {
      setBusy(false)
    }
  }

  return (
    <Card className="card-flat">
      <SectionHead
        title="软件更新"
        action={
          <Button variant="quiet" disabled={loading} onClick={() => void load()}>
            {loading ? '正在读取…' : '刷新状态'}
          </Button>
        }
      />

      {loadError ? (
        <p className="m-0 t-body text-danger">读取更新状态失败：{loadError}</p>
      ) : (
        <>
          <p className="mt-0 mb-0 t-body">
            当前版本 <b className="text-ink">{status?.currentVersion ?? '—'}</b>
            {configured ? (
              <span className="text-muted"> · 更新源 {status?.manifestHost}</span>
            ) : null}
          </p>

          {!configured ? (
            <div className="mt-3">
              <Chip tone="warn">未启用在线更新</Chip>
              <p className="mt-2 mb-0 t-caption">
                {status?.reason || '管理员尚未配置更新源；本机不会发起任何更新检查请求。'}
              </p>
              <details className="mt-2">
                <summary className="t-caption cursor-pointer">管理员配置说明</summary>
                <ul className="mt-2 mb-0 flex list-none flex-col gap-1.5 p-0 t-caption">
                  <li>
                    <code>MONITOR_UPDATE_MANIFEST_URL</code>：版本清单的 HTTPS 地址
                  </li>
                  <li>
                    <code>MONITOR_UPDATE_SIGNER_THUMBPRINT</code>：签名证书指纹（<b>必需</b>；
                    没有它只能检查、不能下载安装 —— 无法核对签名人）
                  </li>
                  <li>
                    <code>MONITOR_UPDATE_HOSTS</code>：安装包所在主机白名单（逗号分隔，可选）
                  </li>
                </ul>
              </details>
            </div>
          ) : (
            <div className="mt-4 flex flex-wrap items-center gap-3">
              <Button disabled={checking} onClick={() => void runCheck()}>
                {checking ? '正在检查…' : '检查更新'}
              </Button>
              {check ? (
                check.updateAvailable ? (
                  <span className="t-body">
                    发现新版本 <b className="text-ink">{check.latest}</b>
                    {check.publishedAt ? <span className="text-muted">（{check.publishedAt}）</span> : null}
                    {check.required ? <Chip tone="bad" className="ml-2">低于最低支持版本</Chip> : null}
                  </span>
                ) : (
                  <span className="t-body text-muted">已是最新版本（{check.currentVersion}）</span>
                )
              ) : (
                <span className="t-caption">检查只读取版本清单，不会上传任何业务数据。</span>
              )}
            </div>
          )}

          {check?.updateAvailable && configured ? (
            <div className="mt-3 flex flex-col gap-2">
              <div className="flex flex-wrap items-center gap-3">
                <Button variant="primary" disabled={downloading} onClick={() => void download()}>
                  {downloading ? '正在下载并校验…' : '下载并校验'}
                </Button>
                <span className="t-caption">
                  安装包 {fmtSize(check.installerSize)} · SHA256 {shortSha(check.sha256)}
                  {' '}· 下载后需同时通过哈希与数字签名两道校验才会暂存。
                </span>
              </div>
              <p className="m-0 t-caption">
                发布说明：
                <a href={check.notesUrl} target="_blank" rel="noreferrer" className="text-blue underline">
                  {check.notesUrl}
                </a>
              </p>
              {check.warnings.map((w) => (
                <p key={w} className="m-0 t-caption text-warn">⚠ {w}</p>
              ))}
            </div>
          ) : null}

          {staged ? (
            <>
              <div className="rule my-5" />
              <SectionHead title="已下载的更新" />
              {staged.broken ? (
                <p className="m-0 t-body text-danger">
                  暂存记录损坏：{staged.reason || '未知原因'}（请取消暂存后重新下载）
                </p>
              ) : (
                <dl className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                  <div className="info-item">
                    <dt>版本</dt>
                    <dd>{staged.version || '—'}</dd>
                  </div>
                  <div className="info-item">
                    <dt>大小</dt>
                    <dd>{fmtSize(staged.size)}</dd>
                  </div>
                  <div className="info-item">
                    <dt>下载时间</dt>
                    <dd className="text-muted">{staged.downloadedAt || '—'}</dd>
                  </div>
                  <div className="info-item sm:col-span-2">
                    <dt>安装包文件</dt>
                    <dd className="break-all text-muted">{staged.file || '—'}</dd>
                  </div>
                  <div className="info-item">
                    <dt>签名人</dt>
                    <dd className="text-muted">{staged.signerSubject || '—'}</dd>
                  </div>
                  <div className="info-item sm:col-span-3">
                    <dt>SHA256</dt>
                    <dd className="break-all font-mono t-xs text-muted">{staged.sha256 || '—'}</dd>
                  </div>
                </dl>
              )}

              {!staged.broken && staged.fileExists === false ? (
                <p className="mt-2 mb-0 t-caption text-warn">
                  ⚠ 安装包已不在磁盘上（可能被清理工具删除），请取消暂存后重新下载。
                </p>
              ) : null}

              {staged.lastError ? (
                <p className="mt-2 mb-0 t-caption text-danger">
                  上次退出时安装未执行：{staged.lastError}
                </p>
              ) : null}

              <div className="mt-4 flex flex-wrap items-center gap-3">
                {staged.installOnExit ? (
                  <Chip tone="ok">已设置：关闭本程序后安装 {staged.version}</Chip>
                ) : (
                  <Button
                    variant="primary"
                    disabled={busy || staged.broken === true || staged.fileExists === false}
                    onClick={() => setConfirmOpen(true)}
                  >
                    退出时安装
                  </Button>
                )}
                <Button variant="quiet" disabled={busy} onClick={() => void cancelStaged()}>
                  取消暂存
                </Button>
                <span className="t-caption">
                  关闭窗口后会开始安装，可能弹出一次 Windows 的 UAC 授权提示；完成后请手动重新打开本程序。
                </span>
              </div>
            </>
          ) : null}
        </>
      )}

      <ConfirmDialog
        open={confirmOpen}
        title="退出时安装更新？"
        busy={busy}
        confirmLabel="退出时安装"
        onConfirm={() => void confirmInstall()}
        onCancel={() => setConfirmOpen(false)}
      >
        <p className="m-0 t-body">
          关闭本程序后，安装程序会以静默方式安装
          <b className="text-ink"> {staged?.version ?? '新版本'}</b>，过程中请勿强制结束进程。
          安装完成后需要手动重新打开本程序。
        </p>
        <p className="mt-2 mb-0 t-caption">
          安装前会再次核对安装包哈希与数字签名；任一项不符都会放弃安装并记录原因。
        </p>
      </ConfirmDialog>
    </Card>
  )
}
