/**
 * Siting map — the spatial half of the Siting surface.
 *
 * Renders the existing grid (buses as small anchors), the candidate region
 * rectangle (drawn with two clicks: corner, then opposite corner), and — after
 * a scan — the candidate sites colored by mean capacity factor with their
 * connection line to the nearest grid bus. After a solve, sites the expansion
 * LP actually built get a ring sized by built MW, so winners and rejected
 * locations read directly off the map.
 */
import React, { useMemo, useState } from 'react';
import { CircleMarker, MapContainer, Polyline, Rectangle, TileLayer, Tooltip, useMapEvents } from 'react-leaflet';
import { BASEMAP_ATTRIBUTION, BASEMAP_MAX_NATIVE_ZOOM, BASEMAP_URL } from 'lib/map/basemap';
import { LatLngBoundsExpression } from 'leaflet';
import { GridRow } from 'lib/types';
import { numberValue, stringValue } from 'lib/utils/helpers';
import { SitingCandidate } from 'features/risk/siting/api';
import { FitToBounds } from 'shared/map/FitToBounds';
import { NoZoomAnimation } from 'shared/map/NoZoomAnimation';

export type Bbox = [number, number, number, number]; // [minLon, minLat, maxLon, maxLat]

interface Props {
  buses: GridRow[];
  bounds: LatLngBoundsExpression | null;
  bbox: Bbox | null;
  onBboxChange: (bbox: Bbox | null) => void;
  candidates: SitingCandidate[] | null;
  /** Built MW per candidate site bus (from expansionResults), post-solve. */
  builtMwBySiteBus: Record<string, number>;
  currencySymbol: string;
  /** Sites carried from the Screening tab: drawn as the screened shortlist. */
  screenedSites?: Array<{ name: string; technology: string; lat: number; lon: number }> | null;
}

/** Mean-CF color ramp: muted slate at 0 to saturated green at 0.5+. */
function cfColor(cf: number): string {
  const t = Math.max(0, Math.min(1, cf / 0.5));
  const hue = 150;
  const light = 78 - t * 43; // 78% (pale) → 35% (deep)
  const sat = 25 + t * 55;
  return `hsl(${hue} ${sat}% ${light}%)`;
}

function RegionDraw({ pending, onCorner }: {
  pending: [number, number] | null;
  onCorner: (latlng: [number, number]) => void;
}) {
  useMapEvents({
    click(e) {
      onCorner([e.latlng.lat, e.latlng.lng]);
    },
  });
  if (!pending) return null;
  return (
    <CircleMarker
      center={pending}
      radius={5}
      pathOptions={{ color: '#b45309', fillColor: '#b45309', fillOpacity: 0.9 }}
    >
      <Tooltip permanent direction="top">click the opposite corner</Tooltip>
    </CircleMarker>
  );
}

export function SitingMap({
  buses, bounds, bbox, onBboxChange, candidates, builtMwBySiteBus, currencySymbol, screenedSites,
}: Props) {
  const [pendingCorner, setPendingCorner] = useState<[number, number] | null>(null);

  const busPoints = useMemo(
    () =>
      buses
        .map((b) => {
          const x = b.x;
          const y = b.y;
          if (x === undefined || x === null || x === '' || y === undefined || y === null || y === '') return null;
          return { name: stringValue(b.name), lat: numberValue(y), lon: numberValue(x) };
        })
        .filter(Boolean) as Array<{ name: string; lat: number; lon: number }>,
    [buses],
  );
  const busByName = useMemo(() => {
    const out: Record<string, { lat: number; lon: number }> = {};
    for (const b of busPoints) out[b.name] = b;
    return out;
  }, [busPoints]);

  const handleCorner = (latlng: [number, number]) => {
    if (!pendingCorner) {
      setPendingCorner(latlng);
      return;
    }
    const [lat1, lon1] = pendingCorner;
    const [lat2, lon2] = latlng;
    setPendingCorner(null);
    onBboxChange([
      Math.min(lon1, lon2), Math.min(lat1, lat2),
      Math.max(lon1, lon2), Math.max(lat1, lat2),
    ]);
  };

  const rectBounds: LatLngBoundsExpression | null = bbox
    ? [[bbox[1], bbox[0]], [bbox[3], bbox[2]]]
    : null;
  const maxBuilt = Math.max(1, ...Object.values(builtMwBySiteBus));

  return (
    <div className="map-frame" style={{ position: 'relative', flex: 1, minHeight: 320 }}>
      <MapContainer
        center={[36.35, 127.9]}
        zoom={6}
        className="leaflet-map"
        scrollWheelZoom
        zoomAnimation={false}
        zoomSnap={0.25}
        zoomDelta={0.25}
        wheelPxPerZoomLevel={120}
      >
        <NoZoomAnimation />
        <TileLayer url={BASEMAP_URL} attribution={BASEMAP_ATTRIBUTION} maxNativeZoom={BASEMAP_MAX_NATIVE_ZOOM} />
        <FitToBounds bounds={bounds} />
        <RegionDraw pending={pendingCorner} onCorner={handleCorner} />

        {rectBounds && (
          <Rectangle
            bounds={rectBounds}
            pathOptions={{ color: '#b45309', weight: 1.5, fillOpacity: 0.04, dashArray: '6 5' }}
          />
        )}

        {busPoints.map((b) => {
          // Candidate-site buses live in the model after "Add to model", so
          // built capacity draws from the model itself and survives tab
          // switches (the scan-state candidate markers are transient).
          const built = builtMwBySiteBus[b.name] ?? 0;
          return (
            <React.Fragment key={`bus-${b.name}`}>
              {built > 0 && (
                <CircleMarker
                  center={[b.lat, b.lon]}
                  radius={8 + 10 * Math.sqrt(built / maxBuilt)}
                  pathOptions={{ color: '#b45309', weight: 2, fillOpacity: 0 }}
                >
                  <Tooltip>{b.name} · built {built.toFixed(1)} MW</Tooltip>
                </CircleMarker>
              )}
              <CircleMarker
                center={[b.lat, b.lon]}
                radius={3.5}
                pathOptions={{ color: '#475569', fillColor: '#475569', fillOpacity: 0.85, weight: 1 }}
              >
                <Tooltip>{b.name}</Tooltip>
              </CircleMarker>
            </React.Fragment>
          );
        })}

        {(screenedSites ?? []).map((s) => (
          <CircleMarker
            key={`screened-${s.name}`}
            center={[s.lat, s.lon]}
            radius={5}
            pathOptions={{ color: '#0f172a', fillColor: s.technology === 'wind' ? '#2563eb' : s.technology === 'solar' ? '#f59e0b' : '#64748b', fillOpacity: 0.95, weight: 1.5 }}
          >
            <Tooltip>screened: {s.name} · {s.technology}</Tooltip>
          </CircleMarker>
        ))}

        {(candidates ?? []).map((c) => {
          const grid = busByName[c.gridBus];
          const bestCf = Math.max(0, ...Object.values(c.meanCf));
          const built = builtMwBySiteBus[c.siteBus] ?? 0;
          const cfLines = Object.entries(c.meanCf)
            .map(([tech, cf]) => `${tech} CF ${(cf * 100).toFixed(0)}%`)
            .join(' · ');
          return (
            <React.Fragment key={`cand-${c.id}`}>
              {grid && (
                <Polyline
                  positions={[[c.lat, c.lon], [grid.lat, grid.lon]]}
                  pathOptions={{
                    color: built > 0 ? '#b45309' : '#94a3b8',
                    weight: built > 0 ? 2 : 1,
                    opacity: built > 0 ? 0.9 : 0.5,
                    dashArray: built > 0 ? undefined : '4 5',
                  }}
                />
              )}
              <CircleMarker
                center={[c.lat, c.lon]}
                radius={6}
                pathOptions={{
                  color: cfColor(bestCf),
                  fillColor: cfColor(bestCf),
                  fillOpacity: 0.9,
                  weight: 1,
                }}
              >
                <Tooltip>
                  site {c.id} · {cfLines}
                  <br />
                  {c.distanceKm} km to {c.gridBus} · connection {currencySymbol}
                  {Math.round(c.connectionCostPerMw).toLocaleString()}/MW
                  {built > 0 ? (
                    <>
                      <br />
                      built {built.toFixed(1)} MW
                    </>
                  ) : null}
                </Tooltip>
              </CircleMarker>
            </React.Fragment>
          );
        })}
      </MapContainer>
    </div>
  );
}
