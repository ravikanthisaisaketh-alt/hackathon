import { useQuery } from '@tanstack/react-query'
import { CloudRain, Search, Thermometer, TrendingDown, TrendingUp, X } from 'lucide-react'
import { useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { FreshnessBadge, ProvenanceBadge, RiskBadge } from '@/components/badges'
import { CommunityNote, ErrorNote, NativeSelect, PageHeader } from '@/components/bits'
import { DataAsOfNote, Details, EmptyState, Help } from '@/components/clarity'
import MapView, { legendFor, riskOf, type MapLayerKind, type RiskView } from '@/components/MapView'
import ScenarioBanner from '@/components/ScenarioBanner'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Skeleton } from '@/components/ui/skeleton'
import { api } from '@/lib/api'
import { CATEGORY_PLAIN, HELP, LEVEL_HELP, LEVEL_LABEL, STATUS_COLOR, STATUS_ORDER, type Status } from '@/lib/labels'
import type { Category, MapData, Overview, RiskOverview } from '@/lib/types'
import { BAND_COLOR, BAND_ORDER, DISEASE_LABEL, NO_DATA, SEQ, fmt, fmtDate, supplyName } from '@/lib/viz'

const LAYERS: Array<[MapLayerKind, string]> = [['risk', 'Disease risk'], ['cases', 'Reported cases'], ['readiness', 'Hospital readiness']]

export default function OverviewPage() {
  const ov = useQuery({ queryKey: ['overview'], queryFn: () => api.get<Overview>('/overview') })
  const map = useQuery({ queryKey: ['map'], queryFn: () => api.get<MapData>('/map/districts'), staleTime: 60_000 })
  const risk = useQuery({ queryKey: ['risk-overview'], queryFn: () => api.get<RiskOverview>('/risk/overview') })
  const [layer, setLayer] = useState<MapLayerKind>('risk')
  const [disease, setDisease] = useState('dengue')
  const [rv, setRv] = useState<RiskView>({ category: 'overall', horizon: 'now' })
  const [selected, setSelected] = useState<number | null>(null)
  const [statusFilter, setStatusFilter] = useState<Status | null>(null)
  const [search, setSearch] = useState('')
  const [showAll, setShowAll] = useState(false)

  const feats = useMemo(() => map.data?.features ?? [], [map.data])
  const sel = useMemo(() => feats.find((f) => f.properties.id === selected)?.properties ?? null, [feats, selected])
  const legend = useMemo(() => (map.data ? legendFor(map.data, disease) : null), [map.data, disease])
  const o = ov.data
  const rk = risk.data

  // One row per district for the chosen disease group and time frame
  const rows = useMemo(() => feats.map((f) => ({ p: f.properties, r: riskOf(f.properties, rv) })).filter((x) => x.r), [feats, rv])
  const counts = useMemo(() => {
    const c: Record<Status, number> = { Critical: 0, 'High Alert': 0, Watch: 0, Normal: 0, Insufficient: 0 }
    rows.forEach((x) => { c[x.r!.status]++ })
    return c
  }, [rows])
  const list = useMemo(() => {
    const t = search.trim().toLowerCase()
    const order = (s: Status) => STATUS_ORDER.indexOf(s)
    return rows.filter((x) => (!statusFilter || x.r!.status === statusFilter) && (!t || x.p.name.toLowerCase().includes(t)))
      .sort((a, b) => (a.r!.status === 'Insufficient' ? 1 : 0) - (b.r!.status === 'Insufficient' ? 1 : 0) || order(a.r!.status) - order(b.r!.status) || b.r!.score - a.r!.score)
  }, [rows, statusFilter, search])
  const selRisk = sel ? riskOf(sel, rv) : null
  const catName = rv.category === 'overall' ? 'any disease group' : CATEGORY_PLAIN[rv.category].short
  const stale = (o?.freshness ?? []).filter((f) => f.status !== 'fresh')

  return (
    <div className="space-y-5">
      <ScenarioBanner />
      <PageHeader title="State overview" sub={o?.latest_week ? <>Where is attention needed right now? Reports for the week of <b>{fmtDate(o.latest_week)}</b> · {o.state.districts} districts</> : 'Andhra Pradesh'}
        right={<div className="flex flex-wrap items-center gap-2"><DataAsOfNote d={rk?.data_as_of} />{stale.map((f) => <span key={f.key} title={f.detail}><FreshnessBadge status={f.status} label={`${f.label.split(' ')[0]} data ${f.status === 'missing' ? 'missing' : 'is out of date'}`} /></span>)}</div>} />
      {(ov.error || map.error || risk.error) && <ErrorNote error={ov.error ?? map.error ?? risk.error} />}

      {/* ---- 1. the answer in one glance: how many districts at each level, as filters ---- */}
      <section aria-labelledby="sum-h">
        <div className="mb-2 flex flex-wrap items-end justify-between gap-2">
          <div><h2 id="sum-h" className="text-base font-semibold">Districts by alert level</h2>
            <p className="text-xs text-muted-foreground">{rv.horizon === 'now' ? 'Today' : 'Expected over the next 7 days'} · {catName}. Select a level to filter the map and the list.</p></div>
          <div className="flex flex-wrap items-center gap-2">
            <label className="flex items-center gap-1.5 text-xs text-muted-foreground">Disease group
              <NativeSelect aria-label="Disease group" value={rv.category} onChange={(e) => setRv({ ...rv, category: e.target.value as RiskView['category'] })}>
                <option value="overall">All disease groups</option>{(Object.keys(CATEGORY_PLAIN) as Category[]).map((c) => <option key={c} value={c}>{CATEGORY_PLAIN[c].name}</option>)}</NativeSelect></label>
            <div role="group" aria-label="Time frame" className="inline-flex rounded-lg border p-0.5">
              {([['now', 'Now'], ['7d', 'Next 7 days']] as const).map(([k, label]) => (
                <button key={k} type="button" aria-pressed={rv.horizon === k} onClick={() => setRv({ ...rv, horizon: k })}
                  className={`rounded-md px-2.5 py-1 text-xs font-medium transition-colors ${rv.horizon === k ? 'bg-primary text-primary-foreground' : 'text-muted-foreground hover:bg-muted'}`}>{label}</button>))}
            </div>
          </div>
        </div>
        {!map.data ? <Skeleton className="h-20" /> : (
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-5">
            {STATUS_ORDER.map((s) => (
              <button key={s} type="button" aria-pressed={statusFilter === s} onClick={() => { setStatusFilter(statusFilter === s ? null : s); setShowAll(true) }} title={LEVEL_HELP[s]}
                className={`rounded-lg border border-l-4 p-3 text-left transition hover:-translate-y-px hover:shadow-sm focus-visible:ring-2 focus-visible:ring-ring ${statusFilter === s ? 'bg-accent shadow-sm' : 'bg-card'} ${counts[s] === 0 ? 'opacity-60' : ''}`} style={{ borderLeftColor: STATUS_COLOR[s] }}>
                <div className="text-2xl font-semibold tabular-nums">{counts[s]}</div>
                <div className="text-xs font-medium">{LEVEL_LABEL[s]}</div>
              </button>))}
          </div>)}
        {rk && rk.advisories.length > 0 && <p className="mt-2 text-xs text-muted-foreground">Weather-only advisories (hazardous weather but no rise in cases, so not counted as outbreak risk): {rk.advisories.join(', ')}.</p>}
      </section>

      {/* ---- 2. map + districts that need attention ---- */}
      <div className="grid items-start gap-4 lg:grid-cols-[minmax(0,1fr)_360px]">
        <Card>
          <CardHeader>
            <div className="flex flex-wrap items-center justify-between gap-2">
              <CardTitle>District map</CardTitle>
              <div className="flex flex-wrap items-center gap-2">
                <div role="group" aria-label="What the map shows" className="inline-flex rounded-lg border p-0.5">
                  {LAYERS.map(([k, label]) => (
                    <button key={k} type="button" aria-pressed={layer === k} onClick={() => setLayer(k)}
                      className={`rounded-md px-2.5 py-1 text-xs font-medium transition-colors ${layer === k ? 'bg-primary text-primary-foreground' : 'text-muted-foreground hover:bg-muted'}`}>{label}</button>))}
                </div>
                {layer === 'cases' && (
                  <NativeSelect aria-label="Disease" value={disease} onChange={(e) => setDisease(e.target.value)}>{Object.entries(DISEASE_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</NativeSelect>)}
              </div>
            </div>
            <CardDescription>
              {layer === 'risk' ? <>Colour and label show the alert level. <Help>{HELP.riskLevel}</Help></> : layer === 'cases' ? `${DISEASE_LABEL[disease]} — reported cases per 100,000 people, latest week` : 'How ready public hospitals are: beds, ICU, staff, medicines and equipment'}
            </CardDescription>
          </CardHeader>
          <CardContent>
            {map.data ? <MapView data={map.data} layer={layer} disease={disease} risk={rv} selectedId={selected} onSelect={(id) => { setSelected(id) }} statusFilter={statusFilter} /> : <Skeleton className="h-[480px] w-full md:h-[600px]" />}
            <div className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs">
              {layer === 'risk' && STATUS_ORDER.map((s) => <span key={s} className="inline-flex items-center gap-1.5"><i className="size-3 rounded-sm" style={{ background: STATUS_COLOR[s] }} />{LEVEL_LABEL[s]}</span>)}
              {layer === 'cases' && legend && (<>{SEQ.map((c, i) => <span key={c} className="inline-flex items-center gap-1.5"><i className="size-3 rounded-sm" style={{ background: c }} />{legend.labels[i]}</span>)}
                <span className="inline-flex items-center gap-1.5"><i className="size-3 rounded-sm border border-dashed border-foreground/40" style={{ background: NO_DATA }} />No report this week</span></>)}
              {layer === 'readiness' && BAND_ORDER.map((b) => <span key={b} className="inline-flex items-center gap-1.5"><i className="size-3 rounded-sm" style={{ background: BAND_COLOR[b] }} />{b}</span>)}
              <span className="ml-auto text-muted-foreground">Click a district to select it</span>
            </div>
          </CardContent>
        </Card>

        <div className="space-y-4">
          {sel && (
            <Card size="sm" className="animate-in fade-in-0 slide-in-from-right-2 duration-200">
              <CardHeader>
                <div className="flex items-start justify-between gap-2"><CardTitle>{sel.name}</CardTitle><Button variant="ghost" size="icon" aria-label="Clear selection" onClick={() => setSelected(null)}><X className="size-4" /></Button></div>
                <CardDescription>{sel.region} · about {fmt(sel.population / 1e6, 1)} million people</CardDescription>
              </CardHeader>
              <CardContent className="space-y-3 text-sm">
                <div className="space-y-1.5">
                  {(Object.keys(CATEGORY_PLAIN) as Category[]).map((c) => { const r = riskOf(sel, { category: c, horizon: rv.horizon }); return (
                    <div key={c} className="flex items-center justify-between gap-2"><span className="text-muted-foreground">{CATEGORY_PLAIN[c].short}</span>{r ? <RiskBadge level={r.level} dataStatus={r.dataStatus} /> : <span className="text-xs text-muted-foreground">No data</span>}</div>) })}
                </div>
                <div className="flex items-center justify-between border-t pt-2 text-xs"><span className="text-muted-foreground">Hospital beds in use</span><span className="tabular-nums">{sel.bed_occupancy_pct == null ? 'No data' : `${fmt(sel.bed_occupancy_pct, 0)}%`}</span></div>
                {selRisk?.status === 'Insufficient' && <p className="rounded-md border border-dashed p-2 text-xs">{LEVEL_HELP.Insufficient}</p>}
                <Link to={`/districts/${sel.id}`} className="inline-block text-sm font-medium text-primary underline-offset-2 hover:underline">Open district page →</Link>
              </CardContent>
            </Card>)}

          <Card size="sm">
            <CardHeader><CardTitle>{statusFilter ? `${LEVEL_LABEL[statusFilter]} districts` : 'Districts needing attention'}</CardTitle>
              <CardDescription>{list.length} of {rows.length} districts{statusFilter && <button type="button" className="ml-2 underline underline-offset-2" onClick={() => setStatusFilter(null)}>clear filter</button>}</CardDescription></CardHeader>
            <CardContent className="space-y-2">
              <label className="relative block"><span className="sr-only">Find a district</span><Search className="pointer-events-none absolute top-1/2 left-2 size-3.5 -translate-y-1/2 text-muted-foreground" aria-hidden />
                <input type="search" value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Find a district" className="h-8 w-full rounded-lg border border-input bg-background pr-2 pl-7 text-sm outline-none focus-visible:ring-3 focus-visible:ring-ring/50" /></label>
              {!map.data ? <Skeleton className="h-40" /> : list.length === 0 ? <EmptyState title="No districts match">Try another alert level or clear the search.</EmptyState> : (
                <ul className="space-y-0.5">
                  {(showAll || statusFilter || search ? list : list.filter((x) => x.r!.status !== 'Normal').slice(0, 8)).map((x) => (
                    <li key={x.p.id}>
                      <button type="button" onClick={() => setSelected(x.p.id)} className={`flex w-full items-center justify-between gap-2 rounded-md px-1.5 py-1 text-left text-sm transition-colors hover:bg-muted ${selected === x.p.id ? 'bg-muted' : ''}`}>
                        <span className="min-w-0"><span className="block truncate">{x.p.name}</span>{x.r!.category && x.r!.status !== 'Normal' && x.r!.status !== 'Insufficient' && <span className="block truncate text-[11px] text-muted-foreground">{CATEGORY_PLAIN[x.r!.category].short}</span>}</span>
                        <RiskBadge level={x.r!.level} dataStatus={x.r!.dataStatus} />
                      </button>
                    </li>))}
                </ul>)}
              {!statusFilter && !search && list.length > 0 && <button type="button" className="text-xs underline underline-offset-2" onClick={() => setShowAll(!showAll)}>{showAll ? 'Show only districts needing attention' : `Show all ${list.length} districts`}</button>}
            </CardContent>
          </Card>
        </div>
      </div>

      {/* ---- 3. active alerts ---- */}
      <section aria-labelledby="al-h">
        <div className="mb-2 flex items-end justify-between"><div><h2 id="al-h" className="text-base font-semibold">Active alerts</h2><p className="text-xs text-muted-foreground">Issued when cases are clearly rising and the checks agree. An officer decides what to do.</p></div>
          <Link to="/briefs" className="text-sm font-medium text-primary underline-offset-2 hover:underline">All alerts and action plans →</Link></div>
        {!rk ? <Skeleton className="h-28" /> : rk.alerts.length === 0 ? (
          <EmptyState title="No active alerts">{rk.run ? `All ${rk.ranking.length} districts are below High Alert.` : 'No analysis has been run yet.'}</EmptyState>
        ) : (
          <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
            {rk.alerts.slice(0, 4).map((a) => (
              <Card key={a.id} size="sm" className="border-l-4 transition-shadow hover:shadow-md" style={{ borderLeftColor: STATUS_COLOR[a.level] }}>
                <CardHeader>
                  <div className="flex items-start justify-between gap-2"><CardTitle className="text-sm">{a.district}</CardTitle><RiskBadge level={a.level} /></div>
                  <CardDescription>{CATEGORY_PLAIN[a.category].name}{a.status === 'under_review' ? ' · being double-checked' : ''}{a.escalated ? ' · escalated' : ''}</CardDescription>
                </CardHeader>
                <CardContent className="space-y-1.5 text-xs">
                  {a.top_factors[0] && <div className="line-clamp-2 text-muted-foreground">{a.top_factors[0]}</div>}
                  <CommunityNote c={a.community} compact />
                  <div className="flex gap-3 pt-1 font-medium"><Link className="text-primary underline-offset-2 hover:underline" to={`/districts/${a.district_id}`}>District page</Link><Link className="text-primary underline-offset-2 hover:underline" to="/briefs">Action plan</Link></div>
                </CardContent>
              </Card>))}
          </div>)}
      </section>

      {/* ---- 4. everything else, one click away ---- */}
      <section aria-labelledby="more-h" className="space-y-2">
        <h2 id="more-h" className="text-base font-semibold">More information</h2>
        <Details title="Reported cases this week">
          {!o ? <Skeleton className="h-24" /> : (<>
            <div className="grid grid-cols-2 gap-2 sm:grid-cols-5">
              {o.cases.map((c) => { const ch = c.wow_change_pct_like_for_like; const Icon = ch != null && ch < 0 ? TrendingDown : TrendingUp
                return (<div key={c.disease} className="rounded-lg border p-2"><div className="text-xs text-muted-foreground">{c.name}</div><div className="text-xl font-semibold tabular-nums">{fmt(c.cases_last_week)}</div>
                  <div className="text-[11px] text-muted-foreground">{ch == null ? 'No change figure' : <span className="inline-flex items-center gap-1"><Icon className="size-3" aria-hidden />{ch > 0 ? '+' : ''}{fmt(ch, 1)}% vs last week</span>} · {c.districts_reporting}/{o.state.districts} districts reported</div></div>) })}
            </div>
            {o.districts_not_reporting.length > 0 && <p className="mt-2 text-xs text-muted-foreground">Not yet reported: {o.districts_not_reporting.join(', ')}. These are treated as <b>missing</b>, not as zero cases.</p>}
          </>)}
        </Details>
        <Details title="Hospitals with the least capacity">
          {!o ? <Skeleton className="h-24" /> : (<div className="grid gap-2 sm:grid-cols-2">{o.readiness_watchlist.slice(0, 6).map((w) => (
            <Link key={w.district_id} to="/hospitals" className="flex items-center justify-between gap-2 rounded-lg border p-2 text-sm hover:bg-muted/50">
              <div className="min-w-0"><div className="truncate font-medium">{w.district}</div><div className="truncate text-xs text-muted-foreground">Beds {w.bed_occupancy_pct == null ? 'unknown' : `${fmt(w.bed_occupancy_pct, 0)}% in use`}{w.low_stock_items.length ? ` · low stock: ${w.low_stock_items.map(supplyName).join(', ')}` : ''}</div></div>
              <span className="shrink-0 rounded-full border px-2 py-0.5 text-xs" style={{ borderColor: `${BAND_COLOR[w.band]}88`, background: `${BAND_COLOR[w.band]}1f` }}>{w.band}</span></Link>))}</div>)}
        </Details>
        <Details title={<span className="inline-flex items-center gap-2">Weather, next 7 days <ProvenanceBadge p="live" /></span>}>
          <div className="grid grid-cols-2 gap-4 text-sm">
            <div><div className="mb-1 flex items-center gap-1 text-xs text-muted-foreground"><Thermometer className="size-3.5" aria-hidden />Hottest days (forecast)</div>
              {o?.weather_hot.slice(0, 4).map((w) => <div key={w.district_id} className="flex justify-between gap-2"><span className="truncate">{w.district}</span><b className="shrink-0 tabular-nums">{fmt(w.tmax_peak_c, 1)}°C</b></div>)}</div>
            <div><div className="mb-1 flex items-center gap-1 text-xs text-muted-foreground"><CloudRain className="size-3.5" aria-hidden />Most rain (forecast)</div>
              {o?.weather_wet.slice(0, 4).map((w) => <div key={w.district_id} className="flex justify-between gap-2"><span className="truncate">{w.district}</span><b className="shrink-0 tabular-nums">{fmt(w.rain_7d_mm, 0)} mm</b></div>)}</div>
          </div>
          <p className="mt-2 text-xs text-muted-foreground">These are forecasts, not observations. Weather is a contributing factor; it does not by itself raise an alert.</p>
        </Details>
      </section>
    </div>
  )
}
