/** Merge of another network into this one (`backend/app/model/forge/routes_merge.py`). Acts on the session model, so the caller pushes the working model first (`onSessionSync`). */
import { DEFAULT_SESSION_ID } from 'features/core/session/api/session';
import { postOr } from 'lib/utils/postJson';
import type { TransformResult } from 'features/model/forge/logic/modelChange';

export interface MergeRequest {
  source: { otherRun: string } | { otherSessionId: string };
  componentsToSkip?: string[];
  withTime: boolean;
}

export function postMerge(r: MergeRequest, sessionId: string = DEFAULT_SESSION_ID): Promise<TransformResult> {
  const body: Record<string, unknown> = { sessionId, ...r.source, withTime: r.withTime };
  if (r.componentsToSkip && r.componentsToSkip.length > 0) body.componentsToSkip = r.componentsToSkip;
  return postOr('/api/transform/merge', body, 'Merge failed');
}
