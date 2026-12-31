import { useEffect, useRef, type ReactNode } from 'react'
import { Icons, Segmented } from './ui'
import { SideNav, useNavCollapsed } from './ShellNav'
import { ROUTES, type RouteKey } from './shellRoutes'

export { ROUTES }
export type { RouteKey }
import { useTheme } from '../theme'
import type { EngineInfo, Project, TemplateItem } from '../types'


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
