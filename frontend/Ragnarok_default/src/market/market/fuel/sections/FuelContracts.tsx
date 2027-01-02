/**
 * Fuel contracts section: a yearly quantity at a contract price, and a quantity that is paid for even when it is not used (take-or-pay).
 *
 * The rows are the model sheet RAGNAROK_FuelContracts (saved with the project). This view edits a draft; Save sends the whole sheet to the
 * server, which refuses a wrong or contradictory row with its reason and then writes nothing.
 */
import React, { useMemo, useState } from 'react';
import { usePlaceDraft } from 'app/place/place';
import type { WorkbookModel } from 'app/types';
import { checkFuelContracts, saveFuelContracts, type ContractRow, type FuelContractsState } from 'market/market/fuel/api';

export interface FuelContractsSectionProps {
  model: WorkbookModel;
  /** Push the working model to the session / pull it back: the rows are read from and written to the session workbook. */
  onSessionSync?: () => Promise<void>;
  onSessionReload?: () => Promise<void>;
}

const SHEET = 'RAGNAROK_FuelContracts';

const COLUMNS: { key: string; label: string; hint?: string; number?: boolean }[] = [
  { key: 'name', label: 'Contract', hint: 'A second row with the same name continues it in other years.' },
  { key: 'carrier', label: 'Fuel', hint: 'The carrier. It needs a market price.' },
  { key: 'from_year', label: 'From year', hint: 'Blank: always.', number: true },
  { key: 'to_year', label: 'To year', hint: 'The last year it holds in. Blank: no end.', number: true },
  { key: 'price', label: 'Price (currency/MWh fuel)', number: true },
  { key: 'transport', label: 'Transport (currency/MWh fuel)', hint: 'Added to the price of the fuel taken.', number: true },
  { key: 'quantity', label: 'Quantity (MWh fuel/year)', hint: 'The most it delivers. Blank: no maximum.', number: true },
  { key: 'take_or_pay', label: 'Take-or-pay (MWh fuel/year)', hint: 'Paid for even when it is not used. Blank: none.', number: true },
  { key: 'unused_price', label: 'Unused price (currency/MWh fuel)', hint: 'For what stays below take-or-pay. Blank: the contract price.', number: true },
];
const BEYOND = [{ value: '', label: 'Market price' }, { value: 'none', label: 'No more fuel' }];

type Draft = Record<string, string>[];

const text = (v: unknown): string => (v === null || v === undefined ? '' : String(v));

function draftOf(model: WorkbookModel): Draft {
  return (model[SHEET] ?? []).map((r) => ({
    ...Object.fromEntries(COLUMNS.map((c) => [c.key, text(r[c.key])])),
    beyond: text(r.beyond) === 'spot' ? '' : text(r.beyond),
  }));
}

/** The rows to send: blank cells and rows are left out, numbers are numbers, and a text in a number cell stays for the server to name. */
export function contractsOf(draft: Draft): ContractRow[] {
  return draft.map((r) => {
    const row: ContractRow = {};
    for (const c of COLUMNS) {
      const cell = r[c.key]?.trim() ?? '';
      if (cell) row[c.key] = c.number && Number.isFinite(Number(cell)) ? Number(cell) : cell;
    }
    if (r.beyond) row.beyond = r.beyond;
    return row;
  }).filter((r) => Object.keys(r).length > 0);
}

const fmt = (v: number | null): string => (v === null ? '—' : v.toLocaleString(undefined, { maximumSignificantDigits: 6 }));

export function FuelContractsSection({ model, onSessionSync, onSessionReload }: FuelContractsSectionProps) {
  const stored = useMemo(() => draftOf(model), [model]);
  const storedKey = JSON.stringify(contractsOf(stored));
  // `from` is the workbook the draft was made of: when the sheet changes elsewhere (an import, a tool), the draft starts again from it.
  const [edited, setEdited] = useState<{ from: string; draft: Draft } | null>(null);
  const draft = edited?.from === storedKey ? edited.draft : stored;
  const changed = JSON.stringify(contractsOf(draft)) !== storedKey;
  const [checked, setChecked] = useState<FuelContractsState | null>(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const carriers = ((model.carriers ?? []) as Array<{ name?: unknown }>).map((r) => text(r.name)).filter(Boolean);

  const change = (rows: Draft) => setEdited({ from: storedKey, draft: rows });
  const set = (i: number, key: string, value: string) => change(draft.map((r, k) => (k === i ? { ...r, [key]: value } : r)));

  const run = async (job: () => Promise<void>) => {
    setBusy(true);
    setError(null);
    setMessage(null);
    setChecked(null);
    try {
      await onSessionSync?.();
      await job();
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Fuel contracts failed');
    } finally {
      setBusy(false);
    }
  };
  const save = () => run(async () => {
    await saveFuelContracts(contractsOf(draft));
    await onSessionReload?.();
    setMessage('Saved in the project.');
  });
  usePlaceDraft(changed, save);
  const check = () => run(async () => {
    const found = await checkFuelContracts();
    if (found.problem) setError(found.problem);
    else setChecked(found);
  });

  return (
    <section className="constraints-workspace-section" data-tour="fuel-contracts">
      <header className="constraints-workspace-section-header">
        <h3>Fuel contracts and take-or-pay</h3>
        <p>
          The run decides how much fuel comes from each contract. Unused take-or-pay fuel is paid for once per year. Several contracts of one
          fuel state a price by quantity: the cheapest is used first. Quantities are per calendar year; a shorter run gets hours / 8760 of them.
        </p>
      </header>
      {draft.length > 0 && (
        <div className="rows-scroll">
          <table className="sg-table">
            <thead><tr>
              {COLUMNS.map((c) => <th key={c.key} title={c.hint}>{c.label}</th>)}
              <th title="The same for every contract of a fuel in a year.">Beyond the contracts</th><th />
            </tr></thead>
            <tbody>
              {draft.map((r, i) => (
                <tr key={i}>
                  {COLUMNS.map((c) => (
                    <td key={c.key}>
                      <input
                        className={c.number ? 'sg-num-input' : 'sg-text-input'} inputMode={c.number ? 'decimal' : undefined}
                        aria-label={`${c.label}, row ${i + 1}`} title={c.hint} list={c.key === 'carrier' ? 'fuel-contract-carriers' : undefined}
                        value={r[c.key] ?? ''} onChange={(e) => set(i, c.key, e.target.value)}
                      />
                    </td>
                  ))}
                  <td>
                    <select className="sg-select" aria-label={`Beyond the contracts, row ${i + 1}`} value={r.beyond ?? ''} onChange={(e) => set(i, 'beyond', e.target.value)}>
                      {!BEYOND.some((b) => b.value === (r.beyond ?? '')) && <option value={r.beyond}>{r.beyond}</option>}
                      {BEYOND.map((b) => <option key={b.value} value={b.value}>{b.label}</option>)}
                    </select>
                  </td>
                  <td><button type="button" className="tb-btn tb-btn--muted" onClick={() => change(draft.filter((_, k) => k !== i))}>Remove</button></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <datalist id="fuel-contract-carriers">{carriers.map((n) => <option key={n} value={n} />)}</datalist>
      <div className="forge-actions">
        <button type="button" className="tb-btn" onClick={() => change([...draft, {}])}>Add contract</button>
        <button type="button" className="run-button" disabled={busy || !changed} onClick={() => void save()}>Save</button>
        <button type="button" className="tb-btn" disabled={busy || changed} onClick={() => void check()}>Show what a run uses</button>
        {changed && <button type="button" className="tb-btn tb-btn--muted" disabled={busy} onClick={() => setEdited(null)}>Undo changes</button>}
      </div>
      {error && <p className="sg-setting-hint" role="alert">{error}</p>}
      {message && <p className="sg-setting-hint" role="status">{message}</p>}
      {checked && !changed && (
        <div data-preview="fuel-contracts">
          <table className="sg-table">
            <thead><tr>
              <th>Contract</th><th>Fuel</th><th>Year</th><th className="sg-table__num">Quantity (MWh fuel)</th><th className="sg-table__num">Take-or-pay (MWh fuel)</th>
            </tr></thead>
            <tbody>
              {(checked.quantities ?? []).map((q) => (
                <tr key={`${q.name}:${q.year ?? ''}`}>
                  <td>{q.name}</td><td>{q.carrier}</td><td>{q.year ?? '—'}</td>
                  <td className="sg-table__num">{fmt(q.quantity)}</td><td className="sg-table__num">{fmt(q.takeOrPay)}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="sg-setting-hint">For the hours the model has in each year.</p>
        </div>
      )}
    </section>
  );
}
