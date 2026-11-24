import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const listPlansMock = vi.fn()
const getPlanMock = vi.fn()
const approveMock = vi.fn()
const rejectMock = vi.fn()

const pushMock = vi.fn()
vi.mock('vue-router', () => ({
  useRoute: () => ({ params: { id: 'pln_1' }, path: '/plans/pln_1' }),
  useRouter: () => ({ push: pushMock }),
}))

vi.mock('@/api/endpoints', () => ({
  planApi: {
    list: (...args: unknown[]) => listPlansMock(...args),
    get: (...args: unknown[]) => getPlanMock(...args),
    approve: (...args: unknown[]) => approveMock(...args),
    reject: (...args: unknown[]) => rejectMock(...args),
  },
}))

import type { Component } from 'vue'

import PlanDetailPage from '@/pages/PlanDetailPage.vue'
import PlansPage from '@/pages/PlansPage.vue'

const PLAN_ROW = {
  id: 'pln_1', customer_name: '叶嘉禾', status: 'draft', revision_id: 'rev_1',
  summary: '控制精制碳水、规律有氧运动', refused: false, refusal_reason: null,
  approved_by: null, approved_at: null, claim_count: 3, verified_claim_count: 2,
  created_at: '2026-11-23T10:00:00',
}

function detail(overrides: Record<string, unknown> = {}) {
  return {
    id: 'pln_1', org_id: 'org_1', customer_id: 'cus_1', revision_id: 'rev_1',
    status: 'draft', start_date: '2026-09-08', summary: '控制精制碳水、规律有氧运动',
    refusal_reason: null, guideline_ids: ['gdl_1'],
    claims: [
      { id: 'clm_1', seq: 1, domain: 'diet', text: '主食替换为全谷物', metric_refs: ['TG'],
        evidence_chunk_ids: ['chk_1', 'chk_2'], status: 'verified', min_similarity: 0.42, reject_reason: null },
      { id: 'clm_2', seq: 2, domain: 'exercise', text: '每周 150 分钟中等强度有氧',
        metric_refs: [], evidence_chunk_ids: [], status: 'needs_human', min_similarity: null, reject_reason: null },
    ],
    tasks: [
      { id: 'tsk_1', week_no: 1, day_no: 1, scheduled_date: '2026-09-08', domain: 'diet', title: '主食替换为全谷物',
        detail: '依据：主食替换为全谷物', metric_codes: ['TG'], claim_id: 'clm_1', status: 'pending' },
      { id: 'tsk_2', week_no: 1, day_no: 2, scheduled_date: '2026-09-09', domain: 'exercise', title: '30 分钟快走',
        detail: '通用任务', metric_codes: [], claim_id: null, status: 'pending' },
    ],
    approved_by: null, approved_at: null, created_at: '2026-11-23T10:00:00',
    ...overrides,
  }
}

beforeEach(() => {
  listPlansMock.mockReset().mockResolvedValue({ items: [PLAN_ROW, { ...PLAN_ROW, id: 'pln_2', status: 'approved', approved_by: 'manager@example.com' }], total: 2 })
  getPlanMock.mockReset().mockResolvedValue(detail())
  approveMock.mockReset().mockResolvedValue(detail({ status: 'approved', approved_by: 'manager@example.com' }))
  rejectMock.mockReset().mockResolvedValue(detail({ status: 'superseded' }))
})

async function mountReady(component: Component) {
  const wrapper = mount(component)
  await flushPromises()
  return wrapper
}

describe('方案列表', () => {
  it('渲染客户、状态、建议数与详情链接', async () => {
    const wrapper = await mountReady(PlansPage)
    const text = wrapper.text()
    expect(listPlansMock).toHaveBeenCalled()
    expect(text).toContain('叶嘉禾')
    expect(text).toContain('草稿')
    expect(text).toContain('已签发')
    expect(text).toContain('2/3')  // verified/claim
    const links = wrapper.findAll('a[href^="/plans/"]')
    expect(links.length).toBe(2)
  })

  it('每行有显式「查看方案」按钮，点它进入详情', async () => {
    pushMock.mockReset()
    const wrapper = await mountReady(PlansPage)

    const buttons = wrapper.findAll('button').filter((item) => item.text().includes('查看方案'))
    expect(buttons.length, '每行都要有显式入口，不能只靠点客户名').toBe(2)

    await buttons[0].trigger('click')
    expect(pushMock).toHaveBeenCalledWith('/plans/pln_1')
  })

  it('空列表给出空态', async () => {
    listPlansMock.mockResolvedValue({ items: [], total: 0 })
    const wrapper = await mountReady(PlansPage)
    expect(wrapper.text()).toContain('还没有方案')
  })
})

describe('方案详情', () => {
  it('渲染建议引用状态、相似度与 28 天任务', async () => {
    const wrapper = await mountReady(PlanDetailPage)
    const text = wrapper.text()
    expect(getPlanMock).toHaveBeenCalledWith('pln_1')
    expect(text).toContain('主食替换为全谷物')
    expect(text).toContain('已核验')
    expect(text).toContain('待补依据')
    expect(text).toContain('0.42')
    expect(text).toContain('第 1 周')
    expect(text).toContain('30 分钟快走')
    expect(text).toContain('门禁 4')
  })

  it('签发需要填写审核意见，提交后显示已签发', async () => {
    const wrapper = await mountReady(PlanDetailPage)
    const approveButton = wrapper.findAll('button').find((item) => item.text().includes('签发'))
    expect(approveButton).toBeTruthy()

    await approveButton!.trigger('click')
    const note = wrapper.find('textarea[data-role="approve-note"]')
    await note.setValue('已人工核对')
    const confirm = wrapper.findAll('button').find((item) => item.text().includes('确认签发'))
    await confirm!.trigger('click')
    await flushPromises()

    expect(approveMock).toHaveBeenCalledWith('pln_1', '已人工核对')
    expect(wrapper.text()).toContain('已签发')
  })

  it('退回必须填原因，不填不提交', async () => {
    const wrapper = await mountReady(PlanDetailPage)
    const rejectButton = wrapper.findAll('button').find((item) => item.text().includes('退回'))
    await rejectButton!.trigger('click')

    const confirm = wrapper.findAll('button').find((item) => item.text().includes('确认退回'))
    await confirm!.trigger('click')
    await flushPromises()
    expect(rejectMock).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('请填写退回原因')

    const reason = wrapper.find('textarea[data-role="reject-reason"]')
    await reason.setValue('运动强度需与康复科确认')
    await confirm!.trigger('click')
    await flushPromises()
    expect(rejectMock).toHaveBeenCalledWith('pln_1', '运动强度需与康复科确认')
  })

  it('拒答方案显示系统拒答且没有签发按钮', async () => {
    getPlanMock.mockResolvedValue(detail({
      status: 'draft', refusal_reason: 'NO_EVIDENCE: 检索最高分 0.05 < 阈值 0.18', claims: [], tasks: [],
    }))
    const wrapper = await mountReady(PlanDetailPage)
    const text = wrapper.text()
    expect(text).toContain('系统拒答')
    expect(text).toContain('NO_EVIDENCE')
    const approveButton = wrapper.findAll('button').find((item) => item.text().includes('签发'))
    expect(approveButton).toBeUndefined()
  })
})
