/** 后端端点的类型化封装：页面只调这里，不直接拼 URL。 */
import { api } from './client'
import type {
  CheckinsResponse,
  ReviewDiff,
  ReviewTrend,
  AnswerabilityResult,
  DashboardOverview,
  GuidelineRow,
  ListResponse,
  PlanDetail,
  PlanListItem,
  ReportDetail,
  ReportListItem,
  SearchResult,
} from './types'

export const intakeApi = {
  listReports(params: { status?: string; limit?: number } = {}): Promise<ListResponse<ReportListItem>> {
    const query = new URLSearchParams()
    if (params.status) query.set('status', params.status)
    if (params.limit) query.set('limit', String(params.limit))
    const suffix = query.toString() ? `?${query}` : ''
    return api.get(`/api/v1/intake/reports${suffix}`)
  },
  getReport(id: string): Promise<ReportDetail> {
    return api.get(`/api/v1/intake/reports/${id}`)
  },
  uploadReport(file: File, fields: { report_date?: string; source_system?: string } = {}) {
    return api.upload<{ report_id: string; status: string; created: boolean }>(
      '/api/v1/intake/reports', file, fields,
    )
  },
  confirmBasic(id: string, payload: { name: string; gender: string; birth_date?: string; report_date?: string }) {
    return api.post<ReportDetail>(`/api/v1/intake/reports/${id}/confirm-basic`, payload)
  },
  reviewMetrics(id: string, items: { metric_code: string; action: string; value_num?: number | null; row_version?: number }[]) {
    return api.put<ReportDetail>(`/api/v1/intake/reports/${id}/metrics`, { items })
  },
  confirmEffective(id: string) {
    return api.post<ReportDetail>(`/api/v1/intake/reports/${id}/confirm-effective`)
  },
  reparse(id: string) {
    return api.post<ReportDetail>(`/api/v1/intake/reports/${id}/reparse`)
  },
  deleteReport(id: string): Promise<{ deleted: boolean; report_id: string }> {
    return api.delete(`/api/v1/intake/reports/${id}`)
  },
}

export const planApi = {
  list(): Promise<ListResponse<PlanListItem>> {
    return api.get('/api/v1/plans')
  },
  get(id: string): Promise<PlanDetail> {
    return api.get(`/api/v1/plans/${id}`)
  },
  generate(revisionId: string, startDate?: string) {
    return api.post<PlanDetail>('/api/v1/plans/generate', { revision_id: revisionId, start_date: startDate ?? null })
  },
  approve(id: string, note: string) {
    return api.post<PlanDetail>(`/api/v1/plans/${id}/approve`, { note })
  },
  reject(id: string, reason: string) {
    return api.post<PlanDetail>(`/api/v1/plans/${id}/reject`, { reason })
  },
  answerability(query: string): Promise<AnswerabilityResult> {
    const params = new URLSearchParams({ query })
    return api.get(`/api/v1/plans/answerability?${params}`)
  },
  listCheckins(planId: string): Promise<CheckinsResponse> {
    return api.get(`/api/v1/plans/${planId}/checkins`)
  },
  upsertCheckin(
    planId: string,
    taskId: string,
    payload: { checkin_date: string; status: 'done' | 'skipped'; note?: string | null },
  ) {
    return api.post(`/api/v1/plans/${planId}/tasks/${taskId}/checkins`, payload)
  },
}

export const kbApi = {
  listGuidelines(): Promise<GuidelineRow[]> {
    return api.get('/api/v1/kb/guidelines')
  },
  search(query: string, topK?: number): Promise<SearchResult> {
    return api.post<SearchResult>('/api/v1/kb/search', { query, top_k: topK ?? null })
  },
  ingestGuideline(payload: { title: string; version: string; text: string; publisher?: string }): Promise<{ id: string; chunk_count: number }> {
    return api.post<{ id: string; chunk_count: number }>('/api/v1/kb/guidelines', payload)
  },
}

export const dashboardApi = {
  overview(): Promise<DashboardOverview> {
    return api.get('/api/v1/dashboard/overview')
  },
}

export const reviewApi = {
  metricTrend(customerId: string, codes?: string[]): Promise<ReviewTrend> {
    const params = new URLSearchParams()
    if (codes && codes.length) params.set('codes', codes.join(','))
    const suffix = params.toString() ? `?${params}` : ''
    return api.get(`/api/v1/customers/${customerId}/metric-trend${suffix}`)
  },
  diff(customerId: string): Promise<ReviewDiff> {
    return api.get(`/api/v1/customers/${customerId}/review-diff`)
  },
}
