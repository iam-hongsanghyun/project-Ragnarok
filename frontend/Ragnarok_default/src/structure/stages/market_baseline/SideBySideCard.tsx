/**
 * Stored runs side by side, such as one for each policy set: cost, price and emissions where the days were run, capacity by carrier, and what each project
 * needs and expects. The server works everything out from the stored runs; which ones are compared is saved in the project.
 */
import React from 'react';
import type { MarketRun } from 'app/market_cards/api';
import { compareRuns, type Measure, type SideBySide } from './api';
import { NAME, number } from './WayComparisonCard';

const TOTAL = 'total';
const PROJECT = [['needed_price', 'Needed price', 'currency/MWh', 1], ['expected_price', 'Expected price', 'currency/MWh', 1], ['wacc_after_tax', 'WACC after tax', '%', 100]] as const;

interface Props { runs: readonly MarketRun[]; compared: readonly string[]; onCompared: (runs: string[]) => void }

export function SideBySideCard({ runs, compared, onCompared }: Props) {
  const [result, setResult] = React.useState<SideBySide | null>(null);
  const [busy, setBusy] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);
  // A run that was deleted is no longer asked for.
  const names = compared.filter((name) => runs.some((r) => r.run === name));
  const key = names.join('\n');
  React.useEffect(() => { setResult(null); setError(null); }, [key]);
  const asked = React.useRef(key);
  asked.current = key;

  const work = async () => {
    setBusy(true);
    setError(null);
    try {
      const found = await compareRuns(names);
      if (asked.current === key) setResult(found);
    } catch (e) {
      if (asked.current === key) { setError((e as Error).message); setResult(null); }
    } finally {
      setBusy(false);
    }
  };
  return (
    <>
      <p className="msim-note">Choose two or more runs. They are compared over the years that all of them finished.</p>
      <div className="msim-row">
        {runs.map((r) => (
          <label key={r.run} className="msim-check">
            <input type="checkbox" aria-label={`Compare ${r.title || r.run}`} checked={names.includes(r.run)}
              onChange={(e) => onCompared(e.target.checked ? [...names, r.run] : names.filter((n) => n !== r.run))} />
            {r.title || r.run}
          </label>
        ))}
        <button type="button" className="ghost-button sm" disabled={busy || names.length < 2} onClick={() => void work()}>{busy ? 'Working...' : 'Compare runs'}</button>
      </div>
      {error && <p className="msim-error" role="alert">{error}</p>}
      {result && <SideBySideView result={result} />}
    </>
  );
}

export function SideBySideView({ result }: { result: SideBySide }) {
  const { runs, years } = result;
  const lastYear = String(years[years.length - 1]);
  const measured = runs.some((r) => Object.keys(r.total).length > 0);
  const [chosen, setChosen] = React.useState(measured ? TOTAL : lastYear);
  const year = years.map(String).includes(chosen) || (chosen === TOTAL && measured) ? chosen : lastYear;
  const at = (i: number, k: Measure) => (year === TOTAL ? runs[i].total : runs[i].years[year])?.[k];
  const measures = (Object.keys(result.measures) as Measure[]).filter((k) => runs.some((_, i) => at(i, k) !== undefined));
  const carriers = Array.from(new Set(runs.flatMap((r) => Object.keys(r.capacity_mw[year] ?? {})))).sort();
  const projects = result.projects.filter((p) => String(p.year) === year);
  const head = runs.map((r) => <th key={r.run} title={`Policy set: ${r.policy || 'none'}. Stages: ${r.stages.join(', ')}`}>{r.title}</th>);
  return (
    <>
      <label className="msim-field"><span>Year</span>
        <select aria-label="Year of the comparison" value={year} onChange={(e) => setChosen(e.target.value)}>
          {measured && <option value={TOTAL}>All years together</option>}
          {years.map((y) => <option key={y} value={y}>{y}</option>)}
        </select>
      </label>
      {measures.length > 0 && (
        <table className="msim-table">
          <thead><tr><th>Measure</th><th>Unit</th>{head}</tr></thead>
          <tbody>
            {measures.map((k) => (
              <tr key={k} title={result.measures[k]?.meaning}>
                <td>{NAME[k] ?? k}</td><td>{result.measures[k]?.unit}</td>{runs.map((r, i) => <td key={r.run}>{number(at(i, k))}</td>)}
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {year === TOTAL && <p className="msim-note">Choose a year to see the capacity and the projects of it.</p>}
      {carriers.length > 0 && (
        <table className="msim-table">
          <thead><tr><th>In service at the end of {year}</th><th>Unit</th>{head}</tr></thead>
          <tbody>{carriers.map((c) => <tr key={c}><td>{c || 'no carrier'}</td><td>MW</td>{runs.map((r) => <td key={r.run}>{number(r.capacity_mw[year]?.[c] ?? 0)}</td>)}</tr>)}</tbody>
        </table>
      )}
      {projects.length > 0 && (
        <table className="msim-table">
          <thead><tr><th>Project</th><th>Company</th><th>Value</th><th>Unit</th>{head}</tr></thead>
          <tbody>
            {projects.flatMap((p) => PROJECT.map(([k, label, unit, times]) => (
              <tr key={`${p.project}/${p.actor}/${k}`}>
                <td>{p.project}</td><td>{p.actor}</td><td>{label}</td><td>{unit}</td>
                {runs.map((r, i) => { const v = p[k][i]; return <td key={r.run}>{number(v === null ? undefined : v * times)}</td>; })}
              </tr>
            )))}
          </tbody>
        </table>
      )}
      {result.notes.length > 0 && <ul className="msim-list msim-note">{result.notes.map((n) => <li key={n}>{n}</li>)}</ul>}
    </>
  );
}
