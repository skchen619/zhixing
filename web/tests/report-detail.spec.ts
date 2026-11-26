import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const pushMock = vi.fn()
const routeMock: { params: Record<string, string>; path: string; query: Record<string, string> } = {
  params: { id: 'rep_1' },
  path: '/reports/rep_1',
  query: {},
}
vi.mock('vue-router', () => ({
  useRoute: () => routeMock,
  useRouter: () => ({ push: pushMock }),
}))

const getReportMock = vi.fn()
const confirmBasicMock = vi.fn()
const reviewMetricsMock = vi.fn()
const confirmEffectiveMock = vi.fn()
const reparseMock = vi.fn()
const generatePlanMock = vi.fn()

vi.mock('@/api/endpoints', () => ({
  intakeApi: {
    getReport: (...args: unknown[]) => getReportMock(...args),
    confirmBasic: (...args: unknown[]) => confirmBasicMock(...args),
    reviewMetrics: (...args: unknown[]) => reviewMetricsMock(...args),
    confirmEffective: (...args: unknown[]) => confirmEffectiveMock(...args),
    reparse: (...args: unknown[]) => reparseMock(...args),
  },
  planApi: {
    generate: (...args: unknown[]) => generatePlanMock(...args),
  },
}))

const viewerMocks = vi.hoisted(() => ({ goToPage: vi.fn() }))
vi.mock('@/components/PdfViewer.vue', async () => {
  const { defineComponent, h } = await import('vue')
  return {
    default: defineComponent({
      name: 'PdfViewer',
      props: { fileUrl: String },
      setup(_props, { expose }) {
        expose({ goToPage: viewerMocks.goToPage })
        return () => h('div', { class: 'stub-pdf-viewer' })
      },
    }),
  }
})

import { ApiError } from '@/api/client'
import ReportDetailPage from '@/pages/ReportDetailPage.vue'
import { asRole } from './helpers'

function metric(code: string, name: string, value: number, extra: Record<string, unknown> = {}) {
  return {
    metric_code: code,
    name_cn: name,
    value_num: value,
    unit: 'mmol/L',
    ref_low: 3.9,
    ref_high: 6.1,
    judgment: 'high',
    review_status: 'pending',
    confidence: 0.9,
    source_quote: `01.${name}${value}mmol/L，本报告列为偏高。`,
    page_no: 1,
    row_version: 1,
    ...extra,
  }
}

function detail(overrides: Record<string, unknown> = {}) {
  return {
    report: {
      id: 'rep_1', customer_name: '叶嘉禾', status: 'extracted', error_code: null,
      page_count: 2, report_date: '2026-09-07', created_at: '2026-11-23T10:00:00',
    },
    revisions: [{ id: 'rev_1', rev_no: 1, status: 'draft', is_effective: false }],
    current_revision: {
      id: 'rev_1', rev_no: 1, status: 'draft',
      basic: { name: '叶嘉禾', gender: 'female', birth_date: '1968-01-27', report_date: '2026-09-07', phone_masked: null },
      metrics: [metric('sbp', '收缩压', 148), metric('dbp', '舒张压', 94)],
      doctor_notes: [],
    },
    job: {
      id: 'job_1', kind: 'report_parse', status: 'succeeded', error_code: null, progress: 1,
      stages: [
        { name: 'parse_pdf', seq: 0, status: 'succeeded', attempts: 1, error_code: null, checkpoint: {} },
        { name: 'ocr', seq: 1, status: 'succeeded', attempts: 1, error_code: null, checkpoint: { ocr_pages: 2, skipped: false } },
        { name: 'extract', seq: 2, status: 'succeeded', attempts: 1, error_code: null, checkpoint: {} },
        { name: 'validate', seq: 3, status: 'succeeded', attempts: 1, error_code: null, checkpoint: {} },
      ],
    },
    ...overrides,
  }
}

function failedDetail() {
  const base = detail()
  return {
    ...base,
    report: { ...base.report, status: 'failed', error_code: 'OCR_UNAVAILABLE' },
    current_revision: null,
    job: { ...base.job, status: 'failed', error_code: 'OCR_UNAVAILABLE' },
  }
}

/** 门禁 1 已确认：门禁 2/3 的用例从这里开始。 */
function confirmedDetail() {
  const base = detail()
  return {
    ...base,
    revisions: [{ ...base.revisions[0], status: 'confirmed' }],
    current_revision: { ...base.current_revision, status: 'confirmed' },
  }
}

beforeEach(() => {
  viewerMocks.goToPage.mockReset()
  routeMock.query = {}
  pushMock.mockReset()
  getReportMock.mockReset().mockResolvedValue(detail())
  confirmBasicMock.mockReset().mockResolvedValue(detail())
  reviewMetricsMock.mockReset()
  confirmEffectiveMock.mockReset()
  reparseMock.mockReset()
  generatePlanMock.mockReset()
})

async function mountReady() {
  const wrapper = mount(ReportDetailPage)
  await flushPromises()
  return wrapper
}

describe('报告核对页', () => {
  it('渲染四段流水线、基础信息与指标表（含引文/置信度）', async () => {
    const wrapper = await mountReady()
    const text = wrapper.text()

    expect(getReportMock).toHaveBeenCalledWith('rep_1')
    expect(text).toContain('parse_pdf')
    expect(text).toContain('ocr')
    expect(text).toContain('extract')
    expect(text).toContain('validate')
    expect(text).toContain('叶嘉禾')
    expect(text).toContain('收缩压')
    expect(text).toContain('148')
    expect(text).toContain('本报告列为偏高')
    expect(text).toContain('门禁 1')
    expect(text).toContain('门禁 2')
  })

  it('OCR 报告顶部提示识别页数', async () => {
    const wrapper = await mountReady()
    expect(wrapper.text()).toContain('OCR 识别 2 页')
    expect(wrapper.text()).toContain('请以原件为准')
  })

  it('失败报告显示错误码、建议与「重新解析」', async () => {
    getReportMock.mockResolvedValue(failedDetail())
    reparseMock.mockResolvedValue({})
    const wrapper = await mountReady()

    expect(wrapper.text()).toContain('OCR_UNAVAILABLE')
    expect(wrapper.text()).toContain('DASHSCOPE_API_KEY')
    const reparseButton = wrapper.findAll('button').find((button) => button.text().includes('重新解析'))
    expect(reparseButton).toBeTruthy()

    getReportMock.mockResolvedValue(detail())
    await reparseButton!.trigger('click')
    await flushPromises()
    expect(reparseMock).toHaveBeenCalledWith('rep_1')
  })

  it('门禁 1 提交基础信息后调用确认接口并刷新', async () => {
    const wrapper = await mountReady()
    const confirmButton = wrapper.findAll('button').find((button) => button.text().includes('确认基础信息'))
    expect(confirmButton).toBeTruthy()

    await confirmButton!.trigger('click')
    await flushPromises()

    expect(confirmBasicMock).toHaveBeenCalledTimes(1)
    const [reportId, payload] = confirmBasicMock.mock.calls[0] as [string, Record<string, unknown>]
    expect(reportId).toBe('rep_1')
    expect(payload.name).toBe('叶嘉禾')
    expect(payload.gender).toBe('female')
  })

  it('门禁 2 改值后按「纠偏」提交，未改的按「采纳」，且都带 row_version', async () => {
    getReportMock.mockResolvedValue(confirmedDetail())
    reviewMetricsMock.mockResolvedValue(confirmedDetail())
    const wrapper = await mountReady()

    const inputs = wrapper.findAll('input[data-role="metric-value"]')
    expect(inputs.length).toBe(2)
    await inputs[0].setValue('152')

    const saveButton = wrapper.findAll('button').find((button) => button.text().includes('保存核对结果'))
    expect(saveButton).toBeTruthy()
    await saveButton!.trigger('click')
    await flushPromises()

    expect(reviewMetricsMock).toHaveBeenCalledTimes(1)
    const [reportId, items] = reviewMetricsMock.mock.calls[0] as [string, Record<string, unknown>[]]
    expect(reportId).toBe('rep_1')
    const corrected = items.find((item) => item.action === 'corrected')
    const adopted = items.find((item) => item.action === 'adopted')
    expect(corrected?.metric_code).toBe('sbp')
    expect(corrected?.value_num).toBe(152)
    expect(corrected?.row_version).toBe(1)
    expect(adopted?.metric_code).toBe('dbp')
    expect(adopted?.row_version).toBe(1)
  })


  it('指标值被清空时拒绝提交，不会静默按 0 纠偏', async () => {
    getReportMock.mockResolvedValue(confirmedDetail())
    const wrapper = await mountReady()
    const inputs = wrapper.findAll('input[data-role="metric-value"]')
    await inputs[0].setValue('')

    const saveButton = wrapper.findAll('button').find((button) => button.text().includes('保存核对结果'))
    await saveButton!.trigger('click')
    await flushPromises()

    expect(reviewMetricsMock).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('不能为空')
  })


  it('点击指标行的「第 N 页」会打开左侧原件并跳到对应页+引文', async () => {
    const wrapper = await mountReady()
    const locate = wrapper.find('button[data-role="locate-original"]')
    expect(locate.exists(), '指标行要有定位原件的入口').toBe(true)

    await locate.trigger('click')
    await flushPromises()

    expect(wrapper.find('.stub-pdf-viewer').exists(), '点击后左侧应挂载原件查看器').toBe(true)
    expect(viewerMocks.goToPage).toHaveBeenCalledWith(1, '01.收缩压148mmol/L，本报告列为偏高。')
  })

  it('门禁 1 的「查看原件」打开原件第 1 页', async () => {
    const wrapper = await mountReady()
    const open = wrapper.findAll('button').find((item) => item.text().includes('查看原件'))
    expect(open).toBeTruthy()

    await open!.trigger('click')
    await flushPromises()

    expect(wrapper.find('.stub-pdf-viewer').exists()).toBe(true)
    expect(viewerMocks.goToPage.mock.calls[0][0]).toBe(1)
  })
  it('已抽取未确认的旧报告也能「按当前规则重新解析」', async () => {
    const wrapper = await mountReady()
    reparseMock.mockResolvedValue({})
    const button = wrapper.findAll('button').find((item) => item.text().includes('按当前规则重新解析'))
    expect(button, 'extracted+draft 的报告应提供按当前规则重跑入口').toBeTruthy()

    await button!.trigger('click')
    await flushPromises()
    expect(reparseMock).toHaveBeenCalledWith('rep_1')
  })

  it('重复上传跳转过来时展示「之前已上传过」横幅', async () => {
    routeMock.query = { duplicate: '1' }
    const wrapper = await mountReady()
    expect(wrapper.text()).toContain('此前已上传')
  })
  it('乐观锁冲突（409）提示刷新而不是静默失败', async () => {
    getReportMock.mockResolvedValue(confirmedDetail())
    reviewMetricsMock.mockRejectedValue(new ApiError(409, 'INVALID_STATE', '该指标已被他人修改，请刷新'))
    const wrapper = await mountReady()

    const saveButton = wrapper.findAll('button').find((button) => button.text().includes('保存核对结果'))
    await saveButton!.trigger('click')
    await flushPromises()

    expect(wrapper.text()).toContain('已被他人修改')
    expect(wrapper.text()).toContain('刷新')
  })

  it('待审未清零时门禁 3 禁用；清零后可生效并生成方案', async () => {
    getReportMock.mockResolvedValue(confirmedDetail())
    const wrapper = await mountReady()
    const gate3Button = () =>
      wrapper.findAll('button').find((button) => button.text().includes('确认生效'))
    expect(gate3Button()?.attributes('disabled')).toBeDefined()

    // 保存后刷新：所有指标已 adoption，待审为 0
    const adopted: any = detail()
    adopted.current_revision.status = 'confirmed'  // 门禁 1 已确认过才能生效
    adopted.current_revision.metrics = adopted.current_revision.metrics.map((row: Record<string, unknown>) => ({
      ...row, review_status: 'adopted',
    }))
    reviewMetricsMock.mockResolvedValue(adopted)
    const saveButton = wrapper.findAll('button').find((button) => button.text().includes('保存核对结果'))
    await saveButton!.trigger('click')
    await flushPromises()
    expect(gate3Button()?.attributes('disabled')).toBeUndefined()

    confirmEffectiveMock.mockResolvedValue({
      ...adopted,
      report: { ...adopted.report, status: 'effective' },
      current_revision: { ...adopted.current_revision, status: 'effective' },
      revisions: [{ id: 'rev_1', rev_no: 1, status: 'effective', is_effective: true }],
    })
    await gate3Button()!.trigger('click')
    await flushPromises()
    expect(confirmEffectiveMock).toHaveBeenCalledWith('rep_1')

    generatePlanMock.mockResolvedValue({ id: 'pln_1' })
    const generateButton = wrapper.findAll('button').find((button) => button.text().includes('生成干预方案'))
    expect(generateButton).toBeTruthy()
    await generateButton!.trigger('click')
    await flushPromises()
    expect(generatePlanMock).toHaveBeenCalledWith('rev_1')
    expect(pushMock).toHaveBeenCalledWith('/plans/pln_1')
  })
})

describe('岗位显隐（T6）', () => {
  it('审核角色只读：看不到三门禁与生成方案，并给出提示', async () => {
    asRole('reviewer')
    const wrapper = await mountReady()
    const labels = wrapper.findAll('button').map((button) => button.text())

    expect(wrapper.text()).toContain('审核角色只读')
    expect(labels.some((text) => text.includes('确认基础信息'))).toBe(false)
    expect(labels.some((text) => text.includes('保存核对结果'))).toBe(false)
    expect(labels.some((text) => text.includes('确认生效'))).toBe(false)
    expect(labels.some((text) => text.includes('生成干预方案'))).toBe(false)
  })

  it('咨询师可以核对报告（门禁按钮可见）', async () => {
    asRole('consultant')
    const wrapper = await mountReady()
    const labels = wrapper.findAll('button').map((button) => button.text())

    expect(labels.some((text) => text.includes('确认基础信息'))).toBe(true)
    expect(labels.some((text) => text.includes('保存核对结果'))).toBe(true)
  })
})

describe('Celery 轮询（T3）', () => {
  afterEach(() => {
    vi.useRealTimers()
  })

  function detailWithJob(status: string) {
    const base = detail()
    return { ...base, job: { ...base.job, status } }
  }

  it('queued/running 每 2s 拉取，succeeded 后停止', async () => {
    vi.useFakeTimers()
    getReportMock
      .mockResolvedValueOnce(detailWithJob('queued'))
      .mockResolvedValueOnce(detailWithJob('running'))
      .mockResolvedValueOnce(detailWithJob('succeeded'))

    const wrapper = mount(ReportDetailPage)
    await flushPromises()

    expect(getReportMock).toHaveBeenCalledTimes(1)
    expect(wrapper.text()).toContain('解析排队中')

    await vi.advanceTimersByTimeAsync(2000)
    await flushPromises()
    expect(getReportMock).toHaveBeenCalledTimes(2)
    expect(wrapper.text()).toContain('解析执行中')

    await vi.advanceTimersByTimeAsync(2000)
    await flushPromises()
    expect(getReportMock).toHaveBeenCalledTimes(3)
    expect(wrapper.text()).toContain('解析完成')

    await vi.advanceTimersByTimeAsync(6000)
    expect(getReportMock).toHaveBeenCalledTimes(3)
    wrapper.unmount()
  })

  it('组件卸载后不再轮询', async () => {
    vi.useFakeTimers()
    getReportMock.mockResolvedValue(detailWithJob('queued'))

    const wrapper = mount(ReportDetailPage)
    await flushPromises()
    expect(getReportMock).toHaveBeenCalledTimes(1)

    wrapper.unmount()
    await vi.advanceTimersByTimeAsync(6000)

    expect(getReportMock).toHaveBeenCalledTimes(1)
  })

  it('失败报告的三级门禁按钮都禁用', async () => {
    const base = detail()
    getReportMock.mockResolvedValue({
      ...base,
      report: { ...base.report, status: 'failed', error_code: 'EXTRACTION_FAILED' },
      job: { ...base.job, status: 'failed', error_code: 'EXTRACTION_FAILED' },
      current_revision: { ...base.current_revision, status: 'draft' },
    })
    const wrapper = await mountReady()

    for (const label of ['确认基础信息', '保存核对结果', '确认生效']) {
      const button = wrapper.findAll('button').find((item) => item.text().includes(label))
      expect(button, label).toBeTruthy()
      expect(button!.attributes('disabled'), label).toBeDefined()
    }
    expect(wrapper.find('.metric-scroll').exists()).toBe(true)
  })

  it('解析进行中禁用人工门禁按钮', async () => {
    const base = detail()
    getReportMock.mockResolvedValue({ ...base, job: { ...base.job, status: 'queued' } })
    const wrapper = await mountReady()

    for (const label of ['确认基础信息', '保存核对结果', '确认生效']) {
      const button = wrapper.findAll('button').find((item) => item.text().includes(label))
      expect(button, label).toBeTruthy()
      expect(button!.attributes('disabled'), label).toBeDefined()
    }
  })

  it('静默轮询失败保留详情、显示提示并继续', async () => {
    vi.useFakeTimers()
    getReportMock
      .mockResolvedValueOnce(detailWithJob('queued'))
      .mockRejectedValueOnce(new Error('network down'))
      .mockResolvedValueOnce(detailWithJob('running'))

    const wrapper = mount(ReportDetailPage)
    await flushPromises()
    expect(wrapper.text()).toContain('原件')

    await vi.advanceTimersByTimeAsync(2000)
    await flushPromises()
    expect(wrapper.text()).toContain('自动刷新失败')
    expect(wrapper.text()).toContain('原件')

    await vi.advanceTimersByTimeAsync(2000)
    await flushPromises()
    expect(getReportMock).toHaveBeenCalledTimes(3)
    expect(wrapper.text()).toContain('解析执行中')
    expect(wrapper.text()).not.toContain('自动刷新失败')
    wrapper.unmount()
  })

  it('轮询请求未返回时卸载，返回后也不再排下一次', async () => {
    vi.useFakeTimers()
    let resolveSecond: ((value: ReturnType<typeof detail>) => void) | undefined
    getReportMock
      .mockResolvedValueOnce(detailWithJob('queued'))
      .mockImplementationOnce(() => new Promise((resolve) => {
        resolveSecond = resolve
      }))

    const wrapper = mount(ReportDetailPage)
    await flushPromises()
    await vi.advanceTimersByTimeAsync(2000)
    await flushPromises()
    expect(getReportMock).toHaveBeenCalledTimes(2)

    wrapper.unmount()
    resolveSecond?.(detailWithJob('succeeded'))
    await flushPromises()
    await vi.advanceTimersByTimeAsync(6000)

    expect(getReportMock).toHaveBeenCalledTimes(2)
  })
})
