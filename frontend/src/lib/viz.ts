import type { Band, Category, Freshness, Level } from './types'

/** Single-hue sequential ramp (light -> dark = low -> high). */
export const SEQ = ['#cce3fd', '#84b9f3', '#338ced', '#1b64be', '#0e3d7e']
export const NO_DATA = '#d4d4d8'

/** Readiness bands use the fixed status palette; they always render with an icon + text label too. */
export const BAND_COLOR: Record<Band, string> = { Ready: '#0aac23', Strained: '#fbb315', Overstretched: '#dc3c3d' }
export const BAND_ORDER: Band[] = ['Ready', 'Strained', 'Overstretched']

export const FRESH_COLOR: Record<Freshness, string> = { fresh: '#0aac23', aging: '#fbb315', stale: '#dc3c3d', missing: '#9c9c9c' }
export const FRESH_LABEL: Record<Freshness, string> = { fresh: 'Fresh', aging: 'Aging', stale: 'Stale', missing: 'No data' }

export const DISEASE_LABEL: Record<string, string> = {
  dengue: 'Dengue', malaria: 'Malaria', chikungunya: 'Chikungunya', diarrheal: 'Diarrhoeal disease', heat_illness: 'Heat illness',
}

export const per100k = (cases: number | null | undefined, pop: number) => (cases == null ? null : (cases / pop) * 100_000)

/** Quantile breaks (n classes) so a few outliers don't wash out the whole map. */
export function quantileBreaks(values: number[], n = 5): number[] {
  const v = values.filter((x) => Number.isFinite(x)).sort((a, b) => a - b)
  if (!v.length) return []
  const out: number[] = []
  for (let i = 1; i < n; i++) out.push(v[Math.min(v.length - 1, Math.floor((i / n) * v.length))])
  return out
}
export const classOf = (x: number, breaks: number[]) => breaks.filter((b) => x >= b).length

export const fmt = (n: number | null | undefined, digits = 0) =>
  n == null ? '—' : n.toLocaleString('en-IN', { maximumFractionDigits: digits, minimumFractionDigits: digits })
export const fmtDate = (iso: string | null | undefined) =>
  iso ? new Date(iso + (iso.length === 10 ? 'T00:00:00' : '')).toLocaleDateString('en-IN', { day: 'numeric', month: 'short', year: 'numeric' }) : '—'
export const fmtDateTime = (iso: string | null | undefined) =>
  iso ? new Date(iso).toLocaleString('en-IN', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' }) : '—'
export const esc = (s: string) => s.replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]!)

/** Risk levels use the fixed status palette; always shown with an icon + label (see RiskBadge). */
export const LEVEL_COLOR: Record<Level, string> = { Normal: '#0aac23', Watch: '#fbb315', 'High Alert': '#f18a59', Critical: '#dc3c3d' }
export const LEVELS: Level[] = ['Normal', 'Watch', 'High Alert', 'Critical']
export const CATEGORY_LABEL: Record<Category, string> = { vector_borne: 'Vector-borne', waterborne: 'Water-borne', heat: 'Heat' }
/** Categorical slots 1-3 (validated all-pairs): blue, orange, aqua. */
export const SERIES = ['#257de0', '#f47230', '#00b894']
export const fmtPct = (n: number | null | undefined, d = 0) => (n == null ? '—' : `${n.toLocaleString('en-IN', { maximumFractionDigits: d })}%`)

export const SUPPLY_NAME: Record<string, string> = { ors: 'ORS', iv_fluids: 'IV fluids', paracetamol: 'Paracetamol', act_antimalarial: 'ACT (antimalarial)', dengue_test_kits: 'Dengue test kits', zinc: 'Zinc', heatstroke_kits: 'Heatstroke kits' }
export const supplyName = (c: string) => SUPPLY_NAME[c] ?? c
