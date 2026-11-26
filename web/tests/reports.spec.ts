import { flushPromises, mount } from '@vue/test-utils'
import type { VueWrapper } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const pushMock = vi.fn()
vi.mock('vue-router', () => ({
  useRouter: () => ({ push: pushMock }),
}))

const listReportsMock = vi.fn()
const uploadReportMock = vi.fn()
const reparseMock = vi.fn()
const deleteReportMock = vi.fn()

vi.mock('@/api/endpoints', () => ({
  intakeApi: {
    listReports: (...args: unknown[]) => listReportsMock(...args),
    uploadReport: (...args: unknown[]) => uploadReportMock(...args),
    reparse: (...args: unknown[]) => reparseMock(...args),
    deleteReport: (...args: unknown[]) => deleteReportMock(...args),
  },
}))

import ReportsPage from '@/pages/ReportsPage.vue'
import { asRole } from './helpers'

const ROWS = [
  {
    id: 'rep_1', customer_name: '叶嘉禾', report_date: '2026-09-07', status: 'extracted',
    error_code: null, page_count: 2, metric_count: 19, pending_review: 19,
    revision_id: 'rev_1', revision_status: 'draft', created_at: '2026-11-23T10:00:00',
  },
  {
    id: 'rep_2', customer_name: '唐沐晴', report_date: '2026-09-06', status: 'failed',
    error_code: 'EXTRACTION_FAILED', page_count: 2, metric_count: 2, pending_review: 2,
    revision_id: 'rev_2', revision_status: 'draft', created_at: '2026-11-22T09:00:00',
  },
]

beforeEach(() => {
  pushMock.mockReset()
  listReportsMock.mockReset().mockResolvedValue({ items: ROWS, total: ROWS.length })
  uploadReportMock.mockReset()
  reparseMock.mockReset()
  deleteReportMock.mockReset().mockResolvedValue({ deleted: true, report_id: 'rep_2' })
})

async function mountReady() {
  const wrapper = mount(ReportsPage)
  await flushPromises()
  return wrapper
}

describe('报告列表', () => {
  it('渲染客户、状态、指标数与详情链接', async () => {
    const wrapper = await mountReady()
    const text = wrapper.text()

    expect(listReportsMock).toHaveBeenCalled()
    expect(text).toContain('叶嘉禾')
    expect(text).toContain('唐沐晴')
    expect(text).toContain('待核对')
    expect(text).toContain('解析失败')
    expect(text).toContain('19 项')

    const links = wrapper.findAll('a[href^="/reports/"]')
    expect(links.length).toBe(2)
    expect(links[0].attributes('href')).toBe('/reports/rep_1')
  })

  it('每行有显式「查看详情」按钮，点它进入报告核对页', async () => {
    pushMock.mockReset()
    const wrapper = await mountReady()

    const buttons = wrapper.findAll('button').filter((item) => item.text().includes('查看详情'))
    expect(buttons.length, '每行都要有显式入口，不能只靠点客户名').toBe(2)

    await buttons[0].trigger('click')
    expect(pushMock).toHaveBeenCalledWith('/reports/rep_1')
  })

  it('失败/未确认报告可以删除，确认后调用 DELETE 并刷新', async () => {
    const confirmSpy = vi.spyOn(window, 'confirm').mockReturnValue(true)
    const wrapper = await mountReady()
    const deleteButtons = wrapper.findAll('button').filter((item) => item.text() === '删除')
    expect(deleteButtons.length, '失败/未确认行都要有删除入口').toBe(2)

    await deleteButtons[0].trigger('click')
    await flushPromises()

    expect(deleteReportMock).toHaveBeenCalledWith('rep_1')
    expect(listReportsMock).toHaveBeenCalledTimes(2)
    confirmSpy.mockRestore()
  })

  it('取消确认时不会调用删除接口', async () => {
    const confirmSpy = vi.spyOn(window, 'confirm').mockReturnValue(false)
    const wrapper = await mountReady()
    const deleteButton = wrapper.findAll('button').find((item) => item.text() === '删除')
    await deleteButton!.trigger('click')
    await flushPromises()

    expect(deleteReportMock).not.toHaveBeenCalled()
    confirmSpy.mockRestore()
  })

  it('审核角色看不到删除按钮', async () => {
    asRole('reviewer')
    const wrapper = await mountReady()
    expect(wrapper.findAll('button').some((item) => item.text() === '删除')).toBe(false)
  })

  it('按状态筛选会带 status 重新请求', async () => {
    const wrapper = await mountReady()
    const filterButton = wrapper.findAll('button').find((button) => button.text().includes('解析失败'))
    expect(filterButton).toBeTruthy()

    await filterButton!.trigger('click')
    await flushPromises()

    const lastCall = listReportsMock.mock.calls.at(-1)?.[0] as { status?: string } | undefined
    expect(lastCall?.status).toBe('failed')
  })

  it('空列表给出上传引导', async () => {
    listReportsMock.mockResolvedValue({ items: [], total: 0 })
    const wrapper = await mountReady()
    expect(wrapper.text()).toContain('还没有报告')
  })

  it('失败报告可以点「重新解析」并刷新列表', async () => {
    reparseMock.mockResolvedValue({})
    const wrapper = await mountReady()
    const callsBefore = listReportsMock.mock.calls.length
    const reparseButton = wrapper.findAll('button').find((button) => button.text().includes('重新解析'))
    expect(reparseButton).toBeTruthy()

    await reparseButton!.trigger('click')
    await flushPromises()

    expect(reparseMock).toHaveBeenCalledWith('rep_2')
    expect(listReportsMock.mock.calls.length).toBeGreaterThan(callsBefore)
  })
})

describe('上传', () => {
  async function uploadFile(wrapper: VueWrapper, file: File) {
    const input = wrapper.find('input[type="file"]')
    Object.defineProperty(input.element, 'files', { value: [file] })
    await input.trigger('change')
    await flushPromises()
  }

  it('上传成功跳转到报告详情', async () => {
    uploadReportMock.mockResolvedValue({ report_id: 'rep_new', status: 'extracted', created: true })
    const wrapper = await mountReady()
    await uploadFile(wrapper, new File([new Uint8Array([1])], 'report.pdf', { type: 'application/pdf' }))

    expect(uploadReportMock).toHaveBeenCalledTimes(1)
    expect(pushMock).toHaveBeenCalledWith('/reports/rep_new')
  })

  it('重复文件（created=false）提示已存在并跳到旧报告', async () => {
    uploadReportMock.mockResolvedValue({ report_id: 'rep_dup', status: 'extracted', created: false })
    const wrapper = await mountReady()
    await uploadFile(wrapper, new File([new Uint8Array([1])], 'report.pdf', { type: 'application/pdf' }))

    expect(wrapper.text()).toContain('已存在')
    // 带着 duplicate 标记跳转：详情页需要展示「这份文件之前传过」的横幅，否则用户以为没生效\n    expect(pushMock).toHaveBeenCalledWith('/reports/rep_dup?duplicate=1')
  })

  it('超过 20MB 的文件前端直接拦截，不发请求', async () => {
    const wrapper = await mountReady()
    const big = new File([new Uint8Array(21 * 1024 * 1024)], 'big.pdf', { type: 'application/pdf' })
    await uploadFile(wrapper, big)

    expect(uploadReportMock).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('20MB')
  })
})

describe('岗位显隐（T6）', () => {
  it('审核角色看不到上传与重新解析，并提示只读', async () => {
    asRole('reviewer')
    const wrapper = await mountReady()

    expect(wrapper.findAll('button').some((button) => button.text().includes('上传 PDF'))).toBe(false)
    expect(wrapper.findAll('button').some((button) => button.text().includes('重新解析'))).toBe(false)
    expect(wrapper.text()).toContain('审核身份只读')
  })
})
