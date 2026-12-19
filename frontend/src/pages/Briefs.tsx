import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Check, CheckCircle2, CircleHelp, ClipboardCheck, Lock, Pencil, Plus, ShieldCheck, Trash2, X } from 'lucide-react'
import { useEffect, useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { RiskBadge } from '@/components/badges'
import { CommunityNote, ErrorNote, NativeSelect, PageHeader } from '@/components/bits'
import { DataAsOfNote, Details, EmptyState } from '@/components/clarity'
import ScenarioBanner from '@/components/ScenarioBanner'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Skeleton } from '@/components/ui/skeleton'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { api } from '@/lib/api'
import { useAuth } from '@/lib/auth'
import type { AlertFull, Brief, BriefEvent, BriefItem, Crosscheck } from '@/lib/types'
import { fmtDateTime } from '@/lib/viz'
import { STATUS_COLOR, levelLabel, plainLevels } from '@/lib/labels'

const STATUS_LABEL: Record<string, string> = { proposed: 'Waiting for your decision', approved: 'Approved', modified: 'Approved with changes', rejected: 'Rejected', executed: 'Carried out', superseded: 'Replaced by a newer plan',
  under_review: 'Being double-checked', open: 'Open', acknowledged: 'Acknowledged', assigned: 'Assigned', resolved: 'Resolved', dismissed: 'Dismissed' }
function StatusChip({ s, escalated }: { s: string; escalated?: boolean }) {
  return <span className="inline-flex items-center gap-1 whitespace-nowrap rounded-md border px-1.5 py-0.5 text-[11px] font-medium">{s === 'executed' || s === 'resolved' ? <CheckCircle2 className="size-3" /> : s === 'proposed' || s === 'under_review' ? <CircleHelp className="size-3" /> : null}{STATUS_LABEL[s] ?? s}{escalated ? ' · ESCALATED' : ''}</span>
}
const VOTE_ICON = { agree: <Check className="size-3.5" />, disagree: <X className="size-3.5" />, abstain: <CircleHelp className="size-3.5" /> }
const AGENT_LABEL: Record<string, string> = { data_quality_verifier: 'Data-quality check', corroboration_verifier: 'Is it backed up by other evidence?', challenger: 'Second opinion (tries to find a flaw)' }
const VOTE_LABEL = { agree: 'Agrees', disagree: 'Disagrees', abstain: 'Cannot judge' }

function CrosscheckTrace({ c }: { c: Crosscheck }) {
  return (
    <div className="space-y-1.5">
      <div className="flex items-center gap-2 text-sm"><ShieldCheck className="size-4" aria-hidden /><b>Double-check: {plainLevels(c.consensus)}</b><span className="text-xs text-muted-foreground">{c.agrees} of 3 checks agree{c.veto ? ' · stopped by the data-quality check' : ''}</span></div>
      {c.votes.map((v) => (
        <div key={v.agent} className="rounded-md border p-2 text-xs">
          <div className="flex items-center gap-1.5 font-medium">{VOTE_ICON[v.vote]}{AGENT_LABEL[v.agent] ?? v.agent}<span className="rounded bg-muted px-1.5">{VOTE_LABEL[v.vote]}</span><span className="font-normal text-muted-foreground">how sure: {Math.round(v.confidence * 100)}%</span></div>
          <div className="mt-0.5 text-muted-foreground">{plainLevels(v.reasoning)}</div>
        </div>))}
      <div className="text-xs text-muted-foreground">Hospital capacity: {plainLevels(c.capacity.note)}</div>
    </div>
  )
}

function History({ events }: { events?: BriefEvent[] }) {
  if (!events?.length) return null
  return (
    <div><h4 className="mb-1 text-sm font-medium">History</h4>
      <ol className="space-y-1 border-l pl-3 text-xs">{events.map((e, i) => <li key={i}><b>{e.event.replace('_', ' ')}</b> · {e.by} · {fmtDateTime(e.at)}{e.note ? <span className="text-muted-foreground"> — {plainLevels(e.note)}</span> : null}</li>)}</ol></div>
  )
}

// ----------------------------------------------------------------------------------- brief detail
function BriefDetail({ id }: { id: number }) {
  const { can } = useAuth()
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['brief', id], queryFn: () => api.get<Brief>(`/briefs/${id}`) })
  const [dlg, setDlg] = useState<null | 'approve' | 'reject' | 'modify'>(null)
  const [note, setNote] = useState('')
  const [items, setItems] = useState<BriefItem[]>([])
  const b = q.data
  useEffect(() => { if (b) setItems(b.items.map((i) => ({ ...i }))) }, [b])
  const refresh = () => { qc.invalidateQueries({ queryKey: ['brief', id] }); qc.invalidateQueries({ queryKey: ['briefs'] }); qc.invalidateQueries({ queryKey: ['risk-overview'] }) }
  const decide = useMutation({
    mutationFn: (action: 'approve' | 'reject' | 'modify') => api.post<Brief>(`/briefs/${id}/decision`, { action, note, ...(action === 'modify' ? { items } : {}) }),
    onSuccess: () => { setDlg(null); setNote(''); refresh() },
  })
  const exec = useMutation({ mutationFn: () => api.post<Brief>(`/briefs/${id}/execute`), onSuccess: refresh })
  if (q.error) return <ErrorNote error={q.error} />
  if (!b) return <Skeleton className="h-96" />
  const decided = b.status !== 'proposed'
  const open = ['proposed', 'approved', 'modified'].includes(b.status)
  const canExec = b.status === 'approved' || b.status === 'modified'
  const err = (decide.error ?? exec.error) as Error | null

  return (
    <Card>
      <CardHeader>
        <div className="flex flex-wrap items-start justify-between gap-2">
          <div><CardTitle className="text-base">{b.title}</CardTitle><CardDescription>Priority {b.priority} · <Link className="underline" to={`/districts/${b.district_id}`}>{b.district}</Link> · {b.category_label}</CardDescription></div>
          <div className="flex items-center gap-2"><RiskBadge level={b.level} /><StatusChip s={b.status} /></div>
        </div>
      </CardHeader>
      <CardContent className="space-y-4">
        <p className="text-sm">{plainLevels(b.summary)}</p>
        <DataAsOfNote d={(b as Brief & { data_as_of?: import('@/lib/types').DataAsOf }).data_as_of} />
        {b.rationale.weather_advisory && <p className="rounded-md border border-dashed p-2 text-xs">Weather advisory only — hazardous weather without case growth. Preparedness steps, not outbreak response.</p>}

        <div className="space-y-2">
          <Details title={<span className="text-sm">Why this plan was suggested</span>} defaultOpen>
            <ul className="space-y-1 text-sm">{b.rationale.factors.filter((f) => f.group === 'case_evidence').slice(0, 2).map((f, i) => <li key={i} className="text-muted-foreground">{plainLevels(f.label)}</li>)}</ul>
            <Details className="mt-2" title={<span className="text-xs">View all contributing factors</span>}>
              <ul className="space-y-1 text-xs">{b.rationale.factors.map((f, i) => <li key={i} className="flex justify-between gap-3"><span className="text-muted-foreground">{plainLevels(f.label).replace('ML projection', 'Forecast')}</span><b className="tabular-nums">{f.points >= 0 ? '+' : ''}{f.points}</b></li>)}</ul>
            </Details>
          </Details>
          {b.rationale.crosscheck && <Details title={<span className="text-sm">How this was double-checked</span>}><CrosscheckTrace c={b.rationale.crosscheck} /></Details>}
        </div>

        <div>
          <h4 className="mb-1 text-sm font-medium">Recommended actions ({b.items.length})</h4>
          <Table>
            <TableHeader><TableRow><TableHead className="w-8">#</TableHead><TableHead>Action</TableHead><TableHead>Owner</TableHead><TableHead className="text-right">Within</TableHead></TableRow></TableHeader>
            <TableBody>{b.items.map((i, n) => (
              <TableRow key={i.id}><TableCell className="tabular-nums">{n + 1}</TableCell>
                <TableCell className="whitespace-normal"><div>{i.text}</div><div className="text-xs text-muted-foreground">Why: {plainLevels(i.why)}{i.source !== 'playbook' ? ` · from ${i.source === 'spread' ? 'spread analysis' : i.source}` : ''}</div></TableCell>
                <TableCell className="whitespace-normal text-xs">{i.owner}</TableCell><TableCell className="text-right tabular-nums">{i.due_days} d</TableCell></TableRow>))}</TableBody>
          </Table>
        </div>

        {/* ---- human decision ---- */}
        <div className="rounded-lg border bg-muted/30 p-3">
          {!can('dmho', 'admin') ? (
            <p className="flex items-center gap-2 text-sm text-muted-foreground"><Lock className="size-4" />Read-only for your role. Only a DMHO or administrator can approve, change, reject or mark plans as carried out.</p>
          ) : (
            <div className="space-y-2">
              <div className="flex flex-wrap items-center gap-2">
                <Button disabled={!open || b.status === 'approved' || decide.isPending} onClick={() => { setNote(''); setDlg('approve') }}><Check data-icon="inline-start" />Approve</Button>
                <Button variant="outline" disabled={!open || decide.isPending} onClick={() => { setNote(''); setItems(b.items.map((i) => ({ ...i }))); setDlg('modify') }}><Pencil data-icon="inline-start" />Modify</Button>
                <Button variant="destructive" disabled={!open || decide.isPending} onClick={() => { setNote(''); setDlg('reject') }}><X data-icon="inline-start" />Reject</Button>
                <span className="mx-1 h-6 w-px bg-border" />
                <Button variant="secondary" disabled={!canExec || exec.isPending} onClick={() => exec.mutate()} title={canExec ? 'Record that the approved actions were carried out' : 'Needs approval first'}>
                  {canExec ? <ClipboardCheck data-icon="inline-start" /> : <Lock data-icon="inline-start" />}Mark as carried out</Button>
              </div>
              <p className="text-xs text-muted-foreground">{b.status === 'proposed' ? 'This plan was drafted by the system. Nothing can be marked as carried out until an officer approves it.' :
                b.status === 'executed' ? `Carried out by ${b.executed_by} on ${fmtDateTime(b.executed_at)}.` :
                  canExec ? `${STATUS_LABEL[b.status]} by ${b.decided_by}. Mark it as carried out once the actions are done.` :
                    `${STATUS_LABEL[b.status]}${b.decided_by ? ` by ${b.decided_by}` : ''}${b.decision_note ? `: ${b.decision_note}` : ''}.`}</p>
              {err && <div role="alert" className="text-sm text-destructive">{err.message}</div>}
            </div>)}
        </div>
        {decided && b.decision_note && <p className="text-xs text-muted-foreground">Decision note: {b.decision_note}</p>}
        <History events={b.events} />
      </CardContent>

      <Dialog open={dlg !== null} onOpenChange={(o) => { if (!o) setDlg(null) }}>
        <DialogContent className="max-h-[88vh] overflow-y-auto sm:max-w-3xl">
          <DialogHeader><DialogTitle>{dlg === 'approve' ? 'Approve this plan' : dlg === 'reject' ? 'Reject this plan' : 'Modify and approve'}</DialogTitle>
            <DialogDescription>{dlg === 'approve' ? `Approve all ${b.items.length} actions for ${b.district}?` : dlg === 'reject' ? 'Give a reason; it is kept in the history.' : 'Edit, remove or add actions. The modified plan is recorded as approved with changes.'}</DialogDescription></DialogHeader>
          {dlg === 'modify' && (
            <div className="space-y-2">
              {items.map((it, n) => (
                <div key={it.id} className="grid gap-2 rounded-md border p-2 sm:grid-cols-[1fr_150px_70px_auto]">
                  <textarea aria-label={`Action ${n + 1}`} className="min-h-16 rounded-md border bg-background p-2 text-sm" value={it.text} onChange={(e) => setItems(items.map((x) => x.id === it.id ? { ...x, text: e.target.value } : x))} />
                  <Input aria-label="Owner" value={it.owner} onChange={(e) => setItems(items.map((x) => x.id === it.id ? { ...x, owner: e.target.value } : x))} />
                  <Input aria-label="Days" type="number" min={0} max={90} value={it.due_days} onChange={(e) => setItems(items.map((x) => x.id === it.id ? { ...x, due_days: Number(e.target.value) } : x))} />
                  <Button variant="ghost" size="icon" aria-label="Remove action" onClick={() => setItems(items.filter((x) => x.id !== it.id))}><Trash2 className="size-4" /></Button>
                </div>))}
              <Button variant="outline" size="sm" onClick={() => setItems([...items, { id: `o${Date.now() % 100000}`, text: '', owner: 'DMHO', due_days: 3, why: 'Added by officer', source: 'officer' }])}><Plus data-icon="inline-start" />Add action</Button>
            </div>)}
          <label className="space-y-1 text-sm"><span className="block text-xs text-muted-foreground">{dlg === 'reject' ? 'Reason (required)' : 'Note (optional)'}</span>
            <textarea className="min-h-16 w-full rounded-md border bg-background p-2 text-sm" value={note} onChange={(e) => setNote(e.target.value)} /></label>
          {decide.error && <div role="alert" className="text-sm text-destructive">{(decide.error as Error).message}</div>}
          <DialogFooter>
            <Button variant="outline" onClick={() => setDlg(null)}>Cancel</Button>
            <Button variant={dlg === 'reject' ? 'destructive' : 'default'} disabled={decide.isPending || (dlg === 'reject' && !note.trim()) || (dlg === 'modify' && (items.length === 0 || items.some((i) => i.text.trim().length < 3)))}
              onClick={() => decide.mutate(dlg!)}>{dlg === 'approve' ? 'Approve' : dlg === 'reject' ? 'Reject' : 'Save & approve'}</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </Card>
  )
}

function BriefsTab() {
  const q = useQuery({ queryKey: ['briefs'], queryFn: () => api.get<Brief[]>('/briefs') })
  const [status, setStatus] = useState('')
  const [sel, setSel] = useState<number | null>(null)
  const list = useMemo(() => (q.data ?? []).filter((b) => !status || b.status === status), [q.data, status])
  useEffect(() => { if (list.length && (sel == null || !list.some((b) => b.id === sel))) setSel(list[0].id) }, [list, sel])
  return (
    <div className="grid items-start gap-4 lg:grid-cols-[340px_minmax(0,1fr)]">
      <Card size="sm">
        <CardHeader><div className="flex items-center justify-between gap-2"><CardTitle>Action plans ({list.length})</CardTitle>
          <NativeSelect aria-label="Status" value={status} onChange={(e) => setStatus(e.target.value)}><option value="">All</option>{['proposed', 'approved', 'modified', 'rejected', 'executed'].map((s) => <option key={s} value={s}>{STATUS_LABEL[s]}</option>)}</NativeSelect></div></CardHeader>
        <CardContent className="max-h-[70vh] space-y-1 overflow-y-auto">
          {!q.data ? <Skeleton className="h-40" /> : list.length === 0 ? <p className="text-sm text-muted-foreground">No action plans {status ? 'with this status' : 'yet — they appear after the analysis runs'}.</p> : list.map((b) => (
            <button key={b.id} type="button" onClick={() => setSel(b.id)} aria-current={sel === b.id}
              className={`flex w-full flex-col gap-1 rounded-md border-l-4 px-2 py-1.5 text-left hover:bg-muted ${sel === b.id ? 'bg-muted' : ''}`} style={{ borderLeftColor: STATUS_COLOR[b.level] }}>
              <span className="flex items-center justify-between gap-2 text-sm font-medium"><span className="min-w-0 truncate">{b.district}</span><span className="shrink-0 text-xs text-muted-foreground">Priority {b.priority}</span></span>
              <span className="flex items-center justify-between gap-2 text-xs text-muted-foreground"><span>{b.category_label} · {levelLabel(b.level)}</span><StatusChip s={b.status} /></span>
            </button>))}
        </CardContent>
      </Card>
      {sel ? <BriefDetail id={sel} /> : <EmptyState title="Select an action plan">Choose one from the list to read it and decide.</EmptyState>}
    </div>
  )
}

// ----------------------------------------------------------------------------------- alerts
function AlertDialog({ id, onClose }: { id: number | null; onClose: () => void }) {
  const { can, user } = useAuth()
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['alert', id], queryFn: () => api.get<AlertFull>(`/alerts/${id}`), enabled: id != null })
  const users = useQuery({ queryKey: ['assignable'], queryFn: () => api.get<{ id: number; name: string; role: string }[]>('/users/assignable'), enabled: can('dmho', 'admin') })
  const [note, setNote] = useState('')
  const [assignee, setAssignee] = useState('')
  const act = useMutation({
    mutationFn: (a: { action: string; assignee_id?: number }) => api.post<AlertFull>(`/alerts/${id}/action`, { ...a, note }),
    onSuccess: () => { setNote(''); qc.invalidateQueries({ queryKey: ['alert', id] }); qc.invalidateQueries({ queryKey: ['alerts'] }); qc.invalidateQueries({ queryKey: ['risk-overview'] }) },
  })
  const a = q.data
  const closed = a && ['resolved', 'dismissed'].includes(a.status)
  const mine = a && (can('dmho', 'admin') || a.assigned_to_id === user?.id || a.district_id === user?.district_id)
  return (
    <Dialog open={id != null} onOpenChange={(o) => { if (!o) { onClose(); setNote('') } }}>
      <DialogContent className="max-h-[88vh] overflow-y-auto sm:max-w-2xl">
        <DialogHeader><DialogTitle>{a?.headline ?? 'Alert'}</DialogTitle><DialogDescription>{a ? `${a.district} · ${a.category_label} · opened ${fmtDateTime(a.opened_at)}` : 'Loading…'}</DialogDescription></DialogHeader>
        {!a ? <Skeleton className="h-48" /> : (
          <div className="space-y-4">
            <div className="flex flex-wrap items-center gap-2"><RiskBadge level={a.level} /><StatusChip s={a.status} escalated={a.escalated} />{a.assigned_to && <span className="text-xs text-muted-foreground">Assigned to {a.assigned_to}</span>}
              {a.escalate_at && a.status === 'open' && !a.escalated && <span className="text-xs text-muted-foreground">Escalates {fmtDateTime(a.escalate_at)} if unacknowledged</span>}
              {a.brief_id && <Link to="/briefs" className="text-xs underline">Action brief</Link>}</div>
            <CommunityNote c={a.community} />
            <CrosscheckTrace c={a.crosscheck} />
            {a.status === 'under_review' && <p className="rounded-md border border-dashed p-2 text-xs">Held for review: the verifier agents did not agree strongly enough to issue this as an alert. It will be re-checked on the next run. You can dismiss it with a reason.</p>}
            {!closed && mine && (
              <div className="space-y-2 rounded-lg border bg-muted/30 p-3">
                <textarea aria-label="Note" placeholder="Note (required to resolve or dismiss)" className="min-h-14 w-full rounded-md border bg-background p-2 text-sm" value={note} onChange={(e) => setNote(e.target.value)} />
                <div className="flex flex-wrap items-center gap-2">
                  {a.status !== 'under_review' && <Button size="sm" variant="outline" disabled={act.isPending || a.status !== 'open'} onClick={() => act.mutate({ action: 'acknowledge' })}>Acknowledge</Button>}
                  {can('dmho', 'admin') && a.status !== 'under_review' && (<>
                    <NativeSelect aria-label="Assignee" value={assignee} onChange={(e) => setAssignee(e.target.value)}><option value="">Assign to…</option>{users.data?.map((u) => <option key={u.id} value={u.id}>{u.name}</option>)}</NativeSelect>
                    <Button size="sm" variant="outline" disabled={!assignee || act.isPending} onClick={() => act.mutate({ action: 'assign', assignee_id: Number(assignee) })}>Assign</Button></>)}
                  {a.status !== 'under_review' && <Button size="sm" disabled={!note.trim() || act.isPending} onClick={() => act.mutate({ action: 'resolve' })}>Resolve</Button>}
                  {can('dmho', 'admin') && <Button size="sm" variant="destructive" disabled={!note.trim() || act.isPending} onClick={() => act.mutate({ action: 'dismiss' })}>Dismiss</Button>}
                </div>
                {act.error && <div role="alert" className="text-sm text-destructive">{(act.error as Error).message}</div>}
              </div>)}
            <History events={a.events} />
          </div>)}
      </DialogContent>
    </Dialog>
  )
}

function AlertsTab() {
  const [closed, setClosed] = useState(false)
  const q = useQuery({ queryKey: ['alerts', closed], queryFn: () => api.get<AlertFull[]>(`/alerts?include_closed=${closed}`) })
  const [open, setOpen] = useState<number | null>(null)
  return (
    <Card>
      <CardHeader><div className="flex flex-wrap items-center justify-between gap-2"><CardTitle>Alerts</CardTitle>
        <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={closed} onChange={(e) => setClosed(e.target.checked)} />Include resolved / dismissed</label></div>
        <CardDescription>Issued only after the system’s double-checks agree. Alerts nobody has acknowledged are escalated after 24 hours (6 hours for Critical Alerts).</CardDescription></CardHeader>
      <CardContent className="overflow-x-auto">
        {!q.data ? <Skeleton className="h-48" /> : q.data.length === 0 ? <EmptyState title="No alerts">There are no alerts to show.</EmptyState> : (
          <Table>
            <TableHeader><TableRow><TableHead>Alert level</TableHead><TableHead>District</TableHead><TableHead>Disease group</TableHead><TableHead>Status</TableHead><TableHead>Assigned</TableHead><TableHead>Double-check</TableHead><TableHead>Opened</TableHead></TableRow></TableHeader>
            <TableBody>{q.data.map((a) => (
              <TableRow key={a.id} className="cursor-pointer" tabIndex={0} onClick={() => setOpen(a.id)} onKeyDown={(e) => { if (e.key === 'Enter') setOpen(a.id) }}>
                <TableCell><RiskBadge level={a.level} /></TableCell><TableCell className="font-medium">{a.district}</TableCell><TableCell>{a.category_label}</TableCell>
                <TableCell><StatusChip s={a.status} escalated={a.escalated} /></TableCell><TableCell className="text-xs">{a.assigned_to ?? '—'}</TableCell>
                <TableCell className="text-xs">{a.crosscheck.agrees} of 3 agree</TableCell><TableCell className="whitespace-nowrap text-xs">{fmtDateTime(a.opened_at)}</TableCell></TableRow>))}</TableBody>
          </Table>)}
      </CardContent>
      <AlertDialog id={open} onClose={() => setOpen(null)} />
    </Card>
  )
}

export default function BriefsPage() {
  const [tab, setTab] = useState<'briefs' | 'alerts'>('briefs')
  return (
    <div>
      <ScenarioBanner />
      <PageHeader title="Action plans & alerts" sub="Preventive plans drafted by the system for each district. An officer decides: approve, change or reject. Nothing is marked as carried out without approval." />
      <div role="tablist" className="mb-4 inline-flex rounded-lg border p-0.5">
        {([['briefs', 'Action plans'], ['alerts', 'Alerts']] as const).map(([k, l]) => (
          <button key={k} role="tab" aria-selected={tab === k} onClick={() => setTab(k)} className={`rounded-md px-3 py-1.5 text-sm font-medium ${tab === k ? 'bg-primary text-primary-foreground' : 'text-muted-foreground hover:bg-muted'}`}>{l}</button>))}
      </div>
      {tab === 'briefs' ? <BriefsTab /> : <AlertsTab />}
    </div>
  )
}
