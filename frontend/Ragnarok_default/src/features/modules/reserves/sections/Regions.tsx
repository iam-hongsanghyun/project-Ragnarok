/**
 * A reserve product by region: the column of the buses sheet that names the regions, what differs in a region, and how much reserve may be held in
 * other regions. Used for product 1 and for every further product.
 */
import React from 'react';
import { GridRow, ReserveConfig, ReserveRegion, ReserveSharing, WorkbookModel } from 'lib/types';

export type RegionFields = Pick<ReserveConfig, 'regionColumn' | 'regions' | 'regionSharing'>;

const blank = (value: unknown) => value == null || String(value).trim() === '';

/** Columns of the buses sheet that have a value. */
export function regionColumns(buses: GridRow[] | undefined): string[] {
  return Array.from(new Set((buses ?? []).flatMap((row) => Object.keys(row).filter((k) => k !== 'name' && !blank(row[k])))));
}

/** The regions a column names, as the backend reads them. */
export function regionNames(buses: GridRow[] | undefined, column: string): string[] {
  return Array.from(new Set((buses ?? []).filter((row) => !blank(row[column])).map((row) => String(row[column]).trim()))).sort();
}

/** `rows` with `patch` in the row of `region`; a row that states nothing is left out. */
export function setRegion(rows: ReserveRegion[], region: string, patch: Partial<ReserveRegion>): ReserveRegion[] {
  const have = rows.find((r) => r.region === region);
  const next = { ...(have ?? { region }), ...patch };
  const kept = Object.entries(next).some(([key, value]) => key !== 'region' && !blank(value));
  if (!have) return kept ? [...rows, next] : rows;
  return rows.flatMap((r) => (r !== have ? [r] : kept ? [next] : []));
}

function Cell({ label, value, percent = false, placeholder, onChange }: {
  label: string; value: number | null | undefined; percent?: boolean; placeholder: string; onChange: (value: number | null) => void;
}) {
  const shown = value == null ? '' : percent ? Number((value * 100).toPrecision(12)) : value;
  return (
    <td>
      <input type="number" className="sg-number-input" style={{ width: '6.5rem' }} aria-label={label} min={0} step="any" placeholder={placeholder} value={shown}
        onChange={(e) => onChange(e.target.value === '' ? null : Number(e.target.value) / (percent ? 100 : 1))} />
    </td>
  );
}

function Choices({ label, value, options, onChange }: { label: string; value: string; options: [string, string][]; onChange: (value: string) => void }) {
  return (
    <select className="sg-number-input" style={{ width: 'auto' }} aria-label={label} value={value} onChange={(e) => onChange(e.target.value)}>
      {options.map(([key, text]) => <option key={key} value={key}>{text}</option>)}
    </select>
  );
}

export function ReserveRegions({ value, buses, down = false, of = (label) => label, onChange }: {
  value: RegionFields;
  buses: WorkbookModel['buses'] | undefined;
  /** A downward product: it has no largest unit. */
  down?: boolean;
  /** Label of a field; further products add their number. */
  of?: (label: string) => string;
  onChange: (patch: RegionFields) => void;
}) {
  const column = value.regionColumn?.trim() ?? '';
  const rows = value.regions ?? [];
  const sharing = value.regionSharing ?? [];
  const inModel = column ? regionNames(buses, column) : [];
  const names = Array.from(new Set([...inModel, ...rows.map((r) => r.region)]));
  const columns = Array.from(new Set([...regionColumns(buses), ...(column ? [column] : [])]));
  const without = column ? (buses ?? []).filter((row) => blank(row[column])).length : 0;
  const setShare = (at: number, patch: Partial<ReserveSharing>) => onChange({ regionSharing: sharing.map((s, i) => (i === at ? { ...s, ...patch } : s)) });
  const choices = (current: string | null | undefined): [string, string][] =>
    Array.from(new Set([...names, ...(blank(current) ? [] : [String(current)])])).map((n) => [n, n]);
  return (
    <>
      <div className="sg-setting-row">
        <label className="sg-setting-label">Requirement for</label>
        <Choices label={of('Region column')} value={column} options={[['', 'the whole system'], ...columns.map((c): [string, string] => [c, `each region: buses column ${c}`])]}
          onChange={(next) => onChange(next ? { regionColumn: next, ...(next === column ? {} : { regions: [], regionSharing: [] }) }
            : { regionColumn: undefined, regions: undefined, regionSharing: undefined })} />
        <p className="sg-setting-hint">
          {column
            ? 'Every region has a requirement and a price of its own, from the load, the units and the wind and solar at its buses. Units, storage and flexible demand there hold it. A MW held for this product counts for no other product, also not for one of the whole system.'
            : 'One requirement for all buses together, held anywhere. Choose a column of the buses sheet to state it by region.'}
        </p>
        {column && without > 0 && (
          <p className="sg-setting-hint" role="status">{without} bus(es) have no value in {column}. The run stops when an electric bus among them has a load or a unit.</p>
        )}
      </div>
      {column && (
        <div className="sg-setting-row">
          <label className="sg-setting-label">{of('Regions')}</label>
          <table className="sg-table">
            <thead>
              <tr><th>Region</th><th>Requirement</th><th>MW</th><th>Demand (%)</th><th>Wind error (%)</th><th>Solar error (%)</th><th>Shortfall price</th></tr>
            </thead>
            <tbody>
              {names.map((name) => {
                const row: Partial<ReserveRegion> = rows.find((r) => r.region === name) ?? {};
                const set = (patch: Partial<ReserveRegion>) => onChange({ regions: setRegion(rows, name, patch) });
                const label = (what: string) => of(`${what}, ${name}`);
                return (
                  <tr key={name}>
                    <td>{name}{inModel.includes(name) ? '' : ' (no bus)'}</td>
                    <td>
                      <Choices label={label('Requirement')} value={row.requirementType ?? ''}
                        options={[['', 'as product'], ['none', 'None'], ['fixed', 'Fixed MW'], ['fraction', 'Fraction of demand'],
                          ...(down ? [] : [['largestUnit', 'Largest unit'], ['both', 'Fraction and largest unit']] as [string, string][])]}
                        onChange={(type) => set({ requirementType: (type || undefined) as ReserveRegion['requirementType'] })} />
                    </td>
                    <Cell label={label('MW')} value={row.requirementMw} placeholder="as product" onChange={(requirementMw) => set({ requirementMw })} />
                    <Cell label={label('Fraction of demand (%)')} percent value={row.fraction} placeholder="as product" onChange={(fraction) => set({ fraction })} />
                    <Cell label={label('Wind forecast error (%)')} percent value={row.windError} placeholder="as product" onChange={(windError) => set({ windError })} />
                    <Cell label={label('Solar forecast error (%)')} percent value={row.solarError} placeholder="as product" onChange={(solarError) => set({ solarError })} />
                    <Cell label={label('Shortfall price')} value={row.shortfallPrice} placeholder="as product" onChange={(shortfallPrice) => set({ shortfallPrice })} />
                  </tr>
                );
              })}
            </tbody>
          </table>
          <p className="sg-setting-hint">Blank = the value of the product. None = no requirement; units there may still hold reserve for other regions.</p>
        </div>
      )}
      {column && (
        <div className="sg-setting-row">
          <label className="sg-setting-label">{of('Sharing')}</label>
          {sharing.length > 0 && (
            <table className="sg-table">
              <thead><tr><th>For</th><th>Held in</th><th>Most MW</th><th /></tr></thead>
              <tbody>
                {sharing.map((s, i) => (
                  // eslint-disable-next-line react/no-array-index-key -- a row has no other identity while it is filled in
                  <tr key={i}>
                    <td><Choices label={of(`Sharing ${i + 1}, for`)} value={s.to} options={choices(s.to)} onChange={(to) => setShare(i, { to })} /></td>
                    <td>
                      <Choices label={of(`Sharing ${i + 1}, held in`)} value={s.from ?? ''} options={[['', 'all others together'], ...choices(s.from)]}
                        onChange={(from) => setShare(i, { from: from || null })} />
                    </td>
                    <Cell label={of(`Sharing ${i + 1}, most MW`)} value={s.mostMw} placeholder="none" onChange={(mostMw) => setShare(i, { mostMw })} />
                    <td>
                      <button type="button" className="tb-btn" aria-label={of(`Remove sharing ${i + 1}`)} onClick={() => onChange({ regionSharing: sharing.filter((_, k) => k !== i) })}>
                        Remove
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          <button type="button" className="tb-btn sg-solver-btn" disabled={!names.length} aria-label={of('Add sharing')}
            onClick={() => onChange({ regionSharing: [...sharing, { to: names[0], from: null, mostMw: null }] })}>
            Add sharing
          </button>
          <p className="sg-setting-hint">
            How much reserve for a region may be held in other regions. Without a row, or with a blank or 0 MW, a region holds all of its own. The free capacity of the lines between them is not
            checked: state what the lines allow.
          </p>
        </div>
      )}
    </>
  );
}
