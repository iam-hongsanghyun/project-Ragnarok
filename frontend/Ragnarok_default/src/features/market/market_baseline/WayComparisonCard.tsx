/**
 * Three ways to decide the same system, side by side: one optimisation of all years, one made again every year, and the actors.
 * The server works everything out from the stored runs; the names of the runs are saved in the project.
 */
import React from 'react';
import { usePersistedState } from 'shared/hooks/usePersistedState';
import { compareWays, type Difference, type Figures, type Measure, type Way, type WayComparison } from './api';

const WAYS: ReadonlyArray<{ way: Way; label: string }> = [
  { way: 'whole', label: 'All years at once' }, { way: 'yearly', label: 'Again every year' }, { way: 'actors', label: 'Actors' },
];
const DIFFERENCE: Record<string, string> = { foresight: 'Not knowing the future', actors: 'Actors instead of one planner', both: 'Both together' };
export const NAME: Record<Measure, string> = {
  system_cost: 'System cost', running_cost: 'Running cost', commitment_cost: 'Start and no-load cost', old_plants_cost: 'Fixed cost, existing plants', new_plants_cost: 'New plants',
  lines_cost: 'Wider lines', shortage_cost: 'Load not served, value', shortage_mwh: 'Load not served', emissions_t: 'Emissions', curtailment_mwh: 'Curtailment', price: 'Price, weighted by use',
  price_plain: 'Price, plain mean', consumer_payments: 'Payments of consumers', demand_mwh: 'Use', lines_mw: 'Added to lines',
};
const TOTAL = 'total';
export const number = (v: number | undefined) => (v === undefined ? '-' : v.toLocaleString('en-US', { maximumFractionDigits: Math.abs(v) < 1000 ? 2 : 0 }));
const signed = (v: number | undefined) => (v !== undefined && Number(v.toFixed(2)) > 0 ? `+${number(v)}` : number(v));

export function WayComparisonCard() {
  const [runs, setRuns] = usePersistedState<Record<Way, string>>('ui:market:way-comparison', { whole: '', yearly: '', actors: '' });
  const [result, setResult] = React.useState<WayComparison | null>(null);
  const [busy, setBusy] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);
  const named = WAYS.filter(({ way }) => runs[way].trim()).length;

  const work = async () => {
    setBusy(true);
    setError(null);
    try {
      setResult(await compareWays({ whole: runs.whole.trim(), yearly: runs.yearly.trim(), actors: runs.actors.trim() }));
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      setResult(null);
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="constraints-workspace-section">
      <header className="constraints-workspace-section-header">
        <h3>Three ways to decide</h3>
        <p>The same system, decided by one optimisation that knows all years, by one that is made again every year, and by the actors. Name at least two stored market runs.</p>
      </header>
      <div className="sg-setting-row">
        {WAYS.map(({ way, label }) => (
          <label key={way} className="sg-setting-label">
            {label}
            <input type="text" className="sg-text-input" aria-label={`Run: ${label}`} placeholder="name of the run" value={runs[way]} onChange={(e) => setRuns({ ...runs, [way]: e.target.value })} />
          </label>
        ))}
        <button className="tb-btn tb-btn--active" disabled={busy || named < 2} onClick={() => void work()}>{busy ? 'Working...' : 'Compare'}</button>
      </div>
      {error && <p className="sg-setting-hint" role="alert" style={{ color: 'var(--danger, #dc2626)' }}>{error}</p>}
      {result && <WayComparisonView result={result} />}
    </section>
  );
}

export function WayComparisonView({ result }: { result: WayComparison }) {
  const [chosen, setChosen] = React.useState(TOTAL);
  const year = result.years.map(String).includes(chosen) ? chosen : TOTAL;
  const ways = WAYS.filter(({ way }) => result.ways[way]);
  const differences = Object.entries(result.differences);
  const at = (x: { years: Record<string, Figures>; total: Figures } | undefined, key: Measure) => (year === TOTAL ? x?.total : x?.years[year])?.[key];
  const measures = (Object.keys(result.measures) as Measure[]).filter((k) => ways.some(({ way }) => at(result.ways[way], k) !== undefined));
  const head = (
    <>
      {ways.map(({ way, label }) => <th key={way} className="num">{label}</th>)}
      {differences.map(([k]) => <th key={k} className="num">{DIFFERENCE[k] ?? k}</th>)}
    </>
  );
  return (
    <div className="econ-card" style={{ marginTop: 12 }}>
      <label className="sg-setting-label">
        Year
        <select className="sg-text-input" value={year} onChange={(e) => setChosen(e.target.value)}>
          <option value={TOTAL}>All years together</option>
          {result.years.map((y) => <option key={y} value={y}>{y}</option>)}
        </select>
      </label>
      <div className="econ-table-wrap">
        <table className="econ-table">
          <thead><tr><th>Measure</th><th>Unit</th>{head}</tr></thead>
          <tbody>
            {measures.map((k) => (
              <tr key={k} title={result.measures[k]?.meaning}>
                <td>{NAME[k] ?? k}</td><td>{result.measures[k]?.unit}</td>
                {ways.map(({ way }) => <td key={way} className="num">{number(at(result.ways[way], k))}</td>)}
                {differences.map(([d, x]) => <td key={d} className="num">{signed(at(x, k))}</td>)}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {year !== TOTAL && (['capacity_mw', 'generation_mwh'] as const).map((field) => (
        <ByCarrier key={field} field={field} year={year} result={result} head={head} ways={ways.map(({ way }) => way)} differences={differences} />
      ))}
      {differences.map(([k, x]) => <p key={k} className="econ-note">{DIFFERENCE[k] ?? k}: {x.meaning}.</p>)}
      {result.notes.map((n) => <p key={n} className="econ-note">{n}</p>)}
    </div>
  );
}

function ByCarrier({ field, year, result, head, ways, differences }: {
  field: 'capacity_mw' | 'generation_mwh'; year: string; result: WayComparison; head: React.ReactNode; ways: Way[]; differences: Array<[string, Difference]>;
}) {
  const carriers = Array.from(new Set(ways.flatMap((w) => Object.keys(result.ways[w]?.years[year]?.[field] ?? {})))).sort();
  return (
    <div className="econ-table-wrap">
      <table className="econ-table">
        <thead><tr><th>{field === 'capacity_mw' ? 'Capacity by carrier' : 'Generation by carrier'}</th><th>Unit</th>{head}</tr></thead>
        <tbody>
          {carriers.map((c) => (
            <tr key={c}>
              <td>{c || 'no carrier'}</td><td>{field === 'capacity_mw' ? 'MW' : 'MWh'}</td>
              {ways.map((w) => <td key={w} className="num">{number(result.ways[w]?.years[year]?.[field][c] ?? 0)}</td>)}
              {differences.map(([d, x]) => <td key={d} className="num">{signed(x.years[year]?.[field][c] ?? 0)}</td>)}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
