/**
 * Physical Risk — Assets sub-tab.
 *
 * Seeds a portfolio from the live Ragnarok model (one asset per generator /
 * storage unit with a located bus), then edits it in place. Only `value` and
 * `vulnerabilityClass` are editable in Phase 0 (per the shared contract);
 * every edit PUTs the full portfolio back to the session (server is the
 * source of truth, same convention as the workbook session).
 *
 * The portfolio itself is owned by `PhysicalRiskView` (shared with Results) —
 * this section only seeds it and patches individual assets.
 */
import React, { useCallback, useEffect, useRef, useState } from 'react';
import { NumberDraftInput } from 'app/components/NumberDraftInput';
import { SearchableMultiSelect } from 'app/components/SearchableMultiSelect';
import { SearchableSelect } from 'app/components/SearchableSelect';
import { usePersistedState } from 'app/hooks/usePersistedState';
import { FullPortfolio } from 'results/analysis/climate_risk/logic/configViews';
import { useToast } from 'app/components/Toast';
import { DEFAULT_PHYSICAL_RISK_SESSION_ID, saveSession, seedFromModel } from 'results/analysis/climate_risk/api';
import { Asset, Libraries, Portfolio } from 'results/analysis/climate_risk/logic/types';

// NumberDraftInput commits on every keystroke, so a full-portfolio PUT per
// character would flood the server and race out of order. Coalesce edits into a
// single trailing save.
const SAVE_DEBOUNCE_MS = 500;

/** How the fleet is read from the model; saved in the project. */
interface SeedSettings {
  valueBasis: string;
  valuePerMw: number | null;
  components: string[];
  classOfCarrier: Record<string, string>;
}
const SEED_NOT_SET: SeedSettings = { valueBasis: 'auto', valuePerMw: null, components: ['generators', 'storage_units'], classOfCarrier: {} };
const COMPONENTS = ['generators', 'storage_units', 'stores', 'links', 'lines', 'transformers'];

interface Props {
  portfolio: Portfolio | null;
  onPortfolioChange: (portfolio: Portfolio | null) => void;
  libraries: Libraries | null;
}

export function AssetsSection({ portfolio, onPortfolioChange, libraries }: Props) {
  const { showToast } = useToast();
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [seed, setSeed] = usePersistedState<SeedSettings>('ui:physical-risk:seed', SEED_NOT_SET);
  const [carrier, setCarrier] = useState('');

  const loadFleet = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const p = await seedFromModel({
        sessionId: DEFAULT_PHYSICAL_RISK_SESSION_ID,
        valueBasis: seed.valueBasis,
        ...(seed.valuePerMw === null ? {} : { defaultValuePerMw: seed.valuePerMw }),
        components: seed.components,
        classOfCarrier: seed.classOfCarrier,
        scenarioOf: portfolio?.sessionId,
      });
      onPortfolioChange(p);
      showToast(`Loaded ${p.assets.length} asset(s) from the model`, 'success');
    } catch (err) {
      const message = err instanceof Error ? err.message : 'Failed to seed the portfolio';
      setError(message);
      showToast(message, 'error');
    } finally {
      setLoading(false);
    }
  }, [onPortfolioChange, showToast, seed, portfolio?.sessionId]);

  // Latest merged portfolio, updated synchronously on every edit so rapid
  // successive edits build on each other (no stale-closure last-writer-wins),
  // and the debounced save always sends the newest state.
  const latestRef = useRef<Portfolio | null>(portfolio);
  useEffect(() => { latestRef.current = portfolio; }, [portfolio]);
  const saveTimer = useRef<number | null>(null);

  const doSave = useCallback(() => {
    const p = latestRef.current;
    if (!p) return;
    void saveSession(p.sessionId, p).catch((err) => {
      const message = err instanceof Error ? err.message : 'Failed to save the portfolio';
      showToast(message, 'error');
    });
  }, [showToast]);

  // Flush any pending save when the section unmounts so an in-flight edit is not lost.
  useEffect(() => () => {
    if (saveTimer.current !== null) {
      window.clearTimeout(saveTimer.current);
      saveTimer.current = null;
      doSave();
    }
  }, [doSave]);

  const patch = useCallback(
    (assetId: string, next: Partial<Asset>) => {
      const base = latestRef.current;
      if (!base) return;
      const assets = base.assets.map((a) => (a.id === assetId ? { ...a, ...next } : a));
      const updated = { ...base, assets };
      latestRef.current = updated;
      onPortfolioChange(updated);
      if (saveTimer.current !== null) window.clearTimeout(saveTimer.current);
      saveTimer.current = window.setTimeout(() => {
        saveTimer.current = null;
        doSave();
      }, SAVE_DEBOUNCE_MS);
    },
    [onPortfolioChange, doSave],
  );

  const ownClasses = (portfolio as FullPortfolio | null)?.scenario?.vulnerabilityOverrides ?? {};
  const libraryClasses = libraries?.vulnerabilityClasses ?? [];
  const labelOf = (id: string) => ownClasses[id]?.label ?? libraryClasses.find((v) => v.id === id)?.label ?? id;
  const vclassOptions = Array.from(new Set([
    ...Object.keys(ownClasses), ...(portfolio?.assets ?? []).map((a) => a.vulnerabilityClass), ...libraryClasses.map((v) => v.id),
  ])).filter(Boolean).map((id) => ({ value: id, label: labelOf(id) }));
  const carriers = Array.from(new Set((portfolio?.assets ?? []).map((a) => a.carrier).filter(Boolean)));

  return (
    <div className="pane">
      <div className="pane-header">
        <div>
          <h2>Assets</h2>
          <p className="chart-card p">
            Facilities exposed to physical climate risk — seeded one-per generator and storage unit from
            the current model's bus locations.
          </p>
        </div>
        <button className="tb-btn tb-btn--primary" onClick={() => void loadFleet()} disabled={loading}>
          {loading ? 'Loading fleet…' : portfolio ? 'Reload fleet from model' : 'Load fleet'}
        </button>
      </div>

      {error && <p className="sg-error-text">{error}</p>}

      <div className="chart-card" style={{ marginBottom: 16 }}>
        <h3>How the fleet is read from the model</h3>
        <div className="sg-setting-row">
          <label className="sg-setting-label">Components</label>
          <SearchableMultiSelect
            values={seed.components}
            options={COMPONENTS.map((c) => ({ value: c, label: c.replace('_', ' ') }))}
            onChange={(components) => setSeed((s) => ({ ...s, components }))}
            placeholder="Select components"
          />
        </div>
        <div className="sg-setting-row">
          <label className="sg-setting-label">Value of an asset</label>
          <select aria-label="Value of an asset" value={seed.valueBasis} onChange={(e) => setSeed((s) => ({ ...s, valueBasis: e.target.value }))}>
            <option value="auto">overnight_cost, else capital_cost, else per MW</option>
            <option value="overnight_cost">overnight_cost, else per MW</option>
            <option value="capital_cost">capital_cost (a yearly cost), else per MW</option>
            <option value="per_mw">per MW for every asset</option>
          </select>
          <NumberDraftInput
            className="sg-number-input"
            aria-label="Value per MW"
            value={seed.valuePerMw}
            onCommit={(valuePerMw) => setSeed((s) => ({ ...s, valuePerMw }))}
          />
          <p className="sg-setting-hint">per MW (per MWh of a store). A unit without a cost in its sheet needs it; the load stops and names such units.</p>
        </div>
        <div className="sg-setting-row">
          <label className="sg-setting-label">Vulnerability class of a carrier</label>
          <input aria-label="Carrier" list="physical-risk-carriers" placeholder="Carrier" value={carrier} onChange={(e) => setCarrier(e.target.value)} />
          <datalist id="physical-risk-carriers">{carriers.map((c) => <option key={c} value={c} />)}</datalist>
          <SearchableSelect
            value=""
            options={vclassOptions}
            onChange={(v) => {
              if (!carrier.trim() || !v) return;
              setSeed((s) => ({ ...s, classOfCarrier: { ...s.classOfCarrier, [carrier.trim()]: v } }));
              setCarrier('');
            }}
          />
          <p className="sg-setting-hint">Type the carrier, then choose its class. A carrier without one gets a class with its own name.</p>
        </div>
        {Object.entries(seed.classOfCarrier).map(([c, v]) => (
          <div className="sg-setting-row" key={c}>
            <span className="sg-setting-label">{c}: {vclassOptions.find((o) => o.value === v)?.label ?? v}</span>
            <button
              className="tb-btn"
              onClick={() => setSeed((s) => ({ ...s, classOfCarrier: Object.fromEntries(Object.entries(s.classOfCarrier).filter(([k]) => k !== c)) }))}
            >
              Remove
            </button>
          </div>
        ))}
        <p className="sg-setting-hint">Used at the next load of the fleet. The scenario, the classes and the financial profile are kept.</p>
      </div>
      {(portfolio?.notes ?? []).map((note) => <p className="sg-setting-hint" key={note}>{note}</p>)}

      {!portfolio || portfolio.assets.length === 0 ? (
        <div className="analytics-empty">
          <h3>No assets loaded</h3>
          <p>
            Click "Load fleet" to seed a portfolio from the current model — one asset per generator or
            storage unit whose bus has lat/lon coordinates.
          </p>
        </div>
      ) : (
        <div className="table-wrap">
          <table className="data-table">
            <thead>
              <tr>
                <th>Name</th>
                <th>Kind</th>
                <th>Carrier</th>
                <th>Lat</th>
                <th>Lon</th>
                <th>Value</th>
                <th>Vulnerability class</th>
                <th>Sector</th>
                <th>Emissions (tCO2e/yr)</th>
                <th>Suppliers in (ISO3)</th>
              </tr>
            </thead>
            <tbody>
              {portfolio.assets.map((asset) => (
                <tr key={asset.id}>
                  <td>{asset.name}</td>
                  <td>{asset.kind}</td>
                  <td>{asset.carrier || '—'}</td>
                  <td>{asset.lat.toFixed(4)}</td>
                  <td>{asset.lon.toFixed(4)}</td>
                  <td>
                    <NumberDraftInput
                      value={asset.value}
                      min={0}
                      placeholder="needed"
                      onCommit={(v) => { if (v !== null) patch(asset.id, { value: v }); }}
                    />
                  </td>
                  <td>
                    <SearchableSelect
                      value={asset.vulnerabilityClass}
                      options={vclassOptions.length > 0 ? vclassOptions : [asset.vulnerabilityClass]}
                      onChange={(v) => patch(asset.id, { vulnerabilityClass: v })}
                    />
                  </td>
                  <td><input aria-label={`Sector of ${asset.name}`} value={asset.sector ?? ''} onChange={(e) => patch(asset.id, { sector: e.target.value })} style={{ width: 110 }} /></td>
                  <td>
                    <NumberDraftInput
                      aria-label={`Emissions of ${asset.name}`} value={asset.annualEmissionsTco2e} min={0}
                      onCommit={(annualEmissionsTco2e) => patch(asset.id, { annualEmissionsTco2e })}
                    />
                  </td>
                  <td>
                    <input
                      aria-label={`Country of the suppliers of ${asset.name}`} value={asset.supplierCountry ?? ''} style={{ width: 60 }}
                      onChange={(e) => patch(asset.id, { supplierCountry: e.target.value.trim().toUpperCase() || null })}
                    />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
