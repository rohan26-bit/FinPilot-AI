// Copyright (C) 2026 Rohan Vitthal Kadam
// SPDX-License-Identifier: AGPL-3.0-only

import { useEffect, useState } from 'react'
import { ChevronDown, ChevronRight, Clock, ShieldCheck } from 'lucide-react'
import { api, ApiError } from '../api'
import type { ActivityPayload } from '../types'
import { Badge, Card, EmptyState, LoadingBlock, PageHeader, formatDateTimeIST } from './ui'

export function ActivityView() {
  const [data, setData] = useState<ActivityPayload | null>(null)
  const [category, setCategory] = useState('all')
  const [outcome, setOutcome] = useState('all')
  const [page, setPage] = useState(1)
  const [expandedId, setExpandedId] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    let active = true
    setLoading(true)
    setError(null)
    api
      .getActivity({ category, outcome, page, page_size: 20 })
      .then((res) => {
        if (active) setData(res)
      })
      .catch((err) => {
        if (active) setError(err instanceof ApiError ? err.message : 'Unable to load activity history.')
      })
      .finally(() => {
        if (active) setLoading(false)
      })
    return () => {
      active = false
    }
  }, [category, outcome, page])

  return (
    <div className="space-y-6">
      <PageHeader
        title="Activity History"
        description="Chronological log of your approved actions, report downloads, and account security events."
      />

      <Card className="p-3">
        <div className="flex flex-wrap items-center gap-3 text-xs">
          <div className="flex items-center gap-1.5">
            <label htmlFor="act-cat" className="text-[#64748B] dark:text-slate-400">Category</label>
            <select
              id="act-cat"
              value={category}
              onChange={(e) => {
                setCategory(e.target.value)
                setPage(1)
              }}
              className="rounded border border-[#E2E8F0] bg-white px-2.5 py-1 text-xs dark:border-[#273449] dark:bg-[#0F172A]"
            >
              <option value="all">All Events</option>
              <option value="approvals">Approvals</option>
              <option value="transactions">Transactions</option>
              <option value="budgets">Budgets</option>
              <option value="receipts">Receipts</option>
              <option value="reports">Reports</option>
              <option value="security">Security & Auth</option>
            </select>
          </div>
          <div className="flex items-center gap-1.5">
            <label htmlFor="act-outcome" className="text-[#64748B] dark:text-slate-400">Outcome</label>
            <select
              id="act-outcome"
              value={outcome}
              onChange={(e) => {
                setOutcome(e.target.value)
                setPage(1)
              }}
              className="rounded border border-[#E2E8F0] bg-white px-2.5 py-1 text-xs dark:border-[#273449] dark:bg-[#0F172A]"
            >
              <option value="all">All Outcomes</option>
              <option value="success">Success</option>
              <option value="denied">Denied</option>
              <option value="error">Error</option>
            </select>
          </div>
        </div>
      </Card>

      {loading && <LoadingBlock rows={4} />}
      {error && <EmptyState title="Activity unavailable" description={error} />}

      {!loading && !error && data && (
        <Card className="overflow-hidden">
          {data.items.length === 0 ? (
            <div className="p-8">
              <EmptyState
                icon={<Clock className="h-5 w-5" />}
                title="No matching activity"
                description="Events such as sign-ins, approvals, and report exports will appear here."
              />
            </div>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead className="border-b border-[#E2E8F0] bg-[#F8FAFC] text-[11px] uppercase text-[#64748B] dark:border-[#273449] dark:bg-[#0F172A] dark:text-slate-400">
                  <tr>
                    <th className="px-4 py-2.5 font-medium">Time (IST)</th>
                    <th className="px-4 py-2.5 font-medium">Event</th>
                    <th className="px-4 py-2.5 font-medium">Area</th>
                    <th className="px-4 py-2.5 font-medium">Status</th>
                    <th className="px-4 py-2.5 font-medium">Details</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                  {data.items.map((item) => {
                    const readableEntries = Object.entries(item.details || {}).filter(
                      ([, v]) => v !== null && v !== undefined && typeof v !== 'object' && String(v).trim() !== ''
                    )
                    const isOpen = expandedId === item.id
                    return (
                      <tr key={item.id} className="hover:bg-slate-50/70 dark:hover:bg-slate-800/40">
                        <td className="whitespace-nowrap px-4 py-3 text-[#64748B] tabular-nums dark:text-slate-400">
                          {formatDateTimeIST(item.created_at)}
                        </td>
                        <td className="px-4 py-3 font-medium text-[#0F172A] dark:text-slate-100">
                          {item.label}
                        </td>
                        <td className="px-4 py-3 capitalize">
                          <Badge variant="neutral">{item.component}</Badge>
                        </td>
                        <td className="px-4 py-3 capitalize">
                          <Badge
                            variant={
                              item.outcome === 'success'
                                ? 'emerald'
                                : item.outcome === 'denied'
                                  ? 'amber'
                                  : 'red'
                            }
                          >
                            {item.outcome}
                          </Badge>
                        </td>
                        <td className="px-4 py-3 text-[11px] text-[#64748B] dark:text-slate-400">
                          <div className="flex flex-col gap-1">
                            <span>{item.summary || (readableEntries.length > 0 ? 'Activity recorded' : '—')}</span>
                            {readableEntries.length > 0 && (
                              <button
                                type="button"
                                onClick={() => setExpandedId(isOpen ? null : item.id)}
                                className="inline-flex w-fit items-center gap-0.5 text-[10px] font-medium text-[#0F766E] hover:underline dark:text-teal-400"
                              >
                                {isOpen ? <ChevronDown className="h-3 w-3" /> : <ChevronRight className="h-3 w-3" />}
                                {isOpen ? 'Hide technical details' : 'View details'}
                              </button>
                            )}
                            {isOpen && (
                              <div className="mt-1 rounded border border-[#E2E8F0] bg-slate-50 px-2 py-1.5 font-mono text-[10px] dark:border-[#273449] dark:bg-slate-900">
                                {readableEntries.map(([k, v]) => (
                                  <div key={k}>
                                    <span className="text-[#64748B]">{k.replace(/_/g, ' ')}:</span> {String(v)}
                                  </div>
                                ))}
                              </div>
                            )}
                          </div>
                        </td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </div>
          )}

          {data.total_pages > 1 && (
            <div className="flex items-center justify-between border-t border-[#E2E8F0] px-4 py-3 text-xs dark:border-[#273449]">
              <span className="text-[#64748B] dark:text-slate-400">
                Page {data.page} of {data.total_pages} ({data.total_count} events)
              </span>
              <div className="flex gap-2">
                <button
                  type="button"
                  disabled={page <= 1}
                  onClick={() => setPage((p) => Math.max(1, p - 1))}
                  className="rounded border border-[#E2E8F0] px-2.5 py-1 disabled:opacity-40 dark:border-[#273449]"
                >
                  Previous
                </button>
                <button
                  type="button"
                  disabled={page >= data.total_pages}
                  onClick={() => setPage((p) => p + 1)}
                  className="rounded border border-[#E2E8F0] px-2.5 py-1 disabled:opacity-40 dark:border-[#273449]"
                >
                  Next
                </button>
              </div>
            </div>
          )}
        </Card>
      )}

      <p className="flex items-center gap-1.5 text-[11px] text-[#64748B] dark:text-slate-400">
        <ShieldCheck className="h-3.5 w-3.5 text-[#059669]" />
        Showing events strictly for your account. Passwords, tokens, and session secrets are never stored or displayed.
      </p>
    </div>
  )
}
