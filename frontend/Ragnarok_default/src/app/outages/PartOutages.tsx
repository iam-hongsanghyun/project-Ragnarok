/**
 * Outages and maintenance of one part of the system: only its assets, what can be set for each, and their dates. Each part folder
 * (`network`, `generation`, `renewables`, `storage`) shows this card with its own key; the backend says which assets are its own.
 */
import React from 'react';
import { usePlaceDraft } from 'app/place/place';
import { RowsEditor } from './Maintenance';
import { getOutages, setOutages, setPartSchedule, type Cell, type OutageAsset, type OutagePart, type PartKey } from './api';
import './outages.css';

export interface PartOutagesProps {
  /** Push the browser's working model to the session (the server reads the session). */
  onSessionSync: () => Promise<void>;
  /** Pull the session model back after the server wrote sheets. */
  onSessionReload: () => Promise<void>;
}

const COLUMNS: { key: string; label: string; hint: string; choices?: string[] }[] = [
  { key: 'forced_outage_rate', label: 'Outage rate', hint: 'Share of time out, 0 to below 1. Blank = no outage' },
  { key: 'mean_time_to_repair', label: 'Repair (h)', hint: 'Mean length of an outage. Needed with an outage rate' },
  { key: 'outage_unit_mw', label: 'Unit size (MW)', hint: 'Size of one unit of a row that stands for several; they fail independently. Blank = one unit' },
  { key: 'partial_outage_rate', label: 'Partly out', hint: 'Share of time partly out. Blank = none' },
  { key: 'partial_outage_capacity_pu', label: 'Capacity left', hint: 'Share of the capacity while partly out, above 0 and below 1' },
  { key: 'partial_outage_repair_hours', label: 'Partly out (h)', hint: 'Mean length. Blank = the mean time to repair' },
  { key: 'maintainable', label: 'Needs maintenance', hint: 'Whether the placement gives it dates', choices: ['', 'true', 'false'] },
  { key: 'maintenance_duration', label: 'Maintenance (h)', hint: 'Length of one planned outage' },
  { key: 'maintenance_events', label: 'Times', hint: 'Planned outages in the horizon' },
  { key: 'maintenance_pu', label: 'Share out', hint: 'Share of the capacity out in maintenance, 0 to 1' },
  { key: 'maintenance_source', label: 'Source', hint: 'series: the outage is in p_max_pu. place: the placement gives dates. none: nothing. Blank = found out', choices: ['', 'series', 'place', 'none'] },
];
const FAILS: Record<OutageAsset['fails'], string> = { default: 'with its own rate; a study after a solve needs one', stated: 'only with its own rate', never: 'no' };

const id = (a: OutageAsset) => `${a.component}/${a.name}`;
const text = (value: Cell | undefined) => (value === null || value === undefined ? '' : String(value).toLowerCase() === 'true' ? 'true' : String(value).toLowerCase() === 'false' ? 'false' : String(value));

export function PartOutages({ part, title, onSessionSync, onSessionReload }: PartOutagesProps & { part: PartKey; title: string }) {
  const [info, setInfo] = React.useState<OutagePart | null>(null);
  /** Cells that differ from the project: asset, column, text. */
  const [draft, setDraft] = React.useState<Record<string, Record<string, string>>>({});
  const [problem, setProblem] = React.useState<string | null>(null);
  const [busy, setBusy] = React.useState(false);
  const sync = React.useRef(onSessionSync);
  sync.current = onSessionSync;

  React.useEffect(() => {
    let live = true;
    setInfo(null);
    setDraft({});
    setProblem(null);
    sync.current().then(() => getOutages(part)).then((next) => { if (live) setInfo(next); }, (e: Error) => { if (live) setProblem(e.message); });
    return () => { live = false; };
  }, [part]);

  const write = async (send: () => Promise<unknown>) => {
    setBusy(true);
    setProblem(null);
    try {
      await onSessionSync();
      await send();
      await onSessionReload();
      setInfo(await getOutages(part));
      setDraft({});
    } catch (e) { setProblem((e as Error).message); } finally { setBusy(false); }
  };

  const assets = info?.assets ?? [];
  const columns = COLUMNS.filter((c) => assets.some((a) => a.columns.includes(c.key)));
  const dated = Array.from(new Set(assets.filter((a) => a.columns.includes('maintainable')).map((a) => a.component)));
  const schedule = React.useMemo(() => (info?.assets ?? []).flatMap((a) => a.schedule), [info]);
  const changed = assets.filter((a) => Object.keys(draft[id(a)] ?? {}).length > 0);
  const set = (a: OutageAsset, key: string, value: string) => {
    const { [key]: _, ...rest } = draft[id(a)] ?? {};
    setDraft({ ...draft, [id(a)]: value === text(a.values[key]) ? rest : { ...rest, [key]: value } });
  };
  const save = () => write(() => setOutages(part, changed.map((a) => ({
    component: a.component, name: a.name, ...Object.fromEntries(Object.entries(draft[id(a)]).map(([k, v]) => [k, v === '' ? null : v])),
  }))));
  usePlaceDraft(changed.length > 0, save);

  return (
    <section className="chain-section" data-part={part}>
      <div className="chain-row">
        <h4>{title}</h4>
        {changed.length > 0 && <button type="button" className="primary-button sm" disabled={busy} onClick={() => void save()}>Save outages</button>}
        {changed.length > 0 && <button type="button" className="ghost-button sm" onClick={() => setDraft({})}>Discard</button>}
      </div>
      {info && <p className="chain-note">{info.note}</p>}
      {problem && <p className="chain-error" role="alert">{problem}</p>}
      {info && assets.length === 0 && <p className="chain-note">The model has no such assets.</p>}
      {assets.length > 0 && (
        <div className="rows-scroll">
          <table className="chain-table">
            <thead><tr><th>Asset</th><th>Fails at random</th>{columns.map((c) => <th key={c.key} title={c.hint}>{c.label}</th>)}</tr></thead>
            <tbody>
              {assets.map((a) => (
                <tr key={id(a)}>
                  <td><strong>{a.name}</strong><br /><span className="chain-muted">{a.component}{a.carrier && `, ${a.carrier}`}</span></td>
                  <td>{FAILS[a.fails]}</td>
                  {columns.map((c) => {
                    if (!a.columns.includes(c.key)) return <td key={c.key} />;
                    const value = draft[id(a)]?.[c.key] ?? text(a.values[c.key]);
                    const label = `${a.name}: ${c.label}`;
                    return (
                      <td key={c.key}>
                        {c.choices
                          ? <select aria-label={label} title={c.hint} value={value} onChange={(e) => set(a, c.key, e.target.value)}>{c.choices.map((v) => <option key={v} value={v}>{v}</option>)}</select>
                          : <input type="text" className="chain-cell" aria-label={label} title={c.hint} value={value} onChange={(e) => set(a, c.key, e.target.value)} />}
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {dated.length > 0 && (
        <RowsEditor title="Dates" rows={schedule} busy={busy} blank={{ component: dated[0] }} onSave={(rows) => write(() => setPartSchedule(part, rows))}
          columns={[
            { key: 'component', label: 'Component', choices: dated }, { key: 'name', label: 'Unit' },
            { key: 'start', label: 'First day', hint: 'YYYY-MM-DD' }, { key: 'end', label: 'Last day', hint: 'YYYY-MM-DD, this day included' },
            { key: 'share_out', label: 'Share out', hint: 'Above 0 to 1; blank = 1' },
            { key: 'source', label: 'Source', hint: 'placed, series and none are made anew by the next placement. Blank or any other text = your own row, kept.' },
          ]} />
      )}
      {info && assets.length > 0 && info.settings.length > 0 && (
        <p className="chain-note">
          One value for the whole system, set in the Chain view: {info.settings.map((s) => `${s.label} ${s.value}${s.unit ? ` ${s.unit}` : ''}`).join('; ')}. Maintenance is
          placed there too, for all parts together.
        </p>
      )}
    </section>
  );
}
