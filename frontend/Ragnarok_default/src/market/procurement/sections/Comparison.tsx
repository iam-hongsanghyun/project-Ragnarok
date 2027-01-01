/** Stored runs side by side: what each signs, what it costs line by line, share, peak and CO2. */
import React from 'react';
import { RunPicker } from 'app/components/RunPicker';
import { usePersistedState } from 'app/hooks/usePersistedState';
import { fetchReportRuns, type ReportRunOption } from 'app/session/api/runs';
import { compareCases, type Comparison as Compared } from '../api';
import { messageOf } from '../useTable';

const PARTS: Record<string, string> = {
  total: 'Cost', signed: 'Signed', bill: 'Bill by line', equipment: 'Own equipment', energy: 'Energy', peak: 'Peak', target: 'Renewable share reached', programs: 'Programs', co2: 'CO2', risk: 'Risk',
};
const num = (v: number | null, unit: string): string => (v === null ? '-' : unit === 'share' ? `${(100 * v).toLocaleString(undefined, { maximumFractionDigits: 2 })} %` : v.toLocaleString(undefined, { maximumSignificantDigits: 7 }));

/** A table of the runs; the first is what the others are compared with. */
export function ComparedRuns({ runs }: { runs: string[] }) {
  const [found, setFound] = React.useState<Compared | null>(null);
  const [error, setError] = React.useState<string | null>(null);
  const asked = runs.join('\n');
  React.useEffect(() => {
    let live = true;
    setError(null);
    if (!asked.includes('\n')) { setFound(null); return undefined; }
    compareCases(asked.split('\n')).then((c) => { if (live) setFound(c); }).catch((e) => { if (live) { setFound(null); setError(messageOf(e)); } });
    return () => { live = false; };
  }, [asked]);
  const sites = new Set(found?.rows.map((r) => r.site)).size > 1;
  return (
    <>
      {error && <p className="sg-setting-hint" role="alert">{error}</p>}
      {found && (
        <div className="result-table-card">
          <div className="rows-scroll">
            <table className="sg-table" data-table="comparison">
              <thead><tr>
                <th>Figure</th><th>Unit</th>{found.cases.map((c) => <th key={c.run} className="sg-table__num" title={c.run}>{c.label}</th>)}
                {found.cases.slice(1).map((c) => <th key={c.run} className="sg-table__num">{c.label}, change</th>)}
              </tr></thead>
              <tbody>
                {found.rows.map((r, i) => (
                  <React.Fragment key={`${r.part}/${r.site}/${r.year}/${r.item}/${r.unit}`}>
                    {r.part !== found.rows[i - 1]?.part && <tr><td colSpan={1 + 2 * found.cases.length}><strong>{PARTS[r.part] ?? r.part}</strong></td></tr>}
                    <tr>
                      <td>{sites && r.site ? `${r.site}: ` : ''}{r.item}{r.year ? `, ${r.year}` : ''}</td><td>{r.unit === 'currency' ? found.currency : r.unit === 'share' ? '' : r.unit}</td>
                      {r.values.map((v, k) => <td key={k} className="sg-table__num">{num(v, r.unit)}</td>)}
                      {r.change.slice(1).map((v, k) => <td key={k} className="sg-table__num">{num(v, r.unit)}</td>)}
                    </tr>
                  </React.Fragment>
                ))}
              </tbody>
            </table>
          </div>
          {found.notes.map((n) => <p key={n} className="result-table-card__note" role="note">{n}</p>)}
        </div>
      )}
    </>
  );
}

export function Comparison() {
  const [chosen, setChosen] = usePersistedState<string[]>('ui:procurement:compare', []);
  const [runs, setRuns] = React.useState<ReportRunOption[]>([]);
  const [error, setError] = React.useState<string | null>(null);
  React.useEffect(() => { fetchReportRuns().then((r) => setRuns(r ?? [])).catch((e) => setError(messageOf(e))); }, []);
  const asked = chosen.filter((n) => runs.some((r) => r.name === n));
  return (
    <div data-tour="procurement-comparison">
      <p className="sg-setting-hint">
        A case is a stored run. Give each run a name of its own (Run → Scenarios, or its name in Results → History), such as Today, Without the PPA, Without the battery. To leave a contract, tariff, target or program out, set Used in a run to No on its page; the row stays in the table.
      </p>
      <RunPicker label="Add a case" runs={runs} chosen={chosen} onChange={setChosen} />
      {asked.length < 2 && <p className="sg-setting-hint">Choose two or more runs. The others are compared with the first.</p>}
      {error && <p className="sg-setting-hint" role="alert">{error}</p>}
      <ComparedRuns runs={asked} />
    </div>
  );
}
