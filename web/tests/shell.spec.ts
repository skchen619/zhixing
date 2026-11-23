import { describe, expect, it } from 'vitest'

import { NAV_ITEMS, isNavActive } from '../src/layouts/nav'
import {
  claimStatusText,
  errorHint,
  formatCny,
  formatDate,
  formatDateTime,
  formatPercent,
  planStatusText,
  reportStatusText,
} from '../src/utils/format'

describe('导航', () => {
  it('5 个导航项路径唯一且都以 / 开头', () => {
    expect(NAV_ITEMS).toHaveLength(5)
    const paths = NAV_ITEMS.map((item) => item.path)
    expect(new Set(paths).size).toBe(paths.length)
    paths.forEach((path) => expect(path.startsWith('/')).toBe(true))
  })

  it('详情页命中父级导航，首页只精确命中', () => {
    expect(isNavActive('/reports', '/reports/rep_1')).toBe(true)
    expect(isNavActive('/plans', '/plans/pln_1')).toBe(true)
    expect(isNavActive('/', '/')).toBe(true)
    expect(isNavActive('/', '/reports')).toBe(false)
    expect(isNavActive('/reports', '/reporters')).toBe(false)
  })
})

describe('格式化', () => {
  it('金额固定四位、非法值兜底', () => {
    expect(formatCny(0.0036)).toBe('¥0.0036')
    expect(formatCny(null)).toBe('¥0.0000')
    expect(formatCny(Number.NaN)).toBe('¥0.00')
  })

  it('日期/时间截断', () => {
    expect(formatDate('2026-09-07')).toBe('2026-09-07')
    expect(formatDate(null)).toBe('—')
    expect(formatDateTime('2026-09-07T12:30:45')).toBe('2026-09-07 12:30')
  })

  it('比例转百分比', () => {
    expect(formatPercent(0.85)).toBe('85.0%')
    expect(formatPercent(0)).toBe('0.0%')
  })

  it('状态文案与错误码建议', () => {
    expect(reportStatusText('failed')).toBe('解析失败')
    expect(planStatusText('approved')).toBe('已签发')
    expect(claimStatusText('needs_human')).toBe('待补依据')
    expect(errorHint('OCR_UNAVAILABLE')).toContain('DASHSCOPE_API_KEY')
    expect(errorHint(null)).toBe('')
  })
})
