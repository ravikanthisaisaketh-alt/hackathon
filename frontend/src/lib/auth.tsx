import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { api, tokenStore } from './api'
import type { Role, User } from './types'

interface AuthState {
  user: User | null
  loading: boolean
  login: (username: string, password: string) => Promise<void>
  logout: () => void
  can: (...roles: Role[]) => boolean
}
const Ctx = createContext<AuthState | null>(null)

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null)
  const [loading, setLoading] = useState(() => tokenStore.get() !== null)
  const qc = useQueryClient()

  const logout = useCallback(() => {
    tokenStore.clear()
    setUser(null)
    qc.clear() // never leave one user's cached data around for the next login
  }, [qc])

  useEffect(() => {
    if (!tokenStore.get()) return
    api.get<User>('/auth/me').then(setUser).catch(() => tokenStore.clear()).finally(() => setLoading(false))
  }, [])

  useEffect(() => {
    const onExpired = () => { setUser(null); qc.clear() }
    window.addEventListener('auth:expired', onExpired)
    return () => window.removeEventListener('auth:expired', onExpired)
  }, [qc])

  const login = useCallback(async (username: string, password: string) => {
    const r = await api.post<{ access_token: string; user: User }>('/auth/login', { username, password })
    tokenStore.set(r.access_token)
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
