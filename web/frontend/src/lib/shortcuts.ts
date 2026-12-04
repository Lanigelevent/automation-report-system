/**
 * 全局快捷键登记表（W1-6 · 路线图 §4.6）。
 *
 * 为什么要有「登记表」而不是在各处零散 `if (e.key === 'k')`：
 *   · 键盘地图（`?` 打开的帮助浮层）与真实绑定**必须同源** —— 否则地图会写着一套、
 *     实际跑着另一套，而用户只会在按了没反应之后才发现；
 *   · 守卫要能枚举「登记了几项、分别是什么键」，才谈得上"登记项全部渲染"这条判据；
 *   · App 侧的 `useGlobalShortcuts` 用 `Record<ShortcutId, () => void>` 收处理器，
 *     **漏绑一个 id 是 tsc 错误**（不是运行时才发现按了没反应）。
 *
 * 组合键写法（`keys` 字段）：
 *   · `mod` = Windows/Linux 的 Ctrl、macOS 的 ⌘（本产品交付 Windows，但开发机可能是 Mac）；
 *   · 修饰键用 `+` 连接，最后一段是主键：`mod+k`、`alt+1`、`?`；
 *   · 字母主键大小写不敏感（`K` / `k` 等价，CapsLock 不影响）。
 *
 * ⚠ 「输入框里不触发单键快捷键」：用户在中文字段里打 `?` 是在输入问号，
 *   不是在求救 —— 所以无修饰键的组合在 input/textarea/select/contentEditable 内一律不匹配；
 *   带 Ctrl/Alt/⌘ 的组合仍然匹配（`Ctrl+K` 在搜索框里也应能关掉命令面板）。
 */
import { useEffect, useRef } from 'react'

/** 快捷键分组（键盘地图按它分节；顺序即登记表顺序）。 */
export type ShortcutGroup = '全局' | '导航' | '外观'

/** 全部快捷键 id。新增必须同步登记表与 App 的处理器（Record 会强制）。 */
export type ShortcutId =
  | 'palette.open'
  | 'help.open'
  | 'nav.home'
  | 'nav.import'
  | 'nav.task'
  | 'nav.system'
  | 'nav.points'
  | 'theme.cycle'
  | 'density.toggle'

export interface ShortcutDef {
  id: ShortcutId
  /** 组合键规范串，见文件头注释 */
  keys: string
  /** 键盘地图里的主文案（短） */
  label: string
  group: ShortcutGroup
  /** 一句话说明"按了会发生什么" */
  description: string
}

/**
 * 全部全局快捷键。
 *
 * ⚠ 这里是**唯一事实源**：键盘地图从它渲染，全局监听从它匹配。
 * 新增一项后必须同步：① `ShortcutId` 联合类型 ② App 里的处理器 ③ 键盘地图自动跟随。
 */
export const SHORTCUTS: readonly ShortcutDef[] = [
  {
    id: 'palette.open',
    keys: 'mod+k',
    label: '命令面板',
    group: '全局',
    description: '搜索并执行命令：新建任务、打开目录、切换主题与密度。',
  },
  {
    id: 'help.open',
    keys: '?',
    label: '快捷键地图',
    group: '全局',
    description: '打开这份清单；输入框内打字时不会误触发。',
  },
  {
    id: 'nav.home',
    keys: 'alt+1',
    label: '去工作台',
    group: '导航',
    description: '跳到「工作台」今日概览。',
  },
  {
    id: 'nav.import',
    keys: 'alt+2',
    label: '去数据导入',
    group: '导航',
    description: '跳到「数据导入」上传与校验。',
  },
  {
    id: 'nav.task',
    keys: 'alt+3',
    label: '去报表任务',
    group: '导航',
    description: '跳到「报表任务」执行队列与历史。',
  },
  {
    id: 'nav.system',
    keys: 'alt+4',
    label: '去设置',
    group: '导航',
    description: '跳到「设置」本机偏好与运行环境。',
  },
  {
    id: 'nav.points',
    keys: 'alt+5',
    label: '去测点参数',
    group: '导航',
    description: '跳到「测点参数」逐个测点设随机范围与报警线。',
  },
  {
    id: 'theme.cycle',
    keys: 'alt+t',
    label: '切换外观主题',
    group: '外观',
    description: '按「跟随系统 → 亮色 → 暗色」循环切换。',
  },
  {
    id: 'density.toggle',
    keys: 'alt+d',
    label: '切换列表密度',
    group: '外观',
    description: '在「舒适 / 紧凑」之间切换列表行高。',
  },
]

export interface ParsedShortcut {
  /** 主键（小写；`?` 这类符号原样保留） */
  key: string
  /** `mod` = ctrl 或 meta，任一即可 */
  mod: boolean
  ctrl: boolean
  meta: boolean
  alt: boolean
  shift: boolean
}

const MODIFIERS = new Set(['mod', 'ctrl', 'meta', 'alt', 'shift'])

/** 把 `mod+k` 这类规范串拆成可比较的结构。未知修饰键按主键处理，不抛错。 */
export function parseShortcut(keys: string): ParsedShortcut {
  const tokens = keys.toLowerCase().split('+').map((s) => s.trim()).filter(Boolean)
  const parsed: ParsedShortcut = {
    key: '', mod: false, ctrl: false, meta: false, alt: false, shift: false,
  }
  for (const token of tokens) {
    if (token === 'mod') parsed.mod = true
    else if (token === 'ctrl') parsed.ctrl = true
    else if (token === 'meta') parsed.meta = true
    else if (token === 'alt') parsed.alt = true
    else if (token === 'shift') parsed.shift = true
    else if (MODIFIERS.has(token)) continue
    else parsed.key = token
  }
  return parsed
}

/** 焦点是否在可输入控件里（含 contentEditable）。 */
export function isTypingTarget(target: EventTarget | null): boolean {
  const el = target as (HTMLElement & { tagName?: string }) | null
  if (!el || typeof el.tagName !== 'string') return false
  const tag = el.tagName.toLowerCase()
  return tag === 'input' || tag === 'textarea' || tag === 'select'
    || el.isContentEditable === true
}

/**
 * 事件是否命中某个组合键。
 *
 * 规则（全部有理由，改动前先读）：
 *   · `repeat` / IME 组字中不匹配 —— 按住 Ctrl+K 不该让命令面板反复开合；
 *   · 修饰键必须**精确**匹配（多按了 Alt 就不算 `mod+k`）；
 *   · Shift 只对字母/数字主键严格；符号键（`?`）在多数键盘上本就需要 Shift；
 *   · 输入框里的**无修饰**单键不匹配（见文件头注释）。
 */
export function matchesShortcut(keys: string, e: KeyboardEvent): boolean {
  if (e.isComposing || e.repeat) return false
  const p = parseShortcut(keys)
  // 【§392 修真实缺陷】平台键判据必须是「**显式声明了什么**」而不是「只认 mod」。
  //
  // 旧实现 `if (p.mod !== (e.ctrlKey || e.metaKey)) return false` 有个致命边角：
  //   `mod` 在按下 Ctrl/⌘ 时恒为 true，而写 `ctrl+k` / `meta+k` 时 `p.mod` 是 false
  //   ⇒ 第一条判据就把它们**全部否掉** ⇒ 这两种写法**永久不会命中**。
  //   而 `parseShortcut` 明确解析 `ctrl`/`meta`、`ParsedShortcut` 为它们留了字段、
  //   `formatShortcut` 也有对应分支 ⇒ 语法"声称支持"、实际"静默失效"，
  //   是本仓最忌的形态（按了没反应，且没有任何报错可查）。
  // 现按语义分开判：`mod` = 任一平台键；`ctrl`/`meta` = 必须**字面**命中。
  const hasCtrlLike = e.ctrlKey || e.metaKey
  const wantsCtrlLike = p.mod || p.ctrl || p.meta
  if (wantsCtrlLike !== hasCtrlLike) return false
  if (p.ctrl && !e.ctrlKey) return false
  if (p.meta && !e.metaKey) return false
  if (p.alt !== e.altKey) return false
  const key = (e.key || '').toLowerCase()
  if (!key || key !== p.key) return false
  const alnum = /^[a-z0-9]$/.test(p.key)
  if (alnum ? p.shift !== e.shiftKey : p.shift && !e.shiftKey) return false
  if (isTypingTarget(e.target) && !hasCtrlLike && !e.altKey) return false
  return true
}

function isMac(): boolean {
  try {
    const platform = navigator.platform || navigator.userAgent || ''
    return /mac|iphone|ipad/i.test(platform)
  } catch {
    return false
  }
}

/** 人类的按键写法：`mod+k` → `Ctrl + K`（Mac 上 `⌘ + K`）。 */
export function formatShortcut(keys: string): string {
  const p = parseShortcut(keys)
  const mac = isMac()
  const parts: string[] = []
  if (p.mod) parts.push(mac ? '⌘' : 'Ctrl')
  if (p.ctrl && !p.mod) parts.push('Ctrl')
  if (p.meta && !p.mod) parts.push('⌘')
  if (p.alt) parts.push(mac ? '⌥' : 'Alt')
  if (p.shift) parts.push('Shift')
  // §392：`parseShortcut` 会把整串转小写 ⇒ 多字符主键（F5 / Enter）此前原样输出成
  // "Ctrl + f5"。功能键与单字符主键都该大写；纯单词键（enter/space）保持原样。
  const key = p.key === ' '
    ? 'Space'
    : p.key.length === 1 || /^f\d{1,2}$/.test(p.key)
      ? p.key.toUpperCase()
      : p.key
  parts.push(key)
  return parts.join(' + ')
}

/**
 * 全局快捷键监听。
 *
 * 处理器按 `ShortcutId` 收齐（漏一个 tsc 报错）；内部用 ref 持有最新闭包，
 * 这样监听器只装一次，不会因为父组件每次渲染而反复解绑/绑定（那会丢按键）。
 */
export function useGlobalShortcuts(handlers: Record<ShortcutId, () => void>): void {
  const ref = useRef(handlers)
  ref.current = handlers
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      for (const def of SHORTCUTS) {
        if (!matchesShortcut(def.keys, e)) continue
        e.preventDefault()
        ref.current[def.id]()
        return
      }
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [])
}
