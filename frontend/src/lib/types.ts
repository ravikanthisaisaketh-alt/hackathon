export type Role = 'dmho' | 'field_worker' | 'admin'
export interface User { id: number; username: string; full_name: string; role: Role; district_id: number | null; district: string | null }

export type Band = 'Ready' | 'Strained' | 'Overstretched'
export type Freshness = 'fresh' | 'aging' | 'stale' | 'missing'

export interface FreshnessItem {
  key: string; label: string; provenance: 'live' | 'simulated' | 'uploaded' | 'mixed' | 'none'; status: Freshness
  last_data_date: string | null; last_updated: string | null; age: string | null; cadence: string; detail: string; records: number
}

export interface DiseaseCases {
  disease: string; name: string; risk_group: string; risk_group_label: string
  cases_last_week: number; districts_reporting: number; wow_change_pct_like_for_like: number | null
}
export interface WatchItem { district_id: number; district: string; score: number; band: Band; bed_occupancy_pct: number | null; low_stock_items: string[]; worst_facility_score: number | null }
export interface WeatherHighlight { district_id: number; district: string; rain_7d_mm: number; tmax_peak_c: number | null }

export interface Overview {
  latest_week: string | null
  state: { districts: number; population: number; facilities: number; beds_total: number; beds_occupied: number; icu_total: number; icu_occupied: number }
  cases: DiseaseCases[]; districts_not_reporting: string[]
  readiness_watchlist: WatchItem[]; readiness_bands: Record<Band, number>
  weather_hot: WeatherHighlight[]; weather_wet: WeatherHighlight[]
  freshness: FreshnessItem[]
}

export interface DistrictProps {
  id: number; code: string; name: string; region: string; hq_town: string; population: number; area_km2: number; density_per_km2: number
  cases_last: Record<string, number | null>; cases_prev: Record<string, number | null>; report_complete: boolean
  readiness_score: number | null; readiness_band: Band | null; bed_occupancy_pct: number | null; icu_occupancy_pct: number | null
  facilities: number; low_stock_items: string[]
  risk: (Record<Category, MapRisk> & { overall: { level: Level; score: number; level_7d: Level; score_7d: number; advisory: boolean; category?: Category; category_7d?: Category; data_status?: 'ok' | 'insufficient'; insufficient_categories?: Category[] } }) | null
}
export interface MapData {
  type: 'FeatureCollection'; latest_week: string | null; run: Meta['latest_run']
  features: { type: 'Feature'; geometry: GeoJSON.Geometry; properties: DistrictProps }[]
}

export interface Readiness {
  score: number | null; band: Band | null; flags: string[]
  components: Record<'beds' | 'icu' | 'staff' | 'supplies' | 'equipment', number | null>
}
export interface Facility {
  id: number; code: string; name: string; type: string; type_label: string; district_id: number; district: string
  is_simulated: boolean; as_of: string | null; data_age_days: number | null; freshness: Freshness
  beds: { total: number; occupied: number; occupancy_pct: number | null } | null
  icu: { total: number | null; occupied: number | null; occupancy_pct: number | null } | null
  ventilators: { total: number | null; in_use: number | null } | null
  readiness: Readiness
}
export interface Supply { item_code: string; item: string; unit: string; stock_units: number; avg_daily_use: number; days_cover: number | null; status: 'ok' | 'low' | 'critical'; as_of: string }
export interface FacilityDetail extends Facility {
  supplies: Supply[]
  status_detail: Record<string, number | null> | null
  history: { as_of: string; bed_occupancy_pct: number | null; icu_occupancy_pct: number | null }[]
}
export interface DistrictReadiness {
  district_id: number; district: string; code: string; facilities: number; reporting: number
  beds_total: number; beds_occupied: number; bed_occupancy_pct: number | null; icu_total: number; icu_occupied: number; icu_occupancy_pct: number | null
  readiness_score: number | null; readiness_band: Band | null; worst_facility_score: number | null
  bands: Record<Band, number>; stale_facilities: number; supply_cover_days: Record<string, number | null>; low_stock_items: string[]
}
export interface HospitalSummary {
  districts: DistrictReadiness[]
  state: { facilities: number; beds_total: number; beds_occupied: number; bed_occupancy_pct: number | null; icu_total: number; icu_occupied: number; icu_occupancy_pct: number | null; bands: Record<Band, number> }
  assumptions: string[]; supply_items: { code: string; name: string; unit: string; supports: string[] }[]; thresholds: { low_days: number; critical_days: number }
}

export interface Issue { row: number | null; field: string | null; message: string; severity: 'error' | 'warning' }
export interface IngestResult {
  kind: string; filename: string; dry_run: boolean; status: 'success' | 'partial' | 'failed'
  rows_received: number; rows_accepted: number; rows_rejected: number; inserted: number; updated: number
  error_count: number; warning_count: number; errors: Issue[]; warnings: Issue[]; run_id: number | null; message: string | null
}
export interface RunRow {
  id: number; kind: string; source: string; status: string; user: string | null; rows_received: number; rows_accepted: number
  rows_rejected: number; error_count: number; warning_count: number; message: string | null; started_at: string; finished_at: string | null
}

// ---------------- Sprint 2-4 ----------------
export type Level = 'Normal' | 'Watch' | 'High Alert' | 'Critical'
export type Category = 'vector_borne' | 'waterborne' | 'heat'
export interface Meta {
  scenario: { key: string; name: string; description: string } | null
  latest_run: { id: number; trigger: string; as_of_week: string | null; finished_at: string | null } | null
  llm: { available: boolean; model: string }
  levels: Level[]; categories: Record<Category, string>
}
export interface Factor { group: 'case_evidence' | 'weather' | 'projection' | 'spread'; label: string; points: number }
export interface DiseaseEvidence { growth: number; level_ratio: number; recent: number; prior: number; expected: number | null; sustained: number; E: number; anomaly: string | null; confidence: number }
export interface Projection { cases_next: number; cases_lo: number; cases_hi: number; rate_next: number; last_rate: number; interval: string; drivers: Record<string, number>; target_week: string }
export interface CatRisk {
  category: Category; score: number; level: Level; score_7d: number; level_7d: Level; evidence: number; weather: number; data_confidence: number
  weather_advisory: boolean; data_status?: 'ok' | 'limited' | 'insufficient'; data_note?: string | null; lead_disease: string; factors: Factor[]; diseases: Record<string, DiseaseEvidence>; projection: Projection | null
  spread: { from: string; pressure: number; km: number }[]; weather_range: [number, number] | null; weather_model: WeatherModel | null
}
export interface RankRow { data_status?: 'ok' | 'insufficient'; district_id: number; district: string; level: Level; score: number; category: Category; level_7d: Level; score_7d: number; category_7d: Category; advisory: boolean }
/** Validated community reports about the same district and disease category (environmental corroboration, never case evidence). */
export interface CommunityContext { sites: number; reports: number; largest_cluster: number; reinforces: boolean; inspection_recommended: boolean; text: string | null }
export interface AlertCard { id: number; district_id: number; district: string; category: Category; level: Level; status: string; escalated: boolean; headline: string; score: number | null; score_7d: number | null; top_factors: string[]; brief_id: number | null; community?: CommunityContext | null }
export interface RiskOverview {
  data_as_of?: DataAsOf; run: Meta['latest_run']; ranking: RankRow[]; alerts: AlertCard[]; counts: Record<Level, number>; counts_7d: Record<Level, number>; advisories: string[]
  moran_i: Record<string, number | null> | null
}
export interface MapRisk { data_status?: 'ok' | 'limited' | 'insufficient'; data_note?: string | null; score: number; level: Level; score_7d: number; level_7d: Level; weather_advisory: boolean; lead_disease: string; data_confidence: number }
export interface Anomaly { disease: string; disease_name: string; week_start: string; kind: string; z: number | null; observed: number | null; expected: number | null; confidence: number; explanation: string }
export interface Demand {
  gap_level: 'none' | 'watch' | 'shortfall'
  beds: { total: number; occupied: number; free: number; surge_needed: number; projected_occupancy_pct: number | null; gap: number }
  icu: { total: number; occupied: number; free: number; surge_needed: number; projected_occupancy_pct: number | null; gap: number }
  staff: { extra_nurses_needed: number; extra_doctors_needed: number; vacant_nurses: number; vacant_doctors: number }
  medicines: { item: string; name: string; unit: string; stock: number; current_daily_use: number; surge_units_7d: number; projected_need_7d: number; projected_days_cover: number | null; shortfall_units: number; status: 'ok' | 'tight' | 'shortfall' }[]
  assumptions: string[]; target_week: string
  diseases: Record<string, { predicted: number; baseline: number; surge: number }>
}
export interface WeatherPattern { id: string; label: string; rule: string; value: number; unit: string; threshold: number; strength: number; triggered: boolean; window: string; weight: number | null; kind: 'driver' | 'inhibitor'; note: string | null }
export interface WeatherModel { index: number; range: [number, number]; patterns: WeatherPattern[]; triggered: string[]; headline: string; by_disease?: Record<string, number>; lead_disease?: string; gates?: { dry: number; temperature: number } }
export interface WeatherAnalysis {
  models: Record<Category, WeatherModel>
  observed: Record<string, number>; forecast: { rain_7d_mm: number; rain_max_3d_mm: number; tmax_peak_c: number | null; heat_streak_days: number; heat_streak_range: [number, number]; apparent_tmax_peak_c: number | null }
  indices: { mosquito: number; flood: number; heat: number }; index_range: Record<string, [number, number]>
  uncertainty: { tmax_rmse_c: number; rain_rmse_mm: number | null; lead_growth: number; measured_tmax_rmse_c: number | null; measured_rain_rmse_mm: number | null; basis: string; n_days: number }
  forecast_vs_observed: { date: string; f_tmax: number; o_tmax: number; f_rain: number; o_rain: number }[]
}
export interface DistrictRisk {
  run: Meta['latest_run']; district: { id: number; name: string; region: string; population: number; density: number }
  overall: { level: Level; score: number; level_7d: Level; score_7d: number; advisory: boolean; data_status?: 'ok' | 'insufficient' } | null; rank: number | null
  data_as_of?: DataAsOf
  categories: Record<Category, CatRisk>; anomalies: Anomaly[]
  spatial: { kind: string; category: Category | null; from: string | null; to: string | null; strength: number; detail: Record<string, unknown> }[]
  demand: Demand | null; weather: WeatherAnalysis | null
  alerts: { id: number; category: Category; level: Level; status: string; headline: string }[]
  facilities: { id: number; name: string; type_label: string; readiness: number | null; band: Band | null; bed_occupancy_pct: number | null }[]
}
export interface Vote { agent: string; vote: 'agree' | 'disagree' | 'abstain'; confidence: number; reasoning: string }
export interface Crosscheck { issued: boolean; agrees: number; veto: boolean; consensus: string; votes: Vote[]; hold_reasons: string[]; capacity: { gap_level: string; note: string } }
export interface BriefItem { id: string; text: string; owner: string; due_days: number; why: string; source: string }
export interface BriefEvent { event: string; by: string; note: string | null; at: string }
export interface Brief {
  id: number; district_id: number; district: string; category: Category; category_label: string; priority: number; level: Level; title: string; summary: string
  items: BriefItem[]; rationale: { factors: Factor[]; score: number; score_7d: number; weather_advisory: boolean; crosscheck: Crosscheck | null; data_confidence: number }
  status: 'proposed' | 'approved' | 'modified' | 'rejected' | 'executed' | 'superseded'
  decided_by: string | null; decided_at: string | null; decision_note: string | null; executed_by: string | null; executed_at: string | null; events?: BriefEvent[]
}
export interface AlertFull {
  community?: CommunityContext | null
  id: number; district_id: number; district: string; category: Category; category_label: string; level: Level
  status: 'under_review' | 'open' | 'acknowledged' | 'assigned' | 'resolved' | 'dismissed'; escalated: boolean; escalate_at: string | null
  assigned_to: string | null; assigned_to_id: number | null; brief_id: number | null; headline: string; crosscheck: Crosscheck; opened_at: string; resolved_at: string | null; events?: BriefEvent[]
}
export interface EvidenceBar { label: string; value: number; value2?: number; level?: Level; status?: 'ok' | 'limited' | 'insufficient'; note?: string }
export interface Evidence {
  id: string; title: string; kind: 'bar' | 'stacked' | 'table'; unit?: string; data?: EvidenceBar[]; columns?: string[]; rows?: (string | number)[][]; source: string; link: string
}
export interface Confidence { level: 'High' | 'Medium' | 'Low'; score: number; reasons: { effect: '+' | '-' | 'info'; text: string }[] }
export interface AskResult {
  answer: string; mode: 'claude' | 'offline'; model?: string; notice?: string; sources?: string[]; as_of?: string | null
  interpreted?: string; confidence?: Confidence; references?: { label: string; link: string; evidence: string }[]; evidence?: Evidence[]; followups?: string[]
  data_as_of?: DataAsOf; insufficient?: boolean; chat?: boolean; data_gaps?: string[]; basis?: { id: string; title: string; kind: string; note: string }[]
}
export interface ReportRow { id: number; kind: 'daily' | 'weekly'; title: string; period: string; created_at: string; headline: string }
export interface Accuracy {
  generated_at: string; method: string; train_cutoff: string; eval_weeks: number; n_evaluations: number; surge_definition: string; base_rate: number | null
  categories: Record<string, { mae_model: number; mae_persistence: number; improvement_pct: number | null; total_pct_error: number
    alert_watch_plus: Conf; alert_high_plus: Conf; base_rate: number }>
  series: Record<string, { week: string; predicted: number; actual: number }[]>
}
export interface Conf { tp: number; fp: number; fn: number; tn: number; precision: number | null; recall: number | null; false_alarm_rate: number | null }
export interface ReportFull {
  id: number; kind: 'daily' | 'weekly'; title: string; period: string; created_at: string
  content: {
    as_of_week: string; headline: string; scenario: Meta['scenario']; levels_now: Record<Level, number>; levels_7d: Record<Level, number>
    top_districts: { district: string; level: Level; score: number; level_7d: Level; score_7d: number; category: string; why: string[] }[]
    alerts: { open: number; under_review: number; escalated: number; opened_in_period: number; resolved_in_period: number; list: { district: string; category: string; level: Level; status: string; escalated: boolean; headline: string }[] }
    briefs: { by_status: Record<string, number>; pending_approval: { district: string; title: string; priority: number }[]; decisions_in_period: number }
    data_quality: { mean_completeness_8w: number | null; missing_latest_report: string[]; anomalies_latest_week: Record<string, number>; notable: string[] }
    demand: { districts_with_gap: { district: string; gap: string; beds_gap: number; projected_occupancy_pct: number | null; short_items: string[] }[] }
    spread: { from: string; to: string; category: string; pressure: number }[]
    accuracy?: Accuracy; week_over_week?: { district: string; was: Level; now: Level }[]; pipeline_trace: { agent: string; summary: string }[]
  }
}
export interface PipelineRunRow { id: number; trigger: string; status: string; as_of_week: string | null; error: string | null; started_at: string; finished_at: string | null; duration_s: number | null
  steps?: { agent: string; duration_ms: number; summary: string }[]; summary?: { model_card?: Record<string, { mae_per_100k_model: number; mae_per_100k_persistence: number; r2_log: number | null; train_rows: number; holdout_rows: number }>; levels?: Record<Level, number>; briefs?: Record<string, number>; alerts?: Record<string, number> } }
export interface Thresholds { detection: { z_watch: number; z_alert: number; min_cases: number; min_ratio: number; window_weeks: number }; risk: { watch: number; high: number; critical: number }; weights: { evidence: number; weather: number; weather_gate: number } }
export interface CaseSeries { latest_week: string; series: { disease: string; week_start: string; cases: number | null; reported: boolean }[] }
export interface WeatherSeries { observed: { date: string; tmax_c: number | null; precip_mm: number | null }[]; forecast: { date: string; tmax_c: number | null; precip_mm: number | null; precip_prob_max_pct: number | null }[]; forecast_issued: string | null }
export interface DemandAssumptions {
  method: 'cases' | 'risk_flag' | 'higher_of'
  admission_rate: Record<string, number>; los_days: Record<string, number>; icu_rate: Record<string, number>; icu_los_days: number
  nurses_per_bed: number; doctors_per_bed: number; medicine_use_multiplier: number
  risk_flag: { incidence_pct: Record<string, number>; care_pct: number; blended_los_days: number; icu_pct_of_admissions: number }
  redistribution: { overload_pct: number; target_pct: number; receiver_ceiling_pct: number; max_transfer_km: number; med_low_days: number; med_target_days: number; med_surplus_days: number; min_transfer_beds: number }
}
export interface FacRef { id: number; name: string; type: string; district_id: number; district: string }
export interface Transfer {
  id: string; kind: 'beds' | 'icu' | 'medicine'; item: string | null; item_name: string | null; from: FacRef; to: FacRef; quantity: number; unit: string
  distance_km: number; cross_district: boolean; reason: string; location_check?: string; from_pct?: number; to_pct_before?: number; to_pct_after?: number; to_cover_days?: number; from_cover_days?: number
}
export interface FacilityProjection { id: number; name: string; type: string; beds_total: number; occupied: number; now_pct: number; projected: number; projected_pct: number; status: 'overloaded' | 'ok' | 'spare' }
export interface DemandDistrict {
  district_id: number; district: string; gap_level: 'none' | 'watch' | 'shortfall'; basis: string | null; method: string | null
  beds: Demand['beds']; icu: Demand['icu']; staff: Demand['staff']; medicines: Demand['medicines']
  scenario: { level: string; flagged: boolean; flagged_cases: number; admissions: number; beds_needed: number; icu_needed: number; incidence_pct?: number; care_pct?: number } | null
  base_case_forecast: { beds_surge: number; icu_surge: number } | null; facilities: FacilityProjection[]
  explanation?: DemandExplanation | null; unresolved?: Unresolved[]
}
export interface Unresolved { kind: 'beds' | 'icu' | 'medicine'; item_name?: string; facility: FacRef; excess: number; occupancy_pct?: number; reason: string }
export interface DemandOverview {
  run?: Meta['latest_run']; whatif?: boolean; method?: string; assumptions: string[]; assumptions_used: DemandAssumptions | null; target_week: string | null
  transfers: Transfer[]; districts: DemandDistrict[]; unresolved_total?: number; data_as_of?: DataAsOf
}
export interface AssumptionsInfo { saved: DemandAssumptions; defaults: DemandAssumptions; bounds: Record<string, [number, number]>; methods: string[]; note: string }

/** The real timestamp of the data behind an answer or a forecast (never the time it was generated). */
export interface DataAsOf { available: boolean; label: string; as_of: string | null; note?: string | null; stale?: string[]; sources: { key: string; label: string; when: string; kind: 'timestamp' | 'date' }[] }
/** Plain-language statement of what a hospital-demand estimate assumes. */
export interface DemandExplanation { headline: string; assumption: string; population: number; assumed: Record<string, unknown>; reference_period: string; limitations: string[]; details: string[]; method: string }
