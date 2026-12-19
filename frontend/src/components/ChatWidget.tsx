import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Bot, ExternalLink, MessageCircle, Send, Trash2, X } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { Link, useLocation } from 'react-router-dom'
import { BasisChips, ConfidenceBadge, EvidenceView } from '@/components/AnswerExtras'
import { DataAsOfNote } from '@/components/clarity'
import { Md } from '@/components/Md'
import { Button } from '@/components/ui/button'
import { api } from '@/lib/api'
import type { AskResult } from '@/lib/types'

interface Msg { role: 'user' | 'assistant'; content: string; meta?: AskResult }
type Hist = Array<{ role: 'user' | 'assistant'; content: string; meta: AskResult | null }>

const HELLO = ['Hello', 'Which districts need attention today?', 'What is dengue and how is it prevented?', 'Which hospitals may run short of beds?']

/** Floating assistant available on every page. Same server-side conversation (and memory) as the Ask AI page. */
export default function ChatWidget() {
  const loc = useLocation()
  const qc = useQueryClient()
  const [open, setOpen] = useState(false)
  const [text, setText] = useState('')
  const [local, setLocal] = useState<Msg[]>([])          // messages sent in this session, shown until the saved history catches up
  const end = useRef<HTMLDivElement>(null)
  const hist = useQuery({ queryKey: ['ask-history'], queryFn: () => api.get<Hist>('/ask/history'), enabled: open, staleTime: Infinity })
  const saved: Msg[] = (hist.data ?? []).map((m) => ({ role: m.role, content: m.content, meta: m.meta ? ({ ...m.meta, answer: m.content } as AskResult) : undefined }))
  const msgs = [...saved, ...local]
  const page = loc.pathname.replace(/^\/+|\/+$/g, '')
  const ask = useMutation({
    mutationFn: (q: string) => api.post<AskResult>('/ask', { question: q, page }),
    onSuccess: (r) => setLocal((m) => [...m, { role: 'assistant', content: r.answer, meta: r }]),
    onError: (e) => setLocal((m) => [...m, { role: 'assistant', content: `Sorry — ${(e as Error).message}` }]),
  })
  const clear = useMutation({ mutationFn: () => api.delete('/ask/history'), onSuccess: () => { setLocal([]); qc.setQueryData(['ask-history'], []) } })
  useEffect(() => { if (open) end.current?.scrollIntoView({ block: 'end' }) }, [open, msgs.length, ask.isPending])
  useEffect(() => { if (!open) return; const k = (e: KeyboardEvent) => { if (e.key === 'Escape') setOpen(false) }; window.addEventListener('keydown', k); return () => window.removeEventListener('keydown', k) }, [open])
  if (loc.pathname === '/ask') return null                 // the full Ask AI page already is the chat
  const send = (q: string) => { const t = q.trim(); if (!t || ask.isPending) return; setLocal((m) => [...m, { role: 'user', content: t }]); setText(''); ask.mutate(t) }
  const last = msgs[msgs.length - 1]

  return (
    <>
      {!open && (
        <button type="button" onClick={() => setOpen(true)} aria-label="Open the assistant chat" title="Chat with the assistant"
          className="fixed right-4 bottom-4 z-[1100] grid size-14 place-items-center rounded-full bg-primary text-primary-foreground shadow-lg transition-transform hover:scale-105 focus-visible:ring-3 focus-visible:ring-ring/50 md:right-6 md:bottom-6">
          <MessageCircle className="size-6" aria-hidden />
        </button>)}
      {open && (
        <section role="dialog" aria-label="Assistant chat" className="fixed inset-x-2 bottom-2 z-[1100] flex h-[min(34rem,calc(100svh-1rem))] flex-col overflow-hidden rounded-2xl border bg-background shadow-2xl sm:inset-x-auto sm:right-4 sm:bottom-4 sm:w-[32rem] md:right-6 md:bottom-6">
          <header className="flex items-center gap-2 border-b bg-primary px-3 py-2.5 text-primary-foreground">
            <Bot className="size-5" aria-hidden />
            <div className="min-w-0 flex-1"><div className="text-sm font-semibold leading-tight">Health Watch assistant</div><div className="text-[11px] opacity-80">Ask about any district or anything on this page</div></div>
            <Link to="/ask" onClick={() => setOpen(false)} className="rounded-md p-1.5 hover:bg-white/15" aria-label="Open full page" title="Open full page"><ExternalLink className="size-4" /></Link>
            {msgs.length > 0 && <button type="button" className="rounded-md p-1.5 hover:bg-white/15" aria-label="Clear conversation" title="Clear conversation" onClick={() => { if (confirm('Clear your saved conversation?')) clear.mutate() }}><Trash2 className="size-4" /></button>}
            <button type="button" className="rounded-md p-1.5 hover:bg-white/15" aria-label="Close chat" onClick={() => setOpen(false)}><X className="size-4" /></button>
          </header>
          <div className="flex-1 space-y-3 overflow-y-auto p-3" aria-live="polite">
            {msgs.length === 0 && !hist.isLoading && (
              <div className="space-y-3 py-4 text-center">
                <Bot className="mx-auto size-8 text-muted-foreground" aria-hidden />
                <p className="text-sm text-muted-foreground">Hi! Say hello, or ask about any district, hospitals, alerts or what to do next. I remember our conversation.</p>
                <div className="flex flex-wrap justify-center gap-2">{HELLO.map((s) => <button key={s} type="button" onClick={() => send(s)} className="rounded-full border px-3 py-1 text-xs hover:bg-muted">{s}</button>)}</div>
              </div>)}
            {msgs.map((m, i) => (
              <div key={i} className={m.role === 'user' ? 'flex justify-end' : 'min-w-0'}>
                <div className={`max-w-[92%] rounded-2xl px-3 py-2 text-sm ${m.role === 'user' ? 'bg-primary text-primary-foreground' : 'bg-muted'}`}>
                  <Md text={m.content} />
                  {m.meta?.data_gaps && m.meta.data_gaps.length > 0 && <div className="mt-2 rounded-md border border-dashed bg-background/60 p-2 text-xs"><div className="mb-0.5 font-medium">Gaps in the data</div><ul className="list-disc pl-4">{m.meta.data_gaps.map((g) => <li key={g}>{g}</li>)}</ul></div>}
                  {m.role === 'assistant' && m.meta && !m.meta.chat && (
                    <div className="mt-2 space-y-1.5 border-t border-foreground/10 pt-2 text-[11px] text-muted-foreground">
                      <DataAsOfNote d={m.meta.data_as_of} />
                      {m.meta.confidence && !m.meta.insufficient && <ConfidenceBadge c={m.meta.confidence} />}
                      {m.meta.notice && <div>{m.meta.notice}</div>}
                    </div>)}
                </div>
                {m.role === 'assistant' && m.meta && !m.meta.chat && !m.meta.insufficient && (
                  <div className="mt-2 max-w-full space-y-2">
                    {m.meta.basis && <BasisChips basis={m.meta.basis} />}
                    {m.meta.evidence?.map((e, k) => <EvidenceView key={`${k}-${e.id}`} e={e} />)}
                    {m.meta.references && m.meta.references.length > 0 && <div className="text-[11px] text-muted-foreground">Based on: {m.meta.references.map((r) => r.label).join(' · ')}</div>}
                  </div>)}
              </div>))}
            {ask.isPending && <div className="text-sm text-muted-foreground">Thinking…</div>}
            {last?.role === 'assistant' && last.meta?.followups && !ask.isPending && <div className="flex flex-wrap gap-2">{last.meta.followups.slice(0, 3).map((f) => <button key={f} type="button" onClick={() => send(f)} className="rounded-full border px-3 py-1 text-xs hover:bg-muted">{f}</button>)}</div>}
            <div ref={end} />
          </div>
          <form onSubmit={(e) => { e.preventDefault(); send(text) }} className="flex gap-2 border-t p-2.5">
            <input aria-label="Message the assistant" value={text} onChange={(e) => setText(e.target.value)} maxLength={1000} placeholder="Type a message…" autoFocus
              className="h-10 min-w-0 flex-1 rounded-lg border bg-background px-3 text-sm outline-none focus-visible:ring-3 focus-visible:ring-ring/50" />
            <Button type="submit" size="lg" disabled={ask.isPending || !text.trim()} aria-label="Send"><Send data-icon="inline-start" />Send</Button>
          </form>
        </section>)}
    </>
  )
}
