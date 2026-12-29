/**
 * Limits on new capacity (`RAGNAROK_SimBuildLimits`): the greatest total at a bus, in a region or everywhere, and what may begin in one year.
 * The server counts what stands and is decided, and checks a new row. No limit is filled in here.
 */
import React from 'react';
import { usePersistedState } from 'app/hooks/usePersistedState';
import type { MarketSettings } from 'market/structure/stages/market_clock/api';
import { Cell, isNumber } from 'market/market/rules/market_rules/Cell';
import { numberOf, removeRows, rowsOf, setCell, text, type OnEdit, type Sheets } from 'market/market/rules/market_rules/ruleEdits';
import { getLimits, planLimit, type CapacityLimits, type LimitKind, type LimitRow } from './api';

export const LIMITS = 'RAGNAROK_SimBuildLimits';
const READS = [LIMITS, 'RAGNAROK_SimProjects', 'RAGNAROK_SimMarket', 'RAGNAROK_Sim_state_assets', 'buses', 'generators', 'storage_units', 'links'];
const EMPTY = { applies_to: 'all', where: 'everywhere', bus: '', region: '', mw: '', from_year: '', to_year: '' };
const KINDS: { value: LimitKind; label: string }[] = [
  { value: 'total', label: 'Total at a place' }, { value: 'building', label: 'Begins in one year, by carrier' }, { value: 'connection', label: 'Begins in one year, by bus' },
];
const mw = (v: number | null) => (v === null ? '-' : v.toLocaleString('en-US', { maximumFractionDigits: 1 }));
const isYear = (typed: string) => (typed === '' || /^\d{4}$/.test(typed) ? null : `${typed} is not a year`);
const isMw = (typed: string) => isNumber()(typed) ?? (Number(typed) < 0 ? 'State 0 or more' : null);

interface Props {
  model: Sheets; onEdit: OnEdit; settings: MarketSettings; saved: () => Promise<unknown>;
  /** What one part shows: places of its rows in the sheet, from 1, and its carriers. Not stated: everything. */
  only?: { rows: readonly number[]; carriers: readonly string[] };
}

export function CapacityLimitsCard({ model, onEdit, settings, saved, only }: Props) {
  const [shown, setShown] = usePersistedState<{ year: string }>('ui:market:capacity-limits', { year: '' });
  const [found, setFound] = React.useState<CapacityLimits | null>(null);
  const [error, setError] = React.useState<string | null>(null);
  const year = /^\d{4}$/.test(shown.year) ? Number(shown.year) : settings.fromYear ?? null;
  const mine = found && only ? { ...found, rows: found.rows.filter((r) => only.rows.includes(r.row)), carriers: found.carriers.filter((c) => only.carriers.includes(c)) } : found;
  const rows = READS.map((sheet) => rowsOf(model, sheet));

  React.useEffect(() => {
    let live = true;
    saved().then(() => getLimits(year))
      .then((said) => { if (live) { setFound(said); setError(null); } })
      .catch((e: Error) => { if (live) setError(e.message); });
    return () => { live = false; };
  }, [year, ...rows]); // eslint-disable-line react-hooks/exhaustive-deps

  return (
    <>
      <p className="msim-note">
        A total counts what stands, is being built and waits. A plant leaves its place in the year it retires. All rows that fit are kept at once. No row means no limit.
      </p>
      <label className="msim-field"><span>Room in year</span>
        <input type="number" placeholder={String(settings.fromYear ?? '')} value={shown.year} onChange={(e) => setShown({ year: e.target.value })} />
      </label>
      {error && <p className="msim-error" role="alert">{error}</p>}
      {mine && mine.rows.length > 0 && <Rows found={mine} onEdit={onEdit} />}
      {mine && <NewLimit found={mine} onEdit={onEdit} saved={saved} />}
      {found && found.notes.length > 0 && <ul className="msim-list">{found.notes.map((n) => <li key={n}>{n}</li>)}</ul>}
    </>
  );
}

const whom = (r: LimitRow) => (text(r.applies_to) === 'all' ? (r.kind === 'connection' ? 'All buses' : 'All carriers') : text(r.applies_to));
const where = (r: LimitRow) => (r.kind !== 'total' ? '' : text(r.bus) ? `Bus ${text(r.bus)}` : text(r.region) ? `Region ${text(r.region)}` : 'Everywhere');

function Rows({ found, onEdit }: { found: CapacityLimits; onEdit: OnEdit }) {
  return (
    <div className="msim-scroll-x">
      <table className="msim-table" aria-label="Limits on new capacity">
        <thead>
          <tr>
            <th>Limit</th><th>For</th><th>Where</th><th>MW</th><th>From year</th><th>To year</th>
            <th className="num">Stands</th><th className="num">Being built</th><th className="num">Waits</th><th className="num">Left</th><th />
          </tr>
        </thead>
        <tbody>
          {found.rows.map((r) => {
            const cell = (column: 'mw' | 'from_year' | 'to_year', label: string, check: (v: string) => string | null) => (
              <Cell label={`Limit ${r.row}: ${label}`} value={text(r[column])} check={check} className="msim-short" onCommit={(v) => void onEdit(LIMITS, setCell(r.row - 1, column, numberOf(v)))} />
            );
            const later = r.year !== null && r.year !== found.year;
            return (
              <React.Fragment key={r.row}>
                <tr>
                  <td>{r.kind === 'total' ? 'Total' : 'Begins in one year'}</td><td>{whom(r)}</td>
                  <td>
                    {where(r)}
                    {r.kind !== 'total' && (
                      <select aria-label={`Limit ${r.row}: queue`} value={text(r.queue)} onChange={(e) => void onEdit(LIMITS, setCell(r.row - 1, 'queue', e.target.value || null))}
                        title="What happens behind a plant that does not fit in what is left of the year">
                        <option value="">in order (nothing stated)</option>
                        <option value="in_order">in order</option>
                        <option value="next_that_fits">the next that fits may go</option>
                      </select>
                    )}
                  </td>
                  <td>{cell('mw', 'MW', isMw)}</td><td>{cell('from_year', 'from year', isYear)}</td><td>{cell('to_year', 'to year', isYear)}</td>
                  <td className="num">{mw(r.standing)}</td><td className="num">{mw(r.building)}</td><td className="num">{mw(r.waiting)}</td>
                  <td className="num">{mw(r.left)}{later && ` (${r.year})`}</td>
                  <td className="msim-actions">
                    <button type="button" className="ghost-button sm" aria-label={`Remove limit ${r.row}`} onClick={() => void onEdit(LIMITS, removeRows([r.row - 1]))}>Remove</button>
                  </td>
                </tr>
                {(r.wrong ?? r.remark) && <tr><td colSpan={11} className="msim-wrong">{r.wrong ?? r.remark}</td></tr>}
              </React.Fragment>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function NewLimit({ found, onEdit, saved }: { found: CapacityLimits; onEdit: OnEdit; saved: Props['saved'] }) {
  const [kind, setKind] = React.useState<LimitKind>('total');
  const [draft, setDraft] = React.useState(EMPTY);
  const [error, setError] = React.useState<string | null>(null);
  const [busy, setBusy] = React.useState(false);
  const set = (more: Partial<typeof EMPTY>) => setDraft({ ...draft, ...more });
  const names = kind === 'connection' ? found.buses : found.carriers;
  const placed = kind !== 'total' || draft.where === 'everywhere' || (draft.where === 'bus' ? draft.bus : draft.region) !== '';
  const ready = placed && isMw(draft.mw) === null && isYear(draft.from_year) === null && isYear(draft.to_year) === null;

  const add = async () => {
    setBusy(true);
    try {
      await saved();
      const place = kind !== 'total' ? {} : draft.where === 'bus' ? { bus: draft.bus } : draft.where === 'region' ? { region: draft.region } : {};
      const plan = await planLimit({ kind, applies_to: draft.applies_to, ...place, mw: draft.mw, from_year: draft.from_year, to_year: draft.to_year });
      if (plan.ops.length) await onEdit(LIMITS, plan.ops);
      setDraft(EMPTY);
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };
  const choose = (label: string, value: string, options: readonly { value: string; label: string }[], onChange: (v: string) => void) => (
    <label className="msim-field"><span>{label}</span>
      <select value={value} onChange={(e) => onChange(e.target.value)}>{options.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}</select>
    </label>
  );
  const plain = (list: readonly string[], first: { value: string; label: string }) => [first, ...list.map((n) => ({ value: n, label: n }))];
  const field = (label: string, column: 'mw' | 'from_year' | 'to_year', placeholder = '') => (
    <label className="msim-field"><span>{label}</span><input placeholder={placeholder} value={draft[column]} onChange={(e) => set({ [column]: e.target.value.trim() })} /></label>
  );
  return (
    <>
      <div className="msim-row">
        {choose('New limit', kind, KINDS, (v) => { setKind(v as LimitKind); setDraft({ ...draft, applies_to: 'all' }); })}
        {choose(kind === 'connection' ? 'Bus of the limit' : 'Carrier', draft.applies_to, plain(names, { value: 'all', label: kind === 'connection' ? 'All buses together' : 'All carriers together' }), (v) => set({ applies_to: v }))}
        {kind === 'total' && choose('Where', draft.where, [{ value: 'everywhere', label: 'Everywhere' }, { value: 'bus', label: 'At a bus' }, ...(found.regions.length ? [{ value: 'region', label: 'In a region' }] : [])], (v) => set({ where: v }))}
        {kind === 'total' && draft.where === 'bus' && choose('Bus', draft.bus, plain(found.buses, { value: '', label: 'Choose' }), (v) => set({ bus: v }))}
        {kind === 'total' && draft.where === 'region' && choose('Region', draft.region, plain(found.regions, { value: '', label: 'Choose' }), (v) => set({ region: v }))}
        {field('New MW', 'mw')}
        {field('First year', 'from_year', 'from the start')}
        {field('Last year', 'to_year', 'to the end')}
        <button type="button" className="tb-btn" disabled={!ready || busy} onClick={() => void add()}>Add limit</button>
      </div>
      {kind === 'total' && found.region_hint && <p className="msim-note">{found.region_hint}</p>}
      {error && <p className="msim-error" role="alert">{error}</p>}
    </>
  );
}
