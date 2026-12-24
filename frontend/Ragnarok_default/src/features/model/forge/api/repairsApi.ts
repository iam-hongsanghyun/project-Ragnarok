/** Repairs of the session's workbook, each a visible action: fill `discount_rate`, blank placeholder bounds. */
import { DEFAULT_SESSION_ID } from 'features/core/session/api/session';
import { postJson } from 'lib/utils/postJson';

/** Result of the Forge "Fill discount rate" action. */
export interface FillDiscountRateResult {
  filled: number;
  overwritten: number;
  skipped: number;
  sheets: Record<string, number>;
  applied: boolean;
}

/** Forge action behind Settings -> Discount rate: write `discount_rate` into every row that carries an
 *  `overnight_cost` (PyPSA annuitises it with the row's own rate). Previews unless `apply`. */
export async function fillDiscountRate(
  discountRate: number,
  opts: { overwrite?: boolean; apply?: boolean } = {},
): Promise<FillDiscountRateResult> {
  return postJson<FillDiscountRateResult>('/api/forge/fill-discount-rate', {
    discountRate, overwrite: opts.overwrite ?? false, apply: opts.apply ?? false,
  });
}

/** Result of the Forge "Clean placeholder bounds" action. */
export interface CleanPlaceholderBoundsResult {
  cleaned: number;
  cells: { sheet: string; name: string; column: string; value: number }[];
  sheets: Record<string, number>;
  applied: boolean;
}

/** Forge action behind the model-check warning: blank every finite 1e9+ bound (`p_nom_max`, `e_sum_max`,
 *  `lifetime` ... 1e12 standing for "no limit") so the row takes PyPSA's `inf` default. The run no longer
 *  snaps them itself. Previews unless `apply`. */
export async function cleanPlaceholderBounds(
  opts: { apply?: boolean } = {},
): Promise<CleanPlaceholderBoundsResult> {
  return postJson<CleanPlaceholderBoundsResult>('/api/forge/clean-placeholder-bounds', { sessionId: DEFAULT_SESSION_ID, apply: opts.apply ?? false });
}
