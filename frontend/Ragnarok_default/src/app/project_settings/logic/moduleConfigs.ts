/**
 * Settings → Calculation: numbers a module calculates with that are no data of the model (tolerances, seeds, thresholds, window lengths).
 * One object per module, kept in the settings of the project; only what the user changed is stored. Keys and defaults match the server's
 * (`backend/app/project_settings/module_configs.py`), which applies them.
 */
import { SETTINGS_CONFIG } from 'app/constants';

export interface NetworkConfig { kmeansSeed: number; xTol: number; slackWeights: string }
export interface SitingScreeningConfig { lowThreshold: number; worstN: number; maxLagHours: number; frontierPoints: number; maxInterpSteps: number }
export interface ModuleConfigs { networkConfig: NetworkConfig; sitingScreeningConfig: SitingScreeningConfig }
export type ModuleConfigKey = keyof ModuleConfigs;

export interface ConfigField {
  name: string;
  label: string;
  unit: string;
  default: number | string;
  hint: string;
  min?: number;
  max?: number;
  integer?: boolean;
  choices?: string[];
}

export const MODULE_CONFIG_FIELDS: Record<ModuleConfigKey, { title: string; fields: ConfigField[] }> = {
  networkConfig: { title: 'Network', fields: [
    { name: 'kmeansSeed', label: 'k-means seed', unit: '', default: 42, min: 0, max: 4294967295, integer: true, hint: 'Seed of the start centres when buses are clustered with k-means; the same seed gives the same clusters.' },
    { name: 'xTol', label: 'Power flow tolerance', unit: 'p.u.', default: 1e-6, min: 0, hint: 'Newton-Raphson stops when the largest mismatch is below this (power flow, and the AC check after an optimisation).' },
    { name: 'slackWeights', label: 'Slack shared by', unit: '', default: 'p_set', choices: ['p_set', 'p_nom', 'p_nom_opt'], hint: 'What shares the slack among the generators where a run distributes it.' },
  ] },
  sitingScreeningConfig: { title: 'Site screening', fields: [
    { name: 'lowThreshold', label: 'Low output below', unit: 'capacity factor', default: 0.05, min: 0, max: 1, hint: 'An hour below this capacity factor counts as low output.' },
    { name: 'worstN', label: 'Worst hours', unit: 'h', default: 100, min: 1, integer: true, hint: 'Number of hours with the least output that the worst-hours loss is taken over.' },
    { name: 'maxLagHours', label: 'Longest lag', unit: 'h', default: 48, min: 1, integer: true, hint: 'The lagged correlation is calculated from minus to plus this many hours.' },
    { name: 'frontierPoints', label: 'Points of the efficient frontier', unit: 'points', default: 12, min: 0, integer: true, hint: 'Portfolios calculated between the least variance and the highest mean; 0 = no frontier.' },
    { name: 'maxInterpSteps', label: 'Longest gap to interpolate', unit: 'steps', default: 48, min: 0, integer: true, hint: 'Where the gap policy of an upload is interpolate: longer gaps are filled only this far, and the rest is left out.' },
  ] },
};

const defaultOf = (key: ModuleConfigKey) => Object.fromEntries(MODULE_CONFIG_FIELDS[key].fields.map((f) => [f.name, f.default]));

/** The stored part with one field changed; blank or the default removes it. */
export function withConfigValue<K extends ModuleConfigKey>(key: K, stored: Partial<ModuleConfigs[K]> | undefined, name: string, value: number | string | null): Partial<ModuleConfigs[K]> {
  const next: Record<string, unknown> = { ...stored };
  if (value === null || value === '' || value === defaultOf(key)[name]) delete next[name];
  else next[name] = value;
  return next as Partial<ModuleConfigs[K]>;
}

/** Every field: what the project states, and the default for the rest. */
export function readModuleConfig<K extends ModuleConfigKey>(key: K): ModuleConfigs[K] {
  let stored: Record<string, unknown> = {};
  try {
    stored = (JSON.parse(localStorage.getItem(SETTINGS_CONFIG.storageKey) ?? '{}') as Record<string, Record<string, unknown>>)[key] ?? {};
  } catch { /* unreadable settings: the defaults */ }
  const stated = Object.fromEntries(Object.entries(stored).filter(([, v]) => v !== null && v !== undefined));
  return { ...defaultOf(key), ...stated } as unknown as ModuleConfigs[K];
}
