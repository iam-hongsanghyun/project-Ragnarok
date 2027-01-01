/**
 * ELCC / capacity credit section — reliability run mode.
 */
import React, { useState } from 'react';
import { ElccConfig } from 'app/types';
import { NumberDraftInput } from 'app/components/NumberDraftInput';
import { defaultElccConfig } from 'results/analysis/reliability/logic/settings';
import { SectionTab, SectionTabs } from 'app/components/primitives';

/** What a field that is left empty stands for. */
const unset = defaultElccConfig();

export interface ElccSectionProps {
  elccConfig: ElccConfig;
  onElccConfigChange: (config: ElccConfig) => void;
}

export function ElccSection(props: ElccSectionProps) {
  const cfg = props.elccConfig;
  const set = (patch: Partial<ElccConfig>) => props.onElccConfigChange({ ...cfg, ...patch });
  const [carriersText, setCarriersText] = useState(() => cfg.carriers.join(', '));

  const commitCarriers = (text: string) => {
    const carriers = text.split(',').map((c) => c.trim()).filter((c) => c.length > 0);
    set({ carriers });
  };

  return (
    <section className="constraints-workspace-section">
      <header className="constraints-workspace-section-header">
        <h3>ELCC / capacity credit</h3>
        <p>
          Effective Load-Carrying Capability: the perfectly-firm MW each
          resource (wind/solar/storage) can replace at equal reliability
          (LOLE) — the headline capacity-accreditation metric for IRPs and
          capacity markets. Computed by binary-searching firm capacity against
          the outage-inclusive LOLE.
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
        <SectionTabs id="elcc" label="ELCC">
          <SectionTab id="resources" label="Resources">
            <div className="sg-setting-row">
              <label className="sg-setting-label">Carriers</label>
              <input
                type="text"
                className="sg-text-input"
                value={carriersText}
                placeholder="Auto (variable renewables + storage)"
                onChange={(e) => setCarriersText(e.target.value)}
                onBlur={(e) => commitCarriers(e.target.value)}
              />
              <p className="sg-setting-hint">
                Comma-separated carrier names to evaluate. Empty = auto (variable
                renewables + storage).
              </p>
            </div>
          </SectionTab>
          <SectionTab id="samples" label="Samples">
            <div className="sg-setting-row">
              <label className="sg-setting-label">Monte-Carlo samples</label>
              <NumberDraftInput
                className="sg-number-input" min={1} step={50} integer value={cfg.nMembers} whenEmpty={unset.nMembers}
                onCommit={(nMembers) => set({ nMembers })}
              />
              <p className="sg-setting-hint">Number of synthetic years drawn for the outage-inclusive LOLE.</p>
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
              <p className="sg-setting-hint">The outages against which ELCC is measured. Needed for units whose row states no rate of its own (column forced_outage_rate): the run is refused without it.</p>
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
          <SectionTab id="search" label="Search">
            <div className="sg-setting-row">
              <label className="sg-setting-label">Tolerance (h/year)</label>
              <NumberDraftInput
                className="sg-number-input" step={0.01} value={cfg.toleranceHours ?? null} whenEmpty={0.05}
                onCommit={(toleranceHours) => set({ toleranceHours })}
              />
              <p className="sg-setting-hint">Loss of load above the baseline that still counts as the same reliability.</p>
            </div>

            <div className="sg-setting-row">
              <label className="sg-setting-label">Steps of the search</label>
              <NumberDraftInput
                className="sg-number-input" min={1} step={1} integer value={cfg.maxIterations ?? null} whenEmpty={20}
                onCommit={(maxIterations) => set({ maxIterations })}
              />
              <p className="sg-setting-hint">The firm MW is found by halving a range; each step halves what is left of it.</p>
            </div>
          </SectionTab>
        </SectionTabs>
      )}
    </section>
  );
}
