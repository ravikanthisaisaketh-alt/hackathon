import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowRight, FlaskConical, RotateCcw, SlidersHorizontal } from 'lucide-react'
import { useEffect, useMemo, useState } from 'react'
import { Bar, BarChart, CartesianGrid, Legend, ReferenceLine, ResponsiveContainer, Tooltip as RTooltip, XAxis, YAxis } from 'recharts'
import { ErrorNote, NativeSelect } from '@/components/bits'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Skeleton } from '@/components/ui/skeleton'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { api } from '@/lib/api'
import { useAuth } from '@/lib/auth'
import type { AssumptionsInfo, DemandAssumptions, DemandOverview } from '@/lib/types'
import { DISEASE_LABEL, fmt, fmtDate } from '@/lib/viz'

const METHOD_LABEL: Record<string, string> = { cases: 'Case forecast (default)', risk_flag: 'Risk-flagged population scenario', higher_of: 'Higher of the two' }
const GAP = { shortfall: 'Projected shortfall', watch: 'Watch', none: 'OK' } as const
const KIND_LABEL = { beds: 'Beds', icu: 'ICU', medicine: 'Medicine' } as const

function Num({ label, value, onChange, step = 1, suffix, title }: { label: string; value: number; onChange: (n: number) => void; step?: number; suffix?: string; title?: string }) {
  return (
    <label className="space-y-1 text-xs" title={title}><span className="block text-muted-foreground">{label}</span>
      <span className="flex items-center gap-1"><Input type="number" step={step} value={Number.isFinite(value) ? value : ''} onChange={(e) => onChange(Number(e.target.value))} className="h-8 w-full min-w-0" />{suffix && <span className="text-muted-foreground">{suffix}</span>}</span></label>
  )
}

function Editor({ A, set }: { A: DemandAssumptions; set: (a: DemandAssumptions) => void }) {
  const up = (fn: (a: DemandAssumptions) => void) => { const c = structuredClone(A); fn(c); set(c) }
  const pct = (n: number) => Math.round(n * 1000) / 10
  return (
    <div className="space-y-4">
      <div className="grid gap-3 sm:grid-cols-[minmax(0,1fr)_2fr]">
        <label className="space-y-1 text-xs"><span className="block text-muted-foreground">Planning method</span>
          <NativeSelect className="w-full" value={A.method} onChange={(e) => up((c) => { c.method = e.target.value as DemandAssumptions['method'] })}>{Object.entries(METHOD_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</NativeSelect></label>
        <p className="self-end text-xs text-muted-foreground">“Case forecast” projects from forecast cases × admission rate. “Risk-flagged population” plans from the share of the population in districts flagged Watch or above that may fall ill and need hospital care.</p>
      </div>
      <div>
        <div className="mb-1 text-xs font-medium">Per disease — admission, length of stay, ICU</div>
        <div className="overflow-x-auto"><Table><TableHeader><TableRow><TableHead>Disease</TableHead><TableHead className="w-32">% of cases admitted</TableHead><TableHead className="w-32">Stay (days)</TableHead><TableHead className="w-32">% needing ICU</TableHead></TableRow></TableHeader>
          <TableBody>{Object.keys(A.admission_rate).map((d) => (
            <TableRow key={d}><TableCell>{DISEASE_LABEL[d] ?? d}</TableCell>
              <TableCell><Input aria-label={`${d} admission %`} type="number" step={1} className="h-8" value={pct(A.admission_rate[d])} onChange={(e) => up((c) => { c.admission_rate[d] = Number(e.target.value) / 100 })} /></TableCell>
              <TableCell><Input aria-label={`${d} stay`} type="number" step={0.5} className="h-8" value={A.los_days[d]} onChange={(e) => up((c) => { c.los_days[d] = Number(e.target.value) })} /></TableCell>
              <TableCell><Input aria-label={`${d} ICU %`} type="number" step={1} className="h-8" value={pct(A.icu_rate[d])} onChange={(e) => up((c) => { c.icu_rate[d] = Number(e.target.value) / 100 })} /></TableCell></TableRow>))}</TableBody></Table></div>
      </div>
      <div>
        <div className="mb-1 text-xs font-medium">Risk-flagged population scenario — “X% of the flagged population may need hospital care”</div>
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-4 lg:grid-cols-7">
          {(['Watch', 'High Alert', 'Critical'] as const).map((l) => <Num key={l} label={`Falling ill at ${l}`} suffix="% pop/wk" step={0.005} value={A.risk_flag.incidence_pct[l]} onChange={(n) => up((c) => { c.risk_flag.incidence_pct[l] = n })} />)}
          <Num label="X: need hospital care" suffix="%" value={A.risk_flag.care_pct} onChange={(n) => up((c) => { c.risk_flag.care_pct = n })} title="Share of flagged cases who may need hospital care" />
          <Num label="Stay" suffix="days" step={0.5} value={A.risk_flag.blended_los_days} onChange={(n) => up((c) => { c.risk_flag.blended_los_days = n })} />
          <Num label="Of admissions to ICU" suffix="%" value={A.risk_flag.icu_pct_of_admissions} onChange={(n) => up((c) => { c.risk_flag.icu_pct_of_admissions = n })} />
        </div>
      </div>
      <div>
        <div className="mb-1 text-xs font-medium">Staffing, medicines and redistribution rules</div>
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-4 lg:grid-cols-8">
          <Num label="Nurses / surge bed" step={0.05} value={A.nurses_per_bed} onChange={(n) => up((c) => { c.nurses_per_bed = n })} />
          <Num label="Doctors / surge bed" step={0.05} value={A.doctors_per_bed} onChange={(n) => up((c) => { c.doctors_per_bed = n })} />
          <Num label="Medicine use ×" step={0.1} value={A.medicine_use_multiplier} onChange={(n) => up((c) => { c.medicine_use_multiplier = n })} />
          <Num label="Overloaded at" suffix="%" value={A.redistribution.overload_pct} onChange={(n) => up((c) => { c.redistribution.overload_pct = n })} />
          <Num label="Relieve to" suffix="%" value={A.redistribution.target_pct} onChange={(n) => up((c) => { c.redistribution.target_pct = n })} />
          <Num label="Receiver max" suffix="%" value={A.redistribution.receiver_ceiling_pct} onChange={(n) => up((c) => { c.redistribution.receiver_ceiling_pct = n })} />
          <Num label="Max distance" suffix="km" value={A.redistribution.max_transfer_km} onChange={(n) => up((c) => { c.redistribution.max_transfer_km = n })} />
          <Num label="Medicine low if <" suffix="days" value={A.redistribution.med_low_days} onChange={(n) => up((c) => { c.redistribution.med_low_days = n })} />
        </div>
      </div>
    </div>
  )
}

export default function ResourceForecast() {
  const { can } = useAuth()
  const qc = useQueryClient()
  const saved = useQuery({ queryKey: ['demand'], queryFn: () => api.get<DemandOverview>('/demand') })
  const info = useQuery({ queryKey: ['demand-assumptions'], queryFn: () => api.get<AssumptionsInfo>('/demand/assumptions') })
  const [open, setOpen] = useState(false)
  const [draft, setDraft] = useState<DemandAssumptions | null>(null)
  const [what, setWhat] = useState<DemandOverview | null>(null)
  const [kind, setKind] = useState('')
  const [showAssump, setShowAssump] = useState(false)
  useEffect(() => { if (info.data && !draft) setDraft(structuredClone(info.data.saved)) }, [info.data, draft])
  const sim = useMutation({ mutationFn: () => api.post<DemandOverview>('/demand/simulate', { assumptions: draft }), onSuccess: (r) => setWhat(r) })
  const save = useMutation({ mutationFn: () => api.put('/demand/assumptions', { assumptions: draft }), onSuccess: () => { qc.invalidateQueries({ queryKey: ['demand-assumptions'] }) } })
  const reset = useMutation({ mutationFn: () => api.post<{ saved: DemandAssumptions }>('/demand/assumptions/reset'), onSuccess: (r) => { setDraft(structuredClone(r.saved)); setWhat(null); qc.invalidateQueries({ queryKey: ['demand-assumptions'] }) } })

  const data = what ?? saved.data
  const A = data?.assumptions_used
  const rows = useMemo(() => [...(data?.districts ?? [])].sort((a, b) => (b.beds.projected_occupancy_pct ?? 0) - (a.beds.projected_occupancy_pct ?? 0)), [data])
  const chart = rows.slice(0, 10).map((d) => { const t = d.beds.total || 1; return { name: d.district.replace('Sri Potti Sriramulu ', '').replace('Dr. B.R. Ambedkar ', ''), current: +((100 * d.beds.occupied) / t).toFixed(1), surge: +((100 * d.beds.surge_needed) / t).toFixed(1) } })
  const transfers = (data?.transfers ?? []).filter((t) => !kind || t.kind === kind)
  const overloaded = rows.flatMap((d) => d.facilities.filter((f) => f.status === 'overloaded').map((f) => ({ ...f, district: d.district })))
  const err = (sim.error ?? save.error ?? reset.error) as Error | null
  const label = A ? `${METHOD_LABEL[A.method]}; dengue ${Math.round(A.admission_rate.dengue * 100)}% admitted, ${A.risk_flag.care_pct}% of flagged population may need care` : ''

  return (
    <Card className="mb-4">
      <CardHeader>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <CardTitle className="flex items-center gap-2">Resource forecast — demand vs capacity {what && <span className="rounded-md border border-dashed px-1.5 py-0.5 text-xs font-normal"><FlaskConical className="mr-1 inline size-3" />What-if (not saved)</span>}</CardTitle>
          <Button variant="outline" size="sm" onClick={() => setOpen(!open)} aria-expanded={open}><SlidersHorizontal data-icon="inline-start" />{open ? 'Hide assumptions' : 'Adjust assumptions'}</Button>
        </div>
        <CardDescription>
          Next week{data?.target_week ? ` (week of ${fmtDate(data.target_week)})` : ''}. <b>Planning scenario, not a hard prediction</b> — every figure depends on adjustable assumptions{label ? ` — currently: ${label}` : ''}.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-5">
        {open && draft && info.data && (
          <div className="space-y-3 rounded-lg border bg-muted/30 p-3">
            <Editor A={draft} set={setDraft} />
            <div className="flex flex-wrap items-center gap-2">
              {can('dmho', 'admin') ? (<>
                <Button size="sm" disabled={sim.isPending} onClick={() => sim.mutate()}>{sim.isPending ? 'Recalculating…' : 'Recalculate (what-if)'}</Button>
                <Button size="sm" variant="secondary" disabled={save.isPending} onClick={() => save.mutate()}>Save as defaults</Button>
                <Button size="sm" variant="ghost" disabled={reset.isPending} onClick={() => reset.mutate()}><RotateCcw data-icon="inline-start" />Reset to defaults</Button>
                {what && <Button size="sm" variant="ghost" onClick={() => setWhat(null)}>Back to saved results</Button>}
                {save.isSuccess && <span className="text-xs text-muted-foreground">Saved — applies on the next pipeline run (Agent pipeline page).</span>}
              </>) : <span className="text-xs text-muted-foreground">Only a DMHO or administrator can change assumptions.</span>}
            </div>
            {err && <div role="alert" className="text-sm text-destructive">{err.message}</div>}
          </div>)}

        {!data ? <Skeleton className="h-56" /> : (<>
          <div className="h-64" role="img" aria-label="Stacked bars of current occupancy and projected surge for the ten districts under most pressure">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={chart} layout="vertical" margin={{ top: 4, right: 16, left: 24, bottom: 0 }}>
                <CartesianGrid stroke="currentColor" strokeOpacity={0.1} horizontal={false} /><XAxis type="number" domain={[0, (m: number) => Math.ceil(m / 10) * 10 + 10]} allowDecimals={false} tickFormatter={(v: number) => String(Math.round(v))} unit="%" tick={{ fontSize: 11 }} tickLine={false} axisLine={false} />
                <YAxis type="category" dataKey="name" width={110} interval={0} tick={{ fontSize: 11 }} tickLine={false} axisLine={false} />
                <RTooltip formatter={(v) => `${v}% of beds`} /><Legend wrapperStyle={{ fontSize: 12 }} />
                <ReferenceLine x={100} stroke="#dc3c3d" strokeDasharray="4 3" label={{ value: 'Full', fontSize: 10, position: 'top' }} />
                <Bar name="Occupied now" dataKey="current" stackId="a" fill="#257de0" /><Bar name="Projected surge (assumption-driven)" dataKey="surge" stackId="a" fill="#f47230" radius={[0, 3, 3, 0]} />
              </BarChart>
            </ResponsiveContainer>
          </div>

          <div className="overflow-x-auto"><Table>
            <TableHeader><TableRow><TableHead>District</TableHead><TableHead>Outlook</TableHead><TableHead className="text-right" title="Projected from the planning method and assumptions shown above">Projected beds</TableHead><TableHead className="text-right">Surge beds</TableHead><TableHead className="text-right">Beds short</TableHead><TableHead className="text-right">ICU short</TableHead><TableHead className="text-right">Extra nurses</TableHead><TableHead>Basis</TableHead><TableHead>Medicine shortfalls</TableHead></TableRow></TableHeader>
            <TableBody>{rows.filter((d) => d.gap_level !== 'none').map((d) => (
              <TableRow key={d.district_id}><TableCell className="font-medium">{d.district}</TableCell><TableCell className="text-xs">{GAP[d.gap_level]}</TableCell><TableCell className="text-right tabular-nums">{fmt(d.beds.projected_occupancy_pct, 0)}%</TableCell>
                <TableCell className="text-right tabular-nums">{fmt(d.beds.surge_needed, 1)}</TableCell><TableCell className="text-right tabular-nums">{fmt(d.beds.gap, 0)}</TableCell><TableCell className="text-right tabular-nums">{fmt(d.icu.gap, 1)}</TableCell><TableCell className="text-right tabular-nums">{d.staff.extra_nurses_needed}</TableCell>
                <TableCell className="text-xs text-muted-foreground" title="Change the planning method or rates above to see how this moves">{d.basis === 'cases' ? `${A ? Math.round(A.admission_rate.dengue * 100) : '—'}% of dengue cases admitted` : d.basis?.startsWith('risk') ? (d.scenario?.flagged ? `${d.scenario.care_pct}% of flagged pop. need care` : 'not flagged (Normal) — no scenario surge') : d.basis ?? '—'} <i>(adjustable)</i></TableCell>
                <TableCell className="whitespace-normal text-xs">{d.medicines.filter((m) => m.status === 'shortfall' && m.surge_units_7d > 0).map((m) => `${m.name} (~${fmt(m.shortfall_units)})`).join(', ') || '—'}</TableCell></TableRow>))}</TableBody>
          </Table>{rows.every((d) => d.gap_level === 'none') && <p className="py-3 text-center text-sm text-muted-foreground">No district has a projected shortfall under these assumptions.</p>}</div>

          <div>
            <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
              <h3 className="text-sm font-medium">Redistribution recommendations <span className="font-normal text-muted-foreground">({transfers.length}) — advisory; included in the district’s action brief, which needs officer approval</span></h3>
              <NativeSelect aria-label="Resource type" value={kind} onChange={(e) => setKind(e.target.value)}><option value="">All resources</option><option value="beds">Beds</option><option value="icu">ICU</option><option value="medicine">Medicines</option></NativeSelect>
            </div>
            <p className="mb-2 text-xs text-muted-foreground">When a hospital is projected ≥ {A?.redistribution.overload_pct}% occupied and a nearby one (same or adjacent district, within {A?.redistribution.max_transfer_km} km) has spare capacity, patients (stable / lower-acuity) or stock could move. {overloaded.length} facilit{overloaded.length === 1 ? 'y is' : 'ies are'} projected overloaded.</p>
            {transfers.length === 0 ? <p className="py-3 text-center text-sm text-muted-foreground">No redistribution needed or possible under these assumptions.</p> : (
              <div className="max-h-96 overflow-auto rounded-lg border"><Table>
                <TableHeader><TableRow><TableHead>Resource</TableHead><TableHead>From</TableHead><TableHead /><TableHead>To</TableHead><TableHead className="text-right">Quantity</TableHead><TableHead className="text-right">Distance</TableHead><TableHead>Why</TableHead></TableRow></TableHeader>
                <TableBody>{transfers.map((t) => (
                  <TableRow key={t.id}>
                    <TableCell className="whitespace-nowrap text-xs">{KIND_LABEL[t.kind]}{t.item_name ? `: ${t.item_name}` : ''}</TableCell>
                    <TableCell className="whitespace-normal"><div className="text-sm font-medium">{t.from.name}</div><div className="text-xs text-muted-foreground">{t.from.district}{t.kind !== 'medicine' ? ` · ${t.from_pct}% projected` : ` · ${t.from_cover_days} d cover`}</div></TableCell>
                    <TableCell><ArrowRight className="size-4 text-muted-foreground" /></TableCell>
                    <TableCell className="whitespace-normal"><div className="text-sm font-medium">{t.to.name}</div><div className="text-xs text-muted-foreground">{t.to.district}{t.cross_district ? ' · adjacent district' : ''}{t.kind !== 'medicine' ? ` · ${t.to_pct_before}% → ${t.to_pct_after}%` : ` · ${t.to_cover_days} d cover`}</div></TableCell>
                    <TableCell className="whitespace-nowrap text-right tabular-nums">{fmt(t.quantity)} {t.unit}</TableCell><TableCell className="text-right tabular-nums">{t.distance_km} km</TableCell>
                    <TableCell className="max-w-72 whitespace-normal text-xs text-muted-foreground">{t.reason}</TableCell></TableRow>))}</TableBody>
              </Table></div>)}
          </div>

          <div>
            <button type="button" className="text-xs underline underline-offset-2" onClick={() => setShowAssump(!showAssump)} aria-expanded={showAssump}>{showAssump ? 'Hide' : 'Show'} all assumptions behind these numbers (adjustable)</button>
            {showAssump && <ul className="mt-2 list-disc space-y-1 rounded-lg bg-muted/50 py-3 pr-3 pl-7 text-xs">{data.assumptions.map((a) => <li key={a}>{a}</li>)}</ul>}
          </div>
        </>)}
        {saved.error && <ErrorNote error={saved.error} />}
      </CardContent>
    </Card>
  )
}
