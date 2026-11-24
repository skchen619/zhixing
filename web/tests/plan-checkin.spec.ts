import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const pushMock = vi.fn()
vi.mock('vue-router', () => ({
  useRoute: () => ({ params: { id: 'pln_1' }, path: '/plans/pln_1' }),
  useRouter: () => ({ push: pushMock }),
}))

const getPlanMock = vi.fn()
const listCheckinsMock = vi.fn()
const upsertCheckinMock = vi.fn()

vi.mock('@/api/endpoints', () => ({
  planApi: {
    get: (...args: unknown[]) => getPlanMock(...args),
    listCheckins: (...args: unknown[]) => listCheckinsMock(...args),
    upsertCheckin: (...args: unknown[]) => upsertCheckinMock(...args),
    approve: vi.fn(),
    reject: vi.fn(),
    generate: vi.fn(),
  },
}))

import PlanDetailPage from '@/pages/PlanDetailPage.vue'
import { todayIso } from '@/utils/format'
import { asRole } from './helpers'

const TODAY = todayIso()

function planFixture(overrides: Record<string, unknown> = {}) {
  return {
    id: 'pln_1', org_id: 'org_1', customer_id: 'cus_1', revision_id: 'rev_1',
    status: 'approved', start_date: '2026-09-08', summary: '控制精制碳水',
    refusal_reason: null, guideline_ids: ['gdl_1'],
    claims: [],
    tasks: [
      { id: 'tsk_1', week_no: 1, day_no: 1, scheduled_date: '2026-09-08', domain: 'diet',
        title: '主食替换为全谷物', detail: '依据：主食替换为全谷物', metric_codes: ['TG'],
        claim_id: null, status: 'pending' },
      { id: 'tsk_2', week_no: 1, day_no: 2, scheduled_date: '2026-09-09', domain: 'exercise',
        title: '30 分钟快走', detail: '通用任务', metric_codes: [], claim_id: null, status: 'pending' },
    ],
    approved_by: 'usr_demo', approved_at: '2026-11-23T10:00:00', created_at: '2026-11-23T10:00:00',
    ...overrides,
  }
}

const CHECKINS = {
  items: [],
  summary: {
    planned_days: 28, done_days: 1, skipped_days: 0, completion_rate: 1 / 28,
    by_task: [{ task_id: 'tsk_1', done_days: 1, skipped_days: 0 }, { task_id: 'tsk_2', done_days: 0, skipped_days: 0 }],
  },
}

beforeEach(() => {
  pushMock.mockReset()
  getPlanMock.mockReset().mockResolvedValue(planFixture())
  listCheckinsMock.mockReset().mockResolvedValue(CHECKINS)
  upsertCheckinMock.mockReset().mockResolvedValue({ id: 'chk_1' })
})

async function mountReady() {
  const wrapper = mount(PlanDetailPage)
  await flushPromises()
  return wrapper
}

describe('方案打卡', () => {
  it('已签发方案显示打卡入口、依从性进度与复评按钮', async () => {
    const wrapper = await mountReady()

    expect(listCheckinsMock).toHaveBeenCalledWith('pln_1')
    expect(wrapper.text()).toContain('执行打卡与依从性')
    expect(wrapper.text()).toContain('4%')
    expect(wrapper.findAll('button[data-role="checkin-done"]').length).toBe(2)
    expect(wrapper.findAll('button').some((item) => item.text().includes('复评对比'))).toBe(true)
  })

  it('点「完成」→ 填备注 → 确认，会用今天日期提交并刷新进度', async () => {
    const wrapper = await mountReady()

    await wrapper.findAll('button[data-role="checkin-done"]')[0].trigger('click')
    const note = wrapper.find('textarea[data-role="checkin-note"]')
    expect(note.exists(), '打卡应允许填备注').toBe(true)
    await note.setValue('今天走了 8000 步')

    const confirm = wrapper.findAll('button').find((item) => item.text().includes('确认打卡'))
    await confirm!.trigger('click')
    await flushPromises()

    expect(upsertCheckinMock).toHaveBeenCalledWith('pln_1', 'tsk_1', {
      checkin_date: TODAY, status: 'done', note: '今天走了 8000 步',
    })
    expect(listCheckinsMock).toHaveBeenCalledTimes(2)
  })

  it('未签发方案不显示打卡入口', async () => {
    getPlanMock.mockResolvedValue(planFixture({ status: 'draft' }))
    const wrapper = await mountReady()

    expect(wrapper.text()).not.toContain('执行打卡与依从性')
    expect(wrapper.findAll('button[data-role="checkin-done"]').length).toBe(0)
    expect(listCheckinsMock).not.toHaveBeenCalled()
  })

  it('打卡失败会显示错误', async () => {
    upsertCheckinMock.mockRejectedValue(new Error('方案状态不允许打卡'))
    const wrapper = await mountReady()

    await wrapper.findAll('button[data-role="checkin-done"]')[0].trigger('click')
    await wrapper.findAll('button').find((item) => item.text().includes('确认打卡'))!.trigger('click')
    await flushPromises()

    expect(wrapper.text()).toContain('方案状态不允许打卡')
  })
})

describe('岗位显隐（T6）', () => {
  it('咨询师看不到签发/退回，但能看到打卡', async () => {
    asRole('consultant')
    getPlanMock.mockResolvedValue(planFixture({ status: 'draft' }))
    const draftWrapper = await mountReady()

    expect(draftWrapper.findAll('button').some((button) => button.text() === '签发')).toBe(false)
    expect(draftWrapper.findAll('button').some((button) => button.text() === '退回')).toBe(false)
    expect(draftWrapper.text()).toContain('需审核角色')

    getPlanMock.mockResolvedValue(planFixture())
    const approvedWrapper = await mountReady()
    expect(approvedWrapper.findAll('button[data-role="checkin-done"]').length).toBe(2)
  })

  it('审核能看到签发，但看不到打卡按钮', async () => {
    asRole('reviewer')
    getPlanMock.mockResolvedValue(planFixture({ status: 'draft' }))
    const draftWrapper = await mountReady()

    expect(draftWrapper.findAll('button').some((button) => button.text() === '签发')).toBe(true)
    expect(draftWrapper.findAll('button').some((button) => button.text() === '退回')).toBe(true)
    expect(draftWrapper.text()).toContain('门禁 4')

    getPlanMock.mockResolvedValue(planFixture())
    const approvedWrapper = await mountReady()
    expect(approvedWrapper.findAll('button[data-role="checkin-done"]').length).toBe(0)
  })
})
