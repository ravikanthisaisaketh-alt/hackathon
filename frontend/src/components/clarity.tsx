/** Small shared pieces that make the interface easier to read: help tooltips, expandable details, empty states, "Data as of", assumption notes. */
import { CalendarClock, ChevronDown, CircleHelp, Inbox, Info } from 'lucide-react'
import { useState, type ReactNode } from 'react'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip'
import type { DataAsOf, DemandExplanation } from '@/lib/types'
import { cn } from '@/lib/utils'

/** Question-mark help. Keyboard-focusable; the text is also available to screen readers. */
export function Help({ children, label = 'What does this mean?' }: { children: ReactNode; label?: string }) {
  return (
    <Tooltip>
      <TooltipTrigger render={<button type="button" aria-label={label} className="inline-flex size-4 items-center justify-center rounded-full text-muted-foreground hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring" />}>
        <CircleHelp className="size-3.5" aria-hidden />
      </TooltipTrigger>
      <TooltipContent className="max-w-72 text-xs leading-snug">{children}</TooltipContent>
    </Tooltip>)
}

/** "View details" panel: secondary information is one click away, not on screen by default. */
export function Details({ title, children, defaultOpen = false, className, onToggle, id }: { title: ReactNode; children: ReactNode; defaultOpen?: boolean; className?: string; onToggle?: (o: boolean) => void; id?: string }) {
  const [open, setOpen] = useState(defaultOpen)
  return (
    <div id={id} className={cn('rounded-lg border', className)}>
      <button type="button" aria-expanded={open} onClick={() => { setOpen(!open); onToggle?.(!open) }} className="flex w-full items-center justify-between gap-2 rounded-lg px-3 py-2 text-left text-sm font-medium hover:bg-muted/50 focus-visible:ring-2 focus-visible:ring-ring">
        <span className="min-w-0">{title}</span><ChevronDown className={cn('size-4 shrink-0 text-muted-foreground transition-transform duration-200', open && 'rotate-180')} aria-hidden />
      </button>
      {open && <div className="animate-in fade-in-0 slide-in-from-top-1 border-t px-3 py-3 duration-200">{children}</div>}
    </div>)
}

export function EmptyState({ title, children, icon: Icon = Inbox }: { title: string; children?: ReactNode; icon?: typeof Inbox }) {
  return (
    <div role="status" className="grid place-items-center gap-1 rounded-lg border border-dashed p-8 text-center">
      <Icon className="size-6 text-muted-foreground" aria-hidden /><div className="text-sm font-medium">{title}</div>{children && <div className="max-w-md text-sm text-muted-foreground">{children}</div>}
    </div>)
}

/** "Data as of: DD/MM/YYYY, HH:MM" — the real time of the underlying data. Expands to show each source's own update time. */
export function DataAsOfNote({ d, className }: { d?: DataAsOf | null; className?: string }) {
  const [open, setOpen] = useState(false)
  if (!d) return null
  return (
    <div className={cn('text-xs', className)}>
      <button type="button" aria-expanded={open} onClick={() => setOpen(!open)} data-testid="data-as-of"
        className={cn('inline-flex items-center gap-1.5 rounded-md border px-2 py-1 font-medium hover:bg-muted/50 focus-visible:ring-2 focus-visible:ring-ring', !d.available && 'border-dashed')}>
        <CalendarClock className="size-3.5" aria-hidden />{d.label}{d.stale && d.stale.length > 0 && <span className="rounded bg-amber-500/20 px-1 text-[10px] font-normal">some data is older</span>}
        <ChevronDown className={cn('size-3 transition-transform', open && 'rotate-180')} aria-hidden />
      </button>
      {open && (
        <div className="mt-1 space-y-1 rounded-md border bg-background p-2">
          {d.sources.length === 0 ? <p className="text-muted-foreground">No data sources have been loaded.</p> : (
            <ul className="space-y-0.5">{d.sources.map((s) => <li key={s.key} className="flex justify-between gap-3"><span className="text-muted-foreground">{s.label}</span><span className="tabular-nums">{s.when}</span></li>)}</ul>)}
          {d.note && <p className="text-muted-foreground">{d.note}</p>}
          <p className="text-muted-foreground">Times are Indian Standard Time. Weekly sources show the date they cover, not a clock time.</p>
        </div>)}
    </div>)
}

/** Every hospital-demand figure comes with what it assumes. Short by default, full calculation on request. */
export function AssumptionNote({ x, className }: { x?: DemandExplanation | null; className?: string }) {
  if (!x) return null
  return (
    <div className={cn('space-y-1.5 rounded-lg border bg-muted/30 p-3 text-sm', className)}>
      <div className="font-medium">{x.headline}</div>
      <p className="flex gap-1.5 text-xs text-muted-foreground"><Info className="mt-0.5 size-3.5 shrink-0" aria-hidden /><span>{x.assumption}</span></p>
      <p className="text-xs text-muted-foreground">Population considered: <b className="text-foreground">{x.population.toLocaleString('en-IN')}</b> · {x.reference_period}</p>
      <Details title={<span className="text-xs">View calculation details and limitations</span>} className="bg-background">
        <ul className="list-disc space-y-1 pl-5 text-xs">{x.details.map((l, i) => <li key={i}>{l}</li>)}</ul>
        <div className="mt-2 text-xs font-medium">Limitations</div>
        <ul className="list-disc space-y-1 pl-5 text-xs text-muted-foreground">{x.limitations.map((l, i) => <li key={i}>{l}</li>)}</ul>
      </Details>
    </div>)
}
