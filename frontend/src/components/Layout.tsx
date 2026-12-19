import { Activity, Bot, Building2, ClipboardCheck, Cpu, Database, FileText, FlaskConical, LogOut, Map as MapIcon } from 'lucide-react'
import { NavLink, Outlet } from 'react-router-dom'
import { Button } from '@/components/ui/button'
import { ROLE_LABEL, useAuth } from '@/lib/auth'
import { cn } from '@/lib/utils'

const NAV = [
  { to: '/', label: 'State overview', icon: MapIcon, end: true },
  { to: '/briefs', label: 'Action brief', icon: ClipboardCheck },
  { to: '/hospitals', label: 'Hospital readiness', icon: Building2 },
  { to: '/ask', label: 'Ask AI', icon: Bot },
  { to: '/reports', label: 'Reports', icon: FileText },
  { to: '/agents', label: 'Agent pipeline', icon: Cpu },
  { to: '/data', label: 'Data & uploads', icon: Database },
]

export default function Layout() {
  const { user, logout } = useAuth()
  return (
    <div className="flex min-h-svh flex-col md:flex-row">
      <aside className="flex shrink-0 flex-col border-b bg-sidebar md:sticky md:top-0 md:h-svh md:w-60 md:border-r md:border-b-0">
        <div className="flex items-center gap-2 px-4 py-4">
          <div className="grid size-8 place-items-center rounded-lg bg-primary text-primary-foreground"><Activity className="size-4" /></div>
          <div className="leading-tight">
            <div className="text-sm font-semibold">AP Health Early Warning</div>
            <div className="text-xs text-muted-foreground">Seasonal disease & heat</div>
          </div>
        </div>
        <nav className="flex gap-1 overflow-x-auto px-2 pb-2 md:flex-1 md:flex-col md:overflow-visible" aria-label="Main">
          {NAV.map(({ to, label, icon: Icon, end }) => (
            <NavLink key={to} to={to} end={end}
              className={({ isActive }) => cn('flex items-center gap-2 rounded-md px-3 py-2 text-sm whitespace-nowrap transition-colors hover:bg-sidebar-accent',
                isActive && 'bg-sidebar-accent font-medium text-sidebar-accent-foreground')}>
              <Icon className="size-4" />{label}
            </NavLink>
          ))}
        </nav>
        <div className="hidden items-start gap-2 border-t px-4 py-3 text-xs text-muted-foreground md:flex">
          <FlaskConical className="mt-0.5 size-3.5 shrink-0" />
          <span>Case, hospital and facility data are <b className="text-foreground">simulated</b>. Weather is live (Open-Meteo).</span>
        </div>
        <div className="flex items-center gap-2 border-t px-4 py-3">
          <div className="min-w-0 flex-1">
            <div className="truncate text-sm font-medium">{user?.full_name}</div>
            <div className="truncate text-xs text-muted-foreground">{user ? ROLE_LABEL[user.role] : ''}</div>
          </div>
          <Button variant="ghost" size="icon" onClick={logout} aria-label="Sign out" title="Sign out"><LogOut className="size-4" /></Button>
        </div>
      </aside>
      <main className="min-w-0 flex-1 p-4 md:p-6"><Outlet /></main>
    </div>
  )
}
