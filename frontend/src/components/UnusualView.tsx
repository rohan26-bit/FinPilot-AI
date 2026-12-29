// Copyright (C) 2026 Rohan Vitthal Kadam
// SPDX-License-Identifier: AGPL-3.0-only

import { useEffect, useState } from 'react'
import { AlertCircle, Check, ChevronDown, ChevronRight, RefreshCw, ShieldAlert, X } from 'lucide-react'
import { api, ApiError } from '../api'
import type { UnusualFinding, UnusualPayload } from '../types'
import { Badge, Card, EmptyState, LoadingBlock, PageHeader, formatDateReadable, formatMonthLabel, pluralize } from './ui'

interface UnusualViewProps {
  month?: string
  selectedMonth?: string
}

export function UnusualView({ month, selectedMonth }: UnusualViewProps) {
  const activeGlobalMonth = month ?? selectedMonth ?? ''
  const [showAllMonths, setShowAllMonths] = useState(false)
  const [showMethod, setShowMethod] = useState(false)
  const [data, setData] = useState<UnusualPayload | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  const queryMonth = showAllMonths ? '' : activeGlobalMonth

  async function load(m = queryMonth) {
    setLoading(true)
    setError(null)
    try {
      const res = await api.getUnusual(m || undefined)
      setData(res)
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Unable to load unusual spending review.')
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    void load(queryMonth)
  }, [queryMonth])

  async function markFinding(f: UnusualFinding, status: 'acknowledged' | 'dismissed') {
    try {
      await api.acknowledgeUnusual({
        finding_key: f.finding_key,
        finding_type: f.finding_type,
        status,
      })
      await load(queryMonth)
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Failed to save acknowledgement.')
    }
  }

  const allFindings = data?.flagged_transactions || []
  const txFindings = allFindings.filter((f) => f.finding_scope !== 'monthly' && f.finding_type !== 'category_spike')
  const monthlyFindings = allFindings.filter((f) => f.finding_scope === 'monthly' || f.finding_type === 'category_spike')

  function renderFindingCard(f: UnusualFinding) {
    const isMonthly = f.finding_scope === 'monthly' || f.finding_type === 'category_spike'
    const dateLabel = isMonthly
      ? f.period_label || formatMonthLabel(f.month)
      : formatDateReadable(f.occurred_on)
    return (
      <Card
        key={f.finding_key}
        className={`p-4 ${
          f.acknowledgement_status === 'dismissed'
            ? 'opacity-60'
            : 'border-amber-300 dark:border-amber-700'
        }`}
      >
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="min-w-0 flex-1 space-y-1.5">
            <div className="flex flex-wrap items-center gap-2">
              <ShieldAlert className="h-4 w-4 shrink-0 text-[#D97706]" />
              <span className="text-sm font-semibold text-[#0F172A] dark:text-slate-100">
                {f.merchant || f.category_name}
              </span>
              <Badge variant="amber">
                {f.finding_type === 'category_spike'
                  ? 'Monthly spike'
                  : f.finding_type === 'large_expense'
                    ? 'Large expense'
                    : f.finding_type === 'recurring_price_change'
                      ? 'Amount changed'
                      : 'Possible duplicate'}
              </Badge>
              {f.acknowledgement_status && (
                <Badge variant="neutral">{f.acknowledgement_status}</Badge>
              )}
            </div>
            <p className="text-xs text-[#0F172A] dark:text-slate-200">{f.reason}</p>
            <div className="flex flex-wrap gap-3 text-[11px] text-[#64748B] dark:text-slate-400 tabular-nums">
              <span>{isMonthly ? 'Month' : 'Date'}: {dateLabel}</span>
              <span>Category: {f.category_name}</span>
              {f.baseline_inr_formatted && <span>Typical baseline: {f.baseline_inr_formatted}</span>}
              {isMonthly && f.refund_amount_paise && f.refund_amount_paise > 0 ? (
                <span>
                  Gross {f.gross_amount_inr_formatted} · Refunds {f.refund_amount_inr_formatted}
                </span>
              ) : null}
            </div>
          </div>
          <div className="flex flex-col items-end gap-2">
            <div className="text-right">
              <div className="text-base font-semibold tabular-nums text-[#0F172A] dark:text-slate-100">
                {f.amount_inr_formatted}
              </div>
              {isMonthly && (
                <span className="text-[10px] text-[#64748B] dark:text-slate-400">Net monthly</span>
              )}
            </div>
            <div className="flex gap-1.5">
              <button
                type="button"
                onClick={() => void markFinding(f, 'acknowledged')}
                className="inline-flex items-center gap-1 rounded border border-emerald-200 bg-emerald-50 px-2.5 py-1 text-[11px] font-medium text-[#059669] dark:border-emerald-800 dark:bg-emerald-950/50 dark:text-emerald-300"
              >
                <Check className="h-3 w-3" />
                Acknowledge
              </button>
              <button
                type="button"
                onClick={() => void markFinding(f, 'dismissed')}
                className="inline-flex items-center gap-1 rounded border border-[#E2E8F0] px-2.5 py-1 text-[11px] font-medium text-[#64748B] dark:border-[#273449] dark:text-slate-300"
              >
                <X className="h-3 w-3" />
                Dismiss
              </button>
            </div>
          </div>
        </div>
      </Card>
    )
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title="Unusual Spending Review"
        description={
          showAllMonths
            ? 'All recorded months · Items flagged for your review, never confirmed fraud'
            : `${formatMonthLabel(activeGlobalMonth)} · Items flagged for your review, never confirmed fraud`
        }
        actions={
          <>
            <button
              type="button"
              onClick={() => setShowAllMonths((v) => !v)}
              className={`rounded-md border px-2.5 py-1.5 text-xs font-medium transition ${
                showAllMonths
                  ? 'border-[#0F172A] bg-[#0F172A] text-white dark:border-emerald-500 dark:bg-emerald-600'
                  : 'border-[#E2E8F0] bg-white text-[#0F172A] dark:border-[#273449] dark:bg-[#111827] dark:text-slate-200'
              }`}
            >
              {showAllMonths ? 'Showing All Months' : 'All Months'}
            </button>
            <button
              type="button"
              aria-label="Refresh unusual spending"
              onClick={() => void load(queryMonth)}
              className="inline-flex items-center gap-1 rounded-md border border-[#E2E8F0] bg-white px-2.5 py-1.5 text-xs dark:border-[#273449] dark:bg-[#111827]"
            >
              <RefreshCw className="h-3.5 w-3.5" />
            </button>
          </>
        }
      />

      {error && (
        <div role="alert" className="rounded-md border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-700 dark:border-red-900 dark:bg-red-950/40 dark:text-red-300">
          {error}
        </div>
      )}

      {loading ? (
        <LoadingBlock rows={3} />
      ) : data ? (
        <>
          <Card className="px-4 py-3 text-xs text-[#64748B] dark:text-slate-300">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span>
                Reviewed <strong>{data.evaluated_expense_count}</strong> {data.evaluated_expense_count === 1 ? 'expense' : 'expenses'} ·{' '}
                <strong>{txFindings.length}</strong> transaction {txFindings.length === 1 ? 'finding' : 'findings'} ·{' '}
                <strong>{monthlyFindings.length}</strong> monthly category {monthlyFindings.length === 1 ? 'trend' : 'trends'}.
                Items are highlighted for personal review only and never represent confirmed fraud.
              </span>
              <button
                type="button"
                onClick={() => setShowMethod((v) => !v)}
                className="inline-flex items-center gap-1 text-[11px] font-medium text-[#0F766E] hover:underline dark:text-teal-400"
              >
                {showMethod ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />}
                How FinPilot detects this
              </button>
            </div>
            {showMethod && (
              <p className="mt-2 border-t border-[#E2E8F0] pt-2 text-[11px] text-[#64748B] dark:border-[#273449] dark:text-slate-400">
                FinPilot compares each expense against your own past spending in the same category using outlier-resistant medians and spread checks, excluding the transaction itself and any future entries. Stable fixed recurring charges (such as unchanged rent or consistent subscriptions) are excluded unless their amount changes significantly.
                {data.insufficient_history_count > 0 && ` ${pluralize(data.insufficient_history_count, 'expense')} did not yet have enough history for comparison.`}
              </p>
            )}
          </Card>

          {!data.sufficient_history && (
            <div className="flex items-start gap-2 rounded-lg border border-amber-200 bg-amber-50 p-4 text-xs text-amber-900 dark:border-amber-800 dark:bg-amber-950/40 dark:text-amber-200">
              <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
              <span>More expense history is needed before all categories can be compared reliably.</span>
            </div>
          )}

          {allFindings.length === 0 ? (
            <EmptyState
              title="No unusual spending items flagged"
              description="No expenses stood out from your typical spending patterns for the selected period."
            />
          ) : (
            <div className="space-y-6">
              {txFindings.length > 0 && (
                <section className="space-y-3">
                  <h3 className="text-sm font-semibold text-[#0F172A] dark:text-slate-100">
                    Individual Transactions ({txFindings.length})
                  </h3>
                  <div className="space-y-3">{txFindings.map(renderFindingCard)}</div>
                </section>
              )}

              {monthlyFindings.length > 0 && (
                <section className="space-y-3">
                  <h3 className="text-sm font-semibold text-[#0F172A] dark:text-slate-100">
                    Monthly Category Increases ({monthlyFindings.length})
                  </h3>
                  <div className="space-y-3">{monthlyFindings.map(renderFindingCard)}</div>
                </section>
              )}
            </div>
          )}
        </>
      ) : null}
    </div>
  )
}
