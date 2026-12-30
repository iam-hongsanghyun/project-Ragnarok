/**
 * Settings → Thresholds: where a check says "too much" or "too little", and the terms of the automatic storage price. An empty box
 * takes the start value shown in it. The keys and start values match the server's (`backend/app/setting_defaults/thresholds.py`).
 */
import { SETTINGS_CONFIG } from 'app/constants';

export type ThresholdKey =
  | 'thresholdSupplyGapShare'
  | 'thresholdSupplyGapMw'
  | 'thresholdSocPenaltyFactor'
  | 'thresholdSocPenaltyShedShare'
  | 'thresholdSocPenaltyNoCost'
  | 'thresholdCongestedPct'
  | 'thresholdValueMax'
  | 'thresholdValueMin';

/** Absent key = the start value. */
export type Thresholds = Partial<Record<ThresholdKey, number>>;

export const THRESHOLD_FIELDS: Array<{ key: ThresholdKey; label: string; unit: string; start: number; hint: string }> = [
  { key: 'thresholdSupplyGapShare', label: 'Unserved load that refuses a solve', unit: 'share of load', start: 0.01, hint: 'A solve is refused when the supply of a snapshot falls short of its load by more than this share plus the MW below.' },
  { key: 'thresholdSupplyGapMw', label: 'Unserved load that refuses a solve, fixed part', unit: 'MW', start: 1, hint: 'The MW added to the share above; a snapshot with less load than this is not checked.' },
  { key: 'thresholdSocPenaltyFactor', label: 'Automatic end-of-run storage price: factor', unit: 'times', start: 2, hint: 'Rolling horizon without a stated penalty: a stored MWh missing at the end costs this many times the dearest operating cost.' },
  { key: 'thresholdSocPenaltyShedShare', label: 'Automatic end-of-run storage price: ceiling', unit: 'share', start: 0.9, hint: 'The same price is at most this share of the cost of load shedding times the discharge efficiency.' },
  { key: 'thresholdSocPenaltyNoCost', label: 'Automatic end-of-run storage price: no costs', unit: 'currency/MWh', start: 1, hint: 'The same price in a model in which no generator has a cost.' },
  { key: 'thresholdCongestedPct', label: 'Congested line', unit: '% loading', start: 80, hint: 'A line, transformer or link whose highest loading is above this counts as stressed in the run summary.' },
  { key: 'thresholdValueMax', label: 'Very large value', unit: '', start: 1e7, hint: 'The model check warns of an input above this.' },
  { key: 'thresholdValueMin', label: 'Very small value', unit: '', start: 1e-6, hint: 'The model check warns of an input that is not zero and below this.' },
];

/** `thresholds` with `key` set; blank or below 0 removes it (the start value applies). */
export function withThreshold(thresholds: Thresholds | undefined, key: ThresholdKey, value: number | null): Thresholds {
  const next = { ...thresholds };
  if (value === null || !(value >= 0)) delete next[key];
  else next[key] = value;
  return next;
}

/** The threshold that applies on the screen: the stored one, else the start value. */
export function readThreshold(key: ThresholdKey): number {
  const start = THRESHOLD_FIELDS.find((f) => f.key === key)?.start ?? 0;
  try {
    const stored = (JSON.parse(localStorage.getItem(SETTINGS_CONFIG.storageKey) ?? '{}') as { thresholds?: Thresholds }).thresholds?.[key];
    return typeof stored === 'number' && Number.isFinite(stored) && stored >= 0 ? stored : start;
  } catch {
    return start;
  }
}
