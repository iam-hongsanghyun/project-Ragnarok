/** Slice of the network: a snapshot window, some buses, or both (`backend/component/network/reduction/routes.py`). Acts on the session model, so the caller pushes the working model first (`onSessionSync`). */
import { PLACE_SESSION } from 'app/place/session';
import { postOr } from 'app/utils/postJson';
import type { TransformResult } from 'app/workbook/modelChange';

export interface SliceRequest { start?: string; end?: string; buses?: string[] }

/** Window ends are snapshot labels (inclusive); an empty field leaves that side open. */
export function buildSliceBody(r: SliceRequest, sessionId: string = PLACE_SESSION): Record<string, unknown> {
  const body: Record<string, unknown> = { sessionId };
  if (r.start?.trim()) body.start = r.start.trim();
  if (r.end?.trim()) body.end = r.end.trim();
  if (r.buses && r.buses.length > 0) body.buses = r.buses;
  return body;
}

export function postSlice(r: SliceRequest, sessionId: string = PLACE_SESSION): Promise<TransformResult> {
  return postOr('/api/transform/slice', buildSliceBody(r, sessionId), 'Slice failed');
}
