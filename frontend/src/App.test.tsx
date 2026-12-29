// Copyright (C) 2026 Rohan Vitthal Kadam
// SPDX-License-Identifier: AGPL-3.0-only

import { describe, expect, it, vi, beforeEach } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import App from './App'
import { ApprovalCard } from './components/ApprovalCard'
import { AssistantView } from './components/AssistantView'
import { TransactionsView } from './components/TransactionsView'
import type { ProposedAction } from './types'

describe('FinPilot AI Frontend', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
  })

  it('renders login and registration screen when unauthenticated', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(
      new Response(JSON.stringify({ authenticated: false, user: null, csrf_token: null }), {
        status: 200,
      })
    )

    render(<App />)

    await waitFor(() => {
      expect(screen.getByRole('heading', { name: 'FinPilot AI' })).toBeInTheDocument()
    })
    expect(screen.getAllByRole('button', { name: 'Sign In' }).length).toBeGreaterThanOrEqual(1)
    expect(screen.getByRole('button', { name: 'Create Account' })).toBeInTheDocument()
  })

  it('renders ApprovalCard with confirm and cancel buttons and executes confirm flow', async () => {
    const onResolved = vi.fn()
    const sampleApproval: ProposedAction = {
      approval_id: '11111111-1111-1111-1111-111111111111',
      operation_id: '22222222-2222-2222-2222-222222222222',
      server_name: 'transactions',
      tool_name: 'add_transaction',
      action_type: 'add_transaction',
      summary: "Add expense of ₹1,500.00 in 'food' on 2026-12-24",
      parameters: { tx_type: 'expense', amount_inr: '1500', category_slug: 'food' },
      target_record_id: null,
      target_version: null,
      status: 'pending',
      expires_at: new Date(Date.now() + 300_000).toISOString(),
      created_at: new Date().toISOString(),
    }

    vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          approval: { ...sampleApproval, status: 'executed' },
          execution_result: { status: 'created' },
          idempotency_key: 'ui-2222',
        }),
        { status: 200 }
      )
    )

    render(<ApprovalCard approval={sampleApproval} onResolved={onResolved} />)
    expect(screen.getByText(/Add expense of ₹1,500.00/)).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: /Confirm & Execute/i }))
    await waitFor(() => {
      expect(onResolved).toHaveBeenCalledTimes(1)
    })
    expect(onResolved.mock.calls[0][0].status).toBe('executed')
  })

  it('displays truthful transport, step order, and status in MCP Execution Details', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          reply: 'Total net spending for 2026-12 is ₹40,000.00.',
          status: 'completed',
          proposals: [],
          tool_traces: [
            {
              kind: 'tool_result',
              server_name: 'analytics',
              tool_name: 'get_monthly_expenses',
              qualified_name: 'analytics__get_monthly_expenses',
              transport: 'streamable_http',
              status: 'completed',
              step_order: 1,
              latency_ms: 14.5,
              arguments: { month: '2026-12' },
              result: { net_expense_inr_formatted: '₹40,000.00' },
            },
          ],
          fallback_used: false,
          fallback_reason: null,
          latency_ms: 35.0,
        }),
        { status: 200 }
      )
    )

    render(<AssistantView />)
    const input = screen.getByPlaceholderText(/Ask about your finances/i)
    fireEvent.change(input, { target: { value: 'How much did I spend?' } })
    fireEvent.click(screen.getByRole('button', { name: /Send/i }))

    await waitFor(() => {
      expect(screen.getByText(/MCP Execution Details/i)).toBeInTheDocument()
    })
    fireEvent.click(screen.getByText(/MCP Execution Details/i))
    expect(screen.getByText(/#1 \[analytics\] get_monthly_expenses/)).toBeInTheDocument()
    expect(screen.getByText('Streamable HTTP')).toBeInTheDocument()
    expect(screen.getByText('completed')).toBeInTheDocument()
  })

  it('submits multi-category, strict greater-than, and sorting filters in TransactionsView', async () => {
    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      new Response(
        JSON.stringify({
          items: [],
          page: 1,
          page_size: 15,
          total_count: 0,
          total_pages: 1,
        }),
        { status: 200 }
      )
    )

    render(
      <TransactionsView
        selectedMonth="2026-12"
        categories={[
          { id: '1', slug: 'food', name: 'Food & Dining', kind: 'expense', is_system: true },
          { id: '2', slug: 'groceries', name: 'Groceries', kind: 'expense', is_system: true },
        ]}
      />
    )

    await waitFor(() => expect(fetchSpy).toHaveBeenCalled())
    fireEvent.click(screen.getByRole('button', { name: 'Food & Dining' }))
    fireEvent.click(screen.getByRole('button', { name: 'Groceries' }))
    fireEvent.change(screen.getByLabelText('Amount bound mode'), { target: { value: 'strict' } })
    fireEvent.change(screen.getByLabelText('Minimum or greater-than amount INR'), {
      target: { value: '500' },
    })
    fireEvent.change(screen.getByLabelText('Sort transactions'), {
      target: { value: 'amount_paise:desc' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Apply Filters' }))

    await waitFor(() => {
      const urls = fetchSpy.mock.calls.map((c) => String(c[0]))
      expect(
        urls.some(
          (u) =>
            u.includes('category_slugs=food') &&
            u.includes('category_slugs=groceries') &&
            u.includes('gt_amount_inr=500') &&
            u.includes('sort_by=amount_paise')
        )
      ).toBe(true)
    })

    fireEvent.click(screen.getByRole('button', { name: 'Reset' }))
    await waitFor(() => {
      expect(screen.queryByText(/Active:/i)).not.toBeInTheDocument()
    })
  })
})
