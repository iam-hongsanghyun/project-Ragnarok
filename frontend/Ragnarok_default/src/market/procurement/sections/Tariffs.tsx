/** Tariffs: a list, and the open one by its parts: energy lines with tiers and their sum by hour, demand charge, fixed part and levies. */
import React, { useState } from 'react';
import { SectionTab, SectionTabs } from 'app/components/primitives';
import { usePersistedState } from 'app/hooks/usePersistedState';
import { usePlace } from 'app/place/place';
import type { TariffDay } from '../api';
import {
  ACTIVE, daysText, demandFields, ENERGY, ENERGY_COLUMNS, FIXED_COLUMNS, freeName, LEVY_COLUMNS, LINE_YEARS, monthsText, setDemand, SHEETS, showsYears, SITE_OF, TARIFF_GROUP, TIER_COLUMNS, yearsOf, yearsText, type Draft, type Field,
} from '../logic/tables';
import { useTable, type TableProps } from '../useTable';
import { Cell, CellMark, Fields, Header, ModelledYears, NameList, SaveBar, Suggestions } from './Parts';

const num = (v: number): string => v.toLocaleString(undefined, { maximumSignificantDigits: 6 });
const partOf = (r: Draft) => (r.part ?? '').toLowerCase();
const OTHER_PARTS = ['demand', 'fixed', 'levy'];
const isTier = (r: Draft) => Boolean(r.from_mwh || r.to_mwh);

/** One row for the days that are alike, one column for each hour. An hour without a price and one with several lines are marked. */
export function ByHour({ days }: { days: TariffDay[] }) {
  const gaps = days.some((d) => d.hours.some((p) => p === null));
  const sums = days.some((d) => d.lines.some((n) => n > 1));
  const years = days.some((d) => d.years);
  return (
    <>
      <div className="rows-scroll">
        <table className="sg-table" data-table="tariff-by-hour">
          <thead><tr>{years && <th>Years</th>}<th>Months</th><th>Days</th>{Array.from({ length: 24 }, (_, h) => <th key={h} className="sg-table__num">{h}</th>)}</tr></thead>
          <tbody>
            {days.map((d, i) => (
              <tr key={i}>
                {years && <td>{d.years ? yearsText(d.years) : 'all'}</td>}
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
      {years && <p className="sg-setting-hint">A price that changes each year is shown for the first of the years of its row, or as entered where there is no first year.</p>}
      {sums && <p className="sg-setting-hint">A number in brackets: so many lines hold in that hour, and their prices add up.</p>}
    </>
  );
}

function Lines({ label, rows, base, columns, onSet, onAdd, onRemove }: {
  label: string; rows: { row: Draft; at: number }[]; base?: (Draft | null)[]; columns: Field[]; onSet: (at: number, key: string, value: string) => void; onAdd: () => void; onRemove: (at: number) => void;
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
                  {columns.map((c) => <td key={c.key}><Cell field={c} label={`${c.label}, ${label} line ${i + 1}`} value={row[c.key] ?? ''} onChange={(v) => onSet(at, c.key, v)} /><CellMark field={c} label={`${c.label}, ${label} line ${i + 1}`} row={row} base={base?.[at]} onChange={(v) => onSet(at, c.key, v)} /></td>)}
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

/** A demand line is a group of fields, for which of them are needed depends on its basis. */
function DemandLines({ rows, base, onRow, onAdd, onRemove }: {
  rows: { row: Draft; at: number }[]; base?: (Draft | null)[]; onRow: (at: number, row: Draft) => void; onAdd: () => void; onRemove: (at: number) => void;
}) {
  return (
    <>
      {rows.map(({ row, at }, i) => (
        <div key={at} role="group" aria-label={`Demand line ${i + 1}`}>
          <h4>{row.line || `Demand line ${i + 1}`}</h4>
          <Fields row={row} base={base?.[at]} fields={demandFields(row)} onChange={(k, v) => onRow(at, setDemand(row, k, v))} />
          <div className="forge-actions"><button type="button" className="tb-btn tb-btn--muted" onClick={() => onRemove(at)}>Remove demand line {i + 1}</button></div>
        </div>
      ))}
      <div className="forge-actions"><button type="button" className="tb-btn" onClick={onAdd}>Add demand line</button></div>
    </>
  );
}

/** The years of every line of a tariff, in one table. */
function LineYears({ rows, base, onSet }: { rows: { row: Draft; at: number }[]; base?: (Draft | null)[]; onSet: (at: number, key: string, value: string) => void }) {
  const count: Record<string, number> = {};
  return (
    <div className="rows-scroll">
      <table className="sg-table" data-table="tariff-years">
        <thead><tr><th>Line</th><th>Part</th><th>Price</th>{LINE_YEARS.map((c) => <th key={c.key} title={c.hint}>{c.label}</th>)}</tr></thead>
        <tbody>
          {rows.map(({ row, at }) => {
            const part = partOf(row) || 'energy';
            count[part] = (count[part] ?? 0) + 1;
            const name = row.line || `${part} ${count[part]}`;
            return <tr key={at}><td>{name}</td><td>{part}</td><td>{row.price ?? ''}</td>{LINE_YEARS.map((c) => <td key={c.key}><Cell field={c} label={`${c.label}, ${name}`} value={row[c.key] ?? ''} onChange={(v) => onSet(at, c.key, v)} /><CellMark field={c} label={`${c.label}, ${name}`} row={row} base={base?.[at]} onChange={(v) => onSet(at, c.key, v)} /></td>)}</tr>;
          })}
        </tbody>
      </table>
    </div>
  );
}

export function TariffsSection(props: TableProps) {
  const table = useTable('tariffs', props);
  const { draft, change, changed, names } = table;
  const [at, setAt] = usePersistedState<number>('ui:procurement:tariff', 0);
  const [tiersAsked, setTiersAsked] = useState<string | null>(null);
  const open = Math.min(Math.max(at, 0), names.length - 1);
  const name = names[open];
  const mine = draft.map((row, i) => ({ row, at: i })).filter(({ row }) => (row.tariff ?? '') === name);
  const site = mine[0]?.row.site ?? '';
  const energy = mine.find(({ row }) => row.energy)?.row.energy ?? '';
  const group = mine.find(({ row }) => row.choose_one)?.row.choose_one ?? '';
  const active = mine.find(({ row }) => row.active)?.row.active ?? '';
  // what is stated once for the whole tariff, as the project has it
  const { inCase } = usePlace();
  const baseLines = table.base?.rows.filter((r) => (r.tariff ?? '') === name) ?? [];
  const first = (key: string) => baseLines.find((r) => r[key])?.[key] ?? '';
  const wholeBase = baseLines.length > 0 ? { tariff: name, site: first('site'), energy: first('energy'), choose_one: first('choose_one'), active: first('active') } : null;
  const tiers = tiersAsked === name || mine.some(({ row }) => isTier(row));
  const sites = (props.model[SHEETS.sites] ?? []).map((r) => String(r.site ?? ''));
  const set = (i: number, key: string, value: string) => change(draft.map((r, k) => (k === i ? { ...r, [key]: value } : r)));
  const setAll = (key: string, value: string) => change(draft.map((r) => ((r.tariff ?? '') === name ? { ...r, [key]: value } : r)));
  const add = (part: string) => change([...draft, { tariff: name, part, ...(site ? { site } : {}), ...(energy ? { energy } : {}), ...(group ? { choose_one: group } : {}), ...(active ? { active } : {}) }]);
  const remove = (i: number) => change(draft.filter((_, k) => k !== i));
  // a line whose part cannot be read stands with the energy lines, so that it is seen
  const of = (part: string) => mine.filter(({ row }) => partOf(row) === part || (part === 'energy' && !OTHER_PARTS.includes(partOf(row))));
  const lines = (part: string, label: string, columns: Field[]) => (
    <Lines
      label={label} columns={columns} rows={of(part)} base={table.base?.of}
      onSet={set} onAdd={() => add(part)} onRemove={remove}
    />
  );
  const days = name !== undefined ? table.stored?.tariffByHour[name] : undefined;
  return (
    <section className="constraints-workspace-section" data-tour="procurement-tariffs">
      <Header title="Tariffs">
        The retail tariff of the site, as prices for each hour. What no offer and no own equipment covers is bought under it. Where several could be chosen, they form a group, and the run takes the cheapest.
      </Header>
      <NameList
        label="Tariff" names={names} added={table.added} open={open} onOpen={setAt}
        onAdd={() => { change([...draft, { tariff: freeName('Tariff', names), part: 'energy' }]); setAt(names.length); }}
        onRemove={() => { change(draft.filter((r) => (r.tariff ?? '') !== name)); setAt(Math.max(open - 1, 0)); }}
      />
      {name === undefined && <p className="sg-setting-hint">No tariff. The site then lives on its offers and its own equipment.</p>}
      {name !== undefined && (
        <SectionTabs id="procurementTariffs" label={`Tariff ${name}`}>
          <SectionTab id="basics" label="Basics">
            <Fields
              row={{ tariff: name, site, energy, choose_one: group, active }} base={wholeBase} onChange={setAll}
              fields={[{ key: 'tariff', label: 'Name', blank: 'needed' }, { ...ENERGY, hint: 'A site can be under one tariff for each.' }, TARIFF_GROUP,
                ...(sites.length > 1 || site ? [{ ...SITE_OF, blank: sites.length > 1 ? 'needed' : SITE_OF.blank, options: sites.map((s): [string, string] => [s, s]) }] : []), ACTIVE]}
            />
          </SectionTab>
          <SectionTab id="energy" label="Energy price">
            <p className="sg-setting-hint">Each line has a price for the months, days and hours it holds in. Lines that hold in the same hour add up.</p>
            {lines('energy', 'energy', tiers ? [...ENERGY_COLUMNS, ...TIER_COLUMNS] : ENERGY_COLUMNS)}
            {tiers
              ? <p className="sg-setting-hint">Tiers: lines of the same months, days and hours are one set. They begin at 0, follow each other without a gap, and the last has no end. A month that is only partly in the run has that part of each tier.</p>
              : <div className="forge-actions"><button type="button" className="tb-btn tb-btn--muted" onClick={() => setTiersAsked(name)}>Use tiers by monthly quantity</button></div>}
            <h4>Price by hour of the day (currency/MWh)</h4>
            {mine.some(({ row }) => isTier(row)) && <p className="sg-setting-hint">Of tiers, the lowest is shown: the price of the first MWh of a month.</p>}
            {changed && <p className="sg-setting-hint">{inCase ? 'The sum of the changed lines is shown when you come back to this page.' : 'Save to see the sum of the changed lines.'}</p>}
            {!changed && days && days.length > 0 && <ByHour days={days} />}
          </SectionTab>
          <SectionTab id="demand" label="Demand charge">
            <p className="sg-setting-hint">Paid for the highest power, by month. A month that is only partly in the run is charged for that part.</p>
            <DemandLines rows={of('demand')} base={table.base?.of} onRow={(i, row) => change(draft.map((r, k) => (k === i ? row : r)))} onAdd={() => add('demand')} onRemove={remove} />
          </SectionTab>
          <SectionTab id="fixed" label="Fixed part">
            <p className="sg-setting-hint">Paid by the month, whatever is bought.</p>
            {lines('fixed', 'fixed', FIXED_COLUMNS)}
          </SectionTab>
          <SectionTab id="levies" label="Levies">
            <p className="sg-setting-hint">A share of other lines of this tariff, such as a tax or a fund.</p>
            {lines('levy', 'levy', LEVY_COLUMNS)}
          </SectionTab>
          {showsYears(props.pathwayConfig, draft) && (
            <SectionTab id="years" label="Years">
              <ModelledYears years={yearsOf(props.pathwayConfig)} />
              <p className="sg-setting-hint">A line with no years holds in all of them. For a new price from a year on, end the old line and add one in its part. Each modelled year needs an energy line.</p>
              <LineYears rows={mine} base={table.base?.of} onSet={set} />
            </SectionTab>
          )}
        </SectionTabs>
      )}
      <Suggestions model={props.model} series={[]} groups={draft.map((r) => r.choose_one ?? '')} />
      <SaveBar table={table} about={SHEETS.tariffs} />
    </section>
  );
}
