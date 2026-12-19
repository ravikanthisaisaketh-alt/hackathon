import { useQuery } from '@tanstack/react-query'
import { AlertTriangle, ArrowLeft, ChevronRight, CloudRain, GitBranch } from 'lucide-react'
import { useEffect, useMemo, useRef, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { Area, Bar, CartesianGrid, ComposedChart, Legend, Line, ReferenceDot, ResponsiveContainer, Tooltip as RTooltip, XAxis, YAxis } from 'recharts'
import { BandBadge, ProvenanceBadge, RiskBadge } from '@/components/badges'
import { CommunityNote, ErrorNote, Meter, NativeSelect, PageHeader, Stat } from '@/components/bits'
import { AssumptionNote, DataAsOfNote, Details, EmptyState, Help } from '@/components/clarity'
import ScenarioBanner from '@/components/ScenarioBanner'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Skeleton } from '@/components/ui/skeleton'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { api } from '@/lib/api'
import { CATEGORY_PLAIN, HELP, STATUS_COLOR, plainLevels, statusOf } from '@/lib/labels'
import type { CaseSeries, CatRisk, Category, CommunityContext, DemandExplanation, DistrictRisk, WeatherModel, WeatherSeries } from '@/lib/types'
import { DISEASE_LABEL, SERIES, fmt, fmtDate } from '@/lib/viz'

type DistrictRiskX = DistrictRisk & { community?: Record<string, CommunityContext | null>; demand: (DistrictRisk['demand'] & { explanation?: DemandExplanation; unresolved?: { reason: string; facility: { name: string }; kind: string; item_name?: string }[]; transfers?: { id: string; kind: string; quantity: number; unit: string; item_name: string | null; from: { name: string; district: string }; to: { name: string; district: string }; distance_km: number; reason: string; location_check?: string }[] }) | null }

const CATS: Category[] = ['vector_borne', 'waterborne', 'heat']
const DISEASES_OF: Record<Category, string[]> = { vector_borne: ['dengue', 'malaria', 'chikungunya'], waterborne: ['diarrheal'], heat: ['heat_illness'] }
const KIND_COLOR: Record<string, string> = { real_spike: '#dc3c3d', unconfirmed_spike: '#f18a59', backlog_artifact: '#6b7280', reporting_gap: '#9c9c9c', under_reported: '#6b7280', elevated: '#fbb315' }
const KIND_LABEL: Record<string, string> = { real_spike: 'Confirmed sudden rise', unconfirmed_spike: 'Sudden rise, not yet confirmed', backlog_artifact: 'Late reports arriving together', reporting_gap: 'No report received', under_reported: 'Report looks incomplete', elevated: 'Higher than usual' }
const short = (iso: string) => fmtDate(iso).replace(/ \d{4}$/, '')

function Bars({ label, v, hint }: { label: string; v: number; hint?: string }) {
  return <div className="flex items-center gap-2 text-xs" title={hint}><span className="w-28 text-muted-foreground">{label}</span><Meter value={v * 100} color="var(--seq-550)" /><b className="w-9 text-right tabular-nums">{v.toFixed(2)}</b></div>
}

/** Weather conditions that matter for one disease group: which ones are present, with the rule and value. */
function PatternList({ m }: { m: WeatherModel }) {
  const [all, setAll] = useState(false)
  const drivers = m.patterns.filter((p) => p.kind === 'driver')
  const inhib = m.patterns.filter((p) => p.kind === 'inhibitor' && p.strength > 0)
  const shown = all ? drivers : drivers.filter((p) => p.triggered)
  return (
    <div className="space-y-1.5 text-xs">
      <div className="flex items-center justify-between gap-2"><span className="font-medium">{m.triggered.length ? `${m.triggered.length} of ${drivers.length} weather conditions present` : 'No unfavourable weather condition present'}</span>
        <span className="text-muted-foreground">strength {m.index.toFixed(2)} (expected range {m.range[0].toFixed(2)}–{m.range[1].toFixed(2)})</span></div>
      <ul className="space-y-1">
        {shown.map((p) => (
          <li key={p.id} className="rounded-md border p-1.5" title={p.rule}>
            <div className="flex items-start justify-between gap-2"><span className="flex items-start gap-1.5"><i className={`mt-1 size-2.5 shrink-0 rounded-full ${p.triggered ? '' : 'border border-foreground/40'}`} style={p.triggered ? { background: '#f47230' } : undefined} /><b className="font-medium">{p.label}</b></span>
              <span className="shrink-0 tabular-nums"><b>{p.value}</b> {p.unit}</span></div>
            <div className="pl-4 text-[11px] text-muted-foreground">Rule: {p.rule} · {p.window}</div>
            <div className="pl-4"><Meter value={p.strength * 100} color={p.triggered ? '#f47230' : '#9c9c9c'} className="mt-0.5 h-1" /></div>
          </li>))}
        {inhib.map((p) => <li key={p.id} className="flex items-start justify-between gap-2 rounded-md border border-dashed p-1.5 text-muted-foreground" title={p.rule}><span>Reduces risk: {p.label}</span><span className="tabular-nums">{p.value} {p.unit} {p.note}</span></li>)}
      </ul>
      {drivers.length > shown.length && !all && <button type="button" className="underline underline-offset-2" onClick={() => setAll(true)}>Show the {drivers.length - shown.length} conditions not present</button>}
      {all && <button type="button" className="underline underline-offset-2" onClick={() => setAll(false)}>Hide</button>}
    </div>)
}

/** The three disease groups, each with its OWN status. They are never averaged or merged. */
function CategoryTiles({ d, open, onPick }: { d: DistrictRiskX; open: Category | null; onPick: (c: Category) => void }) {
  return (
    <div className="grid gap-3 md:grid-cols-3" role="group" aria-label="Disease groups">
      {CATS.map((c) => { const r = d.categories[c]; if (!r) return null
        const why = r.factors.find((f) => f.group === 'case_evidence')?.label
        const st = statusOf(r.level, r.data_status)
        return (
          <button key={c} type="button" onClick={() => onPick(c)} aria-expanded={open === c} aria-controls={`cat-${c}`}
            className={`rounded-xl border border-t-4 bg-card p-3 text-left transition hover:-translate-y-px hover:shadow-md focus-visible:ring-2 focus-visible:ring-ring ${open === c ? 'ring-2 ring-primary/40' : ''}`} style={{ borderTopColor: STATUS_COLOR[st!] }}>
            <div className="flex items-start justify-between gap-2"><div><div className="font-medium">{CATEGORY_PLAIN[c].name}</div><div className="text-xs text-muted-foreground">{CATEGORY_PLAIN[c].diseases}</div></div><RiskBadge level={r.level} dataStatus={r.data_status} /></div>
            <div className="mt-2 flex items-center gap-1.5 text-xs text-muted-foreground">Next 7 days: <RiskBadge level={r.level_7d} dataStatus={r.data_status} /></div>
            <div className="mt-2 line-clamp-2 text-xs text-muted-foreground">{r.data_status === 'insufficient' ? r.data_note : r.weather_advisory && r.level === 'Normal' ? 'Unfavourable weather, but no rise in cases yet.' : r.level === 'Normal' ? 'No unusual rise in reported cases.' : (why ?? 'No unusual activity in reported cases.')}</div>
            <div className="mt-2 inline-flex items-center gap-0.5 text-xs font-medium text-primary">{open === c ? 'Hide details' : 'View details'}<ChevronRight className={`size-3.5 transition-transform ${open === c ? 'rotate-90' : ''}`} aria-hidden /></div>
          </button>) })}
    </div>)
}

function CategoryDetail({ c, community }: { c: CatRisk; community?: CommunityContext | null }) {
  const proj = c.projection
  const why = c.factors.filter((f) => f.group === 'case_evidence').slice(0, 2)
  return (
    <div className="space-y-3">
      <div className="grid gap-3 md:grid-cols-2">
        <div className="space-y-1.5">
          <div className="text-sm font-medium">What is driving this</div>
          <ul className="list-disc space-y-1 pl-5 text-sm text-muted-foreground">
            {why.length ? why.map((f, i) => <li key={i}>{f.label}</li>) : <li>No unusual rise in reported cases.</li>}
            {c.weather_model && <li>Weather: {c.weather_model.headline}{c.weather < 0.1 ? '' : ''}</li>}
          </ul>
          {c.weather_advisory && <div className="flex gap-1.5 rounded-md border border-dashed p-2 text-xs"><CloudRain className="mt-0.5 size-3.5 shrink-0" aria-hidden /><span><b>Weather advisory only.</b> Unfavourable weather but no rise in cases, so this is not counted as outbreak risk.</span></div>}
          <CommunityNote c={community} />
        </div>
        <div className="space-y-1.5">
          <div className="text-sm font-medium">Expected next week <Help>{HELP.expectedRange}</Help></div>
          {proj ? (<>
            <div className="text-sm">About <b>{fmt(proj.cases_next)}</b> cases <span className="text-muted-foreground">(expected range {fmt(proj.cases_lo)}–{fmt(proj.cases_hi)})</span></div>
            <p className="text-xs text-muted-foreground">Estimate for the week of {fmtDate(proj.target_week)}, based on recent reported cases, the usual seasonal pattern and weather. It is a forecast, not an observation.</p></>)
            : <p className="text-sm text-muted-foreground">No forecast is available for this group.</p>}
          {c.data_status !== 'ok' && c.data_note && <p className="rounded-md border border-dashed p-2 text-xs">{c.data_status === 'insufficient' ? 'Insufficient data: ' : 'Limited data: '}{c.data_note}.</p>}
        </div>
      </div>
      <Details title={<span className="text-xs">View supporting numbers and weather detail</span>} className="bg-muted/20">
        <div className="space-y-3">
          <div className="space-y-1">
            <Bars label="Case evidence" v={c.evidence} hint="From reported counts: growth, level compared with normal, consecutive rises. Carries 70% of the result." />
            <Bars label="Weather effect" v={c.weather} hint="A contributing factor only: limited unless cases are also rising." />
            <div className="text-[11px] text-muted-foreground">Completeness of reports behind this assessment: {Math.round(c.data_confidence * 100)}% <Help>{HELP.dataConfidence}</Help></div>
            <div className="text-[11px] text-muted-foreground">Internal risk score: {fmt(c.score, 0)} now, {fmt(c.score_7d, 0)} next 7 days (0–100). Shown for reference; the alert level above is what matters.</div>
          </div>
          {c.weather_model && <div><div className="mb-1 text-xs font-medium">Weather conditions that matter for {CATEGORY_PLAIN[c.category].short.toLowerCase()} disease</div><PatternList m={c.weather_model} /></div>}
          <div><div className="mb-1 text-xs font-medium">How the level was reached</div>
            <ul className="space-y-1 text-xs">{c.factors.map((f, i) => <li key={i} className="flex items-start justify-between gap-2"><span className="text-muted-foreground">{plainLevels(f.label).replace('ML projection', 'Forecast')}</span><b className="shrink-0 tabular-nums">{f.points >= 0 ? '+' : ''}{f.points}</b></li>)}</ul></div>
          {c.spread.length > 0 && <div className="text-xs"><GitBranch className="mr-1 inline size-3.5" aria-hidden />Cases in neighbouring {c.spread.map((s) => `${s.from} (${s.km} km)`).join(', ')} may spread here.</div>}
        </div>
      </Details>
    </div>)
}

function CaseChart({ id, d, focus, onFocus }: { id: number; d: DistrictRiskX; focus: Category; onFocus: (c: Category) => void }) {
  const [weeks, setWeeks] = useState(26)
  const q = useQuery({ queryKey: ['cases', id], queryFn: () => api.get<CaseSeries>(`/districts/${id}/cases?weeks=52`) })
  const dis = DISEASES_OF[focus]
  const proj = d.categories[focus]?.projection
  const data = useMemo(() => {
    const by: Record<string, Record<string, number | null>> = {}
    for (const r of q.data?.series ?? []) { if (dis.includes(r.disease)) (by[r.week_start] ??= {})[r.disease] = r.cases }
    const rows = Object.entries(by).sort().map(([w, v]) => {
      const vals = dis.map((x) => v[x]); const total = vals.every((x) => x != null) ? vals.reduce((a, b) => (a as number) + (b as number), 0 as number) as number : null
      return { week: w, label: short(w), ...v, total } as Record<string, number | string | null | number[]>
    }).slice(-weeks)
    if (proj && rows.length) {            // expected next week: a dashed forecast point (with its range), clearly apart from reported numbers
      const last = rows[rows.length - 1]
      const nextWeek = new Date(String(last.week) + 'T00:00:00'); nextWeek.setDate(nextWeek.getDate() + 7)
      const lt = last.total as number | null
      if (lt != null) rows[rows.length - 1] = { ...last, forecast: lt }
      rows.push({ week: 'next', label: `${short(nextWeek.toISOString().slice(0, 10))} (expected)`, forecast: proj.cases_next, range: [proj.cases_lo, proj.cases_hi] })
    }
    return rows
  }, [q.data, dis, proj, weeks])
  const marks = d.anomalies.filter((a) => dis.includes(a.disease) && a.kind !== 'elevated' && a.observed != null && data.some((r) => r.week === a.week_start))
  return (
    <Card>
      <CardHeader>
        <div className="flex flex-wrap items-center justify-between gap-2"><CardTitle>Reported cases over time</CardTitle>
          <div className="flex gap-2">
            <NativeSelect aria-label="Disease group" value={focus} onChange={(e) => onFocus(e.target.value as Category)}>{CATS.map((c) => <option key={c} value={c}>{CATEGORY_PLAIN[c].name}</option>)}</NativeSelect>
            <NativeSelect aria-label="Time period" value={weeks} onChange={(e) => setWeeks(Number(e.target.value))}><option value={8}>Last 8 weeks</option><option value={26}>Last 6 months</option><option value={52}>Last year</option></NativeSelect>
          </div>
        </div>
        <CardDescription>Solid lines are reported cases. The dashed orange line is the forecast for next week, with its expected range shaded. A gap in a line means no report that week (not zero).</CardDescription>
      </CardHeader>
      <CardContent>
        {q.error ? <ErrorNote error={q.error} /> : !q.data ? <Skeleton className="h-64" /> : data.length === 0 ? <EmptyState title="No case reports">No weekly case reports are on file for this district.</EmptyState> : (
          <div className="h-64" role="img" aria-label={`Chart of weekly ${CATEGORY_PLAIN[focus].short} cases with a forecast for next week`}>
            <ResponsiveContainer width="100%" height="100%">
              <ComposedChart data={data} margin={{ top: 8, right: 12, left: -8, bottom: 0 }}>
                <CartesianGrid stroke="currentColor" strokeOpacity={0.1} vertical={false} />
                <XAxis dataKey="label" tick={{ fontSize: 11 }} tickLine={false} axisLine={false} interval={Math.max(0, Math.floor(data.length / 7))} />
                <YAxis tick={{ fontSize: 11 }} tickLine={false} axisLine={false} />
                <RTooltip />
                <Legend iconType="plainline" wrapperStyle={{ fontSize: 12 }} />
                {proj && <Area name="Expected range" dataKey="range" stroke="none" fill="#f47230" fillOpacity={0.2} isAnimationActive={false} />}
                {dis.map((x, i) => <Line key={x} name={DISEASE_LABEL[x]} dataKey={x} stroke={SERIES[i]} strokeWidth={2} dot={false} connectNulls={false} isAnimationActive={false} />)}
                {proj && <Line name="Forecast (all in group)" dataKey="forecast" stroke="#f47230" strokeWidth={2} strokeDasharray="5 4" dot={{ r: 4 }} connectNulls isAnimationActive={false} />}
                {marks.map((m, i) => <ReferenceDot key={i} x={short(m.week_start)} y={m.observed ?? 0} r={5} fill={KIND_COLOR[m.kind]} stroke="#fff" strokeWidth={2} />)}
              </ComposedChart>
            </ResponsiveContainer>
          </div>)}
        {marks.length > 0 && <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-xs">{[...new Set(marks.map((m) => m.kind))].map((k) => <span key={k} className="inline-flex items-center gap-1.5"><i className="size-2.5 rounded-full" style={{ background: KIND_COLOR[k] }} />{KIND_LABEL[k]}</span>)}</div>}
      </CardContent>
    </Card>)
}

function WeatherPanel({ id, d }: { id: number; d: DistrictRiskX }) {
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
    <div className="space-y-3">
      <p className="flex items-center gap-2 text-xs text-muted-foreground"><ProvenanceBadge p="live" />Solid = observed. Dashed and lighter = forecast, with the shaded band showing how far off a forecast can be.</p>
      {q.error ? <ErrorNote error={q.error} /> : !q.data ? <Skeleton className="h-60" /> : (
        <div className="h-60" role="img" aria-label="Daily rain and highest temperature, observed and forecast">
          <ResponsiveContainer width="100%" height="100%">
            <ComposedChart data={data} margin={{ top: 8, right: 8, left: -12, bottom: 0 }}>
              <CartesianGrid stroke="currentColor" strokeOpacity={0.1} vertical={false} />
              <XAxis dataKey="label" tick={{ fontSize: 10 }} tickLine={false} axisLine={false} interval={4} />
              <YAxis yAxisId="r" tick={{ fontSize: 10 }} tickLine={false} axisLine={false} unit=" mm" />
              <YAxis yAxisId="t" orientation="right" domain={['auto', 'auto']} tick={{ fontSize: 10 }} tickLine={false} axisLine={false} unit="°" />
              <RTooltip /><Legend wrapperStyle={{ fontSize: 11 }} />
              <Bar yAxisId="r" name="Rain (observed)" dataKey="rain_obs" fill="#257de0" radius={[2, 2, 0, 0]} isAnimationActive={false} />
              <Bar yAxisId="r" name="Rain (forecast)" dataKey="rain_fc" fill="#257de0" fillOpacity={0.4} radius={[2, 2, 0, 0]} isAnimationActive={false} />
              <Area yAxisId="t" name="Forecast range" dataKey="band" stroke="none" fill="#f47230" fillOpacity={0.18} legendType="none" isAnimationActive={false} />
              <Line yAxisId="t" name="Highest temperature (observed)" dataKey="tmax_obs" stroke="#f47230" strokeWidth={2} dot={false} isAnimationActive={false} />
              <Line yAxisId="t" name="Highest temperature (forecast)" dataKey="tmax_fc" stroke="#f47230" strokeWidth={2} strokeDasharray="4 3" dot={false} isAnimationActive={false} />
            </ComposedChart>
          </ResponsiveContainer>
        </div>)}
      {wa && (<div className="grid gap-2 text-xs sm:grid-cols-3">
        <div className="rounded-md bg-muted/50 p-2"><div className="text-muted-foreground">Rain, past 7 days / next 7 days</div><b>{fmt(wa.observed.rain_7d_mm)} / {fmt(wa.forecast.rain_7d_mm)} mm</b></div>
        <div className="rounded-md bg-muted/50 p-2"><div className="text-muted-foreground">Average weekly rain 2–5 weeks ago</div><b>{fmt(wa.observed.rain_lag_2_5w_weekly_mm)} mm</b></div>
        <div className="rounded-md bg-muted/50 p-2"><div className="text-muted-foreground">Days of 40 °C+ heat in a row (forecast)</div><b>{wa.forecast.heat_streak_days} (range {wa.forecast.heat_streak_range[0]}–{wa.forecast.heat_streak_range[1]})</b></div>
      </div>)}
    </div>)
}

export default function DistrictPage() {
  const { id } = useParams()
  const did = Number(id)
  const q = useQuery({ queryKey: ['district-risk', did], queryFn: () => api.get<DistrictRiskX>(`/risk/district/${did}`), enabled: Number.isFinite(did) })
  const d = q.data
  const [open, setOpen] = useState<Category | null>(null)
  const [focus, setFocus] = useState<Category>('vector_borne')
  const opened = useRef(false)
  useEffect(() => {      // open the highest-risk group first so the most important explanation is already visible
    if (d && !opened.current && d.overall) {
      opened.current = true
      const order = CATS.filter((c) => d.categories[c]).sort((a, b) => ['Normal', 'Watch', 'High Alert', 'Critical'].indexOf(d.categories[b].level) - ['Normal', 'Watch', 'High Alert', 'Critical'].indexOf(d.categories[a].level))
      if (order[0]) { setOpen(order[0]); setFocus(order[0]) }
    }
  }, [d])
  if (q.error) return <ErrorNote error={q.error} />
  if (!d) return <Skeleton className="h-96" />
  if (!d.overall) return <div><Link to="/" className="text-sm underline">← State overview</Link><EmptyState title="No analysis for this district yet">The analysis has not been run, so there is nothing to show.</EmptyState></div>
  const demand = d.demand
  const pick = (c: Category) => { setOpen(open === c ? null : c); setFocus(c); if (open !== c) setTimeout(() => document.getElementById(`cat-${c}`)?.scrollIntoView({ behavior: 'smooth', block: 'nearest' }), 50) }
  return (
    <div className="space-y-5">
      <ScenarioBanner />
      <Link to="/" className="inline-flex items-center gap-1 text-sm text-muted-foreground hover:underline"><ArrowLeft className="size-3.5" aria-hidden />State overview</Link>
      <PageHeader title={d.district.name} sub={<>{d.district.region} · about {fmt(d.district.population / 1e6, 1)} million people · <span title="Ranked by highest alert level, then severity">ranked #{d.rank} of 28 for attention</span></>} right={<DataAsOfNote d={d.data_as_of} />} />
      {d.alerts.length > 0 && <div className="flex flex-wrap gap-2">{d.alerts.map((a) => <Link key={a.id} to="/briefs" className="inline-flex items-center gap-1.5 rounded-md border px-2 py-1 text-xs hover:bg-muted"><AlertTriangle className="size-3.5" style={{ color: STATUS_COLOR[a.level] }} aria-hidden /><b>{CATEGORY_PLAIN[a.category].short}</b> alert — {a.status === 'under_review' ? 'being double-checked' : a.status.replace('_', ' ')}</Link>)}</div>}

      {/* ---- disease risk: one independent status per disease group ---- */}
      <section aria-labelledby="dr-h" className="space-y-3">
        <div><h2 id="dr-h" className="text-base font-semibold">Disease risk</h2><p className="text-xs text-muted-foreground">Each disease group has its own alert level. They are never combined or averaged. Select one for the reasons behind it.</p></div>
        <CategoryTiles d={d} open={open} onPick={pick} />
        {CATS.map((c) => open === c && d.categories[c] && (
          <div key={c} id={`cat-${c}`} className="animate-in fade-in-0 slide-in-from-top-1 rounded-xl border bg-card p-4 duration-200">
            <div className="mb-3 flex items-center gap-2"><h3 className="font-medium">{CATEGORY_PLAIN[c].name}</h3><RiskBadge level={d.categories[c].level} dataStatus={d.categories[c].data_status} /></div>
            <CategoryDetail c={d.categories[c]} community={d.community?.[c]} />
          </div>))}
      </section>

      <CaseChart id={did} d={d} focus={focus} onFocus={setFocus} />

      {/* ---- district indicators: capacity and demand, separate from disease risk ---- */}
      <section aria-labelledby="hc-h" className="space-y-3">
        <div><h2 id="hc-h" className="text-base font-semibold">Hospital capacity and expected demand</h2><p className="text-xs text-muted-foreground">District-level, not tied to one disease. Capacity is reported; demand is an estimate.</p></div>
        {!demand ? <EmptyState title="No demand estimate">No hospital demand estimate has been produced for this district.</EmptyState> : (<>
          <div className="grid grid-cols-2 gap-2 md:grid-cols-4">
            <Stat label="Beds in use now" value={demand.beds.total ? `${fmt(100 * demand.beds.occupied / demand.beds.total, 0)}%` : 'No data'} sub={`${fmt(demand.beds.occupied)} of ${fmt(demand.beds.total)} (reported)`} />
            <Stat label="Beds in use next week" value={demand.beds.projected_occupancy_pct == null ? 'No data' : `${fmt(demand.beds.projected_occupancy_pct, 0)}%`} sub="estimate" />
            <Stat label="Extra beds needed" value={fmt(demand.beds.surge_needed, 0)} sub={`${fmt(demand.beds.free)} free now`} />
            <Stat label="Extra nurses needed" value={fmt(demand.staff.extra_nurses_needed)} sub={`${fmt(demand.staff.vacant_nurses)} posts vacant`} />
          </div>
          {demand.explanation ? <AssumptionNote x={demand.explanation} /> : <p className="text-xs text-muted-foreground">Assumptions: see <Link to="/hospitals" className="underline">Hospital capacity</Link>.</p>}
          <Details title="Medicines expected to run short">
            {demand.medicines.filter((m) => m.surge_units_7d > 0 || m.status !== 'ok').length === 0 ? <p className="text-sm text-muted-foreground">No medicine is expected to run short.</p> : (
              <Table><TableHeader><TableRow><TableHead>Medicine</TableHead><TableHead className="text-right">In stock</TableHead><TableHead className="text-right">Extra needed (7 days)</TableHead><TableHead className="text-right">Days of stock</TableHead><TableHead>Status</TableHead></TableRow></TableHeader>
                <TableBody>{demand.medicines.filter((m) => m.surge_units_7d > 0 || m.status !== 'ok').map((m) => (
                  <TableRow key={m.item}><TableCell>{m.name}</TableCell><TableCell className="text-right tabular-nums">{fmt(m.stock)}</TableCell><TableCell className="text-right tabular-nums">{fmt(m.surge_units_7d)}</TableCell>
                    <TableCell className="text-right tabular-nums">{m.projected_days_cover == null ? 'No use' : fmt(m.projected_days_cover, 1)}</TableCell>
                    <TableCell className="text-xs">{m.status === 'shortfall' ? `Short by about ${fmt(m.shortfall_units)}` : m.status === 'tight' ? 'Running low' : 'OK'}</TableCell></TableRow>))}</TableBody></Table>)}
          </Details>
          <Details title={`Suggested resource moves${demand.transfers?.length ? ` (${demand.transfers.length})` : ''}`}>
            {demand.transfers && demand.transfers.length > 0 ? (
              <ul className="space-y-2 text-sm">{demand.transfers.slice(0, 6).map((t) => (
                <li key={t.id} className="rounded-md border p-2"><div className="font-medium">{t.item_name ?? (t.kind === 'icu' ? 'ICU patients' : 'Patients (beds)')}: {fmt(t.quantity)} {t.unit}</div>
                  <div className="text-xs">{t.from.name} <span className="text-muted-foreground">({t.from.district})</span> → {t.to.name} <span className="text-muted-foreground">({t.to.district}) · {t.distance_km} km</span></div>
                  <div className="text-xs text-muted-foreground">{t.reason}</div>{t.location_check && <div className="text-[11px] text-muted-foreground">Location check: {t.location_check}.</div>}</li>))}</ul>
            ) : <EmptyState title="No suitable transfer is currently available">Transfers are only suggested between hospitals in the same or an adjacent district, and only when a nearby hospital has spare capacity.</EmptyState>}
            {demand.unresolved && demand.unresolved.length > 0 && <div className="mt-2 space-y-1 text-xs"><div className="font-medium">Pressure that no nearby hospital can absorb</div>{demand.unresolved.slice(0, 4).map((u, i) => <div key={i} className="text-muted-foreground"><b className="text-foreground">{u.facility.name}</b>: {u.reason}</div>)}</div>}
          </Details>
        </>)}
        <Details title={`Hospitals in ${d.district.name} (${d.facilities.length})`}>
          {d.facilities.length === 0 ? <p className="text-sm text-muted-foreground">No hospitals are on file for this district.</p> : (
            <div className="overflow-x-auto"><Table><TableHeader><TableRow><TableHead>Hospital</TableHead><TableHead>Type</TableHead><TableHead className="text-right">Beds in use</TableHead><TableHead>Readiness</TableHead></TableRow></TableHeader>
              <TableBody>{d.facilities.map((f) => (<TableRow key={f.id}><TableCell className="font-medium"><Link to={`/hospitals?facility=${f.id}`} className="hover:underline">{f.name}</Link></TableCell><TableCell className="text-xs">{f.type_label}</TableCell>
                <TableCell className="text-right tabular-nums">{f.bed_occupancy_pct == null ? 'No data' : `${fmt(f.bed_occupancy_pct, 0)}%`}</TableCell><TableCell><BandBadge band={f.band} /></TableCell></TableRow>))}</TableBody></Table></div>)}
        </Details>
      </section>

      <section aria-labelledby="more-h" className="space-y-2">
        <h2 id="more-h" className="text-base font-semibold">More information</h2>
        <Details title="Weather: observed and forecast"><WeatherPanel id={did} d={d} /></Details>
        <Details title={`Unusual activity and reporting problems${d.anomalies.length ? ` (${d.anomalies.filter((a) => a.kind !== 'elevated').length || d.anomalies.length})` : ''}`}>
          {d.anomalies.length === 0 ? <p className="text-sm text-muted-foreground">Nothing unusual was found in the latest reports.</p> : (
            <div className="space-y-2">
              <p className="text-xs text-muted-foreground">{HELP.unusual} Reporting problems are separated from real rises in cases. <Help>A sudden rise caused by late or missing reports is not counted as an outbreak.</Help></p>
              {d.anomalies.filter((a, i, arr) => a.kind !== 'reporting_gap' || arr.findIndex((x) => x.kind === 'reporting_gap' && x.week_start === a.week_start) === i).slice(0, 8).map((a, i) => (
                <div key={i} className="flex gap-2 text-sm"><i className="mt-1.5 size-2.5 shrink-0 rounded-full" style={{ background: KIND_COLOR[a.kind] }} />
                  <div><b>{KIND_LABEL[a.kind]}</b> <span className="text-xs text-muted-foreground">· week of {fmtDate(a.week_start)}</span><div className="text-xs text-muted-foreground">{a.explanation}</div>
                    {a.z != null && <div className="text-[11px] text-muted-foreground">Statistical comparison with normal: {a.z.toFixed(1)} standard deviations above usual · how sure the system is: {Math.round(a.confidence * 100)}%</div>}</div></div>))}
              {d.spatial.length > 0 && <div className="border-t pt-2"><div className="mb-1 text-xs font-medium"><GitBranch className="mr-1 inline size-3.5" aria-hidden />Links with neighbouring districts</div>
                {d.spatial.slice(0, 5).map((s, i) => <div key={i} className="text-xs text-muted-foreground">{s.kind === 'spread' ? `${s.from} → ${s.to}: cases may spread (${String(s.detail.disease)}, ${String(s.detail.eta)})` : s.kind === 'cluster' ? `Cases rising together (${String(s.detail.disease)}): ${(s.detail.districts as string[]).join(', ')}` : `High-risk area: ${CATEGORY_PLAIN[s.category as Category].short}`}</div>)}</div>}
            </div>)}
        </Details>
      </section>
      <p className="text-xs text-muted-foreground">Case, hospital and facility data are simulated. Weather is live. Alert levels are decision support; officers decide.</p>
    </div>
  )
}
