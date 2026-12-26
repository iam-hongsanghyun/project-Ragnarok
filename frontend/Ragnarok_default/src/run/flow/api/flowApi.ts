/** REST API client and browser file download/parse helpers for Flow (`/api/flow`). */
import { API_BASE } from 'app/constants';
import { DEFAULT_SESSION_ID } from 'app/session/api/session';
import type { FlowDefinition, FlowPackage, FlowPlan } from '../logic/types';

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

export async function fetchFlow(sessionId = DEFAULT_SESSION_ID): Promise<{ saved: boolean; flow: FlowDefinition; plan: FlowPlan }> {
  const resp = await fetch(`${API_BASE}/api/flow?session_id=${encodeURIComponent(sessionId)}`);
  return jsonOrThrow(resp);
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
