/** Map of a potential: each place in the colour of the bus that gets it, what is left out in outline. */
import React, { useMemo } from 'react';
import { CircleMarker, GeoJSON, MapContainer, TileLayer, Tooltip } from 'react-leaflet';
import type { LatLngBoundsExpression } from 'leaflet';
import { BASEMAP_ATTRIBUTION, BASEMAP_MAX_NATIVE_ZOOM, BASEMAP_URL } from 'lib/map/basemap';
import { stringValue } from 'lib/utils/helpers';
import type { GridRow } from 'lib/types';
import { FitToBounds } from 'shared/map/FitToBounds';
import { NoZoomAnimation } from 'shared/map/NoZoomAnimation';
import type { Preview } from './api';
import { busColours, mw } from './logic/plan';

interface Props {
  buses: GridRow[];
  bounds: LatLngBoundsExpression | null;
  shown: Preview['map'] | null;
  /** Changes with every preview: drawn outlines cannot be changed in place. */
  version: number;
}

const LEFT = '#b91c1c';
/** Paler the less of a place enters. */
const strength = (x: { mw: number; plantMw: number }, full: number) => full * (0.25 + 0.75 * (x.mw > 0 ? Math.min(x.plantMw / x.mw, 1) : 0));
/** How much of a place enters, where it is not all of it. */
const entering = (x: { mw: number; plantMw: number }) => (x.plantMw < x.mw * (1 - 1e-6) ? `, ${mw(x.plantMw)} MW of it enter` : '');
const blank = (v: unknown) => v === undefined || v === null || v === '';

export function SitingMap({ buses, bounds, shown, version }: Props) {
  const points = useMemo(
    () => buses.filter((b) => !blank(b.x) && !blank(b.y) && (Number(b.x) !== 0 || Number(b.y) !== 0)).map((b) => ({ name: stringValue(b.name), lat: Number(b.y), lon: Number(b.x) })),
    [buses],
  );
  const colour = useMemo(() => busColours(points.map((b) => b.name)), [points]);
  return (
    <div className="scr-map">
      <MapContainer center={[20, 10]} zoom={2} className="leaflet-map" preferCanvas scrollWheelZoom zoomAnimation={false} zoomSnap={0.25} zoomDelta={0.25} wheelPxPerZoomLevel={120}>
        <NoZoomAnimation />
        <TileLayer url={BASEMAP_URL} attribution={BASEMAP_ATTRIBUTION} maxNativeZoom={BASEMAP_MAX_NATIVE_ZOOM} />
        <FitToBounds bounds={bounds} />
        {shown?.areas.map((a, i) => (
          <GeoJSON
            key={`${version}-${i}`} data={a.geometry}
            style={a.bus === null ? { color: LEFT, weight: 1, dashArray: '4 4', fillOpacity: 0.05 } : { color: colour(a.bus), weight: 1, fillOpacity: strength(a, 0.35) }}
          >
            <Tooltip sticky>
              {a.name} · {a.carrier} · {a.bus === null ? `${mw(a.mw)} MW, not or not all attached` : `${mw(a.mw)} MW to ${a.bus}, ${(a.distanceKm ?? 0).toFixed(1)} km${entering(a)}`}
            </Tooltip>
          </GeoJSON>
        ))}
        {shown?.points.map((p, i) => (
          <CircleMarker
            key={`${version}-p${i}`} center={[p.lat, p.lon]} radius={6}
            pathOptions={p.buses.length && p.plantMw > 0 ? { color: '#fff', weight: 1, fillColor: colour(p.buses[0]), fillOpacity: strength(p, 0.95) } : { color: LEFT, weight: 1.5, fillOpacity: 0.05 }}
          >
            <Tooltip>{p.name} · {p.carrier} · {mw(p.mw)} MW · {p.buses.length ? `to ${p.buses.join(', ')}${entering(p)}` : 'left out'}</Tooltip>
          </CircleMarker>
        ))}
        {points.map((b) => (
          <CircleMarker key={b.name} center={[b.lat, b.lon]} radius={4} pathOptions={{ color: '#0f172a', fillColor: shown ? colour(b.name) : '#475569', fillOpacity: 1, weight: 1.5 }}>
            <Tooltip>bus {b.name}</Tooltip>
          </CircleMarker>
        ))}
      </MapContainer>
    </div>
  );
}
