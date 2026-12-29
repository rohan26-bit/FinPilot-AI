// Copyright (C) 2026 Rohan Vitthal Kadam
// SPDX-License-Identifier: AGPL-3.0-only

import { useEffect, useState } from 'react'
import { CalendarClock, Check, RefreshCw, Repeat, X } from 'lucide-react'
import { api, ApiError } from '../api'
import type { RecurringCandidate, RecurringPayload } from '../types'
import { Badge, Card, EmptyState, LoadingBlock, PageHeader, StatCard, formatDateReadable } from './ui'

export function RecurringView() {
  const [data, setData] = useState<RecurringPayload | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  async function load() {
    setLoading(true)
    setError(null)
    try {
      const res = await api.getRecurring(365)
      setData(res)
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Unable to load recurring expenses.')
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    void load()
  }, [])

  async function sendFeedback(c: RecurringCandidate, status: 'confirmed' | 'dismissed') {
    setError(null)
    try {
      await api.submitRecurringFeedback({
        candidate_key: c.candidate_key,
        normalized_merchant: c.normalized_merchant,
        frequency: c.frequency,
        status,
      })
      await load()
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Failed to save feedback.')
    }
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title="Recurring Expenses & Subscriptions"
        description="Estimated bills and subscriptions based on your past payment dates. No future transactions are created automatically."
        actions={
          <button
            type="button"
            onClick={() => void load()}
            className="inline-flex items-center gap-1.5 rounded-md border border-[#E2E8F0] bg-white px-3 py-1.5 text-xs font-medium text-[#0F172A] hover:bg-slate-50 dark:border-[#273449] dark:bg-[#111827] dark:text-slate-100"
          >
            <RefreshCw className="h-3.5 w-3.5" />
            Refresh
          </button>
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
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
            <StatCard
              label="Est. Monthly Recurring Total"
              value={data.estimated_monthly_total_inr_formatted}
              subtitle="Estimate only"
              tone="teal"
            />
            <StatCard label="Active Recurring Items" value={String(data.active_count)} />
            <StatCard label="Subscription Candidates" value={String(data.subscription_count)} />
          </div>

          <div className="space-y-3">
            {data.candidates.length === 0 ? (
              <EmptyState
                icon={<Repeat className="h-5 w-5" />}
                title="No recurring expenses detected yet"
                description="More historical monthly cycles are needed to confirm patterns reliably."
              />
            ) : (
              data.candidates.map((c) => (
                <Card
                  key={c.candidate_key}
                  className={`p-4 ${c.feedback_status === 'dismissed' ? 'opacity-60' : ''}`}
                >
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div className="space-y-1.5">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="text-sm font-semibold text-[#0F172A] dark:text-slate-100">
                          {c.merchant}
                        </span>
                        <Badge variant="neutral">
                          {c.frequency} · {c.kind.replace('_', ' ')}
                        </Badge>
                        <Badge variant={c.confidence_label === 'high' ? 'emerald' : 'neutral'}>
                          {c.confidence_label} evidence
                        </Badge>
                        {c.feedback_status && (
                          <Badge variant={c.feedback_status === 'confirmed' ? 'emerald' : 'neutral'}>
                            {c.feedback_status}
                          </Badge>
                        )}
                      </div>
                      <p className="text-xs text-[#64748B] dark:text-slate-300">{c.explanation}</p>
                      <div className="flex flex-wrap items-center gap-3 text-[11px] text-[#64748B] dark:text-slate-400">
                        <span className="inline-flex items-center gap-1">
                          <CalendarClock className="h-3.5 w-3.5" />
                          Est. next: {formatDateReadable(c.estimated_next_date)}
                        </span>
                        <span className="tabular-nums">
                          Last paid: {formatDateReadable(c.last_observed_date)} ({c.last_amount_inr_formatted})
                        </span>
                      </div>
                    </div>

                    <div className="flex flex-col items-end gap-2">
                      <div className="text-right">
                        <div className="text-base font-semibold tabular-nums text-[#0F172A] dark:text-slate-100">
                          {c.typical_amount_inr_formatted}
                        </div>
                        <div className="text-[11px] tabular-nums text-[#64748B] dark:text-slate-400">
                          ~{c.monthly_equivalent_inr_formatted}/mo est.
                        </div>
                      </div>
                      <div className="flex gap-1.5">
                        <button
                          type="button"
                          onClick={() => void sendFeedback(c, 'confirmed')}
                          className="inline-flex items-center gap-1 rounded border border-emerald-200 bg-emerald-50 px-2.5 py-1 text-[11px] font-medium text-[#059669] hover:bg-emerald-100 dark:border-emerald-800 dark:bg-emerald-950/50 dark:text-emerald-300"
                        >
                          <Check className="h-3 w-3" />
                          Confirm
                        </button>
                        <button
                          type="button"
                          onClick={() => void sendFeedback(c, 'dismissed')}
                          className="inline-flex items-center gap-1 rounded border border-[#E2E8F0] px-2.5 py-1 text-[11px] font-medium text-[#64748B] hover:bg-slate-50 dark:border-[#273449] dark:text-slate-300 dark:hover:bg-slate-800"
                        >
                          <X className="h-3 w-3" />
                          Dismiss
                        </button>
                      </div>
                    </div>
                  </div>
                </Card>
              ))
            )}
          </div>
          <p className="text-[11px] text-[#64748B] dark:text-slate-400">{data.notice}</p>
        </>
      ) : null}
    </div>
  )
}
