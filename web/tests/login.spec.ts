import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const replaceMock = vi.fn()
vi.mock('vue-router', () => ({
  useRoute: () => ({ query: {} }),
  useRouter: () => ({ replace: replaceMock }),
}))

import LoginPage from '@/pages/LoginPage.vue'

const USER = {
  id: 'usr_demo',
  email: 'manager@example.com',
  name: '演示健康管理师',
  role: 'admin',
  role_label: '管理员',
  org_id: 'org_demo',
  org_name: '演示健康管理机构',
  auth_mode: 'session',
}

function stubLogin(ok: boolean) {
  const fetchMock = vi.fn()
  fetchMock.mockResolvedValueOnce({
    ok: true,
    status: 200,
    text: async () => JSON.stringify({ auth_mode: 'session', provider_name: '', login_url: null }),
  })
  fetchMock.mockResolvedValueOnce({
    ok,
    status: ok ? 200 : 401,
    text: async () => JSON.stringify(ok ? USER : { detail: { code: 'UNAUTHORIZED', message: '邮箱或密码错误' } }),
  })
  vi.stubGlobal('fetch', fetchMock)
}

function stubOidcConfig() {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue({
    ok: true,
    status: 200,
    text: async () => JSON.stringify({
      auth_mode: 'oidc',
      provider_name: '企业 SSO',
      login_url: '/api/v1/auth/oidc/login',
    }),
  }))
}

async function mountLogin() {
  const pinia = createPinia()
  setActivePinia(pinia)
  const wrapper = mount(LoginPage, { global: { plugins: [pinia] } })
  await flushPromises()
  return wrapper
}

describe('LoginPage', () => {
  beforeEach(() => {
    replaceMock.mockReset()
    window.localStorage.clear()
  })

  it('提交邮箱密码成功后进入工作台', async () => {
    stubLogin(true)
    const wrapper = await mountLogin()

    await wrapper.find('input[type="password"]').setValue('secret')
    await wrapper.find('form').trigger('submit')
    await flushPromises()

    expect(replaceMock).toHaveBeenCalledWith('/')
    expect(wrapper.text()).not.toContain('邮箱或密码错误')
  })

  it('登录失败显示后端错误，不跳转', async () => {
    stubLogin(false)
    const wrapper = await mountLogin()

    await wrapper.find('input[type="password"]').setValue('bad')
    await wrapper.find('form').trigger('submit')
    await flushPromises()

    expect(replaceMock).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('邮箱或密码错误')
  })

  it('oidc 模式只显示 SSO 按钮，不显示密码表单', async () => {
    stubOidcConfig()
    const wrapper = await mountLogin()

    expect(wrapper.find('input[type="password"]').exists()).toBe(false)
    expect(wrapper.text()).toContain('使用 企业 SSO 登录')
    expect(wrapper.find('a.login-submit').attributes('href')).toBe('/api/v1/auth/oidc/login')
  })
})
