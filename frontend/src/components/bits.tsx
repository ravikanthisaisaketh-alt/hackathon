import { Megaphone } from 'lucide-react'
import type { ReactNode, SelectHTMLAttributes } from 'react'
import type { CommunityContext } from '@/lib/types'
import { cn } from '@/lib/utils'

export function Stat({ label, value, sub, className }: { label: string; value: ReactNode; sub?: ReactNode; className?: string }) {
  return (
    <div className={cn('rounded-2xl border bg-card p-4 shadow-[0_1px_2px_rgb(15_40_60/0.04)]', className)}>
      <div className="text-xs font-medium text-muted-foreground">{label}</div>
      <div className="mt-1 text-2xl font-semibold tracking-tight tabular-nums">{value}</div>
      {sub && <div className="mt-0.5 text-xs text-muted-foreground">{sub}</div>}
    </div>
  )
}

export function NativeSelect({ className, ...p }: SelectHTMLAttributes<HTMLSelectElement>) {
  return <select {...p} className={cn('h-9 rounded-xl border border-input bg-card px-2.5 text-sm outline-none transition-shadow focus-visible:ring-3 focus-visible:ring-ring/40', className)} />
}

export function PageHeader({ title, sub, right }: { title: string; sub?: ReactNode; right?: ReactNode }) {
  return (
    <div className="mb-6 flex flex-wrap items-end justify-between gap-3 border-b pb-4">
      <div className="min-w-0">
        <h1 className="text-2xl font-semibold tracking-tight md:text-[1.7rem]">{title}</h1>
        {sub && <p className="mt-1 max-w-3xl text-sm leading-relaxed text-muted-foreground">{sub}</p>}
      </div>
      {right}
    </div>
  )
}

export function ErrorNote({ error }: { error: unknown }) {
  return <div role="alert" className="flex items-start gap-2 rounded-xl border border-destructive/30 bg-destructive/10 p-3 text-sm"><span aria-hidden className="mt-0.5">⚠</span><span>{error instanceof Error ? error.message : 'Something went wrong'}. Please try again; if it continues, tell an administrator.</span></div>
}

/** Thin horizontal bar: value 0..100. `color` is a mark fill; the number beside it carries the value. */
export function Meter({ value, color = 'var(--seq-550)', className }: { value: number | null; color?: string; className?: string }) {
  return (
    <div className={cn('h-1.5 w-full overflow-hidden rounded-full bg-muted', className)} role="presentation">
      <div className="h-full rounded-full" style={{ width: `${Math.max(0, Math.min(100, value ?? 0))}%`, background: color }} />
    </div>
  )
}

/** "Reinforced by N community reports" — shown on alerts when validated environmental reports back up a risk that case data already raised. */
export function CommunityNote({ c, compact }: { c?: CommunityContext | null; compact?: boolean }) {
  if (!c || (!c.reinforces && !c.inspection_recommended)) return null
  return (
    <div className={cn('flex items-start gap-1.5 rounded-md border px-2 py-1 text-xs', c.reinforces ? 'border-amber-500/50 bg-amber-500/10' : 'border-dashed')} title={c.text ?? undefined}>
      <Megaphone className="mt-0.5 size-3.5 shrink-0" aria-hidden />
      <span>{c.reinforces ? `Reinforced by ${c.reports} community report${c.reports === 1 ? '' : 's'} at ${c.sites} sites` : `${c.sites} community reports — inspection recommended`}{!compact && c.text ? <span className="mt-0.5 block text-muted-foreground">{c.text}</span> : null}</span>
    </div>)
}
