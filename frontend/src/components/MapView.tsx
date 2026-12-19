import L from 'leaflet'
import { useEffect, useMemo } from 'react'
import { GeoJSON, MapContainer, Marker, useMap } from 'react-leaflet'
import type { Layer, PathOptions } from 'leaflet'
import type { Feature, Geometry } from 'geojson'
import type { Category, DistrictProps, MapData } from '@/lib/types'
import { BAND_COLOR, DISEASE_LABEL, LEVEL_COLOR, NO_DATA, SEQ, classOf, esc, fmt, per100k, quantileBreaks } from '@/lib/viz'

export type MapLayerKind = 'risk' | 'cases' | 'readiness'
export type RiskView = { category: 'overall' | Category; horizon: 'now' | '7d' }

export function riskOf(p: DistrictProps, v: RiskView) {
  if (!p.risk) return null
  const r = v.category === 'overall' ? p.risk.overall : p.risk[v.category]
  return r ? { level: v.horizon === 'now' ? r.level : r.level_7d, score: v.horizon === 'now' ? r.score : r.score_7d, advisory: 'weather_advisory' in r ? r.weather_advisory : (r as { advisory: boolean }).advisory } : null
}
type F = Feature<Geometry, DistrictProps>

const AP_BOUNDS: [[number, number], [number, number]] = [[12.5, 76.7], [19.95, 84.9]]

/** No third-party basemap on purpose: the choropleth is the content, and it keeps the app usable offline. */
function Setup() {
  const map = useMap()
  useEffect(() => {
    map.fitBounds(AP_BOUNDS, { padding: [2, 2] })
    // District name labels only when zoomed in far enough not to collide
    const sync = () => map.getContainer().classList.toggle('labels-on', map.getZoom() >= 8.5)
    map.on('zoomend', sync)
    sync()
    return () => { map.off('zoomend', sync) }
  }, [map])
  return null
}

export function caseRate(p: DistrictProps, disease: string) { return per100k(p.cases_last[disease], p.population) }

export function legendFor(data: MapData, disease: string) {
  const vals = data.features.map((f) => caseRate(f.properties, disease)).filter((x): x is number => x != null)
  const breaks = quantileBreaks(vals, 5)
  const lo = vals.length ? Math.min(...vals) : 0
  return { breaks, labels: SEQ.map((_, i) => `${fmt(i === 0 ? lo : breaks[i - 1], 1)}${i === SEQ.length - 1 ? '+' : ` – ${fmt(breaks[i], 1)}`}`) }
}

interface Props { data: MapData; layer: MapLayerKind; disease: string; risk: RiskView; selectedId: number | null; onSelect: (id: number) => void }

export default function MapView({ data, layer, disease, risk, selectedId, onSelect }: Props) {
  const { breaks } = useMemo(() => legendFor(data, disease), [data, disease])
  const centers = useMemo(() => data.features.map((f) => {
    const b = L.geoJSON(f as never).getBounds()
    return { id: f.properties.id, name: f.properties.name, pos: b.getCenter() }
  }), [data])

  const style = (f?: F): PathOptions => {
    const p = f!.properties
    let fill = NO_DATA
    if (layer === 'readiness') fill = p.readiness_band ? BAND_COLOR[p.readiness_band] : NO_DATA
    else if (layer === 'risk') { const r = riskOf(p, risk); fill = r ? LEVEL_COLOR[r.level] : NO_DATA }
    else {
      const r = caseRate(p, disease)
      fill = r == null ? NO_DATA : SEQ[classOf(r, breaks)]
    }
    const sel = p.id === selectedId
    const gap = layer === 'cases' && caseRate(p, disease) == null
    return { fillColor: fill, fillOpacity: layer === 'cases' ? 0.9 : 0.8, color: sel ? '#111' : '#fff', weight: sel ? 2.5 : 1, dashArray: gap ? '4 3' : undefined }
  }

  const onEach = (f: Feature<Geometry, DistrictProps>, l: Layer) => {
    const p = f.properties
    const r = caseRate(p, disease)
    const name = esc(DISEASE_LABEL[disease] ?? disease)
    const rk = riskOf(p, risk)
    const body = layer === 'risk'
      ? (rk ? `Risk (${risk.horizon === 'now' ? 'now' : 'next 7 days'}): <b>${esc(rk.level)}</b> · score ${fmt(rk.score, 0)}${rk.advisory ? '<br/>Weather advisory (no case evidence yet)' : ''}` : 'No risk run yet')
      : layer === 'readiness'
      ? `Readiness: <b>${fmt(p.readiness_score, 0)}</b> ${p.readiness_band ? `(${esc(p.readiness_band)})` : ''}<br/>Bed occupancy: ${fmt(p.bed_occupancy_pct, 0)}%`
      : r == null ? `${name}: <b>no report this week</b>` : `${name}: <b>${fmt(r, 1)}</b> per 100k<br/>${fmt(p.cases_last[disease])} cases`
    l.bindTooltip(`<b>${esc(p.name)}</b><br/>${body}`, { sticky: true, className: 'ews-tip' })
    l.on('click', () => onSelect(p.id))
  }

  return (
    <MapContainer bounds={AP_BOUNDS} zoomSnap={0.25} className="h-[480px] w-full rounded-xl md:h-[640px]" scrollWheelZoom={false}
      attributionControl={false} aria-label="Map of Andhra Pradesh districts">
      <Setup />
      {/* key forces a restyle when the layer / disease / selection changes */}
      <GeoJSON key={`${layer}-${disease}-${risk.category}-${risk.horizon}-${selectedId}-${data.latest_week}-${data.run?.id}`} data={data as never} style={style as never} onEachFeature={onEach as never} />
      {centers.map((c) => (
        <Marker key={c.id} position={c.pos} interactive={false} keyboard={false}
          icon={L.divIcon({ className: 'ews-label', html: esc(c.name), iconSize: [0, 0] })} />
      ))}
    </MapContainer>
  )
}
