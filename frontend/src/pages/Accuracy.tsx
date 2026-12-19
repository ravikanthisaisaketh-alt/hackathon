import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { AlertTriangle, FlaskConical, RefreshCw } from 'lucide-react'
import { useMemo, useState } from 'react'
import { Bar, BarChart, CartesianGrid, Cell, Legend, ResponsiveContainer, Tooltip as RTooltip, XAxis, YAxis } from 'recharts'
import { ErrorNote, NativeSelect, PageHeader, Stat } from '@/components/bits'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Skeleton } from '@/components/ui/skeleton'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { api } from '@/lib/api'
import { useAuth } from '@/lib/auth'
import { CATEGORY_LABEL, LEVEL_COLOR, fmt, fmtDate, fmtDateTime } from '@/lib/viz'
import { LEVEL_LABEL } from '@/lib/labels'
import type { Category, Level } from '@/lib/types'

type M = { n: number; events: number; alerts: number; true_alerts: number; false_alerts: number; missed_events: number; correct_quiet: number; precision: number | null; recall: number | null
  false_alert_rate: number | null; bias_pct: number | null; mae: number | null; mae_persistence: number | null; pred_cases: number; actual_cases: number; pattern: string }
type Ev = { overall: M; by_category: Record<Category, M>; by_district: Array<{ district_id: number; district: string; overall: M; categories: Record<Category, M> }>
  calibration: Array<{ level: Level; n: number; surges: number; surge_rate: number | null }>; patterns: string[]
  events: Array<{ kind: 'false_alert' | 'missed_event'; district: string; category: string; week: string; predicted_level: Level; score_7d: number; predicted_cases: number; actual_cases: number; gap: number }> }
type Version = { id: number; label: string; created_at: string; last_used: string; runs: number; trained_through: string | null; changes: string[]; notes: string | null
  holdout: Record<string, { mae_model: number; mae_persistence: number; r2_log: number | null }>; settings: { risk: Record<string, number> } }
type Feedback = { threshold: string; caveat: string; data_basis: { kind: string; label: string; simulated_share_pct: number }; surge_definition: string; definitions: Record<string, string>; versions: Version[]
  live: Ev & { runs_considered: number; evaluated: number; pending_weeks: string[]; skipped_incomplete: number; latest_run_week: string | null; note: string }
  backtest: Ev & { method: string; train_cutoff: string; eval_weeks: number; generated_at: string; note: string; trend: Array<{ week: string; n: number; events: number; false_alerts: number; missed_events: number; bias_pct: number | null }> } }

const PATTERN_STYLE: Record<string, string> = { 'over-estimates': 'text-amber-700 dark:text-amber-400', 'under-estimates': 'text-red-700 dark:text-red-400', balanced: 'text-emerald-700 dark:text-emerald-400' }
const pct = (v: number | null | undefined, d = 0) => (v == null ? '—' : `${fmt(v * 100, d)}%`)
const signed = (v: number | null) => (v == null ? '—' : `${v > 0 ? '+' : ''}${fmt(v, 0)}%`)

function CatCell({ m }: { m: M }) {
  if (m.n === 0) return <span className="text-muted-foreground">—</span>
  return (
    <div className="text-xs tabular-nums" title={`${m.n} evaluations · ${m.false_alerts} false alerts · ${m.missed_events} missed events · bias ${signed(m.bias_pct)}`}>
      <span className={m.false_alerts ? 'font-semibold' : 'text-muted-foreground'}>{m.false_alerts}F</span> / <span className={m.missed_events ? 'font-semibold' : 'text-muted-foreground'}>{m.missed_events}M</span>
      <span className={`ml-1.5 ${PATTERN_STYLE[m.pattern] ?? 'text-muted-foreground'}`}>{m.pattern === 'too few evaluations' ? '·' : signed(m.bias_pct)}</span>
    </div>)
}

function EvalView({ ev }: { ev: Ev; thr: string }) {
  const [key, setKey] = useState<'errors' | 'name'>('errors')
  const o = ev.overall
  const districts = useMemo(() => [...ev.by_district].sort((a, b) => key === 'name' ? a.district.localeCompare(b.district) : (b.overall.false_alerts + b.overall.missed_events) - (a.overall.false_alerts + a.overall.missed_events)), [ev, key])
  const cal = ev.calibration.filter((c) => c.n > 0).map((c) => ({ level: LEVEL_LABEL[c.level] as string, raw: c.level, rate: c.surge_rate == null ? 0 : +(c.surge_rate * 100).toFixed(0), n: c.n, surges: c.surges }))
  if (o.n === 0) return <p className="text-sm text-muted-foreground">Nothing to evaluate yet.</p>
  return (
    <div className="space-y-5">
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-6">
        <Stat label="Checks made" value={fmt(o.n)} sub="district, disease group and week" />
        <Stat label="Surges that happened" value={fmt(o.events)} />
        <Stat label="False alarms" value={fmt(o.false_alerts)} sub={`${pct(o.false_alert_rate)} of quiet weeks`} />
        <Stat label="Missed surges" value={fmt(o.missed_events)} sub={o.recall != null ? `${pct(o.recall)} of surges caught` : undefined} />
        <Stat label="Warnings that were right" value={pct(o.precision)} sub={`of ${fmt(o.alerts)} warnings`} />
        <Stat label="Over- or under-estimate" value={signed(o.bias_pct)} sub={o.pattern} />
      </div>

      <div className="grid gap-4 lg:grid-cols-2">
        <div>
          <h3 className="mb-1 text-sm font-medium">By disease group</h3>
          <Table><TableHeader><TableRow><TableHead>Disease group</TableHead><TableHead className="text-right">Checks</TableHead><TableHead className="text-right">False</TableHead><TableHead className="text-right">Missed</TableHead><TableHead className="text-right">Over/under</TableHead><TableHead>Tendency</TableHead></TableRow></TableHeader>
            <TableBody>{(Object.keys(ev.by_category) as Category[]).map((c) => { const m = ev.by_category[c]
              return <TableRow key={c}><TableCell className="font-medium">{CATEGORY_LABEL[c]}</TableCell><TableCell className="text-right tabular-nums">{m.n}</TableCell><TableCell className="text-right tabular-nums">{m.false_alerts}</TableCell><TableCell className="text-right tabular-nums">{m.missed_events}</TableCell>
                <TableCell className="text-right tabular-nums">{signed(m.bias_pct)}</TableCell><TableCell className={`text-xs ${PATTERN_STYLE[m.pattern] ?? 'text-muted-foreground'}`}>{m.pattern}{m.events === 0 && m.n > 0 ? ' (no surges occurred)' : ''}</TableCell></TableRow> })}</TableBody></Table>
        </div>
        <div>
          <h3 className="mb-1 text-sm font-medium">When we warned, how often did a surge follow?</h3>
          <div className="h-44" role="img" aria-label="Share of weeks followed by a surge, for each predicted risk level">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={cal} margin={{ top: 8, right: 8, left: 0, bottom: 0 }}>
                <CartesianGrid stroke="currentColor" strokeOpacity={0.1} vertical={false} />
                <XAxis dataKey="level" tick={{ fontSize: 11 }} tickLine={false} axisLine={false} />
                <YAxis domain={[0, 100]} unit="%" tick={{ fontSize: 11 }} tickLine={false} axisLine={false} width={40} />
                <RTooltip formatter={(v, _n, p) => [`${v}% (${p.payload.surges} of ${p.payload.n})`, 'Followed by a surge']} />
                <Bar dataKey="rate" radius={[3, 3, 0, 0]} maxBarSize={48} isAnimationActive={false}>{cal.map((c) => <Cell key={c.level} fill={LEVEL_COLOR[c.raw]} />)}</Bar>
              </BarChart>
            </ResponsiveContainer>
          </div>
          <p className="text-xs text-muted-foreground">A trustworthy system shows taller bars as the alert level goes up.</p>
        </div>
      </div>

      <div>
        <h3 className="mb-1 text-sm font-medium">Where the predictions went wrong</h3>
        <ul className="list-disc space-y-1 pl-5 text-sm">{ev.patterns.map((p, i) => <li key={i}>{p}</li>)}</ul>
      </div>

      <div>
        <div className="mb-1 flex flex-wrap items-center justify-between gap-2">
          <h3 className="text-sm font-medium">By district and category <span className="font-normal text-muted-foreground">— F = false alarms, M = missed surges, % = over (+) or under (−) estimate</span></h3>
          <NativeSelect aria-label="Sort districts" value={key} onChange={(e) => setKey(e.target.value as 'errors' | 'name')}><option value="errors">Most errors first</option><option value="name">Name</option></NativeSelect>
        </div>
        <div className="max-h-[28rem] overflow-auto rounded-lg border"><Table>
          <TableHeader className="sticky top-0 bg-card"><TableRow><TableHead>District</TableHead><TableHead className="text-right">Checks</TableHead><TableHead>Mosquito-borne</TableHead><TableHead>Water-borne</TableHead><TableHead>Heat</TableHead><TableHead>Overall tendency</TableHead></TableRow></TableHeader>
          <TableBody>{districts.map((d) => (
            <TableRow key={d.district_id}><TableCell className="font-medium">{d.district}</TableCell><TableCell className="text-right tabular-nums">{d.overall.n}</TableCell>
              <TableCell><CatCell m={d.categories.vector_borne} /></TableCell><TableCell><CatCell m={d.categories.waterborne} /></TableCell><TableCell><CatCell m={d.categories.heat} /></TableCell>
              <TableCell className={`text-xs ${PATTERN_STYLE[d.overall.pattern] ?? 'text-muted-foreground'}`}>{d.overall.pattern} ({signed(d.overall.bias_pct)})</TableCell></TableRow>))}</TableBody></Table></div>
      </div>

      {ev.events.length > 0 && <div>
        <h3 className="mb-1 text-sm font-medium">Biggest misses</h3>
        <div className="max-h-72 overflow-auto rounded-lg border"><Table>
          <TableHeader className="sticky top-0 bg-card"><TableRow><TableHead>Problem</TableHead><TableHead>District</TableHead><TableHead>Category</TableHead><TableHead>Week of</TableHead><TableHead>Warning level</TableHead><TableHead className="text-right">Predicted cases</TableHead><TableHead className="text-right">Actual cases</TableHead></TableRow></TableHeader>
          <TableBody>{ev.events.slice(0, 15).map((e, i) => (
            <TableRow key={i}><TableCell><span className="inline-flex items-center gap-1 text-xs"><AlertTriangle className={`size-3.5 ${e.kind === 'false_alert' ? 'text-amber-600' : 'text-red-600'}`} />{e.kind === 'false_alert' ? 'False alarm' : 'Missed surge'}</span></TableCell>
              <TableCell className="font-medium">{e.district}</TableCell><TableCell>{e.category}</TableCell><TableCell>{fmtDate(e.week)}</TableCell>
              <TableCell><span className="inline-flex items-center gap-1.5 text-xs"><span className="size-2 rounded-full" style={{ background: LEVEL_COLOR[e.predicted_level] }} />{LEVEL_LABEL[e.predicted_level]}</span></TableCell>
              <TableCell className="text-right tabular-nums">{fmt(e.predicted_cases)}</TableCell><TableCell className="text-right tabular-nums">{fmt(e.actual_cases)}</TableCell></TableRow>))}</TableBody></Table></div>
      </div>}
    </div>)
}

function Versions({ versions }: { versions: Version[] }) {
  const { can } = useAuth()
  const qc = useQueryClient()
  const [editing, setEditing] = useState<number | null>(null)
  const [text, setText] = useState('')
  const save = useMutation({ mutationFn: (id: number) => api.put(`/feedback/versions/${id}/notes`, { notes: text }), onSuccess: () => { setEditing(null); qc.invalidateQueries({ queryKey: ['feedback'] }) } })
  if (!versions.length) return <p className="text-sm text-muted-foreground">No version has been recorded yet. It will be recorded the next time the analysis runs.</p>
  return (
    <ol className="space-y-3">
      {versions.map((v, i) => (
        <li key={v.id} className="rounded-lg border p-3 text-sm">
          <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
            <b className="text-base">{v.label}</b>{i === 0 && <span className="rounded-md bg-primary/10 px-1.5 py-0.5 text-xs text-primary">current</span>}
            <span className="text-xs text-muted-foreground">since {fmtDateTime(v.created_at)} · used in {v.runs} analysis run{v.runs === 1 ? '' : 's'} · trained on data through {fmtDate(v.trained_through)}</span>
          </div>
          <ul className="mt-1 list-disc pl-5 text-xs">{v.changes.map((c, j) => <li key={j}>{c}</li>)}</ul>
          {Object.keys(v.holdout).length > 0 && <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted-foreground">{Object.entries(v.holdout).map(([c, h]) => (
            <span key={c} title="Holdout error per 100k population, model vs predicting 'same as last week'">{CATEGORY_LABEL[c as Category] ?? c}: typical miss {h.mae_model} (or {h.mae_persistence} if we had assumed “same as last week”)</span>))}</div>}
          <div className="mt-2">
            {editing === v.id ? (
              <div className="flex gap-2"><input aria-label={`Notes for ${v.label}`} className="h-8 flex-1 rounded-lg border border-input bg-background px-2 text-sm" value={text} maxLength={2000} onChange={(e) => setText(e.target.value)} />
                <Button size="sm" disabled={save.isPending} onClick={() => save.mutate(v.id)}>Save</Button><Button size="sm" variant="ghost" onClick={() => setEditing(null)}>Cancel</Button></div>
            ) : (
              <div className="flex items-start gap-2 text-xs">{v.notes ? <span>Note: {v.notes}</span> : <span className="text-muted-foreground">No notes.</span>}
                {can('dmho', 'admin') && <button type="button" className="text-primary hover:underline" onClick={() => { setEditing(v.id); setText(v.notes ?? '') }}>{v.notes ? 'Edit note' : 'Add note'}</button>}</div>)}
            {save.error && <div role="alert" className="text-xs text-destructive">{(save.error as Error).message}</div>}
          </div>
        </li>))}
    </ol>)
}

export default function Accuracy() {
  const { can } = useAuth()
  const qc = useQueryClient()
  const [thr, setThr] = useState('Watch')
  const [tab, setTab] = useState<'backtest' | 'live'>('backtest')
  const q = useQuery({ queryKey: ['feedback', thr], queryFn: () => api.get<Feedback>(`/feedback?threshold=${encodeURIComponent(thr)}`) })
  const refresh = useMutation({ mutationFn: () => api.post<Feedback>(`/feedback/refresh?threshold=${encodeURIComponent(thr)}`), onSuccess: (r) => qc.setQueryData(['feedback', thr], r) })
  if (q.error) return <ErrorNote error={q.error} />
  const f = q.data
  return (
    <div className="space-y-4">
      <PageHeader title="How accurate were past predictions?" sub="Earlier warnings compared with the cases that were actually reported afterwards." />
      <div role="note" className="flex items-start gap-2 rounded-lg border border-amber-500/40 bg-amber-500/10 p-3 text-sm">
        <FlaskConical className="mt-0.5 size-4 shrink-0" /><span>{f?.caveat ?? 'Self-evaluation against simulated/sample data; not validated against real-world outcomes.'}{f && <> Case data here: <b>{f.data_basis.label}</b> ({f.data_basis.simulated_share_pct}% simulated).</>}</span>
      </div>
      {!f ? <Skeleton className="h-96" /> : (<>
        <div className="flex flex-wrap items-center gap-3">
          <label className="flex flex-wrap items-center gap-2 text-sm">A warning means a 7-day outlook of
            <NativeSelect value={thr} onChange={(e) => setThr(e.target.value)} aria-label="Alert threshold"><option value="Watch">Moderate Alert or higher (early warning)</option><option value="High Alert">High Alert or higher</option><option value="Critical">Critical Alert only</option></NativeSelect></label>
          {can('dmho', 'admin') && <Button size="sm" variant="outline" disabled={refresh.isPending} onClick={() => refresh.mutate()}><RefreshCw data-icon="inline-start" className={refresh.isPending ? 'animate-spin' : ''} />{refresh.isPending ? 'Re-checking…' : 'Re-check against past weeks'}</Button>}
          {refresh.error && <span role="alert" className="text-sm text-destructive">{(refresh.error as Error).message}</span>}
        </div>
        <div className="rounded-lg border bg-muted/30 p-3 text-xs text-muted-foreground"><b className="text-foreground">Definitions.</b> Surge: {f.surge_definition}. <b>False alert</b>: {f.definitions.false_alert} <b>Missed event</b>: {f.definitions.missed_event} <b>Bias</b>: {f.definitions.bias}</div>

        <div className="flex flex-wrap gap-1" role="tablist" aria-label="Evaluation source">
          <Button role="tab" aria-selected={tab === 'backtest'} size="sm" variant={tab === 'backtest' ? 'default' : 'outline'} onClick={() => setTab('backtest')}>Replay of past weeks ({f.backtest.overall.n})</Button>
          <Button role="tab" aria-selected={tab === 'live'} size="sm" variant={tab === 'live' ? 'default' : 'outline'} onClick={() => setTab('live')}>Predictions made so far ({f.live.evaluated})</Button>
        </div>

        {tab === 'backtest' ? (
          <Card><CardHeader><CardTitle>Replay of past weeks</CardTitle><CardDescription>{f.backtest.method} Generated {fmtDateTime(f.backtest.generated_at)}.</CardDescription></CardHeader>
            <CardContent className="space-y-5">
              <EvalView ev={f.backtest} thr={thr} />
              <div>
                <h3 className="mb-1 text-sm font-medium">Mistakes by week</h3>
                <div className="h-48" role="img" aria-label="False alerts and missed events for each evaluated week">
                  <ResponsiveContainer width="100%" height="100%">
                    <BarChart data={f.backtest.trend} margin={{ top: 8, right: 8, left: 0, bottom: 0 }}>
                      <CartesianGrid stroke="currentColor" strokeOpacity={0.1} vertical={false} />
                      <XAxis dataKey="week" tickFormatter={(w: string) => fmtDate(w)} tick={{ fontSize: 10 }} tickLine={false} axisLine={false} interval="preserveStartEnd" />
                      <YAxis allowDecimals={false} tick={{ fontSize: 11 }} tickLine={false} axisLine={false} width={32} />
                      <RTooltip labelFormatter={(w) => `Week of ${fmtDate(String(w))}`} /><Legend wrapperStyle={{ fontSize: 12 }} />
                      <Bar name="False alarms" dataKey="false_alerts" fill="#f47230" maxBarSize={22} radius={[3, 3, 0, 0]} isAnimationActive={false} />
                      <Bar name="Missed surges" dataKey="missed_events" fill="#257de0" maxBarSize={22} radius={[3, 3, 0, 0]} isAnimationActive={false} />
                    </BarChart>
                  </ResponsiveContainer>
                </div>
              </div>
            </CardContent></Card>
        ) : (
          <Card><CardHeader><CardTitle>Predictions made so far, checked against reports received since</CardTitle><CardDescription>{f.live.note}</CardDescription></CardHeader>
            <CardContent className="space-y-4">
              <div className="rounded-lg border bg-muted/30 p-3 text-sm">
                {f.live.runs_considered} earlier analysis week(s) stored · <b>{f.live.evaluated}</b> predictions evaluated
                {f.live.pending_weeks.length > 0 && <> · <b>pending</b>: waiting for case data for the week after {f.live.pending_weeks.map((w) => fmtDate(w)).join(', ')} (upload it on the Data page and it appears here)</>}
                {f.live.skipped_incomplete > 0 && <> · {f.live.skipped_incomplete} skipped because the later report was incomplete</>}.
              </div>
              <EvalView ev={f.live} thr={thr} />
            </CardContent></Card>)}

        <Card><CardHeader><CardTitle>Changes to the forecasting system over time</CardTitle><CardDescription>A new version is recorded whenever the method, alert thresholds or data used change. Every analysis notes which version produced it.</CardDescription></CardHeader>
          <CardContent><Versions versions={f.versions} /></CardContent></Card>
      </>)}
    </div>
  )
}
