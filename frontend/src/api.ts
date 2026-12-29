// Copyright (C) 2026 Rohan Vitthal Kadam
// SPDX-License-Identifier: AGPL-3.0-only

import type {
  ActiveSessionsPayload,
  ActivityPayload,
  AlertsPayload,
  AssistantChatResponse,
  BudgetAlertPref,
  BudgetSummary,
  CanonicalReport,
  CategoryItem,
  CategorySuggestion,
  DailySpendingPayload,
  DashboardPayload,
  MerchantRankingsPayload,
  MonthComparison,
  MonthlyReport,
  OverviewMetrics,
  PaginatedTransactions,
  ProposedAction,
  ReceiptDraft,
  ReceiptDuplicateInfo,
  RecurringPayload,
  UnusualPayload,
  UserProfile,
} from './types'

let csrfToken: string | null = null

export function setCsrfToken(token: string | null): void {
  csrfToken = token
}

export class ApiError extends Error {
  status: number
  constructor(status: number, message: string) {
    super(message)
    this.status = status
  }
}

export function formatApiErrorMessage(raw: string, status: number): string {
  const s = (raw || '').trim()
  if (!s) return `Request failed (${status}).`
  const low = s.toLowerCase()
  if (low.includes('amount_inr') || low.includes('limit_inr') || low.includes('monetary amount')) {
    if (low.includes('negative') || low.includes('zero') || low.includes('greater than zero') || low.includes('positive')) {
      return 'Enter a valid positive amount.'
    }
    if (low.includes('decimal') || low.includes('precision') || low.includes('paise')) {
      return 'Enter an amount with at most 2 decimal places.'
    }
    return 'Enter a valid amount in INR (for example, 450.50).'
  }
  if (low.includes('invalid month')) return 'Select a valid month.'
  if (low.includes('invalid iso date') || low.includes('invalid date')) return 'Enter a valid date.'
  if (low.includes('end_date cannot be earlier')) return 'End date cannot be earlier than start date.'
  if (low.includes('category_slug')) return 'Choose a valid category.'
  if (low.includes('expected_version') || low.includes('stale')) {
    return 'This item changed since you opened it. Please refresh and try again.'
  }
  return s
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers)
  if (!headers.has('Content-Type') && init.body) {
    headers.set('Content-Type', 'application/json')
  }
  const method = (init.method || 'GET').toUpperCase()
  if (method !== 'GET' && method !== 'HEAD' && csrfToken) {
    headers.set('X-CSRF-Token', csrfToken)
  }

  const res = await fetch(path, {
    ...init,
    headers,
    credentials: 'include',
  })

  let body: unknown = null
  const text = await res.text()
  if (text) {
    try {
      body = JSON.parse(text)
    } catch {
      body = { detail: text }
    }
  }

  if (!res.ok) {
    const rawDetail =
      body && typeof body === 'object' && 'detail' in body
        ? String((body as { detail: unknown }).detail)
        : `Request failed (${res.status})`
    throw new ApiError(res.status, formatApiErrorMessage(rawDetail, res.status))
  }

  return body as T
}

export interface AuthResponse {
  user: UserProfile
  csrf_token: string
}

export const api = {
  async session(): Promise<{ authenticated: boolean; user: UserProfile | null; csrf_token: string | null }> {
    const data = await request<{ authenticated: boolean; user: UserProfile | null; csrf_token: string | null }>(
      '/api/auth/session'
    )
    setCsrfToken(data.csrf_token)
    return data
  },

  async me(): Promise<AuthResponse> {
    const data = await request<AuthResponse>('/api/auth/me')
    setCsrfToken(data.csrf_token)
    return data
  },

  async login(email: string, password: string): Promise<AuthResponse> {
    const data = await request<AuthResponse>('/api/auth/login', {
      method: 'POST',
      body: JSON.stringify({ email, password }),
    })
    setCsrfToken(data.csrf_token)
    return data
  },

  async register(email: string, full_name: string, password: string): Promise<AuthResponse> {
    const data = await request<AuthResponse>('/api/auth/register', {
      method: 'POST',
      body: JSON.stringify({ email, full_name, password }),
    })
    setCsrfToken(data.csrf_token)
    return data
  },

  async logout(): Promise<void> {
    await request('/api/auth/logout', { method: 'POST' })
    setCsrfToken(null)
  },

  getCategories(): Promise<{ categories: CategoryItem[] }> {
    return request('/api/categories')
  },

  getDashboard(month?: string): Promise<DashboardPayload> {
    const q = month ? `?month=${encodeURIComponent(month)}` : ''
    return request(`/api/dashboard${q}`)
  },

  getTransactions(
    params: Record<string, string | number | string[] | undefined>
  ): Promise<PaginatedTransactions> {
    const qs = new URLSearchParams()
    Object.entries(params).forEach(([k, v]) => {
      if (v === undefined || v === '') return
      if (Array.isArray(v)) {
        v.forEach((item) => {
          if (item !== '') qs.append(k, item)
        })
      } else {
        qs.set(k, String(v))
      }
    })
    return request(`/api/transactions?${qs.toString()}`)
  },

  proposeAddTransaction(payload: {
    tx_type: 'income' | 'expense' | 'refund'
    amount_inr: string
    category_slug: string
    occurred_on: string
    merchant: string
    description: string
  }): Promise<{ approval: ProposedAction }> {
    return request('/api/transactions/propose', {
      method: 'POST',
      body: JSON.stringify(payload),
    })
  },

  proposeUpdateTransaction(
    txId: string,
    payload: {
      expected_version: number
      tx_type?: 'income' | 'expense' | 'refund'
      amount_inr?: string
      category_slug?: string
      occurred_on?: string
      merchant?: string
      description?: string
    }
  ): Promise<{ approval: ProposedAction }> {
    return request(`/api/transactions/${txId}/propose-update`, {
      method: 'POST',
      body: JSON.stringify(payload),
    })
  },

  proposeDeleteTransaction(
    txId: string,
    expected_version: number
  ): Promise<{ approval: ProposedAction }> {
    return request(`/api/transactions/${txId}/propose-delete`, {
      method: 'POST',
      body: JSON.stringify({ expected_version }),
    })
  },

  getBudgets(month?: string): Promise<BudgetSummary> {
    const q = month ? `?month=${encodeURIComponent(month)}` : ''
    return request(`/api/budgets${q}`)
  },

  proposeCreateBudget(payload: {
    category_slug: string
    limit_inr: string
    month: string
    notes: string
  }): Promise<{ approval: ProposedAction }> {
    return request('/api/budgets/propose', {
      method: 'POST',
      body: JSON.stringify(payload),
    })
  },

  proposeUpdateBudget(
    budgetId: string,
    payload: { expected_version: number; limit_inr?: string; notes?: string }
  ): Promise<{ approval: ProposedAction }> {
    return request(`/api/budgets/${budgetId}/propose-update`, {
      method: 'POST',
      body: JSON.stringify(payload),
    })
  },

  confirmApproval(
    approvalId: string,
    idempotencyKey?: string
  ): Promise<{ approval: ProposedAction; execution_result: Record<string, unknown>; idempotency_key: string }> {
    return request(`/api/approvals/${approvalId}/confirm`, {
      method: 'POST',
      body: JSON.stringify({ idempotency_key: idempotencyKey || null }),
    })
  },

  cancelApproval(approvalId: string): Promise<{ approval: ProposedAction }> {
    return request(`/api/approvals/${approvalId}/cancel`, {
      method: 'POST',
    })
  },

  chatAssistant(message: string): Promise<AssistantChatResponse> {
    return request('/api/assistant/chat', {
      method: 'POST',
      body: JSON.stringify({ message }),
    })
  },

  getMonthlyReport(month?: string): Promise<MonthlyReport> {
    const q = month ? `?month=${encodeURIComponent(month)}` : ''
    return request(`/api/analytics/report${q}`)
  },

  compareMonths(month_a: string, month_b: string): Promise<MonthComparison> {
    return request(
      `/api/analytics/compare?month_a=${encodeURIComponent(month_a)}&month_b=${encodeURIComponent(month_b)}`
    )
  },

  getCapabilities(): Promise<Record<string, unknown>> {
    return request('/api/assistant/capabilities')
  },

  async uploadReceipt(file: File): Promise<{
    draft: ReceiptDraft
    duplicates: ReceiptDuplicateInfo
    ocr_metrics: { file_kind: string; page_count: number; rotation_applied_deg: number; init_ms: number; processing_ms: number }
  }> {
    const fd = new FormData()
    fd.append('file', file)
    const headers = new Headers()
    if (csrfToken) headers.set('X-CSRF-Token', csrfToken)
    const res = await fetch('/api/receipts/upload', {
      method: 'POST',
      headers,
      body: fd,
      credentials: 'include',
    })
    const body = await res.json().catch(() => ({}))
    if (!res.ok) {
      throw new ApiError(res.status, (body as { detail?: string }).detail || `Upload failed (${res.status})`)
    }
    return body as {
      draft: ReceiptDraft
      duplicates: ReceiptDuplicateInfo
      ocr_metrics: { file_kind: string; page_count: number; rotation_applied_deg: number; init_ms: number; processing_ms: number }
    }
  },

  getReceiptDrafts(status?: string): Promise<{ drafts: ReceiptDraft[]; count: number }> {
    const q = status ? `?status=${encodeURIComponent(status)}` : ''
    return request(`/api/receipts/drafts${q}`)
  },

  getReceiptDraft(draftId: string): Promise<{ draft: ReceiptDraft; duplicates: ReceiptDuplicateInfo }> {
    return request(`/api/receipts/drafts/${encodeURIComponent(draftId)}`)
  },

  updateReceiptDraft(
    draftId: string,
    payload: {
      expected_version: number
      merchant?: string
      occurred_on?: string
      amount_inr?: string
      currency?: string
      invoice_id?: string
      category_slug?: string
    }
  ): Promise<{ draft: ReceiptDraft; duplicates: ReceiptDuplicateInfo }> {
    return request(`/api/receipts/drafts/${encodeURIComponent(draftId)}`, {
      method: 'POST',
      body: JSON.stringify(payload),
    })
  },

  cancelReceiptDraft(draftId: string): Promise<{ status: string; draft_id: string }> {
    return request(`/api/receipts/drafts/${encodeURIComponent(draftId)}/cancel`, { method: 'POST' })
  },

  proposeReceiptTransaction(
    draftId: string,
    payload: {
      expected_version: number
      amount_inr: string
      category_slug: string
      occurred_on: string
      merchant: string
      description: string
      invoice_id: string
      remember_merchant_preference: boolean
    }
  ): Promise<{ proposal: ProposedAction; duplicates: ReceiptDuplicateInfo }> {
    return request(`/api/receipts/drafts/${encodeURIComponent(draftId)}/propose`, {
      method: 'POST',
      body: JSON.stringify(payload),
    })
  },

  suggestCategory(payload: { merchant: string; description?: string; explicit_category?: string }): Promise<CategorySuggestion> {
    return request('/api/categories/suggest', {
      method: 'POST',
      body: JSON.stringify(payload),
    })
  },

  saveMerchantPreference(merchant: string, category_slug: string): Promise<Record<string, unknown>> {
    return request('/api/preferences/merchants', {
      method: 'POST',
      body: JSON.stringify({ merchant, category_slug }),
    })
  },

  getRecurring(lookbackDays = 365): Promise<RecurringPayload> {
    return request(`/api/analytics/recurring?lookback_days=${lookbackDays}`)
  },

  submitRecurringFeedback(payload: {
    candidate_key: string
    normalized_merchant: string
    frequency: string
    status: 'confirmed' | 'dismissed' | 'corrected'
    notes?: string
  }): Promise<Record<string, unknown>> {
    return request('/api/analytics/recurring/feedback', {
      method: 'POST',
      body: JSON.stringify(payload),
    })
  },

  getUnusual(month?: string): Promise<UnusualPayload> {
    const q = month ? `?month=${encodeURIComponent(month)}` : ''
    return request(`/api/analytics/unusual${q}`)
  },

  acknowledgeUnusual(payload: {
    finding_key: string
    finding_type: 'large_expense' | 'category_spike' | 'recurring_price_change' | 'potential_duplicate'
    status: 'acknowledged' | 'dismissed'
  }): Promise<Record<string, unknown>> {
    return request('/api/analytics/unusual/acknowledge', {
      method: 'POST',
      body: JSON.stringify(payload),
    })
  },

  getAlerts(params?: { month?: string; unread_only?: boolean; include_resolved?: boolean }): Promise<AlertsPayload> {
    const qs = new URLSearchParams()
    if (params?.month) qs.set('month', params.month)
    if (params?.unread_only) qs.set('unread_only', 'true')
    if (params?.include_resolved) qs.set('include_resolved', 'true')
    const q = qs.toString() ? `?${qs.toString()}` : ''
    return request(`/api/alerts${q}`)
  },

  getAlertPreferences(): Promise<{ global: BudgetAlertPref; category_overrides: BudgetAlertPref[] }> {
    return request('/api/alerts/preferences')
  },

  updateAlertPreferences(payload: {
    warning_threshold_pct: number
    limit_threshold_pct: number
    overrun_enabled: boolean
    enabled: boolean
    category_slug?: string
  }): Promise<Record<string, unknown>> {
    return request('/api/alerts/preferences', {
      method: 'POST',
      body: JSON.stringify(payload),
    })
  },

  acknowledgeAlert(alertId: string): Promise<Record<string, unknown>> {
    return request(`/api/alerts/${encodeURIComponent(alertId)}/acknowledge`, { method: 'POST' })
  },

  dismissAlert(alertId: string): Promise<Record<string, unknown>> {
    return request(`/api/alerts/${encodeURIComponent(alertId)}/dismiss`, { method: 'POST' })
  },

  getAnalyticsOverview(params?: { month?: string; months_back?: number; start_date?: string; end_date?: string }): Promise<OverviewMetrics> {
    const qs = new URLSearchParams()
    if (params?.month) qs.set('month', params.month)
    if (params?.months_back) qs.set('months_back', String(params.months_back))
    if (params?.start_date) qs.set('start_date', params.start_date)
    if (params?.end_date) qs.set('end_date', params.end_date)
    const q = qs.toString() ? `?${qs.toString()}` : ''
    return request(`/api/analytics/overview${q}`)
  },

  getAnalyticsDaily(params?: { month?: string; start_date?: string; end_date?: string }): Promise<DailySpendingPayload> {
    const qs = new URLSearchParams()
    if (params?.month) qs.set('month', params.month)
    if (params?.start_date) qs.set('start_date', params.start_date)
    if (params?.end_date) qs.set('end_date', params.end_date)
    const q = qs.toString() ? `?${qs.toString()}` : ''
    return request(`/api/analytics/daily${q}`)
  },

  getAnalyticsMerchants(params?: { limit?: number; month?: string; start_date?: string; end_date?: string }): Promise<MerchantRankingsPayload> {
    const qs = new URLSearchParams()
    if (params?.limit) qs.set('limit', String(params.limit))
    if (params?.month) qs.set('month', params.month)
    if (params?.start_date) qs.set('start_date', params.start_date)
    if (params?.end_date) qs.set('end_date', params.end_date)
    const q = qs.toString() ? `?${qs.toString()}` : ''
    return request(`/api/analytics/merchants${q}`)
  },

  getCanonicalReport(month: string): Promise<CanonicalReport> {
    return request(`/api/reports/canonical?month=${encodeURIComponent(month)}`)
  },

  reportDownloadUrl(month: string, format: 'pdf' | 'xlsx'): string {
    return `/api/reports/export/${format}?month=${encodeURIComponent(month)}`
  },

  async downloadReportBlob(month: string, format: 'pdf' | 'xlsx'): Promise<{ blob: Blob; filename: string }> {
    const res = await fetch(`/api/reports/export/${format}?month=${encodeURIComponent(month)}`, {
      credentials: 'include',
    })
    if (!res.ok) {
      const body = await res.json().catch(() => ({}))
      throw new ApiError(res.status, (body as { detail?: string }).detail || `Report export failed (${res.status})`)
    }
    const cd = res.headers.get('Content-Disposition') || ''
    const m = /filename="([^"]+)"/.exec(cd)
    const fallback = `FinPilot_Monthly_Report_${month.replace('-', '_')}.${format}`
    return { blob: await res.blob(), filename: m ? m[1] : fallback }
  },

  getActivity(params?: { category?: string; outcome?: string; page?: number; page_size?: number }): Promise<ActivityPayload> {
    const qs = new URLSearchParams()
    if (params?.category) qs.set('category', params.category)
    if (params?.outcome) qs.set('outcome', params.outcome)
    if (params?.page) qs.set('page', String(params.page))
    if (params?.page_size) qs.set('page_size', String(params.page_size))
    const q = qs.toString() ? `?${qs.toString()}` : ''
    return request(`/api/activity${q}`)
  },

  getActiveSessions(): Promise<ActiveSessionsPayload> {
    return request('/api/auth/sessions')
  },

  revokeOtherSessions(): Promise<{ revoked_count: number }> {
    return request('/api/auth/sessions/revoke-others', { method: 'POST' })
  },

  changePassword(current_password: string, new_password: string): Promise<{ status: string }> {
    return request('/api/auth/change-password', {
      method: 'POST',
      body: JSON.stringify({ current_password, new_password }),
    })
  },
}
