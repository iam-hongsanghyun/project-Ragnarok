/** The form "Hedging mix" and the contract of "Value of flexible demand", which a project saved before has in its settings, as rows of the tables. */
import { placeStorage } from 'app/place/session';
import { freeName, type Cells, type TableId } from './tables';

const AT = 'ui:procurement:';
const KEYS = ['source', 'own-prices', 'load-mw', 'growth-pct', 'load-shaped', 'inst', 'alpha', 'budget-frac', 'stress2x', 'others', 'bootstrap', 'block-hours', 'seed', 'frontier-points', 'stress-multiplier', 'stress-adder'].map((k) => AT + k);
const FLEXIBLE = `${AT}flexibility`;
const FLEXIBLE_TERMS = ['ppa', 'strike', 'mw', 'generator', 'excessPct', 'matching', 'unmatchedPrice'];

type Row = Record<string, unknown>;
type Tables = Partial<Record<TableId, Cells[]>>;
export interface Offered {
  rows: Tables;
  /** The prices that were typed in, to be kept as a series. */
  prices: number[];
  /** What has no row: each with its value, and where it is entered now. */
  said: string[];
}

function held(key: string): unknown {
  try { return JSON.parse(placeStorage().getItem(key) ?? 'null'); } catch { return null; }
}
const rowOf = (v: unknown): Row => (v && typeof v === 'object' && !Array.isArray(v) ? v as Row : {});
const number = (v: unknown): number | null => (typeof v === 'number' && Number.isFinite(v) ? v : null);
const filled = (r: Row): Cells => Object.fromEntries(Object.entries(r).filter(([, v]) => v !== null && v !== undefined && v !== '')) as Cells;

/** One contract of the old form as offers. Below 0 MW it was sold. A floor that the site held pays it when the price is low: the side that sells the structure floor. */
function contract(o: Row, name: string): Cells[] {
  const [least, most] = [number(o.minMw) ?? 0, number(o.maxMw)];
  const [strike, premium] = [number(o.strike), number(o.premium)];
  const back = premium === null ? null : -premium;
  const terms = (sold: boolean): Row => (o.kind === 'cap' ? { structure: 'cap', cap_price: strike, premium, side: sold ? 'sell' : null }
    : o.kind === 'floor' ? { structure: 'floor', price: strike, premium: back, side: sold ? null : 'sell' }
      : { structure: 'fixed', price: strike === null ? null : strike + (premium ?? 0), side: sold ? 'sell' : null });
  const [from, to] = [number(o.fromHour), number(o.toHour)];
  const [a, b] = [from ?? 0, to ?? 24];
  const profile = from === null && to === null ? null : Array.from({ length: 24 }, (_, h) => ((a <= b ? h >= a && h < b : h >= a || h < b) ? 1 : 0)).join(', ');
  const offer = (sold: boolean, low: number, high: number | null, suffix = ''): Cells => filled({
    offer: name + suffix, kind: 'settled', ...terms(sold), max_mw: high, min_mw: low > 0 && low !== high ? low : null, signed: low > 0 && low === high ? 'yes' : null, profile,
  });
  if (least >= 0) return [offer(false, least, most)];
  return [...(most === null || most > 0 ? [offer(false, 0, most)] : []), offer(true, most !== null && most < 0 ? -most : 0, -least, most === null || most > 0 ? ', sold' : '')];
}

/** What the old forms hold, as rows with names that are free; null when nothing was entered in them. */
export function oldForm(taken: Partial<Record<TableId, string[]>> = {}): Offered | null {
  const inst = rowOf(held(`${AT}inst`));
  const [ppa, forward, retail] = [rowOf(inst.ppa), rowOf(inst.forward), rowOf(inst.retail)];
  const others = (Array.isArray(held(`${AT}others`)) ? held(`${AT}others`) as unknown[] : []).map(rowOf);
  const at = (key: string) => number(held(AT + key));
  const prices = String(held(`${AT}own-prices`) ?? '').split(/[\s,;]+/).filter(Boolean).map(Number);
  const flexible = rowOf(held(FLEXIBLE));
  const entered = (r: Row, keys: string[]) => Boolean(r.enabled) || keys.some((k) => number(r[k]) !== null);

  const names: Record<string, string[]> = Object.fromEntries(Object.entries(taken).map(([k, v]) => [k, [...(v ?? [])]]));
  const free = (table: string, base: string) => { const name = freeName(base, names[table] ?? []); (names[table] ??= []).push(name); return name; };
  const rows: Tables = {};
  const add = (table: TableId, ...more: Cells[]) => { rows[table] = [...(rows[table] ?? []), ...more]; };
  const said: string[] = [];
  const active = (r: Row) => (r.enabled ? null : 'no');

  const load = at('load-mw');
  const growth = at('growth-pct') ?? 0;
  if (entered(ppa, ['strike', 'maxMw'])) add('offers', filled({ offer: free('offers', 'PPA'), kind: 'settled', structure: 'fixed', price: number(ppa.strike), max_mw: number(ppa.maxMw), active: active(ppa) }));
  if (entered(forward, ['price', 'maxMw'])) add('offers', filled({ offer: free('offers', 'Forward'), kind: 'settled', structure: 'fixed', price: number(forward.price), max_mw: number(forward.maxMw), active: active(forward) }));
  if (entered(retail, ['price'])) {
    add('tariffs', filled({ tariff: free('tariffs', 'Retail'), part: 'energy', line: 'energy', price: number(retail.price), active: active(retail) }));
    said.push('The retail price becomes a tariff. The old form gave it a share of the load in all hours alike; the run now takes it in the hours in which it is the cheapest.');
  }
  others.forEach((o, i) => {
    const name = free('offers', String(o.name || `${String(o.kind ?? 'swap')} ${i + 1}`));
    add('offers', ...contract(o, name));
    if ((number(o.minMw) ?? 0) > 0 && number(o.minMw) !== number(o.maxMw)) said.push(`${name}: the least MW was always bought. Now it is the least size if the run signs it.`);
  });
  const mix = Object.keys(rows).length > 0;
  if (mix) {
    const market = free('offers', 'Market');
    add('offers', filled({ offer: market, kind: 'delivered', structure: 'index', max_mw: load !== null && load > 0 && !held(`${AT}load-shaped`) ? load * (1 + growth / 100) : null }));
    said.push(`The old form bought all that no contract covered at the market price. That is the offer ${market}; its most power must cover the highest load.`);
    if ((names.risk ?? []).length > 0) said.push('The project has a row for risk already, so that of the old form is left out.');
    else {
      add('risk', { risk: free('risk', 'Risk'), cvar_level: at('alpha') ?? 0.95, risk_weight: '0, 1', scenarios: at('bootstrap') ?? 200, seed: at('seed') ?? 7, block_hours: at('block-hours') ?? 24, draws: 'all' });
      said.push('The weights of risk 0 and 1 are the two ends of the old curve. Enter more between them for the points of it.');
      add('scenarios', { scenario: free('scenarios', 'As planned') });
      if (held(`${AT}stress2x`)) add('scenarios', filled({ scenario: free('scenarios', 'Stress'), price_factor: at('stress-multiplier'), price_adder: at('stress-adder') }));
    }
    const share = at('budget-frac');
    if (share !== null && share < 0.999) said.push(`The limit of the risk stood at ${Math.round(100 * share)} % between least risk and least cost. Enter it as the most the CVaR may be, when a run has shown the two ends.`);
  }
  if (load !== null) said.push(`Load to cover: ${load} MW${growth ? `, plus ${growth} %` : ''}${held(`${AT}load-shaped`) ? ', with the shape of the load of the last run' : ''}. The load is now that of the site (page Site).`);
  const good = prices.length > 0 && prices.every(Number.isFinite);
  if (good) said.push('The prices that were typed in are kept as the series Earlier prices, if the model has as many snapshots. Name it on the page Site as the market price.');
  else if (mix) said.push('The prices were those of the last run. On the page Site, name the market price or a stored run.');

  const size = number(flexible.mw);
  if (flexible.ppa) {
    const paid = number(flexible.excessPct);
    add('offers', filled({
      offer: free('offers', 'PPA of flexible demand'), kind: 'delivered', structure: 'fixed', price: number(flexible.strike), max_mw: size, signed: 'yes', profile: String(flexible.generator ?? '').trim(),
      take_share: 1, excess_share: paid === null ? null : paid / 100, renewable: flexible.matching ? 'yes' : null,
    }));
  }
  if (flexible.matching) add('targets', filled({ target: free('targets', 'Hourly matching'), share: 1, matching: 'hour', shortfall_price: number(flexible.unmatchedPrice) }));
  if (flexible.ppa || flexible.matching) said.push('The contract and the matching of Value of flexible demand are now an offer and a target. A run of the site with its flexible demand, and one with Flexible demand stands still, give the two bills.');
  return said.length || Object.keys(rows).length ? { rows, prices: good ? prices : [], said } : null;
}

/** Take the old forms out of the project. */
export function forgetOldForm(): void {
  KEYS.forEach((k) => placeStorage().removeItem(k));
  const flexible = rowOf(held(FLEXIBLE));
  if (FLEXIBLE_TERMS.some((k) => k in flexible)) placeStorage().setItem(FLEXIBLE, JSON.stringify(Object.fromEntries(Object.entries(flexible).filter(([k]) => !FLEXIBLE_TERMS.includes(k)))));
}
