/**
 * Correlated multi-driver Monte Carlo section — reliability run mode.
 */
import React, { useState } from 'react';
import { CorrelatedSamplingConfig } from 'app/types';
import { NumberDraftInput } from 'app/components/NumberDraftInput';
import { defaultCorrelatedSamplingConfig } from 'results/analysis/reliability/logic/settings';
import { SectionTab, SectionTabs } from 'app/components/primitives';

/** What a field that is left empty stands for. */
const unset = defaultCorrelatedSamplingConfig();

export interface CorrelatedSamplingSectionProps {
  correlatedSamplingConfig: CorrelatedSamplingConfig;
  onCorrelatedSamplingConfigChange: (config: CorrelatedSamplingConfig) => void;
}

export function CorrelatedSamplingSection(props: CorrelatedSamplingSectionProps) {
  const cfg = props.correlatedSamplingConfig;
  const set = (patch: Partial<CorrelatedSamplingConfig>) => props.onCorrelatedSamplingConfigChange({ ...cfg, ...patch });
  const [carriersText, setCarriersText] = useState(() => (cfg.inflowCarriers ?? []).join(', '));

  const given = [cfg.loadSensitivity, cfg.loadStd, cfg.renewableSensitivity, cfg.renewableStd, cfg.inflowSensitivity, cfg.inflowStd].some((v) => v != null);
  const unstated = !given && 'Demand, renewables or hydro has to move: all six values are empty.';

  return (
    <section className="constraints-workspace-section">
      <header className="constraints-workspace-section-header">
        <h3>Correlated sampling</h3>
        <p>
          Correlated Monte-Carlo over weather-driven stress: a common stress
          factor drives demand UP while renewable output and hydro inflow drop
          together (a cold-calm event), so the reliability distribution
          captures co-movement independent draws miss. Reports LOLE/EUE
          P50/P95.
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
        <p className="sg-setting-hint">An empty field is 0: that part does not move. At least one value of demand, renewables or hydro has to be given.</p>
      )}
      {cfg.enabled && (
        <SectionTabs id="correlatedSampling" label="Correlated sampling">
          <SectionTab id="samples" label="Samples">
            <div className="sg-setting-row">
              <label className="sg-setting-label">Monte-Carlo samples</label>
              <NumberDraftInput
                className="sg-number-input" min={1} step={50} integer value={cfg.nMembers} whenEmpty={unset.nMembers}
                onCommit={(nMembers) => set({ nMembers })}
              />
              <p className="sg-setting-hint">Number of synthetic years drawn from the correlated stress distribution.</p>
            </div>

            <div className="sg-setting-row">
              <label className="sg-setting-label">Random seed</label>
              <NumberDraftInput
                className="sg-number-input" step={1} value={cfg.seed} whenEmpty={unset.seed} onCommit={(seed) => set({ seed })}
              />
              <p className="sg-setting-hint">Fixed seed makes the ensemble reproducible.</p>
            </div>
          </SectionTab>
          <SectionTab id="demand" label="Demand" problem={unstated}>
            <div className="sg-setting-row">
              <label className="sg-setting-label">Demand sensitivity</label>
              <NumberDraftInput
                className="sg-number-input" step={0.05} value={cfg.loadSensitivity} whenEmpty={0}
                onCommit={(loadSensitivity) => set({ loadSensitivity })}
              />
              <p className="sg-setting-hint">How strongly demand rises with the common stress factor (a cold snap).</p>
            </div>

            <div className="sg-setting-row">
              <label className="sg-setting-label">Demand idiosyncratic std</label>
              <NumberDraftInput
                className="sg-number-input" min={0} step={0.01} value={cfg.loadStd} whenEmpty={0}
                onCommit={(loadStd) => set({ loadStd })}
              />
              <p className="sg-setting-hint">Independent (non-correlated) demand noise, std dev.</p>
            </div>
          </SectionTab>
          <SectionTab id="renewables" label="Renewables" problem={unstated}>
            <div className="sg-setting-row">
              <label className="sg-setting-label">Renewable CF sensitivity</label>
              <NumberDraftInput
                className="sg-number-input" step={0.05} value={cfg.renewableSensitivity} whenEmpty={0}
                onCommit={(renewableSensitivity) => set({ renewableSensitivity })}
              />
              <p className="sg-setting-hint">How strongly renewable output falls with the common stress factor (calm wind/low sun).</p>
            </div>

            <div className="sg-setting-row">
              <label className="sg-setting-label">Renewable idiosyncratic std</label>
              <NumberDraftInput
                className="sg-number-input" min={0} step={0.01} value={cfg.renewableStd} whenEmpty={0}
                onCommit={(renewableStd) => set({ renewableStd })}
              />
              <p className="sg-setting-hint">Independent (non-correlated) renewable capacity-factor noise, std dev.</p>
            </div>
          </SectionTab>
          <SectionTab id="hydro" label="Hydro" problem={unstated}>
            <div className="sg-setting-row">
              <label className="sg-setting-label">Hydro inflow sensitivity</label>
              <NumberDraftInput
                className="sg-number-input" step={0.05} value={cfg.inflowSensitivity} whenEmpty={0}
                onCommit={(inflowSensitivity) => set({ inflowSensitivity })}
              />
              <p className="sg-setting-hint">How strongly hydro inflow falls with the common stress factor (dry spell).</p>
            </div>

            <div className="sg-setting-row">
              <label className="sg-setting-label">Hydro inflow idiosyncratic std</label>
              <NumberDraftInput
                className="sg-number-input" min={0} step={0.01} value={cfg.inflowStd} whenEmpty={0}
                onCommit={(inflowStd) => set({ inflowStd })}
              />
              <p className="sg-setting-hint">Independent (non-correlated) hydro inflow noise, std dev.</p>
            </div>

            <div className="sg-setting-row">
              <label className="sg-setting-label">Generators that follow the inflow</label>
              <input
                type="text" className="sg-text-input" value={carriersText} placeholder="None"
                onChange={(e) => setCarriersText(e.target.value)}
                onBlur={(e) => set({ inflowCarriers: e.target.value.split(',').map((c) => c.trim()).filter((c) => c.length > 0) })}
              />
              <p className="sg-setting-hint">Comma-separated carriers, for example run-of-river. Storage units with an inflow always follow it.</p>
            </div>
          </SectionTab>
        </SectionTabs>
      )}
    </section>
  );
}
