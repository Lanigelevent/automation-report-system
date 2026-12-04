import { useEffect, useState } from 'react'
import { Button, Card, Chip, Eyebrow, Icons, SectionHead, Segmented } from '../components/ui'
import { useTheme, type Density } from '../theme'
import { useToast } from '../toast'
import { api } from '../lib/api'
import type { AppData, SharedDataKey, ThemePref } from '../types'
import { errorMessage } from '../lib/errors'
import { DevReference } from '../components/DevReference'
import { ValidationCard } from '../components/ValidationCard'
import { StorageCard } from '../components/StorageCard'
import { ScheduleCard } from '../components/ScheduleCard'
import { UpdateCard } from '../components/UpdateCard'
import { UploadsOrphansCard } from '../components/UploadsOrphansCard'
import { WeatherSettingsCard } from '../components/WeatherSettingsCard'

/* --------------------------------------------------------------------------- *
 * 「设置」页
 *
 * 2026-09-17 审计改动：本页原为「设计规范」——面向开发者的组件/令牌陈列页，
 * 却排在面向监测工程师的一级导航里，且用了语义不符的人像图标。
 * 现在改成**真实可用的设置页**：外观（真生效）、数据与存储（真路径）、
 * 系统与接口（真探测）、无障碍说明（措辞按实测修正）。
 * 原先的令牌/组件陈列收进页尾「开发参考」折叠区，内容不丢，但不再占主位。
 *
 * 同时修掉原页里一处**同类的假成功**：原有一个「偏好已双写」按钮，
 * 点了只弹 toast，没有任何实际动作 —— 与「导出总览」是同一类问题，已移除。
 *
 * 【2026-10-15 P2-2 三步拆分收官】本页原 735 行，现收敛为「外观 + 系统与接口 +
 * 名词解释 + 关于 + 无障碍 + 开发参考门控」六块；三块自闭合子卡已各自下沉：
 *   ① components/DevReference.tsx（开发参考陈列，DEV 门控）
 *   ② components/ValidationCard.tsx（数据校验：阈值 + 测点台账 + 演练模式）
 *   ③ components/StorageCard.tsx（数据与存储：路径 + 打开目录 + 上传件清理）
 * 三步均为纯结构搬迁、DOM 逐字保留（接缝 state/handler 与子卡一一对应）。
 * --------------------------------------------------------------------------- */

export function Settings({ data, onOpenShortcuts, onChanged }: {
  data: AppData
  /** W1-6：打开快捷键地图（由 App 持有浮层状态；不传则不渲染入口） */
  onOpenShortcuts?: () => void
  /** W3-1：写成功后请求**定向重拉**（App 的 `onChangedScoped`）——「数据校验」子卡的
   *  显示值全部来自 props，PATCH 只改服务端，不重拉就会"改了却看着没改"。 */
  onChanged?: (scope?: SharedDataKey[]) => void
}) {
  const {
    pref, resolved, setPref, lowMotion, setLowMotion, settingsSyncError,
    density, setDensity,
  } = useTheme()
  const toast = useToast()
  const [systemDark, setSystemDark] = useState(false)
  const [probing, setProbing] = useState(false)
  const [engineNote, setEngineNote] = useState<string | null>(null)

  useEffect(() => {
    if (!window.matchMedia) return
    const mq = window.matchMedia('(prefers-color-scheme: dark)')
    setSystemDark(mq.matches)
    const h = (e: MediaQueryListEvent) => setSystemDark(e.matches)
    mq.addEventListener('change', h)
    return () => mq.removeEventListener('change', h)
  }, [])

  const engine = data.engine

  const recheck = async () => {
    setProbing(true)
    setEngineNote(null)
    try {
      // 2026-10-04 R1 修复 F11：改走统一 api 出口（此前裸 fetch 绕过 apiHealth 上报，
      // 此调用期间后端挂掉不会触发全局离线横幅）
      const data = await api.recheckEngine()
      const mode = data.mode === 'com' ? 'WPS 直连' : '沙箱模拟'
      setEngineNote(`${mode} · ${data.reason || ''}`)
      toast.show(`引擎重探：${mode}`, data.mode === 'com' ? 'ok' : 'warn')
    } catch (err) {
      const msg = `重探失败：${errorMessage(err)}`
      setEngineNote(msg)
      toast.show(msg, 'error')
    } finally {
      setProbing(false)
    }
  }

  return (
    <div className="flex flex-col gap-6 md:gap-8">
      <header className="flex flex-col gap-2">
        <Eyebrow label="设置">本机偏好与运行环境</Eyebrow>
        <h1 className="m-0 text-[30px] font-semibold leading-[1.3] tracking-[-.018em] md:text-[40px]">设置</h1>
        <p className="page-sub">
          这里的每一项都立即生效并落在本机；不涉及账号、不上传任何数据。
        </p>
      </header>

      {/* ---------------- 外观 ---------------- */}
      {/* 【§334 审查】原排布有三套规则混在一个卡片里：
            · 主题：控件在左，说明文字甩到右边；
            · 减弱动效：标签在开关**右边**（与全站"标签在左、控件在右"相反），
              且它没有自己的行，寄生在主题那一行的右半边；
            · 列表密度：标签+说明在左、控件在右（这才对）。
          现统一成**行式**：每行「左：标签 + 说明 / 右：控件」，行间用分隔线。
          这也是 macOS 系统设置、Linear / Vercel 设置页的通行结构。 */}
      <Card className="card-flat">
        <SectionHead
          title="外观"
          extra={
            <span className="t-body">
              实际生效：<b className="text-ink">{resolved === 'dark' ? '暗色' : '亮色'}</b>
              {pref === 'system' ? `（跟随系统 · 系统偏好${systemDark ? '暗色' : '亮色'}）` : ''}
            </span>
          }
        />

        {/* 行 1：主题 */}
        <div className="flex flex-col gap-3 border-t border-linesoft pt-4 md:flex-row md:items-center md:justify-between">
          <div className="flex flex-col gap-1">
            <span className="text-sm font-medium text-ink">主题</span>
            <span className="t-caption">
              「跟随系统」下切换操作系统主题，本页无需刷新即刻同步。
            </span>
          </div>
          <Segmented<ThemePref>
            ariaLabel="外观主题"
            value={pref}
            onChange={setPref}
            options={[
              { value: 'system', label: '跟随系统' },
              { value: 'light', label: '亮色' },
              { value: 'dark', label: '暗色' },
            ]}
          />
        </div>

        {/* 行 2：减弱动效（此前寄生在主题行右侧、标签在开关右边） */}
        <div className="mt-4 flex flex-col gap-3 border-t border-linesoft pt-4 md:flex-row md:items-center md:justify-between">
          <div className="flex flex-col gap-1">
            <span className="text-sm font-medium text-ink">减弱动效</span>
            <span className="t-caption">
              关闭位移与交错动画，只保留 ≤140ms 的透明度过渡；系统级「减少动态效果」也会自动生效。
            </span>
          </div>
          <label className="flex shrink-0 cursor-pointer items-center gap-2.5 select-none">
            <span className={`relative h-6 w-11 rounded-full transition-colors duration-base ease-std ${lowMotion ? 'bg-blue-solid' : 'bg-linesoft'}`}>
              <input
                type="checkbox"
                className="sr-only"
                checked={lowMotion}
                onChange={(e) => setLowMotion(e.target.checked)}
              />
              <span
                className={`absolute top-[3px] h-[18px] w-[18px] rounded-full bg-white shadow-0 transition-transform duration-slow ease-spring ${lowMotion ? 'translate-x-[23px]' : 'translate-x-[3px]'}`}
              />
            </span>
            <span className="t-body">{lowMotion ? '已开启' : '已关闭'}</span>
          </label>
        </div>

        {/* 行 3：列表密度（W1-6）：只改行内距令牌（index.css 的 --row-pad-y 等），
            与主题一样是**本机偏好**、立即生效、不写后端 schema。 */}
        <div className="mt-4 flex flex-col gap-3 border-t border-linesoft pt-4 md:flex-row md:items-center md:justify-between">
          <div className="flex flex-col gap-1">
            <span className="text-sm font-medium text-ink">列表密度</span>
            <span className="t-caption">
              「紧凑」压缩表格与列表的行高，一屏能多看几行；只影响本机显示，不动字号与按钮大小。
            </span>
          </div>
          <Segmented<Density>
            ariaLabel="列表密度"
            value={density}
            onChange={setDensity}
            options={[
              { value: 'comfortable', label: '舒适' },
              { value: 'compact', label: '紧凑' },
            ]}
          />
        </div>
        {/* 偏好双写是**后台自动发生**的，不该做成一个按钮让人去点（原页面的「偏好已双写」
            按钮点了只弹 toast，属假控件）。这里改为如实显示同步状态。 */}
        <p className="mt-4 mb-0 t-caption">
          {settingsSyncError
            ? `⚠ 同步到后端失败：${settingsSyncError}（本机设置仍然生效，下次启动会以本地为准）`
            : '偏好已自动写入浏览器本地存储与后端 config/settings.json —— 无需手动保存。'}
        </p>
      </Card>

      {/* ---------------- 天气与联网（§244 · UI 第一刀） ----------------
          原先天气的唯一入口埋在导入页三层折叠下，而总开关只在旧 Tkinter 版有；
          本卡把它升成设置页里的全局入口（同一条后端写路，不新增语义）。 */}
      <WeatherSettingsCard templates={data.templates} />

      {/* ---------------- 数据校验 ----------------
          【2026-10-15 P2-2 第二阶段】累计位移阈值 + P0-2 测点台账（含文件导入）
          + P1-7 演练模式：三块的 state 与 handler 已整体下沉到
          components/ValidationCard.tsx，主组件不再持有也不读取其中任何一个，
          故为纯结构搬迁、DOM 逐字保留。 */}
      {/* §270 高频设置保持直达；低频、辅助、诊断类收进二级菜单（默认折叠）。
          用原生 <details>：DOM 全在、键盘可达、展开后内容与原来逐字一致。 */}
      <details className="adv-group">
        <summary className="adv-summary">
          <span className="text-sm font-semibold">高级设置</span>
          <span className="t-caption">数据校验 · 存储 · 定时任务 · 更新 · 系统信息 · 名词解释</span>
        </summary>
        <div className="flex flex-col gap-6 md:gap-8">
          <ValidationCard settings={data.settings} onChanged={onChanged} />

      {/* ---------------- 数据与存储 ----------------
          【2026-10-15 P2-2 第三阶段】落盘位置 + 「在这台电脑上打开」目录 + 上传件
          占用治理（含清理确认框）：四块的 state 与 handler（copy/openDir/refreshInv/
          pruneUploads）已整体下沉到 components/StorageCard.tsx，主组件不再持有也不
          读取其中任何一个，故为纯结构搬迁、DOM 逐字保留。 */}
      <StorageCard data={data} />

      {/* ---------------- 定时执行（W2-6 · F-2） ----------------
          每日 HH:MM 自动建任务的服务端调度之视图：开关/时刻/模板 PATCH 进
          settings.schedule，状态（上次执行/失败）由调度器写回、本卡只读展示。
          自闭合子卡（同 ValidationCard/StorageCard），主组件不持有其 state。 */}
      <ScheduleCard settings={data.settings} templates={data.templates} />

      {/* ---------------- 软件更新（W1-2 · F-1） ----------------
          检查清单 → 下载（SHA256 + 数字签名双验）→ 暂存 → **退出时静默安装**。
          信任锚只在后端环境变量里 ⇒ 本卡不持有任何配置输入，只展示状态与操作。 */}
      <UpdateCard />

      {/* ---------------- 无人引用的上传件（§152 · 台账 C-9 后半） ----------------
          批次记录已删但文件因占用没删成 ⇒ 维护清理按记录认文件、看不见它。
          本卡把这类文件**摆到界面上**并给一键清理（只读扫描 + 确认后才删）。
          同样是自闭合子卡：主组件不持有其 state。 */}
      <UploadsOrphansCard />

      {/* ---------------- 系统与接口 ---------------- */}
      <Card className="card-flat">
        <SectionHead
          title="系统与接口"
          action={
            <Button disabled={probing} onClick={() => void recheck()}>
              {probing ? '正在重探…' : '重新探测引擎'}
            </Button>
          }
        />
        <dl className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
          <div className="info-item">
            <dt>程序版本</dt>
            <dd>{data.systemInfo?.version ?? '—'}</dd>
          </div>
          <div className="info-item">
            <dt>后端运行时</dt>
            <dd>Python {data.systemInfo?.python ?? '—'}</dd>
          </div>
          <div className="info-item">
            <dt>执行引擎</dt>
            <dd className="flex items-center gap-2">
              {engine?.mode === 'com' ? <Chip tone="ok">WPS 直连</Chip> : <Chip tone="warn">沙箱模拟</Chip>}
            </dd>
          </div>
          <div className="info-item">
            <dt>模板汇总表</dt>
            <dd>{data.templates.length} 个 .xlsm</dd>
          </div>
          <div className="info-item sm:col-span-2 xl:col-span-4">
            <dt>运行平台</dt>
            <dd className="text-muted">{data.systemInfo?.platform ?? '—'}</dd>
          </div>
          <div className="info-item sm:col-span-2 xl:col-span-4">
            <dt>引擎判定依据</dt>
            <dd className="text-muted">{engineNote ?? engine?.reason ?? '—'}</dd>
          </div>
          <div className="info-item sm:col-span-2 xl:col-span-4">
            <dt>表格 ProgID 白名单（Kwps / KWPP 永不参与回退）</dt>
            <dd className="flex flex-wrap gap-2">
              {(data.systemInfo?.spreadsheetProgIds ?? []).map((p) => (
                <span key={p} className="rounded-1 bg-surface2 px-2 py-1 font-mono t-xs text-ink2">{p}</span>
              ))}
              {(engine?.registered ?? []).length ? (
                <span className="t-xs text-ok">已注册：{engine?.registered.join('、')}</span>
              ) : (
                <span className="t-xs text-warn">本机未检测到已注册的表格 ProgID</span>
              )}
            </dd>
          </div>
        </dl>
      </Card>

      {/* ---------------- 名词解释（P2-10：散落的 Hint 汇总一处） ---------------- */}
      <Card className="card-flat">
        <SectionHead title="名词解释" extra={<span className="t-body">界面各处提示的集中速查</span>} />
        <dl className="grid grid-cols-1 gap-3 md:grid-cols-2">
          {[
            ["汇总表（报表模板）", "承载全部配置与监测数据的工作簿（.xlsm）。生成报表 = 把新数据按配置追加进它并保存。"],
            ["日报表", "可选的配套工作簿。选了它才能进入逐轮模式、才能导出 PDF（PDF 由日报表工作簿渲染）。"],
            ["期数 / 起始日期 / 日期清单", "决定一次追加多少期、哪些日期；日期清单优先于期数设置。"],
            ["单趟 / 逐轮", "单趟=按期数设置一次性追加；逐轮=每轮「追加下一期 + 可选导出 PDF」循环 K 次。"],
            ["追加对账", "写入后只读回读核对，确认数据真正落盘（防假成功）。"],
            ["沙箱模拟 / WPS 直连", "沙箱=演练流程不碰真实文件；WPS 直连=真实驱动宏执行。当前模式见顶栏徽标。"],
          ].map(([k, v]) => (
            <div key={k} className="info-item">
              <dt>{k}</dt>
              <dd className="text-muted">{v}</dd>
            </div>
          ))}
        </dl>
      </Card>

      {/* ---------------- 关于本工具（P3-14 期望管理） ---------------- */}
      <Card className="card-flat">
        <SectionHead title="关于本工具" />
        <p className="page-sub">
          本工具是<b className="text-ink">本机、单用户</b>的桌面自动化程序：服务只监听 127.0.0.1，
          默认不联网、不上传任何业务数据（仅当管理员配置了更新源时，才会访问该更新源检查与
          下载新版本）；运行平台为 Windows + WPS（含宏支持）。它负责把
          「打开模板 → 填数据 → 同步多表 → 出报表」这条重复流程自动化，而不是一个多人协同的
          在线数据平台——如有协同/远程需要，请与我们沟通部署方案。
        </p>
        <p className="mt-2 mb-0 t-caption">
          当前版本 {data.systemInfo?.version ?? '—'} · 运行平台 {data.systemInfo?.platform ?? '—'}
        </p>
      </Card>

      {/* ---------------- 无障碍与降级 ---------------- */}
      <Card className="card-flat">
        <SectionHead
          title="无障碍与降级"
          action={onOpenShortcuts ? <Button onClick={onOpenShortcuts}>查看快捷键地图</Button> : undefined}
        />
        <ul className="m-0 flex list-none flex-col gap-2.5 p-0 text-sm leading-relaxed text-muted">
          {[
            'Ctrl+K 随时打开命令面板；输入 ? 打开快捷键地图（在输入框里打字时，单键快捷键不会误触发）。',
            '系统开启「减弱动态效果」或本页打开「减弱动效」时，全部位移与交错归零，只保留 ≤140ms 的透明度过渡。',
            '所有可交互元素保留 :focus-visible 焦点环，键盘可达；role=button 的元素同时响应 Enter 与空格。',
            '可交互元素的命中区不低于 WCAG 2.5.8 要求的 24×24（文本链接已补上下内边距）。',
            '状态色永远与文字标签同时出现（已校验 / 待校验 / 校验未通过），不单靠颜色传达含义。',
            '正文与次要文字的对比度在亮暗两套主题下均 ≥4.5:1，并由门禁 tools/_verify_ui_web.py 持续实测。',
            '界面渲染有四层降级：WebView2 内嵌 → Edge 应用窗口 → 仅起本地服务 → 内置传统界面。',
          ].map((t) => (
            <li key={t} className="flex gap-2.5">
              <span className="text-muted2"><Icons.arrowRight className="mt-1.5 w-3 h-3" /></span>
              <span>{t}</span>
            </li>
          ))}
        </ul>
      </Card>

      {/* ---------------- 开发参考（折叠，不占主位） ----------------
          【2026-09-18 审查修正】这块是给开发者看的令牌/组件陈列，属于**开发内容混进用户界面**：
          上一轮把一级导航的「设计规范」改成「设置」时只换了入口、没清内容，它就留在设置页里。
          现在按 `import.meta.env.DEV` 收口 —— 开发态照旧可用，交付给监测工程师的版本里不出现。

          【2026-10-15 P2-2 拆分】陈列本体已抽到 components/DevReference.tsx（自闭合：
          其 state/handler/useStagger ref 都不被本页其余部分读取）。本页只保留 DEV 门控。 */}
        </div>
      </details>
      {import.meta.env.DEV ? <DevReference /> : null}
    </div>
  )
}
