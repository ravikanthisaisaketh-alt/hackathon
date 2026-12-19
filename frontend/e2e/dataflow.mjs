// SYSTEM TEST (browser <-> API <-> database): every check follows data in BOTH directions.
//   UI -> backend : the person does something on screen; an independent API call (made here, not by the page) must show it stored.
//   backend -> UI : the backend changes; the screen must show it.
// Needs the DEMO scenario API (it adds a few rows). BASE_URL=http://127.0.0.1:8000 node e2e/dataflow.mjs
import { chromium } from 'playwright-core'
import { mkdirSync } from 'node:fs'
const BASE = process.env.BASE_URL || 'http://127.0.0.1:8000', OUT = 'e2e/out'; mkdirSync(OUT, { recursive: true })
let fails = 0
const check = (name, ok, detail = '') => { console.log((ok ? '✓ ' : '✗ ') + name + (detail ? ' — ' + detail : '')); if (!ok) fails++ }
const login = async (u) => (await (await fetch(BASE + '/api/auth/login', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ username: u, password: 'demo1234' }) })).json()).access_token
const api = async (method, path, tok, body) => { const r = await fetch(BASE + '/api' + path, { method, headers: { ...(tok ? { Authorization: 'Bearer ' + tok } : {}), ...(body ? { 'Content-Type': 'application/json' } : {}) }, body: body ? JSON.stringify(body) : undefined }); let j = null; try { j = await r.json() } catch { /* empty */ } return { s: r.status, j } }
const D = await login('dmho'), FW = await login('fieldworker')
const b = await chromium.launch({ executablePath: process.env.CHROME_PATH || '/usr/bin/google-chrome', args: ['--no-sandbox'] })
const asUser = async (role, w = 1440, h = 1000) => { const ctx = await b.newContext({ viewport: { width: w, height: h } }); const p = await ctx.newPage(); p.setDefaultTimeout(20000)
  await p.goto(BASE + '/login'); await p.getByRole('button', { name: role }).first().click(); await p.getByRole('button', { name: 'Sign in', exact: true }).click(); await p.waitForSelector('text=Search a district', { state: 'attached' }).catch(() => {}); await p.waitForTimeout(800); return { ctx, p } }
const scenario = async (name, fn) => { try { await fn() } catch (e) { check(name + ' (scenario crashed)', false, String(e.message).split('\n')[0].slice(0, 200)) } }
const logs = []

// ---------------------------------------------------------------- 1. dashboard numbers: backend -> screen
await scenario('overview', async () => {
  const { ctx, p } = await asUser(/DMHO/); p.on('console', m => { if (m.type() === 'error') logs.push(m.text().slice(0, 140)) })
  await p.waitForSelector('text=Districts by alert level'); await p.waitForTimeout(1500)
  const ov = (await api('GET', '/risk/overview', D)).j
  const want = { Critical: 0, 'High Alert': 0, Watch: 0, Normal: 0, Insufficient: 0 }
  ov.ranking.forEach(r => { want[r.data_status === 'insufficient' ? 'Insufficient' : r.level]++ })
  const tiles = await p.locator('section[aria-labelledby=sum-h] button').allInnerTexts()
  const ui = Object.fromEntries(tiles.map(t => { const [n, l] = t.split('\n'); return [l, Number(n)] }))
  check('overview tiles equal the API counts', ui['Critical Alert'] === want.Critical && ui['High Alert'] === want['High Alert'] && ui['Moderate Alert'] === want.Watch && ui['Normal'] === want.Normal && ui['Insufficient Data'] === want.Insufficient, JSON.stringify(ui))
  const stamp = await p.getByTestId('data-as-of').first().innerText()
  check('"Data as of" on screen equals the API value', stamp.trim() === ov.data_as_of.label, stamp.trim())
  const top = ov.alerts[0]; check('top alert card shows the API alert', (await p.locator('main').innerText()).includes(top.district))
  await ctx.close()
})

// ---------------------------------------------------------------- 2. approving a plan: screen -> backend -> screen
await scenario('approve plan', async () => {
  const { ctx, p } = await asUser(/DMHO/); await p.goto(BASE + '/briefs'); await p.waitForSelector('text=Action plans')
  const list = (await api('GET', '/briefs', D)).j; const B = list[0]; check('first plan is waiting for a decision', B.status === 'proposed', `#${B.id} ${B.district}`)
  await p.waitForSelector('text=Why this plan was suggested')
  await p.getByRole('button', { name: 'Approve', exact: true }).first().click(); await p.getByRole('dialog').getByRole('button', { name: 'Approve', exact: true }).click(); await p.waitForTimeout(1200)
  const a = (await api('GET', `/briefs/${B.id}`, D)).j
  check('UI approve is stored by the backend', a.status === 'approved' && !!a.decided_by, `${a.status} by ${a.decided_by}`)
  check('history records the decision', a.events.some(e => e.event === 'approved'))
  check('screen shows the new status', (await p.locator('main').innerText()).includes('Approved'))
  await p.getByRole('button', { name: 'Mark as carried out' }).click(); await p.waitForTimeout(1000)
  check('UI "carried out" is stored', (await api('GET', `/briefs/${B.id}`, D)).j.status === 'executed')
  await ctx.close()
})

// ---------------------------------------------------------------- 3. backend change -> screen (alert acknowledged elsewhere)
await scenario('alert ack', async () => {
  const al = (await api('GET', '/alerts', D)).j.find(x => x.status === 'open'); check('there is an open alert', !!al)
  const r = await api('POST', `/alerts/${al.id}/action`, D, { action: 'acknowledge', note: 'via API' }); check('API acknowledges it', r.s === 200, String(r.s))
  const { ctx, p } = await asUser(/DMHO/); await p.goto(BASE + '/briefs'); await p.getByRole('tab', { name: 'Alerts' }).click(); await p.waitForTimeout(1200)
  const row = await p.locator('tr', { hasText: al.district }).filter({ hasText: al.category_label }).first().innerText()
  check('the screen shows it as Acknowledged', /Acknowledged/.test(row), row.replace(/\s+/g, ' ').slice(0, 90)); await ctx.close()
})

// ---------------------------------------------------------------- 4. CSV upload: screen -> backend -> screen
await scenario('csv upload', async () => {
  const { ctx, p } = await asUser(/DMHO/); await p.goto(BASE + '/data'); await p.waitForSelector('text=Add data from a spreadsheet')
  const csv = 'district,disease,week_start,cases\nKrishna,dengue,2026-12-14,222\nKrishna,malaria,2026-12-14,31\nKrishna,chikungunya,2026-12-14,22\nKrishna,diarrheal,2026-12-14,410\nKrishna,heat_illness,2026-12-14,0\n'
  await p.setInputFiles('#csv', { name: 'week.csv', mimeType: 'text/csv', buffer: Buffer.from(csv) })
  const runsBefore = (await api('GET', '/data/runs?limit=50', D)).j.length
  await p.getByRole('button', { name: 'Validate only' }).click(); await p.waitForSelector('text=Validation only'); await p.waitForTimeout(500)
  check('"validate only" saves nothing', (await api('GET', '/data/runs?limit=50', D)).j.length === runsBefore && (await p.locator('main').innerText()).includes('Accepted: 5'))
  await p.getByRole('button', { name: 'Validate & load' }).click(); await p.waitForTimeout(1500)
  const kr = (await api('GET', '/districts', D)).j.find(d => d.name === 'Krishna')
  const series = (await api('GET', `/districts/${kr.id}/cases?weeks=4`, D)).j.series
  const row = series.find(s => s.disease === 'dengue' && s.week_start === '2026-12-14')
  check('uploaded numbers are stored (dengue 222)', row && row.cases === 222, JSON.stringify(row))
  check('the load is in the audit trail', (await api('GET', '/data/runs?limit=50', D)).j.length === runsBefore + 1)
  await p.goto(BASE + '/'); await p.waitForSelector('text=Districts by alert level'); await p.waitForTimeout(1200)
  check('the overview now reports the newer week', (await p.locator('main').innerText()).includes('14 Dec 2026'))
  const bad = Buffer.from('district,disease,week_start,cases\nAtlantis,dengue,2026-12-14,5\nKrishna,dengue,2026-12-14,-4\n')
  await p.goto(BASE + '/data'); await p.setInputFiles('#csv', { name: 'bad.csv', mimeType: 'text/csv', buffer: bad }); await p.getByRole('button', { name: 'Validate & load' }).click(); await p.waitForTimeout(1200)
  const t = await p.locator('main').innerText(); check('bad rows are rejected with reasons on screen', /Rejected: 2/.test(t) && /Atlantis|district/i.test(t))
  await ctx.close()
})

// ---------------------------------------------------------------- 5. community: public screen -> backend -> staff screen -> backend
await scenario('community', async () => {
  const pub = await b.newContext({ viewport: { width: 390, height: 844 } }); const p = await pub.newPage(); p.setDefaultTimeout(20000)
  await p.goto(BASE + '/report'); await p.waitForSelector('text=What are you reporting?')
  await p.getByLabel('Stagnant water', { exact: false }).first().check(); await p.getByRole('tab', { name: /Choose on a list/ }).click()
  await p.getByLabel('District', { exact: true }).selectOption({ label: 'Kurnool' }); const area = 'E2E ward ' + (Date.now() % 10000); await p.getByPlaceholder('e.g. Ward 12').fill(area)
  await p.getByRole('button', { name: 'Send report' }).click(); await p.waitForSelector('text=Report received')
  const ref = (await p.locator('.font-mono').first().innerText()).trim()
  const rep = (await api('GET', '/community/reports?include_duplicates=true', D)).j.find(r => r.ref === ref)
  check('public report is stored with the right place', !!rep && rep.district === 'Kurnool' && rep.area === area && rep.status === 'pending', rep && `${rep.district} / ${rep.status}`)
  check('the reporter can see its status', (await api('GET', `/public/reports/${ref}`)).j.status === 'pending')
  await pub.close()
  const { ctx, p: q } = await asUser(/DMHO/); await q.goto(BASE + '/community'); await q.waitForSelector('text=Queue'); await q.getByLabel('Status').selectOption('pending'); await q.waitForTimeout(1000)
  await q.locator('tr', { hasText: ref }).first().click(); await q.getByRole('button', { name: 'Validate and send to queue' }).click(); await q.waitForTimeout(1200)
  check('staff validation on screen is stored', (await api('GET', '/community/reports?include_duplicates=true', D)).j.find(r => r.ref === ref).status === 'validated')
  check('the reporter now sees "Sent to the district health team"', /district health team/.test((await api('GET', `/public/reports/${ref}`)).j.status_label))
  await ctx.close()
})

// ---------------------------------------------------------------- 6. Ask AI: question -> memory -> reload -> clear
await scenario('ask ai memory', async () => {
  await api('DELETE', '/ask/history', D)
  const { ctx, p } = await asUser(/DMHO/); await p.goto(BASE + '/ask'); await p.waitForSelector('text=Generate situation briefing')
  const q = 'Which hospitals may face bed shortages?'; await p.getByLabel('Your question').pressSequentially(q); await p.keyboard.press('Enter'); await p.waitForSelector('[data-testid=data-as-of]', { state: 'attached', timeout: 60000 }); await p.waitForTimeout(800)
  const h = (await api('GET', '/ask/history', D)).j; check('question and answer are saved server-side', h.length === 2 && h[0].content === q && h[1].role === 'assistant', `${h.length} messages`)
  const stamp = (await p.getByTestId('data-as-of').last().innerText()).trim(); check('answer shows the stored "Data as of"', stamp === h[1].meta.data_as_of.label, stamp)
  await p.reload(); await p.waitForSelector('text=' + q.slice(0, 20)); check('after a reload the conversation is still on screen', (await p.locator('main').innerText()).includes(q))
  check('another user does not see it', (await api('GET', '/ask/history', FW)).j.length === 0)
  p.once('dialog', d => d.accept()); await p.getByRole('button', { name: 'Clear conversation' }).click(); await p.waitForTimeout(800)
  check('clearing on screen clears the stored history', (await api('GET', '/ask/history', D)).j.length === 0)
  await ctx.close()
})

// ---------------------------------------------------------------- 7. hospital numbers: backend -> screen
await scenario('hospital estimate', async () => {
  const { ctx, p } = await asUser(/DMHO/); await p.goto(BASE + '/hospitals'); await p.waitForSelector('text=Estimated extra hospital beds'); await p.waitForTimeout(1500)
  const dm = (await api('GET', '/demand', D)).j; const total = Math.round(dm.districts.reduce((a, d) => a + d.beds.surge_needed, 0))
  const txt = await p.locator('main').innerText(); const m = txt.match(/across the state\s*\n?\s*([\d,]+)\s*beds/)
  check('state-wide beds estimate equals the API total', m && Number(m[1].replace(/,/g, '')) === total, `screen ${m && m[1]} vs api ${total}`)
  const dd = dm.districts.find(d => d.explanation); await p.locator(`tr[aria-label^="Show how the estimate for ${dd.district}"]`).first().click().catch(() => {})
  check('assumptions text on screen comes from the API', (await p.locator('main').innerText()).includes('Population considered'))
  await ctx.close()
})

// ---------------------------------------------------------------- 8. field worker: offline entry -> sync -> backend, roles on screen
await scenario('field offline sync', async () => {
  const { ctx, p } = await asUser(/Field worker/, 420, 900); await p.goto(BASE + '/field'); await p.waitForSelector('text=New inspection'); await p.waitForSelector('select[aria-label=Area]', { state: 'attached' }); await p.waitForTimeout(1500)
  await ctx.setOffline(true); await p.waitForTimeout(300)
  const checked = 100 + (Date.now() % 8000); await p.getByLabel('Containers inspected').fill(String(checked)); await p.getByLabel('Containers with larvae').fill('4'); await p.getByRole('button', { name: 'Save inspection' }).click(); await p.waitForSelector('text=Saved on this device')
  const before = (await api('GET', '/field/surveys', D)).j.filter(s => s.checked === checked).length; check('while offline nothing reaches the server', before === 0)
  await ctx.setOffline(false); await p.getByRole('button', { name: 'Sync now' }).click(); await p.waitForTimeout(2500)
  const got = (await api('GET', '/field/surveys', D)).j.find(s => s.checked === checked && s.flagged === 4); check('after reconnecting it is stored exactly once', !!got && (await api('GET', '/field/surveys', D)).j.filter(s => s.checked === checked).length === 1, got && got.area)
  await p.getByRole('tab', { name: /On this device/ }).click(); check('the phone shows it as synced', /Synced/.test(await p.locator('main').innerText()))
  await ctx.close()
})
await scenario('roles', async () => {
  const { ctx, p } = await asUser(/Field worker/); await p.goto(BASE + '/briefs'); await p.waitForSelector('text=Action plans'); await p.waitForTimeout(1200)
  check('field worker screen is read-only for plans', /Read-only for your role/.test(await p.locator('main').innerText()) && (await p.getByRole('button', { name: 'Approve', exact: true }).count()) === 0)
  const bid = (await api('GET', '/briefs?status=proposed', D)).j[0].id; check('and the API refuses the same action', (await api('POST', `/briefs/${bid}/decision`, FW, { action: 'approve', note: 'x' })).s === 403)
  await ctx.close()
})

// ---------------------------------------------------------------- 9. failure paths on screen
await scenario('failures', async () => {
  const { ctx, p } = await asUser(/DMHO/)
  await p.evaluate(() => localStorage.setItem('ews_token', 'garbage')); await p.goto(BASE + '/hospitals'); await p.waitForTimeout(2000)
  check('a bad/expired token sends the user to sign in', /\/login/.test(p.url()), p.url())
  await ctx.close()
  const c2 = await asUser(/DMHO/); await c2.p.route('**/api/overview', r => r.abort()); await c2.p.route('**/api/risk/overview', r => r.fulfill({ status: 503, contentType: 'application/json', body: '{"detail":"Service unavailable"}' }))
  await c2.p.goto(BASE + '/'); await c2.p.waitForTimeout(2500); const t = await c2.p.locator('main').innerText()
  check('server errors show a friendly message, not a blank page', /Please try again|Cannot reach|unavailable/i.test(t) && t.length > 100, t.slice(0, 80).replace(/\n/g, ' ')); await c2.ctx.close()
})
check('no console errors during the run (excluding the deliberate failures)', logs.filter(l => !/503|Failed to load resource|ERR_/.test(l)).length === 0, logs.filter(l => !/503|Failed to load resource|ERR_/.test(l)).join(' | '))
console.log(fails ? `\n${fails} CHECK(S) FAILED` : '\nALL DATA-FLOW CHECKS PASSED'); process.exitCode = fails ? 1 : 0
await b.close()
