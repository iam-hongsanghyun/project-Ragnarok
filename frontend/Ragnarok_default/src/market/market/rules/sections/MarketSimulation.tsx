/**
 * Market-simulation section (B2) — rule-based merit-order market clearing
 * instead of an optimisation.
 *
 * Generators bid their marginal cost, each snapshot clears a single-zone merit
 * order, storage follows a price-threshold arbitrage rule. Answers "what
 * happens under these RULES" (e.g. uniform vs pay-as-bid settlement) rather
 * than "what is optimal". Mutually exclusive with the optimise-only modes,
 * like the power-flow study.
 */
import React from 'react';
import {
  MarketSimConfig,
  PathwayConfig,
  PowerFlowConfig,
  ReserveConfig,
  RollingHorizonConfig,
  SamplingConfig,
  SecurityConstrainedConfig,
  StochasticConfig,
  StrategicBiddingConfig,
  WorkbookModel,
} from 'app/types';
import { defaultAuctionConfig } from 'market/market/rules/logic/settings';
import { AuctionSettings, storageHoldsReserve } from 'market/market/rules/sections/Auction';
import { NumberDraftInput } from 'app/components/NumberDraftInput';
import { SectionTab, SectionTabs } from 'app/components/primitives';

/** Nothing is prefilled: a run asks for the numbers its strategy needs. */
const EMPTY_STRATEGIC: StrategicBiddingConfig = {
  enabled: false, owner: '', strategy: 'markup',
  maxAdder: null, maxWithholdPct: null, steps: null, rivalOwner: '', rounds: null,
};

const OFFERS = [
  { key: 'bids', label: 'Fixed bid (per MWh)' },
  { key: 'markups', label: 'Cost plus (per MWh)' },
  { key: 'withheldMw', label: 'Withhold (MW)' },
] as const;
type OfferKey = (typeof OFFERS)[number]['key'];

/** What single generators offer instead of their cost; one row per generator and rule. */
function UnitOffers({ cfg, model, set }: { cfg: MarketSimConfig; model?: WorkbookModel; set: (patch: Partial<MarketSimConfig>) => void }) {
  const [unit, setUnit] = React.useState('');
  const [rule, setRule] = React.useState<OfferKey>('bids');
  const [value, setValue] = React.useState('');
  const names = ((model?.generators ?? []) as Array<{ name?: unknown }>).map((r) => String(r.name ?? '')).filter(Boolean);
  const ready = names.includes(unit) && value.trim() !== '' && Number.isFinite(Number(value));
  const put = (key: OfferKey, name: string, v: number | null) => set({ [key]: { ...(cfg[key] ?? {}), [name]: v } });
  return (
    <div className="sg-setting-row">
      <label className="sg-setting-label">Offers of single generators</label>
      {OFFERS.flatMap(({ key, label }) => Object.entries(cfg[key] ?? {}).map(([name, v]) => (
        <div className="sg-btn-row" style={{ gap: 8, marginBottom: 4 }} key={`${key}:${name}`}>
          <span>{name}: {label}</span>
          <NumberDraftInput
            className="sg-number-input" value={v} aria-label={`${label} of ${name}`} placeholder="none: own cost"
            onCommit={(next) => put(key, name, next)}
          />
          <button
            type="button" className="forge-adjust-remove" aria-label={`Remove ${label} of ${name}`}
            onClick={() => set({ [key]: Object.fromEntries(Object.entries(cfg[key] ?? {}).filter(([n]) => n !== name)) })}
          >×</button>
        </div>
      )))}
      <div className="sg-btn-row" style={{ gap: 8 }}>
        <input
          type="text" className="sg-text-input" list="marketsim-units" aria-label="Generator" placeholder="generator"
          value={unit} onChange={(e) => setUnit(e.target.value)}
        />
        <datalist id="marketsim-units">{names.map((n) => <option key={n} value={n} />)}</datalist>
        <select className="sg-select" aria-label="Rule" value={rule} onChange={(e) => setRule(e.target.value as OfferKey)}>
          {OFFERS.map((o) => <option key={o.key} value={o.key}>{o.label}</option>)}
        </select>
        <input
          type="number" className="sg-number-input" aria-label="Value" value={value} onChange={(e) => setValue(e.target.value)}
        />
        <button
          type="button" className="tb-btn tb-btn--muted" disabled={!ready}
          onClick={() => { put(rule, unit, Number(value)); setUnit(''); setValue(''); }}
        >+ Add offer</button>
      </div>
      <p className="sg-setting-hint">
        A generator without a row offers its cost of each hour, fuel and carbon price included. Cost plus wins over a fixed bid.
        Profit is always measured against the true cost.
      </p>
    </div>
  );
}

/** A setting that the shared type does not list yet. */
type MarketRules = MarketSimConfig & { busCarriers?: string[] };

/** The buses that are in the market, by their carrier. None ticked: every bus. */
function BusCarriers({ value, model, onChange }: { value: string[]; model?: WorkbookModel; onChange: (carriers: string[]) => void }) {
  const inModel = ((model?.buses ?? []) as Array<{ carrier?: unknown }>).map((b) => String(b.carrier ?? '').trim() || 'AC');
  const carriers = Array.from(new Set([...inModel, ...value])).sort();
  if (carriers.length < 2 && !value.length) return null;
  return (
    <div className="sg-setting-row" role="group" aria-label="Bus carriers in the market">
      <label className="sg-setting-label">Buses in the market</label>
      {carriers.map((c) => (
        <label key={c}><input type="checkbox" checked={value.includes(c)} onChange={(e) => onChange(e.target.checked ? [...value, c] : value.filter((x) => x !== c))} /> {c}</label>
      ))}
      <p className="sg-setting-hint">
        {value.length ? 'Only buses of these carriers are cleared. What is connected to another bus is left out, and the results name it.' : 'None chosen: the load and supply of every bus are cleared, whatever its carrier.'}
      </p>
    </div>
  );
}

export interface MarketSimulationSectionProps {
  model?: WorkbookModel;
  onSessionSync?: () => Promise<void>;
  onSessionReload?: () => Promise<void>;
  marketSimConfig: MarketSimConfig;
  onMarketSimConfigChange: (config: MarketSimConfig) => void;
  powerFlowConfig: PowerFlowConfig;
  rollingConfig: RollingHorizonConfig;
  stochasticConfig: StochasticConfig;
  pathwayConfig: PathwayConfig;
  samplingConfig: SamplingConfig;
  securityConstrainedConfig: SecurityConstrainedConfig;
  reserveConfig?: ReserveConfig;
}

export function MarketSimulationSection(props: MarketSimulationSectionProps) {
  const cfg = props.marketSimConfig;
  const blockReason =
    props.powerFlowConfig?.enabled ? 'power flow' :
    props.rollingConfig.enabled ? 'rolling horizon' :
    props.stochasticConfig?.enabled ? 'stochastic mode' :
    props.pathwayConfig.enabled ? 'pathway mode' :
    props.securityConstrainedConfig?.enabled ? 'security-constrained (SCLOPF)' :
    props.samplingConfig.enabled ? 'sampled snapshot blocks' : '';
  const blocked = blockReason !== '';

  const set = (patch: Partial<MarketSimConfig>) =>
    props.onMarketSimConfigChange({ ...cfg, ...patch });
  const auction = cfg.engine === 'auction';
  const strategic = cfg.strategic ?? EMPTY_STRATEGIC;
  const setStrategic = (patch: Partial<StrategicBiddingConfig>) =>
    set({ strategic: { ...strategic, ...patch } });

  const auctionPart = (part: 'clearing' | 'network' | 'settlement' | 'storage' | 'rows') => auction && (
    <AuctionSettings
      part={part} value={{ ...defaultAuctionConfig(), ...cfg.auction }} onChange={(patch) => set({ auction: { ...defaultAuctionConfig(), ...cfg.auction, ...patch } })}
      model={props.model} reserve={props.reserveConfig} onSessionSync={props.onSessionSync} onSessionReload={props.onSessionReload}
    />
  );
  const storageCleared = auction && cfg.auction?.storage === 'cleared';
  const storageProblem = auction && !storageCleared && storageHoldsReserve(props.reserveConfig)
    && 'Storage units may hold the reserve, so the storage has to be cleared in the auction.';
  // The rule is asked for only where the model has something it applies to.
  const ruleNeeded = !props.model || (props.model.storage_units ?? []).length > 0 ? 'needed' : 'not stated';

  return (
    <section className="constraints-workspace-section">
      <header className="constraints-workspace-section-header">
        <h3>Market simulation</h3>
        <p>
          Clear the market hour by hour instead of minimising the system cost.
          Generators bid their marginal cost or their own offers, and the
          results show who sets the price and what each unit earns.
        </p>
      </header>

      <div className="sg-setting-row">
        <label className="sg-setting-label">Mode</label>
        <div className="sg-btn-row">
          <button
            className={`tb-btn sg-solver-btn${!cfg.enabled ? '' : ' tb-btn--muted'}`}
            onClick={() => set({ enabled: false })}
          >
            Off (optimise)
          </button>
          <button
            className={`tb-btn sg-solver-btn${cfg.enabled ? '' : ' tb-btn--muted'}`}
            disabled={blocked}
            title={blocked ? `Disable ${blockReason} to enable the market simulation` : undefined}
            onClick={() => set({ enabled: true })}
          >
            On
          </button>
        </div>
        {blocked && (
          <p className="sg-setting-hint" style={{ color: 'var(--danger, #dc2626)' }}>
            <strong>Disable {blockReason} to enable the market simulation.</strong>
          </p>
        )}
      </div>

      {cfg.enabled && (
        <SectionTabs id="marketSimulation" label="Market simulation">
          <SectionTab id="clearing" label="Clearing">
            <div className="sg-setting-row">
              <label className="sg-setting-label">Clearing</label>
              <div className="sg-btn-row">
                <button type="button" aria-pressed={!auction} className={`tb-btn sg-solver-btn${auction ? ' tb-btn--muted' : ''}`} onClick={() => set({ engine: 'stack' })}>
                  Merit-order stack
                </button>
                <button type="button" aria-pressed={auction} className={`tb-btn sg-solver-btn${auction ? '' : ' tb-btn--muted'}`} onClick={() => set({ engine: 'auction' })}>
                  Auction
                </button>
              </div>
              <p className="sg-setting-hint">
                {auction
                  ? 'Accepts the offers with the largest total value. Blocks, zones, start-up costs, ramps and reserve can take part.'
                  : 'Fills each hour from the cheapest offer up, on one zone. Fast; no blocks, zones, unit limits or reserve.'}
              </p>
            </div>
            {auctionPart('clearing')}
            <BusCarriers value={(cfg as MarketRules).busCarriers ?? []} model={props.model} onChange={(busCarriers) => set({ busCarriers } as Partial<MarketSimConfig>)} />
          </SectionTab>
          {auction && <SectionTab id="network" label="Network">{auctionPart('network')}</SectionTab>}
          <SectionTab id="demand" label="Demand">
            <div className="sg-setting-row">
              <label className="sg-setting-label">Demand</label>
              <div className="sg-btn-row">
                <button
                  className={`tb-btn sg-solver-btn${cfg.clearingModel !== 'twoSided' ? '' : ' tb-btn--muted'}`}
                  onClick={() => set({ clearingModel: 'singleSided' })}
                >
                  Single-sided
                </button>
                <button
                  className={`tb-btn sg-solver-btn${cfg.clearingModel === 'twoSided' ? '' : ' tb-btn--muted'}`}
                  onClick={() => set({ clearingModel: 'twoSided' })}
                >
                  Two-sided auction
                </button>
              </div>
              <p className="sg-setting-hint">
                {cfg.clearingModel === 'twoSided'
                  ? 'A share of demand bids a willingness-to-pay and clears against supply — elastic demand priced above the clearing price walks away (a voluntary reduction, not unserved energy).'
                  : 'Demand is fixed and must be served; shortfalls price at the value of lost load.'}
              </p>
            </div>
            {cfg.clearingModel === 'twoSided' && (
              <div className="sg-setting-row">
                <label className="sg-setting-label">Elastic demand (share · willingness-to-pay)</label>
                <div className="sg-btn-row" style={{ gap: 8 }}>
                  <NumberDraftInput
                    className="sg-number-input" min={0} step={0.05} value={cfg.demandElasticFraction}
                    aria-label="Elastic share of the load" placeholder="needed" onCommit={(demandElasticFraction) => set({ demandElasticFraction })}
                  />
                  <NumberDraftInput
                    className="sg-number-input" step={10} value={cfg.demandWtp} aria-label="Willingness to pay" placeholder="needed"
                    onCommit={(demandWtp) => set({ demandWtp })}
                  />
                </div>
                <p className="sg-setting-hint">
                  Fraction of load that is price-sensitive and the per-MWh price above which it drops out. Steps that add up to more than 1 buy more than the load at a low price.
                </p>
              </div>
            )}
            {cfg.clearingModel === 'twoSided' && (
              <div className="sg-setting-row">
                <label className="sg-setting-label">Extra demand steps (optional)</label>
                {(cfg.demandBids ?? []).map((step, idx) => (
                  <div className="sg-btn-row" style={{ gap: 8, marginBottom: 4 }} key={idx}>
                    <NumberDraftInput
                      className="sg-number-input" min={0} step={0.05} placeholder="needed"
                      value={step.fraction} title="share of load"
                      onCommit={(fraction) => {
                        const next = [...(cfg.demandBids ?? [])];
                        next[idx] = { ...step, fraction };
                        set({ demandBids: next });
                      }}
                    />
                    <NumberDraftInput
                      className="sg-number-input" step={10} placeholder="needed"
                      value={step.wtp} title="willingness to pay (per MWh)"
                      onCommit={(wtp) => {
                        const next = [...(cfg.demandBids ?? [])];
                        next[idx] = { ...step, wtp };
                        set({ demandBids: next });
                      }}
                    />
                    <button
                      className="forge-adjust-remove"
                      onClick={() => set({ demandBids: (cfg.demandBids ?? []).filter((_, i) => i !== idx) })}
                      aria-label="Remove step"
                    >×</button>
                  </div>
                ))}
                <button
                  className="tb-btn tb-btn--muted"
                  onClick={() => set({ demandBids: [...(cfg.demandBids ?? []), { fraction: null, wtp: null }] })}
                >
                  + Add demand step
                </button>
                <p className="sg-setting-hint">
                  Build a stepped demand curve — each step is a share of load with its own willingness-to-pay,
                  served highest-WTP first.
                </p>
              </div>
            )}
          </SectionTab>
          <SectionTab id="offers" label="Offers">
            <UnitOffers cfg={cfg} model={props.model} set={set} />
          </SectionTab>
          {auction && <SectionTab id="rows" label="Auction rows">{auctionPart('rows')}</SectionTab>}
          <SectionTab id="settlement" label="Settlement">
            <div className="sg-setting-row">
              <label className="sg-setting-label">Settlement</label>
              <div className="sg-btn-row">
                <button
                  className={`tb-btn sg-solver-btn${cfg.pricing === 'uniform' ? '' : ' tb-btn--muted'}`}
                  onClick={() => set({ pricing: 'uniform' })}
                >
                  Uniform price
                </button>
                <button
                  className={`tb-btn sg-solver-btn${cfg.pricing === 'payAsBid' ? '' : ' tb-btn--muted'}`}
                  onClick={() => set({ pricing: 'payAsBid' })}
                >
                  Pay as bid
                </button>
              </div>
              <p className="sg-setting-hint">
                {cfg.pricing === 'uniform'
                  ? 'Every dispatched unit is paid the clearing price (the marginal bid).'
                  : 'Every dispatched unit is paid its own bid — inframarginal rent disappears.'}
              </p>
            </div>
            {auctionPart('settlement')}
            <div className="sg-setting-row">
              <label className="sg-setting-label">Value of lost load (per MWh)</label>
              <NumberDraftInput
                className="sg-number-input" step={100} value={cfg.voll} aria-label="Value of lost load" placeholder="not stated" onCommit={(voll) => set({ voll })}
              />
              <p className="sg-setting-hint">Price of the hours in which demand cannot be met. Blank: a run in which that happens stops and asks for it.</p>
            </div>
          </SectionTab>
          <SectionTab id="storage" label="Storage" problem={storageProblem}>
            {auctionPart('storage')}
            {!storageCleared && <div className="sg-setting-row">
              <label className="sg-setting-label">Storage rule (price quantiles)</label>
              <div className="sg-btn-row" style={{ gap: 8 }}>
                <NumberDraftInput
                  className="sg-number-input" min={0} max={1} step={0.05} value={cfg.chargeQuantile} aria-label="Charge quantile" placeholder={ruleNeeded}
                  onCommit={(chargeQuantile) => set({ chargeQuantile })}
                />
                <NumberDraftInput
                  className="sg-number-input" min={0} max={1} step={0.05} value={cfg.dischargeQuantile}
                  aria-label="Discharge quantile" placeholder={ruleNeeded} onCommit={(dischargeQuantile) => set({ dischargeQuantile })}
                />
              </div>
              <p className="sg-setting-hint">
                Charge in hours priced at/below the first quantile, discharge at/above the
                second. Storage stays idle when the spread cannot pay for round-trip losses. Both are needed when the model has storage units.
              </p>
            </div>}
          </SectionTab>
          <SectionTab id="strategic" label="Strategic bidding" problem={strategic.enabled && !strategic.owner.trim() && 'No strategic owner is stated.'}>
            <div className="sg-setting-row">
              <label className="sg-setting-label">Strategic bidding (market power)</label>
              <div className="sg-btn-row">
                <button
                  className={`tb-btn sg-solver-btn${!strategic.enabled ? '' : ' tb-btn--muted'}`}
                  onClick={() => setStrategic({ enabled: false })}
                >
                  Off
                </button>
                <button
                  className={`tb-btn sg-solver-btn${strategic.enabled ? '' : ' tb-btn--muted'}`}
                  onClick={() => setStrategic({ enabled: true })}
                >
                  On
                </button>
              </div>
              <p className="sg-setting-hint">
                Sweep one owner's strategy against the simulated market and take the
                profit-maximising level (the best response) — showing what market power is
                worth and what it costs consumers. Uses the shared owner column.
              </p>
              {auction && strategic.enabled && <p className="sg-setting-hint" role="alert">Strategic bidding works on the merit-order stack only. Switch it off to run the auction.</p>}
            </div>

            {strategic.enabled && (
              <>
                <div className="sg-setting-row">
                  <label className="sg-setting-label">Strategic owner</label>
                  <input
                    type="text" className="sg-text-input" value={strategic.owner}
                    placeholder="owner value, e.g. AlphaCo"
                    onChange={(e) => setStrategic({ owner: e.target.value })}
                  />
                </div>
                <div className="sg-setting-row">
                  <label className="sg-setting-label">Strategy</label>
                  <div className="sg-btn-row">
                    <button
                      className={`tb-btn sg-solver-btn${strategic.strategy === 'markup' ? '' : ' tb-btn--muted'}`}
                      onClick={() => setStrategic({ strategy: 'markup' })}
                    >
                      Bid markup
                    </button>
                    <button
                      className={`tb-btn sg-solver-btn${strategic.strategy === 'withhold' ? '' : ' tb-btn--muted'}`}
                      onClick={() => setStrategic({ strategy: 'withhold' })}
                    >
                      Withhold capacity
                    </button>
                  </div>
                </div>
                <div className="sg-setting-row">
                  <label className="sg-setting-label">
                    {strategic.strategy === 'markup' ? 'Max bid adder (per MWh, required)' : 'Max withheld share, 0 to 1 (required)'}
                  </label>
                  <div className="sg-btn-row" style={{ gap: 8 }}>
                    {strategic.strategy === 'markup' ? (
                      <NumberDraftInput
                        className="sg-number-input" min={0} step={10} value={strategic.maxAdder} placeholder="needed"
                        onCommit={(maxAdder) => setStrategic({ maxAdder })}
                      />
                    ) : (
                      <NumberDraftInput
                        className="sg-number-input" min={0} max={1} step={0.05} value={strategic.maxWithholdPct}
                        placeholder="needed" onCommit={(maxWithholdPct) => setStrategic({ maxWithholdPct })}
                      />
                    )}
                    <NumberDraftInput
                      className="sg-number-input" min={2} step={1} integer value={strategic.steps} aria-label="Strategy levels" whenEmpty={12}
                      onCommit={(steps) => setStrategic({ steps })}
                    />
                  </div>
                  <p className="sg-setting-hint">The highest value to try, which has no default, and the number of levels up to it.</p>
                </div>
                <div className="sg-setting-row">
                  <label className="sg-setting-label">Rival owner (optional)</label>
                  <input
                    type="text" className="sg-text-input" value={strategic.rivalOwner}
                    placeholder="empty = single strategic owner"
                    onChange={(e) => setStrategic({ rivalOwner: e.target.value })}
                  />
                  {strategic.rivalOwner && <NumberDraftInput
                    className="sg-number-input" min={1} step={1} integer value={strategic.rounds} aria-label="Rounds of best responses" whenEmpty={4}
                    onCommit={(rounds) => setStrategic({ rounds })}
                  />}
                  <p className="sg-setting-hint">
                    With a rival, both owners alternate best responses (≈ Nash equilibrium).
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
