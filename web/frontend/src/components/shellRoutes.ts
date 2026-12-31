import { Icons } from './icons'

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
