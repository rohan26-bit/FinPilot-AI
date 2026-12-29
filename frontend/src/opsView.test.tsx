// Copyright (C) 2026 Rohan Vitthal Kadam
// SPDX-License-Identifier: AGPL-3.0-only

import { describe, expect, it, vi, afterEach } from 'vitest'
import { render, screen, cleanup } from '@testing-library/react'
import { OpsView } from './components/OpsView'
import { ThemeProvider } from './theme'

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

describe('OpsView pooled HTTP P95, pluralization, and full tool visibility', () => {
  it('displays backend pooled P95 separately from slowest route, singular error label, and all observed tools', async () => {
    const toolSeries = Array.from({ length: 24 }, (_, idx) => ({
      labels: { server: 'analytics', tool: `tool_${String(idx + 1).padStart(2, '0')}`, transport: 'stdio' },
      count: 3,
      sum_ms: 90,
      mean_ms: 30,
      min_ms: 20,
      p50_ms: 30,
      p95_ms: 40,
      max_ms: 40,
      bucket_counts: [0, 0, 0, 3, 3, 3, 3, 3, 3, 3, 3, 3],
    }))

    const statusPayload = {
      status: 'ready',
      essential_ready: true,
      checked_at_utc: '2026-12-26T06:00:00Z',
      dependencies: {
        postgresql: { available: true, latency_ms: 4.2, pool: { size: 6, checked_out: 0 } },
        mcp: {
          transactions: { transport: 'stdio', available: true, active_sessions: 1, protocol_version: '2026-07-28' },
          budgets: { transport: 'stdio', available: true, active_sessions: 2, protocol_version: '2026-07-28' },
          analytics: { transport: 'stdio', available: true, active_sessions: 1, protocol_version: '2026-07-28' },
        },
        ollama: { available: true, model: 'llama3.2:3b' },
        ocr: { available: true, active_jobs: 0, queue_depth: 0, max_workers: 2, max_queued: 4 },
      },
      process: { pid: 1234, rss_mib: 182.5, cpu_seconds_total: 12.3, active_tasks: 4 },
    }

    const metricsPayload = {
      started_at_utc: '2026-12-26T05:55:00Z',
      uptime_seconds: 300,
      scope: 'in_process_local_only',
      process: statusPayload.process,
      metrics: {
        finpilot_http_requests_total: { kind: 'counter', help: 'h', series: [{ labels: {}, value: 230 }] },
        finpilot_http_errors_total: { kind: 'counter', help: 'h', series: [{ labels: {}, value: 1 }] },
        finpilot_http_request_duration_ms: {
          kind: 'histogram',
          help: 'h',
          buckets_ms: [5, 10, 25, 50, 100, 250, 500, 1000, 2500, 5000, 10000, 30000],
          pooled: {
            count: 230,
            sum_ms: 41306.1,
            mean_ms: 179.59,
            min_ms: 100,
            p50_ms: 100,
            p95_ms: 100,
            max_ms: 18406.1,
          },
          slowest_series: {
            labels: { method: 'POST', route: '/api/assistant/chat' },
            count: 1,
            p95_ms: 18406.1,
            max_ms: 18406.1,
          },
          series: [],
        },
        finpilot_mcp_tool_calls_total: { kind: 'counter', help: 'h', series: [{ labels: {}, value: 72 }] },
        finpilot_mcp_tool_failures_total: { kind: 'counter', help: 'h', series: [{ labels: {}, value: 1 }] },
        finpilot_mcp_tool_duration_ms: { kind: 'histogram', help: 'h', series: toolSeries },
        finpilot_llm_requests_total: { kind: 'counter', help: 'h', series: [{ labels: {}, value: 1 }] },
        finpilot_llm_fallbacks_total: { kind: 'counter', help: 'h', series: [{ labels: {}, value: 0 }] },
        finpilot_llm_prose_overrides_total: { kind: 'counter', help: 'h', series: [{ labels: {}, value: 1 }] },
      },
      recent_events: [],
    }

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input)
        return new Response(
          JSON.stringify(url.includes('/status') ? statusPayload : metricsPayload),
          { status: 200, headers: { 'Content-Type': 'application/json' } }
        )
      })
    )

    render(
      <ThemeProvider>
        <OpsView />
      </ThemeProvider>
    )

    expect(await screen.findByText(/Pooled P95 est\. 100\.0 ms/i)).toBeInTheDocument()
    expect(screen.getByText(/1 error · Mean 179\.6 ms/i)).toBeInTheDocument()
    expect(screen.getByText(/Slowest route:/i)).toBeInTheDocument()
    expect(screen.getByText(/POST \/api\/assistant\/chat/)).toBeInTheDocument()
    expect(screen.getByText(/1 failure · 24 observed tools/i)).toBeInTheDocument()
    expect(screen.getByText(/1 call · 0 fallbacks · 1 grounded override/i)).toBeInTheDocument()
    expect(screen.getAllByText('1 active session').length).toBe(2)
    expect(screen.getByText('Showing all 24 observed tools · P95 est. from histogram buckets')).toBeInTheDocument()
    expect(screen.getByText('tool_24')).toBeInTheDocument()
  })
})
