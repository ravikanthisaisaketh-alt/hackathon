import { useQuery } from '@tanstack/react-query'
import { Building2, MapPin, Search } from 'lucide-react'
import { useEffect, useMemo, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { api } from '@/lib/api'
import type { Facility } from '@/lib/types'

type District = { id: number; name: string; region: string }
type Hit = { key: string; kind: 'district' | 'hospital'; label: string; sub: string; to: string }

/** Find any district or hospital by name. Works from every page; results come from the live district and facility lists. */
export default function GlobalSearch() {
  const nav = useNavigate()
  const [q, setQ] = useState('')
  const [open, setOpen] = useState(false)
  const [active, setActive] = useState(0)
  const box = useRef<HTMLDivElement>(null)
  const dq = useQuery({ queryKey: ['district-list'], queryFn: () => api.get<District[]>('/districts'), enabled: open, staleTime: 5 * 60_000 })
  const fq = useQuery({ queryKey: ['hosp-list'], queryFn: () => api.get<Facility[]>('/hospitals'), enabled: open, staleTime: 5 * 60_000 })
  const stillLoading = dq.isLoading || fq.isLoading
  const hits = useMemo<Hit[]>(() => {
    const t = q.trim().toLowerCase()
    if (t.length < 2 || stillLoading) return []     // never show half the results: order would change when the rest arrive
    const d = (dq.data ?? []).filter((x) => x.name.toLowerCase().includes(t)).slice(0, 5).map((x) => ({ key: `d${x.id}`, kind: 'district' as const, label: x.name, sub: `District · ${x.region}`, to: `/districts/${x.id}` }))
    const h = (fq.data ?? []).filter((x) => x.name.toLowerCase().includes(t) || x.district.toLowerCase().includes(t)).slice(0, 6).map((x) => ({ key: `h${x.id}`, kind: 'hospital' as const, label: x.name, sub: `${x.type_label} · ${x.district}`, to: `/hospitals?facility=${x.id}` }))
    return [...d, ...h]
  }, [q, dq.data, fq.data, stillLoading])
  useEffect(() => { setActive(0) }, [q])
  useEffect(() => {
    const away = (e: MouseEvent) => { if (box.current && !box.current.contains(e.target as Node)) setOpen(false) }
    document.addEventListener('mousedown', away); return () => document.removeEventListener('mousedown', away)
  }, [])
  const go = (h: Hit) => { setOpen(false); setQ(''); nav(h.to) }
  const loading = open && q.trim().length >= 2 && stillLoading
  return (
    <div ref={box} className="relative w-full max-w-sm">
      <label className="relative block">
        <span className="sr-only">Search districts and hospitals</span>
        <Search className="pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-muted-foreground" aria-hidden />
        <input type="search" role="combobox" aria-expanded={open && q.trim().length >= 2} aria-controls="global-search-results" aria-autocomplete="list" autoComplete="off" value={q} placeholder="Search a district or hospital"
          onFocus={() => setOpen(true)} onChange={(e) => { setQ(e.target.value); setOpen(true) }}
          onKeyDown={(e) => {
            if (e.key === 'ArrowDown') { e.preventDefault(); setActive((a) => Math.min(a + 1, hits.length - 1)) } else if (e.key === 'ArrowUp') { e.preventDefault(); setActive((a) => Math.max(a - 1, 0)) }
            else if (e.key === 'Enter' && hits[active]) { e.preventDefault(); go(hits[active]) } else if (e.key === 'Escape') setOpen(false)
          }}
          className="h-10 w-full rounded-xl border border-input bg-card pr-3 pl-9 text-sm outline-none transition-shadow focus-visible:ring-3 focus-visible:ring-ring/40" />
      </label>
      {open && q.trim().length >= 2 && (
        <ul id="global-search-results" role="listbox" className="absolute z-[1100] mt-1 max-h-80 w-full overflow-auto rounded-lg border bg-popover p-1 text-sm shadow-lg">
          {loading && <li className="px-2 py-2 text-muted-foreground">Searching…</li>}
          {!loading && hits.length === 0 && <li className="px-2 py-2 text-muted-foreground">No district or hospital matches “{q.trim()}”.</li>}
          {hits.map((h, i) => (
            <li key={h.key} role="option" aria-selected={i === active} onMouseEnter={() => setActive(i)} onMouseDown={(e) => { e.preventDefault(); go(h) }}
              className={`flex cursor-pointer items-center gap-2 rounded-md px-2 py-1.5 ${i === active ? 'bg-accent' : ''}`}>
              {h.kind === 'district' ? <MapPin className="size-4 shrink-0 text-muted-foreground" aria-hidden /> : <Building2 className="size-4 shrink-0 text-muted-foreground" aria-hidden />}
              <span className="min-w-0"><span className="block truncate font-medium">{h.label}</span><span className="block truncate text-xs text-muted-foreground">{h.sub}</span></span>
            </li>))}
        </ul>)}
    </div>)
}
