import { describe, expect, it } from 'vitest'

import { can } from '@/utils/permissions'

describe('前端岗位矩阵', () => {
  it('身份未加载（role 为空）时一律拒绝，避免闪出无权按钮', () => {
    expect(can(null, 'report.upload')).toBe(false)
    expect(can(null, 'plan.approve')).toBe(false)
    expect(can(undefined, 'guideline.ingest')).toBe(false)
  })

  it('审核只能签发/退回，咨询师不能签发', () => {
    expect(can('reviewer', 'plan.approve')).toBe(true)
    expect(can('reviewer', 'plan.reject')).toBe(true)
    expect(can('reviewer', 'report.upload')).toBe(false)
    expect(can('consultant', 'plan.approve')).toBe(false)
    expect(can('consultant', 'report.gate1')).toBe(true)
    expect(can('admin', 'guideline.ingest')).toBe(true)
  })
})
