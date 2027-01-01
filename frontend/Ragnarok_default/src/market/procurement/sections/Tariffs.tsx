/** Tariffs: a list, and the open one as its energy lines with their sum by hour, and its fixed lines. */
import React from 'react';
import { SectionTab, SectionTabs } from 'app/components/primitives';
import { usePersistedState } from 'app/hooks/usePersistedState';
import type { TariffDay } from '../api';
import { daysText, ENERGY_COLUMNS, FIXED_COLUMNS, freeName, monthsText, SHEETS, SITE_OF, type Draft, type Field } from '../logic/tables';
import { useTable, type TableProps } from '../useTable';
import { Cell, Fields, Header, NameList, SaveBar } from './Parts';

const num = (v: number): string => v.toLocaleString(undefined, { maximumSignificantDigits: 6 });
const partOf = (r: Draft) => (r.part ?? '').toLowerCase();

/** One row for the days that are alike, one column for each hour. An hour without a price and one with several lines are marked. */
export function ByHour({ days }: { days: TariffDay[] }) {
  const gaps = days.some((d) => d.hours.some((p) => p === null));
  const sums = days.some((d) => d.lines.some((n) => n > 1));
  return (
    <>
      <div className="rows-scroll">
        <table className="sg-table" data-table="tariff-by-hour">
          <thead><tr><th>Months</th><th>Days</th>{Array.from({ length: 24 }, (_, h) => <th key={h} className="sg-table__num">{h}</th>)}</tr></thead>
          <tbody>
            {days.map((d, i) => (
              <tr key={i}>
                <td>{monthsText(d.months)}</td><td>{daysText(d.days)}</td>
                {d.hours.map((p, h) => (
                  <td key={h} className="sg-table__num" title={p === null ? 'No line holds in this hour.' : d.lines[h] > 1 ? `Sum of ${d.lines[h]} lines.` : undefined}>
                    {p === null ? 'none' : `${num(p)}${d.lines[h] > 1 ? ` (${d.lines[h]})` : ''}`}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {gaps && <p className="sg-setting-hint" role="alert">No line holds in the hours marked "none". Power bought then has no price, so a run that reaches them is refused.</p>}
      {sums && <p className="sg-setting-hint">A number in brackets: so many lines hold in that hour, and their prices add up.</p>}
    </>
  );
}

function Lines({ label, rows, columns, onSet, onAdd, onRemove }: {
  label: string; rows: { row: Draft; at: number }[]; columns: Field[]; onSet: (at: number, key: string, value: string) => void; onAdd: () => void; onRemove: (at: number) => void;
}) {
  return (
    <>
      {rows.length > 0 && (
        <div className="rows-scroll">
          <table className="sg-table">
            <thead><tr>{columns.map((c) => <th key={c.key} title={c.hint}>{c.label}</th>)}<th /></tr></thead>
            <tbody>
              {rows.map(({ row, at }, i) => (
                <tr key={at}>
                  {columns.map((c) => <td key={c.key}><Cell field={c} label={`${c.label}, ${label} line ${i + 1}`} value={row[c.key] ?? ''} onChange={(v) => onSet(at, c.key, v)} /></td>)}
                  <td><button type="button" className="tb-btn tb-btn--muted" aria-label={`Remove ${label} line ${i + 1}`} onClick={() => onRemove(at)}>Remove</button></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <div className="forge-actions"><button type="button" className="tb-btn" onClick={onAdd}>Add {label} line</button></div>
    </>
  );
}

export function TariffsSection(props: TableProps) {
  const table = useTable('tariffs', props);
  const { draft, change, changed, names } = table;
  const [at, setAt] = usePersistedState<number>('ui:procurement:tariff', 0);
  const open = Math.min(Math.max(at, 0), names.length - 1);
  const name = names[open];
  const mine = draft.map((row, i) => ({ row, at: i })).filter(({ row }) => (row.tariff ?? '') === name);
  const site = mine[0]?.row.site ?? '';
  const sites = (props.model[SHEETS.sites] ?? []).map((r) => String(r.site ?? ''));
  const set = (i: number, key: string, value: string) => change(draft.map((r, k) => (k === i ? { ...r, [key]: value } : r)));
  const setAll = (key: string, value: string) => change(draft.map((r) => ((r.tariff ?? '') === name ? { ...r, [key]: value } : r)));
  const add = (part: string) => change([...draft, { tariff: name, part, ...(site ? { site } : {}) }]);
  const lines = (part: string, label: string, columns: Field[]) => (
    <Lines
      label={label} columns={columns} rows={mine.filter(({ row }) => partOf(row) === part || (part === 'energy' && partOf(row) !== 'fixed'))}
      onSet={set} onAdd={() => add(part)} onRemove={(i) => change(draft.filter((_, k) => k !== i))}
    />
  );
  const days = name !== undefined ? table.stored?.tariffByHour[name] : undefined;
  return (
    <section className="constraints-workspace-section" data-tour="procurement-tariffs">
      <Header title="Tariffs">
        The retail tariff of the site, as prices for each hour. What no offer and no own equipment covers is bought under it. One tariff for each site; a demand charge is not available yet.
      </Header>
      <NameList
        label="Tariff" names={names} open={open} onOpen={setAt}
        onAdd={() => { change([...draft, { tariff: freeName('Tariff', names), part: 'energy' }]); setAt(names.length); }}
        onRemove={() => { change(draft.filter((r) => (r.tariff ?? '') !== name)); setAt(Math.max(open - 1, 0)); }}
      />
      {name === undefined && <p className="sg-setting-hint">No tariff. The site then lives on its offers and its own equipment.</p>}
      {name !== undefined && (
        <SectionTabs id="procurementTariffs" label={`Tariff ${name}`}>
          <SectionTab id="basics" label="Basics">
            <Fields
              row={{ tariff: name, site }} onChange={setAll}
              fields={[{ key: 'tariff', label: 'Name', blank: 'needed' },
                ...(sites.length > 1 || site ? [{ ...SITE_OF, blank: sites.length > 1 ? 'needed' : SITE_OF.blank, options: sites.map((s): [string, string] => [s, s]) }] : [])]}
            />
          </SectionTab>
          <SectionTab id="energy" label="Energy price">
            <p className="sg-setting-hint">Each line has a price for the months, days and hours it holds in. Lines that hold in the same hour add up.</p>
            {lines('energy', 'energy', ENERGY_COLUMNS)}
            <h4>Price by hour of the day (currency/MWh)</h4>
            {changed && <p className="sg-setting-hint">Save to see the sum of the changed lines.</p>}
            {!changed && days && days.length > 0 && <ByHour days={days} />}
          </SectionTab>
          <SectionTab id="fixed" label="Fixed part">
            <p className="sg-setting-hint">Paid by the month, whatever is bought.</p>
            {lines('fixed', 'fixed', FIXED_COLUMNS)}
          </SectionTab>
        </SectionTabs>
      )}
      <SaveBar table={table} about={SHEETS.tariffs} />
    </section>
  );
}
