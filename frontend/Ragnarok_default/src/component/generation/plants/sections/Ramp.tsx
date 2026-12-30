/**
 * Ramp-rate limits section — timestep-weighted ramp constraint.
 */
import React from 'react';
import { RampConfig } from 'app/types';
import { NumberDraftInput } from 'app/components/NumberDraftInput';

export interface RampSectionProps {
  rampConfig: RampConfig;
  onRampConfigChange: (config: RampConfig) => void;
  /** Carriers of the model's generators, to choose from. */
  modelCarriers?: string[];
}

export function RampSection(props: RampSectionProps) {
  const cfg = props.rampConfig;
  const set = (patch: Partial<RampConfig>) => props.onRampConfigChange({ ...cfg, ...patch });

  const chosen = cfg.carriers ?? [];
  const setCarriers = (next: string[]) => {
    const { carriers: _previous, ...rest } = cfg;
    props.onRampConfigChange(next.length ? { ...rest, carriers: next } : rest);
  };

  return (
    <section className="constraints-workspace-section">
      <header className="constraints-workspace-section-header">
        <h3>Ramp-rate limits</h3>
        <p>
          Default ramp rate for units that have none of their own. PyPSA's ramp limit is a fraction of
          capacity per SNAPSHOT, so the rate you state here (%/hour) is written for the run as
          min(1, rate × hours per snapshot) using the weights the run uses (blank when ≥ 100 % per snapshot),
          and PyPSA's own constraint enforces it, including across rolling windows. A unit's own rate lives
          in the RAGNAROK_TimeUnits sheet (per hour or per minute).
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
            <label className="sg-setting-label">Ramp up limit (%/hour)</label>
            <NumberDraftInput
              className="sg-number-input" min={0} step={1} scale={100} value={cfg.rampLimitUp} placeholder="needed"
              onCommit={(rampLimitUp) => set({ rampLimitUp })}
            />
            <p className="sg-setting-hint">Max upward ramp, as a share of capacity per hour. Needed unless every unit has its own; a unit without a limit gets the unit "unlimited" in RAGNAROK_TimeUnits.</p>
          </div>

          <div className="sg-setting-row">
            <label className="sg-setting-label">Ramp down limit (%/hour)</label>
            <NumberDraftInput
              className="sg-number-input" min={0} step={1} scale={100} value={cfg.rampLimitDown} placeholder="needed"
              onCommit={(rampLimitDown) => set({ rampLimitDown })}
            />
            <p className="sg-setting-hint">Max downward ramp, as a share of capacity per hour. Needed unless every unit has its own.</p>
          </div>

          <div className="sg-setting-row">
            <label className="sg-setting-label">Applies to</label>
            <div className="sg-btn-row">
              <button
                className={`tb-btn sg-solver-btn${!chosen.length && cfg.appliesTo === 'all' ? '' : ' tb-btn--muted'}`}
                onClick={() => props.onRampConfigChange({ ...cfg, appliesTo: 'all', carriers: undefined })}
              >
                All units
              </button>
              <button
                className={`tb-btn sg-solver-btn${!chosen.length && cfg.appliesTo === 'thermal' ? '' : ' tb-btn--muted'}`}
                onClick={() => props.onRampConfigChange({ ...cfg, appliesTo: 'thermal', carriers: undefined })}
              >
                Thermal only
              </button>
            </div>
            <p className="sg-setting-hint">
              {chosen.length
                ? `Only generators of these carriers: ${chosen.join(', ')}.`
                : cfg.appliesTo === 'thermal'
                  ? 'Generators whose carrier name holds solar, pv or wind are left out. Choose carriers below for another set.'
                  : 'Every generator is subject to the ramp limit.'}
            </p>
          </div>
          {(props.modelCarriers ?? []).length > 0 && (
            <div className="sg-setting-row">
              <label className="sg-setting-label">Or these carriers</label>
              <div className="sg-btn-row">
                {[...new Set([...(props.modelCarriers ?? []), ...chosen])].map((c) => (
                  <button
                    key={c}
                    aria-pressed={chosen.includes(c)}
                    className={`tb-btn sg-solver-btn${chosen.includes(c) ? '' : ' tb-btn--muted'}`}
                    onClick={() => setCarriers(chosen.includes(c) ? chosen.filter((x) => x !== c) : [...chosen, c])}
                  >
                    {c}
                  </button>
                ))}
              </div>
            </div>
          )}
        </>
      )}
    </section>
  );
}
