// Copyright (C) 2026 Rohan Vitthal Kadam
// SPDX-License-Identifier: AGPL-3.0-only

import { Suspense, lazy, useCallback, useEffect, useRef, useState } from 'react'
import {
  AlertTriangle,
  BarChart3,
  Bell,
  Bot,
  ChevronLeft,
  ChevronRight,
  Clock,
  FileBarChart2,
  LayoutDashboard,
  ListOrdered,
  LogOut,
  Menu,
  Moon,
  PieChart,
  Receipt,
  Repeat,
  Settings,
  Sun,
  X,
} from 'lucide-react'
import { api, setCsrfToken } from './api'
import { FinPilotLogo } from './components/FinPilotLogo'
import { AuthView } from './components/AuthView'
import { ErrorBoundary, LoadingBlock, currentMonthIST } from './components/ui'
import { useAppRouter, type RouteId } from './router'
import { useTheme } from './theme'
import type { CategoryItem, UserProfile } from './types'

const DashboardView = lazy(() =>
  import('./components/DashboardView').then((m) => ({ default: m.DashboardView }))
)
const AssistantView = lazy(() =>
  import('./components/AssistantView').then((m) => ({ default: m.AssistantView }))
)
const TransactionsView = lazy(() =>
  import('./components/TransactionsView').then((m) => ({ default: m.TransactionsView }))
)
const BudgetsView = lazy(() =>
  import('./components/BudgetsView').then((m) => ({ default: m.BudgetsView }))
)
const AnalyticsView = lazy(() =>
  import('./components/AnalyticsView').then((m) => ({ default: m.AnalyticsView }))
)
const ReceiptsView = lazy(() =>
  import('./components/ReceiptsView').then((m) => ({ default: m.ReceiptsView }))
)
const RecurringView = lazy(() =>
  import('./components/RecurringView').then((m) => ({ default: m.RecurringView }))
)
const UnusualView = lazy(() =>
  import('./components/UnusualView').then((m) => ({ default: m.UnusualView }))
)
const ReportsView = lazy(() =>
  import('./components/ReportsView').then((m) => ({ default: m.ReportsView }))
)
const AlertsView = lazy(() =>
  import('./components/AlertsView').then((m) => ({ default: m.AlertsView }))
)
const ActivityView = lazy(() =>
  import('./components/ActivityView').then((m) => ({ default: m.ActivityView }))
)
const SettingsView = lazy(() =>
  import('./components/SettingsView').then((m) => ({ default: m.SettingsView }))
)
const OpsView = lazy(() =>
  import('./components/OpsView').then((m) => ({ default: m.OpsView }))
)

interface NavItem {
  id: Exclude<RouteId, 'not-found'>
  label: string
  icon: typeof LayoutDashboard
  group: 'WORKSPACE' | 'MANAGEMENT' | 'ACCOUNT'
}

const NAV_ITEMS: NavItem[] = [
  { id: 'overview', label: 'Overview', icon: LayoutDashboard, group: 'WORKSPACE' },
  { id: 'assistant', label: 'AI Assistant', icon: Bot, group: 'WORKSPACE' },
  { id: 'transactions', label: 'Transactions', icon: ListOrdered, group: 'WORKSPACE' },
  { id: 'budgets', label: 'Budgets', icon: PieChart, group: 'WORKSPACE' },
  { id: 'analytics', label: 'Analytics', icon: BarChart3, group: 'WORKSPACE' },
  { id: 'receipts', label: 'Receipts', icon: Receipt, group: 'MANAGEMENT' },
  { id: 'recurring', label: 'Recurring', icon: Repeat, group: 'MANAGEMENT' },
  { id: 'unusual', label: 'Unusual Spending', icon: AlertTriangle, group: 'MANAGEMENT' },
  { id: 'reports', label: 'Reports', icon: FileBarChart2, group: 'MANAGEMENT' },
  { id: 'notifications', label: 'Notifications', icon: Bell, group: 'ACCOUNT' },
  { id: 'activity', label: 'Activity', icon: Clock, group: 'ACCOUNT' },
  { id: 'settings', label: 'Settings', icon: Settings, group: 'ACCOUNT' },
]

const NAV_GROUPS: Array<'WORKSPACE' | 'MANAGEMENT' | 'ACCOUNT'> = ['WORKSPACE', 'MANAGEMENT', 'ACCOUNT']

const ROUTE_TITLES: Record<RouteId, string> = {
  overview: 'Overview',
  assistant: 'AI Assistant',
  transactions: 'Transactions',
  budgets: 'Budgets',
  analytics: 'Analytics',
  receipts: 'Receipts & Bills',
  recurring: 'Recurring Payments',
  unusual: 'Unusual Spending',
  reports: 'Monthly Reports',
  notifications: 'Notifications',
  activity: 'Activity History',
  settings: 'Settings',
  'not-found': 'Page Not Found',
}

export default function App() {
  const { route, pathname, navigate } = useAppRouter()
  const { resolvedTheme, toggleTheme } = useTheme()
  const isOpsRoute = pathname === '/ops' || pathname === '/ops/'

  const [checkingSession, setCheckingSession] = useState(true)
  const [user, setUser] = useState<UserProfile | null>(null)
  const [categories, setCategories] = useState<CategoryItem[]>([])
  const [unreadAlerts, setUnreadAlerts] = useState(0)
  const [selectedMonth, setSelectedMonth] = useState<string>(currentMonthIST())
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false)
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false)
  const [profileMenuOpen, setProfileMenuOpen] = useState(false)
  const [txPresetFilter, setTxPresetFilter] = useState<{ categorySlug?: string; categorySlugs?: string[]; openAdd?: boolean; txType?: 'expense' | 'income' } | null>(null)
  const [assistantSeedPrompt, setAssistantSeedPrompt] = useState<string | null>(null)
  const profileRef = useRef<HTMLDivElement | null>(null)

  const refreshUnreadAlerts = useCallback(async () => {
    try {
      const res = await api.getAlerts({ unread_only: true })
      setUnreadAlerts(res.unread_count || 0)
    } catch {
      // Ignore silent badge failures
    }
  }, [])

  const loadAuthenticatedBootstrap = useCallback(async () => {
    try {
      const catRes = await api.getCategories()
      setCategories(catRes.categories)
    } catch {
      setCategories([])
    }
    await refreshUnreadAlerts()
  }, [refreshUnreadAlerts])

  useEffect(() => {
    if (isOpsRoute) {
      setCheckingSession(false)
      return
    }
    let active = true
    api
      .session()
      .then(async (res) => {
        if (!active) return
        if (res.authenticated && res.user && res.csrf_token) {
          setCsrfToken(res.csrf_token)
          setUser(res.user)
          await loadAuthenticatedBootstrap()
        } else {
          setCsrfToken(null)
          setUser(null)
        }
      })
      .catch(() => {
        if (active) {
          setCsrfToken(null)
          setUser(null)
        }
      })
      .finally(() => {
        if (active) setCheckingSession(false)
      })
    return () => {
      active = false
    }
  }, [isOpsRoute, loadAuthenticatedBootstrap])

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setMobileMenuOpen(false)
        setProfileMenuOpen(false)
      }
    }
    const onClickOutside = (e: MouseEvent) => {
      if (profileRef.current && !profileRef.current.contains(e.target as Node)) {
        setProfileMenuOpen(false)
      }
    }
    window.addEventListener('keydown', onKey)
    window.addEventListener('mousedown', onClickOutside)
    return () => {
      window.removeEventListener('keydown', onKey)
      window.removeEventListener('mousedown', onClickOutside)
    }
  }, [])

  async function handleAuthenticated(loggedInUser: UserProfile, csrfToken: string) {
    setCsrfToken(csrfToken)
    setUser(loggedInUser)
    await loadAuthenticatedBootstrap()
    navigate('overview', { replace: true })
  }

  async function handleLogout() {
    try {
      await api.logout()
    } catch {
      // Clear local state regardless
    }
    setCsrfToken(null)
    setUser(null)
    setCategories([])
    setUnreadAlerts(0)
    setTxPresetFilter(null)
    setAssistantSeedPrompt(null)
    setMobileMenuOpen(false)
    setProfileMenuOpen(false)
    navigate('overview', { replace: true })
  }

  function handleNav(target: Exclude<RouteId, 'not-found'>) {
    setMobileMenuOpen(false)
    if (target !== 'transactions') {
      setTxPresetFilter(null)
    }
    navigate(target)
  }

  if (isOpsRoute) {
    return (
      <ErrorBoundary>
        <Suspense
          fallback={
            <div className="flex min-h-screen flex-col items-center justify-center gap-3 bg-[#F8FAFC] dark:bg-[#0B1120]">
              <FinPilotLogo size={36} />
              <p className="text-xs font-medium text-[#64748B] dark:text-slate-400">Loading operations dashboard…</p>
            </div>
          }
        >
          <OpsView />
        </Suspense>
      </ErrorBoundary>
    )
  }

  if (checkingSession) {
    return (
      <div className="flex min-h-screen flex-col items-center justify-center gap-3 bg-[#F8FAFC] dark:bg-[#0B1120]">
        <FinPilotLogo size={40} />
        <p className="text-xs font-medium text-[#64748B] dark:text-slate-400">Loading FinPilot AI…</p>
      </div>
    )
  }

  if (!user) {
    return <AuthView onAuthenticated={handleAuthenticated} />
  }

  const showPeriodControl =
    route === 'overview' ||
    route === 'budgets' ||
    route === 'analytics' ||
    route === 'reports' ||
    route === 'unusual'

  const userInitials = user.full_name
    .split(/\s+/)
    .slice(0, 2)
    .map((s) => s[0]?.toUpperCase() || '')
    .join('')

  const renderNavList = (collapsed: boolean) => (
    <nav className="flex-1 overflow-y-auto px-2.5 py-3 space-y-4" aria-label="Primary">
      {NAV_GROUPS.map((group) => (
        <div key={group}>
          {!collapsed && (
            <p className="mb-1.5 px-2.5 text-[10px] font-semibold tracking-wider text-[#64748B] dark:text-slate-500">
              {group}
            </p>
          )}
          <div className="space-y-0.5">
            {NAV_ITEMS.filter((item) => item.group === group).map((item) => {
              const Icon = item.icon
              const active = route === item.id
              return (
                <button
                  key={item.id}
                  type="button"
                  title={collapsed ? item.label : undefined}
                  aria-current={active ? 'page' : undefined}
                  onClick={() => handleNav(item.id)}
                  className={`flex w-full items-center gap-2.5 rounded-md px-2.5 py-2 text-xs font-medium transition ${
                    collapsed ? 'justify-center' : ''
                  } ${
                    active
                      ? 'bg-[#0F172A] text-white dark:bg-emerald-600 dark:text-white'
                      : 'text-slate-700 hover:bg-slate-100 dark:text-slate-300 dark:hover:bg-slate-800/80'
                  }`}
                >
                  <Icon className="h-4 w-4 shrink-0" />
                  {!collapsed && <span className="truncate">{item.label}</span>}
                  {!collapsed && item.id === 'notifications' && unreadAlerts > 0 && (
                    <span className="ml-auto rounded-full bg-[#D97706] px-1.5 py-0.5 text-[10px] font-semibold text-white">
                      {unreadAlerts}
                    </span>
                  )}
                  {collapsed && item.id === 'notifications' && unreadAlerts > 0 && (
                    <span className="absolute right-2 top-1.5 h-2 w-2 rounded-full bg-[#D97706]" />
                  )}
                </button>
              )
            })}
          </div>
        </div>
      ))}
    </nav>
  )

  return (
    <div className="flex min-h-screen bg-[#F8FAFC] text-[#0F172A] dark:bg-[#0B1120] dark:text-slate-100">
      {/* Desktop Sidebar */}
      <aside
        className={`hidden md:flex md:flex-col md:sticky md:top-0 md:h-screen shrink-0 border-r border-[#E2E8F0] bg-white transition-all duration-150 dark:border-[#273449] dark:bg-[#0F172A] ${
          sidebarCollapsed ? 'w-16' : 'w-60'
        }`}
      >
        <div className={`flex h-14 items-center border-b border-[#E2E8F0] px-3 dark:border-[#273449] ${sidebarCollapsed ? 'justify-center' : 'justify-between'}`}>
          <button
            type="button"
            onClick={() => handleNav('overview')}
            className="flex items-center gap-2.5 text-left"
          >
            <FinPilotLogo size={28} />
            {!sidebarCollapsed && (
              <div className="leading-tight">
                <span className="block text-sm font-semibold tracking-tight text-[#0F172A] dark:text-white">
                  FinPilot AI
                </span>
                <span className="block text-[10px] text-[#64748B] dark:text-slate-400">
                  INR · Asia/Kolkata
                </span>
              </div>
            )}
          </button>
          {!sidebarCollapsed && (
            <button
              type="button"
              onClick={() => setSidebarCollapsed(true)}
              aria-label="Collapse sidebar"
              className="rounded p-1 text-[#64748B] hover:bg-slate-100 dark:text-slate-400 dark:hover:bg-slate-800"
            >
              <ChevronLeft className="h-4 w-4" />
            </button>
          )}
        </div>
        {sidebarCollapsed && (
          <div className="flex justify-center pt-2">
            <button
              type="button"
              onClick={() => setSidebarCollapsed(false)}
              aria-label="Expand sidebar"
              className="rounded p-1 text-[#64748B] hover:bg-slate-100 dark:text-slate-400 dark:hover:bg-slate-800"
            >
              <ChevronRight className="h-4 w-4" />
            </button>
          </div>
        )}
        {renderNavList(sidebarCollapsed)}
        <div className="border-t border-[#E2E8F0] p-2.5 dark:border-[#273449]">
          <button
            type="button"
            onClick={handleLogout}
            title={sidebarCollapsed ? 'Sign Out' : undefined}
            className={`flex w-full items-center gap-2 rounded-md px-2.5 py-2 text-xs font-medium text-slate-600 hover:bg-slate-100 hover:text-[#DC2626] dark:text-slate-400 dark:hover:bg-slate-800 dark:hover:text-red-400 ${
              sidebarCollapsed ? 'justify-center' : ''
            }`}
          >
            <LogOut className="h-4 w-4 shrink-0" />
            {!sidebarCollapsed && <span>Sign Out</span>}
          </button>
        </div>
      </aside>

      {/* Mobile Navigation Drawer */}
      {mobileMenuOpen && (
        <div className="fixed inset-0 z-50 flex md:hidden" role="dialog" aria-modal="true" aria-label="Navigation menu">
          <div
            className="fixed inset-0 bg-slate-950/50 backdrop-blur-[1px]"
            onClick={() => setMobileMenuOpen(false)}
          />
          <aside className="relative z-10 flex w-64 max-w-[82vw] flex-col bg-white shadow-xl dark:bg-[#0F172A]">
            <div className="flex h-14 items-center justify-between border-b border-[#E2E8F0] px-4 dark:border-[#273449]">
              <div className="flex items-center gap-2.5">
                <FinPilotLogo size={26} />
                <span className="text-sm font-semibold text-[#0F172A] dark:text-white">FinPilot AI</span>
              </div>
              <button
                type="button"
                onClick={() => setMobileMenuOpen(false)}
                aria-label="Close navigation"
                className="rounded p-1 text-[#64748B] hover:bg-slate-100 dark:text-slate-300 dark:hover:bg-slate-800"
              >
                <X className="h-5 w-5" />
              </button>
            </div>
            {renderNavList(false)}
            <div className="border-t border-[#E2E8F0] p-3 dark:border-[#273449]">
              <p className="truncate text-xs font-medium text-[#0F172A] dark:text-slate-100">{user.full_name}</p>
              <p className="truncate text-[11px] text-[#64748B] dark:text-slate-400">{user.email}</p>
              <button
                type="button"
                onClick={handleLogout}
                className="mt-2.5 flex w-full items-center justify-center gap-2 rounded-md border border-[#E2E8F0] px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 dark:border-[#273449] dark:text-slate-300 dark:hover:bg-slate-800"
              >
                <LogOut className="h-3.5 w-3.5" />
                Sign Out
              </button>
            </div>
          </aside>
        </div>
      )}

      {/* Main Column */}
      <div className="flex min-w-0 flex-1 flex-col">
        {/* Top Bar */}
        <header className="sticky top-0 z-30 flex h-14 items-center justify-between gap-3 border-b border-[#E2E8F0] bg-white/95 px-4 backdrop-blur dark:border-[#273449] dark:bg-[#0F172A]/95 lg:px-6">
          <div className="flex min-w-0 items-center gap-2.5">
            <button
              type="button"
              onClick={() => setMobileMenuOpen(true)}
              aria-label="Open navigation"
              className="rounded-md p-1.5 text-slate-700 hover:bg-slate-100 md:hidden dark:text-slate-300 dark:hover:bg-slate-800"
            >
              <Menu className="h-5 w-5" />
            </button>
            <h1 className="truncate text-sm font-semibold text-[#0F172A] dark:text-slate-100">
              {ROUTE_TITLES[route]}
            </h1>
          </div>

          <div className="flex items-center gap-2">
            {showPeriodControl && (
              <div className="hidden sm:flex items-center">
                <label htmlFor="global-month-picker" className="sr-only">
                  Reporting month
                </label>
                <input
                  id="global-month-picker"
                  type="month"
                  value={selectedMonth}
                  onChange={(e) => {
                    if (e.target.value) setSelectedMonth(e.target.value)
                  }}
                  className="rounded-md border border-[#E2E8F0] bg-white px-2.5 py-1 text-xs font-medium text-[#0F172A] dark:border-[#273449] dark:bg-[#111827] dark:text-slate-100"
                />
              </div>
            )}

            <button
              type="button"
              onClick={toggleTheme}
              aria-label={`Switch to ${resolvedTheme === 'dark' ? 'light' : 'dark'} theme`}
              title={`Theme: ${resolvedTheme}`}
              className="rounded-md border border-[#E2E8F0] p-1.5 text-slate-600 hover:bg-slate-100 dark:border-[#273449] dark:text-slate-300 dark:hover:bg-slate-800"
            >
              {resolvedTheme === 'dark' ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
            </button>

            <button
              type="button"
              onClick={() => handleNav('notifications')}
              aria-label="Notifications"
              className="relative rounded-md border border-[#E2E8F0] p-1.5 text-slate-600 hover:bg-slate-100 dark:border-[#273449] dark:text-slate-300 dark:hover:bg-slate-800"
            >
              <Bell className="h-4 w-4" />
              {unreadAlerts > 0 && (
                <span className="absolute -right-1 -top-1 flex h-4 min-w-4 items-center justify-center rounded-full bg-[#D97706] px-1 text-[9px] font-bold text-white">
                  {unreadAlerts > 9 ? '9+' : unreadAlerts}
                </span>
              )}
            </button>

            {/* Profile Dropdown */}
            <div className="relative" ref={profileRef}>
              <button
                type="button"
                onClick={() => setProfileMenuOpen((v) => !v)}
                aria-expanded={profileMenuOpen}
                aria-label="Account menu"
                className="flex items-center gap-2 rounded-md border border-[#E2E8F0] py-1 pl-1.5 pr-2 text-xs hover:bg-slate-50 dark:border-[#273449] dark:hover:bg-slate-800"
              >
                <span className="flex h-6 w-6 items-center justify-center rounded bg-[#0F172A] text-[10px] font-semibold text-white dark:bg-emerald-600">
                  {userInitials || 'FP'}
                </span>
                <span className="hidden max-w-[120px] truncate font-medium text-[#0F172A] lg:inline dark:text-slate-100">
                  {user.full_name}
                </span>
              </button>
              {profileMenuOpen && (
                <div className="absolute right-0 mt-1.5 w-56 rounded-lg border border-[#E2E8F0] bg-white p-1.5 shadow-lg dark:border-[#273449] dark:bg-[#111827]">
                  <div className="border-b border-[#E2E8F0] px-2.5 py-2 dark:border-[#273449]">
                    <p className="truncate text-xs font-semibold text-[#0F172A] dark:text-slate-100">
                      {user.full_name}
                    </p>
                    <p className="truncate text-[11px] text-[#64748B] dark:text-slate-400">
                      {user.email}
                    </p>
                  </div>
                  <button
                    type="button"
                    onClick={() => {
                      setProfileMenuOpen(false)
                      handleNav('settings')
                    }}
                    className="mt-1 flex w-full items-center gap-2 rounded px-2.5 py-1.5 text-xs text-slate-700 hover:bg-slate-100 dark:text-slate-300 dark:hover:bg-slate-800"
                  >
                    <Settings className="h-3.5 w-3.5" />
                    Settings
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      setProfileMenuOpen(false)
                      handleNav('activity')
                    }}
                    className="flex w-full items-center gap-2 rounded px-2.5 py-1.5 text-xs text-slate-700 hover:bg-slate-100 dark:text-slate-300 dark:hover:bg-slate-800"
                  >
                    <Clock className="h-3.5 w-3.5" />
                    Activity History
                  </button>
                  <button
                    type="button"
                    onClick={handleLogout}
                    className="flex w-full items-center gap-2 rounded px-2.5 py-1.5 text-xs text-[#DC2626] hover:bg-red-50 dark:text-red-400 dark:hover:bg-red-950/40"
                  >
                    <LogOut className="h-3.5 w-3.5" />
                    Sign Out
                  </button>
                </div>
              )}
            </div>
          </div>
        </header>

        {/* Mobile Month Picker (when applicable) */}
        {showPeriodControl && (
          <div className="flex items-center justify-between border-b border-[#E2E8F0] bg-white px-4 py-2 sm:hidden dark:border-[#273449] dark:bg-[#0F172A]">
            <label htmlFor="mobile-month-picker" className="text-xs font-medium text-[#64748B] dark:text-slate-400">
              Period
            </label>
            <input
              id="mobile-month-picker"
              type="month"
              value={selectedMonth}
              onChange={(e) => {
                if (e.target.value) setSelectedMonth(e.target.value)
              }}
              className="rounded border border-[#E2E8F0] bg-white px-2 py-1 text-xs text-[#0F172A] dark:border-[#273449] dark:bg-[#111827] dark:text-slate-100"
            />
          </div>
        )}

        {/* Main Content */}
        <main className="mx-auto w-full max-w-[1440px] flex-1 p-4 lg:p-6">
          <ErrorBoundary key={route}>
            <Suspense fallback={<LoadingBlock rows={4} />}>
              {route === 'overview' && (
                <DashboardView
                  month={selectedMonth}
                  onMonthChange={setSelectedMonth}
                  onNavigate={(target, opts) => {
                    if (target === 'transactions' && (opts?.categorySlug || opts?.categorySlugs?.length)) {
                      setTxPresetFilter({ categorySlug: opts.categorySlug, categorySlugs: opts.categorySlugs })
                    } else if (target === 'transactions' && opts?.openAdd) {
                      setTxPresetFilter({ openAdd: true, txType: opts.txType })
                    } else if (target === 'assistant' && opts?.prompt) {
                      setAssistantSeedPrompt(opts.prompt)
                    }
                    handleNav(target)
                  }}
                />
              )}
              {route === 'assistant' && (
                <AssistantView
                  initialPrompt={assistantSeedPrompt}
                  onConsumedInitialPrompt={() => setAssistantSeedPrompt(null)}
                  onDataChanged={refreshUnreadAlerts}
                />
              )}
              {route === 'transactions' && (
                <TransactionsView
                  categories={categories}
                  initialMonth={selectedMonth}
                  presetFilter={txPresetFilter}
                  onPresetConsumed={() => setTxPresetFilter(null)}
                  onDataChanged={refreshUnreadAlerts}
                />
              )}
              {route === 'budgets' && (
                <BudgetsView
                  categories={categories}
                  month={selectedMonth}
                  onMonthChange={setSelectedMonth}
                  onOpenCategory={(slug) => {
                    setTxPresetFilter({ categorySlug: slug })
                    handleNav('transactions')
                  }}
                  onOpenNotifications={() => handleNav('notifications')}
                  onDataChanged={refreshUnreadAlerts}
                />
              )}
              {route === 'analytics' && (
                <AnalyticsView
                  month={selectedMonth}
                  onMonthChange={setSelectedMonth}
                  onSelectCategory={(slugOrSlugs) => {
                    if (Array.isArray(slugOrSlugs)) {
                      setTxPresetFilter({ categorySlugs: slugOrSlugs })
                    } else {
                      setTxPresetFilter({ categorySlug: slugOrSlugs })
                    }
                    handleNav('transactions')
                  }}
                />
              )}
              {route === 'receipts' && (
                <ReceiptsView categories={categories} onDataChanged={refreshUnreadAlerts} />
              )}
              {route === 'recurring' && <RecurringView />}
              {route === 'unusual' && <UnusualView month={selectedMonth} />}
              {route === 'reports' && (
                <ReportsView
                  month={selectedMonth}
                  onMonthChange={setSelectedMonth}
                  onOpenTransactions={() => handleNav('transactions')}
                />
              )}
              {route === 'notifications' && (
                <AlertsView
                  onAlertsChanged={refreshUnreadAlerts}
                  onOpenBudgets={() => handleNav('budgets')}
                  onOpenSettings={() => handleNav('settings')}
                />
              )}
              {route === 'activity' && <ActivityView />}
              {route === 'settings' && (
                <SettingsView user={user} onLogout={handleLogout} />
              )}
              {route === 'not-found' && (
                <div className="mx-auto max-w-md rounded-lg border border-[#E2E8F0] bg-white p-8 text-center dark:border-[#273449] dark:bg-[#111827]">
                  <FinPilotLogo size={36} className="mx-auto" />
                  <h2 className="mt-4 text-base font-semibold text-[#0F172A] dark:text-slate-100">
                    Page not found
                  </h2>
                  <p className="mt-1 text-xs text-[#64748B] dark:text-slate-400">
                    The requested view does not exist in FinPilot AI.
                  </p>
                  <button
                    type="button"
                    onClick={() => handleNav('overview')}
                    className="mt-4 rounded-md bg-[#0F172A] px-4 py-2 text-xs font-medium text-white hover:bg-slate-800 dark:bg-emerald-600 dark:hover:bg-emerald-700"
                  >
                    Return to Overview
                  </button>
                </div>
              )}
            </Suspense>
          </ErrorBoundary>
        </main>
      </div>
    </div>
  )
}
