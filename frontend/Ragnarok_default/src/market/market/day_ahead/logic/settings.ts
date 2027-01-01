/** The settings this function has in a run: scenarios, the next run and the screen hold them (app/run_settings/logic/blocks.ts). */
import type { DayAheadConfig } from 'app/types';
import type { RunBlock } from 'app/run_settings/logic/blocks';

/** Mirrors backend/run/engine/day_ahead_config.py DEFAULTS. */
export function defaultDayAheadConfig(): DayAheadConfig {
  return {
    enabled: false,
    intervalHours: null,
    lookaheadHours: null,
    loadErrorPct: 0,
    windErrorPct: 0,
    solarErrorPct: 0,
    errorPersistence: null,
    errorCorrelation: null,
    seed: 1,
    knownHours: 0,
    slowMinUpHours: 4,
    reserveHeldPct: 0,
    storageBandPct: 25,
    outages: 'known',
    pricing: true,
  };
}

export const runBlocks: readonly RunBlock[] = [
  {
    key: 'dayAheadConfig', label: 'Day-ahead and real time', defaults: defaultDayAheadConfig,
    take: (c) => ({ ...defaultDayAheadConfig(), ...c }),
  },
];
