/**
 * Thermal forced-outage Monte Carlo section — reliability run mode.
 */
import React from 'react';
import { OutageMcConfig } from 'app/types';
import { usePersistedState } from 'app/hooks/usePersistedState';
import { NumberDraftInput } from 'app/components/NumberDraftInput';
import { defaultOutageMcConfig } from 'run/scenarios/logic/scenarios';

/** What a field that is left empty stands for. */
const unset = defaultOutageMcConfig();

// Same localStorage key PhysicalRiskView.tsx persists its live session id
// under — read-only here (this section never writes it), just so the hint
// can default to "whatever session the Physical Risk tab currently has open".
const PHYSICAL_RISK_SESSION_KEY = 'ui:physical-risk-session-id';

export interface OutageMcSectionProps {
  outageMcConfig: OutageMcConfig;
  onOutageMcConfigChange: (config: OutageMcConfig) => void;
}

export function OutageMcSection(props: OutageMcSectionProps) {
  const cfg = props.outageMcConfig;
  const set = (patch: Partial<OutageMcConfig>) => props.onOutageMcConfigChange({ ...cfg, ...patch });
  const [physicalRiskTabSessionId] = usePersistedState<string | null>(PHYSICAL_RISK_SESSION_KEY, null);

  return (
    <section className="constraints-workspace-section">
      <header className="constraints-workspace-section-header">
        <h3>Outage Monte Carlo</h3>
        <p>
          Monte-Carlo forced-outage reliability: samples random generator up/down
          states (EFOR + repair time) across many synthetic years and reports the
          DISTRIBUTION of loss-of-load (LOLE) and expected unserved energy (EUE) —
          P50/P95, not a point estimate.
        </p>
      </header>
      <div className="sg-setting-row">
        <label className="sg-setting-label">Mode</label>
        <div className="sg-btn-row">
          <button
            className={`tb-btn sg-solver-btn${!cfg.enabled ? '' : ' tb-btn--muted'}`}
            onClick={() => set({ enabled: false })}
          >
            Off
          </button>
          <button
            className={`tb-btn sg-solver-btn${cfg.enabled ? '' : ' tb-btn--muted'}`}
            onClick={() => set({ enabled: true })}
          >
            On
          </button>
        </div>
      </div>

      {cfg.enabled && (
        <>
          <div className="sg-setting-divider" />
          <div className="sg-setting-row">
            <label className="sg-setting-label">Monte-Carlo samples</label>
            <NumberDraftInput
              className="sg-number-input" min={1} step={50} integer value={cfg.nMembers} whenEmpty={unset.nMembers}
              onCommit={(nMembers) => set({ nMembers })}
            />
            <p className="sg-setting-hint">Number of synthetic years drawn from the outage/repair distribution.</p>
          </div>

          <div className="sg-setting-row">
            <label className="sg-setting-label">Random seed</label>
            <NumberDraftInput
              className="sg-number-input" step={1} value={cfg.seed} whenEmpty={unset.seed} onCommit={(seed) => set({ seed })}
            />
            <p className="sg-setting-hint">Fixed seed makes the ensemble reproducible.</p>
          </div>

          <div className="sg-setting-row">
            <label className="sg-setting-label">Forced outage rate (%)</label>
            <NumberDraftInput
              className="sg-number-input" min={0} max={100} step={0.5} scale={100} value={cfg.forcedOutageRate}
              whenEmpty={unset.forcedOutageRate} onCommit={(forcedOutageRate) => set({ forcedOutageRate })}
            />
            <p className="sg-setting-hint">EFOR fallback applied to generators without an explicit forced-outage rate.</p>
          </div>

          <div className="sg-setting-row">
            <label className="sg-setting-label">Mean time to repair (h)</label>
            <NumberDraftInput
              className="sg-number-input" min={0} step={1} value={cfg.mttrHours} whenEmpty={unset.mttrHours}
              onCommit={(mttrHours) => set({ mttrHours })}
            />
            <p className="sg-setting-hint">Average hours a unit stays down once it forces an outage.</p>
          </div>

          <div className="sg-setting-row">
            <label className="sg-setting-label">Renewable ensemble</label>
            <div className="sg-btn-row">
              <button
                className={`tb-btn sg-solver-btn${!cfg.includeRenewableEnsemble ? '' : ' tb-btn--muted'}`}
                onClick={() => set({ includeRenewableEnsemble: false })}
              >
                Thermal only
              </button>
              <button
                className={`tb-btn sg-solver-btn${cfg.includeRenewableEnsemble ? '' : ' tb-btn--muted'}`}
                onClick={() => set({ includeRenewableEnsemble: true })}
              >
                Include renewables
              </button>
            </div>
            <p className="sg-setting-hint">
              {cfg.includeRenewableEnsemble
                ? 'Each Monte-Carlo draw also samples renewable output variability, combining weather and forced-outage risk.'
                : 'Only thermal forced-outage risk is sampled; renewable output follows the base profile.'}
            </p>
          </div>

          <div className="sg-setting-divider" />
          <div className="sg-setting-row">
            <label className="sg-setting-label">Physical-risk uplift</label>
            <div className="sg-btn-row">
              <button
                className={`tb-btn sg-solver-btn${!cfg.physicalRiskUplift ? '' : ' tb-btn--muted'}`}
                onClick={() => set({ physicalRiskUplift: false })}
              >
                Off
              </button>
              <button
                className={`tb-btn sg-solver-btn${!!cfg.physicalRiskUplift ? '' : ' tb-btn--muted'}`}
                onClick={() => set({ physicalRiskUplift: true })}
              >
                On
              </button>
            </div>
            <p className="sg-setting-hint">
              Opt-in: raises each generator's forced-outage rate by its Physical Risk portfolio's
              damage ratio (expected annual impact / asset value, up to the cap below) from that
              session's latest completed run. Provenance is reported alongside the outage-MC result.
            </p>
          </div>

          {cfg.physicalRiskUplift && (
            <>
          <div className="sg-setting-row">
            <label className="sg-setting-label">Highest uplift (%)</label>
            <NumberDraftInput
              className="sg-number-input" step={5} scale={100} value={cfg.upliftCap ?? null} whenEmpty={0.5}
              onCommit={(upliftCap) => set({ upliftCap })}
            />
            <p className="sg-setting-hint">A larger damage ratio is held here; the result says for which units.</p>
          </div>
          <div className="sg-setting-row">
            <label className="sg-setting-label">Highest total outage rate (%)</label>
            <NumberDraftInput
              className="sg-number-input" step={1} scale={100} value={cfg.maxTotalOutageRate ?? null} whenEmpty={0.95}
              onCommit={(maxTotalOutageRate) => set({ maxTotalOutageRate })}
            />
            <p className="sg-setting-hint">Own rate plus uplift. Below 100, since a unit that is always out has no repair.</p>
          </div>
            </>
          )}

          {cfg.physicalRiskUplift && (
            <div className="sg-setting-row">
              <label className="sg-setting-label">Physical-risk session</label>
              <input
                type="text"
                className="sg-text-input"
                placeholder={physicalRiskTabSessionId ?? 'no session open in the Physical Risk tab'}
                value={cfg.physicalRiskSessionId ?? ''}
                onChange={(e) => set({ physicalRiskSessionId: e.target.value })}
              />
              {!cfg.physicalRiskSessionId && physicalRiskTabSessionId && (
                <button
                  type="button"
                  className="tb-btn sg-solver-btn"
                  onClick={() => set({ physicalRiskSessionId: physicalRiskTabSessionId })}
                >
                  Use current Physical Risk tab session
                </button>
              )}
              <p className="sg-setting-hint">
                Session id from the Physical Risk tab's current portfolio. Leave blank and click the
                button to use the tab's currently open session, or paste a session id manually.
              </p>
            </div>
          )}
        </>
      )}

      <div className="sg-setting-divider" />
      <h4 className="sg-setting-group">For every reliability study</h4>
      <p className="sg-setting-hint">These hold for the adequacy readout, this study, ELCC, correlated sampling and convergence sampling, also when this study is off.</p>
          <div className="sg-setting-row">
            <label className="sg-setting-label">Demand and units</label>
            <div className="sg-btn-row">
              <button className={`tb-btn sg-solver-btn${!cfg.electricityOnly ? '' : ' tb-btn--muted'}`} onClick={() => set({ electricityOnly: false })}>All buses</button>
              <button className={`tb-btn sg-solver-btn${cfg.electricityOnly ? '' : ' tb-btn--muted'}`} onClick={() => set({ electricityOnly: true })}>Electricity only</button>
            </div>
            <p className="sg-setting-hint">All buses: demand and generators of heat, fuel and hydrogen are added to those of electricity on one node. Electricity only: links that bring another carrier to an electricity bus count as units, with the outage columns of the links sheet.</p>
          </div>
          <div className="sg-setting-row">
            <label className="sg-setting-label">Hours of a year</label>
            <NumberDraftInput
              className="sg-number-input" step={24} value={cfg.hoursPerYear ?? null} whenEmpty={8760}
              onCommit={(hoursPerYear) => set({ hoursPerYear })}
            />
            <p className="sg-setting-hint">A shorter window is scaled to this many hours.</p>
          </div>
          <div className="sg-setting-row">
            <label className="sg-setting-label">Readout: ensemble members</label>
            <NumberDraftInput
              className="sg-number-input" min={1} step={50} integer value={cfg.readoutMembers ?? null} whenEmpty={200}
              onCommit={(readoutMembers) => set({ readoutMembers })}
            />
            <p className="sg-setting-hint">Renewable profiles drawn for the adequacy readout that every run has.</p>
          </div>
          <div className="sg-setting-row">
            <label className="sg-setting-label">Readout: variability (%)</label>
            <NumberDraftInput
              className="sg-number-input" step={1} scale={100} value={cfg.readoutVariability ?? null} whenEmpty={0.15}
              onCommit={(readoutVariability) => set({ readoutVariability })}
            />
            <p className="sg-setting-hint">Relative spread of those profiles around the base profile.</p>
          </div>
          <div className="sg-setting-row">
            <label className="sg-setting-label">Readout: random seed</label>
            <NumberDraftInput
              className="sg-number-input" step={1} integer value={cfg.readoutSeed ?? null} whenEmpty={11}
              onCommit={(readoutSeed) => set({ readoutSeed })}
            />
            <p className="sg-setting-hint">Fixed seed makes the readout reproducible.</p>
          </div>
      <p className="sg-setting-hint">Which carriers follow the weather is stated in the column weather_driven of the carriers sheet; blank = the name contains solar, pv or wind. They have a profile and no random outages, unless the unit states an outage rate of its own.</p>
    </section>
  );
}
