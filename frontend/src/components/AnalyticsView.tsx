// Copyright (C) 2026 Rohan Vitthal Kadam
// SPDX-License-Identifier: AGPL-3.0-only

import { useEffect, useState } from 'react'
import { AlertTriangle, BarChart3, Calendar } from 'lucide-react'
import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Legend,
  Pie,
  PieChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts'
import { api, ApiError } from '../api'
import { useTheme } from '../theme'
import type {
  BudgetSummary,
  DailySpendingPayload,
  MerchantRankingsPayload,
  MonthlyExpenses,
  OverviewMetrics,
  RecurringPayload,
} from '../types'
import {
  Badge,
  Card,
  EmptyState,
  LoadingBlock,
  PageHeader,
  StatCard,
  buildReconciledCategorySlices,
  formatMonthLabel,
  formatPaiseINR,
  formatShortMonthLabel,
  pluralize,
} from './ui'

interface AnalyticsViewProps {
  month: string
  onMonthChange: (m: string) => void
  onSelectCategory?: (slugOrSlugs: string | string[]) => void
}

type RangePreset = 'current' | 'previous' | '3m' | '6m' | '12m' | 'custom'

const PALETTE = ['#059669', '#0F172A', '#0F766E', '#D97706', '#0284C7', '#64748B', '#7C3AED', '#DC2626']

function shiftMonth(ym: string, delta: number): string {
  const [y, m] = ym.split('-').map(Number)
  const d = new Date(Date.UTC(y, m - 1 + delta, 1))
  return `${d.getUTCFullYear()}-${String(d.getUTCMonth() + 1).padStart(2, '0')}`
}

export function AnalyticsView({ month, onSelectCategory }: AnalyticsViewProps) {
  const { resolvedTheme } = useTheme()
  const [preset, setPreset] = useState<RangePreset>('6m')
  const [customStart, setCustomStart] = useState(`${month}-01`)
  const [customEnd, setCustomEnd] = useState(`${month}-28`)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  const [overview, setOverview] = useState<OverviewMetrics | null>(null)
  const [monthly, setMonthly] = useState<MonthlyExpenses | null>(null)
  const [budgets, setBudgets] = useState<BudgetSummary | null>(null)
  const [daily, setDaily] = useState<DailySpendingPayload | null>(null)
  const [merchants, setMerchants] = useState<MerchantRankingsPayload | null>(null)
  const [recurring, setRecurring] = useState<RecurringPayload | null>(null)

  const gridColor = resolvedTheme === 'dark' ? '#273449' : '#E2E8F0'
  const axisColor = resolvedTheme === 'dark' ? '#94A3B8' : '#64748B'
  const tooltipBg = resolvedTheme === 'dark' ? '#1E293B' : '#FFFFFF'
  const tooltipText = resolvedTheme === 'dark' ? '#F1F5F9' : '#0F172A'
  const cursorFill = resolvedTheme === 'dark' ? 'rgba(148, 163, 184, 0.12)' : 'rgba(15, 23, 42, 0.05)'
  const expenseColor = resolvedTheme === 'dark' ? '#60A5FA' : '#0F172A'
  const palette =
    resolvedTheme === 'dark'
      ? ['#10B981', '#60A5FA', '#14B8A6', '#F59E0B', '#38BDF8', '#94A3B8', '#A78BFA', '#F87171']
      : PALETTE

  const effectiveMonth = preset === 'previous' ? shiftMonth(month, -1) : month
  const monthsBack = preset === '3m' ? 3 : preset === '12m' ? 12 : preset === 'current' || preset === 'previous' ? 2 : 6

  useEffect(() => {
    let active = true
    setLoading(true)
    setError(null)
    const isCustom = preset === 'custom' && customStart && customEnd && customStart <= customEnd

    Promise.all([
      api.getAnalyticsOverview(
        isCustom
          ? { month: effectiveMonth, start_date: customStart, end_date: customEnd }
          : { month: effectiveMonth, months_back: monthsBack }
      ),
      api.getDashboard(effectiveMonth),
      api.getAnalyticsDaily(
        isCustom ? { start_date: customStart, end_date: customEnd } : { month: effectiveMonth }
      ),
      api.getAnalyticsMerchants(
        isCustom
          ? { limit: 10, start_date: customStart, end_date: customEnd }
          : { limit: 10, month: effectiveMonth }
      ),
      api.getRecurring(365),
    ])
      .then(([ov, dash, dayRes, merchRes, recRes]) => {
        if (!active) return
        setOverview(ov)
        setMonthly(dash.monthly_summary)
        setBudgets(dash.budget_summary)
        setDaily(dayRes)
        setMerchants(merchRes)
        setRecurring(recRes)
      })
      .catch((err) => {
        if (active) setError(err instanceof ApiError ? err.message : 'Unable to load analytics.')
      })
      .finally(() => {
        if (active) setLoading(false)
      })

    return () => {
      active = false
    }
  }, [effectiveMonth, monthsBack, preset, customStart, customEnd])

  const trendData = (overview?.monthly_series || []).map((pt) => ({
    month: formatShortMonthLabel(pt.month),
    Income: Number((pt.total_income_paise / 100).toFixed(2)),
    'Net Expenses': Number((pt.net_expense_paise / 100).toFixed(2)),
    Savings: Number((pt.net_savings_paise / 100).toFixed(2)),
  }))

  const dailyData = (daily?.days || [])
    .filter((d) => d.net_expense_paise > 0 || d.income_paise > 0 || (daily?.days.length || 0) <= 35)
    .map((d) => ({
      label: d.date.slice(5),
      fullDate: d.date,
      'Net Expense': Number((d.net_expense_paise / 100).toFixed(2)),
    }))

  const catReconciled = buildReconciledCategorySlices(monthly?.categories || [], 7)

  const rangeLabel =
    preset === 'custom'
      ? `${customStart} to ${customEnd}`
      : preset === 'current'
        ? formatMonthLabel(effectiveMonth)
        : preset === 'previous'
          ? formatMonthLabel(effectiveMonth)
          : `Last ${pluralize(trendData.length || monthsBack, 'month')} ending ${formatShortMonthLabel(effectiveMonth)}`

  const budgetVsActual = (budgets?.budgets || []).map((b) => ({
    name: b.category_name,
    Budget: Number((b.limit_paise / 100).toFixed(2)),
    Actual: Number((b.net_spent_paise / 100).toFixed(2)),
    status: b.status,
  }))

  const presets: Array<{ id: RangePreset; label: string }> = [
    { id: 'current', label: 'Selected Month' },
    { id: 'previous', label: 'Previous Month' },
    { id: '3m', label: '3 Months' },
    { id: '6m', label: '6 Months' },
    { id: '12m', label: '12 Months' },
    { id: 'custom', label: 'Custom Range' },
  ]

  return (
    <div className="space-y-6">
      <PageHeader
        title="Financial Analytics"
        description={`Summary cards & category breakdown show ${formatMonthLabel(effectiveMonth)}; trend charts show ${rangeLabel}.`}
      />

      {/* Time Filter Bar */}
      <Card className="p-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex flex-wrap gap-1.5" role="tablist" aria-label="Trend time range">
            {presets.map((p) => (
              <button
                key={p.id}
                type="button"
                role="tab"
                aria-selected={preset === p.id}
                onClick={() => setPreset(p.id)}
                className={`rounded-md px-3 py-1.5 text-xs font-medium transition ${
                  preset === p.id
                    ? 'bg-[#0F172A] text-white dark:bg-emerald-600'
                    : 'bg-slate-100 text-slate-700 hover:bg-slate-200 dark:bg-slate-800 dark:text-slate-300 dark:hover:bg-slate-700'
                }`}
              >
                {p.label}
              </button>
            ))}
          </div>

          {preset === 'custom' ? (
            <div className="flex flex-wrap items-center gap-2 text-xs">
              <Calendar className="h-3.5 w-3.5 text-[#64748B]" />
              <label htmlFor="an-start" className="text-[#64748B] dark:text-slate-400">From</label>
              <input
                id="an-start"
                type="date"
                value={customStart}
                onChange={(e) => setCustomStart(e.target.value)}
                className="rounded border border-[#E2E8F0] bg-white px-2 py-1 dark:border-[#273449] dark:bg-[#0F172A]"
              />
              <label htmlFor="an-end" className="text-[#64748B] dark:text-slate-400">to</label>
              <input
                id="an-end"
                type="date"
                value={customEnd}
                onChange={(e) => setCustomEnd(e.target.value)}
                className="rounded border border-[#E2E8F0] bg-white px-2 py-1 dark:border-[#273449] dark:bg-[#0F172A]"
              />
            </div>
          ) : (
            overview && overview.available_months.length > 0 && (
              <span className="text-xs text-[#64748B] dark:text-slate-400">
                {pluralize(overview.available_months.length, 'month')} of recorded history
              </span>
            )
          )}
        </div>
      </Card>

      {loading && <LoadingBlock rows={4} />}
      {error && (
        <EmptyState
          icon={<AlertTriangle className="h-6 w-6 text-[#DC2626]" />}
          title="Analytics unavailable"
          description={error}
        />
      )}

      {!loading && !error && monthly && (
        <>
          {/* KPI Strip */}
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <StatCard
              label={`Net Expenses (${formatMonthLabel(effectiveMonth)})`}
              value={monthly.net_expense_inr_formatted}
              subtitle={`Gross ${monthly.gross_expense_inr_formatted} · Refunds ${monthly.total_refund_inr_formatted}`}
            />
            <StatCard
              label="Monthly Savings"
              value={monthly.net_balance_inr_formatted}
              tone={monthly.net_balance_paise >= 0 ? 'emerald' : 'red'}
              subtitle={monthly.savings_rate_pct !== null ? `Savings rate ${monthly.savings_rate_pct}%` : 'No income baseline'}
            />
            <StatCard
              label="Top Spending Category"
              value={monthly.highest_category?.category_name || 'None'}
              subtitle={monthly.highest_category ? `${monthly.highest_category.net_expense_inr_formatted} (${monthly.highest_category.share_pct}%)` : 'No expenses'}
            />
            <StatCard
              label="Est. Monthly Recurring"
              value={recurring?.estimated_monthly_total_inr_formatted || '₹0.00'}
              tone="teal"
              subtitle={`${pluralize(recurring?.active_count || 0, 'active pattern')} · estimate only`}
            />
          </div>

          {/* Income vs Expenses + Savings Trend */}
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
            <Card className="p-4">
              <h3 className="text-sm font-semibold text-[#0F172A] dark:text-slate-100">
                Monthly Income vs. Net Expenses
              </h3>
              <p className="mb-3 text-[11px] text-[#64748B] dark:text-slate-400">
                {pluralize(trendData.length, 'month')} with recorded data
              </p>
              {trendData.length === 0 ? (
                <EmptyState icon={<BarChart3 className="h-5 w-5" />} title="No backed data" description="Record transactions to populate this chart." />
              ) : (
                <div className="h-64 w-full">
                  <ResponsiveContainer width="100%" height="100%">
                    <BarChart data={trendData} margin={{ top: 8, right: 8, left: 4, bottom: 0 }}>
                      <CartesianGrid strokeDasharray="3 3" stroke={gridColor} vertical={false} />
                      <XAxis dataKey="month" tick={{ fontSize: 11, fill: axisColor }} stroke={gridColor} />
                      <YAxis tick={{ fontSize: 11, fill: axisColor }} stroke={gridColor} tickFormatter={(v) => `₹${Number(v).toLocaleString('en-IN')}`} width={72} />
                      <Tooltip formatter={(v: number) => `₹${Number(v).toLocaleString('en-IN', { minimumFractionDigits: 2 })}`} cursor={{ fill: cursorFill }} contentStyle={{ backgroundColor: tooltipBg, borderColor: gridColor, fontSize: 12, color: tooltipText }} itemStyle={{ color: tooltipText }} labelStyle={{ color: tooltipText, fontWeight: 600 }} />
                      <Legend wrapperStyle={{ fontSize: 11 }} />
                      <Bar isAnimationActive={false} dataKey="Income" fill="#059669" radius={[3, 3, 0, 0]} maxBarSize={32} />
                      <Bar isAnimationActive={false} dataKey="Net Expenses" fill={expenseColor} radius={[3, 3, 0, 0]} maxBarSize={32} />
                    </BarChart>
                  </ResponsiveContainer>
                </div>
              )}
            </Card>

            <Card className="p-4">
              <h3 className="text-sm font-semibold text-[#0F172A] dark:text-slate-100">
                Monthly Savings Trend
              </h3>
              <p className="mb-3 text-[11px] text-[#64748B] dark:text-slate-400">
                Income minus net expenses (negative indicates deficit month)
              </p>
              {trendData.length === 0 ? (
                <EmptyState title="No savings series" description="No transactions in selected range." />
              ) : (
                <div className="h-64 w-full">
                  <ResponsiveContainer width="100%" height="100%">
                    <AreaChart data={trendData} margin={{ top: 8, right: 8, left: 4, bottom: 0 }}>
                      <CartesianGrid strokeDasharray="3 3" stroke={gridColor} vertical={false} />
                      <XAxis dataKey="month" tick={{ fontSize: 11, fill: axisColor }} stroke={gridColor} />
                      <YAxis tick={{ fontSize: 11, fill: axisColor }} stroke={gridColor} tickFormatter={(v) => `₹${Number(v).toLocaleString('en-IN')}`} width={72} />
                      <Tooltip formatter={(v: number) => `₹${Number(v).toLocaleString('en-IN', { minimumFractionDigits: 2 })}`} cursor={{ fill: cursorFill }} contentStyle={{ backgroundColor: tooltipBg, borderColor: gridColor, fontSize: 12, color: tooltipText }} itemStyle={{ color: tooltipText }} labelStyle={{ color: tooltipText, fontWeight: 600 }} />
                      <Area isAnimationActive={false} type="monotone" dataKey="Savings" stroke="#059669" fill="#059669" fillOpacity={0.18} strokeWidth={2} />
                    </AreaChart>
                  </ResponsiveContainer>
                </div>
              )}
            </Card>
          </div>

          {/* Daily Spending + Category Donut */}
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
            <Card className="p-4 lg:col-span-2">
              <h3 className="text-sm font-semibold text-[#0F172A] dark:text-slate-100">
                Daily Net Spending ({daily?.period})
              </h3>
              <p className="mb-3 text-[11px] text-[#64748B] dark:text-slate-400">
                Total for period: {formatPaiseINR(daily?.total_net_expense_paise)}
              </p>
              {dailyData.every((d) => d['Net Expense'] === 0) ? (
                <EmptyState title="No daily expenses" description="No net expense entries recorded for this period." />
              ) : (
                <div className="h-64 w-full">
                  <ResponsiveContainer width="100%" height="100%">
                    <BarChart data={dailyData} margin={{ top: 8, right: 8, left: 4, bottom: 0 }}>
                      <CartesianGrid strokeDasharray="3 3" stroke={gridColor} vertical={false} />
                      <XAxis dataKey="label" tick={{ fontSize: 10, fill: axisColor }} stroke={gridColor} interval="preserveStartEnd" />
                      <YAxis tick={{ fontSize: 11, fill: axisColor }} stroke={gridColor} tickFormatter={(v) => `₹${Number(v).toLocaleString('en-IN')}`} width={68} />
                      <Tooltip formatter={(v: number) => `₹${Number(v).toLocaleString('en-IN', { minimumFractionDigits: 2 })}`} cursor={{ fill: cursorFill }} contentStyle={{ backgroundColor: tooltipBg, borderColor: gridColor, fontSize: 12, color: tooltipText }} itemStyle={{ color: tooltipText }} labelStyle={{ color: tooltipText, fontWeight: 600 }} />
                      <Bar isAnimationActive={false} dataKey="Net Expense" fill="#0F766E" radius={[2, 2, 0, 0]} maxBarSize={20} />
                    </BarChart>
                  </ResponsiveContainer>
                </div>
              )}
            </Card>

            <Card className="p-4">
              <div className="mb-2 flex items-baseline justify-between gap-2">
                <div>
                  <h3 className="text-sm font-semibold text-[#0F172A] dark:text-slate-100">
                    Category Distribution
                  </h3>
                  <p className="text-[11px] text-[#64748B] dark:text-slate-400">
                    {formatMonthLabel(effectiveMonth)} · Total net:{' '}
                    <span className="font-medium tabular-nums text-[#0F172A] dark:text-slate-200">
                      {formatPaiseINR(catReconciled.totalNetPaise)}
                    </span>
                  </p>
                </div>
                <span className="text-[10px] text-[#64748B] dark:text-slate-400">
                  {monthly.categories.length} cat.
                </span>
              </div>
              {monthly.categories.length === 0 ? (
                <EmptyState title="No categories" description="No expenses recorded." />
              ) : !catReconciled.canUseDonut ? (
                <div className="space-y-2 text-xs">
                  <p className="rounded bg-amber-50 px-2.5 py-1.5 text-[11px] text-amber-900 dark:bg-amber-950/40 dark:text-amber-200">
                    Refunds offset expenses this month; showing net category amounts instead of a donut chart.
                  </p>
                  {monthly.categories.map((c) => (
                    <button
                      key={c.category_slug}
                      type="button"
                      onClick={() => onSelectCategory?.(c.category_slug)}
                      className="flex w-full items-center justify-between rounded px-2 py-1 hover:bg-slate-50 dark:hover:bg-slate-800"
                    >
                      <span className="truncate">{c.category_name}</span>
                      <span className={`tabular-nums font-medium ${c.net_expense_paise < 0 ? 'text-[#059669]' : ''}`}>
                        {c.net_expense_inr_formatted}
                      </span>
                    </button>
                  ))}
                </div>
              ) : (
                <>
                  <div className="h-44 w-full">
                    <ResponsiveContainer width="100%" height="100%">
                      <PieChart>
                        <Pie
                          isAnimationActive={false}
                          data={catReconciled.slices}
                          dataKey="value"
                          nameKey="name"
                          innerRadius={40}
                          outerRadius={68}
                          paddingAngle={2}
                          onClick={(e) => {
                            if (e?.slug) onSelectCategory?.(e.slug)
                            else if (e?.groupedSlugs?.length) onSelectCategory?.(e.groupedSlugs)
                          }}
                          className="cursor-pointer"
                        >
                          {catReconciled.slices.map((entry, idx) => (
                            <Cell key={entry.key} fill={palette[idx % palette.length]} />
                          ))}
                        </Pie>
                        <Tooltip formatter={(v: number) => `₹${Number(v).toLocaleString('en-IN', { minimumFractionDigits: 2 })}`} cursor={{ fill: cursorFill }} contentStyle={{ backgroundColor: tooltipBg, borderColor: gridColor, fontSize: 12, color: tooltipText }} itemStyle={{ color: tooltipText }} labelStyle={{ color: tooltipText, fontWeight: 600 }} />
                      </PieChart>
                    </ResponsiveContainer>
                  </div>
                  <div className="mt-2 space-y-1 text-xs">
                    {catReconciled.slices.map((c, idx) => (
                      <button
                        key={c.key}
                        type="button"
                        onClick={() => onSelectCategory?.(c.slug ?? c.groupedSlugs)}
                        className="flex w-full items-center justify-between gap-2 rounded px-2 py-1 hover:bg-slate-50 dark:hover:bg-slate-800"
                      >
                        <span className="flex items-center gap-2 truncate">
                          <span className="h-2.5 w-2.5 shrink-0 rounded-sm" style={{ backgroundColor: palette[idx % palette.length] }} />
                          <span className="truncate">{c.name}</span>
                        </span>
                        <span className="shrink-0 tabular-nums font-medium">
                          {c.formatted} ({c.share}%)
                        </span>
                      </button>
                    ))}
                  </div>
                </>
              )}
            </Card>
          </div>

          {/* Budget vs Actual + Merchant Rankings */}
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
            <Card className="p-4">
              <h3 className="text-sm font-semibold text-[#0F172A] dark:text-slate-100">
                Budget vs. Actual Expenditure
              </h3>
              <p className="mb-3 text-[11px] text-[#64748B] dark:text-slate-400">
                Configured category limits for {effectiveMonth}
              </p>
              {budgetVsActual.length === 0 ? (
                <EmptyState title="No budgets configured" description="Set category budgets to compare against actual spending." />
              ) : (
                <div className="h-64 w-full">
                  <ResponsiveContainer width="100%" height="100%">
                    <BarChart data={budgetVsActual} margin={{ top: 8, right: 8, left: 4, bottom: 16 }}>
                      <CartesianGrid strokeDasharray="3 3" stroke={gridColor} vertical={false} />
                      <XAxis dataKey="name" tick={{ fontSize: 10, fill: axisColor }} stroke={gridColor} interval={0} angle={-15} textAnchor="end" height={44} />
                      <YAxis tick={{ fontSize: 11, fill: axisColor }} stroke={gridColor} tickFormatter={(v) => `₹${Number(v).toLocaleString('en-IN')}`} width={68} />
                      <Tooltip formatter={(v: number) => `₹${Number(v).toLocaleString('en-IN', { minimumFractionDigits: 2 })}`} cursor={{ fill: cursorFill }} contentStyle={{ backgroundColor: tooltipBg, borderColor: gridColor, fontSize: 12, color: tooltipText }} itemStyle={{ color: tooltipText }} labelStyle={{ color: tooltipText, fontWeight: 600 }} />
                      <Legend wrapperStyle={{ fontSize: 11 }} />
                      <Bar isAnimationActive={false} dataKey="Budget" fill="#64748B" radius={[2, 2, 0, 0]} maxBarSize={24} />
                      <Bar isAnimationActive={false} dataKey="Actual" fill="#059669" radius={[2, 2, 0, 0]} maxBarSize={24} />
                    </BarChart>
                  </ResponsiveContainer>
                </div>
              )}
            </Card>

            <Card className="p-4">
              <h3 className="text-sm font-semibold text-[#0F172A] dark:text-slate-100">
                Top Merchants by Net Spending
              </h3>
              <p className="mb-3 text-[11px] text-[#64748B] dark:text-slate-400">
                Period: {merchants?.period} · {merchants?.total_merchants || 0} merchant(s)
              </p>
              {!merchants || merchants.merchants.length === 0 ? (
                <EmptyState title="No merchant spending" description="Expense merchants will rank here once recorded." />
              ) : (
                <div className="overflow-x-auto">
                  <table className="w-full text-left text-xs">
                    <thead className="border-b border-[#E2E8F0] text-[11px] uppercase text-[#64748B] dark:border-[#273449] dark:text-slate-400">
                      <tr>
                        <th className="py-2 pr-2 font-medium">Merchant</th>
                        <th className="py-2 pr-2 font-medium">Txns</th>
                        <th className="py-2 pr-2 text-right font-medium">Net</th>
                        <th className="py-2 text-right font-medium">Share</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                      {merchants.merchants.slice(0, 8).map((m) => (
                        <tr key={m.merchant}>
                          <td className="py-2 pr-2">
                            <p className="font-medium text-[#0F172A] dark:text-slate-100">{m.merchant}</p>
                            <p className="text-[10px] text-[#64748B] dark:text-slate-400">{m.category_name}</p>
                          </td>
                          <td className="py-2 pr-2 tabular-nums text-[#64748B] dark:text-slate-400">
                            {m.transaction_count}
                          </td>
                          <td className="py-2 pr-2 text-right font-semibold tabular-nums text-[#0F172A] dark:text-slate-100">
                            {m.net_expense_inr_formatted}
                          </td>
                          <td className="py-2 text-right">
                            <Badge variant="neutral">{m.share_pct}%</Badge>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </Card>
          </div>
        </>
      )}
    </div>
  )
}
