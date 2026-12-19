import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Play, RefreshCw } from 'lucide-react'
import { useEffect, useState } from 'react'
import { ErrorNote, PageHeader } from '@/components/bits'
import ScenarioBanner from '@/components/ScenarioBanner'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Skeleton } from '@/components/ui/skeleton'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { api } from '@/lib/api'
import { useAuth } from '@/lib/auth'
import type { PipelineRunRow, Thresholds } from '@/lib/types'
import { fmtDateTime } from '@/lib/viz'

const LABEL: Record<string, string> = { health_data_integration: 'Health Data Integration', weather_intelligence: 'Weather Intelligence', disease_surveillance_anomaly: 'Disease Surveillance + Anomaly Detection',
  hospital_readiness: 'Hospital Readiness', forecast_models: 'Forecast models (XGBoost)', disease_risk_prediction: 'Disease Risk Prediction', demand_forecasting: 'Healthcare Demand Forecasting',
  geospatial_intelligence: 'Geospatial Intelligence', resource_forecasting: 'Hospital Resource Forecasting (extends demand)', cross_check: 'Cross-checking agents', preventive_actions: 'Preventive Action', coordinator: 'Coordinator (writes to database)' }
const STAGE: Record<string, string> = { health_data_integration: '1', weather_intelligence: '2 ∥', disease_surveillance_anomaly: '2 ∥', hospital_readiness: '2 ∥', forecast_models: '3 ∥', disease_risk_prediction: '3 ∥', demand_forecasting: '3 ∥',
  geospatial_intelligence: '4 ∥', resource_forecasting: '4 ∥', cross_check: '5', preventive_actions: '6', coordinator: '7' }

function Thresh() {
  const { can } = useAuth()
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['thresholds'], queryFn: () => api.get<Thresholds>('/config/thresholds') })
  const [t, setT] = useState<Thresholds | null>(null)
  useEffect(() => { if (q.data) setT(structuredClone(q.data)) }, [q.data])
  const save = useMutation({ mutationFn: () => api.put<{ note: string }>('/config/thresholds', { detection: t!.detection, risk: t!.risk }), onSuccess: () => qc.invalidateQueries({ queryKey: ['thresholds'] }) })
  if (!t) return <Skeleton className="h-40" />
  const editable = can('dmho', 'admin')
  const F = ({ label, v, set, step = 0.1 }: { label: string; v: number; set: (n: number) => void; step?: number }) => (
    <label className="space-y-1 text-xs"><span className="block text-muted-foreground">{label}</span><Input type="number" step={step} value={v} disabled={!editable} onChange={(e) => set(Number(e.target.value))} className="h-8" /></label>)
  return (
    <Card>
      <CardHeader><CardTitle>Thresholds</CardTitle><CardDescription>Configurable anomaly and risk-level thresholds. Applied on the next pipeline run. Weights are fixed: evidence {Math.round(t.weights.evidence * 100)}%, weather {Math.round(t.weights.weather * 100)}% (gated by case evidence).</CardDescription></CardHeader>
      <CardContent className="space-y-3">
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-5">
          <F label="Anomaly z (watch)" v={t.detection.z_watch} set={(n) => setT({ ...t, detection: { ...t.detection, z_watch: n } })} />
          <F label="Anomaly z (alert)" v={t.detection.z_alert} set={(n) => setT({ ...t, detection: { ...t.detection, z_alert: n } })} />
          <F label="Min weekly cases" v={t.detection.min_cases} step={1} set={(n) => setT({ ...t, detection: { ...t.detection, min_cases: n } })} />
          <F label="Min ratio vs baseline" v={t.detection.min_ratio} set={(n) => setT({ ...t, detection: { ...t.detection, min_ratio: n } })} />
          <F label="Baseline window (wks)" v={t.detection.window_weeks} step={1} set={(n) => setT({ ...t, detection: { ...t.detection, window_weeks: n } })} />
        </div>
        <div className="grid grid-cols-3 gap-3 sm:max-w-md">
          <F label="Watch ≥" v={t.risk.watch} step={1} set={(n) => setT({ ...t, risk: { ...t.risk, watch: n } })} />
          <F label="High Alert ≥" v={t.risk.high} step={1} set={(n) => setT({ ...t, risk: { ...t.risk, high: n } })} />
          <F label="Critical ≥" v={t.risk.critical} step={1} set={(n) => setT({ ...t, risk: { ...t.risk, critical: n } })} />
        </div>
        {editable && <div className="flex items-center gap-3"><Button size="sm" disabled={save.isPending} onClick={() => save.mutate()}>Save thresholds</Button>{save.isSuccess && <span className="text-xs text-muted-foreground">Saved — applies on the next run.</span>}</div>}
        {save.error && <ErrorNote error={save.error} />}
      </CardContent>
    </Card>
  )
}

export default function AgentsPage() {
  const { can } = useAuth()
  const qc = useQueryClient()
  const latest = useQuery({ queryKey: ['pipeline-latest'], queryFn: () => api.get<{ running: boolean; latest: PipelineRunRow | null }>('/pipeline/latest'), refetchInterval: (q) => (q.state.data?.running ? 2000 : 30_000) })
  const runs = useQuery({ queryKey: ['pipeline-runs'], queryFn: () => api.get<PipelineRunRow[]>('/pipeline/runs') })
  const trigger = useMutation({ mutationFn: () => api.post('/pipeline/run'), onSuccess: () => qc.invalidateQueries({ queryKey: ['pipeline-latest'] }) })
  const running = latest.data?.running
  useEffect(() => { if (latest.data && !latest.data.running) { qc.invalidateQueries({ queryKey: ['pipeline-runs'] }) } }, [latest.data?.latest?.id, latest.data?.running, qc])
  const r = latest.data?.latest
  const max = Math.max(1, ...(r?.steps ?? []).map((s) => s.duration_ms))
  return (
    <div className="space-y-4">
      <ScenarioBanner />
      <PageHeader title="Agent pipeline" sub="Multi-agent analysis runs in the background on a schedule (every 6 h) — pages only read its cached results."
        right={can('dmho', 'admin') && <Button disabled={running || trigger.isPending} onClick={() => trigger.mutate()}>{running ? <RefreshCw data-icon="inline-start" className="animate-spin" /> : <Play data-icon="inline-start" />}{running ? 'Running…' : 'Run pipeline now'}</Button>} />
      {(latest.error || trigger.error) && <ErrorNote error={latest.error ?? trigger.error} />}
      <Card>
        <CardHeader><CardTitle>Latest run {r ? `#${r.id}` : ''}</CardTitle>
          <CardDescription>{r ? `${r.trigger} · data through week of ${r.as_of_week} · finished ${fmtDateTime(r.finished_at)} · ${r.duration_s}s` : 'No successful run yet.'} Stages marked ∥ run in parallel.</CardDescription></CardHeader>
        <CardContent className="space-y-2">
          {!r ? <Skeleton className="h-40" /> : r.steps?.map((s) => (
            <div key={s.agent} className="grid grid-cols-[2.5rem_minmax(0,1fr)] items-start gap-2 text-sm">
              <span className="rounded bg-muted px-1.5 py-0.5 text-center text-xs tabular-nums">{STAGE[s.agent] ?? ''}</span>
              <div><div className="flex items-center gap-2"><b>{LABEL[s.agent] ?? s.agent}</b><span className="text-xs text-muted-foreground tabular-nums">{s.duration_ms} ms</span></div>
                <div className="my-0.5 h-1 rounded-full bg-muted"><div className="h-1 rounded-full" style={{ width: `${Math.max(3, (s.duration_ms / max) * 100)}%`, background: 'var(--seq-550)' }} /></div>
                <div className="text-xs text-muted-foreground">{s.summary}</div></div>
            </div>))}
        </CardContent>
      </Card>
      {r?.summary?.model_card && (
        <Card><CardHeader><CardTitle>Forecast model card</CardTitle><CardDescription>One XGBoost model per disease category; error measured on the last 16 weeks held out from training, vs. “same as last week”.</CardDescription></CardHeader>
          <CardContent className="overflow-x-auto"><Table><TableHeader><TableRow><TableHead>Category</TableHead><TableHead className="text-right">Training rows</TableHead><TableHead className="text-right">Holdout MAE (cases/100k)</TableHead><TableHead className="text-right">Persistence MAE</TableHead><TableHead className="text-right">R² (log)</TableHead></TableRow></TableHeader>
            <TableBody>{Object.entries(r.summary.model_card).map(([k, v]) => <TableRow key={k}><TableCell className="font-medium">{k.replace('_', '-')}</TableCell><TableCell className="text-right tabular-nums">{v.train_rows}</TableCell><TableCell className="text-right tabular-nums">{v.mae_per_100k_model}</TableCell><TableCell className="text-right tabular-nums">{v.mae_per_100k_persistence}</TableCell><TableCell className="text-right tabular-nums">{v.r2_log ?? '—'}</TableCell></TableRow>)}</TableBody></Table></CardContent></Card>)}
      <Thresh />
      <Card><CardHeader><CardTitle>Run history</CardTitle></CardHeader>
        <CardContent className="overflow-x-auto">{!runs.data ? <Skeleton className="h-24" /> : (
          <Table><TableHeader><TableRow><TableHead>Run</TableHead><TableHead>Trigger</TableHead><TableHead>Status</TableHead><TableHead>Finished</TableHead><TableHead className="text-right">Duration</TableHead></TableRow></TableHeader>
            <TableBody>{runs.data.map((x) => <TableRow key={x.id}><TableCell>#{x.id}</TableCell><TableCell>{x.trigger}</TableCell><TableCell>{x.status}{x.error ? ` — ${x.error}` : ''}</TableCell><TableCell className="text-xs">{fmtDateTime(x.finished_at)}</TableCell><TableCell className="text-right tabular-nums">{x.duration_s ?? '—'} s</TableCell></TableRow>)}</TableBody></Table>)}</CardContent></Card>
    </div>
  )
}
