/**
 * Auction settings of the market simulation: network, hours per auction, unit limits, storage, blocks at a loss, make-whole payment, and the
 * rows of the offers, the blocks, the limits between zones and the reserve offers.
 *
 * The settings are part of the market simulation settings. The rows are model sheets (saved with the project): this view edits a draft, Save
 * sends the sheets to the server, which refuses a wrong row with its reason and then writes nothing.
 */
import React, { useMemo, useState } from 'react';
import { usePlaceDraft } from 'app/place/place';
import type { AuctionConfig, ReserveConfig, WorkbookModel } from 'app/types';
import { saveAuctionInputs, type AuctionList, type AuctionRow } from 'market/market/rules/api';
import { NumberDraftInput } from 'app/components/NumberDraftInput';
import { defaultAuctionConfig } from 'market/market/rules/logic/settings';

/** What a field that is left empty stands for. */
const unset = defaultAuctionConfig();

interface Column { key: string; label: string; hint?: string; number?: boolean; list?: 'generators' | 'zones' | 'products' | 'holders'; options?: { value: string; label: string }[] }

export const AUCTION_LISTS: { key: AuctionList; sheet: string; title: string; add: string; hint: string; columns: Column[] }[] = [
  {
    key: 'offers', sheet: 'RAGNAROK_AuctionOffers', title: 'Offers', add: 'Add step',
    hint: 'Every row that covers an hour is one step of the offer. A generator without a row for an hour offers its cost, fuel and carbon price included.',
    columns: [
      { key: 'generator', label: 'Generator', list: 'generators' },
      { key: 'price', label: 'Price (currency/MWh)', number: true },
      { key: 'quantity', label: 'Quantity (MW)', number: true },
      { key: 'from', label: 'From', hint: 'First snapshot, for example 2030-01-01 08:00. Blank: always.' },
      { key: 'to', label: 'To', hint: 'Last snapshot. Blank: no end.' },
      { key: 'basis', label: 'Price is', options: [{ value: '', label: 'The offer' }, { value: 'cost', label: 'Added to the cost' }, { value: 'cost_share', label: 'Share of the cost, added (0.1 = +10 %)' }] },
    ],
  },
  {
    key: 'blocks', sheet: 'RAGNAROK_AuctionBlocks', title: 'Blocks', add: 'Add block',
    hint: 'One price for several hours, accepted as a whole. The generator offers only what is left outside its blocks at its cost.',
    columns: [
      { key: 'name', label: 'Block' },
      { key: 'generator', label: 'Generator', list: 'generators' },
      { key: 'price', label: 'Price (currency/MWh)', number: true },
      { key: 'quantity', label: 'Quantity (MW)', number: true },
      { key: 'from', label: 'From', hint: 'First snapshot, for example 2030-01-01 08:00.' },
      { key: 'to', label: 'To', hint: 'Last snapshot.' },
      { key: 'repeat', label: 'Repeat', options: [{ value: '', label: 'Once' }, { value: 'daily', label: 'Every day' }, { value: 'weekly', label: 'Every week' }] },
      { key: 'min_accept', label: 'Smallest share', hint: '0 to 1. Blank: all or nothing.', number: true },
      { key: 'parent', label: 'Only with block', hint: 'Accepted only when that block is.' },
      { key: 'group', label: 'One of group', hint: 'At most one block of a group is accepted.' },
    ],
  },
  {
    key: 'limits', sheet: 'RAGNAROK_AuctionLimits', title: 'Limits between zones', add: 'Add limit',
    hint: 'Zones without a row between them are not connected.',
    columns: [
      { key: 'from_zone', label: 'From zone', list: 'zones' },
      { key: 'to_zone', label: 'To zone', list: 'zones' },
      { key: 'capacity', label: 'Capacity (MW)', number: true },
      { key: 'capacity_back', label: 'Capacity back (MW)', hint: 'Blank: the same.', number: true },
    ],
  },
  {
    key: 'reserves', sheet: 'RAGNAROK_AuctionReserves', title: 'Reserve offers', add: 'Add reserve offer',
    hint: 'What a unit asks for holding a MW for an hour. Do not add the energy margin it gives up: the clearing adds it. A unit without a row offers at the reserve cost of the product, 0 when blank.',
    columns: [
      { key: 'product', label: 'Product', list: 'products', hint: 'Name of a product in the reserve settings.' },
      { key: 'unit', label: 'Unit', list: 'holders', hint: 'Generator or storage unit.' },
      { key: 'price', label: 'Price (currency/MW and hour)', number: true },
      { key: 'quantity', label: 'Quantity (MW)', hint: 'Blank: all it can hold.', number: true },
      { key: 'from', label: 'From', hint: 'First snapshot, for example 2030-01-01 08:00. Blank: always.' },
      { key: 'to', label: 'To', hint: 'Last snapshot. Blank: no end.' },
    ],
  },
];

type Draft = Record<AuctionList, Record<string, string>[]>;

const text = (v: unknown): string => (v === null || v === undefined ? '' : String(v));

function draftOf(model?: WorkbookModel): Draft {
  return Object.fromEntries(AUCTION_LISTS.map(({ key, sheet, columns }) => [
    key, (model?.[sheet] ?? []).map((r) => Object.fromEntries(columns.map((c) => [c.key, text(r[c.key])]))),
  ])) as Draft;
}

/** The rows to send: blank cells and rows are left out, numbers are numbers, and a text in a number cell stays for the server to name. */
export function auctionRowsOf(draft: Draft): Record<AuctionList, AuctionRow[]> {
  return Object.fromEntries(AUCTION_LISTS.map(({ key, columns }) => [key, draft[key].map((r) => {
    const row: AuctionRow = {};
    for (const c of columns) {
      const cell = r[c.key]?.trim() ?? '';
      if (cell) row[c.key] = c.number && Number.isFinite(Number(cell)) ? Number(cell) : cell;
    }
    return row;
  }).filter((r) => Object.keys(r).length > 0)])) as Record<AuctionList, AuctionRow[]>;
}

function Choice<T extends string>({ label, value, options, hint, onChange }: {
  label: string; value: T; options: { value: T; label: string }[]; hint: string; onChange: (value: T) => void;
}) {
  return (
    <div className="sg-setting-row">
      <label className="sg-setting-label">{label}</label>
      <div className="sg-btn-row">
        {options.map((o) => (
          <button key={o.value} type="button" aria-pressed={value === o.value} className={`tb-btn sg-solver-btn${value === o.value ? '' : ' tb-btn--muted'}`} onClick={() => onChange(o.value)}>
            {o.label}
          </button>
        ))}
      </div>
      <p className="sg-setting-hint">{hint}</p>
    </div>
  );
}

const NETWORK_HINT = {
  single: 'One price per hour. Lines are not checked.',
  zones: 'One price per zone and hour. Power moves between zones up to the limit; flows inside a zone are not checked.',
  nodes: 'One price per bus and hour, with the linear power flow of the lines.',
};
const LOSS_HINT = {
  mark: 'An accepted block that earns less than its offer stays accepted and is marked in the results.',
  drop: 'The block with the largest loss is rejected and the auction is cleared again until none loses.',
  exact: 'Finds the best result in which no block loses. It can take long with many blocks and does not work with unit commitment.',
};

export type AuctionPart = 'clearing' | 'network' | 'settlement' | 'storage' | 'rows';

export interface AuctionSettingsProps {
  /** The group to draw, for the sub-tabs of the market simulation; absent: all of them. */
  part?: AuctionPart;
  value: AuctionConfig;
  onChange: (patch: Partial<AuctionConfig>) => void;
  model?: WorkbookModel;
  /** The operating reserve of the run: its products are cleared with energy. */
  reserve?: ReserveConfig;
  onSessionSync?: () => Promise<void>;
  onSessionReload?: () => Promise<void>;
}

/** Names of the products as the results and the offers use them. */
const productsOf = (reserve?: ReserveConfig): string[] =>
  (reserve?.enabled ? [reserve.name?.trim() || 'Reserve', ...(reserve.products ?? []).map((p) => p.name)] : []);

/** Whether a product of the operating reserve may be held by storage: the auction then has to clear the storage too. */
export const storageHoldsReserve = (reserve?: ReserveConfig): boolean =>
  productsOf(reserve).length > 0 && [reserve, ...(reserve?.products ?? [])].some((p) => !!p?.includeStorageUnits);

export function AuctionSettings({ part, value, onChange, model, reserve, onSessionSync, onSessionReload }: AuctionSettingsProps) {
  const products = productsOf(reserve);
  const storageHolds = storageHoldsReserve(reserve);
  const shows = (p: AuctionPart) => part === undefined || part === p;
  return (
    <>
      {shows('network') && (
        <>
          <Choice
            label="Network" value={value.network} hint={NETWORK_HINT[value.network]} onChange={(network) => onChange({ network })}
            options={[{ value: 'single', label: 'One zone' }, { value: 'zones', label: 'Zones' }, { value: 'nodes', label: 'Every bus' }]}
          />
          {value.network === 'zones' && (
            <>
              <div className="sg-setting-row">
                <label className="sg-setting-label" htmlFor="auction-zone-column">Zone column of the buses sheet</label>
                <input id="auction-zone-column" type="text" className="sg-text-input" value={value.zoneColumn} onChange={(e) => onChange({ zoneColumn: e.target.value })} />
                <p className="sg-setting-hint">Every bus needs a value in this column.</p>
              </div>
              <Choice
                label="Capacity between zones" value={value.zoneLimits} onChange={(zoneLimits) => onChange({ zoneLimits })}
                options={[{ value: 'lines', label: 'Sum of the lines' }, { value: 'sheet', label: 'Stated limits' }]}
                hint={value.zoneLimits === 'lines' ? 'The full rating of every line, transformer and link between two zones. Real limits are usually lower.' : 'The rows under Auction rows, Limits between zones.'}
              />
            </>
          )}
        </>
      )}
      {shows('clearing') && (
        <>
          <div className="sg-setting-row">
            <label className="sg-setting-label" htmlFor="auction-hours">Hours cleared together</label>
            <NumberDraftInput
              id="auction-hours" className="sg-number-input" min={0} step={1} value={value.hours} whenEmpty={unset.hours}
              onCommit={(hours) => onChange({ hours })}
            />
            <p className="sg-setting-hint">24 is one auction per day, 0 the whole run at once. A block must fit in one auction.</p>
          </div>
          <Choice
            label="Unit commitment" value={value.unitCommitment ? 'on' : 'off'} onChange={(v) => onChange({ unitCommitment: v === 'on' })}
            options={[{ value: 'off', label: 'Off' }, { value: 'on', label: 'On' }]}
            hint="On: start-up cost, minimum output and minimum times of the generators are part of the clearing. Slower."
          />
          <Choice
            label="Ramp limits" value={value.ramps ? 'on' : 'off'} onChange={(v) => onChange({ ramps: v === 'on' })}
            options={[{ value: 'off', label: 'Off' }, { value: 'on', label: 'On' }]} hint="On: the ramp limits of the generators are part of the clearing."
          />
          <Choice
            label="Blocks at a loss" value={value.blockLoss} hint={LOSS_HINT[value.blockLoss]} onChange={(blockLoss) => onChange({ blockLoss })}
            options={[{ value: 'mark', label: 'Mark' }, { value: 'drop', label: 'Reject and clear again' }, { value: 'exact', label: 'Best without loss' }]}
          />
          <div className="sg-setting-row">
            <label className="sg-setting-label" htmlFor="auction-gap">Allowed gap of block and start decisions</label>
            <NumberDraftInput
              id="auction-gap" className="sg-number-input" min={0} step={0.0001} value={value.mipGap} whenEmpty={unset.mipGap}
              onCommit={(mipGap) => onChange({ mipGap })}
            />
            <p className="sg-setting-hint">A share of the total value. 0 is the proven best result and can take longer.</p>
          </div>
          <div className="sg-setting-row" data-tour="auction-reserve">
            <label className="sg-setting-label">Reserve</label>
            <p className="sg-setting-hint">
              {products.length > 0
                ? `Cleared together with energy: ${products.join(', ')}. The price of a product holds the energy margin that its dearest holder gives up. With pay as bid a unit gets its offer only, not that margin.`
                : 'No reserve is cleared. Switch on Operating reserve to clear its products together with energy.'}
            </p>
            {storageHolds && value.storage === 'rule' && (
              <p className="sg-setting-hint" role="note"><strong>Storage units may hold this reserve. Set Storage to Cleared in the auction, or the run stops.</strong></p>
            )}
          </div>
        </>
      )}
      {shows('storage') && (
        <Choice
          label="Storage" value={value.storage} onChange={(storage) => onChange({ storage })}
          options={[{ value: 'rule', label: 'Price rule' }, { value: 'cleared', label: 'Cleared in the auction' }]}
          hint={value.storage === 'rule' ? 'Storage follows the price quantiles of the storage rule.' : 'The auction decides when storage charges and discharges. It does not look past the end of an auction.'}
        />
      )}
      {shows('settlement') && (
        <Choice
          label="Make-whole payment" value={value.makeWhole ? 'on' : 'off'} onChange={(v) => onChange({ makeWhole: v === 'on' })}
          options={[{ value: 'off', label: 'Off' }, { value: 'on', label: 'On' }]}
          hint="On: a generator whose energy and reserve revenue in an auction is below its offers and start-up costs is paid the difference by the load."
        />
      )}
      {shows('rows') && (
        <AuctionRows model={model} zones={value.network === 'zones'} zoneColumn={value.zoneColumn} products={products} onSessionSync={onSessionSync} onSessionReload={onSessionReload} />
      )}
    </>
  );
}

function AuctionRows({ model, zones, zoneColumn, products, onSessionSync, onSessionReload }: {
  model?: WorkbookModel; zones: boolean; zoneColumn: string; products: string[]; onSessionSync?: () => Promise<void>; onSessionReload?: () => Promise<void>;
}) {
  const stored = useMemo(() => draftOf(model), [model]);
  const storedKey = JSON.stringify(auctionRowsOf(stored));
  // `from` is the workbook the draft was made of: when a sheet changes elsewhere (an import, a tool), the draft starts again from it.
  const [edited, setEdited] = useState<{ from: string; draft: Draft } | null>(null);
  const draft = edited?.from === storedKey ? edited.draft : stored;
  const changed = JSON.stringify(auctionRowsOf(draft)) !== storedKey;
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const names = (rows: unknown, key: string) =>
    Array.from(new Set(((rows ?? []) as Array<Record<string, unknown>>).map((r) => text(r[key])).filter(Boolean)));
  const generators = names(model?.generators, 'name');
  const choices = { generators, zones: names(model?.buses, zoneColumn), products, holders: Array.from(new Set([...generators, ...names(model?.storage_units, 'name')])) };
  const shown = { offers: true, blocks: true, limits: zones, reserves: products.length > 0 };

  const change = (list: AuctionList, rows: Record<string, string>[]) => setEdited({ from: storedKey, draft: { ...draft, [list]: rows } });

  const save = async () => {
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      await onSessionSync?.();
      await saveAuctionInputs(auctionRowsOf(draft));
      await onSessionReload?.();
      setMessage('Saved in the project.');
    } catch (e) {
      setError(e instanceof Error ? e.message : 'The auction rows could not be saved');
    } finally {
      setBusy(false);
    }
  };
  usePlaceDraft(changed, save);

  return (
    <div data-tour="auction-rows">
      {AUCTION_LISTS.filter((l) => shown[l.key] || draft[l.key].length > 0).map(({ key, title, add, hint, columns }) => (
        <div className="sg-setting-row" key={key}>
          <label className="sg-setting-label">{title}</label>
          <p className="sg-setting-hint">{hint}</p>
          {draft[key].length > 0 && (
            <div className="rows-scroll">
              <table className="sg-table" data-table={key}>
                <thead><tr>{columns.map((c) => <th key={c.key} title={c.hint}>{c.label}</th>)}<th /></tr></thead>
                <tbody>
                  {draft[key].map((r, i) => {
                    const set = (column: string, cell: string) => change(key, draft[key].map((x, k) => (k === i ? { ...x, [column]: cell } : x)));
                    return (
                      <tr key={i}>
                        {columns.map((c) => (
                          <td key={c.key}>
                            {c.options ? (
                              <select className="sg-select" aria-label={`${title}: ${c.label}, row ${i + 1}`} value={r[c.key] ?? ''} onChange={(e) => set(c.key, e.target.value)}>
                                {!c.options.some((o) => o.value === (r[c.key] ?? '')) && <option value={r[c.key]}>{r[c.key]}</option>}
                                {c.options.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
                              </select>
                            ) : (
                              <input
                                className={c.number ? 'sg-num-input' : 'sg-text-input'} inputMode={c.number ? 'decimal' : undefined} title={c.hint}
                                aria-label={`${title}: ${c.label}, row ${i + 1}`} list={c.list ? `auction-${c.list}` : undefined}
                                value={r[c.key] ?? ''} onChange={(e) => set(c.key, e.target.value)}
                              />
                            )}
                          </td>
                        ))}
                        <td><button type="button" className="tb-btn tb-btn--muted" onClick={() => change(key, draft[key].filter((_, k) => k !== i))}>Remove</button></td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
          <button type="button" className="tb-btn tb-btn--muted" onClick={() => change(key, [...draft[key], {}])}>{add}</button>
        </div>
      ))}
      <datalist id="auction-generators">{choices.generators.map((n) => <option key={n} value={n} />)}</datalist>
      <datalist id="auction-products">{choices.products.map((n) => <option key={n} value={n} />)}</datalist>
      <datalist id="auction-holders">{choices.holders.map((n) => <option key={n} value={n} />)}</datalist>
      <datalist id="auction-zones">{choices.zones.map((n) => <option key={n} value={n} />)}</datalist>
      <div className="forge-actions">
        <button type="button" className="run-button" disabled={busy || !changed} onClick={() => void save()}>Save rows</button>
        {changed && <button type="button" className="tb-btn tb-btn--muted" disabled={busy} onClick={() => setEdited(null)}>Undo changes</button>}
      </div>
      {changed && <p className="sg-setting-hint" data-unfinished>These rows are not saved yet. A run uses the saved rows.</p>}
      {error && <p className="sg-setting-hint" role="alert">{error}</p>}
      {message && <p className="sg-setting-hint" role="status">{message}</p>}
    </div>
  );
}
