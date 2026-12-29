// Copyright (C) 2026 Rohan Vitthal Kadam
// SPDX-License-Identifier: AGPL-3.0-only

import { useEffect, useState } from 'react'
import { AlertTriangle, Download, FileSpreadsheet, FileText, RefreshCw } from 'lucide-react'
import { api, ApiError } from '../api'
import type { CanonicalReport } from '../types'
import {
  Badge,
  Card,
  EmptyState,
  LoadingBlock,
  PageHeader,
  StatCard,
  formatDateReadable,
  formatExpenseDeltaLabel,
  formatMonthLabel,
  formatSavingsDeltaLabel,
  pluralize,
} from './ui'

interface ReportsViewProps {
  month: string
  onMonthChange: (m: string) => void
  onOpenTransactions?: () => void
}

export function ReportsView({ month, onOpenTransactions }: ReportsViewProps) {
  const [report, setReport] = useState<CanonicalReport | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [downloading, setDownloading] = useState<'pdf' | 'xlsx' | null>(null)
  const [downloadNotice, setDownloadNotice] = useState<string | null>(null)
  const [reloadTick, setReloadTick] = useState(0)

  useEffect(() => {
    let active = true
    setLoading(true)
    setError(null)
    setDownloadNotice(null)
    api
      .getCanonicalReport(month)
      .then((res) => {
        if (active) setReport(res)
      })
      .catch((err) => {
        if (active) setError(err instanceof ApiError ? err.message : 'Could not load monthly report.')
      })
      .finally(() => {
        if (active) setLoading(false)
      })
    return () => {
      active = false
    }
  }, [month, reloadTick])

  async function handleExport(format: 'pdf' | 'xlsx') {
    setDownloading(format)
    setError(null)
    setDownloadNotice(null)
    try {
      const { blob, filename } = await api.downloadReportBlob(month, format)
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = filename
      document.body.appendChild(a)
      a.click()
      a.remove()
      setTimeout(() => URL.revokeObjectURL(url), 5000)
      setDownloadNotice(`Downloaded ${filename} (${Math.max(1, Math.round(blob.size / 1024))} KB).`)
    } catch (err) {
      setError(err instanceof ApiError ? err.message : `Failed to export ${format.toUpperCase()} report.`)
    } finally {
      setDownloading(null)
    }
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title="Monthly Financial Reports"
        description={`${formatMonthLabel(month)} · Preview and download formatted PDF or Excel statements`}
        actions={
          <>
            <button
              type="button"
              disabled={downloading !== null || loading || !report}
              onClick={() => void handleExport('pdf')}
              className="inline-flex items-center gap-1.5 rounded-md bg-[#0F172A] px-3 py-1.5 text-xs font-medium text-white hover:bg-slate-800 disabled:opacity-50 dark:bg-[#059669] dark:hover:bg-[#047857]"
            >
              <FileText className="h-3.5 w-3.5" />
              {downloading === 'pdf' ? 'Generating PDF…' : 'Download PDF'}
            </button>
            <button
              type="button"
              disabled={downloading !== null || loading || !report}
              onClick={() => void handleExport('xlsx')}
              className="inline-flex items-center gap-1.5 rounded-md border border-[#0F766E] bg-white px-3 py-1.5 text-xs font-medium text-[#0F766E] hover:bg-teal-50 disabled:opacity-50 dark:border-teal-500 dark:bg-[#111827] dark:text-teal-400 dark:hover:bg-teal-950/40"
            >
              <FileSpreadsheet className="h-3.5 w-3.5" />
              {downloading === 'xlsx' ? 'Generating Excel…' : 'Download Excel'}
            </button>
          </>
        }
      />

      {downloadNotice && (
        <div className="flex items-center gap-2 rounded-md border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs text-emerald-800 dark:border-emerald-800 dark:bg-emerald-950/40 dark:text-emerald-300">
          <Download className="h-3.5 w-3.5" />
          <span>{downloadNotice}</span>
        </div>
      )}

      {error && (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-800 dark:border-red-900 dark:bg-red-950/40 dark:text-red-300">
          <span className="flex items-center gap-1.5">
            <AlertTriangle className="h-3.5 w-3.5" />
            {error}
          </span>
          <button
            type="button"
            onClick={() => setReloadTick((v) => v + 1)}
            className="inline-flex items-center gap-1 rounded border border-red-300 px-2 py-0.5 font-medium hover:bg-red-100 dark:border-red-700"
          >
            <RefreshCw className="h-3 w-3" />
            Retry
          </button>
        </div>
      )}

      {loading && <LoadingBlock rows={4} />}

      {!loading && report && (
        <>
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <StatCard
              label="Total Income"
              value={report.summary.total_income_inr_formatted}
              tone="emerald"
              subtitle={formatMonthLabel(report.month)}
            />
            <StatCard
              label="Net Expenses"
              value={report.summary.net_expense_inr_formatted}
              subtitle={formatExpenseDeltaLabel(report.comparison)}
            />
            <StatCard
              label="Monthly Savings"
              value={report.summary.net_balance_inr_formatted}
              tone={report.summary.net_balance_paise >= 0 ? 'teal' : 'red'}
              subtitle={
                report.summary.savings_rate_pct !== null
                  ? `Rate ${report.summary.savings_rate_pct}% · ${formatSavingsDeltaLabel(report.comparison)}`
                  : formatSavingsDeltaLabel(report.comparison)
              }
            />
            <StatCard
              label="Avg. Daily Net Spending"
              value={report.summary.average_daily_inr_formatted}
              subtitle={`Over ${report.summary.average_denominator_days} ${report.summary.average_denominator_type === 'days_elapsed_in_current_month' ? 'elapsed days' : 'calendar days'}`}
              onClick={onOpenTransactions}
            />
          </div>

          <p className="rounded-md border border-[#E2E8F0] bg-white px-3 py-2 text-[11px] text-[#64748B] dark:border-[#273449] dark:bg-[#111827] dark:text-slate-400">
            {pluralize(report.transactions.length, 'recorded transaction')} · Generated {report.generated_at_ist} · All-time recorded balance (separate from monthly savings):{' '}
            <strong className="tabular-nums text-[#0F172A] dark:text-slate-200">
              {report.summary.lifetime_recorded_balance_inr_formatted}
            </strong>
            . {report.data_disclaimer}
          </p>

          <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
            {/* Categories */}
            <Card className="p-4">
              <h3 className="mb-3 text-sm font-semibold text-[#0F172A] dark:text-slate-100">
                Category Breakdown ({report.categories.length})
              </h3>
              {report.categories.length === 0 ? (
                <p className="py-6 text-center text-xs text-[#64748B]">No expense categories for this month.</p>
              ) : (
                <>
                  <div className="hidden overflow-x-auto sm:block">
                    <table className="w-full text-left text-xs">
                      <thead className="border-b border-[#E2E8F0] text-[11px] uppercase text-[#64748B] dark:border-[#273449]">
                        <tr>
                          <th className="py-2 pr-2">Category</th>
                          <th className="py-2 pr-2 text-right">Gross</th>
                          <th className="py-2 pr-2 text-right">Refunds</th>
                          <th className="py-2 text-right">Net</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                        {report.categories.map((c) => (
                          <tr key={c.category_slug}>
                            <td className="py-2 pr-2 font-medium">{c.category_name}</td>
                            <td className="py-2 pr-2 text-right tabular-nums text-[#64748B] dark:text-slate-400">
                              {new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR' }).format(c.gross_expense_paise / 100)}
                            </td>
                            <td className="py-2 pr-2 text-right tabular-nums text-[#0F766E] dark:text-teal-400">
                              {new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR' }).format(c.refund_paise / 100)}
                            </td>
                            <td className="py-2 text-right font-semibold tabular-nums">
                              {c.net_expense_inr_formatted}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                  <div className="divide-y divide-slate-100 sm:hidden dark:divide-slate-800">
                    {report.categories.map((c) => (
                      <div key={c.category_slug} className="space-y-0.5 py-2 text-xs">
                        <div className="flex items-center justify-between gap-2">
                          <span className="font-medium text-[#0F172A] dark:text-slate-100">{c.category_name}</span>
                          <span className="shrink-0 font-semibold tabular-nums">{c.net_expense_inr_formatted}</span>
                        </div>
                        <p className="text-[11px] tabular-nums text-[#64748B] dark:text-slate-400">
                          Gross {new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR' }).format(c.gross_expense_paise / 100)}
                          {c.refund_paise > 0
                            ? ` · Refunds ${new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR' }).format(c.refund_paise / 100)}`
                            : ''}
                        </p>
                      </div>
                    ))}
                  </div>
                </>
              )}
            </Card>

            {/* Budgets */}
            <Card className="p-4">
              <h3 className="mb-3 text-sm font-semibold text-[#0F172A] dark:text-slate-100">
                Budgets vs. Actual ({report.budgets.items.length})
              </h3>
              {report.budgets.items.length === 0 ? (
                <p className="py-6 text-center text-xs text-[#64748B]">No monthly budgets configured.</p>
              ) : (
                <>
                  <div className="hidden overflow-x-auto sm:block">
                    <table className="w-full text-left text-xs">
                      <thead className="border-b border-[#E2E8F0] text-[11px] uppercase text-[#64748B] dark:border-[#273449]">
                        <tr>
                          <th className="py-2 pr-2">Category</th>
                          <th className="py-2 pr-2 text-right">Limit</th>
                          <th className="py-2 pr-2 text-right">Spent</th>
                          <th className="py-2 text-right">Status</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                        {report.budgets.items.map((b) => (
                          <tr key={b.id}>
                            <td className="py-2 pr-2 font-medium">{b.category_name}</td>
                            <td className="py-2 pr-2 text-right tabular-nums">{b.limit_inr_formatted}</td>
                            <td className="py-2 pr-2 text-right tabular-nums">{b.net_spent_inr_formatted}</td>
                            <td className="py-2 text-right">
                              <Badge variant={b.status === 'over_budget' ? 'red' : b.status === 'near_limit' ? 'amber' : 'emerald'}>
                                {b.utilization_pct}%
                              </Badge>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                  <div className="divide-y divide-slate-100 sm:hidden dark:divide-slate-800">
                    {report.budgets.items.map((b) => (
                      <div key={b.id} className="space-y-1 py-2 text-xs">
                        <div className="flex items-center justify-between gap-2">
                          <span className="font-medium text-[#0F172A] dark:text-slate-100">{b.category_name}</span>
                          <Badge variant={b.status === 'over_budget' ? 'red' : b.status === 'near_limit' ? 'amber' : 'emerald'}>
                            {b.utilization_pct}%
                          </Badge>
                        </div>
                        <p className="text-[11px] tabular-nums text-[#64748B] dark:text-slate-400">
                          Spent {b.net_spent_inr_formatted} of {b.limit_inr_formatted}
                        </p>
                      </div>
                    ))}
                  </div>
                </>
              )}
            </Card>
          </div>

          {/* Complete Transaction Preview */}
          <Card className="p-4">
            <div className="mb-3 flex items-center justify-between">
              <h3 className="text-sm font-semibold text-[#0F172A] dark:text-slate-100">
                Included Transactions ({report.transactions.length})
              </h3>
              {onOpenTransactions && (
                <button
                  type="button"
                  onClick={onOpenTransactions}
                  className="text-xs font-medium text-[#0F766E] hover:underline dark:text-teal-400"
                >
                  Open Transactions
                </button>
              )}
            </div>
            {report.transactions.length === 0 ? (
              <EmptyState
                title="No transactions in this period"
                description="Exported PDF and Excel files will include an empty-period summary."
              />
            ) : (
              <>
                {/* Desktop table */}
                <div className="hidden overflow-x-auto sm:block">
                  <table className="w-full text-left text-xs">
                    <thead className="border-b border-[#E2E8F0] text-[11px] uppercase text-[#64748B] dark:border-[#273449]">
                      <tr>
                        <th className="py-2 pr-3">Date</th>
                        <th className="py-2 pr-3">Merchant / Description</th>
                        <th className="py-2 pr-3">Category</th>
                        <th className="py-2 pr-3">Type</th>
                        <th className="py-2 text-right">Amount</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                      {report.transactions.slice(0, 25).map((t) => (
                        <tr key={t.id}>
                          <td className="whitespace-nowrap py-2 pr-3 tabular-nums text-[#64748B] dark:text-slate-400">{formatDateReadable(t.occurred_on)}</td>
                          <td className="max-w-[240px] truncate py-2 pr-3 font-medium">{t.merchant || t.description || '—'}</td>
                          <td className="py-2 pr-3">{t.category_name}</td>
                          <td className="py-2 pr-3 capitalize">{t.tx_type}</td>
                          <td className="whitespace-nowrap py-2 text-right font-semibold tabular-nums">{t.amount_inr_formatted}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>

                {/* Mobile cards — all 5 required fields completely visible with zero clipping */}
                <div className="divide-y divide-slate-100 sm:hidden dark:divide-slate-800" data-testid="mobile-report-transactions">
                  {report.transactions.slice(0, 25).map((t) => (
                    <div
                      key={t.id}
                      data-testid="mobile-report-tx-card"
                      className="space-y-1.5 py-3 text-xs"
                    >
                      <div className="flex items-start justify-between gap-2">
                        <p className="min-w-0 flex-1 break-words font-medium text-[#0F172A] dark:text-slate-100">
                          {t.merchant || t.description || '—'}
                        </p>
                        <p
                          className={`shrink-0 whitespace-nowrap font-semibold tabular-nums ${
                            t.tx_type === 'income'
                              ? 'text-[#059669] dark:text-emerald-400'
                              : t.tx_type === 'refund'
                                ? 'text-[#0F766E] dark:text-teal-400'
                                : 'text-[#0F172A] dark:text-slate-100'
                          }`}
                        >
                          {t.tx_type === 'income' || t.tx_type === 'refund' ? '+' : ''}
                          {t.amount_inr_formatted}
                        </p>
                      </div>
                      <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-[11px] text-[#64748B] dark:text-slate-400">
                        <span className="tabular-nums">{formatDateReadable(t.occurred_on)}</span>
                        <span>·</span>
                        <span>{t.category_name}</span>
                        <Badge variant="neutral" className="capitalize text-[10px]">
                          {t.tx_type}
                        </Badge>
                      </div>
                    </div>
                  ))}
                </div>

                {report.transactions.length > 25 && (
                  <p className="mt-2 text-[11px] text-[#64748B] dark:text-slate-400">
                    Showing first 25 of {pluralize(report.transactions.length, 'transaction')} in preview. All {report.transactions.length} entries are included in downloaded PDF and Excel reports.
                  </p>
                )}
              </>
            )}
          </Card>
        </>
      )}
    </div>
  )
}
