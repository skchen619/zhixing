import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const pushMock = vi.fn()
vi.mock('vue-router', () => ({
  useRoute: () => ({ params: { id: 'cus_1' }, path: '/customers/cus_1/review' }),
  useRouter: () => ({ push: pushMock }),
}))

const diffMock = vi.fn()
const generateMock = vi.fn()

vi.mock('@/api/endpoints', () => ({
  reviewApi: {
    diff: (...args: unknown[]) => diffMock(...args),
    metricTrend: vi.fn(),
  },
  planApi: {
    generate: (...args: unknown[]) => generateMock(...args),
  },
}))

import ReviewPage from '@/pages/ReviewPage.vue'

function diffFixture(overrides: Record<string, unknown> = {}) {
  return {
    available: true,
    customer_id: 'cus_1',
    customer_name: '郭婷',
    rule: 'distance_to_ref_range',
    base: { revision_id: 'rev_old', report_id: 'rep_old', report_date: '2026-06-01' },
    latest: { revision_id: 'rev_new', report_id: 'rep_new', report_date: '2026-09-01' },
    items: [
      { metric_code: 'fbg', name_cn: '空腹血糖', unit: 'mmol/L', before: 7.3, after: 6.1, delta: -1.2,
        before_judgment: 'high', after_judgment: 'normal', ref_low: 3.9, ref_high: 6.1,
        trend: 'improved', reason: '离参考区间更近' },
      { metric_code: 'ua', name_cn: '尿酸', unit: 'umol/L', before: 420, after: 480, delta: 60,
        before_judgment: 'high', after_judgment: 'high', ref_low: 125, ref_high: 350,
        trend: 'worsened', reason: '离参考区间更远' },
    ],
    ...overrides,
  }
}

beforeEach(() => {
  pushMock.mockReset()
  diffMock.mockReset().mockResolvedValue(diffFixture())
  generateMock.mockReset().mockResolvedValue({ id: 'pln_new' })
})

async function mountReady() {
  const wrapper = mount(ReviewPage)
  await flushPromises()
  return wrapper
}

describe('复评页', () => {
  it('渲染两次报告的对比表与趋势标签', async () => {
    const wrapper = await mountReady()

    expect(diffMock).toHaveBeenCalledWith('cus_1')
    const text = wrapper.text()
    expect(text).toContain('空腹血糖')
    expect(text).toContain('7.3')
    expect(text).toContain('6.1')
    expect(text).toContain('-1.2')
    expect(text).toContain('偏高 → 正常')  // 判定列用中文，不直接暴露 high/normal\n    expect(text).toContain('改善')
    expect(text).toContain('恶化')
    expect(text).toContain('2026-06-01')
    expect(text).toContain('2026-09-01')
  })

  it('「用最新报告生成新方案」会带上最新修订并跳转新方案', async () => {
    const wrapper = await mountReady()

    const button = wrapper.findAll('button').find((item) => item.text().includes('用最新报告生成新方案'))
    await button!.trigger('click')
    await flushPromises()

    expect(generateMock).toHaveBeenCalledWith('rev_new')
    expect(pushMock).toHaveBeenCalledWith('/plans/pln_new')
  })

  it('只有一份生效报告时显示空态而不是空表', async () => {
    diffMock.mockResolvedValue({
      available: false,
      customer_id: 'cus_1',
      reason: '该客户还没有两份已生效报告（至少需要两次已生效体检才能复评）',
      items: [],
    })
    const wrapper = await mountReady()

    expect(wrapper.text()).toContain('还不能复评')
    expect(wrapper.text()).toContain('两份已生效报告')
    const button = wrapper.findAll('button').find((item) => item.text().includes('用最新报告生成新方案'))
    expect(button).toBeUndefined()
  })

  it('加载失败显示错误态', async () => {
    diffMock.mockRejectedValue(new Error('客户不存在'))
    const wrapper = await mountReady()

    expect(wrapper.text()).toContain('加载失败')
    expect(wrapper.text()).toContain('客户不存在')
  })
})
