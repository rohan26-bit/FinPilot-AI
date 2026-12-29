// Copyright (C) 2026 Rohan Vitthal Kadam
// SPDX-License-Identifier: AGPL-3.0-only

import { useEffect, useState } from 'react'
import {
  AlertTriangle,
  ArrowDownRight,
  ArrowRight,
  ArrowUpRight,
  Bell,
  Bot,
  FileBarChart2,
  PieChart as PieIcon,
  Plus,
  Receipt,
  Repeat,
  TrendingUp,
  Wallet,
} from 'lucide-react'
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
import type { RouteId } from '../router'
import { useTheme } from '../theme'
import type { DashboardPayload } from '../types'
import {
  Badge,
  Card,
  EmptyState,
  LoadingBlock,
  PageHeader,
  StatCard,
  buildReconciledCategorySlices,
  formatDateReadable,
  formatExpenseDeltaLabel,
  formatMonthLabel,
  formatPaiseINR,
  formatSavingsDeltaLabel,
  formatShortMonthLabel,
  pluralize,
} from './ui'

interface DashboardViewProps {
  month: string
  onMonthChange: (month: string) => void
  onNavigate: (
    route: Exclude<RouteId, 'not-found'>,
    opts?: { categorySlug?: string; categorySlugs?: string[]; openAdd?: boolean; txType?: 'expense' | 'income'; prompt?: string }
  ) => void
}

const CHART_COLORS = ['#059669', '#0F172A', '#0F766E', '#64748B', '#D97706', '#0284C7', '#7C3AED']

export function DashboardView({ month, onNavigate }: DashboardViewProps) {
  const { resolvedTheme } = useTheme()
  const [data, setData] = useState<DashboardPayload | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  const gridColor = resolvedTheme === 'dark' ? '#273449' : '#E2E8F0'
  const axisColor = resolvedTheme === 'dark' ? '#94A3B8' : '#64748B'
  const expenseBarColor = resolvedTheme === 'dark' ? '#60A5FA' : '#0F172A'
  const expenseLineColor = resolvedTheme === 'dark' ? '#F59E0B' : '#B45309'
  const tooltipText = resolvedTheme === 'dark' ? '#F1F5F9' : '#0F172A'
  const cursorFill = resolvedTheme === 'dark' ? 'rgba(148, 163, 184, 0.12)' : 'rgba(15, 23, 42, 0.05)'
  const chartPalette =
    resolvedTheme === 'dark'
      ? ['#10B981', '#60A5FA', '#14B8A6', '#F59E0B', '#38BDF8', '#A78BFA', '#94A3B8']
      : CHART_COLORS

  useEffect(() => {
    let active = true
    setLoading(true)
    setError(null)
    api
      .getDashboard(month)
      .then((res) => {
        if (active) setData(res)
      })
      .catch((err) => {
        if (active) setError(err instanceof ApiError ? err.message : 'Unable to load dashboard.')
      })
      .finally(() => {
        if (active) setLoading(false)
      })
    return () => {
      active = false
    }
  }, [month])

  if (loading) return <LoadingBlock rows={4} />
  if (error) {
    return (
      <EmptyState
        icon={<AlertTriangle className="h-6 w-6 text-[#DC2626]" />}
        title="Could not load financial overview"
        description={error}
      />
    )
  }
  if (!data) return null

  const ms = data.monthly_summary
  const bs = data.budget_summary
  const ov = data.overview_metrics
  const comp = data.comparison
  const alerts = data.budget_alerts?.alerts || []
  const upcoming = data.upcoming_recurring?.upcoming || []
  const unusualItems = data.unusual_summary?.flagged_transactions || []
  const latestUnusualTx =
    data.unusual_summary?.latest_transaction_finding ??
    unusualItems.find((f) => f.finding_scope !== 'monthly' && f.occurred_on) ??
    null

  const trendSeries = (ov?.monthly_series || []).map((pt) => ({
    month: formatShortMonthLabel(pt.month),
    fullMonth: formatShortMonthLabel(pt.month),
    Income: Number((pt.total_income_paise / 100).toFixed(2)),
    'Net Expenses': Number((pt.net_expense_paise / 100).toFixed(2)),
    Savings: Number((pt.net_savings_paise / 100).toFixed(2)),
  }))

  const catReconciled = buildReconciledCategorySlices(ms.categories, 6)
  const budgetPct =
    bs.total_limit_paise > 0
      ? Math.round((bs.total_budgeted_net_spent_paise * 10000) / bs.total_limit_paise) / 100
      : null

  const expenseDeltaText = formatExpenseDeltaLabel(comp)
  const savingsDeltaText = formatSavingsDeltaLabel(comp)
  const isPartial = Boolean(comp.is_partial_month_b)

  function drillCategory(slice: { slug: string | null; groupedSlugs: string[] }) {
    if (slice.slug) {
      onNavigate('transactions', { categorySlug: slice.slug })
    } else if (slice.groupedSlugs.length > 0) {
      onNavigate('transactions', { categorySlugs: slice.groupedSlugs })
    }
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title="Financial Overview"
        description={
          isPartial
            ? `${formatMonthLabel(month)} (month-to-date, ${comp.month_b_days_elapsed} of ${comp.month_b_calendar_days} days) · Compared against full ${formatShortMonthLabel(data.previous_month)}`
            : `${formatMonthLabel(month)} · Personal spending, savings, and budget summary in INR`
        }
      />

      {/* Primary KPI Summary Row */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <StatCard
          label="Recorded Balance (All-Time)"
          value={ov?.lifetime_recorded_balance_inr_formatted ?? ms.net_balance_inr_formatted}
          subtitle="All-time ledger total · not a bank balance"
          icon={<Wallet className="h-4 w-4" />}
          onClick={() => onNavigate('transactions')}
        />
        <StatCard
          label="Monthly Income"
          value={ms.total_income_inr_formatted}
          subtitle={`${formatMonthLabel(month)} credits`}
          tone="emerald"
          icon={<ArrowUpRight className="h-4 w-4 text-[#059669]" />}
          onClick={() => onNavigate('transactions')}
        />
        <StatCard
          label="Monthly Net Expenses"
          value={ms.net_expense_inr_formatted}
          subtitle={
            ms.total_refund_paise > 0
              ? `After ${ms.total_refund_inr_formatted} refunds · ${expenseDeltaText}`
              : expenseDeltaText
          }
          icon={<ArrowDownRight className="h-4 w-4" />}
          onClick={() => onNavigate('analytics')}
        />
        <StatCard
          label="Monthly Savings"
          value={ms.net_balance_inr_formatted}
          subtitle={
            ms.savings_rate_pct !== null
              ? `Rate ${ms.savings_rate_pct}% · ${savingsDeltaText}`
              : savingsDeltaText
          }
          tone={ms.net_balance_paise >= 0 ? 'teal' : 'red'}
          icon={<TrendingUp className="h-4 w-4" />}
          onClick={() => onNavigate('reports')}
        />
      </div>

      {/* Quick Actions Strip */}
      <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-3 lg:grid-cols-6">
        {[
          { label: 'Add Expense', icon: Plus, action: () => onNavigate('transactions', { openAdd: true, txType: 'expense' }) },
          { label: 'Add Income', icon: ArrowUpRight, action: () => onNavigate('transactions', { openAdd: true, txType: 'income' }) },
          { label: 'Upload Receipt', icon: Receipt, action: () => onNavigate('receipts') },
          { label: 'Ask FinPilot', icon: Bot, action: () => onNavigate('assistant', { prompt: 'Prepare my monthly financial report.' }) },
          { label: 'Create Budget', icon: PieIcon, action: () => onNavigate('budgets') },
          { label: 'Generate Report', icon: FileBarChart2, action: () => onNavigate('reports') },
        ].map((q) => {
          const Icon = q.icon
          return (
            <button
              key={q.label}
              type="button"
              onClick={q.action}
              className="flex items-center justify-center gap-1.5 rounded-md border border-[#E2E8F0] bg-white px-3 py-2 text-xs font-medium text-[#0F172A] transition hover:border-[#059669] hover:text-[#059669] dark:border-[#273449] dark:bg-[#111827] dark:text-slate-200 dark:hover:border-emerald-500 dark:hover:text-emerald-400"
            >
              <Icon className="h-3.5 w-3.5 shrink-0" />
              <span className="truncate">{q.label}</span>
            </button>
          )
        })}
      </div>

      {/* Charts Row: Income vs Expense & Category Breakdown */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
        <Card className="p-4 lg:col-span-2">
          <div className="mb-3 flex items-center justify-between gap-2">
            <div>
              <h3 className="text-sm font-semibold text-[#0F172A] dark:text-slate-100">
                Income vs. Net Expenses
              </h3>
              <p className="text-[11px] text-[#64748B] dark:text-slate-400">
                {trendSeries.length > 0
                  ? `${pluralize(trendSeries.length, 'month')} of history ending ${formatShortMonthLabel(month)}`
                  : 'No historical trend data recorded yet'}
              </p>
            </div>
            <button
              type="button"
              onClick={() => onNavigate('analytics')}
              className="inline-flex shrink-0 items-center gap-1 text-xs font-medium text-[#0F766E] hover:underline dark:text-teal-400"
            >
              Deep Analytics
              <ArrowRight className="h-3 w-3" />
            </button>
          </div>
          {trendSeries.length === 0 ? (
            <EmptyState
              title="No trend history yet"
              description="Add transactions across calendar months to visualize income versus spending trends."
            />
          ) : (
            <div className="h-64 w-full" aria-label="Income versus net expense bar chart">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={trendSeries} margin={{ top: 8, right: 8, left: 4, bottom: 0 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke={gridColor} vertical={false} />
                  <XAxis dataKey="fullMonth" tick={{ fontSize: 11, fill: axisColor }} stroke={gridColor} />
                  <YAxis
                    tick={{ fontSize: 11, fill: axisColor }}
                    stroke={gridColor}
                    tickFormatter={(v) => `₹${Number(v).toLocaleString('en-IN')}`}
                    width={72}
                  />
                  <Tooltip
                    cursor={{ fill: cursorFill }}
                    formatter={(val: number) => `₹${Number(val).toLocaleString('en-IN', { minimumFractionDigits: 2 })}`}
                    contentStyle={{
                      backgroundColor: resolvedTheme === 'dark' ? '#1E293B' : '#FFFFFF',
                      borderColor: gridColor,
                      borderRadius: 6,
                      fontSize: 12,
                      color: tooltipText,
                    }}
                    itemStyle={{ color: tooltipText }}
                    labelStyle={{ color: tooltipText, fontWeight: 600 }}
                  />
                  <Legend wrapperStyle={{ fontSize: 11 }} />
                  <Bar isAnimationActive={false} dataKey="Income" fill="#059669" radius={[3, 3, 0, 0]} maxBarSize={36} />
                  <Bar isAnimationActive={false} dataKey="Net Expenses" fill={expenseBarColor} radius={[3, 3, 0, 0]} maxBarSize={36} />
                </BarChart>
              </ResponsiveContainer>
            </div>
          )}
        </Card>

        <Card className="p-4">
          <div className="mb-3 flex items-baseline justify-between gap-2">
            <div>
              <h3 className="text-sm font-semibold text-[#0F172A] dark:text-slate-100">
                Category Breakdown
              </h3>
              <p className="text-[11px] text-[#64748B] dark:text-slate-400">
                Total net: <span className="font-medium tabular-nums text-[#0F172A] dark:text-slate-200">{formatPaiseINR(catReconciled.totalNetPaise)}</span>
              </p>
            </div>
            <span className="text-[10px] text-[#64748B] dark:text-slate-400">
              {ms.categories.length} cat.
            </span>
          </div>
          {ms.categories.length === 0 ? (
            <EmptyState
              title="No expenses this month"
              description="Expense categories appear here once recorded."
            />
          ) : !catReconciled.canUseDonut ? (
            <div className="space-y-2.5 text-xs">
              <p className="rounded bg-amber-50 px-2.5 py-1.5 text-[11px] text-amber-900 dark:bg-amber-950/40 dark:text-amber-200">
                Refunds offset spending this month; showing net category ledger instead of a donut chart.
              </p>
              {ms.categories.map((c) => (
                <button
                  key={c.category_slug}
                  type="button"
                  onClick={() => onNavigate('transactions', { categorySlug: c.category_slug })}
                  className="flex w-full items-center justify-between rounded px-2 py-1 hover:bg-slate-50 dark:hover:bg-slate-800"
                >
                  <span className="truncate font-medium">{c.category_name}</span>
                  <span className={`tabular-nums font-semibold ${c.net_expense_paise < 0 ? 'text-[#059669]' : ''}`}>
                    {c.net_expense_inr_formatted}
                  </span>
                </button>
              ))}
            </div>
          ) : (
            <div className="space-y-3">
              <div className="h-44 w-full" aria-label="Complete reconciled category spending donut chart">
                <ResponsiveContainer width="100%" height="100%">
                  <PieChart>
                    <Pie
                      isAnimationActive={false}
                      data={catReconciled.slices}
                      dataKey="value"
                      nameKey="name"
                      innerRadius={44}
                      outerRadius={70}
                      paddingAngle={2}
                      onClick={(entry) => {
                        if (entry?.groupedSlugs) drillCategory(entry)
                      }}
                      className="cursor-pointer"
                    >
                      {catReconciled.slices.map((entry, idx) => (
                        <Cell key={entry.key} fill={chartPalette[idx % chartPalette.length]} />
                      ))}
                    </Pie>
                    <Tooltip
                      formatter={(val: number, name: string) => [
                        `₹${Number(val).toLocaleString('en-IN', { minimumFractionDigits: 2 })}`,
                        name,
                      ]}
                      contentStyle={{
                        backgroundColor: resolvedTheme === 'dark' ? '#1E293B' : '#FFFFFF',
                        borderColor: gridColor,
                        borderRadius: 6,
                        fontSize: 12,
                        color: tooltipText,
                      }}
                      itemStyle={{ color: tooltipText }}
                      labelStyle={{ color: tooltipText, fontWeight: 600 }}
                    />
                  </PieChart>
                </ResponsiveContainer>
              </div>
              <div className="space-y-1">
                {catReconciled.slices.map((c, idx) => (
                  <button
                    key={c.key}
                    type="button"
                    onClick={() => drillCategory(c)}
                    className="flex w-full items-center justify-between gap-2 rounded px-2 py-1 text-left text-xs hover:bg-slate-50 dark:hover:bg-slate-800"
                  >
                    <span className="flex items-center gap-2 truncate">
                      <span
                        className="h-2.5 w-2.5 shrink-0 rounded-sm"
                        style={{ backgroundColor: chartPalette[idx % chartPalette.length] }}
                      />
                      <span className="truncate text-[#0F172A] dark:text-slate-200">{c.name}</span>
                    </span>
                    <span className="shrink-0 font-medium tabular-nums text-[#0F172A] dark:text-slate-100">
                      {c.formatted}{' '}
                      <span className="text-[10px] font-normal text-[#64748B] dark:text-slate-400">
                        ({c.share}%)
                      </span>
                    </span>
                  </button>
                ))}
              </div>
            </div>
          )}
        </Card>
      </div>

      {/* Spending Trend + Budget Utilization */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <Card className="p-4">
          <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
            <h3 className="text-sm font-semibold text-[#0F172A] dark:text-slate-100">
              Savings & Spending Trajectory
            </h3>
            <span className="text-[11px] text-[#64748B] dark:text-slate-400 tabular-nums">{expenseDeltaText}</span>
          </div>
          {trendSeries.length === 0 ? (
            <p className="py-10 text-center text-xs text-[#64748B] dark:text-slate-400">
              Record transactions across months to unlock trajectory curves.
            </p>
          ) : (
            <div className="h-56 w-full">
              <ResponsiveContainer width="100%" height="100%">
                <AreaChart data={trendSeries} margin={{ top: 8, right: 8, left: 4, bottom: 0 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke={gridColor} vertical={false} />
                  <XAxis dataKey="fullMonth" tick={{ fontSize: 11, fill: axisColor }} stroke={gridColor} />
                  <YAxis
                    tick={{ fontSize: 11, fill: axisColor }}
                    stroke={gridColor}
                    tickFormatter={(v) => `₹${Number(v).toLocaleString('en-IN')}`}
                    width={72}
                  />
                  <Tooltip
                    cursor={{ fill: cursorFill }}
                    formatter={(val: number) => `₹${Number(val).toLocaleString('en-IN', { minimumFractionDigits: 2 })}`}
                    contentStyle={{
                      backgroundColor: resolvedTheme === 'dark' ? '#1E293B' : '#FFFFFF',
                      borderColor: gridColor,
                      borderRadius: 6,
                      fontSize: 12,
                      color: tooltipText,
                    }}
                    itemStyle={{ color: tooltipText }}
                    labelStyle={{ color: tooltipText, fontWeight: 600 }}
                  />
                  <Legend wrapperStyle={{ fontSize: 11 }} />
                  <Area
                    isAnimationActive={false}
                    type="monotone"
                    dataKey="Savings"
                    stroke="#10B981"
                    fill="#10B981"
                    fillOpacity={0.14}
                    strokeWidth={2.2}
                  />
                  <Area
                    isAnimationActive={false}
                    type="monotone"
                    dataKey="Net Expenses"
                    stroke={expenseLineColor}
                    strokeDasharray="5 3"
                    fill={expenseLineColor}
                    fillOpacity={0.07}
                    strokeWidth={2.2}
                  />
                </AreaChart>
              </ResponsiveContainer>
            </div>
          )}
        </Card>

        <Card className="p-4">
          <div className="mb-3 flex items-center justify-between gap-2">
            <div>
              <h3 className="text-sm font-semibold text-[#0F172A] dark:text-slate-100">
                Budget Utilization ({bs.budgets.length})
              </h3>
              <p className="text-[11px] text-[#64748B] dark:text-slate-400">
                {budgetPct !== null
                  ? `${bs.total_budgeted_net_spent_inr_formatted} of ${bs.total_limit_inr_formatted} (${budgetPct.toFixed(1)}%)`
                  : 'No monthly budgets set for this period'}
              </p>
            </div>
            <button
              type="button"
              onClick={() => onNavigate('budgets')}
              className="inline-flex shrink-0 items-center gap-1 text-xs font-medium text-[#0F766E] hover:underline dark:text-teal-400"
            >
              View All ({bs.budgets.length})
              <ArrowRight className="h-3 w-3" />
            </button>
          </div>
          {bs.budgets.length === 0 ? (
            <EmptyState
              title="No budgets configured"
              description="Create monthly category budgets to monitor thresholds and overruns."
              action={
                <button
                  type="button"
                  onClick={() => onNavigate('budgets')}
                  className="rounded-md bg-[#0F172A] px-3 py-1.5 text-xs font-medium text-white dark:bg-[#059669]"
                >
                  Create Budget
                </button>
              }
            />
          ) : (
            <div className="space-y-2.5">
              {bs.budgets.map((b) => {
                const pct = Number(b.utilization_pct)
                const barCls =
                  b.status === 'over_budget'
                    ? 'bg-[#DC2626]'
                    : b.status === 'near_limit'
                      ? 'bg-[#D97706]'
                      : 'bg-[#059669]'
                return (
                  <button
                    key={b.id}
                    type="button"
                    onClick={() => onNavigate('budgets')}
                    className="block w-full text-left group"
                  >
                    <div className="flex items-center justify-between gap-2 text-xs">
                      <span className="truncate font-medium text-[#0F172A] group-hover:text-[#059669] dark:text-slate-200">
                        {b.category_name}
                      </span>
                      <span className="shrink-0 tabular-nums text-[#64748B] dark:text-slate-400">
                        {b.net_spent_inr_formatted} / {b.limit_inr_formatted}{' '}
                        <span
                          className={
                            b.status === 'over_budget'
                              ? 'font-semibold text-[#DC2626] dark:text-red-400'
                              : ''
                          }
                        >
                          ({pct.toFixed(1)}%)
                        </span>
                      </span>
                    </div>
                    <div className="mt-1 h-2 w-full overflow-hidden rounded-full bg-slate-100 dark:bg-slate-800">
                      <div
                        className={`h-full rounded-full ${barCls}`}
                        style={{ width: `${Math.min(pct, 100)}%` }}
                      />
                    </div>
                  </button>
                )
              })}
            </div>
          )}
        </Card>
      </div>

      {/* Bottom Operational Widgets: Recent Txns + Upcoming + Alerts/Unusual */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
        <Card className="p-4 lg:col-span-2">
          <div className="mb-3 flex items-center justify-between">
            <h3 className="text-sm font-semibold text-[#0F172A] dark:text-slate-100">
              Recent Transactions
            </h3>
            <button
              type="button"
              onClick={() => onNavigate('transactions')}
              className="inline-flex items-center gap-1 text-xs font-medium text-[#0F766E] hover:underline dark:text-teal-400"
            >
              View All
              <ArrowRight className="h-3 w-3" />
            </button>
          </div>
          {data.recent_transactions.length === 0 ? (
            <p className="py-8 text-center text-xs text-[#64748B] dark:text-slate-400">
              No transactions recorded for {formatMonthLabel(month)}.
            </p>
          ) : (
            <>
              {/* Desktop Table */}
              <div className="hidden overflow-x-auto sm:block">
                <table className="w-full text-left text-xs">
                  <thead className="border-b border-[#E2E8F0] text-[11px] uppercase text-[#64748B] dark:border-[#273449] dark:text-slate-400">
                    <tr>
                      <th className="py-2 pr-3 font-medium">Date</th>
                      <th className="py-2 pr-3 font-medium">Merchant</th>
                      <th className="py-2 pr-3 font-medium">Category</th>
                      <th className="py-2 text-right font-medium">Amount</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                    {data.recent_transactions.slice(0, 6).map((t) => (
                      <tr key={t.id} className="hover:bg-slate-50/70 dark:hover:bg-slate-800/40">
                        <td className="whitespace-nowrap py-2.5 pr-3 text-[#64748B] tabular-nums dark:text-slate-400">
                          {formatDateReadable(t.occurred_on)}
                        </td>
                        <td className="max-w-[220px] truncate py-2.5 pr-3 font-medium text-[#0F172A] dark:text-slate-100">
                          {t.merchant || t.description || '—'}
                        </td>
                        <td className="py-2.5 pr-3">
                          <Badge variant="neutral">{t.category_name}</Badge>
                        </td>
                        <td
                          className={`whitespace-nowrap py-2.5 text-right font-semibold tabular-nums ${
                            t.tx_type === 'income'
                              ? 'text-[#059669] dark:text-emerald-400'
                              : t.tx_type === 'refund'
                                ? 'text-[#0F766E] dark:text-teal-400'
                                : 'text-[#0F172A] dark:text-slate-100'
                          }`}
                        >
                          {t.tx_type === 'income' || t.tx_type === 'refund' ? '+' : ''}
                          {t.amount_inr_formatted}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              {/* Mobile Cards — zero amount clipping */}
              <div className="divide-y divide-slate-100 sm:hidden dark:divide-slate-800">
                {data.recent_transactions.slice(0, 6).map((t) => (
                  <div key={t.id} className="flex items-start justify-between gap-3 py-2.5">
                    <div className="min-w-0 flex-1">
                      <p className="truncate text-xs font-medium text-[#0F172A] dark:text-slate-100">
                        {t.merchant || t.description || '—'}
                      </p>
                      <p className="mt-0.5 text-[11px] text-[#64748B] dark:text-slate-400">
                        {formatDateReadable(t.occurred_on)} · {t.category_name} · <span className="capitalize">{t.tx_type}</span>
                      </p>
                    </div>
                    <p
                      className={`shrink-0 whitespace-nowrap text-xs font-semibold tabular-nums ${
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
                ))}
              </div>
            </>
          )}
        </Card>

        <div className="space-y-4">
          <Card className="p-4">
            <div className="mb-2.5 flex items-center justify-between">
              <h3 className="flex items-center gap-1.5 text-xs font-semibold text-[#0F172A] dark:text-slate-100">
                <Repeat className="h-3.5 w-3.5 text-[#0F766E]" />
                Upcoming Payments (30d Est.)
              </h3>
              <button
                type="button"
                onClick={() => onNavigate('recurring')}
                className="text-[11px] font-medium text-[#0F766E] hover:underline dark:text-teal-400"
              >
                Review
              </button>
            </div>
            {upcoming.length === 0 ? (
              <p className="text-xs text-[#64748B] dark:text-slate-400">
                No recurring payments expected within 30 days.
              </p>
            ) : (
              <div className="space-y-2">
                {upcoming.slice(0, 3).map((u) => (
                  <div key={u.candidate_key} className="flex items-center justify-between gap-2 text-xs">
                    <div className="min-w-0">
                      <p className="truncate font-medium text-[#0F172A] dark:text-slate-100">{u.merchant}</p>
                      <p className="text-[10px] text-[#64748B] dark:text-slate-400">Est. {formatDateReadable(u.estimated_next_date)}</p>
                    </div>
                    <span className="shrink-0 font-semibold tabular-nums text-[#0F172A] dark:text-slate-100">
                      {u.typical_amount_inr_formatted}
                    </span>
                  </div>
                ))}
              </div>
            )}
          </Card>

          <Card className="p-4">
            <div className="mb-2.5 flex items-center justify-between">
              <h3 className="flex items-center gap-1.5 text-xs font-semibold text-[#0F172A] dark:text-slate-100">
                <Bell className="h-3.5 w-3.5 text-[#D97706]" />
                Alerts & Unusual Review
              </h3>
              <button
                type="button"
                onClick={() => onNavigate(alerts.length > 0 ? 'notifications' : 'unusual')}
                className="text-[11px] font-medium text-[#0F766E] hover:underline dark:text-teal-400"
              >
                Inspect
              </button>
            </div>
            <div className="space-y-2 text-xs">
              <button
                type="button"
                onClick={() => onNavigate('notifications')}
                className="flex w-full items-center justify-between rounded bg-slate-50 px-2.5 py-2 hover:bg-slate-100 dark:bg-slate-800/70 dark:hover:bg-slate-800"
              >
                <span className="text-[#0F172A] dark:text-slate-200">Active budget alerts</span>
                <Badge variant={alerts.length > 0 ? 'amber' : 'emerald'}>{alerts.length}</Badge>
              </button>
              <button
                type="button"
                onClick={() => onNavigate('unusual')}
                className="flex w-full items-center justify-between rounded bg-slate-50 px-2.5 py-2 hover:bg-slate-100 dark:bg-slate-800/70 dark:hover:bg-slate-800"
              >
                <span className="text-[#0F172A] dark:text-slate-200">Unusual spending items</span>
                <Badge variant={unusualItems.length > 0 ? 'amber' : 'neutral'}>
                  {unusualItems.length}
                </Badge>
              </button>
              {latestUnusualTx && (
                <p className="text-[10px] text-[#64748B] dark:text-slate-400">
                  Latest flagged transaction: {latestUnusualTx.merchant || latestUnusualTx.category_name} ·{' '}
                  <span className="tabular-nums font-medium">{formatPaiseINR(latestUnusualTx.amount_paise)}</span>{' '}
                  ({formatDateReadable(latestUnusualTx.occurred_on)}).
                </p>
              )}
            </div>
          </Card>
        </div>
      </div>
    </div>
  )
}
