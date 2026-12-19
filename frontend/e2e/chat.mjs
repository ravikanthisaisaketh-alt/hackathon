// SYSTEM TEST (browser): the floating chat assistant — available on every page, small talk, any district, page context, memory across pages/reload.
import { chromium } from 'playwright-core'
import { mkdirSync } from 'node:fs'
const OUT = process.argv[2] || 'e2e/out', BASE = process.env.BASE_URL || 'http://127.0.0.1:8000'
mkdirSync(OUT, { recursive: true })
const b = await chromium.launch({ executablePath: process.env.CHROME_PATH || '/usr/bin/google-chrome', args: ['--no-sandbox'] })
let fails = 0; const ok = (c, m) => { console.log(c ? '✓' : '✗ FAIL:', m); if (!c) fails++ }
const logs = []
async function session(viewport) {
  const ctx = await b.newContext({ viewport }); const p = await ctx.newPage()
  p.on('console', m => { if (m.type() === 'error') logs.push(m.text().slice(0, 160)) }); p.on('pageerror', e => logs.push('PAGEERR ' + e.message))
  await p.goto(BASE + '/login'); await p.getByRole('button', { name: /DMHO/ }).first().click(); await p.getByRole('button', { name: 'Sign in', exact: true }).click(); await p.waitForSelector('text=Districts by alert level')
  return p
}
const send = async (p, t) => { const box = p.getByLabel('Message the assistant'); await box.fill(t); const r = p.waitForResponse(x => x.url().endsWith('/api/ask') && x.request().method() === 'POST', { timeout: 60000 }); await box.press('Enter'); await r; await p.waitForTimeout(500) }
const dlg = p => p.getByRole('dialog', { name: 'Assistant chat' })

const p = await session({ width: 1440, height: 900 })
await p.request.delete(BASE + '/api/ask/history', { headers: { Authorization: 'Bearer ' + await p.evaluate(() => Object.values(localStorage).find(v => String(v).split('.').length === 3)) } }).catch(() => {})
ok(await p.getByRole('button', { name: 'Open the assistant chat' }).isVisible(), 'chat icon is on the overview page')
await p.getByRole('button', { name: 'Open the assistant chat' }).click()
await send(p, 'hello')
{ const g = await dlg(p).innerText(); ok(/Hello! I.m the AP Health Watch assistant/.test(g), 'greeting answered in a friendly way'); console.log(JSON.stringify(g.slice(0, 600))) }
await send(p, 'How is Anantapur doing?')
let t = await dlg(p).innerText(); ok(/Anantapur/.test(t) && !/not enough available data/i.test(t.split('How is Anantapur doing?')[1] || ''), 'any district can be asked (Anantapur)')
await send(p, 'And Srikakulam?')
ok(/Srikakulam/.test(await dlg(p).innerText()), 'a different district in the same chat')
await p.screenshot({ path: `${OUT}/chat-open.png` })
// page context + memory across pages
await p.getByRole('button', { name: 'Close chat' }).click()
await p.goto(BASE + '/hospitals'); await p.waitForSelector('h1')
ok(await p.getByRole('button', { name: 'Open the assistant chat' }).isVisible(), 'chat icon is on the hospitals page too')
await p.getByRole('button', { name: 'Open the assistant chat' }).click(); await p.waitForTimeout(800)
t = await dlg(p).innerText(); ok(/Hello! I'm/.test(t) && /Srikakulam/.test(t), 'the conversation is still there on another page (memory)')
await p.reload(); await p.getByRole('button', { name: 'Open the assistant chat' }).click(); await p.waitForTimeout(800)
ok(/Srikakulam/.test(await dlg(p).innerText()), 'and after a full reload')
await send(p, 'bye'); ok(/Goodbye/.test(await dlg(p).innerText()), 'goodbye')
await p.keyboard.press('Escape'); ok(!(await dlg(p).isVisible()), 'Escape closes the chat')
await p.goto(BASE + '/ask'); await p.waitForSelector('h1')
ok(!(await p.getByRole('button', { name: 'Open the assistant chat' }).isVisible()), 'no duplicate icon on the Ask AI page')
ok(/Srikakulam/.test(await p.locator('main').innerText()), 'Ask AI page shows the same saved conversation')
// phone
const m = await session({ width: 390, height: 780 })
await m.getByRole('button', { name: 'Open the assistant chat' }).click(); await m.waitForTimeout(500)
const box = await dlg(m).boundingBox(); ok(box && box.x >= 0 && box.x + box.width <= 390 && box.y >= 0, 'chat fits on a phone screen')
await send(m, 'thanks'); ok(/welcome/i.test(await dlg(m).innerText()), 'works on phone')
await m.screenshot({ path: `${OUT}/chat-phone.png` })
ok(logs.length === 0, 'no console errors ' + logs.join(' | '))
await b.close(); console.log(fails ? `${fails} FAILED` : 'ALL CHAT CHECKS PASSED'); process.exit(fails ? 1 : 0)
