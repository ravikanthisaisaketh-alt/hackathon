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
import { AssumptionNote, DataAsOfNote, Details, EmptyState, Help } from '@/components/clarity'
import { api } from '@/lib/api'
import { useAuth } from '@/lib/auth'
import type { AssumptionsInfo, DemandAssumptions, DemandOverview } from '@/lib/types'
import { DISEASE_LABEL, fmt, fmtDate } from '@/lib/viz'

const METHOD_LABEL: Record<string, string> = { cases: 'Forecast cases (default)', risk_flag: 'Share of the at-risk population', higher_of: 'Whichever needs more beds' }
const GAP = { shortfall: 'May run short', watch: 'Under pressure', none: 'Enough capacity' } as const
const GAP_COLOR = { shortfall: '#dc3c3d', watch: '#fbb315', none: '#0aac23' } as const
const KIND_LABEL = { beds: 'Hospital beds', icu: 'ICU beds', medicine: 'Medicine' } as const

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
        <label className="space-y-1 text-xs"><span className="block text-muted-foreground">How demand is estimated</span>
          <NativeSelect className="w-full" value={A.method} onChange={(e) => up((c) => { c.method = e.target.value as DemandAssumptions['method'] })}>{Object.entries(METHOD_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</NativeSelect></label>
        <p className="self-end text-xs text-muted-foreground">“Forecast cases” uses expected cases above the usual level and the share admitted to hospital. “Share of the at-risk population” plans from the part of a flagged district’s population that may fall ill and need hospital care.</p>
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
        <div className="mb-1 text-xs font-medium">At-risk population scenario — “X% of the at-risk population may need hospital care”</div>
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-4 lg:grid-cols-7">
          {(['Watch', 'High Alert', 'Critical'] as const).map((l) => <Num key={l} label={`Falling ill at ${l === 'Watch' ? 'Moderate Alert' : l}`} suffix="% pop/wk" step={0.005} value={A.risk_flag.incidence_pct[l]} onChange={(n) => up((c) => { c.risk_flag.incidence_pct[l] = n })} />)}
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
  const [pick, setPick] = useState<number | null>(null)
  useEffect(() => { if (info.data && !draft) setDraft(structuredClone(info.data.saved)) }, [info.data, draft])
  const sim = useMutation({ mutationFn: () => api.post<DemandOverview>('/demand/simulate', { assumptions: draft }), onSuccess: (r) => setWhat(r) })
  const save = useMutation({ mutationFn: () => api.put('/demand/assumptions', { assumptions: draft }), onSuccess: () => { qc.invalidateQueries({ queryKey: ['demand-assumptions'] }) } })
  const reset = useMutation({ mutationFn: () => api.post<{ saved: DemandAssumptions }>('/demand/assumptions/reset'), onSuccess: (r) => { setDraft(structuredClone(r.saved)); setWhat(null); qc.invalidateQueries({ queryKey: ['demand-assumptions'] }) } })

  const data = what ?? saved.data
  const A = data?.assumptions_used
  const rows = useMemo(() => [...(data?.districts ?? [])].sort((a, b) => (b.beds.projected_occupancy_pct ?? 0) - (a.beds.projected_occupancy_pct ?? 0)), [data])
  const chart = rows.slice(0, 8).map((d) => { const t = d.beds.total || 1; return { name: d.district.replace('Sri Potti Sriramulu ', '').replace('Dr. B.R. Ambedkar ', ''), current: +((100 * d.beds.occupied) / t).toFixed(1), surge: +((100 * d.beds.surge_needed) / t).toFixed(1) } })
  const transfers = (data?.transfers ?? []).filter((t) => !kind || t.kind === kind)
  const unresolved = (data?.districts ?? []).flatMap((d) => d.unresolved ?? [])
  const short = rows.filter((d) => d.gap_level === 'shortfall')
  const totalBeds = rows.reduce((a, d) => a + d.beds.surge_needed, 0)
  const sample = rows.find((d) => d.explanation)
  const chosen = rows.find((d) => d.district_id === pick) ?? null
  const err = (sim.error ?? save.error ?? reset.error) as Error | null

  return (
    <Card className="mb-4">
      <CardHeader>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <CardTitle className="flex items-center gap-2">Expected hospital demand next week {what && <span className="rounded-md border border-dashed px-1.5 py-0.5 text-xs font-normal"><FlaskConical className="mr-1 inline size-3" />What-if (not saved)</span>}</CardTitle>
          <div className="flex items-center gap-2"><DataAsOfNote d={data?.data_as_of} /><Button variant="outline" size="sm" onClick={() => setOpen(!open)} aria-expanded={open}><SlidersHorizontal data-icon="inline-start" />{open ? 'Hide assumptions' : 'Change assumptions'}</Button></div>
        </div>
        <CardDescription>A planning estimate for the week of {data?.target_week ? fmtDate(data.target_week) : '—'}, not a prediction. <Help>{'Every figure depends on the assumptions below. Change them to see how the picture moves.'}</Help></CardDescription>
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
                {save.isSuccess && <span className="text-xs text-muted-foreground">Saved — applies the next time the analysis runs.</span>}
              </>) : <span className="text-xs text-muted-foreground">Only a DMHO or administrator can change assumptions.</span>}
            </div>
            {err && <div role="alert" className="text-sm text-destructive">{err.message}</div>}
          </div>)}

        {!data ? <Skeleton className="h-56" /> : rows.length === 0 ? <EmptyState title="No estimate yet">The analysis has not been run, so there is no hospital demand estimate.</EmptyState> : (<>
          {/* the headline, with its assumptions right beside it */}
          <div className="grid gap-3 lg:grid-cols-[minmax(0,1fr)_minmax(0,1.2fr)]">
            <div className="rounded-lg border p-4">
              <div className="text-sm text-muted-foreground">Estimated extra hospital beds needed across the state</div>
              <div className="text-3xl font-semibold tabular-nums">{fmt(totalBeds, 0)} <span className="text-base font-normal text-muted-foreground">beds</span></div>
              <div className="mt-1 text-sm">{short.length === 0 ? 'No district is expected to run short.' : <><b>{short.length}</b> district{short.length === 1 ? '' : 's'} may run short: {short.slice(0, 4).map((d) => d.district).join(', ')}{short.length > 4 ? '…' : ''}</>}</div>
            </div>
            {sample?.explanation ? <AssumptionNote x={{ ...sample.explanation, headline: `How these estimates are made (example: ${sample.district})`, assumption: A?.method === 'risk_flag' ? `Based on the assumption that ${A.risk_flag.care_pct}% of the risk-flagged population may need hospital care.` : sample.explanation.assumption }} /> : null}
          </div>

          <div className="h-56" role="img" aria-label="Bars of beds in use now and extra beds expected for the eight districts under most pressure">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={chart} layout="vertical" margin={{ top: 4, right: 16, left: 24, bottom: 0 }}>
                <CartesianGrid stroke="currentColor" strokeOpacity={0.1} horizontal={false} /><XAxis type="number" domain={[0, (m: number) => Math.ceil(m / 10) * 10 + 10]} allowDecimals={false} tickFormatter={(v: number) => String(Math.round(v))} unit="%" tick={{ fontSize: 11 }} tickLine={false} axisLine={false} />
                <YAxis type="category" dataKey="name" width={110} interval={0} tick={{ fontSize: 11 }} tickLine={false} axisLine={false} />
                <RTooltip formatter={(v) => `${v}% of beds`} /><Legend wrapperStyle={{ fontSize: 12 }} />
                <ReferenceLine x={100} stroke="#dc3c3d" strokeDasharray="4 3" label={{ value: 'All beds full', fontSize: 10, position: 'top' }} />
                <Bar name="Beds in use now (reported)" dataKey="current" stackId="a" fill="#257de0" isAnimationActive={false} /><Bar name="Extra beds expected (estimate)" dataKey="surge" stackId="a" fill="#f47230" radius={[0, 3, 3, 0]} isAnimationActive={false} />
              </BarChart>
            </ResponsiveContainer>
          </div>

          <div className="overflow-x-auto"><Table>
            <TableHeader><TableRow><TableHead>District</TableHead><TableHead>Outlook</TableHead><TableHead className="text-right">Extra beds needed</TableHead><TableHead className="text-right">Beds in use next week</TableHead><TableHead>Medicines that may run short</TableHead></TableRow></TableHeader>
            <TableBody>{rows.filter((d) => d.gap_level !== 'none').map((d) => (
              <TableRow key={d.district_id} className="cursor-pointer" tabIndex={0} onClick={() => setPick(pick === d.district_id ? null : d.district_id)} onKeyDown={(e) => { if (e.key === 'Enter') setPick(pick === d.district_id ? null : d.district_id) }} data-state={pick === d.district_id ? 'selected' : undefined} aria-label={`Show how the estimate for ${d.district} was made`}>
                <TableCell className="font-medium">{d.district}</TableCell>
                <TableCell><span className="inline-flex items-center gap-1.5 text-xs"><i className="size-2.5 rounded-full" style={{ background: GAP_COLOR[d.gap_level] }} />{GAP[d.gap_level]}</span></TableCell>
                <TableCell className="text-right tabular-nums">{fmt(d.beds.surge_needed, 0)}</TableCell><TableCell className="text-right tabular-nums">{d.beds.projected_occupancy_pct == null ? 'No data' : `${fmt(d.beds.projected_occupancy_pct, 0)}%`}</TableCell>
                <TableCell className="whitespace-normal text-xs">{d.medicines.filter((m) => m.status === 'shortfall' && m.surge_units_7d > 0).map((m) => m.name).join(', ') || '—'}</TableCell></TableRow>))}</TableBody>
          </Table>{rows.every((d) => d.gap_level === 'none') && <EmptyState title="Enough capacity everywhere">No district is expected to run short under these assumptions.</EmptyState>}</div>
          {chosen && <div className="animate-in fade-in-0 duration-200">{chosen.explanation ? <AssumptionNote x={{ ...chosen.explanation, headline: `${chosen.district}: ${chosen.explanation.headline.replace('Estimated e', 'e')}` }} /> : <p className="text-sm text-muted-foreground">No explanation is stored for this district. Run the analysis again.</p>}</div>}
          {!chosen && rows.some((d) => d.gap_level !== 'none') && <p className="text-xs text-muted-foreground">Select a district to see exactly what its estimate assumes.</p>}

          <div>
            <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
              <h3 className="text-sm font-medium">Suggested moves between nearby hospitals <span className="font-normal text-muted-foreground">({transfers.length}) — advice only; an officer approves them in the district’s action plan</span></h3>
              <NativeSelect aria-label="Resource type" value={kind} onChange={(e) => setKind(e.target.value)}><option value="">All resources</option><option value="beds">Hospital beds</option><option value="icu">ICU beds</option><option value="medicine">Medicines</option></NativeSelect>
            </div>
            <p className="mb-2 text-xs text-muted-foreground">A move is suggested only when a hospital is expected to be {A?.redistribution.overload_pct}% full or more and another hospital <b>in the same district or an adjacent district, within {A?.redistribution.max_transfer_km} km</b>, has spare capacity. Hospitals without a recorded location are never used.</p>
            {transfers.length === 0 ? <EmptyState title="No suitable transfer is currently available">{unresolved.length ? 'Some hospitals are under pressure, but no nearby hospital has spare capacity to help (see below).' : 'No hospital is expected to be overloaded, so no move is needed.'}</EmptyState> : (
              <div className="max-h-96 overflow-auto rounded-lg border"><Table>
                <TableHeader><TableRow><TableHead>What</TableHead><TableHead>From</TableHead><TableHead /><TableHead>To</TableHead><TableHead className="text-right">Amount</TableHead><TableHead>Why this move</TableHead></TableRow></TableHeader>
                <TableBody>{transfers.map((t) => (
                  <TableRow key={t.id}>
                    <TableCell className="whitespace-nowrap text-xs">{KIND_LABEL[t.kind]}{t.item_name ? `: ${t.item_name}` : ''}</TableCell>
                    <TableCell className="whitespace-normal"><div className="text-sm font-medium">{t.from.name}</div><div className="text-xs text-muted-foreground">{t.from.district}</div></TableCell>
                    <TableCell><ArrowRight className="size-4 text-muted-foreground" aria-hidden /></TableCell>
                    <TableCell className="whitespace-normal"><div className="text-sm font-medium">{t.to.name}</div><div className="text-xs text-muted-foreground">{t.to.district}</div></TableCell>
                    <TableCell className="whitespace-nowrap text-right tabular-nums">{fmt(t.quantity)} {t.unit}</TableCell>
                    <TableCell className="max-w-80 whitespace-normal text-xs text-muted-foreground">{t.reason}<div className="mt-0.5">Location check: {t.location_check ?? `${t.distance_km} km apart`}.</div></TableCell></TableRow>))}</TableBody>
              </Table></div>)}
            {unresolved.length > 0 && (
              <Details className="mt-3" title={<span className="text-sm">Pressure that no nearby hospital can absorb ({unresolved.length})</span>}>
                <ul className="space-y-1.5 text-sm">{unresolved.slice(0, 12).map((u, i) => <li key={i}><b>{u.facility.name}</b> <span className="text-muted-foreground">({u.facility.district}) — {u.kind === 'medicine' ? u.item_name : u.kind === 'icu' ? 'ICU beds' : 'beds'}</span><div className="text-xs text-muted-foreground">{u.reason}</div></li>)}</ul>
              </Details>)}
          </div>

          <Details title={<span className="text-sm">All assumptions behind these numbers</span>}>
            <ul className="list-disc space-y-1 pl-5 text-xs">{data.assumptions.map((a) => <li key={a}>{a}</li>)}</ul>
          </Details>
        </>)}
        {saved.error && <ErrorNote error={saved.error} />}
      </CardContent>
    </Card>
  )
}
