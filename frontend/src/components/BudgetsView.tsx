// Copyright (C) 2026 Rohan Vitthal Kadam
// SPDX-License-Identifier: AGPL-3.0-only

import { useCallback, useEffect, useState, type FormEvent } from 'react'
import { AlertTriangle, Bell, Edit2, PieChart, Plus } from 'lucide-react'
import { api, ApiError } from '../api'
import type { BudgetItem, BudgetSummary, CategoryItem, ProposedAction } from '../types'
import { ApprovalCard } from './ApprovalCard'
import { Badge, Card, EmptyState, LoadingBlock, PageHeader, StatCard, formatMonthLabel, formatPaiseINR } from './ui'

interface BudgetsViewProps {
  categories: CategoryItem[]
  month: string
  onMonthChange: (m: string) => void
  onOpenCategory?: (slug: string) => void
  onOpenNotifications?: () => void
  onDataChanged?: () => void
}

export function BudgetsView({
  categories,
  month,
  onOpenCategory,
  onOpenNotifications,
  onDataChanged,
}: BudgetsViewProps) {
  const [summary, setSummary] = useState<BudgetSummary | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [pendingApproval, setPendingApproval] = useState<ProposedAction | null>(null)

  const [formOpen, setFormOpen] = useState(false)
  const [editing, setEditing] = useState<BudgetItem | null>(null)
  const [catSlug, setCatSlug] = useState('food')
  const [limitInr, setLimitInr] = useState('')
  const [notes, setNotes] = useState('')

  const loadBudgets = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const res = await api.getBudgets(month)
      setSummary(res)
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Unable to load budgets.')
    } finally {
      setLoading(false)
    }
  }, [month])

  useEffect(() => {
    void loadBudgets()
  }, [loadBudgets])

  async function handlePropose(e: FormEvent) {
    e.preventDefault()
    setError(null)
    setNotice(null)
    try {
      if (editing) {
        const res = await api.proposeUpdateBudget(editing.id, {
          expected_version: editing.version,
          limit_inr: limitInr.trim(),
          notes: notes.trim(),
        })
        setPendingApproval(res.approval)
      } else {
        const res = await api.proposeCreateBudget({
          category_slug: catSlug,
          limit_inr: limitInr.trim(),
          month,
          notes: notes.trim(),
        })
        setPendingApproval(res.approval)
      }
      setFormOpen(false)
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Failed to create budget approval request.')
    }
  }

  const expenseCategories = categories.filter((c) => c.kind !== 'income')

  return (
    <div className="space-y-6">
      <PageHeader
        title="Budgets"
        description={`Monthly category spending limits for ${formatMonthLabel(month)}. Every change requires human approval.`}
        actions={
          <>
            {onOpenNotifications && (
              <button
                type="button"
                onClick={onOpenNotifications}
                className="inline-flex items-center gap-1.5 rounded-md border border-[#E2E8F0] bg-white px-3 py-1.5 text-xs font-medium text-[#0F172A] hover:bg-slate-50 dark:border-[#273449] dark:bg-[#111827] dark:text-slate-100"
              >
                <Bell className="h-3.5 w-3.5" />
                Alerts & Thresholds
              </button>
            )}
            <button
              type="button"
              onClick={() => {
                setEditing(null)
                setCatSlug('food')
                setLimitInr('')
                setNotes('')
                setFormOpen((v) => !v)
              }}
              className="inline-flex items-center gap-1.5 rounded-md bg-[#0F172A] px-3 py-1.5 text-xs font-medium text-white hover:bg-slate-800 dark:bg-[#059669]"
            >
              <Plus className="h-3.5 w-3.5" />
              Create Budget
            </button>
          </>
        }
      />

      {notice && (
        <div className="rounded-md border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs text-emerald-800 dark:border-emerald-800 dark:bg-emerald-950/40 dark:text-emerald-300">
          {notice}
        </div>
      )}
      {error && (
        <div role="alert" className="rounded-md border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-700 dark:border-red-900 dark:bg-red-950/40 dark:text-red-300">
          {error}
        </div>
      )}

      {pendingApproval && (
        <ApprovalCard
          key={pendingApproval.approval_id}
          approval={pendingApproval}
          onResolved={(updated) => {
            setPendingApproval(updated)
            if (updated.status === 'executed') {
              setNotice('Budget change confirmed and saved.')
              onDataChanged?.()
              void loadBudgets()
            }
          }}
        />
      )}

      {formOpen && (
        <Card className="p-4">
          <h3 className="mb-3 text-sm font-semibold text-[#0F172A] dark:text-slate-100">
            {editing ? `Edit ${editing.category_name} Budget` : `Create Budget (${month})`}
          </h3>
          <form onSubmit={handlePropose} className="grid grid-cols-1 gap-3 sm:grid-cols-3">
            {!editing && (
              <div>
                <label htmlFor="bud-cat" className="block text-xs text-[#64748B] dark:text-slate-400">
                  Category
                </label>
                <select
                  id="bud-cat"
                  value={catSlug}
                  onChange={(e) => setCatSlug(e.target.value)}
                  className="mt-1 w-full rounded-md border border-[#E2E8F0] bg-white px-2.5 py-1.5 text-sm dark:border-[#273449] dark:bg-[#0F172A]"
                >
                  {expenseCategories.map((c) => (
                    <option key={c.slug} value={c.slug}>{c.name}</option>
                  ))}
                </select>
              </div>
            )}
            <div>
              <label htmlFor="bud-lim" className="block text-xs text-[#64748B] dark:text-slate-400">
                Monthly Limit (INR)
              </label>
              <input
                id="bud-lim"
                type="text"
                required
                placeholder="8000.00"
                value={limitInr}
                onChange={(e) => setLimitInr(e.target.value)}
                className="mt-1 w-full rounded-md border border-[#E2E8F0] bg-white px-2.5 py-1.5 text-sm tabular-nums dark:border-[#273449] dark:bg-[#0F172A]"
              />
            </div>
            <div>
              <label htmlFor="bud-notes" className="block text-xs text-[#64748B] dark:text-slate-400">
                Notes
              </label>
              <input
                id="bud-notes"
                type="text"
                placeholder="Optional note"
                value={notes}
                onChange={(e) => setNotes(e.target.value)}
                className="mt-1 w-full rounded-md border border-[#E2E8F0] bg-white px-2.5 py-1.5 text-sm dark:border-[#273449] dark:bg-[#0F172A]"
              />
            </div>
            <div className="sm:col-span-3 flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setFormOpen(false)}
                className="rounded-md border border-[#E2E8F0] px-3 py-1.5 text-xs dark:border-[#273449]"
              >
                Cancel
              </button>
              <button
                type="submit"
                className="rounded-md bg-[#0F172A] px-3.5 py-1.5 text-xs font-medium text-white dark:bg-[#059669]"
              >
                Create Approval Request
              </button>
            </div>
          </form>
        </Card>
      )}

      {loading ? (
        <LoadingBlock rows={3} />
      ) : summary ? (
        <>
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
            <StatCard
              label="Total Allocated Budget"
              value={summary.total_limit_inr_formatted}
              subtitle={`${summary.budgets.length} budgeted categories`}
            />
            <StatCard
              label="Actual Budgeted Spend"
              value={summary.total_budgeted_net_spent_inr_formatted}
              tone={summary.total_budgeted_net_spent_paise > summary.total_limit_paise && summary.total_limit_paise > 0 ? 'red' : 'default'}
              subtitle="Net of refunds"
            />
            <StatCard
              label="Total Remaining"
              value={summary.total_remaining_inr_formatted}
              tone={summary.total_remaining_paise < 0 ? 'red' : 'emerald'}
              subtitle={summary.total_remaining_paise < 0 ? 'Overall overrun across budgeted categories' : 'Available across budgeted categories'}
            />
          </div>

          {summary.budgets.length === 0 ? (
            <EmptyState
              icon={<PieChart className="h-5 w-5" />}
              title="No budgets for this month"
              description="Create monthly category limits to track utilization, warnings, and overruns."
            />
          ) : (
            <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
              {summary.budgets.map((b) => {
                const pct = Number(b.utilization_pct)
                const isOver = b.status === 'over_budget'
                const isNear = b.status === 'near_limit'
                const excess = isOver ? Math.abs(b.remaining_paise) : 0
                return (
                  <Card key={b.id} className="p-4 space-y-3">
                    <div className="flex items-start justify-between gap-2">
                      <div>
                        <button
                          type="button"
                          onClick={() => onOpenCategory?.(b.category_slug)}
                          className="text-sm font-semibold text-[#0F172A] hover:text-[#059669] dark:text-slate-100"
                        >
                          {b.category_name}
                        </button>
                        <p className="text-[11px] text-[#64748B] dark:text-slate-400">
                          {b.notes || `Period ${b.month}`}
                        </p>
                      </div>
                      <div className="flex items-center gap-1.5">
                        <Badge variant={isOver ? 'red' : isNear ? 'amber' : 'emerald'}>
                          {isOver ? 'Over Budget' : isNear ? 'Near Limit' : 'On Track'} · {pct.toFixed(1)}%
                        </Badge>
                        <button
                          type="button"
                          aria-label={`Edit ${b.category_name} budget`}
                          onClick={() => {
                            setEditing(b)
                            setCatSlug(b.category_slug)
                            setLimitInr((b.limit_paise / 100).toFixed(2))
                            setNotes(b.notes || '')
                            setFormOpen(true)
                          }}
                          className="rounded p-1 text-[#64748B] hover:bg-slate-100 dark:hover:bg-slate-800"
                        >
                          <Edit2 className="h-3.5 w-3.5" />
                        </button>
                      </div>
                    </div>

                    <div className="h-2.5 w-full overflow-hidden rounded-full bg-slate-100 dark:bg-slate-800">
                      <div
                        className={`h-full rounded-full ${isOver ? 'bg-[#DC2626]' : isNear ? 'bg-[#D97706]' : 'bg-[#059669]'}`}
                        style={{ width: `${Math.min(pct, 100)}%` }}
                      />
                    </div>

                    <div className="flex flex-wrap items-center justify-between gap-2 text-xs tabular-nums">
                      <span className="text-[#64748B] dark:text-slate-400">
                        Spent <strong className="text-[#0F172A] dark:text-slate-100">{b.net_spent_inr_formatted}</strong> of {b.limit_inr_formatted}
                      </span>
                      {isOver ? (
                        <span className="inline-flex items-center gap-1 font-semibold text-[#DC2626] dark:text-red-400">
                          <AlertTriangle className="h-3 w-3" />
                          Exceeded by {formatPaiseINR(excess)}
                        </span>
                      ) : (
                        <span className="font-medium text-[#059669] dark:text-emerald-400">
                          {b.remaining_inr_formatted} remaining
                        </span>
                      )}
                    </div>
                  </Card>
                )
              })}
            </div>
          )}

          {/* Unbudgeted Spending (Distinct from Overruns!) */}
          {summary.unbudgeted_categories.length > 0 && (
            <Card className="p-4">
              <h3 className="text-sm font-semibold text-[#0F172A] dark:text-slate-100">
                Unbudgeted Spending (Not Budget Overruns)
              </h3>
              <p className="mt-0.5 text-xs text-[#64748B] dark:text-slate-400">
                Spending in categories without an allocated limit for {month}.
              </p>
              <div className="mt-3 grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-3">
                {summary.unbudgeted_categories.map((u) => (
                  <button
                    key={u.category_slug}
                    type="button"
                    onClick={() => onOpenCategory?.(u.category_slug)}
                    className="flex items-center justify-between rounded-md border border-[#E2E8F0] bg-[#F8FAFC] px-3 py-2 text-xs hover:border-[#059669] dark:border-[#273449] dark:bg-[#0F172A]"
                  >
                    <span className="font-medium">{u.category_name}</span>
                    <span className="font-semibold tabular-nums">{u.net_spent_inr_formatted}</span>
                  </button>
                ))}
              </div>
            </Card>
          )}
        </>
      ) : null}
    </div>
  )
}
