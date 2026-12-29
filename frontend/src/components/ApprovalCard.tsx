// Copyright (C) 2026 Rohan Vitthal Kadam
// SPDX-License-Identifier: AGPL-3.0-only

import { useState } from 'react'
import { CheckCircle2, Clock, ShieldAlert, XCircle } from 'lucide-react'
import { api, ApiError } from '../api'
import type { ProposedAction } from '../types'
import { Badge, formatDateTimeIST } from './ui'

interface ApprovalCardProps {
  approval: ProposedAction
  onResolved: (updated: ProposedAction, result?: Record<string, unknown>) => void
}

function formatDisplayField(key: string, value: unknown): string {
  if (value === null || value === undefined || value === '') return '—'
  if (key === 'amount_inr' || key === 'limit_inr') {
    const raw = String(value).trim()
    const parsed = Number(raw.replace(/,/g, ''))
    if (Number.isFinite(parsed)) {
      const formatted = new Intl.NumberFormat('en-IN', {
        style: 'currency',
        currency: 'INR',
        minimumFractionDigits: 2,
        maximumFractionDigits: 2,
      }).format(parsed)
      return formatted
    }
    return raw
  }
  return typeof value === 'object' ? JSON.stringify(value) : String(value)
}

const DISPLAY_LABELS: Record<string, string> = {
  tx_type: 'Type',
  amount_inr: 'Amount',
  limit_inr: 'Budget Limit',
  category_slug: 'Category',
  occurred_on: 'Date (IST)',
  merchant: 'Merchant',
  description: 'Description',
  month: 'Budget Period',
  invoice_id: 'Invoice No.',
  notes: 'Notes',
  expected_version: 'Record Version',
  remember_merchant_preference: 'Save Merchant Rule',
}

export function ApprovalCard({ approval, onResolved }: ApprovalCardProps) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const idemKey = `ui-${approval.approval_id}`

  const isPending = approval.status === 'pending'
  const statusVariant =
    approval.status === 'executed'
      ? 'emerald'
      : approval.status === 'cancelled'
        ? 'neutral'
        : approval.status === 'expired'
          ? 'red'
          : 'amber'

  async function handleConfirm() {
    if (busy || !isPending) return
    setBusy(true)
    setError(null)
    try {
      const res = await api.confirmApproval(approval.approval_id, idemKey)
      onResolved(res.approval, res.execution_result)
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Approval confirmation failed.')
    } finally {
      setBusy(false)
    }
  }

  async function handleCancel() {
    if (busy || !isPending) return
    setBusy(true)
    setError(null)
    try {
      const res = await api.cancelApproval(approval.approval_id)
      onResolved(res.approval)
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Could not cancel approval.')
    } finally {
      setBusy(false)
    }
  }

  const visibleEntries = Object.entries(approval.parameters || {}).filter(
    ([k]) => !['source', 'draft_id', 'transaction_id', 'budget_id', 'associated_transaction_id'].includes(k)
  )

  return (
    <div
      data-testid={`approval-card-${approval.approval_id}`}
      className={`rounded-lg border p-4 ${
        isPending
          ? 'border-[#D97706]/40 bg-amber-50/50 dark:border-amber-700/60 dark:bg-amber-950/20'
          : approval.status === 'executed'
            ? 'border-[#059669]/30 bg-emerald-50/40 dark:border-emerald-800 dark:bg-emerald-950/20'
            : 'border-[#E2E8F0] bg-slate-50 dark:border-[#273449] dark:bg-slate-900/50'
      }`}
    >
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <span className="inline-flex items-center gap-1.5 whitespace-nowrap">
            {isPending ? (
              <ShieldAlert className="h-4 w-4 shrink-0 text-[#D97706] dark:text-amber-400" />
            ) : approval.status === 'executed' ? (
              <CheckCircle2 className="h-4 w-4 shrink-0 text-[#059669] dark:text-emerald-400" />
            ) : (
              <XCircle className="h-4 w-4 shrink-0 text-[#64748B]" />
            )}
            <span className="text-xs font-semibold text-[#0F172A] dark:text-slate-100">
              {isPending ? 'Human Approval Required' : 'Approval Status'}
            </span>
          </span>
          <span className="rounded border border-[#E2E8F0] bg-white/80 px-1.5 py-0.5 font-mono text-[10px] text-[#64748B] dark:border-slate-700 dark:bg-slate-800 dark:text-slate-300">
            {approval.server_name}.{approval.tool_name}
          </span>
        </div>
        <Badge variant={statusVariant}>{approval.status.toUpperCase()}</Badge>
      </div>

      <p className="mt-2 text-sm font-medium text-[#0F172A] dark:text-slate-100">
        {approval.summary}
      </p>

      {visibleEntries.length > 0 && (
        <dl className="mt-3 grid grid-cols-1 gap-x-4 gap-y-2 rounded-md border border-[#E2E8F0] bg-white p-3 text-xs sm:grid-cols-2 dark:border-[#273449] dark:bg-[#0F172A]">
          {visibleEntries.map(([k, v]) => (
            <div key={k} className="flex items-baseline justify-between gap-2 border-b border-slate-100 pb-1 last:border-b-0 sm:border-b-0 sm:pb-0 dark:border-slate-800">
              <dt className="text-[#64748B] dark:text-slate-400">
                {DISPLAY_LABELS[k] || k.replace(/_/g, ' ')}
              </dt>
              <dd className="text-right font-medium text-[#0F172A] tabular-nums dark:text-slate-100">
                {formatDisplayField(k, v)}
              </dd>
            </div>
          ))}
        </dl>
      )}

      {error && (
        <p role="alert" className="mt-2 text-xs font-medium text-[#DC2626] dark:text-red-400">
          {error}
        </p>
      )}

      <div className="mt-3 flex flex-wrap items-center justify-between gap-2">
        {isPending ? (
          <div className="flex items-center gap-2">
            <button
              type="button"
              disabled={busy}
              onClick={handleConfirm}
              className="rounded-md bg-[#059669] px-3.5 py-1.5 text-xs font-medium text-white transition hover:bg-[#047857] disabled:opacity-50"
            >
              {busy ? 'Executing…' : 'Confirm & Execute'}
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={handleCancel}
              className="rounded-md border border-[#E2E8F0] bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50 dark:border-[#273449] dark:bg-slate-800 dark:text-slate-200 dark:hover:bg-slate-700"
            >
              Cancel
            </button>
          </div>
        ) : (
          <span className="text-[11px] text-[#64748B] dark:text-slate-400">
            {approval.status === 'executed'
              ? 'Confirmed and saved to your ledger.'
              : approval.status === 'cancelled'
                ? 'Cancelled — no financial change was made.'
                : 'Action is no longer pending.'}
          </span>
        )}
        <span className="inline-flex items-center gap-1 text-[10px] text-[#64748B] dark:text-slate-400">
          <Clock className="h-3 w-3" />
          {isPending ? `Expires ${formatDateTimeIST(approval.expires_at)}` : formatDateTimeIST(approval.created_at)}
        </span>
      </div>
    </div>
  )
}
