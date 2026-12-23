/** Map of a potential: each place in the colour of the bus that gets it, what is left out in outline, and after a run a ring for what was built. */
import React, { useMemo } from 'react';
import { CircleMarker, GeoJSON, MapContainer, TileLayer, Tooltip } from 'react-leaflet';
import type { LatLngBoundsExpression } from 'leaflet';
import { BASEMAP_ATTRIBUTION, BASEMAP_MAX_NATIVE_ZOOM, BASEMAP_URL } from 'lib/map/basemap';
import { stringValue } from 'lib/utils/helpers';
import type { GridRow } from 'lib/types';
import { FitToBounds } from 'shared/map/FitToBounds';
import { NoZoomAnimation } from 'shared/map/NoZoomAnimation';
import type { Preview } from './api';
import { busColour, mw } from './logic/plan';

interface Props {
  buses: GridRow[];
  bounds: LatLngBoundsExpression | null;
  shown: Preview['map'] | null;
  /** Changes with every preview: drawn outlines cannot be changed in place. */
  version: number;
  builtMwByBus: Record<string, number>;
}

const LEFT = '#b91c1c';
const blank = (v: unknown) => v === undefined || v === null || v === '';

export function SitingMap({ buses, bounds, shown, version, builtMwByBus }: Props) {
  const points = useMemo(
    () => buses.filter((b) => !blank(b.x) && !blank(b.y) && (Number(b.x) !== 0 || Number(b.y) !== 0)).map((b) => ({ name: stringValue(b.name), lat: Number(b.y), lon: Number(b.x) })),
    [buses],
  );
  const most = Math.max(1, ...Object.values(builtMwByBus));
  return (
    <div className="scr-map">
      <MapContainer center={[20, 10]} zoom={2} className="leaflet-map" preferCanvas scrollWheelZoom zoomAnimation={false} zoomSnap={0.25} zoomDelta={0.25} wheelPxPerZoomLevel={120}>
        <NoZoomAnimation />
        <TileLayer url={BASEMAP_URL} attribution={BASEMAP_ATTRIBUTION} maxNativeZoom={BASEMAP_MAX_NATIVE_ZOOM} />
        <FitToBounds bounds={bounds} />
        {shown?.areas.map((a, i) => (
          <GeoJSON
            key={`${version}-${i}`} data={a.geometry}
            style={a.bus === null ? { color: LEFT, weight: 1, dashArray: '4 4', fillOpacity: 0.05 } : { color: busColour(a.bus), weight: 1, fillOpacity: 0.35 }}
          >
            <Tooltip sticky>
              {a.name} · {a.carrier} · {a.bus === null ? `${mw(a.mw)} MW, not or not all attached` : `${mw(a.mw)} MW to ${a.bus}, ${(a.distanceKm ?? 0).toFixed(1)} km`}
            </Tooltip>
          </GeoJSON>
        ))}
        {shown?.points.map((p, i) => (
          <CircleMarker
            key={`${version}-p${i}`} center={[p.lat, p.lon]} radius={6}
            pathOptions={p.buses.length ? { color: '#fff', weight: 1, fillColor: busColour(p.buses[0]), fillOpacity: 0.95 } : { color: LEFT, weight: 1.5, fillOpacity: 0.05 }}
          >
            <Tooltip>{p.name} · {p.carrier} · {mw(p.mw)} MW · {p.buses.length ? `to ${p.buses.join(', ')}` : 'left out'}</Tooltip>
          </CircleMarker>
        ))}
        {points.map((b) => (
          <React.Fragment key={b.name}>
            {(builtMwByBus[b.name] ?? 0) > 0 && (
              <CircleMarker center={[b.lat, b.lon]} radius={8 + 10 * Math.sqrt(builtMwByBus[b.name] / most)} pathOptions={{ color: '#b45309', weight: 2, fillOpacity: 0 }}>
                <Tooltip>{b.name} · built {mw(builtMwByBus[b.name])} MW</Tooltip>
              </CircleMarker>
            )}
            <CircleMarker center={[b.lat, b.lon]} radius={4} pathOptions={{ color: '#0f172a', fillColor: shown ? busColour(b.name) : '#475569', fillOpacity: 1, weight: 1.5 }}>
              <Tooltip>bus {b.name}</Tooltip>
            </CircleMarker>
          </React.Fragment>
        ))}
      </MapContainer>
    </div>
  );
}
