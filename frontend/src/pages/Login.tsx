import { Activity, FlaskConical } from 'lucide-react'
import { useState, type FormEvent } from 'react'
import { Navigate } from 'react-router-dom'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { useAuth } from '@/lib/auth'

const DEMO = [
  { username: 'dmho', role: 'DMHO', note: 'Full read access; uploads hospital & case data' },
  { username: 'fieldworker', role: 'Field worker (Guntur)', note: 'Case uploads for own district only' },
  { username: 'admin', role: 'Administrator', note: 'Everything' },
]

export default function Login() {
  const { user, login } = useAuth()
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  if (user) return <Navigate to="/" replace />

  const submit = async (e: FormEvent) => {
    e.preventDefault()
    setBusy(true); setError(null)
    try { await login(username.trim(), password) } catch (err) { setError(err instanceof Error ? err.message : 'Sign-in failed') } finally { setBusy(false) }
  }

  return (
    <div className="grid min-h-svh place-items-center bg-muted/40 p-4">
      <div className="w-full max-w-md space-y-4">
        <div className="flex items-center gap-3">
          <div className="grid size-10 place-items-center rounded-xl bg-primary text-primary-foreground"><Activity className="size-5" /></div>
          <div>
            <h1 className="text-lg leading-tight font-semibold">AP Health Early Warning</h1>
            <p className="text-sm text-muted-foreground">Seasonal disease & heatwave surveillance — Andhra Pradesh</p>
          </div>
        </div>
        <Card>
          <CardHeader><CardTitle>Sign in</CardTitle><CardDescription>Use your department credentials.</CardDescription></CardHeader>
          <CardContent>
            <form onSubmit={submit} className="space-y-3">
              <div className="space-y-1.5"><Label htmlFor="u">Username</Label>
                <Input id="u" autoComplete="username" value={username} onChange={(e) => setUsername(e.target.value)} required autoFocus /></div>
              <div className="space-y-1.5"><Label htmlFor="p">Password</Label>
                <Input id="p" type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} required /></div>
              {error && <div role="alert" className="rounded-md border border-destructive/40 bg-destructive/10 px-3 py-2 text-sm">{error}</div>}
              <Button type="submit" className="w-full" size="lg" disabled={busy}>{busy ? 'Signing in…' : 'Sign in'}</Button>
            </form>
          </CardContent>
        </Card>
        <Card size="sm">
          <CardHeader>
            <CardTitle className="flex items-center gap-2 text-sm"><FlaskConical className="size-4" />Demo accounts</CardTitle>
            <CardDescription>Password for all: <code className="rounded bg-muted px-1">demo1234</code>. Case, hospital and facility data are simulated.</CardDescription>
          </CardHeader>
          <CardContent className="space-y-1">
            {DEMO.map((d) => (
              <button key={d.username} type="button" onClick={() => { setUsername(d.username); setPassword('demo1234') }}
                className="flex w-full items-center justify-between gap-2 rounded-md px-2 py-1.5 text-left text-sm hover:bg-muted">
                <span><b>{d.role}</b><span className="block text-xs text-muted-foreground">{d.note}</span></span>
                <code className="text-xs text-muted-foreground">{d.username}</code>
              </button>
            ))}
          </CardContent>
        </Card>
      </div>
    </div>
  )
}
