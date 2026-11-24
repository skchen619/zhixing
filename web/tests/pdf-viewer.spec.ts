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

interface FakePage {
  getViewport: (opts: { scale: number }) => { width: number; height: number; transform: number[] }
  render: ReturnType<typeof vi.fn>
  getTextContent: ReturnType<typeof vi.fn>
}

const createdPages: FakePage[] = []

function fakePage(pageNo: number, withText: boolean): FakePage {
  const page = {
    getViewport: ({ scale }: { scale: number }) => ({
      width: 600 * scale,
      height: 800 * scale,
      transform: [scale, 0, 0, -scale, 0, 800 * scale],
    }),
    render: vi.fn().mockResolvedValue(undefined),
    getTextContent: vi.fn().mockResolvedValue({ items: withText && pageNo === 1 ? TEXT_ITEMS : [] }),
  }
  createdPages.push(page)
  return page
}

function fakeDoc() {
  return {
    numPages: 3,
    getPage: vi.fn((pageNo: number) => Promise.resolve(fakePage(pageNo, true))),
  }
}

beforeEach(() => {
  createdPages.length = 0
  // jsdom 没有 canvas 2d context；stub 一个，让组件真的走到 page.render（否则绘图被静默跳过）
  HTMLCanvasElement.prototype.getContext = vi.fn(() => ({ setTransform: vi.fn() })) as never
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
    expect(getDocumentMock).toHaveBeenCalledWith({
      url: '/api/v1/intake/reports/rep_1/original',
      httpHeaders: {},
    })
    expect(wrapper.text()).toContain('/ 3')
    expect(wrapper.find('canvas').exists()).toBe(true)
    expect(createdPages[0].render).toHaveBeenCalledTimes(1)
  })

  it('原件请求带演示身份头（审计 actor 与跨机构校验都依赖它）', async () => {
    window.localStorage.setItem('zhixing.demo_email', 'reviewer@example.com')
    await mountReady()

    expect(getDocumentMock).toHaveBeenCalledWith({
      url: '/api/v1/intake/reports/rep_1/original',
      httpHeaders: { 'X-User-Email': 'reviewer@example.com' },
    })
    window.localStorage.clear()
  })

  it('跨域 fileUrl 不带演示身份头（避免把身份发往第三方）', async () => {
    window.localStorage.setItem('zhixing.demo_email', 'reviewer@example.com')
    const wrapper = mount(PdfViewer, {
      props: { fileUrl: 'https://cdn.example.com/report.pdf' },
    })
    await flushPromises()

    expect(getDocumentMock).toHaveBeenCalledWith({
      url: 'https://cdn.example.com/report.pdf',
      httpHeaders: {},
    })
    window.localStorage.clear()
    wrapper.unmount()
  })

  it('连点两个跳页不会在同一个 canvas 上并发渲染（后一个生效）', async () => {
    const wrapper = await mountReady()
    const vm = wrapper.vm as unknown as { goToPage: (n: number, q?: string) => Promise<void>; currentPage: number }

    const first = vm.goToPage(2)
    const second = vm.goToPage(3)
    await Promise.all([first, second])
    await flushPromises()

    expect(vm.currentPage).toBe(3)
    expect(wrapper.text()).not.toContain('原件加载失败')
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


  it('文档还没加载完就点「第 N 页」：跳页请求不能丢', async () => {
    let resolveDoc: (value: unknown) => void = () => undefined
    getDocumentMock.mockReturnValueOnce({
      promise: new Promise((resolve) => {
        resolveDoc = resolve
      }),
    })
    const wrapper = mount(PdfViewer, { props: { fileUrl: '/api/v1/intake/reports/rep_1/original' } })
    const vm = wrapper.vm as unknown as { goToPage: (n: number, q?: string) => Promise<void> }
    const doc = fakeDoc()

    const pending = vm.goToPage(2, '空腹血糖')
    resolveDoc(doc)
    await pending
    await flushPromises()

    expect(doc.getPage).toHaveBeenCalledWith(2)
  })

  it('组件卸载时销毁 pdf 文档（释放 worker/内存）', async () => {
    const doc = fakeDoc()
    ;(doc as unknown as { destroy: () => Promise<void> }).destroy = vi.fn().mockResolvedValue(undefined)
    getDocumentMock.mockReturnValueOnce({ promise: Promise.resolve(doc) })
    const wrapper = mount(PdfViewer, { props: { fileUrl: '/api/v1/intake/reports/rep_1/original' } })
    await flushPromises()

    wrapper.unmount()
    expect((doc as unknown as { destroy: () => Promise<void> }).destroy).toHaveBeenCalled()
  })


  it('加载未完成就卸载：迟到的文档也会被销毁（不留 worker）', async () => {
    let resolveDoc: (value: unknown) => void = () => undefined
    const doc = fakeDoc()
    ;(doc as unknown as { destroy: () => Promise<void> }).destroy = vi.fn().mockResolvedValue(undefined)
    getDocumentMock.mockReturnValueOnce({
      promise: new Promise((resolve) => {
        resolveDoc = resolve
      }),
    })
    const wrapper = mount(PdfViewer, { props: { fileUrl: '/api/v1/intake/reports/rep_1/original' } })

    wrapper.unmount()
    resolveDoc(doc)
    await flushPromises()

    expect((doc as unknown as { destroy: () => Promise<void> }).destroy).toHaveBeenCalled()
  })

  it('加载失败后点重试，成功后真的把第 1 页画出来', async () => {
    getDocumentMock.mockReturnValueOnce({ promise: Promise.reject(new Error('404')) })
    const wrapper = await mountReady()
    expect(wrapper.text()).toContain('原件加载失败')

    getDocumentMock.mockReturnValueOnce({ promise: Promise.resolve(fakeDoc()) })
    const retry = wrapper.findAll('button').find((item) => item.text().includes('重试'))
    await retry!.trigger('click')
    await flushPromises()

    expect(wrapper.text()).not.toContain('原件加载失败')
    expect(createdPages.some((page) => page.render.mock.calls.length > 0)).toBe(true)
  })
  it('缩放后保留当前页的引文高亮', async () => {
    const wrapper = await mountReady()
    const vm = wrapper.vm as unknown as { goToPage: (n: number, q?: string) => Promise<void> }
    await vm.goToPage(1, '空腹血糖 7.32')
    await flushPromises()
    expect(wrapper.findAll('.pdf-hit').length).toBeGreaterThan(0)

    const plus = wrapper.findAll('button').find((item) => item.text().includes('＋'))
    await plus!.trigger('click')
    await flushPromises()
    expect(wrapper.findAll('.pdf-hit').length).toBeGreaterThan(0)
  })
  it('原件加载失败显示错误与重试按钮', async () => {
    getDocumentMock.mockReturnValueOnce({ promise: Promise.reject(new Error('404 Not Found')) })
    const wrapper = await mountReady()

    expect(wrapper.text()).toContain('原件加载失败')
    expect(wrapper.text()).toContain('404')
    const retry = wrapper.findAll('button').find((item) => item.text().includes('重试'))
    expect(retry).toBeTruthy()
  })

  it('429 限流显示中文提示并保留重试', async () => {
    getDocumentMock.mockReturnValueOnce({
      promise: Promise.reject(new Error('Unexpected server response (429)')),
    })
    const wrapper = await mountReady()

    expect(wrapper.text()).toContain('请求太频繁')
    const retry = wrapper.findAll('button').find((item) => item.text().includes('重试'))
    expect(retry).toBeTruthy()
  })
})
