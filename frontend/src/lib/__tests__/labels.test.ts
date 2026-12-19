import { describe, expect, it } from 'vitest'
import { LEVEL_LABEL, LEVEL_HELP, STATUS_COLOR, plainLevels, statusOf, levelLabel, rank } from '../labels'

describe('alert level wording', () => {
  it('uses the plain names officials see', () => {
    expect(LEVEL_LABEL).toEqual({ Normal: 'Normal', Watch: 'Moderate Alert', 'High Alert': 'High Alert', Critical: 'Critical Alert', Insufficient: 'Insufficient Data' })
    expect(levelLabel(null)).toBe('—')
  })
  it('every status has a colour and a help text (never colour alone)', () => {
    for (const k of Object.keys(LEVEL_LABEL) as Array<keyof typeof LEVEL_LABEL>) { expect(STATUS_COLOR[k]).toMatch(/^#/); expect(LEVEL_HELP[k].length).toBeGreaterThan(10) }
  })
  it('a Normal that data cannot confirm becomes Insufficient Data, but a raised level is never hidden', () => {
    expect(statusOf('Normal', 'insufficient')).toBe('Insufficient')
    expect(statusOf('High Alert', 'insufficient')).toBe('Insufficient')   // server only sends insufficient for Normal; the UI must still not invent a level
    expect(statusOf('High Alert', 'limited')).toBe('High Alert')
    expect(statusOf('Normal', 'ok')).toBe('Normal')
    expect(statusOf(null)).toBeNull()
  })
  it('orders levels by seriousness', () => { expect(rank('Critical')).toBeGreaterThan(rank('High Alert')); expect(rank('Watch')).toBeGreaterThan(rank('Normal')) })
  it('rewrites internal level names in free text', () => {
    expect(plainLevels('3 Watch districts; Watch+ alerts')).toBe('3 Moderate Alert districts; Moderate Alert or higher alerts')
    expect(plainLevels('Geospatial agent predicts spread; cross-check agents agree')).toBe('The spread analysis predicts spread; double-checks agree')
    expect(plainLevels('Watching the weather')).toBe('Watching the weather')   // only the whole word
  })
})
