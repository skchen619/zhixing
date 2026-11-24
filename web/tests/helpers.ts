import { createPinia, setActivePinia } from 'pinia'

import { useSessionStore } from '@/stores/session'
import type { Role } from '@/stores/session'

const LABELS: Record<Role, string> = {
  consultant: '咨询师',
  reviewer: '审核',
  admin: '管理员',
}

/** 页面测试用：把当前（新）pinia 的演示身份切成指定岗位。 */
export function asRole(role: Role) {
  setActivePinia(createPinia())
  const session = useSessionStore()
  session.user = {
    id: `usr_${role}_test`,
    email: `${role}@example.com`,
    name: `演示${LABELS[role]}`,
    role,
    role_label: LABELS[role],
    org_id: 'org_test',
    org_name: '演示健康管理机构',
  }
  return session
}
