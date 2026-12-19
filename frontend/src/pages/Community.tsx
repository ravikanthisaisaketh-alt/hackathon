import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Camera, ExternalLink, MapPin, Siren } from 'lucide-react'
import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { ErrorNote, NativeSelect, PageHeader, Stat } from '@/components/bits'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Skeleton } from '@/components/ui/skeleton'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { api, tokenStore } from '@/lib/api'
import { useAuth } from '@/lib/auth'
import type { Level } from '@/lib/types'
import { LEVEL_COLOR, fmtDateTime } from '@/lib/viz'
import { LEVEL_LABEL } from '@/lib/labels'

type Report = { id: number; ref: string; type: string; type_label: string; district_id: number; district: string; area: string | null; lat: number | null; lon: number | null; location_basis: string; accuracy_m: number | null
  description: string | null; has_photo: boolean; status: string; source: string; score: number; confirmations: number; created_at: string; validated_at: string | null; assigned_to: string | null
  events: Array<{ at: string; by: string; action: string; note: string | null }>; risk_level: Level; priority: 'priority' | 'elevated' | 'routine' }
type Corr = { district_id: number; district: string; category_label: string; sites: number; reports: number; largest_cluster: number; level: Level; reinforces: boolean; inspection_recommended: boolean; text: string | null }
type Summary = { by_status: Record<string, number>; needs_review: number; correlation: Corr[]; rules: { validate_at_points: number; reinforce_sites: number; window_days: number; duplicate_radius_m: number } }

const STATUS_LABEL: Record<string, string> = { pending: 'Needs review', validated: 'In queue', assigned: 'Being inspected', resolved: 'Resolved', dismissed: 'Dismissed', duplicate: 'Duplicate' }
const PRIORITY_LABEL = { priority: 'Priority — supports a High Alert', elevated: 'Elevated — district at Moderate Alert or higher', routine: 'Routine' } as const

/** <img> cannot send the sign-in token, so fetch the photo with it and show a local object URL. */
function AuthImage({ id, alt }: { id: number; alt: string }) {
  const [url, setUrl] = useState<string | null>(null)
  const [bad, setBad] = useState(false)
  useEffect(() => {
    let u: string | null = null
    fetch(`/api/community/reports/${id}/photo`, { headers: { Authorization: `Bearer ${tokenStore.get() ?? ''}` } })
      .then((r) => (r.ok ? r.blob() : Promise.reject(new Error('no photo')))).then((b) => { u = URL.createObjectURL(b); setUrl(u) }).catch(() => setBad(true))
    return () => { if (u) URL.revokeObjectURL(u) }
  }, [id])
  if (bad) return <p className="text-xs text-muted-foreground">Photo unavailable.</p>
  return url ? <img src={url} alt={alt} className="max-h-72 rounded-lg border" /> : <Skeleton className="h-40 w-full" />
}

function Detail({ r, onClose, onAct, busy, can }: { r: Report; onClose: () => void; onAct: (a: string, note: string) => void; busy: boolean; can: (...x: Array<'dmho' | 'admin' | 'field_worker'>) => boolean }) {
  const [note, setNote] = useState('')
  const btn = (a: string, label: string, show: boolean, v: 'default' | 'outline' | 'destructive' | 'secondary' = 'outline') =>
    show ? <Button key={a} size="sm" variant={v} disabled={busy} onClick={() => onAct(a, note)}>{label}</Button> : null
  const dm = can('dmho', 'admin')
  return (
    <Dialog open onOpenChange={(o) => { if (!o) onClose() }}>
      <DialogContent className="max-h-[88vh] overflow-y-auto sm:max-w-xl">
        <DialogHeader><DialogTitle>{r.type_label} — {r.district}</DialogTitle>
          <DialogDescription>{r.ref} · {STATUS_LABEL[r.status]} · reported {fmtDateTime(r.created_at)} by {r.source === 'staff' ? 'health staff' : 'a member of the public'}</DialogDescription></DialogHeader>
        <div className="space-y-3 text-sm">
          <div className="grid grid-cols-2 gap-2">
            <Stat label="Evidence points" value={`${r.score}`} sub={`${r.location_basis === 'gps' ? 'GPS location' : 'manual location'}${r.has_photo ? ' + photo' : ''}${r.confirmations ? ` + ${r.confirmations} confirmation(s)` : ''}`} />
            <Stat label="District alert level (relevant diseases)" value={<span className="inline-flex items-center gap-1.5 text-base"><span className="size-2.5 rounded-full" style={{ background: LEVEL_COLOR[r.risk_level] }} />{LEVEL_LABEL[r.risk_level]}</span>} sub="Reports do not change this" />
          </div>
          <div><b>Place:</b> {r.area ?? '—'}{r.lat != null && <> · <a className="text-primary underline-offset-2 hover:underline" href={`https://www.openstreetmap.org/?mlat=${r.lat}&mlon=${r.lon}#map=18/${r.lat}/${r.lon}`} target="_blank" rel="noreferrer noopener">{r.lat.toFixed(4)}, {r.lon?.toFixed(4)} <ExternalLink className="inline size-3" aria-hidden /></a>{r.accuracy_m ? ` (±${Math.round(r.accuracy_m)} m)` : ''}</>}</div>
          {r.description && <div><b>Reporter’s note:</b> <span className="whitespace-pre-wrap">{r.description}</span></div>}
          {r.has_photo && <AuthImage id={r.id} alt={`Photo submitted with report ${r.ref}`} />}
          <div><div className="mb-1 font-medium">History</div>
            <ol className="space-y-1 text-xs">{r.events.map((e, i) => <li key={i}><span className="text-muted-foreground">{fmtDateTime(e.at)}</span> · <b>{e.action}</b> by {e.by}{e.note ? ` — ${e.note}` : ''}</li>)}</ol></div>
          {(dm || r.status !== 'resolved') && <label className="block space-y-1 text-xs"><span className="text-muted-foreground">Note (optional, no names or phone numbers)</span><Input value={note} maxLength={300} onChange={(e) => setNote(e.target.value)} /></label>}
          <div className="flex flex-wrap gap-2">
            {btn('validate', 'Validate and send to queue', dm && r.status === 'pending', 'default')}
            {btn('assign', r.status === 'assigned' ? 'Reassign to me' : 'Take for inspection', ['validated', 'assigned'].includes(r.status))}
            {btn('resolve', 'Mark inspected / resolved', ['validated', 'assigned'].includes(r.status), 'default')}
            {btn('dismiss', 'Dismiss', dm && ['pending', 'validated', 'assigned'].includes(r.status), 'destructive')}
            {btn('reopen', 'Reopen', dm && ['resolved', 'dismissed'].includes(r.status), 'secondary')}
          </div>
        </div>
      </DialogContent>
    </Dialog>)
}

export default function Community() {
  const { can, user } = useAuth()
  const qc = useQueryClient()
  const [status, setStatus] = useState('open')
  const [district, setDistrict] = useState('')
  const [type, setType] = useState('')
  const [pick, setPick] = useState<number | null>(null)
  const sum = useQuery({ queryKey: ['community-summary'], queryFn: () => api.get<Summary>('/community/summary'), refetchInterval: 30000 })
  const params = new URLSearchParams()
  if (status !== 'open' && status !== 'all') params.set('status', status)
  if (district) params.set('district_id', district)
  if (type) params.set('type', type)
  const list = useQuery({ queryKey: ['community', status, district, type], queryFn: () => api.get<Report[]>(`/community/reports?${params}`), refetchInterval: 30000 })
  const dq = useQuery({ queryKey: ['district-list'], queryFn: () => api.get<Array<{ id: number; name: string }>>('/districts') })
  const act = useMutation({ mutationFn: ({ id, a, note }: { id: number; a: string; note: string }) => api.put(`/community/reports/${id}`, { action: a, note: note || null }),
    onSuccess: () => { setPick(null); qc.invalidateQueries({ queryKey: ['community'] }); qc.invalidateQueries({ queryKey: ['community-summary'] }) } })
  const rows = (list.data ?? []).filter((r) => status !== 'open' || ['pending', 'validated', 'assigned'].includes(r.status))
  const chosen = rows.find((r) => r.id === pick) ?? (list.data ?? []).find((r) => r.id === pick) ?? null

  if (sum.error) return <ErrorNote error={sum.error} />
  const s = sum.data
  return (
    <div className="space-y-4">
      <PageHeader title="Community reports" sub="Stagnant water, mosquito breeding and heat concerns reported by the public and field staff. Environmental reports only — no patient data."
        right={<Link to="/report" target="_blank" className="inline-flex items-center gap-1 text-sm text-primary underline-offset-2 hover:underline">Public reporting form <ExternalLink className="size-3.5" aria-hidden /></Link>} />
      {!s ? <Skeleton className="h-24" /> : (<>
        <div className="grid grid-cols-2 gap-2 sm:grid-cols-5">
          <Stat label="Needs review" value={s.by_status.pending} sub={`${s.rules.validate_at_points} or more points of evidence confirms it automatically`} />
          <Stat label="In district queue" value={s.by_status.validated} /><Stat label="Being inspected" value={s.by_status.assigned} /><Stat label="Resolved" value={s.by_status.resolved} /><Stat label="Dismissed" value={s.by_status.dismissed} />
        </div>
        {s.correlation.some((c) => c.reinforces || c.inspection_recommended) && (
          <Card><CardHeader><CardTitle className="flex items-center gap-2"><Siren className="size-4" aria-hidden />What the reports say about current alerts</CardTitle>
            <CardDescription>{s.rules.reinforce_sites} or more confirmed places in {s.rules.window_days} days. Reports back up an alert that case data already raised; they never raise an alert level themselves.</CardDescription></CardHeader>
            <CardContent><ul className="space-y-2 text-sm">{s.correlation.filter((c) => c.text).map((c) => (
              <li key={`${c.district_id}-${c.category_label}`} className={`rounded-lg border p-3 ${c.reinforces ? 'border-amber-500/50 bg-amber-500/10' : ''}`}>
                <b>{c.district} — {c.category_label}</b> <span className="ml-1 inline-flex items-center gap-1 text-xs"><span className="size-2 rounded-full" style={{ background: LEVEL_COLOR[c.level] }} />{LEVEL_LABEL[c.level]}</span>
                <div className="mt-0.5">{c.text}</div></li>))}</ul></CardContent></Card>)}
      </>)}

      <Card>
        <CardHeader><CardTitle>Queue</CardTitle>
          <CardDescription>Validated reports are routed to the district’s action queue. Duplicates of a reported place are merged into it as confirmations{user?.role === 'field_worker' ? ' — you see your own district only' : ''}.</CardDescription></CardHeader>
        <CardContent className="space-y-3">
          <div className="flex flex-wrap gap-2">
            <NativeSelect aria-label="Status" value={status} onChange={(e) => setStatus(e.target.value)}><option value="open">Open (review + queue + inspecting)</option><option value="pending">Needs review</option><option value="validated">In queue</option><option value="assigned">Being inspected</option><option value="resolved">Resolved</option><option value="dismissed">Dismissed</option><option value="all">All</option></NativeSelect>
            {can('dmho', 'admin') && <NativeSelect aria-label="District" value={district} onChange={(e) => setDistrict(e.target.value)}><option value="">All districts</option>{dq.data?.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}</NativeSelect>}
            <NativeSelect aria-label="Type" value={type} onChange={(e) => setType(e.target.value)}><option value="">All types</option><option value="stagnant_water">Stagnant water</option><option value="mosquito_breeding">Mosquito breeding</option><option value="heat_concern">Heat concern</option></NativeSelect>
          </div>
          {list.error ? <ErrorNote error={list.error} /> : !list.data ? <Skeleton className="h-48" /> : rows.length === 0 ? <p className="py-6 text-center text-sm text-muted-foreground">No reports match.</p> : (
            <div className="overflow-x-auto"><Table>
              <TableHeader><TableRow><TableHead>Priority</TableHead><TableHead>Report</TableHead><TableHead>District / place</TableHead><TableHead>Evidence</TableHead><TableHead>Status</TableHead><TableHead>Received</TableHead></TableRow></TableHeader>
              <TableBody>{rows.map((r) => (
                <TableRow key={r.id} className="cursor-pointer" tabIndex={0} onClick={() => setPick(r.id)} onKeyDown={(e) => { if (e.key === 'Enter') setPick(r.id) }} aria-label={`Open report ${r.ref}`}>
                  <TableCell className="text-xs" title={PRIORITY_LABEL[r.priority]}><span className="inline-flex items-center gap-1.5"><span className="size-2 rounded-full" style={{ background: r.priority === 'priority' ? '#dc3c3d' : r.priority === 'elevated' ? '#fbb315' : '#9c9c9c' }} />{r.priority}</span></TableCell>
                  <TableCell><div className="font-medium">{r.type_label}</div><div className="font-mono text-xs text-muted-foreground">{r.ref}</div></TableCell>
                  <TableCell><div>{r.district}</div><div className="text-xs text-muted-foreground">{r.area ?? (r.lat != null ? 'GPS location' : '—')}</div></TableCell>
                  <TableCell className="text-xs"><span className="inline-flex items-center gap-2"><span title={r.location_basis === 'gps' ? 'GPS location' : 'Manual location'}><MapPin className="inline size-3.5" aria-label={r.location_basis === 'gps' ? 'GPS location' : 'Manual location'} /></span>{r.has_photo && <Camera className="size-3.5" aria-label="Has photo" />}{r.confirmations > 0 && <span>+{r.confirmations} confirm.</span>}<span className="text-muted-foreground">{r.score} pt</span></span></TableCell>
                  <TableCell className="text-xs">{STATUS_LABEL[r.status]}{r.assigned_to ? ` · ${r.assigned_to}` : ''}</TableCell>
                  <TableCell className="text-xs text-muted-foreground">{fmtDateTime(r.created_at)}</TableCell></TableRow>))}</TableBody></Table></div>)}
          {act.error && <div role="alert" className="text-sm text-destructive">{(act.error as Error).message}</div>}
        </CardContent>
      </Card>
      {chosen && <Detail r={chosen} onClose={() => setPick(null)} busy={act.isPending} can={can} onAct={(a, note) => act.mutate({ id: chosen.id, a, note })} />}
    </div>
  )
}
