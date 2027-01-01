/**
 * Convergence-controlled sampling + maintenance placement section — reliability run mode.
 */
import React, { useState } from 'react';
import { ConvergenceConfig } from 'app/types';
import { NumberDraftInput } from 'app/components/NumberDraftInput';
import { defaultConvergenceConfig } from 'results/analysis/reliability/logic/settings';
import { SectionTab, SectionTabs } from 'app/components/primitives';

/** What a field that is left empty stands for. */
const unset = defaultConvergenceConfig();

export interface ConvergenceSectionProps {
  convergenceConfig: ConvergenceConfig;
  onConvergenceConfigChange: (config: ConvergenceConfig) => void;
}

export function ConvergenceSection(props: ConvergenceSectionProps) {
  const cfg = props.convergenceConfig;
  const set = (patch: Partial<ConvergenceConfig>) => props.onConvergenceConfigChange({ ...cfg, ...patch });
  const [carriersText, setCarriersText] = useState(() => cfg.maintenanceCarriers.join(', '));

  const commitMaintenanceCarriers = (text: string) => {
    const maintenanceCarriers = text.split(',').map((c) => c.trim()).filter((c) => c.length > 0);
    set({ maintenanceCarriers });
  };

  return (
    <section className="constraints-workspace-section">
      <header className="constraints-workspace-section-header">
        <h3>Convergence sampling</h3>
        <p>
          Draws the forced-outage Monte Carlo in batches until the target
          reliability metric's standard error converges — a defensible sample
          count instead of a fixed guess. Optional maintenance placement
          schedules planned outages into low-load windows and folds them into
          the risk.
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
        <SectionTabs id="convergence" label="Convergence sampling">
          <SectionTab id="stop" label="Stopping rule">
            <div className="sg-setting-row">
              <label className="sg-setting-label">Target metric</label>
              <div className="sg-btn-row">
                <button
                  className={`tb-btn sg-solver-btn${cfg.targetMetric === 'eue' ? '' : ' tb-btn--muted'}`}
                  onClick={() => set({ targetMetric: 'eue' })}
                >
                  EUE
                </button>
                <button
                  className={`tb-btn sg-solver-btn${cfg.targetMetric === 'lole' ? '' : ' tb-btn--muted'}`}
                  onClick={() => set({ targetMetric: 'lole' })}
                >
                  LOLE
                </button>
              </div>
              <p className="sg-setting-hint">Reliability metric whose standard error drives the stopping rule.</p>
            </div>

            <div className="sg-setting-row">
              <label className="sg-setting-label">Tolerance (%)</label>
              <NumberDraftInput
                className="sg-number-input" step={0.5} scale={100} value={cfg.tolerance} whenEmpty={unset.tolerance}
                onCommit={(tolerance) => set({ tolerance })}
              />
              <p className="sg-setting-hint">Relative standard error at which sampling stops. 0: all of the members below are drawn.</p>
            </div>

            <div className="sg-setting-row">
              <label className="sg-setting-label">Batch size</label>
              <NumberDraftInput
                className="sg-number-input" min={1} step={10} integer value={cfg.batchSize} whenEmpty={unset.batchSize}
                onCommit={(batchSize) => set({ batchSize })}
              />
              <p className="sg-setting-hint">Samples drawn per batch before re-checking convergence.</p>
            </div>

            <div className="sg-setting-row">
              <label className="sg-setting-label">Max members</label>
              <NumberDraftInput
                className="sg-number-input" min={1} step={50} integer value={cfg.maxMembers} whenEmpty={unset.maxMembers}
                onCommit={(maxMembers) => set({ maxMembers })}
              />
              <p className="sg-setting-hint">Hard cap on total samples even if the metric hasn't converged.</p>
            </div>

            <div className="sg-setting-row">
              <label className="sg-setting-label">Min members</label>
              <NumberDraftInput
                className="sg-number-input" min={1} step={10} integer value={cfg.minMembers ?? null} whenEmpty={100}
                onCommit={(minMembers) => set({ minMembers })}
              />
              <p className="sg-setting-hint">No stop before this many samples: an early standard error can be small by chance. Two batches are always drawn.</p>
            </div>

            <div className="sg-setting-row">
              <label className="sg-setting-label">Counts as zero below</label>
              <NumberDraftInput
                className="sg-number-input" step={0.000001} value={cfg.zeroEstimate ?? null} whenEmpty={0.000001}
                onCommit={(zeroEstimate) => set({ zeroEstimate })}
              />
              <p className="sg-setting-hint">Value of the metric below which it counts as zero, so that a system without outages of load stops.</p>
            </div>
          </SectionTab>
          <SectionTab id="samples" label="Result and seed">
            <div className="sg-setting-row">
              <label className="sg-setting-label">Confidence level (%)</label>
              <NumberDraftInput
                className="sg-number-input" min={0} max={99.99} step={1} scale={100} value={cfg.confidenceLevel ?? null} whenEmpty={0.95}
                onCommit={(confidenceLevel) => set({ confidenceLevel })}
              />
              <p className="sg-setting-hint">Of the interval given with the result.</p>
            </div>
            <div className="sg-setting-row">
              <label className="sg-setting-label">Random seed</label>
              <NumberDraftInput
                className="sg-number-input" step={1} value={cfg.seed} whenEmpty={unset.seed} onCommit={(seed) => set({ seed })}
              />
              <p className="sg-setting-hint">Fixed seed makes the ensemble reproducible.</p>
            </div>
          </SectionTab>
          <SectionTab id="rates" label="Outage rates">
            <div className="sg-setting-row">
              <label className="sg-setting-label">Forced outage rate (%)</label>
              <NumberDraftInput
                className="sg-number-input" min={0} max={100} step={0.5} scale={100} value={cfg.forcedOutageRate}
                placeholder="needed" onCommit={(forcedOutageRate) => set({ forcedOutageRate })}
              />
              <p className="sg-setting-hint">Needed for units whose row states no rate of its own (column forced_outage_rate): the run is refused without it.</p>
            </div>

            <div className="sg-setting-row">
              <label className="sg-setting-label">Mean time to repair (h)</label>
              <NumberDraftInput
                className="sg-number-input" min={0} step={1} value={cfg.mttrHours} placeholder="needed"
                onCommit={(mttrHours) => set({ mttrHours })}
              />
              <p className="sg-setting-hint">Average hours a unit stays down once it forces an outage. Needed for units whose row states none (column mean_time_to_repair).</p>
            </div>
          </SectionTab>
          <SectionTab id="maintenance" label="Maintenance">
            <div className="sg-setting-row">
              <label className="sg-setting-label">Maintenance placement</label>
              <div className="sg-btn-row">
                <button
                  className={`tb-btn sg-solver-btn${!cfg.maintenanceEnabled ? '' : ' tb-btn--muted'}`}
                  onClick={() => set({ maintenanceEnabled: false })}
                >
                  Off
                </button>
                <button
                  className={`tb-btn sg-solver-btn${cfg.maintenanceEnabled ? '' : ' tb-btn--muted'}`}
                  onClick={() => set({ maintenanceEnabled: true })}
                >
                  On
                </button>
              </div>
              <p className="sg-setting-hint">Schedules planned outages into low-load windows and folds them into the risk. A unit that already has maintenance dates gets no second outage.</p>
            </div>

            {cfg.maintenanceEnabled && (
              <>
                <div className="sg-setting-row">
                  <label className="sg-setting-label">Maintenance length (weeks)</label>
                  <NumberDraftInput
                    className="sg-number-input" min={0} step={1} value={cfg.maintenanceWeeks} placeholder="needed"
                    onCommit={(maintenanceWeeks) => set({ maintenanceWeeks })}
                  />
                  <p className="sg-setting-hint">Duration of each planned maintenance outage. 0.5 is 3.5 days.</p>
                </div>

                <div className="sg-setting-row">
                  <label className="sg-setting-label">Maintenance carriers</label>
                  <input
                    type="text"
                    className="sg-text-input"
                    value={carriersText}
                    placeholder="Auto"
                    onChange={(e) => setCarriersText(e.target.value)}
                    onBlur={(e) => commitMaintenanceCarriers(e.target.value)}
                  />
                  <p className="sg-setting-hint">
                    Comma-separated carrier names to schedule maintenance for. Empty = auto.
                  </p>
                </div>
              </>
            )}
          </SectionTab>
        </SectionTabs>
      )}
    </section>
  );
}
