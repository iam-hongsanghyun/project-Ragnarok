/**
 * AssetRiskMap — leaflet map of a physical-risk portfolio's assets.
 *
 * Ported from climaterisk's `components/ResultsMap.tsx` (risk-colored circle
 * markers sized/colored by EAI) merged with `MapView.tsx`'s facility markers,
 * onto Ragnarok's own map conventions — read from
 * `src/model/editor/sld/MapPane.tsx` (tile layer URL/attribution, `NoZoomAnimation`,
 * `FitToBounds`, `.map-frame`/`.leaflet-map`/`.map-legend` classes) rather than
 * climaterisk's maplibre-gl styling. This is its own component (not a MapPane
 * edit) since the data shape (portfolio assets + per-peril EAI) is entirely
 * different from the network model MapPane renders.
 */
import React, { useMemo } from 'react';
import { CircleMarker, MapContainer, Popup, TileLayer, Tooltip } from 'react-leaflet';
import { BASEMAP_ATTRIBUTION, BASEMAP_MAX_NATIVE_ZOOM, BASEMAP_URL } from 'app/map/basemap';
import { LatLngBoundsExpression } from 'leaflet';
import { FitToBounds } from 'app/map/FitToBounds';
import { NoZoomAnimation } from 'app/map/NoZoomAnimation';
import { Asset } from 'results/analysis/climate_risk/logic/types';
import { AssetTotalEai } from 'results/analysis/climate_risk/logic/mapAdaptation';

const MIN_RADIUS = 6;
const MAX_RADIUS_ADD = 16;

/** Uniform-color low / mid / high risk bucket, matching climaterisk's ResultsMap thresholds. */
function riskColor(frac: number): string {
  if (frac < 0.33) return '#0f766e';
  if (frac < 0.66) return '#e0a32e';
  return '#dc2626';
}

interface Props {
  assets: Asset[];
  /** Per-asset total EAI (across perils, or for the selected peril), keyed by asset id. */
  eaiByAsset: Map<string, AssetTotalEai> | null;
  /** Which peril's EAI currently drives marker size/color; null = summed across all perils. */
  perilFilter: string | null;
  /** Symbol of the project's currency. */
  currencySymbol: string;
  /** What stands before the damage of the run: the project's symbol, unless the run was made in another currency. */
  eaiSymbol: string;
}

function money(v: number, symbol: string): string {
  return `${symbol}${Math.round(v).toLocaleString()}`;
}

export function AssetRiskMap({ assets, eaiByAsset, perilFilter, currencySymbol, eaiSymbol }: Props) {
  const bounds: LatLngBoundsExpression | null = useMemo(() => {
    if (assets.length === 0) return null;
    return assets.map((a) => [a.lat, a.lon] as [number, number]);
  }, [assets]);

  /** Null when the run has no number for this asset (added after the run, say). */
  const eaiOf = (assetId: string): number | null => {
    const entry = eaiByAsset?.get(assetId);
    if (!entry) return null;
    return perilFilter ? (entry.byPeril[perilFilter] ?? null) : entry.total;
  };
  const maxEai = Math.max(1, ...assets.map((a) => eaiOf(a.id) ?? 0));
  const hasEai = eaiByAsset !== null;

  return (
    <div className="map-frame" style={{ position: 'relative' }}>
      <MapContainer center={[20, 15]} zoom={2} className="leaflet-map" scrollWheelZoom zoomAnimation={false} zoomSnap={0.25} zoomDelta={0.25} wheelPxPerZoomLevel={120}>
        <NoZoomAnimation />
        <TileLayer url={BASEMAP_URL} attribution={BASEMAP_ATTRIBUTION} maxNativeZoom={BASEMAP_MAX_NATIVE_ZOOM} />
        <FitToBounds bounds={bounds} />
        {assets.map((asset) => {
          const eai = eaiOf(asset.id);
          const missing = hasEai && eai == null;
          const frac = eai == null ? 0 : eai / maxEai;
          const color = missing ? '#6b7280' : hasEai ? riskColor(frac) : '#0f766e';
          const radius = MIN_RADIUS + frac * MAX_RADIUS_ADD;
          const entry = eaiByAsset?.get(asset.id);
          return (
            <CircleMarker
              key={asset.id}
              center={[asset.lat, asset.lon]}
              radius={radius}
              pathOptions={{ color, fillColor: color, fillOpacity: 0.7, weight: 2 }}
            >
              <Tooltip>
                {asset.name}
                {eai != null ? ` · EAI ${money(eai, eaiSymbol)}/yr` : missing ? ' · not in this run' : ''}
              </Tooltip>
              <Popup>
                <div style={{ fontSize: '0.8rem', lineHeight: 1.5 }}>
                  <strong>{asset.name}</strong>
                  <br />
                  {asset.kind} · {asset.carrier || 'unknown carrier'}
                  <br />
                  Value: {money(asset.value, currencySymbol)}
                  {entry && Object.keys(entry.byPeril).length > 0 && (
                    <>
                      <br />
                      <br />
                      <strong>EAI by peril</strong>
                      {Object.entries(entry.byPeril).map(([peril, value]) => (
                        <div key={peril}>
                          {peril.replace(/_/g, ' ')}: {money(value, eaiSymbol)}/yr
                        </div>
                      ))}
                    </>
                  )}
                </div>
              </Popup>
            </CircleMarker>
          );
        })}
      </MapContainer>
      <div className="map-legend">
        <div className="map-legend-title">{hasEai ? 'Expected annual impact' : 'Assets'}</div>
        {hasEai ? (
          <>
            <div className="map-legend-item">
              <span className="map-legend-dot" style={{ background: '#0f766e' }} />
              <span className="map-legend-label">Low</span>
            </div>
            <div className="map-legend-item">
              <span className="map-legend-dot" style={{ background: '#e0a32e' }} />
              <span className="map-legend-label">Medium</span>
            </div>
            <div className="map-legend-item">
              <span className="map-legend-dot" style={{ background: '#dc2626' }} />
              <span className="map-legend-label">High</span>
            </div>
            {assets.some((a) => eaiOf(a.id) == null) && (
              <div className="map-legend-item">
                <span className="map-legend-dot" style={{ background: '#6b7280' }} />
                <span className="map-legend-label">Not in this run</span>
              </div>
            )}
            <div className="map-legend-item">
              <span className="map-legend-label">Marker size scales with EAI</span>
            </div>
          </>
        ) : (
          <div className="map-legend-item">
            <span className="map-legend-dot" style={{ background: '#0f766e' }} />
            <span className="map-legend-label">Facility (run to size by risk)</span>
          </div>
        )}
      </div>
    </div>
  );
}
