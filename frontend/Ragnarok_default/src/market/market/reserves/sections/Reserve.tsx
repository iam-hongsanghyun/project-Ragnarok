/**
 * Operating-reserve section — spinning-reserve co-optimization.
 */
import React from 'react';
import { ReserveConfig, StochasticConfig, WorkbookModel } from 'app/types';
import { OptionalNumber } from 'app/components/OptionalNumber';
import { FlexDemandHolds, MoreRequirement, ReserveProducts, type MoreReserve } from './Products';
import { ReserveRegions } from './Regions';
import { NumberDraftInput } from 'app/components/NumberDraftInput';
import { SectionTab, SectionTabs } from 'app/components/primitives';

export interface ReserveSectionProps {
  reserveConfig: ReserveConfig;
  onReserveConfigChange: (config: ReserveConfig) => void;
  stochasticConfig: StochasticConfig;
  /** The working model, for the regions its buses have. */
  model?: WorkbookModel;
}

export function ReserveSection(props: ReserveSectionProps) {
  const cfg = props.reserveConfig;
  const set = (patch: Partial<ReserveConfig>) => props.onReserveConfigChange({ ...cfg, ...patch });

  // The run holds the reserve in rolling windows and in every investment period; scenarios it refuses.
  const blocked = props.stochasticConfig?.enabled;

  const showFraction = cfg.requirementType === 'fraction' || cfg.requirementType === 'both';
  const isFixed = cfg.requirementType === 'fixed';
  const spinning = Boolean(cfg.spinning);
  const storage = Boolean(cfg.includeStorageUnits);

  // A requirement of every region, or one for the forecast error, stands for the fixed one.
  const byRegion = Boolean(cfg.regionColumn?.trim());
  const forErrors = [cfg.windError, cfg.solarError, ...Object.values((cfg as MoreReserve).carrierErrors ?? {})].some((v) => (v ?? 0) > 0);

  return (
    <section className="constraints-workspace-section">
      <header className="constraints-workspace-section-header">
        <h3>Operating reserve</h3>
        <p>
          Co-optimizes energy and spinning reserve: units keep headroom so the
          system can cover a contingency. Surfaces a reserve price (currency/MW).
          The requirement is for the whole system or for each region.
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
            disabled={blocked}
            title={blocked ? 'Disable stochastic mode to enable operating reserve' : undefined}
            onClick={() => set({ enabled: true })}
          >
            On
          </button>
        </div>
        {blocked && (
          <p className="sg-setting-hint" style={{ color: 'var(--danger, #dc2626)' }}>
            <strong>Disable stochastic mode to enable operating reserve.</strong>
          </p>
        )}
      </div>

      {cfg.enabled && (
        <SectionTabs id="reserve" label="Operating reserve">
          <SectionTab id="requirement" label="Requirement">
            <div className="sg-setting-row">
              <label className="sg-setting-label">Requirement</label>
              <div className="sg-btn-row">
                <button
                  className={`tb-btn sg-solver-btn${cfg.requirementType === 'fraction' ? '' : ' tb-btn--muted'}`}
                  onClick={() => set({ requirementType: 'fraction' })}
                >
                  Fraction of demand
                </button>
                <button
                  className={`tb-btn sg-solver-btn${cfg.requirementType === 'largestUnit' ? '' : ' tb-btn--muted'}`}
                  onClick={() => set({ requirementType: 'largestUnit' })}
                >
                  Largest unit (N-1)
                </button>
                <button
                  className={`tb-btn sg-solver-btn${cfg.requirementType === 'both' ? '' : ' tb-btn--muted'}`}
                  onClick={() => set({ requirementType: 'both' })}
                >
                  Both
                </button>
                <button
                  className={`tb-btn sg-solver-btn${isFixed ? '' : ' tb-btn--muted'}`}
                  onClick={() => set({ requirementType: 'fixed' })}
                >
                  Fixed MW
                </button>
              </div>
              <p className="sg-setting-hint">
                {cfg.requirementType === 'largestUnit'
                  ? 'Reserve must cover the largest unit, with the capacity this run builds — the classic N-1 rule. A generator row counts as one unit.'
                  : cfg.requirementType === 'both'
                    ? 'Reserve is the demand fraction plus the largest unit, with the capacity this run builds.'
                    : isFixed
                      ? 'Reserve held is the MW below at every snapshot (a grid code figure).'
                      : 'Reserve held is a fixed share of system demand at every snapshot.'}
              </p>
            </div>

            <div className="sg-setting-row">
              <label className="sg-setting-label">{isFixed ? 'Requirement (MW)' : 'Added fixed requirement (MW)'}</label>
              <NumberDraftInput
                className="sg-number-input" min={0} step={100} value={cfg.requirementMw} placeholder={isFixed && !byRegion && !forErrors ? 'needed' : '0'}
                onCommit={(requirementMw) => set({ requirementMw })}
              />
              <p className="sg-setting-hint">
                {isFixed
                  ? 'The whole requirement. Must be above 0, unless a forecast error or a region states one.'
                  : 'Added to the requirement above at every snapshot. 0 = none.'}
              </p>
            </div>

            {showFraction && (
              <div className="sg-setting-row">
                <label className="sg-setting-label">Fraction of demand (%)</label>
                <NumberDraftInput
                  className="sg-number-input" min={0} step={1} scale={100} value={cfg.fraction} aria-label="Fraction of demand" placeholder={byRegion ? 'by region' : 'needed'}
                  onCommit={(fraction) => set({ fraction })}
                />
                <p className="sg-setting-hint">Share of demand held as spinning reserve.</p>
              </div>
            )}
            <OptionalNumber label="Wind forecast error (%)" percent value={cfg.windError} hint="Share of the available wind output, added to the requirement. Blank = none."
              onChange={(windError) => set({ windError })} />
            <OptionalNumber label="Solar forecast error (%)" percent value={cfg.solarError} onChange={(solarError) => set({ solarError })} />
            <MoreRequirement value={cfg as MoreReserve} unit={cfg.requirementType === 'largestUnit' || cfg.requirementType === 'both'} onChange={(patch) => set(patch as Partial<ReserveConfig>)} />
          </SectionTab>
          <SectionTab id="providers" label="Providers">
            <div className="sg-setting-row">
              <label className="sg-setting-label">Providers</label>
              <div className="sg-btn-row">
                <button
                  className={`tb-btn sg-solver-btn${cfg.providers === 'all' ? '' : ' tb-btn--muted'}`}
                  onClick={() => set({ providers: 'all' })}
                >
                  All units
                </button>
                <button
                  className={`tb-btn sg-solver-btn${cfg.providers === 'thermal' ? '' : ' tb-btn--muted'}`}
                  onClick={() => set({ providers: 'thermal' })}
                >
                  Thermal only
                </button>
              </div>
              <p className="sg-setting-hint">
                {cfg.providers === 'thermal'
                  ? 'Generators whose carrier name is that of a variable renewable hold no reserve. For another choice use the provider selector.'
                  : 'Any generator with spare headroom can hold reserve.'}
              </p>
            </div>

            <div className="sg-setting-row">
              <label className="sg-setting-label">Provider selector</label>
              <input
                type="text"
                className="sg-number-input"
                style={{ width: '18rem' }}
                placeholder="fuel=coal|lng"
                value={cfg.providerSelector ?? ''}
                onChange={(e) => set({ providerSelector: e.target.value })}
              />
              <p className="sg-setting-hint">
                Optional. Only generators it names hold reserve: column=value|value, joined by &amp;, read on the
                generators sheet (else on the generator's bus).
              </p>
            </div>

            <div className="sg-setting-row">
              <label className="sg-setting-label">Spinning rule</label>
              <div className="sg-btn-row">
                <button
                  className={`tb-btn sg-solver-btn${!spinning ? '' : ' tb-btn--muted'}`}
                  onClick={() => set({ spinning: false })}
                >
                  Off
                </button>
                <button
                  className={`tb-btn sg-solver-btn${spinning ? '' : ' tb-btn--muted'}`}
                  onClick={() => set({ spinning: true })}
                >
                  On
                </button>
              </div>
              <p className="sg-setting-hint">
                {spinning
                  ? 'Only a generating unit holds reserve: at most (1 − m) / m times its output, where m is the minimum stable load. A committable unit uses its on/off status instead.'
                  : 'Off: an idle unit can hold its whole rating as reserve.'}
              </p>
            </div>

            {spinning && (
              <div className="sg-setting-row">
                <label className="sg-setting-label">Minimum stable load (%)</label>
                <NumberDraftInput
                  className="sg-number-input" min={0} max={100} step="any" scale={100} value={cfg.minStableLoad} placeholder="needed"
                  onCommit={(minStableLoad) => set({ minStableLoad })}
                />
                <p className="sg-setting-hint">
                  Share of a unit's available output below which it cannot run. The generators column
                  reserve_min_load_pu overrides it per unit; reserve_max_pu caps what one unit holds.
                </p>
              </div>
            )}

            <div className="sg-setting-row">
              <label className="sg-setting-label">Storage units</label>
              <div className="sg-btn-row">
                <button
                  className={`tb-btn sg-solver-btn${!storage ? '' : ' tb-btn--muted'}`}
                  onClick={() => set({ includeStorageUnits: false })}
                >
                  Excluded
                </button>
                <button
                  className={`tb-btn sg-solver-btn${storage ? '' : ' tb-btn--muted'}`}
                  onClick={() => set({ includeStorageUnits: true })}
                >
                  Hold reserve
                </button>
              </div>
              <p className="sg-setting-hint">
                {storage
                  ? 'Storage units hold reserve from standstill, within their discharge headroom and stored energy, also those whose size the run chooses.'
                  : 'No storage unit holds reserve.'}
              </p>
            </div>

            <FlexDemandHolds label="Flexible demand resources" value={cfg} onChange={set} />

            {(storage || cfg.includeFlexDemand) && (
              <div className="sg-setting-row">
                <label className="sg-setting-label">Reserve duration (h)</label>
                <NumberDraftInput
                  className="sg-number-input" min={0} step="any" value={cfg.reserveDurationHours} aria-label="Reserve duration" placeholder="needed"
                  onCommit={(reserveDurationHours) => set({ reserveDurationHours })}
                />
                <p className="sg-setting-hint">Hours a storage unit must be able to sustain the reserve it holds.</p>
              </div>
            )}
            <OptionalNumber label="Response time (min)" value={cfg.responseMinutes} placeholder="no ramp limit"
              hint="A generator holds at most what it ramps in this time. Blank = no ramp limit on the reserve." onChange={(responseMinutes) => set({ responseMinutes })} />
          </SectionTab>
          <SectionTab id="price" label="Price">
            <div className="sg-setting-row">
              <label className="sg-setting-label" htmlFor="reserve-shortfall-price">Shortfall price (per MW and hour)</label>
              <NumberDraftInput
                id="reserve-shortfall-price" className="sg-number-input" min={0} step={100} placeholder="must hold"
                value={cfg.shortfallPrice} onCommit={(shortfallPrice) => set({ shortfallPrice })}
              />
              <p className="sg-setting-hint">
                {cfg.shortfallPrice == null
                  ? 'Blank: the reserve must be held in every snapshot. A run that cannot hold it has no solution, also with load shedding on.'
                  : 'Reserve may be missing at this price, and the results show when and how much. Above 0. Below the cost of load shedding, reserve is given up before load is shed.'}
              </p>
            </div>

            <div className="sg-setting-row">
              <label className="sg-setting-label">Reserve cost (per MW and hour)</label>
              <NumberDraftInput
                className="sg-number-input" min={0} step={1} value={cfg.reserveCost} placeholder="none"
                onCommit={(reserveCost) => set({ reserveCost })}
              />
              <p className="sg-setting-hint">Added to the objective per MW of reserve held for one hour. Blank = none.</p>
            </div>
          </SectionTab>
          <SectionTab id="regions" label="Regions">
            <ReserveRegions value={cfg} buses={props.model?.buses} onChange={set} />
          </SectionTab>
          <SectionTab id="products" label="More products">
            <ReserveProducts config={cfg} buses={props.model?.buses} onChange={set} />
          </SectionTab>
        </SectionTabs>
      )}
    </section>
  );
}
