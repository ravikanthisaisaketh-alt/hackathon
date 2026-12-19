import { useQuery } from '@tanstack/react-query'
import { AlertTriangle, CheckCircle2, ChevronDown, ChevronUp, ShieldAlert } from 'lucide-react'
import { useEffect, useMemo, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip as RTooltip, XAxis, YAxis } from 'recharts'
import { BandBadge, FreshnessBadge, ProvenanceBadge } from '@/components/badges'
import { ErrorNote, Meter, NativeSelect, PageHeader, Stat } from '@/components/bits'
import { DataAsOfNote, Details, EmptyState } from '@/components/clarity'
import ResourceForecast from '@/components/ResourceForecast'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Skeleton } from '@/components/ui/skeleton'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { api } from '@/lib/api'
import type { Band, Facility, FacilityDetail, HospitalSummary } from '@/lib/types'
import { BAND_COLOR, BAND_ORDER, fmt, fmtDate, supplyName } from '@/lib/viz'

const ageLabel = (st: string, d: number | null) => (d == null ? 'No data' : st === 'stale' ? `Outdated: ${d} days old` : st === 'aging' ? `${d} days old` : d === 0 ? 'Updated today' : `${d} days old`)
const COMP_LABEL = { beds: 'Beds', icu: 'ICU', staff: 'Staffing', supplies: 'Supplies', equipment: 'Equipment' } as const
const barColor = (v: number | null) => (v == null ? '#9c9c9c' : v >= 75 ? BAND_COLOR.Ready : v >= 50 ? BAND_COLOR.Strained : BAND_COLOR.Overstretched)

type SortKey = 'district' | 'readiness_score' | 'bed_occupancy_pct' | 'icu_occupancy_pct'

function DistrictTable({ s, onPick, picked }: { s: HospitalSummary; onPick: (id: number | null) => void; picked: number | null }) {
  const [key, setKey] = useState<SortKey>('readiness_score')
  const [asc, setAsc] = useState(true)
  const rows = useMemo(() => [...s.districts].sort((a, b) => {
    const x = a[key] ?? (asc ? 1e9 : -1e9), y = b[key] ?? (asc ? 1e9 : -1e9)
    return (typeof x === 'string' ? x.localeCompare(y as string) : (x as number) - (y as number)) * (asc ? 1 : -1)
  }), [s, key, asc])
  const head = (k: SortKey, label: string, right = false) => (
    <TableHead className={right ? 'text-right' : ''} aria-sort={key === k ? (asc ? 'ascending' : 'descending') : 'none'}>
      <button type="button" className="inline-flex items-center gap-1 font-medium hover:underline" onClick={() => { if (key === k) setAsc(!asc); else { setKey(k); setAsc(k === 'readiness_score' || k === 'district') } }}>
        {label}{key === k && (asc ? <ChevronUp className="size-3" /> : <ChevronDown className="size-3" />)}
      </button>
    </TableHead>)
  return (
    <Table>
      <TableHeader><TableRow>{head('district', 'District')}<TableHead className="text-right">Facilities</TableHead>{head('bed_occupancy_pct', 'Bed occupancy')}{head('icu_occupancy_pct', 'ICU', true)}{head('readiness_score', 'Readiness')}<TableHead>Low stock (district-wide)</TableHead></TableRow></TableHeader>
      <TableBody>
        {rows.map((r) => (
          <TableRow key={r.district_id} data-state={picked === r.district_id ? 'selected' : undefined} className="cursor-pointer" onClick={() => onPick(picked === r.district_id ? null : r.district_id)}>
            <TableCell className="font-medium">{r.district}</TableCell>
            <TableCell className="text-right tabular-nums">{r.facilities}</TableCell>
            <TableCell className="min-w-36"><div className="flex items-center gap-2"><span className="w-10 text-right text-xs tabular-nums">{fmt(r.bed_occupancy_pct, 0)}%</span><Meter value={r.bed_occupancy_pct} color="var(--seq-550)" /></div></TableCell>
            <TableCell className="text-right tabular-nums">{fmt(r.icu_occupancy_pct, 0)}%</TableCell>
            <TableCell><div className="flex items-center gap-2"><b className="w-8 tabular-nums">{fmt(r.readiness_score, 0)}</b><BandBadge band={r.readiness_band} />
              {r.bands.Overstretched > 0 && <span className="text-xs text-muted-foreground" title="Facilities in the Overstretched band">({r.bands.Overstretched} facility overstretched)</span>}</div></TableCell>
            <TableCell className="text-xs">{r.low_stock_items.length ? r.low_stock_items.map(supplyName).join(', ') : <span className="text-muted-foreground">—</span>}</TableCell>
          </TableRow>))}
      </TableBody>
    </Table>
  )
}

function FacilityDialog({ id, onClose }: { id: number | null; onClose: () => void }) {
  const q = useQuery({ queryKey: ['facility', id], queryFn: () => api.get<FacilityDetail>(`/hospitals/${id}`), enabled: id != null })
  const f = q.data
  return (
    <Dialog open={id != null} onOpenChange={(o) => { if (!o) onClose() }}>
      <DialogContent className="max-h-[88vh] overflow-y-auto sm:max-w-3xl">
        <DialogHeader>
          <DialogTitle>{f?.name ?? 'Facility'}</DialogTitle>
          <DialogDescription>{f ? `${f.type_label} · ${f.district} · ${f.code} · data as of ${fmtDate(f.as_of)}` : 'Loading…'}</DialogDescription>
        </DialogHeader>
        {q.error && <ErrorNote error={q.error} />}
        {!f ? <Skeleton className="h-64" /> : (
          <div className="space-y-5">
            <div className="flex flex-wrap items-center gap-3">
              <div className="text-3xl font-semibold tabular-nums">{fmt(f.readiness.score, 0)}</div><BandBadge band={f.readiness.band} />
              <FreshnessBadge status={f.freshness} label={ageLabel(f.freshness, f.data_age_days)} />
              {f.is_simulated && <ProvenanceBadge p="simulated" />}
            </div>
            {f.readiness.flags.length > 0 && (
              <ul className="space-y-1 rounded-lg border bg-muted/40 p-3 text-sm">
                {f.readiness.flags.map((x) => <li key={x} className="flex gap-2"><AlertTriangle className="mt-0.5 size-4 shrink-0" style={{ color: BAND_COLOR.Strained }} />{x}</li>)}
              </ul>)}
            <div>
              <h3 className="mb-2 text-sm font-medium">Readiness components</h3>
              <div className="grid gap-x-6 gap-y-2 sm:grid-cols-2">
                {(Object.keys(COMP_LABEL) as (keyof typeof COMP_LABEL)[]).map((k) => (
                  <div key={k} className="flex items-center gap-2 text-sm"><span className="w-20 text-muted-foreground">{COMP_LABEL[k]}</span>
                    <Meter value={f.readiness.components[k]} color={barColor(f.readiness.components[k])} /><b className="w-9 text-right tabular-nums">{f.readiness.components[k] == null ? 'n/a' : fmt(f.readiness.components[k], 0)}</b></div>))}
              </div>
            </div>
            <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
              <Stat label="General beds" value={f.beds ? `${f.beds.occupied}/${f.beds.total}` : '—'} sub={f.beds ? `${fmt(f.beds.occupancy_pct, 0)}% occupied` : undefined} />
              <Stat label="ICU beds" value={f.icu ? `${f.icu.occupied}/${f.icu.total}` : '—'} sub={f.icu ? `${fmt(f.icu.occupancy_pct, 0)}% occupied` : 'none reported'} />
              <Stat label="Ventilators" value={f.ventilators ? `${f.ventilators.in_use}/${f.ventilators.total}` : '—'} sub="in use / total" />
              <Stat label="Doctors present" value={f.status_detail ? `${f.status_detail.doctors_present}/${f.status_detail.doctors_sanctioned}` : '—'} sub={f.status_detail ? `Nurses ${f.status_detail.nurses_present}/${f.status_detail.nurses_sanctioned}` : undefined} />
            </div>
            <div>
              <h3 className="mb-2 text-sm font-medium">Medicines & supplies</h3>
              <Table>
                <TableHeader><TableRow><TableHead>Item</TableHead><TableHead className="text-right">Stock</TableHead><TableHead className="text-right">Daily use</TableHead><TableHead className="text-right">Days of cover</TableHead><TableHead>Status</TableHead></TableRow></TableHeader>
                <TableBody>{f.supplies.map((s) => (
                  <TableRow key={s.item_code}><TableCell>{s.item}</TableCell><TableCell className="text-right tabular-nums">{fmt(s.stock_units)}</TableCell><TableCell className="text-right tabular-nums">{fmt(s.avg_daily_use, 1)}</TableCell>
                    <TableCell className="text-right tabular-nums">{s.days_cover == null ? '∞' : fmt(s.days_cover, 1)}</TableCell>
                    <TableCell>{s.status === 'ok' ? <span className="inline-flex items-center gap-1 text-xs"><CheckCircle2 className="size-3.5" style={{ color: BAND_COLOR.Ready }} />OK</span>
                      : s.status === 'low' ? <span className="inline-flex items-center gap-1 text-xs"><AlertTriangle className="size-3.5" style={{ color: BAND_COLOR.Strained }} />Low</span>
                        : <span className="inline-flex items-center gap-1 text-xs font-medium"><ShieldAlert className="size-3.5" style={{ color: BAND_COLOR.Overstretched }} />Critical</span>}</TableCell></TableRow>))}</TableBody>
              </Table>
            </div>
            <div>
              <h3 className="mb-2 text-sm font-medium">Occupancy, last {f.history.length} weeks</h3>
              <div className="h-52" role="img" aria-label="Line chart of bed and ICU occupancy over recent weeks">
                <ResponsiveContainer width="100%" height="100%">
                  <LineChart data={f.history.map((h) => ({ ...h, label: fmtDate(h.as_of).replace(/ \d{4}$/, '') }))} margin={{ top: 8, right: 12, left: -16, bottom: 0 }}>
                    <CartesianGrid stroke="currentColor" strokeOpacity={0.1} vertical={false} />
                    <XAxis dataKey="label" tick={{ fontSize: 11 }} tickLine={false} axisLine={false} />
                    <YAxis domain={[0, 100]} unit="%" tick={{ fontSize: 11 }} tickLine={false} axisLine={false} />
                    <RTooltip formatter={(v) => (v == null ? '—' : `${v}%`)} />
                    <Legend iconType="plainline" wrapperStyle={{ fontSize: 12 }} />
                    <Line name="General beds" dataKey="bed_occupancy_pct" stroke="#257de0" strokeWidth={2} dot={{ r: 4 }} connectNulls />
                    <Line name="ICU" dataKey="icu_occupancy_pct" stroke="#f47230" strokeWidth={2} dot={{ r: 4 }} connectNulls />
                  </LineChart>
                </ResponsiveContainer>
              </div>
            </div>
          </div>)}
      </DialogContent>
    </Dialog>
  )
}

export default function HospitalsPage() {
  const sum = useQuery({ queryKey: ['hosp-summary'], queryFn: () => api.get<HospitalSummary>('/hospitals/summary') })
  const fac = useQuery({ queryKey: ['hosp-list'], queryFn: () => api.get<Facility[]>('/hospitals') })
  const risk = useQuery({ queryKey: ['risk-overview'], queryFn: () => api.get<{ data_as_of?: import('@/lib/types').DataAsOf }>('/risk/overview') })
  const [params, setParams] = useSearchParams()
  const [district, setDistrict] = useState<number | null>(null)
  const [type, setType] = useState('')
  const [band, setBand] = useState<Band | ''>('')
  const [text, setText] = useState('')
  const [open, setOpen] = useState<number | null>(() => (params.get('facility') ? Number(params.get('facility')) : null))
  useEffect(() => { const f = params.get('facility'); if (f) setOpen(Number(f)) }, [params])
  const close = () => { setOpen(null); if (params.get('facility')) { params.delete('facility'); setParams(params, { replace: true }) } }

  const list = useMemo(() => {
    const t = text.trim().toLowerCase()
    return (fac.data ?? []).filter((f) => (!district || f.district_id === district) && (!type || f.type === type) && (!band || f.readiness.band === band) && (!t || f.name.toLowerCase().includes(t) || f.district.toLowerCase().includes(t)))
      .sort((a, b) => (a.readiness.score ?? 999) - (b.readiness.score ?? 999))
  }, [fac.data, district, type, band, text])
  const s = sum.data?.state
  const worry = s ? s.bands.Strained + s.bands.Overstretched : null

  return (
    <div className="space-y-5">
      <PageHeader title="Hospital capacity" sub="Are public hospitals ready for what is coming? Beds, ICU, staff, medicines and equipment." right={<div className="flex items-center gap-2"><DataAsOfNote d={risk.data?.data_as_of} /><ProvenanceBadge p="simulated" /></div>} />
      {(sum.error || fac.error) && <ErrorNote error={sum.error ?? fac.error} />}
      <div className="grid grid-cols-2 gap-2 md:grid-cols-4">
        <Stat label="Hospitals" value={s ? fmt(s.facilities) : '—'} />
        <Stat label="Beds in use" value={s ? `${fmt(s.bed_occupancy_pct, 0)}%` : '—'} sub={s ? `${fmt(s.beds_occupied)} of ${fmt(s.beds_total)} beds` : undefined} />
        <Stat label="ICU beds in use" value={s ? `${fmt(s.icu_occupancy_pct, 0)}%` : '—'} sub={s ? `${fmt(s.icu_occupied)} of ${fmt(s.icu_total)}` : undefined} />
        <Stat label="Hospitals under strain" value={worry == null ? '—' : worry} sub={s ? `${s.bands.Overstretched} overstretched · ${s.bands.Strained} strained` : undefined} />
      </div>

      <ResourceForecast />

      <Card>
        <CardHeader>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <CardTitle>Find a hospital <span className="text-sm font-normal text-muted-foreground">({list.length})</span></CardTitle>
            <div className="flex flex-wrap gap-2">
              <input type="search" aria-label="Search hospitals" placeholder="Search by name or district" value={text} onChange={(e) => setText(e.target.value)} className="h-8 w-52 rounded-lg border border-input bg-background px-2 text-sm outline-none focus-visible:ring-3 focus-visible:ring-ring/50" />
              <NativeSelect aria-label="District" value={district ?? ''} onChange={(e) => setDistrict(e.target.value ? Number(e.target.value) : null)}>
                <option value="">All districts</option>{sum.data?.districts.map((d) => <option key={d.district_id} value={d.district_id}>{d.district}</option>)}</NativeSelect>
              <NativeSelect aria-label="Hospital type" value={type} onChange={(e) => setType(e.target.value)}>
                <option value="">All types</option><option value="TH">Teaching hospital</option><option value="DH">District hospital</option><option value="AH">Area hospital</option><option value="CHC">Community health centre</option></NativeSelect>
              <NativeSelect aria-label="Readiness" value={band} onChange={(e) => setBand(e.target.value as Band | '')}>
                <option value="">Any readiness</option>{BAND_ORDER.map((b) => <option key={b} value={b}>{b}</option>)}</NativeSelect>
            </div>
          </div>
        </CardHeader>
        <CardContent className="overflow-x-auto">
          {!fac.data ? <Skeleton className="h-64" /> : list.length === 0 ? <EmptyState title="No hospitals match">Try removing a filter or checking the spelling.</EmptyState> : (
            <Table>
              <TableHeader><TableRow><TableHead>Hospital</TableHead><TableHead>District</TableHead><TableHead className="text-right">Beds in use</TableHead><TableHead className="text-right">ICU in use</TableHead><TableHead>Readiness</TableHead><TableHead>Main issue</TableHead><TableHead>Data</TableHead></TableRow></TableHeader>
              <TableBody>
                {list.slice(0, 100).map((f) => (
                  <TableRow key={f.id} className="cursor-pointer transition-colors" tabIndex={0} onClick={() => setOpen(f.id)} onKeyDown={(e) => { if (e.key === 'Enter') setOpen(f.id) }} aria-label={`Open details for ${f.name}`}>
                    <TableCell><div className="font-medium">{f.name}</div><div className="text-xs text-muted-foreground">{f.type_label}</div></TableCell>
                    <TableCell>{f.district}</TableCell>
                    <TableCell className="text-right tabular-nums">{f.beds ? `${fmt(f.beds.occupancy_pct, 0)}%` : 'No data'}<div className="text-xs text-muted-foreground">of {f.beds?.total ?? '—'}</div></TableCell>
                    <TableCell className="text-right tabular-nums">{f.icu?.occupancy_pct != null ? `${fmt(f.icu.occupancy_pct, 0)}%` : f.icu ? 'Not reported' : 'No ICU'}</TableCell>
                    <TableCell><BandBadge band={f.readiness.band} /></TableCell>
                    <TableCell className="max-w-72 truncate text-xs text-muted-foreground" title={f.readiness.flags.join(' · ')}>{f.readiness.flags[0] ?? '—'}{f.readiness.flags.length > 1 ? ` (+${f.readiness.flags.length - 1} more)` : ''}</TableCell>
                    <TableCell><FreshnessBadge status={f.freshness} label={ageLabel(f.freshness, f.data_age_days)} /></TableCell>
                  </TableRow>))}
              </TableBody>
            </Table>)}
          {list.length > 100 && <p className="mt-2 text-xs text-muted-foreground">Showing the 100 hospitals with the lowest readiness of {list.length}. Narrow the list with the search or filters.</p>}
        </CardContent>
      </Card>

      <Details title="Compare districts">
        <p className="mb-2 text-xs text-muted-foreground">The district figure is weighted by bed numbers. The “overstretched” count shows a failing hospital that an average can hide. Click a row to filter the hospital list above.</p>
        <div className="overflow-x-auto">{sum.data ? <DistrictTable s={sum.data} picked={district} onPick={setDistrict} /> : <Skeleton className="h-64" />}</div>
        {sum.data && <Details className="mt-3" title={<span className="text-xs">How readiness is calculated</span>}><ul className="list-disc space-y-1 pl-5 text-xs">{sum.data.assumptions.map((a) => <li key={a}>{a}</li>)}</ul></Details>}
      </Details>
      <FacilityDialog id={open} onClose={close} />
    </div>
  )
}
