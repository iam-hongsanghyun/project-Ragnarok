/** Merge of another network into this one (`backend/model/build/routes_merge.py`). Acts on the session model, so the caller pushes the working model first (`onSessionSync`). */
import { PLACE_SESSION } from 'app/place/session';
import { postOr } from 'app/utils/postJson';
import type { TransformResult } from 'app/workbook/modelChange';

export interface MergeRequest {
  source: { otherRun: string } | { otherSessionId: string };
  componentsToSkip?: string[];
  withTime: boolean;
}

export function postMerge(r: MergeRequest, sessionId: string = PLACE_SESSION): Promise<TransformResult> {
  const body: Record<string, unknown> = { sessionId, ...r.source, withTime: r.withTime };
  if (r.componentsToSkip && r.componentsToSkip.length > 0) body.componentsToSkip = r.componentsToSkip;
  return postOr('/api/transform/merge', body, 'Merge failed');
}
