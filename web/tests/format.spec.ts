import { afterEach, describe, expect, it, vi } from 'vitest'

import { todayIso } from '@/utils/format'

afterEach(() => {
  vi.useRealTimers()
})

describe('todayIso', () => {
  it('返回本地日期而不是 UTC 日期（东八区 0-8 点不能退一天）', () => {
    vi.useFakeTimers()
    // 这个瞬间在 UTC 是 11-23 16:30，在东八区已经是 11-24 00:30
    const instant = new Date('2026-11-23T16:30:00Z')
    vi.setSystemTime(instant)

    // 用另一种独立实现（本地日期渲染）作为期望值，测试本身不依赖运行时区
    const localDate = instant.toLocaleDateString('sv-SE')
    expect(todayIso()).toBe(localDate)
  })
})
