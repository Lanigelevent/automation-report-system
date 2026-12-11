import { useCallback, useEffect, useState } from 'react'
import { Button, Card, Chip, SectionHead } from './ui'
import { api } from '../lib/api'
import { errorMessage } from '../lib/errors'
import { useToast } from '../toast'
import type { TemplateItem, TplConfigSnapshot } from '../types'

/**
 * 「天气与联网」（§244 · UI 深度优化第一刀）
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
 * 预留位（尚未接线，故意只以文案出现、不给可点开关）：天气**取数**正在按 TODO A-29
 * 从宏搬到软件侧（2026-11-07 定调「宏只做机械、软件做计算」）。等那一步接进生产，
 * 「由谁取数」会变成这块里的一个运行期参数（按 `RECALC_MODE`/`SLEEP_SCALE` 的先例
 * **不写回客户模板**）；现在放一个开关就是"能点但没接"的假功能 ⇒ 宁缺。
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

  return (
    <Card className="card-flat">
      <SectionHead
        title="天气与联网"
        action={
          <>
            <Chip tone={on.length ? 'ok' : 'dark'}>
              {on.length ? `${on.length}/4 个来源已开启` : '天气来源全部关闭'}
            </Chip>
            <Button disabled={busy || !snap} onClick={() => void load(templateId)}>
              {busy ? '正在读取…' : '重新读取'}
            </Button>
          </>
        }
      />

      <p className="m-0 t-body">
        天气数据由汇总表内嵌的宏在运行期取数并写入「天气查询」表；这里只负责
        <strong>要不要取</strong>与<strong>问哪几家</strong>。取不到的那一期会留空，
        工具不会拿上一期的旧值冒充本期。
      </p>

      {templates.length > 1 && (
        <div className="flex flex-wrap items-center gap-2" role="group" aria-label="选择汇总表">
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

      {!snap && !busy && (
        <p className="m-0 t-body text-danger" role="alert">
          {error || '读不到这份表的配置（可能是没有配置表）'}
        </p>
      )}

      {snap && (
        <>
          <div className="flex flex-wrap items-center gap-2" role="group" aria-label="天气来源开关">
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
          <div className="flex flex-wrap items-center gap-2">
            <Button disabled={busy} onClick={() => setAll(true)}>
              全部开启天气 API
            </Button>
            <Button disabled={busy} onClick={() => setAll(false)}>
              全部关闭天气 API（离线/涉密用）
            </Button>
          </div>
          {error && (
            <p className="m-0 t-body text-danger" role="alert">
              {error}
            </p>
          )}
        </>
      )}

      <p className="m-0 t-caption">
        联网说明：本工具自身不发送天气请求——天气由汇总表内的宏发出。把天气取数搬进软件本身
        （软件取数后写回天气表）正在进行中，接线后这里会出现「由谁取数」的选择；
        那是运行期参数，不会写进您的模板。
      </p>
    </Card>
  )
}
