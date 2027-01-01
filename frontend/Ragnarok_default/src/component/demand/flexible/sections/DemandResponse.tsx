/**
 * Demand response section (M2) — shiftable load.
 *
 * Unlike load shedding (which drops demand at a penalty), this moves demand in
 * time while conserving total energy: each shiftable load gets an energy buffer
 * so consumption fills cheap hours and empties expensive ones. Sizing is a buffer
 * power (fraction of the load's peak) × a buffer duration.
 */
import React from 'react';
import { DemandResponseConfig, WorkbookModel } from 'app/types';
import { SearchableMultiSelect } from 'app/components/SearchableMultiSelect';
import { DemandResponseApply } from './DemandResponseApply';
import { FlexDemand } from './FlexDemand';
import { NumberDraftInput } from 'app/components/NumberDraftInput';
import { defaultDemandResponseConfig } from 'component/demand/flexible/logic/settings';
import { SectionTab, SectionTabs } from 'app/components/primitives';

/** The settings of a new project: only the number of steps has a value. */
const unset = defaultDemandResponseConfig();

export interface DemandResponseSectionProps {
  demandResponseConfig: DemandResponseConfig;
  onDemandResponseConfigChange: (config: DemandResponseConfig) => void;
  model: WorkbookModel;
  /** Push the working model to the session / pull it back: the rows panel reads and writes the session workbook. */
  onSessionSync?: () => Promise<void>;
  onSessionReload?: () => Promise<void>;
}

export function DemandResponseSection(props: DemandResponseSectionProps) {
  const cfg = props.demandResponseConfig;
  const set = (patch: Partial<DemandResponseConfig>) => props.onDemandResponseConfigChange({ ...cfg, ...patch });
  const loadNames = ((props.model.loads ?? []) as Array<{ name?: unknown }>)
    .map((r) => String(r.name ?? '')).filter(Boolean);

  return (
    <section className="constraints-workspace-section">
      <header className="constraints-workspace-section-header">
        <h3>Demand response</h3>
        <p>
          Make demand <strong>shiftable</strong> in time instead of fixed. Each load gets an
          energy buffer, so the system can pre-consume in cheap hours and defer in expensive ones —
          total energy is conserved (nothing is curtailed). This is distinct from load shedding,
          which drops demand at a penalty. Modelled as a per-load buffer (an energy store on a
          demand-response bus fed by a lossless link).
        </p>
      </header>

      <div className="sg-setting-row">
        <label className="sg-setting-label">Mode</label>
        <div className="sg-btn-row">
          <button className={`tb-btn sg-solver-btn${!cfg.enabled ? '' : ' tb-btn--muted'}`} onClick={() => set({ enabled: false })}>Fixed demand</button>
          <button className={`tb-btn sg-solver-btn${cfg.enabled ? '' : ' tb-btn--muted'}`} onClick={() => set({ enabled: true })}>Shiftable</button>
        </div>
        <p className="sg-setting-hint">Move demand in time without dropping it.</p>
      </div>

      <SectionTabs id="demandResponse" label="Demand response">
        {cfg.enabled && (
          <SectionTab id="shiftable" label="Shiftable demand">
            <div className="sg-setting-row">
              <label className="sg-setting-label" htmlFor="rs-dr-frac">Shiftable power (% of peak) *</label>
              <NumberDraftInput
                id="rs-dr-frac" min={0} max={100} step={5} className="sg-num-input" scale={100} aria-required value={cfg.shiftFraction}
                onCommit={(shiftFraction) => set({ shiftFraction })}
              />
              <p className="sg-setting-hint">How much of each load's peak can be pre-consumed or deferred at once.</p>
            </div>

            <div className="sg-setting-row">
              <label className="sg-setting-label" htmlFor="rs-dr-hours">Buffer duration (hours) *</label>
              <NumberDraftInput
                id="rs-dr-hours" min={0} step={0.25} className="sg-num-input" aria-required value={cfg.maxShiftHours}
                onCommit={(maxShiftHours) => set({ maxShiftHours })}
              />
              <p className="sg-setting-hint">
                How far demand can move in time. Shiftable energy = shiftable power × duration.
              </p>
            </div>
          </SectionTab>
        )}
        <SectionTab id="elastic" label="Price-elastic demand">
          <div className="sg-setting-row">
            <label className="sg-setting-label">Price-elastic demand</label>
            <div className="sg-btn-row">
              <button className={`tb-btn sg-solver-btn${!cfg.elasticEnabled ? '' : ' tb-btn--muted'}`} onClick={() => set({ elasticEnabled: false })}>Off</button>
              <button className={`tb-btn sg-solver-btn${cfg.elasticEnabled ? '' : ' tb-btn--muted'}`} onClick={() => set({ elasticEnabled: true })}>Elastic</button>
            </div>
            <p className="sg-setting-hint">
              A slice of demand with a willingness-to-pay curve: it reduces only when the price beats its
              value (a stepped demand curve, not a single shed penalty). Uses the same load selection.
            </p>
          </div>

          {cfg.elasticEnabled && (
            <>
              <div className="sg-setting-row">
                <label className="sg-setting-label" htmlFor="rs-dr-elastic-frac">Elastic share (% of demand) *</label>
                <NumberDraftInput
                  id="rs-dr-elastic-frac" min={0} max={100} step={5} className="sg-num-input" scale={100} aria-required value={cfg.elasticFraction}
                  onCommit={(elasticFraction) => set({ elasticFraction })}
                />
                <p className="sg-setting-hint">Fraction of each load that is price-responsive.</p>
              </div>
              <div className="sg-setting-row">
                <label className="sg-setting-label" htmlFor="rs-dr-wtp">Max willingness-to-pay (/MWh) *</label>
                <NumberDraftInput
                  id="rs-dr-wtp" min={0} step={10} className="sg-num-input" aria-required value={cfg.wtpMax}
                  onCommit={(wtpMax) => set({ wtpMax })}
                />
                <p className="sg-setting-hint">Top of the demand curve; willingness-to-pay ramps down to ~0 across the elastic share.</p>
              </div>
              <div className="sg-setting-row">
                <label className="sg-setting-label" htmlFor="rs-dr-tiers">Steps of the demand curve</label>
                <NumberDraftInput
                  id="rs-dr-tiers" min={1} step={1} integer className="sg-num-input" value={cfg.elasticTiers ?? unset.elasticTiers} whenEmpty={unset.elasticTiers}
                  onCommit={(elasticTiers) => set({ elasticTiers })}
                />
                <p className="sg-setting-hint">The elastic share is cut into this many equal blocks, each with one price. More steps follow the curve closer.</p>
              </div>
            </>
          )}
        </SectionTab>
        {(cfg.enabled || cfg.elasticEnabled) && loadNames.length > 0 && (
          <SectionTab id="loads" label="Loads">
            <div className="sg-setting-row">
              <label className="sg-setting-label">Demand-response loads</label>
              <SearchableMultiSelect
                values={cfg.loads}
                options={loadNames}
                placeholder="All loads"
                onChange={(vals) => set({ loads: vals })}
              />
              <p className="sg-setting-hint">
                {cfg.loads.length === 0
                  ? `Applies to all ${loadNames.length} load(s). Pick a subset to restrict.`
                  : `${cfg.loads.length} of ${loadNames.length} load(s) selected.`}
              </p>
            </div>
          </SectionTab>
        )}
        {props.onSessionSync && props.onSessionReload && (
          <SectionTab id="rows" label="Workbook rows">
            <DemandResponseApply config={cfg} onSessionSync={props.onSessionSync} onSessionReload={props.onSessionReload} />
          </SectionTab>
        )}
        {props.onSessionSync && props.onSessionReload && (
          <SectionTab id="resources" label="Flexible resources">
            <FlexDemand onSessionSync={props.onSessionSync} onSessionReload={props.onSessionReload} />
          </SectionTab>
        )}
      </SectionTabs>
    </section>
  );
}
