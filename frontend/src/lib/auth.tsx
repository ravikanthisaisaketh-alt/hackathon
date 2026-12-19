import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { api, ApiError, tokenStore } from './api'
import type { Role, User } from './types'

interface AuthState {
  user: User | null
  loading: boolean
  login: (username: string, password: string) => Promise<void>
  logout: () => void
  can: (...roles: Role[]) => boolean
}
const Ctx = createContext<AuthState | null>(null)

// The signed-in user is remembered on the device so a field worker can open the app with no connection.
const USER_KEY = 'ews_user'
const cachedUser = (): User | null => { try { const v = localStorage.getItem(USER_KEY); return v ? (JSON.parse(v) as User) : null } catch { return null } }
const rememberUser = (u: User | null) => { try { if (u) localStorage.setItem(USER_KEY, JSON.stringify(u)); else localStorage.removeItem(USER_KEY) } catch { /* private mode */ } }

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null)
  const [loading, setLoading] = useState(() => tokenStore.get() !== null)
  const qc = useQueryClient()

  const logout = useCallback(() => {
    tokenStore.clear()
    rememberUser(null)
    setUser(null)
    qc.clear() // never leave one user's cached data around for the next login
  }, [qc])

  useEffect(() => {
    if (!tokenStore.get()) return
    api.get<User>('/auth/me').then((u) => { rememberUser(u); setUser(u) })
      .catch((e) => {
        const c = cachedUser()
        if (e instanceof ApiError && e.status === 0 && c) setUser(c)      // offline: keep working with the remembered user; the server re-checks on the next request
        else { tokenStore.clear(); rememberUser(null) }
      }).finally(() => setLoading(false))
  }, [])

  useEffect(() => {
    const onExpired = () => { setUser(null); rememberUser(null); qc.clear() }
    window.addEventListener('auth:expired', onExpired)
    return () => window.removeEventListener('auth:expired', onExpired)
  }, [qc])

  const login = useCallback(async (username: string, password: string) => {
    const r = await api.post<{ access_token: string; user: User }>('/auth/login', { username, password })
    tokenStore.set(r.access_token)
    rememberUser(r.user)
    setUser(r.user)
  }, [])

  const value = useMemo<AuthState>(() => ({
    user, loading, login, logout, can: (...roles) => !!user && roles.includes(user.role),
  }), [user, loading, login, logout])
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>
}

export function useAuth() {
  const v = useContext(Ctx)
  if (!v) throw new Error('useAuth outside AuthProvider')
  return v
}

export const ROLE_LABEL: Record<Role, string> = { dmho: 'District Medical & Health Officer', field_worker: 'Field worker', admin: 'Administrator' }
