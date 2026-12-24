/**
 * Water values from several inflow scenarios: which inflows MT is solved for, and what stored water was worth in each. The scenarios are the
 * sheet `RAGNAROK_InflowScenarios`, saved with the model; the settings are the chain settings of group `water`. The backend reads and checks them.
 */
import React from 'react';
import { getInflowScenarios, getWaterPoints, getWaterValues, type InflowScenarios, type WaterPoints, type WaterValues } from 'market/structure/stages/chain/api';
import type { SheetRow } from 'app/outages/api';
import { buildTimeSeriesOption } from 'app/charts/options';
import { readChartTheme } from 'app/charts/theme';
import { useEChart } from 'app/charts/echarts/useEChart';
import { RowsEditor } from 'app/outages/Maintenance';
import { SddpResult, SddpStorage } from './Sddp';

const grouped = (n: number) => n.toLocaleString('en-US', { maximumFractionDigits: 2 });
const share = (p: number) => `${grouped(100 * p)} %`;
const COLORS = ['#2563eb', '#d97706', '#0f766e', '#dc2626', '#7c3aed', '#65a30d', '#db2777', '#0891b2'];

type Save = (body: { rows?: SheetRow[]; startSeries?: string; removeSeries?: string[] }) => Promise<void>;

/** The scenarios of the project: rows, probabilities, and the water in each. */
export function InflowScenariosPanel({ version, on, busy, settings, onSave }: {
  /** Changes when the workbook changed: the rows are read again. */
  version: unknown;
  /** The setting inflowScenarios. */
  on: boolean;
  busy: boolean;
  /** The table of the settings. */
  settings: React.ReactNode;
  onSave: Save;
}) {
  const [info, setInfo] = React.useState<InflowScenarios | null>(null);
  const [error, setError] = React.useState<string | null>(null);
  React.useEffect(() => {
    let live = true;
    getInflowScenarios().then((next) => { if (live) { setInfo(next); setError(null); } }, (e: Error) => { if (live) setError(e.message); });
    return () => { live = false; };
  }, [version]);
  const waiting = info?.rows.filter((r) => r.source === 'series' && !info.columns.some((c) => c.startsWith(`${r.name}:`))).map((r) => String(r.name)) ?? [];
  const years = info?.years.filter((y) => !info.rows.some((r) => Number(r.year) === y)) ?? [];
  return (
    <section className="chain-section">
      <h4>Water values from inflow scenarios</h4>
      <p className="chain-note">
        MT is solved once for each inflow. With <em>on</em>, ST gets the mean value of stored water by probability; each scenario knows its own future from the first hour, so the value of
        keeping water back is usually too low. With <em>sddp</em>, the scenarios are what can happen in each stage of the run and nobody knows the next stage; ST gets the future cost of water
        as a function of the levels.
      </p>
      {settings}
      {error && <p className="chain-error" role="alert">{error}</p>}
      {info && (
        <>
          <RowsEditor title="Inflow scenarios" rows={info.rows} busy={busy} onSave={(rows) => void onSave({ rows })} blank={{ source: 'model' }}
            columns={[
              { key: 'name', label: 'Name' },
              { key: 'probability', label: 'Probability', hint: 'A weight, divided by the sum of all. Blank in every row = all equal. 0 leaves the scenario out.' },
              { key: 'source', label: 'Inflow', choices: info.sources, hint: `model: as in the model. year: another year of the same sheets. series: own columns in ${info.series}.` },
              { key: 'year', label: 'Year', hint: 'For year: the calendar year from which the run window starts' },
              { key: 'factor', label: 'Factor', hint: 'Multiplies the inflow. Blank = 1' },
            ]} />
          {years.length > 1 && (
            <div className="chain-row">
              <button type="button" className="ghost-button sm" disabled={busy}
                onClick={() => void onSave({ rows: [...info.rows, ...years.map((y) => ({ name: String(y), source: 'year', year: y }))] })}>Add one per year in the model</button>
              <span className="chain-muted">{years.join(', ')}</span>
            </div>
          )}
          {waiting.map((name) => (
            <div key={name} className="chain-row">
              <button type="button" className="ghost-button sm" disabled={busy} onClick={() => void onSave({ startSeries: name })}>Start the series of {name}</button>
              <span className="chain-muted">Writes the inflow of the model into {info.series}; change it there on the Model tab.</span>
            </div>
          ))}
          {info.leftover.map((name) => (
            <div key={name} className="chain-row">
              <button type="button" className="ghost-button sm" disabled={busy} onClick={() => void onSave({ removeSeries: [name] })}>Delete the series of {name}</button>
              <span className="chain-muted">It has columns in {info.series} and no row here.</span>
            </div>
          ))}
          {info.problem && (info.rows.length > 0 || on) && <p className={on ? 'chain-error' : 'chain-warning'} role={on ? 'alert' : 'status'}>{on ? 'A run would stop. ' : ''}{info.problem}</p>}
          {on && !info.problem && info.rows.length === 0 && <p className="chain-error" role="alert">A run would stop. No inflow scenario is stated: add one, or switch the setting off.</p>}
          {info.used.length > 0 && info.inflow.length > 0 && (
            <table className="chain-table">
              <thead><tr><th>Inflow in the run window</th><th>Model</th>{info.used.map((s) => <th key={s.name}>{s.name} ({share(s.probability)})</th>)}<th>Unit</th></tr></thead>
              <tbody>
                {info.inflow.map((r) => (
                  <tr key={`${r.name}/${r.period ?? ''}`}>
                    <td>{r.name}{r.period != null && ` (${r.period})`}</td><td>{grouped(r.model)}</td>
                    {info.used.map((s) => <td key={s.name}>{s.name in r.scenarios ? grouped(r.scenarios[s.name]) : '-'}</td>)}
                    <td className="chain-muted">{r.unit}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          {!on && info.rows.length > 0 && <p className="chain-note">The setting is off: MT uses only the inflow of the model.</p>}
        </>
      )}
    </section>
  );
}

function Lines({ points }: { points: WaterPoints }) {
  const storage = points.storages[0];
  const option = React.useMemo(() => buildTimeSeriesOption({
    xLabels: storage.times.map((t) => t.slice(0, 10)),
    rows: storage.times.map((t, i) => ({
      label: t, timestamp: t, mean: storage.mean[i], ...Object.fromEntries(points.scenarios.map((_, k) => [`s${k}`, storage.scenarios[k][i]])),
    })),
    series: [
      ...points.scenarios.map((s, k) => ({ key: `s${k}`, label: s.name, color: COLORS[k % COLORS.length] })),
      { key: 'mean', label: 'Mean', color: 'var(--text, #111827)' },
    ],
    mode: 'line', stacked: false, yAxisTitle: `${points.currency || 'currency'}/${storage.unit}`, showAxisLabels: true, xLabelAngle: 0, theme: readChartTheme(),
  }), [points, storage]);
  const host = useEChart<HTMLDivElement>(option);
  return <div ref={host} className="echart-host" role="img" aria-label={`Value of water of ${storage.name} over time`} style={{ minHeight: 240 }} />;
}

/** What stored water was worth in each scenario, the mean and the spread; one storage over time on request. */
export function WaterResult({ run, water, currency: stated }: { run: string; water: WaterValues; currency: string }) {
  const currency = stated || 'currency';
  const [points, setPoints] = React.useState<WaterPoints | null>(null);
  const [problem, setProblem] = React.useState<string | null>(null);
  React.useEffect(() => { setPoints(null); setProblem(null); }, [run]);
  const show = (name: string) => {
    setProblem(null);
    getWaterPoints(run, name).then(setPoints, (e: Error) => setProblem(e.message));
  };
  const sddp = water.sddp;
  const lake = points?.sddp?.storages[0];
  return (
    <>
      {sddp && <SddpResult report={sddp} currency={currency} onShow={show} />}
      <h4>{sddp ? 'The same when each scenario knows its own future' : 'Value of water by inflow scenario'}</h4>
      <table className="chain-table">
        <thead><tr><th>Scenario</th><th>Probability</th><th>Cost of MT ({currency})</th><th>Load shed (MWh)</th></tr></thead>
        <tbody>
          {water.scenarios.map((s) => (
            <tr key={s.name}>
              <td>{s.name}{s.sameAs !== null && <span className="chain-muted"> same inflow as {s.sameAs || 'the model'}</span>}</td>
              <td>{share(s.probability)}</td><td>{s.cost === undefined ? '-' : grouped(s.cost)}</td><td>{s.shedMwh === undefined ? '-' : grouped(s.shedMwh)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {water.storages.length > 0 ? (
        <table className="chain-table">
          <thead><tr><th>Mean over time</th>{water.scenarios.map((s) => <th key={s.name}>{s.name}</th>)}<th>Mean</th><th>Standard deviation</th><th>Unit</th><th /></tr></thead>
          <tbody>
            {water.storages.map((s) => (
              <tr key={s.name}>
                <td><strong>{s.name}</strong>{s.reason && <><br /><span className="chain-muted">No plan: {s.reason}</span></>}</td>
                {water.scenarios.map((k, i) => <td key={k.name}>{grouped(s.scenarios[i])}</td>)}
                <td>{grouped(s.mean)}</td><td>{grouped(s.deviation)} (at most {grouped(s.largestDeviation)})</td>
                <td className="chain-muted">{currency}/{s.unit}</td>
                <td className="chain-row-actions"><button type="button" className="ghost-button sm" aria-label={`Show ${s.name} over time`} onClick={() => show(s.name)}>Over time</button></td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : <p className="chain-note">No storage has a value of water in this run.</p>}
      {sddp && water.method && water.method !== 'cuts' && (
        <p className="chain-note">ST followed the storage plans with {water.method}, so it used the mean level and value of SDDP and not its future cost. Clear the method of the link and of the plan to use that.</p>
      )}
      {!sddp && water.method && water.method !== 'price' && (
        <p className="chain-note">ST followed the storage plans with {water.method}, which also holds it near the mean level. With the method price the mean value alone guides it.</p>
      )}
      {problem && <p className="chain-error" role="alert">{problem}</p>}
      {lake && <SddpStorage key={lake.name} points={lake} currency={currency} />}
      {points && !lake && <><p className="chain-note">{points.storages[0].name}</p><Lines points={points} /></>}
    </>
  );
}

/** The same for an MT run that is not part of a chain. */
export function MadeWaterResult({ run }: { run: string }) {
  const [seen, setSeen] = React.useState<(WaterValues & { currency: string }) | null>(null);
  const [problem, setProblem] = React.useState<string | null>(null);
  React.useEffect(() => {
    let live = true;
    setSeen(null);
    getWaterValues(run).then((next) => { if (live) setSeen(next); }, (e: Error) => { if (live) setProblem(e.message); });
    return () => { live = false; };
  }, [run]);
  if (problem) return <p className="chain-error" role="alert">{problem}</p>;
  return seen && <WaterResult run={run} water={seen} currency={seen.currency} />;
}
