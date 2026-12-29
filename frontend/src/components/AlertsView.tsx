// Copyright (C) 2026 Rohan Vitthal Kadam
// SPDX-License-Identifier: AGPL-3.0-only

import { useEffect, useState } from 'react'
import { Bell, Check, Settings, X } from 'lucide-react'
import { api, ApiError } from '../api'
import type { AlertsPayload } from '../types'
import { Badge, Card, EmptyState, LoadingBlock, PageHeader, formatDateTimeIST } from './ui'

interface AlertsViewProps {
  onAlertsChanged?: (unreadCount: number) => void
  onOpenBudgets?: () => void
  onNavigateBudgets?: () => void
  onOpenSettings?: () => void
}

export function AlertsView({ onAlertsChanged, onOpenBudgets, onNavigateBudgets, onOpenSettings }: AlertsViewProps) {
  const [data, setData] = useState<AlertsPayload | null>(null)
  const [filterMode, setFilterMode] = useState<'all' | 'unread'>('all')
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  async function load(unreadOnly = filterMode === 'unread') {
    setLoading(true)
    setError(null)
    try {
      const alertsRes = await api.getAlerts({ include_resolved: !unreadOnly, unread_only: unreadOnly })
      setData(alertsRes)
      onAlertsChanged?.(alertsRes.unread_count)
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Unable to load notifications.')
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    void load(filterMode === 'unread')
  }, [filterMode])

  async function act(alertId: string, action: 'ack' | 'dismiss') {
    try {
      if (action === 'ack') await api.acknowledgeAlert(alertId)
      else await api.dismissAlert(alertId)
      await load()
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Failed to update alert.')
    }
  }

  const goBudgets = onOpenBudgets || onNavigateBudgets

  return (
    <div className="space-y-6">
      <PageHeader
        title="Notifications & Budget Alerts"
        description="Alerts triggered when your spending approaches or exceeds monthly category budgets."
        actions={
          <>
            <div className="flex rounded-md border border-[#E2E8F0] bg-white p-0.5 text-xs dark:border-[#273449] dark:bg-[#111827]">
              <button
                type="button"
                onClick={() => setFilterMode('all')}
                className={`rounded px-2.5 py-1 font-medium ${filterMode === 'all' ? 'bg-[#0F172A] text-white dark:bg-emerald-600' : 'text-[#64748B] dark:text-slate-300'}`}
              >
                All
              </button>
              <button
                type="button"
                onClick={() => setFilterMode('unread')}
                className={`rounded px-2.5 py-1 font-medium ${filterMode === 'unread' ? 'bg-[#0F172A] text-white dark:bg-emerald-600' : 'text-[#64748B] dark:text-slate-300'}`}
              >
                Unread
              </button>
            </div>
            {goBudgets && (
              <button
                type="button"
                onClick={goBudgets}
                className="rounded-md border border-[#E2E8F0] bg-white px-3 py-1.5 text-xs font-medium text-[#0F172A] hover:bg-slate-50 dark:border-[#273449] dark:bg-[#111827] dark:text-slate-200"
              >
                Open Budgets
              </button>
            )}
            {onOpenSettings && (
              <button
                type="button"
                onClick={onOpenSettings}
                className="inline-flex items-center gap-1.5 rounded-md border border-[#E2E8F0] bg-white px-3 py-1.5 text-xs font-medium text-[#0F172A] hover:bg-slate-50 dark:border-[#273449] dark:bg-[#111827] dark:text-slate-200"
              >
                <Settings className="h-3.5 w-3.5" />
                Alert Settings
              </button>
            )}
          </>
        }
      />

      {error && (
        <div role="alert" className="rounded-md border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-700 dark:border-red-900 dark:bg-red-950/40 dark:text-red-300">
          {error}
        </div>
      )}

      {/* Alert List */}
      {loading ? (
        <LoadingBlock rows={3} />
      ) : (
        <div className="space-y-3">
          {!data || data.alerts.length === 0 ? (
            <EmptyState
              icon={<Bell className="h-5 w-5" />}
              title="No budget alerts triggered"
              description="All monitored budgets are within configured thresholds."
            />
          ) : (
            data.alerts.map((a) => (
              <Card
                key={a.id}
                className={`p-4 ${
                  a.status === 'resolved'
                    ? 'opacity-65'
                    : a.threshold_type === 'overrun'
                      ? 'border-red-300 dark:border-red-800'
                      : 'border-amber-200 dark:border-amber-800'
                }`}
              >
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div className="space-y-1">
                    <div className="flex flex-wrap items-center gap-2">
                      {!a.is_read && <span className="h-2 w-2 rounded-full bg-[#D97706]" aria-label="Unread" />}
                      <span className="text-sm font-semibold text-[#0F172A] dark:text-slate-100">
                        {a.category_name} ({a.month})
                      </span>
                      <Badge variant={a.threshold_type === 'overrun' ? 'red' : 'amber'}>
                        {a.threshold_type.replace('_', ' ')} · {a.utilization_pct}%
                      </Badge>
                      <Badge variant={a.status === 'resolved' ? 'emerald' : 'neutral'}>
                        {a.status}
                      </Badge>
                    </div>
                    <p className="text-xs text-[#0F172A] dark:text-slate-200">{a.message}</p>
                    <p className="text-[11px] text-[#64748B] dark:text-slate-400 tabular-nums">
                      Spent {a.spent_inr_formatted} / Limit {a.limit_inr_formatted} · Updated {formatDateTimeIST(a.updated_at)}
                    </p>
                  </div>
                  {a.status === 'active' && (
                    <div className="flex gap-1.5">
                      <button
                        type="button"
                        onClick={() => void act(a.id, 'ack')}
                        className="inline-flex items-center gap-1 rounded border border-emerald-200 bg-emerald-50 px-2.5 py-1 text-[11px] font-medium text-[#059669] dark:border-emerald-800 dark:bg-emerald-950/50 dark:text-emerald-300"
                      >
                        <Check className="h-3 w-3" />
                        Acknowledge
                      </button>
                      <button
                        type="button"
                        onClick={() => void act(a.id, 'dismiss')}
                        className="inline-flex items-center gap-1 rounded border border-[#E2E8F0] px-2.5 py-1 text-[11px] font-medium text-[#64748B] dark:border-[#273449] dark:text-slate-300"
                      >
                        <X className="h-3 w-3" />
                        Dismiss
                      </button>
                    </div>
                  )}
                </div>
              </Card>
            ))
          )}
        </div>
      )}

      {onOpenSettings && (
        <p className="text-[11px] text-[#64748B] dark:text-slate-400">
          Warning, limit, and overrun percentages are configured in one place under{' '}
          <button
            type="button"
            onClick={onOpenSettings}
            className="font-medium text-[#0F766E] hover:underline dark:text-teal-400"
          >
            Settings → Alert Preferences
          </button>
          .
        </p>
      )}
    </div>
  )
}
