import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Download, FilePlus } from 'lucide-react'
import { useEffect, useState } from 'react'
import { CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip as RTooltip, XAxis, YAxis } from 'recharts'
import { RiskBadge } from '@/components/badges'
import { ErrorNote, NativeSelect, PageHeader, Stat } from '@/components/bits'
import { DataAsOfNote, Details, EmptyState } from '@/components/clarity'
import ScenarioBanner from '@/components/ScenarioBanner'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Skeleton } from '@/components/ui/skeleton'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { api } from '@/lib/api'
import { useAuth } from '@/lib/auth'
import type { Accuracy, ReportFull, ReportRow } from '@/lib/types'
import { CATEGORY_LABEL, SERIES, fmt, fmtDate, fmtDateTime, fmtPct } from '@/lib/viz'
import { LEVEL_LABEL, STATUS_COLOR, plainLevels } from '@/lib/labels'

function AccuracyBlock({ a }: { a: Accuracy }) {
  const cats = Object.keys(a.categories).filter((c) => (a.series[c] ?? []).some((p) => p.actual > 0))
  const [cat, setCat] = useState(cats[0] ?? 'vector_borne')
  const c = a.categories[cat]
  const pct = (x: number | null) => (x == null ? '—' : `${Math.round(x * 100)}%`)
  return (
    <Card>
      <CardHeader><CardTitle>How accurate were past predictions?</CardTitle><CardDescription>{a.method} {a.n_evaluations} district-weeks were checked. A “surge” means {a.surge_definition}. Surges happened in {pct(a.base_rate)} of checked weeks.</CardDescription></CardHeader>
      <CardContent className="space-y-4">
        <div className="flex items-center gap-2"><NativeSelect aria-label="Category" value={cat} onChange={(e) => setCat(e.target.value)}>{cats.map((k) => <option key={k} value={k}>{CATEGORY_LABEL[k as keyof typeof CATEGORY_LABEL]}</option>)}</NativeSelect>
          {c && <span className="text-xs text-muted-foreground">Typical forecast miss: {c.mae_model} cases a week, compared with {c.mae_persistence} if we had simply assumed “same as last week”{c.improvement_pct != null ? ` (${c.improvement_pct}% better)` : ''}</span>}</div>
        <div className="h-60" role="img" aria-label="Predicted versus actual weekly cases, state total">
          <ResponsiveContainer width="100%" height="100%">
            <LineChart data={(a.series[cat] ?? []).map((p) => ({ ...p, label: fmtDate(p.week).replace(/ \d{4}$/, '') }))} margin={{ top: 8, right: 12, left: -8, bottom: 0 }}>
              <CartesianGrid stroke="currentColor" strokeOpacity={0.1} vertical={false} /><XAxis dataKey="label" tick={{ fontSize: 11 }} tickLine={false} axisLine={false} /><YAxis tick={{ fontSize: 11 }} tickLine={false} axisLine={false} />
              <RTooltip /><Legend iconType="plainline" wrapperStyle={{ fontSize: 12 }} />
              <Line name="Reported (actual)" dataKey="actual" stroke={SERIES[0]} strokeWidth={2} dot={{ r: 3 }} /><Line name="Predicted a week earlier (forecast)" dataKey="predicted" stroke={SERIES[1]} strokeWidth={2} strokeDasharray="5 3" dot={{ r: 3 }} />
            </LineChart>
          </ResponsiveContainer>
        </div>
        <Table>
          <TableHeader><TableRow><TableHead>Warning level</TableHead><TableHead className="text-right">Correct warnings</TableHead><TableHead className="text-right">False alarms</TableHead><TableHead className="text-right">Missed surges</TableHead><TableHead className="text-right" title="Of the warnings raised, the share followed by a surge">Warnings that were right</TableHead><TableHead className="text-right" title="Of the surges that happened, the share that had a warning">Surges that were caught</TableHead></TableRow></TableHeader>
          <TableBody>{c && ([['Moderate Alert or higher', c.alert_watch_plus], ['High Alert or higher', c.alert_high_plus]] as const).map(([l, k]) => (
            <TableRow key={l}><TableCell>{l}</TableCell><TableCell className="text-right tabular-nums">{k.tp}</TableCell><TableCell className="text-right tabular-nums">{k.fp}</TableCell><TableCell className="text-right tabular-nums">{k.fn}</TableCell><TableCell className="text-right tabular-nums">{pct(k.precision)}</TableCell><TableCell className="text-right tabular-nums">{pct(k.recall)}</TableCell></TableRow>))}</TableBody>
        </Table>
        <p className="text-xs text-muted-foreground">Checked against simulated data: this shows the method works from start to finish, not how accurate it would be in the real world. Heat shows no result when the test period is out of season.</p>
      </CardContent>
    </Card>
  )
}

function ReportView({ id }: { id: number }) {
  const q = useQuery({ queryKey: ['report', id], queryFn: () => api.get<ReportFull>(`/reports/${id}`) })
  if (q.error) return <ErrorNote error={q.error} />
  const r = q.data
  if (!r) return <Skeleton className="h-96" />
  const c = r.content
  const file = (f: string) => `${r.kind}_report_${r.period.replace(/ /g, '_')}.${f}`
  return (
    <div className="space-y-4">
      <Card>
        <CardHeader>
          <div className="flex flex-wrap items-start justify-between gap-2">
            <div><CardTitle className="text-base">{r.title}</CardTitle><CardDescription>Reports for the week of {fmtDate(c.as_of_week)} · written {fmtDateTime(r.created_at)}</CardDescription></div>
            <div className="flex gap-2">{(['md', 'csv', 'html'] as const).map((f) => <Button key={f} variant="outline" size="sm" onClick={() => api.download(`/reports/${id}/download?format=${f}`, file(f))}><Download data-icon="inline-start" />{f === 'md' ? 'Markdown' : f.toUpperCase()}</Button>)}</div>
          </div>
        </CardHeader>
        <CardContent className="space-y-4">
          <DataAsOfNote d={(c as unknown as { data_as_of?: import('@/lib/types').DataAsOf }).data_as_of} />
          {c.scenario && <p className="rounded-md border border-dashed p-2 text-xs"><b>{c.scenario.name}.</b> Simulated storyline.</p>}
          <p className="text-sm font-medium">{plainLevels(c.headline)}</p>
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">{(['Critical', 'High Alert', 'Watch', 'Normal'] as const).map((l) => <Stat key={l} label={LEVEL_LABEL[l]} value={c.levels_now[l]} sub={`${c.levels_7d[l]} expected in 7 days`} className="border-l-4" />)}</div>
          <div>
            <h3 className="mb-1 text-sm font-medium">Districts needing most attention</h3>
            <Table><TableHeader><TableRow><TableHead>District</TableHead><TableHead>Now</TableHead><TableHead>Next 7 days</TableHead><TableHead>Why</TableHead></TableRow></TableHeader>
              <TableBody>{c.top_districts.map((t) => <TableRow key={t.district}><TableCell className="font-medium">{t.district}<div className="text-xs font-normal text-muted-foreground">{t.category}</div></TableCell>
                <TableCell><RiskBadge level={t.level} /></TableCell><TableCell><RiskBadge level={t.level_7d} /></TableCell>
                <TableCell className="whitespace-normal text-xs text-muted-foreground">{plainLevels(t.why.slice(0, 2).join(' · '))}</TableCell></TableRow>)}</TableBody></Table>
          </div>
          <div className="grid gap-4 md:grid-cols-2">
            <div><h3 className="mb-1 text-sm font-medium">Alerts</h3>
              <p className="text-xs text-muted-foreground">{c.alerts.open} active ({c.alerts.under_review} being double-checked, {c.alerts.escalated} escalated) · {c.alerts.opened_in_period} opened and {c.alerts.resolved_in_period} resolved in this period</p>
              <ul className="mt-1 space-y-1 text-xs">{c.alerts.list.slice(0, 6).map((a, i) => <li key={i} className="flex gap-2"><i className="mt-1 size-2.5 shrink-0 rounded-sm" style={{ background: STATUS_COLOR[a.level] }} />{plainLevels(a.headline)} — {a.status.replace('_', ' ')}{a.escalated ? ' (escalated)' : ''}</li>)}</ul></div>
            <div><h3 className="mb-1 text-sm font-medium">Action plans</h3>
              <p className="text-xs text-muted-foreground">{Object.entries(c.briefs.by_status).map(([k, v]) => `${v} ${({ proposed: 'waiting for a decision', approved: 'approved', modified: 'approved with changes', rejected: 'rejected', executed: 'carried out' } as Record<string, string>)[k] ?? k}`).join(' · ') || 'none'} · {c.briefs.decisions_in_period} decision(s) in this period</p>
              <ul className="mt-1 space-y-1 text-xs">{c.briefs.pending_approval.slice(0, 5).map((b, i) => <li key={i}>Waiting for a decision (priority {b.priority}): {b.district} — {b.title}</li>)}</ul></div>
          </div>
          <div className="grid gap-4 md:grid-cols-2">
            <div><h3 className="mb-1 text-sm font-medium">Quality of the reports received</h3>
              <p className="text-xs text-muted-foreground">{c.data_quality.mean_completeness_8w == null ? 'Completeness unknown' : `Over the last 8 weeks, ${fmtPct(c.data_quality.mean_completeness_8w * 100)} of expected reports arrived`} · no report yet this week: {c.data_quality.missing_latest_report.join(', ') || 'none'}</p>
              <ul className="mt-1 list-disc space-y-1 pl-4 text-xs">{c.data_quality.notable.slice(0, 5).map((n, i) => <li key={i}>{n}</li>)}</ul></div>
            <div><h3 className="mb-1 text-sm font-medium">Expected hospital demand</h3>
              {c.demand.districts_with_gap.length === 0 ? <p className="text-xs text-muted-foreground">No district is expected to run short.</p> : <ul className="space-y-1 text-xs">{c.demand.districts_with_gap.map((d) => <li key={d.district}><b>{d.district}</b>: {({ shortfall: 'may run short', watch: 'under pressure' } as Record<string, string>)[d.gap] ?? d.gap}, about {fmt(d.projected_occupancy_pct, 0)}% of beds in use next week (estimate){d.short_items.length ? `, short of ${d.short_items.join(', ')}` : ''}</li>)}</ul>}</div>
          </div>
          {c.week_over_week && c.week_over_week.length > 0 && <div><h3 className="mb-1 text-sm font-medium">Changes since last week</h3><ul className="text-xs">{c.week_over_week.map((w) => <li key={w.district}>{w.district}: {LEVEL_LABEL[w.was as keyof typeof LEVEL_LABEL] ?? w.was} → <b>{LEVEL_LABEL[w.now as keyof typeof LEVEL_LABEL] ?? w.now}</b></li>)}</ul></div>}
          <details className="text-xs"><summary className="cursor-pointer font-medium">How this report was produced (technical)</summary><ul className="mt-1 space-y-1">{c.pipeline_trace.map((s) => <li key={s.agent}><b>{s.agent}</b>: <span className="text-muted-foreground">{s.summary}</span></li>)}</ul></details>
        </CardContent>
      </Card>
      {c.accuracy && <Details title={<span className="text-sm font-medium">How accurate were past predictions?</span>}><AccuracyBlock a={c.accuracy} /></Details>}
    </div>
  )
}

export default function ReportsPage() {
  const { can } = useAuth()
  const qc = useQueryClient()
  const list = useQuery({ queryKey: ['reports'], queryFn: () => api.get<ReportRow[]>('/reports') })
  const [sel, setSel] = useState<number | null>(null)
  const [kind, setKind] = useState('')
  const [month, setMonth] = useState('')
  const shown = (list.data ?? []).filter((r) => (!kind || r.kind === kind) && (!month || r.created_at.slice(0, 7) === month))
  const months = [...new Set((list.data ?? []).map((r) => r.created_at.slice(0, 7)))]
  useEffect(() => { if (shown.length && (sel == null || !shown.some((r) => r.id === sel))) setSel(shown[0].id) }, [shown, sel])
  const gen = useMutation({ mutationFn: (kind: 'daily' | 'weekly') => api.post<{ id: number }>('/reports/generate', { kind }), onSuccess: (r) => { qc.invalidateQueries({ queryKey: ['reports'] }); setSel(r.id) } })
  return (
    <div>
      <ScenarioBanner />
      <PageHeader title="Reports" sub="Daily and weekly summaries. Download as Markdown, CSV or a printable page."
        right={can('dmho', 'admin') && <div className="flex gap-2">{(['daily', 'weekly'] as const).map((k) => <Button key={k} variant="outline" size="sm" disabled={gen.isPending} onClick={() => gen.mutate(k)}><FilePlus data-icon="inline-start" />{gen.isPending && gen.variables === k ? 'Generating…' : `Generate ${k}`}</Button>)}</div>} />
      {gen.error && <ErrorNote error={gen.error} />}
      <div className="grid items-start gap-4 lg:grid-cols-[280px_minmax(0,1fr)]">
        <Card size="sm"><CardHeader><CardTitle>Reports</CardTitle>
            <div className="flex flex-wrap gap-2"><NativeSelect aria-label="Report type" value={kind} onChange={(e) => setKind(e.target.value)}><option value="">All types</option><option value="daily">Daily</option><option value="weekly">Weekly</option></NativeSelect>
              <NativeSelect aria-label="Month" value={month} onChange={(e) => setMonth(e.target.value)}><option value="">Any month</option>{months.map((m) => <option key={m} value={m}>{new Date(m + '-01T00:00:00').toLocaleDateString('en-IN', { month: 'long', year: 'numeric' })}</option>)}</NativeSelect></div></CardHeader>
          <CardContent className="space-y-1">{!list.data ? <Skeleton className="h-32" /> : shown.length === 0 ? <EmptyState title="No reports">{list.data.length ? 'No report matches these filters.' : 'Reports appear after the analysis runs.'}</EmptyState> : shown.map((r) => (
            <button key={r.id} type="button" onClick={() => setSel(r.id)} aria-current={sel === r.id} className={`w-full rounded-md px-2 py-1.5 text-left text-sm hover:bg-muted ${sel === r.id ? 'bg-muted' : ''}`}>
              <div className="font-medium">{r.kind === 'daily' ? 'Daily' : 'Weekly'} · {r.period}</div><div className="line-clamp-2 text-xs text-muted-foreground">{plainLevels(r.headline)}</div></button>))}</CardContent></Card>
        <div className="min-w-0">{sel ? <ReportView id={sel} /> : null}</div>
      </div>
    </div>
  )
}
