import { AlertTriangle, CheckCircle2, ChevronDown, ChevronUp, CircleHelp, Minus, Plus, Info } from 'lucide-react'
import { useState } from 'react'
import { Link } from 'react-router-dom'
import { Bar, BarChart, Cell, CartesianGrid, LabelList, Legend, ResponsiveContainer, Tooltip as RTooltip, XAxis, YAxis } from 'recharts'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import type { Confidence, Evidence } from '@/lib/types'
import { LEVEL_LABEL, STATUS_COLOR, STATUS_ORDER, plainLevels, type Status } from '@/lib/labels'

const CONF_STYLE = { High: { color: '#0aac23', Icon: CheckCircle2 }, Medium: { color: '#fbb315', Icon: AlertTriangle }, Low: { color: '#dc3c3d', Icon: CircleHelp } } as const

/** Computed (not model-generated) confidence in the answer. Icon + label + percentage, never color alone. */
export function ConfidenceBadge({ c }: { c: Confidence }) {
  const [open, setOpen] = useState(false)
  const { color, Icon } = CONF_STYLE[c.level]
  return (
    <div className="text-xs">
      <button type="button" onClick={() => setOpen(!open)} aria-expanded={open} className="inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 font-medium hover:bg-background/60" style={{ borderColor: `${color}66`, background: `${color}1f` }}>
        <span style={{ color }} className="flex"><Icon className="size-3.5" /></span>How reliable is this? {c.level} ({Math.round(c.score * 100)}%)
        {open ? <ChevronUp className="size-3" /> : <ChevronDown className="size-3" />}
      </button>
      {open && (
        <ul className="mt-1.5 space-y-1 rounded-md border bg-background/70 p-2">
          {c.reasons.map((r, i) => (
            <li key={i} className="flex items-start gap-1.5">{r.effect === '+' ? <Plus className="mt-0.5 size-3 shrink-0" /> : r.effect === '-' ? <Minus className="mt-0.5 size-3 shrink-0" /> : <Info className="mt-0.5 size-3 shrink-0" />}<span>{r.text}</span></li>))}
          <li className="pl-4 text-[11px] text-muted-foreground">Worked out from how recent and complete the data is and how uncertain the forecast is — not written by the AI model.</li>
        </ul>)}
    </div>
  )
}

export function EvidenceView({ e }: { e: Evidence }) {
  return (
    <figure className="rounded-lg border bg-background p-2.5 text-foreground">
      <figcaption className="mb-1.5 flex flex-wrap items-baseline justify-between gap-2 text-xs"><b className="font-medium">{e.title}</b><span className="text-muted-foreground">{e.unit}</span></figcaption>
      {(e.kind === 'bar' || e.kind === 'stacked') && e.data && (
        <div style={{ height: Math.max(120, e.data.length * 30 + 40) }} role="img" aria-label={e.title}>
          <ResponsiveContainer width="100%" height="100%">
            <BarChart data={e.data.map((d) => ({ ...d, value2: e.kind === 'stacked' ? Math.max(d.value2 ?? 0, 0.01) : d.value2, text: e.kind === 'bar' ? `${d.status === 'insufficient' ? 'Insufficient data' : d.level ? LEVEL_LABEL[d.level] : ''}` : `${(d.value + (d.value2 ?? 0)).toFixed(0)}%` }))} layout="vertical" margin={{ top: 2, right: e.kind === 'bar' ? 90 : 40, left: 8, bottom: 0 }}>
              <CartesianGrid stroke="currentColor" strokeOpacity={0.1} horizontal={false} />
              <XAxis type="number" tick={{ fontSize: 10 }} tickLine={false} axisLine={false} allowDecimals={false} tickFormatter={(v: number) => String(Math.round(v))} domain={e.kind === 'bar' ? [0, 100] : [0, (m: number) => Math.ceil(m / 10) * 10 + 10]} />
              <YAxis type="category" dataKey="label" width={130} interval={0} tick={{ fontSize: 11 }} tickLine={false} axisLine={false} />
              <RTooltip formatter={(v, n) => [`${v}${e.kind === 'stacked' ? '%' : ''}`, n]} />
              {e.kind === 'bar' ? (
                <Bar name="Risk (0–100)" dataKey="value" radius={[0, 3, 3, 0]}>
                  {e.data.map((d, i) => <Cell key={i} fill={d.status === 'insufficient' ? STATUS_COLOR.Insufficient : d.level ? STATUS_COLOR[d.level] : '#257de0'} />)}
                  <LabelList dataKey="text" position="right" style={{ fontSize: 11 }} />
                </Bar>
              ) : (<>
                <Legend wrapperStyle={{ fontSize: 11 }} />
                <Bar name="Occupied now" dataKey="value" stackId="s" fill="#257de0" />
                <Bar name="Projected surge (assumption-driven)" dataKey="value2" stackId="s" fill="#f47230" radius={[0, 3, 3, 0]}><LabelList dataKey="text" position="right" style={{ fontSize: 11 }} /></Bar>
              </>)}
            </BarChart>
          </ResponsiveContainer>
        </div>)}
      {e.kind === 'bar' && e.data?.some((d) => d.level) && <div className="mt-1 flex flex-wrap gap-x-3 text-[11px] text-muted-foreground">{STATUS_ORDER.map((l: Status) => <span key={l} className="inline-flex items-center gap-1"><i className="size-2.5 rounded-sm" style={{ background: STATUS_COLOR[l] }} />{LEVEL_LABEL[l]}</span>)}</div>}
      {e.kind === 'table' && e.columns && e.rows && (
        <div className="max-h-64 overflow-auto"><Table>
          <TableHeader><TableRow>{e.columns.map((c) => <TableHead key={c} className="text-xs">{plainLevels(c)}</TableHead>)}</TableRow></TableHeader>
          <TableBody>{e.rows.slice(0, 10).map((r, i) => <TableRow key={i}>{r.map((v, j) => <TableCell key={j} className="whitespace-normal py-1 text-xs">{plainLevels(String(v))}</TableCell>)}</TableRow>)}</TableBody>
        </Table></div>)}
      <div className="mt-1.5 text-[11px] text-muted-foreground">Where this comes from: <Link to={e.link} className="underline underline-offset-2">{e.source}</Link></div>
    </figure>
  )
}

const BASIS_STYLE: Record<string, string> = { Reported: 'border-emerald-600/40 bg-emerald-600/10', Assessment: 'border-sky-600/40 bg-sky-600/10', Estimate: 'border-amber-500/50 bg-amber-500/10', Mixed: 'border-violet-500/40 bg-violet-500/10', 'Self-check': 'border-slate-500/40 bg-slate-500/10' }
const BASIS_NAME: Record<string, string> = { Reported: 'Reported fact', Assessment: 'Assessment', Estimate: 'Estimate', Mixed: 'Reported + estimate', 'Self-check': 'Self-check' }

/** What kind of statement each part of an answer is: a reported fact, an assessment of reported data, or an estimate. */
export function BasisChips({ basis }: { basis?: { id: string; title: string; kind: string; note: string }[] }) {
  if (!basis || basis.length === 0) return null
  return (
    <div className="space-y-1 text-[11px]">
      <div className="text-muted-foreground">What kind of information is this?</div>
      <ul className="flex flex-wrap gap-1.5">{basis.map((b) => <li key={b.id} title={b.note} className={`rounded-full border px-2 py-0.5 ${BASIS_STYLE[b.kind] ?? ''}`}><b className="font-medium">{BASIS_NAME[b.kind] ?? b.kind}</b>: {b.title.replace(/ \(.*\)$/, '')}</li>)}</ul>
      <div className="text-muted-foreground">Reported facts are numbers as submitted. Assessments are judged from them. Estimates look ahead and depend on assumptions.</div>
    </div>)
}
