import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const searchMock = vi.fn()
const answerabilityMock = vi.fn()

vi.mock('@/api/endpoints', () => ({
  kbApi: { search: (...args: unknown[]) => searchMock(...args) },
  planApi: { answerability: (...args: unknown[]) => answerabilityMock(...args) },
}))

import { ApiError } from '@/api/client'
import SearchPage from '@/pages/SearchPage.vue'

const SEARCH_RESULT = {
  query: '甘油三酯偏高怎么吃',
  top_score: 0.42,
  hits: [
    {
      chunk_id: 'chk_1', guideline_id: 'gdl_1', clause_no: '第1条',
      heading_path: '第二章 代谢综合征', text: '控制精制碳水与添加糖摄入。',
      score_vector: 0.55, score_bm25: 0.32, score_fused: 0.61, score_rerank: 0.42,
    },
  ],
}

beforeEach(() => {
  searchMock.mockReset().mockResolvedValue(SEARCH_RESULT)
  answerabilityMock.mockReset().mockResolvedValue({
    allowed: false, gate: 'policy', refusal_reason: 'POLICY_DENIED: 处方类请求',
    top_score: 0.42, threshold: 0.18, hits: [],
  })
})

async function mountReady() {
  const wrapper = mount(SearchPage)
  await flushPromises()
  return wrapper
}

async function runQuery(wrapper: ReturnType<typeof mount>, query = '甘油三酯偏高怎么吃') {
  const input = wrapper.find('textarea')
  await input.setValue(query)
  const button = wrapper.findAll('button').find((item) => item.text().includes('检索'))
  await button!.trigger('click')
  await flushPromises()
}

describe('检索调试台', () => {
  it('检索后展示四路分数与条款原文', async () => {
    const wrapper = await mountReady()
    await runQuery(wrapper)

    expect(searchMock).toHaveBeenCalledWith('甘油三酯偏高怎么吃')
    const text = wrapper.text()
    expect(text).toContain('第1条')
    expect(text).toContain('控制精制碳水')
    expect(text).toContain('0.550')   // 向量分
    expect(text).toContain('0.320')   // BM25
    expect(text).toContain('0.610')   // RRF
    expect(text).toContain('0.420')   // 重排
  })

  it('空查询不请求，给出提示', async () => {
    const wrapper = await mountReady()
    const button = wrapper.findAll('button').find((item) => item.text().includes('检索'))
    await button!.trigger('click')
    await flushPromises()

    expect(searchMock).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('请输入')
  })

  it('回答准入检查展示闸门与拒答理由', async () => {
    const wrapper = await mountReady()
    await runQuery(wrapper)

    const checkButton = wrapper.findAll('button').find((item) => item.text().includes('回答准入'))
    expect(checkButton).toBeTruthy()
    await checkButton!.trigger('click')
    await flushPromises()

    expect(answerabilityMock).toHaveBeenCalledWith('甘油三酯偏高怎么吃')
    const text = wrapper.text()
    expect(text).toContain('政策闸门')
    expect(text).toContain('拒答')
    expect(text).toContain('POLICY_DENIED')
  })


  it('模型服务不可用（MODEL_UNAVAILABLE）时给出网络提示与重试按钮', async () => {
    searchMock.mockRejectedValue(new ApiError(503, 'MODEL_UNAVAILABLE', '向量化请求失败: [Errno 11001] getaddrinfo failed'))
    const wrapper = await mountReady()
    await runQuery(wrapper)

    expect(wrapper.text()).toContain('模型服务暂时不可用')
    expect(wrapper.text()).toContain('重试')

    searchMock.mockResolvedValueOnce(SEARCH_RESULT)
    const retry = wrapper.findAll('button').find((item) => item.text().includes('重试'))
    await retry!.trigger('click')
    await flushPromises()
    expect(searchMock).toHaveBeenCalledTimes(2)
    expect(wrapper.text()).toContain('控制精制碳水')
  })
  it('检索失败显示错误而不是空白', async () => {
    searchMock.mockRejectedValue(new Error('后端 500'))
    const wrapper = await mountReady()
    await runQuery(wrapper)
    expect(wrapper.text()).toContain('后端 500')
  })
})
