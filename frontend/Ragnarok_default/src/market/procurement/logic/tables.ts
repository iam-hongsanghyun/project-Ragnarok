/** The columns of the procurement tables as the screen groups them. What each means is stated once in backend/market/procurement/tables.py. */
export type TableId = 'sites' | 'offers' | 'tariffs';
export type Cells = Record<string, string | number | boolean | null>;
export type Draft = Record<string, string>;

export const SHEETS: Record<TableId, string> = { sites: 'RAGNAROK_BuySites', offers: 'RAGNAROK_BuyOffers', tariffs: 'RAGNAROK_BuyTariffs' };
export const NAME_OF: Record<TableId, string> = { sites: 'site', offers: 'offer', tariffs: 'tariff' };

export interface Field {
  key: string;
  label: string;
  hint?: string;
  /** What an empty field counts as; `needed` marks it. */
  blank: string;
  options?: [string, string][];
  /** Suggestions: names of series, generators, buses, runs or groups. */
  suggest?: 'series' | 'profile' | 'bus' | 'run' | 'group';
}

const YES: [string, string][] = [['', 'No'], ['yes', 'Yes']];

export const KINDS: [string, string][] = [['delivered', 'Delivered: energy arrives'], ['settled', 'Settled: money only']];
export const STRUCTURES: [string, string][] = [
  ['fixed', 'Fixed price'], ['index', 'Index: market price plus a margin'], ['floor', 'Floor: market price, at least a floor'],
  ['cap', 'Cap: market price, at most a cap'], ['collar', 'Collar: between a floor and a cap'],
];

const price = (label: string): Field => ({ key: 'price', label: `${label} (currency/MWh)`, blank: 'needed' });
const CAP: Field = { key: 'cap_price', label: 'Cap (currency/MWh)', blank: 'needed' };
const PREMIUM: Field = { key: 'premium', label: 'Premium (currency/MWh)', blank: '0', hint: 'On top of the price in every hour.' };
/** The prices a structure uses; the others are not shown, and are cleared when the structure changes. */
export const PRICES: Record<string, Field[]> = {
  fixed: [price('Price')],
  index: [{ key: 'margin', label: 'Margin (currency/MWh)', blank: '0', hint: 'On top of the market price of the site.' }],
  floor: [price('Floor'), PREMIUM],
  cap: [CAP, PREMIUM],
  collar: [price('Floor'), CAP, PREMIUM],
};
const OFFER_GROUP: Field = {
  key: 'choose_one', label: 'Group to choose one from', blank: 'no group', suggest: 'group', hint: 'At most one offer of a group is signed, such as two terms of one seller. Give them the same group name.',
};
export const TARIFF_GROUP: Field = {
  key: 'choose_one', label: 'Group to choose one from', blank: 'no group', suggest: 'group', hint: 'Needed when the site could have several tariffs: give them the same group name. The site is solved once with each, and the cheapest is taken.',
};
const PRICE_KEYS = ['price', 'cap_price', 'margin', 'premium'];
const ONLY_DELIVERED = ['take_share', 'excess_share', 'delivery_charge'];

export function offerFields(row: Draft): { basics: Field[]; price: Field[]; volume: Field[] } {
  const delivered = row.kind !== 'settled';
  const signed = (row.signed ?? '') !== '';
  return {
    basics: [
      { key: 'kind', label: 'Kind', blank: 'needed', options: KINDS, hint: 'Settled: nothing is delivered. The difference between the price and the market price is paid.' },
      { key: 'seller', label: 'Seller', blank: 'none' },
      { key: 'signed', label: 'In force already', blank: '', options: YES, hint: 'Yes: it holds with its most power and is no choice of the run.' },
      { key: 'renewable', label: 'Renewable energy', blank: '', options: YES },
      OFFER_GROUP,
    ],
    price: [
      ...(PRICES[row.structure] ?? []),
      ...(delivered ? [{ key: 'delivery_charge', label: 'Grid and other charges (currency/MWh)', blank: '0' }] : []),
      { key: 'fixed_cost', label: 'Fixed cost (currency/MW/year)', blank: '0', hint: 'Paid for the power that is signed.' },
    ],
    volume: [
      { key: 'max_mw', label: signed ? 'Power (MW)' : 'Most power (MW)', blank: 'needed' },
      ...(signed ? [] : [
        { key: 'min_mw', label: 'Least power if it is signed (MW)', blank: 'none' },
        { key: 'lot_mw', label: 'Whole lots of (MW)', blank: 'any size' },
      ]),
      { key: 'profile', label: 'Output by hour', blank: 'the same every hour', suggest: 'profile', hint: 'A generator of the model, a series, or 24 factors (0 to 1) for the hours of a day.' } as Field,
      ...(delivered ? [
        { key: 'take_share', label: 'Share paid for even if it is not taken (0 to 1)', blank: '0', hint: 'Take-or-pay, of the energy of the whole run.' },
        { key: 'excess_share', label: 'Share of the market price for output the site does not use (0 to 1)', blank: 'nothing is paid' },
      ] : []),
    ],
  };
}

/** A changed cell, with the cells cleared that the new kind or structure does not use. */
export function setOffer(row: Draft, key: string, value: string): Draft {
  const next = { ...row, [key]: value };
  const clear = key === 'structure' ? PRICE_KEYS.filter((k) => !(PRICES[value] ?? []).some((f) => f.key === k))
    : key === 'kind' && value === 'settled' ? ONLY_DELIVERED : [];
  for (const k of clear) delete next[k];
  return next;
}

export const SITE_FIELDS: { place: Field[]; market: Field[] } = {
  place: [{ key: 'buses', label: 'Buses, the first has the meter', blank: 'needed', suggest: 'bus', hint: 'Several are separated by a comma. What stands on them is the site.' }],
  market: [
    { key: 'market_price', label: 'Market price (currency/MWh)', blank: 'none', suggest: 'series', hint: 'A number or the name of a series. Index, floor, cap, collar and settled offers need it.' },
    { key: 'price_run', label: 'or the price of a stored run', blank: 'none', suggest: 'run' },
    { key: 'price_bus', label: 'and its bus', blank: 'none' },
    { key: 'export_price', label: 'Price of sold surplus (currency/MWh)', blank: 'nothing is sold', suggest: 'series', hint: 'For own output the site does not use. A number or the name of a series.' },
  ],
};
/** Written by Model > Time; shown where it is set, so that it can be cleared. */
export const RESAMPLED: Field = { key: 'resampled', label: 'Hours averaged or thinned out', blank: '', options: YES, hint: 'Set by Model > Time. A demand charge is then refused, for such hours hide the highest power.' };
export const SITE_OF: Field = { key: 'site', label: 'Site', blank: 'the only one' };

export const ENERGY_COLUMNS: Field[] = [
  { key: 'line', label: 'Line', blank: 'its number' },
  { key: 'months', label: 'Months', blank: 'all', hint: 'Such as 1-3, 11.' },
  { key: 'days', label: 'Days', blank: 'all', hint: 'Such as mon-fri.' },
  { key: 'hours', label: 'Hours', blank: 'all', hint: 'By their start: 9-17 is 9:00 to 18:00; 22-6 goes over midnight.' },
  { key: 'price', label: 'Price (currency/MWh)', blank: 'needed' },
];
export const TIER_COLUMNS: Field[] = [
  { key: 'from_mwh', label: 'From (MWh/month)', blank: '0', hint: 'Where the tier begins, in MWh bought in a month.' },
  { key: 'to_mwh', label: 'To (MWh/month)', blank: 'no end', hint: 'Where it ends. Blank for the last tier.' },
];
const BASES: [string, string][] = [
  ['month', 'Highest power of each month'], ['last_months', 'Highest power of the month, and a share of the months before'], ['contracted', 'One contracted power for the whole run'],
];
const LOOK_BACK: Field[] = [
  { key: 'look_back_months', label: 'Months before that count', blank: 'needed' },
  { key: 'floor_share', label: 'Share of their highest power that is paid at least (0 to 1)', blank: 'needed' },
  { key: 'earlier_peaks', label: 'Highest power of the months before the run (MW)', blank: 'needed', hint: 'The oldest month first, separated by commas, one for each month that counts. One number stands for all of them.' },
];
/** The fields of a demand line: what its basis needs. */
export const demandFields = (row: Draft): Field[] => [
  { key: 'line', label: 'Line', blank: 'its number' },
  {
    key: 'demand_basis', label: 'Power that is paid', blank: 'needed', options: BASES,
    hint: row.demand_basis === 'contracted' ? 'The run chooses it: the lowest that no hour exceeds. It is paid in every month.' : undefined,
  },
  { key: 'price', label: 'Price (currency/MW/month)', blank: 'needed' },
  ...(row.demand_basis === 'last_months' ? LOOK_BACK : []),
  { key: 'months', label: 'Months', blank: 'all', hint: 'Such as 1-3, 11.' },
  { key: 'days', label: 'Days', blank: 'all', hint: 'Such as mon-fri.' },
  { key: 'hours', label: 'Hours', blank: 'all', hint: 'Only these hours count, by their start: 9-17 is 9:00 to 18:00.' },
];
/** A changed cell of a demand line, with the cells cleared that the new basis does not use. */
export function setDemand(row: Draft, key: string, value: string): Draft {
  const next = { ...row, [key]: value };
  if (key === 'demand_basis' && value !== 'last_months') for (const f of LOOK_BACK) delete next[f.key];
  return next;
}
export const LEVY_COLUMNS: Field[] = [
  { key: 'line', label: 'Line', blank: 'its number' },
  { key: 'price', label: 'Share (0.1 = 10 %)', blank: 'needed' },
  { key: 'levy_on', label: 'Taken on', blank: 'every other line', hint: 'energy, demand, fixed or names of lines, separated by commas. Blank: every line of the tariff that is no levy.' },
];
export const FIXED_COLUMNS: Field[] = [
  { key: 'line', label: 'Line', blank: 'its number' },
  { key: 'months', label: 'Months', blank: 'all', hint: 'Such as 1-3, 11.' },
  { key: 'price', label: 'Price (currency/month)', blank: 'needed' },
];

const TEXT = new Set(['offer', 'site', 'tariff', 'line', 'seller', 'kind', 'structure', 'part', 'energy', 'months', 'days', 'hours', 'buses', 'price_run', 'price_bus', 'profile', 'signed', 'renewable', 'choose_one', 'demand_basis', 'earlier_peaks', 'levy_on', 'resampled']);

export const draftOf = (rows: readonly object[] | undefined): Draft[] =>
  (rows ?? []).map((r) => Object.fromEntries(Object.entries(r).filter(([, v]) => v !== null && v !== undefined && v !== '').map(([k, v]) => [k, v === true ? 'yes' : v === false ? '' : String(v)])));

/** The rows to send: blank cells are left out, numbers are numbers, and a text in a number cell stays for the server to name. */
export const cellsOf = (draft: readonly Draft[]): Cells[] => draft.map((r) => Object.fromEntries(
  Object.entries(r).filter(([, v]) => v.trim() !== '').map(([k, v]) => [k, !TEXT.has(k) && Number.isFinite(Number(v)) ? Number(v) : v.trim()]),
));

/** `base`, `base 2`, `base 3`: the first name that is free. */
export function freeName(base: string, taken: readonly string[]): string {
  for (let i = 1; ; i += 1) {
    const name = i === 1 ? base : `${base} ${i}`;
    if (!taken.includes(name)) return name;
  }
}

/** Numbers separated by spaces, commas, semicolons or lines; the first text that is none is named. */
export function numbersIn(text: string): number[] {
  const parts = text.split(/[\s,;]+/).filter(Boolean);
  const wrong = parts.find((p) => !Number.isFinite(Number(p)));
  if (wrong !== undefined) throw new Error(`"${wrong}" is not a number.`);
  return parts.map(Number);
}

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const DAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
/** [1, 2, 3, 11] of the months -> "Jan-Mar, Nov". */
function spans(at: readonly number[], names: readonly string[], first: number): string {
  if (at.length === names.length) return 'all';
  const runs: number[][] = [];
  for (const i of at) {
    const last = runs[runs.length - 1];
    if (last && last[1] === i - 1) last[1] = i; else runs.push([i, i]);
  }
  return runs.map(([a, b]) => (a === b ? names[a - first] : `${names[a - first]}-${names[b - first]}`)).join(', ');
}
export const monthsText = (months: readonly number[]) => spans(months, MONTHS, 1);
export const daysText = (days: readonly number[]) => spans(days, DAYS, 0);

export const SUPPLY = ['generators', 'storage_units', 'stores', 'links', 'loads'] as const;
export interface Standing { sheet: string; name: string; carrier: string; bus: string; size: string }
/** What stands on the buses of a site. A battery of a store and two links stands on a bus of its own, found through its links. */
export function standingOn(model: Record<string, readonly object[] | undefined>, buses: readonly string[]): Standing[] {
  const text = (v: unknown) => (v === null || v === undefined ? '' : String(v));
  const carrier = new Map((model.buses ?? []).map((b) => [text((b as Cells).name), text((b as Cells).carrier) || 'AC']));
  const links = (model.links ?? []) as Cells[];
  const at = new Set(buses);
  const ends = (l: Cells) => Object.entries(l).filter(([k, v]) => /^bus\d+$/.test(k) && text(v)).map(([, v]) => text(v));
  for (let size = 0; size !== at.size;) {
    size = at.size;
    for (const l of links) if (ends(l).some((b) => at.has(b))) ends(l).filter((b) => carrier.get(b) !== carrier.get(buses[0])).forEach((b) => at.add(b));
  }
  return SUPPLY.flatMap((sheet) => ((model[sheet] ?? []) as Cells[]).flatMap((r) => {
    const on = (sheet === 'links' ? ends(r) : [text(r.bus)]).filter((b) => at.has(b));
    if (on.length === 0) return [];
    const [key, unit] = sheet === 'stores' ? ['e_nom', 'MWh'] : sheet === 'loads' ? ['p_set', 'MW'] : ['p_nom', 'MW'];
    const chosen = ['true', '1', 'yes'].includes(text(r[`${key}_extendable`]).toLowerCase());
    return [{ sheet, name: text(r.name), carrier: text(r.carrier), bus: on.join(', '), size: chosen ? `chosen by the run${text(r[`${key}_max`]) ? `, at most ${text(r[`${key}_max`])} ${unit}` : ''}` : text(r[key]) ? `${text(r[key])} ${unit}` : '' }];
  }));
}
