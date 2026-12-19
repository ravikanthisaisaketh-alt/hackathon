import { useMutation, useQuery } from '@tanstack/react-query'
import { FlaskConical, Info, Play, Plus, Trash2 } from 'lucide-react'
import { useMemo, useState } from 'react'
import { Area, CartesianGrid, ComposedChart, Legend, Line, ResponsiveContainer, Tooltip as RTooltip, XAxis, YAxis } from 'recharts'
import { ErrorNote, NativeSelect, PageHeader } from '@/components/bits'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Skeleton } from '@/components/ui/skeleton'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { api } from '@/lib/api'
import { fmt } from '@/lib/viz'
import { LEVEL_LABEL, STATUS_COLOR } from '@/lib/labels'
import { DataAsOfNote } from '@/components/clarity'
import type { Level } from '@/lib/types'

type Shock = { district_id: number; category: string; multiplier: number }
type Scenario = { name: string; horizon_weeks: number; rain_weeks: number; heat_weeks: number; shocks: Shock[] }
type Interv = { id: string; coverage_pct: number }
type Strategy = { name: string; interventions: Interv[]; scope: { min_level: Level } }
type Catalog = { id: string; label: string; kind: string; targets: string[]; lag_weeks: number; effect: { low: number; mid: number; high: number }; note: string }
type Defaults = { interventions: Catalog[]; presets: Array<{ id: string; label: string; scenario: Scenario }>; strategy_presets: Strategy[]; max_horizon: number; max_shock: number; note: string }
type DistRow = { district_id: number; district: string; eff_level: Level; in_scope: boolean; cases_total: number; peak_week: number; peak_cases: number; beds_needed: number; bed_gap: number; icu_needed: number; projected_occupancy_pct: number | null; gap_level: string; short_medicines: string[] }
type Variant = { weekly: Record<string, number[]>; cases_total: number; peak_week: number; peak_cases: number; admissions_total: number; beds_needed: number; icu_needed: number; extra_nurses: number; extra_doctors: number; bed_gap: number; medicine_surge_units: number
  max_occupancy_pct: number; districts_over_95pct: number; medicine_shortfall_units: number; districts_in_shortfall: number; shortfall_districts: string[]; districts_short_of_medicine: number; districts: DistRow[] }
type Plan = { name: string; interventions: Array<Interv & { label: string }>; variants: Record<'best' | 'expected' | 'worst', Variant>; vs_no_action?: Record<string, { cases_averted: number; beds_saved: number }> }
type Result = { data_as_of?: import('@/lib/types').DataAsOf; scenario: Scenario; results: Record<string, Plan>; assumptions: string[]; summary: string[]; disclaimer: string; run: { id: number } | null; districts: Array<{ id: number; name: string; level: Level }> }

const CATS = [['all', 'All diseases'], ['vector_borne', 'Mosquito-borne'], ['waterborne', 'Water-borne'], ['heat', 'Heat']]
const VAR = ['best', 'expected', 'worst'] as const
const VAR_LABEL = { best: 'Best', expected: 'Expected', worst: 'Worst' }
const PLAN_COLOR: Record<string, string> = { no_action: '#8a8a93', strategy_a: '#257de0', strategy_b: '#f47230' }
const METRICS: Array<[string, string, (v: Variant) => string | number]> = [
  ['Cases over the horizon', 'Total weekly cases across all diseases and districts', (v) => fmt(v.cases_total)],
  ['Busiest week', 'Cases in the peak week (week number)', (v) => `${fmt(v.peak_cases)} (wk ${v.peak_week})`],
  ['Hospital admissions', 'Extra admissions above the usual seasonal level', (v) => fmt(v.admissions_total)],
  ['Extra beds needed', 'Total of the extra beds each district needs in its busiest week', (v) => fmt(v.beds_needed, 0)],
  ['Extra ICU beds needed', 'Extra ICU beds each district needs in its busiest week', (v) => fmt(v.icu_needed, 0)],
  ['Extra nurses / doctors', 'To staff the surge beds', (v) => `${v.extra_nurses} / ${v.extra_doctors}`],
  ['Fullest district’s beds in use', 'Highest share of beds in use in any district', (v) => `${fmt(v.max_occupancy_pct, 0)}%`],
  ['Districts that may run short', '95% or more of beds in use, or short of beds, ICU or medicines', (v) => v.districts_in_shortfall],
  ['Medicine shortage (units)', 'Units short in the busiest weeks, if there is no resupply', (v) => fmt(v.medicine_shortfall_units)],
]

function Num({ label, value, onChange, step = 1, min, max }: { label: string; value: number; onChange: (n: number) => void; step?: number; min?: number; max?: number }) {
  return <label className="space-y-1 text-xs"><span className="block text-muted-foreground">{label}</span><Input type="number" step={step} min={min} max={max} value={Number.isFinite(value) ? value : ''} onChange={(e) => onChange(Number(e.target.value))} className="h-8 w-full" /></label>
}

function StrategyEditor({ id, st, set, catalog }: { id: string; st: Strategy; set: (s: Strategy) => void; catalog: Catalog[] }) {
  const has = (i: string) => st.interventions.find((x) => x.id === i)
  const toggle = (i: string) => set({ ...st, interventions: has(i) ? st.interventions.filter((x) => x.id !== i) : [...st.interventions, { id: i, coverage_pct: 100 }] })
  return (
    <div className="space-y-2 rounded-lg border p-3">
      <div className="flex flex-wrap items-center gap-2">
        <span className="size-2.5 rounded-sm" style={{ background: PLAN_COLOR[id] }} />
        <Input aria-label={`${id === 'strategy_a' ? 'Strategy A' : 'Strategy B'} name`} className="h-8 max-w-56" value={st.name} maxLength={60} onChange={(e) => set({ ...st, name: e.target.value })} />
        <label className="flex items-center gap-1 text-xs text-muted-foreground">applies to districts at
          <NativeSelect value={st.scope.min_level} onChange={(e) => set({ ...st, scope: { min_level: e.target.value as Level } })} aria-label="Scope">{(['Watch', 'High Alert', 'Critical'] as Level[]).map((l) => <option key={l} value={l}>{LEVEL_LABEL[l]}</option>)}</NativeSelect> or higher</label>
      </div>
      <ul className="grid gap-1.5 sm:grid-cols-2">
        {catalog.map((c) => { const on = has(c.id); return (
          <li key={c.id} className="flex items-start gap-2 text-sm">
            <input type="checkbox" id={`${id}-${c.id}`} className="mt-1" checked={!!on} onChange={() => toggle(c.id)} />
            <label htmlFor={`${id}-${c.id}`} className="flex-1 leading-tight" title={c.note}>{c.label}<span className="block text-xs text-muted-foreground">{c.targets.join(', ')} · effect {c.effect.low * 100}–{c.effect.high * 100}%{c.lag_weeks ? ` · ${c.lag_weeks} wk lag` : ''}</span></label>
            {on && <label className="flex items-center gap-1 text-xs"><span className="sr-only">Coverage for {c.label}</span><Input type="number" min={0} max={100} value={on.coverage_pct} className="h-7 w-16"
              onChange={(e) => set({ ...st, interventions: st.interventions.map((x) => (x.id === c.id ? { ...x, coverage_pct: Number(e.target.value) } : x)) })} />%</label>}
          </li>) })}
      </ul>
    </div>)
}

export default function Scenarios() {
  const def = useQuery({ queryKey: ['scenario-defaults'], queryFn: () => api.get<Defaults>('/scenarios/defaults') })
  const [sc, setSc] = useState<Scenario>({ name: 'Custom scenario', horizon_weeks: 4, rain_weeks: 2, heat_weeks: 0, shocks: [] })
  const [strats, setStrats] = useState<Strategy[]>([])
  const [view, setView] = useState('no_action')
  const [series, setSeries] = useState('total')
  const [dview, setDview] = useState<'expected' | 'best' | 'worst'>('expected')
  const [res, setRes] = useState<Result | null>(null)
  const run = useMutation({ mutationFn: () => api.post<Result>('/scenarios/simulate', { scenario: sc, strategies: strats }), onSuccess: (r) => { setRes(r); setView('no_action') } })
  const dq = useQuery({ queryKey: ['district-list'], queryFn: () => api.get<Array<{ id: number; name: string }>>('/districts') })
  const dists = useMemo(() => [...(dq.data ?? [])].sort((a, b) => a.name.localeCompare(b.name)), [dq.data])

  if (def.error) return <ErrorNote error={def.error} />
  if (!def.data) return <Skeleton className="h-96" />
  const D = def.data
  const plans = res ? Object.entries(res.results) : []
  const chart = res ? Array.from({ length: res.scenario.horizon_weeks }, (_, k) => {
    const sel = res.results[view].variants
    const row: Record<string, number | string> = { week: `Week ${k + 1}`, lo: sel.best.weekly[series][k], band: sel.worst.weekly[series][k] - sel.best.weekly[series][k] }
    for (const [key, p] of plans) row[key] = p.variants.expected.weekly[series][k]
    return row
  }) : []
  const rows = res ? [...res.results[view].variants[dview].districts].sort((a, b) => b.beds_needed - a.beds_needed || b.cases_total - a.cases_total).slice(0, 14) : []

  return (
    <div className="space-y-4">
      <PageHeader title="What-if scenarios"
        sub={<>Ask “what if?” and compare the best, most likely and worst outcomes side by side, with and without prevention measures. <b>These are scenarios based on stated assumptions, not predictions.</b></>}
        right={<span className="rounded-md border border-dashed px-2 py-1 text-xs"><FlaskConical className="mr-1 inline size-3" />Nothing is saved; alert levels are not changed</span>} />

      <Card>
        <CardHeader><CardTitle>1. Choose a scenario</CardTitle><CardDescription>Start from an example or set the conditions yourself.</CardDescription></CardHeader>
        <CardContent className="space-y-3">
          <div className="flex flex-wrap gap-2">{D.presets.map((p) => <Button key={p.id} size="sm" variant="outline" onClick={() => setSc(structuredClone(p.scenario))}>{p.label}</Button>)}</div>
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
            <Num label="Weeks to look ahead" min={1} max={D.max_horizon} value={sc.horizon_weeks} onChange={(n) => setSc({ ...sc, horizon_weeks: n })} />
            <Num label="Heavy rain continues for (weeks)" min={0} max={sc.horizon_weeks} value={sc.rain_weeks} onChange={(n) => setSc({ ...sc, rain_weeks: n })} />
            <Num label="Heatwave continues for (weeks)" min={0} max={sc.horizon_weeks} value={sc.heat_weeks} onChange={(n) => setSc({ ...sc, heat_weeks: n })} />
          </div>
          <div className="space-y-2">
            <div className="text-xs text-muted-foreground">Sudden rise in cases — “what if cases in a district multiply by…”</div>
            {sc.shocks.map((s, i) => (
              <div key={i} className="flex flex-wrap items-end gap-2">
                <label className="space-y-1 text-xs"><span className="block text-muted-foreground">District</span>
                  <NativeSelect value={s.district_id} onChange={(e) => setSc({ ...sc, shocks: sc.shocks.map((x, j) => (j === i ? { ...x, district_id: Number(e.target.value) } : x)) })}>{dists.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}</NativeSelect></label>
                <label className="space-y-1 text-xs"><span className="block text-muted-foreground">Which diseases</span>
                  <NativeSelect value={s.category} onChange={(e) => setSc({ ...sc, shocks: sc.shocks.map((x, j) => (j === i ? { ...x, category: e.target.value } : x)) })}>{CATS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</NativeSelect></label>
                <div className="w-24"><Num label="Multiplier ×" step={0.5} min={0.1} max={D.max_shock} value={s.multiplier} onChange={(n) => setSc({ ...sc, shocks: sc.shocks.map((x, j) => (j === i ? { ...x, multiplier: n } : x)) })} /></div>
                <Button size="icon" variant="ghost" aria-label="Remove shock" onClick={() => setSc({ ...sc, shocks: sc.shocks.filter((_, j) => j !== i) })}><Trash2 className="size-4" /></Button>
              </div>))}
            <ShockAdder list={dists} onAdd={(s) => setSc({ ...sc, shocks: [...sc.shocks, s] })} />
          </div>
        </CardContent>
      </Card>

      <Card>
        <CardHeader><CardTitle>2. Prevention plans to compare <span className="text-sm font-normal text-muted-foreground">(optional, up to two)</span></CardTitle>
          <CardDescription>How well each measure works is an assumed range. “Coverage” is the share of that effect you can actually deliver.</CardDescription></CardHeader>
        <CardContent className="space-y-3">
          {strats.map((s, i) => <StrategyEditor key={i} id={i === 0 ? 'strategy_a' : 'strategy_b'} st={s} catalog={D.interventions} set={(n) => setStrats(strats.map((x, j) => (j === i ? n : x)))} />)}
          <div className="flex flex-wrap gap-2">
            {strats.length < 2 && <Button size="sm" variant="outline" onClick={() => setStrats([...strats, structuredClone(D.strategy_presets[strats.length] ?? { name: `Strategy ${'AB'[strats.length]}`, interventions: [], scope: { min_level: 'Watch' } })])}><Plus data-icon="inline-start" />Add strategy {strats.length ? 'B' : 'A'}</Button>}
            {strats.length > 0 && <Button size="sm" variant="ghost" onClick={() => setStrats(strats.slice(0, -1))}>Remove last strategy</Button>}
          </div>
        </CardContent>
      </Card>

      <div className="flex flex-wrap items-center gap-3">
        <Button disabled={run.isPending} onClick={() => run.mutate()}><Play data-icon="inline-start" />{run.isPending ? 'Working it out…' : 'Show what could happen'}</Button>
        {run.error && <span role="alert" className="text-sm text-destructive">{(run.error as Error).message}</span>}
      </div>

      {res && (<>
        <Card>
          <CardHeader><div className="flex flex-wrap items-center justify-between gap-2"><CardTitle>Result — {res.scenario.name}</CardTitle><DataAsOfNote d={res.data_as_of} /></div><CardDescription>{res.disclaimer}</CardDescription></CardHeader>
          <CardContent className="space-y-4">
            <ul className="list-disc space-y-1 pl-5 text-sm">{res.summary.map((s, i) => <li key={i}>{s}</li>)}</ul>
            <div className="overflow-x-auto rounded-lg border"><Table>
              <TableHeader>
                <TableRow><TableHead rowSpan={2} className="align-bottom">Outcome</TableHead>
                  {plans.map(([key, p]) => <TableHead key={key} colSpan={3} className="border-l text-center"><span className="inline-flex items-center gap-1.5"><span className="size-2.5 rounded-sm" style={{ background: PLAN_COLOR[key] }} />{p.name}</span></TableHead>)}</TableRow>
                <TableRow>{plans.flatMap(([key]) => VAR.map((v, i) => <TableHead key={`${key}-${v}`} className={`text-right text-xs ${i === 0 ? 'border-l' : ''}`}>{VAR_LABEL[v]}</TableHead>))}</TableRow>
              </TableHeader>
              <TableBody>{METRICS.map(([label, tip, f]) => (
                <TableRow key={label}><TableCell className="font-medium" title={tip}>{label}</TableCell>
                  {plans.flatMap(([key, p]) => VAR.map((v, i) => <TableCell key={`${key}-${v}`} className={`text-right tabular-nums ${i === 0 ? 'border-l' : ''} ${v === 'expected' ? 'font-semibold' : 'text-muted-foreground'}`}>{f(p.variants[v])}</TableCell>))}</TableRow>))}
              </TableBody></Table></div>
            <p className="text-xs text-muted-foreground">Best = the low end of the forecast range, the weakest weather effect and the most effective measures. Worst = the opposite. Most likely = the middle of each.</p>
          </CardContent>
        </Card>

        <Card>
          <CardHeader><CardTitle>Cases week by week</CardTitle><CardDescription>Each line is the most likely case for a plan; the shaded band runs from best to worst for the plan chosen here.
            <NativeSelect className="ml-2" value={series} onChange={(e) => setSeries(e.target.value)} aria-label="Diseases shown"><option value="total">All diseases</option><option value="vector_borne">Vector-borne</option><option value="waterborne">Water-borne</option><option value="heat">Heat</option></NativeSelect>
            <NativeSelect className="ml-2" value={view} onChange={(e) => setView(e.target.value)} aria-label="Plan for band and table">{plans.map(([k, p]) => <option key={k} value={k}>{p.name}</option>)}</NativeSelect></CardDescription></CardHeader>
          <CardContent>
            <div className="h-72" role="img" aria-label="Projected weekly cases for each plan with a best-to-worst band">
              <ResponsiveContainer width="100%" height="100%">
                <ComposedChart data={chart} margin={{ top: 8, right: 16, left: 8, bottom: 0 }}>
                  <CartesianGrid stroke="currentColor" strokeOpacity={0.1} vertical={false} />
                  <XAxis dataKey="week" tick={{ fontSize: 11 }} tickLine={false} axisLine={false} />
                  <YAxis tick={{ fontSize: 11 }} tickLine={false} axisLine={false} width={56} tickFormatter={(v: number) => fmt(v)} />
                  <RTooltip formatter={(v, n) => (n === 'lo' || n === 'band' ? [fmt(Number(v)), n === 'lo' ? 'Best case' : 'Worst − best'] : [fmt(Number(v)), res.results[String(n)]?.name ?? String(n)])} />
                  <Legend formatter={(v) => (v === 'band' ? 'Best–worst range' : v === 'lo' ? '' : res.results[String(v)]?.name ?? String(v))} payloadUniqBy wrapperStyle={{ fontSize: 12 }} />
                  <Area dataKey="lo" stackId="b" stroke="none" fill="transparent" isAnimationActive={false} legendType="none" />
                  <Area dataKey="band" stackId="b" stroke="none" fill={PLAN_COLOR[view]} fillOpacity={0.18} isAnimationActive={false} />
                  {plans.map(([key]) => <Line key={key} dataKey={key} stroke={PLAN_COLOR[key]} strokeWidth={2} dot={{ r: 3 }} isAnimationActive={false} strokeDasharray={key === 'no_action' ? '5 4' : undefined} />)}
                </ComposedChart>
              </ResponsiveContainer>
            </div>
          </CardContent>
        </Card>

        <Card>
          <CardHeader><CardTitle>Which districts are affected most</CardTitle>
            <CardDescription>{res.results[view].name} · <NativeSelect value={dview} onChange={(e) => setDview(e.target.value as typeof dview)} aria-label="Case"><option value="expected">expected</option><option value="best">best</option><option value="worst">worst</option></NativeSelect> case · 14 districts needing the most beds</CardDescription></CardHeader>
          <CardContent><div className="overflow-x-auto"><Table>
            <TableHeader><TableRow><TableHead>District</TableHead><TableHead>Alert level now</TableHead><TableHead className="text-right">Cases</TableHead><TableHead className="text-right">Busiest week</TableHead><TableHead className="text-right">Extra beds</TableHead><TableHead className="text-right">ICU</TableHead><TableHead className="text-right">Beds in use</TableHead><TableHead>Outlook</TableHead><TableHead>Medicines that may run short</TableHead></TableRow></TableHeader>
            <TableBody>{rows.map((r) => (
              <TableRow key={r.district_id}><TableCell className="font-medium">{r.district}{r.in_scope && <span className="ml-1.5 rounded bg-primary/10 px-1 text-xs text-primary">plan applies</span>}</TableCell>
                <TableCell><span className="inline-flex items-center gap-1.5 text-xs"><span className="size-2 rounded-full" style={{ background: STATUS_COLOR[r.eff_level] }} />{LEVEL_LABEL[r.eff_level]}</span></TableCell>
                <TableCell className="text-right tabular-nums">{fmt(r.cases_total)}</TableCell><TableCell className="text-right tabular-nums">{r.peak_week}</TableCell><TableCell className="text-right tabular-nums">{fmt(r.beds_needed, 0)}</TableCell><TableCell className="text-right tabular-nums">{fmt(r.icu_needed, 0)}</TableCell>
                <TableCell className="text-right tabular-nums">{fmt(r.projected_occupancy_pct, 0)}%</TableCell><TableCell className="text-xs">{r.gap_level === 'shortfall' ? 'May run short' : r.gap_level === 'watch' ? 'Under pressure' : 'Enough'}</TableCell>
                <TableCell className="text-xs">{r.short_medicines.join(', ') || '—'}</TableCell></TableRow>))}</TableBody></Table></div></CardContent>
        </Card>
        <details className="text-sm"><summary className="cursor-pointer text-muted-foreground"><Info className="mr-1 inline size-3.5" />What these numbers assume</summary>
          <ul className="mt-2 list-disc space-y-1 pl-5 text-xs text-muted-foreground">{res.assumptions.map((a, i) => <li key={i}>{a}</li>)}</ul></details>
      </>)}
    </div>
  )
}

function ShockAdder({ list, onAdd }: { list: Array<{ id: number; name: string }>; onAdd: (s: Shock) => void }) {
  const [id, setId] = useState<number | ''>('')
  return (
    <div className="flex flex-wrap items-end gap-2">
      <label className="space-y-1 text-xs"><span className="block text-muted-foreground">Add a shock in…</span>
        <NativeSelect value={id} onChange={(e) => setId(e.target.value ? Number(e.target.value) : '')} aria-label="District for new shock"><option value="">Choose a district</option>{list.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}</NativeSelect></label>
      <Button size="sm" variant="outline" disabled={id === ''} onClick={() => { if (id !== '') { onAdd({ district_id: id, category: 'all', multiplier: 2 }); setId('') } }}><Plus data-icon="inline-start" />Add (×2)</Button>
    </div>)
}
