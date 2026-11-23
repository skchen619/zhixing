import { flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import ElementPlus from 'element-plus'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const pushMock = vi.fn()
vi.mock('vue-router', () => ({
  useRoute: () => ({ path: '/', params: {} }),
  useRouter: () => ({ push: pushMock }),
}))

import AppShell from '@/layouts/AppShell.vue'

beforeEach(() => {
  pushMock.mockReset()
})

describe('AppShell 导航', () => {
  it('Element Plus 组件真的注册了，点菜单能触发路由跳转', async () => {
    const wrapper = mount(AppShell, {
      global: {
        plugins: [createPinia(), ElementPlus],
        stubs: { RouterView: true },
      },
    })
    await flushPromises()

    const items = wrapper.findAll('.el-menu-item')
    expect(items.length, '侧边栏必须有 5 个导航项（Element Plus 未注册时这里会是空）').toBe(5)

    const reports = items.find((item) => item.text().includes('体检报告'))
    expect(reports).toBeTruthy()
    await reports!.trigger('click')
    await flushPromises()

    expect(pushMock).toHaveBeenCalledWith('/reports')
  })
})
