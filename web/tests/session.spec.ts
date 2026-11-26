import { createPinia, setActivePinia } from 'pinia'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { useSessionStore } from '@/stores/session'

const ME = {
  id: 'usr_demo',
  email: 'manager@example.com',
  name: '演示健康管理师',
  role: 'admin',
  role_label: '管理员',
  org_id: 'org_demo',
  org_name: '演示健康管理机构',
  auth_mode: 'demo',
}

function stubFetch(...responses: Array<{ ok?: boolean; status?: number; body: unknown }>) {
  const fetchMock = vi.fn()
  for (const response of responses) {
    fetchMock.mockResolvedValueOnce({
      ok: response.ok ?? true,
      status: response.status ?? 200,
      text: async () => JSON.stringify(response.body),
    })
  }
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

beforeEach(() => {
  window.localStorage.clear()
  setActivePinia(createPinia())
})

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('演示身份 store', () => {
  it('loadMe 把 /me 解析成用户与角色', async () => {
    stubFetch({ body: ME })
    const session = useSessionStore()

    expect(typeof session.loadMe, '/me 未接入时这里会是 undefined').toBe('function')
    await session.loadMe()

    expect(session.user?.role).toBe('admin')
    expect(session.roleLabel).toBe('管理员')
    expect(session.orgName).toBe('演示健康管理机构')
    expect(session.role).toBe('admin')
  })

  it('switchTo 写 localStorage，并让下一次请求带上 X-User-Email', async () => {
    const fetchMock = stubFetch({
      body: { ...ME, email: 'consultant@example.com', role: 'consultant', role_label: '咨询师' },
    })
    const session = useSessionStore()

    await session.switchTo('consultant@example.com')

    expect(window.localStorage.getItem('zhixing.demo_email')).toBe('consultant@example.com')
    const [, init] = fetchMock.mock.calls.at(-1) as [string, RequestInit]
    expect((init.headers as Record<string, string>)['X-User-Email']).toBe('consultant@example.com')
    expect(session.role).toBe('consultant')
  })

  it('本地存的演示邮箱不存在时清空并回落到默认身份', async () => {
    window.localStorage.setItem('zhixing.demo_email', 'ghost@example.com')
    stubFetch(
      { ok: false, status: 404, body: { detail: { code: 'NOT_FOUND', message: '演示用户不存在' } } },
      { body: ME },
    )
    const session = useSessionStore()

    await session.loadMe()

    expect(window.localStorage.getItem('zhixing.demo_email')).toBeNull()
    expect(session.user?.email).toBe('manager@example.com')
    expect(session.role).toBe('admin')
  })

  it('目标账号停用（403）时保留存储并暴露错误，不静默切换成 admin', async () => {
    window.localStorage.setItem('zhixing.demo_email', 'disabled@example.com')
    stubFetch({
      ok: false,
      status: 403,
      body: { detail: { code: 'PERMISSION_DENIED', message: '账号已停用' } },
    })
    const session = useSessionStore()

    await session.loadMe()

    expect(window.localStorage.getItem('zhixing.demo_email')).toBe('disabled@example.com')
    expect(session.user).toBeNull()
    expect(session.error).toContain('停用')
  })
})
