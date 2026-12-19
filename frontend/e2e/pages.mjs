// SYSTEM TEST (browser): every page at desktop/tablet/phone -> no console errors, no sideways scroll, no technical jargon.
// Needs the API + frontend running in DEMO mode.   BASE_URL=http://127.0.0.1:5173 node e2e/pages.mjs
// Visit every page at desktop / tablet / phone, collect console errors, horizontal overflow, banned jargon, and screenshots
import { chromium } from 'playwright-core'
const OUT = process.argv[2] || 'e2e/out', BASE = process.env.BASE_URL || 'http://127.0.0.1:5173'
import { mkdirSync } from 'node:fs'; mkdirSync(OUT, { recursive: true }); const S = OUT
const SIZES = { desktop: [1440, 1000], tablet: [820, 1100], phone: [390, 844] }
const PAGES = [['overview', '/'], ['district', '/districts/16'], ['briefs', '/briefs'], ['hospitals', '/hospitals'], ['scenarios', '/scenarios'], ['allocation', '/allocation'], ['ask', '/ask'], ['field', '/field'], ['community', '/community'], ['reports', '/reports'], ['accuracy', '/accuracy'], ['agents', '/agents'], ['data', '/data']]
const BANNED = [/\banomal/i, /z-score/i, /\bMAE\b/, /XGBoost/i, /backtest/i, /\bcalibration\b/i, /\bpersistence\b/i, /pipeline/i, /\bagent\b/i, /\bverifier/i, /\bWatch\b/, /Watch\+/, /run #\d/, /\bML\b/, /interval/i, /\bprecision\b/i, /\brecall\b/i]
const b = await chromium.launch({ executablePath: process.env.CHROME_PATH || '/usr/bin/google-chrome', args: ['--no-sandbox'] })
const report = []
for (const [size, [w, h]] of Object.entries(SIZES)) {
  const ctx = await b.newContext({ viewport: { width: w, height: h } }); const p = await ctx.newPage()
  const logs = []; p.on('console', m => { if (m.type() === 'error') logs.push(m.text().slice(0, 160)) }); p.on('pageerror', e => logs.push('PAGEERR ' + e.message.slice(0, 160)))
  await p.goto(BASE + '/login'); await p.waitForSelector('text=Welcome back')
  if (size === 'desktop') await p.screenshot({ path: `${S}/login-${size}.png` })
  await p.getByRole('button', { name: /DMHO/ }).first().click(); await p.getByRole('button', { name: 'Sign in', exact: true }).click(); await p.waitForSelector('text=Districts by alert level')
  for (const [name, path] of PAGES) {
    logs.length = 0
    await p.goto(BASE + path); await p.waitForTimeout(name === 'overview' || name === 'district' ? 2500 : 1500)
    const text = await p.locator('main').innerText()
    const banned = BANNED.filter(rx => rx.test(text)).map(String)
    const overflow = await p.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)
    const empty = text.trim().length < 40
    report.push({ size, name, banned, overflow, empty, errors: [...new Set(logs)] })
    await p.screenshot({ path: `${S}/sw-${size}-${name}.png`, fullPage: size === 'desktop' })
  }
  await ctx.close()
}
for (const r of report) { const bad = r.banned.length || r.overflow > 2 || r.empty || r.errors.length; console.log((bad ? '✗ ' : '✓ ') + r.size.padEnd(8) + r.name.padEnd(11) + (r.banned.length ? ' JARGON ' + r.banned.join(',') : '') + (r.overflow > 2 ? ` OVERFLOW ${r.overflow}px` : '') + (r.empty ? ' EMPTY' : '') + (r.errors.length ? ' ERR ' + r.errors.join(' | ') : '')) }
process.exitCode = report.some(r => r.banned.length || r.overflow > 2 || r.empty || r.errors.length) ? 1 : 0
await b.close()
