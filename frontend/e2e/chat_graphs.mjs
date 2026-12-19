import { chromium } from 'playwright-core'
const BASE = process.env.BASE_URL || 'http://127.0.0.1:8000'
const b = await chromium.launch({ executablePath: '/usr/bin/google-chrome', args: ['--no-sandbox'] })
const p = await (await b.newContext({ viewport: { width: 1440, height: 1000 } })).newPage()
await p.goto(BASE + '/login'); await p.getByRole('button', { name: /DMHO/ }).first().click(); await p.getByRole('button', { name: 'Sign in', exact: true }).click(); await p.waitForSelector('text=Districts by alert level')
await p.getByRole('button', { name: 'Open the assistant chat' }).click()
const send = async t => { const box = p.getByLabel('Message the assistant'); await box.fill(t); const r = p.waitForResponse(x => x.url().endsWith('/api/ask') && x.request().method() === 'POST'); await box.press('Enter'); await r; await p.waitForTimeout(1200) }
await send('Tell me about West Godavari')
await send('with graphs')
const d = p.getByRole('dialog', { name: 'Assistant chat' })
const svg = await d.locator('svg.recharts-surface, canvas, table').count(); const txt = await d.innerText()
console.log('charts/tables in chat:', svg, '| says cannot chart:', /cannot|not generate graphical/i.test(txt), '| mentions West Godavari:', /West Godavari/.test(txt))
await p.screenshot({ path: 'e2e/out/chat-graphs.png' }); await b.close()
