/** What a user states about a potential, as the server keeps it (`backend/component/renewables/siting/plan.py`). `null` and '' = not stated. */

export interface Terms {
  overnightCost: number | null;
  lifetime: number | null;
  fixedCost: number | null;
  marginalCost: number | null;
  leadYears: number | null;
  finance: string;
  owner: string;
  buildingYears: number | null;
  debtEnergy: number | null;
  co2: number | null;
  priority: string;
}

/** What the cells of a raster hold. */
export interface Raster {
  band: number | null;
  holds: '' | 'mw' | 'mw_per_km2' | 'share' | 'percent';
  mwPerKm2: number | null;
  nodata: number | null;
  second: '' | 'availability' | 'availability_percent' | 'class';
  secondLayer: string;
  secondBand: number | null;
}

/** What the file chooser offers; the server says what it can read. */
export const ACCEPT = '.csv,.xlsx,.zip,.gpkg,.geojson,.json,.geojsonl,.topojson,.kml,.kmz,.fgb,.gml,.parquet,.geoparquet,.shp,.shx,.dbf,.prj,.cpg,.tif,.tiff,.asc,.nc,.nc4,.img,.tfw,.aux,.xml';

/** Weights of 12 months x 24 hours; an empty cell counts as 1. */
export type HourTable = Array<Array<number | null>>;

/** Only a stated total enters, and the best places are chosen for it. */
export interface Mix {
  on: boolean;
  by: '' | 'all' | 'region';
  regionColumn: string;
  totalMw: Record<string, number>;
  regionMw: Record<string, Record<string, number>>;
  generationWeight: number | null;
  residualWeight: number | null;
  shape: '' | 'squares' | 'peak' | 'above_zero';
  scope: '' | 'system' | 'region';
  /** Carriers of the plants in the model taken off the load; `null` = not stated, [] = none. */
  standingCarriers: string[] | null;
  generationHours: HourTable | null;
  residualHours: HourTable | null;
}

export interface Plan {
  mapping: Record<string, string>;
  raster: Raster;
  sharing: { method: '' | 'nearest' | 'region'; within: '' | 'nearest' | 'equal' | 'load'; regionColumn: string; maxDistanceKm: number | null };
  buses: { names: string[]; carriers: string[]; minKv: number | null; maxKv: number | null };
  cut: { sizeMw: Record<string, number>; byClass: boolean; bestClass: '' | 'lowest' | 'highest'; wholeUnits: boolean };
  availability: { utcOffset: number | null; missing: '' | 'leave_out' | 'flat'; fill?: '' | 'other_year' | 'between' | 'none'; flat: Record<string, number> };
  weather: { source: string; dateFrom: string; dateTo: string; kinds: Record<string, string>; performanceRatio: number | null; cutIn?: number | null; ratedSpeed?: number | null; cutOut?: number | null; gridPoints: number | null };
  standing: { mode: '' | 'none' | 'column' | 'model'; take: '' | 'best' | 'share' };
  mix: Mix;
  entry: { way: '' | 'expansion' | 'existing' | 'market'; years: number[]; terms: Record<string, Partial<Terms>>; connectionCostPerMwKm: number | null; discountRate: number | null };
}

export type Way = Plan['entry']['way'];

/** `plan` with some fields of one section changed. */
export function change<K extends keyof Plan>(plan: Plan, section: K, fields: Partial<Plan[K]>): Plan {
  return { ...plan, [section]: { ...plan[section], ...fields } };
}

/** `values` with the number of one carrier set, or taken out where the box is empty. */
export function withNumber(values: Record<string, number>, carrier: string, value: number | null): Record<string, number> {
  const { [carrier]: _old, ...rest } = values;
  return value === null ? rest : { ...rest, [carrier]: value };
}

/** `table` with one value in a month (0-11), an hour, both, or, where neither is given, everywhere. */
export function fillHours(table: HourTable, value: number | null, month?: number, hour?: number): HourTable {
  return table.map((row, m) => row.map((old, h) => ((month === undefined || month === m) && (hour === undefined || hour === h) ? value : old)));
}

export const emptyHours = (): HourTable => Array.from({ length: 12 }, () => Array<number | null>(24).fill(null));

/** Terms each way needs or takes, with the unit shown at the box. */
export const TERMS: Record<Exclude<Way, ''>, Array<{ key: keyof Terms; label: string; unit: string; optional?: boolean; text?: boolean }>> = {
  expansion: [
    { key: 'overnightCost', label: 'Overnight cost', unit: '/MW' },
    { key: 'lifetime', label: 'Life', unit: 'years' },
    { key: 'fixedCost', label: 'Fixed cost', unit: '/MW/year', optional: true },
    { key: 'marginalCost', label: 'Variable cost', unit: '/MWh', optional: true },
  ],
  existing: [
    { key: 'marginalCost', label: 'Variable cost', unit: '/MWh', optional: true },
    { key: 'owner', label: 'Owner', unit: '', optional: true, text: true },
  ],
  market: [
    { key: 'overnightCost', label: 'Overnight cost', unit: '/MW' },
    { key: 'lifetime', label: 'Life', unit: 'years' },
    { key: 'fixedCost', label: 'Fixed cost', unit: '/MW/year' },
    { key: 'marginalCost', label: 'Variable cost', unit: '/MWh' },
    { key: 'leadYears', label: 'Decision to operation', unit: 'years' },
    { key: 'finance', label: 'Finance', unit: 'row of SimFinance', text: true },
    { key: 'owner', label: 'Who can build', unit: '', optional: true, text: true },
    { key: 'buildingYears', label: 'Building time', unit: 'years', optional: true },
    { key: 'debtEnergy', label: 'Energy the loan counts on', unit: '0-1', optional: true },
    { key: 'co2', label: 'CO2', unit: 't/MWh', optional: true },
    { key: 'priority', label: 'Priority', unit: '', optional: true, text: true },
  ],
};

/** Years from a text such as "2030, 2040". */
export function yearsOf(text: string): number[] {
  return Array.from(new Set((text.match(/\d{4}/g) ?? []).map(Number))).sort((a, b) => a - b);
}

/** Colour of each bus on the map, by its place in the list, so that no two of a small model look alike. */
export function busColours(buses: string[]): (bus: string) => string {
  const place = new Map(buses.map((b, i) => [b, i]));
  return (bus) => `hsl(${Math.round((210 + (place.get(bus) ?? buses.length) * 137.508) % 360)} 62% 42%)`;
}

/** MW for reading: no more digits than help. */
export function mw(value: number): string {
  return value.toLocaleString('en-US', { maximumFractionDigits: Math.abs(value) < 100 ? 2 : 0 });
}
