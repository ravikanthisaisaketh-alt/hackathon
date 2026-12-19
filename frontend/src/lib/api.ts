const TOKEN_KEY = 'ews_token'

export const tokenStore = {
  get: () => { try { return localStorage.getItem(TOKEN_KEY) } catch { return null } },
  set: (t: string) => { try { localStorage.setItem(TOKEN_KEY, t) } catch { /* private mode */ } },
  clear: () => { try { localStorage.removeItem(TOKEN_KEY) } catch { /* ignore */ } },
}

export class ApiError extends Error {
  status: number
  details: string[]
  constructor(status: number, message: string, details: string[] = []) {
    super(message)
    this.status = status
    this.details = details
  }
}

function describe(body: unknown, fallback: string): { message: string; details: string[] } {
  const d = (body as { detail?: unknown })?.detail
  if (typeof d === 'string') return { message: d, details: [] }
  if (d && typeof d === 'object' && 'message' in d) {
    const o = d as { message: string; errors?: string[] }
    return { message: o.message, details: o.errors ?? [] }
  }
  if (Array.isArray(d)) return { message: 'Invalid request', details: d.map((x) => x?.msg ?? String(x)) }
  return { message: fallback, details: [] }
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers)
  const t = tokenStore.get()
  if (t) headers.set('Authorization', `Bearer ${t}`)
  let res: Response
  try {
    res = await fetch(`/api${path}`, { ...init, headers })
  } catch {
    throw new ApiError(0, 'Cannot reach the server. Check that the API is running.')
  }
  if (res.status === 401 && t) {
    tokenStore.clear()
    window.dispatchEvent(new Event('auth:expired'))
  }
  if (!res.ok) {
    const body = await res.json().catch(() => null)
    const { message, details } = describe(body, `Request failed (${res.status})`)
    throw new ApiError(res.status, message, details)
  }
  return res.json() as Promise<T>
}

export const api = {
  get: <T>(path: string) => request<T>(path),
  post: <T>(path: string, body?: unknown) =>
    request<T>(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: body === undefined ? undefined : JSON.stringify(body) }),
  put: <T>(path: string, body?: unknown) =>
    request<T>(path, { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: body === undefined ? undefined : JSON.stringify(body) }),
  delete: <T>(path: string) => request<T>(path, { method: 'DELETE' }),
  upload: <T>(path: string, form: FormData) => request<T>(path, { method: 'POST', body: form }),
  async download(path: string, filename: string) {
    const t = tokenStore.get()
    const res = await fetch(`/api${path}`, { headers: t ? { Authorization: `Bearer ${t}` } : {} })
    if (!res.ok) throw new ApiError(res.status, `Download failed (${res.status})`)
    const url = URL.createObjectURL(await res.blob())
    const a = Object.assign(document.createElement('a'), { href: url, download: filename })
    a.click()
    URL.revokeObjectURL(url)
  },
}
