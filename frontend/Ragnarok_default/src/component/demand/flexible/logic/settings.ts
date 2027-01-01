/** The settings this function has in a run: scenarios, the next run and the screen hold them (app/run_settings/logic/blocks.ts). */
import type { DemandResponseConfig } from 'app/types';
import type { RunBlock } from 'app/run_settings/logic/blocks';

export function defaultDemandResponseConfig(): DemandResponseConfig {
  return { enabled: false, loads: [], shiftFraction: null, maxShiftHours: null, elasticEnabled: false, elasticFraction: null, wtpMax: null, elasticTiers: 4 };
}

export const runBlocks: readonly RunBlock[] = [
  {
    key: 'demandResponseConfig', label: 'Demand response', defaults: defaultDemandResponseConfig,
    take: (c) => ({ ...c, loads: [...(c.loads ?? [])] }),
  },
];
