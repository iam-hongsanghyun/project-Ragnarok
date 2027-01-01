/** The settings this function has in a run: scenarios, the next run and the screen hold them (app/run_settings/logic/blocks.ts). */
import type { CapacityMarketConfig } from 'app/types';
import type { RunBlock } from 'app/run_settings/logic/blocks';

/** The numbers are blank: a run asks for them, because none of them has a usual value. */
export function defaultCapacityMarketConfig(): CapacityMarketConfig {
  return { enabled: false, mode: 'clearing', requirement: 'peak', marginPct: null, requirementMw: null, shortfallPrice: null, payment: null, credits: [] };
}

export const runBlocks: readonly RunBlock[] = [
  {
    key: 'capacityMarketConfig', label: 'Capacity market', defaults: defaultCapacityMarketConfig,
    take: (c) => ({ ...defaultCapacityMarketConfig(), ...c, credits: (c.credits ?? []).map((r) => ({ ...r })) }),
  },
];
