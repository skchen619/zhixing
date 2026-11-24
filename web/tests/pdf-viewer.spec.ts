import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const getDocumentMock = vi.fn()

vi.mock('pdfjs-dist', () => ({
  getDocument: (...args: unknown[]) => getDocumentMock(...args),
  GlobalWorkerOptions: { workerSrc: '' },
}))

import PdfViewer from '@/components/PdfViewer.vue'

const TEXT_ITEMS = [
  { str: '01.空腹血糖', transform: [1, 0, 0, 1, 50, 700], width: 90, height: 10 },
  { str: '7.32 mmol/L', transform: [1, 0, 0, 1, 150, 700], width: 80, height: 10 },
]

function fakePage(pageNo: number, withText: boolean) {
  return {
    getViewport: ({ scale }: { scale: number }) => ({
      width: 600 * scale,
      height: 800 * scale,
      transform: [scale, 0, 0, -scale, 0, 800 * scale],
    }),
    render: vi.fn().mockResolvedValue(undefined),
    getTextContent: vi.fn().mockResolvedValue({ items: withText && pageNo === 1 ? TEXT_ITEMS : [] }),
  }
}

function fakeDoc() {
  return {
    numPages: 3,
    getPage: vi.fn((pageNo: number) => Promise.resolve(fakePage(pageNo, true))),
  }
}

beforeEach(() => {
  getDocumentMock.mockReset()
  getDocumentMock.mockReturnValue({ promise: Promise.resolve(fakeDoc()) })
})

async function mountReady() {
  const wrapper = mount(PdfViewer, { props: { fileUrl: '/api/v1/intake/reports/rep_1/original' } })
  await flushPromises()
  return wrapper
}

describe('PdfViewer', () => {
  it('加载原件并渲染第 1 页，显示总页数', async () => {
    const wrapper = await mountReady()
    expect(getDocumentMock).toHaveBeenCalledWith({ url: '/api/v1/intake/reports/rep_1/original' })
    expect(wrapper.text()).toContain('/ 3')
    expect(wrapper.find('canvas').exists()).toBe(true)
  })

  it('翻页与页码输入', async () => {
    const wrapper = await mountReady()
    const vm = wrapper.vm as unknown as { currentPage: number }

    const next = wrapper.findAll('button').find((item) => item.text().includes('下一页'))
    await next!.trigger('click')
    await flushPromises()
    expect(vm.currentPage).toBe(2)

    await wrapper.find('input[data-role="page-input"]').setValue('3')
    await wrapper.find('input[data-role="page-input"]').trigger('change')
    await flushPromises()
    expect(vm.currentPage).toBe(3)
  })

  it('goToPage(1, 引文) 命中文本层，不显示无法定位提示', async () => {
    const wrapper = await mountReady()
    const vm = wrapper.vm as unknown as { goToPage: (n: number, q?: string) => Promise<void> }

    await vm.goToPage(1, '空腹血糖 7.32')
    await flushPromises()

    expect(wrapper.findAll('.pdf-hit').length).toBeGreaterThan(0)
    expect(wrapper.text()).not.toContain('无法精确定位')
  })

  it('扫描件/找不到引文时明确提示整页比对', async () => {
    const wrapper = await mountReady()
    const vm = wrapper.vm as unknown as { goToPage: (n: number, q?: string) => Promise<void> }

    await vm.goToPage(2, '空腹血糖 7.32')
    await flushPromises()

    expect(wrapper.text()).toContain('无法精确定位')
    expect(wrapper.findAll('.pdf-hit').length).toBe(0)
  })

  it('原件加载失败显示错误与重试按钮', async () => {
    getDocumentMock.mockReturnValueOnce({ promise: Promise.reject(new Error('404 Not Found')) })
    const wrapper = await mountReady()

    expect(wrapper.text()).toContain('原件加载失败')
    expect(wrapper.text()).toContain('404')
    const retry = wrapper.findAll('button').find((item) => item.text().includes('重试'))
    expect(retry).toBeTruthy()
  })
})
