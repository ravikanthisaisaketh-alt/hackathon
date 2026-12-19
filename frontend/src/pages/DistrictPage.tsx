import { useQuery } from '@tanstack/react-query'
import { AlertTriangle, ArrowLeft, CloudRain, GitBranch, Info } from 'lucide-react'
import { useMemo, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { Area, Bar, CartesianGrid, ComposedChart, Legend, Line, LineChart, ReferenceDot, ResponsiveContainer, Tooltip as RTooltip, XAxis, YAxis } from 'recharts'
import { BandBadge, ProvenanceBadge, RiskBadge } from '@/components/badges'
import { ErrorNote, Meter, NativeSelect, PageHeader } from '@/components/bits'
import ScenarioBanner from '@/components/ScenarioBanner'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Skeleton } from '@/components/ui/skeleton'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { api } from '@/lib/api'
import type { CaseSeries, CatRisk, Category, DistrictRisk, WeatherModel, WeatherSeries } from '@/lib/types'
import { CATEGORY_LABEL, DISEASE_LABEL, LEVEL_COLOR, SERIES, fmt, fmtDate } from '@/lib/viz'

const CATS: Category[] = ['vector_borne', 'waterborne', 'heat']
const DISEASES_OF: Record<Category, string[]> = { vector_borne: ['dengue', 'malaria', 'chikungunya'], waterborne: ['diarrheal'], heat: ['heat_illness'] }
const KIND_COLOR: Record<string, string> = { real_spike: '#dc3c3d', unconfirmed_spike: '#f18a59', backlog_artifact: '#6b7280', reporting_gap: '#9c9c9c', under_reported: '#6b7280', elevated: '#fbb315' }
const KIND_LABEL: Record<string, string> = { real_spike: 'Real spike', unconfirmed_spike: 'Unconfirmed spike', backlog_artifact: 'Reporting backlog', reporting_gap: 'Reporting gap', under_reported: 'Under-reported', elevated: 'Elevated' }
const short = (iso: string) => fmtDate(iso).replace(/ \d{4}$/, '')

function Bars({ label, v, hint }: { label: string; v: number; hint?: string }) {
  return <div className="flex items-center gap-2 text-xs" title={hint}><span className="w-24 text-muted-foreground">{label}</span><Meter value={v * 100} color="var(--seq-550)" /><b className="w-9 text-right tabular-nums">{v.toFixed(2)}</b></div>
}

/** Disease-specific weather model: every named pattern, whether it fired, and the rule behind it. */
function PatternList({ m, compact = false }: { m: WeatherModel; compact?: boolean }) {
  const [all, setAll] = useState(false)
  const drivers = m.patterns.filter((p) => p.kind === 'driver')
  const inhib = m.patterns.filter((p) => p.kind === 'inhibitor' && p.strength > 0)
  const shown = all ? drivers : drivers.filter((p) => p.triggered)
  return (
    <div className="space-y-1.5 text-xs">
      <div className="flex items-center justify-between gap-2"><span className="font-medium">{m.triggered.length ? `${m.triggered.length} of ${drivers.length} patterns triggered` : 'No pattern triggered'}</span>
        <span className="text-muted-foreground tabular-nums">index {m.index.toFixed(2)} (range {m.range[0].toFixed(2)}–{m.range[1].toFixed(2)})</span></div>
      {m.by_disease && <div className="flex flex-wrap gap-x-3 text-muted-foreground">{Object.entries(m.by_disease).map(([d, v]) => <span key={d}>{DISEASE_LABEL[d] ?? d} <b className="text-foreground tabular-nums">{v.toFixed(2)}</b></span>)}</div>}
      <ul className="space-y-1">
        {shown.map((p) => (
          <li key={p.id} className="rounded-md border p-1.5" title={p.rule}>
            <div className="flex items-start justify-between gap-2"><span className="flex items-start gap-1.5"><i className={`mt-1 size-2.5 shrink-0 rounded-full ${p.triggered ? '' : 'border border-foreground/40'}`} style={p.triggered ? { background: '#f47230' } : undefined} /><b className="font-medium">{p.label}</b></span>
              <span className="shrink-0 tabular-nums"><b>{p.value}</b> {p.unit}</span></div>
            {!compact && <div className="pl-4 text-[11px] text-muted-foreground">Rule: {p.rule} · {p.window}</div>}
            <div className="pl-4"><Meter value={p.strength * 100} color={p.triggered ? '#f47230' : '#9c9c9c'} className="mt-0.5 h-1" /></div>
          </li>))}
        {inhib.map((p) => <li key={p.id} className="flex items-start justify-between gap-2 rounded-md border border-dashed p-1.5 text-muted-foreground" title={p.rule}><span>↓ {p.label}</span><span className="tabular-nums">{p.value} {p.unit} {p.note}</span></li>)}
      </ul>
      {drivers.length > shown.length && <button type="button" className="underline underline-offset-2" onClick={() => setAll(true)}>Show the {drivers.length - shown.length} patterns that did not trigger</button>}
      {all && <button type="button" className="ml-2 underline underline-offset-2" onClick={() => setAll(false)}>Hide</button>}
    </div>
  )
}

function CategoryCard({ c }: { c: CatRisk }) {
  const proj = c.projection
  return (
    <Card size="sm" className="border-t-4" style={{ borderTopColor: LEVEL_COLOR[c.level] }}>
      <CardHeader>
        <div className="flex items-start justify-between gap-2"><CardTitle>{CATEGORY_LABEL[c.category]}</CardTitle><RiskBadge level={c.level} /></div>
        <CardDescription>Score <b className="text-foreground">{fmt(c.score, 0)}</b> now · <b className="text-foreground">{fmt(c.score_7d, 0)}</b> in 7 d <RiskBadge level={c.level_7d} className="ml-1 align-middle" /></CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        <div className="space-y-1">
          <Bars label="Case evidence" v={c.evidence} hint="From confirmed counts: growth, level vs baseline, consecutive rises. Carries 70% of the score." />
          <Bars label="Weather factor" v={c.weather} hint="Risk factor only: gated by case evidence, max 15 points on its own." />
          <div className="text-[11px] text-muted-foreground">Data confidence {Math.round(c.data_confidence * 100)}%</div>
        </div>
        {c.weather_model && <div><div className="mb-1 text-xs font-medium">Weather triggers</div><PatternList m={c.weather_model} compact /></div>}
        {c.weather_advisory && <div className="flex gap-1.5 rounded-md border border-dashed p-2 text-xs"><CloudRain className="mt-0.5 size-3.5 shrink-0" /><span><b>Weather advisory only.</b> Hazardous weather but no case growth — not counted as outbreak risk.</span></div>}
        <div>
          <div className="mb-1 text-xs font-medium">Contributing factors</div>
          <ul className="space-y-1 text-xs">
            {c.factors.map((f, i) => (
              <li key={i} className="flex items-start justify-between gap-2"><span className="text-muted-foreground">{f.label}</span>
                <b className="shrink-0 tabular-nums">{f.points >= 0 ? '+' : ''}{f.points}</b></li>))}
          </ul>
        </div>
        {proj && (
          <div className="rounded-md bg-muted/50 p-2 text-xs">
            <div className="font-medium">7-day forward estimate</div>
            <div>~<b>{fmt(proj.cases_next)}</b> cases (week of {fmtDate(proj.target_week)}), 80% interval {fmt(proj.cases_lo)}–{fmt(proj.cases_hi)}</div>
            <div className="mt-1 text-muted-foreground">Model drivers (log scale): {Object.entries(proj.drivers).filter(([k]) => k !== 'region').map(([k, v]) => `${k.replace('_', ' ')} ${v >= 0 ? '+' : ''}${v}`).join(' · ')}</div>
          </div>)}
        {c.spread.length > 0 && <div className="text-xs"><GitBranch className="mr-1 inline size-3.5" />Spread pressure from {c.spread.map((s) => `${s.from} (${s.km} km)`).join(', ')}</div>}
      </CardContent>
    </Card>
  )
}

function CaseChart({ id, d }: { id: number; d: DistrictRisk }) {
  const [cat, setCat] = useState<Category>('vector_borne')
  const q = useQuery({ queryKey: ['cases', id], queryFn: () => api.get<CaseSeries>(`/districts/${id}/cases?weeks=52`) })
  const dis = DISEASES_OF[cat]
  const data = useMemo(() => {
    const by: Record<string, Record<string, number | null>> = {}
    for (const r of q.data?.series ?? []) { if (dis.includes(r.disease)) (by[r.week_start] ??= {})[r.disease] = r.cases }
    return Object.entries(by).sort().map(([w, v]) => ({ week: w, label: short(w), ...v }))
  }, [q.data, dis])
  const marks = d.anomalies.filter((a) => dis.includes(a.disease) && a.kind !== 'elevated' && a.observed != null)
  return (
    <Card>
      <CardHeader>
        <div className="flex flex-wrap items-center justify-between gap-2"><CardTitle>Weekly case trend</CardTitle>
          <NativeSelect aria-label="Category" value={cat} onChange={(e) => setCat(e.target.value as Category)}>{CATS.map((c) => <option key={c} value={c}>{CATEGORY_LABEL[c]}</option>)}</NativeSelect></div>
        <CardDescription>Last 52 weeks, reported cases. Gaps in a line are weeks with no report (not zero). Dots mark flagged weeks.</CardDescription>
      </CardHeader>
      <CardContent>
        {!q.data ? <Skeleton className="h-64" /> : (
          <div className="h-64" role="img" aria-label={`Line chart of weekly ${CATEGORY_LABEL[cat]} cases`}>
            <ResponsiveContainer width="100%" height="100%">
              <LineChart data={data} margin={{ top: 8, right: 12, left: -8, bottom: 0 }}>
                <CartesianGrid stroke="currentColor" strokeOpacity={0.1} vertical={false} />
                <XAxis dataKey="label" tick={{ fontSize: 11 }} tickLine={false} axisLine={false} interval={Math.floor(data.length / 8)} />
                <YAxis tick={{ fontSize: 11 }} tickLine={false} axisLine={false} />
                <RTooltip />
                <Legend iconType="plainline" wrapperStyle={{ fontSize: 12 }} />
                {dis.map((x, i) => <Line key={x} name={DISEASE_LABEL[x]} dataKey={x} stroke={SERIES[i]} strokeWidth={2} dot={false} connectNulls={false} />)}
                {marks.map((m, i) => <ReferenceDot key={i} x={short(m.week_start)} y={m.observed ?? 0} r={5} fill={KIND_COLOR[m.kind]} stroke="#fff" strokeWidth={2} />)}
              </LineChart>
            </ResponsiveContainer>
          </div>)}
        {marks.length > 0 && <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-xs">{[...new Set(marks.map((m) => m.kind))].map((k) => <span key={k} className="inline-flex items-center gap-1.5"><i className="size-2.5 rounded-full" style={{ background: KIND_COLOR[k] }} />{KIND_LABEL[k]}</span>)}</div>}
      </CardContent>
    </Card>
  )
}

function WeatherPanel({ id, d }: { id: number; d: DistrictRisk }) {
  const q = useQuery({ queryKey: ['wx', id], queryFn: () => api.get<WeatherSeries>(`/weather/district/${id}?days_back=30`) })
  const wa = d.weather
  const rmse = wa?.uncertainty.tmax_rmse_c ?? 1.5
  const data = useMemo(() => {
    if (!q.data) return []
    const obs = q.data.observed.map((o) => ({ label: short(o.date), rain_obs: o.precip_mm, tmax_obs: o.tmax_c }))
    const g = wa?.uncertainty.lead_growth ?? 0.2
    const fc = q.data.forecast.map((f, j) => ({ label: short(f.date), rain_fc: f.precip_mm, tmax_fc: f.tmax_c, band: f.tmax_c != null ? [f.tmax_c - rmse * (1 + g * j), f.tmax_c + rmse * (1 + g * j)] : null }))
    return [...obs, ...fc]
  }, [q.data, rmse, wa])
  return (
    <Card>
      <CardHeader>
        <div className="flex items-center justify-between gap-2"><CardTitle>Weather</CardTitle><ProvenanceBadge p="live" /></div>
        <CardDescription>Observed (30 d) and 7-day forecast. Shaded band = forecast uncertainty: ±{rmse} °C at day 1 widening to ±{(rmse * (1 + (wa?.uncertainty.lead_growth ?? 0.2) * 6)).toFixed(1)} °C at day 7 ({wa?.uncertainty.basis ?? 'n/a'}).</CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        {!q.data ? <Skeleton className="h-60" /> : (
          <div className="h-60" role="img" aria-label="Chart of daily rain and maximum temperature, observed and forecast">
            <ResponsiveContainer width="100%" height="100%">
              <ComposedChart data={data} margin={{ top: 8, right: 8, left: -12, bottom: 0 }}>
                <CartesianGrid stroke="currentColor" strokeOpacity={0.1} vertical={false} />
                <XAxis dataKey="label" tick={{ fontSize: 10 }} tickLine={false} axisLine={false} interval={4} />
                <YAxis yAxisId="r" tick={{ fontSize: 10 }} tickLine={false} axisLine={false} unit=" mm" />
                <YAxis yAxisId="t" orientation="right" domain={['auto', 'auto']} tick={{ fontSize: 10 }} tickLine={false} axisLine={false} unit="°" />
                <RTooltip />
                <Legend wrapperStyle={{ fontSize: 11 }} />
                <Bar yAxisId="r" name="Rain observed" dataKey="rain_obs" fill="#257de0" radius={[2, 2, 0, 0]} />
                <Bar yAxisId="r" name="Rain forecast" dataKey="rain_fc" fill="#257de0" fillOpacity={0.4} radius={[2, 2, 0, 0]} />
                <Area yAxisId="t" name="Forecast ±RMSE" dataKey="band" stroke="none" fill="#f47230" fillOpacity={0.18} legendType="none" />
                <Line yAxisId="t" name="Tmax observed" dataKey="tmax_obs" stroke="#f47230" strokeWidth={2} dot={false} />
                <Line yAxisId="t" name="Tmax forecast" dataKey="tmax_fc" stroke="#f47230" strokeWidth={2} strokeDasharray="4 3" dot={false} />
              </ComposedChart>
            </ResponsiveContainer>
          </div>)}
        {wa && (<>
          <div>
            <div className="mb-1 text-sm font-medium">What the weather is doing, by disease type</div>
            <ul className="space-y-1 text-xs">{CATS.map((k) => <li key={k} className="flex items-start justify-between gap-3"><span><b>{CATEGORY_LABEL[k]}:</b> <span className="text-muted-foreground">{wa.models[k].headline}</span></span>
              <span className="shrink-0 tabular-nums text-muted-foreground">index {wa.models[k].index.toFixed(2)}</span></li>)}</ul>
            <p className="mt-1 text-[11px] text-muted-foreground">Pattern-by-pattern detail (rule, value, window) is in each risk card above.</p>
          </div>
          <div className="grid gap-2 text-xs sm:grid-cols-3">
            <div className="rounded-md bg-muted/50 p-2"><div className="text-muted-foreground">Rain past 7 d / next 7 d</div><b>{fmt(wa.observed.rain_7d_mm)} / {fmt(wa.forecast.rain_7d_mm)} mm</b></div>
            <div className="rounded-md bg-muted/50 p-2"><div className="text-muted-foreground">Rain 2–5 wks ago (weekly mean)</div><b>{fmt(wa.observed.rain_lag_2_5w_weekly_mm)} mm</b></div>
            <div className="rounded-md bg-muted/50 p-2"><div className="text-muted-foreground">Heat streak ≥40 °C (range)</div><b>{wa.forecast.heat_streak_days} d ({wa.forecast.heat_streak_range[0]}–{wa.forecast.heat_streak_range[1]})</b></div>
          </div>
          {wa.forecast_vs_observed.length > 0 && (
            <div>
              <div className="mb-1 text-xs font-medium">Forecast vs observed, last {wa.forecast_vs_observed.length} days — measured day-ahead Tmax RMSE {wa.uncertainty.measured_tmax_rmse_c ?? '—'} °C, rain RMSE {wa.uncertainty.measured_rain_rmse_mm ?? '—'} mm</div>
              <div className="h-32"><ResponsiveContainer width="100%" height="100%">
                <LineChart data={wa.forecast_vs_observed.map((p) => ({ ...p, label: short(p.date) }))} margin={{ top: 4, right: 8, left: -20, bottom: 0 }}>
                  <CartesianGrid stroke="currentColor" strokeOpacity={0.1} vertical={false} /><XAxis dataKey="label" tick={{ fontSize: 10 }} tickLine={false} axisLine={false} interval={2} /><YAxis tick={{ fontSize: 10 }} tickLine={false} axisLine={false} domain={['auto', 'auto']} />
                  <RTooltip /><Legend wrapperStyle={{ fontSize: 11 }} iconType="plainline" />
                  <Line name="Forecast Tmax" dataKey="f_tmax" stroke="#f47230" strokeDasharray="4 3" strokeWidth={2} dot={false} /><Line name="Observed Tmax" dataKey="o_tmax" stroke="#f47230" strokeWidth={2} dot={false} />
                </LineChart></ResponsiveContainer></div>
            </div>)}
        </>)}
      </CardContent>
    </Card>
  )
}

export default function DistrictPage() {
  const { id } = useParams()
  const did = Number(id)
  const q = useQuery({ queryKey: ['district-risk', did], queryFn: () => api.get<DistrictRisk>(`/risk/district/${did}`), enabled: Number.isFinite(did) })
  const d = q.data
  if (q.error) return <ErrorNote error={q.error} />
  if (!d) return <Skeleton className="h-96" />
  if (!d.overall) return <div><Link to="/" className="text-sm underline">← Overview</Link><p className="mt-4 text-sm text-muted-foreground">No analysis has been run for this district yet.</p></div>
  const demand = d.demand
  return (
    <div className="space-y-4">
      <ScenarioBanner />
      <Link to="/" className="inline-flex items-center gap-1 text-sm text-muted-foreground hover:underline"><ArrowLeft className="size-3.5" />State overview</Link>
      <PageHeader title={d.district.name}
        sub={<>{d.district.region} · pop. {fmt(d.district.population)} (approx.) · {fmt(d.district.density)}/km² · ranked <b>#{d.rank}</b> of 28 · analysis run #{d.run?.id}</>}
        right={<div className="flex items-center gap-2"><span className="text-xs text-muted-foreground">Overall</span><RiskBadge level={d.overall.level} /><span className="text-xs text-muted-foreground">→ 7 d</span><RiskBadge level={d.overall.level_7d} /></div>} />
      {d.alerts.length > 0 && <div className="flex flex-wrap gap-2">{d.alerts.map((a) => <Link key={a.id} to="/briefs" className="inline-flex items-center gap-1.5 rounded-md border px-2 py-1 text-xs hover:bg-muted"><AlertTriangle className="size-3.5" style={{ color: LEVEL_COLOR[a.level] }} /><b>{a.level}</b> {CATEGORY_LABEL[a.category]} — {a.status.replace('_', ' ')}</Link>)}</div>}

      <div className="grid gap-4 lg:grid-cols-3">{CATS.map((c) => d.categories[c] && <CategoryCard key={c} c={d.categories[c]} />)}</div>

      <div className="grid gap-4 xl:grid-cols-2">
        <CaseChart id={did} d={d} />
        <WeatherPanel id={did} d={d} />
      </div>

      <div className="grid gap-4 xl:grid-cols-2">
        <Card>
          <CardHeader><CardTitle>Data quality & anomalies</CardTitle><CardDescription>Latest weeks. Reporting problems are separated from real spikes.</CardDescription></CardHeader>
          <CardContent className="space-y-2">
            {d.anomalies.length === 0 ? <p className="text-sm text-muted-foreground">Nothing unusual flagged.</p> : d.anomalies.filter((a, i, arr) => a.kind !== 'reporting_gap' || arr.findIndex((x) => x.kind === 'reporting_gap' && x.week_start === a.week_start) === i).slice(0, 8).map((a, i) => (
              <div key={i} className="flex gap-2 text-sm"><i className="mt-1.5 size-2.5 shrink-0 rounded-full" style={{ background: KIND_COLOR[a.kind] }} />
                <div><b>{KIND_LABEL[a.kind]}</b> <span className="text-xs text-muted-foreground">· {fmtDate(a.week_start)} · confidence {Math.round(a.confidence * 100)}%</span><div className="text-xs text-muted-foreground">{a.explanation}</div></div></div>))}
            {d.spatial.length > 0 && (<div className="border-t pt-2"><div className="mb-1 text-xs font-medium"><GitBranch className="mr-1 inline size-3.5" />Spatial signals</div>
              {d.spatial.slice(0, 5).map((s, i) => <div key={i} className="text-xs text-muted-foreground">{s.kind === 'spread' ? `Spread ${s.from} → ${s.to} (${String(s.detail.disease)}, pressure ${s.strength}, ${String(s.detail.eta)})` : s.kind === 'cluster' ? `Case cluster (${String(s.detail.disease)}): ${(s.detail.districts as string[]).join(', ')}` : `Hotspot: ${CATEGORY_LABEL[s.category as Category]}, score ${String((s.detail as { own_score: number }).own_score)}`}</div>)}</div>)}
          </CardContent>
        </Card>

        <Card>
          <CardHeader><CardTitle>Predicted demand vs capacity</CardTitle><CardDescription>Next week, from the case forecast · <Link to="/hospitals" className="underline">assumptions</Link></CardDescription></CardHeader>
          <CardContent className="space-y-3 text-sm">
            {!demand ? <p className="text-muted-foreground">No demand forecast.</p> : (<>
              <div className="grid grid-cols-3 gap-2 text-center">
                {[['Beds', demand.beds.projected_occupancy_pct, `${fmt(demand.beds.surge_needed)} surge beds vs ${fmt(demand.beds.free)} free`], ['ICU', demand.icu.projected_occupancy_pct, `${fmt(demand.icu.surge_needed, 1)} vs ${fmt(demand.icu.free)} free`], ['Extra nurses', null, `${demand.staff.extra_nurses_needed} needed · ${demand.staff.vacant_nurses} vacant`]].map(([l, p, sub]) => (
                  <div key={String(l)} className="rounded-md bg-muted/50 p-2"><div className="text-xs text-muted-foreground">{l}</div><div className="text-lg font-semibold tabular-nums">{p == null ? '' : `${fmt(p as number, 0)}%`}</div><div className="text-[11px] text-muted-foreground">{sub}</div></div>))}
              </div>
              <Table><TableHeader><TableRow><TableHead>Medicine</TableHead><TableHead className="text-right">Stock</TableHead><TableHead className="text-right">7-d surge need</TableHead><TableHead className="text-right">Days cover</TableHead><TableHead>Status</TableHead></TableRow></TableHeader>
                <TableBody>{demand.medicines.filter((m) => m.surge_units_7d > 0 || m.status !== 'ok').map((m) => (
                  <TableRow key={m.item}><TableCell>{m.name}</TableCell><TableCell className="text-right tabular-nums">{fmt(m.stock)}</TableCell><TableCell className="text-right tabular-nums">{fmt(m.surge_units_7d)}</TableCell>
                    <TableCell className="text-right tabular-nums">{m.projected_days_cover == null ? '∞' : fmt(m.projected_days_cover, 1)}</TableCell>
                    <TableCell className="text-xs">{m.status === 'shortfall' ? `Short ~${fmt(m.shortfall_units)}` : m.status === 'tight' ? 'Tight' : 'OK'}</TableCell></TableRow>))}</TableBody></Table>
            </>)}
          </CardContent>
        </Card>
      </div>

      <Card>
        <CardHeader><CardTitle>Hospitals in {d.district.name}</CardTitle></CardHeader>
        <CardContent className="overflow-x-auto">
          <Table><TableHeader><TableRow><TableHead>Facility</TableHead><TableHead>Type</TableHead><TableHead className="text-right">Bed occupancy</TableHead><TableHead>Readiness</TableHead></TableRow></TableHeader>
            <TableBody>{d.facilities.map((f) => (
              <TableRow key={f.id}><TableCell className="font-medium">{f.name}</TableCell><TableCell className="text-xs">{f.type_label}</TableCell><TableCell className="text-right tabular-nums">{fmt(f.bed_occupancy_pct, 0)}%</TableCell>
                <TableCell><div className="flex items-center gap-2"><b className="w-8 tabular-nums">{fmt(f.readiness, 0)}</b><BandBadge band={f.band} /></div></TableCell></TableRow>))}</TableBody></Table>
        </CardContent>
      </Card>
      <p className="flex gap-1.5 text-xs text-muted-foreground"><Info className="mt-0.5 size-3.5 shrink-0" />Case, hospital and facility data are simulated. Weather is live. Risk levels are decision support; officers decide.</p>
    </div>
  )
}
