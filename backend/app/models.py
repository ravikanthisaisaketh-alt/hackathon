"""ORM schema (Sprint 1 scope). Later sprints add: risk_scores, alerts, action_briefs, reports.

Conventions
- All dates are naive `Date`; all timestamps are naive UTC `DateTime` (see `utcnow`).
- `source` columns say where a row came from ("simulated", "csv_upload", "open-meteo...").
  Simulated data is therefore always distinguishable from real data.
- No patient-level data anywhere: only district/facility aggregates.
"""
from datetime import date, datetime, timezone

from sqlalchemy import (
    JSON, Boolean, Date, DateTime, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True)
    full_name: Mapped[str] = mapped_column(String(128))
    role: Mapped[str] = mapped_column(String(16))  # dmho | field_worker | admin
    password_hash: Mapped[str] = mapped_column(String(128))
    district_id: Mapped[int | None] = mapped_column(ForeignKey("districts.id"))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Disease(Base):
    __tablename__ = "diseases"
    code: Mapped[str] = mapped_column(String(32), primary_key=True)
    name: Mapped[str] = mapped_column(String(64))
    risk_group: Mapped[str] = mapped_column(String(16))  # vector_borne | waterborne | heat


class District(Base):
    __tablename__ = "districts"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(8), unique=True)
    name: Mapped[str] = mapped_column(String(64), unique=True)
    region: Mapped[str] = mapped_column(String(32))
    hq_town: Mapped[str] = mapped_column(String(64))
    population: Mapped[int] = mapped_column(Integer)
    population_basis: Mapped[str] = mapped_column(String(200))
    area_km2: Mapped[float] = mapped_column(Float)
    # Anchor point (HQ, guaranteed inside the polygon). Weather is fetched for this point.
    lat: Mapped[float] = mapped_column(Float)
    lon: Mapped[float] = mapped_column(Float)
    geometry: Mapped[dict] = mapped_column(JSON)  # GeoJSON geometry -> PostGIS geometry later

    @property
    def density(self) -> float:
        return self.population / self.area_km2 if self.area_km2 else 0.0


class DistrictAdjacency(Base):
    """Symmetric: both (a,b) and (b,a) are stored. Used by the Sprint 3 spread agent."""
    __tablename__ = "district_adjacency"
    district_id: Mapped[int] = mapped_column(ForeignKey("districts.id"), primary_key=True)
    neighbor_id: Mapped[int] = mapped_column(ForeignKey("districts.id"), primary_key=True)


class IngestionRun(Base):
    """Audit log of every data load; also drives the freshness indicators."""
    __tablename__ = "ingestion_runs"
    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(32))  # cases | hospital_status | hospital_supplies | weather_forecast | weather_archive | seed
    source_name: Mapped[str] = mapped_column(String(200))  # filename or provider
    status: Mapped[str] = mapped_column(String(16))  # success | partial | failed
    rows_received: Mapped[int] = mapped_column(Integer, default=0)
    rows_accepted: Mapped[int] = mapped_column(Integer, default=0)
    rows_rejected: Mapped[int] = mapped_column(Integer, default=0)
    errors: Mapped[list] = mapped_column(JSON, default=list)  # capped sample of row errors
    warnings: Mapped[list] = mapped_column(JSON, default=list)
    message: Mapped[str | None] = mapped_column(Text)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    started_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime)


class WeeklyCase(Base):
    """Aggregate weekly case count per district x disease. `cases` NULL = report missing (a gap,
    not a zero) — the anomaly agent must be able to tell the two apart."""
    __tablename__ = "weekly_cases"
    id: Mapped[int] = mapped_column(primary_key=True)
    district_id: Mapped[int] = mapped_column(ForeignKey("districts.id"))
    disease_code: Mapped[str] = mapped_column(ForeignKey("diseases.code"))
    week_start: Mapped[date] = mapped_column(Date)  # Monday
    cases: Mapped[int | None] = mapped_column(Integer)
    report_status: Mapped[str] = mapped_column(String(10), default="reported")  # reported | missing
    source: Mapped[str] = mapped_column(String(32), default="simulated")  # simulated | csv_upload
    run_id: Mapped[int | None] = mapped_column(ForeignKey("ingestion_runs.id"))
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)
    __table_args__ = (
        UniqueConstraint("district_id", "disease_code", "week_start"),
        Index("ix_weekly_cases_week", "week_start"),
    )


class Facility(Base):
    __tablename__ = "facilities"
    id: Mapped[int] = mapped_column(primary_key=True)
    district_id: Mapped[int] = mapped_column(ForeignKey("districts.id"))
    code: Mapped[str] = mapped_column(String(24), unique=True)
    name: Mapped[str] = mapped_column(String(128))
    type: Mapped[str] = mapped_column(String(8))  # TH teaching | DH district | AH area | CHC
    lat: Mapped[float] = mapped_column(Float)
    lon: Mapped[float] = mapped_column(Float)
    is_simulated: Mapped[bool] = mapped_column(Boolean, default=True)
    district: Mapped[District] = relationship()


class HospitalStatus(Base):
    """Point-in-time capacity/staffing/equipment snapshot per facility (weekly cadence)."""
    __tablename__ = "hospital_status"
    id: Mapped[int] = mapped_column(primary_key=True)
    facility_id: Mapped[int] = mapped_column(ForeignKey("facilities.id"))
    as_of: Mapped[date] = mapped_column(Date)
    general_beds_total: Mapped[int] = mapped_column(Integer)
    general_beds_occupied: Mapped[int] = mapped_column(Integer)
    icu_beds_total: Mapped[int | None] = mapped_column(Integer)
    icu_beds_occupied: Mapped[int | None] = mapped_column(Integer)
    isolation_beds_total: Mapped[int | None] = mapped_column(Integer)
    isolation_beds_occupied: Mapped[int | None] = mapped_column(Integer)
    ventilators_total: Mapped[int | None] = mapped_column(Integer)
    ventilators_in_use: Mapped[int | None] = mapped_column(Integer)
    oxygen_cylinders_available: Mapped[int | None] = mapped_column(Integer)
    ambulances_available: Mapped[int | None] = mapped_column(Integer)
    doctors_sanctioned: Mapped[int | None] = mapped_column(Integer)
    doctors_present: Mapped[int | None] = mapped_column(Integer)
    nurses_sanctioned: Mapped[int | None] = mapped_column(Integer)
    nurses_present: Mapped[int | None] = mapped_column(Integer)
    source: Mapped[str] = mapped_column(String(32), default="simulated")
    run_id: Mapped[int | None] = mapped_column(ForeignKey("ingestion_runs.id"))
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)
    __table_args__ = (UniqueConstraint("facility_id", "as_of"),)


class HospitalSupply(Base):
    """Stock of one tracked medicine/consumable at one facility at a point in time."""
    __tablename__ = "hospital_supplies"
    id: Mapped[int] = mapped_column(primary_key=True)
    facility_id: Mapped[int] = mapped_column(ForeignKey("facilities.id"))
    as_of: Mapped[date] = mapped_column(Date)
    item_code: Mapped[str] = mapped_column(String(32))  # see reference.SUPPLY_ITEMS
    stock_units: Mapped[int] = mapped_column(Integer)
    avg_daily_use: Mapped[float] = mapped_column(Float)
    source: Mapped[str] = mapped_column(String(32), default="simulated")
    run_id: Mapped[int | None] = mapped_column(ForeignKey("ingestion_runs.id"))
    __table_args__ = (UniqueConstraint("facility_id", "as_of", "item_code"),)


class WeatherObservation(Base):
    """What the weather actually was (model analysis / reanalysis from Open-Meteo)."""
    __tablename__ = "weather_observations"
    id: Mapped[int] = mapped_column(primary_key=True)
    district_id: Mapped[int] = mapped_column(ForeignKey("districts.id"))
    date: Mapped[date] = mapped_column(Date)
    tmax_c: Mapped[float | None] = mapped_column(Float)
    tmin_c: Mapped[float | None] = mapped_column(Float)
    apparent_tmax_c: Mapped[float | None] = mapped_column(Float)
    precip_mm: Mapped[float | None] = mapped_column(Float)
    rh_mean_pct: Mapped[float | None] = mapped_column(Float)
    source: Mapped[str] = mapped_column(String(40))
    fetched_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    __table_args__ = (UniqueConstraint("district_id", "date"), Index("ix_weather_obs_date", "date"))


class WeatherForecast(Base):
    """Forecast for `target_date` as issued on `issued_date`. Kept (not overwritten) so we can later
    compare forecast vs observed and quantify forecast error/uncertainty."""
    __tablename__ = "weather_forecasts"
    id: Mapped[int] = mapped_column(primary_key=True)
    district_id: Mapped[int] = mapped_column(ForeignKey("districts.id"))
    target_date: Mapped[date] = mapped_column(Date)
    issued_date: Mapped[date] = mapped_column(Date)
    tmax_c: Mapped[float | None] = mapped_column(Float)
    tmin_c: Mapped[float | None] = mapped_column(Float)
    apparent_tmax_c: Mapped[float | None] = mapped_column(Float)
    precip_mm: Mapped[float | None] = mapped_column(Float)
    precip_prob_max_pct: Mapped[float | None] = mapped_column(Float)
    rh_mean_pct: Mapped[float | None] = mapped_column(Float)
    source: Mapped[str] = mapped_column(String(40))
    fetched_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    __table_args__ = (
        UniqueConstraint("district_id", "target_date", "issued_date"),
        Index("ix_weather_fc_target", "target_date"),
    )


# =====================================================================================================
# Sprint 2-4: agent pipeline outputs. Everything the dashboard reads is pre-computed by a pipeline run
# (tagged with run_id) so page loads are plain indexed reads.
# =====================================================================================================
class AppConfig(Base):
    """Small key/value store for tunables (detection thresholds, scenario flag)."""
    __tablename__ = "app_config"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[dict] = mapped_column(JSON)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class PipelineRun(Base):
    __tablename__ = "pipeline_runs"
    id: Mapped[int] = mapped_column(primary_key=True)
    trigger: Mapped[str] = mapped_column(String(24))          # scheduler | manual | demo | test
    status: Mapped[str] = mapped_column(String(12))           # running | success | failed
    as_of_week: Mapped[date | None] = mapped_column(Date)    # latest surveillance week used
    steps: Mapped[list] = mapped_column(JSON, default=list)   # per-agent trace (summary, duration, notes)
    summary: Mapped[dict] = mapped_column(JSON, default=dict)
    error: Mapped[str | None] = mapped_column(Text)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    started_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime)


class RiskScore(Base):
    """One row per district x risk category per run. `*_7d` is the forward (next ~7 days) estimate."""
    __tablename__ = "risk_scores"
    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("pipeline_runs.id"), index=True)
    district_id: Mapped[int] = mapped_column(ForeignKey("districts.id"))
    category: Mapped[str] = mapped_column(String(16))         # vector_borne | waterborne | heat
    score: Mapped[float] = mapped_column(Float)
    level: Mapped[str] = mapped_column(String(12))            # Normal | Watch | High Alert | Critical
    score_7d: Mapped[float] = mapped_column(Float)
    level_7d: Mapped[str] = mapped_column(String(12))
    evidence: Mapped[float] = mapped_column(Float)            # 0-1 case-evidence component
    weather: Mapped[float] = mapped_column(Float)             # 0-1 weather factor
    data_confidence: Mapped[float] = mapped_column(Float)     # 0-1
    weather_advisory: Mapped[bool] = mapped_column(Boolean, default=False)
    detail: Mapped[dict] = mapped_column(JSON, default=dict)  # factors, per-disease breakdown, forecast+interval, spread notes
    __table_args__ = (UniqueConstraint("run_id", "district_id", "category"),)


class Anomaly(Base):
    __tablename__ = "anomalies"
    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("pipeline_runs.id"), index=True)
    district_id: Mapped[int] = mapped_column(ForeignKey("districts.id"))
    disease_code: Mapped[str] = mapped_column(String(32))
    week_start: Mapped[date] = mapped_column(Date)
    kind: Mapped[str] = mapped_column(String(24))  # real_spike | unconfirmed_spike | elevated | reporting_gap | under_reported | backlog_artifact
    z_score: Mapped[float | None] = mapped_column(Float)
    observed: Mapped[float | None] = mapped_column(Float)
    expected: Mapped[float | None] = mapped_column(Float)
    confidence: Mapped[float] = mapped_column(Float, default=0.5)
    explanation: Mapped[str] = mapped_column(Text)


class SpatialSignal(Base):
    """Geospatial agent output: hotspots/clusters and predicted spread edges."""
    __tablename__ = "spatial_signals"
    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("pipeline_runs.id"), index=True)
    kind: Mapped[str] = mapped_column(String(12))             # hotspot | cluster | spread
    category: Mapped[str | None] = mapped_column(String(16))
    district_id: Mapped[int | None] = mapped_column(ForeignKey("districts.id"))
    target_id: Mapped[int | None] = mapped_column(ForeignKey("districts.id"))
    strength: Mapped[float] = mapped_column(Float)
    detail: Mapped[dict] = mapped_column(JSON, default=dict)


class DemandForecast(Base):
    __tablename__ = "demand_forecasts"
    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("pipeline_runs.id"), index=True)
    district_id: Mapped[int] = mapped_column(ForeignKey("districts.id"))
    detail: Mapped[dict] = mapped_column(JSON)                # beds/ICU/meds/staff demand vs capacity + assumptions
    gap_level: Mapped[str] = mapped_column(String(12))        # none | watch | shortfall
    __table_args__ = (UniqueConstraint("run_id", "district_id"),)


class ActionBrief(Base):
    """AI-drafted preventive action plan. Human-in-the-loop: nothing is 'executed' without approval."""
    __tablename__ = "action_briefs"
    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("pipeline_runs.id"))
    district_id: Mapped[int] = mapped_column(ForeignKey("districts.id"), index=True)
    category: Mapped[str] = mapped_column(String(16))
    priority: Mapped[int] = mapped_column(Integer)            # 1 (urgent) .. 3
    level: Mapped[str] = mapped_column(String(12))
    title: Mapped[str] = mapped_column(String(200))
    summary: Mapped[str] = mapped_column(Text)
    items: Mapped[list] = mapped_column(JSON)                 # [{id,text,owner,due_days,why}]
    rationale: Mapped[dict] = mapped_column(JSON, default=dict)  # risk factors, crosscheck trace, demand gaps
    status: Mapped[str] = mapped_column(String(16), default="proposed")  # proposed|approved|modified|rejected|executed|superseded
    decided_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime)
    decision_note: Mapped[str | None] = mapped_column(Text)
    executed_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    executed_at: Mapped[datetime | None] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class ActionEvent(Base):
    """Immutable history for briefs and alerts (who did what, when)."""
    __tablename__ = "action_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    brief_id: Mapped[int | None] = mapped_column(ForeignKey("action_briefs.id"), index=True)
    alert_id: Mapped[int | None] = mapped_column(ForeignKey("alerts.id"), index=True)
    event: Mapped[str] = mapped_column(String(24))
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    note: Mapped[str | None] = mapped_column(Text)
    data: Mapped[dict | None] = mapped_column(JSON)
    at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Alert(Base):
    __tablename__ = "alerts"
    id: Mapped[int] = mapped_column(primary_key=True)
    district_id: Mapped[int] = mapped_column(ForeignKey("districts.id"), index=True)
    category: Mapped[str] = mapped_column(String(16))
    level: Mapped[str] = mapped_column(String(12))
    status: Mapped[str] = mapped_column(String(16), default="open")  # under_review|open|acknowledged|assigned|resolved|dismissed
    escalated: Mapped[bool] = mapped_column(Boolean, default=False)
    escalate_at: Mapped[datetime | None] = mapped_column(DateTime)
    assigned_to: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    brief_id: Mapped[int | None] = mapped_column(ForeignKey("action_briefs.id"))
    crosscheck: Mapped[dict] = mapped_column(JSON, default=dict)     # verifier votes + reasoning (traceable)
    headline: Mapped[str] = mapped_column(String(240))
    opened_run_id: Mapped[int] = mapped_column(ForeignKey("pipeline_runs.id"))
    opened_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class Report(Base):
    __tablename__ = "reports"
    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(8))              # daily | weekly
    period_label: Mapped[str] = mapped_column(String(40))
    run_id: Mapped[int | None] = mapped_column(ForeignKey("pipeline_runs.id"))
    title: Mapped[str] = mapped_column(String(200))
    content: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class ModelVersion(Base):
    """Simple model version history (9.4 #10). A new version is registered when the risk method, thresholds, features or
    training settings change; each pipeline run of the same configuration just updates the latest version's usage."""
    __tablename__ = "model_versions"
    id: Mapped[int] = mapped_column(primary_key=True)
    label: Mapped[str] = mapped_column(String(16), unique=True)          # v1, v2, ...
    fingerprint: Mapped[str] = mapped_column(String(40), index=True)
    config: Mapped[dict] = mapped_column(JSON)                           # risk + detection settings, features, XGBoost params, code version
    changes: Mapped[list] = mapped_column(JSON, default=list)            # human-readable diff from the previous version
    model_card: Mapped[dict] = mapped_column(JSON, default=dict)         # holdout metrics at the latest training
    first_run_id: Mapped[int | None] = mapped_column(ForeignKey("pipeline_runs.id"))
    last_run_id: Mapped[int | None] = mapped_column(ForeignKey("pipeline_runs.id"))
    runs: Mapped[int] = mapped_column(Integer, default=1)
    trained_through: Mapped[date | None] = mapped_column(Date)           # latest surveillance week the model was trained on
    notes: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class CommunityReport(Base):
    """Citizen / field-worker report of an ENVIRONMENTAL hazard (stagnant water, mosquito breeding, heat concern) — 9.4 #11.
    Deliberately holds no personal or health data: no name, phone, e-mail or patient information. `reporter_hash` is a one-way keyed hash
    used only to stop one person counting as several independent confirmations."""
    __tablename__ = "community_reports"
    id: Mapped[int] = mapped_column(primary_key=True)
    ref: Mapped[str] = mapped_column(String(16), unique=True)            # what the reporter is given; also their only way to check status
    type: Mapped[str] = mapped_column(String(24))                        # stagnant_water | mosquito_breeding | heat_concern
    district_id: Mapped[int] = mapped_column(ForeignKey("districts.id"), index=True)
    area: Mapped[str | None] = mapped_column(String(120))
    lat: Mapped[float | None] = mapped_column(Float)
    lon: Mapped[float | None] = mapped_column(Float)
    location_basis: Mapped[str] = mapped_column(String(8))               # gps | manual
    accuracy_m: Mapped[float | None] = mapped_column(Float)
    description: Mapped[str | None] = mapped_column(String(300))
    photo: Mapped[str | None] = mapped_column(String(80))                # file name under the upload dir (EXIF stripped, re-encoded)
    status: Mapped[str] = mapped_column(String(12), default="pending")   # pending | validated | assigned | resolved | dismissed | duplicate
    source: Mapped[str] = mapped_column(String(12), default="citizen")   # citizen | staff
    score: Mapped[int] = mapped_column(Integer, default=0)               # validation evidence points
    duplicate_of: Mapped[int | None] = mapped_column(ForeignKey("community_reports.id"))
    reporters: Mapped[list] = mapped_column(JSON, default=list)          # distinct reporter hashes confirming this site (canonical reports only)
    confirmations: Mapped[int] = mapped_column(Integer, default=0)       # number of OTHER distinct reporters who confirmed it
    reporter_hash: Mapped[str | None] = mapped_column(String(24))
    assigned_to: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    events: Mapped[list] = mapped_column(JSON, default=list)             # audit trail: [{at, by, action, note}]
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    validated_at: Mapped[datetime | None] = mapped_column(DateTime)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class FieldArea(Base):
    """A reporting unit for field surveillance (ward / village cluster). Simulated labels until the department supplies its real list."""
    __tablename__ = "field_areas"
    id: Mapped[int] = mapped_column(primary_key=True)
    district_id: Mapped[int] = mapped_column(ForeignKey("districts.id"), index=True)
    code: Mapped[str] = mapped_column(String(16), unique=True)
    name: Mapped[str] = mapped_column(String(80))
    kinds: Mapped[list] = mapped_column(JSON, default=lambda: ["larval", "water"])   # inspection kinds expected every cycle
    cadence_days: Mapped[int] = mapped_column(Integer, default=7)
    is_simulated: Mapped[bool] = mapped_column(Boolean, default=True)


class FieldSurvey(Base):
    """One inspection record entered by a field worker, possibly while offline. Aggregated environmental counts only — no household names, no patient data.
    `client_id` is generated on the device and makes re-sending safe (idempotent)."""
    __tablename__ = "field_surveys"
    id: Mapped[int] = mapped_column(primary_key=True)
    client_id: Mapped[str] = mapped_column(String(64), unique=True)
    device_id: Mapped[str] = mapped_column(String(64))
    area_id: Mapped[int] = mapped_column(ForeignKey("field_areas.id"), index=True)
    district_id: Mapped[int] = mapped_column(ForeignKey("districts.id"), index=True)
    kind: Mapped[str] = mapped_column(String(12))                         # larval | water | heat
    visit_date: Mapped[date] = mapped_column(Date)
    checked: Mapped[int] = mapped_column(Integer)                         # containers / water sources / cooling points inspected
    flagged: Mapped[int] = mapped_column(Integer)                         # of which positive for larvae / unsafe / lacking water or shade
    households: Mapped[int | None] = mapped_column(Integer)
    notes: Mapped[str | None] = mapped_column(String(200))
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    revision: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[str] = mapped_column(String(12), default="accepted")   # accepted | conflict | superseded
    conflict_with: Mapped[list] = mapped_column(JSON, default=list)       # ids of the records this one disagrees with
    source: Mapped[str] = mapped_column(String(12), default="field_app")  # field_app | simulated
    client_created_at: Mapped[datetime | None] = mapped_column(DateTime)  # when it was entered on the device (UTC)
    received_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)
    __table_args__ = (Index("ix_field_survey_slot", "area_id", "kind", "visit_date"),)


class ChatMessage(Base):
    """Ask-AI conversation memory, one thread per signed-in user. Holds only the question/answer text and the answer's display data
    (district-level aggregates) — never patient data."""
    __tablename__ = "chat_messages"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    role: Mapped[str] = mapped_column(String(10))                     # user | assistant
    content: Mapped[str] = mapped_column(Text)
    meta: Mapped[dict | None] = mapped_column(JSON)                   # evidence, confidence, data-as-of ... (assistant messages)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
