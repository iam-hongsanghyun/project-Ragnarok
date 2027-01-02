/**
 * Maintenance — planned outages on fixed dates. "Place maintenance" shows where they would go; Apply writes them into the
 * workbook sheet `RAGNAROK_MaintenanceSchedule`, which every run obeys. The user's own dates and the limits
 * (`RAGNAROK_MaintenanceRules`) are edited here and checked by the backend.
 */
import React from 'react';
import { usePlaceDraft } from 'app/place/place';
import {
  getMaintenance, planMaintenance,
  type MaintenanceInfo, type MaintenancePlan, type MaintenanceUnit, type SheetRow,
} from './api';
import './outages.css';

interface Column { key: string; label: string; choices?: string[]; hint?: string }

const round = (n: number) => Number(n.toPrecision(6)).toLocaleString('en-US');
const CLASS_LABELS: Record<MaintenanceUnit['class'], string> = { schedule: 'own dates', series: 'in the series', place: 'placed', none: 'nothing placed' };

/** Edit all rows of a sheet as text cells; Save sends the whole sheet. */
export function RowsEditor({ title, columns, rows, blank, busy, onSave }: {
  title: string;
  columns: Column[];
  rows: SheetRow[];
  blank: SheetRow;
  busy: boolean;
  onSave: (rows: SheetRow[]) => unknown;
}) {
  const [draft, setDraft] = React.useState<SheetRow[]>(rows);
  React.useEffect(() => setDraft(rows), [rows]);
  const changed = draft !== rows;
  usePlaceDraft(changed, async () => onSave(draft));
  const set = (at: number, key: string, value: string) => setDraft(draft.map((r, i) => (i === at ? { ...r, [key]: value === '' ? null : value } : r)));
  return (
    <>
      <div className="chain-row">
        <h4>{title}</h4>
        <button type="button" className="ghost-button sm" disabled={busy} onClick={() => setDraft([...draft, blank])}>Add row</button>
        {changed && <button type="button" className="primary-button sm" disabled={busy} onClick={() => onSave(draft)}>Save {title.toLowerCase()}</button>}
        {changed && <button type="button" className="ghost-button sm" onClick={() => setDraft(rows)}>Discard</button>}
      </div>
      {draft.length > 0 && (
        <table className="chain-table">
          <thead><tr>{columns.map((c) => <th key={c.key} title={c.hint}>{c.label}</th>)}<th /></tr></thead>
          <tbody>
            {draft.map((row, i) => (
              // Rows have no identity of their own.
              // eslint-disable-next-line react/no-array-index-key
              <tr key={i}>
                {columns.map((c) => (
                  <td key={c.key}>
                    {c.choices
                      ? (
                        <select aria-label={`${title} ${i + 1}: ${c.label}`} value={String(row[c.key] ?? '')} onChange={(e) => set(i, c.key, e.target.value)}>
                          {c.choices.map((v) => <option key={v} value={v}>{v}</option>)}
                        </select>
                      )
                      : (
                        <input type="text" className="chain-cell" aria-label={`${title} ${i + 1}: ${c.label}`} title={c.hint} value={String(row[c.key] ?? '')}
                          onChange={(e) => set(i, c.key, e.target.value)} />
                      )}
                  </td>
                ))}
                <td className="chain-row-actions">
                  <button type="button" className="ghost-button sm" aria-label={`Remove row ${i + 1} of ${title}`} onClick={() => setDraft(draft.filter((_, k) => k !== i))}>Remove</button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </>
  );
}

/** Units and their outages, as a placement or a chain run reports them. */
export function OutageTable({ units }: { units: MaintenanceUnit[] }) {
  return (
    <table className="chain-table">
      <thead><tr><th>Unit</th><th>Out</th><th>Share out</th><th>MW out</th><th>Why</th></tr></thead>
      <tbody>
        {units.map((u) => (
          <tr key={`${u.component}/${u.name}`}>
            <td><strong>{u.name}</strong><br /><span className="chain-muted">{u.component}</span></td>
            <td>{u.outages.length
              ? u.outages.map((o) => <div key={String(o.start)}>{String(o.start)} to {String(o.end)}</div>)
              : <span className="chain-muted">no dates added</span>}</td>
            <td>{u.outages.length ? String(u.outages[0].share_out) : ''}</td>
            <td>{round(u.mw)}</td>
            <td>{CLASS_LABELS[u.class]}: {u.reason}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export function Maintenance({ version, settings, values, busy, sync, onApply, onSave }: {
  /** Changes when the workbook changed: the sheets are read again. */
  version: unknown;
  /** The settings table of the placement. */
  settings: React.ReactNode;
  values: Record<string, string | number>;
  busy: boolean;
  sync: () => Promise<void>;
  onApply: () => Promise<void>;
  onSave: (sheets: { schedule?: SheetRow[]; rules?: SheetRow[] }) => Promise<void>;
}) {
  const [info, setInfo] = React.useState<MaintenanceInfo | null>(null);
  const [plan, setPlan] = React.useState<MaintenancePlan | null>(null);
  const [problem, setProblem] = React.useState<string | null>(null);
  const [working, setWorking] = React.useState(false);
  const stated = JSON.stringify(values);

  React.useEffect(() => {
    let live = true;
    getMaintenance().then((next) => { if (live) setInfo(next); }, (e: Error) => { if (live) setProblem(e.message); });
    return () => { live = false; };
  }, [version]);
  // A table made from another workbook or with other settings is not what Apply would write.
  React.useEffect(() => setPlan(null), [version, stated]);

  const place = async () => {
    setWorking(true);
    setProblem(null);
    setPlan(null);
    try {
      await sync();
      setPlan(await planMaintenance(values));
    } catch (e) { setProblem((e as Error).message); } finally { setWorking(false); }
  };

  const off = busy || working;
  return (
    <section className="chain-section">
      <div className="chain-row">
        <h4>Maintenance</h4>
        <button type="button" className="primary-button sm" disabled={off} onClick={() => void place()}>Place maintenance</button>
        {working && <span className="chain-muted" role="status">Placing.</span>}
      </div>
      <p className="chain-note">
        Puts planned outages on the days when load, less wind and solar, leaves most room. A unit states its need in its own row:
        maintainable, maintenance_duration (hours), maintenance_events and maintenance_pu. Every run then keeps the dates. Run chain
        does this by itself for units without dates.
      </p>
      {info && info.waiting.length > 0 && (
        <p className="chain-warning" role="status">{info.waiting.length} unit(s) need maintenance and have no dates: {info.waiting.join(', ')}.</p>
      )}
      {problem && <p className="chain-error" role="alert">{problem}</p>}
      {plan && (
        <>
          {plan.notes.map((n) => <p key={n} className="chain-warning" role="status">{n}</p>)}
          <div className="chain-row">
            <span>
              {plan.placed} outage(s) placed. Highest daily peak, with what is out: {round(plan.peakBefore)} MW before, {round(plan.peakAfter)} MW after. Nothing is
              written yet.{plan.reserve && ` ${plan.reserve.note}`}
            </span>
            <button type="button" className="primary-button sm" disabled={off || !plan.rows.length} onClick={() => void onApply()}>Apply dates</button>
            <button type="button" className="ghost-button sm" onClick={() => setPlan(null)}>Cancel</button>
          </div>
          {plan.units.length > 0 ? <OutageTable units={plan.units} /> : <p className="chain-note">No unit states a need.</p>}
        </>
      )}
      {info && (
        <>
          <RowsEditor title="Schedule" rows={info.schedule} busy={off} onSave={(schedule) => onSave({ schedule })}
            blank={{ component: info.components[0] }}
            columns={[
              { key: 'component', label: 'Component', choices: info.components }, { key: 'name', label: 'Unit' },
              { key: 'start', label: 'First day', hint: 'YYYY-MM-DD' }, { key: 'end', label: 'Last day', hint: 'YYYY-MM-DD, this day included' },
              { key: 'share_out', label: 'Share out', hint: 'Above 0 to 1; blank = 1' },
              { key: 'source', label: 'Source', hint: 'placed, series and none are made anew by the next placement. Blank or any other text = your own row, kept.' },
            ]} />
          {info.schedule.length > 0 && <p className="chain-note">Clear the source of a row to keep it when maintenance is placed again.</p>}
          <RowsEditor title="Limits" rows={info.rules} busy={off} onSave={(rules) => onSave({ rules })} blank={{ rule: info.ruleKinds[0] }}
            columns={[
              { key: 'rule', label: 'Limit', choices: info.ruleKinds }, { key: 'column', label: 'Column', hint: 'Which units: a column such as carrier or bus. Blank = all units' },
              { key: 'values', label: 'Values', hint: 'Values of that column, comma separated' }, { key: 'per', label: 'Per', hint: 'One limit for each value of this column' },
              { key: 'max_units', label: 'Most units' }, { key: 'max_mw', label: 'Most MW' }, { key: 'min_days', label: 'Days between' },
              { key: 'start', label: 'From', hint: 'MM-DD (every year) or YYYY-MM-DD' }, { key: 'end', label: 'To' },
            ]} />
          <p className="chain-note">
            group and crew: most units or MW out at once. gap: days between two outages of one unit. allowed and excluded: periods, from
            and to. Outages you typed count in every limit.
          </p>
        </>
      )}
      {settings}
    </section>
  );
}
