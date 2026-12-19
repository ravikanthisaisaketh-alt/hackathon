import { useMutation, useQuery } from '@tanstack/react-query'
import { FlaskConical, Info, RotateCcw } from 'lucide-react'
import { useEffect, useMemo, useState } from 'react'
import { CartesianGrid, Legend, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip as RTooltip, XAxis, YAxis } from 'recharts'
import { ErrorNote, Meter, NativeSelect, PageHeader, Stat } from '@/components/bits'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Skeleton } from '@/components/ui/skeleton'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { api } from '@/lib/api'
import { useAuth } from '@/lib/auth'
import { fmt } from '@/lib/viz'
import { LEVEL_LABEL, STATUS_COLOR } from '@/lib/labels'
import { DataAsOfNote, EmptyState } from '@/components/clarity'
import type { Level } from '@/lib/types'

type Metrics = { allocated: number; protection_pct: number; unmet_need_pct: number; need_met_pct: number; high_plus_reached: number; high_plus_total: number; critical_fully_met: number; critical_total: number
  to_low_risk_pct: number; districts_reached: number; largest_share_pct: number; avg_travel_km: number; population_reached: number }
type Strat = { allocation: Record<string, number>; metrics: Metrics }
type Kind = { strategies: Record<string, Strat>; recommended: string; comparison: string[]; curve: Array<Record<string, number>> }
type Move = { id: string; item: string; item_name: string; unit: string; quantity: number; distance_km: number; reason: string; from: { id: number; name: string; level: Level; cover_days: number }; to: { id: number; name: string; level: Level; cover_days: number } }
type NetMetrics = { moves: number; units_moved: number; short_pairs: number; short_pairs_fully_covered: number; need_covered_pct: number; high_plus_fully_covered: number; high_plus_short: number; avg_distance_km: number; districts_helped: number; districts_donating: number }
type Params = { teams: number; supply_units: number; supply_lot: number; min_level: Level; max_teams_per_district: number; hub_district_id: number | null; weights: { exposure: number; gap: number }; distance_weight: number; distance_ref_km: number; decay: number
  units_per_flagged_case: number; level_teams: Record<string, number>; network: { max_km: number; low_days: number; target_days: number; donor_max_level: Level; max_moves: number; release_pct: number } }
type District = { id: number; name: string; pop: number; eff_level: Level; eligible: boolean; severity: number; exposure: number; gap: number; distance_km: number; travel_factor: number; priority: number; need_teams: number; need_units: number; why: string }
type Plan = { params: Params; assumptions: string[]; hub: string; eligible_from: Level; strategy_info: Record<string, { label: string; how: string }>; network_info: Record<string, { label: string; how: string }>
  districts: District[]; teams: Kind; supply: Kind; network: { strategies: Record<string, { moves: Move[]; metrics: NetMetrics }>; recommended: string; comparison: string[] }; run: { id: number } | null; whatif: boolean; note: string; data_as_of?: import('@/lib/types').DataAsOf }

const STRAT_COLOR: Record<string, string> = { risk_weighted: '#257de0', worst_first: '#f47230', equal_spread: '#00b894', population: '#8a8a93' }
const STRAT_DASH: Record<string, string | undefined> = { population: '5 4', equal_spread: '2 3' }
const ORDER = ['risk_weighted', 'worst_first', 'equal_spread', 'population']

function Num({ label, value, onChange, step = 1, suffix, title }: { label: string; value: number; onChange: (n: number) => void; step?: number; suffix?: string; title?: string }) {
  return (
    <label className="space-y-1 text-xs" title={title}><span className="block text-muted-foreground">{label}</span>
      <span className="flex items-center gap-1"><Input type="number" step={step} value={Number.isFinite(value) ? value : ''} onChange={(e) => onChange(Number(e.target.value))} className="h-8 w-full min-w-0" />{suffix && <span className="text-muted-foreground">{suffix}</span>}</span></label>)
}

function Compare({ kind, data, info, picked, onPick, unit }: { kind: Kind; data: Plan; info: Plan['strategy_info']; picked: string; onPick: (s: string) => void; unit: string }) {
  return (
    <div className="space-y-3">
      <div className="overflow-x-auto"><Table>
        <TableHeader><TableRow><TableHead>Way of sharing</TableHead>
          <TableHead className="text-right" title="How much of the possible benefit this way achieves">Benefit achieved</TableHead>
          <TableHead className="text-right" title="Share of the need left unmet, giving more weight to serious districts">Need left unmet</TableHead>
          <TableHead className="text-right">High Alert districts reached</TableHead><TableHead className="text-right">Critical districts fully covered</TableHead>
          <TableHead className="text-right" title={`Share of the ${unit} sent to districts with no current risk signal`}>Sent to low-risk districts</TableHead>
          <TableHead className="text-right">Most to one district</TableHead><TableHead className="text-right">Average distance</TableHead></TableRow></TableHeader>
        <TableBody>{ORDER.map((s) => { const m = kind.strategies[s].metrics; const rec = kind.recommended === s
          return (
            <TableRow key={s} data-state={picked === s ? 'selected' : undefined} className="cursor-pointer" onClick={() => onPick(s)} tabIndex={0} onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); onPick(s) } }} aria-label={`Show the ${info[s].label} allocation`}>
              <TableCell className="max-w-72 whitespace-normal"><div className="flex items-center gap-2"><span className="size-2.5 rounded-sm" style={{ background: STRAT_COLOR[s] }} /><span className="font-medium">{info[s].label}</span>{rec && <span className="rounded-md bg-primary/10 px-1.5 py-0.5 text-xs text-primary">most benefit</span>}</div>
                <div className="text-xs text-muted-foreground">{info[s].how}</div></TableCell>
              <TableCell className="text-right tabular-nums">{fmt(m.protection_pct, 1)}%</TableCell><TableCell className="text-right tabular-nums">{fmt(m.unmet_need_pct, 1)}%</TableCell>
              <TableCell className="text-right tabular-nums">{m.high_plus_reached}/{m.high_plus_total}</TableCell><TableCell className="text-right tabular-nums">{m.critical_fully_met}/{m.critical_total}</TableCell>
              <TableCell className="text-right tabular-nums">{fmt(m.to_low_risk_pct, 0)}%</TableCell><TableCell className="text-right tabular-nums">{fmt(m.largest_share_pct, 0)}%</TableCell><TableCell className="text-right tabular-nums">{m.avg_travel_km} km</TableCell>
            </TableRow>)
        })}</TableBody></Table></div>
      <ul className="list-disc space-y-1 pl-5 text-sm">{kind.comparison.map((c, i) => <li key={i}>{c}</li>)}</ul>
      <div className="text-xs text-muted-foreground">Benefit achieved (%) against the number of {unit} available</div>
      <div className="h-60" role="img" aria-label={`Benefit achieved against the number of ${unit} available, for each way of sharing`}>
        <ResponsiveContainer width="100%" height="100%">
          <LineChart data={kind.curve} margin={{ top: 22, right: 16, left: 0, bottom: 4 }}>
            <CartesianGrid stroke="currentColor" strokeOpacity={0.1} vertical={false} />
            <XAxis dataKey="budget" type="number" domain={['dataMin', 'dataMax']} tick={{ fontSize: 11 }} tickLine={false} axisLine={false} />
            <YAxis domain={[0, 100]} unit="%" tick={{ fontSize: 11 }} tickLine={false} axisLine={false} width={42} />
            <RTooltip formatter={(v, n) => [`${v}%`, info[String(n)]?.label ?? String(n)]} labelFormatter={(l) => `${l} ${unit}`} />
            <Legend formatter={(v) => info[String(v)]?.label ?? String(v)} wrapperStyle={{ fontSize: 12 }} />
            <ReferenceLine x={unit === 'teams' ? data.params.teams : data.params.supply_units} stroke="currentColor" strokeOpacity={0.4} strokeDasharray="3 3" label={{ value: 'your budget', fontSize: 10, position: 'top' }} />
            {ORDER.map((s) => <Line key={s} type="monotone" dataKey={s} stroke={STRAT_COLOR[s]} strokeDasharray={STRAT_DASH[s]} strokeWidth={2} dot={false} isAnimationActive={false} />)}
          </LineChart>
        </ResponsiveContainer>
      </div>
    </div>
  )
}

function Settings({ P, set, districts }: { P: Params; set: (p: Params) => void; districts: District[] }) {
  const up = (f: (c: Params) => void) => { const c = structuredClone(P); f(c); set(c) }
  return (
    <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-6">
      <Num label="Medical teams" value={P.teams} onChange={(n) => up((c) => { c.teams = n })} />
      <Num label="Supply units" step={50} value={P.supply_units} onChange={(n) => up((c) => { c.supply_units = n })} />
      <Num label="Max teams / district" value={P.max_teams_per_district} onChange={(n) => up((c) => { c.max_teams_per_district = n })} />
      <label className="space-y-1 text-xs"><span className="block text-muted-foreground">Help districts at</span>
        <NativeSelect className="w-full" value={P.min_level} onChange={(e) => up((c) => { c.min_level = e.target.value as Level })}>{(['Watch', 'High Alert', 'Critical'] as Level[]).map((l) => <option key={l} value={l}>{LEVEL_LABEL[l]} or higher</option>)}</NativeSelect></label>
      <label className="space-y-1 text-xs"><span className="block text-muted-foreground">Send from</span>
        <NativeSelect className="w-full" value={P.hub_district_id ?? ''} onChange={(e) => up((c) => { c.hub_district_id = e.target.value ? Number(e.target.value) : null })}><option value="">Central (NTR)</option>{[...districts].sort((a, b) => a.name.localeCompare(b.name)).map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}</NativeSelect></label>
      <Num label="Importance of people affected" step={0.05} value={P.weights.exposure} onChange={(n) => up((c) => { c.weights.exposure = n })} />
      <Num label="Importance of local shortages" step={0.05} value={P.weights.gap} onChange={(n) => up((c) => { c.weights.gap = n })} />
      <Num label="Penalty for distance" step={0.05} value={P.distance_weight} onChange={(n) => up((c) => { c.distance_weight = n })} title="Share of a district’s priority lost because it is far away" />
      <Num label="Value of each extra team (vs the one before)" step={0.05} value={P.decay} onChange={(n) => up((c) => { c.decay = n })} title="Each extra team in a district is worth this fraction of the one before" />
      <Num label="Supplies per expected case" step={0.5} value={P.units_per_flagged_case} onChange={(n) => up((c) => { c.units_per_flagged_case = n })} />
      <Num label="Furthest medicine move" suffix="km" value={P.network.max_km} onChange={(n) => up((c) => { c.network.max_km = n })} />
      <Num label="Share of spare stock that can move" suffix="%" value={P.network.release_pct} onChange={(n) => up((c) => { c.network.release_pct = n })} title="Share of a donor's surplus stock that may be moved" />
    </div>)
}

export default function Allocation() {
  const { can } = useAuth()
  const base = useQuery({ queryKey: ['alloc-plan'], queryFn: () => api.get<Plan>('/allocation/plan') })
  const [draft, setDraft] = useState<Params | null>(null)
  const [what, setWhat] = useState<Plan | null>(null)
  const [tab, setTab] = useState<'teams' | 'supply'>('teams')
  const [picked, setPicked] = useState<string | null>(null)
  const [netPick, setNetPick] = useState<string | null>(null)
  useEffect(() => { if (base.data && !draft) setDraft(structuredClone(base.data.params)) }, [base.data, draft])
  const sim = useMutation({ mutationFn: () => api.post<Plan>('/allocation/plan', { settings: draft }), onSuccess: (r) => { setWhat(r); setPicked(null); setNetPick(null) } })
  const plan = what ?? base.data
  const kind = plan?.[tab]
  const unit = tab === 'teams' ? 'teams' : 'supply units'
  const sel = picked ?? kind?.recommended ?? 'risk_weighted'
  const nsel = netPick ?? plan?.network.recommended ?? 'risk_weighted'
  const rows = useMemo(() => {
    if (!plan || !kind) return []
    const a = kind.strategies[sel].allocation
    return plan.districts.map((d) => ({ ...d, got: a[String(d.id)] ?? 0 })).filter((d) => d.got > 0 || d.eligible).sort((x, y) => y.got - x.got || y.priority - x.priority)
  }, [plan, kind, sel])

  if (base.error) return <ErrorNote error={base.error} />
  if (!plan || !kind || !draft) return <Skeleton className="h-96" />
  if (!plan.run) return <EmptyState title="Nothing to plan yet">The analysis has not been run, so there are no risk levels to plan from.</EmptyState>
  const m = kind.strategies[sel].metrics
  const net = plan.network.strategies[nsel]

  return (
    <div className="space-y-4">
      <PageHeader title="Resource planning: where should help go?"
        sub={<>Where should a limited number of medical teams and supplies go? Several ways of sharing them are compared side by side. <b>This is advice for planning, not a prediction</b> — nothing is sent anywhere; act on it through approved action plans.</>}
        right={what ? <span className="rounded-md border border-dashed px-2 py-1 text-xs"><FlaskConical className="mr-1 inline size-3" />What-if (not saved)</span> : <DataAsOfNote d={plan.data_as_of} />} />

      <Card>
        <CardHeader><CardTitle>What is available, and what matters most</CardTitle>
          <CardDescription>Districts are ranked by how serious the situation is, how many people are affected, how little local capacity there is, and how far away they are. Teams are sent from <b>{plan.hub}</b> to districts at {LEVEL_LABEL[plan.eligible_from]} or higher.</CardDescription></CardHeader>
        <CardContent className="space-y-3">
          {can('dmho', 'admin') ? (<>
            <Settings P={draft} set={setDraft} districts={plan.districts} />
            <div className="flex flex-wrap items-center gap-2">
              <Button size="sm" disabled={sim.isPending} onClick={() => sim.mutate()}>{sim.isPending ? 'Planning…' : 'Plan again with these settings'}</Button>
              <Button size="sm" variant="ghost" onClick={() => { setDraft(structuredClone(base.data!.params)); setWhat(null) }}><RotateCcw data-icon="inline-start" />Back to defaults</Button>
              {sim.error && <span role="alert" className="text-sm text-destructive">{(sim.error as Error).message}</span>}
            </div></>) : <p className="text-sm text-muted-foreground">Showing the default budget ({plan.params.teams} teams, {plan.params.supply_units} supply units). Only a DMHO or administrator can re-plan.</p>}
          <details className="text-sm"><summary className="cursor-pointer text-muted-foreground"><Info className="mr-1 inline size-3.5" />Assumptions</summary>
            <ul className="mt-2 list-disc space-y-1 pl-5 text-xs text-muted-foreground">{plan.assumptions.map((a, i) => <li key={i}>{a}</li>)}</ul></details>
        </CardContent>
      </Card>

      <div className="flex gap-1" role="tablist" aria-label="Resource">
        {(['teams', 'supply'] as const).map((t) => <Button key={t} role="tab" aria-selected={tab === t} size="sm" variant={tab === t ? 'default' : 'outline'} onClick={() => { setTab(t); setPicked(null) }}>{t === 'teams' ? `Medical teams (${plan.params.teams})` : `Supply units (${plan.params.supply_units})`}</Button>)}
      </div>

      <Card>
        <CardHeader><CardTitle>Ways of sharing the {unit}</CardTitle>
          <CardDescription>No single way is best on every measure. Click a row to see where it would send the {unit}. “Benefit achieved” rewards spreading help to more districts; “need left unmet” rewards fully covering the worst ones.</CardDescription></CardHeader>
        <CardContent><Compare kind={kind} data={plan} info={plan.strategy_info} picked={sel} onPick={setPicked} unit={unit} /></CardContent>
      </Card>

      <Card>
        <CardHeader><CardTitle>{plan.strategy_info[sel].label}: where the {unit} go</CardTitle>
          <CardDescription>{m.allocated} of {tab === 'teams' ? plan.params.teams : plan.params.supply_units} {unit} allocated across {m.districts_reached} districts; {fmt(m.population_reached / 1e6, 1)} M people in districts reached.</CardDescription></CardHeader>
        <CardContent>
          <div className="mb-3 grid grid-cols-2 gap-2 sm:grid-cols-4"><Stat label="Benefit achieved" value={`${fmt(m.protection_pct, 0)}%`} /><Stat label="Need left unmet" value={`${fmt(m.unmet_need_pct, 0)}%`} sub="serious districts count more" />
            <Stat label="High Alert districts reached" value={`${m.high_plus_reached}/${m.high_plus_total}`} /><Stat label="Avg distance" value={`${m.avg_travel_km} km`} sub={`from ${plan.hub}`} /></div>
          <div className="overflow-x-auto"><Table>
            <TableHeader><TableRow><TableHead>District</TableHead><TableHead>Risk</TableHead><TableHead>Priority</TableHead><TableHead className="text-right">Needs</TableHead><TableHead className="text-right">Allocated</TableHead><TableHead>Why</TableHead></TableRow></TableHeader>
            <TableBody>{rows.map((d) => (
              <TableRow key={d.id}><TableCell className="font-medium">{d.name}</TableCell>
                <TableCell><span className="inline-flex items-center gap-1.5 text-xs"><span className="size-2 rounded-full" style={{ background: STATUS_COLOR[d.eff_level] }} />{LEVEL_LABEL[d.eff_level]}</span></TableCell>
                <TableCell className="min-w-28"><div className="flex items-center gap-2"><span className="w-8 text-xs tabular-nums">{fmt(d.priority * 100, 0)}</span><Meter value={d.priority * 100} /></div></TableCell>
                <TableCell className="text-right tabular-nums text-xs text-muted-foreground">{tab === 'teams' ? d.need_teams : fmt(d.need_units)}</TableCell>
                <TableCell className="text-right text-base font-semibold tabular-nums">{fmt(d.got)}</TableCell>
                <TableCell className="text-xs text-muted-foreground">{d.why}</TableCell></TableRow>))}
            </TableBody></Table></div>
        </CardContent>
      </Card>

      <Card>
        <CardHeader><CardTitle>Moving medicines between neighbouring districts</CardTitle>
          <CardDescription>Districts expected to run short are matched with low-risk <b>neighbouring</b> districts that hold spare stock, within {plan.params.network.max_km} km. Only {plan.params.network.release_pct}% of a district’s spare stock is moved. If no neighbouring district has spare stock, nothing is suggested.</CardDescription></CardHeader>
        <CardContent className="space-y-3">
          <div className="grid gap-2 sm:grid-cols-2">{['risk_weighted', 'nearest_first'].map((s) => { const nm = plan.network.strategies[s].metrics
            return (
              <button key={s} type="button" onClick={() => setNetPick(s)} aria-pressed={nsel === s} className={`rounded-lg border p-3 text-left text-sm transition-colors hover:bg-muted/50 ${nsel === s ? 'border-primary bg-primary/5' : ''}`}>
                <div className="flex items-center gap-2 font-medium">{plan.network_info[s].label}{plan.network.recommended === s && <span className="rounded-md bg-primary/10 px-1.5 py-0.5 text-xs font-normal text-primary">better here</span>}</div>
                <div className="text-xs text-muted-foreground">{plan.network_info[s].how}</div>
                <div className="mt-2 text-xs tabular-nums">Shortage covered {fmt(nm.need_covered_pct, 1)}% · High Alert shortages fully met {nm.high_plus_fully_covered} of {nm.high_plus_short} · {nm.moves} moves · average {nm.avg_distance_km} km · {nm.districts_helped} districts helped, {nm.districts_donating} giving</div>
              </button>)
          })}</div>
          <ul className="list-disc space-y-1 pl-5 text-sm">{plan.network.comparison.map((c, i) => <li key={i}>{c}</li>)}</ul>
          {net.moves.length === 0 && <EmptyState title="No suitable transfer is currently available">No neighbouring district both needs medicines and has spare stock nearby.</EmptyState>}
          {net.moves.length > 0 && <div className="max-h-96 overflow-auto"><Table>
            <TableHeader><TableRow><TableHead>Medicine</TableHead><TableHead className="text-right">Amount</TableHead><TableHead>From</TableHead><TableHead>To</TableHead><TableHead className="text-right">Distance</TableHead></TableRow></TableHeader>
            <TableBody>{net.moves.map((mv) => (
              <TableRow key={mv.id} title={mv.reason}><TableCell className="font-medium">{mv.item_name}</TableCell><TableCell className="text-right tabular-nums">{fmt(mv.quantity)} {mv.unit}</TableCell>
                <TableCell>{mv.from.name} <span className="text-xs text-muted-foreground">({LEVEL_LABEL[mv.from.level]}, {mv.from.cover_days} days of stock)</span></TableCell>
                <TableCell>{mv.to.name} <span className="text-xs text-muted-foreground">({LEVEL_LABEL[mv.to.level]}, {mv.to.cover_days} days of stock)</span></TableCell>
                <TableCell className="text-right tabular-nums">{mv.distance_km} km</TableCell></TableRow>))}</TableBody></Table></div>}
        </CardContent>
      </Card>
      <p className="text-xs text-muted-foreground">{plan.note}</p>
    </div>
  )
}
