/** REST API client and browser file download/parse helpers for Flow (`/api/flow`). */
import { PLACE_SESSION } from 'app/place/session';
import { API_BASE } from 'app/constants';
import type { GridRow } from 'app/types';
import type { AssumptionRow, FlowAssumptionsSummary, FlowDefinition, FlowLoopState, FlowModule, SolveChoice, FlowPackage, FlowPlan, FlowWaiting } from '../logic/types';

export const ASSUMPTIONS_SHEET = 'RAGNAROK_Assumptions';

async function jsonOrThrow<T>(resp: Response): Promise<T> {
  if (!resp.ok) {
    let detail = `HTTP ${resp.status}`;
    try {
      const body = (await resp.json()) as { detail?: string };
      if (body?.detail) detail = body.detail;
    } catch {
      // ignore
    }
    throw new Error(detail);
  }
  return resp.json() as Promise<T>;
}

export async function fetchFlow(sessionId = PLACE_SESSION): Promise<{
  saved: boolean;
  flow: FlowDefinition;
  plan: FlowPlan;
  assumptions?: AssumptionRow[];
  assumptionsSummary?: FlowAssumptionsSummary;
}> {
  const resp = await fetch(`${API_BASE}/api/flow?session_id=${encodeURIComponent(sessionId)}`);
  return jsonOrThrow(resp);
}

/** Read ``RAGNAROK_Assumptions`` rows via the existing session sheet API (``[]`` when absent). */
export async function fetchAssumptionsSheet(sessionId = PLACE_SESSION): Promise<AssumptionRow[]> {
  const resp = await fetch(
    `${API_BASE}/api/session/sheet/${ASSUMPTIONS_SHEET}?session_id=${encodeURIComponent(sessionId)}&offset=0&limit=100000`,
  );
  if (resp.status === 404) return [];
  const body = await jsonOrThrow<{ rows?: Array<Record<string, unknown>> }>(resp);
  return (body.rows ?? []).map((r) => ({
    key: String(r.key ?? ''),
    value: (r.value ?? '') as number | string | boolean,
    unit: String(r.unit ?? ''),
    category: String(r.category ?? ''),
    source: String(r.source ?? ''),
    notes: String(r.notes ?? ''),
  }));
}

/** Replace ``RAGNAROK_Assumptions`` rows via the existing ``PATCH /api/session/sheet/RAGNAROK_Assumptions`` endpoint. */
export async function saveAssumptionsSheet(
  rows: AssumptionRow[],
  sessionId = PLACE_SESSION,
): Promise<AssumptionRow[]> {
  const existing = await fetchAssumptionsSheet(sessionId);
  const ops: Array<Record<string, unknown>> = [];
  if (existing.length > 0) {
    ops.push({ op: 'deleteRows', rows: existing.map((_, idx) => idx) });
  }
  const normalized = rows
    .map((r) => ({ ...r, key: r.key.trim() }))
    .filter((r) => r.key.length > 0);
  for (const row of normalized) {
    ops.push({
      op: 'addRow',
      values: {
        key: row.key,
        value: row.value,
        unit: row.unit,
        category: row.category,
        source: row.source,
        notes: row.notes,
      },
    });
  }
  const resp = await fetch(`${API_BASE}/api/session/sheet/${ASSUMPTIONS_SHEET}`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ sessionId, ops }),
  });
  await jsonOrThrow(resp);
  return normalized;
}

export async function saveFlowRemote(
  flow: FlowDefinition,
  sessionId = PLACE_SESSION,
): Promise<{ saved: boolean; flow: FlowDefinition; plan: FlowPlan }> {
  const resp = await fetch(`${API_BASE}/api/flow`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ sessionId, flow }),
  });
  return jsonOrThrow(resp);
}

export async function planFlowRemote(
  flow?: FlowDefinition,
  targetNodeIds?: string[],
  force = false,
  sessionId = PLACE_SESSION,
): Promise<FlowPlan> {
  const resp = await fetch(`${API_BASE}/api/flow/plan`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ sessionId, flow, targetNodeIds, force }),
  });
  return jsonOrThrow(resp);
}

export async function runFlowRemote(
  opts: { targetNodeIds?: string[]; force?: boolean; dryRun?: boolean; sessionId?: string } = {},
): Promise<{
  flow: FlowDefinition;
  dryRun: boolean;
  submittedJobs: Array<{ nodeId: string; iteration: string; jobId: string; label: string }>;
  variables: Record<string, unknown>;
  evaluations: Array<Record<string, unknown>>;
  waiting: FlowWaiting[];
  loops?: FlowLoopState[];
  plan: FlowPlan;
}> {
  const resp = await fetch(`${API_BASE}/api/flow/run`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      sessionId: opts.sessionId ?? PLACE_SESSION,
      targetNodeIds: opts.targetNodeIds,
      force: opts.force ?? false,
      dryRun: opts.dryRun ?? false,
    }),
  });
  return jsonOrThrow(resp);
}

export async function exportFlowRemote(
  includeModel = false,
  sessionId = PLACE_SESSION,
): Promise<FlowPackage> {
  const resp = await fetch(`${API_BASE}/api/flow/export`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ sessionId, includeModel }),
  });
  return jsonOrThrow(resp);
}

export async function importFlowRemote(
  pkg: FlowPackage | FlowDefinition,
  loadModel = false,
  sessionId = PLACE_SESSION,
): Promise<{ flow: FlowDefinition; modelLoaded: boolean; plan: FlowPlan }> {
  const resp = await fetch(`${API_BASE}/api/flow/import`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ sessionId, package: pkg, loadModel }),
  });
  return jsonOrThrow(resp);
}

// ── modules and cases ───────────────────────────────────────────────────────
// Every call works on the Flow it is given and saves nothing: the screen saves it, or the window of a case does when the user says so.

async function post<T>(path: string, body: object): Promise<T> {
  return jsonOrThrow<T>(await fetch(`${API_BASE}/api/flow/${path}`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ sessionId: PLACE_SESSION, ...body }),
  }));
}

export interface ChangedFlow { flow: FlowDefinition; plan: FlowPlan; groupId?: string; caseId?: string; removed?: string[] }
export type Under = string[] | 'all' | undefined;
/** Where a difference is: a cell, a row, a series, a sheet, or a setting and its field. */
export interface CaseRef { sheet?: string; row?: Record<string, unknown>; column?: string; series?: string; setting?: string; field?: string }
export interface CaseChange { sheet: string; row?: Record<string, unknown>; series?: string; values?: Record<string, unknown> | number[]; remove?: boolean }

export interface FlowModules { modules: FlowModule[]; solveChoices: SolveChoice[] }
export const fetchFlowModules = async (): Promise<FlowModules> =>
  jsonOrThrow<FlowModules>(await fetch(`${API_BASE}/api/flow/modules?session_id=${encodeURIComponent(PLACE_SESSION)}`));
export const addModule = (flow: FlowDefinition, module: string, opts: { under?: Under; solves?: string; into?: string } = {}) => post<ChangedFlow>('modules', { flow, module, ...opts });
export const addCase = (flow: FlowDefinition, groupId: string, opts: { copyOf?: string; under?: Under } = {}) => post<ChangedFlow>('cases/add', { flow, groupId, ...opts });
export const changeCase = (flow: FlowDefinition, groupId: string, caseId: string, change: {
  changes?: CaseChange[]; settings?: Record<string, unknown>; reset?: string[]; takeBack?: CaseRef[] | 'all'; keep?: boolean; under?: Under;
}) => post<ChangedFlow>('cases/change', { flow, groupId, caseId, ...change });
export const applyCase = (flow: FlowDefinition, groupId: string, caseId: string) =>
  post<{ applied: { sheets: string[]; settings: string[]; notes: string[] }; plan: FlowPlan }>('cases/apply', { flow, groupId, caseId });

export type CellValue = string | number | boolean | null | undefined;
export interface ComparedCell { column: string; project: CellValue; cases: Record<string, CellValue>; stored: string[]; differs: string[] }
export interface ComparedRow { row: Record<string, unknown>; label: string; there: Record<string, boolean>; stored: Record<string, string>; cells: ComparedCell[] }
export interface Spread { count?: number; min?: number | null; mean?: number | null; max?: number | null }
export interface ComparedSeries { sheet: string; series: string; there: Record<string, boolean>; stored: Record<string, string>; differs: string[]; project: Spread | null; cases: Record<string, Spread | null> }
export interface ComparedSetting { setting: string; field?: string; project: unknown; cases: Record<string, unknown>; stored: string[]; differs: string[] }
export interface CompareAnswer {
  cases: { id: string; name: string; keptAt: string | null; problems: { text: string }[]; notes: string[] }[];
  tables: { sheet: string; whole: boolean; differs: string[]; rows: ComparedRow[] }[];
  series: ComparedSeries[];
  settings: ComparedSetting[];
}
export const compareCases = (flow: FlowDefinition, groupId: string, all: boolean) => post<CompareAnswer>('cases/compare', { flow, groupId, all });

/** The copy of the project in which the pages edit a case. `base`: the rows its differences are seen against, by sheet. */
export interface OpenedPlace { place: string; base: Record<string, GridRow[]>; problems: { text: string }[]; notes: string[] }
export const openPlace = (flow: FlowDefinition, groupId: string, caseId: string) => post<OpenedPlace>('cases/place/open', { flow, groupId, caseId });
export const collectPlace = (flow: FlowDefinition, groupId: string, caseId: string, place: string) =>
  post<ChangedFlow>('cases/place/collect', { flow, groupId, caseId, place });
/** The pages are open there: what is written from now on is an edit. */
export const beginPlace = (place: string) => post<{ begun: boolean }>('cases/place/begin', { place });
export const closePlace = async (place: string): Promise<void> => {
  await fetch(`${API_BASE}/api/flow/cases/place/close`, { method: 'POST', keepalive: true, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ place }) });
};

/** Trigger a browser download of a `.flow.json` package. */
export function downloadFlowJson(pkg: FlowPackage): void {
  const base = (pkg.flow.name || 'project').replace(/[^a-zA-Z0-9_-]+/g, '_').replace(/^_+|_+$/g, '') || 'project';
  const suffix = pkg.mode === 'package' ? '.full.flow.json' : '.flow.json';
  const blob = new Blob([JSON.stringify(pkg, null, 2)], { type: 'application/json' });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = `${base}${suffix}`;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  URL.revokeObjectURL(url);
}
