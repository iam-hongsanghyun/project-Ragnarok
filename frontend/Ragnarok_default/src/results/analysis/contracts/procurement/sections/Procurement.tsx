/**
 * Hedging mix (PP2; formerly "Procurement strategy") — a use-case tool, not a config panel.
 *
 * Goal → instruments → risk budget → answer, computed live against a price
 * series (your last run's cleared prices, or a series you enter).
 * The question it answers: "How do I cover my load at the least expected cost
 * without my worst-case bill blowing past a budget?" — solved as a
 * CVaR-constrained mix of spot + PPA + forward + retail, with the full
 * cost-vs-risk efficient frontier.
 *
 * Distinct from the Settings sections around it: it does not gate the next
 * solve — it calls the procurement optimizer directly and shows the answer now.
 */
import { usePersistedState } from 'app/hooks/usePersistedState';
import React from 'react';
import { ValuePoint } from 'app/types';
import { hourly } from 'results/analysis/contracts/procurement/hourly';
import {
  OtherInstrument,
  ProcurementResult,
  optimizeProcurement,
} from 'results/analysis/contracts/procurement/api';
import { NumberDraftInput } from 'app/components/NumberDraftInput';

/** What the form starts with, and what a field that is left empty stands for. */
const START = {
  growthPct: 0, stressMultiplier: 1, stressAdder: 0,
  alpha: 0.95, bootstrap: 200, blockHours: 24, seed: 7, frontierPoints: 8,
};
const NO_INSTRUMENTS: InstrumentState = {
  ppa: { enabled: false, strike: null, maxMw: null }, forward: { enabled: false, price: null, maxMw: null }, retail: { enabled: false, price: null },
};

export interface ProcurementSectionProps {
  /** The last run's cleared system price series, if a run has completed. */
  priceSeries: ValuePoint[] | null;
  /** The last run's total dispatch (≈ load) per snapshot, for a load-shaped profile. */
  loadShape?: number[] | null;
  /** Hours that each snapshot of the last run stands for. */
  snapshotHours?: number[] | null;
  currency: string;
}

interface InstrumentState {
  ppa: { enabled: boolean; strike: number | null; maxMw: number | null };
  forward: { enabled: boolean; price: number | null; maxMw: number | null };
  retail: { enabled: boolean; price: number | null };
}

type OtherField = 'strike' | 'premium' | 'minMw' | 'maxMw' | 'fromHour' | 'toHour';
type OtherState = Pick<OtherInstrument, 'name' | 'kind'> & Record<OtherField, number | null>;
const OTHER_FIELDS: [OtherField, string][] = [
  ['strike', 'Price or strike (/MWh)'], ['premium', 'Premium (/MWh)'], ['minMw', 'Least MW'], ['maxMw', 'Most MW'], ['fromHour', 'From hour'], ['toHour', 'To hour'],
];

/** 24 factors: 1 from hour `from` up to `to`, over midnight where `to` is the smaller one. */
function hoursOfDay(from: number, to: number): number[] {
  return Array.from({ length: 24 }, (_, h) => ((from <= to ? h >= from && h < to : h >= from || h < to) ? 1 : 0));
}

const LABELS: Record<string, string> = {
  ppa: 'Fixed-price PPA',
  forward: 'Forward block',
  retail: 'Retail tariff',
};

/** The numbers of a text, separated by spaces, commas, semicolons or lines; null where a part is no number. */
export function typedPrices(text: string): number[] | null {
  const parts = text.split(/[\s,;]+/).filter(Boolean).map(Number);
  return parts.every(Number.isFinite) ? parts : null;
}

export function ProcurementSection(props: ProcurementSectionProps) {
  const c = props.currency;
  // Whole hours become an hourly series; other steps stay as they are and go out with the hours each one stands for.
  // An hour without a price is not left out, as that would shift the hours of the day: the run is refused with its name.
  const { runPrices, runHours, runLoad, gaps } = React.useMemo(() => {
    const [hours, load] = [props.snapshotHours ?? [], props.loadShape ?? []];
    const values = (props.priceSeries ?? []).map((p) => p.value);
    const missing = (props.priceSeries ?? []).filter((p) => !Number.isFinite(p.value)).map((p, i) => p.timestamp || p.label || `gap ${i + 1}`);
    const whole = hourly(values, hours);
    if (whole) return { runPrices: whole, runHours: undefined, runLoad: hourly(load, hours) ?? [], gaps: missing };
    return { runPrices: values, runHours: values.map((_, i) => hours[i] ?? 1), runLoad: load, gaps: missing };
  }, [props.priceSeries, props.loadShape, props.snapshotHours]);
  const haveRun = runPrices.length >= 2;

  const [storedSource, setSource] = usePersistedState<'run' | 'own'>('ui:procurement:source', 'run');
  const source: 'run' | 'own' = storedSource === 'run' ? 'run' : 'own';
  const [ownText, setOwnText] = usePersistedState('ui:procurement:own-prices', '');
  const ownPrices = React.useMemo(() => typedPrices(ownText), [ownText]);
  const [loadMw, setLoadMw] = usePersistedState<number | null>('ui:procurement:load-mw', null);
  const [growthPctField, setGrowthPct] = usePersistedState<number | null>('ui:procurement:growth-pct', null);
  const [loadShaped, setLoadShaped] = usePersistedState('ui:procurement:load-shaped', false);

  // Normalised run load shape (mean 1), aligned to the price series length.
  const loadShape = React.useMemo(() => {
    const raw = runLoad;
    if (raw.length < 2 || !raw.every((v) => Number.isFinite(v))) return null;
    const mean = raw.reduce((a, b) => a + b, 0) / raw.length;
    return mean > 0 ? raw.map((v) => v / mean) : null;
  }, [runLoad]);
  const canShape = source === 'run' && !!loadShape;

  const [inst, setInst] = usePersistedState<InstrumentState>('ui:procurement:inst', NO_INSTRUMENTS);
  const growthPct = growthPctField ?? START.growthPct;
  const [alpha, setAlpha] = usePersistedState<number>('ui:procurement:alpha', START.alpha);
  const [budgetFrac, setBudgetFrac] = usePersistedState('ui:procurement:budget-frac', 1); // 0 = min risk, 1 = min cost
  const [stress2x, setStress2x] = usePersistedState('ui:procurement:stress2x', false);

  const [others, setOthers] = usePersistedState<OtherState[]>('ui:procurement:others', []);
  const [bootstrap, setBootstrap] = usePersistedState<number | null>('ui:procurement:bootstrap', null);
  const [blockHours, setBlockHours] = usePersistedState<number | null>('ui:procurement:block-hours', null);
  const [seed, setSeed] = usePersistedState<number | null>('ui:procurement:seed', null);
  const [frontierPoints, setFrontierPoints] = usePersistedState<number | null>('ui:procurement:frontier-points', null);
  const [stressMultiplier, setStressMultiplier] = usePersistedState<number | null>('ui:procurement:stress-multiplier', null);
  const [stressAdder, setStressAdder] = usePersistedState<number | null>('ui:procurement:stress-adder', null);
  const setOther = (i: number, patch: Partial<OtherState>) => setOthers((s) => s.map((o, k) => (k === i ? { ...o, ...patch } : o)));

  const [result, setResult] = React.useState<ProcurementResult | null>(null);
  const [busy, setBusy] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);

  const prices = source === 'run' ? runPrices : ownPrices ?? [];
  const avgPrice = prices.length ? prices.reduce((a, b) => a + b, 0) / prices.length : 0;
  const anyInstrument = inst.ppa.enabled || inst.forward.enabled || inst.retail.enabled || others.length > 0;
  /** What the calculation needs and nobody entered. */
  const lacking = [
    source === 'run' && gaps.length > 0 && `price of the run at ${gaps.join(', ')} (leaving these hours out would shift the hours of the day)`,
    prices.length < 2 && 'prices',
    loadMw == null && 'load to cover',
    inst.ppa.enabled && inst.ppa.strike == null && 'strike price of the PPA',
    inst.ppa.enabled && inst.ppa.maxMw == null && 'largest MW of the PPA',
    inst.forward.enabled && inst.forward.price == null && 'price of the forward',
    inst.forward.enabled && inst.forward.maxMw == null && 'largest MW of the forward',
    inst.retail.enabled && inst.retail.price == null && 'price of the retail tariff',
    ...others.flatMap((o, i) => [
      o.strike == null && `strike price of ${o.name || `${o.kind} ${i + 1}`}`,
      o.kind !== 'swap' && o.premium == null && `premium of ${o.name || `${o.kind} ${i + 1}`}`,
      o.maxMw == null && `most MW of ${o.name || `${o.kind} ${i + 1}`}`,
    ]),
  ].filter((v): v is string => typeof v === 'string');
  const stress = { multiplier: stressMultiplier ?? START.stressMultiplier, adder: stressAdder ?? START.stressAdder };
  const stressLabel = `Price ×${stress.multiplier}${stress.adder ? ` ${stress.adder > 0 ? '+' : '−'} ${Math.abs(stress.adder)}` : ''} stress`;

  // Effective load: flat volume (optionally shaped by the run's load profile),
  // scaled by the demand-growth factor.
  const effectiveLoad = React.useMemo((): number | number[] | null => {
    if (loadMw == null) return null;
    const g = 1 + growthPct / 100;
    if (loadShaped && canShape && loadShape) {
      return loadShape.slice(0, prices.length).map((s) => loadMw * s * g);
    }
    return loadMw * g;
  }, [loadShaped, canShape, loadShape, prices.length, loadMw, growthPct]);

  const runOptimize = React.useCallback(async (cvarBudget: number | null) => {
    if (effectiveLoad === null || lacking.length > 0 || !anyInstrument) return;
    setBusy(true);
    setError(null);
    try {
      const res = await optimizeProcurement({
        prices,
        hours: source === 'run' ? runHours : undefined,
        loadMw: effectiveLoad,
        ppa: inst.ppa,
        forward: inst.forward,
        retail: inst.retail,
        alpha,
        cvarBudget,
        others: others.map((o) => ({
          name: o.name, kind: o.kind, strike: o.strike, premium: o.premium, minMw: o.minMw ?? 0, maxMw: o.maxMw,
          profile: o.fromHour == null && o.toHour == null ? undefined : hoursOfDay(o.fromHour ?? 0, o.toHour ?? 24),
        })),
        bootstrap: bootstrap ?? START.bootstrap,
        blockHours: blockHours ?? START.blockHours,
        seed: seed ?? START.seed,
        frontierPoints: frontierPoints ?? START.frontierPoints,
        stress: stress2x ? [{ label: stressLabel, ...stress }] : [],
      });
      setResult(res);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      setResult(null);
    } finally {
      setBusy(false);
    }
  // eslint-disable-next-line react-hooks/exhaustive-deps -- stress and its label follow from the two numbers, `lacking` from the inputs
  }, [prices, source, runHours, effectiveLoad, inst, others, alpha, bootstrap, blockHours, seed, frontierPoints, stress2x, stressMultiplier, stressAdder, anyInstrument]);

  // Translate the frontier slider (0..1) into an absolute CVaR budget once a
  // frontier exists; 1.0 means "no budget" (pure min expected cost).
  const budgetFromFrac = (res: ProcurementResult, frac: number): number | null => {
    if (frac >= 0.999) return null;
    const { minCvar, maxCvar } = res.riskRange;
    return minCvar + frac * (maxCvar - minCvar);
  };

  const onSliderCommit = (frac: number) => {
    setBudgetFrac(frac);
    if (result) runOptimize(budgetFromFrac(result, frac));
  };

  const optimal = result?.optimal ?? null;
  const savingsPct =
    result && optimal && result.baseline.expectedCost > 0
      ? (1 - optimal.expectedCost / result.baseline.expectedCost) * 100
      : 0;

  return (
    <section className="constraints-workspace-section">
      <header className="constraints-workspace-section-header">
        <h3>Hedging mix</h3>
        <p>
          Cover your load at the least expected cost <em>without</em> letting the
          worst-case bill run past a risk budget. Pick the instruments you can
          actually sign, set how much tail risk you'll tolerate, and read off the
          optimal mix and the whole cost-vs-risk frontier. This answers the
          question directly — it does not change your next solve. It uses one price
          series only. For a site with its own equipment, offers and tariff, use
          Market → Procurement.
        </p>
      </header>

      {/* ── Price source ─────────────────────────────────────────────── */}
      <div className="sg-setting-row">
        <label className="sg-setting-label">Price basis</label>
        <div className="sg-btn-row">
          <button
            className={`tb-btn sg-solver-btn${source === 'run' ? '' : ' tb-btn--muted'}`}
            disabled={!haveRun}
            title={haveRun ? undefined : 'Run a market simulation or an optimisation first'}
            onClick={() => setSource('run')}
          >
            Last run's prices
          </button>
          <button
            className={`tb-btn sg-solver-btn${source === 'own' ? '' : ' tb-btn--muted'}`}
            onClick={() => setSource('own')}
          >
            Own series
          </button>
        </div>
        {source === 'run' ? (
          <p className="sg-setting-hint">
            {haveRun
              ? `Using ${runPrices.length} ${runHours ? 'snapshots' : 'h'} of cleared prices from your last run · average ${c}${avgPrice.toFixed(1)}/MWh.`
              : 'No run yet — run a market simulation or an optimisation, or enter a price series.'}
          </p>
        ) : (
          <>
            <textarea
              className="sg-text-input" rows={4} aria-label="Own prices" value={ownText}
              placeholder="One price per hour, separated by spaces, commas or lines"
              onChange={(e) => setOwnText(e.target.value)}
            />
            <p className="sg-setting-hint">
              {ownPrices === null
                ? 'A part of the text is not a number.'
                : ownPrices.length >= 2 ? `${ownPrices.length} hours · average ${c}${avgPrice.toFixed(1)}/MWh.` : 'At least two hourly prices are needed.'}
            </p>
          </>
        )}
      </div>

      <div className="sg-setting-row">
        <label className="sg-setting-label">Load to cover (MW) · demand growth %</label>
        <div className="sg-btn-row" style={{ gap: 8 }}>
          <NumberDraftInput
            className="sg-number-input" step={10}
            value={loadMw}
            placeholder="needed"
              onCommit={setLoadMw}
          />
          <NumberDraftInput
            className="sg-number-input" step={5}
            value={growthPctField} title="scale the load up/down (sensitivity)"
            whenEmpty={START.growthPct}
              onCommit={setGrowthPct}
          />
        </div>
        <p className="sg-setting-hint">
          The volume you need to procure, scaled by demand growth; below 0 = a net seller. Growth is a sensitivity knob —
          push it up to see how the optimal mix and cost shift if demand rises.
        </p>
      </div>
      {canShape && (
        <div className="sg-setting-row">
          <label className="sg-setting-label">Load profile</label>
          <div className="sg-btn-row">
            <button
              className={`tb-btn sg-solver-btn${!loadShaped ? '' : ' tb-btn--muted'}`}
              onClick={() => setLoadShaped(false)}
            >
              Flat (baseload)
            </button>
            <button
              className={`tb-btn sg-solver-btn${loadShaped ? '' : ' tb-btn--muted'}`}
              onClick={() => setLoadShaped(true)}
            >
              Run's load shape
            </button>
          </div>
          <p className="sg-setting-hint">
            Flat treats the volume as baseload; the run's shape scales it hour-by-hour to your
            demand profile, so hedging correctly weights the peak-price/peak-load hours.
          </p>
        </div>
      )}

      {/* ── Instruments ──────────────────────────────────────────────── */}
      <div className="sg-setting-divider" />
      <div className="sg-setting-row">
        <label className="sg-setting-label">Instruments</label>
        <p className="sg-setting-hint">
          Spot is always available (the residual settles at spot). Toggle the hedges
          you can sign and set their prices. Prices below the spot average lower
          expected cost; a fixed price above it costs a premium but caps the tail.
        </p>
      </div>

      {/* PPA */}
      <div className="sg-setting-row">
        <label className="sg-setting-label">
          <button
            className={`tb-btn sg-solver-btn${inst.ppa.enabled ? '' : ' tb-btn--muted'}`}
            onClick={() => setInst((s) => ({ ...s, ppa: { ...s.ppa, enabled: !s.ppa.enabled } }))}
          >
            PPA {inst.ppa.enabled ? 'on' : 'off'}
          </button>
        </label>
        {inst.ppa.enabled && (
          <div className="sg-btn-row" style={{ gap: 8 }}>
            <NumberDraftInput className="sg-number-input" step={1}
              value={inst.ppa.strike} title="Strike price (per MWh)"
              placeholder="needed"
              onCommit={(strike) => setInst((s) => ({ ...s, ppa: { ...s.ppa, strike } }))} />
            <NumberDraftInput className="sg-number-input" min={0} step={10}
              value={inst.ppa.maxMw} title="Max contract MW"
              placeholder="needed"
              onCommit={(maxMw) => setInst((s) => ({ ...s, ppa: { ...s.ppa, maxMw } }))} />
          </div>
        )}
      </div>

      {/* Forward */}
      <div className="sg-setting-row">
        <label className="sg-setting-label">
          <button
            className={`tb-btn sg-solver-btn${inst.forward.enabled ? '' : ' tb-btn--muted'}`}
            onClick={() => setInst((s) => ({ ...s, forward: { ...s.forward, enabled: !s.forward.enabled } }))}
          >
            Forward {inst.forward.enabled ? 'on' : 'off'}
          </button>
        </label>
        {inst.forward.enabled && (
          <div className="sg-btn-row" style={{ gap: 8 }}>
            <NumberDraftInput className="sg-number-input" step={1}
              value={inst.forward.price} title="Forward price (per MWh)"
              placeholder="needed"
              onCommit={(price) => setInst((s) => ({ ...s, forward: { ...s.forward, price } }))} />
            <NumberDraftInput className="sg-number-input" min={0} step={10}
              value={inst.forward.maxMw} title="Max block MW"
              placeholder="needed"
              onCommit={(maxMw) => setInst((s) => ({ ...s, forward: { ...s.forward, maxMw } }))} />
          </div>
        )}
      </div>

      {/* Retail */}
      <div className="sg-setting-row">
        <label className="sg-setting-label">
          <button
            className={`tb-btn sg-solver-btn${inst.retail.enabled ? '' : ' tb-btn--muted'}`}
            onClick={() => setInst((s) => ({ ...s, retail: { ...s.retail, enabled: !s.retail.enabled } }))}
          >
            Retail {inst.retail.enabled ? 'on' : 'off'}
          </button>
        </label>
        {inst.retail.enabled && (
          <div className="sg-btn-row" style={{ gap: 8 }}>
            <NumberDraftInput className="sg-number-input" step={1}
              value={inst.retail.price} title="Full-requirements rate (per MWh)"
              placeholder="needed"
              onCommit={(price) => setInst((s) => ({ ...s, retail: { ...s.retail, price } }))} />
          </div>
        )}
      </div>

      {/* Any other contract */}
      <div className="sg-setting-row">
        <label className="sg-setting-label">Other contracts</label>
        {others.map((o, i) => (
          <div key={i} className="sg-btn-row" style={{ gap: 8, flexWrap: 'wrap' }}>
            <input type="text" className="sg-text-input" value={o.name} placeholder={`${o.kind} ${i + 1}`} aria-label="Name" onChange={(e) => setOther(i, { name: e.target.value })} />
            <select className="sg-num-input" value={o.kind} aria-label="Kind" onChange={(e) => setOther(i, { kind: e.target.value as OtherInstrument['kind'] })}>
              <option value="swap">Fixed price (forward)</option>
              <option value="cap">Cap</option>
              <option value="floor">Floor</option>
            </select>
            {OTHER_FIELDS.map(([key, label]) => (
              <label key={key} className="sg-setting-hint">
                {label}
                <NumberDraftInput className="sg-number-input" value={o[key]} {...(key === 'strike' || key === 'maxMw' || (key === 'premium' && o.kind !== 'swap') ? { placeholder: 'needed' } : { whenEmpty: key === 'toHour' ? 24 : 0 })} onCommit={(v) => setOther(i, { [key]: v })} />
              </label>
            ))}
            <button className="tb-btn" onClick={() => setOthers((s) => s.filter((_, k) => k !== i))}>Remove</button>
          </div>
        ))}
        <button className="tb-btn" onClick={() => setOthers((s) => [...s, { name: '', kind: 'swap', strike: null, premium: null, minMw: null, maxMw: null, fromHour: null, toHour: null }])}>Add a contract</button>
        <p className="sg-setting-hint">
          A fixed price for some hours of the day is a peak forward. A cap pays what the price is above the strike, a floor what it is
          below, for a premium on every MWh. A least MW below 0 lets the mix sell the contract.
        </p>
      </div>

      {/* ── Risk budget ──────────────────────────────────────────────── */}
      <div className="sg-setting-divider" />
      <div className="sg-setting-row">
        <label className="sg-setting-label">Tail level (CVaR α)</label>
        <div className="sg-btn-row">
          {[0.9, 0.95, 0.99].map((a) => (
            <button key={a}
              className={`tb-btn sg-solver-btn${alpha === a ? '' : ' tb-btn--muted'}`}
              onClick={() => setAlpha(a)}
            >
              {(a * 100).toFixed(0)}%
            </button>
          ))}
          <NumberDraftInput
            className="sg-number-input" scale={100} min={0} max={99.99} step={1} aria-label="Tail level in %"
            value={alpha} whenEmpty={START.alpha} onCommit={(v) => setAlpha(v ?? START.alpha)}
          />
        </div>
        <p className="sg-setting-hint">
          The risk metric is the average cost in the worst {Number(((1 - alpha) * 100).toPrecision(4))}% of price scenarios.
        </p>
      </div>
      <div className="sg-setting-row">
        <label className="sg-setting-label">Stress case</label>
        <button
          className={`tb-btn sg-solver-btn${stress2x ? '' : ' tb-btn--muted'}`}
          onClick={() => setStress2x((v) => !v)}
        >
          {stressLabel} {stress2x ? 'included' : 'off'}
        </button>
        {stress2x && (
          <div className="sg-btn-row" style={{ gap: 8 }}>
            <label className="sg-setting-hint">Times<NumberDraftInput className="sg-number-input" value={stressMultiplier} whenEmpty={START.stressMultiplier} onCommit={setStressMultiplier} /></label>
            <label className="sg-setting-hint">Plus (per MWh)<NumberDraftInput className="sg-number-input" value={stressAdder} whenEmpty={START.stressAdder} onCommit={setStressAdder} /></label>
          </div>
        )}
        <p className="sg-setting-hint">Adds a scenario of shocked prices so the tail reflects a shock, not just resampled history.</p>
      </div>
      <div className="sg-setting-row">
        <label className="sg-setting-label">Price scenarios</label>
        <div className="sg-btn-row" style={{ gap: 8 }}>
          <label className="sg-setting-hint">Samples<NumberDraftInput className="sg-number-input" integer min={0} value={bootstrap} whenEmpty={START.bootstrap} onCommit={setBootstrap} /></label>
          <label className="sg-setting-hint">Block (h)<NumberDraftInput className="sg-number-input" integer min={1} value={blockHours} whenEmpty={START.blockHours} onCommit={setBlockHours} /></label>
          <label className="sg-setting-hint">Seed<NumberDraftInput className="sg-number-input" integer min={0} value={seed} whenEmpty={START.seed} onCommit={setSeed} /></label>
          <label className="sg-setting-hint">Points of the frontier<NumberDraftInput className="sg-number-input" integer min={2} value={frontierPoints} whenEmpty={START.frontierPoints} onCommit={setFrontierPoints} /></label>
        </div>
        <p className="sg-setting-hint">Each sample puts blocks of the series together at random: price, load and contract profiles move together, and an hour of the day is only exchanged for the same hour of another day. Longer blocks keep more of the order. A series of one day or less, or a block as long as the series, gives the series itself.</p>
      </div>

      <div className="sg-setting-row">
        <button
          className="tb-btn tb-btn--active"
          disabled={busy || lacking.length > 0 || !anyInstrument}
          onClick={() => { setBudgetFrac(1); runOptimize(null); }}
        >
          {busy ? 'Optimising…' : 'Find the optimal mix →'}
        </button>
        {lacking.length > 0 && <p className="sg-setting-hint">Not given: {lacking.join(', ')}.</p>}
        {!anyInstrument && <p className="sg-setting-hint">Enable at least one instrument.</p>}
        {error && <p className="sg-setting-hint" style={{ color: 'var(--danger, #dc2626)' }}>{error}</p>}
      </div>

      {result && optimal && !result.error && (
        <ProcurementResultView
          result={result}
          optimal={optimal}
          currency={c}
          savingsPct={savingsPct}
          budgetFrac={budgetFrac}
          onSliderCommit={onSliderCommit}
        />
      )}
      {result?.error && (
        <p className="sg-setting-hint" style={{ color: 'var(--danger, #dc2626)' }}>{result.error}</p>
      )}
    </section>
  );
}

function ProcurementResultView(props: {
  result: ProcurementResult;
  optimal: NonNullable<ProcurementResult['optimal']>;
  currency: string;
  savingsPct: number;
  budgetFrac: number;
  onSliderCommit: (frac: number) => void;
}) {
  const { result, optimal, currency: c } = props;
  const num = (v: number) => Math.round(v).toLocaleString();

  // Coverage bars: each instrument's MW share of the load-equivalent. Retail is
  // already a 0..1 share; PPA/forward are MW against the (approx) load = worst
  // of the enabled maxima. Show raw values with units for honesty.
  const mixEntries = result.instrumentNames.map((n) => ({ name: n, value: optimal.mix[n] ?? 0 }));

  return (
    <div className="econ-card" style={{ marginTop: 12 }}>
      {(result.notes ?? []).map((n) => <p key={n} className="econ-footnote">{n}</p>)}
      <div className="econ-kpi-row">
        <div className="econ-kpi">
          <div className="econ-kpi-label">Expected cost</div>
          <div className="econ-kpi-value">{c}{num(optimal.expectedCost)}</div>
          <div className={`econ-kpi-unit${props.savingsPct >= 0 ? '' : ''}`}>
            {props.savingsPct >= 0 ? '−' : '+'}{Math.abs(props.savingsPct).toFixed(1)}% vs all-spot ({c}{num(result.baseline.expectedCost)})
          </div>
        </div>
        <div className="econ-kpi">
          <div className="econ-kpi-label">Risk (CVaR{(result.alpha * 100).toFixed(0)})</div>
          <div className="econ-kpi-value">{c}{num(optimal.cvar)}</div>
          <div className="econ-kpi-unit">all-spot: {c}{num(result.baseline.cvar)}</div>
        </div>
        <div className="econ-kpi">
          <div className="econ-kpi-label">Worst case</div>
          <div className="econ-kpi-value">{c}{num(optimal.worstCost)}</div>
          <div className="econ-kpi-unit">over {result.scenarioCount} scenarios · {result.horizonHours} h</div>
        </div>
      </div>

      {optimal.note && <p className="econ-footnote" style={{ color: 'var(--warning, #b45309)' }}>{optimal.note}</p>}

      {/* Optimal mix */}
      <div className="econ-table-wrap">
        <table className="econ-table">
          <thead><tr><th>Instrument</th><th>Optimal volume</th></tr></thead>
          <tbody>
            <tr><td>Spot (residual)</td><td>balance settled at spot</td></tr>
            {mixEntries.map((m) => (
              <tr key={m.name}>
                <td>{LABELS[m.name] ?? m.name}</td>
                <td>{m.name === 'retail' ? `${(m.value * 100).toFixed(0)}% of load` : `${num(m.value)} MW`}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {/* Efficient frontier */}
      {result.frontier.length >= 2 && (
        <FrontierPlot result={result} optimal={optimal} currency={c} />
      )}

      {/* Risk-budget slider */}
      {result.riskRange.maxCvar - result.riskRange.minCvar > 1 && (
        <div className="sg-setting-row" style={{ marginTop: 8 }}>
          <label className="sg-setting-label">Risk budget</label>
          <input
            type="range" min={0} max={1} step={0.05}
            defaultValue={props.budgetFrac}
            onMouseUp={(e) => props.onSliderCommit(Number((e.target as HTMLInputElement).value))}
            onTouchEnd={(e) => props.onSliderCommit(Number((e.target as HTMLInputElement).value))}
            style={{ width: '100%' }}
          />
          <p className="sg-setting-hint">
            Slide left for the safest mix (min CVaR {c}{num(result.riskRange.minCvar)}), right for the
            cheapest (min expected cost). Releasing re-optimises at that budget.
          </p>
        </div>
      )}

      <p className="econ-footnote">
        CVaR-constrained least-cost mix over {result.scenarioCount} bootstrapped price scenarios
        {result.stressLabels.length ? ` (incl. ${result.stressLabels.join(', ')})` : ''}. Residual settles at spot.
      </p>
    </div>
  );
}

function FrontierPlot(props: {
  result: ProcurementResult;
  optimal: NonNullable<ProcurementResult['optimal']>;
  currency: string;
}) {
  const { result, optimal } = props;
  const W = 320, H = 160, pad = 34;
  const cvars = result.frontier.map((p) => p.cvar);
  const costs = result.frontier.map((p) => p.expectedCost);
  const xMin = Math.min(...cvars), xMax = Math.max(...cvars);
  const yMin = Math.min(...costs), yMax = Math.max(...costs);
  const sx = (v: number) => pad + ((v - xMin) / (xMax - xMin || 1)) * (W - pad - 8);
  const sy = (v: number) => H - pad - ((v - yMin) / (yMax - yMin || 1)) * (H - pad - 8);
  const path = result.frontier.map((p, i) => `${i ? 'L' : 'M'}${sx(p.cvar).toFixed(1)},${sy(p.expectedCost).toFixed(1)}`).join(' ');

  return (
    <div style={{ overflowX: 'auto' }}>
      <svg viewBox={`0 0 ${W} ${H}`} style={{ width: '100%', maxWidth: W, height: 'auto' }} role="img" aria-label="Cost vs risk efficient frontier">
        <line x1={pad} y1={H - pad} x2={W - 8} y2={H - pad} stroke="var(--border, #ccc)" />
        <line x1={pad} y1={8} x2={pad} y2={H - pad} stroke="var(--border, #ccc)" />
        <path d={path} fill="none" stroke="var(--accent, #2f855a)" strokeWidth={2} />
        {result.frontier.map((p, i) => (
          <circle key={i} cx={sx(p.cvar)} cy={sy(p.expectedCost)} r={3} fill="var(--accent, #2f855a)" />
        ))}
        <circle cx={sx(optimal.cvar)} cy={sy(optimal.expectedCost)} r={5} fill="none" stroke="var(--text, #111)" strokeWidth={2} />
        <text x={pad} y={H - 6} fontSize={9} fill="var(--text-muted, #888)">risk (CVaR) →</text>
        <text x={4} y={14} fontSize={9} fill="var(--text-muted, #888)">expected cost</text>
      </svg>
    </div>
  );
}
