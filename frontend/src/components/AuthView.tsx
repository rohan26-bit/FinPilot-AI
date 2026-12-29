// Copyright (C) 2026 Rohan Vitthal Kadam
// SPDX-License-Identifier: AGPL-3.0-only

import { useState, type FormEvent } from 'react'
import { Eye, EyeOff, ShieldCheck } from 'lucide-react'
import { api, ApiError } from '../api'
import type { UserProfile } from '../types'
import { FinPilotLogo } from './FinPilotLogo'

interface AuthViewProps {
  onAuthenticated: (user: UserProfile, csrfToken: string) => void
}

export function AuthView({ onAuthenticated }: AuthViewProps) {
  const [mode, setMode] = useState<'login' | 'register'>('login')
  const [fullName, setFullName] = useState('')
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [showPassword, setShowPassword] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [submitting, setSubmitting] = useState(false)

  async function handleSubmit(e: FormEvent) {
    e.preventDefault()
    setError(null)

    if (mode === 'register') {
      if (fullName.trim().length < 2) {
        setError('Please enter your full name (at least 2 characters).')
        return
      }
      if (password.length < 8) {
        setError('Password must be at least 8 characters long.')
        return
      }
    }

    setSubmitting(true)
    try {
      const res =
        mode === 'login'
          ? await api.login(email.trim(), password)
          : await api.register(email.trim(), fullName.trim(), password)
      onAuthenticated(res.user, res.csrf_token)
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Unable to reach FinPilot AI server.')
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <div className="flex min-h-screen flex-col items-center justify-center bg-[#F8FAFC] px-4 py-10 dark:bg-[#0B1120]">
      <div className="w-full max-w-[420px]">
        <div className="mb-6 flex flex-col items-center text-center">
          <FinPilotLogo size={42} />
          <h1 className="mt-3 text-xl font-semibold tracking-tight text-[#0F172A] dark:text-slate-100">
            FinPilot AI
          </h1>
          <p className="mt-1 max-w-xs text-xs text-[#64748B] dark:text-slate-400">
            Track expenses, manage monthly budgets, review clear INR reports, and ask questions about your spending.
          </p>
        </div>

        <div className="rounded-lg border border-[#E2E8F0] bg-white p-6 dark:border-[#273449] dark:bg-[#111827]">
          <div className="mb-5 grid grid-cols-2 rounded-md bg-slate-100 p-1 text-xs font-medium dark:bg-slate-800">
            <button
              type="button"
              onClick={() => {
                setMode('login')
                setError(null)
              }}
              className={`rounded py-1.5 transition ${
                mode === 'login'
                  ? 'bg-white text-[#0F172A] shadow-sm dark:bg-[#0F172A] dark:text-white'
                  : 'text-[#64748B] hover:text-[#0F172A] dark:text-slate-400 dark:hover:text-slate-200'
              }`}
            >
              Sign In
            </button>
            <button
              type="button"
              onClick={() => {
                setMode('register')
                setError(null)
              }}
              className={`rounded py-1.5 transition ${
                mode === 'register'
                  ? 'bg-white text-[#0F172A] shadow-sm dark:bg-[#0F172A] dark:text-white'
                  : 'text-[#64748B] hover:text-[#0F172A] dark:text-slate-400 dark:hover:text-slate-200'
              }`}
            >
              Create Account
            </button>
          </div>

          <form onSubmit={handleSubmit} className="space-y-4" noValidate={false}>
            {mode === 'register' && (
              <div>
                <label
                  htmlFor="auth-name"
                  className="mb-1 block text-xs font-medium text-[#0F172A] dark:text-slate-200"
                >
                  Full Name
                </label>
                <input
                  id="auth-name"
                  type="text"
                  required
                  minLength={2}
                  autoComplete="name"
                  value={fullName}
                  onChange={(e) => setFullName(e.target.value)}
                  placeholder="Aarav Sharma"
                  className="w-full rounded-md border border-[#E2E8F0] bg-white px-3 py-2 text-sm text-[#0F172A] focus:border-[#059669] focus:outline-none dark:border-[#273449] dark:bg-[#0F172A] dark:text-slate-100"
                />
              </div>
            )}

            <div>
              <label
                htmlFor="auth-email"
                className="mb-1 block text-xs font-medium text-[#0F172A] dark:text-slate-200"
              >
                Email Address
              </label>
              <input
                id="auth-email"
                type="email"
                required
                autoComplete="email"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="you@example.com"
                className="w-full rounded-md border border-[#E2E8F0] bg-white px-3 py-2 text-sm text-[#0F172A] focus:border-[#059669] focus:outline-none dark:border-[#273449] dark:bg-[#0F172A] dark:text-slate-100"
              />
            </div>

            <div>
              <label
                htmlFor="auth-password"
                className="mb-1 block text-xs font-medium text-[#0F172A] dark:text-slate-200"
              >
                Password
              </label>
              <div className="relative">
                <input
                  id="auth-password"
                  type={showPassword ? 'text' : 'password'}
                  required
                  minLength={mode === 'register' ? 8 : 1}
                  autoComplete={mode === 'login' ? 'current-password' : 'new-password'}
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  placeholder={mode === 'register' ? 'Minimum 8 characters' : 'Enter your password'}
                  className="w-full rounded-md border border-[#E2E8F0] bg-white py-2 pl-3 pr-10 text-sm text-[#0F172A] focus:border-[#059669] focus:outline-none dark:border-[#273449] dark:bg-[#0F172A] dark:text-slate-100"
                />
                <button
                  type="button"
                  onClick={() => setShowPassword((v) => !v)}
                  aria-label={showPassword ? 'Hide password' : 'Show password'}
                  className="absolute right-2.5 top-1/2 -translate-y-1/2 rounded p-1 text-[#64748B] hover:text-[#0F172A] dark:text-slate-400 dark:hover:text-slate-200"
                >
                  {showPassword ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
                </button>
              </div>
              {mode === 'register' && (
                <p className="mt-1 text-[11px] text-[#64748B] dark:text-slate-400">
                  Use at least 8 characters. Your password is stored securely and never shared.
                </p>
              )}
            </div>

            {error && (
              <div
                role="alert"
                className="rounded-md border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-700 dark:border-red-900 dark:bg-red-950/40 dark:text-red-300"
              >
                {error}
              </div>
            )}

            <button
              type="submit"
              disabled={submitting}
              className="w-full rounded-md bg-[#0F172A] px-4 py-2.5 text-sm font-medium text-white transition hover:bg-slate-800 disabled:opacity-60 dark:bg-[#059669] dark:hover:bg-[#047857]"
            >
              {submitting ? 'Processing…' : mode === 'login' ? 'Sign In' : 'Create Account'}
            </button>
          </form>
        </div>

        <p className="mt-4 flex items-center justify-center gap-1.5 text-[11px] text-[#64748B] dark:text-slate-400">
          <ShieldCheck className="h-3.5 w-3.5 text-[#059669]" />
          Private personal finance workspace · No bank connections required
        </p>
      </div>
    </div>
  )
}
