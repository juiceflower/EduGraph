import type { IconName } from './components/AppIcon.vue'

export interface NavItem {
  path: string
  label: string
  icon: IconName
  badge?: string
}

/** 导航按用户任务组织；地图、图谱和分段表作为当前任务的后续工具。 */
export const primaryNavigation: NavItem[] = [
  { path: '/', label: '首页发现', icon: 'home' },
  { path: '/chat', label: 'AI 知识助手', icon: 'sparkles', badge: '3.0' },
  { path: '/universities', label: '高校检索', icon: 'school' },
  { path: '/majors', label: '专业查询', icon: 'major' },
  { path: '/scores', label: '录取与位次', icon: 'scores' },
  { path: '/graph', label: '关系图谱', icon: 'graph' },
]

export function areaFor(path: string, from?: unknown) {
  if (path === '/chat') return '/chat'
  if (path.startsWith('/scores') || path === '/fractional') return '/scores'
  if (path === '/graph') return from === 'majors' ? '/majors' : from === 'universities' ? '/universities' : '/graph'
  if (path.startsWith('/majors')) return '/majors'
  if (path.startsWith('/universities') || path === '/map') return '/universities'
  return path
}

export function contextualNavigation(area: string): Array<{ path: string; label: string; icon: IconName }> {
  if (area === '/universities') {
    return [
      { path: '/universities', label: '条件筛选', icon: 'school' },
      { path: '/map', label: '地图找校', icon: 'map' },
    ]
  }
  if (area === '/scores') {
    return [
      { path: '/scores', label: '历史录取分数', icon: 'scores' },
      { path: '/fractional', label: '一分一段表', icon: 'fractional' },
    ]
  }
  return []
}
