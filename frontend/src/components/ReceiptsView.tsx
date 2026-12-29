// Copyright (C) 2026 Rohan Vitthal Kadam
// SPDX-License-Identifier: AGPL-3.0-only

import { useEffect, useRef, useState } from 'react'
import { AlertTriangle, CheckCircle2, ChevronDown, ChevronRight, FileText, Trash2, UploadCloud } from 'lucide-react'
import { api, ApiError } from '../api'
import type { CategoryItem, ProposedAction, ReceiptDraft, ReceiptDuplicateInfo } from '../types'
import { ApprovalCard } from './ApprovalCard'
import { Card, formatDateReadable } from './ui'

interface ReceiptsViewProps {
  categories: CategoryItem[]
  onDataChanged?: () => void
}

const STATUS_BADGE: Record<string, string> = {
  reliable: 'bg-emerald-50 text-emerald-700 border-emerald-200',
  ambiguous: 'bg-amber-50 text-amber-800 border-amber-200',
  missing: 'bg-rose-50 text-rose-700 border-rose-200',
}

export function ReceiptsView({ categories, onDataChanged }: ReceiptsViewProps) {
  const fileInputRef = useRef<HTMLInputElement | null>(null)
  const [drafts, setDrafts] = useState<ReceiptDraft[]>([])
  const [selectedDraft, setSelectedDraft] = useState<ReceiptDraft | null>(null)
  const [duplicates, setDuplicates] = useState<ReceiptDuplicateInfo | null>(null)
  const [previewUrl, setPreviewUrl] = useState<string | null>(null)
  const [uploading, setUploading] = useState(false)
  const [showArchived, setShowArchived] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [pendingApproval, setPendingApproval] = useState<ProposedAction | null>(null)
  const [dragActive, setDragActive] = useState(false)

  // Editable review form state
  const [merchant, setMerchant] = useState('')
  const [occurredOn, setOccurredOn] = useState('')
  const [amountInr, setAmountInr] = useState('')
  const [categorySlug, setCategorySlug] = useState('other')
  const [invoiceId, setInvoiceId] = useState('')
  const [description, setDescription] = useState('')
  const [rememberPref, setRememberPref] = useState(false)
  const [confirmFxInr, setConfirmFxInr] = useState(false)

  function hydrateForm(d: ReceiptDraft) {
    setMerchant(d.merchant || '')
    setOccurredOn(d.occurred_on || new Date().toISOString().slice(0, 10))
    setAmountInr(d.amount_inr || '')
    setCategorySlug(d.suggested_category_slug || 'other')
    setInvoiceId(d.invoice_id || '')
    setDescription(d.invoice_id ? `Receipt ${d.invoice_id}` : '')
    setRememberPref(false)
    setConfirmFxInr(false)
  }

  async function loadDrafts() {
    try {
      const res = await api.getReceiptDrafts()
      setDrafts(res.drafts)
    } catch {
      // Ignore silent list refresh failures
    }
  }

  useEffect(() => {
    void loadDrafts()
    return () => {
      if (previewUrl) URL.revokeObjectURL(previewUrl)
    }
  }, [])

  async function handleFile(file: File | null) {
    if (!file) return
    setError(null)
    setNotice(null)
    setPendingApproval(null)
    setDuplicates(null)

    if (previewUrl) URL.revokeObjectURL(previewUrl)
    if (file.type.startsWith('image/')) {
      setPreviewUrl(URL.createObjectURL(file))
    } else {
      setPreviewUrl(null)
    }

    setUploading(true)
    try {
      const res = await api.uploadReceipt(file)
      setSelectedDraft(res.draft)
      setDuplicates(res.duplicates)
      hydrateForm(res.draft)
      const sec = (res.ocr_metrics.processing_ms / 1000).toFixed(1)
      setNotice(`Scanned locally in ${sec}s. Temporary upload deleted; review the saved draft below before creating a transaction.`)
      await loadDrafts()
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Receipt upload failed.')
    } finally {
      setUploading(false)
    }
  }

  async function selectExistingDraft(draft: ReceiptDraft) {
    setError(null)
    setNotice(null)
    setPendingApproval(null)
    setPreviewUrl(null)
    try {
      const res = await api.getReceiptDraft(draft.id)
      setSelectedDraft(res.draft)
      setDuplicates(res.duplicates)
      hydrateForm(res.draft)
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Could not load draft.')
    }
  }

  async function saveDraftCorrections() {
    if (!selectedDraft) return
    setError(null)
    setNotice(null)
    setPendingApproval(null) // Any edit invalidates prior unexecuted approval proposal!
    try {
      const res = await api.updateReceiptDraft(selectedDraft.id, {
        expected_version: selectedDraft.version,
        merchant,
        occurred_on: occurredOn,
        amount_inr: amountInr,
        currency: selectedDraft.currency === 'INR' || confirmFxInr ? 'INR' : undefined,
        invoice_id: invoiceId,
        category_slug: categorySlug,
      })
      setSelectedDraft(res.draft)
      setDuplicates(res.duplicates)
      hydrateForm(res.draft)
      setNotice('Draft updated (version incremented). Please review before creating an approval request.')
      await loadDrafts()
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Failed to save draft corrections.')
    }
  }

  async function cancelDraft() {
    if (!selectedDraft) return
    setError(null)
    try {
      await api.cancelReceiptDraft(selectedDraft.id)
      setSelectedDraft(null)
      setDuplicates(null)
      setPendingApproval(null)
      setNotice('Receipt draft cancelled. No transaction was created.')
      await loadDrafts()
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Failed to cancel draft.')
    }
  }

  async function proposeTransaction(e: React.FormEvent) {
    e.preventDefault()
    if (!selectedDraft) return
    setError(null)
    setNotice(null)
    try {
      let current = selectedDraft
      // Ensure latest reviewed currency/edits are reflected in the draft version before proposing
      if (current.currency !== 'INR') {
        if (!confirmFxInr) {
          setError('Please confirm that the entered amount is the verified INR equivalent before proposing this transaction.')
          return
        }
        const upd = await api.updateReceiptDraft(current.id, {
          expected_version: current.version,
          currency: 'INR',
          merchant,
          occurred_on: occurredOn,
          amount_inr: amountInr,
          invoice_id: invoiceId,
          category_slug: categorySlug,
        })
        current = upd.draft
        setSelectedDraft(current)
      }
      const res = await api.proposeReceiptTransaction(current.id, {
        expected_version: current.version,
        amount_inr: amountInr,
        category_slug: categorySlug,
        occurred_on: occurredOn,
        merchant,
        description,
        invoice_id: invoiceId,
        remember_merchant_preference: rememberPref,
      })
      setDuplicates(res.duplicates)
      setPendingApproval(res.proposal)
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Could not create approval proposal.')
    }
  }

  const expenseCategories = categories.filter((c) => c.kind !== 'income')
  const activeDrafts = drafts.filter((d) => d.status !== 'cancelled' && d.status !== 'expired')
  const archivedDrafts = drafts.filter((d) => d.status === 'cancelled' || d.status === 'expired')

  return (
    <div className="space-y-6">
      <div>
        <h2 className="text-lg font-semibold text-[#0F172A] dark:text-slate-100">Receipts & Bills</h2>
        <p className="text-xs text-[#64748B] dark:text-slate-400">
          Scanned locally on this computer (JPEG, PNG, WebP, or PDF up to 8 MiB and 3 pages). Temporary uploaded files are deleted right after reading, extracted details are saved as a draft for review, and no transaction is recorded until you approve it.
        </p>
      </div>

      {/* Upload Dropzone */}
      <div
        onDragOver={(e) => {
          e.preventDefault()
          setDragActive(true)
        }}
        onDragLeave={() => setDragActive(false)}
        onDrop={(e) => {
          e.preventDefault()
          setDragActive(false)
          const f = e.dataTransfer.files?.[0] || null
          void handleFile(f)
        }}
        className={`flex flex-col items-center justify-center rounded-lg border-2 border-dashed p-6 text-center transition ${
          dragActive ? 'border-slate-900 bg-slate-100' : 'border-slate-300 bg-white'
        }`}
      >
        <UploadCloud className="h-8 w-8 text-slate-400" />
        <p className="mt-2 text-sm font-medium text-slate-800">
          {uploading ? 'Validating and running local OCR…' : 'Drop a receipt image or PDF here'}
        </p>
        <p className="mt-1 text-xs text-slate-500">JPEG, PNG, WebP, or unencrypted PDF · Max 8 MiB</p>
        <input
          ref={fileInputRef}
          type="file"
          accept=".jpg,.jpeg,.png,.webp,.pdf,image/jpeg,image/png,image/webp,application/pdf"
          className="hidden"
          onChange={(e) => {
            const file = e.target.files?.[0] || null
            e.target.value = ''
            void handleFile(file)
          }}
        />
        <button
          type="button"
          disabled={uploading}
          onClick={() => fileInputRef.current?.click()}
          className="mt-3 rounded-md bg-slate-900 px-4 py-1.5 text-xs font-medium text-white hover:bg-slate-800 disabled:opacity-50"
        >
          {uploading ? 'Processing…' : 'Choose Receipt File'}
        </button>
      </div>

      {error && (
        <div className="rounded-md border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-800">
          {error}
        </div>
      )}
      {notice && (
        <div className="rounded-md border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs text-emerald-800 dark:border-emerald-800 dark:bg-emerald-950/40 dark:text-emerald-300">
          {notice}
        </div>
      )}

      {pendingApproval && (
        <ApprovalCard
          key={pendingApproval.approval_id}
          approval={pendingApproval}
          onResolved={(updated) => {
            setPendingApproval(updated)
            if (updated.status === 'executed') {
              setNotice('Receipt transaction confirmed and saved.')
              setSelectedDraft(null)
              setDuplicates(null)
              onDataChanged?.()
              void loadDrafts()
            }
          }}
        />
      )}

      {selectedDraft && selectedDraft.status === 'draft' && (
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-5">
          {/* Safe Preview */}
          <div className="rounded-lg border border-slate-200 bg-white p-4 lg:col-span-2">
            <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-500">
              Receipt Preview ({selectedDraft.file_kind.toUpperCase()} · {selectedDraft.page_count}p)
            </h3>
            {previewUrl ? (
              <img
                src={previewUrl}
                alt="Uploaded receipt preview"
                className="mt-3 max-h-72 w-full rounded border border-slate-200 object-contain"
              />
            ) : (
              <div className="mt-3 flex h-40 flex-col items-center justify-center rounded border border-slate-200 bg-slate-50 text-xs text-slate-500">
                <FileText className="h-6 w-6 text-slate-400" />
                <span className="mt-1">Temporary file deleted after OCR</span>
              </div>
            )}
            {selectedDraft.warnings.length > 0 && (
              <div className="mt-3 space-y-1">
                {selectedDraft.warnings.map((w, i) => (
                  <div
                    key={i}
                    className="flex items-start gap-1.5 rounded bg-amber-50 px-2.5 py-1.5 text-[11px] text-amber-900"
                  >
                    <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                    <span>{w}</span>
                  </div>
                ))}
              </div>
            )}
          </div>

          {/* Review Form */}
          <form
            onSubmit={(e) => void proposeTransaction(e)}
            className="space-y-3 rounded-lg border border-slate-200 bg-white p-4 lg:col-span-3"
          >
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h3 className="text-sm font-semibold text-slate-900">
                Review Extracted Draft (v{selectedDraft.version})
              </h3>
              <button
                type="button"
                onClick={() => void cancelDraft()}
                className="inline-flex items-center gap-1 rounded border border-rose-200 px-2.5 py-1 text-xs font-medium text-rose-700 hover:bg-rose-50"
              >
                <Trash2 className="h-3.5 w-3.5" />
                Discard Draft
              </button>
            </div>

            {selectedDraft.currency && selectedDraft.currency !== 'INR' && (
              <div className="space-y-2 rounded-md border border-amber-300 bg-amber-50 px-3 py-2 text-xs text-amber-900 dark:border-amber-700 dark:bg-amber-950/40 dark:text-amber-200">
                <p>
                  <strong>Currency review required ({selectedDraft.currency}):</strong> FinPilot records INR only and never auto-converts foreign currencies. Enter the verified INR equivalent above before proposing a transaction.
                </p>
                <label className="flex items-center gap-2 font-medium">
                  <input
                    type="checkbox"
                    checked={confirmFxInr}
                    onChange={(e) => setConfirmFxInr(e.target.checked)}
                    className="rounded border-amber-400"
                  />
                  I confirm the amount entered is the verified INR equivalent
                </label>
              </div>
            )}

            {duplicates?.has_exact_duplicate && (
              <div className="rounded-md border border-rose-300 bg-rose-50 px-3 py-2 text-xs text-rose-900">
                <strong>Exact duplicate blocked:</strong> This exact receipt file has already been confirmed and recorded.
              </div>
            )}
            {!duplicates?.has_exact_duplicate && duplicates?.has_possible_duplicate && (
              <div className="rounded-md border border-amber-300 bg-amber-50 px-3 py-2 text-xs text-amber-900">
                <strong>Possible duplicate warning:</strong>{' '}
                {duplicates.possible_matches[0]?.message}
              </div>
            )}

            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <div>
                <div className="flex items-center justify-between">
                  <label className="text-xs font-medium text-slate-700">Merchant</label>
                  <span className={`rounded border px-1.5 py-0.5 text-[10px] ${STATUS_BADGE[selectedDraft.field_status.merchant || 'missing']}`}>
                    {selectedDraft.field_status.merchant || 'missing'}
                  </span>
                </div>
                <input
                  type="text"
                  value={merchant}
                  onChange={(e) => setMerchant(e.target.value)}
                  className="mt-1 w-full rounded-md border border-slate-300 px-2.5 py-1.5 text-sm"
                />
              </div>

              <div>
                <div className="flex items-center justify-between">
                  <label className="text-xs font-medium text-slate-700">Final Amount (INR)</label>
                  <span className={`rounded border px-1.5 py-0.5 text-[10px] ${STATUS_BADGE[selectedDraft.field_status.amount || 'missing']}`}>
                    {selectedDraft.field_status.amount || 'missing'}
                  </span>
                </div>
                <input
                  type="text"
                  required
                  value={amountInr}
                  onChange={(e) => setAmountInr(e.target.value)}
                  placeholder="450.50"
                  className="mt-1 w-full rounded-md border border-slate-300 px-2.5 py-1.5 text-sm tabular-nums"
                />
              </div>

              <div>
                <div className="flex items-center justify-between">
                  <label className="text-xs font-medium text-slate-700">Date (IST)</label>
                  <span className={`rounded border px-1.5 py-0.5 text-[10px] ${STATUS_BADGE[selectedDraft.field_status.occurred_on || 'missing']}`}>
                    {selectedDraft.field_status.occurred_on || 'missing'}
                  </span>
                </div>
                <input
                  type="date"
                  required
                  value={occurredOn}
                  onChange={(e) => setOccurredOn(e.target.value)}
                  className="mt-1 w-full rounded-md border border-slate-300 px-2.5 py-1.5 text-sm"
                />
              </div>

              <div>
                <label className="text-xs font-medium text-slate-700">Category</label>
                <select
                  value={categorySlug}
                  onChange={(e) => setCategorySlug(e.target.value)}
                  className="mt-1 w-full rounded-md border border-slate-300 px-2.5 py-1.5 text-sm"
                >
                  {expenseCategories.map((c) => (
                    <option key={c.slug} value={c.slug}>
                      {c.name}
                    </option>
                  ))}
                </select>
                {selectedDraft.category_explanation && (
                  <p className="mt-1 text-[11px] text-slate-500">{selectedDraft.category_explanation}</p>
                )}
              </div>

              <div>
                <label className="text-xs font-medium text-slate-700">Invoice / Bill No.</label>
                <input
                  type="text"
                  value={invoiceId}
                  onChange={(e) => setInvoiceId(e.target.value)}
                  className="mt-1 w-full rounded-md border border-slate-300 px-2.5 py-1.5 text-sm"
                />
              </div>

              <div>
                <label className="text-xs font-medium text-slate-700">Notes</label>
                <input
                  type="text"
                  value={description}
                  onChange={(e) => setDescription(e.target.value)}
                  className="mt-1 w-full rounded-md border border-slate-300 px-2.5 py-1.5 text-sm"
                />
              </div>
            </div>

            <label className="flex items-center gap-2 text-xs text-slate-700">
              <input
                type="checkbox"
                checked={rememberPref}
                onChange={(e) => setRememberPref(e.target.checked)}
                className="rounded border-slate-300"
              />
              Remember this category for future transactions from this merchant
            </label>

            <div className="flex flex-wrap gap-2 pt-1">
              <button
                type="button"
                onClick={() => void saveDraftCorrections()}
                className="rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
              >
                Save Edits
              </button>
              <button
                type="submit"
                disabled={Boolean(duplicates?.has_exact_duplicate)}
                className="inline-flex items-center gap-1.5 rounded-md bg-slate-900 px-3.5 py-1.5 text-xs font-medium text-white hover:bg-slate-800 disabled:opacity-40"
              >
                <CheckCircle2 className="h-3.5 w-3.5" />
                Propose Transaction (Requires Approval)
              </button>
            </div>
          </form>
        </div>
      )}

      {/* Recent Drafts Table (active first, older cancelled/expired collapsed!) */}
      <Card className="overflow-hidden">
        <div className="flex items-center justify-between border-b border-[#E2E8F0] px-4 py-2.5 text-xs font-semibold text-[#0F172A] dark:border-[#273449] dark:text-slate-100">
          <span>Receipt Drafts ({activeDrafts.length})</span>
          {archivedDrafts.length > 0 && (
            <button
              type="button"
              onClick={() => setShowArchived((v) => !v)}
              className="inline-flex items-center gap-1 text-[11px] font-medium text-[#64748B] hover:text-[#0F172A] dark:text-slate-400 dark:hover:text-slate-100"
            >
              {showArchived ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />}
              {showArchived ? 'Hide' : 'Show'} cancelled / expired ({archivedDrafts.length})
            </button>
          )}
        </div>
        {activeDrafts.length === 0 && !showArchived ? (
          <p className="px-4 py-6 text-center text-xs text-[#64748B] dark:text-slate-400">
            No active receipt drafts.{archivedDrafts.length > 0 ? ` ${archivedDrafts.length} older cancelled/expired draft(s) archived.` : ''}
          </p>
        ) : (
          <div className="overflow-x-auto">
            <table className="min-w-full divide-y divide-slate-100 text-xs dark:divide-slate-800">
              <thead className="bg-[#F8FAFC] text-left text-[#64748B] dark:bg-[#0F172A] dark:text-slate-400">
                <tr>
                  <th className="px-4 py-2 font-medium">Merchant</th>
                  <th className="px-4 py-2 font-medium">Date</th>
                  <th className="px-4 py-2 text-right font-medium">Amount</th>
                  <th className="px-4 py-2 font-medium">Status</th>
                  <th className="px-4 py-2 text-right font-medium">Action</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                {(showArchived ? [...activeDrafts, ...archivedDrafts] : activeDrafts).map((d) => (
                  <tr key={d.id} className={d.status === 'cancelled' || d.status === 'expired' ? 'opacity-60' : ''}>
                    <td className="px-4 py-2 font-medium text-[#0F172A] dark:text-slate-100">{d.merchant || 'Unknown'}</td>
                    <td className="whitespace-nowrap px-4 py-2 text-[#64748B] dark:text-slate-400">{formatDateReadable(d.occurred_on)}</td>
                    <td className="whitespace-nowrap px-4 py-2 text-right tabular-nums">{d.amount_inr_formatted || '—'}</td>
                    <td className="px-4 py-2 capitalize">{d.status}</td>
                    <td className="px-4 py-2 text-right">
                      {d.status === 'draft' && (
                        <button
                          type="button"
                          onClick={() => void selectExistingDraft(d)}
                          className="rounded border border-[#E2E8F0] px-2 py-0.5 text-xs font-medium text-[#0F172A] hover:bg-slate-50 dark:border-[#273449] dark:text-slate-200 dark:hover:bg-slate-800"
                        >
                          Review
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </div>
  )
}
