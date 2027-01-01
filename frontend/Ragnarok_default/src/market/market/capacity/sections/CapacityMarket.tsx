/** Capacity market: a requirement that all credited capacity meets and its price, or a stated payment per credited MW. */
import React from 'react';
import { CapacityMarketConfig, WorkbookModel } from 'app/types';
import { OptionalNumber } from 'market/market/reserves/sections/Products';
import { Choice } from 'app/retirement/sections/Retirement';
import { defaultCapacityMarketConfig } from 'run/scenarios/logic/scenarios';
import { SectionTab, SectionTabs } from 'app/components/primitives';

export interface CapacityMarketSectionProps {
  capacityMarketConfig: CapacityMarketConfig;
  onCapacityMarketConfigChange: (config: CapacityMarketConfig) => void;
  model: WorkbookModel;
}

export function CapacityMarketSection({ capacityMarketConfig, onCapacityMarketConfigChange, model }: CapacityMarketSectionProps) {
  const cfg = { ...defaultCapacityMarketConfig(), ...capacityMarketConfig };
  const set = (patch: Partial<CapacityMarketConfig>) => onCapacityMarketConfigChange({ ...cfg, ...patch });
  const clearing = cfg.mode === 'clearing';
  const target = clearing && cfg.requirement === 'target';
  const carriers = Array.from(new Set((model.carriers ?? []).map((r) => String(r.name ?? '').trim()).filter(Boolean)));
  const credit = (i: number, patch: Partial<CapacityMarketConfig['credits'][number]>) => set({ credits: cfg.credits.map((r, k) => (k === i ? { ...r, ...patch } : r)) });
  const unstated = carriers.filter((c) => !cfg.credits.some((r) => r.carrier === c));

  return (
    <section className="constraints-workspace-section">
      <header className="constraints-workspace-section-header">
        <h3>Capacity market</h3>
        <p>
          Units earn money for capacity that is there when it is needed. That income decides together with energy which old units stay and which new ones are built, so it works in a
          run that chooses capacity: new units, or <strong>Economic retirement</strong>.
        </p>
      </header>
      <Choice label="Mode" value={cfg.enabled ? 'on' : 'off'} options={[['off', 'Off'], ['on', 'On']]} onChange={(v) => set({ enabled: v === 'on' })} />
      {cfg.enabled && (
        <>
          <Choice label="Kind" value={cfg.mode} options={[['clearing', 'Requirement with a price'], ['fixed', 'Fixed payment']]} onChange={(mode) => set({ mode })} />
          <p className="sg-setting-hint">
            {clearing
              ? 'The credited capacity of all units, old and new, must meet the requirement. The price is what one more MW of it would cost.'
              : 'Every credited MW is paid the same amount, whatever is built. A payment moves money from consumers to units: it is no cost of the system and is shown apart from it.'}
          </p>
          <SectionTabs id="capacityMarket" label="Capacity market">
            <SectionTab id="amount" label={clearing ? 'Requirement' : 'Payment'}>
              {clearing && (
                <>
                  <Choice label="Requirement" value={cfg.requirement} options={[['peak', 'Highest load + margin'], ['mw', 'MW'], ['target', 'Reliability target of the chain']]}
                    onChange={(requirement) => set({ requirement })} />
                  {cfg.requirement === 'peak' && <OptionalNumber label="Margin over the highest load (%)" value={cfg.marginPct} placeholder="needed" onChange={(marginPct) => set({ marginPct })} />}
                  {cfg.requirement === 'mw' && <OptionalNumber label="Credited capacity (MW)" value={cfg.requirementMw} placeholder="needed" onChange={(requirementMw) => set({ requirementMw })} />}
                  {target
                    ? <p className="sg-setting-hint">Needs a chain with a reliability target (Chain, adequacy loop on). PASA then sets the requirement and the credit of every unit, so none is stated here.</p>
                    : <OptionalNumber label="Price of missing capacity (per MW and year)" value={cfg.shortfallPrice} placeholder="none may be missing"
                        hint="The highest price capacity can have. Blank: the requirement must be met." onChange={(shortfallPrice) => set({ shortfallPrice })} />}
                </>
              )}
              {!clearing && <OptionalNumber label="Payment (per credited MW and year)" value={cfg.payment} placeholder="needed" onChange={(payment) => set({ payment })} />}
            </SectionTab>
            {!target && (
              <SectionTab id="credit" label="Capacity credit">
                <p className="sg-setting-hint">
                  Share of its MW that counts, 0 to 100 %. The column <code>capacity_credit</code> (0 to 1) of a unit goes before its carrier. A unit without a credit takes no part and is listed in the result.
                </p>
                {cfg.credits.map((r, i) => (
                  <div className="sg-setting-row" key={i}>
                    <input type="text" className="sg-number-input" style={{ width: '10rem' }} list="capacity-market-carriers" aria-label={`Carrier, credit ${i + 1}`} value={r.carrier}
                      onChange={(e) => credit(i, { carrier: e.target.value })} />
                    <OptionalNumber label={`Credit ${i + 1} (%)`} value={r.credit} percent placeholder="needed" onChange={(value) => credit(i, { credit: value })} />
                    <button className="tb-btn tb-btn--muted" aria-label={`Remove credit ${i + 1}`} onClick={() => set({ credits: cfg.credits.filter((_, k) => k !== i) })}>Remove</button>
                  </div>
                ))}
                <datalist id="capacity-market-carriers">{carriers.map((c) => <option key={c} value={c} />)}</datalist>
                <button className="tb-btn" onClick={() => set({ credits: [...cfg.credits, { carrier: unstated[0] ?? '', credit: null }] })}>Add carrier</button>
              </SectionTab>
            )}
          </SectionTabs>
        </>
      )}
    </section>
  );
}
