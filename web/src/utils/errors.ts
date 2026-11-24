/** 前端错误识别：限流（429）给单独可读文案，别把 PDF.js 的原始英文抛给用户。 */
import { ApiError } from '@/api/client'

/** 只认结构化信号，避免普通错误文本里的数字 429（如坏 PDF 的对象号）被误判成限流。 */
export function isRateLimitedError(exc: unknown): boolean {
  if (exc instanceof ApiError) {
    return exc.status === 429 || exc.code === 'RATE_LIMITED'
  }
  if (exc !== null && typeof exc === 'object') {
    const status = (exc as { status?: unknown }).status
    if (status === 429) return true
  }
  const text = exc instanceof Error ? exc.message : String(exc)
  return /Unexpected server response \(429\)/i.test(text) || /too many requests/i.test(text)
}
