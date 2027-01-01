/**
 * What the flexible demand of a stored run saves the one who buys its power, and the system.
 * The server works everything out; the browser holds the settings, which are saved in the project.
 */
import React from 'react';
import { FlexibilityBill, FlexibilityCase, FlexibilityResult, flexibilityValue, storedRunNames } from 'results/analysis/contracts/procurement/api';
import { usePersistedState } from 'app/hooks/usePersistedState';
import { NumberDraftInput } from 'app/components/NumberDraftInput';
import { SectionTab, SectionTabs } from 'app/components/primitives';

interface Settings {
  run: string;
  compareRun: string;
  loads: string;
  ppa: boolean;
  strike: number | null;
  mw: number | null;
  generator: string;
  excessPct: number | null;
  matching: boolean;
  unmatchedPrice: number | null;
}

const START: Settings = {
  run: '', compareRun: '', loads: '', ppa: false, strike: null, mw: null, generator: '', excessPct: null, matching: false, unmatchedPrice: null,
};
const PRICE = { single: 'One price', lmp: 'Price of each bus' };
const FORM = { spot: 'Spot', ppa: 'PPA', matched: 'Hourly matching' };

export function FlexibilityValue() {
  const [cfg, setCfg] = usePersistedState<Settings>('ui:procurement:flexibility', START);
  const [runs, setRuns] = React.useState<string[]>([]);
  const [result, setResult] = React.useState<FlexibilityResult | null>(null);
  const [busy, setBusy] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);
  const set = (patch: Partial<Settings>) => setCfg({ ...cfg, ...patch });
  React.useEffect(() => {
    storedRunNames().then(setRuns).catch((e) => setError(e instanceof Error ? e.message : String(e)));
  }, []);
  // A run that was deleted since the project was saved is not offered.
  const run = runs.includes(cfg.run) ? cfg.run : '';
  const compareRun = runs.includes(cfg.compareRun) ? cfg.compareRun : '';

  /** The fields in use that are still empty. */
  const missing = [
    ...(cfg.ppa ? [['strike', 'the contract price'], ['mw', 'the size'], ['excessPct', 'what is paid for excess output']] as const : []),
    ...(cfg.matching ? [['unmatchedPrice', 'the price of unmatched energy']] as const : []),
  ].filter(([key]) => cfg[key] === null || cfg[key] === undefined).map(([, name]) => name);

  const work = async () => {
    setBusy(true);
    setError(null);
    try {
      setResult(await flexibilityValue({
        run, compareRun, loads: cfg.loads.split(',').map((s) => s.trim()).filter(Boolean),
        contract: {
          strike: cfg.ppa ? cfg.strike : null, mw: cfg.ppa ? cfg.mw : null, generator: cfg.ppa ? cfg.generator.trim() : '',
          excessShare: cfg.ppa && cfg.excessPct !== null ? cfg.excessPct / 100 : null, unmatchedPrice: cfg.matching ? cfg.unmatchedPrice : null,
        },
      }));
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      setResult(null);
    } finally {
      setBusy(false);
    }
  };

  const number = (label: string, key: 'strike' | 'mw' | 'excessPct' | 'unmatchedPrice', max?: number) => (
    <label className="sg-setting-label">
      {label}
      <NumberDraftInput className="sg-number-input" min={key === 'strike' ? undefined : 0} max={max} value={cfg[key]} onCommit={(v) => set({ [key]: v })} />
    </label>
  );
  const choose = (label: string, key: 'run' | 'compareRun', value: string, none: string) => (
    <label className="sg-setting-label">
      {label}
      <select className="sg-text-input" value={value} onChange={(e) => set({ [key]: e.target.value })}>
        <option value="">{none}</option>
        {runs.map((r) => <option key={r} value={r}>{r}</option>)}
      </select>
    </label>
  );

  return (
    <section className="constraints-workspace-section">
      <header className="constraints-workspace-section-header">
        <h3>Value of flexible demand</h3>
        <p>
          The power bill of the flexible demand resources of a run, once with a schedule that uses no flexibility and once with the cheapest one within
          the same limits. The buyer takes the prices of the run as they are.
        </p>
      </header>
      <SectionTabs id="flexibilityValue" label="Value of flexible demand">
        <SectionTab id="runs" label="Runs and loads" problem={!run && 'Choose the run that gives the prices.'}>
          <div className="sg-setting-row">
            {choose('Run that gives the prices', 'run', run, 'Choose a run')}
            <p className="sg-setting-hint">Best a run with <em>Flexible demand stands still</em> (Solver, Advanced): its prices are those before the flexibility is used.</p>
          </div>
          <div className="sg-setting-row">
            {choose('Run to compare with', 'compareRun', compareRun, 'None')}
            <p className="sg-setting-hint">The same model with the other choice of that setting. It adds what the flexibility saves the system.</p>
          </div>
          <div className="sg-setting-row">
            <label className="sg-setting-label">
              Loads to buy for
              <input type="text" className="sg-text-input" placeholder="those with flexible demand" value={cfg.loads} onChange={(e) => set({ loads: e.target.value })} />
            </label>
            <p className="sg-setting-hint">Names of loads and of work with a deadline, separated by commas.</p>
          </div>
        </SectionTab>
        <SectionTab id="purchase" label="Purchase" problem={missing.length > 0 && `Enter ${missing.join(', ')}.`}>
          <div className="sg-setting-row">
            <label><input type="checkbox" checked={cfg.ppa} onChange={(e) => set({ ppa: e.target.checked })} /> PPA</label>
            {cfg.ppa && (
              <>
                {number('Contract price (per MWh)', 'strike')}
                {number('Size (MW)', 'mw')}
                <label className="sg-setting-label">
                  Follows the generator
                  <input type="text" className="sg-text-input" placeholder="same output in every hour" value={cfg.generator} onChange={(e) => set({ generator: e.target.value })} />
                </label>
                {number('Paid for excess output (% of the price)', 'excessPct', 100)}
                <p className="sg-setting-hint">Excess is output above the demand of that hour. At 100 % the contract is purely financial and changes no schedule.</p>
              </>
            )}
          </div>
          <div className="sg-setting-row">
            <label><input type="checkbox" checked={cfg.matching} onChange={(e) => set({ matching: e.target.checked })} /> Hourly matching</label>
            {cfg.matching && number('Price of unmatched energy (per MWh)', 'unmatchedPrice')}
            {cfg.matching && <p className="sg-setting-hint">Paid for every MWh that the PPA does not cover in the same hour, for example for clean certificates of that hour.</p>}
          </div>
        </SectionTab>
      </SectionTabs>
      <div className="sg-setting-row">
        <button className="tb-btn tb-btn--active" disabled={busy || !run || missing.length > 0} onClick={() => void work()}>{busy ? 'Working...' : 'Work out the value'}</button>
        {missing.length > 0 && <p className="sg-setting-hint" role="alert">Enter {missing.join(', ')}.</p>}
        {error && <p className="sg-setting-hint" style={{ color: 'var(--danger, #dc2626)' }}>{error}</p>}
      </div>
      {result && <FlexibilityResultView result={result} />}
    </section>
  );
}

export function FlexibilityResultView({ result }: { result: FlexibilityResult }) {
  const [shown, setShown] = React.useState('lmp:spot');
  const money = (v: number) => `${v < 0 ? '-' : ''}${result.currency}${Math.abs(v).toLocaleString('en-US', { maximumFractionDigits: 0 })}`;
  const share = (b: FlexibilityBill) => (b.matchedByHour === undefined ? '' : `${(100 * b.matchedByHour).toFixed(1)}%`);
  const key = (c: FlexibilityCase) => `${c.price}:${c.form}`;
  const single = result.cases.find((c) => c.valueAtLmp !== undefined);
  const matched = result.cases.some((c) => c.without.matchedByHour !== undefined);
  const chosen = result.cases.some((c) => key(c) === shown) ? shown : key(result.cases[0]);
  return (
    <div className="econ-card" style={{ marginTop: 12 }}>
      {result.system && (
        <div className="econ-kpi-row">
          <div className="econ-kpi">
            <div className="econ-kpi-label">Value to the system</div>
            <div className="econ-kpi-value">{money(result.system.value)}</div>
            <div className="econ-kpi-unit">{money(result.system.without.totalCost)} without, {money(result.system.with.totalCost)} with</div>
          </div>
        </div>
      )}
      <div className="econ-table-wrap">
        <table className="econ-table">
          <thead>
            <tr>
              <th>Price</th><th>Purchase</th><th>Bill without</th><th>Bill with</th><th>Value</th><th>Value %</th>
              {matched && <><th>Matched without</th><th>Matched with</th></>}
            </tr>
          </thead>
          <tbody>
            {result.cases.map((c) => (
              <tr key={key(c)}>
                <td>{PRICE[c.price]}</td><td>{FORM[c.form]}</td><td>{money(c.without.totalCost)}</td><td>{money(c.with.totalCost)}</td>
                <td>{money(c.value)}</td><td>{c.valuePct === null ? '' : `${c.valuePct.toFixed(1)}%`}</td>
                {matched && <><td>{share(c.without)}</td><td>{share(c.with)}</td></>}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {single && (
        <p className="econ-footnote">
          The schedule made for one price saves {money(single.valueAtLmp ?? 0)} at the prices of the buses.
        </p>
      )}
      <label className="sg-setting-label">
        Schedule shown
        <select className="sg-text-input" value={chosen} onChange={(e) => setShown(e.target.value)}>
          {result.cases.map((c) => <option key={key(c)} value={key(c)}>{PRICE[c.price]}, {FORM[c.form]}</option>)}
        </select>
      </label>
      <SchedulePlot result={result} column={chosen} />
      <p className="econ-footnote">Buys for {result.buys.join(', ')} over {result.hours} h. {result.notes.join(' ')}</p>
    </div>
  );
}

/** Draw by snapshot: grey without flexibility, coloured with it. */
function SchedulePlot({ result, column }: { result: FlexibilityResult; column: string }) {
  const W = 640, H = 170, left = 48, bottom = 22;
  const of = (name: string) => result.series.map((r) => Number(r[name]));
  const [without, used] = [of('without'), of(column)];
  const top = Math.max(1e-9, ...without, ...used);
  const n = result.series.length;
  const x = (i: number) => left + (i / Math.max(1, n)) * (W - left - 8);
  const y = (v: number) => H - bottom - (v / top) * (H - bottom - 12);
  const steps = (values: number[]) => values.map((v, i) => `${i ? 'L' : 'M'}${x(i).toFixed(1)},${y(v).toFixed(1)}L${x(i + 1).toFixed(1)},${y(v).toFixed(1)}`).join('');
  return (
    <svg viewBox={`0 0 ${W} ${H}`} style={{ width: '100%', maxWidth: W, height: 'auto' }} role="img" aria-label="Draw with and without flexibility (MW)">
      <line x1={left} y1={H - bottom} x2={W - 8} y2={H - bottom} stroke="var(--border, #ccc)" />
      <path d={steps(without)} fill="none" stroke="var(--text-muted, #888)" strokeWidth={2} strokeDasharray="4 3" />
      <path d={steps(used)} fill="none" stroke="var(--accent, #2f855a)" strokeWidth={2} />
      <text x={2} y={16} fontSize={10} fill="var(--text-muted, #888)">{top.toFixed(0)} MW</text>
      <text x={left} y={H - 6} fontSize={10} fill="var(--text-muted, #888)">{String(result.series[0]?.snapshot ?? '')}</text>
      <text x={W - 8} y={H - 6} fontSize={10} textAnchor="end" fill="var(--text-muted, #888)">dashed: without flexibility</text>
    </svg>
  );
}
