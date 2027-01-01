/**
 * Asset-swap section (DW2) — repowering what-if.
 *
 * Choose which generators to retire with one or more attribute filters (carrier,
 * company/owner, bus, …) — matched on ALL filters — and a replacement carrier;
 * the run solves before vs after and reports the emissions / cost / payback
 * delta. Mutually exclusive with the LP-reshaping modes.
 */
import React from 'react';
import {
  AssetSwapConfig,
  ContingencyConfig,
  PowerFlowConfig,
  RollingHorizonConfig,
  SecurityConstrainedConfig,
  StochasticConfig,
  WorkbookModel,
} from 'app/types';
import { stringValue } from 'app/utils/helpers';
import { SearchableSelect } from 'app/components/SearchableSelect';
import { SearchableMultiSelect } from 'app/components/SearchableMultiSelect';
import { NumberDraftInput } from 'app/components/NumberDraftInput';
import { defaultAssetSwapConfig } from 'results/analysis/company/logic/settings';
import { SectionTab, SectionTabs } from 'app/components/primitives';

/** What a field that is left empty stands for. */
const unset = defaultAssetSwapConfig();

export interface AssetSwapSectionProps {
  assetSwapConfig: AssetSwapConfig;
  onAssetSwapConfigChange: (config: AssetSwapConfig) => void;
  modelCarriers: string[];
  model: WorkbookModel;
  rollingConfig: RollingHorizonConfig;
  stochasticConfig: StochasticConfig;
  securityConstrainedConfig: SecurityConstrainedConfig;
  powerFlowConfig: PowerFlowConfig;
  contingencyConfig: ContingencyConfig;
}

const PREFERRED_FIELDS = ['carrier', 'owner', 'bus', 'type'];

export function AssetSwapSection(props: AssetSwapSectionProps) {
  const cfg = props.assetSwapConfig;
  const carriers = props.modelCarriers;
  const gens = props.model.generators ?? [];

  // Filterable generator columns (preferred first, then the rest alphabetically).
  const fieldSet = new Set<string>();
  for (const row of gens) for (const k of Object.keys(row)) if (k !== 'name') fieldSet.add(k);
  const fields = [
    ...PREFERRED_FIELDS.filter((f) => fieldSet.has(f)),
    ...Array.from(fieldSet).filter((f) => !PREFERRED_FIELDS.includes(f)).sort(),
  ];
  const valuesOf = (field: string): string[] => {
    const seen: string[] = [];
    for (const row of gens) {
      const v = stringValue(row[field]).trim();
      if (v && !seen.includes(v)) seen.push(v);
    }
    return seen;
  };

  const blockReason =
    props.rollingConfig.enabled ? 'rolling horizon' :
    props.stochasticConfig?.enabled ? 'stochastic mode' :
    props.securityConstrainedConfig?.enabled ? 'security-constrained (SCLOPF)' :
    props.powerFlowConfig?.enabled ? 'power flow' :
    props.contingencyConfig?.enabled ? 'N-1 contingency' : '';
  const blocked = blockReason !== '';
  const set = (patch: Partial<AssetSwapConfig>) => props.onAssetSwapConfigChange({ ...cfg, ...patch });
  const filters = cfg.removeFilters ?? [];
  const updateFilter = (i: number, next: { field: string; values: string[] }) =>
    set({ removeFilters: filters.map((f, idx) => (idx === i ? next : f)) });
  const addFilter = () => set({ removeFilters: [...filters, { field: fields[0] ?? 'carrier', values: [] }] });
  const removeFilter = (i: number) => set({ removeFilters: filters.filter((_, idx) => idx !== i) });
  const addExists = carriers.includes(cfg.addCarrier);

  return (
    <section className="constraints-workspace-section">
      <header className="constraints-workspace-section-header">
        <h3>Asset swap (repowering)</h3>
        <p>
          Retire the generators matching your filters and replace them,
          capacity-for-capacity, with another carrier — e.g. gas → solar, or just
          one company’s coal. The run solves before vs after and reports the delta:
          emissions, operating cost, total system cost, replacement capex, payback.
        </p>
      </header>

      <div className="sg-setting-row">
        <label className="sg-setting-label">Mode</label>
        <div className="sg-btn-row">
          <button className={`tb-btn sg-solver-btn${!cfg.enabled ? '' : ' tb-btn--muted'}`} onClick={() => set({ enabled: false })}>Off</button>
          <button
            className={`tb-btn sg-solver-btn${cfg.enabled ? '' : ' tb-btn--muted'}`}
            disabled={blocked}
            title={blocked ? `Disable ${blockReason} to enable asset swap` : undefined}
            onClick={() => set({ enabled: true })}
          >
            Run what-if
          </button>
        </div>
        {blocked && (
          <p className="sg-setting-hint" style={{ color: 'var(--danger, #dc2626)' }}>
            <strong>Disable {blockReason} to enable the asset-swap what-if.</strong>
          </p>
        )}
      </div>

      {cfg.enabled && (
        <SectionTabs id="assetSwap" label="Asset swap">
          <SectionTab id="retire" label="Retire" problem={filters.length === 0 && 'No filter is set, so nothing is retired.'}>
            <div className="sg-setting-row chart-control-row--stack">
              <span className="sg-setting-label">Retire generators matching</span>
              <div className="pivot-filters">
                {filters.map((f, i) => (
                  <div className="pivot-filter-row" key={i}>
                    <SearchableSelect
                      className="pivot-filter-field"
                      value={f.field}
                      options={fields}
                      onChange={(v) => updateFilter(i, { field: v, values: [] })}
                    />
                    <SearchableMultiSelect
                      className="pivot-filter-val"
                      values={f.values}
                      options={valuesOf(f.field)}
                      placeholder="any value"
                      onChange={(vals) => updateFilter(i, { ...f, values: vals })}
                    />
                    <button type="button" className="pivot-filter-x" onClick={() => removeFilter(i)} aria-label="Remove filter">×</button>
                  </div>
                ))}
                <button type="button" className="tb-btn pivot-filter-add" onClick={addFilter}>+ Add filter</button>
              </div>
              <p className="sg-setting-hint">
                Generators matching <strong>all</strong> filters are retired (a value list matches any of them).
                No filters = nothing retired.
              </p>
            </div>
          </SectionTab>
          <SectionTab id="replacement" label="Replacement" problem={!cfg.addCarrier.trim() && 'No replacement carrier is chosen.'}>
            <div className="sg-setting-row">
              <label className="sg-setting-label" htmlFor="rs-swap-add">Replace with</label>
              {carriers.length > 0 ? (
                <select id="rs-swap-add" className="sg-num-input" value={cfg.addCarrier} onChange={(e) => set({ addCarrier: e.target.value })}>
                  <option value="">Select replacement carrier…</option>
                  {carriers.map((c) => <option key={c} value={c}>{c}</option>)}
                </select>
              ) : (
                <input id="rs-swap-add" type="text" className="sg-num-input" placeholder="carrier" value={cfg.addCarrier} onChange={(e) => set({ addCarrier: e.target.value })} />
              )}
              <p className="sg-setting-hint">
                {addExists
                  ? `Replacement takes this carrier’s availability${cfg.useEnteredCosts ? '' : ' and cost'} from an existing unit.`
                  : 'New carrier — set its costs below (units will be firm without an availability profile).'}
              </p>
            </div>

            {addExists && (
              <div className="sg-setting-row">
                <label className="sg-setting-label">Replacement costs</label>
                <div className="sg-btn-row">
                  <button className={`tb-btn sg-solver-btn${!cfg.useEnteredCosts ? '' : ' tb-btn--muted'}`} onClick={() => set({ useEnteredCosts: false })}>From the existing unit</button>
                  <button className={`tb-btn sg-solver-btn${cfg.useEnteredCosts ? '' : ' tb-btn--muted'}`} onClick={() => set({ useEnteredCosts: true })}>Entered here</button>
                </div>
              </div>
            )}

            {(!addExists || cfg.useEnteredCosts) && cfg.addCarrier && (
              <>
                <div className="sg-setting-row">
                  <label className="sg-setting-label" htmlFor="rs-swap-capex">Replacement capital cost (/MW/yr)</label>
                  <NumberDraftInput
                    id="rs-swap-capex" step={1000} className="sg-num-input" value={cfg.addCapitalCost}
                    placeholder="needed" onCommit={(addCapitalCost) => set({ addCapitalCost })}
                  />
                </div>
                <div className="sg-setting-row">
                  <label className="sg-setting-label" htmlFor="rs-swap-mc">Replacement marginal cost (/MWh)</label>
                  <NumberDraftInput
                    id="rs-swap-mc" step={1} className="sg-num-input" value={cfg.addMarginalCost}
                    placeholder="needed" onCommit={(addMarginalCost) => set({ addMarginalCost })}
                  />
                </div>
              </>
            )}

            <div className="sg-setting-row">
              <label className="sg-setting-label">Replacement size</label>
              <div className="sg-btn-row">
                <button className={`tb-btn sg-solver-btn${!cfg.sizeReplacement ? '' : ' tb-btn--muted'}`} onClick={() => set({ sizeReplacement: false })}>Fixed</button>
                <button className={`tb-btn sg-solver-btn${cfg.sizeReplacement ? '' : ' tb-btn--muted'}`} onClick={() => set({ sizeReplacement: true })}>Let the optimiser size it</button>
              </div>
              <p className="sg-setting-hint">
                {cfg.sizeReplacement
                  ? 'The replacement is extendable up to the ratio below and the solve picks the build — so p_nom_opt is a result, not a copy of the retired capacity.'
                  : 'The replacement is built at exactly the ratio below and only redispatched, so its optimised capacity always equals its input capacity.'}
              </p>
            </div>

            <div className="sg-setting-row">
              <label className="sg-setting-label" htmlFor="rs-swap-ratio">
                {cfg.sizeReplacement ? 'Maximum build (×)' : 'Replacement ratio (×)'}
              </label>
              <NumberDraftInput
                id="rs-swap-ratio" min={0} step={0.25} className="sg-num-input" value={cfg.replaceRatio} whenEmpty={unset.replaceRatio}
                onCommit={(replaceRatio) => set({ replaceRatio })}
              />
              <p className="sg-setting-hint">
                {cfg.sizeReplacement
                  ? 'Ceiling: the optimiser may build up to retired MW × this. Leave it at 1 and it can never exceed the retired capacity.'
                  : 'Replacement MW = retired MW × this. Renewables often need >1 (e.g. 2–3× to match a firm plant’s energy).'}
              </p>
            </div>
          </SectionTab>
          <SectionTab id="storage" label="Paired storage">
            <div className="sg-setting-row">
              <label className="sg-setting-label" htmlFor="rs-swap-ess">Paired storage (MW)</label>
              <NumberDraftInput
                id="rs-swap-ess" min={0} step={10} className="sg-num-input" value={cfg.addStorageMW} whenEmpty={unset.addStorageMW}
                onCommit={(addStorageMW) => set({ addStorageMW })}
              />
              <p className="sg-setting-hint">Add a battery co-located with the replacement (0 = none). Split across the retired buses.</p>
            </div>
            {(cfg.addStorageMW ?? 0) > 0 && (
              <>
                <div className="sg-setting-row">
                  <label className="sg-setting-label" htmlFor="rs-swap-ess-hours">Storage duration (hours)</label>
                  <NumberDraftInput
                    id="rs-swap-ess-hours" min={0} step={0.25} className="sg-num-input" value={cfg.addStorageHours}
                    placeholder="needed" onCommit={(addStorageHours) => set({ addStorageHours })}
                  />
                </div>
                <div className="sg-setting-row">
                  <label className="sg-setting-label" htmlFor="rs-swap-ess-capex">Storage capital cost (/MW/yr)</label>
                  <NumberDraftInput
                    id="rs-swap-ess-capex" step={1000} className="sg-num-input" value={cfg.addStorageCapexPerMW}
                    placeholder="needed" onCommit={(addStorageCapexPerMW) => set({ addStorageCapexPerMW })}
                  />
                </div>
                <div className="sg-setting-row">
                  <label className="sg-setting-label" htmlFor="rs-swap-ess-carrier">Storage carrier</label>
                  <input id="rs-swap-ess-carrier" type="text" className="sg-num-input" placeholder="battery" value={cfg.storageCarrier ?? ''} onChange={(e) => set({ storageCarrier: e.target.value })} />
                </div>
                <div className="sg-setting-row">
                  <label className="sg-setting-label" htmlFor="rs-swap-ess-eff">Storage round-trip efficiency (%)</label>
                  <NumberDraftInput
                    id="rs-swap-ess-eff" step={1} className="sg-num-input" scale={100} placeholder="100, no losses" value={cfg.storageRoundTripEfficiency}
                    onCommit={(storageRoundTripEfficiency) => set({ storageRoundTripEfficiency })}
                  />
                </div>
                <div className="sg-setting-row">
                  <label className="sg-setting-label" htmlFor="rs-swap-ess-cyclic">State of charge</label>
                  <select id="rs-swap-ess-cyclic" className="sg-num-input" value={cfg.storageCyclic === false ? 'free' : 'cyclic'} onChange={(e) => set({ storageCyclic: e.target.value === 'cyclic' })}>
                    <option value="cyclic">Ends as full as it starts</option>
                    <option value="free">Starts empty, ends free</option>
                  </select>
                </div>
              </>
            )}
          </SectionTab>
          <SectionTab id="payback" label="Payback">
            <div className="sg-setting-row">
              <label className="sg-setting-label" htmlFor="rs-swap-life">Replacement lifetime (years)</label>
              <NumberDraftInput
                id="rs-swap-life" step={1} className="sg-num-input" placeholder="none" value={cfg.lifetimeYears} onCommit={(lifetimeYears) => set({ lifetimeYears })}
              />
              <p className="sg-setting-hint">Where the model states none; also turns the yearly cost into the investment the payback uses. With none, no payback is given.</p>
            </div>
            <div className="sg-setting-row">
              <label className="sg-setting-label" htmlFor="rs-swap-payback">Payback from</label>
              <select id="rs-swap-payback" className="sg-num-input" value={cfg.paybackBasis ?? 'operating'} onChange={(e) => set({ paybackBasis: e.target.value as AssetSwapConfig['paybackBasis'] })}>
                <option value="operating">Operating cost saved by the system</option>
                <option value="margin">Change of margin of the units swapped</option>
              </select>
            </div>
          </SectionTab>
        </SectionTabs>
      )}
    </section>
  );
}
