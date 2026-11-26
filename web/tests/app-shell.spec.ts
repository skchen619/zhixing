import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import ElementPlus from 'element-plus'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const pushMock = vi.fn()
vi.mock('vue-router', () => ({
  useRoute: () => ({ path: '/', params: {} }),
  useRouter: () => ({ push: pushMock }),
}))

import AppShell from '@/layouts/AppShell.vue'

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

function stubMe(payload: unknown = ME) {
  const fetchMock = vi.fn().mockResolvedValue({
    ok: true,
    status: 200,
    text: async () => JSON.stringify(payload),
  })
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

async function mountShell() {
  const pinia = createPinia()
  setActivePinia(pinia)
  const wrapper = mount(AppShell, {
    global: { plugins: [pinia, ElementPlus], stubs: { RouterView: true } },
  })
  await flushPromises()
  return wrapper
}

beforeEach(() => {
  pushMock.mockReset()
  window.localStorage.clear()
})

describe('AppShell 导航', () => {
  it('Element Plus 组件真的注册了，点菜单能触发路由跳转', async () => {
    stubMe()
    const wrapper = await mountShell()

    const items = wrapper.findAll('.el-menu-item')
    expect(items.length, '侧边栏必须有 5 个导航项（Element Plus 未注册时这里会是空）').toBe(5)

    const reports = items.find((item) => item.text().includes('体检报告'))
    expect(reports).toBeTruthy()
    await reports!.trigger('click')
    await flushPromises()

    expect(pushMock).toHaveBeenCalledWith('/reports')
  })

  it('顶栏展示机构/姓名/角色，并提供演示身份切换', async () => {
    stubMe()
    const wrapper = await mountShell()

    expect(wrapper.text()).toContain('演示健康管理机构')
    expect(wrapper.text()).toContain('演示健康管理师')
    expect(wrapper.text(), '顶栏必须显示岗位，否则用户不知道自己是什么角色').toContain('管理员')

    const select = wrapper.find('select.identity-select')
    expect(select.exists(), '需要仅演示用的身份切换器').toBe(true)
    expect(select.findAll('option')).toHaveLength(3)
    expect((select.element as HTMLSelectElement).value).toBe('manager@example.com')
    expect(wrapper.text()).toContain('演示身份')
  })

  it('session 模式显示退出按钮，不显示演示身份切换', async () => {
    stubMe({ ...ME, auth_mode: 'session' })
    const wrapper = await mountShell()

    expect(wrapper.find('select.identity-select').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('演示身份')
    expect(wrapper.text()).toContain('退出登录')
  })
})
