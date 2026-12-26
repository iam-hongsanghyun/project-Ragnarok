/** Guidance for the growth limits of a carrier (P27): the checks of the server's `validate_model` (`backend/market/policy/constraints/constraint_checks.py`) while the user types. */
export interface GrowthHint {
  severity: 'error' | 'warning';
  message: string;
}

/** Why a carrier's growth limit would not bind (mirrors `check_growth_limits`). */
export function growthLimitHint(
  attribute: 'max_growth' | 'max_relative_growth',
  value: unknown,
  pathwayEnabled: boolean,
): GrowthHint | null {
  if (value === undefined || value === null || value === '') return null;
  const v = Number(value);
  if (!Number.isFinite(v)) return null; // inf = unlimited
  if (attribute === 'max_relative_growth' && v === 0) return null; // PyPSA default: unlimited
  if (v < 0) return { severity: 'error', message: `${attribute} is negative.` };
  if (!pathwayEnabled) {
    return { severity: 'warning', message: 'Limits new capacity per investment period; no effect on a single-period run.' };
  }
  return null;
}
