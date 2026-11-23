import { defineStore } from 'pinia'

interface SessionState {
  userName: string
  orgName: string
}

/** 演示身份：后端用 X-User-Email 头/默认演示账号，前端只做展示。 */
export const useSessionStore = defineStore('session', {
  state: (): SessionState => ({
    userName: '演示健康管理师',
    orgName: '演示健康管理机构',
  }),
})
