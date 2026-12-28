import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react'
import { Icons, Segmented, ThemeSwitch } from './ui'
import { useTheme } from '../theme'
import { api } from '../lib/api'
import { useAsync } from '../hooks'
import type { EngineInfo, Project, Task, TemplateItem } from '../types'

export const ROUTES = [
  { value: 'home', label: '工作台', full: '工作台', Icon: Icons.grid },
  { value: 'import', label: '数据', full: '数据导入', Icon: Icons.upload },
  { value: 'task', label: '任务', full: '报表任务', Icon: Icons.doc },
  { value: 'points', label: '测点', full: '测点参数', Icon: Icons.table },
  // 原为「设计规范」+ Icons.person：那是给开发者看的组件/令牌陈列页，却排在面向监测工程师的
  // 一级导航里，且人像图标语义不符。现改为真实可用的「设置」。
  { value: 'system', label: '设置', full: '设置', Icon: Icons.settings },
] as const

export type RouteKey = (typeof ROUTES)[number]['value']

/* --------------------------------------------------------------------------- */
/* 栏内容对齐容器                                                                  */
/*                                                                               */
/* 栏内容必须与正文用**同参**容器（同 max-width、同 px）：                            */
/* 否则宽屏下栏内容贴窗口边、正文居中，两者相差两百多像素（2026-09-17 实测 238–246px）。  */
/* ⚠ 2026-12-07 复核：两处其实已经漂开 —— 栏是 max-w-1440/px-10，正文是              */
/* max-w-1320/px-8，1440 宽下左边缘差 8px、更宽时差 60px（截图可见「项目」比卡片左缘    */
/* 右移一截）。这里取正文那套，两处必须逐字相同。                                      */
/* --------------------------------------------------------------------------- */
const BAR_INNER = 'mx-auto flex w-full max-w-[1320px] items-center px-5 md:px-8'

/* --------------------------------------------------------------------------- */
/* 执行引擎标记：把「真实 COM / 沙箱模拟」摆到明面上，绝不让人误判                        */
/* --------------------------------------------------------------------------- */
export function EngineBadge({ engine, className = '', compact = false }: {
  engine?: EngineInfo | null; className?: string; compact?: boolean
}) {
  if (!engine) return null
  const live = engine.mode === 'com'
  const label = live ? (engine.version ? `WPS 直连 · ${engine.version}` : 'WPS 直连') : '沙箱模拟'
  // 2026-09-25 用户视角审查：模拟态的悬浮说明原先只有环境变量级技术文案，
  // 新用户最关心的"我的数据/产物是真的吗"没有答案 —— 先给人话，再附技术原因。
  const tip = live
    ? engine.reason
    : `沙箱模拟：只演练流程与界面，不驱动 WPS、不写真实汇总表；产物是标注「（模拟）」的占位文件。${engine.reason ? `（${engine.reason}）` : ''}`
  return (
    <span
      title={tip}
      // 紧凑形态**只缩小内距与字号，不缩写文案**：
      // 「模拟」两个字太含糊，而"这份报表是沙箱跑的还是真 WPS 跑的"必须一眼可辨（项目红线）。
      className={`chip ${live ? 'chip-ok' : 'chip-warn'} ${compact ? '!gap-1 !px-2 !py-[3px] t-xs' : ''} ${className}`}
    >
      <span className={`dot ${live ? '' : 'dot--pulse'}`} />
      {label}
    </span>
  )
}

/* --------------------------------------------------------------------------- */
/* 侧栏折叠状态：自动适配 + 用户手动偏好                                            */
/*                                                                               */
/* 「适配」的两层含义，缺一不可：                                                   */
/*  ① 自动：窄窗口（< 1280）自动收起为 64px 图标栏 —— 否则 240px 侧栏会把内容挤狠；    */
/*  ② 手动：用户自己点过收起/展开后，**以用户为准**，不再被窗口宽度改回去              */
/*     （否则手动操作会被 resize 静默撤销，是最招人烦的一类交互）。                    */
/* 偏好只存 localStorage：这是纯外观偏好，不值得动后端 settings schema              */
/* （动 schema 要连带迁移与校验，收益不成比例）。                                    */
/* --------------------------------------------------------------------------- */
const NAV_PREF_KEY = 'monitor.nav.collapsed'
const NAV_NARROW = '(max-width: 1279px)'

function readNavPref(): boolean | null {
  try {
    const v = window.localStorage.getItem(NAV_PREF_KEY)
    return v === '1' ? true : v === '0' ? false : null
  } catch {
    return null            // 隐私模式等场景下 localStorage 可能抛错，静默降级为「自动」
  }
}

function useNavCollapsed() {
  const [pref, setPref] = useState<boolean | null>(() => readNavPref())
  const [narrow, setNarrow] = useState<boolean>(
    () => typeof window !== 'undefined' && !!window.matchMedia
      && window.matchMedia(NAV_NARROW).matches,
  )
  useEffect(() => {
    if (!window.matchMedia) return
    const mq = window.matchMedia(NAV_NARROW)
    const on = () => setNarrow(mq.matches)
    on()
    mq.addEventListener('change', on)
    return () => mq.removeEventListener('change', on)
  }, [])
  const collapsed = pref ?? narrow
  const toggle = useCallback(() => {
    setPref((p) => {
      const next = !(p ?? narrow)
      try {
        window.localStorage.setItem(NAV_PREF_KEY, next ? '1' : '0')
      } catch { /* 写不进去也不影响本次会话 */ }
      return next
    })
  }, [narrow])
  return { collapsed, toggle }
}

/* 折叠键的箭头自带一份，不复用 Icons.back —— 那个 svg 上写着 aria-label="返回"，
   放进按钮里会多出一层语义噪音。这里显式 aria-hidden。 */
function RailChevron({ dir }: { dir: 'left' | 'right' }) {
  return (
    <svg className={`h-4 w-4 ${dir === 'right' ? 'rotate-180' : ''}`} viewBox="0 0 20 20"
      fill="none" aria-hidden="true">
      <path d="M12.5 4 6.5 10l6 6" stroke="currentColor" strokeWidth="2.2"
        strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  )
}

/* --------------------------------------------------------------------------- */
/* 「最近任务 / 常用模板」（2026-09-26，老大拍板补上）                              */
/* --------------------------------------------------------------------------- */
/* 数据来源（2026-11-13 收口）：任务仍由本组件自拉（App 的引导数据里没有任务列表，  */
/* 任务页自己也会拉一份 —— 那是按需的，与首屏无关）；**模板不再自拉**：此前这里     */
/* 另发一次 `templates('any')`，与 App 引导里的 `templates('summary')` 是同一份    */
/* 数据的两次往返。现由 App 把引导结果作为 prop 传下来（汇总表口径与「常用模板」的   */
/* 语义也一致：日报表不该混进汇总表模板清单）。不传 = 没有模板可展示。              */
/* 折叠态（64px 图标栏）**整体隐藏**：图标栏塞不下第二组带文字的列表，硬塞会重蹈        */
/* 「折叠栏控件被挤到栏外」的覆辙（实测 -20px，见侧栏折叠改造记录）。                  */
/* 样式复用 .side-link（药丸内距、最小命中区、可访问名模式），不另造低对比度小字样式，   */
/* 以免破坏 Web UI 门禁的对比度 AA 硬断言。                                         */
function SideExtras(props: {
  onNavigate: (r: string) => void
  collapsed: boolean
  templates: TemplateItem[]
  route: string
  onPickTemplate?: (id: string) => void
}) {
  // 折叠态（窄屏默认）不挂载数据拉取子组件：否则每次切页仍会请求 /tasks。
  if (props.collapsed) return null
  return (
    <SideExtrasBody
      onNavigate={props.onNavigate}
      templates={props.templates}
      route={props.route}
      onPickTemplate={props.onPickTemplate}
    />
  )
}

function SideExtrasBody({ onNavigate, templates, route, onPickTemplate }: {
  onNavigate: (r: string) => void
  templates: TemplateItem[]
  route: string
  onPickTemplate?: (id: string) => void
}) {
  // deps 带 route：侧栏此前只在挂载时拉一次，建完任务后「最近任务」仍是旧的三条。
  const tasks = useAsync(api.tasks, [route])
  const t3: Task[] = (tasks.data?.items ?? []).slice(0, 3)
  const p3: TemplateItem[] = templates.filter((t) => t.exists).slice(0, 3)
  return (
    <>
      <div className="relative mt-4 flex flex-col gap-1.5" role="group" aria-label="最近任务">
        <span aria-hidden className="px-[15px] pt-1 t-xs font-medium tracking-wide text-muted2">最近任务</span>
        {t3.map((t) => (
          <button key={t.id} type="button" className="side-link"
            aria-label={`最近任务：${t.title}`}
            title={`最近任务：${t.title}`}
            onClick={() => onNavigate(`task/${t.id}`)}>
            <span className="side-ico"><Icons.doc className="h-4 w-4" /></span>
            <span className="side-label min-w-0 truncate">{t.title}</span>
          </button>
        ))}
        {!t3.length ? (
          tasks.error ? (
            // 读取失败与「真的没有任务」必须可区分：此前两者都显示「暂无任务」，
            // 后端抖动时用户会以为历史丢了。
            <button type="button" className="side-link" onClick={() => tasks.reload()}>
              <span className="side-ico"><Icons.refresh className="h-4 w-4" /></span>
              <span className="side-label min-w-0 truncate">读取失败 · 重试</span>
            </button>
          ) : (
            <span aria-hidden className="px-[15px] t-xs text-muted2">暂无任务</span>
          )
        ) : null}
      </div>
      <div className="relative mt-3 flex flex-col gap-1.5" role="group" aria-label="常用模板">
        <span aria-hidden className="px-[15px] pt-1 t-xs font-medium tracking-wide text-muted2">常用模板</span>
        {p3.map((p) => (
          <button key={p.id} type="button" className="side-link"
            aria-label={`模板：${p.name}`}
            title={`模板：${p.name}`}
            // 点模板条目要把这份模板**选中**再跳导入页；此前一律跳过去而没选，
            // 用户点「模板：X」却落在未选 X 的导入页。
            onClick={() => (onPickTemplate ? onPickTemplate(p.id) : onNavigate('import'))}>
            {/* 模板用 table（带表格线的方框），任务用 doc —— 两个分组此前都是 doc，
                截图里看起来像「同一条目出现了两次」（§334 审查）。 */}
            <span className="side-ico"><Icons.table className="h-4 w-4" /></span>
            <span className="side-label min-w-0 truncate">{p.name}</span>
          </button>
        ))}
        {!p3.length ? (
          <span aria-hidden className="px-[15px] t-xs text-muted2">暂无模板</span>
        ) : null}
      </div>
    </>
  )
}

/* --------------------------------------------------------------------------- */
/* 桌面端左侧固定导航                                                              */
/* --------------------------------------------------------------------------- */
function SideNav({ route, onNavigate, collapsed, onToggle, onOpenPalette, templates, onPickTemplate }: {
  route: string; onNavigate: (r: string) => void
  collapsed: boolean; onToggle: () => void
  onOpenPalette?: () => void
  templates: TemplateItem[]
  onPickTemplate?: (id: string) => void
}) {
  const aside = collapsed ? 'w-16 px-3' : 'w-60 px-4'
  return (
    <nav
      aria-label="主导航"
      // 纵向必须可滚动（overflow-y-auto），不能只 overflow-hidden：
      // 侧栏内容总高固定约 372px（品牌 36 + 导航 202 + 底部控件 74 + 上下内距 40 + 间隔），
      // 窗口高度小于它时（实测 1440×360、1280×360）超出部分会被**裁掉且永远点不到**
      // —— 那是"控件在界面上消失"，比出现滚动条严重得多。
      // 横向仍隐藏：左上角溢光与右缘 hairline 需要被裁出边缘效果。
      className={`side-nav relative hidden shrink-0 flex-col overflow-x-hidden overflow-y-auto overscroll-contain py-5 transition-[width,padding] duration-base ease-std md:flex ${aside}`}
    >
      {/* 左上角蓝色溢光（--tile-glow 本来就是给深色底准备的）+ 右缘 hairline */}
      <span aria-hidden className="side-glow" />
      <span aria-hidden className="side-edge" />

      {collapsed ? (
        <div className="relative flex justify-center">
          <span className="logo-box" title="监测报表自动化平台"><Icons.mark className="h-5 w-5" /></span>
        </div>
      ) : (
        <div className="relative flex items-center gap-2.5">
          <span className="logo-box"><Icons.mark className="h-5 w-5" /></span>
          <span className="min-w-0 truncate t-title text-ink">监测报表自动化平台</span>
        </div>
      )}

      {/* 切页只有一个入口：这里。二级栏只放「项目上下文 + 主操作」，
          不再往里塞页面别名（曾同时存在「报表任务」与「报表队列」两个名字指向同一路由）。 */}
      <div className="relative mt-5 flex flex-col gap-1.5">
        {ROUTES.map((r) => (
          <button
            key={r.value}
            type="button"
            // 折叠时文字被移除，可访问名由 aria-label 提供（与可见文案完全一致，不会名实不符）
            aria-label={r.full}
            aria-current={route === r.value ? 'page' : undefined}
            title={collapsed ? r.full : undefined}
            className={`side-link ${collapsed ? 'side-link--rail' : ''}`}
            onClick={() => onNavigate(r.value)}
          >
            <span className="side-ico"><r.Icon className="h-5 w-5" /></span>
            {!collapsed ? <span className="side-label">{r.full}</span> : null}
          </button>
        ))}
      </div>

      {/* 命令面板入口（W1-6）：快捷键是"知道才用得上"的功能，必须有可见入口。
          折叠态只留图标（与一级导航同款 hit 区），展开态带文字与键位提示。 */}
      {onOpenPalette ? (
        <div className="relative mt-3">
          <button
            type="button"
            aria-label="打开命令面板，Ctrl K"
            title={collapsed ? '打开命令面板（Ctrl+K）' : '命令面板 · Ctrl+K'}
            className={`side-link ${collapsed ? 'side-link--rail' : ''}`}
            onClick={onOpenPalette}
          >
            <span className="side-ico"><Icons.search className="h-5 w-5" /></span>
            {!collapsed ? (
              <>
                <span className="side-label">命令面板</span>
                <kbd aria-hidden="true" className="ml-auto shrink-0 rounded-md border border-line bg-surface2 px-1.5 py-0.5 font-mono t-xs text-muted">
                  Ctrl K
                </kbd>
              </>
            ) : null}
          </button>
        </div>
      ) : null}

      {/* 「最近任务 / 常用模板」：展开态显示，折叠态整体隐藏（见 SideExtras 注释） */}
      <SideExtras onNavigate={onNavigate} collapsed={collapsed} templates={templates} route={route}
                  onPickTemplate={onPickTemplate} />

      <div className="flex-1" />

      {/* 底部：全局控件 + 折叠键。
          折叠键放这里而不是品牌行右侧 —— 放品牌行会把「监测报表自动化平台」挤到截断
          （实测 240px 侧栏里品牌行要同时容纳 logo 36 + 名称 ~140 + 折叠键 32，超出 208 内宽）。
          顺带好处：展开态带文字标签，比一个孤零零的箭头更好发现。 */}
      <div className={`relative flex gap-3 ${collapsed ? 'flex-col items-center' : 'flex-col'}`}>
        <div className={`flex items-center gap-3 ${collapsed ? 'flex-col' : ''}`}>
          {/* 折叠态用单键循环形态：三段组宽 104px，塞进 64px 图标栏会横向溢出 */}
          <ThemeSwitch compact={collapsed} />
          <span className="avatar" role="img" aria-label="用户头像（静态标识）" />
        </div>
        {collapsed ? (
          <button type="button" className="collapse-btn" onClick={onToggle}
            aria-label="展开侧栏" aria-expanded="false" title="展开侧栏">
            <RailChevron dir="right" />
          </button>
        ) : (
          <button type="button" className="collapse-row" onClick={onToggle}
            aria-label="收起侧栏" aria-expanded="true">
            <RailChevron dir="left" />
            <span>收起侧栏</span>
          </button>
        )}
      </div>
    </nav>
  )
}

/* --------------------------------------------------------------------------- */
/* 桌面端二级栏：项目上下文 + 引擎状态 + 全局主操作                                   */
/*                                                                               */
/* 【2026-09-18】这条件原先横跨整窗、且含「报表队列」「校验规则」两个**页面别名**         */
/* （分别跳回一级导航已有的报表任务 / 数据导入）。现在：                                */
/*  · 只横跨**内容列**（侧栏右侧），内距与正文同参 → 与内容左缘严格对齐；                */
/*  · 删除两个别名，切页只走侧栏；                                                  */
/*  · 引擎标记从侧栏底部移到这里：贴住「生成新报表」，且侧栏折叠成 64px 时它也不会被挤没    */
/*    （项目红线：是沙箱还是真 WPS 必须一眼可辨）。                                   */
/* --------------------------------------------------------------------------- */
function SubNav({ project, engine, onGenerate, showImportCta = true }: {
  project?: Project | null; engine?: EngineInfo | null; onGenerate: () => void; showImportCta?: boolean
}) {
  return (
    <header className="glass-light relative z-10 hidden h-16 shrink-0 items-center border-b border-linesoft md:flex">
      <div className={`${BAR_INNER} gap-3`}>
        {/* 2026-09-25 用户视角审查：项目维度当前没有创建/关联入口，「未选择项目」是
            一句无处解决的提示 —— 有项目上下文时才展示，否则整段隐去。 */}
        {project ? (
          <>
            <span className="shrink-0 rounded-1 bg-surface2 px-2 py-[3px] t-xs font-medium text-muted2">项目</span>
            <span className="min-w-0 truncate t-title text-ink2">{`${project.name} · ${project.kind}`}</span>
          </>
        ) : null}
        <div className="ml-auto flex shrink-0 items-center gap-3">
          <EngineBadge engine={engine} />
          {/* 它只是跳到导入页：写「生成新报表」会让人以为点下去就出报表（工作台那张卡才是真生成）。 */}
          {showImportCta ? (
            <button className="btn btn-primary" onClick={onGenerate}>去导入数据</button>
          ) : null}
        </div>
      </div>
    </header>
  )
}

/* --------------------------------------------------------------------------- */
/* 移动端顶栏                                                                     */
/* --------------------------------------------------------------------------- */
function AppBar({ title, onBack, engine, onOpenPalette }: {
  title: string; onBack?: () => void; engine?: EngineInfo | null
  onOpenPalette?: () => void
}) {
  return (
    <header className="glass-light z-20 flex h-[58px] shrink-0 items-center gap-3 border-b border-linesoft px-5 md:hidden">
      {onBack ? (
        <button className="text-blue py-[3px]" onClick={onBack} aria-label="返回"><Icons.back /></button>
      ) : null}
      <h1 className="m-0 min-w-0 flex-1 truncate text-[17px] font-semibold">{title}</h1>
      <div className="flex shrink-0 items-center gap-3">
        {/* 移动端没有侧栏，命令面板入口只能在这里（否则手机上完全没有发现路径） */}
        {onOpenPalette ? (
          <button
            type="button"
            className="flex h-8 w-8 items-center justify-center rounded-full text-muted"
            aria-label="打开命令面板"
            onClick={onOpenPalette}
          >
            <Icons.search className="h-[18px] w-[18px]" />
          </button>
        ) : null}
        {/* 移动端此前**完全没有**引擎模式标记（桌面端有，移动端整缺）——
            而"这份报表是沙箱模拟跑的还是真 WPS 跑的"必须无法被误读，是本项目红线。 */}
        <EngineBadge engine={engine} compact />
      </div>
    </header>
  )
}

/* --------------------------------------------------------------------------- */
/* 移动端底部标签栏                                                               */
/* --------------------------------------------------------------------------- */
function TabBar({ route, onNavigate }: { route: string; onNavigate: (r: string) => void }) {
  return (
    // px-2 → px-5：原实现首/末个标签距屏幕边缘只有 **8px**（全站最贴边的可点区域），
    // 而它正上方的吸附操作栏用的是 px-5（20px）—— 两条叠在一起的栏内距不一致。
    // 现统一到与正文/顶栏相同的 20px 边距，首末标签不再紧贴屏幕边。
    <nav aria-label="底部导航" className="glass-light h-[68px] shrink-0 border-t border-linesoft px-3 pb-[env(safe-area-inset-bottom)] md:hidden">
      <div className="flex h-full items-stretch" role="tablist" aria-label="页面导航">
        {ROUTES.map(({ value, label, Icon }, i) => (
          <button
            key={value}
            role="tab"
            className="tab"
            aria-selected={route === value}
            tabIndex={route === value ? 0 : -1}
            data-route={value}
            onClick={() => onNavigate(value)}
            onKeyDown={(e) => {
              // 2026-10-06 F9：WAI-ARIA tabs 键盘模式（方向键移动 + roving tabindex），
              // 与 ui.tsx Segmented 同款；移动端底栏是页面级 tablist，无障碍依赖它。
              const dir = e.key === 'ArrowRight' ? 1 : e.key === 'ArrowLeft' ? -1 : 0
              if (!dir) return
              e.preventDefault()
              const next = ROUTES[(i + dir + ROUTES.length) % ROUTES.length]
              onNavigate(next.value)
              const nav = e.currentTarget.parentElement
              requestAnimationFrame(() => {
                nav?.querySelector<HTMLElement>(`[data-route="${next.value}"]`)?.focus()
              })
            }}
          >
            <Icon />
            <span>{label}</span>
          </button>
        ))}
      </div>
    </nav>
  )
}

/* --------------------------------------------------------------------------- */
/* 移动端吸附操作栏                                                               */
/* --------------------------------------------------------------------------- */
export interface ActionBarConfig {
  label: string
  onClick: () => void
  disabled?: boolean
  variant?: 'primary' | 'quiet'
}

function ActionBar({ config }: { config: ActionBarConfig }) {
  const disabled = config.disabled
  const cls = disabled
    ? 'btn btn-block'
    : config.variant === 'quiet'
      ? 'btn btn-quiet btn-block'
      : 'btn btn-primary btn-block'
  return (
    <div className="glass-light flex shrink-0 border-t border-linesoft px-5 pb-[calc(12px+env(safe-area-inset-bottom))] pt-3 md:hidden">
      <button className={`${cls} !min-h-12`} onClick={config.onClick} disabled={disabled}>{config.label}</button>
    </div>
  )
}

/* --------------------------------------------------------------------------- */
/* 外壳                                                                          */
/*                                                                               */
/* 【2026-09-18 左侧导航】结构由「竖向两条顶栏 + 内容」改为：                          */
/*   ┌ 侧栏 240 / 64 ┐┌ 内容列 ────────────────────┐                              */
/*   │ 品牌 + 一级导航  ││ 二级栏 52（上下文+主操作）    │                              */
/*   │ …              ││ 内容（独立滚动）              │                              */
/*   │ 底部全局控件     ││ …                           │                              */
/*   └────────────────┘└─────────────────────────────┘                              */
/* 侧栏不滚动、内容区独立滚动（原「外壳固定视口高、只有内容区滚动」的口径不变）。          */
/* `min-w-0` 是必需的：内容列里会出现会撑宽的表格/长文本，缺了它 flex 子项不会收缩 → 横向溢出。 */
/* --------------------------------------------------------------------------- */
export function Shell({ route, onNavigate, project, engine, title, onBack, actionBar, onOpenPalette, templates = [], onPickTemplate, children }: {
  route: string
  onNavigate: (r: string) => void
  project?: Project | null
  engine?: EngineInfo | null
  title: string
  onBack?: () => void
  actionBar?: ActionBarConfig | null
  /** 打开命令面板（W1-6）；不传则不渲染入口（测试与嵌入场景保持可选） */
  onOpenPalette?: () => void
  /** 「常用模板」的数据源（App 的引导模板清单）；不传 = 侧栏不展示模板条目 */
  templates?: TemplateItem[]
  /** 点侧栏某个模板条目：跳到导入页并**选中它**（不传则只跳转，不选） */
  onPickTemplate?: (id: string) => void
  children: ReactNode
}) {
  const { settingsSyncError } = useTheme()
  const { collapsed, toggle } = useNavCollapsed()
  const mainRef = useRef<HTMLElement | null>(null)
  /* 路由/页面切换后回到顶部：避免从长列表底部切页时落在新页中间。 */
  useEffect(() => {
    mainRef.current?.scrollTo?.(0, 0)
  }, [route, title])
  return (
    <div className="flex h-[100dvh] overflow-hidden bg-canvas text-ink">
      {/* 键盘用户 Tab 第一站：跳过导航直达内容区（hash 路由下不可用普通锚点跳转） */}
      <a
        href="#main-content"
        className="skip-link"
        onClick={(e) => {
          e.preventDefault()
          mainRef.current?.focus()
        }}
      >
        跳到主要内容
      </a>
      <SideNav route={route} onNavigate={onNavigate} collapsed={collapsed} onToggle={toggle}
               onOpenPalette={onOpenPalette} templates={templates} onPickTemplate={onPickTemplate} />

      <div className="flex min-w-0 flex-1 flex-col">
        <SubNav project={project} engine={engine} onGenerate={() => onNavigate('import')} showImportCta={route !== 'import'} />
        {/* 移动端顶栏 / 底部标签栏保持不变：手机上 240px 侧栏会吃掉过多横向空间，
            不是合理形态 —— 侧栏只服务 md 及以上。 */}
        <AppBar title={title} onBack={onBack} engine={engine} onOpenPalette={onOpenPalette} />

        <main id="main-content" ref={mainRef} tabIndex={-1}
              className="scroll-area relative flex-1 overflow-y-auto overflow-x-hidden outline-none">
          {/* 氛围层：顶部极淡蓝色洗染，随内容滚动，给平铺内容一点纵深 */}
          <div className="pointer-events-none absolute inset-x-0 top-0 h-[380px]" style={{ background: 'var(--ambient)' }} />
          <div key={route} className="page-enter relative mx-auto w-full max-w-[1320px] px-5 py-6 md:px-8 md:py-8">
            {settingsSyncError ? (
              <div className="notice notice-warn mb-5 t-xs text-warn">
                外观偏好未能同步到后端（{settingsSyncError}）；本地设置仍然生效。
              </div>
            ) : null}
            {children}
          </div>
        </main>

        {actionBar ? <ActionBar config={actionBar} /> : null}
        <TabBar route={route} onNavigate={onNavigate} />
      </div>
    </div>
  )
}

export { Segmented }
