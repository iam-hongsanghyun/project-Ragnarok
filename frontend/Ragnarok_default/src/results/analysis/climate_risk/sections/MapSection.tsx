/**
 * Physical Risk — Map sub-tab.
 *
 * A leaflet map of the portfolio's assets — ported from climaterisk's
 * `MapView.tsx` (facility markers) + `components/ResultsMap.tsx` (risk-colored
 * sizing from a completed run), built onto Ragnarok's own map conventions via
 * `results/analysis/climate_risk/AssetRiskMap`, not climaterisk's maplibre-gl map.
 *
 * When the latest physical run (`run.result.perils`) is done, markers are
 * scaled/colored by each asset's total EAI (summed across perils, or a single
 * peril via the filter dropdown below); otherwise markers are uniform.
 */
import { usePersistedState } from 'app/hooks/usePersistedState';
import React, { useMemo } from 'react';
import { AssetRiskMap } from '../AssetRiskMap';
import { PhysicalRiskSectionProps, resultSymbol } from 'results/analysis/climate_risk/logic/types';
import { isModelled } from 'results/analysis/climate_risk/logic/runStatus';
import { totalEaiByAsset } from 'results/analysis/climate_risk/logic/mapAdaptation';

export function MapSection({ portfolio, run , currencySymbol }: PhysicalRiskSectionProps) {
  // `run` is always a physical run here — the Results tab (the only submitter of
  // `props.run`) never sends a `kind` override, so the backend defaults to 'physical'.
  // Perils CLIMADA failed on have no numbers: they are named below, not drawn as zero.
  const allPerils = useMemo(
    () => (run?.status === 'done' && run.result ? run.result.perils : []),
    [run],
  );
  const perils = useMemo(() => allPerils.filter(isModelled), [allPerils]);
  const notModelled = allPerils.filter((p) => !isModelled(p)).map((p) => p.peril.replace(/_/g, ' '));
  const hasResult = perils.length > 0;

  const [savedFilter, setPerilFilter] = usePersistedState<string>('ui:physical-risk:map:peril-filter', '');
  const perilFilter = perils.some((p) => p.peril === savedFilter) ? savedFilter : '';

  const eaiByAsset = useMemo(() => (hasResult ? totalEaiByAsset(perils) : null), [hasResult, perils]);

  if (!portfolio || portfolio.assets.length === 0) {
    return (
      <div className="pane">
        <div className="pane-header">
          <div>
            <h2>Map</h2>
            <p className="chart-card p">Georeferenced view of the portfolio's assets.</p>
          </div>
        </div>
        <div className="analytics-empty">
          <h3>No assets loaded</h3>
          <p>Load the fleet on the Assets tab first, then come back here to see it on the map.</p>
        </div>
      </div>
    );
  }

  return (
    <div className="pane">
      <div className="pane-header">
        <div>
          <h2>Map</h2>
          <p className="chart-card p">
            {hasResult
              ? "Markers are sized and colored by each asset's expected annual impact (EAI)."
              : 'Run a physical-risk analysis on the Results tab to size markers by risk.'}
          </p>
        </div>
        {hasResult && perils.length > 1 && (
          <div className="sg-setting-row" style={{ margin: 0 }}>
            <label className="sg-setting-label">Peril</label>
            <select value={perilFilter} onChange={(e) => setPerilFilter(e.target.value)}>
              <option value="">All perils (summed)</option>
              {perils.map((p) => (
                <option key={p.peril} value={p.peril}>{p.peril.replace(/_/g, ' ')}</option>
              ))}
            </select>
          </div>
        )}
      </div>

      {run?.status === 'error' && <p className="sg-error-text">{run.error ?? 'Run failed'}</p>}
      {notModelled.length > 0 && (
        <p className="sg-error-text">Not modelled, so not on this map: {notModelled.join(', ')}. See the Results tab for the reason.</p>
      )}

      <AssetRiskMap
        assets={portfolio.assets}
        eaiByAsset={eaiByAsset}
        perilFilter={perilFilter || null}
        currencySymbol={currencySymbol}
        eaiSymbol={resultSymbol(run?.result, portfolio, currencySymbol)}
      />
    </div>
  );
}
