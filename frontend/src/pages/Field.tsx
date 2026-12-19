import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { CheckCircle2, CloudOff, Cloud, Clock, RefreshCw, TriangleAlert, Trash2, Pencil } from 'lucide-react'
import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from 'react'
import { ErrorNote, NativeSelect, PageHeader, Stat } from '@/components/bits'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Skeleton } from '@/components/ui/skeleton'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { api } from '@/lib/api'
import { useAuth } from '@/lib/auth'
import { deleteSurvey, getMeta, listSurveys, newSurvey, putSurvey, reviseSurvey, setMeta, syncPending, type Kind, type LocalSurvey } from '@/lib/offline'
import { cn } from '@/lib/utils'
import { fmt, fmtDate, fmtDateTime } from '@/lib/viz'

type Area = { id: number; code: string; name: string; district_id: number; district: string; kinds: Kind[]; cadence_days: number }
type AreasResp = { areas: Area[]; kinds: Record<Kind, { label: string; checked: string; flagged: string }>; max_age_days: number }
type CovArea = { area_id: number; code: string; name: string; district: string; district_id: number; status: string; last_visit: string | null; days_since_visit: number | null; missing_kinds: string[]; expected_kinds: string[]
  last_sync: string | null; avg_report_delay_days: number | null; avg_hours_on_device: number | null; conflicts: number; flagged_share_pct: number | null; cadence_days: number }
type CovDistrict = { district_id: number; district: string; areas: number; on_time: number; incomplete: number; overdue: number; very_overdue: number; never: number; pct_current: number; avg_report_delay_days: number | null; conflicts: number; behind: string[] }
type Coverage = { as_of: string; districts: CovDistrict[]; areas: CovArea[]; open_conflicts: number; totals: Record<string, number>; note: string }
type ServerSurvey = { id: number; area: string; area_code: string; kind: Kind; visit_date: string; checked: number; flagged: number; by: string | null; status: string; received_at: string; conflict_with: number[] }

const todayISO = () => { const d = new Date(); d.setMinutes(d.getMinutes() - d.getTimezoneOffset()); return d.toISOString().slice(0, 10) }
const STATE: Record<string, { label: string; cls: string }> = {
  pending: { label: 'Waiting to sync', cls: 'border-amber-500/50 bg-amber-500/10' }, synced: { label: 'Synced', cls: 'border-emerald-600/40 bg-emerald-600/10' },
  conflict: { label: 'Conflict — supervisor will review', cls: 'border-red-500/50 bg-red-500/10' }, rejected: { label: 'Not accepted', cls: 'border-red-500/50 bg-red-500/10' },
}
const COV: Record<string, { label: string; color: string }> = {
  on_time: { label: 'Up to date', color: '#0aac23' }, incomplete: { label: 'Incomplete', color: '#fbb315' }, overdue: { label: 'Overdue', color: '#f18a59' }, very_overdue: { label: 'Long overdue', color: '#dc3c3d' }, never: { label: 'Never reported', color: '#8a8a93' },
}

function useOnline() {
  const [on, setOn] = useState(() => navigator.onLine)
  useEffect(() => { const u = () => setOn(true), d = () => setOn(false); window.addEventListener('online', u); window.addEventListener('offline', d); return () => { window.removeEventListener('online', u); window.removeEventListener('offline', d) } }, [])
  return on
}

function Entry({ areas, kinds, userId, editing, onSaved, onCancel }: { areas: Area[]; kinds: AreasResp['kinds']; userId: number; editing: LocalSurvey | null; onSaved: (s: LocalSurvey) => void; onCancel: () => void }) {
  const [areaId, setAreaId] = useState(String(editing?.area_id ?? areas[0]?.id ?? ''))
  const [kind, setKind] = useState<Kind>(editing?.kind ?? 'larval')
  const [date, setDate] = useState(editing?.visit_date ?? todayISO())
  const [checked, setChecked] = useState(editing ? String(editing.checked) : '')
  const [flagged, setFlagged] = useState(editing ? String(editing.flagged) : '')
  const [hh, setHh] = useState(editing?.households != null ? String(editing.households) : '')
  const [notes, setNotes] = useState(editing?.notes ?? '')
  const [err, setErr] = useState<string | null>(null)
  useEffect(() => { if (!areaId && areas[0]) setAreaId(String(areas[0].id)) }, [areas, areaId])
  const k = kinds[kind]
  const submit = async (e: FormEvent) => {
    e.preventDefault(); setErr(null)
    const c = Number(checked), f = Number(flagged)
    if (!areaId) return setErr('Choose the area you inspected.')
    if (checked === '' || !Number.isInteger(c) || c < 0) return setErr(`Enter how many: “${k.checked}”.`)
    if (flagged === '' || !Number.isInteger(f) || f < 0) return setErr(`Enter how many: “${k.flagged}” (0 if none).`)
    if (f > c) return setErr(`“${k.flagged}” cannot be more than “${k.checked}”.`)
    if (date > todayISO()) return setErr('The visit date cannot be in the future.')
    const base = { area_id: Number(areaId), kind, visit_date: date, checked: c, flagged: f, households: hh === '' ? null : Number(hh), notes: notes.trim() || null }
    const saved = editing ? await reviseSurvey(editing, base) : await (async () => { const s = newSurvey(userId, base); await putSurvey(s); return s })()
    onSaved(saved)
    if (!editing) { setChecked(''); setFlagged(''); setHh(''); setNotes('') }
  }
  return (
    <form onSubmit={submit} className="space-y-4" noValidate>
      <div className="grid gap-3 sm:grid-cols-2">
        <label className="space-y-1 text-sm"><span className="text-xs text-muted-foreground">Area inspected</span>
          <NativeSelect className="h-10 w-full" value={areaId} onChange={(e) => setAreaId(e.target.value)} aria-label="Area">{areas.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}</NativeSelect></label>
        <label className="space-y-1 text-sm"><span className="text-xs text-muted-foreground">Visit date</span><Input type="date" className="h-10" max={todayISO()} value={date} onChange={(e) => setDate(e.target.value)} aria-label="Visit date" /></label>
      </div>
      <fieldset className="space-y-1"><legend className="text-xs text-muted-foreground">Type of inspection</legend>
        <div className="flex flex-wrap gap-2">{(Object.keys(kinds) as Kind[]).map((x) => (
          <label key={x} className={cn('flex cursor-pointer items-center gap-2 rounded-lg border px-3 py-2 text-sm has-[:focus-visible]:ring-3 has-[:focus-visible]:ring-ring/50', kind === x && 'border-primary bg-primary/5')}>
            <input type="radio" name="kind" checked={kind === x} onChange={() => setKind(x)} />{kinds[x].label}</label>))}</div></fieldset>
      <div className="grid gap-3 sm:grid-cols-3">
        <label className="space-y-1 text-sm"><span className="text-xs text-muted-foreground">{k.checked}</span><Input inputMode="numeric" className="h-10" value={checked} onChange={(e) => setChecked(e.target.value.replace(/\D/g, ''))} aria-label={k.checked} /></label>
        <label className="space-y-1 text-sm"><span className="text-xs text-muted-foreground">{k.flagged}</span><Input inputMode="numeric" className="h-10" value={flagged} onChange={(e) => setFlagged(e.target.value.replace(/\D/g, ''))} aria-label={k.flagged} /></label>
        <label className="space-y-1 text-sm"><span className="text-xs text-muted-foreground">Households visited (optional)</span><Input inputMode="numeric" className="h-10" value={hh} onChange={(e) => setHh(e.target.value.replace(/\D/g, ''))} aria-label="Households visited" /></label>
      </div>
      <label className="block space-y-1 text-sm"><span className="text-xs text-muted-foreground">Note (optional) — no names, phone numbers or health details</span><Input value={notes} maxLength={200} onChange={(e) => setNotes(e.target.value)} aria-label="Note" /></label>
      {err && <div role="alert" className="rounded-lg border border-destructive/40 bg-destructive/10 p-2 text-sm">{err}</div>}
      <div className="flex gap-2"><Button type="submit" size="lg">{editing ? 'Save changes' : 'Save inspection'}</Button>{editing && <Button type="button" size="lg" variant="ghost" onClick={onCancel}>Cancel</Button>}</div>
      <p className="text-xs text-muted-foreground">Saved on this device first. It is sent to the server as soon as there is a connection.</p>
    </form>)
}

function Device({ rows, areas, kinds, onEdit, onChange }: { rows: LocalSurvey[]; areas: Map<number, Area>; kinds: AreasResp['kinds']; onEdit: (s: LocalSurvey) => void; onChange: () => void }) {
  if (!rows.length) return <p className="py-6 text-center text-sm text-muted-foreground">Nothing saved on this device yet.</p>
  // Cards, not a table: this page is used on phones.
  return (
    <ul className="space-y-2">{rows.map((s) => (
      <li key={s.client_id} data-testid="local-row" className="rounded-lg border p-3 text-sm">
        <div className="flex items-start justify-between gap-2">
          <div><div className="font-medium">{kinds[s.kind]?.label ?? s.kind}{s.revision > 1 ? <span className="ml-1 text-xs font-normal text-muted-foreground">· edit {s.revision - 1}</span> : null}</div>
            <div className="text-xs text-muted-foreground">{areas.get(s.area_id)?.name ?? `Area ${s.area_id}`} · {fmtDate(s.visit_date)}</div></div>
          <div className="flex shrink-0 gap-1">
            <Button size="icon" variant="ghost" aria-label="Edit inspection" onClick={() => onEdit(s)}><Pencil className="size-4" /></Button>
            {s.state !== 'synced' && <Button size="icon" variant="ghost" aria-label="Delete from this device" onClick={async () => { if (confirm('Delete this inspection from this device? It has not been accepted by the server.')) { await deleteSurvey(s.client_id); onChange() } }}><Trash2 className="size-4" /></Button>}
          </div>
        </div>
        <div className="mt-1 text-xs tabular-nums">{kinds[s.kind]?.checked ?? 'Checked'}: <b>{s.checked}</b> · {kinds[s.kind]?.flagged ?? 'Flagged'}: <b>{s.flagged}</b></div>
        <div className="mt-2"><span className={cn('inline-flex rounded-full border px-2 py-0.5 text-xs', STATE[s.state].cls)}>{STATE[s.state].label}</span>{s.message && <div className="mt-1 text-xs text-muted-foreground">{s.message}</div>}</div>
      </li>))}</ul>)
}

function CoverageView({ online }: { online: boolean }) {
  const { can } = useAuth()
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['field-coverage'], queryFn: async () => { const c = await api.get<Coverage>('/field/coverage'); void setMeta('coverage', c); return c }, enabled: online, refetchInterval: 60000 })
  const [cached, setCached] = useState<{ value: Coverage; at: string } | null>(null)
  useEffect(() => { void getMeta<Coverage>('coverage').then(setCached) }, [q.data])
  const conflicts = useQuery({ queryKey: ['field-conflicts'], queryFn: () => api.get<ServerSurvey[]>('/field/surveys?status=conflict'), enabled: online && can('dmho', 'admin') })
  const resolve = useMutation({ mutationFn: (id: number) => api.post(`/field/surveys/${id}/resolve`), onSuccess: () => { qc.invalidateQueries({ queryKey: ['field-conflicts'] }); qc.invalidateQueries({ queryKey: ['field-coverage'] }) } })
  const data = q.data ?? cached?.value
  const [district, setDistrict] = useState<number | null>(null)
  if (q.error && !data) return <ErrorNote error={q.error} />
  if (!data) return online ? <Skeleton className="h-64" /> : <p className="py-6 text-center text-sm text-muted-foreground">Coverage needs a connection the first time.</p>
  const rows = data.areas.filter((a) => (district ? a.district_id === district : true) && (can('dmho', 'admin') && !district ? a.status !== 'on_time' : true))
  const behind = rows.sort((a, b) => (b.days_since_visit ?? 999) - (a.days_since_visit ?? 999))
  return (
    <div className="space-y-4">
      {!q.data && cached && <div role="status" className="rounded-lg border border-dashed p-2 text-xs"><CloudOff className="mr-1 inline size-3.5" />Offline — showing the picture as of {fmtDateTime(cached.at)}.</div>}
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-5">{Object.entries(COV).map(([k, v]) => <Stat key={k} label={v.label} value={data.totals[k] ?? 0} className="border-l-4" />)}</div>
      <p className="text-xs text-muted-foreground">{data.note} A cycle is {data.areas[0]?.cadence_days ?? 7} days; an area is “incomplete” when one expected inspection type is missing this cycle.</p>
      {can('dmho', 'admin') && (<div className="overflow-x-auto"><Table>
        <TableHeader><TableRow><TableHead>District</TableHead><TableHead className="text-right">Areas</TableHead><TableHead className="text-right">Up to date</TableHead><TableHead className="text-right">Behind</TableHead><TableHead className="text-right">Avg delay to report</TableHead><TableHead>Behind areas</TableHead></TableRow></TableHeader>
        <TableBody>{data.districts.slice(0, 28).map((d) => (
          <TableRow key={d.district_id} data-state={district === d.district_id ? 'selected' : undefined} className="cursor-pointer" onClick={() => setDistrict(district === d.district_id ? null : d.district_id)}>
            <TableCell className="font-medium">{d.district}</TableCell><TableCell className="text-right tabular-nums">{d.areas}</TableCell><TableCell className="text-right tabular-nums">{d.pct_current}%</TableCell>
            <TableCell className="text-right tabular-nums">{d.overdue + d.very_overdue + d.never + d.incomplete}</TableCell><TableCell className="text-right tabular-nums">{d.avg_report_delay_days != null ? `${d.avg_report_delay_days} d` : '—'}</TableCell>
            <TableCell className="max-w-72 truncate text-xs text-muted-foreground" title={d.behind.join(', ')}>{d.behind.join(', ') || '—'}</TableCell></TableRow>))}</TableBody></Table></div>)}
      <div className="overflow-x-auto"><Table>
        <TableHeader><TableRow><TableHead>Area</TableHead><TableHead>Status</TableHead><TableHead>Last visit</TableHead><TableHead>Missing this cycle</TableHead><TableHead className="text-right">Time on device</TableHead><TableHead className="text-right">Positive share</TableHead></TableRow></TableHeader>
        <TableBody>{behind.slice(0, 60).map((a) => (
          <TableRow key={a.area_id}><TableCell><div className="font-medium">{a.name}</div><div className="text-xs text-muted-foreground">{a.code}</div></TableCell>
            <TableCell><span className="inline-flex items-center gap-1.5 text-xs"><span className="size-2.5 rounded-full" style={{ background: COV[a.status].color }} />{COV[a.status].label}</span></TableCell>
            <TableCell className="text-xs">{a.last_visit ? `${fmtDate(a.last_visit)} (${a.days_since_visit} d ago)` : 'Never'}</TableCell><TableCell className="text-xs">{a.missing_kinds.join(', ') || '—'}</TableCell>
            <TableCell className="text-right text-xs tabular-nums">{a.avg_hours_on_device != null ? `${fmt(a.avg_hours_on_device, 0)} h` : '—'}</TableCell><TableCell className="text-right text-xs tabular-nums">{a.flagged_share_pct != null ? `${a.flagged_share_pct}%` : '—'}</TableCell></TableRow>))}
          {behind.length === 0 && <TableRow><TableCell colSpan={6} className="py-6 text-center text-sm text-muted-foreground">Every area in view is up to date.</TableCell></TableRow>}</TableBody></Table></div>
      {can('dmho', 'admin') && (conflicts.data?.length ?? 0) > 0 && (
        <Card><CardHeader><CardTitle className="flex items-center gap-2"><TriangleAlert className="size-4" aria-hidden />Conflicting submissions ({conflicts.data!.length})</CardTitle>
          <CardDescription>Two different counts arrived for the same area, inspection and day. Keep the correct one; the other is set aside, not deleted.</CardDescription></CardHeader>
          <CardContent><Table><TableHeader><TableRow><TableHead>Area</TableHead><TableHead>Visit</TableHead><TableHead>Inspection</TableHead><TableHead className="text-right">Checked / flagged</TableHead><TableHead>Entered by</TableHead><TableHead /></TableRow></TableHeader>
            <TableBody>{conflicts.data!.map((s) => (
              <TableRow key={s.id}><TableCell>{s.area}</TableCell><TableCell>{fmtDate(s.visit_date)}</TableCell><TableCell className="text-xs">{s.kind}</TableCell><TableCell className="text-right tabular-nums">{s.checked} / {s.flagged}</TableCell><TableCell className="text-xs">{s.by}<div className="text-muted-foreground">{fmtDateTime(s.received_at)}</div></TableCell>
                <TableCell><Button size="sm" variant="outline" disabled={resolve.isPending} onClick={() => resolve.mutate(s.id)}>Keep this one</Button></TableCell></TableRow>))}</TableBody></Table>
            {resolve.error && <div role="alert" className="mt-2 text-sm text-destructive">{(resolve.error as Error).message}</div>}</CardContent></Card>)}
    </div>)
}

export default function Field() {
  const { user } = useAuth()
  const online = useOnline()
  const [tab, setTab] = useState<'enter' | 'device' | 'coverage'>('enter')
  const [rows, setRows] = useState<LocalSurvey[]>([])
  const [editing, setEditing] = useState<LocalSurvey | null>(null)
  const [msg, setMsg] = useState<string | null>(null)
  const [syncing, setSyncing] = useState(false)
  const [lastSync, setLastSync] = useState<string | null>(null)
  const busy = useRef(false)
  const userId = user!.id

  const refresh = useCallback(async () => setRows(await listSurveys(userId)), [userId])
  const areasQ = useQuery({ queryKey: ['field-areas', userId], enabled: online, queryFn: async () => { const r = await api.get<AreasResp>('/field/areas'); await setMeta(`areas-${userId}`, r); return r } })
  const [cachedAreas, setCachedAreas] = useState<AreasResp | null>(null)
  useEffect(() => { void getMeta<AreasResp>(`areas-${userId}`).then((m) => setCachedAreas(m?.value ?? null)) }, [userId, areasQ.data])
  const meta = areasQ.data ?? cachedAreas
  const areaMap = useMemo(() => new Map((meta?.areas ?? []).map((a) => [a.id, a])), [meta])

  const doSync = useCallback(async (manual = false) => {
    if (busy.current) return
    busy.current = true; setSyncing(true)
    try {
      const o = await syncPending(userId)
      await refresh()
      if (o.sent) { setLastSync(new Date().toISOString()); setMsg(`${o.synced} synced${o.conflicts ? `, ${o.conflicts} in conflict` : ''}${o.rejected ? `, ${o.rejected} not accepted` : ''}.`) }
      else if (manual) setMsg(o.offline ? 'No connection — your inspections are safe on this device.' : o.authExpired ? 'Your sign-in expired. Sign in again to sync; nothing was lost.' : 'Nothing waiting to sync.')
    } finally { busy.current = false; setSyncing(false) }
  }, [userId, refresh])

  useEffect(() => { void refresh() }, [refresh])
  useEffect(() => { if (online) void doSync() }, [online, doSync])
  const pending = rows.filter((r) => r.state === 'pending').length
  useEffect(() => { if (!online || !pending) return; const t = setInterval(() => void doSync(), 30000); return () => clearInterval(t) }, [online, pending, doSync])

  const counts = { pending, conflict: rows.filter((r) => r.state === 'conflict').length, rejected: rows.filter((r) => r.state === 'rejected').length, synced: rows.filter((r) => r.state === 'synced').length }
  const tabBtn = (t: typeof tab, label: string, badge?: number) => <Button key={t} role="tab" aria-selected={tab === t} size="sm" variant={tab === t ? 'default' : 'outline'} onClick={() => setTab(t)}>{label}{badge ? <span className="ml-1.5 rounded-full bg-background/30 px-1.5 text-xs">{badge}</span> : null}</Button>

  return (
    <div className="space-y-4">
      <PageHeader title="Field surveillance" sub="Enter inspections in the field — they are saved on your phone first and sync automatically when there is a connection."
        right={<span data-testid="net-status" className={cn('inline-flex items-center gap-1.5 rounded-full border px-3 py-1 text-xs font-medium', online ? 'border-emerald-600/40 bg-emerald-600/10' : 'border-amber-500/50 bg-amber-500/10')}>
          {online ? <Cloud className="size-3.5" aria-hidden /> : <CloudOff className="size-3.5" aria-hidden />}{online ? 'Online' : 'Offline — saving on this device'}</span>} />

      <div className="flex flex-wrap items-center gap-2" aria-live="polite">
        <div className="flex flex-wrap gap-1" role="tablist" aria-label="Field surveillance">{tabBtn('enter', 'Enter inspection')}{tabBtn('device', 'On this device', pending + counts.conflict + counts.rejected)}{tabBtn('coverage', 'Who has reported')}</div>
        <Button size="sm" variant="outline" disabled={syncing} onClick={() => void doSync(true)}><RefreshCw data-icon="inline-start" className={syncing ? 'animate-spin' : ''} />{syncing ? 'Syncing…' : 'Sync now'}</Button>
        {pending > 0 && <span className="inline-flex items-center gap-1 text-xs text-amber-700 dark:text-amber-400"><Clock className="size-3.5" aria-hidden />{pending} waiting to sync</span>}
        {pending === 0 && rows.length > 0 && counts.conflict + counts.rejected === 0 && <span className="inline-flex items-center gap-1 text-xs text-emerald-700 dark:text-emerald-400"><CheckCircle2 className="size-3.5" aria-hidden />All synced{lastSync ? ` · ${fmtDateTime(lastSync)}` : ''}</span>}
        {msg && <span role="status" className="text-xs text-muted-foreground">{msg}</span>}
      </div>

      {tab === 'enter' && (
        <Card><CardHeader><CardTitle>{editing ? 'Edit inspection' : 'New inspection'}</CardTitle><CardDescription>Counts only — no household names or patient details.</CardDescription></CardHeader>
          <CardContent>{!meta ? (areasQ.error ? <ErrorNote error={areasQ.error} /> : <Skeleton className="h-48" />) : meta.areas.length === 0 ? <p className="text-sm text-muted-foreground">No reporting areas are set up for your district.</p> : (
            <Entry key={editing?.client_id ?? 'new'} areas={meta.areas} kinds={meta.kinds} userId={userId} editing={editing}
              onCancel={() => setEditing(null)} onSaved={async (s) => { setEditing(null); setMsg(s.revision > 1 ? 'Changes saved on this device.' : 'Saved on this device.'); await refresh(); if (navigator.onLine) void doSync() }} />)}
            {!meta && !online && <p className="text-sm text-muted-foreground">Open this page once while online so your areas are available offline.</p>}</CardContent></Card>)}

      {tab === 'device' && (
        <Card><CardHeader><CardTitle>On this device</CardTitle><CardDescription>{counts.pending} waiting · {counts.synced} synced · {counts.conflict} in conflict · {counts.rejected} not accepted. Synced items stay here for reference.</CardDescription></CardHeader>
          <CardContent><Device rows={rows} areas={areaMap} kinds={meta?.kinds ?? ({} as AreasResp['kinds'])} onChange={refresh} onEdit={(s) => { setEditing(s); setTab('enter') }} /></CardContent></Card>)}

      {tab === 'coverage' && <CoverageView online={online} />}
      {meta && <p className="text-xs text-muted-foreground">Area names are simulated placeholders until the department supplies the official list.</p>}
    </div>
  )
}
