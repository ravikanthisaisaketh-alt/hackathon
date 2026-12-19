import { describe, expect, it } from 'vitest'
import { newSurvey, uuid } from '../offline'

describe('offline field records', () => {
  it('get unique client ids so resending can never create duplicates', () => { expect(new Set(Array.from({ length: 200 }, () => uuid())).size).toBe(200) })
  it('start as pending revision 1 with the entering user', () => {
    const s = newSurvey(7, { area_id: 3, kind: 'larval', visit_date: '2026-12-19', checked: 40, flagged: 5, households: null, notes: null })
    expect(s).toMatchObject({ user_id: 7, state: 'pending', revision: 1, server_id: null, checked: 40, flagged: 5 })
    expect(s.client_id.length).toBeGreaterThanOrEqual(8)
  })
})
