// Copyright (C) 2026 Rohan Vitthal Kadam
// SPDX-License-Identifier: AGPL-3.0-only

import { useCallback, useEffect, useState } from 'react'
import {
  Activity,
  CheckCircle2,
  Cpu,
  Database,
  FileBarChart2,
  Pause,
  Play,
  RefreshCw,
  Server,
  ShieldAlert,
  Sparkles,
  Sun,
  Moon,
  AlertTriangle,
  ScanLine,
} from 'lucide-react'
import { FinPilotLogo } from './FinPilotLogo'
import { useTheme } from '../theme'

interface HistogramSeries {
  labels: Record<string, string>
  count: number
  sum_ms: number
  mean_ms: number | null
  min_ms: number | null
  p50_ms: number | null
  p95_ms: number | null
  max_ms: number | null
  bucket_counts?: number[]
  percentile_method?: string
}

interface PooledHistogram {
  count: number
  sum_ms: number
  mean_ms: number | null
  min_ms: number | null
  p50_ms: number | null
  p95_ms: number | null
  max_ms: number | null
  bucket_counts?: number[]
  percentile_method?: string
}

interface SlowestSeries {
  labels: Record<string, string>
  count: number
  p95_ms: number | null
  max_ms: number | null
}

interface ScalarSeries {
  labels: Record<string, string>
  value: number
}

interface MetricBlock {
  kind: 'counter' | 'gauge' | 'histogram'
  help: string
  buckets_ms?: number[]
  percentile_method?: string
  pooled?: PooledHistogram
  slowest_series?: SlowestSeries | null
  series: Array<ScalarSeries | HistogramSeries>
}

interface OpsCapabilities {
  discovered_from_active_sessions: boolean
  total_tools: number
  authorized_tools: number
  read_only_tools: number
  approval_required_tools: number
  total_resources: number
  total_prompts: number
  tools: Array<{
    qualified_name: string
    server: string
    tool: string
    authorized: boolean
    requires_approval: boolean
    read_only: boolean
    param_names: string[]
  }>
}

interface OpsStatusPayload {
  status: 'ready' | 'degraded' | 'unavailable'
  essential_ready: boolean
  checked_at_utc: string
  dependencies: {
    postgresql: {
      available: boolean
      latency_ms?: number
      pool?: { size?: number; checked_out?: number }
      error_class?: string
    }
    mcp: Record<
      string,
      {
        transport: string
        available: boolean | null
        active_sessions?: number
        protocol_version?: string | null
        last_error_class?: string | null
      }
    >
    ollama: { available: boolean; model?: string; error_class?: string | null }
    ocr: {
      available: boolean
      initialized?: boolean
      active_jobs?: number
      queue_depth?: number
      max_workers?: number
      max_queued?: number
    }
  }
  process: {
    pid: number
    rss_mib: number | null
    cpu_seconds_total: number | null
    active_tasks: number
  }
  mcp_capabilities?: OpsCapabilities
}

interface OpsEvent {
  timestamp: string
  component: string
  event: string
  outcome: string
  correlation_id?: string
  duration_ms?: number
  mcp_server?: string
  tool_name?: string
  transport?: string
  error_class?: string
}

interface OpsMetricsPayload {
  started_at_utc: string
  uptime_seconds: number
  scope: string
  process: OpsStatusPayload['process']
  metrics: Record<string, MetricBlock>
  recent_events: OpsEvent[]
}

function sumCounter(metrics: Record<string, MetricBlock> | undefined, name: string, match?: Record<string, string>): number {
  const block = metrics?.[name]
  if (!block || block.kind !== 'counter') return 0
  let total = 0
  for (const s of block.series as ScalarSeries[]) {
    if (match && Object.entries(match).some(([k, v]) => s.labels[k] !== v)) continue
    total += Number(s.value || 0)
  }
  return Math.round(total)
}

function histSeries(metrics: Record<string, MetricBlock> | undefined, name: string): HistogramSeries[] {
  const block = metrics?.[name]
  if (!block || block.kind !== 'histogram') return []
  return block.series as HistogramSeries[]
}

function plural(count: number, singular: string, pluralForm?: string): string {
  return `${count} ${count === 1 ? singular : pluralForm || `${singular}s`}`
}

function estimatePercentileFromBuckets(
  bucketCounts: number[],
  buckets: number[],
  count: number,
  minimum: number,
  maximum: number,
  pct: number
): number | null {
  if (count === 0) return null
  const target = count * pct
  let prevBound = 0
  let prevCount = 0
  for (let i = 0; i < buckets.length; i += 1) {
    const bound = buckets[i]
    const c = bucketCounts[i]
    if (c >= target) {
      const span = Math.max(c - prevCount, 1)
      const frac = (target - prevCount) / span
      const est = prevBound + frac * (bound - prevBound)
      return Math.round(Math.max(minimum, Math.min(maximum, est)) * 100) / 100
    }
    prevBound = bound
    prevCount = c
  }
  return Math.round(maximum * 100) / 100
}

function pooledSummary(
  block: MetricBlock | undefined,
  filter?: (s: HistogramSeries) => boolean
): { count: number; mean_ms: number | null; p95_ms: number | null; max_ms: number | null } {
  if (!block || block.kind !== 'histogram') {
    return { count: 0, mean_ms: null, p95_ms: null, max_ms: null }
  }
  // Always prefer the backend-computed pooled summary for unfiltered global histograms.
  if (!filter && block.pooled) {
    return {
      count: block.pooled.count,
      mean_ms: block.pooled.mean_ms,
      p95_ms: block.pooled.p95_ms,
      max_ms: block.pooled.max_ms,
    }
  }
  const selected = (block.series as HistogramSeries[]).filter((s) => (!filter || filter(s)) && s.count > 0)
  if (selected.length === 0) return { count: 0, mean_ms: null, p95_ms: null, max_ms: null }
  const buckets = block.buckets_ms || []
  let count = 0
  let sum = 0
  let minMs = Number.POSITIVE_INFINITY
  let maxMs = 0
  const pooledCounts = buckets.length > 0 ? new Array<number>(buckets.length).fill(0) : []
  let canPoolBuckets = buckets.length > 0

  for (const s of selected) {
    count += s.count
    sum += s.sum_ms
    if (s.min_ms !== null && s.min_ms < minMs) minMs = s.min_ms
    if (s.max_ms !== null && s.max_ms > maxMs) maxMs = s.max_ms
    if (canPoolBuckets && s.bucket_counts && s.bucket_counts.length === buckets.length) {
      for (let i = 0; i < buckets.length; i += 1) {
        pooledCounts[i] += s.bucket_counts[i]
      }
    } else {
      canPoolBuckets = false
    }
  }

  return {
    count,
    mean_ms: Math.round((sum / count) * 100) / 100,
    p95_ms: canPoolBuckets
      ? estimatePercentileFromBuckets(pooledCounts, buckets, count, minMs, maxMs, 0.95)
      : selected.length === 1
        ? selected[0].p95_ms
        : null,
    max_ms: Math.round(maxMs * 100) / 100,
  }
}

function fmtMs(val: number | null | undefined): string {
  if (val === null || val === undefined) return '—'
  return `${val.toFixed(1)} ms`
}

function formatUptime(sec: number): string {
  const h = Math.floor(sec / 3600)
  const m = Math.floor((sec % 3600) / 60)
  const s = Math.floor(sec % 60)
  if (h > 0) return `${h}h ${m}m ${s}s`
  if (m > 0) return `${m}m ${s}s`
  return `${s}s`
}

export function OpsView() {
  const { resolvedTheme, toggleTheme } = useTheme()
  const [statusData, setStatusData] = useState<OpsStatusPayload | null>(null)
  const [metricsData, setMetricsData] = useState<OpsMetricsPayload | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  const [paused, setPaused] = useState(false)

  const refresh = useCallback(async () => {
    try {
      const [sRes, mRes] = await Promise.all([
        fetch('/api/ops/status', { cache: 'no-store' }),
        fetch('/api/ops/metrics', { cache: 'no-store' }),
      ])
      if (sRes.status === 403 || mRes.status === 403) {
        setError('Operational diagnostics are restricted to authorized loopback access.')
        setStatusData(null)
        setMetricsData(null)
        return
      }
      if (!sRes.ok || !mRes.ok) {
        setError(`Diagnostics unavailable (status ${sRes.status}/${mRes.status}).`)
        return
      }
      setStatusData((await sRes.json()) as OpsStatusPayload)
      setMetricsData((await mRes.json()) as OpsMetricsPayload)
      setError(null)
    } catch {
      setError('Unable to reach local backend diagnostics endpoints.')
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void refresh()
    if (paused) return
    const timer = window.setInterval(() => void refresh(), 10000)
    return () => window.clearInterval(timer)
  }, [paused, refresh])

  const metrics = metricsData?.metrics
  const totalHttp = sumCounter(metrics, 'finpilot_http_requests_total')
  const totalHttpErr = sumCounter(metrics, 'finpilot_http_errors_total')
  const httpHistBlock = metrics?.finpilot_http_request_duration_ms
  const httpLatency = pooledSummary(httpHistBlock)
  const slowestHttpRoute = httpHistBlock?.slowest_series || null
  const mcpToolSeries = histSeries(metrics, 'finpilot_mcp_tool_duration_ms')
  const mcpTotalCalls = sumCounter(metrics, 'finpilot_mcp_tool_calls_total')
  const mcpFailures = sumCounter(metrics, 'finpilot_mcp_tool_failures_total')
  const mcpTransportFailures = sumCounter(metrics, 'finpilot_mcp_transport_failures_total')
  const mcpAuthRejections = sumCounter(metrics, 'finpilot_mcp_auth_rejections_total')
  const mcpTimeouts = sumCounter(metrics, 'finpilot_mcp_timeouts_total')
  const mcpReconnects = sumCounter(metrics, 'finpilot_mcp_reconnects_total')
  const llmRequests = sumCounter(metrics, 'finpilot_llm_requests_total')
  const llmInvoked = sumCounter(metrics, 'finpilot_llm_model_invoked_total')
  const llmDetHandled = sumCounter(metrics, 'finpilot_llm_deterministic_total')
  const llmClarifications = sumCounter(metrics, 'finpilot_llm_clarifications_total')
  const llmMultiCompleted = sumCounter(metrics, 'finpilot_llm_multi_intent_total', { outcome: 'completed' })
  const llmFallbacks = sumCounter(metrics, 'finpilot_llm_fallbacks_total')
  const llmOverrides = sumCounter(metrics, 'finpilot_llm_prose_overrides_total')
  const llmPromptTokens = sumCounter(metrics, 'finpilot_llm_tokens_total', { kind: 'prompt' })
  const llmCompletionTokens = sumCounter(metrics, 'finpilot_llm_tokens_total', { kind: 'completion' })
  const llmRetrievalLatency = pooledSummary(metrics?.finpilot_llm_candidate_retrieval_duration_ms)
  const groundingReasons = (metrics?.finpilot_llm_grounding_reasons_total?.series as ScalarSeries[] | undefined) || []
  const llmLatency = pooledSummary(metrics?.finpilot_llm_inference_duration_ms)
  const ocrLatency = pooledSummary(metrics?.finpilot_ocr_processing_duration_ms)
  const pdfLatency = pooledSummary(metrics?.finpilot_report_generation_duration_ms, (s) => s.labels.format === 'pdf')
  const xlsxLatency = pooledSummary(metrics?.finpilot_report_generation_duration_ms, (s) => s.labels.format === 'xlsx')
  const ocrSuccess = sumCounter(metrics, 'finpilot_ocr_jobs_total', { outcome: 'success' })
  const ocrFailed = sumCounter(metrics, 'finpilot_ocr_jobs_total', { outcome: 'failed' }) + sumCounter(metrics, 'finpilot_ocr_jobs_total', { outcome: 'timeout' })
  const approvalsConfirmed = sumCounter(metrics, 'finpilot_approvals_total', { action: 'confirmed' })
  const approvalsExecuted = sumCounter(metrics, 'finpilot_approvals_total', { action: 'executed' })
  const approvalsReconciled = sumCounter(metrics, 'finpilot_approvals_total', { action: 'reconciled' })

  const overallBadge =
    statusData?.status === 'ready'
      ? 'bg-emerald-50 text-emerald-700 border-emerald-200 dark:bg-emerald-950/40 dark:text-emerald-300 dark:border-emerald-800'
      : statusData?.status === 'degraded'
        ? 'bg-amber-50 text-amber-800 border-amber-200 dark:bg-amber-950/40 dark:text-amber-300 dark:border-amber-800'
        : 'bg-rose-50 text-rose-700 border-rose-200 dark:bg-rose-950/40 dark:text-rose-300 dark:border-rose-900'

  return (
    <div className="min-h-screen bg-[#F8FAFC] text-[#0F172A] dark:bg-[#0B1120] dark:text-slate-100">
      <header className="border-b border-[#E2E8F0] bg-white px-4 py-3 sm:px-6 dark:border-[#1E293B] dark:bg-[#0F172A]">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-3">
            <FinPilotLogo size={28} />
            <div>
              <h1 className="text-sm font-semibold tracking-tight">FinPilot Local Operations</h1>
              <p className="text-[11px] text-[#64748B] dark:text-slate-400">
                Loopback-only runtime diagnostics · zero customer financial records
              </p>
            </div>
            {statusData && (
              <span className={`ml-2 inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 text-[11px] font-medium capitalize ${overallBadge}`}>
                {statusData.status === 'ready' ? <CheckCircle2 className="h-3 w-3" /> : <AlertTriangle className="h-3 w-3" />}
                {statusData.status}
              </span>
            )}
          </div>
          <div className="flex items-center gap-2 text-xs">
            <button
              type="button"
              onClick={() => setPaused((p) => !p)}
              className="inline-flex items-center gap-1 rounded-md border border-[#E2E8F0] bg-white px-2.5 py-1.5 hover:bg-slate-50 dark:border-[#273449] dark:bg-[#1E293B]"
            >
              {paused ? <Play className="h-3.5 w-3.5 text-[#059669]" /> : <Pause className="h-3.5 w-3.5 text-[#64748B]" />}
              {paused ? 'Resume' : 'Pause'}
            </button>
            <button
              type="button"
              onClick={() => void refresh()}
              className="inline-flex items-center gap-1 rounded-md border border-[#E2E8F0] bg-white px-2.5 py-1.5 hover:bg-slate-50 dark:border-[#273449] dark:bg-[#1E293B]"
            >
              <RefreshCw className="h-3.5 w-3.5" />
              Refresh
            </button>
            <button
              type="button"
              onClick={toggleTheme}
              aria-label="Toggle theme"
              className="rounded-md border border-[#E2E8F0] bg-white p-1.5 hover:bg-slate-50 dark:border-[#273449] dark:bg-[#1E293B]"
            >
              {resolvedTheme === 'dark' ? <Sun className="h-3.5 w-3.5" /> : <Moon className="h-3.5 w-3.5" />}
            </button>
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-7xl space-y-6 px-4 py-6 sm:px-6">
        {loading && (
          <div className="rounded-lg border border-[#E2E8F0] bg-white p-6 text-xs text-[#64748B] dark:border-[#1E293B] dark:bg-[#0F172A]">
            Loading runtime status and operational metrics…
          </div>
        )}

        {error && (
          <div role="alert" className="flex items-center gap-2 rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-xs text-red-800 dark:border-red-900 dark:bg-red-950/40 dark:text-red-300">
            <ShieldAlert className="h-4 w-4 shrink-0" />
            {error}
          </div>
        )}

        {statusData && metricsData && (
          <>
            {/* Dependency Status Grid */}
            <section>
              <h2 className="mb-3 text-xs font-semibold uppercase tracking-wide text-[#64748B] dark:text-slate-400">
                Dependency & Runtime Status
              </h2>
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
                <div className="rounded-lg border border-[#E2E8F0] bg-white p-4 dark:border-[#1E293B] dark:bg-[#0F172A]">
                  <div className="flex items-center justify-between">
                    <span className="flex items-center gap-1.5 text-xs font-medium">
                      <Database className="h-3.5 w-3.5 text-[#0F766E]" /> PostgreSQL
                    </span>
                    <span className={`text-[11px] font-medium ${statusData.dependencies.postgresql.available ? 'text-[#059669]' : 'text-[#DC2626]'}`}>
                      {statusData.dependencies.postgresql.available ? 'Healthy' : 'Unavailable'}
                    </span>
                  </div>
                  <p className="mt-2 text-lg font-semibold tabular-nums">
                    {fmtMs(statusData.dependencies.postgresql.latency_ms)}
                  </p>
                  <p className="mt-0.5 text-[11px] text-[#64748B] dark:text-slate-400">
                    Pool {statusData.dependencies.postgresql.pool?.checked_out ?? 0}/{statusData.dependencies.postgresql.pool?.size ?? 0} checked out
                  </p>
                </div>

                <div className="rounded-lg border border-[#E2E8F0] bg-white p-4 dark:border-[#1E293B] dark:bg-[#0F172A]">
                  <div className="flex items-center justify-between">
                    <span className="flex items-center gap-1.5 text-xs font-medium">
                      <Sparkles className="h-3.5 w-3.5 text-[#059669]" /> Local Ollama
                    </span>
                    <span className={`text-[11px] font-medium ${statusData.dependencies.ollama.available ? 'text-[#059669]' : 'text-[#D97706]'}`}>
                      {statusData.dependencies.ollama.available ? 'Available' : 'Degraded'}
                    </span>
                  </div>
                  <p className="mt-2 truncate text-sm font-semibold">
                    {statusData.dependencies.ollama.model || '—'}
                  </p>
                  <p className="mt-1 text-[11px] text-[#64748B] tabular-nums dark:text-slate-400">
                    {plural(llmRequests, 'call')} · {plural(llmFallbacks, 'fallback')} · {plural(llmOverrides, 'grounded override')}
                  </p>
                </div>

                <div className="rounded-lg border border-[#E2E8F0] bg-white p-4 dark:border-[#1E293B] dark:bg-[#0F172A]">
                  <div className="flex items-center justify-between">
                    <span className="flex items-center gap-1.5 text-xs font-medium">
                      <ScanLine className="h-3.5 w-3.5 text-[#0F766E]" /> OCR Worker
                    </span>
                    <span className={`text-[11px] font-medium ${statusData.dependencies.ocr.available ? 'text-[#059669]' : 'text-[#DC2626]'}`}>
                      {statusData.dependencies.ocr.available ? 'Ready' : 'Offline'}
                    </span>
                  </div>
                  <p className="mt-2 text-lg font-semibold tabular-nums">
                    {statusData.dependencies.ocr.active_jobs ?? 0}/{statusData.dependencies.ocr.max_workers ?? 2} active
                  </p>
                  <p className="mt-0.5 text-[11px] text-[#64748B] tabular-nums dark:text-slate-400">
                    Queue {statusData.dependencies.ocr.queue_depth ?? 0}/{statusData.dependencies.ocr.max_queued ?? 4} · {ocrSuccess} ok / {ocrFailed} err
                  </p>
                </div>

                <div className="rounded-lg border border-[#E2E8F0] bg-white p-4 dark:border-[#1E293B] dark:bg-[#0F172A]">
                  <div className="flex items-center justify-between">
                    <span className="flex items-center gap-1.5 text-xs font-medium">
                      <Cpu className="h-3.5 w-3.5 text-[#0F172A] dark:text-slate-300" /> Process
                    </span>
                    <span className="text-[11px] text-[#64748B] tabular-nums dark:text-slate-400">
                      Up {formatUptime(metricsData.uptime_seconds)}
                    </span>
                  </div>
                  <p className="mt-2 text-lg font-semibold tabular-nums">
                    {statusData.process.rss_mib !== null ? `${statusData.process.rss_mib.toFixed(1)} MiB` : '—'}
                  </p>
                  <p className="mt-0.5 text-[11px] text-[#64748B] tabular-nums dark:text-slate-400">
                    CPU {statusData.process.cpu_seconds_total?.toFixed(2) ?? '—'}s · {statusData.process.active_tasks} tasks
                  </p>
                </div>
              </div>
            </section>

            {/* MCP Servers */}
            <section>
              <h2 className="mb-3 text-xs font-semibold uppercase tracking-wide text-[#64748B] dark:text-slate-400">
                MCP Servers & Active Transports
              </h2>
              <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
                {Object.entries(statusData.dependencies.mcp).map(([name, info]) => {
                  const stateLabel = info.available === true ? 'Online' : info.available === false ? 'Unavailable' : 'Idle (on-demand)'
                  const stateColor = info.available === true ? 'text-[#059669]' : info.available === false ? 'text-[#DC2626]' : 'text-[#64748B]'
                  return (
                    <div key={name} className="rounded-lg border border-[#E2E8F0] bg-white p-4 dark:border-[#1E293B] dark:bg-[#0F172A]">
                      <div className="flex items-center justify-between">
                        <span className="flex items-center gap-1.5 text-xs font-semibold capitalize">
                          <Server className="h-3.5 w-3.5 text-[#0F766E]" /> {name}
                        </span>
                        <span className={`text-[11px] font-medium ${stateColor}`}>{stateLabel}</span>
                      </div>
                      <div className="mt-2 flex flex-wrap gap-2 text-[11px] text-[#64748B] dark:text-slate-400">
                        <span className="rounded border border-[#E2E8F0] px-1.5 py-0.5 font-mono dark:border-[#273449]">
                          {info.transport}
                        </span>
                        {info.protocol_version && (
                          <span className="rounded border border-[#E2E8F0] px-1.5 py-0.5 font-mono dark:border-[#273449]">
                            {info.protocol_version}
                          </span>
                        )}
                        <span className="tabular-nums">{plural(info.active_sessions ?? 0, 'active session')}</span>
                      </div>
                      {info.last_error_class && (
                        <p className="mt-1.5 text-[11px] text-[#DC2626]">Last error: {info.last_error_class}</p>
                      )}
                    </div>
                  )
                })}
              </div>
            </section>

            {/* Telemetry Summary Cards */}
            <section className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
              <div className="rounded-lg border border-[#E2E8F0] bg-white p-4 dark:border-[#1E293B] dark:bg-[#0F172A]">
                <p className="flex items-center gap-1.5 text-xs text-[#64748B] dark:text-slate-400">
                  <Activity className="h-3.5 w-3.5" /> HTTP API Traffic
                </p>
                <p className="mt-1.5 text-xl font-semibold tabular-nums">{totalHttp}</p>
                <p className="mt-0.5 text-[11px] text-[#64748B] tabular-nums dark:text-slate-400">
                  {plural(totalHttpErr, 'error')} · Mean {fmtMs(httpLatency.mean_ms)} · Pooled P95 est. {fmtMs(httpLatency.p95_ms)}
                </p>
                {slowestHttpRoute && (
                  <p className="mt-1 break-words text-[10px] leading-snug text-[#64748B] tabular-nums dark:text-slate-400" title="Slowest individual route P95 estimate (separate from pooled global P95)">
                    Slowest route: <span className="font-mono">{slowestHttpRoute.labels.method} {slowestHttpRoute.labels.route}</span> ({fmtMs(slowestHttpRoute.p95_ms)}, n={slowestHttpRoute.count})
                  </p>
                )}
              </div>
              <div className="rounded-lg border border-[#E2E8F0] bg-white p-4 dark:border-[#1E293B] dark:bg-[#0F172A]">
                <p className="text-xs text-[#64748B] dark:text-slate-400">MCP Tool Executions</p>
                <p className="mt-1.5 text-xl font-semibold tabular-nums">{mcpTotalCalls}</p>
                <p className="mt-0.5 text-[11px] text-[#64748B] tabular-nums dark:text-slate-400">
                  {plural(mcpFailures, 'failure')} · {plural(mcpToolSeries.length, 'observed tool')}
                </p>
                <p className="mt-1 text-[10px] text-[#64748B] tabular-nums dark:text-slate-400">
                  {plural(mcpTransportFailures, 'transport error')} · {plural(mcpAuthRejections, 'auth rejection')} · {plural(mcpTimeouts, 'timeout')} · {plural(mcpReconnects, 'reconnect')}
                </p>
              </div>
              <div className="rounded-lg border border-[#E2E8F0] bg-white p-4 dark:border-[#1E293B] dark:bg-[#0F172A]">
                <p className="flex items-center gap-1.5 text-xs text-[#64748B] dark:text-slate-400">
                  <FileBarChart2 className="h-3.5 w-3.5" /> Reports & OCR
                </p>
                <p className="mt-1.5 text-sm font-semibold tabular-nums">
                  PDF {fmtMs(pdfLatency.mean_ms)} · XLSX {fmtMs(xlsxLatency.mean_ms)}
                </p>
                <p className="mt-1 text-[11px] text-[#64748B] tabular-nums dark:text-slate-400">
                  OCR mean {fmtMs(ocrLatency.mean_ms)} · LLM mean {fmtMs(llmLatency.mean_ms)}
                </p>
              </div>
              <div className="rounded-lg border border-[#E2E8F0] bg-white p-4 dark:border-[#1E293B] dark:bg-[#0F172A]">
                <p className="text-xs text-[#64748B] dark:text-slate-400">Approval Lifecycle</p>
                <p className="mt-1.5 text-xl font-semibold tabular-nums">{approvalsExecuted}</p>
                <p className="mt-0.5 text-[11px] text-[#64748B] tabular-nums dark:text-slate-400">
                  {approvalsConfirmed} confirmed · {approvalsReconciled} reconciled
                </p>
              </div>
            </section>

            {/* AI Diagnostics & Sanitized Execution Pipeline */}
            <section className="grid grid-cols-1 gap-3 lg:grid-cols-2">
              <div className="rounded-lg border border-[#E2E8F0] bg-white p-4 dark:border-[#1E293B] dark:bg-[#0F172A]">
                <h2 className="text-xs font-semibold uppercase tracking-wide text-[#64748B] dark:text-slate-400">
                  AI Assistant Diagnostics (Metadata Only)
                </h2>
                <div className="mt-3 grid grid-cols-2 gap-x-4 gap-y-2 text-xs sm:grid-cols-3">
                  <div>
                    <p className="text-[10px] text-[#64748B] dark:text-slate-400">Model Invoked</p>
                    <p className="font-semibold tabular-nums">{llmInvoked}</p>
                  </div>
                  <div>
                    <p className="text-[10px] text-[#64748B] dark:text-slate-400">Deterministic Turns</p>
                    <p className="font-semibold tabular-nums">{llmDetHandled}</p>
                  </div>
                  <div>
                    <p className="text-[10px] text-[#64748B] dark:text-slate-400">Multi-Intent Completed</p>
                    <p className="font-semibold tabular-nums">{llmMultiCompleted}</p>
                  </div>
                  <div>
                    <p className="text-[10px] text-[#64748B] dark:text-slate-400">Clarifications</p>
                    <p className="font-semibold tabular-nums">{llmClarifications}</p>
                  </div>
                  <div>
                    <p className="text-[10px] text-[#64748B] dark:text-slate-400">Retrieval Mean</p>
                    <p className="font-semibold tabular-nums">{fmtMs(llmRetrievalLatency.mean_ms)}</p>
                  </div>
                  <div>
                    <p className="text-[10px] text-[#64748B] dark:text-slate-400">Tokens (P / C)</p>
                    <p className="font-semibold tabular-nums">{llmPromptTokens} / {llmCompletionTokens}</p>
                  </div>
                </div>
                {groundingReasons.length > 0 && (
                  <div className="mt-3 flex flex-wrap gap-1.5 border-t border-slate-100 pt-2 dark:border-slate-800">
                    {groundingReasons.map((r) => (
                      <span
                        key={r.labels.category}
                        className="rounded border border-amber-200 bg-amber-50 px-1.5 py-0.5 font-mono text-[10px] text-amber-800 dark:border-amber-800 dark:bg-amber-950/40 dark:text-amber-300"
                      >
                        {r.labels.category}: {Math.round(r.value)}
                      </span>
                    ))}
                  </div>
                )}
              </div>

              <div className="rounded-lg border border-[#E2E8F0] bg-white p-4 dark:border-[#1E293B] dark:bg-[#0F172A]">
                <h2 className="text-xs font-semibold uppercase tracking-wide text-[#64748B] dark:text-slate-400">
                  MCP Capability Inventory & Pipeline
                </h2>
                {statusData.mcp_capabilities && statusData.mcp_capabilities.total_tools > 0 ? (
                  <div className="mt-3 grid grid-cols-2 gap-x-4 gap-y-2 text-xs sm:grid-cols-3">
                    <div>
                      <p className="text-[10px] text-[#64748B] dark:text-slate-400">Authorized Tools</p>
                      <p className="font-semibold tabular-nums">
                        {statusData.mcp_capabilities.authorized_tools}/{statusData.mcp_capabilities.total_tools}
                      </p>
                    </div>
                    <div>
                      <p className="text-[10px] text-[#64748B] dark:text-slate-400">Read-Only / Approval</p>
                      <p className="font-semibold tabular-nums">
                        {statusData.mcp_capabilities.read_only_tools} / {statusData.mcp_capabilities.approval_required_tools}
                      </p>
                    </div>
                    <div>
                      <p className="text-[10px] text-[#64748B] dark:text-slate-400">Resources / Prompts</p>
                      <p className="font-semibold tabular-nums">
                        {statusData.mcp_capabilities.total_resources} / {statusData.mcp_capabilities.total_prompts}
                      </p>
                    </div>
                  </div>
                ) : (
                  <p className="mt-2 text-[11px] text-[#64748B] dark:text-slate-400">
                    No active discovered session registries yet (passive mode does not spawn synthetic sessions).
                  </p>
                )}
                <p className="mt-3 border-t border-slate-100 pt-2 text-[10px] leading-relaxed text-[#64748B] dark:border-slate-800 dark:text-slate-400">
                  Trace stages: Request → Intent → Retrieval → Planning → MCP Execution / Proposal → Financial Validation → Completion (no prompts, amounts, or hidden reasoning exposed).
                </p>
              </div>
            </section>

            {/* MCP Tool Performance Table */}
            <section className="rounded-lg border border-[#E2E8F0] bg-white dark:border-[#1E293B] dark:bg-[#0F172A]">
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[#E2E8F0] px-4 py-3 dark:border-[#1E293B]">
                <h2 className="text-xs font-semibold uppercase tracking-wide text-[#64748B] dark:text-slate-400">
                  Observed MCP Tool Latency Distribution
                </h2>
                <span className="text-[11px] text-[#64748B] tabular-nums dark:text-slate-400">
                  Showing all {plural(mcpToolSeries.length, 'observed tool')} · P95 est. from histogram buckets
                </span>
              </div>
              {mcpToolSeries.length === 0 ? (
                <p className="px-4 py-6 text-xs text-[#64748B] dark:text-slate-400">
                  No MCP tool invocations recorded since process startup.
                </p>
              ) : (
                <div
                  className="max-h-[460px] overflow-auto focus:outline-none focus:ring-2 focus:ring-[#059669]/40"
                  tabIndex={0}
                  role="region"
                  aria-label="Observed MCP tool latency table"
                >
                  <table className="w-full min-w-[640px] text-left text-xs">
                    <thead className="sticky top-0 bg-[#F8FAFC] text-[11px] uppercase text-[#64748B] dark:bg-[#0B1120] dark:text-slate-400">
                      <tr>
                        <th className="px-4 py-2 font-medium">Server</th>
                        <th className="px-4 py-2 font-medium">Tool</th>
                        <th className="px-4 py-2 font-medium">Transport</th>
                        <th className="px-4 py-2 text-right font-medium">Calls</th>
                        <th className="px-4 py-2 text-right font-medium">Mean</th>
                        <th className="px-4 py-2 text-right font-medium">P95 est.</th>
                        <th className="px-4 py-2 text-right font-medium">Max</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                      {mcpToolSeries.map((s) => (
                        <tr key={`${s.labels.server}:${s.labels.tool}:${s.labels.transport}`}>
                          <td className="px-4 py-2 font-medium capitalize">{s.labels.server}</td>
                          <td className="px-4 py-2 font-mono text-[11px]">{s.labels.tool}</td>
                          <td className="px-4 py-2 text-[#64748B] dark:text-slate-400">{s.labels.transport}</td>
                          <td className="px-4 py-2 text-right tabular-nums">{s.count}</td>
                          <td className="px-4 py-2 text-right tabular-nums">{fmtMs(s.mean_ms)}</td>
                          <td className="px-4 py-2 text-right tabular-nums">{fmtMs(s.p95_ms)}</td>
                          <td className="px-4 py-2 text-right tabular-nums">{fmtMs(s.max_ms)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </section>

            {/* Recent Sanitized Operational Events */}
            <section className="rounded-lg border border-[#E2E8F0] bg-white dark:border-[#1E293B] dark:bg-[#0F172A]">
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[#E2E8F0] px-4 py-3 dark:border-[#1E293B]">
                <h2 className="text-xs font-semibold uppercase tracking-wide text-[#64748B] dark:text-slate-400">
                  Recent Sanitized Operational Events (Bounded Ring Buffer)
                </h2>
                <span className="text-[11px] text-[#64748B] tabular-nums dark:text-slate-400">
                  Showing {Math.min(25, metricsData.recent_events.length)} of {metricsData.recent_events.length} buffered events
                </span>
              </div>
              {metricsData.recent_events.length === 0 ? (
                <p className="px-4 py-6 text-xs text-[#64748B] dark:text-slate-400">
                  No operational events recorded yet since startup.
                </p>
              ) : (
                <div
                  className="overflow-x-auto focus:outline-none focus:ring-2 focus:ring-[#059669]/40"
                  tabIndex={0}
                  role="region"
                  aria-label="Recent sanitized operational events table"
                >
                  <table className="w-full min-w-[680px] text-left text-xs">
                    <thead className="bg-[#F8FAFC] text-[11px] uppercase text-[#64748B] dark:bg-[#0B1120] dark:text-slate-400">
                      <tr>
                        <th className="px-4 py-2 font-medium">UTC Time</th>
                        <th className="px-4 py-2 font-medium">Component</th>
                        <th className="px-4 py-2 font-medium">Event</th>
                        <th className="px-4 py-2 font-medium">Outcome</th>
                        <th className="px-4 py-2 font-medium">Target</th>
                        <th className="px-4 py-2 text-right font-medium">Duration</th>
                        <th className="px-4 py-2 font-medium">Correlation ID</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                      {metricsData.recent_events.slice(0, 25).map((ev, idx) => (
                        <tr key={`${ev.timestamp}-${idx}`}>
                          <td className="whitespace-nowrap px-4 py-2 font-mono text-[10px] text-[#64748B] dark:text-slate-400">
                            {ev.timestamp.slice(11, 19)}
                          </td>
                          <td className="px-4 py-2">{ev.component}</td>
                          <td className="px-4 py-2 font-mono text-[11px]">{ev.event}</td>
                          <td className="px-4 py-2">
                            <span
                              className={`rounded-full px-2 py-0.5 text-[10px] font-medium ${
                                ev.outcome === 'success' || ev.outcome === 'ok'
                                  ? 'bg-emerald-50 text-emerald-700 dark:bg-emerald-950/40 dark:text-emerald-300'
                                  : ev.outcome === 'error' || ev.outcome === 'timeout'
                                    ? 'bg-rose-50 text-rose-700 dark:bg-rose-950/40 dark:text-rose-300'
                                    : 'bg-slate-100 text-slate-700 dark:bg-slate-800 dark:text-slate-300'
                              }`}
                            >
                              {ev.outcome}
                            </span>
                          </td>
                          <td className="px-4 py-2 text-[11px] text-[#64748B] dark:text-slate-400">
                            {ev.mcp_server ? `${ev.mcp_server}${ev.tool_name ? `.${ev.tool_name}` : ''}` : ev.error_class || '—'}
                          </td>
                          <td className="px-4 py-2 text-right tabular-nums">{fmtMs(ev.duration_ms)}</td>
                          <td className="px-4 py-2 font-mono text-[10px] text-[#64748B] dark:text-slate-400">
                            {ev.correlation_id ? ev.correlation_id.slice(0, 14) : '—'}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </section>
          </>
        )}
      </main>
    </div>
  )
}
