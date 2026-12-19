import { Activity, Camera, CheckCircle2, Crosshair, MapPin, ShieldCheck } from 'lucide-react'
import { useEffect, useRef, useState, type FormEvent } from 'react'
import { Link } from 'react-router-dom'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { api } from '@/lib/api'
import { cn } from '@/lib/utils'

type Meta = { types: Array<{ id: string; label: string; hint: string }>; districts: Array<{ id: number; name: string }>; limits: { description: number; area: number; photo_mb: number }; privacy: string }
type Done = { ok: boolean; reference: string; duplicate: boolean; status: string; message: string }
type Gps = { lat: number; lon: number; accuracy: number }

/** Shrinks a phone photo before upload (phones produce 5–10 MB files) and drops its metadata as a side effect of re-drawing. */
async function shrink(file: File, maxSide = 1600): Promise<File> {
  try {
    const bmp = await createImageBitmap(file)
    const scale = Math.min(1, maxSide / Math.max(bmp.width, bmp.height))
    const c = document.createElement('canvas'); c.width = Math.round(bmp.width * scale); c.height = Math.round(bmp.height * scale)
    c.getContext('2d')!.drawImage(bmp, 0, 0, c.width, c.height)
    const blob: Blob | null = await new Promise((r) => c.toBlob(r, 'image/jpeg', 0.82))
    return blob ? new File([blob], 'photo.jpg', { type: 'image/jpeg' }) : file
  } catch { return file }
}

export default function ReportHazard() {
  const [meta, setMeta] = useState<Meta | null>(null)
  const [metaErr, setMetaErr] = useState<string | null>(null)
  const [type, setType] = useState('')
  const [mode, setMode] = useState<'gps' | 'manual'>('gps')
  const [gps, setGps] = useState<Gps | null>(null)
  const [gpsMsg, setGpsMsg] = useState<string | null>(null)
  const [district, setDistrict] = useState('')
  const [area, setArea] = useState('')
  const [desc, setDesc] = useState('')
  const [photo, setPhoto] = useState<File | null>(null)
  const [preview, setPreview] = useState<string | null>(null)
  const [trap, setTrap] = useState('')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const [done, setDone] = useState<Done | null>(null)
  const [lookup, setLookup] = useState('')
  const [lookupMsg, setLookupMsg] = useState<string | null>(null)
  const form = useRef<HTMLFormElement>(null)

  useEffect(() => { api.get<Meta>('/public/meta').then(setMeta).catch((e) => setMetaErr(e.message)) }, [])
  useEffect(() => { if (!photo) { setPreview(null); return } const u = URL.createObjectURL(photo); setPreview(u); return () => URL.revokeObjectURL(u) }, [photo])

  const locate = () => {
    setGpsMsg('Finding your location…')
    if (!navigator.geolocation) { setGpsMsg('This device cannot share its location. Choose your district instead.'); setMode('manual'); return }
    navigator.geolocation.getCurrentPosition(
      (p) => { setGps({ lat: p.coords.latitude, lon: p.coords.longitude, accuracy: p.coords.accuracy }); setGpsMsg(null) },
      () => { setGps(null); setGpsMsg('Could not get your location (permission denied or unavailable). Choose your district instead.'); setMode('manual') },
      { enableHighAccuracy: true, timeout: 15000, maximumAge: 60000 })
  }

  const submit = async (e: FormEvent) => {
    e.preventDefault(); setErr(null)
    if (!type) return setErr('Choose what you are reporting.')
    if (mode === 'gps' && !gps) return setErr('Tap “Use my location”, or choose your district instead.')
    if (mode === 'manual' && (!district || !area.trim())) return setErr('Choose a district and add the village, ward or landmark.')
    setBusy(true)
    try {
      const fd = new FormData()
      fd.set('type', type)
      if (mode === 'gps' && gps) { fd.set('lat', String(gps.lat)); fd.set('lon', String(gps.lon)); fd.set('accuracy_m', String(Math.round(gps.accuracy))) } else { fd.set('district_id', district) }
      if (area.trim()) fd.set('area', area.trim())
      if (desc.trim()) fd.set('description', desc.trim())
      fd.set('website', trap)
      if (photo) fd.set('photo', await shrink(photo))
      setDone(await api.upload<Done>('/public/reports', fd))
    } catch (x) { setErr(x instanceof Error ? x.message : 'Could not send the report. Please try again.') } finally { setBusy(false) }
  }

  const reset = () => { setDone(null); setType(''); setGps(null); setArea(''); setDesc(''); setPhoto(null); setErr(null) }
  const check = async () => {
    setLookupMsg(null)
    try { const r = await api.get<{ status_label: string }>(`/public/reports/${encodeURIComponent(lookup.trim())}`); setLookupMsg(r.status_label) } catch (x) { setLookupMsg(x instanceof Error ? x.message : 'Not found') }
  }

  return (
    <div className="min-h-svh bg-muted/40">
      <header className="border-b bg-background">
        <div className="mx-auto flex max-w-xl items-center gap-3 px-4 py-3">
          <div className="grid size-9 place-items-center rounded-lg bg-primary text-primary-foreground"><Activity className="size-4" /></div>
          <div className="leading-tight"><div className="text-sm font-semibold">Andhra Pradesh Health Early Warning</div><div className="text-xs text-muted-foreground">Community hazard report</div></div>
          <Link to="/login" className="ml-auto text-xs text-muted-foreground underline-offset-2 hover:underline">Health staff sign in</Link>
        </div>
      </header>

      <main className="mx-auto max-w-xl space-y-4 p-4">
        {metaErr && <div role="alert" className="rounded-lg border border-destructive/40 bg-destructive/10 p-3 text-sm">Cannot reach the server: {metaErr}</div>}

        {done ? (
          <section aria-live="polite" className="space-y-4 rounded-xl border bg-background p-5 text-center">
            <CheckCircle2 className="mx-auto size-10 text-emerald-600" aria-hidden />
            <h1 className="text-lg font-semibold">Report received</h1>
            <p className="text-sm">{done.message}</p>
            <div className="rounded-lg bg-muted p-3"><div className="text-xs text-muted-foreground">Your reference</div><div className="font-mono text-xl tracking-wider">{done.reference}</div><div className="mt-1 text-xs text-muted-foreground">Keep it to check progress. No personal details were stored.</div></div>
            <Button onClick={reset}>Report another place</Button>
          </section>
        ) : (
          <form ref={form} onSubmit={submit} className="space-y-5 rounded-xl border bg-background p-4 sm:p-5" noValidate>
            <div>
              <h1 className="text-lg font-semibold">Report stagnant water, mosquito breeding or heat risk</h1>
              <p className="mt-1 text-sm text-muted-foreground">Takes under a minute. Health staff use reports like yours to find places to inspect before people fall ill.</p>
            </div>
            <div role="note" className="flex items-start gap-2 rounded-lg border border-emerald-600/30 bg-emerald-600/5 p-3 text-xs"><ShieldCheck className="mt-0.5 size-4 shrink-0 text-emerald-700" aria-hidden /><span>{meta?.privacy ?? 'This form collects only the hazard, its place and an optional photo. Do not enter names, phone numbers or health details.'}</span></div>

            <fieldset className="space-y-2"><legend className="text-sm font-medium">1. What are you reporting?</legend>
              <div className="grid gap-2">{(meta?.types ?? []).map((t) => (
                <label key={t.id} className={cn('flex cursor-pointer items-start gap-3 rounded-lg border p-3 transition-colors hover:bg-muted/50 has-[:focus-visible]:ring-3 has-[:focus-visible]:ring-ring/50', type === t.id && 'border-primary bg-primary/5')}>
                  <input type="radio" name="type" value={t.id} checked={type === t.id} onChange={() => setType(t.id)} className="mt-1" />
                  <span><span className="block text-sm font-medium">{t.label}</span><span className="block text-xs text-muted-foreground">{t.hint}</span></span>
                </label>))}</div>
            </fieldset>

            <fieldset className="space-y-2"><legend className="text-sm font-medium">2. Where is it?</legend>
              <div className="flex gap-1" role="tablist" aria-label="How to give the place">
                <Button type="button" role="tab" aria-selected={mode === 'gps'} size="sm" variant={mode === 'gps' ? 'default' : 'outline'} onClick={() => setMode('gps')}><Crosshair data-icon="inline-start" />Use my location</Button>
                <Button type="button" role="tab" aria-selected={mode === 'manual'} size="sm" variant={mode === 'manual' ? 'default' : 'outline'} onClick={() => setMode('manual')}><MapPin data-icon="inline-start" />Choose on a list</Button>
              </div>
              {mode === 'gps' ? (
                <div className="space-y-2 text-sm">
                  <Button type="button" variant="secondary" onClick={locate}>{gps ? 'Update my location' : 'Share my location'}</Button>
                  {gps && <p className="text-xs text-emerald-700 dark:text-emerald-400">Location captured (accurate to about {Math.round(gps.accuracy)} m). Stand next to the place if you can.</p>}
                  {gpsMsg && <p role="status" className="text-xs text-muted-foreground">{gpsMsg}</p>}
                  <label className="block space-y-1 text-xs"><span className="text-muted-foreground">Nearby landmark (optional)</span><Input value={area} maxLength={meta?.limits.area ?? 120} onChange={(e) => setArea(e.target.value)} placeholder="e.g. behind the temple, ward 12" /></label>
                </div>
              ) : (
                <div className="grid gap-2 text-sm">
                  <label className="space-y-1 text-xs"><span className="text-muted-foreground">District</span>
                    <select className="h-9 w-full rounded-lg border border-input bg-background px-2 text-sm" value={district} onChange={(e) => setDistrict(e.target.value)} aria-label="District">
                      <option value="">Choose your district</option>{meta?.districts.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}</select></label>
                  <label className="space-y-1 text-xs"><span className="text-muted-foreground">Village, ward or landmark</span><Input value={area} maxLength={meta?.limits.area ?? 120} onChange={(e) => setArea(e.target.value)} placeholder="e.g. Ward 12, near the old bus stand" /></label>
                </div>)}
            </fieldset>

            <fieldset className="space-y-2"><legend className="text-sm font-medium">3. Photo <span className="font-normal text-muted-foreground">(optional, helps staff act faster)</span></legend>
              <label className="flex cursor-pointer items-center gap-2 rounded-lg border border-dashed p-3 text-sm hover:bg-muted/50 has-[:focus-visible]:ring-3 has-[:focus-visible]:ring-ring/50">
                <Camera className="size-4" aria-hidden /><span>{photo ? 'Change photo' : 'Take or choose a photo'}</span>
                <input type="file" accept="image/jpeg,image/png,image/webp" capture="environment" className="sr-only" onChange={(e) => setPhoto(e.target.files?.[0] ?? null)} />
              </label>
              {preview && <img src={preview} alt="Your photo, as it will be sent" className="max-h-48 rounded-lg border" />}
              <p className="text-xs text-muted-foreground">Photograph the water or the place only — not people, houses’ numbers or vehicles. Hidden location data in the photo is removed.</p>
            </fieldset>

            <label className="block space-y-1 text-sm"><span className="font-medium">4. Anything else? <span className="font-normal text-muted-foreground">(optional)</span></span>
              <textarea value={desc} maxLength={meta?.limits.description ?? 300} onChange={(e) => setDesc(e.target.value)} rows={3} className="w-full rounded-lg border border-input bg-background p-2 text-sm outline-none focus-visible:ring-3 focus-visible:ring-ring/50" placeholder="e.g. water standing for a week, drain is blocked" />
              <span className="block text-right text-xs text-muted-foreground">{desc.length}/{meta?.limits.description ?? 300} · no names, phone numbers or health details</span></label>

            {/* honeypot: invisible to people, tempting to bots */}
            <div aria-hidden className="absolute -left-[9999px] h-0 w-0 overflow-hidden"><label>Website<input tabIndex={-1} autoComplete="off" value={trap} onChange={(e) => setTrap(e.target.value)} /></label></div>

            {err && <div role="alert" className="rounded-lg border border-destructive/40 bg-destructive/10 p-3 text-sm">{err}</div>}
            <Button type="submit" size="lg" className="w-full" disabled={busy || !meta}>{busy ? 'Sending…' : 'Send report'}</Button>
          </form>
        )}

        <section className="space-y-2 rounded-xl border bg-background p-4 text-sm">
          <h2 className="font-medium">Already reported? Check progress</h2>
          <div className="flex gap-2"><Input aria-label="Reference" value={lookup} onChange={(e) => setLookup(e.target.value)} placeholder="EWS-XXXXXX" className="font-mono" />
            <Button type="button" variant="outline" disabled={!lookup.trim()} onClick={check}>Check</Button></div>
          {lookupMsg && <p role="status" className="text-sm">{lookupMsg}</p>}
        </section>
        <p className="pb-6 text-center text-xs text-muted-foreground">For medical emergencies call 108. This form is not for reporting illness.</p>
      </main>
    </div>
  )
}
