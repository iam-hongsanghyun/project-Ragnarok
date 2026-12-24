/** Names of the workbook sheets that hold settings of a run, and of the sheets with piecewise curves. */
export const PATHWAY_CONFIG_SHEET = 'RAGNAROK_Pathway';
export const PATHWAY_PERIODS_SHEET = 'RAGNAROK_PathwayPeriods';
export const ROLLING_CONFIG_SHEET = 'RAGNAROK_Rolling';
export const SCENARIO_SHEET = 'RAGNAROK_Scenarios';
export const CARBON_LIBRARY_SHEET = 'RAGNAROK_CarbonSchedules';

export const PW_SUFFIX = '-pw';

/** `generators-marginal_cost-pw` -> { listSheet, attribute }; null when it is not a curve sheet. */
export function parsePiecewiseSheetName(sheet: string): { listSheet: string; attribute: string } | null {
  if (!sheet.endsWith(PW_SUFFIX)) return null;
  const body = sheet.slice(0, -PW_SUFFIX.length);
  const dash = body.indexOf('-');
  if (dash <= 0 || dash === body.length - 1) return null;
  return { listSheet: body.slice(0, dash), attribute: body.slice(dash + 1) };
}

export const isPiecewiseSheet = (sheet: string): boolean => parsePiecewiseSheetName(sheet) !== null;
