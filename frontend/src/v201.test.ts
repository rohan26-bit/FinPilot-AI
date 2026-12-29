// Copyright (C) 2026 Rohan Vitthal Kadam
// SPDX-License-Identifier: AGPL-3.0-only

import { describe, expect, it } from 'vitest'
import { formatApiErrorMessage } from './api'
import {
  buildReconciledCategorySlices,
  formatDateReadable,
  formatExpenseDeltaLabel,
  formatSavingsDeltaLabel,
  formatSourceLabel,
  pluralize,
} from './components/ui'

describe('v2.0.1 financial & presentation helpers', () => {
  it('reconciles category slices 100% and keeps actual Other distinct from Remaining', () => {
    const cats = [
      { category_slug: 'shopping', category_name: 'Shopping', net_expense_paise: 3318000, net_expense_inr_formatted: '₹33,180.00' },
      { category_slug: 'rent', category_name: 'Rent', net_expense_paise: 2400000, net_expense_inr_formatted: '₹24,000.00' },
      { category_slug: 'food', category_name: 'Food', net_expense_paise: 900000, net_expense_inr_formatted: '₹9,000.00' },
      { category_slug: 'groceries', category_name: 'Groceries', net_expense_paise: 886000, net_expense_inr_formatted: '₹8,860.00' },
      { category_slug: 'travel', category_name: 'Travel', net_expense_paise: 499500, net_expense_inr_formatted: '₹4,995.00' },
      { category_slug: 'other', category_name: 'Other', net_expense_paise: 339700, net_expense_inr_formatted: '₹3,397.00' },
      { category_slug: 'education', category_name: 'Education', net_expense_paise: 325500, net_expense_inr_formatted: '₹3,255.00' },
      { category_slug: 'entertainment', category_name: 'Entertainment', net_expense_paise: 122000, net_expense_inr_formatted: '₹1,220.00' },
      { category_slug: 'subscriptions', category_name: 'Subscriptions', net_expense_paise: 92800, net_expense_inr_formatted: '₹928.00' },
      { category_slug: 'healthcare', category_name: 'Healthcare', net_expense_paise: 44000, net_expense_inr_formatted: '₹440.00' },
    ]
    const res = buildReconciledCategorySlices(cats, 6)
    expect(res.canUseDonut).toBe(true)
    expect(res.groupedCount).toBe(4)
    expect(res.totalNetPaise).toBe(8927500)
    const sliceSum = res.slices.reduce((acc, s) => acc + s.netPaise, 0)
    expect(sliceSum).toBe(8927500)

    const actualOther = res.slices.find((s) => s.slug === 'other')
    const grouped = res.slices.find((s) => s.isGrouped)
    expect(actualOther?.name).toBe('Other')
    expect(grouped?.name).toBe('Remaining (4)')
    expect(grouped?.netPaise).toBe(584300)
    expect(grouped?.groupedSlugs).toEqual(['education', 'entertainment', 'subscriptions', 'healthcare'])
  })

  it('disables donut chart when refunds produce negative net categories or zero total', () => {
    const negRes = buildReconciledCategorySlices([
      { category_slug: 'shopping', category_name: 'Shopping', net_expense_paise: -50000, net_expense_inr_formatted: '-₹500.00' },
      { category_slug: 'food', category_name: 'Food', net_expense_paise: 100000, net_expense_inr_formatted: '₹1,000.00' },
    ])
    expect(negRes.hasNegativeNet).toBe(true)
    expect(negRes.canUseDonut).toBe(false)

    const zeroRes = buildReconciledCategorySlices([])
    expect(zeroRes.canUseDonut).toBe(false)
  })

  it('formats savings vs expense deltas distinctly and handles zero/deficit baselines', () => {
    const decComp = {
      month_a: '2026-11',
      month_b: '2026-12',
      percentage_change: '75.09',
      change_status: 'increased',
      savings_percentage_change: '-27.41',
      savings_change_status: 'decreased',
      is_partial_month_b: true,
      month_b_days_elapsed: 25,
    }
    expect(formatExpenseDeltaLabel(decComp)).toContain('+75.09%')
    expect(formatExpenseDeltaLabel(decComp)).toContain('MTD 25d')
    expect(formatSavingsDeltaLabel(decComp)).toContain('-27.41%')
    expect(formatSavingsDeltaLabel(decComp)).not.toContain('75.09')

    expect(
      formatSavingsDeltaLabel({
        month_a: '2026-11',
        month_b: '2026-12',
        savings_percentage_change: null,
        savings_change_status: 'turned_positive',
      })
    ).toBe('Turned positive vs Nov 2026')
    expect(
      formatSavingsDeltaLabel({
        month_a: '2026-11',
        month_b: '2026-12',
        savings_percentage_change: null,
        savings_change_status: 'deficit_both_periods',
      })
    ).toBe('Deficit in both months')
  })

  it('formats readable source labels and dates without leaking seed', () => {
    expect(formatSourceLabel('seed')).toBe('Demo Data')
    expect(formatSourceLabel('receipt')).toBe('Receipt')
    expect(formatSourceLabel('manual')).toBe('Manual')
    expect(formatDateReadable('2026-12-25')).toMatch(/25 Dec 2026/)
  })

  it('handles empty-period comparisons, friendly errors, and natural plurals', () => {
    expect(
      formatExpenseDeltaLabel({
        month_a: '2024-12',
        percentage_change: null,
        change_status: 'no_comparison_data',
      })
    ).toBe('No comparison available')
    expect(
      formatSavingsDeltaLabel({
        month_a: '2024-12',
        month_b: '2025-01',
        savings_percentage_change: null,
        savings_change_status: 'no_transactions_current_month',
      })
    ).toBe('No transactions this month')
    expect(
      formatExpenseDeltaLabel({
        month_a: '2026-11',
        percentage_change: '0.00',
        change_status: 'unchanged',
      })
    ).toContain('0.00%')
    expect(formatApiErrorMessage('Invalid amount_inr: Monetary amount cannot be negative.', 400)).toBe(
      'Enter a valid positive amount.'
    )
    expect(pluralize(1, 'month')).toBe('1 month')
    expect(pluralize(6, 'month')).toBe('6 months')
    expect(pluralize(1, 'transaction')).toBe('1 transaction')
    expect(pluralize(35, 'transaction')).toBe('35 transactions')
  })
})
