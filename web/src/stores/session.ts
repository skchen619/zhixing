import { defineStore } from 'pinia'

import { ApiError, IDENTITY_STORAGE_KEY, api } from '@/api/client'

export type Role = 'consultant' | 'reviewer' | 'admin'

export interface UserInfo {
  id: string
  email: string
  name: string
  role: Role
  role_label: string
  org_id: string
  org_name: string
}

/** 仅演示用：与后端 app/core/roles.py 的 DEMO_ROLE_USERS 保持一致（改 email 必须两边同步）。 */
export const DEMO_IDENTITIES = [
  { email: 'manager@example.com', label: '管理员（演示）' },
  { email: 'consultant@example.com', label: '咨询师（演示）' },
  { email: 'reviewer@example.com', label: '审核（演示）' },
] as const

function readStoredEmail(): string | null {
  try {
    return window.localStorage.getItem(IDENTITY_STORAGE_KEY)
  } catch {
    return null
  }
}

function writeStoredEmail(email: string): void {
  try {
    window.localStorage.setItem(IDENTITY_STORAGE_KEY, email)
  } catch {
    // 浏览器禁用存储时仍允许本次会话切换；刷新后回到默认身份
  }
}

function clearStoredEmail(): void {
  try {
    window.localStorage.removeItem(IDENTITY_STORAGE_KEY)
  } catch {
    // 同上
  }
}

function messageOf(exc: unknown): string {
  return exc instanceof Error ? exc.message : String(exc)
}

/** 演示身份：后端用 X-User-Email 头识别，这里只负责展示与切换。 */
export const useSessionStore = defineStore('session', {
  state: () => ({
    user: null as UserInfo | null,
    loading: false,
    error: '',
  }),
  getters: {
    role: (state): Role | null => state.user?.role ?? null,
    roleLabel: (state): string => state.user?.role_label ?? '',
    userName: (state): string => state.user?.name ?? '未识别身份',
    orgName: (state): string => state.user?.org_name ?? '',
    identityEmail: (state): string => state.user?.email ?? '',
  },
  actions: {
    async loadMe(): Promise<void> {
      this.loading = true
      this.error = ''
      const stored = readStoredEmail()
      try {
        this.user = await api.get<UserInfo>('/api/v1/me')
      } catch (exc) {
        // 本地存的演示账号被删（404）：清掉存储，回落到后端默认演示账号。
        // 403（停用）不回落：保留存储并展示错误，避免静默把用户换成管理员。
        if (stored && exc instanceof ApiError && exc.status === 404) {
          clearStoredEmail()
          try {
            this.user = await api.get<UserInfo>('/api/v1/me')
          } catch (retry) {
            this.user = null
            this.error = messageOf(retry)
          }
        } else {
          this.user = null
          this.error = messageOf(exc)
        }
      } finally {
        this.loading = false
      }
    },

    async switchTo(email: string): Promise<void> {
      if (!email) return
      writeStoredEmail(email)
      await this.loadMe()
    },
  },
})
