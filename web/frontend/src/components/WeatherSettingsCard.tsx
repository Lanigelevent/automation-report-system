import { useCallback, useEffect, useState } from 'react'
import { Button, Card, Chip, SectionHead } from './ui'
import { api } from '../lib/api'
import { errorMessage } from '../lib/errors'
import { useToast } from '../toast'
import type { TemplateItem, TplConfigSnapshot } from '../types'

/**
 * 「天气与联网」（UI 深度优化第一刀）
 *
 * 为什么这块**必须在设置页**：天气在界面上原本只有一个入口，而且埋在
 * 数据导入页 → `ConfigPanel` 折叠卡（有批次时默认收起）→ `TemplateConfigPanel` 三层之下，
 * 而「全部关闭天气 API / 全部开启」这个总开关**只存在于旧 Tkinter 版**
 * （`src/monitor_tool/app_window.py` 的 `_set_weather_api`），Web 端根本没有它。
 * ⇒ 本卡把它补成**全局唯一入口**：四个厂商开关 + 一键全开/全关 + 当前状态。
 *
 * 写的是同一份真值：走 `POST /templates/<id>/config`（= 桌面版「保存配置」同一条
 * `config_io.save_full_config` 路径）⇒ 不新增后端语义、不引入第二份实现。
 * `stamp` 原样回传：读完后文件被 WPS 改过时后端会 409，本卡如实报错并提示重读，
 * **不**自动覆盖（那会把用户在表里改的东西抹掉）。
 *
 * 当前行为（A-29②）：运行期默认由工具在宏之后取数并写回天气表；
 * 四个厂商开关与宏共用同一份配置表，四个全关时工具自身也不联网（保持宏写的那一行）。
 */

const SWITCH_KEYS = ['ENABLE_CAIYUN', 'ENABLE_QWEATHER', 'ENABLE_SENIVERSE', 'ENABLE_OPENMETEO']
const SOURCE_NAMES: Record<string, string> = {
  ENABLE_CAIYUN: '彩云',
  ENABLE_QWEATHER: '和风',
  ENABLE_SENIVERSE: '心知',
  ENABLE_OPENMETEO: 'Open-Meteo（免费兜底）',
}

export function WeatherSettingsCard({ templates }: { templates: TemplateItem[] }) {
  const toast = useToast()
  const [templateId, setTemplateId] = useState<string>('')
  const [snap, setSnap] = useState<TplConfigSnapshot | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  const load = useCallback(async (id: string) => {
    if (!id) return
    setBusy(true)
    setError('')
    try {
      setSnap(await api.templateConfig(id))
    } catch (e) {
      setError(errorMessage(e))
      setSnap(null)
    } finally {
      setBusy(false)
    }
  }, [])

  useEffect(() => {
    if (!templateId && templates.length) setTemplateId(templates[0].id)
  }, [templates, templateId])

  useEffect(() => {
    if (templateId) void load(templateId)
  }, [templateId, load])

  /** 当前四个开关的读回值（配置表里是布尔单元格，后端下发成 'true'/'false' 文本）。 */
  const switchState = (key: string): boolean =>
    String(snap?.values?.[key] ?? '').toLowerCase() === 'true'

  const write = async (values: Record<string, string>, note: string) => {
    if (!templateId || !snap) return
    setBusy(true)
    setError('')
    try {
      await api.saveTemplateConfig(templateId, { stamp: snap.stamp, values, switches: {} })
      toast.show(note, 'ok')
      setSnap(await api.templateConfig(templateId))
    } catch (e) {
      // 409 与"写失败"必须分开说：前者是文件被 WPS 改过（不能替用户决定覆盖）
      setError(
        `${errorMessage(e)} ⇒ 本次没有写进去。若是「文件已被 WPS 改动」，` +
          '请先关掉这张表，再点「重新读取」后重新保存——不拿旧值覆盖您在表里的改动',
      )
      toast.show(
        `天气开关没有写进去：${errorMessage(e)}` +
          '（若是「文件已被 WPS 改动」，请关掉表格后重新读取再保存，别拿旧值覆盖）',
        'error',
      )
    } finally {
      setBusy(false)
    }
  }

  const setAll = (on: boolean) =>
    void write(
      Object.fromEntries(SWITCH_KEYS.map((k) => [k, on ? 'true' : 'false'])),
      on ? '已开启全部天气 API' : '已关闭全部天气 API（此后天气由宏留空，不拿旧值冒充本期）',
    )

  const on = SWITCH_KEYS.filter(switchState)
  const chipLabel = !snap
    ? (busy ? '正在读取…' : '状态未知')
    : on.length ? `${on.length}/4 个来源已开启` : '天气来源全部关闭'
  const chipTone = snap && on.length ? 'ok' : 'dark'

  return (
    <Card className="card-flat">
      <SectionHead
        title="天气与联网"
        action={
          <>
            <Chip tone={chipTone}>
              {chipLabel}
            </Chip>
            <Button disabled={busy || !templateId} onClick={() => void load(templateId)}>
              {busy ? '正在读取…' : '重新读取'}
            </Button>
          </>
        }
      />

      <p className="mt-3 mb-0 t-body">
        运行期默认由本工具在宏之后按本期日期取数并写回「天气查询」表（免费兜底使用 Open-Meteo）；
        下面四个开关与宏读取同一份配置表。四个来源全部关闭时，本工具不联网、保持宏写的那一行；
        取不到时不会拿上一期旧值冒充本期。
      </p>

      {templates.length > 1 && (
        <div className="mt-3 flex flex-wrap items-center gap-2" role="group" aria-label="选择汇总表">
          {templates.map((t) => (
            <Button
              key={t.id}
              aria-pressed={t.id === templateId}
              variant={t.id === templateId ? 'primary' : 'quiet'}
              disabled={busy}
              onClick={() => setTemplateId(t.id)}
            >
              {t.name}
            </Button>
          ))}
        </div>
      )}

      {templates.length === 0 ? (
        <p className="mt-3 mb-0 t-body text-muted">
          还没有可用的汇总表：先把 .xlsm 放进模板目录并重新扫描，再回来配置天气来源。
        </p>
      ) : !snap && !busy ? (
        <p className="mt-3 mb-0 t-body text-danger" role="alert">
          {error || '读不到这份表的配置（可能是没有配置表）'}
        </p>
      ) : null}

      {snap && (
        <>
          <div className="mt-3 flex flex-wrap items-center gap-2" role="group" aria-label="天气来源开关">
            {SWITCH_KEYS.map((key) => (
              <Button
                key={key}
                aria-pressed={switchState(key)}
                variant={switchState(key) ? 'primary' : 'quiet'}
                disabled={busy}
                aria-label={`${switchState(key) ? '已开启' : '已关闭'}：${SOURCE_NAMES[key]}`}
                onClick={() =>
                  void write({ [key]: switchState(key) ? 'false' : 'true' }, `${SOURCE_NAMES[key]}已切换`)
                }
              >
                {SOURCE_NAMES[key]}
              </Button>
            ))}
          </div>
          <div className="mt-3 flex flex-wrap items-center gap-2">
            <Button disabled={busy} onClick={() => setAll(true)}>
              全部开启天气 API
            </Button>
            <Button disabled={busy} onClick={() => setAll(false)}>
              全部关闭天气 API（离线/涉密用）
            </Button>
          </div>
          {error && (
            <p className="mt-3 mb-0 t-body text-danger" role="alert">
              {error}
            </p>
          )}
        </>
      )}

      <p className="mt-3 mb-0 t-caption">
        联网说明：软件侧天气取数默认开启，会把站点坐标与查询日期发送给天气服务（当前 Open-Meteo）；
        把四个来源全部关闭后，本工具不发起天气请求。四个开关的状态会保存到当前选中的汇总表配置表
        （与宏共享），不会改动模板数据区。
      </p>
    </Card>
  )
}
