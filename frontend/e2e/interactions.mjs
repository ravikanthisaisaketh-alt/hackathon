// SYSTEM TEST (browser): filters, search, expandable panels, AI answers with "Data as of", hospital estimates. Needs the DEMO scenario running.
import { chromium } from 'playwright-core'
const OUT = process.argv[2] || 'e2e/out', BASE = process.env.BASE_URL || 'http://127.0.0.1:5173'
import { mkdirSync } from 'node:fs'; mkdirSync(OUT, { recursive: true }); const S = OUT
const b = await chromium.launch({ executablePath: process.env.CHROME_PATH || '/usr/bin/google-chrome', args: ['--no-sandbox'] })
const ctx = await b.newContext({ viewport: { width: 1440, height: 1000 } }); const p = await ctx.newPage()
const logs = []; p.on('console', m => { if (m.type() === 'error') logs.push(m.text().slice(0, 160)) }); p.on('pageerror', e => logs.push('PAGEERR ' + e.message))
const step = m => console.log('•', m); let fails = 0; const ok = (c, m) => { if (!c) { fails++; console.log('✗ FAIL:', m) } }
await p.goto(BASE + '/login'); await p.getByRole('button', { name: /DMHO/ }).first().click(); await p.getByRole('button', { name: 'Sign in', exact: true }).click(); await p.waitForSelector('text=Districts by alert level'); await p.waitForTimeout(1500)
// --- overview: status tiles are real filters
const tiles = await p.locator('section[aria-labelledby=sum-h] button').allInnerTexts(); step('status tiles: ' + tiles.map(t => t.replace(/\n/g, ' ')).join(' | '))
await p.getByRole('button', { name: /Critical Alert/ }).first().click(); await p.waitForTimeout(500)
const list = await p.locator('ul >> li >> button:has(span)').count(); const heading = await p.getByText(/Critical Alert districts/).first().innerText(); step('filter Critical -> ' + heading); ok(/4 of 28/.test(await p.getByText(/of 28 districts/).first().innerText()), 'critical filter shows 4 of 28')
await p.getByRole('button', { name: /Insufficient Data/ }).first().click(); await p.waitForTimeout(400); const ins = await p.locator('main').innerText(); ok(/Kurnool/.test(ins), 'insufficient-data filter lists Kurnool'); step('insufficient filter lists Kurnool: ' + /Kurnool/.test(ins))
await p.getByRole('button', { name: 'Next 7 days', exact: true }).click(); await p.waitForTimeout(400)
await p.getByLabel('Disease group').selectOption('heat'); await p.waitForTimeout(400); step('heat group + 7d counts: ' + (await p.locator('section[aria-labelledby=sum-h] button').allInnerTexts()).map(t => t.replace(/\n/g, ' ')).join(' | '))
await p.getByRole('button', { name: /Insufficient Data/ }).first().click() // clear
await p.getByLabel('Disease group').selectOption('overall')
await p.getByPlaceholder('Find a district').fill('gun'); await p.waitForTimeout(300); ok(await p.locator('main li button', { hasText: 'Guntur' }).count() === 1, 'district list search works'); step('district search "gun" -> Guntur')
await p.locator('main li button', { hasText: 'Guntur' }).click(); await p.waitForSelector('text=Open district page'); step('selected district card: ' + (await p.locator('text=Open district page').locator('xpath=../..').innerText()).replace(/\n/g, ' ').slice(0, 170))
// --- global search
await p.getByLabel('Search districts and hospitals').fill('krish'); await p.waitForSelector('[role=option]'); step('global search options: ' + (await p.locator('[role=option]').allInnerTexts()).join(' | ').replace(/\n/g, ' '))
await p.keyboard.press('Enter'); await p.waitForURL(/districts\/\d+/); ok(/Krishna/.test(await p.locator('h1').innerText()), 'global search navigates to district')
// --- district page: independent badges + expand
const tilesTxt = await p.getByRole('group', { name: 'Disease groups' }).innerText(); step('district badges: ' + tilesTxt.replace(/\n/g, ' ').slice(0, 260)); ok(/Mosquito-borne diseases/.test(tilesTxt) && /Water-borne diseases/.test(tilesTxt) && /Heat illness/.test(tilesTxt), 'three separate disease groups'); ok(!/Overall/.test(await p.locator('main').innerText().then(t => t.slice(0, 600))), 'no merged overall badge in header')
await p.getByRole('button', { name: /Water-borne diseases/ }).click(); await p.waitForSelector('#cat-waterborne'); step('expanded water-borne: ' + (await p.locator('#cat-waterborne').innerText()).replace(/\n/g, ' ').slice(0, 200))
await p.getByLabel('Time period').selectOption('8'); await p.waitForTimeout(500)
await p.getByRole('button', { name: /Suggested resource moves/ }).click(); await p.waitForTimeout(400); step('resource moves panel: ' + (await p.locator('main').innerText()).match(/Location check:[^.]*\./)?.[0])
await p.getByRole('button', { name: /View calculation details/ }).click(); step('calc details: ' + (await p.getByText('Limitations', { exact: true }).locator('xpath=..').innerText()).replace(/\n/g, ' ').slice(0, 220))
await p.screenshot({ path: `${S}/g4-district.png`, fullPage: false })
// --- Ask AI
await p.getByRole('link', { name: 'Ask AI' }).click(); await p.waitForSelector('text=Generate situation briefing')
const ask = async q => { await p.getByLabel('Your question').fill(q); await p.getByRole('button', { name: 'Ask', exact: true }).click(); await p.waitForSelector('[data-testid=data-as-of]', { state: 'attached' }); await p.waitForTimeout(1800) }
await ask('Which hospitals may face bed shortages?')
const asof = await p.getByTestId('data-as-of').last().innerText(); step('answer shows: ' + asof.replace(/\n/g, ' ')); ok(/^Data as of: \d{2}\/\d{2}\/\d{4}, \d{2}:\d{2}/.test(asof.trim()), 'Data as of format')
await p.getByTestId('data-as-of').last().click(); step('sources: ' + (await p.locator('text=Times are Indian Standard Time').locator('xpath=..').innerText()).replace(/\n/g, ' ').slice(0, 260))
step('basis chips: ' + (await p.getByText('What kind of information is this?').locator('xpath=..').innerText()).replace(/\n/g, ' ').slice(0, 200))
await ask('Tell me about Kurnool'); const kt = await p.locator('main').innerText(); ok(/insufficient data/i.test(kt.slice(-1500)), 'Kurnool answer says insufficient data'); step('Kurnool answer: ' + /insufficient data to judge risk/i.test(kt))
await ask('hello there'); const last = await p.locator('main').innerText(); ok(/There is not enough available data to provide a reliable answer\./.test(last), 'exact not-enough-data sentence'); step('unsupported question -> exact sentence: ' + /There is not enough available data to provide a reliable answer\./.test(last))
await p.screenshot({ path: `${S}/g4-ask.png` })
// --- hospitals: search + assumptions
await p.getByRole('link', { name: 'Hospital capacity' }).click(); await p.waitForSelector('text=Estimated extra hospital beds'); await p.getByLabel('Search hospitals').fill('guntur'); await p.waitForTimeout(400); step('hospital search "guntur": ' + await p.locator('tbody tr[aria-label^="Open details"]').count() + ' rows')
const row = p.locator('tbody tr[aria-label^="Open details"]').first(); await row.click(); await p.waitForSelector('[role=dialog]'); step('hospital dialog data age: ' + (await p.locator('[role=dialog]').innerText()).match(/(Outdated: \d+ days old|\d+ days old|Updated today)/)?.[0]); await p.keyboard.press('Escape')
await p.getByRole('button', { name: /Select a district|Show how the estimate/ }).first().click().catch(() => {})
await p.locator('tr[aria-label^="Show how the estimate"]').first().click(); await p.waitForSelector('text=Population considered'); step('district estimate assumptions visible: ' + (await p.getByText('Population considered').first().locator('xpath=..').innerText()).replace(/\n/g, ' ').slice(0, 220))
await p.screenshot({ path: `${S}/g4-hospitals.png`, fullPage: true })
console.log(logs.length ? 'CONSOLE: ' + [...new Set(logs)].join(' | ') : 'no console errors'); console.log(fails ? `${fails} FAILURES` : 'ALL INTERACTION CHECKS PASSED')
process.exitCode = fails ? 1 : 0
await b.close()
