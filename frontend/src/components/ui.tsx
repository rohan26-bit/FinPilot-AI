// Copyright (C) 2026 Rohan Vitthal Kadam
// SPDX-License-Identifier: AGPL-3.0-only

import { Component, type ErrorInfo, type ReactNode } from 'react'
import { AlertTriangle } from 'lucide-react'

export function currentMonthIST(): string {
  const parts = new Intl.DateTimeFormat('en-CA', {
    timeZone: 'Asia/Kolkata',
    year: 'numeric',
    month: '2-digit',
  }).formatToParts(new Date())
  const y = parts.find((p) => p.type === 'year')?.value ?? '2026'
  const m = parts.find((p) => p.type === 'month')?.value ?? '12'
  return `${y}-${m}`
}

export function currentDateIST(): string {
  return new Date().toLocaleDateString('en-CA', { timeZone: 'Asia/Kolkata' })
}

export function formatPaiseINR(paise: number | null | undefined): string {
  const num = Number(paise ?? 0) / 100
  return new Intl.NumberFormat('en-IN', {
    style: 'currency',
    currency: 'INR',
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  }).format(num)
}

export function formatDateTimeIST(iso: string | null | undefined): string {
  if (!iso) return '—'
  const dt = new Date(iso)
  if (Number.isNaN(dt.getTime())) return iso
  return dt.toLocaleString('en-IN', {
    timeZone: 'Asia/Kolkata',
    day: '2-digit',
    month: 'short',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  })
}

export function formatMonthLabel(ym: string): string {
  if (!ym || !/^\d{4}-\d{2}$/.test(ym)) return ym
  const [y, m] = ym.split('-').map(Number)
  return new Date(Date.UTC(y, m - 1, 15)).toLocaleDateString('en-IN', {
    month: 'long',
    year: 'numeric',
    timeZone: 'UTC',
  })
}

export function formatShortMonthLabel(ym: string): string {
  if (!ym || !/^\d{4}-\d{2}$/.test(ym)) return ym
  const [y, m] = ym.split('-').map(Number)
  return new Date(Date.UTC(y, m - 1, 15)).toLocaleDateString('en-IN', {
    month: 'short',
    year: 'numeric',
    timeZone: 'UTC',
  })
}

export function formatDateReadable(iso: string | null | undefined): string {
  if (!iso) return '—'
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso)
  if (!m) return iso
  const dt = new Date(Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3])))
  return dt.toLocaleDateString('en-IN', {
    day: 'numeric',
    month: 'short',
    year: 'numeric',
    timeZone: 'UTC',
  })
}

export function formatSourceLabel(source: string | null | undefined): string {
  const s = (source || 'manual').trim().toLowerCase()
  if (s === 'seed') return 'Demo Data'
  if (s === 'receipt') return 'Receipt'
  if (s === 'manual') return 'Manual'
  return s.charAt(0).toUpperCase() + s.slice(1)
}

export interface ReconciledCategorySlice {
  key: string
  slug: string | null
  groupedSlugs: string[]
  name: string
  netPaise: number
  value: number
  formatted: string
  share: string
  isGrouped: boolean
}

export interface ReconciledCategoriesResult {
  slices: ReconciledCategorySlice[]
  totalNetPaise: number
  hasNegativeNet: boolean
  canUseDonut: boolean
  groupedCount: number
}

export function buildReconciledCategorySlices(
  categories: Array<{
    category_slug: string
    category_name: string
    net_expense_paise: number
    net_expense_inr_formatted: string
  }>,
  maxPrimary = 6
): ReconciledCategoriesResult {
  const totalNetPaise = categories.reduce((acc, c) => acc + c.net_expense_paise, 0)
  const hasNegativeNet = categories.some((c) => c.net_expense_paise < 0)
  const canUseDonut = totalNetPaise > 0 && !hasNegativeNet && categories.length > 0

  const positive = categories.filter((c) => c.net_expense_paise > 0)
  const primary = positive.slice(0, maxPrimary)
  const remainder = positive.slice(maxPrimary)

  const fmtShare = (paise: number) => {
    if (totalNetPaise <= 0) return '0.00'
    return ((paise * 100) / totalNetPaise).toFixed(2)
  }

  const slices: ReconciledCategorySlice[] = primary.map((c) => ({
    key: c.category_slug,
    slug: c.category_slug,
    groupedSlugs: [c.category_slug],
    name: c.category_name,
    netPaise: c.net_expense_paise,
    value: Number((c.net_expense_paise / 100).toFixed(2)),
    formatted: c.net_expense_inr_formatted,
    share: fmtShare(c.net_expense_paise),
    isGrouped: false,
  }))

  if (remainder.length > 0) {
    const remPaise = remainder.reduce((acc, c) => acc + c.net_expense_paise, 0)
    slices.push({
      key: '__remaining_categories__',
      slug: null,
      groupedSlugs: remainder.map((c) => c.category_slug),
      name: `Remaining (${remainder.length})`,
      netPaise: remPaise,
      value: Number((remPaise / 100).toFixed(2)),
      formatted: formatPaiseINR(remPaise),
      share: fmtShare(remPaise),
      isGrouped: true,
    })
  }

  return {
    slices,
    totalNetPaise,
    hasNegativeNet,
    canUseDonut,
    groupedCount: remainder.length,
  }
}

export function pluralize(count: number, singular: string, plural?: string): string {
  return `${count} ${count === 1 ? singular : plural ?? `${singular}s`}`
}

export function formatSavingsDeltaLabel(comp: {
  month_a: string
  month_b: string
  savings_percentage_change?: string | null
  savings_change_status?: string
  is_partial_month_b?: boolean
  month_b_days_elapsed?: number
} | undefined): string {
  if (!comp) return 'No comparison available'
  const prevShort = formatShortMonthLabel(comp.month_a)
  if (comp.savings_percentage_change !== null && comp.savings_percentage_change !== undefined) {
    const num = Number(comp.savings_percentage_change)
    const sign = num > 0 ? '+' : ''
    return `${sign}${comp.savings_percentage_change}% vs ${prevShort}`
  }
  switch (comp.savings_change_status) {
    case 'no_comparison_data':
      return 'No comparison available'
    case 'no_previous_activity':
      return `No previous activity (${prevShort})`
    case 'no_transactions_current_month':
      return 'No transactions this month'
    case 'turned_positive':
      return `Turned positive vs ${prevShort}`
    case 'deficit_both_periods':
      return 'Deficit in both months'
    case 'no_baseline':
      return `No savings baseline (${prevShort})`
    default:
      return 'No comparison available'
  }
}

export function formatExpenseDeltaLabel(comp: {
  month_a: string
  percentage_change: string | null
  change_status: string
  is_partial_month_b?: boolean
  month_b_days_elapsed?: number
} | undefined): string {
  if (!comp) return 'No comparison available'
  const prevShort = formatShortMonthLabel(comp.month_a)
  if (comp.percentage_change !== null && comp.percentage_change !== undefined) {
    const num = Number(comp.percentage_change)
    const sign = num > 0 ? '+' : ''
    return `Net spend ${sign}${comp.percentage_change}% vs ${prevShort}${comp.is_partial_month_b ? ` (MTD ${comp.month_b_days_elapsed}d)` : ''}`
  }
  switch (comp.change_status) {
    case 'no_comparison_data':
      return 'No comparison available'
    case 'no_transactions_current_month':
      return 'No transactions this month'
    case 'no_previous_activity':
    case 'new_spending_from_zero':
      return `No previous activity (${prevShort})`
    default:
      return 'No comparison available'
  }
}

export function Card({
  children,
  className = '',
}: {
  children: ReactNode
  className?: string
}) {
  return (
    <div
      className={`rounded-lg border border-[#E2E8F0] bg-white dark:border-[#273449] dark:bg-[#111827] ${className}`}
    >
      {children}
    </div>
  )
}

export function PageHeader({
  title,
  description,
  actions,
}: {
  title: string
  description?: string
  actions?: ReactNode
}) {
  return (
    <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
      <div className="min-w-0">
        <h2 className="text-lg font-semibold tracking-tight text-[#0F172A] dark:text-slate-100">
          {title}
        </h2>
        {description && (
          <p className="mt-0.5 text-xs text-[#64748B] dark:text-slate-400">{description}</p>
        )}
      </div>
      {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
    </div>
  )
}

export function Badge({
  children,
  variant = 'neutral',
  className = '',
}: {
  children: ReactNode
  variant?: 'neutral' | 'emerald' | 'teal' | 'amber' | 'red' | 'navy'
  className?: string
}) {
  const styles: Record<string, string> = {
    neutral: 'bg-slate-100 text-slate-700 border-slate-200 dark:bg-slate-800 dark:text-slate-300 dark:border-slate-700',
    emerald: 'bg-emerald-50 text-emerald-700 border-emerald-200 dark:bg-emerald-950/50 dark:text-emerald-300 dark:border-emerald-800',
    teal: 'bg-teal-50 text-teal-700 border-teal-200 dark:bg-teal-950/50 dark:text-teal-300 dark:border-teal-800',
    amber: 'bg-amber-50 text-amber-800 border-amber-200 dark:bg-amber-950/50 dark:text-amber-300 dark:border-amber-800',
    red: 'bg-red-50 text-red-700 border-red-200 dark:bg-red-950/50 dark:text-red-300 dark:border-red-800',
    navy: 'bg-[#0F172A] text-white border-[#0F172A] dark:bg-slate-100 dark:text-[#0F172A] dark:border-slate-100',
  }
  return (
    <span
      className={`inline-flex items-center gap-1 rounded border px-1.5 py-0.5 text-[11px] font-medium whitespace-nowrap ${styles[variant]} ${className}`}
    >
      {children}
    </span>
  )
}

export function StatCard({
  label,
  value,
  subtitle,
  tone = 'default',
  icon,
  onClick,
}: {
  label: string
  value: string
  subtitle?: string
  tone?: 'default' | 'emerald' | 'teal' | 'red' | 'amber'
  icon?: ReactNode
  onClick?: () => void
}) {
  const toneCls: Record<string, string> = {
    default: 'text-[#0F172A] dark:text-slate-100',
    emerald: 'text-[#059669] dark:text-emerald-400',
    teal: 'text-[#0F766E] dark:text-teal-400',
    red: 'text-[#DC2626] dark:text-red-400',
    amber: 'text-[#D97706] dark:text-amber-400',
  }
  const inner = (
    <div className="flex h-full flex-col justify-between gap-1.5">
      <div>
        <div className="flex items-center justify-between gap-2">
          <span className="text-xs font-medium text-[#64748B] dark:text-slate-400">{label}</span>
          {icon && <span className="shrink-0 text-[#64748B] dark:text-slate-400">{icon}</span>}
        </div>
        <p className={`mt-2 break-words text-xl font-semibold tracking-tight tabular-nums ${toneCls[tone]}`}>
          {value}
        </p>
      </div>
      {subtitle && (
        <p className="text-[11px] leading-snug text-[#64748B] break-words dark:text-slate-400">
          {subtitle}
        </p>
      )}
    </div>
  )
  if (onClick) {
    return (
      <button
        type="button"
        onClick={onClick}
        className="flex h-full w-full flex-col rounded-lg border border-[#E2E8F0] bg-white p-4 text-left transition hover:border-[#059669]/60 dark:border-[#273449] dark:bg-[#111827] dark:hover:border-emerald-500/60"
      >
        {inner}
      </button>
    )
  }
  return (
    <div className="flex h-full flex-col rounded-lg border border-[#E2E8F0] bg-white p-4 dark:border-[#273449] dark:bg-[#111827]">
      {inner}
    </div>
  )
}

export function EmptyState({
  icon,
  title,
  description,
  action,
}: {
  icon?: ReactNode
  title: string
  description: string
  action?: ReactNode
}) {
  return (
    <div className="flex flex-col items-center justify-center rounded-lg border border-dashed border-[#E2E8F0] bg-white px-6 py-10 text-center dark:border-[#273449] dark:bg-[#111827]">
      {icon && <div className="mb-3 text-[#64748B] dark:text-slate-400">{icon}</div>}
      <p className="text-sm font-medium text-[#0F172A] dark:text-slate-100">{title}</p>
      <p className="mt-1 max-w-md text-xs text-[#64748B] dark:text-slate-400">{description}</p>
      {action && <div className="mt-4">{action}</div>}
    </div>
  )
}

export function LoadingBlock({ rows = 3 }: { rows?: number }) {
  return (
    <div className="space-y-3" role="status" aria-label="Loading">
      {Array.from({ length: rows }).map((_, i) => (
        <div
          key={i}
          className="h-16 animate-pulse rounded-lg border border-[#E2E8F0] bg-slate-100 dark:border-[#273449] dark:bg-slate-800/60"
        />
      ))}
    </div>
  )
}

export class ErrorBoundary extends Component<
  { children: ReactNode; fallbackTitle?: string },
  { hasError: boolean; message: string }
> {
  state = { hasError: false, message: '' }

  static getDerivedStateFromError(error: Error) {
    return { hasError: true, message: error.message }
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error('FinPilot UI boundary caught error:', error, info)
  }

  render() {
    if (this.state.hasError) {
      return (
        <div className="rounded-lg border border-red-200 bg-red-50 p-6 text-red-900 dark:border-red-900 dark:bg-red-950/40 dark:text-red-200">
          <div className="flex items-center gap-2 font-semibold">
            <AlertTriangle className="h-4 w-4" />
            <span>{this.props.fallbackTitle || 'Something went wrong loading this view'}</span>
          </div>
          <p className="mt-1 text-xs opacity-90">{this.state.message}</p>
          <button
            type="button"
            onClick={() => this.setState({ hasError: false, message: '' })}
            className="mt-3 rounded-md bg-red-700 px-3 py-1.5 text-xs font-medium text-white hover:bg-red-800"
          >
            Try Again
          </button>
        </div>
      )
    }
    return this.props.children
  }
}
