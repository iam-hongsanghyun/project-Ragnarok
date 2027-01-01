/**
 * ESS business-case section (DW3).
 *
 * Sweep battery sizes; the run prices each size's energy-arbitrage revenue
 * against the system marginal price and reports NPV / IRR / payback, picking the
 * NPV-maximising size. It needs a run with one price per hour and bus, so it is
 * not available with stochastic, power flow or N-1 contingency runs.
 */
import React from 'react';
import {
  ContingencyConfig,
  EssConfig,
  PowerFlowConfig,
  StochasticConfig,
} from 'app/types';
import { NumberDraftInput } from 'app/components/NumberDraftInput';
import { defaultEssConfig } from 'results/analysis/company/logic/settings';
import { SectionTab, SectionTabs } from 'app/components/primitives';

/** What a field that is left empty stands for. */
const unset = defaultEssConfig();

export interface EssSectionProps {
  essConfig: EssConfig;
  onEssConfigChange: (config: EssConfig) => void;
  modelBuses: string[];
  stochasticConfig: StochasticConfig;
  powerFlowConfig: PowerFlowConfig;
  contingencyConfig: ContingencyConfig;
}

export function EssSection(props: EssSectionProps) {
  const cfg = props.essConfig;
  const buses = props.modelBuses;
  const blockReason =
    props.stochasticConfig?.enabled ? 'stochastic mode' :
    props.powerFlowConfig?.enabled ? 'power flow' :
    props.contingencyConfig?.enabled ? 'N-1 contingency' : '';
  const blocked = blockReason !== '';
  const set = (patch: Partial<EssConfig>) => props.onEssConfigChange({ ...cfg, ...patch });

  return (
    <section className="constraints-workspace-section">
      <header className="constraints-workspace-section-header">
        <h3>ESS business case</h3>
        <p>
          Is a battery viable here, and at what size? Sweep storage sizes; each is
          run as a price-taker against the system marginal price (charge cheap,
          discharge dear) and turned into NPV / IRR / payback. The run reports the
          size curve and the NPV-maximising size. Energy-arbitrage revenue only —
          capacity value and ancillary services are not modelled.
        </p>
      </header>

      <div className="sg-setting-row">
        <label className="sg-setting-label">Mode</label>
        <div className="sg-btn-row">
          <button className={`tb-btn sg-solver-btn${!cfg.enabled ? '' : ' tb-btn--muted'}`} onClick={() => set({ enabled: false })}>Off</button>
          <button
            className={`tb-btn sg-solver-btn${cfg.enabled ? '' : ' tb-btn--muted'}`}
            disabled={blocked}
            title={blocked ? `Disable ${blockReason} to enable the ESS business case` : undefined}
            onClick={() => set({ enabled: true })}
          >
            Size sweep
          </button>
        </div>
        {blocked && (
          <p className="sg-setting-hint" style={{ color: 'var(--danger, #dc2626)' }}>
            <strong>Disable {blockReason} to enable the ESS business case.</strong>
          </p>
        )}
      </div>

      {cfg.enabled && (
        <SectionTabs id="ess" label="ESS business case">
          <SectionTab id="storage" label="Storage">
            <div className="sg-setting-row">
              <label className="sg-setting-label" htmlFor="rs-ess-bus">Bus</label>
              {buses.length > 0 ? (
                <select id="rs-ess-bus" className="sg-num-input" value={cfg.bus} onChange={(e) => set({ bus: e.target.value })}>
                  <option value="">Auto (most volatile electricity bus)</option>
                  {buses.map((b) => <option key={b} value={b}>{b}</option>)}
                </select>
              ) : (
                <input id="rs-ess-bus" type="text" className="sg-num-input" placeholder="auto" value={cfg.bus} onChange={(e) => set({ bus: e.target.value })} />
              )}
              <p className="sg-setting-hint">Where to site the battery. Auto picks the most price-volatile electricity bus (hydrogen, gas and heat buses are skipped).</p>
            </div>

            <div className="sg-setting-row">
              <label className="sg-setting-label" htmlFor="rs-ess-hours">Duration (hours)</label>
              <NumberDraftInput
                id="rs-ess-hours" min={0} step={0.25} className="sg-num-input" value={cfg.maxHours} placeholder="needed"
                onCommit={(maxHours) => set({ maxHours })}
              />
              <p className="sg-setting-hint">Energy capacity = power × duration (e.g. 4 h = a 4-hour battery).</p>
            </div>
            <div className="sg-setting-row">
              <label className="sg-setting-label" htmlFor="rs-ess-eff">Round-trip efficiency (%)</label>
              <NumberDraftInput
                id="rs-ess-eff" step={1} className="sg-num-input" scale={100} value={cfg.roundTripEfficiency}
                whenEmpty={1} onCommit={(roundTripEfficiency) => set({ roundTripEfficiency })}
              />
              <p className="sg-setting-hint">Empty: 100, no losses. At 0 or below no case can be solved, and the run says so.</p>
            </div>
            <div className="sg-setting-row">
              <label className="sg-setting-label" htmlFor="rs-ess-eff-in">Charging efficiency (%)</label>
              <NumberDraftInput
                id="rs-ess-eff-in" step={1} className="sg-num-input" scale={100} placeholder="root of the round trip" value={cfg.chargeEfficiency} onCommit={(chargeEfficiency) => set({ chargeEfficiency })}
              />
            </div>
            <div className="sg-setting-row">
              <label className="sg-setting-label" htmlFor="rs-ess-eff-out">Discharging efficiency (%)</label>
              <NumberDraftInput
                id="rs-ess-eff-out" step={1} className="sg-num-input" scale={100} placeholder="root of the round trip" value={cfg.dischargeEfficiency} onCommit={(dischargeEfficiency) => set({ dischargeEfficiency })}
              />
            </div>
            <div className="sg-setting-row">
              <label className="sg-setting-label" htmlFor="rs-ess-cyclic">State of charge</label>
              <select id="rs-ess-cyclic" className="sg-num-input" value={cfg.cyclic === false ? 'free' : 'cyclic'} onChange={(e) => set({ cyclic: e.target.value === 'cyclic' })}>
                <option value="cyclic">Ends as full as it starts</option>
                <option value="free">Starts empty, ends free</option>
              </select>
            </div>

            <div className="sg-setting-row">
              <label className="sg-setting-label" htmlFor="rs-ess-loss">Standing loss (%/h)</label>
              <NumberDraftInput
                id="rs-ess-loss" max={100} step={0.01} className="sg-num-input" scale={100} value={cfg.standingLoss} whenEmpty={0}
                onCommit={(standingLoss) => set({ standingLoss })}
              />
              <p className="sg-setting-hint">Share of stored energy that leaks away each hour (0 for a battery, higher for thermal or tank storage).</p>
            </div>
          </SectionTab>
          <SectionTab id="costs" label="Costs" problem={cfg.capitalCostPerMW == null && cfg.capitalCostPerMWh == null && 'A capital cost per MW or per MWh is needed.'}>
            <div className="sg-setting-row">
              <label className="sg-setting-label" htmlFor="rs-ess-capex">Capital cost (/MW/yr)</label>
              <NumberDraftInput
                id="rs-ess-capex" step={1000} className="sg-num-input" value={cfg.capitalCostPerMW}
                placeholder="this or the next one" onCommit={(capitalCostPerMW) => set({ capitalCostPerMW })}
              />
              <p className="sg-setting-hint">Annualised (per year), the same basis as every capital cost in the model; the overnight cost is derived from it over the lifetime below.</p>
            </div>

            <div className="sg-setting-row">
              <label className="sg-setting-label" htmlFor="rs-ess-capex-mwh">Energy cost (/MWh/yr)</label>
              <NumberDraftInput
                id="rs-ess-capex-mwh" step={500} className="sg-num-input" value={cfg.capitalCostPerMWh} placeholder="this or the one above"
                onCommit={(capitalCostPerMWh) => set({ capitalCostPerMWh })}
              />
              <p className="sg-setting-hint">Annualised capital cost of the energy capacity (power × duration), on top of the per-MW cost. A run is refused with neither.</p>
            </div>

            <div className="sg-setting-row">
              <label className="sg-setting-label" htmlFor="rs-ess-fom">Fixed O&amp;M (/MW/yr)</label>
              <NumberDraftInput
                id="rs-ess-fom" step={500} className="sg-num-input" value={cfg.fixedOmPerMWYear} whenEmpty={0}
                onCommit={(fixedOmPerMWYear) => set({ fixedOmPerMWYear })}
              />
            </div>

            <div className="sg-setting-row">
              <label className="sg-setting-label" htmlFor="rs-ess-vom">Variable cost (/MWh discharged)</label>
              <NumberDraftInput
                id="rs-ess-vom" step={0.5} className="sg-num-input" value={cfg.variableCostPerMWh} whenEmpty={0}
                onCommit={(variableCostPerMWh) => set({ variableCostPerMWh })}
              />
            </div>

            <div className="sg-setting-row">
              <label className="sg-setting-label" htmlFor="rs-ess-life">Lifetime (years)</label>
              <NumberDraftInput
                id="rs-ess-life" min={1} step={1} className="sg-num-input" placeholder="no end" value={cfg.lifetimeYears}
                onCommit={(lifetimeYears) => set({ lifetimeYears })}
              />
              <p className="sg-setting-hint">Cash-flow horizon for NPV / IRR / payback. Empty: the storage has no end of life.</p>
            </div>
          </SectionTab>
          <SectionTab id="prices" label="Market prices">
            <div className="sg-setting-row">
              <label className="sg-setting-label" htmlFor="rs-ess-buy">Added to the price when charging (/MWh)</label>
              <NumberDraftInput
                id="rs-ess-buy" step={1} className="sg-num-input" placeholder="0" value={cfg.buyAdder} onCommit={(buyAdder) => set({ buyAdder })}
              />
              <p className="sg-setting-hint">Grid fee or levy on energy bought.</p>
            </div>
            <div className="sg-setting-row">
              <label className="sg-setting-label" htmlFor="rs-ess-sell">Taken off the price when discharging (/MWh)</label>
              <NumberDraftInput
                id="rs-ess-sell" step={1} className="sg-num-input" placeholder="0" value={cfg.sellDeduction} onCommit={(sellDeduction) => set({ sellDeduction })}
              />
            </div>
          </SectionTab>
          <SectionTab id="sizes" label="Sizes">
            <div className="sg-setting-row">
              <label className="sg-setting-label" htmlFor="rs-ess-min">Min size (MW)</label>
              <NumberDraftInput
                id="rs-ess-min" min={0} step={5} className="sg-num-input" value={cfg.minSizeMW} placeholder="needed"
                onCommit={(minSizeMW) => set({ minSizeMW })}
              />
            </div>
            <div className="sg-setting-row">
              <label className="sg-setting-label" htmlFor="rs-ess-max">Max size (MW)</label>
              <NumberDraftInput
                id="rs-ess-max" min={0} step={10} className="sg-num-input" value={cfg.maxSizeMW} placeholder="needed"
                onCommit={(maxSizeMW) => set({ maxSizeMW })}
              />
            </div>
            <div className="sg-setting-row">
              <label className="sg-setting-label" htmlFor="rs-ess-steps">Sweep steps</label>
              <NumberDraftInput
                id="rs-ess-steps" min={1} step={1} className="sg-num-input" integer value={cfg.steps} whenEmpty={unset.steps}
                onCommit={(steps) => set({ steps })}
              />
              <p className="sg-setting-hint">Sizes between min and max; one re-solve per step.</p>
            </div>
          </SectionTab>
        </SectionTabs>
      )}
    </section>
  );
}
