import { useQuery } from '@tanstack/react-query'
import { CloudRain, Info, Thermometer, TrendingDown, TrendingUp } from 'lucide-react'
import { useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { BandBadge, FreshnessBadge, ProvenanceBadge, RiskBadge } from '@/components/badges'
import { ErrorNote, NativeSelect, PageHeader, Stat } from '@/components/bits'
import MapView, { caseRate, legendFor, riskOf, type MapLayerKind, type RiskView } from '@/components/MapView'
import ScenarioBanner from '@/components/ScenarioBanner'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Skeleton } from '@/components/ui/skeleton'
import { api } from '@/lib/api'
import type { MapData, Overview, RiskOverview } from '@/lib/types'
import { BAND_COLOR, BAND_ORDER, CATEGORY_LABEL, DISEASE_LABEL, LEVELS, LEVEL_COLOR, NO_DATA, SEQ, fmt, fmtDate, supplyName } from '@/lib/viz'

export default function OverviewPage() {
  const ov = useQuery({ queryKey: ['overview'], queryFn: () => api.get<Overview>('/overview') })
  const map = useQuery({ queryKey: ['map'], queryFn: () => api.get<MapData>('/map/districts'), staleTime: 60_000 })
  const risk = useQuery({ queryKey: ['risk-overview'], queryFn: () => api.get<RiskOverview>('/risk/overview') })
  const [layer, setLayer] = useState<MapLayerKind>('risk')
  const [disease, setDisease] = useState('dengue')
  const [rv, setRv] = useState<RiskView>({ category: 'overall', horizon: 'now' })
  const [selected, setSelected] = useState<number | null>(null)
  const sel = useMemo(() => map.data?.features.find((f) => f.properties.id === selected)?.properties ?? null, [map.data, selected])
  const legend = useMemo(() => (map.data ? legendFor(map.data, disease) : null), [map.data, disease])
  const o = ov.data
  const rk = risk.data
  const selRisk = sel ? riskOf(sel, rv) : null

  return (
    <div>
      <ScenarioBanner />
      <PageHeader title="State overview"
        sub={o?.latest_week ? <>Surveillance week of <b>{fmtDate(o.latest_week)}</b> · {o.state.districts} districts · pop. {fmt(o.state.population / 1e6, 1)} M (approx.)</> : 'Andhra Pradesh'}
        right={o && <div className="flex flex-wrap gap-1.5">{o.freshness.map((f) => <span key={f.key} title={`${f.label}: ${f.detail}`}><FreshnessBadge status={f.status} label={`${f.label.split(' ')[0]}: ${f.status}`} /></span>)}</div>} />
      {(ov.error || map.error || risk.error) && <ErrorNote error={ov.error ?? map.error ?? risk.error} />}

      {/* ---- top alert cards ---- */}
      <div className="mb-4">
        <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-sm font-medium">Top alerts</h2>
          {rk && <div className="flex flex-wrap items-center gap-3 text-xs text-muted-foreground">
            {LEVELS.slice().reverse().map((l) => <span key={l} className="inline-flex items-center gap-1"><i className="size-2.5 rounded-sm" style={{ background: LEVEL_COLOR[l] }} />{l}: <b className="text-foreground">{rk.counts[l]}</b>
              <span className="opacity-70">→ {rk.counts_7d[l]} in 7d</span></span>)}</div>}
        </div>
        {!rk ? <Skeleton className="h-28" /> : rk.alerts.length === 0 ? (
          <Card size="sm"><CardContent className="py-3 text-sm text-muted-foreground">No active alerts. {rk.run ? `All ${rk.ranking.length} districts are below High Alert.` : 'Run the pipeline to compute risk.'}</CardContent></Card>
        ) : (
          <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
            {rk.alerts.slice(0, 4).map((a) => (
              <Card key={a.id} size="sm" className="border-l-4" style={{ borderLeftColor: LEVEL_COLOR[a.level] }}>
                <CardHeader>
                  <div className="flex items-start justify-between gap-2"><CardTitle className="text-sm">{a.district}</CardTitle><RiskBadge level={a.level} /></div>
                  <CardDescription>{CATEGORY_LABEL[a.category]} · score {fmt(a.score, 0)} → {fmt(a.score_7d, 0)} in 7 d{a.status === 'under_review' ? ' · held for review' : ''}{a.escalated ? ' · ESCALATED' : ''}</CardDescription>
                </CardHeader>
                <CardContent className="space-y-1.5 text-xs">
                  {a.top_factors.map((f) => <div key={f} className="line-clamp-2 text-muted-foreground">• {f}</div>)}
                  <div className="flex gap-3 pt-1 font-medium">
                    <Link className="underline underline-offset-2" to={`/districts/${a.district_id}`}>District detail</Link>
                    <Link className="underline underline-offset-2" to="/briefs">Action brief</Link>
                  </div>
                </CardContent>
              </Card>))}
          </div>)}
        {rk && rk.advisories.length > 0 && <p className="mt-2 flex gap-1.5 text-xs text-muted-foreground"><Info className="mt-0.5 size-3.5 shrink-0" />Weather-only advisories (hazardous weather, no case growth — not counted as outbreak risk): {rk.advisories.join(', ')}.</p>}
      </div>

      <div className="grid items-start gap-4 lg:grid-cols-[minmax(0,1fr)_380px]">
        {/* ---- map ---- */}
        <Card>
          <CardHeader>
            <div className="flex flex-wrap items-center justify-between gap-2">
              <CardTitle>District map</CardTitle>
              <div className="flex flex-wrap items-center gap-2">
                <div role="group" aria-label="Map layer" className="inline-flex rounded-lg border p-0.5">
                  {([['risk', 'Risk'], ['cases', 'Cases'], ['readiness', 'Readiness']] as const).map(([k, label]) => (
                    <button key={k} type="button" aria-pressed={layer === k} onClick={() => setLayer(k)}
                      className={`rounded-md px-2.5 py-1 text-xs font-medium ${layer === k ? 'bg-primary text-primary-foreground' : 'text-muted-foreground hover:bg-muted'}`}>{label}</button>))}
                </div>
                {layer === 'risk' && (<>
                  <NativeSelect aria-label="Risk category" value={rv.category} onChange={(e) => setRv({ ...rv, category: e.target.value as RiskView['category'] })}>
                    <option value="overall">All categories</option><option value="vector_borne">Vector-borne</option><option value="waterborne">Water-borne</option><option value="heat">Heat</option></NativeSelect>
                  <div role="group" aria-label="Horizon" className="inline-flex rounded-lg border p-0.5">
                    {([['now', 'Now'], ['7d', 'Next 7 days']] as const).map(([k, label]) => (
                      <button key={k} type="button" aria-pressed={rv.horizon === k} onClick={() => setRv({ ...rv, horizon: k })}
                        className={`rounded-md px-2.5 py-1 text-xs font-medium ${rv.horizon === k ? 'bg-primary text-primary-foreground' : 'text-muted-foreground hover:bg-muted'}`}>{label}</button>))}
                  </div></>)}
                {layer === 'cases' && (
                  <NativeSelect aria-label="Disease" value={disease} onChange={(e) => setDisease(e.target.value)}>
                    {Object.entries(DISEASE_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</NativeSelect>)}
              </div>
            </div>
            <CardDescription>
              {layer === 'risk' ? `Risk level ${rv.horizon === 'now' ? 'now' : 'projected for the next 7 days'} — evidence-weighted: case growth counts most, weather is a factor, not proof`
                : layer === 'cases' ? `${DISEASE_LABEL[disease]} — reported cases per 100,000 population, latest week` : 'Bed-weighted readiness of public facilities (beds, ICU, staff, supplies, equipment)'}
            </CardDescription>
          </CardHeader>
          <CardContent>
            {map.data ? <MapView data={map.data} layer={layer} disease={disease} risk={rv} selectedId={selected} onSelect={setSelected} /> : <Skeleton className="h-[480px] w-full md:h-[640px]" />}
            <div className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs">
              {layer === 'risk' && LEVELS.map((l) => <span key={l} className="inline-flex items-center gap-1.5"><i className="size-3 rounded-sm" style={{ background: LEVEL_COLOR[l] }} />{l}</span>)}
              {layer === 'cases' && legend && (<>{SEQ.map((c, i) => <span key={c} className="inline-flex items-center gap-1.5"><i className="size-3 rounded-sm" style={{ background: c }} />{legend.labels[i]}</span>)}
                <span className="inline-flex items-center gap-1.5"><i className="size-3 rounded-sm border border-dashed border-foreground/40" style={{ background: NO_DATA }} />No report this week</span></>)}
              {layer === 'readiness' && BAND_ORDER.map((b) => <span key={b} className="inline-flex items-center gap-1.5"><i className="size-3 rounded-sm" style={{ background: BAND_COLOR[b] }} />{b}</span>)}
              <span className="ml-auto text-muted-foreground">Click a district for details</span>
            </div>
          </CardContent>
        </Card>

        {/* ---- side column ---- */}
        <div className="space-y-4">
          {sel && (
            <Card size="sm">
              <CardHeader><CardTitle>{sel.name}</CardTitle><CardDescription>{sel.region} · pop. {fmt(sel.population)} · {fmt(sel.density_per_km2)}/km²</CardDescription></CardHeader>
              <CardContent className="space-y-2 text-sm">
                <div className="flex items-center justify-between"><span className="text-muted-foreground">Risk ({rv.horizon === 'now' ? 'now' : '7 days'})</span><span className="flex items-center gap-2"><b className="tabular-nums">{fmt(selRisk?.score, 0)}</b><RiskBadge level={selRisk?.level} /></span></div>
                <div className="flex items-center justify-between"><span className="text-muted-foreground">Hospital readiness</span><span className="flex items-center gap-2"><b className="tabular-nums">{fmt(sel.readiness_score, 0)}</b><BandBadge band={sel.readiness_band} /></span></div>
                <div className="flex items-center justify-between"><span className="text-muted-foreground">Bed / ICU occupancy</span><span className="tabular-nums">{fmt(sel.bed_occupancy_pct, 0)}% / {fmt(sel.icu_occupancy_pct, 0)}%</span></div>
                <table className="w-full text-xs"><thead><tr className="text-left text-muted-foreground"><th className="py-1 font-normal">Latest week</th><th className="text-right font-normal">Cases</th><th className="text-right font-normal">per 100k</th></tr></thead>
                  <tbody>{Object.keys(DISEASE_LABEL).map((d) => { const r = caseRate(sel, d); return (
                    <tr key={d} className="border-t"><td className="py-1">{DISEASE_LABEL[d]}</td>
                      <td className="text-right tabular-nums">{sel.cases_last[d] == null ? <i className="text-muted-foreground">no report</i> : fmt(sel.cases_last[d])}</td>
                      <td className="text-right tabular-nums">{r == null ? '—' : fmt(r, 1)}</td></tr>) })}</tbody></table>
                <Link to={`/districts/${sel.id}`} className="inline-block text-sm font-medium underline underline-offset-2">Open district detail →</Link>
              </CardContent>
            </Card>)}

          <Card size="sm">
            <CardHeader><CardTitle>Highest risk</CardTitle><CardDescription>Ranked by level, then score (density only breaks exact ties)</CardDescription></CardHeader>
            <CardContent className="space-y-1.5">
              {!rk ? <Skeleton className="h-32" /> : rk.ranking.slice(0, 6).map((r, i) => (
                <Link key={r.district_id} to={`/districts/${r.district_id}`} className="flex items-center justify-between gap-2 rounded-md px-1 py-0.5 text-sm hover:bg-muted">
                  <span className="min-w-0 truncate"><span className="mr-2 text-xs text-muted-foreground tabular-nums">{i + 1}</span>{r.district}</span>
                  <span className="flex shrink-0 items-center gap-2"><b className="tabular-nums">{fmt(r.score, 0)}</b><RiskBadge level={r.level} /></span>
                </Link>))}
            </CardContent>
          </Card>

          <Card size="sm">
            <CardHeader><CardTitle>Cases, latest week</CardTitle><CardDescription>Reporting districts; change is like-for-like vs. previous week</CardDescription></CardHeader>
            <CardContent>
              {!o ? <Skeleton className="h-40" /> : (
                <div className="grid grid-cols-2 gap-2">
                  {o.cases.map((c) => {
                    const ch = c.wow_change_pct_like_for_like
                    const Icon = ch != null && ch < 0 ? TrendingDown : TrendingUp
                    return <Stat key={c.disease} label={c.name} value={fmt(c.cases_last_week)}
                      sub={ch == null ? `${c.districts_reporting}/${o.state.districts} districts` : <span className="inline-flex items-center gap-1"><Icon className="size-3" />{ch > 0 ? '+' : ''}{fmt(ch, 1)}% wk/wk · {c.districts_reporting}/{o.state.districts}</span>} />
                  })}
                </div>)}
              {o && o.districts_not_reporting.length > 0 && <p className="mt-2 flex gap-1.5 text-xs text-muted-foreground"><Info className="mt-0.5 size-3.5 shrink-0" />Not yet reported: {o.districts_not_reporting.join(', ')}. Treated as missing, not zero.</p>}
            </CardContent>
          </Card>

          <Card size="sm">
            <CardHeader><CardTitle>Lowest hospital readiness</CardTitle><CardDescription>Capacity watchlist · <Link to="/hospitals" className="underline underline-offset-2">all districts</Link></CardDescription></CardHeader>
            <CardContent className="space-y-2">
              {!o ? <Skeleton className="h-32" /> : o.readiness_watchlist.slice(0, 4).map((w) => (
                <div key={w.district_id} className="flex items-center justify-between gap-2 text-sm">
                  <div className="min-w-0"><div className="truncate font-medium">{w.district}</div><div className="truncate text-xs text-muted-foreground">Beds {fmt(w.bed_occupancy_pct, 0)}% full{w.low_stock_items.length ? ` · low: ${w.low_stock_items.map(supplyName).join(', ')}` : ''}</div></div>
                  <div className="flex shrink-0 items-center gap-2"><b className="tabular-nums">{fmt(w.score, 0)}</b><BandBadge band={w.band} /></div>
                </div>))}
            </CardContent>
          </Card>

          <Card size="sm">
            <CardHeader><CardTitle>Next 7 days — weather</CardTitle><CardDescription className="flex items-center gap-2">Open-Meteo forecast <ProvenanceBadge p="live" /></CardDescription></CardHeader>
            <CardContent className="grid grid-cols-2 gap-3 text-sm">
              <div className="min-w-0"><div className="mb-1 flex items-center gap-1 text-xs text-muted-foreground"><Thermometer className="size-3.5" />Hottest peak</div>
                {o?.weather_hot.slice(0, 3).map((w) => <div key={w.district_id} className="flex justify-between gap-2"><span className="min-w-0 truncate">{w.district}</span><b className="shrink-0 whitespace-nowrap tabular-nums">{fmt(w.tmax_peak_c, 1)}°C</b></div>)}</div>
              <div className="min-w-0"><div className="mb-1 flex items-center gap-1 text-xs text-muted-foreground"><CloudRain className="size-3.5" />Most rain</div>
                {o?.weather_wet.slice(0, 3).map((w) => <div key={w.district_id} className="flex justify-between gap-2"><span className="min-w-0 truncate" title={w.district}>{w.district}</span><b className="shrink-0 whitespace-nowrap tabular-nums">{fmt(w.rain_7d_mm, 0)} mm</b></div>)}</div>
            </CardContent>
          </Card>
        </div>
      </div>
    </div>
  )
}
