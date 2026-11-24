import { describe, expect, it } from 'vitest'

import { ApiError } from '@/api/client'
import { isRateLimitedError } from '@/utils/errors'

describe('限流错误识别', () => {
  it('识别 ApiError 429 / RATE_LIMITED', () => {
    expect(isRateLimitedError(new ApiError(429, 'RATE_LIMITED', '太频繁'))).toBe(true)
    expect(isRateLimitedError(new ApiError(429, 'HTTP_429', '太频繁'))).toBe(true)
    expect(isRateLimitedError(new ApiError(404, 'NOT_FOUND', '不存在'))).toBe(false)
  })

  it('识别 PDF.js 的 429 文本', () => {
    expect(isRateLimitedError(new Error('Unexpected server response (429)'))).toBe(true)
    expect(isRateLimitedError(new Error('Too Many Requests'))).toBe(true)
    expect(isRateLimitedError(new Error('404 Not Found'))).toBe(false)
    expect(isRateLimitedError(new Error('bad xref 429 at offset 12'))).toBe(false)
  })

  it('识别非 Error 对象上的 status=429（pdf.js ResponseException 形态）', () => {
    expect(isRateLimitedError({ name: 'ResponseException', status: 429, message: 'x' })).toBe(true)
    expect(isRateLimitedError({ name: 'ResponseException', status: 404, message: 'x' })).toBe(false)
  })
})
