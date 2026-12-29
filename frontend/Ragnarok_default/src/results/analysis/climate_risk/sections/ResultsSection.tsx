/**
 * Physical Risk — Results sub-tab.
 *
 * Peril multi-select + scenario (rcp, horizon) inputs and a "Run physical risk"
 * button, plus per-peril result cards (KPIs, per-asset EAI table, return-period
 * loss curve).
 *
 * This is a CONTROLLED section: the `run` state and its polling live in
 * `PhysicalRiskView` (which stays mounted across sub-tab switches), so a
 * just-computed result survives navigating to Assets and back, and no poll
 * callback ever fires setState on an unmounted section. Here we only hold the
 * local input drafts (perils, scenario) and delegate execution via `onRun`.
 */
import { usePersistedState } from 'app/hooks/usePersistedState';
import React from 'react';
import { SearchableMultiSelect } from 'app/components/SearchableMultiSelect';
import { FreqCurveChart } from '../FreqCurveChart';
import { isModelled, notModelledReason } from 'results/analysis/climate_risk/logic/runStatus';
import { Libraries, PhysicalRunResult, Portfolio, resultSymbol, Run, Scenario } from 'results/analysis/climate_risk/logic/types';
import { NumberDraftInput } from 'app/components/NumberDraftInput';

interface Props {
  portfolio: Portfolio | null;
  libraries: Libraries | null;
  run: Run | null;
  submitting: boolean;
  onRun: (perils: string[], scenario: Scenario) => void;
  currencySymbol: string;
}

function PerilResultCard({ result, currencySymbol }: { result: PhysicalRunResult; currencySymbol: string }) {
  const money = (v: number) => `${currencySymbol}${Math.round(v).toLocaleString()}`;
  if (result.aaiAgg == null) {
    return (
      <div className="chart-card chart-card-wide">
        <div className="chart-card-header">
          <div>
            <h3>{result.peril.replace(/_/g, ' ')}</h3>
            <p>Not modelled. The damage is unknown, not zero.</p>
          </div>
        </div>
        <p className="sg-error-text">{notModelledReason(result)}</p>
      </div>
    );
  }
  return (
    <div className="chart-card chart-card-wide">
      <div className="chart-card-header">
        <div>
          <h3>{result.peril.replace(/_/g, ' ')}</h3>
          <p>
            Average annual impact {money(result.aaiAgg)}/yr
            {result.deltaPct != null && (
              <> · {result.deltaPct >= 0 ? '+' : ''}{result.deltaPct.toFixed(1)}% vs present-day baseline</>
            )}
          </p>
          {result.note && <p className="sg-setting-hint">{result.note}</p>}
        </div>
      </div>
      <div className="econ-body">
        <div className="econ-table-col" style={{ flex: '1 1 320px' }}>
          <p className="econ-section-label">Per-asset expected annual impact</p>
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Asset id</th>
                  <th>EAI</th>
                </tr>
              </thead>
              <tbody>
                {result.perAsset.map((row) => (
                  <tr key={row.assetId}>
                    <td>{row.assetId}</td>
                    <td>{money(row.eai)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
        <div className="econ-table-col" style={{ flex: '1 1 320px' }}>
          <p className="econ-section-label">Return-period losses</p>
          <FreqCurveChart curve={result.freqCurve} currencySymbol={currencySymbol} />
        </div>
      </div>
    </div>
  );
}

export function ResultsSection({ portfolio, libraries, run, submitting, onRun, currencySymbol }: Props) {
  const [perils, setPerils] = usePersistedState<string[]>('ui:physical-risk:results:perils', []);
  const [scenario, setScenario] = usePersistedState<Scenario>('ui:physical-risk:results:scenario', { rcp: '', horizon: null });

  const running = run?.status === 'queued' || run?.status === 'running';
  const perilOptions = libraries?.perils.map((p) => ({ value: p.id, label: p.label })) ?? [];
  const known = libraries?.scenarios?.climate ?? [];
  // A stored scenario that the library does not list stays visible and selected.
  const climates = !scenario.rcp || known.some((c) => c.id === scenario.rcp) ? known : [{ id: scenario.rcp, label: scenario.rcp }, ...known];
  const symbol = resultSymbol(run?.result, portfolio, currencySymbol);

  return (
    <div className="pane">
      <div className="pane-header">
        <div>
          <h2>Results</h2>
          <p className="chart-card p">
            Run a physical-risk analysis for the loaded portfolio under a climate scenario.
          </p>
        </div>
      </div>

      <div className="chart-card" style={{ marginBottom: 16 }}>
        <div className="sg-setting-row">
          <label className="sg-setting-label">Perils</label>
          <SearchableMultiSelect
            values={perils}
            options={perilOptions.length > 0 ? perilOptions : []}
            onChange={setPerils}
            placeholder="Select perils"
          />
        </div>
        <div className="sg-setting-row">
          <label className="sg-setting-label">Climate scenario (RCP / SSP)</label>
          <select
            value={scenario.rcp}
            onChange={(e) => setScenario((s) => ({ ...s, rcp: e.target.value }))}
          >
            <option value="">As on the Scenarios tab</option>
            {climates.map((c) => (<option key={c.id} value={c.id}>{c.label}</option>))}
          </select>
        </div>
        <div className="sg-setting-row">
          <label className="sg-setting-label">Horizon year</label>
          <NumberDraftInput
            className="sg-number-input"
            step={5}
            value={scenario.horizon}
            placeholder="as Scenarios"
            onCommit={(horizon) => setScenario((s) => ({ ...s, horizon }))}
          />
        </div>
        <div className="sg-setting-row">
          <button className="tb-btn tb-btn--primary" onClick={() => onRun(perils, scenario)} disabled={submitting || running}>
            {running ? 'Running…' : submitting ? 'Submitting…' : 'Run physical risk'}
          </button>
          {!portfolio && <p className="sg-setting-hint">Load the fleet on the Assets tab first.</p>}
        </div>
      </div>

      {run?.status === 'error' && <p className="sg-error-text">{run.error ?? 'Run failed'}</p>}

      {run?.status === 'done' && run.result && run.result.perils.length > 0 && run.result.perils.every(isModelled) && run.result.detail && (
        <p className="sg-setting-hint">{run.result.detail}</p>
      )}
      {run?.status === 'done' && run.result && run.result.perils.length > 0 && (
        <div className="analytics-grid">
          {run.result.perils.map((result) => (
            <PerilResultCard key={result.peril} result={result} currencySymbol={symbol} />
          ))}
        </div>
      )}

      {!run && (
        <div className="analytics-empty">
          <h3>No run yet</h3>
          <p>Select perils and a scenario above, then run the analysis.</p>
        </div>
      )}
    </div>
  );
}
