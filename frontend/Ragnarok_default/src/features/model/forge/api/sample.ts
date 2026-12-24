/** The written test-run sample (`backend/app/model/temporal/routes.py`). Acts on the session model, so the caller pushes the working model first (`onSessionSync`). */
import type { SamplingConfig, WorkbookModel } from 'lib/types';
import { postOr } from 'lib/utils/postJson';
import { DEFAULT_SESSION_ID } from 'features/core/session/api/session';

export interface SampleResult {
  model: WorkbookModel;
  notes: string[];
  before: { snapshots: number };
  after: { snapshots: number };
  factor: number;
}

export interface SampleRequest { sampling: SamplingConfig; snapshotStart?: number; snapshotCount?: number }

/** Sampling is always switched on for this action: writing the sample is the point. */
export function buildSampleBody(r: SampleRequest, sessionId: string = DEFAULT_SESSION_ID): Record<string, unknown> {
  const options: Record<string, unknown> = { samplingConfig: { ...r.sampling, enabled: true } };
  if (r.snapshotStart !== undefined) options.snapshotStart = r.snapshotStart;
  if (r.snapshotCount !== undefined) options.snapshotCount = r.snapshotCount;
  return { sessionId, options };
}

export function postSample(r: SampleRequest, sessionId: string = DEFAULT_SESSION_ID): Promise<SampleResult> {
  return postOr('/api/transform/sample', buildSampleBody(r, sessionId), 'Sampling failed');
}
