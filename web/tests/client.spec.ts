import { afterEach, describe, expect, it, vi } from 'vitest'

import { ApiError, api } from '../src/api/client'
import { intakeApi, planApi } from '../src/api/endpoints'

function mockFetchOnce(response: Partial<Response> & { textBody?: string }) {
  const fetchMock = vi.fn().mockResolvedValue({
    ok: response.ok ?? true,
    status: response.status ?? 200,
    text: async () => response.textBody ?? '',
  })
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

afterEach(() => {
  vi.unstubAllGlobals()
  window.localStorage.clear()
})

describe('api client', () => {
  it('GET 成功时返回解析后的 JSON', async () => {
    mockFetchOnce({ ok: true, textBody: JSON.stringify({ items: [1], total: 1 }) })
    const data = await api.get<{ items: number[]; total: number }>('/api/v1/x')
    expect(data).toEqual({ items: [1], total: 1 })
  })

  it('后端业务错误转成 ApiError，保留 code 与 message', async () => {
    mockFetchOnce({
      ok: false,
      status: 400,
      textBody: JSON.stringify({ detail: { code: 'INVALID_STATE', message: '还有 3 项指标未核对', detail: {} } }),
    })
    const error = await api.post('/api/v1/x', {}).catch((exc: unknown) => exc)
    expect(error).toBeInstanceOf(ApiError)
    expect((error as ApiError).status).toBe(400)
    expect((error as ApiError).code).toBe('INVALID_STATE')
    expect((error as ApiError).message).toContain('未核对')
  })

  it('非 JSON 错误响应也能给出可读错误（不吞成 undefined）', async () => {
    mockFetchOnce({ ok: false, status: 502, textBody: '<html>Bad Gateway</html>' })
    const error = await api.get('/api/v1/x').catch((exc: unknown) => exc)
    expect(error).toBeInstanceOf(ApiError)
    expect((error as ApiError).code).toBe('HTTP_502')
  })

  it('上传用 FormData，且不手写 Content-Type（交给浏览器带 boundary）', async () => {
    const fetchMock = mockFetchOnce({ ok: true, textBody: JSON.stringify({ report_id: 'rep_1', created: true }) })
    const file = new File([new Uint8Array([1, 2, 3])], 'report.pdf', { type: 'application/pdf' })
    await intakeApi.uploadReport(file, { source_system: 'upload' })

    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit]
    expect(url).toBe('/api/v1/intake/reports')
    expect(init.method).toBe('POST')
    expect(init.body).toBeInstanceOf(FormData)
    expect((init.headers as Record<string, string> | undefined)?.['Content-Type']).toBeUndefined()
  })

  it('localStorage 有演示身份时，所有请求都带 X-User-Email', async () => {
    window.localStorage.setItem('zhixing.demo_email', 'reviewer@example.com')
    const fetchMock = mockFetchOnce({ ok: true, textBody: JSON.stringify({ items: [], total: 0 }) })

    await api.get('/api/v1/x')

    const [, init] = fetchMock.mock.calls[0] as [string, RequestInit]
    expect((init.headers as Record<string, string>)['X-User-Email']).toBe('reviewer@example.com')
  })

  it('没有本地身份时不带 X-User-Email（走后端默认演示账号）', async () => {
    const fetchMock = mockFetchOnce({ ok: true, textBody: JSON.stringify({ items: [], total: 0 }) })

    await api.get('/api/v1/x')

    const [, init] = fetchMock.mock.calls[0] as [string, RequestInit]
    expect((init.headers as Record<string, string>)['X-User-Email']).toBeUndefined()
  })
})

describe('endpoint 封装', () => {
  it('报告列表会拼 status/limit 查询参数', async () => {
    const fetchMock = mockFetchOnce({ ok: true, textBody: JSON.stringify({ items: [], total: 0 }) })
    await intakeApi.listReports({ status: 'failed', limit: 20 })
    const [url] = fetchMock.mock.calls[0] as [string]
    expect(url).toContain('/api/v1/intake/reports?')
    expect(url).toContain('status=failed')
    expect(url).toContain('limit=20')
  })

  it('answerability 的 query 做了 URL 编码', async () => {
    const fetchMock = mockFetchOnce({ ok: true, textBody: JSON.stringify({ allowed: false }) })
    await planApi.answerability('给我开一份降糖药处方')
    const [url] = fetchMock.mock.calls[0] as [string]
    expect(url).toContain(encodeURIComponent('给我开一份降糖药处方'))
  })
})
