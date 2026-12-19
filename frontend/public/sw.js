/* Service worker: keeps the app shell available offline so field workers can open the app and enter inspections without a connection.
 * It NEVER caches /api/ responses (they carry sign-in and personal-ish data); inspections are stored by the app itself in IndexedDB. */
const CACHE = 'ews-shell-v2'
const SHELL = ['/', '/index.html', '/favicon.svg']

self.addEventListener('install', (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting()))
})
self.addEventListener('activate', (e) => {
  e.waitUntil(caches.keys().then((ks) => Promise.all(ks.filter((k) => k !== CACHE).map((k) => caches.delete(k)))).then(() => self.clients.claim()))
})
// The page tells us which files it loaded, so the very first visit is already available offline.
self.addEventListener('message', (e) => {
  if (e.data && e.data.type === 'cache-urls' && Array.isArray(e.data.urls)) {
    e.waitUntil(caches.open(CACHE).then((c) => Promise.all(e.data.urls.filter((u) => new URL(u, self.location.origin).origin === self.location.origin && !u.includes('/api/')).map((u) => c.add(u).catch(() => null)))))
  }
})
self.addEventListener('fetch', (e) => {
  const req = e.request
  const url = new URL(req.url)
  if (req.method !== 'GET' || url.origin !== self.location.origin || url.pathname.startsWith('/api/')) return
  if (req.mode === 'navigate') {
    // Single-page app: any route is served by index.html. Prefer fresh, fall back to the cached shell.
    e.respondWith(fetch(req).then((r) => { if (r.ok) { const copy = r.clone(); caches.open(CACHE).then((c) => c.put('/index.html', copy)) } return r }).catch(() => caches.match('/index.html', { ignoreVary: true })))
    return
  }
  // Static files have content-hashed names: cache-first is safe.
  e.respondWith(caches.match(req, { ignoreVary: true }).then((hit) => hit || fetch(req).then((r) => { if (r.ok) { const copy = r.clone(); caches.open(CACHE).then((c) => c.put(req, copy)) } return r })))
})
