import { Activity, BellRing, FlaskConical, HeartPulse, MapPinned, ShieldCheck } from 'lucide-react'
import { useState, type FormEvent } from 'react'
import { Link, Navigate } from 'react-router-dom'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { useAuth } from '@/lib/auth'

const DEMO = [
  { username: 'dmho', role: 'DMHO', note: 'Sees everything and approves action plans' },
  { username: 'fieldworker', role: 'Field worker (Guntur)', note: 'Records field visits and uploads cases for one district' },
  { username: 'admin', role: 'Administrator', note: 'Full access' },
]

const POINTS = [
  { icon: MapPinned, title: 'See where attention is needed', text: 'A clear alert level for every district, for each disease group.' },
  { icon: BellRing, title: 'Warned about 7 days ahead', text: 'Rising cases are spotted early, before hospitals fill up.' },
  { icon: ShieldCheck, title: 'You stay in charge', text: 'The system suggests; an officer approves. Nothing happens without a decision.' },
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
    <div className="grid min-h-svh lg:grid-cols-[minmax(0,1.05fr)_minmax(0,1fr)]">
      {/* welcome panel */}
      <section className="relative hidden overflow-hidden bg-primary p-12 text-primary-foreground lg:flex lg:flex-col lg:justify-between" aria-label="About this service">
        <div aria-hidden className="pointer-events-none absolute -top-24 -right-24 size-96 rounded-full bg-white/10" />
        <div aria-hidden className="pointer-events-none absolute -bottom-32 -left-16 size-[28rem] rounded-full bg-white/5" />
        <div className="relative flex items-center gap-3">
          <div className="grid size-11 place-items-center rounded-2xl bg-white/15"><Activity className="size-6" aria-hidden /></div>
          <div className="text-lg font-semibold">AP Health Watch</div>
        </div>
        <div className="relative max-w-lg space-y-8">
          <div><h1 className="text-4xl leading-tight font-semibold tracking-tight">Spot health risks early, across Andhra Pradesh.</h1>
            <p className="mt-3 text-lg text-primary-foreground/85">A simple early-warning service for seasonal disease and heatwaves, built for district health officers.</p></div>
          <ul className="space-y-5">{POINTS.map(({ icon: Icon, title, text }) => (
            <li key={title} className="flex gap-4"><span className="grid size-11 shrink-0 place-items-center rounded-xl bg-white/15"><Icon className="size-5" aria-hidden /></span>
              <span><span className="block font-semibold">{title}</span><span className="block text-sm text-primary-foreground/80">{text}</span></span></li>))}</ul>
        </div>
        <p className="relative flex items-center gap-2 text-sm text-primary-foreground/80"><HeartPulse className="size-4" aria-hidden />Decision support for officers. Case and hospital data shown here are simulated.</p>
      </section>

      {/* sign-in */}
      <main className="flex items-center justify-center p-6 sm:p-10">
        <div className="w-full max-w-md space-y-6">
          <div className="flex items-center gap-3 lg:hidden">
            <div className="grid size-11 place-items-center rounded-2xl bg-primary text-primary-foreground"><Activity className="size-5" aria-hidden /></div>
            <div><div className="text-lg leading-tight font-semibold">SwasthyaAlert AP</div><div className="text-sm text-muted-foreground">Early warning for disease & heat</div></div>
          </div>
          <div><h2 className="text-2xl font-semibold tracking-tight">Welcome back</h2><p className="mt-1 text-sm text-muted-foreground">Sign in with your department account.</p></div>
          <form onSubmit={submit} className="space-y-4 rounded-2xl border bg-card p-6 shadow-sm">
            <div className="space-y-1.5"><Label htmlFor="u">Username</Label>
              <Input id="u" className="h-11" autoComplete="username" value={username} onChange={(e) => setUsername(e.target.value)} required autoFocus /></div>
            <div className="space-y-1.5"><Label htmlFor="p">Password</Label>
              <Input id="p" className="h-11" type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} required /></div>
            {error && <div role="alert" className="rounded-xl border border-destructive/30 bg-destructive/10 px-3 py-2 text-sm">{error === 'Request failed (502)' ? 'The service is not reachable right now. Please try again in a moment.' : error}</div>}
            <Button type="submit" className="w-full" size="lg" disabled={busy}>{busy ? 'Signing in…' : 'Sign in'}</Button>
          </form>

          <section aria-labelledby="demo-h" className="rounded-2xl border border-dashed bg-card/60 p-4">
            <h3 id="demo-h" className="flex items-center gap-2 text-sm font-semibold"><FlaskConical className="size-4" aria-hidden />Try it with a demo account</h3>
            <p className="mb-2 mt-0.5 text-xs text-muted-foreground">Tap a role to fill in the sign-in form. Password for all: <code className="rounded bg-muted px-1">demo1234</code></p>
            <div className="space-y-1">{DEMO.map((d) => (
              <button key={d.username} type="button" onClick={() => { setUsername(d.username); setPassword('demo1234') }}
                className="flex w-full items-center justify-between gap-3 rounded-xl px-3 py-2 text-left text-sm transition-colors hover:bg-accent focus-visible:ring-2 focus-visible:ring-ring">
                <span><b>{d.role}</b><span className="block text-xs text-muted-foreground">{d.note}</span></span>
                <code className="shrink-0 text-xs text-muted-foreground">{d.username}</code>
              </button>))}</div>
          </section>
          <p className="text-center text-sm text-muted-foreground">Not health staff? <Link to="/report" className="font-medium text-primary underline-offset-2 hover:underline">Report stagnant water, mosquito breeding or a heat concern</Link> — no sign-in needed.</p>
        </div>
      </main>
    </div>
  )
}
