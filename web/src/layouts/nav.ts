/** 侧边栏导航配置（独立成纯数据，方便测试与后续按权限过滤）。 */
export interface NavItem {
  path: string
  label: string
  icon: string
}

export const NAV_ITEMS: NavItem[] = [
  { path: '/', label: '工作台', icon: 'Odometer' },
  { path: '/reports', label: '体检报告', icon: 'Document' },
  { path: '/search', label: '检索调试台', icon: 'Search' },
  { path: '/plans', label: '干预方案', icon: 'List' },
  { path: '/guidelines', label: '指南库', icon: 'Collection' },
]

/** 当前路径是否命中某个导航项：/reports/xxx 命中 /reports，" /" 只精确命中。 */
export function isNavActive(itemPath: string, currentPath: string): boolean {
  if (itemPath === '/') return currentPath === '/'
  return currentPath === itemPath || currentPath.startsWith(`${itemPath}/`)
}
