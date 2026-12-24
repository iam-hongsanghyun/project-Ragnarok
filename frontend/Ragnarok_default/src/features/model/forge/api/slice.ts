/** Slice of the network: a snapshot window, some buses, or both (`backend/app/model/forge/routes_reduction.py`). Acts on the session model, so the caller pushes the working model first (`onSessionSync`). */
import { DEFAULT_SESSION_ID } from 'features/core/session/api/session';
import { postOr } from 'lib/utils/postJson';
import type { TransformResult } from 'features/model/forge/logic/modelChange';

export interface SliceRequest { start?: string; end?: string; buses?: string[] }

/** Window ends are snapshot labels (inclusive); an empty field leaves that side open. */
export function buildSliceBody(r: SliceRequest, sessionId: string = DEFAULT_SESSION_ID): Record<string, unknown> {
  const body: Record<string, unknown> = { sessionId };
  if (r.start?.trim()) body.start = r.start.trim();
  if (r.end?.trim()) body.end = r.end.trim();
  if (r.buses && r.buses.length > 0) body.buses = r.buses;
  return body;
}

export function postSlice(r: SliceRequest, sessionId: string = DEFAULT_SESSION_ID): Promise<TransformResult> {
  return postOr('/api/transform/slice', buildSliceBody(r, sessionId), 'Slice failed');
}
