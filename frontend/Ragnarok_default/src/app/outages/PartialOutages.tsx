/**
 * Partial outages — a third state for units that can fail: partly out for a share of the time. The rows are three columns of
 * the generators and links sheets, so they are saved with the model. The backend checks them.
 */
import React from 'react';
import { getPartialOutages, type SheetRow } from 'structure/stages/chain/api';
import { RowsEditor } from './Maintenance';

const COMPONENTS = ['generators', 'links'];

export function PartialOutages({ version, busy, onSave }: {
  /** Changes when the workbook changed: the rows are read again. */
  version: unknown;
  busy: boolean;
  onSave: (rows: SheetRow[]) => Promise<void>;
}) {
  const [rows, setRows] = React.useState<SheetRow[] | null>(null);
  const [problem, setProblem] = React.useState<string | null>(null);
  React.useEffect(() => {
    let live = true;
    getPartialOutages().then(
      (next) => { if (live) { setRows(next.rows); setProblem(next.problem); } },
      (e: Error) => { if (live) setProblem(e.message); },
    );
    return () => { live = false; };
  }, [version]);
  return (
    <section className="chain-section">
      {rows && (
        <RowsEditor title="Partial outages" rows={rows} busy={busy} onSave={(next) => void onSave(next)} blank={{ component: 'generators' }}
          columns={[
            { key: 'component', label: 'Component', choices: COMPONENTS }, { key: 'name', label: 'Unit' },
            { key: 'partial_outage_rate', label: 'Share of time partly out', hint: '0 to below 1; 0.05 = 5 %. Together with forced_outage_rate below 1. 0 switches it off.' },
            { key: 'partial_outage_capacity_pu', label: 'Capacity left', hint: 'Share of the capacity, above 0 and below 1' },
            { key: 'partial_outage_repair_hours', label: 'Mean length (h)', hint: 'Above 0. Blank = the mean time to repair of a full outage' },
          ]} />
      )}
      {problem && <p className="chain-error" role="alert">A run would stop. {problem}</p>}
      <p className="chain-note">
        A unit that can fail is up, partly out or out. Used wherever outages are sampled: Forced outages and the reliability target of a chain, and the
        outage studies after a solve. The studies sample generators only. A unit without a row here is only up or out.
      </p>
    </section>
  );
}
