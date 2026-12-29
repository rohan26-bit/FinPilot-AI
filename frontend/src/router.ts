// Copyright (C) 2026 Rohan Vitthal Kadam
// SPDX-License-Identifier: AGPL-3.0-only

import { useCallback, useEffect, useState } from 'react'

export type RouteId =
  | 'overview'
  | 'assistant'
  | 'transactions'
  | 'budgets'
  | 'analytics'
  | 'receipts'
  | 'recurring'
  | 'unusual'
  | 'reports'
  | 'notifications'
  | 'activity'
  | 'settings'
  | 'not-found'

export const ROUTE_PATHS: Record<Exclude<RouteId, 'not-found'>, string> = {
  overview: '/',
  assistant: '/assistant',
  transactions: '/transactions',
  budgets: '/budgets',
  analytics: '/analytics',
  receipts: '/receipts',
  recurring: '/recurring',
  unusual: '/unusual',
  reports: '/reports',
  notifications: '/notifications',
  activity: '/activity',
  settings: '/settings',
}

const PATH_TO_ROUTE = new Map<string, RouteId>(
  Object.entries(ROUTE_PATHS).map(([id, path]) => [path, id as RouteId])
)

export function parseLocation(pathname: string): RouteId {
  const normalized = pathname.length > 1 && pathname.endsWith('/') ? pathname.slice(0, -1) : pathname
  if (normalized === '/login' || normalized === '/register') return 'overview'
  return PATH_TO_ROUTE.get(normalized) ?? 'not-found'
}

export interface RouterState {
  route: RouteId
  pathname: string
  search: string
  navigate: (route: Exclude<RouteId, 'not-found'>, options?: { search?: string; replace?: boolean }) => void
}

export function useAppRouter(): RouterState {
  const [loc, setLoc] = useState(() => ({
    pathname: typeof window !== 'undefined' ? window.location.pathname : '/',
    search: typeof window !== 'undefined' ? window.location.search : '',
  }))

  useEffect(() => {
    const onPop = () => {
      setLoc({ pathname: window.location.pathname, search: window.location.search })
    }
    window.addEventListener('popstate', onPop)
    return () => window.removeEventListener('popstate', onPop)
  }, [])

  const navigate = useCallback(
    (route: Exclude<RouteId, 'not-found'>, options?: { search?: string; replace?: boolean }) => {
      const targetPath = ROUTE_PATHS[route]
      const targetSearch = options?.search ? (options.search.startsWith('?') ? options.search : `?${options.search}`) : ''
      const fullUrl = `${targetPath}${targetSearch}`
      if (options?.replace) {
        window.history.replaceState({}, '', fullUrl)
      } else {
        window.history.pushState({}, '', fullUrl)
      }
      setLoc({ pathname: targetPath, search: targetSearch })
      window.scrollTo({ top: 0, behavior: 'auto' })
    },
    []
  )

  return {
    route: parseLocation(loc.pathname),
    pathname: loc.pathname,
    search: loc.search,
    navigate,
  }
}
