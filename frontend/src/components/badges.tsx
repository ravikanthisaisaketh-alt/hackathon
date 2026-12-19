import { AlertTriangle, CheckCircle2, CircleSlash, Clock, Eye, FlaskConical, Radio, ShieldAlert, Siren, Upload } from 'lucide-react'
import type { ReactNode } from 'react'
import { cn } from '@/lib/utils'
import type { Band, FreshnessItem, Freshness, Level } from '@/lib/types'
import { BAND_COLOR, FRESH_COLOR, FRESH_LABEL, LEVEL_COLOR } from '@/lib/viz'

function Pill({ color, icon, children, className }: { color: string; icon: ReactNode; children: ReactNode; className?: string }) {
  // Text stays in the foreground ink; the colored icon + tinted ring carry the state.
  return (
    <span className={cn('inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 text-xs font-medium whitespace-nowrap', className)}
      style={{ borderColor: `${color}66`, background: `${color}1f` }}>
      <span style={{ color }} className="flex">{icon}</span>
      <span className="text-foreground">{children}</span>
    </span>
  )
}

const BAND_ICON = { Ready: CheckCircle2, Strained: AlertTriangle, Overstretched: ShieldAlert }
export function BandBadge({ band, className }: { band: Band | null; className?: string }) {
  if (!band) return <span className="text-xs text-muted-foreground">No data</span>
  const Icon = BAND_ICON[band]
  return <Pill color={BAND_COLOR[band]} icon={<Icon className="size-3.5" />} className={className}>{band}</Pill>
}

const FRESH_ICON = { fresh: CheckCircle2, aging: Clock, stale: AlertTriangle, missing: CircleSlash }
export function FreshnessBadge({ status, label }: { status: Freshness; label?: string }) {
  const Icon = FRESH_ICON[status]
  return <Pill color={FRESH_COLOR[status]} icon={<Icon className="size-3.5" />}>{label ?? FRESH_LABEL[status]}</Pill>
}

export function ProvenanceBadge({ p }: { p: FreshnessItem['provenance'] }) {
  const map = {
    live: { label: 'Live data', Icon: Radio, cls: 'text-foreground' },
    simulated: { label: 'Simulated', Icon: FlaskConical, cls: 'text-foreground' },
    uploaded: { label: 'Uploaded', Icon: Upload, cls: 'text-foreground' },
    mixed: { label: 'Simulated + uploaded', Icon: FlaskConical, cls: 'text-foreground' },
    none: { label: 'None', Icon: CircleSlash, cls: 'text-muted-foreground' },
  }[p]
  return (
    <span className={cn('inline-flex items-center gap-1 rounded-md border border-dashed px-1.5 py-0.5 text-[11px] font-medium', map.cls)}
      title={p === 'simulated' ? 'Synthetic data for development/demo. Not real surveillance data.' : undefined}>
      <map.Icon className="size-3" />{map.label}
    </span>
  )
}

const LEVEL_ICON = { Normal: CheckCircle2, Watch: Eye, 'High Alert': AlertTriangle, Critical: Siren }
export function RiskBadge({ level, className }: { level: Level | null | undefined; className?: string }) {
  if (!level) return <span className="text-xs text-muted-foreground">—</span>
  const Icon = LEVEL_ICON[level]
  return <Pill color={LEVEL_COLOR[level]} icon={<Icon className="size-3.5" />} className={className}>{level}</Pill>
}
