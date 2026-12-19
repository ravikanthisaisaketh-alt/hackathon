import { Activity, Bot, Building2, ClipboardCheck, ClipboardList, Cpu, Database, FileText, FlaskConical, LogOut, Map as MapIcon, Megaphone, Menu, SlidersHorizontal, Target, Truck, X } from 'lucide-react'
import { useEffect, useState } from 'react'
import ChatWidget from '@/components/ChatWidget'
import { NavLink, Outlet, useLocation } from 'react-router-dom'
import GlobalSearch from '@/components/GlobalSearch'
import { Button } from '@/components/ui/button'
import { TooltipProvider } from '@/components/ui/tooltip'
import { ROLE_LABEL, useAuth } from '@/lib/auth'
import { cn } from '@/lib/utils'

const NAV = [
  { group: 'Situation', items: [
    { to: '/', label: 'State overview', icon: MapIcon, end: true },
    { to: '/briefs', label: 'Action plans & alerts', icon: ClipboardCheck },
    { to: '/hospitals', label: 'Hospital capacity', icon: Building2 },
  ] },
  { group: 'Plan ahead', items: [
    { to: '/scenarios', label: 'What-if scenarios', icon: SlidersHorizontal },
    { to: '/allocation', label: 'Resource planning', icon: Truck },
    { to: '/ask', label: 'Ask AI', icon: Bot },
  ] },
  { group: 'Field & community', items: [
    { to: '/field', label: 'Field visits', icon: ClipboardList },
    { to: '/community', label: 'Community reports', icon: Megaphone },
  ] },
  { group: 'Reports & data', items: [
    { to: '/reports', label: 'Reports', icon: FileText },
    { to: '/accuracy', label: 'Past accuracy', icon: Target },
    { to: '/agents', label: 'Analysis status', icon: Cpu },
    { to: '/data', label: 'Data & uploads', icon: Database },
  ] },
]

const initials = (n?: string) => (n ?? '?').replace(/\(.*\)/, '').split(/[\s,]+/).filter(Boolean).slice(0, 2).map((x) => x[0]?.toUpperCase()).join('')

export default function Layout() {
  const { user, logout } = useAuth()
  const loc = useLocation()
  const [menu, setMenu] = useState(false)
  useEffect(() => { setMenu(false) }, [loc.pathname])
  const today = new Date().toLocaleDateString('en-IN', { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' })
  const sidebar = (
    <>
      <div className="flex items-center gap-3 px-5 py-5">
        <div className="grid size-10 place-items-center rounded-2xl bg-primary text-primary-foreground shadow-sm"><Activity className="size-5" aria-hidden /></div>
        <div className="leading-tight">
          <div className="text-[0.95rem] font-semibold">SwasthyaAlert AP</div>
          <div className="text-xs text-muted-foreground">Early warning for disease & heat</div>
        </div>
      </div>
      <nav className="flex-1 space-y-4 overflow-y-auto px-3 pb-3" aria-label="Main">
        {NAV.map((g) => (
          <div key={g.group}>
            <div className="px-3 pb-1 text-[11px] font-semibold tracking-wider text-muted-foreground uppercase">{g.group}</div>
            <div className="space-y-0.5">
              {g.items.map(({ to, label, icon: Icon, end }) => (
                <NavLink key={to} to={to} end={end}
                  className={({ isActive }) => cn('group flex items-center gap-3 rounded-xl px-3 py-2 text-sm transition-colors hover:bg-sidebar-accent/70', isActive ? 'bg-sidebar-accent font-semibold text-sidebar-accent-foreground' : 'text-sidebar-foreground')}>
                  {({ isActive }) => (<>
                    <span className={cn('grid size-7 place-items-center rounded-lg transition-colors', isActive ? 'bg-primary text-primary-foreground' : 'bg-muted text-muted-foreground group-hover:bg-background')}><Icon className="size-4" aria-hidden /></span>
                    {label}
                  </>)}
                </NavLink>))}
            </div>
          </div>))}
      </nav>
      <div className="mx-3 mb-3 flex items-start gap-2 rounded-xl bg-muted/70 p-3 text-xs text-muted-foreground">
        <FlaskConical className="mt-0.5 size-3.5 shrink-0" aria-hidden />
        <span>Case, hospital and facility data are <b className="text-foreground">simulated</b>. Weather is live.</span>
      </div>
      <div className="flex items-center gap-3 border-t px-4 py-3">
        <div className="grid size-9 place-items-center rounded-full bg-accent text-sm font-semibold text-accent-foreground" aria-hidden>{initials(user?.full_name)}</div>
        <div className="min-w-0 flex-1">
          <div className="truncate text-sm font-medium">{user?.full_name}</div>
          <div className="truncate text-xs text-muted-foreground">{user ? ROLE_LABEL[user.role] : ''}</div>
        </div>
        <Button variant="ghost" size="icon" onClick={logout} aria-label="Sign out" title="Sign out"><LogOut className="size-4" /></Button>
      </div>
    </>
  )
  return (
    <TooltipProvider delay={200}>
      <div className="flex min-h-svh">
        {/* desktop sidebar */}
        <aside className="sticky top-0 hidden h-svh w-64 shrink-0 flex-col border-r bg-sidebar lg:flex">{sidebar}</aside>
        {/* mobile / tablet drawer */}
        {menu && <div className="fixed inset-0 z-[1200] lg:hidden" role="dialog" aria-modal="true" aria-label="Menu">
          <button type="button" aria-label="Close menu" className="absolute inset-0 bg-foreground/30" onClick={() => setMenu(false)} />
          <aside className="animate-in slide-in-from-left absolute inset-y-0 left-0 flex w-72 max-w-[85vw] flex-col bg-sidebar shadow-xl duration-200">{sidebar}
            <Button variant="ghost" size="icon" className="absolute top-3 right-3" aria-label="Close menu" onClick={() => setMenu(false)}><X className="size-4" /></Button></aside>
        </div>}
        <div className="min-w-0 flex-1">
          <header className="sticky top-0 z-[1000] flex items-center gap-3 border-b bg-background/90 px-4 py-2.5 backdrop-blur md:px-8">
            <Button variant="outline" size="icon" className="lg:hidden" aria-label="Open menu" onClick={() => setMenu(true)}><Menu className="size-4" /></Button>
            <GlobalSearch />
            <div className="ml-auto hidden text-sm text-muted-foreground md:block">{today}</div>
          </header>
          <main className="mx-auto max-w-[1500px] p-4 md:p-8">
            {/* a short fade between pages; disabled for people who prefer reduced motion */}
            <div key={loc.pathname} className="animate-in fade-in-0 slide-in-from-bottom-1 duration-300 motion-reduce:animate-none [&_.grid>*]:min-w-0"><Outlet /></div>
          </main>
        </div>
      </div>
    <ChatWidget />
    </TooltipProvider>
  )
}
