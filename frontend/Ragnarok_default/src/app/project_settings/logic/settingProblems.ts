/**
 * The project's run modes that a run would refuse, each with the run's own reason
 * (`GET /api/session/run-settings/problems`). Nothing is blocked or changed: a project opens as it was saved and
 * what a person typed stays; the reason is shown on the page of the setting (`SettingProblemsNote`) and nowhere else.
 * What stops a run is said in the run box, for what is chosen there (`run/queue`).
 *
 * Read again after the settings or the model were stored in the project, so it describes what a run would use.
 */
import { API_BASE } from 'app/constants';
import { DEFAULT_SESSION_ID } from 'app/session/api/session';

export interface SettingProblem {
  setting: string;
  reason: string;
}

/** Settings section that holds a run option. */
export const SECTION_OF_SETTING: Record<string, string> = {
  backend: 'solver',
  pathwayConfig: 'planning',
  rollingConfig: 'rolling',
  dayAheadConfig: 'dayAhead',
  retirementConfig: 'retirement',
  capacityMarketConfig: 'capacityMarket',
  procurementConfig: 'procurementSite',
  samplingConfig: 'sampling',
  stochasticConfig: 'stochastic',
  securityConstrainedConfig: 'sclopf',
  reserveConfig: 'reserve',
  powerFlowConfig: 'powerflow',
  marketSimConfig: 'marketsim',
  contingencyConfig: 'contingency',
  mgaConfig: 'mga',
  outageMcConfig: 'outageMc',
  correlatedSamplingConfig: 'correlatedSampling',
  rampConfig: 'ramp',
  elccConfig: 'elcc',
  convergenceConfig: 'convergence',
  lmpDecompositionConfig: 'lmpDecomposition',
  demandResponseConfig: 'demandResponse',
  merchantConfig: 'merchant',
  bidStrategyConfig: 'bidding',
  assetSwapConfig: 'assetSwap',
  essConfig: 'ess',
  ppaConfig: 'ppa',
  iterativeExpansion: 'iterativeExpansion',
  twoStage: 'twoStage',
  cofiringConfig: 'cofiring',
};

let problems: SettingProblem[] = [];
let latest = 0;
const listeners = new Set<() => void>();

const same = (a: SettingProblem[], b: SettingProblem[]) => JSON.stringify(a) === JSON.stringify(b);

export async function refreshSettingProblems(sessionId: string = DEFAULT_SESSION_ID): Promise<void> {
  latest += 1;
  const mine = latest;
  try {
    const resp = await fetch(`${API_BASE}/api/session/run-settings/problems?session_id=${encodeURIComponent(sessionId)}`);
    if (!resp.ok) return;
    const next = ((await resp.json()) as { problems?: SettingProblem[] }).problems ?? [];
    if (mine !== latest || same(next, problems)) return; // a later change is being read
    problems = next;
    listeners.forEach((listener) => listener());
  } catch {
    /* backend unreachable: what is shown stays */
  }
}

export const settingProblems = (): SettingProblem[] => problems;

export const subscribeSettingProblems = (listener: () => void) => {
  listeners.add(listener);
  return () => { listeners.delete(listener); };
};
