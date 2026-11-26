/** 前端岗位矩阵：只用于「显隐/禁用」，真正的强制在后端 require_role。 */
import type { Role } from '@/stores/session'

export type Action =
  | 'report.upload'
  | 'report.gate1'
  | 'report.gate2'
  | 'report.gate3'
  | 'report.reparse'
  | 'report.delete'
  | 'report.generate'
  | 'plan.approve'
  | 'plan.reject'
  | 'plan.checkin'
  | 'guideline.ingest'

const ACTION_ROLES: Record<Action, readonly Role[]> = {
  'report.upload': ['consultant', 'admin'],
  'report.gate1': ['consultant', 'admin'],
  'report.gate2': ['consultant', 'admin'],
  'report.gate3': ['consultant', 'admin'],
  'report.reparse': ['consultant', 'admin'],
  'report.delete': ['consultant', 'admin'],
  'report.generate': ['consultant', 'admin'],
  'plan.approve': ['reviewer', 'admin'],
  'plan.reject': ['reviewer', 'admin'],
  'plan.checkin': ['consultant', 'admin'],
  'guideline.ingest': ['admin'],
}

/** 身份未加载（role 为空）时一律返回 false：宁可少显示，也不要闪出无权按钮。 */
export function can(role: Role | null | undefined, action: Action): boolean {
  return role !== null && role !== undefined && ACTION_ROLES[action].includes(role)
}

export function allowedRoles(action: Action): readonly Role[] {
  return ACTION_ROLES[action]
}
