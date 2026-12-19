import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Bot, ClipboardList, Info, Send, Trash2, TriangleAlert, User as UserIcon } from 'lucide-react'
import { Fragment, useEffect, useRef, useState, type ReactNode } from 'react'
import { BasisChips, ConfidenceBadge, EvidenceView } from '@/components/AnswerExtras'
import { DataAsOfNote } from '@/components/clarity'
import { PageHeader } from '@/components/bits'
import ScenarioBanner, { useMeta } from '@/components/ScenarioBanner'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'
import { api } from '@/lib/api'
import type { AskResult } from '@/lib/types'

interface Msg { role: 'user' | 'assistant'; content: string; meta?: AskResult }

/** Tiny safe renderer: **bold**, "- " bullets, paragraphs. Never uses innerHTML. */
function Md({ text }: { text: string }) {
  const inline = (s: string): ReactNode[] => s.split(/(\*\*[^*]+\*\*)/g).map((p, i) => (p.startsWith('**') && p.endsWith('**') ? <b key={i}>{p.slice(2, -2)}</b> : <Fragment key={i}>{p}</Fragment>))
  const out: ReactNode[] = []
  let list: string[] = []
  const flush = () => { if (list.length) { out.push(<ul key={`l${out.length}`} className="my-1 list-disc space-y-0.5 pl-5">{list.map((l, i) => <li key={i}>{inline(l)}</li>)}</ul>); list = [] } }
  text.split('\n').forEach((line) => {
    const m = line.match(/^\s*(?:[-*]|\d+\.)\s+(.*)$/)
    if (m) list.push(m[1]); else { flush(); if (line.trim()) out.push(<p key={`p${out.length}`} className="my-1">{inline(line)}</p>) }
  })
  flush()
  return <>{out}</>
}

export default function AskPage() {
  const meta = useMeta()
  const sugg = useQuery({ queryKey: ['ask-sugg'], queryFn: () => api.get<string[]>('/ask/suggestions'), staleTime: Infinity })
  const qc = useQueryClient()
  const [msgs, setMsgs] = useState<Msg[]>([])
  // your conversation is saved on the server, so it is still here after a refresh or on another device
  const hist = useQuery({ queryKey: ['ask-history'], queryFn: () => api.get<Array<{ role: 'user' | 'assistant'; content: string; meta: AskResult | null }>>('/ask/history'), staleTime: Infinity })
  const loaded = useRef(false)
  useEffect(() => { if (hist.data && !loaded.current) { loaded.current = true; setMsgs(hist.data.map((m) => ({ role: m.role, content: m.content, meta: m.meta ? ({ ...m.meta, answer: m.content } as AskResult) : undefined }))) } }, [hist.data])
  const clear = useMutation({ mutationFn: () => api.delete('/ask/history'), onSuccess: () => { setMsgs([]); qc.invalidateQueries({ queryKey: ['ask-history'] }) } })
  const [text, setText] = useState('')
  const end = useRef<HTMLDivElement>(null)
  const ask = useMutation({
    mutationFn: (q: string) => api.post<AskResult>('/ask', { question: q }),
    onSuccess: (r) => setMsgs((m) => [...m, { role: 'assistant', content: r.answer, meta: r }]),
    onError: (e) => setMsgs((m) => [...m, { role: 'assistant', content: `Sorry — ${(e as Error).message}` }]),
  })
  const brief = useMutation({
    mutationFn: () => api.get<AskResult>(`/ask/briefing?ai=${meta.data?.llm.available ? 'true' : 'false'}`),
    onSuccess: (r) => setMsgs((m) => [...m, { role: 'assistant', content: r.answer, meta: r }]),
    onError: (e) => setMsgs((m) => [...m, { role: 'assistant', content: `Sorry — ${(e as Error).message}` }]),
  })
  useEffect(() => { end.current?.scrollIntoView({ behavior: 'smooth', block: 'end' }) }, [msgs, ask.isPending, brief.isPending])
  const send = (q: string) => { const t = q.trim(); if (!t || ask.isPending || brief.isPending) return; setMsgs((m) => [...m, { role: 'user', content: t }]); setText(''); ask.mutate(t) }

  return (
    <div>
      <ScenarioBanner />
      <PageHeader title="Ask AI" sub="Ask a question in plain words. Answers use only the stored analysis and say clearly when there is not enough data."
        right={<div className="flex items-center gap-2">{msgs.length > 0 && <Button variant="outline" size="sm" disabled={clear.isPending} onClick={() => { if (confirm('Clear your saved conversation?')) clear.mutate() }}><Trash2 data-icon="inline-start" />Clear conversation</Button>}{meta.data && <span className="rounded-md border border-dashed px-2 py-1 text-xs" title={meta.data.llm.available ? 'An AI model writes the wording; every figure comes from the stored data.' : 'No AI model is connected, so answers are read directly from the stored analysis.'}>{meta.data.llm.available ? 'AI model connected' : 'Basic mode (no AI model connected)'}</span>}</div>} />
      <Card className="mx-auto max-w-4xl">
        <CardContent className="flex min-h-[60vh] flex-col gap-3">
          <div className="flex-1 space-y-3" aria-live="polite">
            {msgs.length === 0 && (
              <div className="space-y-3 py-6 text-center">
                <Bot className="mx-auto size-8 text-muted-foreground" />
                <p className="text-sm text-muted-foreground">Ask about risk by disease, hospital bed or medicine shortages, redistribution, alerts, data quality or what to do next.</p>
                <Button variant="secondary" disabled={brief.isPending} onClick={() => brief.mutate()}><ClipboardList data-icon="inline-start" />Generate situation briefing</Button>
                <div className="flex flex-wrap justify-center gap-2">{sugg.data?.map((s) => <button key={s} type="button" onClick={() => send(s)} className="rounded-full border px-3 py-1 text-xs hover:bg-muted">{s}</button>)}</div>
              </div>)}
            {msgs.map((m, i) => (
              <div key={i} className={`flex gap-2 ${m.role === 'user' ? 'justify-end' : ''}`}>
                {m.role === 'assistant' && <Bot className="mt-1 size-5 shrink-0 text-muted-foreground" />}
                <div className={m.role === 'user' ? 'max-w-[85%]' : 'min-w-0 max-w-full flex-1 space-y-2'}>
                  <div className={`rounded-xl px-3 py-2 text-sm ${m.role === 'user' ? 'bg-primary text-primary-foreground' : 'bg-muted'}`}>
                    {m.meta?.interpreted && <div className="mb-1 text-[11px] text-muted-foreground">{m.meta.interpreted}</div>}
                    {m.meta?.insufficient && <div className="mb-1 flex items-center gap-1.5 text-xs font-medium"><Info className="size-4" aria-hidden />Not enough data</div>}
                    <Md text={m.content} />
                    {m.meta?.data_gaps && m.meta.data_gaps.length > 0 && <div className="mt-2 rounded-md border border-dashed bg-background/60 p-2 text-xs"><div className="mb-0.5 flex items-center gap-1 font-medium"><TriangleAlert className="size-3.5" aria-hidden />Gaps in the data</div><ul className="list-disc pl-4">{m.meta.data_gaps.map((g) => <li key={g}>{g}</li>)}</ul></div>}
                    {m.meta && <div className="mt-2 space-y-1.5 border-t border-foreground/10 pt-2 text-[11px] text-muted-foreground">
                      <DataAsOfNote d={m.meta.data_as_of} />
                      {m.meta.notice && <div>{m.meta.notice}</div>}</div>}
                  </div>
                  {m.meta?.confidence && !m.meta.insufficient && <ConfidenceBadge c={m.meta.confidence} />}
                  {m.meta?.basis && !m.meta.insufficient && <BasisChips basis={m.meta.basis} />}
                  {m.meta?.evidence?.map((e, k) => <EvidenceView key={`${k}-${e.id}`} e={e} />)}
                  {m.meta?.references && m.meta.references.length > 0 && <div className="text-[11px] text-muted-foreground">Based on: {m.meta.references.map((r) => r.label).join(' · ')}</div>}
                  {m.meta?.followups && i === msgs.length - 1 && <div className="flex flex-wrap gap-2">{m.meta.followups.map((f) => <button key={f} type="button" onClick={() => send(f)} className="rounded-full border px-3 py-1 text-xs hover:bg-muted">{f}</button>)}</div>}
                </div>
                {m.role === 'user' && <UserIcon className="mt-1 size-5 shrink-0 text-muted-foreground" />}
              </div>))}
            {(ask.isPending || brief.isPending) && <div className="text-sm text-muted-foreground">{brief.isPending ? 'Preparing the briefing…' : 'Thinking…'}</div>}
            <div ref={end} />
          </div>
          <form onSubmit={(e) => { e.preventDefault(); send(text) }} className="flex gap-2">
            {msgs.length > 0 && <Button type="button" variant="outline" size="lg" disabled={brief.isPending} onClick={() => brief.mutate()} title="Generate a situation briefing"><ClipboardList data-icon="inline-start" />Briefing</Button>}
            <input aria-label="Your question" value={text} onChange={(e) => setText(e.target.value)} maxLength={1000} placeholder="e.g. Which districts have the highest dengue risk this week?" className="h-9 flex-1 rounded-lg border bg-background px-3 text-sm outline-none focus-visible:ring-3 focus-visible:ring-ring/50" />
            <Button type="submit" size="lg" disabled={ask.isPending || !text.trim()}><Send data-icon="inline-start" />Ask</Button>
          </form>
          <p className="text-[11px] text-muted-foreground">Answers use simulated case and hospital data and are decision support only. If the data cannot support an answer, it will say so instead of guessing. Only district-level totals are shared with the AI model — never personal or patient data.</p>
        </CardContent>
      </Card>
    </div>
  )
}
