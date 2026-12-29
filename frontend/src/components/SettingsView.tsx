// Copyright (C) 2026 Rohan Vitthal Kadam
// SPDX-License-Identifier: AGPL-3.0-only

import { useEffect, useState, type FormEvent } from 'react'
import { KeyRound, LogOut, Monitor, Moon, Shield, Sun } from 'lucide-react'
import { api, ApiError } from '../api'
import { useTheme, type ThemePreference } from '../theme'
import type { ActiveSessionsPayload, BudgetAlertPref, UserProfile } from '../types'
import { Badge, Card, PageHeader, formatDateTimeIST } from './ui'

interface SettingsViewProps {
  user: UserProfile
  onLogout: () => void
}

export function SettingsView({ user, onLogout }: SettingsViewProps) {
  const { preference, setPreference } = useTheme()
  const [sessions, setSessions] = useState<ActiveSessionsPayload | null>(null)
  const [prefs, setPrefs] = useState<BudgetAlertPref>({
    category_slug: null,
    warning_threshold_pct: 80,
    limit_threshold_pct: 100,
    overrun_enabled: true,
    enabled: true,
  })
  const [currentPw, setCurrentPw] = useState('')
  const [newPw, setNewPw] = useState('')
  const [confirmPw, setConfirmPw] = useState('')
  const [notice, setNotice] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  async function loadAccountData() {
    try {
      const [sessRes, alertPrefRes] = await Promise.all([
        api.getActiveSessions(),
        api.getAlertPreferences(),
      ])
      setSessions(sessRes)
      setPrefs(alertPrefRes.global)
    } catch {
      // Ignore partial load failures
    }
  }

  useEffect(() => {
    void loadAccountData()
  }, [])

  async function handleSaveAlerts(e: FormEvent) {
    e.preventDefault()
    setNotice(null)
    setError(null)
    setBusy(true)
    try {
      await api.updateAlertPreferences({
        warning_threshold_pct: prefs.warning_threshold_pct,
        limit_threshold_pct: prefs.limit_threshold_pct,
        overrun_enabled: prefs.overrun_enabled,
        enabled: prefs.enabled,
      })
      setNotice('Budget alert preferences saved.')
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Failed to save alert preferences.')
    } finally {
      setBusy(false)
    }
  }

  async function handleChangePassword(e: FormEvent) {
    e.preventDefault()
    setNotice(null)
    setError(null)
    if (newPw.length < 8) {
      setError('New password must be at least 8 characters.')
      return
    }
    if (newPw !== confirmPw) {
      setError('New password confirmation does not match.')
      return
    }
    setBusy(true)
    try {
      await api.changePassword(currentPw, newPw)
      setCurrentPw('')
      setNewPw('')
      setConfirmPw('')
      setNotice('Password updated and other active sessions revoked.')
      await loadAccountData()
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Password update failed.')
    } finally {
      setBusy(false)
    }
  }

  async function handleRevokeOthers() {
    setNotice(null)
    setError(null)
    try {
      const res = await api.revokeOtherSessions()
      setNotice(`Revoked ${res.revoked_count} other active session(s).`)
      await loadAccountData()
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Failed to revoke sessions.')
    }
  }

  const themeOptions: Array<{ id: ThemePreference; label: string; icon: typeof Sun }> = [
    { id: 'light', label: 'Light', icon: Sun },
    { id: 'dark', label: 'Dark', icon: Moon },
    { id: 'system', label: 'System', icon: Monitor },
  ]

  return (
    <div className="space-y-6">
      <PageHeader
        title="Settings"
        description="Manage your FinPilot AI profile, theme preference, alert thresholds, and account security."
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

      {/* Profile */}
      <Card className="p-5">
        <h3 className="text-sm font-semibold text-[#0F172A] dark:text-slate-100">Profile Details</h3>
        <dl className="mt-3 grid grid-cols-1 gap-4 text-xs sm:grid-cols-2 lg:grid-cols-4">
          <div>
            <dt className="text-[#64748B] dark:text-slate-400">Full Name</dt>
            <dd className="mt-0.5 font-medium text-[#0F172A] dark:text-slate-100">{user.full_name}</dd>
          </div>
          <div>
            <dt className="text-[#64748B] dark:text-slate-400">Email</dt>
            <dd className="mt-0.5 font-medium text-[#0F172A] dark:text-slate-100">{user.email}</dd>
          </div>
          <div>
            <dt className="text-[#64748B] dark:text-slate-400">Ledger Currency</dt>
            <dd className="mt-0.5 font-medium text-[#0F172A] dark:text-slate-100">INR (₹) — single-currency ledger</dd>
          </div>
          <div>
            <dt className="text-[#64748B] dark:text-slate-400">Timezone</dt>
            <dd className="mt-0.5 font-medium text-[#0F172A] dark:text-slate-100">{user.timezone}</dd>
          </div>
        </dl>
      </Card>

      {/* Appearance */}
      <Card className="p-5">
        <h3 className="text-sm font-semibold text-[#0F172A] dark:text-slate-100">Appearance</h3>
        <p className="mt-0.5 text-xs text-[#64748B] dark:text-slate-400">
          Saved locally in your browser and applied immediately across tables and charts.
        </p>
        <div className="mt-3 flex flex-wrap gap-2">
          {themeOptions.map((opt) => {
            const Icon = opt.icon
            const active = preference === opt.id
            return (
              <button
                key={opt.id}
                type="button"
                aria-pressed={active}
                onClick={() => setPreference(opt.id)}
                className={`inline-flex items-center gap-2 rounded-md border px-4 py-2 text-xs font-medium transition ${
                  active
                    ? 'border-[#059669] bg-emerald-50 text-[#059669] dark:border-emerald-500 dark:bg-emerald-950/40 dark:text-emerald-300'
                    : 'border-[#E2E8F0] bg-white text-slate-700 hover:bg-slate-50 dark:border-[#273449] dark:bg-[#0F172A] dark:text-slate-300 dark:hover:bg-slate-800'
                }`}
              >
                <Icon className="h-3.5 w-3.5" />
                {opt.label}
              </button>
            )
          })}
        </div>
      </Card>

      {/* Budget Alert Defaults */}
      <Card className="p-5">
        <h3 className="text-sm font-semibold text-[#0F172A] dark:text-slate-100">
          Default Budget Alert Thresholds
        </h3>
        <form onSubmit={handleSaveAlerts} className="mt-3 grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4 items-end">
          <div>
            <label htmlFor="set-warn" className="block text-xs font-medium text-[#64748B] dark:text-slate-400">
              Warning Threshold (%)
            </label>
            <input
              id="set-warn"
              type="number"
              min={1}
              max={99}
              value={prefs.warning_threshold_pct}
              onChange={(e) => setPrefs((p) => ({ ...p, warning_threshold_pct: Number(e.target.value) }))}
              className="mt-1 w-full rounded-md border border-[#E2E8F0] bg-white px-2.5 py-1.5 text-sm tabular-nums dark:border-[#273449] dark:bg-[#0F172A]"
            />
          </div>
          <div>
            <label htmlFor="set-lim" className="block text-xs font-medium text-[#64748B] dark:text-slate-400">
              Limit Threshold (%)
            </label>
            <input
              id="set-lim"
              type="number"
              min={50}
              max={150}
              value={prefs.limit_threshold_pct}
              onChange={(e) => setPrefs((p) => ({ ...p, limit_threshold_pct: Number(e.target.value) }))}
              className="mt-1 w-full rounded-md border border-[#E2E8F0] bg-white px-2.5 py-1.5 text-sm tabular-nums dark:border-[#273449] dark:bg-[#0F172A]"
            />
          </div>
          <div className="space-y-2 text-xs">
            <label className="flex items-center gap-2">
              <input
                type="checkbox"
                checked={prefs.overrun_enabled}
                onChange={(e) => setPrefs((p) => ({ ...p, overrun_enabled: e.target.checked }))}
              />
              Overrun alerts (&gt;100%)
            </label>
            <label className="flex items-center gap-2">
              <input
                type="checkbox"
                checked={prefs.enabled}
                onChange={(e) => setPrefs((p) => ({ ...p, enabled: e.target.checked }))}
              />
              Enable budget alerts
            </label>
          </div>
          <div>
            <button
              type="submit"
              disabled={busy}
              className="w-full rounded-md bg-[#0F172A] px-4 py-2 text-xs font-medium text-white hover:bg-slate-800 disabled:opacity-50 dark:bg-[#059669] dark:hover:bg-[#047857]"
            >
              Save Alert Preferences
            </button>
          </div>
        </form>
      </Card>

      {/* Password & Security */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <Card className="p-5">
          <h3 className="flex items-center gap-1.5 text-sm font-semibold text-[#0F172A] dark:text-slate-100">
            <KeyRound className="h-4 w-4 text-[#0F766E]" />
            Change Password
          </h3>
          <form onSubmit={handleChangePassword} className="mt-3 space-y-3">
            <div>
              <label htmlFor="pw-cur" className="block text-xs text-[#64748B] dark:text-slate-400">
                Current Password
              </label>
              <input
                id="pw-cur"
                type="password"
                required
                value={currentPw}
                onChange={(e) => setCurrentPw(e.target.value)}
                className="mt-1 w-full rounded-md border border-[#E2E8F0] bg-white px-3 py-1.5 text-sm dark:border-[#273449] dark:bg-[#0F172A]"
              />
            </div>
            <div>
              <label htmlFor="pw-new" className="block text-xs text-[#64748B] dark:text-slate-400">
                New Password (min 8 chars)
              </label>
              <input
                id="pw-new"
                type="password"
                required
                minLength={8}
                value={newPw}
                onChange={(e) => setNewPw(e.target.value)}
                className="mt-1 w-full rounded-md border border-[#E2E8F0] bg-white px-3 py-1.5 text-sm dark:border-[#273449] dark:bg-[#0F172A]"
              />
            </div>
            <div>
              <label htmlFor="pw-confirm" className="block text-xs text-[#64748B] dark:text-slate-400">
                Confirm New Password
              </label>
              <input
                id="pw-confirm"
                type="password"
                required
                minLength={8}
                value={confirmPw}
                onChange={(e) => setConfirmPw(e.target.value)}
                className="mt-1 w-full rounded-md border border-[#E2E8F0] bg-white px-3 py-1.5 text-sm dark:border-[#273449] dark:bg-[#0F172A]"
              />
            </div>
            <button
              type="submit"
              disabled={busy}
              className="rounded-md bg-[#0F172A] px-4 py-2 text-xs font-medium text-white hover:bg-slate-800 disabled:opacity-50 dark:bg-[#059669]"
            >
              Update Password
            </button>
          </form>
        </Card>

        <Card className="p-5 flex flex-col justify-between">
          <div>
            <div className="flex items-center justify-between gap-2">
              <h3 className="flex items-center gap-1.5 text-sm font-semibold text-[#0F172A] dark:text-slate-100">
                <Shield className="h-4 w-4 text-[#059669]" />
                Active Sessions ({sessions?.active_count || 0})
              </h3>
              {(sessions?.active_count || 0) > 1 && (
                <button
                  type="button"
                  onClick={() => void handleRevokeOthers()}
                  className="text-xs font-medium text-[#DC2626] hover:underline dark:text-red-400"
                >
                  Revoke Others
                </button>
              )}
            </div>
            <div className="mt-3 max-h-52 space-y-2 overflow-y-auto pr-1">
              {(sessions?.sessions || []).map((s) => (
                <div
                  key={s.id}
                  className="flex items-center justify-between gap-2 rounded-md border border-[#E2E8F0] bg-slate-50 px-3 py-2 text-xs dark:border-[#273449] dark:bg-[#0F172A]"
                >
                  <div className="min-w-0">
                    <p className="truncate font-medium text-[#0F172A] dark:text-slate-100">
                      {s.device_label || s.user_agent}
                    </p>
                    <p className="text-[10px] text-[#64748B] dark:text-slate-400">
                      Signed in {formatDateTimeIST(s.created_at)}
                    </p>
                  </div>
                  {s.is_current && <Badge variant="emerald">Current</Badge>}
                </div>
              ))}
            </div>
          </div>

          <div className="mt-4 border-t border-[#E2E8F0] pt-4 dark:border-[#273449]">
            <button
              type="button"
              onClick={onLogout}
              className="inline-flex items-center gap-1.5 rounded-md border border-red-200 px-3.5 py-1.5 text-xs font-medium text-[#DC2626] hover:bg-red-50 dark:border-red-900 dark:text-red-400 dark:hover:bg-red-950/40"
            >
              <LogOut className="h-3.5 w-3.5" />
              Sign Out of Current Session
            </button>
          </div>
        </Card>
      </div>
    </div>
  )
}
