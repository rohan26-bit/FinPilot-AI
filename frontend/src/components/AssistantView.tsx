// Copyright (C) 2026 Rohan Vitthal Kadam
// SPDX-License-Identifier: AGPL-3.0-only

import { useEffect, useRef, useState } from 'react'
import { Bot, ChevronDown, ChevronRight, Send, Sparkles, Terminal, User } from 'lucide-react'
import { api, ApiError } from '../api'
import type { MCPToolTrace, ProposedAction } from '../types'
import { ApprovalCard } from './ApprovalCard'
import { Badge, Card, PageHeader } from './ui'

interface ChatTurn {
  id: string
  role: 'user' | 'assistant'
  text: string
  timestamp: string
  status?: string
  proposals?: ProposedAction[]
  traces?: MCPToolTrace[]
  fallbackUsed?: boolean
  fallbackReason?: string | null
  latencyMs?: number
}

const SUGGESTED_QUESTIONS = [
  'How much did I spend this month, and which category has the highest spending?',
  'Am I exceeding my food budget this month?',
  'Compare my expenses for November and December.',
  'Add ₹1,500 as a food expense for today.',
  'Prepare my monthly financial report.',
  'Show my top five expense categories.',
  'Identify unusual transactions in my spending history.',
]

const FOLLOWUP_CHIPS = [
  'What about last month?',
  'Compare both.',
  'Show individual transactions.',
  'Do I have any unread budget alerts?',
]

interface AssistantViewProps {
  initialPrompt?: string | null
  onConsumedInitialPrompt?: () => void
  onDataChanged?: () => void
}

function nowISTTime(): string {
  return new Date().toLocaleTimeString('en-IN', {
    timeZone: 'Asia/Kolkata',
    hour: '2-digit',
    minute: '2-digit',
  })
}

export function AssistantView({
  initialPrompt,
  onConsumedInitialPrompt,
  onDataChanged,
}: AssistantViewProps) {
  const [turns, setTurns] = useState<ChatTurn[]>([])
  const [input, setInput] = useState('')
  const [loading, setLoading] = useState(false)
  const [expandedTraces, setExpandedTraces] = useState<Record<string, boolean>>({})
  const endRef = useRef<HTMLDivElement | null>(null)
  const latestApprovalRef = useRef<HTMLDivElement | null>(null)

  useEffect(() => {
    const last = turns[turns.length - 1]
    if (last?.proposals && last.proposals.length > 0 && typeof latestApprovalRef.current?.scrollIntoView === 'function') {
      latestApprovalRef.current.scrollIntoView({ behavior: 'smooth', block: 'nearest' })
    } else if (typeof endRef.current?.scrollIntoView === 'function') {
      endRef.current.scrollIntoView({ behavior: 'smooth' })
    }
  }, [turns, loading])

  useEffect(() => {
    if (initialPrompt && initialPrompt.trim()) {
      setInput(initialPrompt)
      onConsumedInitialPrompt?.()
    }
  }, [initialPrompt, onConsumedInitialPrompt])

  async function sendPrompt(text: string) {
    const trimmed = text.trim()
    if (!trimmed || loading) return

    const userTurn: ChatTurn = {
      id: `u-${Date.now()}`,
      role: 'user',
      text: trimmed,
      timestamp: nowISTTime(),
    }
    setTurns((prev) => [...prev, userTurn])
    setInput('')
    setLoading(true)

    try {
      const res = await api.chatAssistant(trimmed)
      setTurns((prev) => [
        ...prev,
        {
          id: `a-${Date.now()}`,
          role: 'assistant',
          text: res.reply,
          timestamp: nowISTTime(),
          status: res.status,
          proposals: res.proposals,
          traces: res.tool_traces,
          fallbackUsed: res.fallback_used,
          fallbackReason: res.fallback_reason,
          latencyMs: res.latency_ms,
        },
      ])
    } catch (err) {
      setTurns((prev) => [
        ...prev,
        {
          id: `e-${Date.now()}`,
          role: 'assistant',
          text: err instanceof ApiError ? err.message : 'Assistant request failed.',
          timestamp: nowISTTime(),
          status: 'error',
        },
      ])
    } finally {
      setLoading(false)
    }
  }

  function handleApprovalResolved(
    turnId: string,
    updated: ProposedAction,
    result?: Record<string, unknown>
  ) {
    if (updated.status === 'executed') {
      onDataChanged?.()
    }
    setTurns((prev) =>
      prev.map((t) => {
        if (t.id !== turnId || !t.proposals) return t
        const existing = t.proposals.find((p) => p.approval_id === updated.approval_id)
        const resolvedTransport = updated.transport ?? existing?.transport
        const merged: ProposedAction = { ...updated, transport: resolvedTransport }
        return {
          ...t,
          proposals: t.proposals.map((p) => (p.approval_id === updated.approval_id ? merged : p)),
          text:
            updated.status === 'executed'
              ? `${t.text}\n\nConfirmed and saved.`
              : updated.status === 'cancelled'
                ? `${t.text}\n\nCancelled: no change was made.`
                : t.text,
          traces: result
            ? [
                ...(t.traces || []),
                {
                  kind: 'confirmed_execution',
                  server_name: updated.server_name,
                  tool_name: updated.tool_name,
                  qualified_name: `${updated.server_name}__${updated.tool_name}`,
                  transport: resolvedTransport,
                  status: updated.status === 'executed' ? 'completed' : 'failed',
                  step_order: (t.traces?.length || 0) + 1,
                  latency_ms: 0,
                  arguments: updated.parameters,
                  result,
                },
              ]
            : t.traces,
        }
      })
    )
  }

  return (
    <div className="flex h-[calc(100dvh-7.5rem)] min-h-[500px] flex-col gap-3 sm:gap-4">
      <PageHeader
        title="AI Finance Assistant"
        description="Ask questions about your spending, budgets, or propose new entries. Nothing is saved without your approval."
      />

      {/* Conversation Area */}
      <Card className="flex min-h-0 flex-1 flex-col overflow-hidden">
        <div className="flex-1 overflow-y-auto p-4 space-y-4">
          {turns.length === 0 ? (
            <div className="mx-auto flex max-w-2xl flex-col items-center py-8 text-center">
              <div className="flex h-11 w-11 items-center justify-center rounded-lg bg-[#0F172A] text-emerald-400 dark:bg-emerald-950/60">
                <Sparkles className="h-5 w-5" />
              </div>
              <h3 className="mt-3 text-sm font-semibold text-[#0F172A] dark:text-slate-100">
                Ask about your finances in plain language
              </h3>
              <p className="mt-1 max-w-md text-xs text-[#64748B] dark:text-slate-400">
                Totals come directly from your recorded transactions and budgets. No expense, income, refund, or budget change is saved without your confirmation.
              </p>
              <div className="mt-5 grid w-full grid-cols-1 gap-2 sm:grid-cols-2">
                {SUGGESTED_QUESTIONS.map((q) => (
                  <button
                    key={q}
                    type="button"
                    onClick={() => void sendPrompt(q)}
                    className="rounded-md border border-[#E2E8F0] bg-[#F8FAFC] px-3 py-2 text-left text-xs text-[#0F172A] transition hover:border-[#059669] hover:bg-white dark:border-[#273449] dark:bg-[#0F172A] dark:text-slate-200 dark:hover:border-emerald-500"
                  >
                    {q}
                  </button>
                ))}
              </div>
            </div>
          ) : (
            turns.map((turn) => (
              <div
                key={turn.id}
                className={`flex gap-2.5 ${turn.role === 'user' ? 'justify-end' : 'justify-start'}`}
              >
                {turn.role === 'assistant' && (
                  <span className="mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-md bg-[#0F172A] text-emerald-400 dark:bg-emerald-900/60">
                    <Bot className="h-4 w-4" />
                  </span>
                )}
                <div
                  className={`max-w-[88%] space-y-2.5 sm:max-w-[78%] ${
                    turn.role === 'user' ? 'items-end' : 'items-start'
                  }`}
                >
                  <div
                    className={`rounded-lg px-3.5 py-2.5 text-sm leading-relaxed whitespace-pre-wrap ${
                      turn.role === 'user'
                        ? 'bg-[#0F172A] text-white dark:bg-[#059669]'
                        : turn.status === 'error'
                          ? 'border border-red-200 bg-red-50 text-red-800 dark:border-red-900 dark:bg-red-950/40 dark:text-red-300'
                          : 'border border-[#E2E8F0] bg-[#F8FAFC] text-[#0F172A] dark:border-[#273449] dark:bg-[#0F172A] dark:text-slate-100'
                    }`}
                  >
                    {turn.text}
                    <div
                      className={`mt-1.5 flex items-center gap-2 text-[10px] ${
                        turn.role === 'user' ? 'text-slate-300 justify-end' : 'text-[#64748B] dark:text-slate-400'
                      }`}
                    >
                      <span>{turn.timestamp}</span>
                      {turn.latencyMs !== undefined && <span>· {turn.latencyMs} ms</span>}
                      {turn.fallbackUsed && <Badge variant="amber">Fallback</Badge>}
                    </div>
                  </div>

                  {/* Human Approval Cards */}
                  {turn.proposals && turn.proposals.length > 0 && (
                    <div ref={latestApprovalRef} className="space-y-2 scroll-mt-4">
                      {turn.proposals.map((prop) => (
                        <ApprovalCard
                          key={prop.approval_id}
                          approval={prop}
                          onResolved={(updated, result) =>
                            handleApprovalResolved(turn.id, updated, result)
                          }
                        />
                      ))}
                    </div>
                  )}

                  {/* Expandable MCP Execution Details */}
                  {turn.traces && turn.traces.length > 0 && (
                    <div className="rounded-md border border-[#E2E8F0] bg-white dark:border-[#273449] dark:bg-[#0F172A]">
                      <button
                        type="button"
                        onClick={() =>
                          setExpandedTraces((prev) => ({ ...prev, [turn.id]: !prev[turn.id] }))
                        }
                        className="flex w-full items-center gap-1.5 px-3 py-2 text-left text-[11px] font-medium text-[#64748B] hover:text-[#0F172A] dark:text-slate-400 dark:hover:text-slate-100"
                      >
                        <Terminal className="h-3.5 w-3.5" />
                        {expandedTraces[turn.id] ? (
                          <ChevronDown className="h-3.5 w-3.5" />
                        ) : (
                          <ChevronRight className="h-3.5 w-3.5" />
                        )}
                        <span>
                          MCP Execution Details ({turn.traces.length} tool call
                          {turn.traces.length === 1 ? '' : 's'}
                          {turn.latencyMs !== undefined ? ` · ${turn.latencyMs} ms` : ''})
                        </span>
                      </button>
                      {expandedTraces[turn.id] && (
                        <div className="divide-y divide-slate-100 border-t border-[#E2E8F0] px-3 py-2 text-[11px] dark:divide-slate-800 dark:border-[#273449]">
                          {turn.traces.map((tr, idx) => (
                            <div key={`${turn.id}-${idx}`} className="py-2 space-y-1">
                              <div className="flex flex-wrap items-center justify-between gap-2">
                                <span className="font-mono font-medium text-[#0F172A] dark:text-slate-100">
                                  #{tr.step_order ?? idx + 1} [{tr.server_name}] {tr.tool_name}
                                </span>
                                <div className="flex items-center gap-1.5">
                                  {tr.transport && (
                                    <Badge variant="teal">
                                      {tr.transport === 'streamable_http' ? 'Streamable HTTP' : 'STDIO'}
                                    </Badge>
                                  )}
                                  <Badge variant={tr.status === 'failed' ? 'red' : 'emerald'}>
                                    {tr.status || 'completed'}
                                  </Badge>
                                  <span className="tabular-nums text-[#64748B] dark:text-slate-400">
                                    {tr.latency_ms} ms
                                  </span>
                                </div>
                              </div>
                              <pre className="overflow-x-auto rounded bg-slate-50 p-2 font-mono text-[10px] text-slate-700 dark:bg-slate-900 dark:text-slate-300">
                                args: {JSON.stringify(tr.arguments)}
                              </pre>
                              <pre className="max-h-44 overflow-auto rounded bg-slate-50 p-2 font-mono text-[10px] text-slate-700 dark:bg-slate-900 dark:text-slate-300">
                                {JSON.stringify(tr.result, null, 2)}
                              </pre>
                            </div>
                          ))}
                        </div>
                      )}
                    </div>
                  )}
                </div>
                {turn.role === 'user' && (
                  <span className="mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-md bg-slate-200 text-slate-700 dark:bg-slate-700 dark:text-slate-100">
                    <User className="h-4 w-4" />
                  </span>
                )}
              </div>
            ))
          )}
          {loading && (
            <div className="flex items-center gap-2 text-xs text-[#64748B] dark:text-slate-400">
              <Bot className="h-4 w-4 animate-pulse text-[#059669]" />
              <span>Checking your financial records…</span>
            </div>
          )}
          <div ref={endRef} />
        </div>

        {/* Context-Aware Follow-up Chips */}
        {turns.length > 0 && (
          <div className="flex flex-wrap gap-1.5 border-t border-[#E2E8F0] bg-[#F8FAFC] px-4 py-2 dark:border-[#273449] dark:bg-[#0F172A]">
            {FOLLOWUP_CHIPS.map((c) => (
              <button
                key={c}
                type="button"
                disabled={loading}
                onClick={() => void sendPrompt(c)}
                className="rounded-full border border-[#E2E8F0] bg-white px-2.5 py-1 text-[11px] text-slate-700 hover:border-[#059669] hover:text-[#059669] disabled:opacity-50 dark:border-[#273449] dark:bg-[#111827] dark:text-slate-300"
              >
                {c}
              </button>
            ))}
          </div>
        )}

        {/* Composer */}
        <form
          onSubmit={(e) => {
            e.preventDefault()
            void sendPrompt(input)
          }}
          className="flex items-center gap-2 border-t border-[#E2E8F0] bg-white p-3 dark:border-[#273449] dark:bg-[#111827]"
        >
          <label htmlFor="assistant-input" className="sr-only">
            Ask FinPilot AI
          </label>
          <input
            id="assistant-input"
            type="text"
            value={input}
            onChange={(e) => setInput(e.target.value)}
            placeholder="Ask about your finances…"
            disabled={loading}
            className="min-w-0 flex-1 rounded-md border border-[#E2E8F0] bg-[#F8FAFC] px-3 py-2 text-sm text-[#0F172A] focus:border-[#059669] focus:bg-white focus:outline-none dark:border-[#273449] dark:bg-[#0F172A] dark:text-slate-100"
          />
          <button
            type="submit"
            disabled={loading || !input.trim()}
            className="inline-flex items-center gap-1.5 rounded-md bg-[#0F172A] px-4 py-2 text-xs font-medium text-white hover:bg-slate-800 disabled:opacity-50 dark:bg-[#059669] dark:hover:bg-[#047857]"
          >
            <Send className="h-3.5 w-3.5" />
            Send
          </button>
        </form>
      </Card>
    </div>
  )
}
