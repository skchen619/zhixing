import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import DashboardPage from '@/pages/DashboardPage.vue'

const overviewMock = vi.fn()

vi.mock('@/api/endpoints', () => ({
  dashboardApi: {
    overview: (...args: unknown[]) => overviewMock(...args),
  },
}))

const OVERVIEW = {
  reports: { total: 12, pending: 3, effective: 8, failed: 1 },
  plans: { total: 5, draft: 2, approved: 3 },
  citation: { verified: 17, total: 20, ratio: 0.85 },
  cost: { cny_7d: 0.0604, calls_7d: 19 },
  recent_reports: [
    {
      id: 'rep_1', customer_name: '叶嘉禾', report_date: '2026-09-07', status: 'extracted',
      error_code: null, page_count: 2, metric_count: 19, pending_review: 19,
      revision_id: 'rev_1', revision_status: 'draft', created_at: '2026-11-23T10:00:00',
    },
    {
      id: 'rep_2', customer_name: '唐沐晴', report_date: '2026-09-06', status: 'effective',
      error_code: null, page_count: 2, metric_count: 13, pending_review: 0,
      revision_id: 'rev_2', revision_status: 'effective', created_at: '2026-11-22T09:00:00',
    },
  ],
}

beforeEach(() => {
  overviewMock.mockReset()
  overviewMock.mockResolvedValue(OVERVIEW)
})

async function mountReady() {
  const wrapper = mount(DashboardPage, { global: { stubs: { RouterLink: true } } })
  await flushPromises()
  return wrapper
}

describe('工作台', () => {
  it('四张卡展示 overview 的真实数据', async () => {
    const wrapper = await mountReady()
    const text = wrapper.text()

    expect(overviewMock).toHaveBeenCalledTimes(1)
    expect(text).toContain('12')          // 报告总数
    expect(text).toContain('待处理报告')
    expect(text).toContain('3')           // 待处理
    expect(text).toContain('8')           // 已生效
    expect(text).toContain('85.0%')       // 引用可溯源率
    expect(text).toContain('¥0.0604')     // 近 7 天成本
    expect(text).toContain('5')           // 方案总数
  })

  it('最近报告表格带客户名、状态文案和详情链接', async () => {
    const wrapper = await mountReady()
    const text = wrapper.text()
    expect(text).toContain('叶嘉禾')
    expect(text).toContain('唐沐晴')
    expect(text).toContain('待核对')      // extracted 的文案
    expect(text).toContain('已生效')

    const links = wrapper.findAll('a[href^="/reports/"]')
    expect(links.length).toBe(2)
    expect(links[0].attributes('href')).toBe('/reports/rep_1')
  })

  it('接口失败时有错误态与重试按钮，而不是白屏', async () => {
    overviewMock.mockRejectedValueOnce(new Error('后端 502'))
    const wrapper = await mountReady()

    expect(wrapper.text()).toContain('加载失败')
    expect(wrapper.text()).toContain('后端 502')
    const retry = wrapper.findAll('button').find((button) => button.text().includes('重试'))
    expect(retry).toBeTruthy()

    overviewMock.mockResolvedValueOnce(OVERVIEW)
    await retry!.trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('85.0%')
  })
})
