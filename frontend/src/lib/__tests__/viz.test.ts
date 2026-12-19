import { describe, expect, it } from 'vitest'
import { classOf, fmt, per100k, quantileBreaks } from '../viz'

describe('number formatting never turns missing into zero', () => {
  it('shows a dash for missing values and real zeros as 0', () => { expect(fmt(null)).toBe('—'); expect(fmt(undefined)).toBe('—'); expect(fmt(0)).toBe('0') })
  it('uses Indian digit grouping', () => { expect(fmt(2063700)).toBe('20,63,700') })
  it('per-100k of a missing report is missing, not 0', () => { expect(per100k(null, 1_000_000)).toBeNull(); expect(per100k(0, 1_000_000)).toBe(0); expect(per100k(50, 1_000_000)).toBe(5) })
})
describe('map classes', () => {
  it('quantile breaks split values into classes and handle empty input', () => {
    expect(quantileBreaks([])).toEqual([])
    const b = quantileBreaks([1, 2, 3, 4, 5, 6, 7, 8, 9, 10], 5)
    expect(b).toHaveLength(4)
    expect([1, 10].map((x) => classOf(x, b))).toEqual([0, 4])
  })
})
