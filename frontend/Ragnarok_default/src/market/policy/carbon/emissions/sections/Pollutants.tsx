/**
 * Pollutants section: SOx, NOx, dust and others next to CO2 - emission factors, price, yearly limit and abatement equipment.
 *
 * The rows are three model sheets (saved with the project). This view edits a draft of them; Save sends all three to the server,
 * which refuses a wrong or contradictory row with its reason and then writes nothing. A factor left blank stays unknown: the run
 * names the generator as not counted.
 */
import React, { useMemo, useState } from 'react';
import { usePlaceDraft } from 'app/place/place';
import type { WorkbookModel } from 'app/types';
import { previewPollutants, savePollutantRules, type PollutantPreview, type PollutantRules, type RuleRow } from 'market/policy/carbon/emissions/api';
import { SectionTab, SectionTabs } from 'app/components/primitives';

export interface PollutantsSectionProps {
  model: WorkbookModel;
  /** Push the working model to the session / pull it back: the rows are read from and written to the session workbook. */
  onSessionSync?: () => Promise<void>;
  onSessionReload?: () => Promise<void>;
}

const SHEETS: Record<keyof PollutantRules, string> = {
  pollutants: 'RAGNAROK_Pollutants', factors: 'RAGNAROK_EmissionFactors', abatement: 'RAGNAROK_Abatement',
};
export const UNITS = ['g', 'kg', 't'].flatMap((mass) => ['fuel', 'electric'].map((basis) => `${mass}/MWh_${basis}`));

interface Column {
  key: string;
  label: string;
  hint?: string;
  number?: boolean;
  /** Names a datalist or, with `closed`, the only choices. */
  choices?: 'pollutant' | 'carrier' | 'generator' | 'unit';
  closed?: boolean;
}

const TABLES: { list: keyof PollutantRules; title: string; about: string; add: string; columns: Column[] }[] = [
  {
    list: 'pollutants', title: 'Pollutants', add: 'Add pollutant',
    about: 'One row per pollutant. For a price or limit that changes, add a row for each year it changes in. A blank price charges nothing, a blank limit limits nothing.',
    columns: [
      { key: 'name', label: 'Name', hint: 'For example SOx, NOx, dust. CO2 has its own section.' },
      { key: 'year', label: 'From year', hint: 'The row holds from this year on. Blank: always.', number: true },
      { key: 'price', label: 'Price (currency/t)', number: true },
      { key: 'limit', label: 'Limit (t/year)', hint: 'All generators together. A shorter run gets hours / 8760 of it.', number: true },
    ],
  },
  {
    list: 'factors', title: 'Emission factors', add: 'Add factor',
    about: 'Emission before abatement equipment. State a carrier or one generator; the value of a generator replaces that of its carrier. The app has no built-in factors: a generator without one is listed as not counted.',
    columns: [
      { key: 'pollutant', label: 'Pollutant', choices: 'pollutant' },
      { key: 'carrier', label: 'Carrier', choices: 'carrier' },
      { key: 'generator', label: 'or generator', choices: 'generator' },
      { key: 'factor', label: 'Factor', number: true },
      { key: 'unit', label: 'Unit', hint: 'Per MWh of fuel (divided by the efficiency) or per MWh of electricity.', choices: 'unit', closed: true },
    ],
  },
  {
    list: 'abatement', title: 'Abatement equipment', add: 'Add equipment',
    about: 'One row per equipment, target and pollutant. The equipment always runs. Its efficiency loss also raises CO2 and the fuel cost of the Fuel costs module, but not a marginal cost typed in the workbook.',
    columns: [
      { key: 'equipment', label: 'Equipment', hint: 'For example scrubber, SCR, filter.' },
      { key: 'carrier', label: 'Carrier', choices: 'carrier' },
      { key: 'generator', label: 'or generator', choices: 'generator' },
      { key: 'pollutant', label: 'Removes', choices: 'pollutant' },
      { key: 'removal', label: 'Removal (0-1)', hint: '0.9 removes 90 %.', number: true },
      { key: 'variable_cost', label: 'Variable cost (currency/MWh)', hint: 'Per MWh of electricity.', number: true },
      { key: 'efficiency_loss', label: 'Efficiency loss (0-1)', hint: '0.02: 2 % less electricity from the same fuel.', number: true },
    ],
  },
];

type Draft = Record<keyof PollutantRules, Record<string, string>[]>;

const text = (v: unknown): string => (v === null || v === undefined ? '' : String(v));
const names = (rows: unknown): string[] =>
  ((rows ?? []) as Array<{ name?: unknown }>).map((r) => text(r.name)).filter(Boolean);

function draftOf(model: WorkbookModel): Draft {
  const out = {} as Draft;
  for (const { list, columns } of TABLES) {
    out[list] = (model[SHEETS[list]] ?? []).map((r) => Object.fromEntries(columns.map((c) => [c.key, text(r[c.key])])));
  }
  return out;
}

/** The rows to send: blank cells and rows are left out, numbers are numbers, and a text in a number cell stays for the server to name. */
export function rulesOf(draft: Draft): PollutantRules {
  const out = {} as PollutantRules;
  for (const { list, columns } of TABLES) {
    out[list] = draft[list].map((r) => {
      const row: RuleRow = {};
      for (const c of columns) {
        const cell = r[c.key]?.trim() ?? '';
        if (cell) row[c.key] = c.number && Number.isFinite(Number(cell)) ? Number(cell) : cell;
      }
      return row;
    }).filter((r) => Object.keys(r).length > 0);
  }
  return out;
}

const fmt = (v: number): string => v.toLocaleString(undefined, { maximumSignificantDigits: 4 });

function RuleTable({ table, rows, choices, onChange }: {
  table: (typeof TABLES)[number];
  rows: Record<string, string>[];
  choices: Record<NonNullable<Column['choices']>, string[]>;
  onChange: (rows: Record<string, string>[]) => void;
}) {
  const set = (i: number, key: string, value: string) => onChange(rows.map((r, k) => (k === i ? { ...r, [key]: value } : r)));
  return (
    <div data-rules={table.list}>
      <header className="constraints-workspace-section-header"><h3>{table.title}</h3><p>{table.about}</p></header>
      {rows.length > 0 && (
        <div className="rows-scroll">
          <table className="sg-table">
            <thead><tr>{table.columns.map((c) => <th key={c.key} title={c.hint}>{c.label}</th>)}<th /></tr></thead>
            <tbody>
              {rows.map((r, i) => (
                <tr key={i}>
                  {table.columns.map((c) => {
                    const label = `${c.label}, row ${i + 1}`;
                    const value = r[c.key] ?? '';
                    return (
                      <td key={c.key}>
                        {c.closed && c.choices ? (
                          <select className="sg-select" aria-label={label} value={value} onChange={(e) => set(i, c.key, e.target.value)}>
                            {!choices[c.choices].includes(value) && <option value={value}>{value || 'Pick a unit'}</option>}
                            {choices[c.choices].map((u) => <option key={u} value={u}>{u}</option>)}
                          </select>
                        ) : (
                          <input
                            className={c.number ? 'sg-num-input' : 'sg-text-input'} inputMode={c.number ? 'decimal' : undefined} aria-label={label}
                            title={c.hint} list={c.choices ? `pollutants-${c.choices}` : undefined} value={value}
                            onChange={(e) => set(i, c.key, e.target.value)}
                          />
                        )}
                      </td>
                    );
                  })}
                  <td><button type="button" className="tb-btn tb-btn--muted" onClick={() => onChange(rows.filter((_, k) => k !== i))}>Remove</button></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <div className="forge-actions">
        <button type="button" className="tb-btn" onClick={() => onChange([...rows, {}])}>{table.add}</button>
      </div>
    </div>
  );
}

export function PollutantsSection({ model, onSessionSync, onSessionReload }: PollutantsSectionProps) {
  const stored = useMemo(() => draftOf(model), [model]);
  const storedKey = JSON.stringify(rulesOf(stored));
  // `from` is the workbook the draft was made of: when the sheets change elsewhere (an import, a tool), the draft starts again from them.
  const [edited, setEdited] = useState<{ from: string; draft: Draft } | null>(null);
  const draft = edited?.from === storedKey ? edited.draft : stored;
  const changed = JSON.stringify(rulesOf(draft)) !== storedKey;
  const unsaved = (list: keyof PollutantRules) => JSON.stringify(rulesOf(draft)[list]) !== JSON.stringify(rulesOf(stored)[list]);
  const [preview, setPreview] = useState<PollutantPreview | null>(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const choices = {
    pollutant: Array.from(new Set(draft.pollutants.map((r) => r.name?.trim() ?? '').filter(Boolean))),
    carrier: names(model.carriers), generator: names(model.generators), unit: UNITS,
  };

  const run = async (job: () => Promise<void>) => {
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      await onSessionSync?.();
      await job();
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Pollutants failed');
    } finally {
      setBusy(false);
    }
  };
  const save = () => run(async () => {
    await savePollutantRules(rulesOf(draft));
    await onSessionReload?.();
    setPreview(null);
    setMessage('Saved in the project.');
  });
  usePlaceDraft(changed, save);
  const check = () => run(async () => setPreview(await previewPollutants()));

  return (
    <section className="constraints-workspace-section" data-tour="pollutants">
      <header className="constraints-workspace-section-header">
        <h3>SOx, NOx, dust and other pollutants</h3>
        <p>
          A price adds to the cost of each MWh, a limit holds for each year, as for CO2, and a run reports the emissions, their cost and
          the shadow price of each limit. Only generators are counted. CO2 stays in Carbon price and in the constraints.
        </p>
      </header>
      <SectionTabs id="pollutants" label="Pollutants">
        {TABLES.map((table) => (
          <SectionTab key={table.list} id={table.list} label={table.title} problem={unsaved(table.list) && 'These rows are not saved yet. A run uses the saved rows.'}>
            <RuleTable
              table={table} rows={draft[table.list]} choices={choices}
              onChange={(rows) => setEdited({ from: storedKey, draft: { ...draft, [table.list]: rows } })}
            />
          </SectionTab>
        ))}
      </SectionTabs>
      {(['pollutant', 'carrier', 'generator'] as const).map((k) => (
        <datalist key={k} id={`pollutants-${k}`}>{choices[k].map((n) => <option key={n} value={n} />)}</datalist>
      ))}
      <div className="forge-actions">
        <button type="button" className="run-button" disabled={busy || !changed} onClick={() => void save()}>Save</button>
        <button type="button" className="tb-btn" disabled={busy || changed} onClick={() => void check()}>Show what a run uses</button>
        {changed && <button type="button" className="tb-btn tb-btn--muted" disabled={busy} onClick={() => setEdited(null)}>Undo changes</button>}
      </div>
      {error && <p className="sg-setting-hint" role="alert">{error}</p>}
      {message && <p className="sg-setting-hint" role="status">{message}</p>}
      {preview && !changed && (
        <div data-preview="pollutants">
          {preview.pollutants.map((p) => (
            <div key={p.name}>
              <h4>{p.name}</h4>
              {p.horizonLimits.map((l) => <p key={l.name} className="sg-setting-hint">{l.name}: {fmt(l.tonnes)} t for the hours of the model</p>)}
              {p.notCounted.length > 0 && <p className="sg-setting-hint">Not counted, no factor given: {p.notCounted.join(', ')}</p>}
              {p.generators.length > 0 && (
                <div className="rows-scroll">
                  <table className="sg-table">
                    <thead><tr>
                      <th>Generator</th><th>Carrier</th>
                      <th className="sg-table__num">Emitted (kg/MWh electricity)</th><th className="sg-table__num">Removed (kg/MWh electricity)</th>
                    </tr></thead>
                    <tbody>
                      {p.generators.map((g) => (
                        <tr key={g.name}>
                          <td>{g.name}</td><td>{g.carrier}</td>
                          <td className="sg-table__num">{fmt(g.kgPerMwh)}</td><td className="sg-table__num">{fmt(g.removedKgPerMwh)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          ))}
          {preview.notes.filter((n) => n.startsWith('Abatement')).map((n) => <p key={n} className="sg-setting-hint">{n}</p>)}
        </div>
      )}
    </section>
  );
}
