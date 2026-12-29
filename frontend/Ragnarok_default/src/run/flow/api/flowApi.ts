/** REST API client and browser file download/parse helpers for Flow (`/api/flow`). */
import { API_BASE } from 'app/constants';
import { DEFAULT_SESSION_ID } from 'app/session/api/session';
import type { AssumptionRow, FlowAssumptionsSummary, FlowDefinition, FlowPackage, FlowPlan } from '../logic/types';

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

export async function fetchFlow(sessionId = DEFAULT_SESSION_ID): Promise<{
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
export async function fetchAssumptionsSheet(sessionId = DEFAULT_SESSION_ID): Promise<AssumptionRow[]> {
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
    status: (['verified', 'uncalibrated', 'placeholder'].includes(String(r.status))
      ? String(r.status)
      : 'uncalibrated') as AssumptionRow['status'],
    source: String(r.source ?? ''),
    notes: String(r.notes ?? ''),
  }));
}

/** Replace ``RAGNAROK_Assumptions`` rows via the existing ``PATCH /api/session/sheet/RAGNAROK_Assumptions`` endpoint. */
export async function saveAssumptionsSheet(
  rows: AssumptionRow[],
  sessionId = DEFAULT_SESSION_ID,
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
        status: row.status,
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
  sessionId = DEFAULT_SESSION_ID,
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
  sessionId = DEFAULT_SESSION_ID,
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
  plan: FlowPlan;
}> {
  const resp = await fetch(`${API_BASE}/api/flow/run`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      sessionId: opts.sessionId ?? DEFAULT_SESSION_ID,
      targetNodeIds: opts.targetNodeIds,
      force: opts.force ?? false,
      dryRun: opts.dryRun ?? false,
    }),
  });
  return jsonOrThrow(resp);
}

export async function exportFlowRemote(
  includeModel = false,
  sessionId = DEFAULT_SESSION_ID,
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
  sessionId = DEFAULT_SESSION_ID,
): Promise<{ flow: FlowDefinition; modelLoaded: boolean; plan: FlowPlan }> {
  const resp = await fetch(`${API_BASE}/api/flow/import`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ sessionId, package: pkg, loadModel }),
  });
  return jsonOrThrow(resp);
}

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
