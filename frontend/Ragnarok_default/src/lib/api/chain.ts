/**
 * Chain module (backend/app/routers/chain.py): the plans a rolling run follows (workbook sheet `RAGNAROK_ChainPaths`) and
 * the module's settings.
 *
 * The settings are a project setting: the tab keeps the stated ones in `localStorage` under `CHAIN_SETTINGS_KEY`, which
 * travels with the project (`_app_state`). The backend describes each setting and checks it again at submit.
 */
import { API_BASE } from 'lib/constants';
import { DEFAULT_SESSION_ID } from 'lib/api/session';

/** The app-state key the settings live under (mirrors `backend/app/chain/settings.STATE_KEY`). */
export const CHAIN_SETTINGS_KEY = 'ragnarok:chain:settings';

/** The app-state key of the chain definition (mirrors `backend/app/chain/definition.STATE_KEY`). */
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
  /** `follow`: how a rolling run follows a plan. `mt`: how an MT run makes one. `report`: when the comparison warns. */
  group: 'follow' | 'mt' | 'report';
}

/** Window settings of the ST stage; a missing one is the run setting of the project. */
export interface StSettings {
  window?: 'hours' | 'month';
  windowHours?: number;
  overlapHours?: number;
  lookaheadDays?: number;
}

/** What passes from MT to ST. Without a method or band, the plan and the chain settings decide. */
export interface ChainLink {
  from: string;
  to: string;
  quantity: PathKind;
  method?: string;
  band?: number;
}

export interface ChainDefinition {
  version: 1;
  stages: { id: string; kind: 'dispatch' | 'rolling'; settings?: StSettings }[];
  links: ChainLink[];
}

/** MT to ST with both quantities and the project's own settings (mirrors `definition.standard`). */
export const STANDARD_CHAIN: ChainDefinition = {
  version: 1,
  stages: [{ id: 'mt', kind: 'dispatch' }, { id: 'st', kind: 'rolling', settings: {} }],
  links: [{ from: 'mt', to: 'st', quantity: 'yearly_limits' }, { from: 'mt', to: 'st', quantity: 'storage_level' }],
};

/** Whether a chain can run, and the settings it would run with. */
export interface ChainPreview {
  canRun: boolean;
  problem: string | null;
  /** Limits and storage in the workbook that could get a plan. */
  canPlan: Record<PathKind, number>;
  mt?: { stepHours: number; commitment: string; minStorageHours: number };
  st?: Record<keyof StSettings, number | string | null>;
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
}

export interface ChainFigures {
  /** Load shedding included. */
  cost: number;
  sheddingCost: number;
  shedMwh: number;
  emissionsTco2: number | null;
  averagePrice: number | null;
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

export const deleteChainPath = (kind: PathKind, name: string) => post<{ rowsLeft: number }>('/api/chain/paths/delete', { kind, name });

/** Queue one coarse solve of the run window that makes the plans (an ordinary run with `options.chainStage`). */
export const buildChainPaths = (body: RunBody, settings: ChainSettings) => post<{ id: string; position: number }>(
  '/api/queue', { scenario: body.scenario, options: { ...body.options, chainStage: { kind: 'dispatch' }, chainSettings: settings } },
);

type RunBody = { scenario: object; options: object };

/** Check a chain against the session's model without running it. */
export const previewChain = (body: RunBody, definition: ChainDefinition, settings: ChainSettings) => post<ChainPreview>(
  '/api/chain/preview', { definition, scenario: body.scenario, options: { ...body.options, chainSettings: settings } },
);

/** Queue MT and ST as one run. Its plans stay in the run; the project's own do not change. */
export const runChain = (body: RunBody, definition: ChainDefinition, settings: ChainSettings) => post<{ id: string; position: number }>(
  '/api/queue', { scenario: body.scenario, options: { ...body.options, chainRun: definition, chainSettings: settings } },
);

export const getChainRuns = () => call<{ runs: ChainRunRow[] }>('/api/chain/runs');

/** MT against ST of the chain `run` belongs to. */
export const compareChainRun = (run: string) => call<ChainComparison>(
  `/api/chain/runs/compare?${new URLSearchParams({ session_id: DEFAULT_SESSION_ID, run })}`,
);

/** Queue ST again on the plans of the same MT run. `settings` go over the run's own; MT settings are refused. */
export const rerunChainSt = (run: string, definition: ChainDefinition, settings: ChainSettings) => post<{ id: string; about: string }>(
  '/api/chain/runs/st-again', { run, definition, settings },
);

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
