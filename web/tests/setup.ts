import { beforeEach } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'

import { useSessionStore } from '@/stores/session'

// jsdom 在部分 vitest 组合下不提供 window.localStorage（Node 22 的 localStorage 实验特性会遮蔽 jsdom 实现），
// 而演示身份切换依赖它。这里补一个内存实现，只影响测试，不影响浏览器运行时。
function installMemoryStorage() {
  const data = new Map<string, string>()
  const storage = {
    get length() {
      return data.size
    },
    clear() {
      data.clear()
    },
    getItem(key: string) {
      return data.has(key) ? (data.get(key) as string) : null
    },
    key(index: number) {
      return Array.from(data.keys())[index] ?? null
    },
    removeItem(key: string) {
      data.delete(key)
    },
    setItem(key: string, value: string) {
      data.set(key, String(value))
    },
  }
  Object.defineProperty(window, 'localStorage', { value: storage, configurable: true })
}

if (typeof window !== 'undefined') {
  try {
    if (!window.localStorage) installMemoryStorage()
  } catch {
    installMemoryStorage()
  }
}

// 页面测试的默认身份：admin（与后端「不传 X-User-Email 用演示管理员」一致）。
// 需要测其它岗位的用例在 mount 前调用 tests/helpers.ts 的 asRole()。
beforeEach(() => {
  setActivePinia(createPinia())
  useSessionStore().user = {
    id: 'usr_admin_test',
    email: 'manager@example.com',
    name: '演示健康管理师',
    role: 'admin',
    role_label: '管理员',
    org_id: 'org_test',
    org_name: '演示健康管理机构',
  }
})
