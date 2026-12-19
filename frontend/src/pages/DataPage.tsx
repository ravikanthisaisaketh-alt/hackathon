import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { AlertCircle, Download, FileUp, RefreshCw, Upload } from 'lucide-react'
import { useRef, useState } from 'react'
import { FreshnessBadge, ProvenanceBadge } from '@/components/badges'
import { ErrorNote, NativeSelect, PageHeader } from '@/components/bits'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Skeleton } from '@/components/ui/skeleton'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { ApiError, api } from '@/lib/api'
import { useAuth } from '@/lib/auth'
import type { FreshnessItem, IngestResult, Issue, RunRow } from '@/lib/types'
import { fmt, fmtDate, fmtDateTime } from '@/lib/viz'

const KINDS = [
  { value: 'cases', label: 'Weekly disease cases', roles: ['field_worker', 'dmho', 'admin'], hint: 'district, disease, week_start, cases — blank cases = report missing (not zero)' },
  { value: 'hospital_status', label: 'Hospital beds, staff & equipment', roles: ['dmho', 'admin'], hint: 'facility_code, as_of, beds/ICU/ventilators/staff counts' },
  { value: 'hospital_supplies', label: 'Medicines & supplies', roles: ['dmho', 'admin'], hint: 'facility_code, as_of, item, stock_units, avg_daily_use' },
]

function IssueTable({ issues, title }: { issues: Issue[]; title: string }) {
  if (!issues.length) return null
  return (
    <div>
      <h4 className="mb-1 text-sm font-medium">{title}</h4>
      <div className="max-h-56 overflow-auto rounded-lg border">
        <Table>
          <TableHeader><TableRow><TableHead className="w-16">Row</TableHead><TableHead className="w-32">Field</TableHead><TableHead>Message</TableHead></TableRow></TableHeader>
          <TableBody>{issues.map((i, n) => <TableRow key={n}><TableCell className="tabular-nums">{i.row ?? '—'}</TableCell><TableCell className="text-xs">{i.field ?? '—'}</TableCell><TableCell className="text-sm whitespace-normal">{i.message}</TableCell></TableRow>)}</TableBody>
        </Table>
      </div>
    </div>
  )
}

function UploadCard() {
  const { user } = useAuth()
  const qc = useQueryClient()
  const allowed = KINDS.filter((k) => user && k.roles.includes(user.role))
  const [kind, setKind] = useState(allowed[0]?.value ?? 'cases')
  const [file, setFile] = useState<File | null>(null)
  const [strict, setStrict] = useState(false)
  const [result, setResult] = useState<IngestResult | null>(null)
  const [fileErrors, setFileErrors] = useState<string[] | null>(null)
  const input = useRef<HTMLInputElement>(null)
  const meta = KINDS.find((k) => k.value === kind)!

  const run = useMutation({
    mutationFn: async (dry: boolean) => {
      const fd = new FormData()
      fd.append('file', file!); fd.append('dry_run', String(dry)); fd.append('strict', String(strict))
      return api.upload<IngestResult>(`/ingest/${kind}`, fd)
    },
    onMutate: () => { setResult(null); setFileErrors(null) },
    onSuccess: (r) => {
      setResult(r)
      if (!r.dry_run) { qc.invalidateQueries() }   // new data -> refresh every cached view
    },
    onError: (e) => setFileErrors(e instanceof ApiError ? (e.details.length ? e.details : [e.message]) : ['Upload failed']),
  })

  return (
    <Card>
      <CardHeader><CardTitle>Add data from a spreadsheet (CSV)</CardTitle><CardDescription>Check the file first (nothing is saved), then load it. Only totals are accepted — never information about individual patients.</CardDescription></CardHeader>
      <CardContent className="space-y-3">
        <div className="flex flex-wrap items-end gap-3">
          <label className="space-y-1 text-sm"><span className="block text-xs text-muted-foreground">Data type</span>
            <NativeSelect value={kind} onChange={(e) => { setKind(e.target.value); setResult(null); setFileErrors(null) }}>{allowed.map((k) => <option key={k.value} value={k.value}>{k.label}</option>)}</NativeSelect></label>
          <Button variant="outline" onClick={() => api.download(`/ingest/templates/${kind}`, `${kind}_template.csv`)}><Download data-icon="inline-start" />Template</Button>
        </div>
        <p className="text-xs text-muted-foreground">Columns: {meta.hint}.{user?.role === 'field_worker' && ` You can submit data for ${user.district ?? 'your district'} only.`}</p>
        <div className="flex flex-wrap items-center gap-3">
          <input ref={input} type="file" accept=".csv,text/csv" className="sr-only" id="csv" onChange={(e) => { setFile(e.target.files?.[0] ?? null); setResult(null); setFileErrors(null) }} />
          <Button variant="outline" onClick={() => input.current?.click()}><FileUp data-icon="inline-start" />{file ? file.name : 'Choose CSV file'}</Button>
          <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={strict} onChange={(e) => setStrict(e.target.checked)} />Strict (reject whole file if any row is invalid)</label>
        </div>
        <div className="flex gap-2">
          <Button variant="secondary" disabled={!file || run.isPending} onClick={() => run.mutate(true)}>Validate only</Button>
          <Button disabled={!file || run.isPending} onClick={() => run.mutate(false)}><Upload data-icon="inline-start" />{run.isPending ? 'Working…' : 'Validate & load'}</Button>
        </div>

        {fileErrors && (
          <div role="alert" className="space-y-1 rounded-lg border border-destructive/40 bg-destructive/10 p-3 text-sm">
            <div className="flex items-center gap-2 font-medium"><AlertCircle className="size-4" />File rejected — nothing was loaded</div>
            <ul className="list-disc pl-6">{fileErrors.map((e) => <li key={e}>{e}</li>)}</ul>
          </div>)}
        {result && (
          <div className="space-y-3" aria-live="polite">
            <div className="rounded-lg border bg-muted/40 p-3 text-sm">
              <div className="font-medium">{result.dry_run ? 'Validation only — nothing saved. ' : ''}{result.message}</div>
              <div className="mt-1 grid grid-cols-2 gap-x-6 gap-y-0.5 text-xs text-muted-foreground sm:grid-cols-4">
                <span>Rows read: <b className="text-foreground">{result.rows_received}</b></span><span>Accepted: <b className="text-foreground">{result.rows_accepted}</b></span>
                <span>Rejected: <b className="text-foreground">{result.rows_rejected}</b></span><span>New / updated: <b className="text-foreground">{result.inserted} / {result.updated}</b></span>
              </div>
            </div>
            <IssueTable issues={result.errors} title={`Errors (${result.error_count}) — these rows were not loaded`} />
            <IssueTable issues={result.warnings} title={`Warnings (${result.warning_count}) — loaded, but please review`} />
          </div>)}
      </CardContent>
    </Card>
  )
}

const STATUS_TEXT: Record<string, string> = { success: 'Success', partial: 'Partial', failed: 'Failed' }

export default function DataPage() {
  const { can } = useAuth()
  const qc = useQueryClient()
  const fr = useQuery({ queryKey: ['freshness'], queryFn: () => api.get<FreshnessItem[]>('/data/freshness'), refetchInterval: 60_000 })
  const runs = useQuery({ queryKey: ['runs'], queryFn: () => api.get<RunRow[]>('/data/runs?limit=15') })
  const refresh = useMutation({
    mutationFn: () => api.post<{ status: string; message: string }>('/weather/refresh'),
    onSettled: () => qc.invalidateQueries(),
  })

  return (
    <div className="space-y-4">
      <PageHeader title="Data & uploads" sub="Where every number comes from, how recent it is, and how to add more." />
      {fr.error && <ErrorNote error={fr.error} />}
      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        {!fr.data ? Array.from({ length: 4 }, (_, i) => <Skeleton key={i} className="h-36" />) : fr.data.map((f) => (
          <Card key={f.key} size="sm">
            <CardHeader><div className="flex items-start justify-between gap-2"><CardTitle className="text-sm">{f.label}</CardTitle><FreshnessBadge status={f.status} /></div>
              <CardDescription>{f.age ?? 'Never loaded'}</CardDescription></CardHeader>
            <CardContent className="space-y-1.5 text-xs text-muted-foreground">
              <ProvenanceBadge p={f.provenance} />
              <div>{f.detail}</div>
              <div>{fmt(f.records)} records · {f.cadence}</div>
              {f.last_updated && <div>Last fetched {fmtDateTime(f.last_updated)}</div>}
              {f.key === 'weather' && can('dmho', 'admin') && (
                <Button size="sm" variant="outline" className="mt-1" disabled={refresh.isPending} onClick={() => refresh.mutate()}>
                  <RefreshCw data-icon="inline-start" className={refresh.isPending ? 'animate-spin' : ''} />{refresh.isPending ? 'Refreshing…' : 'Refresh now'}</Button>)}
              {f.key === 'weather' && refresh.data && refresh.data.status !== 'success' && <div role="alert" className="text-foreground">Refresh failed: {refresh.data.message}</div>}
            </CardContent>
          </Card>))}
      </div>

      <UploadCard />

      <Card>
        <CardHeader><CardTitle>Recent updates</CardTitle><CardDescription>A record of every upload and automatic refresh</CardDescription></CardHeader>
        <CardContent className="overflow-x-auto">
          {!runs.data ? <Skeleton className="h-40" /> : (
            <Table>
              <TableHeader><TableRow><TableHead>When</TableHead><TableHead>Type</TableHead><TableHead>Source</TableHead><TableHead>By</TableHead><TableHead>Status</TableHead><TableHead className="text-right">Rows ok / rejected</TableHead><TableHead>Note</TableHead></TableRow></TableHeader>
              <TableBody>{runs.data.map((r) => (
                <TableRow key={r.id}><TableCell className="whitespace-nowrap text-xs">{fmtDateTime(r.started_at)}</TableCell><TableCell>{r.kind}</TableCell><TableCell className="max-w-48 truncate text-xs" title={r.source}>{r.source}</TableCell>
                  <TableCell className="text-xs">{r.user ?? 'system'}</TableCell><TableCell>{STATUS_TEXT[r.status] ?? r.status}</TableCell>
                  <TableCell className="text-right tabular-nums">{fmt(r.rows_accepted)} / {fmt(r.rows_rejected)}</TableCell><TableCell className="max-w-80 truncate text-xs text-muted-foreground" title={r.message ?? ''}>{r.message}</TableCell></TableRow>))}</TableBody>
            </Table>)}
        </CardContent>
      </Card>
      <p className="text-xs text-muted-foreground">Latest case week on file: {fmtDate(fr.data?.find((f) => f.key === 'cases')?.last_data_date)}</p>
    </div>
  )
}
