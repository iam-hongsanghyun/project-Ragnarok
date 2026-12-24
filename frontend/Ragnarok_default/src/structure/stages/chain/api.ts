/**
 * Chain module (backend/structure/stages/chain/routes.py): the plans a rolling run follows (workbook sheet `RAGNAROK_ChainPaths`) and
 * the module's settings.
 *
 * The settings are a project setting: the tab keeps the stated ones in `localStorage` under `CHAIN_SETTINGS_KEY`, which
 * travels with the project (`_app_state`). The backend describes each setting and checks it again at submit.
 */
import { API_BASE } from 'app/constants';
import { DEFAULT_SESSION_ID } from 'app/session/api/session';

/** The app-state key the settings live under (mirrors `backend/structure/stages/chain/settings.STATE_KEY`). */
export const CHAIN_SETTINGS_KEY = 'ragnarok:chain:settings';

/** The app-state key of the chain definition (mirrors `backend/structure/stages/chain/definition.STATE_KEY`). */
export const CHAIN_DEFINITION_KEY = 'ragnarok:chain:definition';

export type PathKind = 'yearly_limits' | 'storage_level';
export type SettingValue = string | number;
/** Only the settings the user stated; a missing key means the starting value. */
export type ChainSettings = Record<string, SettingValue>;

export interface ChainSetting {
  key: string;
  label: string;
  value: SettingValue;
  startingValue: SettingValue;
  isSet: boolean;
  unit: string;
  meaning: string;
  /** What was measured when this setting was changed; blank when nothing was. */
  effect: string;
  choices: string[];
  min: number | null;
  /** The value must stay below this; null = no upper bound. */
  below: number | null;
  /** `follow`: how a rolling run follows a plan. `mt`: how an MT run makes one. `report`: when the comparison warns. `pasa`: placing maintenance. `network`: regions of PASA. `lt`: choosing capacities. `outages`: units that fail. `loop`: building to a reliability target. `periods`: what an investment period hands to the next. `water`: the value of water. `sddp`: how SDDP finds it. */
  group: 'follow' | 'mt' | 'report' | 'pasa' | 'network' | 'lt' | 'outages' | 'loop' | 'periods' | 'water' | 'sddp';
  /** Only whole numbers. */
  whole?: boolean;
  /** Any text, not a number. */
  text?: boolean;
}

/** What passes from one stage to another. Without a method or band, the plan and the chain settings decide. */
export interface ChainLink {
  from: string;
  to: string;
  quantity: string;
  method?: string;
  band?: number;
}

export interface ChainStage {
  id: string;
  kind: string;
  /** The stage's own values; one left out is the project's setting. */
  settings?: Record<string, SettingValue>;
}

/** The order of `stages` is the order they run in. */
export interface ChainDefinition {
  version: 1;
  stages: ChainStage[];
  links: ChainLink[];
}

/** A setting a stage may state. `startingValue` null = it is a rolling setting of the run. `onlyWith`: shown when that other setting has that value. */
export interface StageSetting extends Omit<ChainSetting, 'value' | 'startingValue' | 'group'> {
  startingValue: SettingValue | null;
  group: string;
  onlyWith: [string, string] | null;
}

export interface StageKind { kind: string; label: string; meaning: string; settings: StageSetting[] }

/** What can pass from a kind of stage to others. `automatic`: it always passes to every later stage, as it is. */
export interface LinkKind { quantity: string; label: string; from: string; to: string[]; methods: string[]; automatic: boolean }

export interface ChainTemplate { id: string; name: string; stages: string; level: string; meaning: string }

/** What a chain can be made of. The kinds are in the order they can run. */
export interface ChainTables { kinds: StageKind[]; links: LinkKind[]; templates: ChainTemplate[] }

/** Why a chain cannot run. Neither stage nor link = the chain as a whole. */
export interface ChainProblem { stage: string | null; link: { from?: string | null; to?: string | null; quantity?: string | null } | null; message: string }

export interface ChainSeen {
  definition: ChainDefinition;
  /** The template it equals. */
  template: string | null;
  problems: ChainProblem[];
}

/** The links from MT to ST. */
export const planLinks = (definition: ChainDefinition) => definition.links.filter((l) => l.quantity !== 'capacities' && l.quantity !== 'maintenance');

/** LT, PASA, MT and ST with everything that can pass, and the project's own settings (mirrors `definition.standard`). */
export const STANDARD_CHAIN: ChainDefinition = {
  version: 1,
  stages: [{ id: 'lt', kind: 'invest' }, { id: 'pasa', kind: 'adequacy' }, { id: 'mt', kind: 'dispatch' }, { id: 'st', kind: 'rolling', settings: {} }],
  links: [
    { from: 'lt', to: 'pasa', quantity: 'capacities' }, { from: 'lt', to: 'mt', quantity: 'capacities' }, { from: 'lt', to: 'st', quantity: 'capacities' },
    { from: 'pasa', to: 'mt', quantity: 'maintenance' }, { from: 'pasa', to: 'st', quantity: 'maintenance' },
    { from: 'mt', to: 'st', quantity: 'yearly_limits' }, { from: 'mt', to: 'st', quantity: 'storage_level' },
  ],
};

export type SheetRow = Record<string, string | number | null | undefined>;

/** One unit of a placement. `class`: own rows, outage in `p_max_pu`, placed, or nothing to place. */
export interface MaintenanceUnit {
  component: string;
  name: string;
  class: 'schedule' | 'series' | 'place' | 'none';
  reason: string;
  /** MW out during an outage. */
  mw: number;
  outages: SheetRow[];
}

/** Whether PASA kept the operating reserve free, and at most how much of it (MW). */
export interface PasaReserve {
  counted: boolean;
  peakMw: number;
  note: string;
}

/** The regions PASA would use, and what can pass between two of them (mean MW each way). */
export interface PasaRegions {
  method: 'off' | 'column' | 'auto';
  column: string | null;
  /** Sets of regions that are worked out: 2^n - 1. */
  cuts: number;
  note: string;
  regions: { name: string; buses: string[]; peakLoadMw: number; capacityMw: number; storageMw: number }[];
  ties: { from: string; to: string; mw: number; backMw: number; assets: string[] }[];
}

/** What PASA found with transmission limits. LOLE in h per year, unserved energy in MWh per year. */
export interface PasaNetwork extends PasaRegions {
  regions: (PasaRegions['regions'][number] & { lole: number; unservedMwh: number })[];
  /** The cuts that limit supply. `all`: the whole system is short, no tie limits. */
  binding: { regions: string[]; all: boolean; lole: number; unservedMwh: number; importMw: number | null; assets: string[] }[];
  /** LOLE of the same samples without the limits. */
  oneBusLole: number;
}

export interface PlacedMaintenance {
  /** Missing in plans made before PASA could count the reserve. */
  reserve?: PasaReserve;
  units: MaintenanceUnit[];
  placed: number;
  method: string;
  notes: string[];
  /** Highest daily peak of net load plus what is out (MW), without and with the placed outages. */
  peakBefore: number;
  peakAfter: number;
}

export interface MaintenancePlan extends PlacedMaintenance {
  /** The whole new schedule sheet. */
  rows: SheetRow[];
  applied: boolean;
}

export interface MaintenanceInfo {
  schedule: SheetRow[];
  rules: SheetRow[];
  /** Units that need maintenance and have no dates. */
  waiting: string[];
  ruleKinds: string[];
  components: string[];
}

/** Whether a chain can run, and the settings it would run with. */
export interface ChainPreview {
  canRun: boolean;
  problem: string | null;
  /** Limits and storage in the workbook that could get a plan. */
  canPlan: Record<PathKind, number>;
  /** Units PASA would give dates to. */
  waiting?: string[];
  /** Assets LT would choose the capacity of. */
  free?: string[];
  /** Units may retire: LT chooses how much of them is kept. */
  retirement?: boolean;
  /** The chain as it would run; only when it can. */
  definition?: ChainDefinition;
  lt?: { ltStepHours: number; ltCommitment: string };
  mt?: { stepHours: number; commitment: string; minStorageHours: number; inflowScenarios?: number; sddp?: { stages: number; outcomes: number } | null };
  st?: Record<keyof { window?: string; windowHours?: number; overlapHours?: number; lookaheadDays?: number }, number | string | null>;
  /** The units that can fail; empty when outages are off. */
  outages?: { mode: OutageMode; samples: number; pick?: OutagePick; seed: number; units: FailingUnit[] };
  /** Building to a reliability target. */
  adequacy?: { adequacyLoop: 'off' | 'on'; loleTarget: number; loleSamples: number; maxRounds: number };
  /** Investment periods of the pathway; empty for a run of one year. */
  periods?: { period: number; weight: number; years: number }[];
}

export type OutageMode = 'off' | 'average' | 'samples';

/** Which samples ST solves: the first ones drawn, or one from each equal group of PASA's ranking (its middle, or one at random). */
export type OutagePick = 'first' | 'middle' | 'groups';

/** A unit with its forced outage rate (share of time), mean length of an outage (h), and how many units the row stands for. */
export interface FailingUnit {
  component: string;
  name: string;
  rate: number;
  repairHours: number;
  units: number;
  /** Only for a unit that can be partly out: share of time, share of the capacity left, mean length (h). */
  partialRate?: number;
  partialCapacity?: number;
  partialRepairHours?: number;
}

/** One ST run of a chain. ST runs with the same `chain` follow the plans of one MT run. */
export interface ChainRunRow {
  run: string;
  label: string | null;
  savedAt: string | null;
  chain: string;
  /** null = the MT run was deleted. */
  mtRun: string | null;
  /** How ST was set, in one line. */
  about: string;
  /** Investment period in a pathway. */
  period?: number | null;
}

export interface ChainFigures {
  /** Load shedding and the penalty of missing reserve included. */
  cost: number;
  sheddingCost: number;
  shedMwh: number;
  emissionsTco2: number | null;
  averagePrice: number | null;
  /** Reserve that was missing at the shortfall price; null when no reserve could be missing. */
  reserveShortMwh?: number | null;
}

/** One figure over the outage samples. `standardError` is null for one sample. */
export interface Spread {
  mean: number;
  standardError: number | null;
  lowest: number;
  highest: number;
}

/** One time the plans were made again while ST ran. */
export interface PlanUpdate {
  /** The window it was made before, from 1. */
  window: number;
  time: string;
  reason: string;
  /** The plans that were replaced; the others stayed. */
  plans: string[];
  seconds: number;
  /** Why MT could not be solved again; the old plans then stayed. */
  problem: string | null;
}

/** One ST solve with its own outages. The figures are null when its first window had no solution. */
export type OutageSample = { [K in keyof ChainFigures]: number | null } & {
  sample: number; outages: number; failedWindow: number | null;
  /** How often its plans were made again; missing when that was off. */
  planUpdates?: number;
  /** Place in PASA's ranking, 1 = the hardest; null when nothing was ranked. */
  rank?: number | null;
  /** PASA's one-bus test: unserved energy (MWh per year) and smallest reserve margin (MW). */
  unservedMwh?: number | null;
  marginMw?: number | null;
};

export interface ChainOutages {
  mode: OutageMode;
  units: FailingUnit[];
  samples: OutageSample[];
  seed?: number;
  /** Missing in runs made before samples could be ranked: the first ones drawn. */
  pick?: OutagePick;
  /** Samples PASA ranked; 0 = none. */
  ranked?: number;
  /** Null when nothing was ranked. */
  reserve?: PasaReserve | null;
  /** Null on one bus, or when nothing was ranked. */
  network?: PasaNetwork | null;
  /** The sample whose result is stored as the ST run: cost nearest the mean. */
  shown?: number;
  /** Samples without a solution. */
  failed: number[];
  /** null = no samples, or one of them has no solution. */
  spread: Record<keyof ChainFigures, Spread | null> | null;
}

/** What PASA measured in one pass, for the run or for one investment period. MW of firm capacity; LOLE in hours per year. */
export interface AdequacyFigures {
  /** What LT had to build; null in the first pass, which has no requirement. */
  requiredMw: number | null;
  /** What it built, by the capacity credits; null when no credits were needed. */
  firmMw: number | null;
  lole: number;
  standardError: number | null;
  shortfallMw: number;
}

/** One pass of LT and PASA. In a pathway the figures are in `periods`, one entry for each. */
export interface AdequacyPass extends Partial<AdequacyFigures> {
  pass: number;
  investment: number | null;
  periods?: (AdequacyFigures & { period: number })[];
}

export interface ChainAdequacy {
  /** Missing in runs made before PASA could count the reserve. */
  reserve?: PasaReserve;
  /** Null on one bus; in a pathway each period has its own. */
  network?: PasaNetwork | null;
  /** `tolerance`: what is missing is close enough. `rounds`: the limit of LT runs was reached. `fixed`: nothing is extendable. */
  status: 'met' | 'tolerance' | 'rounds' | 'fixed';
  met: boolean;
  target: number;
  /** Measured on the capacities the chain went on with; in a pathway the highest of the periods. */
  lole: number;
  /** The pass the chain went on with. */
  used: number;
  passes: AdequacyPass[];
  /** In a pathway: each investment period in the pass the chain went on with. */
  periods?: (AdequacyFigures & { period: number; met: boolean; peakLoadMw: number; network?: PasaNetwork | null })[];
  /** MW of firm capacity per MW of each asset LT can size. */
  credits: { component: string; name: string; credit: number; period?: number }[];
  samples: number;
  seed: number;
  peakLoadMw: number;
  /** Rows whose single unit is large against the peak load: they fail as one block. */
  large?: { name: string; mw: number; percent: number; period?: number }[];
}

export interface ChosenCapacity {
  component: string;
  name: string;
  carrier: string;
  before: number;
  value: number;
  unit: string;
  /** In a pathway: the investment periods in which the asset exists. */
  periods?: number[];
}

/** One investment period of a pathway: a year of its own after LT. A figure is null when its ST run is deleted or did not finish. */
export interface ChainPeriod {
  period: number;
  /** Factor of the year in the total. */
  weight: number;
  /** Years the period stands for. */
  years: number;
  /** Investment and fixed cost of the assets LT sized that exist in it, for one year. */
  investment: number;
  run: string | null;
  mtRun: string | null;
  /** Cost of ST; with outage samples their mean. */
  cost: number | null;
  shedMwh: number | null;
  emissionsTco2: number | null;
  reserveShortMwh?: number | null;
  mtCost: number | null;
  gapPercent: number | null;
  /** Investment and ST cost of one year. */
  yearCost: number | null;
}

export interface ChainPeriods {
  /** The period of the run that is shown. */
  period: number;
  rows: ChainPeriod[];
  /** Sum of weight times yearCost; null when a period has no result. */
  total: number | null;
  ltCost: number | null;
  /** Without an LT stage: how the limits were divided. */
  limitsNote?: string | null;
  /** The total is at most this far above the best possible cost (%). */
  atMostPercent: number | null;
}

/** The LT run and what the chain costs with its investment. Without `cost` the LT run was deleted. */
export interface ChosenCapacities {
  run: string | null;
  cost?: number;
  reserveShortMwh?: number | null;
  stepHours: number | null;
  commitment: string | null;
  capacities: ChosenCapacity[];
  /** Investment and fixed cost of these assets, for the run window. Part of the LT cost, not of MT and ST. */
  investment: number;
  /** Investment and ST cost; null = ST did not finish. */
  chainCost: number | null;
  /** The chain is at most this far above the best possible cost (%). */
  atMostPercent: number | null;
}

/** How far ST left one plan. */
export interface PlanDistance {
  kind: PathKind;
  name: string;
  method: string;
  band: number | null;
  unit: string;
  end: number;
  plannedEnd: number;
  above: number;
  aboveTime: string;
  below: number;
  belowTime: string;
  /** The larger distance as a share of the plan's largest value. */
  percent: number | null;
}

export interface ChainComparison {
  run: string;
  about: string;
  currency: string;
  st: ChainFigures;
  mt: (ChainFigures & { run: string; stepHours: number | null; commitment: string | null }) | null;
  gapPercent: number | null;
  plans: PlanDistance[];
  /** Values of water of the inflow scenarios; null = MT solved none. */
  water?: WaterValues | null;
  /** What LT chose in this run; null = every capacity was fixed. */
  lt?: ChosenCapacities | null;
  /** Every investment period and their total; null = a run of one year. */
  periods?: ChainPeriods | null;
  /** What PASA placed in this run; null = nothing. */
  maintenance?: PlacedMaintenance | null;
  /** The passes of LT and PASA; null = the chain was not built to a target. */
  adequacy?: ChainAdequacy | null;
  /** Forced outages of this run; null = no unit failed. */
  outages?: ChainOutages | null;
  /** When the plans were made again in this run; null = the setting was off. */
  updates?: PlanUpdate[] | null;
  warnings: string[];
  canRerun: boolean;
}

export interface PathPoint {
  time: string;
  value: number | string | null;
  price?: number | string | null;
}

export interface ChainPath {
  kind: PathKind;
  name: string;
  /** Investment period the plan belongs to; null = a plan for a run of one year. */
  period?: number | null;
  method: string;
  band: number | null;
  /** null = the module setting applies. */
  ownMethod: string | null;
  ownBand: number | null;
  unit: string;
  points: number;
  firstTime: string;
  lastTime: string;
  lastValue: number;
  minPrice: number;
  maxPrice: number;
  rows?: PathPoint[];
}

export interface PathTarget {
  name: string;
  unit: string;
  source: string;
  total?: number | null;
}

export interface ChainPathsInfo {
  paths: ChainPath[];
  /** Why the sheet cannot be read; a run would stop with this. */
  problem: string | null;
  settings: ChainSetting[];
  methods: string[];
  canFollow: Record<PathKind, PathTarget[]>;
  rolling: boolean;
}

/** Parts left out stay as they are; `'default'` clears the path's own method or band. */
export interface PathEdit {
  kind: PathKind;
  name: string;
  period?: number;
  rows?: PathPoint[];
  method?: string;
  band?: number | 'default';
  unit?: string;
}

/** The plans an MT run made. They are stored with that run, not in the project, until they are applied. */
export interface MadePlan {
  /** History name of the run; null = no MT run yet. */
  run: string | null;
  paths: ChainPath[];
  /** Limits and storage without a plan, with the reason. */
  leftOut: string[];
  stepHours?: number;
  commitment?: string;
  runStart?: string;
  runEnd?: string;
  /** The run solved inflow scenarios. */
  hasWaterValues?: boolean;
}

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(`${API_BASE}${path}`, init);
  if (!resp.ok) {
    let detail: unknown = resp.statusText;
    try { detail = (await resp.json())?.detail ?? detail; } catch { /* non-JSON */ }
    throw new Error(typeof detail === 'string' ? detail : JSON.stringify(detail));
  }
  return resp.json() as Promise<T>;
}

const post = <T>(path: string, body: object) => call<T>(path, {
  method: 'POST',
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify({ sessionId: DEFAULT_SESSION_ID, ...body }),
});

export function getChainPaths(only?: { kind: PathKind; name: string }): Promise<ChainPathsInfo> {
  const params = new URLSearchParams({ session_id: DEFAULT_SESSION_ID, ...(only ? { ...only, rows: 'true' } : {}) });
  return call<ChainPathsInfo>(`/api/chain/paths?${params}`);
}

export const setChainPath = (edit: PathEdit) => post<{ path: ChainPath; warning: string | null }>('/api/chain/paths/set', edit);

export const deleteChainPath = (plan: Pick<PathEdit, 'kind' | 'name' | 'period'>) => post<{ rowsLeft: number }>('/api/chain/paths/delete', plan);

/** Queue one coarse solve of the run window that makes the plans (an ordinary run with `options.chainStage`). */
export const buildChainPaths = (body: RunBody, settings: ChainSettings) => post<{ id: string; position: number }>(
  '/api/queue', { scenario: body.scenario, options: { ...body.options, dryRun: false, chainStage: { kind: 'dispatch' }, chainSettings: settings } },
);

type RunBody = { scenario: object; options: object };

/** Check a chain against the session's model without running it. */
export const previewChain = (body: RunBody, definition: ChainDefinition, settings: ChainSettings) => post<ChainPreview>(
  '/api/chain/preview', { definition, scenario: body.scenario, options: { ...body.options, chainSettings: settings } },
);

/** Queue MT and ST as one run. Its plans stay in the run; the project's own do not change. */
export const runChain = (body: RunBody, definition: ChainDefinition, settings: ChainSettings) => post<{ id: string; position: number }>(
  '/api/queue', { scenario: body.scenario, options: { ...body.options, dryRun: false, chainRun: definition, chainSettings: settings } },
);

/** What a chain can be made of, and the templates. */
export const getChainTables = () => call<ChainTables>(`/api/chain?${new URLSearchParams({ session_id: DEFAULT_SESSION_ID, settings: 'true' })}`);

/** What is wrong with a chain, and the template it equals. Nothing is stored. */
export const checkChain = (definition: ChainDefinition) => post<ChainSeen>('/api/chain/definition', { definition, apply: false });

/** The chain a template gives. Nothing is stored. */
export const chainOfTemplate = (template: string) => post<ChainSeen>('/api/chain/definition', { template, apply: false });

export const getChainRuns = () => call<{ runs: ChainRunRow[] }>('/api/chain/runs');

/** MT against ST of the chain `run` belongs to. */
export const compareChainRun = (run: string) => call<ChainComparison>(
  `/api/chain/runs/compare?${new URLSearchParams({ session_id: DEFAULT_SESSION_ID, run })}`,
);

/** Queue ST again on the plans of the same MT run. `settings` go over the run's own; MT settings are refused. */
export const rerunChainSt = (run: string, definition: ChainDefinition, settings: ChainSettings) => post<{ id: string; about: string }>(
  '/api/chain/runs/st-again', { run, definition, settings },
);

/** Write capacities LT chose into the project, as fixed values. */
export const applyCapacities = (run: string) => post<{ capacities: ChosenCapacity[]; applied: boolean }>('/api/chain/capacities/apply', { run });

export const getMaintenance = () => call<MaintenanceInfo>(`/api/chain/maintenance?${new URLSearchParams({ session_id: DEFAULT_SESSION_ID })}`);

/** Where the outages would go; nothing is written. */
export const planMaintenance = (settings: ChainSettings) => post<MaintenancePlan>('/api/chain/maintenance/place', { settings, apply: false });

/** Place them and write the dates into the project. */
export const placeMaintenance = (settings: ChainSettings) => post<MaintenancePlan>('/api/chain/maintenance/place', { settings });

/** The regions of PASA on the capacities of the workbook. Changes nothing. */
export const getPasaRegions = (settings: ChainSettings) => post<PasaRegions>('/api/chain/pasa-regions', { settings });

/** The units that can be partly out; `problem` is what a run would refuse. */
export interface PartialOutagesInfo {
  rows: SheetRow[];
  problem: string | null;
}

export const getPartialOutages = () => call<PartialOutagesInfo>(`/api/chain/partial-outages?${new URLSearchParams({ session_id: DEFAULT_SESSION_ID })}`);

/** Make `rows` all partial outages of the project. */
export const setPartialOutages = (rows: SheetRow[]) => post<PartialOutagesInfo>('/api/chain/partial-outages', { rows });

/** The inflow scenarios of MT. Amounts in MWh, or 1000 m3 for a dam of a cascade. */
export interface InflowScenarios {
  rows: SheetRow[];
  sources: string[];
  /** With the probabilities after division by their sum. */
  used: { name: string; probability: number }[];
  /** What a run would refuse. */
  problem: string | null;
  /** One row per asset and investment period; `period` is null without a pathway. */
  inflow: { name: string; period?: number | null; unit: string; model: number; scenarios: Record<string, number> }[];
  /** Calendar years of the inflow in the model that can be a scenario of the run window. */
  years: number[];
  assets: { name: string; unit: string }[];
  /** Columns of the series sheet, `<scenario>:<asset>`. */
  columns: string[];
  /** Scenarios with columns in the series sheet and no row. */
  leftover: string[];
  series: string;
}

export const getInflowScenarios = () => call<InflowScenarios>(`/api/chain/inflow-scenarios?${new URLSearchParams({ session_id: DEFAULT_SESSION_ID })}`);

/** Replace the scenarios, give one columns with the inflow of the model, or remove the columns of some. */
export const setInflowScenarios = (body: { rows?: SheetRow[]; startSeries?: string; removeSeries?: string[] }) => post<InflowScenarios>('/api/chain/inflow-scenarios', body);

export interface WaterScenario {
  name: string;
  probability: number;
  /** Not solved again: it has the inflow of this scenario; '' = that of the model. */
  sameAs: string | null;
  cost?: number;
  shedMwh?: number;
}

/** Value of stored water of one storage, currency per `unit`. */
export interface WaterStorage<T> {
  name: string;
  unit: string;
  /** Why it got no plan; null = ST gets the mean. */
  reason: string | null;
  mean: T;
  low: T;
  high: T;
  deviation: T;
  /** In the order of the scenarios. */
  scenarios: T[];
}

export interface WaterValues {
  scenarios: WaterScenario[];
  /** Means over time. */
  storages: (WaterStorage<number> & { largestDeviation: number })[];
  /** How ST followed the storage plans; null = they were not passed on. */
  method?: string | null;
  /** Set when MT valued the water with SDDP. */
  sddp?: SddpReport | null;
}

interface SddpStorage<T> {
  name: string;
  unit: string;
  reason: string | null;
  capacity: number;
  value: T;
  valueLow: T;
  valueHigh: T;
  level: T;
  levelLow: T;
  levelP10: T;
  levelP90: T;
  levelHigh: T;
}

/** One storage at every point in time. `curves`: the cost of what comes later by level, at the end of each stage. */
export interface SddpPoints extends SddpStorage<number[]> {
  times: string[];
  curves: { time: string; points: { level: number; cost: number; value: number }[] }[];
}

/** What SDDP found. `bounds` and `forward`: one per iteration. Storages: means over time. */
export interface SddpReport<S = SddpStorage<number>> {
  status: 'converged' | 'iterations';
  iterations: number;
  bound: number;
  mean: number;
  halfWidth: number;
  confidence: number;
  gapPercent: number | null;
  /** Every possible path was solved, so the mean has no interval. */
  exact: boolean;
  paths: number;
  missed: number;
  bounds: number[];
  forward: number[];
  stages: number;
  outcomes: { name: string; probability: number }[];
  cuts: number;
  seconds: number;
  storages: S[];
}

export interface WaterPoints {
  run: string;
  currency: string;
  scenarios: WaterScenario[];
  storages: (WaterStorage<number[]> & { times: string[] })[];
  sddp?: SddpReport<SddpPoints> | null;
}

/** The values of an MT run, or of the MT run of an ST run: means over time. */
export const getWaterValues = (run: string) => call<WaterValues & { currency: string }>(`/api/chain/water-values?${new URLSearchParams({ run, points: 'false' })}`);

/** Every point in time of one storage. */
export const getWaterPoints = (run: string, storage: string) => call<WaterPoints>(`/api/chain/water-values?${new URLSearchParams({ run, storage })}`);

/** Replace the schedule, the limits, or both. */
export const setMaintenance = (sheets: { schedule?: SheetRow[]; rules?: SheetRow[] }) => post<MaintenanceInfo>('/api/chain/maintenance', sheets);

/** The plans of one MT run, or of the newest. */
export function getMadePlan(run?: string): Promise<MadePlan> {
  return call<MadePlan>(`/api/chain/plan?${new URLSearchParams({ session_id: DEFAULT_SESSION_ID, ...(run ? { run } : {}) })}`);
}

/** Write the plans of an MT run into the project: all of them, or those in `names`. */
export const applyMadePlan = (run: string, names?: string[]) => post<{ paths: ChainPath[]; warning: string | null }>('/api/chain/plan/apply', { run, names });

/** Points as text, one per line: time, value, price (tab separated, so a spreadsheet range pastes in and out). */
export function pointsToText(rows: PathPoint[]): string {
  return rows.map((r) => [r.time, r.value ?? '', r.price ?? ''].join('\t').trimEnd()).join('\n');
}

/** The reverse of `pointsToText`; tabs, commas and semicolons separate. Throws with the line number when a line cannot be read. */
export function textToPoints(text: string): PathPoint[] {
  const rows: PathPoint[] = [];
  text.split(/\r?\n/).forEach((line, i) => {
    if (!line.trim()) return;
    const [time, value, price, ...rest] = line.split(line.includes('\t') ? '\t' : /[,;]/).map((c) => c.trim());
    if (rows.length === 0 && /^(time|snapshot|date)$/i.test(time)) return; // a pasted header
    const number = (cell: string | undefined, what: string) => {
      const n = Number(cell);
      if (!cell || !Number.isFinite(n)) throw new Error(`Line ${i + 1}: ${what} ${JSON.stringify(cell ?? '')} is not a number.`);
      return n;
    };
    if (!time || rest.some(Boolean)) throw new Error(`Line ${i + 1}: write time, value, price.`);
    rows.push({ time, value: number(value, 'value'), ...(price ? { price: number(price, 'price') } : {}) });
  });
  return rows;
}
