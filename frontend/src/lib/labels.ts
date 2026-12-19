/** Plain-language names for the platform's technical vocabulary. The server keeps its internal level names (Watch, High Alert, Critical);
 *  everything an official reads goes through these helpers so wording and colours stay identical on every page. */
import type { Level } from './types'

export type Status = Level | 'Insufficient'
export type DataStatus = 'ok' | 'limited' | 'insufficient' | null | undefined

export const LEVEL_LABEL: Record<Status, string> = { Normal: 'Normal', Watch: 'Moderate Alert', 'High Alert': 'High Alert', Critical: 'Critical Alert', Insufficient: 'Insufficient Data' }
export const LEVEL_HELP: Record<Status, string> = {
  Normal: 'Nothing unusual in the reported cases.',
  Watch: 'Early signs worth watching: cases are starting to rise or weather conditions are unfavourable.',
  'High Alert': 'Cases are clearly rising. Preventive action is recommended.',
  Critical: 'A serious and fast-growing situation. Immediate action is recommended.',
  Insufficient: 'Not enough reported data to judge. This is NOT the same as low risk.',
}
export const STATUS_COLOR: Record<Status, string> = { Normal: '#0aac23', Watch: '#fbb315', 'High Alert': '#f18a59', Critical: '#dc3c3d', Insufficient: '#8a8a93' }
export const STATUS_ORDER: Status[] = ['Critical', 'High Alert', 'Watch', 'Normal', 'Insufficient']

/** The status an official should see: a Normal level that cannot be confirmed because data is missing is shown as Insufficient Data. */
export const statusOf = (level: Level | null | undefined, dataStatus?: DataStatus): Status | null => (!level ? null : dataStatus === 'insufficient' ? 'Insufficient' : level)
export const levelLabel = (l: Status | null | undefined) => (l ? LEVEL_LABEL[l] : '—')
export const rank = (l: Level) => ['Normal', 'Watch', 'High Alert', 'Critical'].indexOf(l)

/** Plain wording for statuses in free text coming from the server. */
export function plainLevels(s: string): string {
  return s.replace(/\bWatch\+/g, 'Moderate Alert or higher').replace(/\bWatch\b/g, 'Moderate Alert')
    .replace(/\bGeospatial agent\b/g, 'The spread analysis').replace(/cross-check agents?/gi, 'double-checks').replace(/preventive-action agent/gi, 'system')
}

export const CATEGORY_PLAIN = {
  vector_borne: { name: 'Mosquito-borne diseases', short: 'Mosquito-borne', diseases: 'Dengue, malaria, chikungunya' },
  waterborne: { name: 'Water-borne diseases', short: 'Water-borne', diseases: 'Diarrhoeal disease' },
  heat: { name: 'Heat illness', short: 'Heat', diseases: 'Heatstroke and heat exhaustion' },
} as const

/** Short help texts shown in tooltips (technical detail lives behind "View details"). */
export const HELP = {
  riskLevel: 'The level is judged mainly from how fast reported cases are rising. Weather is a contributing factor, never proof of an outbreak.',
  expectedRange: 'The range in which next week’s cases are likely to fall. Real numbers can fall outside it.',
  unusual: 'Weeks where reported cases look different from what is normal for this district and season.',
  dataConfidence: 'How complete and recent the reports behind this assessment are.',
  planning: 'A planning estimate based on stated assumptions. It is not a prediction.',
} as const
