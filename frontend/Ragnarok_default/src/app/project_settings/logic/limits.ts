/**
 * Settings → Limits: how much work one request or study may do. Every limit starts blank, which means no limit; only a
 * number the user enters applies. The keys match the server's (`backend/app/project_settings/limits.py`), which applies them.
 */
import { SETTINGS_CONFIG } from 'app/constants';

export type LimitKey =
  | 'limitSitingCandidates' | 'limitEssSteps' | 'limitBidSteps' | 'limitFinanceYears' | 'limitCompareRuns' | 'limitDemandYears'
  | 'limitDatasetSites' | 'limitMatrixSites' | 'limitStructureSites' | 'limitLagHours' | 'limitMatrixBranches'
  | 'limitMgaCarriers' | 'limitResultRows' | 'limitStatisticsTimes' | 'limitChartSeries' | 'limitUploadMb' | 'limitUnzippedMb'
  | 'limitRunFileMb' | 'limitJournalEntries' | 'limitJournalMb' | 'limitUndoSteps';

/** Absent key = no limit. */
export type Limits = Partial<Record<LimitKey, number>>;

export const LIMIT_FIELDS: Array<{ key: LimitKey; label: string; unit: string; hint: string }> = [
  { key: 'limitSitingCandidates', label: 'Siting weather points', unit: 'points', hint: 'Most points Siting fetches weather for at once. A larger grid is cut to this many and says so; without a grid, more places are refused.' },
  { key: 'limitEssSteps', label: 'ESS sweep steps', unit: 'steps', hint: 'Most battery sizes the ESS business case solves. A longer sweep is cut to this and the result says so.' },
  { key: 'limitBidSteps', label: 'Bid sweep steps', unit: 'steps', hint: 'Most markups the optimal-bid sweep solves. A longer sweep is cut to this and the result says so.' },
  { key: 'limitFinanceYears', label: 'Company finance horizon', unit: 'years', hint: 'Longest cash flow in company finance. A longer asset lifetime is cut to this and the result says so.' },
  { key: 'limitCompareRuns', label: 'Runs compared side by side', unit: 'runs', hint: 'Most runs in Analytics → Comparison.' },
  { key: 'limitDemandYears', label: 'Demand database years', unit: 'years', hint: 'Most years read from the demand database in one request. More are refused.' },
  { key: 'limitDatasetSites', label: 'Screening dataset sites', unit: 'sites', hint: 'Most sites or regions in one uploaded screening dataset. More are refused.' },
  { key: 'limitMatrixSites', label: 'Screening analysis sites', unit: 'sites', hint: 'Most sites in one correlation, cluster or portfolio analysis. More are refused.' },
  { key: 'limitStructureSites', label: 'Screening region structure sites', unit: 'sites', hint: 'Most sites in one region-structure analysis. More are refused.' },
  { key: 'limitLagHours', label: 'Screening longest lag', unit: 'hours', hint: 'Longest lag of the lagged correlation. A longer one is refused.' },
  { key: 'limitMatrixBranches', label: 'Network matrix size', unit: 'branches', hint: 'Network analysis leaves out a matrix with more branches or buses than this and says so.' },
  { key: 'limitMgaCarriers', label: 'Near-optimal carriers', unit: 'carriers', hint: 'Most carriers the near-optimal study (MGA) explores, two solves each. The rest are named in the result.' },
  { key: 'limitResultRows', label: 'Result table rows', unit: 'rows', hint: 'Most rows of a ranked result table: LMP lines, worst adequacy periods, fuel-cost notes, frequent column values, climate-risk sectors. A shorter table says so.' },
  { key: 'limitStatisticsTimes', label: 'Statistics time steps', unit: 'steps', hint: 'Most time steps of one statistics time series. A longer one is averaged into this many and says so.' },
  { key: 'limitChartSeries', label: 'Series in one chart', unit: 'series', hint: 'Most lines or bar groups in one chart: buses, companies, sites, input columns. The chart says how many it leaves out.' },
  { key: 'limitUploadMb', label: 'Uploaded file size', unit: 'MB', hint: 'Largest screening dataset, Siting potential, plugin, plugin data file or tab module. A larger file is refused.' },
  { key: 'limitUnzippedMb', label: 'Unzipped plugin size', unit: 'MB', hint: 'Largest size a plugin or tab module may unzip to. Blank keeps the guard of the server: 500 MB for a plugin, 200 MB for a tab module.' },
  { key: 'limitRunFileMb', label: 'Run file loaded whole', unit: 'MB', hint: 'Largest stored run a result card loads whole. A card of a larger run is refused. Use it when the server has little memory.' },
  { key: 'limitJournalEntries', label: 'Edit history entries', unit: 'entries', hint: 'Most edits kept in the Journal. The oldest are removed when a new edit is made.' },
  { key: 'limitJournalMb', label: 'Edit history size', unit: 'MB', hint: 'Most disk space of the Journal\'s undo copies. The oldest edits can then no longer be undone.' },
  { key: 'limitUndoSteps', label: 'Undo steps on the screen', unit: 'steps', hint: 'Most edits the Undo button goes back.' },
];

/** `limits` with `key` set; blank or below 1 removes it (no limit). */
export function withLimit(limits: Limits | undefined, key: LimitKey, value: number | null): Limits {
  const next = { ...limits };
  if (value === null || value < 1) delete next[key];
  else next[key] = Math.floor(value);
  return next;
}

/** The stored limit, for a screen that checks it before asking the server; `null` = no limit. */
export function readLimit(key: LimitKey): number | null {
  try {
    const limits = (JSON.parse(localStorage.getItem(SETTINGS_CONFIG.storageKey) ?? '{}') as { limits?: Limits }).limits;
    const value = Number(limits?.[key]);
    return Number.isFinite(value) && value >= 1 ? value : null;
  } catch {
    return null;
  }
}

/** The first rows the limit allows, and the sentence that says so when it cut (`''` = nothing was left out). */
export function headOf<T>(rows: T[], key: LimitKey, what: string): { shown: T[]; note: string } {
  const cap = readLimit(key);
  if (cap === null || rows.length <= cap) return { shown: rows, note: '' };
  const label = LIMIT_FIELDS.find((f) => f.key === key)?.label ?? key;
  return { shown: rows.slice(0, cap), note: `Showing ${cap} of ${rows.length} ${what}: Settings > Limits > ${label} is ${cap}.` };
}
