/** Offline-first storage for field inspections (IndexedDB, no libraries) and the sync routine.
 *
 *  A record is written to the device FIRST and is only ever removed from it by the person who entered it. Sync is idempotent: each record has a
 *  client-generated id, so resending after a lost response cannot create a duplicate. Whatever the server says (accepted, duplicate, conflict, rejected)
 *  is kept next to the record so the worker can see it. A failed network call changes nothing. */
import { api, ApiError } from './api'

export type Kind = 'larval' | 'water' | 'heat'
export type LocalState = 'pending' | 'synced' | 'conflict' | 'rejected'
export interface LocalSurvey {
  client_id: string; user_id: number; area_id: number; kind: Kind; visit_date: string; checked: number; flagged: number; households: number | null; notes: string | null
  revision: number; client_created_at: string; state: LocalState; message: string | null; server_id: number | null; synced_at: string | null; updated_at: string
}
export interface SyncResult { client_id: string; status: 'accepted' | 'updated' | 'duplicate' | 'conflict' | 'rejected'; reason?: string; server_id?: number }

const DB = 'ews-field'
const VERSION = 1
let dbp: Promise<IDBDatabase> | null = null

function open(): Promise<IDBDatabase> {
  if (!dbp) {
    dbp = new Promise((resolve, reject) => {
      const req = indexedDB.open(DB, VERSION)
      req.onupgradeneeded = () => {
        const db = req.result
        if (!db.objectStoreNames.contains('surveys')) db.createObjectStore('surveys', { keyPath: 'client_id' }).createIndex('user_id', 'user_id')
        if (!db.objectStoreNames.contains('meta')) db.createObjectStore('meta', { keyPath: 'key' })
      }
      req.onsuccess = () => resolve(req.result)
      req.onerror = () => { dbp = null; reject(req.error) }
    })
  }
  return dbp
}

function tx<T>(store: 'surveys' | 'meta', mode: IDBTransactionMode, fn: (s: IDBObjectStore) => IDBRequest<T>): Promise<T> {
  return open().then((db) => new Promise<T>((resolve, reject) => {
    const t = db.transaction(store, mode)
    const r = fn(t.objectStore(store))
    t.oncomplete = () => resolve(r.result)
    t.onerror = () => reject(t.error)
    t.onabort = () => reject(t.error)
  }))
}

export const putSurvey = (s: LocalSurvey) => tx('surveys', 'readwrite', (st) => st.put(s))
export const deleteSurvey = (id: string) => tx('surveys', 'readwrite', (st) => st.delete(id))
export const getSurvey = (id: string) => tx<LocalSurvey | undefined>('surveys', 'readonly', (st) => st.get(id))
export async function listSurveys(userId: number): Promise<LocalSurvey[]> {
  const all = await tx<LocalSurvey[]>('surveys', 'readonly', (st) => st.getAll())
  return all.filter((s) => s.user_id === userId).sort((a, b) => b.updated_at.localeCompare(a.updated_at))
}
export const setMeta = (key: string, value: unknown) => tx('meta', 'readwrite', (st) => st.put({ key, value, at: new Date().toISOString() }))
export const getMeta = async <T>(key: string): Promise<{ value: T; at: string } | null> => (await tx<{ value: T; at: string } | undefined>('meta', 'readonly', (st) => st.get(key))) ?? null

/** Stable per-browser device id (sent with every sync so the server can tell phones apart). */
export function deviceId(): string {
  try {
    let id = localStorage.getItem('ews_device')
    if (!id) { id = `dev-${uuid()}`; localStorage.setItem('ews_device', id) }
    return id
  } catch { return `dev-${uuid()}` }
}

export function uuid(): string {
  const c: Crypto = crypto
  if (typeof c.randomUUID === 'function') return c.randomUUID()
  const b = new Uint8Array(16); c.getRandomValues(b)           // plain-http fallback (randomUUID needs a secure context)
  return [...b].map((x, i) => ([4, 6, 8, 10].includes(i) ? '-' : '') + x.toString(16).padStart(2, '0')).join('')
}

export function newSurvey(userId: number, f: Pick<LocalSurvey, 'area_id' | 'kind' | 'visit_date' | 'checked' | 'flagged' | 'households' | 'notes'>): LocalSurvey {
  const now = new Date().toISOString()
  return { client_id: uuid(), user_id: userId, ...f, revision: 1, client_created_at: now, state: 'pending', message: null, server_id: null, synced_at: null, updated_at: now }
}

const TERMINAL: Record<SyncResult['status'], LocalState> = { accepted: 'synced', updated: 'synced', duplicate: 'synced', conflict: 'conflict', rejected: 'rejected' }
const MESSAGE: Partial<Record<SyncResult['status'], string>> = { duplicate: 'The server already had this inspection.' }

export interface SyncOutcome { sent: number; synced: number; conflicts: number; rejected: number; offline: boolean; authExpired: boolean }

/** Sends every waiting record (in batches of 100). Safe to call at any time, from anywhere, any number of times. */
export async function syncPending(userId: number): Promise<SyncOutcome> {
  const out: SyncOutcome = { sent: 0, synced: 0, conflicts: 0, rejected: 0, offline: false, authExpired: false }
  const waiting = (await listSurveys(userId)).filter((s) => s.state === 'pending').reverse()
  for (let i = 0; i < waiting.length; i += 100) {
    const batch = waiting.slice(i, i + 100)
    let res: { results: SyncResult[] }
    try {
      res = await api.post<{ results: SyncResult[] }>('/field/sync', {
        device_id: deviceId(),
        records: batch.map((s) => ({ client_id: s.client_id, area_id: s.area_id, kind: s.kind, visit_date: s.visit_date, checked: s.checked, flagged: s.flagged, households: s.households, notes: s.notes, revision: s.revision, client_created_at: s.client_created_at })),
      })
    } catch (e) {
      if (e instanceof ApiError && e.status === 0) out.offline = true
      else if (e instanceof ApiError && e.status === 401) out.authExpired = true
      return out                                                      // nothing was changed on the device: the records stay "waiting"
    }
    out.sent += batch.length
    const byId = new Map(res.results.map((r) => [r.client_id, r]))
    for (const s of batch) {
      const r = byId.get(s.client_id)
      if (!r) continue
      const state = TERMINAL[r.status]
      const cur = await getSurvey(s.client_id)
      if (!cur || cur.revision !== s.revision) continue               // edited while the request was in flight: it will go out again
      await putSurvey({ ...cur, state, message: r.reason ?? MESSAGE[r.status] ?? null, server_id: r.server_id ?? cur.server_id, synced_at: state === 'synced' ? new Date().toISOString() : cur.synced_at, updated_at: cur.updated_at })
      if (state === 'synced') out.synced++
      else if (state === 'conflict') out.conflicts++
      else out.rejected++
    }
  }
  return out
}

/** Edit a record that has not been accepted yet (or one in conflict): bumps the revision so the server treats it as the newer version. */
export async function reviseSurvey(s: LocalSurvey, f: Partial<Pick<LocalSurvey, 'area_id' | 'kind' | 'visit_date' | 'checked' | 'flagged' | 'households' | 'notes'>>): Promise<LocalSurvey> {
  const next: LocalSurvey = { ...s, ...f, revision: s.revision + 1, state: 'pending', message: null, updated_at: new Date().toISOString() }
  await putSurvey(next)
  return next
}
