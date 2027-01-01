/**
 * PPA contract section (PP1) — value a fixed-price PPA against the run.
 *
 * Attach a strike price to an owner's generation (or a flat MW block) and settle
 * it against the run's spot price as a Contract-for-Difference. Pure read on the
 * solved network's LMP — no re-solve, so it composes with any run mode.
 */
import React from 'react';
import { PpaConfig } from 'app/types';
import { NumberDraftInput } from 'app/components/NumberDraftInput';
import { SectionTab, SectionTabs } from 'app/components/primitives';

/** What a field that is left empty stands for. */

export interface PpaSectionProps {
  ppaConfig: PpaConfig;
  onPpaConfigChange: (config: PpaConfig) => void;
  merchantOwners: string[];
  ownerColumn: string;
}

export function PpaSection(props: PpaSectionProps) {
  const cfg = props.ppaConfig;
  const owners = props.merchantOwners;
  // The factors are kept as text while they are typed; 24 numbers make a shape, an empty field none.
  const [shapeText, setShapeText] = React.useState((cfg.shape ?? []).join(' '));
  const typed = shapeText.split(/[\s,;]+/).filter(Boolean).map(Number);
  const shapeOk = typed.length === 0 || (typed.length === 24 && typed.every(Number.isFinite));
  const structure = cfg.structure ?? 'cfd';
  const settlement = cfg.settlement ?? 'default';
  const set = (patch: Partial<PpaConfig>) => props.onPpaConfigChange({ ...cfg, ...patch });

  const volumeProblem = cfg.volumeType === 'generation'
    ? !cfg.owner.trim() && 'No owner is chosen.'
    : !shapeOk && 'The shape is not complete, so it is not applied.';
  const priceProblem = (structure === 'cap' || structure === 'collar') && cfg.capPrice == null && 'This contract needs a cap price.';
  const settlementProblem = settlement === 'bus' && !cfg.settlementBus?.trim() && 'No settlement bus is stated.';

  return (
    <section className="constraints-workspace-section">
      <header className="constraints-workspace-section-header">
        <h3>PPA contract</h3>
        <p>
          Value a fixed-price power purchase agreement against the run's spot
          price (LMP). The physical energy still clears at spot; the PPA is a
          Contract-for-Difference on top, settling <code>(strike − spot) × volume</code>{' '}
          to the seller. The seller gains when the strike beats spot (a price
          floor); the buyer gains when spot beats the strike (a price cap).
        </p>
      </header>

      <div className="sg-setting-row">
        <label className="sg-setting-label">Mode</label>
        <div className="sg-btn-row">
          <button className={`tb-btn sg-solver-btn${!cfg.enabled ? '' : ' tb-btn--muted'}`} onClick={() => set({ enabled: false })}>Off</button>
          <button className={`tb-btn sg-solver-btn${cfg.enabled ? '' : ' tb-btn--muted'}`} onClick={() => set({ enabled: true })}>Value PPA</button>
        </div>
        <p className="sg-setting-hint">A read on the solved network's prices — composes with any run mode.</p>
      </div>

      {cfg.enabled && (
        <SectionTabs id="ppa" label="PPA contract">
          <SectionTab id="volume" label="Volume" problem={volumeProblem}>
            <div className="sg-setting-row">
              <label className="sg-setting-label">Volume</label>
              <div className="sg-btn-row">
                <button
                  className={`tb-btn sg-solver-btn${cfg.volumeType === 'generation' ? '' : ' tb-btn--muted'}`}
                  onClick={() => set({ volumeType: 'generation' })}
                >
                  Owner generation
                </button>
                <button
                  className={`tb-btn sg-solver-btn${cfg.volumeType === 'flat' ? '' : ' tb-btn--muted'}`}
                  onClick={() => set({ volumeType: 'flat' })}
                >
                  Flat block
                </button>
              </div>
              <p className="sg-setting-hint">
                {cfg.volumeType === 'generation'
                  ? "The owner's hourly output, each unit priced at its own bus LMP (a generation PPA)."
                  : 'A constant MW block priced at the mean nodal price (a baseload block PPA).'}
              </p>
            </div>

            {cfg.volumeType === 'generation' ? (
              <div className="sg-setting-row">
                <label className="sg-setting-label" htmlFor="rs-ppa-owner">Owner</label>
                {owners.length > 0 ? (
                  <select id="rs-ppa-owner" className="sg-num-input" value={cfg.owner} onChange={(e) => set({ owner: e.target.value })}>
                    <option value="">Select an owner…</option>
                    {owners.map((o) => <option key={o} value={o}>{o}</option>)}
                  </select>
                ) : (
                  <input id="rs-ppa-owner" type="text" className="sg-num-input" placeholder="Owner tag" value={cfg.owner} onChange={(e) => set({ owner: e.target.value })} />
                )}
                <p className="sg-setting-hint">
                  {owners.length > 0
                    ? `${owners.length} distinct value${owners.length === 1 ? '' : 's'} in “${props.ownerColumn || 'owner'}” (set in Company settings).`
                    : `No values found in “${props.ownerColumn || 'owner'}” — set the owner column in Company settings and tag assets in the Model grid.`}
                </p>
                <label className="sg-setting-hint">
                  <input type="checkbox" checked={!!cfg.includeStorage} onChange={(e) => set({ includeStorage: e.target.checked || undefined })} /> Count the owner's storage units too
                </label>
              </div>
            ) : (
              <div className="sg-setting-row">
                <label className="sg-setting-label" htmlFor="rs-ppa-mw">Block size (MW)</label>
                <NumberDraftInput
                  id="rs-ppa-mw" step={1} className="sg-num-input" value={cfg.flatMW} placeholder="needed"
                  onCommit={(flatMW) => set({ flatMW })}
                />
                <p className="sg-setting-hint">The block of every hour. Below 0 the owner is the buyer.</p>
                <label className="sg-setting-label" htmlFor="rs-ppa-shape">Shape by hour of the day (24 factors, blank = the same all day)</label>
                <input
                  id="rs-ppa-shape" type="text" className="sg-text-input" value={shapeText} placeholder="0 0 0 0 0 0 0 0 1 1 1 1 1 1 1 1 1 1 1 1 0 0 0 0"
                  onChange={(e) => {
                    setShapeText(e.target.value);
                    const v = e.target.value.split(/[\s,;]+/).filter(Boolean).map(Number);
                    if (v.length === 0) set({ shape: undefined });
                    else if (v.length === 24 && v.every(Number.isFinite)) set({ shape: v });
                  }}
                />
                {!shapeOk && <p className="sg-setting-hint">{typed.length} of 24 numbers: not applied yet, the last complete shape stays.</p>}
                <label className="sg-setting-hint">
                  <input type="checkbox" checked={!!cfg.shapeWeekdaysOnly} onChange={(e) => set({ shapeWeekdaysOnly: e.target.checked || undefined })} /> Monday to Friday only
                </label>
              </div>
            )}
          </SectionTab>
          <SectionTab id="price" label="Price" problem={priceProblem}>
            <div className="sg-setting-row">
              <label className="sg-setting-label" htmlFor="rs-ppa-strike">Strike price (/MWh)</label>
              <NumberDraftInput
                id="rs-ppa-strike" step={1} className="sg-num-input" value={cfg.strikePrice} placeholder={structure === 'cap' ? undefined : 'needed'}
                onCommit={(strikePrice) => set({ strikePrice })}
              />
              <p className="sg-setting-hint">The contract price. Compared against the volume-weighted average spot price.</p>
            </div>

            <div className="sg-setting-row">
              <label className="sg-setting-label" htmlFor="rs-ppa-structure">What the contract pays</label>
              <select id="rs-ppa-structure" className="sg-num-input" value={structure} onChange={(e) => set({ structure: e.target.value as PpaConfig['structure'] })}>
                <option value="cfd">Strike less price, both ways (CfD)</option>
                <option value="floor">Floor: only when the price is below the strike</option>
                <option value="cap">Cap: the seller pays what the price is above the cap</option>
                <option value="collar">Collar: floor at the strike and cap</option>
              </select>
              {(structure === 'cap' || structure === 'collar') && (
                <>
                  <label className="sg-setting-label" htmlFor="rs-ppa-cap">Cap price (/MWh)</label>
                  <NumberDraftInput id="rs-ppa-cap" step={1} className="sg-num-input" value={cfg.capPrice} onCommit={(capPrice) => set({ capPrice })} />
                  {cfg.capPrice == null && <p className="sg-setting-hint">Needed: a run with this contract is refused without it.</p>}
                </>
              )}
            </div>
          </SectionTab>
          <SectionTab id="settlement" label="Settlement" problem={settlementProblem}>
            <div className="sg-setting-row">
              <label className="sg-setting-label" htmlFor="rs-ppa-settlement">Settlement price</label>
              <select id="rs-ppa-settlement" className="sg-num-input" value={settlement} onChange={(e) => set({ settlement: e.target.value as PpaConfig['settlement'] })}>
                <option value="default">{cfg.volumeType === 'generation' ? 'Own bus of each unit' : 'Mean of all buses'}</option>
                <option value="system">System price (electricity, load-weighted)</option>
                <option value="bus">A bus</option>
              </select>
              {settlement === 'bus' && (
                <input type="text" className="sg-text-input" placeholder="Bus name" value={cfg.settlementBus ?? ''} onChange={(e) => set({ settlementBus: e.target.value })} />
              )}
            </div>
          </SectionTab>
          <SectionTab id="comparison" label="Comparison">
            <div className="sg-setting-row">
              <label className="sg-setting-label" htmlFor="rs-ppa-peak">Peak block of the comparison (% of the hours)</label>
              <NumberDraftInput
                id="rs-ppa-peak" step={5} scale={100} className="sg-num-input" value={cfg.peakShare} placeholder="no peak block"
                onCommit={(peakShare) => set({ peakShare })}
              />
              <p className="sg-setting-hint">The comparison of shapes values the block in the hours of the highest price. Empty: the comparison has no peak block.</p>
            </div>
          </SectionTab>
        </SectionTabs>
      )}
    </section>
  );
}
