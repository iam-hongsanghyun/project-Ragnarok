/** The columns of the procurement tables as the screen groups them. What each means is stated once in backend/market/procurement/tables.py. */
import type { PathwayConfig } from 'app/types';

export type TableId = 'sites' | 'offers' | 'tariffs' | 'targets' | 'programs' | 'risk' | 'scenarios';
export type Cells = Record<string, string | number | boolean | null>;
export type Draft = Record<string, string>;

export const SHEETS: Record<TableId, string> = { sites: 'RAGNAROK_BuySites', offers: 'RAGNAROK_BuyOffers', tariffs: 'RAGNAROK_BuyTariffs', targets: 'RAGNAROK_BuyTargets', programs: 'RAGNAROK_BuyPrograms', risk: 'RAGNAROK_BuyRisk', scenarios: 'RAGNAROK_BuyScenarios' };
export const NAME_OF: Record<TableId, string> = { sites: 'site', offers: 'offer', tariffs: 'tariff', targets: 'target', programs: 'program', risk: 'risk', scenarios: 'scenario' };

export interface Field {
  key: string;
  label: string;
  hint?: string;
  /** What an empty field counts as; `needed` marks it. */
  blank: string;
  options?: [string, string][];
  /** Several of `options` may hold; the cell lists them, separated by commas. */
  many?: boolean;
  /** Suggestions: names of series, generators, buses, runs or groups. */
  suggest?: 'series' | 'profile' | 'bus' | 'run' | 'group' | 'equipment';
}

const YES: [string, string][] = [['', 'No'], ['yes', 'Yes']];
/** A row that is left out of a run and kept in the table, so that a case can do without it. */
export const ACTIVE: Field = { key: 'active', label: 'Used in a run', blank: '', options: [['', 'Yes'], ['no', 'No: left out']] };
/** Three answers: what is not stated is named in the result. */
const IN_GRID: Field = {
  key: 'in_grid', label: 'Its energy is made in the grid model already', blank: '', options: [['', 'Not stated'], ['yes', 'Yes'], ['no', 'No: it comes from outside']],
  hint: 'Only the price loop uses it. Not stated counts as yes where the output by hour is a generator of the model; else it counts as yes too, and the result names the offer.',
};
const SIDE: Field = { key: 'side', label: 'Side of the site', blank: '', options: [['', 'Buys: pays the price, is paid the market price'], ['sell', 'Sells: is paid the price, pays the market price']] };

export const KINDS: [string, string][] = [['delivered', 'Delivered: energy arrives'], ['settled', 'Settled: money only'], ['certificate', 'Certificate: proof of renewable energy']];
export const ENERGIES: [string, string][] = [['', 'Power'], ['gas', 'Gas']];
export const ENERGY: Field = { key: 'energy', label: 'Energy', blank: '', options: ENERGIES };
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
const ONLY_SETTLED = ['side'];
const ONLY_DELIVERED = ['take_share', 'excess_share', 'delivery_charge', 'in_grid'];
/** What a certificate, which is no power, does not use. */
const NO_CERTIFICATE = ['side', 'structure', 'energy', 'renewable', 'choose_one', 'cap_price', 'margin', 'premium', 'min_mw', 'max_mw', 'lot_mw', 'profile', ...ONLY_DELIVERED, 'fixed_cost', 'start_to'];

export function offerFields(row: Draft): { basics: Field[]; price: Field[]; volume: Field[] } {
  const delivered = row.kind !== 'settled';
  const signed = (row.signed ?? '') !== '';
  if (row.kind === 'certificate') {
    return {
      basics: [
        { key: 'kind', label: 'Kind', blank: 'needed', options: KINDS, hint: 'No energy arrives. It counts in a target by year or by month, and never in one by hour.' },
        { key: 'seller', label: 'Seller', blank: 'none' },
        { key: 'signed', label: 'In force already', blank: '', options: YES, hint: 'Yes: its quantity is bought and is no choice of the run.' },
        ACTIVE,
      ],
      price: [price('Price')],
      volume: [{ key: 'max_mwh', label: signed ? 'Quantity (MWh/year)' : 'Most quantity (MWh/year)', blank: signed ? 'needed' : 'no limit' }],
    };
  }
  return {
    basics: [
      { key: 'kind', label: 'Kind', blank: 'needed', options: KINDS, hint: 'Settled: nothing is delivered. The difference between the price and the market price is paid.' },
      ENERGY,
      { key: 'seller', label: 'Seller', blank: 'none' },
      { key: 'signed', label: 'In force already', blank: '', options: YES, hint: 'Yes: it holds with its most power and is no choice of the run.' },
      ...(row.energy === 'gas' ? [] : [{ key: 'renewable', label: 'Renewable energy', blank: '', options: YES, hint: 'Yes: what is delivered counts in a target.' }]),
      ...(delivered ? [] : [SIDE]),
      OFFER_GROUP,
      ACTIVE,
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
        ...(row.energy === 'gas' ? [] : [IN_GRID]),
      ] : []),
    ],
  };
}

/** A changed cell, with the cells cleared that the new kind or structure does not use. */
export function setOffer(row: Draft, key: string, value: string): Draft {
  const next = { ...row, [key]: value };
  const clear = key === 'structure' ? PRICE_KEYS.filter((k) => !(PRICES[value] ?? []).some((f) => f.key === k))
    : key === 'kind' && value === 'settled' ? ONLY_DELIVERED
      : key === 'kind' && value === 'certificate' ? NO_CERTIFICATE
        : key === 'kind' ? ['max_mwh', ...ONLY_SETTLED] : key === 'energy' && value === 'gas' ? ['renewable', 'in_grid'] : key === 'signed' && value ? ['start_to'] : [];
  for (const k of clear) delete next[k];
  return next;
}

/** The modelled years of the project; none when it has one year. */
export function yearsOf(config: PathwayConfig | undefined): number[] {
  return config?.enabled ? config.periods.map((p) => p.period).filter((p) => Number.isFinite(p)) : [];
}
const YEAR_COLUMNS = ['start_from', 'start_to', 'term_years', 'indexation', 'from_year', 'to_year', 'change', 'price_year', 'year'];
/** Whether the columns of years are shown: the project has several years, or a row holds a value in one of them already. */
export const showsYears = (config: PathwayConfig | undefined, rows: readonly Draft[]): boolean =>
  yearsOf(config).length > 1 || rows.some((r) => YEAR_COLUMNS.some((k) => (r[k] ?? '').trim() !== ''));
/** Year and term of an offer. */
export const offerYearFields = (row: Draft): Field[] => {
  const signed = Boolean(row.signed);
  const begins = !signed && row.kind !== 'certificate';
  return [
    {
      key: 'start_from', label: signed ? 'Year in which it began' : begins ? 'First year in which it can begin' : 'Year in which it begins', blank: 'the first year of the run',
      hint: signed ? 'It may lie before the run.' : undefined,
    },
    ...(begins ? [{ key: 'start_to', label: 'Last year in which it can begin', blank: 'the same year', hint: 'The run picks one of its modelled years from the first to the last, and signs the offer once.' }] : []),
    { key: 'term_years', label: 'Term (years)', blank: 'no end', hint: 'From the year in which it begins. A term that ends inside an investment period counts to the end of the period.' },
    { key: 'indexation', label: 'Change of its prices each year (0.02 = 2 %)', blank: '0', hint: 'Price, cap, margin and premium change with it. Below 0 they fall.' },
    ...(row.indexation ? [{ key: 'price_year', label: 'Year the prices are entered for', blank: signed && !row.start_from ? 'needed' : 'the year in which it begins', hint: 'The change counts from this year on.' }] : []),
  ];
};
/** The years of a tariff line. */
export const LINE_YEARS: Field[] = [
  { key: 'from_year', label: 'From year', blank: 'the beginning' },
  { key: 'to_year', label: 'To year', blank: 'no end' },
  { key: 'change', label: 'Change each year (0.02 = 2 %)', blank: '0' },
  { key: 'price_year', label: 'Year the price is entered for', blank: 'From year', hint: 'The change counts from this year on. It is needed for a line with a change and no first year.' },
];
/** [2030, 2034] -> "2030-2034"; an open end is said. */
export const yearsText = ([from, to]: readonly (number | null)[]): string => (from === null && to === null ? 'all' : from === null ? `to ${to}` : to === null ? `from ${from}` : from === to ? `${from}` : `${from}-${to}`);

export const SITE_FIELDS: { place: Field[]; market: Field[]; gas: Field[] } = {
  place: [{ key: 'buses', label: 'Buses, the first has the meter', blank: 'needed', suggest: 'bus', hint: 'Several are separated by a comma. What stands on them is the site.' }],
  market: [
    { key: 'market_price', label: 'Market price (currency/MWh)', blank: 'none', suggest: 'series', hint: 'A number or the name of a series. Index, floor, cap, collar and settled offers need it.' },
    { key: 'price_run', label: 'or the price of a stored run', blank: 'none', suggest: 'run' },
    { key: 'price_bus', label: 'and its bus', blank: 'none', suggest: 'bus', hint: 'The price loop also needs it for a site that no line joins to the model: the bus at which it draws.' },
    { key: 'export_price', label: 'Price of sold surplus (currency/MWh)', blank: 'nothing is sold', suggest: 'series', hint: 'For own output the site does not use. A number or the name of a series.' },
  ],
  gas: [
    { key: 'gas_bus', label: 'Bus of its gas', blank: 'no gas', suggest: 'bus', hint: 'Boiler and CHP burn what arrives there. Gas offers and tariffs (Energy: Gas) supply it.' },
    { key: 'gas_market_price', label: 'Market price of gas (currency/MWh)', blank: 'none', suggest: 'series', hint: 'A number or the name of a series. Gas offers with an index, a floor, a cap or a collar need it.' },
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
  ['month', 'Highest power of each month'], ['last_months', 'Highest power of the month, and a share of the months before'], ['contracted', 'One contracted power for the whole year'],
];
const LOOK_BACK: Field[] = [
  { key: 'look_back_months', label: 'Months before that count', blank: 'needed' },
  { key: 'floor_share', label: 'Share of their highest power that is paid at least (0 to 1)', blank: 'needed' },
  { key: 'earlier_peaks', label: 'Highest power of the months before the run (MW)', blank: 'needed', hint: 'The oldest month first, separated by commas, one for each month that counts. One number stands for all of them.' },
];
const COUNTED: [string, string][] = [['', 'Power bought under this tariff'], ['meter', 'All power through the meter, offers included']];
/** The fields of a demand line: what its basis needs. */
export const demandFields = (row: Draft): Field[] => [
  { key: 'line', label: 'Line', blank: 'its number' },
  {
    key: 'demand_basis', label: 'Power that is paid', blank: 'needed', options: BASES,
    hint: row.demand_basis === 'contracted' ? 'The run chooses it: the lowest that no hour exceeds. It is paid in every month.' : undefined,
  },
  { key: 'demand_of', label: 'Power that counts', blank: '', options: COUNTED, hint: row.demand_of === 'meter' ? 'An offer does not lower the charge; own equipment does.' : 'Power from an offer does not count.' },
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

const COUNTS: [string, string][] = [['offers', 'Renewable offers'], ['own', 'Own renewable equipment'], ['certificates', 'Certificates'], ['sold', 'Renewable output that is sold']];
/** The fields of a target: what can count depends on the matching. */
export const targetFields = (row: Draft, years = false): Field[] => [
  { key: 'target', label: 'Name', blank: 'needed' },
  { key: 'share', label: 'Renewable share of all power the site uses (0 to 1)', blank: 'needed' },
  { key: 'matching', label: 'Matched', blank: 'needed', options: [['year', 'Over the year'], ['month', 'In each month'], ['hour', 'In each hour']], hint: 'Over the year means over the hours that the run models of it. In each hour, only renewable energy of the same hour counts.' },
  {
    key: 'counts', label: 'What counts', many: true, options: row.matching === 'hour' ? COUNTS.slice(0, 2) : COUNTS, blank: row.matching === 'hour' ? 'None chosen: offers and own equipment.' : 'None chosen: offers, own equipment and certificates.',
    hint: row.matching === 'hour' ? undefined : 'Choose sold output only if the site keeps the certificates of what it sells.',
  },
  ...(years ? [{ key: 'year', label: 'Year in which it holds', blank: 'every year', hint: 'For a share that rises, enter one target for each year.' }] : []),
  { key: 'shortfall_price', label: 'Price of missing energy (currency/MWh)', blank: 'the target must be met', hint: 'With a price, the run may miss the target and pay for it.' },
  ACTIVE,
];
/** A changed cell of a target. By hour, certificates and sold output do not count. */
export function setTarget(row: Draft, key: string, value: string): Draft {
  const next = { ...row, [key]: value };
  if (key === 'matching' && value === 'hour' && next.counts) next.counts = next.counts.split(',').map((c) => c.trim()).filter((c) => c === 'offers' || c === 'own').join(', ');
  return next;
}

/** The fields of a program in three groups. */
export const programFields = (row: Draft): { basics: Field[]; payment: Field[]; calls: Field[] } => ({
  basics: [
    { key: 'program', label: 'Name', blank: 'needed' },
    { key: 'max_mw', label: 'Most power that can be promised (MW)', blank: 'what the equipment can give' },
    { key: 'equipment', label: 'Equipment that may take part', blank: 'all that makes or stores power', suggest: 'equipment', hint: 'Names, separated by commas.' },
    ACTIVE,
  ],
  payment: [
    { key: 'available_price', label: 'Payment for power kept ready (currency/MW)', blank: 'nothing' },
    ...(row.available_price ? [{ key: 'available_per', label: 'Paid for each', blank: 'needed', options: [['hour', 'Hour in which it can be called'], ['month', 'Month in which it can be called'], ['year', 'Year']] as [string, string][] }] : []),
    { key: 'delivered_price', label: 'Payment for energy delivered (currency/MWh)', blank: 'nothing' },
    { key: 'penalty', label: 'Penalty for energy not delivered (currency/MWh)', blank: 'every call must be met' },
  ],
  calls: [
    { key: 'call_hours', label: 'Longest call (hours)', blank: 'needed', hint: 'Storage keeps the energy for it in every hour in which it can be called.' },
    { key: 'months', label: 'Months', blank: 'all', hint: 'When it can be called, such as 6-9.' },
    { key: 'days', label: 'Days', blank: 'all', hint: 'Such as mon-fri.' },
    { key: 'hours', label: 'Hours', blank: 'all', hint: 'By their start: 17-20 is 17:00 to 21:00.' },
    { key: 'calls', label: 'Calls', blank: 'none: the power is only kept ready', suggest: 'series', hint: 'A series of the page Site: for each hour, the share of the promised power that is called (0 to 1). The run knows it from the start. Without it nothing is delivered.' },
    { key: 'most_calls', label: 'Most calls in a year', blank: 'no limit', hint: 'After them nothing has to be kept ready.' },
    { key: 'rest_hours', label: 'Hours without a call after a call', blank: '0' },
  ],
});
/** A changed cell of a program; without a payment for readiness there is nothing it is paid for. */
export function setProgram(row: Draft, key: string, value: string): Draft {
  const next = { ...row, [key]: value };
  if (key === 'available_price' && !value.trim()) delete next.available_per;
  return next;
}

/** How the risk is measured, and the scenarios that are drawn. */
export const riskFields = (row: Draft): { measure: Field[]; drawn: Field[] } => ({
  measure: [
    { key: 'risk', label: 'Name', blank: 'needed' },
    { key: 'cvar_level', label: 'Level of the CVaR (0 to below 1)', blank: 'needed', hint: '0.9: the mean cost of the dearest tenth of the scenarios.' },
    { key: 'risk_weight', label: 'Weight of risk (0 to 1), one or several', blank: 'only the plan is priced', hint: 'The CVaR against the expected cost, such as 0, 0.5, 1. A mix of contracts is worked out for each.' },
    { key: 'cvar_most', label: 'Most the CVaR may be (currency), one or several', blank: 'no limit', hint: 'The mix of least expected cost within each.' },
    ACTIVE,
  ],
  drawn: [
    { key: 'scenarios', label: 'Scenarios to draw', blank: 'none', hint: 'Each puts days of the run in another order, hour of the day on hour of the day. The run then needs at least two days.' },
    ...(row.scenarios ? [
      { key: 'seed', label: 'Start of the random numbers', blank: '7', hint: 'The same number gives the same scenarios.' },
      { key: 'block_hours', label: 'Hours that stay together', blank: '24' },
      { key: 'draws', label: 'What a drawn day brings', blank: '', options: [['', 'The market price'], ['all', 'Price, load, output and operation of that day']] as [string, string][] },
      { key: 'price_spread', label: 'Spread of the level of the market price (0.2 = 20 %)', blank: '0', hint: 'Standard deviation from one scenario to the next.' },
      { key: 'gas_price_spread', label: 'Spread of the level of the gas price', blank: '0' },
      { key: 'load_spread', label: 'Spread of the load', blank: '0: as planned' },
      { key: 'volume_spread', label: 'Spread of the output of contracts with a profile', blank: '0: as planned' },
    ] : []),
  ],
});
/** A changed cell of the risk row; without drawn scenarios nothing is left that they need. */
export function setRisk(row: Draft, key: string, value: string): Draft {
  const next = { ...row, [key]: value };
  if (key === 'scenarios' && !value.trim()) for (const f of riskFields({ scenarios: '1' }).drawn.slice(1)) delete next[f.key];
  return next;
}
export const SCENARIO_FIELDS: Field[] = [
  { key: 'scenario', label: 'Name', blank: 'needed' },
  { key: 'price_factor', label: 'Market price times', blank: '1' },
  { key: 'price_adder', label: 'Market price plus (currency/MWh)', blank: '0' },
  { key: 'gas_price_factor', label: 'Gas price times', blank: '1' },
  { key: 'gas_price_adder', label: 'Gas price plus (currency/MWh)', blank: '0' },
  { key: 'load_factor', label: 'Load times', blank: '1' },
  { key: 'volume_factor', label: 'Output of contracts with a profile times', blank: '1' },
  ACTIVE,
];

const TEXT = new Set(['active', 'side', 'risk', 'scenario', 'draws', 'offer', 'site', 'tariff', 'line', 'seller', 'kind', 'structure', 'part', 'energy', 'months', 'days', 'hours', 'buses', 'price_run', 'price_bus', 'profile', 'signed', 'renewable', 'choose_one', 'demand_basis', 'earlier_peaks', 'levy_on', 'resampled',
  'gas_bus', 'in_grid', 'demand_of', 'target', 'matching', 'counts', 'program', 'available_per', 'calls', 'equipment']);

function saidOf(cell: unknown): string {
  const said = String(cell ?? '').trim().toLowerCase();
  return ['true', 'yes', 'y', '1'].includes(said) ? 'yes' : ['false', 'no', 'n', '0'].includes(said) ? 'no' : '';
}

export const draftOf = (rows: readonly object[] | undefined): Draft[] =>
  (rows ?? []).map((r) => Object.fromEntries(Object.entries(r).filter(([, v]) => v !== null && v !== undefined && v !== '').filter(([k, v]) => k !== 'active' || saidOf(v) !== 'yes').map(([k, v]) => [k, (k === 'active' || k === 'in_grid') && saidOf(v) === 'no' ? 'no' : v === true ? 'yes' : v === false ? '' : String(v)])));

/** The rows to send: blank cells are left out, numbers are numbers, and a text in a number cell stays for the server to name. */
export const cellsOf = (draft: readonly Draft[]): Cells[] => draft.map((r) => Object.fromEntries(
  Object.entries(r).filter(([, v]) => v.trim() !== '').map(([k, v]) => [k, !TEXT.has(k) && Number.isFinite(Number(v)) ? Number(v) : v.trim()]),
));

/** `base`, `base 2`, `base 3`: the first name that is free. */
/** The name of each row, as the server finds it again: of a tariff line its tariff and its own name, or its part and place where it has none. */
export function rowNames(table: TableId, rows: readonly Draft[]): string[] {
  if (table !== 'tariffs') return rows.map((r) => r[NAME_OF[table]] ?? '');
  const count: Record<string, number> = {};
  return rows.map((r) => {
    const part = `${r.tariff ?? ''}\n${(r.part ?? '').toLowerCase() || 'line'}`;
    count[part] = (count[part] ?? 0) + 1;
    return `${r.tariff ?? ''}\n${r.line || `${part.split('\n')[1]} ${count[part]}`}`;
  });
}

/** Whether two cells say the same: 60 and 60.0 do, and so do an empty and a missing one. */
export function sameCell(a: string | undefined, b: string | undefined): boolean {
  const [x, y] = [(a ?? '').trim(), (b ?? '').trim()];
  return x === y || (x !== '' && y !== '' && Number(x) === Number(y));
}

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
export interface Standing { sheet: string; name: string; carrier: string; bus: string; size: string; years: string }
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
    const years = [text(r.build_year) && `from ${text(r.build_year)}`, text(r.lifetime) && text(r.lifetime) !== 'inf' && `for ${text(r.lifetime)} years`].filter(Boolean).join(' ') || 'always';
    return [{ sheet, years, name: text(r.name), carrier: text(r.carrier), bus: on.join(', '), size: chosen ? `chosen by the run${text(r[`${key}_max`]) ? `, at most ${text(r[`${key}_max`])} ${unit}` : ''}` : text(r[key]) ? `${text(r[key])} ${unit}` : '' }];
  }));
}

/** Whether a row says that it is renewable: yes, no, or nothing. As the server reads it (backend/app/utils/renewables.py), never from a name. */
const flagOf = (row: Cells | undefined): string => saidOf(row?.renewable);
export interface Own { at: number; name: string; carrier: string; said: string; ofCarrier: string }
/** The generators on the buses of the sites, with what their row and their carrier say. */
export function ownGenerators(model: Record<string, readonly object[] | undefined>, buses: readonly string[]): Own[] {
  const carriers = new Map(((model.carriers ?? []) as Cells[]).map((c) => [String(c.name ?? ''), flagOf(c)]));
  return ((model.generators ?? []) as Cells[]).flatMap((r, at) => (buses.includes(String(r.bus ?? '')) ? [{ at, name: String(r.name ?? ''), carrier: String(r.carrier ?? ''), said: flagOf(r), ofCarrier: carriers.get(String(r.carrier ?? '')) ?? '' }] : []));
}
export const busesOf = (row: object | undefined): string[] => String((row as Cells | undefined)?.buses ?? '').split(',').map((b) => b.trim()).filter(Boolean);
