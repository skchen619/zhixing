import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const listGuidelinesMock = vi.fn()
const ingestGuidelineMock = vi.fn()

vi.mock('@/api/endpoints', () => ({
  kbApi: {
    listGuidelines: (...args: unknown[]) => listGuidelinesMock(...args),
    ingestGuideline: (...args: unknown[]) => ingestGuidelineMock(...args),
  },
}))

import GuidelinesPage from '@/pages/GuidelinesPage.vue'
import { asRole } from './helpers'

const ROWS = [
  { id: 'gdl_1', title: '代谢综合征干预指南', publisher: '测试医学会', version: 'v2',
    status: 'active', org_id: null, chunk_count: 13, effective_date: null },
  { id: 'gdl_2', title: '机构私有指南', publisher: '', version: 'v1',
    status: 'active', org_id: 'org_1', chunk_count: 5, effective_date: null },
]

beforeEach(() => {
  listGuidelinesMock.mockReset().mockResolvedValue(ROWS)
  ingestGuidelineMock.mockReset().mockResolvedValue({ id: 'gdl_new', chunk_count: 8 })
})

async function mountReady() {
  const wrapper = mount(GuidelinesPage)
  await flushPromises()
  return wrapper
}

describe('指南库', () => {
  it('渲染标题、版本、分片数与可见范围', async () => {
    const wrapper = await mountReady()
    const text = wrapper.text()
    expect(listGuidelinesMock).toHaveBeenCalled()
    expect(text).toContain('代谢综合征干预指南')
    expect(text).toContain('v2')
    expect(text).toContain('13')
    expect(text).toContain('平台公共')
    expect(text).toContain('机构私有')
  })

  it('空列表给出空态', async () => {
    listGuidelinesMock.mockResolvedValue([])
    const wrapper = await mountReady()
    expect(wrapper.text()).toContain('还没有指南')
  })

  it('导入指南：必填校验不通过不发请求', async () => {
    const wrapper = await mountReady()
    const button = wrapper.findAll('button').find((item) => item.text().includes('导入指南'))
    await button!.trigger('click')
    await flushPromises()

    expect(ingestGuidelineMock).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('请填写标题与正文')
  })

  it('导入成功后刷新列表并提示', async () => {
    const wrapper = await mountReady()
    await wrapper.find('input[data-role="guideline-title"]').setValue('新指南')
    await wrapper.find('input[data-role="guideline-version"]').setValue('v1')
    await wrapper.find('textarea[data-role="guideline-text"]').setValue('第1条 建议控制精制碳水。')

    const callsBefore = listGuidelinesMock.mock.calls.length
    const button = wrapper.findAll('button').find((item) => item.text().includes('导入指南'))
    await button!.trigger('click')
    await flushPromises()

    expect(ingestGuidelineMock).toHaveBeenCalledWith({
      title: '新指南', version: 'v1', text: '第1条 建议控制精制碳水。',
    })
    expect(listGuidelinesMock.mock.calls.length).toBeGreaterThan(callsBefore)
    expect(wrapper.text()).toContain('已导入')
  })

  it('导入失败显示错误', async () => {
    ingestGuidelineMock.mockRejectedValue(new Error('向量化失败'))
    const wrapper = await mountReady()
    await wrapper.find('input[data-role="guideline-title"]').setValue('新指南')
    await wrapper.find('textarea[data-role="guideline-text"]').setValue('第1条 xxx')
    const button = wrapper.findAll('button').find((item) => item.text().includes('导入指南'))
    await button!.trigger('click')
    await flushPromises()

    expect(wrapper.text()).toContain('向量化失败')
  })
})

describe('岗位显隐（T6）', () => {
  it('非管理员看不到导入表单与导入按钮', async () => {
    asRole('consultant')
    const wrapper = await mountReady()

    expect(wrapper.find('input[data-role="guideline-title"]').exists()).toBe(false)
    expect(wrapper.findAll('button').some((button) => button.text().includes('导入指南'))).toBe(false)
    expect(wrapper.text()).toContain('仅管理员')
  })
})
