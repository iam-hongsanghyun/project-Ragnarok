/** Forge bulk adjust. Served by the backend, the same code the MCP tools run; it sends the rows it holds and nothing here writes the session. */
import type { GridRow } from 'lib/types';
import { postJson } from 'lib/utils/postJson';
import type { Adjustment } from 'features/model/forge/logic/adjust';

export interface AdjustResponse {
  sheets: Record<string, GridRow[]>;
  changed: number;
  perAdjustment: number[];
  baseline: Record<string, unknown>;
}

/** Apply adjustments to the given sheets of the model the UI holds. */
export const adjustSheets = (model: Record<string, GridRow[]>, adjustments: Adjustment[]) =>
  postJson<AdjustResponse>('/api/forge/adjust', {
    model,
    adjustments: adjustments.map(({ sheet, attribute, action, amount, filters }) => ({ sheet, attribute, action, amount, filters })),
  });
