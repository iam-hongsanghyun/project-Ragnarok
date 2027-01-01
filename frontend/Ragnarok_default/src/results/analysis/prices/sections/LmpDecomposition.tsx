/**
 * LMP decomposition section — post-process that splits each bus's locational
 * marginal price into an energy component and a congestion premium.
 */
import React from 'react';
import { NumberDraftInput } from 'app/components/NumberDraftInput';
import { LmpDecompositionConfig } from 'app/types';
import { SectionTab, SectionTabs } from 'app/components/primitives';

export interface LmpDecompositionSectionProps {
  lmpDecompositionConfig: LmpDecompositionConfig;
  onLmpDecompositionConfigChange: (config: LmpDecompositionConfig) => void;
}

export function LmpDecompositionSection(props: LmpDecompositionSectionProps) {
  const cfg = props.lmpDecompositionConfig;
  const set = (patch: Partial<LmpDecompositionConfig>) => props.onLmpDecompositionConfigChange({ ...cfg, ...patch });

  return (
    <section className="constraints-workspace-section">
      <header className="constraints-workspace-section-header">
        <h3>LMP decomposition</h3>
        <p>
          Splits each bus's locational marginal price into an energy component
          (uniform) and a congestion premium, and reports congestion rent per
          line.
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

      <SectionTabs id="lmpDecomposition" label="LMP decomposition">
        {cfg.enabled && (
          <SectionTab id="reference" label="Reference and congestion">
            <div className="sg-setting-row">
              <label className="sg-setting-label">Reference mode</label>
              <div className="sg-btn-row">
                <button
                  className={`tb-btn sg-solver-btn${cfg.referenceMode === 'load-weighted' ? '' : ' tb-btn--muted'}`}
                  onClick={() => set({ referenceMode: 'load-weighted' })}
                >
                  Load-weighted
                </button>
                <button
                  className={`tb-btn sg-solver-btn${cfg.referenceMode === 'min' ? '' : ' tb-btn--muted'}`}
                  onClick={() => set({ referenceMode: 'min' })}
                >
                  Minimum LMP
                </button>
                <button
                  className={`tb-btn sg-solver-btn${cfg.referenceMode === 'bus' ? '' : ' tb-btn--muted'}`}
                  onClick={() => set({ referenceMode: 'bus' })}
                >
                  Reference bus
                </button>
              </div>
              <p className="sg-setting-hint">
                {cfg.referenceMode === 'load-weighted' && 'Load-weighted (system energy price).'}
                {cfg.referenceMode === 'min' && 'Minimum LMP (cheapest bus = energy).'}
                {cfg.referenceMode === 'bus' && 'Reference bus.'}
              </p>
            </div>

            {cfg.referenceMode === 'bus' && (
              <div className="sg-setting-row">
                <label className="sg-setting-label">Reference bus</label>
                <input
                  type="text"
                  className="sg-text-input"
                  value={cfg.referenceBus}
                  placeholder="needed: bus name"
                  onChange={(e) => set({ referenceBus: e.target.value })}
                  onBlur={(e) => set({ referenceBus: e.target.value.trim() })}
                />
                <p className="sg-setting-hint">Bus whose LMP is the energy price. Needed: a run with this reference is refused without it.</p>
              </div>
            )}

            <div className="sg-setting-row">
              <label className="sg-setting-label" htmlFor="rs-lmp-congested">Congested from (% of capacity)</label>
              <NumberDraftInput
                id="rs-lmp-congested" step={1} scale={100} className="sg-num-input" value={cfg.congestedAt} whenEmpty={0.99}
                onCommit={(congestedAt) => set({ congestedAt })}
              />
              <p className="sg-setting-hint">Flow over capacity from which an hour of a line or link counts as congested. It changes the count of hours, not the prices or the rent.</p>
            </div>
          </SectionTab>
        )}
        <SectionTab id="tolerances" label="Tolerances">
          <p className="sg-setting-hint">These two also hold when the decomposition is off.</p>
          <div className="sg-setting-row">
            <label className="sg-setting-label">Price difference that counts as none (/MWh)</label>
            <NumberDraftInput
              className="sg-num-input" step={0.000001} value={cfg.priceTolerance ?? null} whenEmpty={0.000001}
              onCommit={(priceTolerance) => set({ priceTolerance })}
            />
            <p className="sg-setting-hint">Below it all buses have one price and nothing is congested. The marginal limits of the Analytics cards use it too.</p>
          </div>
          <div className="sg-setting-row">
            <label className="sg-setting-label">A unit counts as off below (MW)</label>
            <NumberDraftInput
              className="sg-num-input" step={0.001} value={cfg.offBelowMw ?? null} whenEmpty={0.001}
              onCommit={(offBelowMw) => set({ offBelowMw })}
            />
            <p className="sg-setting-hint">Used to name the unit that sets the price.</p>
          </div>
        </SectionTab>
      </SectionTabs>
    </section>
  );
}
