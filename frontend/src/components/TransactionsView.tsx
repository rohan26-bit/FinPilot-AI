// Copyright (C) 2026 Rohan Vitthal Kadam
// SPDX-License-Identifier: AGPL-3.0-only

import { useCallback, useEffect, useState, type FormEvent } from 'react'
import { Edit2, Filter, ListOrdered, Plus, Receipt, RotateCcw, Search, Sparkles, Trash2 } from 'lucide-react'
import { api, ApiError } from '../api'
import type { CategoryItem, CategorySuggestion, ProposedAction, TransactionItem } from '../types'
import { ApprovalCard } from './ApprovalCard'
import {
  Badge,
  Card,
  EmptyState,
  LoadingBlock,
  PageHeader,
  currentDateIST,
  formatDateReadable,
  formatSourceLabel,
} from './ui'

interface TransactionsViewProps {
  categories: CategoryItem[]
  selectedMonth?: string
  initialMonth?: string
  presetFilter?: { categorySlug?: string; categorySlugs?: string[]; openAdd?: boolean; txType?: 'expense' | 'income' } | null
  onPresetConsumed?: () => void
  onDataChanged?: () => void
}

export function TransactionsView({
  categories,
  selectedMonth,
  initialMonth,
  presetFilter,
  onPresetConsumed,
  onDataChanged,
}: TransactionsViewProps) {
  const defaultMonth = selectedMonth || initialMonth || ''
  const [month, setMonth] = useState(defaultMonth)
  const [startDate, setStartDate] = useState('')
  const [endDate, setEndDate] = useState('')
  const [txType, setTxType] = useState<'' | 'income' | 'expense' | 'refund'>('')
  const [selectedCats, setSelectedCats] = useState<string[]>([])
  const [boundMode, setBoundMode] = useState<'inclusive' | 'strict'>('inclusive')
  const [minAmount, setMinAmount] = useState('')
  const [maxAmount, setMaxAmount] = useState('')
  const [merchantFilter, setMerchantFilter] = useState('')
  const [searchText, setSearchText] = useState('')
  const [sortOption, setSortOption] = useState('occurred_on:desc')
  const [page, setPage] = useState(1)
  const [appliedVersion, setAppliedVersion] = useState(0)
  const [mobileFiltersOpen, setMobileFiltersOpen] = useState(false)

  const [items, setItems] = useState<TransactionItem[]>([])
  const [totalCount, setTotalCount] = useState(0)
  const [totalPages, setTotalPages] = useState(1)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [pendingApproval, setPendingApproval] = useState<ProposedAction | null>(null)

  // Add/Edit form state
  const [formOpen, setFormOpen] = useState(false)
  const [editingTx, setEditingTx] = useState<TransactionItem | null>(null)
  const [formType, setFormType] = useState<'income' | 'expense' | 'refund'>('expense')
  const [formAmount, setFormAmount] = useState('')
  const [formCategory, setFormCategory] = useState('food')
  const [formDate, setFormDate] = useState(currentDateIST())
  const [formMerchant, setFormMerchant] = useState('')
  const [formDesc, setFormDesc] = useState('')
  const [rememberPref, setRememberPref] = useState(false)
  const [suggestion, setSuggestion] = useState<CategorySuggestion | null>(null)

  // Consume deep-link presets from Overview/Analytics
  useEffect(() => {
    if (!presetFilter) return
    if (presetFilter.categorySlugs && presetFilter.categorySlugs.length > 0) {
      setSelectedCats(presetFilter.categorySlugs)
      setPage(1)
      setAppliedVersion((v) => v + 1)
    } else if (presetFilter.categorySlug) {
      setSelectedCats([presetFilter.categorySlug])
      setPage(1)
      setAppliedVersion((v) => v + 1)
    }
    if (presetFilter.openAdd) {
      setEditingTx(null)
      setFormType(presetFilter.txType || 'expense')
      setFormAmount('')
      setFormCategory(presetFilter.txType === 'income' ? 'salary' : 'food')
      setFormDate(currentDateIST())
      setFormMerchant('')
      setFormDesc('')
      setSuggestion(null)
      setFormOpen(true)
    }
    onPresetConsumed?.()
  }, [presetFilter, onPresetConsumed])

  const loadTransactions = useCallback(async () => {
    setLoading(true)
    setError(null)
    const [sortBy, sortOrder] = sortOption.split(':') as ['occurred_on' | 'amount_paise', 'asc' | 'desc']
    const params: Record<string, string | number | string[] | undefined> = {
      month: month || undefined,
      start_date: startDate || undefined,
      end_date: endDate || undefined,
      tx_type: txType || undefined,
      merchant: merchantFilter.trim() || undefined,
      description_search: searchText.trim() || undefined,
      sort_by: sortBy,
      sort_order: sortOrder,
      page,
      page_size: 15,
    }
    if (selectedCats.length === 1) {
      params.category_slug = selectedCats[0]
    } else if (selectedCats.length > 1) {
      params.category_slugs = selectedCats
    }
    if (minAmount.trim()) {
      if (boundMode === 'strict') params.gt_amount_inr = minAmount.trim()
      else params.min_amount_inr = minAmount.trim()
    }
    if (maxAmount.trim()) {
      if (boundMode === 'strict') params.lt_amount_inr = maxAmount.trim()
      else params.max_amount_inr = maxAmount.trim()
    }
    try {
      const res = await api.getTransactions(params)
      setItems(res.items)
      setTotalCount(res.total_count)
      setTotalPages(Math.max(1, res.total_pages))
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Unable to fetch transactions.')
    } finally {
      setLoading(false)
    }
  }, [
    month,
    startDate,
    endDate,
    txType,
    selectedCats,
    boundMode,
    minAmount,
    maxAmount,
    merchantFilter,
    searchText,
    sortOption,
    page,
    appliedVersion,
  ])

  useEffect(() => {
    void loadTransactions()
  }, [loadTransactions])

  function toggleCategory(slug: string) {
    setSelectedCats((prev) =>
      prev.includes(slug) ? prev.filter((s) => s !== slug) : [...prev, slug]
    )
  }

  function resetFilters() {
    setMonth(defaultMonth)
    setStartDate('')
    setEndDate('')
    setTxType('')
    setSelectedCats([])
    setBoundMode('inclusive')
    setMinAmount('')
    setMaxAmount('')
    setMerchantFilter('')
    setSearchText('')
    setSortOption('occurred_on:desc')
    setPage(1)
    setAppliedVersion((v) => v + 1)
  }

  const activeFilters: string[] = []
  if (selectedCats.length > 0) activeFilters.push(`Categories: ${selectedCats.join(', ')}`)
  if (txType) activeFilters.push(`Type: ${txType}`)
  if (minAmount) activeFilters.push(`${boundMode === 'strict' ? '>' : '≥'} ₹${minAmount}`)
  if (maxAmount) activeFilters.push(`${boundMode === 'strict' ? '<' : '≤'} ₹${maxAmount}`)
  if (merchantFilter.trim()) activeFilters.push(`Merchant: ${merchantFilter.trim()}`)
  if (searchText.trim()) activeFilters.push(`Search: ${searchText.trim()}`)
  if (startDate || endDate) activeFilters.push(`Dates: ${startDate || '…'}–${endDate || '…'}`)

  async function handleSuggest() {
    if (!formMerchant.trim() && !formDesc.trim()) return
    try {
      const sug = await api.suggestCategory({
        merchant: formMerchant.trim(),
        description: formDesc.trim(),
      })
      setSuggestion(sug)
      if (sug.category_slug) setFormCategory(sug.category_slug)
    } catch {
      // Ignore silent suggestion error
    }
  }

  function openEdit(tx: TransactionItem) {
    setEditingTx(tx)
    setFormType(tx.tx_type)
    setFormAmount((tx.amount_paise / 100).toFixed(2))
    setFormCategory(tx.category_slug)
    setFormDate(tx.occurred_on)
    setFormMerchant(tx.merchant || '')
    setFormDesc(tx.description || '')
    setSuggestion(null)
    setRememberPref(false)
    setFormOpen(true)
  }

  async function handleProposeForm(e: FormEvent) {
    e.preventDefault()
    setError(null)
    setNotice(null)
    try {
      if (editingTx) {
        const res = await api.proposeUpdateTransaction(editingTx.id, {
          expected_version: editingTx.version,
          tx_type: formType,
          amount_inr: formAmount.trim(),
          category_slug: formCategory,
          occurred_on: formDate,
          merchant: formMerchant.trim(),
          description: formDesc.trim(),
        })
        setPendingApproval(res.approval)
      } else {
        const res = await api.proposeAddTransaction({
          tx_type: formType,
          amount_inr: formAmount.trim(),
          category_slug: formCategory,
          occurred_on: formDate,
          merchant: formMerchant.trim(),
          description: formDesc.trim(),
        })
        setPendingApproval(res.approval)
      }
      if (rememberPref && formMerchant.trim()) {
        void api.saveMerchantPreference(formMerchant.trim(), formCategory).catch(() => {})
      }
      setFormOpen(false)
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Failed to create approval proposal.')
    }
  }

  async function handleProposeDelete(tx: TransactionItem) {
    setError(null)
    setNotice(null)
    try {
      const res = await api.proposeDeleteTransaction(tx.id, tx.version)
      setPendingApproval(res.approval)
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Failed to create deletion proposal.')
    }
  }

  return (
    <div className="space-y-5">
      <PageHeader
        title="Transactions"
        description="Search, filter, and manage your recorded INR transactions. Changes require your confirmation before saving."
        actions={
          <button
            type="button"
            onClick={() => {
              setEditingTx(null)
              setFormType('expense')
              setFormAmount('')
              setFormCategory('food')
              setFormDate(currentDateIST())
              setFormMerchant('')
              setFormDesc('')
              setSuggestion(null)
              setRememberPref(false)
              setFormOpen((v) => !v)
            }}
            className="inline-flex items-center gap-1.5 rounded-md bg-[#0F172A] px-3 py-1.5 text-xs font-medium text-white hover:bg-slate-800 dark:bg-[#059669] dark:hover:bg-[#047857]"
          >
            <Plus className="h-3.5 w-3.5" />
            Add Transaction
          </button>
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
              setNotice('Transaction change confirmed and saved via MCP.')
              onDataChanged?.()
              void loadTransactions()
            } else if (updated.status === 'cancelled') {
              setNotice('Action cancelled — no change was made.')
            }
          }}
        />
      )}

      {/* Add / Edit Proposal Form */}
      {formOpen && (
        <Card className="p-4">
          <h3 className="mb-3 text-sm font-semibold text-[#0F172A] dark:text-slate-100">
            {editingTx ? 'Propose Transaction Update' : 'Propose New Transaction'}
          </h3>
          <form onSubmit={handleProposeForm} className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
            <div>
              <label htmlFor="tx-type" className="block text-xs font-medium text-[#64748B] dark:text-slate-400">
                Type
              </label>
              <select
                id="tx-type"
                value={formType}
                onChange={(e) => setFormType(e.target.value as 'income' | 'expense' | 'refund')}
                className="mt-1 w-full rounded-md border border-[#E2E8F0] bg-white px-2.5 py-1.5 text-sm dark:border-[#273449] dark:bg-[#0F172A]"
              >
                <option value="expense">Expense</option>
                <option value="income">Income</option>
                <option value="refund">Refund (offsets expense)</option>
              </select>
            </div>
            <div>
              <label htmlFor="tx-amount" className="block text-xs font-medium text-[#64748B] dark:text-slate-400">
                Amount (INR)
              </label>
              <input
                id="tx-amount"
                type="text"
                required
                placeholder="1500.00"
                value={formAmount}
                onChange={(e) => setFormAmount(e.target.value)}
                className="mt-1 w-full rounded-md border border-[#E2E8F0] bg-white px-2.5 py-1.5 text-sm tabular-nums dark:border-[#273449] dark:bg-[#0F172A]"
              />
            </div>
            <div>
              <label htmlFor="tx-cat" className="block text-xs font-medium text-[#64748B] dark:text-slate-400">
                Category
              </label>
              <div className="mt-1 flex gap-1.5">
                <select
                  id="tx-cat"
                  value={formCategory}
                  onChange={(e) => setFormCategory(e.target.value)}
                  className="flex-1 rounded-md border border-[#E2E8F0] bg-white px-2.5 py-1.5 text-sm dark:border-[#273449] dark:bg-[#0F172A]"
                >
                  {categories.map((c) => (
                    <option key={c.slug} value={c.slug}>{c.name}</option>
                  ))}
                </select>
                <button
                  type="button"
                  onClick={() => void handleSuggest()}
                  className="inline-flex items-center gap-1 rounded-md border border-[#E2E8F0] bg-[#F8FAFC] px-2.5 py-1.5 text-xs font-medium text-[#0F172A] hover:border-[#059669] dark:border-[#273449] dark:bg-slate-800 dark:text-slate-100"
                >
                  <Sparkles className="h-3 w-3 text-[#059669]" />
                  Suggest
                </button>
              </div>
              {suggestion && (
                <p className="mt-1 text-[11px] text-[#0F766E] dark:text-teal-400">
                  {suggestion.category_name} ({suggestion.source}): {suggestion.explanation}
                </p>
              )}
            </div>
            <div>
              <label htmlFor="tx-date" className="block text-xs font-medium text-[#64748B] dark:text-slate-400">
                Date (IST)
              </label>
              <input
                id="tx-date"
                type="date"
                required
                value={formDate}
                onChange={(e) => setFormDate(e.target.value)}
                className="mt-1 w-full rounded-md border border-[#E2E8F0] bg-white px-2.5 py-1.5 text-sm dark:border-[#273449] dark:bg-[#0F172A]"
              />
            </div>
            <div>
              <label htmlFor="tx-merchant" className="block text-xs font-medium text-[#64748B] dark:text-slate-400">
                Merchant
              </label>
              <input
                id="tx-merchant"
                type="text"
                placeholder="Swiggy / BigBasket"
                value={formMerchant}
                onChange={(e) => setFormMerchant(e.target.value)}
                className="mt-1 w-full rounded-md border border-[#E2E8F0] bg-white px-2.5 py-1.5 text-sm dark:border-[#273449] dark:bg-[#0F172A]"
              />
            </div>
            <div>
              <label htmlFor="tx-desc" className="block text-xs font-medium text-[#64748B] dark:text-slate-400">
                Description
              </label>
              <input
                id="tx-desc"
                type="text"
                placeholder="Optional note"
                value={formDesc}
                onChange={(e) => setFormDesc(e.target.value)}
                className="mt-1 w-full rounded-md border border-[#E2E8F0] bg-white px-2.5 py-1.5 text-sm dark:border-[#273449] dark:bg-[#0F172A]"
              />
            </div>
            <div className="sm:col-span-2 lg:col-span-3 flex flex-wrap items-center justify-between gap-3 pt-1">
              <label className="flex items-center gap-2 text-xs text-[#64748B] dark:text-slate-400">
                <input
                  type="checkbox"
                  checked={rememberPref}
                  onChange={(e) => setRememberPref(e.target.checked)}
                />
                Remember this category for future transactions from this merchant
              </label>
              <div className="flex gap-2">
                <button
                  type="button"
                  onClick={() => setFormOpen(false)}
                  className="rounded-md border border-[#E2E8F0] px-3 py-1.5 text-xs font-medium dark:border-[#273449]"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  className="rounded-md bg-[#0F172A] px-3.5 py-1.5 text-xs font-medium text-white hover:bg-slate-800 dark:bg-[#059669]"
                >
                  Create Approval Request
                </button>
              </div>
            </div>
          </form>
        </Card>
      )}

      {/* Mobile Filter Toggle & Applied Summary */}
      <div className="flex flex-wrap items-center justify-between gap-2 md:hidden">
        <button
          type="button"
          onClick={() => setMobileFiltersOpen((v) => !v)}
          aria-expanded={mobileFiltersOpen}
          className="inline-flex items-center gap-1.5 rounded-md border border-[#E2E8F0] bg-white px-3 py-1.5 text-xs font-medium text-[#0F172A] dark:border-[#273449] dark:bg-[#111827] dark:text-slate-100"
        >
          <Filter className="h-3.5 w-3.5" />
          <span>{mobileFiltersOpen ? 'Hide Filters' : 'Filters'}</span>
          {activeFilters.length > 0 && (
            <span className="rounded-full bg-[#059669] px-1.5 py-0.5 text-[10px] font-semibold text-white">
              {activeFilters.length}
            </span>
          )}
        </button>
        {activeFilters.length > 0 && (
          <button
            type="button"
            onClick={resetFilters}
            className="text-xs font-medium text-[#0F766E] hover:underline dark:text-teal-400"
          >
            Reset filters
          </button>
        )}
      </div>

      {/* Filter Bar */}
      <Card className={`p-4 space-y-3 ${mobileFiltersOpen ? 'block' : 'hidden md:block'}`}>
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-6">
          <div>
            <label htmlFor="flt-month" className="mb-1 block text-[11px] font-medium text-[#64748B] dark:text-slate-400">
              Month
            </label>
            <input
              id="flt-month"
              type="month"
              aria-label="Filter month"
              value={month}
              onChange={(e) => setMonth(e.target.value)}
              className="w-full rounded-md border border-[#E2E8F0] bg-white px-2.5 py-1.5 text-xs dark:border-[#273449] dark:bg-[#0F172A]"
            />
          </div>
          <div>
            <label htmlFor="flt-start" className="mb-1 block text-[11px] font-medium text-[#64748B] dark:text-slate-400">
              Start Date
            </label>
            <input
              id="flt-start"
              type="date"
              aria-label="From date"
              value={startDate}
              onChange={(e) => setStartDate(e.target.value)}
              className="w-full rounded-md border border-[#E2E8F0] bg-white px-2.5 py-1.5 text-xs dark:border-[#273449] dark:bg-[#0F172A]"
            />
          </div>
          <div>
            <label htmlFor="flt-end" className="mb-1 block text-[11px] font-medium text-[#64748B] dark:text-slate-400">
              End Date
            </label>
            <input
              id="flt-end"
              type="date"
              aria-label="To date"
              value={endDate}
              onChange={(e) => setEndDate(e.target.value)}
              className="w-full rounded-md border border-[#E2E8F0] bg-white px-2.5 py-1.5 text-xs dark:border-[#273449] dark:bg-[#0F172A]"
            />
          </div>
          <div>
            <label htmlFor="flt-type" className="mb-1 block text-[11px] font-medium text-[#64748B] dark:text-slate-400">
              Type
            </label>
            <select
              id="flt-type"
              aria-label="Transaction type"
              value={txType}
              onChange={(e) => setTxType(e.target.value as '' | 'income' | 'expense' | 'refund')}
              className="w-full rounded-md border border-[#E2E8F0] bg-white px-2.5 py-1.5 text-xs dark:border-[#273449] dark:bg-[#0F172A]"
            >
              <option value="">All Types</option>
              <option value="expense">Expense</option>
              <option value="income">Income</option>
              <option value="refund">Refund</option>
            </select>
          </div>
          <div>
            <label htmlFor="flt-sort" className="mb-1 block text-[11px] font-medium text-[#64748B] dark:text-slate-400">
              Sort By
            </label>
            <select
              id="flt-sort"
              aria-label="Sort transactions"
              value={sortOption}
              onChange={(e) => setSortOption(e.target.value)}
              className="w-full rounded-md border border-[#E2E8F0] bg-white px-2.5 py-1.5 text-xs dark:border-[#273449] dark:bg-[#0F172A]"
            >
              <option value="occurred_on:desc">Newest first</option>
              <option value="occurred_on:asc">Oldest first</option>
              <option value="amount_paise:desc">Highest amount</option>
              <option value="amount_paise:asc">Lowest amount</option>
            </select>
          </div>
          <div>
            <label htmlFor="flt-bound" className="mb-1 block text-[11px] font-medium text-[#64748B] dark:text-slate-400">
              Amount Match
            </label>
            <select
              id="flt-bound"
              aria-label="Amount bound mode"
              value={boundMode}
              onChange={(e) => setBoundMode(e.target.value as 'inclusive' | 'strict')}
              className="w-full rounded-md border border-[#E2E8F0] bg-white px-2.5 py-1.5 text-xs dark:border-[#273449] dark:bg-[#0F172A]"
            >
              <option value="inclusive">Inclusive (≥ / ≤)</option>
              <option value="strict">Strict (&gt; / &lt;)</option>
            </select>
          </div>
        </div>

        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <div>
            <label htmlFor="flt-min" className="mb-1 block text-[11px] font-medium text-[#64748B] dark:text-slate-400">
              {boundMode === 'strict' ? 'Greater Than (₹)' : 'Minimum Amount (₹)'}
            </label>
            <input
              id="flt-min"
              type="text"
              aria-label="Minimum or greater-than amount INR"
              placeholder={boundMode === 'strict' ? 'e.g. > 500' : 'e.g. 500'}
              value={minAmount}
              onChange={(e) => setMinAmount(e.target.value)}
              className="w-full rounded-md border border-[#E2E8F0] bg-white px-2.5 py-1.5 text-xs tabular-nums dark:border-[#273449] dark:bg-[#0F172A]"
            />
          </div>
          <div>
            <label htmlFor="flt-max" className="mb-1 block text-[11px] font-medium text-[#64748B] dark:text-slate-400">
              {boundMode === 'strict' ? 'Less Than (₹)' : 'Maximum Amount (₹)'}
            </label>
            <input
              id="flt-max"
              type="text"
              aria-label="Maximum or less-than amount INR"
              placeholder={boundMode === 'strict' ? 'e.g. < 5000' : 'e.g. 5000'}
              value={maxAmount}
              onChange={(e) => setMaxAmount(e.target.value)}
              className="w-full rounded-md border border-[#E2E8F0] bg-white px-2.5 py-1.5 text-xs tabular-nums dark:border-[#273449] dark:bg-[#0F172A]"
            />
          </div>
          <div>
            <label htmlFor="flt-merch" className="mb-1 block text-[11px] font-medium text-[#64748B] dark:text-slate-400">
              Merchant
            </label>
            <input
              id="flt-merch"
              type="text"
              aria-label="Merchant filter"
              placeholder="e.g. Swiggy"
              value={merchantFilter}
              onChange={(e) => setMerchantFilter(e.target.value)}
              className="w-full rounded-md border border-[#E2E8F0] bg-white px-2.5 py-1.5 text-xs dark:border-[#273449] dark:bg-[#0F172A]"
            />
          </div>
          <div>
            <label htmlFor="flt-search" className="mb-1 block text-[11px] font-medium text-[#64748B] dark:text-slate-400">
              Keyword
            </label>
            <div className="relative">
              <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[#64748B]" />
              <input
                id="flt-search"
                type="text"
                aria-label="Description keyword"
                placeholder="Search description…"
                value={searchText}
                onChange={(e) => setSearchText(e.target.value)}
                className="w-full rounded-md border border-[#E2E8F0] bg-white py-1.5 pl-8 pr-2.5 text-xs dark:border-[#273449] dark:bg-[#0F172A]"
              />
            </div>
          </div>
        </div>

        {/* Category Pills */}
        <div className="flex flex-wrap items-center gap-1.5">
          <span className="text-[11px] font-medium text-[#64748B] dark:text-slate-400">Categories:</span>
          {categories.map((c) => {
            const active = selectedCats.includes(c.slug)
            return (
              <button
                key={c.slug}
                type="button"
                aria-pressed={active}
                onClick={() => toggleCategory(c.slug)}
                className={`rounded-full border px-2.5 py-0.5 text-[11px] font-medium transition ${
                  active
                    ? 'border-[#0F172A] bg-[#0F172A] text-white dark:border-emerald-500 dark:bg-emerald-600'
                    : 'border-[#E2E8F0] bg-white text-slate-700 hover:border-[#059669] dark:border-[#273449] dark:bg-[#0F172A] dark:text-slate-300'
                }`}
              >
                {c.name}
              </button>
            )
          })}
        </div>

        <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
          <div className="flex flex-wrap items-center gap-1.5">
            {activeFilters.length > 0 && (
              <span className="text-[11px] text-[#0F766E] dark:text-teal-400">
                Active: {activeFilters.join(' · ')}
              </span>
            )}
          </div>
          <div className="flex gap-2">
            <button
              type="button"
              onClick={resetFilters}
              className="inline-flex items-center gap-1 rounded-md border border-[#E2E8F0] bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 dark:border-[#273449] dark:bg-[#0F172A] dark:text-slate-300"
            >
              <RotateCcw className="h-3 w-3" />
              Reset
            </button>
            <button
              type="button"
              onClick={() => {
                setPage(1)
                setAppliedVersion((v) => v + 1)
              }}
              className="rounded-md bg-[#0F172A] px-3.5 py-1.5 text-xs font-medium text-white hover:bg-slate-800 dark:bg-[#059669]"
            >
              Apply Filters
            </button>
          </div>
        </div>
      </Card>

      {/* Results Table (Desktop) & Cards (Mobile) */}
      {loading ? (
        <LoadingBlock rows={4} />
      ) : items.length === 0 ? (
        <EmptyState
          icon={<ListOrdered className="h-5 w-5" />}
          title="No transactions found"
          description="Try adjusting your filters or propose a new transaction above."
        />
      ) : (
        <Card className="overflow-hidden">
          {/* Desktop Table */}
          <div className="hidden overflow-x-auto md:block">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-[#E2E8F0] bg-[#F8FAFC] text-[11px] uppercase text-[#64748B] dark:border-[#273449] dark:bg-[#0F172A] dark:text-slate-400">
                <tr>
                  <th className="px-4 py-2.5 font-medium">Date</th>
                  <th className="px-4 py-2.5 font-medium">Merchant / Description</th>
                  <th className="px-4 py-2.5 font-medium">Category</th>
                  <th className="px-4 py-2.5 font-medium">Type</th>
                  <th className="px-4 py-2.5 font-medium">Source</th>
                  <th className="px-4 py-2.5 text-right font-medium">Amount</th>
                  <th className="px-4 py-2.5 text-right font-medium">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                {items.map((tx) => (
                  <tr key={tx.id} className="hover:bg-slate-50/70 dark:hover:bg-slate-800/40">
                    <td className="whitespace-nowrap px-4 py-3 text-[#64748B] tabular-nums dark:text-slate-400">
                      {formatDateReadable(tx.occurred_on)}
                    </td>
                    <td className="max-w-xs px-4 py-3">
                      <div className="flex items-center gap-1.5">
                        <span className="truncate font-medium text-[#0F172A] dark:text-slate-100">
                          {tx.merchant || tx.description || '—'}
                        </span>
                        {tx.source === 'receipt' && (
                          <Badge variant="teal">
                            <Receipt className="h-2.5 w-2.5" />
                            Receipt
                          </Badge>
                        )}
                      </div>
                      {tx.merchant && tx.description && (
                        <p className="truncate text-[11px] text-[#64748B] dark:text-slate-400">
                          {tx.description}
                        </p>
                      )}
                    </td>
                    <td className="px-4 py-3">
                      <Badge variant="neutral">{tx.category_name}</Badge>
                    </td>
                    <td className="px-4 py-3 capitalize text-[#64748B] dark:text-slate-300">
                      {tx.tx_type}
                    </td>
                    <td className="px-4 py-3 text-[#64748B] dark:text-slate-400">
                      {formatSourceLabel(tx.source)}
                    </td>
                    <td
                      className={`whitespace-nowrap px-4 py-3 text-right font-semibold tabular-nums ${
                        tx.tx_type === 'income'
                          ? 'text-[#059669] dark:text-emerald-400'
                          : tx.tx_type === 'refund'
                            ? 'text-[#0F766E] dark:text-teal-400'
                            : 'text-[#0F172A] dark:text-slate-100'
                      }`}
                    >
                      {tx.tx_type === 'income' || tx.tx_type === 'refund' ? '+' : ''}
                      {tx.amount_inr_formatted}
                    </td>
                    <td className="whitespace-nowrap px-4 py-3 text-right">
                      <button
                        type="button"
                        onClick={() => openEdit(tx)}
                        aria-label={`Edit ${tx.merchant || tx.id}`}
                        className="rounded p-1 text-[#64748B] hover:bg-slate-100 hover:text-[#0F172A] dark:hover:bg-slate-800 dark:hover:text-white"
                      >
                        <Edit2 className="h-3.5 w-3.5" />
                      </button>
                      <button
                        type="button"
                        onClick={() => void handleProposeDelete(tx)}
                        aria-label={`Delete ${tx.merchant || tx.id}`}
                        className="ml-1 rounded p-1 text-[#64748B] hover:bg-red-50 hover:text-[#DC2626] dark:hover:bg-red-950/40 dark:hover:text-red-400"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          {/* Mobile Responsive Cards */}
          <div className="divide-y divide-slate-100 md:hidden dark:divide-slate-800">
            {items.map((tx) => (
              <div key={tx.id} className="space-y-2 p-3.5">
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0">
                    <p className="truncate text-sm font-medium text-[#0F172A] dark:text-slate-100">
                      {tx.merchant || tx.description || '—'}
                    </p>
                    <p className="text-[11px] text-[#64748B] tabular-nums dark:text-slate-400">
                      {formatDateReadable(tx.occurred_on)} · {tx.category_name}
                    </p>
                  </div>
                  <p
                    className={`shrink-0 text-sm font-semibold tabular-nums ${
                      tx.tx_type === 'income'
                        ? 'text-[#059669]'
                        : tx.tx_type === 'refund'
                          ? 'text-[#0F766E]'
                          : 'text-[#0F172A] dark:text-slate-100'
                    }`}
                  >
                    {tx.tx_type === 'income' || tx.tx_type === 'refund' ? '+' : ''}
                    {tx.amount_inr_formatted}
                  </p>
                </div>
                <div className="flex items-center justify-between">
                  <div className="flex gap-1.5">
                    <Badge variant="neutral">{tx.tx_type}</Badge>
                    {tx.source === 'receipt' && <Badge variant="teal">Receipt</Badge>}
                  </div>
                  <div className="flex gap-1">
                    <button
                      type="button"
                      onClick={() => openEdit(tx)}
                      className="rounded border border-[#E2E8F0] px-2 py-0.5 text-[11px] dark:border-[#273449]"
                    >
                      Edit
                    </button>
                    <button
                      type="button"
                      onClick={() => void handleProposeDelete(tx)}
                      className="rounded border border-red-200 px-2 py-0.5 text-[11px] text-[#DC2626] dark:border-red-900 dark:text-red-400"
                    >
                      Delete
                    </button>
                  </div>
                </div>
              </div>
            ))}
          </div>

          {/* Pagination */}
          <div className="flex items-center justify-between border-t border-[#E2E8F0] px-4 py-3 text-xs dark:border-[#273449]">
            <span className="text-[#64748B] dark:text-slate-400 tabular-nums">
              Page {page} of {totalPages} ({totalCount} records)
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
                disabled={page >= totalPages}
                onClick={() => setPage((p) => p + 1)}
                className="rounded border border-[#E2E8F0] px-2.5 py-1 disabled:opacity-40 dark:border-[#273449]"
              >
                Next
              </button>
            </div>
          </div>
        </Card>
      )}
    </div>
  )
}
